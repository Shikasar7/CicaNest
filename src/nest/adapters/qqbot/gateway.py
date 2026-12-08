"""One WebSocket connection to QQ 官方机器人 at a time: Hello, heartbeats, Identify or Resume, and what it
means when it closes. Reconnecting, and how long to wait first, is the adapter's business.

The session outlives a dropped connection: session_id and the last sequence number are kept, and the next
run() resumes. The token is asked for on every greeting, so a resumed session carries a current one.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import websockets
from websockets.exceptions import ConnectionClosed

log = logging.getLogger(__name__)

# websockets logs every frame at debug level, and the Identify frame holds the token.
quiet = logging.getLogger("nest.adapters.qqbot.frames")
quiet.setLevel(logging.WARNING)

INTENTS = 1 << 25  # GROUP_AND_C2C_EVENT: group and private messages, joining and leaving groups, friends
MAX_FRAME = 16 * 1024 * 1024
OPEN_TIMEOUT = 15.0
HELLO_TIMEOUT = 15.0
RESUMABLE_CLOSE = 4000  # how nest ends a connection it wants to resume
INVALID_LIMIT = 3  # Identify refused this many times in a row: it is not the connection

DISPATCH, HEARTBEAT, IDENTIFY, RESUME, RECONNECT, INVALID_SESSION, HELLO, HEARTBEAT_ACK = (
    0,
    1,
    2,
    6,
    7,
    9,
    10,
    11,
)

# Close codes retrying cannot fix (the docs' table: neither Resume nor Identify may be tried again).
FATAL = {
    4001: ("misconfigured", "QQ 说 nest 发的数据不对（4001），要升级 nest"),
    4002: ("misconfigured", "QQ 说 nest 发的数据不对（4002），要升级 nest"),
    4010: ("misconfigured", "QQ 说分片设置不对（4010），要升级 nest"),
    4011: ("misconfigured", "QQ 说这个机器人要分片连接（4011），nest 还不支持"),
    4012: ("misconfigured", "QQ 说接口版本不对（4012），要升级 nest"),
    4013: ("misconfigured", "这个机器人没有群聊和单聊消息的权限（4013）"),
    4014: ("misconfigured", "这个机器人没有群聊和单聊消息的权限（4014）：到 QQ 开放平台看看"),
    4914: ("misconfigured", "机器人已下架，只能连沙箱环境（4914）：到 QQ 开放平台看看"),
    4915: ("auth_failed", "机器人被封禁了（4915），要先申请解封"),
}
RESUMABLE = {4008, 4009}  # too fast, timed out: the session goes on


class Fatal(Exception):
    """QQ ended this and retrying will not help."""

    def __init__(self, state: str, detail: str) -> None:
        super().__init__(detail)
        self.state = state
        self.detail = detail


class Dropped(Exception):
    """The connection ended; the adapter connects again. `detail` is for the console."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


Dispatch = Callable[[str, dict[str, Any]], Awaitable[None]]
TokenSource = Callable[..., Awaitable[str]]  # token(fresh=False)


