"""Config flow tests for DropLight."""

from __future__ import annotations

import aiohttp

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.droplight.const import CONF_MEDIA_PLAYERS, DOMAIN

from .conftest import BASE, HOST, PORT


async def _start(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_user_flow_success(hass: HomeAssistant, mock_engine) -> None:
    """A reachable engine creates an entry with unique_id host:port."""
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PORT: PORT}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: HOST, CONF_PORT: PORT}
    assert result["result"].unique_id == f"{HOST}:{PORT}"
    assert result["title"] == f"DropLight ({HOST})"


async def test_user_flow_cannot_connect(hass: HomeAssistant, aioclient_mock) -> None:
    """Connection errors are reported and the flow can recover."""
    aioclient_mock.get(f"{BASE}/api/health", exc=aiohttp.ClientError)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PORT: PORT}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_invalid_response(hass: HomeAssistant, aioclient_mock) -> None:
    """A non-DropLight server is rejected."""
    aioclient_mock.get(f"{BASE}/api/health", json={"ok": True})
    aioclient_mock.get(f"{BASE}/api/state", json={"foo": 1})
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PORT: PORT}
    )
    assert result["errors"] == {"base": "invalid_response"}


async def test_user_flow_health_not_ok(hass: HomeAssistant, aioclient_mock) -> None:
    """Health check returning ok=false is rejected."""
    aioclient_mock.get(f"{BASE}/api/health", json={"ok": False})
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PORT: PORT}
    )
    assert result["errors"] == {"base": "invalid_response"}


async def test_user_flow_already_configured(hass: HomeAssistant, mock_engine) -> None:
    """Same host:port aborts."""
    MockConfigEntry(
        domain=DOMAIN, unique_id=f"{HOST}:{PORT}", data={CONF_HOST: HOST, CONF_PORT: PORT}
    ).add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PORT: PORT}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow(hass: HomeAssistant, mock_engine) -> None:
    """Media players can be selected in options."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=f"{HOST}:{PORT}", data={CONF_HOST: HOST, CONF_PORT: PORT}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_MEDIA_PLAYERS: ["media_player.living_room"]}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_MEDIA_PLAYERS: ["media_player.living_room"]}
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_reconfigure_flow(hass: HomeAssistant, aioclient_mock) -> None:
    """Host/port can be changed."""
    new_host = "droplight2.local"
    aioclient_mock.get(f"http://{new_host}:9000/api/health", json={"ok": True})
    aioclient_mock.get(
        f"http://{new_host}:9000/api/state", json={"enabled": False, "version": "x"}
    )
    aioclient_mock.get(f"http://{new_host}:9000/api/config", json={})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=f"{HOST}:{PORT}", data={CONF_HOST: HOST, CONF_PORT: PORT}
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: new_host, CONF_PORT: 9000}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_HOST: new_host, CONF_PORT: 9000}
    assert entry.unique_id == f"{new_host}:9000"
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
