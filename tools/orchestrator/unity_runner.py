# SPDX-License-Identifier: GPL-3.0-or-later
"""Unity project preparation: target project, clone, editor scripts, args file.

Picks the target project, clones the base project, installs the editor
scripts, extracts companion packages and writes the args file. Driving Unity itself (batchmode via :mod:`orchestrator.run_unity`, or Unity
MCP at orchestration time) happens elsewhere; this module only handles files.

Two modes:

- ``clone`` (default): robocopy the profile's base project to
  ``<projects root>/<naming template(outfit)>`` and work in the copy.
- ``in-place``: work in an existing project the user names with
  ``--project``. Never the profile's base project - that is the template
  every clone copies.

CLI::

    python tools/run.py unity_runner <OutfitName> <outfit.fbx> [--mode clone|in-place]
        [--project <existing project>] [--avatar-root MyAvatar] [--force] [--graft-new-bones]
    python tools/run.py unity_runner --refresh-base
"""
from __future__ import annotations

import filecmp
from itertools import chain
import json
from fit_provenance import _digest, export_origin
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path

from . import paths
from . import prep
from . import profiles
from .unitypackage_inspect import bundled_installs


MODE_CLONE = "clone"
MODE_IN_PLACE = "in-place"
MODES = (MODE_CLONE, MODE_IN_PLACE)

# Batch entry point and menu items of the Unity-side pipeline.
BATCH_METHOD = "AvatarPipeline.OutfitPipeline.RunFromArgs"
BATCH_METHOD_CLEAN = "AvatarPipeline.OutfitPipeline.RunFromArgsClean"
MENU_ROOT = "Tools/Avatar Pipeline"
MENU_RUN = f"{MENU_ROOT}/Pipeline/Run From Args"
MENU_PHYSBONE_SNAPSHOT = f"{MENU_ROOT}/PhysBones/Snapshot to JSON"

# Root-level folders never copied into a clone. Each is excluded by ABSOLUTE
# path: robocopy /XD with a bare name also skips same-named folders nested
# anywhere below (some packages ship a real "Library" source folder), and the
# clone then fails to compile with CS0234. Temp/ must stay out regardless: an
# open base project holds locked files there that make robocopy fail.
CLONE_EXCLUDE_DIRS = [".git", "Library", "Temp", "Logs", "obj", "Build", "Builds", "MemoryCaptures"]
CLONE_EXCLUDE_FILES = [".git", ".DS_Store"]
CLONE_MARKER = ".tailorrush-clone.json"

# Mirror filters for the editor-script install. *.asmdef is skipped so the
# scripts compile into Assembly-CSharp-Editor (no asmdef, per the repo
# contract); *.meta is skipped because Unity owns the GUIDs in the project.
_MIRROR_SKIP_SUFFIXES = (".meta", ".asmdef")
_MIRROR_SKIP_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}

PIPELINE_NAMESPACE = "AvatarPipeline"
LEGACY_TEMP_ARGS = Path("Temp") / "outfit_args.json"


# ---------------------------------------------------------------------------
# Small path helpers
# ---------------------------------------------------------------------------

