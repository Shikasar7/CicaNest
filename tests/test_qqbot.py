"""The QQ 官方机器人 adapter against a fake OpenAPI and WebSocket: tokens are renewed, a dropped connection
resumes, close codes that cannot be fixed stay final, an answer carries its message's msg_id until it has
used up its replies, the bot's own words are delivered by the adapter itself, and no secret or token leaks."""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from nest.adapters.base import AdapterStatus, MediaError
from nest.adapters.qqbot.adapter import MAX_TEXT, MAX_UPLOAD, NO_LINKS, PER_MINUTE, QQBotAdapter
from nest.adapters.qqbot.api import Api, AuthError
from nest.adapters.qqbot.gateway import INTENTS
from nest.adapters.qqbot.normalize import normalize
from nest.adapters.qqbot.probe import probe
from nest.adapters.registry import PLATFORMS, build_adapter, can, capabilities_of, check_user, place_of
from nest.core.events import ChannelRef, ChannelsSeen, Event, MessageEvent, Segment, SendMessage
from nest.secrets import SecretStore
from nest.storage.accounts import Account, upsert_account
from tests.fakes.qqbot import APP_ID, SECRET, FakeQQBot
from tests.helpers import eventually
from tests.test_brain import World, world  # noqa: F401

GROUP = ChannelRef("qqbot", APP_ID, "group", "G1")
PERSON = ChannelRef("qqbot", APP_ID, "private", "USER1")


@dataclass
class Run:
    adapter: QQBotAdapter
    events: list[Event] = field(default_factory=list)
    statuses: list[AdapterStatus] = field(default_factory=list)

    @property
    def state(self) -> str:
        return self.adapter.status().state

    def messages(self, *, own: bool | None = None) -> list[MessageEvent]:
        found = [e for e in self.events if isinstance(e, MessageEvent)]
        return found if own is None else [e for e in found if e.from_self == own]


def adapter_for(qq: FakeQQBot, *, secret: str | None = None, **options: Any) -> QQBotAdapter:
    settings = {"backoff_initial": 0.01, "backoff_max": 0.05, **options}
    return QQBotAdapter(
        account=qq.app_id,
        secret=qq.secret if secret is None else secret,
        name="阿星",
        api_url=qq.api_url,
        token_url=qq.token_url,
        **settings,
    )


@asynccontextmanager
async def running(qq: FakeQQBot, *, connect: bool = True, **options: Any) -> AsyncIterator[Run]:
    run = Run(None)  # type: ignore[arg-type]
    run.adapter = adapter_for(qq, on_status=run.statuses.append, **options)

    async def emit(event: Event) -> None:
        run.events.append(event)

    await run.adapter.start(emit)
    try:
        if connect:
            await eventually(lambda: run.state == "connected")
        yield run
    finally:
        await run.adapter.stop()


def say(words: str, channel: ChannelRef = GROUP, trigger: str | None = None) -> SendMessage:
    return SendMessage(channel, (Segment("text", {"text": words}),), "k", trigger=trigger)


def picture(data: bytes, channel: ChannelRef = GROUP, trigger: str | None = None) -> SendMessage:
    segment = Segment(
        "image", {"file": "base64://" + base64.b64encode(data).decode(), "summary": "[动画表情]"}
    )
    return SendMessage(channel, (segment,), "k", trigger=trigger)


# -- connecting --------------------------------------------------------------------------------------------


async def test_it_identifies_with_a_token_and_the_group_and_private_intent() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        assert qq.token_requests == [{"appId": APP_ID, "clientSecret": SECRET}]
        [hello] = qq.greetings
        assert hello["op"] == 2 and hello["d"]["intents"] == INTENTS == 1 << 25
        assert hello["d"]["token"] == f"QQBot {qq.tokens[0]}"
        assert run.adapter.status().detail == "测试机器人"


