"""Find the audio of the playing song in the configured sources, analyse it and cache the scenario.

:func:`fetch` is the engine's default ``fetcher``. Order of attempts:

1. ``prefer_local``: your own library / Jellyfin first (even when the player reported a YouTube id),
2. an explicit reference from the media player (``url`` or ``content_id``: local path, ``file://``,
   http(s) stream, YouTube / YouTube Music id or URL, SoundCloud URL),
3. the title index of earlier matches (cache),
4. a search in ``scenario.providers`` order; candidates are scored by :mod:`.matching` and the first provider
   with an accepted candidate wins (a failing provider - not installed, network, ToS blocks - is skipped).

The scenario JSON stores ``match`` = ``{provider, id, title, artist, duration, score}`` (shown in ``/api/state``).
"""
from __future__ import annotations

import numpy as np

import json
import logging
import os
import re
import tempfile
from pathlib import Path
import threading

from .. import scenario as scen
from .matching import Candidate, rank
from .providers import DEFAULT_ORDER, build_providers, fetch_reference, parse_reference

log = logging.getLogger("droplight.sources")

_providers_cache: dict = {}
_providers_lock = threading.Lock()


def providers_for(sc_cfg: dict) -> dict:
    key = json.dumps({k: sc_cfg.get(k) for k in ("library_dirs", "jellyfin", "cache_dir")}, sort_keys=True)
    with _providers_lock:
        p = _providers_cache.get(key)
        if p is None:
            _providers_cache.clear()
            p = _providers_cache[key] = build_providers(sc_cfg)
        return p


def find(title, artist="", duration=None, isrc="", order=None, providers=None, status=lambda s: None):
    """Search the providers in order; returns (best accepted candidate or None, tried provider names)."""
    tried = []
    for name in (DEFAULT_ORDER if order is None else order):
        prov = (providers or {}).get(name)
        if prov is None or not prov.available():
            continue
        tried.append(name)
        try:
            cands = prov.search(title, artist, duration, isrc)
        except Exception as e:
            log.info("%s search failed: %s", name, e)
            continue
        ranked = rank(list(cands), title, artist, duration, isrc)
        if ranked:
            best = ranked[0]
            best.extra.setdefault("provider_obj", name)
            log.info("match %s:%s %r score %.2f", best.provider, best.id, best.title, best.score)
            return best, tried
        log.info("%s: no accepted candidate for %r (%s)", name, title,
                 [(c.title, c.duration, round(c.score, 2)) for c in cands][:5])
    return None, tried


def keep_audio_file(path, cache_dir, sid):
    """Copy a downloaded track next to the cache (``audio/<id>.<ext>``) for the layer split; returns the path."""
    import shutil
    d = Path(os.path.expanduser(str(cache_dir))) / "audio"
    d.mkdir(parents=True, exist_ok=True)
    dst = d / (re.sub(r"[^\w.-]", "_", str(sid)) + (Path(path).suffix or ".audio"))
    shutil.copyfile(path, dst)
    return str(dst)


def audio_for(d, sc_cfg, out_dir, providers=None):
    """Download the audio of an already analysed (cached) scenario again, from the provider it matched."""
    m = d.get("match") or {}
    prov, sid = m.get("provider"), m.get("id") or d.get("id")
    if not prov or not sid:
        raise RuntimeError("scenario has no source to download from")
    providers = providers if providers is not None else providers_for(sc_cfg or {})
    cand = Candidate(provider=prov, id=str(sid), title=m.get("title") or "", artist=m.get("artist") or "",
                     duration=m.get("duration"))
    if prov == "local":
        cand.extra["path"] = str(sid)
    if prov == "soundcloud":
        cand.url = m.get("url") or ""
        num = str(sid)[3:] if str(sid).startswith("sc_") else ""
        if not cand.url and num.isdigit():              # scenarios cached before the URL was stored
            cand.url = f"https://api.soundcloud.com/tracks/{num}"
        if not cand.url:
            raise RuntimeError("scenario has no SoundCloud URL to download from")
    p = providers.get(prov)
    if p is None:
        raise RuntimeError(f"provider {prov} unavailable")
    return p.fetch(cand, out_dir)


