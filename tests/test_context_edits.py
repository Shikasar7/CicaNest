"""上下文管理: changing by hand what the companions read of a chat (改, 不让她们看到, 新话题, the note)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from nest.core.brain import Policy
from nest.core.events import ChannelRef, MessageEvent, RecallEvent, Segment
from nest.llm.base import ProviderError
from tests.helpers import eventually
from tests.test_bot_settings_api import WHALE, World, world  # noqa: F401 (fixture)
from tests.test_desk import PERSON, private_chat, rows
from tests.test_desk_edits import model, say, talked

PLACE = f"qq:private:10001:{PERSON}"  # the whale's private chat with PERSON, as /api/groups keys it


def asked(w: World) -> str:
    return "\n".join(m.content for m in model(w).requests[-1])


async def group_message(w: World, n: int, text: str, *, backfilled: bool = False) -> list[dict[str, Any]]:
    """Something said in group 42, which the whale and the pony both see: their copies."""
    for uin in ("10001", "10002"):
        await w.state.store.save(
            MessageEvent(
                ChannelRef("qq", uin, "group", "42"),
                f"g{n}",
                "7",
                "小明",
                (Segment("text", {"text": text}), Segment("face", {"id": "1"})),
                f"{text}[表情]",
                1000.0 + n,
                backfilled=backfilled,
            )
        )
    return [
        r
        for r in [await w.state.store.by_external_id(w.channels[k], f"g{n}") for k in ("whale@42", "pony@42")]
        if r
    ]


async def test_left_out_and_edited_messages_are_what_she_reads(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    model(world).queue("香菜很好吃", "嗯嗯")
    await say(world, "我的秘密是香菜")
    await talked(world, chat, 1)
    mine, hers = await rows(world, chat)
    # 不让她们看到 your line, 改 hers: the log keeps both, she reads only the change.
    hidden = await world.http.patch(f"/api/messages/{mine['id']}", json={"hidden": True})
    assert hidden.status_code == 200 and hidden.json()["messages"][0]["hidden_at"]
    edited = await world.http.patch(f"/api/messages/{hers['id']}", json={"text": "我不吃香芹"})
    [now] = edited.json()["messages"]
    assert (
        now["text"] == "我不吃香芹"
        and now["edited_at"]
        and now["segments"][0]["data"]["text"] == "我不吃香芹"
    )
    assert {kind for kind, _ in world.events} >= {"edited"}
    await say(world, "在吗")
    await talked(world, chat, 2)
    prompt = asked(world)
    assert "香菜" not in prompt and "我不吃香芹" in prompt
    log = await rows(world, chat)
    assert log[0]["text"] == "我的秘密是香菜" and log[0]["hidden_at"]
    # Shown to her again.
    assert (await world.http.patch(f"/api/messages/{mine['id']}", json={"hidden": False})).status_code == 200
    assert (await world.state.store.heard(chat))[0]["text"] == "我的秘密是香菜"
    # Nothing to change, nothing there, nothing left.
    assert (await world.http.patch(f"/api/messages/{mine['id']}", json={})).status_code == 422
    assert (await world.http.patch("/api/messages/99999", json={"hidden": True})).status_code == 404
    assert (await world.http.patch(f"/api/messages/{mine['id']}", json={"text": "  "})).status_code == 422


async def test_a_new_topic_leaves_the_older_talk_and_its_note_out(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    model(world).queue("聊猫", "好的", "在呢")
    await say(world, "我们聊猫吧")
    await talked(world, chat, 1)
    await world.state.store.remember(chat, "之前一直在聊猫", 0)
    await say(world, "换个话题")
    await talked(world, chat, 2)
    fresh = (await rows(world, chat))[2]
    timeline = (await world.http.get(f"/api/groups/{PLACE}/timeline")).json()
    assert timeline["topic_from"] is None and timeline["note"] == "之前一直在聊猫"
    assert timeline["window_from"] == timeline["messages"][0]["id"]
    started = await world.http.put(f"/api/groups/{PLACE}/topic", json={"message_id": fresh["id"]})
    assert started.status_code == 200
    assert started.json()["topic_from"] == fresh["id"] and started.json()["note"] == ""
    assert started.json()["window_from"] == fresh["id"]
    await say(world, "在吗")
    await talked(world, chat, 3)
    prompt = asked(world)
    assert "聊猫" not in prompt and "换个话题" in prompt
    # Back to all of it.
    cleared = (await world.http.put(f"/api/groups/{PLACE}/topic", json={"message_id": None})).json()
    assert cleared["topic_from"] is None
    assert len(await world.state.store.heard(chat)) == len(await rows(world, chat))
    other = (await world.http.get("/api/groups")).json()
    elsewhere = next(g["key"] for g in other if g["key"] != PLACE)
    assert (
        await world.http.put(f"/api/groups/{elsewhere}/topic", json={"message_id": fresh["id"]})
    ).status_code == 404


async def test_the_note_of_older_talk_can_be_changed_or_cleared(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    await world.state.store.remember(chat, "她记得你怕黑", 12)
    changed = await world.http.put(f"/api/groups/{PLACE}/note", json={"note": "她记得你喜欢晴天"})
    assert changed.status_code == 200 and changed.json()["note"] == "她记得你喜欢晴天"
    # What the note covered stays covered: it is not written again from those messages.
    assert await world.state.store.memory(chat) == ("她记得你喜欢晴天", 12)
    assert (await world.http.put(f"/api/groups/{PLACE}/note", json={"note": ""})).json()["note"] == ""
    assert (await world.http.put("/api/groups/qq:group:42/note", json={"note": "x"})).status_code == 409


async def test_a_group_message_changes_for_every_account_that_saw_it(world: World) -> None:  # noqa: F811
    whale, pony = await group_message(world, 1, "旧事")
    await group_message(world, 2, "新事")
    edited = (await world.http.patch(f"/api/messages/{whale['id']}", json={"text": "改过的事"})).json()
    assert sorted(r["id"] for r in edited["messages"]) == sorted([whale["id"], pony["id"]])
    for row in edited["messages"]:
        # Its words change; the 表情 it carried stays.
        assert row["text"] == "改过的事" and [s["type"] for s in row["segments"]] == ["text", "face"]
    await world.http.patch(f"/api/messages/{pony['id']}", json={"hidden": True})
    for key in ("whale@42", "pony@42"):
        assert [r["text"] for r in await world.state.store.heard(world.channels[key])] == ["新事[表情]"]
    # A new topic from a message of one account's view starts at its copy in every account's.
    await group_message(world, 3, "再新的事")
    newest = (await world.state.store.recent(world.channels["pony@42"]))[-1]
    assert (
        await world.http.put("/api/groups/qq:group:42/topic", json={"message_id": newest["id"]})
    ).status_code == 200
    for key in ("whale@42", "pony@42"):
        assert [r["text"] for r in await world.state.store.heard(world.channels[key])] == ["再新的事[表情]"]


async def test_a_new_topic_before_anything_is_said_starts_with_what_comes_next(world: World) -> None:  # noqa: F811
    await group_message(world, 1, "旧事")
    channel = world.channels["whale@42"]
    await world.state.store.start_topic(None, [channel])
    assert await world.state.store.topic_from(channel) is None
    # Only the other account has the message: in the whale's view the topic starts with what comes next.
    await world.state.store.save(
        MessageEvent(ChannelRef("qq", "10002", "group", "42"), "g9", "7", "小明", (), "后来", 2000.0)
    )
    later = await world.state.store.by_external_id(world.channels["pony@42"], "g9")
    await world.state.store.start_topic(later["id"], [channel])
    assert await world.state.store.heard(channel) == []
    # Fetched later from the platform's history, stamped before the boundary at 2000: the old topic.
    await group_message(world, 10, "补收的旧事", backfilled=True)
    assert await world.state.store.heard(channel) == []
    # Received live after the boundary, stamped early by another clock: it still comes next.
    await group_message(world, 11, "再后来")
    assert [r["text"] for r in await eventually(lambda: world.state.store.heard(channel))] == ["再后来[表情]"]


async def test_her_reply_stamped_by_a_slower_clock_stays_in_the_new_topic(world: World) -> None:  # noqa: F811
    """The topic starts at a platform-stamped line; she answers by this machine's clock, 2 s behind."""
    store = world.state.store
    whale = ChannelRef("qq", "10001", "group", "42")
    channel = world.channels["whale@42"]
    asked_row = await store.save(MessageEvent(whale, "q1", "7", "小明", (), "换个话题", 1000.0))
    assert asked_row is not None
    await store.start_topic(asked_row["id"], [channel])
    await store.save(MessageEvent(whale, "a1", "10001", "阿鲸", (), "好呀", 998.0, from_self=True))
    assert {r["text"] for r in await store.heard(channel)} == {"换个话题", "好呀"}
    # Fetched history with the same early stamp is still the old topic.
    await store.save(MessageEvent(whale, "o1", "7", "小明", (), "以前的", 998.5, backfilled=True))
    assert {r["text"] for r in await store.heard(channel)} == {"换个话题", "好呀"}


