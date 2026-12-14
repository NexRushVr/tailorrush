# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for the Blender launch path (no Blender required - sentinels are
emitted by tiny ``python -c`` subprocesses).

Covers orchestrator.blender_launch (sentinel parsing, exe resolution),
run_blender's command line (profile mesh names forwarded after ``--``) and
blender_runner's MCP payload - plus contract checks against the real
tools/blender scripts: every flag run_blender passes is declared by the CLI,
and the MCP payload's keywords bind to run_pipeline's signature. Those skip
while the scripts are not in the repo and FAIL on drift.

Run:  python -m unittest tests.test_blender_launch -v   (from the repo root)
"""
from __future__ import annotations

import ast
import inspect
import io
import os
import sys
import unittest
from pathlib import Path

import helpers
from helpers import HermeticTestCase, REPO_ROOT, make_profile, write

from orchestrator import blender_launch, blender_runner, paths, profiles, run_blender

BLENDER_DIR = REPO_ROOT / "tools" / "blender"
CLI_PATH = BLENDER_DIR / "outfit_pipeline_cli.py"
PIPELINE_PATH = BLENDER_DIR / "outfit_pipeline.py"


def _declared_flags(script: Path) -> tuple[set[str], set[str]]:
    """(--flags, required --flags) declared via add_argument in a script."""
    flags: set[str] = set()
    required: set[str] = set()
    for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument"):
            continue
        names = {a.value for a in node.args
                 if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("--")}
        flags |= names
        if any(k.arg == "required" and isinstance(k.value, ast.Constant) and k.value.value is True
               for k in node.keywords):
            required |= names
    return flags, required


def _py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


class TestLaunch(HermeticTestCase):
    def test_sentinel_prefixes(self):
        self.assertEqual(blender_launch.DONE_PREFIX, "[AVATAR_PIPELINE] DONE ")
        self.assertEqual(blender_launch.ERROR_PREFIX, "[AVATAR_PIPELINE] ERROR:")

    def test_done_sentinel_parsed(self):
        res = blender_launch.launch(
            _py("print('[AVATAR_PIPELINE] DONE {\"ok\": 1}')"))
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.pipeline_result, {"ok": 1})
        self.assertIsNone(res.error)

    def test_error_sentinel_parsed(self):
        res = blender_launch.launch(
            _py("print('[AVATAR_PIPELINE] ERROR: it broke')"))
        self.assertEqual(res.error, "it broke")
        self.assertIsNone(res.pipeline_result)

    def test_invalid_done_json_reported(self):
        res = blender_launch.launch(
            _py("print('[AVATAR_PIPELINE] DONE {not json')"))
        self.assertIsNone(res.pipeline_result)
        self.assertIn("invalid JSON", res.error)

    def test_returncode_per_call_not_shared(self):
        # Returncodes must be per-call values, never shared state across callers.
        fail = blender_launch.launch(_py("raise SystemExit(3)"))
        ok = blender_launch.launch(_py("print('fine')"))
        self.assertEqual(fail.returncode, 3)
        self.assertEqual(ok.returncode, 0)

    def test_custom_prefixes(self):
        res = blender_launch.launch(
            _py("print('[OTHER] ERROR: no shape')"),
            done_prefix=None, error_prefix="[OTHER] ERROR:")
        self.assertEqual(res.error, "no shape")
        self.assertIsNone(res.pipeline_result)

    def test_on_line_receives_all_lines(self):
        seen: list[str] = []
        blender_launch.launch(
            _py("print('a'); print('b')"), on_line=seen.append)
        self.assertEqual(seen, ["a", "b"])


class TestBlenderExeResolution(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.install_root = self.tmp / "ProgramFiles" / "Blender Foundation"
        self.patch("orchestrator.profiles._blender_install_roots", return_value=[self.install_root])

    def _install(self, version: str) -> Path:
        return write(self.install_root / f"Blender {version}" / "blender.exe", data=b"")

    def test_autodetect_picks_newest_version(self):
        self._install("4.5")
        self._install("4.10")  # numeric compare: 4.10 > 4.5, but still < 5.0
        newest = self._install("5.0")
        self.assertEqual(profiles.resolve_blender_exe(None), newest)

    def test_env_beats_profile_beats_autodetect(self):
        auto = self._install("5.0")
        pinned = write(self.tmp / "pinned" / "blender.exe", data=b"")
        env_exe = write(self.tmp / "env" / "blender.exe", data=b"")
        profile = make_profile(self, blender_exe=pinned.as_posix())
        self.assertEqual(profiles.resolve_blender_exe(profile), pinned)
        os.environ[profiles.BLENDER_EXE_ENV] = str(env_exe)
        self.assertEqual(profiles.resolve_blender_exe(profile), env_exe)
        del os.environ[profiles.BLENDER_EXE_ENV]
        bare = make_profile(self, name="Other", activate=False)
        self.assertEqual(profiles.resolve_blender_exe(bare), auto)

    def test_checked_resolution_errors_are_actionable(self):
        with self.assertRaises(FileNotFoundError) as ctx:
            blender_launch.resolve_blender_exe_checked(None)
        self.assertIn(profiles.BLENDER_EXE_ENV, str(ctx.exception))
        os.environ[profiles.BLENDER_EXE_ENV] = str(self.tmp / "missing" / "blender.exe")
        with self.assertRaises(FileNotFoundError) as ctx:
            blender_launch.resolve_blender_exe_checked(None)
        self.assertIn("does not exist", str(ctx.exception))


class TestRunBlenderCommand(HermeticTestCase):
    def test_profile_names_forwarded_after_separator(self):
        profile = make_profile(self, blender_body_mesh="BodyMesh", blender_armature="Rig",
                               blender_face_mesh="Head")
        exe = write(self.tmp / "blender.exe", data=b"")
        cmd = run_blender.build_command("ExampleOutfit", self.tmp / "ExampleOutfit.fbx",
                                        style="tight", profile=profile, blender_exe=exe)
        self.assertEqual(cmd[0], str(exe))
        self.assertEqual(cmd[1:3], ["--background", str(profile.blender_base_blend)])
        self.assertEqual(cmd[3:5], ["--python", str(paths.BLENDER_SCRIPTS / "outfit_pipeline_cli.py")])
        self.assertNotIn("--no-orient-rotation", cmd)
        after = cmd[cmd.index("--") + 1:]
        pairs = dict(zip(after[0::2], after[1::2]))
        self.assertEqual(pairs["--body-mesh"], "BodyMesh")
        self.assertEqual(pairs["--armature"], "Rig")
        self.assertEqual(pairs["--face-mesh"], "Head")
        self.assertEqual(pairs["--style"], "tight")
        self.assertEqual(pairs["--outfit-name"], "ExampleOutfit")
        # outputs land beside the base .blend by default, named by the template
        self.assertEqual(Path(pairs["--out-fbx"]),
                         profile.blender_base_dir / "ExampleBaseExampleOutfit.fbx")
        self.assertEqual(Path(pairs["--out-blend"]),
                         profile.blender_base_dir / "ExampleBaseExampleOutfit.blend")

    def test_cli_disables_previews_and_preserves_blender_error(self):
        exe = write(self.tmp / "blender.exe", data=b"")
        make_profile(self, blender_exe=exe.as_posix())
        fbx = write(self.tmp / "ExampleOutfit.fbx", data=b"")
        launch = self.patch("orchestrator.blender_launch.launch",
                            return_value=blender_launch.LaunchResult(2, None, "automatic fit rejected"))
        self.patch_object(sys, "argv", ["run.py", "ExampleOutfit", str(fbx), "--no-previews"])
        output = io.StringIO()
        self.patch_object(sys, "stdout", output)
        self.assertEqual(run_blender._main(), 1)
        self.assertEqual(launch.call_args.args[0][-1], "--no-previews")
        self.assertIn("automatic fit rejected", output.getvalue())

    def test_cli_forwards_no_orient_rotation_after_separator(self):
        exe = write(self.tmp / "blender.exe", data=b"")
        make_profile(self, blender_exe=exe.as_posix())
        fbx = write(self.tmp / "ExampleOutfit.fbx", data=b"")
        def verified(cmd, **kwargs):
            write(Path(cmd[cmd.index("--out-fbx") + 1]), "verified")
            return blender_launch.LaunchResult(0, {"export_verified": True}, None)
        launch = self.patch("orchestrator.blender_launch.launch", side_effect=verified)
        self.patch_object(sys, "argv", ["run.py run_blender", "ExampleOutfit", str(fbx),
                                       "--no-orient-rotation"])
        self.patch_object(sys, "stdout", io.StringIO())

        self.assertEqual(run_blender._main(), 0)
        launch.assert_called_once()
        cmd = launch.call_args.args[0]
        self.assertEqual(cmd.count("--no-orient-rotation"), 1)
        self.assertGreater(cmd.index("--no-orient-rotation"), cmd.index("--"))

    def test_output_dir_override(self):
        out = self.tmp / "renders-out"
        profile = make_profile(self, blender_output_dir=out.as_posix())
        exe = write(self.tmp / "blender.exe", data=b"")
        cmd = run_blender.build_command("ExampleOutfit", "x.fbx", profile=profile, blender_exe=exe)
        self.assertIn(str(out / "ExampleBaseExampleOutfit.fbx"), cmd)

    def test_empty_names_fall_back_to_documented_defaults(self):
        profile = make_profile(self, blender_body_mesh="", blender_armature="", blender_face_mesh="")
        exe = write(self.tmp / "blender.exe", data=b"")
        cmd = run_blender.build_command("ExampleOutfit", "x.fbx", profile=profile, blender_exe=exe)
        after = cmd[cmd.index("--") + 1:]
        pairs = dict(zip(after[0::2], after[1::2]))
        self.assertEqual((pairs["--body-mesh"], pairs["--armature"], pairs["--face-mesh"]),
                         ("Body", "Armature", "Face"))


class TestMcpPayload(HermeticTestCase):
    def test_payload_seeds_vendor_defaults(self):
        make_profile(self)
        blender_runner.build_payload("ExampleOutfit", self.tmp / "in.fbx")
        self.assertTrue((self.home / "vendors" / "_defaults.json").is_file())

    def test_payload_carries_profile_names_and_sentinels(self):
        profile = make_profile(self, blender_body_mesh="BodyMesh", blender_armature="Rig")
        payload = blender_runner.build_payload("ExampleOutfit", self.tmp / "in.fbx", style="loose")
        compile(payload, "<payload>", "exec")  # valid Python
        self.assertIn("body_mesh='BodyMesh'", payload)
        self.assertIn("armature='Rig'", payload)
        self.assertIn("face_mesh='Face'", payload)
        self.assertIn("style='loose'", payload)
        self.assertIn(paths.BLENDER_SCRIPTS.as_posix(), payload)
        self.assertIn("[AVATAR_PIPELINE] DONE ", payload)
        self.assertIn((profile.blender_base_dir / "ExampleBaseExampleOutfit.fbx").as_posix(), payload)

    def test_parse_output(self):
        out = "noise\n[AVATAR_PIPELINE] DONE {\"meshes\": 3}\n"
        self.assertEqual(blender_runner.parse_output(out), {"meshes": 3})
        with self.assertRaises(RuntimeError) as ctx:
            blender_runner.parse_output("[AVATAR_PIPELINE] ERROR: no body mesh 'BodyMesh'")
        self.assertIn("no body mesh", str(ctx.exception))
        with self.assertRaises(RuntimeError):
            blender_runner.parse_output("nothing here")


class TestBlenderCliContract(HermeticTestCase):
    def setUp(self):
        super().setUp()
        if not CLI_PATH.is_file():
            self.skipTest("tools/blender/outfit_pipeline_cli.py is not in the repo yet; CLI contract skipped")

    def test_run_blender_flags_are_declared_by_the_cli(self):
        profile = make_profile(self)
        exe = write(self.tmp / "blender.exe", data=b"")
        cmd = run_blender.build_command("ExampleOutfit", "x.fbx", profile=profile,
                                        blender_exe=exe, orient_rotation=False)
        passed = {a for a in cmd[cmd.index("--") + 1:] if a.startswith("--")}
        flags, required = _declared_flags(CLI_PATH)
        self.assertEqual(passed - flags, set(),
                         f"run_blender passes flags that {CLI_PATH.name} does not declare")
        self.assertEqual(required - passed, set(),
                         f"{CLI_PATH.name} requires flags that run_blender does not pass")
        for contract_flag in ("--body-mesh", "--armature", "--face-mesh"):
            self.assertIn(contract_flag, flags)


class TestMcpPayloadContract(HermeticTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not PIPELINE_PATH.is_file():
            raise unittest.SkipTest("tools/blender/outfit_pipeline.py is not in the repo yet; "
                                    "MCP payload contract skipped")
        helpers.install_blender_stubs()
        cls.op = helpers.load_module_from_path(PIPELINE_PATH, "outfit_pipeline_payload_contract")

    @classmethod
    def tearDownClass(cls):
        helpers.remove_blender_stubs()
        super().tearDownClass()

    def test_payload_keywords_bind_to_run_pipeline(self):
        make_profile(self)
        payload = blender_runner.build_payload("ExampleOutfit", self.tmp / "in.fbx")
        calls = [n for n in ast.walk(ast.parse(payload))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and n.func.attr == "run_pipeline"]
        self.assertEqual(len(calls), 1)
        kwargs = {k.arg: None for k in calls[0].keywords}
        self.assertIn("body_mesh", kwargs)
        signature = inspect.signature(self.op.run_pipeline)
        try:
            signature.bind(**kwargs)
        except TypeError as e:
            self.fail(f"MCP payload no longer matches outfit_pipeline.run_pipeline{signature}: {e}")


if __name__ == "__main__":
    unittest.main()
