"""Recognising the song by sound (when no player reports what is playing).

Recognizers take ~10 s of the live input and return ``{title, artist, duration, isrc, offset, score}``
(``offset`` = song position at the start of the clip, when the service tells it):

- :class:`AcoustIDRecognizer` - official AcoustID web service + Chromaprint (``pyacoustid`` and the ``fpcalc``
  tool; free API key from acoustid.org). Chromaprint fingerprints are made for whole files: a 10 s clip from the
  middle of a song is often not found; it works best right after the song starts.
- :class:`ShazamRecognizer` - **unofficial** Shazam API through ``shazamio``. Works from any part of the song,
  but it is not an official API: it may stop working at any time and using it may break Shazam's terms.
  Disabled by default.

:class:`RecognitionManager` decides when to listen (no now-playing info for ``idle_s`` and no scenario, a
re-check every ``interval_s``, or when the sync is lost) and rate-limits the requests.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import shutil
import tempfile
import threading
import time
from collections import deque

import numpy as np

log = logging.getLogger("droplight.recognition")

MIN_GAP_S = 20.0            # never ask a service more often than this
MAX_PER_HOUR = 40
SYNC_LOST_S = 25.0          # a recognised song without sync for this long -> recognise again


def to_wav_bytes(y: np.ndarray, sr: int) -> bytes:
    import wave
    pcm = (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm)
    return buf.getvalue()


class Recognizer:
    name = ""
    official = True

    def available(self) -> bool:
        return True

    def recognize(self, y: np.ndarray, sr: int) -> dict | None:
        raise NotImplementedError


class AcoustIDRecognizer(Recognizer):
    name = "acoustid"

    def __init__(self, api_key: str):
        self.key = (api_key or "").strip()

    def available(self):
        if not self.key:
            return False
        try:
            import acoustid  # noqa: F401
        except ImportError:
            return False
        return bool(shutil.which(os.environ.get("FPCALC", "fpcalc")))

    def recognize(self, y, sr):
        import acoustid
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "clip.wav")
            with open(p, "wb") as f:
                f.write(to_wav_bytes(y, sr))
            duration, fp = acoustid.fingerprint_file(p, force_fpcalc=True)
        res = acoustid.lookup(self.key, fp, duration, meta=["recordings"])
        if res.get("status") != "ok":
            raise RuntimeError(f"AcoustID: {res.get('error', {}).get('message', res)}")
        best = None
        for r in res.get("results") or []:
            for rec in r.get("recordings") or []:
                if rec.get("title") and (best is None or r.get("score", 0) > best[0]):
                    best = (r.get("score", 0), rec)
        if not best or best[0] < 0.5:
            return None
        sc, rec = best
        return {"title": rec["title"], "artist": ", ".join(a.get("name", "") for a in rec.get("artists") or []),
                "duration": rec.get("duration"), "isrc": "", "offset": None, "score": float(sc),
                "id": rec.get("id")}


class ShazamRecognizer(Recognizer):
    name = "shazam"
    official = False

    def available(self):
        try:
            import shazamio  # noqa: F401
        except ImportError:
            return False
        return True

    def recognize(self, y, sr):
        from shazamio import Shazam

        async def go():
            return await Shazam().recognize(to_wav_bytes(y, sr))

        out = asyncio.run(go())
        track = (out or {}).get("track") or {}
        if not track.get("title"):
            return None
        m = ((out or {}).get("matches") or [{}])[0]
        off = m.get("offset")
        return {"title": track["title"], "artist": track.get("subtitle") or "", "duration": None,
                "isrc": track.get("isrc") or "", "offset": float(off) if off is not None else None,
                "score": 1.0, "id": track.get("key")}


def build_recognizers(rcfg: dict) -> list[Recognizer]:
    out = []
    if rcfg.get("acoustid_key"):
        out.append(AcoustIDRecognizer(rcfg["acoustid_key"]))
    if rcfg.get("shazam"):
        out.append(ShazamRecognizer())
    return out


class RecognitionManager:
    def __init__(self, sr: int, clock=time.time, recognizers=None):
        self.sr = sr
        self.clock = clock
        self.cfg = {"enabled": False}
        self._fixed = recognizers            # tests inject fake recognizers
        self.recognizers: list[Recognizer] = list(recognizers or [])
        self.buf: deque = deque()
        self.buf_n = 0
        self.buf_end = None                  # unix time of the newest sample
        self.busy = False
        self.last_attempt = 0.0
        self.misses = 0
        self.history: deque = deque()        # attempt times (hourly cap)
        self.last_result = None
        self.last_error = None
        self.lock = threading.Lock()

    def configure(self, rcfg: dict):
        self.cfg = dict(rcfg or {})
        if self._fixed is None:
            self.recognizers = build_recognizers(self.cfg)
        if not self.enabled:
            with self.lock:
                self.buf.clear()
                self.buf_n = 0

    @property
    def enabled(self):
        return bool(self.cfg.get("enabled")) and bool(self.recognizers)

    def clip_s(self):
        return float(self.cfg.get("clip_s", 10))

    def push(self, block):
        """Every audio block (audio thread)."""
        if not self.enabled:
            return
        with self.lock:
            self.buf.append(block)
            self.buf_n += len(block)
            self.buf_end = self.clock()
            limit = int((self.clip_s() + 2) * self.sr)
            while self.buf and self.buf_n - len(self.buf[0]) >= limit:
                self.buf_n -= len(self.buf.popleft())

    def clip(self):
        with self.lock:
            if self.buf_n < self.clip_s() * self.sr * 0.95:
                return None, None
            y = np.concatenate(list(self.buf))[-int(self.clip_s() * self.sr):]
            return y, self.buf_end - len(y) / self.sr

    def due(self, now, *, last_player_info, song_by_recognition, has_song, synced, ready_since, sound_recent):
        """Should we listen now?"""
        if not self.enabled or self.busy or not sound_recent:
            return False
        idle_s = float(self.cfg.get("idle_s", 15))
        if last_player_info is not None and now - last_player_info < idle_s:
            return False                     # Home Assistant / Spotify tell us what plays
        while self.history and now - self.history[0] > 3600:
            self.history.popleft()
        if len(self.history) >= MAX_PER_HOUR:
            return False
        gap = now - self.last_attempt
        if gap < MIN_GAP_S:
            return False
        interval = float(self.cfg.get("interval_s", 60))
        if song_by_recognition:
            if not synced and ready_since is not None and now - ready_since > SYNC_LOST_S:
                return True                  # sync lost (other song? a seek?)
            return gap >= interval           # periodic re-check: the song may have changed
        if has_song and synced:
            return False
        # nothing known: back off after misses (silence-like music, unknown tracks)
        return gap >= min(interval * 5, MIN_GAP_S * (2 ** min(self.misses, 4)))

    def run(self):
        """Record the clip and ask the recognizers (blocking; the engine runs it in a thread).
        Returns a media dict for Engine.media() or None."""
        y, t_start = self.clip()
        now = self.clock()
        self.last_attempt = now
        self.history.append(now)
        if y is None:
            return None
        for r in self.recognizers:
            try:
                if not r.available():
                    continue
                res = r.recognize(y, self.sr)
            except Exception as e:
                self.last_error = f"{r.name}: {e}"
                log.warning("recognition via %s failed: %s", r.name, e)
                continue
            if res and res.get("title"):
                self.misses = 0
                self.last_error = None
                self.last_result = {**res, "recognizer": r.name, "at": now}
                log.info("recognised by %s: %s - %s (offset %s)", r.name, res.get("artist"), res["title"],
                         res.get("offset"))
                m = {"title": res["title"], "artist": res.get("artist") or "", "duration": res.get("duration"),
                     "isrc": res.get("isrc") or "", "state": "playing", "source": "recognition",
                     "recognizer": r.name}
                if res.get("offset") is not None:
                    m["position"] = float(res["offset"])
                    m["position_updated_at"] = t_start
                return m
        self.misses += 1
        return None

    def status(self):
        return {"enabled": self.enabled, "recognizers": [{"name": r.name, "official": r.official,
                                                          "available": r.available()} for r in self.recognizers],
                "last_attempt": self.last_attempt or None, "last_error": self.last_error,
                "last_result": self.last_result}
