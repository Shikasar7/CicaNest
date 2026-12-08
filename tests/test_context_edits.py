"""上下文管理: changing by hand what the companions read of a chat (改, 不让她们看到, 新话题, the note)."""

from __future__ import annotations

from typing import Any

from nest.core.events import ChannelRef, MessageEvent, Segment
from tests.helpers import eventually
from tests.test_bot_settings_api import WHALE, World, world  # noqa: F401 (fixture)
from tests.test_desk import PERSON, private_chat, rows
from tests.test_desk_edits import model, say, talked

PLACE = f"qq:private:10001:{PERSON}"  # the whale's private chat with PERSON, as /api/groups keys it


def asked(w: World) -> str:
    return "\n".join(m.content for m in model(w).requests[-1])


async def group_message(w: World, n: int, text: str) -> list[dict[str, Any]]:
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
    await group_message(world, 10, "再后来")
    assert [r["text"] for r in await eventually(lambda: world.state.store.heard(channel))] == ["再后来[表情]"]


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
