"""Profile picture: PUT uploads one (PNG, JPEG or WebP, small), GET serves it, DELETE goes back to the initial."""

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.errors import AppError, NotFound
from backend.core.models import Profile
from backend.core.purge import key_in_use
from backend.security.auth import Principal, get_principal, session_dep
from backend.security.ratelimit import per_user
from backend.storage.base import get_storage

router = APIRouter(prefix="/api/profile", tags=["profile"])
MAX_BYTES = 1_000_000  # the browser resizes to 256 px before sending, so real pictures are ~20-60 KB


class BadPicture(AppError):
    status_code = 415


def picture_type(data: bytes) -> str | None:
    """The image type from its first bytes (never the client's word for it): PNG, JPEG or WebP only."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def _forget(db: AsyncSession, key: str | None) -> None:
    """Delete a replaced picture unless anything else uses the same bytes (storage keys are content hashes)."""
    if key and not await key_in_use(key):
        await get_storage().delete(key)


@router.put("/avatar", dependencies=[Depends(per_user("avatar"))])
async def set_avatar(
    request: Request, p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> dict[str, str]:
    """Saves the request body as the user's picture."""
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise BadPicture("picture_too_large", "That picture is too large. Use one under 1 MB.")
    kind = picture_type(data)
    if kind is None:
        raise BadPicture("picture_type", "Use a PNG, JPEG or WebP picture.")
    stored = await get_storage().put_bytes(data)
    prof = await db.get(Profile, p.owner_id) or Profile(owner_id=p.owner_id)
    old = prof.avatar_key
    prof.avatar_key, prof.avatar_type, prof.updated_at = stored.key, kind, func.now()
    db.add(prof)
    await db.commit()
    if old != stored.key:
        await _forget(db, old)
    return {"version": stored.key[-12:]}


@router.get("/avatar")
async def get_avatar(
    p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)
) -> StreamingResponse:
    """The user's picture (cookie auth, so an <img> can load it)."""
    prof = await db.get(Profile, p.owner_id)
    if prof is None or not prof.avatar_key:
        raise NotFound("Picture")
    r = await get_storage().open_range(prof.avatar_key, None)
    headers = {"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"}
    return StreamingResponse(r.body, media_type=prof.avatar_type or "image/png", headers=headers)


@router.delete("/avatar", status_code=204, dependencies=[Depends(per_user("avatar"))])
async def remove_avatar(p: Principal = Depends(get_principal), db: AsyncSession = Depends(session_dep)) -> Response:
    """Removes the picture; the initial shows again."""
    prof = await db.get(Profile, p.owner_id)
    if prof and prof.avatar_key:
        old, prof.avatar_key, prof.avatar_type = prof.avatar_key, None, None
        await db.commit()
        await _forget(db, old)
    return Response(status_code=204)
