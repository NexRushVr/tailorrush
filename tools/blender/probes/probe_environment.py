# SPDX-License-Identifier: GPL-3.0-or-later
"""Probe a Blender session: version, scene objects, armatures, body-mesh
candidates, Elastic Clothing Fit / Robust Weight Transfer operators and
settings, relevant add-ons with versions, and the Blender MCP server state.

Run headless (optionally with a .blend to inspect):
    blender --background [file.blend] --python tools/blender/probes/probe_environment.py -- [--out report.json]

Add --factory-startup before the file to see what a no-add-on run gets.
"""
import os
import sys

import bpy  # type: ignore

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _probe_util as pu  # noqa: E402


def _objects() -> list[dict]:
    out = []
    for o in sorted(bpy.data.objects, key=lambda x: (x.type, x.name)):
        entry = {"name": o.name, "type": o.type}
        if o.type == "ARMATURE":
            entry["bones"] = len(o.data.bones)
        elif o.type == "MESH":
            entry["verts"] = len(o.data.vertices)
            entry["vgroups"] = len(o.vertex_groups)
            keys = o.data.shape_keys
            entry["shape_keys"] = len(keys.key_blocks) if keys else 0
        out.append(entry)
    return out


def _weight_transfer_operators() -> list[str]:
    # Search ALL bpy.ops namespaces for anything resembling weight transfer.
    hits = []
    for ns_name in dir(bpy.ops):
        if ns_name.startswith("_"):
            continue
        try:
            ns = getattr(bpy.ops, ns_name)
            for op_name in dir(ns):
                if op_name.startswith("_"):
                    continue
                full = f"{ns_name}.{op_name}"
                if any(k in full.lower() for k in ("weight", "transfer", "rwt", "robust")):
                    hits.append(full)
        except Exception:
            pass
    return sorted(hits)


def _weight_transfer_classes() -> list[dict]:
    # Operator classes inside any loaded module named like a weight-transfer
    # add-on (confirms the bl_idname the pipeline calls).
    from bpy.types import Operator  # type: ignore
    found = []
    for mod_name, mod in list(sys.modules.items()):
        low = mod_name.lower()
        if not (("weight" in low and "transfer" in low) or "robust" in low):
            continue
        for attr_name in dir(mod):
            attr = getattr(mod, attr_name, None)
            try:
                if isinstance(attr, type) and issubclass(attr, Operator):
                    found.append({"module": mod_name, "class": attr.__name__,
                                  "bl_idname": getattr(attr, "bl_idname", "?")})
            except Exception:
                pass
    return found


def main():
    ap = pu.parser("probe_environment", __doc__.splitlines()[0])
    args = ap.parse_args(pu.script_args())

    scene = bpy.context.scene
    report = {
        "blender_version": bpy.app.version_string,
        "binary_path": bpy.app.binary_path,
        "python_version": sys.version.split()[0],
        "background": bool(bpy.app.background),
        "factory_startup": bool(getattr(bpy.app, "factory_startup", False)),
        "filepath": bpy.data.filepath or "(unsaved)",
        "objects": _objects(),
    }

    armatures = []
    for o in bpy.data.objects:
        if o.type == "ARMATURE":
            armatures.append({
                "name": o.name,
                "bones": len(o.data.bones),
                "mesh_children": sorted(c.name for c in o.children if c.type == "MESH"),
            })
    report["armatures"] = armatures

    # Likely body mesh: the meshes with the most vertex groups.
    meshes_by_vg = sorted((o for o in bpy.data.objects if o.type == "MESH"),
                          key=lambda m: -len(m.vertex_groups))
    report["body_mesh_candidates"] = [
        {"name": m.name, "vgroups": len(m.vertex_groups), "verts": len(m.data.vertices)}
        for m in meshes_by_vg[:5]
    ]

    efit = {"fit_registered": pu.op_registered("efit.fit"),
            "props_registered": hasattr(scene, "efit_props")}
    if efit["fit_registered"]:
        efit["operators"] = sorted(o for o in dir(bpy.ops.efit) if not o.startswith("_"))
    if efit["props_registered"]:
        p = scene.efit_props
        efit["props"] = {k: str(getattr(p, k, None)) for k in
                         ("clothing_obj", "body_obj", "fit_mode", "fit_amount", "offset",
                          "use_proxy_hull", "proxy_triangles")}
    report["elastic_clothing_fit"] = efit

    report["robust_weight_transfer"] = {
        "skin_weight_transfer_registered": pu.op_registered("object.skin_weight_transfer"),
        "settings_registered": hasattr(scene, "robust_weight_transfer_settings"),
        "weight_transfer_operators": _weight_transfer_operators(),
        "operator_classes": _weight_transfer_classes(),
    }

    report["pipeline_addons"] = pu.pipeline_addons()
    report["addons"] = pu.addon_status()

    server = getattr(bpy.types, "blendermcp_server", None)
    report["blender_mcp_server"] = None if server is None else {
        "running": str(getattr(server, "running", "?")),
        "port": str(getattr(server, "port", "?")),
    }
    report["ok"] = True
    return report, args.out


if __name__ == "__main__":
    pu.run(main)
