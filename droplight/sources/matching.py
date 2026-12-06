"""Scoring search candidates against the song we are looking for.

A candidate is a search result from any provider (YouTube Music, YouTube, SoundCloud, a local library file,
a Jellyfin item). The score (0..1) combines:

- duration: within +-3 s is a strong match, up to +-6 s weak, farther = rejected (when the duration is known),
- title / artist token similarity (accents, punctuation and "official video"-like noise ignored),
- version words: a radio edit must not match an extended mix and vice versa, a remix only a remix, etc.,
- ISRC: an identical ISRC is (almost) a guaranteed match.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

STRONG_DURATION_S = 3.0
MAX_DURATION_S = 6.0
MIN_SCORE = 0.55

# words that say nothing about the song itself
NOISE = {
    "official", "video", "audio", "lyrics", "lyric", "hd", "hq", "4k", "music", "musicvideo", "clip", "teledysk",
    "visualizer", "visualiser", "oficjalny", "the", "a", "feat", "ft", "featuring", "x", "and", "vs", "prod",
    "full", "version", "topic", "official audio", "premiere", "new", "2023", "2024", "2025", "2026", "mv",
}

# version tags; tuples are (tag, regex)
VERSION_PATTERNS = [
    ("extended", r"\bextended\b|\bext\.? mix\b|\bclub mix\b|\b12(\"|''| ?inch)"),
    ("radio", r"\bradio\b|\bradio edit\b|\bshort (edit|version)\b"),
    ("remix", r"\bremix\b|\brmx\b|\brework\b|\bbootleg\b|\bflip\b|\bvip\b"),
    ("live", r"\blive\b|\bconcert\b|\bna zywo\b"),
    ("acoustic", r"\bacoustic\b|\bunplugged\b|\bakustycznie\b"),
    ("instrumental", r"\binstrumental\b|\bkaraoke\b|\bminus one\b"),
    ("cover", r"\bcover\b"),
    ("slowed", r"\bslowed\b|\breverb\b"),
    ("sped", r"\bsped up\b|\bspeed up\b|\bnightcore\b"),
]
# tags that may silently differ (an "original mix" is what the radio plays in most cases)
SOFT_TAGS = {"radio"}


@dataclass
class Candidate:
    provider: str
    id: str
    title: str = ""
    artist: str = ""
    duration: float | None = None
    url: str = ""
    isrc: str = ""
    extra: dict = field(default_factory=dict)
    score: float = 0.0

    def match_info(self) -> dict:
        info = {"provider": self.provider, "id": self.id, "title": self.title, "artist": self.artist,
                "duration": self.duration, "score": round(float(self.score), 3)}
        if self.provider == "soundcloud" and self.url:     # public page URL, needed to download it again
            info["url"] = self.url
        return info

    def to_dict(self) -> dict:
        return asdict(self)


def normalize_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("ł", "l").replace("Ł", "L").lower()
    s = re.sub(r"[\"'`’]", "", s)
    s = re.sub(r"[^\w]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def tokens(s: str) -> set[str]:
    return {t for t in normalize_text(s).split() if t not in NOISE}


def version_tags(s: str) -> set[str]:
    n = normalize_text(s.replace("12\"", " 12inch "))
    return {tag for tag, rx in VERSION_PATTERNS if re.search(rx, n)}


def _core_tokens(s: str) -> set[str]:
    """Tokens without version words (so 'Song (Extended Mix)' and 'Song' share the same core)."""
    ver = {"extended", "radio", "edit", "mix", "remix", "rmx", "original", "club", "live", "acoustic",
           "instrumental", "cover", "slowed", "reverb", "sped", "up", "nightcore", "version", "rework", "vip",
           "bootleg", "remaster", "remastered", "short"}
    return tokens(s) - ver


def text_similarity(query: str, cand: str) -> float:
    """Recall of the query tokens in the candidate, mildly penalised for extra candidate tokens."""
    q, c = _core_tokens(query), _core_tokens(cand)
    if not q:
        return 0.5
    if not c:
        return 0.0
    recall = len(q & c) / len(q)
    precision = len(q & c) / len(c)
    return 0.8 * recall + 0.2 * precision


def duration_score(target: float | None, cand: float | None) -> float | None:
    """1.0 for an exact match ... 0.85 at +-3 s ... 0.2 at +-6 s; None = reject; 0.5 when unknown."""
    if not target or not cand:
        return 0.5
    d = abs(float(target) - float(cand))
    if d <= STRONG_DURATION_S:
        return 1.0 - 0.05 * d
    if d <= MAX_DURATION_S:
        return 0.85 - 0.65 * (d - STRONG_DURATION_S) / (MAX_DURATION_S - STRONG_DURATION_S)
    return None


def version_adjustment(q_tags: set[str], c_tags: set[str]) -> float:
    adj = 0.0
    for tag in c_tags - q_tags:          # the candidate is a different version than asked for
        adj -= 0.05 if tag in SOFT_TAGS else 0.3
    for tag in q_tags - c_tags:          # asked for a version the candidate does not mention
        adj -= 0.05 if tag in SOFT_TAGS else 0.2
    if {"extended", "radio"} <= (q_tags | c_tags) and (("extended" in q_tags) != ("extended" in c_tags)):
        adj -= 0.3                       # never confuse a radio edit with an extended mix
    adj += 0.05 * len(q_tags & c_tags)
    return adj


def score(cand: Candidate, title: str, artist: str = "", duration: float | None = None, isrc: str = "") -> float:
    """Score in 0..1 (0 = rejected)."""
    ds = duration_score(duration, cand.duration)
    if ds is None:
        return 0.0
    c_text = f"{cand.artist} {cand.title}"
    ts = text_similarity(title, c_text)
    if artist:
        a = _core_tokens(artist)
        c_all = tokens(c_text) | tokens(cand.extra.get("uploader", ""))
        art = (len(a & c_all) / len(a)) if a else 0.5
    else:
        art = 0.5
    q_tags = version_tags(title)
    c_tags = version_tags(cand.title)
    s = 0.40 * ds + 0.40 * ts + 0.20 * art + version_adjustment(q_tags, c_tags)
    if isrc and cand.isrc and isrc.strip().upper() == cand.isrc.strip().upper():
        s = max(s, 0.9) + 0.1 * ds
    same_isrc = bool(isrc and cand.isrc and isrc.strip().upper() == cand.isrc.strip().upper())
    if ts < 0.34 and not same_isrc:
        s = min(s, 0.4)                  # the title must at least partly match
    if (c_tags - q_tags - SOFT_TAGS) and not same_isrc:
        s = min(s, MIN_SCORE - 0.05)     # a remix / live / cover... the player did not ask for: different audio
    return float(max(0.0, min(1.0, s)))


def rank(cands, title, artist="", duration=None, isrc="", min_score=MIN_SCORE):
    """Score all candidates; returns the accepted ones, best first."""
    out = []
    for c in cands:
        c.score = score(c, title, artist, duration, isrc)
        if c.score >= min_score:
            out.append(c)
    out.sort(key=lambda c: -c.score)
    return out


def query_string(title: str, artist: str = "") -> str:
    return f"{artist} - {title}" if artist else title
