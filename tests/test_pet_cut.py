"""Cutting 桌宠 pose sheets into frames: any size of picture, a plain light ground or a transparent one, and
what looks wrong said in plain words. Every sheet here is drawn by code (no one's real pictures)."""

from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from nest.core import pet_cut

GROUND = (238, 238, 238, 255)


def little(
    draw: ImageDraw.ImageDraw, cx: int, feet: int, height: int, colour: str, *, arm: bool = False
) -> None:
    """A little figure: a round head on a body, feet at `feet`."""
    head = height // 3
    top = feet - height
    draw.ellipse((cx - head // 2, top, cx + head // 2, top + head), fill="#f5d0b0", outline="#222")
    draw.rectangle((cx - head // 2, top + head, cx + head // 2, feet), fill=colour, outline="#222")
    if arm:
        draw.rectangle((cx + head // 2, top - head // 2, cx + head // 2 + 8, top + head), fill=colour)


def sheet(
    size: tuple[int, int],
    rows: int,
    cols: int,
    *,
    heights: dict[int, int] | None = None,
    skip: tuple[int, ...] = (),
    ground: tuple[int, int, int, int] = GROUND,
    transparent: bool = False,
) -> Image.Image:
    width, height = size
    picture = Image.new("RGBA", size, (0, 0, 0, 0) if transparent else ground)
    draw = ImageDraw.Draw(picture)
    cell_w, cell_h = width // cols, height // rows
    for n in range(rows * cols):
        if n in skip:
            continue
        r, c = divmod(n, cols)
        tall = (heights or {}).get(n, int(cell_h * 0.7))
        little(draw, c * cell_w + cell_w // 2, r * cell_h + int(cell_h * 0.9), tall, "#d04070", arm=n == 1)
    return picture


STYLE = pet_cut.style_of("pixel")


@pytest.mark.parametrize("size", [(1536, 1024), (1216, 832), (1024, 1024), (1448, 1086)])
def test_any_size_of_picture_is_cut_into_its_cells(size: tuple[int, int]) -> None:
    cut = pet_cut.cut_sheet(sheet(size, 3, 4), 3, 4, ref=0, style=STYLE)
    assert len(cut.figures) == 12 and all(f is not None for f in cut.figures)
    assert cut.checks == [] and not cut.transparent
    frames = pet_cut.frames_of([f for f in cut.figures if f], cut.scale, STYLE)
    assert all(f.size == (STYLE.frame, STYLE.frame) for f in frames)
    # the standing reference is FIGURE pixels tall and stands on the baseline
    box = frames[0].getbbox()
    assert box is not None and box[3] == STYLE.baseline and abs((box[3] - box[1]) - STYLE.figure) <= 1


def test_every_cell_of_a_sheet_gets_the_reference_cells_factor() -> None:
    cut = pet_cut.cut_sheet(sheet((1536, 1024), 3, 4, heights={0: 200, 5: 100}), 3, 4, ref=0, style=STYLE)
    frames = pet_cut.frames_of([f for f in cut.figures if f], cut.scale, STYLE)
    tall = [f.getbbox() for f in frames]
    assert tall[0] and tall[5]
    assert abs((tall[5][3] - tall[5][1]) * 2 - (tall[0][3] - tall[0][1])) <= 3


def test_a_transparent_sheet_is_cut_by_its_opacity() -> None:
    picture = sheet((1216, 832), 2, 4, transparent=True)
    assert pet_cut.is_transparent(picture)
    assert not pet_cut.is_transparent(sheet((1216, 832), 2, 4))
    cut = pet_cut.cut_sheet(picture, 2, 4, ref=0, style=STYLE)
    assert cut.transparent and all(f is not None for f in cut.figures) and cut.checks == []


def test_a_light_coloured_figure_keeps_its_insides_on_a_transparent_sheet() -> None:
    picture = Image.new("RGBA", (800, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    for n in range(2):
        draw.rectangle((100 + n * 400, 100, 300 + n * 400, 350), fill=(238, 238, 238, 255))  # all ground-grey
    cut = pet_cut.cut_sheet(picture, 1, 2, ref=0, style=STYLE)
    assert all(f is not None and f.size == (201, 251) for f in cut.figures)


def test_an_empty_cell_and_a_dark_background_are_said() -> None:
    cut = pet_cut.cut_sheet(sheet((1536, 1024), 3, 4, skip=(7,)), 3, 4, ref=0, style=STYLE)
    assert cut.figures[7] is None
    assert any("第 8 格是空的" in c for c in cut.checks)
    dark = pet_cut.cut_sheet(sheet((1536, 1024), 3, 4, ground=(30, 30, 30, 255)), 3, 4, ref=0, style=STYLE)
    assert any("背景太暗" in c for c in dark.checks)


def test_a_background_that_is_not_plain_is_said() -> None:
    picture = sheet((1536, 1024), 3, 4)
    ImageDraw.Draw(picture).rectangle((1400, 900, 1536, 1024), fill=(120, 200, 120, 255))
    assert any("背景不够干净" in c for c in pet_cut.cut_sheet(picture, 3, 4, ref=0, style=STYLE).checks)


def test_a_figure_cut_by_the_edge_of_the_picture_is_said() -> None:
    picture = sheet((1536, 1024), 3, 4)
    ImageDraw.Draw(picture).rectangle((1500, 400, 1536, 600), fill="#d04070")  # runs off the right edge
    cut = pet_cut.cut_sheet(picture, 3, 4, ref=0, style=STYLE)
    assert any("被切掉了一块" in c for c in cut.checks)


def test_a_frame_that_jumps_is_said() -> None:
    cut = pet_cut.cut_sheet(sheet((1536, 1024), 3, 4, heights={3: 120}), 3, 4, ref=0, style=STYLE)
    actions = ["-", "walk", "walk", "walk", "walk", "walk", "walk", "walk", "walk", "greet", "greet", "greet"]
    found = pet_cut.jumps(actions, cut.figures)
    assert found == ["walk 第 3 帧跳了一下（大小差得多）", "walk 第 4 帧跳了一下（大小差得多）"]


def test_a_standing_pose_unlike_the_first_one_is_found() -> None:
    first = pet_cut.cut_sheet(sheet((1536, 1024), 3, 4), 3, 4, ref=0, style=STYLE).figures[0]
    same = pet_cut.cut_sheet(sheet((1216, 832), 3, 4), 3, 4, ref=0, style=STYLE).figures[0]
    other = Image.new("RGBA", (200, 120), (20, 160, 60, 255))
    assert first is not None and same is not None
    assert not pet_cut.unlike(same, first)
    assert pet_cut.unlike(other, first)


def test_small_separate_bits_are_dropped() -> None:
    picture = sheet((800, 400), 1, 2)
    ImageDraw.Draw(picture).text((330, 60), "z", fill="#222")  # a little Zzz beside the first one
    cut = pet_cut.cut_sheet(picture, 1, 2, ref=0, style=STYLE)
    clean = pet_cut.cut_sheet(sheet((800, 400), 1, 2), 1, 2, ref=0, style=STYLE)
    assert cut.figures[0] is not None and clean.figures[0] is not None
    assert cut.figures[0].size == clean.figures[0].size


def test_a_pack_has_its_meta_and_smooth_frames_are_bigger() -> None:
    smooth = pet_cut.style_of("smooth")
    cut = pet_cut.cut_sheet(sheet((1536, 1024), 3, 4), 3, 4, ref=0, style=smooth)
    frames = pet_cut.frames_of([f for f in cut.figures if f], cut.scale, smooth)
    assert frames[0].size == (336, 336)
    meta = pet_cut.meta_of(
        {"idle": frames[:1], "walk": frames[1:9]}, smooth, name="阿鲸", label="画的 · 手绘"
    )
    assert meta["rendering"] == "smooth" and meta["baseline"] == 324 and meta["figure"] == 252
    assert meta["actions"] == {
        "idle": {"file": "idle.png", "frames": 1, "fps": 2, "loop": True},
        "walk": {"file": "walk.png", "frames": 8, "fps": 10, "loop": True},
    }
    assert pet_cut.strip(frames[1:9], smooth).size == (336 * 8, 336)
