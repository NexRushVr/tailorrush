# SPDX-License-Identifier: GPL-3.0-or-later
"""Upload ledger: records live in <home>/uploads.jsonl, blueprint restores are
scoped by profile, and reconcile discovers clone projects through the
profile's naming template.

Run:  python -m unittest tests.test_state -v   (from the repo root)
"""
from __future__ import annotations

import json
import unittest

from helpers import (HermeticTestCase, fake_blueprint_id, make_profile, make_unity_project,
                     run_cli, write, scene_text)

from orchestrator import state


class TestLedger(HermeticTestCase):
    def test_ledger_lives_in_home(self):
        state.append(state.Record(run_id="r1", outfit="ExampleOutfit", stage="started"))
        log = self.home / "uploads.jsonl"
        self.assertTrue(log.is_file())
        rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["outfit"], "ExampleOutfit")
        self.assertTrue(rec["ts"])
        self.assertIn("profile", rec)
        for gen_field in ("gen_prompt", "gen_backend", "gen_glb"):
            self.assertNotIn(gen_field, rec)

    def test_blueprint_lookup_scoped_by_profile(self):
        a, b, c = fake_blueprint_id(1), fake_blueprint_id(2), fake_blueprint_id(3)
        state.append(state.Record(run_id="1", outfit="ExampleOutfit", stage="upload_done",
                                  profile="ExampleBase", blueprint_id=a))
        state.append(state.Record(run_id="2", outfit="ExampleOutfit", stage="upload_done",
                                  profile="SecondBase", blueprint_id=b))
        state.append(state.Record(run_id="3", outfit="ExampleOutfit", stage="unity_wired",
                                  profile="ExampleBase"))
        self.assertEqual(state.last_blueprint_id("ExampleOutfit", "ExampleBase"), a)
        self.assertEqual(state.last_blueprint_id("ExampleOutfit", "SecondBase"), b)
        self.assertIsNone(state.last_blueprint_id("ExampleOutfit", "ThirdBase"))
        self.assertEqual(state.last_blueprint_id("ExampleOutfit"), b)  # unscoped: latest overall
        state.append(state.Record(run_id="4", outfit="ExampleOutfit", stage="upload_done",
                                  profile="ExampleBase", blueprint_id=c))
        self.assertEqual(state.last_blueprint_id("ExampleOutfit", "ExampleBase"), c)
        self.assertEqual(state.last_for("ExampleOutfit", "ExampleBase")["run_id"], "4")

    def test_pending_resumable_and_count(self):
        state.append(state.Record(run_id="1", outfit="Done", stage="upload_done", profile="P",
                                  upload_ok=True))
        state.append(state.Record(run_id="2", outfit="Halfway", stage="blender_done", profile="P"))
        state.append(state.Record(run_id="3", outfit="Broken", stage="failed", profile="P"))
        state.append(state.Record(run_id="4", outfit="Halfway", stage="blender_done", profile="Q"))
        pending = {(r["profile"], r["outfit"]) for r in state.pending_resumable()}
        self.assertEqual(pending, {("P", "Halfway"), ("Q", "Halfway")})
        self.assertEqual(state.count_uploads(), 1)

    def test_corrupt_lines_are_skipped(self):
        write(self.home / "uploads.jsonl", '{"outfit": "A", "stage": "started"}\nnot json\n[1,2]\n')
        self.assertEqual(state.last_for("A")["stage"], "started")

    def test_run_timer_stamps_profile(self):
        with state.RunTimer("ExampleOutfit", profile="ExampleBase",
                            avatar_name="ExampleBaseExampleOutfit") as t:
            t.record(stage="prep_done")
        rec = state.last_for("ExampleOutfit")
        self.assertEqual(rec["profile"], "ExampleBase")
        self.assertEqual(rec["avatar_name"], "ExampleBaseExampleOutfit")
        self.assertIsNotNone(rec["duration_s"])


