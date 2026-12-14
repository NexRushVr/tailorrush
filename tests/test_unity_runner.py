# SPDX-License-Identifier: GPL-3.0-or-later
"""Unity project preparation on fake projects in a temp dir.

Covers the editor-script mirror (including stale-file cleanup that never
leaves the install dir), the args file, clone vs in-place target selection,
the duplicate-type guard, companion .unitypackage extraction and - on
Windows - robocopy cloning of a tiny tree (root-only exclusions, nested
package folders kept, open-project guard).

Run:  python -m unittest tests.test_unity_runner -v   (from the repo root)
"""
from __future__ import annotations

import json
import os
import subprocess
import shutil
import time
import unittest
from pathlib import Path

from helpers import (HermeticTestCase, fake_blueprint_id, make_profile, make_unity_project,
                     make_unitypackage, captured_stdout, write)

from orchestrator import paths, prep, state, unity_runner

HAVE_ROBOCOPY = shutil.which("robocopy") is not None

PIPELINE_CS = """using UnityEditor;
// The class OutfitPipeline is the batch entry point.
namespace AvatarPipeline
{
    public static class OutfitPipeline { public static void RunFromArgs() {} }
    public class OutfitArgs { public string outfit_name; }
}
"""
WINDOW_CS = """namespace AvatarPipeline.UI
{
    public class TextureOptimizerWindow { }
}
"""


class _RunnerFixture(HermeticTestCase):
    def setUp(self):
        super().setUp()
        # Fake repo tools/unity/Editor tree.
        self.src = self.tmp / "repo-editor"
        write(self.src / "Core" / "OutfitPipeline.cs", PIPELINE_CS)
        write(self.src / "Core" / "OutfitPipeline.cs.meta", "guid: from-repo-must-not-copy")
        write(self.src / "Core" / "Pipeline.asmdef", "{}")
        write(self.src / "UI" / "TextureOptimizerWindow.cs", WINDOW_CS)
        write(self.src / "__pycache__" / "junk.pyc", "x")
        self.patch_object(paths, "UNITY_EDITOR_SCRIPTS", self.src)
        # never query the real process list from tests; TestOpenProjectDetection covers it
        self.patch_object(unity_runner, "unity_command_lines", lambda: [])

        self.profile = make_profile(self)
        self.base = self.profile.unity_base_project
        self.fbx = write(self.tmp / "exports" / "ExampleBaseExampleOutfit.fbx", data=b"FBX" * 10)

    def install_dir(self, project: Path) -> Path:
        return project / "Assets" / "Editor" / "AvatarPipeline"

    def other_project(self, name: str = "WorkingCopy") -> Path:
        return make_unity_project(self.tmp / "work" / name, scene=self.profile.unity_main_scene)


