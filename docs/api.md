# DropLight REST API

The engine serves a small JSON API on the panel port (default **8793**). Everything the panel and the
Home Assistant integration do goes through it, so you can script DropLight too. CORS is allowed, there is no
login — keep the port inside your home network.

Examples use `192.168.1.50` as the address of the machine running DropLight.

```bash
curl http://192.168.1.50:8793/api/state
curl -X POST http://192.168.1.50:8793/api/on
curl -X POST -H 'Content-Type: application/json' -d '{"value": 128}' http://192.168.1.50:8793/api/brightness
```

Errors are returned as `{"ok": false, "errors": ["..."]}` with HTTP 400 (bad input) or 404 (unknown effect).

## Show

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/health` | – | `{"ok": true}` |
| GET | `/api/state` | – | current state, see below |
| POST | `/api/on` | – | state (show on) |
| POST | `/api/off` | – | state (show off) |
| GET | `/api/learning/export` | `?all=1` (optional: everything, not only new files) | anonymous ZIP of the learning files for sharing (see [Sharing learning data](#sharing-learning-data)); 404 when nothing new; header `X-DropLight-Package` = JSON summary |
| POST | `/api/mark` | `{"note": "..."}` (optional) | snapshot saved to `marks.jsonl` next to the learning folder ("something looks wrong right now": song, position, scripted vs heard part, sync, last 90 s of part changes) |
| POST | `/api/model/update` | – | checks the latest GitHub release for a newer AI model in the background: `{"ok": true, "model": {...}}`, progress in `/api/state`; 409 when `model_path` is set |
| POST | `/api/brightness` | `{"value": 0..255}` | state |
| GET | `/api/dev` | – | only with `dev.enabled`: layer split status, parts model, label count and `timing` = `{"fps", "stalls", "frame_gap_ms", "render_ms", "audio_ms"}` (p50 / p99 / max of the last minute; a stall is a frame gap over 250 ms) |

`GET /api/state`:

```json
{
  "enabled": true,
  "part": "drop",                 // calm | buildup | pause | drop | groove
  "bpm": 128.0,
  "effect": "spiral",
  "palette": "sunset",
  "character": "bass",            // bass | hihat | vocal | null
  "audio_level": 0.42,            // 0..1, input level
  "ai_drop": 0.91,                // 0..1, the AI model's drop probability
  "brightness": 255,
  "song": {
    "title": "Example Song", "artist": "Example Artist",
    "source": "scenario",         // scenario (whole-song analysis) | live
    "synced": true, "confidence": 0.74, "position": 63.2,
    "status": "ready",            // idle | searching | downloading | analyzing | ready | not_found | too_long | error
    "match": {"provider": "ytmusic", "id": "abc123", "title": "Example Song", "artist": "Example Artist",
              "duration": 215.0, "score": 0.93},
    "identified_by": "home_assistant"   // home_assistant | api | spotify | recognition | null
  },
  "sources": {"spotify": false, "recognition": false, "listening": false},
  "model": {
    "status": "loaded",           // loaded | downloading | fallback (chosen file damaged and a lesser one in use, or no model)
    "source": "bundled",          // bundled | downloaded | custom | null (no model: beat rules only)
    "version": "2026.12.23", "progress": null,     // 0..1 while downloading
    "error": null,                // offline | server | checksum | invalid | too_new | disk
    "result": null                // updated | up_to_date
  },
  "version": "0.3.1"
}
```

## Configuration

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/config` | – | the whole config JSON |
| PUT | `/api/config` | the whole config JSON | `{"ok": true}` or `{"ok": false, "errors": [...]}` |
| GET | `/api/audio_devices` | – | `[{"id": "hw:1,0", "name": "USB Audio", "inputs": 2}, ...]` |

Changes from `PUT /api/config` apply at once, without a restart. Config example:

