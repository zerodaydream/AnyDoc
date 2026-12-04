"""Production startup checks: a safe production config passes; each dev default or unsafe setting is refused."""

from typing import Any

import pytest

from backend.core.config import Settings
from backend.core.prod_checks import enforce, problems

SAFE: dict[str, Any] = {
    "app_env": "production",
    "database_url": "postgresql+psycopg://everydoc:9f2c4a1be07d6e5f8a3b2c1d@postgres:5432/everydoc",
    "auth_provider": "supabase",
    "supabase_url": "https://abc.supabase.co",
    "supabase_anon_key": "anon",
    "app_url": "https://everydocai.com",
    "cors_origins": "https://everydocai.com",
    "storage_backend": "r2",
    "r2_account_id": "a",
    "r2_bucket": "b",
    "r2_access_key_id": "k",
    "r2_secret_access_key": "s",
    "clamd_address": "clamav:3310",
    "client_ip_header": "cf-connecting-ip",
    "llm_provider": "gemini",
    "gemini_api_key": "key",
    "backup_enabled": True,
    "backup_r2_bucket": "backups",
    "sentry_dsn": "https://x@o1.ingest.sentry.io/1",
    "resend_api_key": "re_x",
    "plans_enabled": True,
}


def _settings(**over: Any) -> Settings:
    return Settings(_env_file=None, **{**SAFE, **over})


def test_safe_production_config_passes() -> None:
    assert problems(_settings()) == ([], [])


def test_outside_production_nothing_is_checked() -> None:
    assert problems(_settings(app_env="local", database_url="postgresql+psycopg://everydoc:everydoc@x/y")) == ([], [])


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        ({"database_url": "postgresql+psycopg://everydoc:everydoc@postgres:5432/everydoc"}, "DATABASE_URL"),
        ({"database_url": "postgresql+psycopg://everydoc:short@postgres:5432/everydoc"}, "DATABASE_URL"),
        ({"auth_provider": "local"}, "AUTH_PROVIDER"),
        ({"supabase_url": "http://abc.supabase.co"}, "AUTH_PROVIDER"),
        ({"auth_cookie_secure": False}, "AUTH_COOKIE_SECURE"),
        ({"app_url": "http://localhost:5173"}, "APP_URL"),
        ({"cors_origins": "https://everydocai.com,http://localhost:5173"}, "CORS_ORIGINS"),
        ({"storage_backend": "gdrive"}, "STORAGE_BACKEND"),
        ({"r2_secret_access_key": ""}, "STORAGE_BACKEND"),
        ({"clamd_address": ""}, "CLAMD_ADDRESS"),
        ({"client_ip_header": ""}, "CLIENT_IP_HEADER"),
        ({"admin_token": "short"}, "ADMIN_TOKEN"),
        ({"llm_provider": "fake"}, "LLM key"),
        ({"gemini_api_key": ""}, "LLM key"),
        ({"backup_r2_bucket": ""}, "BACKUP_R2_BUCKET"),
    ],
)
def test_each_unsafe_setting_is_refused(over: dict[str, Any], needle: str) -> None:
    errors, _ = problems(_settings(**over))
    assert len(errors) == 1 and needle in errors[0]


def test_optional_services_off_are_warnings_only() -> None:
    errors, warnings = problems(_settings(backup_enabled=False, sentry_dsn="", resend_api_key="", plans_enabled=False))
    assert errors == [] and warnings == ["BACKUP_ENABLED", "SENTRY_DSN", "RESEND_API_KEY", "PLANS_ENABLED"]


def test_enforce_stops_without_printing_values(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(SystemExit, match="Refusing to start api"):
        enforce(_settings(database_url="postgresql+psycopg://everydoc:everydoc@postgres:5432/everydoc"), "api")
    assert "everydoc@postgres" not in caplog.text
    enforce(_settings(), "api")  # safe config: returns
