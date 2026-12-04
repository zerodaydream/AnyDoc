"""`python -m backend.backup run | list | restore <name|latest> [--target URL] [--clean]` (docs/runbooks/restore.md)."""

import argparse
import asyncio
import json
import logging
import sys

from backend.backup.service import restore, run_backup
from backend.backup.store import BackupError, store_from_settings
from backend.core.config import get_settings
from backend.core.logging import setup_logging


async def _main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m backend.backup")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="dump now, upload, prune")
    sub.add_parser("list", help="stored dumps, oldest first")
    r = sub.add_parser("restore", help="restore one dump into an empty database (or --clean an existing one)")
    r.add_argument("name", help="a dump name from `list`, or `latest` for this APP_ENV's newest")
    r.add_argument("--target", help="database URL to restore into (default: DATABASE_URL)")
    r.add_argument("--clean", action="store_true", help="drop and replace the app schema already in the target")
    a = p.parse_args(argv)
    s = get_settings()
    store = store_from_settings(s)
    if a.cmd == "run":
        print(json.dumps(await run_backup(store=store)))
    elif a.cmd == "list":
        for d in await store.dumps():
            print(f"{d.name}\t{d.size}")
    else:
        name = a.name
        if name == "latest":
            mine = [d for d in await store.dumps() if d.env == s.app_env]
            if not mine:
                raise BackupError(f"no backups for APP_ENV={s.app_env}")
            name = mine[-1].name
        print(json.dumps({"restored": name, **await restore(name, a.target or s.database_url, a.clean, store)}))
    return 0


def main() -> None:
    setup_logging()
    for h in logging.getLogger().handlers:  # logs to stderr, so stdout carries only the command's answer
        if isinstance(h, logging.StreamHandler):
            h.setStream(sys.stderr)
    try:
        sys.exit(asyncio.run(_main(sys.argv[1:])))
    except BackupError as e:
        print(f"backup: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
