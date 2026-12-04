"""Startup checks for APP_ENV=production: refuse dev defaults and unsafe settings before serving or taking jobs.
Messages name settings only, never their values."""

import logging
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

from backend.core.config import Settings

log = logging.getLogger(__name__)

PRODUCTION = "production"
DEV_PASSWORDS = {"everydoc", "postgres", "password", "changeme", "change-me", "secret"}
MIN_PASSWORD = 16
MIN_ADMIN_TOKEN = 32


def _https(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname) and parts.hostname != "localhost"


def problems(s: Settings) -> tuple[list[str], list[str]]:
    """(errors that stop a production start, warnings worth a log line). Empty lists outside production."""
    if s.app_env != PRODUCTION:
        return [], []
    errors: list[str] = []
    password = make_url(s.database_url).password or ""
    if password.lower() in DEV_PASSWORDS or len(password) < MIN_PASSWORD:
        errors.append(f"DATABASE_URL needs a generated password of {MIN_PASSWORD}+ characters, not a dev default")
    if s.auth_provider != "supabase" or not _https(s.supabase_url) or not s.supabase_anon_key:
        errors.append("AUTH_PROVIDER must be supabase, with an https SUPABASE_URL and SUPABASE_ANON_KEY")
    if not s.auth_cookie_secure:
        errors.append("AUTH_COOKIE_SECURE must be true")
    if not _https(s.app_url):
        errors.append("APP_URL must be the public https address")
    if not s.cors_origins or not all(_https(o) for o in s.cors_origins):
        errors.append("CORS_ORIGINS must list only public https origins")
    if s.storage_backend != "r2" or not all((s.r2_account_id, s.r2_bucket, s.r2_access_key_id, s.r2_secret_access_key)):
        errors.append(
            "STORAGE_BACKEND must be r2 with R2_ACCOUNT_ID, R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY"
        )
    if not s.clamd_address:
        errors.append("CLAMD_ADDRESS must be set: every upload is malware-scanned in production (D34)")
    if not s.client_ip_header:
        errors.append("CLIENT_IP_HEADER must be set (cf-connecting-ip behind Cloudflare Tunnel), or rate limits pool")
    if s.admin_token and len(s.admin_token) < MIN_ADMIN_TOKEN:
        errors.append(f"ADMIN_TOKEN must be empty or {MIN_ADMIN_TOKEN}+ random characters")
    if s.llm_provider == "fake" or not (s.gemini_api_key or s.groq_api_key):
        errors.append("an LLM key is required (GEMINI_API_KEY or GROQ_API_KEY); the offline fake model is dev only")
    if s.backup_enabled and not s.backup_r2_bucket:
        errors.append("BACKUP_ENABLED needs BACKUP_R2_BUCKET")

    warnings = [
        name
        for name, missing in (
            ("BACKUP_ENABLED", not s.backup_enabled),
            ("SENTRY_DSN", not s.sentry_dsn),
            ("RESEND_API_KEY", s.email_provider != "off" and not s.resend_api_key),
            ("PLANS_ENABLED", not s.plans_enabled),
        )
        if missing
    ]
    return errors, warnings


def enforce(s: Settings, role: str) -> None:
    """Log every problem, then stop the process if any is an error. Called first by api, worker and migrate."""
    errors, warnings = problems(s)
    for name in warnings:
        log.warning("production_setting_off", extra={"setting": name, "role": role})
    for message in errors:
        log.error("production_check_failed", extra={"problem": message, "role": role})
    if errors:
        raise SystemExit(f"{len(errors)} production setting(s) unsafe; see the log. Refusing to start {role}.")