async def test_silence_after_heartbeats_ends_the_connection_and_the_session_resumes() -> None:
    async with FakeQQBot() as qq:
        qq.heartbeat_interval = 30  # milliseconds
        async with running(qq) as run:
            await eventually(lambda: qq.heartbeats >= 2)
            qq.answer_heartbeats = False
            await eventually(lambda: len(qq.greetings) >= 2)
            assert qq.greetings[1]["op"] == 6 and qq.greetings[1]["d"]["session_id"] == "session-1"
            qq.answer_heartbeats = True
            await eventually(lambda: run.state == "connected")


async def test_a_dropped_connection_resumes_and_an_invalid_session_identifies_again() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        await qq.close(4009)
        await eventually(lambda: len(qq.greetings) == 2)
        assert qq.greetings[1]["op"] == 6
        await eventually(lambda: run.state == "connected")
        await qq.close(4006)  # the session cannot go on
        await eventually(lambda: len(qq.greetings) == 3)
        assert qq.greetings[2]["op"] == 2
        await eventually(lambda: run.state == "connected")


async def test_asked_to_reconnect_it_resumes() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        await qq.op(7)
        await eventually(lambda: len(qq.greetings) == 2)
        assert qq.greetings[1]["op"] == 6
        await eventually(lambda: run.state == "connected")


@pytest.mark.parametrize(
    ("code", "state", "words"),
    [(4914, "misconfigured", "下架"), (4915, "auth_failed", "封禁"), (4014, "misconfigured", "权限")],
)
async def test_close_codes_retrying_cannot_fix_are_final(code: int, state: str, words: str) -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        await qq.close(code)
        await eventually(lambda: run.state == state)
        assert words in run.adapter.status().detail
        await asyncio.sleep(0.05)
        assert len(qq.greetings) == 1


async def test_identify_refused_again_and_again_stops() -> None:
    async with FakeQQBot() as qq:
        qq.invalid_session = True
        async with running(qq, connect=False) as run:
            await eventually(lambda: run.state == "misconfigured")
            assert len(qq.greetings) == 3


async def test_a_wrong_secret_is_an_auth_failure_and_is_not_tried_again() -> None:
    async with FakeQQBot() as qq, running(qq, connect=False, secret="a-wrong-secret") as run:
        await eventually(lambda: run.state == "auth_failed")
        assert "AppID 或 AppSecret" in run.adapter.status().detail
        assert "a-wrong-secret" not in run.adapter.status().detail
        await asyncio.sleep(0.05)
        assert len(qq.token_requests) == 1 and not qq.greetings


async def test_no_secret_means_no_connection() -> None:
    async with FakeQQBot() as qq, running(qq, connect=False, secret="") as run:
        await eventually(lambda: run.state == "auth_failed")
        assert not qq.token_requests


async def test_a_token_is_renewed_only_near_its_end_and_after_a_401() -> None:
    async with FakeQQBot() as qq:
        api = Api(APP_ID, SECRET, api_url=qq.api_url, token_url=qq.token_url)
        first = await api.token()
        assert await api.token() == first and api.token_requests == 1
        qq.expire_tokens()
        await api.me()  # 401, a new token, the call again
        assert api.token_requests == 2
        qq.expires_in = "50"  # already inside the last minute
        await api.token(fresh=True)
        await api.token()
        assert api.token_requests == 4
        await api.aclose()


async def test_a_refused_token_is_an_auth_error() -> None:
    async with FakeQQBot() as qq:
        api = Api(APP_ID, "wrong", api_url=qq.api_url, token_url=qq.token_url)
        with pytest.raises(AuthError):
            await api.token()
        await api.aclose()


# -- receiving ---------------------------------------------------------------------------------------------


async def test_a_group_at_becomes_a_call_with_the_at_put_back() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        msg_id = await qq.group_at("你好", group="G1", member="MEMBER1")
        [event] = await eventually(run.messages)
        assert event.channel == GROUP and event.message_id == msg_id
        assert event.sender_id == "MEMBER1" and event.sender_name == "群友甲"
        assert event.segments[0] == Segment("at", {"id": APP_ID, "name": "测试机器人"})
        assert event.text == "@测试机器人 你好" and event.mentions == {APP_ID}


