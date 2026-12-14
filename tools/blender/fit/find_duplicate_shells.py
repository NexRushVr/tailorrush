# SPDX-License-Identifier: GPL-3.0-or-later
r"""Find (and optionally remove) duplicate coincident shells in a mesh, e.g. a base body.

Two identical small loose parts a fraction of a millimetre apart z-fight: the depth
buffer cannot order them, so overlapping shells can flicker or appear to have missing
chunks. Candidate pairs are loose parts with the same vertex
count (<= --max-verts), centroids within --centroid-mm, and vertex sets that match
within --match-mm on average. In each pair the shell farther from the mesh's main
surface (the outer one) is kept and the inner one is deleted.

Dry run by default: it only reports. --apply deletes the inner shells (shape keys are
kept) and needs --out or --save. Removing vertices changes the topology: every outfit
must then be re-exported from the fixed base to inherit the fix, and per-vertex
comparisons against files made before the fix report a vertex-count mismatch.

    blender --background ExampleBase.blend --factory-startup \
        --python tools/blender/fit/find_duplicate_shells.py -- [--mesh Body] [--apply --out fixed.blend]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402
from mathutils.kdtree import KDTree  # noqa: E402

TOOL = "find_duplicate_shells"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--mesh", help="mesh to scan (default: --body-mesh)")
    p.add_argument("--max-verts", type=int, default=128, help="only loose parts up to this size")
    p.add_argument("--centroid-mm", type=float, default=2.0, help="pair centroids closer than this")
    p.add_argument("--match-mm", type=float, default=0.5, help="mean vertex-to-vertex distance of a true pair")
    p.add_argument("--apply", action="store_true", help="delete the inner shell of every pair")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def components(me):
    adj = C.mesh_adjacency(me)
    seen, comps = set(), []
    for v in range(len(me.vertices)):
        if v in seen:
            continue
        stack, comp = [v], []
        seen.add(v)
        while stack:
            x = stack.pop()
            comp.append(x)
            for y in adj[x]:
                if y not in seen:
                    seen.add(y)
                    stack.append(y)
        comps.append(sorted(comp))
    comps.sort(key=len, reverse=True)
    return comps


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args) if args.apply else None
    obj = C.get_object(args.mesh, "MESH", "--mesh") if args.mesh else C.get_body(args)
    C.ensure_object_mode()
    me = obj.data
    mw = obj.matrix_world
    comps = components(me)
    if len(comps) < 3:
        C.finish(TOOL, {"mesh": obj.name, "pairs": [], "verts": len(me.vertices)}, args, out=out)
        return
    main_set = set(comps[0])
    tris = []
    for p in me.polygons:
        if all(i in main_set for i in p.vertices):
            vs = list(p.vertices)
            for k in range(1, len(vs) - 1):
                tris.append((vs[0], vs[k], vs[k + 1]))
    vw = [mw @ v.co for v in me.vertices]
    tree = BVHTree.FromPolygons(vw, tris) if tris else None
    small = [c for c in comps[1:] if len(c) <= args.max_verts]
    cent = [sum((vw[j] for j in c), Vector()) / len(c) for c in small]

    def mean_dist(c):
        if tree is None:
            return 0.0
        return sum(tree.find_nearest(vw[j])[3] for j in c) / len(c)

    def match(a, b):
        kd = KDTree(len(b))
        for k, j in enumerate(b):
            kd.insert(vw[j], k)
        kd.balance()
        return sum(kd.find(vw[i])[2] for i in a) / len(a)

    pairs, doomed, used = [], set(), set()
    for a in range(len(small)):
        if a in used:
            continue
        for b in range(a + 1, len(small)):
            if b in used or len(small[a]) != len(small[b]):
                continue
            if (cent[a] - cent[b]).length * 1000 > args.centroid_mm:
                continue
            off = match(small[a], small[b])
            if off * 1000 > args.match_mm:
                continue
            da, db = mean_dist(small[a]), mean_dist(small[b])
            keep, drop = (a, b) if da >= db else (b, a)
            pairs.append({"verts": len(small[a]), "offset_mm": round(off * 1000, 3),
                          "kept_off_surface_mm": round(max(da, db) * 1000, 3),
                          "removed_off_surface_mm": round(min(da, db) * 1000, 3),
                          "centroid": [round(c, 4) for c in cent[keep]]})
            doomed.update(small[drop])
            used.update((a, b))
            break
    rep = {"mesh": obj.name, "pairs": pairs, "pair_count": len(pairs), "verts_before": len(me.vertices),
           "shape_keys_before": len(me.shape_keys.key_blocks) if me.shape_keys else 0, "applied": False}
    print("@@@ %s: %d duplicate shell pair(s), %d vertices would go" % (obj.name, len(pairs), len(doomed)))
    if args.apply and doomed:
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.verts[i] for i in sorted(doomed)], context="VERTS")
        bm.to_mesh(me)
        bm.free()
        me.update()
        rep.update(applied=True, verts_after=len(me.vertices),
                   shape_keys_after=len(me.shape_keys.key_blocks) if me.shape_keys else 0)
    if args.apply:
        C.save_blend(out)
        C.finish(TOOL, rep, args, out=out, files=[out])
    else:
        C.finish(TOOL, rep, args)


if __name__ == "__main__":
    C.run(TOOL, main)
