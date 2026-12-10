"""Auth tests with isolated SQLite databases and aiohttp routing without a listening socket."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aiohttp import web
from aiohttp.test_utils import make_mocked_request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion_core import config, runner, store, webauth, websession

HTTPS = "https://yourserver.your-tailnet.ts.net:8443"
HOST = urllib.parse.urlsplit(HTTPS).netloc
RP = urllib.parse.urlsplit(HTTPS).hostname
HTTP = "http://localhost:8790"
DEV_PATH = "/api/auth/dev-login"


def encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def decoded(response):
    return json.loads(response.body)


def signed_init_data(bot_token, auth_date):
    values = {"user": json.dumps({"id": 42}), "auth_date": str(auth_date)}
    check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
    signing_key = hmac.digest(b"WebAppData", bot_token.encode(), "sha256")
    values["hash"] = hmac.digest(signing_key, check.encode(), "sha256").hex()
    return urllib.parse.urlencode(values)


class AuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.token = secrets.token_urlsafe(32)
        env = root / ".env"
        env.write_text(f"DEV_LOGIN_TOKEN={self.token}\nCOMPANION_APP_ORIGIN={HTTPS}\n")
        for target, values in [
            (config, dict(DATA=root / "data", COMPANION_ENV_FILE=env, PROFILE_ENV=root / "empty")),
            (store, {"_inited": False}),
        ]:
            self.enterContext(patch.multiple(target, **values))
        self.enterContext(patch.dict(os.environ, COMPANION_ENV="dev"))
        self.app = self.make_app()

    def make_app(self):
        app = runner.make_app()
        app.freeze()
        return app

    async def request(self, method, path, *, body=None, cookie=None, origin=HTTPS, host=HOST,
                      tailnet=True, peer="127.0.0.1", headers=()):
        pairs = [("Host", host), *headers]
        if origin is not None:
            pairs.append(("Origin", origin))
        if tailnet:
            pairs.append(("Tailscale-User-Login", "owner@example.test"))
        if cookie:
            pairs.append(("Cookie", f"{websession.COOKIE}={cookie}"))
        transport = Mock()
        transport.get_extra_info.return_value = (peer, 12345)
        req = make_mocked_request(method, path, pairs, app=self.app, transport=transport)
        req._read_bytes = json.dumps(body).encode()
        try:
            response = await self.app._handle(req)
        except web.HTTPException as exc:
            response = exc
        await runner.security_headers(req, response)
        return response

    async def dev_login(self, token=None, **kwargs):
        return await self.request("POST", DEV_PATH, body={"token": self.token if token is None else token}, **kwargs)

    def cookie(self, response):
        self.assertEqual(response.status, 200)
        cookie = response.cookies[websession.COOKIE]
        self.assertTrue(cookie["httponly"] and cookie["secure"])
        self.assertEqual((cookie["path"], cookie["samesite"]), ("/", "Strict"))
        return cookie.value

    def unlock_backoff(self):
        store.run("UPDATE webauthn_rate SET retry_at=0")

    async def test_session_expiry_and_sliding_cookie(self):
        result = await self.dev_login()
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        token = self.cookie(result)
        hashed = websession.digest(token)
        self.assertTrue(token not in result.text, "response body disclosed the session token")
        self.assertIsNone(store.one("SELECT 1 FROM app_sessions WHERE token_hash=?", (token,)))
        store.run("UPDATE app_sessions SET last_seen=?, expires_at=? WHERE token_hash=?",
                  (time.time() - 7200, time.time() + 60, hashed))
        response = await self.request("GET", "/api/auth/me", cookie=token)
        self.assertEqual(response.status, 200)
        self.assertGreater(int(response.cookies[websession.COOKIE]["max-age"]), websession.TTL - 10)
        store.run("UPDATE app_sessions SET expires_at=? WHERE token_hash=?", (time.time() - 1, hashed))
        self.assertEqual((await self.request("GET", "/api/auth/me", cookie=token)).status, 401)

    async def test_session_schema_migrates_and_old_cookies_are_rejected(self):
        config.DATA.mkdir()
        token = secrets.token_urlsafe(32)
        with sqlite3.connect(config.DATA / "companion.db") as con:
            con.execute("CREATE TABLE app_sessions(token_hash TEXT PRIMARY KEY,label TEXT,created_at REAL,"
                        "last_seen REAL,expires_at REAL,revoked INTEGER)")
            con.execute("INSERT INTO app_sessions VALUES(?,?,?,?,?,0)",
                        (websession.digest(token), "dev", 0, 0, time.time() + 300))
        self.assertEqual((await self.request("GET", "/api/auth/me", cookie=token)).status, 401)
        self.cookie(await self.dev_login())

    async def test_backoff_and_global_lockout(self):
        for failure, delay in enumerate((1, 2, 4, 8, 900), 1):
            headers = [("X-Forwarded-For", f"100.64.0.{failure}")]
            self.assertEqual((await self.dev_login("bad", headers=headers)).status, 401)
            blocked = await self.dev_login(headers=[("X-Forwarded-For", f"100.65.0.{failure}")])
            self.assertEqual(blocked.status, 429)
            self.assertGreaterEqual(int(blocked.headers["Retry-After"]), delay - 1)
            self.assertLessEqual(int(blocked.headers["Retry-After"]), delay)
            if failure < 5:
                self.unlock_backoff()
        self.assertEqual(store.rows("SELECT detail FROM events WHERE kind='auth_fail'"),
                         [{"detail": "dev-login"}] * 5)
        store.run("UPDATE webauthn_rate SET retry_at=0, reset_at=0")
        self.cookie(await self.dev_login())
        self.assertIsNone(store.one("SELECT 1 FROM webauthn_rate"))

    async def test_exact_origin_and_tailnet_boundary(self):
        for invalid in (None, "null", "https://evil.example", "http://" + HOST, HTTPS + "/", HTTPS + ".evil"):
            response = await self.dev_login(origin=invalid)
            self.assertEqual(response.status, 403)
        response = await self.dev_login(headers=[("Origin", HTTPS)])
        self.assertEqual(response.status, 403)
        token = self.cookie(await self.dev_login())
        self.assertEqual((await self.request("POST", "/api/auth/logout", cookie=token, origin=None)).status, 403)
        self.assertEqual((await self.request("POST", "/api/auth/login/options", origin="null")).status, 403)
        self.assertEqual((await self.request("POST", "/api/chat/threads", cookie=token, origin=None)).status, 403)
        self.assertEqual((await self.request("GET", "/api/auth/me", cookie=token, tailnet=False)).status, 404)
        self.assertEqual((await self.request("GET", "/api/auth/me", cookie=token, peer="192.0.2.1")).status, 404)
        self.assertEqual((await self.request("GET", "/api/state", cookie=token, tailnet=False)).status, 401)
        self.assertEqual((await self.request("GET", "/app/", tailnet=False)).status, 404)
        response = await self.request("GET", "/app/")
        self.assertEqual(response.status, 200)
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertNotIn("unsafe-inline", response.headers["Content-Security-Policy"])

    async def test_legacy_writes_require_origin_and_telegram_is_legacy_only(self):
        with patch.dict(os.environ, COMPANION_ENV="prod"):
            bot_token = secrets.token_urlsafe(32)
            init_data = signed_init_data(bot_token, int(time.time()))
            kwargs = dict(host=RP, tailnet=False, headers=[("X-Init-Data", init_data)])
            with patch.object(config, "bot_token", return_value=bot_token), patch.object(config, "allowed_users", return_value={42}):
                for origin in (None, HTTPS):
                    response = await self.request("DELETE", "/api/places/nonexistent", origin=origin, **kwargs)
                    self.assertEqual(response.status, 403)
                with patch.object(runner.geo, "remove_place", return_value=False) as remove:
                    response = await self.request("DELETE", "/api/places/nonexistent", origin=f"https://{RP}", **kwargs)
                    self.assertNotEqual(response.status, 403)
                    remove.assert_called_once()
                response = await self.request("GET", "/api/chat/threads", headers=kwargs["headers"])
                self.assertEqual(response.status, 401)
                for host, status in ((RP, 200), (HOST, 200), ("example.com", 403)):
                    response = await self.request("GET", "/api/state", **(kwargs | {"host": host, "origin": None}))
                    self.assertEqual(response.status, status)
                response = await self.request("DELETE", "/api/places/nonexistent", **(kwargs | {
                    "host": "example.com", "origin": "https://example.com",
                }))
                self.assertEqual(response.status, 403)
                expired = kwargs | {"origin": f"https://{RP}", "headers": [
                    ("X-Init-Data", signed_init_data(bot_token, int(time.time()) - 3601)),
                ]}
                self.assertEqual((await self.request("GET", "/api/state", **expired)).status, 401)
                self.assertEqual((await self.request("DELETE", "/api/places/nonexistent", **expired)).status, 403)

    def test_init_data_expires_after_one_hour(self):
        now = int(time.time())
        bot_token = secrets.token_urlsafe(32)
        self.assertEqual(runner.INIT_DATA_MAX_AGE, 3600)
        with (patch.dict(os.environ, COMPANION_ENV="prod"),
              patch.object(config, "bot_token", return_value=bot_token),
              patch.object(config, "allowed_users", return_value={42}),
              patch.object(runner.time, "time", return_value=now)):
            self.assertEqual(runner.verify_init_data(signed_init_data(bot_token, now - 3600)), {"id": 42})
            self.assertIsNone(runner.verify_init_data(signed_init_data(bot_token, now - 3601)))
            self.assertEqual(runner.verify_init_data(signed_init_data(bot_token, now + 60)), {"id": 42})
            self.assertIsNone(runner.verify_init_data(signed_init_data(bot_token, now + 61)))

    async def test_draft_send_requires_confirmation_and_version_under_every_auth_type(self):
        bot_token = secrets.token_urlsafe(32)
        init_data = signed_init_data(bot_token, int(time.time()))
        dev_cookie = self.cookie(await self.dev_login())
        passkey_cookie = websession.create(websession.PASSKEY)
        for env, auth, kwargs in (
            ("dev", "dev cookie", {"cookie": dev_cookie}),
            ("prod", "passkey cookie", {"cookie": passkey_cookie}),
            ("prod", "initData", {"host": RP, "origin": f"https://{RP}", "tailnet": False,
                                  "headers": [("X-Init-Data", init_data)]}),
        ):
            with (self.subTest(auth=auth),
                  patch.dict(os.environ, COMPANION_ENV=env, COMPANION_DRY_SEND="1"),
                  patch.object(config, "bot_token", return_value=bot_token),
                  patch.object(config, "allowed_users", return_value={42})):
                confirmed = {"to_addr": "you@example.com", "cc": "", "subject": "Draft", "body": "Original text"}
                did = store.run("INSERT INTO drafts(to_addr,cc,subject,body,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                                (*confirmed.values(), 0, 0))
                path = f"/api/drafts/{did}"
                response = await self.request("POST", path, body={}, **kwargs)
                self.assertEqual(response.status, 200)
                version = decoded(response)["version"]

                changed_body = "Updated text"
                response = await self.request("POST", path, body={"body": changed_body}, **kwargs)
                self.assertEqual(response.status, 200)
                current_version = decoded(response)["version"]
                for body in ({}, {"confirmed": confirmed}, {"version": current_version},
                             {"confirmed": confirmed, "version": current_version},
                             {"confirmed": confirmed, "version": version}):
                    response = await self.request("POST", f"{path}/send", body=body, **kwargs)
                    self.assertEqual(response.status, 409)
                    self.assertEqual(store.one("SELECT status FROM drafts WHERE id=?", (did,))["status"], "draft")

                response = await self.request("POST", path, body={"body": confirmed["body"]}, **kwargs)
                self.assertEqual(response.status, 200)
                restored_version = decoded(response)["version"]
                self.assertNotEqual(restored_version, version)
                for body in ({"confirmed": confirmed, "version": version},
                             {"confirmed": {k: v for k, v in confirmed.items() if k != "cc"},
                              "version": restored_version}):
                    response = await self.request("POST", f"{path}/send", body=body, **kwargs)
                    self.assertEqual(response.status, 409)
                    self.assertEqual(store.one("SELECT status FROM drafts WHERE id=?", (did,))["status"], "draft")
                response = await self.request("POST", f"{path}/send", body={"confirmed": confirmed,
                                                                           "version": restored_version}, **kwargs)
                self.assertEqual(response.status, 200)
                self.assertEqual(decoded(response)["status"], "sent")

    async def test_mini_app_security_headers(self):
        response = await self.request("GET", "/", tailnet=False)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        directives = dict(part.strip().split(maxsplit=1) for part in response.headers["Content-Security-Policy"].split(";"))
        html = (runner.WEBAPP / "index.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        script_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        script_sources = re.findall(r'<script src="([^"]+)"', html)
        self.assertCountEqual(script_sources, ["https://telegram.org/js/telegram-web-app.js",
                                               "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"])
        self.assertEqual(set(directives["script-src"].split()), {*script_sources, f"'sha256-{script_hash}'"})
        self.assertIn("https://unpkg.com/leaflet@1.9.4/dist/leaflet.css", directives["style-src"].split())
        self.assertIn("'unsafe-inline'", directives["style-src"].split())
        self.assertIn("https://*.tile.openstreetmap.org", directives["img-src"].split())
        self.assertIn("https://web.telegram.org", directives["frame-ancestors"].split())

    async def test_logout_and_device_revoke(self):
        first = self.cookie(await self.dev_login())
        second = self.cookie(await self.dev_login())
        listing = decoded(await self.request("GET", "/api/auth/devices", cookie=first))["devices"]
        self.assertEqual(len(listing), 2)
        self.assertTrue(all("token_hash" not in row for row in listing))
        other = next(row["id"] for row in listing if not row["current"])
        revoked = await self.request("POST", f"/api/auth/devices/{other}/revoke", cookie=first)
        self.assertEqual(revoked.status, 200)
        self.assertEqual((await self.request("GET", "/api/auth/me", cookie=second)).status, 401)
        logout = await self.request("POST", "/api/auth/logout", cookie=first)
        self.assertEqual(logout.status, 200)
        cleared = logout.cookies[websession.COOKIE]
        self.assertEqual((str(cleared["max-age"]), cleared["path"], cleared["samesite"]), ("0", "/", "Strict"))
        self.assertTrue(cleared["secure"] and cleared["httponly"])
        self.assertEqual((await self.request("GET", "/api/auth/me", cookie=first)).status, 401)

    async def test_dev_session_and_login_refused_in_prod(self):
        dev_token = self.cookie(await self.dev_login(origin=HTTP, host="localhost:8790", tailnet=False))
        with patch.dict(os.environ, COMPANION_ENV="prod"):
            self.assertEqual((await self.dev_login()).status, 404)  # even with a stale dev router
            self.app = self.make_app()
            self.assertNotIn(DEV_PATH, [route.resource.canonical for route in self.app.router.routes()])
            self.assertEqual((await self.dev_login()).status, 404)
            self.assertEqual((await self.request("GET", "/api/auth/me", cookie=dev_token)).status, 401)
            self.assertFalse(decoded(await self.request("GET", "/api/auth/config"))["devLogin"])

    async def test_replayed_and_expired_challenge(self):
        # Exercise the route, challenge store and actual client-data checks with a test verifier.
        library = SimpleNamespace(verify_authentication_response=Mock(
            return_value=SimpleNamespace(credential_id=b"test-credential", new_sign_count=1),
        ))
        store.run("INSERT INTO webauthn_credentials VALUES(?,?,0)", (b"test-credential", b"public"))
        challenge = secrets.token_bytes(32)
        raw_id = encode(b"test-credential")
        client = encode(json.dumps({"challenge": encode(challenge), "origin": HTTPS}).encode())
        credential = {"id": raw_id, "rawId": raw_id, "response": {"clientDataJSON": client}}

        def request_body(expiry):
            ceremony = secrets.token_urlsafe(32)
            store.run("INSERT INTO webauthn_challenges VALUES(?,?,?,?,?,NULL,NULL)",
                      (websession.digest(ceremony), "login", HTTPS, challenge, expiry))
            return {"ceremony": ceremony, "credential": credential}

        with patch.dict(sys.modules, {"webauthn": library}):
            body = request_body(time.time() + 60)
            first, second = await asyncio.gather(*[
                self.request("POST", "/api/auth/login/verify", body=body) for _ in range(2)
            ])
            self.assertEqual(sorted((first.status, second.status)), [200, 401])
            self.unlock_backoff()
            expired = await self.request("POST", "/api/auth/login/verify", body=request_body(time.time() - 1))
            self.assertEqual(expired.status, 401)
            self.assertEqual(library.verify_authentication_response.call_count, 1)
            self.assertEqual(store.one("SELECT COUNT(*) AS total FROM webauthn_challenges")["total"], 0)

    async def test_setup_expiry_and_registration_grants(self):
        setup_code, recovery_code = webauth.setup()
        now = time.time()
        dev_session = self.cookie(await self.dev_login())
        with store.db() as con:
            self.assertEqual(webauth._grant(con, setup_code, None, now)[0], "setup")
            with self.assertRaises(webauth.Rejected):
                webauth._grant(con, setup_code, None, now + webauth.SETUP_TTL)
            with self.assertRaises(webauth.Rejected):
                webauth._grant(con, recovery_code, None, now)
            con.execute("INSERT INTO webauthn_credentials VALUES(?,?,0)", (b"test-credential", b"public"))
            with self.assertRaises(webauth.Rejected):
                webauth._grant(con, setup_code, None, now)
            with self.assertRaises(webauth.Rejected):
                webauth._grant(con, None, dev_session, now)
            self.assertEqual(webauth._grant(con, recovery_code, None, now)[0], "recovery")
        owner_session = websession.create(websession.PASSKEY)
        with store.db() as con:
            kind, digest = webauth._grant(con, None, owner_session, time.time())
            self.assertEqual(kind, "session")
            with self.assertRaises(webauth.Rejected):
                webauth._check_grant(con, kind, digest, dev_session, time.time())
            websession.revoke(owner_session)
            with self.assertRaises(webauth.Rejected):
                webauth._check_grant(con, kind, digest, owner_session, time.time())

    @unittest.skipUnless(importlib.util.find_spec("webauthn"), "requires py_webauthn in the dev-only lib path")
    async def test_signed_passkey_setup_login_and_recovery(self):
        import cbor2
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        setup, recovery = webauth.setup()
        self.assertTrue(all(row["digest"] not in (setup, recovery) for row in store.rows("SELECT digest FROM webauthn_codes")))

        async def enroll(code, *, cookie=None):
            options = await self.request("POST", "/api/auth/register/options", body={"code": code}, cookie=cookie)
            self.assertEqual(options.status, 200)
            data = decoded(options)
            self.assertEqual(data["publicKey"]["rp"]["id"], RP)
            self.assertEqual(data["publicKey"]["authenticatorSelection"]["userVerification"], "required")
            key = ec.generate_private_key(ec.SECP256R1())
            pub = key.public_key().public_numbers()
            cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: pub.x.to_bytes(32, "big"), -3: pub.y.to_bytes(32, "big")})
            cid = secrets.token_bytes(32)
            raw_id = encode(cid)
            auth = hashlib.sha256(RP.encode()).digest() + b"\x45" + bytes(4) + bytes(16)
            auth += len(cid).to_bytes(2, "big") + cid + cose
            attestation = cbor2.dumps({"fmt": "none", "authData": auth, "attStmt": {}})
            client = json.dumps({"type": "webauthn.create", "challenge": data["publicKey"]["challenge"],
                                 "origin": HTTPS, "crossOrigin": False}).encode()
            credential = {"id": raw_id, "rawId": raw_id, "type": "public-key",
                          "response": {"clientDataJSON": encode(client), "attestationObject": encode(attestation)}}
            finish = await self.request("POST", "/api/auth/register/verify", cookie=cookie,
                                        body={"ceremony": data["ceremony"], "credential": credential})
            return finish, key, raw_id

        registered, key, raw_id = await enroll(setup)
        first = self.cookie(registered)
        rejected = await self.request("POST", "/api/auth/register/options", body={"code": setup})
        self.assertEqual(rejected.status, 401)
        self.unlock_backoff()

        login = await self.request("POST", "/api/auth/login/options", body={})
        self.assertEqual(login.status, 200)
        options = decoded(login)
        client = json.dumps({"type": "webauthn.get", "challenge": options["publicKey"]["challenge"],
                             "origin": HTTPS, "crossOrigin": False}).encode()
        auth = hashlib.sha256(RP.encode()).digest() + b"\x05" + (1).to_bytes(4, "big")
        signature = key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        credential = {"id": raw_id, "rawId": raw_id, "type": "public-key",
                      "response": {"clientDataJSON": encode(client), "authenticatorData": encode(auth),
                                   "signature": encode(signature), "userHandle": encode(webauth.USER_HANDLE)}}
        logged_in = await self.request("POST", "/api/auth/login/verify",
                                       body={"ceremony": options["ceremony"], "credential": credential})
        second = self.cookie(logged_in)
        self.assertEqual(store.one("SELECT sign_count FROM webauthn_credentials")["sign_count"], 1)

        recovered, _, _ = await enroll(recovery)
        self.cookie(recovered)
        self.assertTrue(decoded(recovered)["recoveryCode"] != recovery, "recovery code did not rotate")
        self.assertEqual(store.one("SELECT COUNT(*) AS total FROM webauthn_credentials")["total"], 1)
        for token in (first, second):
            self.assertEqual((await self.request("GET", "/api/auth/me", cookie=token)).status, 401)


if __name__ == "__main__":
    unittest.main()
