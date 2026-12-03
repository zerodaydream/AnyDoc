"""In-memory Storage for tests: same contract as the Drive store, no network."""

import hashlib
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from backend.core.errors import NotFound
from backend.storage.base import RangeBody, StoredObject, check_key, spool


class MemoryStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def put_stream(self, chunks: AsyncIterator[bytes], max_bytes: int) -> StoredObject:
        async with spool(chunks, max_bytes) as (path, key, size):
            self.files.setdefault(key, path.read_bytes())
        return StoredObject(key, key, size)

    async def put_bytes(self, data: bytes) -> StoredObject:
        key = hashlib.sha256(data).hexdigest()
        self.files.setdefault(key, data)
        return StoredObject(key, key, len(data))

    async def put_file(self, path: Path) -> StoredObject:
        return await self.put_bytes(path.read_bytes())  # noqa: ASYNC240 - test fake, small files

    def _get(self, key: str) -> bytes:
        if check_key(key) not in self.files:
            raise NotFound("Stored file")
        return self.files[key]

    @asynccontextmanager
    async def local_path(self, key: str) -> AsyncIterator[Path]:
        data = self._get(key)
        fd, name = tempfile.mkstemp(prefix="everydoc-test-")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            yield Path(name)
        finally:
            Path(name).unlink(missing_ok=True)  # noqa: ASYNC240 - test cleanup

    async def open_range(self, key: str, range_header: str | None) -> RangeBody:
        data, status, headers = self._get(key), 200, {"Accept-Ranges": "bytes"}
        if range_header and range_header.startswith("bytes=") and "," not in range_header:
            a, b = range_header[6:].split("-")
            start, end = (len(data) - int(b), len(data) - 1) if not a else (int(a), int(b) if b else len(data) - 1)
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
            data, status = data[start : end + 1], 206
        headers["Content-Length"] = str(len(data))

        async def body() -> AsyncIterator[bytes]:
            yield data

        return RangeBody(status, headers, body())

    async def exists(self, key: str) -> bool:
        return check_key(key) in self.files

    async def delete(self, key: str) -> None:
        self.files.pop(check_key(key), None)