def _norm(p: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def _same_path(a: Path | str, b: Path | str) -> bool:
    return _norm(a) == _norm(b)


def _is_within(child: Path | str, parent: Path | str) -> bool:
    c, p = _norm(child), _norm(parent)
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:  # different drives
        return False


def _force_remove(func, path, _exc_info) -> None:
    """rmtree onerror hook: clear the read-only bit (git objects, vendor
    files) and retry once; a second failure propagates."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _posix(p: Path | str) -> str:
    return str(p).replace("\\", "/")


# ---------------------------------------------------------------------------
# Target selection
# ---------------------------------------------------------------------------

def _asset_target(project, relative):
    """Validate every existing component before writing through an Assets path."""
    parts = relative.replace("\\", "/").split("/")
    if (len(parts) < 2 or parts[0] != "Assets"
            or any(not p or p.endswith((".", " ")) or ":" in p for p in parts)):
        raise ValueError(f"Unsafe project asset path: {relative!r}. Choose a path under Assets/.")
    target = Path(project)
    for part in parts:
        target /= part
        if os.path.lexists(target) and _is_reparse_point(target):
            raise ValueError(f"Linked project asset path: {target}. Use a separate copy.")
    if not _is_within(target.resolve(), (Path(project) / "Assets").resolve()):
        raise ValueError(f"Unsafe project asset path: {relative!r}")
    if target.is_file() and target.stat().st_nlink > 1:
        raise ValueError(f"Shared project asset file: {target}. Use a separate copy.")
    return target


def validate_wiring(project, data):
    """Mirror OutfitImporter.AssetPathFor, including its empty-field defaults."""
    folder = data.get("unity_outfit_import_dir") or profiles.DEFAULT_OUTFIT_IMPORT_DIR
    name = data.get("avatar_name") or data["outfit_name"]
    scene = data.get("scene_path")
    if (not isinstance(scene, str) or not scene.lower().endswith(".unity")
            or not isinstance(folder, str) or not isinstance(name, str) or not name
            or "/" in name or "\\" in name):
        raise ValueError("Invalid prepared scene or FBX name. Prepare the project again.")
    dest = folder.replace("\\", "/").rstrip("/") + "/" + name + ".fbx"
    for relative in (scene, dest):
        _asset_target(project, relative)
        _asset_target(project, relative + ".meta")


def target_project(outfit_name: str, *, mode: str = MODE_CLONE, project: Path | str | None = None,
                   profile: "profiles.Profile | None" = None) -> Path:
    """Return the Unity project an outfit run works in (no side effects).

    ``clone``: ``<projects root>/<avatar name>`` (the folder need not exist).
    ``in-place``: ``project``, which must be an existing Unity project other
    than the profile's base project.
    """
    profile = profile or profiles.get_active_profile()
    base = profile.require_unity()
    if mode == MODE_CLONE:
        if project is not None:
            raise ValueError("--project is only used with --mode in-place")
        return paths.unity_project_for(outfit_name, profile)
    if mode == MODE_IN_PLACE:
        if project is None:
            raise ValueError("--mode in-place requires --project <existing Unity project>")
        p = Path(os.path.abspath(str(project)))
        if not (p / "Assets").is_dir() or not (p / "ProjectSettings").is_dir():
            raise FileNotFoundError(
                f"not a Unity project (needs Assets/ and ProjectSettings/): {p}")
        if _is_within(p.resolve(), base.resolve()) or _is_within(base.resolve(), p.resolve()):
            raise ValueError(
                f"refusing to wire an outfit into the profile's base project {p} - it is the "
                "template every clone copies. Use --mode clone, or point --project at a copy.")
        for target in (paths.editor_install_dir(p), paths.args_file(p), p / LEGACY_TEMP_ARGS,
                       p / "Logs", p / profile.unity_main_scene, p / profile.unity_outfit_import_dir):
            if not _is_within(target.resolve(), p.resolve()):
                raise ValueError("project write path resolves outside the selected copy")
            if target.is_file() and target.stat().st_nlink > 1:
                raise ValueError("project write path is a shared file")
        if paths.editor_install_dir(p).is_dir():
            _assert_plain_tree(paths.editor_install_dir(p))
        return p
    raise ValueError(f"unknown mode {mode!r} (expected one of: {', '.join(MODES)})")


# ---------------------------------------------------------------------------
# Cloning
# ---------------------------------------------------------------------------

def _lockfile_held(project: Path) -> bool:
    """True when a live Unity editor holds ``Temp/UnityLockfile``.

    An open editor keeps an exclusive handle on the lockfile (and Burst
    DLLs); renaming the file onto itself fails while that handle exists. A
    stale lockfile from a crashed editor renames fine.
    """
    lockfile = Path(project) / "Temp" / "UnityLockfile"
    if not lockfile.exists():
        return False
    try:
        lockfile.rename(lockfile)
        return False
    except OSError:
        return True


_UNITY_CMDLINES_PS = (
    "Get-CimInstance Win32_Process -Filter \"Name='Unity.exe'\" | "
    "ForEach-Object { $_.CommandLine } | ConvertTo-Json -Compress"
)


def unity_command_lines() -> list[str]:
    """Command lines of the running ``Unity.exe`` processes; ``[]`` when unknown.

    Windows only (other platforms rely on the lockfile probe). Read-only: one
    PowerShell ``Get-CimInstance`` query with a 20 s timeout.
    """
    if os.name != "nt":
        return []
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        return []
    try:
        proc = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", _UNITY_CMDLINES_PS],
                              capture_output=True, text=True, errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return []
    if isinstance(data, str):
        return [data]
    if isinstance(data, list):
        return [c for c in data if isinstance(c, str)]
    return []


def command_line_opens_project(cmdline: str, project: Path | str) -> bool:
    """True when a Unity command line names ``project`` as its project path.

    The match needs a path boundary on both sides (start, quote, ``=`` or
    whitespace before; optional slash then quote, whitespace or end after), so
    ``.../MyAvatar`` never matches ``.../MyAvatarRed``. Case and slash direction
    are ignored, as Windows does.
    """
    def norm(s: str) -> str:
        return s.replace("\\", "/").lower()

    needle = norm(os.path.abspath(str(project))).rstrip("/")
    pattern = r"(?:^|[\s\"'=])" + re.escape(needle) + r"/?(?=$|[\s\"'])"
    return re.search(pattern, norm(cmdline or "")) is not None


def unity_has_project_open(project: Path, *, check_processes: bool = True) -> bool:
    """True when a live Unity editor has ``project`` open.

    Two probes. The lockfile probe (:func:`_lockfile_held`) tells a live
    editor from a stale lockfile left by a crash. The process probe reads the
    command lines of running ``Unity.exe`` processes: it also catches an editor
    that is still starting up, or that another session launched seconds ago.
    """
    if _lockfile_held(project):
        return True
    if check_processes:
        return any(command_line_opens_project(c, project) for c in unity_command_lines())
    return False


def _is_reparse_point(path: Path) -> bool:
    info = path.lstat()
    return path.is_symlink() or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _assert_plain_tree(root: Path) -> None:
    """Inspect the destination itself and every entry before a recursive delete."""
    pending = [root]
    while pending:
        current = pending.pop()
        if _is_reparse_point(current):
            raise ValueError(f"refusing to replace a clone that contains a link: {current}")
        if current.is_dir():
            pending.extend(current.iterdir())
        elif current.stat().st_nlink > 1:
            raise ValueError(f"refusing to modify a shared file: {current}")


def _package_files(root: Path) -> set[Path]:
    files = set()
    if not root.is_dir() or _is_reparse_point(root):
        return files
    for folder, dirs, names in os.walk(root):
        folder = Path(folder)
        dirs[:] = [d for d in dirs if not _is_reparse_point(folder / d)]
        files.update((folder / name).relative_to(root) for name in names
                     if name not in CLONE_EXCLUDE_FILES and not _is_reparse_point(folder / name))
    return files


def _robocopy_exe() -> str:
    exe = shutil.which("robocopy")
    if not exe:
        raise RuntimeError("robocopy not found - project cloning needs Windows (robocopy ships with it)")
    return exe


def _run_robocopy(cmd: list[str]) -> None:
    # robocopy returns >=8 for errors, <8 for various success states
    result = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if result.returncode >= 8:
        raise RuntimeError(
            f"robocopy failed (code {result.returncode}):\n{result.stdout}\n{result.stderr}")


def _verify_packages_copy(src: Path, dst: Path) -> bool:
    """Backfill missing package files once."""
    src_pk, dst_pk = src / "Packages", dst / "Packages"
    want = _package_files(src_pk)
    if want <= _package_files(dst_pk):
        return False
    print(f"[clone] Packages/ is incomplete in {dst.name}; backfilling from the base")
    _run_robocopy([_robocopy_exe(), str(src_pk), str(dst_pk), "/E", "/XO", "/XJ",
                   "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS"])
    missing = want - _package_files(dst_pk)
    if missing:
        raise RuntimeError(
            f"clone is missing {len(missing)} file(s) under Packages/ after backfill; "
            f"compare {src_pk} with {dst_pk}")
    return True


def _clone_files(src: Path, excluded):
    """Mirror the root-only /XD, /XF and /XJ filters without following links."""
    skip_dirs = {d.casefold() for d in CLONE_EXCLUDE_DIRS}
    skip_files = {f.casefold() for f in [*CLONE_EXCLUDE_FILES, CLONE_MARKER]}
    pending = [src]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as entries:
            for item in entries:
                attrs = getattr(item.stat(follow_symlinks=False), "st_file_attributes", 0)
                if item.is_symlink() or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if item.is_dir(follow_symlinks=False):
                    if folder != src or item.name.casefold() not in skip_dirs:
                        pending.append(Path(item.path))
                elif item.name.casefold() not in skip_files and Path(item.path) not in excluded:
                    yield Path(item.path).relative_to(src)


def _check_clone_lengths(src, dst, excluded, extra, allow_long_paths):
    # Windows counts UTF-16 code units. MAX_PATH also needs the terminating NUL.
    length = 0
    def planned_paths():
        for item in extra:
            yield item
            path = Path(item)
            if path.parts[0] == "Assets" and path.suffix.lower() != ".meta":
                yield path.with_name(path.name + ".meta")

    for relative in chain([CLONE_MARKER], _clone_files(src, set(excluded)), planned_paths()):
        path = str(dst / relative)
        size = len(path.encode("utf-16-le", errors="surrogatepass")) // 2
        if size > length:
            length, longest = size, path
    if length >= 260:
        message = (f"Longest clone destination is {length} characters ({longest}). "
                   "Unity can fail to import paths of 260 or more. Pick a shorter --projects-root "
                   "in profiles init or set AVATAR_PIPELINE_PROJECTS_ROOT. "
                   "Use --allow-long-paths only to accept this risk.")
        if not allow_long_paths:
            raise ValueError(message)
        print("[clone] WARNING - " + message)


def copy_project(src: Path | str, dst: Path | str, *, force: bool = False,
                 exclude_files: list[Path] | tuple = (), extra_files=(), allow_long_paths: bool = False) -> dict:
    """Robocopy a Unity project to ``dst`` without its volatile root folders.

    ``exclude_files`` are absolute paths inside ``src`` that must not be
    copied. Raises FileExistsError if ``dst`` exists and ``force`` is False.
    Returns ``{"project": dst, "packages_backfilled": bool}``.
    """
    destination = Path(os.path.abspath(dst))
    for component in (destination, *destination.parents):
        if os.path.lexists(component) and _is_reparse_point(component):
            raise ValueError(f"clone destination must not use a link: {component}")
    src, dst = Path(src).resolve(strict=True), destination.resolve()
    if not (src / "Assets").is_dir():
        raise FileNotFoundError(f"base Unity project missing Assets/: {src}")
    if _is_within(dst, src) or _is_within(src, dst):
        raise ValueError(f"clone destination must not overlap the base project: {dst}")

    if dst.exists() and not force:
        raise FileExistsError(f"Unity project already exists: {dst}")
    _check_clone_lengths(src, dst, exclude_files, extra_files, allow_long_paths)
    if dst.exists():
        marker = dst / CLONE_MARKER
        origin = None
        if marker.is_file() and not _is_reparse_point(marker):
            try:
                origin = json.loads(marker.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass
        if origin != {"base": str(src), "clone": str(dst)}:
            raise ValueError(f"--force requires a TailorRush clone of this base at {dst}. "
                             "For an older or unmarked project, choose a fresh destination.")
        _assert_plain_tree(dst)
        # GUARD: never delete a project Unity has open. A recursive delete
        # removes Assets/ before failing on the locked file and leaves a
        # half-wiped project. Detect the lock and refuse with a clear message.
        if unity_has_project_open(dst):
            raise RuntimeError(
                f"Unity appears to have {dst.name} OPEN (its lockfile {dst / 'Temp' / 'UnityLockfile'} is held, "
                "or a running Unity.exe names it as its project). "
                "Close the Unity window for this project, then retry. "
                "Refusing to delete a live project.")
        # With force, blow away and re-clone
        shutil.rmtree(dst, onerror=_force_remove)

    cmd = [_robocopy_exe(), str(src), str(dst), "/E", "/XJ", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS"]
    for d in CLONE_EXCLUDE_DIRS:
        cmd += ["/XD", str(src / d)]
    for f in CLONE_EXCLUDE_FILES + [CLONE_MARKER] + [str(p.resolve()) for p in exclude_files]:
        cmd += ["/XF", f]
    _run_robocopy(cmd)

    packages_backfilled = _verify_packages_copy(src, dst)
    (dst / CLONE_MARKER).write_text(json.dumps({"base": str(src), "clone": str(dst)}),
                                    encoding="utf-8")
    return {"project": dst, "packages_backfilled": packages_backfilled}


def clone_project(outfit_name: str, *, force: bool = False, extra_files=(), allow_long_paths: bool = False,
                  profile: "profiles.Profile | None" = None) -> dict:
    """Clone the profile's base project to ``<projects root>/<avatar name>``.

    Stale duplicate copies of the pipeline's editor scripts found in the base
    (outside ``Assets/Editor/AvatarPipeline``) are left out of the clone: the
    fresh install would otherwise collide with them (CS0101 duplicate type)
    and block compilation of every clone.

    Returns ``{"project", "packages_backfilled", "excluded_duplicates"}``.
    """
    profile = profile or profiles.get_active_profile()
    src = profile.require_unity(scene=False)
    dst = paths.unity_project_for(outfit_name, profile)
    duplicates = find_duplicate_editor_scripts(src)
    excluded: list[Path] = []
    for dup in duplicates:
        excluded.append(dup)
        meta = dup.with_name(dup.name + ".meta")
        if meta.exists():
            excluded.append(meta)
    info = copy_project(src, dst, force=force, exclude_files=excluded, extra_files=extra_files,
                        allow_long_paths=allow_long_paths)
    for dup in duplicates:
        print(f"[clone] left out a duplicate copy of a pipeline editor script: {dup}")
    info["excluded_duplicates"] = [str(p) for p in duplicates]
    return info


# ---------------------------------------------------------------------------
# Editor scripts
# ---------------------------------------------------------------------------

_CS_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_CS_NAMESPACE_RE = re.compile(r"\bnamespace\s+([A-Za-z_][\w.]*)")
_CS_TYPE_RE = re.compile(r"\b(?:class|struct|interface|enum)\s+([A-Za-z_]\w*)")


def _declared_pipeline_types(text: str) -> set[str]:
    """Namespace-qualified type names a C# file declares inside the pipeline's
    namespace (``AvatarPipeline`` or a sub-namespace). Regex-level on purpose:
    good enough to spot a copied tool, no C# toolchain needed."""
    if PIPELINE_NAMESPACE not in text:
        return set()
    code = _CS_COMMENT_RE.sub("", text)
    spaces = [n for n in _CS_NAMESPACE_RE.findall(code)
              if n == PIPELINE_NAMESPACE or n.startswith(PIPELINE_NAMESPACE + ".")]
    if not spaces:
        return set()
    return {f"{spaces[0]}.{t}" for t in _CS_TYPE_RE.findall(code)}


def pipeline_script_types(source_dir: Path | None = None) -> set[str]:
    """Types the repo's editor scripts declare (see _declared_pipeline_types)."""
    src = Path(source_dir) if source_dir else paths.UNITY_EDITOR_SCRIPTS
    types: set[str] = set()
    if src.is_dir():
        for cs in src.rglob("*.cs"):
            try:
                types |= _declared_pipeline_types(cs.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
    return types


def find_duplicate_editor_scripts(unity_project: Path | str, *,
                                  source_dir: Path | None = None) -> list[Path]:
    """C# files under ``Assets/`` (outside the pipeline's install dir) that
    declare a type the pipeline's own editor scripts also declare - e.g. a
    tool script someone copied into the project by hand. Two copies of one
    type in Assembly-CSharp-Editor fail compilation with CS0101."""
    ours = pipeline_script_types(source_dir)
    project = Path(unity_project)
    assets = project / "Assets"
    if not ours or not assets.is_dir():
        return []
    install = paths.editor_install_dir(project)
    dups: list[Path] = []
    for cs in assets.rglob("*.cs"):
        if _is_within(cs, install):
            continue
        try:
            text = cs.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _declared_pipeline_types(text) & ours:
            dups.append(cs)
    return sorted(dups)


def install_editor_scripts(unity_project: Path | str, *, source_dir: Path | None = None) -> dict:
    """Mirror the repo's ``tools/unity/Editor/`` into ``<project>/Assets/Editor/AvatarPipeline/``.

    Repo layout -> install layout (every subfolder is mirrored as-is)::

        tools/unity/Editor/            <project>/Assets/Editor/AvatarPipeline/
        |-- Core/                      |-- Core/
        |-- Importer/                  |-- Importer/
        |-- UI/                        |-- UI/
        `-- Variants/                  `-- Variants/

    Only ever touches files inside that install dir:

    - copies new or changed files (``copy2``, so unchanged files keep their
      timestamps and Unity does not recompile needlessly)
    - deletes files and folders the repo no longer ships, with their .meta
    - keeps Unity-generated .meta files of files that still ship, so script
      GUIDs stay stable across re-installs

    Returns ``{"install_dir", "copied": [...], "removed": [...], "unchanged": n}``.
    """
    src_root = Path(source_dir) if source_dir else paths.UNITY_EDITOR_SCRIPTS
    if not src_root.is_dir():
        raise FileNotFoundError(f"editor scripts missing from the repo: {src_root}")
    project = Path(unity_project)
    if not (project / "Assets").is_dir():
        raise FileNotFoundError(f"Unity project missing Assets/: {project}")
    install_dir = paths.editor_install_dir(project)

    wanted_files: dict[str, Path] = {}
    wanted_dirs: set[str] = set()
    if src_root.is_relative_to(paths.REPO_ROOT) and (paths.REPO_ROOT / ".git").exists():
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
             src_root.relative_to(paths.REPO_ROOT).as_posix()],
            cwd=paths.REPO_ROOT, check=True, capture_output=True,
        ).stdout.decode("utf-8")
        candidates = {paths.REPO_ROOT / item for item in listed.split("\0") if item}
    else:
        candidates = src_root.rglob("*")
    for p in sorted(candidates):
        parts = p.relative_to(src_root).parts
        if any(part in _MIRROR_SKIP_NAMES or part.startswith(".") for part in parts):
            continue
        if not p.is_file() or p.suffix.lower() in _MIRROR_SKIP_SUFFIXES:
            continue
        wanted_files["/".join(parts)] = p
        for i in range(1, len(parts)):
            wanted_dirs.add("/".join(parts[:i]))

    install_dir.mkdir(parents=True, exist_ok=True)
    removed: list[str] = []

    # 1. Stale cleanup, deepest paths first, never outside install_dir.
    existing = sorted(install_dir.rglob("*"), key=lambda x: len(x.parts), reverse=True)
    for p in existing:
        if not _is_within(p, install_dir) or not os.path.lexists(p):
            continue
        rel = p.relative_to(install_dir).as_posix()
        if p.is_symlink():
            continue  # never follow or delete through links
        if p.is_dir():
            if rel not in wanted_dirs:
                shutil.rmtree(p, onerror=_force_remove)
                removed.append(rel + "/")
            continue
        if rel.endswith(".meta"):
            asset = rel[:-len(".meta")]
            if asset in wanted_files or asset in wanted_dirs:
                continue
        elif rel in wanted_files:
            continue
        try:
            p.unlink()
        except PermissionError:
            os.chmod(p, stat.S_IWRITE)
            p.unlink()
        removed.append(rel)

    # 2. Copy new/changed files.
    copied: list[str] = []
    for rel, src in wanted_files.items():
        dst = install_dir / rel
        if dst.is_file() and filecmp.cmp(src, dst, shallow=False):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(rel)

    return {
        "install_dir": install_dir,
        "copied": copied,
        "removed": removed,
        "unchanged": len(wanted_files) - len(copied),
    }


