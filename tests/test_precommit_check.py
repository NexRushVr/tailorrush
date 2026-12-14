# SPDX-License-Identifier: GPL-3.0-or-later
"""The pre-commit guard refuses purchased/binary files and name leaks in staged content.

Personal terms come from a temp term list in the test's pipeline home (made-up names only);
the generic id sample is built at runtime so this file passes the name scan itself.
"""
from __future__ import annotations

import contextlib
import io
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import HermeticTestCase, write

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools" / "dev"))
import name_scan  # noqa: E402
import precommit_check  # noqa: E402

LEAK_TERM = "Zorblaxoutfit"
LEAK_ID = "avtr_" + "1234abcd-0000-0000-0000-000000000001"


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestPrecommitCheck(HermeticTestCase):
    def setUp(self):
        super().setUp()
        write(self.home / name_scan.TERMS_FILE, f"# made-up personal term\nfictional outfit | {LEAK_TERM}\n")
        self.repo = self.tmp / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "core.autocrlf", "false"], check=True)

    def stage(self, name: str, data: bytes) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        subprocess.run(["git", "-C", str(self.repo), "add", "-f", "--", name], check=True)

    def problems(self) -> list[str]:
        return precommit_check.check_staged(self.repo)

    def test_clean_text_passes(self):
        self.stage("tools/example.py", b"print('hello ExampleBase')\n")
        self.stage("docs/guide.md", b"# Guide\nUse MyAvatar and ExampleOutfit.\n")
        self.assertEqual(self.problems(), [])

    def test_blocked_extension_refused_even_if_text(self):
        self.stage("assets/outfit.fbx", b"; FBX 7.4.0 project file\n")
        self.stage("Assets/Body.mat", b"%YAML 1.1\n")
        found = self.problems()
        self.assertEqual(len(found), 2)
        self.assertTrue(any("outfit.fbx" in p for p in found))
        self.assertTrue(any("Body.mat" in p for p in found))

    def test_credentials_and_sensitive_file_types_are_refused(self):
        secret = "sk-" + "example-will-be-redacted"
        self.stage(".env.local", b"VALUE=placeholder")
        self.stage("local.pem", b"placeholder")
        self.stage("docs/guide.md", secret.encode())
        found = self.problems()
        self.assertEqual(len(found), 3)
        self.assertTrue(any(".env.local" in p for p in found))
        self.assertTrue(any("local.pem" in p for p in found))
        self.assertIn("docs/guide.md:1: API key", found)
        self.assertFalse(any(secret in p for p in found))

    def test_multiple_findings_never_print_line_contents(self):
        path = "X:" + chr(92) + "Users" + chr(92) + "fictionaluser"
        token = "gh" + "p_" + "Z" * 36
        self.stage("docs/guide.md", f"{path} {token}\n".encode())
        self.assertEqual(self.problems(), [
            "docs/guide.md:1: windows user path",
            "docs/guide.md:1: GitHub token",
        ])

    def test_binary_content_refused(self):
        self.stage("tools/blob.bin", b"\x00\x01\x02binary\x00data")
        found = self.problems()
        self.assertEqual(len(found), 1)
        self.assertIn("binary", found[0])

    def test_oversized_file_refused(self):
        self.stage("docs/huge.md", b"x" * (precommit_check.MAX_BYTES + 1))
        found = self.problems()
        self.assertEqual(len(found), 1)
        self.assertIn("byte limit", found[0])

    def test_name_leaks_refused_with_line_numbers(self):
        self.stage("docs/leak.md", f"fine line\nmade by {LEAK_TERM}\nid {LEAK_ID}\n".encode())
        found = self.problems()
        self.assertEqual(len(found), 2)
        self.assertTrue(found[0].startswith("docs/leak.md:2: fictional outfit"))
        self.assertTrue(found[1].startswith("docs/leak.md:3: avatar blueprint id"))

    def test_without_a_local_list_only_generic_leaks_are_refused(self):
        (self.home / name_scan.TERMS_FILE).unlink()
        self.stage("docs/leak.md", f"made by {LEAK_TERM}\nid {LEAK_ID}\n".encode())
        found = self.problems()
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("docs/leak.md:2:"))

    def test_hook_without_a_local_list_says_generic_only_and_passes_clean_content(self):
        (self.home / name_scan.TERMS_FILE).unlink()
        self.stage("docs/guide.md", b"Use MyAvatar.\n")
        self.chdir(self.repo)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(precommit_check.main(), 0)
        self.assertIn("generic patterns only", err.getvalue())

    def test_the_scanner_itself_is_scanned(self):
        self.stage("tools/dev/name_scan.py", f"# {LEAK_TERM}\n".encode())
        self.assertEqual(len(self.problems()), 1)

    def test_broken_term_list_stops_the_hook(self):
        write(self.home / name_scan.TERMS_FILE, "fine\n(unclosed\n")
        self.stage("docs/guide.md", b"Use MyAvatar.\n")
        with self.assertRaises(name_scan.TermListError):
            self.problems()
        self.chdir(self.repo)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(precommit_check.main(), 2)
        self.assertIn(":2: invalid regex", err.getvalue())

    def test_placeholder_blueprint_id_allowed(self):
        self.stage("examples/spec.json", b'{"blueprint_id": "avtr_00000000-0000-0000-0000-000000000000"}\n')
        self.assertEqual(self.problems(), [])

    def test_checks_staged_content_not_working_tree(self):
        self.stage("docs/note.md", f"by {LEAK_TERM}\n".encode())
        (self.repo / "docs" / "note.md").write_text("cleaned up but not re-staged\n", encoding="utf-8")
        self.assertEqual(len(self.problems()), 1)

    def test_deleted_files_ignored(self):
        self.stage("docs/old.md", b"text\n")
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "rm", "-q", "docs/old.md"], check=True)
        self.assertEqual(self.problems(), [])


if __name__ == "__main__":
    unittest.main()
