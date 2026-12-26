<p align="center"><img src="docs/img/logo.svg" width="140" alt="DropLight logo"></p>

# DropLight

**English** · [Polski](README.pl.md)

[![buycoffee.to](https://img.shields.io/badge/buycoffee.to-guciolek-ffbf00?logo=buymeacoffee&logoColor=black)](https://buycoffee.to/guciolek)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-guciolek-ffdd00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/guciolek)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

**A light show for your WLED LEDs that knows the song.**

<!-- TODO: replace this screenshot with a GIF of the real show (docs/img/demo.gif) and add a link to the video with sound. -->
![LED preview in the DropLight panel: a frame of LEDs around a TV](docs/img/live-en.png)

*The live LED preview in the web panel.* · ⚠️ The show uses flashing lights.

Most music-reactive lights react *after* the drop. DropLight finds out which song is playing, analyses the
**whole track** in advance and plans the show, so the build-up ends right on the drop. If the song is unknown, it
follows the beat live, and a small AI model trained on club music guesses the song parts and drops.

**You need:** a WLED controller with an addressable LED strip, a Raspberry Pi 4/5 or another Linux machine, and a
sound input (a USB microphone is enough). Home Assistant is optional.

**DropLight has two parts:**

1. **The engine** is a Linux service that runs the show. Install it first: [Quick start](#quick-start).
2. **The Home Assistant integration** (optional) tells the engine what is playing and adds the controls. It does not
   work without the engine:

   [![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Guciolek&repository=DropLight&category=integration)

> **AI disclosure:** most of the code was written with an AI coding assistant. The author tests it at home on real LEDs.

## Features

- **Song scenarios** — whole-track analysis (beats, bars, calm / build-up / pause / drop / groove), cached as a
  few kB of numbers per song and lined up with the live input.
- **Live fallback** — beat and bar tracking plus a small AI model (six small networks voting together) that
  spots drops in songs it has never seen: about 93 % of drop beats and 70 % of the other beats right in our test
  (29 recordings from one room; other rooms may differ).
- **33 effects** for drops, calm parts and build-ups, picked to match the sound (bass, hi-hats or vocals) and
  changed every few bars. Any of them can be switched off. Full list: [docs/effects.md](docs/effects.md).
- **Any layout** — a straight strip, a frame around a TV, or several pieces / lamps on one or more WLED
  controllers. Effects are drawn on the shape of your layout, so all of them work everywhere.
- **Web panel** in English and Polish: live preview of your LEDs, settings, effect list, layout test.
- **Home Assistant integration** (Marketplace / HACS): tells DropLight what your media players are playing, and gives you
  entities to switch the show on/off, set the brightness and see the current part and song.
- Works **without Home Assistant** too: Spotify account link or recognition by sound.
- Runs on a **Raspberry Pi 4/5** or any Linux PC / virtual machine; installer script and Docker image.

## How it knows the song

DropLight needs two things: **what** is playing, and the **audio** of that song for the analysis.

**What is playing** (any of these):

| Source | Notes |
|---|---|
| Home Assistant media player | the best option: works with anything HA sees — Spotify, Music Assistant, Sonos, AirPlay, smart TVs… |
| Spotify | your own free Spotify developer app, linked in the panel; no Home Assistant needed |
| Recognition by sound | for radio, vinyl or TV; AcoustID (official) or Shazam (unofficial, off by default) |
| `POST /api/media` | from any script or app |

**Where the audio for the analysis comes from** (tried in the order you choose):

1. your own music files or a Jellyfin server (best quality, no terms-of-service issues),
2. YouTube Music,
3. YouTube,
4. SoundCloud (many club remixes exist only there).

The audio is deleted right after the analysis; only the numbers are kept. Details, matching rules and the
Spotify / recognition setup: [docs/sources.md](docs/sources.md).

## How is it different?

| Project | Knows the song ahead | Works with any song, no preparation | Hardware |
|--|--|--|--|
| **DropLight** | ✅ full-track scenario, synced to what it hears | ✅ HA player, Spotify or recognition by sound | any WLED |
| LedFx, WLED AudioReactive, LedSync, WLED Audio Sync | ❌ live reaction only | ✅ | WLED and others |
| Philips Hue Sync, Govee, Nanoleaf music modes | ❌ live reaction only | ✅ | their own lights |
| HA-liday Show, Lumora, xLights | ✅ | ❌ you load a song file and design/generate a show for it | WLED and others |
| SpotFX (Spotify + LedFx) | ✅ after the song was played once | ❌ rules are built by hand | via LedFx |
| MaestroDMX | ❌ live analysis | ✅ | DMX fixtures, ~900 € device |

## Hardware

- **LEDs:** any WLED controller (ESP32 recommended) with an addressable LED strip. DropLight sends frames with
  the DDP protocol (UDP port 4048), which WLED supports out of the box. Several controllers can be combined.
- **Computer:** Raspberry Pi 4 or 5, or any Linux PC / VM (x86-64 or ARM64) with Python 3.11 or newer, in the
  same network as the WLED controllers.
- **Audio input** — DropLight has to hear the music:

  | Input | Pros | Cons |
  |---|---|---|
  | USB microphone | cheap, works with any source | also hears the room (voices, noise); place it near a speaker |
  | Line-in (USB sound card) | clean signal | needs an audio output to tap (amplifier, mixer, DAC) |
  | HDMI audio grabber / extractor | clean signal from a TV, console or streaming box | adds some delay; TV sound processing may flatten the dynamics |

  Choose the input in **Settings → Sound**.

## Quick start

You need a computer with Debian, Ubuntu or Raspberry Pi OS (a Raspberry Pi 4/5 is enough), in the same network as
your WLED lights, and a sound input, for example a USB microphone.

1. **Open a terminal** on that computer, paste this line and press Enter. It takes a few minutes:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/Guciolek/DropLight/main/install.sh | sudo bash
   ```

2. **Open the address it shows at the end** in a browser on your phone or computer, for example
   `http://192.168.1.50:8793/`.
3. **In Settings**, enter the address of your WLED and the number of LEDs, choose the sound input and press **Save
   settings**.
4. **On the Live tab, press the big button** and play some music.

That is all: the AI model is already included, there is nothing to download or copy. To update DropLight later, paste
the same line again; your settings stay.

**Proxmox:** create a Debian or Ubuntu container, open its console and run `apt update && apt install -y curl`, then the
line from step 1 without the word `sudo`. The container also needs access to the sound input of the host
(`/dev/snd`).

### AI model

**Settings → AI model** shows whether the model works. The **Download / update model** button checks GitHub for a newer
one, verifies the file (SHA-256) and switches to it without a restart; a damaged file is rejected and the current model
stays. If no model works at all, the lights still follow the beat and DropLight tries to download the model by itself.

### Installer details

The installer adds the system packages, puts DropLight in `/opt/droplight`, creates the `droplight` service user
(member of the `audio` group), the config file `/etc/droplight/config.json` and the `droplight` systemd service. From a
copy of this repository: `sudo ./install.sh`.

- Options: `--port N`, `--recognition` (recognition-by-sound extras), `--layers` (song layers + verse model, see
  below), `--no-scenario`, `--no-start`,
  `--source <path or git URL>`. Help: `bash install.sh --help`. With the one-line install, put them at the end:
  `... | sudo bash -s -- --recognition`.
- Remove: `sudo bash install.sh --uninstall` (add `--purge` to also delete the config and the song cache).
- Logs: `journalctl -u droplight -f`.

Requires Python 3.11+: Debian 12, Ubuntu 24.04, Raspberry Pi OS Bookworm or newer.

### Docker

```bash
git clone https://github.com/Guciolek/DropLight && cd DropLight && docker compose up -d
```

The compose file uses host networking (the easiest way to reach WLED), passes `/dev/snd` for the audio input
and keeps the config and song cache in `./config`. The AI model is in the image. Then open
`http://<machine-ip>:8793/`.

### Python (for development)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[scenario,test]"
python -m droplight --config ~/.config/droplight/config.json --port 8793
pytest -q                      # tests use a synthetic track
```

Needs `ffmpeg` and the PortAudio library (`portaudio19-dev`) on the system. The panel can be developed without
the engine: `python droplight/web/dev/mock_server.py` serves it with fake data.

## First setup in the panel

Open `http://<machine-ip>:8793/` and go to **Settings**.

![Settings](docs/img/settings-en.png)

1. **LED controllers (WLED)** — enter the IP address of your WLED controller (e.g. `192.168.1.60`), keep port
   `4048` and enter the **number of LEDs**. Several controllers? Add them all; their LEDs are numbered one after
   another. *First LED on controller* skips LEDs at the start of a strip.
2. **LED layout** — tell DropLight how the LEDs are placed:
   - **Straight strip** — one strip, e.g. along a shelf. *Strip center* says where its middle is
     (0.5 = halfway).
   - **Frame around TV** — a strip going round a TV or a mirror. Enter the LED numbers at the four corners
     (bottom left, top left, top right, bottom right) and the LED in the middle of the bottom edge. The strip may
     start anywhere and run in either direction.
   - **Several pieces / lamps** — separate pieces, e.g. two lamps by the sofa and a strip behind the TV. For each
     piece set the controller, the LED range, its place (left, right, top, bottom, centre), whether it stands
     upright, and whether it runs the other way.
3. **Save settings**, press **Test layout** and watch the LEDs: the corners (or strip ends / piece centres)
   light up one by one in the order above, then a light runs along the LEDs. If the order or direction is wrong,
   correct the LED numbers.
4. **Sound** — choose the audio input (USB microphone, sound card, HDMI grabber). Play some music and check that
   the **Input level** bar on the **Live** tab moves. If it hardly moves, raise **Gain**.
5. **Brightness** — the slider at the top. Also set WLED's own current limiter (WLED → Config → LED Preferences)
   to match your power supply; it protects the hardware whatever DropLight sends.
6. Back on **Live**, press the big button to switch the show on.

Optional: **Lamps** (single-colour lamps next to the LEDs, see below), **Music sources** (your music folders,
Jellyfin, Spotify, recognition by sound) — see
[docs/sources.md](docs/sources.md). In the **Effects** tab you can preview each effect on your LEDs and switch
off the ones you do not like.

## Lamps

Single-colour lamps (e.g. two lamps in the corners of the room) can play along with the LEDs. Add them in
**Settings → Lamps** with a name, type, address and place (left, right or centre):

| Type | For | How |
|---|---|---|
| `blebox` | BleBox wLightBox / pixelBox | HTTP `POST /api/rgbw/set` (port 80). Requests run in the background, at most `max_fps` (25) per second, unchanged colours are not re-sent; the lamp's colour from before the show comes back when the show stops. |
| `wled` | a WLED controller used as one lamp | DDP (port 4048), all `leds` LEDs get the same colour. |
| `udp_rgb` | your own bridge | one UDP packet per frame with 3 bytes (R, G, B) per lamp, for all `udp_rgb` lamps with the same address and port, in list order. |

What the lamps do: in calm parts a slow colour wave (left and right in opposite phase, 35–65 % brightness); in a
build-up they flash alternately, faster and faster, brighter and whiter; in the drop they flash on every beat —
beats 1 and 3 left, 2 and 4 right, beat 1 both — in palette colours that change every bar, with a white flash
at the drop entry; in a pause they are off. HTTP lamps react slower than LED strips, so their flashes hold full
brightness for a third of a beat. The brightness slider applies to the lamps too. The live preview draws the lamps
as bars beside the LEDs, and **Test layout** lights them one by one after the LEDs.

Config example: `"lamps": [{"name": "Left", "type": "blebox", "host": "192.168.1.70", "role": "left"},
{"name": "Right", "type": "blebox", "host": "192.168.1.71", "role": "right"}]`.

## Song layers and the verse model (optional)

Installed with `sudo ./install.sh --layers` (PyTorch for CPU + Demucs, about 1 GB on disk, 2 GB+ RAM recommended).
DropLight then splits each song into drums / bass / vocals / other, a piece at a time starting where the song
is playing (songs already in the cache are split while nothing plays). The layers give a better picture of the
song's parts, and a small trained network shipped with DropLight finds the **sung verse inside the loud parts**:
those beats play with the calmer "groove" look, while build-ups and drops stay where they were. Settings:
`"layers": {"enabled": true, "threads": 4}` and `"parts_model": {"enabled": true, "path": "", "verse_threshold": 0.5}`
(empty `path` = the shipped model; a replaced model file is picked up without a restart). Without PyTorch both are
simply skipped.

## Learning from what plays (optional)

With `"learning": {"enabled": true, "dir": "~/.local/share/droplight/learning", "max_gb": 2}` DropLight keeps
features of the songs that played while a scenario was synced (confidence ≥ 0.5 for at least 60 s): the log-mel
spectrogram of the input (never the audio itself), the song's beats and the part of the song at each beat. One
file per play, plus the original track's features when available; the folder never grows over `max_gb`. These
files can be used to retrain the AI model on your own room's sound. A retrained model is loaded from
`"model_path"` (empty = the model that comes with DropLight). Details: [docs/api.md](docs/api.md#learning-files).

**Share it (optional, thank you!):** in the panel, **Settings → Help improve the model** shows what was collected and
gives you an anonymous package to download (no audio, titles, artists or exact dates). Attach it to a
[GitHub issue](https://github.com/Guciolek/DropLight/issues/new?template=learning-data.yml); data from other rooms,
microphones and grabbers is what the model needs most. Nothing is ever sent automatically.

## Home Assistant

**Home Assistant 2026.11 or newer** (built-in Marketplace):

1. **Settings → Marketplace** → search for **DropLight**.
2. Select **Install** — you land straight in the setup (step 3), no restart needed.

**Older Home Assistant** with [HACS](https://hacs.xyz): HACS → search for **DropLight** → **Download**, then
restart Home Assistant.

If DropLight doesn't show up in the search (the catalog can take a few hours to refresh), add it by hand:
Marketplace → **Add from link**, or HACS → ⋮ (top right) → **Custom repositories**, with
`https://github.com/Guciolek/DropLight` (type **Integration** in HACS).

3. **Settings → Devices & services → Add integration → DropLight**. Enter the host (address of the machine
   running DropLight, e.g. `192.168.1.50`) and port `8793`.
4. Open the integration's **Configure** and choose the **media players** DropLight should follow. If several are
   selected, the one that is playing wins.

From now on the title, artist, length and position of the playing song go to DropLight, which prepares the
scenario by itself.

Entities:

| Entity | What it does |
|---|---|
| `switch` Show | show on / off |
| `number` Brightness | 0–255 |
| `button` Test layout | runs the layout test |
| `sensor` Part | calm / build-up / pause / drop / groove |
| `sensor` Effect | current effect (attributes: palette, character) |
| `sensor` BPM | tempo |
| `sensor` Song title | attributes: artist, source, position |
| `sensor` Song status | idle / searching / downloading / analysing / ready / not found / too long / error |
| `sensor` Sync confidence | how well the scenario matches what the input hears |
| `binary_sensor` Song synced | on while the show follows the song scenario |

Tip: an automation that turns the **Show** switch on when the TV starts playing and off when it stops.

## Effects

33 effects: **22 for drops** (waves, chases, corner hops, comets, strobes, spirals…), **7 for calm parts**
(colour drift, aurora, twinkle, breathing…) and **4 for build-ups** (chase, rising bar, vortex, narrowing),
which speed up and peak exactly on the drop. The full table with descriptions is in
[docs/effects.md](docs/effects.md).

![Effects](docs/img/effects-en.png)

## API

Everything the panel does is available as a JSON REST API on port 8793 — see [docs/api.md](docs/api.md).

## Troubleshooting

**The input level does not move**
- Check that the right device is selected in **Settings → Sound**; `arecord -l` lists the sound cards.
- The service user must be in the `audio` group (the installer does this; with Docker: `--device /dev/snd`
  and `--group-add audio`).
- Another program may be holding the sound card. Raise **Gain** for quiet line inputs.

**The LEDs stay dark**
- Is the WLED controller reachable? Open its address in a browser on the same network.
- Is the show switched on (Live tab) and the brightness above 0? Is WLED itself switched on?
- DDP must reach UDP port 4048 of the controller — no firewall in between; with Docker use host networking.
- Run **Test layout**: if nothing lights up, the IP address or the number of LEDs is wrong.
- Dim or flickering colours at full brightness come from WLED's current limiter or a weak power supply.

**The lights are late**
- An HDMI grabber or a TV with sound processing adds delay; a microphone near the speaker or line-in is quicker.
- Use a wired connection for the DropLight machine if you can, and a good Wi-Fi signal for the WLED controller.
- WLED effects or sync features running at the same time can fight with DropLight; turn them off.

**"Not found" — the song gets no scenario**
- Look at the song status on the Live tab. *Not found*: no matching audio was found — add your own files or
  another source in **Music sources**. *Too long*: over the limit (20 minutes by default, so DJ mixes are
  skipped).
- Remixes, live and extended versions only match the same version; otherwise DropLight stays with the live
  analysis.
- YouTube sometimes blocks downloads; running the installer again updates `yt-dlp`.
- Logs: `journalctl -u droplight -n 100` (or `docker logs droplight`).

## Legal note

- Downloading audio from **YouTube** or **SoundCloud** is against their terms of service. Using those sources is
  your choice and your responsibility; you can turn them off in **Settings → Music sources**. Your own files and
  Jellyfin need no download.
- Downloaded audio is **deleted right after the analysis**. Only the analysis results (numbers) are kept in the
  cache.
- **Spotify** is used only to read what is playing, through your own developer app. No Spotify audio is
  accessed.
- Recognition through **Shazam** uses an unofficial API and is **off by default**; it may stop working at any
  time and may break Shazam / Apple terms.

## Support

DropLight is free. If it makes your evenings brighter, you can buy me a coffee:

- [buycoffee.to/guciolek](https://buycoffee.to/guciolek)
- [buymeacoffee.com/guciolek](https://buymeacoffee.com/guciolek)

Bug reports and ideas: [GitHub issues](https://github.com/Guciolek/DropLight/issues).

## Credits

Built on great open-source work: [WLED](https://kno.wled.ge), [aubio](https://aubio.org) (through the
`aubio-ledfx` build from the [LedFx](https://www.ledfx.app) project), [librosa](https://librosa.org),
[NumPy](https://numpy.org), [aiohttp](https://docs.aiohttp.org),
[python-sounddevice](https://python-sounddevice.readthedocs.io) / PortAudio, [FFmpeg](https://ffmpeg.org),
[yt-dlp](https://github.com/yt-dlp/yt-dlp), [ytmusicapi](https://github.com/sigma67/ytmusicapi),
[Mutagen](https://mutagen.readthedocs.io), [AcoustID / Chromaprint](https://acoustid.org) and
[shazamio](https://github.com/shazamio/ShazamIO).

## License

[MIT](LICENSE) © 2026 Guciolek