class TestEditorScriptMirror(_RunnerFixture):
    def test_installs_sources_and_skips_meta_asmdef_cache(self):
        project = self.other_project()
        info = unity_runner.install_editor_scripts(project)
        inst = self.install_dir(project)
        self.assertEqual(Path(info["install_dir"]), inst)
        self.assertTrue((inst / "Core" / "OutfitPipeline.cs").is_file())
        self.assertTrue((inst / "UI" / "TextureOptimizerWindow.cs").is_file())
        self.assertFalse((inst / "Core" / "OutfitPipeline.cs.meta").exists())
        self.assertFalse((inst / "Core" / "Pipeline.asmdef").exists())
        self.assertFalse((inst / "__pycache__").exists())
        self.assertEqual(sorted(info["copied"]), ["Core/OutfitPipeline.cs", "UI/TextureOptimizerWindow.cs"])

    def test_stale_cleanup_is_limited_to_install_dir(self):
        project = self.other_project()
        inst = self.install_dir(project)
        # Stale content inside our install dir
        write(inst / "Old" / "Stale.cs", "stale")
        write(inst / "Old.meta", "guid: old")
        write(inst / "Core" / "Removed.cs", "removed")
        write(inst / "Core" / "Removed.cs.meta", "guid: removed")
        # Unity-generated metas for files that still ship must survive
        write(inst / "Core.meta", "guid: core-folder")
        write(inst / "Core" / "OutfitPipeline.cs.meta", "guid: unity-owned")
        # Neighbours outside the install dir must never be touched
        outside = [
            write(project / "Assets" / "Editor" / "Other.cs", "user script"),
            write(project / "Assets" / "Editor" / "AvatarPipeline.meta", "guid: install-dir"),
            write(project / "Assets" / "Editor" / "AvatarPipelineExtras" / "Keep.cs", "user"),
            write(project / "Assets" / "Scripts" / "Stale.cs", "user"),
        ]

        info = unity_runner.install_editor_scripts(project)

        self.assertFalse((inst / "Old").exists())
        self.assertFalse((inst / "Old.meta").exists())
        self.assertFalse((inst / "Core" / "Removed.cs").exists())
        self.assertFalse((inst / "Core" / "Removed.cs.meta").exists())
        self.assertEqual((inst / "Core.meta").read_text(encoding="utf-8"), "guid: core-folder")
        self.assertEqual((inst / "Core" / "OutfitPipeline.cs.meta").read_text(encoding="utf-8"),
                         "guid: unity-owned")
        for f in outside:
            self.assertTrue(f.is_file(), f)
        self.assertIn("Core/Removed.cs", info["removed"])

    def test_reinstall_is_idempotent_and_keeps_timestamps(self):
        project = self.other_project()
        unity_runner.install_editor_scripts(project)
        target = self.install_dir(project) / "Core" / "OutfitPipeline.cs"
        before = target.stat().st_mtime_ns
        info = unity_runner.install_editor_scripts(project)
        self.assertEqual(info["copied"], [])
        self.assertEqual(info["removed"], [])
        self.assertEqual(target.stat().st_mtime_ns, before)
        self.assertEqual(unity_runner.ensure_editor_scripts_current(project)["actions"], [])

    def test_changed_source_is_recopied(self):
        project = self.other_project()
        unity_runner.install_editor_scripts(project)
        src = self.src / "UI" / "TextureOptimizerWindow.cs"
        src.write_text(WINDOW_CS.replace("{ }", "{ int x; }"), encoding="utf-8")
        info = unity_runner.install_editor_scripts(project)
        self.assertEqual(info["copied"], ["UI/TextureOptimizerWindow.cs"])
        self.assertIn("int x;", (self.install_dir(project) / "UI" / "TextureOptimizerWindow.cs")
                      .read_text(encoding="utf-8"))

    def test_missing_repo_scripts_is_clear_error(self):
        self.patch_object(paths, "UNITY_EDITOR_SCRIPTS", self.tmp / "nope")
        with self.assertRaises(FileNotFoundError):
            unity_runner.install_editor_scripts(self.other_project())


class TestRealEditorTree(HermeticTestCase):
    """The mirror against the repo's actual tools/unity/Editor tree."""

    def setUp(self):
        super().setUp()
        self.src = paths.UNITY_EDITOR_SCRIPTS
        if not self.src.is_dir():
            self.skipTest("tools/unity/Editor is not in the repo yet")

    def test_mirrors_every_shipped_subfolder_and_file(self):
        project = make_unity_project(self.tmp / "Project")
        info = unity_runner.install_editor_scripts(project)
        inst = Path(info["install_dir"])

        def shipped(p: Path) -> bool:
            rel = p.relative_to(self.src)
            return (p.is_file() and p.suffix.lower() not in (".meta", ".asmdef")
                    and not any(part.startswith(".") or part == "__pycache__" for part in rel.parts))

        if (paths.REPO_ROOT / ".git").exists():
            tracked = subprocess.check_output(
                ["git", "ls-files", "-z", "--", "tools/unity/Editor"], cwd=paths.REPO_ROOT,
            ).decode("utf-8")
            sources = [paths.REPO_ROOT / p for p in tracked.split("\0") if p]
        else:
            sources = self.src.rglob("*")
        expected = sorted(p.relative_to(self.src).as_posix() for p in sources if shipped(p))
        installed = sorted(p.relative_to(inst).as_posix() for p in inst.rglob("*") if p.is_file())
        self.assertEqual(installed, expected)
        repo_dirs = {p.name for p in self.src.iterdir() if p.is_dir() and not p.name.startswith(".")}
        self.assertEqual({p.name for p in inst.iterdir() if p.is_dir()}, repo_dirs)
        self.assertTrue(any(name.endswith(".cs") for name in installed))

    def test_real_scripts_are_not_duplicates_of_themselves(self):
        types = unity_runner.pipeline_script_types()
        self.assertIn("AvatarPipeline.OutfitPipeline", types)
        project = make_unity_project(self.tmp / "Project")
        unity_runner.install_editor_scripts(project)
        self.assertEqual(unity_runner.find_duplicate_editor_scripts(project), [])


