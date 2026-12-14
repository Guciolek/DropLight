"""Music sources: candidate scoring, local library, provider order / fallback, explicit references (no network)."""
import os

import numpy as np
import pytest

from droplight.sources import matching, providers, resolver
from droplight.sources.matching import Candidate


# ---------------------------------------------------------------- scoring
def C(title, artist="", duration=None, isrc="", provider="youtube", id_="x"):
    return Candidate(provider, id_, title=title, artist=artist, duration=duration, isrc=isrc)


def test_duration_score():
    assert matching.duration_score(200, 200) == 1.0
    assert matching.duration_score(200, 203) == pytest.approx(0.85)
    assert 0.2 <= matching.duration_score(200, 205.9) < 0.3
    assert matching.duration_score(200, 207) is None
    assert matching.duration_score(None, 100) == 0.5


def test_scoring_prefers_right_song_and_version():
    q = dict(title="One More Time", artist="Mike Candys", duration=130)
    good = C("Mike Candys - One More Time (Official Video)", "Sirup Music", 131)
    other_song = C("Fantasy Project - One more time", "Fantasy Project", 130)
    extended = C("Mike Candys - One More Time (Extended Mix)", "", 131)
    wrong_len = C("Mike Candys - One More Time", "Sirup Music", 300)
    s = {k: matching.score(c, **q) for k, c in
         dict(good=good, other=other_song, ext=extended, len=wrong_len).items()}
    assert s["good"] > 0.8
    assert s["len"] == 0.0                              # +-6 s is the hard limit
    assert s["good"] > s["other"] and s["good"] > s["ext"] + 0.2
    ranked = matching.rank([other_song, wrong_len, extended, good], **q)
    assert ranked[0] is good and wrong_len not in ranked


def test_version_words_must_agree():
    q = dict(title="Song (Extended Mix)", artist="DJ X", duration=360)
    ext = C("DJ X - Song (Extended Mix)", duration=361)
    radio = C("DJ X - Song (Radio Edit)", duration=361)
    remix = C("DJ X - Song (Someone Remix)", duration=361)
    assert matching.score(ext, **q) > matching.score(radio, **q) + 0.3
    assert matching.score(ext, **q) > matching.score(remix, **q) + 0.3
    # a plain query accepts an "original mix" and a soft "radio edit", but not a remix
    q2 = dict(title="Song", artist="DJ X", duration=200)
    assert matching.score(C("DJ X - Song (Original Mix)", duration=200), **q2) >= matching.MIN_SCORE
    assert matching.score(C("DJ X - Song (Radio Edit)", duration=200), **q2) >= matching.MIN_SCORE
    assert matching.score(C("DJ X - Song (Y Remix)", duration=200), **q2) < matching.MIN_SCORE


def test_isrc_and_text_normalisation():
    q = dict(title="Zażółć Gęślą", artist="Łukasz", duration=180, isrc="PLA011900001")
    c = C("Zazolc gesla", "Lukasz", 181, isrc="pla011900001")
    assert matching.score(c, **q) >= 0.95
    assert matching.score(C("Something else entirely", "Nobody", 180), **q) <= 0.4
    assert matching.version_tags('Track (12" Version)') == {"extended"}


# ---------------------------------------------------------------- local library
def _tone(path, seconds, freq=440.0, sr=22050):
    import soundfile as sf
    t = np.arange(int(seconds * sr)) / sr
    sf.write(path, (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32), sr)


@pytest.fixture
def library_dir(tmp_path):
    pytest.importorskip("mutagen")
    pytest.importorskip("soundfile")
    from mutagen.flac import FLAC
    from mutagen.oggvorbis import OggVorbis
    d = tmp_path / "music"
    (d / "sub").mkdir(parents=True)
    _tone(str(d / "a.flac"), 12.0)
    f = FLAC(str(d / "a.flac"))
    f["title"], f["artist"], f["isrc"] = "Night Drive", "Test Artist", "XX0000000001"
    f.save()
    _tone(str(d / "sub" / "b.ogg"), 8.0, 330)
    o = OggVorbis(str(d / "sub" / "b.ogg"))
    o["title"], o["artist"] = "Night Drive (Extended Mix)", "Test Artist"
    o.save()
    _tone(str(d / "Other Band - Morning Song.wav"), 10.0, 550)
    (d / "notes.txt").write_text("not audio")
    return d


