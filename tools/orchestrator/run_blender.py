# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the Blender stage of the outfit pipeline as a standalone subprocess.

No MCP, no Claude Code. Spawns ``blender.exe --background <base.blend>
--python tools/blender/outfit_pipeline_cli.py -- ...`` and parses the
sentinel-bracketed result from stdout. The base .blend is only read; the
fitted result is saved as a new file in the profile's output folder.

Mesh and armature names always come from the active profile and are
forwarded with ``--body-mesh`` / ``--armature`` / ``--face-mesh``: a base
whose body mesh isn't called "Body" otherwise fails weight transfer with
"source mesh not found".

Python API::

    from orchestrator import run_blender
    result = run_blender.run("ExampleOutfit", Path("D:/Downloads/ExampleOutfit.fbx"))

CLI::

    python tools/run.py run_blender <OutfitName> <path-to-fbx> [--style auto] [--no-orient-rotation]
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import blender_launch
from . import paths
from . import profiles
from . import vendor_lib

DONE_PREFIX = blender_launch.DONE_PREFIX
ERROR_PREFIX = blender_launch.ERROR_PREFIX
CLI_SCRIPT_NAME = "outfit_pipeline_cli.py"


@dataclass
class BlenderRunResult:
    ok: bool
    outfit_name: str
    out_blend: Path
    out_fbx: Path
    pipeline_result: dict | None
    exit_code: int
    duration_s: float
    error: str | None = None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_command(
    outfit_name: str,
    outfit_fbx: Path | str,
    *,
    style: str = "auto",
    orient_rotation: bool = True,
    profile: "profiles.Profile | None" = None,
    blender_exe: Path | None = None,
) -> list[str]:
    """Return the Blender command line for one outfit (no side effects)."""
    profile = profile or profiles.get_active_profile()
    exe = blender_exe or blender_launch.resolve_blender_exe_checked(profile)
    base_blend = profile.blender_base_blend
    cmd = [
        str(exe),
        "--background",
        str(base_blend),
        "--python", str(paths.BLENDER_SCRIPTS / CLI_SCRIPT_NAME),
        "--",
        "--outfit-name", outfit_name,
        "--fbx", str(outfit_fbx),
        "--base-blend", str(base_blend),
        "--out-blend", str(paths.blender_out_blend(outfit_name, profile)),
        "--out-fbx", str(paths.blender_out_fbx(outfit_name, profile)),
        "--style", style,
        "--body-mesh", profile.blender_body_mesh,
        "--armature", profile.blender_armature,
        "--face-mesh", profile.blender_face_mesh,
    ]
    if not orient_rotation:
        cmd.append("--no-orient-rotation")
    return cmd


def run(
    outfit_name: str,
    outfit_fbx: Path | str,
    *,
    style: str = "auto",
    orient_rotation: bool = True,
    on_line: Callable[[str], None] | None = None,
    profile: "profiles.Profile | None" = None,
) -> BlenderRunResult:
    """Drive Blender headless to fit + export the outfit.

    ``on_line`` is invoked for every stdout/stderr line as Blender produces
    it - wire it to your log streamer (file, print, etc).
    """
    profile = profile or profiles.get_active_profile()
    blender_exe = blender_launch.resolve_blender_exe_checked(profile)

    base_blend = profile.blender_base_blend
    if not base_blend.is_file():
        raise FileNotFoundError(f"Profile base .blend missing: {base_blend}")

    fbx = Path(outfit_fbx)
    if not fbx.is_file():
        raise FileNotFoundError(f"Outfit FBX missing: {fbx}")

    cli_script = paths.BLENDER_SCRIPTS / CLI_SCRIPT_NAME
    if not cli_script.is_file():
        raise FileNotFoundError(f"Blender CLI wrapper missing: {cli_script}")

    out_blend = paths.blender_out_blend(outfit_name, profile)
    out_fbx = paths.blender_out_fbx(outfit_name, profile)
    out_blend.parent.mkdir(parents=True, exist_ok=True)

    # The Blender script reads mesh-classification keywords from
    # <home>/vendors/*.json; make sure the generic set is among them.
    vendor_lib.ensure_defaults_file()

    cmd = build_command(outfit_name, fbx, style=style, orient_rotation=orient_rotation,
                        profile=profile, blender_exe=blender_exe)
    if on_line:
        on_line(f"$ {blender_launch.quote_for_log(cmd)}")

    started = time.monotonic()
    launched = blender_launch.launch(cmd, on_line=on_line)
    duration = round(time.monotonic() - started, 2)

    error = launched.error
    ok = (launched.returncode == 0 and error is None
          and launched.pipeline_result is not None)
    if not ok and not error:
        error = f"Blender exited {launched.returncode} without DONE sentinel"

    return BlenderRunResult(
        ok=ok,
        outfit_name=outfit_name,
        out_blend=out_blend,
        out_fbx=out_fbx,
        pipeline_result=launched.pipeline_result,
        exit_code=launched.returncode,
        duration_s=duration,
        error=error,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main() -> int:
    parser = argparse.ArgumentParser(prog="run.py run_blender",
                                     description="Fit + export one outfit with headless Blender.")
    parser.add_argument("outfit_name")
    parser.add_argument("fbx", help="Outfit FBX path")
    parser.add_argument("--style", default="auto",
                        help="auto | default | preserve_shape | tight | loose")
    parser.add_argument("--no-orient-rotation", dest="orient_rotation", action="store_false",
                        help="Skip the Y-up rotation heuristic for winged or floaty outfits.")
    args = parser.parse_args()

    result = run(args.outfit_name, Path(args.fbx), style=args.style,
                 orient_rotation=args.orient_rotation, on_line=print)
    print()
    print("=" * 60)
    print(f"ok            = {result.ok}")
    print(f"exit_code     = {result.exit_code}")
    print(f"duration_s    = {result.duration_s}")
    print(f"out_blend     = {result.out_blend}")
    print(f"out_fbx       = {result.out_fbx}")
    if result.error:
        print(f"error         = {result.error}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(_main())
