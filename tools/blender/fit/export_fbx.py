# SPDX-License-Identifier: GPL-3.0-or-later
r"""Export the armature + chosen meshes to FBX with the fixed VRChat settings, then
re-import into an empty scene and verify nothing was dropped (report only, never
saves the .blend).

Fixed settings: FBX_SCALE_UNITS with bake_space_transform off (SCALE_NONE gives
scale-100 bindposes that render invisible once rebound to a scale-1 armature, and
bake_space_transform silently drops heavy meshes), forward -Z / up Y, primary bone
axis Y / secondary X, no leaf bones, FACE smoothing, no animation, all bones kept
(physbone scaffolding bones carry no weight).

What ships: the armature plus --garments/--garment-prefix, --include-body (body +
face) and --extra meshes. An outfit FBX added to an avatar through VRCFury/Modular
Avatar must NOT contain the body (the outfit can end up rendered on a ghost body);
include it only when the FBX replaces the whole avatar model.

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/export_fbx.py -- \
        --garments "Top|Skirt" --out <ExampleOutfit.fbx> [--include-body]

Fails (exit 1) when the re-import's mesh or bone count differs from what shipped.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402

TOOL = "export_fbx"

FBX_SETTINGS = dict(
    use_selection=True,
    object_types={"ARMATURE", "MESH"},
    bake_space_transform=False,
    use_space_transform=True,
    apply_scale_options="FBX_SCALE_UNITS",
    axis_forward="-Z",
    axis_up="Y",
    primary_bone_axis="Y",
    secondary_bone_axis="X",
    add_leaf_bones=False,
    use_armature_deform_only=False,
    mesh_smooth_type="FACE",
    bake_anim=False,
)


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--out", required=True, help="FBX path to write")
    C.add_garment_args(p, "at least one of --garments/--garment-prefix/--include-body/--extra")
    p.add_argument("--include-body", action="store_true", help="also ship the body (and face) meshes")
    p.add_argument("--extra", action="append", default=[], metavar='"A|B"',
                   help="other base meshes to ship, e.g. hair (repeatable)")
    C.add_name_args(p)
    C.add_report_arg(p)
    return p


def main():
    args = C.parse_args(build_parser())
    out = os.path.abspath(args.out)
    if not out.lower().endswith(".fbx"):
        raise C.PipelineError("--out must be an .fbx path: %s" % out)
    arm = C.get_armature(args)
    body = C.find_object(args.body_mesh, "MESH")
    face = C.get_face(args)
    ship = []
    if args.garments or args.garment_prefix:
        ship += C.select_garments(args, skip=(body, face) if not args.include_body else ())
    if args.include_body:
        ship.append(C.get_body(args))
        if face is not None:
            ship.append(face)
    for n in C.split_list(args.extra):
        ship.append(C.get_object(n, "MESH", "--extra mesh"))
    ship = list(dict.fromkeys(ship))
    if not ship:
        raise C.PipelineError('nothing to export besides the armature: pass --garments "A|B", '
                              '--garment-prefix P, --include-body or --extra')
    C.ensure_object_mode()

    bones = {b.name for b in arm.data.bones}
    rep = {"fbx": out, "armature": arm.name, "shipped": {}, "warnings": []}
    for o in ship:
        gn = {g.index: g.name for g in o.vertex_groups}
        weighted = set()
        for v in o.data.vertices:
            for g in v.groups:
                if g.weight > 1e-6:
                    weighted.add(gn.get(g.group, ""))
        orphans = sorted(weighted - bones)
        if orphans:
            # verts weighted to a bone the rig lacks fall back to an ancestor in Unity
            # (the "exploding fingers"/smeared-mesh failure)
            rep["warnings"].append("%s: weighted vertex groups with no bone: %s" % (o.name, orphans[:20]))
        mods = [m for m in o.modifiers if m.type == "ARMATURE"]
        if not mods or any(m.object != arm for m in mods):
            rep["warnings"].append("%s: not bound to '%s' by exactly one Armature modifier" % (o.name, arm.name))
        sk = o.data.shape_keys
        live = [k.name for k in sk.key_blocks[1:] if abs(k.value) > 1e-6] if sk else []
        if live:
            rep["warnings"].append("%s: shape keys left non-zero (preview values travel with the file): %s"
                                   % (o.name, live[:10]))
        rep["shipped"][o.name] = {"verts": len(o.data.vertices),
                                  "keys": len(sk.key_blocks) if sk else 0,
                                  "vgroups": len(o.vertex_groups),
                                  "materials": [m.name if m else None for m in o.data.materials]}
    rep["bones"] = len(bones)

    for o in bpy.data.objects:
        o.select_set(False)
    for o in [arm] + ship:
        C.unhide(o)  # hidden objects can't be selected for export
        o.select_set(True)
        if not o.select_get():
            raise C.PipelineError("could not select '%s' for export (is its collection excluded from the view layer?)"
                                  % o.name)
    bpy.context.view_layer.objects.active = arm
    os.makedirs(os.path.dirname(out), exist_ok=True)
    res = bpy.ops.export_scene.fbx(filepath=out, **FBX_SETTINGS)
    if "FINISHED" not in res or not os.path.isfile(out):
        raise C.PipelineError("FBX export did not finish (%s)" % res)

    # --- verification pass: fresh scene, reimport, count everything --------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=out)
    got = {"meshes": {}, "armatures": {}}
    for o in bpy.data.objects:
        if o.type == "MESH":
            got["meshes"][o.name] = {"verts": len(o.data.vertices),
                                     "keys": len(o.data.shape_keys.key_blocks) if o.data.shape_keys else 0,
                                     "vgroups": len(o.vertex_groups),
                                     "materials": [m.name if m else None for m in o.data.materials]}
        elif o.type == "ARMATURE":
            got["armatures"][o.name] = {"bones": len(o.data.bones)}
    rep["reimport"] = got
    problems = []
    if len(got["meshes"]) != len(ship):
        problems.append("mesh count %d != shipped %d (missing: %s)" % (
            len(got["meshes"]), len(ship), sorted(set(rep["shipped"]) - set(got["meshes"]))))
    if len(got["armatures"]) != 1 or next(iter(got["armatures"].values()))["bones"] != len(bones):
        problems.append("armature/bone count mismatch: %s vs %d bones" % (got["armatures"], len(bones)))
    for name, info in rep["shipped"].items():
        g = got["meshes"].get(name)
        if g is not None and (g["verts"] != info["verts"] or g["keys"] != info["keys"]):
            problems.append("%s: verts/keys %d/%d after re-import, %d/%d shipped"
                            % (name, g["verts"], g["keys"], info["verts"], info["keys"]))
    rep["verified"] = not problems
    size = os.path.getsize(out)
    rep["bytes"] = size
    if problems:
        C.emit_report(rep)
        raise C.PipelineError("re-import verification failed: " + "; ".join(problems))
    C.finish(TOOL, rep, args, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
