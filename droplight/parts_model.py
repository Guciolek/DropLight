"""Song roles from the layers: a small sequence network that finds the VERSE inside the loud parts.

The layer teacher (:func:`droplight.layers.teacher`) knows energy: calm / buildup / pause / drop. A sung verse over
the full beat looks like a drop to it. This module runs an optional trained network over the bars of the whole song
(input per bar: 80 layer / repetition / context features + the log-mel timbre of each Demucs stem) and marks the
beats where the teacher says "drop" but the network hears a verse. The show plays such beats with the calmer
"groove" look; build-ups and pauses stay exactly as the teacher made them.

Everything here is optional: no PyTorch, no model file, or ``parts_model.enabled`` false = no verse marks, the show
works as before. The model file is re-read when it changes on disk (e.g. after nightly training), so a new model is
used from the next song on without a restart.

Input: the cached stems (``<id>.stems.npz``: ``beats`` = beat frame indices at 22050 Hz / hop 512 and one
``log1p(mel)`` [64, T] array per stem ``drums bass vocals other mix``).
"""
from __future__ import annotations

import importlib.util
import logging
import os
import threading
from pathlib import Path

import numpy as np

from . import layers

log = logging.getLogger("droplight.parts")

CLASSES = ("calm", "buildup", "verse", "drop")      # network output (chorus counts as drop for the lights)
MEL_STEMS = ("mix", "drums", "bass", "vocals", "other")
VERSE = 2
DEFAULT_MODEL = Path(__file__).parent / "data" / "parts_model.pt"     # shipped model (empty path = this one)


def resolve(path) -> str:
    """The model file to use: ``path`` or, when empty, the model shipped with DropLight."""
    return os.path.expanduser(path) if path else str(DEFAULT_MODEL)


def available() -> bool:
    try:
        return importlib.util.find_spec("torch") is not None
    except (ImportError, ValueError):
        return False


# ---------------------------------------------------------------- features (must match the training code exactly)
def bar_features(z):
    """80 features per bar: mean layers, kick share, repetition of the vocal / lead melody elsewhere in the song,
    teacher part shares, position, z-scored copies and +-2 / +-4 bar context. Returns (X [nt, 80], beats, nt)."""
    beats = np.asarray(z["beats"]).astype(np.int64)
    L = layers.beat_layers({k: np.asarray(z[k]).astype(np.float32) for k in layers.STEMS}, beats)
    auto = layers.teacher(L, len(beats))
    B = len(beats)
    nt = B // 4
    W = np.stack([np.nan_to_num(L[k]) for k in layers.NAMES], 1)            # [B, 8]
    Fb = np.array([W[4 * j:4 * j + 4].mean(0) for j in range(nt)])
    kd = np.array([(W[4 * j:4 * j + 4, 0] > 0.45).mean() for j in range(nt)])
    # melody timbre: vocals + lead (other) log-mel per bar, normalised within the song
    M = np.concatenate([np.asarray(z["vocals"]).astype(np.float32), np.asarray(z["other"]).astype(np.float32)], 0)
    Mb = np.array([M[:, beats[4 * j]:beats[min(4 * j + 4, B - 1)] + 1].mean(1) for j in range(nt)])
    Mb = (Mb - Mb.mean(0)) / (Mb.std(0) + 1e-6)
    # 4-bar windows -> similarity to other places of the song (chorus and drop repeat)
    Wn = np.array([Mb[j:j + 4].reshape(-1) if j + 4 <= nt else np.pad(Mb[j:], ((0, j + 4 - nt), (0, 0))).reshape(-1)
                   for j in range(nt)])
    Wn = Wn / (np.linalg.norm(Wn, axis=1, keepdims=True) + 1e-6)
    S = Wn @ Wn.T
    rep = np.zeros((nt, 3))
    for j in range(nt):
        far = np.abs(np.arange(nt) - j) >= 8
        s = np.sort(S[j][far])[::-1] if far.any() else np.zeros(1)
        rep[j] = [s[0], s[:3].mean(), (s > 0.6).sum() / max(1, nt / 16)]
    autob = np.array([np.bincount(auto[4 * j:4 * j + 4], minlength=4) / 4 for j in range(nt)])
    pos = np.arange(nt) / max(1, nt - 1)
    base = np.concatenate([Fb, kd[:, None], rep, autob, pos[:, None]], 1)
    zs = (base - base.mean(0)) / (base.std(0) + 1e-6)

    def window(a, k):
        return np.array([a[max(0, j - k):j + k + 1].mean(0) for j in range(nt)])
    X = np.concatenate([base, zs[:, :12], window(base, 2), window(base, 4), base - window(base, 4)], 1)
    return X, beats, nt


def bar_mel(z, nt):
    """Timbre of every stem: 5 x 64 log-mel bands averaged per bar, z-scored within the song -> [nt, 320]."""
    beats = np.asarray(z["beats"]).astype(np.int64)
    B = len(beats)
    out = []
    for s in MEL_STEMS:
        M = np.asarray(z[s]).astype(np.float32)
        Mb = np.array([M[:, beats[4 * j]:beats[min(4 * j + 4, B - 1)] + 1].mean(1) for j in range(nt)])
        out.append((Mb - Mb.mean(0)) / (Mb.std(0) + 1e-6))
    return np.concatenate(out, 1)


