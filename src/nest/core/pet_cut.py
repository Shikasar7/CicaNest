"""Cutting 桌宠 pose sheets into frames (在 app 里画桌宠, and desktop/scripts/pet/make_pack.py by hand).

A sheet is one picture with several poses of the same character in a grid, on a plain light background or
already transparent (a ComfyUI workflow that takes the background out). Each cell becomes one frame: the
background is taken out from the edges inwards (not needed when the picture is transparent), small separate
bits (a drawn "Zzz", sparkles) are dropped — the desktop app draws those — then the figure is scaled, stood
on the baseline and centred on her lower body (so a raised arm or a swinging twin-tail does not shift her).
Pixel style: frames are reduced to a real pixel grid and share one palette per sheet, which also evens out
small colour differences between frames.

Every figure of a sheet gets one factor: the one that makes its reference cell (a standing pose) `figure`
pixels tall. No size of picture is assumed: the cuts are found where the sheet is blank.

What looks wrong (a cell with nobody in it, a figure cut by its cell, a background that is not plain, a frame
that jumps) is said in `Cut.checks`, in plain Chinese, for the person to decide on.
"""

from __future__ import annotations

import io
from collections import deque
from dataclasses import dataclass, field
from itertools import pairwise

from PIL import Image, ImageChops

# Sizes per rendering style: "pixel" is reduced to a real pixel grid; "smooth" (a hand-drawn skin) keeps its
# lines and is drawn smoothly scaled.
SIZES = {"pixel": (112, 84), "smooth": (336, 252)}  # frame, a standing figure's height
FOOTING = 0.25  # she is centred on the bottom quarter of her figure (skirt hem and feet)
BACKGROUND_TOLERANCE = 38  # how far from the corner colour still counts as background
HOLE_TOLERANCE = 7  # a closed-in patch is background only when it is that very colour
SPECK_SHARE = 0.02  # parts smaller than this share of the main figure are dropped
ALPHA_SOLID = 128  # a transparent sheet: what is at least this opaque is drawn
# MAXCOVERAGE keeps small accent colours (eyes, earrings) that MEDIANCUT folds into the big greys.
COLOURS = 32
PALETTE_METHOD = Image.Quantize.MAXCOVERAGE
# Frame rate and looping per action; actions not listed play at 6 fps and loop.
PLAY: dict[str, dict[str, float | bool]] = {
    "idle": {"fps": 2, "loop": True},
    "blink": {"fps": 10, "loop": False},
    "smile": {"fps": 1, "loop": True},
    "talk": {"fps": 4, "loop": True},
    "think": {"fps": 1.5, "loop": True},
    "happy": {"fps": 3, "loop": True},
    "shy": {"fps": 1.5, "loop": True},
    "pout": {"fps": 3, "loop": False},
    "peek": {"fps": 2.5, "loop": False},
    "greet": {"fps": 4, "loop": True},
    "walk": {"fps": 10, "loop": True},
    "wave": {"fps": 5, "loop": True},
    "surprised": {"fps": 1, "loop": True},
    "sit": {"fps": 1, "loop": True},
    "yawn": {"fps": 1, "loop": False},
    "sleep": {"fps": 0.7, "loop": True},
    "wake": {"fps": 1, "loop": False},
    "stretch": {"fps": 1, "loop": False},
    "lifted": {"fps": 2, "loop": True},
    "headpat": {"fps": 3, "loop": True},
    "patted": {"fps": 1.2, "loop": True},
    "work": {"fps": 2, "loop": True},
    "raise": {"fps": 3, "loop": True},
    "sad": {"fps": 1, "loop": True},
}
JUMP = 0.22  # two frames of one action whose heights differ by more than this share: it jumps
UNLIKE_SHAPE = 0.3  # a sheet's standing pose this much wider or narrower than the first sheet's idle
UNLIKE_COLOUR = 60  # … or this far from its average colour (0–441)


