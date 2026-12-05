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
    "scenario": {"enabled": True, "max_length_s": 1200, "cache_dir": "~/.cache/droplight/scenarios"},
    "api": {"port": 8793},
}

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
        if not isinstance(sc.get("cache_dir"), str) or not sc["cache_dir"]:
            errs.append("scenario.cache_dir: non-empty string")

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
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, p)
