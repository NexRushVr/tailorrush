# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the synthetic smoke-test avatar and outfit (no purchased assets).

Writes, into --out-dir:
  base.blend   armature "SynthRig" (humanoid bone names) + skinned body mesh
               "SynthBody" (deliberately not "Body", so the name flags are
               exercised) built from capped tubes and a sphere.
  outfit.fbx   vendor-style export: an armature named "Armature" with the same
               humanoid bone names, rigged 3 cm higher than the base (so
               alignment has work to do) plus a vendor-only chain
               Hem_Root -> Hem_Tip; a skinned "Shirt" around the torso (with a
               shape key, like most vendor meshes) and a rigid "Glasses" piece
               weighted 100% to Head. Exported with leaf bones, as vendor FBXes
               usually are, so the importer's ignore_leaf_bones keeps Head,
               hands and feet.

Run (the smoke test does this):
    blender --background --factory-startup --python tools/dev/blender_smoke/make_synthetic_avatar.py -- --out-dir <dir>

Prints [AVATAR_PIPELINE] DONE {...} with the paths and names.
The avatar faces -Y with +Z up, T-pose, about 1.68 m tall.
"""
import argparse
import json
import math
import os
import sys
import traceback

import bmesh  # type: ignore
import bpy  # type: ignore
from mathutils import Matrix, Vector  # type: ignore

DONE_PREFIX = "[AVATAR_PIPELINE] DONE "
ERROR_PREFIX = "[AVATAR_PIPELINE] ERROR: "

BODY_NAME = "SynthBody"
RIG_NAME = "SynthRig"
VENDOR_RIG_NAME = "Armature"
VENDOR_OFFSET = Vector((0.0, 0.0, 0.03))

# (name, head, tail, parent) in world metres.
HUMANOID_BONES = [
    ("Hips", (0.0, 0.0, 0.90), (0.0, 0.0, 1.00), None),
    ("Spine", (0.0, 0.0, 1.00), (0.0, 0.0, 1.15), "Hips"),
    ("Chest", (0.0, 0.0, 1.15), (0.0, 0.0, 1.38), "Spine"),
    ("Neck", (0.0, 0.0, 1.38), (0.0, 0.0, 1.48), "Chest"),
    ("Head", (0.0, 0.0, 1.48), (0.0, 0.0, 1.68), "Neck"),
]
for _side, _sx in (("Left", 1.0), ("Right", -1.0)):
    HUMANOID_BONES += [
        (f"{_side}UpperLeg", (0.085 * _sx, 0.0, 0.88), (0.085 * _sx, 0.0, 0.48), "Hips"),
        (f"{_side}LowerLeg", (0.085 * _sx, 0.0, 0.48), (0.085 * _sx, 0.0, 0.08), f"{_side}UpperLeg"),
        (f"{_side}Foot", (0.085 * _sx, 0.0, 0.08), (0.085 * _sx, -0.13, 0.02), f"{_side}LowerLeg"),
        (f"{_side}UpperArm", (0.17 * _sx, 0.0, 1.36), (0.45 * _sx, 0.0, 1.36), "Chest"),
        (f"{_side}LowerArm", (0.45 * _sx, 0.0, 1.36), (0.70 * _sx, 0.0, 1.36), f"{_side}UpperArm"),
        (f"{_side}Hand", (0.70 * _sx, 0.0, 1.36), (0.80 * _sx, 0.0, 1.36), f"{_side}LowerArm"),
    ]

VENDOR_EXTRA_BONES = [
    ("Hem_Root", (0.0, 0.10, 0.90), (0.0, 0.12, 0.84), "Hips"),
    ("Hem_Tip", (0.0, 0.12, 0.84), (0.0, 0.13, 0.78), "Hem_Root"),
]

# Torso cross-section (half width X, half depth Y) by height.
TORSO_PROFILE = [
    (0.80, 0.150, 0.100),
    (0.92, 0.155, 0.105),
    (1.02, 0.125, 0.090),
    (1.14, 0.140, 0.100),
    (1.24, 0.150, 0.110),
    (1.34, 0.165, 0.095),
    (1.40, 0.120, 0.080),
]


def _log(msg):
    print(f"[make_synthetic_avatar] {msg}", flush=True)


def torso_radii(z):
    prof = TORSO_PROFILE
    if z <= prof[0][0]:
        return prof[0][1], prof[0][2]
    for (z0, rx0, ry0), (z1, rx1, ry1) in zip(prof, prof[1:]):
        if z0 <= z <= z1:
            t = (z - z0) / (z1 - z0)
            return rx0 + (rx1 - rx0) * t, ry0 + (ry1 - ry0) * t
    return prof[-1][1], prof[-1][2]


def frange(a, b, n):
    return [a + (b - a) * i / (n - 1) for i in range(n)]


def add_tube(bm, centers, radii, u, v, segments, cap=True):
    """Loft rings (center, (ru, rv)) with ring axes u/v. Caps are triangle
    fans around a center vertex so the mesh has no n-gons. Returns the new
    BMVerts."""
    u, v = Vector(u).normalized(), Vector(v).normalized()
    rings = []
    new_verts = []
    for c, (ru, rv) in zip(centers, radii):
        ring = []
        for j in range(segments):
            a = 2.0 * math.pi * j / segments
            vert = bm.verts.new(Vector(c) + u * (ru * math.cos(a)) + v * (rv * math.sin(a)))
            ring.append(vert)
        rings.append(ring)
        new_verts += ring
    for r0, r1 in zip(rings, rings[1:]):
        for j in range(segments):
            k = (j + 1) % segments
            bm.faces.new((r0[j], r0[k], r1[k], r1[j]))
    if cap:
        for ring, c in ((rings[0], centers[0]), (rings[-1], centers[-1])):
            center = bm.verts.new(Vector(c))
            new_verts.append(center)
            for j in range(segments):
                bm.faces.new((center, ring[(j + 1) % segments], ring[j]))
    return new_verts


def orient_outward(bm, faces, axis_point_fn):
    """Reverse ``faces`` if most of them point toward their axis (open tubes
    can't use recalc_face_normals reliably)."""
    inward = 0
    for f in faces:
        c = f.calc_center_median()
        if f.normal.dot(c - axis_point_fn(c)) < 0.0:
            inward += 1
    if inward > len(faces) / 2:
        bmesh.ops.reverse_faces(bm, faces=faces)


def seg_distance(p, a, b):
    ab = b - a
    t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return (p - (a + ab * t)).length


def blend_weights(p, candidates, bone_pos, top=2):
    """Inverse-distance-to-segment weights over ``candidates``, top-2, normalized."""
    scored = []
    for name in candidates:
        a, b = bone_pos[name]
        scored.append((1.0 / (seg_distance(p, a, b) + 0.01) ** 3, name))
    scored.sort(reverse=True)
    scored = scored[:top]
    total = sum(w for w, _ in scored)
    return [(name, w / total) for w, name in scored]


def make_armature(name, bones, offset):
    data = bpy.data.armatures.new(f"{name}Data")
    rig = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    for bname, head, tail, parent in bones:
        eb = data.edit_bones.new(bname)
        eb.head = Vector(head) + offset
        eb.tail = Vector(tail) + offset
        if parent:
            pb = data.edit_bones[parent]
            eb.parent = pb
            eb.use_connect = (eb.head - pb.tail).length < 1e-6
    bpy.ops.object.mode_set(mode="OBJECT")
    return rig


def bone_positions(bones, offset):
    return {n: (Vector(h) + offset, Vector(t) + offset) for n, h, t, _p in bones}


def finish_mesh(name, bm, rig, weights_by_vert):
    """bm -> object parented to rig with an Armature modifier and the given
    per-vertex weights ({vert_index: [(bone, w), ...]})."""
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    groups = {}
    for idx, pairs in weights_by_vert.items():
        for bone, w in pairs:
            if bone not in groups:
                groups[bone] = obj.vertex_groups.new(name=bone)
            groups[bone].add([idx], w, "REPLACE")
    obj.parent = rig
    mod = obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = rig
    return obj


def build_body(rig):
    pos = bone_positions(HUMANOID_BONES, Vector())
    bm = bmesh.new()
    shells = []  # (verts, candidate bones)

    zs = frange(0.80, 1.40, 16)
    v = add_tube(bm, [(0, 0, z) for z in zs], [torso_radii(z) for z in zs],
                 (1, 0, 0), (0, 1, 0), 28)
    shells.append((v, ["Hips", "Spine", "Chest", "Neck"]))

    zs = frange(1.36, 1.50, 5)
    v = add_tube(bm, [(0, 0, z) for z in zs], [(0.05, 0.05)] * len(zs), (1, 0, 0), (0, 1, 0), 20)
    shells.append((v, ["Neck", "Head"]))

    res = bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=0.10,
                                    matrix=Matrix.Translation((0.0, 0.0, 1.58)))
    shells.append((list(res["verts"]), ["Head"]))

    for side, sx in (("Left", 1.0), ("Right", -1.0)):
        zs = frange(0.86, 0.08, 20)
        radii = [(0.058 - 0.022 * (0.86 - z) / 0.78,) * 2 for z in zs]
        v = add_tube(bm, [(0.085 * sx, 0, z) for z in zs], radii, (1, 0, 0), (0, 1, 0), 20)
        shells.append((v, [f"{side}UpperLeg", f"{side}LowerLeg"]))

        ys = frange(0.03, -0.14, 6)
        v = add_tube(bm, [(0.085 * sx, y, 0.045) for y in ys], [(0.04, 0.035)] * len(ys),
                     (1, 0, 0), (0, 0, 1), 16)
        shells.append((v, [f"{side}Foot", f"{side}LowerLeg"]))

        xs = frange(0.13, 0.72, 15)
        radii = [(0.045 - 0.010 * (x - 0.13) / 0.59,) * 2 for x in xs]
        v = add_tube(bm, [(x * sx, 0, 1.36) for x in xs], radii, (0, 1, 0), (0, 0, 1), 20)
        shells.append((v, [f"{side}UpperArm", f"{side}LowerArm"]))

        xs = frange(0.70, 0.82, 4)
        v = add_tube(bm, [(x * sx, 0, 1.36) for x in xs], [(0.032, 0.02)] * len(xs),
                     (0, 1, 0), (0, 0, 1), 16)
        shells.append((v, [f"{side}Hand"]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.verts.index_update()
    weights = {}
    for verts, cands in shells:
        for vert in verts:
            weights[vert.index] = blend_weights(vert.co, cands, pos)
    return finish_mesh(BODY_NAME, bm, rig, weights)


def build_shirt(rig):
    pos = bone_positions(HUMANOID_BONES + VENDOR_EXTRA_BONES, VENDOR_OFFSET)
    bm = bmesh.new()
    # End the open tube below the arm cylinders. The former shoulder-height
    # rim demonstrably pierced both arms and rightly requires manual review.
    zs = frange(0.89, 1.29, 13)
    verts = add_tube(bm, [Vector((0, 0, z)) + VENDOR_OFFSET for z in zs],
                     [(rx + 0.012, ry + 0.012) for rx, ry in (torso_radii(z) for z in zs)],
                     (1, 0, 0), (0, 1, 0), 28, cap=False)
    orient_outward(bm, list(bm.faces), lambda c: Vector((0.0, 0.0, c.z)))
    bm.verts.index_update()
    weights = {}
    hem_z = 0.93 + VENDOR_OFFSET.z
    low_z = 0.88 + VENDOR_OFFSET.z
    for vert in verts:
        pairs = blend_weights(vert.co, ["Hips", "Spine", "Chest"], pos)
        if vert.co.y > 0.02 and vert.co.z < hem_z:
            # Back hem rides the vendor-only chain (the part a checkpoint graft keeps drivable).
            if vert.co.z < low_z:
                pairs = [("Hem_Tip", 0.6), ("Hem_Root", 0.4)]
            else:
                pairs = [("Hem_Root", 0.5), ("Hips", 0.5)]
        weights[vert.index] = pairs
    shirt = finish_mesh("Shirt", bm, rig, weights)
    shirt.shape_key_add(name="Basis", from_mix=False)
    loose = shirt.shape_key_add(name="Loose", from_mix=False)
    for i, mv in enumerate(shirt.data.vertices):
        radial = Vector((mv.co.x, mv.co.y, 0.0))
        loose.data[i].co = mv.co + radial * 0.05
    return shirt


def build_glasses(rig):
    bm = bmesh.new()
    y = -0.115
    z = 1.60 + VENDOR_OFFSET.z
    for sx in (1.0, -1.0):
        add_tube(bm, [(0.04 * sx, y + 0.004, z), (0.04 * sx, y - 0.004, z)], [(0.028, 0.022)] * 2,
                 (1, 0, 0), (0, 0, 1), 16)
    add_tube(bm, [(-0.014, y, z + 0.006), (0.014, y, z + 0.006)], [(0.004, 0.004)] * 2,
             (0, 1, 0), (0, 0, 1), 8)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.verts.index_update()
    weights = {vert.index: [("Head", 1.0)] for vert in bm.verts}
    return finish_mesh("Glasses", bm, rig, weights)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="make_synthetic_avatar")
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args(argv)
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    base_blend = os.path.join(out_dir, "base.blend")
    outfit_fbx = os.path.join(out_dir, "outfit.fbx")

    # Base avatar.
    bpy.ops.wm.read_homefile(use_empty=True)
    rig = make_armature(RIG_NAME, HUMANOID_BONES, Vector())
    body = build_body(rig)
    _log(f"base: {rig.name} ({len(rig.data.bones)} bones), {body.name} "
         f"({len(body.data.vertices)} verts, {len(body.vertex_groups)} vgroups)")
    bpy.ops.wm.save_as_mainfile(filepath=base_blend)

    # Vendor-style outfit in a fresh scene.
    bpy.ops.wm.read_homefile(use_empty=True)
    vrig = make_armature(VENDOR_RIG_NAME, HUMANOID_BONES + VENDOR_EXTRA_BONES, VENDOR_OFFSET)
    shirt = build_shirt(vrig)
    glasses = build_glasses(vrig)
    _log(f"outfit: {vrig.name} ({len(vrig.data.bones)} bones), {shirt.name} "
         f"({len(shirt.data.vertices)} verts), {glasses.name} ({len(glasses.data.vertices)} verts)")
    fbx_options = dict(
        use_selection=False,
        object_types={"ARMATURE", "MESH"},
        add_leaf_bones=True,
        bake_anim=False,
        use_armature_deform_only=False,
        mesh_smooth_type="OFF",
    )
    bpy.ops.export_scene.fbx(filepath=outfit_fbx, **fbx_options)

    # A deeply buried torso garment exceeds the automatic quality gate even
    # after the no-add-on fit-to-body pass. Scale the authored key too.
    for key in shirt.data.shape_keys.key_blocks:
        for point in key.data:
            point.co.x *= 0.2
            point.co.y *= 0.2
    for vertex in shirt.data.vertices:
        vertex.co.x *= 0.2
        vertex.co.y *= 0.2
    shirt.data.update()
    bpy.ops.export_scene.fbx(filepath=os.path.join(out_dir, "buried.fbx"), **fbx_options)

    return {
        "base_blend": base_blend.replace("\\", "/"),
        "outfit_fbx": outfit_fbx.replace("\\", "/"),
        "body_mesh": BODY_NAME,
        "armature": RIG_NAME,
        "vendor_armature": VENDOR_RIG_NAME,
        "outfit_meshes": ["Shirt", "Glasses"],
        "vendor_only_bones": [b[0] for b in VENDOR_EXTRA_BONES],
        "vendor_offset": [round(c, 4) for c in VENDOR_OFFSET],
    }


if __name__ == "__main__":
    try:
        result = main()
    except Exception as exc:
        print(ERROR_PREFIX + (" | ".join(str(exc).splitlines()) or type(exc).__name__), flush=True)
        traceback.print_exc()
        sys.exit(2)
    print(DONE_PREFIX + json.dumps(result), flush=True)