@dataclass(frozen=True)
class Style:
    rendering: str = "pixel"
    frame: int = 112  # pixels of one frame, square: room above her for a raised arm
    figure: int = 84  # a standing figure's height in a frame
    holes: float = 0.0  # cut closed-in background patches of at least this share of her; 0: none

    @property
    def baseline(self) -> int:  # where the feet stand
        return self.frame - self.frame // 28


def style_of(rendering: str, holes: float = 0.0) -> Style:
    rendering = rendering if rendering in SIZES else "pixel"
    frame, figure = SIZES[rendering]
    return Style(rendering, frame, figure, holes)


@dataclass
class Cut:
    """One sheet cut: each cell's figure (cropped, not scaled; None when the cell is empty), the factor that
    scales them, and what looks wrong."""

    figures: list[Image.Image | None]
    scale: float
    transparent: bool
    checks: list[str] = field(default_factory=list)


# -- the background -----------------------------------------------------------------------------------------


def _close(a: tuple[int, ...], b: tuple[int, ...], tolerance: int) -> bool:
    return sum(abs(x - y) for x, y in zip(a[:3], b[:3], strict=False)) <= tolerance * 3


def is_transparent(sheet: Image.Image) -> bool:
    """Whether the picture already has no background: its four corners are see-through."""
    if sheet.mode not in ("RGBA", "LA", "PA") and not (sheet.mode == "P" and "transparency" in sheet.info):
        return False
    alpha = sheet.convert("RGBA").getchannel("A")
    width, height = alpha.size
    corners = [(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)]
    return all(alpha.getpixel(c) == 0 for c in corners)  # type: ignore[comparison-overlap]


def cut_background(cell: Image.Image, holes: float = 0.0) -> Image.Image:
    """Transparent where the background reaches from the edges (inside white, like an apron, stays; with
    `holes`, larger patches of exactly the background inside her outline go too)."""
    image = cell.convert("RGBA")
    width, height = image.size
    pixels = image.load()
    assert pixels is not None
    corner = pixels[0, 0]
    seen = bytearray(width * height)
    queue: deque[tuple[int, int]] = deque()
    for x in range(width):
        queue.extend(((x, 0), (x, height - 1)))
    for y in range(height):
        queue.extend(((0, y), (width - 1, y)))
    while queue:
        x, y = queue.popleft()
        if not (0 <= x < width and 0 <= y < height) or seen[y * width + x]:
            continue
        seen[y * width + x] = 1
        if not _close(pixels[x, y], corner, BACKGROUND_TOLERANCE):
            continue
        pixels[x, y] = (0, 0, 0, 0)
        queue.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    if holes:
        cut_holes(image, corner, holes)
    return image


def cut_holes(image: Image.Image, corner: tuple[int, ...], share: float) -> None:
    """Background closed in by her outline (between an arm or a long curl and her body)."""
    width, height = image.size
    pixels = image.load()
    assert pixels is not None
    figure = sum(1 for a in image.getchannel("A").get_flattened_data() if a)
    seen = bytearray(width * height)
    for start in range(width * height):
        sx, sy = start % width, start // width
        if seen[start] or pixels[sx, sy][3] == 0 or not _close(pixels[sx, sy], corner, HOLE_TOLERANCE):
            continue
        seen[start] = 1
        patch = [(sx, sy)]
        for x, y in patch:  # grows while it is gone through
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if not (0 <= nx < width and 0 <= ny < height) or seen[ny * width + nx]:
                    continue
                value = pixels[nx, ny]
                if value[3] and _close(value, corner, HOLE_TOLERANCE):
                    seen[ny * width + nx] = 1
                    patch.append((nx, ny))
        if len(patch) >= figure * share:
            for x, y in patch:
                # and the soft edge between it and her outline
                for nx in range(x - 1, x + 2):
                    for ny in range(y - 1, y + 2):
                        if 0 <= nx < width and 0 <= ny < height:
                            value = pixels[nx, ny]
                            if value[3] and _close(value, corner, BACKGROUND_TOLERANCE):
                                pixels[nx, ny] = (0, 0, 0, 0)
                pixels[x, y] = (0, 0, 0, 0)


