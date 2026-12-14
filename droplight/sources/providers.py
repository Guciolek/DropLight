"""Track providers: where the audio for a scenario comes from.

Each provider turns (title, artist, duration, isrc) into scored :class:`~droplight.sources.matching.Candidate`
objects (``search``) and a chosen candidate into a local audio file or URL (``fetch``):

- ``local``      - music files from ``scenario.library_dirs`` (tags read with mutagen) and an optional
                   Jellyfin server (search by title / artist, audio streamed from the server),
- ``ytmusic``    - YouTube Music song search (ytmusicapi, or yt-dlp's music search as a fallback),
- ``youtube``    - plain YouTube search (yt-dlp ``ytsearch5:``),
- ``soundcloud`` - SoundCloud search (yt-dlp ``scsearch5:``); many club remixes exist only there.

:func:`parse_reference` turns an explicit reference (``content_id`` / ``url`` from ``POST /api/media``) into a
candidate: a YouTube / YouTube Music id or URL, a SoundCloud URL, a local path or ``file://`` URL, or any
http(s) stream URL (Jellyfin, Plex, Music Assistant...).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.parse
import urllib.request

from .matching import Candidate, query_string

log = logging.getLogger("droplight.sources")

PROVIDERS = ("local", "ytmusic", "youtube", "soundcloud")
DEFAULT_ORDER = list(PROVIDERS)
MAX_DOWNLOAD_BYTES = 400 * 2 ** 20
USER_AGENT = "DropLight (+https://github.com/Guciolek/DropLight)"


def short_hash(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8", "surrogatepass")).hexdigest()[:16]


# ---------------------------------------------------------------- yt-dlp helpers (replaceable in tests)
def ytdlp_search(query: str) -> list[dict]:
    """Flat search through yt-dlp (``ytsearch5:..``, ``scsearch5:..``, a music.youtube.com search URL)."""
    try:
        import yt_dlp
    except ImportError:
        cli = shutil.which("yt-dlp")
        if not cli:
            raise RuntimeError("yt-dlp is not installed (pip install droplight[scenario])")
        r = subprocess.run([cli, "--no-warnings", "--flat-playlist", "--playlist-end", "8", "-J", query],
                           capture_output=True, text=True, timeout=90)
        if r.returncode != 0:
            return []
        info = json.loads(r.stdout or "{}")
        return [e for e in info.get("entries") or [] if e]
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True,
                           "playlistend": 8}) as ydl:
        info = ydl.extract_info(query, download=False)
    return [e for e in (info or {}).get("entries") or [] if e]


def ytdlp_download(url: str, out_dir: str) -> str:
    """Download the best audio stream of a YouTube / SoundCloud page into out_dir; returns the file path."""
    from ..scenario import ytdlp_with_retry
    return ytdlp_with_retry(_ytdlp_download, url, out_dir)


def _ytdlp_download(url: str, out_dir: str) -> str:
    from ..scenario import ffmpeg_location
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
        cli = shutil.which("yt-dlp")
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


def http_download(url: str, out_dir: str, headers: dict | None = None, timeout=60) -> str:
    """Download an http(s) audio stream (Jellyfin / Plex / Music Assistant) into out_dir."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    path = os.path.join(out_dir, "stream.bin")
    size = 0
    with urllib.request.urlopen(req, timeout=timeout) as r, open(path, "wb") as f:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_DOWNLOAD_BYTES:
                raise RuntimeError("stream too large")
            f.write(chunk)
    return path


