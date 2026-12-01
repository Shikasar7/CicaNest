"""画图的几种画法，HTTP 这一层：OpenAI 兼容的图片接口、Gemini 的画图模型、ComfyUI 的工作流。

Codex (the ChatGPT subscription) draws through its own provider (nest.llm.codex). Choosing which one draws,
and the settings, are nest.core.painting's. Each returns a `Drawn`: the picture, and a note for what was
not as asked but did not stop it (drawn without the reference picture, drawn square). A picture is never
retried as such: it costs time and quota. Only a way of asking the service does not take (a size, the
edits route, an aspect ratio) is tried once the other way, and noted.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx

from nest.llm.base import ProviderError
from nest.llm.gemini import SAFETY
from nest.llm.http import scrub

log = logging.getLogger(__name__)

SHAPES = ("square", "portrait", "landscape")
OPENAI_SIZES = {"square": "1024x1024", "portrait": "1024x1536", "landscape": "1536x1024"}
COMFY_SIZES = {"square": (1024, 1024), "portrait": (832, 1216), "landscape": (1216, 832)}
ASPECT = {"square": "1:1", "portrait": "2:3", "landscape": "3:2"}  # Gemini takes a ratio, not a size
GEMINI_REFERENCES = 3
DRAW_TIMEOUT = 300.0
# A service turning the picture down (its moderation), by what it says.
REFUSAL = re.compile(
    r"上游返回 403|content[ _-]?policy|moderation|safety system|nsfw|flagged|prohibited_content|image_safety",
    re.IGNORECASE,
)
# An images API with no edits for this model (grok2api, a relay with no channel for it), by what it says.
NO_EDITS = re.compile(
    r"模型不存在|无可用渠道|no available channel|not support|unsupported"
    r"|model[ _]not[ _]found|does not exist",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Drawn:
    picture: bytes  # PNG, JPEG or WebP
    note: str = ""  # what was not as asked: 「没照参考图画」「改画了方图」


class Refused(ProviderError):
    """The service answered with an HTTP error: `status` says which."""

    def __init__(self, status: int, message: str, body: str = "") -> None:
        super().__init__(message, retryable=status == 429 or status >= 500)
        self.status = status
        self.body = body  # the answer as it came (ComfyUI's node_errors)


@dataclass
class Memo:
    """What a service turned out not to do, this run: no edits for a model, only squares."""

    cannot_edit: set[str] = field(default_factory=set)
    square_only: set[str] = field(default_factory=set)


def mime_of(picture: bytes) -> str:
    if picture[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if picture[:4] == b"RIFF" and picture[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def data_url(picture: bytes) -> str:
    return f"data:{mime_of(picture)};base64,{base64.b64encode(picture).decode('ascii')}"


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error)
        if error:
            return str(error)
        if "detail" in body:
            return str(body["detail"])
    return json.dumps(body, ensure_ascii=False)[:300]


async def _send(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    secrets: Sequence[str] = (),
    **kwargs: Any,
) -> httpx.Response:
    try:
        response = await http.request(method, url, **kwargs)
    except httpx.TimeoutException:
        raise ProviderError("超时：等了太久还没画好", retryable=True) from None
    except httpx.HTTPError as exc:
        raise ProviderError(f"连不上：{type(exc).__name__}，检查地址和代理", retryable=True) from None
    if response.status_code >= 400:
        detail = scrub(_detail(response), *secrets)[:200]
        raise Refused(response.status_code, f"HTTP {response.status_code}：{detail}", response.text[:20000])
    return response


def _json(response: httpx.Response, who: str) -> Any:
    try:
        return response.json()
    except ValueError:
        raise ProviderError(f"{who} 返回的不是图片结果", retryable=False) from None


def _decode(encoded: str, who: str) -> bytes:
    try:
        return base64.b64decode(encoded, validate=False)
    except (ValueError, TypeError):
        raise ProviderError(f"{who} 返回的图片读不了", retryable=False) from None


async def _linked(http: httpx.AsyncClient, url: str, who: str) -> bytes:
    """A picture an answer links to: a data URL as it is, an http(s) one downloaded."""
    found = re.match(r"^data:image/[\w.+-]+;base64,(.+)$", url, re.DOTALL)
    if found:
        return _decode(found.group(1), who)
    if not url.startswith(("http://", "https://")):
        raise ProviderError(f"{who} 给的图片地址不对：{url[:80]}", retryable=False)
    return (await _send(http, "GET", url)).content


# -- OpenAI 兼容 ------------------------------------------------------------------------------------------


async def openai_images(
    http: httpx.AsyncClient,
    *,
    base_url: str,
    key: str,
    model: str,
    prompt: str,
    shape: str,
    reference: bytes | None,
    memo: Memo,
    edit_model: str = "",
) -> Drawn:
    """POST /images/generations (gpt-image, grok2api's grok-imagine, relays); with a reference picture
    /images/edits. A model with no edits draws without it; one that takes only squares draws a square: both
    remembered for the run, and noted. OpenRouter draws through chat completions."""
    base = base_url.strip().rstrip("/")
    headers = {"authorization": f"Bearer {key}"} if key else {}
    who = model
    if "openrouter.ai" in base.lower():
        return Drawn(await _chat_image(http, base, headers, key, model, prompt, shape, reference))
    square = OPENAI_SIZES["square"]
    wanted = OPENAI_SIZES.get(shape, square)
    size_key = f"{base}|{model}|{wanted}"
    size = square if size_key in memo.square_only else wanted
    notes: list[str] = []

    async def generate() -> Any:
        body = {"model": model, "prompt": prompt, "n": 1, "size": size}
        url = f"{base}/images/generations"
        try:
            return _json(await _send(http, "POST", url, json=body, headers=headers, secrets=[key]), who)
        except Refused as exc:
            if size == square or exc.status not in (400, 422) or REFUSAL.search(str(exc)):
                raise
            try:
                answer = _json(
                    await _send(
                        http, "POST", url, json={**body, "size": square}, headers=headers, secrets=[key]
                    ),
                    who,
                )
            except ProviderError:
                raise exc from None
            memo.square_only.add(size_key)
            notes.append(f"{model} 不接受 {size} 这个尺寸，改画了方图")
            return answer

    edit = edit_model.strip() or model
    edit_key = f"{base}|{edit}"
    if reference is None:
        answer = await generate()
    elif edit_key in memo.cannot_edit:
        answer = await generate()
        notes.insert(0, f"{edit} 不能照参考图画，这张没照参考图")
    else:
        try:
            answer = await _edit(http, base, headers, key, edit, prompt, size, reference)
        except Refused as exc:
            if REFUSAL.search(str(exc)):
                raise
            answer = await generate()
            # Remembered only when the answer says there is no such route or model; a busy relay is asked
            # with the reference again next time.
            if exc.status in (404, 405, 501) or NO_EDITS.search(str(exc)):
                memo.cannot_edit.add(edit_key)
            notes.insert(0, f"{edit} 用不了参考图（{str(exc)[:80]}），这张没照参考图")
    items = answer.get("data") if isinstance(answer, dict) else None
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else {}
    if item.get("b64_json"):
        picture = _decode(str(item["b64_json"]), who)
    elif item.get("url"):
        picture = await _linked(http, str(item["url"]), who)
    else:
        said = answer.get("error") if isinstance(answer, dict) else None
        raise ProviderError(f"{who} 没有返回图片{f'：{str(said)[:120]}' if said else ''}", retryable=False)
    return Drawn(picture, "；".join(notes))


async def _edit(
    http: httpx.AsyncClient,
    base: str,
    headers: dict[str, str],
    key: str,
    model: str,
    prompt: str,
    size: str,
    reference: bytes,
) -> Any:
    """/images/edits: JSON with a data URL first (grok2api takes nothing else), the classic multipart form
    when the server wants that."""
    url = f"{base}/images/edits"
    body = {"model": model, "prompt": prompt, "n": 1, "size": size, "image": {"url": data_url(reference)}}
    try:
        return _json(await _send(http, "POST", url, json=body, headers=headers, secrets=[key]), model)
    except Refused as exc:
        wants_form = exc.status == 415 or re.search(
            r"multipart|form-data|image.+file|must be a file", str(exc), re.I
        )
        if not wants_form:
            raise
    mime = mime_of(reference)
    form = {"model": model, "prompt": prompt, "n": "1", "size": size}
    files = {"image": (f"reference.{mime.split('/')[1]}", reference, mime)}
    return _json(
        await _send(http, "POST", url, data=form, files=files, headers=headers, secrets=[key]), model
    )


async def _chat_image(
    http: httpx.AsyncClient,
    base: str,
    headers: dict[str, str],
    key: str,
    model: str,
    prompt: str,
    shape: str,
    reference: bytes | None,
) -> bytes:
    """An image model behind chat completions (OpenRouter's google/gemini-…-image, openai/gpt-…-image)."""
    content: Any = prompt
    if reference is not None:
        content = [
            {"type": "image_url", "image_url": {"url": data_url(reference)}},
            {"type": "text", "text": f"{prompt}\n\n画里的人物照上面这张图的长相、发型和服装画。"},
        ]
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "modalities": ["image", "text"],
        "image_config": {"aspect_ratio": ASPECT.get(shape, "1:1")},
    }
    answer = _json(
        await _send(http, "POST", f"{base}/chat/completions", json=body, headers=headers, secrets=[key]),
        model,
    )
    message = (
        ((answer.get("choices") or [{}])[0] or {}).get("message") or {} if isinstance(answer, dict) else {}
    )
    images = message.get("images") or []
    url = ((images[0] or {}).get("image_url") or {}).get("url", "") if images else ""
    if url:
        return await _linked(http, url, model)
    said = message.get("content") if isinstance(message.get("content"), str) else ""
    raise ProviderError(
        f"{model} 没有返回图片：{said.strip()[:120] or '选一个能出图的模型（名字里多半带 image）'}",
        retryable=False,
    )


async def openai_check(http: httpx.AsyncClient, *, base_url: str, key: str, model: str) -> str:
    """Whether the address and key work, without drawing: its model list. A relay may not list image
    models, so a missing one is only said."""
    base = base_url.strip().rstrip("/")
    headers = {"authorization": f"Bearer {key}"} if key else {}
    answer = _json(await _send(http, "GET", f"{base}/models", headers=headers, secrets=[key]), "服务")
    ids = (
        [str(m.get("id")) for m in answer.get("data", []) if isinstance(m, dict)]
        if isinstance(answer, dict)
        else []
    )
    if not ids or model in ids:
        return "连得上，密钥也对"
    return f"连得上，密钥也对；但它的模型列表里没有 {model}（有的中转不列画图模型，可以画一张试试）"


# -- Gemini -----------------------------------------------------------------------------------------------


async def gemini_image(
    http: httpx.AsyncClient,
    *,
    url: str,
    headers: dict[str, str],
    model: str,
    prompt: str,
    shape: str,
    references: Sequence[bytes],
    secrets: Sequence[str] = (),
) -> Drawn:
    """Gemini's image models (Nano Banana): generateContent answering with a picture. Up to three
    reference pictures go first, each said to be one."""
    notes = []
    parts: list[dict[str, Any]] = []
    for picture in references[:GEMINI_REFERENCES]:
        parts.append({"text": "参考图：新画里的这个人物照这张的长相、发型、发色和服装画。"})
        parts.append(
            {"inlineData": {"mimeType": mime_of(picture), "data": base64.b64encode(picture).decode()}}
        )
    if len(references) > GEMINI_REFERENCES:
        notes.append(f"参考图最多带 {GEMINI_REFERENCES} 张，多的没带")
    parts.append({"text": prompt})

    async def ask(config: dict[str, Any]) -> Any:
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], **config},
            "safetySettings": SAFETY,
        }
        return _json(await _send(http, "POST", url, json=body, headers=headers, secrets=secrets), model)

    try:
        answer = await ask({"imageConfig": {"aspectRatio": ASPECT.get(shape, "1:1")}})
    except Refused as exc:
        if exc.status != 400 or not re.search(r"image_?config|aspect", str(exc), re.IGNORECASE):
            if exc.status == 404:
                raise Refused(404, f"{exc}（模型名不对，或者这一项不是 Google 的地址）") from None
            raise
        answer = await ask({})
        if shape != "square":
            notes.append(f"{model} 不认画幅，画的是它默认的形状")
    candidates = answer.get("candidates") if isinstance(answer, dict) else None
    candidate = candidates[0] if isinstance(candidates, list) and candidates else {}
    got = (candidate.get("content") or {}).get("parts") or []
    for part in got:
        inline = part.get("inlineData") or part.get("inline_data") if isinstance(part, dict) else None
        if isinstance(inline, dict) and inline.get("data"):
            return Drawn(_decode(str(inline["data"]), model), "；".join(notes))
    said = " ".join(str(p.get("text")) for p in got if isinstance(p, dict) and p.get("text")).strip()[:160]
    feedback = answer.get("promptFeedback") if isinstance(answer, dict) else None
    why = (feedback or {}).get("blockReason") or candidate.get("finishReason") or ""
    raise ProviderError(
        f"{model} 没有画出图{f'（{why}）' if why else ''}{f'：{said}' if said else ''}", retryable=False
    )


