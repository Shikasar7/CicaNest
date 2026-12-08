"""聊天预设 (nest.core.presets, the 「人设和语气 → 预设」 tab): importing a SillyTavern chat completion
preset, editing it, a companion picking one, and her chats laid out the way it says.
The presets here are made up."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from nest.core.presets import (
    ChatPreset,
    Macros,
    NotAPreset,
    PresetItem,
    item_from,
    items_from,
    parse_import,
)
from nest.core.prompt import build_private_prompt, build_prompt
from nest.storage.presets import ChatPresetRepo
from tests.test_bot_settings_api import WHALE
from tests.test_bot_settings_api import World as ApiWorld
from tests.test_bot_settings_api import world as api_world  # noqa: F401 (fixture)
from tests.test_brain import World as BrainWorld
from tests.test_brain import world as brain_world  # noqa: F401 (fixture)


def prompt(identifier: str, content: str = "", **more: Any) -> dict[str, Any]:
    return {"identifier": identifier, "name": more.pop("name", identifier), "content": content, **more}


def preset_file(*prompts: dict[str, Any], order: list[tuple[str, bool]] | None = None, **top: Any) -> dict:
    """An exported preset as SillyTavern writes it: the prompts, and their order with on/off."""
    data: dict[str, Any] = {"prompts": list(prompts), **top}
    if order is not None:
        entries = [{"identifier": i, "enabled": on} for i, on in order]
        data["prompt_order"] = [
            {"character_id": 100000, "order": list(reversed(entries))},  # the old one: not what is sent
            {"character_id": 100001, "order": entries},
        ]
    return data


MADE_UP = preset_file(
    prompt(
        "main", "你是{{char}}，正在和{{user}}说话。{{// 写给作者的话}}{{setvar::天气::下雨}}", role="system"
    ),
    prompt("charDescription", marker=True),
    prompt("worldInfoBefore", marker=True),
    prompt("scenario", marker=True),
    prompt("chatHistory", marker=True),
    prompt("whisper", "今天{{getvar::天气}}。", name="悄悄话", injection_position=1, injection_depth=1),
    prompt("style", "多用短句。", name="文风", role="user"),
    prompt("jailbreak", "保持{{char}}的样子。", role="system"),
    prompt("later", "只在续写时发", name="续写", injection_trigger=["continue"]),
    prompt("spare", "没排进顺序的一条", name="备用"),
    order=[
        ("main", True),
        ("charDescription", True),
        ("worldInfoBefore", True),
        ("scenario", True),
        ("style", False),
        ("chatHistory", True),
        ("whisper", True),
        ("jailbreak", True),
        ("later", True),
    ],
    temperature=1.1,
    extensions={"regex_scripts": [{"scriptName": "x"}]},
)


def made_up() -> ChatPreset:
    items, _ = parse_import(MADE_UP)
    return ChatPreset(1, "测试预设", tuple(items))


# -- importing ------------------------------------------------------------------------------------------


def test_an_import_keeps_the_order_and_switches_of_the_file() -> None:
    items, notes = parse_import(MADE_UP)
    assert [i.identifier for i in items] == [
        "main",
        "charDescription",
        "worldInfoBefore",
        "scenario",
        "style",
        "chatHistory",
        "whisper",
        "jailbreak",
        "later",
        "spare",  # not in the order: last, off
    ]
    on = {i.identifier: i.enabled for i in items}
    assert on["style"] is False and on["spare"] is False and on["main"] is True
    whisper = next(i for i in items if i.identifier == "whisper")
    assert (whisper.position, whisper.depth, whisper.role) == ("chat", 1, "system")
    history = next(i for i in items if i.identifier == "chatHistory")
    assert history.marker and history.name == "聊天记录" and history.content == ""
    said = "\n".join(notes)
    assert "「场景」：nest 没有对应的内容" in said
    assert "「续写」只在「continue」时发送" in said
    assert "1 条正则没有导入" in said
    assert "采样参数没有导入" in said
    assert "变量只在组装这一次回复时有效" in said


def test_a_preset_without_an_order_takes_each_prompts_own_switch() -> None:
    items, _ = parse_import(preset_file(prompt("a", "甲"), prompt("b", "乙", enabled=False)))
    assert [(i.identifier, i.enabled) for i in items] == [("a", True), ("b", False)]


def test_an_unknown_macro_is_noted() -> None:
    _, notes = parse_import(preset_file(prompt("a", "{{char}} {{reverse:abc}} {{user}}", name="甲")))
    assert any("「甲」用了 nest 不认识的宏 {{reverse}}" in n for n in notes)


@pytest.mark.parametrize(
    ("data", "says"),
    [
        ({"type": "script", "name": "某插件", "content": "(function(){})()"}, "酒馆助手"),
        ({"entries": {"0": {}}}, "世界书"),
        ({"data": {"first_mes": "你好"}}, "角色卡"),
        ({"name": "空的"}, "没有 prompts"),
        ([1, 2], "不是一个 JSON 对象"),
    ],
)
def test_what_is_not_a_chat_preset_is_refused_with_what_it_is(data: Any, says: str) -> None:
    with pytest.raises(NotAPreset, match=says):
        parse_import(data)


def test_items_from_the_console_are_checked() -> None:
    good = PresetItem("a", "甲", content="内容").view()
    assert item_from(good) == PresetItem("a", "甲", content="内容")
    for wrong, says in (
        (good | {"role": "narrator"}, "角色"),
        (good | {"position": "top"}, "位置"),
        (good | {"depth": -1}, "深度"),
        (good | {"depth": "3"}, "整数"),
        (good | {"name": ""}, "名字"),
    ):
        with pytest.raises(ValueError, match=says):
            item_from(wrong)
    with pytest.raises(ValueError, match="一样"):
        items_from([good, good])
    # A marker keeps no text of its own.
    assert item_from(good | {"marker": True}).content == ""


# -- macros ---------------------------------------------------------------------------------------------


def test_macros() -> None:
    macros = Macros(char="阿鲸", user="小明", now=time.mktime((2026, 12, 5, 9, 7, 0, 0, 0, -1)))
    assert (
        macros.fill("{{char}}和<user>，{{date}} {{time}} {{weekday}}")
        == "阿鲸和小明，2026年12月5日 09:07 星期六"
    )
    assert macros.fill("a\n{{trim}}\nb{{// 注释}}{{noop}}{{scenario}}") == "ab"
    assert macros.fill("{{setvar::n::1}}{{incvar::n}}{{addvar::n::3}}{{getvar::n}}") == "5"
    assert macros.fill("{{setvar::who::{{user}}}}{{getvar::who}}") == "小明"
    assert macros.fill("{{random::甲::甲}}{{random:乙,乙}}") == "甲乙"
    assert macros.fill("{{roll:1d1}}") == "1"
    assert macros.fill("{{whatever}}") == "{{whatever}}"


# -- laying out a chat ----------------------------------------------------------------------------------

NOW = time.time()


def row(n: int, text: str, *, mine: bool = False, name: str = "小明", **more: Any) -> dict[str, Any]:
    return {
        "id": n,
        "sender_id": "10001" if mine else "7",
        "sender_name": "阿鲸" if mine else name,
        "text": text,
        "segments": [],
        "sent_at": NOW - 600 + n,
        "from_self": mine,
        **more,
    }


CHAT = [row(1, "早呀"), row(2, "早，吃了没", mine=True), row(3, "吃了面")]
NEW = [row(4, "你呢？")]


def private(preset: ChatPreset | None, **more: Any) -> list[tuple[str, str]]:
    messages = build_private_prompt(
        persona="你是阿鲸，一只鲸鱼。", bot_name="阿鲸", context=CHAT, batch=NEW, preset=preset, **more
    )
    return [(m.role, m.content) for m in messages]


def test_without_a_preset_nothing_changes() -> None:
    plain = build_private_prompt(
        persona="你是阿鲸。", bot_name="阿鲸", context=CHAT, batch=NEW, memory="喜欢猫"
    )
    assert len(plain) == 2 and "之前的聊天：\n小明：早呀\n你（阿鲸）：早，吃了没" in plain[1].content


def test_a_private_chat_laid_out_as_the_preset_says() -> None:
    messages = private(made_up(), memory="喜欢吃面")
    roles = [r for r, _ in messages]
    assert roles == ["system", "system", "system", "user", "assistant", "user"]
    main, nest, background, *_ = (c for _, c in messages)
    assert main == "你是阿鲸，正在和小明说话。"  # comments and setvar leave nothing
    assert nest.startswith("你是阿鲸，一只鲸鱼。") and "QQ 私聊" in nest  # nest's persona and rules
    assert background.startswith("更早聊过的") and "喜欢吃面" in background  # where world info goes
    # The earlier chat as turns, hers as hers.
    assert messages[3] == ("user", "小明：早呀")
    assert messages[4] == ("assistant", "早，吃了没")
    last = messages[5][1]
    # The depth-1 item goes in before the last message (a system one inside the chat speaks as the user),
    # with the variable set above it; then the new message with nest's instructions; then the jailbreak.
    assert last.index("小明：吃了面") < last.index("今天下雨。") < last.index("新消息：\n小明：你呢？")
    assert last.index("只输出你要回的话，或 SKIP。") < last.index("保持阿鲸的样子。")
    # Off, never sent: the 文风 one; for 续写 only: never sent either.
    assert all("多用短句" not in c and "只在续写时发" not in c for _, c in messages)


def test_without_its_markers_nest_puts_its_own_parts_first_and_the_chat_last() -> None:
    items, notes = parse_import(preset_file(prompt("main", "开头"), prompt("end", "结尾", role="user")))
    assert any("没有开着的「聊天记录」" in n for n in notes)
    messages = private(ChatPreset(2, "简单", tuple(items)), people="小明喜欢猫")
    assert messages[0] == ("system", messages[0][1]) and messages[0][1].startswith("你是阿鲸，一只鲸鱼。")
    assert messages[0][1].endswith("小明喜欢猫")  # the background with nest's part, no slot for it
    assert messages[1] == ("system", "开头")
    assert messages[2] == ("user", "结尾\n小明：早呀")  # the chat after the preset's items
    assert messages[-1][0] == "user" and messages[-1][1].endswith("只输出你要回的话，或 SKIP。")


def test_a_group_chat_as_turns_with_who_said_what() -> None:
    context = [row(1, "有人吗", name="小红"), row(2, "在", mine=True), row(3, "阿鲸来玩", name="小明")]
    batch = [row(4, "阿鲸你在吗")]
    messages = build_prompt(
        persona="你是阿鲸。",
        bot_name="阿鲸",
        context=context,
        batch=batch,
        called={4},
        peers={},
        preset=made_up(),
    )
    turns = [(m.role, m.content) for m in messages if m.role != "system"]
    assert turns[0] == ("user", "小红：有人吗")
    assert turns[1] == ("assistant", "在")
    assert turns[2][0] == "user" and "【点到你】小明：阿鲸你在吗" in turns[2][1]
    assert "这批消息点到你了。" in turns[2][1]
    assert messages[0].content == "你是阿鲸，正在和小明说话。"  # {{user}}: the last one who spoke to her


async def test_a_companion_with_a_preset_answers_from_it(brain_world: BrainWorld) -> None:  # noqa: F811
    world = brain_world
    repo = ChatPresetRepo(world.db)
    items, notes = parse_import(MADE_UP)
    preset_id = await repo.create("测试预设", items, notes)
    await world.repo.update_bot("qq:10001", chat_preset_id=preset_id)
    await world.brain.load()
    world.providers["10001"].queue("在呢")
    await world.say("阿鲸你在吗")
    [decision] = await world.settle(1)
    assert decision["reply"] == "在呢"
    sent = world.providers["10001"].requests[0]
    assert sent[0].content == "你是阿鲸，正在和小明说话。"
    assert sent[1].content.startswith("你是阿鲸，说话很短。")
    assert "保持阿鲸的样子。" in sent[-1].content
    # Without one: as always.
    await world.repo.update_bot("qq:10001", chat_preset_id=None)
    await world.brain.load()
    world.providers["10001"].queue("又在")
    await world.say("阿鲸？")
    await world.settle(2)
    assert len(world.providers["10001"].requests[1]) == 2


# -- the API --------------------------------------------------------------------------------------------


async def import_file(world: ApiWorld, data: Any, name: str = "测试预设.json") -> Any:
    body = json.dumps(data, ensure_ascii=False).encode()
    return await world.http.post("/api/presets/import", params={"name": name}, content=body)


async def test_import_edit_pick_and_delete(api_world: ApiWorld) -> None:  # noqa: F811
    world = api_world
    response = await import_file(world, MADE_UP)
    assert response.status_code == 201, response.text
    view = response.json()
    assert view["name"] == "测试预设" and len(view["items"]) == 10 and view["notes"]
    preset_id = view["id"]
    # The same file again: a name of its own.
    again = (await import_file(world, MADE_UP)).json()
    assert again["name"] == "测试预设 (2)"
    refused = await import_file(world, {"type": "script", "content": "x"})
    assert refused.status_code == 422 and "酒馆助手" in refused.json()["detail"]
    assert (await world.http.post("/api/presets/import", content=b"{not json")).status_code == 422

    # Turn 文风 on and move it first.
    items = view["items"]
    style = next(i for i in items if i["identifier"] == "style") | {"enabled": True}
    rest = [i for i in items if i["identifier"] != "style"]
    patched = await world.http.patch(f"/api/presets/{preset_id}", json={"items": [style, *rest]})
    assert patched.status_code == 200, patched.text
    assert patched.json()["items"][0]["identifier"] == "style"
    assert world.state.brain.presets[preset_id].items[0].enabled
    wrong = await world.http.patch(f"/api/presets/{preset_id}", json={"items": [style | {"role": "x"}]})
    assert wrong.status_code == 422
    taken = await world.http.patch(f"/api/presets/{preset_id}", json={"name": "测试预设 (2)"})
    assert taken.status_code == 409

    # A companion picks it.
    assert (await world.patch_bot(WHALE, {"chat_preset_id": 999})).status_code == 400
    assert (await world.patch_bot(WHALE, {"chat_preset_id": preset_id})).status_code == 200
    assert world.bot(WHALE).chat_preset_id == preset_id
    listed = next(b for b in (await world.http.get("/api/bots")).json() if b["id"] == WHALE)
    assert listed["chat_preset_id"] == preset_id
    used = next(p for p in (await world.http.get("/api/presets")).json() if p["id"] == preset_id)
    assert used["used_by"] == [{"bot_id": WHALE, "bot": "阿鲸"}]
    busy = await world.http.delete(f"/api/presets/{preset_id}")
    assert busy.status_code == 409 and "阿鲸" in busy.json()["detail"]

    # Back to none, then it can go.
    assert (await world.patch_bot(WHALE, {"chat_preset_id": None})).status_code == 200
    assert world.bot(WHALE).chat_preset_id is None
    assert (await world.http.delete(f"/api/presets/{preset_id}")).status_code == 200
    assert preset_id not in world.state.brain.presets


async def test_a_new_preset_has_the_places_nest_fills(api_world: ApiWorld) -> None:  # noqa: F811
    response = await api_world.http.post("/api/presets", json={"name": "自己写的"})
    assert response.status_code == 201
    markers = [i["identifier"] for i in response.json()["items"] if i["marker"]]
    assert markers == ["charDescription", "worldInfoBefore", "chatHistory"]
