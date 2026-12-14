# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry and alignment regressions for the automatic fit gates."""

import json
import sys
from pathlib import Path
from unittest.mock import patch

import bpy
from mathutils import Vector

BLENDER = Path(__file__).resolve().parents[2] / "blender"
sys.path[:0] = [str(BLENDER), str(BLENDER / "fit")]
import _rest_clipping as clipping
import checkpoint_pipeline as checkpoint
import outfit_pipeline as op


def mesh(name, points, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(points, [], faces)
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    return obj


def plane(name, x, flipped=False):
    return mesh(name, [(x, -.1, -.1), (x, .1, -.1), (x, .1, .1), (x, -.1, .1)],
                [(3, 2, 1, 0) if flipped else (0, 1, 2, 3)])


def check_clipping():
    bpy.ops.mesh.primitive_cube_add(size=1, location=(2, 0, 0))
    body = bpy.context.object
    body.name = "Body"
    body.scale = (2, 1.2, .8)
    body.shape_key_add(name="Basis")
    key = body.shape_key_add(name="Fit reference")
    for point in key.data:
        if point.co.x > 0:
            point.co.x += .02
    key.value = 1.0

    # Evaluated positive-X body face is x=3.04. The stocking is 0.01 mm
    # under it, and the inward-facing lining sits just outside it.
    boot = plane("Boot", 3.02, flipped=True)
    stocking = plane("Stocking", 3.03999)
    glove = mesh("Lined Glove",
                 [(x, y, z) for x in (3.018, 3.02)
                  for y, z in ((-.1, -.1), (.1, -.1), (.1, .1), (-.1, .1))],
                 [(0, 1, 2, 3), (7, 6, 5, 4)])
    glove.shape_key_add(name="Basis")
    key = glove.shape_key_add(name="Fit reference")
    for point in key.data:
        point.co.x += .024
    key.value = 1.0
    crossing = mesh("Crossing", [(2.9, -.8, 0), (2.9, .8, 0), (3.2, 0, 0)], [(0, 1, 2)])
    empty = mesh("No Surface", [], [])

    bpy.context.view_layer.update()
    reports = clipping.measure(body, [boot, stocking, glove, crossing, empty])
    b, s, g, c, e = reports
    assert (b["inside_count"], s["inside_count"], g["inside_count"]) == (4, 0, 0), reports
    assert abs(b["deepest_mm"] - 20) < .01, b
    assert c["inside_count"] == 0 and c["triangle_intersections"] > 0, c
    assert e["status"] == "unmeasurable", e
    try:
        clipping.enforce(reports[:3], "fit.blend")
    except clipping.ClippingRejected as exc:
        assert "Boot has 4/4" in str(exc), exc
    else:
        raise AssertionError("buried boot passed")
    clipping.enforce(reports[:4], "fit.blend", overrides=["Boot=Intentional fitting fixture"])
    assert b["burial_override"] == "Intentional fitting fixture", b
    try:
        clipping.enforce(reports, "fit.blend", overrides=["Boot=Fixture", "No Surface=Fixture"])
    except clipping.ClippingRejected as exc:
        assert "unmeasurable" in str(exc), exc
    else:
        raise AssertionError("unmeasurable garment passed through an override")
    print("[fixture] " + json.dumps(reports))


def armature(name):
    bpy.ops.object.armature_add()
    arm = bpy.context.object
    arm.name = name
    arm.data.bones[0].name = "Hips"
    return arm


def check_initial_save():
    from types import SimpleNamespace
    for status, active in [({"CANCELLED"}, "trial.blend"), ({"FINISHED"}, "base.blend")]:
        with patch.object(op, "bpy") as api:
            api.data = SimpleNamespace(filepath=active)
            api.ops.wm.save_as_mainfile.return_value = status
            try:
                op.open_base("base.blend", "trial.blend")
            except RuntimeError as exc:
                assert "Save As" in str(exc), exc
            else:
                raise AssertionError(("unsafe initial save", status, active))
            print("[save] refused", status, active)


def check_alignment():
    rig = armature("Armature")
    other = armature("OtherRig")
    outer = plane("Mesh Parent", 0)
    inner = plane("Mesh Child", .01)
    outer.rotation_euler.y = .3
    outer.scale = (1.6, 1.1, 1.4)
    spacer = bpy.data.objects.new("Mesh Empty", None)
    bpy.context.collection.objects.link(spacer)
    spacer.parent = outer
    inner.parent = spacer
    outer.location.z = .5
    bpy.context.view_layer.update()
    results = op.align_to_avatar_via_vertex_groups([outer, inner], body_mesh="Body", min_offset=-1)
    assert results["method"] == "bbox_center", results
    assert abs(results["z_delta"]) > .1, results
    for offset in results["mesh_deltas_m"].values():
        assert abs(offset[2] - results["z_delta"]) < .0001, results

    for obj in (outer, inner):
        group = obj.vertex_groups.new(name="Hips")
        group.add([v.index for v in obj.data.vertices], 1.0, "REPLACE")
    bpy.context.view_layer.update()
    results = op.align_to_avatar_via_vertex_groups([outer, inner], min_offset=-1)
    assert results["method"] == "vertex_groups", results
    for offset in results["mesh_deltas_m"].values():
        assert (Vector(offset) - Vector(results["median_offset"])).length < .0001, results

    # Both entry points must refuse a file with two rigs before attempting placement.
    if checkpoint.op is not op:
        modules = [op, checkpoint.op]
    else:
        modules = [op]
    from contextlib import ExitStack
    with ExitStack() as stack:
        for module in modules:
            stack.enter_context(patch.object(module, "open_base"))
            stack.enter_context(patch.object(module, "import_outfit_fbx", return_value=([inner], [other, rig])))
        calls = (
            lambda: op._fit_and_export("Outfit", "input.fbx", "base.blend", "trial.blend",
                                       "trial.fbx", previews=False),
            lambda: checkpoint.run_checkpoint("Outfit", "input.fbx", "base.blend", "trial.blend"),
        )
        for call in calls:
            try:
                call()
            except RuntimeError as exc:
                assert "multiple armatures" in str(exc), exc
            else:
                raise AssertionError("ambiguous multi-rig input reached fitting")


def check_openings_and_local_panels():
    bpy.ops.wm.read_homefile(use_factory_startup=True, load_ui=False, use_empty=True)
    points = [(x, y, z) for z in (-.1, .1) for y in (-.1, .1) for x in (-.1, .1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3),
             (0, 4, 6, 2), (1, 3, 7, 5)]
    patch = mesh("Cuff", [(.09, y, z) for y, z in [(-.01, 0), (.01, 0), (.01, .01)]], [(0, 1, 2)])
    skirt = plane("Distant skirt", .35)
    for label, missing in (("Neck", [1]), ("Wrists", [4]), ("Deleted torso", [0, 1, 2, 3])):
        opened = mesh(label, points, [f for i, f in enumerate(faces) if i not in missing])
        bpy.context.view_layer.update()
        cuff, distant = clipping.measure(opened, [patch, skirt])
        assert clipping.verdict(cuff) == "REVIEW", (label, cuff)
        assert clipping.verdict(distant) == "PASS", (label, distant)
        print("[open]", label, cuff["mixed_ray_votes"], cuff["ambiguous_vertices"])
    closed = mesh("Closed", points, faces)
    head = mesh("Face", [(x, y, z + .3) for x, y, z in points], faces)
    hood = mesh("Hood", [(.08, y, .3 + z) for y, z in [(0, 0), (.01, 0), (.01, .01)]], [(0, 1, 2)])
    verts = [(x, y, z) for x in [.08] + [.12] * 49 for y, z in
             ((-.01, -.01), (.01, -.01), (.01, .01), (-.01, .01))]
    panels = mesh("Panels", verts, [(i, i+1, i+2, i+3) for i in range(0, 200, 4)])
    bpy.context.view_layer.update()
    assert clipping.verdict(clipping.measure(closed, [hood])[0]) == "PASS"
    hood_result, local = clipping.measure(closed, [hood, panels], extra=[head])
    assert clipping.verdict(hood_result) == "REJECT", hood_result
    assert clipping.verdict(local) == "REVIEW" and local["inside_pct"] == .02, local
    assert local["deep_components"] == [{"seed": local["deep_components"][0]["seed"],
                                        "vertices": 4, "confirmed_deep": 4}], local
    assert abs(local["deepest_mm"] - 20) < .01 and not local["triangle_intersections"], local
    print("[local]", local)
    # A doubly buried patch is still buried. Closed shells must not cancel.
    extra = mesh("Extra", [(x + .02, y, z + .3) for x, y, z in points], faces)
    neck = mesh("Body seam", points, faces[:1] + faces[2:])
    cap = mesh("Neck cap", points, faces[1:2])
    lower = mesh("Open lower", points, faces[1:])
    outside = mesh("Exterior", [(x, y, -.105) for x, y in [(0, 0), (.01, 0), (0, .01)]], [(0, 1, 2)])
    bpy.context.view_layer.update()
    overlap = clipping.measure(closed, [hood], extra=[head, extra])[0]
    assert clipping.verdict(overlap) == "REJECT" and overlap["inside_count"] == 3, overlap
    joined = mesh("Joined", [(x + shift, y, z + .3) for shift in (0, .02) for x, y, z in points],
                  faces + [tuple(i + 8 for i in f) for f in faces])
    # Small closed eyes, teeth, tongue and nails plus open lash cards, all
    # in the same mesh. A cuff outside the skin must stay clear.
    verts, polys = points.copy(), faces.copy()
    for n in range(45):
        offset = len(verts)
        verts.extend((x * .04, y * .04 + (n % 15 - 7) * .011, z * .04 + .06 - .04 * (n // 15))
                     for x, y, z in points)
        polys.extend(tuple(i + offset for i in f) for f in (faces[:1] if n >= 40 else faces))
    detailed = mesh("Body with details", verts, polys)
    bpy.context.view_layer.update()
    clear = clipping.measure(detailed, [outside])[0]
    assert clipping.verdict(clear) == "PASS" and clear["inside_count"] == 0, clear
    print("[details] 40 solids and 5 open cards", clipping.verdict(clear))
    combined = clipping.measure(joined, [hood])[0]
    print("[joined]", clipping.verdict(combined), combined["inside_count"])
    assert clipping.verdict(combined) == "REJECT" and combined["inside_count"] == 3, combined
    # Duplicate every face edge, as on an export with split normals.
    split = [points[i] for face in faces for i in face]
    split_faces = [tuple(range(i, i+4)) for i in range(0, len(split), 4)]
    inner = mesh("Split inner", split, split_faces)
    outer = mesh("Split outer", [tuple(2*v for v in p) for p in split], split_faces)
    inset = mesh("Inset", [(.08, y, z) for y, z in
                 ((-.01, -.01), (.01, -.01), (.01, .01), (-.01, .01))], [(0, 1, 2, 3)])
    bpy.context.view_layer.update()
    nested = clipping.measure(inner, [inset], extra=[outer])[0]
    print("[split]", clipping.verdict(nested), nested["inside_count"], flush=True)
    assert clipping.verdict(nested) == "REJECT" and nested["inside_count"] == 4, nested
    seam = clipping.measure(neck, [patch], extra=[cap])[0]
    assert seam["body_boundary_edges"] == 0 and seam["inside_count"] == 3, seam
    exterior = clipping.measure(lower, [outside])[0]
    assert clipping.verdict(exterior) == "REVIEW", exterior
    print("[collision]", overlap["inside_count"], seam["body_boundary_edges"], clipping.verdict(exterior))
    from pose_clip_audit import measure
    import _common as C
    metric = measure(hood, bpy.context.evaluated_depsgraph_get(), C.collision_surface([closed, head]), .0005, None)
    assert metric[0]["buried"] == 3
    # Repeated self-hits must not hang the audit.
    class Endless:
        def ray_cast(self, p, direction):
            return p, None, 0, 0
    assert clipping._ray_inside(Endless(), Vector(), Vector((1, 0, 0))) is None


def check_tight_trial():
    from types import SimpleNamespace
    import tighten_fit
    bpy.ops.wm.read_homefile(use_factory_startup=True, load_ui=False, use_empty=True)
    rig = armature("Rig")
    bpy.ops.mesh.primitive_cube_add(size=2)
    body = bpy.context.object
    body.vertex_groups.new(name="Hips").add(list(range(8)), 1, "REPLACE")
    obj = mesh("Top", [(1.02, -.1, -.1), (1.02, .1, -.1), (1.02, .1, .1), (1.02, -.1, .1),
                       (1.04, 0, 0), (1.04, .01, 0), (1.045, 0, .01)], [(0, 1, 2, 3), (4, 5, 6)])
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="Tuck")
    key.data[0].co.y += .03
    bpy.context.view_layer.update()
    options = SimpleNamespace(clearance_only=False, fit_bands=[], transfer_weights=True, reach=.12)
    before = obj.data.vertices[6].co - obj.data.vertices[4].co
    r = tighten_fit.fit(obj, .003, -1, [], options, body, rig, [tighten_fit.indexed(body)])
    # On round 28 the last correction can clear the final contact.
    tri = [(0, 1, 2)]
    for remains in (False, True):
        pts = [Vector(v) for v in ((0, 0, 0), (1, 0, 0), (0, 1, 0))]
        with patch.object(tighten_fit, "BVHTree") as tree:
            tree.FromPolygons.return_value.overlap.side_effect = [[(0, 0)]] * 28 + [[(0, 0)] if remains else []]
            history = tighten_fit.clear(pts, tri, set(), [[0, 1, 2]], [], [(None, pts, tri)], None, .002)
        print("[limit]", len(history), history[-1], pts[0].z)
        assert len(history) == 29 and history[-1] == 3 * remains and abs(pts[0].z - .056) < 1e-6
    assert r["converged"] == (r["contact_vertices"][-1] == 0), r
    assert r["cloth"] == 4 and r["rigid_roots"] == [4] and abs(r["after_mm"] - 3) < .1, r
    assert (obj.data.vertices[6].co - obj.data.vertices[4].co - before).length < 1e-6
    assert abs(key.data[0].co.y - obj.data.vertices[0].co.y - .03) < 1e-6
    assert obj.vertex_groups["Hips"].weight(0) == 1 and not obj.data.vertices[5].groups


def check_export_declarations(out):
    import export_fbx

    bpy.ops.wm.read_homefile(use_factory_startup=True, load_ui=False, use_empty=True)
    rig = armature("Armature")
    cloth = plane("Top", 1)
    cloth.parent = rig
    mod = cloth.modifiers.new("Skin", "ARMATURE")
    mod.object = rig
    for name in ("Hips", "Coverage Mask"):
        cloth.vertex_groups.new(name=name).add([v.index for v in cloth.data.vertices], 1, "REPLACE")
    mod.vertex_group = "Coverage Mask"
    try:
        export_fbx.mesh_snapshot(cloth, rig)
    except export_fbx.C.PipelineError as exc:
        assert "influence mask" in str(exc)
    else:
        raise AssertionError("masked skinning was treated as full strength")
    mod.vertex_group = ""
    rigid = plane("Decoration", 1)
    rigid.parent = rig
    rigid.parent_type = "BONE"
    rigid.parent_bone = "Hips"

    with patch.object(sys, "argv", ["blender", "--", "--armature", rig.name,
                                    "--garments", "Top|Decoration", "--out", str(out / "binding-test.fbx"),
                                    "--rigid", "Decoration=Hips", "--ignore-weight-group", "Top=Coverage Mask",
                                    "--report", str(out / "binding-test.json")]):
        export_fbx.main()
    report = json.loads((out / "binding-test.json").read_text(encoding="utf-8"))
    assert report["verified"] and report["rigid"] == {"Decoration": "Hips"}, report
    assert report["ignored_weight_groups"] == {"Top": ["Coverage Mask"]}, report


def check_failure_safety(out):
    import export_fbx
    import graft_outfit
    import probe_bone_alignment as probe

    baseline = out / "binding-test.fbx"
    before = baseline.read_bytes()
    dest = out / "must-not-publish.fbx"
    args = ["blender", "--", "--armature", "Armature", "--garments", "Top", "--out", str(dest)]
    with patch.object(sys, "argv", args + ["--report", str(baseline)]):
        try:
            export_fbx.main()
        except ValueError as exc:
            assert "already exists" in str(exc), exc
        else:
            raise AssertionError("allowed a report to overwrite an FBX")
    assert not dest.exists() and baseline.read_bytes() == before

    with patch.object(sys, "argv", args), patch.object(
            export_fbx, "compare_export", return_value=(["injected parity failure"], {})):
        try:
            export_fbx.main()
        except export_fbx.C.PipelineError as exc:
            assert "injected parity failure" in str(exc), exc
        else:
            raise AssertionError("forced verification failure did not stop export")
    assert not dest.exists() and baseline.read_bytes() == before
    print("[safety] refused report alias and held failed export")

    def imported(*args, **kwargs):
        return [plane("Garment", 0)], [armature("First"), armature("Second")]

    for module, owner, fn, dest in [(probe, op, "import_outfit_fbx", "ambiguous.json"),
                                   (graft_outfit, graft_outfit, "import_fbx", "ambiguous.blend")]:
        args = ["blender", "--", "--armature", "Armature", "--fbx", str(baseline),
                "--out", str(out / dest)]
        with patch.object(sys, "argv", args), patch.object(owner, fn, side_effect=imported):
            try:
                module.main()
            except (RuntimeError, graft_outfit.C.PipelineError) as exc:
                assert "multiple armatures" in str(exc), exc
            else:
                raise AssertionError("ambiguous rigs accepted by " + module.__name__)
        assert not (out / dest).exists()
        print("[safety] refused ambiguous rig", module.__name__)


if __name__ == "__main__":
    check_clipping()
    check_initial_save()
    check_alignment()
    check_openings_and_local_panels()
    check_tight_trial()
    out = Path(sys.argv[sys.argv.index("--") + 1])
    check_export_declarations(out)
    sys.path.insert(0, str(BLENDER / "probes"))
    check_failure_safety(out)
    print("[AVATAR_PIPELINE] DONE " + json.dumps({"fixture": "review fit checks"}))
