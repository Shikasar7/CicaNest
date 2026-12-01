"""在 app 里画桌宠: sheet 1 first and settled, the rest drawn from it, cut into a pack, put on the desktop as
nest's own plugin pet; failures stop the rest of the set; your own sheets; frames left out. The 画法 is a fake
Codex that draws code-made sheets (no one's real pictures)."""

from __future__ import annotations

import base64
import io
import json
import re
from collections.abc import Sequence
from typing import Any

from PIL import Image

from nest.core.pet_art import LIKENESS_REST, SHEETS
from nest.llm.base import ProviderError
from nest.llm.runtime import ProviderRuntime
from nest.storage.bots import ProviderConfig
from tests.fakes.llm import FakeProvider
from tests.helpers import eventually
from tests.test_bot_settings_api import WHALE, World, world  # noqa: F401 (fixture)
from tests.test_pet_cut import sheet
from tests.test_stickers import picture

AVATAR = picture("blue", size=96)
FRAMES = sum(1 for s in SHEETS for a, _ in s.cells if a != "-")


def png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class Painter(FakeProvider):
    """Draws the sheet it is asked for (rows × columns read from the prompt); `fail_on`: the sheets (by their
    row count and first words) it cannot draw."""

    def __init__(self) -> None:
        super().__init__(name="painter", default="")
        self.drawn: list[tuple[str, tuple[str, ...]]] = []
        self.fail_on: set[str] = set()

    async def draw(self, prompt: str, images: Sequence[str] = ()) -> bytes:
        self.drawn.append((prompt, tuple(images)))
        if any(word in prompt for word in self.fail_on):
            raise ProviderError("额度用完了", retryable=False)
        found = re.search(r"排成 (\d+) 行 (\d+) 列", prompt)
        assert found
        rows, cols = int(found[1]), int(found[2])
        return png(sheet((1536, 1024), rows, cols))


async def painter(w: World) -> Painter:
    provider = Painter()
    config = ProviderConfig(id="painter", kind="codex", base_url="http://x", model="p")
    await w.state.repo.upsert_provider(config)
    w.state.providers.runtimes["painter"] = ProviderRuntime(config, provider, w.state.repo.record_llm_call)
    return provider


async def new_art(w: World, **body: Any) -> dict[str, Any]:
    response = await w.http.post("/api/pet-art", json={"bot_id": WHALE, **body})
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


async def art(w: World, art_id: int) -> dict[str, Any]:
    return (await w.http.get(f"/api/pet-art/{art_id}")).json()  # type: ignore[no-any-return]


async def settled(w: World, art_id: int, positions: Sequence[int]) -> dict[str, Any]:
    async def check() -> dict[str, Any] | None:
        found = await art(w, art_id)
        states = {s["position"]: s["state"] for s in found["sheets"]}
        return found if all(states[p] in ("done", "failed", "paused") for p in positions) else None

    return await eventually(check, timeout=60)  # type: ignore[no-any-return]


async def drawn_art(w: World) -> tuple[Painter, dict[str, Any]]:
    provider = await painter(w)
    await w.http.put(f"/api/bots/{WHALE}/avatar/custom", content=AVATAR)
    made = await new_art(w)
    assert (
        await w.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    ).status_code == 200
    await settled(w, made["id"], [1])
    assert (await w.http.put(f"/api/pet-art/{made['id']}/approve", json={})).status_code == 200
    assert (
        await w.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    ).status_code == 200
    return provider, await settled(w, made["id"], [1, 2, 3, 4, 5])


async def test_nothing_is_drawn_without_a_painter_or_her_picture(world: World) -> None:  # noqa: F811
    overview = (await world.http.get("/api/pet-art")).json()
    assert not overview["painting"]["ready"] and "画图" in overview["painting"]["why"]
    made = await new_art(world)
    assert made["label"] == "画的 · 像素" and [s["state"] for s in made["sheets"]] == ["empty"] * 5
    refused = await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    assert refused.status_code == 409 and "复制规则" in refused.json()["detail"]
    await painter(world)
    refused = await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    assert refused.status_code == 409 and "头像" in refused.json()["detail"]


