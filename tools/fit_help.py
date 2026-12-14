# SPDX-License-Identifier: GPL-3.0-or-later
"""Local, shareable fit diagnostics used by both Blender and the orchestrator."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import sys
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GUIDE = "docs/when-it-fails.md"
ERROR_PREFIX = "[AVATAR_PIPELINE] ERROR: "
TOOL_ANCHORS = {
    "profiles": "setup",
    "doctor": "setup",
    "prep": "prep",
    "probe": "probe",
    "run_blender": "automatic-fit",
    "checkpoint_pipeline": "staged-fit",
    "audit_rest_clipping": "automatic-fit-rejected",
    "audit_layers": "layers",
    "layer_pushout": "layers",
    "unpush_covered": "layers",
    "harmonize_weights": "weights-and-poses",
    "rebind_region_weights": "weights-and-poses",
    "pose_clip_audit": "weights-and-poses",
    "pose_bake_clearance": "weights-and-poses",
    "export_fbx": "export-verdict",
    "compare_fbx_meshes": "export-verdict",
    "pipeline": "unity-wiring",
    "run_unity": "unity-wiring",
}
DEFAULT_ANCHOR = "staged-fit"
ANCHORS = set(TOOL_ANCHORS.values()) | {DEFAULT_ANCHOR}
FOOTER_RE = re.compile(r"See docs/when-it-fails\.md#([a-z-]+)\.?$")
MEASURES = {
    "inside_count", "inside_pct", "total_verts", "deepest_mm", "depth_tolerance_mm",
    "triangle_intersections", "mixed_ray_votes", "confirmed_deep_vertices", "body_boundary_edges",
    "inside", "inside_verts", "max_depth_mm", "motion", "max_stretch", "crossed", "outer_verts",
    "worst_mm", "share_pct", "gap_p50_mm", "p50", "p50_signed_mm", "gap_p95_mm", "median_mm",
    "ours_pct", "vendor_pct", "ours_worst_mm", "vendor_worst_mm", "worse_than_vendor",
    "uniform_scale", "buried", "ambiguous_vertices", "buried_pct", "verified", "mismatched_vertices",
    "max_abs_delta", "common_bones", "alias_matches", "scale", "problems", "unweighted_verts",
}


def local_home() -> Path:
    override = os.environ.get("AVATAR_PIPELINE_HOME")
    return Path(override).expanduser() if override else Path.home() / ".avatar-pipeline"


def anchor_for(tool: str, error=None) -> str:
    explicit = getattr(error, "anchor", None)
    if explicit in ANCHORS:
        return explicit
    message = str(error).lower()
    if "automatic fit rejected" in message or "allow-burial" in message:
        return "automatic-fit-rejected"
    if "no blender found" in message or "profile base .blend missing" in message:
        return "setup"
    if "multiple armatures" in message or "alignment moved" in message:
        return "probe"
    if "cannot reuse" in message or "fbx verification failed" in message:
        return "export-verdict"
    return TOOL_ANCHORS.get(tool, DEFAULT_ANCHOR)


def error_line(tool: str, error) -> str:
    message = " | ".join(part.strip() for part in str(error).splitlines() if part.strip())
    message = message or type(error).__name__
    old = FOOTER_RE.search(message)
    if old and old.group(1) in ANCHORS:
        return ERROR_PREFIX + message
    return f"{ERROR_PREFIX}{message} See {GUIDE}#{anchor_for(tool, error)}"


# Unquoted paths have no reliable end delimiter. Discard the rest of that
# diagnostic line, even when it contains another message or a useful basename.
_ABSOLUTE = re.compile(r"(?:file:\s*(?:[/\\]|%2f)|[a-z]:[\\/]|\\\\|//|(?<!\w)[/\\])[^\r\n]*", re.I)
_USER_PATH = re.compile(r"[/\\](?:Users|home)[/\\]+([^/\\\r\n]+)[/\\]", re.I)
_PRIVATE_ID = re.compile(r"(?:avtr|usr|wrld)_[0-9a-f-]{16,}", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)


def scrub(text: str, *, accounts=()) -> str:
    """Remove absolute paths, account names (even in filenames), emails and IDs."""
    users = {os.environ.get(key) for key in ("USER", "USERNAME", "LOGNAME")}
    users.add(Path.home().name)
    users.update(accounts)
    users.update(_USER_PATH.findall(text))
    text = _ABSOLUTE.sub("<path>", text)
    text = _EMAIL.sub("<email>", _PRIVATE_ID.sub("<id>", text))
    # Shield placeholders so even short local names cannot corrupt them on a second pass.
    tokens = re.split(r"(<(?:user|path|email|id)>)", text)
    for user in sorted(filter(None, users), key=len, reverse=True):
        for i in range(0, len(tokens), 2):
            tokens[i] = re.sub(re.escape(user), "<user>", tokens[i], flags=re.I)
    return "".join(tokens)


def accounts_in(value):
    if isinstance(value, str):
        yield from _USER_PATH.findall(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from accounts_in(key)
            yield from accounts_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from accounts_in(item)
def measurements(report, *, accounts=()) -> list[str]:
    lines = []
    accounts = set(accounts).union(accounts_in(report))

    def walk(value, label=()):
        if len(lines) >= 24:
            return
        if isinstance(value, dict):
            sizes = []
            for key, item in value.items():
                if key == "inside_pct" and isinstance(item, (int, float)):
                    sizes.append(f"inside_pct={100 * item:.5g}%")
                elif key in {"ours_pct", "vendor_pct"} and isinstance(item, (int, float)):
                    sizes.append(f"{key}={item:.5g}%")
                elif key in MEASURES and isinstance(item, (int, float, bool)):
                    sizes.append(f"{key}={item:.5g}" if isinstance(item, float) else f"{key}={item}")
                elif key in {"problems", "common_bones", "alias_matches", "comparisons", "pairs"} and isinstance(item, list):
                    sizes.append(f"{key}={len(item)}")
            if sizes:
                name = value.get("mesh_name") or value.get("name")
                place = [*label, name] if isinstance(name, str) else label
                location = scrub(" > ".join(place) or "Audit", accounts=accounts)[:180]
                lines.append(f"{location}: {', '.join(sizes)}"[:500])
            for key, item in value.items():
                walk(item, (*label, str(key)))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    walk(item, label)

    walk(report)
    return lines[:24]


def _version() -> str:
    try:
        plugin = REPO / ".claude-plugin" / "plugin.json"
        return json.loads(plugin.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "unknown"


def record(tool: str, *, outfit="", source="", error=None, report=None, blender="") -> None:
    """Store one bounded, scrubbed record per tool and input. Diagnostics never fail a fit."""
    key = hashlib.sha256(f"{tool}\0{outfit.casefold()}\0{source.casefold()}".encode()).hexdigest()[:20]
    folder = local_home() / "fit-diagnostics"
    kind = "error" if error is not None else "audit"
    target = folder / f"{key}.{kind}.json"
    temp = folder / f".{uuid.uuid4().hex}.tmp"
    line = error_line(tool, error) if error is not None else ""
    accounts = set(accounts_in([line, report]))
    payload = {
        "time": time.time(), "tool": tool, "outfit_key": input_key(outfit or source),
        "source_key": input_key(source),
        "anchor": anchor_for(tool, error), "error": scrub(line, accounts=accounts)[:4000],
        "numbers": measurements(report, accounts=accounts), "blender": blender, "tailorrush": _version(),
        "python": platform.python_version(),
    }
    if error is None and not payload["numbers"]:
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, target)
    except OSError:
        pass


def input_key(label: str) -> str:
    return hashlib.sha256(label.casefold().encode()).hexdigest() if label else ""


def emit_error(tool: str, error, *, outfit="", source="", report=None, blender="") -> None:
    print(error_line(tool, error), flush=True)
    record(tool, outfit=outfit, source=source, error=error, report=report, blender=blender)


class HelpArgumentParser(argparse.ArgumentParser):
    tool = DEFAULT_ANCHOR

    def error(self, message):
        self.print_usage(sys.stderr)
        emit_error(self.tool, f"{self.prog}: {message}")
        self.exit(2)
