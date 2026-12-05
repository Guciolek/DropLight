"""The DropLight integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import DropLightClient
from .const import CONF_MEDIA_PLAYERS
from .coordinator import DropLightCoordinator
from .media import MediaForwarder

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass
class DropLightRuntimeData:
    """Runtime data stored on the config entry."""

    client: DropLightClient
    coordinator: DropLightCoordinator
    media: MediaForwarder


type DropLightConfigEntry = ConfigEntry[DropLightRuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: DropLightConfigEntry) -> bool:
    """Set up DropLight from a config entry."""
    client = DropLightClient(
        async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PORT]
    )
    coordinator = DropLightCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    media = MediaForwarder(
        hass, entry, client, entry.options.get(CONF_MEDIA_PLAYERS, [])
    )
    entry.runtime_data = DropLightRuntimeData(client, coordinator, media)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(media.async_start())
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DropLightConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(
    hass: HomeAssistant, entry: DropLightConfigEntry
) -> None:
    """Reload when options (followed media players) change."""
    await hass.config_entries.async_reload(entry.entry_id)
