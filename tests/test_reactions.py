"""表情回应: she puts an emoji on what you said in the desk chat (with or without words), you put one on what
she said; each sees the other's in the chat log, and yours never wakes her."""

from __future__ import annotations

import time
from typing import Any

from nest.core.events import ChannelRef, MessageEvent, ReactionEvent, Segment
from nest.core.reactions import EMOJIS, hint, known, reacted, split_reaction
from tests.helpers import eventually
from tests.test_bot_settings_api import PONY, WHALE, World, world  # noqa: F401 (fixture)
from tests.test_desk import private_chat, rows
from tests.test_desk_edits import model, say, talked
from tests.test_desk_groups import live, new_group


def test_the_mark_in_her_reply() -> None:
    assert split_reaction("[回应:👍]") == ("", "👍")
    assert split_reaction("【回应：🤣】 哈哈哈笑死") == ("哈哈哈笑死", "🤣")
    assert split_reaction("[回应:❤]晚安") == ("晚安", "❤️")  # a heart without its variation selector
    # One she may not use is dropped, mark and all; the first usable one counts.
    assert split_reaction("[回应:🍆][回应:👀]嗯？") == ("嗯？", "👀")
    assert split_reaction("没有标记") == ("没有标记", None)
    assert known("🎉") == "🎉" and known("🍆") is None
    assert len(EMOJIS) == 16


def test_how_she_is_told() -> None:
    assert hint("off") == ""
    assert "[回应:👍]" in hint("some") and "好哦" in hint("some") and all(e in hint("some") for e in EMOJIS)
    assert "三四条" in hint("some") and "喜欢" in hint("often") and "大多数时候" in hint("often")
    on = [
        {"emoji": "👍", "from_self": True, "sender_name": "阿鲸"},
        {"emoji": "👍", "from_self": False, "sender_name": "小明"},
        {"emoji": "🤗", "from_self": False, "sender_name": "阿月"},
    ]
    assert reacted(on) == "（你、小明 贴了 👍）（阿月 贴了 🤗）"


async def settled(w: World) -> None:
    """Nothing more of hers on the way: her answer, and the note she keeps of the chat after it (a model call
    too, which would take the next scripted reply)."""
    await eventually(lambda: not w.state.brain._remembering and not w.state.brain._reading)


def _reactions(rows_: list[dict[str, Any]], message_id: int) -> list[dict[str, Any]]:
    return next(r for r in rows_ if r["id"] == message_id)["reactions"]  # type: ignore[no-any-return]


