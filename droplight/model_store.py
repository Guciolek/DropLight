"""The live AI model on disk: the one shipped with DropLight, newer ones downloaded from GitHub, or your own file.

A working model comes with the package, so a fresh install needs no download. Order of use: your own file
(``model_path``), the downloaded model when it is newer than the shipped one, the shipped model. Without any of them
DropLight keeps playing by the beat rules alone and downloads the model by itself in the background.

A release carries two files: ``model_live.npz`` and ``model.json`` (``version``, ``sha256``, ``size``, ``format``).
The download is used only when size and SHA-256 match and the model really computes; it is written next to the old one
and swapped in at the end, so an interrupted download changes nothing. Nothing about the user is sent.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

from . import __version__
from .model_ai import DEFAULT_MODEL, ModelAI

log = logging.getLogger("droplight.model")

BASE_URL = "https://github.com/Guciolek/DropLight/releases/latest/download"
FORMAT = 1                          # model file layout this version can read
MAX_BYTES = 50 * 1024 * 1024
RETRY_S = (30, 300, 1800, 3600)     # automatic download when no model works: waits between attempts


class ModelError(Exception):
    """code: offline | server | checksum | invalid | too_new | disk (shown translated in the panel)."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def model_dir() -> Path:
    return Path(os.path.expanduser(os.environ.get("DROPLIGHT_MODEL_DIR") or "~/.local/share/droplight/models"))


def version_key(v) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def read_info(path) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_checked(path) -> ModelAI:
    """Load a model file and make it compute a few beats; raises when it is damaged."""
    m = ModelAI(path)
    if m.Wi.shape != (3 * m.H, 69) or m.fb.shape != (64, 1025) or m.Wc.shape != (4, m.H):
        raise ValueError("unexpected model shape")
    noise = np.random.default_rng(0).standard_normal(4096).astype(np.float32) * 0.1
    res = None
    for _ in range(4):
        m.beat()
        res = m.block(noise) or res
    if res is None or not np.isfinite(res["part"]).all():
        raise ValueError("the model gives no result")
    return ModelAI(path)                                   # fresh state


