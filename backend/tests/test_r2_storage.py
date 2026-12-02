"""R2 store: SigV4 against fixed vectors, and the store against an in-process fake of the S3 calls it makes."""

import hashlib
import io
import re
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from backend.core.errors import InvalidFile, NotFound, StorageUnavailable
from backend.storage.r2 import EMPTY_SHA256, R2Storage, sign_v4

AK, SK = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
DAY = datetime(2013, 5, 24, tzinfo=UTC)


def test_sigv4_matches_aws_get_object_example() -> None:
    """AWS S3 docs, "Example: GET Object" (examplebucket, Range bytes=0-9, 20130524T000000Z)."""
    url = httpx.URL("https://examplebucket.s3.amazonaws.com/test.txt")
    h = sign_v4("GET", url, {"Range": "bytes=0-9"}, EMPTY_SHA256, AK, SK, DAY, region="us-east-1")
    assert h["Authorization"].endswith("Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")
    assert "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date" in h["Authorization"]


def test_sigv4_put_matches_botocore() -> None:
    """Reference value produced by botocore's S3SigV4Auth for the same R2 PutObject (2026-12-03)."""
    key = hashlib.sha256(b"hello world").hexdigest()
    url = httpx.URL(f"https://acct.r2.cloudflarestorage.com/bucket/{key}")
    headers = {"Content-Length": "11", "Content-Type": "application/octet-stream", "If-None-Match": "*"}
    h = sign_v4("PUT", url, headers, key, AK, SK, DAY)
    assert h["Authorization"].endswith("Signature=05967e6f47ffe1b737c636c33d4daae6d2535d3098bf8e7c00272fabb7617e85")
    assert "/20130524/auto/s3/aws4_request" in h["Authorization"]


