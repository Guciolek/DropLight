"""Single-colour lamps: choreography, outputs (BleBox HTTP faked, UDP to a local socket), engine + API."""
import socket
import time

import numpy as np
import pytest

from conftest import base_config
from droplight import config as cfgmod
from droplight import geometry as geomod
from droplight.api import create_app
from droplight.effects import PALETTES
from droplight.engine import Engine
from droplight.lamps import BleBoxLamp, LampManager, lamp_color
from droplight.sequencer import LayoutTest, Sequencer


def _seq(part, bpm=120.0):
    cfg = base_config(60)
    s = Sequencer(geomod.from_config(cfg), seed=1)
    s.bpm = bpm
    s._new_part(part, 0.0)
    s.hit_t, s.burst_s = -100.0, 0.0
    return s


def _beat(s, k, period=0.5):
    s.event({"type": "beat", "t": k * period, "beat": k % 4 + 1, "bar": k // 4, "bpm": 120.0, "timbre": None})


def test_drop_alternates_left_right():
    s = _seq("drop")
    lit = {"left": [], "right": [], "center": []}
    for k in range(8):
        _beat(s, k)
        t = k * 0.5 + 0.05                                   # just after the beat
        s.render(t)
        for role in lit:
            lit[role].append(max(lamp_color(s, role, t)) > 150)
    # beats 1..4: left on 1 and 3, right on 2 and 4, both on 1
    assert lit["left"][:4] == [True, False, True, False]
    assert lit["right"][:4] == [True, True, False, True]
    assert all(lit["center"])


def test_pause_off_and_calm_dim():
    s = _seq("pause")
    _beat(s, 0)
    assert lamp_color(s, "left", 0.1) == (0, 0, 0)
    s = _seq("calm")
    _beat(s, 0)
    pal_max = max(max(c) for c in PALETTES[s.palette])
    for t in np.linspace(0, 20, 41):
        c = lamp_color(s, "left", float(t))
        assert max(c) <= 0.66 * pal_max + 1
    # anti-phase: left and right are not the same colour all the time
    diff = [lamp_color(s, "left", float(t)) != lamp_color(s, "right", float(t)) for t in np.linspace(0, 20, 41)]
    assert sum(diff) > 20


def test_drop_entry_white_flash():
    s = _seq("calm")
    _beat(s, 0)
    s._new_part("drop", 1.0)
    c = lamp_color(s, "right", 1.02)
    assert min(c) > 200                                       # nearly white


def test_udp_group_and_brightness(udp_sink):
    port = udp_sink.getsockname()[1]
    m = LampManager([{"name": "L", "type": "udp_rgb", "host": "127.0.0.1", "port": port, "role": "left"},
                     {"name": "R", "type": "udp_rgb", "host": "127.0.0.1", "port": port, "role": "right"}])
    m.send([(255, 0, 0), (0, 100, 200)], brightness=128)
    data, _ = udp_sink.recvfrom(100)
    assert data == bytes([128, 0, 0, 0, 50, 100])
    m.close()


class FakeHttp:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def __call__(self, url, data=None, timeout=2.0):
        self.calls.append((url, data))
        if self.fail:
            raise OSError("unreachable")
        if url.endswith("/api/rgbw/state"):
            return {"rgbw": {"desiredColor": "102030", "effectID": 0}}
        return {}


def _wait(cond, s=2.0):
    t0 = time.time()
    while time.time() - t0 < s:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_blebox_worker_dedup_and_restore():
    http = FakeHttp()
    lamp = BleBoxLamp("L", "lamp.local", max_fps=50, http=http)
    lamp.remember()
    assert lamp.saved == {"desiredColor": "102030", "effectID": 0}
    lamp.set((255, 0, 0))
    assert _wait(lambda: lamp.sent == 1)
    assert http.calls[-1][1]["rgbw"]["desiredColor"] == "ff0000"
    for _ in range(10):                                       # unchanged colour: not re-sent
        lamp.set((255, 1, 0))
        time.sleep(0.01)
    time.sleep(0.1)
    assert lamp.sent == 1
    lamp.set((0, 0, 255))
    assert _wait(lambda: lamp.sent == 2)
    lamp.restore()
    assert http.calls[-1][1]["rgbw"]["desiredColor"] == "102030"
    lamp.close()


def test_blebox_never_blocks_and_backs_off():
    http = FakeHttp(fail=True)
    lamp = BleBoxLamp("L", "lamp.local", max_fps=50, http=http)
    t0 = time.perf_counter()
    for i in range(100):
        lamp.set((i, 0, 0))
    assert time.perf_counter() - t0 < 0.05                    # set() only stores the colour
    time.sleep(0.5)
    assert 1 <= len(http.calls) <= 3                          # backs off after errors
    assert lamp.errors >= 1
    lamp.close()


def test_config_validation():
    cfg = cfgmod.default_config()
    cfg["lamps"] = [{"name": "A", "type": "blebox", "host": "x", "role": "left"},
                    {"name": "A", "type": "nope", "role": "up"},
                    {"name": "W", "type": "wled", "host": "y"}]
    errs = " ".join(cfgmod.validate(cfgmod.merge_defaults(cfg)))
    assert "duplicate" in errs and "lamps[1].type" in errs and "lamps[1].role" in errs and "lamps[2].leds" in errs
    cfg["lamps"] = [{"name": "A", "type": "blebox", "host": "x", "role": "left"},
                    {"name": "W", "type": "wled", "host": "y", "leds": 30, "role": "right"}]
    assert cfgmod.validate(cfgmod.merge_defaults(cfg)) == []


def test_layout_test_lights_lamps_one_by_one():
    g = geomod.from_config(base_config(60))
    lt = LayoutTest(g, 0.0, n_lamps=2)
    t_l = LayoutTest.CORNER_S * len(g.CORNERS) + LayoutTest.SWEEP_S
    assert lt.lamp_colors(t_l - 0.1) == [(0, 0, 0), (0, 0, 0)]
    a, b = lt.lamp_colors(t_l + 0.1)
    assert a != (0, 0, 0) and b == (0, 0, 0)
    a, b = lt.lamp_colors(t_l + LayoutTest.LAMP_S + 0.1)
    assert a == (0, 0, 0) and b != (0, 0, 0)
    assert lt.active(t_l + 2 * LayoutTest.LAMP_S - 0.1)


@pytest.fixture
def lamp_engine(udp_sink):
    s2 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s2.bind(("127.0.0.1", 0))
    s2.settimeout(0.5)
    cfg = base_config(60, port=udp_sink.getsockname()[1], host="127.0.0.1")
    cfg["lamps"] = [{"name": "L", "type": "udp_rgb", "host": "127.0.0.1", "port": s2.getsockname()[1],
                     "role": "left"},
                    {"name": "R", "type": "udp_rgb", "host": "127.0.0.1", "port": s2.getsockname()[1],
                     "role": "right"}]
    eng = Engine(cfg, fetcher=None, seed=0, use_model=False)
    eng.lamp_sock = s2
    yield eng
    eng.stop()
    s2.close()


async def test_engine_sends_lamps_and_api(lamp_engine, aiohttp_client, tmp_path):
    eng = lamp_engine
    eng.start_preview("wave_up", seconds=5)
    now = time.monotonic()
    for i in range(10):
        eng.tick(now + 0.03 * i)
    data, _ = eng.lamp_sock.recvfrom(100)
    assert len(data) == 6
    client = await aiohttp_client(create_app(eng, web_dir=tmp_path / "no-web"))
    f = await (await client.get("/api/frame")).json()
    assert len(f["lamps"]) == 2 and all(len(h) == 6 for h in f["lamps"])
    st = await (await client.get("/api/state")).json()
    assert st["lamps"] == 2
    r = await client.put("/api/config", json={**eng.get_config(), "lamps": []})
    assert r.status == 200 and len(eng.lamps) == 0
    f = await (await client.get("/api/frame")).json()
    assert f["lamps"] == []
