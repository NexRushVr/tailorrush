# SPDX-License-Identifier: GPL-3.0-or-later
"""Environment doctor: checks what the pipeline needs and says how to fix it.

CLI::

    python tools/run.py doctor [--profile NAME] [--json]

Prints one ``PASS`` / ``WARN`` / ``FAIL`` / ``INFO`` line per check; every
line that is not a PASS carries a fix hint. Exit code 1 when any check FAILs.

Checks: Python version, pipeline home writable, profile exists + validates,
base .blend exists, Blender resolves and ``--version`` runs, Elastic Clothing
Fit and Robust Weight Transfer add-ons installed for that Blender version,
Unity editor matches the base project's version, base project has the VRChat
Avatars SDK (and VRCFury), helper CLIs (vrc-get, 7-Zip, git), and whether
Claude Code has a Unity and a Blender MCP server registered. MCP detection
only reports server names - never commands, arguments, env values or tokens.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

from . import config as _config
from . import run_py_command
from . import favorites as _favorites
from . import paths
from . import prep as _prep
from . import profiles

PASS, WARN, FAIL, INFO = "PASS", "WARN", "FAIL", "INFO"
STATUSES = (PASS, WARN, FAIL, INFO)

MIN_PYTHON = (3, 10)
MIN_BLENDER = (4, 5)
BLENDER_VERSION_TIMEOUT_S = 60

EFIT_URL = "https://github.com/VRC-Staples/Elastic-Clothing-Fit"
RWT_URL = "https://jinxxy.com/SentFromSpaceVR/robust-weight-transfer"

VRCHAT_AVATARS_PACKAGE = "com.vrchat.avatars"
VRCFURY_PACKAGE = "com.vrcfury.vrcfury"

CHECK_IDS = (
    "python", "home", "profile", "base_blend", "blender",
    "blender_addon_efit", "blender_addon_rwt", "unity",
    "vpm_vrchat_avatars", "vpm_vrcfury",
    "vrc_get", "seven_zip", "git",
    "mcp_unity", "mcp_blender",
)


@dataclass
class Check:
    id: str
    status: str
    message: str
    hint: str = ""


# ---------------------------------------------------------------------------
# Patch points (tests replace these to stay hermetic)
# ---------------------------------------------------------------------------

def _which(name: str) -> str | None:
    return shutil.which(name)


def _run_blender_version(exe: Path, timeout_s: int) -> str:
    proc = subprocess.run([str(exe), "--version"], capture_output=True, text=True,
                          errors="replace", timeout=timeout_s)
    return (proc.stdout or "") + (proc.stderr or "")


def _blender_user_config_root() -> Path | None:
    appdata = os.environ.get("APPDATA", "").strip()
    return Path(appdata) / "Blender Foundation" / "Blender" if appdata else None


def _claude_config_file() -> Path:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return (Path(config_dir) if config_dir else Path.home()) / ".claude.json"


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _check_python() -> Check:
    v = sys.version_info
    text = f"Python {v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) < MIN_PYTHON:
        return Check("python", FAIL, f"{text} is too old",
                     "install Python 3.10 or newer from https://www.python.org/downloads/")
    return Check("python", PASS, text)


def _check_home() -> Check:
    home = _config.home_dir()
    try:
        home.mkdir(parents=True, exist_ok=True)
        probe = home / f".doctor-probe-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        return Check("home", FAIL, f"cannot write to {home}: {e}",
                     f"check folder permissions for the account running TailorRush and try from a normal "
                     f"PowerShell window if a sandbox blocks writes. Set {_config.HOME_ENV} to a "
                     "writable folder if needed.")
    return Check("home", PASS, f"{home} is writable")


def _check_profile(profile_name: str | None) -> tuple["profiles.Profile | None", Check]:
    run_py = run_py_command()
    init_hint = f"{run_py} profiles init <Name> --base-blend <file.blend>"
    name = profile_name or profiles.active_profile_name()
    if not name:
        available = profiles.list_profiles()
        if available:
            return None, Check("profile", FAIL, "no active profile",
                               f"{run_py} profiles use <name> (available: {', '.join(available)})")
        return None, Check("profile", FAIL, "no avatar profile yet", init_hint)
    try:
        profile = profiles.load_profile(name)
    except FileNotFoundError:
        available = profiles.list_profiles()
        return None, Check("profile", FAIL, f"profile {name!r} not found in {profiles.profiles_dir()}",
                           f"{run_py} profiles use <name> (available: {', '.join(available) or 'none'}) "
                           f"or {init_hint}")
    except profiles.ProfileError as e:
        return None, Check("profile", FAIL, str(e), f"fix or recreate {profiles.profile_path(name)}")

    issues = profiles.validate_profile(profile)
    errors = [i for i in issues if i.level == "error"]
    warnings = [i for i in issues if i.level != "error"]
    fix = f"{run_py} profiles validate {name}, then edit {profiles.profile_path(name)}"
    if errors:
        detail = "; ".join(f"{i.field}: {i.message}" for i in errors)
        return profile, Check("profile", FAIL, f"{name}: {len(errors)} error(s): {detail}", fix)
    if warnings:
        detail = "; ".join(f"{i.field}: {i.message}" for i in warnings)
        return profile, Check("profile", WARN, f"{name}: {len(warnings)} warning(s): {detail}", fix)
    return profile, Check("profile", PASS, f"{name} is valid")


def _check_base_blend(profile: "profiles.Profile") -> Check:
    blend = profile.blender_base_blend
    if blend.is_file():
        return Check("base_blend", PASS, str(blend))
    return Check("base_blend", FAIL, f"base .blend not found: {blend}",
                 f"fix blender_base_blend in {profiles.profile_path(profile.name)}")


_BLENDER_VERSION_RE = re.compile(r"Blender\s+(\d+)\.(\d+)(?:\.(\d+))?")


def _check_blender(profile: "profiles.Profile | None") -> tuple[Check, str | None]:
    """Returns (check, "X.Y" version or None)."""
    install_hint = (f"install Blender 4.5 LTS or 5.0 for the headless pipeline from https://www.blender.org/download/ "
                    f"into Program Files, or set {profiles.BLENDER_EXE_ENV} / blender_exe in the "
                    "profile (Steam and portable installs are not auto-detected)")
    exe = profiles.resolve_blender_exe(profile)
    if os.environ.get(profiles.BLENDER_EXE_ENV, "").strip():
        source = f"env {profiles.BLENDER_EXE_ENV}"
    elif profile is not None and profile.blender_exe:
        source = "profile blender_exe"
    else:
        source = "auto-detected"
    if not exe:
        return Check("blender", FAIL, "Blender not found", install_hint), None
    exe = Path(exe)
    if not exe.is_file():
        return Check("blender", FAIL, f"{source} points at a missing file: {exe}", install_hint), None
    try:
        out = _run_blender_version(exe, BLENDER_VERSION_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return Check("blender", FAIL, f"`{exe} --version` timed out after {BLENDER_VERSION_TIMEOUT_S}s",
                     "start Blender once by hand to see what blocks it"), None
    except OSError as e:
        return Check("blender", FAIL, f"cannot run {exe}: {e}", install_hint), None
    m = _BLENDER_VERSION_RE.search(out)
    if not m:
        return Check("blender", FAIL, f"`{exe} --version` did not report a Blender version",
                     install_hint), None
    major, minor = int(m.group(1)), int(m.group(2))
    xy = f"{major}.{minor}"
    if (major, minor) < MIN_BLENDER:
        return Check("blender", WARN, f"{m.group(0)} ({source}: {exe}) is older than 4.5",
                     "the pipeline is tested on Blender 4.5 and 5.x; " + install_hint), xy
    return Check("blender", PASS, f"{m.group(0)} ({source}: {exe})"), xy


_BL_INFO_NAME_RE = re.compile(r"""["']name["']\s*:\s*["']([^"']+)["']""")
_MANIFEST_NAME_RE = re.compile(r"""^\s*(?:name|id)\s*=\s*["']([^"']+)["']""", re.MULTILINE)
_EFIT_RE = re.compile(r"elastic[\s_-]*(?:clothing[\s_-]*)?fit", re.IGNORECASE)
_RWT_RE = re.compile(r"robust[\s_-]*weight[\s_-]*transfer", re.IGNORECASE)


def _head(f: Path, limit: int = 16384) -> str:
    try:
        with f.open("rb") as fh:
            return fh.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _addon_identity(p: Path) -> str:
    """Folder/file name plus the add-on's declared name(s)."""
    parts = [p.name]
    if p.is_dir():
        manifest = p / "blender_manifest.toml"
        if manifest.is_file():
            parts += _MANIFEST_NAME_RE.findall(_head(manifest))
        init = p / "__init__.py"
        if init.is_file():
            parts += _BL_INFO_NAME_RE.findall(_head(init))[:1]
    elif p.suffix.lower() == ".py":
        parts += _BL_INFO_NAME_RE.findall(_head(p))[:1]
    return " ".join(parts)


def find_blender_addons(version_xy: str, config_root: Path | None = None) -> dict[str, list[Path]]:
    """Locate Elastic Clothing Fit / Robust Weight Transfer for one Blender
    version under ``<config root>/<X.Y>/scripts/addons`` and
    ``<config root>/<X.Y>/extensions/*``."""
    found: dict[str, list[Path]] = {"efit": [], "rwt": []}
    root = config_root or _blender_user_config_root()
    if root is None:
        return found
    base = root / version_xy
    candidates: list[Path] = []
    addons = base / "scripts" / "addons"
    if addons.is_dir():
        candidates += list(addons.iterdir())
    extensions = base / "extensions"
    if extensions.is_dir():
        for repo in extensions.iterdir():
            if repo.is_dir():
                candidates += list(repo.iterdir())
    for c in candidates:
        if c.name.startswith(("_", ".")):
            continue
        ident = _addon_identity(c)
        if _EFIT_RE.search(ident):
            found["efit"].append(c)
        if _RWT_RE.search(ident):
            found["rwt"].append(c)
    return found


def _check_addons(version_xy: str | None) -> list[Check]:
    if not version_xy:
        return [Check("blender_addon_efit", INFO, "skipped: Blender version unknown",
                      "fix the blender check first"),
                Check("blender_addon_rwt", INFO, "skipped: Blender version unknown",
                      "fix the blender check first")]
    root = _blender_user_config_root()
    base = (root / version_xy) if root else None
    found = find_blender_addons(version_xy, root)
    out = []
    for key, cid, label, url in (("efit", "blender_addon_efit", "Elastic Clothing Fit", EFIT_URL),
                                 ("rwt", "blender_addon_rwt", "Robust Weight Transfer", RWT_URL)):
        if found[key]:
            out.append(Check(cid, PASS, f"{label} for Blender {version_xy}: {found[key][0]}"))
        else:
            where = str(base) if base else "the Blender user config folder (APPDATA not set)"
            out.append(Check(cid, WARN, f"{label} not found for Blender {version_xy} in {where}",
                             f"install it in Blender {version_xy} (Edit > Preferences > Add-ons > "
                             f"Install from Disk): {url}"))
    return out


def _check_unity(profile: "profiles.Profile") -> Check:
    project = profile.unity_base_project
    want = profiles.read_project_unity_version(project)
    exe = profiles.resolve_unity_exe(profile)
    install_hint = (f"install Unity {want or '2022.3 (the VRChat SDK editor version)'} with Unity Hub, "
                    f"or set {profiles.UNITY_EXE_ENV} / unity_exe in the profile")
    if not exe:
        return Check("unity", FAIL, f"no Unity editor found{' for ' + want if want else ''}", install_hint)
    exe = Path(exe)
    if not exe.is_file():
        return Check("unity", FAIL, f"Unity editor path does not exist: {exe}", install_hint)
    have = profiles.unity_exe_version(exe)
    if not want:
        return Check("unity", WARN, f"base project has no ProjectVersion.txt; cannot verify {exe}",
                     f"open {project} in Unity once")
    if not have:
        return Check("unity", WARN, f"cannot tell the editor version of {exe} from its path "
                                    f"(base project uses {want})",
                     "use a Unity Hub install (Hub/Editor/<version>/Editor/Unity.exe)")
    if have != want:
        return Check("unity", FAIL, f"Unity {have} at {exe}, but the base project uses {want}",
                     f"install {want} with Unity Hub (VRChat needs the SDK's exact editor version) "
                     "or fix unity_exe")
    return Check("unity", PASS, f"Unity {have} matches the base project ({exe})")


def _vpm_packages(project: Path) -> dict[str, str] | None:
    manifest = project / "Packages" / "vpm-manifest.json"
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    out: dict[str, str] = {}
    for section in ("dependencies", "locked"):
        block = data.get(section) if isinstance(data, dict) else None
        if isinstance(block, dict):
            for pkg, spec in block.items():
                version = spec.get("version", "") if isinstance(spec, dict) else ""
                out[pkg] = version or out.get(pkg, "")
    return out


def _check_vpm(profile: "profiles.Profile") -> list[Check]:
    project = profile.unity_base_project
    pkgs = _vpm_packages(project)
    vcc_hint = "open the base project in ALCOM or the VRChat Creator Companion and add the package"
    if pkgs is None:
        msg = f"no readable Packages/vpm-manifest.json in {project}"
        return [Check("vpm_vrchat_avatars", FAIL, msg,
                      "create or migrate the base project with ALCOM / the VRChat Creator Companion "
                      "and add the VRChat SDK - Avatars package"),
                Check("vpm_vrcfury", WARN, msg, vcc_hint)]
    out = []
    if VRCHAT_AVATARS_PACKAGE in pkgs:
        out.append(Check("vpm_vrchat_avatars", PASS,
                         f"{VRCHAT_AVATARS_PACKAGE} {pkgs[VRCHAT_AVATARS_PACKAGE]}".strip()))
    else:
        out.append(Check("vpm_vrchat_avatars", FAIL,
                         f"{VRCHAT_AVATARS_PACKAGE} is not in the base project's vpm-manifest.json",
                         vcc_hint + " (VRChat SDK - Avatars)"))
    if VRCFURY_PACKAGE in pkgs:
        out.append(Check("vpm_vrcfury", PASS, f"{VRCFURY_PACKAGE} {pkgs[VRCFURY_PACKAGE]}".strip()))
    else:
        out.append(Check("vpm_vrcfury", WARN,
                         f"{VRCFURY_PACKAGE} is not in the base project's vpm-manifest.json "
                         "(outfit toggles are wired with VRCFury)",
                         vcc_hint + " (VRCFury, repo https://vcc.vrcfury.com)"))
    return out


def _check_tools(*, unity: bool = True) -> list[Check]:
    out = []
    if unity:
        vrc_get = _favorites.find_vrc_get()
        if vrc_get:
            out.append(Check("vrc_get", PASS, str(vrc_get)))
        else:
            out.append(Check("vrc_get", WARN, "vrc-get not found (used to install favorite VPM packages)",
                             _favorites.INSTALL_HINT))
    else:
        out.append(Check("vrc_get", INFO, "skipped: Unity project is unset for this profile",
                         "configure a Unity project to check VPM tools"))
    seven_zip = _prep.find_seven_zip()
    if seven_zip:
        out.append(Check("seven_zip", PASS, str(seven_zip)))
    else:
        out.append(Check("seven_zip", WARN, "7-Zip not found (needed to extract .7z/.rar downloads)",
                         "install 7-Zip from https://www.7-zip.org/ or set tools.seven_zip_exe in "
                         f"{_config.config_file()}"))
    git = _which("git")
    if git:
        out.append(Check("git", PASS, git))
    else:
        out.append(Check("git", WARN, "git not found on PATH (local project snapshots, git-URL packages)",
                         "install Git for Windows: https://git-scm.com/download/win"))
    return out


def _collect_servers(block, scope: str, into: list[tuple[str, str, str]]) -> None:
    if not isinstance(block, dict):
        return
    for name, spec in block.items():
        probe = str(name)
        if isinstance(spec, dict):
            # Only used in memory to classify the server; never printed.
            probe += " " + json.dumps({k: spec.get(k) for k in ("command", "args", "url")},
                                      default=str)
        into.append((scope, str(name), probe.lower()))


def find_mcp_servers() -> dict:
    """Tolerant scan of Claude Code MCP registrations.

    Returns ``{"config_file", "config_found", "readable", "unity": [...],
    "blender": [...]}`` where the lists hold ``"<name> (<scope>)"`` labels only.
    """
    cfg_file = _claude_config_file()
    result = {"config_file": str(cfg_file), "config_found": cfg_file.is_file(),
              "readable": False, "unity": [], "blender": []}
    servers: list[tuple[str, str, str]] = []
    if result["config_found"]:
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
            result["readable"] = isinstance(data, dict)
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            _collect_servers(data.get("mcpServers"), "user", servers)
            projects_block = data.get("projects")
            if isinstance(projects_block, dict):
                for entry in projects_block.values():
                    if isinstance(entry, dict):
                        _collect_servers(entry.get("mcpServers"), "project", servers)
    for extra, scope in ((Path.cwd() / ".mcp.json", "project .mcp.json"),
                         (paths.REPO_ROOT / ".mcp.json", "plugin .mcp.json"),
                         (paths.REPO_ROOT / ".claude-plugin" / "plugin.json", "plugin")):
        if not extra.is_file():
            continue
        try:
            data = json.loads(extra.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            _collect_servers(data.get("mcpServers"), scope, servers)
    for kind in ("unity", "blender"):
        labels = sorted({f"{name} ({scope})" for scope, name, probe in servers if kind in probe})
        result[kind] = labels
    return result


def _check_mcp(*, unity: bool = True) -> list[Check]:
    found = find_mcp_servers()
    out = []
    optional = "optional - the CLI path works without MCP: "
    specs = (
        ("mcp_unity", "unity", "Unity",
         "add MCP for Unity to the project and register its server with Claude Code "
         "(Window > MCP for Unity), then restart Claude Code"),
        ("mcp_blender", "blender", "Blender",
         "register ONE Blender MCP server with Claude Code - for Blender 5.1+ with the official "
         "MCP extension, copy tools/mcp/blender_lab_bridge.py to a stable folder (the setup skill "
         "uses <home>/mcp/) and run: claude mcp add --scope user tailorrush-blender -- python "
         "<that folder>/blender_lab_bridge.py - then restart Claude Code"),
    )
    nothing_found = not found["unity"] and not found["blender"]
    for cid, key, label, action in specs:
        if key == "unity" and not unity:
            out.append(Check(cid, INFO, "skipped: Unity project is unset for this profile",
                             "configure a Unity project to check its optional MCP server"))
            continue
        names = sorted({lbl.rsplit(" (", 1)[0] for lbl in found[key]})
        if key == "blender" and len(names) > 1:
            out.append(Check(cid, WARN, f"several Blender MCP servers registered: {', '.join(found[key])}",
                             "keep exactly one: Blender's official MCP extension and the community "
                             "blender-mcp add-on both default to port 9876 and break each other "
                             "('Incomplete JSON response'); remove the extra with claude mcp remove <name>"))
        elif found[key]:
            out.append(Check(cid, PASS, f"{label} MCP server registered: {', '.join(found[key])}"))
        elif not found["config_found"] and nothing_found:
            out.append(Check(cid, INFO, f"no Claude Code config at {found['config_file']}",
                             optional + "install Claude Code, then " + action))
        elif found["config_found"] and not found["readable"]:
            out.append(Check(cid, WARN, f"could not read {found['config_file']}", optional + action))
        else:
            out.append(Check(cid, WARN, f"no {label} MCP server registered", optional + action))
    return out


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_checks(profile_name: str | None = None) -> dict:
    """Run every check. Returns the JSON-ready report."""
    checks: list[Check] = [_check_python(), _check_home()]

    profile, profile_check = _check_profile(profile_name)
    checks.append(profile_check)

    if profile is not None:
        checks.append(_check_base_blend(profile))
    else:
        checks.append(Check("base_blend", INFO, "skipped: no usable profile", "fix the profile check first"))

    blender_check, version_xy = _check_blender(profile)
    checks.append(blender_check)
    checks.extend(_check_addons(version_xy))

    blender_only = profile is not None and profile.unity_base_project is None
    if profile is not None and not blender_only:
        checks.append(_check_unity(profile))
        checks.extend(_check_vpm(profile))
    else:
        reason = "Unity project is unset for this profile" if blender_only else "no usable profile"
        for cid in ("unity", "vpm_vrchat_avatars", "vpm_vrcfury"):
            hint = "set unity_base_project to enable Unity checks" if blender_only else "fix the profile check first"
            checks.append(Check(cid, INFO, f"skipped: {reason}", hint))

    checks.extend(_check_tools(unity=not blender_only))
    checks.extend(_check_mcp(unity=not blender_only))

    summary = {s: sum(1 for c in checks if c.status == s) for s in STATUSES}
    report_paths = {"home": str(_config.home_dir())}
    try:
        report_paths["library"] = str(paths.outfits_library())
        report_paths["downloads"] = str(paths.downloads_dir())
    except OSError:
        pass
    return {
        "ok": summary[FAIL] == 0,
        "home": str(_config.home_dir()),
        "profile": profile.name if profile is not None else (profile_name or profiles.active_profile_name()),
        "paths": report_paths,
        "checks": [asdict(c) for c in checks],
        "summary": summary,
    }


def _print_text(report: dict) -> None:
    print("TailorRush doctor")
    for key, value in report["paths"].items():
        print(f"  {key + ':':<10} {value}")
    print(f"  {'profile:':<10} {report['profile'] or '(none)'}")
    print()
    for c in report["checks"]:
        print(f"{c['status']:<5} {c['id']:<20} {c['message']}")
        if c["status"] != PASS and c["hint"]:
            print(f"{'':<5} {'':<20} fix: {c['hint']}")
    s = report["summary"]
    print()
    print(f"{s[PASS]} PASS, {s[WARN]} WARN, {s[FAIL]} FAIL, {s[INFO]} INFO")


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run.py doctor",
                                 description="Check the environment the avatar pipeline needs.")
    ap.add_argument("--profile", default=None, help="profile to check (default: the active one)")
    ap.add_argument("--json", action="store_true", help="machine-readable report")
    args = ap.parse_args(argv)
    report = run_checks(args.profile)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_text(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(_main())