class FakeR2:
    """Just enough S3: HEAD, ranged GET, conditional PUT that checks the signed payload hash, DELETE."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.calls: list[str] = []
        self.fail_next: int | None = None

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req.method)
        auth = req.headers.get("authorization", "")
        if not re.match(rf"AWS4-HMAC-SHA256 Credential={AK}/\d{{8}}/auto/s3/aws4_request, SignedHeaders=", auth):
            return httpx.Response(403)
        if self.fail_next is not None:
            code, self.fail_next = self.fail_next, None
            return httpx.Response(code)
        assert req.url.host == "acct.r2.cloudflarestorage.com"
        bucket, key = req.url.path.strip("/").split("/")
        assert bucket == "docs"
        if req.method == "PUT":
            body = req.read()
            if hashlib.sha256(body).hexdigest() != req.headers["x-amz-content-sha256"]:
                return httpx.Response(400, text="XAmzContentSHA256Mismatch")
            if req.headers.get("if-none-match") == "*" and key in self.objects:
                return httpx.Response(412)
            self.objects[key] = body
            return httpx.Response(200)
        if req.method == "DELETE":
            self.objects.pop(key, None)
            return httpx.Response(204)
        if key not in self.objects:
            return httpx.Response(404)
        data = self.objects[key]
        if req.method == "HEAD":
            return httpx.Response(200, headers={"content-length": str(len(data))})
        rng = req.headers.get("range")
        if rng:
            start, end = (int(x) for x in rng.removeprefix("bytes=").split("-"))
            part = data[start : end + 1]
            return httpx.Response(206, content=part, headers={"content-range": f"bytes {start}-{end}/{len(data)}"})
        return httpx.Response(200, content=data)


@pytest.fixture
def r2() -> FakeR2:
    return FakeR2()


@pytest.fixture
def store(r2: FakeR2) -> R2Storage:
    return R2Storage("acct", "docs", AK, SK, transport=httpx.MockTransport(r2.handler))


async def _chunks(data: bytes, size: int = 65536) -> Any:
    for i in range(0, len(data), size):
        yield data[i : i + size]


async def test_put_stream_uploads_once_and_dedupes(r2: FakeR2, store: R2Storage) -> None:
    data = b"%PDF-1.7 " + bytes(range(256)) * 3000
    obj = await store.put_stream(_chunks(data), 10 * 2**20)
    assert obj.key == hashlib.sha256(data).hexdigest() and obj.size == len(data)
    assert r2.objects[obj.key] == data
    r2.calls.clear()
    assert (await store.put_stream(_chunks(data), 10 * 2**20)).key == obj.key
    assert r2.calls == ["HEAD"]  # already stored: no second upload


async def test_put_bytes_and_put_file(r2: FakeR2, store: R2Storage, tmp_path: Any) -> None:
    small = await store.put_bytes(b"<svg/>")
    assert r2.objects[small.key] == b"<svg/>"
    p = tmp_path / "copy.mp4"
    p.write_bytes(b"\x00" * 300_000)
    big = await store.put_file(p)
    assert r2.objects[big.key] == p.read_bytes() and big.size == 300_000


async def test_concurrent_upload_412_counts_as_stored(r2: FakeR2, store: R2Storage) -> None:
    key = hashlib.sha256(b"same").hexdigest()
    r2.objects[key] = b"same"
    await store._upload(key, io.BytesIO(b"same"), 4)  # If-None-Match: * -> 412, not an error


async def test_limits_happen_before_any_call(r2: FakeR2, store: R2Storage) -> None:
    with pytest.raises(InvalidFile) as e:
        await store.put_stream(_chunks(b"x" * 100), 10)
    assert e.value.code == "too_large"
    with pytest.raises(InvalidFile):
        await store.put_stream(_chunks(b""), 10)
    assert r2.calls == []


async def test_local_path_range_exists_and_delete(r2: FakeR2, store: R2Storage) -> None:
    obj = await store.put_bytes(b"0123456789abcdef")
    async with store.local_path(obj.key) as path:
        assert path.read_bytes() == b"0123456789abcdef"
    assert not path.exists()

    rb = await store.open_range(obj.key, "bytes=2-5")
    assert rb.status == 206 and rb.headers["Content-Range"] == "bytes 2-5/16"
    assert b"".join([c async for c in rb.body]) == b"2345"
    rb = await store.open_range(obj.key, "junk")  # bad header: whole file
    assert rb.status == 200 and b"".join([c async for c in rb.body]) == b"0123456789abcdef"

    assert await store.exists(obj.key)
    await store.delete(obj.key)
    assert not await store.exists(obj.key)
    await store.delete(obj.key)  # already gone: fine
    with pytest.raises(NotFound):
        await store.open_range(obj.key, None)


async def test_outage_is_retryable_and_bad_keys_say_so(r2: FakeR2, store: R2Storage) -> None:
    r2.fail_next = 503
    with pytest.raises(StorageUnavailable) as e:
        await store.exists("a" * 64)
    assert e.value.code == "storage_unavailable"
    bad = R2Storage("acct", "docs", "WRONG", SK, transport=httpx.MockTransport(r2.handler))
    with pytest.raises(StorageUnavailable) as e:
        await bad.exists("a" * 64)
    assert e.value.code == "storage_auth_failed"


async def test_invalid_key_never_reaches_r2(r2: FakeR2, store: R2Storage) -> None:
    with pytest.raises(ValueError):
        await store.exists("../other-bucket/x")
    assert r2.calls == []


def test_jurisdiction_endpoint_and_validation() -> None:
    assert R2Storage("acct", "docs", AK, SK, jurisdiction="eu")._base == "https://acct.eu.r2.cloudflarestorage.com/docs"
    with pytest.raises(ValueError):
        R2Storage("acct", "docs", AK, SK, jurisdiction="mars")


def test_missing_settings_say_what_to_set(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core import config

    monkeypatch.setattr(config, "get_settings", lambda: config.Settings(storage_backend="r2"))
    with pytest.raises(StorageUnavailable) as e:
        R2Storage.from_settings()
    assert e.value.code == "storage_not_configured" and "R2_BUCKET" in e.value.message
