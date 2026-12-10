"""Parts model (verse inside loud parts): marks, tracker and guard behaviour, model loading, optional parity check.

Parity with the training code (same feature numbers and the same predictions) runs only when these env vars point
at a training checkout: DROPLIGHT_TEST_STEMS_DIR (folder of <id>.npz stems), DROPLIGHT_TEST_TRAIN_CODE (folder with
nauka_czesci.py / siec_czesci.py), DROPLIGHT_TEST_PARTS_MODEL (.pt file).
"""
import glob
import os
import sys

import numpy as np
import pytest

from droplight import parts_model as PM
from droplight.guard import ScenarioGuard
from droplight.scenario import ScenarioTracker


def _scenario(parts, verse=None, period=0.5):
    B = len(parts)
    d = {"name": "t", "period": 512 / 22050, "beats": [round(i * period, 3) for i in range(B)], "parts": parts,
         "k": [0.0] * 200, "e": [0.0] * 200, "length": B * period}
    if verse is not None:
        d["verse"] = verse
    return d


def test_verse_marks_only_inside_teacher_drops():
    parts = [0] * 8 + [1] * 4 + [2] * 4 + [3] * 16 + [0] * 2           # 34 beats, 8 whole bars
    P = np.zeros((8, 4))
    P[:, PM.VERSE] = 0.9                                                 # the network says verse everywhere
    v = PM.verse_marks(parts, P, 0.5)
    assert len(v) == len(parts)
    assert v[:16].sum() == 0                                             # calm / buildup / pause untouched
    assert (v[16:32] == 1).all()
    assert v[32:].sum() == 0                                             # trailing calm beats
    P[6, PM.VERSE] = 0.3                                                 # bar 6 (beats 24..27) not sure enough
    v = PM.verse_marks(parts, P, 0.5)
    assert (v[24:28] == 0).all() and (v[16:24] == 1).all()
    assert (v[28:32] == 0).all()                                         # bar 7 alone: one odd bar is dropped
    assert (PM.verse_marks(parts, P, 0.5, min_bars=1)[28:32] == 1).all()
    assert PM.verse_marks(parts, np.zeros((0, 4))).sum() == 0


def test_tracker_plays_verse_and_keeps_drop_timing():
    parts = [0] * 8 + [3] * 16 + [3] * 16
    verse = [0] * 8 + [1] * 16 + [0] * 16
    tr = ScenarioTracker()
    tr.set(_scenario(parts))
    tr.delta, tr.confidence = 0.0, 1.0
    assert tr.part(5.0) == "drop"
    assert tr.update_verse(verse)
    assert tr.part(5.0) == "verse" and tr.part(13.0) == "drop" and tr.part(1.0) == "calm"
    # the next drop is still the teacher's drop start (a verse -> chorus change is not a new drop)
    assert tr.next_drop(1.0) == pytest.approx(4.0)
    assert tr.next_drop(5.0) is None
    assert [c for _, c in tr.show_changes] == [0, 4, 3]
    assert not tr.update_verse([1, 0])                                   # wrong length ignored
    tr2 = ScenarioTracker()
    tr2.set(_scenario(parts, verse))                                     # marks stored in the cached scenario
    tr2.delta = 0.0
    assert tr2.part(5.0) == "verse"
    assert tr2.update_parts([0] * 40)                                    # new teacher parts: no drop, no verse
    assert tr2.part(5.0) == "calm"


def test_guard_treats_verse_like_a_loud_part():
    g = ScenarioGuard()
    # the room hears a full beat (AI says drop) during a scripted verse: no disagreement
    for i in range(40):
        assert g.check(i * 0.5, "verse", "drop", 0.95, True, 1.7, 0.0) is None
    assert g.distrust_until < 0
    # a clearly quiet room overrules a scripted verse after the veto time
    ov = [g.check(30 + i * 0.5, "verse", "calm", 0.05, True, 1.7, 0.0) for i in range(10)]
    assert ov[-1] == "calm"


