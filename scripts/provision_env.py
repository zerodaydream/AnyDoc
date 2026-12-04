"""Create or refresh one environment: env/<name>/.env, its R2 buckets and a bucket-scoped R2 key for each.

Buckets: `everydoc-<name>` (files) and `everydoc-<name>-backups` (pg_dump). Each gets its own token, so one leaked key
reaches one bucket. Needs CLOUDFLARE_API_TOKEN in the shell (account token: "Workers R2 Storage Write" and "Account API
Tokens Edit"); it is never written to an env file. Runbook: docs/runbooks/environments.md.

    uv run python -m scripts.provision_env --ui     # small local web page (127.0.0.1 only)
    uv run python -m scripts.provision_env staging --template prod --share-from dev [--app-env staging] [--rotate]
"""

import argparse
import contextlib
import hashlib
import http.server
import json
import os
import re
import secrets
import shutil
import sys
import time
import webbrowser
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx

from backend.storage.r2 import sign_v4

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.cloudflare.com/client/v4"
BUCKET_WRITE = "Workers R2 Storage Bucket Item Write"  # object read/write/list on the scoped bucket only
SHARED_KEYS = ("SENTRY_DSN", "VITE_SENTRY_DSN")  # one Sentry project per side; the environment tag tells envs apart
ENV_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
EMPTY_SHA = hashlib.sha256(b"").hexdigest()


def read_env(path: Path) -> dict[str, str]:
    """KEY=value pairs of an env file (comments skipped)."""
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return {k.strip(): v for k, v in pairs}


def write_env(path: Path, updates: dict[str, str]) -> None:
    """Set keys in place, keeping comments and order; append keys the file lacks."""
    lines, done = path.read_text().splitlines(), set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if "=" in line and not line.startswith("#") and key in updates:
            lines[i] = f"{key}={updates[key]}"
            done.add(key)
    missing = [k for k in updates if k not in done]
    if missing:
        lines += ["", "# --- Set by scripts/provision_env.py ---", *(f"{k}={updates[k]}" for k in missing)]
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)


class Cloudflare:
    """The few Cloudflare REST calls provisioning needs (bucket create, permission groups, account tokens)."""

    def __init__(self, token: str, account: str) -> None:
        self.account = account
        self.http = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {token}"}, timeout=30)

    def call(self, method: str, path: str, **kw: object) -> httpx.Response:
        return self.http.request(method, f"/accounts/{self.account}{path}", **kw)  # type: ignore[arg-type]

    def ensure_bucket(self, name: str) -> str:
        r = self.call("POST", "/r2/buckets", json={"name": name})
        if r.is_success:
            return "created"
        if r.status_code == 409 or "already exists" in r.text.lower():
            return "exists"
        raise SystemExit(f"bucket {name}: HTTP {r.status_code} {r.text[:300]}")

    def permission_group(self, name: str) -> str:
        r = self.call("GET", "/tokens/permission_groups")
        if not r.is_success:
            raise SystemExit(f"permission groups: HTTP {r.status_code} {r.text[:300]} (token needs Account API Tokens)")
        for group in r.json()["result"]:
            if group["name"] == name:
                return str(group["id"])
        raise SystemExit(f"permission group {name!r} not found")

    def bucket_token(self, name: str, bucket: str, group: str) -> tuple[str, str]:
        """(access key id, secret) of a new token for one bucket: id, and SHA-256 of the token value (R2 docs)."""
        resource = f"com.cloudflare.edge.r2.bucket.{self.account}_default_{bucket}"
        policy = {"effect": "allow", "permission_groups": [{"id": group}], "resources": {resource: "*"}}
        r = self.call("POST", "/tokens", json={"name": name, "policies": [policy]})
        if not r.is_success:
            raise SystemExit(f"token {name}: HTTP {r.status_code} {r.text[:300]}")
        result = r.json()["result"]
        return str(result["id"]), hashlib.sha256(result["value"].encode()).hexdigest()


def probe(account: str, bucket: str, key_id: str, secret: str) -> None:
    """Write, read and delete one object with the new key; new tokens can take a few seconds to work."""
    base = f"https://{account}.r2.cloudflarestorage.com/{bucket}/.provision-probe"
    codes: list[int] = []
    for attempt in range(10):
        codes = []
        for method, payload in (("PUT", b"ok"), ("GET", b""), ("DELETE", b"")):
            url = httpx.URL(base)
            sha = hashlib.sha256(payload).hexdigest() if payload else EMPTY_SHA
            headers = sign_v4(method, url, {}, sha, key_id, secret, datetime.now(UTC))
            codes.append(httpx.request(method, url, headers=headers, content=payload).status_code)
        if all(c < 300 for c in codes):
            return
        time.sleep(3 * (attempt + 1))
    raise SystemExit(f"{bucket}: new key still refused (PUT/GET/DELETE -> {codes})")


def check_name(name: str, what: str, must_exist: bool = False) -> str:
    """Reject names that are not plain env folder names (no paths)."""
    if not ENV_NAME.fullmatch(name) or (must_exist and not (ROOT / "env" / name).is_dir()):
        raise SystemExit(
            f"{what} {name!r}: lowercase letters, digits, hyphens" + (", an existing env" if must_exist else "")
        )
    return name


