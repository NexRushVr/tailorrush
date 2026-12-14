# SPDX-License-Identifier: GPL-3.0-or-later
"""Fit already placed cloth from inside to outside, keeping trim islands rigid.

Specify --piece Mesh:gap_mm in layer order. The largest connected island is
fabric by default. Run again with --clearance-only for local triangle contacts.
This trial assumes outward skin normals and an evaluated, indexed rest mesh.
"""
import os
import sys
import math
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

TOOL = "tighten_fit"


def islands(count, triangles):
    links = [set() for _ in range(count)]
    for a, b, c in triangles:
        links[a].update((b, c))
        links[b].update((a, c))
        links[c].update((a, b))
    seen, parts = set(), []
    for i in range(count):
        if i in seen:
            continue
        part, queue = [], [i]
        seen.add(i)
        while queue:
            j = queue.pop()
            part.append(j)
            queue.extend(links[j] - seen)
            seen.update(links[j])
        parts.append(part)
    return sorted(parts, key=len, reverse=True), links


def smooth(raw, links, rounds):
    for _ in range(rounds):
        raw = {i: .6 * v + .4 * sum((raw[j] for j in links[i]), Vector()) / len(links[i])
               if links[i] else v for i, v in raw.items()}
    return raw


def remount(points, original, cloth, hard, skin):
    tree = KDTree(len(cloth))
    for i in sorted(cloth):
        tree.insert(original[i], i)
    tree.balance()
    for part in hard:
        hits = [tree.find(original[i]) for i in part]
        weights = [1 / max(.003, d) for _, _, d in hits]
        shift = sum(((points[j] - original[j]) * w for (_, j, _), w in zip(hits, weights)),
                    Vector()) / sum(weights)
        for _ in range(12):
            moves = []
            for i in part:
                p = original[i] + shift
                q, n, _, _ = skin.find_nearest(p)
                need = .0006 - (p - q).dot(n)
                if need > 0:
                    moves.append(n * min(.005, need))
            if not moves:
                break
            shift += sum(moves, Vector()) / len(moves)
        for i in part:
            points[i] = original[i] + shift


def seat_bands(points, parts, cloth, triangles, links):
    """Fit broad, flat, horizontal limb loops by their radial distance to cloth."""
    fabric = [t for t in triangles if t[0] in cloth]
    tree = BVHTree.FromPolygons(points, fabric, all_triangles=True)
    bands = []
    for part in parts:
        lo = Vector(min(points[i][axis] for i in part) for axis in range(3))
        hi = Vector(max(points[i][axis] for i in part) for axis in range(3))
        span = hi - lo
        if min(span.x, span.y) < max(.04, 3 * span.z):
            continue
        mid = (lo + hi) / 2
        raw = {}
        for i in part:
            p = points[i]
            radial = Vector((p.x - mid.x, p.y - mid.y, 0))
            if radial.length < .015:
                break
            direction = radial.normalized()
            q, n, _, d = tree.ray_cast(p - radial, direction, radial.length + .03)
            if q is None or abs(n.dot(direction)) < .25:
                break
            raw[i] = direction * (d + .006 - radial.length)
        if len(raw) == len(part):
            for i, move in smooth(raw, links, 3).items():
                points[i] += move
            bands.append(part)
    return bands


def clear(points, triangles, cloth, hard, links, obstacles, skin, margin):
    """Resolve local crossing faces. A rigid island only gets one translation."""
    history = []
    for step_index in range(29):  # 28 corrections and a final measurement
        tree = BVHTree.FromPolygons(points, triangles, all_triangles=True)
        moves = {}
        for other, verts, faces in obstacles:
            for a, b in tree.overlap(other):
                u, v, w = [verts[i] for i in faces[b]]
                n = (v - u).cross(w - u).normalized()
                if other != skin:
                    outward = skin.find_nearest(u)[1]
                    if n.dot(outward) < -.6:
                        n.negate()

                for i in triangles[a]:
                    step = min(.002, max(.00008, margin - (points[i] - u).dot(n)))
                    if i not in moves or moves[i].length < step:
                        moves[i] = n * step
        history.append(len(moves))
        if not moves or step_index == 28:
            break
        field = smooth({i: moves.get(i, Vector()) for i in cloth}, links, 2)
        for i, delta in field.items():
            points[i] += max(delta, moves.get(i, Vector()), key=lambda v: v.length)
        for part in hard:
            samples = [moves[i] for i in part if i in moves]
            if samples:
                shift = sum(samples, Vector()) / len(samples)
                for i in part:
                    points[i] += shift
    return history


def transfer(obj, cloth, points, body, surface, arm):
    """Interpolate body bone weights. Preserve grafted chains and non-bone groups."""
    tree, verts, faces = surface
    bones = set(arm.data.bones.keys())
    protected = set(C.grafted_bones(arm) or ())
    base = bones - protected
    groups = {g.index: g.name for g in body.vertex_groups if g.name in base}
    for i in cloth:
        hit, _, k, _ = tree.find_nearest(points[i])
        values = defaultdict(float)
        for index, factor in zip(faces[k], C.bary(hit, *(verts[j] for j in faces[k]))):
            for entry in body.data.vertices[index].groups:
                if entry.group in groups:
                    values[groups[entry.group]] += factor * entry.weight
        total = sum(values.values())
        if total <= 1e-8:
            raise C.PipelineError("body has no usable bone weights near vertex %d" % i)
        old = [(obj.vertex_groups[e.group], e.weight) for e in obj.data.vertices[i].groups]
        room = max(0, 1 - sum(w for g, w in old if g.name in protected))
        for group, _ in old:
            if group.name in base:
                group.remove([i])
        for name, value in values.items():
            if value * room > 0:
                group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
                group.add([i], value * room / total, "REPLACE")


