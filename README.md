# DropLight

Light show for addressable LEDs (WLED) that **knows the song**. It listens to an audio input, finds beats, bars
and song parts (calm, buildup, pause, drop, groove) and plays programmed looks on the beat. When Home Assistant
tells it which song is playing, DropLight finds the song on YouTube, analyses the whole track in the background
and then hits drops and buildups *ahead of time*. Without a scenario it falls back to live analysis plus a small
AI model (GRU) that recognises drops.

*Pokaz świateł na diodach WLED, który „zna utwór” — opis po polsku: README.pl.md.*

## Quick start

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[scenario]"          # scenario = librosa + yt-dlp + soundfile (song analysis)
python -m droplight --config ~/.config/droplight/config.json --port 8793
```

The first run creates a default config. Open `http://<host>:8793/` for the panel, or edit the config
(`outputs`, `layout`) and `PUT` it to `/api/config` — changes apply without a restart.
The ffmpeg binary (for decoding downloaded audio) is taken from `PATH` or `$DROPLIGHT_FFMPEG`.

## Layouts

- `strip` — a straight horizontal strip (`center` 0..1)
- `frame` — a frame around a TV: `corners` = LED indices (left-bottom, left-top, right-top, right-bottom),
  `bottom_center` = LED index in the middle of the bottom edge
- `groups` — several segments / lamps across one or more outputs; roles `left/right/top/bottom/center/any`,
  `vertical`, `reverse`

Effects use only geometry arrays (`P`, `U`, `H`, `SIDE`, `CORNERS`, `SEG`), so all 33 looks work on every layout.

## REST API

`GET /api/state`, `POST /api/on|off`, `GET|PUT /api/config`, `GET /api/effects`, `POST /api/effects/{id}`,
`POST /api/preview`, `POST /api/test_layout`, `GET /api/geometry`, `GET /api/frame`, `GET /api/audio_devices`,
`POST /api/brightness`, `POST /api/media`, `GET /api/health`.

## Tests

```bash
pip install -e ".[scenario,test]"
pytest                                    # uses a synthetic track
DROPLIGHT_TEST_AUDIO=recording.flac pytest  # or the first 120 s of a real 44.1 kHz recording
```

## License

MIT © 2026 Krystian Gutowski
