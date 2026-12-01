"""聊天背景: what is drawn behind the chat (a private chat or a desk group), the same on every screen.

One of the chat window's own styles (drawn by the page, in the theme's colours), or a picture of the user's
own, cropped in the page and kept as one file in data/me/ beside their avatar. `veil` lays the page's own
background over the picture, so what is said stays easy to read on it.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from nest.api.auth import require_token
from nest.storage.avatars import image_type
from nest.storage.settings import SettingsRepo

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])

SETTING = "chat_backdrop"
# The chat window draws each of these (web/src/lib/backdrop.ts); "picture" is the uploaded one.
STYLES = ("plain", "dots", "grid", "glow", "flowers", "clouds", "night")
PICTURE = "picture"
DEFAULT = {"style": "dots", "veil": 20}
MAX_BYTES = 8 * 1024 * 1024  # the page uploads at most a 2400 px wide crop
TOO_BIG = f"图片太大了（超过 {MAX_BYTES // (1024 * 1024)} MB），换一张小一点的"
NOT_AN_IMAGE = "只能用 PNG、JPEG、WebP 或 GIF 图片"
# The page asks for the picture with ?v=<when it changed>, so a stored one never changes under its URL.
CACHE = "private, max-age=31536000, immutable"


def _file(request: Request) -> Path:
    return request.app.state.settings.data_dir / "me" / "backdrop"


def _changed_at(request: Request) -> float | None:
    try:
        return _file(request).stat().st_mtime
    except OSError:
        return None


async def _saved(request: Request) -> dict[str, Any]:
    stored = (await SettingsRepo(request.app.state.db).all()).get(SETTING)
    choice = dict(DEFAULT)
    if isinstance(stored, dict):
        if stored.get("style") in (*STYLES, PICTURE):
            choice["style"] = stored["style"]
        veil = stored.get("veil")
        if isinstance(veil, int) and not isinstance(veil, bool) and 0 <= veil <= 90:
            choice["veil"] = veil
    return choice


async def _view(request: Request) -> dict[str, Any]:
    choice = await _saved(request)
    picture = _changed_at(request)
    if choice["style"] == PICTURE and picture is None:  # the file went missing: back to the default
        choice["style"] = DEFAULT["style"]
    return choice | {"picture": picture}


async def _save(request: Request, choice: dict[str, Any]) -> dict[str, Any]:
    await SettingsRepo(request.app.state.db).set_many({SETTING: choice})
    request.app.state.broadcaster.publish("system", {"change": "backdrop"})
    return await _view(request)


@router.get("/chat-backdrop")
async def backdrop(request: Request) -> dict[str, Any]:
    """{"style": one of STYLES or "picture", "veil": 0..90 (% of the page's background over a picture),
    "picture": when the uploaded picture last changed, or null}."""
    return await _view(request)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")

    style: str | None = None
    veil: int | None = Field(default=None, ge=0, le=90)


@router.put("/chat-backdrop")
async def change(request: Request, body: Change) -> dict[str, Any]:
    choice = await _saved(request)
    if body.style is not None:
        if body.style not in (*STYLES, PICTURE):
            raise HTTPException(status_code=422, detail="没有这种背景")
        if body.style == PICTURE and _changed_at(request) is None:
            raise HTTPException(status_code=409, detail="还没有上传自己的图")
        choice["style"] = body.style
    if body.veil is not None:
        choice["veil"] = body.veil
    return await _save(request, choice)


@router.get("/chat-backdrop/picture")
async def picture(request: Request) -> Response:
    target = _file(request)
    try:
        with target.open("rb") as file:
            head = file.read(16)
    except OSError:
        raise HTTPException(status_code=404, detail="还没有上传自己的图") from None
    kind = image_type(head) or "application/octet-stream"
    return FileResponse(target, media_type=kind, headers={"Cache-Control": CACHE})


@router.put("/chat-backdrop/picture")
async def upload(request: Request) -> dict[str, Any]:
    """The cropped picture is the raw request body; its type is read from its first bytes. Uploading it
    also makes it the background."""
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BYTES:
        raise HTTPException(status_code=413, detail=TOO_BIG)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise HTTPException(status_code=413, detail=TOO_BIG)
    data = bytes(body)
    if image_type(data) is None:
        raise HTTPException(status_code=415, detail=NOT_AN_IMAGE)
    target = _file(request)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f"backdrop.{time.time_ns()}.part")
    part.write_bytes(data)
    os.replace(part, target)
    return await _save(request, await _saved(request) | {"style": PICTURE})


@router.delete("/chat-backdrop/picture")
async def remove(request: Request) -> dict[str, Any]:
    """Forget the picture; if it was the background, the default style is drawn again."""
    _file(request).unlink(missing_ok=True)
    choice = await _saved(request)
    if choice["style"] == PICTURE:
        choice["style"] = DEFAULT["style"]
    return await _save(request, choice)
