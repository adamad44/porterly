# Troubleshooting

## The assistant ignores new instructions or uses the wrong tool
Hermes freezes the system prompt and the tool list when a conversation starts. If you edit `SOUL.md`, change tools or add skills, an old chat keeps the old setup, and the model may, for example, use cron instead of the companion for reminders.

Send `/new` in Telegram for a fresh conversation, or refresh stored prompts from the CLI (check `hermes sessions --help`; it is usually `sessions refresh-prompts`).

## The assistant created its own skill
Hermes agents can write skills. A self-made skill can contradict your instructions. Look in the profile's `skills/` folder for directories you did not add and remove them. `SOUL.md` tells the model not to write skills unless asked, and the example config options that turn off background self-editing help too.

## Reminders go through cron instead of the companion
Disable the `cronjob` toolset for Telegram (`hermes -p porterly tools disable cronjob --platform telegram`), substituting your profile name if it differs. Then start a new conversation (see the first item).

## The slash command menu is missing commands
Telegram shows at most 60 commands, and Hermes registers more than that and rewrites the global menu every time it starts. Porterly sets chat-scoped menus for the allowed chats at startup, which override the global ones. If your menu is still wrong, restart the gateway, or set a priority list in Hermes' Telegram `command_menu` setting.

## /help and /start look different from Hermes' own
Hermes' built-in commands can't be re-registered by a plugin, so Porterly intercepts `/help` and `/start` with its own handler that runs before Hermes'.

## The tick (reaction) does not mark a reminder done
Reactions in a group only reach the bot if it is a **group admin**. Make the bot an admin, or use the Done button.

## "Away" and "home" are wrong, or presence stops working
iPhones use a private (rotating) Wi-Fi address per network. Set Private Wi-Fi Address to off or Fixed for your home network, and update `PHONE_MAC`. Also check `PHONE_IP` is still the phone's address (use a DHCP reservation). A short Wi-Fi drop can cause a brief "away"; Porterly suppresses arrival reminders for drops shorter than about 10 minutes, but a leave reminder can still fire first.

## Place reminders never fire
They need Telegram **live location** shared in the chat. A single dropped pin is treated as a place to save, not as tracking.

## Copying the code from a Mac breaks the Python compile
macOS adds `._*` files to tar archives, and Python then fails when compiling the package. Create archives with `COPYFILE_DISABLE=1 tar czf - --no-xattrs --exclude '._*' ...`, and clean up with `find . -name '._*' -delete`.

## Gmail says the token was revoked (invalid_grant)
The refresh token was revoked or expired. If your OAuth consent screen is still in Testing, tokens expire after 7 days; set it to In production. Then sign in again with the SSH tunnel steps in INSTALL.md (`python -m companion_core.google_auth`).

## Voice notes do not work
Install the `voice` extra (`pip install -e ".[voice]"`, or `scripts/setup.sh --voice`) into the same Python the gateway uses, and install `ffmpeg` on the server. The first voice note downloads the speech model, so it can be slow.

## ImportError for aiohttp, webauthn, pywebpush...
Hermes starts its Python in isolated mode (`-I`), which ignores `PYTHONPATH` and user site folders. Side folders on `PYTHONPATH` are therefore not seen by the gateway. Install Porterly's dependencies directly into the gateway's own virtual environment (`scripts/setup.sh --hermes-python /path/to/venv/bin/python`). Note the path of that venv can change when Hermes upgrades itself.

## Changes to .env have no effect
Check the environment override list in [CONFIGURATION.md](CONFIGURATION.md). For those keys, remove the override from the service environment to use the value from `.env`. Changes to `.env` reload automatically.

## Topics (forum mode) in a group
Switching a group to topics changes its chat id. Update `COMPANION_CHAT_ID` if you do.
