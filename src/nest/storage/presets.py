"""聊天预设 (table from 050, nest.core.presets): the presets, and which companion uses which (bots)."""

from __future__ import annotations

import json
import time
from typing import Any

from nest.core.presets import ChatPreset, PresetItem
from nest.storage.bots import InUse, NameTaken
from nest.storage.db import Database


def _items(raw: str) -> tuple[PresetItem, ...]:
    out = []
    for item in json.loads(raw):
        item["triggers"] = tuple(item.get("triggers") or ())
        out.append(PresetItem(**item))
    return tuple(out)


def _dump(items: list[PresetItem] | tuple[PresetItem, ...]) -> str:
    return json.dumps([item.view() for item in items], ensure_ascii=False)


class ChatPresetRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def presets(self) -> dict[int, ChatPreset]:
        rows = await self.db.fetchall("SELECT id, name, items, notes FROM chat_presets")
        return {
            r["id"]: ChatPreset(r["id"], r["name"], _items(r["items"]), tuple(json.loads(r["notes"])))
            for r in rows
        }

    async def get(self, preset_id: int) -> ChatPreset | None:
        return (await self.presets()).get(preset_id)

    async def uses(self) -> dict[int, list[dict[str, str]]]:
        """Preset id -> the companions using it."""
        rows = await self.db.fetchall(
            "SELECT id, name, chat_preset_id FROM bots"
            " WHERE deleted_at IS NULL AND chat_preset_id IS NOT NULL"
        )
        out: dict[int, list[dict[str, str]]] = {}
        for r in rows:
            out.setdefault(r["chat_preset_id"], []).append({"bot_id": r["id"], "bot": r["name"]})
        return out

    async def views(self) -> list[dict[str, Any]]:
        """Every preset, oldest first, with its items and who uses it."""
        rows = await self.db.fetchall(
            "SELECT id, name, items, notes, created_at, updated_at FROM chat_presets ORDER BY created_at, id"
        )
        uses = await self.uses()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "items": json.loads(r["items"]),
                "notes": json.loads(r["notes"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "used_by": uses.get(r["id"], []),
            }
            for r in rows
        ]

    async def free_name(self, name: str) -> str:
        """`name`, or 「name (2)」… when it is taken."""
        taken = {r["name"] for r in await self.db.fetchall("SELECT name FROM chat_presets")}
        n, candidate = 2, name
        while candidate in taken:
            candidate = f"{name} ({n})"
            n += 1
        return candidate

    async def create(self, name: str, items: list[PresetItem], notes: list[str]) -> int:
        now = time.time()
        async with self.db.transaction() as conn:
            if await (await conn.execute("SELECT 1 FROM chat_presets WHERE name = ?", (name,))).fetchone():
                raise NameTaken(name)
            cursor = await conn.execute(
                "INSERT INTO chat_presets (name, items, notes, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (name, _dump(items), json.dumps(notes, ensure_ascii=False), now, now),
            )
            preset_id = int(cursor.lastrowid or 0)
            await cursor.close()
        return preset_id

    async def update(
        self, preset_id: int, *, name: str | None = None, items: list[PresetItem] | None = None
    ) -> bool:
        async with self.db.transaction() as conn:
            if (
                name is not None
                and await (
                    await conn.execute(
                        "SELECT 1 FROM chat_presets WHERE name = ? AND id != ?", (name, preset_id)
                    )
                ).fetchone()
            ):
                raise NameTaken(name)
            cursor = await conn.execute(
                "UPDATE chat_presets SET name = coalesce(?, name), items = coalesce(?, items),"
                " updated_at = ? WHERE id = ?",
                (name, _dump(items) if items is not None else None, time.time(), preset_id),
            )
            return cursor.rowcount > 0

    async def delete(self, preset_id: int) -> bool:
        """InUse while a companion uses it."""
        users = (await self.uses()).get(preset_id, [])
        if users:
            raise InUse([u["bot"] for u in users])
        async with self.db.transaction() as conn:
            cursor = await conn.execute("DELETE FROM chat_presets WHERE id = ?", (preset_id,))
            return cursor.rowcount > 0
