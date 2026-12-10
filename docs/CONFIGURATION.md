# Configuration

Copy `.env.example` to `.env` in your clone folder. Porterly loads the Hermes profile `.env` first, then applies the clone's `.env` on top of it. A blank entry in the clone masks the corresponding profile value. Remove that line to inherit the value.

For the following settings, a non-empty process environment value overrides both files. The other settings in the main table are read only from `.env`.

- `OWNER_NAME`, `PERSONA_NAME`, `TIMEZONE`, `LOCALE`, `SPELLING`, `CURRENCY_SYMBOL`, `COMPANION_MODEL`
- `ENABLE_BUSINESS`, `BUSINESS_CMD`, `REMINDER_CHANNEL`, `ENABLE_PRESENCE`
- `COMPANION_ENV`, `COMPANION_DRY_SEND`, `COMPANION_NO_PRESENCE`, `HERMES_API_BASE` (chat proxy)

Comments in `.env` must be on their own lines (trailing comments are not stripped).

Most `.env` changes reload automatically. Restart for startup settings such as `TIMEZONE`, the web port, and the Telegram chat filter, as well as code, persona, and plugin changes.

| Key | Default | Meaning |
|---|---|---|
| `OWNER_NAME` | empty | Your first name. Empty means no name in greetings. |
| `PERSONA_NAME` | `Assistant` | What the assistant calls itself. |
| `TIMEZONE` | `UTC` (example file: `Europe/London`) | IANA time zone name. Falls back to UTC if unknown. |
| `LOCALE` | `en-GB` | Language/region, for example `en-GB`, `en-US`. |
| `SPELLING` | from `LOCALE` | `british` or `american`. |
| `CURRENCY_SYMBOL` | from `LOCALE` | Symbol used in business figures. |
| `COMPANION_MODEL` | `deepseek/deepseek-v4.1-flash-1017` | OpenRouter model for the mini app's draft-writing and "Remind me..." parsing. |
| `OPENROUTER_API_KEY` | empty | Key for those direct calls. Normally already in the Hermes profile `.env`. |
| `TELEGRAM_BOT_TOKEN` | empty | Bot token from BotFather. |
| `TELEGRAM_ALLOWED_USERS` | empty | Comma-separated numeric Telegram user ids allowed to use the bot. |
| `COMPANION_CHAT_ID` | empty | Group chat id for messages. Falls back to `TELEGRAM_HOME_CHANNEL`. |
| `TELEGRAM_HOME_CHANNEL` | empty | Fallback chat id (the Hermes setting). |
| `MINIAPP_LINK` | empty | Mini app link such as `https://t.me/YourBot_bot/App`. |
| `WEBAPP_PORT` | `8787` | Local port of the API and web app (bound to 127.0.0.1). |
| `COMPANION_APP_ORIGIN` | `https://yourserver.your-tailnet.ts.net` | HTTPS origin for passkeys and Telegram mini app requests. Add `:PORT` if the port is different from 443. |
| `COMPANION_LEGACY_ORIGIN` | HTTPS on port 443 of the app host | Optional additional HTTPS origin for Telegram mini app requests. |
| `REMINDER_CHANNEL` | `telegram` | Where fired reminders go: `telegram`, `push` or `both`. |
| `HERMES_API_BASE` | `http://127.0.0.1:<API_SERVER_PORT or 8642>` | Base URL of the Hermes API server used by the PWA chat. |
| `API_SERVER_PORT` | empty (8642) | Hermes API server port. |
| `API_SERVER_KEY` | empty | Hermes API server key. |
| `ENABLE_PRESENCE` | `true` | Wi-Fi home/away detection. Also needs `PHONE_MAC`. |
| `PHONE_MAC` | empty | Phone Wi-Fi address(es), comma-separated, for example `aa:bb:cc:dd:ee:ff`. Use a fixed, non-private address. |
| `PHONE_IP` | empty | Phone's LAN IP, for example `192.168.0.50`. Used to wake its ARP entry. |
| `AWAY_AFTER_MIN` | `15` | Minutes unseen on Wi-Fi before you count as away. |
| `EMAIL_FROM_NAME` | `OWNER_NAME` | Display name on outgoing drafts. Porterly uses the bare address when both names are empty. Gmail requires the OAuth setup in INSTALL.md. |
| `ENABLE_BUSINESS` | `false` | Optional business section on the Today card. |
| `BUSINESS_CMD` | empty | Absolute path of a command that prints JSON, used by the business section. |
| `COMPANION_ENV` | `prod` | `prod` or `dev`. Dev never talks to Telegram or sends email. |
| `COMPANION_DRY_SEND` | empty | `1` logs email send and save-to-Gmail instead of doing it. |
| `COMPANION_NO_PRESENCE` | empty | `1` disables the presence loop. |
| `COMPANION_PYLIB` | empty | Dev only: extra Python path. |
| `DEV_LOGIN_TOKEN` | empty | Dev only: shared login token, 32+ characters. Ignored outside dev. |

Defaults marked "from `LOCALE`" or similar follow the code; check `companion_core/config.py` if in doubt.

## Service environment only

Porterly uses these variables to locate the `.env` files at startup. Set them in the service environment, for example with systemd `Environment=`.

| Key | Default | Meaning |
|---|---|---|
| `COMPANION_HOME` | the code folder | Folder holding `.env` and `data/`. |
| `HERMES_PROFILE_DIR` | `~/.hermes/profiles/<HERMES_PROFILE>` | Hermes profile folder. Set this when running `scripts/setup.sh` to link the plugin into a different profile folder. |
| `HERMES_PROFILE` | `porterly` | Profile name, used if `HERMES_PROFILE_DIR` is empty. |
