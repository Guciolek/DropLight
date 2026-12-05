"""Recognition by sound (fake recognizer) and whole-song alignment without a position prior."""
import glob
import json
import os
import threading
import time

import numpy as np
import pytest

from conftest import SR, base_config, synthetic_track
from droplight.analysis import HOP
from droplight.engine import Engine
from droplight.sources.recognition import RecognitionManager, Recognizer, to_wav_bytes


class FakeRecognizer(Recognizer):
    name = "fake"

    def __init__(self, result):
        self.result = result
        self.clips = []

    def recognize(self, y, sr):
        self.clips.append((len(y), sr))
        return self.result


def _cfg(**rec):
    cfg = base_config(30)
    cfg["recognition"].update({"enabled": True, **rec})
    return cfg


def _feed(eng, seconds, seed=0):
    y = synthetic_track(seconds, seed=seed)
    for i in range(0, len(y) - HOP, HOP):
        eng.feed(y[i:i + HOP])


def test_wav_bytes():
    b = to_wav_bytes(np.zeros(4410, np.float32), 44100)
    assert b[:4] == b"RIFF" and len(b) == 44 + 2 * 4410


def test_recognition_feeds_media_pipeline():
    fetched = []
    done = threading.Event()

    def fetch(title, artist, duration, content_id, cache_dir, max_len, status, **kw):
        fetched.append((title, artist, kw.get("isrc")))
        status("not_found")
        done.set()
        return None

    fake = FakeRecognizer({"title": "Tune", "artist": "Artist", "isrc": "XX1", "offset": 42.0, "score": 0.9})
    eng = Engine(_cfg(), fetcher=fetch, use_model=False, recognizers=[fake])
    clock = {"t": 10_000.0}
    eng.wall_clock = lambda: clock["t"]
    _feed(eng, 12)
    assert eng.recognition.enabled
    assert eng.check_recognition()
    assert done.wait(5)
    for _ in range(100):
        if not eng.recognition.busy:
            break
        time.sleep(0.01)
    assert fake.clips == [(10 * SR, SR)]
    s = eng.state()["song"]
    assert s["title"] == "Tune" and s["identified_by"] == "recognition" and fetched == [("Tune", "Artist", "XX1")]
    # the recogniser's offset becomes the position prior (song time at the start of the clip)
    assert eng.media_pos[0] == 42.0 and eng.media_pos[1] < clock["t"]
    # rate limit: not again right away; again after the re-check interval
    assert not eng.check_recognition()
    clock["t"] += 61
    _feed(eng, 1)
    assert eng.check_recognition()
    for _ in range(100):
        if not eng.recognition.busy:
            break
        time.sleep(0.01)
    assert len(fetched) == 1, "the same song recognised again must not restart the fetch"
    # a player reports something: recognition stops and its song is replaced
    eng.media({"title": "HA song", "state": "playing", "entity_id": "media_player.tv"})
    _feed(eng, 1)
    clock["t"] += 5
    assert not eng.check_recognition(), "player info is fresh"
    assert eng.state()["song"]["identified_by"] == "home_assistant"
    # a "stopped" message from recognition does not clear the HA song
    eng.media({"state": "idle", "source": "recognition"})
    assert eng.state()["song"]["title"] == "HA song"


def test_recognition_disabled_and_backoff():
    eng = Engine(base_config(30), fetcher=None, use_model=False, recognizers=[FakeRecognizer(None)])
    _feed(eng, 11)
    assert not eng.recognition.enabled and not eng.check_recognition()          # disabled by default
    rm = RecognitionManager(SR, clock=lambda: 0.0, recognizers=[FakeRecognizer(None)])
    rm.configure({"enabled": True, "clip_s": 10, "interval_s": 60, "idle_s": 15})
    kw = dict(last_player_info=None, song_by_recognition=False, has_song=False, synced=False, ready_since=None,
              sound_recent=True)
    assert rm.due(1000.0, **kw)
    rm.last_attempt, rm.misses = 1000.0, 3
    assert not rm.due(1100.0, **kw)            # 3 misses -> 160 s between attempts
    assert rm.due(1161.0, **kw)
    assert not rm.due(2000.0, **{**kw, "sound_recent": False})
    assert not rm.due(2000.0, **{**kw, "last_player_info": 1990.0})
    assert rm.due(2000.0, **{**kw, "song_by_recognition": True, "has_song": True, "ready_since": 1900.0})


def test_real_recognizers_are_opt_in():
    from droplight.sources.recognition import build_recognizers
    assert build_recognizers({"enabled": True}) == []
    names = [r.name for r in build_recognizers({"acoustid_key": "k", "shazam": True})]
    assert names == ["acoustid", "shazam"]
    assert not [r for r in build_recognizers({"acoustid_key": "k", "shazam": True}) if r.name == "shazam"][0].official


# ---------------------------------------------------------------- alignment without a prior
def _run_alignment(y, d, position=None, seconds_limit=None):
    """Feed audio y (live) into an engine whose song scenario is d; returns (engine, delta history)."""
    eng = Engine(base_config(30), fetcher=lambda *a: d, use_model=False)
    sim = {"t": 5000.0}
    eng.wall_clock = lambda: sim["t"]
    m = {"title": "Song", "state": "playing", "source": "recognition"}
    if position is not None:
        m.update(position=position, position_updated_at=5000.0)
    eng.media(m)
    for _ in range(200):
        if eng.tracker.d is not None:
            break
        time.sleep(0.01)
    assert eng.tracker.d is not None
    hist, last = [], 0.0
    n = len(y) if seconds_limit is None else int(seconds_limit * SR)
    for i in range(0, n - HOP, HOP):
        eng.feed(y[i:i + HOP])
        t = eng.analyzer.t
        sim["t"] = 5000.0 + t
        if t - last >= 2.0:
            last = t
            eng.match_scenario()
            hist.append((t, eng.tracker.delta))
    return eng, hist


