# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that a base avatar .blend is usable by the outfit pipeline: the named
body mesh / armature / face mesh exist with the right types, the body's
vertex groups match armature bones (weight transfer copies those), the
humanoid bones the previews and chest pass look up resolve, and the add-ons
the full fit uses are registered.

Run:
    blender --background <base.blend> --python tools/blender/probes/probe_base.py -- \\
        [--body-mesh Body] [--armature Armature] [--face-mesh Face] [--out report.json]

``ok`` is false when the body mesh or armature is missing/wrong; everything
else is informational.
"""
import os
import sys

import bpy  # type: ignore

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _probe_util as pu  # noqa: E402


def _humanoid_lookups(op) -> dict:
    """The humanoid lookups the pipeline performs (region shots and
    chest_clearance_pass), taken from the pipeline's own synonym tables."""
    shots = op._REGION_SHOTS
    return {
        "hips": shots["hips_front"]["syn"],
        "chest": op._CHEST_SYNONYMS,
        "neck": op._NECK_SYNONYMS,
        "left_foot": shots["feet_front"]["syn"],
        "right_foot": shots["feet_front"]["pair"],
    }


def main():
    ap = pu.parser("probe_base", __doc__.splitlines()[0])
    ap.add_argument("--body-mesh", default="Body")
    ap.add_argument("--armature", default="Armature")
    ap.add_argument("--face-mesh", default="Face")
    args = ap.parse_args(pu.script_args())

    issues: list[str] = []
    notes: list[str] = []
    report = {
        "filepath": bpy.data.filepath or "(unsaved)",
        "object_count": len(bpy.data.objects),
        "names": {"body_mesh": args.body_mesh, "armature": args.armature,
                  "face_mesh": args.face_mesh},
    }

    body = bpy.data.objects.get(args.body_mesh)
    if body is None:
        issues.append(f"body mesh {args.body_mesh!r} not found")
        report["body"] = None
    elif body.type != "MESH":
        issues.append(f"{args.body_mesh!r} is a {body.type}, not a MESH")
        report["body"] = {"type": body.type}
    else:
        keys = body.data.shape_keys
        report["body"] = {
            "verts": len(body.data.vertices),
            "vgroups": len(body.vertex_groups),
            "shape_keys": len(keys.key_blocks) if keys else 0,
            "parent": body.parent.name if body.parent else None,
            "armature_modifiers": [m.object.name if m.object else None
                                   for m in body.modifiers if m.type == "ARMATURE"],
        }

    arm = bpy.data.objects.get(args.armature)
    if arm is None:
        issues.append(f"armature {args.armature!r} not found")
        report["armature"] = None
    elif arm.type != "ARMATURE":
        issues.append(f"{args.armature!r} is a {arm.type}, not an ARMATURE")
        report["armature"] = {"type": arm.type}
    else:
        bone_names = {b.name for b in arm.data.bones}
        report["armature"] = {
            "bones": len(bone_names),
            "deform_bones": sum(1 for b in arm.data.bones if b.use_deform),
            "rotation_euler_deg": [round(v * 57.29578, 2) for v in arm.rotation_euler],
            "scale": [round(v, 4) for v in arm.scale],
        }
        try:
            import outfit_pipeline as op  # noqa: WPS433
            resolved = {k: op._resolve_bone_synonym(arm, syn)
                        for k, syn in _humanoid_lookups(op).items()}
        except Exception as exc:  # pipeline module unavailable: report, don't fail
            resolved = {"error": str(exc)}
        report["humanoid_bones"] = resolved
        for k, v in resolved.items():
            if v is None:
                notes.append(f"no bone resolved for {k} (previews/chest pass skip it)")
        if body is not None and body.type == "MESH":
            vg = {g.name for g in body.vertex_groups}
            matched = sorted(vg & bone_names)
            report["body_vgroups_matching_bones"] = len(matched)
            report["body_vgroups_not_bones"] = sorted(vg - bone_names)
            if not matched:
                issues.append("body vertex groups match no armature bone (weight transfer "
                              "would produce nothing usable)")

    face = bpy.data.objects.get(args.face_mesh)
    if face is None:
        notes.append(f"face mesh {args.face_mesh!r} not found (only needed for face-aware tools)")
        report["face"] = None
    else:
        keys = face.data.shape_keys if face.type == "MESH" else None
        report["face"] = {"type": face.type,
                          "shape_keys": len(keys.key_blocks) if keys else 0}

    report["pipeline_addons"] = pu.pipeline_addons()
    if not report["pipeline_addons"]["elastic_clothing_fit"]:
        notes.append("Elastic Clothing Fit not registered: the full pipeline skips the fit")
    if not report["pipeline_addons"]["robust_weight_transfer"]:
        notes.append("Robust Weight Transfer not registered: weights use Blender's Data Transfer")
    report["addons"] = pu.addon_status()
    report["issues"] = issues
    report["notes"] = notes
    report["ok"] = not issues
    return report, args.out


if __name__ == "__main__":
    pu.run(main)
