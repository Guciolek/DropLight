"""Outputs: WLED over DDP (UDP 4048), one or more devices.

LEDs are numbered globally: outputs are concatenated in config order. Each output takes its slice of the
frame and sends it to ``host:port`` starting at LED ``start`` of the device strip. Frames longer than 480 LEDs
are split into several DDP packets (offset in bytes, PUSH flag only on the last one).

WLED only shows realtime data while it is on, so for ``wled_ddp`` outputs the engine can switch the device on
through its JSON API (``/json/state``) while the show runs and restore the previous state afterwards.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import socket
import threading
import time
import urllib.request

import numpy as np

log = logging.getLogger("droplight.outputs")

DDP_PORT = 4048
DDP_MAX_LEDS = 480                       # 1440 data bytes per packet (fits a standard MTU)
DDP_FLAGS_VER1 = 0x40
DDP_FLAG_PUSH = 0x01
DDP_TYPE_RGB8 = 0x01                     # data type as used by WLED senders (RGB, 8 bit)
DDP_ID_DISPLAY = 0x01


def ddp_packets(rgb_bytes: bytes, seq: int, offset_leds: int = 0, max_leds: int = DDP_MAX_LEDS) -> list[bytes]:
    """Split RGB data into DDP packets. offset_leds = position on the device strip of the first LED."""
    out = []
    step = max_leds * 3
    n = len(rgb_bytes)
    for pos in range(0, max(n, 1), step):
        chunk = rgb_bytes[pos:pos + step]
        last = pos + step >= n
        off = offset_leds * 3 + pos
        hdr = bytes([DDP_FLAGS_VER1 | (DDP_FLAG_PUSH if last else 0), seq & 0x0F, DDP_TYPE_RGB8, DDP_ID_DISPLAY,
                     (off >> 24) & 0xFF, (off >> 16) & 0xFF, (off >> 8) & 0xFF, off & 0xFF,
                     (len(chunk) >> 8) & 0xFF, len(chunk) & 0xFF])
        out.append(hdr + chunk)
    return out


class HostAddr:
    """UDP address of a host for the light thread. A host name is looked up in a background thread (a slow DNS or
    mDNS answer would freeze the lights) and refreshed every 60 s; the last known address stays in use meanwhile."""
    REFRESH_S = 60.0

    def __init__(self, host, port):
        self.host, self.port = host, int(port)
        self._addr = None
        self._next = 0.0
        self._busy = False
        self.error = None
        try:
            ipaddress.IPv4Address(host)
            self._addr, self._next = (host, self.port), float("inf")
        except ValueError:
            pass

    def get(self):
        """(ip, port), or None while the name is not known yet. Never blocks."""
        if time.monotonic() >= self._next and not self._busy:
            self._busy = True
            threading.Thread(target=self._resolve, name="droplight-dns", daemon=True).start()
        return self._addr

    def _resolve(self):
        try:
            info = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_DGRAM)
            self._addr, self.error = info[0][4], None
        except OSError as e:
            if self.error is None:
                log.warning("cannot resolve %s: %s", self.host, e)
            self.error = str(e)
        finally:
            self._next = time.monotonic() + (self.REFRESH_S if self.error is None else 5.0)
            self._busy = False


def udp_socket():
    """Non-blocking: when the network cannot take a packet right now, that frame is dropped."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setblocking(False)
    return s


class DDPOutput:
    def __init__(self, name, host, port=DDP_PORT, leds=0, start=0, first=0, wled_json=True):
        self.name, self.host, self.port = name, host, int(port)
        self.leds, self.start, self.first = int(leds), int(start), int(first)   # first = global LED index
        self.wled_json = bool(wled_json)
        self._addr = HostAddr(host, port) if host else None
        self._err_t = -1e9
        self.saved_state = None

    @property
    def enabled(self):
        return bool(self.host)

    def send(self, sock, frame: np.ndarray, seq: int):
        if not self.enabled:
            return
        part = frame[self.first:self.first + self.leds]
        try:
            a = self._addr.get()
            if a is None:
                return
            for pkt in ddp_packets(np.ascontiguousarray(part, dtype=np.uint8).tobytes(), seq, self.start):
                sock.sendto(pkt, a)
        except BlockingIOError:
            pass
        except OSError as e:
            if time.monotonic() - self._err_t > 30:
                self._err_t = time.monotonic()
                log.warning("output %s (%s): %s", self.name, self.host, e)

    # ---- WLED JSON API (power on while the show runs) ----
    def _json(self, data=None, timeout=2.0):
        url = f"http://{self.host}/json/state"
        req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)

    def remember_and_power_on(self):
        if not (self.enabled and self.wled_json):
            return
        try:
            st = self._json()
            if self.saved_state is None:
                self.saved_state = {"on": st.get("on"), "bri": st.get("bri")}
            if not st.get("on") or st.get("bri", 0) < 200:
                self._json({"on": True, "bri": 255})
        except Exception as e:
            log.debug("WLED %s json: %s", self.host, e)

    def restore(self):
        if not (self.enabled and self.wled_json) or self.saved_state is None:
            return
        st, self.saved_state = self.saved_state, None
        try:
            self._json({"on": bool(st.get("on")), **({"bri": st["bri"]} if st.get("bri") else {})})
        except Exception as e:
            log.debug("WLED %s restore: %s", self.host, e)


class OutputManager:
    def __init__(self, outputs_cfg):
        self.outputs: list[DDPOutput] = []
        first = 0
        for o in outputs_cfg:
            self.outputs.append(DDPOutput(o["name"], o.get("host", ""), o.get("port", DDP_PORT), o["leds"],
                                          o.get("start", 0), first, o.get("wled_json", True)))
            first += int(o["leds"])
        self.n = first
        self.sock = udp_socket()
        self.seq = 0
        self._lock = threading.Lock()

    def send(self, frame: np.ndarray, brightness: int = 255):
        if brightness < 255:
            frame = (frame.astype(np.uint16) * int(brightness) // 255).astype(np.uint8)
        with self._lock:
            self.seq = self.seq % 15 + 1
            for o in self.outputs:
                o.send(self.sock, frame, self.seq)

    def power_on(self):
        for o in self.outputs:
            o.remember_and_power_on()

    def restore(self):
        for o in self.outputs:
            o.restore()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
