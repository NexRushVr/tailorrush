# SPDX-License-Identifier: GPL-3.0-or-later
"""Probe bone-position offsets between a vendor outfit's armature and the base
armature: "will this vendor rig align with my base?"

Strategy:
  1. Use the open .blend (or --base-blend) that has the base armature.
  2. Import the outfit FBX into the same scene with the pipeline's own import
     (same flags, same active-object workaround) so the vendor armature is
     exactly what the pipeline would see. Nothing is saved.
  3. For every bone name that exists in BOTH armatures, compare world-space
     head positions.
  4. Report the per-axis median offset align_to_avatar would apply, offset
     statistics, and a Hips + Head two-anchor scale/translation solve.

If shared bones sit within a few millimetres, vendor weights may already suit the base.
A uniform offset is handled by align_to_avatar. A broad spread suggests checking
per-bone offsets or differences in rig proportions.

Run:
    blender --background <base.blend> --python tools/blender/probes/probe_bone_alignment.py -- \\
        --fbx <outfit.fbx> [--armature Armature] [--body-mesh Body] [--base-blend <base.blend>] \\
        [--out report.json]
"""
import os
import sys

import bpy  # type: ignore

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.dirname(_HERE))
import _probe_util as pu  # noqa: E402

# Humanoid spine-chain anchors listed first in the comparison table.
ANCHOR_PRIORITY = [
    "Hips", "Pelvis", "Root",
    "Spine", "Spine1",
    "Chest", "UpperChest", "Spine2",
    "Neck",
    "Head",
    "LeftShoulder", "RightShoulder",
    "LeftUpperArm", "RightUpperArm", "LeftArm", "RightArm",
    "LeftUpperLeg", "RightUpperLeg", "LeftLeg", "RightLeg",
]


def _v(vec, nd=4):
    return [round(float(c), nd) for c in vec]


def main():
    ap = pu.parser("probe_bone_alignment", __doc__.splitlines()[0])
    ap.add_argument("--fbx", required=True, help="Vendor outfit FBX")
    ap.add_argument("--armature", default="Armature", help="Base armature object name")
    ap.add_argument("--body-mesh", default="Body",
                    help="Base body mesh name (only anchors the importer's active object)")
    ap.add_argument("--base-blend", default=None,
                    help="Open this .blend first (default: the file Blender was started with)")
    args = ap.parse_args(pu.script_args())
    if not os.path.isfile(args.fbx):
        raise RuntimeError(f"FBX not found: {args.fbx}")

    import outfit_pipeline as op  # noqa: WPS433

    if args.base_blend:
        bpy.ops.wm.open_mainfile(filepath=args.base_blend)

    base_arm = bpy.data.objects.get(args.armature)
    if base_arm is None or base_arm.type != "ARMATURE":
        raise RuntimeError(f"base armature {args.armature!r} not found in {bpy.data.filepath or '(unsaved)'}")

    _meshes, imported_armatures = op.import_outfit_fbx(
        args.fbx, body_mesh=args.body_mesh, armature_name=args.armature)
    if not imported_armatures:
        raise RuntimeError("no armature came in with the FBX (mesh-only FBX: the pipeline "
                           "aligns those from vertex-group centroids instead)")
    vendor_arm = imported_armatures[0]

    base_bones = {b.name: b for b in base_arm.data.bones}
    vendor_bones = {b.name: b for b in vendor_arm.data.bones}
    common = set(base_bones) & set(vendor_bones)

    report = {
        "base_blend": (bpy.data.filepath or "(unsaved)").replace("\\", "/"),
        "fbx": args.fbx.replace("\\", "/"),
        "base_armature": {"name": base_arm.name, "bones": len(base_bones),
                          "translation": _v(base_arm.matrix_world.translation, 3)},
        "vendor_armature": {"name": vendor_arm.name, "bones": len(vendor_bones),
                            "translation": _v(vendor_arm.matrix_world.translation, 3)},
        "common_bones": sorted(common),
        "base_only_bones": sorted(set(base_bones) - common),
        "vendor_only_bones": sorted(set(vendor_bones) - common),
    }

    def head(arm, bone):
        return arm.matrix_world @ bone.head_local

    ordered = [n for n in ANCHOR_PRIORITY if n in common]
    ordered += sorted(n for n in common if n not in ordered)
    comparisons = []
    offsets = []
    for name in ordered:
        g = head(base_arm, base_bones[name])
        v = head(vendor_arm, vendor_bones[name])
        off = g - v
        offsets.append(off)
        comparisons.append({"bone": name, "anchor": name in ANCHOR_PRIORITY,
                            "base_head": _v(g), "vendor_head": _v(v),
                            "offset": _v(off), "distance": round(off.length, 4)})
    report["comparisons"] = comparisons

    if offsets:
        n = len(offsets)
        # Same per-axis median as align_to_avatar (vendor -> base).
        median = [sorted(o[i] for o in offsets)[n // 2] for i in range(3)]
        lengths = sorted(o.length for o in offsets)
        report["median_offset"] = [round(c, 4) for c in median]
        report["offset_distance_stats"] = {
            "count": n,
            "min": round(lengths[0], 4),
            "median": round(lengths[n // 2], 4),
            "max": round(lengths[-1], 4),
            "mean": round(sum(lengths) / n, 4),
        }

    # Two-anchor (Hips + Head) solve: uniform scale + translation. Anchors are
    # resolved through the pipeline's synonym lookup on each rig, so a base
    # spelling "Head" and a vendor spelling "head" still pair up.
    b_hips = op._resolve_bone_synonym(base_arm, op._REGION_SHOTS["hips_front"]["syn"])
    v_hips = op._resolve_bone_synonym(vendor_arm, op._REGION_SHOTS["hips_front"]["syn"])
    b_head = op._resolve_bone_synonym(base_arm, ("head",))
    v_head = op._resolve_bone_synonym(vendor_arm, ("head",))
    solve = {"anchors": {"base_hips": b_hips, "vendor_hips": v_hips,
                         "base_head": b_head, "vendor_head": v_head}}
    if b_hips and v_hips and b_head and v_head:
        g_hips, v_hips_p = head(base_arm, base_bones[b_hips]), head(vendor_arm, vendor_bones[v_hips])
        g_head, v_head_p = head(base_arm, base_bones[b_head]), head(vendor_arm, vendor_bones[v_head])
        g_torso = (g_head - g_hips).length
        v_torso = (v_head_p - v_hips_p).length
        solve.update({"base_torso_length": round(g_torso, 4),
                      "vendor_torso_length": round(v_torso, 4)})
        if v_torso > 1e-6:
            scale = g_torso / v_torso
            # Translation: dst_hips - scale * src_hips
            translate = g_hips - v_hips_p * scale
            solve.update({"uniform_scale": round(scale, 4), "translation": _v(translate)})
        else:
            solve["note"] = "vendor torso length is ~0; cannot compute scale"
    else:
        solve["note"] = "hips/head not resolved on both rigs"
    report["two_anchor_solve"] = solve
    report["ok"] = bool(common)
    return report, args.out


if __name__ == "__main__":
    pu.run(main)
