# SPDX-License-Identifier: GPL-3.0-or-later
r"""Layer clearance: push an OUTER garment out until it clears the INNER garment(s).

The body clearance pass can push a bodysuit through the stockings worn over it.
Run this after that pass, then audit the resulting overlap against the vendor's fit.

Vertex-level only: cloth-over-cloth contact is smooth, so no face-interior clamp.
The displacement field is smoothed over the garment so the push reads as the garment
stretching, not as a dented patch. Up to 4 rounds. A vert whose normal is
near-perpendicular to the probed inner normal (an open rim reading against a wall
it is not layered over) is skipped. Shape keys ride along.

Leave rigid props out. Render every combination available through independent layer
toggles to check for torn hems or new gaps.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/layer_pushout.py -- \
        --inner "Bodysuit" --piece "Stockings:0.0015[:heels]" --piece "Garters:0.0015" \
        --out <layers.blend>
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402
from audit_layers import overlap  # noqa: E402

import bpy  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "layer_pushout"
ROUNDS = 4
SMOOTH_ITERS = 4
PROBE_R = 0.05
FACING_MIN = 0.25


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--inner", action="append", default=[], required=True, metavar='"A|B"',
                   help="inner garment(s) the outer pieces must clear")
    p.add_argument("--piece", action="append", default=[], required=True, metavar="MESH:CLEARANCE[:heels]",
                   help="outer garment and its clearance in metres; ':heels' probes the inner layers with "
                        "--heels-key at 1.0 (repeatable)")
    C.add_heels_arg(p, "shape key set to 1.0 on the inner meshes for ':heels' pieces")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def parse_piece(spec):
    parts = spec.split(":")
    if len(parts) < 2:
        raise C.PipelineError("--piece '%s' must be MESH:CLEARANCE[:heels]" % spec)
    try:
        clear = float(parts[1])
    except ValueError:
        raise C.PipelineError("--piece '%s': clearance must be metres, e.g. 0.0015" % spec)
    return parts[0], clear, "heels" in parts[2:]


def inner_bvh(inner, heels_key, heels):
    saved = C.set_shape_key(inner, heels_key, 1.0) if (heels and heels_key) else []
    try:
        _bvh, verts, nrm, tris = C.surface(inner)
    finally:
        C.restore_values(saved)
    return BVHTree.FromPolygons(verts, tris), tris, verts, nrm


def paired_audit(outer, inner, arm, heels_key, use_heels):
    with C.RestPose(arm):
        saved = C.set_shape_key([outer] + inner, heels_key, float(use_heels)) if heels_key else []
        try:
            return {obj.name: overlap(outer, obj) for obj in inner}
        finally:
            C.restore_values(saved)


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    inner = [C.get_object(n, "MESH", "inner garment (--inner)") for n in C.split_list(args.inner)]
    targets = [parse_piece(s) for s in args.piece]
    if any(t[2] for t in targets) and not args.heels_key:
        raise C.PipelineError("':heels' pieces need --heels-key")
    C.ensure_object_mode()
    arm = C.find_object(args.armature, "ARMATURE")
    with C.RestPose(arm):
        rest = inner_bvh(inner, args.heels_key, False)
        heeled = inner_bvh(inner, args.heels_key, True) if any(t[2] for t in targets) else None

    report = {}
    for name, clear, use_heels in targets:
        o = C.get_object(name, "MESH", "outer garment (--piece)")
        if o in inner:
            raise C.PipelineError("'%s' is both an inner and an outer piece" % name)
        before = paired_audit(o, inner, arm, args.heels_key, use_heels)
        tree, itris, iverts, inrm = heeled if use_heels else rest
        me = o.data
        mw = o.matrix_world
        inv3 = mw.inverted().to_3x3()
        m3 = mw.to_3x3()
        n = len(me.vertices)
        adj = C.mesh_adjacency(me)
        first = None
        last = (0, 0.0)
        for _rnd in range(ROUNDS):
            wcos = [mw @ v.co for v in me.vertices]
            deltas = [0.0] * n
            normals = [None] * n
            cnt, deepest = 0, 0.0
            for i in range(n):
                co, _, ti, _d = tree.find_nearest(wcos[i], PROBE_R)
                if co is None:
                    continue
                vi = min(itris[ti], key=lambda k: (iverts[k] - co).length)
                bn = inrm[vi]
                vn = (m3 @ me.vertices[i].normal).normalized()
                if abs(vn.dot(bn)) < FACING_MIN:
                    continue
                s = (wcos[i] - co).dot(bn)
                normals[i] = bn
                if s < clear:
                    deltas[i] = clear - s
                    cnt += 1
                    deepest = min(deepest, s)
            if first is None:
                first = (cnt, C.mm(deepest))
            last = (cnt, C.mm(deepest))
            if cnt == 0:
                break
            for _ in range(SMOOTH_ITERS):
                deltas = [0.5 * deltas[i] + 0.5 * (sum(deltas[j] for j in adj[i]) / len(adj[i])) if adj[i]
                          else deltas[i] for i in range(n)]
            local = [inv3 @ (normals[i] * deltas[i]) if (deltas[i] > 1e-6 and normals[i] is not None) else None
                     for i in range(n)]
            C.write_mesh_positions(o, local)
        after = paired_audit(o, inner, arm, args.heels_key, use_heels)
        audit = {}
        for inner_name, (before_pct, before_mm) in before.items():
            after_pct, after_mm = after[inner_name]
            regressed = after_pct > before_pct or after_mm < before_mm
            audit[inner_name] = {"before_pct": before_pct, "before_worst_mm": before_mm,
                                 "after_pct": after_pct, "after_worst_mm": after_mm,
                                 "regressed": regressed}
            if regressed:
                print("%s WARN: signed layer audit regressed for %s > %s "
                      "(%.2f%% / %.1f mm to %.2f%% / %.1f mm). "
                      "Review the output as a trial or return to the input blend." %
                      (C.PREFIX, name, inner_name, before_pct, before_mm, after_pct, after_mm), flush=True)
        report[name] = {"start_verts": first[0], "start_deepest_mm": first[1],
                        "end_verts": last[0], "end_deepest_mm": last[1], "clearance_m": clear,
                        "paired_audit": audit, "regressed": any(row["regressed"] for row in audit.values())}
        print("  %-30s start %d (deepest %.1f mm) -> end %d (deepest %.1f mm)" % (
            name[:30], first[0], first[1], last[0], last[1]))
    C.save_blend(out)
    C.finish(TOOL, {"inner": [o.name for o in inner], "pieces": report}, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
