# SPDX-License-Identifier: GPL-3.0-or-later
r"""Shape fidelity audit: how far each ported piece's SHAPE moved from the vendor's
original, with the global stance offset removed, plus bbox extents (report only).

Distance-to-body can improve while the garment stretches. For a synthetic panel,
200 to 220 mm in Z at constant width and depth trips the vertical-stretch rule below.
A faithful transport reads 0.0 mm after global alignment.

Per piece (same vertex count and order as the vendor's; a direct subtraction):
  median / p90 / max displacement after removing the median offset (the stance)
  bbox extents vendor vs ours; Z grown > 10 mm with X/Y within 5 mm = vertical stretch
  the dominant-bone buckets that moved most (the transport residual by bone points
  to the regions that need a rig check)
Then INTER-PIECE CONSISTENCY: a garment set is a system. When some pieces read 0.0 and
the pieces they touch were reshaped, the set separates and shows skin, and people read
it as the still pieces pulling on the moved one. Never accept a transform that moves a
piece its neighbours did not move. A deliberate conform (conform_body_key.py) reads
"reshaped" on purpose: judge those by the bbox (width change only) and by
audit_vendor_baseline.py.

A full-body piece measured against a heeled vendor rig reads a large Z growth that is
only the ankle/toe angle: check the toe/foot buckets before believing it.

    blender --background <ported.blend> --factory-startup \
        --python tools/blender/fit/audit_shape_fidelity.py -- --vendor-fbx VendorA_ExampleOutfit.fbx \
        [--garments "A|B"] [--strip-token "by VendorA"]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

from mathutils import Vector  # noqa: E402

TOOL = "audit_shape_fidelity"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--vendor-fbx", required=True, help="the vendor's outfit FBX (as purchased)")
    C.add_garment_args(p, "default: every mesh except the body, face and --exclude")
    C.add_name_args(p)
    p.add_argument("--strip-token", action="append", default=[], metavar="TEXT",
                   help="text removed before the fallback name match")
    p.add_argument("--rigid-mm", type=float, default=1.0, help="median at or below this = rigidly transported")
    p.add_argument("--buckets", type=int, default=5)
    p.add_argument("--bucket-min", type=int, default=20)
    C.add_report_arg(p)
    return p


def extents(pts):
    return [C.mm(max(p[k] for p in pts) - min(p[k] for p in pts)) for k in range(3)]


def shape_fidelity(mine, ven, rigid_mm=1.0):
    """Report shape change when both meshes retain vendor vertex order."""
    if len(ven) != len(mine):
        return {"error": "vertex count differs (vendor %d, ours %d): topology changed"
                         % (len(ven), len(mine))}, []
    if not ven:
        return {"error": "empty mesh on both sides"}, []
    off = Vector(tuple(C.median([m[k] - w[k] for m, w in zip(mine, ven)]) for k in range(3)))
    per = [((m - off) - w).length * 1000.0 for m, w in zip(mine, ven)]
    d = sorted(per)
    ve, oe = extents(ven), extents(mine)
    flags = []
    med = C.pctl(d, 0.5)
    if med > rigid_mm:
        flags.append("RESHAPED")
    if abs(oe[2] - ve[2]) > 10 and abs(oe[0] - ve[0]) < 5 and abs(oe[1] - ve[1]) < 5:
        flags.append("Z-STRETCH %+.0fmm" % (oe[2] - ve[2]))
        if ve[2] > 900:
            flags.append("full-body piece: check toe/foot buckets before believing it")
    return {"median_mm": round(med, 1), "p90_mm": round(C.pctl(d, 0.9), 1),
            "max_mm": round(d[-1], 1), "stance_offset_mm": [C.mm(c) for c in off],
            "vendor_extent_mm": ve, "ours_extent_mm": oe, "flags": flags}, per


def main():
    args = C.parse_args(build_parser())
    body = C.get_body(args)
    face = C.get_face(args)
    ours = C.select_garments(args, skip=(body, face), default_all=True)
    C.ensure_object_mode()
    snap = {o.name: ([o.matrix_world @ v.co for v in o.data.vertices], C.dominant_groups(o)) for o in ours}
    vend = C.import_fbx_objects(args.vendor_fbx)
    vmeshes = [o for o in vend if o.type == "MESH"]
    pairs = C.pair_meshes(ours, vmeshes, args.strip_token)
    rep = {"vendor_fbx": os.path.basename(args.vendor_fbx), "pieces": {},
           "unmatched_ours": sorted(o.name for o in ours if o not in [p[0] for p in pairs])}
    print("@@@ SHAPE FIDELITY vs %s" % rep["vendor_fbx"])
    print("%-36s %7s %7s %7s | %-17s %-17s" % ("piece", "med", "p90", "max", "vendor XxYxZ mm", "ours XxYxZ mm"))
    meds = []
    for o, v in pairs:
        mine, dom = snap[o.name]
        ven = [v.matrix_world @ x.co for x in v.data.vertices]
        metrics, per = shape_fidelity(mine, ven, args.rigid_mm)
        rep["pieces"][o.name] = metrics
        if not per:
            continue
        buckets = {}
        for i, x in enumerate(per):
            buckets.setdefault(dom[i], []).append(x)
        metrics["buckets"] = sorted(
            ([n, len(xs), round(C.median(xs), 1)] for n, xs in buckets.items()
             if len(xs) >= args.bucket_min), key=lambda r: -r[2])[:args.buckets]
        med = C.pctl(sorted(per), 0.5)
        ve, oe = metrics["vendor_extent_mm"], metrics["ours_extent_mm"]
        meds.append(med)
        print("%-36s %7.1f %7.1f %7.1f | %5.0fx%4.0fx%4.0f    %5.0fx%4.0fx%4.0f  %s"
              % (o.name[:36], med, metrics["p90_mm"], metrics["max_mm"], ve[0], ve[1], ve[2],
            oe[0], oe[1], oe[2], " ".join(metrics["flags"])))
    if meds:
        rigid = sum(1 for m in meds if m <= args.rigid_mm)
        spread = max(meds) - min(meds)
        rep["summary"] = {"pieces": len(meds), "rigid": rigid, "reshaped": len(meds) - rigid,
                          "spread_mm": round(spread, 1),
                          "consistency": "uniform" if spread < 2.0 else "mixed"}
        print("pieces=%d rigid=%d reshaped=%d spread=%.1fmm -> %s" % (
            len(meds), rigid, len(meds) - rigid, spread,
            "uniform: no piece moved differently from its neighbours" if spread < 2.0 else
            "MIXED: some pieces reshaped while others held; check they still meet"))
    C.remove_objects(vend)
    C.finish(TOOL, rep, args)


if __name__ == "__main__":
    C.run(TOOL, main)
