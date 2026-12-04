from collections.abc import AsyncIterator

from backend.storage import base, get_storage


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def test_an_upload_is_handed_to_one_reader_then_read_from_storage() -> None:
    stored = await get_storage().put_stream(_chunks(b"same machine"), 1024)
    assert (base.HANDOFF / stored.key).is_file()
    async with base.read_upload(stored.key) as path:
        assert path.parent == base.HANDOFF and path.read_bytes() == b"same machine"
    assert not any(base.HANDOFF.iterdir())  # used once, then gone
    async with base.read_upload(stored.key) as path:  # no copy left: fetched from storage
        assert path.parent != base.HANDOFF and path.read_bytes() == b"same machine"
