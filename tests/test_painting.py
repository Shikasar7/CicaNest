"""画图: the 画法 nest draws with — Codex as before, an OpenAI-compatible images API, Gemini, a ComfyUI
workflow — each use with its own if set, the 画图 page's 检查 and 画一张试试. Every service is a fake one."""

from __future__ import annotations

import base64
import io
import json
from typing import Any

import httpx
import pytest
from PIL import Image

from nest.llm import images
from nest.llm.base import ProviderError
from nest.llm.images import Memo
from nest.llm.runtime import ProviderRuntime
from nest.storage.bots import ProviderConfig
from tests.fakes.llm import FakeProvider
from tests.test_bot_settings_api import WHALE, World, world  # noqa: F401 (fixture)


def png(color: str = "white", size: int = 64) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (size, size), color).save(out, "PNG")
    return out.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class Relay:
    """An OpenAI-compatible images API: `edits` says how its /images/edits answers."""

    def __init__(
        self, *, edits: str = "json", sizes: tuple[str, ...] = ("1024x1024", "1024x1536", "1536x1024")
    ) -> None:
        self.edits = edits
        self.sizes = sizes
        self.asked: list[tuple[str, str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        kind = request.headers.get("content-type", "")
        body: Any = json.loads(request.content) if "json" in kind else request.content
        self.asked.append((request.method, path, body))
        assert request.headers.get("authorization") == "Bearer sk-relay"
        if path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-image-1"}, {"id": "chat"}]})
        if path.endswith("/images/edits"):
            if self.edits == "none":
                return httpx.Response(404, json={"error": {"message": "模型不存在"}})
            if self.edits == "form" and "json" in kind:
                return httpx.Response(415, json={"error": {"message": "multipart/form-data expected"}})
        if isinstance(body, dict) and body.get("size") not in self.sizes:
            return httpx.Response(400, json={"error": {"message": f"size {body.get('size')} not allowed"}})
        return httpx.Response(200, json={"data": [{"b64_json": b64(png("red"))}]})


async def openai(relay: Relay, **kwargs: Any) -> images.Drawn:
    async with httpx.AsyncClient(transport=httpx.MockTransport(relay)) as http:
        options = {"base_url": "http://relay/v1", "key": "sk-relay", "model": "gpt-image-1", "prompt": "猫"}
        return await images.openai_images(http, **(options | {"shape": "square", "reference": None} | kwargs))


async def test_openai_draws_from_a_reference_through_edits() -> None:
    relay = Relay()
    drawn = await openai(relay, reference=png("blue"), memo=Memo())
    assert drawn.note == "" and Image.open(io.BytesIO(drawn.picture)).getpixel((0, 0)) == (255, 0, 0)
    _, path, body = relay.asked[0]
    assert path == "/v1/images/edits" and body["image"]["url"].startswith("data:image/png;base64,")


async def test_openai_without_edits_draws_without_the_reference_and_remembers() -> None:
    relay, memo = Relay(edits="none"), Memo()
    drawn = await openai(relay, reference=png("blue"), memo=memo)
    assert "用不了参考图" in drawn.note
    assert [p for _, p, _ in relay.asked] == ["/v1/images/edits", "/v1/images/generations"]
    relay.asked.clear()
    again = await openai(relay, reference=png("blue"), memo=memo)
    assert "不能照参考图画" in again.note and [p for _, p, _ in relay.asked] == ["/v1/images/generations"]


async def test_openai_edits_as_a_form_when_asked_and_squares_when_it_must() -> None:
    relay = Relay(edits="form")
    await openai(relay, reference=png("blue"), memo=Memo())
    assert [p for _, p, _ in relay.asked] == ["/v1/images/edits", "/v1/images/edits"]
    assert b'name="image"; filename="reference.png"' in relay.asked[1][2]

    square, memo = Relay(sizes=("1024x1024",)), Memo()
    drawn = await openai(square, shape="portrait", memo=memo)
    assert "改画了方图" in drawn.note and [b["size"] for _, _, b in square.asked] == [
        "1024x1536",
        "1024x1024",
    ]
    square.asked.clear()
    await openai(square, shape="portrait", memo=memo)
    assert [b["size"] for _, _, b in square.asked] == ["1024x1024"]


async def test_openai_a_refusal_is_not_tried_again() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"message": "Your request was rejected by the safety system"}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as http:
        with pytest.raises(ProviderError, match="safety system"):
            await images.openai_images(
                http,
                base_url="http://relay/v1",
                key="k",
                model="m",
                prompt="p",
                shape="portrait",
                reference=png(),
                memo=Memo(),
            )


async def test_gemini_sends_references_and_drops_an_aspect_it_does_not_know() -> None:
    asked: list[dict[str, Any]] = []

    def google(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        asked.append(body)
        assert request.headers["x-goog-api-key"] == "AIza-test"
        if "imageConfig" in body["generationConfig"]:
            return httpx.Response(400, json={"error": {"message": "Unknown name imageConfig"}})
        part = {"inlineData": {"mimeType": "image/png", "data": b64(png("green"))}}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "好"}, part]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(google)) as http:
        drawn = await images.gemini_image(
            http,
            url="http://google/v1beta/models/gemini-2.5-flash-image:generateContent",
            headers={"x-goog-api-key": "AIza-test"},
            model="gemini-2.5-flash-image",
            prompt="猫",
            shape="portrait",
            references=[png("blue")] * 4,
        )
    assert "不认画幅" in drawn.note and "最多带 3 张" in drawn.note
    parts = asked[0]["contents"][0]["parts"]
    assert len([p for p in parts if "inlineData" in p]) == 3 and parts[-1] == {"text": "猫"}
    assert asked[0]["generationConfig"]["imageConfig"] == {"aspectRatio": "2:3"}
    assert asked[0]["generationConfig"]["responseModalities"] == ["TEXT", "IMAGE"]


