"""Sender numbers are local to a platform, except in a desk group with mixed membership."""

from __future__ import annotations

import time
from typing import Any

from nest.core.deaf import missed
from nest.core.events import CaughtUp, ChannelRef, MessageEvent, ReactionEvent, Segment
from nest.storage.accounts import upsert_account
from tests.helpers import eventually
from tests.test_bot_settings_api import WHALE, World, world  # noqa: F401
from tests.test_move_in import companion, fresh_bot


async def telegram(w: World, number: str = "10001") -> ChannelRef:
    state = w.state
    account = await upsert_account(
        state.db, platform="telegram", self_id=number, name="Echo", http_url="", ws_url="", enabled=False
    )
    await state.repo.upsert_bot(account_id=account.id, name="Echo", aliases=["Eve"], provider_id="ark")
    ref = ChannelRef("telegram", number, "group", "42")
    await state.repo.set_channel(
        account.id, await state.store.channel_id(ref), enabled=True, cooldown_seconds=0
    )
    await state.brain.load()
    return ref


async def send(w: World, ref: ChannelRef, mid: str, **kw: Any) -> dict[str, Any]:
    text = kw.pop("text", "hello")
    event = MessageEvent(
        ref,
        mid,
        kw.pop("sender", ref.account),
        "Demo",
        (Segment("text", {"text": text}),),
        text,
        time.time(),
        **kw,
    )
    row = await w.state.store.save(event)
    assert row is not None
    await w.state.brain.on_message(event, row)
    return row


async def test_live_pause_and_resume_are_platform_local(world: World) -> None:  # noqa: F811
    brain = world.state.brain
    qq = world.channel("whale@42").channel
    tg = await telegram(world)
    for ref in (qq, tg):
        row = await send(world, ref, "m1", from_self=True)
        assert (f"{ref.platform}:10001", row["channel_id"]) in brain._states
    await world.state.repo.set_channel(WHALE, world.channels["whale@42"], cooldown_seconds=0)
    await world.state.repo.set_mode(WHALE, "paused")
    await brain.load()
    await send(world, qq, "pause", sender="7", text="鲸鱼")
    await send(world, tg, "pause", sender="7", text="Eve")
    await eventually(lambda: world.state.providers.runtimes["ark"].provider.requests)
    assert not brain.busy(WHALE, world.channels["whale@42"])
    await world.state.repo.set_mode(WHALE, "observe")
    await brain.load()
    await send(world, qq, "resume", sender="7", text="鲸鱼")
    assert brain.busy(WHALE, world.channels["whale@42"])


async def test_catch_up_uses_the_platform_of_each_gap(world: World) -> None:  # noqa: F811
    brain = world.state.brain
    tg = await telegram(world)
    qq = world.channel("whale@42").channel
    for ref in (qq, tg):
        await send(world, ref, "m1", sender="7", backfilled=True, mentions=frozenset({"10001"}))
    now = time.time()
    await brain.catch_up(CaughtUp("10001", ((qq, now - 30), (tg, now - 30)), now + 1))
    for ref in (qq, tg):
        key = (f"{ref.platform}:10001", await world.state.store.channel_id(ref))
        assert key in brain._states
    await eventually(lambda: len(world.state.providers.runtimes["ark"].provider.requests) == 2)


async def test_a_foreign_number_is_a_person_here(world: World) -> None:  # noqa: F811
    state = world.state
    shared = state.brain.our_accounts
    await telegram(world, "900000009")
    assert shared is state.brain.our_accounts
    assert "900000009" not in state.brain.peers_of(world.bot(WHALE))
    path = f"/api/bots/{WHALE}/private"
    assert (await world.http.post(path, json={"user_id": "900000009"})).status_code == 201
    assert (await world.http.post(path, json={"user_id": "10002"})).status_code == 422
    channel = world.channel("whale@42")
    await send(world, channel.channel, "m1", sender="900000009", from_bot=True, text="鲸鱼")
    assert not state.brain.busy(WHALE, channel.channel_id)
    await send(world, channel.channel, "m2", sender="900000009", text="鲸鱼")
    assert state.brain.busy(WHALE, channel.channel_id)


