"""One-time Google Drive consent: opens the browser, catches the redirect on 127.0.0.1 and prints GOOGLE_REFRESH_TOKEN.
The OAuth client is a Web application with `http://127.0.0.1:<GDRIVE_AUTH_PORT>` as an authorized redirect URI.

From the repo root, with GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in env/dev/.env: `uv run python -m scripts.gdrive_auth`.
"""

import base64
import hashlib
import http.server
import secrets
import sys
import urllib.parse
import webbrowser

import httpx

from backend.core.config import get_settings
from backend.storage.gdrive import SCOPE, TOKEN_URL

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"


def main() -> int:
    s = get_settings()
    if not (s.google_client_id and s.google_client_secret):
        print("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in env/dev/.env first (OAuth client type: Web application).")
        return 1
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    got: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if "code" not in q and "error" not in q:
                self.send_response(404)
                self.end_headers()
                return
            got.update(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"EveryDoc: Google Drive connected. You can close this tab.")

        def log_message(self, *_: object) -> None:
            pass

    redirect = f"http://127.0.0.1:{s.gdrive_auth_port}"
    try:
        server = http.server.HTTPServer(("127.0.0.1", s.gdrive_auth_port), Handler)
    except OSError:
        print(f"Port {s.gdrive_auth_port} is busy. Free it or change GDRIVE_AUTH_PORT (and the registered URI).")
        return 1
    params = {
        "client_id": s.google_client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    print(f"Authorized redirect URI on the Web client must be exactly: {redirect}")
    print(f"Opening the browser. If it does not open, visit:\n{url}\n")
    webbrowser.open(url)
    while not got:
        server.handle_request()
    server.server_close()
    if got.get("state") != state or "code" not in got:
        print(f"Consent failed: {got.get('error', 'state mismatch')}")
        return 1
    r = httpx.post(
        TOKEN_URL,
        data={
            "client_id": s.google_client_id,
            "client_secret": s.google_client_secret,
            "code": got["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect,
        },
        timeout=30,
    )
    token = r.json().get("refresh_token") if r.status_code == 200 else None
    if not token:
        print(f"Token exchange failed (HTTP {r.status_code}).")
        return 1
    print("Add this line to env/dev/.env (keep it secret, never commit it):\n")
    print(f"GOOGLE_REFRESH_TOKEN={token}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
