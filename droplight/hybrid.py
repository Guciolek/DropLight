"""Hybrid: fast heuristics (silence before a drop, buildup) + AI model (is this a drop?).

The model decides drop / not drop per beat (with hysteresis). The heuristics keep: the pause before a drop
(and the immediate drop after it) and calm / buildup / groove outside drops.
"""
from __future__ import annotations

QUIET_PARTS = ("calm", "buildup", "groove")


class Hybrid:
    def __init__(self, enter=0.6, leave=0.35):
        self.enter, self.leave = enter, leave
        self.h_part = "calm"          # heuristics opinion
        self.ai_drop = False
        self.part = "calm"            # result
        self.has_model = False
        self.change_t = -99.0

    def _decide(self):
        if self.h_part == "pause":
            return "pause"
        if self.has_model:
            if self.ai_drop:
                return "drop"
            return "groove" if self.h_part == "drop" else self.h_part
        return self.h_part

    def heuristic_event(self, e):
        """e: 'part' event from the Analyzer. Returns an event for the sequencer or None."""
        old_h = self.h_part
        self.h_part = e["to"]
        if old_h == "pause" and e["to"] == "drop":
            self.ai_drop = True          # hit after silence: drop now, the model will catch up
        return self._change(e["t"])

    def model_result(self, p_drop, t):
        self.has_model = True
        if not self.ai_drop and p_drop > self.enter:
            self.ai_drop = True
        elif self.ai_drop and p_drop < self.leave:
            self.ai_drop = False
        return self._change(t)

    def _change(self, t):
        new = self._decide()
        if new in QUIET_PARTS and self.part in QUIET_PARTS and t - self.change_t < 3.5:
            return None                  # no flicker between similar parts - min ~2 bars
        if new != self.part:
            self.change_t = t
            old, self.part = self.part, new
            return {"type": "part", "t": t, "from": old, "to": new}
        return None