# -- ComfyUI ----------------------------------------------------------------------------------------------

WORKFLOW = {
    "4": {"class_type": "LoadImage", "inputs": {"image": "%char_avatar%"}},
    "6": {
        "class_type": "EmptySD3LatentImage",
        "inputs": {"width": "%width%", "height": "%height%", "batch_size": 4},
    },
    "9": {"class_type": "CLIPTextEncode", "inputs": {"text": "%prompt%, clean artwork"}},
    "10": {"class_type": "CLIPTextEncode", "inputs": {"text": "%negative_prompt%"}},
    "11": {"class_type": "KSampler", "inputs": {"seed": "%seed%", "steps": 10}},
    "13": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x"}},
}
PLAIN = {
    "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "%prompt%"}},
    "7": {"class_type": "KSampler", "inputs": {"seed": 1, "steps": 4}},
    "9": {"class_type": "SaveImage", "inputs": {}},
}


def test_a_workflow_is_checked_and_filled() -> None:
    assert images.check_workflow(WORKFLOW) == {"references": True, "nodes": 6}
    assert images.check_workflow(PLAIN)["references"] is False
    with pytest.raises(ValueError, match="%prompt%"):
        images.check_workflow({"1": {"class_type": "SaveImage", "inputs": {}}})
    with pytest.raises(ValueError, match="导出（API）"):
        images.check_workflow({"nodes": [], "links": []})
    values = {"prompt": "猫", "negative": "丑", "seed": 7, "width": 832, "height": 1216, "reference": "a.png"}
    filled = images.fill_workflow(WORKFLOW, values)
    assert filled["6"]["inputs"] == {"width": 832, "height": 1216, "batch_size": 1}
    assert filled["9"]["inputs"]["text"] == "猫, clean artwork" and filled["10"]["inputs"]["text"] == "丑"
    assert filled["11"]["inputs"]["seed"] == 7 and filled["4"]["inputs"]["image"] == "a.png"
    plain = images.fill_workflow(PLAIN, values)
    assert plain["7"]["inputs"]["seed"] == 7 and plain["5"]["inputs"]["width"] == 832


class Comfy:
    """A ComfyUI: queues a prompt, has it ready after `polls` looks at /history."""

    def __init__(self, *, polls: int = 2, fail: str = "", refuse: bool = False) -> None:
        self.polls, self.fail, self.refuse = polls, fail, refuse
        self.prompt: dict[str, Any] = {}
        self.uploaded: list[bytes] = []
        self.dropped: list[Any] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/system_stats":
            devices = [
                {"name": "cuda:0 NVIDIA GeForce RTX 5090 : cudaMallocAsync", "vram_total": 34190000000}
            ]
            return httpx.Response(200, json={"system": {"comfyui_version": "0.4.0"}, "devices": devices})
        if path == "/upload/image":
            self.uploaded.append(request.content)
            return httpx.Response(200, json={"name": "nest-ref.png", "subfolder": "", "type": "input"})
        if path == "/prompt":
            if self.refuse:
                errors = {
                    "1": {
                        "class_type": "UNETLoader",
                        "errors": [
                            {
                                "type": "value_not_in_list",
                                "message": "Value not in list",
                                "extra_info": {
                                    "input_name": "unet_name",
                                    "received_value": "krea.safetensors",
                                },
                            }
                        ],
                    }
                }
                return httpx.Response(
                    400, json={"error": {"message": "Prompt outputs failed"}, "node_errors": errors}
                )
            self.prompt = json.loads(request.content)["prompt"]
            return httpx.Response(200, json={"prompt_id": "p1"})
        if path == "/history/p1":
            self.polls -= 1
            if self.polls > 0:
                return httpx.Response(200, json={})
            if self.fail:
                failed = {"node_type": "KSampler", "node_id": "11", "exception_message": self.fail}
                status = {"status_str": "error", "messages": [["execution_error", failed]]}
                return httpx.Response(200, json={"p1": {"status": status, "outputs": {}}})
            image = {"filename": "x_0001.png", "subfolder": "", "type": "output"}
            return httpx.Response(
                200, json={"p1": {"status": {"completed": True}, "outputs": {"13": {"images": [image]}}}}
            )
        if path == "/view":
            assert request.url.params["filename"] == "x_0001.png"
            return httpx.Response(200, content=png("purple"))
        if path == "/queue" and request.method == "GET":
            return httpx.Response(200, json={"queue_running": [[0, "p1"]], "queue_pending": []})
        self.dropped.append((request.method, path))
        return httpx.Response(200, json={})


