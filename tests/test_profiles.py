# SPDX-License-Identifier: GPL-3.0-or-later
"""Profiles: no seeded default, init/validate/use/show/list CLI with exit codes,
schema fields, template matching and editor resolution.

Run:  python -m unittest tests.test_profiles -v   (from the repo root)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import (HermeticTestCase, REPO_ROOT, make_profile, make_unity_project,
                     run_cli, write)

from orchestrator import profiles, run_unity, unity_runner

SCHEMA_KEYS = [
    "name", "blender_base_blend", "blender_body_mesh", "blender_armature", "blender_face_mesh",
    "blender_output_dir", "unity_base_project", "unity_main_scene", "unity_outfit_import_dir",
    "unity_projects_root", "outfit_naming_template", "physbone_reference_scene",
    "fit_preferences", "blender_exe", "unity_exe",
]


class _ProfileFixture(HermeticTestCase):
    """Real files for `profiles init`: a .blend, a Unity project, a projects root."""

    def setUp(self):
        super().setUp()
        self.blend = write(self.tmp / "avatars" / "ExampleBase.blend", data=b"BLENDER")
        self.project = make_unity_project(self.tmp / "projects" / "ExampleBase")
        self.projects_root = self.tmp / "projects"

    def init_args(self, name: str = "ExampleBase", *extra: str) -> list[str]:
        return ["init", name,
                "--base-blend", str(self.blend),
                "--unity-base-project", str(self.project),
                "--unity-scene", "Assets/ExampleBase/ExampleBase.unity",
                "--projects-root", str(self.projects_root),
                *extra]


class TestNoSeededProfile(HermeticTestCase):
    def test_fresh_home_has_no_profile_and_creates_nothing(self):
        self.assertEqual(profiles.list_profiles(), [])
        self.assertIsNone(profiles.active_profile_name())
        with self.assertRaises(profiles.NoActiveProfileError) as ctx:
            profiles.get_active_profile()
        self.assertIn("profiles init", str(ctx.exception))
        self.assertFalse(self.home.exists())

    def test_list_empty_prints_init_hint(self):
        rc, out = run_cli(profiles._main, ["list"])
        self.assertEqual(rc, 0)
        self.assertIn("no profiles yet", out)
        self.assertIn("profiles init", out)


class TestInit(_ProfileFixture):
    def test_init_writes_schema_and_activates_first_profile(self):
        rc, out = run_cli(profiles._main, self.init_args())
        self.assertEqual(rc, 0, out)
        path = profiles.profile_path("ExampleBase")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(list(data), SCHEMA_KEYS)
        self.assertEqual(data["blender_body_mesh"], "Body")
        self.assertEqual(data["blender_armature"], "Armature")
        self.assertEqual(data["blender_face_mesh"], "Face")
        self.assertEqual(data["blender_output_dir"], "")
        self.assertEqual(data["unity_outfit_import_dir"], "Assets/AvatarPipeline/Outfits")
        self.assertEqual(data["outfit_naming_template"], "ExampleBase{outfit}")
        self.assertEqual(data["fit_preferences"], {"default_style": "default"})
        self.assertEqual(Path(data["blender_base_blend"]), self.blend)
        self.assertEqual(profiles.active_profile_name(), "ExampleBase")

    def test_blender_only_init_and_legacy_roundtrip(self):
        rc, output = run_cli(profiles._main, ["init", "ExampleBase", "--base-blend", str(self.blend)])
        self.assertEqual(rc, 0, output)
        p = profiles.get_active_profile()
        self.assertIsNone(p.unity_base_project)
        self.assertFalse(p.unity_main_scene)
        self.assertIsNone(p.unity_projects_root)
        self.assertEqual(profiles.validate_profile(p), [])
        old = p.to_dict()
        for field in ("unity_base_project", "unity_main_scene", "unity_projects_root"):
            old.pop(field)
        self.assertEqual(profiles.Profile.from_dict(old), p)

    def test_blender_only_refused_before_unity_writes(self):
        self.assertEqual(run_cli(profiles._main,
                                 ["init", "ExampleBase", "--base-blend", str(self.blend)])[0], 0)
        with self.assertRaisesRegex(profiles.ProfileError, "unity_base_project, unity_main_scene"):
            unity_runner.target_project("ExampleOutfit")
        install = self.patch("orchestrator.unity_runner.ensure_editor_scripts_current")
        with self.assertRaisesRegex(profiles.ProfileError, "Unity is not configured"):
            run_unity.run("ExampleOutfit", self.project)
        install.assert_not_called()

    def test_init_custom_names_and_template(self):
        rc, out = run_cli(profiles._main, self.init_args(
            "ExampleBase", "--body-mesh", "BodyMesh", "--armature", "Rig", "--face-mesh", "Head",
            "--naming-template", "{outfit}_{name}"))
        self.assertEqual(rc, 0, out)
        p = profiles.load_profile("ExampleBase")
        self.assertEqual((p.blender_body_mesh, p.blender_armature, p.blender_face_mesh),
                         ("BodyMesh", "Rig", "Head"))
        self.assertEqual(p.outfit_naming_template, "{outfit}_ExampleBase")
        self.assertEqual(p.avatar_name("ExampleOutfit"), "ExampleOutfit_ExampleBase")

    def test_init_refuses_bad_paths_without_writing(self):
        args = self.init_args()
        args[args.index("--base-blend") + 1] = str(self.tmp / "missing.blend")
        rc, out = run_cli(profiles._main, args)
        self.assertEqual(rc, 1)
        self.assertIn("blender_base_blend", out)
        self.assertIn("NOT written", out)
        self.assertFalse(profiles.profile_path("ExampleBase").exists())
        self.assertIsNone(profiles.active_profile_name())

    def test_init_no_validate_writes_anyway(self):
        args = self.init_args("ExampleBase", "--no-validate")
        args[args.index("--unity-scene") + 1] = "Assets/Nope.unity"
        rc, out = run_cli(profiles._main, args)
        self.assertEqual(rc, 0, out)
        self.assertTrue(profiles.profile_path("ExampleBase").is_file())
        rc, out = run_cli(profiles._main, ["validate"])
        self.assertEqual(rc, 1)
        self.assertIn("unity_main_scene", out)

    def test_init_existing_profile_refused(self):
        self.assertEqual(run_cli(profiles._main, self.init_args())[0], 0)
        rc, out = run_cli(profiles._main, self.init_args())
        self.assertEqual(rc, 1)
        self.assertIn("already exists", out)

    def test_second_profile_keeps_active(self):
        self.assertEqual(run_cli(profiles._main, self.init_args("ExampleBase"))[0], 0)
        rc, out = run_cli(profiles._main, self.init_args("SecondBase"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(profiles.active_profile_name(), "ExampleBase")
        self.assertIn("profiles use SecondBase", out)

    def test_init_rejects_unsafe_name(self):
        rc, out = run_cli(profiles._main, self.init_args("../evil"))
        self.assertEqual(rc, 1)
        self.assertIn("letters, digits", out)

    def test_init_accepts_absolute_scene_path_inside_project(self):
        args = self.init_args()
        args[args.index("--unity-scene") + 1] = str(self.project / "Assets" / "ExampleBase" / "ExampleBase.unity")
        rc, out = run_cli(profiles._main, args)
        self.assertEqual(rc, 0, out)
        self.assertEqual(profiles.load_profile("ExampleBase").unity_main_scene,
                         "Assets/ExampleBase/ExampleBase.unity")

    def test_argparse_missing_required_flag_exits_2(self):
        rc, _out = run_cli(profiles._main, ["init", "ExampleBase"])
        self.assertEqual(rc, 2)


class TestValidateUseShowList(_ProfileFixture):
    def setUp(self):
        super().setUp()
        rc, out = run_cli(profiles._main, self.init_args())
        self.assertEqual(rc, 0, out)

    def test_validate_ok(self):
        rc, out = run_cli(profiles._main, ["validate"])
        self.assertEqual(rc, 0, out)
        self.assertIn("OK", out)

    def test_validate_reports_missing_blend(self):
        self.blend.unlink()
        rc, out = run_cli(profiles._main, ["validate", "ExampleBase"])
        self.assertEqual(rc, 1)
        self.assertIn("ERROR: blender_base_blend", out)

    def test_validate_unknown_profile(self):
        rc, out = run_cli(profiles._main, ["validate", "Nope"])
        self.assertEqual(rc, 1)
        self.assertIn("not found", out)

    def test_use_switches_and_rejects_unknown(self):
        make_profile(self, name="SecondBase", activate=False)
        rc, out = run_cli(profiles._main, ["use", "SecondBase"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(profiles.active_profile_name(), "SecondBase")
        rc, out = run_cli(profiles._main, ["use", "Nope"])
        self.assertEqual(rc, 1)
        self.assertIn("unknown profile", out)
        self.assertEqual(profiles.active_profile_name(), "SecondBase")

    def test_show_prints_json(self):
        rc, out = run_cli(profiles._main, ["show"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["name"], "ExampleBase")
        rc, out = run_cli(profiles._main, ["show", "Nope"])
        self.assertEqual(rc, 1)

    def test_list_marks_active(self):
        make_profile(self, name="SecondBase", activate=False)
        rc, out = run_cli(profiles._main, ["list"])
        self.assertEqual(rc, 0)
        self.assertIn("* ExampleBase", out)
        self.assertIn("  SecondBase", out)

    def test_cli_exit_codes_through_run_py(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        ok = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "run.py"), "profiles", "validate"],
                            capture_output=True, text=True, env=env)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        bad = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "run.py"), "profiles", "use", "Nope"],
                             capture_output=True, text=True, env=env)
        self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)


class TestProfileModel(HermeticTestCase):
    def test_empty_strings_mean_defaults(self):
        p = make_profile(self, blender_body_mesh="", blender_armature="  ", blender_face_mesh="",
                         unity_outfit_import_dir="")
        self.assertEqual((p.blender_body_mesh, p.blender_armature, p.blender_face_mesh),
                         ("Body", "Armature", "Face"))
        self.assertEqual(p.unity_outfit_import_dir, "Assets/AvatarPipeline/Outfits")
        self.assertIsNone(p.blender_output_dir)
        self.assertIsNone(p.physbone_reference_scene)
        self.assertIsNone(p.blender_exe)
        self.assertEqual(p.output_dir, p.blender_base_dir)

    def test_missing_required_field(self):
        with self.assertRaises(profiles.ProfileError) as ctx:
            profiles.Profile.from_dict({"name": "ExampleBase"})
        self.assertIn("blender_base_blend", str(ctx.exception))

    def test_round_trip(self):
        p = make_profile(self, blender_output_dir=(self.tmp / "out").as_posix())
        again = profiles.Profile.from_dict(p.to_dict())
        self.assertEqual(p, again)

    def test_bom_profile_loads(self):
        p = make_profile(self)
        path = profiles.profile_path(p.name)
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        (self.home / "active_profile").write_bytes(b"\xef\xbb\xbfExampleBase")
        self.assertEqual(profiles.get_active_profile().name, "ExampleBase")

    def test_malformed_profile_is_profile_error(self):
        p = make_profile(self)
        profiles.profile_path(p.name).write_text("{broken", encoding="utf-8")
        with self.assertRaises(profiles.ProfileError):
            profiles.load_profile(p.name)

    def test_template_matching_prefix_and_suffix(self):
        p = make_profile(self)
        self.assertEqual(p.outfit_from_project_name("ExampleBaseExampleOutfit"), "ExampleOutfit")
        self.assertIsNone(p.outfit_from_project_name("ExampleBase"))
        self.assertIsNone(p.outfit_from_project_name("SomethingElse"))
        s = make_profile(self, name="SuffixBase", activate=False,
                         outfit_naming_template="{outfit}-{name}")
        self.assertEqual(s.avatar_name("ExampleOutfit"), "ExampleOutfit-SuffixBase")
        self.assertEqual(s.outfit_from_project_name("ExampleOutfit-SuffixBase"), "ExampleOutfit")
        self.assertIsNone(s.outfit_from_project_name("ExampleOutfit-ExampleBase"))


class TestValidation(HermeticTestCase):
    def _issues(self, **overrides) -> dict[str, str]:
        p = make_profile(self, **overrides)
        return {i.field: i.level for i in profiles.validate_profile(p)}

    def test_valid_profile_has_no_errors(self):
        issues = self._issues()
        self.assertNotIn("error", issues.values(), issues)

    def test_projects_root_inside_base_project_is_error(self):
        project = self.tmp / "projects" / "ExampleBase"
        issues = self._issues(unity_projects_root=(project / "Clones").as_posix())
        self.assertEqual(issues.get("unity_projects_root"), "error")

    def test_template_without_outfit_is_error(self):
        self.assertEqual(self._issues(outfit_naming_template="ExampleBase").get("outfit_naming_template"),
                         "error")

    def test_template_unknown_placeholder_is_error(self):
        self.assertEqual(self._issues(outfit_naming_template="{avatar}{outfit}").get("outfit_naming_template"),
                         "error")

    def test_template_without_fixed_text_warns(self):
        self.assertEqual(self._issues(outfit_naming_template="{outfit}").get("outfit_naming_template"),
                         "warning")

    def test_scene_must_be_project_relative(self):
        self.assertEqual(self._issues(unity_main_scene="Scenes/Main.unity").get("unity_main_scene"), "error")

    def test_import_dir_must_be_under_assets(self):
        self.assertEqual(self._issues(unity_outfit_import_dir="Packages/Outfits").get("unity_outfit_import_dir"),
                         "error")

    def test_pinned_exe_must_exist(self):
        self.assertEqual(self._issues(unity_exe=(self.tmp / "nope.exe").as_posix()).get("unity_exe"), "error")

    def test_missing_physbone_reference_scene_warns(self):
        issues = self._issues(physbone_reference_scene=(self.tmp / "nope.unity").as_posix())
        self.assertEqual(issues.get("physbone_reference_scene"), "warning")


class TestUnityExeResolution(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.hub = self.tmp / "Hub" / "Editor"
        self.patch("orchestrator.profiles._unity_editor_roots", return_value=[self.hub])

    def _install(self, version: str) -> Path:
        return write(self.hub / version / "Editor" / "Unity.exe", data=b"")

    def test_exact_project_version_wins(self):
        self._install("2022.3.22f1")
        exact = self._install("2022.3.6f1")
        self._install("6000.0.23f1")
        project = make_unity_project(self.tmp / "p", version="2022.3.6f1")
        self.assertEqual(profiles.resolve_unity_exe(None, project_hint=project), exact)
        self.assertEqual(profiles.unity_exe_version(exact), "2022.3.6f1")

    def test_falls_back_to_2022_3_line(self):
        self._install("6000.0.23f1")
        lts = self._install("2022.3.22f1")
        project = make_unity_project(self.tmp / "p", version="2022.3.99f1")
        self.assertEqual(profiles.resolve_unity_exe(None, project_hint=project), lts)

    def test_profile_hint_and_precedence(self):
        match = self._install("2022.3.22f1")
        profile = make_profile(self)  # base project uses 2022.3.22f1
        self.assertEqual(profiles.resolve_unity_exe(profile), match)
        pinned = write(self.tmp / "pinned" / "Unity.exe", data=b"")
        pinned_profile = make_profile(self, name="Pinned", activate=False, unity_exe=pinned.as_posix())
        self.assertEqual(profiles.resolve_unity_exe(pinned_profile), pinned)
        env_exe = write(self.tmp / "env" / "Unity.exe", data=b"")
        os.environ[profiles.UNITY_EXE_ENV] = str(env_exe)
        self.assertEqual(profiles.resolve_unity_exe(pinned_profile), env_exe)

    def test_nothing_installed(self):
        self.assertIsNone(profiles.resolve_unity_exe(None))


if __name__ == "__main__":
    unittest.main()
