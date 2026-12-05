# Music sources

DropLight plays a "scripted" show when it knows the song: it analyses the **whole track** in advance (beats,
calm parts, build-ups, drops), then lines that analysis up with what the audio input hears. This page explains
where DropLight learns **what** is playing and where it gets the **audio** of that song.

```
what is playing?                         where is the audio?                    live alignment
Home Assistant ─┐                        1. your files / Jellyfin ──┐
Spotify ────────┼─> /api/media ─> match ─> 2. YouTube Music ───────┼─> analyse ─> cache ─> lock to the input
recognition ────┘                        3. YouTube                 │
                                          4. SoundCloud ─────────────┘
```

## 1. What is playing

| Source | How | Notes |
|---|---|---|
| Home Assistant | the DropLight integration forwards the selected `media_player` | works with anything HA sees: Spotify, Music Assistant, Sonos, AirPlay, TVs… |
| `POST /api/media` | any script or app | fields below |
| Spotify | Settings → Music sources → Spotify | no Home Assistant needed; polls every 3 s |
| Recognition by sound | Settings → Music sources → Recognition | when nothing else reports the song; off by default |

`POST /api/media` body:

```json
{"title": "Song", "artist": "Artist", "duration": 215.0, "position": 12.5, "position_updated_at": 1733400000.0,
 "state": "playing", "content_id": "", "url": "", "isrc": "", "source": "api"}
```

- `url` / `content_id` may point straight at the audio: a local path, `file://` URL, http(s) stream
  (Jellyfin, Plex, Music Assistant), a YouTube / YouTube Music id or URL, or a SoundCloud URL.
- `isrc` (when known) makes matching almost certain.
- `position` is optional. Without it DropLight searches the whole song for the place that matches the input.

`GET /api/state` shows `song.identified_by` (`home_assistant`, `api`, `spotify`, `recognition`) and
`song.match = {provider, id, title, artist, duration, score}` — where the analysed audio came from.

## 2. Where the audio comes from

Configured in **Settings → Music sources** (`scenario` section of the config):

```json
"scenario": {
  "providers": ["local", "ytmusic", "youtube", "soundcloud"],
  "prefer_local": true,
  "library_dirs": ["/music"],
  "jellyfin": {"url": "http://jellyfin.local:8096", "api_key": "..."}
}
```

Sources are tried in `providers` order; the first one with an accepted candidate wins. When a download fails
(blocked video, login required), the next source is tried.

**Matching.** Every search result gets a score 0..1 from:
- length: within ±3 s is a strong match, up to ±6 s weak, more = rejected,
- title and artist words (accents, punctuation, "official video" etc. ignored),
- version words: a radio edit never matches an extended mix, a remix / live / cover / slowed version is
  rejected unless the player asked for it,
- ISRC: the same ISRC is (almost) a guaranteed match.

### Your files (`local`)
- `library_dirs`: folders scanned for MP3, FLAC, M4A, OGG, OPUS, WAV…; title / artist / ISRC / length are read
  from tags (mutagen). Untagged files: name them `Artist - Title.ext`. The index is cached next to the scenarios
  and refreshed at most every 5 minutes (only new or changed files are read).
- `prefer_local`: your files are checked first even when the player reported a YouTube id.
- **Jellyfin**: server URL + API key (Jellyfin Dashboard → API Keys). DropLight searches by title and streams the
  original file from your server.
- **Plex / Music Assistant**: there is no Plex search; send the stream URL in `url` (or let the player put it in
  `content_id`) and DropLight analyses it directly.

Best quality, no third-party service involved.

### YouTube Music, YouTube (`ytmusic`, `youtube`)
YouTube Music song search (`ytmusicapi`, falling back to yt-dlp) gives the studio versions with exact lengths;
plain YouTube search (yt-dlp) finds the rest. Install: `pip install "droplight[scenario]"` (+ `ffmpeg`).

### SoundCloud (`soundcloud`)
yt-dlp `scsearch`. Many club remixes and bootlegs exist only there. A SoundCloud URL in `url` / `content_id`
is used directly.

## 3. Spotify (now-playing without Home Assistant)

DropLight reads only what is playing (title, artists, length, position, ISRC) through the Spotify Web API — it
never accesses Spotify audio; the audio for the analysis comes from the sources above.

1. Go to <https://developer.spotify.com/dashboard> and log in (accept the developer terms).
2. **Create app**: any name / description, e.g. "DropLight".
3. **Redirect URI**: exactly `http://127.0.0.1:8899/callback` (Spotify does not accept `localhost`).
4. Tick **Web API**, save.
5. Copy the **Client ID** (no client secret is needed — DropLight uses Authorization Code + PKCE) into
   Settings → Music sources → Spotify.
6. Click **Connect Spotify**, log in and allow access. The browser then shows "unable to connect to 127.0.0.1" —
   expected. Copy the whole address from the address bar and paste it into the panel → **Finish connecting**.
7. Listening on another account than the app owner's? Add it under the app's **User Management**.

The refresh token is stored in `spotify_token.json` next to the config file (permissions 600). **Disconnect**
deletes it. API: `POST /api/spotify/auth_url {client_id}`, `POST /api/spotify/callback {url}`,
`GET /api/spotify/status`, `POST /api/spotify/disconnect`.

## 4. Recognition by sound

When no player has reported a song for 15 s and no scenario is running, DropLight records ~10 s from the audio
input and asks a recognizer. It re-checks every 60 s (the song may have changed) and when the sync is lost; at
most one request per 20 s and 40 per hour, backing off when nothing is found.

```json
"recognition": {"enabled": false, "acoustid_key": "", "shazam": false, "interval_s": 60, "clip_s": 10, "idle_s": 15}
```

- **AcoustID** (official): free application key from <https://acoustid.org/new-application>, needs `fpcalc`
  (`chromaprint` / `libchromaprint-tools` package) and `pip install "droplight[recognition]"`. Chromaprint is
  built for whole files, so it mostly recognises a song from its beginning.
- **Shazam via shazamio** (unofficial, off by default): recognises any part of a song and also tells the
  position, but it is a reverse-engineered API — it can stop working at any time and using it may break
  Shazam / Apple terms. Enable it only if you accept that.

Without a position from the recognizer DropLight searches the whole analysed song; when a 16 s window matches
several places (repeated choruses) it keeps the candidates and picks the one that keeps matching.

## Legal notes

- Downloading audio from **YouTube** or **SoundCloud** is against their terms of service. DropLight only keeps
  the analysis (a few kB of numbers per song), never the audio, but the download itself is your
  responsibility. Prefer your own files / media server where you can — it is also better quality.
- **Spotify**: only the Web API "currently playing" endpoint is used, with your own developer app, within the
  Spotify Developer Terms. No Spotify audio is accessed.
- **Shazam** support uses an unofficial API (see above).
- **AcoustID** is an open service; follow its usage rules (one request per second at most, which DropLight
  stays far below).
