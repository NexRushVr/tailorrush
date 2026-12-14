# SPDX-License-Identifier: GPL-3.0-or-later
r"""Pose-space clip audit: pose the armature into extreme poses and measure garment verts
buried under the posed body (report only, never saves). Optionally renders each pose.

Rest-pose pushout and flesh-only harmonization cannot see divergence on humanoid
bones (hips vs leg in a squat, a deep elbow flex). Audit here, fix with
harmonize_weights.py --mode full (limb-following pieces) and pose_bake_clearance.py,
audit again.

Per pose and garment the report gives:
  buried / deepest_mm   verts deeper than --buried-mm under the posed body
  triangle_intersections  crossing garment/body triangle pairs, including crossings
                          with zero buried vertices (coplanar touches excluded)
  motion                verts buried in this pose that are NOT buried at rest (what
                        the motion causes, independent of rest-pose clipping)
  max_stretch           worst edge length ratio posed / rest (2.0 = an edge doubled)
  edges_over_2x         how many edges more than doubled
  achieved              per posed bone: angle actually reached and where its tail
                        went (world), so a label like "90 degrees outward" is checked

Poses come from a roles-based JSON (default: fit/poses_default.json); roles map to
your bones through common humanoid names or --bone-map. Local-space angles depend on
the rig's bone rolls; world-axis entries ({"axis", "deg"}) do not. Check the renders
once per base and tune a copy of the JSON.

--swing "ChestSecondary_L|ChestSecondary_R" adds swing poses for secondary-motion bones: all listed bones
rotate together by +-15 and +-28 degrees about their local X and Z axes (the two
directions across the bone). The motion column then shows garment regions that do
not follow the skin when those bones move (a top weighted to a bone the body does
not use). Repeat --swing for another bone set.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/pose_clip_audit.py -- \
        --garments "Top|Shorts" [--heels-key Heels] [--swing "ChestSecondary_L|ChestSecondary_R"] [--render-dir <dir>]
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils import Euler, Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

TOOL = "pose_clip_audit"
SWING_DEGS = (15.0, 28.0)


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    C.add_garment_args(p, "default: every mesh except the body, face and --exclude")
    C.add_name_args(p)
    C.add_collision_args(p)
    p.add_argument("--poses", help="pose JSON (default: fit/poses_default.json)")
    p.add_argument("--bone-map", help='JSON file or inline JSON mapping roles to bones, e.g. \'{"LeftLowerArm": "Elbow_L"}\'')
    p.add_argument("--pose", action="append", default=[], help="only these poses (repeatable; default: all)")
    p.add_argument("--swing", action="append", default=[], metavar='"Bone|Bone"',
                   help="add +-15/+-28 degree swing poses (local X and Z) for these bones, rotated together "
                        "(repeatable: one bone set per flag)")
    p.add_argument("--no-file-poses", action="store_true",
                   help="only run the --swing poses, not the pose file")
    C.add_heels_arg(p, "evaluate the body (and garments that carry it) with this shape key at 1.0, "
                       "the in-game resting state of a heeled base (default: none)")
    p.add_argument("--buried-mm", type=float, default=0.5, help="deeper than this under the skin counts as buried")
    p.add_argument("--render-dir", help="also render each pose (back and front three-quarter) into this folder")
    p.add_argument("--width", type=int, default=720)
    p.add_argument("--height", type=int, default=900)
    C.add_report_arg(p)
    return p


def eval_mesh(obj, dg, *, with_edges=False):
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        mw = ev.matrix_world
        verts = [mw @ v.co for v in me.vertices]
        me.calc_loop_triangles()
        tris = [tuple(t.vertices) for t in me.loop_triangles]
        tree = BVHTree.FromPolygons(verts, tris, all_triangles=True)
        edges = [tuple(e.vertices) for e in me.edges] if with_edges else []
        return (tree, verts, tris), edges
    finally:
        ev.to_mesh_clear()


def setup_render(scene, body, show, width, height):
    lo, hi = C.world_bounds([body])
    H = hi.z - lo.z
    target = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2))
    cam = C.add_camera(scene, "pose_audit_cam", 60)
    sun = bpy.data.objects.new("pose_audit_sun", bpy.data.lights.new("pose_audit_sun", "SUN"))
    scene.collection.objects.link(sun)
    sun.data.energy = 3.0
    sun.rotation_euler = Euler((math.radians(55), 0, math.radians(20)))
    C.use_eevee(scene)
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.film_transparent = True
    for o in bpy.data.objects:
        if o.type == "MESH":
            o.hide_render = o.name not in show
            o.hide_set(False)
    # framing from the body bounds: full height fits a 60 mm lens at ~2 body heights
    return cam, sun, target, H * 2.0


def swing_poses(arm, sets):
    """{name: {bone: (x, y, z) local Euler}} for each --swing bone set."""
    poses = {}
    for k, raw in enumerate(sets, 1):
        bones = [C.require_bone(arm, b, "--swing bone").name for b in C.split_list([raw])]
        if not bones:
            continue
        for axis, idx in (("x", 0), ("z", 2)):
            for deg in SWING_DEGS:
                for sign in (1.0, -1.0):
                    rot = [0.0, 0.0, 0.0]
                    rot[idx] = sign * deg
                    poses["swing%d_%s%+d" % (k, axis, int(sign * deg))] = {b: tuple(rot) for b in bones}
    return poses


def measure(garment, dg, body_surface, buried_m, rest):
    garment_surface, edges = eval_mesh(garment, dg, with_edges=True)
    _tree, verts, _tris = garment_surface
    bvh = body_surface[0]
    buried = set()
    deepest = 0.0
    for i, co in enumerate(verts):
        hit = bvh.find_nearest(co)
        if hit[0] is None:
            continue
        loc, nor, _idx, _d = hit
        d = (co - loc).dot(nor)
        if d < -buried_m:
            buried.add(i)
            deepest = max(deepest, -d)
    out = {"buried": len(buried), "deepest_mm": C.mm(deepest), "verts": len(verts),
           "triangle_intersections": C.triangle_crossings(garment_surface, body_surface)}
    if rest is not None:
        rest_buried, rest_len = rest
        out["motion"] = len(buried - rest_buried)
        ratios = [(verts[a] - verts[b]).length / rest_len[k] for k, (a, b) in enumerate(edges)
                  if k < len(rest_len) and rest_len[k] > 1e-7]
        out["max_stretch"] = round(max(ratios), 3) if ratios else 1.0
        out["edges_over_2x"] = sum(1 for r in ratios if r > 2.0)
    return out, buried, [(verts[a] - verts[b]).length for a, b in edges]


def main():
    args = C.parse_args(build_parser())
    surfaces = C.collision_objects(args)
    body = surfaces[0]
    arm = C.get_armature(args)
    garments = C.select_garments(args, skip=surfaces, default_all=True)
    if args.heels_key:
        C.require_shape_key(body, args.heels_key, "--heels-key")
    poses, used_map = ({}, {}) if args.no_file_poses else C.load_poses(arm, args.poses, args.bone_map,
                                                                       only=args.pose or None)
    poses.update(swing_poses(arm, args.swing))
    if not poses:
        raise C.PipelineError("no poses to run (--no-file-poses without --swing)")
    C.ensure_object_mode()
    buried_m = args.buried_mm / 1000.0

    scene = bpy.context.scene
    renders = []
    if args.render_dir:
        if any(os.path.basename(name) != name or ":" in name for name in poses):
            raise C.PipelineError("pose names must not contain paths")
        os.makedirs(os.path.abspath(args.render_dir), exist_ok=True)
        show = {o.name for o in surfaces + garments}
        if os.environ.get("AVATAR_PIPELINE_CPU_RENDER") == "1":
            from render_fit_sheet import PALETTE, SKIN
            for o in surfaces:
                o.color = (*SKIN, 1.0)
            for i, o in enumerate(garments):
                o.color = (*PALETTE[i % len(PALETTE)], 1.0)
        cam, sun, target, dist = setup_render(scene, body, show, args.width, args.height)

    saved_keys = C.set_shape_key([body] + garments, args.heels_key, 1.0) if args.heels_key else []
    state = C.PoseState(arm)
    report, achieved, rest_rep = {}, {}, {}
    try:
        # rest baseline: what is already buried without motion, and rest edge lengths
        state.clear()
        dg = bpy.context.evaluated_depsgraph_get()
        body_surface = C.collision_surface(surfaces)
        rest = {}
        for g in garments:
            r, buried, lens = measure(g, dg, body_surface, buried_m, None)
            rest[g.name] = (buried, lens)
            rest_rep[g.name] = r
        for pose_name, spec in poses.items():
            state.apply(spec)
            achieved[pose_name] = state.achieved(spec)
            dg = bpy.context.evaluated_depsgraph_get()
            body_surface = C.collision_surface(surfaces)
            rep = {}
            for g in garments:
                rep[g.name] = measure(g, dg, body_surface, buried_m, rest[g.name])[0]
            report[pose_name] = rep
            print("  %-14s %s" % (pose_name, ", ".join("%s %d/%.1fmm motion %d stretch x%.2f crossings %d" % (
                k, v["buried"], v["deepest_mm"], v["motion"], v["max_stretch"],
                v["triangle_intersections"]) for k, v in rep.items())))
            if args.render_dir:
                for tag, yaw in (("back", 180.0), ("front34", -45.0)):
                    C.aim_camera(cam, target, yaw, dist)
                    # the sun turns with the camera, or back shots render as a silhouette
                    sun.rotation_euler = Euler((math.radians(55), 0, math.radians(20 + yaw)))
                    path = os.path.join(os.path.abspath(args.render_dir), "%s_%s.png" % (pose_name, tag))
                    scene.render.filepath = path
                    with C.preview(scene):
                        bpy.ops.render.render(write_still=True)
                    renders.append(path)
    finally:
        state.restore()
        C.restore_values(saved_keys)

    C.finish(TOOL, {"poses": report, "rest": rest_rep, "achieved": achieved, "bone_map": used_map,
                    "renders": renders}, args, files=renders)


if __name__ == "__main__":
    C.run(TOOL, main)