def http_json(url: str, headers: dict | None = None, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                               **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------------------------------------------------------------- explicit references
YT_MUSIC_RX = (r"ytmusic[^/]*://track/([\w-]{11})", r"music\.youtube\.com/watch\?v=([\w-]{11})")
YT_RX = r"(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/shorts/)([\w-]{11})"
SC_RX = r"^https?://(?:www\.|m\.)?soundcloud\.com/[^\s]+"


def parse_reference(ref: str | None) -> Candidate | None:
    """content_id / url from the media player -> Candidate (or None when it is not playable by us)."""
    ref = (ref or "").strip()
    if not ref:
        return None
    for rx in YT_MUSIC_RX:
        m = re.search(rx, ref)
        if m:
            return Candidate("ytmusic", m.group(1), url=f"https://music.youtube.com/watch?v={m.group(1)}",
                             score=1.0, extra={"reference": True})
    m = re.search(YT_RX, ref)
    if m:
        return Candidate("youtube", m.group(1), url=f"https://www.youtube.com/watch?v={m.group(1)}",
                         score=1.0, extra={"reference": True})
    if re.match(SC_RX, ref):
        url = ref.split("?")[0].rstrip("/")
        return Candidate("soundcloud", "sc_" + short_hash(url), url=url, score=1.0, extra={"reference": True})
    path = None
    if ref.startswith("file://"):
        path = urllib.parse.unquote(urllib.parse.urlparse(ref).path)
    elif ref.startswith("/") or re.match(r"^[A-Za-z]:\\", ref) or ref.startswith("~"):
        path = os.path.expanduser(ref)
    if path is not None:
        if not os.path.isfile(path):
            log.info("local file from the media player does not exist: %s", path)
            return None
        st = os.stat(path)
        return Candidate("local", "local_" + short_hash(f"{path}|{st.st_size}|{int(st.st_mtime)}"), url=path,
                         title=os.path.basename(path), score=1.0, extra={"reference": True, "path": path})
    if re.match(r"^https?://", ref):
        # the id must not depend on tokens in the query (Plex X-Plex-Token, Jellyfin api_key)
        p = urllib.parse.urlparse(ref)
        return Candidate("url", "url_" + short_hash(f"{p.netloc}{p.path}"), url=ref, title=os.path.basename(p.path),
                         score=1.0, extra={"reference": True})
    return None


# ---------------------------------------------------------------- providers
class Provider:
    name = ""

    def available(self) -> bool:
        return True

    def search(self, title, artist="", duration=None, isrc="") -> list[Candidate]:
        return []

    def fetch(self, cand: Candidate, out_dir: str) -> str:
        raise NotImplementedError


class YouTubeProvider(Provider):
    name = "youtube"
    N = 5

    def search(self, title, artist="", duration=None, isrc=""):
        out = []
        for e in ytdlp_search(f"ytsearch{self.N}:{query_string(title, artist)}"):
            if not e.get("id"):
                continue
            ch = (e.get("channel") or e.get("uploader") or "").replace(" - Topic", "")
            out.append(Candidate("youtube", e["id"], title=e.get("title") or "", artist=ch,
                                 duration=e.get("duration"), url=f"https://www.youtube.com/watch?v={e['id']}",
                                 extra={"uploader": ch}))
        return out

    def fetch(self, cand, out_dir):
        return ytdlp_download(cand.url or f"https://www.youtube.com/watch?v={cand.id}", out_dir)


class YTMusicProvider(Provider):
    name = "ytmusic"
    N = 5

    def __init__(self):
        self._api = None

    def _ytmusicapi(self):
        if self._api is None:
            from ytmusicapi import YTMusic          # optional dependency
            self._api = YTMusic()
        return self._api

    def search(self, title, artist="", duration=None, isrc=""):
        q = query_string(title, artist)
        try:
            res = self._ytmusicapi().search(q, filter="songs", limit=self.N)
            out = []
            for x in res[: self.N * 2]:
                vid = x.get("videoId")
                if not vid:
                    continue
                arts = ", ".join(a.get("name", "") for a in x.get("artists") or [] if a)
                out.append(Candidate("ytmusic", vid, title=x.get("title") or "", artist=arts,
                                     duration=x.get("duration_seconds"),
                                     url=f"https://music.youtube.com/watch?v={vid}",
                                     extra={"album": (x.get("album") or {}).get("name", "")}))
            return out
        except ImportError:
            pass
        except Exception as e:                       # network / API changes: fall back to yt-dlp
            log.info("ytmusicapi search failed (%s), using yt-dlp", e)
        url = "https://music.youtube.com/search?q=" + urllib.parse.quote_plus(q) + "#songs"
        out = []
        for e in ytdlp_search(url)[: self.N]:
            if e.get("id"):
                out.append(Candidate("ytmusic", e["id"], title=e.get("title") or "",
                                     artist=", ".join(e.get("artists") or []) or (e.get("channel") or ""),
                                     duration=e.get("duration"),
                                     url=f"https://music.youtube.com/watch?v={e['id']}"))
        return out

    def fetch(self, cand, out_dir):
        return ytdlp_download(cand.url or f"https://music.youtube.com/watch?v={cand.id}", out_dir)


class SoundCloudProvider(Provider):
    name = "soundcloud"
    N = 5

    def search(self, title, artist="", duration=None, isrc=""):
        out = []
        for e in ytdlp_search(f"scsearch{self.N}:{query_string(title, artist)}"):
            url = e.get("webpage_url") or e.get("url") or ""
            if not url:
                continue
            arts = ", ".join(e.get("artists") or [])
            out.append(Candidate("soundcloud", "sc_" + str(e.get("id") or short_hash(url)), title=e.get("title") or "",
                                 artist=arts, duration=e.get("duration"), url=url,
                                 extra={"uploader": e.get("uploader") or ""}))
        return out

    def fetch(self, cand, out_dir):
        return ytdlp_download(cand.url, out_dir)


class JellyfinClient:
    """Minimal Jellyfin search: audio items by title, stream URL with the api key."""

    def __init__(self, url: str, api_key: str, http=http_json):
        self.url = (url or "").rstrip("/")
        self.key = api_key or ""
        self.http = http

    def configured(self):
        return bool(self.url and self.key)

    def search(self, title, artist="", duration=None, isrc=""):
        q = urllib.parse.urlencode({"searchTerm": title, "IncludeItemTypes": "Audio", "Recursive": "true",
                                    "Limit": "10", "Fields": "ProviderIds"})
        data = self.http(f"{self.url}/Items?{q}", {"X-Emby-Token": self.key})
        out = []
        for it in (data or {}).get("Items") or []:
            ticks = it.get("RunTimeTicks")
            arts = ", ".join(it.get("Artists") or []) or it.get("AlbumArtist") or ""
            pid = {k.lower(): v for k, v in (it.get("ProviderIds") or {}).items()}
            out.append(Candidate("jellyfin", "jf_" + str(it.get("Id")), title=it.get("Name") or "", artist=arts,
                                 duration=ticks / 1e7 if ticks else None, isrc=pid.get("isrc", ""),
                                 extra={"item": it.get("Id")}))
        return out

    def stream_url(self, item_id):
        return f"{self.url}/Audio/{item_id}/stream?static=true"


class LocalProvider(Provider):
    """Your own music: files in library folders + an optional Jellyfin server."""
    name = "local"

    def __init__(self, library=None, jellyfin: JellyfinClient | None = None):
        self.library = library
        self.jellyfin = jellyfin

    def available(self):
        return bool(self.library and self.library.dirs) or bool(self.jellyfin and self.jellyfin.configured())

    def search(self, title, artist="", duration=None, isrc=""):
        out = []
        if self.library is not None and self.library.dirs:
            out += self.library.search(title, artist, duration, isrc)
        if self.jellyfin is not None and self.jellyfin.configured():
            try:
                out += self.jellyfin.search(title, artist, duration, isrc)
            except Exception as e:
                log.warning("Jellyfin search failed: %s", e)
        return out

    def fetch(self, cand, out_dir):
        if cand.provider == "jellyfin":
            return http_download(self.jellyfin.stream_url(cand.extra["item"]), out_dir,
                                 {"X-Emby-Token": self.jellyfin.key})
        return cand.extra.get("path") or cand.url


def fetch_reference(cand: Candidate, out_dir: str) -> str:
    """Audio for a candidate that came from parse_reference()."""
    if cand.provider == "local":
        return cand.extra.get("path") or cand.url
    if cand.provider == "url":
        return http_download(cand.url, out_dir)
    return ytdlp_download(cand.url, out_dir)


def build_providers(sc_cfg: dict, cache_dir: str | None = None) -> dict:
    """Provider objects for the scenario config section (library index cached next to the scenarios)."""
    from .library import Library
    lib = Library(sc_cfg.get("library_dirs") or [], os.path.join(os.path.expanduser(cache_dir or sc_cfg.get(
        "cache_dir", "~/.cache/droplight/scenarios")), "library_index.json"))
    jf = sc_cfg.get("jellyfin") or {}
    return {"local": LocalProvider(lib, JellyfinClient(jf.get("url", ""), jf.get("api_key", ""))),
            "ytmusic": YTMusicProvider(), "youtube": YouTubeProvider(), "soundcloud": SoundCloudProvider()}
