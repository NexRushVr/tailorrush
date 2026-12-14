# SPDX-License-Identifier: GPL-3.0-or-later
"""Checkpoint pipeline for artsy / flowy vendor outfits: graft the vendor's
extra bones, keep the vendor's weights, no fitting.

Produces, from one source FBX:
  1. <checkpoint_blend> (+ <checkpoint_fbx> when given) - NON-DESTRUCTIVE merge:
        import -> align -> orient -> merge the vendor armature into the base
        armature (graft the EXTRA bones, keep the artist's original vertex
        weights), re-point mesh Armature modifiers at the base armature,
        drop the vendor armature. NO elastic fit, NO fit-to-body - geometry
        is untouched. This is the file the user continues on for manual
        fitting and weighting.
  2. <automated_blend> (+ <automated_fbx>) - outfit_pipeline.run_pipeline
        (elastic fit + robust weight transfer + fit-to-body) on a fresh open
        of the base. Disposable reference / fallback to diff against.
        Skipped with --checkpoint-only.

Rationale: Elastic Clothing Fit + weight transfer deform artsy/flowy meshes
badly (skirt cones collapse onto the legs, wings get mangled). The merge
keeps the vendor rig so the clothes stay weighted and undeformed on the base
skeleton; only the extra (skirt/sleeve/tail/chest) bones are grafted on so
the flowy parts stay drivable.

Caveat: the checkpoint keeps the VENDOR bind pose. If the vendor's base rests
differently from yours (rotation or height), Unity mis-positions the outfit
once it rebinds to your skeleton, and a Blender rest-pose preview cannot show
it. Treat the checkpoint as a sculpting/weighting start, or check the posed
avatar in Unity before trusting it.

CLI:
  blender --background <base.blend> --python tools/blender/checkpoint_pipeline.py -- \\
      --outfit-name N --fbx F --base-blend B \\
      --checkpoint-blend C [--checkpoint-fbx CF] \\
      (--checkpoint-only | --automated-blend A --automated-fbx AF) \\
      [--style S] [--body-mesh Body] [--armature Armature] [--face-mesh Face] \\
      [--no-orient-rotation]
"""
import json
import os
import sys
import traceback
from pathlib import Path

import bpy

_DIR = os.path.dirname(os.path.abspath(__file__))
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)
# Fresh import so edits to outfit_pipeline are picked up when this module is
# re-imported in a long-lived Blender (MCP) session. Consequence: code that
# needs to patch pipeline functions must patch THIS module's ``op`` (e.g.
# ``checkpoint_pipeline.op.import_outfit_fbx``), not a separately imported copy.
for _m in list(sys.modules):
    if _m.startswith("outfit_pipeline"):
        del sys.modules[_m]
import outfit_pipeline as op  # noqa: E402

DONE_PREFIX = "[AVATAR_PIPELINE] DONE "
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fit_help


def _log(m):
    print(f"[checkpoint] {m}", flush=True)


