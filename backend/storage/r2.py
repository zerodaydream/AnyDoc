"""Cloudflare R2 store (S3 API over httpx, SigV4 signed here). Objects are named by their SHA-256 in one private
bucket; the same hash signs the upload, so R2 rejects corrupted bytes. See D24."""

import asyncio
import hashlib
import hmac
import io
import logging
import os
import re
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, NoReturn
from urllib.parse import quote

import httpx

from backend.core.errors import NotFound, StorageUnavailable
from backend.storage.base import SPOOL_CHUNK, RangeBody, StoredObject, check_key, file_sha256, spool

log = logging.getLogger(__name__)

REGION = "auto"  # R2's S3 region; "us-east-1" and "" alias to it
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
JURISDICTIONS = ("", "eu", "fedramp", "us")
_RANGE = re.compile(r"^bytes=(\d+-\d*|-\d+)$")


def sign_v4(
    method: str,
    url: httpx.URL,
    headers: dict[str, str],
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    now: datetime,
    region: str = REGION,
    service: str = "s3",
) -> dict[str, str]:
    """Headers for an AWS SigV4-signed request (`Authorization`, `x-amz-date`, `x-amz-content-sha256`, `host`)."""
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    signed = {k.lower(): " ".join(v.split()) for k, v in headers.items()}
    signed |= {"host": url.netloc.decode(), "x-amz-date": amz_date, "x-amz-content-sha256": payload_sha256}
    names = sorted(signed)
    query = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(url.params.multi_items()))
    canonical = "\n".join(
        [
            method,
            quote(url.path, safe="/-_.~"),
            query,
            "".join(f"{n}:{signed[n]}\n" for n in names),
            ";".join(names),
            payload_sha256,
        ]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    key = f"AWS4{secret_key}".encode()
    for part in (day, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    auth = f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={';'.join(names)}, Signature={signature}"
    return {**headers, **{n: signed[n] for n in ("host", "x-amz-date", "x-amz-content-sha256")}, "Authorization": auth}


class R2Storage:
    """Content-addressed, immutable files in a private R2 bucket."""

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
        host = (
            f"{account_id}.{jurisdiction}.r2.cloudflarestorage.com"
            if jurisdiction
            else f"{account_id}.r2.cloudflarestorage.com"
        )
        self._base = f"https://{host}/{bucket}"
        self._keys = (access_key_id, secret_access_key)
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @classmethod
    def from_settings(cls) -> "R2Storage":
        from backend.core.config import get_settings

        s = get_settings()
        if not (s.r2_account_id and s.r2_bucket and s.r2_access_key_id and s.r2_secret_access_key):
            raise StorageUnavailable(
                "storage_not_configured",
                "R2 is not configured. Set R2_ACCOUNT_ID, R2_BUCKET, R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY.",
            )
        return cls(s.r2_account_id, s.r2_bucket, s.r2_access_key_id, s.r2_secret_access_key, s.r2_jurisdiction)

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
        r = await self._get(key, None)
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
        """Stream the file, or one byte range of it (pdf.js range requests), straight from R2."""
        rng = range_header.strip() if range_header and _RANGE.match(range_header.strip()) else None
        r = await self._get(key, rng)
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
        r = await self._send("HEAD", key)
        if r.status_code == 200:
            return True
        if r.status_code == 404:
            return False
        self._fail(r)

    async def delete(self, key: str) -> None:
        """Remove a stored file. Only for deletion, and only once no version references the key."""
        r = await self._send("DELETE", key)
        if r.status_code not in (204, 200, 404):
            self._fail(r)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # --- S3 calls ---

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0), transport=self._transport)
        return self._client

    def _request(
        self,
        method: str,
        key: str,
        headers: dict[str, str] | None = None,
        payload_sha256: str = EMPTY_SHA256,
        **kw: object,
    ) -> httpx.Request:
        url = httpx.URL(f"{self._base}/{check_key(key)}")
        signed = sign_v4(method, url, headers or {}, payload_sha256, *self._keys, datetime.now(UTC))
        return self._http().build_request(method, url, headers=signed, **kw)  # type: ignore[arg-type]

    async def _send(self, method: str, key: str, headers: dict[str, str] | None = None) -> httpx.Response:
        try:
            return await self._http().send(self._request(method, key, headers))
        except httpx.HTTPError as e:
            raise StorageUnavailable() from e

    async def _get(self, key: str, rng: str | None) -> httpx.Response:
        req = self._request("GET", key, {"Range": rng} if rng else None)
        try:
            r = await self._http().send(req, stream=True)
        except httpx.HTTPError as e:
            raise StorageUnavailable() from e
        if r.status_code >= 400 and r.status_code != 416:
            await r.aread()
            await r.aclose()
            if r.status_code == 404:
                raise NotFound("Stored file")
            self._fail(r)
        return r

    async def _upload(self, key: str, f: BinaryIO, size: int) -> None:
        """One streamed PutObject (R2 takes up to 5 GiB per request), signed with the content's SHA-256."""

        async def chunks() -> AsyncIterator[bytes]:
            while chunk := f.read(SPOOL_CHUNK):
                yield chunk

        headers = {"Content-Length": str(size), "Content-Type": "application/octet-stream", "If-None-Match": "*"}
        req = self._request("PUT", key, headers, payload_sha256=key, content=chunks())
        try:
            r = await self._http().send(req)
        except httpx.HTTPError as e:
            raise StorageUnavailable() from e
        if r.status_code not in (200, 412):  # 412: a concurrent upload of the same bytes won; the object is there
            self._fail(r)

    @staticmethod
    def _fail(r: httpx.Response) -> NoReturn:
        log.warning("r2_request_failed", extra={"status": r.status_code})
        if r.status_code in (401, 403):
            raise StorageUnavailable(
                "storage_auth_failed", "R2 refused the credentials. Check R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY."
            )
        raise StorageUnavailable()
