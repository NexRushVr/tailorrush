# SPDX-License-Identifier: GPL-3.0-or-later
r"""Restore part of a garment to the vendor's own shape, in proportion to its weight on
chosen bones, then clear it off the body.

A vendor rig can rest a foot bone at a different angle from a base that arches its
foot using a shape key. Re-rest can pull toe-weighted cloth toward the target's
flat toe bone. A garment can read as clear of the skin while distorting the toes.
Compare shape fidelity and a render in the worn pose.

A re-rest displacement is linear in bone weight, so each vertex moves back toward the
vendor position by its weight on the --bones bones:
    p' = p + w * ((vendor + offset) - p)
where `offset` is the stance offset measured on the vertices that carry none of that
weight (mean). Include the foot as well as the toes: toe weight alone left a spike under
the ball of the foot, because the foot bone is re-rested too. Restored vertices closer
than --clearance-mm to the body (with --heels-key at 1.0) are then pushed out along the
body normal. Shape keys ride along. Needs the vendor's vertex count and order.

    blender --background <graft.blend> --factory-startup \
        --python tools/blender/fit/restore_from_vendor.py -- --vendor-fbx VendorA_ExampleOutfit.fbx \
        --garments "ExampleOutfit Bodysuit|ExampleOutfit Stockings" [--bones "Foot|Toe|Toes"] \
        [--heels-key Heels] --out <restored.blend>
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

from mathutils import Vector  # noqa: E402

TOOL = "restore_from_vendor"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--vendor-fbx", required=True, help="the vendor's outfit FBX (as purchased)")
    C.add_garment_args(p, "required")
    p.add_argument("--bones", action="append", default=[], metavar='"Pattern|Pattern"',
                   help="bone name tokens or globs whose weight drives the restore "
                        "(default: Foot|Toe|Toes|ToeBase|Ankle)")
    p.add_argument("--clearance-mm", type=float, default=1.2,
                   help="push restored verts at least this far off the body (0 = no push)")
    C.add_heels_arg(p, "evaluate the body with this key at 1.0 for the clearance")
    p.add_argument("--strip-token", action="append", default=[], metavar="TEXT",
                   help="text removed before the fallback name match")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    body = C.get_body(args)
    arm = C.find_object(args.armature, "ARMATURE")
    garments = C.select_garments(args, skip=(body, C.get_face(args)))
    pats = C.compile_patterns(C.split_list(args.bones) or ["Foot", "Toe", "Toes", "ToeBase", "Ankle"])
    if args.heels_key:
        C.require_shape_key(body, args.heels_key, "--heels-key")
    C.ensure_object_mode()

    vend = C.import_fbx_objects(args.vendor_fbx)
    pairs = dict((o.name, v) for o, v in C.pair_meshes(garments, [x for x in vend if x.type == "MESH"],
                                                       args.strip_token))
    rep = {"vendor_fbx": os.path.basename(args.vendor_fbx), "meshes": {}}
    restored_ids = {}
    try:
        for o in garments:
            v = pairs.get(o.name)
            if v is None:
                raise C.PipelineError("no vendor mesh pairs with '%s'" % o.name)
            n = len(o.data.vertices)
            if n != len(v.data.vertices):
                raise C.PipelineError("'%s': vertex count differs (ours %d, vendor %d); the topology changed, so a "
                                      "per-index restore would be wrong" % (o.name, n, len(v.data.vertices)))
            ids = {g.index for g in o.vertex_groups if C.name_matches(g.name, pats)}
            w = [min(1.0, sum(g.weight for g in vx.groups if g.group in ids)) for vx in o.data.vertices]
            mo, mv = o.matrix_world, v.matrix_world
            free = [i for i in range(n) if w[i] == 0.0]
            off = Vector()
            for i in free:
                off += (mo @ o.data.vertices[i].co) - (mv @ v.data.vertices[i].co)
            off /= max(1, len(free))
            inv3 = mo.inverted().to_3x3()
            deltas, moved = [], []
            for i in range(n):
                if w[i] == 0.0:
                    deltas.append(None)
                    continue
                p = mo @ o.data.vertices[i].co
                d = ((mv @ v.data.vertices[i].co) + off - p) * w[i]
                deltas.append(inv3 @ d)
                moved.append(d.length * 1000.0)
            C.write_mesh_positions(o, deltas)
            moved.sort()
            restored_ids[o.name] = [i for i in range(n) if w[i] > 0.0]
            rep["meshes"][o.name] = {"restored": len(moved), "shift_median_mm": round(C.median(moved), 1),
                                     "shift_max_mm": round(moved[-1], 1) if moved else 0.0,
                                     "stance_offset_mm": [C.mm(c) for c in off]}
            if not moved:
                rep["meshes"][o.name]["note"] = "no vertex weighted to the --bones bones"
    finally:
        C.remove_objects(vend)

    if args.clearance_mm > 0:
        clear = args.clearance_mm / 1000.0
        saved = C.set_shape_key([body], args.heels_key, 1.0) if args.heels_key else []
        with C.RestPose(arm):
            bvh, bv, bn, bt = C.surface([body])
        C.restore_values(saved)
        for o in garments:
            mw = o.matrix_world
            inv3 = mw.inverted().to_3x3()
            deltas = [None] * len(o.data.vertices)
            pushed = 0
            for i in restored_ids.get(o.name, []):
                p = mw @ o.data.vertices[i].co
                hit = C.signed_offset(bvh, bv, bn, bt, p, 0.05)
                if hit is None:
                    continue
                s, _d, ti = hit
                if s < clear:
                    nrm = sum((bn[k] for k in bt[ti]), Vector()).normalized()
                    deltas[i] = inv3 @ (nrm * (clear - s))
                    pushed += 1
            if pushed:
                C.write_mesh_positions(o, deltas)
            rep["meshes"][o.name]["pushed_to_clearance"] = pushed
    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
