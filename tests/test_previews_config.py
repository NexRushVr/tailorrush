# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for the multi-angle preview config plumbing (no Blender).

Orchestrator side: ``config.get_previews_config()`` merges partial user
settings over the shipped defaults. Blender side: loads
tools/blender/outfit_pipeline.py with bpy/mathutils/bmesh stubbed out and
checks the pure-Python surface - angle presets, hardcoded-fallback <->
orchestrator.config parity, and the _config_previews() defaults path. The
Blender-side tests skip while the script is not in the repo.

Run:  python -m unittest tests.test_previews_config -v   (from the repo root)
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
import unittest

import helpers
from helpers import HermeticTestCase, REPO_ROOT, captured_stdout, make_profile, write

from orchestrator import config, look_sheet, paths

PIPELINE_PATH = REPO_ROOT / "tools" / "blender" / "outfit_pipeline.py"
MISSING_REASON = ("tools/blender/outfit_pipeline.py is not in the repo yet; "
                  "Blender-side preview config checks skipped")


class _BlenderModuleCase(HermeticTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not PIPELINE_PATH.is_file():
            raise unittest.SkipTest(MISSING_REASON)
        helpers.install_blender_stubs()
        cls.mod = helpers.load_module_from_path(PIPELINE_PATH, "outfit_pipeline_previews_test")

    @classmethod
    def tearDownClass(cls):
        helpers.remove_blender_stubs()
        super().tearDownClass()


class TestOrchestratorPreviewsConfig(HermeticTestCase):
    def test_defaults_when_config_has_no_previews(self):
        self.home.mkdir(parents=True)
        config.config_file().write_text(json.dumps({"version": 1, "blender": {}}), encoding="utf-8")
        self.assertEqual(config.get_previews_config(), config._DEFAULT_PREVIEWS)

    def test_partial_user_previews_merge_over_defaults(self):
        self.home.mkdir(parents=True)
        config.config_file().write_text(json.dumps(
            {"version": 1, "blender": {"previews": {"angle_preset": "minimal"}}}), encoding="utf-8")
        got = config.get_previews_config()
        self.assertEqual(got["angle_preset"], "minimal")
        self.assertEqual(got["max_renders"], config._DEFAULT_PREVIEWS["max_renders"])

    def test_accessor_returns_a_copy(self):
        got = config.get_previews_config()
        got["angle_preset"] = "mutated"
        self.assertEqual(config._DEFAULT_PREVIEWS["angle_preset"], "standard")


class TestLookCapture(HermeticTestCase):
    def test_existing_sheet_requires_successful_fresh_capture(self):
        profile = make_profile(self)
        exe = write(self.tmp / "Unity.exe", "fixture")
        self.patch("orchestrator.look_sheet.profiles.resolve_unity_exe", return_value=exe)
        self.patch("orchestrator.look_sheet.tempfile.tempdir", new=str(self.tmp))
        sheet = (paths.blender_output_dir(profile) / "previews" / profile.name
                 / look_sheet.SHEET_NAME)
        write(sheet, data=b"old")

        def pretend_unity(cmd, env, **kwargs):
            out = Path(env[look_sheet.LOOK_DIR_ENV])
            write(out / look_sheet.SHEET_NAME, data=b"fresh")
            return subprocess.CompletedProcess(cmd, 0)

        run = self.patch("orchestrator.look_sheet.subprocess.run", side_effect=pretend_unity)
        with self.assertRaisesRegex(RuntimeError, "capture did not complete"), captured_stdout():
            look_sheet.capture(None, profile=profile)
        self.assertEqual(sheet.read_bytes(), b"old")

        def pretend_success(cmd, env, **kwargs):
            write(Path(cmd[cmd.index("-logFile") + 1]),
                  '[AVATAR_PIPELINE] DONE {"entry":"AvatarLookCapture"}\n')
            return pretend_unity(cmd, env, **kwargs)

        run.side_effect = pretend_success
        with captured_stdout():
            self.assertEqual(look_sheet.capture(None, profile=profile), sheet)
        self.assertEqual(sheet.read_bytes(), b"fresh")


class TestAnglePresets(_BlenderModuleCase):
    LEGACY_9 = {"front", "back", "side", "left", "fronthi_l", "fronthi_r",
                "backhi_l", "backhi_r", "top"}

    def test_standard_superset_of_legacy(self):
        # Preview consumers resolve preview_{front,side,back}.png literally -
        # "standard" must keep every legacy view name emitting.
        standard = {name for name, _mult in self.mod.ANGLE_PRESETS["standard"]}
        legacy = {name for name, _mult in self.mod.ANGLE_PRESETS["legacy"]}
        self.assertEqual(legacy, self.LEGACY_9)
        self.assertTrue(standard.issuperset(self.LEGACY_9),
                        f"standard missing {self.LEGACY_9 - standard}")
        for required in ("front", "side", "back"):
            self.assertIn(required, standard)

    def test_presets_have_unique_view_names(self):
        for preset, views in self.mod.ANGLE_PRESETS.items():
            names = [n for n, _ in views]
            self.assertEqual(len(names), len(set(names)),
                             f"duplicate view names in preset {preset!r}")


class TestAutomaticFitChecks(_BlenderModuleCase):
    def test_clipping_verdict_uses_unrounded_counts_per_garment(self):
        borderline = {"mesh_name": "Top", "status": "measured", "inside_count": 10000,
                      "total_verts": 100000, "deepest_mm": 2, "triangle_intersections": 0,
                      "confirmed_deep_vertices": 0, "mixed_ray_votes": 0}
        self.mod.enforce_clipping_verdict([borderline], "fit.blend")
        over = {**borderline, "inside_count": 10001}
        with self.assertRaisesRegex(RuntimeError, r"Top has 10001/100000.*10\.0010%.*staged graft"):
            self.mod.enforce_clipping_verdict([borderline, over], "fit.blend")

    def test_missing_shape_key_warning_names_only_the_removed_key(self):
        from types import SimpleNamespace
        mesh = SimpleNamespace(name="Top", data=SimpleNamespace(shape_keys=SimpleNamespace(
            key_blocks=[SimpleNamespace(name="Basis"), SimpleNamespace(name="Loose")])))
        warnings = []
        with captured_stdout() as output:
            self.mod._warn_missing_shape_keys(mesh, {"Loose", "Tuck"}, warnings)
        self.assertIn("Top: Tuck", output.getvalue())
        self.assertNotIn("Loose", output.getvalue())
        self.assertEqual(len(warnings), 1)

    def test_unknown_preset_raises_before_creating_output(self):
        dest = self.tmp / "preview"
        with self.assertRaisesRegex(ValueError, "unknown preview angle preset"):
            self.mod.render_previews(str(dest), [], preset="unknown")
        self.assertFalse(dest.exists())


class TestBlenderPreviewsFallback(_BlenderModuleCase):
    def test_hardcoded_matches_orchestrator_defaults(self):
        # The Blender-side fallback dict must stay identical to the
        # orchestrator seed so standalone-Blender and orchestrated runs
        # behave the same with a missing/legacy config.json.
        self.assertEqual(self.mod._HARDCODED_PREVIEWS, config._DEFAULT_PREVIEWS)

    def test_config_previews_defaults_when_no_config(self):
        mod = self.mod
        saved_cache = mod._CONFIG_CACHE
        try:
            # Simulate "no config anywhere": an empty in-process cache means
            # neither the orchestrator import path nor a JSON read runs.
            mod._CONFIG_CACHE = {}
            got = mod._config_previews()
        finally:
            mod._CONFIG_CACHE = saved_cache
        self.assertEqual(got, mod._HARDCODED_PREVIEWS)
        # and it must be a copy, not the module dict itself
        got["angle_preset"] = "mutated"
        self.assertEqual(mod._HARDCODED_PREVIEWS["angle_preset"], "standard")

    def test_config_previews_user_overrides_merge(self):
        mod = self.mod
        saved_cache = mod._CONFIG_CACHE
        try:
            mod._CONFIG_CACHE = {"blender": {"previews": {"angle_preset": "minimal"}}}
            got = mod._config_previews()
        finally:
            mod._CONFIG_CACHE = saved_cache
        self.assertEqual(got["angle_preset"], "minimal")
        # untouched keys fall through to the hardcoded defaults
        self.assertEqual(got["max_renders"], mod._HARDCODED_PREVIEWS["max_renders"])


if __name__ == "__main__":
    unittest.main()
