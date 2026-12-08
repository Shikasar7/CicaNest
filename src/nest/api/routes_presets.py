"""聊天预设 (the console's 「人设和语气 → 预设」 tab, nest.core.presets): import a SillyTavern chat completion
preset, look at its items, turn them on and off, reorder and edit them. A companion picks one on the 伙伴
page (PATCH /api/bots/{bot} chat_preset_id). Every change runs under app.state.config_lock and ends with
brain.load(), which re-reads the presets."""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict

from nest.api.auth import require_token
from nest.api.text import has_bad_chars
from nest.core.presets import MAX_NAME, NotAPreset, blank_items, items_from, parse_import
from nest.storage.bots import InUse, NameTaken
from nest.storage.presets import ChatPresetRepo

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])

MAX_FILE = 8 * 1024 * 1024  # an exported preset, as bytes
PresetId = Annotated[int, Path(ge=1, le=2**63 - 1)]


class PresetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


class PresetPatch(BaseModel):
    """A new name and/or the whole list of items, in order (each as GET gives it)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    items: list[dict[str, Any]] | None = None


def _name(value: str) -> str:
    value = " ".join(value.split())
    if not 1 <= len(value) <= MAX_NAME or has_bad_chars(value):
        raise HTTPException(status_code=422, detail=f"预设名字要填 1–{MAX_NAME} 个字")
    return value


def _repo(request: Request) -> ChatPresetRepo:
    return ChatPresetRepo(request.app.state.db)


async def _changed(state: Any) -> None:
    await state.brain.load()
    state.broadcaster.publish("bots", {"bot_id": None})


async def _view(request: Request, preset_id: int) -> dict[str, Any]:
    view = next((v for v in await _repo(request).views() if v["id"] == preset_id), None)
    if view is None:
        raise HTTPException(status_code=404, detail="没有这个预设")
    return view


@router.get("/presets")
async def presets(request: Request) -> list[dict[str, Any]]:
    """Every preset with its items, the notes from its import and the companions using it."""
    return await _repo(request).views()


@router.post("/presets", status_code=201)
async def create_preset(request: Request, body: PresetCreate) -> dict[str, Any]:
    """An empty one: a main prompt to write, and the places nest fills."""
    state = request.app.state
    name = _name(body.name)
    async with state.config_lock:
        try:
            preset_id = await _repo(request).create(name, blank_items(), [])
        except NameTaken:
            raise HTTPException(status_code=409, detail=f"已经有叫「{name}」的预设") from None
        await _changed(state)
    return await _view(request, preset_id)


@router.post("/presets/import", status_code=201)
async def import_preset(request: Request, name: Annotated[str, Query(max_length=200)] = "") -> dict[str, Any]:
    """The request body is the exported preset file (JSON) as it is; `name` is the file's name (a taken one
    gets 「(2)」). Its notes say what could not be carried over."""
    state = request.app.state
    length = request.headers.get("content-length", "")
    too_big = f"文件太大了（超过 {MAX_FILE // (1024 * 1024)} MB）"
    if length.isdigit() and int(length) > MAX_FILE:
        raise HTTPException(status_code=413, detail=too_big)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FILE:
            raise HTTPException(status_code=413, detail=too_big)
    try:
        data = json.loads(bytes(body).decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=422, detail="读不出来：文件不是 JSON") from None
    try:
        items, notes = parse_import(data)
    except NotAPreset as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    stem = name.strip().removesuffix(".json").strip() or str(data.get("name") or "") or "导入的预设"
    wanted = _name(stem[:MAX_NAME])
    repo = _repo(request)
    async with state.config_lock:
        preset_id = await repo.create(await repo.free_name(wanted), items, notes)
        await _changed(state)
    return await _view(request, preset_id)


@router.patch("/presets/{preset_id}")
async def update_preset(request: Request, preset_id: PresetId, body: PresetPatch) -> dict[str, Any]:
    state = request.app.state
    if body.name is None and body.items is None:
        raise HTTPException(status_code=422, detail="没有要改的内容")
    name = _name(body.name) if body.name is not None else None
    try:
        items = items_from(body.items) if body.items is not None else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    async with state.config_lock:
        try:
            changed = await _repo(request).update(preset_id, name=name, items=items)
        except NameTaken:
            raise HTTPException(status_code=409, detail=f"已经有叫「{name}」的预设") from None
        if not changed:
            raise HTTPException(status_code=404, detail="没有这个预设")
        await _changed(state)
    return await _view(request, preset_id)


@router.delete("/presets/{preset_id}")
async def delete_preset(request: Request, preset_id: PresetId) -> dict[str, bool]:
    state = request.app.state
    async with state.config_lock:
        try:
            deleted = await _repo(request).delete(preset_id)
        except InUse as exc:
            raise HTTPException(
                status_code=409, detail=f"{'、'.join(exc.users)} 正在用这个预设，先给她们换掉再删"
            ) from None
        if not deleted:
            raise HTTPException(status_code=404, detail="没有这个预设")
        await _changed(state)
    return {"ok": True}
