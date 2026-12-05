"""Constants for the DropLight integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "droplight"

DEFAULT_PORT: Final = 8793
DEFAULT_NAME: Final = "DropLight"

CONF_MEDIA_PLAYERS: Final = "media_players"

SCAN_INTERVAL: Final = timedelta(seconds=2)
MEDIA_PUSH_INTERVAL: Final = timedelta(seconds=5)
# Brightness is not part of /api/state in the current spec; refresh it from
# /api/config every N state polls (N * SCAN_INTERVAL).
CONFIG_REFRESH_EVERY: Final = 15

REQUEST_TIMEOUT: Final = 5

PARTS: Final = ["calm", "buildup", "pause", "drop", "groove"]
SONG_STATUSES: Final = [
    "idle",
    "searching",
    "downloading",
    "analyzing",
    "ready",
    "not_found",
    "too_long",
    "error",
]