```json
{
  "language": "en",
  "audio": {"device": "default", "backend": "sounddevice", "samplerate": 44100, "gain": 1.0},
  "outputs": [{"name": "TV", "type": "wled_ddp", "host": "192.168.1.60", "port": 4048, "leds": 210, "start": 0}],
  "layout": {
    "type": "frame",
    "strip": {"center": 0.5},
    "frame": {"corners": [3, 35, 108, 140], "bottom_center": 177},
    "groups": []
  },
  "show": {"enabled": false, "brightness": 255, "fps": 40, "disabled_effects": [], "palettes": "all",
           "rotate_bars": 8, "buildup_bars": 4, "silence_off_s": 30},
  "scenario": {"enabled": true, "max_length_s": 1200, "min_confidence": 0.55, "cache_dir": "~/.cache/droplight/scenarios",
               "providers": ["local", "ytmusic", "youtube", "soundcloud"], "prefer_local": true,
               "library_dirs": [], "jellyfin": {"url": "", "api_key": ""}},
  "spotify": {"client_id": "", "poll_s": 3},
  "recognition": {"enabled": false, "acoustid_key": "", "shazam": false, "interval_s": 60, "clip_s": 10, "idle_s": 15},
  "lamps": [{"name": "Left", "type": "blebox", "host": "192.168.1.70", "port": 80, "role": "left", "max_fps": 25}],
  "learning": {"enabled": false, "dir": "~/.local/share/droplight/learning", "max_gb": 2},
  "model_path": "",
  "api": {"port": 8793}
}
```

- `outputs` — WLED controllers. LEDs are numbered globally: the LEDs of the next output follow the previous one.
  `start` skips LEDs at the beginning of that controller's strip.
- `layout.type` — `strip` (straight strip, `center` 0..1), `frame` (frame around a TV: `corners` = LED numbers of
  the left-bottom, left-top, right-top and right-bottom corner, `bottom_center` = LED in the middle of the bottom
  edge) or `groups` (several pieces: `{"name", "output", "from", "to", "role": left|right|top|bottom|center|any,
  "vertical", "reverse"}`).
- `scenario`, `spotify`, `recognition` — see [Music sources](sources.md).
- `lamps` — single-colour lamps: `{"name", "type": "blebox"|"wled"|"udp_rgb", "host", "port", "role":
  "left"|"right"|"center", "max_fps"}`; `wled` lamps also need `"leds"` (LEDs of that controller). Default ports:
  blebox 80, wled 4048. `udp_rgb`: all lamps with the same host:port get one datagram with 3 bytes (RGB) per lamp in
  config order. Optional `"slow": true|false` (default true for blebox / udp_rgb): flashes hold full brightness for
  1/3 beat, for lamps that react slowly.
