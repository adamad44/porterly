"""Google OAuth for Gmail: one browser sign-in, then a stored refresh token.

Sign in (on the server):   python -m companion_core.google_auth
It prints a Google URL and waits on 127.0.0.1:8788 for the redirect. From another
machine, forward the port first:  ssh -L 8788:127.0.0.1:8788 user@yourserver
The OAuth client comes from data/google_client.json in the clone (Google Cloud
"Desktop app" client download).
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/gmail.compose"]
PORT = 8788
REDIRECT = f"http://127.0.0.1:{PORT}/callback"
CLIENT_FILE = config.DATA / "google_client.json"
TOKEN_FILE = config.DATA / "google_token.json"


def _client() -> dict:
    data = json.loads(CLIENT_FILE.read_text())
    c = data.get("installed") or data.get("web") or data
    return {"client_id": c["client_id"], "client_secret": c.get("client_secret", "")}


def signed_in() -> bool:
    return TOKEN_FILE.exists()


def _save(tok: dict) -> None:
    config.DATA.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(tok))
    os.chmod(TOKEN_FILE, 0o600)


def _post(url: str, fields: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Google token error {e.code}: {e.read().decode(errors='replace')[:200]}") from None


def access_token() -> str:
    """A valid access token, refreshing it when it's within 2 minutes of expiry."""
    if not signed_in():
        raise RuntimeError("Gmail isn't connected yet (needs the one-time Google sign-in).")
    tok = json.loads(TOKEN_FILE.read_text())
    if tok.get("expires_at", 0) - time.time() > 120:
        return tok["access_token"]
    c = _client()
    try:
        new = _post("https://oauth2.googleapis.com/token", {
            "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
            "client_id": c["client_id"], "client_secret": c["client_secret"]})
    except RuntimeError as e:
        if "invalid_grant" in str(e):
            raise RuntimeError("Gmail access was revoked or expired — sign in to Google again.") from None
        raise
    tok.update(access_token=new["access_token"], expires_at=time.time() + int(new.get("expires_in", 3600)))
    _save(tok)
    return tok["access_token"]


def sign_in() -> None:
    c = _client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state})
    result: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if not self.path.startswith("/callback"):
                self.send_response(404)
                self.end_headers()
                return
            ok = q.get("state") == state and "code" in q
            result.update(q if ok else {"error": q.get("error", "state mismatch")})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "✅ Gmail connected. You can close this tab." if ok else f"Sign-in failed: {result.get('error')}"
            self.wfile.write(f"<h2 style='font-family:sans-serif'>{msg}</h2>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", PORT), H)
    srv.timeout = 600
    print("OPEN_THIS_URL " + url, flush=True)
    deadline = time.time() + 900
    while not result and time.time() < deadline:
        srv.handle_request()
    srv.server_close()
    if "code" not in result:
        sys.exit(f"sign-in failed: {result.get('error', 'timed out')}")
    tok = _post("https://oauth2.googleapis.com/token", {
        "grant_type": "authorization_code", "code": result["code"], "redirect_uri": REDIRECT,
        "client_id": c["client_id"], "client_secret": c["client_secret"], "code_verifier": verifier})
    if "refresh_token" not in tok:
        sys.exit("Google returned no refresh token — remove the app's access in your Google account and retry.")
    granted = set(tok.get("scope", "").split())
    missing = [s for s in SCOPES if s not in granted]
    _save({"access_token": tok["access_token"], "refresh_token": tok["refresh_token"],
           "expires_at": time.time() + int(tok.get("expires_in", 3600)), "scope": tok.get("scope", "")})
    print("SIGNED_IN" + (f" (missing scopes: {missing} — tick every box on the consent screen)" if missing else ""))


if __name__ == "__main__":
    sign_in()
