# NOTE: Absolutely do **not** move the imports out of the functions.
# This is to ensure local dev stays local.

from __future__ import annotations

import argparse
import http.server
import io
import json
import logging
import sys
import threading
from pathlib import Path

import soundfile
import torch

CHATTERBOX_MODEL_DIR = Path("/chatterbox_models")
AUDIO_PROMPT_PATH = CHATTERBOX_MODEL_DIR / "to_clone.wav"
HF_CACHE_DIR = CHATTERBOX_MODEL_DIR / "huggingface"

_lock = threading.Lock()
_model = None


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(
        self, status: int, body: bytes, content_type: str = "application/json"
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json_error(self, msg: str, status: int) -> None:
        self._send(status, json.dumps({"error": msg}).encode())

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, b"{}")
        else:
            self._json_error("not found", 404)

    def do_POST(self) -> None:
        if self.path != "/generate":
            self._json_error("not found", 404)
            return

        content_length = self.headers.get("Content-Length")
        if not content_length:
            self._json_error("missing Content-Length", 400)
            return
        try:
            length = int(content_length)
            if length < 0:
                raise ValueError("negative Content-Length")
            raw = self.rfile.read(length)
            req = json.loads(raw)
            if not isinstance(req, dict):
                raise ValueError("expected JSON object")
        except Exception:
            self._json_error("invalid json", 400)
            return

        text = req.get("text", "")
        language_id = req.get("language_id", "en")
        cfg_weight = req.get("cfg_weight", 0.5)
        exaggeration = req.get("exaggeration", 0.5)

        if not AUDIO_PROMPT_PATH.exists():
            self._json_error(
                f"Audio prompt not found at {AUDIO_PROMPT_PATH}. "
                "Run `modal run kiki_chatterbox_runner.py::upload_to_clone` first.",
                500,
            )
            return

        assert _model is not None
        with _lock:
            try:
                with torch.inference_mode():
                    wav = _model.generate(
                        text=text,
                        audio_prompt_path=str(AUDIO_PROMPT_PATH),
                        cfg_weight=cfg_weight,
                        exaggeration=exaggeration,
                        language_id=language_id,
                    )
                    audio = wav[0].detach().cpu().numpy()
            except Exception:
                logging.getLogger().exception("generate failed")
                self._json_error("generate error", 500)
                return

        sample_rate = 24000
        buffer = io.BytesIO()
        soundfile.write(buffer, audio, sample_rate, format="wav")
        self._send(200, buffer.getvalue(), content_type="audio/wav")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="[chatterbox-sub] %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger(__name__)

    HF_CACHE_DIR.mkdir(parents=True, exist_ok=True)

    from chatterbox.mtl_tts import (  # pyright: ignore[reportMissingImports]
        ChatterboxMultilingualTTS,
    )

    global _model

    device = "cuda" if torch.cuda.is_available() else "cpu"
    log.info("Loading ChatterboxMultilingualTTS on %s...", device)
    _model = ChatterboxMultilingualTTS.from_pretrained(device=device)
    log.info("Chatterbox model loaded on %s", device)

    with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), _Handler) as server:
        log.info("chatterbox subscript listening on 127.0.0.1:%d", args.port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
