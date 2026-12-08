"""Channels and messages: the single writer for everything adapters receive."""

from __future__ import annotations

import json
import time
from typing import Any

from nest.core.events import ChannelInfo, ChannelRef, MessageEvent, ReactionEvent, RecallEvent
from nest.storage.accounts import account_id
from nest.storage.db import Database

MESSAGE_COLUMNS = (
    "id, channel_id, external_id, sender_id, sender_name, from_self, text, segments, mentions, "
    "reply_to, sent_at, received_at, source, recalled_at, hidden_at, edited_at"
)
# 上下文管理 (what the companions read of a chat): a message left out by hand, a desk-chat message taken
# back (gone for good), and what came before the channel's 新话题 are not theirs to read.
HEARD = """hidden_at IS NULL AND NOT (recalled_at IS NOT NULL AND external_id LIKE 'app:%')
    AND id >= coalesce((SELECT topic_from FROM channels WHERE channels.id = messages.channel_id), 0)"""
EDIT_MAX = 4000  # characters a message may have after 改
NOTE_MAX = 2000  # characters of a private chat's note of older talk, written by hand


def grouped_reactions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """表情回应 on one message as shown: one entry per emoji, in the order they were first put there, with
    who put it (`names`, `ids`) and whether the channel's own account is one of them (`self`)."""
    out: dict[str, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: (r["created_at"], r["id"])):
        entry = out.setdefault(
            row["emoji"], {"emoji": row["emoji"], "count": 0, "names": [], "ids": [], "self": False}
        )
        entry["count"] += 1
        entry["names"].append(row["sender_name"])
        entry["ids"].append(row["sender_id"])
        entry["self"] = entry["self"] or bool(row["from_self"])
    return list(out.values())


def message_dict(row) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    data = dict(row)
    data["from_self"] = bool(data["from_self"])
    data["segments"] = json.loads(data["segments"])
    data["mentions"] = json.loads(data["mentions"])
    return data


class MessageStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._channel_ids: dict[str, int] = {}
        # Who each account was and when (identity_switches): self id -> [(at, before, after)], oldest first.
        self._switches: dict[str, list[tuple[float, str, str]]] = {}

    async def load_switches(self) -> None:
        """Read again who each account was when (after nest starts, and after a 人设方案 renames a bot)."""
        rows = await self.db.fetchall(
            "SELECT self_id, at, before, after FROM identity_switches ORDER BY at, id"
        )
        switches: dict[str, list[tuple[float, str, str]]] = {}
        for row in rows:
            switches.setdefault(row["self_id"], []).append((row["at"], row["before"], row["after"]))
        self._switches = switches

    def _row(self, row) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        """A message as a dict; what the account itself said while it was someone else than it is now carries
        `said_as`: that one's name (shown to the model as her, not as 「你」)."""
        data = message_dict(row)
        switches = self._switches.get(data["sender_id"]) if data["from_self"] else None
        if switches:
            sent = data["sent_at"]
            was = switches[0][1]
            for at, _, after in switches:
                if at <= sent:
                    was = after
            if was != switches[-1][2]:
                data["said_as"] = was
        return data

    async def channel_id(self, ref: ChannelRef) -> int:
        cached = self._channel_ids.get(ref.key)
        if cached is not None:
            return cached
        owner = account_id(ref.platform, ref.account)
        async with self.db.transaction() as conn:
            await conn.execute(
                "INSERT OR IGNORE INTO channels (account_id, kind, external_id) VALUES (?, ?, ?)",
                (owner, ref.kind, ref.id),
            )
        row = await self.db.fetchone(
            "SELECT id FROM channels WHERE account_id = ? AND kind = ? AND external_id = ?",
            (owner, ref.kind, ref.id),
        )
        assert row is not None
        self._channel_ids[ref.key] = row["id"]
        return row["id"]

    async def save(self, event: MessageEvent) -> dict[str, Any] | None:
        """Store a message; returns the stored row, or None if already known (e.g. backfill overlap)."""
        channel = await self.channel_id(event.channel)
        segments = json.dumps(
            [{"type": s.type, "data": dict(s.data)} for s in event.segments], ensure_ascii=False
        )
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                f"""INSERT OR IGNORE INTO messages (channel_id, external_id, sender_id, sender_name,
                        from_self, text, segments, mentions, reply_to, sent_at, received_at, source)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING {MESSAGE_COLUMNS}""",
                (
                    channel,
                    event.message_id,
                    event.sender_id,
                    event.sender_name,
                    int(event.from_self),
                    event.text,
                    segments,
                    json.dumps(sorted(event.mentions)),
                    event.reply_to,
                    event.timestamp,
                    time.time(),
                    "backfill" if event.backfilled else "live",
                ),
            )
            row = await cursor.fetchone()
            await cursor.close()
            if row is None:
                return None
            await conn.execute(
                "UPDATE channels SET last_message_at = max(coalesce(last_message_at, 0), ?) WHERE id = ?",
                (event.timestamp, channel),
            )
        return self._row(row)

    async def recall(self, event: RecallEvent) -> dict[str, Any] | None:
        channel = await self.channel_id(event.channel)
        async with self.db.transaction() as conn:
            cursor = await conn.execute(
                # What was said in the desk chat (ids "app:…") is taken back for good: its words go too.
                f"""UPDATE messages SET recalled_at = ?,
                        text = CASE WHEN external_id LIKE 'app:%' THEN '' ELSE text END,
                        segments = CASE WHEN external_id LIKE 'app:%' THEN '[]' ELSE segments END
                    WHERE channel_id = ? AND external_id = ?
                      AND recalled_at IS NULL RETURNING {MESSAGE_COLUMNS}""",
                (event.timestamp, channel, event.message_id),
            )
            row = await cursor.fetchone()
            await cursor.close()
        return self._row(row) if row else None

    async def react(self, event: ReactionEvent) -> dict[str, Any] | None:
        """Put a 表情回应 on a message, or take it off. Returns what the message has now ({channel_id,
        external_id, message_id, reactions}), or None when the message is not stored here or nothing
        changed."""
        channel = await self.channel_id(event.channel)
        message = await self.db.fetchone(
            "SELECT id FROM messages WHERE channel_id = ? AND external_id = ?", (channel, event.message_id)
        )
        if message is None:
            return None
        async with self.db.transaction() as conn:
            if event.added:
                cursor = await conn.execute(
                    """INSERT OR IGNORE INTO reactions (channel_id, external_id, sender_id, sender_name,
                            from_self, emoji, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        channel,
                        event.message_id,
                        event.sender_id,
                        event.sender_name,
                        int(event.from_self),
                        event.emoji,
                        event.timestamp,
                    ),
                )
            else:
                cursor = await conn.execute(
                    """DELETE FROM reactions
                       WHERE channel_id = ? AND external_id = ? AND sender_id = ? AND emoji = ?""",
                    (channel, event.message_id, event.sender_id, event.emoji),
                )
            changed = cursor.rowcount
            await cursor.close()
        if not changed:
            return None
        found = await self.reactions(channel, [event.message_id])
        return {
            "channel_id": channel,
            "external_id": event.message_id,
            "message_id": message["id"],
            "reactions": grouped_reactions(found.get(event.message_id, [])),
        }

    async def reactions(self, channel: int, external_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """The 表情回应 on these messages of a channel, oldest first: external id -> rows."""
        out: dict[str, list[dict[str, Any]]] = {}
        wanted = sorted({e for e in external_ids if e})
        for start in range(0, len(wanted), 500):
            part = wanted[start : start + 500]
            rows = await self.db.fetchall(
                f"""SELECT id, external_id, sender_id, sender_name, from_self, emoji, created_at
                    FROM reactions WHERE channel_id = ? AND external_id IN ({",".join("?" * len(part))})
                    ORDER BY created_at, id""",
                (channel, *part),
            )
            for row in rows:
                out.setdefault(row["external_id"], []).append(dict(row))
        return out

    async def with_reactions(self, channel: int, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """These messages of a channel, each with its 表情回应 (`reactions`: grouped_reactions)."""
        found = await self.reactions(channel, [str(r["external_id"]) for r in rows])
        return [r | {"reactions": grouped_reactions(found.get(r["external_id"], []))} for r in rows]

    async def name_channels(self, infos: list[ChannelInfo]) -> None:
        for info in infos:
            channel = await self.channel_id(info.channel)
            async with self.db.transaction() as conn:
                await conn.execute("UPDATE channels SET name = ? WHERE id = ?", (info.name, channel))

    async def channels(self) -> list[dict[str, Any]]:
        rows = await self.db.fetchall(
            """SELECT c.id, c.account_id, c.kind, c.external_id, c.name, c.last_message_at,
                      (SELECT count(*) FROM messages m WHERE m.channel_id = c.id) AS message_count
               FROM channels c ORDER BY c.last_message_at IS NULL, c.last_message_at DESC, c.id"""
        )
        return [dict(row) for row in rows]

    async def traffic(self, since: float) -> list[dict[str, Any]]:
        """Who got what since then, every account's chats together (nest.core.deaf); no message content."""
        rows = await self.db.fetchall(
            """SELECT c.account_id, c.kind, c.external_id, c.name,
                      m.sender_id, m.from_self, m.source, m.sent_at
               FROM channels c JOIN messages m ON m.channel_id = c.id
               WHERE m.sent_at >= ?""",
            (since,),
        )
        return [dict(row) for row in rows]

    async def recent(
        self, channel: int, *, limit: int = 50, before: int | None = None
    ) -> list[dict[str, Any]]:
        """Newest `limit` messages of a channel (optionally older than message id `before`), oldest first."""
        rows = await self.db.fetchall(
            f"""SELECT {MESSAGE_COLUMNS} FROM messages
                WHERE channel_id = ? AND (? IS NULL OR id < ?)
                ORDER BY sent_at DESC, id DESC LIMIT ?""",
            (channel, before, before, limit),
        )
        return [self._row(row) for row in reversed(rows)]

    async def heard(
        self, channel: int, *, limit: int = 50, before: int | None = None
    ) -> list[dict[str, Any]]:
        """What the companions read of a channel: like `recent`, without what 上下文管理 leaves out (hidden by
        hand, before the 新话题, taken back in the desk chat)."""
        rows = await self.db.fetchall(
            f"""SELECT {MESSAGE_COLUMNS} FROM messages
                WHERE channel_id = ? AND (? IS NULL OR id < ?) AND {HEARD}
                ORDER BY sent_at DESC, id DESC LIMIT ?""",
            (channel, before, before, limit),
        )
        return [self._row(row) for row in reversed(rows)]

    async def after(
        self, channel: int, message_id: int, *, limit: int = 50, heard: bool = False
    ) -> list[dict[str, Any]]:
        """Messages stored after message id `message_id` in a channel, oldest first; with `heard`, only what
        the companions read (see `heard`)."""
        rows = await self.db.fetchall(
            f"""SELECT {MESSAGE_COLUMNS} FROM messages WHERE channel_id = ? AND id > ?
                {f"AND {HEARD}" if heard else ""} ORDER BY id LIMIT ?""",
            (channel, message_id, limit),
        )
        return [self._row(row) for row in rows]

    async def copies(self, message_id: int) -> list[dict[str, Any]]:
        """A message as every one of our accounts in that place stored it (one QQ group seen by three bots,
        a desk group's members): the one asked for first. A private chat is one account's own. Empty when
        there is no such message."""
        row = await self.message(message_id)
        if row is None:
            return []
        rows = await self.db.fetchall(
            f"""SELECT {", ".join(f"m.{name.strip()}" for name in MESSAGE_COLUMNS.split(","))}
                FROM messages m JOIN channels c ON c.id = m.channel_id
                JOIN channels here ON here.id = ?
                WHERE m.external_id = ? AND m.id != ? AND here.kind != 'private'
                  AND c.kind = here.kind AND c.external_id = here.external_id
                  AND substr(c.account_id, 1, instr(c.account_id, ':'))
                      = substr(here.account_id, 1, instr(here.account_id, ':'))""",
            (row["channel_id"], row["external_id"], message_id),
        )
        return [row, *(self._row(r) for r in rows)]

    async def set_hidden(self, message_id: int, hidden: bool) -> list[dict[str, Any]]:
        """不让她们看到 (or show it to them again): every copy of the message. Returns the copies as they are
        now."""
        copies = await self.copies(message_id)
        if copies:
            ids = [row["id"] for row in copies]
            async with self.db.transaction() as conn:
                await conn.execute(
                    f"UPDATE messages SET hidden_at = ? WHERE id IN ({','.join('?' * len(ids))})",
                    (time.time() if hidden else None, *ids),
                )
        return [row for row in [await self.message(row["id"]) for row in copies] if row]

    async def edit(self, message_id: int, text: str) -> list[dict[str, Any]]:
        """改: new words for a message, in every copy of it. Pictures, stickers and the like it carried stay;
        its words become `text`. Returns the copies as they are now."""
        copies = await self.copies(message_id)
        now = time.time()
        async with self.db.transaction() as conn:
            for row in copies:
                kept = [s for s in row["segments"] if s.get("type") != "text"]
                segments = ([{"type": "text", "data": {"text": text}}] if text else []) + kept
                await conn.execute(
                    "UPDATE messages SET text = ?, segments = ?, edited_at = ? WHERE id = ?",
                    (text, json.dumps(segments, ensure_ascii=False), now, row["id"]),
                )
        return [row for row in [await self.message(row["id"]) for row in copies] if row]

    async def topic_from(self, channel: int) -> int | None:
        row = await self.db.fetchone("SELECT topic_from FROM channels WHERE id = ?", (channel,))
        return row["topic_from"] if row else None

    async def start_topic(self, message_id: int | None, channels: list[int]) -> None:
        """新话题: in each of `channels` (one place as our accounts see it), the companions read from this
        message on (its copy there, or the first message after it); None reads all of it again. Setting one
        clears a private chat's note of older talk, which would carry the old topic on."""
        anchor = await self.message(message_id) if message_id is not None else None
        async with self.db.transaction() as conn:
            for channel in channels:
                start = None
                if anchor is not None:
                    cursor = await conn.execute(
                        """SELECT coalesce(
                               (SELECT id FROM messages
                                WHERE channel_id = ? AND (external_id = ? OR sent_at >= ?)
                                ORDER BY external_id = ? DESC, sent_at, id LIMIT 1),
                               -- Nothing from then on here yet: whatever comes next starts it.
                               (SELECT coalesce(max(id), 0) + 1 FROM messages))""",
                        (channel, anchor["external_id"], anchor["sent_at"], anchor["external_id"]),
                    )
                    found = await cursor.fetchone()
                    await cursor.close()
                    start = found[0]
                await conn.execute("UPDATE channels SET topic_from = ? WHERE id = ?", (start, channel))
                await conn.execute("DELETE FROM channel_memories WHERE channel_id = ?", (channel,))

    async def memory(self, channel: int) -> tuple[str, int]:
        """(summary of a private chat's older talk, the last message id in it)."""
        row = await self.db.fetchone(
            "SELECT summary, upto_id FROM channel_memories WHERE channel_id = ?", (channel,)
        )
        return (row["summary"], row["upto_id"]) if row else ("", 0)

    async def remember(self, channel: int, summary: str, upto_id: int) -> None:
        async with self.db.transaction() as conn:
            await conn.execute(
                """INSERT INTO channel_memories (channel_id, summary, upto_id, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT (channel_id) DO UPDATE SET summary = excluded.summary,
                       upto_id = excluded.upto_id, updated_at = excluded.updated_at""",
                (channel, summary, upto_id, time.time()),
            )

    async def search(
        self, channel: int, *, words: list[str], links: bool, before: int, limit: int = 30
    ) -> list[dict[str, Any]]:
        """答题's look through the chat log: the newest `limit` messages of a channel older than message id
        `before` that contain one of `words` (in the text or in a shared card) or, with `links`, carry a
        link or a card; oldest first. Recalled messages, and those hidden by hand (上下文管理), are left
        out."""
        found: dict[int, dict[str, Any]] = {}
        likes = [f"%{_escape_like(word)}%" for word in words if word.strip()]
        if likes:
            matches = " OR ".join("text LIKE ? ESCAPE '\\' OR segments LIKE ? ESCAPE '\\'" for _ in likes)
            rows = await self.db.fetchall(
                f"""SELECT {MESSAGE_COLUMNS} FROM messages
                    WHERE channel_id = ? AND id < ? AND recalled_at IS NULL AND hidden_at IS NULL
                      AND ({matches})
                    ORDER BY sent_at DESC, id DESC LIMIT ?""",
                (channel, before, *[like for like in likes for _ in (0, 1)], limit),
            )
            found.update((row["id"], self._row(row)) for row in rows)
        if links:
            rows = await self.db.fetchall(
                f"""SELECT {MESSAGE_COLUMNS} FROM messages
                    WHERE channel_id = ? AND id < ? AND recalled_at IS NULL AND hidden_at IS NULL
                      AND (text LIKE '%http%' OR segments LIKE '%"type": "json"%'
                           OR segments LIKE '%"type": "share"%')
                    ORDER BY sent_at DESC, id DESC LIMIT ?""",
                (channel, before, limit),
            )
            found.update((row["id"], self._row(row)) for row in rows)
        newest = sorted(found.values(), key=lambda row: (row["sent_at"], row["id"]))[-limit:]
        return newest

    async def find(self, channel: int, words: list[str], *, limit: int = 50) -> list[dict[str, Any]]:
        """Looking through a chat: the newest messages of a channel whose text has every one of `words`,
        newest first. Recalled ones are left out."""
        likes = [f"%{_escape_like(word)}%" for word in words if word.strip()]
        if not likes:
            return []
        matches = " AND ".join("text LIKE ? ESCAPE '\\'" for _ in likes)
        rows = await self.db.fetchall(
            f"""SELECT {MESSAGE_COLUMNS} FROM messages
                WHERE channel_id = ? AND recalled_at IS NULL AND {matches}
                ORDER BY sent_at DESC, id DESC LIMIT ?""",
            (channel, *likes, limit),
        )
        return [self._row(row) for row in rows]

    async def message(self, message_id: int) -> dict[str, Any] | None:
        row = await self.db.fetchone(f"SELECT {MESSAGE_COLUMNS} FROM messages WHERE id = ?", (message_id,))
        return self._row(row) if row else None

    async def by_external_id(self, channel: int, external_id: str) -> dict[str, Any] | None:
        row = await self.db.fetchone(
            f"SELECT {MESSAGE_COLUMNS} FROM messages WHERE channel_id = ? AND external_id = ?",
            (channel, external_id),
        )
        return self._row(row) if row else None

    async def from_members(
        self, channel: int, *, since: float, exclude: set[str], limit: int
    ) -> list[dict[str, Any]]:
        """The newest `limit` messages people (not our accounts) sent in a channel after `since`, oldest
        first."""
        marks = ",".join("?" * len(exclude)) or "SELECT NULL WHERE 0"  # NOT IN (NULL) matches nothing
        rows = await self.db.fetchall(
            f"""SELECT {MESSAGE_COLUMNS} FROM messages
                WHERE channel_id = ? AND sent_at > ? AND from_self = 0 AND sender_id NOT IN ({marks})
                ORDER BY sent_at DESC, id DESC LIMIT ?""",
            (channel, since, *sorted(exclude), limit),
        )
        return [self._row(row) for row in reversed(rows)]

    async def since(self, channel: int, since: float, *, limit: int) -> list[dict[str, Any]]:
        """The first `limit` messages of a channel sent after `since`, everyone's (ours too), oldest first."""
        rows = await self.db.fetchall(
            f"""SELECT {MESSAGE_COLUMNS} FROM messages WHERE channel_id = ? AND sent_at > ?
                ORDER BY sent_at, id LIMIT ?""",
            (channel, since, limit),
        )
        return [self._row(row) for row in rows]

    async def count_from_members(self, channel: int, *, since: float, exclude: set[str]) -> int:
        marks = ",".join("?" * len(exclude)) or "SELECT NULL WHERE 0"  # NOT IN (NULL) matches nothing
        row = await self.db.fetchone(
            f"""SELECT count(*) FROM messages
                WHERE channel_id = ? AND sent_at > ? AND from_self = 0 AND sender_id NOT IN ({marks})""",
            (channel, since, *sorted(exclude)),
        )
        return int(row[0]) if row else 0

    async def mentions_in_group(
        self, platform: str, group_id: str, uin: str, after: float, before: float
    ) -> list[dict[str, Any]]:
        """Messages of one group that @ `uin`, oldest first, as every one of our accounts stored them: one
        that was offline can see here what the others received."""
        columns = ", ".join(f"m.{name.strip()}" for name in MESSAGE_COLUMNS.split(","))
        rows = await self.db.fetchall(
            f"""SELECT {columns} FROM messages m JOIN channels c ON c.id = m.channel_id
                WHERE c.kind = 'group' AND c.external_id = ? AND c.account_id LIKE ?
                  AND m.sent_at > ? AND m.sent_at < ? AND m.recalled_at IS NULL
                  AND EXISTS (SELECT 1 FROM json_each(m.mentions) WHERE value = ?)
                ORDER BY m.sent_at, m.id""",
            (group_id, f"{platform}:%", after, before, uin),
        )
        return [self._row(row) for row in rows]

    async def backfill_targets(self, platform: str, account: str) -> list[tuple[ChannelRef, float]]:
        """Channels with stored messages, and the newest stored message time of each."""
        rows = await self.db.fetchall(
            """SELECT kind, external_id, last_message_at FROM channels
               WHERE account_id = ? AND last_message_at IS NOT NULL""",
            (account_id(platform, account),),
        )
        return [
            (ChannelRef(platform, account, row["kind"], row["external_id"]), row["last_message_at"])
            for row in rows
        ]

    async def purge(self, older_than: float) -> int:
        async with self.db.transaction() as conn:
            cursor = await conn.execute("DELETE FROM messages WHERE received_at < ?", (older_than,))
            deleted = cursor.rowcount
            await cursor.close()
            if deleted:  # 表情回应 go with their message
                await conn.execute(
                    """DELETE FROM reactions WHERE NOT EXISTS (SELECT 1 FROM messages m
                           WHERE m.channel_id = reactions.channel_id
                             AND m.external_id = reactions.external_id)"""
                )
        return deleted


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
