"""Engine: audio -> analysis (+ AI model, + song scenario) -> sequencer -> outputs.

Threads:
- audio thread (droplight.audio) calls :meth:`Engine.feed` for every 512-sample block,
- light thread renders frames at ``show.fps`` and sends them to the outputs,
- housekeeping thread: scenario matching every 2 s, keeping WLED devices powered while the show runs,
- scenario fetch threads (one per new song, started by :meth:`Engine.media`).

Tests can drive the engine without any threads: call :meth:`feed` with audio blocks and
:meth:`render_at` with show-clock times.
"""
from __future__ import annotations

import base64
import copy
import logging
import threading
import time

import numpy as np

from . import __version__
from . import config as cfgmod
from . import geometry as geomod
from .analysis import Analyzer
from .effects import EFFECTS, GROUPS, PALETTES
from .hybrid import Hybrid
from .outputs import OutputManager
from .scenario import ScenarioTracker
from .scenario import fetch as scenario_fetch
from .sequencer import LayoutTest, PreviewDriver, Sequencer

log = logging.getLogger("droplight")


class Engine:
    SEEK_S = 4.0       # player position this far from the locked song time = seek -> re-match
    def __init__(self, cfg=None, config_path=None, model_path=None, fetcher=scenario_fetch, seed=None,
                 use_model=True):
        self.cfg = cfgmod.merge_defaults(cfg if cfg is not None else cfgmod.default_config())
        errs = cfgmod.validate(self.cfg)
        if errs:
            raise ValueError("invalid config: " + "; ".join(errs))
        self.config_path = config_path
        self.lock = threading.RLock()
        self.fetcher = fetcher
        self.geo = geomod.from_config(self.cfg)
        s = self.cfg["show"]
        self.seq = Sequencer(self.geo, seed=seed, rotate_bars=s["rotate_bars"], buildup_bars=s["buildup_bars"],
                             disabled=s["disabled_effects"], palettes=s["palettes"])
        self.analyzer = Analyzer()
        self.hybrid = Hybrid()
        self.tracker = ScenarioTracker()
        self.model = None
        if use_model:
            try:
                from .model_ai import DEFAULT_MODEL, ModelAI
                self.model = ModelAI(model_path or DEFAULT_MODEL)
            except Exception as e:      # without the model the heuristics still work
                log.warning("AI model unavailable: %s", e)
        self.outputs = OutputManager(self.cfg["outputs"])
        self.audio = None
        self.clock0 = None              # monotonic time corresponding to analyser t = 0
        self.last_sound = None
        self.level = 0.0
        self.ai_drop = 0.0
        self.scenario_was_active = False
        self.preview = None
        self.layout_test = None
        self.last_frame = np.zeros((self.geo.n, 3), np.uint8)
        # song / media player
        self.song_key = None
        self.song = {"title": None, "artist": None, "status": "idle", "duration": None}
        self.media_pos = None
        self._fetch_gen = 0
        self.wall_clock = time.time      # unix clock (overridable in tests / offline runs)
        self._stop = threading.Event()
        self._threads = []

    # ------------------------------------------------------------------ lifecycle
    def start(self, audio=True, lights=True, housekeeping=True):
        self._stop.clear()
        if audio:
            self._start_audio()
        if lights:
            self._spawn(self._light_loop, "droplight-lights")
        if housekeeping:
            self._spawn(self._housekeeping_loop, "droplight-house")

    def _spawn(self, fn, name):
        th = threading.Thread(target=fn, name=name, daemon=True)
        th.start()
        self._threads.append(th)

    def _start_audio(self):
        from .audio import AudioInput
        a = self.cfg["audio"]
        self.audio = AudioInput(self.feed, a["device"], a["backend"], a["samplerate"], a["gain"])
        self.audio.start()

    def stop(self):
        self._stop.set()
        if self.audio:
            self.audio.stop()
        for th in self._threads:
            th.join(2)
        self._threads = []
        if self.cfg["show"]["enabled"]:
            self.outputs.restore()
        self.outputs.close()

    # ------------------------------------------------------------------ audio path
    def feed(self, block):
        """Process one HOP-sample float32 block (called from the audio thread or tests)."""
        block = np.asarray(block, np.float32)
        now = time.monotonic()
        peak = float(np.abs(block).max()) if len(block) else 0.0
        with self.lock:
            if peak > 0.01:
                self.last_sound = now
            self.level = max(peak, self.level * 0.97)
            A, seq, hy, tr = self.analyzer, self.seq, self.hybrid, self.tracker
            # show clock = audio clock (sample count) + time since the last block; the audio clock drifts a
            # bit against the system clock, so the offset is smoothed (and reset on big jumps)
            off = now - A.t
            if self.clock0 is None or abs(off - self.clock0) > 0.5:
                self.clock0 = off
            else:
                self.clock0 += 0.01 * (off - self.clock0)
            events = A.process(block)
            tr.frame(A.t, *A.ke)
            out = []
            scen = self.cfg["scenario"]["enabled"] and tr.active(self.wall_clock())
            for e in events:
                if e["type"] == "part":
                    h = hy.heuristic_event(e)
                    if h and not scen:
                        out.append(h)
                else:
                    if self.model is not None:
                        self.model.beat()
                    out.append(e)
            if self.model is not None:
                r = self.model.block(block)
                if r:
                    self.ai_drop = r["drop"]
                    h = hy.model_result(r["drop"], A.t)
                    if h and not scen:
                        out.append(h)
            if scen:
                c = tr.part(A.t)
                if c == "calm" and hy.h_part in ("groove", "drop"):
                    c = "groove"                    # the beat plays, but it is not the drop yet
                nd = tr.next_drop(A.t)
                if c == "buildup" and nd is not None:
                    left = (nd - A.t) / (4 * 60.0 / max(60.0, A.bpm or 140))   # bars to the drop
                    if left > seq.buildup_bars:
                        c = "calm"                  # buildup only in the last bars before the drop
                    elif seq.part == "pause" and left < 0.5:
                        c = "pause"                 # no flash between the silence and the drop
                if c and c != seq.part:
                    out.append({"type": "part", "t": A.t, "from": seq.part, "to": c, "scenario": True})
                seq.drop_t = nd
            else:
                seq.drop_t = None
                if self.scenario_was_active and hy.part != seq.part:
                    out.append({"type": "part", "t": A.t, "from": seq.part, "to": hy.part})
            self.scenario_was_active = scen
            for e in out:
                seq.event(e)
                if e["type"] == "part":
                    log.info("part %s -> %s (%.0f BPM, %s)", e["from"], e["to"], A.bpm,
                             "scenario" if e.get("scenario") else f"AI drop {self.ai_drop:.2f}")
            return out

    # ------------------------------------------------------------------ rendering
    def show_time(self, now=None):
        if self.clock0 is None:
            return None
        return (time.monotonic() if now is None else now) - self.clock0

    def render_at(self, t):
        with self.lock:
            return self.seq.render(t)

    def render(self, now=None):
        """Frame for monotonic time ``now`` (preview / layout test take priority)."""
        now = time.monotonic() if now is None else now
        with self.lock:
            if self.layout_test is not None:
                if self.layout_test.active(now):
                    return self.layout_test.render(now)
                self.layout_test = None
            if self.preview is not None:
                if self.preview.active(now):
                    return self.preview.render(now)
                self.preview = None
            if self.clock0 is None:
                return np.zeros((self.geo.n, 3), np.uint8)
            frame = self.seq.render(now - self.clock0)
            sil = float(self.cfg["show"]["silence_off_s"])
            if sil > 0 and (self.last_sound is None or now - self.last_sound > sil):
                frame = frame * 0                  # long silence (e.g. TV off): go dark
            return frame

    def overlay_active(self, now=None):
        now = time.monotonic() if now is None else now
        return bool((self.preview and self.preview.active(now)) or (self.layout_test and self.layout_test.active(now)))

    def tick(self, now=None):
        """Render one frame, remember it and send it when the show (or a preview) is on."""
        now = time.monotonic() if now is None else now
        frame = self.render(now)
        self.last_frame = frame
        if self.cfg["show"]["enabled"] or self.overlay_active(now):
            self.outputs.send(frame, int(self.cfg["show"]["brightness"]))
        return frame

    def _light_loop(self):
        nxt = time.monotonic()
        while not self._stop.is_set():
            period = 1.0 / max(1.0, float(self.cfg["show"]["fps"]))
            nxt += period
            try:
                self.tick()
            except Exception:
                log.exception("render failed")
            delay = nxt - time.monotonic()
            if delay < -0.5:
                nxt = time.monotonic()
            elif delay > 0:
                self._stop.wait(delay)

    def _housekeeping_loop(self):
        last_power = 0.0
        while not self._stop.wait(2.0):
            try:
                self.match_scenario()
                if (self.cfg["show"]["enabled"] or self.overlay_active()) and time.monotonic() - last_power > 5:
                    last_power = time.monotonic()
                    self.outputs.power_on()
            except Exception:
                log.exception("housekeeping failed")

    def match_scenario(self):
        if self.tracker.d is None or not self.cfg["scenario"]["enabled"]:
            return False
        with self.lock:
            live, t = list(self.tracker.live), self.analyzer.t
        return self.tracker.match(t, self.wall_clock(), live)

    # ------------------------------------------------------------------ state
    def state(self) -> dict:
        with self.lock:
            tr = self.tracker
            synced = bool(self.cfg["scenario"]["enabled"] and tr.active(self.wall_clock()))
            pos = None
            if synced:
                pos = tr.song_time(self.analyzer.t)
            elif self.media_pos is not None:
                p, pu, playing = self.media_pos
                pos = p + (self.wall_clock() - pu if playing else 0.0)
            return {
                "enabled": bool(self.cfg["show"]["enabled"]),
                "part": self.seq.part,
                "bpm": round(float(self.seq.bpm), 1),
                "effect": self.preview.effect_id if self.preview else self.seq.current_effect,
                "palette": self.seq.palette,
                "character": self.seq.character,
                "audio_level": round(min(1.0, self.level), 3),
                "ai_drop": round(float(self.ai_drop), 3),
                "song": {"title": self.song["title"], "artist": self.song["artist"],
                         "source": "scenario" if synced else "live", "synced": synced,
                         "confidence": round(float(tr.confidence), 2),
                         "position": None if pos is None else round(float(pos), 1),
                         "status": self.song["status"]},
                "preview": self.preview.effect_id if self.preview else None,
                "layout_test": self.layout_test is not None,
                "audio": {"backend": getattr(self.audio, "running_backend", None),
                          "error": getattr(self.audio, "error", None)},
                "n_leds": self.geo.n,
                "version": __version__,
                "brightness": int(self.cfg["show"]["brightness"]),
            }

    def frame_b64(self) -> str:
        return base64.b64encode(np.ascontiguousarray(self.last_frame, np.uint8).tobytes()).decode()

    def geometry(self) -> dict:
        return self.geo.to_dict()

    # ------------------------------------------------------------------ control
    def _save(self):
        if self.config_path:
            try:
                cfgmod.save(self.cfg, self.config_path)
            except OSError as e:
                log.warning("saving config failed: %s", e)

    def set_enabled(self, on: bool):
        on = bool(on)
        was = self.cfg["show"]["enabled"]
        self.cfg["show"]["enabled"] = on
        self._save()
        if on and not was:
            threading.Thread(target=self.outputs.power_on, daemon=True).start()
        elif was and not on:
            threading.Thread(target=self.outputs.restore, daemon=True).start()
        log.info("show %s", "ON" if on else "OFF")

    def set_brightness(self, value: int):
        self.cfg["show"]["brightness"] = int(max(0, min(255, int(value))))
        self._save()

    def effects(self) -> list[dict]:
        dis = set(self.cfg["show"]["disabled_effects"])
        return [e.info(e.id not in dis) for e in EFFECTS.values()]

    def set_effect_enabled(self, eid: str, enabled: bool):
        if eid not in EFFECTS:
            raise KeyError(eid)
        dis = [x for x in self.cfg["show"]["disabled_effects"] if x != eid]
        if not enabled:
            dis.append(eid)
        self.cfg["show"]["disabled_effects"] = dis
        with self.lock:
            self.seq.configure(disabled=dis)
        self._save()
        return EFFECTS[eid].info(enabled)

    def start_preview(self, effect: str, seconds=10.0, bpm=128.0):
        seconds = float(max(1.0, min(120.0, float(seconds))))
        with self.lock:
            self.layout_test = None
            self.preview = PreviewDriver(self.geo, effect, seconds, float(bpm), time.monotonic(),
                                         palettes=self.cfg["show"]["palettes"])
        return seconds

    def stop_preview(self):
        with self.lock:
            self.preview = None
            self.layout_test = None

    def start_layout_test(self):
        with self.lock:
            self.preview = None
            self.layout_test = LayoutTest(self.geo, time.monotonic())
            return self.layout_test.seconds

    # ------------------------------------------------------------------ media player (from Home Assistant)
    def media(self, m: dict):
        state = (m.get("state") or "").lower()
        title = (m.get("title") or "").strip()
        artist = (m.get("artist") or "").strip()
        duration = m.get("duration")
        try:
            duration = float(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration = None
        if state in ("playing", "paused") and title:
            key = (title, artist, round(duration or 0))
            pos = m.get("position")
            pu = m.get("position_updated_at")
            pu = self.wall_clock() if pu is None else pu
            with self.lock:
                if key != self.song_key:
                    self.song_key = key
                    self.tracker.clear()
                    self.media_pos = None
                    self.song = {"title": title, "artist": artist, "status": "idle", "duration": duration}
                    self._fetch_gen += 1
                    if self.cfg["scenario"]["enabled"] and self.fetcher is not None:
                        gen = self._fetch_gen
                        threading.Thread(target=self._fetch, args=(gen, title, artist, duration,
                                                                   m.get("content_id") or ""),
                                         name="droplight-fetch", daemon=True).start()
                if pos is not None:
                    try:
                        self.media_pos = (float(pos), float(pu), state == "playing")
                        self.tracker.position(*self.media_pos)
                        st = self.tracker.song_time(self.analyzer.t)
                        ha = self.tracker.player_position(self.wall_clock())
                        if st is not None and ha is not None and abs(st - ha) > self.SEEK_S:
                            self.tracker.delta = None        # seek: search again around the new position
                    except (TypeError, ValueError):
                        pass
                elif self.media_pos is not None and self.media_pos[2] != (state == "playing"):
                    p, pu0, playing = self.media_pos          # pause / resume without a new position
                    p = p + (self.wall_clock() - pu0 if playing else 0.0)
                    self.media_pos = (p, self.wall_clock(), state == "playing")
                    self.tracker.position(*self.media_pos)
        else:
            with self.lock:
                self.song_key = None
                self._fetch_gen += 1
                self.tracker.clear()
                self.media_pos = None
                self.song = {"title": None, "artist": None, "status": "idle", "duration": None}

    def _fetch(self, gen, title, artist, duration, content_id):
        sc = self.cfg["scenario"]

        def status(s):
            with self.lock:
                if gen == self._fetch_gen:
                    self.song["status"] = s

        try:
            d = self.fetcher(title, artist, duration, content_id, sc["cache_dir"], sc["max_length_s"], status)
        except Exception as e:
            log.warning("scenario for %r failed: %s", title, e)
            status("error")
            return
        with self.lock:
            if gen != self._fetch_gen or not d:
                return
            self.tracker.set(d)
            if self.media_pos is not None:
                self.tracker.position(*self.media_pos)
            self.song["status"] = "ready"
        log.info("scenario loaded: %s", d.get("name"))

    # ------------------------------------------------------------------ configuration
    def get_config(self) -> dict:
        return copy.deepcopy(self.cfg)

    def apply_config(self, new: dict) -> list[str]:
        """Validate and apply a complete config without restarting the process. Returns errors (empty = ok)."""
        if not isinstance(new, dict):
            return ["config must be a JSON object"]
        merged = cfgmod.merge_defaults(new)
        errs = cfgmod.validate(merged)
        if errs:
            return errs
        old = self.cfg
        restart_audio = merged["audio"] != old["audio"]
        with self.lock:
            self.cfg = merged
            if merged["outputs"] != old["outputs"] or merged["layout"] != old["layout"]:
                self.geo = geomod.from_config(merged)
                self.seq.set_geometry(self.geo)
                self.preview = None
                self.layout_test = None
                self.last_frame = np.zeros((self.geo.n, 3), np.uint8)
                if merged["outputs"] != old["outputs"]:
                    old_out = self.outputs
                    self.outputs = OutputManager(merged["outputs"])
                    old_out.close()
            s = merged["show"]
            self.seq.configure(rotate_bars=s["rotate_bars"], buildup_bars=s["buildup_bars"],
                               disabled=s["disabled_effects"], palettes=s["palettes"])
            if not merged["scenario"]["enabled"]:
                self.tracker.clear()
                self.song["status"] = "idle"
        if s["enabled"] != old["show"]["enabled"]:
            threading.Thread(target=self.outputs.power_on if s["enabled"] else self.outputs.restore,
                             daemon=True).start()
        if restart_audio and self.audio is not None:
            self.audio.stop()
            self._start_audio()
        self._save()
        return []


__all__ = ["Engine", "GROUPS", "PALETTES"]
