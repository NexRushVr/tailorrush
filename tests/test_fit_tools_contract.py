# SPDX-License-Identifier: GPL-3.0-or-later
"""Static contract checks for the per-outfit fit tools in tools/blender/fit (no Blender).

Every tool must take the profile's object names (--body-mesh/--armature/--face-mesh via
_common.add_name_args), run through _common.run (so every failure reaches the ERROR
sentinel), and be listed in the tool manual. poses_default.json must keep a shape the
pose loader accepts: [x, y, z] local Euler degrees or {"axis": [x, y, z], "deg": d}.

Run:  python -m unittest discover -s tests -p test_fit_tools_contract.py -v   (from the repo root)
"""
from __future__ import annotations

import ast
import json
import unittest

from helpers import HermeticTestCase, REPO_ROOT

FIT = REPO_ROOT / "tools" / "blender" / "fit"


def tool_files():
    return sorted(p for p in FIT.glob("*.py") if not p.name.startswith("_"))


class FitToolContractTest(HermeticTestCase):
    def test_tools_exist(self):
        self.assertGreaterEqual(len(tool_files()), 20)

    def test_every_tool_takes_name_args_and_uses_the_sentinel_runner(self):
        for path in tool_files():
            src = path.read_text(encoding="utf-8")
            with self.subTest(tool=path.name):
                self.assertIn("C.add_name_args(", src, "no --body-mesh/--armature/--face-mesh")
                self.assertIn("C.run(TOOL, main)", src, "failures would bypass the ERROR sentinel")
                tree = ast.parse(src)
                self.assertTrue(ast.get_docstring(tree), "module docstring is the --help text")

    def test_manual_lists_every_tool(self):
        manual = (FIT / "README.md").read_text(encoding="utf-8")
        for path in tool_files():
            with self.subTest(tool=path.name):
                self.assertIn("| `%s` |" % path.name, manual, "missing from the All tools table")

    def test_files_are_ascii(self):
        # Line endings depend on the checkout (core.autocrlf turns LF into CRLF on Windows
        # runners), so CRLF pairs are accepted; any other control byte or non-ASCII is not.
        for path in tool_files() + [FIT / "_common.py", FIT / "README.md", FIT / "poses_default.json"]:
            raw = path.read_bytes().replace(b"\r\n", b"\n")
            with self.subTest(file=path.name):
                bad = [i for i, c in enumerate(raw) if c > 127 or (c < 32 and c not in (9, 10))]
                self.assertEqual(bad, [], "non-ASCII or control bytes at %s" % bad[:5])

    def test_poses_file_shape(self):
        data = json.loads((FIT / "poses_default.json").read_text(encoding="utf-8"))
        poses = data.get("poses")
        self.assertIsInstance(poses, dict)
        for required in ("squat", "elbowflex", "elbowflex2", "side_leg_L_90", "side_leg_R_90"):
            self.assertIn(required, poses)
        for name, spec in poses.items():
            for role, rot in spec.items():
                with self.subTest(pose=name, role=role):
                    if isinstance(rot, dict):
                        self.assertEqual(len(rot.get("axis", [])), 3)
                        self.assertIsInstance(rot.get("deg"), (int, float))
                    else:
                        self.assertIsInstance(rot, list)
                        self.assertEqual(len(rot), 3)
        # the world-axis side lifts must point outward on both sides (left leg is +X)
        left = poses["side_leg_L_90"]["LeftUpperLeg"]
        right = poses["side_leg_R_90"]["RightUpperLeg"]
        self.assertEqual(left["axis"], [0, 1, 0])
        self.assertLess(left["deg"], 0)
        self.assertGreater(right["deg"], 0)


if __name__ == "__main__":
    unittest.main()
