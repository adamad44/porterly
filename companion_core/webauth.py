"""Passkey ceremonies, enrolment, and the app's auth routes."""
from __future__ import annotations

import argparse
import asyncio
import base64
import hmac
import json
import math
import re
import secrets
import time
from urllib.parse import urlsplit

from aiohttp import web

from . import config, store, websession

CHALLENGE_TTL = 120
SETUP_TTL = 600
LOCK_TTL = 900
MAX_FAILURES = 5
MAX_CHALLENGES = 64
MIN_DEV_TOKEN_LENGTH = 32
DEFAULT_ORIGIN = "https://yourserver.your-tailnet.ts.net"
USER_HANDLE = b"assistant-owner"
LOOPBACK_HOST = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?")
BASE64URL = re.compile(r"[A-Za-z0-9_-]+")


def app_origin() -> str:
    return config.get("COMPANION_APP_ORIGIN", DEFAULT_ORIGIN)


def request_origin(request: web.Request) -> str | None:
    """One of our approved origins for this listener, independent of Origin/forwarded headers."""
    if request.remote not in {"127.0.0.1", "::1"}:
        return None
    hosts = request.headers.getall("Host", [])
    if len(hosts) != 1:
        return None
    host = hosts[0].lower()
    if config.is_dev() and LOOPBACK_HOST.fullmatch(host):
        return f"http://{host}"
    origin = app_origin()
    if host == urlsplit(origin).netloc and request.headers.get("Tailscale-User-Login"):
        return origin
    return None


def legacy_origin(request: web.Request) -> str | None:
    # The mini app can use the current app origin or the original HTTPS origin.
    current = app_origin()
    legacy = config.get("COMPANION_LEGACY_ORIGIN", f"https://{urlsplit(current).hostname}")
    hosts = request.headers.getall("Host", [])
    return next((origin for origin in (current, legacy) if hosts == [urlsplit(origin).netloc]), None)


def _error(status: int = 401) -> web.Response:
    messages = {
        401: "Sign-in failed. Please try again.",
        429: "Too many attempts. Try again later.",
        503: "Sign-in is temporarily unavailable.",
    }
    return web.json_response({"error": messages[status]}, status=status)


def _blocked(seconds: float) -> web.Response:
    response = _error(429)
    response.headers["Retry-After"] = str(max(1, math.ceil(seconds)))
    return response


class Rejected(Exception):
    pass


class RetryLater(Exception):
    pass


def _attempt(action, perform):
    """Serialise the limiter and each auth decision across concurrent requests."""
    with store.db() as con, con:
        con.execute("BEGIN IMMEDIATE")
        now = time.time()
        rate = con.execute("SELECT * FROM webauthn_rate WHERE id=1 AND reset_at>?", (now,)).fetchone()
        if rate and rate["retry_at"] > now:
            return _blocked(rate["retry_at"] - now)
        try:
            return perform(con, now)
        except RetryLater:
            return _blocked(CHALLENGE_TTL)
        except Rejected:
            failures = (rate["failures"] if rate else 0) + 1
            delay = LOCK_TTL if failures >= MAX_FAILURES else 2 ** (failures - 1)
            con.execute("INSERT OR REPLACE INTO webauthn_rate VALUES(1,?,?,?)",
                        (failures, now + delay, now + LOCK_TTL))
            con.execute("INSERT INTO events(ts,kind,detail) VALUES(?,'auth_fail',?)", (now, action))
            con.execute("DELETE FROM events WHERE ts<?", (now - 60 * 86400,))
            return _error()


def _decode(value: str) -> bytes:
    if not isinstance(value, str) or not BASE64URL.fullmatch(value):
        raise ValueError
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _compare_code(row, candidate: str, now: float) -> bool:
    actual = row["digest"] if row else "0" * 64
    matched = hmac.compare_digest(actual, websession.digest(candidate))
    return bool(matched and row and (row["expires_at"] is None or row["expires_at"] > now))


