# SPDX-License-Identifier: GPL-3.0-or-later
"""Config seeding, home resolution and the numbered-migration framework.

Seed-once files must receive retroactive fixes through numbered migrations
(with a backup written first). CONFIG_VERSION restarts at 1 for the new
home, so the framework is exercised with a synthetic migration shaped like
a real one (the fit_amount collapse-cliff clamp).

Run:  python -m unittest tests.test_config_migration -v   (from the repo root)
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from helpers import HermeticTestCase, captured_stdout as _quiet

from orchestrator import config


def _example_migration_1_to_2(data: dict) -> dict:
    """Shape of a real migration: clamp a dangerous seeded value, switch off a
    known-broken option, add a section introduced later."""
    blender = data.setdefault("blender", {})
    for preset in (blender.get("style_presets") or {}).values():
        if isinstance(preset, dict) and float(preset.get("fit_amount", 0)) > 0.85:
            preset["fit_amount"] = 0.85
    efit = blender.get("efit_settings")
    if isinstance(efit, dict) and efit.get("use_proxy_hull") is True:
        efit["use_proxy_hull"] = False
    data.setdefault("unity", {}).setdefault("favorite_packages", [])
    return data


class TestConfigSeeding(HermeticTestCase):
    def test_version_restarts_at_one(self):
        self.assertEqual(config.CONFIG_VERSION, 1)

    def test_missing_file_seeded_at_current_version(self):
        config._ensure_storage()
        data = json.loads(config.config_file().read_text(encoding="utf-8"))
        self.assertEqual(data["version"], config.CONFIG_VERSION)
        self.assertEqual(data, config._bundled_defaults())

    def test_default_sections(self):
        data = config._bundled_defaults()
        self.assertNotIn("generation", data)
        self.assertEqual(set(data), {"version", "blender", "unity", "library", "tools"})
        self.assertEqual(set(data["blender"]),
                         {"style_presets", "efit_settings", "efit_passes", "clipping_threshold", "previews"})
        unity = data["unity"]
        self.assertEqual(unity["favorite_packages"], [])
        self.assertIs(unity["favorites_on_clone"], False)
        self.assertEqual(unity["poiyomi_shader"], "")
        self.assertEqual(unity["piece_name_strip_prefixes"], [])
        self.assertEqual(unity["strip_contact_prefixes"], [])
        self.assertEqual(data["library"], {"outfits_dir": ""})
        self.assertEqual(data["tools"], {"vrc_get_exe": "", "seven_zip_exe": ""})

    def test_load_config_seeds_lazily(self):
        self.assertFalse(self.home.exists())
        cfg = config.load_config()
        self.assertTrue(config.config_file().is_file())
        self.assertEqual(cfg["version"], config.CONFIG_VERSION)

    def test_home_resolved_at_call_time(self):
        self.assertEqual(config.config_file(), self.home / "config.json")
        other = self.tmp / "other-home"
        os.environ["AVATAR_PIPELINE_HOME"] = str(other)
        self.assertEqual(config.home_dir(), other)
        self.assertEqual(config.config_file(), other / "config.json")

    def test_default_home_name(self):
        del os.environ["AVATAR_PIPELINE_HOME"]
        self.assertEqual(config.home_dir(), Path.home() / ".avatar-pipeline")

    def test_cache_is_per_home(self):
        self.assertEqual(config.get_efit_passes(), 3)
        other = self.tmp / "other-home"
        other.mkdir()
        (other / "config.json").write_text(json.dumps(
            {"version": 1, "blender": {"efit_passes": 1}}), encoding="utf-8")
        os.environ["AVATAR_PIPELINE_HOME"] = str(other)
        self.assertEqual(config.get_efit_passes(), 1)

    def test_unreadable_config_falls_back_to_defaults(self):
        self.home.mkdir(parents=True)
        config.config_file().write_text("{not json", encoding="utf-8")
        with _quiet():
            cfg = config.load_config()
        self.assertEqual(cfg, config._bundled_defaults())

    def test_bom_config_is_read(self):
        self.home.mkdir(parents=True)
        config.config_file().write_bytes(
            b"\xef\xbb\xbf" + json.dumps({"version": 1, "blender": {"efit_passes": 2}}).encode("utf-8"))
        self.assertEqual(config.get_efit_passes(), 2)

    def test_partial_sections_merge_over_defaults(self):
        self.home.mkdir(parents=True)
        config.config_file().write_text(json.dumps(
            {"version": 1, "tools": {"seven_zip_exe": "D:/Tools/7z.exe"}}), encoding="utf-8")
        self.assertEqual(config.get_tool_exe("seven_zip_exe"), "D:/Tools/7z.exe")
        self.assertEqual(config.get_tool_exe("vrc_get_exe"), "")
        self.assertEqual(config.get_library_config(), {"outfits_dir": ""})
        self.assertEqual(config.get_favorite_packages(), [])


class TestConfigMigration(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.patch_object(config, "CONFIG_VERSION", 2)
        self.patch_object(config, "_MIGRATIONS", {1: _example_migration_1_to_2})
        self.home.mkdir(parents=True)

    def _write(self, data: dict) -> None:
        config.config_file().write_text(json.dumps(data), encoding="utf-8")

    def _read(self) -> dict:
        return json.loads(config.config_file().read_text(encoding="utf-8"))

    def test_old_file_gets_migrated_with_backup(self):
        v1 = {
            "version": 1,
            "blender": {
                "style_presets": {
                    "tight": {"fit_amount": 0.92},
                    "loose": {"fit_amount": 0.55},
                },
                "efit_settings": {"use_proxy_hull": True, "fit_amount": 0.67},
                "efit_passes": 1,
            },
            "unity": {"texture_optimizer": {}},
        }
        self._write(v1)
        with _quiet():
            config._ensure_storage()

        data = self._read()
        self.assertEqual(data["version"], 2)
        self.assertEqual(data["blender"]["style_presets"]["tight"]["fit_amount"], 0.85)
        self.assertFalse(data["blender"]["efit_settings"]["use_proxy_hull"])
        # untouched user values survive
        self.assertEqual(data["blender"]["efit_passes"], 1)
        self.assertEqual(data["blender"]["style_presets"]["loose"]["fit_amount"], 0.55)
        # new sections appear
        self.assertIn("favorite_packages", data["unity"])
        # backup written with the pre-migration content
        backup = self.home / "config.json.v1.bak"
        self.assertTrue(backup.exists())
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), v1)

    def test_unversioned_file_treated_as_version_one(self):
        self._write({"blender": {"style_presets": {"tight": {"fit_amount": 0.95}}}})
        with _quiet():
            config._ensure_storage()
        data = self._read()
        self.assertEqual(data["version"], 2)
        self.assertEqual(data["blender"]["style_presets"]["tight"]["fit_amount"], 0.85)

    def test_current_version_untouched(self):
        self._write({"version": 2, "blender": {}, "unity": {}})
        before = config.config_file().read_text(encoding="utf-8")
        config._ensure_storage()
        self.assertEqual(config.config_file().read_text(encoding="utf-8"), before)
        self.assertFalse((self.home / "config.json.v2.bak").exists())

    def test_newer_version_untouched(self):
        self._write({"version": 7, "blender": {}})
        before = config.config_file().read_text(encoding="utf-8")
        config._ensure_storage()
        self.assertEqual(config.config_file().read_text(encoding="utf-8"), before)

    def test_missing_migration_stops_at_last_known_version(self):
        self.patch_object(config, "CONFIG_VERSION", 3)
        self._write({"version": 1, "blender": {}})
        with _quiet():
            config._ensure_storage()
        self.assertEqual(self._read()["version"], 2)

    def test_existing_backup_not_overwritten(self):
        backup = self.home / "config.json.v1.bak"
        backup.write_text("original backup", encoding="utf-8")
        self._write({"version": 1})
        with _quiet():
            config._ensure_storage()
        self.assertEqual(backup.read_text(encoding="utf-8"), "original backup")


if __name__ == "__main__":
    unittest.main()
