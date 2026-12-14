# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare a garment export with its source using Blender-independent snapshots."""

WEIGHT_TOLERANCE = 0.0001


def normalized_weights(groups):
    weights = {name: weight for name, weight in groups if weight > 0.0}
    total = sum(weights.values())
    return {name: weight / total for name, weight in weights.items()}


def compare_export(shipped, source_weights, armature, hierarchy, got, imported_weights, forbidden, *, rigid=None):
    rigid = rigid or {}
    problems = []
    parity = {}
    meshes = got["meshes"]
    missing = sorted(set(shipped) - set(meshes))
    extra = sorted(set(meshes) - set(shipped))
    if missing or extra:
        problems.append(f"mesh names differ (missing: {missing}; extra: {extra})")
    body_meshes = sorted(forbidden.intersection(meshes))
    if body_meshes:
        problems.append(f"unexpected body or face meshes: {body_meshes}")

    rigs = got["armatures"]
    imported_bones = rigs.get(armature, {}).get("bone_parents", {})
    if set(rigs) != {armature}:
        problems.append(f"expected armature {armature!r}, found {sorted(rigs)}")
    missing_bones = sorted(set(hierarchy) - set(imported_bones))
    extra_bones = sorted(set(imported_bones) - set(hierarchy))
    wrong_parents = sorted(n for n in hierarchy.keys() & imported_bones.keys()
                           if hierarchy[n] != imported_bones[n])
    if missing_bones or extra_bones or wrong_parents:
        problems.append(f"bone hierarchy differs (missing: {missing_bones[:12]}; "
                        f"extra: {extra_bones[:12]}; wrong parents: {wrong_parents[:12]})")

    for name, source in shipped.items():
        orphan_groups = sorted(set(source["weighted_groups"]) - imported_bones.keys())
        if orphan_groups:
            problems.append(f"{name}: source weighted groups with no exported bone: {orphan_groups[:20]}")
        if name not in meshes:
            continue
        mesh = meshes[name]
        for label, snapshot, vertex_weights in (
            ("source", source, source_weights[name]), ("FBX", mesh, imported_weights[name])
        ):
            if name in rigid:
                if snapshot["bone_parent"] != rigid[name] or snapshot["skin_bound"] or snapshot["weighted_groups"]:
                    problems.append(
                        f"{name}: {label} rigid piece must be parented to {rigid[name]!r} without skinning")
            else:
                if not snapshot["skin_bound"]:
                    problems.append(f"{name}: {label} has no effective Armature binding to {armature!r}")
                deforming_bones = set(snapshot["deforming_bones"])
                unweighted = sum(not deforming_bones.intersection(weights)
                                 for weights in vertex_weights)
                if unweighted or not vertex_weights:
                    problems.append(f"{name}: {label} has {unweighted}/{len(vertex_weights)} vertices "
                                    "without effective bone weights")
        for field in ("verts", "keys", "materials"):
            if source[field] != mesh[field]:
                problems.append(f"{name}: {field} changed from {source[field]} to {mesh[field]}")
        orphan_groups = sorted(set(mesh["weighted_groups"]) - imported_bones.keys())
        if orphan_groups:
            problems.append(f"{name}: FBX weighted groups with no exported bone: {orphan_groups[:20]}")
        if source["verts"] != mesh["verts"]:
            continue

        worst = 0.0
        mismatches = 0
        first = None
        for i, (before, after) in enumerate(zip(source_weights[name], imported_weights[name])):
            difference = max((abs(before.get(b, 0.0) - after.get(b, 0.0))
                              for b in before.keys() | after.keys()), default=0.0)
            worst = max(worst, difference)
            if difference > WEIGHT_TOLERANCE:
                mismatches += 1
                if first is None:
                    first = i
        parity[name] = {"vertices": mesh["verts"], "max_abs_delta": worst,
                        "tolerance": WEIGHT_TOLERANCE, "mismatched_vertices": mismatches}
        if mismatches:
            problems.append(f"{name}: normalized bone weights differ at {mismatches} vertices "
                            f"(first: {first}; maximum delta {worst:.6g})")
    return problems, parity
