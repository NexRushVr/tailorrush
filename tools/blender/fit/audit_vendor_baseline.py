# SPDX-License-Identifier: GPL-3.0-or-later
r"""Vendor-baseline fit audit: is each piece as far off YOUR body as the vendor's own
piece is off the VENDOR's body? (report only, never saves)

The vendor fitted every garment to their base body, and that fit is the design intent.
So every piece is measured twice: the vendor's garment against the vendor's base body
(from the vendor FBX + a base .blend/.fbx you supply), and your ported garment against
your body. A garment's design standoff can be large. Compare the two measurements.

Per piece: signed distance along the body normal (negative = inside), median and p10,
for the vendor and for you; deviation = yours - vendor's. Flags:
  OFF       |deviation| > --pass-mm (8 mm)
  BURIED    your p10 < -3 mm while the vendor's is not
  TIGHTER   deviation < -5 mm (on a piece meant to hang loose, the silhouette is lost)
When your piece has the vendor's vertex count and order, the deviation is also
bucketed by the dominant bone per vertex (top --buckets). Look for local deviations
that the whole-piece median can hide.

Base choice: pass several --vendor-base candidates (flat and heeled variants, sibling
bases); the tool picks the one on which the most VENDOR pieces sit within --seated-mm
(10 mm) of the body. That criterion never looks at your port, so it cannot flatter it.
When no candidate seats any piece, the outfit is reported as unmeasurable.
For garment-only purchases pass --no-vendor-body. This reports the gap to your
body and shape fidelity by matching vendor vertex order. Vendor body gap,
deviation relative to vendor fit, and vendor-body bone buckets are unavailable.

Known traps: head pieces (ears, hats) measure against the neck stump of a headless
body, the same on both sides; footwear and leg pieces on a base that rests heeled need
--heels-key and --footwear so they are measured against the heeled foot; long dangly
props scale their deviation with length.

    blender --background <ported.blend> --factory-startup \
        --python tools/blender/fit/audit_vendor_baseline.py -- \
        --vendor-fbx VendorA_ExampleOutfit.fbx --vendor-base stock_flat.blend --vendor-base stock_heeled.blend \
        [--vendor-body Body] [--heels-key Heels --footwear "Shoes|Stockings"] [--strip-token "by VendorA"]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402
from audit_shape_fidelity import shape_fidelity  # noqa: E402

import bpy  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "audit_vendor_baseline"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--vendor-fbx", required=True, help="the vendor's outfit FBX (as purchased)")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--vendor-base", action="append", default=[], metavar="FILE",
                      help="vendor base body candidate: .blend or .fbx (repeatable; the best-seating one is used)")
    mode.add_argument("--no-vendor-body", action="store_true",
                      help="measure shape fidelity and gap to your body when the vendor body is unavailable")
    p.add_argument("--vendor-body", help="body object name inside --vendor-base (default: --body-mesh, else "
                                         "the largest mesh)")
    C.add_garment_args(p, "default: every mesh except the body, face and --exclude")
    C.add_name_args(p)
    C.add_heels_arg(p, "measure --footwear pieces against your body with this key at 1.0")
    p.add_argument("--footwear", action="append", default=[], metavar='"A|B"',
                   help="pieces measured against the heeled body (shoes, stockings, footed suits)")
    p.add_argument("--strip-token", action="append", default=[], metavar="TEXT",
                   help="text removed before the fallback name match, e.g. a vendor tag in mesh names")
    p.add_argument("--pass-mm", type=float, default=8.0, help="within this of the vendor's fit = pass")
    p.add_argument("--seated-mm", type=float, default=10.0, help="base choice: vendor piece seated within this")
    p.add_argument("--buckets", type=int, default=5, help="dominant-bone buckets reported per piece")
    p.add_argument("--bucket-min", type=int, default=20, help="ignore buckets with fewer verts than this")
    p.add_argument("--sample", type=int, default=6000, help="max verts measured per piece")
    C.add_report_arg(p)
    return p


def mixed_coords(obj):
    """World positions with the object's shape keys mixed at their current values
    (no modifiers: vendor bodies are measured at rest)."""
    me = obj.data
    if me.shape_keys:
        kbs = me.shape_keys.key_blocks
        ref = me.shape_keys.reference_key
        cos = [kb.co.copy() for kb in ref.data]
        for kb in kbs:
            if kb == ref or kb.value == 0.0 or kb.mute:
                continue
            rel = kb.relative_key
            for i, d in enumerate(kb.data):
                cos[i] += (d.co - rel.data[i].co) * kb.value
    else:
        cos = [v.co.copy() for v in me.vertices]
    mw = obj.matrix_world
    return [mw @ c for c in cos]


def tree_of(obj, coords=None):
    me = obj.data
    me.calc_loop_triangles()
    verts = coords if coords is not None else mixed_coords(obj)
    return BVHTree.FromPolygons(verts, [tuple(t.vertices) for t in me.loop_triangles])


def load_base(path, name):
    """(body object, objects to remove afterwards) from a .blend or .fbx candidate."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise C.PipelineError("--vendor-base not found: %s" % path)
    if path.lower().endswith(".blend"):
        if bpy.data.filepath and os.path.normcase(path) == os.path.normcase(os.path.abspath(bpy.data.filepath)):
            raise C.PipelineError("--vendor-base is the open file itself")
        with bpy.data.libraries.load(path, link=False) as (src, dst):
            names = list(src.objects)
            dst.objects = [name] if name in names else names
        objs = [o for o in dst.objects if o is not None]
        objs += [o for o in C.link_for_eval(objs) if o not in objs]
    elif path.lower().endswith(".fbx"):
        objs = C.import_fbx_objects(path)
    else:
        raise C.PipelineError("--vendor-base must be a .blend or .fbx: %s" % path)
    meshes = [o for o in objs if o.type == "MESH"]
    body = next((o for o in meshes if C.norm_name(o.name) == name), None)
    if body is None and meshes:
        body = max(meshes, key=lambda o: len(o.data.vertices))
    return body, objs


