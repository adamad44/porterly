# Hermes versions

Tested with **Hermes Agent v0.23.4** (the 0.23.x line). Other versions may work but are untested.

## What depends on Hermes

Porterly is a plugin, so it relies on parts of Hermes that are not a formal stable API.

- **Plugin API** (`hermes_plugin/__init__.py`): `ctx.register_tool` (the `companion` tool), `ctx.register_platform_handler("telegram", ...)`, `ctx.register_command` (slash commands) and `ctx.register_locale`. It also installs Telegram handlers (callback buttons, location, reactions) via python-telegram-bot, hoisted ahead of Hermes' own.
- **Locale pack** (`hermes_plugin/locales/en.yaml`): overrides Hermes' chat strings. Its keys mirror Hermes' bundled `locales/en.yaml` (for example `gateway.reset.*`, `gateway.session.*`, `gateway.restart.*`). If Hermes renames or removes keys, the override simply stops applying to those strings. Placeholders such as `{command}` must exist in the original string.
- **Monkey patches**: at startup the plugin replaces `gateway.session_settlement_recovery.RESTART_INTERRUPT_NOTICE` and `SHUTDOWN_INTERRUPT_NOTICE`, and `agent.turn_explainers.EMPTY_RESPONSE_EXPLANATION`. If these modules or names move, the patch is skipped quietly (it is logged at debug level) and Hermes' original wording is shown.
- **Hermes API server** (used by `companion_core/chat.py`, the PWA chat proxy): `POST /v1/runs`, `GET /v1/runs/{id}`, `GET /v1/runs/{id}/events` (streaming), `POST /v1/runs/{id}/stop` and `GET /api/sessions/{id}/messages`. The base URL comes from `HERMES_API_BASE` or `API_SERVER_PORT` (default 8642), and the key from `API_SERVER_KEY`.
- **Profile layout**: `$HERMES_PROFILE_DIR/plugins/companion`, the profile `.env`, and the gateway's own Python virtual environment.
- **Tool names** used in the persona (`clarify`, web search and extract) come from Hermes' toolsets.

## After upgrading Hermes

1. Read the Hermes release notes for changes to plugins, locales, the API server, and session handling.
2. Confirm the gateway venv path (it may change) and that dependencies are still importable there.
3. Restart and check the gateway log for plugin errors.
4. In Telegram: `/help`, `/today`, a test reminder, `/new` (check the wording), and one voice note.
5. In the PWA: open chat and send a message.
6. Run the tests (`pip install -e ".[dev]"` then `pytest`).

## Pinning

Pin Hermes to the tested version and upgrade deliberately, on a day you can check the steps above. If Hermes updates itself automatically, turn that off or note which version is running.
