"""Hermes plugin: wires the companion (companion_core) into the Hermes assistant.

- one compact `companion` tool for the model (reminders, places, presence, today, email)
- Telegram handlers that run BEFORE the engine's own and never start a model turn:
  /help and /start, buttons (cmp:*), location pins + live location, place-naming replies, ✅ reactions
- slash commands /today /reminders /inbox /places /home /app that answer from code
- a plain-English overlay for the engine's own chat messages (locales/en.yaml)
"""
from __future__ import annotations

import asyncio
import datetime as dt
import email.utils
import json
import logging
import os
import re
import secrets
import sys
import time
from pathlib import Path

# COMPANION_HOME (sandbox) or the folder this plugin really lives in
_ROOT = os.environ.get("COMPANION_HOME") or str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from companion_core import cards, chatcards, config, geo, mail, reminders, store, tg  # noqa: E402

# Dev only: optional libraries kept outside the Hermes venv. The Hermes launcher runs Python with -I
# and drops PYTHONPATH, so the sandbox names the folder in its companion .env instead. Appended,
# so the venv's own packages always win. Live never sets it and installs into its venv.
_PYLIB = config.get("COMPANION_PYLIB") if config.is_dev() else ""
if _PYLIB and os.path.isdir(_PYLIB) and _PYLIB not in sys.path:
    sys.path.append(_PYLIB)

log = logging.getLogger("companion.plugin")

LOCALE_FILE = Path(__file__).resolve().parent / "locales" / "en.yaml"
SEND_APPROVAL_TTL_S = 600
INTERRUPT_NOTICE = "I was restarting and lost that one — please send it again."
SORRY = "Sorry, that didn't work."

# ------------------------------------------------------------------ the model's tool
SCHEMA = {
    "name": "companion",
    "description": (
        "The user's reminders, places, home/away, day summary and email. Use this for EVERY reminder (never cron). "
        "Times (`when`, `after`) can be plain words exactly as the user said them — 'tomorrow 9am', 'in 90 minutes', "
        "'friday evening', '17 dec 6pm' — or ISO local time; they are understood for you, so there is no need to "
        "look up the clock (every result includes `now`). Actions: "
        "remind(text, kind, ...): kind=time needs `when`, optional repeat=daily|weekdays|weekly; "
        "kind=arrive / leave = when the user gets home / leaves home; kind=place_enter / place_exit need "
        "place=<saved place name>; optional `after` = don't fire before then. "
        "list; cancel(id); edit(id, text?, when?). "
        "today = their day at a glance (coming up, unread email{business}). "
        "places; save_place(name, lat?, lon?, radius_m? — without lat/lon uses their last shared location); "
        "remove_place(name). status = home or out, and where. "
        "email_list(query? Gmail search, unread_only?, limit?); email_read(id); "
        "email_draft(to, subject, body, cc?, reply_to_id?, source?) puts a draft card with Send and Edit buttons in the "
        "chat — you can never send email yourself. For a NEW email to a company or person (no reply_to_id), `to` must "
        "be a real address you verified, `body` is written in the user's voice and signed with their name, and `source` is the "
        "page URL where you found the address (shown on the card). email_compose is the same as email_draft. "
        "Results carry ids for follow-up calls: never show ids to the user. Confirm in one short line using the "
        "`when` wording; on `error`, tell them plainly in a few words."),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": [
                "remind", "list", "cancel", "edit", "today", "places", "save_place", "remove_place", "status",
                "email_list", "email_read", "email_draft", "email_compose"]},
            "text": {"type": "string", "description": "What to remind them about, in their words."},
            "kind": {"type": "string", "enum": ["time", "arrive", "leave", "place_enter", "place_exit"]},
            "when": {"type": "string", "description": "Plain words ('tomorrow 9am', 'in 2 hours') or ISO."},
            "after": {"type": "string", "description": "Don't fire before this time. Plain words or ISO."},
            "repeat": {"type": "string", "enum": ["daily", "weekdays", "weekly"]},
            "place": {"type": "string", "description": "A saved place name."},
            "id": {"type": "string"}, "name": {"type": "string"},
            "lat": {"type": "number"}, "lon": {"type": "number"}, "radius_m": {"type": "number"},
            "query": {"type": "string"}, "unread_only": {"type": "boolean"}, "limit": {"type": "integer"},
            "to": {"type": "string"}, "cc": {"type": "string"}, "subject": {"type": "string"},
            "body": {"type": "string"}, "reply_to_id": {"type": "string"},
            "source": {"type": "string", "description": "URL of the page where the recipient address was found."},
        },
        "required": ["action"],
    },
}


