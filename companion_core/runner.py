"""companion.service — presence watcher, time-reminder scheduler and the mini-app web API.

Runs beside the Hermes gateway. Sends via the Bot API (sending never conflicts with Hermes'
polling). Nothing here calls the model except /api/ai/draft and /api/ai/parse, which only run on
a user tap in the mini app.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import json
import logging
import threading
import time
import urllib.parse
from pathlib import Path

from aiohttp import web

from . import ai, cards, chat, config, errors, geo, mail, presence, push, reminders, store, stt, tg, webauth, websession


log = logging.getLogger("companion")
WEBAPP = Path(__file__).resolve().parent.parent / "webapp"
PWA = Path(__file__).resolve().parent.parent / "pwa"


# ------------------------------------------------------------------ background loops
def due_loop(stop: threading.Event) -> None:
    clean_after = 0
    while not stop.is_set():
        if time.monotonic() >= clean_after:
            clean_after = time.monotonic() + 3600
            try:
                stt.cleanup()
            except Exception:
                log.error("Could not clean expired recordings")
        try:
            due = reminders.due_time()
            if due:
                reminders.fire(due, header="⏰ Reminders" if len(due) > 1 else None)
            # trigger reminders with an 'after' time that passed while the condition already holds
            if store.kv_get("presence", {}).get("state") == "home":
                held = [r for r in reminders.trigger_ready("arrive") if r.get("not_before")
                        and r["not_before"] > (store.kv_get("presence", {}).get("since") or 0)]
                if held:
                    reminders.fire(held)
        except Exception:
            log.exception("due loop failed")
        stop.wait(15)


# ------------------------------------------------------------------ auth (Telegram WebApp initData)
INIT_DATA_MAX_AGE = 60 * 60
INIT_DATA_FUTURE_SKEW = 60


def verify_init_data(init_data: str) -> dict | None:
    try:
        token = config.bot_token()
        if not token or not init_data or not config.telegram_enabled():
            return None
        pairs = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received = pairs.pop("hash", "")
        check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, received):
            return None
        if not -INIT_DATA_FUTURE_SKEW <= time.time() - int(pairs.get("auth_date", "0")) <= INIT_DATA_MAX_AGE:
            return None
        user = json.loads(pairs.get("user", "{}"))
        return user if user.get("id") in config.allowed_users() else None
    except Exception:
        return None


PUBLIC_AUTH = web.AppKey("public_auth", frozenset)
LEGACY_API = web.AppKey("legacy_api", frozenset)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@web.middleware
async def auth_mw(request: web.Request, handler):
    path = request.path
    if request.match_info.http_exception is not None:
        return await handler(request)
    origin = webauth.request_origin(request)
    if path == "/app" or path.startswith("/app/"):
        if not origin:
            raise web.HTTPNotFound()
    if not path.startswith("/api/"):
        return await handler(request)

    route = request.match_info.route
    legacy = route in request.app[LEGACY_API]
    telegram = legacy and verify_init_data(request.headers.get("X-Init-Data", ""))
    expected_origin = (webauth.legacy_origin(request) if telegram else None) or origin
    request["app_origin"] = origin
    if telegram and not expected_origin:
        return j({"error": "forbidden"}, 403)
    if not telegram and not origin and not legacy:
        raise web.HTTPNotFound()
    if request.method not in SAFE_METHODS:
        if not expected_origin or request.headers.getall("Origin", []) != [expected_origin]:
            return j({"error": "forbidden"}, 403)

    token = request.cookies.get(websession.COOKIE)
    session = None
    try:
        if telegram:
            request["auth"] = "initdata"
        elif route not in request.app[PUBLIC_AUTH]:
            session = await off(websession.verify, token) if origin else None
            if not session:
                return j({"error": "unauthorized"}, 401)
            request["auth"] = "cookie"
            request["app_session"] = session
        response = await handler(request)
    except web.HTTPException:
        raise
    except errors.UserError as e:
        return j({"error": str(e)}, 400)
    except (ValueError, TypeError, KeyError, OverflowError):
        return j({"error": "Check the details and try again."}, 400)
    except LookupError:
        return j({"error": "That item is no longer available."}, 404)
    except Exception:
        # Do not emit exception text or request data from authenticated API paths.
        log.error("Companion API handler failed")
        return j({"error": "The request could not be completed."}, 500)
    if session and not response.prepared and not response.headers.get("Content-Type", "").startswith("text/event-stream"):
        if websession.COOKIE not in response.cookies:
            websession.set_cookie(response, token, session["expires_at"])
    return response


async def security_headers(request, response):
    if request.path == "/":
        response.headers.setdefault("Content-Security-Policy", _MINI_APP_CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
    elif request.path == "/app" or request.path.startswith("/app/"):
        response.headers.setdefault("Content-Security-Policy", _PWA_CSP)
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
    elif request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-transform" if response.content_type == "text/event-stream" else "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"


def j(data, status=200):
    return web.json_response(data, status=status, dumps=lambda o: json.dumps(o, default=str))


def off(fn, *a, **k):
    return asyncio.to_thread(fn, *a, **k)


# ------------------------------------------------------------------ API
async def index(_):
    return web.FileResponse(WEBAPP / "index.html", headers={"Cache-Control": "no-store"})


_PWA_TYPES = {".webmanifest": "application/manifest+json", ".js": "text/javascript; charset=utf-8",
              ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
              ".svg": "image/svg+xml", ".png": "image/png"}
_PWA_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob: https://*.tile.openstreetmap.org https://tile.openstreetmap.org; "
            "connect-src 'self'; manifest-src 'self'; worker-src 'self'; font-src 'self'; media-src 'self'; "
            "frame-ancestors 'none'; frame-src 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
# Hash the mini app's inline script. Its UI and the Telegram SDK set inline styles.
_MINI_APP_CSP = (
    "default-src 'self'; script-src https://telegram.org/js/telegram-web-app.js "
    "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js 'sha256-bfdkTrT3aef/jqHkA5BuFGN/O6Sngsxuc/zM/MmSX+k='; "
    "style-src 'self' 'unsafe-inline' https://unpkg.com/leaflet@1.9.4/dist/leaflet.css; "
    "img-src 'self' data: https://unpkg.com https://*.tile.openstreetmap.org https://tile.openstreetmap.org; "
    "connect-src 'self'; frame-ancestors https://web.telegram.org; frame-src 'none'; "
    "base-uri 'none'; form-action 'self'; object-src 'none'"
)


def _pwa_file(p: Path) -> web.FileResponse:
    h = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
         "Content-Security-Policy": _PWA_CSP}
    ctype = _PWA_TYPES.get(p.suffix.lower())
    if ctype:
        h["Content-Type"] = ctype
    h["Cache-Control"] = "public, max-age=604800" if p.parent.name == "icons" else "no-cache"
    if p.name == "sw.js":
        h["Service-Worker-Allowed"] = "/app/"
    return web.FileResponse(p, headers=h)


async def pwa_redirect(_):
    raise web.HTTPMovedPermanently("/app/")


async def pwa_index(_):
    p = PWA / "index.html"
    if not p.is_file():
        raise web.HTTPNotFound()
    return _pwa_file(p)


async def pwa_static(req):
    rel = req.match_info["path"]
    if any(s.startswith(".") for s in rel.split("/")):
        raise web.HTTPNotFound()
    root = PWA.resolve()
    p = (root / rel).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        raise web.HTTPNotFound()
    return _pwa_file(p)


def _draft_with_version(draft: dict | None) -> dict | None:
    return draft | {"version": mail.draft_version(draft)} if draft is not None else None


async def state(_):
    def build():
        recent = store.rows("SELECT * FROM reminders WHERE status IN ('fired','done') ORDER BY fired_at DESC LIMIT 15")
        live = store.kv_get("live_location_active")
        where = ""
        try:
            fn = getattr(geo, "where_phrase", None)
            where = (fn() or "") if fn else ""
        except Exception:
            log.exception("where_phrase failed")
        return {
            "owner": config.owner_name(),
            "tz": config.tz_name(),
            "where": where,
            "presence": store.kv_get("presence", {}),
            "reminders": reminders.pending(),
            "recent": [reminders.public(r) | {"fired_at": r["fired_at"]} for r in recent],
            "places": geo.places(),
            "last_location": store.kv_get("last_location"),
            "live_on": bool(live and time.time() - live < 30 * 60),
            "email": mail.configured(),
            "drafts": [_draft_with_version(draft) for draft in store.rows(
                "SELECT * FROM drafts WHERE status='draft' ORDER BY updated_at DESC")],
            "events": store.rows("SELECT ts,kind,detail FROM events WHERE kind IN ('arrive','leave','place_enter',"
                                 "'place_exit') ORDER BY ts DESC LIMIT 20"),
        }
    return j(await off(build))


async def today(_):
    def build():
        try:
            return cards.today_data()  # includes "business" (older app versions read only that)
        except Exception:
            log.exception("today_data failed")
            return {"business": cards.business_lines()}
    return j(await off(build))


async def add_reminder(req):
    b = await req.json()
    r = await off(reminders.create, b.get("text", ""), b.get("kind") or "time", b.get("when"), b.get("place"),
                  b.get("after"), b.get("repeat"), "app")
    return j(r)


async def get_reminder(req):
    rid = int(req.match_info["id"])
    if rid > 2**63 - 1:
        raise web.HTTPNotFound()

    def lookup():
        row = store.one("SELECT * FROM reminders WHERE id=? AND status IN ('pending','fired')",
                        (rid,))
        return reminders.public(row) if row else None

    reminder = await off(lookup)
    if reminder is None:
        return j({"error": "That reminder's no longer active."}, 404)
    return j(reminder)


def _sync_card(rid: int) -> None:
    """Keep a reminder's Telegram message (if it fired there) in step with a change made in the app."""
    try:
        r = store.one("SELECT msg_id FROM reminders WHERE id=?", (rid,))
        if r and r.get("msg_id") and store.kv_get(f"msg:{r['msg_id']}"):
            text, markup = reminders.render(r["msg_id"])
            if text:
                tg.edit(r["msg_id"], text, markup)
    except Exception:
        log.exception("card sync failed")


