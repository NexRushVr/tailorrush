# SPDX-License-Identifier: GPL-3.0-or-later
r"""Garment weight harmonization: make skin-hugging garments deform like the skin under them.

Two modes, both sampling the body's own weights (4 nearest body verts, inverse
distance) for garment verts within --near of the body surface:

  flesh (default)  jiggle/flesh groups only (--flesh-groups substrings). Fixes
                   garments clipping when flesh PhysBones move: the skin jiggles
                   under cloth that lacks those groups. Sampled flesh weights
                   replace the garment's, capped at --flesh-cap; the vert's other
                   groups are rescaled to the remainder; verts dominated by the
                   garment's own bone chains keep their dynamics; vendor weights
                   stay where the body sample is ~0.
  full             every body group (humanoid + jiggle). Fixes extreme-pose clipping
                   that flesh-only cannot (hips vs leg in a squat, elbow flex): the
                   body-group weights of each near vert are replaced by the body's,
                   and the chain share of mixed verts is preserved. Use it on
                   limb-following pieces (sleeves, gloves, leggings). Straps and
                   harnesses that cross jiggle regions came out "weird in motion"
                   with it in game and were reverted: keep their vendor weights.

Garment chains (the grafted vendor bones whose weights are always kept) come from
--base-bones, else from the graft record graft_outfit.py leaves on the armature.
A base-skeleton bone the body happens not to weight (an unsimulated centre chest
root, say) is NOT a chain: full mode replaces it, flesh mode reports it under
zero_body_base_groups (fix those with rebind_region_weights.py). Without either
source the tool falls back to "garment groups the body has no group for".

Bones are never added or removed, so the skeleton stays identical for an
in-place FBX swap (prune with strip_unweighted_bones.py if needed). Keep
hand-fitted drape regions out of the selection, or narrow --near (a skirt may
only want its waistband harmonized).

    blender --background <fit.blend> --factory-startup \
        --python tools/blender/fit/harmonize_weights.py -- \
        --garments "Top|Skirt" --flesh-groups "ChestSecondary|SeatSecondary" --out <harmonized.blend>
    ... -- --mode full --garments "Sleeves" --out <posefix.blend>
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

import bpy  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402
from mathutils.kdtree import KDTree  # noqa: E402

TOOL = "harmonize_weights"
HUMANOID_ROLES = ["Hips", "Spine", "Chest", "UpperChest", "Neck", "Head"] + [
    s + r for s in ("Left", "Right")
    for r in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]


def build_parser():
    p = C.make_parser(TOOL, __doc__)
    p.add_argument("--mode", choices=("flesh", "full"), default="flesh", help="default: %(default)s")
    C.add_garment_args(p, "required")
    p.add_argument("--flesh-groups", action="append", default=[], metavar='"Sub|Sub"',
                   help="flesh mode: body vertex groups whose names contain any of these substrings "
                        "(e.g. \"ChestSecondary|SeatSecondary|ThighSecondary\") (example names; substitute your rig groups; repeatable)")
    p.add_argument("--near", type=float, default=None,
                   help="only garment verts within this many metres of the body (default: 0.025 flesh, 0.03 full)")
    p.add_argument("--flesh-cap", type=float, default=0.85, help="flesh mode: max total flesh weight (default: %(default)s)")
    p.add_argument("--chain-skip", type=float, default=0.5,
                   help="skip verts whose garment-chain weight exceeds this (flesh: absolute, full: fraction) "
                        "(default: %(default)s)")
    p.add_argument("--base-bones", help="base .blend (armature --armature) or JSON list of the base bone "
                                        "names; bones beyond it are garment chains (default: the graft record)")
    C.add_name_args(p)
    C.add_output_args(p)
    return p


def body_tables(body):
    bme = body.data
    bmw = body.matrix_world
    bverts_w = [bmw @ v.co for v in bme.vertices]
    bme.calc_loop_triangles()
    bbvh = BVHTree.FromPolygons(bverts_w, [tuple(t.vertices) for t in bme.loop_triangles])
    kd = KDTree(len(bme.vertices))
    for i, w in enumerate(bverts_w):
        kd.insert(w, i)
    kd.balance()
    return bbvh, kd


def flesh_suggestions(arm, body):
    humanoid = {C.resolve_bone(arm, r) for r in HUMANOID_ROLES} if arm else set()
    return [g.name for g in body.vertex_groups if g.name not in humanoid][:25]


def used_groups(pieces):
    used = set()
    for m in pieces:
        vgs = {g.index: g.name for g in m.vertex_groups}
        for v in m.data.vertices:
            for g in v.groups:
                if g.weight > 1e-4:
                    used.add(vgs[g.group])
    return used


def classify_chains(pieces, body, chains_known):
    """(chain groups, zero-body base groups). Chains are grafted garment bones; the
    old rule 'garment groups the body lacks' misfiles base bones the body does not
    weight (an unsimulated centre chest root) as garment chains and keeps them."""
    body_groups = set(g.name for g in body.vertex_groups)
    weighted_body = set()
    gn = {g.index: g.name for g in body.vertex_groups}
    for v in body.data.vertices:
        for g in v.groups:
            if g.weight > 1e-4:
                weighted_body.add(gn[g.group])
    used = used_groups(pieces)
    if chains_known is None:
        return used - body_groups, []
    chains = used & chains_known
    zero_body = sorted(n for n in used - chains if n not in weighted_body)
    return chains, zero_body


def harmonize_flesh(pieces, body, flesh_subs, near, cap, chain_skip, chain_groups):
    FLESH = [g.name for g in body.vertex_groups if any(k in g.name for k in flesh_subs)]
    if not FLESH:
        return None, chain_groups
    bme = body.data
    bbvh, kd = body_tables(body)
    bidx = {g.name: g.index for g in body.vertex_groups}
    bw = {}
    for name in FLESH:
        gi = bidx[name]
        arr = [0.0] * len(bme.vertices)
        for i, v in enumerate(bme.vertices):
            for g in v.groups:
                if g.group == gi:
                    arr[i] = g.weight
        bw[name] = arr

    per_piece = {}
    for piece in pieces:
        dme = piece.data
        dmw = piece.matrix_world
        didx = {}
        for name in FLESH:
            vg = piece.vertex_groups.get(name) or piece.vertex_groups.new(name=name)
            didx[name] = vg
        chain_idx = {g.index for g in piece.vertex_groups if g.name in chain_groups}
        flesh_didx = {didx[name].index for name in FLESH}
        n_done = 0
        for i, v in enumerate(dme.vertices):
            chain_w = sum(g.weight for g in v.groups if g.group in chain_idx)
            if chain_w > chain_skip:
                continue
            w = dmw @ v.co
            co, nrm, ti, dist = bbvh.find_nearest(w, near)
            if co is None:
                continue
            hits = kd.find_n(w, 4)
            tot = 0.0
            samp = {name: 0.0 for name in FLESH}
            for (hco, hi, hdist) in hits:
                wgt = 1.0 / max(hdist, 1e-5)
                tot += wgt
                for name in FLESH:
                    samp[name] += bw[name][hi] * wgt
            for name in FLESH:
                samp[name] /= tot
            flesh_sum = sum(samp.values())
            if flesh_sum < 0.01:
                continue
            if flesh_sum > cap:
                k = cap / flesh_sum
                for name in FLESH:
                    samp[name] *= k
                flesh_sum = cap
            other = [(g.group, g.weight) for g in v.groups if g.group not in flesh_didx]
            other_sum = sum(wt for _, wt in other)
            for name in FLESH:
                didx[name].add([i], samp[name], "REPLACE")
            if other_sum > 1e-6:
                k = (1.0 - flesh_sum) / other_sum
                for gi_o, wt in other:
                    piece.vertex_groups[gi_o].add([i], wt * k, "REPLACE")
            n_done += 1
        per_piece[piece.name] = {"harmonized": n_done, "verts": len(dme.vertices)}
        print("  %s: harmonized %d/%d" % (piece.name, n_done, len(dme.vertices)))
    return {"flesh_groups": FLESH, "chain_groups": sorted(chain_groups), "pieces": per_piece}, chain_groups


def harmonize_full(pieces, body, near, chain_skip, chain_groups):
    bme = body.data
    bbvh, kd = body_tables(body)
    # full weight table for every body vert: [(groupname, w)]
    bidx_name = {g.index: g.name for g in body.vertex_groups}
    bweights = [[(bidx_name[g.group], g.weight) for g in v.groups if g.weight > 1e-4] for v in bme.vertices]

    per_piece = {}
    for piece in pieces:
        dme = piece.data
        dmw = piece.matrix_world
        chain_idx = {g.index for g in piece.vertex_groups if g.name in chain_groups}
        n_done = n_skip_chain = n_far = 0
        for i, v in enumerate(dme.vertices):
            chain_w = sum(g.weight for g in v.groups if g.group in chain_idx)
            tot_w = sum(g.weight for g in v.groups)
            if tot_w < 1e-6:
                continue
            chain_frac = chain_w / tot_w
            if chain_frac > chain_skip:
                n_skip_chain += 1
                continue
            w = dmw @ v.co
            if bbvh.find_nearest(w, near)[0] is None:
                n_far += 1
                continue
            tot = 0.0
            samp = {}
            for (hco, hi, hdist) in kd.find_n(w, 4):
                wgt = 1.0 / max(hdist, 1e-5)
                tot += wgt
                for (gn, gw) in bweights[hi]:
                    samp[gn] = samp.get(gn, 0.0) + gw * wgt
            for gn in samp:
                samp[gn] /= tot
            ssum = sum(samp.values())
            if ssum < 0.05:
                continue
            body_share = 1.0 - chain_frac
            # zero existing body-group weights on this vert, keep chain weights as-is
            for g in list(v.groups):
                if g.group not in chain_idx:
                    piece.vertex_groups[g.group].add([i], 0.0, "REPLACE")
            for gn, gw in samp.items():
                vg = piece.vertex_groups.get(gn) or piece.vertex_groups.new(name=gn)
                vg.add([i], gw / ssum * body_share, "REPLACE")
            n_done += 1
        per_piece[piece.name] = {"harmonized": n_done, "kept_chain": n_skip_chain, "far": n_far,
                                 "verts": len(dme.vertices)}
        print("  %s: harmonized %d/%d (kept chain %d, far %d)" % (piece.name, n_done, len(dme.vertices),
                                                                   n_skip_chain, n_far))
    return {"pieces": per_piece}


def main():
    args = C.parse_args(build_parser())
    out = C.check_output(args)
    body = C.get_body(args)
    face = C.get_face(args)
    arm = C.find_object(args.armature, "ARMATURE")
    pieces = C.select_garments(args, skip=(body, face))
    C.ensure_object_mode()

    known, source = C.garment_chain_bones(arm, args.base_bones)
    chain_groups, zero_body = classify_chains(pieces, body, known)
    if args.mode == "flesh":
        subs = C.split_list(args.flesh_groups)
        if not subs:
            raise C.PipelineError("flesh mode needs --flesh-groups (substrings of the body's jiggle/flesh "
                                  "vertex groups); non-humanoid body groups: %s" % flesh_suggestions(arm, body))
        near = args.near if args.near is not None else 0.025
        rep, _ = harmonize_flesh(pieces, body, subs, near, args.flesh_cap, args.chain_skip, chain_groups)
        if rep is None:
            raise C.PipelineError("no body vertex group contains %s; non-humanoid body groups: %s"
                                  % (subs, flesh_suggestions(arm, body)))
    else:
        near = args.near if args.near is not None else 0.03
        rep = harmonize_full(pieces, body, near, args.chain_skip, chain_groups)
    rep.update(mode=args.mode, near_m=near, total=sum(p["harmonized"] for p in rep["pieces"].values()),
               chain_source=source, chain_groups=sorted(chain_groups), zero_body_base_groups=zero_body)
    if source == "none":
        rep["chain_note"] = ("no graft record and no --base-bones: garment chains guessed as 'groups the body "
                             "lacks', which keeps base bones the body does not weight")
    if zero_body and args.mode == "flesh":
        rep["zero_body_note"] = ("garment weight on base bones the body does not weight (%s) stays: those "
                                 "regions do not follow the skin in motion; see rebind_region_weights.py"
                                 % ", ".join(zero_body))
    C.save_blend(out)
    C.finish(TOOL, rep, args, out=out, files=[out])


if __name__ == "__main__":
    C.run(TOOL, main)
