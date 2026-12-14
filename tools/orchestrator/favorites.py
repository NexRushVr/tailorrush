# SPDX-License-Identifier: GPL-3.0-or-later
"""One-shot install of the user's favorite VPM packages into a Unity project.

ALCOM is a GUI over vrc-get and both share the VCC config
(``%LOCALAPPDATA%/VRChatCreatorCompanion/settings.json``), so every repo
added in ALCOM is already visible here - no repo setup needed.

Favorites live in ``<home>/config.json``::

    "unity": {
        "favorite_packages": ["com.vrcfury.vrcfury", "vrchat.blackstartx.gesture-manager"]
    }

Entries may pin a version with ``"id@1.2.3"``. vrc-get is found through
config ``tools.vrc_get_exe`` or PATH (``winget install anatawa12.vrc-get``).

Python API::

    from orchestrator import favorites
    favorites.apply(Path("D:/VRChatProjects/ExampleBaseExampleOutfit"))

CLI::

    python tools/run.py favorites <project-path> [--dry-run] [--package id[@version]]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

from . import config as _config

INSTALL_HINT = ("install vrc-get with `winget install anatawa12.vrc-get` "
                "(or download it from https://github.com/vrc-get/vrc-get/releases) "
                "and make sure it is on PATH, or set tools.vrc_get_exe in config.json")


def find_vrc_get() -> Path | None:
    """Config ``tools.vrc_get_exe`` first, then PATH. None when not found."""
    configured = _config.get_tool_exe("vrc_get_exe")
    if configured:
        p = Path(configured)
        if p.is_file():
            return p
    found = shutil.which("vrc-get")
    return Path(found) if found else None


def _vrc_get_exe() -> Path:
    exe = find_vrc_get()
    if exe:
        return exe
    configured = _config.get_tool_exe("vrc_get_exe")
    where = f"config tools.vrc_get_exe={configured!r} and PATH" if configured else "PATH"
    raise FileNotFoundError(f"vrc-get not found (looked in {where}). {INSTALL_HINT}")


def favorite_packages() -> list[str]:
    return _config.get_favorite_packages()


def apply(
    project: Path | str,
    *,
    packages: list[str] | None = None,
    dry_run: bool = False,
    on_line: Callable[[str], None] | None = None,
) -> dict:
    """Install every favorite into ``project``. Returns a summary dict
    ``{"installed": [...], "failed": {id: error}, "skipped": bool}``."""
    log = on_line or (lambda _s: None)
    project = Path(project)
    if not (project / "Packages").is_dir():
        raise FileNotFoundError(f"Not a Unity project (no Packages/): {project}")

    wanted = packages if packages is not None else favorite_packages()
    if not wanted:
        log(f"favorites: none configured (unity.favorite_packages in {_config.config_file()})")
        return {"installed": [], "failed": {}, "skipped": True}

    exe = _vrc_get_exe()
    installed: list[str] = []
    failed: dict[str, str] = {}
    for entry in wanted:
        pkg, _, version = entry.partition("@")
        cmd = [str(exe), "install", pkg]
        if version:
            cmd.append(version)
        cmd += ["-p", str(project), "-y"]
        if dry_run:
            log(f"favorites (dry-run): would run {' '.join(cmd)}")
            continue
        log(f"favorites: installing {entry} ...")
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if proc.returncode == 0:
            installed.append(entry)
            log(f"favorites: {entry} OK")
        else:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            failed[entry] = detail[-1] if detail else f"exit {proc.returncode}"
            log(f"favorites: {entry} FAILED - {failed[entry]}")
    return {"installed": installed, "failed": failed, "skipped": False}


def _main() -> int:
    parser = argparse.ArgumentParser(prog="run.py favorites",
                                     description="Install favorite VPM packages with vrc-get.")
    parser.add_argument("project", help="Unity project path")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the vrc-get commands without running them")
    parser.add_argument("--package", action="append", default=None,
                        help="override the config list (repeatable, id or id@version)")
    args = parser.parse_args()

    try:
        summary = apply(Path(args.project), packages=args.package,
                        dry_run=args.dry_run, on_line=print)
    except FileNotFoundError as e:
        print(f"ERROR: {e}")
        return 1
    if summary["skipped"]:
        return 0
    print(f"installed={len(summary['installed'])} failed={len(summary['failed'])}")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    sys.exit(_main())