async def test_sheet_one_comes_first_and_the_rest_are_drawn_from_it(world: World) -> None:  # noqa: F811
    provider = await painter(world)
    await world.http.put(f"/api/bots/{WHALE}/avatar/custom", content=AVATAR)
    made = await new_art(world, rendering="smooth", extra="穿冬装")
    first = await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    assert first.status_code == 200 and first.json()["queued"] == 1  # only sheet 1 until it is settled
    done = await settled(world, made["id"], [1])
    one = done["sheets"][0]
    assert (
        one["state"] == "done" and one["painter"] == "codex" and one["checks"] == [] and not one["approved"]
    )
    assert done["ready"] and done["actions"]["idle"]["frames"] == 1 and done["actions"]["wave"]["frames"] == 2
    prompt, images = provider.drawn[0]
    assert (
        "排成 3 行 4 列" in prompt and "另外：穿冬装" in prompt and "线条干净" in prompt and len(images) == 1
    )

    early = await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": [2]})
    assert early.status_code == 409 and "第一张" in early.json()["detail"]
    assert (await world.http.put(f"/api/pet-art/{made['id']}/approve", json={})).status_code == 200
    rest = await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    assert rest.json()["queued"] == 4
    done = await settled(world, made["id"], [1, 2, 3, 4, 5])
    assert all(s["state"] == "done" for s in done["sheets"]), done["sheets"]
    assert sum(a["frames"] for a in done["actions"].values()) == FRAMES == 52
    assert len(done["actions"]) == 24 and done["actions"]["walk"]["frames"] == 8
    # sheets 2–5: sheet 1 first (a 画法 that takes one picture takes that one), her picture second
    for prompt, images in provider.drawn[1:]:
        assert LIKENESS_REST in prompt and len(images) == 2
    sheet_one = (await world.http.get(f"/api/pet-art/{made['id']}/files/sheets/1.png")).content
    assert base64.b64decode(provider.drawn[1][1][0].split(",", 1)[1]) != b""
    assert Image.open(io.BytesIO(sheet_one)).size == (1536, 1024)
    frame = Image.open(
        io.BytesIO((await world.http.get(f"/api/pet-art/{made['id']}/files/draft/walk.png")).content)
    )
    assert frame.size == (336 * 8, 336)


async def test_on_the_desktop_as_her_own_plugin_pet(world: World) -> None:  # noqa: F811
    _, done = await drawn_art(world)
    listed = (await world.http.get("/api/pet-plugins")).json()["plugins"]
    assert listed == []  # not on the desktop until 「放到桌面上」
    assert (await world.http.post(f"/api/pet-art/{done['id']}/publish")).status_code == 200
    listed = (await world.http.get("/api/pet-plugins")).json()["plugins"]
    (entry,) = listed
    name = world.state.brain.bots[WHALE].name
    assert (
        entry["id"] == f"nest.pet-{done['id']}"
        and entry["bots"] == [WHALE]
        and entry["version"].startswith("1-")
    )
    (item,) = entry["items"]
    assert (
        item["kind"] == "pet"
        and item["for"] == name
        and "pet.json" in item["files"]
        and "idle.png" in item["files"]
    )
    got = await world.http.get(f"/api/pet-plugins/{entry['id']}/file", params={"path": "pet/pet.json"})
    meta = json.loads(base64.b64decode(got.json()["data"]))
    assert meta["name"] == name and meta["label"] == "画的 · 像素" and meta["frame"] == 112
    assert len(meta["actions"]) == 24
    idle = await world.http.get(f"/api/pet-plugins/{entry['id']}/file", params={"path": "pet/idle.png"})
    assert Image.open(io.BytesIO(base64.b64decode(idle.json()["data"]))).size == (112, 112)
    sneaky = await world.http.get(f"/api/pet-plugins/{entry['id']}/file", params={"path": "../sheets/1.png"})
    assert sneaky.status_code == 404

    # drawing again does not change her there; 「放到桌面上」 again does, with a new version
    await world.http.patch(f"/api/pet-art/{done['id']}/sheets/1", json={"dropped": [4]})
    assert (await art(world, done["id"]))["actions"]["talk"]["frames"] == 1
    got = await world.http.get(f"/api/pet-plugins/{entry['id']}/file", params={"path": "pet/pet.json"})
    assert json.loads(base64.b64decode(got.json()["data"]))["actions"]["talk"]["frames"] == 2
    await world.http.post(f"/api/pet-art/{done['id']}/publish")
    again = (await world.http.get("/api/pet-plugins")).json()["plugins"][0]
    assert again["version"].startswith("2-")

    assert (await world.http.delete(f"/api/pet-art/{done['id']}")).status_code == 200
    assert (await world.http.get("/api/pet-plugins")).json()["plugins"] == []


