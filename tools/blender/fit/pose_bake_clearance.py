# SPDX-License-Identifier: GPL-3.0-or-later
r"""Pose-space clearance baked to rest: fix clipping that only appears in a pose.

Pose the armature, find garment verts buried under the posed body, push them out
along the posed body normal (+ --margin), then transport the delta back to rest
through the inverse of the vert's blended skinning matrix, so the fix holds at
rest and in the pose. Shape keys are offset alongside (absolute-coordinate rule).
Iterates up to --rounds per spec. Usually run after harmonize_weights.py --mode full
on the same skin-hugging pieces.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/pose_bake_clearance.py -- \
        --bake "squat,elbowflex:Top|Shorts" --bake "elbowflex2:Sleeves" --out <baked.blend>

Poses and --bone-map work as in pose_clip_audit.py.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402
from pose_clip_audit import eval_mesh, measure  # noqa: E402

import bpy  # noqa: E402
from mathutils import Matrix  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "pose_bake_clearance"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--bake", action="append", default=[], required=True, metavar='"pose,pose:MeshA|MeshB"',
                   help="poses (comma-separated) and the garments to fix in them (repeatable)")
    C.add_name_args(p)
    C.add_collision_args(p)
    p.add_argument("--poses", help="pose JSON (default: fit/poses_default.json)")
    p.add_argument("--bone-map", help="JSON file or inline JSON mapping roles to bones")
    C.add_heels_arg(p, "evaluate the body (and garments that carry it) with this shape key at 1.0 (default: none)")
    p.add_argument("--margin", type=float, default=0.0015, help="clearance in metres (default: %(default)s)")
    p.add_argument("--rounds", type=int, default=3, help="max rounds per spec (default: %(default)s)")
    C.add_output_args(p)
    return p


def parse_bake(spec):
    if ":" not in spec:
        raise C.PipelineError("--bake '%s' must be pose[,pose]:Mesh[|Mesh]" % spec)
    pose_names, meshes = spec.split(":", 1)
    poses = [x.strip() for x in pose_names.split(",") if x.strip()]
    targets = C.split_list([meshes])
    if not poses or not targets:
        raise C.PipelineError("--bake '%s' must be pose[,pose]:Mesh[|Mesh]" % spec)
    return poses, targets


def skin_matrix(arm, names, v):
    """Armature-space skinning matrix for vert v (weighted blend; translation-safe here
    because the full matrix is inverted per vert)."""
    M = None
    tot = 0.0
    for g in v.groups:
        if g.weight < 1e-5:
            continue
        pb = arm.pose.bones.get(names.get(g.group, ""))
        if pb is None:
            continue
        BM = pb.matrix @ pb.bone.matrix_local.inverted()
        if M is None:
            M = Matrix(([0] * 4, [0] * 4, [0] * 4, [0] * 4))
        for r in range(4):
            for c in range(4):
                M[r][c] += g.weight * BM[r][c]
        tot += g.weight
    if M is None or tot < 1e-6:
        return Matrix.Identity(4)
    for r in range(4):
        for c in range(4):
            M[r][c] /= tot
    return M


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    surfaces = C.collision_objects(args)
    body = surfaces[0]
    arm = C.get_armature(args)
    specs = [parse_bake(s) for s in args.bake]
    all_poses = sorted({p for poses, _ in specs for p in poses})
    poses, used_map = C.load_poses(arm, args.poses, args.bone_map, only=all_poses)
    pieces = {}
    for _, targets in specs:
        for t in targets:
            o = C.get_object(t, "MESH", "--bake garment")
            if o in surfaces:
                raise C.PipelineError("'%s' is the body mesh, not a garment" % t)
            pieces[t] = o
    if args.heels_key:
        C.require_shape_key(body, args.heels_key, "--heels-key")
    C.ensure_object_mode()

    saved_keys = C.set_shape_key([body] + list(pieces.values()), args.heels_key, 1.0) if args.heels_key else []
    state = C.PoseState(arm)
    arm_w3 = arm.matrix_world.to_3x3()
    report, final_poses, achieved, rest = {}, {}, {}, {}
    try:
        for (pose_list, targets), raw in zip(specs, args.bake):
            for rnd in range(args.rounds):
                moved_total = 0
                worst = 0.0
                for pn in pose_list:
                    state.apply(poses[pn])
                    dg = bpy.context.evaluated_depsgraph_get()
                    bvh = C.collision_surface(surfaces)[0]
                    for tname in targets:
                        piece = pieces[tname]
                        # world delta -> armature space -> back to rest -> piece local space
                        # (reduces to the plain inverse when piece and armature share a transform)
                        to_arm = arm_w3.inverted()
                        to_local = (piece.matrix_world.inverted() @ arm.matrix_world).to_3x3()
                        pev = piece.evaluated_get(dg)
                        pm = pev.to_mesh()
                        deltas = {}
                        for i, v in enumerate(pm.vertices):
                            w = pev.matrix_world @ v.co
                            hit = bvh.find_nearest(w)
                            if hit[0] is None:
                                continue
                            loc, nor, ti, dist = hit
                            d = (w - loc).dot(nor)
                            if d < args.margin - 0.0001:
                                deltas[i] = (loc + nor * args.margin) - w if d < 0 else nor * (args.margin - d)
                                worst = max(worst, -d)
                        pev.to_mesh_clear()
                        if not deltas:
                            continue
                        dme = piece.data
                        names = {g.index: g.name for g in piece.vertex_groups}
                        keyed = dme.shape_keys is not None
                        for i, dl in deltas.items():
                            v = dme.vertices[i]
                            M = skin_matrix(arm, names, v)
                            rest_delta = to_local @ (M.inverted().to_3x3() @ (to_arm @ dl))
                            if keyed:
                                for kbk in dme.shape_keys.key_blocks:
                                    kbk.data[i].co = kbk.data[i].co + rest_delta
                            v.co = v.co + rest_delta
                        dme.update()
                        moved_total += len(deltas)
                report["%s_round%d" % (raw, rnd)] = {"moved": moved_total, "worst_mm": round(worst * 1000, 2)}
                print("  %s round %d: moved %d, worst %.2fmm" % (raw, rnd, moved_total, worst * 1000))
                if moved_total == 0:
                    break
        # Re-audit final geometry after all rounds. A later pose can undo
        # clearance gained in an earlier one.
        state.clear()
        dg = bpy.context.evaluated_depsgraph_get()
        body_surface = C.collision_surface(surfaces)
        rest_measurements = {}
        for name, piece in pieces.items():
            rest[name], buried, edges = measure(piece, dg, body_surface, 0.0005, None)
            rest_measurements[name] = (buried, edges)
        for pn, spec in poses.items():
            state.apply(spec)
            achieved[pn] = state.achieved(spec)
            dg = bpy.context.evaluated_depsgraph_get()
            body_surface = C.collision_surface(surfaces)
            final_poses[pn] = {}
            for name, piece in pieces.items():
                metrics, _, _ = measure(piece, dg, body_surface, 0.0005, rest_measurements[name])
                final_poses[pn][name] = metrics
                print("  %s %s: final %d buried, %d triangle crossings" % (
                    pn, name, metrics["buried"], metrics["triangle_intersections"]))
    finally:
        state.restore()
        C.restore_values(saved_keys)

    C.save_blend(out)
    C.finish(TOOL, {"rounds": report, "bone_map": used_map, "margin_m": args.margin,
                    "poses": final_poses, "rest": rest, "achieved": achieved,
                    "buried_mm": 0.5}, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