async def test_a_private_message_is_a_private_chat_with_its_user_openid() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        await qq.c2c("在吗", user="USER1")
        [event] = await eventually(run.messages)
        assert event.channel == PERSON and event.sender_name == "私聊乙" and event.text == "在吗"
        assert not event.mentions


async def test_a_message_pushed_twice_arrives_once() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        await qq.group_at("一", msg_id="same")
        await qq.group_at("一", msg_id="same")
        await qq.c2c("二")
        await eventually(lambda: len(run.messages()) == 2)
        await asyncio.sleep(0.05)
        assert len(run.messages()) == 2


def test_ats_faces_and_attachments_become_segments() -> None:
    data = {
        "id": "m1",
        "group_openid": "G1",
        "author": {"member_openid": "M1", "bot": True},
        "content": '<@M2> 看<faceType=1,faceId="13">这个 <@all>',
        "mentions": [{"member_openid": "M2", "member_nickname": "乙"}],
        "attachments": [
            {"content_type": "image/png", "url": "multimedia.nt.qq.com.cn/x.png"},
            {"content_type": "voice", "url": "https://v", "asr_refer_text": "你好呀"},
            {"content_type": "file", "url": "https://f", "filename": "a.txt"},
        ],
        "timestamp": "2026-12-08T10:00:00+08:00",
    }
    event = normalize("GROUP_MESSAGE_CREATE", data, APP_ID, "阿星")
    assert event is not None
    types = [s.type for s in event.segments]
    assert types == ["at", "text", "face", "text", "at", "image", "record", "file"]
    assert event.segments[0].data == {"id": "M2", "name": "乙"}
    assert event.segments[5].data["url"] == "https://multimedia.nt.qq.com.cn/x.png"
    assert event.segments[6].data["words"] == "你好呀"
    assert event.mentions == {"M2"} and event.from_bot
    assert event.sender_name == "M1"[:6]


def test_in_a_group_message_the_bot_is_called_only_when_it_is_marked_as_itself() -> None:
    base = {"id": "m", "group_openid": "G1", "author": {"member_openid": "M1"}, "timestamp": 1}
    plain = normalize("GROUP_MESSAGE_CREATE", {**base, "content": "随便聊聊"}, APP_ID, "阿星")
    assert plain is not None and not plain.mentions
    calling = {**base, "content": "<@BOTM> 在吗", "mentions": [{"member_openid": "BOTM", "is_you": True}]}
    called = normalize("GROUP_MESSAGE_CREATE", calling, APP_ID, "阿星")
    assert called is not None and APP_ID in called.mentions
    assert called.segments[0] == Segment("at", {"id": APP_ID, "name": "阿星"})


async def test_a_group_gets_its_name_when_the_bot_may_ask_and_is_asked_once_when_not() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        qq.group_names = {"G1": "答题群"}
        await qq.group_at("一", group="G1")
        seen = await eventually(lambda: [e for e in run.events if isinstance(e, ChannelsSeen)])
        assert seen[0].infos[0].channel == GROUP and seen[0].infos[0].name == "答题群"
        await qq.group_at("二", group="G2")
        await eventually(lambda: [p for _, p, _ in qq.requests if p == "/v2/groups/G2/info"])
        await asyncio.sleep(0.05)
        await qq.group_at("三", group="G3")
        await qq.group_at("四", group="G2")
        await eventually(lambda: len(run.messages()) == 4)
        await asyncio.sleep(0.05)
        asked = [path for _, path, _ in qq.requests if path.endswith("/info")]
        assert asked == ["/v2/groups/G1/info", "/v2/groups/G2/info"]  # not allowed: never again


# -- sending -----------------------------------------------------------------------------------------------


