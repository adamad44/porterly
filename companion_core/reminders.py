"""Reminders: time, home arrive/leave and place enter/exit. Firing costs no LLM tokens."""
from __future__ import annotations

import datetime as dt
import logging
import time

from . import config, push, store, tg, timeparse

log = logging.getLogger("companion.reminders")

KINDS = {"time", "arrive", "leave", "place_enter", "place_exit"}
ICON = {"time": "🔔", "arrive": "🏠", "leave": "🚪", "place_enter": "📍", "place_exit": "📍"}


# ---------------------------------------------------------------- time helpers
def parse_when(s: str | float) -> float:
    """ISO or plain English ("tomorrow 9am", "in 90 minutes", "friday evening")."""
    if isinstance(s, (int, float)):
        return float(s)
    try:
        return timeparse.parse(s)
    except timeparse.TimeError as e:
        raise ValueError(f"{e}. Pass the time as words like 'tomorrow 9am' or as ISO local time.") from None


def clock(d: dt.datetime) -> str:
    if (d.hour, d.minute) == (12, 0):
        return "midday"
    if (d.hour, d.minute) == (0, 0):
        return "midnight"
    return d.strftime("%-I:%M%p").lower().replace(":00", "")


def fmt_time(ts: float) -> str:
    d = dt.datetime.fromtimestamp(ts, config.TZ)
    today = dt.datetime.now(config.TZ).date()
    delta = (d.date() - today).days
    if delta == 0:
        day = "today"
    elif delta == 1:
        day = "tomorrow"
    elif 1 < delta < 7:
        day = d.strftime("%A")
    elif delta < 0:
        day = d.strftime("%a %-d %b")
    else:
        day = d.strftime("%a %-d %b") + (f" {d.year}" if d.year != today.year and delta > 300 else "")
    return f"{day} at {clock(d)}"


def short_time(ts: float) -> str:
    """'9pm' today, 'tomorrow 9am', 'Fri 6pm', 'Thu 17 Dec, 9am'."""
    d = dt.datetime.fromtimestamp(ts, config.TZ)
    delta = (d.date() - dt.datetime.now(config.TZ).date()).days
    if delta == 0:
        return clock(d)
    if delta == 1:
        return f"tomorrow {clock(d)}"
    if 1 < delta < 7:
        return f"{d.strftime('%a')} {clock(d)}"
    return f"{d.strftime('%a %-d %b')}, {clock(d)}"


