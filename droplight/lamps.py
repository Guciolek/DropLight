"""Single-colour lamps (e.g. corner lamps next to the TV): choreography + outputs.

A lamp shows one colour at a time. The sequencer computes a colour per lamp from its ``role``
(``left`` / ``right`` / ``center``) with :func:`lamp_colors`; the :class:`LampManager` sends them.

Lamp types (config ``lamps``):

- ``blebox``  - BleBox wLightBox / pixelBox: HTTP ``POST http://host/api/rgbw/set``. Requests run in a worker
  thread per lamp (the light loop never waits); while a request is in flight newer colours just replace the
  pending one, unchanged colours are re-sent only every 5 s, errors back off up to 30 s. The previous lamp
  colour is remembered when the show starts and restored when it stops.
- ``wled``    - a WLED device used as one lamp: DDP with all ``leds`` LEDs set to the same colour.
- ``udp_rgb`` - raw UDP datagram with the RGB bytes of all ``udp_rgb`` lamps sharing the same host:port, in config
  order (3 bytes per lamp). Useful for your own bridge / proxy.

HTTP lamps react slower than LED strips, so by default (``slow``) a flash holds full brightness for 1/3 beat.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
import urllib.request

import numpy as np

from .outputs import DDP_PORT, DDPOutput, HostAddr, udp_socket

log = logging.getLogger("droplight.lamps")

LAMP_TYPES = ("blebox", "wled", "udp_rgb")
LAMP_ROLES = ("left", "right", "center")
DEFAULT_PORTS = {"blebox": 80, "wled": DDP_PORT, "udp_rgb": 8792}
WHITE = (255, 255, 255)


def _mix(a, b, w):
    return tuple(a[i] * (1 - w) + b[i] * w for i in range(3))


def is_slow(lamp_cfg) -> bool:
    """HTTP lamps (and bridges that forward to HTTP lamps) hold flashes longer."""
    return bool(lamp_cfg.get("slow", lamp_cfg.get("type") != "wled"))


# ------------------------------------------------------------------ choreography
def lamp_color(seq, role, t, slow=True):
    """Colour (r, g, b ints) of one lamp at show time t from the sequencer state.

    calm: slow colour wave, left/right in anti-phase, 35-65 % brightness; buildup: alternating flashes that speed
    up (beat -> 8th -> 16th), brighten and whiten, dark in between; drop: a flash on EVERY beat, fully dark between - beats 1 and 3 left, 2 and 4 right,
    beat 1 both - palette colours alternating per bar; a white flash at the drop entry and full hits of both lamps
    with white during the burst after a pause; groove = drop at 0.6x; pause = off.
    """
    pal = [tuple(float(x) for x in c) for c in _palette(seq)]
    nk = len(pal)
    period = 60.0 / max(60.0, seq.bpm)
    ph = 0.0 if seq.last_beat_t is None else min(1.0, max(0.0, (t - seq.last_beat_t) / period))
    left = role == "left"
    center = role == "center"
    beat = int(seq.beat)
    part = seq.part
    if part == "pause":
        return (0, 0, 0)
    if part == "calm":
        fz = t / (8 * period) + (0.25 if center else 0.0 if left else 0.5)
        col = _mix(pal[0], pal[1 % nk], 0.5 + 0.5 * math.sin(2 * math.pi * fz))
        k = 0.35 + 0.3 * (0.5 + 0.5 * math.sin(2 * math.pi * fz * 0.5))
    elif part == "buildup":
        bp = seq.bar_in_part
        steps = (1, 2, 4, 4)[min(3, bp // 2)]
        step = int(ph * steps) + beat * steps
        mine = center or ((step % 2 == 0) == left)
        sub = (ph * steps) % 1.0
        k = min(1.0, 0.35 + 0.08 * bp) * ((1 - sub) ** 1.5 if mine else 0.0)
        col = _mix(pal[0], WHITE, min(0.7, 0.07 * bp))
    else:                                               # drop / groove
        mine = center or beat == 1 or ((beat % 2 == 1) == left)
        if slow:                                        # HTTP lamps: hold full brightness for 1/3 beat
            decay = 1.0 if ph < 0.33 else (1 - (ph - 0.33) / 0.67) ** 1.5
        else:
            decay = (1 - ph) ** 1.5
        k = decay if mine else 0.0                     # between hits the lamp goes fully dark
        col = pal[(seq.bar + (1 if role == "right" else 0)) % nk]
        if part == "drop" and 0 <= t - seq.hit_t < seq.burst_s:      # burst: both on every beat, with white
            k = (1 - ph) ** 1.5
            col = _mix(col, WHITE, 0.5 * (1 - ph))
        if part == "groove":
            k *= 0.6
    c = tuple(min(255.0, x * k) for x in col)
    b = t - seq.hit_t
    if part == "drop" and 0 <= b < 0.6:                 # drop entry: white flash of all lamps
        c = _mix(c, WHITE, (1 - b / 0.6) ** 2)
    return tuple(int(max(0, min(255, round(x)))) for x in c)


def _palette(seq):
    from .effects import PALETTES
    return PALETTES.get(seq.palette) or next(iter(PALETTES.values()))


def lamp_colors(seq, lamps_cfg, t):
    return [lamp_color(seq, lc.get("role", "center"), t, is_slow(lc)) for lc in lamps_cfg]


def to_hex(c) -> str:
    return "%02x%02x%02x" % tuple(int(x) for x in c)


def _scale(c, brightness):
    if brightness >= 255:
        return tuple(int(x) for x in c)
    return tuple(int(x) * int(brightness) // 255 for x in c)


# ------------------------------------------------------------------ outputs
def _http_json(url, data=None, timeout=2.0):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    return json.loads(body) if body else {}


class BleBoxLamp:
    """BleBox wLightBox / pixelBox over HTTP, in a worker thread (never blocks the light loop)."""
    RESEND_S = 5.0
    MIN_DIFF = 3

    def __init__(self, name, host, port=80, max_fps=25, http=_http_json):
        self.name, self.host, self.port = name, host, int(port or 80)
        self.min_dt = 1.0 / max(1.0, float(max_fps or 25))
        self.http = http
        self.target = None
        self.last = None
        self.last_t = 0.0
        self.errors = 0
        self.retry_at = 0.0
        self.saved = None
        self.sent = 0                     # successful requests (tests / diagnostics)
        self._cv = threading.Condition()
        self._closed = False
        self._th = None

    @property
    def base(self):
        return f"http://{self.host}" + ("" if self.port == 80 else f":{self.port}")

    def _ensure_thread(self):
        if self._th is None and self.host:
            self._th = threading.Thread(target=self._run, name=f"droplight-lamp-{self.name}", daemon=True)
            self._th.start()

    def set(self, rgb):
        if not self.host:
            return
        with self._cv:
            self.target = tuple(int(x) for x in rgb)
            self._cv.notify()
        self._ensure_thread()

    def _due(self, now):
        c = self.target
        if c is None or now < self.retry_at:
            return None
        if self.last is not None and max(abs(c[i] - self.last[i]) for i in range(3)) < self.MIN_DIFF \
                and now - self.last_t < self.RESEND_S:
            return None
        return c

    def _run(self):
        nxt = 0.0
        while not self._closed:
            with self._cv:
                self._cv.wait(0.5)
                if self._closed:
                    return
            now = time.monotonic()
            if now < nxt:
                time.sleep(nxt - now)
                now = time.monotonic()
            c = self._due(now)
            if c is None:
                continue
            nxt = now + self.min_dt
            self.send_now(c)

    def send_now(self, c):
        try:
            self.http(f"{self.base}/api/rgbw/set",
                      {"rgbw": {"desiredColor": to_hex(c), "effectID": 0, "durationsMs": {"colorFade": 0}}})
            self.last, self.last_t = c, time.monotonic()
            self.sent += 1
            if self.errors:
                log.info("lamp %s (%s) is back", self.name, self.host)
            self.errors = 0
            self.retry_at = 0.0
            return True
        except Exception as e:
            self.errors += 1
            self.retry_at = time.monotonic() + min(30.0, 0.5 * 2 ** min(6, self.errors))
            if self.errors in (1, 5) or self.errors % 50 == 0:
                log.warning("lamp %s (%s): %s", self.name, self.host, e)
            return False

    def remember(self):
        if not self.host or self.saved is not None:
            return
        try:
            r = self.http(f"{self.base}/api/rgbw/state")
            r = r.get("rgbw", r)
            self.saved = {"desiredColor": r.get("desiredColor"), "effectID": r.get("effectID", 0)}
        except Exception as e:
            log.debug("lamp %s state: %s", self.name, e)

    def restore(self):
        if self.saved is None:
            return
        st, self.saved = self.saved, None
        with self._cv:
            self.target = None
        self.last = None
        if not st.get("desiredColor"):
            return
        try:
            self.http(f"{self.base}/api/rgbw/set", {"rgbw": {"desiredColor": st["desiredColor"],
                                                             "effectID": st.get("effectID", 0),
                                                             "durationsMs": {"colorFade": 800}}})
        except Exception as e:
            log.debug("lamp %s restore: %s", self.name, e)

    def close(self):
        self._closed = True
        with self._cv:
            self._cv.notify_all()


class WledLamp:
    """A WLED device used as one lamp: every LED gets the same colour (DDP)."""

    def __init__(self, name, host, port=DDP_PORT, leds=30, max_fps=60, wled_json=True):
        self.out = DDPOutput(name, host, port, leds, 0, 0, wled_json)
        self.name, self.leds = name, int(leds)
        self.min_dt = 1.0 / max(1.0, float(max_fps or 60))
        self._t = 0.0

    def set(self, rgb, sock=None, seq=1):
        now = time.monotonic()
        if sock is None or now - self._t < self.min_dt * 0.9:
            return
        self._t = now
        self.out.send(sock, np.tile(np.array(rgb, np.uint8), (self.leds, 1)), seq)

    def remember(self):
        self.out.remember_and_power_on()

    def restore(self):
        self.out.restore()

    def close(self):
        pass


class LampManager:
    """All lamps from config ``lamps`` (order = order of the colours given to :meth:`send`)."""

    def __init__(self, lamps_cfg, http=_http_json):
        self.cfg = [dict(x) for x in (lamps_cfg or [])]
        self.lamps = []
        self.udp_groups: dict[tuple, list[int]] = {}
        self._udp_t: dict[tuple, float] = {}
        self._udp_fps: dict[tuple, float] = {}
        for i, lc in enumerate(self.cfg):
            typ = lc.get("type", "blebox")
            host = lc.get("host", "")
            port = int(lc.get("port") or DEFAULT_PORTS.get(typ, 80))
            fps = lc.get("max_fps", 25)
            if typ == "blebox":
                self.lamps.append(BleBoxLamp(lc.get("name", f"lamp{i}"), host, port, fps, http=http))
            elif typ == "wled":
                self.lamps.append(WledLamp(lc.get("name", f"lamp{i}"), host, port, lc.get("leds", 30),
                                           lc.get("max_fps", 60), lc.get("wled_json", True)))
            else:                                        # udp_rgb: grouped by host:port
                self.lamps.append(None)
                if host:
                    key = (host, port)
                    self.udp_groups.setdefault(key, []).append(i)
                    self._udp_fps[key] = max(self._udp_fps.get(key, 0), float(fps or 25))
        self._udp_addr = {key: HostAddr(*key) for key in self.udp_groups}
        self.sock = udp_socket()
        self.seq = 0
        self._err_t = 0.0
        self.last = [(0, 0, 0)] * len(self.cfg)

    def __len__(self):
        return len(self.cfg)

    def send(self, colors, brightness=255):
        if not self.cfg:
            return
        cols = [_scale(c, brightness) for c in colors]
        self.last = cols
        self.seq = self.seq % 15 + 1
        for lamp, c in zip(self.lamps, cols):
            if isinstance(lamp, WledLamp):
                lamp.set(c, self.sock, self.seq)
            elif lamp is not None:
                lamp.set(c)
        now = time.monotonic()
        for key, idx in self.udp_groups.items():
            if now - self._udp_t.get(key, 0.0) < 0.9 / self._udp_fps[key]:
                continue
            self._udp_t[key] = now
            data = bytes(b for i in idx for b in cols[i])
            try:
                addr = self._udp_addr[key].get()
                if addr is not None:
                    self.sock.sendto(data, addr)
            except BlockingIOError:
                pass
            except OSError as e:
                if now - self._err_t > 30:
                    self._err_t = now
                    log.warning("lamps udp %s:%s: %s", key[0], key[1], e)

    def power_on(self):
        for lamp in self.lamps:
            if lamp is not None:
                lamp.remember()

    def restore(self):
        for lamp in self.lamps:
            if lamp is not None:
                lamp.restore()

    def close(self):
        for lamp in self.lamps:
            if lamp is not None:
                lamp.close()
        try:
            self.sock.close()
        except OSError:
            pass
