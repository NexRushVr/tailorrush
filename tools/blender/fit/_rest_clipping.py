# SPDX-License-Identifier: GPL-3.0-or-later
"""Ray-based penetration measurement on evaluated world-space surfaces."""

DEPTH_TOLERANCE_M = 0.00075
BURIAL_LIMIT = 0.10
DEEP_CROSSING_M = 0.003
DEEP_CROSSING_SHARE = 0.005
MIN_DEEP_WITNESSES = 8
RAY_STEP_M = 0.000002
# Non-axis-aligned rays reduce edge hits. Opposing directions reduce the effect
# of openings such as the neck seam on a body with a separate head.
RAY_DIRECTIONS = ((1, .281, .173), (-1, -.391, .223), (.113, 1, -.281),
                  (-.233, -1, -.317), (.317, -.181, 1))


class ClippingRejected(RuntimeError):
    anchor = "automatic-fit-rejected"

    def __init__(self, message, report):
        super().__init__(message)
        self.audit = {"clipping_report": report}


def _ray_inside(tree, point, direction):
    crossings = 0
    for _ in range(128):
        hit, _, _, _ = tree.ray_cast(point, direction)
        if hit is None:
            return bool(crossings % 2)
        next_point = hit + direction * RAY_STEP_M
        if (next_point - point).dot(direction) <= 0.0:
            return None
        point = next_point
        crossings += 1
    return None  # pathological coplanar hits or excessively layered geometry


def _body_boundary_edges(triangles):
    edges = {}
    for a, b, c in triangles:
        for edge in ((a, b), (b, c), (c, a)):
            key = tuple(sorted(edge))
            edges[key] = edges.get(key, 0) + 1
    return sum(count == 1 for count in edges.values())


def _roots(count, triangles):
    roots = list(range(count))

    def root(i):
        while roots[i] != i:
            roots[i] = roots[roots[i]]
            i = roots[i]
        return i

    for a, b, c in triangles:
        r = root(a)
        roots[root(b)] = roots[root(c)] = r
    return root


def _components(count, triangles, deep):
    """List affected islands with a reproducible vertex seed for local inspection."""
    if not deep:
        return []
    from collections import Counter
    root = _roots(count, triangles)
    size = Counter(root(i) for i in range(count))
    hits = Counter(root(i) for i in deep)
    return [dict(seed=r, vertices=size[r], confirmed_deep=n) for r, n in hits.items()]


def measure(body, garments, *, armature=None, collect_indices=False, extra=()):
    """Evaluate all selected collision shells together at rest."""
    import _common as C

    C.ensure_object_mode()
    with C.RestPose(armature):
        return _measure(body, garments, collect_indices=collect_indices, extra=extra)


def _shells(objects):
    """Join open seams but test closed solids independently (union, not parity)."""
    import _common as C

    from collections import defaultdict
    from mathutils.bvhtree import BVHTree

    def describe(verts, tris, boundary):
        bounds = [(min(p[k] for p in verts), max(p[k] for p in verts)) for k in range(3)]
        return (BVHTree.FromPolygons(verts, tris, all_triangles=True), verts, tris), boundary, bounds

    def components(verts, tris):
        root = _roots(len(verts), tris)
        groups = defaultdict(list)
        for tri in tris:
            groups[root(tri[0])].append(tri)
        for group in groups.values():
            ids = {}
            local = [tuple(ids.setdefault(i, len(ids)) for i in tri) for tri in group]
            points = [verts[i] for i in ids]
            yield points, local, _body_boundary_edges(local)

    # Split by mesh indices before welding. Coincident points on distinct
    # solids must not connect them. Only open parts can share a seam.
    open_verts, open_tris = [], []
    for obj in objects:
        verts, _, tris = C.world_geometry(obj)
        if not tris:
            raise C.PipelineError("the evaluated collision surface has no triangles")
        for points, local, boundary in components(verts, tris):
            if boundary:
                offset = len(open_verts)
                open_verts.extend(points)
                open_tris.extend(tuple(i + offset for i in tri) for tri in local)
            else:
                yield describe(points, local, 0)
    if open_tris:
        welded = {}
        ids = [welded.setdefault(tuple(round(x, 6) for x in p), len(welded)) for p in open_verts]
        # Welding can close several unrelated solids. Only the parts still
        # open share a ray tree, so nested solids cannot cancel each other.
        points = [None] * len(welded)
        for i, point in zip(ids, open_verts):
            points[i] = point
        triangles = [tuple(ids[i] for i in t) for t in open_tris]
        remaining, faces, edges = [], [], 0
        for part, local, boundary in components(points, triangles):
            if not boundary:
                yield describe(part, local, 0)
                continue
            offset = len(remaining)
            remaining.extend(part)
            faces.extend(tuple(i + offset for i in tri) for tri in local)
            edges += boundary
        if faces:
            yield describe(remaining, faces, edges)


