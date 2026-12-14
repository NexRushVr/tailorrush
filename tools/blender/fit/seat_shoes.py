# SPDX-License-Identifier: GPL-3.0-or-later
r"""Measure how the foot sits in a shoe (sole to insole), and optionally drop or raise the
shoe rigidly so the foot rests on the insole.

For vendors whose heeled stance raises the foot and toe bones by different amounts, graft
the shoes with graft_outfit.py --rigid-via-hips (a per-bone re-rest shears them), then
seat them here. Two shoes can need different rigid offsets. As a starting point,
look for 2-7 mm of clearance above the insole, checked in the worn foot pose.

Measure: every sole-facing body vertex (lower than --sole-height above the body's lowest
point, normal pointing down, off the centre line) is ray-cast straight down to the shoe.
Hitting an upward-facing surface means the foot is above the insole (positive gap); from
inside the platform a ray up finds the insole above (negative gap). Reported per side in
five buckets front to back.

Apply: --apply --target-mm 4 moves the shoe mesh (all shape keys) and the bones starting
with --bone-prefix rigidly in Z by (median gap - target): down when the foot sits inside.

    blender --background <graft.blend> --factory-startup \
        --python tools/blender/fit/seat_shoes.py -- --shoe "ExampleOutfit Heels" --heels-key Heels
    ... -- --shoe "ExampleOutfit Heels" --heels-key Heels --apply --target-mm 4 \
        --bone-prefix HeelChain --out <seated.blend>
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

TOOL = "seat_shoes"
DOWN, UP = Vector((0.0, 0.0, -1.0)), Vector((0.0, 0.0, 1.0))


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--shoe", required=True, help="the shoe mesh (both shoes in one mesh is fine)")
    C.add_heels_arg(p, "body shape key set to 1.0 while measuring (the worn foot pose)")
    p.add_argument("--sole-height", type=float, default=0.18,
                   help="body verts lower than this above the body's lowest point count as sole (m)")
    p.add_argument("--apply", action="store_true", help="move the shoe so the median gap becomes --target-mm")
    p.add_argument("--target-mm", type=float, default=4.0, help="wanted gap between sole and insole")
    p.add_argument("--bone-prefix", action="append", default=[], metavar="PREFIX",
                   help="bones moved with the shoe (its own chains) (repeatable)")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def measure(body, shoe, arm, heels_key, sole_height):
    saved = C.set_shape_key([body], heels_key, 1.0) if heels_key else []
    with C.RestPose(arm):
        tree = C.surface([shoe])[0]
        bv, bn, _bt = C.world_geometry(body)
    C.restore_values(saved)
    lo = min(v.z for v in bv)
    res = {"L": [], "R": []}
    for v, n in zip(bv, bn):
        if v.z > lo + sole_height or abs(v.x) < 0.02 or n.z > -0.3:
            continue
        side = "L" if v.x > 0 else "R"
        loc, nrm, _i, _d = tree.ray_cast(v + UP * 0.001, DOWN, 0.4)
        if loc is None:
            continue
        if nrm.z > 0:
            res[side].append((v.y, (v.z - loc.z) * 1000.0))
        else:
            loc2, _n2, _i2, _d2 = tree.ray_cast(v, UP, 0.3)
            if loc2 is not None:
                res[side].append((v.y, -(loc2.z - v.z) * 1000.0))
    out = {}
    for side, arr in res.items():
        arr.sort()
        k = len(arr)
        if not k:
            out[side] = None
            continue
        buckets = []
        for q in range(5):
            chunk = arr[q * k // 5:(q + 1) * k // 5]
            if chunk:
                ds = sorted(c[1] for c in chunk)
                buckets.append({"y": [round(chunk[0][0], 3), round(chunk[-1][0], 3)],
                                "min_mm": round(ds[0], 1), "median_mm": round(C.median(ds), 1), "n": len(ds)})
        out[side] = {"median_mm": round(C.median([c[1] for c in arr]), 1), "n": k, "buckets": buckets}
    allg = [c[1] for arr in res.values() for c in arr]
    return out, (C.median(allg) if allg else None)


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args) if args.apply else None
    body = C.get_body(args)
    arm = C.find_object(args.armature, "ARMATURE")
    shoe = C.get_object(args.shoe, "MESH", "--shoe")
    if args.heels_key:
        C.require_shape_key(body, args.heels_key, "--heels-key")
    C.ensure_object_mode()
    sides, med = measure(body, shoe, arm, args.heels_key, args.sole_height)
    if med is None:
        raise C.PipelineError("no sole vertex of '%s' found above or inside '%s'; check --sole-height and that the "
                              "shoe sits under the feet" % (body.name, shoe.name))
    rep = {"shoe": shoe.name, "median_gap_mm": round(med, 1), "sides": sides}
    print("@@@ %s: median sole-to-insole gap %.1f mm (negative = foot inside the platform)" % (shoe.name, med))
    if not args.apply:
        C.finish(TOOL, rep, args)
        return
    dz = (med - args.target_mm) / 1000.0   # raising the shoe by dz lowers the gap by dz
    d = Vector((0.0, 0.0, dz))
    local = shoe.matrix_world.inverted().to_3x3() @ d
    C.write_mesh_positions(shoe, [local] * len(shoe.data.vertices))
    moved = []
    prefixes = tuple(p for p in args.bone_prefix if p)
    if prefixes and arm is not None:
        vis = C.unhide(arm)
        bpy.ops.object.select_all(action="DESELECT")
        arm.select_set(True)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        ad = arm.matrix_world.inverted().to_3x3() @ d
        for eb in arm.data.edit_bones:
            if eb.name.startswith(prefixes):
                eb.head += ad
                eb.tail += ad
                moved.append(eb.name)
        bpy.ops.object.mode_set(mode="OBJECT")
        C.rehide(vis)
    sides2, med2 = measure(body, shoe, arm, args.heels_key, args.sole_height)
    rep.update(applied_shift_mm=C.mm(dz), bones_moved=moved, median_gap_after_mm=round(med2, 1) if med2 else None,
               sides_after=sides2)
    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
