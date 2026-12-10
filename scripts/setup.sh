#!/usr/bin/env bash
# Porterly setup helper. Needs no root. Never deletes anything.
set -euo pipefail

usage() {
  cat <<USAGE
Usage: scripts/setup.sh [--hermes-python PATH] [--voice] [--force] [--help]

  --hermes-python PATH  install into the Hermes gateway's Python (recommended)
  --voice               also install the voice-note extra (faster-whisper)
  --force               replace an existing plugin link
  --help                show this help

Env: HERMES_PROFILE_DIR (default ~/.hermes/profiles/porterly)
USAGE
}

HERMES_PY=""
VOICE=0
FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --hermes-python) [ $# -ge 2 ] || { echo "--hermes-python needs a path" >&2; exit 2; }; HERMES_PY="$2"; shift 2 ;;
    --voice) VOICE=1; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -n "$HERMES_PY" ]; then
  PY="$HERMES_PY"
  [ -x "$PY" ] || { echo "Not executable: $PY" >&2; exit 1; }
else
  PY="$(command -v python3 || true)"
  [ -n "$PY" ] || { echo "python3 not found. Install Python 3.11 or newer." >&2; exit 1; }
fi

if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11 or newer is required ($PY is $("$PY" -c 'import sys; print(sys.version.split()[0])'))." >&2
  exit 1
fi

if [ -z "$HERMES_PY" ]; then
  if [ ! -d .venv ]; then
    echo "Creating .venv ..."
    "$PY" -m venv .venv
  fi
  PY="$ROOT/.venv/bin/python"
fi

SPEC="."
[ "$VOICE" -eq 1 ] && SPEC=".[voice]"
echo "Installing with $PY ..."
"$PY" -m pip install -e "$SPEC"

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
else
  echo ".env already exists, left alone"
fi
chmod 600 .env

mkdir -p data
chmod 700 data

PROFILE_DIR="${HERMES_PROFILE_DIR:-$HOME/.hermes/profiles/porterly}"
LINK="$PROFILE_DIR/plugins/companion"
mkdir -p "$PROFILE_DIR/plugins"
if [ -e "$LINK" ] || [ -L "$LINK" ]; then
  if [ "$FORCE" -eq 1 ]; then
    if [ -L "$LINK" ]; then
      ln -sfn "$ROOT/hermes_plugin" "$LINK"
      echo "Replaced link $LINK"
    else
      echo "$LINK exists and is not a link; not touching it. Move it aside yourself." >&2
    fi
  else
    echo "$LINK already exists, left alone (use --force to replace a link)"
  fi
else
  ln -s "$ROOT/hermes_plugin" "$LINK"
  echo "Linked $LINK -> $ROOT/hermes_plugin"
fi

cat <<NEXT

Next steps:
  1. Edit $ROOT/.env (bot token, allowed user ids, API key).
  2. Enable the plugin: hermes -p <profile> plugins enable companion
  3. Disable Telegram cron jobs: hermes -p <profile> tools disable cronjob --platform telegram
  4. Restart the Hermes gateway.
Replace <profile> with your Hermes profile name (porterly by default).
See INSTALL.md for Gmail, Tailscale, the mini app, the PWA and presence.
NEXT
