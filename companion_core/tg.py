"""Minimal synchronous Telegram Bot API client (sending only; Hermes owns getUpdates)."""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request

from . import config

log = logging.getLogger("companion.tg")


def call(method: str, **params) -> dict | None:
    if not config.telegram_enabled():  # sandbox, or no token: never touch Telegram
        log.info("telegram %s skipped (disabled in %s)", method, config.app_env())
        return None
    url = f"https://api.telegram.org/bot{config.bot_token()}/{method}"
    body = json.dumps({k: v for k, v in params.items() if v is not None}).encode()
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read())
                return data.get("result")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            if "message is not modified" in detail:
                return None
            log.warning("telegram %s failed (%s): %s", method, e.code, detail)
            if e.code < 500 and e.code != 429:
                return None
        except Exception as e:  # network blip
            log.warning("telegram %s attempt %d: %s", method, attempt + 1, e)
        time.sleep(2 + attempt * 3)
    return None


def kb(rows: list[list[tuple[str, str]]]) -> dict:
    """Inline keyboard from [[(label, callback_data | url:...)]]."""
    out = []
    for row in rows:
        r = []
        for label, data in row:
            if data.startswith("url:"):
                r.append({"text": label, "url": data[4:]})
            else:
                r.append({"text": label, "callback_data": data[:64]})
        out.append(r)
    return {"inline_keyboard": out}


def send(text: str, markup: dict | None = None, silent: bool = False, chat: str | None = None,
         reply_to: int | None = None, force_reply: bool = False) -> int | None:
    if force_reply:
        markup = {"force_reply": True, "selective": True, "input_field_placeholder": "Name this place"}
    res = call("sendMessage", chat_id=chat or config.chat_id(), text=text, parse_mode="HTML",
               reply_markup=markup, disable_notification=silent or None,
               link_preview_options={"is_disabled": True},
               reply_parameters={"message_id": reply_to, "allow_sending_without_reply": True} if reply_to else None)
    return res.get("message_id") if res else None


def edit(msg_id: int, text: str, markup: dict | None = None, chat: str | None = None) -> None:
    call("editMessageText", chat_id=chat or config.chat_id(), message_id=msg_id, text=text,
         parse_mode="HTML", reply_markup=markup or {"inline_keyboard": []},
         link_preview_options={"is_disabled": True})


def esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
