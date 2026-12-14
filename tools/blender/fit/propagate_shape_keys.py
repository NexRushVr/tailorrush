# SPDX-License-Identifier: GPL-3.0-or-later
r"""Copy body shape keys (a heels key, a body-shape slider) onto garments.

A garment that hugs a region a body key moves floats or penetrates whenever the key
is on (a foot-reaching garment on a base that rests with its heels key at 100 is
the classic case). VRCFury/Modular Avatar blendshape actions drive every renderer
that has a key of that name, so giving the garment a same-named key is all the
wiring needed.

Per garment vertex: nearest point on the body's BASIS surface; within --gate take
the inverse-distance-weighted deltas of that face's vertices, else zero (loose
pieces like wings stay untouched). Then --smooth-passes Laplacian passes over the
garment's own adjacency so panels bridging body hollows don't dent. The key is
appended last (an existing same-named key is removed and re-added), which keeps
Unity's index-based blendshape weights on the older keys pointing at the right keys.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/propagate_shape_keys.py -- \
        --key Heels --garments "Stockings|Shoes" --out <keyed.blend>

Run it after pushout/harmonize (it copies the current basis) and before export.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
import mathutils  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "propagate_shape_keys"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--key", action="append", default=[], metavar='"Key|Key"',
                   help="body shape key(s) to copy (repeatable; default: --heels-key)")
    C.add_heels_arg(p, "shorthand for --key when copying the heels key")
    C.add_garment_args(p, "required")
    C.add_name_args(p)
    p.add_argument("--gate", type=float, default=0.05,
                   help="garment verts farther than this from the body (metres) get no delta (default: %(default)s)")
    p.add_argument("--smooth-passes", type=int, default=2, help="default: %(default)s")
    p.add_argument("--always-add", action="store_true",
                   help="add the key even when no vertex is in range (keeps a toggle's blendshape list uniform)")
    C.add_output_args(p)
    return p


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    body = C.get_body(args)
    face = C.get_face(args)
    keys = C.split_list(args.key) or ([args.heels_key] if args.heels_key else [])
    if not keys:
        sk = body.data.shape_keys
        have = ", ".join(k.name for k in sk.key_blocks[1:]) if sk else "none"
        raise C.PipelineError("pass --key <name> (or --heels-key); body keys: %s" % have)
    kblocks = [C.require_shape_key(body, k, "--key") for k in keys]
    ref = body.data.shape_keys.reference_key
    if any(k == ref for k in kblocks):
        raise C.PipelineError("--key '%s' is the body's basis (reference) key, not a shape to copy" % ref.name)
    garments = C.select_garments(args, skip=(body, face))
    C.ensure_object_mode()

    kb = body.data.shape_keys.key_blocks
    basis = kb[0]
    nb = len(body.data.vertices)
    # BVH over the body BASIS shape (body mesh space)
    verts = [basis.data[i].co.copy() for i in range(nb)]
    polys = [tuple(p.vertices) for p in body.data.polygons]
    bvh = BVHTree.FromPolygons(verts, polys)

    rep = {"keys": keys, "gate_m": args.gate, "garments": {}}
    for key, key_block in zip(keys, kblocks):
        body_delta = [key_block.data[i].co - basis.data[i].co for i in range(nb)]
        key_bvh = BVHTree.FromPolygons([key_block.data[i].co.copy() for i in range(nb)], polys)
        for obj in garments:
            conv = body.matrix_world.inverted() @ obj.matrix_world
            n = len(obj.data.vertices)
            # garment basis coords in body space
            if obj.data.shape_keys:
                gbasis = obj.data.shape_keys.key_blocks[0]
                gco = [conv @ gbasis.data[i].co for i in range(n)]
            else:
                gco = [conv @ v.co for v in obj.data.vertices]
            deltas = [mathutils.Vector((0, 0, 0)) for _ in range(n)]
            for i in range(n):
                loc, nrm, fi, dist = bvh.find_nearest(gco[i])
                if loc is None or dist > args.gate:
                    continue
                wsum = 0.0
                d = mathutils.Vector((0, 0, 0))
                for vi in polys[fi]:
                    w = 1.0 / max((gco[i] - verts[vi]).length, 1e-5)
                    d += body_delta[vi] * w
                    wsum += w
                deltas[i] = d / wsum
            # smooth over garment adjacency
            adj = C.mesh_adjacency(obj.data)
            for _ in range(args.smooth_passes):
                new = [None] * n
                for i in range(n):
                    if not adj[i]:
                        new[i] = deltas[i]
                        continue
                    acc = mathutils.Vector((0, 0, 0))
                    for j in adj[i]:
                        acc += deltas[j]
                    new[i] = deltas[i] * 0.5 + (acc / len(adj[i])) * 0.5
                deltas = new
            moved = [i for i in range(n) if deltas[i].length > 1e-5]
            entry = rep["garments"].setdefault(obj.name, {})
            if not moved and not args.always_add:
                entry[key] = {"moved": 0, "verts": n, "added": False}
                print("  %s / %s: no verts in range - skipped (no key added)" % (obj.name, key))
                continue

            # gap of the moved verts to the KEYED body surface, before vs after
            def gap(coords):
                ds = [key_bvh.find_nearest(coords[i])[3] for i in moved]
                ds = [d for d in ds if d is not None]
                return [C.mm(sum(ds) / len(ds)), C.mm(max(ds))] if ds else None
            before = gap(gco)
            after = gap([gco[i] + deltas[i] for i in range(n)])

            if not obj.data.shape_keys:
                obj.shape_key_add(name="Basis", from_mix=False)
            gkb = obj.data.shape_keys.key_blocks
            if key in gkb:
                obj.shape_key_remove(gkb[key])
            nk = obj.shape_key_add(name=key, from_mix=False)
            # Blender 5 creates keys at 1.0; mirror the body's current value instead so
            # body and garment show (and export) the same state
            nk.value = key_block.value
            inv = conv.inverted()
            gb = obj.data.shape_keys.key_blocks[0]
            for i in range(n):
                # delta is in body space; convert back to garment object space
                nk.data[i].co = gb.data[i].co + (inv.to_3x3() @ deltas[i])
            entry[key] = {"moved": len(moved), "verts": n, "added": True,
                          "gap_before_mm": before, "gap_after_mm": after}
            print("  %s / %s: key added, %d/%d verts moved" % (obj.name, key, len(moved), n))

    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
