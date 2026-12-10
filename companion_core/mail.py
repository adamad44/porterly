"""Email via the Gmail API (Google sign-in, scopes: read + compose). The model can only
draft; sending happens only from the user's own button tap / mini-app confirm."""
from __future__ import annotations

import base64
import email.utils
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

from . import config, google_auth, store
from .errors import UserError

API = "https://gmail.googleapis.com/gmail/v1/users/me"
DRAFT_FIELDS = ("to_addr", "cc", "subject", "body")


def configured() -> bool:
    return google_auth.signed_in()


class GmailRejected(RuntimeError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Gmail error {status}")


def _api(method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
    url = API + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {google_auth.access_token()}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raise GmailRejected(e.code) from None


def _headers(msg: dict) -> dict:
    return {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}


def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _body(payload: dict) -> str:
    plain, htm = [], []

    def walk(p):
        mt, data = p.get("mimeType", ""), p.get("body", {}).get("data")
        if data and mt == "text/plain":
            plain.append(_b64(data))
        elif data and mt == "text/html":
            htm.append(_b64(data))
        for c in p.get("parts", []) or []:
            walk(c)

    walk(payload)
    if plain:
        text = "\n".join(plain)
    else:
        text = "\n".join(htm)
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _strip_quoted(text: str) -> str:
    return re.split(r"\n(On .{5,120}wrote:|-----Original Message-----|From: .+\nSent: )", text, maxsplit=1)[0].strip()


def _summary(m: dict) -> dict:
    h = _headers(m)
    name, addr = email.utils.parseaddr(h.get("from", ""))
    return {"id": m["id"], "thread_id": m.get("threadId"), "from": name or addr, "from_addr": addr,
            "subject": h.get("subject", "(no subject)"), "date": int(m.get("internalDate", 0)) / 1000 or None,
            "unread": "UNREAD" in m.get("labelIds", []), "snippet": html.unescape(m.get("snippet", ""))[:160]}


def list_messages(limit: int = 10, unread_only: bool = False, query: str = "") -> list[dict]:
    limit = max(1, min(int(limit or 10), 25))
    q = " ".join(x for x in [query, "is:unread" if unread_only else "", "" if query else "in:inbox"] if x)
    ids = _api("GET", "/messages", {"q": q, "maxResults": limit}).get("messages", [])
    return [_summary(_api("GET", f"/messages/{i['id']}",
                          {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})) for i in ids]


def read_message(mid: str, max_chars: int = 4000) -> dict:
    if not isinstance(mid, str) or not re.fullmatch(r"[0-9A-Za-z_-]{1,128}", mid):
        raise LookupError("Email unavailable")
    m = _api("GET", f"/messages/{mid}", {"format": "full"})
    h = _headers(m)
    s = _summary(m)
    s.update(to=h.get("to", ""), cc=h.get("cc", ""), message_id=h.get("message-id", ""),
             references=h.get("references", ""), body=_strip_quoted(_body(m.get("payload", {})))[:max_chars])
    return s


# ---------------------------------------------------------------- drafts
def _from_header() -> str | None:
    """"Name <you@example.com>" (own address from the Gmail profile, cached). None if unavailable."""
    addr = store.kv_get("gmail_addr")
    if not addr:
        try:
            addr = _api("GET", "/profile").get("emailAddress")
        except Exception:
            return None
        if addr:
            store.kv_set("gmail_addr", addr)
    if not addr:
        return None
    name = config.get("EMAIL_FROM_NAME") or config.owner_name()
    return email.utils.formataddr((name, addr)) if name else addr


def _raw(d: dict) -> str:
    msg = EmailMessage()
    if frm := _from_header():
        msg["From"] = frm
    msg["To"] = d["to_addr"]
    if d.get("cc"):
        msg["Cc"] = d["cc"]
    msg["Subject"] = d["subject"]
    if d.get("in_reply_to"):
        msg["In-Reply-To"] = d["in_reply_to"]
        msg["References"] = ((d.get("refs") or "") + " " + d["in_reply_to"]).strip()
    msg.set_content(d["body"])
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def _thread_id(d: dict) -> str | None:
    if not d.get("reply_uid"):
        return None
    try:
        return _api("GET", f"/messages/{d['reply_uid']}", {"format": "minimal"}).get("threadId")
    except Exception:
        return None


def create_draft(to: str, subject: str, body: str, cc: str = "", reply_to_id: str | None = None) -> dict:
    in_reply_to = refs = None
    if reply_to_id:
        orig = read_message(reply_to_id, max_chars=10)
        in_reply_to, refs = orig["message_id"], orig["references"]
        to = to or orig["from_addr"]
        if not subject:
            subject = orig["subject"] if orig["subject"].lower().startswith("re:") else f"Re: {orig['subject']}"
    if reply_to_id:
        if not to or "@" not in to:
            raise UserError("a valid recipient address is required")
    else:
        to = validate_address(to)
    if not (body or "").strip():
        raise UserError("the email needs some text")
    now = time.time()
    did = store.run("INSERT INTO drafts(to_addr,cc,subject,body,in_reply_to,refs,reply_uid,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", (to, cc, subject or "(no subject)", body, in_reply_to, refs,
                                                   reply_to_id, now, now))
    return get_draft(did)


def get_draft(did: int) -> dict | None:
    return store.one("SELECT * FROM drafts WHERE id=?", (did,))


def update_draft(did: int, **f) -> dict | None:
    allowed = {k: v for k, v in f.items() if k in DRAFT_FIELDS and v is not None}
    if allowed:
        allowed["updated_at"] = time.time()
        store.run(f"UPDATE drafts SET revision=revision+1, {', '.join(f'{k}=?' for k in allowed)} "
                  "WHERE id=? AND status='draft'",
                  (*allowed.values(), did))
    return get_draft(did)


def save_to_gmail(did: int) -> None:
    d = get_draft(did)
    if not d or d["status"] != "draft":
        raise DraftConflict("That draft is no longer editable.")
    if config.dry_send():
        store.log_event("dry_save", f"draft {did}")
        return
    msg = {"raw": _raw(d)}
    if tid := _thread_id(d):
        msg["threadId"] = tid
    _api("POST", "/drafts", body={"message": msg})


class DraftConflict(RuntimeError):
    pass


class SendUncertain(RuntimeError):
    pass


def draft_version(draft: dict) -> str:
    return f"{draft['id']}:{draft['revision']}"


def draft_content(draft: dict) -> dict[str, str]:
    return {key: draft[key] if draft[key] is not None else "" for key in DRAFT_FIELDS}


def send_draft(did: int, *, confirmed: dict, version: str) -> dict:
    """Check the confirmed content and revision before claiming the draft for send."""
    if (not isinstance(confirmed, dict) or not isinstance(version, str)
            or any(not isinstance(confirmed.get(key), str) for key in DRAFT_FIELDS)):
        raise DraftConflict("Reopen the draft to confirm it before sending.")
    with store.db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone()
        if not row or row["status"] != "draft":
            raise DraftConflict("That draft is no longer editable.")
        d = dict(row)
        if version != draft_version(d) or draft_content(d) != confirmed:
            raise DraftConflict("The draft changed. Reopen it and check it before sending.")
        con.execute("UPDATE drafts SET status='sending', updated_at=? WHERE id=?", (time.time(), did))
        con.commit()
    try:
        if config.dry_send():
            store.log_event("dry_send", f"draft {did}")
        else:
            msg = {"raw": _raw(d)}
            if tid := _thread_id(d):
                msg["threadId"] = tid
            try:
                _api("POST", "/messages/send", body=msg)
            except Exception as error:
                # The provider might have accepted the message before the connection failed.
                if not isinstance(error, GmailRejected) or error.status >= 500:
                    store.run("UPDATE drafts SET status='send_unknown', updated_at=? WHERE id=?", (time.time(), did))
                    raise SendUncertain("Mail couldn't confirm the send. Check Gmail Sent before sending another copy.") from None
                raise
    except SendUncertain:
        raise
    except Exception:
        store.run("UPDATE drafts SET status='draft' WHERE id=? AND status='sending'", (did,))
        raise
    store.run("UPDATE drafts SET status='sent', updated_at=? WHERE id=?", (time.time(), did))
    return get_draft(did)


def discard_draft(did: int) -> None:
    store.run("UPDATE drafts SET status='discarded', updated_at=? WHERE id=? AND status='draft'", (time.time(), did))


# ------------------------------------------------------------- new (non-reply) emails
_ADDR = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@([A-Za-z0-9\-]{1,63}\.)+[A-Za-z]{2,24}$")
_FAKE_DOMAINS = {"example.com", "example.org", "example.net", "test.com", "domain.com", "email.com",
                 "yourcompany.com", "company.com", "mydomain.com", "placeholder.com", "invalid", "localhost"}
_FAKE_LOCAL = {"name", "yourname", "user", "username", "test", "email", "youremail", "someone", "xxx"}


def validate_address(addr: str) -> str:
    """Return the clean address or raise ValueError with a plain-English reason."""
    a = email.utils.parseaddr((addr or "").strip())[1].strip().lower()
    if not _ADDR.match(a):
        raise UserError("that isn't a valid email address")
    local, domain = a.rsplit("@", 1)
    if domain in _FAKE_DOMAINS or domain.endswith((".example", ".test", ".invalid", ".local", ".localhost")) \
            or local in _FAKE_LOCAL or "xxx" in domain:
        raise UserError("that looks like a placeholder address, not a real one")
    return a


def set_source(did: int, source: str) -> None:
    store.kv_set(f"draftsrc:{did}", source.strip()[:300])


def source_label(did: int) -> str:
    """'ryanair.com/contact' style short label for the address source ('' if none)."""
    s = store.kv_get(f"draftsrc:{did}") or ""
    s = re.sub(r"^https?://(www\.)?", "", s.strip()).split("?")[0].split("#")[0].rstrip("/")
    return s[:60]
