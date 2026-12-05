"""Switch platform for DropLight (show on/off)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    """Set up the show switch."""
    async_add_entities([DropLightShowSwitch(entry.runtime_data.coordinator, "show")])


class DropLightShowSwitch(DropLightEntity, SwitchEntity):
    """Turn the light show on or off."""

    @property
    def is_on(self) -> bool | None:
        """Return true when the show is enabled."""
        return bool(self.coordinator.data.get("enabled"))

    async def _async_call(self, on: bool) -> None:
        client = self.coordinator.client
        try:
            result = await (client.turn_on() if on else client.turn_off())
        except DropLightError as err:
            raise HomeAssistantError(f"DropLight request failed: {err}") from err
        if isinstance(result, dict) and "enabled" in result:
            self.coordinator.apply_state(result)
        else:
            await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the show on."""
        await self._async_call(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the show off."""
        await self._async_call(False)