def provision(
    env: str, template: str, share_from: str, app_env: str, rotate: bool, token: str, log: Callable[[str], None]
) -> None:
    """Buckets, keys and env file for one environment; raises SystemExit with a message on any failure."""
    check_name(env, "env")
    path = ROOT / "env" / env / ".env"
    if not path.exists():
        check_name(template, "template", must_exist=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "env" / template / ".env.example", path)
        log(f"created {path.relative_to(ROOT)} from env/{template}/.env.example")
    current = read_env(path)
    shared = read_env(ROOT / "env" / check_name(share_from, "share-from", True) / ".env") if share_from else {}

    account = current.get("R2_ACCOUNT_ID") or shared.get("R2_ACCOUNT_ID") or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    if not (account and token):
        raise SystemExit(
            "need a Cloudflare API token and R2_ACCOUNT_ID (in the env file, --share-from or CLOUDFLARE_ACCOUNT_ID)"
        )

    files, backups = f"everydoc-{env}", f"everydoc-{env}-backups"
    cf = Cloudflare(token, account)
    for bucket in (files, backups):
        log(f"bucket {bucket}: {cf.ensure_bucket(bucket)}")

    given = app_env
    app_env = app_env or current.get("APP_ENV") or env
    updates = {
        "R2_ACCOUNT_ID": account,
        "R2_BUCKET": files,
        "R2_JURISDICTION": "",
        "STORAGE_BACKEND": "r2",
        "BACKUP_R2_BUCKET": backups,
        "VITE_SENTRY_ENVIRONMENT": app_env,
    }
    if given or "APP_ENV" in current:  # else config.json's APP_ENV stays in force
        updates["APP_ENV"] = app_env
    for key in SHARED_KEYS:
        if not current.get(key) and shared.get(key):
            updates[key] = shared[key]

    has_keys = current.get("R2_BUCKET") == files and current.get("BACKUP_R2_BUCKET") == backups
    has_keys = has_keys and all(current.get(k) for k in ("R2_ACCESS_KEY_ID", "BACKUP_R2_ACCESS_KEY_ID"))
    if rotate or not has_keys:
        group = cf.permission_group(BUCKET_WRITE)
        stamp = datetime.now(UTC).strftime("%Y%m%d")
        for bucket, prefix in ((files, "R2"), (backups, "BACKUP_R2")):
            key_id, secret = cf.bucket_token(f"{bucket}-{stamp}", bucket, group)
            probe(account, bucket, key_id, secret)
            updates |= {f"{prefix}_ACCESS_KEY_ID": key_id, f"{prefix}_SECRET_ACCESS_KEY": secret}
            log(f"key for {bucket}: {key_id[:6]}… (write/read/delete checked)")
        old = current.get("R2_ACCESS_KEY_ID")
        if old and old != updates["R2_ACCESS_KEY_ID"]:
            log(f"old R2 key {old[:6]}… is still live: revoke it in Cloudflare > R2 > Manage API tokens")
    else:
        log("keys already set for these buckets (tick rotate for new ones)")

    write_env(path, updates)
    log(f"updated {path.relative_to(ROOT)}: {', '.join(sorted(updates))}")


def serve_ui() -> None:
    """Serve scripts/provision_ui.html on 127.0.0.1; a per-run secret in the URL blocks other local pages."""
    secret = secrets.token_urlsafe(24)
    page = (Path(__file__).with_name("provision_ui.html")).read_text().replace("__SECRET__", secret)

    class Handler(http.server.BaseHTTPRequestHandler):
        def reply(self, code: int, body: str, kind: str) -> None:
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if self.path != f"/?k={secret}":
                return self.reply(403, "forbidden", "text/plain")
            envs = sorted(p.name for p in (ROOT / "env").iterdir() if p.is_dir())
            self.reply(200, page.replace("__ENVS__", json.dumps(envs)), "text/html; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/run" or self.headers.get("X-Key") != secret:
                return self.reply(403, "forbidden", "text/plain")
            form = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            lines: list[str] = []
            ok = True
            try:
                provision(
                    str(form.get("env", "")),
                    str(form.get("template", "prod")),
                    str(form.get("share_from", "")),
                    str(form.get("app_env", "")),
                    bool(form.get("rotate")),
                    str(form.get("token", "")),
                    lines.append,
                )
            except SystemExit as e:
                lines.append(f"error: {e}")
                ok = False
            self.reply(200, json.dumps({"ok": ok, "log": lines}), "application/json")

        def log_message(self, *args: object) -> None:  # requests carry the token: keep them out of the terminal
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/?k={secret}"
    print(f"provisioning UI: {url}  (Ctrl+C to stop)")
    webbrowser.open(url)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("env", nargs="?", help="environment name: env/<env>/ is created if missing")
    ap.add_argument("--ui", action="store_true", help="open a small local web page instead")
    ap.add_argument("--template", default="prod", help="env/<template>/.env.example seeds a new env file")
    ap.add_argument(
        "--share-from", default="", help="copy Sentry DSNs and R2_ACCOUNT_ID from env/<name>/.env when empty"
    )
    ap.add_argument("--app-env", default="", help="APP_ENV (Sentry tag); default: the file's, else the env name")
    ap.add_argument("--rotate", action="store_true", help="mint new keys even if the file already has them")
    a = ap.parse_args()
    if a.ui:
        serve_ui()
        return 0
    if not a.env:
        ap.error("give an env name, or --ui")
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    provision(a.env, a.template, a.share_from, a.app_env, a.rotate, token, print)
    return 0


if __name__ == "__main__":
    sys.exit(main())
