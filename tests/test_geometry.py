import numpy as np
import pytest

from droplight import geometry as G

N, BC = 210, 177


def prototype_arrays():
    idx = np.arange(N)
    d = np.minimum((idx - BC) % N, (BC - idx) % N)
    U = d / (N / 2)
    H = np.zeros(N)
    H[4:35] = (np.arange(4, 35) - 4) / 30
    H[35:109] = 1.0
    H[109:140] = 1 - (np.arange(109, 140) - 109) / 30
    return idx / N, U, H


def check_common(g, n):
    assert g.n == n
    for a in (g.P, g.U, g.H, g.V, g.SIDE, g.MASK):
        assert a.shape == (n,) and a.dtype == np.float32
        assert np.isfinite(a).all()
    assert g.XY.shape == (n, 2)
    act = g.MASK > 0
    assert (g.P[act] >= 0).all() and (g.P[act] <= 1).all()
    assert (g.U >= 0).all() and (g.U <= 1).all()
    assert (g.H >= 0).all() and (g.H <= 1).all()
    assert (g.XY >= 0).all() and (g.XY <= 1).all()
    assert set(np.unique(g.SIDE)) <= {-1.0, 0.0, 1.0}
    assert g.SEG.min() >= 0 and g.SEG.max() <= 11
    assert all(0 <= c < n for c in g.CORNERS)
    d = g.to_dict()
    assert d["n"] == n and len(d["xy"]) == n and d["corners"] == g.CORNERS


def test_frame_reproduces_prototype():
    g = G.frame(N, [3, 35, 108, 140], BC)
    check_common(g, N)
    P, U, H = prototype_arrays()
    np.testing.assert_allclose(g.P, P, atol=1e-6)
    np.testing.assert_allclose(g.U, U, atol=1e-6)
    np.testing.assert_allclose(g.H, H, atol=1e-6)
    np.testing.assert_allclose(g.V, H, atol=1e-6)        # frame has height -> vertical effects use H
    np.testing.assert_array_equal(g.SEG, (np.arange(N) * 12) // N)
    assert g.CORNERS == [3, 35, 108, 140]
    assert g.closed
    # left side (towards the left corners) is -1, right is +1
    assert g.SIDE[19] == -1 and g.SIDE[124] == 1
    # corners land on the unit rectangle corners
    np.testing.assert_allclose(g.XY[[3, 35, 108, 140]], [[0, 1], [0, 0], [1, 0], [1, 1]], atol=1e-6)


def test_frame_reverse_wiring():
    # same frame wired in the opposite direction: LED i of the mirrored strip = LED (N-1-i)
    m = lambda i: N - 1 - i
    g = G.frame(N, [m(3), m(35), m(108), m(140)], m(BC))
    _, U, H = prototype_arrays()
    np.testing.assert_allclose(g.H[::-1], H, atol=1e-6)
    np.testing.assert_allclose(g.U[::-1], U, atol=1e-6)


@pytest.mark.parametrize("n,center", [(60, 0.5), (61, 0.5), (100, 0.25)])
def test_strip(n, center):
    g = G.strip(n, center)
    check_common(g, n)
    assert np.ptp(g.H) == 0 and g.H[0] == 0.5
    np.testing.assert_allclose(g.V, g.U)                  # flat strip: vertical effects fall back to U
    assert g.U.max() == pytest.approx(1.0)
    ci = int(round(center * (n - 1)))
    assert g.U[ci] < 0.05
    assert g.SIDE[0] == -1 and g.SIDE[-1] == 1
    assert g.CORNERS == [0, n - 1]
    assert not g.closed


def test_groups_two_vertical_sides():
    groups = [{"name": "Left", "output": "TV", "from": 0, "to": 59, "role": "left", "vertical": True},
              {"name": "Right", "output": "TV", "from": 60, "to": 119, "role": "right", "vertical": True}]
    g = G.groups(120, groups, {"TV": 0})
    check_common(g, 120)
    assert g.H[0] == 0 and g.H[59] == 1 and g.H[60] == 0 and g.H[119] == 1
    assert (g.SIDE[:60] == -1).all() and (g.SIDE[60:] == 1).all()
    assert g.U[0] < 0.05 and g.U[59] > 0.95 and g.U[119] > 0.95
    assert (g.MASK == 1).all()
    np.testing.assert_allclose(g.V, g.H)


def test_groups_multiple_outputs_and_gaps():
    cfg = {"outputs": [{"name": "A", "leds": 50}, {"name": "B", "leds": 40}],
           "layout": {"type": "groups", "groups": [
               {"output": "A", "from": 0, "to": 19, "role": "left", "vertical": True},
               {"output": "A", "from": 20, "to": 49, "role": "top"},
               {"output": "B", "from": 0, "to": 19, "role": "right", "vertical": True, "reverse": True},
               {"output": "B", "from": 30, "to": 39, "role": "center"}]}}
    g = G.from_config(cfg)
    check_common(g, 90)
    assert (g.MASK[70:80] == 0).all() and g.MASK[:70].all() and g.MASK[80:].all()
    assert g.H[50 + 19] == 0 and g.H[50] == 1       # reversed right group: B0 is the top
    assert (g.H[20:50] == 1).all()
    assert len(g.CORNERS) == 4


def test_from_config_frame_and_strip():
    cfg = {"outputs": [{"name": "TV", "leds": 210}],
           "layout": {"type": "frame", "frame": {"corners": [3, 35, 108, 140], "bottom_center": 177}}}
    assert G.from_config(cfg).kind == "frame"
    cfg = {"outputs": [{"name": "a", "leds": 30}, {"name": "b", "leds": 30}], "layout": {"type": "strip"}}
    g = G.from_config(cfg)
    assert g.kind == "strip" and g.n == 60
