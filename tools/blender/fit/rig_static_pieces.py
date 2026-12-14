# SPDX-License-Identifier: GPL-3.0-or-later
r"""Rig UNRIGGED vendor meshes (mesh-only product variants, loose props) onto your armature.

Modes per piece:
  transfer      nearest-surface weight transfer from the body (hugging pieces)
  bone:<Name>   rigid to one bone (props)
  feet          split left/right between the two foot bones; each half rigid to
                its foot (shoes are rigid)

    blender --background <graft_or_base.blend> --factory-startup \
        --python tools/blender/fit/rig_static_pieces.py -- \
        [--fbx <mesh_only.fbx>] --piece "<Mesh>:transfer" --piece "<Mesh>:bone:Chest" \
        --piece "<Mesh>:feet" --out <rigged.blend>

Without --fbx the pieces must already be in the .blend (e.g. an unweighted prop
that graft_outfit.py carried over).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402

TOOL = "rig_static_pieces"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--fbx", help="mesh-only FBX to import first (its armatures/empties are dropped)")
    p.add_argument("--piece", action="append", default=[], required=True, metavar='"Mesh:mode"',
                   help="Mesh:transfer | Mesh:bone:<Bone> | Mesh:feet (repeatable)")
    C.add_name_args(p)
    p.add_argument("--left-foot-bone", help="feet mode: left foot bone (default: humanoid name lookup)")
    p.add_argument("--right-foot-bone", help="feet mode: right foot bone (default: humanoid name lookup)")
    C.add_output_args(p)
    return p


def parse_spec(spec):
    if ":bone:" in spec:
        name, bn = spec.split(":bone:", 1)
        return name.strip(), "bone:" + bn.strip()
    if ":" not in spec:
        raise C.PipelineError("--piece '%s' needs a mode: Mesh:transfer, Mesh:bone:<Bone> or Mesh:feet" % spec)
    name, mode = spec.rsplit(":", 1)
    if mode not in ("transfer", "feet"):
        raise C.PipelineError("--piece '%s': unknown mode '%s'" % (spec, mode))
    return name.strip(), mode


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    specs = [parse_spec(s) for s in args.piece]
    arm = C.get_armature(args)
    body = None
    if any(mode == "transfer" for _, mode in specs):
        body = C.get_body(args)
    feet = None
    if any(mode == "feet" for _, mode in specs):
        feet = (C.resolve_bone_arg(arm, args.left_foot_bone, "LeftFoot", "--left-foot-bone"),
                C.resolve_bone_arg(arm, args.right_foot_bone, "RightFoot", "--right-foot-bone"))
    for _, mode in specs:
        if mode.startswith("bone:"):
            C.require_bone(arm, mode[5:], "--piece bone")

    rep = {"rigged": {}, "imported": [], "unrigged_imports": []}
    C.ensure_object_mode()
    imported = {}
    if args.fbx:
        fbx = os.path.abspath(args.fbx)
        if not os.path.isfile(fbx):
            raise C.PipelineError("FBX not found: %s" % fbx)
        pre = set(bpy.data.objects)
        bpy.context.view_layer.objects.active = arm
        res = bpy.ops.import_scene.fbx(filepath=fbx)
        if "FINISHED" not in res:
            raise C.PipelineError("FBX import did not finish (%s): %s" % (res, fbx))
        new = [o for o in bpy.data.objects if o not in pre]
        meshes = [o for o in new if o.type == "MESH"]
        junk = [o for o in new if o.type in ("ARMATURE", "EMPTY")]
        for o in meshes:
            mw = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mw
        for o in junk:
            bpy.data.objects.remove(o, do_unlink=True)
        for o in meshes:
            o.name = o.name.strip()
            o.data.name = o.name
            imported[o.name] = o
        rep["imported"] = sorted(imported)

    for name, mode in specs:
        o = imported.get(name) or C.get_object(name, "MESH", "--piece mesh")
        for g in list(o.vertex_groups):
            o.vertex_groups.remove(g)
        if mode == "feet":
            gl = o.vertex_groups.new(name=feet[0])
            gr = o.vertex_groups.new(name=feet[1])
            # split at the midpoint between the feet along the left-right axis from
            # the bones themselves (no +X-is-left assumption)
            lh = arm.matrix_world @ arm.data.bones[feet[0]].head_local
            rh = arm.matrix_world @ arm.data.bones[feet[1]].head_local
            mid, axis = (lh + rh) / 2.0, lh - rh
            mw = o.matrix_world
            for v in o.data.vertices:
                (gl if ((mw @ v.co) - mid).dot(axis) >= 0 else gr).add([v.index], 1.0, "REPLACE")
            rep["rigged"][o.name] = "feet (%s / %s)" % feet
        elif mode.startswith("bone:"):
            bn = mode[5:]
            g = o.vertex_groups.new(name=bn)
            g.add(list(range(len(o.data.vertices))), 1.0, "REPLACE")
            rep["rigged"][o.name] = "bone " + bn
        elif mode == "transfer":
            for g in body.vertex_groups:      # dst groups must pre-exist for NAME matching
                o.vertex_groups.new(name=g.name)
            vis = [C.unhide(o), C.unhide(body)]
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            body.select_set(True)
            bpy.context.view_layer.objects.active = body
            # data_transfer copies FROM the active object TO the selected ones. With
            # the piece active (as this tool first shipped) it wrote the piece's
            # empty groups over the body's weights and left the piece unweighted.
            with bpy.context.temp_override(active_object=body, object=body,
                                           selected_objects=[body, o], selected_editable_objects=[body, o]):
                res = bpy.ops.object.data_transfer(
                    use_reverse_transfer=False, data_type="VGROUP_WEIGHTS",
                    vert_mapping="POLYINTERP_NEAREST", layers_select_src="ALL",
                    layers_select_dst="NAME", mix_mode="REPLACE")
            body.select_set(False)
            for s in vis:
                C.rehide(s)
            total = sum(g.weight for v in o.data.vertices for g in v.groups)
            if "FINISHED" not in res or total <= 0.0:
                raise C.PipelineError("weight transfer onto '%s' produced no weights (%s)" % (o.name, res))
            rep["rigged"][o.name] = "transfer (%d groups)" % len(o.vertex_groups)
        C.bind_to_armature(o, arm)

    rep["unrigged_imports"] = sorted(n for n in imported if n not in rep["rigged"])
    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
