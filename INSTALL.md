# Installing Porterly

Steps that need root are marked **(root)**. Everything else runs as your normal user. Replace `yourserver`, `you@example.com` and similar placeholders with your own values.

## 1. Install Hermes Agent and create a profile

Install Hermes Agent 0.23.x by following the official Hermes documentation, then create a profile for the assistant.

```bash
hermes profile create porterly
```

Porterly finds your profile using these service environment variables (for example, systemd `Environment=`).

- `HERMES_PROFILE_DIR`: the full path of the profile folder.
- `HERMES_PROFILE`: the profile name (default `porterly`). If `HERMES_PROFILE_DIR` is not set, the profile is assumed to be at `~/.hermes/profiles/<HERMES_PROFILE>`.

Put your OpenRouter key in the profile's `.env` and choose your model in the profile's `config.yaml`. The default used here is `deepseek/deepseek-v4.1-flash-1017`. Run the gateway as a service (Hermes explains how) so it restarts on failure.

## 2. Clone Porterly and run the setup script

```bash
git clone https://github.com/adamad44/porterly.git
cd porterly
scripts/setup.sh --hermes-python /path/to/hermes/venv/bin/python
```

Porterly runs from a git checkout. `scripts/setup.sh` uses `pip install -e` to install it in editable mode. Avoid `pip install porterly` because the web apps are served from your clone folder.

The script needs no root. It installs the dependencies, creates `.env` from `.env.example` (mode 600) and `data/` (mode 700), and links `hermes_plugin` into `$HERMES_PROFILE_DIR/plugins/companion`. Pass `--force` to replace an existing link. Run `scripts/setup.sh --help` for all options.

Set `OPENROUTER_API_KEY` in the clone's `.env` for the mini app, or remove that line so Porterly inherits the value from the Hermes profile.

Install into the Hermes gateway's own Python environment (`--hermes-python`). Hermes starts Python in isolated mode, so packages installed anywhere else are not seen (see the troubleshooting guide). Without the flag the script creates `.venv`, which is fine for trying things out or running the tests.

Voice notes are optional. Add `--voice` to the setup command to install the voice extra, and install `ffmpeg` on the server **(root)**. If `av` fails to build, install the FFmpeg development libraries first. On Debian or Ubuntu, run **(root)**:

```bash
sudo apt install ffmpeg libavformat-dev libavcodec-dev libavdevice-dev libavutil-dev libswscale-dev libswresample-dev libavfilter-dev pkg-config
```

## 3. Create the Telegram bot

1. In Telegram, message `@BotFather`, send `/newbot`, and follow the prompts. Copy the token into `TELEGRAM_BOT_TOKEN`.
2. Find your numeric Telegram user id (for example by messaging a user-id bot) and put it in `TELEGRAM_ALLOWED_USERS`. Separate several ids with commas. Anyone not listed is ignored.
3. Optional: create a group, add the bot, and set `COMPANION_CHAT_ID` to the group's chat id (a negative number). Without a group the bot works in a private chat with you.

Put these values in the Hermes profile `.env` for the gateway. In the clone's `.env`, set the same values or remove the duplicate lines to inherit the profile values. Every key is described in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## 4. Enable the plugin

```bash
hermes -p porterly plugins enable companion
```

Use your profile name in place of `porterly` if it differs.

Then stop Hermes' own scheduler from creating reminders. Disable the `cronjob` toolset for Telegram, so every reminder goes through the companion:

```bash
hermes -p porterly tools disable cronjob --platform telegram
```

Copy the example persona into the profile if you want it (see `profile-example/README.md`).

## 5. Gmail (optional)

1. In Google Cloud Console, create a project (for example `your-gcp-project`) and enable the **Gmail API**.
2. Configure the OAuth consent screen: user type **External**. Set the publishing status to **In production**. If you leave it in Testing, refresh tokens expire after 7 days.
3. Create an OAuth client of type **Desktop app**. Download its JSON and save it as `data/google_client.json` (mode 600).
4. Scopes used: `gmail.readonly` and `gmail.compose`. Porterly can read mail and create drafts. Sending happens only after a human tap and confirmation.
5. Sign in. From your own computer, open an SSH tunnel and run the sign-in on the server:

   ```bash
   ssh -L 8788:127.0.0.1:8788 user@yourserver 'cd /path/to/your/clone && .venv/bin/python -u -m companion_core.google_auth'
   ```

   Replace `/path/to/your/clone` with your clone folder on the server. Use the gateway's Python instead of `.venv/bin/python` if you installed there. It prints a URL. Open it in a browser on your computer and approve.
