"""ScenarioGuard: decides when a synced song scenario is trusted, and lets live listening overrule it.

A scenario is analysed from a downloaded copy of the song. When that copy is a different version (music video with
an intro, radio edit vs extended) or the sync is weak, the scripted parts drift away from what is heard. The guard:

- uses the scenario only when the (smoothed) sync confidence is high enough (``scenario.min_confidence``,
  with a small hysteresis so it does not flicker),
- compares the scenario part with what live listening says (AI model + heuristics); a clear disagreement that lasts
  ``VETO_BARS`` bars overrides the scenario for the moment (e.g. a scripted drop while the room hears a calm verse),
- when the scenario keeps disagreeing (more than ``DISTRUST_SHARE`` of the last ``WINDOW_S`` seconds), it is
  dropped for ``DISTRUST_S`` seconds and the show runs on live listening only.

Build-ups and pauses from the scenario are never overruled: announcing the drop ahead of time is what the scenario
is for, and live listening cannot know it in advance.
"""
from __future__ import annotations

from collections import deque

QUIET = ("calm", "buildup", "pause")


class ScenarioGuard:
    VETO_BARS = 2.0          # disagreement this long (in bars) -> live listening wins for now
    GRACE_BARS = 1.0         # never overrule a scenario part in its first bar (drop hits land exactly)
    WINDOW_S = 30.0          # disagreement statistics window
    MIN_SAMPLES_S = 20.0     # need this much data before distrusting the whole scenario
    DISTRUST_SHARE = 0.5     # share of disagreeing time that drops the scenario
    DISTRUST_S = 30.0        # how long a distrusted scenario stays off
    SAMPLE_S = 0.5           # statistics sampling step
    AI_QUIET = 0.25          # AI drop probability below this = clearly not a drop
    AI_DROP = 0.8            # AI drop probability above this = clearly a drop

    def __init__(self, min_confidence=0.55, keep_margin=0.05):
        self.min_conf = float(min_confidence)
        self.keep_conf = max(0.0, self.min_conf - keep_margin)
        self.reset()

    def reset(self):
        self.song = None
        self.conf = 0.0
        self._last_ok = None
        self.trusted = False
        self.samples = deque()           # (t, disagree?)
        self._last_sample = -1e9
        self.distrust_until = -1e9
        self.dis_since = None
        self.override = None
        self.reason = None               # why live listening is in charge (for the panel / logs)

    # ------------------------------------------------------------ sync confidence
    def allowed(self, tracker, t, active):
        """Is the synced scenario good enough to drive the show right now? t: engine time."""
        if tracker.d is not self.song:
            self.reset()
            self.song = tracker.d
        if not active:
            self.conf, self._last_ok, self.trusted = 0.0, None, False
            self.override, self.dis_since = None, None
            return False
        if tracker.last_ok != self._last_ok:             # a new matching round
            self._last_ok = tracker.last_ok
            c = float(tracker.confidence)
            self.conf = c if self.conf == 0.0 else 0.6 * self.conf + 0.4 * c
        if t < self.distrust_until:
            self.reason = "disagrees"
            return False
        self.trusted = self.conf >= (self.keep_conf if self.trusted else self.min_conf)
        self.reason = None if self.trusted else "weak_sync"
        return self.trusted

    # ------------------------------------------------------------ live vs scenario
    def check(self, t, scen_part, live_part, ai_p, has_model, bar_s, part_t):
        """Compare the scenario part with live listening. Returns the part to play instead of the scenario's, or
        None (follow the scenario). t: engine time; part_t: when the current scenario part started."""
        if has_model:
            live_drop = ai_p >= self.AI_DROP
            live_quiet = ai_p < self.AI_QUIET and live_part != "drop"
        else:
            live_drop = live_part == "drop"
            live_quiet = live_part in ("calm", "buildup")
        if scen_part in ("drop", "verse"):        # a verse has the full beat too: only a clearly quiet room disagrees
            disagree, want = live_quiet, (live_part if live_part != "drop" else "groove")
        elif scen_part in ("calm", "groove"):
            disagree, want = live_drop, "drop"
        else:                                               # buildup / pause: scripted on purpose
            disagree, want = False, None

        if t - self._last_sample >= self.SAMPLE_S:
            self._last_sample = t
            self.samples.append((t, disagree))
            while self.samples and self.samples[0][0] < t - self.WINDOW_S:
                self.samples.popleft()
            if self.samples and t - self.samples[0][0] >= self.MIN_SAMPLES_S:
                share = sum(d for _, d in self.samples) / len(self.samples)
                if share > self.DISTRUST_SHARE:
                    self.distrust_until = t + self.DISTRUST_S
                    self.samples.clear()
                    self.override, self.dis_since = None, None
                    self.reason = "disagrees"
                    return None

        if not disagree:
            self.dis_since, self.override = None, None
            return None
        if self.dis_since is None:
            self.dis_since = t
        if t - part_t < self.GRACE_BARS * bar_s:
            return None
        if t - self.dis_since >= self.VETO_BARS * bar_s:
            self.override = want
        return self.override