def _schema() -> dict:
    """The tool schema; `today` mentions business only when the business section is enabled."""
    out = dict(SCHEMA)
    out["description"] = out["description"].replace("{business}", ", business" if config.business_enabled() else "")
    return out


def now_phrase() -> str:
    """'Wednesday 9 December, 6:40pm' (configured timezone)."""
    d = dt.datetime.now(config.TZ)
    return f"{d.strftime('%A %-d %B')}, {reminders.clock(d)}"


def _tool(args: dict, **kw) -> str:
    ctx = {"session_id": str(kw.get("session_id") or ""), "tool_call_id": kw.get("tool_call_id")}
    ctx["app"] = chatcards.is_app_session(ctx["session_id"])
    try:
        out = _dispatch(args or {}, ctx)
    except (ValueError, LookupError) as e:  # bad input: the message is already plain English
        out = {"error": _plain_error(e)}
    except Exception as e:  # never raise into the agent
        log.exception("companion tool failed")
        out = {"error": f"That didn't work just now ({str(e)[:160] or type(e).__name__})."}
    out["now"] = now_phrase()
    return json.dumps(out, default=str, ensure_ascii=False)


def _plain_error(e: Exception) -> str:
    if isinstance(e, KeyError):
        return f"{e.args[0] if e.args else 'a value'} is required."
    msg = str(e).strip() or "That didn't work."
    return msg[0].upper() + msg[1:]


def _rid(a: dict) -> int:
    raw = str(a.get("id") or "").strip().lstrip("#")
    if not raw.isdigit():
        raise ValueError("id is required — call list first to find it.")
    return int(raw)


def _slim(r: dict | None) -> dict | None:
    if not r:
        return None
    out = {"id": r["id"], "text": r["text"], "kind": r["kind"], "when": r["when"]}
    if r.get("note"):
        out["note"] = r["note"]
    return out


def _need_mail() -> None:
    if not mail.configured():
        raise ValueError("Email isn't connected yet — it needs a one-time Google sign-in.")


def _card(ctx: dict | None, kind: str, data: dict) -> None:
    """Web-app card side channel (chatcards). No-op without a session id; never raises."""
    if ctx and ctx.get("session_id"):
        chatcards.add(ctx["session_id"], kind, data, ctx.get("tool_call_id"))


def _draft_card(d: dict) -> dict:
    return {"draft": {"id": d["id"], "to": d["to_addr"], "cc": d.get("cc") or "", "subject": d["subject"],
                      "body": d["body"], "status": d["status"], "version": mail.draft_version(d),
                      "source": store.kv_get(f"draftsrc:{d['id']}") or "", "source_label": mail.source_label(d["id"])}}


