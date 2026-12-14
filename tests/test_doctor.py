# SPDX-License-Identifier: GPL-3.0-or-later
"""Doctor: hermetic runs (nothing installed / everything faked healthy), the
--json report shape, exit codes, and MCP detection that never leaks
commands, env values or tokens.

Run:  python -m unittest tests.test_doctor -v   (from the repo root)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import (HermeticTestCase, REPO_ROOT, UNITY_VERSION, make_profile, make_unity_project,
                     run_cli, write)

from orchestrator import doctor, paths

SECRET = "sk-" + "test-do-not-print-0000"


class _DoctorFixture(HermeticTestCase):
    """Point every machine-level lookup at empty temp folders."""

    def setUp(self):
        super().setUp()
        for var, sub in (("APPDATA", "appdata"), ("LOCALAPPDATA", "localappdata"),
                         ("ProgramFiles", "pf"), ("ProgramFiles(x86)", "pf86"),
                         ("CLAUDE_CONFIG_DIR", "claude"), ("USERPROFILE", "user"), ("HOME", "user")):
            os.environ[var] = str(self.tmp / sub)
        (self.tmp / "user").mkdir()
        self.which = self.patch("shutil.which", return_value=None)
        self.patch_object(paths, "REPO_ROOT", self.tmp / "repo")
        cwd = self.tmp / "cwd"
        cwd.mkdir()
        self.chdir(cwd)

    def report(self, *argv: str) -> tuple[int, dict]:
        rc, out = run_cli(doctor._main, ["--json", *argv])
        return rc, json.loads(out)

    def by_id(self, report: dict) -> dict[str, dict]:
        return {c["id"]: c for c in report["checks"]}


class TestNothingInstalled(_DoctorFixture):
    def test_json_shape_and_exit_code(self):
        rc, report = self.report()
        self.assertEqual(rc, 1)
        self.assertEqual(set(report), {"ok", "home", "profile", "paths", "checks", "summary"})
        self.assertIs(report["ok"], False)
        self.assertEqual(report["home"], str(self.home))
        self.assertIsNone(report["profile"])
        ids = [c["id"] for c in report["checks"]]
        self.assertEqual(sorted(ids), sorted(doctor.CHECK_IDS))
        self.assertEqual(len(ids), len(set(ids)))
        for c in report["checks"]:
            self.assertEqual(set(c), {"id", "status", "message", "hint"})
            self.assertIn(c["status"], doctor.STATUSES)
            if c["status"] != "PASS":
                self.assertTrue(c["hint"], f"{c['id']} has no fix hint")
        self.assertEqual(sum(report["summary"].values()), len(ids))

        checks = self.by_id(report)
        self.assertEqual(checks["python"]["status"], "PASS")
        self.assertEqual(checks["home"]["status"], "PASS")
        self.assertEqual(checks["profile"]["status"], "FAIL")
        self.assertIn("profiles init", checks["profile"]["hint"])
        self.assertEqual(checks["blender"]["status"], "FAIL")
        for cid in ("base_blend", "unity", "vpm_vrchat_avatars", "vpm_vrcfury",
                    "blender_addon_efit", "blender_addon_rwt"):
            self.assertEqual(checks[cid]["status"], "INFO", cid)
        for cid in ("vrc_get", "seven_zip", "git"):
            self.assertEqual(checks[cid]["status"], "WARN", cid)
        for cid in ("mcp_unity", "mcp_blender"):
            self.assertEqual(checks[cid]["status"], "INFO", cid)

    def test_blender_only_skips_all_unity_probes(self):
        profile = make_profile(self, unity_base_project="", unity_main_scene="", unity_projects_root="")
        unity = self.patch("orchestrator.doctor._check_unity")
        vpm = self.patch("orchestrator.doctor._check_vpm")
        _, report = self.report("--profile", profile.name)
        checks = self.by_id(report)
        self.assertEqual(checks["profile"]["status"], "PASS")
        self.assertEqual(sorted(checks), sorted(doctor.CHECK_IDS))
        for cid in ("unity", "vpm_vrchat_avatars", "vpm_vrcfury", "mcp_unity", "vrc_get"):
            self.assertEqual(checks[cid]["status"], "INFO")
            self.assertIn("Unity project is unset", checks[cid]["message"])
        unity.assert_not_called()
        vpm.assert_not_called()

    def test_home_write_denied_names_permissions_and_override(self):
        self.patch("pathlib.Path.write_text", side_effect=PermissionError("access denied"))
        check = doctor._check_home()
        self.assertEqual(check.status, doctor.FAIL)
        for text in ("folder permissions", "sandbox", "AVATAR_PIPELINE_HOME"):
            self.assertIn(text, check.hint)

    def test_text_output(self):
        rc, out = run_cli(doctor._main, [])
        self.assertEqual(rc, 1)
        self.assertIn("TailorRush doctor", out)
        self.assertRegex(out, r"(?m)^FAIL\s+profile\s")
        self.assertRegex(out, r"(?m)^\s+fix: ")
        self.assertRegex(out, r"\d+ PASS, \d+ WARN, \d+ FAIL, \d+ INFO")

    def test_unknown_profile_flag(self):
        rc, report = self.report("--profile", "Nope")
        self.assertEqual(rc, 1)
        self.assertIn("not found", self.by_id(report)["profile"]["message"])


class TestHealthySetup(_DoctorFixture):
    def setUp(self):
        super().setUp()
        self.profile = make_profile(self)
        blender = write(self.tmp / "blender" / "Blender 5.0" / "blender.exe", data=b"")
        os.environ["AVATAR_PIPELINE_BLENDER_EXE"] = str(blender)
        self.patch("orchestrator.doctor._run_blender_version",
                   return_value="Blender 5.0.1\n\tbuild date: 2025-01-01\n")
        unity = write(self.tmp / "Hub" / "Editor" / UNITY_VERSION / "Editor" / "Unity.exe", data=b"")
        os.environ["AVATAR_PIPELINE_UNITY_EXE"] = str(unity)

        addons = self.tmp / "appdata" / "Blender Foundation" / "Blender" / "5.0"
        write(addons / "scripts" / "addons" / "clothing_fit_tool" / "__init__.py",
              'bl_info = {\n    "name": "Elastic Clothing Fit",\n    "version": (1, 0, 6),\n}\n')
        write(addons / "extensions" / "user_default" / "weights" / "blender_manifest.toml",
              'schema_version = "1.0.0"\nid = "weights"\nname = "Robust Weight Transfer"\n')
        write(addons / "scripts" / "addons" / "__init__.py", '"name": "Robust Weight Transfer"')

        fake_bin = self.tmp / "bin"
        self.which.side_effect = lambda name: str(fake_bin / f"{name}.exe")

        write(self.tmp / "claude" / ".claude.json", json.dumps({
            "mcpServers": {
                "UnityMCP": {"type": "stdio", "command": "uvx",
                             "args": ["--from", "mcpforunityserver==1.0.0", "mcp-for-unity"],
                             "env": {"API_TOKEN": SECRET}},
            },
            "projects": {
                "D:/Work/SomeProject": {"mcpServers": {
                    "lab-bridge": {"type": "stdio", "command": "python",
                                   "args": ["bridges/blender_bridge.py", "--token", SECRET]},
                }},
            },
        }))

    def test_all_checks_pass(self):
        rc, report = self.report()
        failing = {c["id"]: c for c in report["checks"] if c["status"] != "PASS"}
        self.assertEqual(failing, {})
        self.assertEqual(rc, 0)
        self.assertIs(report["ok"], True)
        self.assertEqual(report["profile"], "ExampleBase")
        checks = self.by_id(report)
        self.assertIn("Blender 5.0.1", checks["blender"]["message"])
        self.assertIn("UnityMCP (user)", checks["mcp_unity"]["message"])
        self.assertIn("lab-bridge (project)", checks["mcp_blender"]["message"])

    def test_mcp_output_never_leaks_commands_or_secrets(self):
        for argv in (["--json"], []):
            _rc, out = run_cli(doctor._main, argv)
            self.assertNotIn(SECRET, out)
            self.assertNotIn("mcpforunityserver", out)
            self.assertNotIn("blender_bridge.py", out)

    def test_unity_version_mismatch_fails(self):
        wrong = write(self.tmp / "Hub" / "Editor" / "2022.3.6f1" / "Editor" / "Unity.exe", data=b"")
        os.environ["AVATAR_PIPELINE_UNITY_EXE"] = str(wrong)
        rc, report = self.report()
        self.assertEqual(rc, 1)
        unity = self.by_id(report)["unity"]
        self.assertEqual(unity["status"], "FAIL")
        self.assertIn(UNITY_VERSION, unity["message"])

    def test_vpm_packages(self):
        make_unity_project(self.profile.unity_base_project, scene=self.profile.unity_main_scene,
                           packages={"com.vrchat.base": "3.10.2"})
        rc, report = self.report()
        checks = self.by_id(report)
        self.assertEqual(rc, 1)
        self.assertEqual(checks["vpm_vrchat_avatars"]["status"], "FAIL")
        self.assertEqual(checks["vpm_vrcfury"]["status"], "WARN")

    def test_missing_addons_warn_with_links(self):
        base = self.tmp / "appdata" / "Blender Foundation" / "Blender" / "5.0"
        (base / "scripts" / "addons" / "clothing_fit_tool" / "__init__.py").unlink()
        (base / "extensions" / "user_default" / "weights" / "blender_manifest.toml").unlink()
        rc, report = self.report()
        checks = self.by_id(report)
        self.assertEqual(rc, 0)  # warnings only
        self.assertEqual(checks["blender_addon_efit"]["status"], "WARN")
        self.assertIn(doctor.EFIT_URL, checks["blender_addon_efit"]["hint"])
        self.assertEqual(checks["blender_addon_rwt"]["status"], "WARN")
        self.assertIn(doctor.RWT_URL, checks["blender_addon_rwt"]["hint"])

    def test_blender_version_timeout(self):
        self.patch("orchestrator.doctor._run_blender_version",
                   side_effect=subprocess.TimeoutExpired(cmd="blender", timeout=60))
        rc, report = self.report()
        checks = self.by_id(report)
        self.assertEqual(rc, 1)
        self.assertEqual(checks["blender"]["status"], "FAIL")
        self.assertIn("timed out", checks["blender"]["message"])
        self.assertEqual(checks["blender_addon_efit"]["status"], "INFO")

    def test_invalid_profile_reports_problems(self):
        self.profile.blender_base_blend.unlink()
        rc, report = self.report()
        checks = self.by_id(report)
        self.assertEqual(rc, 1)
        self.assertEqual(checks["profile"]["status"], "FAIL")
        self.assertIn("blender_base_blend", checks["profile"]["message"])
        self.assertEqual(checks["base_blend"]["status"], "FAIL")

    def test_unreadable_claude_config_warns(self):
        (self.tmp / "claude" / ".claude.json").write_text("{broken", encoding="utf-8")
        _rc, report = self.report()
        self.assertEqual(self.by_id(report)["mcp_unity"]["status"], "WARN")

    def test_two_blender_mcp_servers_warn(self):
        cfg = self.tmp / "claude" / ".claude.json"
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["mcpServers"]["blender"] = {"type": "stdio", "command": "uvx", "args": ["blender-mcp"]}
        cfg.write_text(json.dumps(data), encoding="utf-8")
        rc, report = self.report()
        check = self.by_id(report)["mcp_blender"]
        self.assertEqual(rc, 0)  # a warning, not a failure
        self.assertEqual(check["status"], "WARN")
        self.assertIn("several Blender MCP servers", check["message"])
        self.assertIn("9876", check["hint"])

    def test_same_blender_server_in_two_scopes_is_fine(self):
        cfg = self.tmp / "claude" / ".claude.json"
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["mcpServers"]["lab-bridge"] = {"type": "stdio", "command": "python", "args": ["bridge.py"]}
        cfg.write_text(json.dumps(data), encoding="utf-8")
        _rc, report = self.report()
        self.assertEqual(self.by_id(report)["mcp_blender"]["status"], "PASS")


class TestDoctorSubprocess(HermeticTestCase):
    def test_run_py_doctor_json_runs_without_installs(self):
        env = dict(os.environ)
        env.update({
            "PYTHONDONTWRITEBYTECODE": "1",
            "AVATAR_PIPELINE_HOME": str(self.home),
            "AVATAR_PIPELINE_BLENDER_EXE": str(self.tmp / "missing" / "blender.exe"),
            "AVATAR_PIPELINE_UNITY_EXE": str(self.tmp / "missing" / "Unity.exe"),
            "APPDATA": str(self.tmp / "appdata"),
            "LOCALAPPDATA": str(self.tmp / "localappdata"),
            "ProgramFiles": str(self.tmp / "pf"),
            "ProgramFiles(x86)": str(self.tmp / "pf86"),
            "CLAUDE_CONFIG_DIR": str(self.tmp / "claude"),
            "PATH": str(Path(sys.executable).parent),
        })
        cwd = self.tmp / "cwd"
        cwd.mkdir()
        proc = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "run.py"), "doctor", "--json"],
                              capture_output=True, text=True, env=env, cwd=str(cwd), timeout=120)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual({c["id"] for c in report["checks"]}, set(doctor.CHECK_IDS))
        self.assertIs(report["ok"], False)


if __name__ == "__main__":
    unittest.main()
