"""Forward the currently playing media of selected players to the engine."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import logging
from typing import Any

from homeassistant.components.media_player import (
    ATTR_MEDIA_ARTIST,
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_DURATION,
    ATTR_MEDIA_POSITION,
    ATTR_MEDIA_POSITION_UPDATED_AT,
    ATTR_MEDIA_TITLE,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .api import DropLightClient, DropLightError
from .const import MEDIA_PUSH_INTERVAL

_LOGGER = logging.getLogger(__name__)

_STATE_MAP = {
    "playing": "playing",
    "paused": "paused",
    "buffering": "paused",
    "idle": "idle",
    "on": "idle",
    "standby": "idle",
}


def _engine_state(state: State | None) -> str:
    """Map a media_player state to the engine vocabulary."""
    if state is None:
        return "off"
    return _STATE_MAP.get(state.state, "off")


def _to_unix(value: Any) -> float | None:
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, str):
        parsed = dt_util.parse_datetime(value)
        return parsed.timestamp() if parsed else None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def build_payload(state: State) -> dict[str, Any]:
    """Build the POST /api/media body from a media_player state."""
    attrs = state.attributes
    return {
        "title": attrs.get(ATTR_MEDIA_TITLE) or "",
        "artist": attrs.get(ATTR_MEDIA_ARTIST) or "",
        "duration": _num(attrs.get(ATTR_MEDIA_DURATION)),
        "position": _num(attrs.get(ATTR_MEDIA_POSITION)),
        "position_updated_at": _to_unix(attrs.get(ATTR_MEDIA_POSITION_UPDATED_AT)),
        "state": _engine_state(state),
        "content_id": str(attrs.get(ATTR_MEDIA_CONTENT_ID) or ""),
        "entity_id": state.entity_id,
    }


class MediaForwarder:
    """Push media info on state changes and every 5 s while playing."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: DropLightClient,
        entity_ids: list[str],
    ) -> None:
        """Initialize the forwarder."""
        self.hass = hass
        self._entry = entry
        self._client = client
        self._entity_ids = list(entity_ids)
        self._current: str | None = None
        self._last_sent: tuple | None = None

    @callback
    def async_start(self) -> Callable[[], None]:
        """Start tracking; returns a callback that stops it."""
        if not self._entity_ids:
            return lambda: None
        unsubs = [
            async_track_state_change_event(
                self.hass, self._entity_ids, self._handle_state_change
            ),
            async_track_time_interval(
                self.hass, self._handle_interval, MEDIA_PUSH_INTERVAL
            ),
        ]
        self._schedule_push(force=False)

        @callback
        def _stop() -> None:
            for unsub in unsubs:
                unsub()

        return _stop

    @callback
    def select_player(self) -> State | None:
        """Pick the player to follow: prefer one that is playing."""
        states = [
            st for eid in self._entity_ids if (st := self.hass.states.get(eid))
        ]
        if not states:
            return None
        playing = [st for st in states if st.state == "playing"]
        if playing:
            for st in playing:
                if st.entity_id == self._current:
                    return st
            return max(playing, key=lambda st: st.last_changed)
        for st in states:
            if st.entity_id == self._current:
                return st
        with_media = [st for st in states if st.attributes.get(ATTR_MEDIA_TITLE)]
        return max(with_media or states, key=lambda st: st.last_changed)

    @callback
    def _handle_state_change(self, event: Event) -> None:
        self._schedule_push(force=False)

    @callback
    def _handle_interval(self, _now: datetime) -> None:
        state = self.select_player()
        if state is not None and state.state == "playing":
            self._schedule_push(force=True)

    @callback
    def _schedule_push(self, force: bool) -> None:
        self._entry.async_create_background_task(
            self.hass, self.async_push(force), "droplight_media_push"
        )

    async def async_push(self, force: bool = False) -> None:
        """Send the selected player's media to the engine (deduplicated)."""
        state = self.select_player()
        if state is None:
            return
        self._current = state.entity_id
        payload = build_payload(state)
        key = (
            payload["entity_id"],
            payload["title"],
            payload["artist"],
            payload["state"],
            payload["content_id"],
            payload["duration"],
            payload["position_updated_at"],
        )
        if not force and key == self._last_sent:
            return
        self._last_sent = key
        try:
            await self._client.send_media(payload)
        except DropLightError as err:
            _LOGGER.debug("Failed to send media info to DropLight: %s", err)