async def test_she_reacts_without_a_word_and_then_with_words(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    model(world).queue("[回应:👍]")
    await say(world, "我明天早上七点出发")
    mine = (await eventually(lambda: [r for r in world.events if r[0] == "reaction"]))[0][1]
    assert mine["channel_id"] == chat and [r["emoji"] for r in mine["reactions"]] == ["👍"]
    await eventually(lambda: not world.state.brain.busy(WHALE, chat))
    listed = await rows(world, chat)
    assert len(listed) == 1 and _reactions(listed, listed[0]["id"])[0]["self"]  # no words from her
    decision = [d for kind, d in world.events if kind == "decision"][-1]
    assert (decision["outcome"], decision["reason"]) == ("replied", "贴了 👍")
    told = "\n".join(m.content for m in model(world).requests[-1])
    assert "[回应:👍]" in told  # 偶尔, the default
    await settled(world)

    model(world).queue("[回应:🤣]笑死我了")
    await say(world, "大家都笑我")
    said = await talked(world, chat, 1)
    assert said[0]["text"] == "笑死我了"
    second = [r for r in await rows(world, chat) if not r["from_self"]][1]
    assert [r["emoji"] for r in _reactions(await rows(world, chat), second["id"])] == ["🤣"]
    decision = [d for kind, d in world.events if kind == "decision"][-1]
    assert decision["reason"].endswith("；贴了 🤣")

    # She sees what she put on before.
    await settled(world)
    await say(world, "还好赶上了")
    await talked(world, chat, 2)
    told = "\n".join(m.content for m in model(world).requests[-1])
    assert "我明天早上七点出发（你 贴了 👍）" in told


async def test_switched_off_the_mark_is_not_offered_or_kept(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    assert (
        await world.http.put(f"/api/sticker-packs/bots/{WHALE}/reactions", json={"level": "off"})
    ).status_code == 200
    assert (await world.http.get(f"/api/sticker-packs/bots/{WHALE}")).json()["reactions"] == "off"
    assert (
        await world.http.put(f"/api/sticker-packs/bots/{WHALE}/reactions", json={"level": "loud"})
    ).status_code == 422
    model(world).queue("[回应:👍]好的")
    await say(world, "我先睡啦")
    said = await talked(world, chat, 1)
    assert said[0]["text"] == "好的"
    assert "[回应:" not in "\n".join(m.content for m in model(world).requests[-1])
    assert all(not r["reactions"] for r in await rows(world, chat))


async def test_you_react_to_hers_and_she_is_not_woken(world: World) -> None:  # noqa: F811
    chat = await private_chat(world)
    await say(world, "晚安")
    hers = (await talked(world, chat, 1))[0]
    asked = len(model(world).requests)
    at = f"/api/desk/{WHALE}/messages/{hers['id']}/reactions"
    assert (await world.http.post(at, json={"emoji": "❤"})).status_code == 200
    shown = await eventually(lambda: [d for kind, d in world.events if kind == "reaction"])
    assert shown[-1]["message_id"] == hers["id"]
    on = _reactions(await rows(world, chat), hers["id"])
    assert [(r["emoji"], r["ids"], r["self"]) for r in on] == [("❤️", ["desk"], False)]
    assert (await world.http.post(at, json={"emoji": "🍆"})).status_code == 422
    elsewhere = f"/api/desk/{PONY}/messages/{hers['id']}/reactions"
    assert (await world.http.post(elsewhere, json={"emoji": "👍"})).status_code == 404
    await eventually(lambda: not world.state.brain.busy(WHALE, chat))
    assert len(model(world).requests) == asked  # a 表情回应 is no message to answer

    await say(world, "明天见")
    await talked(world, chat, 2)
    told = "\n".join(m.content for m in model(world).requests[-1])
    assert "贴了 ❤️）" in told

    assert (await world.http.delete(f"{at}?emoji=%E2%9D%A4%EF%B8%8F")).status_code == 200
    await eventually(lambda: not _reactions_sync(world, hers["id"]))


def _reactions_sync(w: World, message_id: int) -> bool:
    shown = [d for kind, d in w.events if kind == "reaction" and d["message_id"] == message_id]
    return bool(shown and shown[-1]["reactions"])


async def test_in_a_desk_group_every_copy_gets_it(world: World) -> None:  # noqa: F811
    await live(world, WHALE, PONY)
    group = await new_group(world)
    views = [m["channel_id"] for m in group["members"]]
    model(world).queue("[回应:🎉]恭喜恭喜")
    said = await world.http.post(f"/api/desk/groups/{group['id']}/messages", json={"text": "我考过啦"})
    assert said.status_code == 202

    async def everywhere() -> list[list[dict[str, Any]]] | None:
        found = []
        for view in views:
            mine = [r for r in await rows(world, view) if r["sender_id"] == "desk"]
            if not mine or not mine[0]["reactions"]:
                return None
            found.append(mine[0]["reactions"])
        return found

    whale_copy, pony_copy = await eventually(everywhere)
    assert [(r["emoji"], r["self"]) for r in whale_copy] == [("🎉", True)]
    assert [(r["emoji"], r["self"], r["names"]) for r in pony_copy] == [("🎉", False, ["阿鲸"])]

    # Yours on what one of them said: in every copy too.
    async def answered() -> dict[str, Any] | None:
        hers = [r for r in await rows(world, views[0]) if r["sender_id"] != "desk"]
        return hers[0] if hers else None

    hers = await eventually(answered)
    at = f"/api/desk/groups/{group['id']}/messages/{hers['id']}/reactions"
    assert (await world.http.post(at, json={"emoji": "🤗"})).status_code == 200

    async def copied() -> bool:
        for view in views:
            same = [r for r in await rows(world, view) if r["external_id"] == hers["external_id"]]
            if not same or "🤗" not in [x["emoji"] for x in same[0]["reactions"]]:
                return False
        return True

    await eventually(copied)


async def test_reactions_go_with_their_message(world: World) -> None:  # noqa: F811
    store = world.state.store
    ref = ChannelRef("qq", "10001", "private", "desk")
    await store.save(
        MessageEvent(
            channel=ref,
            message_id="app:old",
            sender_id="desk",
            sender_name="我",
            segments=(Segment("text", {"text": "很久以前"}),),
            text="很久以前",
            timestamp=time.time() - 100,
        )
    )
    react = ReactionEvent(ref, "app:old", "10001", "阿鲸", "👍", time.time(), from_self=True)
    assert (await store.react(react))["reactions"][0]["emoji"] == "👍"
    assert await store.react(react) is None  # already there
    assert await store.react(ReactionEvent(ref, "app:none", "10001", "阿鲸", "👍", time.time())) is None
    await world.sql("UPDATE messages SET received_at = 0 WHERE external_id = 'app:old'")
    assert await store.purge(time.time() - 10) == 1
    assert (await world.row("SELECT count(*) AS n FROM reactions"))["n"] == 0
