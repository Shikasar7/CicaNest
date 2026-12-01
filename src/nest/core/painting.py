"""画图: which way nest draws a picture, for each thing it draws, like 语音 is for speech.

Four ways (画法): Codex (the ChatGPT subscription, as before), an OpenAI-compatible images API, Gemini's
image models, and a ComfyUI workflow. The OpenAI-compatible one and Gemini borrow a model already added on
the 模型 page (its address, key and proxy): only the image model's name is set here. ComfyUI takes its
address and imported workflows (each one its own 画法, `comfyui:<name>`).

A default 画法, and each use (表情包, 她画图, 你画我猜, 桌宠) may have its own. Settings live in
settings["painting"]; a nest that never set them draws with the first Codex model, as it always did.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any

import httpx

from nest.llm import google_auth, images
from nest.llm import purpose as purposes
from nest.llm.base import ProviderError
from nest.llm.gemini import api_base, model_name
from nest.llm.http import client
from nest.llm.images import Drawn, Memo
from nest.llm.runtime import ProviderRegistry, ProviderRuntime, ProviderUnavailable
from nest.secrets import SecretStore
from nest.storage.db import Database
from nest.storage.settings import SettingsRepo

log = logging.getLogger(__name__)

SETTINGS_KEY = "painting"
USES = {"sticker": "表情包", "picture": "她画图", "game": "你画我猜", "pet": "桌宠"}
LIKENESS_USES = (
    "sticker",
    "pet",
)  # drawn from her picture: a 画法 that cannot take one may not look like her
OPENAI_KINDS = ("openai_chat", "openai_responses")
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash-image"
WORKFLOW_MAX = 40
TRY_PROMPT = "一只坐在窗台上晒太阳的橘猫，水彩风格"
Recorder = Callable[..., Awaitable[int]]


@dataclass(frozen=True)
class PaintingConfig:
    """Saved in settings["painting"]; everything else is a default."""

    default: str = "codex"  # a 画法: "codex" | "openai" | "gemini" | "comfyui:<workflow>"
    uses: dict[str, str] = field(default_factory=dict)  # use -> its own 画法 ("" or missing: the default)
    codex_provider: str = ""  # "" = the first Codex model
    openai_provider: str = ""
    openai_model: str = ""
    openai_edit_model: str = ""  # with a reference picture, when the service names it apart ("" = the same)
    gemini_provider: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    comfy_url: str = ""
    comfy_negative: str = ""
    workflows: list[dict[str, Any]] = field(default_factory=list)  # [{name, graph}]


EDITABLE = tuple(PaintingConfig.__dataclass_fields__)


@dataclass(frozen=True)
class Status:
    ready: bool
    why: str = ""  # what it still needs, when not ready
    references: bool = True  # it can draw from a reference picture


class PainterHub:
    def __init__(
        self,
        db: Database,
        providers: ProviderRegistry,
        secrets: SecretStore | None,
        *,
        record: Recorder | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        comfy_options: dict[str, Any] | None = None,
    ) -> None:
        self.settings = SettingsRepo(db)
        self.providers = providers
        self.secrets = secrets
        self.config = PaintingConfig()
        self._record = record
        self._transport = transport
        self._comfy_options = dict(comfy_options or {})  # tests: a quick poll
        self.memo = Memo()
        # One picture at a time, whatever it is for (表情包, 桌宠, 她画图, 你画我猜): a subscription or a paid
        # service has rate limits, and a ComfyUI runs one at a time anyway.
        self._line = asyncio.Lock()
        self.waiting = 0  # pictures waiting for the one being drawn

    async def reload(self) -> None:
        stored = (await self.settings.all()).get(SETTINGS_KEY)
        values = {k: v for k, v in stored.items() if k in EDITABLE} if isinstance(stored, dict) else {}
        try:
            self.config = replace(PaintingConfig(), **values)
        except TypeError:
            self.config = PaintingConfig()

    async def save(self, values: dict[str, Any]) -> None:
        merged = asdict(self.config) | {k: v for k, v in values.items() if k in EDITABLE}
        await self.settings.set_many({SETTINGS_KEY: merged})
        await self.reload()

    # -- which 画法 ----------------------------------------------------------------------------------------

    def painters(self) -> list[str]:
        return ["codex", "openai", "gemini", *(f"comfyui:{w['name']}" for w in self.config.workflows)]

    def label(self, painter: str) -> str:
        if painter.startswith("comfyui:"):
            return f"ComfyUI · {painter.removeprefix('comfyui:')}"
        return {"codex": "Codex（ChatGPT 订阅）", "openai": "OpenAI 兼容", "gemini": "Gemini"}.get(
            painter, painter
        )

    def choice(self, use: str) -> str:
        return self.config.uses.get(use) or self.config.default

    def _runtime(self, provider_id: str, kinds: Sequence[str]) -> ProviderRuntime | None:
        runtime = self.providers.get(provider_id)
        return runtime if runtime is not None and runtime.config.kind in kinds else None

    def codex(self) -> ProviderRuntime | None:
        if self.config.codex_provider:
            chosen = self._runtime(self.config.codex_provider, ("codex",))
            if chosen is not None:
                return chosen
        return self.providers.drawing()

    def _workflow(self, painter: str) -> dict[str, Any] | None:
        name = painter.removeprefix("comfyui:")
        return next((w for w in self.config.workflows if w.get("name") == name), None)

    def status(self, painter: str) -> Status:
        config = self.config
        if painter == "codex":
            if self.codex() is None:
                return Status(
                    False, "先在「模型」页加一个 Codex（ChatGPT 订阅）模型，或在「画图」页换一种画法"
                )
            return Status(True)
        if painter == "openai":
            if not config.openai_provider:
                return Status(False, "在「画图」页选一个 OpenAI 兼容的模型（先在「模型」页加好）")
            if self._runtime(config.openai_provider, OPENAI_KINDS) is None:
                return Status(False, f"「模型」页没有 {config.openai_provider} 这一项了，在「画图」页重新选")
            if not config.openai_model.strip():
                return Status(False, "在「画图」页填画图模型名，比如 gpt-image-1、grok-imagine")
            return Status(True)
        if painter == "gemini":
            if not config.gemini_provider:
                return Status(False, "在「画图」页选一个 Gemini 模型（先在「模型」页加好）")
            if self._runtime(config.gemini_provider, ("gemini",)) is None:
                return Status(False, f"「模型」页没有 {config.gemini_provider} 这一项了，在「画图」页重新选")
            return Status(True)
        if painter.startswith("comfyui:"):
            workflow = self._workflow(painter)
            if workflow is None:
                return Status(
                    False,
                    f"没有「{painter.removeprefix('comfyui:')}」这个 ComfyUI 工作流了，在「画图」页重新选",
                )
            if not config.comfy_url.strip():
                return Status(False, "在「画图」页填 ComfyUI 的地址")
            return Status(True, references="%char_avatar%" in _text(workflow.get("graph")))
        return Status(False, f"不认识的画法：{painter}")

    def ready(self, use: str) -> bool:
        return self.status(self.choice(use)).ready

    def why_not(self, use: str) -> str:
        return self.status(self.choice(use)).why

    # -- drawing ------------------------------------------------------------------------------------------

    async def draw(
        self,
        prompt: str,
        *,
        use: str,
        shape: str = "square",
        references: Sequence[bytes] = (),
        painter: str | None = None,
        bot_id: str | None = None,
    ) -> Drawn:
        """One picture with the 画法 chosen for `use` (or `painter`). `references`: pictures to draw her
        from. Raises ProviderUnavailable (no 画法 ready) or ProviderError (it did not draw)."""
        chosen = painter or self.choice(use)
        status = self.status(chosen)
        if not status.ready:
            raise ProviderUnavailable(status.why)
        notes = []
        if references and not status.references:
            notes.append("这个画法不能照参考图画，画出来可能不像她")
            references = ()
        if shape not in images.SHAPES:
            shape = "square"
        self.waiting += 1
        entered = False
        try:
            async with self._line:
                self.waiting -= 1
                entered = True
                if chosen == "codex":
                    runtime = self.codex()
                    if runtime is None:
                        raise ProviderUnavailable(self.status(chosen).why)
                    drawn = Drawn(await runtime.draw(prompt, tuple(images.data_url(r) for r in references)))
                else:
                    drawn = await self._logged(chosen, prompt, shape, references, bot_id)
        finally:
            if not entered:  # cancelled while it waited
                self.waiting -= 1
        return Drawn(drawn.picture, "；".join(n for n in (*notes, drawn.note) if n))

    async def _logged(
        self, painter: str, prompt: str, shape: str, references: Sequence[bytes], bot_id: str | None
    ) -> Drawn:
        provider_id, model = self._names(painter)
        started = time.time()
        try:
            drawn = await self._call(painter, prompt, shape, references)
        except ProviderError as exc:
            await self._log(bot_id, provider_id, model, started, "error", str(exc), len(prompt))
            raise
        await self._log(bot_id, provider_id, model, started, "ok", None, len(prompt))
        return drawn

    def _names(self, painter: str) -> tuple[str, str]:
        config = self.config
        if painter == "openai":
            return config.openai_provider, config.openai_model.strip()
        if painter == "gemini":
            return config.gemini_provider, model_name(config.gemini_model or DEFAULT_GEMINI_MODEL)
        return "comfyui", painter.removeprefix("comfyui:")

    async def _log(
        self,
        bot_id: str | None,
        provider_id: str,
        model: str,
        started: float,
        status: str,
        error: str | None,
        chars: int,
    ) -> None:
        if self._record is None:
            return
        try:
            await self._record(
                bot_id=bot_id,
                provider_id=provider_id,
                model=model,
                started_at=started,
                latency_ms=(time.time() - started) * 1000,
                status=status,
                error=error,
                prompt_chars=chars,
                output="[画了一张图]" if status == "ok" else None,
                purpose=purposes.current() or "draw",
            )
        except Exception:
            log.exception("画图的调用记录没存上")

    def _key(self, borrowed: ProviderRuntime) -> str:
        return self.secrets.get(borrowed.config.key_ref) if self.secrets is not None else ""

    def _client(self, proxy: str | None) -> httpx.AsyncClient:
        return client(timeout=images.DRAW_TIMEOUT, proxy=proxy or None, transport=self._transport)

    async def _call(self, painter: str, prompt: str, shape: str, references: Sequence[bytes]) -> Drawn:
        config = self.config
        if painter == "openai":
            borrowed = self._runtime(config.openai_provider, OPENAI_KINDS)
            assert borrowed is not None
            async with self._client(borrowed.config.options.get("proxy")) as http:
                return await images.openai_images(
                    http,
                    base_url=borrowed.config.base_url,
                    key=self._key(borrowed),
                    model=config.openai_model.strip(),
                    edit_model=config.openai_edit_model,
                    prompt=prompt,
                    shape=shape,
                    reference=references[0] if references else None,
                    memo=self.memo,
                )
        if painter == "gemini":
            borrowed = self._runtime(config.gemini_provider, ("gemini",))
            assert borrowed is not None
            async with self._client(borrowed.config.options.get("proxy")) as http:
                url, headers, secrets = await self._gemini(borrowed, http, ":generateContent")
                return await images.gemini_image(
                    http,
                    url=url,
                    headers=headers,
                    model=self._names("gemini")[1],
                    prompt=prompt,
                    shape=shape,
                    references=references,
                    secrets=secrets,
                )
        workflow = self._workflow(painter)
        assert workflow is not None
        async with self._client(None) as http:
            return await images.comfy_draw(
                http,
                base_url=config.comfy_url,
                graph=workflow["graph"],
                prompt=prompt,
                negative=config.comfy_negative,
                shape=shape,
                reference=references[0] if references else None,
                **self._comfy_options,
            )

    async def _gemini(
        self, borrowed: ProviderRuntime, http: httpx.AsyncClient, suffix: str
    ) -> tuple[str, dict[str, str], list[str]]:
        """The address of the image model, and how to sign in: the model's API key, or a token made from
        its Vertex AI credential, as the 模型 page's Gemini does."""
        key = self._key(borrowed)
        try:
            found = google_auth.credential(key)
        except ValueError:
            found = None
        model = self._names("gemini")[1]
        if found is None:
            base = api_base(borrowed.config.base_url)
            headers = {"x-goog-api-key": key} if key else {}
            return f"{base}/models/{model}{suffix}", headers, [key]
        try:
            token = await google_auth.access_token(found, http)
        except google_auth.AuthError as exc:
            raise ProviderError(str(exc), retryable=exc.retryable) from exc
        headers = {"authorization": f"Bearer {token}"}
        if found.kind == "authorized_user" and found.project:
            headers["x-goog-user-project"] = found.project
        return f"{api_base(borrowed.config.base_url, found.project)}/models/{model}{suffix}", headers, [token]

    async def check(self, painter: str) -> str:
        """Whether a 画法 works, without drawing. Raises ProviderUnavailable or ProviderError."""
        status = self.status(painter)
        if not status.ready:
            raise ProviderUnavailable(status.why)
        config = self.config
        if painter == "codex":
            runtime = self.codex()
            assert runtime is not None
            health = runtime.health_view()
            if not health["available"]:
                raise ProviderError(
                    f"{runtime.config.id} 暂时不能用：{health['last_error'] or '刚出过错'}", retryable=True
                )
            return f"用「模型」页的 {runtime.config.id}，可以画（要画一张才知道订阅额度还够不够）"
        if painter == "openai":
            borrowed = self._runtime(config.openai_provider, OPENAI_KINDS)
            assert borrowed is not None
            async with self._client(borrowed.config.options.get("proxy")) as http:
                return await images.openai_check(
                    http,
                    base_url=borrowed.config.base_url,
                    key=self._key(borrowed),
                    model=config.openai_model.strip(),
                )
        if painter == "gemini":
            borrowed = self._runtime(config.gemini_provider, ("gemini",))
            assert borrowed is not None
            async with self._client(borrowed.config.options.get("proxy")) as http:
                url, headers, _ = await self._gemini(borrowed, http, "")
                return await images.gemini_check(
                    http, url=url, headers=headers, model=self._names("gemini")[1]
                )
        async with self._client(None) as http:
            return await images.comfy_check(http, base_url=config.comfy_url)

    # -- the 画图 page ------------------------------------------------------------------------------------

    def view(self) -> dict[str, Any]:
        config = self.config
        settings = asdict(config)
        settings["workflows"] = [
            {"name": w["name"], **images.check_workflow(w["graph"])} for w in config.workflows if _valid(w)
        ]

        def models(kinds: Sequence[str]) -> list[dict[str, str]]:
            return [
                {"id": r.config.id, "model": r.config.model}
                for _, r in sorted(self.providers.runtimes.items())
                if r.config.kind in kinds
            ]

        return {
            "settings": settings,
            "painters": [
                {"id": p, "label": self.label(p), **asdict(self.status(p))} for p in self.painters()
            ],
            "uses": [
                {
                    "id": use,
                    "label": label,
                    "likeness": use in LIKENESS_USES,
                    "chosen": config.uses.get(use, ""),
                }
                for use, label in USES.items()
            ],
            "models": {
                "codex": models(("codex",)),
                "openai": models(OPENAI_KINDS),
                "gemini": models(("gemini",)),
            },
            "codex_now": (runtime.config.id if (runtime := self.codex()) else ""),
            "try_prompt": TRY_PROMPT,
        }


def _text(graph: Any) -> str:
    return json.dumps(graph, ensure_ascii=False)


def _valid(workflow: dict[str, Any]) -> bool:
    try:
        images.check_workflow(workflow.get("graph"))
    except ValueError:
        return False
    return True
