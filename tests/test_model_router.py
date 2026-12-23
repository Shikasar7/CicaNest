"""Bot model routing, independent of the scheduler and of network retries."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nest.core.model_router import ModelRouter
from nest.llm.base import ChatMessage, Completion, ProviderError, Tool
from nest.llm.purpose import using
from nest.llm.runtime import ProviderRegistry, ProviderUnavailable
from nest.storage.bots import BotConfig

BOT = BotConfig("desk:1", "desk:1", "1", "Ada", (), "main", "live", {}, backup_provider_id="spare")
MESSAGES = [ChatMessage("user", "hello")]


def runtime(name):
    return SimpleNamespace(
        config=SimpleNamespace(id=name),
        health=SimpleNamespace(open_until=0),
        can_search=False,
        can_use_tools=False,
        can_see=False,
        complete=AsyncMock(return_value=(Completion(name, 1), 42)),
    )


@pytest.fixture
def models():
    registry = ProviderRegistry()
    registry.runtimes.update({key: runtime(key) for key in ("main", "spare", "mini", "new")})
    bots = {BOT.id: BOT}
    router = ModelRouter(registry, bots.get)
    router.by_purpose = {"life": "mini"}
    return router, registry.runtimes, bots


def test_selection_checks_purpose_health_and_latest_configuration(models):
    router, pool, bots = models
    assert router.select(BOT) is pool["main"]
    with using("life"):
        assert router.select(BOT) is pool["mini"]
        pool["mini"].health.open_until = float("inf")
        assert router.select(BOT) is pool["main"]
    pool["main"].health.open_until = float("inf")
    assert router.select(BOT) is pool["spare"]
    pool["spare"].health.open_until = float("inf")
    assert router.select(BOT) is pool["main"]  # keep its breaker information for the decision
    bots[BOT.id] = replace(BOT, provider_id="new")
    assert router.select(BOT) is pool["new"]
    pool["new"] = runtime("replacement")
    assert router.select(BOT) is pool["new"]


def test_vision_and_tasks_have_their_own_capability_rules(models):
    router, pool, bots = models
    bots[BOT.id] = replace(BOT, task_provider_id="new")
    pool["spare"].can_see = pool["mini"].can_see = True
    with using("life"):
        assert router.vision(BOT) is pool["spare"]
        pool["spare"].health.open_until = float("inf")
        assert router.vision(BOT) is None
    assert router.for_task(BOT) is pool["main"]
    pool["new"].can_use_tools = True
    assert router.for_task(BOT) is pool["new"]


async def test_in_flight_purpose_change_keeps_the_route_but_refreshes_the_destination(models):
    router, pool, bots = models

    async def switched(*args, **kwargs):
        router.by_purpose = {}
        bots[BOT.id] = replace(BOT, provider_id="new")
        raise ProviderUnavailable("switched")

    pool["mini"].complete.side_effect = switched
    with using("life"):
        _, _, used = await router.complete(BOT, MESSAGES, max_tokens=10)
    assert used is pool["new"]
    pool["main"].complete.assert_not_awaited()
    pool["spare"].complete.assert_not_awaited()


async def test_backup_refreshes_capabilities_and_forwards_call_arguments(models):
    router, pool, bots = models

    async def switched(*args, **kwargs):
        bots[BOT.id] = replace(BOT, backup_provider_id="new")
        raise ProviderError("failed", retryable=False)

    pool["main"].complete.side_effect = switched
    pool["main"].can_search = True
    tools, run, sink = [Tool("echo", "Echo")], AsyncMock(), [].append
    result, call_id, used = await router.complete(
        BOT, MESSAGES, max_tokens=20, search=True, tools=tools, run=run, on_text=sink
    )
    assert result.text == "new" and call_id == 42 and used is pool["new"]
    for name in ("main", "new"):
        pool[name].complete.assert_awaited_once_with(
            MESSAGES, bot_id=BOT.id, max_tokens=20, search=name == "main", tools=tools, run=run, on_text=sink
        )
    pool["spare"].complete.assert_not_awaited()


async def test_no_third_call_and_last_failure_surfaces(models):
    router, pool, _ = models
    pool["mini"].complete.side_effect = ProviderUnavailable("mini failed")
    pool["main"].complete.side_effect = ProviderUnavailable("main failed")
    with using("life"), pytest.raises(ProviderUnavailable, match="main failed"):
        await router.complete(BOT, MESSAGES, max_tokens=10)
    pool["spare"].complete.assert_not_awaited()


@pytest.mark.parametrize("failure", [asyncio.CancelledError, ValueError])
async def test_cancellation_and_programming_errors_do_not_trigger_fallback(models, failure):
    router, pool, _ = models
    pool["main"].complete.side_effect = failure()
    with pytest.raises(failure):
        await router.complete(BOT, MESSAGES, max_tokens=10)
    pool["spare"].complete.assert_not_awaited()


@pytest.mark.parametrize("reason", ["same", "paused", "missing"])
async def test_an_unusable_backup_is_not_retried(models, reason):
    router, pool, bots = models
    if reason == "same":
        bots[BOT.id] = replace(BOT, backup_provider_id="main")
    elif reason == "paused":
        pool["spare"].health.open_until = float("inf")
    else:
        del pool["spare"]
    pool["main"].complete.side_effect = ProviderUnavailable("unavailable")
    with pytest.raises(ProviderUnavailable, match="unavailable"):
        await router.complete(BOT, MESSAGES, max_tokens=10)
    pool["main"].complete.assert_awaited_once()
    if "spare" in pool:
        pool["spare"].complete.assert_not_awaited()


async def test_no_runtime_left(models):
    router, pool, _ = models
    pool.clear()
    with pytest.raises(ProviderUnavailable, match="移除"):
        await router.complete(BOT, MESSAGES, max_tokens=10)
