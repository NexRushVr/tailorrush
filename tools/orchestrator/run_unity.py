# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the Unity stage of the outfit pipeline as a standalone subprocess.

No MCP, no Claude Code. Spawns ``Unity.exe -batchmode -projectPath ... -executeMethod ...``
against the prepared project (a clone or an in-place project), which calls
``AvatarPipeline.OutfitPipeline.RunFromArgs`` (the same entry point the
MCP-driven flow uses). Stops short of upload - VRChat's SDK requires the
user to click through its consent dialog.

Python API::

    from orchestrator import run_unity
    result = run_unity.run("ExampleOutfit", Path("D:/VRChatProjects/ExampleBaseExampleOutfit"))

CLI::

    python tools/run.py run_unity <OutfitName> <unity-project-path> [--avatar-root MyAvatar]
"""
from __future__ import annotations

import argparse
import json
from fit_provenance import _digest, export_origin, reuse_problem
import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import paths
from . import profiles
from . import unity_runner


SENTINEL = "[AVATAR_PIPELINE]"
DONE_PREFIX = f"{SENTINEL} DONE"
ERROR_PREFIX = f"{SENTINEL} ERROR"
DEFAULT_METHOD = unity_runner.BATCH_METHOD
CLEAN_METHOD = unity_runner.BATCH_METHOD_CLEAN
LOG_NAME = "AvatarPipeline-batch.log"


@dataclass
class UnityRunResult:
    ok: bool
    outfit_name: str
    unity_project: Path
    log_file: Path
    method: str
    exit_code: int
    duration_s: float
    saw_done_sentinel: bool
    error: str | None = None
    import_failures: int = 0
    compile_errors: int = 0
    done: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


_COMPILE_ERROR = re.compile(r"\berror CS\d+\b|^\s*Shader error in ", re.I)


def _log_summary(log_file: Path, method, outfit):
    """Read complete lines after shutdown. A path exception can repeat several
    times per asset, so count the actual import failure marker only."""
    done = None
    error = None
    imports = compiles = 0
    with log_file.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            if DONE_PREFIX in line:
                try:
                    payload = json.loads(line.split(DONE_PREFIX, 1)[1])
                except ValueError:
                    payload = None
                # RunFromArgsClean delegates to RunFromArgs for the final record.
                wiring = method in (DEFAULT_METHOD, CLEAN_METHOD)
                if (not isinstance(payload, dict) or not payload
                        or (wiring and (payload.get("entry") != "RunFromArgs" or payload.get("outfit") != outfit))
                        or any(not isinstance(payload[key], list)
                               or not all(isinstance(item, str) for item in payload[key])
                               for key in ("missing_material_slots", "texture_folders") if key in payload)):
                    error = error or "Invalid or mismatched Unity DONE record"
                    done = None
                elif not error:
                    done = payload
            elif ERROR_PREFIX in line and not error:
                error = line.split(ERROR_PREFIX, 1)[1].lstrip(": ").strip()
            elif "Asset import failed" in line:
                imports += 1
            elif _COMPILE_ERROR.search(line):
                compiles += 1
    return done, error, imports, compiles


def resolve_unity_exe_checked(profile: "profiles.Profile", project: Path) -> Path:
    """Resolve the editor for ``project`` (env > profile > Hub install that
    matches the project's ProjectVersion.txt) and check it exists."""
    exe = profiles.resolve_unity_exe(profile, project_hint=project)
    if not exe:
        version = profiles.read_project_unity_version(project) or "the project's version"
        raise FileNotFoundError(
            f"No Unity editor found for {project} (needs {version}). Install it via Unity Hub, "
            f"set {profiles.UNITY_EXE_ENV}, or set unity_exe in {profiles.profile_path(profile.name)}.")
    exe = Path(exe)
    if not exe.is_file():
        raise FileNotFoundError(f"unity_exe does not exist: {exe}")
    return exe


def build_command(unity_exe: Path | str, project: Path | str, method: str, log_file: Path | str,
                  *, extra_args: list[str] | None = None, graphics: bool = False) -> list[str]:
    """Unity batchmode command line.

    ``-nographics`` (the default) is faster and works without a usable GPU, but
    every render comes back blank, so the thumbnail step skips with a warning.
    ``graphics=True`` keeps the graphics device and the thumbnail is captured.
    """
    cmd = [
        str(unity_exe),
        "-batchmode",
        *([] if graphics else ["-nographics"]),
        "-projectPath", str(project),
        "-executeMethod", method,
        "-logFile", str(log_file),
        "-quit",
    ]
    if extra_args:
        cmd += extra_args
    return cmd


def run(
    outfit_name: str,
    unity_project: Path | str,
    *,
    method: str = DEFAULT_METHOD,
    on_line: Callable[[str], None] | None = None,
    extra_args: list[str] | None = None,
    auto_write_args: bool = True,
    outfit_fbx: Path | None = None,
    avatar_root_name: str = "",
    profile: "profiles.Profile | None" = None,
    graphics: bool = False,
) -> UnityRunResult:
    """Drive Unity batchmode to import the FBX, wire it up and save the scene.

    If ``Library/AvatarPipeline/outfit_args.json`` is missing AND
    ``auto_write_args`` is True, the args file is reconstructed from the
    verified automatic export and matching prep source. For combined
    or staged outfits prepare the copy again instead of guessing inputs
    when ``Library/`` was wiped without calling ``prepare`` first.
    """
    profile = profile or profiles.get_active_profile()
    project = unity_runner.target_project(outfit_name, mode=unity_runner.MODE_IN_PLACE,
                                          project=unity_project, profile=profile)
    automatic = paths.blender_out_fbx(outfit_name, profile)

    def require_verified(candidate, source_hash):
        from .pipeline import _existing_prepped_fbx
        try:
            source = _existing_prepped_fbx(outfit_name)
        except (OSError, ValueError) as exc:
            raise ValueError("Cannot recover a verified automatic export. Prepare the outfit again.") from exc
        if not source_hash or source_hash != _digest(source):
            raise ValueError("No matching verified automatic source. Fit and prepare the outfit again.")
        problem = reuse_problem(candidate, source=source, profile=profile)
        if problem:
            raise ValueError(problem)

    args_file = paths.args_file(project)
    if not args_file.exists():
        if not auto_write_args:
            raise FileNotFoundError(
                f"Args file missing: {args_file} - run unity_runner.prepare first or "
                "set auto_write_args=True."
            )
        if outfit_fbx is None:
            outfit_fbx = automatic
        origin, source_hash = export_origin(Path(outfit_fbx), automatic)
        if origin == "automatic":
            require_verified(Path(outfit_fbx), source_hash)
        if not Path(outfit_fbx).is_file():
            raise FileNotFoundError(f"Missing outfit FBX: {outfit_fbx}")
        if on_line:
            on_line(f"[run_unity] writing missing args file from FBX {outfit_fbx}")
        # A project at the outfit's clone path is a clone (new outfit is the
        # only default-on toggle); anything else is an in-place project.
        clone_configured = profile.unity_projects_root is not None or bool(os.environ.get(paths.PROJECTS_ROOT_ENV))
        is_clone = clone_configured and unity_runner._same_path(project, paths.unity_project_for(outfit_name, profile))
        args_file = unity_runner.write_args_file(
            project,
            outfit_name=outfit_name,
            outfit_fbx=outfit_fbx,
            profile=profile,
            avatar_root_name=avatar_root_name,
            disable_other_outfit_toggles=is_clone,
        )
        data = json.loads(args_file.read_text(encoding="utf-8-sig"))
    else:
        data = json.loads(args_file.read_text(encoding="utf-8-sig"))
        if (data.get("outfit_name") != outfit_name or data.get("profile") != profile.name
                or not data.get("outfit_fbx")):
            raise ValueError("Prepared args do not match this outfit and profile. Run unity_runner again.")
        if avatar_root_name and avatar_root_name != data.get("avatar_root_name"):
            raise ValueError("--avatar-root conflicts with the prepared root. Correct avatar_root_name "
                             "in outfit_args.json or prepare the project again.")
        unity_runner.validate_wiring(project, data)
        candidate = Path(data["outfit_fbx"])
        if not candidate.is_file() or data.get("outfit_sha256") != _digest(candidate):
            raise ValueError("Prepared FBX missing or changed. Verify and prepare it again.")
        if data.get("export_origin") == "automatic":
            require_verified(candidate, data.get("automatic_source_sha256"))
        elif data.get("export_origin") != "staged":
            raise ValueError("Prepared args lack export provenance. Run unity_runner again.")

    unity_exe = resolve_unity_exe_checked(profile, project)
    # Keep the installed editor scripts in lockstep with the repo. The mirror
    # is idempotent and only rewrites files that changed, so an up-to-date
    # project does not recompile.
    info = unity_runner.ensure_editor_scripts_current(project)
    for act in info["actions"]:
        if on_line:
            on_line(f"[run_unity] {act} in {info['install_dir']}")


    log_file = project / "Logs" / LOG_NAME
    log_file.parent.mkdir(parents=True, exist_ok=True)

    cmd = build_command(unity_exe, project, method, log_file, extra_args=extra_args, graphics=graphics)

    if on_line:
        on_line(f"$ {' '.join(shlex.quote(c) for c in cmd)}")
        on_line(f"(streaming Unity log from {log_file})")

    started = time.monotonic()
    # Hold back the sentinel until the final import and compile counts are known.
    previous = log_file.stat() if log_file.exists() else None

    def unchanged():
        if previous is None:
            return False
        current = log_file.stat()
        return (previous.st_mtime_ns, previous.st_size) == (current.st_mtime_ns, current.st_size)

    partial = ""

    def stream_lines(chunk, final=False):
        nonlocal partial
        if not on_line:
            return
        lines = (partial + chunk).split("\n")
        partial = "" if final else lines.pop()
        for line in lines:
            if line and DONE_PREFIX not in line:
                on_line(line)

    # Unity in -batchmode writes only to -logFile; stdout is empty. Run the
    # subprocess in the background and tail the log file ourselves.
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    log_pos = 0
    while proc.poll() is None:
        if log_file.exists():
            try:
                if unchanged():
                    time.sleep(0.5)
                    continue
                with log_file.open("r", encoding="utf-8", errors="replace") as f:
                    f.seek(log_pos)
                    chunk = f.read()
                    log_pos = f.tell()
            except OSError:
                chunk = ""
            if chunk:
                stream_lines(chunk)
        time.sleep(0.5)

    # Final flush after the process exits - there's usually a tail of log
    # lines written between our last poll and shutdown.
    if log_file.exists() and not unchanged():
        try:
            with log_file.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(log_pos)
                tail = f.read()
        except OSError:
            tail = ""
        stream_lines(tail, final=True)

    exit_code = proc.returncode if proc.returncode is not None else -1
    duration = round(time.monotonic() - started, 2)

    try:
        if unchanged():
            raise OSError("log unchanged since launch")
        payload, error, imports, compiles = _log_summary(log_file, method, outfit_name)
    except OSError as exc:
        payload, error, imports, compiles = None, f"Cannot read this run's Unity log {log_file}: {exc}", 0, 0
    saw_done = payload is not None
    done = payload or {}
    ok = exit_code == 0 and saw_done and error is None
    if not ok and not error:
        if not saw_done:
            error = f"Unity exited {exit_code} without DONE sentinel (see {log_file})"
        else:
            error = f"Unity exited non-zero ({exit_code})"

    warnings = []
    if imports or compiles:
        warnings.append(f"{imports} import failure{'' if imports == 1 else 's'}, "
                        f"{compiles} compile error{'' if compiles == 1 else 's'}. Check {log_file}")
    slots = done.get("missing_material_slots")
    if slots:
        folders = done.get("texture_folders") or data.get("texture_folders") or []
        note = "Needs materials for " + ", ".join(slots)
        if folders:
            note += ". Texture folders " + ", ".join(folders)
        warnings.append(note + ". See docs/when-it-fails.md#materials")
    if saw_done:
        done.update(import_failures=imports, compile_errors=compiles, warnings=warnings)
        if on_line:
            on_line(DONE_PREFIX + " " + json.dumps(done))
    return UnityRunResult(
        import_failures=imports,
        compile_errors=compiles,
        done=done,
        warnings=warnings,
        ok=ok,
        outfit_name=outfit_name,
        unity_project=project,
        log_file=log_file,
        method=method,
        exit_code=exit_code,
        duration_s=duration,
        saw_done_sentinel=saw_done,
        error=error,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def safe_print(line: str) -> None:
    """Unity logs contain symbols a default cp1252 Windows console cannot
    encode; a plain print() would kill the stream mid-run. Fall back to an
    ASCII-replaced copy instead."""
    try:
        print(line)
    except UnicodeEncodeError:
        try:
            print(line.encode("ascii", "replace").decode("ascii"))
        except Exception:
            pass


def _main() -> int:
    parser = argparse.ArgumentParser(prog="run.py run_unity",
                                     description="Wire a prepared outfit in Unity batchmode (no upload).")
    parser.add_argument("outfit_name")
    parser.add_argument("unity_project")
    parser.add_argument("--method", default=DEFAULT_METHOD,
                        help=f"batch entry point (default {DEFAULT_METHOD}; "
                             f"{CLEAN_METHOD} first removes earlier copies of the outfit)")
    parser.add_argument("--avatar-root", default="",
                        help="avatar root to wire when the args file has to be rebuilt; required "
                             "when the scene has several roots. Must match an existing prepared root.")
    parser.add_argument("--graphics", action="store_true",
                        help="run with a graphics device (no -nographics) so the upload thumbnail "
                             "is captured; slower, needs a working GPU")
    args = parser.parse_args()

    try:
        result = run(args.outfit_name, Path(args.unity_project),
                     method=args.method, on_line=safe_print, avatar_root_name=args.avatar_root,
                     graphics=args.graphics)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}")
        return 1
    print()
    print("=" * 60)
    print(f"ok            = {result.ok}")
    print(f"exit_code     = {result.exit_code}")
    print(f"saw_done      = {result.saw_done_sentinel}")
    print(f"duration_s    = {result.duration_s}")
    print(f"log_file      = {result.log_file}")
    if result.error:
        safe_print(f"error         = {result.error}")
    for warning in result.warnings:
        safe_print("WARNING - " + warning)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(_main())