class Gateway:
    def __init__(self, token: TokenSource, on_dispatch: Dispatch) -> None:
        self._token = token
        self._on_dispatch = on_dispatch
        self.session_id = ""
        self.seq: int | None = None
        self.invalid_in_a_row = 0
        self._stale_token = False  # a refused greeting asks for a new token next time
        self.skipped_frames = 0
        self.heartbeats = 0
        self._ws: Any = None
        self._acked = True

    @property
    def resumable(self) -> bool:
        return bool(self.session_id)

    def forget_session(self) -> None:
        self.session_id = ""
        self.seq = None

    async def close(self) -> None:
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()

    async def run(self, url: str) -> None:
        """One connection, until it ends: always raises Dropped or Fatal."""
        # proxy=None: QQ is reached directly; the default would read the environment and system settings.
        async with websockets.connect(
            url,
            proxy=None,
            ping_interval=None,  # QQ has its own heartbeat
            open_timeout=OPEN_TIMEOUT,
            close_timeout=2,
            max_size=MAX_FRAME,
            logger=quiet,
        ) as ws:
            self._ws = ws
            beat: asyncio.Task[None] | None = None
            try:
                hello = await asyncio.wait_for(self._hello(ws), HELLO_TIMEOUT)
                self._acked = True
                await ws.send(json.dumps(await self._greeting()))
                beat = asyncio.create_task(self._beat(ws, hello / 1000), name="qqbot:heartbeat")
                async for frame in ws:
                    await self._frame(ws, frame)
                self._closed(ws.close_code)
            except ConnectionClosed as exc:
                self._closed(exc.rcvd.code if exc.rcvd is not None else None)
            finally:
                if beat is not None:
                    beat.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await beat
                self._ws = None

    async def _hello(self, ws: Any) -> float:
        while True:
            payload = _load(await ws.recv())
            if payload is not None and payload.get("op") == HELLO:
                return float((payload.get("d") or {}).get("heartbeat_interval") or 45000)

    async def _greeting(self) -> dict[str, Any]:
        token = f"QQBot {await self._token(fresh=self._stale_token)}"
        self._stale_token = False
        if self.resumable:
            return {"op": RESUME, "d": {"token": token, "session_id": self.session_id, "seq": self.seq}}
        return {
            "op": IDENTIFY,
            "d": {
                "token": token,
                "intents": INTENTS,
                "shard": [0, 1],
                "properties": {"$os": "linux", "$browser": "nest", "$device": "nest"},
            },
        }

    async def _beat(self, ws: Any, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            if not self._acked:
                log.info("QQ 没有回应心跳，换一条连接")
                with contextlib.suppress(Exception):
                    await ws.close(code=RESUMABLE_CLOSE, reason="no heartbeat ack")
                return
            self._acked = False
            await self._heartbeat(ws)

    async def _heartbeat(self, ws: Any) -> None:
        self.heartbeats += 1
        with contextlib.suppress(ConnectionClosed):
            await ws.send(json.dumps({"op": HEARTBEAT, "d": self.seq}))

    async def _frame(self, ws: Any, frame: str | bytes) -> None:
        payload = _load(frame)
        if payload is None:
            self.skipped_frames += 1
            log.warning("QQ 发来无法解析的数据，已跳过")
            return
        op = payload.get("op")
        if op == DISPATCH:
            if isinstance(payload.get("s"), int):
                self.seq = payload["s"]
            await self._dispatch(str(payload.get("t")), payload.get("d"))
        elif op == HEARTBEAT_ACK:
            self._acked = True
        elif op == HEARTBEAT:
            await self._heartbeat(ws)
        elif op == RECONNECT:
            with contextlib.suppress(Exception):
                await ws.close(code=RESUMABLE_CLOSE, reason="reconnect requested")
            raise Dropped("QQ 要求重连")
        elif op == INVALID_SESSION:
            self.forget_session()
            self._stale_token = True
            self.invalid_in_a_row += 1
            with contextlib.suppress(Exception):
                await ws.close(code=RESUMABLE_CLOSE, reason="invalid session")
            if self.invalid_in_a_row >= INVALID_LIMIT:
                raise Fatal("misconfigured", "QQ 一直不接受这个机器人的连接：看看 AppSecret 和机器人的权限")
            raise Dropped("QQ 说这个会话失效了")

    async def _dispatch(self, kind: str, data: Any) -> None:
        if not isinstance(data, dict):
            data = {}
        if kind == "READY":
            self.session_id = str(data.get("session_id") or "")
            self.invalid_in_a_row = 0
        elif kind == "RESUMED":
            self.invalid_in_a_row = 0
        await self._on_dispatch(kind, data)

    def _closed(self, code: int | None) -> None:
        if code in FATAL:
            state, detail = FATAL[code]
            raise Fatal(state, detail)
        if code is not None and code >= 4000 and code not in RESUMABLE and code != RESUMABLE_CLOSE:
            self.forget_session()  # the docs: anything else, Identify again
        raise Dropped(f"QQ 断开了连接（{code}）" if code else "和 QQ 的连接断了")


def _load(frame: str | bytes) -> dict[str, Any] | None:
    try:
        payload = json.loads(frame)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None