def _dispatch(a: dict, ctx: dict | None = None) -> dict:
    act = (a.get("action") or "").strip().lower()
    if act == "remind":
        r = reminders.create(a.get("text", ""), a.get("kind") or "time", a.get("when"), a.get("place"),
                             a.get("after"), a.get("repeat"))
        _card(ctx, "reminder_set", {"reminder": r, "edited": False})
        return {"ok": True, "reminder": _slim(r)}
    if act == "list":
        pend = reminders.pending()
        _card(ctx, "reminder_list", {"reminders": pend})
        return {"reminders": [_slim(r) for r in pend]}
    if act == "cancel":
        rid = _rid(a)
        row = store.one("SELECT id, text FROM reminders WHERE id=?", (rid,))
        if not reminders.cancel(rid):
            return {"error": "No open reminder with that id — it may already be done or cancelled."}
        _card(ctx, "reminder_cancelled", {"reminder": {"id": rid, "text": row["text"] if row else ""}})
        return {"ok": True}
    if act == "edit":
        rid = _rid(a)
        if not store.one("SELECT id FROM reminders WHERE id=?", (rid,)):
            return {"error": "No reminder with that id — call list to check."}
        f: dict = {}
        if a.get("text"):
            f["text"] = " ".join(str(a["text"]).split())
        if a.get("when"):
            due = reminders.parse_when(a["when"])
            if due < time.time() - 60:
                raise ValueError("That time has already passed.")
            f.update(kind="time", due_at=due, status="pending")
        if not f:
            return {"error": "Nothing to change — give text or when."}
        r = reminders.update(rid, **f)
        if r:
            _card(ctx, "reminder_set", {"reminder": r, "edited": True})
        return {"ok": True, "reminder": _slim(r)}
    if act == "today":
        data = cards.today_data()
        _card(ctx, "today", data)
        return {"today": data}
    if act == "places":
        pl = [{"name": p["name"], "radius_m": int(p["radius_m"]), "reminders": p["pending"]} for p in geo.places()]
        _card(ctx, "places", {"places": pl})
        return {"places": pl}
    if act == "save_place":
        lat, lon = a.get("lat"), a.get("lon")
        if lat is None or lon is None:
            last = store.kv_get("last_location")
            if not last:
                return {"error": "No location shared yet. Ask the user to drop a pin in the chat (📎 → Location)."}
            lat, lon = last["lat"], last["lon"]
        p = geo.add_place(a.get("name", ""), lat, lon, a.get("radius_m") or 150)
        return {"ok": True, "place": {"name": p["name"], "radius_m": int(p["radius_m"])}}
    if act == "remove_place":
        if not geo.remove_place(a.get("name", "")):
            return {"error": "No saved place by that name."}
        return {"ok": True}
    if act == "status":
        p = store.kv_get("presence", {}) or {}
        return {"home": {"home": True, "away": False}.get(p.get("state")),
                "since": reminders.short_time(p["since"]) if p.get("since") else None,
                "where": getattr(geo, "where_phrase", lambda: "")() or None,
                "live_location_on": reminders.live_location_on(),
                "summary": cards.presence_line()}
    if act == "email_list":
        _need_mail()
        return {"emails": mail.list_messages(a.get("limit") or 10, bool(a.get("unread_only")), a.get("query") or "")}
    if act == "email_read":
        _need_mail()
        if not a.get("id"):
            raise ValueError("id is required — call email_list first to find it.")
        return {"email": mail.read_message(str(a["id"]))}
    if act in ("email_draft", "email_compose"):
        _need_mail()
        d = mail.create_draft(a.get("to", ""), a.get("subject", ""), a.get("body", ""), a.get("cc", ""),
                              a.get("reply_to_id"))
        if a.get("source"):
            mail.set_source(d["id"], str(a["source"]))
        _card(ctx, "email_draft", _draft_card(d))
        if ctx and ctx.get("app"):  # the app shows the card itself; nothing goes to Telegram
            return {"ok": True, "draft_id": d["id"],
                    "note": "The draft is already showing on screen with Send and Edit. "
                            "Reply with one short line only (e.g. 'Here's the draft — tap Send when you're happy.'); "
                            "don't repeat the draft and never say it was sent."}
        cards.post_draft(d)
        return {"ok": True, "draft_id": d["id"],
                "note": "The draft card with Send and Edit buttons is already in the chat. "
                        "Reply with one short line only (e.g. 'Here's the draft — tap Send when you're happy.'); "
                        "don't repeat the draft and never say it was sent."}
    return {"error": f"Unknown action '{act}'."}