@pytest.mark.parametrize("start", [12.0, 92.0])
def test_whole_song_alignment_without_prior(start):
    """The song was recognised by sound without an offset: the whole song is searched.
    (The synthetic drop section is a strictly periodic loop, which no envelope matcher can place; the intro and
    outro have random percussion, like real songs have fills and vocals.)"""
    pytest.importorskip("librosa")
    import librosa
    from droplight import scenario
    song = synthetic_track(120, seed=3)
    d = scenario.analyze_samples(librosa.resample(song, orig_sr=SR, target_sr=22050), "Song")
    live = song[int(start * SR): int((start + 26) * SR)]
    eng, hist = _run_alignment(live, d)
    st = eng.state()["song"]
    assert st["synced"], f"no lock without a prior: {hist}"
    assert abs(eng.tracker.delta - start) < 0.3, hist
    lock_t = next(t for t, dl in hist if dl is not None)
    assert lock_t <= 24, f"locked too late ({lock_t:.0f} s)"


def test_ambiguous_offsets_resolved_over_time():
    """Two equally good places (a repeated chorus): no lock until one of them keeps matching."""
    from droplight.scenario import PERIOD, ScenarioTracker
    tr = ScenarioTracker()
    tr.features = np.zeros((3, 10))
    res = np.full(4000, 0.1, np.float32)
    a, b = 1000, 3000                     # candidate offsets (frames)
    res[a], res[b] = 0.7, 0.7
    tr._match_global(res, 0, 0.0, 1.0)
    assert tr.delta is None and len(tr._hyp) == 2
    # the live window moves on; only offset a stays good (the chorus at b turns into something else)
    for k, t in enumerate((3.0, 5.0)):
        shift = int(round(2.0 * (k + 1) / PERIOD))
        r = np.full(4000, 0.1, np.float32)
        r[a + shift] = 0.72
        r[b + shift] = 0.3
        tr._match_global(r, 0, 2.0 * (k + 1), t)
    assert tr.delta is not None and abs(tr.delta - a * PERIOD) < 0.1


# A real recording of a playlist + scenarios of its songs (built from the original tracks):
#   DROPLIGHT_TEST_AUDIO=rec.flac (44.1 kHz)  DROPLIGHT_TEST_SCENARIOS=<dir with scenario JSONs>
#   DROPLIGHT_TEST_TITLES=<JSON [[iso time, scenario name], ...]>  DROPLIGHT_TEST_AUDIO_START=<iso time of sample 0>
REAL_AUDIO = os.environ.get("DROPLIGHT_TEST_AUDIO", "")
REAL_SCEN_DIR = os.environ.get("DROPLIGHT_TEST_SCENARIOS", "")
REAL_TITLES = os.environ.get("DROPLIGHT_TEST_TITLES", "")
REAL_START = os.environ.get("DROPLIGHT_TEST_AUDIO_START", "")


@pytest.mark.skipif(not (REAL_AUDIO and os.path.exists(REAL_AUDIO) and os.path.isdir(REAL_SCEN_DIR)
                         and os.path.exists(REAL_TITLES) and REAL_START),
                    reason="real recording / scenarios / titles not configured")
def test_whole_song_alignment_real_recording():
    """The offset found without any position must equal the one found with the player's position."""
    import datetime as dt
    import soundfile as sf
    from droplight.scenario import normalize
    titles = json.load(open(REAL_TITLES))
    rec_start = dt.datetime.fromisoformat(REAL_START)
    scen = {}
    for f in glob.glob(os.path.join(REAL_SCEN_DIR, "*.json")):
        d = normalize(json.load(open(f)))
        scen.setdefault(d.get("name"), d)
    checked = 0
    for ts, name in titles[1:]:
        if name not in scen:
            continue
        song_start = (dt.datetime.fromisoformat(ts) - rec_start).total_seconds()
        clip_at = song_start + 40.0
        y, sr = sf.read(REAL_AUDIO, dtype="float32", start=int(clip_at * SR), frames=int(50 * SR))
        y = y.mean(axis=1) if y.ndim > 1 else y
        if len(y) < 30 * SR:
            continue                     # past the end of the recording
        _, h_prior = _run_alignment(y, scen[name], position=40.0)
        _, h_glob = _run_alignment(y, scen[name])
        d_prior = h_prior[-1][1]
        d_glob = h_glob[-1][1]
        lock_prior = next((t for t, dl in h_prior if dl is not None), None)
        if d_prior is None or lock_prior > 20:
            # weak match even with the player position (live mix differs from the original): nothing to compare
            print(f"{name}: no clear lock even with the player position")
            continue
        assert d_glob is not None, f"{name}: no lock without a prior"
        assert abs(d_glob - d_prior) < 0.5, f"{name}: {d_glob:.2f} vs {d_prior:.2f}"
        checked += 1
        print(f"{name}: offset {d_glob:.2f} s without a prior, {d_prior:.2f} s with the player position")
        if checked >= 12:
            break
    assert checked >= 1
