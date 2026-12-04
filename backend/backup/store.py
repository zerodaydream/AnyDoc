"""Where database dumps live: a private R2 bucket of their own (S3 API, SigV4 from storage/r2.py), or a local folder
for dev and tests. Dumps are named `everydoc-<env>-<UTC time>.dump`; nothing else is read or deleted."""

import asyncio
import re
import shutil
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx

from backend.core.config import Settings
from backend.storage.base import SPOOL_CHUNK, file_sha256
from backend.storage.r2 import EMPTY_SHA256, JURISDICTIONS, sign_v4

NAME = re.compile(r"^everydoc-([a-z0-9-]{1,40})-(\d{8}T\d{6}Z)\.dump$")
PREFIX = "backups/"
MAX_PUT = 5 * 1024**3  # R2 takes up to 5 GiB in one PutObject; bigger dumps would need a multipart upload
_S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"


class BackupError(Exception):
    """A backup or restore step failed; the message names the step, never document content."""


@dataclass(frozen=True)
class Dump:
    name: str
    size: int

    @property
    def env(self) -> str:
        return check_name(self.name).group(1)

    @property
    def taken_at(self) -> datetime:
        return datetime.strptime(check_name(self.name).group(2), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def check_name(name: str) -> re.Match[str]:
    m = NAME.match(name)
    if not m:
        raise BackupError("not a backup name")
    return m


def dump_name(env: str, now: datetime) -> str:
    return check_name(f"everydoc-{env}-{now.strftime('%Y%m%dT%H%M%SZ')}.dump").string


class BackupStore(Protocol):
    async def put(self, path: Path, name: str) -> None: ...
    async def dumps(self) -> list[Dump]: ...
    async def get(self, name: str, dest: Path) -> None: ...
    async def delete(self, name: str) -> None: ...


class DirStore:
    """Dumps in a local folder. A copy on the database's own disk is no backup: dev and tests only."""

    def __init__(self, root: Path) -> None:
        self.root = root

    async def put(self, path: Path, name: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        part = self.root / f".{check_name(name).string}.part"
        await asyncio.to_thread(shutil.copyfile, path, part)
        part.replace(self.root / name)  # a half-copied dump never carries a backup name

    async def dumps(self) -> list[Dump]:
        if not self.root.is_dir():
            return []
        return sorted(
            (Dump(p.name, p.stat().st_size) for p in self.root.iterdir() if NAME.match(p.name)), key=lambda d: d.name
        )

    async def get(self, name: str, dest: Path) -> None:
        src = self.root / check_name(name).string
        if not src.is_file():
            raise BackupError("no such backup")
        await asyncio.to_thread(shutil.copyfile, src, dest)

    async def delete(self, name: str) -> None:
        (self.root / check_name(name).string).unlink(missing_ok=True)


class R2BackupStore:
    """Dumps under `backups/` in a private R2 bucket. Each upload is signed with its SHA-256: R2 refuses bad bytes."""

    def __init__(
        self,
        account_id: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        jurisdiction: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if jurisdiction not in JURISDICTIONS:
            raise ValueError(f"R2_JURISDICTION must be one of {JURISDICTIONS}")
        sub = f".{jurisdiction}" if jurisdiction else ""
        self._base = f"https://{account_id}{sub}.r2.cloudflarestorage.com/{bucket}"
        self._keys = (access_key_id, secret_access_key)
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0), transport=self._transport)

    def _signed(self, method: str, url: httpx.URL, headers: dict[str, str], sha: str = EMPTY_SHA256) -> dict[str, str]:
        return sign_v4(method, url, headers, sha, *self._keys, datetime.now(UTC))

    def _url(self, name: str) -> httpx.URL:
        return httpx.URL(f"{self._base}/{PREFIX}{check_name(name).string}")

    @staticmethod
    def _check(r: httpx.Response, step: str, ok: tuple[int, ...] = (200,)) -> None:
        if r.status_code not in ok:
            hint = " (check the BACKUP_R2_* or R2_* keys)" if r.status_code in (401, 403) else ""
            raise BackupError(f"R2 {step} failed with HTTP {r.status_code}{hint}")

    async def put(self, path: Path, name: str) -> None:
        sha, size = await asyncio.to_thread(file_sha256, path)
        if size > MAX_PUT:
            raise BackupError(f"dump is {size >> 20} MiB, over R2's 5 GiB single upload")
        url = self._url(name)

        async def chunks() -> AsyncIterator[bytes]:
            with path.open("rb") as f:
                while chunk := f.read(SPOOL_CHUNK):
                    yield chunk

        headers = {"Content-Length": str(size), "Content-Type": "application/octet-stream", "If-None-Match": "*"}
        async with self._client() as c:
            r = await c.put(url, headers=self._signed("PUT", url, headers, sha), content=chunks())
        self._check(r, "upload")

    async def dumps(self) -> list[Dump]:
        out: list[Dump] = []
        token = ""
        async with self._client() as c:
            while True:
                params = {"list-type": "2", "prefix": PREFIX} | ({"continuation-token": token} if token else {})
                url = httpx.URL(self._base, params=params)
                r = await c.get(url, headers=self._signed("GET", url, {}))
                self._check(r, "list")
                root = ET.fromstring(r.content)  # noqa: S314 - R2's own TLS response, never user content
                for item in root.iter(f"{_S3}Contents"):
                    name = (item.findtext(f"{_S3}Key") or "").removeprefix(PREFIX)
                    if NAME.match(name):
                        out.append(Dump(name, int(item.findtext(f"{_S3}Size") or 0)))
                token = root.findtext(f"{_S3}NextContinuationToken") or ""
                if root.findtext(f"{_S3}IsTruncated") != "true" or not token:
                    return sorted(out, key=lambda d: d.name)

    async def get(self, name: str, dest: Path) -> None:
        url = self._url(name)
        async with self._client() as c, c.stream("GET", url, headers=self._signed("GET", url, {})) as r:
            if r.status_code == 404:
                raise BackupError("no such backup")
            self._check(r, "download")
            with dest.open("wb") as f:
                async for chunk in r.aiter_bytes(SPOOL_CHUNK):
                    f.write(chunk)

    async def delete(self, name: str) -> None:
        url = self._url(name)
        async with self._client() as c:
            r = await c.delete(url, headers=self._signed("DELETE", url, {}))
        self._check(r, "delete", (200, 204, 404))


def store_from_settings(s: Settings) -> BackupStore:
    """BACKUP_DIR wins (dev, tests); otherwise the R2 backup bucket."""
    if s.backup_dir:
        return DirStore(Path(s.backup_dir))
    key_id = s.backup_r2_access_key_id or s.r2_access_key_id
    secret = s.backup_r2_secret_access_key or s.r2_secret_access_key
    if not (s.r2_account_id and s.backup_r2_bucket and key_id and secret):
        raise BackupError("backups need R2_ACCOUNT_ID, BACKUP_R2_BUCKET and R2 keys (or BACKUP_DIR for dev)")
    return R2BackupStore(s.r2_account_id, s.backup_r2_bucket, key_id, secret, s.r2_jurisdiction)