def test_library_scan_and_match(library_dir, tmp_path):
    from droplight.sources.library import Library
    idx = str(tmp_path / "cache" / "library_index.json")
    lib = Library([str(library_dir)], idx)
    files = lib.scan(force=True)
    assert len(files) == 3 and os.path.exists(idx)
    by_title = {e["title"]: e for e in files.values()}
    assert by_title["Night Drive"]["artist"] == "Test Artist"
    assert abs(by_title["Night Drive"]["duration"] - 12.0) < 0.1
    assert by_title["Morning Song"]["artist"] == "Other Band"          # from the file name
    r = lib.search("Night Drive", "Test Artist", 12.0)
    assert r and r[0].extra["path"].endswith("a.flac") and r[0].provider == "local"
    r = lib.search("Night Drive (Extended Mix)", "Test Artist", 8.0)
    assert r[0].extra["path"].endswith("b.ogg")
    assert lib.search("Night Drive", "Test Artist", 30.0) == []         # duration far off
    assert lib.search("Morning Song", "Other Band", None)[0].title == "Morning Song"
    # the cached index is reused (no tag reading for unchanged files)
    lib2 = Library([str(library_dir)], idx)
    import droplight.sources.library as libmod
    orig = libmod.read_tags
    libmod.read_tags = lambda p: pytest.fail("unchanged files must come from the index")
    try:
        assert len(lib2.scan(force=True)) == 3
    finally:
        libmod.read_tags = orig


def test_resolver_prefers_local_file(library_dir, tmp_path):
    analysed = []

    def analyze(path, name):
        analysed.append(path)
        return {"name": name, "period": 0.023, "k": [0.0], "e": [0.0], "beats": [0.0], "parts": [0], "length": 12.0}

    sc = {"library_dirs": [str(library_dir)], "providers": ["local", "youtube"], "prefer_local": True}
    provs = providers.build_providers(sc, str(tmp_path / "cache"))
    provs["youtube"] = _Boom()
    got = []
    d = resolver.fetch("Night Drive", "Test Artist", 12.0, "ytmusic://track/abcdefghijk", str(tmp_path / "cache"),
                       1200, got.append, sc_cfg=sc, providers=provs, analyze=analyze)
    assert d["match"]["provider"] == "local" and d["id"].startswith("local_") and d["match"]["score"] > 0.8
    assert analysed[0].endswith("a.flac")
    assert got == ["searching", "downloading", "analyzing", "ready"]
    # second time: straight from the cache
    got = []
    d2 = resolver.fetch("Night Drive", "Test Artist", 12.0, "", str(tmp_path / "cache"), 1200, got.append,
                        sc_cfg=sc, providers=provs, analyze=analyze)
    assert d2["id"] == d["id"] and len(analysed) == 1 and got[-1] == "ready"


class _Boom(providers.Provider):
    name = "boom"

    def search(self, *a, **k):
        pytest.fail("must not search")


# ---------------------------------------------------------------- explicit references
def test_parse_reference(tmp_path):
    f = tmp_path / "x y.flac"
    f.write_bytes(b"0")
    assert providers.parse_reference("ytmusic://track/abcdefghijk").provider == "ytmusic"
    assert providers.parse_reference("https://youtu.be/abcdefghijk").id == "abcdefghijk"
    sc = providers.parse_reference("https://soundcloud.com/some-dj/some-track?si=123")
    assert sc.provider == "soundcloud" and sc.url == "https://soundcloud.com/some-dj/some-track"
    loc = providers.parse_reference("file://" + str(f).replace(" ", "%20"))
    assert loc.provider == "local" and loc.extra["path"] == str(f)
    assert providers.parse_reference(str(f)).id == loc.id
    assert providers.parse_reference(str(tmp_path / "missing.mp3")) is None
    u1 = providers.parse_reference("http://media.local:8096/Audio/abc/stream?static=true&api_key=SECRET1")
    u2 = providers.parse_reference("http://media.local:8096/Audio/abc/stream?static=true&api_key=SECRET2")
    assert u1.provider == "url" and u1.id == u2.id and "SECRET" not in str(u1.match_info())
    assert providers.parse_reference("spotify:track:123") is None
    assert providers.parse_reference("") is None


def test_url_reference_is_downloaded_and_analysed(tmp_path, monkeypatch):
    calls = []

    def fake_http(url, out_dir, headers=None, timeout=60):
        calls.append(url)
        p = os.path.join(out_dir, "stream.bin")
        open(p, "wb").write(b"x")
        return p

    monkeypatch.setattr(providers, "http_download", fake_http)
    d = resolver.fetch("T", "A", 100, "", str(tmp_path), 1200, lambda s: None,
                       url="https://plex.example/library/parts/1/file.mp3?X-Plex-Token=t",
                       sc_cfg={"providers": [], "prefer_local": False}, providers={},
                       analyze=lambda f, name: {"name": name, "length": 100})
    assert calls and d["match"]["provider"] == "url" and d["match"]["title"] == "T"