# ------------------------------------------------------------------ slash commands (no model)
def _target(source) -> str | None:
    """The Telegram chat a command came from (None = not Telegram, e.g. the terminal)."""
    plat = getattr(getattr(source, "platform", None), "value", getattr(source, "platform", None))
    if source is None or str(plat or "").lower() != "telegram":
        return None
    return str(getattr(source, "chat_id", "") or config.chat_id())


def _plain(html_text: str) -> str:
    text = re.sub(r"<[^>]+>", "", html_text or "")
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _today_card() -> tuple[str, dict | None]:
    return cards.today_text(), cards.today_kb()


def _reminders_card() -> tuple[str, dict | None]:
    return cards.reminders_text(), cards.reminders_kb()


def _places_card() -> tuple[str, dict | None]:
    return cards.places_text(), None


def _home_card() -> tuple[str, dict | None]:
    return cards.presence_line(), None


def _app_card() -> tuple[str, dict | None]:
    link = cards.app_link()
    if not link:
        return "The app isn't switched on yet — it needs a one-time setup step.", None
    return ("📱 <b>Assistant app</b>\nYour day, reminders, places and email in one place.",
            tg.kb([[("Open app", f"url:{link}")]]))


def _card_cmd(build):
    async def handler(raw_args: str = "", source=None, **_kw):
        chat = _target(source)
        try:
            text, markup = await asyncio.to_thread(build)
        except Exception:
            log.exception("companion command failed")
            text, markup = "Sorry, I couldn't put that together just now. Try again in a moment.", None
        if chat is None:  # not Telegram: hand the text back for the engine to show
            return _plain(text)
        await asyncio.to_thread(tg.send, text, markup, False, chat)
        return None
    return handler


# ------------------------------------------------------------------ telegram handlers
def _authorized(user) -> bool:
    return bool(user) and user.id in config.allowed_users()


