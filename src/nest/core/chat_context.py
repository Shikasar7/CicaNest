"""Read the parts of a conversation used in one generation attempt, never a cross-turn cache."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nest.core.prompt import speaker
from nest.core.reactions import reacted
from nest.storage.bots import BotRepo
from nest.storage.messages import MessageStore

QUOTE_CHARS = 30
Row = dict[str, Any]


@dataclass
class ChatContext:
    repo: BotRepo
    store: MessageStore

    async def refresh_batch(self, channel_id: int, pending: list[Row]) -> list[Row]:
        current = await self.store.readable_by_id([r["id"] for r in pending])
        result = []
        for old in pending:
            row = current.get(old["id"])
            if row is None or row["received_at"] != old["received_at"]:
                continue  # removed (SQLite may reuse a deleted ID)
            if old.get("missed"):
                # As in _missed: never quote another account's external message ID.
                row = dict(row, missed=True, channel_id=channel_id, external_id=old["external_id"])
            result.append(row)
        return result

    async def history(self, bot_id: str, channel_id: int, batch: list[Row], limit: int) -> list[Row]:
        """Only heard lines before the batch. Restore her own voice from the recorded decision."""
        rows = await self.store.heard(
            channel_id, limit=limit, before=min((r["sent_at"], r["id"]) for r in batch)
        )
        spoken = [r["external_id"] for r in rows if r["from_self"] and r["text"] == "[语音]"]
        if not spoken:
            return rows
        words = await self.repo.voiced(bot_id, channel_id, spoken)
        return [
            row | {"text": f"（语音）{words[row['external_id']]}"} if row["external_id"] in words else row
            for row in rows
        ]

    async def annotate(
        self, channel_id: int, history: list[Row], batch: list[Row]
    ) -> tuple[list[Row], list[Row]]:
        """Read each original and reaction set once across both parts of the prompt."""
        rows = [*history, *batch]
        originals = await self.store.quoted(channel_id, rows)
        reactions = await self.store.reactions(channel_id, [str(r.get("external_id") or "") for r in rows])
        if not originals and not reactions:
            return history, batch
        quotes = {}
        for key, original in originals.items():
            who = speaker(original) if original["from_self"] else original["sender_name"]
            words = " ".join(str(original["text"] or "").split())[:QUOTE_CHARS]
            quotes[key] = f"{who}：{words}"

        def annotate_row(row: Row) -> Row:
            if quote := quotes.get(row.get("reply_to")):
                row = row | {"quoted": quote}
            if found := reactions.get(row.get("external_id")):
                row = row | {"reacted": reacted(found)}
            return row

        return [annotate_row(r) for r in history], [annotate_row(r) for r in batch]
