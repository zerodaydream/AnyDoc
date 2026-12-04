"""Storage boundary: content-addressed, immutable files keyed by SHA-256. Backends: Google Drive, Cloudflare R2."""

import hashlib
import os
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from backend.core.errors import InvalidFile

SPOOL_CHUNK = 1 << 20
# Uploads kept for the worker on the same disk (docker-compose shares this folder), so it needn't fetch them back.
HANDOFF = Path.home() / ".cache" / "everydoc" / "handoff"
HANDOFF_TTL_S = 3600  # copies no worker took within this are deleted
STALE_S = 86_400  # dot files (an upload being written, a copy being read) outlive any upload or read


@dataclass(frozen=True, slots=True)
class StoredObject:
    key: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class RangeBody:
    """A stored file (or byte range of it) streamed back: status 200 or 206, headers to pass to the client."""

    status: int
    headers: dict[str, str]
    body: AsyncIterator[bytes]


class Storage(Protocol):
    async def put_stream(self, chunks: AsyncIterator[bytes], max_bytes: int) -> StoredObject: ...
    async def put_bytes(self, data: bytes) -> StoredObject: ...
    async def put_file(self, path: Path) -> StoredObject: ...
    def local_path(self, key: str) -> AbstractAsyncContextManager[Path]: ...
    async def open_range(self, key: str, range_header: str | None) -> RangeBody: ...
    async def exists(self, key: str) -> bool: ...
    async def delete(self, key: str) -> None: ...


def check_key(key: str) -> str:
    if len(key) != 64 or not all(c in "0123456789abcdef" for c in key):
        raise ValueError("invalid storage key")
    return key


@asynccontextmanager
async def spool(chunks: AsyncIterator[bytes], max_bytes: int) -> AsyncIterator[tuple[Path, str, int]]:
    """Write an upload to a private temp file while hashing it; yields (path, sha256, size). Once the body exits
    cleanly (stored), the file is handed off to the worker; otherwise it is deleted."""
    digest, size = hashlib.sha256(), 0
    HANDOFF.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=".up-", dir=HANDOFF)  # same folder: the handoff is a rename
    path = Path(name)
    try:
        # shortcut: sync writes of small chunks; move to a thread if uploads get large/slow.
        with os.fdopen(fd, "wb") as f:
            async for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise InvalidFile("too_large", f"File is larger than {max_bytes // 2**20} MB.")
                digest.update(chunk)
                f.write(chunk)
        if size == 0:
            raise InvalidFile("empty_file", "The file is empty.")
        yield path, digest.hexdigest(), size
        _sweep()
        os.replace(path, HANDOFF / digest.hexdigest())
    finally:
        path.unlink(missing_ok=True)  # noqa: ASYNC240 - cleanup path, tiny syscall


def _sweep() -> None:
    """Delete handed-off copies no worker took, and dot files a crash left behind."""
    now = time.time()
    for f in HANDOFF.iterdir():
        try:
            if f.stat().st_mtime < now - (STALE_S if f.name.startswith(".") else HANDOFF_TTL_S):
                f.unlink()
        except FileNotFoundError:
            pass  # taken meanwhile


@asynccontextmanager
async def read_upload(key: str) -> AsyncIterator[Path]:
    """An upload as a local file: the API's handed-off copy when this disk has it (used once, then deleted), else
    downloaded from storage."""
    claim = HANDOFF / f".{check_key(key)}.{os.getpid()}.{time.monotonic_ns()}"
    try:
        (HANDOFF / key).rename(claim)  # atomic: one reader takes it
        os.utime(claim)  # a fresh claim is never swept while it is read
    except FileNotFoundError:
        async with get_storage().local_path(key) as path:
            yield path
        return
    try:
        yield claim
    finally:
        claim.unlink(missing_ok=True)  # noqa: ASYNC240 - cleanup path, tiny syscall


def file_sha256(path: Path) -> tuple[str, int]:
    """SHA-256 and size of a file read in pieces (a derived file can be hundreds of MB)."""
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as f:
        while chunk := f.read(SPOOL_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


_storage: Storage | None = None


def get_storage() -> Storage:
    global _storage
    if _storage is None:
        from backend.core.config import get_settings

        backend = get_settings().storage_backend
        if backend == "r2":
            from backend.storage.r2 import R2Storage

            _storage = R2Storage.from_settings()
        elif backend == "gdrive":
            from backend.storage.gdrive import GoogleDriveStorage

            _storage = GoogleDriveStorage.from_settings()
        else:
            raise ValueError(f"STORAGE_BACKEND must be 'gdrive' or 'r2', not {backend!r}")
    return _storage


def set_storage(storage: Storage | None) -> None:
    """Swap the process-wide store (tests use an in-memory fake)."""
    global _storage
    _storage = storage
