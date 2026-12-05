"""Base entity for DropLight."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_NAME, DOMAIN
from .coordinator import DropLightCoordinator


class DropLightEntity(CoordinatorEntity[DropLightCoordinator]):
    """Common DropLight entity (one device per engine)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DropLightCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        client = coordinator.client
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        version = (coordinator.data or {}).get("version")
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=DEFAULT_NAME,
            manufacturer=DEFAULT_NAME,
            model=f"DropLight engine ({client.host})",
            sw_version=version if isinstance(version, str) else None,
            configuration_url=f"{client.base_url}/",
        )
