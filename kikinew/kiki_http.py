from __future__ import annotations

import argparse
import asyncio
import logging
import math
import sys
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp.web

KIKI_WEB_PORT = 9124
RATING_MIN = -50.0
RATING_MAX = 50.0
DEFAULT_KAMOJI = "(=^･ω･^=)"
DEFAULT_EMOJI = "❤️"

KIKI_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Cache-Control": "no-cache, no-store, must-revalidate",
}

ChatFn = Callable[[str], Awaitable[dict[str, Any]]]


def _coalesce_str(value: Any, default: str) -> str:
    return default if value is None else str(value)


def _coalesce_rating(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    raw = float(value)
    return max(RATING_MIN, min(RATING_MAX, raw)) if math.isfinite(raw) else 0.0


def create_kiki_app(
    chat_fn: ChatFn,
    is_ready: Callable[[], bool] = lambda: True,
    is_important: Callable[[], bool] = lambda: False,
) -> aiohttp.web.Application:
    async def handle_kiki(request: aiohttp.web.Request) -> aiohttp.web.Response:
        if is_important():
            return aiohttp.web.Response(
                status=503, text="important mode", headers=KIKI_HEADERS
            )
        if not is_ready():
            return aiohttp.web.json_response(
                {"error": "Server warming up"},
                status=500,
                headers=KIKI_HEADERS,
            )

        message = request.query.get("message")
        if not message:
            logging.warning("Message field is empty")
            return aiohttp.web.Response(
                text="Message field is empty", status=400, headers=KIKI_HEADERS
            )

        try:
            obj = await chat_fn(message)
            return aiohttp.web.json_response(
                {
                    "kamoji": _coalesce_str(obj.get("kamoji"), DEFAULT_KAMOJI),
                    "emoji": _coalesce_str(obj.get("emoji"), DEFAULT_EMOJI),
                    "rating": _coalesce_rating(obj.get("rating")),
                    "pin_worthy": bool(obj.get("pin_worthy", False)),
                },
                status=200,
                headers=KIKI_HEADERS,
            )
        except Exception:
            logging.exception("Error while prompting Kiki")
            return aiohttp.web.json_response(
                {"error": "Guh"},
                status=500,
                headers=KIKI_HEADERS,
            )

    app = aiohttp.web.Application()
    app.router.add_get("/", handle_kiki)
    return app


def main() -> None:
    from kiki_engine import KikiEngine

    parser = argparse.ArgumentParser(description="Run Kiki (Laya F16) locally")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=KIKI_WEB_PORT)
    parser.add_argument("--device", default=None)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        stream=sys.stdout,
    )
    logging.info("Loading Kiki Laya F16 engine (device=%s)...", args.device or "auto")
    engine = KikiEngine(device=args.device)
    logging.info("Kiki engine ready on %s", engine.agent.device)

    async def _chat(message: str) -> dict[str, Any]:
        return await asyncio.to_thread(engine.react, message)

    aiohttp.web.run_app(create_kiki_app(_chat), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
