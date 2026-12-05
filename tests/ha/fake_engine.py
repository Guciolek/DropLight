"""Standalone fake DropLight engine for manual testing of the HA integration.

Implements the subset of the REST API (SPEC.md) used by custom_components/droplight:
GET /api/health, /api/state, /api/config; POST /api/on, /api/off, /api/brightness,
/api/test_layout, /api/media. The show "part" cycles every few seconds so the
sensors change, and every /api/media body is printed so you can see what Home
Assistant forwards.

Usage:
    python tests/ha/fake_engine.py [--host 0.0.0.0] [--port 8793]

Then in a *test* Home Assistant instance (e.g. `hass -c /tmp/ha-test` with this
repo's custom_components copied/symlinked into the config dir): Settings ->
Devices & services -> Add integration -> DropLight -> host of this machine, port.
"""

from __future__ import annotations

import argparse
import itertools
import json
import time

from aiohttp import web

PARTS = itertools.cycle(["calm", "buildup", "drop", "groove", "pause"])

STATE: dict = {
    "enabled": False,
    "part": "calm",
    "bpm": 124.0,
    "effect": "curtain",
    "palette": "ocean",
    "character": "bass",
    "audio_level": 0.4,
    "ai_drop": 0.1,
    "song": {
        "title": "",
        "artist": "",
        "source": "live",
        "synced": False,
        "confidence": 0.0,
        "position": None,
        "status": "idle",
    },
    "version": "0.0.0-fake",
}
CONFIG: dict = {"show": {"enabled": False, "brightness": 255}, "api": {"port": 8793}}
_last_part_change = time.monotonic()


def _tick() -> None:
    global _last_part_change
    if time.monotonic() - _last_part_change > 8:
        _last_part_change = time.monotonic()
        STATE["part"] = next(PARTS)
    song = STATE["song"]
    if song["status"] == "ready" and song.get("_t0"):
        song["position"] = round(time.time() - song["_t0"], 1)


def _public_state() -> dict:
    song = {k: v for k, v in STATE["song"].items() if not k.startswith("_")}
    return {**STATE, "song": song}


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def get_state(_: web.Request) -> web.Response:
    _tick()
    return web.json_response(_public_state())


async def get_config(_: web.Request) -> web.Response:
    return web.json_response(CONFIG)


async def turn_on(_: web.Request) -> web.Response:
    STATE["enabled"] = CONFIG["show"]["enabled"] = True
    return web.json_response(_public_state())


async def turn_off(_: web.Request) -> web.Response:
    STATE["enabled"] = CONFIG["show"]["enabled"] = False
    return web.json_response(_public_state())


async def brightness(request: web.Request) -> web.Response:
    body = await request.json()
    CONFIG["show"]["brightness"] = max(0, min(255, int(body["value"])))
    print("brightness ->", CONFIG["show"]["brightness"])
    return web.json_response({"ok": True})


async def test_layout(_: web.Request) -> web.Response:
    print("test_layout pressed")
    return web.json_response({"ok": True})


async def media(request: web.Request) -> web.Response:
    body = await request.json()
    print("media <-", json.dumps(body, ensure_ascii=False))
    song = STATE["song"]
    if body.get("title") and body.get("title") != song["title"]:
        song.update(title=body["title"], artist=body.get("artist", ""),
                    status="ready", source="scenario", synced=True,
                    confidence=0.9, _t0=time.time() - (body.get("position") or 0))
    if body.get("state") in ("idle", "off"):
        song.update(status="idle", synced=False, confidence=0.0, position=None)
    return web.json_response({"ok": True})


def make_app() -> web.Application:
    app = web.Application()
    app.add_routes([
        web.get("/api/health", health),
        web.get("/api/state", get_state),
        web.get("/api/config", get_config),
        web.post("/api/on", turn_on),
        web.post("/api/off", turn_off),
        web.post("/api/brightness", brightness),
        web.post("/api/test_layout", test_layout),
        web.post("/api/media", media),
    ])
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8793)
    args = parser.parse_args()
    web.run_app(make_app(), host=args.host, port=args.port)
