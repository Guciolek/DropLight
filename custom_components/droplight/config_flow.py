"""Config flow for DropLight."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)

from .api import (
    DropLightClient,
    DropLightConnectionError,
    DropLightResponseError,
)
from .const import CONF_MEDIA_PLAYERS, DEFAULT_NAME, DEFAULT_PORT, DOMAIN

_LOGGER = logging.getLogger(__name__)


def _user_schema(host: str = "", port: int = DEFAULT_PORT) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=host): TextSelector(),
            vol.Required(CONF_PORT, default=port): vol.All(
                NumberSelector(
                    NumberSelectorConfig(
                        min=1, max=65535, step=1, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Coerce(int),
            ),
        }
    )


async def _validate(hass: HomeAssistant, host: str, port: int) -> dict[str, Any]:
    """Check /api/health and /api/state; return the state."""
    client = DropLightClient(async_get_clientsession(hass), host, port)
    if not await client.health():
        raise DropLightResponseError("Health check failed")
    return await client.get_state()


def _unique_id(host: str, port: int) -> str:
    return f"{host.lower()}:{port}"


class DropLightConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for DropLight."""

    VERSION = 1

    async def _async_try(
        self, host: str, port: int, errors: dict[str, str]
    ) -> bool:
        try:
            await _validate(self.hass, host, port)
        except DropLightConnectionError:
            errors["base"] = "cannot_connect"
        except DropLightResponseError:
            errors["base"] = "invalid_response"
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error validating DropLight engine")
            errors["base"] = "unknown"
        return not errors

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = int(user_input[CONF_PORT])
            await self.async_set_unique_id(_unique_id(host, port))
            self._abort_if_unique_id_configured()
            if await self._async_try(host, port, errors):
                return self.async_create_entry(
                    title=f"{DEFAULT_NAME} ({host})",
                    data={CONF_HOST: host, CONF_PORT: port},
                )
            return self.async_show_form(
                step_id="user", data_schema=_user_schema(host, port), errors=errors
            )
        return self.async_show_form(step_id="user", data_schema=_user_schema())

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host/port of an existing entry."""
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        assert entry is not None
        errors: dict[str, str] = {}
        host = entry.data[CONF_HOST]
        port = entry.data[CONF_PORT]
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = int(user_input[CONF_PORT])
            unique_id = _unique_id(host, port)
            if unique_id != entry.unique_id:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
            if await self._async_try(host, port, errors):
                self.hass.config_entries.async_update_entry(
                    entry,
                    unique_id=unique_id,
                    title=f"{DEFAULT_NAME} ({host})",
                    data={**entry.data, CONF_HOST: host, CONF_PORT: port},
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reconfigure_successful")
        return self.async_show_form(
            step_id="reconfigure", data_schema=_user_schema(host, port), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return DropLightOptionsFlow()


class DropLightOptionsFlow(OptionsFlow):
    """Choose media players whose playback is forwarded to the engine."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_MEDIA_PLAYERS: user_input.get(CONF_MEDIA_PLAYERS, [])}
            )
        # self.handler is the entry_id on every supported core version.
        entry = self.hass.config_entries.async_get_entry(self.handler)
        current = entry.options.get(CONF_MEDIA_PLAYERS, []) if entry else []
        schema = vol.Schema(
            {
                vol.Optional(CONF_MEDIA_PLAYERS, default=current): EntitySelector(
                    EntitySelectorConfig(domain="media_player", multiple=True)
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
