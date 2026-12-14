# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for fitting diagnostics that do not need Blender."""

from copy import deepcopy
import unittest

from helpers import REPO_ROOT, load_module_from_path

FIT = REPO_ROOT / "tools" / "blender" / "fit"
export = load_module_from_path(FIT / "_export_verify.py", "export_verify_test")


class TestExportVerification(unittest.TestCase):
    def setUp(self):
        self.parents = {"Hips": None, "Spine": "Hips"}
        self.source = {"Top": {"verts": 1, "keys": 2, "vgroups": 2, "materials": ["Cloth", "Trim"],
                               "weighted_groups": ["Hips", "Spine"], "skin_bound": True,
                               "bone_parent": None, "deforming_bones": ["Hips", "Spine"]}}
        self.source_weights = {"Top": [{"Hips": 0.75, "Spine": 0.25}]}
        self.actual = {"meshes": deepcopy(self.source),
                       "armatures": {"Rig": {"bones": 2, "bone_parents": deepcopy(self.parents)}}}
        self.actual_weights = deepcopy(self.source_weights)

    def compare(self, **options):
        return export.compare_export(self.source, self.source_weights, "Rig", self.parents,
                                     self.actual, self.actual_weights, {"Body"}, **options)

    def test_normalized_weights_match_and_small_rounding_is_allowed(self):
        weights = export.normalized_weights([("Hips", 0.375), ("Spine", 0.125), ("Unused", 0)])
        self.assertEqual(weights, self.source_weights["Top"][0])
        self.actual_weights["Top"] = [{"Hips": 0.75005, "Spine": 0.24995}]
        errors, parity = self.compare()
        self.assertEqual(errors, [])
        self.assertEqual(parity["Top"]["mismatched_vertices"], 0)

    def test_identically_missing_skinning_is_rejected(self):
        for mesh in (self.source["Top"], self.actual["meshes"]["Top"]):
            mesh.update(weighted_groups=[], skin_bound=False)
        self.source_weights["Top"] = self.actual_weights["Top"] = [{}]
        errors, _ = self.compare()
        self.assertTrue(any("no effective Armature binding" in e for e in errors))
        self.assertTrue(any("without effective bone weights" in e for e in errors))

    def test_declared_rigid_accessory_must_preserve_direct_bone_parent(self):
        for mesh in (self.source["Top"], self.actual["meshes"]["Top"]):
            mesh.update(weighted_groups=[], skin_bound=False, bone_parent="Spine")
        self.source_weights["Top"] = self.actual_weights["Top"] = [{}]
        self.assertEqual(self.compare(rigid={"Top": "Spine"})[0], [])
        self.actual["meshes"]["Top"]["bone_parent"] = "Hips"
        self.assertIn("FBX rigid piece must be parented", self.compare(rigid={"Top": "Spine"})[0][0])

    def test_equal_counts_cannot_hide_material_parent_or_skin_changes(self):
        self.actual["meshes"]["Top"]["materials"].reverse()
        self.actual["armatures"]["Rig"]["bone_parents"]["Spine"] = None
        self.actual_weights["Top"] = [{"Hips": 0.70, "Spine": 0.30}]
        errors, parity = self.compare()
        self.assertEqual(parity["Top"]["mismatched_vertices"], 1)
        for detail in ("materials changed", "wrong parents", "normalized bone weights"):
            self.assertTrue(any(detail in problem for problem in errors), errors)

    def test_body_changed_bone_name_and_orphan_weights_fail(self):
        self.actual["meshes"]["Body"] = deepcopy(self.source["Top"])
        self.actual["armatures"]["Rig"]["bone_parents"] = {"Hips": None, "Head": "Hips"}
        errors, _ = self.compare()
        for detail in ("unexpected body", "missing: ['Spine']", "source weighted groups with no exported bone",
                       "FBX weighted groups with no exported bone"):
            self.assertTrue(any(detail in problem for problem in errors), errors)


if __name__ == "__main__":
    unittest.main()
