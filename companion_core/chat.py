"""Web-app chat proxy (WEBAPP-PLAN 1.1): app threads -> Hermes API server runs, re-streamed as SSE.

The browser never talks to Hermes. Upstream events are translated to a small client vocabulary
(delta / status / card / done / error / stopped); tool names, previews and raw payloads never leave here.
Cards come from the companion tool's side channel (chatcards), swept after each tool.completed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time

import aiohttp
from aiohttp import web

from . import chatcards, config, store, stt, websession

log = logging.getLogger("companion")

UNAVAILABLE = "The assistant isn't available right now."
FAILED = "Sorry, something went wrong. Please try again."
RUN_KEEP_S = 3600
ACTIVE_MAX_S = 15 * 60
KEEPALIVE_S = 10
MAX_SSE_FRAME = 512 * 1024
UPSTREAM_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=25, sock_connect=5)
TERMINAL = {"run.completed", "run.failed", "run.cancelled", "run.interrupted"}

RUNS: dict[str, dict] = {}      # run_id -> {thread_id, session_ids, card_start, cards_sent, created, done}
ACTIVE: dict[str, str] = {}     # thread_id -> run_id
STARTING: set[str] = set()

_session: aiohttp.ClientSession | None = None
_session_loop = None


def _http() -> aiohttp.ClientSession:
    """One shared client session per event loop (created lazily in the companion web loop)."""
    global _session, _session_loop
    loop = asyncio.get_running_loop()
    if _session is None or _session.closed or _session_loop is not loop:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=40))
        _session_loop = loop
    return _session


async def close_session(_app=None) -> None:
    global _session
    if _session is not None and not _session.closed and _session_loop is asyncio.get_running_loop():
        await _session.close()
    _session = None


def _headers(**extra) -> dict:
    return {"Authorization": f"Bearer {config.hermes_api_key()}", **extra}


def _err(msg: str, status: int) -> web.Response:
    return web.json_response({"error": msg}, status=status)


def off(fn, *a, **k):
    return asyncio.to_thread(fn, *a, **k)


# ------------------------------------------------------------------ threads (db)
def _public(t: dict) -> dict:
    return {k: t.get(k) for k in ("id", "title", "created_at", "updated_at")}


def _get_thread(tid: str) -> dict | None:
    return store.one("SELECT * FROM chat_threads WHERE id=?", (tid,))


def _new_thread() -> dict:
    tid, now = "app-" + secrets.token_hex(8), time.time()
    store.run("INSERT INTO chat_threads(id, session_id, title, created_at, updated_at) VALUES(?,?,?,?,?)",
              (tid, tid, None, now, now))
    return _get_thread(tid)


def _latest_thread() -> dict | None:
    return store.one("SELECT * FROM chat_threads ORDER BY updated_at DESC LIMIT 1")


def _list_threads() -> list[dict]:
    return [_public(t) for t in store.rows("SELECT * FROM chat_threads ORDER BY updated_at DESC LIMIT 50")]


def _touch(t: dict, text: str) -> None:
    now = time.time()
    if t.get("title"):
        store.run("UPDATE chat_threads SET updated_at=? WHERE id=?", (now, t["id"]))
    else:
        title = " ".join(text.split())[:60]
        store.run("UPDATE chat_threads SET title=?, updated_at=? WHERE id=?", (title, now, t["id"]))


def _set_session(tid: str, sid: str) -> None:
    store.run("UPDATE chat_threads SET session_id=? WHERE id=?", (sid, tid))


# ------------------------------------------------------------------ run registry
def _prune() -> None:
    cutoff = time.time() - RUN_KEEP_S
    for rid in [r for r, v in RUNS.items() if v["created"] < cutoff]:
        RUNS.pop(rid, None)
    for tid, rid in list(ACTIVE.items()):
        if not _live(rid):
            ACTIVE.pop(tid, None)


def _live(rid: str | None) -> bool:
    run = RUNS.get(rid or "")
    return bool(run and not run["done"] and time.time() - run["created"] < ACTIVE_MAX_S)


def _finish(rid: str) -> None:
    run = RUNS.get(rid)
    if run:
        run["done"] = True
        if ACTIVE.get(run["thread_id"]) == rid:
            ACTIVE.pop(run["thread_id"], None)


# ------------------------------------------------------------------ routes
async def _still_running(rid: str) -> bool:
    """Ask upstream whether a run the registry thinks is live really is. The client may have dropped the
    stream before the terminal event, which would otherwise block the thread until ACTIVE_MAX_S.
    On any doubt (upstream unreachable or unknown answer) assume it is still running."""
    try:
        async with _http().get(f"{config.hermes_api_base()}/v1/runs/{rid}", headers=_headers(),
                               allow_redirects=False, timeout=REQUEST_TIMEOUT) as r:
            if r.status == 404:
                _finish(rid)
                return False
            body = await r.json(content_type=None) if r.status < 300 else None
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return True
    status = str((body or {}).get("status") or "").lower()
    if status in ("completed", "failed", "cancelled", "interrupted", "stopped", "error"):
        _finish(rid)
        return False
    return True


async def create_thread(_req):
    t = await off(_new_thread)
    return web.json_response({"thread": _public(t)})


async def list_threads(_req):
    return web.json_response({"threads": await off(_list_threads)})


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") in (None, "text"))
    return ""


def _attach_voice(tid: str, messages: list[dict]) -> None:
    """Reattach retained audio to the closest matching original user turn."""
    notes = store.rows(
        "SELECT * FROM voice_notes WHERE thread_id=? AND sent_at IS NOT NULL ORDER BY sent_at",
        (tid,),
    )
    for note in notes:
        matches = [
            m for m in messages if m["role"] == "user" and "voice" not in m
            and m["text"] == note["transcript"] and isinstance(m["ts"], (int, float))
            and abs(m["ts"] - note["sent_at"]) < 120
        ]
        if matches:
            closest = min(matches, key=lambda m: abs(m["ts"] - note["sent_at"]))
            closest["voice"] = stt.public(note)


async def get_thread(req):
    t = await off(_get_thread, req.match_info["id"])
    if not t:
        return _err("Not found.", 404)
    messages = []
    if config.hermes_api_key() and UPSTREAM_ID.fullmatch(t["session_id"]):
        url = f"{config.hermes_api_base()}/api/sessions/{t['session_id']}/messages"
        try:
            # order=latest = the newest 200, still returned oldest-first (checked on dev)
            async with _http().get(url, params={"limit": "200", "order": "latest"}, headers=_headers(),
                                   allow_redirects=False, timeout=REQUEST_TIMEOUT) as r:
                if r.status == 200:
                    body = await r.json()
                    for m in body.get("data") or []:
                        role = m.get("role")
                        text = _text_of(m.get("content")).strip()
                        if role not in ("user", "assistant") or not text:
                            continue
                        messages.append({"role": role, "text": text, "ts": m.get("timestamp")})
                elif r.status != 404:
                    log.warning("chat history upstream status %s", r.status)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            log.warning("Could not fetch chat history")
    await off(_attach_voice, t["id"], messages)
    cards = await off(chatcards.since, [t["id"], t["session_id"]], 0, limit=200)
    return web.json_response({"thread": _public(t), "messages": messages, "cards": cards})


async def send(req):
    try:
        b = await req.json()
    except ValueError:
        b = None
    if not isinstance(b, dict):
        return _err("Please send a message.", 400)
    voice_id = b.get("voice_id")
    note = await off(stt.note, voice_id) if voice_id is not None else None
    if voice_id is not None and not note:
        return _err("That recording is no longer available.", 404)
    text = note["transcript"] if note else str(b.get("text") or "").strip()
    if not text:
        return _err("Please type a message first.", 400)
    if len(text) > 4000:
        return _err("That message is too long. Please keep it under 4,000 characters.", 400)
    if not config.hermes_api_key():
        return _err(UNAVAILABLE, 503)
    _prune()
    tid = b.get("thread_id")
    if tid:
        t = await off(_get_thread, str(tid))
        if not t:
            return _err("That conversation no longer exists.", 404)
    else:
        t = await off(_latest_thread) or await off(_new_thread)
    if t["id"] in STARTING:
        return _err("Still working on the last message.", 409)
    STARTING.add(t["id"])
    try:
        return await _start(t, text, note)
    finally:
        STARTING.discard(t["id"])


async def _start(t: dict, text: str, note: dict | None):
    tid = t["id"]
    headers = _headers()
    if note:
        # A retry after an interrupted response uses the same upstream idempotency key.
        reserved = await off(store.run,
                             "UPDATE voice_notes SET thread_id=? WHERE id=? AND (thread_id IS NULL OR thread_id=?)",
                             (tid, note["id"], tid))
        if not reserved:
            return _err("That recording belongs to another conversation.", 409)
        note = await off(stt.note, note["id"])
        if not note:
            return _err("That recording is no longer available.", 404)
        if note["run_id"]:
            if note["run_id"] in RUNS:
                return web.json_response({"run_id": note["run_id"], "thread_id": tid})
            return _err("This voice note was already sent. Open the conversation to see it.", 409)
        headers["Idempotency-Key"] = note["id"]
    active = ACTIVE.get(tid)
    if _live(active) and await _still_running(active):
        return _err("Still working on the last message.", 409)
    await off(_touch, t, text)
    card_start = await off(chatcards.max_id)
    sent_at = time.time()
    try:
        async with _http().post(f"{config.hermes_api_base()}/v1/runs", headers=headers,
                                allow_redirects=False, timeout=REQUEST_TIMEOUT,
                                json={"input": text, "session_id": t["session_id"]}) as r:
            body = await r.json(content_type=None) if r.status < 300 else None
            rid = (body or {}).get("run_id")
            if not isinstance(rid, str) or not UPSTREAM_ID.fullmatch(rid):
                log.warning("chat send upstream status %s", r.status)
                return _err(UNAVAILABLE, 502)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        log.warning("Could not start a chat reply")
        return _err(UNAVAILABLE, 502)
    RUNS[rid] = {"thread_id": t["id"], "session_ids": {t["id"], t["session_id"]}, "card_start": card_start,
                 "cards": {}, "created": time.time(), "done": False}
    ACTIVE[t["id"]] = rid
    if note:
        await off(store.run, "UPDATE voice_notes SET run_id=?, sent_at=? WHERE id=?", (rid, sent_at, note["id"]))
    return web.json_response({"run_id": rid, "thread_id": t["id"]})


async def stop(req):
    rid = req.match_info["run_id"]
    if rid not in RUNS:
        return _err("Not found.", 404)
    try:
        async with _http().post(f"{config.hermes_api_base()}/v1/runs/{rid}/stop", headers=_headers(),
                                allow_redirects=False, timeout=REQUEST_TIMEOUT) as r:
            if r.status >= 300:
                log.warning("chat stop upstream status %s", r.status)
                return _err(UNAVAILABLE, 502)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        log.warning("Could not stop a chat reply")
        return _err(UNAVAILABLE, 502)
    return web.json_response({"ok": True})


# ------------------------------------------------------------------ SSE stream
def _frame(event: str, data: dict, seq=None) -> bytes:
    head = f"id: {seq}\n" if seq is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n".encode()


async def _read_upstream(up: aiohttp.ClientResponse, q: asyncio.Queue) -> None:
    """Parse upstream SSE into dicts on q; None marks the end. Multi-line data, comments ignored.
    Reads raw chunks (not readline) so a very long frame can't trip aiohttp's line-length limit."""
    data_lines: list[str] = []
    ev_name = None
    buf = b""
    size = 0

    async def handle(line: str) -> None:
        nonlocal data_lines, ev_name
        if not line:
            if data_lines:
                try:
                    d = json.loads("\n".join(data_lines))
                    if isinstance(d, dict):
                        if not d.get("event"):
                            d["event"] = ev_name
                        await q.put(d)
                except ValueError:
                    pass
            data_lines, ev_name = [], None
            return
        if line.startswith(":"):
            return
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "data":
            data_lines.append(value)
        elif field == "event":
            ev_name = value

    try:
        async for chunk in up.content.iter_chunked(64 * 1024):
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                size = size + len(raw) + 1 if raw.rstrip(b"\r") else 0
                if size > MAX_SSE_FRAME:
                    await q.put(None)
                    return
                await handle(raw.decode("utf-8", "replace").rstrip("\r"))
            if size + len(buf) > MAX_SSE_FRAME:
                break
    except (aiohttp.ClientError, asyncio.TimeoutError):
        log.warning("Chat stream closed upstream")
    await q.put(None)


async def stream(req):
    rid = req.match_info["run_id"]
    run = RUNS.get(rid)
    if not run:
        return _err("Not found.", 404)
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream",
                                       "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})
    await resp.prepare(req)
    last_id = req.headers.get("Last-Event-ID")
    sent: set[int] = set()
    up = reader = None
    q: asyncio.Queue = asyncio.Queue(maxsize=32)
    session_token = req.cookies.get(websession.COOKIE)

    async def send_cards() -> None:
        for card_id, card in list(run["cards"].items()):
            if card_id not in sent:
                await resp.write(_frame("card", card))
                sent.add(card_id)

    async def sweep() -> None:
        if not run["done"]:
            cursor = max(run["cards"], default=run["card_start"])
            for card in await off(chatcards.since, list(run["session_ids"]), cursor):
                run["cards"][card["id"]] = {key: card[key] for key in ("id", "kind", "data")}
        await send_cards()

    try:
        params = {}
        if last_id and re.fullmatch(r"[0-9]{1,18}", last_id):
            params["last_seq"] = last_id
        await send_cards()
        try:
            up = await _http().get(f"{config.hermes_api_base()}/v1/runs/{rid}/events", params=params,
                                   headers=_headers(Accept="text/event-stream"), allow_redirects=False)
            if up.status != 200:
                raise aiohttp.ClientResponseError(up.request_info, (), status=up.status)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            if run["done"]:
                # the reply is complete and saved; only the upstream replay is gone, so close cleanly
                await send_cards()
                await resp.write(_frame("done", {}))
                return resp
            log.warning("Could not open chat stream upstream")
            await resp.write(_frame("error", {"message": FAILED}))
            return resp
        reader = asyncio.create_task(_read_upstream(up, q))
        while True:
            try:
                d = await asyncio.wait_for(q.get(), KEEPALIVE_S)
            except asyncio.TimeoutError:
                if not await off(websession.verify, session_token):
                    break
                await resp.write(b": ka\n\n")
                continue
            if d is None:
                break
            if not await off(websession.verify, session_token):
                break
            name, seq, sid = d.get("event"), d.get("seq"), d.get("session_id")
            seq = seq if isinstance(seq, int) and 0 <= seq < 10**18 else None
            if isinstance(sid, str) and UPSTREAM_ID.fullmatch(sid) and sid not in run["session_ids"]:
                run["session_ids"].add(sid)
                await off(_set_session, run["thread_id"], sid)
            if name == "message.delta":
                text = d.get("delta")
                if isinstance(text, str) and text:
                    await resp.write(_frame("delta", {"text": text}, seq))
            elif name == "tool.started":
                await resp.write(_frame("status", {"state": "working"}, seq))
            elif name == "tool.completed":
                await sweep()
            elif name in TERMINAL:
                if name == "run.completed":
                    await sweep()
                    await resp.write(_frame("done", {}, seq))
                elif name == "run.failed":
                    await resp.write(_frame("error", {"message": FAILED}, seq))
                else:
                    await resp.write(_frame("stopped", {}, seq))
                _finish(rid)
                break
        return resp
    except ConnectionResetError:
        # client went away: the run keeps going upstream; the client can reconnect with Last-Event-ID
        log.info("Chat stream disconnected")
        return resp
    finally:
        if reader is not None:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        if up is not None:
            up.close()


def routes() -> list:
    return [
        web.post("/api/chat/threads", create_thread),
        web.get("/api/chat/threads", list_threads),
        web.get("/api/chat/threads/{id}", get_thread),
        web.post("/api/chat/send", send),
        web.get("/api/chat/stream/{run_id}", stream),
        web.post("/api/chat/stop/{run_id}", stop),
    ]
