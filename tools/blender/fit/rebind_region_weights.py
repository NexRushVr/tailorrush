# SPDX-License-Identifier: GPL-3.0-or-later
r"""Make a garment region follow the body's own (simulated) bones, with a swing self-audit.

A top may weight its chest to a centre root while the body's skin follows simulated
side bones. When those bones move, the skin can clip through a top that fits at rest.

For every garment vert whose nearest skin point lies in the region (body weight on
--region-prefix bones), the body-bone part of its weights is blended toward the
body's barycentric weights at that skin point:
  ramp on the body's region mass at that point (--ramp-lo 0.01 -> --ramp-hi 0.12),
  fade with garment-to-skin distance (--near 30 mm -> --far 70 mm),
  mask smoothed --mask-smooth passes, target weights smoothed --target-smooth passes
  over the garment (smoothing helps the centre panel follow both sides and resist tearing). Grafted vendor chains keep their exact share; rest geometry is untouched.
Loose parts smaller than --island (6 cm: gems, spikes, beads) take ONE averaged
weight set and move as a unit.
  --soft  "A|B"  ornaments: targets smoothed --soft-smooth passes, whole mesh masked,
                 so it tracks the fabric without weight seams
  --rigid "A|B"  one symmetric (L/R averaged) weight set for the whole mesh: never
                 tears, but the fabric slides over it on sideways swings
  --solid "A|B"  props resting on the region: every loose part moves as one unit

Self-audit: before and after, the --swing bones rotate together by +-15 and +-28
degrees about their local X and Z axes; per pose it counts garment verts pushed
inside the skin by the motion (inside now, not at rest) and the worst edge stretch.
Default swing set: every bone matching --region-prefix that the body weights.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/rebind_region_weights.py -- \
        --region-prefix ChestSecondary --garments "Top|Corset" [--soft "Charm"] \
        [--swing "ChestSecondary_L|ChestSecondary_R"] --out <rebound.blend>
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "rebind_region_weights"
SWING_DEGS = (15.0, 28.0)


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--region-prefix", action="append", default=[], required=True, metavar="PREFIX",
                   help="body bones of the region start with this, e.g. ChestSecondary (repeatable)")
    C.add_garment_args(p, "required; --soft/--rigid/--solid pieces are added to it")
    p.add_argument("--soft", action="append", default=[], metavar='"A|B"', help="ornaments: smooth tracking")
    p.add_argument("--rigid", action="append", default=[], metavar='"A|B"', help="one symmetric weight set")
    p.add_argument("--solid", action="append", default=[], metavar='"A|B"', help="every loose part moves as a unit")
    p.add_argument("--swing", action="append", default=[], metavar='"Bone|Bone"',
                   help="bones swung by the self-audit, rotated together (repeatable: one set per flag)")
    p.add_argument("--ramp-lo", type=float, default=0.01, help="body region mass where blending starts")
    p.add_argument("--ramp-hi", type=float, default=0.12, help="body region mass where blending is full")
    p.add_argument("--near", type=float, default=0.030, help="full blend within this distance of the skin (m)")
    p.add_argument("--far", type=float, default=0.070, help="no blend beyond this distance (m)")
    p.add_argument("--mask-smooth", type=int, default=3)
    p.add_argument("--target-smooth", type=int, default=6)
    p.add_argument("--soft-smooth", type=int, default=12)
    p.add_argument("--island", type=float, default=0.06, help="loose parts smaller than this (m) move as a unit")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def evaluated(o):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    me.calc_loop_triangles()
    vs = [ev.matrix_world @ v.co for v in me.vertices]
    ts = [tuple(t.vertices) for t in me.loop_triangles]
    es = [tuple(e.vertices) for e in me.edges]
    ev.to_mesh_clear()
    return vs, ts, es


def mirror_name(g):
    side = C.side_of_name(g)
    if side == "M":
        return g
    for a, b in (("_L", "_R"), (".L", ".R"), ("Left", "Right"), ("_l", "_r"), (".l", ".r")):
        x, y = (a, b) if side == "L" else (b, a)
        if g.endswith(x):
            return g[: -len(x)] + y
        if g.startswith(x):
            return y + g[len(x):]
    return g


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    body = C.get_body(args)
    rig = C.get_armature(args)
    prefixes = tuple(p for p in args.region_prefix if p)
    soft, rigid, solid = (set(C.split_list(x)) for x in (args.soft, args.rigid, args.solid))
    extra = [n for n in list(soft) + list(rigid) + list(solid) if n not in C.split_list(args.garments)]
    args.garments = list(args.garments) + (["|".join(extra)] if extra else [])
    garments = C.select_garments(args, skip=(body,))
    C.ensure_object_mode()

    def region(n):
        return n.startswith(prefixes)

    bones = {b.name for b in rig.data.bones}
    bodygroups = {g.index: g.name for g in body.vertex_groups if g.name in bones}
    bw = []
    for v in body.data.vertices:
        ws = {bodygroups[g.group]: g.weight for g in v.groups if g.group in bodygroups and g.weight > 1e-6}
        t = sum(ws.values()) or 1.0
        bw.append({n: w / t for n, w in ws.items()})
    body_weighted = {n for row in bw for n in row}
    zero_body_region = {n for n in bones if region(n) and n not in body_weighted}

    sets = [[C.require_bone(rig, b, "--swing bone").name for b in C.split_list([s])] for s in args.swing]
    sets = [s for s in sets if s] or [sorted(n for n in body_weighted if region(n))]
    if not sets[0]:
        raise C.PipelineError("the body carries no weight on bones starting with %s; body bone groups: %s"
                              % (list(prefixes), ", ".join(sorted(body_weighted))[:300]))
    poses = {"rest": {}}
    for k, bset in enumerate(sets, 1):
        for axis, idx in (("x", 0), ("z", 2)):
            for deg in SWING_DEGS:
                for sign in (1.0, -1.0):
                    rot = [0.0, 0.0, 0.0]
                    rot[idx] = sign * deg
                    poses["set%d_%s%+d" % (k, axis, int(sign * deg))] = {b: tuple(rot) for b in bset}

    state = C.PoseState(rig)
    r0 = {}

    def audit(masks):
        res = {}
        for label, spec in poses.items():
            state.apply(spec)
            bv, bt, _ = evaluated(body)
            tree = BVHTree.FromPolygons(bv, bt, all_triangles=True)
            res[label] = {}
            for o in garments:
                gv, _, ge = evaluated(o)
                inside = {}
                for i, m in masks[o.name].items():
                    if m < 0.5:
                        continue
                    loc, n, _, d = tree.find_nearest(gv[i])
                    if loc is None or d > 0.08:
                        continue
                    s = (gv[i] - loc).dot(n)
                    if s < -0.001:
                        inside[i] = -s * 1000
                el = [(gv[a] - gv[b]).length / max(r0[o.name][k], 1e-6) for k, (a, b) in enumerate(ge)]
                res[label][o.name] = {"ids": set(inside), "depth": inside,
                                      "stretch": round(max(el, default=1.0), 2), "e2x": sum(x > 2 for x in el)}
        for label in poses:
            for o in garments:
                row = res[label][o.name]
                rest_ids = res["rest"][o.name]["ids"]
                new = [i for i in row["ids"] if i not in rest_ids]
                row.update(inside=len(row["ids"]), max_mm=round(max(row["depth"].values(), default=0), 1),
                           motion=len(new), motion_mm=round(max((row["depth"][i] for i in new), default=0), 1))
        for label in poses:
            for o in garments:
                del res[label][o.name]["ids"], res[label][o.name]["depth"]
        state.clear()
        return res

    try:
        # ---- region mask + target weights at rest
        state.clear()
        for o in garments:
            gv0, _, ge0 = evaluated(o)
            r0[o.name] = [(gv0[a] - gv0[b]).length for a, b in ge0]
        bv, bt, _ = evaluated(body)
        tree = BVHTree.FromPolygons(bv, bt, all_triangles=True)
        masks, targets = {}, {}
        for o in garments:
            gv, _, _ = evaluated(o)
            adj = [set() for _ in o.data.vertices]
            for e in o.data.edges:
                a, b = e.vertices
                adj[a].add(b)
                adj[b].add(a)
            raw, tw = [0.0] * len(gv), [None] * len(gv)
            for i, p in enumerate(gv):
                loc, _n, fi, d = tree.find_nearest(p)
                if loc is None or d > args.far:
                    continue
                t = bt[fi]
                wts = C.bary(loc, *(bv[k] for k in t))
                mix = {}
                for k, w in zip(t, wts):
                    for g, x in bw[k].items():
                        mix[g] = mix.get(g, 0) + w * x
                rmass = sum(x for g, x in mix.items() if region(g))
                ramp = min(1.0, max(0.0, (rmass - args.ramp_lo) / (args.ramp_hi - args.ramp_lo)))
                fade = 1.0 if d < args.near else max(0.0, 1 - (d - args.near) / (args.far - args.near))
                raw[i] = ramp * fade
                tw[i] = mix
            for _ in range(args.mask_smooth):
                raw = [(raw[i] + sum(raw[j] for j in adj[i])) / (1 + len(adj[i])) if adj[i] else raw[i]
                       for i in range(len(raw))]
            masks[o.name] = {i: m for i, m in enumerate(raw) if m > 1e-3 and tw[i] is not None}
            if o.name in rigid:
                mean, total = {}, sum(masks[o.name].values()) or 1.0
                for i, m in masks[o.name].items():
                    for g, x in tw[i].items():
                        mean[g] = mean.get(g, 0) + m * x / total
                sym = {g: (mean.get(g, 0) + mean.get(mirror_name(g), 0)) / 2
                       for g in set(mean) | {mirror_name(g) for g in mean}}
                tw = [sym] * len(gv)
                masks[o.name] = {i: 1.0 for i in range(len(gv))}
            passes = args.soft_smooth if o.name in soft else (0 if o.name in rigid else args.target_smooth)
            for _ in range(passes):
                nxt = []
                for i in range(len(tw)):
                    ring = [tw[j] for j in adj[i] if tw[j] is not None] + ([tw[i]] if tw[i] is not None else [])
                    if not ring:
                        nxt.append(None)
                        continue
                    acc = {}
                    for dct in ring:
                        for g, x in dct.items():
                            acc[g] = acc.get(g, 0) + x / len(ring)
                    nxt.append(acc)
                tw = nxt
            if o.name in soft:   # ornament: track the skin, but no weight seams to tear along
                masks[o.name] = {i: 1.0 for i in range(len(gv)) if tw[i] is not None}
            elif o.name not in rigid:
                # small loose islands (pendants, rings, spikes, beads) move as one solid unit
                root = list(range(len(gv)))

                def find(i):
                    while root[i] != i:
                        root[i] = root[root[i]]
                        i = root[i]
                    return i
                for e in o.data.edges:
                    root[find(e.vertices[0])] = find(e.vertices[1])
                islands = {}
                for i in range(len(gv)):
                    islands.setdefault(find(i), []).append(i)
                for ids in islands.values():
                    hit = [i for i in ids if i in masks[o.name]]
                    if not hit:
                        continue
                    lo = [min(gv[i][k] for i in ids) for k in range(3)]
                    hi = [max(gv[i][k] for i in ids) for k in range(3)]
                    if o.name not in solid and math.sqrt(sum((h - l) ** 2 for h, l in zip(hi, lo))) > args.island:
                        continue
                    total = sum(masks[o.name][i] for i in hit)
                    mean = {}
                    for i in hit:
                        for g, x in tw[i].items():
                            mean[g] = mean.get(g, 0) + masks[o.name][i] * x / total
                    m = max(masks[o.name][i] for i in hit)
                    for i in ids:
                        tw[i] = mean
                        masks[o.name][i] = m
            targets[o.name] = tw

        before = audit(masks)

        # ---- rebind
        changes = {}
        for o in garments:
            idx = {g.name: g.index for g in o.vertex_groups}
            gname = {g.index: g.name for g in o.vertex_groups}
            stats = {"verts": 0, "zero_body_region_before": 0.0, "zero_body_region_after": 0.0}
            for v in o.data.vertices:
                for g in v.groups:
                    if gname.get(g.group) in zero_body_region:
                        stats["zero_body_region_before"] += g.weight
            for i, m in masks[o.name].items():
                v = o.data.vertices[i]
                cur = {o.vertex_groups[g.group].name: g.weight for g in v.groups if g.weight > 1e-6}
                core = {n: w for n, w in cur.items()
                        if n in bones and (n in bodygroups.values() or region(n))}
                csum = sum(core.values())
                if csum < 1e-4:
                    continue
                new = {n: (1 - m) * core.get(n, 0) + m * csum * targets[o.name][i].get(n, 0)
                       for n in set(core) | set(targets[o.name][i])}
                for n, w in new.items():
                    if n not in idx:
                        idx[n] = o.vertex_groups.new(name=n).index
                    if w > 1e-5:
                        o.vertex_groups[idx[n]].add([i], w, "REPLACE")
                    elif n in cur:
                        o.vertex_groups[idx[n]].remove([i])
                stats["verts"] += 1
            gname = {g.index: g.name for g in o.vertex_groups}
            for v in o.data.vertices:
                for g in v.groups:
                    if gname.get(g.group) in zero_body_region:
                        stats["zero_body_region_after"] += g.weight
            changes[o.name] = {k: round(x, 2) if isinstance(x, float) else x for k, x in stats.items()}

        after = audit(masks)
    finally:
        state.restore()

    summary = {}
    for o in garments:
        def worst(res, key):
            return max(res[p][o.name][key] for p in poses)
        summary[o.name] = {"motion_before": worst(before, "motion"), "motion_after": worst(after, "motion"),
                           "motion_mm_before": worst(before, "motion_mm"), "motion_mm_after": worst(after, "motion_mm"),
                           "stretch_before": worst(before, "stretch"), "stretch_after": worst(after, "stretch"),
                           "edges_over_2x_before": worst(before, "e2x"), "edges_over_2x_after": worst(after, "e2x")}
        print("  %-32s motion-induced inside (worst pose) %5d -> %5d   stretch x%.2f -> x%.2f" % (
            o.name[:32], summary[o.name]["motion_before"], summary[o.name]["motion_after"],
            summary[o.name]["stretch_before"], summary[o.name]["stretch_after"]))
    C.save_blend(out)
    rep = {"region_prefix": list(prefixes), "swing_sets": sets, "zero_body_region_bones": sorted(zero_body_region),
           "changes": changes, "summary": summary, "before": before, "after": after}
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
