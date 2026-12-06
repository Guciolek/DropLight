import numpy as np

from droplight import layers
from droplight.scenario import ScenarioTracker


def _song(B=128, drop=(32, 96)):
    L = {k: np.full(B, 0.2, np.float32) for k in layers.NAMES}
    L["kick"][:] = 0.1
    a, b = drop
    for k in ("kick", "drums", "bass", "level"):
        L[k][a:b] = 0.9
    L["drums"][a - 4:a] = 0.05          # break right before the drop
    L["bass"][a - 4:a] = 0.05
    return L


def test_teacher_marks_drop_buildup_and_pause():
    lab = layers.teacher(_song())
    assert (lab[32:96] == 3).all()
    assert (lab[:28] != 3).all() and (lab[96:] != 3).all()
    assert (lab[28:32] == 2).all()                 # silent drums + bass before the drop
    assert (lab[8:28] == 1).all()                  # buildup up to 8 bars before


def test_teacher_fills_one_bar_hole_and_ignores_short_bursts():
    L = _song()
    L["kick"][60:64] = 0.1                         # one bar without a kick inside the drop
    L["kick"][110:118] = 0.9                       # two loud bars: not a drop
    L["level"][110:118] = 0.9
    L["drums"][110:118] = 0.9
    lab = layers.teacher(L)
    assert (lab[32:96] == 3).all()
    assert (lab[110:118] != 3).all()


def test_teacher_with_unknown_beats():
    L = _song()
    for v in L.values():
        v[100:] = np.nan
    lab = layers.teacher(L)
    assert (lab[32:96] == 3).all() and len(lab) == 128


def test_job_starts_at_the_playing_position():
    job = layers.LayerJob("x", {"beats": []}, position=50.0)
    order = job.order(10 * layers.CHUNK_FRAMES)
    first = order[0][0] * layers.HOP / layers.SR
    assert first <= 50.0 < first + layers.CHUNK_FRAMES * layers.HOP / layers.SR
    assert sorted(order) == [(f, f + layers.CHUNK_FRAMES) for f in range(0, 10 * layers.CHUNK_FRAMES,
                                                                            layers.CHUNK_FRAMES)]


def test_tracker_update_parts_keeps_sync_and_gives_layers():
    tr = ScenarioTracker()
    beats = [i * 0.5 for i in range(16)]
    tr.set({"name": "x", "period": 512 / 22050, "k": [0.0] * 400, "e": [0.0] * 400, "beats": beats,
            "parts": [0] * 16, "length": 8.0})
    tr.delta, tr.last_ok = 1.0, 1e18
    assert tr.update_parts([0] * 8 + [3] * 8, {"kick": [None] * 8 + [0.9] * 8})
    assert tr.delta == 1.0
    assert tr.part(4.2) == "drop"                  # song time 5.2 s = beat 10
    assert tr.layers_at(4.2) == {"kick": 0.9}
    assert tr.layers_at(0.2) is None               # beat 2: not computed yet
    assert not tr.update_parts([0] * 3)            # wrong length is refused


def test_dev_label_records_without_touching_the_scenario(tmp_path):
    import json
    from droplight.engine import Engine
    eng = Engine(cfg={"learning": {"enabled": False, "dir": str(tmp_path / "learn"), "max_gb": 1},
                      "dev": {"enabled": True}}, fetcher=None, use_model=False)
    assert eng.dev_label("drop") == {"ok": False, "error": "no_song"}
    eng.media_pos = (42.0, eng.wall_clock(), False)
    r = eng.dev_label("verse")
    assert r["ok"] and r["t"] == 42.0 and r["count"] == 1
    rec = json.loads((tmp_path / "labels.jsonl").read_text().splitlines()[0])
    assert rec["part"] == "verse" and rec["song_t"] == 42.0
    assert eng.dev_label("nonsense")["ok"] is False
    d = eng.dev_state()
    assert d["labels"] == 1 and "cache" in d["layers"]
