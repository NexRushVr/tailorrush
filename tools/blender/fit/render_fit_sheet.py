# SPDX-License-Identifier: GPL-3.0-or-later
r"""Workbench contact sheet for a grafted outfit: front / three-quarter / back / face tiles,
body in skin tone, each garment in its own flat colour so poke-through and piece
boundaries read at a glance. Headless and fast; renders only (never saves the .blend).

Use it for fit and silhouette. Judge colour and materials in Unity with the real
shader, not here. Camera distance comes from the body's bounds and the face tile
from the head bone, so any avatar size frames the same way.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/render_fit_sheet.py -- \
        --out-dir <dir> [--tag ExampleOutfit] [--garments "A|B"] [--show "Ears"] [--hair "Hair"]

Writes <tag>_front.png, <tag>_threequarter.png, <tag>_back.png, <tag>_face.png and
<tag>_contact_sheet.png (tiles side by side).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402

TOOL = "render_fit_sheet"

PALETTE = [(0.85, 0.18, 0.20), (0.95, 0.72, 0.15), (0.20, 0.55, 0.90), (0.25, 0.75, 0.40),
           (0.75, 0.35, 0.85), (0.95, 0.50, 0.20), (0.20, 0.80, 0.80), (0.90, 0.30, 0.60)]
SKIN = (0.80, 0.62, 0.52)
HAIR = (0.25, 0.20, 0.22)
SHEET_BG = (40 / 255.0, 40 / 255.0, 42 / 255.0, 1.0)


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--out-dir", required=True, help="folder for the tiles and the sheet")
    p.add_argument("--tag", help="file name prefix (default: the .blend name)")
    C.add_garment_args(p, "default: every mesh except the body, face, --show, --hair and --exclude")
    p.add_argument("--show", action="append", default=[], metavar='"A|B"',
                   help="extra base meshes to show in skin tone, e.g. ears (repeatable)")
    p.add_argument("--hair", action="append", default=[], metavar='"A|B"', help="meshes shown in hair tone (repeatable)")
    C.add_name_args(p)
    p.add_argument("--head-bone", help="bone the face tile aims at (default: humanoid Head lookup; tile skipped if none)")
    C.add_heels_arg(p, "render with this shape key at 1.0 on the body and every garment that has it")
    p.add_argument("--width", type=int, default=700)
    p.add_argument("--height", type=int, default=1200)
    C.add_report_arg(p)
    return p


def compose_sheet(tiles, path):
    """Tiles side by side, top-aligned, via numpy (Blender ships no Pillow)."""
    ims = []
    for t in tiles:
        img = bpy.data.images.load(t, check_existing=False)
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        ims.append(px.reshape(h, w, 4))
        bpy.data.images.remove(img)
    H = max(a.shape[0] for a in ims)
    W = sum(a.shape[1] for a in ims)
    sheet = np.empty((H, W, 4), dtype=np.float32)
    sheet[:] = SHEET_BG
    x = 0
    for a in ims:
        h, w = a.shape[:2]
        sheet[H - h:H, x:x + w] = a     # Blender pixel rows start at the bottom
        x += w
    out = bpy.data.images.new("fit_contact_sheet", W, H, alpha=True)
    out.pixels.foreach_set(sheet.ravel())
    out.filepath_raw = path
    out.file_format = "PNG"
    out.save()
    return path


def main():
    args = C.parse_args(build_parser())
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    tag = args.tag or (os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "fit")
    if os.path.basename(tag) != tag or ":" in tag:
        raise C.PipelineError("--tag must be a filename prefix, not a path")
    body = C.get_body(args)
    face = C.get_face(args)
    arm = C.find_object(args.armature, "ARMATURE")
    show = [C.get_object(n, "MESH", "--show mesh") for n in C.split_list(args.show)]
    hair = [C.get_object(n, "MESH", "--hair mesh") for n in C.split_list(args.hair)]
    outfit = C.select_garments(args, skip=[body, face] + show + hair, default_all=True)
    if args.heels_key:
        C.require_shape_key(body, args.heels_key, "--heels-key")
    head = None
    if arm is not None:
        hb = C.require_bone(arm, args.head_bone, "--head-bone").name if args.head_bone else C.resolve_bone(arm, "Head")
        if hb:
            head = arm.matrix_world @ arm.data.bones[hb].head_local
    C.ensure_object_mode()

    visible = {body, face, *show, *hair, *outfit} - {None}
    outfit_names = [o.name for o in outfit]
    for o in bpy.data.objects:
        if o.type == "MESH":
            vis = o in visible
            o.hide_render = not vis
            o.hide_set(not vis)
            o.hide_viewport = False
            if o.name in outfit_names:
                c = PALETTE[outfit_names.index(o.name) % len(PALETTE)]
            elif o in hair:
                c = HAIR
            else:
                c = SKIN
            o.color = (*c, 1.0)
    C.set_shape_key(list(visible), args.heels_key, 1.0)

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    sh = scene.display.shading
    sh.light = "STUDIO"
    sh.color_type = "OBJECT"
    for k, v in (("show_shadow", True), ("show_cavity", True), ("cavity_type", "BOTH"),
                 ("show_object_outline", False)):
        try:
            setattr(sh, k, v)
        except Exception:  # noqa: BLE001 - option names drift between versions
            pass
    scene.display.render_aa = "8"
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    if scene.world is None:
        scene.world = bpy.data.worlds.new("fit_sheet_world")
    scene.world.color = (0.62, 0.62, 0.64)

    cam = C.add_camera(scene, "fit_sheet_cam", 70)
    # frame from body bounds
    lo, hi = C.world_bounds([body] + ([face] if face else []))
    ctr = (lo + hi) / 2
    H = hi.z - lo.z

    def shoot(name, yaw_deg, target, dist, lens, res):
        cam.data.lens = lens
        scene.render.resolution_x, scene.render.resolution_y = res
        C.aim_camera(cam, target, yaw_deg, dist)
        scene.render.filepath = os.path.join(out_dir, "%s_%s.png" % (tag, name))
        with C.preview(scene):
            bpy.ops.render.render(write_still=True)
        return scene.render.filepath

    D = H * 2.35
    full = (args.width, args.height)
    tiles = [shoot("front", 0, ctr, D, 70, full),
             shoot("threequarter", 40, ctr, D, 70, full),
             shoot("back", 180, ctr, D, 70, full)]
    if head is not None:
        # close-up distances scale with body height (tuned at ~0.34 H and a 2% H drop)
        tiles.append(shoot("face", 25, head + Vector((0, 0, -0.019 * H)), 0.34 * H, 85, (args.width, args.width)))
    sheet = compose_sheet(tiles, os.path.join(out_dir, "%s_contact_sheet.png" % tag))
    rep = {"tiles": tiles, "sheet": sheet, "outfit_colours": {n: PALETTE[i % len(PALETTE)] for i, n in enumerate(outfit_names)},
           "body_height_m": round(H, 3), "face_tile": head is not None}
    C.finish(TOOL, rep, args, files=tiles + [sheet])


if __name__ == "__main__":
    C.run(TOOL, main)