def _wire(application, adapter):
    from telegram.ext import CallbackQueryHandler, MessageHandler, filters

    # Telegram connecting means we're in the long-lived gateway: start the background runner here
    # (presence watcher, reminder scheduler, mini-app API). File-locked: one per machine.
    try:
        from companion_core import runner
        runner.start_background()
    except Exception:
        log.exception("companion runner failed to start")
    try:
        from telegram.ext import MessageReactionHandler
    except Exception:  # pragma: no cover
        MessageReactionHandler = None

    chat_filter = filters.Chat(chat_id=int(config.chat_id())) if config.chat_id() else filters.ALL

    class _AllowedUser(filters.MessageFilter):
        def filter(self, message):
            return _authorized(message.from_user)

    user_filter = _AllowedUser()

    # ---- /help and /start are engine built-ins: answer them here first with our own card
    class _HelpCommand(filters.MessageFilter):
        _rx = re.compile(r"^/(help|start)(?:@(\w+))?(?:\s|$)", re.IGNORECASE)

        def filter(self, message):
            m = self._rx.match(getattr(message, "text", None) or "")
            if not m:
                return False
            if m.group(2):  # addressed to a bot: only take it if it's us
                try:
                    return m.group(2).lower() == (application.bot.username or "").lower()
                except Exception:
                    return False
            return True

    async def on_help(update, context):
        chat = update.effective_chat
        await asyncio.to_thread(tg.send, cards.help_text(), cards.help_kb(), False, str(chat.id) if chat else None)

    application.add_handler(MessageHandler(
        filters.UpdateType.MESSAGE & _HelpCommand() & (chat_filter | filters.ChatType.PRIVATE) & user_filter,
        on_help))

    # ---- buttons
    async def on_button(update, context):
        q = update.callback_query
        if not _authorized(q.from_user):
            await q.answer("Sorry, that button isn't for you.")
            return
        parts = (q.data or "").split(":")
        act = parts[1] if len(parts) > 1 else ""
        msg_id = q.message.message_id if q.message else 0
        chat = str(q.message.chat.id) if q.message and q.message.chat else None
        try:
            toast = await asyncio.to_thread(_button, act, parts[2:], msg_id, chat, user_id=q.from_user.id)
        except Exception:
            log.exception("companion button failed")
            toast = SORRY
        try:
            await q.answer((toast or "")[:190] or None)
        except Exception:  # an old query can't be answered any more; nothing to do
            log.debug("callback answer failed", exc_info=True)

    application.add_handler(CallbackQueryHandler(on_button, pattern=r"^cmp:"))

    # ---- location pins & live location (never reach the model)
    async def on_location(update, context):
        msg = update.effective_message
        loc = msg.location
        if not loc:
            return
        live = loc.live_period is not None
        edited = update.edited_message is not None
        if edited and not live:  # share stopped
            await asyncio.to_thread(store.kv_set, "live_location_active", None)
            return
        await asyncio.to_thread(geo.on_location, loc.latitude, loc.longitude, live, loc.horizontal_accuracy)
        if live and not edited:
            await asyncio.to_thread(tg.send, "📍 Thanks — I'll use your live location for place reminders.",
                                    None, True, str(msg.chat_id), msg.message_id)
        elif not live:
            venue = getattr(msg, "venue", None)
            title = (venue.title if venue else "") or ""
            await asyncio.to_thread(store.kv_set, f"pin:{msg.message_id}",
                                    {"lat": loc.latitude, "lon": loc.longitude, "title": title})
            await asyncio.to_thread(tg.send, "📍 Save this place?", _pin_kb(msg.message_id, title), True,
                                    str(msg.chat_id), msg.message_id)

    application.add_handler(MessageHandler(filters.LOCATION & chat_filter & user_filter, on_location))

    # ---- replies to "what shall I call this place?"
    class _NamePrompt(filters.MessageFilter):
        def filter(self, message):
            r = getattr(message, "reply_to_message", None)
            if not (r and message.text and r.from_user and r.from_user.is_bot):
                return False
            return bool(store.kv_get(f"nameprompt:{r.message_id}"))

    async def on_place_name(update, context):
        msg = update.effective_message
        key = f"nameprompt:{msg.reply_to_message.message_id}"
        pin = await asyncio.to_thread(store.kv_get, key)
        if not pin:
            return
        try:
            p = await asyncio.to_thread(geo.add_place, msg.text.strip(), pin["lat"], pin["lon"])
        except Exception:
            log.exception("saving a named place failed")
            await asyncio.to_thread(tg.send, SORRY, None, True, str(msg.chat_id))
            return
        await asyncio.to_thread(store.kv_set, key, None)
        await asyncio.to_thread(tg.send, saved_place_text(p["name"]), None, True, str(msg.chat_id))

    application.add_handler(MessageHandler(filters.TEXT & _NamePrompt() & user_filter, on_place_name))

    # ---- ✅ / 👍 reaction on a reminder marks it done (needs the bot to be a group admin)
    if MessageReactionHandler is not None:
        async def on_reaction(update, context):
            mr = update.message_reaction
            if not mr or not _authorized(mr.user):
                return
            emojis = {getattr(r, "emoji", "") for r in (mr.new_reaction or [])}
            if emojis & {"👍", "✅", "👌", "🔥", "💯"}:
                try:
                    await asyncio.to_thread(_mark_msg_done, mr.message_id)
                except Exception:
                    log.exception("reaction handling failed")

        application.add_handler(MessageReactionHandler(on_reaction))


def _pin_kb(pin_id: int, title: str = "") -> dict:
    rows = []
    if title:
        rows.append([(f"📍 {title[:30]}", f"cmp:pname:{pin_id}:{title[:30]}")])
    rows.append([("Home", f"cmp:pname:{pin_id}:Home"), ("Work", f"cmp:pname:{pin_id}:Work"),
                 ("Uni", f"cmp:pname:{pin_id}:Uni")])
    rows.append([("Other name…", f"cmp:psave:{pin_id}")])
    return tg.kb(rows)


