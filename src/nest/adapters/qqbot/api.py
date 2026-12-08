"""QQ 官方机器人's HTTP side: an access token from the AppID and AppSecret, and the few OpenAPI calls nest
makes. Neither the secret nor a token is ever put into an error, a log line or an event.

A token lives 7200 seconds. Asking again earlier gives back the same one; within its last 60 seconds a new one
comes, and the old one still works for those seconds. So it is asked for once it is that close, and once more
when the API says 401.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from nest.llm.http import client, scrub

log = logging.getLogger(__name__)

# httpx logs every request at info level; its debug lines carry headers.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

API_URL = "https://api.bot.qq.com"
TOKEN_URL = "https://api.bot.qq.com/app/getAppAccessToken"
TIMEOUT = 15.0
RENEW_BEFORE = 55.0  # a new token comes only in the old one's last 60 seconds

# What a refusal means, said for the console. Codes from the send, upload and group pages of the API v2 docs.
EXPIRED = {40034005, 304103, 40034128}  # the message cannot be answered any more (too late or too often)
REPEATED = {40054005}  # this msg_id + msg_seq went out already
NOT_ALLOWED = {11253}  # an API this bot may not call
MEANINGS = {
    40034005: "这条消息已经过了能回复的时间",
    304103: "这条消息已经过了能回复的时间",
    40034128: "这条消息能回复的时间或次数用完了",
    40054005: "这条回复重复了",
    40034100: "主动消息发得太快，被限制了",
    40034105: "这个机器人没有发主动消息的权限",
    40034101: "机器人不在这个群里",
    40054003: "机器人不在这个群里",
    40054002: "机器人在这个群里被禁言了",
    40054004: "对方还不是机器人的好友",
    40054013: "对方关掉了接收这个机器人的消息",
    40054016: "机器人已下线",
    40054007: "消息太长了",
    40054010: "消息里有网址，QQ 不让机器人发",
    40034006: "消息内容没有通过审核",
    22006: "消息类型和内容对不上",
    11253: "这个接口只开放给白名单机器人",
}


class QQBotError(Exception):
    """The API said no, or could not be reached. `sure`: certainly nothing happened (a refusal) rather
    than maybe (a dropped connection, a 5xx)."""

    def __init__(self, detail: str, *, code: int | None = None, status: int = 0, sure: bool = True) -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status
        self.sure = sure


class AuthError(QQBotError):
    """The AppID and AppSecret were refused: trying again will not help."""


def _code(body: Any) -> int | None:
    if not isinstance(body, dict):
        return None
    for key in ("code", "err_code"):
        value = body.get(key)
        if isinstance(value, int) and value:
            return value
        if isinstance(value, str) and value.lstrip("-").isdigit() and int(value):
            return int(value)
    return None


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


class Api:
    def __init__(
        self,
        app_id: str,
        secret: str,
        *,
        api_url: str = API_URL,
        token_url: str = TOKEN_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._app_id = app_id
        self._secret = secret
        self._api_url = api_url.rstrip("/")
        self._token_url = token_url
        # proxy=None: QQ is reached directly, and the environment's proxy settings are not read.
        self._http = client(timeout=TIMEOUT, transport=transport)
        self._token = ""
        self._expires = 0.0
        self._renewing = asyncio.Lock()
        self.token_requests = 0

    @property
    def http(self) -> httpx.AsyncClient:
        return self._http

    async def aclose(self) -> None:
        await self._http.aclose()

    def clean(self, text: str) -> str:
        return scrub(text, self._secret, self._token)

    # -- the token -------------------------------------------------------------------------------

    async def token(self, *, fresh: bool = False) -> str:
        async with self._renewing:
            if fresh or not self._token or time.time() >= self._expires - RENEW_BEFORE:
                await self._renew()
            return self._token

    async def _renew(self) -> None:
        self.token_requests += 1
        body = {"appId": self._app_id, "clientSecret": self._secret}
        try:
            response = await self._http.post(self._token_url, json=body)
        except httpx.HTTPError as exc:
            raise QQBotError(f"连不上 QQ 开放平台（{type(exc).__name__}）", sure=False) from None
        data = _json(response)
        token = data.get("access_token") if isinstance(data, dict) else None
        if response.status_code >= 500:
            raise QQBotError(f"QQ 开放平台出错了（HTTP {response.status_code}）", sure=False)
        if not token:
            code = _code(data)
            why = self.clean(str(data.get("message") or "")) if isinstance(data, dict) else ""
            raise AuthError(
                f"AppID 或 AppSecret 不对（{code or response.status_code}）{'：' + why if why else ''}",
                code=code,
                status=response.status_code,
            )
        try:
            lasts = float(data.get("expires_in") or 7200)
        except (TypeError, ValueError):
            lasts = 7200.0
        self._token = str(token)
        self._expires = time.time() + lasts

    # -- calls -----------------------------------------------------------------------------------

    async def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        """One OpenAPI call; on a 401 the token is renewed and the call made once more."""
        for attempt in range(2):
            headers = {"Authorization": f"QQBot {await self.token(fresh=attempt > 0)}"}
            try:
                response = await self._http.request(method, self._api_url + path, json=body, headers=headers)
            except httpx.TimeoutException:
                raise QQBotError("QQ 没有及时回应，不确定发没发出去", sure=False) from None
            except httpx.HTTPError as exc:
                raise QQBotError(f"连不上 QQ（{type(exc).__name__}）", sure=False) from None
            if response.status_code == 401 and attempt == 0:
                continue
            return self._answer(response)
        raise AssertionError("unreachable")

    def _answer(self, response: httpx.Response) -> Any:
        data = _json(response)
        code = _code(data)
        if response.status_code < 300 and code is None:
            return data if data is not None else {}
        if response.status_code == 401:
            raise AuthError("QQ 不认这个机器人的凭证（401）", code=code, status=401)
        if response.status_code >= 500 and code is None:
            detail = f"QQ 出错了（HTTP {response.status_code}）"
            raise QQBotError(detail, status=response.status_code, sure=False)
        message = self.clean(str(data.get("message") or "")) if isinstance(data, dict) else ""
        meaning = MEANINGS.get(code or 0) or message or f"HTTP {response.status_code}"
        detail = f"QQ 拒绝了（{code or response.status_code}）：{meaning}"
        raise QQBotError(detail, code=code, status=response.status_code)

    async def gateway(self) -> str:
        data = await self.call("GET", "/gateway")
        url = data.get("url") if isinstance(data, dict) else None
        if not url:
            raise QQBotError("QQ 没有给出连接地址", sure=False)
        return str(url)

    async def me(self) -> dict[str, Any]:
        data = await self.call("GET", "/users/@me")
        return data if isinstance(data, dict) else {}

    async def group_info(self, group: str) -> dict[str, Any]:
        data = await self.call("GET", f"/v2/groups/{group}/info")
        return data if isinstance(data, dict) else {}

    async def send(self, kind: str, target: str, body: dict[str, Any]) -> dict[str, Any]:
        data = await self.call("POST", f"{_place(kind, target)}/messages", body)
        return data if isinstance(data, dict) else {}

    async def upload(self, kind: str, target: str, file_type: int, data_b64: str) -> dict[str, Any]:
        body = {"file_type": file_type, "file_data": data_b64, "srv_send_msg": False}
        data = await self.call("POST", f"{_place(kind, target)}/files", body)
        if not isinstance(data, dict) or not data.get("file_info"):
            raise QQBotError("QQ 收下了图片但没有给出 file_info")
        return data


def _place(kind: str, target: str) -> str:
    return f"/v2/groups/{target}" if kind == "group" else f"/v2/users/{target}"
