# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end pipeline driver - pure subprocess, no MCP, no Claude Code.

Stages:
    1. prep      - extract archive, locate FBX, organize into outfit library
    2. blender   - fit + weight transfer + export FBX (headless Blender)
    3. unity     - clone the base project (or use --project in-place), import FBX,
                   wire VRCFury, write manifest (Unity batchmode)
    4. HANDOFF   - review the build and publish it yourself in the SDK Builder

Python API::

    from orchestrator import pipeline
    result = pipeline.run("path/to/archive.zip", on_line=print)

CLI::

    python tools/run.py pipeline <archive-or-name> [--name ExampleOutfit]
        [--mode clone|in-place] [--project <existing project>] [--avatar-root MyAvatar]
        [--skip-prep] [--skip-blender] [--skip-unity] [--style auto] [--force]
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from fit_help import emit_error
from fit_provenance import reuse_problem

from . import paths
from . import prep as _prep
from . import profiles
from . import run_blender
from . import run_unity
from . import state as _state
from . import unity_runner


@dataclass
class PipelineResult:
    ok: bool
    outfit_name: str
    archive: Path | None
    fbx_path: Path | None
    out_blend: Path | None
    out_fbx: Path | None
    unity_project: Path | None
    duration_s: float
    stages_run: list[str] = field(default_factory=list)
    stages_skipped: list[str] = field(default_factory=list)
    error: str | None = None
    next_step: str = ""
    warnings: list[str] = field(default_factory=list)


def _existing_prepped_fbx(outfit_name: str) -> Path:
    """FBX of an already-prepped outfit: the one prep recorded in
    metadata.json, else the same largest-FBX pick prep makes."""
    recorded = _prep.read_metadata(outfit_name).get("primary_fbx")
    if recorded and Path(recorded).is_file():
        return Path(recorded)
    candidate = paths.outfit_extracted_dir(outfit_name)
    if not candidate.is_dir():
        raise FileNotFoundError(
            f"--skip-prep: no extracted outfit at {candidate}. Run prep first.")
    try:
        return _prep.find_fbx(candidate)
    except FileNotFoundError as e:
        raise FileNotFoundError(f"--skip-prep: {e}. Run prep first.") from e