class ModelStore:
    def __init__(self, base_url=None, folder=None, bundled=DEFAULT_MODEL):
        self.base_url = (base_url or os.environ.get("DROPLIGHT_MODEL_URL") or BASE_URL).rstrip("/")
        self.dir = Path(folder) if folder else model_dir()
        self.bundled = Path(bundled)
        self.source = None                     # bundled | downloaded | custom | None (no model works)
        self.version = None
        self.fell_back = False                 # the chosen file was damaged and a lesser one (or none) is used
        self.progress = None                   # 0..1 while downloading
        self.error = None                      # code of the last failed download
        self.result = None                     # updated | up_to_date after the last check
        self._busy = threading.Lock()

    # ---------------------------------------------------------------- loading
    @property
    def downloaded(self) -> Path:
        return self.dir / "model_live.npz"

    def bundled_info(self) -> dict:
        return read_info(self.bundled.with_name("model.json"))

    def _candidates(self, custom):
        if custom:
            yield "custom", Path(os.path.expanduser(str(custom))), None
        d, b = read_info(self.dir / "model.json"), self.bundled_info()
        newer = version_key(d.get("version")) > version_key(b.get("version"))
        if newer and self.downloaded.exists():
            yield "downloaded", self.downloaded, d
        yield "bundled", self.bundled, b
        if not newer and self.downloaded.exists():         # older download: only when the shipped file is damaged
            yield "downloaded", self.downloaded, d

    def load(self, custom=None):
        """The best working model or None. Never raises."""
        self.fell_back = False
        for source, path, info in self._candidates(custom):
            try:
                if source == "downloaded" and sha256(path) != info.get("sha256"):
                    raise ValueError("checksum does not match")
                m = load_checked(path)
            except Exception as e:                         # without a model the beat rules still work
                log.warning("AI model %s unavailable: %s", path, e)
                self.fell_back = True
                continue
            self.source = source
            self.version = (info or {}).get("version")
            if source == "downloaded" and not custom \
                    and version_key(self.version) >= version_key(self.bundled_info().get("version")):
                self.fell_back = False                     # a verified download fully replaces a damaged shipped file
            log.info("AI model %s (%s, GRU %d)", path, self.version or source, m.H)
            return m
        self.source = self.version = None
        self.fell_back = True
        return None

    def status(self) -> dict:
        st = "downloading" if self.progress is not None else "fallback" if self.fell_back else "loaded"
        return {"status": st, "source": self.source, "version": self.version, "progress": self.progress,
                "error": self.error, "result": self.result}

    # ---------------------------------------------------------------- download
    def _get(self, name, limit, size=None):
        req = urllib.request.Request(f"{self.base_url}/{name}", headers={"User-Agent": f"DropLight/{__version__}"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                buf = bytearray()
                while chunk := r.read(65536):
                    buf += chunk
                    if len(buf) > limit:
                        raise ModelError("invalid", f"{name} is too big")
                    if size:
                        self.progress = round(min(1.0, len(buf) / size), 2)
                return bytes(buf)
        except urllib.error.HTTPError as e:
            raise ModelError("server", f"HTTP {e.code} for {name}") from e
        except (OSError, ValueError) as e:                 # no network, DNS, timeout, broken connection
            raise ModelError("offline", str(e)) from e

    def download(self) -> bool:
        """Fetch the newest model when it is newer than the one in use (or none works).
        True = a new file is in place (call :meth:`load`), False = already the newest. Raises ModelError."""
        if not self._busy.acquire(blocking=False):
            return False
        self.error = self.result = None
        self.progress = 0.0
        try:
            try:
                info = json.loads(self._get("model.json", 65536))
                version, digest, size = str(info["version"]), str(info["sha256"]).lower(), int(info["size"])
                fmt = int(info.get("format", 1))
            except (ValueError, KeyError, TypeError) as e:
                raise ModelError("server", f"model.json: {e}") from e
            if fmt > FORMAT:
                raise ModelError("too_new", f"model {version} needs a newer DropLight")
            if not 0 < size <= MAX_BYTES or not version_key(version):
                raise ModelError("server", "model.json: wrong size or version")
            if self.source in ("bundled", "downloaded") and version_key(version) <= version_key(self.version):
                self.result = "up_to_date"
                return False
            data = self._get("model_live.npz", size, size)
            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise ModelError("checksum", "the downloaded file is damaged")
            self._install(data, {"version": version, "sha256": digest, "size": size, "format": fmt})
            self.result = "updated"
            log.info("AI model %s downloaded", version)
            return True
        except ModelError as e:
            self.error = e.code
            log.warning("AI model download failed: %s", e)
            raise
        finally:
            self.progress = None
            self._busy.release()

    def _install(self, data, info):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.dir) as td:
                new, meta = Path(td) / "model_live.npz", Path(td) / "model.json"
                new.write_bytes(data)
                try:
                    load_checked(new)
                except Exception as e:
                    raise ModelError("invalid", str(e)) from e
                meta.write_text(json.dumps(info), encoding="utf-8")
                os.replace(new, self.downloaded)           # a crash between the two = checksum mismatch = shipped model
                os.replace(meta, self.dir / "model.json")
        except OSError as e:
            raise ModelError("disk", str(e)) from e


def check(store=None) -> int:
    """``droplight --check-model`` (used by the installer): make sure a model works, download it when it does not."""
    store = store or ModelStore()
    if store.load() is None:
        print("AI model: missing or damaged, downloading ...", flush=True)
        try:
            store.download()
            store.load()
        except ModelError as e:
            print(f"AI model: download failed ({e})")
    if store.source is None:
        print("AI model: not available - DropLight plays by the beat alone and retries the download by itself")
        return 1
    print(f"AI model: ready (version {store.version or '?'}, {store.source})")
    return 0