def ensure_editor_scripts_current(unity_project: Path | str) -> dict:
    """Bring a project's pipeline editor scripts up to the repo's version.

    Idempotent - safe to call before every Unity batchmode run.
    Returns a dict describing what changed (``actions`` is empty when the
    install was already current).
    """
    project = Path(unity_project)
    info = install_editor_scripts(project)
    actions: list[str] = []
    if info["copied"]:
        actions.append(f"copied {len(info['copied'])} editor script file(s)")
    if info["removed"]:
        actions.append(f"removed {len(info['removed'])} stale file(s)")
    return {
        "unity_project": str(project),
        "install_dir": str(info["install_dir"]),
        "actions": actions,
    }


def refresh_base_editor_scripts(profile: "profiles.Profile | None" = None) -> Path:
    """Reinstall the repo's editor scripts into the BASE project itself.

    Clones always get current scripts at clone time, but the base (where
    interactive tools such as the PhysBone snapshot run) is never refreshed
    automatically and rots. Explicit action only; touches nothing but the
    install dir. Run after pulling C# changes:
    ``python tools/run.py unity_runner --refresh-base``
    """
    profile = profile or profiles.get_active_profile()
    base = profile.require_unity(scene=False)
    if not (base / "Assets").is_dir():
        raise FileNotFoundError(f"Base Unity project missing Assets/: {base}")
    info = install_editor_scripts(base)
    n = sum(1 for _ in Path(info["install_dir"]).rglob("*.cs"))
    print(f"[refresh-base] {n} .cs installed in {info['install_dir']} "
          f"({len(info['copied'])} copied, {len(info['removed'])} removed)")
    return Path(info["install_dir"])