async def test_a_sheet_that_fails_stops_the_rest_of_its_set(world: World) -> None:  # noqa: F811
    provider = await painter(world)
    await world.http.put(f"/api/bots/{WHALE}/avatar/custom", content=AVATAR)
    made = await new_art(world)
    await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    await settled(world, made["id"], [1])
    await world.http.put(f"/api/pet-art/{made['id']}/approve", json={})
    provider.fail_on = {"排成 3 行 4 列，每格一个，从左到右、从上到下依次是：\n第 1 格：参考站姿"}  # sheet 2
    await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    done = await settled(world, made["id"], [2, 3, 4, 5])
    states = [s["state"] for s in done["sheets"]]
    assert states == ["done", "failed", "paused", "paused", "paused"], states
    assert "额度用完了" in done["sheets"][1]["error"]
    assert len(provider.drawn) == 2  # not hit again and again
    provider.fail_on = set()
    again = await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": "missing"})
    assert again.json()["queued"] == 4


async def test_your_own_sheet_is_cut_and_locked(world: World) -> None:  # noqa: F811
    _, done = await drawn_art(world)
    own = png(sheet((1216, 832), 2, 4, transparent=True))
    response = await world.http.put(f"/api/pet-art/{done['id']}/sheets/3", content=own)
    assert response.status_code == 200, response.text
    three = response.json()["sheets"][2]
    assert (
        three["source"] == "upload"
        and three["locked"]
        and three["painter"] == ""
        and three["state"] == "done"
    )
    assert response.json()["actions"]["sleep"]["frames"] == 2
    bad = await world.http.put(f"/api/pet-art/{done['id']}/sheets/3", content=b"not a picture")
    assert bad.status_code == 409 and "认不出" in bad.json()["detail"]
    # 「全部重画」 leaves it, and the settled sheet 1
    redraw = await world.http.post(f"/api/pet-art/{done['id']}/draw", json={"sheets": "all"})
    assert redraw.json()["queued"] == 3


async def test_frames_left_out_and_the_rules_to_copy(world: World) -> None:  # noqa: F811
    _, done = await drawn_art(world)
    walk = await world.http.patch(f"/api/pet-art/{done['id']}/sheets/2", json={"dropped": [3]})
    assert walk.status_code == 409 and "走路" in walk.json()["detail"]
    kept = await world.http.patch(f"/api/pet-art/{done['id']}/sheets/4", json={"dropped": [1, 11]})
    assert kept.status_code == 200
    actions = kept.json()["actions"]
    assert actions["shy"]["frames"] == 1 and "surprised" not in actions
    rules = (await world.http.get(f"/api/pet-art/{done['id']}/sheets/2/prompt")).json()["prompt"]
    assert "第 2 格：侧身朝右走路" in rules and "先给定好的第一张姿势表" in rules
    zipped = await world.http.get(f"/api/pet-art/{done['id']}/plugin", params={"author": "Tester"})
    assert zipped.status_code == 200 and zipped.headers["content-type"] == "application/zip"


async def test_a_full_body_picture_is_drawn_from_instead_of_her_avatar(world: World) -> None:  # noqa: F811
    provider = await painter(world)
    made = await new_art(world)
    body = picture("green", size=200)
    assert (await world.http.put(f"/api/pet-art/{made['id']}/ref", content=body)).json()["has_ref"]
    await world.http.post(f"/api/pet-art/{made['id']}/draw", json={"sheets": [1]})
    await settled(world, made["id"], [1])
    sent = base64.b64decode(provider.drawn[0][1][0].split(",", 1)[1])
    assert Image.open(io.BytesIO(sent)).getpixel((0, 0))[:3] == (0, 128, 0)
