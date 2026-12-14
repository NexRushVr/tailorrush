# SPDX-License-Identifier: GPL-3.0-or-later
"""Dump the sorted, de-duplicated bone names of the open .blend (every armature
object and armature datablock, or one named armature object). Useful for
comparing a vendor rig with the base before a checkpoint graft.

Run:
    blender --background <base.blend> --python tools/blender/probes/probe_base_bones.py -- \\
        [--armature Armature] [--out bones.json]

Over MCP, import this module and call ``collect_bones(armature_name)``.
"""
import os
import sys

import bpy  # type: ignore

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _probe_util as pu  # noqa: E402


def collect_bones(armature_name: str | None = None) -> dict:
    """Return {"armatures": [...], "bones": [...], "count": N}. With
    ``armature_name`` only that armature object is read; otherwise all
    armature objects plus orphan armature datablocks are merged."""
    names: set[str] = set()
    armatures: list[str] = []
    if armature_name:
        ob = bpy.data.objects.get(armature_name)
        if ob is None or ob.type != "ARMATURE":
            raise RuntimeError(f"armature {armature_name!r} not found")
        armatures.append(ob.name)
        names.update(b.name for b in ob.data.bones)
    else:
        for ob in bpy.data.objects:
            if ob.type == "ARMATURE":
                armatures.append(ob.name)
                names.update(b.name for b in ob.data.bones)
        for arm in bpy.data.armatures:
            names.update(b.name for b in arm.bones)
    bones = sorted(names)
    return {"armatures": sorted(armatures), "bones": bones, "count": len(bones)}


def main():
    ap = pu.parser("probe_base_bones", __doc__.splitlines()[0])
    ap.add_argument("--armature", default=None,
                    help="Only read this armature object (default: every armature)")
    args = ap.parse_args(pu.script_args())
    report = collect_bones(args.armature)
    report["filepath"] = bpy.data.filepath or "(unsaved)"
    report["ok"] = report["count"] > 0
    return report, args.out


if __name__ == "__main__":
    pu.run(main)
