"""Diagnostics support for DropLight."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from . import DropLightConfigEntry

TO_REDACT = {CONF_HOST, "title", "artist", "unique_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DropLightConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data.coordinator
    return {
        "entry": async_redact_data(
            {"data": dict(entry.data), "options": dict(entry.options)}, TO_REDACT
        ),
        "state": async_redact_data(coordinator.data or {}, TO_REDACT),
        "brightness": coordinator.brightness,
        "last_update_success": coordinator.last_update_success,
    }