def fetch(title, artist="", duration=None, content_id="", cache_dir="~/.cache/droplight/scenarios",
          max_length_s=1200, status=lambda s: None, *, url="", isrc="", sc_cfg=None, providers=None,
          analyze=None):
    """Blocking (run in a thread). Returns the scenario dict (with ``match``) or None; status(str) reports progress."""
    sc_cfg = dict(sc_cfg or {})
    sc_cfg.setdefault("cache_dir", cache_dir)
    if duration and duration > max_length_s:
        status("too_long")
        return None
    providers = providers if providers is not None else providers_for(sc_cfg)
    order = [p for p in (DEFAULT_ORDER if sc_cfg.get("providers") is None else sc_cfg["providers"]) if p in providers]
    cache = scen.Cache(cache_dir)
    key = scen.Cache.key(title, artist, duration)
    status("searching")

    cand: Candidate | None = None
    if sc_cfg.get("prefer_local", True) and "local" in order and title:
        cand, _ = find(title, artist, duration, isrc, ["local"], providers)
    ref = None
    if cand is None:
        ref = parse_reference(url) or parse_reference(content_id)
        cand = ref
    if cand is None:
        sid = cache.lookup_key(key)
        d = cache.load(sid) if sid else None
        if d is not None:
            cache.remember_key(key, sid)
            status("ready")
            return d
    if cand is None and title:
        cand, _ = find(title, artist, duration, isrc, order, providers)
    if cand is None:
        status("not_found")
        return None

    if ref is not None and title:
        cand.extra["name"] = cand.title          # file name of a path / URL reference
        cand.title, cand.artist, cand.duration = title, artist, duration
    sid = cand.id
    d = cache.load(sid)
    failed = set()
    audio = None
    while d is None:
        try:
            with tempfile.TemporaryDirectory() as td:
                status("downloading")
                if cand.extra.get("reference"):
                    f = fetch_reference(cand, td)
                else:
                    f = providers[cand.extra.get("provider_obj", cand.provider)].fetch(cand, td)
                status("analyzing")
                name = f"{title} ({artist})" if artist else (title or cand.title)
                keep = {} if sc_cfg.get("keep_features") else None
                if analyze is not None:
                    d = analyze(f, name)
                else:
                    d = scen.analyze_samples(scen.decode_audio(f, td), name, keep=keep)
                if sc_cfg.get("keep_audio"):           # for the layer split that follows (deleted after it)
                    audio = keep_audio_file(f, cache.dir, cand.id)
        except Exception as e:
            # e.g. a video blocked in this country, a stream that needs a login: try the next provider
            failed.add(cand.extra.get("provider_obj", cand.provider))
            log.warning("getting audio from %s:%s failed: %s", cand.provider, cand.id, e)
            nxt, _ = find(title, artist, duration, isrc, [p for p in order if p not in failed], providers) \
                if title else (None, [])
            if nxt is None:
                raise
            cand, sid = nxt, nxt.id
            status("searching")
            d = cache.load(sid)
            continue
        d["id"] = sid
        d["match"] = cand.match_info()
        if d.get("length") and duration and abs(float(d["length"]) - float(duration)) > 8:
            log.info("analysed length %.0f s differs from the player's %.0f s", d["length"], duration)
        cache.save(sid, d)
        if sc_cfg.get("keep_audio") and audio:
            d["_audio"] = audio
        if keep and "logmel" in keep:            # original-track features for the learning collector
            try:
                np.savez_compressed(cache.dir / f"{sid}.features.npz", logmel=keep["logmel"], beats=keep["beats"])
            except OSError as e:
                log.info("keeping features of %s failed: %s", sid, e)
        log.info("scenario %s ready (%.0f s of music, %s)", sid, d.get("length", 0), cand.provider)
    if "match" not in d:
        d["match"] = cand.match_info()
    if title:
        cache.remember_key(key, sid)
    status("ready")
    return d