class TestReconcile(HermeticTestCase):
    def _clone(self, profile, folder: str, blueprint: str | None) -> None:
        project = profile.unity_projects_root / folder
        if blueprint is None:  # a project without the profile's scene
            make_unity_project(project, scene="Assets/Other.unity")
        else:
            make_unity_project(project, scene=profile.unity_main_scene, blueprint_id=blueprint)

    def test_discovers_clones_by_template_and_backfills(self):
        profile = make_profile(self)
        base_id, own_id = fake_blueprint_id(10), fake_blueprint_id(11)
        write(profile.unity_base_project / profile.unity_main_scene, scene_text(base_id))
        self._clone(profile, "ExampleBaseDress", own_id)
        self._clone(profile, "ExampleBaseSkirt", "")
        self._clone(profile, "ExampleBaseHat", base_id)
        self._clone(profile, "ExampleBaseNoScene", None)
        self._clone(profile, "UnrelatedProject", fake_blueprint_id(12))

        scan = state.scan_clone_blueprints(profile)
        self.assertEqual(scan["base_id"], base_id)
        verdicts = {c["outfit"]: c["verdict"] for c in scan["clones"]}
        self.assertEqual(verdicts, {"Dress": "candidate", "Skirt": "no_id", "Hat": "stale_base_id"})

        dry = state.reconcile(write=False, profile=profile)
        self.assertEqual([(r["outfit"], r["blueprint_id"]) for r in dry], [("Dress", own_id)])
        self.assertFalse((self.home / "uploads.jsonl").exists())

        with self.assertRaises(ValueError):
            state.reconcile(write=True, profile=profile)
        with self.assertRaises(ValueError):
            state.reconcile(write=True, profile=profile, confirmed={"Dress": base_id})
        wrote = state.reconcile(write=True, profile=profile, confirmed={"Dress": own_id})
        self.assertEqual(len(wrote), 1)
        self.assertEqual(state.last_blueprint_id("Dress", profile.name), own_id)
        self.assertEqual(state.last_for("Dress")["avatar_name"], "ExampleBaseDress")
        self.assertEqual(state.reconcile(write=True, profile=profile, confirmed={"Dress": own_id}), [])  # idempotent

    def test_suffix_template(self):
        profile = make_profile(self, outfit_naming_template="{outfit}-{name}")
        own_id = fake_blueprint_id(20)
        self._clone(profile, "Dress-ExampleBase", own_id)
        self._clone(profile, "ExampleBaseDress", fake_blueprint_id(21))
        scan = state.scan_clone_blueprints(profile)
        self.assertEqual([(c["outfit"], c["blueprint_id"]) for c in scan["clones"]], [("Dress", own_id)])

    def test_missing_projects_root(self):
        profile = make_profile(self, unity_projects_root=(self.tmp / "nowhere").as_posix())
        self.assertEqual(state.scan_clone_blueprints(profile)["clones"], [])


class TestStateCli(HermeticTestCase):
    def test_append_status_and_exit_codes(self):
        make_profile(self)
        bid = fake_blueprint_id(30)
        rc, out = run_cli(state._main, ["append", "ExampleOutfit", "upload_done", "--blueprint-id", bid,
                                        "--note", "uploaded by hand"])
        self.assertEqual(rc, 0, out)
        rec = state.last_for("ExampleOutfit")
        self.assertEqual(rec["profile"], "ExampleBase")
        self.assertEqual(rec["avatar_name"], "ExampleBaseExampleOutfit")
        self.assertIs(rec["upload_ok"], True)
        self.assertEqual(rec["warnings"], ["uploaded by hand"])

        rc, _ = run_cli(state._main, ["append", "ExampleOutfit", "upload_done", "--blueprint-id", "nope"])
        self.assertEqual(rc, 2)
        rc, _ = run_cli(state._main, ["append", "ExampleOutfit", "not_a_stage"])
        self.assertEqual(rc, 2)

        rc, out = run_cli(state._main, ["status"])
        self.assertEqual(rc, 0)
        self.assertIn("ExampleOutfit", out)
        self.assertIn("1 uploads logged", out)

    def test_reconcile_without_profile_fails_cleanly(self):
        rc, out = run_cli(state._main, ["reconcile"])
        self.assertEqual(rc, 1)
        self.assertIn("profiles init", out)


if __name__ == "__main__":
    unittest.main()
