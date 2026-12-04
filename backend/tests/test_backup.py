"""Backups: dump names, pruning, the R2 backup store against an in-process S3 fake, run_backup end to end on a local
folder, and a real pg_dump/pg_restore round trip when a pg_dump for the server's version is installed."""

import hashlib
import re
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
import psycopg
import pytest

from backend.backup import service
from backend.backup.store import PREFIX, BackupError, DirStore, Dump, R2BackupStore, dump_name
from backend.core.config import get_settings

AK, SK = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
NOW = datetime(2026, 12, 5, 2, 47, tzinfo=UTC)


def _dumps(env: str, days_ago: list[int]) -> list[Dump]:
    return [Dump(dump_name(env, NOW - timedelta(days=d)), 10) for d in days_ago]


def test_names_are_strict() -> None:
    assert dump_name("production", NOW) == "everydoc-production-20261205T024700Z.dump"
    for bad in ("../x", "Prod", "a/b", ""):
        with pytest.raises(BackupError):
            dump_name(bad, NOW)
    assert Dump(dump_name("production", NOW), 1).taken_at == NOW


def test_prune_keeps_recent_and_the_newest_few_and_other_envs() -> None:
    dumps = _dumps("production", [0, 1, 13, 14, 15, 30]) + _dumps("staging", [40])
    gone = service.to_prune(dumps, "production", NOW, keep_days=14, keep_min=3)
    assert [d.taken_at for d in gone] == [NOW - timedelta(days=15), NOW - timedelta(days=30)]
    # backups failing for weeks: old dumps past keep_days still keep the newest keep_min
    old = _dumps("production", [20, 21, 22, 23])
    assert [d.taken_at for d in service.to_prune(old, "production", NOW, 14, 3)] == [NOW - timedelta(days=23)]


def test_password_stays_off_the_command_line() -> None:
    conninfo, password = service.libpq_target("postgresql+psycopg://u:s3cret@db:5433/app?sslmode=require")
    assert password == "s3cret" and "s3cret" not in conninfo
    assert all(p in conninfo for p in ("host=db", "port=5433", "dbname=app", "user=u", "sslmode=require"))


class FakeS3:
    """PUT (checks the signed SHA-256, refuses overwrites), paged ListObjectsV2, GET, DELETE under one bucket."""

    def __init__(self, page: int = 2) -> None:
        self.objects: dict[str, bytes] = {}
        self.page = page

    def handler(self, req: httpx.Request) -> httpx.Response:
        if not re.match(
            rf"AWS4-HMAC-SHA256 Credential={AK}/\d{{8}}/auto/s3/aws4_request", req.headers["authorization"]
        ):
            return httpx.Response(403)
        assert req.url.host == "acct.r2.cloudflarestorage.com"
        bucket, _, key = req.url.path.strip("/").partition("/")
        assert bucket == "backups-bucket"
        if not key:  # list
            assert req.method == "GET" and req.url.params["list-type"] == "2"
            names = sorted(k for k in self.objects if k.startswith(req.url.params["prefix"]))
            start = int(req.url.params.get("continuation-token", "0"))
            chunk, more = names[start : start + self.page], start + self.page < len(names)
            items = "".join(
                f"<Contents><Key>{escape(k)}</Key><Size>{len(self.objects[k])}</Size></Contents>" for k in chunk
            )
            token = f"<NextContinuationToken>{start + self.page}</NextContinuationToken>" if more else ""
            body = (
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<IsTruncated>{str(more).lower()}</IsTruncated>{items}{token}</ListBucketResult>"
            )
            return httpx.Response(200, content=body.encode())
        if req.method == "PUT":
            data = req.read()
            if hashlib.sha256(data).hexdigest() != req.headers["x-amz-content-sha256"]:
                return httpx.Response(400)
            if key in self.objects:
                return httpx.Response(412)
            self.objects[key] = data
            return httpx.Response(200)
        if req.method == "DELETE":
            self.objects.pop(key, None)
            return httpx.Response(204)
        return httpx.Response(200, content=self.objects[key]) if key in self.objects else httpx.Response(404)


@pytest.fixture
def s3() -> FakeS3:
    return FakeS3()


@pytest.fixture
def r2(s3: FakeS3) -> R2BackupStore:
    return R2BackupStore("acct", "backups-bucket", AK, SK, transport=httpx.MockTransport(s3.handler))