def _grant(con, code, token, now):
    enrolled = con.execute("SELECT 1 FROM webauthn_credentials LIMIT 1").fetchone()
    if not code and enrolled and websession.valid_token(token):
        token_hash = websession.digest(token)
        session = websession.active(con, token_hash, now)
        if session and session["label"] == websession.PASSKEY:
            return "session", token_hash
    if not isinstance(code, str) or not 1 <= len(code) <= 128 or not code.isascii():
        raise Rejected
    kind = "recovery" if enrolled else "setup"
    row = con.execute("SELECT * FROM webauthn_codes WHERE kind=?", (kind,)).fetchone()
    if not _compare_code(row, code, now):
        raise Rejected
    return kind, row["digest"]


def _check_grant(con, kind, digest, token, now):
    if kind == "session":
        if not websession.valid_token(token) or not hmac.compare_digest(websession.digest(token), digest):
            raise Rejected
        session = websession.active(con, digest, now)
        if not session or session["label"] != websession.PASSKEY:
            raise Rejected
        return
    row = con.execute("SELECT * FROM webauthn_codes WHERE kind=?", (kind,)).fetchone()
    if (not row or not hmac.compare_digest(row["digest"], digest)
            or (row["expires_at"] is not None and row["expires_at"] <= now)):
        raise Rejected
    if kind == "setup" and con.execute("SELECT 1 FROM webauthn_credentials LIMIT 1").fetchone():
        raise Rejected


def _options(operation, body, origin, token):
    import webauthn
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
        ResidentKeyRequirement, UserVerificationRequirement,
    )

    def perform(con, now):
        grant = (None, None)
        if operation == "register":
            grant = _grant(con, body.get("code"), token, now)
        con.execute("DELETE FROM webauthn_challenges WHERE expires_at<=?", (now,))
        if con.execute("SELECT COUNT(*) FROM webauthn_challenges").fetchone()[0] >= MAX_CHALLENGES:
            raise RetryLater
        ceremony = secrets.token_urlsafe(32)
        challenge = secrets.token_bytes(32)
        rp_id = urlsplit(origin).hostname
        uv = UserVerificationRequirement.REQUIRED
        if operation == "register":
            excluded = [] if grant[0] == "recovery" else [
                PublicKeyCredentialDescriptor(id=row[0])
                for row in con.execute("SELECT credential_id FROM webauthn_credentials")
            ]
            options = webauthn.generate_registration_options(
                rp_id=rp_id, rp_name=config.persona_name(), user_id=USER_HANDLE,
                user_name="assistant", user_display_name=config.persona_name(), challenge=challenge,
                timeout=CHALLENGE_TTL * 1000, exclude_credentials=excluded,
                authenticator_selection=AuthenticatorSelectionCriteria(
                    resident_key=ResidentKeyRequirement.REQUIRED, user_verification=uv),
            )
        else:
            options = webauthn.generate_authentication_options(
                rp_id=rp_id, challenge=challenge, timeout=CHALLENGE_TTL * 1000, user_verification=uv,
            )
        con.execute("INSERT INTO webauthn_challenges VALUES(?,?,?,?,?,?,?)",
                    (websession.digest(ceremony), operation, origin, challenge, now + CHALLENGE_TTL, *grant))
        return web.json_response({"ceremony": ceremony, "publicKey": json.loads(webauthn.options_to_json(options))})

    return _attempt(f"{operation}-options", perform)


