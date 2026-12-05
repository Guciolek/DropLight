"""Setup, coordinator, entity and media-forwarding tests for DropLight."""

from __future__ import annotations

from datetime import timedelta

import aiohttp

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.droplight.const import CONF_MEDIA_PLAYERS, DOMAIN

from .conftest import BASE, HOST, PORT, STATE


async def _setup(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"{HOST}:{PORT}",
        data={CONF_HOST: HOST, CONF_PORT: PORT},
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _calls(aioclient_mock, method: str, path: str) -> list:
    return [
        c
        for c in aioclient_mock.mock_calls
        if c[0].upper() == method and str(c[1]).endswith(path)
    ]


async def test_setup_and_entities(hass: HomeAssistant, mock_engine) -> None:
    """Entities reflect /api/state and /api/config."""
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED

    assert hass.states.get("switch.droplight_show").state == "on"
    assert hass.states.get("number.droplight_brightness").state == "200"
    assert hass.states.get("sensor.droplight_part").state == "drop"
    assert hass.states.get("sensor.droplight_effect").state == "curtain"
    assert hass.states.get("sensor.droplight_bpm").state == "128.0"
    assert hass.states.get("sensor.droplight_song_title").state == "Example Song"
    assert hass.states.get("sensor.droplight_song_status").state == "ready"
    assert hass.states.get("sensor.droplight_sync_confidence").state == "87.0"
    assert hass.states.get("binary_sensor.droplight_song_synced").state == "on"
    assert hass.states.get("button.droplight_test_layout") is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_not_ready(hass: HomeAssistant, aioclient_mock) -> None:
    """Unreachable engine -> setup retry."""
    aioclient_mock.get(f"{BASE}/api/state", exc=aiohttp.ClientError)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=f"{HOST}:{PORT}", data={CONF_HOST: HOST, CONF_PORT: PORT}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_coordinator_failure_marks_unavailable(
    hass: HomeAssistant, mock_engine
) -> None:
    """A failed poll makes entities unavailable."""
    entry = await _setup(hass)
    mock_engine.clear_requests()
    mock_engine.get(f"{BASE}/api/state", exc=aiohttp.ClientError)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3))
    await hass.async_block_till_done()
    assert hass.states.get("sensor.droplight_part").state == STATE_UNAVAILABLE
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_actions(hass: HomeAssistant, mock_engine) -> None:
    """Switch, number and button call the REST API."""
    entry = await _setup(hass)

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.droplight_show"}, blocking=True
    )
    assert len(_calls(mock_engine, "POST", "/api/off")) == 1
    assert hass.states.get("switch.droplight_show").state == "off"

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.droplight_show"}, blocking=True
    )
    assert len(_calls(mock_engine, "POST", "/api/on")) == 1

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.droplight_brightness", "value": 100},
        blocking=True,
    )
    calls = _calls(mock_engine, "POST", "/api/brightness")
    assert calls and calls[-1][2] == {"value": 100}
    assert hass.states.get("number.droplight_brightness").state == "100"

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.droplight_test_layout"}, blocking=True
    )
    assert len(_calls(mock_engine, "POST", "/api/test_layout")) == 1

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_media_forwarding(hass: HomeAssistant, mock_engine) -> None:
    """Selected players push media to /api/media; playing one is preferred."""
    updated = dt_util.utcnow()
    hass.states.async_set("media_player.kitchen", "paused", {"media_title": "Other"})
    entry = await _setup(
        hass,
        {CONF_MEDIA_PLAYERS: ["media_player.kitchen", "media_player.living_room"]},
    )
    hass.states.async_set(
        "media_player.living_room",
        "playing",
        {
            "media_title": "Example Song",
            "media_artist": "Example Artist",
            "media_duration": 215,
            "media_position": 12.5,
            "media_position_updated_at": updated,
            "media_content_id": "abc123",
        },
    )
    await hass.async_block_till_done()
    calls = _calls(mock_engine, "POST", "/api/media")
    assert calls
    payload = calls[-1][2]
    assert payload == {
        "title": "Example Song",
        "artist": "Example Artist",
        "duration": 215.0,
        "position": 12.5,
        "position_updated_at": updated.timestamp(),
        "state": "playing",
        "content_id": "abc123",
        "entity_id": "media_player.living_room",
    }

    # Periodic push every 5 s while playing.
    count = len(calls)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()
    assert len(_calls(mock_engine, "POST", "/api/media")) > count

    # Volume-only change of a non-selected attribute is not re-sent.
    count = len(_calls(mock_engine, "POST", "/api/media"))
    state = hass.states.get("media_player.living_room")
    hass.states.async_set(
        "media_player.living_room", "playing", {**state.attributes, "volume_level": 0.3}
    )
    await hass.async_block_till_done()
    assert len(_calls(mock_engine, "POST", "/api/media")) == count

    # Pause is forwarded.
    hass.states.async_set("media_player.living_room", "paused", state.attributes)
    await hass.async_block_till_done()
    assert _calls(mock_engine, "POST", "/api/media")[-1][2]["state"] == "paused"

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_diagnostics_redacts(hass: HomeAssistant, mock_engine) -> None:
    """Diagnostics do not include host or song titles."""
    from custom_components.droplight.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"][CONF_HOST] == "**REDACTED**"
    assert diag["state"]["song"]["title"] == "**REDACTED**"
    assert diag["state"]["part"] == STATE["part"]
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
