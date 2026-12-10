"""SQLite store shared by the Hermes plugin (gateway process) and the companion service."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL,
  kind TEXT NOT NULL,              -- time | arrive | leave | place_enter | place_exit
  due_at REAL,                     -- time reminders: epoch seconds (UTC)
  not_before REAL,                 -- trigger reminders: only fire after this time
  place_id INTEGER,
  repeat TEXT,                     -- NULL | daily | weekdays | weekly
  status TEXT NOT NULL DEFAULT 'pending',  -- pending | fired | done | cancelled
  created_at REAL NOT NULL,
  fired_at REAL,
  msg_id INTEGER,
  source TEXT
);
CREATE INDEX IF NOT EXISTS ix_rem_status ON reminders(status, kind);
CREATE TABLE IF NOT EXISTS places (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  lat REAL NOT NULL, lon REAL NOT NULL,
  radius_m REAL NOT NULL DEFAULT 150,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL, detail TEXT
);
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  to_addr TEXT NOT NULL, cc TEXT, subject TEXT NOT NULL, body TEXT NOT NULL,
  in_reply_to TEXT, refs TEXT, reply_uid TEXT,
  status TEXT NOT NULL DEFAULT 'draft',   -- draft | sent | discarded
  created_at REAL NOT NULL, updated_at REAL NOT NULL,
  msg_id INTEGER, error TEXT, revision INTEGER NOT NULL DEFAULT 0
);
-- web app (WEBAPP-PLAN Phase 1): structured cards written by the companion tool, read by the chat proxy
CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL, tool_call_id TEXT, kind TEXT NOT NULL, json TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS cards_session ON cards(session_id, id);
-- app chat threads: id is the app's stable thread id ('app-…'); session_id is the current Hermes session
-- (starts equal to id; Hermes may move a long thread to a new session id on context compression)
CREATE TABLE IF NOT EXISTS chat_threads (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, title TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_threads_session ON chat_threads(session_id);
CREATE TABLE IF NOT EXISTS voice_notes (
  id TEXT PRIMARY KEY NOT NULL, transcript TEXT NOT NULL, duration REAL NOT NULL,
  waveform TEXT NOT NULL, created_at REAL NOT NULL,
  thread_id TEXT REFERENCES chat_threads(id), sent_at REAL, run_id TEXT
);
CREATE INDEX IF NOT EXISTS voice_notes_thread ON voice_notes(thread_id, sent_at);
CREATE INDEX IF NOT EXISTS voice_notes_created ON voice_notes(created_at);
-- app login sessions (cookie token stored as sha256 hex only)
CREATE TABLE IF NOT EXISTS app_sessions (
  token_hash TEXT PRIMARY KEY, label TEXT, created_at REAL NOT NULL, last_seen REAL NOT NULL,
  expires_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0, device_id TEXT
);
CREATE TABLE IF NOT EXISTS webauthn_credentials (
  credential_id BLOB PRIMARY KEY NOT NULL, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS webauthn_codes (
  kind TEXT PRIMARY KEY, digest TEXT NOT NULL, expires_at REAL
);
CREATE TABLE IF NOT EXISTS webauthn_challenges (
  digest TEXT PRIMARY KEY, operation TEXT NOT NULL, origin TEXT NOT NULL,
  challenge BLOB NOT NULL, expires_at REAL NOT NULL, grant_kind TEXT, grant_digest TEXT
);
CREATE TABLE IF NOT EXISTS webauthn_rate (
  id INTEGER PRIMARY KEY CHECK (id=1), failures INTEGER NOT NULL, retry_at REAL NOT NULL, reset_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
  endpoint TEXT PRIMARY KEY NOT NULL, p256dh TEXT NOT NULL, auth TEXT NOT NULL, device_id TEXT NOT NULL
);
"""


def _connect() -> sqlite3.Connection:
    config.DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA / "companion.db", timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=15000")
    return con


_inited = False


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    global _inited
    con = _connect()
    try:
        if not _inited:
            con.executescript(SCHEMA)
            with con:
                con.execute("BEGIN IMMEDIATE")
                columns = {row["name"] for row in con.execute("PRAGMA table_info(drafts)")}
                if "revision" not in columns:
                    con.execute("ALTER TABLE drafts ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
                columns = {row["name"] for row in con.execute("PRAGMA table_info(app_sessions)")}
                if "device_id" not in columns:
                    con.execute("ALTER TABLE app_sessions ADD COLUMN device_id TEXT")
                con.execute("CREATE UNIQUE INDEX IF NOT EXISTS app_sessions_device ON app_sessions(device_id)")
                columns = {row["name"] for row in con.execute("PRAGMA table_info(push_subscriptions)")}
                if "device_id" not in columns:
                    con.execute("ALTER TABLE push_subscriptions ADD COLUMN device_id TEXT")
                    con.execute("DELETE FROM push_subscriptions WHERE device_id IS NULL")
                con.execute("CREATE INDEX IF NOT EXISTS push_subscriptions_device ON push_subscriptions(device_id)")
            _inited = True
        yield con
    finally:
        con.close()


def rows(sql: str, args: tuple = ()) -> list[dict]:
    with db() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def one(sql: str, args: tuple = ()) -> dict | None:
    r = rows(sql, args)
    return r[0] if r else None


def run(sql: str, args: tuple = ()) -> int:
    with db() as con:
        cur = con.execute(sql, args)
        return cur.lastrowid or cur.rowcount


def kv_get(key: str, default: Any = None) -> Any:
    r = one("SELECT value FROM kv WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def kv_set(key: str, value: Any) -> None:
    run("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)))


def log_event(kind: str, detail: str = "") -> None:
    run("INSERT INTO events(ts,kind,detail) VALUES(?,?,?)", (time.time(), kind, detail))
    run("DELETE FROM events WHERE ts < ?", (time.time() - 60 * 86400,))
