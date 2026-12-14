# SPDX-License-Identifier: GPL-3.0-or-later
"""Workspace, user-data and per-profile path resolution for the pipeline.

Three kinds of paths live here:

- **Repo paths** (where the Blender and Unity scripts ship) - derived from
  ``__file__`` so the repo can live anywhere, including an installed plugin.
- **User-data paths** (home, ledger, PhysBone snapshots, outfit library,
  Downloads) - resolved from env vars / config at CALL time.
- **Per-profile paths** (Blender outputs, clone projects, manifests) -
  sourced from the **active avatar profile** (see :mod:`orchestrator.profiles`).

Env overrides (all optional)::

    AVATAR_PIPELINE_HOME           user-data home (default ~/.avatar-pipeline)
    AVATAR_PIPELINE_DOWNLOADS      where purchases land (default ~/Downloads)
    AVATAR_PIPELINE_LIBRARY        outfit library root (beats config library.outfits_dir)
    AVATAR_PIPELINE_PROJECTS_ROOT  clone destination root (beats profile unity_projects_root)

For convenience the legacy module-level names are still importable::

    from orchestrator.paths import UNITY_BASE_PROJECT

They are resolved lazily through a module-level ``__getattr__`` that reads
the active profile / environment each time, so switching profile or env
takes effect immediately without restarting the interpreter.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import config as _config
from . import profiles as _profiles

# ---------------------------------------------------------------------
# Repo paths (NOT per-avatar, never user data)
# ---------------------------------------------------------------------

TOOLS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS_DIR.parent
BLENDER_SCRIPTS = TOOLS_DIR / "blender"
# Mirrored into <project>/Assets/Editor/AvatarPipeline/ by unity_runner.
UNITY_EDITOR_SCRIPTS = TOOLS_DIR / "unity" / "Editor"

ARCHIVE_EXTS = {".zip", ".7z", ".rar"}
FBX_EXTS = {".fbx"}

DOWNLOADS_ENV = "AVATAR_PIPELINE_DOWNLOADS"
LIBRARY_ENV = "AVATAR_PIPELINE_LIBRARY"
PROJECTS_ROOT_ENV = "AVATAR_PIPELINE_PROJECTS_ROOT"

# Project-relative locations shared with the Unity editor scripts.
EDITOR_INSTALL_RELATIVE = Path("Assets") / "Editor" / "AvatarPipeline"
ARGS_FILE_RELATIVE = Path("Library") / "AvatarPipeline" / "outfit_args.json"
MANIFEST_DIR_RELATIVE = Path("Assets") / "AvatarPipeline" / "Manifests"


def _env_path(var: str) -> Path | None:
    val = os.environ.get(var, "").strip()
    return Path(os.path.abspath(os.path.expanduser(val))) if val else None


# ---------------------------------------------------------------------
# User-data paths
# ---------------------------------------------------------------------

def home() -> Path:
    """Pipeline user-data home (``AVATAR_PIPELINE_HOME`` or ``~/.avatar-pipeline``)."""
    return _config.home_dir()


def uploads_log() -> Path:
    """Append-only run ledger (see :mod:`orchestrator.state`)."""
    return home() / "uploads.jsonl"


def vendors_dir() -> Path:
    return home() / "vendors"


def physbone_snapshot_dir(profile_name: str | None = None) -> Path:
    """``<home>/physbone_snapshots/<profile>/``.

    The Unity PhysBone snapshot tool writes one JSON per avatar root here;
    unity_runner hands the matching file to every outfit run so new projects
    replay the base avatar's hand-tuned PhysBones.
    """
    name = profile_name or _profiles.get_active_profile_name()
    return home() / "physbone_snapshots" / name


def physbone_snapshot_path(avatar: str, profile_name: str | None = None) -> Path:
    """Return the snapshot JSON path for one avatar root of a profile.

    ``avatar`` = the GameObject name of the VRCAvatarDescriptor the snapshot
    was taken from (e.g. ``"MyAvatar"``).
    """
    return physbone_snapshot_dir(profile_name) / f"{avatar}.json"


def downloads_dir() -> Path:
    """Where purchased archives land: ``AVATAR_PIPELINE_DOWNLOADS`` > ``~/Downloads``."""
    return _env_path(DOWNLOADS_ENV) or (Path.home() / "Downloads")


def outfits_library() -> Path:
    """Outfit library root.

    ``AVATAR_PIPELINE_LIBRARY`` > config ``library.outfits_dir`` >
    ``~/Documents/AvatarPipeline/outfits``. The library holds purchased files,
    so it must stay outside any shared repo.
    """
    env = _env_path(LIBRARY_ENV)
    if env:
        return env
    configured = str(_config.get_library_config().get("outfits_dir") or "").strip()
    if configured:
        return Path(os.path.abspath(os.path.expanduser(configured)))
    return Path.home() / "Documents" / "AvatarPipeline" / "outfits"


# ---------------------------------------------------------------------
# Per-profile lookups (functions)
# ---------------------------------------------------------------------

def _profile(profile: "_profiles.Profile | None") -> "_profiles.Profile":
    return profile if profile is not None else _profiles.get_active_profile()


def avatar_name(outfit_name: str, profile: "_profiles.Profile | None" = None) -> str:
    """Compose the avatar/clone name for ``outfit_name`` using the profile's
    ``outfit_naming_template``."""
    return _profile(profile).avatar_name(outfit_name)


def blender_output_dir(profile: "_profiles.Profile | None" = None) -> Path:
    """Where Blender outputs land: profile ``blender_output_dir``, else the
    base .blend's folder. The base .blend itself is never overwritten."""
    return _profile(profile).output_dir