def _at(hour: int, minute: int = 0, days: int = 0) -> float:
    now = dt.datetime.now(config.TZ)
    d = (now + dt.timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return d.timestamp()


def evening_option() -> tuple[str, float] | None:
    """The 'later today' snooze that still makes sense right now (Apple-style adaptive label)."""
    now = dt.datetime.now(config.TZ)
    if now.hour < 17:
        return "This evening", _at(18)
    if now.hour < 20 or (now.hour == 20 and now.minute < 30):
        return "Tonight", _at(21)
    return None


def tonight() -> float:  # kept for old buttons already sitting in the chat
    opt = evening_option()
    return opt[1] if opt else time.time() + 3600


def next_repeat(due: float, repeat: str) -> float | None:
    d = dt.datetime.fromtimestamp(due, config.TZ)
    now = time.time()
    while True:
        if repeat == "daily":
            d += dt.timedelta(days=1)
        elif repeat == "weekly":
            d += dt.timedelta(days=7)
        elif repeat == "weekdays":
            d += dt.timedelta(days=1)
            while d.weekday() >= 5:
                d += dt.timedelta(days=1)
        else:
            return None
        if d.timestamp() > now:
            return d.timestamp()


# ---------------------------------------------------------------- describe
def place_name(pid: int | None) -> str:
    p = store.one("SELECT name FROM places WHERE id=?", (pid,)) if pid else None
    return p["name"] if p else "a place"


def describe_trigger(r: dict) -> str:
    k = r["kind"]
    after = ""
    if r.get("not_before") and r["not_before"] > time.time():
        after = f" (after {short_time(r['not_before'])})"
    if k == "time":
        d = dt.datetime.fromtimestamp(r["due_at"], config.TZ)
        rep = r.get("repeat")
        if rep == "daily":
            return f"every day at {clock(d)}"
        if rep == "weekdays":
            return f"weekdays at {clock(d)}"
        if rep == "weekly":
            return f"every {d.strftime('%A')} at {clock(d)}"
        return fmt_time(r["due_at"])
    if k == "arrive":
        return "when you get home" + after
    if k == "leave":
        return "when you leave home" + after
    if k == "place_enter":
        return f"when you get to {place_name(r['place_id'])}" + after
    if k == "place_exit":
        return f"when you leave {place_name(r['place_id'])}" + after
    return k


def public(r: dict) -> dict:
    return {"id": r["id"], "text": r["text"], "kind": r["kind"], "when": describe_trigger(r),
            "due_at": r.get("due_at"), "status": r["status"], "repeat": r.get("repeat"),
            "place": place_name(r["place_id"]) if r.get("place_id") else None}


# ---------------------------------------------------------------- create / list / cancel
def create(text: str, kind: str = "time", when: str | float | None = None, place: str | None = None,
           after: str | None = None, repeat: str | None = None, source: str = "assistant") -> dict:
    text = " ".join((text or "").split())
    if not text:
        raise ValueError("text is required")
    text = text[0].upper() + text[1:]
    kind = (kind or "time").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {sorted(KINDS)}")
    due = not_before = None
    pid = None
    if kind == "time":
        if when in (None, ""):
            raise ValueError("'when' is required for a timed reminder")
        due = parse_when(when)
        if due < time.time() - 60:
            raise ValueError("that time has already passed")
        if repeat and repeat not in {"daily", "weekdays", "weekly"}:
            raise ValueError("repeat must be daily, weekdays or weekly")
        repeat = repeat or None
    else:
        repeat = None
        if after:
            not_before = parse_when(after)
        if kind.startswith("place"):
            p = store.one("SELECT * FROM places WHERE name=? COLLATE NOCASE", ((place or "").strip(),))
            if not p:
                names = ", ".join(x["name"] for x in store.rows("SELECT name FROM places")) or "none yet"
                raise ValueError(f"unknown place '{place}'. Saved places: {names}. "
                                 "Ask the user to drop a pin of it in the chat (📎 → Location) — it gets a Save button.")
            pid = p["id"]
    # the model sometimes retries a call: don't create the same reminder twice
    dup = store.one("SELECT * FROM reminders WHERE status='pending' AND kind=? AND text=? COLLATE NOCASE AND "
                    "COALESCE(place_id,0)=? AND (due_at IS NULL OR ABS(due_at-?)<90) AND created_at>?",
                    (kind, text, pid or 0, due or 0, time.time() - 600))
    if dup:
        out = public(dup)
        out["note"] = "Already set — not duplicated."
        return out
    rid = store.run(
        "INSERT INTO reminders(text,kind,due_at,not_before,place_id,repeat,created_at,source) VALUES(?,?,?,?,?,?,?,?)",
        (text, kind, due, not_before, pid, repeat, time.time(), source))
    r = store.one("SELECT * FROM reminders WHERE id=?", (rid,))
    out = public(r)
    if kind == "arrive" and store.kv_get("presence", {}).get("state") == "home":
        out["note"] = "The user is home right now, so this fires the next time they get home."
    if kind.startswith("place") and not live_location_on():
        out["note"] = ("Place reminders need live location: ask the user to share their live location in this chat "
                       "(📎 → Location → Share My Live Location → Until I turn it off).")
    return out


def live_location_on() -> bool:
    live = store.kv_get("live_location_active")
    return bool(live and time.time() - live < 30 * 60)


def pending() -> list[dict]:
    rs = store.rows("SELECT * FROM reminders WHERE status='pending' ORDER BY COALESCE(due_at, 9e12), id")
    return [public(r) for r in rs]


def cancel(rid: int) -> bool:
    return bool(store.run("UPDATE reminders SET status='cancelled' WHERE id=? AND status IN ('pending','fired')", (rid,)))


def update(rid: int, **fields) -> dict | None:
    allowed = {"text", "due_at", "kind", "not_before", "place_id", "repeat", "status"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if sets:
        store.run(f"UPDATE reminders SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), rid))
    r = store.one("SELECT * FROM reminders WHERE id=?", (rid,))
    return public(r) if r else None


# ---------------------------------------------------------------- firing (zero tokens)
def _snooze_buttons(i: int) -> list[tuple[str, str]]:
    opts = [("1 hour", f"cmp:snz:{i}:60")]
    eve = evening_option()
    if eve:
        opts.append((eve[0], f"cmp:eve:{i}"))
    opts.append(("Tomorrow", f"cmp:tmr:{i}"))
    if store.kv_get("presence", {}).get("state") != "home":
        opts.append(("At home", f"cmp:home:{i}"))
    return opts


def _buttons(r: dict) -> list[list[tuple[str, str]]]:
    i = r["id"]
    snooze = _snooze_buttons(i)
    return [[("✓ Done", f"cmp:done:{i}")] + snooze[:1], snooze[1:]]


def _later_line(r: dict) -> str:
    if r["kind"] == "time":
        return f"Snoozed until {fmt_time(r['due_at']).replace('today at ', '')}"
    return "I'll remind you " + describe_trigger(r)


def render(msg_id: int) -> tuple[str, dict]:
    meta = store.kv_get(f"msg:{msg_id}", {})
    ids = meta.get("ids", [])
    rs = [store.one("SELECT * FROM reminders WHERE id=?", (i,)) for i in ids]
    rs = [r for r in rs if r]
    header = meta.get("header")
    if not rs:
        return "", tg.kb([])
    rows: list = []
    if len(rs) == 1 and not header:
        r = rs[0]
        icon, t = ICON.get(r["kind"], "🔔"), tg.esc(r["text"])
        if r["status"] == "done":
            text = f"✓ <s>{t}</s>"
        elif r["status"] == "cancelled":
            text = f"<s>{t}</s>"
        elif r["status"] == "pending":
            text = f"{icon} {t}\n<i>{tg.esc(_later_line(r))}</i>"
        else:
            text = f"{icon} <b>{t}</b>"
            rows = _buttons(r)
        return text, tg.kb(rows)
    lines = [f"<b>{tg.esc(header or 'Reminders')}</b>"]
    for r in rs:
        t = tg.esc(r["text"])
        if r["status"] == "done":
            lines.append(f"✓ <s>{t}</s>")
        elif r["status"] == "cancelled":
            lines.append(f"<s>{t}</s>")
        elif r["status"] == "pending":
            lines.append(f"◦ {t} — <i>{tg.esc(_later_line(r).lower())}</i>")
        else:
            lines.append(f"• {t}")
    open_ = [r for r in rs if r["status"] == "fired"]
    if open_:
        rows = [[(f"✓ {r['text'][:26]}", f"cmp:done:{r['id']}")] for r in open_[:6]]
        rows.append([("✓ All done", f"cmp:alldone:{msg_id}"), ("1 hour", f"cmp:allsnz:{msg_id}")])
    return "\n".join(lines), tg.kb(rows)


def _deliver_telegram(ids: list[int], header: str | None) -> bool:
    if config.is_dev():
        return True  # an intentional no-op in the sandbox
    text, markup = render_preview(ids, header)
    mid = tg.send(text, markup)
    if mid:
        store.kv_set(f"msg:{mid}", {"ids": ids, "header": header})
        for i in ids:
            store.run("UPDATE reminders SET msg_id=? WHERE id=?", (mid, i))
        if len(ids) > 1:  # re-render so bundle buttons carry the real message id
            t2, m2 = render(mid)
            tg.edit(mid, t2, m2)
    return bool(mid)


def deliver(ids: list[int], header: str | None, channel: str) -> set[int]:
    if channel == "telegram":
        return set(ids) if _deliver_telegram(ids, header) else set()

    delivered = set()
    fallback = []
    for rid in ids:
        try:
            accepted, failed = push.notify_reminder(rid)
        except Exception:
            log.warning("Web Push was unavailable for a reminder")
            accepted, failed = 0, 1
        if accepted:
            delivered.add(rid)
        if failed or not accepted:
            fallback.append(rid)

    telegram = ids if channel == "both" else fallback
    if telegram:
        telegram_header = header if telegram == ids or len(telegram) > 1 else None
        if _deliver_telegram(telegram, telegram_header):
            delivered.update(telegram)
    return delivered


def _schedule_repeat(r: dict, now: float) -> None:
    if r["kind"] == "time" and r.get("repeat"):
        nxt = next_repeat(r["due_at"], r["repeat"])
        if nxt:
            store.run("INSERT INTO reminders(text,kind,due_at,repeat,created_at,source) VALUES(?,?,?,?,?,?)",
                      (r["text"], "time", nxt, r["repeat"], now, "repeat"))


def fire(rs: list[dict], header: str | None = None) -> None:
    if not rs:
        return
    channel = config.reminder_channel()
    now = time.time()
    fired = []
    for r in rs:
        if channel == "telegram":
            store.run("UPDATE reminders SET status='fired', fired_at=? WHERE id=?", (now, r["id"]))
            _schedule_repeat(r, now)
        else:
            # The due and presence loops can see the same pending arrival reminder.
            r = store.one("UPDATE reminders SET status='fired', fired_at=? WHERE id=? AND status='pending' "
                          "RETURNING *", (now, r["id"]))
            if r is None:
                continue
        fired.append(r)
    if not fired:
        return

    ids = [r["id"] for r in fired]
    delivery_header = header if len(fired) > 1 or len(fired) == len(rs) else None
    delivered = deliver(ids, delivery_header, channel)
    for r in fired:
        if r["id"] not in delivered:
            store.run("UPDATE reminders SET status='pending' WHERE id=? AND status='fired'", (r["id"],))
        elif channel != "telegram":
            _schedule_repeat(r, now)
    store.log_event("fired", ",".join(map(str, ids)) + (" ok" if len(delivered) == len(ids) else " FAILED"))


def render_preview(ids: list[int], header: str | None) -> tuple[str, dict]:
    store.kv_set("msg:0", {"ids": ids, "header": header})
    return render(0)


def due_time() -> list[dict]:
    return store.rows("SELECT * FROM reminders WHERE status='pending' AND kind='time' AND due_at <= ?",
                      (time.time(),))


def trigger_ready(kind: str, place_id: int | None = None) -> list[dict]:
    q = "SELECT * FROM reminders WHERE status='pending' AND kind=? AND (not_before IS NULL OR not_before <= ?)"
    args: tuple = (kind, time.time())
    if place_id is not None:
        q += " AND place_id=?"
        args += (place_id,)
    return store.rows(q, args)


# ---------------------------------------------------------------- button actions
def action(act: str, rid: int, arg: str = "") -> str:
    r = store.one("SELECT * FROM reminders WHERE id=?", (rid,))
    if not r:
        return "That reminder's gone."
    if act == "done":
        store.run("UPDATE reminders SET status='done' WHERE id=?", (rid,))
        return "Done ✓"
    if act == "snz":
        mins = int(arg or 60)
        _rearm_time(rid, time.time() + mins * 60)
        return "I'll remind you in an hour" if mins == 60 else f"I'll remind you in {mins} minutes"
    if act in ("eve", "ton"):
        t = tonight()
        _rearm_time(rid, t)
        return f"I'll remind you {fmt_time(t).replace('today at', 'at')}"
    if act == "tmr":
        t = _at(9, days=1)
        _rearm_time(rid, t)
        return "I'll remind you tomorrow at 9am"
    if act == "home":
        store.run("UPDATE reminders SET kind='arrive', due_at=NULL, repeat=NULL, not_before=NULL, status='pending' "
                  "WHERE id=?", (rid,))
        if store.kv_get("presence", {}).get("state") == "home":
            return "You're home now — I'll remind you next time you get in."
        return "I'll remind you when you get home"
    return "That button's expired."


def _rearm_time(rid: int, ts: float) -> None:
    store.run("UPDATE reminders SET kind='time', due_at=?, repeat=NULL, status='pending' WHERE id=?", (ts, rid))