def _advance_repeat(rid: int) -> float | None:
    """Ticking off an upcoming repeating reminder moves it to the next occurrence (Apple-style)."""
    r = store.one("SELECT * FROM reminders WHERE id=?", (rid,))
    if not (r and r["status"] == "pending" and r["kind"] == "time" and r.get("repeat") and r.get("due_at")):
        return None
    nxt = reminders.next_repeat(r["due_at"], r["repeat"])
    if nxt:
        store.run("UPDATE reminders SET due_at=? WHERE id=?", (nxt, rid))
    return nxt


def _clean_text(t: str) -> str:
    t = " ".join((t or "").split())
    return t[:1].upper() + t[1:]


def _edit_reminder(rid: int, b: dict) -> dict | None:
    r = store.one("SELECT * FROM reminders WHERE id=?", (rid,))
    if not r or r["status"] in ("done", "cancelled"):
        raise errors.UserError("That reminder's no longer active.")
    kind = b.get("kind") or ("time" if b.get("when") else r["kind"])
    text = _clean_text(b.get("text") or r["text"])
    if kind != "time":
        place = (b.get("place") or "").strip()
        cur_place = reminders.place_name(r["place_id"]) if r.get("place_id") else ""
        if kind == r["kind"] and place.lower() == cur_place.lower() and "after" not in b:
            return reminders.update(rid, text=text)
        # trigger/place changes: create the replacement first (validated), then retire the old one
        store.run("UPDATE reminders SET status='cancelled' WHERE id=?", (rid,))
        try:
            return reminders.create(text, kind, None, place or None, b.get("after"), None, "app")
        except Exception:
            store.run("UPDATE reminders SET status=? WHERE id=?", (r["status"], rid))
            raise
    f: dict = {"text": text}
    if b.get("when"):
        due = reminders.parse_when(b["when"])
        if due < time.time() - 60:
            raise errors.UserError("That time has already passed.")
        f.update(kind="time", due_at=due, status="pending", not_before=None, place_id=None)
    elif r["kind"] != "time":
        raise errors.UserError("Pick a time for this reminder.")
    if "repeat" in b:
        rep = b.get("repeat") or None
        if rep and rep not in ("daily", "weekdays", "weekly"):
            raise errors.UserError("repeat must be daily, weekdays or weekly")
        f["repeat"] = rep
    return reminders.update(rid, **f)


