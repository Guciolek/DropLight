"""Fixtures for DropLight integration tests.

Run from the repository root:
    .venv-ha/bin/pytest -c tests/ha/pytest.ini tests/ha
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

pytest_plugins = "pytest_homeassistant_custom_component"

HOST = "droplight.local"
PORT = 8793
BASE = f"http://{HOST}:{PORT}"

STATE = {
    "enabled": True,
    "part": "drop",
    "bpm": 128.0,
    "effect": "curtain",
    "palette": "fire",
    "character": "bass",
    "audio_level": 0.6,
    "ai_drop": 0.9,
    "song": {
        "title": "Example Song",
        "artist": "Example Artist",
        "source": "scenario",
        "synced": True,
        "confidence": 0.87,
        "position": 42.0,
        "status": "ready",
    },
    "version": "0.1.0",
}

CONFIG = {"show": {"enabled": True, "brightness": 200}}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom_components/droplight."""
    return


@pytest.fixture
def mock_engine(aioclient_mock):
    """Mock a healthy DropLight engine."""
    aioclient_mock.get(f"{BASE}/api/health", json={"ok": True})
    aioclient_mock.get(f"{BASE}/api/state", json=STATE)
    aioclient_mock.get(f"{BASE}/api/config", json=CONFIG)
    aioclient_mock.post(f"{BASE}/api/on", json={**STATE, "enabled": True})
    aioclient_mock.post(f"{BASE}/api/off", json={**STATE, "enabled": False})
    aioclient_mock.post(f"{BASE}/api/brightness", json={"ok": True})
    aioclient_mock.post(f"{BASE}/api/test_layout", json={"ok": True})
    aioclient_mock.post(f"{BASE}/api/media", json={"ok": True})
    return aioclient_mock
