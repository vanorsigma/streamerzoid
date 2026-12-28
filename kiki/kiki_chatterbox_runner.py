# NOTE: Absolutely do **not** move the imports out of the functions.
# This is to ensure local dev stays local. Remote dev

from __future__ import annotations

import asyncio
import logging
import math
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any

import aiohttp
import aiohttp.web
import modal

CHATTERBOX_MODEL_DIR = Path("/chatterbox_models")
HF_CACHE_DIR = CHATTERBOX_MODEL_DIR / "huggingface"
CHATTERBOX_VENV = Path("/opt/chatterbox-venv")
CHATTERBOX_PYTHON = CHATTERBOX_VENV / "bin" / "python"
MINUTES = 60
AUDIO_PORT = 8000
KIKI_WEB_PORT = 9124
TIMEOUT_SECS = 240.0
KIKI_TIMEOUT_SECS = 60.0
WARMUP_TIMEOUT_SECS = 15 * MINUTES
WARMUP_RETRY_SECS = 5.0
CHATTERBOX_SUBPROCESS_PORT = 8765
CHATTERBOX_SUBSCRIPT_REMOTE = "/chatterbox_subscript.py"
CHATTERBOX_CRASH_TEXT = "RuntimeError: CUDA error: device-side assert triggered"
CHATTERBOX_STARTUP_DL = 10 * MINUTES
CHATTERBOX_MAX_RESTARTS = 3

combined_image = (
    modal.Image.from_registry(
        "nvidia/cuda:13.3.0-cudnn-runtime-ubuntu24.04", add_python="3.11"
    )
    .env({"HF_HOME": str(HF_CACHE_DIR), "LAYA_CUDA_AMP": "fp16"})
    .pip_install(
        [
            "aiohttp>=3.10.0",
            "torch>=2.4.0",
            "laya>=0.6.0",
        ]
    )
    .run_commands(
        f"python -m venv {CHATTERBOX_VENV}",
        (
            f"{CHATTERBOX_VENV}/bin/pip install --no-cache-dir "
            "'chatterbox-tts>=0.1.7' 'soundfile>=0.13.0' torch torchaudio"
        ),
    )
    .add_local_file(
        Path(__file__).resolve().parent / "chatterbox_subscript.py",
        CHATTERBOX_SUBSCRIPT_REMOTE,
    )
    .add_local_file(
        Path(__file__).resolve().parent / "kiki_engine.py",
        "/root/kiki_engine.py",
    )
)

app = modal.App("chatterbox")
chatterbox_vol = modal.Volume.from_name("chatterbox-models", create_if_missing=True)


@app.local_entrypoint()
def upload_to_clone(local_path: str = "to_clone.wav"):
    local = Path(local_path)
    if not local.exists():
        print(f"Error: {local_path} not found")
        sys.exit(1)

    with chatterbox_vol.batch_upload(force=True) as batch:
        batch.put_file(local, "/to_clone.wav")
    print(f"Uploaded {local_path} to chatterbox-models volume")


