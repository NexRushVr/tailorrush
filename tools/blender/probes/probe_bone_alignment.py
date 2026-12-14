# SPDX-License-Identifier: GPL-3.0-or-later
"""Probe bone-position offsets between a vendor outfit's armature and the base
armature: "will this vendor rig align with my base?"

Strategy:
  1. Use the open .blend (or --base-blend) that has the base armature.
  2. Import the outfit FBX into the same scene with the pipeline's own import
     (same flags, same active-object workaround) so the vendor armature is
     exactly what the pipeline would see. Nothing is saved.
  3. Compare exact matches and common humanoid aliases in world space.
  4. Report the exact-name offset the automatic aligner uses and a separate
     scale/translation diagnostic using the available humanoid anchors.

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
from mathutils import Vector  # type: ignore
from statistics import median

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.dirname(_HERE))
import _probe_util as pu  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "fit"))
from _humanoid import PROBE_ROLES, probe_anchors, probe_scale  # noqa: E402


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
    if len(imported_armatures) > 1:
        raise RuntimeError("multiple armatures in vendor FBX, export one rig per file before probing")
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

    base_roles = probe_anchors(base_bones)
    vendor_roles = probe_anchors(vendor_bones)
    roles = [r for r in PROBE_ROLES if r in base_roles and r in vendor_roles]
    anchors = [(base_roles[r], vendor_roles[r], r) for r in roles]
    used_base = {b for b, _, _ in anchors}
    used_vendor = {v for _, v, _ in anchors}
    comparisons = []
    report["alias_matches"] = [
        {"role": role, "base_bone": b, "vendor_bone": v}
        for b, v, role in anchors if b != v
    ]
    for b, v, role in anchors + [(n, n, None) for n in sorted(common - used_base - used_vendor)]:
        g = head(base_arm, base_bones[b])
        u = head(vendor_arm, vendor_bones[v])
        off = g - u
        comparisons.append({"bone": b, "vendor_bone": v, "role": role, "anchor": role is not None,
                            "base_head": _v(g), "vendor_head": _v(u),
                            "offset": _v(off), "distance": round(off.length, 4)})
    offsets = [head(base_arm, base_bones[n]) - head(vendor_arm, vendor_bones[n]) for n in common]
    report["comparisons"] = comparisons

    if offsets:
        n = len(offsets)
        # Same per-axis median as align_to_avatar (vendor -> base).
        align_offset = [sorted(o[i] for o in offsets)[n // 2] for i in range(3)]
        lengths = sorted(o.length for o in offsets)
        report["median_offset"] = [round(c, 4) for c in align_offset]
        report["offset_distance_stats"] = {
            "count": n,
            "min": round(lengths[0], 4),
            "median": round(lengths[n // 2], 4),
            "max": round(lengths[-1], 4),
            "mean": round(sum(lengths) / n, 4),
        }

    bases = {role: head(base_arm, base_bones[base_roles[role]]) for role in roles}
    vendors = {role: head(vendor_arm, vendor_bones[vendor_roles[role]]) for role in roles}
    method, scale, spans = probe_scale(bases, vendors)
    solve = {"anchors": {"base_hips": base_roles.get("Hips"), "vendor_hips": vendor_roles.get("Hips"),
                         "base_head": base_roles.get("Head"), "vendor_head": vendor_roles.get("Head")},
             "method": method, "spans": []}
    if scale is None:
        solve["note"] = "need two shared, non-coincident humanoid anchors to estimate scale"
    else:
        if method == "hips_head":
            _, _, bl, vl = spans[0]
            solve.update(base_torso_length=round(bl, 4), vendor_torso_length=round(vl, 4))
            translation = bases["Hips"] - vendors["Hips"] * scale
        else:
            used_roles = sorted({role for a, b, _, _ in spans for role in (a, b)})
            offsets = [bases[role] - vendors[role] * scale for role in used_roles]
            translation = Vector([median(o[i] for o in offsets) for i in range(3)])
        solve.update(uniform_scale=round(scale, 4), translation=_v(translation))
        for a, b, bl, vl in spans:
            solve["spans"].append({
                "roles": [a, b], "base_bones": [base_roles[a], base_roles[b]],
                "vendor_bones": [vendor_roles[a], vendor_roles[b]],
                "base_length": round(bl, 4), "vendor_length": round(vl, 4),
            })
    report["two_anchor_solve"] = solve
    report["ok"] = bool(comparisons)
    return report, args.out


if __name__ == "__main__":
    pu.run(main)
