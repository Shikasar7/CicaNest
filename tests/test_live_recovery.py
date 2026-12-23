"""A slow SSE connection is resynchronised, never silently given a partial feed."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from nest.api.routes_live import events, messages
from nest.core.broadcast import CLOSED, RESYNC, Broadcaster
from nest.core.events import ChannelRef, MessageEvent
from nest.storage.accounts import upsert_account
from nest.storage.db import Database
from nest.storage.messages import MessageStore


async def test_overflow_ends_only_the_slow_stream_even_if_more_logs_arrive() -> None:
    bus = Broadcaster(queue_size=1)
    state = SimpleNamespace(broadcaster=bus, hub=SimpleNamespace(account_views=lambda: []))
    request = SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace())
    stream = (await events(request)).body_iterator
    assert "event: hello" in await anext(stream)
    fast = bus.subscribe()
    for kind in ("message", "log", "log", "message"):
        bus.publish(kind, {})
        assert fast.get_nowait() == (kind, {})
    assert f"event: {RESYNC}" in await anext(stream)
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    assert bus.subscriber_count == 1
    bus.close()
    assert fast.get_nowait() == (CLOSED, {})


async def test_shutdown_wins_even_when_the_queue_is_full() -> None:
    bus = Broadcaster(queue_size=2)
    queue = bus.subscribe()
    bus.publish("message", {})
    bus.publish("log", {})
    bus.close()
    assert queue.get_nowait() == (CLOSED, {})


async def test_reading_a_page_does_not_count_every_chat() -> None:
    class Store:
        async def has_channel(self, channel):
            return channel == 42

        async def recent(self, channel, *, limit, before):
            assert (channel, limit, before) == (42, 200, 501)
            return [{"id": 500}]

        async def with_reactions(self, channel, rows):
            return rows

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(store=Store())))
    assert await messages(request, 42, limit=200, before=501) == [{"id": 500}]


async def test_paging_back_from_a_cleaned_up_message_is_a_conflict(tmp_path: Path) -> None:
    """Not an empty page: the console reads the chat again instead of taking this for its beginning."""
    db = await Database.open(tmp_path / "nest.db")
    try:
        await upsert_account(
            db, platform="qq", self_id="10001", name="Demo", http_url="http://x", ws_url="ws://x/"
        )
        store = MessageStore(db)
        ref = ChannelRef("qq", "10001", "group", "42")
        old, kept = [
            await store.save(MessageEvent(ref, str(at), "7", "Demo", (), "line", at, backfilled=True))
            for at in (100, 200)
        ]
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(store=store)))
        channel = old["channel_id"]
        assert await messages(request, channel, limit=50, before=old["id"]) == []
        async with db.transaction() as conn:
            await conn.execute("DELETE FROM messages WHERE id = ?", (old["id"],))
        with pytest.raises(HTTPException) as refused:
            await messages(request, channel, limit=50, before=old["id"])
        assert refused.value.status_code == 409
        assert [m["id"] for m in await messages(request, channel, limit=50, before=None)] == [kept["id"]]
    finally:
        await db.close()