def solid(cell: Image.Image) -> Image.Image:
    """A cell of a transparent sheet: what is barely there (a soft halo) goes."""
    image = cell.convert("RGBA")
    alpha = image.getchannel("A").point(lambda a: a if a >= ALPHA_SOLID // 4 else 0)
    image.putalpha(alpha)
    return image


def keep_main(image: Image.Image) -> Image.Image:
    """Only the parts of the figure big enough to belong to it."""
    width, height = image.size
    alpha = image.getchannel("A").load()
    assert alpha is not None
    label = [0] * (width * height)
    sizes: dict[int, int] = {}
    current = 0
    for start in range(width * height):
        sx, sy = start % width, start // width
        if label[start] or alpha[sx, sy] == 0:
            continue
        current += 1
        count = 0
        stack = [start]
        label[start] = current
        while stack:
            index = stack.pop()
            count += 1
            x, y = index % width, index // width
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < width and 0 <= ny < height:
                    n = ny * width + nx
                    if not label[n] and alpha[nx, ny] != 0:
                        label[n] = current
                        stack.append(n)
        sizes[current] = count
    if not sizes:
        return image
    biggest = max(sizes.values())
    keep = {part for part, size in sizes.items() if size >= biggest * SPECK_SHARE}
    out = image.copy()
    pixels = out.load()
    assert pixels is not None
    for index, part in enumerate(label):
        if part and part not in keep:
            pixels[index % width, index // width] = (0, 0, 0, 0)
    return out


# -- the grid -----------------------------------------------------------------------------------------------


def blank_lines(drawn: Image.Image) -> list[bool]:
    """Which pixel columns of a mask have nothing drawn in them."""
    squeezed = drawn.resize((drawn.width, 1), Image.Resampling.BOX)
    return [value == 0 for value in squeezed.get_flattened_data()]


def cuts(blank: list[bool], parts: int) -> list[int]:
    """Where to cut a line of `parts` cells: the middle of the widest blank stretch near each even cut (a jump
    or a raised hand reaches over the even one), else the even one."""
    size = len(blank)
    found = [0]
    for n in range(1, parts):
        even = n * size // parts
        reach = size // parts // 4
        best = (0, even)
        start = None
        for at in range(even - reach, even + reach + 1):
            if at < even + reach and blank[at]:
                start = at if start is None else start
                continue
            if start is not None:
                best = max(best, (at - start, (start + at) // 2))
                start = None
        found.append(best[1])
    return [*found, size]


def drawn_mask(sheet: Image.Image, transparent: bool) -> Image.Image:
    """255 where something is drawn: by its opacity, or by how far it is from the corner colour."""
    if transparent:
        return sheet.convert("RGBA").getchannel("A").point(lambda a: 255 if a >= ALPHA_SOLID else 0)
    picture = sheet.convert("RGB")
    corner = Image.new("RGB", picture.size, picture.getpixel((0, 0)))
    away = ImageChops.difference(picture, corner).convert("L")
    return away.point(lambda v: 255 if v > BACKGROUND_TOLERANCE else 0)


def cells(sheet: Image.Image, rows: int, cols: int, transparent: bool | None = None) -> list[Image.Image]:
    """The sheet's cells, row by row."""
    if transparent is None:
        transparent = is_transparent(sheet)
    drawn = drawn_mask(sheet, transparent)
    lines = cuts(blank_lines(drawn.transpose(Image.Transpose.TRANSPOSE)), rows)
    found = []
    for top, bottom in pairwise(lines):
        across = cuts(blank_lines(drawn.crop((0, top, drawn.width, bottom))), cols)
        found += [sheet.crop((left, top, right, bottom)) for left, right in pairwise(across)]
    return found


def figure_in(cell: Image.Image, transparent: bool, holes: float = 0.0) -> tuple[Image.Image | None, bool]:
    """The figure in a cell, cropped to it (None when there is nobody), and whether it runs into the cell's
    border (cut by the grid, or by the picture's edge)."""
    cleaned = keep_main(solid(cell) if transparent else cut_background(cell, holes))
    box = cleaned.getbbox()
    if not box:
        return None, False
    edge = box[0] == 0 or box[1] == 0 or box[2] == cell.width or box[3] == cell.height
    return cleaned.crop(box), edge


def figure_of(cell: Image.Image, transparent: bool, holes: float = 0.0) -> Image.Image | None:
    """The figure in a cell, cropped to it; None when there is nobody."""
    return figure_in(cell, transparent, holes)[0]


def _background_checks(sheet: Image.Image) -> list[str]:
    picture = sheet.convert("RGB")
    width, height = picture.size
    corners = [
        picture.getpixel(c) for c in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1))
    ]
    found = []
    if any(not _close(c, corners[0], BACKGROUND_TOLERANCE // 2) for c in corners[1:]):  # type: ignore[arg-type]
        found.append("背景不够干净（四个角的颜色不一样），抠图可能会留白边")
    elif sum(corners[0][:3]) / 3 < 150:  # type: ignore[index]
        found.append("背景太暗了，规则要浅色纯底，抠图可能不准")
    return found


def cut_sheet(sheet: Image.Image, rows: int, cols: int, *, ref: int | None, style: Style) -> Cut:
    """Cut one sheet. `ref`: the cell of a standing pose that sets the size (None: the tallest figure)."""
    transparent = is_transparent(sheet)
    found = [figure_in(cell, transparent, style.holes) for cell in cells(sheet, rows, cols, transparent)]
    figures = [f for f, _ in found]
    checks = [] if transparent else _background_checks(sheet)
    empty = [n + 1 for n, f in enumerate(figures) if f is None]
    if empty:
        checks.append(f"第 {'、'.join(map(str, empty))} 格是空的：可能有两个连在一起了，或者少画了")
    cut = [n + 1 for n, (_, edge) in enumerate(found) if edge]
    if cut:
        checks.append(f"第 {'、'.join(map(str, cut))} 格的她好像被切掉了一块")
    standing = figures[ref] if ref is not None and ref < len(figures) else None
    if standing is None:
        present = [f for f in figures if f is not None]
        standing = max(present, key=lambda f: f.height) if present else None
    scale = style.figure / standing.height if standing is not None else 1.0
    return Cut(figures, scale, transparent, checks)


# -- frames -------------------------------------------------------------------------------------------------


def footing_centre(figure: Image.Image) -> float:
    """Where her lower body is, across: the middle of what is drawn in the bottom quarter."""
    top = int(figure.height * (1 - FOOTING))
    box = figure.crop((0, top, figure.width, figure.height)).getchannel("A").getbbox()
    return (box[0] + box[2]) / 2 if box else figure.width / 2


def palette_of(figures: list[Image.Image]) -> Image.Image:
    """A palette from the figures' opaque pixels only (empty space would pull it towards black)."""
    pixels = [p[:3] for f in figures for p in f.get_flattened_data() if p[3]]
    if not pixels:
        pixels = [(0, 0, 0)]
    width = 1024
    height = max(1, -(-len(pixels) // width))
    pixels += [pixels[-1]] * (width * height - len(pixels))
    strip = Image.new("RGB", (width, height))
    strip.putdata(pixels)
    return strip.quantize(colors=COLOURS, method=PALETTE_METHOD)


def placed(figure: Image.Image, style: Style) -> Image.Image:
    """A figure on its frame: feet on the baseline, lower body in the middle."""
    frame = Image.new("RGBA", (style.frame, style.frame), (0, 0, 0, 0))
    left = round(style.frame / 2 - footing_centre(figure))
    frame.paste(figure, (left, style.baseline - figure.height), figure)
    return frame


def frames_of(figures: list[Image.Image], scale: float, style: Style) -> list[Image.Image]:
    """One sheet's figures scaled by its factor onto frames; pixel style: on a real pixel grid, with one
    palette for the sheet (one shared by many sheets drifts towards what most of them have)."""
    small = []
    for figure in figures:
        size = (max(1, round(figure.width * scale)), max(1, round(figure.height * scale)))
        if style.rendering == "smooth":
            small.append(figure.resize(size, Image.Resampling.LANCZOS))
            continue
        reduced = figure.resize(size, Image.Resampling.BOX)
        reduced.putalpha(reduced.getchannel("A").point(lambda a: 255 if a >= ALPHA_SOLID else 0))
        small.append(reduced)
    if style.rendering == "smooth" or not small:
        return [placed(f, style) for f in small]
    palette = palette_of(small)
    out = []
    for f in small:
        coloured = f.convert("RGB").quantize(palette=palette, dither=Image.Dither.NONE).convert("RGBA")
        coloured.putalpha(f.getchannel("A"))
        out.append(placed(coloured, style))
    return out


def jumps(actions: list[str], figures: list[Image.Image | None]) -> list[str]:
    """Neighbouring frames of one action whose sizes differ a lot (same sheet, so the same scale)."""
    found = []
    count: dict[str, int] = {}
    previous: tuple[str, Image.Image] | None = None
    for action, figure in zip(actions, figures, strict=False):
        if action in ("", "-"):
            previous = None
            continue
        count[action] = count.get(action, 0) + 1
        if figure is None:
            previous = None
            continue
        if previous is not None and previous[0] == action:
            before = previous[1].height
            if abs(figure.height - before) > before * JUMP:
                found.append(f"{action} 第 {count[action]} 帧跳了一下（大小差得多）")
        previous = (action, figure)
    return found


def _average(figure: Image.Image) -> tuple[float, float, float]:
    pixels = [p for p in figure.convert("RGBA").get_flattened_data() if p[3] >= ALPHA_SOLID]
    if not pixels:
        return (0.0, 0.0, 0.0)
    n = len(pixels)
    return (sum(p[0] for p in pixels) / n, sum(p[1] for p in pixels) / n, sum(p[2] for p in pixels) / n)


def unlike(standing: Image.Image, first: Image.Image) -> bool:
    """Whether a sheet's standing pose looks unlike the first sheet's idle: another shape or other colours."""
    ratio = (standing.width / standing.height) / max(first.width / first.height, 1e-6)
    if abs(ratio - 1) > UNLIKE_SHAPE:
        return True
    a, b = _average(standing), _average(first)
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True)) ** 0.5 > UNLIKE_COLOUR


# -- the pack -----------------------------------------------------------------------------------------------


def strip(frames: list[Image.Image], style: Style) -> Image.Image:
    sheet = Image.new("RGBA", (style.frame * len(frames), style.frame), (0, 0, 0, 0))
    for n, frame in enumerate(frames):
        sheet.paste(frame, (n * style.frame, 0))
    return sheet


def meta_of(
    actions: dict[str, list[Image.Image]], style: Style, *, name: str, label: str
) -> dict[str, object]:
    """pet.json for these actions."""
    listed: dict[str, object] = {}
    for action, images in actions.items():
        play = PLAY.get(action, {"fps": 6, "loop": True})
        listed[action] = {"file": f"{action}.png", "frames": len(images), **play}
    return {
        "name": name,
        "label": label,
        "rendering": style.rendering,
        "frame": style.frame,
        "baseline": style.baseline,
        "figure": style.figure,
        "actions": listed,
    }


def preview(frames: list[Image.Image], style: Style) -> Image.Image:
    """Every frame side by side on a dark ground; pixel style three times as big."""
    picture = Image.new("RGBA", (style.frame * max(1, len(frames)), style.frame), (40, 44, 52, 255))
    for n, frame in enumerate(frames):
        picture.paste(frame, (n * style.frame, 0), frame)
    zoom = 3 if style.rendering == "pixel" else 1
    return picture.resize((picture.width * zoom, picture.height * zoom), Image.Resampling.NEAREST)


def png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()
