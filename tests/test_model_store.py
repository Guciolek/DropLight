"""The AI model: shipped file, verified download, fallbacks, status and the update button. HTTP only on localhost."""
import functools
import hashlib
import http.server
import json
import shutil
import threading
import time

import numpy as np
import pytest

from conftest import base_config, synthetic_track
from droplight import model_store as ms
from droplight.api import create_app
from droplight.engine import Engine
from droplight.model_ai import DEFAULT_MODEL, ModelAI


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture
def release(tmp_path):
    """A fake GitHub release: publish(version, data=None, **info overrides); .url"""
    root = tmp_path / "release"
    root.mkdir()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    class R:
        url = f"http://127.0.0.1:{srv.server_port}"

        @staticmethod
        def publish(version, data=None, **kw):
            data = DEFAULT_MODEL.read_bytes() if data is None else data
            (root / "model_live.npz").write_bytes(data)
            info = {"version": version, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "format": 1}
            (root / "model.json").write_text(json.dumps({**info, **kw}))

    yield R
    srv.shutdown()
    srv.server_close()


def store(tmp_path, url="http://127.0.0.1:9", bundled=DEFAULT_MODEL):
    return ms.ModelStore(base_url=url, folder=tmp_path / "m", bundled=bundled)


def test_shipped_model_matches_its_description(tmp_path):
    info = ms.read_info(DEFAULT_MODEL.with_name("model.json"))
    assert info["sha256"] == ms.sha256(DEFAULT_MODEL) and info["size"] == DEFAULT_MODEL.stat().st_size
    s = store(tmp_path)
    m = s.load()
    assert m.H == 384 and s.status() == {"status": "loaded", "source": "bundled", "version": info["version"],
                                         "progress": None, "error": None, "result": None}
    # six independent networks of 64 side by side: no weights between them
    for g in range(3):
        W = m.Wh[g * m.H:(g + 1) * m.H].copy()
        for k in range(6):
            W[k * 64:(k + 1) * 64, k * 64:(k + 1) * 64] = 0
        assert not W.any()


def test_shipped_model_hears_the_drop():
    m, y, beat = ModelAI(), synthetic_track(), int(44100 * 60 / 128)
    res, nxt = [], beat
    for i in range(0, len(y) - 512, 512):
        if i >= nxt:
            m.beat()
            nxt += beat
        r = m.block(y[i:i + 512])
        if r:
            res.append((i / 44100, r["drop"]))
    t, p = np.array(res).T
    assert np.isfinite(p).all() and p[(t > 60) & (t < 88)].mean() > p[t < 28].mean() + 0.2


def test_download_verifies_and_replaces(tmp_path, release):
    s = store(tmp_path, release.url)
    s.load()
    release.publish("2000.1.1")
    assert s.download() is False and s.status()["result"] == "up_to_date"
    release.publish("2999.1.1")
    assert s.download() is True and s.load() is not None
    assert (s.source, s.version, s.status()["result"]) == ("downloaded", "2999.1.1", "updated")
    s2 = store(tmp_path)                                    # after a restart, offline
    assert s2.load() is not None and s2.source == "downloaded"
    s2.downloaded.write_bytes(b"broken")                    # damaged later: the shipped model takes over
    assert s2.load() is not None and s2.source == "bundled" and s2.status()["status"] == "fallback"


@pytest.mark.parametrize("kw,code", [
    ({"sha256": "0" * 64}, "checksum"), ({"size": 10}, "invalid"), ({"format": 99}, "too_new"),
    ({"size": 10 ** 9}, "server"), ({"data": b"not a model"}, "invalid"),
])
def test_bad_downloads_change_nothing(tmp_path, release, kw, code):
    s = store(tmp_path, release.url)
    s.load()
    release.publish("2999.1.1", **kw)
    with pytest.raises(ms.ModelError) as e:
        s.download()
    assert e.value.code == code == s.status()["error"] and s.status()["status"] == "loaded"
    assert not s.downloaded.exists() and s.load() is not None and s.source == "bundled"