def merge_vendor_armature(meshes, src_arm, target_armature_name=op.DEFAULT_ARMATURE):
    """Graft the vendor armature's EXTRA bones onto the base armature, keep all weights.

    Standard humanoid bones (same name on both) are left to the base's
    existing bones - the mesh vgroups resolve by name. Extra bones (skirt_*,
    SleeveChain, ChestSecondary, TailChain, etc.) are recreated on the base armature at
    their aligned rest transform, parented to the base equivalent of their
    vendor parent. No vertex groups are cleared.

    Matching is exact-name: if the vendor and base name the same bones
    differently (e.g. a vendor "VendorChest_L" vs a base "ChestSecondary_L"), the vendor
    bone is grafted as an extra and the vertices weighted to it follow a bone
    nothing in Unity drives - remap or reweight those groups.
    """
    if src_arm is None or src_arm.type != "ARMATURE":
        return {"merged": False, "reason": "no source armature", "grafted": []}
    dst = bpy.data.objects.get(target_armature_name)
    if dst is None:
        return {"merged": False, "reason": "no target armature", "grafted": []}

    dst_names = {b.name for b in dst.data.bones}
    src_bones = {b.name: b for b in src_arm.data.bones}
    extra = [n for n in src_bones if n not in dst_names]
    if not extra:
        return {"merged": True, "grafted": [], "matched": len(src_bones), "note": "no extra bones"}

    # Resolve, per extra bone, the base parent name to attach under: walk up
    # the vendor ancestry to the first bone that exists on the base OR is
    # itself being grafted; fall back to a root-ish bone.
    def resolve_parent(bone):
        p = bone.parent
        while p is not None:
            if p.name in dst_names or p.name in extra:
                return p.name
            p = p.parent
        # default root
        for cand in ("Hips", "Pelvis", "Root", "Armature"):
            if cand in dst_names:
                return cand
        return next(iter(dst_names))  # any root as last resort

    parent_of = {n: resolve_parent(src_bones[n]) for n in extra}

    # Topological order: parents (matched or grafted) before children.
    def depth(n):
        d, p = 0, src_bones[n].parent
        while p is not None:
            d += 1
            p = p.parent
        return d
    order = sorted(extra, key=depth)

    # Capture aligned world rest matrices + lengths from src data (object mode).
    src_world = src_arm.matrix_world
    info = {}
    for n in extra:
        b = src_bones[n]
        info[n] = {
            "matrix_world": src_world @ b.matrix_local.copy(),
            "length": max(b.length, 1e-4),
        }

    # Graft into the base armature in edit mode. Via world space: copying
    # vendor-local coordinates into an armature with a different object
    # rotation lands bones rotated wrongly.
    saved_hv, saved_hg = dst.hide_viewport, dst.hide_get()
    dst.hide_viewport = False
    dst.hide_set(False)
    op.select_only([dst])
    bpy.context.view_layer.objects.active = dst
    dst_inv = dst.matrix_world.inverted()
    grafted = []
    try:
        with op.ctx_view3d():
            bpy.ops.object.mode_set(mode="EDIT")
        eb = dst.data.edit_bones
        for n in order:
            if n in eb:  # name clash safety
                continue
            m_local = dst_inv @ info[n]["matrix_world"]
            nb = eb.new(n)
            # Establish a length along local Y, then orient via matrix (sets roll).
            nb.head = (0.0, 0.0, 0.0)
            nb.tail = (0.0, info[n]["length"], 0.0)
            nb.matrix = m_local
            nb.use_deform = True
            pname = parent_of[n]
            if pname in eb:
                nb.parent = eb[pname]
            nb.use_connect = False
            grafted.append(n)
        with op.ctx_view3d():
            bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        dst.hide_viewport = saved_hv
        dst.hide_set(saved_hg)

    return {"merged": True, "grafted": grafted, "matched": len(src_bones) - len(extra)}


