"""How the bot presents itself in Telegram: a short, curated command menu and a friendly profile text.

The engine rewrites the default / all-private / all-group command menus (about 60 technical commands)
every time it starts. Telegram prefers a chat-scoped list over those, so we pin our own short menu to
the group and to each allowed user's private chat. Everything here is idempotent (only writes when
Telegram's current value differs), never raises and is safe to run in a background thread.
"""
from __future__ import annotations

import logging

from . import config, tg

log = logging.getLogger("companion.brand")

def commands() -> list[tuple[str, str]]:
    out = [
        ("today", "Your day at a glance"),
        ("reminders", "Everything I'm keeping track of"),
        ("inbox", "Unread email"),
        ("app", f"Open the {config.persona_name()} app"),
    ]
    if config.business_enabled():
        out.append(("business", "How the business is doing"))
    out += [
        ("new", "Start a fresh conversation"),
        ("help", "What I can do"),
    ]
    return out


def short_description() -> str:
    return "Your personal assistant. Reminders, email and errands — just ask."


def description() -> str:
    return (
        f"Hello — I'm {config.persona_name()}, a personal assistant.\n\n"
        "I keep track of reminders (at a set time, when you get home, or when you reach a place), "
        "keep an eye on your email and draft replies, and help with everyday questions and errands.\n\n"
        "Just tell me what you need in plain words, typed or as a voice note — for example: "
        "“Remind me to call Mum tomorrow evening.”\n\n"
        "Nothing is ever sent on your behalf without your tap."
    )


def _scopes() -> list[dict]:
    """The group chat plus each allowed user's private chat (deduplicated, order kept)."""
    ids: list[int] = []
    raw = config.chat_id()
    try:
        if raw:
            ids.append(int(raw))
    except ValueError:
        log.warning("brand: chat id %r is not a number; skipping the group menu", raw)
    for uid in sorted(config.allowed_users()):
        if uid not in ids:
            ids.append(uid)
    return [{"type": "chat", "chat_id": i} for i in ids]


def _wanted_commands() -> list[dict]:
    return [{"command": c, "description": d} for c, d in commands()]


def _same_commands(current, wanted: list[dict]) -> bool:
    if not isinstance(current, list):
        return False
    have = [(c.get("command"), c.get("description")) for c in current if isinstance(c, dict)]
    return have == [(c["command"], c["description"]) for c in wanted]


def apply_commands() -> dict:
    """Pin the short menu to each chat scope; returns {chat_id: "ok" | "unchanged" | "failed"}."""
    wanted = _wanted_commands()
    out: dict = {}
    for scope in _scopes():
        key = scope["chat_id"]
        try:
            current = tg.call("getMyCommands", scope=scope)
            if _same_commands(current, wanted):
                out[key] = "unchanged"
                continue
            ok = tg.call("setMyCommands", commands=wanted, scope=scope)
            out[key] = "ok" if ok else "failed"
            if not ok:  # e.g. the user hasn't opened a private chat with the bot yet
                log.info("brand: couldn't set the command menu for chat %s", key)
        except Exception:
            log.exception("brand: command menu for chat %s failed", key)
            out[key] = "failed"
    return out


def _apply_text(get_method: str, set_method: str, field: str, wanted: str) -> str:
    try:
        current = tg.call(get_method) or {}
        if isinstance(current, dict) and current.get(field) == wanted:
            return "unchanged"
        return "ok" if tg.call(set_method, **{field: wanted}) else "failed"
    except Exception:
        log.exception("brand: %s failed", set_method)
        return "failed"


def apply() -> dict:
    """Make the bot's menu and profile text match the house style. Never raises."""
    result: dict = {}
    try:
        if not config.bot_token():
            log.info("brand: no bot token configured; nothing to do")
            return {"skipped": "no bot token"}
        result["commands"] = apply_commands()
        result["short_description"] = _apply_text("getMyShortDescription", "setMyShortDescription",
                                                   "short_description", short_description()[:120])
        result["description"] = _apply_text("getMyDescription", "setMyDescription", "description",
                                            description()[:512])
        log.info("brand applied: %s", result)
    except Exception:
        log.exception("brand: apply failed")
    return result
