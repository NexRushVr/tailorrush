# SPDX-License-Identifier: GPL-3.0-or-later
"""Probe FBX import inside the actual base .blend, with various pre-import
strategies to isolate name-collision issues (plain, base armature renamed,
everything hidden, base armature deleted). The base file is re-opened for
every attempt and never saved.

Run:
    blender --background --python tools/blender/probes/probe_fbx_in_base.py -- \\
        --base-blend <base.blend> --fbx <outfit.fbx> [--armature Armature] [--out report.json]
"""
import os
import sys

import bpy  # type: ignore

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _probe_util as pu  # noqa: E402


def main():
    ap = pu.parser("probe_fbx_in_base", __doc__.splitlines()[0])
    ap.add_argument("--base-blend", required=True)
    ap.add_argument("--fbx", required=True)
    ap.add_argument("--armature", default="Armature", help="Base armature object name")
    args = ap.parse_args(pu.script_args())
    for label, path in (("base .blend", args.base_blend), ("FBX", args.fbx)):
        if not os.path.isfile(path):
            raise RuntimeError(f"{label} not found: {path}")

    def attempt(label, prep_fn=None):
        bpy.ops.wm.open_mainfile(filepath=args.base_blend)
        if prep_fn:
            prep_fn()
        pre = set(bpy.data.objects)
        entry = {"strategy": label}
        try:
            bpy.ops.import_scene.fbx(filepath=args.fbx,
                                     ignore_leaf_bones=True,
                                     automatic_bone_orientation=True)
            new = [o for o in bpy.data.objects if o not in pre]
            meshes = [o for o in new if o.type == "MESH"]
            arms = [o for o in new if o.type == "ARMATURE"]
            entry.update({"status": "OK", "meshes": len(meshes), "armatures": len(arms),
                          "imported_armature_names": [a.name for a in arms]})
        except Exception as e:
            lines = str(e).splitlines()
            entry.update({"status": "FAIL", "error": (lines[-1] if lines else type(e).__name__)[:200]})
        print(f"[probe_fbx_in_base] {entry['status']:5} {label}", flush=True)
        return entry

    def _rename_arm():
        a = bpy.data.objects.get(args.armature)
        if a:
            a.name = f"{args.armature}__BASE"
            a.data.name = f"{args.armature}Data__BASE"

    def _hide_all():
        for o in bpy.data.objects:
            o.hide_viewport = True
            o.select_set(False)
        bpy.context.view_layer.objects.active = None

    def _delete_arm():
        a = bpy.data.objects.get(args.armature)
        if a:
            bpy.data.objects.remove(a, do_unlink=True)

    results = [
        attempt("plain"),
        attempt(f"rename {args.armature} -> {args.armature}__BASE", _rename_arm),
        attempt("hide all", _hide_all),
        attempt(f"delete {args.armature}", _delete_arm),
    ]
    report = {"base_blend": args.base_blend.replace("\\", "/"),
              "fbx": args.fbx.replace("\\", "/"),
              "armature": args.armature,
              "results": results,
              "ok": any(r["status"] == "OK" for r in results)}
    return report, args.out


if __name__ == "__main__":
    pu.run(main)