class TestDuplicateTypes(_RunnerFixture):
    def test_declared_types_ignore_comments_and_foreign_namespaces(self):
        self.assertEqual(unity_runner.pipeline_script_types(),
                         {"AvatarPipeline.OutfitPipeline", "AvatarPipeline.OutfitArgs",
                          "AvatarPipeline.UI.TextureOptimizerWindow"})
        self.assertEqual(unity_runner._declared_pipeline_types(
            "namespace SomeoneElse { class OutfitPipeline {} }"), set())

    def test_finds_hand_copied_tool_outside_install_dir(self):
        project = self.other_project()
        unity_runner.install_editor_scripts(project)
        copy = write(project / "Assets" / "Editor" / "Copied" / "MyPipelineCopy.cs", PIPELINE_CS)
        write(project / "Assets" / "Editor" / "Unrelated.cs", "namespace Mine { class OutfitPipeline {} }")
        self.assertEqual(unity_runner.find_duplicate_editor_scripts(project), [copy])


class TestArgsFile(_RunnerFixture):
    def test_contents_and_both_copies(self):
        project = self.other_project()
        profile = make_profile(self, name="RigBase", blender_body_mesh="BodyMesh", blender_armature="Rig",
                               unity_outfit_import_dir="Assets/Imported/Outfits")
        pkg = write(self.tmp / "pkgs" / "ExampleOutfit Mats.unitypackage", data=b"x")
        with captured_stdout():
            durable = unity_runner.write_args_file(
                project, outfit_name="ExampleOutfit", outfit_fbx=self.fbx, profile=profile,
                avatar_root_name="MyAvatar", companion_unitypackages=[pkg], graft_new_bones=True)
        self.assertEqual(durable, project / "Library" / "AvatarPipeline" / "outfit_args.json")
        args = json.loads(durable.read_text(encoding="utf-8"))
        self.assertEqual(args["outfit_name"], "ExampleOutfit")
        self.assertEqual(args["avatar_name"], "RigBaseExampleOutfit")
        self.assertEqual(args["avatar_root_name"], "MyAvatar")
        self.assertEqual(args["profile"], "RigBase")
        self.assertEqual(args["profile_name"], "RigBase")
        self.assertEqual(args["body_mesh"], "BodyMesh")
        self.assertEqual(args["armature"], "Rig")
        self.assertEqual(args["unity_outfit_import_dir"], "Assets/Imported/Outfits")
        self.assertEqual(args["scene_path"], "Assets/RigBase/RigBase.unity")
        self.assertEqual(args["outfit_fbx"], self.fbx.as_posix())
        self.assertEqual(args["companion_unitypackages"], [pkg.as_posix()])
        self.assertIs(args["graft_new_bones"], True)
        self.assertIs(args["disable_other_outfit_toggles"], False)
        self.assertEqual(args["strip_contact_prefixes"], [])
        for key in ("preserve_blueprint_id", "preferred_material_token",
                    "physbone_reference_scene", "physbone_snapshot_json"):
            self.assertEqual(args[key], "", key)
        # flat payload only (JsonUtility cannot read nested objects)
        self.assertTrue(all(not isinstance(v, dict) for v in args.values()))
        temp_copy = project / "Temp" / "outfit_args.json"
        self.assertEqual(temp_copy.read_text(encoding="utf-8"), durable.read_text(encoding="utf-8"))

    def test_blueprint_restore_is_scoped_to_profile(self):
        project = self.other_project()
        mine, theirs = fake_blueprint_id(1), fake_blueprint_id(2)
        state.append(state.Record(run_id="a", outfit="ExampleOutfit", stage="upload_done",
                                  profile="SomeoneElse", blueprint_id=theirs))
        with captured_stdout():
            path = unity_runner.write_args_file(project, outfit_name="ExampleOutfit",
                                                outfit_fbx=self.fbx, profile=self.profile)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["preserve_blueprint_id"], "")
        state.append(state.Record(run_id="b", outfit="ExampleOutfit", stage="upload_done",
                                  profile=self.profile.name, blueprint_id=mine))
        with captured_stdout():
            path = unity_runner.write_args_file(project, outfit_name="ExampleOutfit",
                                                outfit_fbx=self.fbx, profile=self.profile)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["preserve_blueprint_id"], mine)

    def test_physbone_snapshot_and_reference_scene(self):
        project = self.other_project()
        snaps = self.home / "physbone_snapshots" / self.profile.name
        snap = write(snaps / "MyAvatar.json", "{}")
        with captured_stdout():
            by_root = unity_runner.write_args_file(project, outfit_name="ExampleOutfit",
                                                   outfit_fbx=self.fbx, avatar_root_name="MyAvatar")
            self.assertEqual(json.loads(by_root.read_text(encoding="utf-8"))["physbone_snapshot_json"],
                             snap.as_posix())
            # no root named + exactly one snapshot: unambiguous
            single = unity_runner.write_args_file(project, outfit_name="ExampleOutfit",
                                                  outfit_fbx=self.fbx)
            self.assertEqual(json.loads(single.read_text(encoding="utf-8"))["physbone_snapshot_json"],
                             snap.as_posix())
            other_root = unity_runner.write_args_file(project, outfit_name="ExampleOutfit",
                                                      outfit_fbx=self.fbx, avatar_root_name="OtherRoot")
            self.assertEqual(json.loads(other_root.read_text(encoding="utf-8"))["physbone_snapshot_json"], "")

        ref_scene = write(self.tmp / "ref" / "Reference.unity", "scene")
        profile = make_profile(self, name="WithRef", physbone_reference_scene=ref_scene.as_posix())
        with captured_stdout():
            path = unity_runner.write_args_file(project, outfit_name="ExampleOutfit",
                                                outfit_fbx=self.fbx, profile=profile)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["physbone_reference_scene"],
                         ref_scene.as_posix())

    def test_explicit_toggle_and_contact_options(self):
        project = self.other_project()
        with captured_stdout():
            path = unity_runner.write_args_file(
                project, outfit_name="ExampleOutfit", outfit_fbx=self.fbx,
                disable_other_outfit_toggles=True, strip_contact_prefixes=["exampleprefix"])
        args = json.loads(path.read_text(encoding="utf-8"))
        self.assertIs(args["disable_other_outfit_toggles"], True)
        self.assertEqual(args["strip_contact_prefixes"], ["exampleprefix"])

    def test_selected_material_token_from_metadata(self):
        project = self.other_project()
        os.environ["AVATAR_PIPELINE_LIBRARY"] = str(self.tmp / "library")
        write(self.tmp / "library" / "ExampleOutfit" / "metadata.json",
              json.dumps({"selected_material": "Cherry"}))
        with captured_stdout():
            path = unity_runner.write_args_file(project, outfit_name="ExampleOutfit", outfit_fbx=self.fbx)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["preferred_material_token"], "Cherry")


