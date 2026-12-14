# SPDX-License-Identifier: GPL-3.0-or-later
r"""Clearance pass for grafted outfits: push garment verts out of the body to a clearance.

Merges a smoothed push field (phase A) with a guarded triangle-interior hard clamp
(phase B). Verts alone miss mid-face sag over domes, and the guards are what make
the face sampling converge (parallel-only, shallow-only, 4 mm per round). Shape
keys are offset alongside every application (absolute-coordinate rule).

Lessons baked in:
 - The probe surface is body + face: on a headless body mesh, hood/hat verts near
   the head can otherwise probe the neck stump and incorrectly report deep burial.
 - Side-matched probing: a garment vert dominantly weighted to a left bone never
   probes right-side body triangles (and vice versa); otherwise inner-thigh/arm
   verts oscillate between the two facing surfaces and never converge.
 - Rigid bands (belts, garters, cuffs, chains) cannot deform: keep their clearance
   small or leave them out, or the push leaves a floating hoop.
 - Run after any surface-relative retarget; blunt pushing balloons tight pieces.
 - Render before chasing residual numbers: "deep" hits are usually multi-layer
   interiors or designed holes.

    blender --background <graft.blend> --factory-startup \
        --python tools/blender/fit/pushout_clearance.py -- \
        --piece "<Mesh>:<clearance_m>[:heels][:noarms]" [...] --out <fit.blend>

  :heels   probe the body with --heels-key at 1.0 (shoes rest against the heeled foot)
  :noarms  probe an arm-free body (torso pieces in T-pose, see --arm-bone-patterns)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "pushout_clearance"
FLAGS = ("heels", "noarms")


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--piece", action="append", default=[], metavar='"Mesh:clearance_m[:heels][:noarms]"',
                   help="per-piece clearance in metres, e.g. \"Top:0.0015:noarms\" (repeatable)")
    C.add_garment_args(p, "pieces not given with --piece use --clearance and the --heels/--noarms flags")
    p.add_argument("--clearance", type=float, default=None, help="clearance in metres for selected garments")
    p.add_argument("--heels", action="store_true", help="selected garments probe the heeled body")
    p.add_argument("--noarms", action="store_true", help="selected garments probe the arm-free body")
    C.add_name_args(p)
    C.add_heels_arg(p, "body shape key used by :heels pieces (default: none)")
    p.add_argument("--arm-bone-patterns", nargs="+", default=C.DEFAULT_ARM_PATTERNS, metavar="PATTERN",
                   help="bone-name tokens (or globs) that count as arm/hand for :noarms (default: %(default)s)")
    p.add_argument("--smooth-iters", type=int, default=4, help="phase A smoothing passes (default: %(default)s)")
    p.add_argument("--clamp-rounds", type=int, default=10, help="phase B hard-clamp rounds (default: %(default)s)")
    p.add_argument("--probe-radius", type=float, default=0.25,
                   help="ignore body surface farther than this, metres (default: %(default)s)")
    C.add_output_args(p)
    return p


def parse_piece(spec):
    parts = spec.split(":")
    flags = set()
    while parts and parts[-1].strip().lower() in FLAGS:
        flags.add(parts.pop().strip().lower())
    if len(parts) < 2:
        raise C.PipelineError("--piece '%s' must be Mesh:clearance_m[:heels][:noarms]" % spec)
    try:
        clear = float(parts[-1])
    except ValueError:
        raise C.PipelineError("--piece '%s': clearance '%s' is not a number (metres)" % (spec, parts[-1]))
    return ":".join(parts[:-1]).strip(), clear, "heels" in flags, "noarms" in flags


def dominant_side(obj):
    sides = {g.index: C.side_of_name(g.name) for g in obj.vertex_groups}
    out = []
    for v in obj.data.vertices:
        best, bw = "M", 0.0
        for g in v.groups:
            if g.weight > bw:
                bw, best = g.weight, sides.get(g.group, "M")
        out.append(best)
    return out


def arm_weights(obj, patterns):
    """Fraction of each vert's weight on arm/hand bones. Torso garments probe an
    arm-free surface (:noarms): in T-pose an underarm garment vertex reads as
    'inside' the ARM by up to the arm's diameter (~70mm bogus) and phase A then
    drags it out sideways - the shredded-underarm failure."""
    is_arm = {g.index: C.name_matches(g.name, patterns) for g in obj.vertex_groups}
    out = []
    for v in obj.data.vertices:
        aw = tot = 0.0
        for g in v.groups:
            tot += g.weight
            if is_arm.get(g.group):
                aw += g.weight
        out.append(aw / tot if tot > 1e-9 else 0.0)
    return out


def body_bvh(sources, patterns, body, heels_key, heels, rep_notes):
    """Body + face combined probe surface, with side-filtered and arm-free BVH variants."""
    saved = C.set_shape_key([body], heels_key, 1.0 if heels else 0.0) if heels_key else []
    verts, nrm, sides, tris, armw = [], [], [], [], []
    for src in sources:
        me2 = C.evaluated_mesh_copy(src)
        off = len(verts)
        mw2 = src.matrix_world
        me2.calc_loop_triangles()
        verts += [mw2 @ v.co for v in me2.vertices]
        nrm += [(mw2.to_3x3() @ v.normal).normalized() for v in me2.vertices]
        if len(me2.vertices) == len(src.data.vertices):
            sides += dominant_side(src)
            armw += arm_weights(src, patterns)
        else:
            # a topology-changing modifier breaks the index match with the weights
            rep_notes.append("%s: evaluated vertex count differs from its mesh; side/arm filtering off" % src.name)
            sides += ["M"] * len(me2.vertices)
            armw += [0.0] * len(me2.vertices)
        tris += [tuple(i + off for i in t.vertices) for t in me2.loop_triangles]
        bpy.data.meshes.remove(me2)
    C.restore_values(saved)

    def tri_side(t):
        c = {"L": 0, "R": 0, "M": 0}
        for i in t:
            c[sides[i]] += 1
        if c["L"] >= 2:
            return "L"
        if c["R"] >= 2:
            return "R"
        return "M"

    tsides = [tri_side(t) for t in tris]

    def tri_arm(t):
        return (armw[t[0]] + armw[t[1]] + armw[t[2]]) / 3.0 > 0.4

    trees = {}
    for key, excl in (("FULL", None), ("NOT_L", "L"), ("NOT_R", "R")):
        sub = [t for t, ts in zip(tris, tsides) if ts != excl] if excl else tris
        trees[key] = (BVHTree.FromPolygons(verts, sub), sub)
        sub2 = [t for t in sub if not tri_arm(t)]
        trees["NA_" + key] = (BVHTree.FromPolygons(verts, sub2), sub2)
    return trees, verts, nrm


def push_piece(o, clear, noarms, probe_set, smooth_iters, clamp_rounds, radius):
    trees, verts, nrm = probe_set
    me = o.data
    mw = o.matrix_world
    inv = mw.inverted()
    n = len(me.vertices)
    vert_side = dominant_side(o)
    pre = "NA_" if noarms else ""
    TREE_FOR = {"L": trees[pre + "NOT_R"], "R": trees[pre + "NOT_L"], "M": trees[pre + "FULL"]}
    adj = C.mesh_adjacency(me)

    def apply_deltas(deltas, normals):
        local_delta = [None] * n
        moved = 0
        for i, v in enumerate(me.vertices):
            if deltas[i] > 1e-6 and normals[i] is not None:
                d = inv.to_3x3() @ (normals[i] * deltas[i])
                v.co = v.co + d
                local_delta[i] = d
                moved += 1
        if me.shape_keys and moved:
            kbs = me.shape_keys.key_blocks
            for k in range(1, len(kbs)):
                kdata = kbs[k].data
                for i in range(n):
                    if local_delta[i] is not None:
                        kdata[i].co = kdata[i].co + local_delta[i]
            basis = kbs[0].data
            for i, v in enumerate(me.vertices):
                basis[i].co = v.co
        return moved

    def probe(w, side):
        tree, sub = TREE_FOR[side]
        co, _, ti, d = tree.find_nearest(w, radius)
        if co is None:
            return None, None
        vi = min(sub[ti], key=lambda k: (verts[k] - co).length)
        return (w - co).dot(nrm[vi]), nrm[vi]

    def measure(faces=False):
        deltas = [0.0] * n
        normals = [None] * n
        cnt = 0
        deepest = 0.0
        wcos = [mw @ v.co for v in me.vertices]
        m3 = mw.to_3x3()
        for i in range(n):
            s, bn = probe(wcos[i], vert_side[i])
            if s is None:
                continue
            # At a centre-line crease the probe can hit a sideways-facing chest
            # surface and pull the centre panel out of shape. Reject nearly
            # perpendicular normals. abs() preserves double-sided shells.
            if abs((m3 @ me.vertices[i].normal).normalized().dot(bn)) < 0.25:
                continue
            normals[i] = bn
            if s < clear:
                deltas[i] = max(deltas[i], clear - s)
                cnt += 1
                deepest = min(deepest, s)
        if faces:
            # Guards (a naive version diverged to -24mm): parallel-only
            # (|face.body| > 0.3), shallow-only (s > -0.015: deeper hits are faces
            # SPANNING a concavity), 4mm/round cap.
            me.calc_loop_triangles()
            for t in me.loop_triangles:
                a, b, c = t.vertices
                A, B, Cc = wcos[a], wcos[b], wcos[c]
                fn = (B - A).cross(Cc - A)
                if fn.length < 1e-12:
                    continue
                fn.normalize()
                cnt_side = {"L": 0, "R": 0, "M": 0}
                for vi in (a, b, c):
                    cnt_side[vert_side[vi]] += 1
                fside = "L" if cnt_side["L"] >= 2 else ("R" if cnt_side["R"] >= 2 else "M")
                for w in ((A + B + Cc) / 3, (A + B) / 2, (B + Cc) / 2, (A + Cc) / 2):
                    s, bn = probe(w, fside)
                    if s is None or s >= clear or s < -0.015:
                        continue
                    if abs(fn.dot(bn)) < 0.3:
                        continue
                    need = min(clear - s, 0.004)
                    for vi in (a, b, c):
                        if normals[vi] is None:
                            normals[vi] = bn
                        if deltas[vi] < need:
                            deltas[vi] = need
                            cnt += 1
                            deepest = min(deepest, s)
        return deltas, normals, cnt, deepest

    deltas, normals, pushed_a, deepest_a = measure()
    for _ in range(smooth_iters):
        nd = deltas[:]
        for i in range(n):
            if adj[i]:
                nd[i] = 0.5 * deltas[i] + 0.5 * sum(deltas[j] for j in adj[i]) / len(adj[i])
        deltas = nd
    apply_deltas(deltas, normals)

    residual = 0
    deepest_final = 0.0
    rounds = 0
    for rounds in range(1, clamp_rounds + 1):
        deltas, normals, residual, deepest_final = measure(faces=True)
        if residual == 0:
            break
        apply_deltas(deltas, normals)
    me.update()
    return {"clearance_m": clear, "verts": n, "phase_a_pushed": pushed_a, "phase_a_deepest_mm": C.mm(deepest_a),
            "residual": residual, "residual_deepest_mm": C.mm(deepest_final), "clamp_rounds": rounds}


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    body = C.get_body(args)
    face = C.get_face(args)
    arm = C.find_object(args.armature, "ARMATURE")
    targets = {}
    for spec in args.piece:
        name, clear, heels, noarms = parse_piece(spec)
        o = C.get_object(name, "MESH", "--piece mesh")
        targets[o.name] = (o, clear, heels, noarms)
    if args.garments or args.garment_prefix:
        if args.clearance is None:
            raise C.PipelineError("--garments/--garment-prefix need --clearance <metres>")
        for o in C.select_garments(args, skip=(body, face)):
            targets.setdefault(o.name, (o, args.clearance, args.heels, args.noarms))
    if not targets:
        raise C.PipelineError('nothing to push: pass --piece "Mesh:0.0015" or --garments "A|B" --clearance 0.0015')
    if any(t[2] for t in targets.values()):
        if not args.heels_key:
            raise C.PipelineError(":heels pieces need --heels-key <body shape key>")
        C.require_shape_key(body, args.heels_key, "--heels-key")
    for o, *_ in targets.values():
        if o in (body, face):
            raise C.PipelineError("'%s' is the body/face mesh, not a garment" % o.name)
    patterns = C.compile_patterns(args.arm_bone_patterns)
    C.ensure_object_mode()

    rep = {"pieces": {}, "probe": [s.name for s in (body, face) if s is not None], "notes": []}
    sources = [s for s in (body, face) if s is not None]
    with C.RestPose(arm):
        rest = body_bvh(sources, patterns, body, args.heels_key, False, rep["notes"])
        heeled = (body_bvh(sources, patterns, body, args.heels_key, True, rep["notes"])
                  if any(t[2] for t in targets.values()) else None)
    for name, (o, clear, use_heels, noarms) in targets.items():
        r = push_piece(o, clear, noarms, heeled if use_heels else rest,
                       args.smooth_iters, args.clamp_rounds, args.probe_radius)
        r.update(heels=use_heels, noarms=noarms)
        rep["pieces"][name] = r
        print("  %-40s A: %d verts (deepest %.1fmm) | B residual: %d (deepest %.1fmm)"
              % (name, r["phase_a_pushed"], r["phase_a_deepest_mm"], r["residual"], r["residual_deepest_mm"]))

    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
