"""Real-time music analysis (causal, never looks ahead).

Input: blocks of mono float32 samples (SR=44100, HOP=512).
Output events (dicts):
- ``{"type": "beat", "t", "beat" (1..4), "bar", "kick", "bpm", "part", "timbre": {bass, hihat, vocal}}``
- ``{"type": "part", "t", "from", "to", "bar"}``

Song parts (decided at bar boundaries with hysteresis, some faster per beat):
  calm     - no steady kick, low energy (intro, break, silence)
  buildup  - no kick, but energy / highs rising for a few bars, or a dense snare/kick roll
  groove   - kick present, medium energy (verse)
  drop     - kick present and energy near the maximum of the last minute
  pause    - sudden silence right before a drop
"""
from __future__ import annotations

from collections import deque

import numpy as np

try:
    import aubio
except ImportError:  # pragma: no cover - aubio is a hard dependency, but keep import errors readable
    aubio = None

SR = 44100
HOP = 512
WIN = 2048

CALM, BUILDUP, GROOVE, DROP, PAUSE = "calm", "buildup", "groove", "drop", "pause"


class Analyzer:
    def __init__(self, sr=SR, hop=HOP):
        if aubio is None:
            raise RuntimeError("aubio is required for beat tracking (pip install aubio)")
        self.sr, self.hop = sr, hop
        self.tempo = aubio.tempo("default", WIN, hop, sr)
        self.tempo.set_threshold(0.3)
        self.window = np.zeros(WIN, dtype=np.float32)
        f = np.fft.rfftfreq(WIN, 1 / sr)
        self.bands = {"kick": (f >= 35) & (f < 130), "high": (f >= 4000) & (f < 12000),
                      "hihat": (f >= 6000) & (f < 16000), "mid": (f >= 300) & (f < 3000),
                      "full": (f >= 30) & (f < 11000)}
        # each band is a contiguous range: slices give the same numbers as the masks without copying
        self.bands = {k: slice(int(np.flatnonzero(m)[0]), int(np.flatnonzero(m)[-1]) + 1)
                      for k, m in self.bands.items() if m.any()}
        self.ke = (0.0, 0.0)                  # log energy of bass and of everything (for scenario matching)
        self.hann = np.hanning(WIN).astype(np.float32)
        self.t = 0.0
        self.level = 0.0                      # block peak 0..1 (for the UI)
        # kick
        self.kick_log_prev = 0.0
        self.kick_max_beat = 0.0
        self.kick_hist = deque(maxlen=480)    # kick strength at beats over ~3.5 min
        # beats / bars
        self.last_beat = None
        self.beat_no = 0                      # 0..3 in bar
        self.bar_no = 0
        self.acc = {"e": [], "g": [], "k": 0}
        self.bars = deque(maxlen=64)          # (energy, highs, kick fraction)
        self.ref_e = deque(maxlen=int(60 * sr / hop))     # energy over the last minute (per frame)
        self.part = CALM
        self.candidate, self.candidate_n = None, 0
        self.bpm = 0.0
        self.bars_in_part = 0
        self.e_fast = 0.0                     # energy smoothed ~0.15 s (silence before a drop)
        self.e_bar_prev = 0.0                 # mean energy of the previous bar
        self.pause_t = None
        self.pause_from = None
        self.pause_over = False               # the last "pause" was plain silence: wait for sound before a new one
        self.silence_since = None
        self.kicks_in_bar = 0                 # kick-band hits per bar (snare/kick rolls)
        self.last_kick_t = 0.0
        self.roll_hist = deque(maxlen=8)
        self.e_beat = []
        self.beat_hist = deque(maxlen=8)      # (kick, beat energy) - fast per-beat decisions
        # timbre (for effect choice): bass, fast hi-hats, vocal/melody - sums within a beat
        self.t_acc = {"bass": [], "hh": 0.0, "mid": [], "n": 0}
        self.hh_prev = 0.0
        self.timbre_hist = {k: deque(maxlen=256) for k in ("bass", "hihat", "vocal")}   # ~2 min of beats
        self._p90_cache = None

    # ---------- frame ----------
    def process(self, block):
        """block: HOP float32 samples. Returns a list of events."""
        ev = []
        self.t += self.hop / self.sr
        self.level = float(np.abs(block).max()) if len(block) else 0.0
        self.window[:-self.hop] = self.window[self.hop:]
        self.window[-self.hop:] = block
        S = np.abs(np.fft.rfft(self.window * self.hann)) ** 2
        e = float(np.log1p(S.sum()))
        k = float(np.log1p(S[self.bands["kick"]].sum()))
        g = float(np.log1p(S[self.bands["high"]].sum()))
        eb = 0.5 * e + 0.5 * k                # energy with emphasis on bass (kick + bass line)
        self.ke = (float(np.log(S[self.bands["kick"]].sum() + 1e-3)), float(np.log(S[self.bands["full"]].sum() + 1e-3)))
        hh = float(np.log1p(S[self.bands["hihat"]].sum()))
        self.t_acc["bass"].append(k - e)                             # bass share (log)
        self.t_acc["hh"] += max(0.0, hh - self.hh_prev)              # movement in the highs = hi-hats, cymbals
        self.hh_prev = hh
        self.t_acc["mid"].append(float(np.log1p(S[self.bands["mid"]].sum())) - e)   # vocal / melody
        self.t_acc["n"] += 1
        self.ref_e.append(eb)
        self.acc["e"].append(eb)
        self.acc["g"].append(g)
        self.e_beat.append(eb)
        # kick strength: rise of log energy in 35-130 Hz (max within the current beat)
        d = max(0.0, k - self.kick_log_prev)
        self.kick_log_prev = k
        self.kick_max_beat = max(self.kick_max_beat, d)
        p90 = self._p90()
        if d > 0.5 * p90 and d > 0.3 and self.t - self.last_kick_t > 0.07:
            self.kicks_in_bar += 1
            self.last_kick_t = self.t
            strong = d > 0.6 * p90
        else:
            strong = False
        # silence before a drop: sudden energy drop during buildup / groove
        self.e_fast = 0.75 * self.e_fast + 0.25 * eb
        quiet = bool(self.e_bar_prev) and self.e_fast < self.e_bar_prev - 1.6
        if not quiet:
            self.silence_since = None
            self.pause_over = False
        elif self.silence_since is None:
            self.silence_since = self.t
        after_buildup = self.part in (BUILDUP, GROOVE) or (
            self.part == CALM and self.roll_hist and max(list(self.roll_hist)[-2:]) >= 4)
        if after_buildup and quiet and not self.pause_over and self.t - self.silence_since >= 0.5 and self.t > 5:
            self.pause_from = self.part
            self.part, self.pause_t = PAUSE, self.t
            self.candidate, self.candidate_n = None, 0
            ev.append({"type": "part", "t": self.t, "from": self.pause_from, "to": PAUSE, "bar": self.bar_no})
        elif self.part == PAUSE:
            # the kick returns with full energy -> DROP immediately, no waiting for the bar end
            if (strong and self.e_fast > self.e_bar_prev - 0.9) or self.e_fast > self.e_bar_prev - 0.3:
                self.part, self.bars_in_part = DROP, 0
                ev.append({"type": "part", "t": self.t, "from": PAUSE, "to": DROP, "bar": self.bar_no})
            elif self.t - self.pause_t > 8:       # too long - it was not a pause before a drop
                self.part, self.pause_over = CALM, True
                ev.append({"type": "part", "t": self.t, "from": PAUSE, "to": CALM, "bar": self.bar_no})
        # beat (aubio, causal)
        if self.tempo(np.ascontiguousarray(block, dtype=np.float32))[0]:
            ev += self._beat()
        return ev

    # ---------- beat ----------
    def _beat(self):
        ev = []
        now = self.t
        self.bpm = float(self.tempo.get_bpm())
        strength = self.kick_max_beat
        self.kick_max_beat = 0.0
        self.kick_hist.append(strength)
        self._p90_cache = None
        p90 = self._p90() if len(self.kick_hist) > 16 else strength
        kick = strength > 0.45 * p90 and strength > 0.3
        if kick:
            self.acc["k"] += 1
        Eb = float(np.mean(self.e_beat)) if self.e_beat else 0.0
        self.e_beat = []
        self.beat_hist.append((kick, Eb))
        ev += self._fast()
        self.beat_no = (self.beat_no + 1) % 4
        if self.beat_no == 0:                 # end of bar
            ev += self._bar()
        ev.append({"type": "beat", "t": now, "beat": self.beat_no + 1, "bar": self.bar_no,
                   "kick": kick, "bpm": round(self.bpm, 1), "part": self.part, "timbre": self._timbre()})
        self.last_beat = now
        return ev

    def _timbre(self):
        """Timbre of the beat relative to the last ~2 min (0 = least, 1 = most): bass, hihat, vocal."""
        a = self.t_acc
        n = max(1, a["n"])
        vals = {"bass": float(np.mean(a["bass"])) if a["bass"] else 0.0, "hihat": a["hh"] / n,
                "vocal": float(np.mean(a["mid"])) if a["mid"] else 0.0}
        self.t_acc = {"bass": [], "hh": 0.0, "mid": [], "n": 0}
        out = {}
        for k, v in vals.items():
            h = self.timbre_hist[k]
            h.append(v)
            out[k] = 0.5 if len(h) < 16 else sum(1 for x in h if x < v) / len(h)
        return out

    def _fast(self):
        """Per-beat decisions (no waiting for the bar end): entering and leaving a drop."""
        if self.part == PAUSE or len(self.beat_hist) < 4 or len(self.ref_e) < 200:
            return []
        ref = sorted(self.ref_e)
        hi = ref[int(len(ref) * 0.95)]
        lo = ref[int(len(ref) * 0.10)]

        def En(e):
            return (e - lo) / (hi - lo + 1e-9)

        b = list(self.beat_hist)
        new = None
        if self.part != DROP and b[-1][0] and b[-2][0] and min(En(b[-1][1]), En(b[-2][1])) >= 0.65:
            new = DROP
        elif self.part == DROP and not any(x[0] for x in b[-3:]) and max(En(x[1]) for x in b[-3:]) < 0.5:
            new = CALM
        if new is None:
            return []
        old = self.part
        self.part, self.bars_in_part = new, 0
        self.candidate, self.candidate_n = None, 0
        return [{"type": "part", "t": self.t, "from": old, "to": new, "bar": self.bar_no}]

    def _p90(self):
        if self._p90_cache is None:
            h = sorted(self.kick_hist)
            self._p90_cache = h[int(len(h) * 0.9)] if len(h) > 16 else 1.0
        return self._p90_cache

    # ---------- bar ----------
    def _bar(self):
        E = float(np.mean(self.acc["e"])) if self.acc["e"] else 0.0
        if self.part != PAUSE:
            self.e_bar_prev = E
        roll = self.kicks_in_bar
        self.kicks_in_bar = 0
        self.roll_hist.append(roll)
        if self.part == PAUSE:                # during silence, process() decides, not the bar
            self.acc = {"e": [], "g": [], "k": 0}
            return []
        G = float(np.mean(self.acc["g"])) if self.acc["g"] else 0.0
        K = self.acc["k"] / 4.0
        self.acc = {"e": [], "g": [], "k": 0}
        self.bars.append((E, G, K))
        self.bar_no += 1
        ref = sorted(self.ref_e)
        hi = ref[int(len(ref) * 0.95)] if ref else E
        lo = ref[int(len(ref) * 0.10)] if ref else E
        En = (E - lo) / (hi - lo + 1e-9)
        kick = K >= 0.75
        if self.part == DROP and K >= 0.5:
            kick = True                       # one lost beat does not break a drop
        rising = False
        if len(self.bars) >= 5:
            e4, g4 = self.bars[-5][0], self.bars[-5][1]
            rising = (E - e4) > 0.15 * (hi - lo + 1e-9) or (G - g4) > 0.4
        if self.part == DROP and En < 0.35:
            new = CALM                        # quiet despite the kick: end of the drop
        elif roll >= 7 and self.part != DROP:
            new = BUILDUP                     # kick/snare denser than quarter notes = buildup
        elif kick and En >= 0.6:
            new = DROP
        elif kick:
            new = GROOVE if self.part != DROP else DROP   # short dips inside a drop do not break it
        elif rising and self.part in (CALM, BUILDUP):
            new = BUILDUP
        elif self.part in (CALM, BUILDUP) and roll >= 6:
            new = BUILDUP                     # dense roll = fill-up
        else:
            new = CALM
        # hysteresis: DROP after 1 bar (the hit must be on time), others after 2 bars (3 when leaving a drop)
        need = 1 if new == DROP else (3 if self.part == DROP else 2)
        if new == self.part:
            self.candidate, self.candidate_n = None, 0
        else:
            if new == self.candidate:
                self.candidate_n += 1
            else:
                self.candidate, self.candidate_n = new, 1
            if self.candidate_n >= need:
                old = self.part
                self.part = new
                self.bars_in_part = 0
                self.candidate, self.candidate_n = None, 0
                return [{"type": "part", "t": self.t, "from": old, "to": new, "bar": self.bar_no}]
        self.bars_in_part += 1
        return []
