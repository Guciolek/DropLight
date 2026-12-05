"""Shared feature code: per-beat feature vectors (model input) and automatic "teacher" labels
(the teacher sees the whole song).

Features use a 64-band log-mel spectrogram (22 050 Hz, window 2048, hop 512, 30 Hz - 11 kHz).
Live, the same bands are computed by :mod:`droplight.model_ai` from 44.1 kHz audio.
"""
from __future__ import annotations

import numpy as np

NMEL, FMIN, FMAX = 64, 30, 11000
PARTS = ["calm", "buildup", "pause", "drop"]          # label indices 0..3
DROP_IN = ["<=4", "<=8", "<=16", "later"]             # beats to the next drop start


def mel_frequencies():
    import librosa
    return librosa.mel_frequencies(n_mels=NMEL + 2, fmin=FMIN, fmax=FMAX)[1:-1]


def log_mel(mel_power):
    return np.log(mel_power + 1e-3)


def beat_vectors(lm, beats, fr):
    """CAUSAL (like live): vector of beat i = mean bands over frames [beat i-1, beat i) + hits:
    kick strength at the beat, high strength and number of kicks in the previous beat. lm: [64, T] log(power+1e-3)."""
    pw = np.exp(lm)
    k = np.log(pw[fr < 130].sum(axis=0) + 1e-3)
    g = np.log(pw[fr > 2000].sum(axis=0) + 1e-3)
    dk = np.maximum(0, np.diff(k, prepend=k[0]))
    dg = np.maximum(0, np.diff(g, prepend=g[0]))
    out = []
    for i in range(len(beats)):
        b = beats[i]
        a = beats[i - 1] if i else max(0, b - 20)
        a = max(min(a, b - 1), 0)
        b3 = min(len(dk), b + 3)
        out.append(np.concatenate([lm[:, a:b].mean(axis=1) if b > a else lm[:, b],
                                   [dk[max(0, b - 2):b3].max(), dg[a:b3].max(), float((dk[a:b] > 0.8).sum())]]))
    return np.array(out, dtype=np.float32)


INPUT_SIZE = NMEL + 2 + 3


class Normalizer:
    """Causal normalisation (same code in training and live): 64 bands relative to a slow mean (~2 min)
    + overall level relative to the slow and a fast (~8 beats) mean + hits relative to their slow mean."""

    def __init__(self, slow=1 / 256, fast=1 / 8):
        self.a_slow, self.a_fast = slow, fast
        self.m = self.f = self.u = None
        self.n = 0

    def __call__(self, w):
        v, ud = w[:NMEL], w[NMEL:]
        if self.m is None:
            self.m, self.f, self.u = v.copy(), float(v.mean()), np.maximum(ud, 0.3)
        a = max(self.a_slow, 1 / (self.n + 1))
        self.m = (1 - a) * self.m + a * v
        self.f = (1 - self.a_fast) * self.f + self.a_fast * float(v.mean())
        self.u = (1 - a) * self.u + a * np.maximum(ud, 0.05)
        self.n += 1
        return np.concatenate([(v - self.m) / 2.0, [(v.mean() - self.m.mean()) / 2.0, (v.mean() - self.f) / 2.0],
                               np.log(np.maximum(ud, 0.05) / self.u)]).astype(np.float32)


def labels(lm, beats, fr):
    """Teacher: song part per beat, knowing the whole song. Returns (labels, beats_to_drop_class)."""
    pw = np.exp(lm)
    k = np.log(pw[fr < 130].sum(axis=0))
    e = np.log(pw.sum(axis=0))
    dk = np.maximum(0, np.diff(k, prepend=k[0]))
    B = len(beats)
    strength = np.array([dk[max(0, b - 2):b + 3].max() for b in beats])
    Eb = np.array([e[beats[i]:(beats[i + 1] if i + 1 < B else beats[i] + 20)].mean() for i in range(B)])
    kick_b = strength > 0.5 * np.percentile(strength, 60)
    lo, hi = np.percentile(Eb, 10), np.percentile(Eb, 95)
    En = (Eb - lo) / (hi - lo + 1e-9)
    nt = B // 4
    K = np.array([kick_b[4 * j:4 * j + 4].mean() for j in range(nt)])
    Et = np.array([En[4 * j:4 * j + 4].mean() for j in range(nt)])
    # hysteresis: enter the drop with strong kick and energy, leave only on a clear decrease
    drop_bar = np.zeros(nt, dtype=bool)
    w = False
    for j in range(nt):
        if not w and K[j] >= 0.75 and Et[j] >= 0.55:
            w = True
        elif w and (K[j] < 0.5 or Et[j] < 0.35):
            w = False
        drop_bar[j] = w
    # fill holes inside a drop of up to 2 bars
    j = 0
    while j < nt:
        if not drop_bar[j] and j > 0 and drop_bar[j - 1]:
            k2 = j
            while k2 < nt and not drop_bar[k2]:
                k2 += 1
            if k2 < nt and k2 - j <= 2:
                drop_bar[j:k2] = True
            j = k2
        else:
            j += 1
    # drops shorter than 4 bars are not drops
    j = 0
    while j < nt:
        if drop_bar[j]:
            k2 = j
            while k2 < nt and drop_bar[k2]:
                k2 += 1
            if k2 - j < 4:
                drop_bar[j:k2] = False
            j = k2
        else:
            j += 1
    lab = np.zeros(B, dtype=np.int64)            # 0 calm
    for j in range(nt):
        if drop_bar[j]:
            lab[4 * j:4 * j + 4] = 3
    if B > 4 * nt and nt and drop_bar[-1]:
        lab[4 * nt:] = 3
    starts = [4 * j for j in range(nt) if drop_bar[j] and (j == 0 or not drop_bar[j - 1])]
    for s in starts:
        for b in range(max(0, s - 32), s):       # buildup: up to 8 bars before the drop
            if lab[b] == 0:
                lab[b] = 1
        for b in range(max(0, s - 4), s):        # pause: quiet beats right before the drop
            if En[b] < 0.45 and lab[b] != 3:
                lab[b] = 2
    to_drop = np.full(B, 3, dtype=np.int64)
    for b in range(B):
        nxt = [s - b for s in starts if s > b]
        if nxt:
            d = nxt[0]
            to_drop[b] = 0 if d <= 4 else 1 if d <= 8 else 2 if d <= 16 else 3
    return lab, to_drop