async def gemini_check(http: httpx.AsyncClient, *, url: str, headers: dict[str, str], model: str) -> str:
    """The model's own page (GET …/models/<model>), without drawing."""
    try:
        await _send(http, "GET", url, headers=headers)
    except Refused as exc:
        if exc.status == 404:
            raise Refused(404, f"没有 {model} 这个模型：检查画图模型名") from None
        raise
    return f"连得上，{model} 也在"


# -- ComfyUI ----------------------------------------------------------------------------------------------

PLACEHOLDERS = ("%prompt%", "%negative_prompt%", "%seed%", "%width%", "%height%", "%char_avatar%")
NUMERIC = {"%seed%", "%width%", "%height%"}
LATENT_SIZE = (("width", "height"), ("empty_latent_width", "empty_latent_height"))
COMFY_RUN = 600.0  # to draw it, once its turn has come
COMFY_QUEUE = 3600.0  # waiting behind others in ComfyUI's queue, at most
COMFY_POLL = 1.5


def check_workflow(graph: Any) -> dict[str, Any]:
    """An imported workflow (ComfyUI's 「导出（API）」): what it takes. ValueError says what is wrong."""
    if not isinstance(graph, dict) or not graph:
        raise ValueError("不是 ComfyUI 的工作流：要用 ComfyUI 的「导出（API）」导出的 JSON")
    if not all(isinstance(node, dict) and "class_type" in node for node in graph.values()):
        if "nodes" in graph and "links" in graph:
            raise ValueError("这是 ComfyUI 的普通工作流文件，要用「导出（API）」导出的那种")
        raise ValueError("不是 ComfyUI 的工作流：要用 ComfyUI 的「导出（API）」导出的 JSON")
    text = json.dumps(graph, ensure_ascii=False)
    if "%prompt%" not in text:
        raise ValueError("工作流里没有 %prompt% 占位符：在 ComfyUI 里把正向提示词改成 %prompt% 再导出（API）")
    outputs = [n for n in graph.values() if n.get("class_type") in ("SaveImage", "PreviewImage")]
    if not outputs:
        raise ValueError("工作流里没有出图的节点：要有 SaveImage 或 PreviewImage")
    return {"references": "%char_avatar%" in text, "nodes": len(graph)}


