"""Music sources: where now-playing info and the audio for song scenarios come from.

- :mod:`.matching`    - scoring search candidates (duration, title / artist tokens, version words, ISRC),
- :mod:`.providers`   - local library / Jellyfin, YouTube Music, YouTube, SoundCloud, explicit URLs,
- :mod:`.library`     - local music folders (mutagen tags, cached index),
- :mod:`.resolver`    - the engine's scenario fetcher (provider order, cache, fallbacks),
- :mod:`.spotify`     - Spotify now-playing (Web API, PKCE),
- :mod:`.recognition` - recognising the song by sound (AcoustID, unofficial Shazam).
"""