# ---------------------------------------------------------------------------
# Args file
# ---------------------------------------------------------------------------

def _selected_material_token(outfit_name: str) -> str:
    """Preferred material variant word saved with the outfit (``selected_material``
    in metadata.json or bundle.json). The Unity material binder substring-matches
    it against .mat names, so "Cherry" picks "Dress Cherry.mat" out of many
    vendor variants."""
    for name in ("metadata.json", "bundle.json"):
        meta = paths.outfit_dir(outfit_name) / name
        if not meta.is_file():
            continue
        try:
            data = json.loads(meta.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        token = (data.get("selected_material") or "") if isinstance(data, dict) else ""
        if token:
            print(f"[unity_runner] preferred_material_token={token!r} from {name}")
            return str(token)
    return ""


def _find_physbone_snapshot(profile: "profiles.Profile", avatar_root_name: str) -> Path | None:
    """Portable PhysBone snapshot for the base avatar, if one was captured.

    Looks in ``<home>/physbone_snapshots/<profile>/`` for ``<avatar root>.json``
    (or ``<profile>.json`` when no root is named). With no root named and
    exactly one snapshot present, that one is unambiguous and used.
    """
    snap_dir = paths.physbone_snapshot_dir(profile.name)
    candidate = snap_dir / f"{avatar_root_name or profile.name}.json"
    if candidate.is_file():
        return candidate
    if not avatar_root_name and snap_dir.is_dir():
        found = sorted(snap_dir.glob("*.json"))
        if len(found) == 1:
            return found[0]
    print(f"[unity_runner] no PhysBone snapshot at {candidate} - run '{MENU_PHYSBONE_SNAPSHOT}' "
          "on the base project once to seed it. Falling back to scene-based recovery.")
    return None


def write_args_file(
    unity_project: Path | str,
    *,
    outfit_name: str,
    outfit_fbx: Path | str,
    profile: "profiles.Profile | None" = None,
    avatar_root_name: str = "",
    companion_unitypackages: list[Path] | None = None,
    companion_materials=(),
    companion_material_owners=(),
    material_package_sha256=(),
    texture_folders=None,
    material_folder: str = "",
    preserve_blueprint_id: str | None = None,
    preferred_material_token: str | None = None,
    physbone_reference_scene: Path | str | None = None,
    physbone_snapshot_json: Path | str | None = None,
    graft_new_bones: bool = False,
    disable_other_outfit_toggles: bool = False,
    strip_contact_prefixes: list[str] | None = None,
) -> Path:
    """Write outfit_args.json that the Unity pipeline reads at run time.

    Writes to BOTH ``Library/AvatarPipeline/`` (durable across Unity restarts)
    AND ``Temp/`` (volatile legacy copy). Returns the durable path. Fields are
    flat because Unity's JsonUtility cannot parse nested dictionaries.

    ``companion_unitypackages``: vendor ``.unitypackage`` files (materials /
    textures) collected by prep into the outfit's ``archive/`` folder.
    ``avatar_root_name``: which avatar root to wire. "" = the scene must hold
    exactly one avatar root, which the Unity side renames to ``avatar_name``;
    a named root keeps its name (in-place projects share one root).
    ``disable_other_outfit_toggles``: make the new outfit the only toggle that
    is on by default. Clone projects want this (each clone presents its new
    outfit); in-place projects hold many outfits and keep their defaults.
    ``strip_contact_prefixes``: per-run prefixes for the Unity contact-strip
    tool; empty (the default) lets Unity use config
    ``unity.strip_contact_prefixes`` at run time.
    """
    profile = profile or profiles.get_active_profile()
    profile.require_unity()
    project = Path(unity_project)
    if companion_unitypackages is None:
        companion_unitypackages = []

    if texture_folders is None:
        texture_folders = _texture_folders(outfit_name)

    if not preferred_material_token:
        preferred_material_token = _selected_material_token(outfit_name)

    # PhysBone recovery source resolution. Preferred: a portable JSON snapshot
    # of the base avatar. Fallback: the scene-based reference from the
    # profile. The Unity side prefers JSON when both are set, so we populate
    # both and never have to choose here.
    if physbone_snapshot_json is None:
        physbone_snapshot_json = _find_physbone_snapshot(profile, avatar_root_name)
    if (physbone_reference_scene is None and profile.physbone_reference_scene is not None
            and profile.physbone_reference_scene.is_file()):
        physbone_reference_scene = profile.physbone_reference_scene

    # If no explicit blueprint override was passed, auto-restore from the
    # ledger so re-uploads target the EXISTING VRChat avatar instead of
    # creating a new one each rebuild. Scoped to this profile: another base
    # avatar can have an outfit with the same name.
    if not preserve_blueprint_id:
        from . import state
        prior = state.last_blueprint_id(outfit_name, profile.name)
        if prior:
            preserve_blueprint_id = prior
            print(f"[unity_runner] auto-restoring blueprint_id={prior} for {outfit_name} from the ledger")

    origin, source_hash = export_origin(Path(outfit_fbx), paths.blender_out_fbx(outfit_name, profile))
    payload = {
        "outfit_name": outfit_name,
        "export_origin": origin,
        "automatic_source_sha256": source_hash,
        "outfit_fbx": _posix(outfit_fbx),
        "outfit_sha256": _digest(Path(outfit_fbx)) if Path(outfit_fbx).is_file() else "",
        "avatar_name": profile.avatar_name(outfit_name),
        "avatar_root_name": avatar_root_name or "",
        # Both spellings: the contract name is "profile"; "profile_name" is
        # kept for readers that expect it.
        "profile": profile.name,
        "profile_name": profile.name,
        "scene_path": profile.unity_main_scene,
        "body_mesh": profile.blender_body_mesh,
        "armature": profile.blender_armature,
        "unity_outfit_import_dir": profile.unity_outfit_import_dir,
        "companion_unitypackages": [_posix(p) for p in companion_unitypackages],
        "companion_materials": [_posix(p) for p in companion_materials],
        "companion_material_owners": list(companion_material_owners),
        "material_package_sha256": list(material_package_sha256),
        "material_folder": material_folder,
        "texture_folders": sorted(texture_folders),
        "preserve_blueprint_id": preserve_blueprint_id or "",
        "preferred_material_token": preferred_material_token or "",
        "physbone_reference_scene": _posix(physbone_reference_scene) if physbone_reference_scene else "",
        "physbone_snapshot_json": _posix(physbone_snapshot_json) if physbone_snapshot_json else "",
        # Graft new outfit bones onto the avatar (checkpoint vendor flow:
        # flowy chains stay drivable while vendor materials still bind).
        "graft_new_bones": bool(graft_new_bones),
        "disable_other_outfit_toggles": bool(disable_other_outfit_toggles),
        "strip_contact_prefixes": [str(p) for p in (strip_contact_prefixes or [])],
    }
    validate_wiring(project, payload)
    body = json.dumps(payload, indent=2)

    # Durable: Library/AvatarPipeline/ - Unity does not wipe this
    durable_path = paths.args_file(project)
    durable_path.parent.mkdir(parents=True, exist_ok=True)
    durable_path.write_text(body, encoding="utf-8")

    # Volatile: Temp/ - Unity may wipe this on open / recompile
    temp_copy = project / LEGACY_TEMP_ARGS
    temp_copy.parent.mkdir(parents=True, exist_ok=True)
    temp_copy.write_text(body, encoding="utf-8")

    return durable_path


def _texture_folders(name: str) -> set[str]:
    groups = prep.read_metadata(name).get("loose_texture_sets")
    extracted = paths.outfit_extracted_dir(name)
    if groups is None and extracted.is_dir():  # Library entry prepared before map detection.
        groups = prep.loose_texture_sets(extracted)
    return {group["folder"] for group in (groups or []) if isinstance(group, dict)
            and isinstance(group.get("folder"), str)}


def _discover_companion_unitypackages(outfit_name: str) -> list[Path]:
    """Use prep's selections and recheck names in outfit libraries from older releases."""
    archive_dir = paths.outfit_archive_dir(outfit_name)
    if not archive_dir.is_dir():
        return []
    packages = sorted(p for p in archive_dir.iterdir()
                      if p.suffix.lower() == ".unitypackage" and p.is_file())
    metadata = prep.read_metadata(outfit_name)
    selected_names = metadata.get("selected_unitypackages")
    if isinstance(selected_names, list):
        selected = [p for p in packages if p.name in selected_names]
    else:
        primary = metadata.get("src_filename")
        selected, _ = prep.select_companions(primary, packages) if isinstance(primary, str) else ([], [])
    for pkg in packages:
        if pkg not in selected:
            print(f"[prepare] skipped unconfirmed companion: {pkg}. "
                  "Inspect it and use prep --companion to select it.")
    return selected


# ---------------------------------------------------------------------------
# Companion packages
# ---------------------------------------------------------------------------

def _safe_tar_member(member: tarfile.TarInfo) -> bool:
    if not (member.isfile() or member.isdir()):
        return False  # no links/devices from a downloaded archive
    name = member.name.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return False
    return ".." not in name.split("/")


def extract_unitypackage_to_assets(unitypackage: Path | str, unity_project: Path | str) -> int:
    """Extract a .unitypackage (tar.gz) directly into the project's Assets/.

    Unity's AssetDatabase.ImportPackage is async + UI-dependent and silently
    no-ops in batch mode. Doing the extraction Python-side is fully reliable:
    we unpack the tar.gz, then for each asset folder (named by GUID) we copy
    `asset` -> Assets/<pathname> and `asset.meta` -> Assets/<pathname>.meta,
    keeping the vendor's GUIDs. Unity picks the files up on its next Refresh.

    Entries that would land outside Assets/ are skipped. A package containing
    a known bundled install is skipped in full. Returns the number of files extracted.
    """
    with tempfile.TemporaryDirectory() as td:
        plan = {}
        count = _stage_package(Path(unitypackage), Path(td), plan)
        _check_companions(plan, Path(unity_project))
        _copy_companions(plan, Path(unity_project))
        return count


def _conflict(path, first, second):
    raise ValueError(f"Companion conflict at {path}: {first} and {second} differ. "
                     "Inspect both files and their GUIDs. Select one package with prep --companion "
                     "or resolve the paths in separate copies before retrying.")


def _stage_package(unitypackage, td, plan):
    """Keep asset and metadata files in scratch until all purchases agree."""
    td.mkdir(exist_ok=True)
    with tarfile.open(unitypackage, "r:gz") as tf:
        tf.extractall(td, members=[m for m in tf.getmembers() if _safe_tar_member(m)])
    # Inspect the exact paths that would be copied before writing any project files.
    entries: list[tuple[Path, Path]] = []
    for guid_dir in td.iterdir():
        if not guid_dir.is_dir():
            continue
        pathname_file = guid_dir / "pathname"
        if not pathname_file.exists():
            continue
        try:
            rel = pathname_file.read_text(encoding="utf-8").strip().splitlines()[0]
        except Exception:
            continue
        rel = rel.replace("\\", "/")
        # Strip "Assets/" prefix if present (it usually is)
        if rel.lower().startswith("assets/"):
            rel = rel[len("Assets/"):]
        target = Path("Assets") / rel
        if not rel or Path(rel).anchor or ".." in target.parts or target == Path("Assets"):
            print(f"[unity_runner] skipping unsafe package path {rel!r} in {unitypackage.name}")
            continue
        entries.append((guid_dir, target))
    bundled = bundled_installs([
        target.relative_to("Assets").as_posix()
        for _, target in entries
    ])
    if bundled:
        folders = ", ".join("Assets/" + entry["prefix"] for entry in bundled)
        print(f"[unity_runner] skipped {unitypackage.name}: bundled install in {folders}. "
              "Inspect and strip it before selecting the package with prep --companion.")
        return 0
    count = 0
    for guid_dir, target in entries:
        for suffix in ("", ".meta"):
            src = guid_dir / ("asset" + suffix)
            if not src.is_file():
                continue
            dest = target.with_name(target.name + suffix)
            if dest in plan:
                previous, package = plan[dest]
                if _digest(previous) != _digest(src):
                    _conflict(dest, package, unitypackage)
            else:
                plan[dest] = (src, unitypackage)
            if not suffix:
                count += 1
    return count


def _check_companions(plan, project, reuse_existing_materials=False, previous=None):
    if previous is None:
        try:
            args = json.loads(paths.args_file(project).read_text(encoding="utf-8-sig"))
            paths_used = args["companion_materials"]
            digests = args["material_package_sha256"]
            previous = dict(zip(paths_used, digests, strict=True))
        except (OSError, ValueError, KeyError, TypeError):
            previous = {}
    hashes, materials = {}, {}
    for path, (src, package) in plan.items():
        key = path.as_posix()
        target = _asset_target(project, key)
        if any(p in plan or (project / p).is_file() for p in path.parents):
            _conflict(path, package, "another asset or existing project file")
        if path.suffix.lower() == ".mat":
            if package not in hashes:
                hashes[package] = _digest(package)
            materials[key] = hashes[package]
        if not target.exists() or (target.is_file() and _digest(target) == _digest(src)):
            continue
        # Only material contents can change. Check the paired metadata before
        # allowing a repair or hand edit. A known package mismatch always wins.
        meta = path.with_name(path.name + ".meta")
        if key in materials and target.is_file() and meta in plan and plan[meta][1] == package:
            existing = _asset_target(project, meta.as_posix())
            original = plan[meta][0]
            if (existing.is_file() and _digest(existing) == _digest(original)
                    and re.search(rb"(?m)^guid: *[0-9a-fA-F]{32}[ \t]*\r?$", original.read_bytes())):
                if previous.get(key) == materials[key] or (key not in previous and reuse_existing_materials):
                    print(f"[prepare] Keeping existing material {key} (same package and GUID).")
                    continue
                if key not in previous:
                    raise ValueError(f"Companion conflict at {key}. Confirm the existing material came from "
                                     f"{package} before using unity_runner --reuse-existing-materials.")
        _conflict(path, package, "another asset or existing project file")
    return materials


def _copy_companions(plan, project):
    for path, (src, _) in plan.items():
        target = project / path
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)


