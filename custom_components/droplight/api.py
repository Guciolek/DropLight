"""Async client for the DropLight engine REST API."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from .const import REQUEST_TIMEOUT


class DropLightError(Exception):
    """Base error for the DropLight client."""


class DropLightConnectionError(DropLightError):
    """The engine could not be reached."""


class DropLightResponseError(DropLightError):
    """The engine returned an unexpected response."""


class DropLightClient:
    """Minimal client for the DropLight engine (see SPEC.md, REST API)."""

    def __init__(self, session: aiohttp.ClientSession, host: str, port: int) -> None:
        """Initialize the client."""
        self._session = session
        self.host = host
        self.port = port

    @property
    def base_url(self) -> str:
        """Return the engine base URL (also the web panel URL)."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        url = f"{self.base_url}{path}"
        try:
            async with self._session.request(
                method,
                url,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status >= 400:
                    raise DropLightResponseError(
                        f"{method} {path} returned HTTP {resp.status}"
                    )
                try:
                    return await resp.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError) as err:
                    raise DropLightResponseError(
                        f"{method} {path} returned invalid JSON"
                    ) from err
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise DropLightConnectionError(f"Timeout calling {url}") from err
        except aiohttp.ClientError as err:
            raise DropLightConnectionError(f"Error calling {url}: {err}") from err

    async def health(self) -> bool:
        """Return True when GET /api/health reports ok."""
        data = await self._request("GET", "/api/health")
        return isinstance(data, dict) and data.get("ok") is True

    async def get_state(self) -> dict[str, Any]:
        """Return GET /api/state."""
        data = await self._request("GET", "/api/state")
        if not isinstance(data, dict) or "enabled" not in data:
            raise DropLightResponseError("Unexpected /api/state payload")
        return data

    async def get_config(self) -> dict[str, Any]:
        """Return GET /api/config."""
        data = await self._request("GET", "/api/config")
        if not isinstance(data, dict):
            raise DropLightResponseError("Unexpected /api/config payload")
        return data

    async def turn_on(self) -> Any:
        """POST /api/on (returns state)."""
        return await self._request("POST", "/api/on")

    async def turn_off(self) -> Any:
        """POST /api/off (returns state)."""
        return await self._request("POST", "/api/off")

    async def set_brightness(self, value: int) -> Any:
        """POST /api/brightness."""
        return await self._request(
            "POST", "/api/brightness", {"value": max(0, min(255, int(value)))}
        )

    async def test_layout(self) -> Any:
        """POST /api/test_layout."""
        return await self._request("POST", "/api/test_layout")

    async def send_media(self, payload: dict[str, Any]) -> Any:
        """POST /api/media with the currently playing media."""
        return await self._request("POST", "/api/media", payload)
