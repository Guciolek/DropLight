"""Spotify now-playing: PKCE login, callback, token storage / refresh, polling into the media pipeline (mock HTTP)."""
import base64
import hashlib
import json
import os
import stat
import urllib.parse

import pytest

from conftest import base_config
from droplight.api import create_app
from droplight.engine import Engine
from droplight.sources import spotify as sp


class FakeSpotify:
    """Fake accounts.spotify.com + api.spotify.com."""

    def __init__(self):
        self.calls = []
        self.challenge = None
        self.access = "AT1"
        self.n_tokens = 0
        self.playing = None          # None -> 204
        self.expire_next = False

    def __call__(self, method, url, data=None, headers=None, timeout=15):
        self.calls.append((method, url, data, headers))
        if url == sp.TOKEN_URL:
            if data["grant_type"] == "authorization_code":
                assert data["code"] == "CODE123" and data["redirect_uri"] == sp.REDIRECT_URI
                ch = base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).rstrip(b"=")
                if ch.decode() != self.challenge:
                    return 400, b'{"error":"invalid_grant","error_description":"code_verifier mismatch"}'
                self.n_tokens += 1
                return 200, json.dumps({"access_token": self.access, "expires_in": 3600,
                                        "refresh_token": "RT1"}).encode()
            if data["grant_type"] == "refresh_token":
                assert data["refresh_token"] == "RT1" and "client_secret" not in data
                self.n_tokens += 1
                self.access = f"AT{self.n_tokens}"
                return 200, json.dumps({"access_token": self.access, "expires_in": 3600}).encode()
        if url.startswith(sp.PLAYING_URL):
            if headers["Authorization"] != "Bearer " + self.access or self.expire_next:
                self.expire_next = False
                return 401, b'{"error":{"status":401,"message":"The access token expired"}}'
            if self.playing is None:
                return 204, b""
            return 200, json.dumps(self.playing).encode()
        return 404, b""


def playing(progress_ms=61_000, is_playing=True):
    return {"timestamp": 1_700_000_000_000, "progress_ms": progress_ms, "is_playing": is_playing,
            "currently_playing_type": "track",
            "item": {"type": "track", "name": "Tune", "duration_ms": 200_500, "uri": "spotify:track:abc",
                     "artists": [{"name": "Artist"}, {"name": "Guest"}], "external_ids": {"isrc": "XX1234567890"}}}


def _login(client, fake):
    url = client.auth_url()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert url.startswith(sp.AUTH_URL) and q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == [sp.REDIRECT_URI] and q["client_id"] == ["cid"]
    assert "user-read-currently-playing" in q["scope"][0]
    fake.challenge = q["code_challenge"][0]
    return q["state"][0]


def test_pkce_login_refresh_and_poll(tmp_path):
    fake = FakeSpotify()
    clock = {"t": 1000.0}
    tok = tmp_path / "cfg" / "spotify_token.json"
    c = sp.SpotifyClient("cid", tok, http=fake, clock=lambda: clock["t"])
    assert not c.connected
    state = _login(c, fake)
    with pytest.raises(sp.SpotifyError):
        c.callback(f"{sp.REDIRECT_URI}?code=CODE123&state=WRONG")
    with pytest.raises(sp.SpotifyError):
        c.callback(f"{sp.REDIRECT_URI}?error=access_denied&state={state}")
    st = c.callback(f"{sp.REDIRECT_URI}?code=CODE123&state={state}")
    assert st["connected"] and c.connected
    assert stat.S_IMODE(os.stat(tok).st_mode) == 0o600
    assert json.loads(tok.read_text())["refresh_token"] == "RT1"
    # the same state cannot be used twice
    with pytest.raises(sp.SpotifyError):
        c.callback(f"{sp.REDIRECT_URI}?code=CODE123&state={state}")

    assert c.currently_playing() == {"state": "idle", "source": "spotify"}          # 204
    fake.playing = playing()
    m = c.currently_playing()
    assert m["title"] == "Tune" and m["artist"] == "Artist, Guest" and m["duration"] == 200.5
    assert m["position"] == 61.0 and m["state"] == "playing" and m["isrc"] == "XX1234567890"
    assert m["position_updated_at"] == 1000.0 and m["source"] == "spotify"
    # access token expired -> refreshed automatically (time based)
    clock["t"] += 4000
    m = c.currently_playing()
    assert m["title"] == "Tune" and fake.access == "AT2"
    # 401 (revoked early) -> one refresh + retry
    fake.expire_next = True
    assert c.currently_playing()["title"] == "Tune" and fake.access == "AT3"
    # a new client reads the stored refresh token
    c2 = sp.SpotifyClient("cid", tok, http=fake, clock=lambda: clock["t"])
    assert c2.connected and c2.currently_playing()["title"] == "Tune"
    c2.disconnect()
    assert not tok.exists() and not c2.connected