def indexed(obj):
    if any(m.show_viewport and m.type != "ARMATURE" for m in obj.modifiers):
        raise C.PipelineError("use an indexed copy without active non-armature modifiers on " + obj.name)
    verts, _, tris = C.world_geometry(obj)
    if not tris or len(verts) != len(obj.data.vertices):
        raise C.PipelineError("expected unchanged mesh topology on " + obj.name)
    return BVHTree.FromPolygons(verts, tris, all_triangles=True), verts, tris


def fit(obj, gap, below, seeds, args, body, arm, obstacles):
    _, original, triangles = indexed(obj)
    points = [p.copy() for p in original]
    skin = obstacles[0][0]
    parts, links = islands(len(points), triangles)
    chosen = set(seeds or [parts[0][0]])
    cloth = {i for part in parts if chosen.intersection(part) for i in part}
    if not chosen <= cloth:
        raise C.PipelineError("invalid cloth seed for " + obj.name)
    hard = [part for part in parts if part[0] not in cloth]
    before = [skin.find_nearest(points[i])[3] for i in cloth]
    if not args.clearance_only:
        for _ in range(8):
            raw = {}
            for i in cloth:
                p = points[i]
                q, n, _, d = skin.find_nearest(p)
                signed = (p - q).dot(n)
                step = min(.010, max(-.012, (gap - signed) * .65))
                raw[i] = n * step if d <= args.reach else Vector()
            for i, shift in smooth(raw, links, 4).items():
                fade = min(1, max(0, (original[i].z - below) / .08))
                points[i] += shift * fade
        remount(points, original, cloth, hard, skin)
    bands = []
    if obj.name in args.fit_bands and not args.clearance_only:
        bands = seat_bands(points, hard, cloth, triangles, links)
        hard = [p for p in hard if p not in bands]
    flexible = cloth.union(*(set(part) for part in bands))
    history = clear(points, triangles, flexible, hard, links, obstacles, skin,
                    gap if args.clearance_only else .0006)
    if args.transfer_weights:
        transfer(obj, cloth, points, body, obstacles[0], arm)
    inv = obj.matrix_world.inverted().to_3x3()
    C.write_mesh_positions(obj, [inv @ (p - q) for p, q in zip(points, original)])
    after = [skin.find_nearest(points[i])[3] for i in cloth]
    print("Tight %s: fabric %d, rigid islands %d, median %.2f -> %.2f mm, contact vertices %s"
          % (obj.name, len(cloth), len(hard), C.mm(C.median(before)), C.mm(C.median(after)), history),
          flush=True)
    return dict(cloth=len(cloth), band_roots=[part[0] for part in bands],
                rigid_roots=[part[0] for part in hard], target_mm=C.mm(gap),
                before_mm=C.mm(C.median(before)), after_mm=C.mm(C.median(after)),
                contact_vertices=history, converged=history[-1] == 0, body_transfer=args.transfer_weights,
                max_move_mm=C.mm(max((p - q).length for p, q in zip(points, original))))


def main():
    p = C.make_parser(TOOL, __doc__)
    C.add_name_args(p)
    C.add_output_args(p)
    p.add_argument("--piece", action="append", required=True, metavar="MESH:MM")
    p.add_argument("--keep-below", action="append", default=[], metavar="MESH:WORLD_Z_METRES")
    p.add_argument("--cloth", action="append", default=[], metavar="MESH:VERTEX_INDEX",
                   help="select fabric islands by seed instead of largest, repeat for multiple islands")
    p.add_argument("--fit-bands", action="append", default=[], metavar="MESH",
                   help="also reshape broad horizontal flexible loops around this garment")
    p.add_argument("--reach", type=float, default=.12, help="nearest-skin attraction range in metres")
    p.add_argument("--transfer-weights", action="store_true")
    p.add_argument("--clearance-only", action="store_true")
    args = C.parse_args(p)
    out = C.check_output(args)
    body, arm, face = C.get_body(args), C.get_armature(args), C.get_face(args)
    gaps, below, seeds = {}, {}, defaultdict(list)
    for item in args.piece:
        name, value = item.rsplit(":", 1)
        if name in gaps or not 0 < float(value) <= 100:
            raise C.PipelineError("use unique pieces with target gaps in (0, 100] mm")
        gaps[name] = float(value) / 1000
    for item in args.keep_below:
        name, value = item.rsplit(":", 1)
        below[name] = float(value)
    for item in args.cloth:
        name, value = item.rsplit(":", 1)
        seeds[name].append(int(value))
    if (set(below) | set(seeds) | set(args.fit_bands)) - set(gaps) or not 0 < args.reach <= 1:
        raise C.PipelineError("check piece names and --reach")
    if args.clearance_only and (args.fit_bands or below):
        raise C.PipelineError("--fit-bands and --keep-below apply only to the first pass")
    C.ensure_object_mode()
    report = {}
    with C.RestPose(arm):
        obstacles = [indexed(body)]
        if face:
            obstacles.append(indexed(face))
        for name, gap in gaps.items():
            obj = C.get_object(name, "MESH", "--piece")
            if obj in (body, face) or obj.data.users != 1:
                raise C.PipelineError("select single-user garment meshes only")
            report[name] = fit(obj, gap, below.get(name, -math.inf), seeds[name],
                               args, body, arm, obstacles)
            obstacles.append(indexed(obj))
    C.save_blend(out)
    C.finish(TOOL, report, args, out=out)


if __name__ == "__main__":
    C.run(TOOL, main)
