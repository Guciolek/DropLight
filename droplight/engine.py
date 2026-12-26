"""Engine: audio -> analysis (+ AI model, + song scenario) -> sequencer -> outputs.

Threads:
- audio thread (droplight.audio) calls :meth:`Engine.feed` for every 512-sample block,
- light thread renders frames at ``show.fps`` and sends them to the outputs,
- housekeeping thread: scenario matching every 2 s, keeping WLED devices / lamps powered while the show runs,
  learning collector bookkeeping (saving runs in its own thread),
- scenario fetch threads (one per new song, started by :meth:`Engine.media`),
- Spotify poller (when an account is connected) and recognition threads (when enabled).

Now-playing info comes from ``POST /api/media`` (Home Assistant integration or any client), the Spotify Web API
(:mod:`droplight.sources.spotify`) or recognition by sound (:mod:`droplight.sources.recognition`); all of them go
through :meth:`Engine.media`.

Tests can drive the engine without any threads: call :meth:`feed` with audio blocks and
:meth:`render_at` with show-clock times.
"""
from __future__ import annotations

import base64
from collections import deque
import copy
import inspect
import itertools
import json
import logging
import os
import threading
import time

import numpy as np

from . import __version__
from . import config as cfgmod
from . import geometry as geomod
from .analysis import Analyzer
from .effects import EFFECTS, GROUPS, PALETTES
from .guard import ScenarioGuard
from .hybrid import Hybrid
from .lamps import LampManager, to_hex
from .layers import VERSION as LAYERS_VERSION
from .learning import Collector
from .model_store import RETRY_S, ModelError, ModelStore
from .outputs import OutputManager
from .runtime import FrameClock, Timing, freeze_once, release_memory
from .analysis import SR
from .scenario import ScenarioTracker
from .sequencer import LayoutTest, PreviewDriver, Sequencer
from .sources.recognition import RecognitionManager
from .sources.resolver import fetch as scenario_fetch
from .sources.spotify import SpotifyClient, SpotifyError

log = logging.getLogger("droplight")


