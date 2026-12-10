"""Web Push for the signed-in home-screen app."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import stat
import tempfile
import time
from urllib.parse import urlsplit

from aiohttp import web

from . import config, store, webauth, websession

log = logging.getLogger("companion.push")
PUSH_HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com"}
APPLE_PUSH_HOST = re.compile(r"(?:[a-z0-9-]+\.)+push\.apple\.com")
KEY = re.compile(r"[A-Za-z0-9_-]+")
SUBSCRIPTIONS = "SELECT endpoint, p256dh, auth, device_id FROM push_subscriptions"


def vapid_key():
    """Publish a complete private key once, even if several requests race."""
    from py_vapid import Vapid

    config.DATA.mkdir(parents=True, exist_ok=True)
    path = config.DATA / "webpush-vapid.pem"
    if not path.exists():
        vapid = Vapid()
        vapid.generate_keys()
        with tempfile.NamedTemporaryFile(dir=config.DATA) as temporary:
            temporary.write(vapid.private_pem())
            temporary.flush()
            os.fsync(temporary.fileno())
            try:
                os.link(temporary.name, path)
            except FileExistsError:
                pass
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as pem:
        if stat.S_IMODE(os.fstat(pem.fileno()).st_mode) != 0o600:
            raise OSError("The VAPID key must have mode 600")
        return Vapid.from_pem(pem.read())


def public_key() -> str:
    from cryptography.hazmat.primitives import serialization

    point = vapid_key().public_key.public_bytes(serialization.Encoding.X962,
                                                serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(point).rstrip(b"=").decode("ascii")


def _endpoint(value) -> str:
    if (not isinstance(value, str) or not value.isascii() or len(value) > 2048
            or any(c.isspace() or ord(c) < 33 for c in value) or "\\" in value or "#" in value):
        raise ValueError
    url = urlsplit(value)
    host = url.netloc.lower()
    if url.scheme != "https" or len(url.path) < 2 or not (host in PUSH_HOSTS or APPLE_PUSH_HOST.fullmatch(host)):
        raise ValueError
    return value


def _decode_key(value, size: int) -> bytes:
    if not isinstance(value, str) or len(value) != (size * 8 + 5) // 6 or not KEY.fullmatch(value):
        raise ValueError
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _subscribe(data: dict, token: str | None) -> bool:
    from cryptography.hazmat.primitives.asymmetric import ec

    endpoint = _endpoint(data.get("endpoint"))
    keys = data.get("keys")
    if not isinstance(keys, dict):
        raise ValueError
    auth, p256dh = keys.get("auth"), keys.get("p256dh")
    _decode_key(auth, 16)
    point = _decode_key(p256dh, 65)
    if point[0] != 4:
        raise ValueError
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
    if not websession.valid_token(token):
        return False
    with store.db() as con, con:
        con.execute("BEGIN IMMEDIATE")
        owner = websession.active(con, websession.digest(token), time.time())
        if owner is None:
            return False
        device_id = owner["device_id"]
        con.execute("DELETE FROM push_subscriptions WHERE device_id=? AND endpoint<>?", (device_id, endpoint))
        con.execute(
            "INSERT INTO push_subscriptions(endpoint,p256dh,auth,device_id) VALUES(?,?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh, auth=excluded.auth, "
            "device_id=excluded.device_id",
            (endpoint, p256dh, auth, device_id),
        )
        return True


def _send(subscriptions: list[dict], data: dict) -> tuple[int, int]:
    """Return accepted and failed counts. Never log provider bodies or endpoint URLs."""
    if not subscriptions:
        return 0, 0
    try:
        from pywebpush import WebPushException, webpush
        from requests import Session

        vapid = vapid_key()
    except Exception:
        log.warning("Web Push is unavailable")
        return 0, len(subscriptions)

    class PushSession(Session):
        def post(self, url, **kwargs):
            return super().post(url, allow_redirects=False, **kwargs)

    payload = json.dumps(data, separators=(",", ":"))
    subject = f"https://{urlsplit(webauth.app_origin()).hostname}"
    accepted = 0
    with PushSession() as session:
        session.trust_env = False
        for row in subscriptions:
            try:
                endpoint = _endpoint(row["endpoint"])
                response = webpush(subscription_info={"endpoint": endpoint, "keys": {
                    "p256dh": row["p256dh"], "auth": row["auth"],
                }}, data=payload, vapid_private_key=vapid, vapid_claims={"sub": subject},
                    ttl=3600, timeout=5, requests_session=session)
                if 200 <= response.status_code < 300:
                    accepted += 1
            except WebPushException as exc:
                status = getattr(exc.response, "status_code", None)
                if status in (404, 410):
                    store.run("DELETE FROM push_subscriptions WHERE endpoint=? AND p256dh=? AND auth=? AND device_id=?",
                              (row["endpoint"], row["p256dh"], row["auth"], row["device_id"]))
            except Exception:
                # Request errors can include the full subscription URL.
                pass
    failures = len(subscriptions) - accepted
    if failures:
        log.warning("Web Push failed for %d subscription(s)", failures)
    return accepted, failures


def notify_reminder(reminder_id: int) -> tuple[int, int]:
    return _send(store.rows(SUBSCRIPTIONS), {"reminder": str(reminder_id)})


def _test(endpoint: str, device_id: str) -> int:
    args = (endpoint, device_id)
    query = SUBSCRIPTIONS + " WHERE endpoint=? AND device_id=?"
    row = store.one(query, args)
    if not row:
        return 404
    accepted, _ = _send([row], {"test": True})
    if accepted:
        return 200
    return 502 if store.one(query, args) else 410


async def get_key(_request):
    return web.json_response({"publicKey": await asyncio.to_thread(public_key)})


async def subscribe(request):
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError
        saved = await asyncio.to_thread(_subscribe, data, request.cookies.get(websession.COOKIE))
    except ValueError:
        return web.json_response({"error": "Invalid notification subscription."}, status=400)
    if not saved:
        return web.json_response({"error": "Please sign in again."}, status=401)
    return web.json_response({"ok": True})


async def test(request):
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError
        endpoint = _endpoint(data.get("endpoint"))
    except ValueError:
        return web.json_response({"error": "Invalid notification subscription."}, status=400)
    status = await asyncio.to_thread(_test, endpoint, request["app_session"]["device_id"])
    if status == 200:
        return web.json_response({"ok": True})
    error = ("Enable notifications again on this device." if status in (404, 410)
             else "The test notification couldn't be sent. Try again in a moment.")
    return web.json_response({"error": error}, status=status)


def routes() -> list:
    return [web.get("/api/push/key", get_key), web.post("/api/push/subscribe", subscribe),
            web.post("/api/push/test", test)]
