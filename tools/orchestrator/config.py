# SPDX-License-Identifier: GPL-3.0-or-later
"""Global runtime configuration for the avatar pipeline.

Single source of truth for tuning constants that aren't avatar-specific
(those live in profiles, see :mod:`orchestrator.profiles`) or vendor-specific
(see :mod:`orchestrator.vendor_lib`). Lives at::

    <home>/config.json        # home = AVATAR_PIPELINE_HOME or ~/.avatar-pipeline

Python (this module), the Blender scripts and the Unity editor scripts all
read the same file. Editing it changes behavior on every side on next launch.

Covers:
- ``blender.style_presets`` - per-style overrides for Elastic Clothing Fit
- ``blender.efit_settings`` - base Elastic Clothing Fit settings
- ``blender.efit_passes`` - number of fit passes per mesh
- ``blender.clipping_threshold`` - fraction-of-vertices-inside-body warning
- ``blender.previews`` - multi-angle preview render controls (angle preset,
  resolution, close-ups, region shots, clipping views, contact sheets)
- ``unity.texture_optimizer.{default,aggressive,quest,floor}`` - per-tier
  resolution buckets and ratio thresholds
- ``unity.budget_planner.tiers_mb`` - VRChat PC perf-rank ceilings (MB)
- ``unity.budget_planner.tier_labels`` - menu shortcut labels
- ``unity.favorite_packages`` / ``unity.favorites_on_clone`` - VPM favorites
- ``unity.poiyomi_shader`` - shader name override ("" = use Poiyomi Toon)
- ``unity.piece_name_strip_prefixes`` / ``unity.strip_contact_prefixes`` -
  name lists read by the Unity tools (empty by default)
- ``library.outfits_dir`` - outfit library root ("" = default location)
- ``tools.*`` - explicit exe paths for helper CLIs ("" = search PATH)

The file is seeded from the bundled defaults on the first read (never on
import). Typed accessors :func:`get_style_presets`, :func:`get_efit_settings`,
:func:`get_efit_passes`, :func:`get_clipping_threshold` are provided for the
Blender-side callers.

The bundled defaults are duplicated on purpose in the Blender scripts
(``_HARDCODED_*`` fallbacks for Blender's own Python) and in the Unity C#
fallbacks. ``tests/test_config_drift.py`` and ``tests/test_csharp_drift.py``
fail loudly when one side is edited alone.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Storage layout. Resolved at CALL time so tests (and one-off shells) can
# point AVATAR_PIPELINE_HOME somewhere else without re-importing anything.
# ---------------------------------------------------------------------------

HOME_ENV = "AVATAR_PIPELINE_HOME"
DEFAULT_HOME_NAME = ".avatar-pipeline"

# Bump when a released default turns out to be wrong for files that were
# already seeded, and register a numbered migration in _MIGRATIONS below.
CONFIG_VERSION = 1


def home_dir() -> Path:
    """Return the pipeline's user-data home. Never creates it."""
    env = os.environ.get(HOME_ENV, "").strip()
    if env:
        return Path(os.path.abspath(os.path.expanduser(env)))
    return Path.home() / DEFAULT_HOME_NAME


def config_file() -> Path:
    return home_dir() / "config.json"


# ---------------------------------------------------------------------------
# Bundled defaults. Pulled VERBATIM from the proven in-code constants so
# behavior with a missing config.json is byte-identical on every side.
# ---------------------------------------------------------------------------

_DEFAULT_EFIT_SETTINGS: dict[str, Any] = {
    # Off by default: the add-on's hull builder can fail in scripted Blender contexts and fall
    # back to direct-body shrinkwrap anyway (refit_mesh patches the hull and
    # re-enables it there). Re-test on new Blender/EFit versions.
    "use_proxy_hull": False,
    "use_proximity_falloff": True,
    "proximity_start": 0.0,
    "proximity_end": 0.05,
    "proximity_curve": "SMOOTH",
    "offset": 0.008,
    "fit_amount": 0.67,
    "smooth_factor": 0.85,
    "smooth_iterations": 20,
    "disp_smooth_passes": 25,
    "post_laplacian": True,
    "laplacian_factor": 0.20,
    "laplacian_iterations": 2,
    "proxy_triangles": 600000,
    "preserve_uvs": True,
    "cleanup": True,
}

