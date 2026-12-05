"""表情回应: an emoji stuck on a message instead of (or before) a reply, the way people do in chat apps.

She puts one on the message she is answering with a mark in her reply (「[回应:👍]」, first; alone when she
says nothing else), from a fixed set that every platform can show. The person at the desk puts one on hers
from the same set (nest.api.routes_desk); she sees them in the chat log (「（你贴了 👍）」) and is never woken
by one. For now only in the desk chat (私聊 and 桌面群): a platform's reactions come later
(docs/design/REACTIONS.md in nest-private).

How often she does it is set per companion: 关 / 偶尔 (the default) / 常用.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from nest.storage.db import Database
from nest.storage.settings import SettingsRepo

# Telegram lets a bot use only its own set: these are in it, and every other platform shows them too.
EMOJIS = ("👍", "❤️", "🤣", "🥰", "😱", "😢", "🎉", "🔥", "👀", "🙏", "👌", "🤔", "😭", "👏", "💯", "🤗")
VS16 = "️"
_PLAIN = {e.replace(VS16, ""): e for e in EMOJIS}
REACT_MARK = re.compile(r"[\[【]\s*回应\s*[：:]\s*([^\]】\n]{1,16}?)\s*[\]】]")

LEVELS = ("off", "some", "often")
DEFAULT_LEVEL = "some"
SETTING = "desk_reactions"  # {bot id: "off" | "often"}: how often she puts one on (default: "some")

HINT = {
    "some": (
        "像用聊天软件那样，可以给对方刚才那句贴一个表情：在回复最前面写 [回应:👍]。"
        "对方只回了「好哦」「嗯嗯」「晚安」这类不用接的话，就只写这一个标记、不说话；"
        "对方说了开心、好笑、感动或者辛苦的事，可以贴一个再回话。大概三四条贴一次，别每条都贴。"
    ),
    "often": (
        "你很喜欢给对方的话贴表情，像用聊天软件那样：大多数时候都在回复最前面写一个 [回应:👍]；"
        "不用接话的（「好哦」「嗯嗯」「晚安」）就只写这一个标记、不说话，别的贴了再说。"
    ),
}


def known(emoji: str) -> str | None:
    """One of EMOJIS as written there, or None. A heart without its variation selector is still the heart."""
    return _PLAIN.get(emoji.strip().replace(VS16, ""))


def split_reaction(raw: str) -> tuple[str, str | None]:
    """The reply without its 回应 marks, and the emoji of the first one that is in EMOJIS."""
    found: list[str] = []

    def take(match: re.Match[str]) -> str:
        if (emoji := known(match.group(1))) is not None:
            found.append(emoji)
        return ""

    text = REACT_MARK.sub(take, raw)
    return (text.strip() if text != raw else raw), (found[0] if found else None)


def hint(level: str) -> str:
    """What she is told about 表情回应 in the prompt ("": she puts none)."""
    said = HINT.get(level)
    if said is None:
        return ""
    return f"{said}能贴的表情：{' '.join(EMOJIS)}。聊天记录里「（你贴了 👍）」是你已经贴过的，别再贴一次。"


def reacted(rows: Iterable[dict[str, Any]]) -> str:
    """The 表情回应 on a message as the chat log shows them: 「（你、小明 贴了 👍）（阿月 贴了 🤗）」. Her own
    are 你."""
    by_emoji: dict[str, list[str]] = {}
    for row in rows:
        who = "你" if row.get("from_self") else str(row.get("sender_name") or "有人")
        names = by_emoji.setdefault(str(row["emoji"]), [])
        if who not in names:
            names.append(who)
    return "".join(f"（{'、'.join(names)} 贴了 {emoji}）" for emoji, names in by_emoji.items())


class ReactionSettings:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def level(self, bot_id: str) -> str:
        values = (await SettingsRepo(self.db).all()).get(SETTING) or {}
        level = values.get(bot_id) if isinstance(values, dict) else None
        return level if level in LEVELS else DEFAULT_LEVEL

    async def set_level(self, bot_id: str, level: str) -> None:
        if level not in LEVELS:
            raise ValueError(level)
        repo = SettingsRepo(self.db)
        stored = (await repo.all()).get(SETTING)
        values = dict(stored) if isinstance(stored, dict) else {}
        if level == DEFAULT_LEVEL:
            values.pop(bot_id, None)
        else:
            values[bot_id] = level
        await repo.set_many({SETTING: values})
