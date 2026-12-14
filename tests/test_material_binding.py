# SPDX-License-Identifier: GPL-3.0-or-later
"""Execute the editor's material decisions with a fake asset database."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

from helpers import captured_stdout, HermeticTestCase, REPO_ROOT, make_profile, make_unity_project, make_unitypackage, write
from orchestrator import paths, unity_runner


class MaterialBinding(HermeticTestCase):
    @unittest.skipUnless(os.name == "nt" and shutil.which("dotnet"), "requires Windows and a .NET SDK")
    def check_editor(self, source, checks):
        sdks = subprocess.check_output(["dotnet", "--list-sdks"], text=True).splitlines()
        if not sdks:
            self.skipTest("requires a .NET SDK")
        version, root = sdks[-1].split(" [")
        compiler = Path(root.rstrip("]")) / version / "Roslyn/bincore/csc.dll"
        framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
        exe = self.tmp / "Checks.exe"
        for cmd in (["dotnet", compiler, "-noconfig", "-nologo", "-nostdlib+", f"-out:{exe}",
                     *[f"-r:{framework}/{dll}.dll" for dll in ("mscorlib", "System", "System.Core")],
                     REPO_ROOT / "tools/unity/Editor/Core" / source,
                     Path(__file__).with_name(checks)], [exe]):
            result = subprocess.run(cmd, cwd=self.tmp, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_binder_without_unity(self):
        self.check_editor("MaterialBinder.cs", "MaterialBinderChecks.cs")

    def test_saved_active_scene_only_in_menu(self):
        write(self.tmp / "Assets/Main.unity", "scene")
        write(self.tmp / "Outside.unity", "scene")
        self.check_editor("OutfitImporter.cs", "OutfitImporterChecks.cs")

    def test_scopes_are_material_files_and_one_explicit_vendor_folder(self):
        p = make_profile(self)
        dst = make_unity_project(self.tmp / "Copy")
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        for name in ("Top", "Bottom"):
            make_unitypackage(paths.outfit_archive_dir(name) / (name + ".unitypackage"), [
                ("a", f"Assets/Shared/{name}.mat", b"material", b"meta"),
                ("b", f"Assets/Shared/{name}.png", b"texture", None)])
            write(paths.outfit_metadata_path(name), json.dumps({
                "selected_unitypackages": [name + ".unitypackage"],
                "primary_fbx": "Bodysuit.fbx" if name == "Top" else "Jeans.fbx"}))
        write(dst / "Assets/Shared/Body.mat")
        write(dst / "Assets/Manual/Black.mat")
        fbx = write(self.tmp / "pair.fbx")
        for _ in range(2):
            info = unity_runner.prepare("Pair", fbx, mode="in-place", project=dst, profile=p,
                                        companion_sources=["Top", "Bottom"])
            data = json.loads(Path(info["args_file"]).read_text())
            self.assertEqual(data["companion_material_owners"], ["Bottom|Jeans", "Top|Bodysuit"])
            self.assertEqual(sorted(data["companion_materials"]), ["Assets/Shared/Bottom.mat", "Assets/Shared/Top.mat"])
        unity_runner.prepare("Pair", fbx, mode="in-place", project=dst, profile=p,
                             companion_sources=["Top=Jacket|Cuffs", "Bottom=Pants"])
        self.assertEqual(json.loads(paths.args_file(dst).read_text())["companion_material_owners"],
                         ["Pants", "Jacket|Cuffs"])
        self.assertEqual(unity_runner._main(["Pair", str(fbx), "--mode", "in-place", "--project", str(dst),
                                             "--material-folder", "Assets/Manual"]), 0)
        data = json.loads(paths.args_file(dst).read_text())
        self.assertEqual(data["material_folder"], "Assets/Manual")
        self.assertEqual(data["companion_materials"], [])

    def test_repaired_material_requires_same_package_and_guid(self):
        profile = make_profile(self)
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        archive = paths.outfit_archive_dir("Top") / "Top.unitypackage"
        write(paths.outfit_metadata_path("Top"), '{"selected_unitypackages":["Top.unitypackage"]}')
        guid = "a" * 32
        meta = "guid: " + guid + "\n"
        asset = "Assets/Top/Trim.mat"
        make_unitypackage(archive, [(guid, asset, b"old shader", meta.encode())])
        dst = make_unity_project(self.tmp / "Copy")
        fbx = write(self.tmp / "Top.fbx")

        def prepare(**options):
            return unity_runner.prepare("Top", fbx, mode="in-place", project=dst, profile=profile, **options)

        prepare()
        for text in ("repaired shader", "custom colour"):
            material = write(dst / asset, text)
            stamp = material.stat().st_mtime_ns
            with captured_stdout() as output:
                prepare()
            self.assertIn("Keeping existing material " + asset, output.getvalue())
            self.assertEqual(material.read_text(), text)
            self.assertEqual(material.stat().st_mtime_ns, stamp)
        write(dst / (asset + ".meta"), "guid: " + "b" * 32)
        with self.assertRaisesRegex(ValueError, "conflict"):
            prepare(reuse_existing_materials=True)
        write(dst / (asset + ".meta"), meta)
        make_unitypackage(archive, [(guid, asset, b"different package", meta.encode())])
        for reuse in (False, True):
            with self.assertRaisesRegex(ValueError, "conflict"):
                prepare(reuse_existing_materials=reuse)
        self.assertEqual(material.read_text(), "custom colour")

    def test_hand_import_requires_confirmation_and_guid(self):
        make_profile(self)
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        guid = "c" * 32
        meta = "guid: " + guid
        asset = "Assets/Top/Trim.mat"
        make_unitypackage(paths.outfit_archive_dir("Top") / "Top.unitypackage",
                          [(guid, asset, b"original", meta.encode())])
        write(paths.outfit_metadata_path("Top"), '{"selected_unitypackages":["Top.unitypackage"]}')
        dst = make_unity_project(self.tmp / "Copy")
        material = write(dst / asset, "edited")
        args = ["Top", str(write(self.tmp / "Top.fbx")), "--mode", "in-place", "--project", str(dst)]
        with captured_stdout():
            self.assertEqual(unity_runner._main(args + ["--reuse-existing-materials"]), 1)
            write(dst / (asset + ".meta"), meta)
            self.assertEqual(unity_runner._main(args), 1)
            self.assertEqual(unity_runner._main(args + ["--reuse-existing-materials"]), 0)
            self.assertEqual(unity_runner._main(args), 0)
        self.assertEqual(material.read_text(), "edited")

    def test_manual_scope_refuses_broad_missing_and_escaped_paths_before_install(self):
        p = make_profile(self)
        dst = make_unity_project(self.tmp / "Copy")
        install = self.patch("orchestrator.unity_runner.install_editor_scripts")
        for path in ("Assets", "Assets/../Else", "Assets/Missing", "Packages/Other"):
            with self.subTest(folder=path), self.assertRaises(ValueError):
                unity_runner.prepare("Pair", write(self.tmp / "pair.fbx"), mode="in-place",
                                     project=dst, profile=p, material_folder=path)
        install.assert_not_called()
