"""Offline pipeline: audio blocks -> analysis + AI model + hybrid -> sequencer -> frames (no audio device, no network)."""
import threading
import time

import numpy as np
import pytest

from conftest import base_config
from droplight.analysis import HOP, SR
from droplight.engine import Engine


def run_engine(eng, y, fps=25, on_block=None):
    events, frames = [], 0
    next_frame = 0.0
    for i in range(0, len(y) - HOP, HOP):
        events += eng.feed(y[i:i + HOP])
        t = eng.analyzer.t
        if on_block:
            on_block(eng, t)
        while next_frame <= t:
            f = eng.render_at(next_frame)
            assert f.shape == (eng.geo.n, 3) and f.dtype == np.uint8
            next_frame += 1.0 / fps
            frames += 1
    return events, frames


def test_offline_pipeline(test_audio):
    y, kind = test_audio
    eng = Engine(base_config(60), fetcher=None, seed=1)
    assert eng.model is not None, "bundled AI model must load"
    t0 = time.time()
    events, frames = run_engine(eng, y)
    dur = len(y) / SR
    beats = [e for e in events if e["type"] == "beat"]
    parts = [e for e in events if e["type"] == "part"]
    assert frames >= int(dur * 25) - 2
    assert len(beats) > dur * 1.5, "beat tracking found too few beats"
    assert 90 <= eng.seq.bpm <= 190
    assert parts, "no song part changes detected"
    seen = {e["to"] for e in parts}
    assert "drop" in seen, f"no drop detected in {kind} audio: {seen}"
    assert {"bass", "hihat", "vocal"} == set(beats[-1]["timbre"])
    st = eng.state()
    assert st["part"] in ("calm", "buildup", "pause", "drop", "groove")
    assert 0 <= st["ai_drop"] <= 1
    assert st["song"]["source"] == "live" and st["song"]["status"] == "idle"
    print(f"{kind}: {dur:.0f}s audio processed in {time.time() - t0:.1f}s, {len(beats)} beats, "
          f"{eng.seq.bpm:.0f} BPM, parts: {[(round(e['t']), e['to']) for e in parts]}")


def test_scenario_locks_to_audio(test_audio):
    pytest.importorskip("librosa")
    import librosa
    from droplight import scenario
    y, kind = test_audio
    y = y[: int(90 * SR)]
    d = scenario.analyze_samples(librosa.resample(y, orig_sr=SR, target_sr=22050), "Test song")
    assert set(d) >= {"name", "period", "k", "e", "beats", "parts", "length"}
    assert len(d["beats"]) == len(d["parts"])

    statuses = []
    done = threading.Event()

    def fake_fetch(title, artist, duration, content_id, cache_dir, max_len, status):
        for s in ("searching", "downloading", "analyzing"):
            status(s)
            statuses.append(s)
        done.set()
        return d

    eng = Engine(base_config(60), fetcher=fake_fetch, seed=2)
    sim = {"t": 1000.0}
    eng.wall_clock = lambda: sim["t"]
    # the media player reports the song started at unix 1000 (position 0), with a 1 s error
    eng.media({"title": "Test song", "artist": "", "duration": len(y) / SR, "position": 1.0,
               "position_updated_at": 1000.0, "state": "playing", "content_id": "", "entity_id": "media_player.x"})
    assert done.wait(5)
    for _ in range(50):
        if eng.state()["song"]["status"] == "ready":
            break
        time.sleep(0.05)
    assert statuses == ["searching", "downloading", "analyzing"]
    assert eng.state()["song"]["status"] == "ready"

    last = {"m": 0.0}

    def on_block(e, t):
        sim["t"] = 1000.0 + t
        if t - last["m"] >= 2.0:
            last["m"] = t
            e.match_scenario()

    events, _ = run_engine(eng, y, on_block=on_block)
    st = eng.state()
    assert st["song"]["synced"], f"scenario did not lock ({kind})"
    assert st["song"]["source"] == "scenario"
    assert abs(st["song"]["position"] - eng.analyzer.t) < 0.5
    assert st["song"]["confidence"] >= 0.45
    assert any(e.get("scenario") for e in events if e["type"] == "part")
    # a new song clears the scenario
    eng.media({"title": "Other", "state": "idle"})
    st = eng.state()
    assert not st["song"]["synced"] and st["song"]["title"] is None and st["song"]["status"] == "idle"


def test_too_long_status(tmp_path):
    from droplight import scenario
    got = []
    assert scenario.fetch("x", duration=5000, cache_dir=tmp_path, max_length_s=1200, status=got.append) is None
    assert got == ["too_long"]
    got = []
    assert scenario.fetch("x", duration=100, cache_dir=tmp_path, status=got.append,
                          search=lambda *a: None) is None
    assert got == ["searching", "not_found"]


def test_fetch_uses_cache(tmp_path):
    from droplight import scenario
    calls = []

    def dl(vid, td, ytm):
        calls.append((vid, ytm))
        return "x"

    d = {"name": "n", "period": scenario.PERIOD, "k": [0.0] * 50, "e": [0.0] * 50, "beats": [0.0, 0.5],
         "parts": [0, 3], "length": 1.0}
    got = []
    r = scenario.fetch("t", "a", 100, "ytmusic://track/abcdefghijk", tmp_path, 1200, got.append,
                       search=lambda *a: pytest.fail("must not search"), download=dl,
                       analyze=lambda f, name: dict(d))
    assert r["id"] == "abcdefghijk" and calls == [("abcdefghijk", True)]
    assert got == ["searching", "downloading", "analyzing", "ready"]
    got = []
    r = scenario.fetch("t", "a", 100, "", tmp_path, 1200, got.append,
                       search=lambda *a: pytest.fail("must use the index"), download=dl)
    assert r["id"] == "abcdefghijk" and got == ["searching", "ready"] and len(calls) == 1


def test_legacy_scenario_format():
    from droplight.scenario import ScenarioTracker, normalize
    legacy = {"nazwa": "x", "okres": 0.0232, "k": [0.0] * 200, "e": [0.0] * 200, "bity": [0.0, 1.0, 2.0],
              "czesci": [0, 1, 3], "dl": 3.0}
    d = normalize(legacy)
    assert d["name"] == "x" and d["parts"] == [0, 1, 3] and d["beats"] == [0.0, 1.0, 2.0]
    tr = ScenarioTracker()
    tr.set(legacy)
    tr.delta = 0.0
    assert tr.part(1.5) == "buildup" and tr.next_drop(0.5) == 2.0