def test_engine_config_and_missing_model(tmp_path):
    from droplight.config import default_config, validate
    from droplight.engine import Engine
    cfg = default_config()
    assert cfg["parts_model"] == {"enabled": True, "path": "", "verse_threshold": 0.5}
    assert PM.resolve("") == str(PM.DEFAULT_MODEL) and PM.DEFAULT_MODEL.exists()      # shipped model
    assert not validate(cfg)
    bad = default_config()
    bad["parts_model"]["verse_threshold"] = 2
    assert any("verse_threshold" in e for e in validate(bad))
    cfg["scenario"]["cache_dir"] = str(tmp_path)
    eng = Engine(cfg, fetcher=None, seed=0, use_model=False)
    assert eng._parts_wanted() == eng._parts_ok                          # on by default when PyTorch is there
    eng.cfg["parts_model"]["enabled"] = False
    assert not eng._parts_wanted()                                       # disabled -> old behaviour
    eng.cfg["parts_model"].update(enabled=True, path=str(tmp_path / "missing.pt"))
    # a missing model file never breaks the song: no marks, an error note for the Dev tab
    d = {"name": "x", "id": "x", "parts": [3] * 8}
    stems = {"beats": np.arange(8, dtype=np.int32) * 20,
             **{k: np.zeros((64, 200), np.float16) for k in PM.MEL_STEMS}}
    if eng._parts_ok:
        assert eng._apply_parts(d, "x", None, stems=stems) is False
        assert "error" in eng.parts_last
    assert eng.dev_state()["parts_model"]["last"] == eng.parts_last


def _synthetic_stems(B=96, seed=0):
    rng = np.random.default_rng(seed)
    T = B * 22 + 40
    z = {k: (rng.random((64, T)) * 2).astype(np.float16) for k in PM.MEL_STEMS}
    z["drums"][:8, ::22] = 6                                             # a kick on every beat
    z["beats"] = (np.arange(B) * 22).astype(np.int32)
    return z


def test_features_shapes():
    z = _synthetic_stems()
    X, beats, nt = PM.bar_features(z)
    assert X.shape == (24, 80) and nt == 24 and len(beats) == 96
    assert PM.bar_mel(z, nt).shape == (24, 320)
    assert np.isfinite(X).all()


def test_model_roundtrip_and_reload(tmp_path):
    torch = pytest.importorskip("torch")
    net = PM._build(torch, "gru", 400, 16, 4)
    path = tmp_path / "m.pt"
    # the training script's checkpoint layout (older attribute names) must load
    st = {k.replace("inp.", "wej.").replace("out.", "wyj."): v for k, v in net.state_dict().items()}
    torch.save({"stany": [st], "sr": np.zeros(80), "od": np.ones(80), "arch": "gru", "ukryte": 16, "mel": True}, path)
    m = PM.load(str(path))
    P = m.predict(_synthetic_stems())
    assert P.shape == (24, 4) and np.allclose(P.sum(1), 1, atol=1e-5)
    assert PM.load(str(path)) is m                                       # cached while the file is unchanged
    os.utime(path, (1, 1))
    m2 = PM.load(str(path))
    assert m2 is not m and m2.version == PM.model_version(str(path))     # replaced file -> re-read
    verse, ver, P2 = PM.song_verse(_synthetic_stems(), [3] * 96, str(path), 0.0)
    assert sum(verse) == 96 and ver == m2.version


@pytest.mark.skipif(not (os.environ.get("DROPLIGHT_TEST_STEMS_DIR") and os.environ.get("DROPLIGHT_TEST_TRAIN_CODE")
                         and os.environ.get("DROPLIGHT_TEST_PARTS_MODEL")), reason="training checkout not given")
def test_parity_with_training_code():
    torch = pytest.importorskip("torch")
    sys.path.insert(0, os.environ["DROPLIGHT_TEST_TRAIN_CODE"])
    import nauka_czesci as N
    import siec_czesci as S
    mp = os.environ["DROPLIGHT_TEST_PARTS_MODEL"]
    ck = torch.load(mp, weights_only=False)
    ref = []
    for st in ck["stany"]:
        n = S.Siec(st["wej.0.weight"].shape[1], ck["ukryte"])
        n.load_state_dict(st)
        n.eval()
        ref.append(n)
    m = PM.load(mp)
    files = sorted(glob.glob(os.path.join(os.environ["DROPLIGHT_TEST_STEMS_DIR"], "*.npz")))[:3]
    assert files
    for p in files:
        z = dict(np.load(p))
        sid = os.path.basename(p)[:-4]
        X1, _, nt = N.cechy_utworu(z)
        X2, _, nt2 = PM.bar_features(z)
        assert nt == nt2 and np.array_equal(X1, X2)
        M1 = S.mel_taktow(sid, nt)
        assert np.array_equal(M1, PM.bar_mel(z, nt))
        P1 = S.przewiduj(ref, S.wejscie(X1, sid, {sid: M1}, ck["sr"], ck["od"]))
        assert np.allclose(P1, m.predict(z), atol=1e-6)
