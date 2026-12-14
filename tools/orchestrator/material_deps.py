# SPDX-License-Identifier: GPL-3.0-or-later
"""Find materials whose textures are missing from a project, and copy them in with their GUIDs.

A cloned project can inherit materials that reference texture files the source project
never contained: the source still renders (its Library resolves them), so nothing flags
it, while every clone silently loses those maps on import (no normal map, no masks: a
flat, washed-out "ghost" skin). Copying the texture files with their ``.meta`` restores
the GUIDs, but Unity has usually already written ``fileID: 0`` into the clone's material,
so the material itself has to come back too (from the source, same GUID, or from git).

Reads ``.mat`` YAML and ``.meta`` files only; never opens Unity. Includes Thry's
``_stripped_tex_*`` tags (textures a locked Poiyomi material moved out of its slots).

CLI::

    python tools/run.py material_deps check <project> [<.mat or folder> ...]
    python tools/run.py material_deps copy --from <source project> <project> [<.mat or folder> ...] [--apply]
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

_GUID = re.compile(r"^guid: ([0-9a-f]{32})\s*$", re.M)
_TEX_NAME = re.compile(r"^\s*- (\w+):\s*$")
_TEX_REF = re.compile(r"m_Texture: \{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}), type: \d+)?\}")
_STRIPPED = re.compile(r"^\s*(_stripped_tex_\w+): ([0-9a-f]{32})\s*$")
# Unity's built-in resources ("unity default resources", "unity_builtin_extra")
BUILTIN_GUIDS = {"0000000000000000e000000000000000", "0000000000000000f000000000000000"}


@dataclass
class TextureRef:
    material: Path
    prop: str
    guid: str | None      # None = the slot is empty (fileID: 0)


def material_refs(mat: Path) -> list[TextureRef]:
    """Every texture slot of a .mat, empty ones included, plus _stripped_tex_ tags."""
    refs: list[TextureRef] = []
    current = None
    in_tex_envs = False
    for line in mat.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("m_TexEnvs:"):
            in_tex_envs = True
            continue
        if in_tex_envs and (stripped.startswith("m_Ints:") or stripped.startswith("m_Floats:") or stripped.startswith("m_Colors:")):
            in_tex_envs = False
        m = _STRIPPED.match(line)
        if m:
            refs.append(TextureRef(mat, m.group(1), m.group(2)))
            continue
        if not in_tex_envs:
            continue
        m = _TEX_NAME.match(line)
        if m:
            current = m.group(1)
            continue
        m = _TEX_REF.search(line)
        if m and current:
            guid = m.group(2) if m.group(1) != "0" else None
            refs.append(TextureRef(mat, current, guid))
            current = None
    return refs


def guid_index(project: Path) -> dict[str, Path]:
    """GUID -> asset path for Assets/, embedded Packages/ and Library/PackageCache/."""
    project = Path(project)
    index: dict[str, Path] = {}
    for root in (project / "Assets", project / "Packages", project / "Library" / "PackageCache"):
        if not root.is_dir():
            continue
        for meta in root.rglob("*.meta"):
            try:
                with open(meta, "r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(400)
            except OSError:
                continue
            m = _GUID.search(head)
            if m:
                index.setdefault(m.group(1), meta.with_suffix(""))
    return index


def materials(project: Path, targets: list[str] | None) -> list[Path]:
    project = Path(project)
    if not targets:
        return sorted((project / "Assets").rglob("*.mat"))
    out: list[Path] = []
    for t in targets:
        p = Path(t)
        if not p.is_absolute():
            p = project / p
        if p.is_dir():
            out += sorted(p.rglob("*.mat"))
        elif p.suffix.lower() == ".mat" and p.is_file():
            out.append(p)
        else:
            raise FileNotFoundError(f"no .mat or folder at {p}")
    return out


def missing(project: Path, mats: list[Path], index: dict[str, Path] | None = None) -> list[TextureRef]:
    """References whose GUID resolves nowhere in the project."""
    index = guid_index(project) if index is None else index
    return [r for m in mats for r in material_refs(m)
            if r.guid and r.guid not in BUILTIN_GUIDS and r.guid not in index]


@dataclass
class CopyPlan:
    copies: list[tuple[Path, Path]]   # (source file, target file); the .meta goes along
    unresolved: list[TextureRef]      # missing in the target and not found in the source either
    conflicts: list[Path]             # target path exists with another GUID
    package_refs: list[tuple[TextureRef, str]]  # resolve through the package install
    cleared: list[TextureRef]         # target slot already emptied where the source has a texture


def plan_copy(source: Path, target: Path, mats: list[Path]) -> CopyPlan:
    source, target = Path(source), Path(target)
    src_index, dst_index = guid_index(source), guid_index(target)
    plan = CopyPlan([], [], [], [], [])
    seen: set[str] = set()
    for ref in missing(target, mats, dst_index):
        if ref.guid in seen:
            continue
        seen.add(ref.guid)
        src = src_index.get(ref.guid)
        if src is None or not src.is_file():
            plan.unresolved.append(ref)
            continue
        try:
            rel = src.relative_to(source)
        except ValueError:
            plan.unresolved.append(ref)
            continue
        if rel.parts[0].casefold() != "assets":
            package = rel.parts[1] if rel.parts[0].casefold() == "packages" else rel.parts[2]
            plan.package_refs.append((ref, package.split("@", 1)[0]))
            continue
        dst = target / rel
        if dst.exists() or Path(str(dst) + ".meta").exists():
            plan.conflicts.append(dst)
            continue
        plan.copies.append((src, dst))
    # slots Unity already cleared in the target while the same material in the source has a texture
    for mat in mats:
        try:
            rel = mat.relative_to(target)
        except ValueError:
            continue
        src_mat = source / rel
        if not src_mat.is_file():
            continue
        src_refs = {r.prop: r.guid for r in material_refs(src_mat)}
        for r in material_refs(mat):
            if r.guid is None and src_refs.get(r.prop):
                plan.cleared.append(r)
    return plan


def apply_copy(plan: CopyPlan) -> int:
    for src, dst in plan.copies:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        shutil.copy2(str(src) + ".meta", str(dst) + ".meta")
    return len(plan.copies)


def _rel(p: Path, base: Path) -> str:
    try:
        return p.relative_to(base).as_posix()
    except ValueError:
        return str(p)


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run.py material_deps",
                                 description="Check material texture references; copy missing textures with their GUIDs.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="list texture references that resolve nowhere in the project")
    c.add_argument("project")
    c.add_argument("targets", nargs="*", help=".mat files or folders (default: every .mat under Assets)")
    cp = sub.add_parser("copy", help="copy textures from another of your own projects when the asset terms permit it (same GUIDs)")
    cp.add_argument("--from", dest="source", required=True, help="project that has the texture files")
    cp.add_argument("project")
    cp.add_argument("targets", nargs="*")
    cp.add_argument("--apply", action="store_true", help="copy (default: dry run)")
    args = ap.parse_args(argv)
    project = Path(args.project)
    try:
        mats = materials(project, args.targets)
        if args.cmd == "check":
            refs = missing(project, mats)
            for r in refs:
                print(f"missing  {_rel(r.material, project)}  {r.prop}  guid {r.guid}")
            print(f"[material_deps] {len(mats)} material(s), {len(refs)} reference(s) resolve nowhere")
            return 1 if refs else 0
        plan = plan_copy(Path(args.source), project, mats)
        for src, dst in plan.copies:
            print(f"{'copy' if args.apply else 'would copy'}  {_rel(dst, project)}")
        for dst in plan.conflicts:
            print(f"conflict  {_rel(dst, project)} exists with another GUID (left alone)")
        for r in plan.unresolved:
            print(f"unresolved  {_rel(r.material, project)}  {r.prop}  guid {r.guid} (not in the source either)")
        for r, package in plan.package_refs:
            print(f"package  {_rel(r.material, project)}  {r.prop}: install {package} in the target project")
        for r in plan.cleared:
            print(f"cleared  {_rel(r.material, project)}  {r.prop}: the slot is already empty here; copy this .mat "
                  "from the source (same GUID) or restore it from git after copying the textures")
        if args.apply:
            from .unity_runner import unity_has_project_open
            if unity_has_project_open(project):
                print(f"ERROR: Unity has {project} open; close it first")
                return 1
            print(f"[material_deps] copied {apply_copy(plan)} texture(s) with their .meta")
        else:
            print(f"[material_deps] dry run: {len(plan.copies)} texture(s) to copy; pass --apply")
    except FileNotFoundError as e:
        print(f"ERROR: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(_main())
