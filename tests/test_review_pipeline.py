# SPDX-License-Identifier: GPL-3.0-or-later
"""Cover the Blender-only command and automatic export provenance."""
import io
import json
import sys
from types import SimpleNamespace
import unittest

import helpers
from helpers import HermeticTestCase, REPO_ROOT, make_profile, write

from fit_provenance import fit_attempt, reuse_problem
from orchestrator import paths, pipeline, run_blender


class TestBlenderOnlyPipeline(HermeticTestCase):
    def setup_fit(self):
        profile = make_profile(self, unity_base_project="", unity_main_scene="", unity_projects_root="")
        fbx = write(self.tmp / "vendor.fbx")
        self.patch("orchestrator.pipeline._existing_prepped_fbx", return_value=fbx)
        return profile

    def test_documented_blender_only_cli_succeeds(self):
        profile = self.setup_fit()
        out_blend = paths.blender_out_blend("ExampleOutfit", profile)
        out_fbx = paths.blender_out_fbx("ExampleOutfit", profile)
        self.patch("orchestrator.run_blender.run", return_value=run_blender.BlenderRunResult(
            True, "ExampleOutfit", out_blend, out_fbx, {}, 0, 0.1))
        prepare = self.patch("orchestrator.unity_runner.prepare")
        self.patch_object(sys, "argv", ["pipeline", "--name", "ExampleOutfit", "--skip-prep", "--skip-unity"])
        stdout = io.StringIO()
        self.patch_object(sys, "stdout", stdout)
        self.assertEqual(pipeline._main(), 0)
        self.assertIn("ok           = True", stdout.getvalue())
        self.assertIn("[unity] skipped", stdout.getvalue())
        prepare.assert_not_called()

    def test_rejected_rerun_blocks_skip_blender_and_preserves_old_fbx(self):
        profile = self.setup_fit()
        fbx = paths.blender_out_fbx("ExampleOutfit", profile)
        with fit_attempt(fbx):
            fbx.write_bytes(b"previous verified FBX")
        self.assertIsNone(reuse_problem(fbx))
        with self.assertRaisesRegex(RuntimeError, "buried"):
            with fit_attempt(fbx):
                self.assertIn("no matching verified FBX", reuse_problem(fbx))
                raise RuntimeError("buried")
        result = pipeline.run(None, name_override="ExampleOutfit", skip_prep=True,
                              skip_blender=True, skip_unity=True)
        self.assertFalse(result.ok)
        self.assertIn("no matching verified FBX", result.error)
        self.assertEqual(fbx.read_bytes(), b"previous verified FBX")
        with fit_attempt(fbx):
            fbx.write_bytes(b"new verified FBX")
        self.assertIsNone(reuse_problem(fbx))
        fbx.write_bytes(b"changed after verification")
        self.assertIsNotNone(reuse_problem(fbx))

    def test_concurrent_fit_cannot_replace_the_current_attempt(self):
        fbx = self.tmp / "out.fbx"
        with fit_attempt(fbx):
            with self.assertRaisesRegex(RuntimeError, "already using"):
                with fit_attempt(fbx):
                    self.fail("overlapping fit acquired the lock")
            fbx.write_bytes(b"verified")
        self.assertIsNone(reuse_problem(fbx))


class TestAutomaticExport(HermeticTestCase):
    def setUp(self):
        super().setUp()
        helpers.install_blender_stubs()
        self.addCleanup(helpers.remove_blender_stubs)
        self.op = helpers.load_module_from_path(REPO_ROOT / "tools/blender/outfit_pipeline.py", "review_op")
        self.op.bpy = SimpleNamespace(app=SimpleNamespace(binary_path="blender"),
                                      data=SimpleNamespace(objects={}))
        self.dest = write(self.tmp / "out.fbx", data=b"last known good data")

    def _export(self, filepath, *_args):
        write(self.dest.parent / filepath, data=b"new candidate")

    def test_automatic_export_requires_reimport_proof(self):
        def verifier(command, **_):
            self.assertEqual(command[command.index("--garments") + 1], "Top")
            self.assertEqual(command[command.index("--face-mesh") + 1], "")
            path = self.dest.parent / command[command.index("--report") + 1]
            write(path, json.dumps({"verified": False, "problems": ["mismatched skin"]}))
            return SimpleNamespace(returncode=1, stdout="")
        self.patch_object(self.op, "export_for_vrchat", self._export)
        self.patch_object(self.op.subprocess, "run", verifier)
        with self.assertRaisesRegex(self.op.AutomaticExportError, "mismatched skin"):
            self.op.export_verified(str(self.dest), "out.blend", [SimpleNamespace(name="Top")], "Rig", "Body", "Face")
        self.assertEqual(self.dest.read_bytes(), b"last known good data")

    def test_successful_verdict_publishes_candidate(self):
        def verifier(command, **_):
            path = self.dest.parent / command[command.index("--report") + 1]
            write(path, json.dumps({"verified": True}))
            return SimpleNamespace(returncode=0, stdout="")
        self.patch_object(self.op, "export_for_vrchat", self._export)
        self.patch_object(self.op.subprocess, "run", verifier)
        self.dest = self.tmp / "fresh.fbx"
        result = self.op.export_verified(str(self.dest), "out.blend", [SimpleNamespace(name="Top")], "Rig", "Body", "")
        self.assertTrue(result["verified"])
        self.assertEqual(self.dest.read_bytes(), b"new candidate")


if __name__ == "__main__":
    unittest.main()