_DEFAULT_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "default": {
        "fit_amount": 0.78,
        "offset": 0.004,
        "use_proximity_falloff": True,
        "proximity_end": 0.045,
        "proximity_curve": "SMOOTH",
        "smooth_iterations": 22,
        "use_proxy_hull": False,
        "post_laplacian": True,
        "laplacian_iterations": 2,
    },
    "preserve_shape": {
        "fit_amount": 0.75,
        "offset": 0.005,
        "use_proximity_falloff": True,
        "proximity_end": 0.025,
        "proximity_curve": "SMOOTH",
        "smooth_iterations": 22,
        "use_proxy_hull": False,
        "post_laplacian": True,
        "laplacian_iterations": 2,
    },
    "tight": {
        # 0.85 is the empirical collapse ceiling - >=0.90 crushes meshes.
        "fit_amount": 0.85,
        "offset": 0.002,
        "use_proximity_falloff": False,
        "smooth_iterations": 18,
    },
    "loose": {
        "fit_amount": 0.55,
        "offset": 0.012,
        "use_proximity_falloff": True,
        "proximity_end": 0.15,
        "smooth_iterations": 25,
    },
}

_DEFAULT_EFIT_PASSES = 3
_DEFAULT_CLIPPING_THRESHOLD = 0.05

# Multi-angle preview render controls. MUST stay in sync with
# ``_HARDCODED_PREVIEWS`` in ``tools/blender/outfit_pipeline.py`` (the
# Blender-side fallback when neither this module nor config.json is
# reachable).
_DEFAULT_PREVIEWS: dict[str, Any] = {
    # ANGLE_PRESETS key: "legacy" (original 9), "standard" (9 + 4 low/under
    # shots), or "minimal" (4 views).
    "angle_preset": "standard",
    "resolution": [640, 800],           # [x, y] px per frame
    "closeups": True,                   # per-mesh framed close-up renders
    "closeup_views": ["front", "back"],
    "closeup_max_meshes": 6,            # largest N meshes by vert count
    "region_shots": True,               # bone-anchored failure-zone shots
    "regions": "auto",                  # "auto" | "all" | [region names]
    "clipping_views": True,             # red-body + inside-vert visualization
    "contact_sheet": True,              # compose sheet_overview/sheet_detail
    "contact_sheet_cols": 4,
    "max_renders": 32,                  # frame budget; close-ups drop first
}

# Texture optimizer tiers - mirror OptimizerConfig.{Default,Aggressive,
# Quest,Floor}() in tools/unity/Editor/UI/TextureOptimizer.cs.
_DEFAULT_TEXTURE_OPTIMIZER: dict[str, dict[str, Any]] = {
    "default": {
        "fullBodySize": 2048,
        "majorPieceSize": 1024,
        "accessorySize": 512,
        "tinyPropSize": 256,
        "fullBodyRatio": 0.60,
        "majorPieceRatio": 0.30,
        "accessoryRatio": 0.10,
        "helperTextureMax": 256,
    },
    "aggressive": {
        "fullBodySize": 1024,
        "majorPieceSize": 512,
        "accessorySize": 256,
        "tinyPropSize": 128,
        "fullBodyRatio": 0.60,
        "majorPieceRatio": 0.30,
        "accessoryRatio": 0.10,
        "helperTextureMax": 128,
    },
    "quest": {
        "fullBodySize": 1024,
        "majorPieceSize": 512,
        "accessorySize": 128,
        "tinyPropSize": 64,
        "fullBodyRatio": 0.60,
        "majorPieceRatio": 0.30,
        "accessoryRatio": 0.10,
        "helperTextureMax": 64,
    },
    "floor": {
        "fullBodySize": 512,
        "majorPieceSize": 256,
        "accessorySize": 128,
        "tinyPropSize": 64,
        "fullBodyRatio": 0.60,
        "majorPieceRatio": 0.30,
        "accessoryRatio": 0.10,
        "helperTextureMax": 64,
    },
}

# Budget planner tiers - mirror the Tier(index, fallbackMb) call sites in
# tools/unity/Editor/UI/BudgetPlanner.cs.
_DEFAULT_BUDGET_PLANNER: dict[str, Any] = {
    "tiers_mb": [75, 150],
    "tier_labels": ["Good (75 MB)", "Poor (150 MB)"],
}

# Outfit library root. "" means ~/Documents/AvatarPipeline/outfits (see
# orchestrator.paths.outfits_library; AVATAR_PIPELINE_LIBRARY beats both).
_DEFAULT_LIBRARY: dict[str, Any] = {
    "outfits_dir": "",
}

