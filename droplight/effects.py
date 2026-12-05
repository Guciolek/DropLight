"""Light effects ("looks"). Layout independent: they only use the geometry arrays (P, U, V, SIDE, CORNERS, SEG).

Three groups:
- ``drop``    (22) patterns on every beat, used in drops and (dimmer) in groove parts
- ``calm``    (7)  slow movement for intros, breaks and quiet parts
- ``buildup`` (4)  everything speeds up and brightens towards the drop

Every effect is a function ``fn(g, c) -> (brightness[N], colour_index[N] | None)``.
``brightness`` is 0..1 (may exceed 1, it is clipped later), ``colour_index`` is a continuous position
in the current palette (None = sequencer default). ``g`` is a :class:`~droplight.geometry.Geometry`,
``c`` an :class:`EffectContext` with the beat grid.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

# ------------------------------------------------------------------ palettes
PALETTES: dict[str, list[tuple[int, int, int]]] = {
    "neon": [(255, 0, 200), (120, 0, 255), (0, 220, 255)],
    "fire": [(255, 0, 0), (255, 90, 0), (255, 170, 0)],
    "ice": [(0, 40, 255), (0, 200, 255), (230, 250, 255)],
    "techno": [(255, 0, 50), (255, 0, 200)],
    "sunset": [(120, 0, 255), (255, 0, 140), (255, 120, 0)],
    "acid": [(0, 255, 90), (0, 200, 255)],
}
PALETTE_NAMES = {
    "neon": {"pl": "Neon", "en": "Neon"},
    "fire": {"pl": "Ogień", "en": "Fire"},
    "ice": {"pl": "Lód", "en": "Ice"},
    "techno": {"pl": "Techno", "en": "Techno"},
    "sunset": {"pl": "Zachód", "en": "Sunset"},
    "acid": {"pl": "Kwas", "en": "Acid"},
}

# ------------------------------------------------------------------ sound character -> matching looks
# bass  - strong kick / bass: whole planes hitting on the beat
# hihat - fast hi-hats, cymbals: small fast flashes and chases
# vocal - singing / melody: smooth movement
MATCHES = {
    "bass": {"drop": ["beat_pulse", "alternating_sides", "top_bottom", "corner_hop", "wave_up",
                      "curtain", "bar_counter", "halves", "midpoints"],
             "calm": ["breathing", "color_drift", "ripple"], "buildup": ["rising_bar", "narrowing"],
             "palettes": ["fire", "techno"]},
    "hihat": {"drop": ["eighth_saw", "random_segments", "scissors", "orbit", "twin_comets",
                       "sparks", "stairs", "eighth_flash", "spiral"],
              "calm": ["twinkle", "dripping"], "buildup": ["chase", "vortex"], "palettes": ["ice", "acid"]},
    "vocal": {"drop": ["wave_down", "center_chase", "orbit", "twin_comets", "color_wave", "bounce", "spiral"],
              "calm": ["slow_comet", "color_drift", "aurora"], "buildup": ["rising_bar", "chase", "vortex"],
              "palettes": ["sunset", "neon"]},
}
MATCH_WEIGHT = 4          # a matching look is drawn 4x more often than the others (still some variety)
CHARACTERS = ("bass", "hihat", "vocal")


@dataclass
class EffectContext:
    t: float = 0.0                 # show clock [s]
    phase: float = 0.0             # position within the current beat 0..1
    beat: int = 1                  # beat in bar 1..4
    bar: int = 0                   # bar counter
    bar_in_part: int = 0           # bars since the part started
    period: float = 0.5            # beat period [s]
    nk: int = 3                    # number of palette colours
    color_beat: float = 0.0        # palette index for this beat
    rng: object = None             # random.Random
    stars: np.ndarray = None       # persistent per-LED sparkle buffer
    rand_segs: list = field(default_factory=lambda: [0, 1, 2])
    stage: int = 0                 # buildup stage 0..3
    progress: float | None = None  # buildup progress 0..1 when the drop time is known

    @property
    def bar_pos(self) -> float:    # position in the bar 0..1
        return (self.beat - 1 + self.phase) / 4.0

    @property
    def breath(self) -> float:     # slow sine over 2 bars
        return 0.5 + 0.5 * math.sin(2 * math.pi * self.t / (8 * self.period))


def _full(g, v):
    return np.full(g.n, float(v), np.float32)


def _wrap(x):
    """Signed circular difference -0.5..0.5."""
    return ((x + 0.5) % 1.0) - 0.5


# ================================================================== drop looks
def wave_up(g, c):
    return np.clip(1 - np.abs(g.U - c.phase * 1.3) * 4, 0, 1) + 0.12, None


def wave_down(g, c):
    return np.clip(1 - np.abs((1 - g.U) - c.phase * 1.3) * 4, 0, 1) + 0.12, None


def alternating_sides(g, c):
    side = 1 if c.beat % 2 else -1
    on = g.SIDE == side
    if not on.any() and not (g.SIDE == -side).any():      # no sides at all: alternate halves of U
        on = (g.U < 0.5) == (side > 0)
    return np.where(on, (1 - c.phase) ** 2, 0.08).astype(np.float32), None


def beat_pulse(g, c):
    jas = _full(g, 0.1 + 0.9 * (1 - c.phase) ** 2.2)
    kol = np.where(g.U < 0.5, c.color_beat, (c.color_beat + 1) % c.nk)
    return jas, kol


def center_chase(g, c):
    # from the bottom centre and the top centre at the same time towards the sides
    d = np.minimum(g.U, 1 - g.U) * 2
    return np.clip(1 - np.abs(d - c.phase) * 5, 0, 1) + 0.12, None


def corner_hop(g, c):
    # corners one after another on every beat, like moving heads
    corners = g.CORNERS or [0]
    r = corners[(c.beat - 1) % len(corners)]
    d = g.pdist_led(r)
    return np.clip(1 - d / (22 / 210), 0, 1) * (1 - c.phase) ** 1.5 + 0.06, None


def orbit(g, c):
    # three lights travel around, one lap per bar
    gp = c.bar_pos % 1.0
    d = np.minimum.reduce([np.abs(_wrap(g.P - gp - k / 3)) for k in range(3)])
    return np.clip(1 - d * 14, 0, 1) + 0.06, _full(g, c.bar % c.nk)


def twin_comets(g, c):
    # two comets in opposite directions, one lap per 2 beats, meeting on 1 and 3
    gp = (((c.beat - 1) % 2 + c.phase) / 2) % 1.0
    e1 = np.exp(-((gp - g.P) % 1.0) * 18)
    e2 = np.exp(-((g.P - (1 - gp)) % 1.0) * 18)
    return e1 + e2 + 0.05, np.where(e1 > e2, c.color_beat, (c.color_beat + 1) % c.nk)


def top_bottom(g, c):
    # top and bottom alternate every beat
    target = g.V > 0.7 if c.beat % 2 == 0 else g.V < 0.3
    return np.where(target, (1 - c.phase) ** 2, 0.06).astype(np.float32), None


def random_segments(g, c):
    # 3 random segments flash on every beat (like random heads on a stage)
    jas = np.where(np.isin(g.SEG, c.rand_segs), (1 - c.phase) ** 2.5, 0.04).astype(np.float32)
    return jas, (g.SEG % c.nk).astype(np.float32)


def eighth_saw(g, c):
    # two upward waves per beat (eighths) with a sharp front
    f = (c.phase * 2) % 1.0
    return np.clip(1 - (f - g.U) * 6, 0, 1) * (g.U <= f) + 0.06, None


def scissors(g, c):
    # from all corners towards the middles - closing on every beat
    corners = g.CORNERS or [0]
    d = np.min([g.pdist_led(r) for r in corners], axis=0) / (37 / 210)
    return np.clip(1 - np.abs(d - c.phase) * 6, 0, 1) + 0.06, None


def curtain(g, c):
    # fills from the bottom up during a bar, restarts on "one"
    on = g.U <= c.bar_pos * 1.05
    return np.where(on, 0.9, 0.05) * (1 - 0.3 * c.phase), np.where(on, c.color_beat, (c.color_beat + 1) % c.nk)


def bounce(g, c):
    # a bright band jumps bottom <-> top: beats 1 and 3 up, 2 and 4 down
    f = c.phase if c.beat % 2 else 1 - c.phase
    return np.clip(1 - np.abs(g.U - f) * 7, 0, 1) + 0.06, None


def midpoints(g, c):
    # middles of top/bottom and middles of the sides flash alternately
    d = np.minimum(g.U, 1 - g.U) if c.beat % 2 else np.abs(g.U - 0.5)
    return np.clip(1 - d / (25 / 105), 0, 1) * (1 - c.phase) ** 1.6 + 0.05, None


def color_wave(g, c):
    # fast rainbow from the palette runs around, brightness pulses on the beat
    return _full(g, 0.35 + 0.65 * (1 - c.phase) ** 2), ((g.P * 2 - c.t * 0.5) % 1.0) * c.nk


def sparks(g, c):
    # dense sparks on every beat, fading fast
    if c.phase < 0.08 and len(g.active_idx):
        k = max(1, int(round(len(g.active_idx) * 40 / 210)))
        c.stars[np.array(c.rng.sample(list(g.active_idx), min(k, len(g.active_idx))))] = 1.0
    c.stars *= 0.88
    return 0.04 + c.stars, (g.idx * 7 % c.nk).astype(np.float32)


def spiral(g, c):
    # two arms with tails, one lap per 2 beats, direction flips every bar
    k = 1 if c.bar % 2 else -1
    gp = ((((c.beat - 1) % 2 + c.phase) / 2) * k) % 1.0
    d1 = (k * (gp - g.P)) % 1.0
    d2 = (k * (gp + 0.5 - g.P)) % 1.0
    return np.exp(-d1 * 12) + np.exp(-d2 * 12) + 0.04, None


def stairs(g, c):
    # 8 sections light up one after another on sixteenths
    step = int(c.bar_pos * 16) % 8
    seg8 = np.minimum(7, np.floor(g.P * 8)).astype(int)
    return np.where(seg8 == step, 1.0, np.where(seg8 == (step - 1) % 8, 0.35, 0.04)).astype(np.float32), None


def bar_counter(g, c):
    # beat 1: bottom, 2: + sides, 3: + top corners, 4: everything
    lim = (0.25, 0.5, 0.8, 1.01)[(c.beat - 1) % 4]
    return np.where(g.U <= lim, 0.25 + 0.75 * (1 - c.phase) ** 1.5, 0.04).astype(np.float32), None


def halves(g, c):
    # left and right half in two colours, swapping on every beat
    side = g.SIDE if (g.SIDE != 0).any() else np.where(g.P < 0.5, -1, 1)
    first = (side > 0) == (c.beat % 2 == 0)
    return (np.where(first, 0.3 + 0.7 * (1 - c.phase) ** 2, 0.15).astype(np.float32),
            np.where(first, c.color_beat, (c.color_beat + 1) % c.nk))


def eighth_flash(g, c):
    # whole layout flashes on eighths, stronger on the beat (short, not tiring)
    f8 = (c.phase * 2) % 1.0
    return _full(g, (1.0 if c.phase < 0.5 else 0.5) * (1 - f8) ** 3 + 0.05), None


# ================================================================== calm looks
def color_drift(g, c):
    return _full(g, 0.25 + 0.15 * c.breath), ((g.U * 0.5 + (c.t * 0.05) % 1.0) % 1.0) * c.nk


def slow_comet(g, c):
    gp = (c.t / (16 * c.period)) % 1.0
    d = (gp - g.P) % 1.0
    return 0.12 + 0.75 * np.exp(-d * 9), (d * c.nk * 1.5) % c.nk


def twinkle(g, c):
    c.stars *= 0.97
    if len(g.active_idx) and c.rng.random() < 0.5 * max(0.3, min(3.0, len(g.active_idx) / 210)):
        c.stars[g.active_idx[c.rng.randrange(len(g.active_idx))]] = 1.0
    return 0.1 + 0.8 * c.stars, (g.P * 7 * c.nk) % c.nk


def aurora(g, c):
    a = np.sin(2 * math.pi * (g.P * 2 + c.t * 0.07))
    b = np.sin(2 * math.pi * (g.P * 3 - c.t * 0.05))
    return (0.12 + 0.28 * (0.5 + 0.25 * (a + b)) + 0.08 * c.breath,
            ((a * 0.5 + 0.5) * (c.nk - 1) + 0.5 * (b * 0.5 + 0.5)) % c.nk)


def dripping(g, c):
    f = (c.t / (4 * c.period)) % 1.0
    d = np.abs((1 - g.V) - f)
    jas = 0.08 + 0.7 * np.clip(1 - d * 8, 0, 1) * (g.V > 0.02) + 0.1 * (g.V >= 1.0)
    return jas, _full(g, int(c.t / (4 * c.period)) % c.nk)


def ripple(g, c):
    w1 = 0.5 + 0.5 * np.sin(2 * math.pi * (g.P * 3 - c.t / (8 * c.period)))
    w2 = 0.5 + 0.5 * np.sin(2 * math.pi * (g.P * 2 + c.t / (12 * c.period)))
    return 0.1 + 0.35 * w1 * w2, g.U * (c.nk - 1)


def breathing(g, c):
    fz = c.breath
    return 0.12 + 0.35 * (g.V * fz + (1 - g.V) * (1 - fz)), g.V * (c.nk - 1)


# ================================================================== buildup looks (stages 0..2;
# stage 3 = eighth-note strobe is common to all and done by the sequencer)
def chase(g, c):
    per_beat = (1, 2, 4)[min(2, c.stage)]
    f = (c.phase * per_beat) % 1.0
    return 0.1 + 0.9 * np.clip(1 - np.abs(g.U - f) * 5, 0, 1), None


def vortex(g, c):
    # two arms circle faster and faster (lap per 2 bars -> bar -> half bar)
    rot = (0.5, 1.0, 2.0)[min(2, c.stage)]
    gp = (c.t / (4 * c.period) * rot) % 1.0
    d = np.minimum(np.abs(_wrap(g.P - gp)), np.abs(_wrap(g.P - gp - 0.5)))
    return 0.08 + np.clip(1 - d * 10, 0, 1), None


def narrowing(g, c):
    # everything lit, the lit band narrows towards the top every bar, flash on every beat
    width = max(0.08, 1.0 - 0.12 * c.bar_in_part) if c.progress is None else max(0.08, 1 - c.progress)
    return np.where(g.U >= 1 - width, 0.25 + 0.75 * (1 - c.phase) ** 2, 0.04).astype(np.float32), None


def rising_bar(g, c):
    # fills from the bottom up over 8 bars, the top edge flickers on eighths
    if c.progress is None:
        level = min(1.0, (c.bar_in_part + c.bar_pos) / 8)
    else:
        level = min(1.0, c.progress * 1.05)
    f8 = (c.bar_pos * 8) % 1.0
    jas = np.where(g.V <= level, 0.5, 0.05).astype(np.float32)
    return jas + np.where(np.abs(g.V - level) < 0.08, 0.5 * (1 - f8), 0), None


def buildup_strobe(g, c):
    f8 = (c.bar_pos * 8) % 1.0
    return _full(g, 0.15 + 0.85 * (1 - f8) ** 3), None


# ================================================================== registry
@dataclass
class Effect:
    id: str
    group: str
    fn: object
    name: dict
    description: dict
    character: list

    def info(self, enabled=True) -> dict:
        return {"id": self.id, "group": self.group, "name": self.name, "description": self.description,
                "character": self.character, "enabled": enabled}


_DEFS = [
    # id, group, fn, name pl, name en, desc pl, desc en
    ("wave_up", "drop", wave_up, "Fala w górę", "Wave up",
     "Fala z dołu do góry na każdy bit, jakby bas wybijał światło.",
     "A wave rises from the bottom on every beat, as if the bass kicked the light up."),
    ("wave_down", "drop", wave_down, "Fala w dół", "Wave down",
     "Fala spływa z góry na każdy bit, spokojniejsza od fali w górę.",
     "A wave flows down from the top on every beat; calmer than the upward wave."),
    ("alternating_sides", "drop", alternating_sides, "Boki na zmianę", "Alternating sides",
     "Lewa i prawa strona błyskają na zmianę co bit.", "Left and right side flash alternately on every beat."),
    ("beat_pulse", "drop", beat_pulse, "Puls co bit", "Beat pulse",
     "Wszystkie diody błyskają na każdy bit. Najprostszy i najmocniejszy.",
     "All LEDs flash on every beat. The simplest and strongest look."),
    ("center_chase", "drop", center_chase, "Pościg od środka", "Centre chase",
     "Światło rozchodzi się od środków na boki, „otwiera” obraz.",
     "Light spreads from the centres to the sides, opening up the picture."),
    ("corner_hop", "drop", corner_hop, "Rogi po kolei", "Corner hop",
     "Punkty charakterystyczne (rogi, końce) zapalają się po kolei co bit, jak ruchome głowy.",
     "Characteristic points (corners, ends) light up one after another on every beat, like moving heads."),
    ("orbit", "drop", orbit, "Krążenie", "Orbit",
     "Trzy światła krążą dookoła, jedno okrążenie na takt.", "Three lights travel around, one lap per bar."),
    ("twin_comets", "drop", twin_comets, "Dwie komety", "Twin comets",
     "Dwie komety w przeciwne strony, spotykają się na „raz” i „trzy”.",
     "Two comets in opposite directions meeting on beats one and three."),
    ("top_bottom", "drop", top_bottom, "Góra-dół", "Top / bottom",
     "Góra i dół na zmianę co bit (na prostej taśmie: końce i środek).",
     "Top and bottom alternate every beat (on a straight strip: ends and centre)."),
    ("random_segments", "drop", random_segments, "Losowe odcinki", "Random segments",
     "Trzy losowe odcinki błyskają na każdy bit jak stroboskopy.",
     "Three random segments flash on every beat like strobes."),
    ("eighth_saw", "drop", eighth_saw, "Piła ósemkowa", "Eighth saw",
     "Dwie fale z ostrym czołem na każdy bit (ósemki).", "Two sharp-fronted waves per beat (eighth notes)."),
    ("scissors", "drop", scissors, "Nożyce", "Scissors",
     "Od rogów do środków, zamykanie na każdy bit.", "From the corners towards the middles, closing on every beat."),
    ("curtain", "drop", curtain, "Kurtyna", "Curtain",
     "Diody zapełniają się od dołu do góry przez takt, na „raz” od nowa.",
     "LEDs fill from the bottom up during a bar and restart on the downbeat."),
    ("bounce", "drop", bounce, "Odbicie", "Bounce",
     "Jasny pas skacze dół-góra w rytm: bity 1 i 3 w górę, 2 i 4 w dół.",
     "A bright band bounces bottom-top: beats 1 and 3 up, 2 and 4 down."),
    ("midpoints", "drop", midpoints, "Środki", "Midpoints",
     "Środki góry i dołu oraz środki boków błyskają na zmianę.",
     "Middles of top/bottom and middles of the sides flash alternately."),
    ("color_wave", "drop", color_wave, "Fala kolorów", "Colour wave",
     "Kolory palety płyną w kółko, jasność pulsuje na bit.", "Palette colours flow around, brightness pulses on the beat."),
    ("sparks", "drop", sparks, "Iskry", "Sparks",
     "Gęste iskry na każdy bit, szybko gasną.", "Dense sparks on every beat, fading fast."),
    ("spiral", "drop", spiral, "Spirala", "Spiral",
     "Dwa ramiona z ogonami, kierunek zmienia się co takt.", "Two arms with tails; direction changes every bar."),
    ("stairs", "drop", stairs, "Schody", "Stairs",
     "Osiem odcinków zapala się po kolei na szesnastki.", "Eight sections light up one after another on sixteenths."),
    ("bar_counter", "drop", bar_counter, "Licznik taktu", "Bar counter",
     "Bit 1 dół, bit 2 boki, bit 3 rogi góry, bit 4 całość — liczy takt.",
     "Beat 1 bottom, 2 sides, 3 top corners, 4 everything - counts the bar."),
    ("halves", "drop", halves, "Połówki", "Halves",
     "Lewa i prawa połowa w dwóch kolorach, zamiana na każdy bit.",
     "Left and right half in two colours, swapping on every beat."),
    ("eighth_flash", "drop", eighth_flash, "Błysk ósemkowy", "Eighth flash",
     "Całość błyska na ósemki, mocniej na bit (krótko, nie męczy).",
     "Everything flashes on eighth notes, stronger on the beat (short, not tiring)."),
    ("color_drift", "calm", color_drift, "Przejazd", "Colour drift",
     "Powolny przejazd kolorów z oddechem co 2 takty. Pasuje zawsze.",
     "Slow colour drift breathing every 2 bars. Always fits."),
    ("slow_comet", "calm", slow_comet, "Wolna kometa", "Slow comet",
     "Jedna kometa z długim ogonem okrąża całość w 4 takty.", "One comet with a long tail makes a lap in 4 bars."),
    ("twinkle", "calm", twinkle, "Gwiazdki", "Twinkle",
     "Rzadkie, łagodnie mrugające punkty w kolorach palety.", "Sparse, softly twinkling points in palette colours."),
    ("breathing", "calm", breathing, "Oddech góra-dół", "Breathing",
     "Góra i dół oddychają na zmianę co 2 takty.", "Top and bottom breathe alternately every 2 bars."),
    ("aurora", "calm", aurora, "Zorza", "Aurora",
     "Miękkie pasy kolorów płyną w dwie strony i przenikają się.",
     "Soft colour bands drift in two directions and blend."),
    ("dripping", "calm", dripping, "Kapanie", "Dripping",
     "Krople spływają z góry w dół, jedna na takt.", "Drops run down from the top, one per bar."),
    ("ripple", "calm", ripple, "Falowanie", "Ripple",
     "Dwie łagodne fale jasności w przeciwne strony, kolory stoją.",
     "Two gentle brightness waves in opposite directions over still colours."),
    ("chase", "buildup", chase, "Pościg", "Chase",
     "Pościg w górę przyspiesza co 2 takty, na końcu stroboskop.",
     "An upward chase speeding up every 2 bars, ending in a strobe."),
    ("rising_bar", "buildup", rising_bar, "Słupek", "Rising bar",
     "Diody zapełniają się od dołu aż do dropu, krawędź miga na ósemki.",
     "LEDs fill from the bottom up until the drop; the edge flickers on eighths."),
    ("vortex", "buildup", vortex, "Wir", "Vortex",
     "Dwa ramiona krążą coraz szybciej.", "Two arms circle faster and faster."),
    ("narrowing", "buildup", narrowing, "Zwężanie", "Narrowing",
     "Świecący pas zwęża się ku górze, błysk na każdy bit.", "The lit band narrows towards the top, flashing on every beat."),
]


def _characters(eid, group):
    key = {"drop": "drop", "calm": "calm", "buildup": "buildup"}[group]
    return [ch for ch in CHARACTERS if eid in MATCHES[ch][key]]


EFFECTS: dict[str, Effect] = {
    d[0]: Effect(d[0], d[1], d[2], {"pl": d[3], "en": d[4]}, {"pl": d[5], "en": d[6]}, _characters(d[0], d[1]))
    for d in _DEFS
}
DROP_EFFECTS = [e for e in EFFECTS if EFFECTS[e].group == "drop"]
CALM_EFFECTS = [e for e in EFFECTS if EFFECTS[e].group == "calm"]
BUILDUP_EFFECTS = [e for e in EFFECTS if EFFECTS[e].group == "buildup"]
GROUPS = {"drop": DROP_EFFECTS, "calm": CALM_EFFECTS, "buildup": BUILDUP_EFFECTS}

assert len(DROP_EFFECTS) == 22 and len(CALM_EFFECTS) == 7 and len(BUILDUP_EFFECTS) == 4
assert all(x in EFFECTS for ch in MATCHES.values() for k in ("drop", "calm", "buildup") for x in ch[k])
assert all(x in PALETTES for ch in MATCHES.values() for x in ch["palettes"])