class TestTargetSelection(_RunnerFixture):
    def test_clone_target_uses_projects_root_and_template(self):
        self.assertEqual(unity_runner.target_project("ExampleOutfit"),
                         self.tmp / "projects" / "ExampleBaseExampleOutfit")
        with self.assertRaises(ValueError):
            unity_runner.target_project("ExampleOutfit", project=self.other_project())

    def test_in_place_requires_existing_non_base_project(self):
        with self.assertRaises(ValueError):
            unity_runner.target_project("ExampleOutfit", mode="in-place")
        with self.assertRaises(FileNotFoundError):
            unity_runner.target_project("ExampleOutfit", mode="in-place", project=self.tmp / "empty")
        with self.assertRaises(ValueError) as ctx:
            unity_runner.target_project("ExampleOutfit", mode="in-place", project=self.base)
        self.assertIn("base project", str(ctx.exception))
        work = self.other_project()
        self.assertEqual(unity_runner.target_project("ExampleOutfit", mode="in-place", project=work), work)
        with self.assertRaises(ValueError):
            unity_runner.target_project("ExampleOutfit", mode="sideways")

    def test_prepare_in_place_never_clones_or_touches_base(self):
        work = self.other_project()
        base_files_before = sorted(p.relative_to(self.base).as_posix() for p in self.base.rglob("*"))
        self.patch("orchestrator.unity_runner.copy_project",
                   side_effect=AssertionError("in-place mode must not clone"))
        with captured_stdout():
            info = unity_runner.prepare("ExampleOutfit", self.fbx, mode="in-place", project=work,
                                        avatar_root_name="MyAvatar")
        self.assertEqual(info["mode"], "in-place")
        self.assertEqual(Path(info["unity_project"]), work)
        self.assertTrue((self.install_dir(work) / "Core" / "OutfitPipeline.cs").is_file())
        args = json.loads(Path(info["args_file"]).read_text(encoding="utf-8"))
        self.assertEqual(args["avatar_root_name"], "MyAvatar")
        # in-place projects hold many outfits: never switch the others off
        self.assertIs(args["disable_other_outfit_toggles"], False)
        self.assertTrue(Path(info["manifest_path"]).is_relative_to(work))
        self.assertEqual(info["execute_method"], "AvatarPipeline.OutfitPipeline.RunFromArgs")
        self.assertTrue(info["menu_run"].startswith("Tools/Avatar Pipeline/"))
        self.assertFalse((self.tmp / "projects" / "ExampleBaseExampleOutfit").exists())
        base_files_after = sorted(p.relative_to(self.base).as_posix() for p in self.base.rglob("*"))
        self.assertEqual(base_files_before, base_files_after)

    def test_prepare_in_place_refuses_duplicate_types_before_writing(self):
        work = self.other_project()
        write(work / "Assets" / "Editor" / "HandCopied.cs", PIPELINE_CS)
        with self.assertRaises(RuntimeError) as ctx:
            unity_runner.prepare("ExampleOutfit", self.fbx, mode="in-place", project=work)
        self.assertIn("CS0101", str(ctx.exception))
        self.assertFalse(self.install_dir(work).exists())
        self.assertFalse(paths.args_file(work).exists())

    def test_prepare_in_place_requires_profile_scene(self):
        work = make_unity_project(self.tmp / "work" / "OtherScene", scene="Assets/Other.unity")
        with self.assertRaises(FileNotFoundError) as ctx:
            unity_runner.prepare("ExampleOutfit", self.fbx, mode="in-place", project=work)
        self.assertIn("unity_main_scene", str(ctx.exception))