def run_checkpoint(outfit_name, fbx, base_blend, checkpoint_blend, style="auto", *,
                   checkpoint_fbx=None,
                   body_mesh=op.DEFAULT_BODY_MESH,
                   armature=op.DEFAULT_ARMATURE,
                   face_mesh=op.DEFAULT_FACE_MESH,
                   orient_rotation=True):
    """Checkpoint graft (pass A). ``body_mesh`` / ``armature`` / ``face_mesh``
    (the CLI's --body-mesh / --armature / --face-mesh) are threaded explicitly
    into every pipeline stage; ``face_mesh`` is only recorded. Exports
    ``checkpoint_fbx`` (armature + outfit meshes, never the body) when given.
    """
    armature_name = armature
    warnings = []
    if style == "auto":
        style = op.detect_style_from_name(outfit_name)

    op.check_base_outputs(base_blend, checkpoint_fbx)
    op.fresh_outputs([base_blend, fbx], [checkpoint_blend, checkpoint_fbx, str(checkpoint_blend) + "1",
                                        Path(checkpoint_blend).parent / "previews" / (outfit_name + "_checkpoint")])
    op.open_base(base_blend, checkpoint_blend)
    for label, name, kind in (("body mesh", body_mesh, "MESH"),
                              ("armature", armature_name, "ARMATURE")):
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != kind:
            raise RuntimeError(
                f"{label} {name!r} ({kind}) not found in {base_blend}; pass the "
                f"base's real names with --body-mesh / --armature")

    meshes, imported_armatures = op.import_outfit_fbx(
        fbx, body_mesh=body_mesh, armature_name=armature_name)
    if not meshes:
        raise RuntimeError("FBX imported no mesh objects")
    src_arm = op.source_rig_for_alignment(imported_armatures)

    # Position only (no shape fitting).
    align = op.align_to_avatar(meshes, src_arm, armature_name)
    if not align.get("applied") and align.get("reason") == "no imported armature":
        align = op.align_to_avatar_via_vertex_groups(meshes, armature_name, body_mesh=body_mesh)
    warnings.append(f"align: {align}")
    orient = op.orient_outfit(meshes, body_mesh, allow_rotation=orient_rotation)
    warnings.extend(orient.get("warnings", []))

    # Merge: graft extra bones, KEEP weights.
    merge = merge_vendor_armature(meshes, src_arm, armature_name)
    _log(f"merge: grafted {len(merge.get('grafted', []))} extra bones: {merge.get('grafted', [])[:20]}")
    if not merge.get("merged"):
        warnings.append(f"merge skipped: {merge.get('reason')}")

    # Re-point mesh Armature modifiers to the base armature (keeps existing vgroups).
    op.parent_to_armature(meshes, armature_name)
    removed = op.remove_imported_armatures(imported_armatures)

    bpy.ops.wm.save_as_mainfile(filepath=checkpoint_blend)

    if checkpoint_fbx:
        warning = "UNVERIFIED checkpoint FBX. Run export_fbx.py --verify-existing before Unity."
        warnings.append(warning)
        _log(warning)
        op.export_for_vrchat(checkpoint_fbx, meshes, armature_name, body_mesh)

    preview_dir = str(Path(checkpoint_blend).parent / "previews" / f"{outfit_name}_checkpoint")
    previews = []
    try:
        previews = op.render_previews(preview_dir, meshes, armature_name, body_mesh=body_mesh)
    except Exception as e:
        warnings.append(f"checkpoint preview failed: {e}")

    # Region shots / clipping visualization / close-ups / contact sheets -
    # each stage is warnings-not-fatal inside render_preview_extras.
    preview_extras = {"closeup_paths": [], "region_paths": [],
                      "clipping_view_paths": [], "contact_sheet_paths": []}
    try:
        preview_extras = op.render_preview_extras(
            preview_dir, meshes, armature_name, body_mesh=body_mesh,
            preview_paths=previews, warnings=warnings)
    except Exception as e:
        warnings.append(f"checkpoint preview extras failed: {e}")

    return {
        "outfit_name": outfit_name,
        "style": style,
        "body_mesh": body_mesh,
        "armature": armature_name,
        "face_mesh": face_mesh,
        "checkpoint_blend": checkpoint_blend,
        "checkpoint_fbx": checkpoint_fbx,
        "grafted_bones": merge.get("grafted", []),
        "matched_bones": merge.get("matched"),
        "removed_armatures": removed,
        "meshes": [m.name for m in meshes],
        "preview_dir": preview_dir.replace("\\", "/"),
        "preview_paths": previews,
        "contact_sheet_paths": preview_extras["contact_sheet_paths"],
        "closeup_paths": preview_extras["closeup_paths"],
        "region_paths": preview_extras["region_paths"],
        "clipping_view_paths": preview_extras["clipping_view_paths"],
        "warnings": warnings,
    }


