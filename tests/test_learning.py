"""Learning collector: synthetic audio + a fake synced scenario -> npz with the expected keys / shapes."""
import json
import time

import numpy as np

from conftest import base_config, synthetic_track
from droplight.analysis import HOP, SR
from droplight.engine import Engine
from droplight.learning import FRAME_S, Collector, to_drop_classes

DELTA = 30.0            # song time = engine time + DELTA


def fake_scenario(sid="abc123", length=300.0, bpm=128.0):
    beats = np.arange(0.2, length, 60 / bpm)
    parts = np.zeros(len(beats), int)
    parts[96:128] = 1
    parts[128:256] = 3
    parts[300:332] = 1
    parts[332:] = 3
    return {"id": sid, "name": "Song (Artist)", "beats": beats.round(3).tolist(), "parts": parts.tolist(),
            "match": {"provider": "youtube", "id": sid, "title": "Song", "artist": "Artist"}}


def run_collector(col, d, seconds=90.0, conf=0.7, start=0.0, cache_dir=""):
    y = synthetic_track(seconds=seconds + 1)
    t = start
    nxt = start + 2.0
    info = {"scenario": d, "delta": DELTA, "confidence": conf, "title": "Song", "artist": "Artist",
            "match": d["match"], "cache_dir": cache_dir}
    for i in range(0, int(seconds * SR) - HOP, HOP):
        t += HOP / SR
        col.audio_block(y[i:i + HOP], t)
        if t >= nxt:
            nxt += 2.0
            col.update(t, 1_000_000.0 + t, info)
    return t


def wait_saved(col):
    for _ in range(300):
        if col.saving == 0:
            return
        time.sleep(0.02)


def test_to_drop_classes():
    parts = [0] * 20 + [3] * 4
    z = to_drop_classes(parts)
    assert z[16] == 0 and z[15] == 1 and z[12] == 1 and z[11] == 2 and z[4] == 2 and z[3] == 3 and z[-1] == 3