async def comfy(
    server: Comfy, graph: dict[str, Any] = WORKFLOW, reference: bytes | None = None
) -> images.Drawn:
    async def no_wait(_: float) -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as http:
        return await images.comfy_draw(
            http,
            base_url="http://pc:8188/",
            graph=graph,
            prompt="一只猫",
            negative="",
            shape="landscape",
            reference=reference,
            sleep=no_wait,
        )


async def test_comfyui_uploads_the_reference_queues_and_fetches() -> None:
    server = Comfy()
    drawn = await comfy(server, reference=png("blue"))
    assert drawn.note == "" and Image.open(io.BytesIO(drawn.picture)).size == (64, 64)
    assert server.uploaded and server.prompt["4"]["inputs"]["image"] == "nest-ref.png"
    assert server.prompt["6"]["inputs"]["width"] == 1216 and server.prompt["9"]["inputs"]["text"].startswith(
        "一只猫"
    )

    blank = Comfy()
    assert "白图" in (await comfy(blank)).note
    plain = Comfy()
    assert "没照参考图" in (await comfy(plain, PLAIN, reference=png())).note and not plain.uploaded


async def test_comfyui_says_what_went_wrong() -> None:
    with pytest.raises(ProviderError, match="显存不够"):
        await comfy(Comfy(fail="CUDA out of memory. Tried to allocate 2 GiB"))
    with pytest.raises(ProviderError, match=r"ComfyUI 里没有「krea\.safetensors」"):
        await comfy(Comfy(refuse=True))
    slow = Comfy(polls=10**6)
    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as http:
        ticks = iter(range(10**6))

        async def no_wait(_: float) -> None:
            return None

        with pytest.raises(ProviderError, match="还没出图"):
            await images.comfy_draw(
                http,
                base_url="http://pc:8188",
                graph=PLAIN,
                prompt="猫",
                negative="",
                shape="square",
                reference=None,
                sleep=no_wait,
                clock=lambda: float(next(ticks)),
                run_limit=5,
            )
    assert ("POST", "/interrupt") in slow.dropped  # given up on: stopped in ComfyUI too


# -- the hub, through the app -----------------------------------------------------------------------------


class Services:
    """Every outside service of a test: the relay, Google and ComfyUI, by host."""

    def __init__(self) -> None:
        self.relay, self.comfy = Relay(), Comfy()
        self.google: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "relay":
            return self.relay(request)
        if request.url.host == "pc":
            return self.comfy(request)
        self.google.append(json.loads(request.content) if request.content else {})
        part = {"inlineData": {"mimeType": "image/png", "data": b64(png("green"))}}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [part]}}]})


async def services(w: World) -> Services:
    fake = Services()
    hub = w.state.painter
    hub._transport = httpx.MockTransport(fake)
    hub._comfy_options = {"poll": 0}
    w.state.secrets.set("NEST_KEY_RELAY", "sk-relay")
    w.state.secrets.set("NEST_KEY_GOOGLE", "AIza-test")
    for config in (
        ProviderConfig(
            id="relay", kind="openai_chat", base_url="http://relay/v1", model="chat", key_ref="NEST_KEY_RELAY"
        ),
        ProviderConfig(
            id="google",
            kind="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model="gemini-3-flash",
            key_ref="NEST_KEY_GOOGLE",
        ),
    ):
        await w.state.repo.upsert_provider(config)
        w.state.providers.runtimes[config.id] = ProviderRuntime(
            config, FakeProvider(name=config.id, default=""), w.state.repo.record_llm_call
        )
    return fake


async def test_a_nest_that_never_set_it_draws_with_codex(world: World) -> None:  # noqa: F811
    shown = (await world.http.get("/api/painting")).json()
    assert shown["settings"]["default"] == "codex" and not shown["painters"][0]["ready"]
    assert "Codex" in shown["painters"][0]["why"]
    assert (await world.http.get("/api/stickers")).json()["can_draw"] is False