def run(
    source: str | Path | None,
    *,
    name_override: str | None = None,
    skip_prep: bool = False,
    skip_blender: bool = False,
    skip_unity: bool = False,
    style: str = "auto",
    previews: bool = True,
    allow_burial: tuple[str, ...] = (),
    force_clone: bool = False,
    allow_long_paths: bool = False,
    material_folder: str = "",
    mode: str = unity_runner.MODE_CLONE,
    project: Path | str | None = None,
    avatar_root_name: str = "",
    on_line: Callable[[str], None] | None = None,
) -> PipelineResult:
    """Run prep -> blender -> unity for one outfit.

    Each stage is opt-out via ``skip_*`` flags so you can re-run an
    individual stage if a previous run got partway. A record is appended
    to the ledger at every stage transition for resumability.
    """

    def log(msg: str) -> None:
        if on_line:
            on_line(msg)

    profile = profiles.get_active_profile()
    log(f"--- pipeline: profile={profile.name} mode={mode} ---")
    if not skip_unity:
        # Fail on a bad --mode/--project combination before any slow stage runs.
        unity_runner.target_project(name_override or "Outfit", mode=mode,
                                    project=project, profile=profile)

    warnings = []
    overall_started = time.monotonic()
    stages_run: list[str] = []
    stages_skipped: list[str] = []

    outfit_name: str | None = name_override
    archive: Path | None = None
    fbx_path: Path | None = None
    out_blend: Path | None = None
    out_fbx: Path | None = None
    unity_project: Path | None = None

    # --- Stage: prep -------------------------------------------------------
    if skip_prep:
        if not outfit_name:
            raise ValueError("--skip-prep requires --name")
        fbx_path = _existing_prepped_fbx(outfit_name)
        stages_skipped.append("prep")
        log(f"[prep] skipped - using existing FBX {fbx_path}")
    else:
        log("[prep] starting")
        prep_result = _prep.extract_and_locate_fbx(
            source, outfit_name_override=name_override
        )
        outfit_name = prep_result.outfit_name
        archive = prep_result.archived_to or prep_result.src_archive
        fbx_path = prep_result.fbx_path
        stages_run.append("prep")
        log(f"[prep] done - outfit={outfit_name} fbx={fbx_path}")

    assert outfit_name is not None
    assert fbx_path is not None

    with _state.RunTimer(outfit_name, profile=profile.name,
                         avatar_name=profile.avatar_name(outfit_name)) as timer:
        timer.record(stage="prep_done", extracted_to=str(fbx_path.parent),
                     src_archive=str(archive) if archive else None)

        # --- Stage: blender -----------------------------------------------
        if skip_blender:
            out_blend = paths.blender_out_blend(outfit_name, profile)
            out_fbx = paths.blender_out_fbx(outfit_name, profile)
            stages_skipped.append("blender")
            log(f"[blender] skipped - checking automatic export {out_fbx}")
            error = reuse_problem(out_fbx, source=fbx_path, profile=profile)
            if error:
                timer.record(stage="failed", error=error)
                emit_error("pipeline", error, outfit=outfit_name)
                return _fail(outfit_name, error, overall_started, stages_run, stages_skipped, archive, fbx_path)
        else:
            log("[blender] starting (this typically takes 30-90s)")
            br = run_blender.run(outfit_name, fbx_path, style=style, previews=previews,
                                 allow_burial=allow_burial, on_line=on_line, profile=profile)
            if not br.ok:
                error = br.error or "Blender stage failed"
                timer.record(stage="failed", error=error, blend_out=str(br.out_blend))
                return _fail(outfit_name, error, overall_started, stages_run, stages_skipped, archive, fbx_path)
            out_blend = br.out_blend
            out_fbx = br.out_fbx
            stages_run.append("blender")
            timer.record(stage="blender_done", blend_out=str(out_blend), fbx_out=str(out_fbx))
            log(f"[blender] done in {br.duration_s}s - {out_fbx}")

        # --- Stage: unity --------------------------------------------------
        if skip_unity:
            if project:
                unity_project = Path(project)
            else:
                try:
                    unity_project = paths.unity_project_for(outfit_name, profile)
                except profiles.ProfileError:
                    pass  # Blender-only profile, with no configured clone destination.
            stages_skipped.append("unity")
            log("[unity] skipped" + (f" - would use {unity_project}" if unity_project else ""))
        else:
            log(f"[unity] preparing project ({mode})")
            try:
                prep_info = unity_runner.prepare(
                    outfit_name, out_fbx, mode=mode, project=project, force=force_clone,
                    allow_long_paths=allow_long_paths,
                    avatar_root_name=avatar_root_name, profile=profile, material_folder=material_folder,
                )
            except FileExistsError as exc:
                error = f"Unity clone exists ({exc}). Pass --force to overwrite."
                timer.record(stage="failed", error=error)
                return _fail(outfit_name, error, overall_started, stages_run, stages_skipped, archive, fbx_path,
                             out_blend=out_blend, out_fbx=out_fbx)
            except (FileNotFoundError, ValueError, RuntimeError) as exc:
                error = f"Unity project preparation failed: {exc}"
                timer.record(stage="failed", error=error)
                return _fail(outfit_name, error, overall_started, stages_run, stages_skipped, archive, fbx_path,
                             out_blend=out_blend, out_fbx=out_fbx)
            unity_project = Path(prep_info["unity_project"])
            timer.record(stage="unity_imported", unity_project=str(unity_project))
            log(f"[unity] project ready at {unity_project} - running batchmode")

            ur = run_unity.run(outfit_name, unity_project, on_line=on_line,
                               avatar_root_name=avatar_root_name, profile=profile)
            if not ur.ok:
                error = ur.error or "Unity stage failed"
                timer.record(stage="failed", error=error, unity_project=str(unity_project), warnings=ur.warnings)
                return _fail(outfit_name, error, overall_started, stages_run, stages_skipped, archive, fbx_path,
                             out_blend=out_blend, out_fbx=out_fbx, unity_project=unity_project,
                             warnings=ur.warnings)
            stages_run.append("unity")
            warnings = ur.warnings
            timer.record(stage="unity_wired", unity_project=str(unity_project), warnings=warnings)
            log(f"[unity] done in {ur.duration_s}s - {unity_project}")

    duration = round(time.monotonic() - overall_started, 2)
    next_step = (
        "Open the Unity project and use the pre-upload checklist in "
        "docs/playbooks/qa-and-verification.md#pre-upload-checklist. Check asset permissions, "
        "the selected avatar root and its blueprint ID (blank for a new avatar, the intended "
        "test ID for an update). In VRChat SDK > Show Control Panel > Builder, sign in, "
        "choose Private, and use Build & Publish yourself. Verify the result in Content Manager "
        "before recording the upload (see docs/playbooks/upload-and-blueprints.md)."
        if "unity" in stages_run else
        "Skipped Unity stage."
    )
    if warnings:
        next_step = "Review the Unity warnings before continuing. " + " ".join(warnings)
    log(f"--- pipeline ok in {duration}s - {next_step} ---")

    return PipelineResult(
        ok=True,
        outfit_name=outfit_name,
        archive=archive,
        fbx_path=fbx_path,
        out_blend=out_blend,
        out_fbx=out_fbx,
        unity_project=unity_project,
        duration_s=duration,
        stages_run=stages_run,
        stages_skipped=stages_skipped,
        next_step=next_step,
        warnings=warnings,
    )


