# SPDX-License-Identifier: GPL-3.0-or-later
"""Register Unity projects with ALCOM (a.k.a. VCC, vrc-get-gui).

ALCOM stores its project list in
``%LOCALAPPDATA%/VRChatCreatorCompanion/settings.json`` under the
``userProjects`` key as a list of Windows-style paths::

    {
      "userProjects": [
        "D:\\\\VRChatProjects\\\\ExampleBaseExampleOutfit",
        ...
      ]
    }

A "Refresh" in the ALCOM UI does NOT scan disk - it only re-reads this
file. So unless the path is in this list, a freshly-cloned project
won't show up regardless of how many times the user clicks Refresh.
Unity Hub registration is separate (handled by ``unity_hub.py``); ALCOM
ignores Unity Hub. This edits another app's config file: close ALCOM first.

CLI::

    python tools/run.py alcom <project-path>
    python tools/run.py alcom --all-under <folder> [--prefix ExampleBase]

Without ``--prefix``, ``--all-under`` registers the folders that match the
active profile's naming template.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable


def alcom_settings_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", "")) / "VRChatCreatorCompanion" / "settings.json"


_VPM_LOCAL = Path(__file__).resolve().parents[1] / "importer" / "src" / "VpmLocal.ps1"


def register(project_path: Path | str) -> dict:
    """Add the project to ALCOM's ``userProjects`` if not already there.

    Returns ``{"action": "added"|"already-present"|"skipped", ...}``.
    Idempotent.
    """
    project = Path(project_path)
    if not project.exists():
        return {"action": "skipped", "reason": "project does not exist", "path": str(project)}

    settings = alcom_settings_path()
    if not settings.exists():
        return {"action": "skipped",
                "reason": f"no ALCOM settings at {settings}",
                "path": str(project)}

    # Use the importer's text-splicing writer and its access-controlled backup.
    command = (
        "$ErrorActionPreference = 'Stop'; . $env:TAILORRUSH_VPM_LOCAL; "
        "Register-VccProject -ProjectPath $env:TAILORRUSH_REGISTER_PROJECT "
        "-SettingsPath $env:TAILORRUSH_VCC_SETTINGS"
    )
    env = {**os.environ, "TAILORRUSH_VPM_LOCAL": str(_VPM_LOCAL),
           "TAILORRUSH_REGISTER_PROJECT": str(project.resolve()),
           "TAILORRUSH_VCC_SETTINGS": str(settings)}
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                                env=env, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return {"action": "skipped", "reason": "settings backup or registration failed", "path": str(project)}

    status = result.stdout.strip()
    if status == "registered":
        return {"action": "added", "path": str(project)}
    if status == "already-registered":
        return {"action": "already-present", "path": str(project)}
    return {"action": "skipped", "reason": status, "path": str(project)}


def register_all(parent_dir: Path | str, *, prefix: str | None = None,
                 name_filter: Callable[[str], bool] | None = None) -> list[dict]:
    """Register every direct subfolder of ``parent_dir`` that looks like a
    Unity project and whose name starts with ``prefix`` (or passes
    ``name_filter``). One of the two is required - there is no default."""
    if not prefix and name_filter is None:
        raise ValueError("register_all needs a prefix or a name_filter")
    parent = Path(parent_dir)
    out = []
    for d in sorted(parent.iterdir()):
        if not d.is_dir():
            continue
        if prefix and not d.name.startswith(prefix):
            continue
        if name_filter is not None and not name_filter(d.name):
            continue
        if not (d / "ProjectSettings" / "ProjectVersion.txt").exists():
            continue
        out.append({"name": d.name, **register(d)})
    return out


def _main():
    import argparse
    ap = argparse.ArgumentParser(prog="run.py alcom",
                                 description="Add Unity projects to ALCOM/VCC's project list.")
    ap.add_argument("project_path", nargs="?", default=None)
    ap.add_argument("--all-under", help="register every matching Unity project under this dir")
    ap.add_argument("--prefix", default=None,
                    help="folder-name prefix for --all-under (default: match the active "
                         "profile's naming template)")
    args = ap.parse_args()
    if args.all_under:
        name_filter = None
        if not args.prefix:
            from . import profiles
            try:
                profile = profiles.get_active_profile()
                base = profile.require_unity(scene=False).name.lower()
            except (FileNotFoundError, profiles.ProfileError) as e:
                ap.error(f"pass --prefix, or set up a profile first ({e})")
            name_filter = (lambda n: n.lower() != base
                           and profile.outfit_from_project_name(n) is not None)
        for r in register_all(args.all_under, prefix=args.prefix, name_filter=name_filter):
            print(f"  {r['action']:16} {r.get('path', r.get('name'))}")
    elif args.project_path:
        print(register(args.project_path))
    else:
        ap.print_help()


if __name__ == "__main__":
    _main()
