"""Phase 5 server tests. All data is temporary and all push and Telegram calls are stubbed."""
from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pywebpush
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from requests import Response, Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion_core import config, push, reminders, runner, store, tg, webauth, websession


def encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def subscription(name="test", host="web.push.apple.com") -> dict:
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": f"https://{host}/{name}", "keys": {"p256dh": encode(point), "auth": encode(b"a" * 16)}}


def response(status: int) -> Response:
    result = Response()
    result.status_code = status
    return result


class PushTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(scratch)
        self.enterContext(patch.multiple(config, DATA=root / "data", PROFILE_ENV=root / "profile.env",
                                         COMPANION_ENV_FILE=root / "companion.env"))
        self.enterContext(patch.object(store, "_inited", False))
        self.enterContext(patch.dict(os.environ, COMPANION_ENV="dev", REMINDER_CHANNEL=""))
        self.webpush = self.enterContext(patch.object(pywebpush, "webpush", return_value=response(201)))
        self.enterContext(patch.object(Session, "post", side_effect=AssertionError("network call")))
        self.telegram = self.enterContext(patch.object(tg, "call", return_value={"message_id": 42}))

    def subscribe(self, data):
        token = websession.create(websession.PASSKEY)
        self.assertTrue(push._subscribe(data, token))
        return token

    def fire(self, *, channel=None, repeat=None):
        if channel is not None:
            os.environ["REMINDER_CHANNEL"] = channel
        rid = store.run("INSERT INTO reminders(text,kind,due_at,repeat,created_at) VALUES(?,?,?,?,?)",
                        ("Buy <tea> & milk", "time", time.time() - 30, repeat, time.time()))
        reminders.fire(reminders.due_time())
        return store.one("SELECT * FROM reminders WHERE id=?", (rid,))

    def test_default_telegram_card_matches_existing_bytes(self):
        os.environ["COMPANION_ENV"] = "prod"
        self.subscribe(subscription())
        with patch.object(reminders, "evening_option", return_value=None):
            row = self.fire()
        self.webpush.assert_not_called()
        self.assertEqual(row["msg_id"], 42)
        self.assertEqual(store.kv_get("msg:42"), {"ids": [row["id"]], "header": None})
        self.telegram.assert_called_once_with(
            "sendMessage", chat_id="", text="🔔 <b>Buy &lt;tea&gt; &amp; milk</b>", parse_mode="HTML",
            reply_markup={"inline_keyboard": [
                [{"text": "✓ Done", "callback_data": "cmp:done:1"}, {"text": "1 hour", "callback_data": "cmp:snz:1:60"}],
                [{"text": "Tomorrow", "callback_data": "cmp:tmr:1"}, {"text": "At home", "callback_data": "cmp:home:1"}],
            ]}, disable_notification=None, link_preview_options={"is_disabled": True}, reply_parameters=None)

    def test_push_only(self):
        self.subscribe(subscription())
        row = self.fire(channel="push")
        self.assertEqual(row["status"], "fired")
        self.assertIsNone(row["msg_id"])
        self.telegram.assert_not_called()
        self.webpush.assert_called_once()
        self.assertEqual(json.loads(self.webpush.call_args.kwargs["data"]), {"reminder": str(row["id"])})

    def test_telegram_bundle_edits_buttons_with_real_message_id(self):
        os.environ["COMPANION_ENV"] = "prod"
        for text in ("Tea", "Milk"):
            store.run("INSERT INTO reminders(text,kind,created_at) VALUES(?,?,?)", (text, "arrive", time.time()))
        reminders.fire(reminders.trigger_ready("arrive"), header="🏠 Welcome home")
        (sent, edited) = self.telegram.call_args_list
        self.assertEqual((sent.args[0], edited.args[0]), ("sendMessage", "editMessageText"))
        self.assertEqual(sent.kwargs["text"], "<b>🏠 Welcome home</b>\n• Tea\n• Milk")
        self.assertEqual(edited.kwargs["text"], sent.kwargs["text"])
        self.assertEqual(edited.kwargs["reply_markup"]["inline_keyboard"][-1], [
            {"text": "✓ All done", "callback_data": "cmp:alldone:42"},
            {"text": "1 hour", "callback_data": "cmp:allsnz:42"},
        ])
        self.webpush.assert_not_called()

    def test_both_attempts_each_channel_once_with_push_failure(self):
        os.environ["COMPANION_ENV"] = "prod"
        self.subscribe(subscription())
        self.webpush.side_effect = OSError("provider error")
        row = self.fire(channel="both")
        self.webpush.assert_called_once()
        self.telegram.assert_called_once()
        self.assertEqual((row["status"], row["msg_id"]), ("fired", 42))

    def test_both_attempts_each_channel_on_success(self):
        os.environ["COMPANION_ENV"] = "prod"
        self.subscribe(subscription(host="regional.web.push.apple.com"))
        row = self.fire(channel="both")
        self.webpush.assert_called_once()
        self.telegram.assert_called_once()
        self.assertEqual((row["status"], row["msg_id"]), ("fired", 42))

    def test_push_fallback_with_missing_and_failing_subscriptions(self):
        os.environ["COMPANION_ENV"] = "prod"
        self.assertEqual(self.fire(channel="push")["msg_id"], 42)
        self.webpush.assert_not_called()
        self.subscribe(subscription())
        self.webpush.side_effect = OSError("provider error")
        self.assertEqual(self.fire(channel="push")["msg_id"], 42)
        self.webpush.assert_called_once()
        self.assertEqual(self.telegram.call_count, 2)

    def test_partial_delivery_falls_back_without_rearming_successful_push(self):
        os.environ["COMPANION_ENV"] = "prod"
        self.subscribe(subscription("one"))
        self.subscribe(subscription("two"))
        self.webpush.side_effect = [response(201), OSError("provider error")]
        self.telegram.return_value = None
        row = self.fire(channel="push")
        self.telegram.assert_called_once()
        self.assertEqual(row["status"], "fired")

    def test_retries_when_neither_channel_delivers_and_schedules_repeat_once(self):
        os.environ["COMPANION_ENV"] = "prod"
        self.telegram.return_value = None
        row = self.fire(channel="push", repeat="daily")
        self.assertEqual(row["status"], "pending")
        self.assertEqual(store.rows("SELECT id FROM reminders WHERE source='repeat'"), [])
        self.telegram.return_value = {"message_id": 42}
        reminders.fire(reminders.due_time())
        self.assertEqual(len(store.rows("SELECT id FROM reminders WHERE source='repeat'")), 1)

    def test_dev_telegram_is_a_completed_noop(self):
        for channel in ("telegram", "push", "both"):
            with self.subTest(channel=channel):
                self.assertEqual(self.fire(channel=channel)["status"], "fired")
        self.telegram.assert_not_called()
        self.webpush.assert_not_called()

    def test_overlapping_due_and_presence_scans_only_deliver_once(self):
        os.environ["REMINDER_CHANNEL"] = "push"
        self.subscribe(subscription())
        store.run("INSERT INTO reminders(text,kind,created_at) VALUES(?,?,?)", ("Test", "arrive", time.time()))
        ready = reminders.trigger_ready("arrive")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(reminders.fire, (ready, ready)))
        self.webpush.assert_called_once()

    def test_expired_subscriptions_are_deleted_and_transient_failures_kept(self):
        for status in (404, 410, 429, 503, 201):
            self.subscribe(subscription(str(status)))

        def send(subscription_info, **_):
            status = int(subscription_info["endpoint"].rsplit("/", 1)[1])
            if status != 201:
                raise pywebpush.WebPushException("provider error", response=response(status))
            return response(status)

        self.webpush.side_effect = send
        self.assertEqual(push.notify_reminder(1), (1, 4))
        remaining = sorted(int(r["endpoint"].rsplit("/", 1)[1]) for r in store.rows(push.SUBSCRIPTIONS))
        self.assertEqual(remaining, [201, 429, 503])

    def test_key_is_generated_once_with_private_permissions(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            keys = list(pool.map(lambda _: push.public_key(), range(8)))
        self.assertTrue(len(set(keys)) == 1 and len(keys[0]) == 87)
        mode = stat.S_IMODE((config.DATA / "webpush-vapid.pem").stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_pinned_library_signs_and_encrypts_with_redirects_disabled(self):
        # Use the real library while substituting the transport below it.
        with patch.object(pywebpush, "webpush", REAL_WEBPUSH), patch.object(Session, "post", return_value=response(201)) as post:
            self.subscribe(subscription())
            self.assertEqual(push.notify_reminder(1), (1, 0))
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        headers = post.call_args.kwargs["headers"]
        self.assertTrue(headers["Authorization"].startswith("vapid "))
        self.assertEqual(headers["content-encoding"], "aes128gcm")

    async def test_push_routes_require_session_and_same_origin(self):
        async with TestClient(TestServer(runner.make_app())) as client:
            origin = str(client.make_url("/")).rstrip("/")
            test_sub = subscription()
            token = websession.create(websession.DEV)
            session = {"Cookie": f"{websession.COOKIE}={token}", "Origin": origin}
            for name, payload in (("subscribe", test_sub), ("test", {"endpoint": test_sub["endpoint"]})):
                path = "/api/push/" + name
                denied = await client.post(path, json=payload, headers={"Origin": origin, "X-Init-Data": "telegram"})
                self.assertEqual(denied.status, 401)
                denied = await client.post(path, json=payload, headers=session | {"Origin": "https://example.test"})
                self.assertEqual(denied.status, 403)
            self.webpush.assert_not_called()

            key_path = "/api/push/key"
            self.assertEqual((await client.get(key_path)).status, 401)
            key = await client.get(key_path, headers=session)
            self.assertEqual(key.status, 200)
            self.assertEqual(set(await key.json()), {"publicKey"})
            self.assertEqual(key.headers["Cache-Control"], "no-store")
            for candidate in (None, [], {"endpoint": "https://127.0.0.1/x"},
                              test_sub | {"endpoint": "https://web.push.apple.com@other.test/x"}):
                bad = await client.post("/api/push/subscribe", json=candidate, headers=session)
                self.assertEqual(bad.status, 400)

            for replacement in (test_sub, subscription()):
                saved = await client.post("/api/push/subscribe", json=replacement, headers=session)
                self.assertEqual(saved.status, 200)
            self.assertEqual(len(store.rows(push.SUBSCRIPTIONS)), 1)
            tested = await client.post("/api/push/test", json={"endpoint": test_sub["endpoint"]}, headers=session)
            self.assertEqual(tested.status, 200)
            self.assertEqual(json.loads(self.webpush.call_args.kwargs["data"]), {"test": True})
            other = websession.create(websession.DEV)
            other_session = {"Cookie": f"{websession.COOKIE}={other}", "Origin": origin}
            blocked = await client.post("/api/push/test", json={"endpoint": test_sub["endpoint"]}, headers=other_session)
            self.assertEqual(blocked.status, 404)
            self.assertEqual(self.webpush.call_count, 1)
            logged_out = await client.post("/api/auth/logout", headers=session)
            self.assertEqual(logged_out.status, 200)
            self.assertEqual(store.rows(push.SUBSCRIPTIONS), [])
            denied = await client.post("/api/push/test", json={"endpoint": test_sub["endpoint"]}, headers=session)
            self.assertEqual(denied.status, 401)

    def test_legacy_subscriptions_require_device_enrolment_after_migration(self):
        config.DATA.mkdir()
        with closing(sqlite3.connect(config.DATA / "companion.db")) as con, con:
            con.execute("CREATE TABLE push_subscriptions (endpoint TEXT PRIMARY KEY, p256dh TEXT, auth TEXT)")
            con.execute("INSERT INTO push_subscriptions VALUES(?,?,?)", ("old", "unused", "unused"))
        self.assertEqual(store.rows(push.SUBSCRIPTIONS), [])
        self.subscribe(subscription())
        self.assertEqual(len(store.rows(push.SUBSCRIPTIONS)), 1)

    def test_renewal_moves_subscription_and_revoke_removes_it(self):
        data = subscription()
        token = self.subscribe(data)
        old_device = websession.verify(token)["device_id"]
        with store.db() as con, con:
            con.execute("BEGIN IMMEDIATE")
            response = webauth._signed_in(con, time.time(), websession.PASSKEY, token)
        new_token = response.cookies[websession.COOKIE].value
        new_device = websession.verify(new_token)["device_id"]
        self.assertFalse(websession.verify(token))
        self.assertNotEqual(old_device, new_device)
        self.assertEqual(push._test(data["endpoint"], old_device), 404)
        self.assertEqual(push._test(data["endpoint"], new_device), 200)
        self.assertTrue(websession.revoke_device(new_device))
        self.assertEqual(store.rows(push.SUBSCRIPTIONS), [])
        self.assertFalse(push._subscribe(data, new_token))

    def test_device_with_expired_session_can_still_be_removed(self):
        token = self.subscribe(subscription())
        device = websession.verify(token)["device_id"]
        store.run("UPDATE app_sessions SET expires_at=0 WHERE device_id=?", (device,))
        self.assertIsNone(websession.verify(token))
        self.assertEqual([row["id"] for row in websession.devices("other")], [device])
        self.assertTrue(websession.revoke_device(device))
        self.assertEqual(store.rows(push.SUBSCRIPTIONS), [])

    def test_passkey_recovery_removes_old_device_subscriptions(self):
        self.subscribe(subscription("one"))
        self.subscribe(subscription("two"))
        _, recovery = webauth.setup()
        store.run("INSERT INTO webauthn_credentials VALUES(?,?,?)", (b"old", b"public", 0))
        origin = "https://assistant.test"
        options = webauth._options("register", {"code": recovery}, origin, None)
        ceremony = json.loads(options.text)["ceremony"]
        credential = SimpleNamespace(credential_id=b"new", credential_public_key=b"public", sign_count=0)
        with patch.object(webauth, "_verified", return_value=credential):
            result = webauth._finish("register", {"ceremony": ceremony, "credential": {}}, origin, None)
        self.assertEqual(result.status, 200)
        self.assertEqual(store.rows(push.SUBSCRIPTIONS), [])

    async def test_fired_reminder_detail_is_private_and_can_be_snoozed(self):
        row = self.fire()
        async with TestClient(TestServer(runner.make_app())) as client:
            origin = str(client.make_url("/")).rstrip("/")
            path = f"/api/reminders/{row['id']}"
            self.assertEqual((await client.get(path)).status, 401)
            token = websession.create(websession.DEV)
            headers = {"Cookie": f"{websession.COOKIE}={token}", "Origin": origin}
            detail = await client.get(path, headers=headers)
            self.assertEqual(detail.status, 200)
            self.assertEqual((await detail.json())["status"], "fired")
            snooze = await client.post(path, json={"act": "snz", "mins": 60}, headers=headers)
            self.assertEqual(snooze.status, 200)
            self.assertEqual(store.one("SELECT status FROM reminders WHERE id=?", (row["id"],))["status"], "pending")


REAL_WEBPUSH = pywebpush.webpush

if __name__ == "__main__":
    unittest.main()