def _map_strings(node: Any, change: Callable[[str], Any]) -> Any:
    if isinstance(node, str):
        return change(node)
    if isinstance(node, list):
        return [_map_strings(item, change) for item in node]
    if isinstance(node, dict):
        return {key: _map_strings(value, change) for key, value in node.items()}
    return node


def fill_workflow(graph: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """The placeholders filled; a whole-value %seed% %width% %height% becomes a number. One picture is
    drawn (batch_size 1); without %seed% the samplers' own seeds are changed, or every picture would be
    the same; the empty latents get the size asked for."""
    keys = {
        "%prompt%": "prompt",
        "%negative_prompt%": "negative",
        "%seed%": "seed",
        "%width%": "width",
        "%height%": "height",
        "%char_avatar%": "reference",
    }

    def change(text: str) -> Any:
        if text.strip() in NUMERIC:
            return int(values[keys[text.strip()]])
        for mark, key in keys.items():
            text = text.replace(mark, str(values.get(key, "")))
        return text

    seeded = "%seed%" in json.dumps(graph)
    filled: dict[str, Any] = _map_strings(graph, change)
    for node in filled.values():
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        if isinstance(inputs.get("batch_size"), int):
            inputs["batch_size"] = 1
        if not seeded:
            for key in ("seed", "noise_seed"):
                if isinstance(inputs.get(key), int):
                    inputs[key] = values["seed"]
        if "Latent" in str(node.get("class_type", "")):
            for w, h in LATENT_SIZE:
                if isinstance(inputs.get(w), int) and isinstance(inputs.get(h), int):
                    inputs[w], inputs[h] = values["width"], values["height"]
    return filled


def comfy_refusal(body: str) -> str:
    """Why ComfyUI turned a workflow down (POST /prompt answered 400 with node_errors); '' when it says
    nothing usable."""
    try:
        answer = json.loads(body)
    except ValueError:
        return ""
    errors = answer.get("node_errors") if isinstance(answer, dict) else None
    for node_id, node in (errors or {}).items():
        first = (node.get("errors") or [None])[0] if isinstance(node, dict) else None
        if not first:
            continue
        extra = first.get("extra_info") or {}
        if first.get("type") == "value_not_in_list" and extra.get("input_name"):
            return (
                f"ComfyUI 里没有「{extra.get('received_value')}」"
                f"（{node.get('class_type')} 节点 {node_id} 的 {extra['input_name']}）："
                "把工作流里的文件名改成 ComfyUI 里有的，再导入"
            )
        details = str(first.get("details") or "")[:160]
        return (
            f"ComfyUI 不接受这个工作流：{node.get('class_type')} 节点 {node_id}：{first.get('message')}"
            + (f"（{details}）" if details else "")
        )
    error = answer.get("error") if isinstance(answer, dict) else None
    if isinstance(error, dict) and error.get("message"):
        return f"ComfyUI 不接受这个工作流：{error['message']}"[:220]
    return ""


def comfy_failure(entry: dict[str, Any]) -> str:
    """Why a prompt ComfyUI took failed while it ran (its history's execution_error)."""
    for message in (entry.get("status") or {}).get("messages") or []:
        if isinstance(message, list) and message and message[0] == "execution_error":
            failed = message[1] if len(message) > 1 and isinstance(message[1], dict) else {}
            said = str(failed.get("exception_message") or "").strip()[:200]
            memory = (
                "（显存不够：画小一点，或者先关掉别的占显存的程序）"
                if re.search(r"out of memory|OutOfMemory|allocat", said, re.IGNORECASE)
                else ""
            )
            return f"ComfyUI 执行出错：{failed.get('node_type')} 节点 {failed.get('node_id')}：{said}{memory}"
    return "ComfyUI 执行出错，去 ComfyUI 界面看看是哪个节点"


def blank_png() -> bytes:
    """A plain white picture, for a workflow that wants a reference when nobody is to be copied."""
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(out, "PNG")
    return out.getvalue()


async def comfy_draw(
    http: httpx.AsyncClient,
    *,
    base_url: str,
    graph: dict[str, Any],
    prompt: str,
    negative: str,
    shape: str,
    reference: bytes | None,
    poll: float = COMFY_POLL,
    run_limit: float = COMFY_RUN,
    queue_limit: float = COMFY_QUEUE,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Drawn:
    """Upload the reference (when the workflow has %char_avatar%), POST /prompt, poll /history until the
    picture is there, GET /view. Given up on (stopped, too slow): taken out of ComfyUI's queue, or
    interrupted while it runs, so the next one is not stuck behind it."""
    base = base_url.strip().rstrip("/")
    width, height = COMFY_SIZES.get(shape, COMFY_SIZES["square"])
    notes: list[str] = []
    name = ""
    if "%char_avatar%" in json.dumps(graph):
        picture = reference
        if picture is None:
            picture = await asyncio.to_thread(blank_png)
            notes.append("这个工作流要参考图；这张不照着谁画，给它的是一张白图")
        upload_name = f"nest-{hashlib.sha256(picture).hexdigest()[:16]}.png"
        uploaded = await _send(
            http,
            "POST",
            f"{base}/upload/image",
            files={"image": (upload_name, picture, mime_of(picture))},
            data={"overwrite": "true"},
        )
        name = str(_json(uploaded, "ComfyUI").get("name") or upload_name)
    elif reference is not None:
        notes.append("这个工作流不带参考图（没有 %char_avatar%），这张没照参考图")
    filled = fill_workflow(
        graph,
        {
            "prompt": prompt,
            "negative": negative,
            "seed": random.randint(1, 2**31),
            "width": width,
            "height": height,
            "reference": name,
        },
    )
    try:
        queued = _json(
            await _send(http, "POST", f"{base}/prompt", json={"prompt": filled, "client_id": "nest"}),
            "ComfyUI",
        )
    except Refused as exc:
        raise ProviderError(comfy_refusal(exc.body) or str(exc), retryable=False) from None
    prompt_id = queued.get("prompt_id") if isinstance(queued, dict) else None
    if not prompt_id:
        why = comfy_refusal(json.dumps(queued)) or json.dumps(queued, ensure_ascii=False)[:200]
        raise ProviderError(f"ComfyUI 没接受这个工作流：{why}", retryable=False)
    started = clock()
    deadline = started + run_limit
    waiting = False
    polls = 0
    try:
        while clock() < deadline:
            await sleep(poll)
            history = _json(await _send(http, "GET", f"{base}/history/{prompt_id}"), "ComfyUI")
            entry = history.get(prompt_id) if isinstance(history, dict) else None
            if not entry:
                polls += 1
                if polls % 4 == 0:
                    waiting = await _pending(http, base, prompt_id)
                    if waiting:
                        deadline = min(started + queue_limit, clock() + run_limit)
                continue
            status = entry.get("status") or {}
            if status.get("status_str") == "error":
                raise ProviderError(comfy_failure(entry), retryable=False)
            images = [i for out in (entry.get("outputs") or {}).values() for i in (out.get("images") or [])]
            image = next((i for i in images if i.get("type") == "output"), images[0] if images else None)
            if image:
                query = urlencode(
                    {
                        "filename": image["filename"],
                        "subfolder": image.get("subfolder", ""),
                        "type": image.get("type", "output"),
                    }
                )
                picture = (await _send(http, "GET", f"{base}/view?{query}")).content
                return Drawn(picture, "；".join(notes))
            if status.get("completed"):
                raise ProviderError(
                    "ComfyUI 跑完了，但工作流没有出图（要有 SaveImage 或 PreviewImage 节点）", retryable=False
                )
    except BaseException:
        await _drop(http, base, prompt_id)
        raise
    await _drop(http, base, prompt_id)
    if waiting:
        raise ProviderError("ComfyUI 一小时还没轮到这张：前面排着别的任务，等它们跑完再画", retryable=False)
    raise ProviderError(f"ComfyUI {int(run_limit // 60)} 分钟还没出图", retryable=False)


async def _pending(http: httpx.AsyncClient, base: str, prompt_id: str) -> bool:
    try:
        queue = (await _send(http, "GET", f"{base}/queue")).json()
    except (ProviderError, ValueError):
        return False
    return any(
        isinstance(item, list) and len(item) > 1 and item[1] == prompt_id
        for item in queue.get("queue_pending") or []
    )


async def _drop(http: httpx.AsyncClient, base: str, prompt_id: str) -> None:
    """This prompt out of ComfyUI's queue while it waits, stopped while it runs; never someone else's."""
    try:
        queue = (await asyncio.wait_for(http.get(f"{base}/queue"), 5)).json()

        def has(items: Any) -> bool:
            return any(isinstance(i, list) and len(i) > 1 and i[1] == prompt_id for i in items or [])

        if has(queue.get("queue_pending")):
            await asyncio.wait_for(http.post(f"{base}/queue", json={"delete": [prompt_id]}), 5)
        elif has(queue.get("queue_running")):
            await asyncio.wait_for(http.post(f"{base}/interrupt", json={"prompt_id": prompt_id}), 5)
    except Exception:  # best effort: ComfyUI may be gone
        log.info("没能把 ComfyUI 的任务 %s 撤掉", prompt_id)


async def comfy_check(http: httpx.AsyncClient, *, base_url: str) -> str:
    """Whether ComfyUI answers (GET /system_stats), and its graphics card."""
    base = base_url.strip().rstrip("/")
    try:
        stats = _json(await _send(http, "GET", f"{base}/system_stats"), "ComfyUI")
    except ProviderError as exc:
        if isinstance(exc, Refused):
            raise
        raise ProviderError(
            f"连不上 ComfyUI：先把它打开；nest 在另一台电脑上时，ComfyUI 要加 --listen 启动（{exc}）",
            retryable=True,
        ) from None
    devices = stats.get("devices") or [] if isinstance(stats, dict) else []
    version = ((stats.get("system") or {}).get("comfyui_version") or "") if isinstance(stats, dict) else ""
    card = ""
    if devices and isinstance(devices[0], dict):
        name = re.sub(r"^cuda:\d+\s+", "", str(devices[0].get("name") or "").split(" : ")[0])
        vram = devices[0].get("vram_total")
        card = f"，显卡 {name}" + (
            f"（{round(vram / 2**30)} GB）" if isinstance(vram, int | float) and vram else ""
        )
    return f"连上了 ComfyUI{f' {version}' if version else ''}{card}"
