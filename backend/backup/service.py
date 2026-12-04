"""Daily database backup (pg_dump custom format, uploaded, then old dumps pruned) and restore into an empty or
cleaned database. Dumps go through a private temp folder on disk, never memory. Logs carry names, sizes and counts."""

import asyncio
import logging
import os
import shutil
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from backend.backup.store import BackupError, BackupStore, Dump, dump_name, store_from_settings
from backend.core.config import Settings, get_settings
from backend.core.db import APP_ROLE

log = logging.getLogger(__name__)

# Counted after a restore to show it holds data (counts only, read in the system scope that RLS allows).
CHECK_TABLES = ("users", "documents", "document_versions", "chunks", "messages")


def libpq_target(dsn: str) -> tuple[str, str]:
    """(conninfo without the password, the password): the password goes to tools as PGPASSWORD, not on argv."""
    params = conninfo_to_dict(dsn.replace("postgresql+psycopg://", "postgresql://", 1))
    password = str(params.pop("password", "") or "")
    return make_conninfo(**{k: str(v) for k, v in params.items()}), password


def _env(password: str) -> dict[str, str]:
    return {**os.environ, "PGPASSWORD": password} if password else dict(os.environ)


def _tool(configured: str, name: str) -> str:
    path = configured or shutil.which(name)
    if not path:
        raise BackupError(f"{name} not found; install postgresql-client or set {name.upper()}_PATH")
    return path


async def _run(args: list[str], env: dict[str, str], limit_s: int, step: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        *args, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        _, err = await asyncio.wait_for(proc.communicate(), limit_s)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise BackupError(f"{step} timed out after {limit_s} s") from None
    if proc.returncode != 0:
        # pg_dump/pg_restore errors name objects and settings, not row data; keep the last line for the operator.
        tail = err.decode(errors="replace").strip().splitlines()[-1:] or [""]
        raise BackupError(f"{step} exited {proc.returncode}: {tail[0][:300]}")


async def dump_to(path: Path, s: Settings) -> None:
    """pg_dump in custom format (compressed, restorable table by table). Runs as the login role: a superuser or the
    owner reads every row; RLS-forced tables make a role without BYPASSRLS fail loudly rather than dump partially."""
    conninfo, password = libpq_target(s.database_url)
    args = [_tool(s.pg_dump_path, "pg_dump"), "--format=custom", "--no-password", f"--file={path}", conninfo]
    await _run(args, _env(password), s.backup_timeout_s, "pg_dump")


def to_prune(dumps: list[Dump], env: str, now: datetime, keep_days: int, keep_min: int) -> list[Dump]:
    """This environment's dumps past keep_days, except the newest keep_min, which always stay."""
    mine = sorted((d for d in dumps if d.env == env), key=lambda d: d.name, reverse=True)
    cutoff = now - timedelta(days=keep_days)
    return [d for d in mine[keep_min:] if d.taken_at < cutoff]


async def run_backup(now: datetime | None = None, store: BackupStore | None = None) -> dict[str, object]:
    """Dump, upload, check it is listed with the right size, then prune. Pruning runs only after a good upload."""
    s = get_settings()
    now = now or datetime.now(UTC)
    store = store or store_from_settings(s)
    name = dump_name(s.app_env, now)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="everydoc-backup-") as tmp:
        path = Path(tmp) / name
        await dump_to(path, s)
        size = path.stat().st_size
        await store.put(path, name)
    dumps = await store.dumps()
    if Dump(name, size) not in dumps:
        raise BackupError("uploaded dump is missing or has the wrong size")
    pruned = to_prune(dumps, s.app_env, now, s.backup_keep_days, s.backup_keep_min)
    for d in pruned:
        await store.delete(d.name)
    out: dict[str, object] = {
        "dump": name, "bytes": size, "seconds": round(time.monotonic() - started, 1), "pruned": len(pruned),
        "kept": len([d for d in dumps if d.env == s.app_env]) - len(pruned),
    }  # fmt: skip
    log.info("backup_done", extra=out)
    return out


async def _prepare_target(conninfo: str, clean: bool) -> None:
    """The RLS role must exist before its grants are restored (roles are cluster-wide, not in a dump). An existing
    app schema is only replaced when asked."""
    async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True) as conn:
        has_schema = (await (await conn.execute("SELECT to_regclass('alembic_version')")).fetchone() or [None])[0]
        if has_schema and not clean:
            raise BackupError("target database already has the app schema; restore into an empty one or pass --clean")
        await conn.execute(f"""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                    CREATE ROLE {APP_ROLE} NOLOGIN NOBYPASSRLS;
                END IF;
            END $$""")
        await conn.execute(f"GRANT {APP_ROLE} TO CURRENT_USER")


async def _counts(conninfo: str) -> dict[str, object]:
    async with await psycopg.AsyncConnection.connect(conninfo) as conn:
        await conn.execute("SELECT set_config('everydoc.scope', 'system', true)")
        version = (await (await conn.execute("SELECT version_num FROM alembic_version")).fetchone() or ["?"])[0]
        out: dict[str, object] = {"alembic": version}
        for table in CHECK_TABLES:
            row = await (await conn.execute(f"SELECT count(*) FROM {table}")).fetchone()  # noqa: S608 - fixed names
            out[table] = int(row[0]) if row else 0
    log.info("restore_counts", extra=out)
    return out


async def restore(
    name: str, target_url: str, clean: bool = False, store: BackupStore | None = None
) -> dict[str, object]:
    """Download one dump and pg_restore it in a single transaction (all or nothing), then count rows."""
    s = get_settings()
    store = store or store_from_settings(s)
    conninfo, password = libpq_target(target_url)
    full = make_conninfo(conninfo, password=password) if password else conninfo
    await _prepare_target(full, clean)
    with tempfile.TemporaryDirectory(prefix="everydoc-restore-") as tmp:
        path = Path(tmp) / name
        await store.get(name, path)
        args = [_tool(s.pg_restore_path, "pg_restore"), "--no-owner", "--exit-on-error", "--single-transaction"]
        args += ["--clean", "--if-exists"] if clean else []
        await _run(
            [*args, "--no-password", f"--dbname={conninfo}", str(path)],
            _env(password),
            s.backup_timeout_s,
            "pg_restore",
        )
    log.info("restore_done", extra={"dump": name, "clean": clean})
    return await _counts(full)
