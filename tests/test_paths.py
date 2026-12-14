# SPDX-License-Identifier: GPL-3.0-or-later
"""Path resolution: env overrides, config fallbacks, per-profile outputs and the
project-relative contract locations - all resolved at call time.

Run:  python -m unittest tests.test_paths -v   (from the repo root)
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from helpers import HermeticTestCase, REPO_ROOT, make_profile

from orchestrator import config, paths


class TestUserDataPaths(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.user_home = self.tmp / "user"
        self.user_home.mkdir()
        os.environ["USERPROFILE"] = str(self.user_home)
        os.environ["HOME"] = str(self.user_home)

    def test_home_and_ledger(self):
        self.assertEqual(paths.home(), self.home)
        self.assertEqual(paths.uploads_log(), self.home / "uploads.jsonl")
        self.assertEqual(paths.vendors_dir(), self.home / "vendors")
        self.assertEqual(paths.physbone_snapshot_path("MyAvatar", "ExampleBase"),
                         self.home / "physbone_snapshots" / "ExampleBase" / "MyAvatar.json")

    def test_downloads_env_beats_default(self):
        self.assertEqual(paths.downloads_dir(), self.user_home / "Downloads")
        os.environ["AVATAR_PIPELINE_DOWNLOADS"] = str(self.tmp / "dl")
        self.assertEqual(paths.downloads_dir(), self.tmp / "dl")
        self.assertEqual(paths.DOWNLOADS, self.tmp / "dl")  # lazy constant follows env

    def test_library_env_beats_config_beats_default(self):
        self.assertEqual(paths.outfits_library(),
                         self.user_home / "Documents" / "AvatarPipeline" / "outfits")
        self.home.mkdir(parents=True, exist_ok=True)
        config.config_file().write_text(json.dumps(
            {"version": 1, "library": {"outfits_dir": str(self.tmp / "configured")}}), encoding="utf-8")
        config.clear_config_cache()
        self.assertEqual(paths.outfits_library(), self.tmp / "configured")
        os.environ["AVATAR_PIPELINE_LIBRARY"] = str(self.tmp / "env-lib")
        self.assertEqual(paths.outfits_library(), self.tmp / "env-lib")
        self.assertEqual(paths.outfit_archive_dir("ExampleOutfit"),
                         self.tmp / "env-lib" / "ExampleOutfit" / "archive")
        self.assertEqual(paths.outfit_metadata_path("ExampleOutfit"),
                         self.tmp / "env-lib" / "ExampleOutfit" / "metadata.json")

    def test_home_switch_applies_immediately(self):
        os.environ["AVATAR_PIPELINE_HOME"] = str(self.tmp / "second")
        self.assertEqual(paths.uploads_log(), self.tmp / "second" / "uploads.jsonl")
        self.assertEqual(paths.HOME, self.tmp / "second")


class TestProfilePaths(HermeticTestCase):
    def test_blender_outputs_default_beside_base_blend(self):
        p = make_profile(self)
        self.assertEqual(paths.blender_output_dir(), p.blender_base_dir)
        self.assertEqual(paths.blender_out_fbx("ExampleOutfit"),
                         p.blender_base_dir / "ExampleBaseExampleOutfit.fbx")
        self.assertEqual(paths.blender_out_blend("ExampleOutfit"),
                         p.blender_base_dir / "ExampleBaseExampleOutfit.blend")

    def test_blender_output_dir_override(self):
        out = self.tmp / "outputs"
        make_profile(self, blender_output_dir=out.as_posix())
        self.assertEqual(paths.blender_output_dir(), out)
        self.assertEqual(paths.blender_out_fbx("ExampleOutfit"), out / "ExampleBaseExampleOutfit.fbx")
        self.assertEqual(paths.BLENDER_OUTPUT_DIR, out)

    def test_projects_root_env_beats_profile(self):
        p = make_profile(self)
        self.assertEqual(paths.unity_project_for("ExampleOutfit"),
                         p.unity_projects_root / "ExampleBaseExampleOutfit")
        os.environ["AVATAR_PIPELINE_PROJECTS_ROOT"] = str(self.tmp / "elsewhere")
        self.assertEqual(paths.unity_projects_root(), self.tmp / "elsewhere")
        self.assertEqual(paths.unity_project_for("ExampleOutfit"),
                         self.tmp / "elsewhere" / "ExampleBaseExampleOutfit")

    def test_active_profile_switch_applies_immediately(self):
        make_profile(self, name="ExampleBase")
        make_profile(self, name="SecondBase")  # activates SecondBase
        self.assertEqual(paths.avatar_name("ExampleOutfit"), "SecondBaseExampleOutfit")
        from orchestrator import profiles
        profiles.set_active_profile("ExampleBase")
        self.assertEqual(paths.avatar_name("ExampleOutfit"), "ExampleBaseExampleOutfit")
        self.assertEqual(paths.UNITY_BASE_PROJECT, self.tmp / "projects" / "ExampleBase")

    def test_project_relative_contract_locations(self):
        p = make_profile(self)
        project = self.tmp / "SomeProject"
        self.assertEqual(paths.editor_install_dir(project),
                         project / "Assets" / "Editor" / "AvatarPipeline")
        self.assertEqual(paths.args_file(project),
                         project / "Library" / "AvatarPipeline" / "outfit_args.json")
        self.assertEqual(paths.manifest_dir(project),
                         project / "Assets" / "AvatarPipeline" / "Manifests")
        self.assertEqual(paths.manifest_dir(), p.unity_base_project / "Assets" / "AvatarPipeline" / "Manifests")

    def test_repo_script_locations(self):
        self.assertEqual(paths.TOOLS_DIR, REPO_ROOT / "tools")
        self.assertEqual(paths.BLENDER_SCRIPTS, REPO_ROOT / "tools" / "blender")
        self.assertEqual(paths.UNITY_EDITOR_SCRIPTS, REPO_ROOT / "tools" / "unity" / "Editor")

    def test_unknown_attribute(self):
        with self.assertRaises(AttributeError):
            getattr(paths, "NOT_A_PATH")


if __name__ == "__main__":
    unittest.main()