def _verified(webauthn, con, operation, credential, challenge, origin):
    """Interpret untrusted authenticator input without logging parser/verifier errors."""
    try:
        response = credential["response"]
        client = json.loads(_decode(response["clientDataJSON"]))
        if client.get("crossOrigin", False) is not False or client.get("origin") != origin:
            raise ValueError
        # Verify the expected challenge with a constant-time comparison too.
        if not hmac.compare_digest(_decode(client["challenge"]), challenge):
            raise ValueError
        identifier = _decode(credential["rawId"])
        if credential["id"] != credential["rawId"]:
            raise ValueError
        expected = dict(credential=credential, expected_challenge=challenge, expected_origin=origin,
                        expected_rp_id=urlsplit(origin).hostname, require_user_verification=True)
        if operation == "register":
            verified = webauthn.verify_registration_response(**expected)
            if verified.credential_id != identifier:
                raise ValueError
            return verified
        handle = response.get("userHandle")
        if handle is not None and not hmac.compare_digest(_decode(handle), USER_HANDLE):
            raise ValueError
    except Exception:
        # py_webauthn may raise parser/cryptographic exceptions containing client data.
        raise Rejected from None

    row = con.execute("SELECT * FROM webauthn_credentials WHERE credential_id=?", (identifier,)).fetchone()
    if row is None:
        raise Rejected
    try:
        verified = webauthn.verify_authentication_response(
            **expected, credential_public_key=row["public_key"], credential_current_sign_count=row["sign_count"],
        )
    except Exception:
        raise Rejected from None
    if verified.credential_id != identifier:
        raise Rejected
    return verified


def _signed_in(con, now, label, old_token, **data):
    con.execute("DELETE FROM webauthn_rate WHERE id=1")
    previous = None
    if websession.valid_token(old_token):
        previous = con.execute(
            "UPDATE app_sessions SET revoked=1 WHERE token_hash=? AND revoked=0 RETURNING device_id,label",
            (websession.digest(old_token),),
        ).fetchone()
    token = websession.issue(con, label, now)
    if previous and previous["device_id"]:
        if previous["label"] == label:
            con.execute(
                "UPDATE push_subscriptions SET device_id=(SELECT device_id FROM app_sessions WHERE token_hash=?) "
                "WHERE device_id=?",
                (websession.digest(token), previous["device_id"]),
            )
        else:
            con.execute("DELETE FROM push_subscriptions WHERE device_id=?", (previous["device_id"],))
    response = web.json_response({"ok": True, **data})
    websession.set_cookie(response, token)
    return response


def _finish(operation, body, origin, old_token):
    import webauthn

    def perform(con, now):
        ceremony = body.get("ceremony")
        if not isinstance(ceremony, str) or len(ceremony) != 43 or not BASE64URL.fullmatch(ceremony):
            raise Rejected
        digest = websession.digest(ceremony)
        pending = con.execute("SELECT * FROM webauthn_challenges WHERE digest=?", (digest,)).fetchone()
        if not pending or pending["origin"] != origin or pending["operation"] != operation:
            raise Rejected
        con.execute("DELETE FROM webauthn_challenges WHERE digest=?", (digest,))
        if pending["expires_at"] <= now:
            raise Rejected
        kind = pending["grant_kind"]
        if operation == "register":
            _check_grant(con, kind, pending["grant_digest"], old_token, now)
        verified = _verified(webauthn, con, operation, body.get("credential"), pending["challenge"], origin)
        extra = {}
        if operation == "register":
            if kind != "recovery" and con.execute(
                "SELECT 1 FROM webauthn_credentials WHERE credential_id=?", (verified.credential_id,),
            ).fetchone():
                raise Rejected
            if kind == "recovery":
                con.execute("DELETE FROM webauthn_credentials")
                con.execute("UPDATE app_sessions SET revoked=1")
                con.execute("DELETE FROM push_subscriptions")
                con.execute("DELETE FROM webauthn_challenges")
                extra["recoveryCode"] = _new_code(con, "recovery")
            if kind == "setup":
                con.execute("DELETE FROM webauthn_codes WHERE kind='setup'")
            con.execute("INSERT INTO webauthn_credentials VALUES(?,?,?)",
                        (verified.credential_id, verified.credential_public_key, verified.sign_count))
        else:
            con.execute("UPDATE webauthn_credentials SET sign_count=? WHERE credential_id=?",
                        (verified.new_sign_count, verified.credential_id))
        return _signed_in(con, now, websession.PASSKEY, old_token, **extra)

    return _attempt(f"{operation}-verify", perform)


