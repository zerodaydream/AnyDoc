"""Settings: config.json sections are flattened, "{APP_ENV}" follows the final APP_ENV, env vars still override."""

import json
from pathlib import Path

import pytest

from backend.core.config import Settings, flatten_config


def test_sections_are_flattened_and_unknown_keys_ignored() -> None:
    fields = Settings.model_fields.keys()
    raw = {"APP_ENV": "local", "LANGSMITH": {"LANGSMITH_TRACING": True, "NOPE": 1}, "MODELS_ENABLED": {"m": "low*"}}
    assert flatten_config(raw, fields) == {
        "app_env": "local",
        "langsmith_tracing": True,
        "models_enabled": {"m": "low*"},
    }


def test_app_env_is_filled_in_and_overridable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps(
            {
                "CORE": {"APP_ENV": "local"},
                "LANGSMITH": {"LANGSMITH_AGENT_ID": "everydoc-{APP_ENV}", "LANGSMITH_AGENT_ENVIRONMENT": "{APP_ENV}"},
            }
        )
    )
    monkeypatch.setenv("EVERYDOC_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("EVERYDOC_ENV_FILE", "")
    monkeypatch.delenv("APP_ENV", raising=False)
    s = Settings(_env_file=None)
    assert (s.app_env, s.langsmith_agent_id, s.langsmith_agent_environment) == ("local", "everydoc-local", "local")
    monkeypatch.setenv("APP_ENV", "production")  # a deployment's env var wins over config.json
    s = Settings(_env_file=None)
    assert (s.langsmith_agent_id, s.langsmith_agent_environment) == ("everydoc-production", "production")


def test_repo_config_has_no_secrets() -> None:
    raw = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())
    keys = {k for v in raw.values() for k in (v if isinstance(v, dict) else {})} | set(raw)
    assert not {k for k in keys if k.endswith(("_API_KEY", "_TOKEN")) or k == "DATABASE_URL"}
