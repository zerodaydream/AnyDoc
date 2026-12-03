"""Google Drive store (Drive API v3 over httpx, OAuth `drive.file` scope). Files sit in one app folder, are named by
their SHA-256 and found by the `anydoc_key` app property (old brand name, kept: stored on existing files).
See ADR-0011."""

import asyncio
import hashlib
import io
import logging
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, BinaryIO, NoReturn

import httpx

from backend.core.errors import NotFound, StorageUnavailable
from backend.storage.base import SPOOL_CHUNK, RangeBody, StoredObject, check_key, file_sha256, spool

log = logging.getLogger(__name__)

DRIVE_URL = "https://www.googleapis.com/drive/v3/files"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - endpoint, not a secret
SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER_MIME = "application/vnd.google-apps.folder"
UPLOAD_CHUNK = 32 * 256 * 1024  # 8 MiB; Drive wants multiples of 256 KiB except the last chunk
_RANGE = re.compile(r"^bytes=(\d+-\d*|-\d+)$")


class GoogleDriveStorage:
    """Content-addressed, immutable files in the user's Google Drive."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        folder_name: str = "EveryDoc",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._creds = {"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token}
        self._folder_name = folder_name
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._token, self._token_until = "", 0.0
        self._folder_id: str | None = None
        self._ids: dict[str, str] = {}

    @classmethod
    def from_settings(cls) -> "GoogleDriveStorage":
        from backend.core.config import get_settings

        s = get_settings()
        if not (s.google_client_id and s.google_client_secret and s.google_refresh_token):
            raise StorageUnavailable(
                "storage_not_configured",
                "Google Drive is not connected. Set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and GOOGLE_REFRESH_TOKEN.",
            )
        return cls(s.google_client_id, s.google_client_secret, s.google_refresh_token, s.gdrive_folder_name)

    # --- Storage protocol ---

    async def put_stream(self, chunks: AsyncIterator[bytes], max_bytes: int) -> StoredObject:
        async with spool(chunks, max_bytes) as (path, key, size):
            if not await self.exists(key):  # same bytes already stored: originals are immutable, keep the first copy
                with path.open("rb") as f:
                    await self._upload(key, f, size)
        return StoredObject(key, key, size)

    async def put_bytes(self, data: bytes) -> StoredObject:
        """Store a small derived file (a viewer rendition), content-addressed and immutable like originals."""
        key = hashlib.sha256(data).hexdigest()
        if not await self.exists(key):
            await self._upload(key, io.BytesIO(data), len(data))
        return StoredObject(key, key, len(data))

    async def put_file(self, path: Path) -> StoredObject:
        """Store a large derived file (a video's playback copy) from disk, without reading it into memory."""
        key, size = await asyncio.to_thread(file_sha256, path)
        if not await self.exists(key):
            with path.open("rb") as f:
                await self._upload(key, f, size)
        return StoredObject(key, key, size)

    @asynccontextmanager
    async def local_path(self, key: str) -> AsyncIterator[Path]:
        """Download to a private temp file for parsers that need a path; the file is deleted on exit."""
        r = await self._download(await self._require_id(key), None)
        fd, name = tempfile.mkstemp(prefix="everydoc-dl-")
        path = Path(name)
        try:
            with os.fdopen(fd, "wb") as f:
                async for chunk in r.aiter_bytes(SPOOL_CHUNK):
                    f.write(chunk)
            await r.aclose()
            yield path
        finally:
            await r.aclose()
            path.unlink(missing_ok=True)  # noqa: ASYNC240 - cleanup path, tiny syscall

    async def open_range(self, key: str, range_header: str | None) -> RangeBody:
        """Stream the file, or one byte range of it (pdf.js range requests), straight from Drive."""
        rng = range_header if range_header and _RANGE.match(range_header.strip()) else None
        r = await self._download(await self._require_id(key), rng)
        headers = {"Accept-Ranges": "bytes"}
        if "content-encoding" not in r.headers:
            headers.update({k.title(): r.headers[k] for k in ("content-length", "content-range") if k in r.headers})

        async def body() -> AsyncIterator[bytes]:
            try:
                async for chunk in r.aiter_bytes(SPOOL_CHUNK):
                    yield chunk
            finally:
                await r.aclose()

        return RangeBody(r.status_code if r.status_code in (200, 206, 416) else 200, headers, body())

    async def exists(self, key: str) -> bool:
        return await self._file_id(key) is not None

    async def delete(self, key: str) -> None:
        """Remove a stored file (every copy). Only for deletion, and only once no version references the key."""
        self._ids.pop(check_key(key), None)
        for fid in await self._find(self._key_query(key, await self._folder())):
            r = await self._request("DELETE", f"{DRIVE_URL}/{fid}")
            if r.status_code not in (204, 404):
                self._fail(r)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # --- Drive calls ---

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0), transport=self._transport)
        return self._client

    async def _access_token(self) -> str:
        if self._token and time.monotonic() < self._token_until:
            return self._token
        try:
            r = await self._http().post(TOKEN_URL, data={**self._creds, "grant_type": "refresh_token"})
        except httpx.HTTPError as e:
            raise StorageUnavailable() from e
        if r.status_code != 200:
            log.warning("gdrive_token_failed", extra={"status": r.status_code})
            if r.status_code in (400, 401):
                raise StorageUnavailable(
                    "storage_auth_failed",
                    "Google Drive access expired or was revoked. Run `uv run python -m scripts.gdrive_auth` again.",
                )
            raise StorageUnavailable()
        body = r.json()
        self._token = str(body["access_token"])
        self._token_until = time.monotonic() + int(body.get("expires_in", 3600)) - 60
        return self._token

    async def _request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        """One Drive call; a stale token is refreshed once, rate limits and 5xx become StorageUnavailable."""
        extra = kw.pop("headers", {})
        for attempt in (0, 1):
            headers = {**extra, "Authorization": f"Bearer {await self._access_token()}"}
            try:
                r = await self._http().request(method, url, headers=headers, **kw)
            except httpx.HTTPError as e:
                raise StorageUnavailable() from e
            if r.status_code == 401 and attempt == 0:
                self._token = ""
                continue
            if r.status_code == 429 or r.status_code >= 500 or (r.status_code == 403 and "ateLimit" in r.text):
                self._fail(r)
            return r
        self._fail(r)

    async def _download(self, file_id: str, rng: str | None) -> httpx.Response:
        headers = {"Accept-Encoding": "identity", **({"Range": rng} if rng else {})}
        for attempt in (0, 1):
            headers["Authorization"] = f"Bearer {await self._access_token()}"
            req = self._http().build_request("GET", f"{DRIVE_URL}/{file_id}", params={"alt": "media"}, headers=headers)
            try:
                r = await self._http().send(req, stream=True)
            except httpx.HTTPError as e:
                raise StorageUnavailable() from e
            if r.status_code == 401 and attempt == 0:
                await r.aclose()
                self._token = ""
                continue
            if r.status_code >= 400 and r.status_code != 416:
                await r.aread()
                await r.aclose()
                if r.status_code == 404:
                    raise NotFound("Stored file")
                self._fail(r)
            return r
        raise StorageUnavailable()

    def _fail(self, r: httpx.Response) -> NoReturn:
        log.warning("gdrive_request_failed", extra={"status": r.status_code})
        if "storageQuotaExceeded" in r.text:
            raise StorageUnavailable("storage_full", "Google Drive is full. Free some space and try again.")
        raise StorageUnavailable()

    async def _find(self, q: str) -> list[str]:
        r = await self._request("GET", DRIVE_URL, params={"q": q, "fields": "files(id)", "spaces": "drive"})
        if r.status_code != 200:
            self._fail(r)
        return [f["id"] for f in r.json().get("files", [])]

    async def _folder(self) -> str:
        if self._folder_id is None:
            q = f"mimeType='{FOLDER_MIME}' and appProperties has {{ key='anydoc_root' and value='1' }}"
            q += " and trashed=false"
            found = await self._find(q)
            if found:
                self._folder_id = found[0]
            else:
                meta = {"name": self._folder_name, "mimeType": FOLDER_MIME, "appProperties": {"anydoc_root": "1"}}
                r = await self._request("POST", DRIVE_URL, params={"fields": "id"}, json=meta)
                if r.status_code != 200:
                    self._fail(r)
                self._folder_id = str(r.json()["id"])
        return self._folder_id

    @staticmethod
    def _key_query(key: str, folder: str) -> str:
        return f"'{folder}' in parents and appProperties has {{ key='anydoc_key' and value='{key}' }} and trashed=false"

    async def _file_id(self, key: str) -> str | None:
        if check_key(key) not in self._ids:
            found = await self._find(self._key_query(key, await self._folder()))
            if not found:
                return None
            self._ids[key] = found[0]
        return self._ids[key]

    async def _require_id(self, key: str) -> str:
        fid = await self._file_id(key)
        if fid is None:
            raise NotFound("Stored file")
        return fid

    async def _upload(self, key: str, f: BinaryIO, size: int) -> None:
        """Resumable upload in 8 MiB chunks; on 308 the next chunk starts where Drive's Range header says."""
        meta = {"name": key, "parents": [await self._folder()], "appProperties": {"anydoc_key": key}}
        r = await self._request(
            "POST",
            UPLOAD_URL,
            params={"uploadType": "resumable", "fields": "id"},
            json=meta,
            headers={"X-Upload-Content-Type": "application/octet-stream", "X-Upload-Content-Length": str(size)},
        )
        if r.status_code != 200 or "location" not in r.headers:
            self._fail(r)
        session, offset = r.headers["location"], 0
        for _ in range(size // UPLOAD_CHUNK + 8):
            f.seek(offset)
            chunk = f.read(UPLOAD_CHUNK)
            r = await self._request(
                "PUT",
                session,
                content=chunk,
                headers={"Content-Range": f"bytes {offset}-{offset + len(chunk) - 1}/{size}"},
            )
            if r.status_code in (200, 201):
                self._ids[key] = str(r.json()["id"])
                return
            if r.status_code != 308:
                self._fail(r)
            received = r.headers.get("range")  # "bytes=0-8388607"; absent = nothing received yet
            offset = int(received.rsplit("-", 1)[1]) + 1 if received else 0
        raise StorageUnavailable()
