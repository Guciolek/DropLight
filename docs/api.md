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
| POST | `/api/brightness` | `{"value": 0..255}` | state |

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
  "version": "0.1.0"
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
  "scenario": {"enabled": true, "max_length_s": 1200, "cache_dir": "~/.cache/droplight/scenarios",
               "providers": ["local", "ytmusic", "youtube", "soundcloud"], "prefer_local": true,
               "library_dirs": [], "jellyfin": {"url": "", "api_key": ""}},
  "spotify": {"client_id": "", "poll_s": 3},
  "recognition": {"enabled": false, "acoustid_key": "", "shazam": false, "interval_s": 60, "clip_s": 10, "idle_s": 15},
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

## Effects and layout

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/effects` | – | `[{"id", "group", "name": {"pl","en"}, "description": {"pl","en"}, "character": [...], "enabled"}]` |
| POST | `/api/effects/{id}` | `{"enabled": true\|false}` | that effect's entry (same fields as in the list) |
| POST | `/api/preview` | `{"effect": "spiral", "seconds": 10, "bpm": 128}` | `{"ok": true, "effect": "spiral", "seconds": 10}` — plays one effect on the LEDs with an artificial beat; `{"effect": "stop"}` ends it |
| POST | `/api/test_layout` | – | `{"ok": true, "seconds": N}` — lights the characteristic points (corners, ends) one by one, then runs along the LEDs in order |
| GET | `/api/geometry` | – | `{"n": 210, "xy": [[x, y], ...], "corners": [...]}` — LED positions for drawing (0..1, y down) |
| GET | `/api/frame` | – | `{"rgb": "<base64 of n*3 bytes>", "n": 210}` — the current frame |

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
