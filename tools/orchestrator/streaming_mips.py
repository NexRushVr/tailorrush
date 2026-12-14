# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn on Streaming Mipmaps for every mipmapped texture of a closed Unity project.

VRChat's SDK refuses to build an avatar while any texture it uses has mipmaps without
Streaming Mipmaps. The panel's auto-fix only covers what it lists, and two kinds slip
through scripted checks:

- cubemaps (``.exr``/``.hdr``/``.png`` imported with Texture Shape Cube) are not
  ``Texture2D``, so a scan that casts to ``Texture2D`` never sees them;
- textures inside an embedded shader package (Poiyomi's own fallback reflection cubemaps,
  for example) start failing the moment a material references them.

This edits the ``.meta`` text (``streamingMipmaps: 0`` -> ``1``) of every TextureImporter
with ``enableMipMap: 1``. Dry run unless ``--apply``; refuses a project Unity has open.
Unity re-imports the changed textures the next time the project opens.

CLI::

    python tools/run.py streaming_mips <project>                   # report: Assets + Packages/com.poiyomi.*
    python tools/run.py streaming_mips <project> --apply
    python tools/run.py streaming_mips <project> --all-packages    # every embedded package under Packages/
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

_MIP_ON = re.compile(r"^\s*enableMipMap: 1\s*$", re.M)
_STREAM_OFF = re.compile(r"^(\s*streamingMipmaps:) 0(\s*)$", re.M)
_SHAPE = re.compile(r"^\s*textureShape: (\d+)\s*$", re.M)
DEFAULT_PACKAGE_GLOB = "com.poiyomi.*"


@dataclass
class Finding:
    meta: Path
    cubemap: bool

    @property
    def texture(self) -> Path:
        return self.meta.with_suffix("")


def scan_roots(project: Path, all_packages: bool = False) -> list[Path]:
    """Assets plus embedded packages (folders physically under Packages/)."""
    project = Path(project)
    roots = [project / "Assets"]
    packages = project / "Packages"
    if packages.is_dir():
        pattern = "*" if all_packages else DEFAULT_PACKAGE_GLOB
        roots += sorted(p for p in packages.glob(pattern) if p.is_dir())
    return [r for r in roots if r.is_dir()]


def needs_fix(meta_text: str) -> bool:
    return ("TextureImporter:" in meta_text and bool(_MIP_ON.search(meta_text))
            and bool(_STREAM_OFF.search(meta_text)))


def fixed_text(meta_text: str) -> str:
    return _STREAM_OFF.sub(r"\1 1\2", meta_text, count=1)


def scan(project: Path, all_packages: bool = False) -> list[Finding]:
    found: list[Finding] = []
    for root in scan_roots(project, all_packages):
        for meta in sorted(root.rglob("*.meta")):
            try:
                text = meta.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not needs_fix(text):
                continue
            shape = _SHAPE.search(text)
            found.append(Finding(meta=meta, cubemap=bool(shape and shape.group(1) == "2")))
    return found


def apply(findings: list[Finding]) -> int:
    changed = 0
    for f in findings:
        with open(f.meta, "r", encoding="utf-8", newline="") as fh:
            text = fh.read()
        new = fixed_text(text)
        if new == text:
            continue
        with open(f.meta, "w", encoding="utf-8", newline="") as fh:
            fh.write(new)
        changed += 1
    return changed


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run.py streaming_mips",
                                 description="Enable Streaming Mipmaps on mipmapped textures (incl. cubemaps) of a closed project.")
    ap.add_argument("project", help="Unity project folder")
    ap.add_argument("--apply", action="store_true", help="write the .meta changes (default: report only)")
    ap.add_argument("--all-packages", action="store_true",
                    help=f"also scan every embedded package under Packages/ (default: Packages/{DEFAULT_PACKAGE_GLOB})")
    args = ap.parse_args(argv)
    project = Path(args.project)
    if not (project / "Assets").is_dir():
        print(f"ERROR: not a Unity project: {project}")
        return 1
    findings = scan(project, args.all_packages)
    for f in findings:
        rel = f.texture.relative_to(project).as_posix()
        print(f"{'cubemap ' if f.cubemap else 'texture '} {rel}")
    cubes = sum(1 for f in findings if f.cubemap)
    print(f"[streaming_mips] {len(findings)} texture(s) without streaming mipmaps ({cubes} cubemap(s))")
    if not args.apply or not findings:
        if findings:
            print("[streaming_mips] dry run; close the project in Unity and pass --apply to fix them")
        return 0
    from .unity_runner import unity_has_project_open
    if unity_has_project_open(project):
        print(f"ERROR: Unity has {project} open; close it first (edits under an open editor get overwritten)")
        return 1
    print(f"[streaming_mips] fixed {apply(findings)} .meta file(s); Unity re-imports them on the next open")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
