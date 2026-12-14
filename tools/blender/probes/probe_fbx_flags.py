# SPDX-License-Identifier: GPL-3.0-or-later
"""Probe which combination of bpy.ops.import_scene.fbx flags can import a
problematic vendor FBX (each attempt in a fresh empty scene).

This is how ignore_leaf_bones + automatic_bone_orientation were found to fix
the importer's set_pose_matrix KeyError on some vendor rigs.

Run:
    blender --background --python tools/blender/probes/probe_fbx_flags.py -- --fbx <outfit.fbx> [--out report.json]
"""
import os
import sys

import bpy  # type: ignore

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _probe_util as pu  # noqa: E402

COMBOS = [
    {"name": "default"},
    {"name": "ignore_leaf_bones", "ignore_leaf_bones": True},
    {"name": "auto_bone_orient", "automatic_bone_orientation": True},
    {"name": "ignore+auto", "ignore_leaf_bones": True, "automatic_bone_orientation": True},
    {"name": "ignore+auto+force_connect", "ignore_leaf_bones": True, "automatic_bone_orientation": True, "force_connect_children": True},
    {"name": "no_anim_no_custom_props", "use_anim": False, "use_custom_props": False},
    {"name": "no_anim+no_custom+ignore+auto", "use_anim": False, "use_custom_props": False, "ignore_leaf_bones": True, "automatic_bone_orientation": True},
    {"name": "no_prepost_rot", "use_prepost_rot": False},
    {"name": "no_prepost+ignore", "use_prepost_rot": False, "ignore_leaf_bones": True},
    {"name": "manual_orientation", "use_manual_orientation": True},
]


def main():
    ap = pu.parser("probe_fbx_flags", __doc__.splitlines()[0])
    ap.add_argument("--fbx", required=True, help="FBX file to import")
    args = ap.parse_args(pu.script_args())
    if not os.path.isfile(args.fbx):
        raise RuntimeError(f"FBX not found: {args.fbx}")

    results = []
    for combo in COMBOS:
        flags = dict(combo)
        name = flags.pop("name")
        # fresh scene
        bpy.ops.wm.read_homefile(use_empty=True)
        pre = set(bpy.data.objects)
        entry = {"combo": name, "flags": flags}
        try:
            bpy.ops.import_scene.fbx(filepath=args.fbx, **flags)
            new = [o for o in bpy.data.objects if o not in pre]
            meshes = [o for o in new if o.type == "MESH"]
            arms = [o for o in new if o.type == "ARMATURE"]
            entry.update({"status": "OK", "meshes": len(meshes), "armatures": len(arms),
                          "bones": sum(len(a.data.bones) for a in arms)})
        except Exception as e:
            lines = str(e).splitlines()
            entry.update({"status": "FAIL", "error": (lines[-1] if lines else type(e).__name__)[:200]})
        results.append(entry)
        print(f"[probe_fbx_flags] {entry['status']:5} {name:35} "
              f"{entry.get('error') or '%s mesh, %s arm' % (entry.get('meshes'), entry.get('armatures'))}",
              flush=True)

    ok_combos = [r["combo"] for r in results if r["status"] == "OK"]
    report = {"fbx": args.fbx.replace("\\", "/"), "results": results,
              "ok_combos": ok_combos, "ok": bool(ok_combos)}
    return report, args.out


if __name__ == "__main__":
    pu.run(main)
