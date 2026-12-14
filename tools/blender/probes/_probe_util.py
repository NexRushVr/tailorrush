# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared plumbing for the probe scripts (argument parsing after Blender's
``--`` separator, sentinel output, add-on status). Not a probe itself.

Every probe prints ``[AVATAR_PIPELINE] DONE <json>`` on success. With
``--out <path>`` the full report is written there as JSON and the DONE line
carries only ``{"out": <path>, "ok": ...}``; without it the DONE line carries
the whole report. Failures print ``[AVATAR_PIPELINE] ERROR: <message>`` and
exit 2.
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

import bpy  # type: ignore

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import fit_help

DONE_PREFIX = "[AVATAR_PIPELINE] DONE "

# Add-on name keywords worth reporting for avatar work.
RELEVANT_ADDON_KEYS = ("mcp", "elastic", "robust", "weight", "cats", "avatar",
                       "vrchat", "vrc", "tuxedo", "fbx")


def script_args() -> list[str]:
    """Arguments after Blender's ``--`` separator (empty when absent, e.g.
    when the probe is exec'd from the Python console)."""
    if "--" in sys.argv:
        return sys.argv[sys.argv.index("--") + 1:]
    return []


def parser(prog: str, description: str) -> argparse.ArgumentParser:
    ap = fit_help.HelpArgumentParser(prog=prog, description=description)
    ap.tool = "probe"
    ap.add_argument("--out", default=None, help="Write the JSON report to this path")
    return ap


def op_registered(path: str) -> bool:
    """True if operator ``path`` (e.g. "efit.fit") is registered. hasattr() on
    bpy.ops is always True, so resolve the RNA type instead."""
    mod = bpy.ops
    try:
        for part in path.split("."):
            mod = getattr(mod, part)
        mod.get_rna_type()
        return True
    except (AttributeError, KeyError, RuntimeError):
        return False


def addon_status(keys=RELEVANT_ADDON_KEYS) -> list[dict]:
    """Installed add-ons/extensions whose name matches ``keys``, with version
    and enabled state."""
    import addon_utils  # type: ignore
    out = []
    for mod in addon_utils.modules():
        if hasattr(addon_utils, "module_bl_info"):
            info = addon_utils.module_bl_info(mod)
        else:
            info = getattr(mod, "bl_info", {}) or {}
        name = str(info.get("name", ""))
        if not any(k in name.lower() for k in keys):
            continue
        loaded = addon_utils.check(mod.__name__)[1]
        version = info.get("version", "?")
        if isinstance(version, (tuple, list)):
            version = ".".join(str(v) for v in version)
        out.append({"name": name, "module": mod.__name__,
                    "version": str(version), "enabled": bool(loaded)})
    return sorted(out, key=lambda a: a["name"].lower())


def pipeline_addons() -> dict:
    """Registration state of the operators the outfit pipeline drives."""
    scene = bpy.context.scene
    return {
        "elastic_clothing_fit": op_registered("efit.fit") and hasattr(scene, "efit_props"),
        "robust_weight_transfer": (op_registered("object.skin_weight_transfer")
                                   and hasattr(scene, "robust_weight_transfer_settings")),
        "fbx_import": op_registered("import_scene.fbx"),
        "fbx_export": op_registered("export_scene.fbx"),
    }


def emit(report: dict, out: str | None) -> None:
    ok = bool(report.get("ok", True))
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2, default=str) + "\n")
        print(DONE_PREFIX + json.dumps({"out": str(path).replace("\\", "/"), "ok": ok}), flush=True)
    else:
        print(DONE_PREFIX + json.dumps(report, default=str), flush=True)


def run(main) -> None:
    """Call ``main()`` (which returns the report dict and the --out path) and
    print the sentinel; any exception becomes an ERROR sentinel + exit 2."""
    try:
        report, out = main()
    except SystemExit:
        raise
    except Exception as exc:
        fit_help.emit_error("probe", exc, source=Path(bpy.data.filepath).stem,
                            blender=bpy.app.version_string)
        traceback.print_exc()
        sys.exit(2)
    fit_help.record("probe", source=Path(bpy.data.filepath).stem, report=report,
                    blender=bpy.app.version_string)
    emit(report, out)
