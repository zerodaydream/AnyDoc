import os

# Must run before any backend import: settings are cached on first use.
os.environ.update(
    EVERYDOC_ENV_FILE="",
    EVERYDOC_CONFIG_FILE="",
    DATABASE_URL=os.environ.get(
        "TEST_DATABASE_URL", "postgresql+psycopg://everydoc:everydoc@localhost:5432/everydoc_test"
    ),
    LLM_PROVIDER="fake",
    GEMINI_API_KEY="",
    EMBED_PROVIDER="fake",
    LANGSMITH_TRACING="false",
)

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