# ---------------------------------------------------------------- network
_RENAME = {"wej.": "inp.", "srodek.": "mid.", "wyj.": "out."}      # older checkpoints used other attribute names


def _build(torch, arch, d_in, h, n_out):
    nn = torch.nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.inp = nn.Sequential(nn.Linear(d_in, h), nn.GELU(), nn.Dropout(0.2))
            if arch == "tr":
                self.mid = nn.TransformerEncoder(
                    nn.TransformerEncoderLayer(h, 4, 2 * h, dropout=0.2, batch_first=True), 2)
                self.gru = nn.GRU(h, h // 2, batch_first=True, bidirectional=True)
                self.out = nn.Linear(h, n_out)
            else:
                self.mid = None
                self.gru = nn.GRU(h, h, num_layers=2, batch_first=True, bidirectional=True, dropout=0.2)
                self.out = nn.Linear(2 * h, n_out)

        def forward(self, x):
            x = self.inp(x)
            if self.mid is not None:
                x = self.mid(x)
            x, _ = self.gru(x)
            return self.out(x)
    return Net()


class PartsModel:
    """An ensemble of sequence networks (one per training seed) + the feature normalisation they were trained with."""

    def __init__(self, path):
        import torch
        self.path = os.path.expanduser(path)
        st = os.stat(self.path)
        self.version = f"{int(st.st_mtime)}-{st.st_size}"
        # a local file written by our own training; it holds numpy arrays, so weights_only loading cannot be used
        ck = torch.load(self.path, map_location="cpu", weights_only=False)
        states = ck.get("states", ck.get("stany"))
        self.mean = np.asarray(ck.get("mean", ck.get("sr")), np.float64)
        self.std = np.asarray(ck.get("std", ck.get("od")), np.float64)
        self.arch = ck.get("arch", "gru")
        self.use_mel = bool(ck.get("mel", True))
        self.nets = []
        for s in states:
            s = {next((s2 + k[len(p):] for p, s2 in _RENAME.items() if k.startswith(p)), k): v for k, v in s.items()}
            h, d_in = s["inp.0.weight"].shape
            n_out = s["out.weight"].shape[0]
            net = _build(torch, self.arch, d_in, h, n_out)
            net.load_state_dict(s)
            net.eval()
            self.nets.append(net)
        if not self.nets:
            raise ValueError("no networks in the model file")
        self.torch = torch

    def inputs(self, z):
        X, beats, nt = bar_features(z)
        a = (X - self.mean) / self.std
        if self.use_mel:
            a = np.concatenate([a, bar_mel(z, nt)], 1)
        return a.astype(np.float32), nt

    def predict(self, z):
        """Class probabilities per bar [nt, 4] (calm, buildup, verse, drop/chorus)."""
        x, nt = self.inputs(z)
        if nt == 0:
            return np.zeros((0, len(CLASSES)), np.float32)
        torch = self.torch
        with torch.no_grad():
            t = torch.from_numpy(x)[None]
            return np.mean([torch.softmax(n(t), -1)[0].numpy() for n in self.nets], 0)


_lock = threading.Lock()
_cache: dict = {}


def load(path):
    """The model at ``path``, re-read when the file changed (new mtime / size). Raises when missing / broken."""
    p = resolve(path)
    st = os.stat(p)
    ver = f"{int(st.st_mtime)}-{st.st_size}"
    with _lock:
        m = _cache.get(p)
        if m is None or m.version != ver:
            m = PartsModel(p)
            _cache[p] = m
            log.info("parts model loaded: %s (%d networks, %s)", p, len(m.nets), m.arch)
        return m


def model_version(path):
    """Version tag of the model file (changes when the file is replaced), or None when it does not exist."""
    try:
        st = os.stat(resolve(path))
    except OSError:
        return None
    return f"{int(st.st_mtime)}-{st.st_size}"


def verse_marks(parts, P, threshold=0.5, min_bars=2):
    """Per-beat 0/1: 1 where the teacher says drop (3) and the network gives P(verse) >= threshold for that bar.
    Build-ups, pauses and calm parts are never touched; verse runs shorter than ``min_bars`` bars are dropped (one
    odd bar inside a drop would only flicker). Beats after the last whole bar follow the last bar."""
    parts = np.asarray(parts, np.int64)
    B = len(parts)
    out = np.zeros(B, np.int8)
    nt = len(P)
    if nt == 0:
        return out
    bar = np.minimum(np.arange(B) // 4, nt - 1)
    v = np.asarray(P)[:, VERSE] >= threshold
    j = 0
    while j < nt:
        if v[j]:
            k = j
            while k < nt and v[k]:
                k += 1
            if k - j < min_bars:
                v[j:k] = False
            j = k
        else:
            j += 1
    out[(parts == 3) & v[bar]] = 1
    return out


def song_verse(stems, parts, path, threshold=0.5):
    """Verse marks for one song from its stems (npz-like mapping). Returns (marks list, model version, bars P)."""
    m = load(path)
    P = m.predict(stems)
    return [int(x) for x in verse_marks(parts, P, threshold)], m.version, P