def test_missing_shipped_model_offline_and_online(tmp_path, release, capsys):
    gone = tmp_path / "nothing" / "model_live.npz"
    s = store(tmp_path, bundled=gone)
    assert ms.check(s) == 1 and s.status()["status"] == "fallback" and s.status()["error"] == "offline"
    assert "not available" in capsys.readouterr().out
    release.publish("2026.1.1")
    s = store(tmp_path, release.url, bundled=gone)
    assert ms.check(s) == 0 and s.source == "downloaded"


def test_download_that_replaces_a_broken_shipped_model_counts_as_working(tmp_path, release):
    broken = tmp_path / "pkg" / "model_live.npz"
    broken.parent.mkdir()
    broken.write_bytes(b"broken")
    shutil.copyfile(DEFAULT_MODEL.with_name("model.json"), broken.with_name("model.json"))
    shipped = ms.read_info(broken.with_name("model.json"))["version"]
    s = store(tmp_path, release.url, bundled=broken)
    assert s.load() is None and s.status()["status"] == "fallback"
    release.publish(shipped)                                # the same version as the damaged file
    assert s.download() is True and s.load() is not None
    assert (s.source, s.version, s.status()["status"]) == ("downloaded", shipped, "loaded")
    s = store(tmp_path, bundled=broken)                     # after a restart, offline
    assert s.load() is not None and s.status()["status"] == "loaded"
    assert s.load(str(tmp_path / "own.npz")) is not None    # your own file is missing: still a fallback
    assert (s.source, s.status()["status"]) == ("downloaded", "fallback")
    meta = json.loads((s.dir / "model.json").read_text())   # an older download is only a stand-in
    (s.dir / "model.json").write_text(json.dumps({**meta, "version": "2000.1.1"}))
    assert s.load() is not None and (s.version, s.status()["status"]) == ("2000.1.1", "fallback")


def test_custom_model_and_fallback(tmp_path):
    own = tmp_path / "own.npz"
    shutil.copyfile(DEFAULT_MODEL, own)
    s = store(tmp_path)
    assert s.load(str(own)) is not None and (s.source, s.status()["status"]) == ("custom", "loaded")
    own.write_bytes(b"x")
    assert s.load(str(own)) is not None and (s.source, s.status()["status"]) == ("bundled", "fallback")


def wait_for(fn, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return False


def test_engine_without_a_model_plays_and_fetches_it(tmp_path, release, monkeypatch):
    monkeypatch.setenv("DROPLIGHT_MODEL_URL", release.url)
    monkeypatch.setattr(ms.ModelStore.__init__, "__defaults__", (None, None, tmp_path / "no" / "model_live.npz"))
    (tmp_path / "no").mkdir()                               # the shipped file is gone, its description is still there
    shutil.copyfile(DEFAULT_MODEL.with_name("model.json"), tmp_path / "no" / "model.json")
    release.publish(ms.read_info(tmp_path / "no" / "model.json")["version"])
    e = Engine(base_config(), fetcher=None, seed=0)
    assert e.model is None and e.state()["model"]["source"] is None
    assert e.state()["model"]["status"] == "fallback"
    e.feed(np.zeros(512, np.float32))                       # the beat rules work without it
    e.start(audio=False, lights=False)
    try:
        assert wait_for(lambda: e.model is not None)
        assert e.state()["model"]["source"] == "downloaded" and e._mel_frame in e.model.mel_listeners
        assert e.state()["model"]["status"] == "loaded"     # the panel shows "Working" without a restart
        e.feed(np.zeros(512, np.float32))
    finally:
        e.stop()


async def test_update_button(aiohttp_client, tmp_path, release, monkeypatch):
    import asyncio
    monkeypatch.setenv("DROPLIGHT_MODEL_URL", release.url)
    release.publish("2999.1.1")
    e = Engine(base_config(), fetcher=None, seed=0)
    old = e.model
    c = await aiohttp_client(create_app(e, web_dir=tmp_path))
    r = await c.post("/api/model/update")
    assert r.status == 200 and (await r.json())["ok"] is True
    for _ in range(500):
        st = (await (await c.get("/api/state")).json())["model"]
        if st["source"] == "downloaded" and e.model is not old:
            break
        await asyncio.sleep(0.02)
    assert st["version"] == "2999.1.1" and st["result"] == "updated" and e.model is not old
    e.cfg["model_path"] = "/somewhere/own.npz"
    assert (await c.post("/api/model/update")).status == 409
    e.stop()