def saved_place_text(name: str) -> str:
    n = tg.esc(name)
    if name.strip().lower() == "home":
        return f"Saved <b>{n}</b>. Try: “remind me to … when I get home”."
    return f"Saved <b>{n}</b>. Try: “remind me to … when I'm at {n}”."


def _mark_msg_done(msg_id: int) -> None:
    meta = store.kv_get(f"msg:{msg_id}")
    if not meta:
        return
    for i in meta.get("ids", []):
        store.run("UPDATE reminders SET status='done' WHERE id=? AND status='fired'", (i,))
    text, markup = reminders.render(msg_id)
    if text:
        tg.edit(msg_id, text, markup)


def _who(addr: str) -> str:
    name, a = email.utils.parseaddr(addr or "")
    return name or a or addr or "them"


def _post(build, chat: str | None) -> str:
    text, markup = build()
    tg.send(text, markup, False, chat)
    return ""


def _send_button(act: str, args: list[str], msg_id: int, chat: str | None, user_id: int | None) -> str:
    reopen = "Open the draft and confirm again."
    if not args or not chat or chat != config.chat_id() or user_id is None:
        return reopen
    did = int(args[0])
    draft = mail.get_draft(did)
    if not draft or draft["msg_id"] != msg_id:
        return reopen
    if draft["status"] != "draft":
        cards.refresh_draft(did)
        return "That draft has already been dealt with."

    key = f"draft_send:{did}"
    if act == "dsend":
        token = secrets.token_urlsafe(16)
        store.kv_set(key, [token, user_id, chat, msg_id, mail.draft_version(draft), time.time()])
        note = f"Send to {_who(draft['to_addr'])}?"
        tg.edit(msg_id, cards.draft_text(draft, note), cards.draft_kb(draft, token), chat)
        return ""

    pending = store.kv_get(key)
    if not pending:
        cards.refresh_draft(did)
        return "" if act == "dback" else reopen
    if len(args) != 2 or pending[:4] != [args[1], user_id, chat, msg_id]:
        return reopen
    if not store.run("DELETE FROM kv WHERE key=? AND value=?", (key, json.dumps(pending))):
        return reopen
    if time.time() - pending[5] > SEND_APPROVAL_TTL_S:
        return reopen
    if act == "dback":
        cards.refresh_draft(did)
        return ""

    try:
        mail.send_draft(did, confirmed=mail.draft_content(draft), version=pending[4])
    except (mail.DraftConflict, mail.SendUncertain) as e:
        cards.refresh_draft(did, str(e))
        return "Please check the draft."
    except Exception as e:
        log.warning("Gmail could not send a draft")
        s = str(e)
        why = "Gmail isn't connected." if "invalid_grant" in s or "revoked" in s.lower() \
              else "Gmail refused it — check the address." if "Gmail error 400" in s \
              else "Try again in a moment."
        cards.refresh_draft(did, f"Sorry, that didn't send. {why}")
        return "Not sent"
    cards.refresh_draft(did)
    return "Sent ✓"


