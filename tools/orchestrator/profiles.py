# SPDX-License-Identifier: GPL-3.0-or-later
"""Avatar profiles: one JSON per base avatar, plus exe resolution and validation.

Each profile is a JSON file at ``<home>/profiles/<Name>.json`` that describes
one base avatar (Blender source, Unity project, mesh names, naming template,
fit preferences, etc). The active profile name is stored in
``<home>/active_profile`` (a single-line text file). ``<home>`` is
``AVATAR_PIPELINE_HOME`` or ``~/.avatar-pipeline``, resolved at call time.

Nothing is seeded: a fresh install has no profile until the user runs::

    python tools/run.py profiles init ExampleBase --base-blend D:/Avatars/ExampleBase/ExampleBase.blend \
        --unity-base-project D:/VRChatProjects/ExampleBase \
        --unity-scene Assets/ExampleBase/ExampleBase.unity --projects-root D:/VRChatProjects

The first profile created becomes the active one.

Public API:
    - ``Profile`` (frozen dataclass)
    - ``load_profile(name)`` / ``save_profile(profile)`` / ``list_profiles()``
    - ``get_active_profile()`` / ``get_active_profile_name()`` /
      ``active_profile_name()`` (None instead of raising) /
      ``set_active_profile(name)``
    - ``validate_profile(profile)`` -> list of ``ProfileIssue``
    - ``resolve_blender_exe(profile)`` / ``resolve_unity_exe(profile)``

CLI::

    python tools/run.py profiles list | show [name] | use <name> | init <name> ... | validate [name]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import string
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fit_help import HelpArgumentParser, emit_error

from . import run_py_command
from . import config as _config


# ---------------------------------------------------------------------------
# Storage layout (resolved at call time)
# ---------------------------------------------------------------------------

def profiles_dir() -> Path:
    return _config.home_dir() / "profiles"


def active_profile_file() -> Path:
    return _config.home_dir() / "active_profile"


def profile_path(name: str) -> Path:
    return profiles_dir() / f"{name}.json"


# Documented defaults only - every Blender/Unity stage receives the names
# from the profile, never from these constants directly.
DEFAULT_BODY_MESH = "Body"
DEFAULT_ARMATURE = "Armature"
DEFAULT_FACE_MESH = "Face"
DEFAULT_OUTFIT_IMPORT_DIR = "Assets/AvatarPipeline/Outfits"
DEFAULT_NAMING_TEMPLATE = "{name}{outfit}"

BLENDER_EXE_ENV = "AVATAR_PIPELINE_BLENDER_EXE"
UNITY_EXE_ENV = "AVATAR_PIPELINE_UNITY_EXE"

# Profile names double as file names and usually as the prefix of clone
# folder names, so keep them to characters that are safe everywhere.
PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

_REQUIRED_FIELDS = (
    "name",
    "blender_base_blend",
    "outfit_naming_template",
)

_INVALID_PATH_CHARS = set('<>:"/\\|?*')


class ProfileError(ValueError):
    """A profile is missing, unreadable or structurally invalid."""


class NoActiveProfileError(ProfileError):
    """No active profile has been chosen yet."""


# ---------------------------------------------------------------------------
# Profile dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Profile:
    """A single avatar profile.

    Path-shaped fields are stored as :class:`pathlib.Path`; optional ones are
    ``None`` when the JSON holds an empty string. The
    ``outfit_naming_template`` uses ``{outfit}`` as the placeholder for the
    outfit name and may use ``{name}`` for the profile name (e.g.
    ``"ExampleBase{outfit}"`` -> ``"ExampleBaseExampleOutfit"``).

    ``blender_exe`` / ``unity_exe`` are optional pins; when empty the
    standalone runners (``run_blender`` / ``run_unity``) auto-detect installs
    and drive both apps via ``--background`` / ``-batchmode`` without MCP.
    """

    name: str
    blender_base_blend: Path
    unity_base_project: Path | None
    unity_main_scene: str
    unity_projects_root: Path | None
    outfit_naming_template: str
    blender_body_mesh: str = DEFAULT_BODY_MESH
    blender_armature: str = DEFAULT_ARMATURE
    blender_face_mesh: str = DEFAULT_FACE_MESH
    blender_output_dir: Path | None = None
    unity_outfit_import_dir: str = DEFAULT_OUTFIT_IMPORT_DIR
    physbone_reference_scene: Path | None = None
    fit_preferences: dict[str, Any] = field(default_factory=dict)
    blender_exe: Path | None = None
    unity_exe: Path | None = None

    # ---- derived helpers ----------------------------------------------

    @property
    def blender_base_dir(self) -> Path:
        """Directory containing the base ``.blend``."""
        return self.blender_base_blend.parent

    @property
    def output_dir(self) -> Path:
        """Where Blender outputs land: ``blender_output_dir`` when set, else
        the folder of the base ``.blend``."""
        return self.blender_output_dir or self.blender_base_dir

    def require_unity(self, *, scene: bool = True) -> Path:
        """Return the configured Unity template or explain how to enable Unity stages."""
        missing = []
        if self.unity_base_project is None:
            missing.append("unity_base_project")
        if scene and not self.unity_main_scene:
            missing.append("unity_main_scene")
        if missing:
            raise ProfileError(
                f"Unity is not configured for profile {self.name!r}. Set "
                f"{', '.join(missing)} in {profile_path(self.name)} before running this Unity stage."
            )
        return self.unity_base_project

    def avatar_name(self, outfit_name: str) -> str:
        return self.outfit_naming_template.format(outfit=outfit_name, name=self.name)

    def project_name_pattern(self) -> re.Pattern[str]:
        """Regex matching folder names produced by the naming template.

        Used to discover per-outfit clone projects without assuming the
        template is ``<prefix>{outfit}`` (a suffix template works too).
        """
        return _template_regex(self.outfit_naming_template, self.name)

    def outfit_from_project_name(self, folder_name: str) -> str | None:
        """Return the outfit name encoded in a clone folder name, or None."""
        m = self.project_name_pattern().match(folder_name)
        if not m:
            return None
        outfit = m.group("outfit") if "outfit" in m.groupdict() else ""
        return outfit or None

    def to_dict(self) -> dict[str, Any]:
        def _p(p: Path | None) -> str:
            return p.as_posix() if p else ""

        return {
            "name": self.name,
            "blender_base_blend": _p(self.blender_base_blend),
            "blender_body_mesh": self.blender_body_mesh,
            "blender_armature": self.blender_armature,
            "blender_face_mesh": self.blender_face_mesh,
            "blender_output_dir": _p(self.blender_output_dir),
            "unity_base_project": _p(self.unity_base_project),
            "unity_main_scene": self.unity_main_scene,
            "unity_outfit_import_dir": self.unity_outfit_import_dir,
            "unity_projects_root": _p(self.unity_projects_root),
            "outfit_naming_template": self.outfit_naming_template,
            "physbone_reference_scene": _p(self.physbone_reference_scene),
            "fit_preferences": dict(self.fit_preferences),
            "blender_exe": _p(self.blender_exe),
            "unity_exe": _p(self.unity_exe),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Profile":
        if not isinstance(data, dict):
            raise ProfileError("profile JSON top-level must be an object")
        missing = [k for k in _REQUIRED_FIELDS if not str(data.get(k) or "").strip()]
        if missing:
            raise ProfileError(f"profile is missing required field(s): {', '.join(missing)}")

        def _text(key: str, default: str) -> str:
            # Empty strings mean "use the default" (documented schema rule).
            v = data.get(key)
            text = str(v).strip() if v is not None else ""
            return text or default

        def _opt_path(key: str) -> Path | None:
            v = data.get(key)
            return Path(str(v).strip()) if v and str(v).strip() else None

        fit_prefs = data.get("fit_preferences") or {}
        if not isinstance(fit_prefs, dict):
            raise ProfileError("fit_preferences must be an object")

        return cls(
            name=str(data["name"]).strip(),
            blender_base_blend=Path(str(data["blender_base_blend"]).strip()),
            unity_base_project=_opt_path("unity_base_project"),
            unity_main_scene=_text("unity_main_scene", "").replace("\\", "/"),
            unity_projects_root=_opt_path("unity_projects_root"),
            outfit_naming_template=str(data["outfit_naming_template"]),
            blender_body_mesh=_text("blender_body_mesh", DEFAULT_BODY_MESH),
            blender_armature=_text("blender_armature", DEFAULT_ARMATURE),
            blender_face_mesh=_text("blender_face_mesh", DEFAULT_FACE_MESH),
            blender_output_dir=_opt_path("blender_output_dir"),
            unity_outfit_import_dir=_text(
                "unity_outfit_import_dir", DEFAULT_OUTFIT_IMPORT_DIR).replace("\\", "/"),
            physbone_reference_scene=_opt_path("physbone_reference_scene"),
            fit_preferences=dict(fit_prefs),
            blender_exe=_opt_path("blender_exe"),
            unity_exe=_opt_path("unity_exe"),
        )


def _template_fields(template: str) -> list[str]:
    """Placeholder names used in a naming template (raises ValueError on
    unbalanced braces)."""
    return [f for _lit, f, _spec, _conv in string.Formatter().parse(template) if f is not None]


def _template_regex(template: str, profile_name: str) -> re.Pattern[str]:
    parts: list[str] = []
    seen_outfit = False
    for literal, fld, _spec, _conv in string.Formatter().parse(template):
        parts.append(re.escape(literal))
        if fld is None:
            continue
        if fld == "outfit":
            parts.append("(?P=outfit)" if seen_outfit else "(?P<outfit>.+)")
            seen_outfit = True
        elif fld == "name":
            parts.append(re.escape(profile_name))
        else:
            raise ValueError(f"unknown placeholder {{{fld}}} in naming template {template!r}")
    return re.compile("^" + "".join(parts) + "$")


# ---------------------------------------------------------------------------
# Executable auto-detection (Windows install locations)
# ---------------------------------------------------------------------------

def _program_files_dirs() -> list[Path]:
    dirs: list[Path] = []
    for var, fallback in (("ProgramFiles", "C:/Program Files"),
                          ("ProgramFiles(x86)", "C:/Program Files (x86)")):
        p = Path(os.environ.get(var) or fallback)
        if p not in dirs:
            dirs.append(p)
    return dirs


def _blender_install_roots() -> list[Path]:
    return [pf / "Blender Foundation" for pf in _program_files_dirs()]


def _unity_editor_roots() -> list[Path]:
    return [pf / "Unity" / "Hub" / "Editor" for pf in _program_files_dirs()]


def _blender_dir_version(p: Path) -> tuple[int, int]:
    m = re.search(r"(\d+)\.(\d+)", p.parent.name)  # "Blender 5.0" -> (5, 0)
    return (int(m.group(1)), int(m.group(2))) if m else (-1, -1)


def _find_blender_exe() -> Path | None:
    """Scan the Program Files install locations for Blender and return the
    highest-versioned install. Pin a specific version via the profile's
    ``blender_exe`` or the ``AVATAR_PIPELINE_BLENDER_EXE`` env var instead of
    relying on detection order (Steam/portable installs are not scanned).
    """
    candidates: list[Path] = []
    for root in _blender_install_roots():
        if not root.is_dir():
            continue
        for sub in root.iterdir():
            exe = sub / "blender.exe"
            if exe.is_file():
                candidates.append(exe)
    if not candidates:
        return None
    return max(candidates, key=_blender_dir_version)


def resolve_blender_exe(profile: "Profile | None" = None) -> Path | None:
    """Resolve which Blender to launch.

    Order: ``AVATAR_PIPELINE_BLENDER_EXE`` env var (one-off overrides / A-B
    testing a new Blender without touching the profile) > the profile's
    ``blender_exe`` > newest install under Program Files.
    """
    env = os.environ.get(BLENDER_EXE_ENV, "").strip()
    if env:
        return Path(env)
    if profile is not None and profile.blender_exe:
        return profile.blender_exe
    return _find_blender_exe()


def read_project_unity_version(project_path: Path) -> str | None:
    """Parse ``<project>/ProjectSettings/ProjectVersion.txt`` for the editor
    version (e.g. ``"2022.3.22f1"``). Returns None if not found."""
    pv = Path(project_path) / "ProjectSettings" / "ProjectVersion.txt"
    if not pv.is_file():
        return None
    try:
        for line in pv.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if line.startswith("m_EditorVersion:"):
                return line.split(":", 1)[1].strip() or None
    except OSError:
        pass
    return None


_UNITY_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+[a-z]\d+$")


def unity_exe_version(exe: Path | None) -> str | None:
    """Editor version implied by a Hub-layout path
    (``.../Hub/Editor/<version>/Editor/Unity.exe``), or None."""
    if not exe:
        return None
    name = Path(exe).parent.parent.name
    return name if _UNITY_VERSION_RE.match(name) else None


def _find_unity_exe(project_hint: Path | None = None) -> Path | None:
    """Scan Unity Hub installs.

    Preference order:
        1. Exact match for the project's ``m_EditorVersion`` (if hint given).
        2. Highest 2022.3.x install - the VRChat SDK targets 2022.3.
        3. Anything else as a last resort.
    """
    candidates: list[Path] = []
    for root in _unity_editor_roots():
        if not root.is_dir():
            continue
        for sub in root.iterdir():
            exe = sub / "Editor" / "Unity.exe"
            if exe.is_file():
                candidates.append(exe)
    if not candidates:
        return None

    if project_hint:
        target = read_project_unity_version(project_hint)
        if target:
            for c in candidates:
                if c.parent.parent.name == target:
                    return c

    def _tier(p: Path) -> int:
        name = p.parent.parent.name  # e.g. "2022.3.22f1", "6000.2.10f1"
        if name.startswith("2022.3."):
            return 0
        if name.startswith("2022."):
            return 1
        return 2

    candidates.sort(key=lambda p: p.parent.parent.name, reverse=True)
    candidates.sort(key=_tier)  # stable: 2022.3 first
    return candidates[0]


def resolve_unity_exe(profile: "Profile | None" = None,
                      project_hint: Path | None = None) -> Path | None:
    """Resolve which Unity editor to launch.

    Order: ``AVATAR_PIPELINE_UNITY_EXE`` env var > the profile's ``unity_exe``
    > the Hub install matching ``project_hint``'s ProjectVersion.txt (the
    profile's base project when no hint is given).
    """
    env = os.environ.get(UNITY_EXE_ENV, "").strip()
    if env:
        return Path(env)
    if profile is not None and profile.unity_exe:
        return profile.unity_exe
    hint = project_hint or (profile.unity_base_project if profile is not None else None)
    return _find_unity_exe(project_hint=hint)


# ---------------------------------------------------------------------------
# Storage API
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> Any:
    # utf-8-sig: profiles are hand-edited, and Windows PowerShell 5.1 /
    # Notepad happily write a BOM that plain utf-8 decoding rejects.
    return json.loads(path.read_text(encoding="utf-8-sig"))


def list_profiles() -> list[str]:
    """Return profile names (filename stems), sorted. Creates nothing."""
    d = profiles_dir()
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.json"))


def load_profile(name: str) -> Profile:
    """Load a profile by name.

    Raises :class:`FileNotFoundError` if missing and :class:`ProfileError`
    if the file is unreadable or structurally invalid.
    """
    path = profile_path(name)
    if not path.is_file():
        raise FileNotFoundError(
            f"Profile not found: {path} "
            f"(available: {', '.join(list_profiles()) or 'none'})")
    try:
        data = _read_json(path)
    except (OSError, json.JSONDecodeError) as e:
        raise ProfileError(f"cannot read profile {path}: {e}") from e
    try:
        return Profile.from_dict(data)
    except ProfileError as e:
        raise ProfileError(f"{path}: {e}") from e


def save_profile(profile: Profile) -> Path:
    """Write ``profile`` to ``<home>/profiles/<name>.json``. Returns the path."""
    path = profile_path(profile.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


def active_profile_name() -> str | None:
    """Return the active profile name, or None when none is set."""
    f = active_profile_file()
    if not f.is_file():
        return None
    try:
        name = f.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    return name or None


def get_active_profile_name() -> str:
    """Return the active profile name or raise :class:`NoActiveProfileError`
    with the command that fixes it."""
    name = active_profile_name()
    if name:
        return name
    available = list_profiles()
    if available:
        hint = (f"choose one with: {run_py_command()} profiles use <name> "
                f"(available: {', '.join(available)})")
    else:
        hint = (f"create one with: {run_py_command()} profiles init <Name> --base-blend <file.blend> "
                "--unity-base-project <project> --unity-scene Assets/<...>.unity --projects-root <folder>")
    raise NoActiveProfileError(f"No active avatar profile. {hint}")


def get_active_profile() -> Profile:
    """Resolve and load the currently-active profile."""
    return load_profile(get_active_profile_name())


def set_active_profile(name: str) -> None:
    """Mark ``name`` as active. Validates that the profile exists first."""
    path = profile_path(name)
    if not path.is_file():
        raise FileNotFoundError(
            f"Cannot activate unknown profile {name!r} (no {path}; "
            f"available: {', '.join(list_profiles()) or 'none'})")
    f = active_profile_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(name, encoding="utf-8")


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ProfileIssue:
    level: str   # "error" | "warning"
    field: str
    message: str

    def __str__(self) -> str:
        tag = "ERROR" if self.level == "error" else "WARN"
        return f"{tag}: {self.field}: {self.message}"


def _is_within(child: Path, parent: Path) -> bool:
    c = os.path.normcase(os.path.abspath(str(child)))
    p = os.path.normcase(os.path.abspath(str(parent)))
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:  # different drives
        return False


def validate_profile(profile: Profile) -> list[ProfileIssue]:
    """Check a profile against the filesystem. Errors block pipeline runs;
    warnings are things that work but deserve a look."""
    issues: list[ProfileIssue] = []

    def err(fld: str, msg: str) -> None:
        issues.append(ProfileIssue("error", fld, msg))

    def warn(fld: str, msg: str) -> None:
        issues.append(ProfileIssue("warning", fld, msg))

    if not PROFILE_NAME_RE.match(profile.name):
        err("name", f"{profile.name!r} must use letters, digits, '_', '-' or '.' only")

    blend = profile.blender_base_blend
    if blend.suffix.lower() != ".blend":
        err("blender_base_blend", f"not a .blend file: {blend}")
    elif not blend.is_file():
        err("blender_base_blend", f"file not found: {blend}")

    for fld in ("blender_body_mesh", "blender_armature", "blender_face_mesh"):
        if not str(getattr(profile, fld)).strip():
            err(fld, "must not be empty")

    if profile.blender_output_dir is not None:
        if not profile.blender_output_dir.is_absolute():
            err("blender_output_dir", f"must be an absolute folder path: {profile.blender_output_dir}")
        elif not profile.blender_output_dir.is_dir():
            warn("blender_output_dir", f"folder does not exist yet (created on first run): "
                                       f"{profile.blender_output_dir}")

    proj = profile.unity_base_project
    proj_ok = proj is not None and proj.is_dir()
    if proj is not None:
        if not proj_ok:
            err("unity_base_project", f"folder not found: {proj}")
        else:
            if not (proj / "Assets").is_dir():
                err("unity_base_project", f"not a Unity project (no Assets/ folder): {proj}")
            if read_project_unity_version(proj) is None:
                err("unity_base_project",
                    f"no ProjectSettings/ProjectVersion.txt (open the project in Unity once): {proj}")

    scene = profile.unity_main_scene
    if scene:
        if not scene.startswith("Assets/") or not scene.lower().endswith(".unity"):
            err("unity_main_scene",
                f"must be a project-relative scene path like Assets/ExampleBase/ExampleBase.unity (got {scene!r})")
        elif proj_ok and not (proj / scene).is_file():
            err("unity_main_scene", f"scene not found in the base project: {proj / scene}")

    imp = profile.unity_outfit_import_dir
    if not (imp == "Assets" or imp.startswith("Assets/")) or ".." in imp.split("/"):
        err("unity_outfit_import_dir", f"must be a folder under Assets/ (got {imp!r})")

    root = profile.unity_projects_root
    if root is not None:
        if not root.is_absolute():
            err("unity_projects_root", f"must be an absolute folder path: {root}")
        else:
            if not root.is_dir():
                warn("unity_projects_root", f"folder does not exist yet (clone mode creates it): {root}")
            if proj is not None and _is_within(root, proj):
                err("unity_projects_root",
                    "must not be inside unity_base_project (a clone would copy itself)")

    template = profile.outfit_naming_template
    try:
        fields = _template_fields(template)
    except ValueError as e:
        err("outfit_naming_template", f"invalid template {template!r}: {e}")
        fields = None
    if fields is not None:
        unknown = sorted({f for f in fields if f not in ("outfit", "name")})
        if unknown:
            err("outfit_naming_template",
                f"unknown placeholder(s) {', '.join('{' + u + '}' for u in unknown)}; "
                "use {outfit} and optionally {name}")
        elif "outfit" not in fields:
            err("outfit_naming_template", f"must contain {{outfit}} (got {template!r})")
        else:
            sample = profile.avatar_name("ExampleOutfit")
            if any(c in _INVALID_PATH_CHARS for c in sample):
                err("outfit_naming_template",
                    f"produces an invalid folder name: {sample!r}")
            elif all(f == "outfit" for f in fields) and not template.replace("{outfit}", ""):
                warn("outfit_naming_template",
                     "has no fixed text, so clone folders are indistinguishable from "
                     "other projects in unity_projects_root")

    if profile.physbone_reference_scene is not None and not profile.physbone_reference_scene.is_file():
        warn("physbone_reference_scene", f"file not found: {profile.physbone_reference_scene}")

    for fld in ("blender_exe", "unity_exe"):
        exe = getattr(profile, fld)
        if exe is not None and not exe.is_file():
            err(fld, f"file not found: {exe} (leave empty to auto-detect)")

    return issues


def has_errors(issues: list[ProfileIssue]) -> bool:
    return any(i.level == "error" for i in issues)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _abs_posix(p: str) -> str:
    return Path(os.path.abspath(os.path.expanduser(p))).as_posix()


def _normalize_scene(scene: str, base_project: str) -> str:
    """Accept either ``Assets/...`` or an absolute path inside the project."""
    s = scene.strip().replace("\\", "/")
    if os.path.isabs(s):
        base = Path(base_project)
        cand = Path(os.path.abspath(s))
        if _is_within(cand, base):
            return Path(os.path.relpath(cand, base)).as_posix()
    return s


def _print_issues(issues: list[ProfileIssue]) -> None:
    for issue in issues:
        print(f"  {issue}")


def _cmd_list() -> int:
    names = list_profiles()
    if not names:
        print(f"no profiles yet in {profiles_dir()}")
        print(f"create one: {run_py_command()} profiles init <Name> --base-blend <file.blend>")
        return 0
    active = active_profile_name()
    print(f"profiles in {profiles_dir()}:")
    for n in names:
        marker = "*" if n == active else " "
        print(f"{marker} {n}{'  (active)' if n == active else ''}")
    if active and active not in names:
        print(f"warning: active_profile points at missing profile {active!r}")
    return 0


def _cmd_show(name: str | None) -> int:
    try:
        target = name or get_active_profile_name()
        profile = load_profile(target)
    except (FileNotFoundError, ProfileError) as e:
        emit_error("profiles", e)
        return 1
    print(json.dumps(profile.to_dict(), indent=2))
    return 0


def _cmd_use(name: str) -> int:
    try:
        set_active_profile(name)
    except FileNotFoundError as e:
        emit_error("profiles", e)
        return 1
    print(f"active profile: {name}")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    name = args.name
    if not PROFILE_NAME_RE.match(name):
        emit_error("profiles", f"profile name {name!r} must use letters, digits, '_', '-' or '.' only")
        return 1
    path = profile_path(name)
    if path.exists():
        emit_error("profiles", f"profile {name!r} already exists: {path}")
        print("  edit that file, or choose another name")
        return 1

    base_project = _abs_posix(args.unity_base_project) if args.unity_base_project else ""
    if args.unity_scene and os.path.isabs(args.unity_scene) and not base_project:
        emit_error("profiles", "an absolute --unity-scene needs --unity-base-project")
        return 1
    data = {
        "name": name,
        "blender_base_blend": _abs_posix(args.base_blend),
        "blender_body_mesh": args.body_mesh,
        "blender_armature": args.armature,
        "blender_face_mesh": args.face_mesh,
        "blender_output_dir": "",
        "unity_base_project": base_project,
        "unity_main_scene": _normalize_scene(args.unity_scene, base_project) if args.unity_scene else "",
        "unity_outfit_import_dir": DEFAULT_OUTFIT_IMPORT_DIR,
        "unity_projects_root": _abs_posix(args.projects_root) if args.projects_root else "",
        # {name} is expanded now so the stored template reads literally.
        "outfit_naming_template": args.naming_template.replace("{name}", name),
        "physbone_reference_scene": "",
        "fit_preferences": {"default_style": "default"},
        "blender_exe": "",
        "unity_exe": "",
    }
    try:
        profile = Profile.from_dict(data)
    except ProfileError as e:
        emit_error("profiles", e)
        return 1

    if args.no_validate:
        issues: list[ProfileIssue] = []
    else:
        issues = validate_profile(profile)
        if has_errors(issues):
            emit_error("profiles", f"profile {name!r} was NOT written - "
                       + " | ".join(str(issue) for issue in issues if issue.level == "error"))
            _print_issues(issues)
            return 1

    written = save_profile(profile)
    print(f"wrote profile {name!r}: {written}")
    if issues:
        _print_issues(issues)
    active = active_profile_name()
    if not active or not profile_path(active).is_file():
        set_active_profile(name)
        print(f"active profile: {name}")
    else:
        print(f"active profile is still {active!r} (switch: {run_py_command()} profiles use {name})")
    print(f"next: {run_py_command()} doctor")
    return 0


def _cmd_validate(name: str | None) -> int:
    try:
        target = name or get_active_profile_name()
        profile = load_profile(target)
    except (FileNotFoundError, ProfileError) as e:
        emit_error("profiles", e)
        return 1
    issues = validate_profile(profile)
    errors = [i for i in issues if i.level == "error"]
    warnings = [i for i in issues if i.level != "error"]
    _print_issues(issues)
    if errors:
        emit_error("profiles", f"profile {target!r}: {len(errors)} error(s), {len(warnings)} warning(s) "
                   f"- edit {profile_path(target)}. " + " | ".join(str(issue) for issue in errors))
        return 1
    print(f"profile {target!r}: OK ({len(warnings)} warning(s))")
    return 0


class ProfileArgumentParser(HelpArgumentParser):
    tool = "profiles"


def _build_parser() -> argparse.ArgumentParser:
    ap = ProfileArgumentParser(
        prog="run.py profiles",
        description="Manage avatar profiles (one JSON per base avatar).")
    sub = ap.add_subparsers(dest="cmd", metavar="{list,show,use,init,validate}",
                            parser_class=ProfileArgumentParser)

    sub.required = True

    sub.add_parser("list", help="list profiles and mark the active one")

    p_show = sub.add_parser("show", help="print a profile as JSON (default: active)")
    p_show.add_argument("name", nargs="?")

    p_use = sub.add_parser("use", help="make a profile the active one")
    p_use.add_argument("name")

    p_init = sub.add_parser("init", help="create a profile (validates paths first)")
    p_init.add_argument("name", help="profile name, e.g. ExampleBase")
    p_init.add_argument("--base-blend", required=True, help="base avatar .blend (never modified)")
    p_init.add_argument("--unity-base-project",
                        help="base Unity project folder (template for clones)")
    p_init.add_argument("--unity-scene",
                        help="scene path inside the project, e.g. Assets/ExampleBase/ExampleBase.unity")
    p_init.add_argument("--projects-root",
                        help="folder where per-outfit clone projects are created")
    p_init.add_argument("--body-mesh", default=DEFAULT_BODY_MESH)
    p_init.add_argument("--armature", default=DEFAULT_ARMATURE)
    p_init.add_argument("--face-mesh", default=DEFAULT_FACE_MESH)
    p_init.add_argument("--naming-template", default=DEFAULT_NAMING_TEMPLATE,
                        help="clone/avatar name template; {name} = profile name, "
                             "{outfit} = outfit name (default: %(default)s)")
    p_init.add_argument("--no-validate", action="store_true",
                        help="write the profile even if paths do not check out")

    p_val = sub.add_parser("validate", help="check a profile against disk (exit 1 on errors)")
    p_val.add_argument("name", nargs="?")
    return ap


def _main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return _dispatch(args)
    except (OSError, ProfileError) as exc:
        emit_error("profiles", exc)
        return 1


def _dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "list":
        return _cmd_list()
    if args.cmd == "show":
        return _cmd_show(args.name)
    if args.cmd == "use":
        return _cmd_use(args.name)
    if args.cmd == "init":
        return _cmd_init(args)
    if args.cmd == "validate":
        return _cmd_validate(args.name)
    return 2


if __name__ == "__main__":
    sys.exit(_main())