def _measure(body, garments, *, collect_indices, extra=()):
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    import _common as C

    directions = [Vector(direction).normalized() for direction in RAY_DIRECTIONS]
    # When all five rays say "inside" on an open mesh, probe escape paths
    # along all three axes before allowing an automatic rejection.
    escape = [Vector(d).normalized() for d in ((1, .017, .011), (-1, .013, .019),
              (.017, 1, -.013), (.011, -1, .017), (-.017, .011, 1), (.013, -.017, -1))]
    objects = list(dict.fromkeys([body, *extra]))
    shells = list(_shells(objects))
    boundary_edges = sum(n for _, n, _ in shells)

    reports = []
    for mesh in garments:
        if mesh.type != "MESH":
            reports.append({"mesh_name": mesh.name, "status": "skipped",
                            "reason": "selection is not a mesh", "total_verts": 0,
                            "inside_count": 0, "inside_pct": 0.0})
            continue
        verts, _, tris = C.world_geometry(mesh)
        # Ignore distant closed details once per garment instead of per vertex.
        bounds_g = [(min(axis), max(axis)) for axis in zip(*verts)]
        nearby = [shell for shell in shells if shell[1] or all(
            a <= hi and b >= lo for (a, b), (lo, hi) in zip(bounds_g, shell[2]))]
        inside = []
        deepest = 0.0
        deep = []
        ambiguous = 0
        disagreement = 0
        unmeasured = 0
        for i, point in enumerate(verts):
            if len(verts) >= 10000 and (i % 10000 == 0 or i == len(verts) - 1):
                print(f"[AVATAR_PIPELINE] rest {mesh.name}: {i + 1}/{len(verts)}", flush=True)
            depth = 0.0
            mixed = uncertain = unknown = False
            for (body_tree, _, _), boundary, bounds in nearby:
                # Keep near-exterior points for open-rim uncertainty diagnostics.
                outside = any(p < lo or p > hi for p, (lo, hi) in zip(point, bounds))
                if outside and (not boundary or
                                any(p < lo - .10 or p > hi + .10 for p, (lo, hi) in zip(point, bounds))):
                    continue
                nearest, normal, _, distance = body_tree.find_nearest(point)
                if nearest is None:
                    unknown = True
                    continue
                if distance <= DEPTH_TOLERANCE_M:
                    continue
                results = [_ray_inside(body_tree, point, direction) for direction in directions]
                if boundary and all(results):
                    results.extend(_ray_inside(body_tree, point, direction) for direction in escape)
                if None in results:
                    unknown = True
                    continue
                votes = sum(results)
                mixed |= 0 < votes < len(results)
                inward = (point - nearest).dot(normal) < 0
                if not outside and votes == len(results) and (not boundary or inward):
                    depth = max(depth, distance)
                elif votes >= 2 or (boundary and inward and not outside):
                    # A single dissenting ray through a remote opening is common
                    # even for clear exterior cloth. Require local corroboration.
                    uncertain = True
            disagreement += mixed
            unmeasured += unknown
            ambiguous += uncertain and not depth
            if depth:
                inside.append(i)
                deepest = max(deepest, depth)
                if depth > DEEP_CROSSING_M:
                    deep.append(i)

        crossings = None
        if tris:
            garment_tree = BVHTree.FromPolygons(verts, tris, all_triangles=True)
            crossings = sum(C.triangle_crossings((garment_tree, verts, tris), surface)
                            for surface, _, _ in shells)
        status = "measured" if verts and tris else "unmeasurable"
        report = {"mesh_name": mesh.name, "status": status, "total_verts": len(verts),
                  "inside_count": len(inside), "inside_pct": len(inside) / len(verts) if verts else 0.0,
                  "deepest_mm": round(deepest * 1000, 3), "depth_tolerance_mm": DEPTH_TOLERANCE_M * 1000,
                  "triangle_intersections": crossings, "mixed_ray_votes": disagreement,
                  "confirmed_deep_vertices": len(deep), "ambiguous_vertices": ambiguous,
                  "deep_components": _components(len(verts), tris, deep),
                  "collision_meshes": [o.name for o in objects],
                  "deep_crossing_depth_mm": DEEP_CROSSING_M * 1000,
                  "unmeasured_vertices": unmeasured, "body_boundary_edges": boundary_edges}
        if collect_indices and len(verts) == len(mesh.data.vertices):
            report["inside_indices"] = inside
        reports.append(report)
    return reports