- `learning` — record features of songs played with a synced scenario (see [Learning files](#learning-files)).
- `model_path` — your own AI model file (`model_live.npz`); empty = the model that comes with DropLight or a newer one
  downloaded with `POST /api/model/update`.

## Effects and layout

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/effects` | – | `[{"id", "group", "name": {"pl","en"}, "description": {"pl","en"}, "character": [...], "enabled"}]` |
| POST | `/api/effects/{id}` | `{"enabled": true\|false}` | that effect's entry (same fields as in the list) |
| POST | `/api/preview` | `{"effect": "spiral", "seconds": 10, "bpm": 128}` | `{"ok": true, "effect": "spiral", "seconds": 10}` — plays one effect on the LEDs with an artificial beat; `{"effect": "stop"}` ends it |
| POST | `/api/test_layout` | – | `{"ok": true, "seconds": N}` — lights the characteristic points (corners, ends) one by one, runs along the LEDs in order, then lights each lamp |
| GET | `/api/geometry` | – | `{"n": 210, "xy": [[x, y], ...], "corners": [...]}` — LED positions for drawing (0..1, y down) |
| GET | `/api/frame` | – | `{"rgb": "<base64 of n*3 bytes>", "n": 210, "lamps": ["ff00c8", "000000"]}` — the current frame; `lamps` = colour of each lamp (hex, config order) |

The full list of effects is in [effects.md](effects.md).

## What is playing

`POST /api/media` tells DropLight the current song. The Home Assistant integration sends it every few seconds;
you can send it from anything else.

```json
{"title": "Example Song", "artist": "Example Artist", "duration": 215.0,
 "position": 63.2, "position_updated_at": 1767225600.0,
 "state": "playing",              // playing | paused | idle | off
 "content_id": "", "entity_id": "media_player.living_room",
 "url": "",                       // optional: file path, file://, http(s), YouTube / YouTube Music / SoundCloud link
 "isrc": "",                      // optional
 "source": "api"}                 // optional: home_assistant | api | spotify | recognition
```

Answer: `{"ok": true}`. For a new song DropLight looks for its audio (your files first, then the services in
`scenario.providers`), analyses the whole track and then lines it up with what it hears.

## Spotify (now-playing without Home Assistant)

| Method | Path | Body | Answer |
|---|---|---|---|
| POST | `/api/spotify/auth_url` | `{"client_id": "..."}` (optional, saved to config) | `{"ok": true, "url": "https://accounts.spotify.com/authorize?...", "redirect_uri": "http://127.0.0.1:8899/callback"}` |
| POST | `/api/spotify/callback` | `{"url": "<the full address after logging in>"}` | `{"ok": true, "configured", "connected", ...}` |
| GET | `/api/spotify/status` | – | `{"configured", "connected", "redirect_uri", "last_error", "last_poll", "client_id"}` |
| POST | `/api/spotify/disconnect` | – | `{"ok": true, ...status}` |

## Recognition by sound

| Method | Path | Answer |
|---|---|---|
| GET | `/api/recognition/status` | `{"enabled", "recognizers": [{"name": "acoustid", "official": true, "available": true}, {"name": "shazam", "official": false, "available": false}], "last_attempt", "last_error", "last_result"}` |

Recognition is switched on in the config (`recognition.enabled`), see [Music sources](sources.md).

## Learning files

With `learning.enabled` the engine writes to `learning.dir` (never audio, only features):

- `live_<date>_<id>.npz` — one per play of a song whose scenario stayed synced (confidence ≥ 0.5) for at least
  60 s; the same song again within 24 h is only saved when it is a different stretch of it.
- `orig_<id>.npz` — features of the original track the scenario was built from (once per song; only for songs
  analysed while learning was on).
- `index.json` — what was saved when (used for the 24 h rule). The folder is capped at `max_gb`: oldest files go
  first.

| Key | Type | Meaning |
|---|---|---|
| `logmel` | float16 [64, T] | log1p(mel power): 64 bands 30 Hz–11 kHz, 22 050 Hz, window 2048, hop 512 (≈ 23 ms). Live files use the live model's front end (44.1 kHz input low-pass filtered and decimated to 22 050 Hz, periodic Hann window, the model's `mel_fb` = librosa slaney mel filters), equivalent to `librosa.feature.melspectrogram(sr=22050, n_fft=2048, hop_length=512, n_mels=64, fmin=30, fmax=11000)`. |
| `beats` | int32 [B] | frame index of each beat (song beats mapped through the sync offset) |
| `lab` | int64 [B] | part per beat from the scenario: 0 calm, 1 build-up, 2 pause, 3 drop |
| `za` | int64 [B] | beats to the next drop start: 0 ≤4, 1 ≤8, 2 ≤16, 3 later / none |
| `kind` | str | `live` (input audio) or `orig` (original track) |
| `title`, `artist`, `provider`, `id` | str | the song and where its audio for the scenario came from |
| `tempo`, `offset_s`, `confidence`, `dl`, `date` | | BPM, song time of frame 0 [s], mean sync confidence, length [s], ISO date |

`/api/state` also reports `"lamps": <count>` and `"learning": {"enabled", "recording", "last_saved", "share": {"files", "mb", "new_files", "new_mb"}}`.

## Sharing learning data

Opt-in and manual: nothing is ever sent automatically. In the panel (**Settings → Help improve the model**) the user
turns on `learning.enabled`, and later downloads a package (`GET /api/learning/export`) and attaches it to a
GitHub issue (template "Learning data"). The ZIP holds:

- `live_<id>.npz` / `orig_<id>.npz`: `logmel`, `beats`, `lab`, `za`, `kind`, `tempo`, `offset_s`, `confidence`, `dl`,
  `provider`, `month` (YYYY-MM). `<id>` is a salted hash of the song id (random salt per install, stored in
  `learning.dir/.share_salt`), so songs are never named, but the live and original file of one song pair up.
- `labels.jsonl` (when the Dev tab labels exist): `id` (same hash), `part`, `song_t`, `synced`, `scenario_part`,
  `live_part`, `bpm`.
- `manifest.json`: `format`, `droplight` version, counts, `left_for_next`.

Titles, artists, file names, exact dates, addresses and audio are never included. Newest songs first, up to 24 MB per
package; exported files are remembered (`exported.json`, `exported_labels`), so the next package holds only new ones.
