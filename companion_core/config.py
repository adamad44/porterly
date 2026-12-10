"""Settings from the profile and checkout .env files, with overrides documented in CONFIGURATION.md."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HOME = Path(os.path.expanduser("~"))
ROOT = Path(os.environ.get("COMPANION_HOME") or Path(__file__).resolve().parent.parent).expanduser()
DATA = ROOT / "data"
PROFILE_DIR = Path(
    os.environ.get("HERMES_PROFILE_DIR")
    or HOME / ".hermes" / "profiles" / (os.environ.get("HERMES_PROFILE") or "porterly")
).expanduser()
PROFILE_ENV = PROFILE_DIR / ".env"
COMPANION_ENV_FILE = ROOT / ".env"


def _read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return out


def _mtimes() -> tuple:
    out = []
    for p in (PROFILE_ENV, COMPANION_ENV_FILE):
        try:
            out.append(p.stat().st_mtime)
        except FileNotFoundError:
            out.append(0)
    return tuple(out)


@lru_cache(maxsize=2)
def _env_at(_stamp: tuple) -> dict[str, str]:
    merged = _read_env(PROFILE_ENV)
    merged.update(_read_env(COMPANION_ENV_FILE))
    return merged


def env() -> dict[str, str]:
    """Re-read automatically when either .env file changes (no restart needed)."""
    return _env_at(_mtimes())


def get(key: str, default: str = "") -> str:
    return env().get(key, default) or default


def _setting(key: str, default: str = "") -> str:
    return (os.environ.get(key) or get(key, default)).strip()


def _flag(key: str) -> bool:
    return _setting(key).lower() in ("1", "true", "yes", "on")


_tz_name = _setting("TIMEZONE", "UTC")
try:
    TZ = ZoneInfo(_tz_name)
except (ZoneInfoNotFoundError, ValueError, OSError):
    _tz_name = "UTC"
    TZ = ZoneInfo("UTC")


def tz_name() -> str:
    return _tz_name


def owner_name() -> str:
    return _setting("OWNER_NAME", "")


def persona_name() -> str:
    return _setting("PERSONA_NAME", "Assistant") or "Assistant"


def locale() -> str:
    return _setting("LOCALE", "en-GB") or "en-GB"


def english_variant() -> str:
    override = _setting("SPELLING").lower()
    if override in ("british", "american"):
        return override.capitalize()
    loc = locale().lower()
    if loc.startswith(("en-gb", "en-ie", "en-au", "en-nz")):
        return "British"
    if loc.startswith(("en-us", "en-ca")):
        return "American"
    return "British"


def currency_symbol() -> str:
    sym = _setting("CURRENCY_SYMBOL")
    if sym:
        return sym
    loc = locale().lower()
    if loc.startswith("en-gb"):
        return "£"
    if loc.startswith(("en-us", "en-ca", "en-au")):
        return "$"
    if loc.startswith("en-ie"):
        return "€"
    return ""


def model() -> str:
    return _setting("COMPANION_MODEL", "deepseek/deepseek-v4.1-flash-1017") or "deepseek/deepseek-v4.1-flash-1017"


def business_cmd() -> str:
    return _setting("BUSINESS_CMD")


def business_enabled() -> bool:
    return _flag("ENABLE_BUSINESS") and bool(business_cmd())


def gmail_enabled() -> bool:
    return _setting("ENABLE_GMAIL", "true").lower() not in ("0", "false", "no", "off")


def bot_token() -> str:
    return get("TELEGRAM_BOT_TOKEN")


def chat_id() -> str:
    return get("COMPANION_CHAT_ID") or get("TELEGRAM_HOME_CHANNEL")


def allowed_users() -> set[int]:
    raw = get("TELEGRAM_ALLOWED_USERS")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}


def phone_macs() -> set[str]:
    return {m.strip().lower() for m in get("PHONE_MAC").split(",") if m.strip()}


def away_after_s() -> int:
    return int(get("AWAY_AFTER_MIN", "15")) * 60


def webapp_port() -> int:
    return int(get("WEBAPP_PORT", "8787"))


def miniapp_link() -> str:
    """t.me link that opens the mini app (set after BotFather /newapp)."""
    return get("MINIAPP_LINK")


def reminder_channel() -> str:
    channel = _setting("REMINDER_CHANNEL", "telegram").lower()
    return channel if channel in {"telegram", "push", "both"} else "telegram"


# ------------------------------------------------------------------ sandbox switches

def app_env() -> str:
    """'prod' (live, the default) or 'dev' (sandbox)."""
    return _setting("COMPANION_ENV", "prod").lower() or "prod"


def is_dev() -> bool:
    return app_env() == "dev"


def telegram_enabled() -> bool:
    """Dev never talks to Telegram, even if a token is somehow present."""
    return bool(bot_token()) and not is_dev()


def dry_send() -> bool:
    """Email send/save is simulated. Always on in dev."""
    return is_dev() or _flag("COMPANION_DRY_SEND")


def presence_enabled() -> bool:
    if _setting("ENABLE_PRESENCE", "true").lower() in ("0", "false", "no", "off"):
        return False
    return not _flag("COMPANION_NO_PRESENCE") and bool(phone_macs())


# ------------------------------------------------------------------ web app (chat proxy, login)
def hermes_api_base() -> str:
    """Hermes API server used by the chat proxy."""
    base = _setting("HERMES_API_BASE") or f"http://127.0.0.1:{get('API_SERVER_PORT') or 8642}"
    return base.rstrip("/")


def hermes_api_key() -> str:
    return get("API_SERVER_KEY")


def dev_login_token() -> str:
    """Dev-only shared login token. Always empty outside the sandbox."""
    return get("DEV_LOGIN_TOKEN") if is_dev() else ""
