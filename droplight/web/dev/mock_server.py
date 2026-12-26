#!/usr/bin/env python3
"""Mock DropLight engine for panel development (stdlib only, no real devices).

Implements the REST API from SPEC.md with fake, animated data and serves the
panel from ../ at / and /static/*.

    python3 droplight/web/dev/mock_server.py [--port 8793]
"""
from __future__ import annotations

import argparse
import base64
import copy
import json
import math
import mimetypes
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent.parent
VERSION = "0.1.0-mock"
LOCK = threading.Lock()

CONFIG = {
    "language": "pl",
    "audio": {"device": "default", "backend": "sounddevice", "samplerate": 44100, "gain": 1.0},
    "outputs": [
        {"name": "TV", "type": "wled_ddp", "host": "192.168.1.50", "port": 4048, "leds": 210, "start": 0}
    ],
    "layout": {
        "type": "frame",
        "strip": {"center": 0.5},
        "frame": {"corners": [3, 35, 108, 140], "bottom_center": 177},
        "groups": [
            {"name": "Left", "output": "TV", "from": 0, "to": 59, "role": "left", "vertical": True, "reverse": False},
            {"name": "Right", "output": "TV", "from": 60, "to": 119, "role": "right", "vertical": True, "reverse": False},
        ],
    },
    "show": {"enabled": False, "brightness": 200, "fps": 40, "disabled_effects": ["sparkle"], "palettes": "all",
             "rotate_bars": 8, "buildup_bars": 4, "silence_off_s": 30},
    "scenario": {"enabled": True, "max_length_s": 1200, "cache_dir": "~/.cache/droplight/scenarios",
                 "providers": ["local", "ytmusic", "youtube", "soundcloud"], "prefer_local": True,
                 "library_dirs": [], "jellyfin": {"url": "", "api_key": ""}},
    "spotify": {"client_id": "", "poll_s": 3},
    "recognition": {"enabled": False, "acoustid_key": "", "shazam": False, "interval_s": 60, "clip_s": 10,
                    "idle_s": 15},
    "api": {"port": 8793},
}

EFFECTS = [
    {"id": "curtain", "group": "drop", "name": {"pl": "Kurtyna", "en": "Curtain"},
     "description": {"pl": "Światło rozsuwa się od środka dołu na boki.", "en": "Light opens from the bottom center to the sides."},
     "character": ["bass"]},
    {"id": "strobe_corners", "group": "drop", "name": {"pl": "Błyski w rogach", "en": "Corner flashes"},
     "description": {"pl": "Rogi błyskają na każde uderzenie.", "en": "Corners flash on every beat."},
     "character": ["bass", "hihat"]},
    {"id": "sparkle", "group": "drop", "name": {"pl": "Iskry", "en": "Sparkle"},
     "description": {"pl": "Losowe iskry na talerzach.", "en": "Random sparks on cymbals."}, "character": ["hihat"]},
    {"id": "riser", "group": "buildup", "name": {"pl": "Wznoszenie", "en": "Riser"},
     "description": {"pl": "Światło rośnie od dołu do góry przed dropem.", "en": "Light rises from bottom to top before the drop."},
     "character": []},
    {"id": "breath", "group": "calm", "name": {"pl": "Oddech", "en": "Breath"},
     "description": {"pl": "Spokojne, powolne pulsowanie.", "en": "Calm, slow pulsing."}, "character": ["vocal"]},
    {"id": "wave", "group": "calm", "name": {"pl": "Fala", "en": "Wave"},
     "description": {"pl": "Kolor płynie wokół ramki.", "en": "Color flows around the frame."}, "character": ["vocal", "bass"]},
]

PALETTES = ["sunset", "ocean", "neon", "fire"]
PARTS = ["calm", "buildup", "drop", "groove", "pause"]
STATUSES = ["idle", "searching", "downloading", "analyzing", "ready", "ready", "ready", "not_found"]
T0 = time.time()
MODEL = {"status": "loaded", "source": "bundled", "version": "2026.12.23", "progress": None, "error": None,
         "result": None}
PREVIEW = {"effect": None, "until": 0.0}


def n_leds() -> int:
    return sum(int(o.get("leds") or 0) for o in CONFIG["outputs"])


