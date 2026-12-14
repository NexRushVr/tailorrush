# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/dev/name_scan.py: generic patterns in the repo, personal terms in a local list.

Every personal term here is made up and written to a temp term list; samples that the
generic patterns must catch are assembled at runtime so this file passes the scan itself.

Run:  python -m unittest discover -s tests -p test_name_scan.py -v   (from the repo root)
"""
from __future__ import annotations

import io
import os
import sys
import tarfile
from unittest.mock import patch
import unittest

from helpers import HermeticTestCase, REPO_ROOT, load_module_from_path, run_cli, write

name_scan = load_module_from_path(REPO_ROOT / "tools" / "dev" / "name_scan.py", "avp_name_scan")

TERMS = """\
# made-up personal terms
fictional outfit | Zorblaxoutfit
fictional avatar | \\bQuuxavatar\\b

   # indented comment
fictional vendor | (?-i:FrobVendor)
plughkit
"""

DRIVE = "C:"
SEP = "\\"


def user_path(name: str) -> str:
    return DRIVE + SEP + "Users" + SEP + name + SEP + "Desktop"


class NameScanCase(HermeticTestCase):
    def write_terms(self, text: str = TERMS):
        return write(self.home / name_scan.TERMS_FILE, text)

    def flagged(self, text: str) -> list[str]:
        return [label for _n, label in name_scan.scan_text(text)]


class TestReleaseCache(NameScanCase):
    def test_standalone_export_catches_cache_directory_and_bytecode(self):
        root = self.tmp / "export"
        write(root / "tools" / "__pycache__" / "module.cpython-311.pyc", data=b"\0cache")
        write(root / "other.PYO", data=b"\0cache")
        self.assertEqual(name_scan.scan([root], []), 2)

    @unittest.skipUnless((REPO_ROOT / "tools/dev/export_public.py").is_file(), "private exporter")
    def test_export_rejects_caches_in_the_target_and_tracked_archive(self):
        with patch.dict(sys.modules, {"name_scan": name_scan}):
            exporter = load_module_from_path(REPO_ROOT / "tools/dev/export_public.py", "review_export")
        target = self.tmp / "target"
        write(target / "tools" / "__pycache__" / "one.pyc", data=b"\0cache")
        with self.assertRaisesRegex(exporter.ExportError, "cache"):
            list(exporter.replacement_entries(target))
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as archive:
            item = tarfile.TarInfo("tools/__pycache__/module.pyc")
            archive.addfile(item, io.BytesIO())
        data.seek(0)
        with tarfile.open(fileobj=data) as archive:
            with self.assertRaisesRegex(exporter.ExportError, "Unsupported archive entry"):
                list(exporter.archive_members(archive))


class TestLocalTerms(NameScanCase):
    def test_default_location_is_the_pipeline_home(self):
        self.assertEqual(name_scan.terms_path(), self.home / name_scan.TERMS_FILE)

    def test_local_terms_are_caught_with_their_labels(self):
        self.write_terms()
        self.assertEqual(self.flagged("the zorblaxoutfit toggle"), ["fictional outfit"])
        self.assertEqual(self.flagged("MyAvatar and Quuxavatar side by side"), ["fictional avatar"])
        self.assertEqual(self.flagged("bought from FrobVendor"), ["fictional vendor"])
        self.assertEqual(self.flagged("a Plughkit add-on"), [name_scan.LOCAL_LABEL])

    def test_terms_are_case_insensitive_unless_scoped(self):
        self.write_terms()
        self.assertTrue(self.flagged("QUUXAVATAR"))
        self.assertFalse(self.flagged("bought from frobvendor"))

    def test_word_boundaries_in_terms_are_respected(self):
        self.write_terms()
        self.assertFalse(self.flagged("Quuxavatars plural is not the term"))

    def test_without_a_local_list_personal_terms_pass(self):
        self.assertEqual(self.flagged("Zorblaxoutfit by FrobVendor"), [])
        patterns, used = name_scan.active_patterns()
        self.assertIsNone(used)
        self.assertEqual(len(patterns), len(name_scan.GENERIC_PATTERNS))

    def test_comments_and_blank_lines_are_ignored(self):
        patterns = name_scan.parse_terms("# Zorblaxoutfit\n\n   \n  # also a comment\nplughkit\n")
        self.assertEqual(len(patterns), 1)
        self.assertEqual(patterns[0][0], name_scan.LOCAL_LABEL)
        self.write_terms("# Zorblaxoutfit\n\nplughkit\n")
        self.assertEqual(self.flagged("# Zorblaxoutfit"), [])

    def test_bare_alternation_is_one_term_not_a_label(self):
        patterns = name_scan.parse_terms("zorblax|quux\n")
        self.assertEqual(len(patterns), 1)
        self.assertEqual(patterns[0][0], name_scan.LOCAL_LABEL)
        self.assertTrue(patterns[0][1].search("a Quux thing"))

    def test_invalid_regex_fails_with_the_line_number(self):
        with self.assertRaises(name_scan.TermListError) as ctx:
            name_scan.parse_terms("plughkit\nbroken | (unclosed\n", "terms.txt")
        self.assertEqual(len(ctx.exception.problems), 1)
        self.assertIn("terms.txt:2", ctx.exception.problems[0])

    def test_terms_that_match_empty_text_are_refused(self):
        for bad in ("x?", "a|", "label | .*"):
            with self.subTest(term=bad), self.assertRaises(name_scan.TermListError):
                name_scan.parse_terms(bad + "\n")

    def test_bom_from_a_powershell_written_list_is_ignored(self):
        write(self.home / name_scan.TERMS_FILE, data="﻿Zorblaxoutfit\n".encode("utf-8"))
        self.assertTrue(self.flagged("Zorblaxoutfit"))

    def test_env_override_wins_over_the_home(self):
        self.write_terms("plughkit\n")
        other = write(self.tmp / "elsewhere" / "terms.txt", "Zorblaxoutfit\n")
        os.environ[name_scan.TERMS_ENV] = str(other)
        self.assertEqual(name_scan.terms_path(), other)
        self.assertTrue(self.flagged("Zorblaxoutfit"))
        self.assertFalse(self.flagged("plughkit"))

    def test_env_override_naming_a_missing_file_fails(self):
        os.environ[name_scan.TERMS_ENV] = str(self.tmp / "missing.txt")
        with self.assertRaises(name_scan.TermListError):
            name_scan.active_patterns()


class TestGenericPatterns(NameScanCase):
    def test_generic_leaks_are_caught_without_a_local_list(self):
        samples = {
            "windows user path": user_path("someone"),
            "claude scratchpad path": "AppData" + SEP + "Local" + SEP + "Temp" + SEP + "claude" + SEP + "x",
            "avatar blueprint id": "avtr_" + "1234abcd-0000-4000-8000-000000000001",
            "world id": "wrld_" + "1234abcd-0000-4000-8000-000000000001",
            "user id": "usr_" + "1234abcd-0000-4000-8000-000000000001",
            "VRChat file id": "file_" + "1234abcd-0000-4000-8000-000000000001",
            "GitHub token": "gh" + "p_" + "a" * 36,
            "API key": "sk-" + "ant-" + "b" * 20,
            "Google API key": "AI" + "za" + "Q" * 35,
            "JWT": "ey" + "Jheader." + "payload.signature",
            "VRChat two-factor cookie": "twoFactor" + "Auth=" + "A" * 20,
            "credential assignment": "PASS" + "WORD=" + "synth-only-238f",
            "AWS access key": "AK" + "IA" + "B" * 16,
            "private key header": "-----BEGIN " + "RSA PRIVATE KEY-----",
            "Slack token": "xox" + "b-" + "abc123" * 3,
            "webhook URL": "https://discord.com/" + "api/webhooks/" + "123/" + "example",
            "VRChat auth cookie": "auth" + "cookie_" + "a" * 12,
        }
        for label, text in samples.items():
            with self.subTest(label=label):
                self.assertEqual(self.flagged(text), [label])

    def test_signed_urls(self):
        for param in ("X-Amz-" + "Signature", "X-Goog-" + "Signature", "s" + "ig"):
            url = "https://example.com/object?" + param + "=" + "1" * 32
            self.assertEqual(self.flagged(url), ["signed URL"])

    def test_placeholders_pass(self):
        for text in (
            "avtr_00000000-0000-0000-0000-000000000000",
            "wrld_00000000-0000-0000-0000-000000000000",
            "usr_00000000-0000-0000-0000-000000000000",
            user_path("<you>"), user_path("%USERNAME%"), user_path("$env:USERNAME"),
            user_path("{user}"), user_path("you"), user_path("name"),
            "ExampleBase, MyAvatar, ExampleOutfit, VendorA",
            "PASSWORD=placeholder", "API_TOKEN=your_token_here",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.flagged(text), [])

    def test_allowed_substrings_are_removed_before_matching(self):
        self.write_terms()
        self.patch_object(name_scan, "ALLOWED_SUBSTRINGS", ["github.com/Quuxavatar/example-repo"])
        self.assertEqual(self.flagged("see github.com/Quuxavatar/example-repo for the source"), [])
        self.assertEqual(self.flagged("see github.com/Quuxavatar/example-repo, made by Quuxavatar"),
                         ["fictional avatar"])

    def test_the_repo_allowed_substrings_pass_the_generic_patterns(self):
        for allowed in name_scan.ALLOWED_SUBSTRINGS:
            with self.subTest(allowed=allowed):
                self.assertEqual(self.flagged(allowed), [])


class TestCli(NameScanCase):
    def tree(self, text: str):
        root = self.tmp / "tree"
        write(root / "docs" / "guide.md", text)
        return root

    def test_clean_tree_without_a_list_says_generic_only(self):
        rc, out = run_cli(name_scan.main, [str(self.tree("Use MyAvatar.\n"))])
        self.assertEqual(rc, 0, out)
        self.assertIn("generic patterns only", out)
        self.assertIn("name_scan: clean", out)

    def test_local_term_finding_exits_1(self):
        self.write_terms()
        rc, out = run_cli(name_scan.main, [str(self.tree("fine\nthe Zorblaxoutfit toggle\n"))])
        self.assertEqual(rc, 1, out)
        self.assertIn("guide.md:2: fictional outfit", out)
        self.assertNotIn("generic patterns only", out)

    def test_scans_names_and_extensionless_contents(self):
        self.write_terms()
        tree = self.tree("Use MyAvatar.\n")
        write(tree / "Quuxavatar" / "guide.md", "plain")
        write(tree / "Zorblaxoutfit.bin", data=b"\0")
        write(tree / ".hidden", "Zorblaxoutfit")
        rc, out = run_cli(name_scan.main, [str(tree)])
        self.assertEqual(rc, 1, out)
        self.assertIn("[redacted path]: name: fictional avatar", out)
        self.assertIn("[redacted path]: name: fictional outfit", out)
        self.assertIn(".hidden:1: fictional outfit", out)

    def test_multiple_findings_never_print_line_contents(self):
        path = user_path("fictionaluser")
        token = "gh" + "p_" + "Z" * 36
        rc, out = run_cli(name_scan.main, [str(self.tree(f"{path} {token}\n"))])
        self.assertEqual(rc, 1, out)
        self.assertIn("guide.md:1: windows user path", out)
        self.assertIn("guide.md:1: GitHub token", out)
        self.assertNotIn("fictionaluser", out)
        self.assertNotIn(token, out)

    def test_broken_list_exits_2_before_scanning(self):
        self.write_terms("plughkit\n[unclosed\n")
        rc, out = run_cli(name_scan.main, [str(self.tree("plughkit\n"))])
        self.assertEqual(rc, 2, out)
        self.assertIn(":2: invalid regex", out)
        self.assertNotIn("finding", out)


if __name__ == "__main__":
    unittest.main()
