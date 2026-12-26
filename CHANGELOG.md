# Changelog

## Unreleased
- Panel footer: removed the GitHub Sponsors link (the profile is not active).

## 0.3.1
- Panel → "AI model": after a missing or damaged model file was replaced by a verified download, the card kept showing "Fallback mode" although the new model was working. It now switches to "Working" as soon as the new model is in use, without a restart (`model.status` in `GET /api/state`).

## 0.3.0
- New AI model for live listening: six small networks voting together. In our test on 29 recordings that were not used for training it gets 93 % of the drop beats right (0.2.3: 88 %) and 70 % of the other beats (0.2.3: 66 %). All recordings come from one room, so results elsewhere may differ.
- The AI model is ready right after the install, nothing to download or copy. The installer checks it, and if the file is missing or damaged DropLight downloads it by itself (verified with SHA-256); until then the lights follow the beat.
- Panel → Settings → "AI model": shows whether the model works, with a "Download / update model" button. A new model is used without a restart. API: `model` in `GET /api/state`, `POST /api/model/update`; command line: `droplight --check-model`.
- README: the quick start is now four simple steps; the installer ends with the panel address and what to do next.
- Smoother lights while a song is downloaded, analysed or split into layers: background Python work no longer holds up the light and audio threads, no long garbage-collection pauses, memory is given back after every layer split.
- A stall no longer ends in a burst of late frames; host names are resolved in the background, a busy network drops a frame instead of blocking.
- A player that reports "playing" without a title (or a repeated "idle") no longer cancels the layer backfill, which then downloaded the same song again every 30 s. The backfill stops when sound starts.
- Audio input: restarted when it hangs, survives errors in the analysis, larger ALSA buffer (no added delay).
- Long silence counts as one pause, not an endless pause / calm loop; repeated on / off commands are not logged or saved again.
- `GET /api/dev`: `timing` (frame gaps, render and audio times of the last minute, stalls).
- "Help improve the model" (panel → Settings): turn on learning-data collection and download an anonymous package (features only: no audio, titles, artists or exact dates; `GET /api/learning/export`) to attach to a GitHub issue (template "Learning data"). Nothing is sent automatically.

## 0.2.3
- Song layers (optional, `install.sh --layers` = PyTorch CPU + Demucs, or `pip install droplight[layers]`): songs are split into drums / bass / vocals / other in chunks from the playing position (cached songs while idle); a better part teacher.
- Dev tab (hidden unless `dev.enabled`): labelling buttons that only record what plays, layer split status.
- Lamps go fully dark between hits in drop / groove / buildup.
- SoundCloud matches are re-downloaded for layers.
- The verse model now ships with DropLight (`droplight/data/parts_model.pt`) and is on by default; empty `parts_model.path` = the shipped model. Without PyTorch it is skipped.
- Parts model (`parts_model: {enabled, path, verse_threshold}`): after a song is split into layers, a small trained sequence network over the bars finds the sung verse inside the loud parts; those beats play with the calmer "groove" look, while build-ups, pauses and drops stay with the layer teacher. Needs PyTorch and a model file; the file is re-read when it changes (no restart), and cached songs with layers get their marks while nothing plays.

## 0.2.2
- Scenario guard: a song scenario drives the show only when the sync is strong enough (`scenario.min_confidence`, default 0.55); live listening overrules a scripted drop / calm part after 2 bars of clear disagreement, and a scenario that keeps disagreeing (another version of the song, a shifted sync) is switched off for 30 s. Build-ups and pauses from the scenario are kept.
- Long drops: every 16 bars a fresh entry (new palette and one bar of hits).
- `POST /api/mark` ("something looks wrong"): saves a snapshot of the show state to `marks.jsonl` next to the learning folder.

## 0.2.1
- New logo (two club moving heads with beams meeting in a drop): integration icon, panel and README.

## 0.2.0
- Lamps: single-colour lamps (BleBox wLightBox / pixelBox over HTTP, a WLED controller as one lamp, raw UDP RGB for own bridges) with their own choreography (calm wave, alternating build-up flashes, a flash on every beat in the drop); panel settings and live preview bars.
- Learning: optional recording of features (never audio) of songs played with a synced scenario, for retraining the AI model; `model_path` to load a retrained model.

## 0.1.0 — first public release
- Song scenarios: full-track analysis (beats, bars, calm / build-up / pause / drop) synced to live audio; build-ups end exactly on the drop.
- Song identification: Home Assistant media players, Spotify (own developer app), recognition by sound (AcoustID; Shazam optional, unofficial).
- Audio for analysis: own files / Jellyfin / stream URLs, YouTube Music, YouTube, SoundCloud.
- Live mode fallback: beat tracking + small AI model (GRU) for parts and drops.
- 33 effects (22 drop, 7 calm, 4 build-up), chosen by sound character (bass / hi-hats / vocals); any layout: strip, frame, groups, several WLED devices.
- Web panel (PL/EN): live status and LED preview, settings, effects with preview, layout test.
- Home Assistant integration (HACS).
- install.sh (Debian / Ubuntu / Raspberry Pi OS) and Docker.
