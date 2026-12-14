# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared headless-Blender launcher.

One place that owns spawning ``blender.exe --background ...``, streaming
interleaved stdout/stderr lines to a callback, and parsing the
``[AVATAR_PIPELINE]`` DONE/ERROR sentinels. New runners must not hand-roll
``subprocess.Popen`` + sentinel parsing; the returncode travels in the
per-call result rather than any shared state, so concurrent callers can't
read each other's exit codes.

Sentinel contract (printed by the Blender-side scripts)::

    [AVATAR_PIPELINE] DONE <json>
    [AVATAR_PIPELINE] ERROR: <message>
"""
from __future__ import annotations

import json
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import profiles

SENTINEL = "[AVATAR_PIPELINE]"
DONE_PREFIX = f"{SENTINEL} DONE "
ERROR_PREFIX = f"{SENTINEL} ERROR:"


@dataclass
class LaunchResult:
    returncode: int
    pipeline_result: dict | None  # parsed DONE payload, if any
    error: str | None  # ERROR sentinel text or DONE-JSON decode failure


def resolve_blender_exe_checked(profile=None) -> Path:
    """`profiles.resolve_blender_exe` + existence check, raising one shared,
    actionable error message for every runner."""
    exe = profiles.resolve_blender_exe(profile)
    if not exe:
        name = getattr(profile, "name", "<active>")
        raise FileNotFoundError(
            f"No Blender found. Set {profiles.BLENDER_EXE_ENV}, set blender_exe in "
            f"{profiles.profile_path(name)}, or install Blender under Program Files "
            "(Steam/portable installs are not auto-detected)."
        )
    exe = Path(exe)
    if not exe.is_file():
        raise FileNotFoundError(f"blender_exe does not exist: {exe}")
    return exe


def quote_for_log(cmd: list[str]) -> str:
    return " ".join(shlex.quote(c) for c in cmd)


def launch(
    cmd: list[str],
    *,
    on_line: Callable[[str], None] | None = None,
    done_prefix: str | None = DONE_PREFIX,
    error_prefix: str | None = ERROR_PREFIX,
) -> LaunchResult:
    """Run ``cmd``, stream every output line to ``on_line``, parse sentinels.

    ``done_prefix=None`` disables DONE-payload parsing (for scripts that emit
    their own sentinels and return a file instead of JSON).
    """
    pipeline_result: dict | None = None
    error: str | None = None

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,  # line-buffered
    )
    assert proc.stdout is not None
    try:
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            if on_line:
                on_line(line)
            stripped = line.strip()
            if done_prefix and stripped.startswith(done_prefix):
                try:
                    pipeline_result = json.loads(stripped[len(done_prefix):])
                except json.JSONDecodeError as exc:
                    error = f"DONE sentinel had invalid JSON: {exc}"
            elif error_prefix and stripped.startswith(error_prefix):
                error = stripped[len(error_prefix):].strip()
    finally:
        proc.stdout.close()
        proc.wait()

    return LaunchResult(
        returncode=proc.returncode,
        pipeline_result=pipeline_result,
        error=error,
    )
