"""聊天预设 (the console's 「人设和语气 → 预设」 tab): a SillyTavern-style chat completion preset. A list of
prompt items, each on or off, with a role and a place: in the list's order (position "list"), or inside the
chat at a depth (position "chat", counted in messages from the end, as SillyTavern's in-chat injection). Some
items are markers: slots nest fills with what it has (the persona and its rules, the memories, the chat).

A companion picks one (bots.chat_preset_id); with none, her chats are put together as they always were
(nest.core.prompt). With one, `assemble` lays the same pieces out the way the preset says: nest's own system
prompt (persona, chat rules, tone) where the preset has its character description, the background (memories,
回忆档案) where it has its world info, the chat as turns where it has the chat history, and nest's own
instructions for this reply (the time, stickers, SKIP) still at the end of the last message, so its features
keep working.

`parse_import` reads a preset exported from SillyTavern (prompts + prompt_order) and says what it could not
carry over. Nothing of a preset is kept in the repository: tests make up their own."""

from __future__ import annotations

import random
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from nest.llm.base import ChatMessage

Role = Literal["system", "user", "assistant"]
ROLES: tuple[Role, ...] = ("system", "user", "assistant")
POSITIONS = ("list", "chat")

# Limits of what is stored (a preset of SillyTavern is seldom past a few hundred KB of text).
MAX_ITEMS = 400
MAX_CONTENT = 200_000  # characters of one item
MAX_TOTAL = 2_000_000  # of all its items together
MAX_NAME = 60  # a preset's or an item's name
MAX_DEPTH = 9999
DEFAULT_DEPTH = 4  # SillyTavern's default injection depth
DEFAULT_ORDER = 100

# The markers nest fills, and what with.
PERSONA = "charDescription"  # nest's system prompt: persona, chat rules, tone (and the group's 黑话)
BACKGROUND = "worldInfoBefore"  # what she remembers: 长期记忆, 回忆档案, the summary of older talk
HISTORY = "chatHistory"  # the chat, as turns, and the new messages with nest's instructions at the end
FILLED = {PERSONA: "人设、聊天规则和语气", BACKGROUND: "记忆和回忆档案", HISTORY: "聊天记录和新消息"}
# Markers of SillyTavern nest has nothing for: they stay empty.
EMPTY = {
    "worldInfoAfter": "世界书（后）",
    "personaDescription": "用户人设",
    "charPersonality": "角色性格",
    "scenario": "场景",
    "dialogueExamples": "对话示例",
}
MARKER_NAMES = {
    PERSONA: "角色描述",
    BACKGROUND: "世界书（前）",
    HISTORY: "聊天记录",
    **EMPTY,
}

# SillyTavern's own prompts (system_prompt: true) and their usual names, for a preset that leaves names out.
ST_NAMES = {
    "main": "Main Prompt",
    "nsfw": "Auxiliary Prompt",
    "jailbreak": "Post-History Instructions",
    "enhanceDefinitions": "Enhance Definitions",
}
# prompt_order of SillyTavern: 100001 is the global one of Chat Completion, 100000 the old default.
ORDER_IDS = (100001, 100000)


@dataclass(frozen=True, slots=True)
class PresetItem:
    identifier: str
    name: str
    role: Role = "system"
    content: str = ""
    enabled: bool = True
    marker: bool = False  # a slot nest fills (FILLED) or leaves empty (EMPTY, or one it does not know)
    position: str = "list"  # "list": in the list's order; "chat": inside the chat, `depth` from its end
    depth: int = DEFAULT_DEPTH
    order: int = DEFAULT_ORDER  # among the "chat" ones of one depth, smaller first
    # SillyTavern's injection_trigger: the kinds of generation it is sent for (empty: all). nest only ever
    # writes a normal reply, so an item for others ("continue", "swipe"…) is never sent.
    triggers: tuple[str, ...] = ()

    def view(self) -> dict[str, Any]:
        return asdict(self) | {"triggers": list(self.triggers)}


@dataclass(frozen=True, slots=True)
class ChatPreset:
    id: int
    name: str
    items: tuple[PresetItem, ...]
    notes: tuple[str, ...] = ()  # what the import could not carry over