async def test_persona_switch_belongs_only_to_the_speaking_account(world: World) -> None:  # noqa: F811
    tg = await telegram(world)
    qq = world.channel("whale@42").channel
    for ref in (qq, tg):
        await send(world, ref, "before", from_self=True)
    await world.sql(
        "INSERT INTO identity_switches(bot_id,self_id,at,before,after) VALUES(?,?,?,?,?)",
        WHALE,
        "10001",
        time.time() + 1,
        "Old",
        "New",
    )
    store = world.state.store
    await store.load_switches()
    assert (await store.recent(await store.channel_id(qq)))[0]["said_as"] == "Old"
    assert "said_as" not in (await store.recent(await store.channel_id(tg)))[0]


async def test_desk_group_distinguishes_members_and_their_reactions(world: World) -> None:  # noqa: F811
    await telegram(world)
    state = world.state
    tg = "telegram:10001"
    group = await state.groups.create("Mixed", [WHALE, tg])
    members = await state.groups.members_of(group["id"])
    for bot, channel in members:
        await state.repo.set_channel(bot.id, channel, activity="mentions")
    await state.brain.load()
    for bot, channel in members:
        await state.desk.deliver(bot, bot.channels[channel], [Segment("text", {"text": "hi"})])
    view = group["view"]

    async def both() -> list[dict[str, Any]]:
        rows = await state.store.recent(view)
        return rows if len(rows) == 2 else []

    rows = await eventually(both)
    assert {r["sender_id"] for r in rows} == {WHALE, tg}
    assert tg in state.brain.peers_of(world.bot(WHALE), anywhere=True)
    assert len(await state.store.copies(rows[0]["id"])) == 2
    key = f"desk:group:desk-g{group['id']}"
    timeline = (await world.http.get(f"/api/groups/{key}/timeline")).json()
    assert set(timeline["channel_ids"]) == {channel for _, channel in members}
    assert await state.brain._bot_chain(world.bot(WHALE).channels[view]) == 2
    for bot, channel in members:
        await state.desk.react_as(bot, bot.channels[channel], rows[0]["external_id"], "👍")

    async def reacted() -> bool:
        reactions = await state.store.reactions(view, [rows[0]["external_id"]])
        return {r["sender_id"] for r in reactions.get(rows[0]["external_id"], [])} == {WHALE, tg}

    await eventually(reacted)
    await state.store.set_hidden(rows[0]["id"], True)
    for _, channel in members:
        assert len(await state.store.heard(channel)) == 1


def test_offline_detection_does_not_compare_groups_on_other_platforms() -> None:
    row = dict(kind="group", external_id="42", sender_id="7", sent_at=100)
    others = [dict(row, account_id="discord:10002") for _ in range(8)]
    assert missed([*others, dict(row, account_id="qq:10002")], WHALE, "10001", 0) == {"42": 1}


async def test_move_keeps_desk_authorship_without_renaming_a_platform_user(world: World) -> None:  # noqa: F811
    moon, _ = await companion(world)
    state = world.state
    group = await state.groups.create("Mixed", [WHALE, moon])
    stranger = moon.partition(":")[2]
    qq = world.channel("whale@42").channel
    await send(world, qq, "platform", sender=stranger, backfilled=True)
    for bot, channel in await state.groups.members_of(group["id"]):
        ref = bot.channels[channel].channel
        await send(world, ref, "app:desk", sender=moon, from_self=bot.id == moon, backfilled=True)
        await state.store.react(
            ReactionEvent(ref, "app:desk", moon, "Moon", "👍", 100, from_self=bot.id == moon)
        )
    shared = state.brain.our_accounts
    new = await fresh_bot(world)
    moved = await world.http.post(f"/api/bots/{new}/move-in", json={"companion": moon})
    assert moved.status_code == 200
    assert new in shared and moon not in shared
    assert (await state.store.recent(world.channels["whale@42"]))[0]["sender_id"] == stranger
    for _, channel in await state.groups.members_of(group["id"]):
        assert (await state.store.recent(channel))[0]["sender_id"] == new
        assert (await state.store.reactions(channel, ["app:desk"]))["app:desk"][0]["sender_id"] == new
