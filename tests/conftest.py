import os

import numpy as np
import pytest

SR = 44100


@pytest.fixture(autouse=True)
def _model_dir(tmp_path, monkeypatch):
    """Never use a model downloaded on the developer's machine, never reach GitHub."""
    monkeypatch.setenv("DROPLIGHT_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("DROPLIGHT_MODEL_URL", "http://127.0.0.1:9")


def synthetic_track(seconds=120.0, bpm=128.0, seed=0):
    """A small EDM-like track: calm intro, buildup with a snare roll, short silence, drop, calm outro."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    y = np.zeros(n, np.float32)
    beat = 60.0 / bpm
    pad = 0.05 * (np.sin(2 * np.pi * 220 * t) + np.sin(2 * np.pi * 277 * t) + np.sin(2 * np.pi * 330 * t))
    y += pad.astype(np.float32)
    kick_len = int(0.15 * SR)
    kt = np.arange(kick_len) / SR
    kick = (np.sin(2 * np.pi * (50 + 80 * np.exp(-kt * 30)) * kt) * np.exp(-kt * 18)).astype(np.float32)
    hat_len = int(0.03 * SR)
    hat = (rng.standard_normal(hat_len) * np.exp(-np.arange(hat_len) / SR * 150)).astype(np.float32)
    snare = (rng.standard_normal(int(0.08 * SR)) * np.exp(-np.arange(int(0.08 * SR)) / SR * 40)).astype(np.float32)
    s_build, s_pause, s_drop, s_end = 0.25 * seconds, 0.375 * seconds, 0.383 * seconds, 0.75 * seconds

    def add(sig, at, gain):
        i = int(at * SR)
        j = min(n, i + len(sig))
        if i < n:
            y[i:j] += gain * sig[:j - i]

    k = 0
    while k * beat < seconds:
        tb = k * beat
        if tb < s_build:                       # intro: soft kick every bar
            if k % 4 == 0:
                add(kick, tb, 0.25)
        elif tb < s_pause:                     # buildup: snare roll getting denser
            prog = (tb - s_build) / (s_pause - s_build)
            div = 1 if prog < 0.5 else 2 if prog < 0.8 else 4
            for d in range(div):
                add(snare, tb + d * beat / div, 0.2 + 0.4 * prog)
        elif tb < s_drop:
            pass
        elif tb < s_end:                       # drop: kick on every beat, hats, bass
            add(kick, tb, rng.uniform(0.6, 1.0))
            add(hat, tb + beat / 2, rng.uniform(0.1, 0.4))
        else:
            if k % 4 == 0:
                add(kick, tb, 0.2)
        k += 1
    for at in rng.uniform(0, seconds, int(seconds * 1.5)):   # random percussion: no exact repetition
        add(snare, at, rng.uniform(0.05, 0.3))
    drop = (t >= s_drop) & (t < s_end)
    y[drop] += (0.25 * np.sin(2 * np.pi * 55 * t[drop])).astype(np.float32)
    y[(t >= s_pause) & (t < s_drop)] *= 0.02
    return np.clip(y, -1, 1).astype(np.float32)


@pytest.fixture(scope="session")
def test_audio():
    """First ~120 s of a real recording (DROPLIGHT_TEST_AUDIO, 44.1 kHz) or a synthetic track."""
    path = os.environ.get("DROPLIGHT_TEST_AUDIO")
    if path and os.path.exists(path):
        import soundfile as sf
        y, sr = sf.read(path, dtype="float32", frames=int(120 * SR))
        assert sr == SR
        if y.ndim > 1:
            y = y.mean(axis=1)
        return y.astype(np.float32), "file"
    return synthetic_track(), "synthetic"


@pytest.fixture
def udp_sink():
    """A local UDP socket collecting DDP packets (never sends anything to the network)."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(0.5)
    yield s
    s.close()


def base_config(n=60, port=4048, host=""):
    from droplight import config
    cfg = config.default_config()
    cfg["outputs"] = [{"name": "Test", "type": "wled_ddp", "host": host, "port": port, "leds": n, "start": 0,
                       "wled_json": False}]
    return cfg