async def test_an_answer_carries_its_msg_id_until_its_replies_are_used_up() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        msg_id = await qq.group_at("问")
        await eventually(run.messages)
        for n in range(6):
            assert (await run.adapter.perform(say(f"答{n}", trigger=msg_id))).state == "succeeded"
        bodies = [s["body"] for s in qq.sent]
        assert [b.get("msg_seq") for b in bodies] == [1, 2, 3, 4, 5, None]
        assert all(b["msg_id"] == msg_id for b in bodies[:5]) and "msg_id" not in bodies[5]
        assert bodies[0]["msg_type"] == 0 and bodies[0]["content"] == "答0"


async def test_a_private_message_takes_four_answers() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        msg_id = await qq.c2c("问")
        await eventually(run.messages)
        for n in range(5):
            await run.adapter.perform(say(f"答{n}", PERSON, trigger=msg_id))
        assert [s["body"].get("msg_seq") for s in qq.sent] == [1, 2, 3, 4, None]
        assert {s["kind"] for s in qq.sent} == {"private"}


async def test_too_late_to_answer_goes_out_as_an_active_message() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        msg_id = await qq.group_at("问")
        await eventually(run.messages)
        qq.expired.add(msg_id)
        assert (await run.adapter.perform(say("晚了", trigger=msg_id))).state == "succeeded"
        assert [s["body"].get("msg_id") for s in qq.sent] == [msg_id, None]
        await run.adapter.perform(say("再说", trigger=msg_id))
        assert "msg_id" not in qq.sent[-1]["body"]  # it is not tried again


async def test_after_a_restart_an_answered_message_takes_the_next_msg_seq() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        qq._answered["old-msg"] = {1, 2}
        assert (await run.adapter.perform(say("接着说", trigger="old-msg"))).state == "succeeded"
        assert [s["body"]["msg_seq"] for s in qq.sent] == [1, 2, 3]


async def test_without_a_message_to_answer_it_is_active_and_a_refusal_says_why() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        assert (await run.adapter.perform(say("提醒一下"))).state == "succeeded"
        assert "msg_id" not in qq.sent[0]["body"]
        qq.refuse_active = True
        result = await run.adapter.perform(say("再提醒", PERSON))
        assert result.state == "failed" and "主动消息" in str(result.error)


async def test_what_goes_out_comes_back_as_its_own_message() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        result = await run.adapter.perform(say("我说的"))
        [own] = run.messages(own=True)
        assert own.message_id == result.message_id and own.message_id.startswith("sent-")
        assert own.text == "我说的" and own.sender_id == APP_ID and own.sender_name == "测试机器人"
        assert run.adapter.sent_by_us(own.message_id)


async def test_long_text_goes_in_pieces_each_an_answer() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        msg_id = await qq.group_at("讲讲")
        await eventually(run.messages)
        line = "字" * (MAX_TEXT - 10)
        assert (await run.adapter.perform(say(f"{line}\n{line}", trigger=msg_id))).state == "succeeded"
        assert [s["body"]["msg_seq"] for s in qq.sent] == [1, 2]
        assert all(len(s["body"]["content"]) <= MAX_TEXT for s in qq.sent)


async def test_links_are_taken_out_before_qq_refuses_the_whole_message() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        await run.adapter.perform(say("看 https://example.com/a?b=1 和 www.example.org 吧"))
        assert qq.sent[0]["body"]["content"] == f"看 {NO_LINKS} 和 {NO_LINKS} 吧"


async def test_a_conversation_is_held_to_its_rate() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        for _ in range(PER_MINUTE):
            assert (await run.adapter.perform(say("刷"))).state == "succeeded"
        result = await run.adapter.perform(say("刷"))
        assert result.state == "failed" and "太多" in str(result.error)
        assert (await run.adapter.perform(say("别处", PERSON))).state == "succeeded"


async def test_offline_nothing_is_sent() -> None:
    async with FakeQQBot() as qq:
        adapter = adapter_for(qq)
        result = await adapter.perform(say("嗨"))
        assert result.state == "failed" and "不在线" in str(result.error)
        assert not qq.sent


