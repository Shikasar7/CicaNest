"""在 app 里画桌宠: a companion's desktop pet, drawn by nest (docs: nest-private PET-ART.md).

A set (一套) is five pose sheets drawn with the 画法 chosen for 桌宠 on the 画图 page (`PainterHub`, use
"pet"), each one picture with a grid of little figures of her. nest cuts them into frames (nest.core.pet_cut)
and puts the frames together into a sprite pack: the draft. 「放到桌面上」 copies the draft; that copy is what
the desktop app gets, listed beside the plugins' pets (`GET /api/pet-plugins`, as the plugin `nest.pet-<id>`
for her alone), so drawing again does not change her there until the next 「放到桌面上」.

Sheet 1 comes first and sets her look: once you say 「就这样」, sheets 2–5 are drawn with it as their first
reference picture (a 画法 that takes one picture only takes that one), her avatar (or a full-body picture
given for this set) second. Any sheet may be one of your own instead (drawn elsewhere by the same rules, which
「复制规则」 gives you); a transparent picture is cut by its opacity.

A sheet that could not be drawn stops the rest of its set (paused), so a used-up quota is not hit again and
again. nest restarting marks what was being drawn as not finished.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import io
import json
import logging
import shutil
import time
import zipfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from nest import __version__
from nest.core import pet_cut
from nest.core.broadcast import Broadcaster
from nest.llm.base import ProviderError
from nest.llm.runtime import ProviderUnavailable
from nest.storage.bots import BotConfig
from nest.storage.db import Database

log = logging.getLogger(__name__)

USE = "pet"  # the PainterHub use
SHAPE = "landscape"
REF = "参考站姿：和第一张第一格一样，自然站着，双手放在身前，面朝前（只用来对大小）"


@dataclass(frozen=True)
class Sheet:
    position: int
    title: str
    rows: int
    cols: int
    cells: tuple[tuple[str, str], ...]  # (action, what she does); action "-": the reference, cut but not used

    @property
    def walk_cells(self) -> set[int]:
        return {n for n, (action, _) in enumerate(self.cells) if action == "walk"}


def _walk(step: int, pose: str) -> tuple[str, str]:
    return ("walk", f"侧身朝右走路，一个完整走路循环的第 {step}/8 帧：{pose}")


SHEETS: tuple[Sheet, ...] = (
    Sheet(
        1,
        "站着",
        3,
        4,
        (
            ("idle", "自然站着，双手放在身前，面朝前，微微笑"),
            ("blink", "同样的站姿，眼睛半闭"),
            ("blink", "同样的站姿，眼睛闭上"),
            ("smile", "歪着头笑"),
            ("talk", "说话，嘴巴张开，一只手在胸前比划"),
            ("talk", "说话，嘴巴半张，手放下"),
            ("think", "一只手托着下巴，眼睛看向上方"),
            ("think", "双手抱在胸前，歪头想事情"),
            ("happy", "双手举起来，开心地笑"),
            ("happy", "开心地蹦起来，脚离开地面一点"),
            ("wave", "举起右手挥手，手在头的左边"),
            ("wave", "举起右手挥手，手在头的右边"),
        ),
    ),
    Sheet(
        2,
        "走路",
        3,
        4,
        (
            ("-", REF),
            _walk(1, "右脚向前迈出，脚跟着地"),
            _walk(2, "重心落到右脚，身体稍低"),
            _walk(3, "左脚从后面经过右脚"),
            _walk(4, "左脚抬起向前，身体稍高"),
            _walk(5, "左脚向前迈出，脚跟着地"),
            _walk(6, "重心落到左脚，身体稍低"),
            _walk(7, "右脚从后面经过左脚"),
            _walk(8, "右脚抬起向前，身体稍高"),
            ("greet", "面朝前，举起一只手打招呼"),
            ("greet", "面朝前，举着的手挥向左边，笑"),
            ("greet", "面朝前，举着的手挥向右边，笑"),
        ),
    ),
    Sheet(
        3,
        "坐和睡",
        2,
        4,
        (
            ("-", REF),
            ("sit", "坐在地上，双腿向前伸，双手放在身旁"),
            ("yawn", "坐在地上打哈欠，一只手捂着嘴"),
            ("sleep", "坐在地上打瞌睡，眼睛闭上，头微微低下"),
            ("sleep", "坐在地上打瞌睡，头点得更低"),
            ("wake", "坐在地上揉眼睛，刚睡醒"),
            ("stretch", "站着伸懒腰，双手举过头顶"),
            ("lifted", "像被人拎着后衣领那样悬在空中，双腿垂下，一脸不情愿（只画她自己，不画拎她的手）"),
        ),
    ),
    Sheet(
        4,
        "小脾气",
        3,
        4,
        (
            ("-", REF),
            ("shy", "害羞，双手捧着红红的脸"),
            ("shy", "害羞，低头，手指绞在一起"),
            ("pout", "双手抱在胸前，鼓起脸颊"),
            ("pout", "抱着手，把头扭向一边"),
            ("pout", "转过身背对着前方"),
            ("pout", "背对着，偷偷回头看"),
            ("peek", "从左边探出半个身子偷看"),
            ("peek", "探出身子，眼睛眨了一下"),
            ("peek", "探出身子，有点心虚地笑"),
            ("peek", "缩回去一点，只露出头"),
            ("surprised", "吓了一跳，双手举起，眼睛瞪圆"),
        ),
    ),
    Sheet(
        5,
        "干活和互动",
        3,
        4,
        (
            ("-", REF),
            ("headpat", "踮起脚，伸手往前上方做摸头的动作"),
            ("headpat", "伸着手，温柔地笑"),
            ("patted", "像被摸头一样眯着眼睛很享受（不画摸她的手）"),
            ("patted", "像被摸头一样头微微低下（不画摸她的手）"),
            ("patted", "像被摸头一样脸红红地笑（不画摸她的手）"),
            ("work", "抱着笔记本电脑认真敲字"),
            ("work", "抱着笔记本电脑，看着屏幕想事情"),
            ("raise", "举起一只手，像要提问"),
            ("raise", "举着手，踮脚，有点着急"),
            ("sad", "低着头，肩膀垂下来"),
            ("sad", "低着头，眼角有一点泪"),
        ),
    ),
)
BY_POSITION = {s.position: s for s in SHEETS}
RENDERINGS: dict[str, tuple[str, str]] = {
    "pixel": ("像素", "画风：Q 版二到三头身，像素游戏角色的样子，轮廓清楚，颜色少而分明。"),
    "smooth": ("手绘", "画风：Q 版二到三头身，线条干净，平涂上色，轮廓清楚。"),
}
RULES = (
    "纯浅灰色背景（#EEEEEE），整张图只有这一种底色；没有地面、阴影、格子线、边框、文字、编号、水印。"
    "每个小人从头顶到脚底完整地画在自己那一格里，四周留出空白，小人之间互不相连、不重叠。"
    "所有小人一样大、同一个比例、同一套衣服和发型；除了写明侧身或转身的，都面朝前方。"
    "不要画「Zzz」、星星、汗滴、爱心、音符这类符号。"
    "画面里只有这个角色：不画别人，也不画别人的手（被拎起来、被摸头的那几格也不画）。"
)
LIKENESS_FIRST = "照参考图里的角色画：发型、发色、眼睛、服装、配饰都一致。"
LIKENESS_REST = (
    "第一张参考图是已经定好的第一张姿势表：角色的样子、大小、比例、配色、画法都照它。"
    "第二张参考图是这个角色本人，长相照它。"
)
LABEL_MAX = 20
EXTRA_MAX = 200
ARTS_MAX = 5  # sets per companion (each one a skin of hers)
PICTURE_MAX = 8 * 1024**2
FILES = {".png", ".json"}
UNLIKE = "这张里的她和第一张不太像（身形或颜色差得多）"
PLUGIN_PREFIX = "nest.pet-"


class ArtError(Exception):
    """Why that cannot be done, in one Chinese sentence."""


def prompt_of(sheet: Sheet, rendering: str, extra: str) -> str:
    """What the 画法 is told for one sheet (also what 「复制规则」 gives you)."""
    count = len(sheet.cells)
    listed = "\n".join(f"第 {n + 1} 格：{hint}" for n, (_, hint) in enumerate(sheet.cells))
    parts = [
        f"画一张姿势表：同一个角色的 {count} 个全身小人，排成 {sheet.rows} 行 {sheet.cols} 列，每格一个，"
        f"从左到右、从上到下依次是：\n{listed}",
        RULES,
        RENDERINGS.get(rendering, RENDERINGS["pixel"])[1],
        LIKENESS_FIRST if sheet.position == 1 else LIKENESS_REST,
    ]
    if extra:
        parts.append(f"另外：{extra}")
    return "\n".join(parts)


def _png(data: bytes) -> bytes:
    """The picture as PNG (transparency kept); ArtError when it is not a picture."""
    if len(data) > PICTURE_MAX:
        raise ArtError("图片太大了，8 MB 以内")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if image.width < 64 or image.height < 64:
                raise ArtError("图片太小了")
            if image.width * image.height > 40_000_000:
                raise ArtError("图片太大了")
            keep = image.convert("RGBA") if image.mode in ("RGBA", "LA", "PA", "P") else image.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ArtError("认不出这张图：传 PNG、JPG 或 WebP") from None
    return pet_cut.png(keep)


class PetArtKeeper:
    """`avatar(bot_id)`: the picture she shows, to draw her from (None: she has none)."""

    def __init__(
        self,
        db: Database,
        painter: Any,
        avatar: Callable[[str], Awaitable[bytes | None]],
        broadcaster: Broadcaster,
        bots: Callable[[], Mapping[str, BotConfig]],
        folder: Path,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.db = db
        self.painter = painter
        self._avatar = avatar
        self.broadcaster = broadcaster
        self.bots = bots
        self.folder = folder
        self._clock = clock
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()  # one change of the drafts at a time
        self._drawn: dict[str, int] = {}  # day -> sheets drawn (since nest started)

    async def start(self) -> None:
        async with self.db.transaction() as conn:
            await conn.execute(
                """UPDATE pet_art_sheets SET state = 'failed', error = 'nest 重启了，这张没画完'
                   WHERE state IN ('queued', 'drawing', 'cutting')"""
            )
        self._worker = asyncio.create_task(self._work(), name="pet-art")

    async def stop(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker
            self._worker = None

    # -- places -------------------------------------------------------------------------------------------

    def home(self, art_id: int) -> Path:
        return self.folder / str(art_id)

    def _changed(self, bot_id: str, art_id: int | None = None) -> None:
        self.broadcaster.publish("pet_art", {"bot_id": bot_id, "art_id": art_id})

    def _today(self) -> str:
        return dt.datetime.fromtimestamp(self._clock()).astimezone().strftime("%Y-%m-%d")

    def drawn_today(self) -> int:
        return self._drawn.get(self._today(), 0)

    def painting(self) -> dict[str, Any]:
        """The 画法 for 桌宠 now: whether it can draw, and from her picture."""
        chosen = self.painter.choice(USE)
        status = self.painter.status(chosen)
        return {
            "painter": chosen,
            "label": self.painter.label(chosen),
            "ready": status.ready,
            "why": status.why,
            "references": status.references,
            "waiting": self.painter.waiting + self._queue.qsize(),
        }

    # -- reading ------------------------------------------------------------------------------------------

    async def arts(self, bot_id: str) -> list[dict[str, Any]]:
        rows = await self.db.fetchall("SELECT id FROM pet_art WHERE bot_id = ? ORDER BY id", (bot_id,))
        return [await self.art(r["id"]) for r in rows]

    async def art(self, art_id: int) -> dict[str, Any]:
        row = await self.db.fetchone("SELECT * FROM pet_art WHERE id = ?", (art_id,))
        if row is None:
            raise ArtError("没有这套桌宠")
        art = dict(row)
        art["has_ref"] = bool(art["has_ref"])
        stored = {
            r["position"]: dict(r)
            for r in await self.db.fetchall("SELECT * FROM pet_art_sheets WHERE art_id = ?", (art_id,))
        }
        sheets = []
        for sheet in SHEETS:
            found = stored.get(sheet.position, {})
            painter = str(found.get("painter") or "")
            sheets.append(
                {
                    "position": sheet.position,
                    "title": sheet.title,
                    "rows": sheet.rows,
                    "cols": sheet.cols,
                    "cells": [{"action": a, "hint": h} for a, h in sheet.cells],
                    "state": found.get("state", "empty"),
                    "source": found.get("source", ""),
                    "painter": painter,
                    "painter_label": self.painter.label(painter) if painter else "",
                    "note": found.get("note", ""),
                    "approved": bool(found.get("approved")),
                    "locked": bool(found.get("locked")),
                    "error": found.get("error", ""),
                    "checks": json.loads(found.get("checks") or "[]"),
                    "dropped": json.loads(found.get("dropped") or "[]"),
                    "has_picture": (self.home(art_id) / "sheets" / f"{sheet.position}.png").is_file(),
                    "updated_at": found.get("updated_at"),
                }
            )
        art["sheets"] = sheets
        frames = await asyncio.to_thread(self._read_json, self.draft(art) / "frames.json")
        art["actions"] = frames if isinstance(frames, dict) else {}
        art["ready"] = "idle" in art["actions"]
        return art

    @staticmethod
    def _read_json(path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    async def overview(self) -> dict[str, Any]:
        """Every companion with her sets, for the 桌宠 tab."""
        rows = await self.db.fetchall(
            "SELECT bot_id, count(*) AS n, max(live_rev) AS live FROM pet_art GROUP BY bot_id"
        )
        counts = {r["bot_id"]: (r["n"], bool(r["live"])) for r in rows}
        bots = []
        for bot_id, bot in self.bots().items():
            n, live = counts.get(bot_id, (0, False))
            bots.append(
                {
                    "bot_id": bot_id,
                    "name": bot.name,
                    "arts": n,
                    "live": live,
                    "has_avatar": await self._avatar(bot_id) is not None,
                }
            )
        return {"bots": bots, "painting": self.painting(), "drawn_today": self.drawn_today()}

    # The draft and the copy on the desktop are each a folder per version (drafts/<draft_rev>,
    # lives/<live_rev>): a new one is written beside the old, which goes when it can (Windows will not swap a
    # folder that is being read).

    def draft(self, art: Mapping[str, Any]) -> Path:
        return self.home(art["id"]) / "drafts" / str(art["draft_rev"])

    def live(self, art: Mapping[str, Any]) -> Path:
        return self.home(art["id"]) / "lives" / str(art["live_rev"])

    @staticmethod
    def _tidy(folder: Path, keep: str) -> None:
        """The other versions in `folder`, as far as they can go now."""
        for entry in folder.iterdir() if folder.is_dir() else ():
            if entry.name != keep:
                shutil.rmtree(entry, ignore_errors=True)

    async def file(self, art_id: int, relative: str) -> Path:
        """A picture of the set for the console: sheets/<n>.png, ref.png, draft/<action>.png, draft/pet.json,
        draft/preview.png. ArtError for anything else."""
        parts = relative.split("/")
        allowed = (
            len(parts) == 2 and parts[0] in ("sheets", "draft") and Path(parts[1]).suffix in FILES
        ) or relative == "ref.png"
        if not allowed or any(p in ("", ".", "..") or "\\" in p for p in parts):
            raise ArtError("没有这个文件")
        row = await self.db.fetchone("SELECT id, draft_rev FROM pet_art WHERE id = ?", (art_id,))
        if row is None:
            raise ArtError("没有这套桌宠")
        path = self.draft(row) / parts[1] if parts[0] == "draft" else self.home(art_id).joinpath(*parts)
        if not path.is_file():
            raise ArtError("没有这个文件")
        return path

    # -- editing ------------------------------------------------------------------------------------------

    async def create(self, bot_id: str, rendering: str, label: str = "", extra: str = "") -> dict[str, Any]:
        if bot_id not in self.bots():
            raise ArtError("没有这个伙伴")
        if rendering not in RENDERINGS:
            raise ArtError("没有这种画风")
        count = await self.db.fetchone("SELECT count(*) AS n FROM pet_art WHERE bot_id = ?", (bot_id,))
        if count is not None and count["n"] >= ARTS_MAX:
            raise ArtError(f"一个伙伴最多 {ARTS_MAX} 套桌宠，先删一套")
        label = " ".join(label.split())[:LABEL_MAX] or f"画的 · {RENDERINGS[rendering][0]}"
        now = self._clock()
        async with self._lock, self.db.transaction() as conn:
            cursor = await conn.execute(
                """INSERT INTO pet_art (bot_id, label, rendering, extra, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (bot_id, label, rendering, extra.strip()[:EXTRA_MAX], now, now),
            )
            art_id = int(cursor.lastrowid or 0)
            await conn.executemany(
                "INSERT INTO pet_art_sheets (art_id, position, updated_at) VALUES (?, ?, ?)",
                [(art_id, s.position, now) for s in SHEETS],
            )
        self._changed(bot_id, art_id)
        return await self.art(art_id)

    async def update(
        self, art_id: int, *, label: str | None = None, extra: str | None = None
    ) -> dict[str, Any]:
        art = await self.art(art_id)
        columns: dict[str, Any] = {}
        if label is not None:
            if not label.strip():
                raise ArtError("起个名字吧")
            columns["label"] = " ".join(label.split())[:LABEL_MAX]
        if extra is not None:
            columns["extra"] = extra.strip()[:EXTRA_MAX]
        if columns:
            sets = ", ".join(f"{c} = ?" for c in columns)
            async with self.db.transaction() as conn:
                await conn.execute(
                    f"UPDATE pet_art SET {sets}, updated_at = ? WHERE id = ?",
                    (*columns.values(), self._clock(), art_id),
                )
            if "label" in columns and art["live_rev"]:
                self.broadcaster.publish("plugins", {})
        self._changed(art["bot_id"], art_id)
        return await self.art(art_id)

    async def delete(self, art_id: int) -> None:
        art = await self.art(art_id)
        if any(s["state"] in ("queued", "drawing", "cutting") for s in art["sheets"]):
            raise ArtError("这一套正在画，画完再删")
        async with self._lock:
            async with self.db.transaction() as conn:
                await conn.execute("DELETE FROM pet_art WHERE id = ?", (art_id,))
            await asyncio.to_thread(shutil.rmtree, self.home(art_id), True)
        if art["live_rev"]:
            self.broadcaster.publish("plugins", {})
        self._changed(art["bot_id"], art_id)

    async def set_ref(self, art_id: int, data: bytes | None) -> dict[str, Any]:
        """A full-body picture of hers to draw this set from (None: back to her avatar)."""
        art = await self.art(art_id)
        path = self.home(art_id) / "ref.png"
        if data is None:
            with contextlib.suppress(OSError):
                await asyncio.to_thread(path.unlink)
        else:
            picture = await asyncio.to_thread(_png, data)
            await asyncio.to_thread(self._write, path, picture)
        async with self.db.transaction() as conn:
            await conn.execute("UPDATE pet_art SET has_ref = ? WHERE id = ?", (int(data is not None), art_id))
        self._changed(art["bot_id"], art_id)
        return await self.art(art_id)

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".part")
        temp.write_bytes(data)
        temp.replace(path)

    async def _sheet(self, art_id: int, position: int) -> dict[str, Any]:
        if position not in BY_POSITION:
            raise ArtError("没有这一张")
        art = await self.art(art_id)
        return art | {"sheet": art["sheets"][position - 1]}

    async def _set(self, art_id: int, position: int, **columns: Any) -> None:
        sets = ", ".join(f"{c} = ?" for c in columns)
        async with self.db.transaction() as conn:
            await conn.execute(
                f"UPDATE pet_art_sheets SET {sets}, updated_at = ? WHERE art_id = ? AND position = ?",
                (*columns.values(), self._clock(), art_id, position),
            )

    async def approve(self, art_id: int, on: bool = True) -> dict[str, Any]:
        """Sheet 1's 「就这样」: her look is settled, the other sheets may be drawn from it."""
        found = await self._sheet(art_id, 1)
        if on and found["sheet"]["state"] != "done":
            raise ArtError("第一张还没画好")
        await self._set(art_id, 1, approved=int(on))
        self._changed(found["bot_id"], art_id)
        return await self.art(art_id)

    async def patch_sheet(
        self, art_id: int, position: int, *, locked: bool | None = None, dropped: list[int] | None = None
    ) -> dict[str, Any]:
        found = await self._sheet(art_id, position)
        sheet = BY_POSITION[position]
        columns: dict[str, Any] = {}
        if locked is not None:
            columns["locked"] = int(locked)
        if dropped is not None:
            chosen = sorted(set(dropped))
            if any(not 0 <= n < len(sheet.cells) for n in chosen):
                raise ArtError("没有这一格")
            if any(sheet.cells[n][0] in ("-", "walk") for n in chosen):
                raise ArtError("走路的帧和参考站姿不能去掉（少一帧走起来会跳）")
            if position == 1 and 0 in chosen:
                raise ArtError("第一格是她平时站着的样子，不能去掉")
            columns["dropped"] = json.dumps(chosen)
        if columns:
            await self._set(art_id, position, **columns)
        if dropped is not None:
            await self._rebuild(art_id)
        self._changed(found["bot_id"], art_id)
        return await self.art(art_id)

    def prompt(self, art: Mapping[str, Any], position: int) -> str:
        """「复制规则」: what to ask another tool for, with which pictures to give it."""
        sheet = BY_POSITION.get(position)
        if sheet is None:
            raise ArtError("没有这一张")
        pictures = (
            "参考图：她的头像（或全身图）。"
            if position == 1
            else "参考图：先给定好的第一张姿势表，再给她的头像（或全身图）。"
        )
        rules = prompt_of(sheet, art["rendering"], art["extra"])
        return f"{rules}\n\n（{pictures}画好横版的一张图，传回 nest。）"

    # -- drawing ------------------------------------------------------------------------------------------

    async def _face(self, art: Mapping[str, Any]) -> bytes | None:
        if art["has_ref"]:
            with contextlib.suppress(OSError):
                return await asyncio.to_thread((self.home(art["id"]) / "ref.png").read_bytes)
        return await self._avatar(art["bot_id"])

    async def draw(self, art_id: int, which: str | list[int]) -> dict[str, Any]:
        """Queue sheets to draw: "missing" (not drawn yet, failed or stopped), "all" (every one again, but
        what is locked and an approved sheet 1), or these positions. {"queued", "painter", "waiting"}."""
        art = await self.art(art_id)
        busy = {"queued", "drawing", "cutting"}
        first = art["sheets"][0]
        if which == "missing":
            chosen = [s for s in art["sheets"] if s["state"] in ("empty", "failed", "paused")]
        elif which == "all":
            chosen = [
                s
                for s in art["sheets"]
                if s["state"] not in busy and not s["locked"] and not (s["position"] == 1 and s["approved"])
            ]
        else:
            wanted = set(which) if isinstance(which, list) else set()
            chosen = [s for s in art["sheets"] if s["position"] in wanted and s["state"] not in busy]
        if not first["approved"]:
            # Her look comes first: until sheet 1 is settled, only sheet 1.
            if any(s["position"] > 1 for s in chosen) and not any(s["position"] == 1 for s in chosen):
                raise ArtError("先把第一张定下来（点「就这样」），其余几张照着它画")
            chosen = [s for s in chosen if s["position"] == 1]
        if not chosen:
            raise ArtError("没有要画的了")
        if not self.painter.ready(USE):
            raise ArtError(f"{self.painter.why_not(USE)}。也可以复制规则，用别的工具画好传上来")
        if await self._face(art) is None:
            raise ArtError("她还没有头像：先给她设一张，或者在这里传一张她的全身图，nest 照着画")
        positions = [s["position"] for s in chosen]
        marks = ",".join("?" * len(positions))
        async with self.db.transaction() as conn:
            await conn.execute(
                f"""UPDATE pet_art_sheets SET state = 'queued', error = '', updated_at = ?
                    WHERE art_id = ? AND position IN ({marks})""",
                (self._clock(), art_id, *positions),
            )
        rows = await self.db.fetchall(
            f"SELECT id FROM pet_art_sheets WHERE art_id = ? AND position IN ({marks}) ORDER BY position",
            (art_id, *positions),
        )
        for row in rows:
            self._queue.put_nowait(row["id"])
        self._changed(art["bot_id"], art_id)
        return {"queued": len(positions), **self.painting()}

    async def _work(self) -> None:
        while True:
            sheet_id = await self._queue.get()
            try:
                await self._draw_one(sheet_id)
            except asyncio.CancelledError:
                raise
            except Exception:  # one sheet failing never stops the rest
                log.exception("画桌宠失败（%s）", sheet_id)

    async def _draw_one(self, sheet_id: int) -> None:
        row = await self.db.fetchone("SELECT * FROM pet_art_sheets WHERE id = ?", (sheet_id,))
        if row is None or row["state"] != "queued":
            return  # deleted, or stopped while it waited
        art_id, position = row["art_id"], row["position"]
        art = await self.art(art_id)
        await self._set(art_id, position, state="drawing")
        self._changed(art["bot_id"], art_id)
        chosen = self.painter.choice(USE)
        try:
            face = await self._face(art)
            if face is None:
                raise ArtError("她没有头像了：先给她设一张，或者传一张全身图")
            references = [face]
            if position > 1:
                first = await asyncio.to_thread((self.home(art_id) / "sheets" / "1.png").read_bytes)
                references = [first, face]
            sheet = BY_POSITION[position]
            self._drawn[self._today()] = self.drawn_today() + 1
            drawn = await self.painter.draw(
                prompt_of(sheet, art["rendering"], art["extra"]),
                use=USE,
                shape=SHAPE,
                references=references,
                bot_id=art["bot_id"],
            )
            picture = await asyncio.to_thread(_png, drawn.picture)
        except (ArtError, OSError) as exc:
            await self._fail(art, position, str(exc) if isinstance(exc, ArtError) else "第一张的图找不到了")
            return
        except (ProviderError, ProviderUnavailable) as exc:
            await self._fail(art, position, f"没画成：{str(exc)[:160]}")
            return
        await self._take(art, position, picture, source="drawn", painter=chosen, note=drawn.note)

    async def _fail(self, art: Mapping[str, Any], position: int, error: str) -> None:
        """This sheet failed: the rest of its set waiting to be drawn stops too."""
        await self._set(art["id"], position, state="failed", error=error)
        async with self.db.transaction() as conn:
            await conn.execute(
                """UPDATE pet_art_sheets SET state = 'paused', error = '前面那张没画成，这张先停着'
                   WHERE art_id = ? AND state = 'queued'""",
                (art["id"],),
            )
        self._changed(art["bot_id"], art["id"])

    async def upload(self, art_id: int, position: int, data: bytes) -> dict[str, Any]:
        """「换成我画的」: your own sheet, cut like a drawn one, and locked (「全部重画」 leaves it)."""
        found = await self._sheet(art_id, position)
        if found["sheet"]["state"] in ("queued", "drawing", "cutting"):
            raise ArtError("这一张正在画，画完再换")
        picture = await asyncio.to_thread(_png, data)
        await self._take(found, position, picture, source="upload", painter="", note="", locked=True)
        return await self.art(art_id)

    async def _take(
        self,
        art: Mapping[str, Any],
        position: int,
        picture: bytes,
        *,
        source: str,
        painter: str,
        note: str,
        locked: bool | None = None,
    ) -> None:
        """A sheet's picture: saved, cut, checked, and the draft put together again."""
        art_id = art["id"]
        await self._set(art_id, position, state="cutting")
        self._changed(art["bot_id"], art_id)
        home = self.home(art_id)
        try:
            await asyncio.to_thread(self._write, home / "sheets" / f"{position}.png", picture)
            checks = await asyncio.to_thread(self._cut, art_id, position, art["rendering"], picture)
        except Exception:
            log.exception("切桌宠姿势表出错（%s 第 %s 张）", art_id, position)
            await self._set(art_id, position, state="failed", error="这张切不开，换一张试试")
            self._changed(art["bot_id"], art_id)
            return
        if painter and position > 1:
            first = await self.db.fetchone(
                "SELECT painter, source FROM pet_art_sheets WHERE art_id = ? AND position = 1", (art_id,)
            )
            if first is not None and first["source"] == "drawn" and first["painter"] not in ("", painter):
                checks.append(
                    f"这张是用 {self.painter.label(painter)} 画的，"
                    f"第一张是 {self.painter.label(first['painter'])}："
                    "画法换了，可能不太像"
                )
        columns: dict[str, Any] = {
            "error": "",
            "source": source,
            "painter": painter,
            "note": note,
            "checks": json.dumps(checks, ensure_ascii=False),
            "dropped": "[]",
        }
        if position == 1:
            columns["approved"] = 0  # a new look: settle it again
        if locked is not None:
            columns["locked"] = int(locked)
        await self._set(art_id, position, **columns)
        await self._rebuild(art_id, also=position)
        await self._set(art_id, position, state="done")  # after the draft has it
        self._changed(art["bot_id"], art_id)

    def _cut(self, art_id: int, position: int, rendering: str, picture: bytes) -> list[str]:
        """Cut a sheet into its figures (kept unscaled under cut/<n>/), and what looked wrong."""
        sheet = BY_POSITION[position]
        style = pet_cut.style_of(rendering)
        with Image.open(io.BytesIO(picture)) as image:
            image.load()
            cut = pet_cut.cut_sheet(image, sheet.rows, sheet.cols, ref=0, style=style)
        actions = [a for a, _ in sheet.cells]
        checks = cut.checks + pet_cut.jumps(actions, cut.figures)
        missing = sum(1 for a, f in zip(actions, cut.figures, strict=False) if a == "walk" and f is None)
        if missing:
            checks.append(f"走路少了 {missing} 帧")
        target = self.folder / str(art_id) / "cut" / str(position)
        target.mkdir(parents=True, exist_ok=True)
        for n, figure in enumerate(cut.figures):
            if figure is not None:
                figure.save(target / f"{n}.png")
            else:
                with contextlib.suppress(OSError):
                    (target / f"{n}.png").unlink()
        (target / "meta.json").write_text(json.dumps({"scale": cut.scale, "transparent": cut.transparent}))
        if position > 1 and cut.figures[0] is not None:
            first = self.folder / str(art_id) / "cut" / "1" / "0.png"
            if first.is_file():
                with Image.open(first) as idle:
                    idle.load()
                    if pet_cut.unlike(cut.figures[0], idle):
                        checks.append(UNLIKE)
        return checks

    async def _rebuild(self, art_id: int, also: int | None = None) -> None:
        """Put the draft together from every sheet cut so far (`also`: the one just cut, not marked done
        yet)."""
        async with self._lock:
            art = await self.art(art_id)
            done = [
                (s["position"], s["dropped"])
                for s in art["sheets"]
                if (s["state"] == "done" or s["position"] == also) and s["has_picture"]
            ]
            rev = art["draft_rev"] + 1
            target = self.draft(art | {"draft_rev": rev})
            await asyncio.to_thread(self._assemble, art_id, art["rendering"], art["label"], done, target)
            async with self.db.transaction() as conn:
                await conn.execute(
                    "UPDATE pet_art SET draft_rev = ?, updated_at = ? WHERE id = ?",
                    (rev, self._clock(), art_id),
                )
            await asyncio.to_thread(self._tidy, target.parent, target.name)

    def _assemble(
        self, art_id: int, rendering: str, label: str, done: list[tuple[int, list[int]]], target: Path
    ) -> None:
        style = pet_cut.style_of(rendering)
        actions: dict[str, list[Image.Image]] = {}
        sources: dict[str, list[list[int]]] = {}
        every: list[Image.Image] = []
        home = self.folder / str(art_id)
        for position, dropped in sorted(done):
            sheet = BY_POSITION[position]
            meta = self._read_json(home / "cut" / str(position) / "meta.json")
            if not isinstance(meta, dict):
                continue
            kept: list[tuple[str, int, Image.Image]] = []
            for n, (action, _) in enumerate(sheet.cells):
                path = home / "cut" / str(position) / f"{n}.png"
                if action == "-" or n in dropped or not path.is_file():
                    continue
                with Image.open(path) as figure:
                    figure.load()
                    kept.append((action, n, figure.convert("RGBA")))
            frames = pet_cut.frames_of([f for _, _, f in kept], float(meta["scale"]), style)
            for (action, n, _), frame in zip(kept, frames, strict=True):
                actions.setdefault(action, []).append(frame)
                sources.setdefault(action, []).append([position, n])
                every.append(frame)
        temp = target
        shutil.rmtree(temp, ignore_errors=True)
        temp.mkdir(parents=True, exist_ok=True)
        for action, images in actions.items():
            pet_cut.strip(images, style).save(temp / f"{action}.png")
        meta_json = pet_cut.meta_of(actions, style, name="", label=label)
        (temp / "pet.json").write_text(json.dumps(meta_json, ensure_ascii=False, indent=2), encoding="utf-8")
        listed = {
            action: {
                "frames": len(images),
                **pet_cut.PLAY.get(action, {"fps": 6, "loop": True}),
                "from": sources[action],
            }
            for action, images in actions.items()
        }
        (temp / "frames.json").write_text(json.dumps(listed, ensure_ascii=False), encoding="utf-8")
        if every:
            pet_cut.preview(every, style).save(temp / "preview.png")

    # -- the desktop --------------------------------------------------------------------------------------

    async def publish(self, art_id: int) -> dict[str, Any]:
        """「放到桌面上」: the draft becomes what the desktop app has of her."""
        art = await self.art(art_id)
        if not art["ready"]:
            raise ArtError("第一张还没画好，桌面上没有可以放的")
        async with self._lock:
            art = await self.art(art_id)
            rev = art["live_rev"] + 1
            target = self.live(art | {"live_rev": rev})
            await asyncio.to_thread(self._copy_live, self.draft(art), target)
            async with self.db.transaction() as conn:
                await conn.execute(
                    "UPDATE pet_art SET live_rev = ?, live_at = ? WHERE id = ?", (rev, self._clock(), art_id)
                )
            await asyncio.to_thread(self._tidy, target.parent, target.name)
        self.broadcaster.publish("plugins", {})
        self._changed(art["bot_id"], art_id)
        return await self.art(art_id)

    @staticmethod
    def _copy_live(draft: Path, target: Path) -> None:
        shutil.rmtree(target, ignore_errors=True)
        ignore = shutil.ignore_patterns("frames.json", "preview.png")
        shutil.copytree(draft, target, ignore=ignore, dirs_exist_ok=True)

    async def listed(self) -> list[dict[str, Any]]:
        """The sets on the desktop, the way GET /api/pet-plugins lists a plugin's pets: each one a plugin of
        hers alone, its version changing with each 「放到桌面上」 and with her name (the desktop app knows a
        pet by its companion's name)."""
        rows = await self.db.fetchall("SELECT * FROM pet_art WHERE live_rev > 0 ORDER BY id")
        bots = self.bots()
        shown = []
        for row in rows:
            bot = bots.get(row["bot_id"])
            live = self.live(row)
            if bot is None or not live.is_dir():
                continue
            files = sorted(p.name for p in live.iterdir() if p.is_file() and p.suffix in FILES)
            named = hashlib.sha1(f"{bot.name}\n{row['label']}".encode()).hexdigest()[:8]
            shown.append(
                {
                    "id": f"{PLUGIN_PREFIX}{row['id']}",
                    "version": f"{row['live_rev']}-{named}",
                    "bots": [row["bot_id"]],
                    "items": [
                        {
                            "path": "pet",
                            "files": files,
                            "kind": "pet",
                            "for": bot.name,
                            "label": row["label"],
                            "preview": "idle.png",
                            "frame": pet_cut.style_of(row["rendering"]).frame,
                        }
                    ],
                }
            )
        return shown

    async def live_file(self, plugin_id: str, relative: str) -> bytes:
        """One file of a set on the desktop; pet.json is written with her name now."""
        try:
            art_id = int(plugin_id.removeprefix(PLUGIN_PREFIX))
        except ValueError:
            raise ArtError("没有这个文件") from None
        row = await self.db.fetchone("SELECT * FROM pet_art WHERE id = ? AND live_rev > 0", (art_id,))
        bot = self.bots().get(row["bot_id"]) if row is not None else None
        parts = relative.split("/")
        if (
            row is None
            or bot is None
            or len(parts) != 2
            or parts[0] != "pet"
            or Path(parts[1]).suffix not in FILES
        ):
            raise ArtError("没有这个文件")
        path = self.live(row) / parts[1]
        if parts[1] in ("", ".", "..") or not path.is_file():
            raise ArtError("没有这个文件")
        data = await asyncio.to_thread(path.read_bytes)
        if parts[1] == "pet.json":
            meta = json.loads(data)
            meta["name"] = bot.name
            meta["label"] = row["label"]
            data = json.dumps(meta, ensure_ascii=False, indent=2).encode()
        return data

    async def as_plugin(self, art_id: int, author: str) -> tuple[str, bytes]:
        """The set as a plugin zip to share (provides.pets): the draft, named after her."""
        art = await self.art(art_id)
        if not art["ready"]:
            raise ArtError("第一张还没画好")
        bot = self.bots().get(art["bot_id"])
        draft = self.draft(art)
        maker = (
            "".join(ch for ch in author.lower() if ch.isascii() and (ch.isalnum() or ch == "-")) or "someone"
        )
        plugin_id = f"{maker}.pet-{art_id}"
        meta = {
            "id": plugin_id,
            "version": "1.0.0",
            "name": f"桌宠：{art['label']}",
            "author": author,
            "description": f"一套桌宠，{len(art['actions'])} 个动作",
            "nest": __version__,
            "provides": {"pets": ["pets/pet"]},
        }

        def build() -> bytes:
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("plugin.json", json.dumps(meta, ensure_ascii=False, indent=2))
                for path in sorted(draft.iterdir()):
                    if path.name in ("frames.json", "preview.png") or path.suffix not in FILES:
                        continue
                    data = path.read_bytes()
                    if path.name == "pet.json":
                        pet = json.loads(data)
                        pet["name"] = bot.name if bot else ""
                        data = json.dumps(pet, ensure_ascii=False, indent=2).encode()
                    archive.writestr(f"pets/pet/{path.name}", data)
            return out.getvalue()

        return f"{plugin_id}-1.0.0.zip", await asyncio.to_thread(build)
