"""Binary sensor platform for DropLight."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DropLightConfigEntry
from .entity import DropLightEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DropLightConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensors."""
    async_add_entities(
        [DropLightSongSynced(entry.runtime_data.coordinator, "song_synced")]
    )


class DropLightSongSynced(DropLightEntity, BinarySensorEntity):
    """True when the song scenario is aligned with the audio input."""

    @property
    def is_on(self) -> bool | None:
        """Return the synced flag."""
        song = self.coordinator.data.get("song") or {}
        return bool(song.get("synced"))
