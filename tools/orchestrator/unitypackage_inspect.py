# SPDX-License-Identifier: GPL-3.0-or-later
"""Lightweight `.unitypackage` inspector.

A `.unitypackage` is a tar.gz where each top-level dir is one asset (named
by GUID). Each dir contains `pathname` (the relative-to-Assets path), `asset`
(the actual file), and `asset.meta`. To enumerate what's *in* a package
without unpacking it, we only need to read each `pathname` member - which
is small text and cheap to scan.

Used to:
- Surface a vendor's material variants so the user can pick one by name
- Check what a vendor's "<Outfit> Mats.unitypackage" actually contains
  before importing anything
- Spot a bundled shader install (``Assets/_PoiyomiShaders``) inside an avatar
  package. Its GUIDs collide with the VPM copy of the same shader and Unity
  overwrites the package's files on import, so it must be stripped first
  (``tools/importer/src/strip_unitypackage.py``).

CLI::

    python tools/run.py unitypackage_inspect <file.unitypackage> [...] [--json]
"""
from __future__ import annotations

import re
import tarfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class UnityPackageContents:
    """Summary of what a single .unitypackage holds."""
    package_path: Path
    asset_count: int = 0
    materials: list[str] = field(default_factory=list)         # full Asset paths to .mat files
    material_groups: dict[str, list[str]] = field(default_factory=dict)
    # textures, prefabs, etc. - kept short for now since the picker only
    # needs materials. Easy to extend later if other kinds matter.
    top_folders: dict[str, int] = field(default_factory=dict)   # "Assets/X" -> asset count
    bundled: list[dict] = field(default_factory=list)            # see bundled_installs()


def list_pathnames(unitypackage: Path) -> list[str]:
    """Read every ``pathname`` member without unpacking the asset bodies.

    Cheap - only the small pathname text files are extracted in-memory. Returns
    asset paths in their canonical "Assets/<...>" form.
    """
    paths: list[str] = []
    try:
        with tarfile.open(unitypackage, "r:gz") as tf:
            for member in tf:
                if not member.name.endswith("/pathname"):
                    continue
                f = tf.extractfile(member)
                if not f:
                    continue
                try:
                    line = f.read().decode("utf-8", errors="replace").splitlines()[0].strip()
                except Exception:
                    continue
                if line:
                    paths.append(line)
    except (OSError, tarfile.TarError):
        return []
    return paths


# Material-name grouping - vendors prefix the material with the piece name
# (e.g. "Dress Cherry.mat", "Heels Black.mat"). We split on the first
# whitespace to get a piece bucket. Trailing duplicates like " 1", " 2" are
# stripped so "Dress Cherry 1.mat" and "Dress Cherry.mat" land in the same
# variant. This is heuristic - vendors who don't follow this pattern end up
# in a single bucket per material.
_MAT_DUP_RE = re.compile(r"\s+\d+$")


def _variant_label(stem: str) -> str:
    """Normalize the variant label so duplicates merge."""
    return _MAT_DUP_RE.sub("", stem).strip()


def _group_materials(material_paths: list[str]) -> dict[str, list[str]]:
    """Group material asset paths by piece (first word of the basename).

    Example output for an outfit with a dress and heels::

        {
          "Dress": ["Black", "Cherry", "Lace", "(default)"],
          "Heels": ["Black", "White", "(default)"],
        }
    """
    groups: dict[str, set[str]] = {}
    for p in material_paths:
        # Get the basename without extension
        stem = Path(p).stem
        parts = stem.split(maxsplit=1)
        if not parts:
            continue
        if len(parts) == 2:
            piece, variant = parts[0], _variant_label(parts[1])
            if not variant:
                variant = "(default)"
        else:
            piece, variant = parts[0], "(default)"
        groups.setdefault(piece, set()).add(variant)
    return {piece: sorted(variants) for piece, variants in sorted(groups.items())}


# Folder names that hold a whole tool install when they turn up inside an avatar
# package. The same tool installed through VPM owns the same GUIDs, and Unity resolves
# an incoming GUID it already knows by overwriting the existing file, inside the VPM
# package. Only names verified on real packages go here.
BUNDLED_INSTALL_FOLDERS = {
    "_poiyomishaders": "Bundled shader install (can conflict with a separately installed shader package)",
}


def top_folders(paths: list[str]) -> dict[str, int]:
    """Asset count per top-level folder (``Assets/<name>``), largest first."""
    counts: dict[str, int] = {}
    for p in paths:
        parts = p.split("/")
        key = "/".join(parts[:2]) if len(parts) >= 2 else p
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def bundled_installs(paths: list[str]) -> list[dict]:
    """Bundled tool installs: ``[{"prefix", "assets", "what"}]``, one per folder found.

    A folder counts wherever it sits (``Assets/_PoiyomiShaders`` or
    ``Assets/VendorA/_PoiyomiShaders``); ``prefix`` is the value to pass to the strip
    tool's ``--exclude-prefix``."""
    found: dict[str, dict] = {}
    for p in paths:
        parts = p.replace("\\", "/").split("/")
        for i, part in enumerate(parts):
            folder = part.casefold()
            if folder in BUNDLED_INSTALL_FOLDERS:
                prefix = "/".join(parts[:i + 1])
                entry = found.setdefault(prefix, {"prefix": prefix, "assets": 0,
                                                  "what": BUNDLED_INSTALL_FOLDERS[folder]})
                entry["assets"] += 1
                break
    return sorted(found.values(), key=lambda e: e["prefix"])


def inspect(unitypackage: Path | str) -> UnityPackageContents:
    """Return a structured summary of the package contents."""
    p = Path(unitypackage)
    paths = list_pathnames(p)
    materials = sorted({x for x in paths if x.lower().endswith(".mat")})
    return UnityPackageContents(
        package_path=p,
        asset_count=len(paths),
        materials=materials,
        material_groups=_group_materials(materials),
        top_folders=top_folders(paths),
        bundled=bundled_installs(paths),
    )


def inspect_many(*packages: Path | str) -> dict[str, UnityPackageContents]:
    """Inspect several packages, return a dict keyed by package basename."""
    results: dict[str, UnityPackageContents] = {}
    for pkg in packages:
        p = Path(pkg)
        if p.exists():
            results[p.name] = inspect(p)
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main() -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(prog="run.py unitypackage_inspect",
                                     description="List assets and material variants in .unitypackage files.")
    parser.add_argument("packages", nargs="+", help="Path(s) to .unitypackage files")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    out = []
    for pkg_path in args.packages:
        info = inspect(pkg_path)
        out.append({
            "package": info.package_path.as_posix(),
            "asset_count": info.asset_count,
            "material_count": len(info.materials),
            "material_groups": info.material_groups,
            "top_folders": info.top_folders,
            "bundled": info.bundled,
        })

    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    for record in out:
        print(f"\n{record['package']}")
        print(f"  {record['asset_count']} assets, {record['material_count']} materials")
        for piece, variants in record["material_groups"].items():
            print(f"  [{piece}] {', '.join(variants)}")
        for b in record["bundled"]:
            print(f"  BUNDLED {b['prefix']} ({b['assets']} assets): {b['what']}.")
            print(f"    Strip it before importing next to the VPM copy: "
                  f"tools/importer/src/strip_unitypackage.py --exclude-prefix \"{b['prefix']}\"")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(_main())