async def test_the_chat_window_starts_a_new_topic_in_its_own_chat(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    model(world).queue("嗯嗯")
    await say(world, "旧话")
    await talked(world, chat, 1)
    _, hers = await rows(world, chat)
    assert (await world.http.get(f"/api/channels/{chat}/context")).json()["topic_from"] is None
    started = await world.http.put(f"/api/channels/{chat}/topic", json={"message_id": hers["id"]})
    assert started.status_code == 200 and started.json()["topic_from"] == hers["id"]
    assert (await world.http.get(f"/api/channels/{chat}/context")).json()["topic_from"] == hers["id"]
    assert [r["id"] for r in await world.state.store.heard(chat)] == [hers["id"]]
    # Not a message of this chat, not a chat at all.
    [elsewhere, _] = await group_message(world, 1, "群里的事")
    assert (
        await world.http.put(f"/api/channels/{chat}/topic", json={"message_id": elsewhere["id"]})
    ).status_code == 404
    assert (await world.http.get("/api/channels/99999/context")).status_code == 404
    cleared = await world.http.put(f"/api/channels/{chat}/topic", json={"message_id": None})
    assert cleared.json()["topic_from"] is None


async def test_model_history_and_learning_respect_topic_but_user_can_search(world: World) -> None:  # noqa: F811
    store = world.state.store
    old, _ = await group_message(world, 1, "旧句 https://example.org")
    new, _ = await group_message(world, 2, "新句")
    hidden, _ = await group_message(world, 3, "隐藏")
    channel = old["channel_id"]
    await store.start_topic(new["id"], [channel])
    await store.set_hidden(hidden["id"], True)
    assert await store.find(channel, ["旧句"])
    assert not await store.search(channel, words=["旧句"], links=True, before=new["id"])
    assert await store.count_from_members(channel, since=0, exclude=set()) == 1
    assert await store.from_members(channel, since=0, exclude=set(), limit=5) == [new]
    assert [r["text"] for r in await world.state.keepsake_drafts._rows(channel, 0)] == [new["text"]]


async def test_collecting_refreshes_edits_and_skips_a_hidden_batch(world: World) -> None:  # noqa: F811
    from unittest.mock import patch

    chat = await private_chat(world)
    brain = world.state.brain
    # Hold collection until the edit is committed, independently of machine speed.
    for change in ({"hidden": True}, {"text": "替换后的字"}):
        started, release = asyncio.Event(), asyncio.Event()

        async def collect(state: Any, started=started, release=release) -> None:
            started.set()
            await release.wait()

        with patch.object(brain, "_collect", collect):
            await say(world, "等待中的原句")
            await asyncio.wait_for(started.wait(), 3)
            mine = (await rows(world, chat))[-1]
            resp = await world.http.patch(f"/api/messages/{mine['id']}", json=change)
            assert resp.status_code == 200
            release.set()
            await eventually(lambda: not brain.busy(WHALE, chat))
        if "hidden" in change:
            assert not model(world).requests
        else:
            assert "替换后的字" in asked(world) and "等待中的原句" not in asked(world)


async def test_retry_does_not_reveal_or_retract_an_excluded_turn(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    await say(world, "只在记录里")
    await talked(world, chat, 1)
    mine, hers = await rows(world, chat)
    retry = f"/api/desk/{WHALE}/messages/{hers['id']}/retry"
    for row in (mine, hers):
        await world.state.store.set_hidden(row["id"], True)
        assert (await world.http.post(retry)).status_code == 409
        assert not (await rows(world, chat))[-1]["recalled_at"]
        await world.state.store.set_hidden(row["id"], False)
    assert len(model(world).requests) == 1


async def test_missing_copy_uses_source_boundary_even_in_an_empty_channel(world: World) -> None:  # noqa: F811
    store = world.state.store
    ref = ChannelRef("qq", "10001", "group", "42")
    channel = await store.channel_id(ref)
    anchor = await store.save(
        MessageEvent(ChannelRef("qq", "10002", "group", "42"), "a", "7", "Demo", (), "a", 300)
    )
    await store.start_topic(anchor["id"], [channel])
    for stamp in (400, 150, 350, 300):
        await store.save(MessageEvent(ref, str(stamp), "7", "Demo", (), "line", stamp, backfilled=True))
    assert [r["sent_at"] for r in await store.heard(channel)] == [300, 350, 400]
    view = (await world.http.get(f"/api/channels/{channel}/context")).json()
    assert view["topic_at"] == 300 and view["window_at"] == 300
    for stale in (anchor["id"], 999999):
        assert (await world.http.get(f"/api/channels/{channel}/messages?before={stale}")).status_code == 409


@pytest.mark.parametrize(
    "change", ["topic", "reset", "manual", "clear", "hide", "edit", "recall", "purge", "competing"]
)
async def test_slow_summary_does_not_undo_a_change(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    chat = await private_chat(world)
    store, brain = world.state.store, world.state.brain
    bot = world.bot(WHALE)
    ref = bot.channels[chat].channel
    old = await store.save(MessageEvent(ref, "old", PERSON, "Demo", (), "old", 100))
    new = await store.save(MessageEvent(ref, "new", PERSON, "Demo", (), "new", 200))
    monkeypatch.setattr(brain, "policy", Policy(context_messages=1, memory_batch=1))
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(*args: Any, **kwargs: Any) -> tuple[SimpleNamespace, int, None]:
        started.set()
        await release.wait()
        return SimpleNamespace(text="stale"), 0, None

    monkeypatch.setattr(brain.models, "complete", slow)
    task = asyncio.create_task(brain._remember(bot, bot.channels[chat]))
    expected = ("", 0)
    try:
        await asyncio.wait_for(started.wait(), 3)
        async with asyncio.timeout(3):
            if change in ("topic", "reset"):
                await store.start_topic(new["id"], [chat])
                if change == "reset":
                    await store.start_topic(None, [chat])
            elif change in ("manual", "clear"):
                text = "my note" if change == "manual" else ""
                result = await world.http.put(f"/api/groups/{PLACE}/note", json={"note": text})
                assert result.status_code == 200
                expected = (text, 0)
            elif change == "hide":
                await store.set_hidden(old["id"], True)
            elif change == "edit":
                await store.edit(old["id"], "corrected")
            elif change == "recall":
                await store.recall(RecallEvent(ref, "old", 400))
            elif change == "purge":
                await store.purge(new["received_at"] + 10)
            else:
                expected = ("newer", old["id"])
                await store.remember(chat, *expected)
    finally:
        release.set()
        await asyncio.wait_for(task, 3)
    assert await store.memory(chat) == expected
    assert chat not in brain._remembering


async def test_note_consumes_only_a_prefix_outside_the_time_window(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = await private_chat(world)
    store, brain = world.state.store, world.state.brain
    bot = world.bot(WHALE)
    ref = bot.channels[chat].channel
    monkeypatch.setattr(brain, "policy", Policy(context_messages=2, memory_batch=1))
    for stamp in (300, 100, 200):
        await store.save(MessageEvent(ref, str(stamp), PERSON, "Demo", (), str(stamp), stamp))
    # The very first id is still in the window: do not summarize it or skip over it.
    model(world).queue(ProviderError("offline", retryable=False), "summary")
    await brain._remember(bot, bot.channels[chat])
    assert not model(world).requests
    for stamp in (400, 500):
        await store.save(MessageEvent(ref, str(stamp), PERSON, "Demo", (), str(stamp), stamp))
    await brain._remember(bot, bot.channels[chat])
    assert await store.memory(chat) == ("", 0)
    assert chat not in brain._remembering
    await brain._remember(bot, bot.channels[chat])
    last = await store.by_external_id(chat, "200")
    assert await store.memory(chat) == ("summary", last["id"])
    assert asked(world).index("100") < asked(world).index("200") < asked(world).index("300")
