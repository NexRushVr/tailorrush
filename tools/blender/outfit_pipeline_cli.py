# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender CLI entry point for the full automatic outfit fit. Invoked via:

    blender --background <base.blend> \\
        --python tools/blender/outfit_pipeline_cli.py \\
        -- --outfit-name <Name> --fbx <path-to-outfit.fbx> \\
           --base-blend <base.blend> --out-blend <path> --out-fbx <path> \\
           [--style auto] [--body-mesh Body] [--armature Armature] \\
           [--face-mesh Face] [--no-orient-rotation]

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
import os
import sys
import traceback

DONE_PREFIX = "[AVATAR_PIPELINE] DONE "
ERROR_PREFIX = "[AVATAR_PIPELINE] ERROR: "


def _argv_after_double_dash() -> list[str]:
    if "--" in sys.argv:
        idx = sys.argv.index("--")
        return sys.argv[idx + 1:]
    return []


def _one_line(exc: BaseException) -> str:
    # Operator failures carry multi-line messages; the sentinel must stay on
    # one line for the launcher's line-based parser.
    text = " | ".join(part.strip() for part in str(exc).splitlines() if part.strip())
    return text or type(exc).__name__


def main() -> int:
    parser = argparse.ArgumentParser(prog="outfit_pipeline_cli")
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
    args = parser.parse_args(_argv_after_double_dash())

    # Make sibling outfit_pipeline.py importable - Blender's --python execs
    # this file directly, so its dir isn't on sys.path automatically.
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)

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
            face_mesh=args.face_mesh,
            orient_rotation=not args.no_orient_rotation,
        )
    except Exception as exc:
        print(f"{ERROR_PREFIX}{_one_line(exc)}", flush=True)
        traceback.print_exc()
        return 2

    print(f"{DONE_PREFIX}{json.dumps(result, default=str)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
