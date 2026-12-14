# SPDX-License-Identifier: GPL-3.0-or-later
r"""Rest-pose fit audit: how every garment sits on the skin (report only, never saves).

Per garment, against the body + face meshes evaluated flat (and with --heels-key at 1.0):
  signed   offset along the body normal at the nearest skin point, for verts within
           --probe-radius: buried % (deeper than --buried-mm inside the skin),
           median signed offset, worst depth, 95th-percentile gap
  unsigned distance to the nearest skin: median / p90 / max, % beyond --far-mm

Use it to find floating fits (e.g. authored against a heeled or shifted variant and
never re-rested) and deep penetrations. Gate on MEDIANS per garment class (hugging
pieces < ~12 mm, floating > ~25 mm) and confirm with renders: flared gowns, torn or
inner layers, hoods and centre-line creases all produce misleading numbers, and
'inside' counts over-count drapes that legitimately enclose the legs.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/audit_fit.py -- [--garment-prefix P] [--heels-key Heels]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "audit_fit"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    C.add_garment_args(p, "default: every mesh except the body, face and --exclude")
    C.add_name_args(p)
    C.add_heels_arg(p, "also measure against the body with this shape key at 1.0 (default: flat only)")
    p.add_argument("--buried-mm", type=float, default=0.5, help="deeper than this inside the skin counts as buried")
    p.add_argument("--far-mm", type=float, default=20.0, help="report the share of verts farther than this")
    p.add_argument("--probe-radius", type=float, default=0.25,
                   help="signed stats only use verts within this many metres of the skin (default: %(default)s)")
    p.add_argument("--max-verts", type=int, default=0, help="sample at most this many verts per mesh (0 = all)")
    C.add_report_arg(p)
    return p


def skin_probe(sources, body, heels_key, heels):
    saved = C.set_shape_key([body], heels_key, 1.0 if heels else 0.0) if heels_key else []
    verts, nrm, tris = [], [], []
    for src in sources:
        me = C.evaluated_mesh_copy(src)
        off = len(verts)
        mw = src.matrix_world
        me.calc_loop_triangles()
        verts += [mw @ v.co for v in me.vertices]
        # per-vertex smooth normal in world space
        nrm += [(mw.to_3x3() @ v.normal).normalized() for v in me.vertices]
        tris += [tuple(i + off for i in t.vertices) for t in me.loop_triangles]
        bpy.data.meshes.remove(me)
    C.restore_values(saved)
    return BVHTree.FromPolygons(verts, tris), verts, nrm, tris


def pct(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * q))]


def measure(o, probe, args):
    bvh, verts, nrm, tris = probe
    mw = o.matrix_world
    n = len(o.data.vertices)
    step = max(1, n // args.max_verts) if args.max_verts > 0 else 1
    buried_m = args.buried_mm / 1000.0
    dists, offs, depths = [], [], []
    for i in range(0, n, step):
        w = mw @ o.data.vertices[i].co
        co, _, ti, d = bvh.find_nearest(w, 1.0)
        if co is None:
            continue
        dists.append(d)
        if d > args.probe_radius:
            continue
        # body normal at the hit: smooth normal of the nearest of the triangle's 3 verts
        vi = min(tris[ti], key=lambda k: (verts[k] - co).length)
        signed = (w - co).dot(nrm[vi])
        offs.append(signed)
        if signed < -buried_m:
            depths.append(-signed)
    if not dists:
        return None
    dists.sort()
    offs.sort()
    out = {"sampled": len(dists),
           "median_mm": C.mm(pct(dists, 0.5)), "p90_mm": C.mm(pct(dists, 0.9)), "max_mm": C.mm(dists[-1]),
           "pct_beyond_far": round(100.0 * sum(1 for d in dists if d > args.far_mm / 1000.0) / len(dists), 1)}
    if offs:
        out.update({"signed_sampled": len(offs), "buried": len(depths),
                    "buried_pct": round(100.0 * len(depths) / len(offs), 1),
                    "p50_signed_mm": C.mm(pct(offs, 0.5)),
                    "worst_mm": C.mm(max(depths)) if depths else 0.0,
                    "gap_p95_mm": C.mm(pct(offs, 0.95))})
    return out


def main():
    args = C.parse_args(build_parser())
    body = C.get_body(args)
    face = C.get_face(args)
    arm = C.find_object(args.armature, "ARMATURE")
    if args.heels_key:
        C.require_shape_key(body, args.heels_key, "--heels-key")
    garments = C.select_garments(args, skip=(body, face), default_all=True)
    sources = [s for s in (body, face) if s is not None]
    C.ensure_object_mode()

    states = [("flat", False)] + ([("heeled", True)] if args.heels_key else [])
    probes = {}
    with C.RestPose(arm):
        for label, heels in states:
            probes[label] = skin_probe(sources, body, args.heels_key, heels)

    rep = {"blend": os.path.basename(bpy.data.filepath), "probe": [s.name for s in sources],
           "buried_mm": args.buried_mm, "far_mm": args.far_mm, "meshes": {}}
    print("%-38s %-6s %6s %7s %7s %7s %7s %7s" % ("garment", "state", "verts", "buried%", "p50mm", "worst",
                                                  "gapP95", "median"))
    for o in garments:
        entry = {"verts": len(o.data.vertices)}
        for label, _ in states:
            stats = measure(o, probes[label], args)
            if stats is None:
                continue
            entry[label] = stats
            print("%-38s %-6s %6d %6.1f%% %7.1f %7.1f %7.1f %7.1f" % (
                o.name[:38], label, stats["sampled"], stats.get("buried_pct", 0.0), stats.get("p50_signed_mm", 0.0),
                stats.get("worst_mm", 0.0), stats.get("gap_p95_mm", 0.0), stats["median_mm"]))
        rep["meshes"][o.name] = entry
    C.finish(TOOL, rep, args)


if __name__ == "__main__":
    C.run(TOOL, main)