# Explicit exe paths for helper CLIs. "" means search PATH (and the usual
# install folders where the tool has one).
_DEFAULT_TOOLS: dict[str, Any] = {
    "vrc_get_exe": "",
    "seven_zip_exe": "",
}


def _bundled_defaults() -> dict[str, Any]:
    """Return a fresh copy of the bundled-default config tree."""
    # Deep-ish via json round-trip so callers can't mutate the module-level
    # template through aliasing.
    return json.loads(json.dumps({
        "version": CONFIG_VERSION,
        "blender": {
            "style_presets": _DEFAULT_STYLE_PRESETS,
            "efit_settings": _DEFAULT_EFIT_SETTINGS,
            "efit_passes": _DEFAULT_EFIT_PASSES,
            "clipping_threshold": _DEFAULT_CLIPPING_THRESHOLD,
            "previews": _DEFAULT_PREVIEWS,
        },
        "unity": {
            "texture_optimizer": _DEFAULT_TEXTURE_OPTIMIZER,
            "budget_planner": _DEFAULT_BUDGET_PLANNER,
            # VPM package ids ("id" or "id@version") that orchestrator.favorites
            # installs into a project via vrc-get (shares ALCOM's repo list).
            "favorite_packages": [],
            # When true, prepare runs favorites automatically on every fresh
            # clone (clones inherit base packages, so usually redundant).
            "favorites_on_clone": False,
            # Shader name the Unity tools use for new/upgraded materials.
            # "" = use Poiyomi Toon.
            "poiyomi_shader": "",
            # Prefixes stripped from outfit piece names before they become
            # toggle menu entries (e.g. a vendor name every mesh starts with).
            "piece_name_strip_prefixes": [],
            # Normalized name prefixes of base-avatar interaction features the
            # Unity "strip interaction contacts" tool removes. Empty = the tool
            # does nothing.
            "strip_contact_prefixes": [],
        },
        "library": _DEFAULT_LIBRARY,
        "tools": _DEFAULT_TOOLS,
    }))


# ---------------------------------------------------------------------------
# Migrations
# ---------------------------------------------------------------------------
#
# A config file is written ONCE from the defaults and then belongs to the
# user, so a default that later turns out to be dangerous (e.g. a fit_amount
# past the 0.85 collapse cliff) never reaches files seeded before the fix.
# The remedy is a numbered migration: bump CONFIG_VERSION and register
# ``N: fn`` below, where ``fn(data) -> data`` retro-applies only that specific
# fix and adds any new sections with setdefault, so user edits survive.
# _ensure_storage writes a ``config.json.v<old>.bak`` copy before migrating.

# version N -> the function that migrates N -> N+1
_MIGRATIONS: dict[int, Any] = {}


# ---------------------------------------------------------------------------
# Storage I/O
# ---------------------------------------------------------------------------

def _ensure_storage(path: Path | None = None) -> Path:
    """Create the home dir and seed ``config.json`` if missing.

    If the file exists at an older ``version``, run the numbered migrations
    (a ``.v<old>.bak`` copy is written first). User customizations survive -
    migrations only retro-apply specific known fixes and add new sections.
    """
    path = path or config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(
            json.dumps(_bundled_defaults(), indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return path  # unreadable: load_config handles the fallback
    if not isinstance(data, dict):
        return path
    version = data.get("version")
    version = version if isinstance(version, int) else 1
    if version >= CONFIG_VERSION:
        return path

    backup = path.with_suffix(f".json.v{version}.bak")
    if not backup.exists():
        backup.write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8")
    while version < CONFIG_VERSION and version in _MIGRATIONS:
        data = _MIGRATIONS[version](data)
        version += 1
    data["version"] = version
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"[config] migrated {path.name} to version {version} "
          f"(backup: {backup.name})")
    return path


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8)
def _load_config_at(path_str: str) -> dict[str, Any]:
    path = Path(path_str)
    try:
        _ensure_storage(path)
    except OSError as e:
        # Read-only or missing home: keep running on the shipped defaults.
        print(f"[config] cannot create {path} ({e}); using built-in defaults")
        return _bundled_defaults()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"[config] config.json unreadable ({e}); using built-in defaults")
        return _bundled_defaults()
    if not isinstance(data, dict):
        print("[config] config.json top-level is not an object; using built-in defaults")
        return _bundled_defaults()
    return data


def load_config() -> dict[str, Any]:
    """Read ``<home>/config.json``, seeding it on first call.

    Cached per resolved config path for the process lifetime (so switching
    AVATAR_PIPELINE_HOME never serves another home's config). Falls back to
    bundled defaults if the file is unreadable or malformed so the pipeline
    keeps running on a corrupted install.
    """
    return _load_config_at(str(config_file()))


