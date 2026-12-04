"""Settings: config.json sections are flattened, "{APP_ENV}" follows the final APP_ENV, env vars still override."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.core.config import Settings, env_file, flatten_config, get_settings
from backend.tests.conftest import SECRETS

ROOT = Path(__file__).resolve().parents[2]


def test_sections_are_flattened_and_unknown_keys_ignored() -> None:
    fields = Settings.model_fields.keys()
    raw = {"APP_ENV": "local", "LANGSMITH": {"LANGSMITH_TRACING": True, "NOPE": 1}, "MODELS_ENABLED": {"m": "low*"}}
    assert flatten_config(raw, fields) == {
        "app_env": "local",
        "langsmith_tracing": True,
        "models_enabled": {"m": "low*"},
    }


def _config_with(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **over: object) -> None:
    """The tests' full config with some keys replaced (None removes one)."""
    import os

    cfg = json.loads(Path(os.environ["EVERYDOC_CONFIG_FILE"]).read_text())
    for k, v in over.items():
        cfg.pop(k, None) if v is None else cfg.__setitem__(k, v)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    monkeypatch.setenv("EVERYDOC_CONFIG_FILE", str(path))


def test_app_env_is_filled_in_and_overridable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _config_with(
        tmp_path,
        monkeypatch,
        APP_ENV="local",
        LANGSMITH_AGENT_ID="everydoc-{APP_ENV}",
        LANGSMITH_AGENT_ENVIRONMENT="{APP_ENV}",
    )
    monkeypatch.delenv("APP_ENV", raising=False)
    s = Settings(_env_file=None)
    assert (s.app_env, s.langsmith_agent_id, s.langsmith_agent_environment) == ("local", "everydoc-local", "local")
    monkeypatch.setenv("APP_ENV", "production")  # a deployment's env var wins over config.json
    s = Settings(_env_file=None)
    assert (s.langsmith_agent_id, s.langsmith_agent_environment) == ("everydoc-production", "production")


def test_every_setting_is_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No code defaults: a key missing from config.json, or a secret missing from the env, stops startup by name."""
    assert all(f.is_required() for f in Settings.model_fields.values())
    _config_with(tmp_path, monkeypatch, MAX_PAGES=None)
    with pytest.raises(ValidationError, match="max_pages"):
        Settings(_env_file=None)
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ValidationError, match="gemini_api_key"):
        Settings(_env_file=None)


def test_startup_error_names_keys_never_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _config_with(tmp_path, monkeypatch, MAX_PAGES=None)
    monkeypatch.setenv("GEMINI_API_KEY", "sk-very-secret-value")
    with pytest.raises(SystemExit) as e:
        get_settings.__wrapped__()
    assert "MAX_PAGES: Field required" in str(e.value) and "sk-very-secret-value" not in str(e.value)


def test_config_json_must_exist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERYDOC_CONFIG_FILE", str(tmp_path / "missing.json"))
    with pytest.raises(FileNotFoundError):
        Settings(_env_file=None)


def test_env_folder_follows_everydoc_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERYDOC_ENV_FILE")
    monkeypatch.delenv("EVERYDOC_ENV", raising=False)
    assert env_file() == ROOT / "env" / "dev" / ".env"
    monkeypatch.setenv("EVERYDOC_ENV", "prod")
    assert env_file() == ROOT / "env" / "prod" / ".env"
    monkeypatch.setenv("EVERYDOC_ENV", "demo")
    assert env_file() == ROOT / "env" / "demo" / ".env"
    monkeypatch.setenv("EVERYDOC_ENV", "no-such-env")
    with pytest.raises(ValueError, match="EVERYDOC_ENV"):
        env_file()
    monkeypatch.setenv("EVERYDOC_ENV_FILE", "")  # containers and tests: no file
    assert env_file() is None


def test_env_examples_list_every_secret() -> None:
    """Each env template carries every secret key, so a copied template starts cleanly."""
    examples = sorted((ROOT / "env").glob("*/.env.example"))
    assert len(examples) >= 2
    for example in examples:
        keys = {line.split("=", 1)[0] for line in example.read_text().splitlines() if "=" in line and line[0] != "#"}
        stack_set = {"DATABASE_URL"} if "prod" in str(example) else set()  # docker-compose.prod.yml sets it
        assert {s.upper() for s in SECRETS} - keys - stack_set == set(), example


def test_repo_config_has_no_secrets() -> None:
    raw = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())
    keys = {k for v in raw.values() for k in (v if isinstance(v, dict) else {})} | set(raw)
    assert not {k for k in keys if k.endswith(("_API_KEY", "_TOKEN")) or k == "DATABASE_URL"}