def _apply_favorites_if_enabled(dst: Path) -> None:
    """Install the user's favorite VPM packages into a fresh clone when
    ``unity.favorites_on_clone`` is true in config.json. Off by default -
    clones inherit the base project's packages, so this only matters for
    favorites the base doesn't already carry. Never blocks the pipeline."""
    try:
        from . import config as _config
        if not _config.get_favorites_on_clone():
            return
        from . import favorites as _favorites
        summary = _favorites.apply(dst, on_line=lambda s: print(f"[prepare] {s}"))
        if summary["failed"]:
            print(f"[prepare] favorites: {len(summary['failed'])} failed (non-fatal)")
    except Exception as ex:
        print(f"[prepare] favorites skipped: {ex}")


# ---------------------------------------------------------------------------
# Prepare (everything before driving Unity)
# ---------------------------------------------------------------------------

def _infer_vendor(outfit_name: str) -> str:
    """Best-effort vendor name: metadata.json "vendor", else the vendor library
    matched against the original download's filename, else empty."""
    meta = paths.outfit_metadata_path(outfit_name)
    if not meta.is_file():
        return ""
    try:
        data = json.loads(meta.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    if data.get("vendor"):
        return str(data["vendor"])
    try:
        from . import vendor_lib
        match = vendor_lib.match(str(data.get("src_filename") or ""))
        return match.name if match else ""
    except Exception:
        return ""


def prepare(
    outfit_name: str,
    outfit_fbx: Path | str,
    *,
    mode: str = MODE_CLONE,
    project: Path | str | None = None,
    force: bool = False,
    graft_new_bones: bool = False,
    avatar_root_name: str = "",
    companion_sources=(),
    reuse_existing_materials: bool = False,
    allow_long_paths: bool = False,
    material_folder: str = "",
    profile: "profiles.Profile | None" = None,
) -> dict:
    """All file-IO work needed before driving Unity. Returns a small dict the
    caller (CLI, skill, pipeline) can pass through to the Unity step.

    Side effects:
        - clone: robocopy the base project -> <projects root>/<avatar name>/
        - install editor scripts at <project>/Assets/Editor/AvatarPipeline/
        - extract companion .unitypackages from the outfit archive/ into <project>/Assets/
        - write outfit_args.json (Library/AvatarPipeline/ + Temp/)
        - write the outfit manifest into <project>/Assets/AvatarPipeline/Manifests/
    """
    profile = profile or profiles.get_active_profile()
    dst = target_project(outfit_name, mode=mode, project=project, profile=profile)
    validate_wiring(dst, dict(scene_path=profile.unity_main_scene,
                              unity_outfit_import_dir=profile.unity_outfit_import_dir,
                              avatar_name=profile.avatar_name(outfit_name), outfit_name=outfit_name))
    fbx = Path(outfit_fbx)
    if not fbx.is_file():
        print(f"[prepare] warning: outfit FBX does not exist (yet): {fbx}")

    if material_folder:
        material_folder = material_folder.replace("\\", "/").rstrip("/")
        source = profile.require_unity() if mode == MODE_CLONE else dst
        if not _asset_target(source, material_folder).is_dir():
            raise ValueError("--material-folder must name an existing vendor folder under Assets/")

    selected, owners = {}, {}
    texture_folders = set()
    for source in companion_sources or [outfit_name]:
        name, _, renderers = source.partition("=") if companion_sources else (source, "", "")
        entry = paths.outfit_dir(name).resolve()
        if (not name or Path(name).name != name or entry.parent != paths.outfits_library().resolve()
                or (companion_sources and not paths.outfit_metadata_path(name).is_file())):
            raise ValueError(f"unknown companion source {name!r}. Run prep for this purchase first.")
        texture_folders.update(_texture_folders(name))
        packages = _discover_companion_unitypackages(name)
        metadata = prep.read_metadata(name)
        if companion_sources:
            recorded = metadata.get("selected_unitypackages")
            if isinstance(recorded, list) and set(recorded) != {p.name for p in packages}:
                raise ValueError(f"missing selected companion in {name!r}, check prep metadata")
        stem = Path(metadata.get("primary_fbx") or "").stem
        for package in packages:
            if not _is_within(package.resolve(), entry):
                raise ValueError("companion resolves outside its library entry")
            selected[package.resolve()] = package
            owners[package] = renderers or (name + "|" + stem if stem else name)

    with tempfile.TemporaryDirectory() as scratch:
        plan, companions = {}, []
        extracted_total = 0
        for i, pkg in enumerate(selected.values()):
            n = _stage_package(pkg, Path(scratch) / str(i), plan)
            extracted_total += n
            if n:
                companions.append(pkg)
        # A new clone inherits the template's assets. Detect conflicts even
        # before creating it, and check the actual destination before copying.
        inherited = None
        if mode == MODE_CLONE:
            inherited = _check_companions(plan, profile.require_unity(), reuse_existing_materials)
        excluded: list[str] = []
        packages_backfilled = False
        if mode == MODE_CLONE:
            folder = profile.unity_outfit_import_dir or profiles.DEFAULT_OUTFIT_IMPORT_DIR
            extra = [*plan, paths.ARGS_FILE_RELATIVE, LEGACY_TEMP_ARGS,
                     paths.MANIFEST_DIR_RELATIVE / (outfit_name + ".json"),
                     Path(folder) / (profile.avatar_name(outfit_name) + ".fbx")]
            extra.extend(paths.EDITOR_INSTALL_RELATIVE / p.relative_to(paths.UNITY_EDITOR_SCRIPTS)
                         for p in paths.UNITY_EDITOR_SCRIPTS.rglob("*.cs"))
            info = clone_project(outfit_name, force=force, profile=profile,
                                 extra_files=extra, allow_long_paths=allow_long_paths)
            dst = info["project"]
            excluded = info["excluded_duplicates"]
            packages_backfilled = info["packages_backfilled"]
        else:
            duplicates = find_duplicate_editor_scripts(dst)
            if duplicates:
                listing = "\n  ".join(str(d) for d in duplicates)
                raise RuntimeError(
                    "these scripts duplicate types the pipeline installs into "
                    f"{paths.EDITOR_INSTALL_RELATIVE.as_posix()} and would fail compilation (CS0101); "
                    f"delete them (or move them out of Assets/) first:\n  {listing}")
            if not (dst / profile.unity_main_scene).is_file():
                raise FileNotFoundError(
                    f"scene {profile.unity_main_scene} not found in {dst} (in-place mode opens the "
                    "profile's unity_main_scene)")
            if not avatar_root_name:
                print(f"[prepare] note: no --avatar-root given; the scene must hold exactly one avatar "
                      f"root, and Unity renames it to {profile.avatar_name(outfit_name)!r}")

        materials = _check_companions(plan, dst, reuse_existing_materials, inherited)
        _copy_companions(plan, dst)

    scripts = install_editor_scripts(dst)
    if mode == MODE_CLONE:
        _apply_favorites_if_enabled(dst)

    args_path = write_args_file(
        dst,
        outfit_name=outfit_name,
        outfit_fbx=fbx,
        profile=profile,
        avatar_root_name=avatar_root_name,
        companion_unitypackages=companions,
        texture_folders=texture_folders,
        companion_materials=sorted(materials),
        companion_material_owners=[owners[plan[Path(key)][1]] for key in sorted(materials)],
        material_package_sha256=[materials[key] for key in sorted(materials)],
        material_folder=material_folder,
        graft_new_bones=graft_new_bones,
        disable_other_outfit_toggles=(mode == MODE_CLONE),
    )

    # Register the outfit in the wired project's manifest folder. Idempotent -
    # re-runs refresh registeredOn + size but preserve hand-tuned fields
    # (fitTier, fitNotes, materialVariants, ...).
    manifest_path = None
    try:
        from . import manifest as _manifest
        manifest_path = _manifest.write_manifest(
            outfit_name,
            unity_project=dst,
            vendor=_infer_vendor(outfit_name),
            fbx_path=fbx,
        )
    except Exception as ex:  # never block the pipeline on a manifest write
        print(f"[prepare] manifest write skipped: {ex}")

    return {
        "mode": mode,
        "unity_project": str(dst),
        "args_file": str(args_path),
        "scene": profile.unity_main_scene,
        "execute_method": BATCH_METHOD,
        "menu_run": MENU_RUN,
        "editor_scripts": {
            "install_dir": str(scripts["install_dir"]),
            "copied": len(scripts["copied"]),
            "removed": len(scripts["removed"]),
        },
        "excluded_duplicates": excluded,
        "packages_backfilled": packages_backfilled,
        "extracted_companion_files": extracted_total,
        "texture_folders": sorted(texture_folders),
        "manifest_path": str(manifest_path) if manifest_path else None,
    }


def prepare_clone(outfit_name: str, outfit_fbx: Path | str, *, force: bool = False,
                  graft_new_bones: bool = False, avatar_root_name: str = "") -> dict:
    """:func:`prepare` in clone mode."""
    return prepare(outfit_name, outfit_fbx, mode=MODE_CLONE, force=force,
                   graft_new_bones=graft_new_bones, avatar_root_name=avatar_root_name)


def prepare_in_place(outfit_name: str, outfit_fbx: Path | str, project: Path | str, *,
                     graft_new_bones: bool = False, avatar_root_name: str = "") -> dict:
    """:func:`prepare` in in-place mode (existing project, no clone)."""
    return prepare(outfit_name, outfit_fbx, mode=MODE_IN_PLACE, project=project,
                   graft_new_bones=graft_new_bones, avatar_root_name=avatar_root_name)


def _main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(
        prog="run.py unity_runner",
        description="Prepare a Unity project for an outfit (clone or in-place).")
    ap.add_argument("outfit_name", nargs="?")
    ap.add_argument("outfit_fbx", nargs="?")
    ap.add_argument("--mode", choices=MODES, default=MODE_CLONE,
                    help="clone the base project (default) or use --project as-is")
    ap.add_argument("--project", help="existing Unity project for --mode in-place")
    ap.add_argument("--avatar-root", default="",
                    help="avatar root GameObject to wire (keeps its name; needed when the scene "
                         "has several roots)")
    ap.add_argument("--force", action="store_true",
                    help="clone mode: delete and re-clone an existing project")
    ap.add_argument("--allow-long-paths", action="store_true",
                    help="accept Unity import risk for clone paths of 260 or more characters")
    ap.add_argument("--graft-new-bones", action="store_true",
                    help="graft the outfit's extra bones onto the avatar (checkpoint flow)")
    ap.add_argument("--reuse-existing-materials", action="store_true",
                    help="confirm unrecorded edited materials came from the selected packages (matching GUID required)")
    ap.add_argument("--material-folder", default="", metavar="Assets/FOLDER",
                    help="also match materials in this hand-imported vendor folder and its subfolders")
    ap.add_argument("--companion-source", action="append", default=[], metavar="NAME[=RENDERER]",
                    help="read selected packages from this prep entry, optionally naming its renderer (repeat per purchase)")
    ap.add_argument("--refresh-base", action="store_true",
                    help="reinstall current editor scripts into the BASE project and exit")
    args = ap.parse_args(argv)
    try:
        if args.refresh_base:
            refresh_base_editor_scripts()
            return 0
        if not args.outfit_name or not args.outfit_fbx:
            ap.error("outfit_name and outfit_fbx are required (or use --refresh-base)")
        info = prepare(args.outfit_name, Path(args.outfit_fbx), mode=args.mode,
                       project=args.project, force=args.force, companion_sources=args.companion_source,
                       reuse_existing_materials=args.reuse_existing_materials,
                       material_folder=args.material_folder, allow_long_paths=args.allow_long_paths,
                       graft_new_bones=args.graft_new_bones, avatar_root_name=args.avatar_root)
    except (FileNotFoundError, FileExistsError, ValueError, RuntimeError, profiles.ProfileError) as e:
        print(f"ERROR: {e}")
        return 1
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(_main())
