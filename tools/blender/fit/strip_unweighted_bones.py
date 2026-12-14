# SPDX-License-Identifier: GPL-3.0-or-later
r"""Delete extra bones whose whole subtree carries no weight on ANY mesh.

Needed when a graft source was a full-avatar export (the vendor's whole skeleton
rides along: other hair rigs, jiggle end leaves, tails) or after deleting an
accessory mesh (its chain stays in the rig, and deleting the mesh in Unity leaves
the bone transforms behind). Only bones NOT in your base skeleton are candidates,
so base scaffolding (physbone roots, end bones outfits bind to) is never touched;
a candidate survives if any mesh in the file weights it or anything below it.
The zero-weight vertex groups named after deleted bones are dropped too.

    blender --background <graft.blend> --factory-startup \
        --python tools/blender/fit/strip_unweighted_bones.py -- \
        --base-bones <base.blend|bones.json> [--prefix Hair_] --check
    ... same with --out <stripped.blend> to apply

--base-bones reads the armature named --armature from a base .blend, or a JSON list
of bone names. --prefix limits candidates to bones starting with a prefix (and
works without --base-bones, e.g. to remove a hair option's chain after its mesh).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402

TOOL = "strip_unweighted_bones"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--base-bones", help="base .blend (armature --armature) or JSON list of the base bone names")
    p.add_argument("--prefix", action="append", default=[], help="only bones starting with PREFIX (repeatable)")
    p.add_argument("--check", action="store_true", help="report what would be deleted; write nothing")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def base_bone_names(path, arm_name):
    return C.base_bone_names(path, arm_name)


def main():
    args = C.parse_args(build_parser())
    out = None if args.check else C.check_output(args)
    arm = C.get_armature(args)
    prefixes = tuple(p for p in args.prefix if p)
    if not args.base_bones and not prefixes:
        raise C.PipelineError("say which bones are extras: --base-bones <base.blend|bones.json> and/or --prefix P")
    names = {b.name for b in arm.data.bones}
    extras = names - base_bone_names(args.base_bones, args.armature) if args.base_bones else set(names)
    if prefixes:
        extras = {n for n in extras if n.startswith(prefixes)}

    # weight-safety: every mesh in the file counts, not just the outfit
    weight = {n: 0.0 for n in extras}
    users = {}
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        gn = {g.index: g.name for g in o.vertex_groups}
        for v in o.data.vertices:
            for g in v.groups:
                nm = gn.get(g.group)
                if nm in weight:
                    weight[nm] += g.weight
                    if g.weight > 1e-4:
                        users.setdefault(nm, set()).add(o.name)

    def subtree(b):
        out_ = [b]
        for c in b.children:
            out_ += subtree(c)
        return out_

    def subtree_weighted(b):
        # non-candidate bones count as weighted: a base bone below keeps the subtree
        return any(weight.get(x.name, 1.0) > 1e-4 for x in subtree(b))

    kill = []

    def walk(b):
        if b.name in extras and not subtree_weighted(b):
            kill.append(b.name)
            return
        for c in b.children:
            walk(c)

    for r in [b for b in arm.data.bones if b.parent is None]:
        walk(r)
    doomed = sorted({x.name for rn in kill for x in subtree(arm.data.bones[rn])})
    rep = {"killed_roots": kill, "removed": doomed, "bones": [len(names), len(names) - len(doomed)],
           "kept_extras": {n: sorted(users.get(n, [])) for n in sorted(extras) if weight.get(n, 0) > 1e-4},
           "check": args.check}
    if args.check:
        C.finish(TOOL, rep, args)
        return

    C.ensure_object_mode()
    vis = C.unhide(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.data.edit_bones
    for nm in doomed:
        x = eb.get(nm)
        if x is not None:
            eb.remove(x)
    bpy.ops.object.mode_set(mode="OBJECT")
    C.rehide(vis)
    dropped = 0
    gone = set(doomed)
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        # collect NAMES up front and look each one up: removal shifts group indices
        for nm in [g.name for g in o.vertex_groups if g.name in gone]:
            g = o.vertex_groups.get(nm)
            if g is not None:
                o.vertex_groups.remove(g)
                dropped += 1
    rep["bones"][1] = len(arm.data.bones)
    rep["removed_vertex_groups"] = dropped
    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
