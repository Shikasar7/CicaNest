"""聊天背景: picking one of the chat window's styles, or uploading a picture of one's own."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from nest.api.routes_backdrop import MAX_BYTES
from tests.test_avatars import JPEG, PNG, SVG
from tests.test_watches import QUIET, World, running

URL = "/api/chat-backdrop"


@pytest.fixture
async def world(tmp_path: Path) -> AsyncIterator[World]:
    async with running(tmp_path, QUIET) as w:
        yield w


def changes(world: World) -> int:
    return sum(1 for kind, data in world.events if kind == "system" and data.get("change") == "backdrop")


async def test_the_dots_until_something_else_is_picked(world: World) -> None:
    response = await world.http.get(URL)
    assert response.json() == {"style": "dots", "veil": 20, "picture": None}

    response = await world.http.put(URL, json={"style": "clouds"})
    assert response.status_code == 200 and response.json()["style"] == "clouds"
    response = await world.http.put(URL, json={"veil": 45})
    assert response.json() == {"style": "clouds", "veil": 45, "picture": None}
    assert (await world.http.get(URL)).json()["style"] == "clouds"
    assert changes(world) == 2

    assert (await world.http.put(URL, json={"style": "lines"})).status_code == 422
    assert (await world.http.put(URL, json={"veil": 95})).status_code == 422
    assert (await world.http.put(URL, json={"style": "picture"})).status_code == 409


async def test_a_picture_of_ones_own_is_the_background_until_it_is_taken_away(world: World) -> None:
    assert (await world.http.get(f"{URL}/picture")).status_code == 404
    response = await world.http.put(f"{URL}/picture", content=PNG)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["style"] == "picture" and view["picture"] is not None
    picture = await world.http.get(f"{URL}/picture")
    assert picture.content == PNG and picture.headers["content-type"] == "image/png"

    await world.http.put(f"{URL}/picture", content=JPEG)
    picture = await world.http.get(f"{URL}/picture")
    assert picture.content == JPEG and picture.headers["content-type"] == "image/jpeg"
    assert (await world.http.put(f"{URL}/picture", content=SVG)).status_code == 415
    too_big = b"\xff\xd8\xff" + b"0" * MAX_BYTES
    assert (await world.http.put(f"{URL}/picture", content=too_big)).status_code == 413

    # A style for a while, then the picture again: it was kept.
    await world.http.put(URL, json={"style": "night"})
    assert (await world.http.put(URL, json={"style": "picture"})).json()["style"] == "picture"

    response = await world.http.delete(f"{URL}/picture")
    assert response.status_code == 200 and response.json() == {"style": "dots", "veil": 20, "picture": None}
    assert (await world.http.get(f"{URL}/picture")).status_code == 404


async def test_a_picture_that_went_missing_leaves_the_default(world: World) -> None:
    await world.http.put(f"{URL}/picture", content=PNG)
    (world.state.settings.data_dir / "me" / "backdrop").unlink()
    assert (await world.http.get(URL)).json()["style"] == "dots"
