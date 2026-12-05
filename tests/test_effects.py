import random

import numpy as np
import pytest

from droplight import geometry as G
from droplight.effects import (BUILDUP_EFFECTS, CALM_EFFECTS, DROP_EFFECTS, EFFECTS, MATCHES, PALETTES,
                               EffectContext)
from droplight.sequencer import LayoutTest, PreviewDriver, Sequencer

LAYOUTS = {
    "strip60": lambda: G.strip(60),
    "frame210": lambda: G.frame(210, [3, 35, 108, 140], 177),
    "groups": lambda: G.groups(130, [
        {"output": "A", "from": 0, "to": 29, "role": "left", "vertical": True},
        {"output": "A", "from": 30, "to": 69, "role": "top"},
        {"output": "A", "from": 70, "to": 99, "role": "right", "vertical": True},
        {"output": "A", "from": 110, "to": 129, "role": "center"}], {"A": 0}),
}


def test_registry():
    assert len(EFFECTS) == 33
    assert (len(DROP_EFFECTS), len(CALM_EFFECTS), len(BUILDUP_EFFECTS)) == (22, 7, 4)
    for e in EFFECTS.values():
        info = e.info()
        assert set(info) == {"id", "group", "name", "description", "character", "enabled"}
        assert info["name"]["pl"] and info["name"]["en"] and info["description"]["pl"] and info["description"]["en"]
        assert set(info["character"]) <= {"bass", "hihat", "vocal"}
    for ch in MATCHES.values():
        for k in ("drop", "calm", "buildup"):
            assert all(x in EFFECTS and EFFECTS[x].group == k for x in ch[k])


@pytest.mark.parametrize("layout", list(LAYOUTS))
@pytest.mark.parametrize("eid", list(EFFECTS))
def test_effect_renders(layout, eid):
    g = LAYOUTS[layout]()
    for drop_t in (None, 6.0):
        seq = Sequencer(g, seed=1)
        part = {"drop": "drop", "calm": "calm", "buildup": "buildup"}[EFFECTS[eid].group]
        seq.bpm = 140.0
        seq._new_part(part, 0.0)
        seq.force(eid)
        assert seq.current_effect == eid
        seq.drop_t = drop_t
        per = 60 / 140
        nb = 0
        lit = 0
        for i in range(160):
            t = i / 25
            while nb * per <= t:
                seq.event({"type": "beat", "t": nb * per, "beat": nb % 4 + 1, "bpm": 140.0,
                           "timbre": {"bass": 0.7, "hihat": 0.2, "vocal": 0.1}})
                nb += 1
            if part == "drop":
                seq.effect = eid
            f = seq.render(t)
            assert f.shape == (g.n, 3) and f.dtype == np.uint8
            lit += int(f.any())
        assert lit > 100, f"{eid} on {layout} is mostly dark"
        if (g.MASK == 0).any():
            assert not f[g.MASK == 0].any()


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_groove_pause_and_parts(layout):
    g = LAYOUTS[layout]()
    seq = Sequencer(g, seed=2)
    for part in ("calm", "buildup", "drop", "groove", "pause", "drop", "calm"):
        seq.event({"type": "part", "t": 0.0, "to": part})
        for i in range(30):
            f = seq.render(i * 0.03)
            assert f.shape == (g.n, 3)


def test_effect_functions_direct():
    g = G.strip(10)
    c = EffectContext(t=1.0, phase=0.3, beat=2, bar=3, nk=3, rng=random.Random(0), stars=np.zeros(10, np.float32))
    for e in EFFECTS.values():
        jas, kol = e.fn(g, c)
        jas = np.broadcast_to(np.asarray(jas, np.float32), (10,))
        assert np.isfinite(jas).all()
        if kol is not None:
            assert np.broadcast_to(np.asarray(kol), (10,)).shape == (10,)


def test_disabled_and_weighted_choice():
    g = G.strip(60)
    seq = Sequencer(g, seed=3, disabled=[x for x in DROP_EFFECTS if x != "curtain"])
    for _ in range(20):
        seq._new_phrase()
        assert seq.effect == "curtain"
    seq.configure(disabled=[])
    seq.character = "hihat"
    seq.match_sound = True
    picks = [seq._choose(DROP_EFFECTS, "drop") for _ in range(2000)]
    match = sum(p in MATCHES["hihat"]["drop"] for p in picks) / len(picks)
    # 9 matching of 22 with weight 4: expected 36 / (36 + 13) = 0.73
    assert 0.65 < match < 0.81
    seq.match_sound = False
    picks = [seq._choose(DROP_EFFECTS, "drop") for _ in range(2000)]
    assert sum(p in MATCHES["hihat"]["drop"] for p in picks) / len(picks) < 0.5


def test_palette_restriction():
    seq = Sequencer(G.strip(30), seed=4, palettes=["fire", "ice"])
    for _ in range(20):
        seq._new_part("calm", 0)
        seq._new_part("drop", 0)
        assert seq.palette in ("fire", "ice")
    assert set(PALETTES) >= {"fire", "ice"}


def test_phrase_rotation():
    seq = Sequencer(G.strip(30), seed=5, rotate_bars=2)
    seq._new_part("drop", 0.0)
    looks = set()
    for k in range(64):
        seq.event({"type": "beat", "t": k * 0.5, "beat": k % 4 + 1, "bpm": 120})
        looks.add(seq.effect)
    assert len(looks) > 3


def test_buildup_follows_drop_time():
    g = G.frame(210, [3, 35, 108, 140], 177)
    seq = Sequencer(g, seed=6, buildup_bars=4)
    seq.bpm = 120.0
    seq._new_part("buildup", 0.0)
    seq.force("chase")
    seq.drop_t = 8.0                  # 4 bars at 120 BPM
    seq.last_beat_t = 0.0
    seq.render(0.1)
    w0 = seq._white
    seq.render(7.5)
    assert seq._white > w0 and seq._white == pytest.approx(0.6 * (1 - 0.5 / 8), rel=1e-3)


def test_preview_and_layout_test():
    g = G.strip(60)
    for eid in ("curtain", "aurora", "rising_bar"):
        p = PreviewDriver(g, eid, seconds=3, bpm=128, t0=100.0)
        assert p.active(101) and not p.active(103.5)
        frames = [p.render(100 + i / 20) for i in range(60)]
        assert all(f.shape == (60, 3) for f in frames)
        assert sum(f.any() for f in frames) > 50
        assert p.seq.current_effect == eid
    with pytest.raises(KeyError):
        PreviewDriver(g, "nope")
    lt = LayoutTest(g, t0=0)
    f = lt.render(0.1)
    assert tuple(f[0]) == LayoutTest.COLORS[0]
    f = lt.render(lt.CORNER_S * 1 + 0.1)
    assert tuple(f[59]) == LayoutTest.COLORS[1]
    assert lt.render(lt.seconds - 0.01).any()
