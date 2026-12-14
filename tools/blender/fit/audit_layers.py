# SPDX-License-Identifier: GPL-3.0-or-later
r"""Layer-over-layer audit, against the vendor's own overlap (report only).

For each "Outer>Inner" pair: the share of OUTER verts that sit inside the INNER surface
(within a 50 mm probe, facing |dot| >= 0.25) and the worst depth. With --vendor-fbx the
same probe runs on the vendor's pieces: most sets interpenetrate a little on purpose
(bow tails through a skirt, garter straps under shorts), so only a DEVIATION from the
vendor's overlap is a defect. A pair is flagged when ours > max(2 x vendor, vendor +
0.5 points).

Run after the body clearance pass. A tucked blouse can push through a corset even though
each piece clears the body.
Fix with unpush_covered.py (inner under an always-worn outer) or layer_pushout.py
(outer over inner).

The metric misleads in two known cases; judge those on close-up renders instead:
  open edges   a hem sitting above another piece's open top edge reads as inside
  bead chains  a chain or collar stacked against a band (a radial push made the
               number worse while the render matched the vendor)

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/audit_layers.py -- --pair "Corset>Blouse" --pair "Shorts>Leggings" \
        [--vendor-fbx VendorA_Top.fbx --vendor-fbx VendorB_Skirt.fbx] [--strip-token "by VendorA"]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

TOOL = "audit_layers"
PROBE_R, FACING, EPS = 0.05, 0.25, 0.0005


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--pair", action="append", default=[], required=True, metavar='"Outer>Inner[,Inner2]"',
                   help="outer garment and the inner garment(s) it is layered over (repeatable)")
    p.add_argument("--vendor-fbx", action="append", default=[], metavar="FILE",
                   help="measure vendor overlap in the original FBX placement (repeatable, one file per package)")
    p.add_argument("--strip-token", action="append", default=[], metavar="TEXT",
                   help="text removed before the fallback name match to vendor meshes")
    C.add_name_args(p)
    C.add_report_arg(p)
    return p


def overlap(outer, inner):
    ov, on, _t = C.world_geometry(outer)
    tree = C.surface([inner])[0]
    bad, worst = 0, 0.0
    for p, n in zip(ov, on):
        loc, nrm, _fi, _d = tree.find_nearest(p, PROBE_R)
        if loc is None or abs(n.dot(nrm)) < FACING:
            continue
        s = (p - loc).dot(nrm)
        if s < -EPS:
            bad += 1
            worst = min(worst, s)
    return round(100.0 * bad / max(1, len(ov)), 2), C.mm(worst)


def main():
    args = C.parse_args(build_parser())
    pairs = []
    for spec in args.pair:
        if ">" not in spec:
            raise C.PipelineError("--pair '%s' must be Outer>Inner[,Inner2]" % spec)
        outer, inners = spec.split(">", 1)
        o = C.get_object(outer.strip(), "MESH", "outer garment")
        for i in inners.split(","):
            if i.strip():
                pairs.append((o, C.get_object(i.strip(), "MESH", "inner garment")))
    C.ensure_object_mode()
    arm = C.get_armature(args)
    with C.RestPose(arm):
        ours = {(o.name, i.name): overlap(o, i) for o, i in pairs}
        crossings = {(o.name, i.name): C.triangle_crossings(C.collision_surface([o]), C.collision_surface([i]))
                     for o, i in pairs}
    vend = {}
    if args.vendor_fbx:
        objs = []
        try:
            for fbx in args.vendor_fbx:
                objs.extend(C.import_fbx_objects(fbx))
            vmeshes = [x for x in objs if x.type == "MESH"]
            mine = sorted({o for p in pairs for o in p}, key=lambda x: x.name)
            match = {o.name: v for o, v in C.pair_meshes(mine, vmeshes, args.strip_token)}
            unmatched = sorted(o.name for o in mine if o.name not in match)
            if unmatched:
                print("%s WARN: no unique vendor mesh match for %s" % (C.PREFIX, ", ".join(unmatched)), flush=True)
            for o, i in pairs:
                vo, vi = match.get(o.name), match.get(i.name)
                if vo is not None and vi is not None:
                    vend[(o.name, i.name)] = overlap(vo, vi)
        finally:
            C.remove_objects(objs)
    rows, flagged = [], 0
    print("@@@ LAYERS (outer verts inside the inner surface)")
    print("%-50s %16s %16s" % ("outer > inner", "vendor %/worst", "ours %/worst"))
    for key, (pct, worst) in ours.items():
        vp, vw = vend.get(key, (None, None))
        worse = vp is not None and pct > max(2.0 * vp, vp + 0.5)
        flagged += worse
        rows.append({"triangle_intersections": crossings[key], "outer": key[0], "inner": key[1], "ours_pct": pct, "ours_worst_mm": worst,
                     "vendor_pct": vp, "vendor_worst_mm": vw, "worse_than_vendor": worse})
        print("%-50s %8s%% %6smm %7.2f%% %6.1fmm%s" % (
            (key[0] + " > " + key[1])[:50], "-" if vp is None else "%.2f" % vp, "-" if vw is None else "%.1f" % vw,
            pct, worst, "  <-- WORSE THAN VENDOR" if worse else ""))
    sources = [os.path.basename(path) for path in args.vendor_fbx]
    C.finish(TOOL, {"pairs": rows, "worse_than_vendor": flagged,
                    "vendor_fbx": sources[0] if len(sources) == 1 else None,
                    "vendor_fbxs": sources}, args)


if __name__ == "__main__":
    C.run(TOOL, main)
