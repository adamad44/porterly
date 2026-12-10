"""Telegram cards built without the model: /today, /reminders, /inbox, /places, /help and email drafts.

House style (keep it consistent): one leading glyph at most, bold for the thing that matters,
italics for secondary detail, short lines, no jargon. British English.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import json
import subprocess
import time

from . import config, geo, mail, reminders, store, tg


def _greeting() -> str:
    h = dt.datetime.now(config.TZ).hour
    part = "morning" if 5 <= h < 12 else "afternoon" if h < 17 else "evening"
    name = config.owner_name()
    return f"Good {part}, {name}." if name else f"Good {part}."


def app_link(start: str = "") -> str:
    link = config.miniapp_link()
    return f"{link}?startapp={start}" if link and start else link


# ---------------------------------------------------------------- email draft card
def _who(addr: str) -> str:
    name, a = email.utils.parseaddr(addr or "")
    return name or a or addr


def draft_text(d: dict, note: str = "") -> str:
    to = tg.esc(d["to_addr"])
    cc = f"\n<i>Cc {tg.esc(d['cc'])}</i>" if d.get("cc") else ""
    body = tg.esc(d["body"].strip())
    if len(body) > 3200:
        body = body[:3200] + "…"
    subj = tg.esc(d["subject"])
    if d["status"] == "sent":
        return f"✓ <b>Sent to {to}</b>\n<i>{subj}</i>"
    if d["status"] == "discarded":
        return f"<s>Draft to {tg.esc(_who(d['to_addr']))} · {subj}</s>\n<i>Discarded</i>"
    if d["status"] in ("sending", "send_unknown"):
        return f"✉️ <b>{subj}</b>\n<i>Check Gmail Sent before sending another copy.</i>"
    src = mail.source_label(d["id"])
    src = f"\n<i>Address from {tg.esc(src)}</i>" if src else ""
    out = f"✉️ <b>{subj}</b>\n<b>To</b> {to}{cc}{src}\n<blockquote expandable>{body}</blockquote>"
    return out + (f"\n{tg.esc(note)}" if note else "")


def draft_kb(d: dict, confirmation: str | None = None) -> dict:
    if d["status"] != "draft":
        return tg.kb([])
    i = d["id"]
    if confirmation:
        return tg.kb([[("Send now", f"cmp:dsend2:{i}:{confirmation}"), ("Cancel", f"cmp:dback:{i}:{confirmation}")]])
    rows = [[("Send", f"cmp:dsend:{i}")]]
    link = app_link(f"draft_{i}")
    if link:
        rows[0].append(("Edit", f"url:{link}"))
    rows.append([("Save to Gmail", f"cmp:dsave:{i}"), ("Discard", f"cmp:ddisc:{i}")])
    return tg.kb(rows)


def post_draft(d: dict) -> int | None:
    mid = tg.send(draft_text(d), draft_kb(d))
    if mid:
        store.run("UPDATE drafts SET msg_id=? WHERE id=?", (mid, d["id"]))
    return mid


def refresh_draft(did: int, note: str = "") -> None:
    d = mail.get_draft(did)
    if d and d.get("msg_id"):
        tg.edit(d["msg_id"], draft_text(d, note), draft_kb(d))


# ---------------------------------------------------------------- presence
def presence_phrase() -> str:
    """'You're home' / 'You're out' / '' — plus where, when live location knows."""
    p = store.kv_get("presence", {})
    if p.get("state") == "home":
        return "You're home"
    where = geo.where_phrase()
    if p.get("state") == "away":
        return f"You're out{(' — ' + where) if where else ''}"
    return ""


def presence_line() -> str:
    p = store.kv_get("presence", {})
    if not p.get("state"):
        return "I haven't spotted your phone on the home Wi-Fi yet."
    since = ""
    if p.get("since"):
        since = " since " + reminders.short_time(p["since"]).replace("tomorrow ", "")
    if p["state"] == "home":
        return f"🏠 You're home{since}."
    where = geo.where_phrase()
    return f"You're out{since}" + (f" — {where}." if where else ".")


# ---------------------------------------------------------------- reminders
def _day_label(ts: float) -> str:
    d = dt.datetime.fromtimestamp(ts, config.TZ).date()
    delta = (d - dt.datetime.now(config.TZ).date()).days
    if delta <= 0:
        return "Today"
    if delta == 1:
        return "Tomorrow"
    if delta < 7:
        return d.strftime("%A")
    return d.strftime("%A %-d %B")


def _rem_line(r: dict, with_day: bool = False) -> str:
    icon = reminders.ICON.get(r["kind"], "🔔")
    t = tg.esc(r["text"])
    if r["kind"] == "time":
        d = dt.datetime.fromtimestamp(r["due_at"], config.TZ)
        when = reminders.short_time(r["due_at"]) if with_day else reminders.clock(d)
        rep = {"daily": " · every day", "weekdays": " · weekdays", "weekly": " · weekly"}.get(r.get("repeat") or "", "")
        return f"{icon} {t} — <i>{when}{rep}</i>"
    return f"{icon} {t} — <i>{tg.esc(r['when'])}</i>"


def reminders_text(limit: int = 20) -> str:
    rs = reminders.pending()
    if not rs:
        return "<b>Reminders</b>\nNothing on the list. Just tell me what to remember."
    timed = [r for r in rs if r["kind"] == "time"]
    trig = [r for r in rs if r["kind"] != "time"]
    lines, n, last = ["<b>Reminders</b>"], 0, None
    for r in timed:
        if n >= limit:
            break
        label = _day_label(r["due_at"])
        if label != last:
            lines.append(f"\n<b>{label}</b>")
            last = label
        lines.append(_rem_line(r))
        n += 1
    if trig and n < limit:
        lines.append("\n<b>When you…</b>")
        for r in trig[: limit - n]:
            lines.append(_rem_line(r))
            n += 1
    if len(rs) > n:
        lines.append(f"\n<i>…and {len(rs) - n} more in the app</i>")
    return "\n".join(lines)


def reminders_kb() -> dict | None:
    link = app_link("reminders")
    return tg.kb([[("Open in app", f"url:{link}")]]) if link else None


# ---------------------------------------------------------------- places
def places_text() -> str:
    ps = geo.places()
    lines = ["<b>Places</b>"]
    if not ps:
        lines.append("None saved yet. Drop a pin in the chat (📎 → Location) and I'll offer to save it.")
    for p in ps:
        extra = f" — <i>{p['pending']} reminder{'s' if p['pending'] != 1 else ''}</i>" if p["pending"] else ""
        lines.append(f"📍 {tg.esc(p['name'])}{extra}")
    if not reminders.live_location_on():
        lines.append("\n<i>Place reminders work while your live location is shared in this chat.</i>")
    return "\n".join(lines)


# ---------------------------------------------------------------- inbox
def inbox_text_kb(limit: int = 6) -> tuple[str, dict | None]:
    if not mail.configured():
        return "Email isn't connected yet — it needs a one-time Google sign-in.", None
    try:
        ms = mail.list_messages(limit=limit, unread_only=True)
    except Exception:
        return "I couldn't reach your inbox just now. Try again in a moment.", None
    if not ms:
        link = app_link("mail")
        return "<b>Inbox</b>\nNothing unread. 👌", (tg.kb([[("Open Mail", f"url:{link}")]]) if link else None)
    lines = [f"<b>Inbox</b> · {len(ms)}{'+' if len(ms) >= limit else ''} unread"]
    rows = []
    for m in ms:
        snip = tg.esc((m.get("snippet") or "")[:90])
        lines.append(f"\n<b>{tg.esc(m['from'][:40])}</b> — {tg.esc(m['subject'][:80])}" +
                     (f"\n<i>{snip}…</i>" if snip else ""))
        link = app_link(f"m_{m['id']}")
        if link:
            rows.append((f"{m['from'][:18]}", f"url:{link}"))
    kb = [rows[i:i + 2] for i in range(0, len(rows), 2)]
    return "\n".join(lines), (tg.kb(kb) if kb else None)


# ---------------------------------------------------------------- business
def _biz(*args: str) -> dict | list | None:
    try:
        out = subprocess.run([config.business_cmd(), *args], capture_output=True, text=True, timeout=45)
        if out.returncode != 0:
            return None
        # biz prints the JSON, then sometimes a "# N rows" preview: decode only the first value
        return json.JSONDecoder().raw_decode(out.stdout.lstrip())[0]
    except Exception:
        return None


def business_lines() -> list[str]:
    if not config.business_enabled():
        return []
    cache = store.kv_get("biz_cache")
    if cache and time.time() - cache["ts"] < 600 and cache.get("v") == 4:
        return cache["lines"]
    lines = []

    def _day(n):
        return (dt.datetime.now(config.TZ) - dt.timedelta(days=n)).strftime("%Y-%m-%d")

    def money(x):
        return f"{config.currency_symbol()}{float(x or 0):,.2f}"

    def n_orders(n):
        return f"{n} order{'s' if n != 1 else ''}"

    # Raw orders (real-time) rather than ShopifyQL analytics, which lagged / returned 0.
    # Fetch from 8 UTC days back and bucket by local date.
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=8)).strftime("%Y-%m-%d")
    orders = _biz("shopify", "orders", "--since", since, "--limit", "250",
                  "--fields", "createdAt cancelledAt currentTotalPriceSet{shopMoney{amount}}")
    try:
        if not isinstance(orders, list):
            raise ValueError("no orders data")
        by_day: dict[str, tuple[float, int]] = {}
        for o in orders:
            if o.get("cancelledAt"):
                continue
            ts = dt.datetime.fromisoformat(str(o["createdAt"]).replace("Z", "+00:00")).astimezone(config.TZ)
            d = ts.strftime("%Y-%m-%d")
            if d < _day(6):
                continue
            amt = float((((o.get("currentTotalPriceSet") or {}).get("shopMoney") or {}).get("amount")) or 0)
            s, n = by_day.get(d, (0.0, 0))
            by_day[d] = (s + amt, n + 1)
        today = _day(0)
        yday = _day(1)
        t, y = by_day.get(today, (0.0, 0)), by_day.get(yday, (0.0, 0))
        wk = (sum(v[0] for v in by_day.values()), sum(v[1] for v in by_day.values()))
        lines.append(f"Shop today: {money(t[0])} · {n_orders(t[1])}")
        lines.append(f"Yesterday {money(y[0])} ({y[1]}) · 7 days {money(wk[0])} ({wk[1]})")
    except Exception:
        pass
    vids = _biz("tiktok", "videos", "--limit", "40")
    if isinstance(vids, list) and vids:
        cutoff = _day(6)
        week = [v for v in vids if str(v.get("time", ""))[:10] >= cutoff]
        views = sum(int(v.get("views") or 0) for v in week)
        last = max(str(v.get("time", "")) for v in vids)[:10]
        when = {_day(0): "today",
                _day(1): "yesterday"}.get(last)
        if not when:
            try:
                when = time.strftime("%-d %b", time.strptime(last, "%Y-%m-%d"))
            except Exception:
                when = last
        lines.append(f"TikTok: {len(week)} video{'s' if len(week) != 1 else ''} this week · {views:,} views · last posted {when}")
    store.kv_set("biz_cache", {"ts": time.time(), "lines": lines, "v": 4})
    return lines


# ---------------------------------------------------------------- today
def today_data() -> dict:
    """Structured day summary (the model's `today` action and the mini app use this)."""
    now = time.time()
    rs = [r for r in reminders.pending() if r["kind"] != "time" or (r["due_at"] or 0) < now + 36 * 3600]
    out = {"date": dt.datetime.now(config.TZ).strftime("%A %-d %B"), "presence": presence_phrase(),
           "coming_up": [{"text": r["text"], "when": r["when"]} for r in rs[:8]],
           "later_count": len(reminders.pending()) - len(rs)}
    if mail.configured():
        try:
            unread = mail.list_messages(limit=8, unread_only=True)
            out["unread"] = [{"from": m["from"], "subject": m["subject"]} for m in unread]
        except Exception:
            out["unread_error"] = True
    out["business"] = business_lines()
    return out


def today_text() -> str:
    data = today_data()
    sub = data["date"] + (f" · {data['presence']}" if data["presence"] else "")
    lines = [f"<b>{_greeting()}</b>", sub]
    now = time.time()
    rs = [r for r in reminders.pending() if r["kind"] != "time" or (r["due_at"] or 0) < now + 36 * 3600]
    lines.append("\n<b>Coming up</b>")
    if rs:
        lines += [_rem_line(r, with_day=True) for r in rs[:7]]
        if len(rs) > 7:
            lines.append(f"<i>…and {len(rs) - 7} more</i>")
    else:
        lines.append("<i>Nothing in the next day and a half.</i>")
    if "unread" in data:
        u = data["unread"]
        lines.append("\n<b>Inbox</b>")
        if u:
            senders = ", ".join(dict.fromkeys(tg.esc(m["from"][:24]) for m in u[:4]))
            lines.append(f"{len(u)}{'+' if len(u) >= 8 else ''} unread — {senders}")
        else:
            lines.append("Nothing unread.")
    elif data.get("unread_error"):
        lines.append("\n<b>Inbox</b>\n<i>Couldn't check just now.</i>")
    if data["business"]:
        lines.append("\n<b>Business</b>")
        lines += [tg.esc(x) for x in data["business"]]
    return "\n".join(lines)


def today_kb() -> dict | None:
    row = [("Inbox", "cmp:inbox")] if mail.configured() else []
    link = app_link()
    if link:
        row.append(("Open app", f"url:{link}"))
    return tg.kb([row]) if row else None


# ---------------------------------------------------------------- help / welcome
HELP = """<b>At your service{name}.</b>
Just tell me what you need, the way you'd tell a person — typed or as a voice note.

<b>Remember things</b>
“Remind me to call Mum tomorrow evening”
“Bins out every Tuesday at 7pm”

<b>Around the house</b>
“When I get home, remind me to charge the car”
“When I leave, remind me to take my keys”

<b>Places</b>
“Remind me to grab milk when I'm at the supermarket”

<b>Email</b>
“Anything important in my inbox?”
“Reply to Sam saying Thursday works”

<b>Anything else</b>
“What's the cheapest flight to Dublin in March?”
{shop}Send a photo of a letter and I'll pull out the dates.

<i>Nothing is ever sent without your tap, and I only speak when you do — or when a reminder you set is due.</i>"""


def help_text() -> str:
    owner = config.owner_name()
    shop = "“How's the shop doing this week?”\n" if config.business_enabled() else ""
    return HELP.format(name=f", {owner}" if owner else "", shop=shop)


def help_kb() -> dict:
    row = [("Today", "cmp:today"), ("Reminders", "cmp:rems")]
    link = app_link()
    if link:
        row.append(("Open app", f"url:{link}"))
    return tg.kb([row])
