"""Trying a QQ 官方机器人's AppID and AppSecret: get a token and ask who the bot is. No WebSocket is opened,
so this is safe while the bot is online. Never raises, and nothing it says holds the secret or a token."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from nest.adapters.base import Probed
from nest.adapters.qqbot.api import API_URL, TOKEN_URL, Api, AuthError, QQBotError


async def probe(
    fields: Mapping[str, str], *, api_url: str = API_URL, token_url: str = TOKEN_URL, transport: Any = None
) -> Probed:
    app_id, secret = fields.get("app_id", "").strip(), fields.get("secret", "").strip()
    if not app_id or not secret:
        return Probed(False, detail="AppID 和 AppSecret 都要填")
    api = Api(app_id, secret, api_url=api_url, token_url=token_url, transport=transport)
    try:
        me = await api.me()
    except AuthError as exc:
        return Probed(False, detail=api.clean(exc.detail))
    except QQBotError as exc:
        return Probed(False, detail=api.clean(exc.detail))
    finally:
        await api.aclose()
    name = str(me.get("username") or "")
    shown = f"「{name}」" if name else "这个机器人"
    return Probed(
        True,
        self_id=app_id,
        name=name,
        detail=f"连上了{shown}。保存后到群里 @ 它一次，群才会出现在这里",
    )