def test_collector_saves_live_and_orig(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    d = fake_scenario()
    nb = len(d["beats"])
    np.savez_compressed(cache / "abc123.features.npz", logmel=np.zeros((64, 14000), np.float16),
                        beats=(np.array(d["beats"]) / FRAME_S).astype(np.int32))
    assert nb == len(d["parts"])
    col = Collector({"enabled": True, "dir": str(tmp_path / "learn"), "max_gb": 1})
    t = run_collector(col, d, 90.0, cache_dir=str(cache))
    assert col.status()["recording"]
    col.update(t + 2, 1_000_000.0 + t + 2, None)           # sync lost -> save
    wait_saved(col)
    files = sorted(p.name for p in (tmp_path / "learn").glob("*.npz"))
    assert len(files) == 2 and files[0].startswith("live_") and files[1] == "orig_abc123.npz"
    z = np.load(tmp_path / "learn" / files[0])
    for k in ("logmel", "beats", "lab", "za", "kind", "title", "artist", "provider", "id", "tempo", "offset_s",
              "confidence", "date", "nazwa", "dl"):
        assert k in z.files, k
    lm = z["logmel"]
    assert lm.dtype == np.float16 and lm.shape[0] == 64 and 80 / FRAME_S < lm.shape[1] < 92 / FRAME_S
    assert np.isfinite(lm.astype(np.float32)).all() and lm.max() > 0
    b = z["beats"]
    assert b.dtype == np.int32 and len(b) == len(z["lab"]) == len(z["za"]) and len(b) > 150
    assert b.min() >= 0 and b.max() < lm.shape[1] and (np.diff(b) > 0).all()
    assert str(z["kind"]) == "live" and str(z["id"]) == "abc123" and abs(float(z["tempo"]) - 128) < 1
    # labels come from the scenario at the mapped song time
    song_t = float(z["offset_s"]) + b * FRAME_S
    sb = np.array(d["beats"])
    k = np.searchsorted(sb, song_t - 0.05)
    assert (z["lab"] == np.array(d["parts"])[k]).all()
    o = np.load(tmp_path / "learn" / files[1])
    assert str(o["kind"]) == "orig" and len(o["lab"]) == nb and o["logmel"].shape == (64, 14000)
    idx = json.loads((tmp_path / "learn" / "index.json").read_text())
    assert {e["kind"] for e in idx} == {"live", "orig"}

    # the same stretch again within 24 h: skipped
    col2 = Collector({"enabled": True, "dir": str(tmp_path / "learn"), "max_gb": 1})
    t = run_collector(col2, d, 90.0, cache_dir=str(cache))
    col2.update(t + 2, 1_000_000.0 + t + 2, None)
    wait_saved(col2)
    assert len(list((tmp_path / "learn").glob("live_*.npz"))) == 1


def test_short_or_weak_sync_not_saved(tmp_path):
    col = Collector({"enabled": True, "dir": str(tmp_path / "l"), "max_gb": 1})
    t = run_collector(col, fake_scenario(), 40.0)                 # < 60 s
    col.update(t + 2, 0, None)
    col2 = Collector({"enabled": True, "dir": str(tmp_path / "l"), "max_gb": 1})
    t = run_collector(col2, fake_scenario(), 70.0, conf=0.3)      # confidence too low
    col2.update(t + 2, 0, None)
    wait_saved(col)
    wait_saved(col2)
    assert not list((tmp_path / "l").glob("*.npz"))


def test_size_cap_deletes_oldest(tmp_path):
    learn = tmp_path / "learn"
    learn.mkdir()
    for i in range(3):
        p = learn / f"live_old{i}.npz"
        p.write_bytes(b"x" * 200_000)
        t = time.time() - 1000 + i
        import os
        os.utime(p, (t, t))
    col = Collector({"enabled": True, "dir": str(learn), "max_gb": 0.0005})      # 500 kB
    t = run_collector(col, fake_scenario("zzz"), 70.0)
    col.update(t + 2, 2_000_000.0, None)
    wait_saved(col)
    files = list(learn.glob("*.npz"))
    assert sum(p.stat().st_size for p in files) <= 500_000
    assert not (learn / "live_old0.npz").exists()
    assert any(p.name.startswith("live_2") or "zzz" in p.name for p in files)


def test_engine_feeds_collector_from_model(tmp_path):
    cfg = base_config(60)
    cfg["learning"] = {"enabled": True, "dir": str(tmp_path / "l"), "max_gb": 1}
    eng = Engine(cfg, fetcher=None, seed=0)
    assert eng.model is not None
    y = synthetic_track(seconds=3)
    for i in range(0, len(y) - HOP, HOP):
        eng.feed(y[i:i + HOP])
    assert eng.learning._n > 100
    assert eng.check_learning() is None                          # no scenario: nothing to record
    assert eng.state()["learning"]["enabled"] is True
    eng.stop()


def _fake_learning_dir(d):
    d.mkdir(parents=True, exist_ok=True)
    for i, sid in enumerate(("secret_song_1", "secret_song_2")):
        for kind in ("live", "orig"):
            np.savez_compressed(d / f"{kind}_{i}_{sid}.npz", logmel=np.random.rand(64, 2000).astype(np.float16),
                                beats=np.arange(0, 2000, 20, dtype=np.int32), lab=np.zeros(100, np.int64),
                                za=np.full(100, 3, np.int64), kind=np.array(kind), title=np.array("Secret Title"),
                                artist=np.array("Secret Artist"), nazwa=np.array("Secret Title"),
                                wykonawca=np.array("Secret Artist"), provider=np.array("youtube"), id=np.array(sid),
                                tempo=np.array(128.0), offset_s=np.array(0.0), confidence=np.array(0.8),
                                date=np.array("2026-12-01T20:15:00+01:00"), dl=np.array(46.4))
    (d.parent / "labels.jsonl").write_text(json.dumps({"time": "2026-12-01T20:15:00", "unix": 1.0, "part": "drop",
                                                       "song_t": 12.5, "synced": True, "id": "secret_song_1",
                                                       "title": "Secret Title", "artist": "Secret Artist",
                                                       "scenario_part": "drop", "live_part": "drop",
                                                       "bpm": 128.0}) + "\n")


def test_share_package_is_anonymous_and_incremental(tmp_path):
    import io
    import zipfile
    learn = tmp_path / "data" / "learning"
    _fake_learning_dir(learn)
    col = Collector({"enabled": True, "dir": str(learn), "max_gb": 1})
    assert col.status()["share"]["new_files"] == 4
    data, info = col.export_package(labels_path=str(tmp_path / "data" / "labels.jsonl"), version="9.9")
    assert info["files"] == 4 and info["songs"] == 2 and info["labels"] == 1 and info["left_for_next"] == 0
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = zf.namelist()
    assert "manifest.json" in names and "labels.jsonl" in names
    blob = b"".join(zf.read(n) for n in names)
    for secret in (b"secret_song", b"Secret Title", b"Secret Artist", b"20:15"):
        assert secret not in blob, secret
    npz = [n for n in names if n.endswith(".npz")]
    ids = set()
    for n in npz:
        z = np.load(io.BytesIO(zf.read(n)))
        assert set(z.files) <= {"logmel", "beats", "lab", "za", "kind", "id", "tempo", "offset_s", "confidence",
                                "dl", "provider", "month"}
        assert str(z["month"]) == "2026-12" and z["logmel"].shape == (64, 2000)
        ids.add(str(z["id"]))
    assert len(ids) == 2                                     # live + orig of one song share the hashed id
    lab = json.loads(zf.read("labels.jsonl"))
    assert lab["id"] in ids and "title" not in lab
    # the next package: nothing new
    col._share_cache = None
    assert col.status()["share"]["new_files"] == 0
    data2, info2 = col.export_package(labels_path=str(tmp_path / "data" / "labels.jsonl"))
    assert data2 is None and info2["files"] == 0
    # size limit: the rest is left for the next package
    data3, info3 = col.export_package(only_new=False, max_bytes=len(zf.read(npz[0])) + 10)
    assert info3["files"] == 1 and info3["left_for_next"] == 3