def geometry() -> dict:
    n = n_leds()
    lay = CONFIG["layout"]
    xy = []
    if n <= 0:
        return {"n": 0, "xy": [], "corners": []}
    if lay["type"] == "frame":
        # Perimeter: bottom-left -> up left side -> top -> down right side -> bottom back to start.
        c = sorted(lay["frame"]["corners"])
        pts = [(0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]
        for i in range(n):
            # find segment
            segs = c + [c[0] + n]
            ii = i if i >= c[0] else i + n
            for k in range(4):
                a, b = segs[k], segs[k + 1]
                if a <= ii < b or k == 3:
                    f = (ii - a) / max(b - a, 1)
                    p0, p1 = pts[k], pts[(k + 1) % 4]
                    xy.append([p0[0] + (p1[0] - p0[0]) * f, (p0[1] + (p1[1] - p0[1]) * f) * 0.56])
                    break
        corners = lay["frame"]["corners"]
    elif lay["type"] == "groups":
        gs = lay["groups"] or [{"from": 0, "to": n - 1}]
        for i in range(n):
            gi = next((k for k, g in enumerate(gs) if g["from"] <= i <= g["to"]), 0)
            g = gs[gi]
            f = (i - g["from"]) / max(g["to"] - g["from"], 1)
            x0 = (gi + 0.5) / len(gs)
            xy.append([x0, 1 - f] if g.get("vertical") else [x0 - 0.4 / len(gs) + f * 0.8 / len(gs), 0.5])
        corners = [(g["from"] + g["to"]) // 2 for g in gs]
    else:
        xy = [[i / max(n - 1, 1), 0.5] for i in range(n)]
        corners = [0, n - 1]
    return {"n": n, "xy": xy, "corners": corners}


# fake Spotify link state (no network; "callback" with any URL containing code= connects)
SPOTIFY = {"connected": False, "last_error": None, "last_poll": None}
SPOTIFY_REDIRECT = "http://127.0.0.1:8899/callback"


def spotify_status() -> dict:
    cid = CONFIG.get("spotify", {}).get("client_id", "")
    return {"configured": bool(cid), "connected": SPOTIFY["connected"], "redirect_uri": SPOTIFY_REDIRECT,
            "last_error": SPOTIFY["last_error"], "last_poll": SPOTIFY["last_poll"], "client_id": cid}


def recognition_status() -> dict:
    rc = CONFIG.get("recognition", {})
    return {"enabled": bool(rc.get("enabled")),
            "recognizers": [{"name": "acoustid", "official": True, "available": bool(rc.get("acoustid_key"))},
                            {"name": "shazam", "official": False, "available": bool(rc.get("shazam"))}],
            "last_attempt": None, "last_error": None, "last_result": None}


def state() -> dict:
    t = time.time() - T0
    k = int(t // 6)
    status = STATUSES[k % len(STATUSES)]
    source = "scenario" if status == "ready" else "live"
    return {
        "enabled": CONFIG["show"]["enabled"],
        "part": PARTS[k % len(PARTS)],
        "bpm": 124.0 + math.sin(t / 10),
        "effect": PREVIEW["effect"] if PREVIEW["until"] > time.time() else EFFECTS[k % len(EFFECTS)]["id"],
        "palette": PALETTES[(k // 2) % len(PALETTES)],
        "character": ["bass", "hihat", "vocal", None][k % 4],
        "audio_level": abs(math.sin(t * 2.1)) * 0.6 + random.random() * 0.3,
        "ai_drop": (math.sin(t / 3) + 1) / 2,
        "song": {"title": "Example Song", "artist": "Demo Artist", "source": source,
                 "synced": source == "scenario" and (k % 2 == 0), "confidence": 0.82 if source == "scenario" else 0.0,
                 "position": t % 240, "status": status,
                 "match": {"provider": "ytmusic", "id": "demo123", "title": "Example Song", "artist": "Demo Artist",
                           "duration": 240.0, "score": 0.93} if status == "ready" else None,
                 "identified_by": "home_assistant"},
        "sources": {"spotify": SPOTIFY["connected"], "recognition": CONFIG.get("recognition", {}).get("enabled", False),
                    "listening": False},
        "model": MODEL,
        "version": VERSION,
    }


def frame() -> dict:
    n = n_leds()
    t = time.time() - T0
    on = CONFIG["show"]["enabled"] or PREVIEW["until"] > time.time()
    br = CONFIG["show"]["brightness"] / 255
    buf = bytearray(n * 3)
    if on:
        for i in range(n):
            p = i / max(n, 1)
            v = (math.sin((p * 6 - t * 1.5) * math.pi) + 1) / 2 * br
            buf[i * 3] = int(255 * v * (0.5 + 0.5 * math.sin(t + p * 6)))
            buf[i * 3 + 1] = int(80 * v)
            buf[i * 3 + 2] = int(255 * v * (0.5 + 0.5 * math.cos(t + p * 6)))
    lamps = []
    for k, _ in enumerate(CONFIG.get("lamps") or []):
        v = ((math.sin(t * 4 + k * math.pi) + 1) / 2 * br) if on else 0
        lamps.append("%02x%02x%02x" % (int(255 * v), int(40 * v), int(200 * v)))
    return {"rgb": base64.b64encode(bytes(buf)).decode(), "lamps": lamps}


def validate(c: dict) -> list[str]:
    errs = []
    if not isinstance(c.get("outputs"), list) or not c["outputs"]:
        errs.append("outputs: at least one output is required")
    for i, o in enumerate(c.get("outputs") or []):
        if not o.get("name"):
            errs.append(f"outputs[{i}].name: required")
        if not o.get("host"):
            errs.append(f"outputs[{i}].host: required")
        if not isinstance(o.get("leds"), int) or o["leds"] <= 0:
            errs.append(f"outputs[{i}].leds: must be a positive integer")
    lay = c.get("layout", {})
    if lay.get("type") not in ("strip", "frame", "groups"):
        errs.append("layout.type: must be strip, frame or groups")
    n = sum(int(o.get("leds") or 0) for o in c.get("outputs") or [])
    if lay.get("type") == "frame":
        for v in lay.get("frame", {}).get("corners", []):
            if not (0 <= int(v or 0) < max(n, 1)):
                errs.append(f"layout.frame.corners: {v} out of range 0..{n - 1}")
    show = c.get("show", {})
    if not (1 <= int(show.get("fps") or 0) <= 120):
        errs.append("show.fps: must be 1..120")
    return errs


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quieter
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj).encode())

    def _body(self):
        ln = int(self.headers.get("Content-Length") or 0)
        if not ln:
            return {}
        return json.loads(self.rfile.read(ln) or b"{}")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PUT,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _static(self, rel: str):
        p = (WEB_DIR / rel).resolve()
        if WEB_DIR not in p.parents and p != WEB_DIR or not p.is_file():
            return self._json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix == ".js":
            ctype = "application/javascript"
        self._send(200, p.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith(("text", "application/j")) else ""))

    def do_GET(self):
        path = self.path.split("?")[0]
        with LOCK:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/state":
                return self._json(state())
            if path == "/api/config":
                return self._json(CONFIG)
            if path == "/api/effects":
                dis = set(CONFIG["show"]["disabled_effects"])
                return self._json([{**e, "enabled": e["id"] not in dis} for e in EFFECTS])
            if path == "/api/geometry":
                return self._json(geometry())
            if path == "/api/frame":
                return self._json(frame())
            if path == "/api/audio_devices":
                return self._json([{"id": "hw:0", "name": "USB Audio CODEC", "inputs": 2},
                                   {"id": "hw:1", "name": "Line In", "inputs": 1}])
            if path == "/api/health":
                return self._json({"ok": True})
            if path == "/api/spotify/status":
                return self._json(spotify_status())
            if path == "/api/recognition/status":
                return self._json(recognition_status())
            # serve other panel files directly at / too
            if not path.startswith("/api/"):
                return self._static(path.lstrip("/"))
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = self.path.split("?")[0]
        body = self._body()
        with LOCK:
            if path == "/api/on":
                CONFIG["show"]["enabled"] = True
                return self._json(state())
            if path == "/api/off":
                CONFIG["show"]["enabled"] = False
                return self._json(state())
            if path.startswith("/api/effects/"):
                eid = path.rsplit("/", 1)[1]
                if not any(e["id"] == eid for e in EFFECTS):
                    return self._json({"ok": False, "error": "unknown effect"}, 404)
                dis = set(CONFIG["show"]["disabled_effects"])
                (dis.discard if body.get("enabled") else dis.add)(eid)
                CONFIG["show"]["disabled_effects"] = sorted(dis)
                return self._json({"ok": True})
            if path == "/api/preview":
                PREVIEW["effect"] = body.get("effect")
                PREVIEW["until"] = time.time() + float(body.get("seconds") or 10)
                return self._json({"ok": True})
            if path == "/api/model/update":
                MODEL["result"] = "up_to_date"
                return self._json({"ok": True, "model": MODEL})
            if path == "/api/test_layout":
                return self._json({"ok": True})
            if path == "/api/brightness":
                CONFIG["show"]["brightness"] = max(0, min(255, int(body.get("value", 255))))
                return self._json({"ok": True})
            if path == "/api/media":
                return self._json({"ok": True})
            if path == "/api/spotify/auth_url":
                cid = body.get("client_id")
                if isinstance(cid, str) and cid.strip():
                    CONFIG.setdefault("spotify", {"client_id": "", "poll_s": 3})["client_id"] = cid.strip()
                if not CONFIG.get("spotify", {}).get("client_id"):
                    return self._json({"ok": False, "errors": ["Spotify client_id is not set"]}, 400)
                url = ("https://accounts.spotify.com/authorize?client_id=" + CONFIG["spotify"]["client_id"]
                       + "&response_type=code&redirect_uri=" + SPOTIFY_REDIRECT)
                return self._json({"ok": True, "url": url, "redirect_uri": SPOTIFY_REDIRECT})
            if path == "/api/spotify/callback":
                if "code=" not in str(body.get("url", "")):
                    return self._json({"ok": False, "errors": ["no code= in the address"]}, 400)
                SPOTIFY.update(connected=True, last_error=None, last_poll=time.time())
                return self._json({"ok": True, **spotify_status()})
            if path == "/api/spotify/disconnect":
                SPOTIFY.update(connected=False, last_poll=None)
                return self._json({"ok": True, **spotify_status()})
        self._json({"error": "not found"}, 404)

    def do_PUT(self):
        if self.path.split("?")[0] != "/api/config":
            return self._json({"error": "not found"}, 404)
        new = self._body()
        errs = validate(new)
        if errs:
            return self._json({"ok": False, "errors": errs})
        with LOCK:
            CONFIG.clear()
            CONFIG.update(copy.deepcopy(new))
        self._json({"ok": True})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8793)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    print(f"Mock DropLight on http://{a.host}:{a.port}/ (serving {WEB_DIR})")
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