# ---------------------------------------------------------------- provider order + fallback (mocked yt-dlp)
def _entries(query):
    if query.startswith("ytsearch"):
        return [{"id": "aaaaaaaaaaa", "title": "Artist - Tune (Official Video)", "duration": 300, "channel": "Artist"},
                {"id": "bbbbbbbbbbb", "title": "Artist - Tune (Live)", "duration": 201, "channel": "Fan"}]
    if query.startswith("scsearch"):
        return [{"id": 42, "title": "Artist - Tune", "duration": 200.4,
                 "webpage_url": "https://soundcloud.com/artist/tune", "uploader": "Artist"},
                {"id": 43, "title": "Artist - Tune", "duration": 299.5,
                 "webpage_url": "https://soundcloud.com/artist/tune-long", "uploader": "Artist"}]
    return []                                   # YouTube Music search via yt-dlp: nothing


@pytest.fixture
def fake_ytdlp(monkeypatch):
    downloads = []

    def dl(url, out_dir):
        downloads.append(url)
        p = os.path.join(out_dir, "a.webm")
        open(p, "wb").write(b"x")
        return p

    monkeypatch.setattr(providers, "ytdlp_search", _entries)
    monkeypatch.setattr(providers, "ytdlp_download", dl)

    def no_api(self):
        raise RuntimeError("offline")
    monkeypatch.setattr(providers.YTMusicProvider, "_ytmusicapi", no_api)
    return downloads


def _an(f, name):
    return {"name": name, "period": 0.023, "k": [0.0], "e": [0.0], "beats": [0.0], "parts": [0], "length": 200.0}


def test_provider_fallback_to_soundcloud(tmp_path, fake_ytdlp):
    sc = {"providers": ["local", "ytmusic", "youtube", "soundcloud"], "prefer_local": True, "library_dirs": []}
    provs = providers.build_providers(sc, str(tmp_path))
    d = resolver.fetch("Tune", "Artist", 200, "", str(tmp_path), 1200, lambda s: None, sc_cfg=sc,
                       providers=provs, analyze=_an)
    assert d["match"]["provider"] == "soundcloud" and d["id"] == "sc_42"
    assert fake_ytdlp == ["https://soundcloud.com/artist/tune"]


def test_provider_order_and_download_failure(tmp_path, fake_ytdlp, monkeypatch):
    sc = {"providers": ["youtube", "soundcloud"], "prefer_local": False, "library_dirs": []}
    provs = providers.build_providers(sc, str(tmp_path))
    # only soundcloud enabled: nothing fits 250 s -> not found (youtube is not asked)
    got = []
    d = resolver.fetch("Tune", "Artist", 250, "", str(tmp_path), 1200, got.append,
                       sc_cfg={**sc, "providers": ["soundcloud"]}, providers=provs, analyze=_an)
    assert d is None and got == ["searching", "not_found"]
    # youtube matches 300 s, but its download fails -> next provider is tried
    def broken(self, cand, out_dir):
        raise RuntimeError("Video unavailable")
    monkeypatch.setattr(providers.YouTubeProvider, "fetch", broken)
    got = []
    d = resolver.fetch("Tune", "Artist", 300, "", str(tmp_path / "c2"), 1200, got.append, sc_cfg=sc,
                       providers=provs, analyze=_an)
    assert d["match"]["provider"] == "soundcloud" and d["id"] == "sc_43"
    assert got.count("searching") == 2
    # no other provider left: the download error is reported (engine status "error")
    with pytest.raises(RuntimeError):
        resolver.fetch("Tune", "Artist", 300, "", str(tmp_path / "c4"), 1200, got.append,
                       sc_cfg={**sc, "providers": ["youtube"]}, providers=provs, analyze=_an)


def test_ytmusicapi_candidates(tmp_path, monkeypatch):
    class FakeAPI:
        def search(self, q, filter=None, limit=5):
            return [{"videoId": "ccccccccccc", "title": "Tune", "artists": [{"name": "Artist"}],
                     "duration_seconds": 201},
                    {"videoId": "ddddddddddd", "title": "Tune (Extended Mix)", "artists": [{"name": "Artist"}],
                     "duration_seconds": 330}]
    p = providers.YTMusicProvider()
    p._api = FakeAPI()
    best, tried = resolver.find("Tune", "Artist", 200, order=["ytmusic"], providers={"ytmusic": p})
    assert best.id == "ccccccccccc" and best.provider == "ytmusic" and tried == ["ytmusic"]
    best, _ = resolver.find("Tune (Extended Mix)", "Artist", 331, order=["ytmusic"], providers={"ytmusic": p})
    assert best.id == "ddddddddddd"


