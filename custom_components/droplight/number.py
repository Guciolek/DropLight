"""Number platform for DropLight (brightness 0-255)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DropLightConfigEntry
from .api import DropLightError
from .entity import DropLightEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DropLightConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the brightness number."""
    async_add_entities(
        [DropLightBrightness(entry.runtime_data.coordinator, "brightness")]
    )


class DropLightBrightness(DropLightEntity, NumberEntity):
    """Show brightness (0-255)."""

    _attr_native_min_value = 0
    _attr_native_max_value = 255
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    @property
    def native_value(self) -> float | None:
        """Return the current brightness."""
        return self.coordinator.brightness

    async def async_set_native_value(self, value: float) -> None:
        """Set the brightness."""
        try:
            result = await self.coordinator.client.set_brightness(int(value))
        except DropLightError as err:
            raise HomeAssistantError(f"DropLight request failed: {err}") from err
        self.coordinator.brightness = int(value)
        if isinstance(result, dict) and "enabled" in result:
            self.coordinator.apply_state(result)
        else:
            self.coordinator.async_update_listeners()