class TestCompanionPackages(_RunnerFixture):
    def test_extracts_assets_and_skips_unsafe_paths(self):
        project = self.other_project()
        pkg = make_unitypackage(self.tmp / "ExampleOutfit Mats.unitypackage", [
            ("0a1b", "Assets/VendorA/ExampleOutfit/Dress Cherry.mat", b"material", b"guid: 0a1b"),
            ("0c2d", "Assets/VendorA/ExampleOutfit/Textures/Base.png", b"png", None),
            ("0e3f", "Assets/../../escaped.txt", b"nope", None),
        ])
        with captured_stdout():
            n = unity_runner.extract_unitypackage_to_assets(pkg, project)
        self.assertEqual(n, 2)
        mat = project / "Assets" / "VendorA" / "ExampleOutfit" / "Dress Cherry.mat"
        self.assertEqual(mat.read_bytes(), b"material")
        self.assertEqual(mat.with_name("Dress Cherry.mat.meta").read_bytes(), b"guid: 0a1b")
        self.assertTrue((project / "Assets" / "VendorA" / "ExampleOutfit" / "Textures" / "Base.png").is_file())
        self.assertFalse((self.tmp / "work" / "escaped.txt").exists())
        self.assertFalse((project / "escaped.txt").exists())

    def test_package_with_bundled_install_is_skipped_before_writing_any_assets(self):
        project = self.other_project()
        pkg = make_unitypackage(self.tmp / "ExampleOutfit Mats.unitypackage", [
            ("0a1b", "Assets/VendorA/Dress.mat", b"material", b"guid: 0a1b"),
            ("0c2d", r"Assets\VendorA\_POIYOMISHADERS\Shader.shader", b"shader", None),
        ])
        with captured_stdout() as output:
            self.assertEqual(unity_runner.extract_unitypackage_to_assets(pkg, project), 0)
        self.assertIn("bundled install", output.getvalue())
        self.assertFalse((project / "Assets" / "VendorA").exists())

    def test_prepare_uses_explicit_selection_instead_of_untracked_archive_files(self):
        os.environ["AVATAR_PIPELINE_LIBRARY"] = str(self.tmp / "library")
        source = write(self.tmp / "downloads" / "ExampleOutfit.fbx", data=b"FBX")
        package = make_unitypackage(source.with_name("Vendor Materials.unitypackage"), [
            ("0a1b", "Assets/Dress.mat", b"material", None),
        ])
        work = self.other_project()
        with captured_stdout():
            result = prep.extract_and_locate_fbx(str(source), companion_packages=[package])
            make_unitypackage(result.archived_to.with_name("ExampleOutfit Mats.unitypackage"), [
                ("0c2d", "Assets/Other.mat", b"unrelated", None),
            ])
            info = unity_runner.prepare(result.outfit_name, self.fbx, mode="in-place", project=work)
        self.assertEqual(info["extracted_companion_files"], 1)
        self.assertTrue((work / "Assets" / "Dress.mat").exists())
        self.assertFalse((work / "Assets" / "Other.mat").exists())


