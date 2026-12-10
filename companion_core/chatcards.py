"""Card side channel for the web app (WEBAPP-PLAN §10 "How cards travel").

The companion tool writes a structured card per result into companion.db (`cards`), keyed by the Hermes
session id it was called from. The chat proxy (same process) reads new cards for its run's session after
each `tool.completed` and on `run.completed`, and relays them as SSE `event: card`.

Card kinds and their `data`:
  reminder_set        {"reminder": <reminders.public>, "edited": bool}
  reminder_list       {"reminders": [<reminders.public>, ...]}
  reminder_cancelled  {"reminder": {"id", "text"}}
  today               <cards.today_data()>
  email_draft         {"draft": {"id","to","cc","subject","body","status","version","source","source_label"}}
  places              {"places": [{"name","radius_m","reminders"}, ...]}
"""
from __future__ import annotations

import json
import logging
import time

from . import store

log = logging.getLogger("companion")
KEEP_S = 7 * 24 * 3600
_last_prune = 0.0


def add(session_id: str, kind: str, data: dict, tool_call_id: str | None = None) -> int | None:
    """Store one card. Never raises (a card must never break the tool)."""
    global _last_prune
    if not session_id:
        return None
    try:
        now = time.time()
        cid = store.run("INSERT INTO cards(session_id, tool_call_id, kind, json, created_at) VALUES(?,?,?,?,?)",
                        (session_id, tool_call_id, kind, json.dumps(data, default=str, ensure_ascii=False), now))
        if now - _last_prune > 3600:
            _last_prune = now
            store.run("DELETE FROM cards WHERE created_at < ?", (now - KEEP_S,))
        return cid
    except Exception:
        log.exception("card write failed")
        return None


def max_id() -> int:
    r = store.one("SELECT COALESCE(MAX(id), 0) AS m FROM cards")
    return int(r["m"]) if r else 0


def since(session_ids: list[str] | set[str], after_id: int, limit: int | None = None) -> list[dict]:
    """Cards for any of these sessions with id > after_id, oldest first, as {id, kind, data, created_at}.
    With limit, only the newest `limit` cards (still oldest first)."""
    ids = [s for s in session_ids if s]
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    out = []
    sql = f"SELECT id, kind, json, created_at FROM cards WHERE session_id IN ({q}) AND id > ? "
    args: tuple = (*ids, int(after_id))
    if limit is not None:
        found = store.rows(sql + "ORDER BY id DESC LIMIT ?", (*args, max(0, int(limit))))[::-1]
    else:
        found = store.rows(sql + "ORDER BY id", args)
    for r in found:
        try:
            out.append({"id": r["id"], "kind": r["kind"], "data": json.loads(r["json"]),
                        "created_at": r["created_at"]})
        except ValueError:
            continue
    return out


def is_app_session(session_id: str | None) -> bool:
    """True when the tool call comes from a web-app chat thread (so: no Telegram card posts)."""
    if not session_id:
        return False
    if session_id.startswith("app-"):
        return True
    try:
        return bool(store.one("SELECT 1 AS x FROM chat_threads WHERE session_id=? OR id=?", (session_id, session_id)))
    except Exception:
        return False
