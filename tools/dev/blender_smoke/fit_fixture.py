# SPDX-License-Identifier: GPL-3.0-or-later
r"""Synthetic base avatar + vendor outfit for the fit-tool smoke test (no purchased assets).

    blender --background --factory-startup \
        --python tools/dev/blender_smoke/fit_fixture.py -- --out-dir <tempdir>

Writes into --out-dir:
  synth_base.blend   armature "SynthRig" (humanoid bones + ChestSecondary_L/R jiggle bones and a
                     ChestSecondaryCenter bone the body carries NO weight on), skinned
                     "SynthBody" (T-pose, facing -Y) with a "Heels" shape key and two
                     duplicate coincident shells on its back (z-fighting test) next to
                     one single shell
  synth_stock.blend  the same body as the vendor's "stock" base: same topology, the
                     waist band 10 mm narrower (conform / vendor-baseline tests)
  synth_wrongbase.blend  the stock body shifted 12 cm (a base the vendor did NOT use)
  synth_vendor.fbx   armature "VendorRig" = same bone names, UpperArm_L raised 15 mm
                     (exercises the re-rest), plus a weighted vendor-only chain
                     SkirtChain_0..2 (rolled 35 degrees) and an unweighted chain
                     Unused_0..1; a skinned
                     "Top" (bodice that dips 3 mm into the chest and partly rides the
                     ChestSecondaryCenter bone, sleeves authored around the vendor arm, one
                     sleeve vertex with no weight at all, peplum on the skirt chain), a
                     "Wrap" band meant to sit over the Top but authored 2 mm inside it,
                     "Heels" (one platform per foot, rigid to its foot bone, the
                     foot sunk 30 mm into it) and a rigid, unweighted "Buckle"

The Heels key raises the heel of each foot and, purely so the key has something
to hand to a torso garment, nudges the chest forward 4 mm.
"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

PREFIX = "[AVATAR_PIPELINE]"

ARM_OFFSET = Vector((0.0, 0.0, 0.015))   # vendor UpperArm_L rest offset
STOCK_BAND = (0.94, 1.09)                # waist band where the stock body is narrower
STOCK_INSET = 0.010                      # ... by this much (the target body is wider there)
SHELL_Z = 1.33                           # duplicate shells on the back at this height
SKIRT_ROLL_DEG = 35.0                    # vendor SkirtChain_* bone roll
TORSO_RX, TORSO_RY = 0.15, 0.11
TORSO_Z = (0.80, 1.40)
ARM_Z, ARM_R = 1.33, 0.045
LEG_X, LEG_R = 0.10, 0.07


def argv():
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


# ---- skeleton -------------------------------------------------------------------

def bone_table(vendor):
    t = [("Hips", (0, 0, 0.85), (0, 0, 0.95), None),
         ("Spine", (0, 0, 0.95), (0, 0, 1.10), "Hips"),
         ("Chest", (0, 0, 1.10), (0, 0, 1.35), "Spine"),
         ("Neck", (0, 0, 1.35), (0, 0, 1.45), "Chest"),
         ("Head", (0, 0, 1.45), (0, 0, 1.70), "Neck"),
         ("ChestSecondaryCenter", (0, -0.10, 1.20), (0, -0.16, 1.20), "Chest")]
    for s, sx in (("L", 1.0), ("R", -1.0)):
        t += [("ChestSecondary_" + s, (0.075 * sx, -0.09, 1.20), (0.075 * sx, -0.16, 1.20), "Chest"),
              ("Shoulder_" + s, (0.03 * sx, 0, ARM_Z), (0.17 * sx, 0, ARM_Z), "Chest"),
              ("UpperArm_" + s, (0.17 * sx, 0, ARM_Z), (0.45 * sx, 0, ARM_Z), "Shoulder_" + s),
              ("LowerArm_" + s, (0.45 * sx, 0, ARM_Z), (0.70 * sx, 0, ARM_Z), "UpperArm_" + s),
              ("Hand_" + s, (0.70 * sx, 0, ARM_Z), (0.80 * sx, 0, ARM_Z), "LowerArm_" + s),
              ("UpperLeg_" + s, (LEG_X * sx, 0, 0.85), (LEG_X * sx, 0, 0.47), "Hips"),
              ("LowerLeg_" + s, (LEG_X * sx, 0, 0.47), (LEG_X * sx, 0, 0.09), "UpperLeg_" + s),
              ("Foot_" + s, (LEG_X * sx, 0, 0.09), (LEG_X * sx, -0.12, 0.02), "LowerLeg_" + s)]
    if vendor:
        t = [(n, tuple(Vector(h) + ARM_OFFSET), tuple(Vector(tl) + ARM_OFFSET), p) if n == "UpperArm_L"
             else (n, h, tl, p) for n, h, tl, p in t]
        t += [("SkirtChain_0", (0, 0.11, 0.86), (0, 0.13, 0.80), "Hips"),
              ("SkirtChain_1", (0, 0.13, 0.80), (0, 0.15, 0.74), "SkirtChain_0"),
              ("SkirtChain_2", (0, 0.15, 0.74), (0, 0.17, 0.68), "SkirtChain_1"),
              ("Unused_0", (0, 0.05, 1.70), (0, 0.05, 1.78), "Head"),
              ("Unused_1", (0, 0.05, 1.78), (0, 0.05, 1.86), "Unused_0")]
    return t


def build_armature(name, vendor):
    arm_data = bpy.data.armatures.new(name)
    arm = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for n, h, t, p in bone_table(vendor):
        eb = arm_data.edit_bones.new(n)
        eb.head, eb.tail = Vector(h), Vector(t)
        if n.startswith("SkirtChain"):
            eb.roll = math.radians(SKIRT_ROLL_DEG)   # the graft must keep vendor rolls
        if p:
            eb.parent = arm_data.edit_bones[p]
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm


# ---- geometry -------------------------------------------------------------------

def add_tube(bm, start, end, radius, segs, rings, cap=True, frame_up=None):
    """Closed tube along start->end; radius(t, ang) -> (rx, ry) or a float."""
    start, end = Vector(start), Vector(end)
    axis = (end - start).normalized()
    up = Vector(frame_up) if frame_up else (Vector((0, 0, 1)) if abs(axis.z) < 0.9 else Vector((0, -1, 0)))
    u = axis.cross(up).normalized()
    w = axis.cross(u).normalized()
    grid = []
    for i in range(rings + 1):
        t = i / rings
        c = start.lerp(end, t)
        row = []
        for j in range(segs):
            ang = 2.0 * math.pi * j / segs
            r = radius(t, ang) if callable(radius) else radius
            rx, ry = (r, r) if not isinstance(r, tuple) else r
            row.append(bm.verts.new(c + u * (math.cos(ang) * rx) + w * (math.sin(ang) * ry)))
        grid.append(row)
    for i in range(rings):
        for j in range(segs):
            k = (j + 1) % segs
            bm.faces.new((grid[i][j], grid[i][k], grid[i + 1][k], grid[i + 1][j]))
    if cap:
        for row, c in ((grid[0], start), (grid[-1], end)):
            cv = bm.verts.new(c)
            for j in range(segs):
                bm.faces.new((cv, row[(j + 1) % segs], row[j]))
    return grid


def torso_point(ang, z, off):
    """Point on the body torso (elliptical, with a shaped chest) pushed `off` along the radius."""
    x, y = math.cos(ang) * TORSO_RX, math.sin(ang) * TORSO_RY
    if y < 0.0:
        for sx in (1.0, -1.0):
            d2 = (x - 0.075 * sx) ** 2 + (z - 1.20) ** 2
            y -= 0.035 * math.exp(-d2 / (2 * 0.04 ** 2))
    d = Vector((x, y, 0.0))
    n = d.normalized()
    return Vector((x, y, z)) + n * off


def add_torso_like(bm, z0, z1, rings, segs, off_fn, cap):
    grid = []
    for i in range(rings + 1):
        z = z0 + (z1 - z0) * i / rings
        grid.append([bm.verts.new(torso_point(2 * math.pi * j / segs, z, off_fn(2 * math.pi * j / segs, z)))
                     for j in range(segs)])
    for i in range(rings):
        for j in range(segs):
            k = (j + 1) % segs
            bm.faces.new((grid[i][j], grid[i][k], grid[i + 1][k], grid[i + 1][j]))
    if cap:
        for row, z in ((grid[0], z0), (grid[-1], z1)):
            cv = bm.verts.new((0.0, 0.0, z))
            for j in range(segs):
                bm.faces.new((cv, row[(j + 1) % segs], row[j]))
    return grid


def finish_mesh(name, bm):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def seg_dist(p, a, b):
    ab = b - a
    t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.length_squared, 1e-12)))
    return (p - (a + ab * t)).length


def skin_nearest(ob, arm, bones=None, k=2):
    """Inverse-square weights to the k nearest bone segments (world space)."""
    segs = [(b.name, arm.matrix_world @ b.head_local, arm.matrix_world @ b.tail_local)
            for b in arm.data.bones if bones is None or b.name in bones]
    groups = {}
    for v in ob.data.vertices:
        p = ob.matrix_world @ v.co
        near = sorted((seg_dist(p, a, b), n) for n, a, b in segs)[:k]
        inv = [(1.0 / max(d, 1e-4) ** 2, n) for d, n in near]
        tot = sum(w for w, _ in inv)
        for w, n in inv:
            g = groups.get(n) or ob.vertex_groups.new(name=n)
            groups[n] = g
            g.add([v.index], w / tot, "REPLACE")


def bind(ob, arm):
    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    ob.parent = arm


def build_body(arm):
    bm = bmesh.new()
    add_torso_like(bm, TORSO_Z[0], TORSO_Z[1], 24, 32, lambda a, z: 0.0, cap=True)
    add_tube(bm, (0, 0, 1.38), (0, 0, 1.48), 0.05, 16, 3)
    bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=0.10,
                              matrix=Matrix.Translation((0, 0, 1.56)))
    for sx in (1.0, -1.0):
        add_tube(bm, (0.14 * sx, 0, ARM_Z), (0.80 * sx, 0, ARM_Z), ARM_R, 16, 22)
        add_tube(bm, (LEG_X * sx, 0, 0.88), (LEG_X * sx, 0, 0.08), LEG_R, 16, 20)
        add_tube(bm, (LEG_X * sx, 0.05, 0.04), (LEG_X * sx, -0.17, 0.04), 0.04, 12, 8)
    # flat "nail" shells on the back: two coincident 0.08 mm apart (the outer one 0.4 mm
    # off the skin) and one single shell as a control
    for x, dy in ((0.0, 0.0), (0.0, -0.00008), (0.05, 0.0)):
        y = TORSO_RY + 0.0004 + 0.00075 + dy
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.LocRotScale((x, y, SHELL_Z), None, (0.006, 0.0015, 0.006)))
    body = finish_mesh("SynthBody", bm)
    skin_nearest(body, arm, bones={b.name for b in arm.data.bones} - {"ChestSecondaryCenter"})
    bind(body, arm)
    body.shape_key_add(name="Basis", from_mix=False)
    heels = body.shape_key_add(name="Heels", from_mix=False)
    heels.value = 0.0   # Blender 5 creates new keys at 1.0
    for i, v in enumerate(body.data.vertices):
        co = v.co
        if co.z < 0.10 and abs(abs(co.x) - LEG_X) < 0.06:
            heels.data[i].co.z = co.z + 0.04 * max(0.0, min(1.0, (co.y + 0.17) / 0.22))
        elif 0.95 < co.z < 1.35 and co.y < 0.0 and abs(co.x) < 0.16:
            heels.data[i].co.y = co.y - 0.004
    return body


def build_vendor(varm):
    bm = bmesh.new()
    # bodice: 3 mm INSIDE the chest front, 4 mm out elsewhere
    front = lambda a, z: -0.003 if (math.sin(a) < -0.3 and 1.10 < z < 1.30) else 0.004
    add_torso_like(bm, 0.95, 1.27, 14, 32, front, cap=False)
    # sleeves authored around the vendor's raised left upper arm
    for sx, off in ((1.0, ARM_OFFSET), (-1.0, Vector())):
        add_tube(bm, Vector((0.20 * sx, 0, ARM_Z)) + off, Vector((0.36 * sx, 0, ARM_Z)) + off,
                 ARM_R + 0.006, 16, 6, cap=False)
    # peplum flaring off the hips onto the skirt chain
    add_tube(bm, (0, 0, 0.94), (0, 0, 0.72), lambda t, a: (0.158 + 0.06 * t, 0.118 + 0.06 * t),
             32, 6, cap=False)
    top = finish_mesh("Top", bm)
    torso = {"Hips", "Spine", "Chest", "ChestSecondary_L", "ChestSecondary_R", "ChestSecondaryCenter"}
    skin_nearest(top, varm, bones=torso)
    groups = {n: (top.vertex_groups.get(n) or top.vertex_groups.new(name=n))
              for n in ("UpperArm_L", "UpperArm_R", "Hips", "SkirtChain_0", "SkirtChain_1", "SkirtChain_2")}
    for v in top.data.vertices:
        co = v.co
        if abs(co.x) > 0.19 and co.z > 1.20:
            for g in top.vertex_groups:
                g.remove([v.index])
            groups["UpperArm_L" if co.x > 0 else "UpperArm_R"].add([v.index], 1.0, "REPLACE")
        elif co.z < 0.945:
            for g in top.vertex_groups:
                g.remove([v.index])
            t = (0.94 - co.z) / 0.22
            groups["Hips"].add([v.index], max(0.0, 1.0 - 3.0 * t), "REPLACE")
            k = min(2, int(t * 3.0))
            groups["SkirtChain_%d" % k].add([v.index], 1.0, "REPLACE")
    # one left-sleeve vertex carries no weight at all (it would skip the re-rest)
    stray = min(v.index for v in top.data.vertices if v.co.x > 0.25 and v.co.z > 1.20)
    for g in top.vertex_groups:
        g.remove([stray])
    bind(top, varm)

    # a band meant to sit over the Top, authored 2 mm off the body (inside the Top's 4 mm)
    bm = bmesh.new()
    add_torso_like(bm, 1.12, 1.20, 3, 32, lambda a, z: 0.002, cap=False)
    wrap = finish_mesh("Wrap", bm)
    skin_nearest(wrap, varm, bones={"Spine", "Chest"})
    bind(wrap, varm)

    # platforms whose insole sits 30 mm above the bottom of each foot
    bm = bmesh.new()
    for sx in (1.0, -1.0):
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.LocRotScale((LEG_X * sx, -0.06, -0.005), None,
                                                                      (0.10, 0.28, 0.07)))
    heels = finish_mesh("Heels", bm)
    gl, gr = heels.vertex_groups.new(name="Foot_L"), heels.vertex_groups.new(name="Foot_R")
    for v in heels.data.vertices:
        (gl if v.co.x > 0 else gr).add([v.index], 1.0, "REPLACE")
    bind(heels, varm)

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.LocRotScale((0, -0.125, 0.88), None, (0.05, 0.012, 0.035)))
    buckle = finish_mesh("Buckle", bm)
    buckle.parent = varm
    return top, wrap, heels, buckle


def export_fbx(path, objs, active):
    for o in bpy.data.objects:
        o.select_set(o in objs)
    bpy.context.view_layer.objects.active = active
    bpy.ops.export_scene.fbx(
        filepath=path, use_selection=True, object_types={"ARMATURE", "MESH"},
        bake_space_transform=False, use_space_transform=True, apply_scale_options="FBX_SCALE_UNITS",
        axis_forward="-Z", axis_up="Y", primary_bone_axis="Y", secondary_bone_axis="X",
        add_leaf_bones=False, mesh_smooth_type="FACE", bake_anim=False)


def main():
    a = argv()
    if "--out-dir" not in a:
        raise SystemExit("usage: ... fit_fixture.py -- --out-dir <dir>")
    out_dir = os.path.abspath(a[a.index("--out-dir") + 1])
    os.makedirs(out_dir, exist_ok=True)
    fbx = os.path.join(out_dir, "synth_vendor.fbx")
    blend = os.path.join(out_dir, "synth_base.blend")

    bpy.ops.wm.read_homefile(use_factory_startup=True, load_ui=False, use_empty=True)
    varm = build_armature("VendorRig", vendor=True)
    top, wrap, heels, buckle = build_vendor(varm)
    export_fbx(fbx, {varm, top, wrap, heels, buckle}, varm)
    export_fbx(os.path.join(out_dir, "synth_top.fbx"), {varm, top}, varm)
    export_fbx(os.path.join(out_dir, "synth_wrap.fbx"), {varm, wrap}, varm)

    bpy.ops.wm.read_homefile(use_factory_startup=True, load_ui=False, use_empty=True)
    arm = build_armature("SynthRig", vendor=False)
    body = build_body(arm)
    bpy.ops.wm.save_as_mainfile(filepath=blend)

    # the vendor's stock base: same topology, waist band narrower (so the target body
    # is wider there by STOCK_INSET), then the same body shifted onto the wrong place
    me = body.data
    ref = [v.co.copy() for v in me.vertices]
    for kb in list(me.shape_keys.key_blocks):
        for i, co in enumerate(ref):
            r = math.hypot(co.x, co.y)
            if STOCK_BAND[0] <= co.z <= STOCK_BAND[1] and r > 0.05 and abs(co.x) < TORSO_RX + 0.01:
                kb.data[i].co.x -= co.x / r * STOCK_INSET
                kb.data[i].co.y -= co.y / r * STOCK_INSET
    for i, v in enumerate(me.vertices):
        v.co = me.shape_keys.reference_key.data[i].co
    stock = os.path.join(out_dir, "synth_stock.blend")
    bpy.ops.wm.save_as_mainfile(filepath=stock)
    body.location.y += 0.12
    bpy.context.view_layer.update()   # matrix_world is what a reader of the saved file sees
    wrong = os.path.join(out_dir, "synth_wrongbase.blend")
    bpy.ops.wm.save_as_mainfile(filepath=wrong)
    info = {"blend": blend, "fbx": fbx, "stock": stock, "wrongbase": wrong,
            "body_verts": len(body.data.vertices), "bones": len(arm.data.bones)}
    print("%s DONE %s" % (PREFIX, json.dumps(info)), flush=True)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("%s ERROR: fit_fixture: %s" % (PREFIX, exc), flush=True)
        sys.exit(1)
