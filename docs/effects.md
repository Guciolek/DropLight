# Effects / Efekty

All 33 looks DropLight can play, generated from `droplight/effects.py`. Every look uses only the layout geometry, so it works on a strip, a TV frame and on groups of lamps. You can switch each one off in the **Effects** tab of the panel (or `POST /api/effects/{id}`).

Wszystkie efekty DropLight (z `droplight/effects.py`). Każdy działa na taśmie, ramce i grupach lamp; każdy można wyłączyć w zakładce **Efekty** panelu.

- **Group / grupa** — the song part the look is used in: *Drop* (also groove), *Calm* (calm parts and pauses), *Build-up* (the bars before a drop).
- **Character / charakter** — the sound the look fits best. When the music is dominated by bass, hi-hats or vocals, matching looks are picked more often (bass = bas, hi-hat = talerze, vocal = wokal).

## Drop / Drop (22)

| id | English | Polski | Character / charakter | Description | Opis |
|---|---|---|---|---|---|
| `wave_up` | Wave up | Fala w górę | bass / bas | A wave rises from the bottom on every beat, as if the bass kicked the light up. | Fala z dołu do góry na każdy bit, jakby bas wybijał światło. |
| `wave_down` | Wave down | Fala w dół | vocal / wokal | A wave flows down from the top on every beat; calmer than the upward wave. | Fala spływa z góry na każdy bit, spokojniejsza od fali w górę. |
| `alternating_sides` | Alternating sides | Boki na zmianę | bass / bas | Left and right side flash alternately on every beat. | Lewa i prawa strona błyskają na zmianę co bit. |
| `beat_pulse` | Beat pulse | Puls co bit | bass / bas | All LEDs flash on every beat. The simplest and strongest look. | Wszystkie diody błyskają na każdy bit. Najprostszy i najmocniejszy. |
| `center_chase` | Centre chase | Pościg od środka | vocal / wokal | Light spreads from the centres to the sides, opening up the picture. | Światło rozchodzi się od środków na boki, „otwiera” obraz. |
| `corner_hop` | Corner hop | Rogi po kolei | bass / bas | Characteristic points (corners, ends) light up one after another on every beat, like moving heads. | Punkty charakterystyczne (rogi, końce) zapalają się po kolei co bit, jak ruchome głowy. |
| `orbit` | Orbit | Krążenie | hi-hat / talerze, vocal / wokal | Three lights travel around, one lap per bar. | Trzy światła krążą dookoła, jedno okrążenie na takt. |
| `twin_comets` | Twin comets | Dwie komety | hi-hat / talerze, vocal / wokal | Two comets in opposite directions meeting on beats one and three. | Dwie komety w przeciwne strony, spotykają się na „raz” i „trzy”. |
| `top_bottom` | Top / bottom | Góra-dół | bass / bas | Top and bottom alternate every beat (on a straight strip: ends and centre). | Góra i dół na zmianę co bit (na prostej taśmie: końce i środek). |
| `random_segments` | Random segments | Losowe odcinki | hi-hat / talerze | Three random segments flash on every beat like strobes. | Trzy losowe odcinki błyskają na każdy bit jak stroboskopy. |
| `eighth_saw` | Eighth saw | Piła ósemkowa | hi-hat / talerze | Two sharp-fronted waves per beat (eighth notes). | Dwie fale z ostrym czołem na każdy bit (ósemki). |
| `scissors` | Scissors | Nożyce | hi-hat / talerze | From the corners towards the middles, closing on every beat. | Od rogów do środków, zamykanie na każdy bit. |
| `curtain` | Curtain | Kurtyna | bass / bas | LEDs fill from the bottom up during a bar and restart on the downbeat. | Diody zapełniają się od dołu do góry przez takt, na „raz” od nowa. |
| `bounce` | Bounce | Odbicie | vocal / wokal | A bright band bounces bottom-top: beats 1 and 3 up, 2 and 4 down. | Jasny pas skacze dół-góra w rytm: bity 1 i 3 w górę, 2 i 4 w dół. |
| `midpoints` | Midpoints | Środki | bass / bas | Middles of top/bottom and middles of the sides flash alternately. | Środki góry i dołu oraz środki boków błyskają na zmianę. |
| `color_wave` | Colour wave | Fala kolorów | vocal / wokal | Palette colours flow around, brightness pulses on the beat. | Kolory palety płyną w kółko, jasność pulsuje na bit. |
| `sparks` | Sparks | Iskry | hi-hat / talerze | Dense sparks on every beat, fading fast. | Gęste iskry na każdy bit, szybko gasną. |
| `spiral` | Spiral | Spirala | hi-hat / talerze, vocal / wokal | Two arms with tails; direction changes every bar. | Dwa ramiona z ogonami, kierunek zmienia się co takt. |
| `stairs` | Stairs | Schody | hi-hat / talerze | Eight sections light up one after another on sixteenths. | Osiem odcinków zapala się po kolei na szesnastki. |
| `bar_counter` | Bar counter | Licznik taktu | bass / bas | Beat 1 bottom, 2 sides, 3 top corners, 4 everything - counts the bar. | Bit 1 dół, bit 2 boki, bit 3 rogi góry, bit 4 całość — liczy takt. |
| `halves` | Halves | Połówki | bass / bas | Left and right half in two colours, swapping on every beat. | Lewa i prawa połowa w dwóch kolorach, zamiana na każdy bit. |
| `eighth_flash` | Eighth flash | Błysk ósemkowy | hi-hat / talerze | Everything flashes on eighth notes, stronger on the beat (short, not tiring). | Całość błyska na ósemki, mocniej na bit (krótko, nie męczy). |

