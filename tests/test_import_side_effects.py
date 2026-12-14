# SPDX-License-Identifier: GPL-3.0-or-later
"""Importing the orchestrator must create nothing on disk, and the entry point
must list every CLI module without side effects.

Runs in fresh interpreters with the pipeline home, the user profile folder
and the app-data folders all pointed at temp locations, then checks that
nothing appeared there.

Run:  python -m unittest tests.test_import_side_effects -v   (from the repo root)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest

from helpers import HermeticTestCase, REPO_ROOT, TOOLS_DIR

EXPECTED_MODULES = {
    "__init__", "alcom", "blender_launch", "blender_runner", "config", "doctor", "favorites",
    "look_sheet", "manifest", "paths", "pipeline", "prep", "profiles", "run_blender", "run_unity",
    "state", "unity_hub", "unity_runner", "unitypackage_inspect", "vendor_lib",
    "colorway_sheet", "help_prompt", "material_deps", "streaming_mips", "vrcx_usage",
}
NOT_PORTED = ("genai", "gen_pipeline", "gen_set", "retexture", "run_gen_blender", "run_reference",
              "store_parser", "optimize_clones", "material_variants", "backup", "controlcenter")

IMPORT_ALL = """
import importlib, json, pkgutil, sys
sys.path.insert(0, sys.argv[1])
import orchestrator
names = sorted(m.name for m in pkgutil.iter_modules(orchestrator.__path__))
for name in names:
    importlib.import_module("orchestrator." + name)
print(json.dumps(names))
"""


class TestImportSideEffects(HermeticTestCase):
    def _sandbox_env(self) -> dict:
        self.user = self.tmp / "user"
        self.user.mkdir()
        env = dict(os.environ)
        env.update({
            "PYTHONDONTWRITEBYTECODE": "1",
            "AVATAR_PIPELINE_HOME": str(self.home),
            "USERPROFILE": str(self.user),
            "HOME": str(self.user),
            "APPDATA": str(self.tmp / "appdata"),
            "LOCALAPPDATA": str(self.tmp / "localappdata"),
        })
        env.pop("AVATAR_PIPELINE_DOWNLOADS", None)
        env.pop("AVATAR_PIPELINE_LIBRARY", None)
        return env

    def _assert_nothing_created(self) -> None:
        self.assertFalse(self.home.exists(), "pipeline home was created")
        self.assertEqual(list(self.user.iterdir()), [], "files appeared in the user profile")
        self.assertFalse((self.tmp / "appdata").exists())
        self.assertFalse((self.tmp / "localappdata").exists())

    def test_importing_every_module_creates_nothing(self):
        env = self._sandbox_env()
        proc = subprocess.run([sys.executable, "-c", IMPORT_ALL, str(TOOLS_DIR)],
                              capture_output=True, text=True, env=env, cwd=str(self.tmp), timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        names = set(json.loads(proc.stdout.strip().splitlines()[-1])) | {"__init__"}
        self.assertEqual(names, EXPECTED_MODULES)
        self._assert_nothing_created()

    def test_run_py_help_lists_modules_and_creates_nothing(self):
        env = self._sandbox_env()
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "run.py"), "--help"],
                              capture_output=True, text=True, env=env, cwd=str(self.tmp), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for module in ("doctor", "profiles", "pipeline", "prep", "run_blender", "run_unity",
                       "unity_runner", "state", "blender_runner", "vendor_lib"):
            self.assertRegex(proc.stdout, rf"(?m)^\s+{module}\s")
        for module in ("config", "paths", "manifest", "blender_launch"):
            self.assertNotRegex(proc.stdout, rf"(?m)^\s+{module}\s")
        self._assert_nothing_created()

    def test_run_py_unknown_module_exits_2(self):
        env = self._sandbox_env()
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "run.py"), "nope"],
                              capture_output=True, text=True, env=env, cwd=str(self.tmp), timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown module", proc.stderr)

    def test_roadmap_modules_are_not_referenced(self):
        names = "|".join(NOT_PORTED)
        pattern = re.compile(
            rf"from\s+\.\s+import\s+(?:{names})\b"        # from . import genai
            rf"|from\s+\.(?:{names})\s+import"             # from .genai import x
            rf"|from\s+orchestrator\s+import\s+(?:{names})\b"
            rf"|orchestrator\.(?:{names})\b"               # python -m orchestrator.genai
            r"|get_generation_config|\"generation\"")
        offenders = []
        for py in sorted((TOOLS_DIR / "orchestrator").glob("*.py")):
            for n, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{py.name}:{n}: {line.strip()}")
        for name in NOT_PORTED:
            self.assertFalse((TOOLS_DIR / "orchestrator" / f"{name}.py").exists(), name)
        self.assertFalse((TOOLS_DIR / "orchestrator" / "controlcenter").exists())
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
