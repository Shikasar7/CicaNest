"""Partial startup, cancellation and shutdown use the same dependency order."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from nest import app as assembly
from nest.config import Settings
from nest.core.brain import Policy
from nest.core.events import ChannelInfo, ChannelRef, ChannelsSeen
from nest.storage.accounts import upsert_account
from tests.conftest import TOKEN, models_down
from tests.fakes.llm import ToolCall
from tests.helpers import eventually
from tests.test_bot_settings_api import AUTH, World, factory, seed
from tests.test_bot_settings_api import TOKEN as API_TOKEN
from tests.test_tasks import _begin
from tests.test_tools import claude_chat, model


@pytest.fixture
def app(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(assembly, "docker_cli", lambda: None)
    return assembly.create_app(
        settings.model_copy(update={"remote": True}), token=TOKEN, knowledge_transport=models_down()
    )


def check_stopped(app, before):
    assert app.state.name_learner.done()
    assert app.state.logs not in logging.getLogger("nest").handlers
    assert not (asyncio.all_tasks() - before)


async def test_startup_error_closes_database(app, monkeypatch):
    before = asyncio.all_tasks()
    failure = RuntimeError("plugin failed")
    monkeypatch.setattr(assembly.PluginManager, "load", AsyncMock(side_effect=failure))
    try:
        with pytest.raises(RuntimeError) as caught:
            async with app.router.lifespan_context(app):
                pytest.fail("unexpected startup")
        assert caught.value is failure
        with pytest.raises(ValueError):
            await app.state.db.schema_version()
        check_stopped(app, before)
    finally:
        await app.state.db.close()


async def test_cancel_after_partial_hub_start(app, monkeypatch):
    before = asyncio.all_tasks()
    started = asyncio.Event()
    start = assembly.Hub.start

    async def delayed(hub):
        await start(hub)
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(assembly.Hub, "start", delayed)

    async def run():
        async with app.router.lifespan_context(app):
            pytest.fail("unexpected startup")

    task = asyncio.create_task(run())
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert app.state.knowledge._client.is_closed
    check_stopped(app, before)


async def test_startup_failure_remains_primary_when_cleanup_also_fails(app, monkeypatch, caplog):
    before = asyncio.all_tasks()
    start = assembly.RoutineKeeper.start

    async def fail_after_start(keeper):
        await start(keeper)
        raise RuntimeError("late startup failure")

    monkeypatch.setattr(assembly.RoutineKeeper, "start", fail_after_start)
    monkeypatch.setattr(assembly.McpHub, "close", AsyncMock(side_effect=RuntimeError("cleanup failure")))
    with pytest.raises(RuntimeError, match="late startup failure"):
        async with app.router.lifespan_context(app):
            pytest.fail("unexpected startup")
    assert "cleanup failure" in caplog.text
    with pytest.raises(ValueError):
        await app.state.db.schema_version()
    check_stopped(app, before)


@pytest.mark.parametrize("fail", [False, True])
async def test_stop_all_in_dependency_order(app, monkeypatch, fail):
    before = asyncio.all_tasks()
    calls = []

    def trace(cls, method="stop"):
        original = getattr(cls, method)

        async def stop(self):
            calls.append(f"{cls.__name__}.{method}" if cls is assembly.Hub else cls.__name__)
            await original(self)
            if fail and cls is assembly.RoutineKeeper:
                raise RuntimeError("routine stop failed")

        monkeypatch.setattr(cls, method, stop)

    for cls in (assembly.RoutineKeeper, assembly.Brain, assembly.TaskKeeper, assembly.Drawing):
        trace(cls)
    trace(assembly.Hub, "disconnect")
    trace(assembly.Hub, "finish")
    trace(assembly.ProviderRegistry, "aclose")
    trace(assembly.Database, "close")

    async def run():
        async with app.router.lifespan_context(app):
            assert not app.state.name_learner.done()

    if fail:
        with pytest.raises(RuntimeError, match="routine stop failed"):
            await run()
    else:
        await run()
    assert calls == [
        "RoutineKeeper",
        "Hub.disconnect",
        "Brain",
        "TaskKeeper",
        "Hub.finish",
        "Drawing",
        "ProviderRegistry",
        "Database",
    ]
    check_stopped(app, before)


async def test_broken_adapter_cannot_strand_dispatch_or_other_adapters(app, caplog):
    before = asyncio.all_tasks()

    async def last_event_then_fail():
        channel = ChannelRef("qq", "1", "group", "42")
        await app.state.hub.emit(ChannelsSeen((ChannelInfo(channel, "last update"),)))
        raise RuntimeError("adapter stop failed")

    first = AsyncMock(side_effect=last_event_then_fail)
    second = AsyncMock()
    with pytest.raises(RuntimeError, match="adapter stop failed"):
        async with app.router.lifespan_context(app):
            await upsert_account(
                app.state.db, platform="qq", self_id="1", name="test", http_url="http://x", ws_url="ws://x/"
            )
            app.state.hub.adapters.update(
                {"qq:1": SimpleNamespace(stop=first), "qq:2": SimpleNamespace(stop=second)}
            )
    second.assert_awaited_once()
    assert "qq:1" in caplog.text  # which account it was
    check_stopped(app, before)
    db = await assembly.Database.open(app.state.settings.db_path)
    try:
        saved = await db.fetchone("SELECT name FROM channels WHERE external_id = '42'")
        assert saved is not None and saved["name"] == "last update"
    finally:
        await db.close()


async def test_a_task_finishing_while_nest_stops_still_reports_in_the_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The adapters are gone and the brain is stopping, but what a task says must still be stored: the
    task is done, so the next start does not say it again."""
    channels = await seed(tmp_path)
    settings = Settings(home=tmp_path, port=18800, _env_file=None)
    app = assembly.create_app(
        settings, token=API_TOKEN, provider_factory=factory, policy=Policy(quiet_seconds=0.01)
    )
    before = asyncio.all_tasks()
    entered, gate = asyncio.Event(), asyncio.Event()
    stop = assembly.Brain.stop
    task_id = 0

    async def slow_run(name: str, given: dict[str, Any]) -> str:
        entered.set()
        await gate.wait()
        return "没有提醒"

    async def finish_meanwhile(brain: Any) -> None:
        gate.set()
        await eventually(lambda: not app.state.tasks.running(task_id))
        await stop(brain)

    monkeypatch.setattr(assembly.Brain, "stop", finish_meanwhile)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=settings.base_url, headers=AUTH) as http:
            world = World(http, app, channels)
            chat = await claude_chat(world)
            tools = world.state.brain.tools
            for_task = tools.for_task
            tools.for_task = lambda *args, **kw: (for_task(*args, **kw)[0], slow_run)
            model(world).queue(ToolCall("list_reminders"), "查完了，没有提醒。")
            task_id = await _begin(world, chat)
            await asyncio.wait_for(entered.wait(), 5)
    assert not (asyncio.all_tasks() - before)
    db = await assembly.Database.open(settings.db_path)
    try:
        task = await db.fetchone("SELECT status FROM tasks WHERE id = ?", (task_id,))
        assert task is not None and task["status"] == "done"
        said = await db.fetchall("SELECT id FROM messages WHERE text LIKE '%查完了%'")
        assert len(said) == 1
    finally:
        await db.close()


async def test_a_stuck_queue_is_reported_and_does_not_hold_up_the_stop(monkeypatch, caplog) -> None:
    from nest.core import hub as module

    monkeypatch.setattr(module, "DRAIN_SECONDS", 0.05)
    monkeypatch.setattr(module, "LAST_DRAIN_SECONDS", 0.05)
    before = asyncio.all_tasks()

    async def stuck(_infos: Any) -> None:
        await asyncio.Event().wait()

    hub = module.Hub(None, SimpleNamespace(name_channels=stuck), None, None)  # type: ignore[arg-type]
    hub._spawn(hub._dispatch(), "hub:dispatch")
    info = ChannelInfo(ChannelRef("qq", "1", "group", "42"), "x")
    for _ in range(3):
        await hub.emit(ChannelsSeen((info,)))
    await asyncio.wait_for(hub.stop(), 2)
    assert "还有 2 条" in caplog.text  # the third is the one it is stuck on
    assert not (asyncio.all_tasks() - before)
