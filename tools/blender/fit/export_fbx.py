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

Use --verify-existing <file.fbx> in place of --out to check an existing file
against this blend without writing the FBX. Verification checks mesh identity,
vertex/key counts, material slot names/order, bone hierarchy, and each vertex's
normalized bone weights (absolute tolerance 0.0001).
"""
import os
from pathlib import Path
import uuid
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from _export_verify import compare_export, normalized_weights  # noqa: E402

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
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", help="FBX path to write and verify")
    mode.add_argument("--verify-existing", metavar="FILE", help="verify an existing FBX without writing it")
    C.add_garment_args(p, "at least one of --garments/--garment-prefix/--include-body/--extra")
    p.add_argument("--include-body", action="store_true", help="also ship the body (and face) meshes")
    p.add_argument("--extra", action="append", default=[], metavar='"A|B"',
                   help="other base meshes to ship, e.g. hair (repeatable)")
    p.add_argument("--rigid", action="append", default=[], metavar="MESH=BONE",
                   help="an unskinned mesh intentionally parented directly to this rig bone")
    p.add_argument("--ignore-weight-group", action="append", default=[], metavar="MESH=GROUP",
                   help="exclude a declared mask or diagnostic group from the skin comparison")
    C.add_name_args(p)
    C.add_report_arg(p)
    return p


def bone_parents(arm):
    return {bone.name: bone.parent.name if bone.parent else None for bone in arm.data.bones}


def mesh_snapshot(obj, arm, ignore=()):
    names = {group.index: group.name for group in obj.vertex_groups if group.name not in ignore}
    modifiers = [m for m in obj.modifiers if m.type == "ARMATURE"]
    if any(m.vertex_group for m in modifiers):
        raise C.PipelineError("unsupported Armature influence mask on " + obj.name
                              + ". Bake the influence into skin weights on a copy before export.")
    skin_bound = (
        arm is not None and len(modifiers) == 1 and modifiers[0].object == arm
        and modifiers[0].use_vertex_groups and modifiers[0].show_viewport and modifiers[0].show_render
    )
    bone_parent = (obj.parent_bone if arm is not None and obj.parent == arm
                   and obj.parent_type == "BONE" else None)
    weights = [
        normalized_weights((names[group.group], group.weight) for group in vertex.groups if group.group in names)
        for vertex in obj.data.vertices
    ]
    weighted_names = {name for vertex in weights for name in vertex}
    return {
        "verts": len(obj.data.vertices),
        "keys": len(obj.data.shape_keys.key_blocks) if obj.data.shape_keys else 0,
        "vgroups": len(obj.vertex_groups),
        "materials": [slot.material.name if slot.material else None for slot in obj.material_slots],
        "weighted_groups": sorted(weighted_names),
        "skin_bound": skin_bound,
        "bone_parent": bone_parent,
        "deforming_bones": sorted(b.name for b in arm.data.bones
                                  if b.use_deform and b.name in weighted_names) if arm else [],
    }, weights


def export_declarations(ship, hierarchy, rigid_args, ignored_args):
    names = {o.name: o for o in ship}
    rigid, ignored = {}, {}
    for entry in rigid_args:
        mesh, sep, bone = entry.partition("=")
        if not sep or mesh not in names or bone not in hierarchy or mesh in rigid:
            raise C.PipelineError(f"invalid --rigid {entry!r}; give each exact mesh and rig bone once")
        rigid[mesh] = bone
    for entry in ignored_args:
        mesh, sep, group = entry.partition("=")
        if not sep or mesh not in names or group not in names[mesh].vertex_groups or group in hierarchy:
            raise C.PipelineError(f"invalid --ignore-weight-group {entry!r}; give an existing non-bone group")
        ignored.setdefault(mesh, set()).add(group)
    return rigid, ignored


def main():
    args = C.parse_args(build_parser())
    out = os.path.abspath(args.out or args.verify_existing)
    if not out.lower().endswith(".fbx"):
        raise C.PipelineError("expected an .fbx path: %s" % out)
    if args.verify_existing and not os.path.isfile(out):
        raise C.PipelineError("FBX to verify was not found: %s" % out)
    if args.report:
        report_path = os.path.normcase(os.path.realpath(args.report))
        for asset in (out, bpy.data.filepath):
            if asset and os.path.normcase(os.path.realpath(asset)) == report_path:
                raise C.PipelineError("--report needs a separate path from the FBX and source blend")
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
    forbidden = {o.name for o in (body, face) if o is not None} if not args.include_body else set()
    if forbidden.intersection(o.name for o in ship):
        raise C.PipelineError("the selection includes a body or face mesh; use --include-body only for a full avatar")
    if not ship:
        raise C.PipelineError('nothing to export besides the armature: pass --garments "A|B", '
                              '--garment-prefix P, --include-body or --extra')
    C.ensure_object_mode()

    hierarchy = bone_parents(arm)
    rigid, ignored = export_declarations(ship, hierarchy, args.rigid, args.ignore_weight_group)
    arm_name = arm.name
    rep = {"fbx": out, "armature": arm_name, "shipped": {}, "warnings": [],
           "rigid": rigid, "ignored_weight_groups": {n: sorted(groups) for n, groups in ignored.items()},
           "bones": len(hierarchy), "bone_parents": hierarchy}
    source_weights = {}
    for o in ship:
        rep["shipped"][o.name], source_weights[o.name] = mesh_snapshot(o, arm, ignored.get(o.name, ()))
        sk = o.data.shape_keys
        live = [k.name for k in sk.key_blocks[1:] if abs(k.value) > 1e-6] if sk else []
        if live:
            rep["warnings"].append("%s: shape keys left non-zero (preview values travel with the file): %s"
                                   % (o.name, live[:10]))

    destination = Path(out)
    if not args.verify_existing:
        # Sibling staging preserves the meaning of relative texture references.
        out = str(destination.with_name("." + uuid.uuid4().hex + ".candidate.fbx"))
        for o in bpy.context.view_layer.objects:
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

    bpy.ops.wm.read_homefile(use_factory_startup=True, load_ui=False, use_empty=True)
    result = bpy.ops.import_scene.fbx(filepath=out)
    if "FINISHED" not in result:
        raise C.PipelineError(f"FBX re-import did not finish ({result})")
    imported_arm = C.find_object(arm_name, "ARMATURE")
    got = {"meshes": {}, "armatures": {}}
    imported_weights = {}
    for o in bpy.context.scene.objects:
        if o.type == "MESH":
            got["meshes"][o.name], imported_weights[o.name] = mesh_snapshot(o, imported_arm, ignored.get(o.name, ()))
        elif o.type == "ARMATURE":
            got["armatures"][o.name] = {"bones": len(o.data.bones), "bone_parents": bone_parents(o)}
    rep["reimport"] = got
    problems, weight_parity = compare_export(
        rep["shipped"], source_weights, arm_name, hierarchy, got, imported_weights, forbidden, rigid=rigid,
    )
    rep.update(verified=not problems, weight_parity=weight_parity, problems=problems, bytes=os.path.getsize(out))
    if problems:
        if args.report:
            C.write_json(os.path.abspath(args.report), rep)
        C.emit_report(rep)
        raise C.PipelineError("re-import verification failed: " + "; ".join(problems))
    if not args.verify_existing:
        from fit_provenance import promote
        promote(out, destination)
    C.finish(TOOL, rep, args, files=[str(destination)])


if __name__ == "__main__":
    C.run(TOOL, main)