async def test_stickers_drawn_with_the_relay_from_her_picture(world: World) -> None:  # noqa: F811
    fake = await services(world)
    bad = await world.http.patch("/api/painting", json={"default": "comfyui:nope"})
    assert bad.status_code == 422
    saved = await world.http.patch(
        "/api/painting", json={"default": "openai", "openai_provider": "relay", "openai_model": "gpt-image-1"}
    )
    assert saved.status_code == 200, saved.text
    painters = {p["id"]: p for p in saved.json()["painters"]}
    assert painters["openai"]["ready"] and not painters["gemini"]["ready"]
    assert {"id": "relay", "model": "chat"} in saved.json()["models"]["openai"]
    assert "sk-relay" not in saved.text
    assert (await world.http.get("/api/stickers")).json()["can_draw"] is True

    await world.http.put(f"/api/bots/{WHALE}/avatar/custom", content=png("blue", 96))
    drawn = await world.http.post("/api/stickers/draw", json={"idea": "开心地跳起来", "bot_id": WHALE})
    assert drawn.status_code == 200, drawn.text
    assert drawn.json()["kind"] == "drawn" and drawn.json()["note"] == ""
    _, path, body = fake.relay.asked[-1]
    assert path == "/v1/images/edits" and "开心地跳起来" in body["prompt"]
    logged = await world.row(
        "SELECT provider_id, model, status, purpose FROM llm_calls ORDER BY id DESC LIMIT 1"
    )
    assert dict(logged) == {"provider_id": "relay", "model": "gpt-image-1", "status": "ok", "purpose": "draw"}


async def test_each_use_may_have_its_own(world: World) -> None:  # noqa: F811
    fake = await services(world)
    refused = await world.http.post("/api/painting/workflows", json={"name": "坏的", "graph": {"1": {}}})
    assert refused.status_code == 422
    added = await world.http.post("/api/painting/workflows", json={"name": "快速", "graph": PLAIN})
    assert added.status_code == 200, added.text
    assert added.json()["settings"]["workflows"] == [{"name": "快速", "references": False, "nodes": 4}]
    await world.http.patch(
        "/api/painting", json={"comfy_url": "http://pc:8188/", "gemini_provider": "google"}
    )
    chosen = await world.http.patch(
        "/api/painting", json={"default": "gemini", "uses": {"game": "comfyui:快速", "sticker": ""}}
    )
    assert chosen.status_code == 200, chosen.text
    shown = chosen.json()
    assert shown["settings"]["comfy_url"] == "http://pc:8188" and shown["settings"]["uses"] == {
        "game": "comfyui:快速"
    }
    painters = {p["id"]: p for p in shown["painters"]}
    assert painters["comfyui:快速"] == painters["comfyui:快速"] | {"ready": True, "references": False}

    hub = world.state.painter
    game = await hub.draw("一把雨伞", use="game")
    assert fake.comfy.prompt["6"]["inputs"]["text"] == "一把雨伞" and game.note == ""
    face = await hub.draw("她", use="sticker", references=[png("blue")])
    assert (
        face.note == ""
        and len([p for p in fake.google[-1]["contents"][0]["parts"] if "inlineData" in p]) == 1
    )
    # A 画法 that cannot take her picture may still draw her, said so.
    await world.http.patch("/api/painting", json={"uses": {"sticker": "comfyui:快速"}})
    unlike = await hub.draw("她", use="sticker", references=[png("blue")])
    assert "不像她" in unlike.note

    gone = await world.http.delete("/api/painting/workflows/快速")
    assert gone.status_code == 200 and gone.json()["settings"]["uses"] == {}
    assert (await world.http.delete("/api/painting/workflows/快速")).status_code == 404


async def test_check_and_try(world: World) -> None:  # noqa: F811
    await services(world)
    await world.http.patch(
        "/api/painting",
        json={"openai_provider": "relay", "openai_model": "grok-imagine", "comfy_url": "http://pc:8188"},
    )
    await world.http.post("/api/painting/workflows", json={"name": "快速", "graph": PLAIN})
    checked = (await world.http.post("/api/painting/check", json={"painter": "openai"})).json()
    assert checked["ok"] and "列表里没有 grok-imagine" in checked["text"]
    checked = (await world.http.post("/api/painting/check", json={"painter": "comfyui:快速"})).json()
    assert checked == {
        "ok": True,
        "text": "连上了 ComfyUI 0.4.0，显卡 NVIDIA GeForce RTX 5090（32 GB）",
    }
    missing = (await world.http.post("/api/painting/check", json={"painter": "gemini"})).json()
    assert not missing["ok"] and "Gemini" in missing["text"]
    tried = (
        await world.http.post("/api/painting/try", json={"painter": "openai", "shape": "landscape"})
    ).json()
    assert tried["ok"] and tried["picture"].startswith("data:image/png;base64,") and tried["note"] == ""
