"""Profile picture: only real PNG/JPEG/WebP under the cap, served back to its owner, removable; /api/me reports it."""

from typing import Any

from backend.api.profile import picture_type

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def test_picture_type_reads_the_bytes_not_the_name() -> None:
    assert picture_type(PNG) == "image/png"
    assert picture_type(JPEG) == "image/jpeg"
    assert picture_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert picture_type(b"<svg onload=alert(1)>") is None  # SVG could carry script: refused
    assert picture_type(b"GIF89a") is None


async def test_upload_serve_replace_and_remove(client: Any) -> None:
    assert (await client.get("/api/me")).json()["avatar"] is None
    r = await client.put("/api/profile/avatar", content=PNG)
    assert r.status_code == 200
    v1 = r.json()["version"]
    assert (await client.get("/api/me")).json()["avatar"] == v1
    got = await client.get("/api/profile/avatar")
    assert got.status_code == 200 and got.content == PNG and got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"

    v2 = (await client.put("/api/profile/avatar", content=JPEG)).json()["version"]
    assert v2 != v1 and (await client.get("/api/profile/avatar")).headers["content-type"] == "image/jpeg"

    assert (await client.delete("/api/profile/avatar")).status_code == 204
    assert (await client.get("/api/profile/avatar")).status_code == 404
    assert (await client.get("/api/me")).json()["avatar"] is None


async def test_bad_pictures_are_refused(client: Any) -> None:
    assert (await client.put("/api/profile/avatar", content=b"<svg/>")).status_code == 415
    assert (await client.put("/api/profile/avatar", content=PNG + b"\x00" * 1_000_001)).status_code == 415
