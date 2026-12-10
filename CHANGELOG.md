# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-10

Initial public release.

### Added
- Companion plugin for Hermes Agent (0.23.x) with a `companion` tool.
- Natural-language reminders: timed, repeating (daily, weekdays, weekly), "after" conditions, snooze and Done buttons.
- Home-aware reminders ("when I get home", "when I leave") using phone-on-Wi-Fi detection.
- Place reminders (enter and exit) using Telegram live location and saved places.
- Gmail reading, reply and new-email drafts, save to Gmail, and send only after a human tap and confirmation.
- Today card and optional business section.
- Telegram slash commands answered without the model: `/today`, `/reminders`, `/inbox`, `/places`, `/home`, `/app`, `/help`.
- Telegram mini app (reminders, places map, mail).
- Private iPhone PWA with passkey login, web push and local voice-note transcription.
- Plain-English locale pack for Hermes chat strings.
- Example persona in `profile-example/`.
- `scripts/setup.sh` installer helper.

### Security

- Limited Telegram mini app credentials to approved hosts and a one-hour lifetime.
- Bound email confirmation to the draft revision across Telegram, the mini app, and the PWA.
- Added a content security policy and `nosniff` header to the Telegram mini app.
