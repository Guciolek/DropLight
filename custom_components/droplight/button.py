"""Button platform for DropLight (test layout)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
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
    """Set up the test layout button."""
    async_add_entities(
        [DropLightTestLayoutButton(entry.runtime_data.coordinator, "test_layout")]
    )


class DropLightTestLayoutButton(DropLightEntity, ButtonEntity):
    """Light the characteristic points and P direction to verify the layout."""

    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        """Run the layout test."""
        try:
            await self.coordinator.client.test_layout()
        except DropLightError as err:
            raise HomeAssistantError(f"DropLight request failed: {err}") from err