async def test_r2_store_put_list_get_delete(s3: FakeS3, r2: R2BackupStore, tmp_path: Path) -> None:
    src = tmp_path / "x.dump"
    src.write_bytes(b"PGDMP" + bytes(range(256)) * 5000)
    names = [dump_name("production", NOW - timedelta(days=d)) for d in range(5)]
    for n in names:
        await r2.put(src, n)
    s3.objects[PREFIX + "notes.txt"] = b"not a dump"  # foreign objects are never listed or touched
    listed = await r2.dumps()  # 6 objects at 2 per page: pagination followed
    assert [d.name for d in listed] == sorted(names) and all(d.size == src.stat().st_size for d in listed)
    with pytest.raises(BackupError, match="412"):
        await r2.put(src, names[0])  # dumps are never overwritten
    out = tmp_path / "back.dump"
    await r2.get(names[0], out)
    assert out.read_bytes() == src.read_bytes()
    await r2.delete(names[0])
    assert PREFIX + names[0] not in s3.objects and PREFIX + "notes.txt" in s3.objects
    with pytest.raises(BackupError, match="no such backup"):
        await r2.get(names[0], out)


async def test_r2_store_bad_keys_say_so(r2: R2BackupStore) -> None:
    bad = R2BackupStore("acct", "backups-bucket", "WRONG", SK, transport=r2._transport)
    with pytest.raises(BackupError, match="403.*keys"):
        await bad.dumps()


async def test_run_backup_uploads_checks_and_prunes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")  # the log call itself must work (a reserved LogRecord key once broke it)

    async def fake_dump(path: Path, s: object) -> None:
        path.write_bytes(b"PGDMP fake")  # noqa: ASYNC240 - test stub, 10 bytes

    monkeypatch.setattr(service, "dump_to", fake_dump)
    store = DirStore(tmp_path / "dumps")
    env = get_settings().app_env
    old = tmp_path / "old"
    old.write_bytes(b"old")
    for d in (1, 2, 3, 20, 30):  # 20 and 30 days old: past BACKUP_KEEP_DAYS (14), beyond the newest 3
        await store.put(old, dump_name(env, NOW - timedelta(days=d)))
    out = await service.run_backup(now=NOW, store=store)
    assert out["dump"] == dump_name(env, NOW) and out["bytes"] == 10 and out["pruned"] == 2 and out["kept"] == 4
    assert [d.taken_at.day for d in await store.dumps()] == [2, 3, 4, 5]
    assert not list((tmp_path / "dumps").glob(".*"))  # no partial copies left behind
    assert "backup_done" in caplog.text


async def test_failed_dump_uploads_and_prunes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(path: Path, s: object) -> None:
        raise BackupError("pg_dump exited 1: connection refused")

    monkeypatch.setattr(service, "dump_to", broken)
    store = DirStore(tmp_path)
    (tmp_path / "x").write_bytes(b"x")
    await store.put(tmp_path / "x", dump_name("local", NOW - timedelta(days=60)))
    with pytest.raises(BackupError):
        await service.run_backup(now=NOW, store=store)
    assert len(await store.dumps()) == 1


def _server_major(dsn: str) -> int:
    with psycopg.connect(dsn) as c:
        return int(c.info.server_version) // 10000


def _pg_dump_major() -> int:
    exe = shutil.which("pg_dump")
    if not exe:
        return 0
    out = subprocess.run([exe, "--version"], capture_output=True, text=True, check=True).stdout
    return int(re.search(r"(\d+)\.", out).group(1))  # type: ignore[union-attr]


async def test_real_dump_and_restore_round_trip(tmp_path: Path) -> None:
    """A real pg_dump of the test database restored into a fresh one keeps rows, grants and RLS policies."""
    s = get_settings()
    if _pg_dump_major() < _server_major(s.psycopg_dsn):
        pytest.skip("no pg_dump for this server's major version (the container image has one)")
    store = DirStore(tmp_path / "dumps")
    await service.run_backup(now=datetime.now(UTC), store=store)
    name = (await store.dumps())[-1].name
    target_db = f"everydoc_restore_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(s.psycopg_dsn, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{target_db}"')
    target = s.database_url.rsplit("/", 1)[0] + f"/{target_db}"
    try:
        counts = await service.restore(name, target, store=store)
        assert counts["alembic"] and set(service.CHECK_TABLES) <= set(counts)
        with psycopg.connect(target.replace("+psycopg", "")) as c:
            forced = c.execute("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'documents'").fetchone()
            granted = c.execute("SELECT has_table_privilege('everydoc_app', 'documents', 'SELECT')").fetchone()
        assert forced == (True,) and granted == (True,)
        with pytest.raises(BackupError, match="already has the app schema"):
            await service.restore(name, target, store=store)
    finally:
        with psycopg.connect(s.psycopg_dsn, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{target_db}" WITH (FORCE)')
