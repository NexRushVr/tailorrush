# SPDX-License-Identifier: GPL-3.0-or-later
"""Register Unity projects with Unity Hub so they appear in the Hub UI.

Hub stores its index at ``%APPDATA%/UnityHub/projects-v1.json``::

    {
      "schema_version": "v1",
      "data": {
        "D:/VRChatProjects/ExampleBaseExampleOutfit": {
          "title": "...",
          "path": "D:\\VRChatProjects\\ExampleBaseExampleOutfit",
          "containingFolderPath": "D:\\VRChatProjects",
          "version": "2022.3.22f1",
          ...
        }, ...
      }
    }

We append/refresh the entry idempotently. Hub picks it up on its next file
poll (it watches the file). Closing/reopening Hub also forces a reload.

CLI::

    python tools/run.py unity_hub <project-path> [--title "Display name"]
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


def hub_projects_file() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "UnityHub" / "projects-v1.json"


def _detect_unity_version(project_path: Path) -> str | None:
    """Read ``ProjectSettings/ProjectVersion.txt`` to find the editor version."""
    pv = project_path / "ProjectSettings" / "ProjectVersion.txt"
    if not pv.exists():
        return None
    for line in pv.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("m_EditorVersion:"):
            return line.split(":", 1)[1].strip()
    return None


def register(project_path: Path | str, *, title: str | None = None) -> dict:
    """Add (or refresh) a project entry in Unity Hub's projects-v1.json.

    Returns a small status dict::

        {"action": "added"|"refreshed"|"skipped", "path": "...", "version": "..."}
    """
    project = Path(project_path)
    if not project.exists():
        return {"action": "skipped", "reason": "project does not exist", "path": str(project)}

    hub_file = hub_projects_file()
    if not hub_file.exists():
        return {"action": "skipped", "reason": f"no hub config at {hub_file}",
                "path": str(project)}

    version = _detect_unity_version(project)
    if not version:
        return {"action": "skipped", "reason": "no ProjectVersion.txt", "path": str(project)}

    # Hub uses forward-slash keys, backslash path values (on Windows).
    key = project.as_posix()
    win_path = str(project).replace("/", "\\")
    container = str(project.parent).replace("/", "\\")

    try:
        cfg = json.loads(hub_file.read_text(encoding="utf-8-sig"))
    except Exception as e:
        return {"action": "skipped", "reason": f"parse failed: {e}",
                "path": str(project)}

    data = cfg.setdefault("data", {})
    now_ms = int(time.time() * 1000)
    existing = data.get(key)
    entry = {
        "title": title or project.name,
        "path": win_path,
        "containingFolderPath": container,
        "version": version,
        "architecture": "x86_64",
        "modules": [],
        "isCustomEditor": False,
        "cloudProjectId": "",
        "cachedDate": now_ms,
        "lastModified": now_ms,
    }
    action = "refreshed" if existing else "added"
    data[key] = entry

    # Atomic-ish write: write to .tmp, then replace. Hub watches the file with a
    # debounced reader so a near-instantaneous swap is safe.
    tmp = hub_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    tmp.replace(hub_file)

    return {"action": action, "path": str(project), "version": version}


def _main():
    import argparse
    ap = argparse.ArgumentParser(prog="run.py unity_hub",
                                 description="Add a Unity project to Unity Hub's project list.")
    ap.add_argument("project_path")
    ap.add_argument("--title")
    args = ap.parse_args()
    print(register(args.project_path, title=args.title))


if __name__ == "__main__":
    _main()