def test_jellyfin_search(monkeypatch):
    seen = []

    def http(url, headers=None):
        seen.append((url, headers))
        return {"Items": [{"Id": "it1", "Name": "Tune", "Artists": ["Artist"], "RunTimeTicks": 2_000_000_000},
                          {"Id": "it2", "Name": "Tune (Live)", "Artists": ["Artist"], "RunTimeTicks": 2_000_000_000}]}

    jf = providers.JellyfinClient("http://jf.example:8096/", "KEY", http=http)
    lp = providers.LocalProvider(None, jf)
    assert lp.available()
    best, _ = resolver.find("Tune", "Artist", 200, order=["local"], providers={"local": lp})
    assert best.id == "jf_it1" and best.provider == "jellyfin" and best.duration == 200
    assert seen[0][1] == {"X-Emby-Token": "KEY"} and "KEY" not in seen[0][0]
    assert jf.stream_url("it1") == "http://jf.example:8096/Audio/it1/stream?static=true"


def test_engine_reports_match(tmp_path):
    import time as _t

    from conftest import base_config
    from droplight.engine import Engine

    def fetch(title, artist, duration, content_id, cache_dir, max_len, status, *, url="", isrc="", sc_cfg=None):
        assert sc_cfg["providers"] == ["local", "ytmusic", "youtube", "soundcloud"]
        assert url == "file:///music/x.flac" and isrc == "ISRC1"
        return {"name": "x", "period": 0.023, "k": [0.0] * 100, "e": [0.0] * 100, "beats": [0.0], "parts": [0],
                "length": 1.0, "match": {"provider": "local", "id": "local_1", "title": "x", "score": 0.97}}

    eng = Engine(base_config(30), fetcher=fetch, use_model=False)
    eng.media({"title": "x", "artist": "y", "duration": 100, "state": "playing", "url": "file:///music/x.flac",
               "isrc": "ISRC1"})
    for _ in range(100):
        if eng.state()["song"]["status"] == "ready":
            break
        _t.sleep(0.02)
    st = eng.state()["song"]
    assert st["match"]["provider"] == "local" and st["match"]["score"] == 0.97
    assert st["identified_by"] == "api"


def test_audio_for_soundcloud_uses_stored_or_rebuilt_url(tmp_path):
    seen = []

    class FakeSC:
        def fetch(self, cand, out_dir):
            seen.append(cand.url)
            return "x.wav"

    c = Candidate("soundcloud", "sc_123", title="T", url="https://soundcloud.com/a/t")
    assert c.match_info()["url"] == "https://soundcloud.com/a/t"
    assert "url" not in Candidate("url", "u1", url="https://h/x?token=SECRET").match_info()
    provs = {"soundcloud": FakeSC()}
    resolver.audio_for({"match": c.match_info()}, {}, str(tmp_path), providers=provs)
    # scenario cached before the URL was stored in the match
    resolver.audio_for({"match": {"provider": "soundcloud", "id": "sc_2311672253"}}, {}, str(tmp_path),
                       providers=provs)
    assert seen == ["https://soundcloud.com/a/t", "https://api.soundcloud.com/tracks/2311672253"]
    with pytest.raises(RuntimeError):
        resolver.audio_for({"match": {"provider": "soundcloud", "id": "sc_abc"}}, {}, str(tmp_path),
                           providers=provs)


def test_ytdlp_403_gets_update_hint(monkeypatch, tmp_path):
    from droplight import scenario

    def boom(*a, **k):
        raise RuntimeError("ERROR: unable to download video data: HTTP Error 403: Forbidden")

    monkeypatch.setattr(scenario, "YTDLP_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(scenario, "_download_audio", boom)
    with pytest.raises(RuntimeError) as ei:
        scenario.download_audio("abcdefghijk", str(tmp_path))
    assert "403" in str(ei.value) and scenario.YTDLP_HINT in str(ei.value)

    def other(*a, **k):
        raise ValueError("no space left")

    monkeypatch.setattr(scenario, "_download_audio", other)
    with pytest.raises(ValueError):
        scenario.download_audio("abcdefghijk", str(tmp_path))


def test_provider_download_403_gets_update_hint(monkeypatch, tmp_path):
    from droplight import scenario

    def boom(*a, **k):
        raise RuntimeError("ERROR: unable to download video data: HTTP Error 403: Forbidden")

    monkeypatch.setattr(scenario, "YTDLP_RETRY_DELAYS", (0,))
    monkeypatch.setattr(providers, "_ytdlp_download", boom)
    with pytest.raises(RuntimeError) as ei:
        providers.ytdlp_download("https://www.youtube.com/watch?v=abcdefghijk", str(tmp_path))
    assert scenario.YTDLP_HINT in str(ei.value)


def test_ytdlp_403_is_retried(monkeypatch, tmp_path):
    from droplight import scenario
    calls = []

    def flaky(url, out_dir):
        calls.append(url)
        if len(calls) < 3:
            raise RuntimeError("ERROR: unable to download video data: HTTP Error 403: Forbidden")
        return "ok"

    monkeypatch.setattr(scenario, "YTDLP_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(providers, "_ytdlp_download", flaky)
    assert providers.ytdlp_download("u", str(tmp_path)) == "ok"
    assert len(calls) == 3