@dataclass(frozen=True, slots=True)
class Turn:
    role: Role
    content: str


class NotAPreset(ValueError):
    """What was imported is not a chat completion preset; the message says what it looks like instead."""


# -- importing ------------------------------------------------------------------------------------------


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _int(value: Any, default: int, low: int = 0, high: int = MAX_DEPTH) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return default
    return max(low, min(high, int(value)))


def _order_of(data: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """The prompt_order list SillyTavern sends with (the global one), or None when the preset has none."""
    orders = [
        o for o in data.get("prompt_order") or [] if isinstance(o, dict) and isinstance(o.get("order"), list)
    ]
    if not orders:
        return None
    for wanted in ORDER_IDS:
        for o in orders:
            if o.get("character_id") == wanted:
                return [e for e in o["order"] if isinstance(e, dict)]
    return [e for e in orders[0]["order"] if isinstance(e, dict)]


def _item(prompt: Mapping[str, Any], enabled: bool) -> PresetItem:
    identifier = _text(prompt.get("identifier")).strip()[: MAX_NAME * 2]
    marker = bool(prompt.get("marker"))
    name = (
        (MARKER_NAMES.get(identifier) if marker else None)  # 聊天记录, not 「Chat History」
        or " ".join(_text(prompt.get("name")).split())
        or ST_NAMES.get(identifier)
        or identifier
    )[:MAX_NAME]
    role = prompt.get("role")
    triggers = prompt.get("injection_trigger")
    return PresetItem(
        identifier=identifier,
        name=name,
        role=role if role in ROLES else "system",
        content="" if marker else _text(prompt.get("content"))[:MAX_CONTENT],
        enabled=enabled,
        marker=marker,
        position="chat" if prompt.get("injection_position") == 1 and not marker else "list",
        depth=_int(prompt.get("injection_depth"), DEFAULT_DEPTH),
        order=_int(prompt.get("injection_order"), DEFAULT_ORDER, -MAX_DEPTH),
        triggers=tuple(str(t) for t in triggers if isinstance(t, str))[:10]
        if isinstance(triggers, list)
        else (),
    )


def parse_import(data: Any) -> tuple[list[PresetItem], list[str]]:
    """A SillyTavern chat completion preset (its exported JSON, parsed) as items, in the order it sends
    them, each on or off as in the file; and notes on what nest does not do as SillyTavern would. Prompts
    the order leaves out come last, off. NotAPreset when it is something else."""
    if not isinstance(data, dict):
        raise NotAPreset("文件内容不是一个 JSON 对象")
    if data.get("type") == "script" and isinstance(data.get("content"), str):
        raise NotAPreset(
            "这是酒馆助手（Tavern Helper）的脚本，不是聊天预设：脚本是在酒馆网页里运行的程序，nest 不运行它"
        )
    if isinstance(data.get("entries"), dict):
        raise NotAPreset("这是世界书，不是聊天预设")
    if (isinstance(data.get("data"), dict) and "first_mes" in data["data"]) or "first_mes" in data:
        raise NotAPreset("这是角色卡，不是聊天预设")
    prompts = data.get("prompts")
    if not isinstance(prompts, list) or not any(isinstance(p, dict) for p in prompts):
        raise NotAPreset("这不是酒馆的聊天预设：里面没有 prompts（提示词列表）")
    by_id: dict[str, dict[str, Any]] = {}
    for p in prompts:
        if isinstance(p, dict) and _text(p.get("identifier")).strip() and p["identifier"] not in by_id:
            by_id[p["identifier"]] = p
    order = _order_of(data)
    items: list[PresetItem] = []
    seen: set[str] = set()
    missing: list[str] = []
    if order is None:
        for identifier, p in by_id.items():
            items.append(_item(p, p.get("enabled") is not False))
            seen.add(identifier)
    else:
        for entry in order:
            identifier = _text(entry.get("identifier"))
            if identifier in seen:
                continue
            if identifier not in by_id:
                missing.append(identifier)
                continue
            items.append(_item(by_id[identifier], entry.get("enabled") is not False))
            seen.add(identifier)
        for identifier, p in by_id.items():
            if identifier not in seen:
                items.append(_item(p, False))
                seen.add(identifier)
    if len(items) > MAX_ITEMS:
        raise NotAPreset(f"条目太多（{len(items)} 条），最多 {MAX_ITEMS} 条")
    if (
        sum(len(p.get("content") or "") for p in by_id.values() if isinstance(p.get("content"), str))
        > MAX_TOTAL
    ):
        raise NotAPreset(f"内容太长，所有条目加起来最多 {MAX_TOTAL // 10000} 万字")
    notes = _import_notes(data, items)
    if missing:
        notes.append(f"排序里有 {len(missing)} 条在文件里找不到内容，跳过了：{'、'.join(missing[:5])}")
    return items, notes


def _import_notes(data: Mapping[str, Any], items: list[PresetItem]) -> list[str]:
    notes: list[str] = []
    for item in items:
        if not item.marker or not item.enabled:
            continue
        if item.identifier in EMPTY:
            notes.append(f"「{item.name}」：nest 没有对应的内容，这一块留空")
        elif item.identifier not in FILLED:
            notes.append(f"「{item.name}」：不认识的占位条目（{item.identifier}），留空")
    for item in items:
        unknown = sorted(set(unknown_macros(item.content)))
        if unknown:
            shown = "、".join("{{" + m + "}}" for m in unknown[:6])
            notes.append(f"「{item.name}」用了 nest 不认识的宏 {shown}，会原样发出去")
        if "<%" in item.content:
            notes.append(f"「{item.name}」里有 EJS 模板（<% %>），nest 不运行，会原样发出去")
        if item.triggers and "normal" not in item.triggers:
            notes.append(
                f"「{item.name}」只在「{'、'.join(item.triggers)}」时发送；nest 每次都是普通回复，这条不会发"
            )
    if any(_VARIABLE.search(item.content) for item in items):
        notes.append("用到变量（setvar/getvar 等）的条目：变量只在组装这一次回复时有效，不会跨轮保存")
    extensions = data.get("extensions") if isinstance(data.get("extensions"), dict) else {}
    regexes = extensions.get("regex_scripts") if isinstance(extensions, dict) else None
    if isinstance(regexes, list) and regexes:
        notes.append(f"预设带的 {len(regexes)} 条正则没有导入：nest 不按正则改写模型的输入和输出")
    if any(_text(data.get(k)).strip() for k in ("assistant_prefill", "assistant_impersonation")):
        notes.append("预填充（assistant_prefill）没有导入：不是每个模型都接受，nest 不用")
    if any(k in data for k in ("temperature", "top_p", "openai_max_tokens", "frequency_penalty")):
        notes.append("温度、长度等采样参数没有导入：模型照 nest 里「模型」页的设置")
    if not any(item.identifier == HISTORY and item.enabled for item in items):
        notes.append("预设里没有开着的「聊天记录」：nest 仍会把聊天记录和新消息放在最后")
    if not any(item.identifier == PERSONA and item.enabled for item in items):
        notes.append("预设里没有开着的「角色描述」：nest 的人设和聊天规则放在最前面")
    return notes


def blank_items() -> list[PresetItem]:
    """A new preset: a main prompt to write, then the persona, memories and chat where nest fills them."""
    return [
        PresetItem("main", "Main Prompt", content=""),
        PresetItem(PERSONA, MARKER_NAMES[PERSONA], marker=True),
        PresetItem(BACKGROUND, MARKER_NAMES[BACKGROUND], marker=True),
        PresetItem(HISTORY, MARKER_NAMES[HISTORY], marker=True),
        PresetItem("jailbreak", "Post-History Instructions", content=""),
    ]


def item_from(raw: Mapping[str, Any]) -> PresetItem:
    """An item as the console sends it back (its view); ValueError says what is wrong."""
    identifier = _text(raw.get("identifier")).strip()
    if not identifier or len(identifier) > MAX_NAME * 2:
        raise ValueError("每一条都要有标识（identifier）")
    name = " ".join(_text(raw.get("name")).split())
    if not 1 <= len(name) <= MAX_NAME:
        raise ValueError(f"条目名字要 1–{MAX_NAME} 个字")
    role = raw.get("role", "system")
    if role not in ROLES:
        raise ValueError(f"「{name}」的角色只能是 system、user 或 assistant")
    content = _text(raw.get("content"))
    if len(content) > MAX_CONTENT:
        raise ValueError(f"「{name}」太长，一条最多 {MAX_CONTENT // 10000} 万字")
    position = raw.get("position", "list")
    if position not in POSITIONS:
        raise ValueError(f"「{name}」的位置只能是 list 或 chat")
    depth, order = raw.get("depth", DEFAULT_DEPTH), raw.get("order", DEFAULT_ORDER)
    for value in (depth, order):
        if isinstance(value, bool) or not isinstance(value, int) or not -MAX_DEPTH <= value <= MAX_DEPTH:
            raise ValueError(f"「{name}」的深度和顺序要是整数")
    if depth < 0:
        raise ValueError(f"「{name}」的深度不能小于 0")
    triggers = raw.get("triggers") or []
    if not isinstance(triggers, list) or not all(isinstance(t, str) and len(t) <= 20 for t in triggers):
        raise ValueError(f"「{name}」的触发类型不对")
    marker = bool(raw.get("marker"))
    return PresetItem(
        identifier=identifier,
        name=name,
        role=role,
        content="" if marker else content,
        enabled=bool(raw.get("enabled", True)),
        marker=marker,
        position="list" if marker else position,
        depth=depth,
        order=order,
        triggers=tuple(triggers[:10]),
    )


def items_from(raws: Iterable[Mapping[str, Any]]) -> list[PresetItem]:
    items = [item_from(raw) for raw in raws]
    if len(items) > MAX_ITEMS:
        raise ValueError(f"最多 {MAX_ITEMS} 条")
    if len({item.identifier for item in items}) != len(items):
        raise ValueError("有两条的标识（identifier）一样")
    if sum(len(item.content) for item in items) > MAX_TOTAL:
        raise ValueError(f"所有条目加起来最多 {MAX_TOTAL // 10000} 万字")
    return items


# -- macros ---------------------------------------------------------------------------------------------

_MACRO = re.compile(r"\{\{((?:(?!\{\{|\}\}).)*)\}\}", re.S)  # innermost first
_VARIABLE = re.compile(r"\{\{\s*(?:set|get|add|inc|dec)(?:global)?var\b", re.I)
_TRIM = re.compile(r"(?:\r?\n)*\{\{trim\}\}(?:\r?\n)*", re.I)
_LEGACY = {"<user>": "user", "<bot>": "char", "<char>": "char"}
# Macros nest has nothing for: empty, as SillyTavern leaves them when the card has none.
_EMPTY_MACROS = frozenset(
    (
        "personality",
        "scenario",
        "persona",
        "mesexamples",
        "mesexamplesraw",
        "charprompt",
        "charinstruction",
        "charjailbreak",
        "chardepthprompt",
        "creatornotes",
        "charversion",
        "char_version",
        "input",
        "original",
        "noop",
        "lastswipe",
        "firstincludedmessageid",
        "firstdisplayedmessageid",
        "lastmessageid",
        "currentswipeid",
    )
)
_KNOWN = _EMPTY_MACROS | frozenset(
    (
        "char",
        "user",
        "charifnotgroup",
        "group",
        "description",
        "time",
        "date",
        "weekday",
        "isodate",
        "isotime",
        "newline",
        "trim",
        "lastusermessage",
        "lastcharmessage",
        "lastmessage",
        "random",
        "pick",
        "roll",
        "setvar",
        "getvar",
        "addvar",
        "incvar",
        "decvar",
        "setglobalvar",
        "getglobalvar",
        "addglobalvar",
        "incglobalvar",
        "decglobalvar",
        "model",
        "idle_duration",
        "banned",
    )
)
WEEKDAYS = "一二三四五六日"


def _macro_name(body: str) -> str:
    body = body.strip()
    if body.startswith("//"):
        return "//"
    return re.split(r"::|:|\s", body, maxsplit=1)[0].lower()


def unknown_macros(text: str) -> list[str]:
    return [
        _macro_name(m)
        for m in _MACRO.findall(text)
        if _macro_name(m) not in _KNOWN and _macro_name(m) != "//"
    ]


@dataclass
class Macros:
    """What the macros of SillyTavern stand for in one reply. `variables`: setvar/getvar, for this reply
    only."""

    char: str
    user: str
    persona: str = ""
    last_user: str = ""
    last_char: str = ""
    last: str = ""
    group: str = ""
    model: str = ""
    now: float | None = None
    rng: random.Random = field(default_factory=random.Random)
    variables: dict[str, str] = field(default_factory=dict)

    def fill(self, text: str) -> str:
        if not text:
            return text
        for old, name in _LEGACY.items():
            text = text.replace(old, "{{" + name + "}}")
        return self._expand(_TRIM.sub("", text), 0)

    def _expand(self, text: str, depth: int) -> str:
        """Left to right, each macro's inner ones first ({{setvar::who::{{user}}}}), so a {{setvar}} is seen
        by every {{getvar}} after it."""
        out: list[str] = []
        at = 0
        while (start := text.find("{{", at)) >= 0:
            out.append(text[at:start])
            end, level = start + 2, 1
            while end < len(text) and level:
                if text.startswith("{{", end):
                    level, end = level + 1, end + 2
                elif text.startswith("}}", end):
                    level, end = level - 1, end + 2
                else:
                    end += 1
            if level:  # never closed: as it is
                out.append(text[start:])
                return "".join(out)
            body = text[start + 2 : end - 2]
            out.append(self._one(self._expand(body, depth + 1) if depth < 5 else body))
            at = end
        out.append(text[at:])
        return "".join(out)

    def _one(self, body: str) -> str:
        whole = "{{" + body + "}}"
        name = _macro_name(body)
        if name == "//":
            return ""
        rest = body.strip()[len(name) :]
        args = rest[2:].split("::") if rest.startswith("::") else None
        when = time.localtime(self.now if self.now is not None else time.time())
        simple = {
            "char": self.char,
            "charifnotgroup": self.char,
            "user": self.user,
            "group": self.group or self.char,
            "description": self.persona,
            "newline": "\n",
            "lastusermessage": self.last_user,
            "lastcharmessage": self.last_char,
            "lastmessage": self.last,
            "model": self.model,
            "time": time.strftime("%H:%M", when),
            "date": f"{when.tm_year}年{when.tm_mon}月{when.tm_mday}日",
            "weekday": "星期" + WEEKDAYS[when.tm_wday],
            "isodate": time.strftime("%Y-%m-%d", when),
            "isotime": time.strftime("%H:%M", when),
            "idle_duration": "",
        }
        if name in _EMPTY_MACROS:
            return ""
        if name in simple and not rest.strip(" :"):
            return simple[name]
        if name in ("random", "pick"):
            if args is None:
                args = rest.lstrip(" :").split(",") if rest.strip(" :") else []
            return self.rng.choice(args).strip() if args else ""
        if name == "roll":
            return self._roll(rest.lstrip(" :"))
        if name.endswith("var"):
            return self._variable(name.replace("global", ""), args or [])
        if name == "banned":  # words to ban in text completion: nothing here
            return ""
        return whole

    def _roll(self, spec: str) -> str:
        m = re.fullmatch(r"\s*(\d*)\s*d?\s*(\d+)\s*([+-]\s*\d+)?\s*", spec or "")
        if not m:
            return ""
        count = min(int(m.group(1) or 1), 100) if "d" in spec else 1
        sides = max(1, int(m.group(2)))
        bonus = int((m.group(3) or "0").replace(" ", ""))
        return str(sum(self.rng.randint(1, sides) for _ in range(count)) + bonus)

    def _variable(self, name: str, args: list[str]) -> str:
        if not args:
            return ""
        key = args[0].strip()
        if name == "getvar":
            return self.variables.get(key, "")
        if name == "setvar":
            self.variables[key] = "::".join(args[1:])
            return ""
        old = self.variables.get(key, "0")
        try:
            number = float(old)
            step = {"incvar": 1.0, "decvar": -1.0}.get(name)
            if step is None:
                step = float(args[1]) if len(args) > 1 else 0.0
            value = number + step
            self.variables[key] = str(int(value)) if value.is_integer() else str(value)
        except ValueError:
            if name == "addvar" and len(args) > 1:
                self.variables[key] = old + args[1]
        return ""


# -- assembling -----------------------------------------------------------------------------------------


def merged(turns: Iterable[Turn]) -> list[Turn]:
    """One side's turns in a row as one (models want the two sides taking turns)."""
    out: list[Turn] = []
    for turn in turns:
        if not turn.content.strip():
            continue
        if out and out[-1].role == turn.role:
            out[-1] = Turn(turn.role, f"{out[-1].content}\n{turn.content}")
        else:
            out.append(turn)
    return out


def _sent(item: PresetItem) -> bool:
    return item.enabled and (not item.triggers or "normal" in item.triggers)


def _inject(turns: list[Turn], items: list[PresetItem], filled: Mapping[str, str]) -> list[Turn]:
    """The in-chat items put into the chat, each `depth` messages from its end (0: after the last one),
    counted in the chat's own messages, as SillyTavern does. At one depth: by order, system first."""
    at_depth: dict[int, list[PresetItem]] = {}
    for item in items:
        at_depth.setdefault(item.depth, []).append(item)
    backwards = list(reversed(turns))
    added = 0
    for depth in sorted(at_depth):
        group = sorted(at_depth[depth], key=lambda i: i.order)
        lumps: list[Turn] = []
        for role in ROLES:
            text = "\n".join(filled[i.identifier] for i in group if i.role == role and filled[i.identifier])
            if text:
                lumps.append(Turn(role, text))
        at = min(depth + added, len(backwards))
        backwards[at:at] = list(reversed(lumps))
        added += len(lumps)
    return list(reversed(backwards))


def assemble(
    preset: ChatPreset,
    *,
    system: str,
    background: str,
    history: list[Turn],
    last: str,
    macros: Macros,
) -> list[ChatMessage]:
    """The messages to send, laid out as `preset` says. `system`: nest's system prompt (persona, chat rules,
    tone); `background`: what she remembers here (may be ""); `history`: the earlier chat as turns; `last`:
    the new messages with nest's instructions for this reply, the last user turn.

    The system messages before the chat stay system; one after the chat starts goes as the user's (Gemini
    and Claude take a system prompt only at the top, as SillyTavern does with them), and one side's turns
    in a row are joined."""
    items = [i for i in preset.items if _sent(i)]
    listed = [i for i in items if i.position == "list" or i.marker]
    in_chat = [i for i in items if i.position == "chat" and not i.marker]
    ids = {i.identifier for i in listed if i.marker}
    # Filled in the preset's order, so a {{setvar}} above is seen by a {{getvar}} below.
    filled = {i.identifier: macros.fill(i.content).strip() for i in items if not i.marker}
    head = system.strip()
    if background.strip() and BACKGROUND not in ids:
        head = f"{head}\n\n{background.strip()}"
    # Depths count the chat's messages (merged only after).
    chat = _inject([t for t in [*history, Turn("user", last)] if t.content.strip()], in_chat, filled)
    out: list[Turn] = []
    if PERSONA not in ids:
        out.append(Turn("system", head))
    for item in listed:
        if item.marker:
            if item.identifier == PERSONA:
                out.append(Turn("system", head))
            elif item.identifier == BACKGROUND and background.strip():
                out.append(Turn("system", background.strip()))
            elif item.identifier == HISTORY:
                out.extend(chat)
            continue
        if filled[item.identifier]:
            out.append(Turn(item.role, filled[item.identifier]))
    if HISTORY not in ids:
        out.extend(chat)
    messages: list[Turn] = []
    started = False
    for turn in out:
        started = started or turn.role != "system"
        messages.append(Turn("user", turn.content) if started and turn.role == "system" else turn)
    top = [t for t in messages if t.role == "system"]  # all at the top now
    rest = merged(t for t in messages if t.role != "system")
    return [ChatMessage("system", t.content) for t in top] + [ChatMessage(t.role, t.content) for t in rest]
