"""Real-time behaviour: scheduling, blocking calls, watchdogs, races and repeated messages."""
import logging
import re
import stat
import subprocess
import sys
import threading
import time

import numpy as np
import pytest

from conftest import base_config
from droplight import audio as audiomod
from droplight import layers, outputs, runtime
from droplight.analysis import CALM, HOP, PAUSE, Analyzer
from droplight.engine import Engine
from droplight.lamps import LampManager
from droplight.scenario import PERIOD, ScenarioTracker


def make_engine(tmp_path, **kw):
    cfg = base_config()
    cfg["scenario"]["cache_dir"] = str(tmp_path / "cache")
    cfg["learning"]["dir"] = str(tmp_path / "learning")
    kw.setdefault("fetcher", None)
    return Engine(cfg, use_model=False, seed=1, **kw)


# ---------------------------------------------------------------- schedule
def test_frame_clock_has_no_drift_and_never_bursts():
    clk, now, starts = runtime.FrameClock(0.0), 0.0, []
    for i in range(400):
        starts.append(now)
        now += 0.004 if i != 200 else 0.3            # one 300 ms stall
        now += clk.delay(now, 0.025)
    gaps = np.diff(starts)
    assert np.isclose(starts[-1] % 0.025, 0, atol=1e-6) or np.isclose(starts[-1] % 0.025, 0.025, atol=1e-6)
    assert (gaps < 0.012).sum() <= 1                 # missed frames are skipped, not sent at once
    assert clk.skipped in (10, 11) and gaps.max() == pytest.approx(0.3, abs=0.026)


def test_timing_summary_and_stall_warning(caplog):
    t = runtime.Timing()
    with caplog.at_level(logging.WARNING, "droplight.runtime"):
        for s in (0.0, 0.025, 0.05, 0.45, 0.85):
            t.frame(s, s + 0.001)
    s = t.summary()
    assert s["stalls"] == 2 and s["frame_gap_ms"]["max"] == 400.0 and s["render_ms"]["p50"] == 1.0
    assert len(caplog.records) == 1                  # not one line per stall
    assert runtime.Timing().summary()["fps"] is None


def test_light_loop_survives_render_errors(tmp_path, caplog):
    e = make_engine(tmp_path)
    n = []
    e.tick = lambda: n.append(1) or 1 / 0
    e.start(audio=False, housekeeping=False)
    time.sleep(0.3)
    e.stop()
    assert len(n) >= 8
    assert sum("render failed" in r.message for r in caplog.records) == 1


# ---------------------------------------------------------------- nothing blocks the light thread
def test_slow_dns_does_not_block_sending(monkeypatch, udp_sink):
    gate = threading.Event()

    def slow(host, port, *a):
        gate.wait(5)
        return [(None, None, None, "", ("127.0.0.1", port))]
    monkeypatch.setattr(outputs.socket, "getaddrinfo", slow)
    port = udp_sink.getsockname()[1]
    om = outputs.OutputManager([{"name": "a", "host": "wled.test", "port": port, "leds": 5, "wled_json": False}])
    lm = LampManager([{"name": "l", "type": "udp_rgb", "host": "lamp.test", "port": port}])
    t0 = time.monotonic()
    om.send(np.zeros((5, 3), np.uint8))
    lm.send([(1, 2, 3)])
    assert time.monotonic() - t0 < 0.2
    gate.set()
    end = time.monotonic() + 3
    while om.outputs[0]._addr.get() is None and time.monotonic() < end:
        time.sleep(0.01)
    om.send(np.zeros((5, 3), np.uint8))
    assert len(udp_sink.recv(100)) == 10 + 15
    om.close()
    lm.close()


def test_literal_address_needs_no_lookup(monkeypatch):
    monkeypatch.setattr(outputs.socket, "getaddrinfo", lambda *a: pytest.fail("lookup of an IP address"))
    assert outputs.HostAddr("127.0.0.1", 4048).get() == ("127.0.0.1", 4048)


def test_state_reads_the_learning_folder_without_the_engine_lock(tmp_path):
    e = make_engine(tmp_path)
    free = []

    def status():
        th = threading.Thread(target=lambda: free.append(e.lock.acquire(timeout=1) and (e.lock.release() or True)))
        th.start()
        th.join()
        return {"enabled": False}
    e.learning.status = status
    assert e.state()["learning"] == {"enabled": False} and free == [True]


# ---------------------------------------------------------------- audio input
def _fake_arecord(tmp_path, monkeypatch, script):
    p = tmp_path / "arecord"
    p.write_text("#!/bin/sh\n" + script)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")


