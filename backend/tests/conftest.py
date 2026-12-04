import json
import os
import tempfile

# Must run before any backend import: settings are cached on first use. Tests read the real config.json with the
# overrides below (offline, single local user, everything optional off), and no env file: secrets are empty.
os.environ["EVERYDOC_ENV_FILE"] = ""

from backend.core.config import _CONFIG_JSON, Settings, flatten_config  # noqa: E402

TEST_CONFIG = {
    "auth_provider": "local",
    "storage_backend": "gdrive",  # tests swap in MemoryStorage; nothing reaches Drive
    "support_email": "",
    "plans_enabled": False,
    "plan_limits": {},
    "free_models": [],
    "large_models": [],
    "enabled_features": {},
    "llm_provider": "fake",
    "llm_answer_model": "gemini-3.8-flash",
    "models_enabled": {},
    "groq_models_enabled": {},
    "web_search_enabled": False,
    "embed_provider": "fake",
    "langsmith_tracing": False,
    "langsmith_endpoint": "",
    "langsmith_agent_id": "",
    "langsmith_agent_environment": "local",
    "trace_content": False,
    "otel_enabled": False,
    "clamd_address": "",
    "client_ip_header": "",
}
SECRETS = sorted(
    set(Settings.model_fields) - set(flatten_config(json.loads(_CONFIG_JSON.read_text()), Settings.model_fields))
)
_cfg = {**flatten_config(json.loads(_CONFIG_JSON.read_text()), Settings.model_fields), **TEST_CONFIG}
_cfg_file = os.path.join(tempfile.mkdtemp(prefix="everydoc-test-config-"), "config.json")
with open(_cfg_file, "w") as f:
    json.dump({k.upper(): v for k, v in _cfg.items()}, f)
os.environ.update(
    {k.upper(): "" for k in SECRETS if k != "database_url"},
    EVERYDOC_CONFIG_FILE=_cfg_file,
    DATABASE_URL=os.environ.get(
        "TEST_DATABASE_URL", "postgresql+psycopg://everydoc:everydoc@localhost:5432/everydoc_test"
    ),
)
for _k in TEST_CONFIG:  # a developer's shell must not leak into tests (env vars beat config.json)
    os.environ.pop(_k.upper(), None)

from collections.abc import AsyncIterator  # noqa: E402

import psycopg  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def memory_storage() -> object:
    """Every test stores files in memory; nothing reaches Google Drive."""
    from backend.storage import set_storage
    from backend.tests.fake_storage import MemoryStorage

    store = MemoryStorage()
    set_storage(store)
    return store


@pytest.fixture(autouse=True)
def handoff_dir(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> None:
    """Upload handoffs go to the test's own folder, never the developer's cache."""
    from backend.storage import base

    monkeypatch.setattr(base, "HANDOFF", tmp_path / "handoff")  # type: ignore[operator]


@pytest.fixture(autouse=True)
def no_reuse(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests stub the readers differently for the same bytes, so an earlier test's index must not be reused."""
    from backend.ingestion import reuse

    async def none(*a: object) -> None:
        return None

    if "reuse" not in request.keywords:
        monkeypatch.setattr(reuse, "find_twin", none)


@pytest.fixture(autouse=True)
def clean_pictures(monkeypatch: pytest.MonkeyPatch) -> None:
    """The NSFW classifier is never downloaded in tests: every picture scores clean unless a test says otherwise."""
    from backend.moderation import classifier

    monkeypatch.setattr(classifier, "scores", lambda samples: [0.0] * len(samples))


@pytest.fixture(scope="session")
def database() -> str:
    """Fresh test database with the app schema. Skips DB tests when Postgres is not running."""
    from backend.core.config import get_settings

    dsn = get_settings().psycopg_dsn
    admin = dsn.rsplit("/", 1)[0] + "/postgres"
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=2) as c:
            c.execute("DROP DATABASE IF EXISTS everydoc_test WITH (FORCE)")
            c.execute("CREATE DATABASE everydoc_test")
    except psycopg.OperationalError:
        pytest.skip("Postgres not running: `docker compose up -d postgres`")
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")
    return dsn


@pytest.fixture
async def client(database: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[object]:
    import httpx

    from backend.api.app import app
    from backend.workers import queue

    enqueued: list[str] = []

    async def fake_enqueue(version_id: object) -> int:
        enqueued.append(str(version_id))
        return len(enqueued)

    async def fake_cancel(job_id: int) -> bool:
        return True

    from backend.security import ratelimit

    await ratelimit.reset()  # every test starts with fresh rate-limit counts
    monkeypatch.setattr(queue, "enqueue_ingest", fake_enqueue)
    monkeypatch.setattr(queue, "cancel", fake_cancel)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        c.enqueued = enqueued  # type: ignore[attr-defined]
        yield c
