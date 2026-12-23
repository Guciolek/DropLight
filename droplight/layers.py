"""Song layers: split a song into drums / bass / vocals / other (Demucs) and describe every beat by what plays.

Per beat (0..~1, relative to the song): ``kick``, ``snare``, ``hihat``, ``bass``, ``vocals``, ``other``,
``drums``, ``level``. A second teacher (:func:`teacher`) labels the song parts from the layers: a drop is a
kick on (almost) every quarter note with full drums or bass and a loud mix.

The split runs in chunks, starting at the part of the song that is playing right now, so the first layers are
ready within seconds and the rest arrives in the background (:class:`LayerJob`). The heavy dependencies
(PyTorch + Demucs) are optional: without them :func:`available` is False and DropLight works as before.
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
import time

import numpy as np

from . import runtime

log = logging.getLogger("droplight.layers")

SR = 22050
HOP = 512
CHUNK_FRAMES = 860            # ~20 s per chunk
CTX_FRAMES = 43               # ~1 s of context on both sides of a chunk
NAMES = ("kick", "snare", "hihat", "bass", "vocals", "other", "drums", "level")
STEMS = ("drums", "bass", "vocals", "other", "mix")
VERSION = 1

_model = None
_model_lock = threading.Lock()


def available() -> bool:
    """Cheap check (no import): PyTorch and Demucs are installed."""
    import importlib.util
    try:
        return all(importlib.util.find_spec(m) is not None for m in ("torch", "demucs"))
    except (ImportError, ValueError):
        return False


def _get_model(threads):
    global _model
    import torch
    from demucs.pretrained import get_model
    with _model_lock:
        if _model is None:
            torch.set_num_threads(max(1, int(threads)))
            m = get_model("htdemucs")
            m.eval()
            _model = m
            runtime.freeze_once("layers")        # PyTorch's ~200 000 objects: a full collection would take > 100 ms
    return _model


def _mel_fb():
    import librosa
    return librosa.filters.mel(sr=SR, n_fft=2048, n_mels=64, fmin=30, fmax=11000).astype(np.float32)


def load_audio(path):
    """Any audio file -> float32 [2, N] at 44.1 kHz (ffmpeg)."""
    from .scenario import ffmpeg_location
    ff = ffmpeg_location()
    exe = os.path.join(ff, "ffmpeg") if ff and os.path.isdir(ff) else (ff or "ffmpeg")
    raw = subprocess.run([exe, "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", "44100", "-"],
                         capture_output=True, check=True, timeout=300).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).T.copy()


def _stft_mel(y22, fb):
    import librosa
    S = np.abs(librosa.stft(y22, n_fft=2048, hop_length=HOP)) ** 2
    return np.log1p(fb @ S).astype(np.float32)


def separate_chunk(model, y44, f0, f1, fb):
    """Stems of frames [f0, f1) (frame = 512 samples at 22 050 Hz = 1024 samples at 44.1 kHz).
    Returns {stem: log1p(mel) [64, f1 - f0]}."""
    import librosa
    import torch
    from demucs.apply import apply_model
    a = max(0, (f0 - CTX_FRAMES) * 1024)
    b = min(y44.shape[1], (f1 + CTX_FRAMES) * 1024)
    seg = torch.from_numpy(y44[:, a:b])
    ref = seg.mean(0)
    m, s = float(ref.mean()), float(ref.std()) + 1e-8
    with torch.no_grad():
        st = apply_model(model, ((seg - m) / s)[None], device="cpu", shifts=0, split=True, overlap=0.1,
                         progress=False)[0] * s + m
    off = f0 - a // 1024
    out = {}
    srcs = list(model.sources) + ["mix"]
    for i, name in enumerate(srcs):
        x = st[i].mean(0).numpy() if name != "mix" else y44[:, a:b].mean(0)
        y22 = librosa.resample(np.ascontiguousarray(x), orig_sr=44100, target_sr=SR, res_type="soxr_hq")
        lm = _stft_mel(y22, fb)
        need = off + (f1 - f0)
        if lm.shape[1] < need:
            lm = np.pad(lm, ((0, 0), (0, need - lm.shape[1])), mode="edge")
        out[name] = lm[:, off:off + (f1 - f0)]
    return out


# ---------------------------------------------------------------- per-beat layers and the teacher
def _per_beat(x, beats, f=np.mean, end=None):
    B = len(beats)
    out = np.full(B, np.nan, np.float32)
    for i in range(B):
        a = int(beats[i])
        b = int(beats[i + 1]) if i + 1 < B else a + 20
        if end is not None and b > end:
            break
        seg = x[a:b]
        if len(seg) and np.isfinite(seg).all():
            out[i] = f(seg)
    return out


def _norm(v, lo=10, hi=95):
    ok = np.isfinite(v)
    if ok.sum() < 8:
        return np.where(ok, 0.5, np.nan)
    a, b = np.percentile(v[ok], lo), np.percentile(v[ok], hi)
    return np.clip((v - a) / (b - a + 1e-9), 0, 1.5)


def beat_layers(stems, beats, fr=None):
    """stems: {stem: log1p(mel) [64, T]} (frames not computed yet = NaN). Returns {layer: [B]} (NaN where unknown)."""
    from .features import mel_frequencies
    fr = mel_frequencies() if fr is None else fr
    pw = {k: np.expm1(v) for k, v in stems.items()}
    dr = pw["drums"]
    lg = lambda x: np.log(x + 1e-4)  # noqa: E731
    kick_env = lg(dr[fr < 150].sum(0))
    dk = np.maximum(0, np.diff(kick_env, prepend=kick_env[:1]))
    dk[~np.isfinite(kick_env)] = np.nan
    sn_env = lg(dr[(fr > 1500) & (fr < 5000)].sum(0))
    dsn = np.maximum(0, np.diff(sn_env, prepend=sn_env[:1]))
    dsn[~np.isfinite(sn_env)] = np.nan
    # the strongest kick anywhere in the beat: the beat grid of offbeat-bass music often sits between the kicks
    raw = {"kick": (_per_beat(dk, beats, np.max), 10, 90),
           "snare": (_per_beat(dsn, beats, np.sum), 10, 95),
           "hihat": (_per_beat(lg(dr[fr > 6000].sum(0)), beats), 10, 95),
           "bass": (_per_beat(lg(pw["bass"].sum(0)), beats), 10, 95),
           "vocals": (_per_beat(lg(pw["vocals"].sum(0)), beats), 10, 95),
           "other": (_per_beat(lg(pw["other"].sum(0)), beats), 10, 95),
           "drums": (_per_beat(lg(dr.sum(0)), beats), 10, 95),
           "level": (_per_beat(lg(pw["mix"].sum(0)), beats), 10, 95)}
    return {k: _norm(v, lo, hi) for k, (v, lo, hi) in raw.items()}


def teacher(L, B=None):
    """Song parts per beat (0 calm, 1 buildup, 2 pause, 3 drop) from the layers of the whole song."""
    B = len(L["kick"]) if B is None else B
    nt = B // 4

    def bar(v):
        return np.array([np.nanmean(v[4 * j:4 * j + 4]) if np.isfinite(v[4 * j:4 * j + 4]).any() else 0.0
                         for j in range(nt)])
    kick = np.nan_to_num(L["kick"])
    st = np.array([(kick[4 * j:4 * j + 4] > 0.45).mean() for j in range(nt)])
    bas, lev, dru = bar(L["bass"]), bar(L["level"]), bar(L["drums"])
    full = (st >= 0.75) & ((dru >= 0.55) | (bas >= 0.6)) & (lev >= 0.5 - 0.15 * (bas >= 0.5))
    drop = np.zeros(nt, bool)
    on = False
    for j in range(nt):
        if not on and full[j]:
            on = True
        elif on and (st[j] < 0.5 or lev[j] < 0.3):
            on = False
        drop[j] = on
    j = 0
    while j < nt:                                  # holes of up to 2 bars inside a drop are filled
        if not drop[j] and j > 0 and drop[j - 1]:
            k = j
            while k < nt and not drop[k]:
                k += 1
            if k < nt and k - j <= 2:
                drop[j:k] = True
            j = k
        else:
            j += 1
    j = 0
    while j < nt:                                  # shorter than 4 bars is not a drop
        if drop[j]:
            k = j
            while k < nt and drop[k]:
                k += 1
            if k - j < 4:
                drop[j:k] = False
            j = k
        else:
            j += 1
    lab = np.zeros(B, np.int64)
    for j in range(nt):
        if drop[j]:
            lab[4 * j:4 * j + 4] = 3
    if B > 4 * nt and nt and drop[-1]:
        lab[4 * nt:] = 3
    dr_b, bs_b = np.nan_to_num(L["drums"], nan=1.0), np.nan_to_num(L["bass"], nan=1.0)
    for s in [4 * j for j in range(nt) if drop[j] and (j == 0 or not drop[j - 1])]:
        for b in range(max(0, s - 32), s):
            if lab[b] == 0:
                lab[b] = 1
        for b in range(max(0, s - 4), s):          # pause: drums and bass silent right before the drop
            if dr_b[b] < 0.25 and bs_b[b] < 0.3 and lab[b] != 3:
                lab[b] = 2
    return lab


def _round(L):
    return {k: [None if not np.isfinite(x) else round(float(x), 2) for x in v] for k, v in L.items()}


# ---------------------------------------------------------------- background job
class LayerJob:
    """Split one song chunk by chunk, starting where it plays now; report progress through callbacks.

    on_update(layers_dict, progress 0..1) after every chunk; on_done(layers_dict, parts) at the end.
    cancel() stops it between chunks (song changed)."""

    def __init__(self, audio_path, scenario, position=None, threads=4, cache_path=None,
                 on_update=lambda L, p: None, on_done=lambda L, parts: None):
        self.path, self.d = audio_path, scenario
        self.position = position
        self.threads = threads
        self.cache_path = cache_path
        self.on_update, self.on_done = on_update, on_done
        self._cancel = threading.Event()
        self.progress = 0.0
        self.kind = "live"
        self.started = time.time()
        self.chunks = 0

    def cancel(self):
        self._cancel.set()

    def order(self, n_frames):
        chunks = [(f, min(n_frames, f + CHUNK_FRAMES)) for f in range(0, n_frames, CHUNK_FRAMES)]
        if self.position is None:
            return chunks
        cur = min(len(chunks) - 1, max(0, int(self.position * SR / HOP) // CHUNK_FRAMES))
        return chunks[cur:] + chunks[:cur][::-1]

    def run(self):
        t0 = time.time()
        try:        # the split must never slow down the lights: lowest CPU priority for this thread (and the
            # PyTorch worker threads it starts, which inherit it)
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 15)
        except (AttributeError, OSError):
            pass
        y44 = load_audio(self.path)
        model = _get_model(self.threads)
        fb = _mel_fb()
        T = y44.shape[1] // 1024
        stems = {k: np.full((64, T), np.nan, np.float32) for k in STEMS}
        beats = np.round(np.asarray(self.d["beats"], np.float64) * SR / HOP).astype(np.int64)
        order = self.order(T)
        for i, (f0, f1) in enumerate(order):
            if self._cancel.is_set():
                log.info("layers cancelled")
                return None
            part = separate_chunk(model, y44, f0, f1, fb)
            for k in STEMS:
                stems[k][:, f0:f1] = part[k]
            self.progress = (i + 1) / len(order)
            self.chunks = i + 1
            if i + 1 < len(order):
                self.on_update(_round(beat_layers(stems, beats)), self.progress)
        L = beat_layers(stems, beats)
        parts = teacher(L, len(beats))
        # the stems as they are cached (float16), for the parts model: same numbers as a later read of the cache
        self.stems = {"beats": beats.astype(np.int32), **{k: v.astype(np.float16) for k, v in stems.items()}}
        if self.cache_path:
            try:
                np.savez_compressed(self.cache_path, **self.stems)
            except OSError as e:
                log.info("saving stems failed: %s", e)
        log.info("layers ready: %s (%.0f s for %.0f s of music)", self.d.get("name"), time.time() - t0,
                 T * HOP / SR)
        res = _round(L)
        self.on_done(res, [int(x) for x in parts])
        return res, parts
