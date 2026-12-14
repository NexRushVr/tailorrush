# SPDX-License-Identifier: GPL-3.0-or-later
r"""Conform garments to a reshaped body by the body's OWN per-vertex reshape.

For a body that is a sculpted copy of the stock body the vendor fitted to (same
topology). Keep a shape key on your body that reverts it to the stock shape; then the
reshape at every body vertex is known exactly: delta = basis - stock. Per garment vert:
  nearest point on the body evaluated at the stock shape (+ --heels-key when the
  garments were authored on heeled feet) -> barycentric interpolation of the delta.
Verts farther than --far (bows, flared hems, charms) take the delta of the nearest
anchored vert of their own mesh, so attached parts ride with their band. The delta
field is smoothed --smooth passes over the garment, applied to the basis and every
shape key, and grafted bones move by the weighted average delta of the verts they
drive (keeps PhysBone pivots honest).

A two-surface retarget can slide garment vertices along a curved body and change the
silhouette. A body-delta conform applies one displacement field to neighbouring
layers. Where the custom body matches stock the delta is near zero. Compare the
conform against the vendor baseline and leave rigid props out of the soft set.

The stock-reversion key can be authored here from the stock body (same vertex count
and order): --stock-source <stock.blend|stock.fbx> [--stock-object NAME]. The stock
body's median offset from yours (a raised heeled stance) is removed unless
--stock-align none. --author-only adds the key and saves without conforming.

    blender --background <graft.blend> --factory-startup \
        --python tools/blender/fit/conform_body_key.py -- \
        --garments "Shorts|Garters|Top" [--stock-key StockBody | --stock-source stock.blend] \
        [--heels-key Heels] --out <conform.blend>

Judge the result with audit_vendor_baseline.py (distance vs the vendor's own fit) and
audit_shape_fidelity.py (expect "reshaped" pieces whose bbox changed in width only).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402
from mathutils.kdtree import KDTree  # noqa: E402

TOOL = "conform_body_key"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    C.add_garment_args(p, "required unless --author-only")
    C.add_name_args(p)
    p.add_argument("--stock-key", default="StockBody",
                   help="body shape key holding the stock (vendor) body shape (default: %(default)s)")
    p.add_argument("--stock-source", help="author --stock-key from this stock .blend or .fbx first")
    p.add_argument("--stock-object", help="mesh object in --stock-source (default: --body-mesh, else the mesh "
                                          "with the same vertex count)")
    p.add_argument("--stock-align", choices=("median", "none"), default="median",
                   help="remove the stock body's median offset (stance) when authoring (default: %(default)s)")
    p.add_argument("--author-only", action="store_true", help="only author the stock key, no conform")
    C.add_heels_arg(p, "evaluate the stock-shaped body with this key at 1.0 (garments authored on heeled feet)")
    p.add_argument("--far", type=float, default=0.06,
                   help="verts farther than this from the body follow their nearest anchored vert (m)")
    p.add_argument("--smooth", type=int, default=4, help="delta smoothing passes over each garment")
    p.add_argument("--no-bones", action="store_true", help="leave grafted bones where they are")
    p.add_argument("--base-bones", help="base .blend or bone JSON; bones beyond it move (default: graft record)")
    C.add_output_args(p)
    return p


def stock_positions(path, obj_name, body):
    """Stock body vertex positions in the body's LOCAL space, index-exact."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise C.PipelineError("--stock-source not found: %s" % path)
    n = len(body.data.vertices)
    loaded = []
    try:
        if path.lower().endswith(".blend"):
            if bpy.data.filepath and os.path.normcase(path) == os.path.normcase(os.path.abspath(bpy.data.filepath)):
                raise C.PipelineError("--stock-source is the open file itself")
            with bpy.data.libraries.load(path, link=False) as (src, dst):
                names = [x for x in src.objects]
                want = obj_name if obj_name in names else None
                dst.objects = [want] if want else names
            loaded = [o for o in dst.objects if o is not None]
            loaded += [o for o in C.link_for_eval(loaded) if o not in loaded]
        elif path.lower().endswith(".fbx"):
            loaded = C.import_fbx_objects(path)
        else:
            raise C.PipelineError("--stock-source must be a .blend or .fbx: %s" % path)
        meshes = [o for o in loaded if o.type == "MESH"]
        cand = [o for o in meshes if C.norm_name(o.name) == obj_name] or [o for o in meshes
                                                                          if len(o.data.vertices) == n]
        if not cand:
            raise C.PipelineError("--stock-source %s has no mesh '%s' and none with %d vertices (the body's count); "
                                  "meshes: %s" % (path, obj_name, n, ", ".join("%s(%d)" % (o.name, len(o.data.vertices))
                                                                                for o in meshes)[:400]))
        st = cand[0]
        if len(st.data.vertices) != n:
            raise C.PipelineError("stock mesh '%s' has %d vertices, the body %d: the conform needs the same "
                                  "topology and vertex order" % (st.name, len(st.data.vertices), n))
        inv = body.matrix_world.inverted()
        return [inv @ (st.matrix_world @ v.co) for v in st.data.vertices]
    finally:
        mesh_data = [o.data for o in loaded if o.type == "MESH"]
        C.remove_objects(loaded)
        for me in mesh_data:
            if me.users == 0:
                bpy.data.meshes.remove(me)


