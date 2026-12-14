# SPDX-License-Identifier: GPL-3.0-or-later
r"""Audit a PhysBone motion study written by AvatarPipeline.MotionStudy (Unity, batch).

For every pose: how many garment vertices sit inside the body (more than 1 mm under the
baked skin), how deep, in which region (hip/thigh x front/side/back), how many of them are
new compared with standing still ("motion"), and how far each garment's settled shape moved
from the authored rest (p50/p95). Both numbers matter: a setup can reach zero penetration
by flipping a skirt up like a tutu.

Only vertices whose nearest skin point lies in the hip zone count: between knee height and
just above the spine bone (heights come from the study's humanoid bones). Unity space: Y up,
the study clone stands at the origin facing +Z.

    blender --background --factory-startup --python tools/blender/motion/audit_motion_study.py -- \
        <study dir> [--body-mesh Body] [--exclude "Face|Hair"] [--render] [--report out.json]

Writes <study dir>/audit.json (and with --report a copy elsewhere). Never touches a .blend.
Console: one "[AVATAR_PIPELINE] REPORT {...}" line, then "[AVATAR_PIPELINE] DONE {...}";
"[AVATAR_PIPELINE] ERROR: ..." and exit code 1 on failure.
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

import bpy  # noqa: F401  (Blender's Python; mathutils needs it loaded)
from mathutils import Vector
from mathutils.bvhtree import BVHTree

PREFIX = "[AVATAR_PIPELINE]"
TOOL = "audit_motion_study"
INSIDE_M = 0.001        # deeper than this under the skin counts as inside
NEAREST_M = 0.08        # only vertices within this of the skin are tested
MIN_ZONE_VERTS = 30     # garments with fewer hip-zone vertices are not reported
ORDER = ["rest", "neutral", "stride", "step_high", "seated", "squat", "side_left", "kick_back", "return"]


def parse():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog=TOOL, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("study", help="folder written by AvatarPipeline.MotionStudy (-studyOut)")
    p.add_argument("--body-mesh", help="body renderer name (default: the one the study marked as body)")
    p.add_argument("--exclude", action="append", default=[], metavar='"Face|Hair"',
                   help="renderer names or name prefixes to leave out (repeatable, '|'-separated)")
    p.add_argument("--render", action="store_true", help="also render front/side/back Workbench views per pose")
    p.add_argument("--report", help="also write the audit JSON here")
    return p.parse_args(argv)


def fail(msg):
    print("%s ERROR: %s: %s" % (PREFIX, TOOL, msg), flush=True)
    sys.exit(1)


def load_pose(study, pose):
    out = {}
    index = json.loads((study / pose / "index.json").read_text(encoding="utf-8"))
    for row in index:
        data = (study / pose / row["file"]).read_bytes()
        nv, nt = struct.unpack_from("<ii", data, 0)
        vs = struct.unpack_from("<%df" % (nv * 3), data, 8)
        ts = struct.unpack_from("<%di" % nt, data, 8 + nv * 12)
        verts = [Vector(vs[i:i + 3]) for i in range(0, nv * 3, 3)]
        tris = [tuple(ts[i:i + 3]) for i in range(0, nt, 3)]
        key = row.get("path") or row["name"]
        out[key] = {"name": row["name"], "body": bool(row.get("body")), "verts": verts, "tris": tris}
    return out


def region(p, hip_split_y):
    band = "hip" if p.y > hip_split_y else "thigh"
    ang = math.degrees(math.atan2(p.x, p.z))          # 0 = front (+Z)
    side = "front" if abs(ang) < 50 else "back" if abs(ang) > 130 else "side"
    return band + "-" + side


def pct(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * q))] if sorted_vals else 0.0


def main():
    args = parse()
    study = Path(args.study).resolve()
    if not (study / "meta.json").is_file():
        fail("%s has no meta.json (not a MotionStudy output folder)" % study)
    if (study / "error.txt").is_file():
        fail("the study failed: " + (study / "error.txt").read_text(encoding="utf-8").splitlines()[0])
    meta = json.loads((study / "meta.json").read_text(encoding="utf-8"))
    size = float(meta.get("size", 1.0))
    low, high = float(meta["knee_y"]), float(meta["spine_y"]) + 0.05 * size
    hip_split = float(meta["hips_y"]) - 0.07 * size
    excludes = [e.strip() for v in args.exclude for e in v.split("|") if e.strip()]

    poses = [p for p in ORDER if (study / p / "index.json").is_file()]
    if "rest" not in poses or "neutral" not in poses:
        fail("the study is incomplete (rest and neutral captures are required; found %s)" % poses)

    rest = load_pose(study, "rest")
    body_key = None
    if args.body_mesh:
        body_key = next((k for k, v in rest.items() if v["name"] == args.body_mesh), None)
    else:
        body_key = next((k for k, v in rest.items() if v["body"]), None)
    if body_key is None:
        fail("body renderer not found (--body-mesh %s); renderers: %s"
             % (args.body_mesh or meta.get("body_mesh"), ", ".join(sorted(v["name"] for v in rest.values()))))

    def skipped(key, entry):
        return key == body_key or any(entry["name"] == e or entry["name"].startswith(e) for e in excludes)

    report, standing = {}, {}
    for pose in poses:
        data = rest if pose == "rest" else load_pose(study, pose)
        body = data.get(body_key)
        if body is None:
            fail("pose %s has no body capture" % pose)
        tree = BVHTree.FromPolygons(body["verts"], body["tris"], all_triangles=True)
        report[pose] = {}
        for key, g in data.items():
            if skipped(key, g):
                continue
            inside, regions, zone = {}, {}, 0
            for i, p in enumerate(g["verts"]):
                loc, nrm, _, _ = tree.find_nearest(p, NEAREST_M)
                if loc is None or not (low < loc.y < high):
                    continue
                zone += 1
                s = (p - loc).dot(nrm)
                if s < -INSIDE_M:
                    inside[i] = -s * 1000.0
                    r = region(loc, hip_split)
                    regions[r] = regions.get(r, 0) + 1
            if zone < MIN_ZONE_VERTS:
                continue
            if pose == "neutral":
                standing[key] = set(inside)
            new = [i for i in inside if i not in standing.get(key, set())] if pose not in ("rest", "neutral") else []
            depths = sorted(inside.values())
            base = rest.get(key)
            dev = sorted((a - b).length for a, b in zip(g["verts"], base["verts"])) \
                if base and len(base["verts"]) == len(g["verts"]) else [0.0]
            report[pose][key] = {
                "name": g["name"], "zone": zone, "inside": len(inside), "motion": len(new),
                "max_mm": round(depths[-1], 1) if depths else 0.0, "p90_mm": round(pct(depths, 0.9), 1),
                "dev_p50_mm": round(pct(dev, 0.5) * 1000, 1), "dev_p95_mm": round(pct(dev, 0.95) * 1000, 1),
                "regions": dict(sorted(regions.items(), key=lambda kv: -kv[1])),
            }

    result = {"study": str(study).replace("\\", "/"), "root": meta.get("root"), "body": body_key,
              "zone_y": [round(low, 4), round(high, 4)], "poses": poses, "garments": report}
    text = json.dumps(result, indent=1)
    (study / "audit.json").write_text(text, encoding="utf-8")
    files = [str(study / "audit.json")]
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
        files.append(args.report)

    names = sorted({k for p in report.values() for k in p})
    print("\nverts inside the body in the hip zone, per pose:  inside / motion-induced / deepest mm")
    print("   %-36s" % "garment" + "".join("%-16s" % p for p in poses))
    for k in names:
        row = "   %-36s" % k.split("/")[-1][:36]
        for p in poses:
            r = report[p].get(k)
            row += "%-16s" % ("%d/%d/%.0f" % (r["inside"], r["motion"], r["max_mm"]) if r else "-")
        print(row)
    print("\nsettled standing shape vs authored rest (p50 / p95 mm), garments that moved more than 3 mm:")
    for k in names:
        r = report["neutral"].get(k)
        if r and r["dev_p95_mm"] > 3:
            print("   %-36s %5.1f / %5.1f" % (k.split("/")[-1][:36], r["dev_p50_mm"], r["dev_p95_mm"]))

    if args.render:
        files += render(study, poses, body_key, skipped)

    summary = {"tool": TOOL, "root": meta.get("root"), "garments": len(names),
               "standing_inside": {k.split("/")[-1]: report["neutral"][k]["inside"] for k in names if k in report["neutral"]}}
    print("%s REPORT %s" % (PREFIX, json.dumps(summary)), flush=True)
    print("%s DONE %s" % (PREFIX, json.dumps({"tool": TOOL, "out": str(study / "audit.json"), "files": files})), flush=True)


def render(study, poses, body_key, skipped):
    """Front/side/back Workbench views per pose: body in skin tone, each garment its own flat colour."""
    import colorsys
    scene = bpy.data.scenes.new("MotionStudy")
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y = 520, 620
    scene.world = bpy.data.worlds.new("MotionStudy")
    scene.world.color = (0.05, 0.05, 0.06)
    sh = scene.display.shading
    sh.light, sh.color_type, sh.show_cavity, sh.background_type = "STUDIO", "OBJECT", True, "WORLD"
    cam_data = bpy.data.cameras.new("MotionStudyCam")
    cam_data.type, cam_data.ortho_scale = "ORTHO", 1.05
    cam = bpy.data.objects.new("MotionStudyCam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    meta = json.loads((study / "meta.json").read_text(encoding="utf-8"))
    target = Vector((0, 0, (float(meta["knee_y"]) + float(meta["spine_y"])) / 2))

    def conv(p):  # Unity (Y up, front +Z) -> Blender (Z up, front -Y)
        return Vector((-p.x, -p.z, p.y))

    out = []
    for pose in poses:
        data = load_pose(study, pose)
        objs = []
        for k, (key, g) in enumerate(sorted(data.items())):
            if key != body_key and skipped(key, g):
                continue
            me = bpy.data.meshes.new(g["name"])
            me.from_pydata([conv(v) for v in g["verts"]], [], [(a, c, b) for a, b, c in g["tris"]])
            for poly in me.polygons:
                poly.use_smooth = True
            ob = bpy.data.objects.new(g["name"], me)
            ob.color = (0.85, 0.62, 0.52, 1) if key == body_key else (*colorsys.hsv_to_rgb((k * 0.13 + 0.5) % 1, 0.5, 0.85), 1)
            scene.collection.objects.link(ob)
            objs.append(ob)
        for view, d in (("front", (0, -1, 0)), ("side", (1, 0, 0)), ("back", (0, 1, 0))):
            cam.location = target + Vector(d) * 3
            cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
            path = study / ("%s_%s.png" % (pose, view))
            scene.render.filepath = str(path)
            bpy.ops.render.render(write_still=True, scene=scene.name)
            out.append(str(path))
        for ob in objs:
            bpy.data.objects.remove(ob)
    return out


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 - report every failure through the sentinel
        fail("%s: %s" % (type(e).__name__, e))