def blender_out_blend(outfit_name: str, profile: "_profiles.Profile | None" = None) -> Path:
    p = _profile(profile)
    return p.output_dir / f"{p.avatar_name(outfit_name)}.blend"


def blender_out_fbx(outfit_name: str, profile: "_profiles.Profile | None" = None) -> Path:
    p = _profile(profile)
    return p.output_dir / f"{p.avatar_name(outfit_name)}.fbx"


def unity_projects_root(profile: "_profiles.Profile | None" = None) -> Path:
    """Clone destination root: ``AVATAR_PIPELINE_PROJECTS_ROOT`` > profile."""
    override = _env_path(PROJECTS_ROOT_ENV)
    if override is not None:
        return override
    p = _profile(profile)
    root = p.unity_projects_root
    if root is None:
        raise _profiles.ProfileError(
            f"Unity clone destination is unset for {p.name!r}. Set unity_projects_root in "
            f"{_profiles.profile_path(p.name)} or set {PROJECTS_ROOT_ENV}."
        )
    return root


def unity_project_for(outfit_name: str, profile: "_profiles.Profile | None" = None) -> Path:
    """Per-outfit clone project folder (clone mode)."""
    p = _profile(profile)
    return unity_projects_root(p) / p.avatar_name(outfit_name)


def editor_install_dir(unity_project: Path) -> Path:
    return Path(unity_project) / EDITOR_INSTALL_RELATIVE


def args_file(unity_project: Path) -> Path:
    """Durable batch-args file the Unity pipeline reads (Library survives
    restarts; Unity may wipe Temp/ on open or recompile)."""
    return Path(unity_project) / ARGS_FILE_RELATIVE


def manifest_dir(unity_project: Path | None = None) -> Path:
    """Return the outfit-manifest directory for a Unity project.

    Defaults to the active profile's base project (read-only use); pipeline
    runs pass the project they wired so the base is never written to.
    """
    project = unity_project or _profiles.get_active_profile().require_unity(scene=False)
    return Path(project) / MANIFEST_DIR_RELATIVE


# ---------------------------------------------------------------------
# Outfit-library helpers
# ---------------------------------------------------------------------

def outfit_dir(outfit_name: str) -> Path:
    return outfits_library() / outfit_name


def outfit_archive_dir(outfit_name: str) -> Path:
    return outfit_dir(outfit_name) / "archive"


def outfit_extracted_dir(outfit_name: str) -> Path:
    return outfit_dir(outfit_name) / "extracted"


def outfit_exported_dir(outfit_name: str) -> Path:
    return outfit_dir(outfit_name) / "exported"


def outfit_metadata_path(outfit_name: str) -> Path:
    return outfit_dir(outfit_name) / "metadata.json"


# ---------------------------------------------------------------------
# Lazy module-level constants (per-profile / env passthrough)
# ---------------------------------------------------------------------
# Resolved on each access via __getattr__ so the active profile and the
# environment are consulted at use-time. Preserves the
# `from orchestrator.paths import UNITY_BASE_PROJECT` import style.

_LAZY_NAMES = {
    "HOME",
    "UPLOADS_LOG",
    "DOWNLOADS",
    "OUTFITS_LIBRARY",
    "BLENDER_BASE_BLEND",
    "BLENDER_BASE_DIR",
    "BLENDER_OUTPUT_DIR",
    "UNITY_BASE_PROJECT",
    "UNITY_PROJECTS_ROOT",
    "UNITY_MAIN_SCENE",
    "PHYSBONE_REFERENCE_SCENE",
    "MANIFEST_DIR",
}


def __getattr__(name: str):  # PEP 562
    if name == "HOME":
        return home()
    if name == "UPLOADS_LOG":
        return uploads_log()
    if name == "DOWNLOADS":
        return downloads_dir()
    if name == "OUTFITS_LIBRARY":
        return outfits_library()
    if name in _LAZY_NAMES:
        profile = _profiles.get_active_profile()
        if name == "BLENDER_BASE_BLEND":
            return profile.blender_base_blend
        if name == "BLENDER_BASE_DIR":
            return profile.blender_base_dir
        if name == "BLENDER_OUTPUT_DIR":
            return profile.output_dir
        if name == "UNITY_BASE_PROJECT":
            return profile.require_unity(scene=False)
        if name == "UNITY_PROJECTS_ROOT":
            return unity_projects_root(profile)
        if name == "UNITY_MAIN_SCENE":
            profile.require_unity()
            return profile.unity_main_scene
        if name == "PHYSBONE_REFERENCE_SCENE":
            return profile.physbone_reference_scene
        if name == "MANIFEST_DIR":
            return profile.require_unity(scene=False) / MANIFEST_DIR_RELATIVE
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _LAZY_NAMES)
