"""Revocable browser sessions. The database holds SHA-256 digests only."""
from __future__ import annotations

import hashlib
import math
import secrets
import time
from typing import TypeGuard

from . import config, store

COOKIE = "cmp_session"
TTL = 30 * 24 * 3600
SLIDE_AFTER = 3600
PASSKEY = "Passkey"
DEV = "Dev access"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def valid_token(token: str | None) -> TypeGuard[str]:
    return bool(token and len(token) == 43 and token.isascii())


def issue(con, label: str, now: float) -> str:
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO app_sessions(token_hash,label,created_at,last_seen,expires_at,device_id) "
                "VALUES(?,?,?,?,?,?)", (digest(token), label, now, now, now + TTL, secrets.token_hex(16)))
    return token


def create(label: str) -> str:
    with store.db() as con:
        return issue(con, label, time.time())


def active(con, token_hash: str, now: float):
    return con.execute(
        "SELECT device_id,label,created_at,last_seen,expires_at FROM app_sessions "
        "WHERE token_hash=? AND revoked=0 AND expires_at>? AND device_id IS NOT NULL AND (label=? OR ?)",
        (token_hash, now, PASSKEY, config.is_dev()),
    ).fetchone()


def verify(token: str | None) -> dict | None:
    if not valid_token(token):
        return None
    token_hash = digest(token)
    now = time.time()
    with store.db() as con:
        row = active(con, token_hash, now)
        if row is None:
            return None
        result = dict(row)
        if now - row["last_seen"] >= SLIDE_AFTER:
            updated = con.execute(
                "UPDATE app_sessions SET last_seen=?,expires_at=? "
                "WHERE token_hash=? AND revoked=0 AND expires_at>? AND last_seen<?",
                (now, now + TTL, token_hash, now, now),
            )
            if updated.rowcount:
                result.update(last_seen=now, expires_at=now + TTL)
            else:
                row = active(con, token_hash, now)
                return dict(row) if row else None
        return result


def revoke(token: str | None) -> bool:
    if not valid_token(token):
        return False
    with store.db() as con, con:
        con.execute("BEGIN IMMEDIATE")
        revoked = con.execute(
            "UPDATE app_sessions SET revoked=1 WHERE token_hash=? AND revoked=0 RETURNING device_id",
            (digest(token),),
        ).fetchone()
        if revoked:
            con.execute("DELETE FROM push_subscriptions WHERE device_id=?", (revoked["device_id"],))
        return revoked is not None


def devices(current_id: str) -> list[dict]:
    rows = store.rows(
        "SELECT device_id AS id,label,created_at,last_seen FROM app_sessions "
        "WHERE device_id IS NOT NULL AND revoked=0 AND (label=? OR ?) AND "
        "(expires_at>? OR EXISTS (SELECT 1 FROM push_subscriptions AS push WHERE push.device_id=app_sessions.device_id)) "
        "ORDER BY last_seen DESC",
        (PASSKEY, config.is_dev(), time.time()),
    )
    return [row | {"current": row["id"] == current_id} for row in rows]


def revoke_device(device_id: str) -> bool:
    with store.db() as con, con:
        con.execute("BEGIN IMMEDIATE")
        revoked = con.execute(
            "UPDATE app_sessions SET revoked=1 WHERE device_id=? AND revoked=0 AND (label=? OR ?)",
            (device_id, PASSKEY, config.is_dev()),
        ).rowcount
        if revoked:
            con.execute("DELETE FROM push_subscriptions WHERE device_id=?", (device_id,))
        return bool(revoked)


def set_cookie(response, token: str, expires_at: float | None = None) -> None:
    max_age = TTL if expires_at is None else max(0, math.ceil(expires_at - time.time()))
    response.set_cookie(COOKIE, token, httponly=True, secure=True, samesite="Strict", path="/",
                        max_age=max_age)


def clear_cookie(response) -> None:
    response.set_cookie(COOKIE, "", httponly=True, secure=True, samesite="Strict", path="/",
                        max_age=0, expires="Thu, 01 Jan 1970 00:00:00 GMT")
