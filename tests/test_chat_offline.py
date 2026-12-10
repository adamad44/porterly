"""Offline checks for the web-app chat pieces (WEBAPP-PLAN 1.1/1.3). No network, no model, temp dirs only.

Run on the server from the companion folder:
    $PY tests/test_chat_offline.py
Each scenario runs in a fresh subprocess (config computes its paths at import).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
TEST_TOKEN = "offline-test-token-for-auth-tests-only"

COMMON = textwrap.dedent(r'''
    import asyncio, json, os, sys, time, urllib.request
    sys.path.insert(0, os.environ["CODE"])
    def boom(*a, **k): raise AssertionError("network used")
    urllib.request.urlopen = boom
    from companion_core import config, store, chatcards, websession, mail, cards
    mail._api = boom
    mail.configured = lambda: False
    cards.business_lines = lambda *a, **k: []
    from companion_core import runner
    from aiohttp.test_utils import TestServer, TestClient
    results = []
    def check(name, cond, detail=""):
        results.append((name, bool(cond)))
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{detail}]"))
''')

DEV = COMMON + textwrap.dedent(r'''
    # --- chatcards
    a = chatcards.add("app-x", "today", {"k": 1}, "tc1")
    b = chatcards.add("other", "places", {"places": []})
    check("chatcards.add returns ids", a and b and b > a, (a, b))
    got = chatcards.since(["app-x"], 0)
    check("chatcards.since filters by session", [c["kind"] for c in got] == ["today"], got)
    check("chatcards.since after_id", chatcards.since(["app-x", "other"], a) and
          chatcards.since(["app-x", "other"], a)[0]["id"] == b)
    check("chatcards.max_id", chatcards.max_id() == b)
    check("is_app_session prefix", chatcards.is_app_session("app-123") and not chatcards.is_app_session("tg-1")
          and not chatcards.is_app_session(""))
    store.run("INSERT INTO chat_threads(id,session_id,title,created_at,updated_at) VALUES(?,?,?,?,?)",
              ("app-t1", "rotated-sid", None, time.time(), time.time()))
    check("is_app_session via chat_threads", chatcards.is_app_session("rotated-sid"))

    # --- plugin tool writes cards
    import hermes_plugin as hp
    before = chatcards.max_id()
    out = json.loads(hp._tool({"action": "list"}, session_id="app-x", tool_call_id="t-list"))
    check("tool list returns JSON with now", "now" in out and "error" not in out, out)
    out = json.loads(hp._tool({"action": "today"}, session_id="app-x", tool_call_id="t-today"))
    check("tool today returns JSON", "today" in out and "error" not in out, out)
    kinds = [c["kind"] for c in chatcards.since(["app-x"], before)]
    check("tool wrote reminder_list + today cards", kinds == ["reminder_list", "today"], kinds)
    before = chatcards.max_id()
    json.loads(hp._tool({"action": "list"}, session_id="telegram-123"))
    check("non-app session still writes a card", [c["kind"] for c in chatcards.since(["telegram-123"], before)]
          == ["reminder_list"])

    # --- websession
    tok = websession.create("test")
    row = websession.verify(tok)
    check("websession create/verify", row and row["label"] == "test")
    check("websession stores only the hash", not store.one("SELECT 1 AS x FROM app_sessions WHERE token_hash=?", (tok,)))
    check("websession rejects junk", websession.verify("nope") is None and websession.verify("") is None)
    import hashlib
    h = hashlib.sha256(tok.encode()).hexdigest()
    store.run("UPDATE app_sessions SET last_seen=? WHERE token_hash=?", (time.time() - 7200, h))
    websession.verify(tok)
    r2 = store.one("SELECT last_seen, expires_at FROM app_sessions WHERE token_hash=?", (h,))
    check("websession sliding expiry", time.time() - r2["last_seen"] < 5 and r2["expires_at"] > time.time() + websession.TTL - 10)
    store.run("UPDATE app_sessions SET expires_at=? WHERE token_hash=?", (time.time() - 1, h))
    check("websession expired rejected", websession.verify(tok) is None)
    tok2 = websession.create("test2")
    check("websession revoke", websession.revoke(tok2) and websession.verify(tok2) is None and not websession.revoke(tok2))
    # --- HTTP (aiohttp test server)
    async def http():
        client = TestClient(TestServer(runner.make_app()))
        await client.start_server()
        try:
            origin = {"Origin": f"http://127.0.0.1:{client.port}"}
            r = await client.get("/api/chat/threads")
            check("chat threads without cookie 401", r.status == 401, r.status)
            r = await client.get("/api/auth/me")
            check("auth/me without cookie 401", r.status == 401, r.status)
            r = await client.get("/api/state")
            check("other api without auth 401", r.status == 401, r.status)
            r = await client.post("/api/auth/dev-login", headers=origin, json={"token": os.environ["TEST_TOKEN"]})
            setc = r.headers.get("Set-Cookie", "")
            check("dev-login right token sets cookie", r.status == 200 and websession.COOKIE in setc
                  and "HttpOnly" in setc and "SameSite=Strict" in setc, (r.status, "cookie" in setc))
            client.session.headers["Cookie"] = f"{websession.COOKIE}={r.cookies[websession.COOKIE].value}"
            r = await client.get("/api/chat/threads")
            check("chat threads with cookie 200", r.status == 200 and "threads" in await r.json(), r.status)
            r = await client.get("/api/state")
            check("other api accepts cookie", r.status == 200, r.status)
            host = r.request_info.headers.get("Host") or f"127.0.0.1:{client.port}"
            r = await client.post("/api/chat/threads", headers={"Origin": "https://evil.example"})
            check("cross-Origin POST 403", r.status == 403, r.status)
            r = await client.post("/api/chat/threads", headers={"Origin": f"http://{host}"})
            body = await r.json()
            check("same-Origin POST ok", r.status == 200 and body["thread"]["id"].startswith("app-")
                  and "session_id" not in body["thread"], (r.status, body))
            r = await client.get("/api/chat/threads/app-nope")
            check("unknown thread 404", r.status == 404, r.status)
            r = await client.get("/api/chat/stream/nope")
            check("unknown run 404", r.status == 404, r.status)
            r = await client.post("/api/chat/send", headers=origin, json={"text": "   "})
            check("empty text 400", r.status == 400, r.status)
            r = await client.post("/api/chat/send", headers=origin, json={"text": "x" * 4001})
            check("long text 400", r.status == 400, r.status)
            r = await client.post("/api/auth/logout", headers=origin)
            check("logout ok", r.status == 200, r.status)
            r = await client.get("/api/chat/threads")
            check("after logout 401", r.status == 401, r.status)
        finally:
            await client.close()
    asyncio.run(http())
    sys.exit(0 if all(ok for _, ok in results) else 1)
''')

PROD = COMMON + textwrap.dedent(r'''
    async def http():
        client = TestClient(TestServer(runner.make_app()))
        await client.start_server()
        try:
            r = await client.post("/api/auth/dev-login", json={"token": os.environ["TEST_TOKEN"]})
            check("prod: dev-login route absent (404)", r.status == 404, r.status)
            check("prod: dev_login_token empty", config.dev_login_token() == "")
        finally:
            await client.close()
    asyncio.run(http())
    sys.exit(0 if all(ok for _, ok in results) else 1)
''')


def run(script: str, app_env: str) -> int:
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        prof = t / "profile"
        prof.mkdir()
        (prof / ".env").write_text("")
        chome = t / "companion"
        (chome / "data").mkdir(parents=True)
        (chome / ".env").write_text(f"DEV_LOGIN_TOKEN={TEST_TOKEN}\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPANION_", "HERMES_", "TELEGRAM_"))}
        env.update(CODE=str(CODE), HERMES_PROFILE_DIR=str(prof), COMPANION_HOME=str(chome), COMPANION_ENV=app_env,
                   COMPANION_NO_PRESENCE="1", TEST_TOKEN=TEST_TOKEN,
                   PYTHONPATH=os.pathsep.join(filter(None, [str(CODE), os.environ.get("PYTHONPATH")])))
        p = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
        sys.stdout.write(p.stdout)
        if p.returncode != 0 and p.stderr:
            sys.stdout.write(p.stderr[-1500:])
        return p.returncode


def main() -> None:
    codes = [run(DEV, "dev"), run(PROD, "prod")]
    print("chat offline:", "all passed" if not any(codes) else "FAILURES")
    sys.exit(1 if any(codes) else 0)


if __name__ == "__main__":
    main()