def _dev_login(body, old_token):
    expected = config.dev_login_token()
    if not config.is_dev() or len(expected) < MIN_DEV_TOKEN_LENGTH:
        raise web.HTTPNotFound()

    def perform(con, now):
        given = body.get("token")
        if not isinstance(given, str) or len(given) > 1024 or not given.isascii() or not hmac.compare_digest(
            websession.digest(given), websession.digest(expected),
        ):
            raise Rejected
        return _signed_in(con, now, websession.DEV, old_token)

    return _attempt("dev-login", perform)


def _new_code(con, kind, expires_at=None) -> str:
    code = secrets.token_urlsafe(9 if kind == "setup" else 32)
    con.execute("INSERT OR REPLACE INTO webauthn_codes VALUES(?,?,?)",
                (kind, websession.digest(code), expires_at))
    return code


def setup() -> tuple[str, str]:
    with store.db() as con, con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM webauthn_credentials LIMIT 1").fetchone():
            raise SystemExit("A passkey already exists. Use the recovery code to regain access.")
        return _new_code(con, "setup", time.time() + SETUP_TTL), _new_code(con, "recovery")


async def _body(request):
    try:
        data = await request.json()
    except (ValueError, RuntimeError):
        return {}
    return data if isinstance(data, dict) else {}


async def ceremony(request):
    origin = request["app_origin"]
    if not origin.startswith("https://"):
        raise web.HTTPNotFound()
    body = await _body(request)
    operation = request.match_info.route.name.split("-")[0]
    perform = _options if request.match_info.route.name.endswith("-options") else _finish
    try:
        return await asyncio.to_thread(perform, operation, body, origin, request.cookies.get(websession.COOKIE))
    except ImportError:
        return _error(503)


async def dev_login(request):
    return await asyncio.to_thread(_dev_login, await _body(request), request.cookies.get(websession.COOKIE))


async def auth_config(request):
    return web.json_response({"passkeys": request["app_origin"].startswith("https://"),
                              "devLogin": config.is_dev() and len(config.dev_login_token()) >= MIN_DEV_TOKEN_LENGTH})


async def me(request):
    return web.json_response({"ok": True, "passkey": request["app_session"]["label"] == websession.PASSKEY})


async def logout(request):
    await asyncio.to_thread(websession.revoke, request.cookies.get(websession.COOKIE))
    response = web.json_response({"ok": True})
    websession.clear_cookie(response)
    return response


async def devices(request):
    rows = await asyncio.to_thread(websession.devices, request["app_session"]["device_id"])
    return web.json_response({"devices": rows})


async def revoke_device(request):
    identifier = request.match_info["id"]
    revoked = await asyncio.to_thread(websession.revoke_device, identifier)
    response = web.json_response({"ok": revoked}, status=200 if revoked else 404)
    if request["app_session"]["device_id"] == identifier:
        websession.clear_cookie(response)
    return response


def public_routes():
    routes = [web.get("/api/auth/config", auth_config)]
    for operation in ("register", "login"):
        for step in ("options", "verify"):
            routes.append(web.post(f"/api/auth/{operation}/{step}", ceremony, name=f"{operation}-{step}"))
    if config.is_dev():
        routes.append(web.post("/api/auth/dev-login", dev_login))
    return routes


def private_routes():
    return [web.get("/api/auth/me", me), web.post("/api/auth/logout", logout),
            web.get("/api/auth/devices", devices), web.post(r"/api/auth/devices/{id:[0-9a-f]{32}}/revoke", revoke_device)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Manage passkey enrolment")
    parser.add_argument("command", choices=["setup"])
    parser.parse_args()
    setup_code, recovery_code = setup()
    print(f"Setup code (10 minutes): {setup_code}\nRecovery code: {recovery_code}")
