# SPDX-License-Identifier: GPL-3.0-or-later
r"""Graft a vendor outfit FBX onto the base armature, keeping the vendor's weights.

Checkpoint flow for outfits rigged to (a variant of) your base: import the vendor
FBX into the opened base .blend, fold vendor vertex groups onto your bone names,
re-rest the vendor rest pose onto yours, merge the vendor-only bone chains that
carry weight (hierarchy preserved, shared-named parents map to your bones),
re-bind every outfit mesh to your armature with the vendor weights kept, and
drop the vendor armature. No shrink-wrap fitting and no weight transfer.

    blender --background <base.blend> --factory-startup \
        --python tools/blender/fit/graft_outfit.py -- \
        --fbx <vendor.fbx> --out <graft.blend> [--armature Armature] [options]

Also writes <out>.graft.json (the REPORT). Read rest_deviation_mm,
rest_deviation_weighted_mm and parity_worst at graft time: those numbers say whether
the re-rest was needed and which garment-weighted bones drove it. A finger or toe can differ
because of stance alone. If the garment has no weight on the trigger bone, compare
a graft with --no-rerest using audit_vendor_baseline.py.

Vertices with no weight at all would skip the re-rest and stay at the vendor stance
(a spike in game); they take the displacement and weights of their weighted edge
neighbours (report: unweighted_verts; --keep-unweighted to only report them).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

TOOL = "graft_outfit"


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--fbx", required=True, help="vendor outfit FBX rigged to (a variant of) your base")
    C.add_name_args(p)
    p.add_argument("--hips-bone", default="Hips", help="root bone of your armature (default: %(default)s)")
    p.add_argument("--fold", action="append", default=[], metavar='"Src=Dst|..."',
                   help="vendor vertex group/bone -> your bone (renamed, or merged when yours exists). "
                        "Grafted chains parent through this map too (repeatable)")
    p.add_argument("--rigid-via-hips", action="append", default=[], metavar='"Mesh|..."',
                   help="meshes moved rigidly by the hips delta instead of per-bone (shoes keep their "
                        "heel pose for a heels shape key) (repeatable)")
    p.add_argument("--drop-to-hips", action="store_true",
                   help="heeled-variant rigs stand raised: translate the whole import by the vendor-minus-"
                        "yours hips height before grafting")
    p.add_argument("--no-rerest", action="store_true",
                   help="never re-rest (use when only head/ear/custom-rig bones deviate)")
    p.add_argument("--rerest-rigid", action="append", default=[], metavar='"Prefix=Bone|..."',
                   help="bones starting with Prefix transport with Bone's delta instead of their own "
                        "(a deliberately offset custom sub-rig would otherwise shear the garment) (repeatable)")
    p.add_argument("--rerest-exempt-prefix", action="append", default=[], metavar="PREFIX",
                   help="bones ignored when deciding whether to re-rest (your deliberately offset custom "
                        "bones). They also transport with their nearest non-exempt parent's delta, as if "
                        "--rerest-rigid Prefix=Parent were given (repeatable; default: none)")
    p.add_argument("--no-exempt-rigid", action="store_true",
                   help="exempt bones keep their own transport delta (the pre-2026-10 behaviour; a re-rest "
                        "triggered by another bone then drags sub-rig-weighted verts by the sub-rig offset)")
    p.add_argument("--keep-unweighted", action="store_true",
                   help="only report vertices with no weight at all; do not move or weight them")
    p.add_argument("--rerest-threshold-mm", type=float, default=5.0,
                   help="re-rest when the worst shared-bone deviation exceeds this (default: %(default)s)")
    p.add_argument("--graft-unweighted", action="store_true",
                   help="also graft vendor-only chains no outfit mesh weights (default: skip them)")
    p.add_argument("--safe-import", action="store_true",
                   help="LAST RESORT for vendor rigs that crash the importer (KeyError in set_pose_matrix): "
                        "ignore_leaf_bones + automatic_bone_orientation on, animation/custom props off. "
                        "It DROPS the last bone of every chain with its weights and re-orients vendor bones")
    C.add_output_args(p)
    return p


def import_fbx(path, our_arm, safe):
    C.ensure_object_mode()
    # right after a file load the importer's internal mode_set fails its poll
    # without an active object, so point it at the base armature first
    bpy.context.view_layer.objects.active = our_arm
    bpy.context.view_layer.update()
    kw = {"filepath": path}
    if safe:
        kw.update(ignore_leaf_bones=True, automatic_bone_orientation=True, use_anim=False, use_custom_props=False)
    res = bpy.ops.import_scene.fbx(**kw)
    if "FINISHED" not in res:
        raise C.PipelineError("FBX import did not finish (%s): %s" % (res, path))


def weighted_groups(mesh):
    """Names of the vertex groups that carry any real weight on this mesh."""
    names = {g.index: g.name for g in mesh.vertex_groups}
    hit = set()
    for v in mesh.data.vertices:
        for g in v.groups:
            if g.weight > 1e-6:
                hit.add(names.get(g.group, ""))
    return hit


def total_weights(mesh):
    return [sum(g.weight for g in v.groups if g.weight > 0.0) for v in mesh.data.vertices]


def repair_unweighted(obj, stray, old_w, new_w, move):
    """Give vertices that carry no weight at all the weights of a weighted edge
    neighbour and (when `move`) the mean re-rest displacement of those neighbours.
    Flood-fills, so a short run of unweighted vertices resolves from its ends.
    `old_w`/`new_w` are world positions before/after the re-rest (new_w is edited)."""
    me = obj.data
    adj = C.mesh_adjacency(me)
    tot = total_weights(obj)
    pending = set(stray)
    fixed, max_fix = 0, 0.0
    while pending:
        step = []
        for i in sorted(pending):
            ws = [j for j in adj[i] if j not in pending]
            if ws:
                step.append((i, ws))
        if not step:
            break
        for i, ws in step:
            if move:
                disp = Vector()
                for j in ws:
                    disp += new_w[j] - old_w[j]
                disp /= len(ws)
                new_w[i] = old_w[i] + disp
                max_fix = max(max_fix, disp.length)
            src = max(ws, key=lambda j: tot[j])
            for g in me.vertices[src].groups:
                if g.weight > 0.0:
                    obj.vertex_groups[g.group].add([i], g.weight, "REPLACE")
            tot[i] = tot[src]
        for i, _ in step:
            pending.discard(i)
            fixed += 1
    return {"found": len(stray), "repaired": fixed, "unresolved": len(pending),
            "max_shift_mm": C.mm(max_fix)}


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    fbx = os.path.abspath(args.fbx)
    if not os.path.isfile(fbx):
        raise C.PipelineError("vendor FBX not found: %s" % fbx)
    our_arm = C.get_armature(args)
    HIPS = C.require_bone(our_arm, args.hips_bone, "hips bone (--hips-bone)").name
    FOLD = C.parse_pairs(args.fold, "--fold")
    RIGID_HIPS = set(C.split_list(args.rigid_via_hips))
    REREST_RIGID = C.parse_pairs(args.rerest_rigid, "--rerest-rigid")
    EXEMPT = tuple(x for x in args.rerest_exempt_prefix if x)
    ours = {b.name for b in our_arm.data.bones}

    pre = set(bpy.data.objects)
    rep = {"fbx": os.path.basename(fbx), "meshes": [], "extra_roots": [], "missing_groups": {},
           "parity_worst": None}
    import_fbx(fbx, our_arm, args.safe_import)
    if args.safe_import:
        rep["safe_import_warning"] = ("leaf bones were ignored: weights on each chain's last bone are gone "
                                      "and vendor bone rolls were re-derived; check the renders")
    new = [o for o in bpy.data.objects if o not in pre]
    v_arms = [o for o in new if o.type == "ARMATURE"]
    v_meshes = [o for o in new if o.type == "MESH"]
    if not v_meshes:
        raise C.PipelineError("the FBX imported no mesh objects: %s" % fbx)
    if len(v_arms) > 1:
        raise C.PipelineError("multiple armatures in vendor FBX, export one rig per file before grafting")
    if not v_arms:
        rep["note"] = "no vendor armature: meshes bind by vertex-group name only (unrigged pieces: rig_static_pieces.py)"
    unknown_rigid = sorted(RIGID_HIPS - {m.name.strip() for m in v_meshes})
    if unknown_rigid:
        raise C.PipelineError("--rigid-via-hips names not among the imported meshes %s: %s"
                              % (sorted(m.name.strip() for m in v_meshes), unknown_rigid))

    def _fold_name(n):
        return FOLD.get(n, n)

    # --drop-to-hips: heeled-variant vendor rigs may be raised; align the
    # whole import (meshes AND future bone positions) to our hips height before
    # grafting so chain pivots land correctly.
    if args.drop_to_hips:
        oh = (our_arm.matrix_world @ our_arm.data.bones[HIPS].head_local).z
        vh = None
        for va0 in v_arms:
            hb = next((b for b in va0.data.bones if _fold_name(b.name) == HIPS), None)
            if hb is not None:
                vh = (va0.matrix_world @ hb.head_local).z
                break
        if vh is None:
            raise C.PipelineError("--drop-to-hips: the vendor rig has no '%s' bone (add --fold VendorHips=%s)"
                                  % (HIPS, HIPS))
        dz = vh - oh
        for o in new:
            if o.parent is None or o.parent not in new:
                o.location.z -= dz
        bpy.context.view_layer.update()
        rep["dropped_mm"] = round(dz * 1000, 1)

    extra = set()
    for va in v_arms:
        extra |= {b.name for b in va.data.bones} - ours
    extra -= set(FOLD)   # folded bones' weights move to our bones; don't graft them

    # ---- fold vendor groups onto ours (rename, or merge when target exists) -----
    if FOLD:
        for m in v_meshes:
            for src, dst in FOLD.items():
                g = m.vertex_groups.get(src)
                if g is None:
                    continue
                tgt = m.vertex_groups.get(dst)
                if tgt is None:
                    g.name = dst
                else:
                    gi = g.index
                    for v in m.data.vertices:
                        for vg in v.groups:
                            if vg.group == gi and vg.weight > 0:
                                tgt.add([v.index], vg.weight, "ADD")
                    m.vertex_groups.remove(g)

    # ---- deform-group coverage: every group must be ours or an extra bone -------
    for m in v_meshes:
        missing = [g.name for g in m.vertex_groups if g.name not in ours and g.name not in extra]
        if missing:
            rep["missing_groups"][m.name.strip()] = missing
    if rep["missing_groups"]:
        C.emit_report(rep)
        raise C.PipelineError("deform groups with no home (map them with --fold Vendor=Yours): %s"
                              % rep["missing_groups"])

    # garment weight mass per (folded) group: which shared bones actually carry the outfit
    mass = {}
    for m in v_meshes:
        gn = {g.index: g.name for g in m.vertex_groups}
        for v in m.data.vertices:
            for g in v.groups:
                if g.weight > 1e-6:
                    nmg = gn.get(g.group, "")
                    mass[nmg] = mass.get(nmg, 0.0) + g.weight

    # ---- re-rest: vendor rest pose -> ours ---------------------------------------
    # Vendor FBXes are often rigged to variant bases whose skeletons sit 90-127mm
    # off yours (raised heeled bases, shifted rigs). Keeping raw verts left torso and
    # arm garments floating by exactly that offset while legwear "slid along the
    # limb" and looked fine. Transport every vert (and every grafted bone) through
    # the per-bone rest delta, weight-blended.
    xfer = {}
    HIPS_DELTA = None
    worst_shared = ("", 0.0)
    weighted_devs = {}
    for va in v_arms:
        for b in va.data.bones:
            nm = _fold_name(b.name)
            if nm not in ours:
                continue
            Mo = our_arm.matrix_world @ our_arm.data.bones[nm].matrix_local
            Mv = va.matrix_world @ b.matrix_local
            dev = (Mo.translation - Mv.translation).length
            if mass.get(nm, 0.0) > 0.0:
                weighted_devs[nm] = (dev, Mo.translation - Mv.translation)
            # A custom rig DELIBERATELY off vendor stock (e.g. a replaced chest chain
            # ~90mm away, its weights absorb it) must not gate the re-rest: gating on
            # it re-rests perfectly ALIGNED outfits, and degenerate vendor rest
            # matrices then produce garbage transports. --rerest-exempt-prefix.
            if dev > worst_shared[1] and not (b.name.startswith(EXEMPT) or nm.startswith(EXEMPT)):
                worst_shared = (b.name, dev)
            # TRANSLATION-ONLY transport: vendor meshes are authored world-aligned over
            # the body, so only bone POSITION deltas are real (raised heeled/platform
            # rigs). The full Mo @ Mv^-1 also carries the bind-convention ROLL delta
            # between the rigs, and weight-BLENDING differently-rotated matrices shears
            # smooth surfaces into crumpled shards (the hips roll delta is also what
            # reversed rigidly transported boots). Translation blending cannot shear,
            # so every transport below is a plain vector.
            xfer[b.name] = Mo.translation - Mv.translation
            xfer.setdefault(nm, xfer[b.name])
            if nm == HIPS:
                HIPS_DELTA = Mo.translation - Mv.translation
    rep["rest_deviation_mm"] = [worst_shared[0], round(worst_shared[1] * 1000, 1)]
    # Which garment-weighted shared bones deviate, and how non-uniform their deltas
    # are. An unweighted trigger can reflect an unrelated stance change. A large
    # spread in weighted deltas means the transport changes the garment shape.
    top = sorted(weighted_devs.items(), key=lambda kv: -kv[1][0])[:5]
    rep["rest_deviation_weighted_mm"] = [[n, round(d * 1000, 1), round(mass.get(n, 0.0), 1)] for n, (d, _) in top]
    trig = _fold_name(worst_shared[0]) if worst_shared[0] else ""
    rep["rerest_trigger_weighted"] = bool(trig) and mass.get(trig, 0.0) > 0.0
    if weighted_devs:
        deltas = [t for _, t in weighted_devs.values()]
        med = Vector(tuple(sorted(d[k] for d in deltas)[len(deltas) // 2] for k in range(3)))
        rep["weighted_delta_spread_mm"] = round(max((d - med).length for d in deltas) * 1000, 1)
    if trig and not rep["rerest_trigger_weighted"] and worst_shared[1] > args.rerest_threshold_mm / 1000.0:
        rep["rerest_note"] = ("the re-rest gate was tripped by '%s', which no outfit mesh weights; check "
                              "rest_deviation_weighted_mm and compare against --no-rerest before trusting it"
                              % worst_shared[0])

    if REREST_RIGID:
        overridden = []
        for prefix, anchor in REREST_RIGID.items():
            t = xfer.get(anchor)
            if t is None:
                raise C.PipelineError("--rerest-rigid: anchor bone '%s' is not shared by both rigs" % anchor)
            for nm in list(xfer):
                if nm.startswith(prefix):
                    xfer[nm] = t
                    overridden.append(nm)
        rep["rerest_rigid"] = {"map": REREST_RIGID, "overridden": sorted(set(overridden))}

    # An exempt (deliberately offset) sub-rig must also transport rigidly with its
    # parent. Exempting it from the gate alone is not enough: when another bone
    # trips the gate, every vertex weighted to the sub-rig is dragged by the full
    # sub-rig offset and can pull part of the garment away from the body.
    if EXEMPT and not args.no_exempt_rigid:
        implied = {}
        for nm in list(xfer):
            if not nm.startswith(EXEMPT) or any(nm.startswith(p) for p in REREST_RIGID):
                continue
            ob = our_arm.data.bones.get(_fold_name(nm))
            a = ob.parent if ob is not None else None
            while a is not None and (a.name.startswith(EXEMPT) or a.name not in xfer):
                a = a.parent
            if a is None:
                continue
            xfer[nm] = xfer[a.name]
            implied[nm] = a.name
        if implied:
            rr = rep.setdefault("rerest_rigid", {"map": REREST_RIGID, "overridden": []})
            rr["implied_by_exempt"] = dict(sorted(implied.items()))

    REREST = (not args.no_rerest) and worst_shared[1] > args.rerest_threshold_mm / 1000.0
    rep["re_rested"] = REREST

    # meshes with weights, and their vertices that carry none (they would skip the
    # transport and stay at the vendor stance)
    unrigged, strays = [], {}
    for m in v_meshes:
        tot = total_weights(m)
        if not any(t > 1e-6 for t in tot):
            unrigged.append(m.name.strip())
            continue
        s = [i for i, t in enumerate(tot) if t <= 1e-6]
        if s:
            strays[m.name] = s
    if unrigged:
        rep["unrigged_meshes"] = sorted(unrigged)
    unweighted_rep = {}
    anc_xfer = {}
    hips_t = HIPS_DELTA if HIPS_DELTA is not None else Vector()
    if REREST:
        for va in v_arms:
            for b in va.data.bones:
                if b.name in xfer:
                    continue
                a = b.parent
                while a is not None and a.name not in xfer:
                    a = a.parent
                anc_xfer[b.name] = xfer[a.name] if a is not None else Vector()

        max_shift = 0.0
        for m in v_meshes:
            rigid = m.name.strip() in RIGID_HIPS
            gn = {g.index: g.name for g in m.vertex_groups}
            mw = m.matrix_world
            inv = mw.inverted()
            me = m.data
            old_w, new_w = [], []
            for v in me.vertices:
                w = mw @ v.co
                old_w.append(w)
                if rigid:
                    max_shift = max(max_shift, hips_t.length)
                    new_w.append(w + hips_t)
                    continue
                acc = Vector()
                tw = 0.0
                for g in v.groups:
                    nm = gn.get(g.group, "")
                    t = xfer.get(nm)
                    if t is None:
                        t = anc_xfer.get(nm)
                    if t is None:
                        continue
                    tw += g.weight
                    acc += t * g.weight
                if tw < 1e-9:
                    new_w.append(w.copy())
                    continue
                t = acc / tw
                max_shift = max(max_shift, t.length)
                new_w.append(w + t)
            if m.name in strays and not args.keep_unweighted:
                unweighted_rep[m.name.strip()] = repair_unweighted(m, strays.pop(m.name), old_w, new_w,
                                                                   move=not rigid)
            new_cos = [inv @ p for p in new_w]
            if me.shape_keys:
                # keys store absolute coordinates: carry each key's own offset along
                kbs = me.shape_keys.key_blocks
                base = [v.co.copy() for v in me.vertices]
                for k in range(len(kbs)):
                    kd = kbs[k].data
                    for i in range(len(new_cos)):
                        kd[i].co = new_cos[i] + (kd[i].co - base[i])
            for i, v in enumerate(me.vertices):
                v.co = new_cos[i]
            me.update()
        rep["rerest_max_shift_mm"] = round(max_shift * 1000, 1)

    # unweighted vertices on meshes that were not transported: weights only
    for m in v_meshes:
        s = strays.pop(m.name, None)
        if not s:
            continue
        if args.keep_unweighted:
            unweighted_rep[m.name.strip()] = {"found": len(s), "repaired": 0, "unresolved": len(s),
                                              "max_shift_mm": 0.0}
        else:
            pos = [m.matrix_world @ v.co for v in m.data.vertices]
            unweighted_rep[m.name.strip()] = repair_unweighted(m, s, pos, list(pos), move=False)
    if unweighted_rep:
        rep["unweighted_verts"] = unweighted_rep

    # ---- parity of shared bones (info only) -------------------------------------
    worst = ("", 0.0)
    for va in v_arms:
        for b in va.data.bones:
            if b.name not in ours:
                continue
            dh = va.matrix_world @ b.head_local
            oh = our_arm.matrix_world @ our_arm.data.bones[b.name].head_local
            dev = (dh - oh).length * 1000
            if dev > worst[1]:
                worst = (b.name, round(dev, 2))
    rep["parity_worst"] = list(worst)

    # ---- which vendor-only chains to graft ----------------------------------------
    weighted = set()
    extra_users = {}
    for m in v_meshes:
        mn = m.name.strip()
        weighted |= weighted_groups(m) & extra
        for g in m.vertex_groups:
            if g.name in extra:
                extra_users.setdefault(g.name, set()).add(mn)

    def walk(bone):
        yield bone
        for c in bone.children:
            yield from walk(c)

    # ---- merge extra chains ------------------------------------------------------
    arm_vis = C.unhide(our_arm)
    bpy.ops.object.select_all(action="DESELECT")
    our_arm.select_set(True)
    bpy.context.view_layer.objects.active = our_arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = our_arm.data.edit_bones
    inv = our_arm.matrix_world.inverted()
    inv3 = inv.to_3x3()
    added = 0
    added_names = []
    skipped = []
    for va in v_arms:
        chains = []
        for b in va.data.bones:
            if b.name in extra and (b.parent is None or b.parent.name not in extra):
                chain = [x for x in walk(b) if x.name in extra]
                # Graft a chain only when an outfit mesh weights some bone of it:
                # unweighted chains are hitchhikers from the vendor's full avatar
                # (other hair rigs, eye bones). Unweighted tips INSIDE a weighted
                # chain stay (physbone endpoints); strip_unweighted_bones.py can
                # prune them later.
                if not args.graft_unweighted and not any(x.name in weighted for x in chain):
                    skipped += [x.name for x in chain]
                    continue
                rep["extra_roots"].append(b.name)
                chains.append(chain)
        va3 = va.matrix_world.to_3x3()
        for chain in chains:
            # A chain weighted ONLY by rigid-via-hips meshes must ride the hips delta
            # like its mesh does: an ancestor transform can differ (raised feet), and
            # on a long prop that lever arm flings the bones (and later their
            # physbones) metres away from the rigidly transported geometry.
            users = set()
            for cb in chain:
                users |= extra_users.get(cb.name, set())
            chain_rigid = REREST and bool(users) and users <= RIGID_HIPS
            for src in chain:
                if src.name in eb:
                    continue
                nb = eb.new(src.name)
                if not REREST:
                    t = Vector()
                elif chain_rigid:
                    t = hips_t
                else:
                    t = xfer.get(src.name)
                    if t is None:
                        t = anc_xfer.get(src.name, Vector())
                nb.head = inv @ ((va.matrix_world @ src.head_local) + t)
                nb.tail = inv @ ((va.matrix_world @ src.tail_local) + t)
                # keep the vendor's bone roll: the transport is translation-only, so
                # the vendor orientation is still valid, and physbone angle limits
                # authored by the vendor assume it
                nb.align_roll(inv3 @ (va3 @ src.matrix_local.to_3x3().col[2]))
                # parent through the fold map: a vendor chain rooted under a FOLDED
                # bone (ribbons under a vendor-named knee) must land under OUR bone,
                # not fall through to the hips
                pn = _fold_name(src.parent.name) if src.parent else None
                parent = eb[pn] if (pn and pn in eb) else eb[HIPS]
                nb.parent = parent
                try:
                    for bc in parent.collections:
                        bc.assign(nb)
                except AttributeError:
                    pass
                added += 1
                added_names.append(src.name)
    bpy.ops.object.mode_set(mode="OBJECT")
    C.rehide(arm_vis)
    rep["bones_added"] = added
    if added_names:
        C.record_grafted_bones(our_arm, added_names)
    rep["bones_total"] = len(our_arm.data.bones)
    rep["skipped_unweighted"] = sorted(skipped)

    # ---- re-bind meshes ----------------------------------------------------------
    for m in v_meshes:
        clean = m.name.strip()
        m.name = clean
        m.data.name = clean
        C.bind_to_armature(m, our_arm)
        rep["meshes"].append({"name": m.name, "verts": len(m.data.vertices),
                              "mats": [x.name if x else None for x in m.data.materials],
                              "keys": len(m.data.shape_keys.key_blocks) if m.data.shape_keys else 0,
                              "rigid_via_hips": clean in RIGID_HIPS})

    # ---- drop vendor armatures/empties ------------------------------------------
    for o in list(new):
        if o.type in ("ARMATURE", "EMPTY") and o.name in bpy.data.objects:
            bpy.data.objects.remove(bpy.data.objects[o.name], do_unlink=True)

    C.save_blend(out)
    sidecar = C.write_json(out + ".graft.json", rep)
    C.finish(TOOL, rep, args, out=out, files=[out, sidecar])


if __name__ == "__main__":
    C.run(TOOL, main)
