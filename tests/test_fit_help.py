# SPDX-License-Identifier: GPL-3.0-or-later
"""Troubleshooting links, structured prompt data and privacy regressions."""

import os
import re
import subprocess
import sys
from pathlib import Path
import unittest

import fit_help
from helpers import HermeticTestCase, REPO_ROOT, write
from orchestrator import help_prompt


class TestFitHelp(HermeticTestCase):
    def test_every_code_anchor_identifies_a_guide_section(self):
        anchors = set(fit_help.ANCHORS)
        for suffix in ("*.py", "*.cs", "*.ps1"):
            for path in (REPO_ROOT / "tools").rglob(suffix):
                source = path.read_text(encoding="utf-8-sig")
                anchors.update(re.findall(r"docs/when-it-fails\.md#([a-z-]+)", source))
                anchors.update(re.findall(r'^\s*anchor\s*=\s*"([a-z-]+)"', source, re.MULTILINE))
        for anchor in anchors:
            with self.subTest(anchor=anchor):
                self.assertTrue(help_prompt._section(anchor))
        for tool, anchor in fit_help.TOOL_ANCHORS.items():
            self.assertTrue(fit_help.error_line(tool, "sample failure").endswith("#" + anchor))

    def test_scrub_handles_home_drives_unc_posix_file_urls_and_standalone_user(self):
        user = "ExampleOperator"
        drive = "C:" + chr(92)
        home = drive + chr(92).join(("Users", user))
        os.environ["USERPROFILE"] = home
        os.environ["USERNAME"] = user
        windows = home + chr(92) + "Private Lab" + chr(92) + "copy.blend"
        unc = chr(92) * 2 + chr(92).join(("machine-01", "Share Name", "results.json"))
        data = (f'{user}: failed "{windows}", {unc}, '
                f'/home/{user}/private/fabric.fbx and file:///D:/secret/pose.png. '
                'Check tools/blender/fit/export_fbx.py and docs/when-it-fails.md#export-verdict.')
        cleaned = fit_help.scrub(data)
        for forbidden in (user, "Private Lab", "machine-01", "Share Name", "/home/", "secret", "private"):
            self.assertNotIn(forbidden, cleaned)
        self.assertIn("<path>", cleaned)
        self.assertNotIn("copy.blend", cleaned)
        self.assertEqual(fit_help.scrub(cleaned), cleaned)

    def test_probe_and_layer_fields(self):
        result = " ".join(fit_help.measurements({
            "pairs": [{"ours_pct": 1.4, "vendor_pct": 2.5, "ours_worst_mm": -3}],
            "alias_matches": [{}], "common_bones": ["a", "b"],
            "two_anchor_solve": {"uniform_scale": .8}, "inside_pct": .014}))
        for field in ("pairs=1", "ours_pct=1.4%", "vendor_pct=2.5%", "ours_worst_mm=-3",
                      "common_bones=2", "alias_matches=1", "uniform_scale=0.8", "inside_pct=1.4%"):
            self.assertIn(field, result)

    def test_cli_writes_outfit_scoped_prompt_and_keeps_the_audit_numbers(self):
        unrelated = "Other failure"
        fit_help.record("run_blender", outfit="ExampleOutfit", source="Placed",
                        error=f"automatic fit rejected at {self.tmp / 'private' / 'trial.blend'}",
                        report={"clipping_report": [{"mesh_name": "Top", "inside_count": 26,
                                                    "total_verts": 100, "triangle_intersections": 44}]},
                        blender="5.0.1")
        fit_help.record("profiles", error=unrelated)
        result = subprocess.run([sys.executable, "-B", "tools/run.py", "help-prompt", "ExampleOutfit"],
                                cwd=REPO_ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = Path(result.stdout.strip())
        self.assertEqual(output.parent, self.home / "help-prompts")
        prompt = output.read_text(encoding="utf-8")
        self.assertIn("Blender 5.0.1", prompt)
        self.assertIn("inside_count=26", prompt)
        self.assertIn("triangle_intersections=44", prompt)
        self.assertIn("## Automatic fit rejected", prompt)
        self.assertNotIn("trial.blend", prompt)
        self.assertNotIn(str(self.tmp), prompt)
        self.assertNotIn(unrelated, prompt)

    def test_utf16_log_for_an_existing_layer_failure(self):
        log = write(self.tmp / "layer.log", data=(
            "Blender 5.0.1\n"
            "[AVATAR_PIPELINE] ERROR: crossing trial failed. See docs/when-it-fails.md#layers\n"
            '[AVATAR_PIPELINE] REPORT {"triangle_intersections": 19}\n'
        ).encode("utf-16"))
        prompt = help_prompt.write_prompt(log=log).read_text(encoding="utf-8")
        self.assertIn("triangle_intersections=19", prompt)
        self.assertIn("## Layers", prompt)


if __name__ == "__main__":
    unittest.main()
