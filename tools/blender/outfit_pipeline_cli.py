# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender CLI entry point for the full automatic outfit fit. Invoked via:

    blender --background <base.blend> \\
        --python tools/blender/outfit_pipeline_cli.py \\
        -- --outfit-name <Name> --fbx <path-to-outfit.fbx> \\
           --base-blend <base.blend> --out-blend <path> --out-fbx <path> \\
           [--style auto] [--body-mesh Body] [--armature Armature] \\
           [--face-mesh Face] [--no-orient-rotation] [--no-previews]

Parses everything after the ``--`` separator (Blender's convention for
forwarding args to the script), then delegates to
:func:`outfit_pipeline.run_pipeline`. On success prints
``[AVATAR_PIPELINE] DONE <result-json>`` to stdout; on failure prints
``[AVATAR_PIPELINE] ERROR: <message>`` and exits non-zero. The orchestrator
parses these sentinels.
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

here = str(Path(__file__).resolve().parent)
sys.path[:0] = [here, str(Path(here).parent)]
import fit_help

DONE_PREFIX = "[AVATAR_PIPELINE] DONE "


def _argv_after_double_dash() -> list[str]:
    if "--" in sys.argv:
        idx = sys.argv.index("--")
        return sys.argv[idx + 1:]
    return []


def main() -> int:
    parser = fit_help.HelpArgumentParser(prog="outfit_pipeline_cli")
    parser.tool = "run_blender"
    parser.add_argument("--outfit-name", required=True)
    parser.add_argument("--fbx", required=True, help="Outfit FBX path")
    parser.add_argument("--base-blend", required=True)
    parser.add_argument("--out-blend", required=True)
    parser.add_argument("--out-fbx", required=True)
    parser.add_argument("--style", default="auto",
                        help="auto | default | preserve_shape | tight | loose")
    parser.add_argument("--body-mesh", default="Body", help="Body mesh object name in the base")
    parser.add_argument("--armature", default="Armature", help="Armature object name in the base")
    parser.add_argument("--face-mesh", default="Face", help="Face mesh object name in the base")
    parser.add_argument("--no-orient-rotation", action="store_true",
                        help="Skip the -90X 'Y-up' flip heuristic (winged/floaty outfits)")
    parser.add_argument("--no-previews", action="store_true",
                        help="Skip all fit preview rendering")
    parser.add_argument("--allow-burial", metavar="NAME=REASON", action="append", default=[],
                        help="record a reviewed per-garment burial exception")
    parser.add_argument("--collision-mesh", action="append", default=[])
    parser.add_argument("--launch-token", help=argparse.SUPPRESS)
    args = parser.parse_args(_argv_after_double_dash())

    import bpy

    try:
        import outfit_pipeline as op  # noqa: WPS433
        result = op.run_pipeline(
            outfit_name=args.outfit_name,
            outfit_fbx=args.fbx,
            base_blend=args.base_blend,
            out_blend=args.out_blend,
            out_fbx=args.out_fbx,
            style=args.style,
            body_mesh=args.body_mesh,
            armature=args.armature,
            face_mesh=args.face_mesh, collision_meshes=args.collision_mesh,
            orient_rotation=not args.no_orient_rotation,
            previews=not args.no_previews,
            allow_burial=args.allow_burial, launch_token=args.launch_token,
        )
    except Exception as exc:
        fit_help.emit_error("run_blender", exc, outfit=args.outfit_name,
                            source=Path(args.out_blend).stem, report=getattr(exc, "audit", None),
                            blender=bpy.app.version_string)
        if not hasattr(exc, "anchor"):
            traceback.print_exc()
        return 2

    fit_help.record("run_blender", outfit=args.outfit_name,
                    source=Path(args.out_blend).stem, report=result, blender=bpy.app.version_string)
    print(f"{DONE_PREFIX}{json.dumps(result, default=str)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