def sweep(coords, tree, idx):
    """{vertex index: signed distance in mm} for the sampled indices."""
    out = {}
    for i in idx:
        w = coords[i]
        co, nn, _ti, dist = tree.find_nearest(w, 1.0)
        if co is None:
            continue
        out[i] = (-1.0 if (w - co).dot(nn) < 0 else 1.0) * dist * 1000.0
    return out


def stats(vals):
    s = sorted(vals)
    return C.pctl(s, 0.5), C.pctl(s, 0.1)


def main():
    args = C.parse_args(build_parser())
    body = C.get_body(args)
    face = C.get_face(args)
    arm = C.find_object(args.armature, "ARMATURE")
    ours = C.select_garments(args, skip=(body, face), default_all=True)
    footwear = set(C.split_list(args.footwear))
    if footwear and not args.heels_key:
        raise C.PipelineError("--footwear needs --heels-key (the key that puts your body's feet into the shoes)")
    if args.heels_key:
        C.require_shape_key(body, args.heels_key, "--heels-key")
    C.ensure_object_mode()

    # snapshot our side before importing anything (names would collide)
    our_coords = {o.name: [o.matrix_world @ v.co for v in o.data.vertices] for o in ours}
    our_dom = {} if args.no_vendor_body else {o.name: C.dominant_groups(o) for o in ours}
    with C.RestPose(arm):
        flat_tree = C.surface([body])[0]
        heel_tree = None
        if args.heels_key:
            saved = C.set_shape_key([body], args.heels_key, 1.0)
            heel_tree = C.surface([body])[0]
            C.restore_values(saved)

    vend_objs = C.import_fbx_objects(args.vendor_fbx)
    vend_meshes = [o for o in vend_objs if o.type == "MESH" and len(o.data.vertices) > 0]
    pairs = C.pair_meshes(ours, vend_meshes, args.strip_token)
    vend_coords = {v.name: [v.matrix_world @ x.co for x in v.data.vertices] for _o, v in pairs}

    def indices(n):
        step = max(1, n // max(1, args.sample))
        return range(0, n, step)

    if args.no_vendor_body:
        rep = {
            "vendor_fbx": os.path.basename(args.vendor_fbx),
            "vendor_base": None,
            "base_candidates": [],
            "mode": "no_vendor_body",
            "unavailable": ["vendor body gap", "deviation from vendor fit", "vendor-body bone buckets"],
            "pairs": [[o.name, C.norm_name(v.name)] for o, v in pairs],
            "unmatched_ours": sorted(o.name for o in ours if o not in [p[0] for p in pairs]),
            "pieces": {},
        }
        matches = {o.name: v.name for o, v in pairs}
        print("@@@ NO VENDOR BODY: vendor gap, fit deviation and vendor-body buckets unavailable")
        for o in ours:
            oc = our_coords[o.name]
            foot = o.name in footwear
            gaps = sweep(oc, heel_tree if foot else flat_tree, indices(len(oc)))
            med, p10 = (round(x, 1) for x in stats(gaps.values())) if gaps else (None, None)
            shape = (shape_fidelity(oc, vend_coords[matches[o.name]])[0] if o.name in matches
                     else {"error": "no unique vendor mesh match"})
            rep["pieces"][o.name] = {"ours_median_mm": med, "ours_p10_mm": p10, "gap_samples": len(gaps),
                                     "vendor_median_mm": None, "vendor_p10_mm": None, "dev_mm": None,
                                     "shape_fidelity": shape, "heeled": foot}
            print("  %s target gap (median/p10 mm): %s/%s; shape deviation (median mm): %s"
                  % (o.name, med, p10, shape.get("median_mm", shape.get("error"))))
        C.remove_objects(vend_objs)
        C.finish(TOOL, rep, args)
        return

    # ---- pick the vendor base: the one that seats the most vendor pieces ----------
    vbody_name = args.vendor_body or args.body_mesh
    cands, best = [], None
    for path in args.vendor_base:
        vb, loaded = load_base(path, vbody_name)
        try:
            if vb is None:
                cands.append({"base": os.path.basename(path), "error": "no mesh found"})
                continue
            tree = tree_of(vb)
            meds = []
            for _o, v in pairs:
                d = sweep(vend_coords[v.name], tree, indices(len(vend_coords[v.name])))
                if d:
                    meds.append(abs(C.median(list(d.values()))))
            meds.sort()
            seated = sum(1 for m in meds if m < args.seated_mm)
            p25 = C.pctl(meds, 0.25) if meds else 9e9
            hint = 1 if ("heel" in os.path.basename(args.vendor_fbx).lower()
                         and "heel" in os.path.basename(path).lower()) else 0
            score = (-seated, p25, -hint)
            cands.append({"base": os.path.basename(path), "body": C.norm_name(vb.name), "seated": seated,
                          "pieces": len(meds), "p25_mm": round(p25, 1) if meds else None})
            if best is None or score < best[0]:
                best = (score, path, tree, seated)
        finally:
            C.remove_objects(loaded)
    rep = {"vendor_fbx": os.path.basename(args.vendor_fbx), "base_candidates": cands,
           "pairs": [[o.name, C.norm_name(v.name)] for o, v in pairs],
           "unmatched_ours": sorted(o.name for o in ours if o not in [p[0] for p in pairs]),
           "pieces": {}}
    if best is None or best[3] == 0 or not pairs:
        why = ("no vendor mesh pairs with a ported piece" if not pairs else
               "no --vendor-base candidate seats any vendor piece within %.0f mm: the outfit was fitted to "
               "another base, so no valid comparison exists" % args.seated_mm)
        rep.update(unmeasurable=True, reason=why)
        print("@@@ UNMEASURABLE: " + why)
        C.remove_objects(vend_objs)
        C.finish(TOOL, rep, args)
        return
    rep["vendor_base"] = os.path.basename(best[1])
    ven_tree = best[2]

    print("@@@ VENDOR-BASELINE SWEEP  (vendor base: %s)" % rep["vendor_base"])
    print("%-36s %8s %8s %8s   %8s %8s" % ("piece", "vendor", "ours", "DEV", "ven_p10", "our_p10"))
    devs = []
    for o, v in pairs:
        oc, vc = our_coords[o.name], vend_coords[v.name]
        foot = o.name in footwear
        same = len(oc) == len(vc)
        idx = indices(len(oc))
        do = sweep(oc, heel_tree if foot else flat_tree, idx)
        dv = sweep(vc, ven_tree, idx if same else indices(len(vc)))
        if not do or not dv:
            continue
        mv, pv = stats(dv.values())
        mo, po = stats(do.values())
        dev = mo - mv
        flags = []
        if abs(dev) > args.pass_mm:
            flags.append("OFF")
        if po < -3 and pv > -3:
            flags.append("BURIED")
        if dev < -5:
            flags.append("TIGHTER")
        entry = {"vendor_median_mm": round(mv, 1), "ours_median_mm": round(mo, 1), "dev_mm": round(dev, 1),
                 "vendor_p10_mm": round(pv, 1), "ours_p10_mm": round(po, 1), "flags": flags, "heeled": foot}
        if same:
            buckets = {}
            for i in do:
                if i in dv:
                    buckets.setdefault(our_dom[o.name][i], []).append((dv[i], do[i]))
            rows = []
            for name, vals in buckets.items():
                if len(vals) < args.bucket_min:
                    continue
                bv = C.median([a for a, _ in vals])
                bo = C.median([b for _, b in vals])
                rows.append([name, len(vals), round(bv, 1), round(bo, 1), round(bo - bv, 1)])
            rows.sort(key=lambda r: -abs(r[4]))
            entry["buckets"] = rows[:args.buckets]
        else:
            entry["note"] = "vertex count differs from the vendor's (%d vs %d): no bone buckets" % (len(oc), len(vc))
        rep["pieces"][o.name] = entry
        devs.append(abs(dev))
        print("%-36s %8.1f %8.1f %+8.1f   %8.1f %8.1f  %s" % (o.name[:36], mv, mo, dev, pv, po, " ".join(flags)))
    rep["summary"] = {"pieces": len(devs), "within_pass": sum(1 for d in devs if d <= args.pass_mm),
                      "worst_mm": round(max(devs), 1) if devs else None, "pass_mm": args.pass_mm}
    C.remove_objects(vend_objs)
    C.finish(TOOL, rep, args)


if __name__ == "__main__":
    C.run(TOOL, main)