def _fail(
    outfit_name: str,
    error: str,
    overall_started: float,
    stages_run: list[str],
    stages_skipped: list[str],
    archive: Path | None,
    fbx_path: Path | None,
    *,
    out_blend: Path | None = None,
    out_fbx: Path | None = None,
    unity_project: Path | None = None,
    warnings: list[str] | None = None,
) -> PipelineResult:
    return PipelineResult(
        ok=False,
        outfit_name=outfit_name,
        archive=archive,
        fbx_path=fbx_path,
        out_blend=out_blend,
        out_fbx=out_fbx,
        unity_project=unity_project,
        duration_s=round(time.monotonic() - overall_started, 2),
        stages_run=stages_run,
        stages_skipped=stages_skipped,
        error=error,
        next_step="Pipeline failed - check the log above. " + " ".join(warnings or []),
        warnings=warnings or [],
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main() -> int:
    parser = argparse.ArgumentParser(
        prog="run.py pipeline",
        description="Run the full outfit pipeline (prep -> blender -> unity) without MCP.",
    )
    parser.add_argument("source", nargs="?",
                        help="Archive path or filename in Downloads/. "
                             "Required unless --skip-prep is set (then --name supplies the outfit).")
    parser.add_argument("--name", dest="name_override",
                        help="Override the auto-derived outfit name.")
    parser.add_argument("--mode", choices=unity_runner.MODES, default=unity_runner.MODE_CLONE,
                        help="clone the base project per outfit (default) or wire into --project")
    parser.add_argument("--project", help="existing Unity project for --mode in-place")
    parser.add_argument("--avatar-root", default="",
                        help="avatar root GameObject to wire; required when the scene has several "
                             "roots (a single unnamed root is renamed to the avatar name)")
    parser.add_argument("--material-folder", default="", metavar="Assets/FOLDER",
                        help="also match materials in this hand-imported vendor folder and its subfolders")
    parser.add_argument("--skip-prep", action="store_true")
    parser.add_argument("--skip-blender", action="store_true")
    parser.add_argument("--skip-unity", action="store_true")
    parser.add_argument("--style", default="auto")
    parser.add_argument("--no-previews", dest="previews", action="store_false",
                        help="Skip all Blender fit preview rendering.")
    parser.add_argument("--allow-burial", metavar="NAME=REASON", action="append", default=[],
                        help="record a reviewed burial exception for the automatic fit")
    parser.add_argument("--allow-long-paths", action="store_true",
                        help="accept Unity import risk for clone paths of 260 or more characters")
    parser.add_argument("--force", action="store_true",
                        help="Clone mode: overwrite an existing clone project.")
    args = parser.parse_args()

    try:
        result = run(
            args.source,
            name_override=args.name_override,
            skip_prep=args.skip_prep,
            skip_blender=args.skip_blender,
            skip_unity=args.skip_unity,
            style=args.style,
            previews=args.previews,
            allow_burial=tuple(args.allow_burial),
            force_clone=args.force,
            allow_long_paths=args.allow_long_paths,
            material_folder=args.material_folder,
            mode=args.mode,
            project=args.project,
            avatar_root_name=args.avatar_root,
            on_line=run_unity.safe_print,
        )
    except (FileNotFoundError, ValueError, profiles.ProfileError) as e:
        emit_error("pipeline", e, outfit=args.name_override or "")
        return 1

    print()
    print("=" * 60)
    print(f"ok           = {result.ok}")
    print(f"outfit_name  = {result.outfit_name}")
    print(f"out_blend    = {result.out_blend}")
    print(f"out_fbx      = {result.out_fbx}")
    print(f"unity_project= {result.unity_project}")
    print(f"duration_s   = {result.duration_s}")
    print(f"stages_run   = {result.stages_run}")
    print(f"stages_skipped = {result.stages_skipped}")
    if result.error:
        run_unity.safe_print(f"error        = {result.error}")
    run_unity.safe_print(f"next_step    = {result.next_step}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(_main())
