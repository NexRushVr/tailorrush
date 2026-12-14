# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for fitting diagnostics that do not need Blender."""

import unittest

from helpers import REPO_ROOT, load_module_from_path

FIT = REPO_ROOT / "tools" / "blender" / "fit"
humanoid = load_module_from_path(FIT / "_humanoid.py", "humanoid_probe_test")


class TestProbeAliases(unittest.TestCase):
    def test_dotted_suffixed_prefixed_and_lower_leg_aliases(self):
        rig = humanoid.probe_anchors(["Pelvis", "Leg.L", "Knee_L", "R_Thigh", "Lower.Leg.Right", "Foot_R"])
        self.assertEqual(rig["Hips"], "Pelvis")
        self.assertEqual(rig["LeftUpperLeg"], "Leg.L")
        self.assertEqual(rig["LeftLowerLeg"], "Knee_L")
        self.assertEqual(rig["RightUpperLeg"], "R_Thigh")
        self.assertEqual(rig["RightLowerLeg"], "Lower.Leg.Right")
        self.assertEqual(rig["RightFoot"], "Foot_R")

    def test_standard_upleg_and_leg_resolve_to_different_roles(self):
        rig = humanoid.probe_anchors(["mixamorig:LeftUpLeg", "mixamorig:LeftLeg"])
        self.assertEqual(rig["LeftUpperLeg"], "mixamorig:LeftUpLeg")
        self.assertEqual(rig["LeftLowerLeg"], "mixamorig:LeftLeg")

    def test_scale_fallback_uses_available_segments_and_reports_them(self):
        base = {"Hips": (0, 0, 1), "Spine": (0, 0, 1.2), "LeftUpperLeg": (1, 0, 1),
                "LeftLowerLeg": (1, 0, 0.6)}
        vendor = {name: (2*x, 2*y, 2*z + 0.5) for name, (x, y, z) in base.items()}
        method, scale, spans = humanoid.probe_scale(base, vendor)
        self.assertEqual(method, "median_torso_limb_spans")
        self.assertAlmostEqual(scale, 0.5)
        self.assertEqual([span[:2] for span in spans], [("Hips", "Spine"), ("LeftUpperLeg", "LeftLowerLeg")])
        self.assertEqual(humanoid.probe_scale(base, {"Hips": vendor["Hips"]}), (None, None, []))


if __name__ == "__main__":
    unittest.main()
