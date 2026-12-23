"""Prompt context enriches history and new messages together without changing their contents."""

from dataclasses import replace
from unittest.mock import AsyncMock

from nest.core.chat_context import ChatContext
from nest.core.events import ReactionEvent, RecallEvent
from nest.storage.bots import BotRepo
from tests.test_storage_messages import GROUP, message, store  # noqa: F401


async def test_one_batch_for_history_and_new_lines(store, monkeypatch):  # noqa: F811
    channel = await store.channel_id(GROUP)
    await store.save(message("1", "original   words"))
    first = await store.save(replace(message("2"), reply_to="1"))
    second = await store.save(replace(message("3"), reply_to="1"))
    await store.react(ReactionEvent(GROUP, "2", "1", "Ada", "⭐", 100))
    await store.react(ReactionEvent(GROUP, "3", "2", "Ben", "👍", 110))
    calls = AsyncMock(wraps=store.db.fetchall)
    monkeypatch.setattr(store.db, "fetchall", calls)

    reader = ChatContext(BotRepo(store.db), store)
    history, batch = await reader.annotate(channel, [first], [second])
    assert calls.await_count == 2  # one for all originals, one for reactions
    assert history == [first | {"quoted": "小明：original words", "reacted": "（Ada 贴了 ⭐）"}]
    assert batch == [second | {"quoted": "小明：original words", "reacted": "（Ben 贴了 👍）"}]
    assert "quoted" not in first and "reacted" not in second


async def test_both_lists_exclude_hidden_recalled_and_pre_topic_originals(store):  # noqa: F811
    channel = await store.channel_id(GROUP)
    await store.save(message("old", at=1))
    start = await store.save(message("start", at=2))
    hidden = await store.save(message("hidden", at=3))
    await store.save(message("gone", at=4))
    await store.start_topic(start["id"], [channel])
    await store.set_hidden(hidden["id"], True)
    await store.recall(RecallEvent(GROUP, "gone", 5))
    rows = [{"reply_to": ref} for ref in ("old", "hidden", "gone", "missing")]
    reader = ChatContext(BotRepo(store.db), store)
    assert await reader.annotate(channel, rows, rows) == (rows, rows)


async def test_context_before_batch_restores_own_voice_and_respects_limit(store, monkeypatch):  # noqa: F811
    channel = await store.channel_id(GROUP)
    await store.save(message("1", at=1))
    await store.save(replace(message("2", "[语音]", at=2), from_self=True))
    asked = await store.save(message("3", at=3))
    await store.save(message("4", at=4))
    repo = BotRepo(store.db)
    voice = AsyncMock(return_value={"2": "hello"})
    monkeypatch.setattr(repo, "voiced", voice)
    history = await ChatContext(repo, store).history("qq:10001", channel, [asked], 1)
    voice.assert_awaited_once_with("qq:10001", channel, ["2"])
    assert [r["text"] for r in history] == ["（语音）hello"]