@unittest.skipUnless(HAVE_ROBOCOPY, "robocopy is Windows-only")
class TestCloneWithRobocopy(_RunnerFixture):
    def setUp(self):
        super().setUp()
        write(self.base / "Library" / "ArtifactDB", "cache")
        write(self.base / "Temp" / "UnityLockfile", "")
        write(self.base / "Logs" / "Editor.log", "log")
        write(self.base / "Packages" / "com.example.tool" / "Library" / "Keep.cs", "real source")
        write(self.base / "Packages" / "com.example.tool" / "package.json", "{}")
        write(self.base / "Assets" / "Library" / "AlsoKeep.txt", "user folder named Library")
        write(self.base / "Assets" / "Editor" / "Legacy" / "PipelineCopy.cs", PIPELINE_CS)
        write(self.base / "Assets" / "Editor" / "Legacy" / "PipelineCopy.cs.meta", "guid: legacy")
        write(self.base / "Assets" / "Editor" / "Legacy" / "Mine.cs", "namespace Mine { class Tool {} }")

    def test_copy_excludes_only_root_volatile_folders(self):
        dst = self.tmp / "projects" / "Copy"
        info = unity_runner.copy_project(self.base, dst)
        self.assertEqual(info["project"], dst)
        self.assertFalse((dst / "Library").exists())
        self.assertFalse((dst / "Temp").exists())
        self.assertFalse((dst / "Logs").exists())
        self.assertTrue((dst / "Packages" / "com.example.tool" / "Library" / "Keep.cs").is_file())
        self.assertTrue((dst / "Assets" / "Library" / "AlsoKeep.txt").is_file())
        self.assertTrue((dst / self.profile.unity_main_scene).is_file())
        self.assertFalse(info["packages_backfilled"])

    def test_clone_preserves_toon_package_and_vpm_manifest(self):
        shader = Path("Packages/com.poiyomi.toon/Shader.txt")
        manifest = Path("Packages/vpm-manifest.json")
        write(self.base / shader, "synthetic")
        write(self.base / manifest,
              '{"locked":{"com.poiyomi.toon":{"version":"1.0.0"},"com.example.tool":{}}}')

        dst = self.tmp / "Clone"
        info = unity_runner.copy_project(self.base, dst)

        self.assertEqual((dst / shader).read_bytes(), (self.base / shader).read_bytes())
        self.assertEqual((dst / manifest).read_bytes(), (self.base / manifest).read_bytes())
        self.assertFalse(info["packages_backfilled"])

    def test_force_rejects_containing_the_base_and_unmarked_projects(self):
        with self.assertRaisesRegex(ValueError, "overlap"):
            unity_runner.copy_project(self.base, self.base.parent, force=True)
        other = self.other_project()
        with self.assertRaisesRegex(ValueError, "requires a TailorRush clone"):
            unity_runner.copy_project(self.base, other, force=True)
        self.assertTrue((other / "Assets").is_dir())

    def test_clone_leaves_out_duplicate_pipeline_scripts(self):
        with captured_stdout():
            info = unity_runner.clone_project("ExampleOutfit")
        dst = info["project"]
        legacy = dst / "Assets" / "Editor" / "Legacy"
        self.assertFalse((legacy / "PipelineCopy.cs").exists())
        self.assertFalse((legacy / "PipelineCopy.cs.meta").exists())
        self.assertTrue((legacy / "Mine.cs").is_file())
        self.assertEqual(len(info["excluded_duplicates"]), 1)
        # the base keeps its own copy - clones never modify the base
        self.assertTrue((self.base / "Assets" / "Editor" / "Legacy" / "PipelineCopy.cs").is_file())

    def test_existing_clone_needs_force_and_open_projects_are_protected(self):
        with captured_stdout():
            dst = unity_runner.clone_project("ExampleOutfit")["project"]
        with self.assertRaises(FileExistsError), captured_stdout():
            unity_runner.clone_project("ExampleOutfit")
        lockfile = write(dst / "Temp" / "UnityLockfile", "")
        handle = open(lockfile, "rb")  # a live editor holds this file open
        try:
            if not unity_runner.unity_has_project_open(dst):
                self.skipTest("this platform allows renaming an open file; lock probe not testable")
            with self.assertRaises(RuntimeError), captured_stdout():
                unity_runner.clone_project("ExampleOutfit", force=True)
            self.assertTrue((dst / "Assets").is_dir(), "a live project must not be half-deleted")
        finally:
            handle.close()
        marker = write(dst / "Assets" / "LeftoverFromOldClone.txt", "old")
        with captured_stdout():
            unity_runner.clone_project("ExampleOutfit", force=True)
        self.assertFalse(marker.exists())

    def test_packages_backfill(self):
        dst = self.tmp / "partial"
        write(dst / "Packages" / "com.example.tool" / "package.json", "{}")
        with captured_stdout():
            self.assertTrue(unity_runner._verify_packages_copy(self.base, dst))
        self.assertTrue((dst / "Packages" / "com.example.tool" / "Library" / "Keep.cs").is_file())
        self.assertFalse(unity_runner._verify_packages_copy(self.base, dst))

    def test_prepare_clone_end_to_end(self):
        os.environ["AVATAR_PIPELINE_LIBRARY"] = str(self.tmp / "library")
        archive = paths.outfit_archive_dir("ExampleOutfit")
        make_unitypackage(archive / "ExampleOutfit Mats.unitypackage", [
            ("0a1b", "Assets/VendorA/Dress Cherry.mat", b"material", b"guid: 0a1b"),
        ])
        unrelated = make_unitypackage(archive / "ExampleAvatar.unitypackage", [
            ("0c2d", "Assets/VendorB/Other.mat", b"unrelated", None),
        ])
        prep.write_metadata("ExampleOutfit", src_filename="ExampleOutfit.fbx",
                            companions=[str(unrelated)])  # older prep allowed partial matches
        with captured_stdout() as output:
            info = unity_runner.prepare_clone("ExampleOutfit", self.fbx)
        dst = Path(info["unity_project"])
        self.assertEqual(dst, self.tmp / "projects" / "ExampleBaseExampleOutfit")
        self.assertEqual(info["mode"], "clone")
        self.assertTrue((self.install_dir(dst) / "Core" / "OutfitPipeline.cs").is_file())
        self.assertEqual(info["extracted_companion_files"], 1)
        self.assertTrue((dst / "Assets" / "VendorA" / "Dress Cherry.mat").is_file())
        self.assertFalse((dst / "Assets" / "VendorB").exists())
        self.assertIn(f"skipped unconfirmed companion: {unrelated}", output.getvalue())
        args = json.loads((dst / "Library" / "AvatarPipeline" / "outfit_args.json").read_text(encoding="utf-8"))
        self.assertEqual(args["avatar_name"], "ExampleBaseExampleOutfit")
        # a clone presents its new outfit as the only default-on outfit toggle
        self.assertIs(args["disable_other_outfit_toggles"], True)
        self.assertEqual(len(args["companion_unitypackages"]), 1)
        manifest = Path(info["manifest_path"])
        self.assertEqual(manifest, dst / "Assets" / "AvatarPipeline" / "Manifests" / "ExampleOutfit.json")
        self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["outfitName"], "ExampleOutfit")
        # base project untouched
        self.assertFalse(self.install_dir(self.base).exists())
        self.assertFalse((self.base / "Assets" / "AvatarPipeline").exists())
        self.assertFalse((self.base / "Assets" / "VendorA").exists())