def clear_config_cache() -> None:
    """Forget cached config without touching disk (the next read reloads)."""
    _load_config_at.cache_clear()


def reload_config() -> dict[str, Any]:
    """Drop the cache and re-read from disk. Useful for tests / hot reload."""
    clear_config_cache()
    return load_config()


# ---- typed accessors ------------------------------------------------------

def get_style_presets() -> dict[str, dict[str, Any]]:
    """Per-style Elastic Clothing Fit overrides keyed by style name."""
    blender = load_config().get("blender", {}) or {}
    presets = blender.get("style_presets")
    if not isinstance(presets, dict) or not presets:
        return dict(_DEFAULT_STYLE_PRESETS)
    return presets


def get_efit_settings() -> dict[str, Any]:
    """Base Elastic Clothing Fit settings (style overrides apply on top)."""
    blender = load_config().get("blender", {}) or {}
    settings = blender.get("efit_settings")
    if not isinstance(settings, dict) or not settings:
        return dict(_DEFAULT_EFIT_SETTINGS)
    return settings


def get_efit_passes() -> int:
    """Number of efit.fit passes per mesh."""
    blender = load_config().get("blender", {}) or {}
    val = blender.get("efit_passes", _DEFAULT_EFIT_PASSES)
    try:
        return int(val)
    except (TypeError, ValueError):
        return _DEFAULT_EFIT_PASSES


def get_clipping_threshold() -> float:
    """Fraction of vertices inside body above which clipping is flagged."""
    blender = load_config().get("blender", {}) or {}
    val = blender.get("clipping_threshold", _DEFAULT_CLIPPING_THRESHOLD)
    try:
        return float(val)
    except (TypeError, ValueError):
        return _DEFAULT_CLIPPING_THRESHOLD


def get_previews_config() -> dict[str, Any]:
    """Multi-angle preview render controls, merged over bundled defaults so
    config.json files that only set some keys keep working with the shipped
    defaults for the rest."""
    blender = load_config().get("blender", {}) or {}
    return _merge_defaults(_DEFAULT_PREVIEWS, blender.get("previews"))


def get_texture_optimizer_tier(tier: str) -> dict[str, Any]:
    """Resolution buckets + ratio thresholds for a Unity OptimizerConfig tier."""
    unity = load_config().get("unity", {}) or {}
    tiers = unity.get("texture_optimizer", {}) or {}
    val = tiers.get(tier)
    if not isinstance(val, dict) or not val:
        return dict(_DEFAULT_TEXTURE_OPTIMIZER.get(tier, {}))
    return val


def get_budget_planner_tiers_mb() -> list[int]:
    unity = load_config().get("unity", {}) or {}
    bp = unity.get("budget_planner", {}) or {}
    tiers = bp.get("tiers_mb")
    if not isinstance(tiers, list) or not tiers:
        return list(_DEFAULT_BUDGET_PLANNER["tiers_mb"])
    return [int(t) for t in tiers]


def get_favorite_packages() -> list[str]:
    unity = load_config().get("unity", {}) or {}
    return [str(p) for p in (unity.get("favorite_packages") or []) if p]


def get_favorites_on_clone() -> bool:
    unity = load_config().get("unity", {}) or {}
    return bool(unity.get("favorites_on_clone", False))


def get_library_config() -> dict[str, Any]:
    """``library`` section merged over defaults (older files may lack it)."""
    return _merge_defaults(_DEFAULT_LIBRARY, load_config().get("library"))


def get_tool_exe(key: str) -> str:
    """Configured exe override for a helper CLI (``tools.<key>``), or ""."""
    tools = _merge_defaults(_DEFAULT_TOOLS, load_config().get("tools"))
    val = tools.get(key) or ""
    return str(val).strip()


def _merge_defaults(defaults: dict, user: Any) -> dict:
    """Overlay ``user`` onto ``defaults`` recursively (dicts only).

    Existing config.json files can predate newer sections, and
    ``_ensure_storage`` never rewrites a present file outside a migration -
    so accessors for newer sections merge instead of replace, letting
    partial user config coexist with new defaults.
    """
    if not isinstance(user, dict):
        return json.loads(json.dumps(defaults))
    merged = json.loads(json.dumps(defaults))
    for key, val in user.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_defaults(merged[key], val)
        else:
            merged[key] = val
    return merged
