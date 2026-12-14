# SPDX-License-Identifier: GPL-3.0-or-later
"""Clone preflight and log replay, with no editor or real copy process."""
import json
import os
from pathlib import Path
from unittest.mock import Mock, patch

from helpers import HermeticTestCase, make_profile, make_unity_project, make_unitypackage, write
from orchestrator import paths, run_unity, unity_runner


class UnityDiagnostics(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.p = make_profile(self)
        self.base = self.p.require_unity()
        self.fbx = write(self.tmp / "pair.fbx")

    def test_longest_clone_path_before_copy_and_explicit_override(self):
        dst = paths.unity_project_for("Pair", self.p)
        # Split across components for a short temp root. Nested Library is copied.
        rel = Path("Packages/Shader/Library") / ("v" * 42)
        name = "a" * (259 - len(str(dst / rel / "x.asset"))) + "x.asset"
        short = write(self.base / rel / name)
        self.assertEqual(len(str(dst / rel / name)), 259)
        write(self.base / "Library" / ("x" * 42) / ("ignore-" + name))
        self.patch("orchestrator.unity_runner._robocopy_exe", return_value="mock")
        copy = self.patch("orchestrator.unity_runner._run_robocopy", side_effect=RuntimeError("copy boundary"))
        with self.assertRaisesRegex(RuntimeError, "copy boundary"):
            unity_runner.prepare("Pair", self.fbx)
        longest = write(short.with_name("b" + name))
        with self.assertRaisesRegex(ValueError, "260.*--projects-root") as ctx:
            unity_runner.prepare("Pair", self.fbx)
        self.assertIn(str(dst / rel / longest.name), str(ctx.exception))
        self.assertIn("--allow-long-paths", str(ctx.exception))
        self.assertFalse(dst.exists())
        self.assertEqual(copy.call_count, 1)
        with self.assertRaisesRegex(RuntimeError, "copy boundary"):
            unity_runner.prepare("Pair", self.fbx, allow_long_paths=True)
        self.assertEqual(copy.call_count, 2)

    def test_generated_metadata_counts_for_fbx_and_scripts(self):
        dst = paths.unity_project_for("Pair", self.p)
        for folder, leaf in ((Path("Assets/Models"), "Pair.fbx"), (paths.EDITOR_INSTALL_RELATIVE, "Tool.cs")):
            with self.subTest(leaf=leaf):
                prefix = folder / ("x" * (256 - len(str(dst / folder / leaf)) - 1))
                rel = prefix / leaf
                self.assertEqual(len(str(dst / rel)), 256)
                with self.assertRaisesRegex(ValueError, r"261 .*\.meta\)"):
                    unity_runner._check_clone_lengths(self.base, dst, [], [rel], False)

    def test_companion_path_counted_before_clone(self):
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        rel = "Assets/" + "materials/" * 25 + "Trim.mat"
        make_unitypackage(paths.outfit_archive_dir("Pair") / "Pair.unitypackage",
                          [("a", rel, b"material", b"guid: a")])
        write(paths.outfit_metadata_path("Pair"), '{"selected_unitypackages":["Pair.unitypackage"]}')
        self.patch("orchestrator.unity_runner._run_robocopy", side_effect=AssertionError("copy started"))
        with self.assertRaisesRegex(ValueError, r"Trim.mat.meta.*--projects-root"):
            unity_runner.prepare("Pair", self.fbx)

    def test_stale_successful_log_does_not_count(self):
        project = make_unity_project(self.tmp / "Copy")
        write(project / "Logs" / run_unity.LOG_NAME, '[AVATAR_PIPELINE] DONE {}\n')
        result, lines = self.replay(None)
        self.assertFalse(result.ok)
        self.assertFalse(any(run_unity.DONE_PREFIX in line for line in lines))

    def replay(self, log, code=0):
        project = make_unity_project(self.tmp / "Copy")
        unity_runner.write_args_file(project, outfit_name="Pair", outfit_fbx=self.fbx)
        def editor(*args, **kwargs):
            if log is not None:
                write(project / "Logs" / run_unity.LOG_NAME, log)
            return Mock(returncode=code, poll=Mock(return_value=code))
        lines = []
        with patch.object(run_unity, "resolve_unity_exe_checked", return_value=Path("mock")), \
             patch.object(unity_runner, "ensure_editor_scripts_current", return_value={"actions": []}), \
             patch.object(run_unity.subprocess, "Popen", side_effect=editor):
            result = run_unity.run("Pair", project, on_line=lines.append)
        return result, lines

    def test_done_carries_failures_including_log_tail(self):
        result, lines = self.replay(
            'DirectoryNotFoundException: Could not find a part of the path "A"\n'
            'Asset import failed, "A" > Could not find a part of the path\n'
            'Assets/A.cs(1,1): warning CS1234: old\n'
            'Assets/A.cs(1,2): error CS0101: duplicate\n'
            '[AVATAR_PIPELINE] DONE {"entry":"RunFromArgs","outfit":"Pair"}\n'
            'Asset import failed, "B"\n')
        self.assertTrue(result.ok)
        self.assertEqual(result.import_failures, 2)
        self.assertEqual(result.compile_errors, 1)
        self.assertRegex(" ".join(result.warnings), "2 import failure.*1 compile error")
        sentinels = [line for line in lines if line.startswith(run_unity.DONE_PREFIX)]
        self.assertEqual(len(sentinels), 1)
        done = json.loads(sentinels[0].split(run_unity.DONE_PREFIX)[1])
        self.assertEqual(done["outfit"], "Pair")
        self.assertEqual(done["warnings"], result.warnings)
        self.assertEqual(done["import_failures"], 2)
        self.assertEqual(done["compile_errors"], 1)

    def test_invalid_done_never_reports_success(self):
        for payload in ('{', '[]', '{}', '{"outfit":"Pair"}',
                        '{"entry":"Other","outfit":"Pair"}',
                        '{"entry":"RunFromArgs","outfit":"Other"}',
                        '{"entry":"RunFromArgs","outfit":"Pair","missing_material_slots":3}'):
            with self.subTest(payload=payload):
                result, lines = self.replay(run_unity.DONE_PREFIX + " " + payload + "\n")
                self.assertFalse(result.ok)
                self.assertFalse(result.saw_done_sentinel)
                self.assertFalse(any(run_unity.DONE_PREFIX in line for line in lines))

    def test_compile_failure_without_done_still_warns(self):
        result, _ = self.replay("error CS0246: missing type\n", code=1)
        self.assertFalse(result.ok)
        self.assertIn("1 compile error", " ".join(result.warnings))

    def test_polygon_chatter_does_not_warn(self):
        result, _ = self.replay("ImportFBX Warnings: A polygon is self-intersecting\n"
                                '[AVATAR_PIPELINE] DONE {"entry":"RunFromArgs","outfit":"Pair"}\n')
        self.assertTrue(result.ok)
        self.assertEqual(result.warnings, [])
