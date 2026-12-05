"""Live AI model (no PyTorch): per-beat features from 44.1 kHz audio + a small GRU in numpy.

Features are computed exactly like in training (:mod:`droplight.features`): audio resampled to 22 050 Hz,
window 2048, hop 512, 64 mel bands 30 Hz - 11 kHz, log(power + 1e-3). A beat vector is computed
~3 frames (70 ms) after the beat. Output: probability that the current beat is in a drop.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .features import Normalizer

SR_M = 22050
KICK_WINDOW = (10, 3)          # frames before/after the beat searched for the kick
NFFT, HOPM = 2048, 512
DEFAULT_MODEL = Path(__file__).parent / "data" / "model_live.npz"


def _lowpass_fir(n=63, fc=0.45):
    m = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * fc * m / 2) * np.hamming(n)       # cut-off ~0.45 * 11 025 Hz after decimation
    return (h / h.sum()).astype(np.float32)


def _sig(x):
    return 1 / (1 + np.exp(-x))


class MelStream:
    """The live model's mel front end on its own (44.1 kHz blocks -> 22 050 Hz -> mel power every 512 samples).
    Used by the learning collector when the AI model is not loaded."""

    def __init__(self, mel_fb):
        self.fb = np.asarray(mel_fb, np.float32)
        self.fir = _lowpass_fir()
        self.tail = np.zeros(len(self.fir) - 1, dtype=np.float32)
        self.buf = np.zeros(NFFT, dtype=np.float32)
        self.new = 0
        self.win = np.hanning(NFFT + 1)[:-1].astype(np.float32)

    def block(self, x44):
        full = np.concatenate([self.tail, np.asarray(x44, np.float32)])
        y = np.convolve(full, self.fir, mode="valid")[::2]
        self.tail = full[-(len(self.fir) - 1):]
        self.buf = np.roll(self.buf, -len(y))
        self.buf[-len(y):] = y
        self.new += len(y)
        out = []
        while self.new >= HOPM:
            self.new -= HOPM
            out.append(self.fb @ (np.abs(np.fft.rfft(self.buf * self.win)) ** 2))
        return out


def default_mel_fb():
    return np.load(DEFAULT_MODEL)["mel_fb"]


class ModelAI:
    def __init__(self, path=DEFAULT_MODEL):
        z = np.load(path)
        self.Wi, self.Wh = z["gru.weight_ih_l0"], z["gru.weight_hh_l0"]
        self.bi, self.bh = z["gru.bias_ih_l0"], z["gru.bias_hh_l0"]
        self.Wc, self.bc = z["czesc.weight"], z["czesc.bias"]      # part head (names from the training code)
        self.Wz, self.bz = z["za.weight"], z["za.bias"]            # beats-to-drop head
        self.fb = z["mel_fb"]                                      # [64, 1025]
        self.fr = z["mel_fr"]
        self.H = self.Wh.shape[1]
        self.mel_listeners = []                        # callables(mel_power[64]) for every frame (learning)
        self.h = np.zeros(self.H, dtype=np.float32)
        self.nrm = Normalizer()
        self.fir = _lowpass_fir()
        self.tail = np.zeros(len(self.fir) - 1, dtype=np.float32)
        self.buf = np.zeros(NFFT, dtype=np.float32)
        self.new = 0
        self.win = np.hanning(NFFT + 1)[:-1].astype(np.float32)   # periodic window like librosa
        self.lm = []                                   # log-mel frames since the previous beat
        self.k_prev = self.g_prev = None
        self.dk, self.dg = [], []
        self.pending = None                            # beat waiting for 3 frames
        self.n_to_beat = None
        self.last = {"drop": 0.0, "part": np.zeros(4), "to_drop": np.zeros(4)}

    # ---------- audio ----------
    def block(self, x44):
        """x44: 44.1 kHz samples (even count). Returns the model output (dict) when a new beat was evaluated."""
        full = np.concatenate([self.tail, x44.astype(np.float32)])
        y = np.convolve(full, self.fir, mode="valid")[::2]       # filter + every second sample = 22 050 Hz
        self.tail = full[-(len(self.fir) - 1):]
        out = None
        self.buf = np.roll(self.buf, -len(y))
        self.buf[-len(y):] = y
        self.new += len(y)
        while self.new >= HOPM:
            self.new -= HOPM
            w = self._frame()
            out = w or out
        return out

    def _frame(self):
        S = np.abs(np.fft.rfft(self.buf * self.win)) ** 2
        mel = self.fb @ S
        for fn in self.mel_listeners:
            fn(mel)
        lm = np.log(mel + 1e-3).astype(np.float32)
        k = np.log(mel[self.fr < 130].sum() + 1e-3)
        g = np.log(mel[self.fr > 2000].sum() + 1e-3)
        self.dk.append(max(0.0, k - self.k_prev) if self.k_prev is not None else 0.0)
        self.dg.append(max(0.0, g - self.g_prev) if self.g_prev is not None else 0.0)
        self.k_prev, self.g_prev = k, g
        self.lm.append(lm)
        if self.pending is not None:
            self.pending -= 1
            if self.pending <= 0:
                self.pending = None
                return self._beat_ready()
        return None

    # ---------- beat ----------
    def beat(self):
        """Call at a beat from aubio; the result comes 3 frames later."""
        if self.pending is not None:          # previous one not finished yet - evaluate now
            self._beat_ready()
        self.pending = 3
        self.n_to_beat = len(self.lm)

    def _beat_ready(self):
        nb = len(self.lm) if self.n_to_beat is None else self.n_to_beat
        frames = self.lm[:nb] or self.lm[-1:]
        if not frames:
            return None
        v = np.mean(frames, axis=0)
        # aubio beats can be shifted against the hit - search the kick in a wider window
        dk_b = max(self.dk[max(0, nb - KICK_WINDOW[0]):nb + KICK_WINDOW[1]] or [0.0])
        dg_b = max(self.dg or [0.0])
        cnt = float(sum(1 for d in self.dk[:nb] if d > 0.8))
        x = self.nrm(np.concatenate([v, [dk_b, dg_b, cnt]]).astype(np.float32))
        # frames after the beat belong to the next beat
        self.lm = self.lm[nb:]
        self.dk = self.dk[nb:]
        self.dg = self.dg[nb:]
        self.n_to_beat = 0
        h = self.h
        gi = self.Wi @ x + self.bi
        gh = self.Wh @ h + self.bh
        H = self.H
        r = _sig(gi[:H] + gh[:H])
        z = _sig(gi[H:2 * H] + gh[H:2 * H])
        n = np.tanh(gi[2 * H:] + r * gh[2 * H:])
        self.h = ((1 - z) * n + z * h).astype(np.float32)
        pc = self.Wc @ self.h + self.bc
        pz = self.Wz @ self.h + self.bz
        pc = np.exp(pc - pc.max())
        pc /= pc.sum()
        pz = np.exp(pz - pz.max())
        pz /= pz.sum()
        self.last = {"drop": float(pc[3]), "part": pc, "to_drop": pz}
        return self.last