def author_stock_key(body, key, positions, align):
    me = body.data
    if me.shape_keys is None:
        body.shape_key_add(name="Basis", from_mix=False)
    ref = me.shape_keys.reference_key
    off = Vector()
    if align == "median":
        n = len(positions)
        ds = [positions[i] - ref.data[i].co for i in range(n)]
        off = Vector(tuple(C.median([d[k] for d in ds]) for k in range(3)))
    old = me.shape_keys.key_blocks.get(key)
    if old is not None:
        body.shape_key_remove(old)   # remove + re-add keeps it LAST (Unity weights are index-based)
    kb = body.shape_key_add(name=key, from_mix=False)
    kb.value = 0.0                    # Blender 5 creates new keys at 1.0
    for i, p in enumerate(positions):
        kb.data[i].co = p - off
    return kb, C.mm(off.length)


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    body = C.get_body(args)
    arm = C.find_object(args.armature, "ARMATURE")
    garments = [] if args.author_only else C.select_garments(args, skip=(body, C.get_face(args)))
    C.ensure_object_mode()
    rep = {"stock_key": args.stock_key, "far_m": args.far, "heels_key": args.heels_key, "meshes": {}}

    if args.stock_source:
        pos = stock_positions(args.stock_source, args.stock_object or args.body_mesh, body)
        _kb, off_mm = author_stock_key(body, args.stock_key, pos, args.stock_align)
        rep["authored"] = {"source": os.path.basename(args.stock_source), "stance_offset_mm": off_mm}
    stock = C.require_shape_key(body, args.stock_key, "--stock-key")
    if args.author_only:
        C.save_blend(out)
        C.finish(TOOL, rep, args, out=out, files=[out])
        return

    basis = body.data.shape_keys.reference_key
    heels = C.require_shape_key(body, args.heels_key, "--heels-key") if args.heels_key else None
    bmw = body.matrix_world
    b3 = bmw.to_3x3()
    nb = len(body.data.vertices)
    probe, delta = [], []
    for i in range(nb):
        co = stock.data[i].co.copy()
        if heels is not None:
            co += heels.data[i].co - basis.data[i].co
        probe.append(bmw @ co)
        delta.append(b3 @ (basis.data[i].co - stock.data[i].co))   # yours - stock, world
    body.data.calc_loop_triangles()
    tris = [tuple(t.vertices) for t in body.data.loop_triangles]
    bvh = BVHTree.FromPolygons(probe, tris)
    bone_acc = {}

    for obj in garments:
        me = obj.data
        mw = obj.matrix_world
        inv3 = mw.inverted().to_3x3()
        n = len(me.vertices)
        src = me.shape_keys.reference_key.data if me.shape_keys else me.vertices
        g = [mw @ src[i].co for i in range(n)]
        lo0, hi0 = [min(p[k] for p in g) for k in range(3)], [max(p[k] for p in g) for k in range(3)]
        d = [None] * n
        anchored, dist_l = [], []
        for i in range(n):
            loc, _nrm, ti, dist = bvh.find_nearest(g[i])
            if loc is None:
                continue
            dist_l.append(dist)
            if dist > args.far:
                continue
            a, b, c = tris[ti]
            wa, wb, wc = C.bary(loc, probe[a], probe[b], probe[c])
            d[i] = delta[a] * wa + delta[b] * wb + delta[c] * wc
            anchored.append(i)
        if not anchored:
            rep["meshes"][obj.name] = {"skipped": "no verts within %.0f mm of the body" % (args.far * 1000)}
            continue
        kd = KDTree(len(anchored))
        for k, i in enumerate(anchored):
            kd.insert(g[i], k)
        kd.balance()
        for i in range(n):
            if d[i] is None:
                _, k, _ = kd.find(g[i])
                d[i] = d[anchored[k]].copy()
        adj = C.mesh_adjacency(me)
        for _ in range(args.smooth):
            nd = []
            for i in range(n):
                if not adj[i]:
                    nd.append(d[i])
                    continue
                acc = Vector()
                for j in adj[i]:
                    acc += d[j]
                nd.append(d[i] * 0.5 + (acc / len(adj[i])) * 0.5)
            d = nd
        C.write_mesh_positions(obj, [inv3 @ x for x in d])
        g1 = [p + x for p, x in zip(g, d)]
        lo1, hi1 = [min(p[k] for p in g1) for k in range(3)], [max(p[k] for p in g1) for k in range(3)]
        mags = sorted(x.length * 1000 for x in d)
        rep["meshes"][obj.name] = {
            "verts": n, "anchored": len(anchored),
            "median_mm": round(C.median(mags), 1), "p90_mm": round(C.pctl(mags, 0.9), 1),
            "max_mm": round(mags[-1], 1),
            "dist_to_stock_median_mm": round(C.median(dist_l) * 1000, 1) if dist_l else None,
            "bbox_before_mm": [C.mm(hi0[k] - lo0[k]) for k in range(3)],
            "bbox_after_mm": [C.mm(hi1[k] - lo1[k]) for k in range(3)]}
        if not args.no_bones:
            gn = {vg.index: vg.name for vg in obj.vertex_groups}
            for i, v in enumerate(me.vertices):
                for ge in v.groups:
                    if ge.weight <= 0:
                        continue
                    bn = gn.get(ge.group)
                    if bn is None:
                        continue
                    acc = bone_acc.setdefault(bn, [Vector(), 0.0])
                    acc[0] += d[i] * ge.weight
                    acc[1] += ge.weight

    # ---- move GRAFTED bones only (base bones are your rig and never move) ----------
    moved = {}
    if not args.no_bones and bone_acc and arm is not None:
        grafted, source = C.garment_chain_bones(arm, args.base_bones)
        rep["bone_source"] = source
        if grafted is None:
            rep["bone_note"] = "no graft record and no --base-bones: grafted bones left in place"
        else:
            ainv = arm.matrix_world.inverted().to_3x3()
            vis = C.unhide(arm)
            bpy.ops.object.select_all(action="DESELECT")
            arm.select_set(True)
            bpy.context.view_layer.objects.active = arm
            bpy.ops.object.mode_set(mode="EDIT")
            eb = arm.data.edit_bones
            for bn in sorted(grafted):
                acc = bone_acc.get(bn)
                e = eb.get(bn)
                if acc is None or acc[1] < 1e-3 or e is None:
                    continue
                dd = acc[0] / acc[1]
                e.use_connect = False
                loc = ainv @ dd
                e.head += loc
                e.tail += loc
                moved[bn] = C.mm(dd.length)
            bpy.ops.object.mode_set(mode="OBJECT")
            C.rehide(vis)
    rep["bones_moved"] = len(moved)
    rep["bones_max_mm"] = max(moved.values()) if moved else 0.0
    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