async def test_a_picture_is_uploaded_once_and_sent_by_its_file_info() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        msg_id = await qq.group_at("来张图")
        await eventually(run.messages)
        data = b"\x89PNG fake picture"
        assert (await run.adapter.perform(picture(data, trigger=msg_id))).state == "succeeded"
        [upload] = qq.uploads
        assert upload["target"] == "G1"
        assert upload["body"] == {
            "file_type": 1,
            "file_data": base64.b64encode(data).decode(),
            "srv_send_msg": False,
        }
        body = qq.sent[0]["body"]
        assert body["msg_type"] == 7 and body["media"]["file_info"].startswith("info-")
        assert body["msg_id"] == msg_id and body["msg_seq"] == 1
        own = run.messages(own=True)[0]
        assert own.segments == (Segment("image", {"summary": "[动画表情]"}),) and own.text == "[动画表情]"
        await run.adapter.perform(picture(data))
        assert len(qq.uploads) == 1 and qq.sent[1]["body"]["media"] == body["media"]
        await run.adapter.perform(picture(data, PERSON))
        assert len(qq.uploads) == 2  # what was uploaded for a group is for that group only


async def test_text_goes_before_its_picture_and_a_huge_picture_is_refused() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        segments = (
            Segment("image", {"file": "base64://" + base64.b64encode(b"pic").decode()}),
            Segment("text", {"text": "看图"}),
        )
        await run.adapter.perform(SendMessage(GROUP, segments, "k"))
        assert [s["body"]["msg_type"] for s in qq.sent] == [0, 7]
        result = await run.adapter.perform(picture(b"x" * (MAX_UPLOAD + 1)))
        assert result.state == "failed" and "MB" in str(result.error)


async def test_pictures_are_fetched_directly_and_nothing_else_is() -> None:
    async with FakeQQBot() as qq, running(qq) as run:
        assert await run.adapter.fetch_media(f"{qq.api_url}/media/pic.png", 10_000) == b"picture bytes"
        with pytest.raises(MediaError):
            await run.adapter.fetch_media("file:///etc/passwd", 10)
        assert await run.adapter.list_channels() == []


# -- no secret anywhere ------------------------------------------------------------------------------------


def nest_logs(caplog: pytest.LogCaptureFixture) -> str:
    """What nest and the clients wrote; the fake server's own log shows what it got."""
    return " ".join(r.getMessage() for r in caplog.records if not r.name.startswith("uvicorn"))


async def test_the_secret_and_tokens_show_up_in_no_log_no_status_and_no_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    async with FakeQQBot(secret="very-secret-value") as qq, running(qq) as run:
        await qq.group_at("你好")
        await eventually(run.messages)
        qq.refuse_active = True
        result = await run.adapter.perform(say("嗨"))
        qq.expire_tokens()
        await qq.close(4009)  # the resume is refused, a new token identifies again
        await eventually(lambda: len(qq.greetings) == 3 and run.state == "connected")
        await qq.close(4915)
        await eventually(lambda: run.state == "auth_failed")
        everything = nest_logs(caplog) + " ".join(s.detail for s in run.statuses) + str(result.error)
        assert "very-secret-value" not in everything
        for token in qq.tokens:
            assert token not in everything


# -- trying a bot ------------------------------------------------------------------------------------------


async def test_probe_finds_the_bot_without_connecting() -> None:
    async with FakeQQBot() as qq:
        found = await probe({"app_id": APP_ID, "secret": SECRET}, api_url=qq.api_url, token_url=qq.token_url)
        assert found.ok and found.self_id == APP_ID and found.name == "测试机器人"
        assert not qq.greetings
        wrong = await probe({"app_id": APP_ID, "secret": "wrong"}, api_url=qq.api_url, token_url=qq.token_url)
        assert not wrong.ok and "AppID 或 AppSecret" in wrong.detail and "wrong" not in wrong.detail
        assert not (await probe({"app_id": APP_ID})).ok


