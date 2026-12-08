"""In-process fake of QQ 官方机器人's OpenAPI and WebSocket, on a real socket on 127.0.0.1, so the adapter
under test uses its real network code. It hands out tokens, refuses a fourth answer to a private message and a
repeated msg_seq the way the docs say, and records everything sent.

    async with FakeQQBot() as qq:
        await qq.group_at("你好", group="G1", member="M1")
        assert qq.sent[0]["body"]["msg_id"]
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
from datetime import datetime, timedelta, timezone
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

APP_ID = "102000001"
CHINA = timezone(timedelta(hours=8))


def now() -> str:
    return datetime.now(CHINA).isoformat(timespec="seconds")


SECRET = "fixture-app-secret"


class FakeQQBot:
    def __init__(self, *, app_id: str = APP_ID, secret: str = SECRET) -> None:
        self.app_id = app_id
        self.secret = secret
        self.bot_name = "测试机器人"
        self.expires_in = "7200"
        self.answer_heartbeats = True
        self.heartbeat_interval = 45000
        self.refuse_active = False  # active messages: 40034105
        self.expired: set[str] = set()  # msg_ids too old to answer
        self.group_names: dict[str, str] = {}  # empty: the bot is not on the group info list (11253)
        self.invalid_session = False  # every Identify answered with op 9
        self.tokens: list[str] = []
        self.valid: set[str] = set()
        self.token_requests: list[dict[str, Any]] = []
        self.requests: list[tuple[str, str, dict[str, str]]] = []  # method, path, headers
        self.sent: list[dict[str, Any]] = []  # {"kind", "target", "body"}
        self.uploads: list[dict[str, Any]] = []
        self.greetings: list[dict[str, Any]] = []  # Identify and Resume frames
        self.heartbeats = 0
        self._answered: dict[str, set[int]] = {}
        self._clients: set[WebSocket] = set()
        self._seq = 0
        self._next = 0
        self._sessions = 0
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task | None = None
        self._sock: socket.socket | None = None
        self.port = 0

    # -- lifecycle -------------------------------------------------------------------------------

    async def __aenter__(self) -> FakeQQBot:
        app = Starlette(
            routes=[
                Route("/app/getAppAccessToken", self._token, methods=["POST"]),
                Route("/gateway", self._gateway),
                Route("/users/@me", self._me),
                Route("/media/{name}", self._media),
                Route("/v2/groups/{target}/info", self._group_info),
                Route("/v2/{where}/{target}/messages", self._send, methods=["POST"]),
                Route("/v2/{where}/{target}/files", self._upload, methods=["POST"]),
                WebSocketRoute("/websocket", self._ws),
            ]
        )
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, lifespan="off"))
        self._task = asyncio.create_task(self._server.serve(sockets=[self._sock]))
        while not self._server.started:
            if self._task.done():
                self._task.result()
            await asyncio.sleep(0.01)
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()
        assert self._server is not None and self._task is not None
        self._server.should_exit = True
        await self._task
        if self._sock is not None:
            self._sock.close()

    @property
    def api_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def token_url(self) -> str:
        return f"{self.api_url}/app/getAppAccessToken"

    # -- test controls ---------------------------------------------------------------------------

    @property
    def connected_clients(self) -> int:
        return len(self._clients)

    def expire_tokens(self) -> None:
        self.valid.clear()

    def next_id(self, prefix: str) -> str:
        self._next += 1
        return f"{prefix}{self._next}"

    async def dispatch(self, kind: str, data: dict[str, Any]) -> None:
        self._seq += 1
        frame = {"op": 0, "s": self._seq, "t": kind, "d": data, "id": f"{kind}:{self._seq}"}
        for client in list(self._clients):
            with contextlib.suppress(Exception):
                await client.send_text(json.dumps(frame, ensure_ascii=False))

    async def group_at(
        self,
        content: str,
        *,
        group: str = "G1",
        member: str = "MEMBER1",
        msg_id: str | None = None,
        **more: Any,
    ) -> str:
        msg_id = msg_id or self.next_id("gmsg-")
        author = {
            "id": member,
            "member_openid": member,
            "member_nickname": "群友甲",
            "union_openid": "U" + member,
        }
        data = {
            "id": msg_id,
            "author": author,
            "content": f" {content}",
            "group_openid": group,
            "timestamp": now(),
            **more,
        }
        await self.dispatch("GROUP_AT_MESSAGE_CREATE", data)
        return msg_id

    async def c2c(self, content: str, *, user: str = "USER1", msg_id: str | None = None, **more: Any) -> str:
        msg_id = msg_id or self.next_id("cmsg-")
        author = {"id": user, "user_openid": user, "username": "私聊乙"}
        data = {"id": msg_id, "author": author, "content": content, "timestamp": now()}
        await self.dispatch("C2C_MESSAGE_CREATE", {**data, **more})
        return msg_id

    async def op(self, op: int, data: Any = None) -> None:
        for client in list(self._clients):
            with contextlib.suppress(Exception):
                await client.send_text(json.dumps({"op": op, "d": data}))

    async def close(self, code: int = 1011) -> None:
        for client in list(self._clients):
            with contextlib.suppress(Exception):
                await client.close(code=code)
        self._clients.clear()

    # -- HTTP ------------------------------------------------------------------------------------

    def _authorized(self, request: Request) -> bool:
        header = request.headers.get("authorization", "")
        self.requests.append((request.method, request.url.path, dict(request.headers)))
        return header.startswith("QQBot ") and header.removeprefix("QQBot ") in self.valid

    @staticmethod
    def _unauthorized() -> JSONResponse:
        return JSONResponse({"code": 11244, "message": "token not exist or expire"}, status_code=401)

    async def _token(self, request: Request) -> JSONResponse:
        body = await request.json()
        self.token_requests.append(body)
        if body.get("appId") != self.app_id or body.get("clientSecret") != self.secret:
            return JSONResponse({"code": 100016, "message": "invalid appid or secret"})
        token = self.next_id("token-")
        self.tokens.append(token)
        self.valid.add(token)
        return JSONResponse({"access_token": token, "expires_in": self.expires_in})

    async def _gateway(self, request: Request) -> JSONResponse:
        if not self._authorized(request):
            return self._unauthorized()
        return JSONResponse({"url": f"ws://127.0.0.1:{self.port}/websocket"})

    async def _me(self, request: Request) -> JSONResponse:
        if not self._authorized(request):
            return self._unauthorized()
        return JSONResponse({"id": "BOTUSER", "username": self.bot_name, "avatar": ""})

    async def _media(self, request: Request) -> Response:
        return Response(b"picture bytes", media_type="image/png")

    async def _group_info(self, request: Request) -> JSONResponse:
        if not self._authorized(request):
            return self._unauthorized()
        group = request.path_params["target"]
        if group not in self.group_names:
            return JSONResponse({"code": 11253, "message": "no permission"}, status_code=403)
        return JSONResponse({"group_openid": group, "group_name": self.group_names[group]})

    async def _send(self, request: Request) -> JSONResponse:
        if not self._authorized(request):
            return self._unauthorized()
        where, target = request.path_params["where"], request.path_params["target"]
        body = await request.json()
        self.sent.append(
            {"kind": "group" if where == "groups" else "private", "target": target, "body": body}
        )
        msg_id = body.get("msg_id")
        if msg_id:
            if msg_id in self.expired:
                return JSONResponse({"code": 40034128, "message": "passive reply limit"}, status_code=400)
            seqs = self._answered.setdefault(msg_id, set())
            seq = int(body.get("msg_seq") or 1)
            if seq in seqs:
                return JSONResponse({"code": 40054005, "message": "duplicated"}, status_code=400)
            if len(seqs) >= (5 if where == "groups" else 4):
                return JSONResponse({"code": 40034128, "message": "passive reply limit"}, status_code=400)
            seqs.add(seq)
        elif self.refuse_active:
            return JSONResponse({"code": 40034105, "message": "no permission"}, status_code=400)
        return JSONResponse({"id": self.next_id("sent-"), "timestamp": "2026-12-08T10:00:01+08:00"})

    async def _upload(self, request: Request) -> JSONResponse:
        if not self._authorized(request):
            return self._unauthorized()
        body = await request.json()
        self.uploads.append({"target": request.path_params["target"], "body": body})
        return JSONResponse(
            {"file_uuid": self.next_id("uuid-"), "file_info": self.next_id("info-"), "ttl": 300}
        )

    # -- WebSocket -------------------------------------------------------------------------------

    async def _ws(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._clients.add(websocket)
        try:
            await websocket.send_text(
                json.dumps({"op": 10, "d": {"heartbeat_interval": self.heartbeat_interval}})
            )
            while True:
                frame = json.loads(await websocket.receive_text())
                await self._on_frame(websocket, frame)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            self._clients.discard(websocket)

    async def _on_frame(self, websocket: WebSocket, frame: dict[str, Any]) -> None:
        op = frame.get("op")
        if op == 1:
            self.heartbeats += 1
            if self.answer_heartbeats:
                await websocket.send_text(json.dumps({"op": 11}))
            return
        if op not in (2, 6):
            return
        self.greetings.append(frame)
        token = str(frame["d"].get("token") or "").removeprefix("QQBot ")
        if token not in self.valid or (op == 2 and self.invalid_session):
            await websocket.send_text(json.dumps({"op": 9, "d": False}))
            return
        self._seq += 1
        if op == 2:
            self._sessions += 1
            user = {"id": "BOTUSER", "username": self.bot_name, "bot": True}
            ready = {"version": 1, "session_id": f"session-{self._sessions}", "user": user, "shard": [0, 1]}
            await websocket.send_text(json.dumps({"op": 0, "s": self._seq, "t": "READY", "d": ready}))
        else:
            await websocket.send_text(json.dumps({"op": 0, "s": self._seq, "t": "RESUMED", "d": ""}))