def test_watchdog_restarts_a_hanging_reader(tmp_path, monkeypatch):
    _fake_arecord(tmp_path, monkeypatch, f"echo x >> {tmp_path}/starts\nhead -c 20000 /dev/zero\nexec sleep 60\n")
    got = []
    a = audiomod.AudioInput(got.append, "x", "arecord")
    monkeypatch.setattr(a._stop, "wait", lambda t: time.sleep(0.05))      # reconnect at once
    a.start()
    time.sleep(0.5)
    assert got and not a.check()                       # data came a moment ago
    n = len(got)
    assert a.check(time.monotonic() + 10)              # nothing for > STALL_S: kill and reconnect
    time.sleep(0.7)
    a.stop()
    assert len(got) > n and len((tmp_path / "starts").read_text().split()) >= 2


def test_callback_error_keeps_the_input_running(tmp_path, monkeypatch, caplog):
    _fake_arecord(tmp_path, monkeypatch, "exec cat /dev/zero\n")
    n = []

    def cb(b):
        n.append(1)
        time.sleep(0.001)
        raise ValueError("boom")
    a = audiomod.AudioInput(cb, "x", "arecord")
    a.start()
    time.sleep(0.4)
    assert a.running_backend == "arecord"
    a.stop()
    assert len(n) > 20 and sum("processing audio failed" in r.message for r in caplog.records) == 1


# ---------------------------------------------------------------- repeated messages and background jobs
def test_repeated_idle_does_not_cancel_the_backfill(tmp_path):
    e = make_engine(tmp_path)
    e.layer_job = job = layers.LayerJob("x", {"beats": []})
    for st in ("idle", "playing", "off"):              # a TV that plays without a title counts as idle too
        e.media({"title": "", "state": st, "entity_id": "media_player.tv"})
    assert not job._cancel.is_set()
    e.media({"title": "Song", "state": "playing", "entity_id": "media_player.tv"})
    assert job._cancel.is_set()                        # a real song still stops it


def test_backfill_stops_when_sound_starts(tmp_path):
    e = make_engine(tmp_path)
    e.layer_job = job = layers.LayerJob("x", {"beats": []})
    job.kind = "backfill"
    e.check_layers_backfill()
    assert not job._cancel.is_set()
    e.last_sound = time.monotonic()
    e.check_layers_backfill()
    assert job._cancel.is_set()


def test_repeated_on_off_is_silent_and_not_saved(tmp_path, caplog):
    e = make_engine(tmp_path)
    saved = []
    e._save = lambda: saved.append(1)
    with caplog.at_level(logging.INFO, "droplight"):
        for on in (False, True, True, True, False, False):
            e.set_enabled(on)
    assert len(saved) == 2 and sum(r.message.startswith("show ") for r in caplog.records) == 2


def test_housekeeping_steps_are_independent(tmp_path, monkeypatch):
    e = make_engine(tmp_path)
    ran = threading.Event()

    def broken():
        raise RuntimeError("x")
    broken.__name__ = "match_scenario"
    e.match_scenario = broken
    e.check_power = lambda: ran.set()
    e.check_power.__name__ = "check_power"
    monkeypatch.setattr(e._stop, "wait", lambda t=None: time.sleep(0.01) or e._stop.is_set())
    e._spawn(e._housekeeping_loop, "t")
    assert ran.wait(2)
    e.stop()


# ---------------------------------------------------------------- races and analysis
def test_match_result_of_the_previous_song_is_discarded(monkeypatch):
    rng = np.random.default_rng(0)
    k = rng.random(4000).astype(np.float32) * 5
    d = {"name": "a", "k": k.tolist(), "e": k.tolist(), "beats": [0.0, 1.0], "parts": [0, 3]}
    tr = ScenarioTracker()
    tr.set(d)
    n = int(tr.WINDOW_S / PERIOD) + 5
    live = [(i * PERIOD, k[1000 + i], k[1000 + i]) for i in range(n)]
    tr.position(1000 * PERIOD + n * PERIOD, 0.0, False)
    assert tr.match(live[-1][0], 0.0, live) and tr.delta == pytest.approx(1000 * PERIOD, abs=0.05)

    from droplight import scenario
    real = scenario._ncc_scan

    def song_changes(*a):
        tr.set({**d, "name": "b"})
        return real(*a)
    monkeypatch.setattr(scenario, "_ncc_scan", song_changes)
    assert not tr.match(live[-1][0], 0.0, live)
    assert tr.delta is None and tr.name == "b"


def test_long_silence_is_one_pause_not_a_loop():
    a = Analyzer()
    a.part, a.e_bar_prev, a.t = CALM, 8.0, 100.0
    a.roll_hist.extend([5, 5])                         # it followed a snare roll
    ev = []
    for _ in range(int(60 * 44100 / HOP)):
        ev += [e for e in a.process(np.zeros(HOP, np.float32)) if e["type"] == "part"]
    assert [(e["from"], e["to"]) for e in ev] == [(CALM, PAUSE), (PAUSE, CALM)]
    assert a.part == CALM


def test_log_line_format():
    code = ("import logging; from droplight.__main__ import _setup_logging; _setup_logging('info');"
            "logging.getLogger('droplight').info('show %s', 'ON')")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert re.fullmatch(r"[\d-]+ [\d:,]+ INFO droplight: show ON\n", r.stderr)