def _main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = fit_help.HelpArgumentParser(prog="checkpoint_pipeline")
    ap.tool = "checkpoint_pipeline"
    ap.add_argument("--outfit-name", required=True)
    ap.add_argument("--fbx", required=True)
    ap.add_argument("--base-blend", required=True)
    ap.add_argument("--checkpoint-blend", required=True)
    ap.add_argument("--checkpoint-fbx", default=None,
                    help="Also export the checkpoint (armature + outfit meshes) to this FBX")
    ap.add_argument("--checkpoint-only", action="store_true",
                    help="Skip pass B (the automated elastic-fit reference)")
    ap.add_argument("--automated-blend", default=None)
    ap.add_argument("--automated-fbx", default=None)
    ap.add_argument("--style", default="auto")
    ap.add_argument("--body-mesh", default=op.DEFAULT_BODY_MESH)
    ap.add_argument("--armature", default=op.DEFAULT_ARMATURE)
    ap.add_argument("--face-mesh", default=op.DEFAULT_FACE_MESH)
    ap.add_argument("--no-orient-rotation", action="store_true",
                    help="Skip the -90X 'Y-up' flip heuristic (winged/floaty outfits)")
    ap.add_argument("--no-previews", action="store_true", help="Skip rendering for the automatic variant")
    ap.add_argument("--allow-burial", metavar="NAME=REASON", action="append", default=[],
                    help="record a reviewed burial exception for the automatic variant")
    a = ap.parse_args(argv)
    if not a.checkpoint_only and not (a.automated_blend and a.automated_fbx):
        ap.error("--automated-blend and --automated-fbx are required unless --checkpoint-only")

    names = {"body_mesh": a.body_mesh, "armature": a.armature, "face_mesh": a.face_mesh}
    result = {"outfit_name": a.outfit_name, "checkpoint_only": a.checkpoint_only}
    try:
        if not a.checkpoint_only:
            op.check_base_outputs(a.base_blend, a.automated_blend, a.automated_fbx)
        op.fresh_outputs([a.base_blend, a.fbx], [a.checkpoint_blend, a.checkpoint_fbx,
                                                a.automated_blend, a.automated_fbx])
        # Pass A: checkpoint (non-destructive merge)
        cp = run_checkpoint(a.outfit_name, a.fbx, a.base_blend, a.checkpoint_blend, a.style,
                            checkpoint_fbx=a.checkpoint_fbx,
                            orient_rotation=not a.no_orient_rotation, **names)
        result["checkpoint"] = cp
        _log("checkpoint saved -> " + a.checkpoint_blend)

        if a.checkpoint_only:
            result["automated"] = None
        else:
            # Pass B: automated (existing pipeline, fresh state). open_base
            # inside run_pipeline resets the scene, so no contamination from
            # pass A.
            auto = op.run_pipeline(a.outfit_name, a.fbx, a.base_blend,
                                   a.automated_blend, a.automated_fbx, a.style,
                                   orient_rotation=not a.no_orient_rotation, previews=not a.no_previews,
                                   allow_burial=a.allow_burial, **names)
            result["automated"] = {
                "blend": a.automated_blend, "fbx": a.automated_fbx,
                "meshes": auto.get("imported_meshes", []),
                "fit_operator": auto.get("fit_operator"),
                "weight_operator": auto.get("weight_operator"),
                "preview_dir": auto.get("preview_dir"),
                "warnings": auto.get("warnings", []),
            }
            _log("automated saved -> " + a.automated_blend)
    except Exception as e:
        fit_help.emit_error("checkpoint_pipeline", e, outfit=a.outfit_name,
                            source=Path(a.automated_blend or a.checkpoint_blend).stem,
                            report=getattr(e, "audit", None), blender=bpy.app.version_string)
        if not hasattr(e, "anchor"):
            traceback.print_exc()
        sys.exit(2)
    print(DONE_PREFIX + json.dumps(result, default=str), flush=True)


if __name__ == "__main__":
    _main()
