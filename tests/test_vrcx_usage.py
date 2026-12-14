# SPDX-License-Identifier: GPL-3.0-or-later
"""vrcx_usage on a synthetic VRCX-shaped SQLite file (read-only access, ranking, id parsing).

Run:  python -m unittest tests.test_vrcx_usage -v   (from the repo root)
"""
from __future__ import annotations

import sqlite3
import unittest

from helpers import HermeticTestCase, fake_blueprint_id, run_cli

from orchestrator import vrcx_usage

A = fake_blueprint_id(10)
B = fake_blueprint_id(11)
C = fake_blueprint_id(12)


class TestVrcxUsage(HermeticTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.tmp / "VRCX.sqlite3"
        con = sqlite3.connect(self.db)
        for user in ("usr00000000000000000000000000000001", "usr00000000000000000000000000000002"):
            con.execute(f'create table "{user}_avatar_history" (avatar_id text primary key, created_at text, time integer)')
        con.execute('insert into "usr00000000000000000000000000000001_avatar_history" values (?,?,?)',
                    (A, "2026-01-05T10:00:00Z", 3_600_000))
        con.execute('insert into "usr00000000000000000000000000000001_avatar_history" values (?,?,?)',
                    (B, "2026-01-01T10:00:00Z", 900_000))
        con.execute('insert into "usr00000000000000000000000000000002_avatar_history" values (?,?,?)',
                    (A, "2026-02-01T10:00:00Z", 1_800_000))
        con.execute("create table unrelated (avatar_id text)")
        con.commit()
        con.close()

    def test_sums_every_user_table_and_ranks(self):
        usage = vrcx_usage.read_usage(self.db)
        self.assertAlmostEqual(usage[A]["hours"], 1.5)
        self.assertEqual(usage[A]["last_worn"], "2026-02-01T10:00:00Z")
        rows = vrcx_usage.rank(usage)
        self.assertEqual([r["avatar_id"] for r in rows], [A, B])

    def test_requested_ids_include_unworn_ones_last(self):
        rows = vrcx_usage.rank(vrcx_usage.read_usage(self.db), [C, B, A, C])
        self.assertEqual([r["avatar_id"] for r in rows], [A, B, C])
        self.assertEqual(rows[-1]["hours"], 0.0)
        self.assertFalse(rows[-1]["in_history"])

    def test_read_only_connection(self):
        before = self.db.read_bytes()
        vrcx_usage.read_usage(self.db)
        self.assertEqual(self.db.read_bytes(), before)

    def test_ids_from_text(self):
        text = f"MyAvatar | {A}\nnoise avtr_short\n{B},"
        self.assertEqual(vrcx_usage.ids_from_text(text), [A, B])

    def test_cli_requires_opt_in_for_ids_and_last_worn_dates(self):
        for output in ([], ["--json"]):
            args = ["--db", str(self.db), *output]
            rc, text = run_cli(vrcx_usage._main, args)
            self.assertEqual(rc, 0, text)
            self.assertNotIn(A, text)
            self.assertNotIn("2026-02-01", text)
            rc, text = run_cli(vrcx_usage._main, args + ["--show-ids"])
            self.assertEqual(rc, 0, text)
            self.assertIn(A, text)
            self.assertIn("2026-02-01", text)

    def test_missing_db(self):
        with self.assertRaises(FileNotFoundError):
            vrcx_usage.read_usage(self.tmp / "missing.sqlite3")


if __name__ == "__main__":
    unittest.main()
