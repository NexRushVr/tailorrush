# SPDX-License-Identifier: GPL-3.0-or-later
"""The shipped examples must stay loadable and in sync with the code: the
example config equals the bundled defaults, the example profile follows the
schema, and the example vendor file parses.

Run:  python -m unittest tests.test_examples -v   (from the repo root)
"""
from __future__ import annotations

import json
import unittest

from helpers import HermeticTestCase, REPO_ROOT, write

from orchestrator import config, profiles, prep, vendor_lib

EXAMPLES = REPO_ROOT / "examples"


class TestExamples(HermeticTestCase):
    def test_example_config_matches_bundled_defaults(self):
        data = json.loads((EXAMPLES / "config" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(data, config._bundled_defaults(),
                         "examples/config/config.json drifted from orchestrator/config.py defaults; "
                         "regenerate it from config._bundled_defaults()")

    def test_example_profile_follows_schema(self):
        data = json.loads((EXAMPLES / "profiles" / "ExampleBase.json").read_text(encoding="utf-8"))
        profile = profiles.Profile.from_dict(data)
        self.assertEqual(profile.to_dict(), data)
        self.assertEqual(profile.avatar_name("ExampleOutfit"), "ExampleBaseExampleOutfit")

    def test_example_vendor_parses_and_strips_tokens(self):
        text = (EXAMPLES / "vendors" / "VendorA.json").read_text(encoding="utf-8")
        vendor = vendor_lib.Vendor.from_dict(json.loads(text))
        self.assertEqual(vendor.name, "VendorA")
        self.assertIn("BASE_A", vendor.base_tokens)
        write(self.home / "vendors" / "VendorA.json", text)
        self.assertEqual(vendor_lib.match("ExampleOutfit by Vendor_A.zip").name, "VendorA")
        self.assertEqual(prep.derive_outfit_name("ExampleOutfit BASE_A Mesh.fbx")[0], "ExampleOutfit")


if __name__ == "__main__":
    unittest.main()
