"""Song scenario: a "scripted" show when we know which song is playing (title from Home Assistant).

- :func:`build` / :func:`from_audio_file`: analyse the WHOLE song (beats + parts from the teacher
  :func:`droplight.features.labels`) plus an envelope used for matching (bass and overall hits every ~23 ms).
- :func:`fetch` : legacy YouTube-only lookup (kept for compatibility); the engine uses
  :func:`droplight.sources.resolver.fetch` (local files, media servers, YouTube Music, YouTube, SoundCloud).
- :class:`ScenarioTracker`: compares what the audio input hears with the song envelope around the position
  reported by Home Assistant, finds the exact offset (engine clock -> song time) and provides song parts ahead
  of time (e.g. the exact time of the next drop).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path

import numpy as np

log = logging.getLogger("droplight.scenario")

PERIOD = 512 / 22050               # envelope step in seconds (~23 ms)
PARTS = ["calm", "buildup", "pause", "drop"]
SHOW_PARTS = PARTS + ["verse"]      # "verse" = a drop beat marked as sung verse by the parts model (parts_model.py)
LOUD_THRESHOLD = 0.7               # a bar louder than 70% of the song range = drop (when the teacher missed the kick)
DURATION_TOLERANCE_S = 4.0
STATUSES = ("idle", "searching", "downloading", "analyzing", "ready", "not_found", "too_long", "error")


def _envelope(k, e):
    """k, e: log energy of bass and of everything every PERIOD -> matching features (hits + level)."""
    dk = np.maximum(0, np.diff(k, prepend=k[0]))
    de = np.maximum(0, np.diff(e, prepend=e[0]))
    return np.stack([dk, de, e - np.convolve(e, np.ones(43) / 43, mode="same")]).astype(np.float32)


def _ncc_scan(features, fl, i0, i1):
    """res[j] = mean(fl * zscore(features[:, i0 + j : i0 + j + n])) for j in 0..i1-i0-1 (FFT, vectorised).
    fl: live features already z-scored per row, shape [rows, n]."""
    rows, n = fl.shape
    m = i1 - i0
    seg = np.asarray(features[:, i0:i1 + n - 1], np.float64)
    nfft = 1 << int(np.ceil(np.log2(seg.shape[1] + n)))
    res = np.zeros(m)
    for r in range(rows):
        x = seg[r]
        c = np.fft.irfft(np.fft.rfft(x, nfft) * np.conj(np.fft.rfft(np.asarray(fl[r], np.float64), nfft)), nfft)[:m]
        cs = np.concatenate([[0.0], np.cumsum(x)])
        cs2 = np.concatenate([[0.0], np.cumsum(x * x)])
        mean = (cs[n:n + m] - cs[:m]) / n
        var = np.maximum((cs2[n:n + m] - cs2[:m]) / n - mean ** 2, 0.0)
        res += c / (np.sqrt(var) + 1e-6)
    return (res / (rows * n)).astype(np.float32)


# ---------------------------------------------------------------- building a scenario
def build(logmel_log1p, beats, name=""):
    """logmel_log1p: [64, T] log1p(mel power) at 22 050 Hz / hop 512; beats: frame indices. Returns a JSON-able dict."""
    from .features import labels, log_mel, mel_frequencies
    fr = mel_frequencies()
    beats = np.asarray(beats, dtype=np.int64)
    lm = log_mel(np.expm1(np.asarray(logmel_log1p, np.float32)))
    lab, _ = labels(lm, beats, fr)
    pw = np.exp(lm)
    # fix: in original recordings the kick is often quiet (a TV / AV chain boosts it), so the teacher misses
    # obvious drops -> a loud section lasting >= 2 bars is a drop too (only where the teacher said "calm")
    e_ = np.log(pw.sum(axis=0))
    B = len(beats)
    Eb = np.array([e_[beats[i]:(beats[i + 1] if i + 1 < B else beats[i] + 20)].mean() for i in range(B)])
    lo, hi = np.percentile(Eb, 10), np.percentile(Eb, 95)
    En = (Eb - lo) / (hi - lo + 1e-9)
    nt = B // 4
    Et = np.array([En[4 * j:4 * j + 4].mean() for j in range(nt)])
    loud = Et >= LOUD_THRESHOLD
    j = 0
    while j < nt:
        if loud[j]:
            k2 = j
            while k2 < nt and loud[k2]:
                k2 += 1
            if k2 - j >= 2:
                for b in range(4 * j, min(B, 4 * k2)):
                    if lab[b] == 0:          # only "calm" (buildup and pauses stay)
                        lab[b] = 3
            j = k2
        else:
            j += 1
    k = np.log(pw[fr < 130].sum(axis=0) + 1e-3)
    e = np.log(pw.sum(axis=0) + 1e-3)
    return {"name": name, "period": PERIOD, "k": np.round(k, 3).tolist(), "e": np.round(e, 3).tolist(),
            "beats": np.round(beats * PERIOD, 3).tolist(), "parts": [int(x) for x in lab],
            "length": round(lm.shape[1] * PERIOD, 2)}


def analyze_samples(y, name="", keep=None):
    """y: mono float32 at 22 050 Hz. keep: optional dict that receives ``logmel`` (log1p, float16) and ``beats``
    (frame indices) of the analysis (used by the learning collector)."""
    import librosa
    mel = librosa.feature.melspectrogram(y=y, sr=22050, n_fft=2048, hop_length=512, n_mels=64, fmin=30, fmax=11000)
    onset = librosa.onset.onset_strength(y=y, sr=22050, hop_length=512)
    _, beats = librosa.beat.beat_track(onset_envelope=onset, sr=22050, hop_length=512, start_bpm=135, tightness=200)
    if keep is not None:
        keep["logmel"] = np.log1p(mel).astype(np.float16)
        keep["beats"] = np.asarray(beats, np.int32)
    return build(np.log1p(mel), beats, name)


def from_audio_file(path, name=""):
    import librosa
    y, _ = librosa.load(str(path), sr=22050, mono=True)
    return analyze_samples(y, name)


def normalize(d: dict) -> dict:
    """Accept both the current format and the legacy prototype format (Polish keys)."""
    if "parts" in d and "beats" in d:
        return d
    m = {"nazwa": "name", "okres": "period", "bity": "beats", "czesci": "parts", "dl": "length"}
    return {m.get(k, k): v for k, v in d.items()}


# ---------------------------------------------------------------- finding + downloading
def ffmpeg_location():
    """Directory or binary path of ffmpeg: $DROPLIGHT_FFMPEG or PATH."""
    env = os.environ.get("DROPLIGHT_FFMPEG")
    if env:
        return env
    return shutil.which("ffmpeg")


def _ytdlp_cli():
    return shutil.which("yt-dlp")


def video_id_from_content_id(content_id: str | None):
    """YouTube Music track id (Music Assistant) or a YouTube URL -> (video id, is_ytmusic)."""
    if not content_id:
        return None, False
    m = re.search(r"ytmusic[^/]*://track/([\w-]{11})", content_id)
    if m:
        return m.group(1), True
    m = re.search(r"music\.youtube\.com/watch\?v=([\w-]{11})", content_id)
    if m:
        return m.group(1), True
    m = re.search(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]{11})", content_id)
    if m:
        return m.group(1), False
    return None, False


def search_youtube(title, artist="", duration=None, n=5):
    """Video id of the best match among the first n search results (duration within +-4 s when known)."""
    q = f"{title} {artist}".strip()
    cands = []
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True,
                               "skip_download": True}) as ydl:
            info = ydl.extract_info(f"ytsearch{n}:{q}", download=False)
        for e in info.get("entries") or []:
            if e and e.get("id") and e.get("duration"):
                cands.append((e["id"], float(e["duration"]), e.get("title") or ""))
    except ImportError:
        cli = _ytdlp_cli()
        if not cli:
            raise RuntimeError("yt-dlp is not installed (pip install droplight[scenario])")
        r = subprocess.run([cli, "--no-warnings", "--flat-playlist", "--print", "%(id)s\t%(duration)s\t%(title)s",
                            f"ytsearch{n}:{q}"], capture_output=True, text=True, timeout=60)
        for line in r.stdout.splitlines():
            p = line.split("\t")
            if len(p) >= 2 and p[1] not in ("NA", "None", ""):
                cands.append((p[0], float(p[1]), p[2] if len(p) > 2 else ""))
    if not cands:
        return None
    from .sources.matching import Candidate, rank
    ranked = rank([Candidate("youtube", c[0], title=c[2], duration=c[1]) for c in cands], title, artist, duration)
    if not ranked:
        log.info("no matching result for %r (%s s): %s", q, duration, [(c[2], round(c[1])) for c in cands])
        return None
    return ranked[0].id


YTDLP_HINT = ("YouTube often blocks older yt-dlp releases; update it "
              "(re-run install.sh or 'pip install -U yt-dlp' in DropLight's environment)")


def _with_ytdlp_hint(exc):
    """Append an update hint to HTTP 403 / bot-check errors from yt-dlp, else return exc unchanged."""
    msg = str(exc)
    if ("403" in msg or "Sign in to confirm" in msg) and YTDLP_HINT not in msg:
        return RuntimeError(f"{msg} ({YTDLP_HINT})")
    return exc


YTDLP_RETRY_DELAYS = (2.0, 5.0)


def ytdlp_with_retry(fn, *args):
    """Run a yt-dlp download; YouTube's HTTP 403s are often momentary, so retry those a few times
    (with a fresh output dir state) and finally raise with an update hint."""
    import time
    for delay in (*YTDLP_RETRY_DELAYS, None):
        try:
            return fn(*args)
        except Exception as e:
            hinted = _with_ytdlp_hint(e)
            if hinted is e:
                raise
            if delay is None:
                raise hinted from e
            log.info("yt-dlp got %s, retrying in %.0f s", str(e)[-40:], delay)
            time.sleep(delay)


def download_audio(video_id, out_dir, ytmusic=False):
    """Download the best audio stream into out_dir; returns the file path."""
    return ytdlp_with_retry(_download_audio, video_id, out_dir, ytmusic)


def _download_audio(video_id, out_dir, ytmusic=False):
    url = f"https://{'music' if ytmusic else 'www'}.youtube.com/watch?v={video_id}"
    ff = ffmpeg_location()
    try:
        import yt_dlp
        opts = {"quiet": True, "no_warnings": True, "noprogress": True, "format": "bestaudio/best",
                "outtmpl": os.path.join(out_dir, "a.%(ext)s"), "noplaylist": True}
        if ff:
            opts["ffmpeg_location"] = ff
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except ImportError:
        cli = _ytdlp_cli()
        if not cli:
            raise RuntimeError("yt-dlp is not installed")
        cmd = [cli, "-q", "--no-warnings", "-f", "bestaudio/best", "-o", os.path.join(out_dir, "a.%(ext)s"), url]
        if ff:
            cmd[1:1] = ["--ffmpeg-location", ff]
        subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=True)
    files = [f for f in os.listdir(out_dir) if f.startswith("a.")]
    if not files:
        raise RuntimeError("download produced no file")
    return os.path.join(out_dir, files[0])


def decode_audio(path, out_dir):
    """Any audio file -> mono float32 at 22 050 Hz (ffmpeg when available, else librosa/audioread)."""
    ff = ffmpeg_location()
    if ff:
        exe = os.path.join(ff, "ffmpeg") if os.path.isdir(ff) else ff
        wav = os.path.join(out_dir, "decoded.wav")
        subprocess.run([exe, "-v", "error", "-y", "-i", path, "-ac", "1", "-ar", "22050", wav],
                       check=True, timeout=300)
        path = wav
    import librosa
    y, _ = librosa.load(path, sr=22050, mono=True)
    return y


class Cache:
    def __init__(self, cache_dir):
        self.dir = Path(os.path.expanduser(str(cache_dir)))

    def _index_path(self):
        return self.dir / "index.json"

    def _index(self):
        try:
            return json.loads(self._index_path().read_text())
        except Exception:
            return {}

    @staticmethod
    def key(title, artist, duration):
        return f"{title}|{artist}|{round(duration or 0)}"

    def lookup_key(self, key):
        return self._index().get(key)

    def remember_key(self, key, vid):
        self.dir.mkdir(parents=True, exist_ok=True)
        idx = self._index()
        idx[key] = vid
        tmp = self._index_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False))
        os.replace(tmp, self._index_path())

    def load(self, vid):
        p = self.dir / f"{vid}.json"
        if p.exists():
            return normalize(json.loads(p.read_text()))
        return None

    def save(self, vid, d):
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self.dir / f"{vid}.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        os.replace(tmp, p)


def fetch(title, artist="", duration=None, content_id="", cache_dir="~/.cache/droplight/scenarios",
          max_length_s=1200, status=lambda s: None, search=search_youtube, download=download_audio,
          analyze=None):
    """Find, download and analyse a song (blocking; run it in a thread). Reports progress via status(str).
    Returns the scenario dict or None (status tells why)."""
    if duration and duration > max_length_s:
        status("too_long")
        return None
    cache = Cache(cache_dir)
    key = Cache.key(title, artist, duration)
    status("searching")
    vid, ytm = video_id_from_content_id(content_id)
    if not vid:
        vid = cache.lookup_key(key)
    if not vid:
        vid = search(title, artist, duration)
        if not vid:
            status("not_found")
            return None
    d = cache.load(vid)
    if d is None:
        with tempfile.TemporaryDirectory() as td:
            status("downloading")
            f = download(vid, td, ytm)
            status("analyzing")
            name = f"{title} ({artist})" if artist else title
            if analyze is not None:
                d = analyze(f, name)
            else:
                d = analyze_samples(decode_audio(f, td), name)
        d["id"] = vid
        cache.save(vid, d)
        log.info("scenario %s ready (%.0f s of music)", vid, d.get("length", 0))
    cache.remember_key(key, vid)
    status("ready")
    return d


# ---------------------------------------------------------------- engine: live matching
class ScenarioTracker:
    WINDOW_S = 16.0        # how many recent seconds of audio are compared
    SEARCH_S = 6.0         # +- seconds around the position reported by the media player
    THRESHOLD = 0.45       # minimal correlation to accept a match
    TIMEOUT_S = 12.0       # without confirmation for this long -> back to the model
    JUMP_MARGIN = 0.1      # correlation margin needed to move a locked offset by more than 0.5 s

    def __init__(self, lock=None):
        self.lock = lock or threading.RLock()       # the engine passes its own lock
        self.d = None
        self.live = deque(maxlen=int(40 / PERIOD))     # (engine t, k, e) every PERIOD
        self._acc = []
        self.pos = None            # (song position [s], unix time of that position, playing?)
        self.delta = None          # song_time = engine_t + delta
        self.verse = None          # per-beat verse marks from the parts model (or None)
        self.confidence = 0.0
        self.last_match = 0.0
        self.last_ok = 0.0
        self._hyp = []             # whole-song search: candidate offsets

    def set(self, d):
        d = normalize(d)
        self.d = d
        self.features = _envelope(np.array(d["k"], np.float32), np.array(d["e"], np.float32))
        self.beats = np.array(d["beats"], np.float32)
        self.parts = np.array(d["parts"], np.int8)
        v = d.get("verse")
        self.verse = np.array(v, np.int8) if v is not None and len(v) == len(self.parts) else None
        # part boundaries: (song time, new part)
        self.changes = self._changes(self.parts)
        self.show_changes = self._changes(self._show_parts())
        self.delta, self.confidence = None, 0.0
        self._hyp = []

    def _changes(self, parts):
        if not len(parts):
            return []
        return [(float(self.beats[0]), int(parts[0]))] + [
            (float(self.beats[i]), int(parts[i])) for i in range(1, len(parts)) if parts[i] != parts[i - 1]]

    def update_parts(self, parts, layers=None):
        """New part labels for the same song (e.g. from the layer teacher) without losing the sync."""
        if self.d is None or len(parts) != len(self.beats):
            return False
        self.d["parts"] = [int(x) for x in parts]
        if layers is not None:
            self.d["layers"] = layers
        self.parts = np.array(self.d["parts"], np.int8)
        self.changes = self._changes(self.parts)
        self.show_changes = self._changes(self._show_parts())
        return True

    def update_verse(self, verse):
        """Verse marks per beat (1 = the drop beat is a sung verse; played with the calmer look) for the same song."""
        if self.d is None or len(verse) != len(self.beats):
            return False
        self.d["verse"] = [int(x) for x in verse]
        self.verse = np.array(self.d["verse"], np.int8)
        self.show_changes = self._changes(self._show_parts())
        return True

    def _show_parts(self):
        """Parts as the show plays them: teacher parts, with verse beats as an extra code (index of "verse")."""
        if self.verse is None or not len(self.parts):
            return self.parts
        p = self.parts.copy()
        p[(p == 3) & (self.verse > 0)] = SHOW_PARTS.index("verse")
        return p

    def layers_at(self, t_engine):
        """Layers of the beat playing now ({name: 0..1}) or None (no layers yet / not synced)."""
        L = self.d.get("layers") if self.d else None
        tu = self.song_time(t_engine)
        if not L or tu is None:
            return None
        i = int(np.searchsorted(self.beats, tu, side="right")) - 1
        if i < 0:
            return None
        out = {k: v[i] for k, v in L.items() if i < len(v) and v[i] is not None}
        return out or None

    def position(self, pos, pos_unix, playing):
        self.pos = (float(pos), float(pos_unix), bool(playing))

    def clear(self):
        self.d, self.delta, self.pos, self.confidence = None, None, None, 0.0
        self._hyp = []

    @property
    def name(self):
        return self.d.get("name") if self.d else None

    def frame(self, t, k, e):
        """Every analyser frame (11.6 ms): log energy of bass and everything."""
        self._acc.append((t, k, e))
        if len(self._acc) == 2:
            self.live.append((self._acc[1][0], (self._acc[0][1] + self._acc[1][1]) / 2,
                              (self._acc[0][2] + self._acc[1][2]) / 2))
            self._acc = []

    def player_position(self, t_unix):
        if not self.pos:
            return None
        p, pu, playing = self.pos
        return p + (t_unix - pu if playing else 0.0)

    def match(self, t_engine, t_unix, live=None):
        """Every ~2 s: search the offset. Returns True when the scenario is locked.
        live: copy of self.live taken under the engine lock (matching runs outside the audio thread).
        Without any position from a player (song recognised by sound, or no position yet) the whole song is
        searched; ambiguous places (repeated choruses) are resolved over several rounds."""
        with self.lock:
            live = list(self.live) if live is None else live
            d, delta, features = self.d, self.delta, getattr(self, "features", None)
            if d is None or len(live) < self.WINDOW_S / PERIOD:
                return self.active(t_unix)
            self.last_match = t_unix
            player_pos = self.player_position(t_unix)
        # the correlation runs without the lock; the song may change or be seeked meanwhile, so its result is only
        # used when the song and the offset are still the ones it was computed for
        L = live[-int(self.WINDOW_S / PERIOD):]
        lt = np.array([x[0] for x in L])
        lk = np.array([x[1] for x in L], np.float32)
        le = np.array([x[2] for x in L], np.float32)
        f_live = _envelope(lk, le)
        n = f_live.shape[1]
        glob = False
        if delta is not None:
            center, span = lt[0] + delta, 1.5
        else:
            p = player_pos
            if p is None:
                glob = True
                center, span = 0.0, 1e9
            else:
                center, span = p - (t_engine - lt[0]), self.SEARCH_S
        i0 = max(0, int((center - span) / PERIOD))
        i1 = min(features.shape[1] - n, int((center + span) / PERIOD))
        if i1 <= i0:
            with self.lock:
                return self.active(t_unix)
        fl = (f_live - f_live.mean(1, keepdims=True)) / (f_live.std(1, keepdims=True) + 1e-6)
        res = _ncc_scan(features, fl, i0, i1)
        with self.lock:
            if self.d is not d or self.delta != delta:
                return self.active(t_unix)
            return self._use_match(res, i0, lt, glob, t_unix)

    def _use_match(self, res, i0, lt, glob, t_unix):
        """Second half of :meth:`match` (under the lock): pick the peak and update the offset."""
        if glob:
            self._match_global(res, i0, float(lt[0]), t_unix)
            return self.active(t_unix)
        j = int(res.argmax())
        best = float(res[j])
        # unambiguous: the second peak must be farther than 0.3 s
        mask = np.abs(np.arange(len(res)) - j) > int(0.3 / PERIOD)
        second = float(res[mask].max()) if mask.any() else 0.0
        if self.delta is not None:
            # locked: a beat-periodic alias inside the +-1.5 s window must clearly win before we jump
            j_cur = int(round((lt[0] + self.delta) / PERIOD)) - i0
            if 0 <= j_cur < len(res) and abs(j - j_cur) * PERIOD > 0.5 and best - float(res[j_cur]) < self.JUMP_MARGIN:
                j, best = j_cur, float(res[j_cur])
        if best >= self.THRESHOLD and (best - second >= 0.05 or self.delta is not None):
            new = (i0 + j) * PERIOD - lt[0]
            if self.delta is None or abs(new - self.delta) > 0.5:
                self.delta = new
            else:
                self.delta = 0.7 * self.delta + 0.3 * new
            self.confidence, self.last_ok = best, t_unix
        return self.active(t_unix)

    def _match_global(self, res, i0, lt0, t_unix):
        """Whole-song search without a prior. A clear single peak locks at once; otherwise the candidate offsets
        (song time - engine time, constant while the song plays) are tracked and the one that keeps matching
        wins after a few rounds."""
        sep = int(0.3 / PERIOD)
        order = np.argsort(-res)
        peaks = []
        for j in order[:400]:
            if res[j] < self.THRESHOLD * 0.75 or len(peaks) >= 6:
                break
            if all(abs(int(j) - q) > sep for q, _ in peaks):
                peaks.append((int(j), float(res[j])))
        if not peaks:
            return
        if peaks[0][1] >= self.THRESHOLD + 0.05 and peaks[0][1] - (peaks[1][1] if len(peaks) > 1 else 0) >= 0.08:
            self._lock((i0 + peaks[0][0]) * PERIOD - lt0, peaks[0][1], t_unix)
            return

        def score_at(delta):
            j = int(round((delta + lt0) / PERIOD)) - i0
            lo, hi = max(0, j - 3), min(len(res), j + 4)
            return float(res[lo:hi].max()) if hi > lo else 0.0

        for h in self._hyp:
            h["scores"].append(score_at(h["delta"]))
        for j, s in peaks:
            d = (i0 + j) * PERIOD - lt0
            if not any(abs(h["delta"] - d) < 0.35 for h in self._hyp):
                self._hyp.append({"delta": d, "scores": [s]})
        for h in self._hyp:
            h["scores"] = h["scores"][-4:]
        self._hyp = sorted(self._hyp, key=lambda h: -np.mean(h["scores"][-3:]))[:12]
        top = self._hyp[0]
        m1 = float(np.mean(top["scores"][-3:]))
        m2 = float(np.mean(self._hyp[1]["scores"][-3:])) if len(self._hyp) > 1 else 0.0
        if len(top["scores"]) >= 3 and m1 >= self.THRESHOLD and m1 - m2 >= 0.04:
            self._lock(top["delta"], top["scores"][-1], t_unix)

    def _lock(self, delta, conf, t_unix):
        self.delta, self.confidence, self.last_ok = float(delta), float(conf), t_unix
        self._hyp = []

    def active(self, t_unix):
        if self.delta is not None and t_unix - self.last_ok > self.TIMEOUT_S:
            self.delta = None
            self.confidence = 0.0
        return self.d is not None and self.delta is not None

    def song_time(self, t_engine):
        return None if self.delta is None else t_engine + self.delta

    def part(self, t_engine):
        tu = self.song_time(t_engine)
        if tu is None or self.d is None or not len(self.parts):
            return None
        i = int(np.searchsorted(self.beats, tu, side="right")) - 1
        i = max(0, min(i, len(self.parts) - 1))
        if self.verse is not None and self.parts[i] == 3 and self.verse[i]:
            return "verse"
        return PARTS[int(self.parts[i])]

    def next_drop(self, t_engine):
        """Engine time at which the next drop starts (or None)."""
        tu = self.song_time(t_engine)
        if tu is None or self.d is None:
            return None
        for tz, c in self.changes:
            if tz > tu and PARTS[c] == "drop":
                return tz - self.delta
        return None

