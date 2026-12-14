# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture the Unity-truth look sheet for an outfit project (or the base).

EEVEE previews of vendor PBR materials do not represent toon-shader results,
so judge materials from Unity renders instead. This spawns Unity in
batchmode WITH graphics (RenderTexture capture needs a GPU context - this is
the one batch step that can't run -nographics) and runs
``AvatarPipeline.AvatarLookCapture.RunBatch``, which renders the avatar's
actual bound materials under several lighting rigs and angles and writes
``sheet_unity_look.png``. Output lands in
``<blender output dir>/previews/<avatar name>/``; the output folder is
handed to Unity through the ``AVATAR_PIPELINE_LOOK_DIR`` environment variable.

CLI::

    python tools/run.py look_sheet <OutfitName>                      # the outfit's clone project
    python tools/run.py look_sheet <OutfitName> --project <project>  # an in-place project
    python tools/run.py look_sheet --base                            # the base project
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import paths
from . import profiles

METHOD = "AvatarPipeline.AvatarLookCapture.RunBatch"
SCENE_ARG = "-lookScene"
LOOK_DIR_ENV = "AVATAR_PIPELINE_LOOK_DIR"
SHEET_NAME = "sheet_unity_look.png"


def build_command(unity_exe: Path | str, project: Path, scene: str, log: Path) -> list[str]:
    """Unity command line for one capture. The scene is passed explicitly;
    the avatar root comes from the project's args file when it names one,
    else the scene's only root is captured."""
    return [
        str(unity_exe),
        "-batchmode",  # graphics stay ON: capture needs a GPU context
        "-quit",
        "-projectPath", str(project),
        "-executeMethod", METHOD,
        SCENE_ARG, scene,
        "-logFile", str(log),
    ]


def capture(outfit_name: str | None, *, project: Path | str | None = None,
            timeout_s: int = 600, profile: "profiles.Profile | None" = None) -> Path:
    """Run the capture for ``outfit_name``'s project (None = base project).
    Returns the sheet path. Raises on failure."""
    profile = profile or profiles.get_active_profile()
    base = profile.require_unity()
    if outfit_name:
        target = Path(project) if project else paths.unity_project_for(outfit_name, profile)
        asset_dir = profile.avatar_name(outfit_name)
    else:
        target = base
        asset_dir = profile.name
    if not (target / "Assets").exists():
        raise FileNotFoundError(f"Unity project missing: {target}")
    unity_exe = profiles.resolve_unity_exe(profile, project_hint=target)
    if not unity_exe or not Path(unity_exe).is_file():
        raise FileNotFoundError(
            f"No Unity editor found for {target} (resolved: {unity_exe}). Set "
            f"{profiles.UNITY_EXE_ENV} or unity_exe in {profiles.profile_path(profile.name)}.")

    out_dir = paths.blender_output_dir(profile) / "previews" / asset_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="capture-", dir=out_dir) as scratch:
        run_dir = Path(scratch)
        # Keep a unique diagnostic log even when the capture fails.
        with tempfile.NamedTemporaryFile(prefix="avatar_pipeline_look_", suffix=".log", delete=False) as log_file:
            log = Path(log_file.name)
        env = {**os.environ, LOOK_DIR_ENV: str(run_dir)}
        cmd = build_command(unity_exe, target, profile.unity_main_scene, log)
        print(f"[look_sheet] capturing {asset_dir} from {target.name} ...")
        proc = subprocess.run(cmd, env=env, timeout=timeout_s,
                              capture_output=True, text=True, errors="replace")
        fresh_sheet = run_dir / SHEET_NAME
        marker_seen = False
        for line in log.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            prefix = "[AVATAR_PIPELINE] DONE "
            if not line.startswith(prefix):
                continue
            try:
                payload = json.loads(line[len(prefix):])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("entry") == "AvatarLookCapture":
                marker_seen = True
                break
        if proc.returncode or not marker_seen or not fresh_sheet.is_file() or not fresh_sheet.stat().st_size:
            raise RuntimeError(
                f"capture did not complete (Unity exit {proc.returncode}); see log: {log}")
        for tile in run_dir.glob("*.png"):
            if tile != fresh_sheet:
                tile.replace(out_dir / tile.name)
        sheet = out_dir / SHEET_NAME
        fresh_sheet.replace(sheet)
    print(f"[look_sheet] sheet -> {sheet}")
    return sheet


def _main() -> int:
    ap = argparse.ArgumentParser(prog="run.py look_sheet",
                                 description="Render the Unity look sheet for an outfit project.")
    ap.add_argument("outfit_name", nargs="?",
                    help="outfit whose project to capture (omit with --base)")
    ap.add_argument("--project", help="project path for in-place outfits (default: the clone)")
    ap.add_argument("--base", action="store_true", help="capture the base project")
    ap.add_argument("--timeout", type=int, default=600, help="seconds (default: %(default)s)")
    args = ap.parse_args()
    if not args.base and not args.outfit_name:
        ap.error("give an outfit name or --base")
    try:
        capture(None if args.base else args.outfit_name, project=args.project,
                timeout_s=args.timeout)
    except (FileNotFoundError, RuntimeError, subprocess.TimeoutExpired, profiles.ProfileError) as e:
        print(f"ERROR: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(_main())
