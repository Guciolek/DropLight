"""Data update coordinator for DropLight."""

from __future__ import annotations

import inspect
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import DropLightClient, DropLightError
from .const import CONFIG_REFRESH_EVERY, DOMAIN, SCAN_INTERVAL

if TYPE_CHECKING:
    from . import DropLightConfigEntry

_LOGGER = logging.getLogger(__name__)

# `config_entry` became a DataUpdateCoordinator argument in HA 2024.11; keep
# compatibility with older cores declared in hacs.json.
_COORDINATOR_ACCEPTS_ENTRY = (
    "config_entry" in inspect.signature(DataUpdateCoordinator.__init__).parameters
)


class DropLightCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll GET /api/state every 2 seconds."""

    config_entry: DropLightConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: DropLightConfigEntry, client: DropLightClient
    ) -> None:
        """Initialize the coordinator."""
        kwargs: dict[str, Any] = {}
        if _COORDINATOR_ACCEPTS_ENTRY:
            kwargs["config_entry"] = entry
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {client.host}:{client.port}",
            update_interval=SCAN_INTERVAL,
            **kwargs,
        )
        self.config_entry = entry
        self.client = client
        self.brightness: int | None = None
        self._polls = 0
        self._sw_version: str | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            state = await self.client.get_state()
        except DropLightError as err:
            raise UpdateFailed(f"Error communicating with DropLight: {err}") from err

        if isinstance(state.get("brightness"), (int, float)):
            self.brightness = int(state["brightness"])
        elif self.brightness is None or self._polls % CONFIG_REFRESH_EVERY == 0:
            await self._async_refresh_brightness()
        self._polls += 1

        self._update_device_version(state.get("version"))
        return state

    async def _async_refresh_brightness(self) -> None:
        try:
            config = await self.client.get_config()
        except DropLightError as err:
            _LOGGER.debug("Could not read DropLight config: %s", err)
            return
        value = (config.get("show") or {}).get("brightness")
        if isinstance(value, (int, float)):
            self.brightness = int(value)

    @callback
    def apply_state(self, data: Any) -> None:
        """Use a state payload returned by a POST action, if it looks valid."""
        if isinstance(data, dict) and "enabled" in data:
            self.async_set_updated_data(data)

    @callback
    def _update_device_version(self, version: Any) -> None:
        if not isinstance(version, str) or version == self._sw_version:
            return
        self._sw_version = version
        device_registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(
            device_registry, self.config_entry.entry_id
        ):
            if (
                (DOMAIN, self.config_entry.entry_id) in device.identifiers
                and device.sw_version != version
            ):
                device_registry.async_update_device(device.id, sw_version=version)
