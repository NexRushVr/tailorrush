# SPDX-License-Identifier: GPL-3.0-or-later
"""Re-import an exported outfit FBX into an empty scene and check it the way
Unity will consume it.

Checks (each reported as {"name", "ok", "detail"}):
  - exactly one armature, named --armature
  - every --expect-meshes mesh is present, no --forbid-meshes mesh is
  - each outfit mesh is bound to that armature (Armature modifier)
  - each outfit mesh has vertex groups with non-zero weights, every group
    name is a bone of the armature, and every vertex carries weight
  - every --expect-bones bone exists on the armature

Imports with ignore_leaf_bones OFF so childless end bones (Head, hands,
feet on a rig exported without leaf bones) are kept.

Run:
    blender --background --factory-startup --python tools/dev/blender_smoke/verify_export.py -- \\
        --fbx <export.fbx> --armature SynthRig --expect-meshes Shirt,Glasses \\
        --forbid-meshes SynthBody [--expect-bones Hem_Root,Hem_Tip]

Prints [AVATAR_PIPELINE] DONE {"checks": [...], ...}; the caller decides
pass/fail from the checks.
"""
import argparse
import json
import os
import sys
import traceback

import bpy  # type: ignore

DONE_PREFIX = "[AVATAR_PIPELINE] DONE "
ERROR_PREFIX = "[AVATAR_PIPELINE] ERROR: "


def _csv(text):
    return [t.strip() for t in (text or "").split(",") if t.strip()]


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="verify_export")
    ap.add_argument("--fbx", required=True)
    ap.add_argument("--armature", required=True)
    ap.add_argument("--expect-meshes", default="")
    ap.add_argument("--forbid-meshes", default="")
    ap.add_argument("--expect-bones", default="")
    args = ap.parse_args(argv)
    if not os.path.isfile(args.fbx):
        raise RuntimeError(f"FBX not found: {args.fbx}")

    bpy.ops.wm.read_homefile(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=args.fbx, ignore_leaf_bones=False,
                             automatic_bone_orientation=False, use_anim=False)

    checks = []

    def check(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    armatures = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    meshes = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
    check("single armature", len(armatures) == 1,
          f"armatures={[a.name for a in armatures]}")
    arm = next((a for a in armatures if a.name == args.armature), None)
    check(f"armature named {args.armature}", arm is not None,
          f"armatures={[a.name for a in armatures]}")
    bones = {b.name for b in arm.data.bones} if arm else set()

    for name in _csv(args.forbid_meshes):
        check(f"body mesh {name} not exported", name not in meshes,
              f"meshes={sorted(meshes)}")

    report_meshes = {}
    for name in _csv(args.expect_meshes):
        obj = meshes.get(name)
        check(f"mesh {name} exported", obj is not None, f"meshes={sorted(meshes)}")
        if obj is None:
            continue
        mods = [m.object.name if m.object else None for m in obj.modifiers if m.type == "ARMATURE"]
        check(f"{name} bound to armature", arm is not None and arm.name in mods,
              f"armature modifiers={mods}, parent={obj.parent.name if obj.parent else None}")

        group_names = {g.index: g.name for g in obj.vertex_groups}
        weighted_groups = set()
        unweighted_verts = 0
        for v in obj.data.vertices:
            total = 0.0
            for g in v.groups:
                if g.weight > 0.0:
                    weighted_groups.add(group_names.get(g.group, "?"))
                    total += g.weight
            if total <= 0.0:
                unweighted_verts += 1
        not_bones = sorted(set(group_names.values()) - bones)
        check(f"{name} has weighted vertex groups", bool(weighted_groups),
              f"{len(group_names)} groups, {len(weighted_groups)} with weights")
        check(f"{name} vertex groups match armature bones", bool(group_names) and not not_bones,
              f"groups not on armature: {not_bones}" if not_bones else f"{len(group_names)} groups, all bones")
        check(f"{name} every vertex weighted", unweighted_verts == 0,
              f"{unweighted_verts}/{len(obj.data.vertices)} verts without weight")
        report_meshes[name] = {"verts": len(obj.data.vertices),
                               "vertex_groups": sorted(group_names.values()),
                               "weighted_groups": sorted(weighted_groups)}

    for bone in _csv(args.expect_bones):
        check(f"bone {bone} on armature", bone in bones, f"{len(bones)} bones")

    return {
        "fbx": args.fbx.replace("\\", "/"),
        "armatures": [{"name": a.name, "bones": sorted(b.name for b in a.data.bones)} for a in armatures],
        "meshes": report_meshes,
        "all_meshes": sorted(meshes),
        "checks": checks,
        "ok": all(c["ok"] for c in checks),
    }


if __name__ == "__main__":
    try:
        result = main()
    except Exception as exc:
        print(ERROR_PREFIX + (" | ".join(str(exc).splitlines()) or type(exc).__name__), flush=True)
        traceback.print_exc()
        sys.exit(2)
    print(DONE_PREFIX + json.dumps(result), flush=True)
