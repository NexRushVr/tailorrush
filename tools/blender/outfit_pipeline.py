# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender-side outfit pipeline. Runs inside Blender's Python.

Each public function is individually re-runnable from Blender's console (or a
Blender MCP execute-code tool) for debugging. Headless entry points are
outfit_pipeline_cli.py (full automatic fit) and checkpoint_pipeline.py
(checkpoint graft); tools/blender/README.md has the command lines.

Names: the body mesh, armature and face mesh always come from the caller (the
CLI flags --body-mesh / --armature / --face-mesh, or the keyword arguments of
run_pipeline and every stage function). DEFAULT_BODY_MESH, DEFAULT_ARMATURE
and DEFAULT_FACE_MESH are only the documented defaults. Never assign to them
at runtime: a patched module global leaks into every later call in the same
Blender session.

Orientation: the avatar is assumed to face -Y with +Z up, which is how a
Unity-style humanoid FBX imports into Blender (Blender's front view looks along
+Y at the avatar's face). Preview camera directions and the chest band in
chest_clearance_pass rely on it.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import bpy  # type: ignore
import mathutils  # type: ignore

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fit_provenance import fresh_outputs, fit_attempt, launched_attempt, promote


# --- Names (documented defaults only; see module docstring) ---
DEFAULT_BODY_MESH = "Body"
DEFAULT_ARMATURE = "Armature"
DEFAULT_FACE_MESH = "Face"

# Console sentinel prefix shared by every tool in the repo. DONE/ERROR lines
# are printed by the CLI wrappers; this module only emits WARN lines with it.
SENTINEL_PREFIX = "[AVATAR_PIPELINE]"


def _log(msg: str) -> None:
    print(f"[outfit_pipeline] {msg}", flush=True)


def _warn(msg: str) -> None:
    """Tagged warning line (same prefix as the DONE/ERROR sentinels) for
    conditions a caller should notice without failing the run."""
    print(f"{SENTINEL_PREFIX} WARN: {msg}", flush=True)


# --- Global tuning ---------------------------------------------------------
# Anti-clipping defaults for Elastic Clothing Fit and per-style overrides.
# These live in <home>/config.json ("blender" section, <home> is
# AVATAR_PIPELINE_HOME or ~/.avatar-pipeline) so the orchestrator and the
# Unity-side tools read the same source of truth. This module reads the JSON
# directly: Blender's bundled Python can't import the orchestrator package (a
# guarded import would silently fall back to defaults anyway). If the file is
# missing or unreadable, the _HARDCODED_* constants below apply, so behavior is
# identical on a machine that has never run the orchestrator. They MUST stay
# identical to the orchestrator's bundled defaults; a drift test in tests/
# compares them.
#
# Tuning notes (fit_amount ceiling, pass compounding, proxy hull) are in
# tools/blender/README.md.

_HARDCODED_EFIT_SETTINGS = {
    # Off by default: the add-on's own hull build fails in scripted contexts
    # and falls back to direct-body shrinkwrap anyway (refit_mesh patches the
    # hull and re-enables it there). Re-test on new Blender/EFit versions.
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

_HARDCODED_EFIT_PASSES = 3
# A fit that moved no vertex further than this did nothing (see _fit_elastic_inner).
EFIT_MIN_MOVE_M = 1e-5

_HARDCODED_STYLE_PRESETS = {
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
        # 0.85 is the empirical collapse ceiling: >=0.90 crushes meshes
        # (see tools/blender/README.md).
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


def _pipeline_home() -> Path:
    """User data home per the repo contract: AVATAR_PIPELINE_HOME if set,
    else ~/.avatar-pipeline."""
    env = os.environ.get("AVATAR_PIPELINE_HOME")
    if env:
        return Path(os.path.expanduser(env))
    return Path(os.path.expanduser("~")) / ".avatar-pipeline"


_CONFIG_FILE = _pipeline_home() / "config.json"
_CONFIG_CACHE: dict | None = None


def _load_global_config() -> dict:
    """Load <home>/config.json once, caching in-process.

    Returns an empty dict when the file is missing, unreadable or not a JSON
    object, so the per-key fallback to the hardcoded constants kicks in.
    """
    global _CONFIG_CACHE
    if _CONFIG_CACHE is not None:
        return _CONFIG_CACHE

    try:
        if _CONFIG_FILE.exists():
            data = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _CONFIG_CACHE = data
                return _CONFIG_CACHE
            _log(f"{_CONFIG_FILE} is not a JSON object; using built-in defaults")
    except (OSError, ValueError) as e:
        _log(f"{_CONFIG_FILE} unreadable ({e}); using built-in defaults")

    _CONFIG_CACHE = {}
    return _CONFIG_CACHE


def _config_efit_settings() -> dict:
    cfg = _load_global_config()
    blender = cfg.get("blender", {}) if isinstance(cfg, dict) else {}
    settings = blender.get("efit_settings") if isinstance(blender, dict) else None
    if isinstance(settings, dict) and settings:
        return settings
    return dict(_HARDCODED_EFIT_SETTINGS)


def _config_style_presets() -> dict:
    cfg = _load_global_config()
    blender = cfg.get("blender", {}) if isinstance(cfg, dict) else {}
    presets = blender.get("style_presets") if isinstance(blender, dict) else None
    if not (isinstance(presets, dict) and presets):
        presets = dict(_HARDCODED_STYLE_PRESETS)
    # Defense against a stale/restored config.json seeded before the 0.85
    # clamp: >=0.90 empirically collapses meshes, so never honor a fit_amount
    # above the documented cliff regardless of source.
    for name, p in presets.items():
        try:
            if float(p.get("fit_amount", 0)) > 0.85:
                _log(f"style preset {name!r}: fit_amount {p['fit_amount']} > 0.85 "
                     "collapse ceiling - clamping to 0.85")
                p = dict(p); p["fit_amount"] = 0.85
                presets[name] = p
        except (TypeError, ValueError, AttributeError):
            pass
    return presets


def _config_efit_passes() -> int:
    cfg = _load_global_config()
    blender = cfg.get("blender", {}) if isinstance(cfg, dict) else {}
    val = blender.get("efit_passes", _HARDCODED_EFIT_PASSES) if isinstance(blender, dict) else _HARDCODED_EFIT_PASSES
    try:
        return int(val)
    except (TypeError, ValueError):
        return _HARDCODED_EFIT_PASSES


def _config_clipping_threshold() -> float:
    cfg = _load_global_config()
    blender = cfg.get("blender", {}) if isinstance(cfg, dict) else {}
    val = blender.get("clipping_threshold", 0.05) if isinstance(blender, dict) else 0.05
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.05


# Multi-angle preview render controls. MUST stay in sync with the
# orchestrator's bundled previews defaults (drift test in tests/); this is the
# standalone-Blender fallback.
_HARDCODED_PREVIEWS = {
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


def _config_previews() -> dict:
    """``blender.previews`` block merged over the hardcoded defaults, so a
    config.json that predates the block (or has only some keys) still
    resolves every knob."""
    cfg = _load_global_config()
    blender = cfg.get("blender", {}) if isinstance(cfg, dict) else {}
    user = blender.get("previews") if isinstance(blender, dict) else None
    merged = dict(_HARDCODED_PREVIEWS)
    if isinstance(user, dict):
        merged.update(user)
    return merged


_HARDCODED_FIT_TO_BODY_OFFSET = 0.005


def _resolve_fit_to_body_offset(style: str) -> float:
    # Per-style override of the fit_to_body coverage-bias push, in meters.
    # Close-fitting outfits want ~3mm; loose outfits (cardigans,
    # capes) want ~1mm; default sits at the legacy 5mm. Negative values are
    # clamped to 0; missing values fall through to the legacy default so old
    # config.json files keep working.
    preset = STYLE_PRESETS.get(style) if isinstance(STYLE_PRESETS, dict) else None
    if not isinstance(preset, dict):
        return _HARDCODED_FIT_TO_BODY_OFFSET
    val = preset.get("fit_to_body_offset", _HARDCODED_FIT_TO_BODY_OFFSET)
    try:
        f = float(val)
    except (TypeError, ValueError):
        return _HARDCODED_FIT_TO_BODY_OFFSET
    return max(0.0, f)


# Module-level settings, read from config at import time. Callers inspecting
# ``EFIT_SETTINGS`` / ``EFIT_PASSES`` / ``STYLE_PRESETS`` /
# ``CLIPPING_INSIDE_THRESHOLD`` over MCP see the resolved values.
EFIT_SETTINGS = _config_efit_settings()
EFIT_PASSES = _config_efit_passes()
STYLE_PRESETS = _config_style_presets()

# --- Vendor-keyword resolution -------------------------------------------
# The rigid / loose / tight keyword sets are user-extensible JSON at
# <home>/vendors/*.json (keys "rigid_keywords", "loose_keywords",
# "tight_keywords"; other keys are ignored here). When that directory has no
# JSON files, the generic built-in lists below apply.

_VENDOR_DIR = _pipeline_home() / "vendors"

# In-process caches so we don't hit disk every is_rigid_prop call.
_VENDOR_KEYWORDS_CACHE: dict[str, tuple[str, ...]] | None = None
_RIGID_PROP_RE = None

_DEFAULT_RIGID_KEYWORDS = (
    "heel", "heels", "boot", "boots", "shoe", "shoes",
    "sandal", "sandals", "glass", "glasses", "goggle", "goggles",
    "mask", "visor", "earring", "earrings", "bracelet", "watch",
    "crown", "tiara", "hat", "cap", "horn", "horns",
    "wing", "wings", "halo",
)
_DEFAULT_LOOSE_KEYWORDS = (
    "cape", "cloak", "robe", "kimono",
    "ballgown", "ball gown", "gown",
    "petticoat", "tutu", "wings",
)
_DEFAULT_TIGHT_KEYWORDS = (
    "bodysuit", "catsuit", "leggings", "pantyhose", "tights",
    "stockings", "skintight", "skin tight", "compression",
    "swimsuit", "bikini", "leotard", "spandex", "latex",
)


def _load_vendor_keywords() -> dict[str, tuple[str, ...]]:
    """Aggregate rigid/loose/tight keywords across every vendor JSON.

    Reads ``<home>/vendors/*.json`` (sorted, de-duplicated case-insensitively,
    unreadable files skipped). If the directory is missing or has no JSON
    files, returns the generic built-in lists.
    """
    global _VENDOR_KEYWORDS_CACHE
    if _VENDOR_KEYWORDS_CACHE is not None:
        return _VENDOR_KEYWORDS_CACHE

    rigid: list[str] = []
    loose: list[str] = []
    tight: list[str] = []

    json_files = sorted(_VENDOR_DIR.glob("*.json")) if _VENDOR_DIR.exists() else []
    if not json_files:
        rigid.extend(_DEFAULT_RIGID_KEYWORDS)
        loose.extend(_DEFAULT_LOOSE_KEYWORDS)
        tight.extend(_DEFAULT_TIGHT_KEYWORDS)
    else:
        seen_r: set[str] = set()
        seen_l: set[str] = set()
        seen_t: set[str] = set()
        for path in json_files:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _log(f"vendor keywords: skipping unreadable {path.name}")
                continue
            if not isinstance(data, dict):
                continue
            for key, out, seen in (("rigid_keywords", rigid, seen_r),
                                   ("loose_keywords", loose, seen_l),
                                   ("tight_keywords", tight, seen_t)):
                for kw in data.get(key, []) or []:
                    if not isinstance(kw, str) or not kw:
                        continue
                    kl = kw.lower()
                    if kl not in seen:
                        seen.add(kl)
                        out.append(kw)

    _VENDOR_KEYWORDS_CACHE = {
        "rigid": tuple(rigid),
        "loose": tuple(loose),
        "tight": tuple(tight),
    }
    return _VENDOR_KEYWORDS_CACHE


def _rigid_keywords() -> tuple[str, ...]:
    return _load_vendor_keywords()["rigid"]


def _loose_keywords() -> tuple[str, ...]:
    return _load_vendor_keywords()["loose"]


def _tight_keywords() -> tuple[str, ...]:
    return _load_vendor_keywords()["tight"]


def detect_style_from_name(outfit_name: str) -> str:
    """Best-effort style detection from the outfit name.

    Default is 'default' (skin-safe). Only flips to 'loose' for explicitly
    fully-detached garments (capes, cloaks, gowns, tutus). Body-hugging
    outfits with some flowy parts (e.g. a mini dress with a puffy skirt) use
    'default' so the bodice fits properly; the puffy skirt portion is
    acceptable to compress slightly in exchange for no skin-show.
    """
    n = outfit_name.lower()
    if any(k in n for k in _tight_keywords()):
        return "tight"
    if any(k in n for k in _loose_keywords()):
        return "loose"
    return "default"


# Rigid props that shouldn't be elastic-fit to the body (they're not
# body-conforming garments). They still get aligned + parented + weight-
# transferred - just no efit.fit. Match as WHOLE WORDS so substrings
# inside other words (e.g. "cap" inside "Capelet") don't trigger.

def is_rigid_prop(mesh_name: str) -> bool:
    """True if the mesh name contains any rigid-prop keyword as a whole word.

    Word boundaries handle: "Heels" (match), "Heels.001" (match, digits
    separated by '.'), "Crown of thorns" (match), while NOT matching
    "Capelet" (has "cap" inside) or "Sandwich" (has no "sandal"). Splitting on
    PascalCase too so "PartyHat" matches.

    Keyword set is sourced from the vendor library (<home>/vendors/*.json) -
    see _load_vendor_keywords above.
    """
    global _RIGID_PROP_RE
    if _RIGID_PROP_RE is None:
        keywords = _rigid_keywords()
        if not keywords:
            return False
        # Match the keyword as its own word: surrounded by non-letter chars
        # OR PascalCase boundaries.
        pat = (
            r"(?:^|(?<=[^A-Za-z]))(?:"
            + "|".join(re.escape(k) for k in keywords)
            + r")(?=[^A-Za-z]|$)"
        )
        _RIGID_PROP_RE = re.compile(pat, re.IGNORECASE)
    # Normalize PascalCase to spaced for the regex
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", mesh_name)
    return _RIGID_PROP_RE.search(spaced) is not None


# --- fit_to_body skip predicate -----------------------------------------
# Some outfit meshes are rigid bands (cylindrical/torus straps, garter loops,
# leg cuffs, ankle bands, choker rings) that EFit can fit to the body's
# surface, but fit_to_body's reverse-push pass uniformly bumps them OUT 5mm
# from the body - creating a visible standoff gap that looks like a floating
# hoop. Real cloth/leather would deform into the body; rigid vendor geometry
# can't. For these meshes we want EFit to run normally (so the strap follows
# the body's curve) but fit_to_body to skip them.
#
# This is BROADER than is_rigid_prop (which excludes from EFit too). A mesh
# matched here can still be in the EFit pass.
_FIT_BODY_SKIP_KEYWORDS = (
    "belt", "belts",
    "strap", "straps",
    "garter",
    "cuff", "cuffs",
    "band", "bands",
    "choker",
    "harness",
    "buckle",
    "chain", "chains",  # chain accessories on arms/legs same standoff issue
)
_FIT_BODY_SKIP_RE = None


def should_skip_fit_to_body(mesh_name: str) -> bool:
    """True if mesh looks like a rigid band/strap that fit_to_body shouldn't push out.

    Same word-boundary + PascalCase splitting as is_rigid_prop. Slight
    clipping on a band reads better than a uniform standoff gap; inspect such
    pieces from the side.
    """
    global _FIT_BODY_SKIP_RE
    if _FIT_BODY_SKIP_RE is None:
        pat = (
            r"(?:^|(?<=[^A-Za-z]))(?:"
            + "|".join(re.escape(k) for k in _FIT_BODY_SKIP_KEYWORDS)
            + r")(?=[^A-Za-z]|$)"
        )
        _FIT_BODY_SKIP_RE = re.compile(pat, re.IGNORECASE)
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", mesh_name)
    return _FIT_BODY_SKIP_RE.search(spaced) is not None


# --- Keyword accessors ----------------------------------------------------
# Read-only views of the resolved keyword sets for console/MCP inspection
# (``op.RIGID_PROP_KEYWORDS``). They evaluate lazily so the vendor JSON dir
# is consulted at first access.

def __getattr__(name):  # PEP 562
    if name == "RIGID_PROP_KEYWORDS":
        return _rigid_keywords()
    if name == "_LOOSE_KEYWORDS":
        return _loose_keywords()
    if name == "_TIGHT_KEYWORDS":
        return _tight_keywords()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ---------- helpers ----------

def _view3d_override():
    """Return a temp_override-compatible dict pointing at a VIEW_3D area, or
    None if none exists (always None in --background runs). Many bpy.ops
    operators (mode_set, parent_set, transform_apply, the FBX exporter,
    skin_weight_transfer, Elastic Clothing Fit ops, etc.) poll-check the
    context for a valid 3D-View area + region AND auto-derived members like
    selected_objects / active_object - Blender MCP runs scripts without a
    viewport area context by default.

    Build the dict from bpy.context.copy() (which includes the auto-derived
    selected_objects, active_object, mode, scene, view_layer, etc.) and
    overlay window/area/region. Without copy() as a base, temp_override
    drops those fields and operators fail with
    'Context' object has no attribute 'selected_objects'.
    """
    for window in bpy.data.window_managers[0].windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                for region in area.regions:
                    if region.type == "WINDOW":
                        ctx = bpy.context.copy()
                        ctx.update({
                            "window": window,
                            "screen": window.screen,
                            "area": area,
                            "region": region,
                        })
                        return ctx
    return None


@contextlib.contextmanager
def _ctx_view3d():
    """Context manager: run a block with a VIEW_3D-area context override.

    No-op if no VIEW_3D area can be found (falls through to current context).
    An override built from bpy.context.copy() snapshots the context when the
    block starts: if an operator inside the block switches edit/object mode,
    later operators in the same block poll against the stale mode, so open a
    fresh block per mode-changing operator.
    """
    override = _view3d_override()
    if override is None:
        yield
        return
    with bpy.context.temp_override(**override):
        yield


def _bbox(meshes):
    """Return (min, max) world-space bbox across a list of mesh objects."""
    mn = mathutils.Vector((float("inf"),) * 3)
    mx = mathutils.Vector((float("-inf"),) * 3)
    for o in meshes:
        for c in o.bound_box:
            wp = o.matrix_world @ mathutils.Vector(c)
            mn = mathutils.Vector((min(mn.x, wp.x), min(mn.y, wp.y), min(mn.z, wp.z)))
            mx = mathutils.Vector((max(mx.x, wp.x), max(mx.y, wp.y), max(mx.z, wp.z)))
    return mn, mx


def _is_alive(obj) -> bool:
    """Detect dead Blender Object references. EFit failures can free meshes
    mid-pipeline; touching a dead struct raises ReferenceError. Probe the
    cheapest attribute and treat any ReferenceError as 'gone'."""
    try:
        _ = obj.name  # touch a stable attribute
        return True
    except ReferenceError:
        return False


def _select_only(objs):
    bpy.ops.object.select_all(action="DESELECT")
    live = []
    for o in objs:
        if not _is_alive(o):
            _log("_select_only: skipping dead Object reference")
            continue
        # hide_viewport=True makes select_set a no-op. Temporarily unhide so
        # the selection sticks; the caller is responsible for restoring state
        # after the operator runs (export_for_vrchat snapshots and restores).
        if o.hide_viewport:
            o.hide_viewport = False
        if o.hide_get():
            o.hide_set(False)
        o.select_set(True)
        live.append(o)
    if live:
        bpy.context.view_layer.objects.active = live[0]
    return live


# Sanctioned public names for companion scripts (checkpoint_pipeline etc.) -
# depend on these, not the underscore-prefixed internals.
ctx_view3d = _ctx_view3d
select_only = _select_only


def _op_exists(path: str) -> bool:
    """True if the operator ``path`` (e.g. "efit.fit") is registered.

    ``hasattr(bpy.ops.efit, "fit")`` is useless for this: bpy.ops hands back a
    proxy for ANY attribute name. Resolving the operator's RNA type raises
    KeyError when nothing is registered under that id.
    """
    mod = bpy.ops
    try:
        for part in path.split("."):
            mod = getattr(mod, part)
        mod.get_rna_type()
        return True
    except (AttributeError, KeyError, RuntimeError):
        return False


def efit_available() -> bool:
    """True when Elastic Clothing Fit is installed and enabled (its fit
    operator and scene properties are both registered)."""
    return _op_exists("efit.fit") and hasattr(bpy.context.scene, "efit_props")


def rwt_available() -> bool:
    """True when Robust Weight Transfer is installed and enabled (its
    transfer operator and scene settings are both registered)."""
    return (_op_exists("object.skin_weight_transfer")
            and hasattr(bpy.context.scene, "robust_weight_transfer_settings"))


# ---------- stages ----------

def check_base_outputs(base_blend: str, *outputs: str | None) -> None:
    """Reject outputs that identify the input through any spelling or existing alias."""
    base = Path(base_blend).resolve()
    for output in outputs:
        if output is None:
            continue
        dest = Path(output).resolve()
        if dest == base or (dest.exists() and base.exists() and dest.samefile(base)):
            raise ValueError("A fitting output points to the base .blend. Choose a different output path.")


def open_base(base_blend: str, new_blend_path: str) -> None:
    """Open the base .blend, then immediately Save As the new path.

    All subsequent edits happen on the new file; the base is never written.
    """
    check_base_outputs(base_blend, new_blend_path)
    fresh_outputs([base_blend], [new_blend_path])
    _log(f"Opening base {base_blend}")
    bpy.ops.wm.open_mainfile(filepath=base_blend)
    Path(new_blend_path).parent.mkdir(parents=True, exist_ok=True)
    _log(f"Saving as {new_blend_path}")
    result = bpy.ops.wm.save_as_mainfile(filepath=new_blend_path)
    if "FINISHED" not in result or Path(bpy.data.filepath).resolve() != Path(new_blend_path).resolve():
        raise RuntimeError("Initial Save As failed or left the wrong file active. Stopping before fitting.")
    check_base_outputs(base_blend, bpy.data.filepath)


# FBX import flags that avoid bone-hierarchy crashes on vendor rigs (found by
# probes/probe_fbx_flags.py). Shared with the alignment probe so it sees the
# same armature the pipeline does.
FBX_IMPORT_FLAGS = {
    "ignore_leaf_bones": True,
    "automatic_bone_orientation": True,
    "use_anim": False,
    "use_custom_props": False,
}


def import_outfit_fbx(
    fbx_path: str,
    *,
    body_mesh: str = DEFAULT_BODY_MESH,
    armature_name: str = DEFAULT_ARMATURE,
) -> tuple[list[bpy.types.Object], list[bpy.types.Object]]:
    """Import an outfit FBX. Returns (meshes, imported_armatures).

    The imported armatures are tracked separately so the caller can delete
    them after re-parenting meshes to the base armature - vendor outfits ship
    with their own armature (often dozens of bones) that we don't want
    lingering in the scene. ``body_mesh`` / ``armature_name`` are only used
    to anchor the active object for the importer.
    """
    # Blender's FBX importer calls bpy.ops.object.mode_set(mode='EDIT') while
    # building the imported armature's bone hierarchy; that operator's poll
    # check requires an active object. If the scene has no active object set
    # (which can happen right after open_mainfile), the import aborts with
    # "Context missing active object". Force-set one defensively.
    if bpy.context.view_layer.objects.active is None:
        # Prefer the body if present, else the armature, else any object.
        for cand in (body_mesh, armature_name):
            o = bpy.data.objects.get(cand)
            if o is not None:
                bpy.context.view_layer.objects.active = o
                break
        else:
            for o in bpy.data.objects:
                if o.type in {"MESH", "ARMATURE"}:
                    bpy.context.view_layer.objects.active = o
                    break

    # Belt-and-suspenders: force a depsgraph update so the active-object set
    # above propagates to bpy.context.active_object before the importer's
    # internal mode_set EDIT poll runs. Without this, the very first import
    # after open_mainfile + save_as_mainfile (i.e. the start of every pipeline
    # run) crashes with "Context missing active object" deep inside the FBX
    # importer's armature build_hierarchy. Cleanup-and-retry pattern below is
    # the empirically-validated workaround.
    bpy.context.view_layer.update()

    _log(f"Importing FBX {fbx_path}")
    # ignore_leaf_bones + automatic_bone_orientation: required for some vendor
    # FBXes whose armatures have mixed bone/non-bone hierarchies. Without
    # these, Blender's importer can trip on `set_pose_matrix_and_custom_props`
    # with KeyError on a bone name. ignore_leaf_bones drops a bone that is its
    # parent's only child and has no children (the usual "<bone>_end" marker).
    #
    # We deliberately do NOT wrap this call in `_ctx_view3d()`. The FBX
    # importer's recursive set_pose_matrix walk is sensitive to the active
    # window/screen state when bones cross a render-context boundary; on
    # vendor FBXes with non-trivial armatures the override caused
    # `pose.bones["Hips"]` to fail, while the same import works against the
    # same scene without the override. Meshes are always re-parented to the
    # base armature afterwards, so source bone roll/length differences are
    # irrelevant.
    def _do_import():
        return bpy.ops.import_scene.fbx(filepath=fbx_path, **FBX_IMPORT_FLAGS)

    pre = set(bpy.data.objects)
    try:
        _do_import()
    except RuntimeError as e:
        # The "Context missing active object" deep inside build_hierarchy is
        # the single most common pipeline-run flake. Clean up any partial
        # objects from the failed attempt, force a context refresh, and try
        # once more. (Even this retry doesn't always recover - sometimes the
        # pipeline has to be run a second time - but it catches the
        # recoverable cases without the user noticing.)
        if "Context missing active object" not in str(e) and "active object" not in str(e).lower():
            raise
        _log(f"FBX import flake (active-object context lost): {e} - cleaning up partial state and retrying")
        partials = [o for o in bpy.data.objects if o not in pre]
        for o in partials:
            try:
                bpy.data.objects.remove(o, do_unlink=True)
            except Exception:
                pass
        for arm in list(bpy.data.armatures):
            if arm.users == 0:
                try:
                    bpy.data.armatures.remove(arm)
                except Exception:
                    pass
        # Re-anchor active and force depsgraph refresh
        anchor = bpy.data.objects.get(body_mesh) or bpy.data.objects.get(armature_name)
        if anchor is not None:
            bpy.context.view_layer.objects.active = anchor
            try:
                anchor.select_set(True)
            except Exception:
                pass
        bpy.context.view_layer.update()
        # Retry - if it fails again, propagate (caller can run the pipeline a
        # second time as the manual recovery path).
        _do_import()

    new = [o for o in bpy.data.objects if o not in pre]
    meshes = [o for o in new if o.type == "MESH"]
    armatures = [o for o in new if o.type == "ARMATURE"]
    _log(f"Imported {len(new)} new objects ({len(meshes)} meshes, {len(armatures)} armatures)")
    if armatures:
        _log(f"Imported armature(s) to clean up later: {[a.name for a in armatures]}")

    # Apply all transforms (loc + rot + scale) on imported meshes so their
    # mesh data is in world space and object transforms are identity. Without
    # this, vendor outfits ship with a -90X object rotation (the FBX Y-up ->
    # Blender Z-up conversion baked into the object, not the mesh) while a
    # Unity-exported base body often carries +90X. Mesh-local proximity tests
    # in EFit/RWT then compare verts in incompatible frames. Applying
    # transforms normalizes everything to the world frame so downstream
    # operators see a single coordinate system. Done on meshes only - the
    # imported armature is deleted later so its transforms don't matter.
    if meshes:
        bpy.ops.object.select_all(action="DESELECT")
        for m in meshes:
            try:
                m.select_set(True)
                bpy.context.view_layer.objects.active = m
            except Exception:
                pass
        try:
            bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
            _log(f"Applied transforms on {len(meshes)} imported meshes")
        except Exception as e:
            _log(f"WARNING: transform_apply failed on imported meshes: {e}")

    return meshes, armatures


def remove_imported_armatures(armatures: list[bpy.types.Object]) -> list[str]:
    """Delete imported vendor armatures after meshes have been re-parented.

    Returns names of removed armatures (for warnings/logging).
    """
    removed = []
    for arm in list(armatures):
        # Capture the name BEFORE removal - Python wrapper becomes invalid post-delete.
        name = arm.name
        if name not in bpy.data.objects:
            continue  # already gone
        # Sanity check: don't delete an armature that still has mesh children
        children_meshes = [c for c in arm.children if c.type == "MESH"]
        if children_meshes:
            _log(
                f"WARNING: imported armature {name!r} still has mesh children "
                f"{[c.name for c in children_meshes]} - skipping deletion"
            )
            continue
        data = arm.data
        bpy.data.objects.remove(arm, do_unlink=True)
        if data.users == 0:
            bpy.data.armatures.remove(data)
        removed.append(name)
    if removed:
        _log(f"Removed imported armatures: {removed}")
    return removed


def source_rig_for_alignment(armatures):
    """One imported rig is supported; guesswork would move every mesh."""
    if len(armatures) > 1:
        names = ", ".join(arm.name for arm in armatures)
        raise RuntimeError(
            f"ambiguous import: multiple armatures ({names}). "
            "Choose a single-rig FBX or prep and graft each garment separately."
        )
    return armatures[0] if armatures else None


def translate_alignment(meshes, median, *, rigs=()):
    """Translate hierarchy roots exactly once and verify every world-space vertex."""
    bpy.context.view_layer.update()
    before = {m: [m.matrix_world @ v.co for v in m.data.vertices] for m in meshes}
    moving = set(meshes) | set(rigs)
    trans = mathutils.Matrix.Translation(median)
    for obj in moving:
        parent = obj.parent
        while parent is not None and parent not in moving:
            parent = parent.parent
        if parent is None:
            obj.matrix_world = trans @ obj.matrix_world
    bpy.context.view_layer.update()

    # Commit transforms to mesh data so subsequent stages see the translation
    # in object-local coordinates as well as world space.
    _select_only(meshes)
    bpy.ops.object.transform_apply(location=True)
    bpy.context.view_layer.update()

    # Check every vertex after Blender evaluates the hierarchy and applies
    # transforms. Object origins alone can move when geometry stays in place.
    mesh_deltas = {}
    tolerance = 0.0001  # 0.1 mm
    offset = tuple(round(v, 7) for v in median)
    for mesh, start in before.items():
        if not start:
            continue
        if len(mesh.data.vertices) != len(start):
            raise RuntimeError(f"alignment changed vertex count on {mesh.name}")
        deltas = [mesh.matrix_world @ v.co - co for v, co in zip(mesh.data.vertices, start)]
        error = max((delta - median).length for delta in deltas)
        if error > tolerance:
            raise RuntimeError(
                f"alignment moved {mesh.name} by the wrong amount "
                f"(expected {offset} m, maximum vertex error {error * 1000:.3f} mm). "
                "Check the imported mesh's parents and transform constraints."
            )
        measured = [math.fsum(delta[i] for delta in deltas) / len(deltas) for i in range(3)]
        mesh_deltas[mesh.name] = tuple(round(v, 7) for v in measured)
        _log(f"align_to_avatar: {mesh.name} expected {offset} m, "
             f"measured {mesh_deltas[mesh.name]} m (max error {error * 1000:.3f} mm)")

    return mesh_deltas


def align_to_avatar(
    meshes: list[bpy.types.Object],
    source_armature: bpy.types.Object | None,
    target_armature_name: str = DEFAULT_ARMATURE,
    *,
    min_offset: float = 0.005,
) -> dict:
    """Translate outfit meshes so their bind-pose armature aligns with the base.

    A vendor rig can be uniformly offset from the target. This step finds
    matching bones, computes the per-axis median translation and applies it
    to the imported meshes before the elastic fit. It assumes similar rig
    proportions and shared bone names.

    Returns dict with details for logging.
    """
    if source_armature is None:
        return {"applied": False, "reason": "no imported armature"}

    target_arm = bpy.data.objects.get(target_armature_name)
    if target_arm is None:
        return {"applied": False, "reason": f"target armature {target_armature_name!r} not found"}

    src_bones = {b.name: b for b in source_armature.data.bones}
    dst_bones = {b.name: b for b in target_arm.data.bones}
    common = sorted(set(src_bones) & set(dst_bones))
    if not common:
        return {"applied": False, "reason": "no common bone names"}

    # Per-bone world-space offset from src to dst
    bpy.context.view_layer.update()
    offsets = []
    for name in common:
        s = source_armature.matrix_world @ src_bones[name].head_local
        d = target_arm.matrix_world @ dst_bones[name].head_local
        offsets.append(d - s)

    # Per-axis median is robust to a few wildly-mis-rigged bones
    n = len(offsets)
    sx = sorted(o.x for o in offsets)
    sy = sorted(o.y for o in offsets)
    sz = sorted(o.z for o in offsets)
    median = mathutils.Vector((sx[n // 2], sy[n // 2], sz[n // 2]))

    if median.length < min_offset:
        return {
            "applied": False,
            "reason": f"median offset {median.length:.4f}m below threshold {min_offset}m",
            "common_bones": n,
            "median_offset": tuple(round(v, 4) for v in median),
        }

    offset = tuple(round(v, 7) for v in median)
    mesh_deltas = translate_alignment(meshes, median, rigs=(source_armature,))

    _log(f"align_to_avatar: translated outfit by {offset} (median of {n} common bones)")
    return {
        "applied": True,
        "common_bones": n,
        "median_offset": offset,
        "mesh_deltas_m": mesh_deltas,
        "anchor_examples": common[:6],
    }


def align_to_avatar_via_vertex_groups(
    meshes: list[bpy.types.Object],
    target_armature_name: str = DEFAULT_ARMATURE,
    *,
    body_mesh: str = DEFAULT_BODY_MESH,
    min_offset: float = 0.005,
) -> dict:
    """Fallback alignment for mesh-only FBXes (no source armature).

    Some vendor 'Mesh' variants ship the meshes weighted to bone names but
    no actual armature object. align_to_avatar bails because it has no source
    bones to compare. This fallback uses the vertex-group weights on the
    imported meshes to figure out where each bone *should* be in the outfit's
    space, then compares to the avatar armature.

    Algorithm: walk every vertex group on every outfit mesh; if the group
    name matches a bone in the avatar armature, find vertices strongly
    weighted (>=0.5) to it and compute their centroid in world space -
    that's the outfit's implied bone position. Compare to the avatar's
    bone head_local. Per-axis median across all matched bones gives the
    translation.

    The set of anchor bones is computed dynamically from intersection of
    outfit vertex-group names and avatar bone names - no hardcoded list,
    so vendors with quirky bone naming still work as long as the names
    match the avatar.

    Returns dict with details for logging. Falls back to bbox-vertical-
    center alignment against ``body_mesh`` if no anchor bones could be
    matched. Verify the fallback visually because a garment's silhouette can shift its bounding box.
    """
    target_arm = bpy.data.objects.get(target_armature_name)
    if target_arm is None:
        return {"applied": False, "reason": f"target armature {target_armature_name!r} not found"}

    # Build avatar bone -> world-position lookup
    target_bones: dict[str, mathutils.Vector] = {}
    for b in target_arm.data.bones:
        target_bones[b.name] = target_arm.matrix_world @ b.head_local

    # Discover the candidate anchor set: every VG name on the outfit meshes
    # that ALSO matches an avatar bone name. Logged so the user can see
    # which bones we used.
    outfit_vg_names: set[str] = set()
    for m in meshes:
        if m.type != "MESH":
            continue
        for vg in m.vertex_groups:
            outfit_vg_names.add(vg.name)
    candidate_anchors = sorted(outfit_vg_names & target_bones.keys())
    _log(f"VG-anchor: {len(outfit_vg_names)} outfit VGs, "
         f"{len(target_bones)} avatar bones, {len(candidate_anchors)} matched names")
    if candidate_anchors:
        sample = candidate_anchors[:8]
        _log(f"VG-anchor: matched bones (first 8): {sample}")

    # For each candidate, compute the centroid of all outfit verts strongly
    # weighted to it. Skinning weights tell us where that bone would sit if
    # there were an armature.
    offsets = []
    matched_anchors = []
    for bone_name in candidate_anchors:
        accum = mathutils.Vector((0.0, 0.0, 0.0))
        count = 0
        for m in meshes:
            if m.type != "MESH":
                continue
            vg = m.vertex_groups.get(bone_name)
            if vg is None:
                continue
            vg_idx = vg.index
            wm = m.matrix_world
            for v in m.data.vertices:
                w = 0.0
                for g in v.groups:
                    if g.group == vg_idx:
                        w = g.weight
                        break
                if w >= 0.5:
                    accum += wm @ v.co
                    count += 1
        if count > 0:
            implied_pos = accum / count
            offsets.append((bone_name, target_bones[bone_name] - implied_pos, count))
            matched_anchors.append(bone_name)

    if not offsets:
        # Nothing weighted >= 0.5 to any matched bone - fall back to bbox
        _log("VG-anchor: no vertices weighted >=0.5 to any matched bone - "
             "falling back to bbox center")
        return _align_via_bbox_center(meshes, body_mesh, min_offset=min_offset)

    # Per-axis median across the matched anchors
    n = len(offsets)
    sx = sorted(o[1].x for o in offsets)
    sy = sorted(o[1].y for o in offsets)
    sz = sorted(o[1].z for o in offsets)
    median = mathutils.Vector((sx[n // 2], sy[n // 2], sz[n // 2]))

    if median.length < min_offset:
        return {
            "applied": False,
            "method": "vertex_groups",
            "reason": f"median offset {median.length:.4f}m below threshold {min_offset}m",
            "anchors": matched_anchors,
            "median_offset": tuple(round(v, 4) for v in median),
        }

    mesh_deltas = translate_alignment(meshes, median)

    _log(f"align_to_avatar_via_vertex_groups: translated outfit by "
         f"{tuple(round(v,4) for v in median)} using {len(matched_anchors)} anchor(s)")
    if len(matched_anchors) <= 12:
        _log(f"  anchors: {matched_anchors}")
    else:
        _log(f"  anchors (first 12 of {len(matched_anchors)}): {matched_anchors[:12]}")

    return {
        "applied": True,
        "method": "vertex_groups",
        "anchors": matched_anchors,
        "median_offset": tuple(round(v, 7) for v in median),
        "mesh_deltas_m": mesh_deltas,
    }


def _align_via_bbox_center(
    meshes: list[bpy.types.Object],
    body_mesh_name: str = DEFAULT_BODY_MESH,
    *,
    min_offset: float = 0.005,
) -> dict:
    """Last-resort alignment: match outfit Z-center to body Z-center.

    Used when the FBX has no source armature AND the vertex-group anchors
    don't match any avatar bones. Won't be perfect for top-only or
    bottom-only outfits (their geometric center isn't the body center) but
    gets full-body outfits close enough that EFit can finish the job.
    """
    body = bpy.data.objects.get(body_mesh_name)
    if not body:
        return {"applied": False, "reason": f"body mesh {body_mesh_name!r} not found"}

    omin, omax = _bbox(meshes)
    bmin, bmax = _bbox([body])
    delta_z = (bmin.z + bmax.z) / 2 - (omin.z + omax.z) / 2

    if abs(delta_z) < min_offset:
        return {
            "applied": False,
            "method": "bbox_center",
            "reason": f"bbox z-center already aligned (delta={delta_z:.4f}m)",
        }

    mesh_deltas = translate_alignment(meshes, mathutils.Vector((0.0, 0.0, delta_z)))

    _log(f"_align_via_bbox_center: translated outfit z by {delta_z:.4f}m to "
         f"match body z-center (caveat: only correct for full-body outfits)")

    return {
        "applied": True,
        "method": "bbox_center",
        "z_delta": round(delta_z, 7),
        "mesh_deltas_m": mesh_deltas,
    }


def orient_outfit(
    meshes: list[bpy.types.Object],
    body_mesh: str = DEFAULT_BODY_MESH,
    *,
    allow_rotation: bool = True,
) -> dict:
    """Apply rotation/scale heuristics so outfit roughly aligns with body.

    ``allow_rotation=False`` skips Rule 1 (the -90X "Y-up" flip). That rule
    misfires on winged or floaty outfits (wings/floaties make the Y extent
    look like a lying-down mesh) and tips them onto their back; after the
    import's transform_apply most outfits are already upright. Always check a
    side-view preview.

    Returns dict of decisions made (for warnings/logging).
    """
    decisions = []
    if not meshes:
        return {"decisions": decisions, "warnings": ["no meshes to orient"]}

    body = bpy.data.objects.get(body_mesh)
    body_bb_min, body_bb_max = _bbox([body]) if body else (None, None)

    mn, mx = _bbox(meshes)
    extent = mx - mn
    _log(f"Outfit pre-orient bbox: min={tuple(round(v,3) for v in mn)} max={tuple(round(v,3) for v in mx)}")

    _select_only(meshes)

    # Rule 1: Z-up vs Y-up. Use Y/Z ratio against body's Y/Z ratio rather than
    # absolute thresholds - rigid props (wings, tails, halos) can push the
    # combined Z extent above 0.3 even when the cloth meshes are clearly Y-up.
    # Humanoid Z-up: Y/Z << 1 (tall in Z, narrow in Y). Y-up outfit: Y/Z >> 1.
    if body is not None and allow_rotation:
        body_extent = body_bb_max - body_bb_min
        body_yz = body_extent.y / max(body_extent.z, 1e-6)
        outfit_yz = extent.y / max(extent.z, 1e-6)
        # Body is humanoid (Z-up). If outfit Y/Z is more than 2x body Y/Z and
        # outfit is the right scale (not a tiny accessory), it's Y-up.
        if body_extent.z > 0.5 and outfit_yz > body_yz * 2.0 and extent.y > 0.5:
            decisions.append(
                f"rotated -90X (Y/Z ratio outfit={outfit_yz:.2f} vs body={body_yz:.2f})"
            )
            for o in meshes:
                o.rotation_euler[0] += -math.pi / 2
            bpy.ops.object.transform_apply(rotation=True)
            mn, mx = _bbox(meshes)
            extent = mx - mn
    elif not allow_rotation:
        _log("orient_outfit: rotation rule disabled by caller")

    # Rule 2: scale. If outfit max dim > 5m, divide by 100 (cm units).
    # (The tiny -> x100 branch is a hazard for accessory-only FBXes; check the
    # decision log when an accessory comes out huge.)
    max_dim = max(extent)
    if max_dim > 5.0:
        decisions.append(f"scaled by 0.01 (outfit appeared in cm: max_dim={max_dim:.2f})")
        for o in meshes:
            o.scale *= 0.01
        bpy.ops.object.transform_apply(scale=True)
        mn, mx = _bbox(meshes)
        extent = mx - mn
    elif max_dim < 0.5 and body is not None:
        # Possibly in inches or mm - try 100x
        decisions.append(f"scaled by 100 (outfit appeared tiny: max_dim={max_dim:.3f})")
        for o in meshes:
            o.scale *= 100.0
        bpy.ops.object.transform_apply(scale=True)
        mn, mx = _bbox(meshes)
        extent = mx - mn

    # Rule 3: translate to body center if offset.
    if body is not None:
        outfit_center = (mn + mx) / 2
        body_center = (body_bb_min + body_bb_max) / 2
        offset = body_center - outfit_center
        if offset.length > 0.5:
            decisions.append(f"translated by {tuple(round(v,3) for v in offset)} to body center")
            for o in meshes:
                o.location += offset
            bpy.ops.object.transform_apply(location=True)

    mn, mx = _bbox(meshes)
    _log(f"Outfit post-orient bbox: min={tuple(round(v,3) for v in mn)} max={tuple(round(v,3) for v in mx)}")
    _log(f"Decisions: {decisions}")
    return {"decisions": decisions, "warnings": [f"orient: {d}" for d in decisions]}


def _authored_shape_keys(mesh):
    keys = mesh.data.shape_keys
    return {key.name for key in keys.key_blocks[1:]} if keys else set()


def _warn_missing_shape_keys(mesh, authored_keys, warnings):
    missing = authored_keys - _authored_shape_keys(mesh)
    if missing:
        msg = (f"Elastic Clothing Fit removed shape keys from {mesh.name}: "
               f"{', '.join(sorted(missing))}. Use the checkpoint graft to retain them.")
        warnings.append(msg)
        _warn(msg)


def fit_elastic(
    meshes: list[bpy.types.Object],
    body_mesh: str = DEFAULT_BODY_MESH,
    style: str = "default",
) -> dict:
    """Run Elastic Clothing Fit on each outfit mesh.

    Verified operator: bpy.ops.efit.fit (add-on: Elastic Clothing Fit v1.0.6,
    module ``elastic_fit``). The operator does NOT use selection - it reads
    scene.efit_props.clothing_obj and scene.efit_props.body_obj. We set those
    per mesh, then call.

    Pre-conditions enforced by the add-on:
      - clothing_obj must not have shape keys (run efit.clear_blockers first)
      - clothing_obj must not have unapplied modifiers
    We auto-run efit.clear_blockers on each outfit mesh to handle this.

    Raises RuntimeError when the add-on isn't enabled; run_pipeline checks
    efit_available() first and skips the fit with a WARN instead.
    """
    body = bpy.data.objects.get(body_mesh)
    if body is None:
        raise RuntimeError(f"Body mesh {body_mesh!r} not found in scene")

    with _ctx_view3d():
        return _fit_elastic_inner(meshes, body, body_mesh, style)


def _build_hull_proxy_manual(body):
    """Build a convex-hull mesh of the body without using bpy.ops.object.duplicate.

    The add-on's _efit_create_hull_proxy uses bpy.ops.object.duplicate which
    consistently fails in scripted (MCP/headless) contexts (returns
    non-FINISHED). The add-on then logs "Could not create hull proxy" and
    falls back to fitting against the actual body - which leaves cloth pulled
    into concavities (hip-dip, inner thigh, armpit gaps).

    This rewrites Elastic Clothing Fit 1.0.6's _efit_create_hull_proxy
    (Copyright (C) 2026 .Staples., GPL-3.0-or-later). It retains the hull and
    cleanup approach and creates the input mesh without the duplicate operator:
    create a fresh Mesh datablock, populate it with body's vertices in
    world-space, run bmesh.ops.convex_hull on those verts, delete the
    interior/unused geometry it tags, return the new object. The hull's
    matrix_world is identity (verts already in world-space), so when EFit's
    shrinkwrap targets it, world-space queries resolve correctly.

    The add-on's pipeline uses the hull ONLY for the shrinkwrap step (then
    deletes it). Subsequent steps (BVH transfer, normal lookup, offset tuning)
    use the original body. By monkey-patching _efit_create_hull_proxy with
    this builder, the rest of the add-on's flow stays intact - we just supply
    the hull it can't build itself.

    Returns the new hull object (caller responsible for deletion).
    """
    import bmesh
    new_mesh = bpy.data.meshes.new("EFITHullProxy_Manual")
    new_obj = bpy.data.objects.new("EFITHullProxy_Manual", new_mesh)
    bpy.context.collection.objects.link(new_obj)

    bm = bmesh.new()
    body_mat = body.matrix_world
    for v in body.data.vertices:
        bm.verts.new(body_mat @ v.co)
    bm.verts.ensure_lookup_table()

    res = bmesh.ops.convex_hull(bm, input=bm.verts)
    interior = set(res.get("geom_interior", []))
    unused = set(res.get("geom_unused", []))
    to_del = [g for g in (interior | unused) if isinstance(g, bmesh.types.BMFace)]
    if to_del:
        bmesh.ops.delete(bm, geom=to_del, context="FACES")

    bm.to_mesh(new_mesh)
    bm.free()
    new_mesh.update()
    return new_obj


def _patch_efit_hull_proxy():
    """Monkey-patch the add-on's _efit_create_hull_proxy to use our builder.

    Returns a (pipeline_original, operators_original) tuple so the caller can
    restore both. Returns None if the add-on isn't loaded.

    NOTE: We must patch BOTH `elastic_fit.pipeline._efit_create_hull_proxy`
    AND `elastic_fit.operators._efit_create_hull_proxy`. The operators module
    does `from .pipeline import _efit_create_hull_proxy` which binds the name
    in the operators module at import time - so the operator's call site
    still resolves to the ORIGINAL function unless we also patch the
    operators module's binding. (Tested empirically - patching only pipeline
    has no effect on what the operator actually calls.)
    """
    try:
        from elastic_fit import pipeline as efit_pipeline
        from elastic_fit import operators as efit_operators
    except ImportError:
        return None
    pipeline_original = getattr(efit_pipeline, "_efit_create_hull_proxy", None)
    operators_original = getattr(efit_operators, "_efit_create_hull_proxy", None)
    if pipeline_original is None or operators_original is None:
        return None

    def _patched(context, body):
        try:
            hull = _build_hull_proxy_manual(body)
            _log(f"hull-proxy patched-build: verts={len(hull.data.vertices)}, polys={len(hull.data.polygons)}")
            return hull
        except Exception as e:
            _log(f"WARNING: patched hull builder failed ({e}) - add-on falls back to direct-body fitting")
            return None

    efit_pipeline._efit_create_hull_proxy = _patched
    efit_operators._efit_create_hull_proxy = _patched
    return (pipeline_original, operators_original)


def _patch_efit_create_proxy():
    """Monkey-patch the add-on's _efit_create_proxy with a complete replacement
    that bypasses the catch-22 the add-on hits in scripted contexts.

    The add-on's original _efit_create_proxy:
        1. duplicates cloth via `bpy.ops.object.duplicate(linked=False)`
        2. reads `proxy = context.active_object` (expects new dup to be active)
        3. strips modifiers, subdivides, returns proxy

    In an MCP context, step (1) cancels (returns non-FINISHED) without an
    explicit `temp_override` providing active/selected. But WITH
    temp_override, step (2) breaks: the override pins
    `context.active_object` to the original cloth, so the add-on thinks the
    dup IS the cloth and bails ("Could not create proxy mesh"). Set-diff over
    `bpy.data.objects` works around both problems.

    Same module-binding gotcha as _patch_efit_hull_proxy: we have to patch
    both `elastic_fit.pipeline` and `elastic_fit.operators` because
    operators.py imported the name at module load.

    Returns (pipeline_original, operators_original) for restore, or None.
    """
    try:
        from elastic_fit import pipeline as efit_pipeline
        from elastic_fit import operators as efit_operators
        from elastic_fit.pipeline import EFIT_PREFIX, _calc_subdivisions
    except ImportError:
        return None
    pipeline_original = getattr(efit_pipeline, "_efit_create_proxy", None)
    operators_original = getattr(efit_operators, "_efit_create_proxy", None)
    if pipeline_original is None or operators_original is None:
        return None

    import numpy as _np  # local import - only loaded when patch runs

    # Adapted from Elastic Clothing Fit 1.0.6, pipeline._efit_create_proxy.
    # Copyright (C) 2026 .Staples.
    # SPDX-License-Identifier: GPL-3.0-or-later
    # Modified for TailorRush: duplicate and apply subdivision under explicit
    # Blender context overrides, and identify the new object by set difference.
    def _patched(context, cloth, p):
        # 1) Duplicate inside temp_override so the duplicate operator's poll
        # sees a valid active+selection. Snapshot bpy.data.objects pre/post so
        # we can identify the new object regardless of whether the override
        # propagates the active-object update.
        bpy.ops.object.select_all(action="DESELECT")
        cloth.select_set(True)
        context.view_layer.objects.active = cloth
        pre = set(bpy.data.objects)
        override_ctx = {
            "active_object": cloth,
            "object": cloth,
            "selected_objects": [cloth],
            "selected_editable_objects": [cloth],
        }
        with bpy.context.temp_override(**override_ctx):
            ret = bpy.ops.object.duplicate(linked=False)
        if "FINISHED" not in ret:
            return None, 0, 0
        new_objs = list(set(bpy.data.objects) - pre)
        if len(new_objs) != 1:
            return None, 0, 0
        proxy = new_objs[0]
        proxy.name = f"{EFIT_PREFIX}Proxy"

        # 2) Make proxy active OUTSIDE the temp_override so subsequent
        # modifier-apply ops act on it (and not on the pinned cloth).
        bpy.ops.object.select_all(action="DESELECT")
        proxy.select_set(True)
        bpy.context.view_layer.objects.active = proxy

        # Strip modifiers - proxy should be plain rest-pose mesh.
        for m in list(proxy.modifiers):
            proxy.modifiers.remove(m)

        # 3) Compute current triangle count and subdivision target.
        _lt = _np.empty(len(proxy.data.polygons), dtype=_np.int32)
        proxy.data.polygons.foreach_get("loop_total", _lt)
        current_tris = int(_np.sum(_np.maximum(0, _lt - 2)))
        subdiv_levels = _calc_subdivisions(current_tris, p.proxy_triangles)

        if subdiv_levels > 0:
            mod_sub = proxy.modifiers.new("_temp_subdiv", "SUBSURF")
            mod_sub.levels = subdiv_levels
            mod_sub.render_levels = subdiv_levels
            mod_sub.subdivision_type = "SIMPLE"
            proxy_override = {
                "active_object": proxy,
                "object": proxy,
                "selected_objects": [proxy],
                "selected_editable_objects": [proxy],
            }
            with bpy.context.temp_override(**proxy_override):
                bpy.ops.object.modifier_apply(modifier=mod_sub.name)

        _lt2 = _np.empty(len(proxy.data.polygons), dtype=_np.int32)
        proxy.data.polygons.foreach_get("loop_total", _lt2)
        actual_tris = int(_np.sum(_np.maximum(0, _lt2 - 2)))

        if proxy.data.validate(verbose=False):
            proxy.data.update()

        return proxy, actual_tris, subdiv_levels

    efit_pipeline._efit_create_proxy = _patched
    efit_operators._efit_create_proxy = _patched
    return (pipeline_original, operators_original)


def _restore_efit_patches(hull_original, proxy_original) -> None:
    """Put the add-on's original builders back in both module bindings so the
    patch doesn't leak into later operations in the same Blender session."""
    if hull_original is None and proxy_original is None:
        return
    try:
        from elastic_fit import pipeline as efit_pipeline
        from elastic_fit import operators as efit_operators
    except ImportError:
        return
    if hull_original is not None:
        efit_pipeline._efit_create_hull_proxy = hull_original[0]
        efit_operators._efit_create_hull_proxy = hull_original[1]
    if proxy_original is not None:
        efit_pipeline._efit_create_proxy = proxy_original[0]
        efit_operators._efit_create_proxy = proxy_original[1]


def _fit_elastic_inner(meshes, body, body_mesh, style):
    if not efit_available():
        ops_dump = sorted(
            n for n in dir(bpy.ops)
            if any(k in n.lower() for k in ("elast", "ecf", "clothing", "efit"))
        )
        raise RuntimeError(
            f"bpy.ops.efit.fit not registered - is the Elastic Clothing Fit add-on enabled? "
            f"Matching namespaces: {ops_dump}"
        )

    # Replace the add-on's hull-proxy builder with ours (which doesn't use the
    # failing bpy.ops.object.duplicate). When use_proxy_hull=True is set on
    # any per-mesh fit, the add-on will call our builder and successfully get
    # a convex hull - preventing cloth from pulling into hip-dip / inner-thigh
    # / armpit concavities.
    _hull_original = _patch_efit_hull_proxy()
    if _hull_original is not None:
        _log("EFit hull-proxy: monkey-patched to use bypass builder (no bpy.ops.object.duplicate)")

    # Same scripted-context issue affects the add-on's _efit_create_proxy (the
    # CLOTH proxy, not the hull). Wrap with temp_override so the duplicate
    # call inside finds a valid active/selected object. Without this every
    # fit pass aborts with "Could not create proxy mesh."
    _proxy_original = _patch_efit_create_proxy()
    if _proxy_original is not None:
        _log("EFit cloth-proxy: monkey-patched with temp_override wrapper")

    warnings = []
    unchanged: list[str] = []
    moved_mm: dict[str, float] = {}
    op_path = "efit.fit"
    props = bpy.context.scene.efit_props

    try:
        # Merge base EFIT_SETTINGS with the style preset (style overrides win).
        style_overrides = STYLE_PRESETS.get(style, {})
        if style not in STYLE_PRESETS:
            warnings.append(f"unknown style {style!r}; using 'default'")
            style = "default"
            style_overrides = STYLE_PRESETS.get(style, {})
        effective_settings = {**EFIT_SETTINGS, **style_overrides}
        _log(f"EFit style: {style} (overrides: {sorted(style_overrides.keys())})")

        # Apply settings once (they're scene-global)
        for key, value in effective_settings.items():
            if hasattr(props, key):
                try:
                    setattr(props, key, value)
                except (TypeError, ValueError) as e:
                    _log(f"could not set efit_props.{key}={value}: {e}")
        _log(f"EFit settings applied: hull={props.use_proxy_hull}, "
             f"proximity_falloff={props.use_proximity_falloff}, "
             f"offset={props.offset:.4f}, smooth_iter={props.smooth_iterations}, "
             f"disp_smooth_passes={props.disp_smooth_passes}, "
             f"laplacian={props.post_laplacian}, proxy_tris={props.proxy_triangles}")
        _log(f"Running {EFIT_PASSES} pass(es) per mesh")

        for mesh in meshes:
            if not _is_alive(mesh):
                warnings.append("mesh freed before fit could start (skipping)")
                continue
            if is_rigid_prop(mesh.name):
                _log(f"skipping efit.fit on rigid prop: {mesh.name}")
                warnings.append(f"rigid prop (no fit): {mesh.name}")
                continue
            # Always start from a clean slate per mesh - a previous mesh's
            # leftover preview poisons the next call's poll() in headless mode.
            try:
                bpy.ops.efit.preview_cancel()
            except Exception:
                pass
            # efit.fit has returned FINISHED, echoed its settings and left the mesh
            # byte-identical when run headless (twice on real outfits, 1.0.6), while it
            # does move the synthetic smoke garment: measure every mesh, don't trust
            before_cos = [v.co.copy() for v in mesh.data.vertices]
            authored_keys = _authored_shape_keys(mesh)
            for pass_idx in range(1, EFIT_PASSES + 1):
                # The add-on reads from scene properties - set them before each call.
                props.clothing_obj = mesh
                props.body_obj = body

                # Make the mesh the active+only selected object in OBJECT mode so
                # modifier_apply.poll() inside efit.preview_apply has the context
                # it needs. Without this, headless (--background) Blender fails
                # with: 'Operator bpy.ops.object.modifier_apply.poll() failed,
                # context is incorrect'. The MCP-driven path doesn't hit this
                # because the live editor maintains a valid context for us.
                try:
                    if bpy.context.object and bpy.context.object.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
                except Exception:
                    pass
                _select_only([mesh])
                bpy.context.view_layer.objects.active = mesh

                # Build a context override so EFit's nested operators find
                # the right active object even when --background has no UI.
                override_ctx = {
                    "active_object": mesh,
                    "object": mesh,
                    "selected_objects": [mesh],
                    "selected_editable_objects": [mesh],
                }

                # Clear shape keys / blocker modifiers if present. clear_blockers
                # internally calls shape_key_remove whose poll requires an active
                # object with shape keys; in --background mode the active object
                # isn't propagated unless we override the context here too.
                try:
                    with bpy.context.temp_override(**override_ctx):
                        bpy.ops.efit.clear_blockers()
                except (AttributeError, RuntimeError) as e:
                    _log(f"efit.clear_blockers failed on {mesh.name}: {e} (continuing)")

                try:
                    with bpy.context.temp_override(**override_ctx):
                        bpy.ops.efit.fit()
                    _log(f"efit.fit pass {pass_idx}/{EFIT_PASSES} completed on {mesh.name}")
                    # efit.fit leaves a live preview in the add-on's cache.
                    # Without applying or cancelling it, the next fit's poll
                    # returns False with 'context is incorrect'. Apply commits
                    # the deformation.
                    try:
                        with bpy.context.temp_override(**override_ctx):
                            bpy.ops.efit.preview_apply()
                    except (AttributeError, RuntimeError) as e:
                        _log(f"efit.preview_apply failed on {mesh.name}: {e}")
                        # Cancel the leftover preview so the NEXT mesh isn't
                        # blocked by a poisoned state.
                        try:
                            with bpy.context.temp_override(**override_ctx):
                                bpy.ops.efit.preview_cancel()
                        except Exception:
                            pass
                        warnings.append(
                            f"preview_apply failed on {mesh.name} pass {pass_idx}: {e}"
                        )
                        break  # don't try further passes if apply broke
                except RuntimeError as e:
                    warnings.append(
                        f"efit.fit pass {pass_idx} failed on {mesh.name}: {e}"
                    )
                    _log(warnings[-1])
                    # Cancel any half-state so subsequent meshes can still fit.
                    try:
                        with bpy.context.temp_override(**override_ctx):
                            bpy.ops.efit.preview_cancel()
                    except Exception:
                        pass
                    break  # abort remaining passes for this mesh
            if _is_alive(mesh):
                _warn_missing_shape_keys(mesh, authored_keys, warnings)
            if _is_alive(mesh) and len(mesh.data.vertices) == len(before_cos):
                moved = max(((v.co - b).length for v, b in zip(mesh.data.vertices, before_cos)), default=0.0)
                moved_mm[mesh.name] = round(moved * 1000.0, 3)
                if moved < EFIT_MIN_MOVE_M:
                    unchanged.append(mesh.name)
                    msg = (f"Elastic Clothing Fit left {mesh.name} unchanged (max move {moved * 1000.0:.3f} mm); "
                           f"the operator can report success without fitting, notably in background Blender. "
                           f"Fit it in a live Blender session or treat the result as unfitted")
                    warnings.append(msg)
                    _warn(msg)
    finally:
        # Restore the add-on's original builders (both modules) so we don't
        # leak the patch into other operations in this Blender session.
        _restore_efit_patches(_hull_original, _proxy_original)

    return {
        "warnings": warnings,
        "operator": op_path,
        "passes": EFIT_PASSES,
        "unchanged": unchanged,
        "moved_mm": moved_mm,
        "settings": {k: getattr(props, k, None) for k in
                     ("use_proxy_hull", "use_proximity_falloff", "offset",
                      "smooth_iterations", "disp_smooth_passes", "proxy_triangles")},
    }


def refit_mesh(
    mesh_name: str,
    body_mesh: str = DEFAULT_BODY_MESH,
    *,
    extra_passes: int = 3,
    fit_amount: float = 0.82,
    offset: float = 0.003,
    proximity_end: float = 0.02,
) -> dict:
    """Run additional EFit passes on ONE specific mesh with tighter-than-default
    settings, starting from its CURRENT geometry (post-pipeline state).

    Use case: the pipeline finished, most of the outfit fits well, but ONE
    mesh has lingering clipping (commonly from vendor-mesh asymmetry - left
    side fits but right doesn't). Re-fitting the whole outfit is overkill.
    Call this with just the offending mesh name, and it does N more passes
    on that mesh alone using more aggressive settings.

    Settings default to a "tighter than the pipeline default" profile:
    fit_amount=0.82 (close to but below the 0.85 cliff), offset=3mm,
    proximity_end=2cm (tight reach). Override per call as needed.

    Returns a dict with details (vert count, settings used, warnings).
    Re-runs the hull-proxy monkey-patch automatically.
    """
    body = bpy.data.objects.get(body_mesh)
    mesh = bpy.data.objects.get(mesh_name)
    if body is None:
        raise RuntimeError(f"Body mesh {body_mesh!r} not found")
    if mesh is None:
        raise RuntimeError(f"Mesh {mesh_name!r} not found")
    if mesh.type != "MESH":
        raise RuntimeError(f"{mesh_name!r} is not a mesh (type={mesh.type})")
    if not efit_available():
        raise RuntimeError("bpy.ops.efit.fit not registered - is the Elastic Clothing Fit add-on enabled?")

    warnings: list[str] = []
    authored_keys = _authored_shape_keys(mesh)
    with _ctx_view3d():
        _hull_original = _patch_efit_hull_proxy()
        _proxy_original = _patch_efit_create_proxy()

        try:
            props = bpy.context.scene.efit_props
            # Apply tight overrides
            props.fit_amount = fit_amount
            props.offset = offset
            props.use_proximity_falloff = True
            props.proximity_end = proximity_end
            props.proximity_curve = "SMOOTH"
            props.use_proxy_hull = True
            props.smooth_iterations = 22
            props.post_laplacian = True
            props.laplacian_iterations = 2
            props.proxy_triangles = 600000
            _log(f"refit_mesh: {mesh_name} settings - fit_amount={fit_amount}, offset={offset}, proximity_end={proximity_end}, passes={extra_passes}")

            override_ctx = {
                "active_object": mesh,
                "object": mesh,
                "selected_objects": [mesh],
                "selected_editable_objects": [mesh],
            }
            for pass_idx in range(1, extra_passes + 1):
                props.clothing_obj = mesh
                props.body_obj = body
                # Object mode + selected/active so headless modifier_apply works.
                try:
                    if bpy.context.object and bpy.context.object.mode != "OBJECT":
                        bpy.ops.object.mode_set(mode="OBJECT")
                except Exception:
                    pass
                _select_only([mesh])
                bpy.context.view_layer.objects.active = mesh
                try:
                    with bpy.context.temp_override(**override_ctx):
                        bpy.ops.efit.clear_blockers()
                except (AttributeError, RuntimeError) as e:
                    _log(f"  efit.clear_blockers warning: {e} (continuing)")
                try:
                    with bpy.context.temp_override(**override_ctx):
                        bpy.ops.efit.fit()
                    _log(f"  efit.fit pass {pass_idx}/{extra_passes} OK on {mesh_name}")
                    try:
                        with bpy.context.temp_override(**override_ctx):
                            bpy.ops.efit.preview_apply()
                    except Exception as e:
                        _log(f"  efit.preview_apply failed: {e}")
                        warnings.append(f"preview_apply failed pass {pass_idx}: {e}")
                        try:
                            with bpy.context.temp_override(**override_ctx):
                                bpy.ops.efit.preview_cancel()
                        except Exception:
                            pass
                        break
                except RuntimeError as e:
                    warnings.append(f"efit.fit pass {pass_idx} failed: {e}")
                    _log(warnings[-1])
                    try:
                        with bpy.context.temp_override(**override_ctx):
                            bpy.ops.efit.preview_cancel()
                    except Exception:
                        pass
                    break
        finally:
            _restore_efit_patches(_hull_original, _proxy_original)

    if _is_alive(mesh):
        _warn_missing_shape_keys(mesh, authored_keys, warnings)
    return {
        "mesh": mesh_name,
        "passes": extra_passes,
        "fit_amount": fit_amount,
        "offset": offset,
        "proximity_end": proximity_end,
        "warnings": warnings,
        "vert_count": len(mesh.data.vertices),
    }


def parent_to_armature(meshes: list[bpy.types.Object], armature_name: str = DEFAULT_ARMATURE) -> None:
    arm = bpy.data.objects.get(armature_name)
    if arm is None:
        raise RuntimeError(f"Armature {armature_name!r} not found")
    if arm.type != "ARMATURE":
        raise RuntimeError(f"Object {armature_name!r} is not an Armature (type={arm.type})")

    # Filter out any dead refs left by an earlier failed fit - EFit can free
    # source meshes during cancellation, leaving stale entries in the list.
    live_meshes = [m for m in meshes if _is_alive(m)]
    if not live_meshes:
        raise RuntimeError(
            "parent_to_armature: no surviving outfit meshes - every mesh "
            "failed the fit stage. Check the EFit error output above."
        )
    if len(live_meshes) < len(meshes):
        _log(
            f"parent_to_armature: {len(meshes) - len(live_meshes)} "
            f"of {len(meshes)} meshes were freed by failed fits; continuing with "
            f"{len(live_meshes)} survivor(s)"
        )

    _select_only(live_meshes + [arm])
    bpy.context.view_layer.objects.active = arm
    # ARMATURE_NAME (empty groups, no auto weights) - weights come from the
    # transfer step (or stay the vendor's in the checkpoint flow).
    # parent_set's poll requires a 3D-View context when one exists.
    # keep_transform=True preserves the child's world position by updating
    # matrix_parent_inverse - critical because vendor outfit meshes were
    # parented to their own armature at world identity, and the destination
    # armature often has a non-identity rotation. Without this, the meshes
    # get rotated 90 degrees around X relative to the body.
    with _ctx_view3d():
        bpy.ops.object.parent_set(type="ARMATURE_NAME", keep_transform=True)
    # Strip any pre-existing armature modifiers (vendor leftovers often have
    # object=None after their armature was deleted in remove_imported_armatures -
    # those don't deform anything but the FBX exporter still emits them, so
    # Unity ends up with phantom skin clusters). Then add exactly one pointing
    # at the base armature.
    for m in live_meshes:
        for mod in [md for md in m.modifiers if md.type == "ARMATURE"]:
            m.modifiers.remove(mod)
        mod = m.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = arm
        mod.use_vertex_groups = True


def _bind_to_nearest_bone(mesh: bpy.types.Object, armature_name: str = DEFAULT_ARMATURE) -> None:
    """Last-resort: assign every vertex weight 1.0 to the bone whose head is
    closest to the mesh's bbox center. The mesh becomes a rigid prop
    parented to that bone (no deformation) instead of a totally static
    mesh stuck at bind pose.

    Used for accessories (heels, halos, wings) that don't have a continuous
    surface match with the body and so fail both RWT and data_transfer.
    """
    arm = bpy.data.objects.get(armature_name)
    if arm is None or arm.type != "ARMATURE":
        _log(f"  nearest-bone bind: armature {armature_name!r} not found - {mesh.name} left unweighted")
        return

    # Mesh bbox center in world space
    mn = mathutils.Vector((float("inf"),) * 3)
    mx = mathutils.Vector((float("-inf"),) * 3)
    for c in mesh.bound_box:
        wp = mesh.matrix_world @ mathutils.Vector(c)
        mn = mathutils.Vector((min(mn.x, wp.x), min(mn.y, wp.y), min(mn.z, wp.z)))
        mx = mathutils.Vector((max(mx.x, wp.x), max(mx.y, wp.y), max(mx.z, wp.z)))
    center = (mn + mx) / 2

    # Find nearest bone head in world space
    best_bone = None
    best_dist = float("inf")
    arm_world = arm.matrix_world
    for bone in arm.data.bones:
        head = arm_world @ bone.head_local
        d = (head - center).length
        if d < best_dist:
            best_dist = d
            best_bone = bone.name

    if best_bone is None:
        return

    # Assign all verts weight 1.0 to that bone
    vg = mesh.vertex_groups.new(name=best_bone)
    indices = list(range(len(mesh.data.vertices)))
    vg.add(indices, 1.0, "REPLACE")
    _log(f"  bound {mesh.name} wholesale to {best_bone!r} (dist={best_dist:.3f}m)")


def weighted_group_count(mesh: bpy.types.Object) -> int:
    """How many vertex groups carry real weight on this mesh."""
    hit = set()
    for v in mesh.data.vertices:
        for g in v.groups:
            if g.weight > 1e-4:
                hit.add(g.group)
    return len(hit)


def _flag_single_bone(target_meshes, warnings) -> list[str]:
    """Garments (not rigid props) left skinned to at most one bone cannot deform with the
    body. A base whose body mesh name did not match once shipped a whole outfit rigid to
    the hips this way; it must not pass silently."""
    single = []
    for tgt in target_meshes:
        if is_rigid_prop(tgt.name):
            continue
        n = weighted_group_count(tgt)
        if n <= 1:
            single.append(tgt.name)
            msg = (f"{tgt.name} ended skinned to {n} bone(s): a garment rigid to one bone cannot follow the "
                   f"body. Check the body mesh name and the weight transfer, or rig it on purpose")
            warnings.append(msg)
            _warn(msg)
    return single


def weight_transfer(
    source_mesh: str,
    target_meshes: list[bpy.types.Object],
    armature_name: str = DEFAULT_ARMATURE,
) -> dict:
    """Transfer weights from source body mesh onto target outfit meshes.

    Verified operator: bpy.ops.object.skin_weight_transfer (Robust Weight
    Transfer v1.1.8). The operator reads from
    `context.scene.robust_weight_transfer_settings`:
        - source_object       - the body mesh (weights come from here)
        - apply_to_selected   - True = apply to all selected non-source meshes
        - group_selection     - 'ALL' or 'DEFORM_POSE_BONES'
    Then run with all targets selected (any one as active).

    `rwt_inpaint` is a separate operator for filling in unmatched weights
    after a manual transfer - `skin_weight_transfer` already runs inpainting
    internally so we only need this single call.

    Without the add-on, Blender's built-in object.data_transfer is used.
    ``armature_name`` is the armature the last-resort nearest-bone bind
    looks bones up on.
    """
    src = bpy.data.objects.get(source_mesh)
    if src is None:
        raise RuntimeError(f"Source mesh {source_mesh!r} not found")
    if not target_meshes:
        return {"warnings": [], "operator": "object.skin_weight_transfer"}

    with _ctx_view3d():
        return _weight_transfer_inner(src, target_meshes, armature_name)


def _weight_transfer_inner(src, target_meshes, armature_name):
    op_path = "object.skin_weight_transfer"
    warnings: list[str] = []

    # Strip ALL existing vertex groups on each target before transfer. Vendor
    # outfits ship with vertex groups named after the vendor's armature bones
    # (some matching the base, some not). Robust Weight Transfer will reuse
    # an existing group if the name matches, leaving stale vendor weights in
    # place - which downstream makes Unity skinning reference bones the
    # avatar doesn't drive (vendor chest/coat/skirt chains that exist in the
    # Blender rig but have no PhysBones in Unity). Clearing groups first
    # guarantees RWT writes only fresh weights tied to bones the base body
    # actually uses. (It also drops vendor-only physics chains; use the
    # checkpoint flow when those must keep moving.)
    cleared = []
    for tgt in target_meshes:
        n = len(tgt.vertex_groups)
        tgt.vertex_groups.clear()
        cleared.append((tgt.name, n))
    _log(f"cleared vertex groups before RWT: {cleared}")

    if not rwt_available():
        # Fallback: built-in Data Transfer (when the RWT add-on isn't
        # registered). Active=src, selected=[src,tgt], use_reverse_transfer=
        # False sends weights FROM active TO others. With reverse the direction
        # would flip wrong (FROM tgt TO src) - verified empirically.
        _warn("Robust Weight Transfer add-on not found (bpy.ops.object.skin_weight_transfer); "
              "using Blender's built-in Data Transfer for weights")
        _log(f"{op_path} not registered - using built-in object.data_transfer fallback")
        for tgt in target_meshes:
            bpy.ops.object.select_all(action="DESELECT")
            src.select_set(True)
            tgt.select_set(True)
            bpy.context.view_layer.objects.active = src
            dt_override = {
                "active_object": src,
                "object": src,
                "selected_objects": [src, tgt],
                "selected_editable_objects": [src, tgt],
            }
            try:
                with bpy.context.temp_override(**dt_override):
                    bpy.ops.object.data_transfer(
                        use_reverse_transfer=False,
                        data_type="VGROUP_WEIGHTS",
                        vert_mapping="POLYINTERP_NEAREST",
                        layers_select_src="ALL",
                        layers_select_dst="NAME",
                    )
            except RuntimeError as e:
                warnings.append(f"data_transfer failed on {tgt.name}: {e}")
            if len(tgt.vertex_groups) == 0:
                warnings.append(f"{tgt.name}: 0 vertex groups after transfer")
        warnings.append("fallback weight transfer used (built-in Data Transfer)")
        single = _flag_single_bone(target_meshes, warnings)
        return {"warnings": warnings, "operator": "object.data_transfer (fallback)", "single_bone": single}

    # Configure RWT scene settings
    settings = bpy.context.scene.robust_weight_transfer_settings
    settings.source_object = src
    settings.apply_to_selected = True
    # Default group_selection ('ALL') works here - vendor outfits don't have
    # armature modifiers we depend on.

    # Snapshot the add-on's default settings so we can restore + retry with
    # more permissive params for tricky meshes.
    default_inpaint_mode = settings.inpaint_mode
    default_max_distance = settings.max_distance

    # Run RWT one mesh at a time so one failure doesn't abort the batch.
    # With several meshes selected, one mesh with loose parts ('Failed weight
    # inpainting on X') made every other mesh fail and fall through to the
    # wholesale bind. Each operator call needs a temp_override providing
    # active_object/selected_objects - the outer _ctx_view3d gives a VIEW_3D
    # area but operator polls also check those auto-derived members, and the
    # MCP context can lose them between calls. Without per-call override,
    # RWT silently fails (poll-cancels) and the catastrophic wholesale-bind
    # fallback fires.
    succeeded = 0
    succeeded_strict = 0
    succeeded_lenient = 0
    try:
        for tgt in target_meshes:
            _select_only([tgt])
            bpy.context.view_layer.objects.active = tgt
            rwt_override = {
                "active_object": tgt,
                "object": tgt,
                "selected_objects": [tgt],
                "selected_editable_objects": [tgt],
            }

            # Pass 1: default (strict surface inpaint).
            settings.inpaint_mode = default_inpaint_mode
            settings.max_distance = default_max_distance
            try:
                with bpy.context.temp_override(**rwt_override):
                    bpy.ops.object.skin_weight_transfer()
                if len(tgt.vertex_groups) > 0:
                    succeeded += 1
                    succeeded_strict += 1
                    _log(f"RWT OK on {tgt.name} ({len(tgt.vertex_groups)} vgroups)")
                    continue
            except RuntimeError:
                pass  # fall through to lenient retry

            # Pass 2: lenient (POINT inpaint + larger max_distance). Catches
            # meshes with loose/detached geometry that fail SURFACE inpainting.
            # Have to clear vgroups before retry - RWT may have populated some.
            tgt.vertex_groups.clear()
            settings.inpaint_mode = "POINT"
            settings.max_distance = 1.0  # 1m search radius (default is much smaller)
            try:
                with bpy.context.temp_override(**rwt_override):
                    bpy.ops.object.skin_weight_transfer()
                if len(tgt.vertex_groups) > 0:
                    succeeded += 1
                    succeeded_lenient += 1
                    _log(f"RWT OK on {tgt.name} via POINT inpaint ({len(tgt.vertex_groups)} vgroups)")
                    warnings.append(f"used POINT inpaint for {tgt.name}")
                    continue
            except RuntimeError as e:
                warnings.append(f"RWT (both strict + lenient) failed on {tgt.name}: {e}")
                _log(f"RWT failed both passes on {tgt.name} - trying data_transfer NEAREST fallback")

            # Fallback 1: built-in data_transfer with NEAREST vertex mapping
            # (doesn't require source faces, more permissive about distance -
            # works for loose-parts meshes like heels/halos/wings that RWT's
            # inpaint can't handle).
            # Active=src, selected=[src,tgt], use_reverse_transfer=False sends
            # weights FROM active TO others. With reverse the direction would
            # flip wrong (FROM tgt TO src) - verified empirically.
            tgt.vertex_groups.clear()
            bpy.ops.object.select_all(action="DESELECT")
            src.select_set(True)
            tgt.select_set(True)
            bpy.context.view_layer.objects.active = src
            dt_override = {
                "active_object": src,
                "object": src,
                "selected_objects": [src, tgt],
                "selected_editable_objects": [src, tgt],
            }
            try:
                with bpy.context.temp_override(**dt_override):
                    bpy.ops.object.data_transfer(
                        use_reverse_transfer=False,
                        data_type="VGROUP_WEIGHTS",
                        vert_mapping="NEAREST",
                        layers_select_src="ALL",
                        layers_select_dst="NAME",
                    )
                if len(tgt.vertex_groups) > 0:
                    _log(f"data_transfer NEAREST OK on {tgt.name} ({len(tgt.vertex_groups)} vgroups)")
                    warnings.append(f"used data_transfer NEAREST for {tgt.name}")
                    continue
            except RuntimeError as e2:
                warnings.append(f"data_transfer NEAREST also failed on {tgt.name}: {e2}")

            # Fallback 2: bind wholesale to the nearest body bone. Better than
            # leaving the mesh totally unweighted (which makes Unity render it
            # statically at bind pose, often inside the body or floating).
            _bind_to_nearest_bone(tgt, armature_name)
            warnings.append(f"used nearest-bone wholesale bind for {tgt.name}")
            _warn(f"weight transfer failed on {tgt.name}; it was bound wholesale to its nearest bone and will "
                  f"move rigidly (fine for a prop, wrong for a garment)")
            _log(f"nearest-bone wholesale bind on {tgt.name} ({len(tgt.vertex_groups)} vgroups)")
    finally:
        # Restore RWT defaults so the next run isn't surprised by leftovers.
        settings.inpaint_mode = default_inpaint_mode
        settings.max_distance = default_max_distance

    _log(
        f"weight_transfer summary: {succeeded}/{len(target_meshes)} via RWT "
        f"(strict={succeeded_strict}, lenient/POINT={succeeded_lenient})"
    )
    for tgt in target_meshes:
        if len(tgt.vertex_groups) == 0:
            warnings.append(f"{tgt.name}: 0 vertex groups after transfer (this mesh will be static)")
    single = _flag_single_bone(target_meshes, warnings)

    return {"warnings": warnings, "operator": op_path, "single_bone": single}


# Default per-mesh "fraction of vertices inside body" warning threshold.
# 5% empirically chosen - below this is mostly waistband-tuck or sleeve-cuff
# noise that's invisible at viewing distance; above this clipping is usually
# visible in-game. Read from <home>/config.json; falls back to 0.05.
CLIPPING_INSIDE_THRESHOLD = _config_clipping_threshold()
AUTO_CLIPPING_FAIL_THRESHOLD = 0.10
FIT_DIAGNOSTIC_GROUP = "ShrunkToBody"


def fit_to_body(
    outfit_meshes: list[bpy.types.Object],
    body_mesh: str = DEFAULT_BODY_MESH,
    *,
    offset: float = 0.005,
    search_radius: float = 0.020,
    normal_align_min: float = 0.3,
    skip_rigid_props: bool = True,
) -> list[dict]:
    # offset default is 5mm. 3mm is technically enough to clear z-fight in
    # most cases but leaves sharp body features, such as knuckles, poking
    # through close-fitting outfits.
    # 5mm is conservative and biases away from accidental skin show, at the
    # cost of slightly looser fit that's only visible at very close range.
    # Pass offset=0.003 explicitly when tighter fit matters more than coverage.
    """Push outfit verts that clip body outward to body_surface + offset.

    Two-pass procedure:
      1. Forward - outfit verts inside body or in z-fight zone (signed dist
         to nearest body face < offset) get pushed along the body's outward
         normal to body_surface + offset. Filtered by normal alignment so
         fringe and decorations whose nearest body face is unrelated are
         not moved (their outward normals don't agree with the body's at
         the nearest face).
      2. Reverse - body verts that still poke above the outfit (sharp
         features that the forward pass underestimated)
         get cleared by pushing surrounding outfit verts up to body_vert +
         offset along the body's normal there.

    Why two passes: forward alone misses sharp body features taller than
    the local outfit drape. A feature rising 5 mm above the surrounding
    skin still protrudes 2 mm if the forward pass leaves only 3 mm clearance.
    Reverse catches these by working from body verts back to outfit.

    Body geometry is NOT modified. Outfit verts are modified in-place. A
    "ShrunkToBody" vertex group is created on each modified outfit mesh
    recording the touched verts (auditable; not a bone, so the FBX exporter
    doesn't ship it as a skin cluster).

    Skips rigid props (heels, glasses) during reshaping.
    and rigid bands/straps (should_skip_fit_to_body).

    Returns per-mesh report list.
    """
    from mathutils import Vector  # type: ignore
    from mathutils.bvhtree import BVHTree  # type: ignore
    from mathutils.kdtree import KDTree  # type: ignore

    body = bpy.data.objects.get(body_mesh)
    if body is None:
        _log(f"fit_to_body: body mesh {body_mesh!r} not found - skipping")
        return []

    depsgraph = bpy.context.evaluated_depsgraph_get()
    body_eval = body.evaluated_get(depsgraph)
    bd_mesh = body_eval.to_mesh()
    bv_w = [body_eval.matrix_world @ bv.co for bv in bd_mesh.vertices]
    bp = [list(bf.vertices) for bf in bd_mesh.polygons]
    bf_normals: list = []
    for bf in bd_mesh.polygons:
        n_world = (body_eval.matrix_world.to_3x3() @ bf.normal).normalized()
        bf_normals.append(n_world)
    body_bvh = BVHTree.FromPolygons(bv_w, bp)
    body_eval.to_mesh_clear()
    body_mw = body.matrix_world

    reports: list[dict] = []
    for mesh in outfit_meshes:
        if mesh.type != "MESH":
            continue
        if skip_rigid_props and is_rigid_prop(mesh.name):
            _log(f"fit_to_body: skipping rigid prop {mesh.name}")
            continue
        if should_skip_fit_to_body(mesh.name):
            # Rigid bands/straps/garters/cuffs - fit_to_body's reverse pass
            # creates a uniform standoff gap on cylindrical/torus geometry.
            # Let EFit's regular fit be the final word for these meshes.
            _log(f"fit_to_body: skipping rigid band/strap {mesh.name}")
            continue

        mw = mesh.matrix_world
        mw_inv = mw.inverted()
        rot3 = mw.to_3x3()
        verts = mesh.data.vertices
        total = len(verts)
        if total == 0:
            continue

        moved_indices: set[int] = set()
        skipped_far = 0
        skipped_misaligned = 0
        already_clear = 0
        start_world = [mw @ v.co for v in verts]

        # ---- Forward pass: outfit verts inside body -> push outward ----
        for i, v in enumerate(verts):
            world_co = start_world[i]
            sn = rot3 @ v.normal
            if sn.length_squared == 0.0:
                continue
            sn = sn.normalized()

            loc, _, idx, _ = body_bvh.find_nearest(world_co, search_radius)
            if loc is None or idx is None:
                skipped_far += 1
                continue
            bn = bf_normals[idx]

            if sn.dot(bn) < normal_align_min:
                skipped_misaligned += 1
                continue

            signed = (world_co - loc).dot(bn)
            if signed >= offset:
                already_clear += 1
                continue

            new_world = loc + bn * offset
            v.co = mw_inv @ new_world
            moved_indices.add(i)

        forward_count = len(moved_indices)

        # ---- Reverse pass: body verts poking above outfit -> push outfit up ----
        outfit_eval = mesh.evaluated_get(depsgraph)
        out_mesh = outfit_eval.to_mesh()
        out_verts_w = [outfit_eval.matrix_world @ ov.co for ov in out_mesh.vertices]
        out_polys = [list(of.vertices) for of in out_mesh.polygons]
        out_normals: list = []
        for of in out_mesh.polygons:
            n_world = (outfit_eval.matrix_world.to_3x3() @ of.normal).normalized()
            out_normals.append(n_world)
        outfit_bvh = BVHTree.FromPolygons(out_verts_w, out_polys)
        outfit_eval.to_mesh_clear()

        outfit_world = [mw @ v.co for v in verts]
        outfit_kd = KDTree(total)
        for i, p in enumerate(outfit_world):
            outfit_kd.insert(p, i)
        outfit_kd.balance()

        out_xs = [p.x for p in outfit_world]
        out_ys = [p.y for p in outfit_world]
        out_zs = [p.z for p in outfit_world]
        pad = 0.05
        bbox_min = Vector((min(out_xs) - pad, min(out_ys) - pad, min(out_zs) - pad))
        bbox_max = Vector((max(out_xs) + pad, max(out_ys) + pad, max(out_zs) + pad))

        reverse_radius = 0.012
        reverse_moved: set[int] = set()
        for bv in body.data.vertices:
            bp_w = body_mw @ bv.co
            if not (bbox_min.x <= bp_w.x <= bbox_max.x and
                    bbox_min.y <= bp_w.y <= bbox_max.y and
                    bbox_min.z <= bp_w.z <= bbox_max.z):
                continue
            loc, _, idx, _ = outfit_bvh.find_nearest(bp_w, 0.05)
            if loc is None or idx is None:
                continue
            sn = out_normals[idx]
            signed = (bp_w - loc).dot(sn)
            if signed <= -0.001:
                continue

            bn_world = (body_mw.to_3x3() @ bv.normal).normalized()
            for sp, si, _sd in outfit_kd.find_range(bp_w, reverse_radius):
                current_signed = (sp - bp_w).dot(bn_world)
                if current_signed < offset:
                    push = bn_world * (offset - current_signed)
                    verts[si].co = mw_inv @ (sp + push)
                    if si not in moved_indices:
                        reverse_moved.add(si)
                    moved_indices.add(si)

        reverse_count = len(reverse_moved)
        mesh.data.update()

        if moved_indices:
            vg_name = FIT_DIAGNOSTIC_GROUP
            if vg_name in mesh.vertex_groups:
                mesh.vertex_groups.remove(mesh.vertex_groups[vg_name])
            mesh.vertex_groups.new(name=vg_name).add(list(moved_indices), 1.0, 'REPLACE')

        n_moved = len(moved_indices)
        distances = [(mw @ verts[i].co - start_world[i]).length for i in moved_indices]
        avg = (sum(distances) / n_moved * 1000) if n_moved else 0.0
        max_disp = max(distances, default=0.0)
        report = {
            "mesh_name": mesh.name,
            "verts_total": total,
            "verts_pushed_forward": forward_count,
            "verts_pushed_reverse": reverse_count,
            "verts_skipped_far": skipped_far,
            "verts_skipped_misaligned": skipped_misaligned,
            "verts_already_clear": already_clear,
            "max_displacement_mm": round(max_disp * 1000, 2),
            "avg_displacement_mm": round(avg, 2),
        }
        reports.append(report)
        _log(
            f"fit_to_body: {mesh.name} pushed {n_moved}/{total} "
            f"(fwd={forward_count}, rev={reverse_count}, "
            f"avg={avg:.2f}mm, max={max_disp*1000:.2f}mm)"
        )

    return reports


# --- humanoid bone synonyms --------------------------------------------------
# Resolve humanoid bones by normalized name so region shots and the chest band
# work across naming conventions (Hips/pelvis, Chest/UpperChest/spine2,
# LeftFoot/foot.L, ...).

def _norm_bone_name(name: str) -> str:
    out = name.lower()
    for ch in (" ", ".", "_", "-", ":"):
        out = out.replace(ch, "")
    return out


def _resolve_bone_synonym(arm, synonyms: tuple[str, ...]) -> str | None:
    """Resolve the first synonym matching a bone on ``arm``: normalized
    equality first, then normalized containment (shortest bone name wins so
    "head" prefers "Head" over "HeadphoneL"). Returns None on no match."""
    norm_bones = {_norm_bone_name(b.name): b.name for b in arm.data.bones}
    for syn in synonyms:
        if syn in norm_bones:
            return norm_bones[syn]
    candidates = []
    for syn in synonyms:
        for nb, real in norm_bones.items():
            if syn in nb or nb in syn:
                candidates.append(real)
    if candidates:
        return min(candidates, key=len)
    return None


_CHEST_SYNONYMS = ("chest", "upperchest", "spine2", "spine1")
_NECK_SYNONYMS = ("neck",)

# World-space forward axis of the avatar (see module docstring).
AVATAR_FORWARD = (0.0, -1.0, 0.0)


# --- chest_clearance_pass ----------------------------------------------------
# Body mesh deformation from chest PhysBones can expose skin in Unity when the
# garment has different weights. This optional pass adds local normal clearance
# after fitting. Matching garment and body weights is another option.
#
# Run from the console after fit_to_body. The band uses the chest-to-neck
# height and forward distance from the chest bone, along AVATAR_FORWARD.
# Use on flexible meshes that cover the chest.
def chest_clearance_pass(
    outfit_meshes: list[bpy.types.Object],
    body_mesh: str = DEFAULT_BODY_MESH,
    armature_name: str = DEFAULT_ARMATURE,
    *,
    offset: float = 0.004,
    below_chest: float = 0.12,
    front_margin: float = 0.145,
    extra_right_offset: float = 0.0,
) -> list[dict]:
    """Push chest-region cloth verts an extra ``offset`` along body normals.

    Use after fit_to_body. The band is derived from the armature: with
    ``chest`` and ``neck`` the world-space heads of the chest bone (synonyms
    chest/upperchest/spine2/spine1) and the neck bone, and
    ``span = neck.z - chest.z``, a cloth vert is in the band when
    ``chest.z - below_chest*span < z < neck.z`` and it sits more than
    ``front_margin*span`` in front of the chest bone along AVATAR_FORWARD
    (-Y). Per-vert action: nearest body point + body_normal * offset. Skips
    rigid props and tight-band meshes (same skip rule as fit_to_body).

    ``extra_right_offset`` (default 0): if non-zero, applies an additional
    clearance to verts on the avatar's right (X below the chest bone's X; the
    avatar's right is -X when it faces -Y). Useful when the Unity-side
    asymmetry consistently affects one side.

    Returns a per-mesh report list (empty when the body or the chest/neck
    bones can't be resolved).
    """
    from mathutils.bvhtree import BVHTree  # type: ignore

    body = bpy.data.objects.get(body_mesh)
    if body is None:
        _log(f"chest_clearance_pass: body mesh {body_mesh!r} not found - skipping")
        return []
    arm = bpy.data.objects.get(armature_name)
    if arm is None or arm.type != "ARMATURE":
        _log(f"chest_clearance_pass: armature {armature_name!r} not found - skipping")
        return []
    chest_name = _resolve_bone_synonym(arm, _CHEST_SYNONYMS)
    neck_name = _resolve_bone_synonym(arm, _NECK_SYNONYMS)
    if chest_name is None or neck_name is None:
        _log(f"chest_clearance_pass: chest/neck bone not resolved "
             f"(chest={chest_name!r}, neck={neck_name!r}) - skipping")
        return []
    chest = arm.matrix_world @ arm.data.bones[chest_name].head_local
    neck = arm.matrix_world @ arm.data.bones[neck_name].head_local
    span = neck.z - chest.z
    if span <= 1e-4:
        _log(f"chest_clearance_pass: neck ({neck_name}) is not above chest "
             f"({chest_name}) - skipping")
        return []
    z_min = chest.z - below_chest * span
    z_max = neck.z
    forward = mathutils.Vector(AVATAR_FORWARD).normalized()
    min_front = front_margin * span
    _log(f"chest_clearance_pass: band z {z_min:.3f}-{z_max:.3f} "
         f"({chest_name}->{neck_name}), >= {min_front:.3f}m in front of {chest_name}")

    body_mw = body.matrix_world
    bv_w = [body_mw @ v.co for v in body.data.vertices]
    bp = [list(p.vertices) for p in body.data.polygons]
    bf_normals: list = []
    for bf in body.data.polygons:
        n = (body_mw.to_3x3() @ bf.normal).normalized()
        bf_normals.append(n)
    body_bvh = BVHTree.FromPolygons(bv_w, bp)

    reports = []
    for mesh in outfit_meshes:
        if mesh.type != "MESH":
            continue
        if is_rigid_prop(mesh.name):
            _log(f"chest_clearance_pass: skipping rigid prop {mesh.name}")
            continue
        if should_skip_fit_to_body(mesh.name):
            _log(f"chest_clearance_pass: skipping band/strap {mesh.name}")
            continue

        mw = mesh.matrix_world
        mw_inv = mw.inverted()
        moved = 0
        moved_right_extra = 0
        total_disp = 0.0

        for v in mesh.data.vertices:
            wp = mw @ v.co
            if not (z_min < wp.z < z_max and (wp - chest).dot(forward) > min_front):
                continue
            near = body_bvh.find_nearest(wp, 0.05)
            if near[0] is None:
                continue
            hit_co, _, idx, _ = near
            bn = bf_normals[idx]
            push = offset
            if extra_right_offset > 0 and wp.x < chest.x - 0.005:
                push += extra_right_offset
                moved_right_extra += 1
            target_world = hit_co + bn * push
            old_local = v.co.copy()
            v.co = mw_inv @ target_world
            total_disp += (v.co - old_local).length
            moved += 1

        mesh.data.update()
        avg = (total_disp / moved * 1000) if moved else 0.0
        report = {
            "mesh_name": mesh.name,
            "moved": moved,
            "moved_right_extra": moved_right_extra,
            "avg_disp_mm": round(avg, 2),
            "offset_m": offset,
            "extra_right_offset_m": extra_right_offset,
            "band_z": [round(z_min, 4), round(z_max, 4)],
        }
        reports.append(report)
        _log(
            f"chest_clearance_pass: {mesh.name} pushed {moved} verts "
            f"(+{moved_right_extra} right-side extra, avg={avg:.2f}mm)"
        )

    return reports


# --- strip_blendshapes -------------------------------------------------------
def strip_blendshapes(
    meshes: list[bpy.types.Object],
    *,
    keep_face: bool = True,
    face_mesh: str = DEFAULT_FACE_MESH,
) -> dict:
    """Remove all shape keys from the given meshes (except the face mesh if
    keep_face).

    Lets a pipeline produce a leaner FBX when the user has confirmed they
    don't need outfit-side shape keys. The face mesh (``face_mesh``, matched
    case-insensitively) carries the facial-animation shape keys and is
    preserved unless explicitly opted out, even if it is passed in.

    Returns ``{mesh_name: removed_count, ...}``.
    """
    removed = {}
    for mesh in meshes:
        if mesh.type != "MESH":
            continue
        if keep_face and face_mesh and mesh.name.lower() == face_mesh.lower():
            continue
        if not mesh.data.shape_keys:
            removed[mesh.name] = 0
            continue
        # Removing the Basis last is safest. Iterate copy of keys, skip Basis,
        # then remove Basis.
        keys = list(mesh.data.shape_keys.key_blocks)
        n = 0
        for kb in keys:
            if kb.name == "Basis":
                continue
            mesh.shape_key_remove(kb)
            n += 1
        # Remove Basis if any remain
        if mesh.data.shape_keys is not None:
            for kb in list(mesh.data.shape_keys.key_blocks):
                if kb.name == "Basis":
                    mesh.shape_key_remove(kb)
                    n += 1
        removed[mesh.name] = n
        _log(f"strip_blendshapes: removed {n} shape keys from {mesh.name}")
    return removed


def _clipping_tools():
    fit_dir = str(Path(__file__).resolve().parent / "fit")
    if fit_dir not in sys.path:
        sys.path.insert(0, fit_dir)
    import _rest_clipping

    return _rest_clipping


def verify_clipping(
    outfit_meshes: list[bpy.types.Object],
    body_mesh: str = DEFAULT_BODY_MESH,
    *,
    threshold: float = CLIPPING_INSIDE_THRESHOLD,
    collect_indices: bool = False,
    armature_name: str = DEFAULT_ARMATURE,
    face_mesh: str = DEFAULT_FACE_MESH,
    collision_meshes=(),
) -> list[dict]:
    """Measure all evaluated garments against the evaluated body in world space."""
    clipping = _clipping_tools()
    body = bpy.data.objects.get(body_mesh)
    if body is None or body.type != "MESH":
        raise RuntimeError(f"body mesh {body_mesh!r} not found for the clipping audit")

    armature = bpy.data.objects.get(armature_name)
    if armature is None or armature.type != "ARMATURE":
        raise RuntimeError(f"armature {armature_name!r} missing for rest audit")
    extra = []
    for name in ([face_mesh] if face_mesh else []) + list(collision_meshes):
        obj = bpy.data.objects.get(name)
        if obj is None and name == DEFAULT_FACE_MESH and name not in collision_meshes:
            continue
        if obj is None or obj.type != "MESH" or obj in outfit_meshes:
            raise RuntimeError(f"invalid collision mesh {name!r}")
        extra.append(obj)
    reports = clipping.measure(body, outfit_meshes, armature=armature, collect_indices=collect_indices, extra=extra)
    for report in reports:
        report["warn"] = (report["inside_pct"] > threshold or clipping.verdict(report) != "PASS"
                          or bool(report.get("triangle_intersections")))
        report["suggestion"] = "inspect the rest fit and pose renders" if report["warn"] else None
        _log(clipping.summary(report))
    return reports


def cleanup_phantom_deform_bones(
    armature_name: str = DEFAULT_ARMATURE,
    mesh_names: list[str] | None = None,
    dry_run: bool = False,
) -> dict:
    """Set use_deform=False on bones that have no vertex group on any provided mesh.

    Phantom deform bones - armature bones flagged use_deform=True but with zero
    weighted verts on the export targets - produce empty bone entries in the FBX
    that Unity Humanoid rig configuration treats as real joints. Symptoms range
    from spurious "extra bone" warnings to broken muscle preview.

    This is the additive (non-destructive) approach: we leave the export
    operator's `use_armature_deform_only` alone (the pipeline exports with it
    False to preserve PhysBone scaffolding bones), but we proactively clear
    `use_deform` on bones that contribute nothing. If an export later flips
    `use_armature_deform_only=True`, the cleared bones drop from the FBX
    cleanly. With it left False, the export behavior is unchanged.

    Args:
        armature_name: armature object to clean.
        mesh_names: meshes whose vertex groups define "in use". If None, every
            mesh parented to the armature is considered.
        dry_run: report what WOULD change without modifying the armature.

    Returns:
        {"cleared": list[str], "kept": int, "total": int}
    """
    arm = bpy.data.objects.get(armature_name)
    if arm is None or arm.type != "ARMATURE":
        raise RuntimeError(f"Armature '{armature_name}' not found")

    if mesh_names is None:
        mesh_objs = [o for o in bpy.data.objects if o.type == "MESH" and o.find_armature() == arm]
    else:
        mesh_objs = [bpy.data.objects[n] for n in mesh_names if n in bpy.data.objects]

    bones_in_use: set[str] = set()
    for m in mesh_objs:
        for vg in m.vertex_groups:
            bones_in_use.add(vg.name)

    cleared: list[str] = []
    kept = 0
    for bone in arm.data.bones:
        if bone.use_deform and bone.name not in bones_in_use:
            cleared.append(bone.name)
            if not dry_run:
                bone.use_deform = False
        elif bone.use_deform:
            kept += 1

    _log(
        f"cleanup_phantom_deform_bones: cleared={len(cleared)} kept={kept} "
        f"total_deform_bones_before={len(cleared) + kept} (dry_run={dry_run})"
    )
    return {"cleared": cleared, "kept": kept, "total": len(cleared) + kept}


def export_for_vrchat(
    out_path: str,
    meshes: list[bpy.types.Object],
    armature_name: str = DEFAULT_ARMATURE,
    body_mesh: str = DEFAULT_BODY_MESH,  # intentionally unused: the body is never exported
) -> None:
    """Export the armature + the given outfit meshes only.

    Intentionally does NOT include the body mesh: when this FBX is attached
    under an avatar in Unity, a duplicate body inside the prefab causes
    rendering of outfits on a "ghost" body instead of the avatar's real body
    (VRCFury / build-time processing keeps a reference to the FBX-internal
    skeleton). The body is only needed in Blender as a fitting reference.

    The working .blend may have many in-progress outfits parented to the same
    armature - we only want the *new* outfit in the export FBX, hence the
    explicit list (no auto-discovery).
    """
    arm = bpy.data.objects.get(armature_name)
    if arm is None:
        _warn(f"export_for_vrchat: armature {armature_name!r} not found - exporting meshes only")

    selection = list(meshes)
    if arm and arm not in selection:
        selection.append(arm)

    # Snapshot visibility so we can restore. _select_only force-unhides hidden
    # objects (otherwise select_set is a no-op and they're silently dropped
    # from the export - e.g. an armature kept hide_viewport=True in the
    # working .blend so the viewport isn't cluttered).
    saved_visibility = [(o, o.hide_viewport, o.hide_get()) for o in selection]
    try:
        _select_only(selection)
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        _log(f"Exporting FBX -> {out_path}")
        # Settings of a tested Blender-to-VRChat FBX export preset, except
        # use_selection: the preset exports everything visible; we override to
        # True so we only emit the armature + new outfit meshes, not other
        # in-progress outfits in the working .blend.
        # FBX_SCALE_UNITS + bake_space_transform=False: SCALE_NONE produced
        # scale-100 bindposes that render invisible once SMRs are rebound to a
        # scale-1 armature, and bake_space_transform=True silently dropped
        # heavy meshes. use_armature_deform_only=False keeps PhysBone scaffold
        # bones. The exporter accesses context.selected_objects which gets
        # dropped when running under Blender MCP without a 3D-View context.
        with _ctx_view3d():
            result = bpy.ops.export_scene.fbx(
                filepath=out_path,
                use_selection=True,                     # override preset (preset=False, export-all)
                use_visible=False,
                use_active_collection=False,
                global_scale=1.0,
                apply_unit_scale=True,
                apply_scale_options="FBX_SCALE_UNITS",  # critical: bake unit scale into transform
                use_space_transform=True,
                bake_space_transform=False,
                object_types={"ARMATURE", "MESH"},
                use_mesh_modifiers=True,
                use_mesh_modifiers_render=True,
                mesh_smooth_type="OFF",
                colors_type="SRGB",
                prioritize_active_color=False,
                use_subsurf=False,
                use_mesh_edges=False,
                use_tspace=False,
                use_triangles=False,
                use_custom_props=False,
                add_leaf_bones=False,
                primary_bone_axis="Y",
                secondary_bone_axis="X",
                use_armature_deform_only=False,
                armature_nodetype="NULL",
                bake_anim=True,
                bake_anim_use_all_bones=True,
                bake_anim_use_nla_strips=True,
                bake_anim_use_all_actions=True,
                bake_anim_force_startend_keying=True,
                bake_anim_step=1.0,
                bake_anim_simplify_factor=1.0,
                path_mode="AUTO",
                embed_textures=False,
                batch_mode="OFF",
                use_batch_own_dir=True,
                axis_forward="-Z",
                axis_up="Y",
            )
        if "FINISHED" not in result or not Path(out_path).is_file():
            raise RuntimeError(f"FBX export did not finish ({result}).")
    finally:
        # Restore visibility so the working .blend doesn't suddenly have the
        # armature + extra outfits visible after export.
        for o, hv, hg in saved_visibility:
            o.hide_viewport = hv
            o.hide_set(hg)


def _eevee_engine_id() -> str:
    """EEVEE's engine identifier is ``BLENDER_EEVEE_NEXT`` on 4.x and back to
    ``BLENDER_EEVEE`` on 5.0+ (each version rejects the other's id)."""
    ids = {e.identifier
           for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    return "BLENDER_EEVEE" if "BLENDER_EEVEE" in ids else "BLENDER_EEVEE_NEXT"


# Angle presets for render_previews. Each entry is (view_name, offset
# multiplier) - the camera sits at ``center + Vector(mult) * distance`` and
# aims at center. Directions assume the avatar faces -Y ("front" camera at
# -Y). "standard" is a SUPERSET of "legacy" so ``preview_{front,side,back}``
# files always exist for callers that resolve them literally. The 4 extra
# views look UP at the classic failure zones (armpits, inner thighs, lower chest,
# waistband, hems, soles) that eye-level angles can't see.
_LEGACY_VIEW_OFFSETS: list[tuple[str, tuple[float, float, float]]] = [
    ("front",     (0.0, -1.0, 0.0)),
    ("back",      (0.0,  1.0, 0.0)),
    ("side",      (1.0,  0.0, 0.0)),       # right
    ("left",      (-1.0, 0.0, 0.0)),
    ("fronthi_l", (-0.7, -0.7, 0.55)),
    ("fronthi_r", (0.7, -0.7, 0.55)),
    ("backhi_l",  (-0.7, 0.7, 0.55)),
    ("backhi_r",  (0.7, 0.7, 0.55)),
    ("top",       (0.0, -0.15, 1.4)),      # high, looking down
]

ANGLE_PRESETS: dict[str, list[tuple[str, tuple[float, float, float]]]] = {
    "legacy": list(_LEGACY_VIEW_OFFSETS),
    "standard": list(_LEGACY_VIEW_OFFSETS) + [
        ("frontlo_l", (-0.60, -0.75, -0.35)),  # L armpit / lower chest / inner thigh from below-front
        ("frontlo_r", (0.60, -0.75, -0.35)),   # R armpit / strap
        ("backlo",    (0.00, 0.85, -0.35)),    # back waistband / hem underside / heels
        ("under",     (0.00, -0.10, -1.20)),   # straight up-shot: inner thighs, skirt interior, soles
    ],
    "minimal": [
        ("front",     (0.0, -1.0, 0.0)),
        ("back",      (0.0, 1.0, 0.0)),
        ("side",      (1.0, 0.0, 0.0)),
        ("fronthi_l", (-0.7, -0.7, 0.55)),
    ],
}

# Render-stamp fields we manage in _preview_scene. Only the note is burned
# in (per-tile view label for contact sheets); everything else is switched
# off so frames stay clean.
_STAMP_PROPS = (
    "use_stamp", "use_stamp_note", "stamp_note_text", "stamp_font_size",
    "use_stamp_date", "use_stamp_time", "use_stamp_render_time",
    "use_stamp_frame", "use_stamp_frame_range", "use_stamp_memory",
    "use_stamp_hostname", "use_stamp_camera", "use_stamp_lens",
    "use_stamp_scene", "use_stamp_marker", "use_stamp_filename",
    "use_stamp_sequencer_strip",
)


@contextlib.contextmanager
def _preview_scene(center, *, shaded: bool = False,
                   resolution=(640, 800), lens: int = 50):
    """Context manager for preview rendering: creates a temp camera and
    yields it, with ALL touched scene state (camera, engine, resolution,
    stamp props, Workbench color_type, world background, temp lights)
    saved up front and restored in ``finally``.

    ``center`` anchors the shaded-mode studio lights. ``shaded=True`` swaps
    to EEVEE with a neutral gray world + 3 area lights (an unlit EEVEE
    render is black); default is WORKBENCH solid.
    """
    scene = bpy.context.scene
    cam_data = bpy.data.cameras.new("AvatarPipelinePreview")
    cam_data.lens = lens
    cam_obj = bpy.data.objects.new("AvatarPipelinePreview", cam_data)
    scene.collection.objects.link(cam_obj)

    saved_camera = scene.camera
    saved_engine = scene.render.engine
    saved_filepath = scene.render.filepath
    saved_resx = scene.render.resolution_x
    saved_resy = scene.render.resolution_y
    saved_resp = scene.render.resolution_percentage
    saved_format = scene.render.image_settings.file_format
    saved_stamp = {}
    for p in _STAMP_PROPS:
        try:
            saved_stamp[p] = getattr(scene.render, p)
        except AttributeError:
            pass
    try:
        saved_color_type = scene.display.shading.color_type
    except AttributeError:
        saved_color_type = None

    temp_lights: list[bpy.types.Object] = []
    saved_world_bg = None
    try:
        scene.camera = cam_obj
        scene.render.engine = _eevee_engine_id() if shaded else "BLENDER_WORKBENCH"
        scene.render.resolution_x = int(resolution[0])
        scene.render.resolution_y = int(resolution[1])
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"

        # Per-tile labels burned by the renderer itself (no Pillow/fonts
        # needed): the note text is set per view in _render_view; every
        # other stamp field stays off. use_stamp itself is flipped on only
        # when a view provides a note.
        for p in _STAMP_PROPS:
            if p.startswith("use_stamp") and p not in ("use_stamp", "use_stamp_note"):
                try:
                    setattr(scene.render, p, False)
                except AttributeError:
                    pass
        scene.render.use_stamp = False
        try:
            scene.render.use_stamp_note = True
            scene.render.stamp_font_size = 18
        except AttributeError:
            pass

        if shaded:
            # Neutral lit studio so materials read. Override the world
            # background to a soft gray and add a few area lights, restoring
            # both afterward. Without lights an EEVEE render is black.
            world = scene.world
            if world is not None and world.use_nodes:
                bg = world.node_tree.nodes.get("Background")
                if bg is not None:
                    saved_world_bg = (bg.inputs[0].default_value[:], bg.inputs[1].default_value)
                    bg.inputs[0].default_value = (0.62, 0.62, 0.66, 1.0)
                    bg.inputs[1].default_value = 1.0
            for loc, en, sz in [((2.4, -2.8, 1.8), 600, 3),
                                ((-2.6, -2.0, 1.0), 200, 4),
                                ((0.0, 2.6, 1.6), 250, 4)]:
                ld = bpy.data.lights.new("APPreviewLight", "AREA")
                ld.energy = en; ld.size = sz
                lo = bpy.data.objects.new("APPreviewLight", ld)
                lo.location = (center.x + loc[0], center.y + loc[1], center.z + loc[2])
                scene.collection.objects.link(lo)
                temp_lights.append(lo)

        from _cpu_preview import preview
        with preview(scene, solid=not shaded):
            yield cam_obj
    finally:
        scene.camera = saved_camera
        scene.render.engine = saved_engine
        scene.render.filepath = saved_filepath
        scene.render.resolution_x = saved_resx
        scene.render.resolution_y = saved_resy
        scene.render.resolution_percentage = saved_resp
        scene.render.image_settings.file_format = saved_format
        for p, val in saved_stamp.items():
            try:
                setattr(scene.render, p, val)
            except AttributeError:
                pass
        if saved_color_type is not None:
            try:
                scene.display.shading.color_type = saved_color_type
            except AttributeError:
                pass
        if saved_world_bg is not None and scene.world is not None and scene.world.use_nodes:
            bg = scene.world.node_tree.nodes.get("Background")
            if bg is not None:
                bg.inputs[0].default_value = saved_world_bg[0]
                bg.inputs[1].default_value = saved_world_bg[1]
        for lo in temp_lights:
            ld = lo.data
            try:
                bpy.data.objects.remove(lo, do_unlink=True)
                bpy.data.lights.remove(ld)
            except Exception:
                pass
        try:
            bpy.data.objects.remove(cam_obj, do_unlink=True)
            bpy.data.cameras.remove(cam_data)
        except Exception:
            pass


def _render_view(cam_obj, location, target, out_path, note: str = "") -> str:
    """Place ``cam_obj`` at ``location`` aiming at ``target``, burn ``note``
    as the stamp label (when non-empty), render, and return the written
    path (forward slashes). Assumes an active _preview_scene block."""
    scene = bpy.context.scene
    cam_obj.location = location
    direction = mathutils.Vector(target) - cam_obj.location
    if direction.length < 1e-9:
        direction = mathutils.Vector((0.0, -1.0, 0.0))
    rot_quat = direction.to_track_quat("-Z", "Y")
    cam_obj.rotation_euler = rot_quat.to_euler()
    try:
        scene.render.use_stamp = bool(note)
        if note:
            scene.render.stamp_note_text = note
    except AttributeError:
        pass
    scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)
    return str(out_path).replace("\\", "/")


def _preview_resolution(pv: dict) -> tuple[int, int]:
    res = pv.get("resolution")
    try:
        if isinstance(res, (list, tuple)) and len(res) == 2:
            return int(res[0]), int(res[1])
    except (TypeError, ValueError):
        pass
    return (int(_HARDCODED_PREVIEWS["resolution"][0]),
            int(_HARDCODED_PREVIEWS["resolution"][1]))


def _preview_preset(config, preset=None):
    name = preset or config.get("angle_preset") or "standard"
    if not isinstance(name, str) or name not in ANGLE_PRESETS:
        raise ValueError(f"unknown preview angle preset {name!r}; "
                         f"choose {', '.join(sorted(ANGLE_PRESETS))} or pass --no-previews")
    return name


def render_previews(out_dir: str, meshes: list[bpy.types.Object],
                    armature_name: str = DEFAULT_ARMATURE,
                    *, body_mesh: str = DEFAULT_BODY_MESH,
                    shaded: bool = False, tag: str = "",
                    preset: str | None = None) -> list[str]:
    """Render preview PNGs of the fitted asset on the avatar.

    Writes one ``preview_{view}{tag}.png`` per view in the resolved angle
    preset (config ``blender.previews.angle_preset``, default "standard" -
    the legacy 9 eye-level/high views plus 4 low/under shots aimed at the
    downward-facing failure zones) into ``out_dir`` and returns the paths
    written. Agents reviewing fit quality pull these. ``preset`` overrides
    the config for one call ("legacy" | "standard" | "minimal").

    Two modes:
      - default (Workbench): solid shading, runs everywhere, best for
        judging FIT/placement (texture can't hide clipping).
      - ``shaded=True`` (EEVEE): shows MATERIALS/textures. Needs a GPU
        context; judge final material looks in Unity, not here.
    """
    pv = _config_previews()
    views = ANGLE_PRESETS[_preview_preset(pv, preset)]
    out_dir_p = Path(out_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)
    resolution = _preview_resolution(pv)

    arm = bpy.data.objects.get(armature_name)
    body = bpy.data.objects.get(body_mesh)
    bbox_targets = [m for m in meshes if _is_alive(m)]
    if body and _is_alive(body):
        bbox_targets.append(body)
    if arm and _is_alive(arm):
        bbox_targets.append(arm)
    if not bbox_targets:
        _log("render_previews: nothing alive to frame, skipping")
        return []

    mn, mx = _bbox(bbox_targets)
    center = (mn + mx) * 0.5
    height = max(0.1, mx.z - mn.z)
    width = max(0.1, max(mx.x - mn.x, mx.y - mn.y))
    distance = max(height, width) * 1.6 + 1.0

    written: list[str] = []
    try:
        with _preview_scene(center, shaded=shaded, resolution=resolution) as cam_obj:
            # Make the body unhide so it shows up under the outfit.
            # _select_only already force-unhides during fitting, but render
            # needs the same.
            saved_visibility = []
            for o in bbox_targets:
                saved_visibility.append((o, o.hide_viewport, o.hide_get()))
                o.hide_viewport = False
                o.hide_set(False)
            try:
                # Multi-angle set so tilt/rotation/displacement can't hide
                # behind a single straight-on view (a flat-front shot
                # famously misses an outfit that's lying on its back).
                # Camera always aims at center.
                d = distance
                for view_name, mult in views:
                    loc = center + mathutils.Vector((mult[0] * d, mult[1] * d, mult[2] * d))
                    out_path = out_dir_p / f"preview_{view_name}{tag}.png"
                    written.append(_render_view(cam_obj, loc, center, out_path, note=view_name))
                    _log(f"render_previews{' (shaded)' if shaded else ''}: wrote {out_path}")
            finally:
                for o, hv, hg in saved_visibility:
                    o.hide_viewport = hv
                    o.hide_set(hg)
    except Exception as e:
        _log(f"render_previews failed: {type(e).__name__}: {e}")

    return written


def _safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "mesh"


def render_mesh_closeups(out_dir: str, meshes: list[bpy.types.Object],
                         body_mesh: str = DEFAULT_BODY_MESH,
                         *, views: list[str] | None = None,
                         max_meshes: int = 6,
                         max_frames: int | None = None,
                         tag: str = "") -> list[str]:
    """Per-mesh framed close-ups: for each of the largest ``max_meshes``
    outfit meshes (by vert count), hide the OTHER outfit meshes (the body
    stays - occlusion is the signal) and frame the mesh's own bbox via
    ``camera_fit_coords`` + 1.15 margin. Falls back to a trig placement with
    a 0.35 m minimum distance for degenerate bboxes.

    Writes ``closeup_{mesh}_{view}{tag}.png``; ``views`` are names from
    ANGLE_PRESETS["standard"] (default from config, ["front", "back"]).
    ``max_frames`` caps total renders (budget: close-ups drop first).
    """
    pv = _config_previews()
    if views is None:
        views = pv.get("closeup_views") or ["front", "back"]
    resolution = _preview_resolution(pv)

    out_dir_p = Path(out_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)

    alive = [m for m in meshes if _is_alive(m) and m.type == "MESH"]
    if not alive:
        _log("render_mesh_closeups: nothing alive to frame, skipping")
        return []
    targets = sorted(alive, key=lambda m: len(m.data.vertices), reverse=True)
    targets = targets[: max(0, int(max_meshes))]
    if not targets:
        return []

    body = bpy.data.objects.get(body_mesh)
    if body is not None and not _is_alive(body):
        body = None
    view_dirs = dict(ANGLE_PRESETS["standard"])

    vis_objs = list(alive) + ([body] if body is not None else [])
    saved_visibility = [(o, o.hide_viewport, o.hide_get(), o.hide_render) for o in vis_objs]

    mn_all, mx_all = _bbox(vis_objs)
    scene_center = (mn_all + mx_all) * 0.5

    written: list[str] = []
    try:
        with _preview_scene(scene_center, shaded=False, resolution=resolution) as cam_obj:
            for mesh in targets:
                if max_frames is not None and len(written) >= max_frames:
                    _log("render_mesh_closeups: frame budget reached, stopping")
                    break
                # Only this outfit mesh + the body in frame.
                for o in alive:
                    o.hide_render = o is not mesh
                for o in (mesh, body) if body is not None else (mesh,):
                    o.hide_render = False
                    o.hide_viewport = False
                    o.hide_set(False)

                mn, mx = _bbox([mesh])
                mcenter = (mn + mx) * 0.5
                diag = (mx - mn).length
                corners = [mesh.matrix_world @ mathutils.Vector(c) for c in mesh.bound_box]
                flat = [f for co in corners for f in co]

                for view_name in views:
                    if max_frames is not None and len(written) >= max_frames:
                        break
                    mult = view_dirs.get(view_name, (0.0, -1.0, 0.0))
                    dirv = mathutils.Vector(mult)
                    if dirv.length < 1e-9:
                        dirv = mathutils.Vector((0.0, -1.0, 0.0))
                    dirv.normalize()

                    # Orient the camera down the view axis first -
                    # camera_fit_coords slides along the CURRENT view axis.
                    cam_obj.location = mcenter + dirv * max(diag, 0.35)
                    aim = (mcenter - cam_obj.location).to_track_quat("-Z", "Y")
                    cam_obj.rotation_euler = aim.to_euler()

                    loc = None
                    try:
                        deps = bpy.context.evaluated_depsgraph_get()
                        fit_loc, _fit_scale = cam_obj.camera_fit_coords(deps, flat)
                        fit_loc = mathutils.Vector(fit_loc)
                        # 1.15 margin so the silhouette isn't edge-clipped.
                        loc = mcenter + (fit_loc - mcenter) * 1.15
                    except Exception as e:
                        _log(f"render_mesh_closeups: camera_fit_coords failed on "
                             f"{mesh.name} ({e}); trig fallback")
                    if loc is None or (loc - mcenter).length < 0.35:
                        # Degenerate bbox (flat/point mesh) - trig fallback
                        # with a minimum working distance.
                        loc = mcenter + dirv * max(0.35, diag * 1.6 + 0.1)

                    fname = f"closeup_{_safe_filename(mesh.name)}_{view_name}{tag}.png"
                    written.append(_render_view(cam_obj, loc, mcenter, out_dir_p / fname,
                                                note=f"{mesh.name} {view_name}"))
                    _log(f"render_mesh_closeups: wrote {fname}")
    except Exception as e:
        _log(f"render_mesh_closeups failed: {type(e).__name__}: {e}")
    finally:
        for o, hv, hg, hr in saved_visibility:
            o.hide_viewport = hv
            o.hide_set(hg)
            o.hide_render = hr

    return written


# --- region shots ----------------------------------------------------------
# Bone-anchored close-ups of the classic failure zones. Bones resolve through
# _resolve_bone_synonym (see "humanoid bone synonyms" above).

# region -> (bone synonyms, camera direction from the anchor, distance m).
# "pair" regions average the L/R bone heads (feet).
_REGION_SHOTS: dict[str, dict] = {
    "hips_front":  {"syn": ("hips", "hip", "pelvis"),
                    "dir": (0.0, -1.0, 0.0), "dist": 0.85},
    "hips_back":   {"syn": ("hips", "hip", "pelvis"),
                    "dir": (0.0, 1.0, 0.0), "dist": 0.85},
    "chest_frontlo": {"syn": _CHEST_SYNONYMS,
                      "dir": (0.0, -0.85, -0.45), "dist": 0.85},
    "shoulders_fronthi": {"syn": ("neck", "chest", "upperchest"),
                          "dir": (0.0, -0.8, 0.55), "dist": 0.9},
    "feet_front":  {"syn": ("leftfoot", "footl", "lfoot", "leftankle", "anklel", "foot"),
                    "pair": ("rightfoot", "footr", "rfoot", "rightankle", "ankler"),
                    "dir": (0.0, -1.0, 0.25), "dist": 0.9},
    "feet_back":   {"syn": ("leftfoot", "footl", "lfoot", "leftankle", "anklel", "foot"),
                    "pair": ("rightfoot", "footr", "rfoot", "rightankle", "ankler"),
                    "dir": (0.0, 1.0, 0.25), "dist": 0.9},
}


def render_region_shots(out_dir: str, meshes: list[bpy.types.Object],
                        armature_name: str = DEFAULT_ARMATURE,
                        *, body_mesh: str = DEFAULT_BODY_MESH,
                        regions="auto", tag: str = "") -> list[str]:
    """Bone-anchored shots of the classic misfit zones (hips front/back,
    chest front-low, shoulders front-high, feet front/back) at a fixed
    ~0.85-0.9 m. Writes ``region_{name}{tag}.png``.

    ``regions="auto"`` skips regions the outfit bbox doesn't reach (a hat
    doesn't need feet shots); "all" or an explicit name list forces them.
    Never fatal: unresolvable bones warn + skip.
    """
    arm = bpy.data.objects.get(armature_name)
    if arm is None or arm.type != "ARMATURE" or not _is_alive(arm):
        _log(f"render_region_shots: armature {armature_name!r} not found - skipping")
        return []
    alive = [m for m in meshes if _is_alive(m) and m.type == "MESH"]
    if not alive:
        _log("render_region_shots: nothing alive, skipping")
        return []

    if isinstance(regions, str):
        wanted = list(_REGION_SHOTS)
        auto = regions == "auto"
    else:
        wanted = [r for r in (regions or []) if r in _REGION_SHOTS]
        auto = False

    pv = _config_previews()
    resolution = _preview_resolution(pv)
    out_dir_p = Path(out_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)

    mn, mx = _bbox(alive)
    center = (mn + mx) * 0.5

    def _anchor_point(spec: dict):
        bone = _resolve_bone_synonym(arm, spec["syn"])
        if bone is None:
            return None
        pt = arm.matrix_world @ arm.data.bones[bone].head_local
        pair = spec.get("pair")
        if pair:
            other = _resolve_bone_synonym(arm, pair)
            if other:
                pt = (pt + arm.matrix_world @ arm.data.bones[other].head_local) * 0.5
        return pt

    written: list[str] = []
    try:
        with _preview_scene(center, shaded=False, resolution=resolution) as cam_obj:
            saved_visibility = []
            vis_objs = list(alive)
            body = bpy.data.objects.get(body_mesh)
            if body is not None and _is_alive(body):
                vis_objs.append(body)
            for o in vis_objs:
                saved_visibility.append((o, o.hide_viewport, o.hide_get()))
                o.hide_viewport = False
                o.hide_set(False)
            try:
                for name in wanted:
                    spec = _REGION_SHOTS[name]
                    anchor = _anchor_point(spec)
                    if anchor is None:
                        _log(f"render_region_shots: no bone matched for {name!r} "
                             f"(synonyms {spec['syn']}) - skipping")
                        continue
                    if auto and not (mn.z - 0.15 <= anchor.z <= mx.z + 0.15):
                        _log(f"render_region_shots: outfit bbox doesn't reach "
                             f"{name!r} (z={anchor.z:.2f}) - skipping")
                        continue
                    dirv = mathutils.Vector(spec["dir"])
                    if dirv.length < 1e-9:
                        dirv = mathutils.Vector((0.0, -1.0, 0.0))
                    dirv.normalize()
                    loc = anchor + dirv * float(spec.get("dist", 0.85))
                    fname = f"region_{name}{tag}.png"
                    written.append(_render_view(cam_obj, loc, anchor, out_dir_p / fname,
                                                note=name))
                    _log(f"render_region_shots: wrote {fname}")
            finally:
                for o, hv, hg in saved_visibility:
                    o.hide_viewport = hv
                    o.hide_set(hg)
    except Exception as e:
        _log(f"render_region_shots failed: {type(e).__name__}: {e}")

    return written


# --- clipping visualization --------------------------------------------------

_CLIP_VIZ_ATTR = "AP_ClipViz"

# 4 angles shared by both clipping passes: straight front/back plus the two
# below-horizon shots where poke-through hides from eye level.
_CLIP_VIEWS: list[tuple[str, tuple[float, float, float]]] = [
    ("front",     (0.0, -1.0, 0.0)),
    ("back",      (0.0, 1.0, 0.0)),
    ("frontlo_l", (-0.60, -0.75, -0.35)),
    ("backlo",    (0.00, 0.85, -0.35)),
]


def _paint_clip_attribute(mesh, indices: list[int]) -> bool:
    """Create the temp AP_ClipViz POINT color attribute on ``mesh``: light
    gray base, red at ``indices`` + their 1-ring neighbors. Returns True if
    anything was painted. Caller MUST remove the attribute afterwards (the
    FBX exporter ships color attributes - colors_type="SRGB")."""
    import numpy as np

    me = mesh.data
    n = len(me.vertices)
    marked = {i for i in indices if 0 <= i < n}
    if not marked:
        return False
    # 1-ring flood so isolated verts read as visible blobs, not lone pixels.
    ring = set(marked)
    for e in me.edges:
        a, b = e.vertices
        if a in marked:
            ring.add(b)
        if b in marked:
            ring.add(a)

    # A leaked attribute would ship in later saves/exports (exporter uses
    # colors_type="SRGB"), so if anything below raises, remove it before
    # re-raising - the caller's `painted` bookkeeping never sees this mesh.
    attr = me.color_attributes.get(_CLIP_VIZ_ATTR)
    if attr is not None:
        # Stale leftover (previous leak / user-edited checkpoint): domain or
        # size may mismatch this mesh - recreate instead of reusing.
        me.color_attributes.remove(attr)
    attr = me.color_attributes.new(_CLIP_VIZ_ATTR, "FLOAT_COLOR", "POINT")
    try:
        cols = np.empty((n, 4), dtype=np.float32)
        cols[:] = (0.85, 0.85, 0.85, 1.0)
        idx = np.fromiter(ring, dtype=np.int64, count=len(ring))
        cols[idx] = (1.0, 0.0, 0.0, 1.0)
        attr.data.foreach_set("color", cols.reshape(-1))
        try:
            me.color_attributes.active_color = attr
        except (AttributeError, TypeError):
            pass
        me.update()
    except Exception:
        _remove_clip_attribute(mesh)
        raise
    return True


def _remove_clip_attribute(mesh) -> None:
    try:
        me = mesh.data
        attr = me.color_attributes.get(_CLIP_VIZ_ATTR)
        if attr is not None:
            me.color_attributes.remove(attr)
    except Exception as e:
        _log(f"_remove_clip_attribute: {mesh.name}: {e}")


def render_clipping_views(out_dir: str, meshes: list[bpy.types.Object],
                          body_mesh: str = DEFAULT_BODY_MESH,
                          *, clipping_report: list[dict] | None = None,
                          tag: str = "") -> list[str]:
    """Two-pass clipping visualization (exploits the existing BVH report).

    Pass A - red body poke-through (primary): WORKBENCH object-color mode,
    body painted red, outfit meshes light gray, 4 angles. ANY red pixel on
    the garment = body poking through - catches face-level poke-through the
    vert-based verifier misses. Files: ``clip_body_{view}{tag}.png``.

    Pass B - inside-vert heatmap: only when ``clipping_report`` (from
    ``verify_clipping(collect_indices=True)``) carries inside vert indices.
    Paints a temp AP_ClipViz POINT color attribute red at inside verts
    (+1-ring), hides the body, renders the same 4 angles in VERTEX color
    mode. Files: ``clip_verts_{view}{tag}.png``. The temp attribute is
    removed in ``finally`` (the FBX exporter has colors_type="SRGB").
    """
    body = bpy.data.objects.get(body_mesh)
    if body is None or not _is_alive(body):
        _log(f"render_clipping_views: body mesh {body_mesh!r} not found - skipping")
        return []
    alive = [m for m in meshes if _is_alive(m) and m.type == "MESH"]
    if not alive:
        _log("render_clipping_views: nothing alive, skipping")
        return []

    pv = _config_previews()
    resolution = _preview_resolution(pv)
    out_dir_p = Path(out_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)

    all_objs = alive + [body]
    mn, mx = _bbox(all_objs)
    center = (mn + mx) * 0.5
    height = max(0.1, mx.z - mn.z)
    width = max(0.1, max(mx.x - mn.x, mx.y - mn.y))
    distance = max(height, width) * 1.6 + 1.0

    saved_colors = [(o, tuple(o.color)) for o in all_objs]
    saved_visibility = [(o, o.hide_viewport, o.hide_get(), o.hide_render) for o in all_objs]

    written: list[str] = []
    painted: list = []
    try:
        with _preview_scene(center, shaded=False, resolution=resolution) as cam_obj:
            shading = bpy.context.scene.display.shading
            for o in all_objs:
                o.hide_viewport = False
                o.hide_set(False)
                o.hide_render = False

            # Pass A - red body under gray garments.
            shading.color_type = "OBJECT"
            body.color = (1.0, 0.02, 0.02, 1.0)
            for m in alive:
                m.color = (0.82, 0.82, 0.82, 1.0)
            for view_name, mult in _CLIP_VIEWS:
                loc = center + mathutils.Vector((mult[0] * distance,
                                                 mult[1] * distance,
                                                 mult[2] * distance))
                fname = f"clip_body_{view_name}{tag}.png"
                written.append(_render_view(cam_obj, loc, center, out_dir_p / fname,
                                            note=f"body-red {view_name}"))
                _log(f"render_clipping_views: wrote {fname}")

            # Pass B - inside-vert heatmap, only when the verifier found
            # inside verts AND collected their indices.
            indices_by_mesh = {
                r.get("mesh_name"): r.get("inside_indices") or []
                for r in (clipping_report or [])
                if r.get("inside_count") and r.get("inside_indices")
            }
            if indices_by_mesh:
                try:
                    for m in alive:
                        idxs = indices_by_mesh.get(m.name)
                        if idxs and _paint_clip_attribute(m, idxs):
                            painted.append(m)
                    if painted:
                        shading.color_type = "VERTEX"
                        body.hide_render = True
                        for view_name, mult in _CLIP_VIEWS:
                            loc = center + mathutils.Vector((mult[0] * distance,
                                                             mult[1] * distance,
                                                             mult[2] * distance))
                            fname = f"clip_verts_{view_name}{tag}.png"
                            written.append(_render_view(cam_obj, loc, center,
                                                        out_dir_p / fname,
                                                        note=f"inside-verts {view_name}"))
                            _log(f"render_clipping_views: wrote {fname}")
                finally:
                    for m in painted:
                        _remove_clip_attribute(m)
                    painted = []
    except Exception as e:
        _log(f"render_clipping_views failed: {type(e).__name__}: {e}")
    finally:
        # Belt-and-suspenders: the temp attribute must never survive this
        # function (it would ship in the FBX export otherwise).
        for m in painted:
            _remove_clip_attribute(m)
        for o, col in saved_colors:
            try:
                o.color = col
            except Exception:
                pass
        for o, hv, hg, hr in saved_visibility:
            o.hide_viewport = hv
            o.hide_set(hg)
            o.hide_render = hr

    return written


# --- contact sheets ----------------------------------------------------------

def compose_contact_sheets(out_dir: str, tile_paths: list[str],
                           *, sheet_name: str = "sheet_overview",
                           cols: int = 4, max_tiles: int = 16) -> list[str]:
    """Compose already-rendered PNGs into grid contact sheets - pure bpy +
    numpy, headless-safe, no Pillow (labels were burned per-tile by the
    render stamp). Caps ``max_tiles`` per sheet; overflow continues into
    ``{sheet_name}_2.png``, ``_3.png``, ... Loaded images are removed from
    bpy.data afterwards.

    Sheets are for triage; the full-res per-view files remain for zoom-in.
    """
    import numpy as np

    paths = [p for p in (tile_paths or []) if p and Path(p).exists()]
    if not paths:
        return []
    cols = max(1, int(cols))
    max_tiles = max(1, int(max_tiles))
    out_dir_p = Path(out_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    chunks = [paths[i:i + max_tiles] for i in range(0, len(paths), max_tiles)]
    for ci, chunk in enumerate(chunks):
        loaded: list = []
        out_img = None
        try:
            arrs = []
            for p in chunk:
                img = bpy.data.images.load(str(p))
                loaded.append(img)
                w, h = int(img.size[0]), int(img.size[1])
                if w <= 0 or h <= 0:
                    continue
                buf = np.empty(w * h * 4, dtype=np.float32)
                # foreach_get/foreach_set are the ONLY sane-speed pixel API
                # (pixels[:] is orders of magnitude slower).
                img.pixels.foreach_get(buf)
                # Blender stores rows bottom-up; flip to top-down for blitting.
                arrs.append(np.flipud(buf.reshape(h, w, 4)))
            if not arrs:
                continue

            th = max(a.shape[0] for a in arrs)
            tw = max(a.shape[1] for a in arrs)
            rows = (len(arrs) + cols - 1) // cols
            grid = np.empty((rows * th, cols * tw, 4), dtype=np.float32)
            grid[:] = (0.06, 0.06, 0.06, 1.0)
            for i, a in enumerate(arrs):
                r, c = divmod(i, cols)
                grid[r * th:r * th + a.shape[0], c * tw:c * tw + a.shape[1], :] = a

            out_img = bpy.data.images.new(f"AP_{sheet_name}", width=cols * tw,
                                          height=rows * th, alpha=True)
            # Back to Blender's bottom-up row order before writing.
            out_img.pixels.foreach_set(np.ascontiguousarray(np.flipud(grid)).reshape(-1))
            suffix = "" if ci == 0 else f"_{ci + 1}"
            out_path = out_dir_p / f"{sheet_name}{suffix}.png"
            out_img.filepath_raw = str(out_path)
            out_img.file_format = "PNG"
            out_img.save()
            written.append(str(out_path).replace("\\", "/"))
            _log(f"compose_contact_sheets: wrote {out_path} ({len(arrs)} tiles)")
        except Exception as e:
            _log(f"compose_contact_sheets failed on chunk {ci}: {type(e).__name__}: {e}")
        finally:
            for img in loaded:
                try:
                    bpy.data.images.remove(img)
                except Exception:
                    pass
            if out_img is not None:
                try:
                    bpy.data.images.remove(out_img)
                except Exception:
                    pass

    return written


def render_preview_extras(out_dir: str, meshes: list[bpy.types.Object],
                          armature_name: str = DEFAULT_ARMATURE,
                          *, body_mesh: str = DEFAULT_BODY_MESH,
                          preview_paths: list[str] | None = None,
                          clipping_report: list[dict] | None = None,
                          warnings: list[str] | None = None,
                          tag: str = "") -> dict:
    """Run every post-``render_previews`` verification render stage -
    region shots, clipping views, close-ups, contact sheets - each in its
    own try/except (warnings-not-fatal), honoring config
    ``blender.previews`` toggles and the ``max_renders`` frame budget
    (close-ups are dropped first when over budget).

    Shared by run_pipeline and checkpoint_pipeline so their result dicts stay
    in sync. Returns::

        {"closeup_paths": [...], "region_paths": [...],
         "clipping_view_paths": [...], "contact_sheet_paths": [...]}
    """
    pv = _config_previews()
    if warnings is None:
        warnings = []
    preview_paths = preview_paths or []
    result = {
        "closeup_paths": [],
        "region_paths": [],
        "clipping_view_paths": [],
        "contact_sheet_paths": [],
    }
    try:
        max_renders = int(pv.get("max_renders", 32))
    except (TypeError, ValueError):
        max_renders = 32
    frames = len(preview_paths)

    if pv.get("region_shots", True):
        try:
            result["region_paths"] = render_region_shots(
                out_dir, meshes, armature_name, body_mesh=body_mesh,
                regions=pv.get("regions", "auto"), tag=tag)
        except Exception as e:
            warnings.append(f"render_region_shots failed: {e}")
            _log(f"render_region_shots raised {type(e).__name__}: {e} (continuing)")
    frames += len(result["region_paths"])

    if pv.get("clipping_views", True):
        try:
            result["clipping_view_paths"] = render_clipping_views(
                out_dir, meshes, body_mesh, clipping_report=clipping_report, tag=tag)
        except Exception as e:
            warnings.append(f"render_clipping_views failed: {e}")
            _log(f"render_clipping_views raised {type(e).__name__}: {e} (continuing)")
    frames += len(result["clipping_view_paths"])

    if pv.get("closeups", True):
        remaining = max_renders - frames
        if remaining <= 0:
            warnings.append(
                f"preview frame budget ({max_renders}) exhausted - close-ups dropped")
        else:
            try:
                try:
                    max_meshes = int(pv.get("closeup_max_meshes", 6))
                except (TypeError, ValueError):
                    max_meshes = 6
                result["closeup_paths"] = render_mesh_closeups(
                    out_dir, meshes, body_mesh,
                    views=pv.get("closeup_views"),
                    max_meshes=max_meshes,
                    max_frames=remaining, tag=tag)
            except Exception as e:
                warnings.append(f"render_mesh_closeups failed: {e}")
                _log(f"render_mesh_closeups raised {type(e).__name__}: {e} (continuing)")

    if pv.get("contact_sheet", True):
        try:
            cols = int(pv.get("contact_sheet_cols", 4))
        except (TypeError, ValueError):
            cols = 4
        try:
            sheets: list[str] = []
            if preview_paths:
                sheets += compose_contact_sheets(
                    out_dir, preview_paths, sheet_name="sheet_overview", cols=cols)
            detail = (result["closeup_paths"] + result["region_paths"]
                      + result["clipping_view_paths"])
            if detail:
                sheets += compose_contact_sheets(
                    out_dir, detail, sheet_name="sheet_detail", cols=cols)
            result["contact_sheet_paths"] = sheets
        except Exception as e:
            warnings.append(f"compose_contact_sheets failed: {e}")
            _log(f"compose_contact_sheets raised {type(e).__name__}: {e} (continuing)")

    # Last consumer of the per-vert indices: strip them so callers' DONE
    # sentinel JSON doesn't balloon by tens of thousands of ints per mesh.
    if clipping_report:
        for rep in clipping_report:
            if isinstance(rep, dict):
                rep.pop("inside_indices", None)

    return result


# ---------- top-level ----------

def enforce_clipping_verdict(report, out_blend, threshold=AUTO_CLIPPING_FAIL_THRESHOLD, *, overrides=()):
    return _clipping_tools().enforce(report, out_blend, threshold=threshold, overrides=overrides)


class AutomaticExportError(RuntimeError):
    anchor = "export-verdict"

    def __init__(self, message, audit=None):
        super().__init__(message)
        self.audit = audit or {}


def export_verified(out_fbx, out_blend, meshes, armature, body, face, *, diagnostic_meshes=()):
    """Re-import in a clean Blender process without changing the fit scene."""
    dest = Path(out_fbx).resolve()
    verifier = Path(__file__).resolve().parent / "fit" / "export_fbx.py"
    face = face if bpy.data.objects.get(face) else ""
    with tempfile.TemporaryDirectory(prefix="verify-fbx-", dir=dest.parent) as folder:
        # Keep the FBX beside the destination so relative texture references
        # resolve the same way before and after it is promoted.
        candidate = dest.parent / f".{Path(folder).name}-{dest.name}"
        report = Path(folder) / "report.json"
        try:
            export_for_vrchat(str(candidate), meshes, armature, body)
            command = [
                bpy.app.binary_path, "--background", "--factory-startup", "--disable-autoexec",
                out_blend, "--python", str(verifier), "--", "--verify-existing", str(candidate),
                "--armature", armature, "--body-mesh", body, "--face-mesh", face,
                "--report", str(report),
            ]
            for mesh in meshes:
                command.extend(("--garments", mesh.name))
                if mesh.name in diagnostic_meshes:
                    command.extend(("--ignore-weight-group", f"{mesh.name}={FIT_DIAGNOSTIC_GROUP}"))
            # Factory startup can synchronize extension dependencies. Keep both
            # paths separate from the user's installation and create them first.
            env = os.environ.copy()
            for kind in ("CONFIG", "EXTENSIONS"):
                scratch = Path(folder) / kind.lower()
                scratch.mkdir()
                env["BLENDER_USER_" + kind] = str(scratch)
            process = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     encoding="utf-8", errors="replace", timeout=600, check=False, env=env)
            verification = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
            if process.returncode != 0 or verification.get("verified") is not True:
                errors = verification.get("problems") or process.stdout.strip().splitlines()[-8:]
                raise AutomaticExportError("automatic FBX verification failed: " + " | ".join(errors),
                                           {"export": verification})
            promote(candidate, dest)
            verification["fbx"] = str(dest)
            return verification
        except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
            if isinstance(exc, AutomaticExportError):
                raise
            raise AutomaticExportError(f"automatic FBX export failed: {exc}") from exc
        finally:
            candidate.unlink(missing_ok=True)


def run_pipeline(
    outfit_name: str,
    outfit_fbx: str,
    base_blend: str,
    out_blend: str,
    out_fbx: str,
    style: str = "auto",
    *,
    body_mesh: str = DEFAULT_BODY_MESH,
    armature: str = DEFAULT_ARMATURE,
    face_mesh: str = DEFAULT_FACE_MESH,
    orient_rotation: bool = True,
    previews: bool = True,
    allow_burial=(),
    collision_meshes=(),
    launch_token=None,
) -> dict:
    """Fit a copy, verify the exported asset, and record whether Unity may reuse it."""
    dest = Path(out_fbx)
    context = (launched_attempt(dest, launch_token) if launch_token
               else fit_attempt(dest, source=outfit_fbx))
    with context:
        check_base_outputs(base_blend, out_blend, out_fbx)
        fresh_outputs([base_blend, outfit_fbx], [out_blend, out_fbx, str(out_blend) + "1"])
        if previews:
            fresh_outputs([], [Path(out_fbx).parent / "previews" / outfit_name])
        return _fit_and_export(outfit_name, outfit_fbx, base_blend, out_blend, out_fbx, style,
                               body_mesh=body_mesh, armature=armature, face_mesh=face_mesh,
                               orient_rotation=orient_rotation, previews=previews, allow_burial=allow_burial,
                               collision_meshes=collision_meshes)


def _fit_and_export(
    outfit_name: str,
    outfit_fbx: str,
    base_blend: str,
    out_blend: str,
    out_fbx: str,
    style: str = "auto",
    *,
    body_mesh: str = DEFAULT_BODY_MESH,
    armature: str = DEFAULT_ARMATURE,
    face_mesh: str = DEFAULT_FACE_MESH,
    orient_rotation: bool = True,
    previews: bool = True,
    allow_burial=(),
    collision_meshes=(),
) -> dict:
    """Full automatic fit: open base -> import -> align -> orient -> elastic
    fit -> parent -> weight transfer -> drop vendor armature -> fit_to_body
    -> clipping check -> export -> previews. Returns a result dict.

    ``body_mesh`` / ``armature`` / ``face_mesh`` (the CLI's --body-mesh /
    --armature / --face-mesh) name the base avatar's objects and are threaded
    explicitly into every stage (stage functions call the armature
    ``armature_name``). ``face_mesh`` joins the body in the collision audit. ``orient_rotation=False`` disables orient_outfit's -90X flip
    for outfits it tips over.
    """
    armature_name = armature
    warnings: list[str] = []
    if style == "auto":
        style = detect_style_from_name(outfit_name)
        warnings.append(f"auto-detected style={style!r} from outfit name {outfit_name!r}")

    if previews:
        _preview_preset(_config_previews())

    open_base(base_blend, out_blend)
    for label, name, kind in (("body mesh", body_mesh, "MESH"),
                              ("armature", armature_name, "ARMATURE")):
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != kind:
            raise RuntimeError(
                f"{label} {name!r} ({kind}) not found in {base_blend}; pass the "
                f"base's real names with --body-mesh / --armature")

    meshes, imported_armatures = import_outfit_fbx(
        outfit_fbx, body_mesh=body_mesh, armature_name=armature_name)
    if not meshes:
        raise RuntimeError("FBX imported no mesh objects")

    # Bind-pose alignment: vendor outfits are rigged to other base avatars
    # whose rest pose is offset from yours (typically centimetres vertically).
    # Use bone-name correspondence to compute and apply the exact translation
    # before fitting - turns a hard cross-body fit into a near-trivial one.
    align_result = align_to_avatar(
        meshes,
        source_rig_for_alignment(imported_armatures),
        armature_name,
    )
    if align_result.get("applied"):
        warnings.append(
            f"aligned to avatar via {align_result['common_bones']} common bones, "
            f"offset={align_result['median_offset']}"
        )
    elif align_result.get("reason") == "no imported armature":
        # Mesh-only FBX (vendor 'Mesh' variants) - no source armature to
        # compare. Fall back to vertex-group-anchored alignment using the
        # avatar's bones as ground truth and the outfit's bone-name vertex
        # weights as the implied source bone positions.
        _log("align_to_avatar: no source armature in FBX, trying vertex-group fallback")
        align_result = align_to_avatar_via_vertex_groups(
            meshes, armature_name, body_mesh=body_mesh)
        if align_result.get("applied"):
            method = align_result.get("method", "vg")
            if method == "vertex_groups":
                warnings.append(
                    f"aligned via vertex-group anchors {align_result['anchors']}, "
                    f"offset={align_result['median_offset']}"
                )
            elif method == "bbox_center":
                warnings.append(
                    f"aligned via bbox z-center fallback (z_delta={align_result['z_delta']}m); "
                    "may be off for top-only or bottom-only outfits"
                )
        else:
            warnings.append(f"avatar alignment skipped: {align_result.get('reason')}")
    else:
        warnings.append(f"avatar alignment skipped: {align_result.get('reason')}")

    orient_result = orient_outfit(meshes, body_mesh, allow_rotation=orient_rotation)
    warnings.extend(orient_result.get("warnings", []))

    # Save mid-stage so a failure leaves a recoverable .blend
    bpy.ops.wm.save_mainfile()

    if efit_available():
        fit_result = fit_elastic(meshes, body_mesh, style=style)
    else:
        # Keep going without the fit: weight transfer, fit_to_body and the
        # export still produce a usable (unfitted) outfit.
        _warn("Elastic Clothing Fit add-on not found (bpy.ops.efit.fit); "
              "continuing without the elastic fit")
        fit_result = {"warnings": ["elastic fit skipped: Elastic Clothing Fit add-on not installed/enabled"],
                      "operator": None, "passes": 0}
    warnings.extend(fit_result.get("warnings", []))

    parent_to_armature(meshes, armature_name)

    wt_result = weight_transfer(body_mesh, meshes, armature_name)
    warnings.extend(wt_result.get("warnings", []))

    # The vendor armature came in with the FBX. Now that outfit meshes are
    # parented to the base armature and weight-painted against the body, the
    # imported armature is dead weight - remove it.
    removed = remove_imported_armatures(imported_armatures)
    if removed:
        warnings.append(f"removed imported armatures: {removed}")

    bpy.ops.wm.save_mainfile()

    # Fit-to-body. After Elastic Clothing Fit + Robust Weight Transfer, sub-mm
    # clipping and z-fight regions remain (vendor topology rarely matches the
    # base exactly, and weight transfer doesn't move geometry). This pass
    # pushes outfit verts that sit inside the body outward to body_surface +
    # offset, with a normal-alignment filter so fringe and decorations are
    # preserved. Reverse pass clears sharp body protrusions
    # the forward pass underestimates. The body is never modified (fix the
    # fit, never the body).
    fb_offset = _resolve_fit_to_body_offset(style)
    fit_body_reports: list[dict] = []
    try:
        fit_body_reports = fit_to_body(meshes, body_mesh, offset=fb_offset)
        warnings.append(f"fit_to_body: offset={fb_offset*1000:.1f}mm (style={style!r})")
    except Exception as e:
        warnings.append(f"fit_to_body failed: {e}")
        _log(f"fit_to_body raised {type(e).__name__}: {e} (continuing)")

    for r in fit_body_reports:
        moved = r.get("verts_pushed_forward", 0) + r.get("verts_pushed_reverse", 0)
        if moved:
            warnings.append(
                f"fit_to_body: {r['mesh_name']} pushed {moved} verts "
                f"(fwd={r['verts_pushed_forward']}, "
                f"rev={r['verts_pushed_reverse']}, "
                f"avg={r['avg_displacement_mm']}mm, "
                f"max={r['max_displacement_mm']}mm)"
            )

    bpy.ops.wm.save_mainfile()

    # Audit the candidate before export. A failed or unavailable audit cannot
    # validate the fit, so leave the saved blend for inspection.
    clipping_report = verify_clipping(meshes, body_mesh, collect_indices=True, armature_name=armature_name,
                                      face_mesh=face_mesh, collision_meshes=collision_meshes)
    enforce_clipping_verdict(clipping_report, out_blend, overrides=allow_burial)

    for r in clipping_report:
        if r.get("warn"):
            warnings.append(
                f"clipping: {r['mesh_name']} has {r['inside_count']}/"
                f"{r['total_verts']} verts inside body "
                f"({r['inside_pct']*100:.1f}%) - {r['suggestion']}"
            )

    diagnosed = {r["mesh_name"] for r in fit_body_reports
                 if r.get("verts_pushed_forward", 0) or r.get("verts_pushed_reverse", 0)}
    try:
        verification = export_verified(out_fbx, out_blend, meshes, armature_name, body_mesh, face_mesh,
                                       diagnostic_meshes=diagnosed)
    except AutomaticExportError as exc:
        exc.audit["clipping_report"] = clipping_report
        raise

    # Visual verification step - Workbench renders agents can review without
    # opening Blender. Lives next to the output FBX so previews follow the
    # export wherever it goes.
    preview_dir = None
    preview_paths: list[str] = []
    preview_extras = {"closeup_paths": [], "region_paths": [],
                      "clipping_view_paths": [], "contact_sheet_paths": []}
    if previews:
        preview_dir = str(Path(out_fbx).parent / "previews" / outfit_name).replace("\\", "/")
        try:
            preview_paths = render_previews(preview_dir, meshes, armature_name, body_mesh=body_mesh)
            preview_extras = render_preview_extras(
                preview_dir, meshes, armature_name,
                body_mesh=body_mesh,
                preview_paths=preview_paths,
                clipping_report=clipping_report,
                warnings=warnings,
            )
        except Exception as e:
            warnings.append(f"preview rendering failed: {e}")
            _log(f"preview rendering failed: {type(e).__name__}: {e}")

    for report in clipping_report:
        report.pop("inside_indices", None)
    return {
        "outfit_name": outfit_name,
        "style": style,
        "body_mesh": body_mesh,
        "armature": armature_name,
        "face_mesh": face_mesh,
        "blend_out": out_blend,
        "fbx_out": out_fbx,
        "imported_meshes": [m.name for m in meshes],
        "removed_armatures": removed,
        "warnings": warnings,
        "fit_operator": fit_result.get("operator"),
        "fit_unchanged": fit_result.get("unchanged", []),
        "fit_moved_mm": fit_result.get("moved_mm", {}),
        "weight_operator": wt_result.get("operator"),
        "single_bone_meshes": wt_result.get("single_bone", []),
        "fit_to_body_report": fit_body_reports,
        "clipping_report": clipping_report,
        "export_verified": verification["verified"],
        "alignment": align_result,
        "preview_dir": preview_dir,
        "preview_paths": preview_paths,
        "contact_sheet_paths": preview_extras["contact_sheet_paths"],
        "closeup_paths": preview_extras["closeup_paths"],
        "region_paths": preview_extras["region_paths"],
        "clipping_view_paths": preview_extras["clipping_view_paths"],
    }
