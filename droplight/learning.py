"""Continuous learning: record features (never audio) of songs that played with a synced scenario.

When a song scenario stays synced (confidence >= 0.5) for at least 60 s of the song, the collector saves one
``.npz`` per play with the live input's log-mel spectrogram, the song's beats mapped onto it and per-beat labels
from the scenario. These files can be used to train the AI model on what really plays in the room (through the
room's own audio chain: TV, grabber, microphone ...).

Feature format (same as the training data of the model):

- ``logmel``  float16 [64, T]: log1p(mel power), 64 bands 30 Hz - 11 kHz, 22 050 Hz, window 2048, hop 512.
  Computed exactly like the live model does it (:mod:`droplight.model_ai`): the 44.1 kHz input is low-pass
  filtered and decimated to 22 050 Hz, periodic Hann window, power spectrum, the model's ``mel_fb`` (librosa slaney
  mel filters). This matches ``librosa.feature.melspectrogram(sr=22050, n_fft=2048, hop_length=512, n_mels=64,
  fmin=30, fmax=11000)``; frame j is centred at ``offset_s + j * 512 / 22050`` of the song.
- ``beats``   int32 [B]: frame indices of the song's beats (scenario beats mapped through the sync offset).
- ``lab``     int64 [B]: part per beat from the scenario (0 calm, 1 buildup, 2 pause, 3 drop).
- ``za``      int64 [B]: beats to the next drop start (0: <=4, 1: <=8, 2: <=16, 3: later / none).
- metadata: ``kind`` ("live" = input audio, "orig" = the original track the scenario was built from), ``title``,
  ``artist``, ``provider``, ``id``, ``tempo``, ``offset_s``, ``confidence``, ``date`` (ISO), ``dl`` (seconds),
  plus ``nazwa`` / ``wykonawca`` (title / artist, names used by the original training code).

Files: ``live_<date>_<id>.npz`` (one per play; the same song again within 24 h only when it is a different
stretch of it) and ``orig_<id>.npz`` (once per song, when the scenario's features are available). The folder is
capped at ``max_gb``: the oldest files are deleted first.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("droplight.learning")

FRAME_S = 512 / 22050
CENTER_S = 1024 / 22050          # a live frame ends at the newest sample; its window centre is 1024 samples earlier
MIN_CONF = 0.5
MIN_SPAN_S = 60.0
DEDUP_S = 24 * 3600
SEEK_DELTA_S = 1.0               # sync offset jump larger than this = seek -> a new stretch
BUFFER_S = 30 * 60
WEAK_MAX_S = 10.0                # confidence below MIN_CONF for longer than this ends the stretch


def _safe(s):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s or "song"))[:60].strip("_") or "song"


def to_drop_classes(parts):
    """Beats to the next drop start per beat -> 0 (<=4), 1 (<=8), 2 (<=16), 3 (later / no drop)."""
    parts = np.asarray(parts)
    starts = [b for b in range(len(parts)) if parts[b] == 3 and (b == 0 or parts[b - 1] != 3)]
    out = np.full(len(parts), 3, np.int64)
    j = 0
    for b in range(len(parts)):
        while j < len(starts) and starts[j] <= b:
            j += 1
        if j < len(starts):
            d = starts[j] - b
            out[b] = 0 if d <= 4 else 1 if d <= 8 else 2 if d <= 16 else 3
    return out


class Collector:
    def __init__(self, cfg=None, mel_fb=None, clock=time.time):
        self.clock = clock
        self.mel_fb = mel_fb
        self.stream = None
        self.lock = threading.RLock()
        self.seg = None
        self.last_saved = None
        self.last_error = None
        self.saving = 0
        self._buf = None
        self._times = None
        self._n = 0                      # frames written in total (ring index = _n % size)
        self.configure(cfg or {})

    # ---------- configuration ----------
    def configure(self, cfg):
        self.enabled = bool(cfg.get("enabled", False))
        self.dir = Path(os.path.expanduser(str(cfg.get("dir") or "~/.local/share/droplight/learning")))
        self.max_bytes = int(float(cfg.get("max_gb", 2)) * 1e9)
        if self.enabled and self._buf is None:
            size = int(BUFFER_S / FRAME_S)
            self._buf = np.zeros((size, 64), np.float16)
            self._times = np.full(size, -1e9, np.float64)
        if not self.enabled:
            self.seg = None

    def status(self):
        st = {"enabled": self.enabled, "recording": self.seg is not None and self.seg["steady"]}
        if self.enabled:
            st["last_saved"] = self.last_saved
            try:
                st["share"] = self.share_summary()
            except Exception:
                pass
        return st

    # ---------- audio ----------
    def audio_block(self, block, t_end):
        """Own mel pipeline (when the live model is not loaded)."""
        if self.stream is None:
            from .model_ai import MelStream, default_mel_fb
            self.stream = MelStream(self.mel_fb if self.mel_fb is not None else default_mel_fb())
        for mel in self.stream.block(block):
            self.mel_frame(mel, t_end)

    def mel_frame(self, mel, t_end):
        """One mel power frame [64] whose window ends at engine time t_end."""
        if not self.enabled or self._buf is None:
            return
        i = self._n % len(self._buf)
        self._buf[i] = np.log1p(np.maximum(np.asarray(mel, np.float32), 0)).astype(np.float16)
        self._times[i] = t_end - CENTER_S
        self._n += 1

    def frames(self, t0, t1):
        """(times, logmel [T, 64]) of the buffered frames with centre time in [t0, t1], in time order."""
        if self._buf is None or self._n == 0:
            return np.zeros(0), np.zeros((0, 64), np.float16)
        size = len(self._buf)
        k = min(self._n, size)
        order = (np.arange(self._n - k, self._n)) % size
        ts = self._times[order]
        m = (ts >= t0) & (ts <= t1)
        return ts[m], self._buf[order[m]]

    # ---------- sync bookkeeping (every ~2 s) ----------
    def update(self, t_engine, t_unix, info):
        """info: None when no scenario is synced, else dict(scenario, delta, confidence, title, artist, match,
        cache_dir). Returns the path of a file saved now (in a thread) or None."""
        if not self.enabled:
            return None
        with self.lock:
            seg = self.seg
            if info is None or info.get("delta") is None:
                self.seg = None
                return self._finish(seg, t_unix)
            if float(info.get("confidence", 0)) < MIN_CONF:
                # a weak match: does not extend the stretch; a long weak period ends it
                if seg is not None:
                    seg.setdefault("weak_since", t_engine)
                    if t_engine - seg["weak_since"] > WEAK_MAX_S:
                        self.seg = None
                        return self._finish(seg, t_unix)
                return None
            d = info["scenario"]
            sid = str(d.get("id") or (info.get("match") or {}).get("id") or d.get("name") or info.get("title"))
            delta = float(info["delta"])
            if seg is not None and (seg["sid"] != sid or abs(delta - seg["delta"]) > SEEK_DELTA_S):
                self.seg = None
                self._finish(seg, t_unix)
                seg = None
            if seg is None:
                self.seg = {"sid": sid, "t0": t_engine, "t1": t_engine, "delta": delta, "deltas": [delta],
                            "confs": [float(info["confidence"])], "info": info, "steady": False}
                return None
            seg.pop("weak_since", None)
            seg["t1"] = t_engine
            seg["delta"] = 0.8 * seg["delta"] + 0.2 * delta
            seg["deltas"].append(delta)
            seg["confs"].append(float(info["confidence"]))
            seg["info"] = info
            seg["steady"] = seg["t1"] - seg["t0"] >= MIN_SPAN_S
            return None

    def flush(self, t_unix=None, wait=True):
        """Save the running stretch now (e.g. on shutdown)."""
        with self.lock:
            seg, self.seg = self.seg, None
        return self._finish(seg, self.clock() if t_unix is None else t_unix, wait=wait)

    def _finish(self, seg, t_unix, wait=False):
        if seg is None or seg["t1"] - seg["t0"] < MIN_SPAN_S:
            return None
        ts, lm = self.frames(seg["t0"], seg["t1"])
        if len(ts) < MIN_SPAN_S / FRAME_S * 0.9:
            return None
        th = threading.Thread(target=self._save_all, args=(seg, ts, lm, t_unix), name="droplight-learning",
                              daemon=True)
        self.saving += 1
        th.start()
        if wait:
            th.join(60)
        return True

    # ---------- saving ----------
    def _index_path(self):
        return self.dir / "index.json"

    def _index(self):
        try:
            return json.loads(self._index_path().read_text())
        except Exception:
            return []

    def _write_index(self, idx):
        tmp = self._index_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=0))
        os.replace(tmp, self._index_path())

    def _save_all(self, seg, ts, lm, t_unix):
        try:
            with self.lock:
                self.dir.mkdir(parents=True, exist_ok=True)
                idx = self._index()
                p = self._save_live(seg, ts, lm, t_unix, idx)
                q = self._save_orig(seg, t_unix, idx)
                if p or q:
                    self._write_index(idx)
                    self._cap(idx)
        except Exception as e:
            self.last_error = str(e)
            log.warning("learning: saving failed: %s", e)
        finally:
            self.saving -= 1

    def _meta(self, seg, kind, t_unix):
        info = seg["info"]
        d = info["scenario"]
        m = info.get("match") or d.get("match") or {}
        sb = np.asarray(d["beats"], np.float64)
        tempo = 60.0 / float(np.median(np.diff(sb))) if len(sb) > 2 else 0.0
        title = info.get("title") or m.get("title") or d.get("name") or ""
        artist = info.get("artist") or m.get("artist") or ""
        return {"kind": kind, "title": title, "artist": artist, "nazwa": title, "wykonawca": artist,
                "provider": str(m.get("provider") or ""), "id": seg["sid"], "tempo": round(tempo, 2),
                "confidence": round(float(np.mean(seg["confs"])), 3),
                "date": dt.datetime.fromtimestamp(t_unix).astimezone().isoformat(timespec="seconds")}

    def _save_live(self, seg, ts, lm, t_unix, idx):
        d = seg["info"]["scenario"]
        delta = float(np.median(seg["deltas"]))
        sb = np.asarray(d["beats"], np.float64)
        parts = np.asarray(d["parts"], np.int64)
        za_all = to_drop_classes(parts)
        t_first = float(ts[0])
        T = len(ts)
        fi = np.round((sb - delta - t_first) / FRAME_S).astype(np.int64)     # song beat -> live frame index
        keep = (fi >= 0) & (fi < T)
        if keep.sum() < 32:
            return None
        s0, s1 = t_first + delta, float(ts[-1]) + delta                    # song-time stretch
        now = t_unix
        for e in idx:
            if e.get("kind") == "live" and e.get("id") == seg["sid"] and now - e.get("saved", 0) < DEDUP_S:
                ov = max(0.0, min(s1, e["s1"]) - max(s0, e["s0"]))
                if ov > 0.5 * (s1 - s0):
                    log.info("learning: %s already saved in the last 24 h (same stretch), skipped", seg["sid"])
                    return None
        meta = self._meta(seg, "live", t_unix)
        meta.update(offset_s=round(s0, 3), dl=round(T * FRAME_S, 2))
        name = f"live_{dt.datetime.fromtimestamp(t_unix).strftime('%Y%m%d-%H%M%S')}_{_safe(seg['sid'])}.npz"
        path = self.dir / name
        self._write(path, logmel=np.ascontiguousarray(lm.T), beats=fi[keep].astype(np.int32),
                    lab=parts[keep], za=za_all[keep], **meta)
        idx.append({"file": name, "id": seg["sid"], "kind": "live", "saved": now, "s0": s0, "s1": s1,
                    "bytes": path.stat().st_size})
        self.last_saved = name
        log.info("learning: saved %s (%.0f s, %d beats)", name, T * FRAME_S, int(keep.sum()))
        return path

    def _save_orig(self, seg, t_unix, idx):
        if any(e.get("kind") == "orig" and e.get("id") == seg["sid"] for e in idx):
            return None
        cache = seg["info"].get("cache_dir")
        if not cache:
            return None
        src = Path(os.path.expanduser(str(cache))) / f"{_safe(seg['sid'])}.features.npz"
        if not src.exists():
            src = Path(os.path.expanduser(str(cache))) / f"{seg['sid']}.features.npz"
            if not src.exists():
                return None
        z = np.load(src)
        lm, beats = z["logmel"], z["beats"].astype(np.int32)
        parts = np.asarray(seg["info"]["scenario"]["parts"], np.int64)
        if len(parts) != len(beats):
            log.info("learning: original features of %s do not match the scenario beats", seg["sid"])
            return None
        meta = self._meta(seg, "orig", t_unix)
        meta.update(offset_s=0.0, dl=round(lm.shape[1] * FRAME_S, 2))
        name = f"orig_{_safe(seg['sid'])}.npz"
        path = self.dir / name
        self._write(path, logmel=lm.astype(np.float16), beats=beats, lab=parts, za=to_drop_classes(parts), **meta)
        idx.append({"file": name, "id": seg["sid"], "kind": "orig", "saved": t_unix, "s0": 0.0,
                    "s1": float(meta["dl"]), "bytes": path.stat().st_size})
        log.info("learning: saved %s", name)
        return path

    @staticmethod
    def _write(path, **arrays):
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "wb") as f:
            np.savez_compressed(f, **{k: (np.asarray(v) if not isinstance(v, str) else np.array(v))
                                      for k, v in arrays.items()})
        os.replace(tmp, path)

    # ---------- sharing (opt-in, the user downloads a package and sends it himself) ----------
    def _salt(self):
        """Random per-install salt: song ids are hashed with it, so a package never names the songs, while the same
        song stays the same id across packages of one install (live + original pair up, repeats deduplicate)."""
        p = self.dir / ".share_salt"
        try:
            return p.read_text().strip()
        except Exception:
            import secrets
            self.dir.mkdir(parents=True, exist_ok=True)
            s = secrets.token_hex(16)
            p.write_text(s)
            return s

    def _exported(self):
        try:
            return set(json.loads((self.dir / "exported.json").read_text()))
        except Exception:
            return set()

    def _labels_done(self):
        try:
            return int((self.dir / "exported_labels").read_text())
        except Exception:
            return 0

    def share_summary(self):
        """{files, mb, new_files, new_mb} of the learning folder (cached for 30 s; cheap enough for /api/state)."""
        now = self.clock()
        c = getattr(self, "_share_cache", None)
        if c and now - c[0] < 30:
            return c[1]
        files = sorted(self.dir.glob("*.npz")) if self.dir.exists() else []
        done = self._exported()
        size = sum(p.stat().st_size for p in files)
        new = [p for p in files if p.name not in done]
        out = {"files": len(files), "mb": round(size / 1e6, 1), "new_files": len(new),
               "new_mb": round(sum(p.stat().st_size for p in new) / 1e6, 1)}
        self._share_cache = (now, out)
        return out

    def export_package(self, max_bytes=24_000_000, only_new=True, labels_path=None, version=""):
        """Build an anonymous ZIP for sharing: features and labels only (no audio, no titles, artists, file names or
        exact dates). Newest songs first, live recordings with their original, up to ``max_bytes`` (GitHub accepts
        25 MB attachments). Returns (zip bytes, info) or (None, info) when there is nothing to send. Exported files
        are remembered, so the next package holds only new ones."""
        import hashlib
        import io
        import zipfile
        salt = self._salt()
        anon = lambda sid: hashlib.sha256((salt + str(sid)).encode()).hexdigest()[:16]
        files = sorted(self.dir.glob("*.npz"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if self.dir.exists() else []
        done = self._exported() if only_new else set()
        todo = [p for p in files if p.name not in done]
        keep = ("logmel", "beats", "lab", "za")
        buf = io.BytesIO()
        added, total, songs = [], 0, set()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
            for p in todo:
                try:
                    z = np.load(p)
                    kind = str(z["kind"]) if "kind" in z.files else ("orig" if p.name.startswith("orig_") else "live")
                    sid = anon(z["id"]) if "id" in z.files else anon(p.stem)
                    arrays = {k: z[k] for k in keep if k in z.files}
                    for k in ("tempo", "offset_s", "confidence", "dl", "provider"):
                        if k in z.files:
                            arrays[k] = z[k]
                    if "date" in z.files:
                        arrays["month"] = np.array(str(z["date"])[:7])
                    arrays["kind"] = np.array(kind)
                    arrays["id"] = np.array(sid)
                except Exception as e:
                    log.info("learning: %s skipped in the package: %s", p.name, e)
                    continue
                one = io.BytesIO()
                np.savez_compressed(one, **arrays)
                data = one.getvalue()
                if total + len(data) > max_bytes:
                    continue
                n = sum(1 for a in added if a[1] == sid and a[2] == kind)
                zf.writestr(f"{kind}_{sid}{'_' + str(n) if n else ''}.npz", data)
                added.append((p.name, sid, kind))
                songs.add(sid)
                total += len(data)
            labels, n_lines = [], 0
            lab_done = self._labels_done() if only_new else 0
            if labels_path and os.path.exists(labels_path):
                for i, line in enumerate(open(labels_path, encoding="utf-8")):
                    n_lines = i + 1
                    if i < lab_done:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if not r.get("id"):
                        continue
                    labels.append({"id": anon(r["id"]), "part": r.get("part"), "song_t": r.get("song_t"),
                                   "synced": r.get("synced"), "scenario_part": r.get("scenario_part"),
                                   "live_part": r.get("live_part"), "bpm": r.get("bpm")})
                if labels:
                    zf.writestr("labels.jsonl", "".join(json.dumps(r) + "\n" for r in labels))
            info = {"format": 1, "droplight": version, "files": len(added), "songs": len(songs),
                    "labels": len(labels), "bytes": total,
                    "left_for_next": len(todo) - len(added)}
            if not added and not labels:
                return None, info
            zf.writestr("manifest.json", json.dumps(info, indent=1))
        if added:
            done = self._exported() | {a[0] for a in added}
            tmp = self.dir / "exported.json.tmp"
            tmp.write_text(json.dumps(sorted(done)))
            os.replace(tmp, self.dir / "exported.json")
        if labels:
            (self.dir / "exported_labels").write_text(str(n_lines))
        self._share_cache = None
        return buf.getvalue(), info

    def _cap(self, idx):
        files = sorted(self.dir.glob("*.npz"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        removed = set()
        while files and total > self.max_bytes:
            p = files.pop(0)
            total -= p.stat().st_size
            p.unlink()
            removed.add(p.name)
            log.info("learning: removed %s (size limit)", p.name)
        if removed:
            idx[:] = [e for e in idx if e.get("file") not in removed]
            self._write_index(idx)
