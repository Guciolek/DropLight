"""API smoke tests with the aiohttp test client. DDP goes only to a local UDP socket."""
import base64
import copy
import json

import numpy as np
import pytest

from conftest import base_config
from droplight import config as cfgmod
from droplight.api import create_app
from droplight.engine import Engine
from droplight.outputs import OutputManager, ddp_packets


@pytest.fixture
def engine(tmp_path, udp_sink):
    port = udp_sink.getsockname()[1]
    cfg = base_config(60, port=port, host="127.0.0.1")
    path = tmp_path / "config.json"
    calls = []

    def fake_fetch(title, artist, duration, content_id, cache_dir, max_len, status):
        calls.append(title)
        status("searching")
        status("not_found")
        return None

    eng = Engine(cfg, config_path=str(path), fetcher=fake_fetch, seed=0)
    eng.fetch_calls = calls
    yield eng
    eng.stop()


@pytest.fixture
async def client(aiohttp_client, engine, tmp_path):
    return await aiohttp_client(create_app(engine, web_dir=tmp_path / "no-web"))


async def test_state_and_health(client):
    r = await client.get("/api/health")
    assert r.status == 200 and await r.json() == {"ok": True}
    r = await client.get("/api/state")
    st = await r.json()
    for k in ("enabled", "part", "bpm", "effect", "palette", "character", "audio_level", "ai_drop", "song", "version"):
        assert k in st
    assert set(st["song"]) >= {"title", "artist", "source", "synced", "confidence", "position", "status"}
    assert r.headers["Access-Control-Allow-Origin"] == "*"
    r = await client.options("/api/config")
    assert r.status == 204 and "PUT" in r.headers["Access-Control-Allow-Methods"]


async def test_on_off_brightness(client, engine, tmp_path):
    st = await (await client.post("/api/on")).json()
    assert st["enabled"] is True
    assert json.loads((tmp_path / "config.json").read_text())["show"]["enabled"] is True
    st = await (await client.post("/api/off")).json()
    assert st["enabled"] is False
    r = await client.post("/api/brightness", json={"value": 77})
    assert r.status == 200 and engine.cfg["show"]["brightness"] == 77
    r = await client.post("/api/brightness", json={"value": 300})
    assert r.status == 400


async def test_effects_toggle(client, engine):
    effs = await (await client.get("/api/effects")).json()
    assert len(effs) == 33
    cur = next(e for e in effs if e["id"] == "curtain")
    assert cur["group"] == "drop" and cur["name"]["en"] == "Curtain" and cur["enabled"] is True
    r = await client.post("/api/effects/curtain", json={"enabled": False})
    assert r.status == 200 and (await r.json())["enabled"] is False
    effs = await (await client.get("/api/effects")).json()
    assert next(e for e in effs if e["id"] == "curtain")["enabled"] is False
    assert "curtain" in engine.cfg["show"]["disabled_effects"] and "curtain" in engine.seq.disabled
    r = await client.post("/api/effects/curtain", json={"enabled": True})
    assert "curtain" not in engine.cfg["show"]["disabled_effects"]
    assert (await client.post("/api/effects/nope", json={"enabled": True})).status == 404
    assert (await client.post("/api/effects/curtain", json={})).status == 400


async def test_config_get_put(client, engine, tmp_path):
    cfg = await (await client.get("/api/config")).json()
    assert cfg["outputs"][0]["leds"] == 60
    new = copy.deepcopy(cfg)
    new["outputs"][0]["leds"] = 210
    new["layout"] = {"type": "frame", "frame": {"corners": [3, 35, 108, 140], "bottom_center": 177}}
    new["show"]["fps"] = 30
    r = await client.put("/api/config", json=new)
    assert r.status == 200 and await r.json() == {"ok": True}
    assert engine.geo.n == 210 and engine.geo.kind == "frame"
    geo = await (await client.get("/api/geometry")).json()
    assert geo["n"] == 210 and len(geo["xy"]) == 210 and geo["corners"] == [3, 35, 108, 140]
    assert json.loads((tmp_path / "config.json").read_text())["outputs"][0]["leds"] == 210
    bad = copy.deepcopy(new)
    bad["layout"]["frame"]["corners"] = [3, 35, 108, 999]
    bad["show"]["brightness"] = -1
    r = await client.put("/api/config", json=bad)
    body = await r.json()
    assert r.status == 400 and body["ok"] is False and len(body["errors"]) == 2
    assert engine.geo.n == 210                                   # unchanged
    r = await client.put("/api/config", data="not json", headers={"Content-Type": "application/json"})
    assert r.status == 400


async def test_preview_and_frame(client, engine, udp_sink):
    r = await client.post("/api/preview", json={"effect": "curtain", "seconds": 2, "bpm": 128})
    assert r.status == 200 and (await r.json())["ok"] is True
    st = await (await client.get("/api/state")).json()
    assert st["effect"] == "curtain" and st["preview"] == "curtain"
    for _ in range(5):
        engine.tick()
    # preview frames are sent even while the show is off - to the local test socket only
    pkt, _ = udp_sink.recvfrom(4096)
    assert pkt[0] == 0x41 and len(pkt) == 10 + 60 * 3
    fr = await (await client.get("/api/frame")).json()
    raw = base64.b64decode(fr["rgb"])
    assert len(raw) == 60 * 3 and any(raw)
    assert (await client.post("/api/preview", json={"effect": "bogus"})).status == 404
    r = await client.post("/api/test_layout")
    assert (await r.json())["ok"] is True
    f = engine.tick()
    assert tuple(f[0]) == (255, 0, 0)