async def reminder_action(req):
    rid = int(req.match_info["id"])
    b = await req.json()
    act = b.get("act")
    if act == "cancel":
        ok = await off(reminders.cancel, rid)
        await off(_sync_card, rid)
        return j({"ok": ok})
    if act == "edit":
        return j(await off(_edit_reminder, rid, b))
    if act == "done":
        nxt = await off(_advance_repeat, rid)
        if nxt:
            return j({"toast": f"Done. Next one {reminders.short_time(nxt)}", "next": nxt})
    toast = await off(reminders.action, act, rid, str(b.get("mins", "")))
    await off(_sync_card, rid)
    return j({"toast": toast})


def _resolve_parsed(p: dict) -> dict:
    """Resolve the model's words to real times/places with the deterministic parser. Never saves."""
    kind = p["kind"]
    out = {"text": _clean_text(p["text"]), "kind": kind, "when": p.get("when"), "place": p.get("place"),
           "repeat": p.get("repeat") if kind == "time" else None,
           "after": p.get("after") if kind != "time" else None,
           "due_at": None, "not_before": None, "when_human": None}
    row = {"kind": kind, "due_at": None, "repeat": out["repeat"], "not_before": None, "place_id": None}
    if kind == "time":
        if not out["when"]:
            out["error"] = "When should I remind you?"
            return out
        try:
            due = reminders.parse_when(out["when"])
        except ValueError:
            out["error"] = "I couldn't work out when. Pick a time below."
            return out
        if due < time.time() - 60:
            out["error"] = "That time has already passed. Pick another."
            return out
        out["due_at"] = row["due_at"] = due
    else:
        if kind.startswith("place"):
            pl = store.one("SELECT * FROM places WHERE name=? COLLATE NOCASE", ((out["place"] or "").strip(),))
            if not pl:
                out["error"] = (f"You haven't saved “{out['place']}” as a place yet. Add it in Places first."
                                if out["place"] else "Which place?")
                return out
            out["place"], row["place_id"] = pl["name"], pl["id"]
        if out["after"]:
            try:
                out["not_before"] = row["not_before"] = reminders.parse_when(out["after"])
            except ValueError:
                out["after"] = None
    out["when_human"] = reminders.describe_trigger(row)
    return out