async def test_probe_says_when_it_cannot_connect() -> None:
    found = await probe(
        {"app_id": APP_ID, "secret": "s"}, api_url="http://127.0.0.1:1", token_url="http://127.0.0.1:1/t"
    )
    assert not found.ok and "连不上" in found.detail


# -- the registry ------------------------------------------------------------------------------------------


def test_what_the_platform_can_do_is_what_the_design_says() -> None:
    assert capabilities_of("qqbot") == {"proactive", "send_image", "send_text"}
    for missing in (
        "sees_all",
        "comparable",
        "reply",
        "mention",
        "send_voice",
        "sticker_source",
        "set_profile",
        "fetch_history",
        "list_channels",
        "self_echo",
    ):
        assert not can("qqbot:1", missing)
    assert place_of("qqbot") == ("QQ 群", "QQ 私聊")
    assert check_user("qqbot", " E4F4AEA33253A2797FB897C50B81D7ED ") == "E4F4AEA33253A2797FB897C50B81D7ED"
    with pytest.raises(ValueError):
        check_user("qqbot", "12345")  # a QQ number is not an openid


def test_an_app_id_is_digits_and_names_its_secret() -> None:
    spec = PLATFORMS["qqbot"]
    assert spec.refs(APP_ID) == {"secret": f"NEST_QQBOT_{APP_ID}_SECRET"}
    assert not spec.probe_kicks
    with pytest.raises(ValueError):
        spec.clean({"app_id": "abc", "secret": "s"})
    assert spec.clean({"app_id": " 102000001 ", "secret": " s "}) == {"app_id": APP_ID, "secret": "s"}


async def test_the_real_builder_reads_the_secret_of_the_account(tmp_path: Path) -> None:
    secrets = SecretStore(tmp_path / ".env")
    secrets.set(f"NEST_QQBOT_{APP_ID}_SECRET", "s3cret")
    config = {"refs": {"secret": f"NEST_QQBOT_{APP_ID}_SECRET"}}
    account = Account(f"qqbot:{APP_ID}", "qqbot", APP_ID, "阿星", "", "", "", "", True, config)
    adapter = build_adapter(account, secrets, lambda status: None, None)  # type: ignore[arg-type]
    assert isinstance(adapter, QQBotAdapter) and adapter._secret == "s3cret" and adapter.account == APP_ID


# -- with the brain ----------------------------------------------------------------------------------------


async def test_a_call_in_a_group_is_answered_with_its_msg_id_and_the_bot_remembers(
    world: World,  # noqa: F811
) -> None:
    await upsert_account(world.db, platform="qqbot", self_id=APP_ID, name="阿星", http_url="", ws_url="")
    account = f"qqbot:{APP_ID}"
    await world.repo.upsert_bot(
        account_id=account, name="阿星", aliases=[], provider_id="model-10001", mode="live"
    )
    channel = await world.store.channel_id(GROUP)
    await world.repo.set_channel(account, channel, enabled=True, activity="mentions", cooldown_seconds=0)
    await world.brain.load()

    async def emit(event: Event) -> None:
        if not isinstance(event, MessageEvent):
            return
        row = await world.store.save(event)
        if row is not None:
            await world.brain.on_message(event, row)

    async with FakeQQBot() as qq:
        adapter = adapter_for(qq)
        world.brain.adapters = {account: adapter}
        await adapter.start(emit)
        await eventually(lambda: adapter.status().state == "connected")
        world.providers["10001"].queue("在呢")
        msg_id = await qq.group_at("在吗")
        [decision] = await world.settle(1)
        assert decision["outcome"] == "replied" and decision["reply"] == "在呢"
        [sent] = qq.sent
        assert sent["body"]["msg_id"] == msg_id and sent["body"]["content"] == "在呢"
        rows = await world.store.recent(channel)
        assert [(r["text"], bool(r["from_self"])) for r in rows] == [
            ("@测试机器人 在吗", False),
            ("在呢", True),
        ]
        assert account not in world.brain.foreign_at
        system = world.providers["10001"].requests[0][0].content
        assert "QQ 群" in system
        await adapter.stop()
