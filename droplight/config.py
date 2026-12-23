"""Configuration: defaults, loading/saving JSON and validation."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULT_CONFIG_PATH = Path(os.path.expanduser("~/.config/droplight/config.json"))

DEFAULT_CONFIG: dict = {
    "language": "pl",
    "audio": {"device": "default", "backend": "sounddevice", "samplerate": 44100, "gain": 1.0},
    # An output with an empty host is kept in the layout but nothing is sent to it.
    "outputs": [
        {"name": "WLED", "type": "wled_ddp", "host": "", "port": 4048, "leds": 60, "start": 0},
    ],
    "layout": {
        "type": "strip",
        "strip": {"center": 0.5},
        "frame": {"corners": [3, 35, 108, 140], "bottom_center": 177},
        "groups": [],
    },
    "show": {"enabled": False, "brightness": 255, "fps": 40, "disabled_effects": [], "palettes": "all",
             "rotate_bars": 8, "buildup_bars": 4, "silence_off_s": 30},
    "scenario": {"enabled": True, "max_length_s": 1200, "min_confidence": 0.55, "cache_dir": "~/.cache/droplight/scenarios",
                 # where the audio of the playing song is looked for, in this order
                 "providers": ["local", "ytmusic", "youtube", "soundcloud"],
                 "prefer_local": True,           # own files / Jellyfin before anything the player reports
                 "library_dirs": [],             # music folders (tags read with mutagen)
                 "jellyfin": {"url": "", "api_key": ""}},
    # Spotify now-playing without Home Assistant (your own Spotify developer app, PKCE login in the panel)
    "spotify": {"client_id": "", "poll_s": 3},
    # recognising the song by sound when no player tells us what plays
    "recognition": {"enabled": False, "acoustid_key": "", "shazam": False, "interval_s": 60, "clip_s": 10,
                    "idle_s": 15},
    # single-colour lamps (e.g. corner lamps): type blebox | wled | udp_rgb, role left | right | center
    "lamps": [],
    # record features (never audio) of songs that played with a synced scenario, for training the AI model
    "learning": {"enabled": False, "dir": "~/.local/share/droplight/learning", "max_gb": 2},
    # split songs into drums / bass / vocals / other (needs the optional PyTorch + Demucs install): layers per
    # beat for the effects and a better part teacher; computed in chunks from the playing position
    "layers": {"enabled": True, "threads": 4},
    # developer tab in the panel (labelling buttons that only RECORD what plays, layer split status); hidden by default
    "dev": {"enabled": False},
    # trained network that finds the verse inside the loud parts (needs the optional PyTorch + layers install); the
    # verse plays with the calmer "groove" look. path = model file (.pt), empty = the model shipped with DropLight;
    # verse_threshold = how sure the network must be
    "parts_model": {"enabled": True, "path": "", "verse_threshold": 0.5},
    # AI model file (model_live.npz); empty = the model shipped with DropLight
    "model_path": "",
    "api": {"port": 8793},
}
PROVIDERS = ("local", "ytmusic", "youtube", "soundcloud")

LANGUAGES = ("pl", "en")
AUDIO_BACKENDS = ("sounddevice", "arecord")
OUTPUT_TYPES = ("wled_ddp",)
LAYOUT_TYPES = ("strip", "frame", "groups")
ROLES = ("left", "right", "top", "bottom", "center", "any")


def default_config() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


def merge_defaults(cfg: dict, defaults: dict | None = None) -> dict:
    """Return a copy of cfg with missing keys filled from defaults (recursively, dicts only)."""
    defaults = DEFAULT_CONFIG if defaults is None else defaults
    out = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    for k, v in defaults.items():
        if k not in out:
            out[k] = copy.deepcopy(v)
        elif isinstance(v, dict) and isinstance(out[k], dict):
            out[k] = merge_defaults(out[k], v)
    return out


def total_leds(cfg: dict) -> int:
    return sum(int(o.get("leds", 0)) for o in cfg.get("outputs", []))


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validate(cfg) -> list[str]:
    """Return a list of human readable errors (empty = valid). Expects a config with defaults merged."""
    errs: list[str] = []
    if not isinstance(cfg, dict):
        return ["config must be a JSON object"]

    def sect(name):
        s = cfg.get(name)
        if not isinstance(s, dict):
            errs.append(f"{name}: must be an object")
            return {}
        return s

    if cfg.get("language") not in LANGUAGES:
        errs.append(f"language: must be one of {LANGUAGES}")

    a = sect("audio")
    if a:
        if not isinstance(a.get("device"), (str, int)) or isinstance(a.get("device"), bool):
            errs.append("audio.device: must be a string or an integer")
        if a.get("backend") not in AUDIO_BACKENDS:
            errs.append(f"audio.backend: must be one of {AUDIO_BACKENDS}")
        if not _is_int(a.get("samplerate")) or not 8000 <= a["samplerate"] <= 192000:
            errs.append("audio.samplerate: integer 8000..192000")
        if not _is_num(a.get("gain")) or not 0 < a["gain"] <= 100:
            errs.append("audio.gain: number > 0 and <= 100")

    outs = cfg.get("outputs")
    names: dict[str, int] = {}
    if not isinstance(outs, list) or not outs:
        errs.append("outputs: must be a non-empty list")
        outs = []
    for i, o in enumerate(outs):
        p = f"outputs[{i}]"
        if not isinstance(o, dict):
            errs.append(f"{p}: must be an object")
            continue
        n = o.get("name")
        if not isinstance(n, str) or not n:
            errs.append(f"{p}.name: non-empty string required")
        elif n in names:
            errs.append(f"{p}.name: duplicate name '{n}'")
        if o.get("type", "wled_ddp") not in OUTPUT_TYPES:
            errs.append(f"{p}.type: must be one of {OUTPUT_TYPES}")
        if not isinstance(o.get("host", ""), str):
            errs.append(f"{p}.host: must be a string")
        if not _is_int(o.get("port", 4048)) or not 1 <= o.get("port", 4048) <= 65535:
            errs.append(f"{p}.port: integer 1..65535")
        if not _is_int(o.get("leds")) or not 1 <= o["leds"] <= 20000:
            errs.append(f"{p}.leds: integer 1..20000")
        elif isinstance(n, str):
            names[n] = o["leds"]
        if not _is_int(o.get("start", 0)) or o.get("start", 0) < 0:
            errs.append(f"{p}.start: integer >= 0")
    n_total = sum(names.values())

    lay = sect("layout")
    if lay:
        t = lay.get("type")
        if t not in LAYOUT_TYPES:
            errs.append(f"layout.type: must be one of {LAYOUT_TYPES}")
        if t == "strip":
            c = (lay.get("strip") or {}).get("center", 0.5)
            if not _is_num(c) or not 0 <= c <= 1:
                errs.append("layout.strip.center: number 0..1")
        if t == "frame":
            fr = lay.get("frame") or {}
            cs, bc = fr.get("corners"), fr.get("bottom_center")
            if not (isinstance(cs, list) and len(cs) == 4 and all(_is_int(x) for x in cs)):
                errs.append("layout.frame.corners: list of 4 LED indices")
            elif n_total and any(not 0 <= x < n_total for x in cs):
                errs.append(f"layout.frame.corners: indices must be 0..{n_total - 1}")
            elif len(set(cs)) != 4:
                errs.append("layout.frame.corners: indices must be different")
            if not _is_int(bc) or (n_total and not 0 <= bc < n_total):
                errs.append(f"layout.frame.bottom_center: LED index 0..{max(0, n_total - 1)}")
            if n_total and n_total < 12:
                errs.append("layout.frame: needs at least 12 LEDs")
        if t == "groups":
            gs = lay.get("groups")
            if not isinstance(gs, list) or not gs:
                errs.append("layout.groups: non-empty list required for type 'groups'")
                gs = []
            for i, g in enumerate(gs):
                p = f"layout.groups[{i}]"
                if not isinstance(g, dict):
                    errs.append(f"{p}: must be an object")
                    continue
                if names and g.get("output") not in names:
                    errs.append(f"{p}.output: unknown output '{g.get('output')}'")
                    continue
                lim = names.get(g.get("output"), 0)
                f_, t_ = g.get("from"), g.get("to")
                if not _is_int(f_) or not _is_int(t_) or not 0 <= f_ <= t_ < lim:
                    errs.append(f"{p}: from/to must be integers with 0 <= from <= to < {lim}")
                if g.get("role", "any") not in ROLES:
                    errs.append(f"{p}.role: must be one of {ROLES}")
                for k in ("vertical", "reverse"):
                    if not isinstance(g.get(k, False), bool):
                        errs.append(f"{p}.{k}: must be true/false")

    s = sect("show")
    if s:
        if not isinstance(s.get("enabled"), bool):
            errs.append("show.enabled: must be true/false")
        if not _is_int(s.get("brightness")) or not 0 <= s["brightness"] <= 255:
            errs.append("show.brightness: integer 0..255")
        if not _is_num(s.get("fps")) or not 1 <= s["fps"] <= 120:
            errs.append("show.fps: number 1..120")
        de = s.get("disabled_effects")
        if not isinstance(de, list) or not all(isinstance(x, str) for x in de):
            errs.append("show.disabled_effects: list of effect ids")
        else:
            from .effects import EFFECTS
            bad = [x for x in de if x not in EFFECTS]
            if bad:
                errs.append(f"show.disabled_effects: unknown effects {bad}")
        pal = s.get("palettes")
        from .effects import PALETTES
        if pal != "all":
            if not isinstance(pal, list) or not pal or not all(isinstance(x, str) for x in pal):
                errs.append("show.palettes: 'all' or a non-empty list of palette ids")
            elif any(x not in PALETTES for x in pal):
                errs.append(f"show.palettes: unknown palettes {[x for x in pal if x not in PALETTES]}")
        for k, lo, hi in (("rotate_bars", 1, 64), ("buildup_bars", 1, 32)):
            if not _is_int(s.get(k)) or not lo <= s[k] <= hi:
                errs.append(f"show.{k}: integer {lo}..{hi}")
        if not _is_num(s.get("silence_off_s")) or s["silence_off_s"] < 0:
            errs.append("show.silence_off_s: number >= 0")

    sc = sect("scenario")
    if sc:
        if not isinstance(sc.get("enabled"), bool):
            errs.append("scenario.enabled: must be true/false")
        if not _is_num(sc.get("max_length_s")) or sc["max_length_s"] <= 0:
            errs.append("scenario.max_length_s: number > 0")
        mc = sc.get("min_confidence", 0.55)
        if not _is_num(mc) or not 0 <= mc <= 1:
            errs.append("scenario.min_confidence: number 0..1")
        if not isinstance(sc.get("cache_dir"), str) or not sc["cache_dir"]:
            errs.append("scenario.cache_dir: non-empty string")
        pv = sc.get("providers")
        if not isinstance(pv, list) or not all(isinstance(x, str) for x in pv):
            errs.append(f"scenario.providers: list of {PROVIDERS}")
        elif any(x not in PROVIDERS for x in pv) or len(set(pv)) != len(pv):
            errs.append(f"scenario.providers: unknown or repeated providers (allowed: {PROVIDERS})")
        if not isinstance(sc.get("prefer_local"), bool):
            errs.append("scenario.prefer_local: must be true/false")
        ld = sc.get("library_dirs")
        if not isinstance(ld, list) or not all(isinstance(x, str) for x in ld):
            errs.append("scenario.library_dirs: list of folder paths")
        jf = sc.get("jellyfin")
        if not isinstance(jf, dict) or not all(isinstance(jf.get(k, ""), str) for k in ("url", "api_key")):
            errs.append("scenario.jellyfin: {\"url\": str, \"api_key\": str}")
        elif jf.get("url") and not jf["url"].startswith(("http://", "https://")):
            errs.append("scenario.jellyfin.url: must start with http:// or https://")

    sp = sect("spotify")
    if sp:
        if not isinstance(sp.get("client_id"), str):
            errs.append("spotify.client_id: string")
        if not _is_num(sp.get("poll_s")) or not 1 <= sp["poll_s"] <= 60:
            errs.append("spotify.poll_s: number 1..60")

    rc = sect("recognition")
    if rc:
        for k in ("enabled", "shazam"):
            if not isinstance(rc.get(k), bool):
                errs.append(f"recognition.{k}: must be true/false")
        if not isinstance(rc.get("acoustid_key"), str):
            errs.append("recognition.acoustid_key: string")
        for k, lo, hi in (("interval_s", 20, 3600), ("clip_s", 5, 30), ("idle_s", 5, 600)):
            if not _is_num(rc.get(k)) or not lo <= rc[k] <= hi:
                errs.append(f"recognition.{k}: number {lo}..{hi}")

    from .lamps import LAMP_ROLES, LAMP_TYPES
    lamps = cfg.get("lamps")
    if not isinstance(lamps, list):
        errs.append("lamps: must be a list")
        lamps = []
    lnames = set()
    for i, lc in enumerate(lamps):
        p = f"lamps[{i}]"
        if not isinstance(lc, dict):
            errs.append(f"{p}: must be an object")
            continue
        n = lc.get("name")
        if not isinstance(n, str) or not n:
            errs.append(f"{p}.name: non-empty string required")
        elif n in lnames:
            errs.append(f"{p}.name: duplicate name '{n}'")
        else:
            lnames.add(n)
        if lc.get("type") not in LAMP_TYPES:
            errs.append(f"{p}.type: must be one of {LAMP_TYPES}")
        if not isinstance(lc.get("host", ""), str):
            errs.append(f"{p}.host: must be a string")
        if "port" in lc and lc["port"] is not None and (not _is_int(lc["port"]) or not 1 <= lc["port"] <= 65535):
            errs.append(f"{p}.port: integer 1..65535")
        if lc.get("role", "center") not in LAMP_ROLES:
            errs.append(f"{p}.role: must be one of {LAMP_ROLES}")
        if "max_fps" in lc and (not _is_num(lc["max_fps"]) or not 1 <= lc["max_fps"] <= 120):
            errs.append(f"{p}.max_fps: number 1..120")
        if lc.get("type") == "wled" and (not _is_int(lc.get("leds")) or not 1 <= lc["leds"] <= 2000):
            errs.append(f"{p}.leds: integer 1..2000 (LEDs of the WLED lamp)")
        if "slow" in lc and not isinstance(lc["slow"], bool):
            errs.append(f"{p}.slow: must be true/false")

    ln = sect("learning")
    if ln:
        if not isinstance(ln.get("enabled"), bool):
            errs.append("learning.enabled: must be true/false")
        if not isinstance(ln.get("dir"), str) or not ln["dir"]:
            errs.append("learning.dir: non-empty string")
        if not _is_num(ln.get("max_gb")) or not 0 < ln["max_gb"] <= 1000:
            errs.append("learning.max_gb: number > 0")
    ly = sect("layers")
    if ly:
        if not isinstance(ly.get("enabled"), bool):
            errs.append("layers.enabled: must be true/false")
        if not _is_int(ly.get("threads")) or not 1 <= ly["threads"] <= 64:
            errs.append("layers.threads: integer 1..64")
    dv = sect("dev")
    if dv and not isinstance(dv.get("enabled"), bool):
        errs.append("dev.enabled: must be true/false")
    pm = sect("parts_model")
    if pm:
        if not isinstance(pm.get("enabled"), bool):
            errs.append("parts_model.enabled: must be true/false")
        if not isinstance(pm.get("path"), str):
            errs.append("parts_model.path: string")
        if not _is_num(pm.get("verse_threshold")) or not 0 < pm["verse_threshold"] <= 1:
            errs.append("parts_model.verse_threshold: number 0..1")
    if not isinstance(cfg.get("model_path"), str):
        errs.append("model_path: string (empty = built-in model)")

    ap = sect("api")
    if ap and (not _is_int(ap.get("port")) or not 1 <= ap["port"] <= 65535):
        errs.append("api.port: integer 1..65535")
    return errs


def load(path: str | os.PathLike | None = None, create: bool = True) -> dict:
    """Load config from path (defaults merged). Creates a default file if it does not exist."""
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    if not p.exists():
        cfg = default_config()
        if create:
            save(cfg, p)
        return cfg
    with open(p, encoding="utf-8") as f:
        cfg = merge_defaults(json.load(f))
    errs = validate(cfg)
    if errs:
        raise ValueError(f"invalid config {p}: " + "; ".join(errs))
    return cfg


def save(cfg: dict, path: str | os.PathLike | None = None) -> None:
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    # the config may hold API keys (Jellyfin, AcoustID): readable by the owner only
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())            # a power cut must not leave an empty config
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)