async def ai_parse(req):
    b = await req.json()
    text = " ".join(str(b.get("text") or "").split())[:300]
    if not text:
        return j({"error": "Tell me what to remind you about."})

    def build():
        names = [p["name"] for p in geo.places()]
        now_str = dt.datetime.now(config.TZ).strftime("%A %-d %B %Y, %H:%M")
        try:
            p = ai.parse_reminder(text, names, now_str)
        except Exception:
            log.exception("parse_reminder failed")
            return {"text": _clean_text(text), "kind": "time", "when": None, "place": None, "repeat": None,
                    "after": None, "due_at": None, "not_before": None, "when_human": None,
                    "error": "I couldn't read that just now. Fill in the details below."}
        return _resolve_parsed(p)
    return j(await off(build))


async def save_place(req):
    b = await req.json()
    p = await off(geo.add_place, b["name"], b["lat"], b["lon"], b.get("radius_m") or 150)
    return j(p)


async def delete_place(req):
    return j({"ok": await off(geo.remove_place, req.match_info["name"])})


async def mail_list(req):
    q = req.query
    return j(await off(mail.list_messages, int(q.get("limit", 15)), q.get("unread") == "1", q.get("q", "")))


async def mail_read(req):
    return j(await off(mail.read_message, req.match_info["uid"]))


async def draft_create(req):
    b = await req.json()
    d = await off(mail.create_draft, b.get("to", ""), b.get("subject", ""), b.get("body", ""),
                  b.get("cc", ""), b.get("reply_to_id"))
    return j(_draft_with_version(d))


async def draft_update(req):
    b = await req.json()
    did = int(req.match_info["id"])
    d = await off(mail.update_draft, did, to_addr=b.get("to"), cc=b.get("cc"), subject=b.get("subject"),
                  body=b.get("body"))
    await off(cards.refresh_draft, did)  # keep the Telegram card (if any) in sync
    return j(_draft_with_version(d))


