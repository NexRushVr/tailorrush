# SPDX-License-Identifier: GPL-3.0-or-later
"""Anti-drift guard across the language boundary: the C# fallback literals in
TextureOptimizer.cs / BudgetPlanner.cs must match orchestrator.config's
bundled defaults. Both sides read <home>/config.json at runtime, but each
falls back to baked-in constants when the file is absent - this test fails
loudly when one side's fallbacks are edited alone.

Parsing is regex-based on purpose: no C# toolchain needed, and the tier
blocks are plain `field = literal,` initializers. A C# file that is not in
the repo yet skips its test; once it exists, any difference FAILS.

The same approach guards the rest of the Python <-> C# seam: every key the
orchestrator writes to outfit_args.json must be an OutfitArgs field
(JsonUtility silently drops unknown keys), the batch entry points, menu
paths and sentinel must exist, shared project-relative paths must agree,
and every config key the Unity reader maps must be seeded by config.py.

Run:  python -m unittest tests.test_csharp_drift -v   (from the repo root)
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from helpers import HermeticTestCase, REPO_ROOT, captured_stdout, make_profile, make_unity_project

from orchestrator import config, look_sheet, paths, profiles, run_unity, unity_runner

UI_DIR = REPO_ROOT / "tools" / "unity" / "Editor" / "UI"
TEXOPT_CS = UI_DIR / "TextureOptimizer.cs"
BUDGET_CS = UI_DIR / "BudgetPlanner.cs"
CORE_DIR = REPO_ROOT / "tools" / "unity" / "Editor" / "Core"
PIPELINE_CS = CORE_DIR / "OutfitPipeline.cs"
CONFIG_CS = CORE_DIR / "PipelineConfig.cs"
LOOK_CS = CORE_DIR / "AvatarLookCapture.cs"
THUMB_CS = CORE_DIR / "ThumbnailCapture.cs"
SNAPSHOT_CS = CORE_DIR / "PhysBoneSnapshot.cs"

_TIER_BLOCK = re.compile(
    r'FromTier\("(?P<tier>\w+)",\s*new OptimizerConfig\s*\{(?P<body>.*?)\}\)',
    re.DOTALL)
_FIELD = re.compile(r'(?P<name>\w+)\s*=\s*(?P<value>[0-9.]+)f?\s*,')


def _skip_if_missing(path) -> None:
    if not path.is_file():
        raise unittest.SkipTest(
            f"{path.relative_to(REPO_ROOT).as_posix()} is not in the repo yet; C# drift check skipped")


def _read(path: Path) -> str:
    _skip_if_missing(path)
    return path.read_text(encoding="utf-8-sig")


def _class_body(src: str, class_name: str) -> str:
    """Text between the braces of ``class <class_name>`` (brace-matched)."""
    m = re.search(rf"\bclass\s+{class_name}\b[^{{]*\{{", src)
    if not m:
        raise AssertionError(f"class {class_name} not found")
    depth, i = 1, m.end()
    while depth and i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
    return src[m.end():i - 1]


def _public_fields(body: str) -> set[str]:
    """Names of plain ``public Type name;`` field declarations."""
    return set(re.findall(r"public\s+[A-Za-z_][\w.]*(?:\[\])?\s+@?([A-Za-z_]\w*)\s*;", body))


def _string_consts(src: str) -> dict[str, str]:
    return dict(re.findall(r'const\s+string\s+(\w+)\s*=\s*"([^"]*)"\s*;', src))


def _parse_csharp_tiers() -> dict[str, dict[str, float]]:
    src = TEXOPT_CS.read_text(encoding="utf-8-sig")
    tiers: dict[str, dict[str, float]] = {}
    for m in _TIER_BLOCK.finditer(src):
        fields = {}
        for f in _FIELD.finditer(m.group("body")):
            raw = f.group("value")
            fields[f.group("name")] = float(raw) if "." in raw else int(raw)
        tiers[m.group("tier")] = fields
    return tiers


class TestCSharpTextureOptimizerDrift(HermeticTestCase):
    def setUp(self):
        super().setUp()
        _skip_if_missing(TEXOPT_CS)

    def test_all_python_tiers_present_in_csharp(self):
        cs = _parse_csharp_tiers()
        self.assertEqual(set(cs), set(config._DEFAULT_TEXTURE_OPTIMIZER),
                         "tier set differs between TextureOptimizer.cs and config.py")

    def test_tier_values_match(self):
        cs = _parse_csharp_tiers()
        for tier, py_vals in config._DEFAULT_TEXTURE_OPTIMIZER.items():
            with self.subTest(tier=tier):
                self.assertIn(tier, cs, f"tier {tier!r} missing from TextureOptimizer.cs")
                cs_vals = cs[tier]
                for key, py_v in py_vals.items():
                    self.assertIn(key, cs_vals,
                                  f"{tier}.{key} missing from the C# fallback block")
                    self.assertAlmostEqual(
                        float(py_v), float(cs_vals[key]), places=6,
                        msg=f"{tier}.{key}: config.py={py_v} vs TextureOptimizer.cs={cs_vals[key]}")


class TestCSharpBudgetPlannerDrift(HermeticTestCase):
    def setUp(self):
        super().setUp()
        _skip_if_missing(BUDGET_CS)

    def test_budget_tier_fallbacks_match(self):
        src = BUDGET_CS.read_text(encoding="utf-8-sig")
        # Tier(<index>, <fallbackMb>) call sites
        calls = {int(i): int(mb)
                 for i, mb in re.findall(r'Tier\((\d+)\s*,\s*(\d+)\)', src)}
        self.assertTrue(calls, "no Tier(index, fallback) call sites found in BudgetPlanner.cs")
        py_tiers = config._DEFAULT_BUDGET_PLANNER["tiers_mb"]
        for idx, mb in calls.items():
            with self.subTest(index=idx):
                self.assertLess(idx, len(py_tiers))
                self.assertEqual(py_tiers[idx], mb,
                                 f"tier[{idx}]: config.py={py_tiers[idx]} vs BudgetPlanner.cs fallback={mb}")


class TestCSharpArgsContract(HermeticTestCase):
    def test_every_args_key_is_an_outfitargs_field(self):
        src = _read(PIPELINE_CS)
        fields = _public_fields(_class_body(src, "OutfitArgs"))
        make_profile(self)
        project = make_unity_project(self.tmp / "work" / "Project", scene="Assets/ExampleBase/ExampleBase.unity")
        with captured_stdout():
            path = unity_runner.write_args_file(project, outfit_name="ExampleOutfit",
                                                outfit_fbx=self.tmp / "ExampleOutfit.fbx")
        keys = set(json.loads(path.read_text(encoding="utf-8")))
        self.assertEqual(keys - fields, set(),
                         "outfit_args.json keys the C# OutfitArgs class does not declare "
                         "(JsonUtility would silently drop them)")

    def test_entry_points_menus_and_sentinel(self):
        src = _read(PIPELINE_CS)
        self.assertRegex(src, r"namespace\s+AvatarPipeline\b")
        self.assertRegex(src, r"static\s+class\s+OutfitPipeline\b")
        for method in (unity_runner.BATCH_METHOD, unity_runner.BATCH_METHOD_CLEAN):
            namespace, cls, name = method.split(".")
            self.assertEqual((namespace, cls), ("AvatarPipeline", "OutfitPipeline"))
            self.assertRegex(src, rf"public\s+static\s+void\s+{name}\s*\(\s*\)")
        self.assertIn(f'[MenuItem("{unity_runner.MENU_RUN}")]', src)
        self.assertIn(f'[MenuItem("{unity_runner.MENU_RUN} (Clean)")]', src)
        self.assertEqual(_string_consts(src).get("SENTINEL_PREFIX"), run_unity.SENTINEL)
        self.assertEqual(run_unity.DEFAULT_METHOD, unity_runner.BATCH_METHOD)

    def test_shared_paths_and_names_agree(self):
        consts = _string_consts(_read(CONFIG_CS))
        self.assertEqual(consts.get("HOME_ENV_VAR"), config.HOME_ENV)
        self.assertEqual(consts.get("HOME_DIR_NAME"), config.DEFAULT_HOME_NAME)
        self.assertEqual(consts.get("LIBRARY_DIR"), paths.ARGS_FILE_RELATIVE.parent.as_posix())
        self.assertIn(f'LIBRARY_DIR + "/{paths.ARGS_FILE_RELATIVE.name}"', CONFIG_CS.read_text(encoding="utf-8-sig"))
        self.assertEqual(consts.get("MANIFESTS_DIR"), paths.MANIFEST_DIR_RELATIVE.as_posix())
        self.assertEqual(consts.get("DEFAULT_OUTFIT_IMPORT_DIR"), profiles.DEFAULT_OUTFIT_IMPORT_DIR)
        self.assertEqual(consts.get("PHYSBONE_SNAPSHOT_SUBDIR"),
                         paths.physbone_snapshot_dir("ExampleBase").parent.name)

    def test_config_keys_read_by_unity_are_seeded(self):
        src = _read(CONFIG_CS)
        defaults = config._bundled_defaults()["unity"]
        unity_fields = _public_fields(_class_body(src, "UnitySection"))
        self.assertEqual(unity_fields - set(defaults), set(),
                         "config keys PipelineConfig.cs reads that config.py does not seed")
        tier_fields = _public_fields(_class_body(src, "TextureOptimizerTier"))
        for tier, values in defaults["texture_optimizer"].items():
            with self.subTest(tier=tier):
                self.assertEqual(tier_fields, set(values))
        budget_fields = _public_fields(_class_body(src, "BudgetPlannerSection"))
        self.assertEqual(budget_fields - set(defaults["budget_planner"]), set())


class TestCSharpToolEntryPoints(HermeticTestCase):
    def test_look_sheet_matches_capture_entry_point(self):
        src = _read(LOOK_CS)
        namespace, cls, name = look_sheet.METHOD.split(".")
        self.assertEqual((namespace, cls), ("AvatarPipeline", "AvatarLookCapture"))
        self.assertRegex(src, rf"public\s+static\s+void\s+{name}\s*\(\s*\)")
        consts = _string_consts(src)
        self.assertEqual(consts.get("LOOK_DIR_ENV_VAR"), look_sheet.LOOK_DIR_ENV)
        self.assertEqual(consts.get("SCENE_ARG"), look_sheet.SCENE_ARG)
        cmd = look_sheet.build_command("Unity.exe", Path("P"), "Assets/ExampleBase/ExampleBase.unity", Path("l.log"))
        self.assertNotIn("-nographics", cmd)  # RenderTexture capture needs graphics
        self.assertEqual(cmd[cmd.index(look_sheet.SCENE_ARG) + 1], "Assets/ExampleBase/ExampleBase.unity")

    def test_run_unity_graphics_flag(self):
        base = run_unity.build_command("Unity.exe", Path("P"), run_unity.DEFAULT_METHOD, Path("l.log"))
        self.assertIn("-nographics", base)  # default: fast wiring pass, thumbnail skipped with a warning
        with_gfx = run_unity.build_command("Unity.exe", Path("P"), run_unity.DEFAULT_METHOD, Path("l.log"),
                                           graphics=True)
        self.assertNotIn("-nographics", with_gfx)
        self.assertEqual(with_gfx[with_gfx.index("-executeMethod") + 1], run_unity.DEFAULT_METHOD)
        # Both capture tools must refuse to write blank images without a graphics device.
        for cs in (THUMB_CS, LOOK_CS):
            with self.subTest(cs=cs.name):
                self.assertIn("GraphicsDeviceType.Null", _read(cs))

    def test_physbone_snapshot_menu(self):
        src = _read(SNAPSHOT_CS)
        self.assertIn(f'[MenuItem("{unity_runner.MENU_PHYSBONE_SNAPSHOT}")]', src)


if __name__ == "__main__":
    unittest.main()
