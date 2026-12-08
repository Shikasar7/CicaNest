"""QQ 官方机器人 events → nest's events. Pure functions; raise KeyError, TypeError or ValueError on a
malformed one.

Everyone is an openid here, not a QQ number: a group is its group_openid, a person in a group their
member_openid, a person in a private chat their user_openid (the docs do not say the last two match).

A GROUP_AT_MESSAGE_CREATE always calls the bot, and its content comes with that @ already taken off: it is put
back as the first segment and self_id goes into `mentions` without looking. A GROUP_MESSAGE_CREATE (when the
bot receives every message of a group) says who it calls in `mentions`, the bot's own entry marked is_you.
Other @s are written <@member_openid> in the content, @全体成员 <@all>.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from nest.core.events import ChannelRef, MessageEvent, Segment
from nest.core.segments import render_text

PLATFORM = "qqbot"
GROUP_EVENTS = ("GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE")
PRIVATE_EVENTS = ("C2C_MESSAGE_CREATE",)
MESSAGE_EVENTS = GROUP_EVENTS + PRIVATE_EVENTS
# <@openid>, <@!openid>, <@all>; and QQ's own faces, which arrive as <faceType=…> tags.
TAG = re.compile(r"<@!?([A-Za-z0-9_-]+)>|<faceType=[^>]*>")


def short(openid: str) -> str:
    return openid[:6] if openid else "?"


def timestamp_of(value: Any) -> float:
    if isinstance(value, int | float):
        return float(value)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


def url_of(raw: str) -> str:
    """Attachment urls sometimes come without their scheme."""
    if raw.startswith("//"):
        return "https:" + raw
    if raw and "://" not in raw:
        return "https://" + raw
    return raw


def _mentioned(data: Mapping[str, Any], account: str) -> tuple[dict[str, str], set[str]]:
    """Who the message's mentions list names: openid -> name, and the openids that mean the bot."""
    names: dict[str, str] = {}
    me: set[str] = set()
    for entry in data.get("mentions") or ():
        if not isinstance(entry, Mapping):
            continue
        openid = str(entry.get("member_openid") or entry.get("id") or "")
        if not openid:
            continue
        names[openid] = str(entry.get("member_nickname") or entry.get("username") or "")
        if entry.get("is_you"):
            me.add(openid)
    return names, me


def _text(content: str, names: Mapping[str, str], me: set[str], account: str, bot_name: str) -> list[Segment]:
    segments: list[Segment] = []
    at = 0
    for found in TAG.finditer(content):
        if found.start() > at:
            segments.append(Segment("text", {"text": content[at : found.start()]}))
        at = found.end()
        target = found[1]
        if target is None:
            segments.append(Segment("face"))
        elif target == "all":
            segments.append(Segment("at", {"id": "all", "name": "全体成员"}))
        elif target in me:
            segments.append(Segment("at", {"id": account, "name": bot_name}))
        else:
            segments.append(Segment("at", {"id": target, "name": names.get(target) or short(target)}))
    if at < len(content):
        segments.append(Segment("text", {"text": content[at:]}))
    return segments


def _attachments(items: Iterable[Any]) -> list[Segment]:
    segments: list[Segment] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("content_type") or "")
        url = url_of(str(item.get("url") or ""))
        if kind.startswith("image"):
            segments.append(Segment("image", {"url": url} if url else {}))
        elif kind == "voice" or kind.startswith("audio"):
            words = str(item.get("asr_refer_text") or "")
            segments.append(Segment("record", {"words": words} if words else {}))
        elif kind.startswith("video"):
            segments.append(Segment("video"))
        else:
            segments.append(Segment("file", {"name": str(item.get("filename") or "")}))
    return segments


def normalize(kind: str, data: Mapping[str, Any], account: str, bot_name: str = "") -> MessageEvent | None:
    """One message event. None for an empty one."""
    author = data.get("author") or {}
    group = kind in GROUP_EVENTS
    if group:
        channel = ChannelRef(PLATFORM, account, "group", str(data["group_openid"]))
        sender = str(author.get("member_openid") or author["id"])
        name = str(author.get("member_nickname") or author.get("username") or "")
    else:
        sender = str(author.get("user_openid") or author["id"])
        channel = ChannelRef(PLATFORM, account, "private", sender)
        name = str(author.get("username") or "")
    names, me = _mentioned(data, account) if group else ({}, set())
    content = str(data.get("content") or "")
    if kind == "GROUP_AT_MESSAGE_CREATE":
        content = content.lstrip()
    segments = _text(content, names, me, account, bot_name)
    segments += _attachments(data.get("attachments") or ())
    if kind == "GROUP_AT_MESSAGE_CREATE":
        segments.insert(0, Segment("at", {"id": account, "name": bot_name or "机器人"}))
        if len(segments) > 1 and segments[1].type == "text":  # "@她 问题", the way QQ shows it
            segments[1] = Segment("text", {"text": " " + str(segments[1].data["text"])})
    if not segments:
        return None
    mentions = {account} if kind == "GROUP_AT_MESSAGE_CREATE" or me else set()
    mentions |= {s.data["id"] for s in segments if s.type == "at" and s.data.get("id") not in (None, "all")}
    shaped = tuple(segments)
    return MessageEvent(
        channel=channel,
        message_id=str(data["id"]),
        sender_id=sender,
        sender_name=name or short(sender),
        segments=shaped,
        text=render_text(shaped),
        timestamp=timestamp_of(data["timestamp"]) if data.get("timestamp") else time.time(),
        mentions=frozenset(mentions),
        from_bot=bool(author.get("bot")),
    )
