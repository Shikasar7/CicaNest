"""Make a 桌宠 sprite pack from generated sheets (伙伴模式), by hand.

The cutting itself is nest's (src/nest/core/pet_cut.py, also used by 「形象 → 桌宠」 in the app): a sheet is
one picture with several poses of the same character on a plain light background (or a transparent one),
laid out in a grid; each cell becomes one frame. See that module for how.

Each sheet may draw her at another size: --scale-ref names the cell (0-based, row by row) of a standing pose
in that sheet, which is scaled to a standing figure's height; every cell of the sheet gets the same factor.
Without it, the sheet's tallest figure is used.

    uv run python desktop/scripts/pet/make_pack.py --out <pack dir> --name 阿鲸 \\
        --sheet sheet.png --grid 2x4 --frames idle,blink,wave,sleep,walk,walk,walk,walk \\
        [--scale-ref 0] [--sheet ...]

A cell whose action is "-" is cut but left out. Writes <out>/<action>.png (frames side by side),
<out>/pet.json and <out>/preview.png, and prints what looked wrong.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from nest.core import pet_cut


def main() -> None:
    raw = argparse.RawDescriptionHelpFormatter
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=raw)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--sheet", required=True, type=Path, action="append")
    parser.add_argument("--grid", required=True, action="append", help="rows x cols per sheet, e.g. 2x4")
    parser.add_argument("--frames", required=True, action="append", help="action per cell, comma separated")
    parser.add_argument("--scale-ref", action="append", type=int, help="per sheet: a standing pose's cell")
    parser.add_argument("--rendering", choices=sorted(pet_cut.SIZES), default="pixel")
    parser.add_argument("--label", default="", help="the skin's name in the menu, e.g. 像素 · 冬装")
    parser.add_argument(
        "--holes", type=float, default=0.0, help="cut closed-in background of this share of her, e.g. 0.004"
    )
    args = parser.parse_args()
    style = pet_cut.style_of(args.rendering, args.holes)
    refs = args.scale_ref or []
    if refs and len(refs) != len(args.sheet):
        parser.error("--scale-ref: give one per sheet, or none")

    actions: dict[str, list[Image.Image]] = {}
    every: list[Image.Image] = []
    for n, (sheet_path, grid, frames) in enumerate(zip(args.sheet, args.grid, args.frames, strict=True)):
        rows, cols = (int(k) for k in grid.lower().split("x"))
        names = [a.strip() for a in frames.split(",")]
        cut = pet_cut.cut_sheet(
            Image.open(sheet_path), rows, cols, ref=refs[n] if refs else None, style=style
        )
        for check in cut.checks + pet_cut.jumps(names, cut.figures):
            print(f"{sheet_path.name}: {check}")
        kept = [
            (action, figure)
            for action, figure in zip(names, cut.figures, strict=False)
            if action and action != "-" and figure is not None
        ]
        made = pet_cut.frames_of([f for _, f in kept], cut.scale, style)
        for (action, _), frame in zip(kept, made, strict=True):
            actions.setdefault(action, []).append(frame)
            every.append(frame)

    args.out.mkdir(parents=True, exist_ok=True)
    for action, images in actions.items():
        pet_cut.strip(images, style).save(args.out / f"{action}.png")
    meta = pet_cut.meta_of(actions, style, name=args.name, label=args.label)
    (args.out / "pet.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    pet_cut.preview(every, style).save(args.out / "preview.png")
    listed = ", ".join(f"{a}×{len(i)}" for a, i in actions.items())
    print(f"{args.name}: {len(every)} frames, actions {listed}")


if __name__ == "__main__":
    main()
