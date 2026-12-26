"""HTTP API (aiohttp): REST endpoints from SPEC.md + the static web panel."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from aiohttp import web

from . import audio as audiomod
from .effects import EFFECTS

log = logging.getLogger("droplight.api")

WEB_DIR = Path(__file__).parent / "web"

PLACEHOLDER = """<!doctype html><html><head><meta charset="utf-8"><title>DropLight</title>
<style>body{font-family:sans-serif;background:#111;color:#eee;max-width:40em;margin:3em auto}a{color:#6cf}</style>
</head><body><h1>DropLight</h1><p>The engine is running. The web panel is not installed.</p>
<p>API: <a href="/api/state">/api/state</a> · <a href="/api/effects">/api/effects</a> ·
<a href="/api/config">/api/config</a> · <a href="/api/geometry">/api/geometry</a></p></body></html>"""

ENGINE_KEY = web.AppKey("engine", object)
WEB_DIR_KEY = web.AppKey("web_dir", Path)

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
}


@web.middleware
async def cors_middleware(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as e:
            for k, v in CORS_HEADERS.items():
                e.headers.setdefault(k, v)
            raise
    for k, v in CORS_HEADERS.items():
        resp.headers.setdefault(k, v)
    return resp


async def _json_body(request):
    if not request.can_read_body:
        return {}
    try:
        return await request.json()
    except (json.JSONDecodeError, ValueError):
        raise web.HTTPBadRequest(text=json.dumps({"ok": False, "errors": ["invalid JSON body"]}),
                                 content_type="application/json")


def _engine(request):
    return request.app[ENGINE_KEY]


async def state(request):
    return web.json_response(_engine(request).state())


async def health(request):
    return web.json_response({"ok": True})


async def on(request):
    _engine(request).set_enabled(True)
    return web.json_response(_engine(request).state())


async def off(request):
    _engine(request).set_enabled(False)
    return web.json_response(_engine(request).state())


def _dev_on(request):
    return bool(_engine(request).cfg.get("dev", {}).get("enabled"))


async def dev_state(request):
    if not _dev_on(request):
        return web.json_response({"error": "dev tab disabled"}, status=404)
    return web.json_response(await _blocking(_engine(request).dev_state))


async def dev_label(request):
    if not _dev_on(request):
        return web.json_response({"error": "dev tab disabled"}, status=404)
    try:
        body = await request.json()
    except Exception:
        body = {}
    part = str(body.get("part", "")) if isinstance(body, dict) else ""
    return web.json_response(await _blocking(_engine(request).dev_label, part))


async def mark(request):
    body = {}
    if request.can_read_body:
        try:
            body = await request.json()
        except Exception:
            body = {}
    note = body.get("note", "") if isinstance(body, dict) else ""
    return web.json_response(await _blocking(_engine(request).mark, note))


async def model_update(request):
    e = _engine(request)
    if not e.update_model():
        return _err("your own model file is set in model_path", 409)
    return web.json_response({"ok": True, "model": e.model_store.status()})


async def learning_export(request):
    only_new = request.query.get("all") not in ("1", "true")
    data, info = await _blocking(_engine(request).share_package, only_new)
    if data is None:
        return web.json_response({"error": "nothing new to share", **info}, status=404)
    import datetime as _dt
    name = f"droplight-learning-{_dt.date.today().isoformat()}.zip"
    return web.Response(body=data, content_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"',
                                 "X-DropLight-Package": json.dumps(info)})


async def get_config(request):
    return web.json_response(_engine(request).get_config())


async def put_config(request):
    body = await _json_body(request)
    errs = await _blocking(_engine(request).apply_config, body)     # may restart the audio input (seconds)
    if errs:
        return web.json_response({"ok": False, "errors": errs}, status=400)
    return web.json_response({"ok": True})


async def effects(request):
    return web.json_response(_engine(request).effects())


async def effect_toggle(request):
    eid = request.match_info["id"]
    if eid not in EFFECTS:
        return web.json_response({"ok": False, "errors": [f"unknown effect '{eid}'"]}, status=404)
    body = await _json_body(request)
    if not isinstance(body.get("enabled"), bool):
        return web.json_response({"ok": False, "errors": ["body must be {\"enabled\": true|false}"]}, status=400)
    return web.json_response(_engine(request).set_effect_enabled(eid, body["enabled"]))


async def preview(request):
    body = await _json_body(request)
    eid = body.get("effect")
    if eid in (None, "", "stop"):
        _engine(request).stop_preview()
        return web.json_response({"ok": True, "effect": None})
    if eid not in EFFECTS:
        return web.json_response({"ok": False, "errors": [f"unknown effect '{eid}'"]}, status=404)
    try:
        secs = _engine(request).start_preview(eid, float(body.get("seconds", 10)), float(body.get("bpm", 128)))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "errors": ["seconds and bpm must be numbers"]}, status=400)
    return web.json_response({"ok": True, "effect": eid, "seconds": secs})


async def test_layout(request):
    secs = _engine(request).start_layout_test()
    return web.json_response({"ok": True, "seconds": secs})


async def geometry(request):
    return web.json_response(_engine(request).geometry())


async def frame(request):
    e = _engine(request)
    return web.json_response({"rgb": e.frame_b64(), "n": e.geo.n, "lamps": e.lamps_hex()})


async def audio_devices(request):
    import asyncio
    devs = await asyncio.get_running_loop().run_in_executor(None, audiomod.list_devices)
    return web.json_response(devs)


async def brightness(request):
    body = await _json_body(request)
    v = body.get("value")
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 255:
        return web.json_response({"ok": False, "errors": ["value must be a number 0..255"]}, status=400)
    _engine(request).set_brightness(int(v))
    return web.json_response(_engine(request).state())


async def media(request):
    body = await _json_body(request)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "errors": ["JSON object expected"]}, status=400)
    _engine(request).media(body)
    return web.json_response({"ok": True})


async def _blocking(fn, *args):
    import asyncio
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


def _err(msg, status=400):
    return web.json_response({"ok": False, "errors": [msg]}, status=status)


async def spotify_auth_url(request):
    from .sources.spotify import SpotifyError
    body = await _json_body(request)
    cid = body.get("client_id") if isinstance(body, dict) else None
    if cid is not None and not isinstance(cid, str):
        return _err("client_id must be a string")
    try:
        url = _engine(request).spotify_auth_url(cid)
    except SpotifyError as e:
        return _err(str(e))
    st = _engine(request).spotify_status()
    return web.json_response({"ok": True, "url": url, "redirect_uri": st["redirect_uri"]})


async def spotify_callback(request):
    from .sources.spotify import SpotifyError
    body = await _json_body(request)
    url = body.get("url") if isinstance(body, dict) else None
    if not isinstance(url, str) or not url.strip():
        return _err("body must be {\"url\": \"<address after login>\"}")
    try:
        await _blocking(_engine(request).spotify_callback, url)
    except SpotifyError as e:
        return _err(str(e))
    except OSError as e:
        return _err(f"cannot reach Spotify: {e}", 502)
    return web.json_response({"ok": True, **_engine(request).spotify_status()})


async def spotify_status(request):
    return web.json_response(_engine(request).spotify_status())


async def spotify_disconnect(request):
    return web.json_response({"ok": True, **_engine(request).spotify_disconnect()})


async def recognition_status(request):
    return web.json_response(_engine(request).recognition.status())


def _web_dir(request) -> Path:
    return request.app[WEB_DIR_KEY]


async def index(request):
    p = _web_dir(request) / "index.html"
    if p.is_file():
        return web.FileResponse(p)
    return web.Response(text=PLACEHOLDER, content_type="text/html")


async def static_file(request):
    """Files of the web panel: /static/<path> and also /<file> at the panel root."""
    root = _web_dir(request).resolve()
    rel = request.match_info["path"]
    try:
        p = (root / rel).resolve()
        p.relative_to(root)
    except (ValueError, OSError):
        raise web.HTTPNotFound()
    if not p.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(p)


def create_app(engine, web_dir: Path | None = None) -> web.Application:
    app = web.Application(middlewares=[cors_middleware], client_max_size=4 * 1024 * 1024)
    app[ENGINE_KEY] = engine
    app[WEB_DIR_KEY] = Path(web_dir) if web_dir else WEB_DIR
    r = app.router
    r.add_get("/api/state", state)
    r.add_get("/api/health", health)
    r.add_post("/api/on", on)
    r.add_post("/api/off", off)
    r.add_post("/api/mark", mark)
    r.add_get("/api/dev", dev_state)
    r.add_post("/api/dev/label", dev_label)
    r.add_get("/api/learning/export", learning_export)
    r.add_post("/api/model/update", model_update)
    r.add_get("/api/config", get_config)
    r.add_put("/api/config", put_config)
    r.add_get("/api/effects", effects)
    r.add_post("/api/effects/{id}", effect_toggle)
    r.add_post("/api/preview", preview)
    r.add_post("/api/test_layout", test_layout)
    r.add_get("/api/geometry", geometry)
    r.add_get("/api/frame", frame)
    r.add_get("/api/audio_devices", audio_devices)
    r.add_post("/api/brightness", brightness)
    r.add_post("/api/media", media)
    r.add_post("/api/spotify/auth_url", spotify_auth_url)
    r.add_post("/api/spotify/callback", spotify_callback)
    r.add_get("/api/spotify/status", spotify_status)
    r.add_post("/api/spotify/disconnect", spotify_disconnect)
    r.add_get("/api/recognition/status", recognition_status)
    r.add_get("/", index)
    r.add_get("/static/{path:.+}", static_file)
    r.add_get("/{path:[^/]+\\.[A-Za-z0-9]+}", static_file)      # e.g. /app.js, /style.css, /favicon.ico
    return app


def run(engine, host="0.0.0.0", port=8793, web_dir=None):
    app = create_app(engine, web_dir)

    async def _cleanup(app):
        engine.stop()

    app.on_cleanup.append(_cleanup)
    web.run_app(app, host=host, port=port, print=lambda *_: None, access_log=None)