class Engine:
    SEEK_S = 4.0       # player position this far from the locked song time = seek -> re-match
    # how the current song was identified -> source class (a "stopped" message only clears its own class)
    SOURCE_CLASS = {"home_assistant": "player", "api": "player", "spotify": "spotify", "recognition": "recognition"}

    def __init__(self, cfg=None, config_path=None, model_path=None, fetcher=scenario_fetch, seed=None,
                 use_model=True, spotify_http=None, recognizers=None):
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
        self.tracker = ScenarioTracker(lock=self.lock)
        self.guard = ScenarioGuard(self.cfg["scenario"].get("min_confidence", 0.55))
        self.scen_used = False
        self.events = deque(maxlen=200)       # recent part changes (for marks from the phone)
        self.model = None
        self.use_model = use_model
        self.model_store = ModelStore()
        if use_model:
            self.model = self.model_store.load(model_path or self.cfg.get("model_path"))
        self.outputs = OutputManager(self.cfg["outputs"])
        self.lamps = LampManager(self.cfg["lamps"])
        self.last_lamps = [(0, 0, 0)] * len(self.lamps)
        self.learning = Collector(self.cfg["learning"], mel_fb=getattr(self.model, "fb", None))
        if self.model is not None:
            self.model.mel_listeners.append(self._mel_frame)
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
        self.song = {"title": None, "artist": None, "status": "idle", "duration": None, "match": None}
        self.media_pos = None
        self.song_source = None          # home_assistant | api | spotify | recognition
        self.last_player_info = None     # unix time of the last "playing" info from HA / API / Spotify
        self.ready_since = None
        self._fetch_gen = 0
        self.layer_job = None
        self.layers_progress = None
        self._layer_run_lock = threading.Lock()
        self.layer_history = deque(maxlen=12)     # finished / failed splits for the Dev tab
        from .layers import available as _layers_available
        self._layers_ok = _layers_available()   # PyTorch + Demucs installed (optional)
        from .parts_model import available as _parts_available
        self._parts_ok = _parts_available()     # PyTorch installed (the parts model file is checked per song)
        self.parts_last = None                  # last parts model result (Dev tab)
        self.wall_clock = time.time      # unix clock (overridable in tests / offline runs)
        self._spotify_http = spotify_http
        self.spotify = None
        self._make_spotify()
        self.recognition = RecognitionManager(SR, clock=lambda: self.wall_clock(), recognizers=recognizers)
        self.recognition.configure(self.cfg["recognition"])
        self.timing = Timing()
        self._config_lock = threading.Lock()
        self._backfill_done = {}         # song id -> (file time, parts model version): nothing left to do
        self._stop = threading.Event()
        self._threads = []

    def _use_model(self, m):
        """Put a freshly loaded model into the audio path (also while the show plays)."""
        with self.lock:
            m.mel_listeners.append(self._mel_frame)
            self.model = m

    def update_model(self) -> bool:
        """Panel button: check GitHub for a newer model in the background. False = your own model file is in use."""
        if self.cfg.get("model_path"):
            return False
        threading.Thread(target=self._download_model, name="droplight-model", daemon=True).start()
        return True

    def _download_model(self) -> bool:
        try:
            if self.model_store.download():
                m = self.model_store.load(self.cfg.get("model_path"))
                if m is not None:
                    self._use_model(m)
        except ModelError:                      # logged and kept in the status for the panel
            pass
        return self.model is not None

    def _model_loop(self):
        """No working model at all: fetch one without asking, again and again until it works (offline start)."""
        for wait in itertools.chain((0,), RETRY_S, itertools.repeat(RETRY_S[-1])):
            if self._stop.wait(wait) or self.model is not None or self._download_model():
                return

    def _mel_frame(self, mel):
        """Every log-mel frame of the live model (22 050 Hz, hop 512) -> learning collector."""
        self.learning.mel_frame(mel, self.analyzer.t)

    # ------------------------------------------------------------------ lifecycle
    def start(self, audio=True, lights=True, housekeeping=True):
        self._stop.clear()
        if audio:
            self._start_audio()
        if lights:
            self._spawn(self._light_loop, "droplight-lights")
        if housekeeping:
            self._spawn(self._housekeeping_loop, "droplight-house")
            self._spawn(self._spotify_loop, "droplight-spotify")
            if self.use_model and self.model is None:
                self._spawn(self._model_loop, "droplight-model")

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
        self.learning.flush(self.wall_clock())
        if self.cfg["show"]["enabled"]:
            self.outputs.restore()
            self.lamps.restore()
        self.outputs.close()
        self.lamps.close()

    # ------------------------------------------------------------------ audio path
    def feed(self, block):
        """Process one HOP-sample float32 block (called from the audio thread or tests)."""
        t0 = time.monotonic()
        try:
            return self._feed(block)
        finally:
            self.timing.audio_block(time.monotonic() - t0)

    def _feed(self, block):
        block = np.asarray(block, np.float32)
        self.recognition.push(block)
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
            scen = bool(self.cfg["scenario"]["enabled"]) and tr.active(self.wall_clock())
            was_reason = self.guard.reason
            scen = self.guard.allowed(tr, A.t, scen)
            for e in events:
                if e["type"] == "part":
                    h = hy.heuristic_event(e)
                    if h and not scen:
                        out.append(h)
                else:
                    if self.model is not None:
                        self.model.beat()
                    out.append(e)
            if self.model is None and self.learning.enabled:
                self.learning.audio_block(block, A.t)       # own mel pipeline when there is no live model
            if self.model is not None:
                r = self.model.block(block)
                if r:
                    self.ai_drop = r["drop"]
                    h = hy.model_result(r["drop"], A.t)
                    if h and not scen:
                        out.append(h)
            if scen:
                c = tr.part(A.t)
                verse = c == "verse"
                if verse:
                    c = "groove"                    # sung verse over the full beat: the calmer beat look
                if c == "calm" and hy.h_part in ("groove", "drop"):
                    c = "groove"                    # the beat plays, but it is not the drop yet
                nd = tr.next_drop(A.t)
                if c == "buildup" and nd is not None:
                    left = (nd - A.t) / (4 * 60.0 / max(60.0, A.bpm or 140))   # bars to the drop
                    if left > seq.buildup_bars:
                        c = "calm"                  # buildup only in the last bars before the drop
                    elif seq.part == "pause" and left < 0.5:
                        c = "pause"                 # no flash between the silence and the drop
                bar_s = 4 * 60.0 / max(60.0, A.bpm or 140)
                ov = self.guard.check(A.t, tr.part(A.t), hy.part, float(self.ai_drop), hy.has_model, bar_s,
                                      self._scen_part_t(tr, A.t))
                if ov:
                    c, nd = ov, None
                if self.guard.reason == "disagrees":      # scenario dropped just now: live listening takes over
                    scen = False
                    seq.drop_t = None
                    if hy.part != seq.part:
                        out.append({"type": "part", "t": A.t, "from": seq.part, "to": hy.part})
                else:
                    if c and c != seq.part:
                        out.append({"type": "part", "t": A.t, "from": seq.part, "to": c,
                                    "scenario": not ov, "live_veto": bool(ov), "verse": verse and not ov})
                    seq.drop_t = nd
            else:
                seq.drop_t = None
                if self.scenario_was_active and hy.part != seq.part:
                    out.append({"type": "part", "t": A.t, "from": seq.part, "to": hy.part})
            self.scenario_was_active = scen
            self.scen_used = scen
            if self.guard.reason != was_reason and self.guard.reason and tr.d is not None:
                log.info("scenario not used (%s, sync %.2f): listening only", self.guard.reason, self.guard.conf)
            for e in out:
                seq.event(e)
                if e["type"] == "part":
                    src = (("scenario, verse" if e.get("verse") else "scenario") if e.get("scenario") else
                           "live veto" if e.get("live_veto") else f"AI drop {self.ai_drop:.2f}")
                    self.events.append((time.time(), e["from"], e["to"], src))
                    log.info("part %s -> %s (%.0f BPM, %s)", e["from"], e["to"], A.bpm, src)
            return out

    def mark(self, note: str = "") -> dict:
        """"Something looks wrong right now": saves a snapshot (song, position, parts heard vs scripted, sync,
        recent part changes) to ``marks.jsonl`` next to the learning folder, for later tuning. No audio is saved."""
        import json
        st = self.state()
        with self.lock:
            tr, now = self.tracker, time.time()
            snap = {
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": str(note)[:300],
                "song": st["song"], "part": st["part"], "effect": st["effect"], "bpm": st["bpm"],
                "ai_drop": st["ai_drop"], "live_part": self.hybrid.part,
                "scenario_part": tr.part(self.analyzer.t) if tr.active(self.wall_clock()) else None,
                "guard": {"sync": round(self.guard.conf, 3), "reason": self.guard.reason,
                          "override": self.guard.override},
                "recent": [{"ago_s": round(now - ts, 1), "from": a, "to": b, "by": src}
                           for ts, a, b, src in self.events if now - ts <= 90],
            }
        base = os.path.dirname(os.path.expanduser(self.cfg["learning"]["dir"]).rstrip("/")) or "."
        path = os.path.join(base, "marks.jsonl")
        try:
            os.makedirs(base, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(snap, ensure_ascii=False) + "\n")
        except OSError as e:
            log.warning("mark not saved: %s", e)
            snap["error"] = str(e)
        log.info("mark: %s @ %s (%s)", st["song"].get("title"), st["song"].get("position"), snap["note"] or "-")
        return snap

    @staticmethod
    def _scen_part_t(tr, t_engine):
        """Engine time at which the current scenario part started."""
        tu = tr.song_time(t_engine)
        last = None
        for tz, _ in getattr(tr, "show_changes", tr.changes):
            if tz > tu:
                break
            last = tz
        return t_engine if last is None else last - tr.delta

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
        return self.render_full(now)[0]

    def render_full(self, now=None):
        """(frame, lamp colours) for monotonic time ``now`` (preview / layout test take priority)."""
        now = time.monotonic() if now is None else now
        lc = self.cfg["lamps"]
        off = [(0, 0, 0)] * len(lc)
        with self.lock:
            if self.layout_test is not None:
                if self.layout_test.active(now):
                    return self.layout_test.render(now), self.layout_test.lamp_colors(now, lc)
                self.layout_test = None
            if self.preview is not None:
                if self.preview.active(now):
                    return self.preview.render(now), self.preview.lamp_colors(now, lc)
                self.preview = None
            if self.clock0 is None:
                return np.zeros((self.geo.n, 3), np.uint8), off
            t = now - self.clock0
            frame = self.seq.render(t)
            lamps = self.seq.lamp_colors(t, lc)
            sil = float(self.cfg["show"]["silence_off_s"])
            if sil > 0 and (self.last_sound is None or now - self.last_sound > sil):
                frame = frame * 0                  # long silence (e.g. TV off): go dark
                lamps = off
            return frame, lamps

    def overlay_active(self, now=None):
        now = time.monotonic() if now is None else now
        return bool((self.preview and self.preview.active(now)) or (self.layout_test and self.layout_test.active(now)))

    def tick(self, now=None):
        """Render one frame, remember it and send it when the show (or a preview) is on."""
        now = time.monotonic() if now is None else now
        frame, lamps = self.render_full(now)
        self.last_frame = frame
        self.last_lamps = lamps
        if self.cfg["show"]["enabled"] or self.overlay_active(now):
            bri = int(self.cfg["show"]["brightness"])
            self.outputs.send(frame, bri)
            self.lamps.send(lamps, bri)
        return frame

    def _light_loop(self):
        clock = FrameClock(time.monotonic())
        last_error = None
        while not self._stop.is_set():
            period = 1.0 / max(1.0, float(self.cfg["show"]["fps"]))
            t0 = time.monotonic()
            try:
                self.tick()
            except Exception:
                if last_error is None or t0 - last_error > 30:      # not 40 tracebacks per second
                    last_error = t0
                    log.exception("render failed")
            now = time.monotonic()
            self.timing.frame(t0, now)
            delay = clock.delay(now, period)
            if delay > 0:
                self._stop.wait(delay)

    def _housekeeping_loop(self):
        self._last_power = 0.0
        while not self._stop.wait(2.0):
            for step in (self.check_audio, self.match_scenario, self.check_recognition, self.check_learning,
                         self.check_layers_backfill, self.check_power):
                try:                            # one failing step must not stop the others
                    step()
                except Exception:
                    log.exception("housekeeping failed (%s)", step.__name__)

    def check_audio(self):
        if self.audio is not None:
            self.audio.check()

    def check_power(self):
        if (self.cfg["show"]["enabled"] or self.overlay_active()) and time.monotonic() - self._last_power > 5:
            self._last_power = time.monotonic()
            self.outputs.power_on()
            self.lamps.power_on()

    def match_scenario(self):
        if self.tracker.d is None or not self.cfg["scenario"]["enabled"]:
            return False
        with self.lock:
            live, t = list(self.tracker.live), self.analyzer.t
        return self.tracker.match(t, self.wall_clock(), live)

    # ------------------------------------------------------------------ learning from what plays
    def check_learning(self):
        """Housekeeping: tell the collector whether the song scenario is synced (see droplight.learning)."""
        if not self.learning.enabled:
            return None
        now = self.wall_clock()
        with self.lock:
            tr = self.tracker
            synced = bool(self.cfg["scenario"]["enabled"] and tr.d is not None and tr.active(now))
            info = None
            if synced:
                info = {"scenario": tr.d, "delta": float(tr.delta), "confidence": float(tr.confidence),
                        "title": self.song["title"], "artist": self.song["artist"], "match": self.song.get("match"),
                        "cache_dir": self.cfg["scenario"]["cache_dir"]}
            t = self.analyzer.t
        return self.learning.update(t, now, info)

    # ------------------------------------------------------------------ recognition by sound
    def check_recognition(self):
        """Housekeeping: start a recognition when nothing tells us what plays (see RecognitionManager.due)."""
        rm = self.recognition
        if not rm.enabled or rm.busy:
            return False
        now = self.wall_clock()
        with self.lock:
            synced = bool(self.cfg["scenario"]["enabled"] and self.tracker.active(now))
            ctx = dict(last_player_info=self.last_player_info, song_by_recognition=self.song_source == "recognition"
                       and self.song["title"] is not None, has_song=self.song["title"] is not None, synced=synced,
                       ready_since=self.ready_since,
                       sound_recent=self.last_sound is not None and time.monotonic() - self.last_sound < 3.0)
        if not rm.due(now, **ctx):
            return False
        rm.busy = True
        threading.Thread(target=self._recognize, name="droplight-recognize", daemon=True).start()
        return True

    def _recognize(self):
        try:
            m = self.recognition.run()
            if m:
                self.apply_recognition(m)
        except Exception:
            log.exception("recognition failed")
        finally:
            self.recognition.busy = False

    def apply_recognition(self, m):
        with self.lock:
            if self.last_player_info is not None and self.wall_clock() - self.last_player_info < \
                    float(self.cfg["recognition"]["idle_s"]):
                return                      # a player started reporting meanwhile: it wins
        self.media(m)

    # ------------------------------------------------------------------ Spotify
    def _token_path(self):
        base = os.path.dirname(os.path.abspath(self.config_path)) if self.config_path else \
            os.path.dirname(str(cfgmod.DEFAULT_CONFIG_PATH))
        return os.path.join(base, "spotify_token.json")

    def _make_spotify(self):
        cid = self.cfg["spotify"]["client_id"]
        if self.spotify is not None and self.spotify.client_id == cid.strip():
            return self.spotify
        kw = {"http": self._spotify_http} if self._spotify_http else {}
        self.spotify = SpotifyClient(cid, self._token_path(), clock=lambda: self.wall_clock(), **kw)
        return self.spotify

    def spotify_auth_url(self, client_id=None):
        if client_id is not None and client_id.strip() != self.cfg["spotify"]["client_id"]:
            self.cfg["spotify"]["client_id"] = client_id.strip()
            self._save()
        return self._make_spotify().auth_url()

    def spotify_callback(self, url):
        return self._make_spotify().callback(url)

    def spotify_status(self):
        st = self._make_spotify().status()
        st["client_id"] = self.cfg["spotify"]["client_id"]
        return st

    def spotify_disconnect(self):
        sp = self._make_spotify()
        sp.disconnect()
        self.media({"state": "idle", "source": "spotify"})
        return self.spotify_status()

    def poll_spotify(self):
        """One poll of the Spotify now-playing endpoint (called every spotify.poll_s by the poller thread)."""
        sp = self.spotify
        if sp is None or not sp.connected or not sp.client_id:
            return None
        m = sp.currently_playing()
        if m is not None:
            self.media(m)
        return m

    def _spotify_loop(self):
        delay = 1.0
        while not self._stop.wait(delay):
            delay = float(self.cfg["spotify"]["poll_s"])
            try:
                self.poll_spotify()
            except SpotifyError as e:
                log.warning("Spotify: %s", e)
                if self.spotify is not None:
                    self.spotify.last_error = str(e)
                delay = 30.0
            except Exception as e:                       # network errors: try again later
                log.info("Spotify poll failed: %s", e)
                if self.spotify is not None:
                    self.spotify.last_error = str(e)
                delay = 15.0

    # ------------------------------------------------------------------ state
    def state(self) -> dict:
        learning = self.learning.status()       # reads the learning folder: never under the engine lock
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
                         "source": "scenario" if (synced and self.scen_used) else "live", "synced": synced,
                         "scenario_off": self.guard.reason if synced else None,
                         "confidence": round(float(tr.confidence), 2),
                         "position": None if pos is None else round(float(pos), 1),
                         "status": self.song["status"],
                         "layers": self.layers_progress,
                         "match": self.song.get("match"),
                         "identified_by": self.song_source if self.song["title"] else None},
                "sources": {"spotify": bool(self.spotify and self.spotify.connected),
                            "recognition": self.recognition.enabled,
                            "listening": bool(self.recognition.busy)},
                "preview": self.preview.effect_id if self.preview else None,
                "layout_test": self.layout_test is not None,
                "audio": {"backend": getattr(self.audio, "running_backend", None),
                          "error": getattr(self.audio, "error", None)},
                "n_leds": self.geo.n,
                "lamps": len(self.cfg["lamps"]),
                "learning": learning,
                "model": self.model_store.status(),
                "version": __version__,
                "brightness": int(self.cfg["show"]["brightness"]),
            }

    def frame_b64(self) -> str:
        return base64.b64encode(np.ascontiguousarray(self.last_frame, np.uint8).tobytes()).decode()

    def lamps_hex(self) -> list[str]:
        cols = list(self.last_lamps)
        n = len(self.cfg["lamps"])
        cols = (cols + [(0, 0, 0)] * n)[:n]
        return [to_hex(c) for c in cols]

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
        if on == was:                           # e.g. an automation that repeats the current state every minute
            return
        self.cfg["show"]["enabled"] = on
        self._save()
        threading.Thread(target=self._power_on_all if on else self._restore_all, daemon=True).start()
        log.info("show %s", "ON" if on else "OFF")

    def _power_on_all(self):
        self.outputs.power_on()
        self.lamps.power_on()

    def _restore_all(self):
        self.outputs.restore()
        self.lamps.restore()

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
            self.layout_test = LayoutTest(self.geo, time.monotonic(), n_lamps=len(self.cfg["lamps"]))
            return self.layout_test.seconds

    # ------------------------------------------------------------------ now playing (HA / API / Spotify / recognition)
    def media(self, m: dict):
        """Now-playing info. Fields: title, artist, duration, position, position_updated_at, state, content_id,
        url (local path / file:// / http(s) stream / YouTube / SoundCloud), isrc, source."""
        state = (m.get("state") or "").lower()
        title = (m.get("title") or "").strip()
        artist = (m.get("artist") or "").strip()
        source = m.get("source") or ("home_assistant" if m.get("entity_id") else "api")
        if source not in self.SOURCE_CLASS:
            source = "api"
        cls = self.SOURCE_CLASS[source]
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
                if cls != "recognition":
                    self.last_player_info = self.wall_clock()
                same = key == self.song_key
                if not same and cls == "recognition" and self.song["title"] and \
                        title.casefold() == self.song["title"].casefold() and \
                        artist.casefold() == (self.song["artist"] or "").casefold():
                    same = True                       # recognised again (duration unknown): same song
                if not same:
                    self.song_key = key
                    self.song_source = source
                    self.tracker.clear()
                    self.media_pos = None
                    self.ready_since = None
                    self.song = {"title": title, "artist": artist, "status": "idle", "duration": duration,
                                 "match": None}
                    self._fetch_gen += 1
                    self._cancel_layers()
                    if self.cfg["scenario"]["enabled"] and self.fetcher is not None:
                        gen = self._fetch_gen
                        threading.Thread(target=self._fetch, args=(gen, title, artist, duration,
                                                                   m.get("content_id") or ""),
                                         kwargs={"url": m.get("url") or "", "isrc": m.get("isrc") or ""},
                                         name="droplight-fetch", daemon=True).start()
                synced_now = self.tracker.active(self.wall_clock())
                if pos is not None and not (cls == "recognition" and synced_now):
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
                if self.song_key is None and self.song["title"] is None:
                    return                  # nothing was playing: a repeated "idle" must not cancel the backfill
                cur = self.SOURCE_CLASS.get(self.song_source) if self.song["title"] else None
                if cur is not None and cur != cls:
                    return                  # e.g. Spotify idle must not stop a song reported by Home Assistant
                self.song_key = None
                self.song_source = None
                self._fetch_gen += 1
                self._cancel_layers()
                self.tracker.clear()
                self.media_pos = None
                self.ready_since = None
                self.song = {"title": None, "artist": None, "status": "idle", "duration": None, "match": None}

    def _call_fetcher(self, title, artist, duration, content_id, status, url="", isrc=""):
        sc = self.cfg["scenario"]
        args = (title, artist, duration, content_id, sc["cache_dir"], sc["max_length_s"], status)
        try:
            params = inspect.signature(self.fetcher).parameters
            extended = "sc_cfg" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            extended = False
        if extended:
            sc_cfg = copy.deepcopy(sc)
            if self.learning.enabled:
                sc_cfg["keep_features"] = True     # keep the original track's log-mel for learning
            if self._layers_wanted():
                sc_cfg["keep_audio"] = True        # the layer split needs the track (deleted after it)
            return self.fetcher(*args, url=url, isrc=isrc, sc_cfg=sc_cfg)
        return self.fetcher(*args)                   # simple fetchers (tests, custom integrations)

    def _fetch(self, gen, title, artist, duration, content_id, url="", isrc=""):
        def status(s):
            with self.lock:
                if gen == self._fetch_gen:
                    self.song["status"] = s

        try:
            d = self._call_fetcher(title, artist, duration, content_id, status, url, isrc)
        except Exception as e:
            log.warning("scenario for %r failed: %s", title, e)
            status("error")
            return
        finally:
            freeze_once("song analysis")            # librosa, yt-dlp ... stay loaded from now on
        with self.lock:
            if gen != self._fetch_gen or not d:
                return
            try:
                self.tracker.set(d)
            except Exception as e:                   # a broken / truncated cached scenario
                log.warning("scenario for %r is invalid: %s", title, e)
                self.tracker.clear()
                self.song["status"] = "error"
                return
            if self.media_pos is not None:
                self.tracker.position(*self.media_pos)
            self.song["status"] = "ready"
            self.song["match"] = d.get("match")
            self.ready_since = self.wall_clock()
        log.info("scenario loaded: %s", d.get("name"))
        if self._layers_wanted() and d.get("layers_v") != LAYERS_VERSION:
            threading.Thread(target=self._run_layers, args=(gen, d), name="droplight-layers", daemon=True).start()
        else:
            self._drop_audio(d)
            if self._parts_wanted() and d.get("layers_v") == LAYERS_VERSION:
                if d.get("verse_v") != self._parts_version():
                    threading.Thread(target=self._apply_parts, args=(d, d.get("id"), gen), name="droplight-parts",
                                     daemon=True).start()

    # ------------------------------------------------------------------ parts model (verse inside loud parts)
    def _parts_wanted(self):
        pm = self.cfg.get("parts_model") or {}
        return bool(pm.get("enabled") and self._parts_ok)

    def _parts_version(self):
        from .parts_model import model_version
        return model_version(self.cfg["parts_model"]["path"])

    def _backfill_parts(self, d, sid):
        if not self._apply_parts(d, sid, None):
            self.__dict__.setdefault("_backfill_failed", set()).add(sid)

    def _apply_parts(self, d, sid, gen=None, stems=None, parts=None):
        """Mark verse beats with the parts model (from the song's stems) and store them in the scenario cache.
        gen: the fetch generation of the playing song (None = backfill, the tracker is not touched). Never raises;
        returns True when the marks were computed."""
        from . import parts_model
        from .scenario import Cache
        pm = self.cfg["parts_model"]
        name = d.get("name")
        t0 = time.time()
        try:
            cache = Cache(self.cfg["scenario"]["cache_dir"])
            if stems is None:
                p = cache.dir / f"{sid}.stems.npz" if sid else None
                if p is None or not p.exists():
                    return False
                with np.load(p) as z:
                    stems = {k: z[k] for k in z.files}
            if parts is None:
                parts = ((cache.load(sid) if sid else None) or d).get("parts")
            if parts is None or len(parts) != len(stems["beats"]):
                log.info("parts model: %s skipped (beats do not match the stems)", name)
                return False
            verse, ver, P = parts_model.song_verse(stems, parts, pm["path"], float(pm["verse_threshold"]))
        except Exception as e:
            log.warning("parts model for %r failed: %s", name, e)
            self.parts_last = {"name": name, "time": time.strftime("%H:%M:%S"), "error": str(e)[:160]}
            return False
        live = False
        with self.lock:
            if gen is not None and gen == self._fetch_gen and self.tracker.d is not None:
                live = self.tracker.update_verse(verse)
        if sid:
            try:
                cur = cache.load(sid)
                if cur is not None and len(cur.get("parts") or []) == len(verse):
                    cur.update(verse=verse, verse_v=ver)
                    cache.save(sid, cur)
            except Exception as e:
                log.info("parts model: saving %s failed: %s", sid, e)
        n = int(sum(verse))
        self.parts_last = {"name": name, "time": time.strftime("%H:%M:%S"), "verse_beats": n, "beats": len(verse),
                           "bars_verse": int((P.argmax(1) == parts_model.VERSE).sum()) if len(P) else 0,
                           "bars": int(len(P)), "model": ver, "live": live,
                           "seconds": round(time.time() - t0, 2)}
        log.info("parts model: %s, verse on %d of %d beats (%.1f s)", name, n, len(verse), time.time() - t0)
        return True

    # ------------------------------------------------------------------ layers (drums / bass / vocals / other)
    BACKFILL_IDLE_S = 120.0

    def check_layers_backfill(self):
        """While nothing plays, split songs that are already in the scenario cache but have no layers yet
        (one at a time, lowest priority; stops as soon as a song starts)."""
        now = time.monotonic()
        job = self.layer_job
        if job is not None:
            if job.kind == "backfill" and self.last_sound is not None and now - self.last_sound < 3.0:
                job.cancel()                        # music without song info started: leave the CPU to the lights
            return
        if now - getattr(self, "_backfill_last", 0.0) < 30 or not self._layers_wanted():
            return
        self._backfill_last = now
        with self.lock:
            busy = bool(self.song["title"]) or (self.last_sound is not None and now - self.last_sound < self.BACKFILL_IDLE_S)
        if busy:
            return
        from .scenario import Cache
        cache = Cache(self.cfg["scenario"]["cache_dir"])
        failed = self.__dict__.setdefault("_backfill_failed", set())
        try:
            files = sorted(cache.dir.glob("*.json"), key=lambda p: -p.stat().st_mtime)
        except OSError:
            return
        for p in files:
            if p.stem == "index" or p.stem in failed:
                continue
            try:
                done = (p.stat().st_mtime_ns, self._parts_version() if self._parts_wanted() else None)
                if self._backfill_done.get(p.stem) == done:
                    continue                        # checked before and unchanged: do not parse it again
                d = json.loads(p.read_text())
            except Exception:
                continue
            if d.get("layers_v") == LAYERS_VERSION or "beats" not in d:
                if (d.get("layers_v") == LAYERS_VERSION and self._parts_wanted()
                        and d.get("verse_v") != self._parts_version()
                        and (cache.dir / f"{p.stem}.stems.npz").exists()):
                    d.setdefault("id", p.stem)        # cheap (about a second): verse marks from the cached stems
                    threading.Thread(target=self._backfill_parts, args=(d, p.stem), name="droplight-parts",
                                     daemon=True).start()
                    return
                self._backfill_done[p.stem] = done
                continue
            d.setdefault("id", p.stem)
            threading.Thread(target=self._backfill_one, args=(d, p.stem), name="droplight-layers-backfill",
                             daemon=True).start()
            return

    def _backfill_one(self, d, sid):
        import tempfile
        from . import layers as layersmod
        from .scenario import Cache
        from .sources.resolver import audio_for
        if not self._layer_run_lock.acquire(blocking=False):
            return
        cache = Cache(self.cfg["scenario"]["cache_dir"])
        try:
            with tempfile.TemporaryDirectory() as td:
                audio = audio_for(d, self.cfg["scenario"], td)

                def done(L, parts):
                    cur = cache.load(sid) or d
                    if len(cur.get("parts") or []) != len(parts):
                        return
                    cur.update(parts_v1=cur.get("parts_v1", list(cur.get("parts") or [])),
                               parts=[int(x) for x in parts], layers=L, layers_v=LAYERS_VERSION)
                    cache.save(sid, cur)

                job = layersmod.LayerJob(audio, d, threads=self.cfg["layers"]["threads"],
                                         cache_path=str(cache.dir / f"{sid}.stems.npz"), on_done=done)
                job.kind = "backfill"
                self.layer_job = job
                if job.run() is None:
                    self._layer_done(d.get("name"), "backfill", job, "cancelled")
                    return                              # cancelled: a song started, try again later
                self._layer_done(d.get("name"), "backfill", job, "done")
                if self._parts_wanted():
                    self._apply_parts(d, sid, None, stems=getattr(job, "stems", None))
            log.info("layers backfill: %s done", d.get("name"))
        except Exception as e:
            self._backfill_failed.add(sid)
            log.info("layers backfill: %s failed: %s", d.get("name") or sid, e)
            self._layer_done(d.get("name") or sid, "backfill", None, "error: " + str(e)[:120])
        finally:
            self.layer_job = job = None
            release_memory()
            self._layer_run_lock.release()

    def _layer_done(self, name, kind, job, result):
        self.layer_history.appendleft({"name": name, "kind": kind, "result": result,
                                       "time": time.strftime("%H:%M:%S"),
                                       "seconds": round(time.time() - job.started, 1) if job else None})

    def dev_state(self) -> dict:
        """Dev tab: layer split status (current job, recent jobs, cache coverage), layers of the playing beat and
        the label log size."""
        from .scenario import Cache
        job = self.layer_job
        cache = Cache(self.cfg["scenario"]["cache_dir"])
        total = with_layers = 0
        now = time.monotonic()
        cached = getattr(self, "_dev_cache_count", None)
        if cached is None or now - cached[0] > 20:
            try:
                for p in cache.dir.glob("*.json"):
                    if p.stem == "index":
                        continue
                    total += 1
                    try:
                        if '"layers_v"' in p.read_text():
                            with_layers += 1
                    except OSError:
                        pass
            except OSError:
                pass
            self._dev_cache_count = (now, total, with_layers)
        else:
            total, with_layers = cached[1], cached[2]
        with self.lock:
            tr = self.tracker
            synced = tr.d is not None and tr.active(self.wall_clock())
            beat_layers = tr.layers_at(self.analyzer.t) if synced else None
            song_has_layers = bool(tr.d and tr.d.get("layers"))
        return {
            "layers": {
                "available": bool(self._layers_ok), "enabled": bool(self.cfg["layers"]["enabled"]),
                "threads": self.cfg["layers"]["threads"],
                "job": None if job is None else {
                    "name": job.d.get("name"), "kind": job.kind, "progress": round(job.progress, 2),
                    "chunks": job.chunks, "seconds": round(time.time() - job.started, 1)},
                "history": list(self.layer_history),
                "cache": {"songs": total, "with_layers": with_layers},
                "song": {"has_layers": song_has_layers, "progress": self.layers_progress},
                "now": beat_layers,
            },
            "parts_model": {"available": bool(self._parts_ok), "enabled": self._parts_wanted(),
                            "model": self._parts_version() if self._parts_wanted() else None,
                            "last": self.parts_last},
            "labels": self._label_count(),
            "timing": self.timing.summary(),
        }

    DEV_LABELS = ("verse", "chorus", "buildup", "drop", "calm", "undo")

    def share_package(self, only_new: bool = True):
        """Anonymous learning package (ZIP bytes, info) for the user to send to the DropLight author; see
        :meth:`droplight.learning.Collector.export_package`."""
        from . import __version__
        return self.learning.export_package(only_new=only_new, labels_path=self._labels_path(), version=__version__)

    def _labels_path(self):
        base = os.path.dirname(os.path.expanduser(self.cfg["learning"]["dir"]).rstrip("/")) or "."
        return os.path.join(base, "labels.jsonl")

    def _label_count(self):
        try:
            with open(self._labels_path(), encoding="utf-8") as f:
                return sum(1 for _ in f)
        except OSError:
            return 0

    def dev_label(self, part: str) -> dict:
        """Dev buttons: the user says what part plays right now. Only RECORDED (``labels.jsonl``) for training and
        evaluation: song, song position, the pressed part and what the show / scenario / live listening thought.
        Never changes the scenario or the show (a press is not exactly on the section start; the boundary is found
        later from the audio around it). part == "undo" records that the previous press was a mistake."""
        if part not in self.DEV_LABELS:
            return {"ok": False, "error": "unknown_part"}
        st = self.state()
        with self.lock:
            tr = self.tracker
            synced = tr.d is not None and tr.active(self.wall_clock())
            song_t = tr.song_time(self.analyzer.t) if synced else None
            if song_t is None and self.media_pos is not None:
                p, pu, playing = self.media_pos
                song_t = p + (self.wall_clock() - pu if playing else 0.0)
            rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "unix": round(self.wall_clock(), 2), "part": part,
                   "song_t": None if song_t is None else round(float(song_t), 2), "synced": bool(synced),
                   "id": tr.d.get("id") if tr.d else None, "title": st["song"]["title"],
                   "artist": st["song"]["artist"], "show_part": st["part"],
                   "scenario_part": tr.part(self.analyzer.t) if synced else None, "live_part": self.hybrid.part,
                   "ai_drop": st["ai_drop"], "bpm": st["bpm"],
                   "layers": tr.layers_at(self.analyzer.t) if synced else None}
        if part != "undo" and rec["song_t"] is None:
            return {"ok": False, "error": "no_song"}
        try:
            os.makedirs(os.path.dirname(self._labels_path()), exist_ok=True)
            with open(self._labels_path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as e:
            log.warning("dev label not saved: %s", e)
            return {"ok": False, "error": str(e)}
        log.info("dev label: %s @ %s s (%s; show: %s)", part, rec["song_t"], rec["title"], rec["show_part"])
        return {"ok": True, "part": part, "t": rec["song_t"], "show_part": rec["show_part"],
                "count": self._label_count()}

    def _cancel_layers(self):
        if self.layer_job is not None:
            self.layer_job.cancel()
        self.layers_progress = None

    def _layers_wanted(self):
        if not self.cfg.get("layers", {}).get("enabled"):
            return False
        return self._layers_ok

    @staticmethod
    def _drop_audio(d):
        a = d.pop("_audio", None) if isinstance(d, dict) else None
        if a:
            try:
                os.remove(a)
            except OSError:
                pass

    def _run_layers(self, gen, d):
        from . import layers as layersmod
        from .scenario import Cache
        if self.layer_job is not None:
            self.layer_job.cancel()
        with self._layer_run_lock:                  # one split at a time (the previous song stops first)
            if gen != self._fetch_gen:
                self._drop_audio(d)
                return
            sc = self.cfg["scenario"]
            cache = Cache(sc["cache_dir"])
            sid = d.get("id")
            td = None
            try:
                audio = d.get("_audio")
                if not audio:
                    import tempfile
                    from .sources.resolver import audio_for
                    td = tempfile.TemporaryDirectory()
                    audio = audio_for(d, sc, td.name)
                with self.lock:
                    pos = self.tracker.song_time(self.analyzer.t)
                    if pos is None and self.media_pos is not None:
                        p, pu, playing = self.media_pos
                        pos = p + (self.wall_clock() - pu if playing else 0.0)

                def update(L, prog):
                    with self.lock:
                        if gen == self._fetch_gen and self.tracker.d is not None:
                            self.tracker.d["layers"] = L
                            self.layers_progress = round(prog, 2)

                def done(L, parts):
                    old = list(d.get("parts") or [])
                    with self.lock:
                        if gen == self._fetch_gen:
                            self.tracker.update_parts(parts, L)
                            self.layers_progress = 1.0
                    d2 = {k: v for k, v in d.items() if not k.startswith("_")}
                    d2.update(parts=[int(x) for x in parts], parts_v1=d2.get("parts_v1", old), layers=L,
                              layers_v=LAYERS_VERSION)
                    if sid:
                        cache.save(sid, d2)
                    changed = sum(int(a != b) for a, b in zip(old, parts))
                    log.info("layers: %s, parts changed on %d of %d beats", d.get("name"), changed, len(parts))

                job = layersmod.LayerJob(audio, d, position=pos, threads=self.cfg["layers"]["threads"],
                                         cache_path=str(cache.dir / f"{sid}.stems.npz") if sid else None,
                                         on_update=update, on_done=done)
                self.layer_job = job
                with self.lock:
                    self.layers_progress = 0.0 if gen == self._fetch_gen else self.layers_progress
                res = job.run()
                self._layer_done(d.get("name"), "live", job, "done" if res else "cancelled")
                if res and self._parts_wanted():
                    self._apply_parts(d, sid, gen, stems=getattr(job, "stems", None),
                                      parts=[int(x) for x in res[1]])
            except Exception as e:
                log.warning("layers for %r failed: %s", d.get("name"), e)
                self._layer_done(d.get("name"), "live", None, "error: " + str(e)[:120])
            finally:
                self.layer_job = job = None
                release_memory()
                self._drop_audio(d)
                if td is not None:
                    td.cleanup()

    # ------------------------------------------------------------------ configuration
    def get_config(self) -> dict:
        return copy.deepcopy(self.cfg)

    def apply_config(self, new: dict) -> list[str]:
        """Validate and apply a complete config without restarting the process. Returns errors (empty = ok)."""
        with self._config_lock:                 # the API runs this in worker threads: one at a time
            return self._apply_config(new)

    def _apply_config(self, new):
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
            if merged["lamps"] != old["lamps"]:
                old_l = self.lamps
                if old["show"]["enabled"]:
                    threading.Thread(target=old_l.restore, daemon=True).start()
                self.lamps = LampManager(merged["lamps"])
                self.last_lamps = [(0, 0, 0)] * len(self.lamps)
                old_l.close()
            if merged["learning"] != old["learning"]:
                self.learning.configure(merged["learning"])
            s = merged["show"]
            self.seq.configure(rotate_bars=s["rotate_bars"], buildup_bars=s["buildup_bars"],
                               disabled=s["disabled_effects"], palettes=s["palettes"])
            if not merged["scenario"]["enabled"]:
                self.tracker.clear()
                self.song["status"] = "idle"
            self._make_spotify()
            self.recognition.configure(merged["recognition"])
        if s["enabled"] != old["show"]["enabled"]:
            threading.Thread(target=self._power_on_all if s["enabled"] else self._restore_all,
                             daemon=True).start()
        if merged.get("model_path") != old.get("model_path") and self.use_model:
            m = self.model_store.load(merged.get("model_path"))
            if m is not None:
                self._use_model(m)
        if restart_audio and self.audio is not None:
            self.audio.stop()
            self._start_audio()
        self._save()
        return []


__all__ = ["Engine", "GROUPS", "PALETTES"]
