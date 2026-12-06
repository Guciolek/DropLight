from types import SimpleNamespace

from droplight.guard import ScenarioGuard


def tracker(conf, last_ok, d):
    return SimpleNamespace(confidence=conf, last_ok=last_ok, d=d)


def test_weak_sync_is_not_used_and_hysteresis():
    g, song = ScenarioGuard(min_confidence=0.55), {"name": "x"}
    assert not g.allowed(tracker(0.50, 1, song), 1.0, True)
    assert g.reason == "weak_sync"
    for i in range(2, 8):
        ok = g.allowed(tracker(0.62, i, song), float(i), True)
    assert ok
    # a slightly weaker round keeps it (hysteresis) ...
    assert g.allowed(tracker(0.52, 9, song), 9.0, True)
    # ... a clearly weak sync drops it
    for i in range(10, 16):
        ok = g.allowed(tracker(0.40, i, song), float(i), True)
    assert not ok


def test_new_song_resets():
    g = ScenarioGuard()
    g.allowed(tracker(0.7, 1, {"a": 1}), 1.0, True)
    g.distrust_until = 1e9
    assert g.allowed(tracker(0.7, 2, {"b": 2}), 2.0, True)


def test_live_veto_after_two_bars_but_not_in_first_bar():
    g, bar = ScenarioGuard(), 2.0
    # scripted drop started at t=0, the room hears a calm part
    assert g.check(0.5, "drop", "calm", 0.05, True, bar, part_t=0.0) is None      # first bar: never
    assert g.check(3.0, "drop", "calm", 0.05, True, bar, part_t=0.0) is None      # disagreeing for 2.5 s < 2 bars
    assert g.check(4.6, "drop", "calm", 0.05, True, bar, part_t=0.0) == "calm"
    # agreement again -> scenario back
    assert g.check(5.0, "drop", "groove", 0.9, True, bar, part_t=0.0) is None


def test_buildup_and_pause_are_never_overruled():
    g = ScenarioGuard()
    for i in range(40):
        assert g.check(i * 0.5, "buildup", "calm", 0.0, True, 2.0, part_t=0.0) is None
    assert g.reason is None


def test_scenario_that_keeps_disagreeing_is_dropped():
    g, song = ScenarioGuard(), {"n": 1}
    assert g.allowed(tracker(0.8, 1, song), 0.0, True)
    t = 0.0
    while t < 25:
        g.check(t, "calm", "drop", 0.95, True, 2.0, part_t=0.0)
        t += 0.25
    assert g.reason == "disagrees"
    assert not g.allowed(tracker(0.8, 100, song), t + 1, True)
    assert g.allowed(tracker(0.8, 101, song), t + g.DISTRUST_S + 1, True)