def _inside_share(report):
    return report["inside_count"] / report["total_verts"] if report["total_verts"] else 0.0


def summary(report):
    if report["status"] != "measured":
        return f"clipping audit: {report['mesh_name']}: {report['status']}"
    return (
        f"clipping audit: {report['mesh_name']} has {report['inside_count']}/{report['total_verts']} "
        f"buried vertices ({_inside_share(report):.4%}), depth {report['deepest_mm']:.3f} mm, "
        f"{report['triangle_intersections']} crossing triangle pairs, "
        f"{report['confirmed_deep_vertices']} confirmed deeper than {DEEP_CROSSING_M * 1000:g} mm, "
        f"{report['mixed_ray_votes']} mixed ray votes"
    )


def verdict(report, threshold=BURIAL_LIMIT):
    if report["status"] != "measured":
        return "REJECT"
    deep = report["confirmed_deep_vertices"]
    if (_inside_share(report) > threshold or
            (report["triangle_intersections"] and deep >= MIN_DEEP_WITNESSES
             and deep / report["total_verts"] >= DEEP_CROSSING_SHARE)):
        return "REJECT"
    if deep or report.get("ambiguous_vertices") or report.get("unmeasured_vertices"):
        return "REVIEW"
    return "PASS"


def enforce(reports, blend, *, threshold=BURIAL_LIMIT, overrides=(), accept=()):
    for report in reports:
        report["verdict"] = verdict(report, threshold)
        report.pop("accepted_review", None)
        report.pop("burial_override", None)
    names = {r["mesh_name"] for r in reports}
    allowed = {}
    for flag, entries in (("--accept", accept), ("--allow-burial", overrides)):
        for entry in entries:
            name, sep, reason = entry.partition("=")
            name, reason = name.strip(), reason.strip()
            if not sep or not reason or name not in names or name in allowed:
                raise ClippingRejected(f"invalid {flag} {entry!r}, use unique name=reason. "
                                       f"Audited names: {sorted(names)}.", reports)
            allowed[name] = (flag, reason)

    failed = [] if reports else ["no garments measured"]
    review = []
    for report in reports:
        name = report["mesh_name"]
        decision = report["verdict"]
        report["warn"] = bool(report.get("warn") or decision != "PASS" or report.get("triangle_intersections"))
        flag, reason = allowed.get(name, ("", ""))
        if report["status"] != "measured":
            failed.append(summary(report))
        elif report.get("unmeasured_vertices") and decision == "REJECT":
            failed.append(summary(report) + ". Unmeasured rays require a geometry fix.")
        elif decision == "REJECT":
            if flag == "--allow-burial":
                report["burial_override"] = reason
            else:
                failed.append(summary(report))
        elif decision == "REVIEW":
            if flag == "--accept" and not report.get("unmeasured_vertices"):
                report["accepted_review"] = reason
            else:
                review.append(name)
        if report["warn"]:
            print(f"[AVATAR_PIPELINE] WARN {decision}: {summary(report)} "
                  f"deep islands={report.get('deep_components', [])} {flag} {reason}", flush=True)
    if failed:
        raise ClippingRejected(
            f"REJECT: automatic fit rejected (limit {threshold:.0%} per garment, "
            f"depth > {DEPTH_TOLERANCE_M * 1000:g} mm, or crossings with at least "
            f"{DEEP_CROSSING_SHARE:.1%} and {MIN_DEEP_WITNESSES} vertices confirmed deeper than "
            f"{DEEP_CROSSING_M * 1000:g} mm): {'; '.join(failed)}. "
            f"Inspect {blend} in rest pose or follow the staged graft walkthrough at "
            "docs/when-it-fails.md#two-separately-bought-pieces.", reports)
    if review:
        raise ClippingRejected(
            f'REVIEW: inspect {blend} with render_fit_sheet.py --garments "{"|".join(review)}" '
            '--out-dir fresh-views. Re-run audit_rest_clipping with --accept "Mesh=picture and reason" '
            'for each reviewed mesh. Unmeasured rays require a geometry fix.', reports)
    return reports
