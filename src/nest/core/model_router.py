"""Per-bot model selection. Concurrency, retries and call accounting belong to ProviderRuntime."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from nest.llm.base import ChatMessage, Completion, ProviderError, TextSink, Tool, ToolRunner
from nest.llm.purpose import current
from nest.llm.runtime import ProviderRegistry, ProviderRuntime, ProviderUnavailable
from nest.storage.bots import BotConfig

log = logging.getLogger(__name__)


class _Choice(NamedTuple):
    runtime: ProviderRuntime | None
    purpose_override: bool = False


@dataclass
class ModelRouter:
    providers: ProviderRegistry
    lookup: Callable[[str], BotConfig | None]
    by_purpose: dict[str, str | None] = field(default_factory=dict)

    def _choose(self, bot: BotConfig) -> _Choice:
        now = time.time()
        preferred = self.providers.get(self.by_purpose.get(current()))
        if preferred is not None and preferred.health.open_until <= now:
            return _Choice(preferred, purpose_override=True)

        live = self.lookup(bot.id) or bot
        own = self.providers.get(live.provider_id)
        if own is None or own.health.open_until > now:
            backup = self.providers.get(live.backup_provider_id)
            if backup is not None and backup.health.open_until <= now:
                return _Choice(backup)
        # If both are paused, the caller needs the primary's breaker state to explain why.
        return _Choice(own)

    def select(self, bot: BotConfig) -> ProviderRuntime | None:
        """Inspect the current choice. Do not keep it across awaits or configuration reloads."""
        return self._choose(bot).runtime

    def vision(self, bot: BotConfig) -> ProviderRuntime | None:
        """A vision fallback must actually see images, independent of small-talk settings."""
        live = self.lookup(bot.id) or bot
        for key in (live.provider_id, live.backup_provider_id):
            runtime = self.providers.get(key)
            if runtime is not None and runtime.can_see and runtime.health.open_until <= time.time():
                return runtime
        return None

    def for_task(self, bot: BotConfig) -> ProviderRuntime | None:
        """Select once before a stateful task; never replay a tool conversation on another model."""
        live = self.lookup(bot.id) or bot
        worker = self.providers.get(live.task_provider_id)
        if worker is not None and worker.can_use_tools:
            return worker
        return self.select(live)

    async def complete(
        self,
        bot: BotConfig,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int,
        search: bool = False,
        tools: Sequence[Tool] = (),
        run: ToolRunner | None = None,
        on_text: TextSink | None = None,
    ) -> tuple[Completion, int, ProviderRuntime]:
        """Try at most one alternate. Return the call id and the runtime that actually answered."""
        choice = self._choose(bot)
        if choice.runtime is None:
            raise ProviderUnavailable("这个 bot 的模型刚被移除")

        async def call(runtime: ProviderRuntime) -> tuple[Completion, int, ProviderRuntime]:
            completion, call_id = await runtime.complete(
                messages,
                bot_id=bot.id,
                max_tokens=max_tokens,
                search=search and runtime.can_search,
                tools=tools,
                run=run,
                on_text=on_text,
            )
            return completion, call_id, runtime

        try:
            return await call(choice.runtime)
        except (ProviderUnavailable, ProviderError) as exc:
            # The role of the failed call is fixed, but the bot and runtimes may have changed.
            live = self.lookup(bot.id) or bot
            key = live.provider_id if choice.purpose_override else live.backup_provider_id
            alternate = self.providers.get(key)
            if alternate is None or alternate is choice.runtime or alternate.health.open_until > time.time():
                raise
            log.info("%s 的模型失败（%s），改用模型 %s", bot.name, exc, alternate.config.id)
            return await call(alternate)
