# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
import zipfile

from helpers import HermeticTestCase, captured_stdout, make_profile, make_unity_project, write
from orchestrator import paths, prep, run_unity, unity_runner


class LooseTextures(HermeticTestCase):
    def setUp(self):
        super().setUp()
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        self.profile = make_profile(self)
        self.dst = make_unity_project(self.tmp / "Copy")
        self.fbx = write(self.tmp / "pair.fbx")
        self.slots = ["Bodysuit slot[0] Bodysuit", "Jeans slot[0] Jeans"]

    def purchase(self, name):
        archive = self.tmp / (name + ".zip")
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr(name + ".fbx", b"fbx")
            for role in ("BaseColor", "Normal_OpenGL", "Metallic", "Roughness", "MixedAO", "Emission"):
                z.writestr(f"Textures/{name}_{role}.png", b"image")
            z.writestr(f"Textures/{name}_{name}_opacity.PNG", b"image")
            z.writestr("Preview.png", b"preview")
        with captured_stdout() as output:
            prep._main([str(archive), "--name", name])
        return output.getvalue()

    def test_prep_lists_maps_and_folder(self):
        output = self.purchase("Jeans")
        self.assertIn("loose texture", output.lower())
        self.assertIn("Textures", output)
        sets = prep.read_metadata("Jeans")["loose_texture_sets"]
        self.assertEqual(len(sets), 1)
        self.assertEqual(len(sets[0]["files"]), 7)
        for role in ("BaseColor", "Normal_OpenGL", "Metallic", "Roughness", "MixedAO", "Emission", "opacity"):
            self.assertIn(role, output)
        self.assertNotIn("Preview.png", output)

    def test_loose_fbx_sibling_textures(self):
        texture = write(self.tmp / "Textures/Pair_Normal_DirectX.png")
        result = prep.extract_and_locate_fbx(self.fbx, "Pair")
        self.assertEqual(Path(result.loose_texture_sets[0]["folder"]), texture.parent)

    def wire(self, slots):
        log = self.dst / "Logs" / run_unity.LOG_NAME
        def launch(*args, **kwargs):
            write(log, run_unity.DONE_PREFIX + " " + json.dumps({"entry": "RunFromArgs", "outfit": "Pair",
                                                       "missing_material_slots": slots}) + "\n")
            return type("Editor", (), {"returncode": 0, "poll": lambda self: 0})()
        self.patch('orchestrator.unity_runner.ensure_editor_scripts_current', return_value=dict(actions=[]))
        with patch.object(run_unity, "resolve_unity_exe_checked", return_value=Path("mock")), \
             patch.object(run_unity.subprocess, "Popen", side_effect=launch), \
             patch.object(sys, "argv", ["run_unity", "Pair", str(self.dst)]), captured_stdout() as out:
            self.assertEqual(run_unity._main(), 0)
        return out.getvalue().strip().splitlines()[-1]

    def test_two_purchases_finish_with_slots_and_both_texture_folders(self):
        for name in ("Bodysuit", "Jeans"):
            self.purchase(name)
        unity_runner.prepare("Pair", self.fbx, mode="in-place", project=self.dst,
                             companion_sources=["Bodysuit", "Jeans"])
        last = self.wire(self.slots)
        self.assertIn("needs materials", last.lower())
        for slot in self.slots:
            self.assertIn(slot, last)
            self.assertIn((paths.outfit_extracted_dir(slot.split()[0]) / "Textures").as_posix(), last)
        self.assertNotIn("needs materials", self.wire([]).lower())

    def test_missing_slots_even_without_maps(self):
        unity_runner.prepare("Pair", self.fbx, mode="in-place", project=self.dst)
        self.assertIn(self.slots[0], self.wire(self.slots))