def test_parse_playing_ignores_podcasts():
    js = {"currently_playing_type": "episode", "is_playing": True, "item": {"type": "episode", "name": "Pod"}}
    assert sp.parse_playing(js, 0)["state"] == "idle"
    assert sp.parse_playing({**playing(), "is_playing": False}, 5)["state"] == "paused"


@pytest.fixture
def spotify_engine(tmp_path):
    fake = FakeSpotify()
    fetched = []

    def fetch(title, artist, duration, content_id, cache_dir, max_len, status, **kw):
        fetched.append((title, artist, duration, kw.get("isrc")))
        status("not_found")
        return None

    cfg = base_config(30)
    eng = Engine(cfg, config_path=str(tmp_path / "config.json"), fetcher=fetch, use_model=False, spotify_http=fake)
    eng.fake, eng.fetched = fake, fetched
    yield eng
    eng.stop()


async def test_spotify_api_flow(aiohttp_client, spotify_engine, tmp_path):
    eng, fake = spotify_engine, spotify_engine.fake
    client = await aiohttp_client(create_app(eng, web_dir=tmp_path / "no-web"))
    st = await (await client.get("/api/spotify/status")).json()
    assert st["configured"] is False and st["connected"] is False
    r = await client.post("/api/spotify/auth_url", json={})
    assert r.status == 400
    r = await (await client.post("/api/spotify/auth_url", json={"client_id": "cid"})).json()
    assert r["ok"] and r["redirect_uri"] == sp.REDIRECT_URI
    assert eng.get_config()["spotify"]["client_id"] == "cid"
    q = urllib.parse.parse_qs(urllib.parse.urlparse(r["url"]).query)
    fake.challenge = q["code_challenge"][0]
    bad = await client.post("/api/spotify/callback", json={"url": "http://127.0.0.1:8899/callback?code=X&state=no"})
    assert bad.status == 400 and (await bad.json())["ok"] is False
    r = await (await client.post("/api/spotify/callback", json={
        "url": f"http://127.0.0.1:8899/callback?code=CODE123&state={q['state'][0]}"})).json()
    assert r["ok"] and r["connected"]
    assert (tmp_path / "spotify_token.json").exists()

    # polling feeds the media pipeline
    fake.playing = playing()
    m = eng.poll_spotify()
    assert m["title"] == "Tune"
    s = (await (await client.get("/api/state")).json())["song"]
    assert s["title"] == "Tune" and s["identified_by"] == "spotify" and s["artist"] == "Artist, Guest"
    assert eng.fetched[0] == ("Tune", "Artist, Guest", 200.5, "XX1234567890")
    st = await (await client.get("/api/state")).json()
    assert st["sources"]["spotify"] is True
    # Spotify stops -> song cleared; a Home Assistant song is not cleared by Spotify's "nothing playing"
    fake.playing = None
    eng.poll_spotify()
    assert eng.state()["song"]["title"] is None
    eng.media({"title": "HA song", "state": "playing", "entity_id": "media_player.tv", "duration": 100})
    eng.poll_spotify()
    assert eng.state()["song"]["title"] == "HA song"
    assert eng.state()["song"]["identified_by"] == "home_assistant"
    r = await (await client.post("/api/spotify/disconnect")).json()
    assert r["ok"] and r["connected"] is False and not (tmp_path / "spotify_token.json").exists()
