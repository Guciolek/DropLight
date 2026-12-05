"""Local music library: scan folders, read tags (mutagen), cache the index, match artist + title + duration."""
from __future__ import annotations

import json
import logging
import os
import re
import time

from .matching import Candidate, rank
from .providers import short_hash

log = logging.getLogger("droplight.sources.library")

AUDIO_EXT = {".mp3", ".flac", ".m4a", ".mp4", ".aac", ".ogg", ".oga", ".opus", ".wav", ".aif", ".aiff", ".wma",
             ".alac", ".ape", ".wv"}
RESCAN_S = 300.0            # walk the folders again at most every 5 minutes
MAX_FILES = 200_000


def read_tags(path: str) -> dict:
    """title / artist / isrc / duration of an audio file (mutagen; falls back to 'Artist - Title' file names)."""
    title = artist = isrc = ""
    duration = None
    try:
        import mutagen
        f = mutagen.File(path, easy=True)
        if f is not None:
            tags = f.tags or {}

            def first(k):
                try:
                    v = tags.get(k)
                except Exception:
                    v = None
                if isinstance(v, (list, tuple)):
                    v = v[0] if v else ""
                return str(v or "").strip()

            title, artist, isrc = first("title"), first("artist") or first("albumartist"), first("isrc")
            if getattr(f, "info", None) is not None and getattr(f.info, "length", None):
                duration = float(f.info.length)
    except ImportError:
        pass
    except Exception as e:
        log.debug("tags of %s: %s", path, e)
    if not title:
        stem = os.path.splitext(os.path.basename(path))[0]
        stem = re.sub(r"^\d{1,3}[\s._-]+", "", stem)          # "01 - Artist - Title"
        if " - " in stem:
            a, t = stem.split(" - ", 1)
            artist = artist or a.strip()
            title = t.strip()
        else:
            title = stem
    if duration is None:
        try:
            import soundfile as sf
            info = sf.info(path)
            duration = info.frames / float(info.samplerate)
        except Exception:
            pass
    return {"title": title, "artist": artist, "isrc": isrc, "duration": duration}


class Library:
    def __init__(self, dirs, index_path):
        self.dirs = [os.path.expanduser(d) for d in (dirs or []) if isinstance(d, str) and d.strip()]
        self.index_path = index_path
        self._entries = None
        self._scanned = 0.0

    def _load(self):
        try:
            with open(self.index_path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("dirs") == self.dirs:
                return d.get("files") or {}, float(d.get("scanned_at") or 0)
        except Exception:
            pass
        return {}, 0.0

    def _save(self, files):
        os.makedirs(os.path.dirname(self.index_path) or ".", exist_ok=True)
        tmp = self.index_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"dirs": self.dirs, "scanned_at": time.time(), "files": files}, f, ensure_ascii=False)
        os.replace(tmp, self.index_path)

    def scan(self, force=False) -> dict:
        """path -> {title, artist, isrc, duration, size, mtime}; incremental (only new / changed files are read)."""
        if self._entries is None:
            self._entries, self._scanned = self._load()
        if not force and time.time() - self._scanned < RESCAN_S and self._entries is not None:
            return self._entries
        old, new, changed = self._entries or {}, {}, False
        for root_dir in self.dirs:
            for root, dnames, fnames in os.walk(root_dir, followlinks=True):
                dnames[:] = [d for d in dnames if not d.startswith(".")]
                for fn in fnames:
                    if os.path.splitext(fn)[1].lower() not in AUDIO_EXT or len(new) >= MAX_FILES:
                        continue
                    p = os.path.join(root, fn)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    e = old.get(p)
                    if e and e.get("size") == st.st_size and e.get("mtime") == int(st.st_mtime):
                        new[p] = e
                        continue
                    e = read_tags(p)
                    e.update(size=st.st_size, mtime=int(st.st_mtime))
                    new[p] = e
                    changed = True
        if changed or set(new) != set(old) or not self._scanned:
            try:
                self._save(new)
            except OSError as ex:
                log.warning("saving the library index failed: %s", ex)
        self._entries, self._scanned = new, time.time()
        log.info("music library: %d files in %d folders", len(new), len(self.dirs))
        return new

    def candidates(self, duration=None) -> list[Candidate]:
        out = []
        for p, e in self.scan().items():
            d = e.get("duration")
            if duration and d and abs(d - duration) > 8:
                continue                                    # cheap pre-filter, scoring rejects > 6 s anyway
            out.append(Candidate("local", "local_" + short_hash(f"{p}|{e.get('size')}|{e.get('mtime')}"),
                                 title=e.get("title") or "", artist=e.get("artist") or "", duration=d,
                                 url=p, isrc=e.get("isrc") or "", extra={"path": p}))
        return out

    def search(self, title, artist="", duration=None, isrc="") -> list[Candidate]:
        return rank(self.candidates(duration), title, artist, duration, isrc)[:5]