async def draft_op(req):
    did, op = int(req.match_info["id"]), req.match_info["op"]
    try:
        if op == "send":
            data = await req.json()
            data = data if isinstance(data, dict) else {}
            d = await off(mail.send_draft, did, confirmed=data.get("confirmed"), version=data.get("version"))
        elif op == "save":
            await off(mail.save_to_gmail, did)
            d = await off(mail.get_draft, did)
        elif op == "discard":
            await off(mail.discard_draft, did)
            d = await off(mail.get_draft, did)
            if not d or d["status"] != "discarded":
                raise mail.DraftConflict("That draft is no longer editable.")
        else:
            raise web.HTTPNotFound()
    except mail.DraftConflict as error:
        return j({"error": str(error)}, 409)
    except mail.SendUncertain as error:
        return j({"error": str(error)}, 502)
    except mail.GmailRejected:
        return j({"error": "Gmail couldn't complete that action. Check the draft and try again."}, 502)
    await off(cards.refresh_draft, did)
    return j(_draft_with_version(d))


async def ai_draft(req):
    b = await req.json()
    original = await off(mail.read_message, b["reply_to_id"]) if b.get("reply_to_id") else None
    current = await off(mail.get_draft, int(b["draft_id"])) if b.get("draft_id") else b.get("current")
    if current and not (current.get("body") or "").strip():
        current = None
    return j(await off(ai.draft, b.get("instruction", ""), b.get("tone", "friendly"), original, current))


def make_app() -> web.Application:
    app = web.Application(middlewares=[auth_mw], client_max_size=256 * 1024)
    app[PUBLIC_AUTH] = frozenset(app.add_routes(webauth.public_routes()))
    app.add_routes(webauth.private_routes())
    app.add_routes(chat.routes())
    app.add_routes(push.routes())
    app.add_routes(stt.routes())
    app.on_cleanup.append(chat.close_session)
    app.on_response_prepare.append(security_headers)
    app.add_routes([
        web.get("/app", pwa_redirect), web.get("/app/", pwa_index), web.get("/app/{path:.+}", pwa_static),
        web.get(r"/api/reminders/{id:[0-9]{1,19}}", get_reminder),
        web.get("/", index),
    ])
    app[LEGACY_API] = frozenset(app.add_routes([
        web.get("/api/state", state), web.get("/api/today", today),
        web.post("/api/reminders", add_reminder), web.post("/api/reminders/{id}", reminder_action),
        web.post("/api/places", save_place), web.delete("/api/places/{name}", delete_place),
        web.get("/api/mail", mail_list), web.get("/api/mail/{uid}", mail_read),
        web.post("/api/drafts", draft_create), web.post("/api/drafts/{id}", draft_update),
        web.post("/api/drafts/{id}/{op}", draft_op), web.post("/api/ai/draft", ai_draft),
        web.post("/api/ai/parse", ai_parse),
    ]))
    return app


_lock_fd = None
_started = False


def _serve_web() -> None:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    runner = web.AppRunner(make_app(), access_log=None, auto_decompress=False)
    loop.run_until_complete(runner.setup())
    loop.run_until_complete(web.TCPSite(runner, "127.0.0.1", config.webapp_port()).start())
    loop.run_forever()


def start_background() -> bool:
    """Start presence + scheduler + web API once per machine (file lock). Safe to call repeatedly."""
    global _lock_fd, _started
    if _started:
        return True
    import fcntl
    config.DATA.mkdir(parents=True, exist_ok=True)
    fd = open(config.DATA / "runner.lock", "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        log.info("companion runner already active in another process")
        return False
    _lock_fd, _started = fd, True
    stop = threading.Event()
    if config.presence_enabled():
        threading.Thread(target=presence.loop, args=(stop,), daemon=True, name="companion-presence").start()
    else:
        log.info("companion presence loop disabled")
    threading.Thread(target=due_loop, args=(stop,), daemon=True, name="companion-due").start()
    threading.Thread(target=_serve_web, daemon=True, name="companion-web").start()
    try:  # bot name/description/menu polish (optional module)
        from . import brand
        if config.telegram_enabled():
            threading.Thread(target=brand.apply, daemon=True, name="companion-brand").start()
    except ImportError:
        log.info("companion brand module not present")
    except Exception:
        log.exception("companion brand setup failed")
    log.info("companion up: env=%s root=%s phone_count=%d port=%s", config.app_env(), config.ROOT,
             len(config.phone_macs()), config.webapp_port())
    return True


if __name__ == "__main__":  # standalone: python -m companion_core.runner
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if start_background():
        threading.Event().wait()