class _ChatterboxSubprocess:
    def __init__(
        self,
        port: int = CHATTERBOX_SUBPROCESS_PORT,
        python_exe: str | None = None,
        script_path: str = CHATTERBOX_SUBSCRIPT_REMOTE,
        startup_timeout: float = CHATTERBOX_STARTUP_DL,
        max_restarts: int = CHATTERBOX_MAX_RESTARTS,
    ) -> None:
        self._port = port
        self._url = f"http://127.0.0.1:{port}"
        self._python = python_exe or (
            str(CHATTERBOX_PYTHON) if CHATTERBOX_PYTHON.exists() else sys.executable
        )
        self._script = script_path
        self._startup_timeout = startup_timeout
        self._max_restarts = max_restarts
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._started = False
        self._stopping = False
        self._restarts = 0
        self._proc: subprocess.Popen[str] | None = None
        self._session: aiohttp.ClientSession | None = None

    def start(self) -> None:
        with self._lock:
            self._stopping = False
            self._started = False
            proc = self._spawn_locked()
        try:
            self._wait_ready(proc)
        except BaseException:
            self.stop()
            raise

    def _spawn_locked(self) -> subprocess.Popen[str]:
        proc = subprocess.Popen(
            [
                self._python,
                "-u",
                self._script,
                "--port",
                str(self._port),
            ],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._proc = proc
        threading.Thread(
            target=self._watch_stderr,
            args=(proc,),
            daemon=True,
        ).start()
        return proc

    def _wait_ready(self, proc: subprocess.Popen[str]) -> None:
        deadline = time.monotonic() + self._startup_timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._stopping or self._proc is not proc:
                    raise RuntimeError("chatterbox subscript stopped during startup")
            if proc.poll() is not None:
                raise RuntimeError(
                    f"chatterbox subscript exited early with code {proc.returncode}"
                )
            try:
                with urllib.request.urlopen(f"{self._url}/health", timeout=5):
                    pass
            except Exception:
                time.sleep(0.1)
                continue
            with self._lock:
                if self._stopping or self._proc is not proc:
                    raise RuntimeError("chatterbox subscript stopped during startup")
                self._started = True
                self._ready.set()
            return
        raise RuntimeError("chatterbox subscript failed to start within timeout")

    def _watch_stderr(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stderr is not None
        crashed = False
        try:
            for line in proc.stderr:
                line = line.rstrip("\n")
                if line:
                    logging.warning("[chatterbox-sub] %s", line)
                if CHATTERBOX_CRASH_TEXT in line:
                    logging.error(
                        "chatterbox subscript crashed (CUDA error), restarting..."
                    )
                    crashed = True
                    break
        finally:
            proc.stderr.close()

        with self._lock:
            if self._stopping or self._proc is not proc:
                return
            self._ready.clear()
            if not self._started:
                return
        if not crashed:
            logging.error("chatterbox subscript exited unexpectedly, restarting...")
        self._restart(proc)

    def _restart(self, failed_proc: subprocess.Popen[str]) -> None:
        with self._lock:
            if self._stopping or self._proc is not failed_proc:
                return
            if self._restarts >= self._max_restarts:
                logging.error(
                    "chatterbox subscript exceeded max restarts (%d)",
                    self._max_restarts,
                )
                self._stop_locked()
                self._proc = None
                return
            self._restarts += 1
            self._ready.clear()
            self._stop_locked()
            proc = self._spawn_locked()
        try:
            self._wait_ready(proc)
        except Exception:
            logging.exception("chatterbox subscript failed to restart")
            with self._lock:
                if self._proc is proc:
                    self._stop_locked()
                    self._proc = None

    def _stop_locked(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()

    async def request(
        self,
        text: str,
        language_id: str = "en",
        cfg_weight: float = 0.5,
        exaggeration: float = 0.5,
    ) -> bytes:
        if not self._ready.is_set():
            raise RuntimeError("chatterbox subscript not ready")
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        async with self._session.post(
            f"{self._url}/generate",
            json={
                "text": text,
                "language_id": language_id,
                "cfg_weight": cfg_weight,
                "exaggeration": exaggeration,
            },
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(
                    f"chatterbox subscript returned {resp.status}: {body}"
                )
            return await resp.read()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            self._started = False
            self._ready.clear()
            self._stop_locked()

    async def aclose(self) -> None:
        self.stop()
        if self._session is not None and not self._session.closed:
            await self._session.close()


@app.cls(
    image=combined_image,
    gpu="T4",
    scaledown_window=30 * MINUTES,
    startup_timeout=15 * MINUTES,
    volumes={str(CHATTERBOX_MODEL_DIR): chatterbox_vol},
    max_containers=1,
)
@modal.concurrent(max_inputs=4)
class CombinedServer:
    @modal.enter()
    def load(self):
        if "/root" not in sys.path:
            sys.path.insert(0, "/root")
        from kiki_engine import KikiEngine

        HF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        print("Loading Kiki Laya F16 engine...")
        self._kiki = KikiEngine(device="cuda")
        print(f"Kiki engine ready on {self._kiki.agent.device}")

        self._chatterbox = _ChatterboxSubprocess()
        self._chatterbox.start()
        chatterbox_vol.commit()

    @modal.method()
    async def chat(
        self, content: str, timeout: float = KIKI_TIMEOUT_SECS
    ) -> dict[str, Any]:
        result = await asyncio.wait_for(
            asyncio.to_thread(self._kiki.react, content),
            timeout=timeout,
        )
        logging.info("Kiki response: %s", result)
        return result

    @modal.method()
    async def generate(
        self,
        text: str,
        language_id: str = "en",
        cfg_weight: float = 0.5,
        exaggeration: float = 0.5,
    ) -> bytes:
        return await self._chatterbox.request(
            text=text,
            language_id=language_id,
            cfg_weight=cfg_weight,
            exaggeration=exaggeration,
        )

    @modal.exit()
    async def cleanup(self):
        print("Combined server shutting down")
        if hasattr(self, "_chatterbox"):
            await self._chatterbox.aclose()


GenerateFn = Callable[[str, str, float, float], Awaitable[bytes]]


def _parse_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def create_audio_app(
    generate_fn: GenerateFn,
    is_ready: Callable[[], bool] = lambda: True,
    is_important: Callable[[], bool] = lambda: False,
    timeout_secs: float = TIMEOUT_SECS,
) -> aiohttp.web.Application:
    async def handle_generate(request: aiohttp.web.Request) -> aiohttp.web.Response:
        if is_important():
            return aiohttp.web.Response(status=503, text="important mode")
        if not is_ready():
            return aiohttp.web.Response(
                text="Server warming up",
                status=500,
                headers={"Access-Control-Allow-Origin": "*"},
            )
        try:
            body = await request.json()
        except ValueError:
            return aiohttp.web.Response(text="invalid json", status=400)

        if not isinstance(body, dict):
            return aiohttp.web.Response(text="invalid json", status=400)

        prompt = body.get("prompt", body.get("text", ""))
        if not isinstance(prompt, str) or not prompt.strip():
            return aiohttp.web.Response(text="prompt required", status=400)

        language_id = body.get("language_id", "en")
        if not isinstance(language_id, str):
            return aiohttp.web.Response(text="language_id must be a string", status=400)

        try:
            cfg_weight = _parse_finite_float(body.get("cfg_weight", 0.5), "cfg_weight")
            exaggeration = _parse_finite_float(
                body.get("exaggeration", 0.5), "exaggeration"
            )
        except ValueError as e:
            return aiohttp.web.Response(text=str(e), status=400)

        logging.info("Generate: text='%s...' lang=%s", prompt[:40], language_id)

        try:
            wav_bytes = await asyncio.wait_for(
                generate_fn(prompt, language_id, cfg_weight, exaggeration),
                timeout=timeout_secs,
            )
            return aiohttp.web.Response(
                body=wav_bytes,
                content_type="audio/wav",
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Cache-Control": "no-cache",
                },
            )
        except TimeoutError:
            logging.error("Generate timed out after %ss", timeout_secs)
            return aiohttp.web.Response(text="generate timeout", status=504)
        except Exception as e:
            logging.exception("Generate failed")
            return aiohttp.web.Response(text=str(e), status=500)

    audio_app = aiohttp.web.Application()
    audio_app.router.add_post("/generate-audio/", handle_generate)
    return audio_app


@app.local_entrypoint()
async def main(
    host: str = "localhost",
    audio_port: int = AUDIO_PORT,
    kiki_port: int = KIKI_WEB_PORT,
):
    from kiki_http import create_kiki_app
    from shared.bus_logging import install_bus_logging
    from shared.bus_receiver import run_receiver

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        stream=sys.stdout,
    )

    install_bus_logging("[Heavy]")

    warmed_up = asyncio.Event()
    important_active = False

    async def _on_control_important(msg: dict[str, Any]) -> None:
        nonlocal important_active
        if msg.get("op") != "important":
            return
        important_active = bool(msg.get("importantActive"))
        print(f"[Heavy] Important mode {'enabled' if important_active else 'disabled'}")

    receiver_task = await run_receiver({"control": _on_control_important})
    print("[Heavy] Bus receiver started")

    server = CombinedServer()  # pyright: ignore[reportCallIssue]

    async def _chat_remote(msg: str) -> dict[str, Any]:
        return await asyncio.wait_for(
            server.chat.remote.aio(msg),
            timeout=KIKI_TIMEOUT_SECS,
        )

    audio_app = create_audio_app(
        generate_fn=server.generate.remote.aio,
        is_ready=warmed_up.is_set,
        is_important=lambda: important_active,
    )
    audio_runner = aiohttp.web.AppRunner(audio_app)
    await audio_runner.setup()
    audio_site = aiohttp.web.TCPSite(audio_runner, host, audio_port)
    await audio_site.start()
    print(f"Chatterbox interactor listening on http://{host}:{audio_port}/")

    kiki_app = create_kiki_app(
        chat_fn=_chat_remote,
        is_ready=warmed_up.is_set,
        is_important=lambda: important_active,
    )
    kiki_runner = aiohttp.web.AppRunner(kiki_app)
    await kiki_runner.setup()
    kiki_site = aiohttp.web.TCPSite(kiki_runner, host, kiki_port)
    await kiki_site.start()
    print(f"Kiki interactor listening on http://{host}:{kiki_port}/")

    async def _warmup(name: str, coro: Coroutine[Any, Any, Any]) -> bool:
        logging.info("Warming up %s...", name)
        try:
            await asyncio.wait_for(coro, timeout=WARMUP_TIMEOUT_SECS)
            return True
        except Exception:
            logging.exception("%s warmup failed", name)
            return False

    async def _run_warmups() -> None:
        while not warmed_up.is_set():
            audio_ok, kiki_ok = await asyncio.gather(
                _warmup("Chatterbox TTS", server.generate.remote.aio("warmup")),
                _warmup("Kiki", server.chat.remote.aio("system: warmup", 300)),
            )
            if audio_ok or kiki_ok:
                warmed_up.set()
                logging.info(
                    "Warmup complete, server ready (audio=%s, kiki=%s)",
                    audio_ok,
                    kiki_ok,
                )
                return
            logging.error("All warmups failed; retrying in %ss...", WARMUP_RETRY_SECS)
            await asyncio.sleep(WARMUP_RETRY_SECS)

    warmup_task = asyncio.create_task(_run_warmups())

    try:
        await asyncio.Event().wait()
    finally:
        warmup_task.cancel()
        receiver_task.cancel()
        await asyncio.gather(
            warmup_task,
            receiver_task,
            audio_runner.cleanup(),
            kiki_runner.cleanup(),
            return_exceptions=True,
        )
