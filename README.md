# Porterly

A self-hosted personal assistant for Hermes Agent: reminders that understand "when I get home", email drafts you approve with a tap, and a Telegram bot plus an iPhone app, all running on your own server.

## Why

Most assistants talk too much and cost too much. Porterly is built the other way round.

- **No proactive messages by default.** It speaks when you speak, or when a reminder you set is due. No morning briefs, no check-ins.
- **Email is drafts only.** It can read your inbox and write drafts. Nothing is sent until you tap Send and confirm.
- **Low token use.** Routine work (parsing times, firing reminders, detecting home and away, building cards) runs in plain Python. The language model is only used when you ask it something.

<!-- screenshots use demo data only -->
## Screenshots

Taken from the Telegram mini app's built-in demo mode (`webapp/index.html#demo`): fake data only.

| Today | Reminders | Mail |
|---|---|---|
| ![Today](docs/screenshots/today.png) | ![Reminders](docs/screenshots/reminders.png) | ![Mail](docs/screenshots/mail.png) |

| Places | Today (dark) | Mail (dark) |
|---|---|---|
| ![Places](docs/screenshots/places.png) | ![Today, dark mode](docs/screenshots/today-dark.png) | ![Mail, dark mode](docs/screenshots/mail-dark.png) |

## Features

- Natural-language reminders: "tomorrow 9am", "in 1hr 30", "friday evening", with repeats (daily, weekdays, weekly) and "after 6pm" conditions.
- Home-aware reminders: "when I get home" and "when I leave home", using your phone's presence on Wi-Fi.
- Place reminders: "when I get to the gym", using Telegram live location and saved places.
- Fired reminders carry Done and snooze buttons.
- Gmail: read your inbox, draft replies and new emails, save drafts to Gmail, send only after a human tap and a confirm.
- Today card (and optional business section) on request.
- Telegram bot with slash commands (`/today`, `/reminders`, `/inbox`, `/places`, `/home`, `/app`, `/help`) that answer without using the model.
- Telegram mini app: reminders, places map, mail reader and composer.
- Private iPhone PWA with passkey login, web push notifications and voice notes (local faster-whisper).
- A persona file (`SOUL.md`) so the assistant has a consistent, discreet voice.
- Plain-English wording for Hermes' own chat messages (locale pack).

## Architecture

```mermaid
flowchart LR
    TG[Telegram] --> GW[Hermes gateway]
    PWA[iPhone PWA / mini app] -->|HTTPS via Tailscale| API
    GW --> PLUGIN[companion plugin<br/>tool: companion]
    PLUGIN --> CORE
    subgraph CORE[companion_core runner]
        DUE[due loop]
        PRES[presence loop]
        API[aiohttp API<br/>127.0.0.1:8787]
    end
    API -->|chat proxy| GW
    CORE --> GMAIL[Gmail API]
    GW --> OR[OpenRouter]
    CORE --> OR
    CORE -->|Bot API| TG
```

## Requirements

- A Linux server that stays on
- Python 3.11 or newer
- Hermes Agent 0.23.x (tested with 0.23.4)
- An OpenRouter API key
- A Telegram bot token from BotFather

Optional:

- A Google Cloud OAuth Desktop client, for Gmail
- Tailscale, for HTTPS (serve or funnel) for the PWA and mini app
- A phone with a fixed (non-private) Wi-Fi address, for home/away detection
- ffmpeg and the `voice` extra, for voice notes. If `av` fails to build, install the FFmpeg development libraries first **(root)**. The Debian and Ubuntu command is in [INSTALL.md](INSTALL.md#2-clone-porterly-and-run-the-setup-script).

## Quick start

1. Install Hermes Agent and create a profile.
2. Clone this repo and run `scripts/setup.sh`.
3. Fill in `.env`, enable the plugin, restart the gateway.

Porterly runs from a git checkout. `scripts/setup.sh` uses `pip install -e` to install it in editable mode. Avoid `pip install porterly` because the web apps are served from your clone folder.

The full walkthrough is in [INSTALL.md](INSTALL.md).

## Configuration

Set app options in `.env` and profile paths in the service environment. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md). If something misbehaves, try [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md). Upgrading Hermes? Read [docs/HERMES-VERSIONS.md](docs/HERMES-VERSIONS.md) first.

## Privacy and safety defaults

- Only the Telegram user ids in `TELEGRAM_ALLOWED_USERS` can use the bot.
- The Telegram mini app accepts signed credentials from allow-listed users for up to one hour. The PWA uses passkey sessions behind Tailscale Serve. Its sign-in routes are available before sign-in on that origin.
- Sending email requires confirmation of the current draft revision.
- No proactive messages.
- Secrets stay in `.env` (mode 600) and `data/` (mode 700) on your server.
- Business features are off by default.

## Status

v0.1.0. Early, and built for a single user. Expect rough edges and breaking changes before 1.0.

## Licence

MIT. See `LICENSE`.

## Acknowledgements

- [Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research (MIT), the engine this plugs into.
- [Leaflet](https://leafletjs.com/) (BSD-2-Clause), used for the places map.
- Third-party code is bundled under its own licence: Leaflet in `pwa/vendor/leaflet/` (see `pwa/vendor/leaflet/LICENSE`).