## Calm / Spokojnie (7)

| id | English | Polski | Character / charakter | Description | Opis |
|---|---|---|---|---|---|
| `color_drift` | Colour drift | Przejazd | bass / bas, vocal / wokal | Slow colour drift breathing every 2 bars. Always fits. | Powolny przejazd kolorów z oddechem co 2 takty. Pasuje zawsze. |
| `slow_comet` | Slow comet | Wolna kometa | vocal / wokal | One comet with a long tail makes a lap in 4 bars. | Jedna kometa z długim ogonem okrąża całość w 4 takty. |
| `twinkle` | Twinkle | Gwiazdki | hi-hat / talerze | Sparse, softly twinkling points in palette colours. | Rzadkie, łagodnie mrugające punkty w kolorach palety. |
| `breathing` | Breathing | Oddech góra-dół | bass / bas | Top and bottom breathe alternately every 2 bars. | Góra i dół oddychają na zmianę co 2 takty. |
| `aurora` | Aurora | Zorza | vocal / wokal | Soft colour bands drift in two directions and blend. | Miękkie pasy kolorów płyną w dwie strony i przenikają się. |
| `dripping` | Dripping | Kapanie | hi-hat / talerze | Drops run down from the top, one per bar. | Krople spływają z góry w dół, jedna na takt. |
| `ripple` | Ripple | Falowanie | bass / bas | Two gentle brightness waves in opposite directions over still colours. | Dwie łagodne fale jasności w przeciwne strony, kolory stoją. |

## Build-up / Rozkręcanie (4)

| id | English | Polski | Character / charakter | Description | Opis |
|---|---|---|---|---|---|
| `chase` | Chase | Pościg | hi-hat / talerze, vocal / wokal | An upward chase speeding up every 2 bars, ending in a strobe. | Pościg w górę przyspiesza co 2 takty, na końcu stroboskop. |
| `rising_bar` | Rising bar | Słupek | bass / bas, vocal / wokal | LEDs fill from the bottom up until the drop; the edge flickers on eighths. | Diody zapełniają się od dołu aż do dropu, krawędź miga na ósemki. |
| `vortex` | Vortex | Wir | hi-hat / talerze, vocal / wokal | Two arms circle faster and faster. | Dwa ramiona krążą coraz szybciej. |
| `narrowing` | Narrowing | Zwężanie | bass / bas | The lit band narrows towards the top, flashing on every beat. | Świecący pas zwęża się ku górze, błysk na każdy bit. |

_Regenerate this table after changing effects:_ `python docs/gen_effects.py > docs/effects.md`

