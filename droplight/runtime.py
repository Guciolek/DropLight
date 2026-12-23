"""Process tuning for the real-time threads, frame scheduling and timing statistics.

The light and audio threads share one Python process with slow background work (yt-dlp, song analysis, the layer
split). Three things can make them wait:

- the interpreter lock: a pure-Python background thread keeps it for ``sys.getswitchinterval()`` (5 ms by default)
  every time, and one audio block needs it several times,
- full garbage collections: with PyTorch loaded one pass over ~300 000 objects stops every thread for > 100 ms,
- memory pressure: PyTorch leaves freed buffers in the malloc arenas, so the process grows into swap.
"""
from __future__ import annotations

import ctypes
import gc
import logging
import sys
import threading
from collections import deque

import numpy as np

log = logging.getLogger("droplight.runtime")

SWITCH_INTERVAL_S = 0.0005
_frozen: set = set()


def tune_process():
    """Call once at startup, after the imports: short lock hand-over, start-up objects excluded from collections."""
    sys.setswitchinterval(SWITCH_INTERVAL_S)
    gc.collect()
    gc.freeze()


def freeze_once(tag: str):
    """Exclude everything alive now (freshly imported libraries, a loaded model) from garbage collections. Only once
    per tag: freezing after every song would keep that song's garbage forever."""
    if tag not in _frozen:
        _frozen.add(tag)
        gc.freeze()


def release_memory():
    """Give freed malloc memory back to the system (glibc only; elsewhere nothing happens)."""
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


class FrameClock:
    """Fixed-rate schedule on the monotonic clock without drift. Frames missed during a stall are skipped, never
    sent as a burst: a burst looks like a fast-forward and floods the Wi-Fi of the LED controller."""

    def __init__(self, now: float):
        self.next_t = now
        self.skipped = 0

    def delay(self, now: float, period: float) -> float:
        """Advance to the next frame; returns the seconds to wait (0 = render at once)."""
        self.next_t += period
        behind = now - self.next_t
        if behind >= period:
            n = int(behind / period)
            self.next_t += n * period
            self.skipped += n
        return max(0.0, self.next_t - now)


class Timing:
    """Recent frame gaps, render times and audio block times (Dev tab, ``/api/dev``)."""
    STALL_S = 0.25             # a gap between two frames that is clearly visible
    LOG_EVERY_S = 300.0

    def __init__(self, size=2400):
        self.gaps, self.render, self.audio = deque(maxlen=size), deque(maxlen=size), deque(maxlen=size)
        self.last = None
        self.stalls = 0
        self._logged = None
        self._lock = threading.Lock()

    def frame(self, start: float, end: float):
        with self._lock:
            gap = None if self.last is None else start - self.last
            self.last = start
            self.render.append(end - start)
            if gap is None:
                return
            self.gaps.append(gap)
            if gap < self.STALL_S:
                return
            self.stalls += 1
            tell = self._logged is None or start - self._logged > self.LOG_EVERY_S
            if tell:
                self._logged = start
        if tell:
            log.warning("lights stalled for %.0f ms (%d stalls since start)", gap * 1e3, self.stalls)

    def audio_block(self, seconds: float):
        with self._lock:
            self.audio.append(seconds)

    def summary(self) -> dict:
        with self._lock:
            series = {"frame_gap_ms": list(self.gaps), "render_ms": list(self.render), "audio_ms": list(self.audio)}
            stalls = self.stalls
        out = {"stalls": stalls}
        for k, v in series.items():
            a = np.array(v) * 1e3
            out[k] = {"p50": round(float(np.percentile(a, 50)), 2), "p99": round(float(np.percentile(a, 99)), 2),
                      "max": round(float(a.max()), 2)} if len(a) else None
        g = series["frame_gap_ms"]
        out["fps"] = round(len(g) / sum(g), 1) if g and sum(g) > 0 else None
        return out


