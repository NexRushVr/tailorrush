# SPDX-License-Identifier: GPL-3.0-or-later
"""Public walkthrough, launch safety, and collision policy regressions."""
import json
import os
from pathlib import Path

from helpers import (HermeticTestCase, REPO_ROOT, load_module_from_path, make_profile,
                     make_unity_project, make_unitypackage, write)
import fit_help
import fit_provenance as proof
from orchestrator import help_prompt, paths, run_blender, run_unity, unity_runner

FIT = REPO_ROOT / "tools/blender/fit"
clip = load_module_from_path(FIT / "_rest_clipping.py", "check_rest")
guide = (REPO_ROOT / "docs/when-it-fails.md").read_text(encoding="utf8")
intro = (REPO_ROOT / "README.md").read_text(encoding="utf8")


class ReleaseRoute(HermeticTestCase):
    def test_01_evidence_scope(self):
        block = intro.split("At the prompts, paste")[1].split("Stuck at any stage")[0]
        self.assertIn("automatic", block.lower())
        self.assertIn("known issues", block.lower())
        self.assertIn("still need your own checks", block.lower())
        self.assertNotIn("end to end", block)

    def test_02_written_prompt_fuzz(self):
        user = "ExampleOperator"
        os.environ["USERNAME"] = user
        identity = "avtr" + "_" + "a1" * 16
        for root in ("D:\\", "\\\\Node\\", "\\\\?\\D:\\", "\\\\?\\UNC\\Node\\", "/",
                     "file:///D:/", "file://Node/", "file:///", "/ ", "file:%2F", "~/"):
            sep = "\\" if root.endswith("\\") else "/"
            for punct in (" ", " [Q] ", " (Q) ", ":'", "\"(", " é雪 ", ", "):
                path = root + sep.join(("SecretTeam" + punct + "Lab", "SecretClient", user + "_top.fbx"))
                with self.subTest(root=root, punct=punct):
                    log = write(self.tmp / "error.log",
                                f"[AVATAR_PIPELINE] ERROR: Failed:{path} {identity}_test.fbx\n")
                    report = write(self.tmp / "r.json", json.dumps(
                        [{"mesh_name": path, "inside_count": 3},
                         {"source": "/home/OtherOperator/private.blend"},
                         {"mesh_name": "OtherOperator_shirt", "inside_count": 7},
                         {"mesh_name": user + "_file_" + identity + "_trial", "inside_count": 2}]))
                    result = help_prompt.write_prompt(log=log, report=report).read_text(encoding="utf8")
                    dynamic, section = result.split("Guide section\n", 1)
                    self.assertEqual(fit_help.scrub(dynamic), dynamic)
                    self.assertEqual(section.strip(), help_prompt._section("automatic-fit"))
                    self.assertIn("inside_count=2", result)
                    for token in (user, "OtherOperator", "SecretTeam", "SecretClient", identity, "Node", "雪"):
                        self.assertNotIn(token, result, token)

    def test_cross_source_accounts(self):
        log = write(self.tmp / "new.log", "input /home/LogOwner/model\n"
                    '[AVATAR_PIPELINE] REPORT {"source":"/home/JsonOwner/file"}\n'
                    "[AVATAR_PIPELINE] ERROR: ReportOwner_top and JsonOwner_shirt\n")
        report = write(self.tmp / "audit.json", json.dumps(
            {"source": "/home/ReportOwner/file", "mesh_name": "LogOwner_top", "inside_count": 5}))
        result = help_prompt.write_prompt(log=log, report=report).read_text(encoding="utf8")
        self.assertNotRegex(result, "LogOwner|ReportOwner|JsonOwner")
        self.assertIn("inside_count=5", result)

    def test_cached_account_scope(self):
        fit_help.record("run_blender", outfit="Top", error="ReportOwner_top /home/LogOwner/model",
                        report={"source": "/home/ReportOwner/file", "mesh_name": "LogOwner_top", "inside_count": 5})
        self.assertNotRegex(json.dumps(help_prompt._records("Top")), "LogOwner|ReportOwner")

    def test_explicit_evidence_never_inherits_an_unidentified_run(self):
        fit_help.record("run_blender", outfit="Top", error="earlier failure",
                        report={"mesh_name": "OtherPurchase", "inside_count": 88})
        for name in ("", "Top"):
            for args in (dict(log=write(self.tmp / "new.log", "Blender 5.0.1")),
                         dict(report=write(self.tmp / "new.json", "{}"))):
                with self.subTest(name=name, args=args):
                    result = help_prompt.write_prompt(name, **args).read_text(encoding="utf8")
                    self.assertNotRegex(result, "OtherPurchase|earlier failure|inside_count=88")

    def test_bundled_guide_preserved(self):
        for anchor in ("setup", "automatic-fit", "staged-fit"):
            log = write(self.tmp / "error.log", fit_help.ERROR_PREFIX + "failed. See " + fit_help.GUIDE + "#" + anchor)
            prompt = help_prompt.write_prompt(log=log).read_text(encoding="utf8")
            self.assertIn(help_prompt._section(anchor), prompt)

    def test_03_exporter_optional(self):
        # Run the scanner regression in this tree, even when the exporter is absent.
        import test_name_scan
        case = test_name_scan.TestReleaseCache("test_export_rejects_caches_in_the_target_and_tracked_archive")
        outcome = case.run()
        self.assertTrue(outcome.wasSuccessful(), outcome.errors)

    def test_04_private_workspace(self):
        self.assertIn("/fit-review/", (REPO_ROOT / ".gitignore").read_text())
        self.assertIn("GetTempPath", guide)
        self.assertNotIn("Join-Path (Get-Location) 'fit-review'", guide)

    def test_04_factory_runs_do_not_reset_preferences(self):
        smoke = REPO_ROOT / "tools/dev/blender_smoke"
        for script in (FIT / "export_fbx.py", FIT / "compare_fbx_meshes.py",
                       smoke / "fit_fixture.py", smoke / "review_fit_checks.py"):
            self.assertNotIn("wm.read_factory_settings(", script.read_text(encoding="utf8"))
        for kind in ("CONFIG", "EXTENSIONS"):
            self.assertIn("BLENDER_USER_" + kind + " = [IO.Directory]::CreateDirectory", guide)
        for script in (FIT.parent / "outfit_pipeline.py", smoke.parent / "blender-smoke-test.ps1"):
            code = script.read_text(encoding="utf8")
            self.assertIn("BLENDER_USER_", code)
            self.assertIn("EXTENSIONS", code)

    def test_05_exclude_template_before_script_sync(self):
        p = make_profile(self)
        base = p.unity_base_project
        nested = make_unity_project(base / "Child")
        sync = self.patch("orchestrator.unity_runner.ensure_editor_scripts_current")
        for target in (base, nested, nested / "..", Path(str(base).swapcase()) if os.name == "nt" else base):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "base project"):
                run_unity.run("Top", target, profile=p, auto_write_args=False)
        sync.assert_not_called()

    def test_05_junctions_and_nested_project_links(self):
        p = make_profile(self)
        base = p.unity_base_project
        project = make_unity_project(self.tmp / "Other")
        sync = self.patch("orchestrator.unity_runner.ensure_editor_scripts_current")
        alias = self.tmp / "Alias"
        scripts = paths.editor_install_dir(project)
        scripts.mkdir(parents=True)
        for link in (alias, scripts / "Linked"):
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(base), str(link))
            else:
                link.symlink_to(base, target_is_directory=True)
        for target in (alias, project):
            with self.assertRaises(ValueError):
                run_unity.run("Top", target, profile=p, auto_write_args=False)
        sync.assert_not_called()
        with self.assertRaises(ValueError):
            proof.fresh_outputs([], [base / "new.fbx", alias / "new.fbx"])

    def test_effective_wiring_paths_before_sync(self):
        p = make_profile(self)
        project = make_unity_project(self.tmp / "Copy")
        path = unity_runner.write_args_file(project, outfit_name="Top", outfit_fbx=write(self.tmp / "fit.fbx"),
                                            profile=p)
        data = json.loads(path.read_text())
        resolve = self.patch("orchestrator.run_unity.resolve_unity_exe_checked", side_effect=OSError("stop"))
        sync = self.patch("orchestrator.unity_runner.ensure_editor_scripts_current")
        alias = project / "Assets/Linked"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(p.unity_base_project), str(alias))
        else:
            alias.symlink_to(p.unity_base_project, target_is_directory=True)
        os.link(p.unity_base_project / p.unity_main_scene, project / "Assets/Shared.unity")
        os.link(write(self.tmp / "original.fbx"), project / "Assets/Shared.fbx")
        for changes in [dict(scene_path="Assets/../../Base/Main.unity"),
                        dict(scene_path="Assets/Shared.unity"),
                        dict(scene_path="Assets/Linked/Main.unity"),
                        dict(unity_outfit_import_dir="Assets/Linked/Outfits"),
                        dict(unity_outfit_import_dir="Assets/../../Base"),
                        dict(unity_outfit_import_dir="Assets", avatar_name="Shared"),
                        dict(avatar_name="../../../../outside")]:
            path.write_text(json.dumps(dict(data, **changes)))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                run_unity.run("Top", project, profile=p)
        resolve.assert_not_called()
        sync.assert_not_called()

    def test_generated_wiring_target_before_installs(self):
        p = make_profile(self)
        project = make_unity_project(self.tmp / "Copy")
        dest = project / p.unity_outfit_import_dir / (p.avatar_name("Top") + ".fbx")
        dest.parent.mkdir(parents=True)
        os.link(write(self.tmp / "original.fbx"), dest)
        install = self.patch("orchestrator.unity_runner.install_editor_scripts", side_effect=OSError("stop"))
        with self.assertRaisesRegex(ValueError, "Shared"):
            unity_runner.prepare("Top", write(self.tmp / "fit.fbx"), profile=p, mode="in-place", project=project)
        install.assert_not_called()
        self.assertFalse(paths.args_file(project).exists())

    def test_06_no_alias_or_replacement(self):
        source = write(self.tmp / "source.fbx", "original")
        alias = self.tmp / "other.fbx"
        os.link(source, alias)
        for path in (alias, source, write(self.tmp / "old.fbx", "verified")):
            with self.assertRaises(ValueError):
                proof.fresh_outputs([source], [path])
        with self.assertRaises(ValueError):
            proof.fresh_outputs([], [self.tmp / "a", self.tmp / "child/../a"])
        with self.assertRaises(FileExistsError):
            proof.promote(write(self.tmp / "temp", "trial"), source)
        self.assertEqual(source.read_text(), "original")

    def sample(self, **changes):
        return dict(dict(mesh_name="Top", status="measured", total_verts=10000, inside_count=0,
                         deepest_mm=0, confirmed_deep_vertices=0, mixed_ray_votes=0,
                         triangle_intersections=0), **changes)

    def test_verdict_survives_invalid_exceptions(self):
        for option in ("accept", "overrides"):
            row = self.sample(inside_count=2000)
            with self.subTest(option=option):
                with self.assertRaisesRegex(clip.ClippingRejected, "invalid"):
                    clip.enforce([row], "fit.blend", **{option: ["Unknown=checked"]})
                self.assertEqual(row.get("verdict"), "REJECT")

    def test_unmeasured_rays_block_burial_override(self):
        row = self.sample(inside_count=2000, unmeasured_vertices=1)
        with self.assertRaisesRegex(clip.ClippingRejected, "Unmeasured"):
            clip.enforce([row], "fit.blend", overrides=["Top=checked"])
        self.assertNotIn("burial_override", row)

    def test_07_open_review_requires_reason(self):
        report = self.sample(ambiguous_vertices=7, mixed_ray_votes=7)
        with self.assertRaisesRegex(RuntimeError, "REVIEW.*render_fit_sheet"):
            clip.enforce([report], "fit.blend")
        clip.enforce([report], "fit.blend", accept=["Top=checked open neck pictures"])
        self.assertEqual(report["verdict"], "REVIEW")
        self.assertIn("pictures", report["accepted_review"])

    def test_08_split_surface_and_required_rig(self):
        for name in ("audit_rest_clipping", "pose_clip_audit"):
            src = (FIT / (name + ".py")).read_text()
            self.assertIn("C.get_armature(args)", src)
            self.assertIn("C.collision_objects(args)", src)

    def test_09_panel_and_crossing_boundaries(self):
        for n, count, verdict in [(10000, 200, "REVIEW"), (1600, 8, "REJECT"),
                                  (1601, 8, "REVIEW"), (7968, 39, "REVIEW"), (7968, 40, "REJECT")]:
            with self.subTest(n=n, count=count):
                row = self.sample(total_verts=n, inside_count=count, confirmed_deep_vertices=count,
                                  deepest_mm=20, triangle_intersections=int(count != 200))
                with self.assertRaises(RuntimeError):
                    clip.enforce([row], "fit.blend")
                self.assertEqual(row["verdict"], verdict)
                self.assertTrue(row["warn"])

    def test_10_pair_stops_before_export(self):
        section = guide.split("### Two separately bought pieces")[1].split("## Weights")[0]
        self.assertIn("Invoke-FitTool $pairGraft tighten_fit", section)
        self.assertTrue((FIT / "tighten_fit.py").is_file())
        self.assertIn("--clearance-only", section)
        self.assertIn("$restExit", section)
        self.assertNotIn("$placedPair = $pairGraft", section)

    def test_11_motion_command(self):
        self.assertNotIn("--far 0.03", guide)
        self.assertIn("Invoke-FitTool $placed harmonize_weights", guide)
        self.assertIn("Replace " + chr(96) + "--no-vendor-body", guide)

    def test_12_combined_sources(self):
        p = make_profile(self)
        dst = make_unity_project(self.tmp / "Copy")
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / 'library')
        for name in ("Top", "Bottom"):
            make_unitypackage(paths.outfit_archive_dir(name) / (name + ".unitypackage"),
                              [(name, "Assets/" + name + ".mat", b"material", None)])
            write(paths.outfit_metadata_path(name), json.dumps({"selected_unitypackages": [name + ".unitypackage"]}))
        self.patch("orchestrator.unity_runner.clone_project", return_value={
            "project": dst, "excluded_duplicates": [], "packages_backfilled": False})
        self.patch("orchestrator.unity_runner.install_editor_scripts",
                   return_value={"install_dir": dst, "copied": [], "removed": []})
        self.patch("orchestrator.unity_runner._apply_favorites_if_enabled")
        info = unity_runner.prepare("ExampleCombined", write(self.tmp / "pair.fbx"), profile=p,
                                    companion_sources=["Top", "Bottom"])
        self.assertEqual(info["extracted_companion_files"], 2)
        data = json.loads(Path(info["args_file"]).read_text())
        self.assertEqual([Path(x).stem for x in data["companion_unitypackages"]], ["Top", "Bottom"])
        self.assertIn("run_unity ExampleCombined", guide)

    def test_companion_preflight_and_rerun(self):
        p = make_profile(self)
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        fbx = write(self.tmp / "pair.fbx")
        install = self.patch("orchestrator.unity_runner.install_editor_scripts",
                             return_value={"install_dir": self.tmp, "copied": [], "removed": []})
        asset = "Assets/Materials/Black.mat"

        def package(name, material=b"black", meta=b"guid: first"):
            make_unitypackage(paths.outfit_archive_dir(name) / (name + ".unitypackage"),
                              [("a", "Assets/" + name + ".png", b"new", None),
                               ("b", asset, material, meta)])
            write(paths.outfit_metadata_path(name), json.dumps({"selected_unitypackages": [name + ".unitypackage"]}))

        def prepare(dst):
            return unity_runner.prepare("Pair", fbx, profile=p, mode="in-place", project=dst,
                                        companion_sources=["Top", "Bottom"])

        package("Top")
        for suffix in ("", ".meta"):
            for existing in (False, True):
                with self.subTest(suffix=suffix, existing=existing):
                    dst = make_unity_project(self.tmp / ("Copy" + str(existing) + suffix))
                    if existing:
                        package("Bottom")
                        write(dst / (asset + suffix), "custom")
                    else:
                        package("Bottom", **{"meta" if suffix else "material": b"different"})
                    with self.assertRaisesRegex(ValueError, "conflict.*Black.mat.*prep --companion"):
                        prepare(dst)
                    self.assertFalse((dst / "Assets/Top.png").exists())
                    self.assertFalse(paths.args_file(dst).exists())
                    if existing:
                        self.assertEqual((dst / (asset + suffix)).read_text(), "custom")
        install.assert_not_called()
        dst = make_unity_project(self.tmp / "Clone")
        package("Bottom")
        prepare(dst)
        os.utime(dst / asset, (1000000000, 1000000000))
        prepare(dst)
        self.assertEqual((dst / asset).stat().st_mtime, 1000000000)
        self.assertEqual((dst / (asset + ".meta")).read_bytes(), b"guid: first")

    def test_13_blender_only_block(self):
        block = intro.split("For a Blender-only setup")[1].split("powershell")[1].split(chr(96)*3)[0]
        for field in ("$profileName =", "--body-mesh", "--armature", "--face-mesh",
                      "profiles use", "profiles validate", "doctor"):
            self.assertIn(field, block)
        self.assertIn("INFO", intro.split("For a Blender-only setup")[1].split("###")[0])

    def test_14_preflight_invalidates_verified_marker(self):
        p = make_profile(self)
        src = write(self.tmp / "input.fbx")
        dest = paths.blender_out_fbx("Top", p)
        with proof.fit_attempt(dest):
            dest.write_bytes(b"verified")
        self.patch("orchestrator.blender_launch.resolve_blender_exe_checked", side_effect=OSError("missing"))
        with self.assertRaises(OSError):
            run_blender.run("Top", src, profile=p)
        self.assertIsNotNone(proof.reuse_problem(dest))
        self.assertEqual(dest.read_bytes(), b"verified")

    def test_14_standalone_never_discovers_by_existence(self):
        p = make_profile(self)
        project = make_unity_project(self.tmp / "Copy")
        write(paths.blender_out_fbx("Top", p))
        self.patch("orchestrator.unity_runner.ensure_editor_scripts_current")
        save = self.patch("orchestrator.unity_runner.write_args_file")
        self.patch("orchestrator.run_unity.resolve_unity_exe_checked", side_effect=OSError("stop"))
        with self.assertRaisesRegex(ValueError, "verified"):
            run_unity.run("Top", project, profile=p)
        save.assert_not_called()

    def test_explicit_root_must_match_prepared_root(self):
        p = make_profile(self)
        project = make_unity_project(self.tmp / "Other")
        resolve = self.patch("orchestrator.run_unity.resolve_unity_exe_checked", side_effect=OSError("stop"))
        for root in ("", "Original"):
            unity_runner.write_args_file(project, outfit_name="Top", outfit_fbx=write(self.tmp / "fit.fbx"),
                                         profile=p, avatar_root_name=root)
            with self.subTest(root=root), self.assertRaisesRegex(ValueError, "--avatar-root"):
                run_unity.run("Top", project, profile=p, avatar_root_name="Different")
        resolve.assert_not_called()
        with self.assertRaisesRegex(OSError, "stop"):
            run_unity.run("Top", project, profile=p, avatar_root_name="Original")

    def test_14_prepared_file_cannot_change(self):
        p = make_profile(self)
        project = make_unity_project(self.tmp / "Other")
        fbx = write(self.tmp / "staged.fbx", "verified")
        unity_runner.write_args_file(project, outfit_name="Top", outfit_fbx=fbx, profile=p)
        fbx.write_text("unverified")
        sync = self.patch("orchestrator.unity_runner.ensure_editor_scripts_current")
        self.patch("orchestrator.run_unity.resolve_unity_exe_checked", side_effect=OSError("stop"))
        with self.assertRaisesRegex(ValueError, "changed"):
            run_unity.run("Top", project, profile=p)
        sync.assert_not_called()

    def test_populated_library_rejects_changed_archive(self):
        import zipfile
        from orchestrator import prep
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        first, second = self.tmp / "first.zip", self.tmp / "second.zip"
        for path in (first, second):
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("Top.fbx", path.stem)
        prep.extract_and_locate_fbx(first, "Top")
        prep.extract_and_locate_fbx(first, "Top")
        before = paths.outfit_metadata_path("Top").read_bytes()
        with self.assertRaisesRegex(ValueError, "new outfit name"):
            prep.extract_and_locate_fbx(second, "Top")
        self.assertEqual(paths.outfit_metadata_path("Top").read_bytes(), before)
        self.assertFalse((paths.outfit_archive_dir("Top") / second.name).exists())

    def automatic_fixture(self, loose=False):
        from orchestrator import prep
        os.environ[paths.LIBRARY_ENV] = str(self.tmp / "library")
        p = make_profile(self)
        dst = make_unity_project(self.tmp / "Copy")
        src = write(self.tmp / "Top.fbx", "identical bytes")
        copy = prep.extract_and_locate_fbx(src, "Top").fbx_path
        fbx = paths.blender_out_fbx("Top", p)
        with proof.fit_attempt(fbx, source=src if loose else copy, profile=p):
            fbx.write_bytes(b"verified")
        args = unity_runner.write_args_file(dst, outfit_name="Top", outfit_fbx=fbx, profile=p)
        self.patch("orchestrator.run_unity.resolve_unity_exe_checked", side_effect=OSError("editor boundary"))
        return p, dst, fbx, args

    def test_automatic_origin_survives_output_path_change(self):
        p, dst, fbx, args = self.automatic_fixture()
        with proof.fit_attempt(fbx, launcher=True):
            pass
        p = make_profile(self, blender_output_dir=(self.tmp / "changed").as_posix())
        with self.assertRaisesRegex(ValueError, "verified"):
            run_unity.run("Top", dst, profile=p)
        self.assertEqual(json.loads(args.read_text())["export_origin"], "automatic")

    def test_loose_fbx_content_matches_prepped_copy(self):
        p, dst, fbx, args = self.automatic_fixture(loose=True)
        with self.assertRaisesRegex(OSError, "editor boundary"):
            run_unity.run("Top", dst, profile=p)
        data = json.loads(args.read_text())
        self.assertEqual(data["automatic_source_sha256"], proof._digest(self.tmp / "Top.fbx"))
        data.pop("export_origin")
        args.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "provenance"):
            run_unity.run("Top", dst, profile=p)

    def test_staged_origin_survives_output_path_change(self):
        p = make_profile(self)
        dst = make_unity_project(self.tmp / "Copy")
        fbx = write(self.tmp / "ExampleBaseTop.fbx", "staged")
        args = unity_runner.write_args_file(dst, outfit_name="Top", outfit_fbx=fbx, profile=p)
        p = make_profile(self, blender_output_dir=self.tmp.as_posix())
        self.patch("orchestrator.run_unity.resolve_unity_exe_checked", side_effect=OSError("editor boundary"))
        with self.assertRaisesRegex(OSError, "editor boundary"):
            run_unity.run("Top", dst, profile=p)
        self.assertEqual(json.loads(args.read_text())["export_origin"], "staged")

    def test_14_marker_binds_to_inputs(self):
        p = make_profile(self)
        src = write(self.tmp / "input.fbx", "start")
        dest = paths.blender_out_fbx("Top", p)
        with proof.fit_attempt(dest, source=src, profile=p):
            dest.write_bytes(b"verified")
        self.assertIsNone(proof.reuse_problem(dest, source=src, profile=p))
        self.assertIsNotNone(proof.reuse_problem(dest, source=src, profile=make_profile(self, "Other")))
        src.write_text("changed")
        self.assertIsNotNone(proof.reuse_problem(dest, source=src, profile=p))