async def test_media(client, engine):
    import asyncio
    body = {"title": "Some Song", "artist": "Someone", "duration": 200, "position": 10, "position_updated_at": 1.0,
            "state": "playing", "content_id": "", "entity_id": "media_player.test"}
    r = await client.post("/api/media", json=body)
    assert await r.json() == {"ok": True}
    for _ in range(50):
        st = await (await client.get("/api/state")).json()
        if st["song"]["status"] == "not_found":
            break
        await asyncio.sleep(0.02)
    assert st["song"]["title"] == "Some Song" and st["song"]["status"] == "not_found"
    assert st["song"]["source"] == "live" and st["song"]["synced"] is False
    await client.post("/api/media", json=body)                # same song again: no new fetch
    assert engine.fetch_calls == ["Some Song"]
    await client.post("/api/media", json={"state": "off"})
    st = await (await client.get("/api/state")).json()
    assert st["song"]["title"] is None and st["song"]["status"] == "idle"


async def test_index_placeholder_and_devices(client):
    r = await client.get("/")
    assert r.status == 200 and "DropLight" in await r.text()
    devs = await (await client.get("/api/audio_devices")).json()
    assert isinstance(devs, list) and devs[0]["id"] == "default"
    assert (await client.get("/static/../../etc/passwd")).status == 404


async def test_serves_web_dir(aiohttp_client, engine, tmp_path):
    w = tmp_path / "web"
    w.mkdir()
    (w / "index.html").write_text("<html>panel</html>")
    (w / "app.js").write_text("console.log(1)")
    c = await aiohttp_client(create_app(engine, web_dir=w))
    assert "panel" in await (await c.get("/")).text()
    assert (await c.get("/static/app.js")).status == 200
    assert (await c.get("/app.js")).status == 200


# ---------------------------------------------------------------- DDP
def test_ddp_split_and_offsets(udp_sink):
    data = bytes(range(256)) * 6 + bytes(1000 * 3 - 1536)         # 1000 LEDs
    pk = ddp_packets(data, seq=5, offset_leds=10)
    assert len(pk) == 3
    for i, p in enumerate(pk):
        assert p[1] == 5 and p[2] == 0x01 and p[3] == 0x01
        off = int.from_bytes(p[4:8], "big")
        ln = int.from_bytes(p[8:10], "big")
        assert off == 30 + i * 480 * 3 and ln == len(p) - 10
        assert p[0] == (0x41 if i == 2 else 0x40)
    assert b"".join(p[10:] for p in pk) == data

    port = udp_sink.getsockname()[1]
    outs = [{"name": "a", "host": "127.0.0.1", "port": port, "leds": 30, "start": 0, "wled_json": False},
            {"name": "b", "host": "127.0.0.1", "port": port, "leds": 500, "start": 7, "wled_json": False},
            {"name": "c", "host": "", "port": port, "leds": 5}]
    m = OutputManager(outs)
    frame = np.full((535, 3), 200, np.uint8)
    frame[30:] = 100
    m.send(frame, brightness=128)
    got = [udp_sink.recvfrom(4096)[0] for _ in range(3)]
    m.close()
    assert len(got[0]) == 10 + 90 and got[0][10] == 200 * 128 // 255
    assert int.from_bytes(got[1][4:8], "big") == 21 and got[1][0] == 0x40
    assert int.from_bytes(got[2][4:8], "big") == 21 + 1440 and got[2][0] == 0x41
    assert got[1][10] == 100 * 128 // 255
    with pytest.raises(OSError):
        udp_sink.recvfrom(4096)                                  # disabled output sent nothing


def test_config_defaults_and_validation(tmp_path):
    p = tmp_path / "c.json"
    cfg = cfgmod.load(p)
    assert p.exists() and cfgmod.validate(cfg) == []
    assert cfg["api"]["port"] == 8793 and cfg["scenario"]["max_length_s"] == 1200
    cfg["layout"]["type"] = "groups"
    cfg["layout"]["groups"] = [{"output": "nope", "from": 0, "to": 5}]
    assert any("unknown output" in e for e in cfgmod.validate(cfg))
    cfg["layout"]["groups"] = [{"output": "WLED", "from": 0, "to": 500}]
    assert any("from/to" in e for e in cfgmod.validate(cfg))
    cfg["layout"]["groups"] = [{"output": "WLED", "from": 0, "to": 59, "role": "left", "vertical": True}]
    assert cfgmod.validate(cfg) == []
    cfg["show"]["disabled_effects"] = ["nope"]
    cfg["show"]["palettes"] = ["fire", "x"]
    assert len(cfgmod.validate(cfg)) == 2


async def test_learning_export(client, engine, tmp_path):
    from test_learning import _fake_learning_dir
    learn = tmp_path / "data" / "learning"
    engine.learning.configure({"enabled": True, "dir": str(learn), "max_gb": 1})
    engine.cfg["learning"]["dir"] = str(learn)
    r = await client.get("/api/learning/export")
    assert r.status == 404
    _fake_learning_dir(learn)
    engine.learning._share_cache = None
    r = await client.get("/api/learning/export")
    assert r.status == 200 and r.content_type == "application/zip"
    assert "attachment" in r.headers["Content-Disposition"]
    info = json.loads(r.headers["X-DropLight-Package"])
    assert info["files"] == 4 and info["labels"] == 1
    assert len(await r.read()) > 1000
    assert (await client.get("/api/learning/export")).status == 404
