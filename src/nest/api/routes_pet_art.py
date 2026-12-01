"""在 app 里画桌宠: 「形象 → 桌宠」 in the chat page (nest.core.pet_art)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from nest.api.auth import require_token
from nest.core.pet_art import EXTRA_MAX, LABEL_MAX, PICTURE_MAX, ArtError, PetArtKeeper

router = APIRouter(prefix="/api/pet-art", dependencies=[Depends(require_token)])


class NewArt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bot_id: str
    rendering: Literal["pixel", "smooth"] = "pixel"
    label: Annotated[str, Field(max_length=LABEL_MAX * 2)] = ""
    extra: Annotated[str, Field(max_length=EXTRA_MAX * 2)] = ""


class ArtPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Annotated[str, Field(max_length=LABEL_MAX * 2)] | None = None
    extra: Annotated[str, Field(max_length=EXTRA_MAX * 2)] | None = None


class Drawing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sheets: Literal["missing", "all"] | list[Annotated[int, Field(ge=1, le=5)]]


class SheetPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locked: bool | None = None
    dropped: list[Annotated[int, Field(ge=0, le=40)]] | None = None


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool = True


def _keeper(request: Request) -> PetArtKeeper:
    return request.app.state.pet_art  # type: ignore[no-any-return]


def _refused(exc: ArtError) -> HTTPException:
    status = 404 if str(exc).startswith("没有这") else 409
    return HTTPException(status_code=status, detail=str(exc))


async def _body(request: Request) -> bytes:
    data = await request.body()
    if not data:
        raise HTTPException(status_code=422, detail="没有收到图片")
    if len(data) > PICTURE_MAX:
        raise HTTPException(status_code=413, detail="图片太大了，8 MB 以内")
    return data


@router.get("")
async def overview(request: Request) -> dict[str, Any]:
    return await _keeper(request).overview()


@router.get("/bots/{bot_id}")
async def arts_of(request: Request, bot_id: str) -> dict[str, Any]:
    keeper = _keeper(request)
    if bot_id not in keeper.bots():
        raise HTTPException(status_code=404, detail="没有这个伙伴")
    return {
        "arts": await keeper.arts(bot_id),
        "painting": keeper.painting(),
        "drawn_today": keeper.drawn_today(),
    }


@router.post("", status_code=201)
async def create(request: Request, body: NewArt) -> dict[str, Any]:
    try:
        return await _keeper(request).create(body.bot_id, body.rendering, body.label, body.extra)
    except ArtError as exc:
        raise _refused(exc) from None


@router.get("/{art_id}")
async def one(request: Request, art_id: int) -> dict[str, Any]:
    try:
        return await _keeper(request).art(art_id)
    except ArtError as exc:
        raise _refused(exc) from None


@router.patch("/{art_id}")
async def update(request: Request, art_id: int, body: ArtPatch) -> dict[str, Any]:
    try:
        return await _keeper(request).update(art_id, label=body.label, extra=body.extra)
    except ArtError as exc:
        raise _refused(exc) from None


@router.delete("/{art_id}")
async def delete(request: Request, art_id: int) -> dict[str, Any]:
    try:
        await _keeper(request).delete(art_id)
    except ArtError as exc:
        raise _refused(exc) from None
    return {"ok": True}


@router.put("/{art_id}/ref")
async def set_ref(request: Request, art_id: int) -> dict[str, Any]:
    """A full-body picture of hers for this set, as the raw request body."""
    data = await _body(request)
    try:
        return await _keeper(request).set_ref(art_id, data)
    except ArtError as exc:
        raise _refused(exc) from None


@router.delete("/{art_id}/ref")
async def clear_ref(request: Request, art_id: int) -> dict[str, Any]:
    try:
        return await _keeper(request).set_ref(art_id, None)
    except ArtError as exc:
        raise _refused(exc) from None


@router.post("/{art_id}/draw")
async def draw(request: Request, art_id: int, body: Drawing) -> dict[str, Any]:
    try:
        return await _keeper(request).draw(art_id, body.sheets)
    except ArtError as exc:
        raise _refused(exc) from None


@router.put("/{art_id}/approve")
async def approve(request: Request, art_id: int, body: Approval) -> dict[str, Any]:
    """Sheet 1's 「就这样」 (or taking it back)."""
    try:
        return await _keeper(request).approve(art_id, body.approved)
    except ArtError as exc:
        raise _refused(exc) from None


@router.patch("/{art_id}/sheets/{position}")
async def patch_sheet(request: Request, art_id: int, position: int, body: SheetPatch) -> dict[str, Any]:
    try:
        return await _keeper(request).patch_sheet(art_id, position, locked=body.locked, dropped=body.dropped)
    except ArtError as exc:
        raise _refused(exc) from None


@router.put("/{art_id}/sheets/{position}")
async def upload(request: Request, art_id: int, position: int) -> dict[str, Any]:
    """「换成我画的」: your own sheet, as the raw request body."""
    data = await _body(request)
    try:
        return await _keeper(request).upload(art_id, position, data)
    except ArtError as exc:
        raise _refused(exc) from None


@router.get("/{art_id}/sheets/{position}/prompt")
async def prompt(request: Request, art_id: int, position: int) -> dict[str, Any]:
    keeper = _keeper(request)
    try:
        return {"prompt": keeper.prompt(await keeper.art(art_id), position)}
    except ArtError as exc:
        raise _refused(exc) from None


@router.get("/{art_id}/files/{path:path}")
async def file(request: Request, art_id: int, path: str) -> FileResponse:
    """A picture of the set for the console's preview (sheets/<n>.png, ref.png, draft/…)."""
    try:
        found = await _keeper(request).file(art_id, path)
    except ArtError as exc:
        raise _refused(exc) from None
    media = "application/json" if found.suffix == ".json" else "image/png"
    return FileResponse(found, media_type=media, headers={"Cache-Control": "no-cache"})


@router.post("/{art_id}/publish")
async def publish(request: Request, art_id: int) -> dict[str, Any]:
    """「放到桌面上」."""
    try:
        return await _keeper(request).publish(art_id)
    except ArtError as exc:
        raise _refused(exc) from None


@router.get("/{art_id}/plugin")
async def as_plugin(request: Request, art_id: int, author: str = "") -> Response:
    try:
        name, data = await _keeper(request).as_plugin(art_id, author.strip()[:40] or "someone")
    except ArtError as exc:
        raise _refused(exc) from None
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
