"""Spotify now-playing without Home Assistant (Web API, Authorization Code + PKCE with your own client id).

Flow (panel): ``auth_url()`` -> the user opens the URL, logs in, Spotify redirects to
``http://127.0.0.1:8899/callback?code=...`` (nothing listens there - the browser shows an error page, which is
fine) -> the user pastes that final address-bar URL -> ``callback(url)`` exchanges the code for tokens.
The refresh token is stored in a file with mode 600 next to the config; access tokens are refreshed
automatically. :meth:`SpotifyClient.currently_playing` returns a ``POST /api/media``-like dict.

Only the now-playing info (title, artists, duration, progress, ISRC) is read; Spotify audio is never accessed.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("droplight.spotify")

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
PLAYING_URL = "https://api.spotify.com/v1/me/player/currently-playing"
REDIRECT_URI = "http://127.0.0.1:8899/callback"
SCOPES = "user-read-currently-playing user-read-playback-state"


class SpotifyError(Exception):
    pass


def urllib_http(method, url, data=None, headers=None, timeout=15):
    """(status, body bytes). data: dict -> form-encoded."""
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
    h = dict(headers or {})
    if isinstance(data, dict):
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read() or b""


def pkce_pair():
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class SpotifyClient:
    def __init__(self, client_id="", token_path="~/.config/droplight/spotify_token.json", http=urllib_http,
                 clock=time.time, redirect_uri=REDIRECT_URI):
        self.client_id = (client_id or "").strip()
        self.token_path = os.path.expanduser(str(token_path))
        self.http = http
        self.clock = clock
        self.redirect_uri = redirect_uri
        self._pending = {}                 # state -> (verifier, created)
        self._tok = self._load()
        self.lock = threading.Lock()
        self.last_error = None
        self.last_poll = None

    # ------------------------------------------------------------ token storage
    def _load(self):
        try:
            with open(self.token_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _store(self):
        os.makedirs(os.path.dirname(self.token_path) or ".", exist_ok=True)
        tmp = self.token_path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._tok, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.token_path)

    @property
    def connected(self):
        return bool(self._tok.get("refresh_token"))

    def status(self) -> dict:
        return {"configured": bool(self.client_id), "connected": self.connected,
                "redirect_uri": self.redirect_uri, "last_error": self.last_error,
                "last_poll": self.last_poll}

    def disconnect(self):
        self._tok = {}
        self._pending.clear()
        try:
            os.remove(self.token_path)
        except FileNotFoundError:
            pass

    # ------------------------------------------------------------ OAuth (Authorization Code + PKCE)
    def auth_url(self) -> str:
        if not self.client_id:
            raise SpotifyError("spotify.client_id is not set")
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(16)
        now = self.clock()
        self._pending = {k: v for k, v in self._pending.items() if now - v[1] < 3600}
        self._pending[state] = (verifier, now)
        q = {"client_id": self.client_id, "response_type": "code", "redirect_uri": self.redirect_uri,
             "code_challenge_method": "S256", "code_challenge": challenge, "state": state, "scope": SCOPES}
        return AUTH_URL + "?" + urllib.parse.urlencode(q)

    def callback(self, url: str):
        """url: the final address-bar URL after login (or just its query string)."""
        url = (url or "").strip()
        qs = urllib.parse.urlparse(url).query if "?" in url else url.lstrip("?")
        q = urllib.parse.parse_qs(qs)
        if "error" in q:
            raise SpotifyError("Spotify: " + q["error"][0])
        code, state = (q.get("code") or [None])[0], (q.get("state") or [None])[0]
        if not code:
            raise SpotifyError("no 'code' in the pasted address")
        if state not in self._pending:
            raise SpotifyError("unknown or expired login attempt - click 'Connect Spotify' again")
        verifier, _ = self._pending.pop(state)
        self._token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
                             "client_id": self.client_id, "code_verifier": verifier})
        return self.status()

    def _token_request(self, data):
        st, body = self.http("POST", TOKEN_URL, data)
        try:
            js = json.loads(body.decode() or "{}")
        except ValueError:
            js = {}
        if st != 200 or "access_token" not in js:
            raise SpotifyError(f"token request failed ({st}): {js.get('error_description') or js.get('error') or ''}")
        tok = dict(self._tok)
        tok["access_token"] = js["access_token"]
        tok["expires_at"] = self.clock() + float(js.get("expires_in", 3600)) - 30
        if js.get("refresh_token"):
            tok["refresh_token"] = js["refresh_token"]
        self._tok = tok
        self._store()

    def refresh(self):
        if not self.connected:
            raise SpotifyError("not connected")
        self._token_request({"grant_type": "refresh_token", "refresh_token": self._tok["refresh_token"],
                             "client_id": self.client_id})

    def access_token(self):
        if not self._tok.get("access_token") or self.clock() >= float(self._tok.get("expires_at", 0)):
            self.refresh()
        return self._tok["access_token"]

    # ------------------------------------------------------------ now playing
    def currently_playing(self) -> dict | None:
        """Media dict for Engine.media() ('state' idle when nothing plays) or None on an error."""
        with self.lock:
            for attempt in (0, 1):
                t0 = self.clock()
                st, body = self.http("GET", PLAYING_URL + "?additional_types=track",
                                     headers={"Authorization": "Bearer " + self.access_token()})
                t1 = self.clock()
                if st == 401 and attempt == 0:
                    self.refresh()
                    continue
                break
            self.last_poll = t1
            if st == 204 or (st == 200 and not body):
                self.last_error = None
                return {"state": "idle", "source": "spotify"}
            if st != 200:
                self.last_error = f"HTTP {st}"
                if st == 429:
                    log.info("Spotify rate limit")
                return None
            self.last_error = None
            js = json.loads(body.decode())
        return parse_playing(js, (t0 + t1) / 2)


def parse_playing(js: dict, now: float) -> dict:
    item = js.get("item") or {}
    if not item or js.get("currently_playing_type") not in (None, "track") or item.get("type") not in (None, "track"):
        return {"state": "idle", "source": "spotify"}
    prog = js.get("progress_ms")
    return {
        "title": item.get("name") or "",
        "artist": ", ".join(a.get("name", "") for a in item.get("artists") or [] if a),
        "duration": (item.get("duration_ms") or 0) / 1000.0 or None,
        "position": None if prog is None else prog / 1000.0,
        "position_updated_at": now,
        "state": "playing" if js.get("is_playing") else "paused",
        "isrc": ((item.get("external_ids") or {}).get("isrc") or ""),
        "content_id": item.get("uri") or "",
        "source": "spotify",
        "spotify_timestamp": js.get("timestamp"),
    }
