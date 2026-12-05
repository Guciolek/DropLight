"""Sensor platform for DropLight."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DropLightConfigEntry
from .const import PARTS, SONG_STATUSES
from .coordinator import DropLightCoordinator
from .entity import DropLightEntity

PARALLEL_UPDATES = 0


def _song(data: dict[str, Any]) -> dict[str, Any]:
    song = data.get("song")
    return song if isinstance(song, dict) else {}


def _enum(value: Any, options: list[str]) -> str | None:
    return value if value in options else None


def _bpm(data: dict[str, Any]) -> float | None:
    value = data.get("bpm")
    return round(float(value), 1) if isinstance(value, (int, float)) and value > 0 else None


def _confidence(data: dict[str, Any]) -> float | None:
    value = _song(data).get("confidence")
    return round(float(value) * 100, 1) if isinstance(value, (int, float)) else None


@dataclass(frozen=True, kw_only=True)
class DropLightSensorDescription(SensorEntityDescription):
    """Describes a DropLight sensor."""

    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


SENSORS: tuple[DropLightSensorDescription, ...] = (
    DropLightSensorDescription(
        key="part",
        translation_key="part",
        device_class=SensorDeviceClass.ENUM,
        options=PARTS,
        value_fn=lambda d: _enum(d.get("part"), PARTS),
    ),
    DropLightSensorDescription(
        key="effect",
        translation_key="effect",
        value_fn=lambda d: d.get("effect") or None,
        attrs_fn=lambda d: {
            "palette": d.get("palette"),
            "character": d.get("character"),
        },
    ),
    DropLightSensorDescription(
        key="bpm",
        translation_key="bpm",
        native_unit_of_measurement="BPM",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=_bpm,
    ),
    DropLightSensorDescription(
        key="song_title",
        translation_key="song_title",
        value_fn=lambda d: _song(d).get("title") or None,
        attrs_fn=lambda d: {
            "artist": _song(d).get("artist"),
            "source": _song(d).get("source"),
            "position": _song(d).get("position"),
        },
    ),
    DropLightSensorDescription(
        key="song_status",
        translation_key="song_status",
        device_class=SensorDeviceClass.ENUM,
        options=SONG_STATUSES,
        value_fn=lambda d: _enum(_song(d).get("status"), SONG_STATUSES),
    ),
    DropLightSensorDescription(
        key="sync_confidence",
        translation_key="sync_confidence",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=_confidence,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DropLightConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(DropLightSensor(coordinator, desc) for desc in SENSORS)


class DropLightSensor(DropLightEntity, SensorEntity):
    """A DropLight state sensor."""

    entity_description: DropLightSensorDescription

    def __init__(
        self, coordinator: DropLightCoordinator, description: DropLightSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data or {})
