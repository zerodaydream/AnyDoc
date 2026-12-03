"""Google Drive store against an in-process fake of the Drive v3 endpoints it uses (httpx.MockTransport)."""

import hashlib
import json
import re
from typing import Any

import httpx
import pytest

from backend.core.errors import InvalidFile, NotFound, StorageUnavailable
from backend.storage import gdrive
from backend.storage.gdrive import GoogleDriveStorage


class FakeDrive:
    """Just enough Drive: token refresh, files.list by appProperties, folder create, resumable upload, get, delete."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self.tokens = 0
        self.expire_next = False  # answer the next Drive call with 401 once
        self.drop_next_chunk = False  # pretend the next chunk was only half received (308 with a shorter Range)
        self.fail_next: int | None = None
        self.calls: list[str] = []

    def _new_id(self) -> str:
        return f"f{len(self.files) + len(self.sessions) + 1}"

    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append(f"{req.method} {req.url.path}")
        if url.startswith(gdrive.TOKEN_URL):
            self.tokens += 1
            return httpx.Response(200, json={"access_token": f"t{self.tokens}", "expires_in": 3600})
        if req.headers.get("authorization") != f"Bearer t{self.tokens}":
            return httpx.Response(401)
        if self.expire_next:
            self.expire_next = False
            return httpx.Response(401)
        if self.fail_next is not None:
            code, self.fail_next = self.fail_next, None
            return httpx.Response(code, text="backendError")
        path = req.url.path
        if path.startswith("/session/"):
            return self._chunk(req, path.rsplit("/", 1)[1])
        if path == "/upload/drive/v3/files":
            sid = self._new_id()
            self.sessions[sid] = {
                "meta": json.loads(req.content),
                "data": b"",
                "size": int(req.headers["x-upload-content-length"]),
            }
            return httpx.Response(200, headers={"Location": f"https://upload.test/session/{sid}"})
        if path == "/drive/v3/files" and req.method == "GET":
            return httpx.Response(200, json={"files": [{"id": i} for i in self._query(req.url.params["q"])]})
        if path == "/drive/v3/files" and req.method == "POST":
            fid = self._new_id()
            self.files[fid] = {**json.loads(req.content), "data": b""}
            return httpx.Response(200, json={"id": fid})
        fid = path.rsplit("/", 1)[1]
        if fid not in self.files:
            return httpx.Response(404)
        if req.method == "DELETE":
            del self.files[fid]
            return httpx.Response(204)
        data = self.files[fid]["data"]
        if m := re.fullmatch(r"bytes=(\d+)-(\d*)", req.headers.get("range", "")):
            a, b = int(m[1]), int(m[2] or len(data) - 1)
            return httpx.Response(206, content=data[a : b + 1], headers={"Content-Range": f"bytes {a}-{b}/{len(data)}"})
        return httpx.Response(200, content=data)

    def _chunk(self, req: httpx.Request, sid: str) -> httpx.Response:
        s = self.sessions[sid]
        start, end, total = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", req.headers["content-range"]).groups())  # type: ignore[union-attr]
        assert start == len(s["data"]) and total == s["size"]
        body = req.content
        if end + 1 < total:
            assert len(body) % (256 * 1024) == 0  # Drive's chunk rule
        if self.drop_next_chunk:
            self.drop_next_chunk = False
            body = body[: len(body) // 2]
        s["data"] += body
        if len(s["data"]) < total:
            return httpx.Response(308, headers={"Range": f"bytes=0-{len(s['data']) - 1}"})
        del self.sessions[sid]
        self.files[sid] = {**s["meta"], "data": s["data"]}
        return httpx.Response(200, json={"id": sid})

    def _query(self, q: str) -> list[str]:
        prop = re.search(r"key='(\w+)' and value='(\w+)'", q)
        parent = re.search(r"'(\w+)' in parents", q)
        assert prop and "trashed=false" in q
        return [
            fid
            for fid, f in self.files.items()
            if f.get("appProperties", {}).get(prop[1]) == prop[2] and (not parent or parent[1] in f.get("parents", []))
        ]


@pytest.fixture
def drive() -> FakeDrive:
    return FakeDrive()


@pytest.fixture
def store(drive: FakeDrive) -> GoogleDriveStorage:
    return GoogleDriveStorage("cid", "secret", "refresh", transport=httpx.MockTransport(drive.handler))


async def _chunks(data: bytes, size: int = 65536) -> Any:
    for i in range(0, len(data), size):
        yield data[i : i + size]


async def test_put_stream_creates_folder_uploads_and_dedupes(drive: FakeDrive, store: GoogleDriveStorage) -> None:
    data = b"%PDF-1.7 " + bytes(range(256)) * 1000
    obj = await store.put_stream(_chunks(data), 10 * 2**20)
    assert obj.key == hashlib.sha256(data).hexdigest() and obj.size == len(data)
    folders = [f for f in drive.files.values() if f.get("mimeType") == gdrive.FOLDER_MIME]
    assert len(folders) == 1 and folders[0]["name"] == "EveryDoc"
    stored = [f for f in drive.files.values() if f.get("appProperties", {}).get("anydoc_key") == obj.key]
    assert len(stored) == 1 and stored[0]["data"] == data and stored[0]["name"] == obj.key

    uploads = drive.calls.count("POST /upload/drive/v3/files")
    again = GoogleDriveStorage("cid", "secret", "refresh", transport=httpx.MockTransport(drive.handler))
    assert (await again.put_stream(_chunks(data), 10 * 2**20)).key == obj.key  # fresh process: finds folder + file
    assert drive.calls.count("POST /upload/drive/v3/files") == uploads
    assert len([f for f in drive.files.values() if f.get("mimeType") == gdrive.FOLDER_MIME]) == 1


async def test_large_upload_is_chunked_and_resumes_from_drive_range(
    drive: FakeDrive, store: GoogleDriveStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gdrive, "UPLOAD_CHUNK", 256 * 1024)
    data = bytes(i % 251 for i in range(256 * 1024 * 3 + 1234))
    drive.drop_next_chunk = True
    obj = await store.put_stream(_chunks(data), 10 * 2**20)
    assert drive.files[await store._require_id(obj.key)]["data"] == data
    assert (
        drive.calls.count("PUT /session/" + (await store._require_id(obj.key))) == 4
    )  # resumed mid-chunk at Drive's Range (the fake asserts each start)


async def test_put_stream_limits_happen_before_any_drive_call(drive: FakeDrive, store: GoogleDriveStorage) -> None:
    with pytest.raises(InvalidFile) as e:
        await store.put_stream(_chunks(b"x" * 2000), 1000)
    assert e.value.code == "too_large"
    with pytest.raises(InvalidFile) as e:
        await store.put_stream(_chunks(b""), 1000)
    assert e.value.code == "empty_file"
    assert drive.calls == []


async def test_local_path_range_and_delete(drive: FakeDrive, store: GoogleDriveStorage) -> None:
    data = b"0123456789" * 100
    key = (await store.put_bytes(data)).key
    async with store.local_path(key) as path:
        assert path.read_bytes() == data
    assert not path.exists()  # temp copy is gone

    r = await store.open_range(key, "bytes=10-19")
    assert r.status == 206 and r.headers["Content-Range"] == "bytes 10-19/1000"
    assert b"".join([c async for c in r.body]) == data[10:20]
    whole = await store.open_range(key, "bytes=0-1,5-6")  # multi-range is not passed on
    assert whole.status == 200 and b"".join([c async for c in whole.body]) == data

    assert await store.exists(key)
    await store.delete(key)
    assert not await store.exists(key)
    with pytest.raises(NotFound):
        await store.open_range(key, None)
    await store.delete(key)  # already gone: no error


async def test_expired_token_is_refreshed_once(drive: FakeDrive, store: GoogleDriveStorage) -> None:
    key = (await store.put_bytes(b"hello")).key
    drive.expire_next = True
    async with store.local_path(key) as path:
        assert path.read_bytes() == b"hello"
    drive.expire_next = True
    store._ids.clear()
    assert await store.exists(key)
    assert drive.tokens == 3  # each 401 led to exactly one refresh


async def test_drive_outage_is_retryable(drive: FakeDrive, store: GoogleDriveStorage) -> None:
    await store.put_bytes(b"warm")  # folder + token
    drive.fail_next = 503
    with pytest.raises(StorageUnavailable) as e:
        await store.put_bytes(b"new bytes")
    assert e.value.status_code == 503


async def test_revoked_refresh_token_says_how_to_fix() -> None:
    def deny(req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    s = GoogleDriveStorage("cid", "secret", "bad", transport=httpx.MockTransport(deny))
    with pytest.raises(StorageUnavailable) as e:
        await s.exists("a" * 64)
    assert e.value.code == "storage_auth_failed"


def test_missing_credentials_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "google_refresh_token", "")
    with pytest.raises(StorageUnavailable) as e:
        GoogleDriveStorage.from_settings()
    assert e.value.code == "storage_not_configured"
