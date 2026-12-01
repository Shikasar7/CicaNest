"""画图: which 画法 draws (the default and each use's own), their settings, ComfyUI workflows, 检查 and
画一张试试. The models borrowed are the 模型 page's; their keys are never sent here or back.

Writes hold app.state.config_lock; checking and drawing run outside it.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from nest.api.auth import require_token
from nest.api.text import has_bad_chars
from nest.core.painting import USES, WORKFLOW_MAX
from nest.core.stickers import preview_png
from nest.llm import images
from nest.llm.base import ProviderError
from nest.llm.purpose import using
from nest.llm.runtime import ProviderUnavailable

router = APIRouter(prefix="/api/painting", dependencies=[Depends(require_token)])

Line = Annotated[str, Field(max_length=300)]
Painter = Annotated[str, Field(max_length=120)]
WORKFLOW_BYTES = 1_000_000
TRY_SIDE = 768


class PaintingPatch(BaseModel):
    """Every field optional; left out keeps it."""

    model_config = ConfigDict(extra="forbid")

    default: Painter | None = None
    uses: dict[str, Painter] | None = None  # the uses sent ("" = the default); the rest stay
    codex_provider: Line | None = None
    openai_provider: Line | None = None
    openai_model: Line | None = None
    openai_edit_model: Line | None = None
    gemini_provider: Line | None = None
    gemini_model: Line | None = None
    comfy_url: Line | None = None
    comfy_negative: Annotated[str, Field(max_length=2000)] | None = None


class Workflow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=40)]
    graph: dict[str, Any]


class Asked(BaseModel):
    model_config = ConfigDict(extra="forbid")

    painter: Painter


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid")

    painter: Painter
    prompt: Annotated[str, Field(max_length=600)] = ""
    shape: Literal["square", "portrait", "landscape"] = "square"


def _invalid(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


def _address(value: str) -> str:
    value = value.strip().rstrip("/")
    if value and not value.startswith(("http://", "https://")):
        raise _invalid("ComfyUI 的地址要以 http:// 或 https:// 开头，比如 http://127.0.0.1:8188")
    return value


@router.get("")
async def painting(request: Request) -> dict[str, Any]:
    return request.app.state.painter.view()  # type: ignore[no-any-return]


@router.patch("")
async def update_painting(request: Request, patch: PaintingPatch) -> dict[str, Any]:
    state = request.app.state
    hub = state.painter
    values = patch.model_dump(exclude_none=True)
    if not values:
        raise _invalid("没有要改的内容")
    for value in values.values():
        if isinstance(value, str) and has_bad_chars(value):
            raise _invalid("不能有控制字符")
    if "comfy_url" in values:
        values["comfy_url"] = _address(values["comfy_url"])
    async with state.config_lock:
        known = hub.painters()
        if "default" in values and values["default"] not in known:
            raise _invalid(f"没有这个画法：{values['default']}")
        if "uses" in values:
            for use, painter in values["uses"].items():
                if use not in USES:
                    raise _invalid(f"没有这个用途：{use}")
                if painter and painter not in known:
                    raise _invalid(f"没有这个画法：{painter}")
            values["uses"] = {
                use: painter for use, painter in (hub.config.uses | values["uses"]).items() if painter
            }
        await hub.save(values)
    state.broadcaster.publish("painting", {})
    return hub.view()  # type: ignore[no-any-return]


@router.post("/workflows")
async def add_workflow(request: Request, workflow: Workflow) -> dict[str, Any]:
    """Import a ComfyUI workflow (「导出（API）」's JSON); one of the same name is replaced."""
    state = request.app.state
    hub = state.painter
    name = workflow.name.strip()
    if not name or has_bad_chars(name) or ":" in name:
        raise _invalid("工作流的名字不能空着，也不能有冒号或控制字符")
    if len(json.dumps(workflow.graph)) > WORKFLOW_BYTES:
        raise _invalid("工作流太大了")
    try:
        images.check_workflow(workflow.graph)
    except ValueError as exc:
        raise _invalid(str(exc)) from None
    async with state.config_lock:
        kept = [w for w in hub.config.workflows if w.get("name") != name]
        if len(kept) >= WORKFLOW_MAX:
            raise _invalid(f"最多导入 {WORKFLOW_MAX} 个工作流")
        await hub.save({"workflows": [*kept, {"name": name, "graph": workflow.graph}]})
    state.broadcaster.publish("painting", {})
    return hub.view()  # type: ignore[no-any-return]


@router.delete("/workflows/{name}")
async def remove_workflow(request: Request, name: str) -> dict[str, Any]:
    """Take a workflow out; a use that drew with it goes back to the default, a default to Codex."""
    state = request.app.state
    hub = state.painter
    async with state.config_lock:
        config = hub.config
        if not any(w.get("name") == name for w in config.workflows):
            raise HTTPException(status_code=404, detail="没有这个工作流")
        gone = f"comfyui:{name}"
        await hub.save(
            {
                "workflows": [w for w in config.workflows if w.get("name") != name],
                "default": "codex" if config.default == gone else config.default,
                "uses": {use: p for use, p in config.uses.items() if p != gone},
            }
        )
    state.broadcaster.publish("painting", {})
    return hub.view()  # type: ignore[no-any-return]


@router.post("/check")
async def check(request: Request, asked: Asked) -> dict[str, Any]:
    """Whether a 画法 works, without drawing (no quota)."""
    hub = request.app.state.painter
    if asked.painter not in hub.painters():
        raise _invalid(f"没有这个画法：{asked.painter}")
    try:
        return {"ok": True, "text": await hub.check(asked.painter)}
    except (ProviderUnavailable, ProviderError) as exc:
        return {"ok": False, "text": str(exc)}


@router.post("/try")
async def try_one(request: Request, trial: Trial) -> dict[str, Any]:
    """画一张试试: one picture (it costs that 画法's quota), shown here and kept nowhere."""
    hub = request.app.state.painter
    if trial.painter not in hub.painters():
        raise _invalid(f"没有这个画法：{trial.painter}")
    prompt = " ".join(trial.prompt.split()) or hub.view()["try_prompt"]
    started = time.monotonic()
    try:
        with using("draw"):
            drawn = await hub.draw(prompt, use="try", shape=trial.shape, painter=trial.painter)
    except (ProviderUnavailable, ProviderError) as exc:
        return {"ok": False, "text": str(exc)}
    try:
        shown = await asyncio.to_thread(preview_png, drawn.picture, TRY_SIDE)
    except (OSError, ValueError):
        return {"ok": False, "text": "画出来的不是认得的图片"}
    return {
        "ok": True,
        "picture": images.data_url(shown),
        "note": drawn.note,
        "seconds": round(time.monotonic() - started),
    }
