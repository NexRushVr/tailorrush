# SPDX-License-Identifier: GPL-3.0-or-later
"""Archive intake: name derivation from the vendor library, zip extraction into
the outfit library (fixtures built at runtime), FBX hand-off with companions
and 7-Zip resolution.

Run:  python -m unittest tests.test_prep -v   (from the repo root)
"""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
import unittest.mock
import zipfile
from pathlib import Path

from helpers import HermeticTestCase, captured_stdout, write

from orchestrator import config, prep, vendor_lib


class _PrepFixture(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.downloads = self.tmp / "Downloads"
        self.downloads.mkdir()
        self.library = self.tmp / "library"
        os.environ["AVATAR_PIPELINE_DOWNLOADS"] = str(self.downloads)
        os.environ["AVATAR_PIPELINE_LIBRARY"] = str(self.library)

    def vendor_file(self, name: str, **fields) -> Path:
        return write(self.home / "vendors" / f"{name}.json", json.dumps({"name": name, **fields}))

    def make_zip(self, name: str, members: dict[str, bytes]) -> Path:
        path = self.downloads / name
        with zipfile.ZipFile(path, "w") as zf:
            for member, payload in members.items():
                zf.writestr(member, payload)
        return path


class TestVendorLibrary(_PrepFixture):
    def test_seeds_generic_defaults_only_on_first_read(self):
        self.assertFalse((self.home / "vendors").exists())
        vendors = vendor_lib.load_all()
        self.assertEqual(list(vendors), ["_defaults"])
        seeded = json.loads((self.home / "vendors" / "_defaults.json").read_text(encoding="utf-8"))
        self.assertEqual(seeded["base_tokens"], [])
        self.assertEqual(seeded["match_patterns"], [])
        self.assertIn("heels", seeded["rigid_keywords"])
        self.assertIn("cape", seeded["loose_keywords"])
        self.assertIn("bodysuit", seeded["tight_keywords"])
        self.assertEqual(vendor_lib.get_combined_base_tokens(), [])
        self.assertEqual(sorted(p.name for p in (self.home / "vendors").iterdir()), ["_defaults.json"])

    def test_defaults_reseeded_next_to_user_vendor_files(self):
        self.vendor_file("VendorA", match_patterns=["vendora"], base_tokens=["BASE_A"])
        combined = vendor_lib.get_combined_keywords()
        self.assertIn("heels", combined["rigid"])  # generic sets never vanish
        self.assertTrue((self.home / "vendors" / "_defaults.json").is_file())

    def test_user_edits_to_defaults_win(self):
        write(self.home / "vendors" / "_defaults.json",
              json.dumps({"name": "_defaults", "base_tokens": ["BASE_Z"], "rigid_keywords": ["staff"]}))
        self.assertEqual(vendor_lib.get_combined_base_tokens(), ["BASE_Z"])
        self.assertEqual(vendor_lib.get_combined_keywords()["rigid"], ["staff"])

    def test_match_and_legacy_alias(self):
        self.vendor_file("VendorA", match_patterns=["vendor_?a"], base_variants=["BASE_A"])
        self.vendor_file("Broken", match_patterns=["[unclosed"])
        write(self.home / "vendors" / "garbage.json", "{nope")
        with captured_stdout():
            v = vendor_lib.match("ExampleOutfit_by_Vendor_A.zip")
            self.assertEqual(v.name, "VendorA")
            self.assertEqual(v.base_tokens, ["BASE_A"])
            self.assertEqual(vendor_lib.match("thing [unclosed.zip").name, "Broken")
            self.assertIsNone(vendor_lib.match("unrelated.zip"))


class TestNameDerivation(_PrepFixture):
    def test_strips_tokens_versions_author(self):
        self.vendor_file("VendorA", base_tokens=["BASE_A", "BASE_A Mesh"])
        write(self.home / "vendors" / "_defaults.json",
              json.dumps({"name": "_defaults", "base_tokens": ["BASE_B"]}))
        cases = {
            "!ExampleOutfit_BASE_A_v1.2_by_VendorA.zip": "ExampleOutfit",
            "Example Outfit BASE_A Mesh 1.0.3.fbx": "ExampleOutfit",
            "example-outfit-BASE_B.7z": "ExampleOutfit",
            "ExampleOutfitByVendorA.rar": "ExampleOutfit",
        }
        for filename, expected in cases.items():
            with self.subTest(filename=filename):
                self.assertEqual(prep.derive_outfit_name(filename)[0], expected)

    def test_candidates(self):
        best, candidates = prep.derive_outfit_name("Example Dress Set.zip")
        self.assertEqual(best, "ExampleDressSet")
        self.assertEqual(candidates, ["ExampleDressSet", "ExampleDress", "Example"])

    def test_without_tokens_nothing_is_stripped(self):
        # No base tokens are bundled: an unknown token stays in the name.
        self.assertEqual(prep.derive_outfit_name("ExampleOutfit BASE_A.zip")[0], "ExampleOutfitBASEA")


class TestExtraction(_PrepFixture):
    def test_newest_archive_is_organized_into_the_library(self):
        self.vendor_file("VendorA", base_tokens=["BASE_A"])
        old = self.make_zip("Older_Outfit.zip", {"Older/Older.fbx": b"x"})
        past = time.time() - 3600
        os.utime(old, (past, past))
        archive = self.make_zip("ExampleOutfit_BASE_A_v1.2_by_VendorA.zip", {
            "ExampleOutfit/Accessory.fbx": b"small",
            "ExampleOutfit/Body/ExampleOutfit_BASE_A.fbx": b"F" * 2048,
            "ExampleOutfit/readme.txt": b"hi",
        })
        result = prep.extract_and_locate_fbx(None)
        self.assertEqual(result.outfit_name, "ExampleOutfit")
        outfit = self.library / "ExampleOutfit"
        self.assertEqual(result.archived_to, outfit / "archive" / archive.name)
        self.assertTrue(archive.exists(), "prep preserves the original download by default")
        self.assertTrue(old.exists())
        self.assertEqual(result.fbx_path.name, "ExampleOutfit_BASE_A.fbx")  # largest FBX wins
        self.assertTrue(result.fbx_path.is_relative_to(outfit / "extracted"))
        self.assertTrue((outfit / "exported").is_dir())
        meta = json.loads((outfit / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["source_kind"], "archive")
        self.assertEqual(meta["src_filename"], archive.name)
        self.assertEqual(Path(meta["primary_fbx"]), result.fbx_path)
        self.assertEqual(prep.read_metadata("ExampleOutfit")["outfit_name"], "ExampleOutfit")

    def test_no_move_copies_and_name_override(self):
        archive = self.make_zip("whatever.zip", {"a/b.fbx": b"fbx"})
        with captured_stdout():
            prep._main([str(archive), "--name", "CustomName", "--no-move"])
        self.assertTrue(archive.exists())
        self.assertTrue((self.library / "CustomName" / "archive" / "whatever.zip").is_file())

    def test_move_only_moves_the_primary_download(self):
        fbx = write(self.downloads / "Bunny Dress.fbx", data=b"FBX")
        package = write(self.downloads / "Bunny Dress Mats.unitypackage", data=b"pkg")
        with captured_stdout():
            prep._main([str(fbx), "--name", "ExampleOutfit", "--move"])
        archive = self.library / "ExampleOutfit" / "archive"
        self.assertEqual((archive / fbx.name).read_bytes(), b"FBX")
        self.assertEqual((archive / package.name).read_bytes(), b"pkg")
        self.assertFalse(fbx.exists())
        self.assertTrue(package.exists())

    def test_substring_resolution_and_ambiguity(self):
        self.make_zip("ExampleOutfit Red.zip", {"a.fbx": b"1"})
        self.make_zip("ExampleOutfit Blue.zip", {"a.fbx": b"1"})
        self.assertEqual(prep.resolve_source("red").name, "ExampleOutfit Red.zip")
        with self.assertRaises(ValueError):
            prep.resolve_source("exampleoutfit")
        with self.assertRaises(FileNotFoundError):
            prep.resolve_source("does-not-exist")

    def test_no_recent_archive(self):
        with self.assertRaises(FileNotFoundError):
            prep.resolve_source(None)

    def test_archive_without_fbx(self):
        archive = self.make_zip("NoMesh.zip", {"readme.txt": b"hi"})
        with self.assertRaises(FileNotFoundError):
            prep.extract_and_locate_fbx(str(archive))

    def test_fbx_handoff_collects_companions(self):
        fbx = write(self.downloads / "ExampleOutfit Dress.fbx", data=b"FBX")
        companion = write(self.downloads / "ExampleOutfit Dress Materials.unitypackage", data=b"pkg")
        unrelated = write(self.downloads / "Holiday Photos.zip", data=b"zip")
        with captured_stdout():
            result = prep.extract_and_locate_fbx(str(fbx))
        outfit = self.library / result.outfit_name
        self.assertEqual(result.fbx_path, outfit / "extracted" / fbx.name)
        self.assertEqual([p.name for p in result.companions], [companion.name])
        self.assertTrue((outfit / "archive" / companion.name).is_file())
        self.assertTrue(fbx.exists())
        self.assertTrue(companion.exists())
        self.assertTrue(unrelated.exists())
        meta = json.loads((outfit / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["source_kind"], "fbx")
        self.assertEqual(len(meta["companions"]), 1)

    def test_one_shared_word_does_not_select_an_unrelated_package(self):
        fbx = write(self.downloads / "ExampleOutfit.fbx", data=b"FBX")
        unrelated = write(self.downloads / "ExampleAvatar.unitypackage", data=b"pkg")
        with captured_stdout() as output:
            result = prep.extract_and_locate_fbx(str(fbx))
        self.assertEqual(result.companions, [])
        self.assertIn(f"skipped uncertain companion: {unrelated}", output.getvalue())
        self.assertFalse((result.archived_to.parent / unrelated.name).exists())
        self.assertTrue(unrelated.exists())

    def test_ambiguous_packages_need_explicit_selection(self):
        fbx = write(self.downloads / "Bunny Dress.fbx", data=b"FBX")
        mats = write(self.downloads / "Bunny Dress Mats.unitypackage", data=b"one")
        other = write(self.downloads / "Bunny Dress Materials.unitypackage", data=b"two")
        with captured_stdout() as output:
            result = prep.extract_and_locate_fbx(str(fbx))
        self.assertEqual(result.companions, [])
        self.assertIn(mats.name, output.getvalue())
        self.assertIn(other.name, output.getvalue())
        with captured_stdout():
            prep._main([str(fbx), "--companion", str(mats)])
        self.assertEqual(prep.read_metadata(result.outfit_name)["selected_unitypackages"], [mats.name])
        self.assertFalse((result.archived_to.parent / other.name).exists())


class TestSevenZip(_PrepFixture):
    def setUp(self):
        super().setUp()
        os.environ["ProgramFiles"] = str(self.tmp / "pf")
        os.environ["ProgramFiles(x86)"] = str(self.tmp / "pf86")

    def test_config_override_beats_path(self):
        exe = write(self.tmp / "tools" / "7z.exe", data=b"")
        self.home.mkdir(parents=True, exist_ok=True)
        config.config_file().write_text(json.dumps(
            {"version": 1, "tools": {"seven_zip_exe": str(exe)}}), encoding="utf-8")
        self.patch("shutil.which", return_value=str(self.tmp / "path" / "7z.exe"))
        self.assertEqual(prep.find_seven_zip(), exe)

    def test_path_then_program_files(self):
        on_path = str(self.tmp / "path" / "7z.exe")
        which = self.patch("shutil.which", return_value=on_path)
        self.assertEqual(prep.find_seven_zip(), Path(on_path))
        which.return_value = None
        self.assertIsNone(prep.find_seven_zip())
        installed = write(self.tmp / "pf" / "7-Zip" / "7z.exe", data=b"")
        self.assertEqual(prep.find_seven_zip(), installed)

    def test_helpful_error_without_any_extractor(self):
        self.patch("orchestrator.prep.find_seven_zip", return_value=None)
        modules_patch = unittest.mock.patch.dict(sys.modules, {"py7zr": None, "rarfile": None})
        modules_patch.start()
        self.addCleanup(modules_patch.stop)
        archive = write(self.downloads / "ExampleOutfit.7z", data=b"7z")
        with self.assertRaises(RuntimeError) as ctx:
            prep.extract(archive, self.tmp / "out")
        self.assertIn("7-Zip", str(ctx.exception))


class TestVendorPermissions(HermeticTestCase):
    def test_vendor_defaults_permission_warning_is_actionable(self):
        from helpers import captured_stdout
        from orchestrator import vendor_lib

        self.patch("orchestrator.vendor_lib._ensure_storage", side_effect=PermissionError("access denied"))
        with captured_stdout() as out:
            self.assertIsNone(vendor_lib.ensure_defaults_file())
            self.assertIn(vendor_lib.DEFAULTS_NAME, vendor_lib.load_all())
        for name in ("folder permissions", "AVATAR_PIPELINE_HOME", "AVATAR_PIPELINE_LIBRARY"):
            self.assertIn(name, out.getvalue())



if __name__ == "__main__":
    unittest.main()