class TestOpenProjectDetection(HermeticTestCase):
    """The Unity.exe command-line probe next to the lockfile probe (no real processes)."""

    def test_command_line_match_needs_a_path_boundary(self):
        project = self.tmp / "VRChatProjects" / "MyAvatar"
        win = str(project).replace("/", "\\")
        fwd = str(project).replace("\\", "/")
        exe = '"C:\\Program Files\\Unity\\Hub\\Editor\\2022.3.22f1\\Editor\\Unity.exe"'
        yes = [
            f'{exe} -projectpath "{win}" -useHub -hubIPC',
            f"{exe} -projectPath {fwd} -executeMethod Cls.Run",
            f'{exe} -projectPath "{win}\\"',
            f"{exe} -projectPath={fwd.upper()}",
            f"{exe} -batchmode -projectPath {win}",
        ]
        no = [
            f'{exe} -projectpath "{win}Red" -useHub',
            f"{exe} -projectPath {fwd}_Backup",
            f"{exe} -projectPath {fwd}/Sub",
            f'{exe} -logFile "{win}.log"',
            "",
        ]
        for line in yes:
            self.assertTrue(unity_runner.command_line_opens_project(line, project), line)
        for line in no:
            self.assertFalse(unity_runner.command_line_opens_project(line, project), line)

    def test_process_probe_catches_an_editor_without_a_held_lockfile(self):
        project = make_unity_project(self.tmp / "MyAvatar")
        sibling = self.tmp / "MyAvatarRed"
        self.patch_object(unity_runner, "unity_command_lines",
                          lambda: [f'Unity.exe -projectPath "{sibling}"'])
        self.assertFalse(unity_runner.unity_has_project_open(project))
        self.patch_object(unity_runner, "unity_command_lines",
                          lambda: [f'Unity.exe -projectPath "{project}"'])
        self.assertTrue(unity_runner.unity_has_project_open(project))
        self.assertFalse(unity_runner.unity_has_project_open(project, check_processes=False))

    def test_stale_lockfile_alone_is_not_open(self):
        project = make_unity_project(self.tmp / "MyAvatar")
        write(project / "Temp" / "UnityLockfile", "")
        self.patch_object(unity_runner, "unity_command_lines", lambda: [])
        self.assertFalse(unity_runner.unity_has_project_open(project))

    def test_command_lines_parse_powershell_json(self):
        class Done:
            def __init__(self, out, rc=0):
                self.stdout, self.returncode = out, rc

        self.patch_object(unity_runner.os, "name", "nt")
        self.patch_object(unity_runner.shutil, "which", lambda name: "powershell.exe")
        cases = [
            (Done('"Unity.exe -projectPath A"'), ["Unity.exe -projectPath A"]),
            (Done('["Unity.exe -projectPath A", null, "Unity.exe -projectPath B"]'),
             ["Unity.exe -projectPath A", "Unity.exe -projectPath B"]),
            (Done(""), []),
            (Done("not json"), []),
            (Done('"x"', rc=1), []),
        ]
        for result, expected in cases:
            self.patch_object(unity_runner.subprocess, "run", lambda *a, _r=result, **k: _r)
            self.assertEqual(unity_runner.unity_command_lines(), expected)


if __name__ == "__main__":
    unittest.main()