def _button(act: str, args: list[str], msg_id: int, chat: str | None = None, *, user_id: int | None = None) -> str:
    # cards on demand (from /help, /today …)
    if act == "today":
        return _post(_today_card, chat)
    if act == "rems":
        return _post(_reminders_card, chat)
    if act == "inbox":
        return _post(cards.inbox_text_kb, chat)
    # reminder actions (ton = old "Tonight" buttons still sitting in the chat)
    if act in {"done", "snz", "eve", "ton", "tmr", "home"}:
        toast = reminders.action(act, int(args[0]), args[1] if len(args) > 1 else "")
        text, markup = reminders.render(msg_id)
        if text:
            tg.edit(msg_id, text, markup)
        return toast
    if act in {"alldone", "allsnz"}:
        meta = store.kv_get(f"msg:{msg_id}", {})
        for i in meta.get("ids", []):
            r = store.one("SELECT status FROM reminders WHERE id=?", (i,))
            if r and r["status"] == "fired":
                reminders.action("done" if act == "alldone" else "snz", i, "60")
        text, markup = reminders.render(msg_id)
        if text:
            tg.edit(msg_id, text, markup)
        return "All done ✓" if act == "alldone" else "I'll remind you in an hour"
    # places
    if act == "pname":
        pin = store.kv_get(f"pin:{args[0]}")
        if not pin:
            return "That pin has expired — send it again."
        p = geo.add_place(":".join(args[1:]), pin["lat"], pin["lon"])
        tg.edit(msg_id, saved_place_text(p["name"]), None, chat)
        return f"Saved {p['name']}"
    if act == "psave":
        pin = store.kv_get(f"pin:{args[0]}")
        if not pin:
            return "That pin has expired — send it again."
        pid = tg.send("What shall I call this place? Just reply with a name.", chat=chat, force_reply=True)
        if pid:
            store.kv_set(f"nameprompt:{pid}", pin)
        return ""
    # Email sends from Telegram require a second tap on the specific draft card.
    if act in {"dsend", "dback", "dsend2"}:
        return _send_button(act, args, msg_id, chat, user_id)
    if act == "dsave":
        mail.save_to_gmail(int(args[0]))
        cards.refresh_draft(int(args[0]), "Saved to your Gmail drafts.")
        return "Saved to Gmail"
    if act == "ddisc":
        mail.discard_draft(int(args[0]))
        cards.refresh_draft(int(args[0]))
        return "Discarded"
    return "That button has expired."


# ------------------------------------------------------------------ engine wording
def _patch_engine_wording() -> None:
    """Swap the few chat-visible sentences the engine hard-codes (not in its string tables).
    Both are looked up at call time, so replacing the module attributes is enough."""
    try:
        from gateway import session_settlement_recovery as ssr
        ssr.RESTART_INTERRUPT_NOTICE = INTERRUPT_NOTICE
        ssr.SHUTDOWN_INTERRUPT_NOTICE = INTERRUPT_NOTICE
    except Exception:
        log.debug("interrupt notice patch skipped", exc_info=True)
    try:
        from agent import turn_explainers
        turn_explainers.EMPTY_RESPONSE_EXPLANATION = (
            "Sorry, I didn't manage a reply that time. Send “continue” to try again.")
    except Exception:
        log.debug("empty-reply wording patch skipped", exc_info=True)


# ------------------------------------------------------------------ registration
def register(ctx):
    ctx.register_tool(name="companion", toolset="companion", schema=_schema(), handler=_tool)
    ctx.register_platform_handler("telegram", _wire)
    for name, build, desc in (
            ("today", _today_card, "Your day at a glance"),
            ("reminders", _reminders_card, "Everything I'm keeping track of"),
            ("inbox", cards.inbox_text_kb, "Unread email"),
            ("places", _places_card, "Saved places"),
            ("home", _home_card, "Am I home?"),
            ("app", _app_card, f"Open the {config.persona_name()} app")):
        try:
            ctx.register_command(name, _card_cmd(build), description=desc)
        except Exception:
            log.exception("couldn't register /%s", name)
    try:
        ctx.register_locale("en", str(LOCALE_FILE))
    except Exception:
        log.exception("companion wording overlay failed to load")
    # Start from the long-lived gateway when the independent app is enabled, even without Telegram.
    if (config.is_dev() or config.get("HERMES_API_BASE")) and "gateway" in sys.argv and "run" in sys.argv:
        try:
            from companion_core import runner
            runner.start_background()
        except Exception:
            log.exception("companion runner failed to start")
    _patch_engine_wording()
