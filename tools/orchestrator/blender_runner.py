# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds the Blender Python payload that a Claude skill sends through Blender MCP.

This module does NOT call any MCP tool itself - it just produces the script
string for whatever execute-Python tool the local Blender MCP server exposes
(the tool name depends on which Blender MCP server is registered), plus
:func:`parse_output` to pull the result JSON back out of the tool's output.

The payload is the MCP twin of ``run_blender`` (headless): same pipeline
function, same profile-derived paths and mesh names, same sentinels. It
force-reimports the pipeline module so edits to ``tools/blender`` apply
without restarting Blender.

CLI (prints the payload)::

    python tools/run.py blender_runner <OutfitName> <path-to-outfit.fbx> [--style auto]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import blender_launch
from . import paths
from . import profiles
from . import vendor_lib


def build_payload(outfit_name: str, fbx_path: Path | str, *, style: str = "auto",
                  profile: "profiles.Profile | None" = None) -> str:
    """Return a self-contained Python script that:

    1. Adds the repo's ``tools/blender`` to sys.path.
    2. Force-reimports ``outfit_pipeline``.
    3. Calls ``run_pipeline(...)`` with profile-resolved paths and the
       profile's body mesh / armature / face mesh names (keyword names match
       the CLI's ``--body-mesh`` / ``--armature`` / ``--face-mesh``).
    4. Prints ``[AVATAR_PIPELINE] DONE <result-json>`` or
       ``[AVATAR_PIPELINE] ERROR: <message>`` (one line) so the caller can
       parse output. The result dict is also left in ``result`` for MCP
       servers that return that variable.

    Also makes sure ``<home>/vendors/_defaults.json`` exists before Blender
    reads the vendor keyword sets (see :func:`vendor_lib.ensure_defaults_file`).
    """
    profile = profile or profiles.get_active_profile()
    vendor_lib.ensure_defaults_file()
    base_blend = profile.blender_base_blend.as_posix()
    blender_scripts_dir = paths.BLENDER_SCRIPTS.as_posix()
    out_blend = paths.blender_out_blend(outfit_name, profile).as_posix()
    out_fbx = paths.blender_out_fbx(outfit_name, profile).as_posix()
    fbx_in = Path(fbx_path).as_posix()
    done = blender_launch.DONE_PREFIX
    return f'''
import sys, json, traceback

_SCRIPTS_DIR = {blender_scripts_dir!r}
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

# Force reimport so iterating this script picks up edits
for _mod in list(sys.modules):
    if _mod == "outfit_pipeline" or _mod.startswith("outfit_pipeline."):
        del sys.modules[_mod]

try:
    import outfit_pipeline as op
    result = op.run_pipeline(
        outfit_name={outfit_name!r},
        outfit_fbx={fbx_in!r},
        base_blend={base_blend!r},
        out_blend={out_blend!r},
        out_fbx={out_fbx!r},
        style={style!r},
        body_mesh={profile.blender_body_mesh!r},
        armature={profile.blender_armature!r},
        face_mesh={profile.blender_face_mesh!r},
    )
    print({done!r} + json.dumps(result, default=str))
except Exception as e:
    from pathlib import Path
    import bpy
    sys.path.insert(0, str(Path(_SCRIPTS_DIR).parent))
    from fit_help import emit_error
    emit_error("run_blender", e, outfit={outfit_name!r}, source=Path({out_blend!r}).stem,
               report=getattr(e, "audit", None), blender=bpy.app.version_string)
    traceback.print_exc()
    raise
'''.strip()


def parse_output(stdout: str) -> dict:
    """Extract the result dict from a Blender run's output.

    Looks for the ``[AVATAR_PIPELINE] DONE `` line; raises RuntimeError on an
    ERROR sentinel or when no DONE sentinel is present.
    """
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith(blender_launch.ERROR_PREFIX):
            raise RuntimeError(line[len(blender_launch.ERROR_PREFIX):].strip())
        if line.startswith(blender_launch.DONE_PREFIX):
            payload = line[len(blender_launch.DONE_PREFIX):].strip()
            return json.loads(payload)
    raise RuntimeError("Blender run did not emit a DONE sentinel")


def _main() -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="run.py blender_runner",
                                 description="Print the Blender MCP payload for one outfit.")
    ap.add_argument("outfit_name")
    ap.add_argument("fbx", help="Outfit FBX path")
    ap.add_argument("--style", default="auto")
    args = ap.parse_args()
    print(build_payload(args.outfit_name, Path(args.fbx), style=args.style))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