6. Because the app is unverified, Google shows a warning. Choose Advanced, then "Go to <app name> (unsafe)". This is your own app, signing in to your own account.

When it works the command prints `SIGNED_IN` and the token is stored in `data/google_token.json`.

## 6. HTTPS with Tailscale (for the PWA and mini app)

Telegram mini apps and passkeys both need HTTPS. Tailscale gives you a free certificate.

1. Install Tailscale on the server and sign in **(root for the install)**.
2. One-off **(root)**, so later commands don't need sudo:

   ```bash
   sudo tailscale set --operator=$USER
   ```

3. Use Tailscale Serve for the PWA and for a mini app that stays private to your tailnet.

   ```bash
   tailscale serve --bg 8787
   ```

   For a Telegram mini app that needs public internet access, enable Funnel in the Tailscale admin console and use `tailscale funnel --bg --yes 8787` on its listener. Turn it off with `tailscale funnel --https=443 off`. Use a Serve listener for PWA access because it supplies the Tailscale identity header.
4. Set `COMPANION_APP_ORIGIN` to your HTTPS origin, for example `https://yourserver.your-tailnet.ts.net`. Add `:PORT` if the port is different from 443.

Funnel exposes the mini app page at `/`. Its data routes require signed Telegram credentials from an allowed user. The PWA and its sign-in endpoints are available through Serve. PWA data routes require a passkey session.

## 7. Telegram mini app (optional)

1. In BotFather send `/newapp`, pick your bot, and enter your HTTPS URL from step 6. Choose a short name such as `App`.
2. Set `MINIAPP_LINK=https://t.me/YourBot_bot/App` in `.env`.

The `/app` command and the "Edit in app" buttons then open it.

## 8. iPhone PWA (optional)

1. On the iPhone, connect to your tailnet and open your Serve HTTPS URL with `/app/` in **Safari**.
2. Tap Share, then **Add to Home Screen**. Open the new icon.
3. From the clone on the server, run `/path/to/hermes/venv/bin/python -m companion_core.webauth setup` using the gateway's Python and the same Porterly paths as the service. Enter the ten-minute setup code in the app to create a passkey. Store the recovery code privately.
4. Allow notifications when asked (web push needs the app opened from the home screen).
5. To get reminders as push notifications, set `REMINDER_CHANNEL=push` (or `both`) in `.env`. The default is `telegram`.

## 9. Presence: home and away (optional)

Home detection watches whether your phone is on your home Wi-Fi.

1. On the iPhone: Settings, Wi-Fi, tap your network's (i), and turn **Private Wi-Fi Address** off or set it to Fixed. Otherwise the address changes and detection breaks.
2. Copy the Wi-Fi address shown there into `PHONE_MAC` (for example `aa:bb:cc:dd:ee:ff`).
3. Give the phone a fixed IP with a DHCP reservation in your router, and set `PHONE_IP` (for example `192.168.0.50`).
4. The server must be on the same LAN. Leave `ENABLE_PRESENCE=true`.

For "when I get to the gym" style reminders, share Telegram **live location** in the chat, and save places by sending a pin and tapping Save.

## 10. Restart and verify

Restart the gateway so it loads the plugin. If your gateway is a system service you can restart it with `sudo systemctl restart <your gateway unit>` **(root)**. If you cannot use sudo and the unit has `Restart=always`, ending the main process makes systemd restart it:

```bash
kill -TERM $(systemctl show -p MainPID --value <your gateway unit>)
```

Check the service status and the gateway log under `$HERMES_PROFILE_DIR/logs`. The default log folder is `~/.hermes/profiles/porterly/logs`.

```bash
systemctl is-active <your gateway unit>
tail -f "${HERMES_PROFILE_DIR:-$HOME/.hermes/profiles/porterly}/logs/gateway.log"
```

Then in Telegram send `/help`, and `remind me to test this in 2 minutes`. Check the PWA with `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8787/api/state`, which should print `401` (the server is up and requires auth).

Most `.env` settings reload automatically. Restart after changes to startup settings, code, or the persona. If something is off, see [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).
