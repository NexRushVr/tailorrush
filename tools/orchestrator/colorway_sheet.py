# SPDX-License-Identifier: GPL-3.0-or-later
"""Render and stitch the colorway reference sheet for an outfit project (or the base).

Unity does the rendering: ``AvatarPipeline.Variants.ColorwaySheet.RunBatch`` copies the
main avatar root into a preview scene, applies each colorway variant from
``variants.json`` plus VRCFury's toggle defaults in Unity, renders front and back, and writes
one tile per colorway and view, an unlabelled ``colorway_sheet.png`` and ``sheet.json``.
This module launches that (batchmode WITH graphics, like ``look_sheet``) on a closed project
(it refuses one an editor has open) and stitches the tiles into a labelled, cropped sheet for
local comparison and review.

Stitching labels and crops with Pillow when it is installed (``pip install pillow``);
without it the unlabelled sheet Unity wrote is the result.

CLI::

    python tools/run.py colorway_sheet render <OutfitName> [--project <p>] [--hide "BaseLayer"]
    python tools/run.py colorway_sheet render --base [--views front,back,threequarter]
    python tools/run.py colorway_sheet stitch <tile dir> [--title "ExampleOutfit colorways"]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import paths
from . import profiles

METHOD = "AvatarPipeline.Variants.ColorwaySheet.RunBatch"
OUT_ARG = "-sheetOut"
HIDE_ARG = "-sheetHide"
VIEWS_ARG = "-sheetViews"
INDEX_FILE = "sheet.json"
UNITY_SHEET = "colorway_sheet.png"
LABELLED_STEM = "colorway_sheet_labelled"

BACKGROUND = (33, 33, 38)
CONTENT_THRESHOLD = 12   # channel difference from the corner colour that counts as "avatar"
PAD = 24


def build_command(unity_exe: Path | str, project: Path, scene: str, out_dir: Path, log: Path,
                  hide: str = "", views: str = "") -> list[str]:
    """Unity command line for one sheet. Graphics stay on: rendering needs a GPU context."""
    cmd = [
        str(unity_exe),
        "-batchmode",
        "-quit",
        "-projectPath", str(project),
        "-executeMethod", METHOD,
        "-scene", scene,
        OUT_ARG, str(out_dir),
        "-logFile", str(log),
    ]
    if hide:
        cmd += [HIDE_ARG, hide]
    if views:
        cmd += [VIEWS_ARG, views]
    return cmd


def load_index(tile_dir: Path) -> dict:
    """The sheet.json Unity wrote next to the tiles."""
    index = Path(tile_dir) / INDEX_FILE
    if not index.is_file():
        raise FileNotFoundError(f"{index} not found; render the sheet first")
    data = json.loads(index.read_text(encoding="utf-8-sig"))
    for key in ("labels", "views", "tiles"):
        if key not in data:
            raise ValueError(f"{index}: missing '{key}'")
    return data


def content_box(images, threshold: int = CONTENT_THRESHOLD, pad: int = PAD):
    """One crop box shared by every image of a row, so all colorways keep the same scale.

    Background = the colour at pixel (2, 2) of each image. Returns (left, top, right, bottom).
    """
    from PIL import Image, ImageChops  # optional dependency, imported on use

    box = None
    for im in images:
        bg = Image.new("RGB", im.size, im.getpixel((2, 2)))
        diff = ImageChops.difference(im.convert("RGB"), bg).convert("L")
        b = diff.point(lambda p: 255 if p > threshold else 0).getbbox()
        if b:
            box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    w, h = images[0].size
    if box is None:
        return (0, 0, w, h)
    return (max(0, box[0] - pad), max(0, box[1] - pad), min(w, box[2] + pad), min(h, box[3] + pad))


def _font(size: int):
    from PIL import ImageFont

    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def have_pillow() -> bool:
    try:
        import PIL  # noqa: F401
    except ImportError:
        return False
    return True


def stitch(tile_dir: Path | str, title: str | None = None) -> Path:
    """Crop and label the tiles into <tile_dir>/colorway_sheet_labelled.png and .jpg.

    Without Pillow, returns the unlabelled sheet Unity wrote (and says so).
    """
    tile_dir = Path(tile_dir)
    data = load_index(tile_dir)
    if not have_pillow():
        sheet = tile_dir / data.get("sheet", UNITY_SHEET)
        print(f"[colorway_sheet] Pillow is not installed; the unlabelled Unity sheet is the result: {sheet} "
              f"(columns, left to right: {', '.join(data['labels'])}). pip install pillow for labels.")
        return sheet

    from PIL import Image, ImageDraw

    labels: list[str] = list(data["labels"])
    views: list[str] = list(data["views"])
    tiles: list[list[str]] = data["tiles"]
    columns = [i for i in range(len(labels)) if all((tile_dir / f).is_file() for f in tiles[i])]
    missing = [labels[i] for i in range(len(labels)) if i not in columns]
    if not columns:
        raise FileNotFoundError(f"no complete set of tiles in {tile_dir}")
    if missing:
        print(f"[colorway_sheet] skipped (tiles missing): {', '.join(missing)}")

    def load(name: str):
        with Image.open(tile_dir / name) as im:
            return im.convert("RGB")

    images = {(i, v): load(tiles[i][vi]) for i in columns for vi, v in enumerate(views)}
    boxes = {v: content_box([images[(i, v)] for i in columns]) for v in views}
    cw = max(b[2] - b[0] for b in boxes.values())
    rows_h = [boxes[v][3] - boxes[v][1] for v in views]

    title = title or f"{data.get('root', '')} colorways".strip()
    head, label_h, gap = 110, 64, 20
    width = cw * len(columns) + gap * (len(columns) + 1)
    height = head + label_h + sum(rows_h) + gap * (len(views) + 1) + 20
    sheet = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    title_font, label_font, small_font = _font(54), _font(40), _font(24)
    draw.text((width // 2, head // 2 + 6), title, font=title_font, fill=(235, 235, 240), anchor="mm")
    for col, i in enumerate(columns):
        x = gap + col * (cw + gap)
        draw.text((x + cw // 2, head + label_h // 2), labels[i], font=label_font, fill=(240, 240, 245), anchor="mm")
        y = head + label_h + gap
        for v, rh in zip(views, rows_h):
            crop = images[(i, v)].crop(boxes[v])
            sheet.paste(crop, (x + (cw - crop.width) // 2, y))
            draw.text((x + 12, y + 10), v, font=small_font, fill=(170, 170, 180))
            y += rh + gap
    png = tile_dir / f"{LABELLED_STEM}.png"
    jpg = tile_dir / f"{LABELLED_STEM}.jpg"
    sheet.save(png)
    sheet.save(jpg, quality=92)
    print(f"[colorway_sheet] sheet -> {jpg} {sheet.size[0]}x{sheet.size[1]}")
    return jpg


def render(outfit_name: str | None, *, project: Path | str | None = None, hide: str = "", views: str = "",
           timeout_s: int = 900, profile: "profiles.Profile | None" = None, do_stitch: bool = True) -> Path:
    """Run the Unity capture for ``outfit_name``'s project (None = base project), then stitch."""
    profile = profile or profiles.get_active_profile()
    base = profile.require_unity()
    if outfit_name:
        target = Path(project) if project else paths.unity_project_for(outfit_name, profile)
        asset_dir = profile.avatar_name(outfit_name)
    else:
        target = Path(project) if project else base
        asset_dir = profile.name
    if not (target / "Assets").exists():
        raise FileNotFoundError(f"Unity project missing: {target}")
    from .unity_runner import unity_has_project_open
    if unity_has_project_open(target):
        raise RuntimeError(f"Unity has {target} open; close it first (a batch editor can't open a project "
                           "another editor holds), or run ColorwaySheet.Render() over Unity MCP in that editor")
    unity_exe = profiles.resolve_unity_exe(profile, project_hint=target)
    if not unity_exe or not Path(unity_exe).is_file():
        raise FileNotFoundError(
            f"No Unity editor found for {target} (resolved: {unity_exe}). Set "
            f"{profiles.UNITY_EXE_ENV} or unity_exe in {profiles.profile_path(profile.name)}.")

    out_dir = paths.blender_output_dir(profile) / "previews" / asset_dir / "colorways"
    out_dir.mkdir(parents=True, exist_ok=True)
    log = Path(tempfile.gettempdir()) / f"avatar_pipeline_colorways_{asset_dir}.log"
    cmd = build_command(unity_exe, target, profile.unity_main_scene, out_dir, log, hide=hide, views=views)
    print(f"[colorway_sheet] rendering {asset_dir} from {target.name} ...")
    proc = subprocess.run(cmd, env=dict(os.environ), timeout=timeout_s,
                          capture_output=True, text=True, errors="replace")
    if not (out_dir / INDEX_FILE).is_file():
        raise RuntimeError(f"Unity wrote no sheet (exit {proc.returncode}); see log: {log}")
    return stitch(out_dir) if do_stitch else out_dir / UNITY_SHEET


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run.py colorway_sheet",
                                 description="Render and stitch the colorway reference sheet.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render in Unity (needs graphics), then stitch")
    r.add_argument("outfit_name", nargs="?", help="outfit whose project to render (omit with --base)")
    r.add_argument("--project", help="project path (in-place outfits, or another copy)")
    r.add_argument("--base", action="store_true", help="render the base project")
    r.add_argument("--hide", default="", help="comma-separated objects hidden on every colorway, e.g. base layer to hide")
    r.add_argument("--views", default="", help="comma list of front, back, left, right, threequarter (default front,back)")
    r.add_argument("--no-stitch", action="store_true", help="keep Unity's unlabelled sheet only")
    r.add_argument("--timeout", type=int, default=900, help="seconds (default: %(default)s)")
    s = sub.add_parser("stitch", help="crop and label tiles Unity already rendered")
    s.add_argument("tile_dir")
    s.add_argument("--title", default=None)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "stitch":
            stitch(Path(args.tile_dir), title=args.title)
            return 0
        if not args.base and not args.outfit_name:
            ap.error("give an outfit name or --base")
        render(None if args.base else args.outfit_name, project=args.project, hide=args.hide,
               views=args.views, timeout_s=args.timeout, do_stitch=not args.no_stitch)
    except (FileNotFoundError, ValueError, RuntimeError, subprocess.TimeoutExpired, profiles.ProfileError) as e:
        print(f"ERROR: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(_main())
