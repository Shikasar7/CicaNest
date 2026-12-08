"""One QQ 官方机器人 (q.qq.com, API v2), over its WebSocket: nest connects out, so no public address is
needed. Sending goes through the HTTP API.

An answer to a message carries that message's msg_id: such a "passive" reply is allowed for 60 minutes, five
times per message in a group and four in a private chat, each time with the next msg_seq. Whatever has no
message to answer, or has used those up, goes out as an "active" message, which has its own quota and which
a person can switch off. Pictures are uploaded first and sent by the file_info that comes back.

The platform never shows a bot its own messages: what goes out is delivered as a from_self event here. Only
@s arrive from groups unless the bot was given every message; either way nothing here pretends to see more.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import logging
import re
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from websockets.exceptions import WebSocketException

from nest.adapters.base import AdapterStatus, EventSink, MediaError, StatusSink
from nest.adapters.common import Backoff, SentIds, StatusKeeper, download, split_text
from nest.adapters.qqbot.api import (
    API_URL,
    EXPIRED,
    NOT_ALLOWED,
    REPEATED,
    TOKEN_URL,
    Api,
    AuthError,
    QQBotError,
)
from nest.adapters.qqbot.gateway import Dropped, Fatal, Gateway
from nest.adapters.qqbot.normalize import GROUP_EVENTS, MESSAGE_EVENTS, PLATFORM, normalize
from nest.core.events import (
    Action,
    ActionResult,
    ChannelInfo,
    ChannelRef,
    ChannelsSeen,
    Event,
    MessageEvent,
    Segment,
    SendMessage,
)
from nest.core.segments import render_text

log = logging.getLogger(__name__)

MAX_TEXT = 2000  # the docs give no number, only "too long" (40054007)
MAX_UPLOAD = 5 * 1024 * 1024  # a file sent inline; larger ones need the chunked upload, not done here
REPLY_WINDOW = 60 * 60.0
REPLIES = {"group": 5, "private": 4}  # per message; 50 in a group the bot's developer manages, not counted on
PER_MINUTE = 20  # per conversation, what the platform allows one receiver
REMEMBERED = 2048
IMAGE = 1  # file_type
NO_LINKS = "（链接发不了）"
LINK = re.compile(r"(?:https?://|www\.)[^\s<>()（）\"'，。！？、]+", re.IGNORECASE)


@dataclass
class Ticket:
    """What answering one message has used up."""

    when: float
    used: int = 0


def without_links(text: str) -> str:
    """QQ refuses the whole message when it holds a web address (40054010)."""
    return LINK.sub(NO_LINKS, text)


def _inline(segment: Segment) -> bytes | None:
    """nest's send segments carry files as base64://; anything else is not nest's to read."""
    source = str(segment.data.get("file") or "")
    if not source.startswith("base64://"):
        return None
    try:
        return base64.b64decode(source.removeprefix("base64://"), validate=True)
    except (binascii.Error, ValueError):
        return None


def outgoing(segments: Iterable[Segment]) -> list[tuple[str, Any]]:
    """What to send, in order: text pieces, then pictures. A segment QQ has no use for is skipped; a picture
    too large is a ValueError."""
    words: list[str] = []
    pictures: list[tuple[str, Any]] = []
    for segment in segments:
        if segment.type == "text":
            words.append(str(segment.data.get("text", "")))
        elif segment.type == "image":
            data = _inline(segment)
            if data is None:
                continue
            if len(data) > MAX_UPLOAD:
                raise ValueError(f"图片超过 {MAX_UPLOAD // 1024 // 1024} MB，QQ 官方机器人发不了")
            pictures.append(("image", (data, segment)))
    text = without_links("".join(words).strip())
    return [("text", piece) for piece in split_text(text, MAX_TEXT)] + pictures


def new_id() -> str:
    return uuid.uuid4().hex


class QQBotAdapter:
    platform = PLATFORM
    # proactive: the docs allow it within a quota, and a person can switch it off; a refusal says so.
    capabilities = frozenset({"proactive", "send_image", "send_text"})
    max_text = MAX_TEXT
    stuck_send_at = 0.0  # a NapCat thing

    def __init__(
        self,
        *,
        account: str,
        secret: str,
        name: str = "",
        on_status: StatusSink | None = None,
        api_url: str = API_URL,
        token_url: str = TOKEN_URL,
        transport: Any = None,
        backoff_initial: float = 5.0,  # /gateway may be asked twice a minute
        backoff_max: float = 300.0,
        stable_after: float = 60.0,
    ) -> None:
        self.account = account
        self._secret = secret
        self._name = name or account
        self._api = Api(account, secret, api_url=api_url, token_url=token_url, transport=transport)
        self._gateway = Gateway(self._api.token, self._on_dispatch)
        self._gateway_url = ""
        self._status = StatusKeeper(f"QQ 官方机器人 {account}", on_status)
        self._backoff = Backoff(backoff_initial, backoff_max, stable_after)
        self._task: asyncio.Task | None = None
        self._side: set[asyncio.Task] = set()
        self._emit: EventSink | None = None
        self._stopping = False
        self._bot_name = ""
        self._sent = SentIds()
        self._seen: OrderedDict[str, None] = OrderedDict()  # message ids delivered: QQ may push one twice
        self._tickets: OrderedDict[str, Ticket] = OrderedDict()  # msg_id -> what answering it used
        self._files: dict[tuple[str, str, str], tuple[str, float]] = {}  # (kind, id, sha) -> file_info, until
        self._spoken: dict[str, deque[float]] = {}  # conversation -> when something went out
        self._named: set[str] = set()  # groups whose name was asked for
        self._no_group_info = False  # the group info API is only for bots on its list

    # -- Adapter protocol --------------------------------------------------------------------------

    async def start(self, emit: EventSink) -> None:
        if self._task is None:
            self._stopping = False
            self._emit = emit
            self._task = asyncio.create_task(self._run(), name=f"qqbot:{self.account}")

    async def stop(self) -> None:
        self._stopping = True
        await self._gateway.close()
        for task in [self._task, *self._side]:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._task = None
        self._side.clear()
        await self._api.aclose()
        self._status.set("stopped", "已停止")

    def status(self) -> AdapterStatus:
        return self._status.current

    def sent_by_us(self, message_id: str) -> bool:
        return message_id in self._sent

    async def list_channels(self) -> list[ChannelInfo]:
        return []  # no such list: a group turns up when someone first @s the bot

    async def fetch_media(self, url: str, limit: int) -> bytes:
        if not url.startswith(("https://", "http://")):
            raise MediaError("这不是 QQ 的图片地址")
        return await download(self._api.http, url, limit)

    async def perform(self, action: Action) -> ActionResult:
        """Send. "failed" = it certainly did not go out; "unknown" = it may have. Never retried."""
        if not isinstance(action, SendMessage) or action.channel.account != self.account:
            return ActionResult("failed", error="这条消息不属于这个账号")
        current = self._status.current
        if current.state != "connected":
            reason = current.detail or current.state
            return ActionResult("failed", error=f"QQ 官方机器人当前不在线（{reason}），没有发送")
        try:
            parts = outgoing(action.segments)
        except ValueError as exc:
            return ActionResult("failed", error=str(exc))
        if not parts:
            return ActionResult("failed", error="这条消息里没有 QQ 官方机器人能发的内容")
        sent: list[str] = []
        for kind, part in parts:
            if not self._may_speak(action.channel):
                return self._stopped_at("这个会话发得太多了，先停一停", sent, sure=True)
            try:
                if kind == "text":
                    body: dict[str, Any] = {"msg_type": 0, "content": part}
                    shown = Segment("text", {"text": part})
                else:
                    data, segment = part
                    info = await self._file_info(action.channel, data)
                    body = {"msg_type": 7, "media": {"file_info": info}}
                    summary = segment.data.get("summary")
                    shown = Segment("image", {"summary": summary} if summary else {})
                answer = await self._send(action, body)
            except QQBotError as exc:
                return self._stopped_at(exc.detail, sent, sure=exc.sure)
            message_id = str(answer.get("id") or f"self:{new_id()}")
            self._sent.add(message_id)
            await self._deliver_own(action.channel, shown, message_id)
            sent.append(message_id)
        return ActionResult("succeeded", message_id=sent[0])

    # -- sending ---------------------------------------------------------------------------------

    def _ticket(self, trigger: str | None, kind: str) -> Ticket | None:
        """The message being answered, while it still can be. One not seen here (nest restarted) is tried:
        the platform says if it is too late."""
        if not trigger or trigger.startswith("self:"):
            return None
        ticket = self._tickets.get(trigger)
        if ticket is None:
            ticket = self._tickets[trigger] = Ticket(time.time())
            self._trim(self._tickets)
        if time.time() - ticket.when >= REPLY_WINDOW or ticket.used >= REPLIES[kind]:
            return None
        return ticket

    async def _send(self, action: SendMessage, body: dict[str, Any]) -> dict[str, Any]:
        """As an answer to the message that called for it while that is allowed, else as an active message."""
        channel = action.channel
        ticket = self._ticket(action.trigger, channel.kind)
        while ticket is not None and ticket.used < REPLIES[channel.kind]:
            ticket.used += 1
            passive = {**body, "msg_id": action.trigger, "msg_seq": ticket.used}
            try:
                return await self._api.send(channel.kind, channel.id, passive)
            except QQBotError as exc:
                if exc.code in REPEATED:
                    continue  # that msg_seq went out before (nest restarted): the next one
                if exc.code in EXPIRED:
                    ticket.used = REPLIES[channel.kind]
                    log.info("QQ 官方机器人 %s：回复次数或时间用完了，改发主动消息", self.account)
                    break
                raise
        return await self._api.send(channel.kind, channel.id, body)

    async def _file_info(self, channel: ChannelRef, data: bytes) -> str:
        """Upload once per conversation; the platform says how long what it gives back may be reused."""
        key = (channel.kind, channel.id, hashlib.sha256(data).hexdigest())
        known = self._files.get(key)
        if known is not None and time.time() < known[1]:
            return known[0]
        answer = await self._api.upload(channel.kind, channel.id, IMAGE, base64.b64encode(data).decode())
        try:
            ttl = float(answer.get("ttl") or 0)
        except (TypeError, ValueError):
            ttl = 0.0
        until = time.time() + ttl - 30 if ttl > 0 else float("inf")
        if len(self._files) >= REMEMBERED:
            self._files.clear()
        self._files[key] = (str(answer["file_info"]), until)
        return str(answer["file_info"])

    def _may_speak(self, channel: ChannelRef) -> bool:
        now = time.time()
        times = self._spoken.setdefault(channel.key, deque())
        while times and times[0] < now - 60:
            times.popleft()
        if len(times) >= PER_MINUTE:
            return False
        times.append(now)
        return True

    def _stopped_at(self, error: str, sent: list[str], *, sure: bool) -> ActionResult:
        error = self._api.clean(error)
        if sent:
            return ActionResult(
                "unknown", message_id=sent[0], error=f"长消息只发出了前 {len(sent)} 段：{error}"
            )
        return ActionResult("failed" if sure else "unknown", error=error)

    async def _deliver_own(self, channel: ChannelRef, shown: Segment, message_id: str) -> None:
        """No echo here: this is the only way the message reaches storage, and the bot's own context."""
        segments = (shown,)
        await self._deliver(
            MessageEvent(
                channel=channel,
                message_id=message_id,
                sender_id=self.account,
                sender_name=self._bot_name or self._name,
                segments=segments,
                text=render_text(segments),
                timestamp=time.time(),
                from_self=True,
            )
        )

    async def _deliver(self, event: Event) -> None:
        assert self._emit is not None
        try:
            await self._emit(event)
        except Exception:
            log.exception("QQ 官方机器人 %s 处理事件出错，已跳过这一条", self.account)

    # -- receiving -------------------------------------------------------------------------------

    async def _on_dispatch(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "READY":
            user = data.get("user") or {}
            self._bot_name = str(user.get("username") or "") if isinstance(user, dict) else ""
            self._status.set("connected", self._bot_name or self._name)
        elif kind == "RESUMED":
            log.info("QQ 官方机器人 %s 续上了原来的会话", self.account)
            self._status.set("connected", self._bot_name or self._name)
        elif kind in MESSAGE_EVENTS:
            await self._message(kind, data)
        elif kind == "GROUP_ADD_ROBOT":
            group = str(data.get("group_openid") or "")
            log.info("QQ 官方机器人 %s 被加进了群 %s", self.account, group)
            if group:
                self._look_up(group)
        elif kind in ("GROUP_DEL_ROBOT", "GROUP_MSG_REJECT", "GROUP_MSG_RECEIVE"):
            log.info("QQ 官方机器人 %s：%s（群 %s）", self.account, kind, data.get("group_openid"))
        elif kind in ("C2C_MSG_REJECT", "C2C_MSG_RECEIVE", "FRIEND_ADD", "FRIEND_DEL"):
            log.info("QQ 官方机器人 %s：%s", self.account, kind)

    async def _message(self, kind: str, data: dict[str, Any]) -> None:
        try:
            message_id = str(data["id"])
            if message_id in self._seen:  # pushed again, or as both an @ and a group message
                return
            self._seen[message_id] = None
            self._trim(self._seen)
            event = normalize(kind, data, self.account, self._bot_name or self._name)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            log.warning("QQ 官方机器人 %s 跳过一条无法识别的消息：%s", self.account, type(exc).__name__)
            return
        if event is None:
            return
        self._tickets[message_id] = Ticket(time.time())
        self._trim(self._tickets)
        await self._deliver(event)
        if kind in GROUP_EVENTS:
            self._look_up(event.channel.id)

    def _look_up(self, group: str) -> None:
        if self._no_group_info or group in self._named:
            return
        self._named.add(group)
        task = asyncio.create_task(self._name_group(group), name=f"qqbot:group:{self.account}")
        self._side.add(task)
        task.add_done_callback(self._side.discard)

    async def _name_group(self, group: str) -> None:
        """Only bots on the platform's list may ask; for the rest the user names the group in the console."""
        try:
            info = await self._api.group_info(group)
        except QQBotError as exc:
            if exc.code in NOT_ALLOWED:
                self._no_group_info = True
                log.info("QQ 官方机器人 %s 查不了群名，群名请在控制台填", self.account)
            else:
                self._named.discard(group)  # maybe next time
            return
        name = str(info.get("group_name") or "").strip()
        if name:
            channel = ChannelRef(PLATFORM, self.account, "group", group)
            await self._deliver(ChannelsSeen((ChannelInfo(channel, name),)))

    @staticmethod
    def _trim(table: OrderedDict[str, Any]) -> None:
        while len(table) > REMEMBERED:
            table.popitem(last=False)

    # -- connection loop -------------------------------------------------------------------------

    async def _run(self) -> None:
        self._status.set("connecting", "正在连接")
        if not self._secret:
            self._status.set("auth_failed", "还没有填 AppSecret")
            return
        while not self._stopping:
            started = time.monotonic()
            try:
                await self._api.token()
                if not self._gateway_url:
                    self._gateway_url = await self._api.gateway()
                await self._gateway.run(self._gateway_url)
                detail = "连接被关闭"
            except asyncio.CancelledError:
                raise
            except AuthError as exc:
                self._status.set("auth_failed", self._api.clean(exc.detail))
                return
            except Fatal as exc:
                self._status.set(exc.state, exc.detail)  # type: ignore[arg-type]
                return
            except Dropped as exc:
                detail = exc.detail
            except QQBotError as exc:
                detail = self._api.clean(exc.detail)
            except (OSError, TimeoutError, WebSocketException) as exc:
                detail = f"连不上 QQ（{type(exc).__name__}）"
                self._gateway_url = ""  # ask where to connect again
            except Exception as exc:
                log.exception("QQ 官方机器人 %s 连接出现未预期的错误", self.account)
                detail = f"内部错误：{type(exc).__name__}"
            if self._stopping:
                break
            wait = self._backoff.next(time.monotonic() - started)
            self._status.set("reconnecting", f"{detail}；{wait:.0f} 秒后重试" if wait >= 1 else detail)
            await asyncio.sleep(wait)
