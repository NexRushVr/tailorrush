# SPDX-License-Identifier: GPL-3.0-or-later
r"""Compare two exported FBXs mesh by mesh: vertex positions, skin weights, shape-key
names and the bone list (report only).

Before re-exporting a fix from an old .blend, prove it still reproduces the FBX that is
live: export it unchanged and compare against the shipped file. FBX bytes are not
deterministic, so compare decoded meshes to catch drift after the original export.
After the fix, compare each mesh again to confirm the intended position or weight changes.

    blender --background --factory-startup --python tools/blender/fit/compare_fbx_meshes.py -- \
        --a shipped.fbx --b reexport.fbx [--fail-on-diff] [--report cmp.json]

Exit code 0 even when they differ, unless --fail-on-diff (then 1 on any difference).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402

TOOL = "compare_fbx_meshes"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--a", required=True, help="first FBX (e.g. the shipped one)")
    p.add_argument("--b", required=True, help="second FBX (e.g. a fresh export)")
    p.add_argument("--pos-tol-mm", type=float, default=0.05, help="position difference ignored below this")
    p.add_argument("--weight-tol", type=float, default=1e-3, help="weight difference ignored below this")
    p.add_argument("--fail-on-diff", action="store_true", help="exit 1 when anything differs")
    C.add_name_args(p)
    C.add_report_arg(p)
    return p


def load(path):
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise C.PipelineError("FBX not found: %s" % path)
    bpy.ops.wm.read_homefile(use_factory_startup=True, load_ui=False, use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.fbx(filepath=path):
        raise C.PipelineError("FBX import did not finish: %s" % path)
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    out = {"bones": sorted(b.name for a in arms for b in a.data.bones), "meshes": {}}
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        gi = {g.index: g.name for g in o.vertex_groups}
        out["meshes"][C.norm_name(o.name)] = {
            "co": [tuple(o.matrix_world @ v.co) for v in o.data.vertices],
            "w": [{gi[g.group]: g.weight for g in v.groups if g.weight > 1e-6} for v in o.data.vertices],
            "keys": [k.name for k in o.data.shape_keys.key_blocks] if o.data.shape_keys else []}
    return out


def main():
    args = C.parse_args(build_parser())
    A, B = load(args.a), load(args.b)
    rep = {"a": os.path.basename(args.a), "b": os.path.basename(args.b),
           "bones_equal": A["bones"] == B["bones"], "bones": [len(A["bones"]), len(B["bones"])],
           "only_a": sorted(set(A["meshes"]) - set(B["meshes"])),
           "only_b": sorted(set(B["meshes"]) - set(A["meshes"])), "meshes": {}}
    for n in sorted(set(A["meshes"]) & set(B["meshes"])):
        a, b = A["meshes"][n], B["meshes"][n]
        if len(a["co"]) != len(b["co"]):
            rep["meshes"][n] = {"verts": [len(a["co"]), len(b["co"])]}
            continue
        dp = max((sum((x - y) ** 2 for x, y in zip(p, q)) ** 0.5 for p, q in zip(a["co"], b["co"])), default=0.0)
        dw, nw = 0.0, 0
        for wa, wb in zip(a["w"], b["w"]):
            d = max((abs(wa.get(g, 0) - wb.get(g, 0)) for g in set(wa) | set(wb)), default=0.0)
            dw = max(dw, d)
            nw += d > args.weight_tol
        rep["meshes"][n] = {"pos_mm": round(dp * 1000, 4), "weight_max": round(dw, 4), "weight_verts": nw,
                            "keys_equal": a["keys"] == b["keys"]}
    geometry = sorted(n for n, r in rep["meshes"].items()
                      if "verts" in r or r["pos_mm"] > args.pos_tol_mm or not r["keys_equal"])
    weights = sorted(n for n, r in rep["meshes"].items() if r.get("weight_verts"))
    rep["geometry_diff"] = geometry
    rep["weight_diff"] = weights
    rep["identical"] = rep["bones_equal"] and not (rep["only_a"] or rep["only_b"] or geometry or weights)
    print("@@@ bones_equal=%s %s only_a=%s only_b=%s geometry_diff=%s weight_diff=%s" % (
        rep["bones_equal"], rep["bones"], rep["only_a"], rep["only_b"], geometry, weights))
    if args.fail_on_diff and not rep["identical"]:
        C.emit_report(rep)
        raise C.PipelineError("the FBXs differ: geometry %s, weights %s, only in A %s, only in B %s, bones equal %s"
                              % (geometry, weights, rep["only_a"], rep["only_b"], rep["bones_equal"]))
    C.finish(TOOL, rep, args)


if __name__ == "__main__":
    C.run(TOOL, main)
