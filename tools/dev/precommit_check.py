# SPDX-License-Identifier: GPL-3.0-or-later
"""Pre-commit guard: stop disallowed file types and name leaks before they enter git history.

Install once per clone (repo root):
    powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/install-git-hooks.ps1

Checks the STAGED content of every added, copied, modified or renamed file:
- file types this repo never stores (models, textures, Unity assets, packages, archives,
  executables) are refused, whatever their content;
- binary files and files over MAX_BYTES are refused;
- staged text goes through the same patterns as tools/dev/name_scan.py: the generic ones
  (machine paths, VRChat IDs) plus your local term list (your handle, your avatar names, the
  products you own), which lives outside the repo in <pipeline home>/name_scan_terms.txt.
  Without that list only the generic patterns run, and the hook says so in one line.

History is the expensive place to find a leak: a pushed file stays in every clone even
after it is deleted. `git commit --no-verify` skips this hook; CI still runs the name scan
on every push, but only after the fact. Fix false positives by rephrasing the text.

Run by hand:  python tools/dev/precommit_check.py   (exit 0 = clean, 1 = refused,
2 = the local term list is broken)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import name_scan  # noqa: E402

MAX_BYTES = 1_000_000

BLOCKED_EXTS = {
    # models and scenes
    ".fbx", ".blend", ".blend1", ".blend2", ".obj", ".glb", ".gltf", ".dae", ".vrm",
    # textures and images
    ".png", ".jpg", ".jpeg", ".psd", ".tga", ".tif", ".tiff", ".exr", ".hdr", ".bmp", ".dds", ".webp",
    # Unity assets (text, but they carry GUIDs and vendor names)
    ".unitypackage", ".unity", ".prefab", ".mat", ".asset", ".controller", ".anim", ".meta",
    # credential and local database files
    ".env", ".key", ".pem", ".pfx", ".p12", ".sqlite3",
    # archives, binaries, data dumps, media
    ".zip", ".7z", ".rar", ".exe", ".dll", ".npy", ".npz", ".wav", ".mp3", ".mp4", ".mov",
}


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def staged_paths(repo: Path) -> list[str]:
    out = _git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    return [p for p in out.decode("utf-8", errors="replace").split("\0") if p]


def _is_binary(repo: Path, path: str) -> bool:
    # numstat prints "-\t-\t<path>" for content git treats as binary
    out = _git(repo, "diff", "--cached", "--numstat", "--", path).decode("utf-8", errors="replace")
    return any(line.startswith("-\t-\t") for line in out.splitlines())


def check_staged(repo: Path, patterns=None) -> list[str]:
    """Problems with the staged content. patterns None = name_scan.active_patterns()
    (raises name_scan.TermListError when the local term list is broken)."""
    if patterns is None:
        patterns = name_scan.active_patterns()[0]
    problems: list[str] = []
    for path in staged_paths(repo):
        name = Path(path).name.lower()
        ext = ".env" if name == ".env" or name.startswith(".env.") else Path(path).suffix.lower()
        path_findings = list(name_scan.scan_text("\n".join(Path(path).parts), patterns))
        if path_findings:
            for _, label in path_findings:
                problems.append(f"[redacted path]: name: {label}")
            continue
        if ext in BLOCKED_EXTS:
            problems.append(f"{path}: '{ext}' files are never committed here (purchased or generated assets stay local)")
            continue
        size = int(_git(repo, "cat-file", "-s", f":{path}").strip() or 0)
        if size > MAX_BYTES:
            problems.append(f"{path}: {size:,} bytes is over the {MAX_BYTES:,} byte limit")
            continue
        if _is_binary(repo, path):
            problems.append(f"{path}: binary content is never committed here")
            continue
        text = _git(repo, "show", f":{path}").decode("utf-8", errors="replace")
        for n, label in name_scan.scan_text(text, patterns):
            problems.append(f"{path}:{n}: {label}")
    return problems


def main() -> int:
    repo = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").decode().strip())
    try:
        patterns, used = name_scan.active_patterns()
    except name_scan.TermListError as e:
        print("pre-commit: refused, the local name-scan term list is broken:", file=sys.stderr)
        for p in e.problems:
            print("  " + p, file=sys.stderr)
        return 2
    if used is None:
        print("pre-commit: " + name_scan.describe_terms(None, 0), file=sys.stderr)
    problems = check_staged(repo, patterns)
    if problems:
        print("pre-commit: refused", file=sys.stderr)
        for p in problems:
            print("  " + p, file=sys.stderr)
        print("Unstage or fix these (git restore --staged <file>). See CLAUDE.md, hard rules 1-2.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
