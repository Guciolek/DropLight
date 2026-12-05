# DropLight Home Assistant integration tests

## Automated (pytest-homeassistant-custom-component)

```bash
python3 -m venv .venv-ha
.venv-ha/bin/pip install pytest-homeassistant-custom-component   # pulls a matching homeassistant
.venv-ha/bin/pytest -c tests/ha/pytest.ini tests/ha
```

Covers: config flow (success, cannot_connect, invalid_response, already_configured,
reconfigure), options flow (media players), setup / setup retry, coordinator failure ->
unavailable, entity states, switch/number/button actions, media forwarding
(payload, 5 s periodic push, dedupe, pause), diagnostics redaction.

## Manual (fake engine)

```bash
.venv-ha/bin/python tests/ha/fake_engine.py --host 127.0.0.1 --port 8793
```

Run a throw-away Home Assistant (never the production one) with
`custom_components/droplight` copied into its config dir, add the DropLight
integration (host `127.0.0.1`, port `8793`), select a media player in the options
and watch the `media <- {...}` lines printed by the fake engine.
