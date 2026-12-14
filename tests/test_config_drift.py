# SPDX-License-Identifier: GPL-3.0-or-later
"""Anti-drift guard: the Blender pipeline's hardcoded fallbacks must stay
identical to orchestrator.config's bundled defaults.

The hardcoded copies exist because tools/blender/outfit_pipeline.py must run
inside Blender's own Python where ``orchestrator`` may not be importable -
they can't be deduplicated, so this test fails loudly when one side is
edited alone. When the Blender script is not in the repo the Blender-side
comparisons skip; once it exists, any difference FAILS.

Run:  python -m unittest tests.test_config_drift -v   (from the repo root)
"""
from __future__ import annotations

import unittest

import helpers
from helpers import HermeticTestCase, REPO_ROOT

from orchestrator import config

PIPELINE_PATH = REPO_ROOT / "tools" / "blender" / "outfit_pipeline.py"
MISSING_REASON = ("tools/blender/outfit_pipeline.py is not in the repo yet; "
                  "Blender-side drift comparison skipped")

COLLAPSE_CEILING = 0.85  # fit_amount >= 0.90 crushes meshes; 0.85 is the ceiling


def _load_outfit_pipeline():
    helpers.install_blender_stubs()
    return helpers.load_module_from_path(PIPELINE_PATH, "outfit_pipeline_drift_test")


class TestConfigDefaultsSafety(HermeticTestCase):
    """Config-side invariants; never skipped."""

    def test_presets_below_collapse_cliff(self):
        for style, preset in config._DEFAULT_STYLE_PRESETS.items():
            with self.subTest(style=style):
                self.assertLessEqual(preset.get("fit_amount", 0.0), COLLAPSE_CEILING)

    def test_proxy_hull_off_by_default(self):
        self.assertIs(config._DEFAULT_EFIT_SETTINGS["use_proxy_hull"], False)
        for style, preset in config._DEFAULT_STYLE_PRESETS.items():
            with self.subTest(style=style):
                self.assertIsNot(preset.get("use_proxy_hull"), True)


class TestBlenderConfigDrift(HermeticTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not PIPELINE_PATH.is_file():
            raise unittest.SkipTest(MISSING_REASON)
        cls.op = _load_outfit_pipeline()

    @classmethod
    def tearDownClass(cls):
        helpers.remove_blender_stubs()
        super().tearDownClass()

    def test_efit_settings_match(self):
        self.assertEqual(self.op._HARDCODED_EFIT_SETTINGS,
                         config._DEFAULT_EFIT_SETTINGS)

    def test_style_presets_match(self):
        # A config.json preset may carry an extra fit_to_body_offset key per
        # style; everything else must exist on BOTH sides with equal values.
        self.assertEqual(set(self.op._HARDCODED_STYLE_PRESETS),
                         set(config._DEFAULT_STYLE_PRESETS))
        for style, hard in self.op._HARDCODED_STYLE_PRESETS.items():
            with self.subTest(style=style):
                default = config._DEFAULT_STYLE_PRESETS[style]
                extra = set(default) - set(hard)
                self.assertLessEqual(
                    extra, {"fit_to_body_offset"},
                    f"{style}: config-side keys {extra} missing from the "
                    "hardcoded fallback in outfit_pipeline")
                for key, value in hard.items():
                    self.assertEqual(
                        value, default.get(key),
                        f"{style}.{key} drifted between outfit_pipeline and config")

    def test_efit_passes_match(self):
        self.assertEqual(self.op._HARDCODED_EFIT_PASSES,
                         config._DEFAULT_EFIT_PASSES)

    def test_blender_presets_below_collapse_cliff(self):
        for style, preset in self.op._HARDCODED_STYLE_PRESETS.items():
            with self.subTest(style=style):
                self.assertLessEqual(preset.get("fit_amount", 0.0), COLLAPSE_CEILING)


if __name__ == "__main__":
    unittest.main()
