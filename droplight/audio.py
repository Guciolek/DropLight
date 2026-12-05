"""Audio input: sounddevice (PortAudio) with an `arecord` (ALSA) fallback, and a device list.

The input is delivered to a callback in blocks of HOP mono float32 samples at 44.1 kHz (the analysis rate).
Devices running at another sample rate are resampled (linear interpolation, good enough for analysis).
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading

import numpy as np

from .analysis import HOP, SR

log = logging.getLogger("droplight.audio")

try:
    import sounddevice as sd
except Exception:  # PortAudio missing etc.
    sd = None


class _Resampler:
    """Streaming linear resampler src_rate -> SR, re-blocked into HOP-sample blocks."""

    def __init__(self, src_rate):
        self.ratio = src_rate / SR
        self.pos = 0.0
        self.prev = np.zeros(1, np.float32)
        self.out = np.zeros(0, np.float32)

    def push(self, x):
        x = np.asarray(x, np.float32)
        if self.ratio == 1.0:
            buf = x
        else:
            src = np.concatenate([self.prev, x])
            n_out = int((len(src) - 1 - self.pos) / self.ratio)
            if n_out > 0:
                idx = self.pos + np.arange(n_out) * self.ratio
                buf = np.interp(idx, np.arange(len(src)), src).astype(np.float32)
                self.pos = idx[-1] + self.ratio - (len(src) - 1)
            else:
                buf = np.zeros(0, np.float32)
                self.pos -= len(x)
            self.prev = src[-1:]
        self.out = np.concatenate([self.out, buf])
        blocks = []
        while len(self.out) >= HOP:
            blocks.append(self.out[:HOP])
            self.out = self.out[HOP:]
        return blocks


class AudioInput:
    """Runs a capture thread and calls ``callback(block)`` for every HOP-sample block.
    Reconnects automatically (every 3 s) when the device disappears."""

    def __init__(self, callback, device="default", backend="sounddevice", samplerate=SR, gain=1.0):
        self.callback = callback
        self.device = device
        self.backend = backend
        self.samplerate = int(samplerate)
        self.gain = float(gain)
        self._stop = threading.Event()
        self._thread = None
        self.error = None
        self.running_backend = None

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="droplight-audio", daemon=True)
        self._thread.start()

    def stop(self, timeout=3.0):
        self._stop.set()
        p = getattr(self, "_proc", None)
        if p is not None:
            try:
                p.kill()
            except Exception:
                pass
        if self._thread:
            self._thread.join(timeout)

    def _emit(self, rs, data):
        for b in rs.push(data * self.gain if self.gain != 1.0 else data):
            if self._stop.is_set():
                return
            self.callback(b)

    def _run(self):
        while not self._stop.is_set():
            try:
                if self.backend == "sounddevice" and sd is not None:
                    self._run_sounddevice()
                elif shutil.which("arecord"):
                    self._run_arecord()
                elif sd is not None:
                    self._run_sounddevice()
                else:
                    raise RuntimeError("no audio backend available (install sounddevice or alsa-utils)")
            except Exception as e:
                if str(e) != self.error:          # log each distinct problem once
                    log.warning("audio input (%s): %s", self.backend, e)
                self.error = str(e)
                if self.backend == "sounddevice" and shutil.which("arecord") and sd is not None:
                    # PortAudio failed; try arecord once before waiting
                    try:
                        self._run_arecord()
                    except Exception as e2:
                        log.warning("arecord fallback: %s", e2)
            self.running_backend = None
            self._stop.wait(3.0)

    def _run_sounddevice(self):
        dev = None if self.device in ("default", "", None) else self.device
        if isinstance(dev, str) and dev.isdigit():
            dev = int(dev)
        rate = self.samplerate
        rs = _Resampler(rate)
        bs = max(64, int(round(HOP * rate / SR)))
        with sd.InputStream(device=dev, channels=1, samplerate=rate, blocksize=bs, dtype="float32") as st:
            self.running_backend, self.error = "sounddevice", None
            log.info("audio: sounddevice %s @ %d Hz", dev or "default", rate)
            while not self._stop.is_set():
                data, _overflow = st.read(bs)
                self._emit(rs, data[:, 0])

    def _run_arecord(self):
        dev = "default" if self.device in ("", None) else str(self.device)
        rate = self.samplerate
        rs = _Resampler(rate)
        bs = max(64, int(round(HOP * rate / SR)))
        p = subprocess.Popen(["arecord", "-q", "-D", dev, "-f", "S16_LE", "-c", "1", "-r", str(rate), "-t", "raw",
                              "--buffer-size", "4096", "--period-size", str(bs)], stdout=subprocess.PIPE)
        self._proc = p
        self.running_backend, self.error = "arecord", None
        log.info("audio: arecord %s @ %d Hz", dev, rate)
        try:
            while not self._stop.is_set():
                b = p.stdout.read(bs * 2)
                if len(b) < bs * 2:
                    raise RuntimeError(f"arecord stopped (exit {p.poll()})")
                self._emit(rs, np.frombuffer(b, dtype=np.int16).astype(np.float32) / 32768.0)
        finally:
            p.kill()
            self._proc = None


def list_devices() -> list[dict]:
    """Input devices: [{"id": str, "name": str, "inputs": int}]. ``id`` can be put into audio.device."""
    out = [{"id": "default", "name": "Default", "inputs": 2}]
    seen = {"default"}
    if sd is not None:
        try:
            for i, d in enumerate(sd.query_devices()):
                if d.get("max_input_channels", 0) > 0:
                    name = d["name"]
                    m = re.search(r"\((hw:\d+,\d+)\)", name)
                    did = m.group(1) if m else name
                    if did in seen:
                        did = str(i)
                    seen.add(did)
                    out.append({"id": did, "name": name, "inputs": int(d["max_input_channels"])})
        except Exception as e:
            log.debug("sounddevice query failed: %s", e)
    if len(out) == 1 and shutil.which("arecord"):
        try:
            r = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5)
            for m in re.finditer(r"card (\d+): [^\[]*\[([^\]]*)\], device (\d+): [^\[]*\[([^\]]*)\]", r.stdout):
                did = f"hw:{m.group(1)},{m.group(3)}"
                if did not in seen:
                    seen.add(did)
                    out.append({"id": did, "name": f"{m.group(2)} - {m.group(4)}", "inputs": 2})
        except Exception as e:
            log.debug("arecord -l failed: %s", e)
    return out

