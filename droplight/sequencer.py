"""Sequencer: turns analysis events (beats, bars, song parts) into LED frames.

Everything is programmed like a DMX controller: brightness does not follow loudness, it follows the beat
grid and the part of the song. Looks change only at phrase boundaries (every ``rotate_bars`` bars), the
choice is weighted by the sound character (bass / hihat / vocal, see ``effects.MATCHES``).

Also contains two self-driving modes used by the API:
- :class:`PreviewDriver`  - shows one effect with a synthetic beat
- :class:`LayoutTest`     - lights the characteristic points one by one, sweeps along P, then lights each lamp

Single-colour lamps (config ``lamps``) get their colours from :meth:`Sequencer.lamp_colors` (see :mod:`droplight.lamps`).
"""
from __future__ import annotations

import random

import numpy as np

from . import effects as fx
from .effects import EFFECTS, GROUPS, MATCH_WEIGHT, MATCHES, PALETTES, EffectContext

PARTS = ("calm", "buildup", "pause", "drop", "groove")


class Sequencer:
    def __init__(self, geometry, seed=None, rotate_bars=8, buildup_bars=4, disabled=(), palettes="all"):
        self.g = geometry
        self.rng = random.Random(seed)
        self.part = "calm"
        self.palette = "neon"
        self.effect = "wave_up"            # current drop/groove look
        self.calm_effect = "color_drift"
        self.buildup_effect = "chase"
        self.bpm = 140.0
        self.last_beat_t = None
        self.beat = 1
        self.bar = 0
        self.bar_in_part = 0
        self.hit_t = -10.0                 # white flash at the drop entry
        self.part_t = 0.0
        self._white = 0.0
        self._last_rgb = None
        self.after_pause = False
        self.burst_s = 0.0
        self.rotate_bars = int(rotate_bars)
        self.buildup_bars = int(buildup_bars)
        self.in_order = False              # cycle looks in order instead of random
        self.rand_segs = [0, 1, 2]
        self.stars = np.zeros(geometry.n, np.float32)
        self.timbre = {"bass": 0.5, "hihat": 0.5, "vocal": 0.5}   # smoothed over ~2 bars
        self.character = None
        self.match_sound = True            # False = plain random choice
        self.drop_t = None                 # from a scenario: show-clock time of the next drop
        self.forced = None                 # preview: always this effect
        self.disabled = set(disabled)
        self.palettes = list(PALETTES) if palettes == "all" else [p for p in palettes if p in PALETTES]
        self.palettes = self.palettes or list(PALETTES)
        self.palette = self.palettes[0] if self.palette not in self.palettes else self.palette

    # ---------- configuration ----------
    def configure(self, rotate_bars=None, buildup_bars=None, disabled=None, palettes=None):
        if rotate_bars is not None:
            self.rotate_bars = int(rotate_bars)
        if buildup_bars is not None:
            self.buildup_bars = int(buildup_bars)
        if palettes is not None:
            pl = list(PALETTES) if palettes == "all" else [p for p in palettes if p in PALETTES]
            self.palettes = pl or list(PALETTES)
            if self.palette not in self.palettes:
                self.palette = self._choose(self.palettes, "palettes")
        if disabled is not None:
            self.disabled = set(disabled)
            if self.effect in self.disabled:
                self.effect = self._choose(GROUPS["drop"], "drop")
            if self.calm_effect in self.disabled:
                self.calm_effect = self._choose(GROUPS["calm"], "calm")
            if self.buildup_effect in self.disabled:
                self.buildup_effect = self._choose(GROUPS["buildup"], "buildup")

    def force(self, effect_id):
        """Always use this effect (preview); None = back to normal choice."""
        self.forced = effect_id
        if effect_id is None:
            return
        grp = EFFECTS[effect_id].group
        if grp == "drop":
            self.effect = effect_id
        elif grp == "calm":
            self.calm_effect = effect_id
        else:
            self.buildup_effect = effect_id

    def set_geometry(self, g):
        self.g = g
        self.stars = np.zeros(g.n, np.float32)
        self._last_rgb = None

    @property
    def current_effect(self) -> str:
        return {"calm": self.calm_effect, "buildup": self.buildup_effect}.get(self.part, self.effect)

    # ---------- events ----------
    def event(self, e):
        if e["type"] == "part":
            self._new_part(e["to"], e["t"])
        elif e["type"] == "beat":
            self.last_beat_t = e["t"]
            if 60 <= e.get("bpm", 0) <= 200:
                self.bpm = e["bpm"]
            self.beat = e["beat"]
            self.rand_segs = self.rng.sample(range(12), 3)
            for k, v in (e.get("timbre") or {}).items():
                self.timbre[k] = 0.85 * self.timbre.get(k, 0.5) + 0.15 * v
            self.character = self._character()
            if e["beat"] == 1:
                self.bar += 1
                self.bar_in_part += 1
                if self.bar_in_part % self.rotate_bars == 0 and self.part in ("drop", "groove"):
                    self._new_phrase()
                if self.part == "drop" and self.bar_in_part % 16 == 0:
                    # a long drop: every 16 bars a fresh entry (new palette + one bar of hits), so a minute of
                    # drop does not look like one long effect
                    self.palette = self._other_palette()
                    self.hit_t, self.after_pause = e["t"], False
                    self.burst_s = 4 * 60.0 / max(60.0, self.bpm) * 0.5
            if self.part == "calm" and self.bar_in_part and self.bar_in_part % 16 == 0 and e["beat"] == 1:
                self.palette = self._other_palette()

    def _character(self):
        """What stands out in the music right now (relative to the last ~2 minutes)."""
        k, v = max(self.timbre.items(), key=lambda kv: kv[1])
        return k if v >= 0.6 else None

    def _choose(self, items, kind, avoid=None):
        """Weighted random choice: looks that match the sound are drawn more often."""
        if self.forced is not None and kind != "palettes" and self.forced in items:
            return self.forced
        pool = [x for x in items if x not in self.disabled] if kind != "palettes" else list(items)
        pool = pool or list(items)
        cand = [x for x in pool if x != avoid] or pool
        match = MATCHES[self.character][kind] if (self.match_sound and self.character) else []
        weights = [MATCH_WEIGHT if x in match else 1 for x in cand]
        return self.rng.choices(cand, weights=weights)[0]

    def _other_palette(self):
        return self._choose(self.palettes, "palettes", avoid=self.palette)

    def _new_phrase(self):
        if self.in_order and self.forced is None:
            pool = [x for x in GROUPS["drop"] if x not in self.disabled] or GROUPS["drop"]
            i = pool.index(self.effect) if self.effect in pool else -1
            self.effect = pool[(i + 1) % len(pool)]
            return
        self.effect = self._choose(GROUPS["drop"], "drop", avoid=self.effect)

    def _new_part(self, to, t):
        old = self.part
        self.part, self.bar_in_part, self.part_t = to, 0, t
        if to == "calm" and old != "calm":
            self.calm_effect = self._choose(GROUPS["calm"], "calm", avoid=self.calm_effect)
        if to == "buildup" and old != "buildup":
            self.buildup_effect = self._choose(GROUPS["buildup"], "buildup")
        if to == "drop" and old != "drop":
            self.palette = self._other_palette()
            self.effect = self._choose(GROUPS["drop"], "drop")
            self.hit_t = t
            self.after_pause = old in ("pause", "buildup")
            # 2 bars of full hits after a pause / buildup, 1 bar otherwise
            self.burst_s = 8 * 60.0 / max(60.0, self.bpm) * (1 if self.after_pause else 0.5)
        self._white = 0.0

    # ---------- lamps ----------
    def lamp_colors(self, t, lamps_cfg) -> list[tuple[int, int, int]]:
        """Colours of the single-colour lamps (config ``lamps``) for show time t (call after :meth:`render`)."""
        from .lamps import lamp_colors
        return lamp_colors(self, lamps_cfg, t) if lamps_cfg else []

    # ---------- frame ----------
    def render(self, t) -> np.ndarray:
        """Return the frame for show time t as uint8 [N, 3]."""
        g = self.g
        n = g.n
        period = 60.0 / max(60.0, self.bpm)
        phase = 0.0 if self.last_beat_t is None else min(1.0, max(0.0, (t - self.last_beat_t) / period))
        pal = np.array(PALETTES[self.palette], np.float32)
        nk = len(pal)
        c = EffectContext(t=t, phase=phase, beat=int(self.beat), bar=self.bar, bar_in_part=self.bar_in_part,
                          period=period, nk=nk, rng=self.rng, stars=self.stars, rand_segs=self.rand_segs)
        kol = None
        if self.part == "calm":
            jas, kol = EFFECTS[self.calm_effect].fn(g, c)
        elif self.part == "buildup":
            # fill-up: speeds up every 2 bars, then an eighth strobe; brightness and white grow every bar
            stage = min(3, self.bar_in_part // 2)
            progress = None
            if self.drop_t is not None and 0 < self.drop_t - t < 64 * period:
                # the scenario knows when the drop comes: stages counted from the end (last quarter = strobe)
                R = self.buildup_bars
                left = (self.drop_t - t) / (4 * period)            # bars to the drop
                stage = 3 if left <= R / 4 else 2 if left <= R / 2 else 1 if left <= 3 * R / 4 else 0
                progress = max(0.0, min(1.0, 1 - left / R))
            c.stage, c.progress = stage, progress
            if stage < 3:
                jas, _ = EFFECTS[self.buildup_effect].fn(g, c)
            else:
                jas, _ = fx.buildup_strobe(g, c)
            jas = np.asarray(jas, np.float32)
            if progress is None:
                jas = jas * min(1.0, 0.45 + 0.1 * self.bar_in_part)
                self._white = min(0.6, 0.06 * self.bar_in_part)
            else:                                   # brightness and white grow evenly up to the drop
                jas = jas * (0.45 + 0.55 * progress)
                self._white = 0.6 * progress
            kol = np.full(n, float(self.bar_in_part % nk), np.float32)
        elif self.part == "pause":
            jas = np.zeros(n, np.float32)
        else:                                       # drop / groove
            strength = 1.0 if self.part == "drop" else 0.55
            c.color_beat = float((self.bar * 4 + self.beat) % nk)
            jas, kol = EFFECTS[self.effect].fn(g, c)
            if kol is None:
                kol = np.full(n, c.color_beat, np.float32)
            jas = np.asarray(jas, np.float32)
            if self.beat == 1:                      # accent on the downbeat
                jas = jas * (1.0 + 0.3 * (1 - phase))
            jas = np.clip(jas * strength, 0, 1)
        jas = np.asarray(jas, np.float32)
        if jas.ndim == 0:
            jas = np.full(n, float(jas), np.float32)
        if kol is None:
            kol = np.zeros(n, np.float32)
        kol = np.broadcast_to(np.asarray(kol, np.float32), (n,))

        # colour from the palette (interpolation between neighbouring colours)
        i0 = np.floor(kol).astype(int) % nk
        i1 = (i0 + 1) % nk
        w = (kol - np.floor(kol))[:, None]
        rgb = pal[i0] * (1 - w) + pal[i1] * w
        rgb = rgb * jas[:, None]

        if self.part == "buildup" and self._white > 0:          # fade towards white
            rgb = rgb * (1 - self._white) + jas[:, None] * 255 * self._white
        if self.part == "pause":                                  # silence before the drop: fade out
            b = t - self.part_t
            k = max(0.0, 1 - b / 0.3)
            rgb = self._last_rgb * k if self._last_rgb is not None and len(self._last_rgb) == n else rgb * 0
            rgb = rgb + np.where(np.abs(g.U - 1.0) < 0.04, 20, 0)[:, None]   # a tiny spark at the top
        else:
            self._last_rgb = rgb.copy()
        # drop entry: full hits with white on every beat
        b = t - self.hit_t
        if self.part == "drop" and 0 <= b < self.burst_s:
            k = (1 - phase) ** 1.5
            full = pal[int(self.beat) % nk] * k
            rgb = np.maximum(rgb, np.broadcast_to(full, rgb.shape))
            kb = k * (0.9 if self.beat == 1 else 0.5) * (1 if self.after_pause else 0.6)
            rgb = rgb * (1 - kb) + 255 * kb
        if 0 <= b < 0.5:
            k = (1 - b / 0.5) ** 2
            rgb = rgb * (1 - k) + 255 * k
        rgb = rgb * g.MASK[:, None]
        return np.clip(rgb, 0, 255).astype(np.uint8)


# ------------------------------------------------------------------ preview with a synthetic beat
class PreviewDriver:
    """Shows one effect for ``seconds`` with a synthetic beat at ``bpm`` (own clock, independent of audio)."""

    def __init__(self, geometry, effect_id, seconds=10.0, bpm=128.0, t0=0.0, palettes="all", seed=None):
        if effect_id not in EFFECTS:
            raise KeyError(effect_id)
        self.effect_id = effect_id
        self.group = EFFECTS[effect_id].group
        self.seconds = float(seconds)
        self.bpm = float(min(200.0, max(60.0, bpm)))
        self.period = 60.0 / self.bpm
        self.t0 = float(t0)
        self.seq = Sequencer(geometry, seed=seed, palettes=palettes)
        self.seq.force(effect_id)
        self.seq.bpm = self.bpm
        self.seq.match_sound = False
        part = {"drop": "drop", "calm": "calm", "buildup": "buildup"}[self.group]
        self.seq._new_part(part, 0.0)
        self.seq.force(effect_id)
        self.seq.hit_t, self.seq.burst_s = -1e9, 0.0      # no entry flash: show the bare effect
        if self.group == "buildup":
            self.seq.drop_t = self.seconds
            self.seq.buildup_bars = max(1, int(round(self.seconds / (4 * self.period))))
        self.n_beats = 0

    def active(self, now) -> bool:
        return now - self.t0 < self.seconds

    def render(self, now) -> np.ndarray:
        t = max(0.0, now - self.t0)
        while self.n_beats * self.period <= t:
            k = self.n_beats
            self.seq.event({"type": "beat", "t": k * self.period, "beat": k % 4 + 1, "bar": k // 4,
                            "bpm": self.bpm, "timbre": None})
            self.n_beats += 1
        if self.group == "drop":
            self.seq.effect = self.effect_id
        return self.seq.render(t)

    def lamp_colors(self, now, lamps_cfg):
        return self.seq.lamp_colors(max(0.0, now - self.t0), lamps_cfg)


# ------------------------------------------------------------------ layout test
class LayoutTest:
    """Lights the characteristic points (CORNERS) one by one in distinct colours, then a dot runs along P."""
    COLORS = [(255, 0, 0), (0, 255, 0), (0, 80, 255), (255, 200, 0), (255, 0, 255), (0, 255, 255)]
    CORNER_S = 1.2
    SWEEP_S = 5.0

    LAMP_S = 1.2

    def __init__(self, geometry, t0=0.0, n_lamps=0):
        self.g = geometry
        self.t0 = float(t0)
        self.n_lamps = int(n_lamps)
        self.seconds = self.CORNER_S * len(geometry.CORNERS) + self.SWEEP_S + self.LAMP_S * self.n_lamps

    def lamp_colors(self, now, lamps_cfg=None):
        """After the LED sweep the lamps light one by one (in config order, colours like the corners)."""
        t = max(0.0, now - self.t0) - self.CORNER_S * len(self.g.CORNERS) - self.SWEEP_S
        out = [(0, 0, 0)] * self.n_lamps
        if t >= 0:
            k = int(t // self.LAMP_S)
            if k < self.n_lamps:
                out[k] = self.COLORS[k % len(self.COLORS)]
        return out

    def active(self, now) -> bool:
        return now - self.t0 < self.seconds

    def render(self, now) -> np.ndarray:
        g = self.g
        t = max(0.0, now - self.t0)
        rgb = np.zeros((g.n, 3), np.float32)
        k = int(t // self.CORNER_S)
        if k < len(g.CORNERS):
            c = g.CORNERS[k]
            d = np.abs(g.idx - c)
            rgb[:] = 8                                              # dim background shows the whole layout
            rgb[d <= 2] = self.COLORS[k % len(self.COLORS)]
        elif t < self.CORNER_S * len(g.CORNERS) + self.SWEEP_S:
            f = min(1.0, (t - self.CORNER_S * len(g.CORNERS)) / self.SWEEP_S)
            trail = np.clip(1 - (f - g.P) * 8, 0, 1) * (g.P <= f)
            col = np.array([255, 255, 255], np.float32) * (1 - g.P[:, None]) + \
                np.array([255, 0, 0], np.float32) * g.P[:, None]   # white at P=0 -> red at P=1
            rgb = col * trail[:, None] + 6
        else:
            rgb[:] = 8                                              # lamp test: LEDs dim
        rgb = rgb * g.MASK[:, None]
        return np.clip(rgb, 0, 255).astype(np.uint8)

