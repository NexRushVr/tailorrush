# SPDX-License-Identifier: GPL-3.0-or-later
r"""Undo body-clearance moves on INNER garment verts that an OUTER garment covers.

pushout_clearance.py seats every piece against the body, including parts the vendor
deliberately tucks under another layer (a blouse waist inside a corset or leggings
under shorts). Revert those moves where the outer layer always covers the result:
an inner vert is covered when a ray from it along the body normal hits one of its
outer garments within --reach (40 mm). Covered verts go back to their pre-clearance
position; the mask is smoothed over the garment so the visible region keeps its
clearance. Shape keys follow the edits.

ONLY for an outer layer that is always worn over the inner one. When each layer has
its own toggle, reverting exposed skin the moment the outer layer was off; keep the
body clearance there and judge on renders of every combination. The tool refuses to
run without --outer-always-worn for that reason.

    blender --background <after_clearance.blend> --factory-startup \
        --python tools/blender/fit/unpush_covered.py -- --before <before_clearance.blend> \
        --pair "Blouse=Corset,BackBow" --pair "Leggings=Shorts" --outer-always-worn --out <unpushed.blend>
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402

TOOL = "unpush_covered"
MASK_SMOOTH = 3


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--before", required=True, help=".blend saved before the body clearance pass")
    p.add_argument("--pair", action="append", default=[], required=True, metavar='"Inner=Outer[,Outer2]"',
                   help="inner garment and the outer garment(s) that always cover it (repeatable)")
    p.add_argument("--reach", type=float, default=0.04, help="max ray distance to an outer layer (m)")
    p.add_argument("--outer-always-worn", action="store_true",
                   help="confirm every listed outer garment is always worn over its inner one (no separate "
                        "toggle that can hide it); required")
    C.add_heels_arg(p, "body shape key set to 1.0 while finding the body normal")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def main():
    args = C.parse_args(build_parser())
    if not args.outer_always_worn:
        raise C.PipelineError("refusing to revert clearance without --outer-always-worn: if an outer layer can "
                              "be toggled off, the reverted inner verts show skin through them. Keep the body "
                              "clearance for toggle-per-layer sets and judge on renders")
    out = C.check_output(args)
    body = C.get_body(args)
    arm = C.find_object(args.armature, "ARMATURE")
    specs = []
    for s in args.pair:
        if "=" not in s:
            raise C.PipelineError("--pair '%s' must be Inner=Outer[,Outer2]" % s)
        inner, outers = s.split("=", 1)
        specs.append((C.get_object(inner.strip(), "MESH", "inner garment").name,
                      [C.get_object(x.strip(), "MESH", "outer garment").name for x in outers.split(",") if x.strip()]))
    before = os.path.abspath(args.before)
    if not os.path.isfile(before):
        raise C.PipelineError("--before not found: %s" % before)
    C.ensure_object_mode()
    saved = C.set_shape_key([body], args.heels_key, 1.0) if args.heels_key else []
    with C.RestPose(arm):
        body_bvh = C.surface([body])[0]
        trees = {o: C.surface([bpy.data.objects[o]])[0] for _i, outs in specs for o in outs}
    C.restore_values(saved)

    names = [s[0] for s in specs]
    with bpy.data.libraries.load(before, link=False) as (src, dst):
        missing = [n for n in names if n not in src.objects]
        if missing:
            raise C.PipelineError("--before %s has no object(s) %s" % (before, missing))
        dst.objects = list(names)
    rep = {}
    extra = C.link_for_eval([o for o in dst.objects if o is not None])
    try:
        for k, (inner, outers) in enumerate(specs):
            obj = bpy.data.objects[inner]
            old = dst.objects[k]
            if old is None or len(old.data.vertices) != len(obj.data.vertices):
                raise C.PipelineError("pre-clearance copy of '%s' not found or its topology differs" % inner)
            me = obj.data
            n = len(me.vertices)
            inv3 = obj.matrix_world.inverted().to_3x3()
            cur = me.shape_keys.reference_key.data if me.shape_keys else me.vertices
            prev = old.data.shape_keys.reference_key.data if old.data.shape_keys else old.data.vertices
            p_after = [obj.matrix_world @ cur[i].co for i in range(n)]
            p_before = [old.matrix_world @ prev[i].co for i in range(n)]
            mask = [0.0] * n
            for i in range(n):
                loc, nrm, _fi, _d = body_bvh.find_nearest(p_before[i])
                if loc is None:
                    continue
                ray = p_before[i] - loc
                ray = ray.normalized() if ray.length > 1e-6 else nrm
                if ray.dot(nrm) < 0:
                    ray = nrm            # vertex is inside the body: look outward along the face normal
                start = p_before[i] - ray * 0.001
                for o in outers:
                    if trees[o].ray_cast(start, ray, args.reach)[0] is not None:
                        mask[i] = 1.0
                        break
            adj = C.mesh_adjacency(me)
            for _ in range(MASK_SMOOTH):
                mask = [0.5 * mask[i] + 0.5 * (sum(mask[j] for j in adj[i]) / len(adj[i])) if adj[i] else mask[i]
                        for i in range(n)]
            deltas = [inv3 @ ((p_before[i] - p_after[i]) * mask[i]) for i in range(n)]
            C.write_mesh_positions(obj, deltas)
            moved = [d.length for d in deltas if d.length > 1e-5]
            rep[inner] = {"outer": outers, "covered": sum(1 for m in mask if m > 0.5), "reverted": len(moved),
                          "max_revert_mm": C.mm(max(moved)) if moved else 0.0}
            print("  %-30s covered %d, reverted %d (max %.1f mm)" % (
                inner[:30], rep[inner]["covered"], rep[inner]["reverted"], rep[inner]["max_revert_mm"]))
    finally:
        C.remove_objects([o for o in dst.objects if o is not None] + extra)
    C.save_blend(out)
    C.finish(TOOL, {"pairs": rep, "reach_m": args.reach}, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
