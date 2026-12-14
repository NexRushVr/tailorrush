# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a local paste-ready TailorRush diagnosis prompt."""
from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from fit_help import ANCHORS, ERROR_PREFIX, FOOTER_RE, GUIDE, REPO, _version
from fit_help import accounts_in, error_line, input_key, local_home, measurements, scrub
from . import paths, profiles


def _records(outfit: str):
    keys = {input_key(outfit)}
    if outfit:
        try:
            keys.add(input_key(paths.blender_out_blend(outfit).stem))
        except (OSError, ValueError, profiles.ProfileError):
            pass
    records = []
    for file in (local_home() / "fit-diagnostics").glob("*.json"):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("time"), (float, int)):
                continue
            if not outfit or keys.intersection((data.get("outfit_key"), data.get("source_key"))):
                records.append(data)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return sorted(records, key=lambda data: data.get("time", 0), reverse=True)


def _log_excerpt(log: Path):
    data = log.read_bytes()
    text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig",
                       errors="replace")
    error, reports, version = "", [], ""
    accounts = set(accounts_in(text))
    for line in text.splitlines():
        if line.startswith(ERROR_PREFIX):
            error = line
        elif line.startswith("Blender "):
            version = line.split(" ", 2)[1]
        elif line.startswith(("[AVATAR_PIPELINE] REPORT ", "[AVATAR_PIPELINE] DONE ")):
            try:
                data = json.loads(line.split(" ", 2)[2])
                accounts.update(accounts_in(data))
                reports.append(data)
            except ValueError:
                pass
    return error, reports, version, accounts


def _versions(recorded: dict) -> str:
    blender = recorded.get("blender") or "unavailable"
    unity = "unavailable"
    try:
        profile = profiles.get_active_profile()
        project = profile.unity_base_project
        if project:
            text = (project / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8")
            match = re.search(r"^m_EditorVersion:\s+(\S+)", text, re.MULTILINE)
            if match:
                unity = match[1]
        if blender == "unavailable":
            exe = profiles.resolve_blender_exe(profile)
            if exe:
                info = subprocess.run([str(exe), "--version"], capture_output=True, text=True,
                                      check=False, timeout=10)
                match = re.search(r"^Blender (\S+)", info.stdout, re.MULTILINE)
                if match:
                    blender = match[1]
    except (OSError, ValueError, profiles.ProfileError, subprocess.SubprocessError):
        pass
    python = platform.python_version()
    recorded_python = recorded.get("python")
    if recorded_python and recorded_python != python:
        python += f" (tool runtime {recorded_python})"
    return f"TailorRush {recorded.get('tailorrush') or _version()}, Blender {blender}, Python {python}, Unity {unity}"


def _section(anchor: str) -> str:
    lines = (REPO / GUIDE).read_text(encoding="utf-8").splitlines()
    heading = 0
    for index, line in enumerate(lines):
        match = re.match(r"^(#{1,6})\s+(.+)$", line)
        if not match:
            continue
        if heading and len(match[1]) <= heading:
            return "\n".join(lines[start:index]).strip()
        slug = re.sub(r"[^a-z0-9 -]", "", match[2].lower()).replace(" ", "-")
        if slug == anchor:
            start, heading = index, len(match[1])
    return "\n".join(lines[start:]).strip() if heading else ""


def write_prompt(outfit="", *, log=None, report=None) -> Path:
    # Cached records lack a run ID. Even a matching outfit cannot prove
    # that a supplied log or report belongs to that particular attempt.
    records = _records(outfit) if log is None and report is None else []
    last = next((r for r in records if r.get("error")), {})
    last_error = last.get("error", "")
    anchor = last.get("anchor") or (records[0]["anchor"] if records else "setup")
    numbers = last.get("numbers") or next(
        (r["numbers"] for r in records if r.get("numbers")
         and (not last or (r["outfit_key"], r["tool"]) == (last["outfit_key"], last["tool"]))), [])
    observed = last or (records[0] if records else {})
    accounts = set()
    if log is not None:
        last_error, from_log, version, accounts = _log_excerpt(log)
        if last_error:
            match = FOOTER_RE.search(last_error)
            last_error = error_line("run_blender", last_error.removeprefix(ERROR_PREFIX))
            match = match or FOOTER_RE.search(last_error)
            if match and match[1] in ANCHORS:
                anchor = match[1]
        if version:
            observed = {**observed, "blender": version}
    if report is not None:
        data = json.loads(report.read_text(encoding="utf-8-sig"))
        accounts.update(accounts_in(data))
        numbers = measurements(data, accounts=accounts)
    elif log is not None:
        for data in reversed(from_log):
            numbers = measurements(data, accounts=accounts)
            if numbers:
                break
    if anchor not in ANCHORS:
        anchor = "setup"
    last_error = scrub(last_error, accounts=accounts)
    numbers = [scrub(line, accounts=accounts) for line in numbers]
    bullets = "\n".join(f"- {line}" for line in numbers) or "- No audit measurements recorded. Ask for the relevant report."
    prompt = (
        "Help diagnose a local TailorRush outfit fit. Read AGENTS.md and the matching guide section. "
        "Use the last error and measurements to suggest one check and one reversible change. "
        "Ask for the smallest relevant local report, command output or approved preview if evidence is missing. "
        "Keep the source blend, original garments, body, rig and existing Unity project intact. "
        "Pause before changing bone mappings, weights, coverage or appearance without my approval. "
        "Prepare only local files and leave publishing to me.\n\n"
        f"Tools: {scrub(_versions(observed), accounts=accounts)}\n"
        f"Last error: {last_error or 'No matching error recorded.'}\n"
        f"Guide: {GUIDE}#{anchor}\n\n"
        f"Key audit numbers\n{bullets}\n\n"
        f"Guide section\n{_section(anchor)}\n"
    )
    folder = local_home() / "help-prompts"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="diagnosis-",
                                     suffix=".md", dir=folder, delete=False) as output:
        output.write(prompt)
        return Path(output.name)


def main() -> int:
    parser = argparse.ArgumentParser(prog="run.py help-prompt", description=__doc__)
    parser.add_argument("outfit", nargs="?", default="", help="name passed to run_blender or pipeline")
    parser.add_argument("--log", type=Path, help="read the ERROR and audit sentinels from this log")
    parser.add_argument("--report", type=Path, help="use the numbers in this audit JSON")
    args = parser.parse_args()
    try:
        print(write_prompt(args.outfit, log=args.log, report=args.report))
    except (OSError, ValueError) as exc:
        print(error_line("profiles", exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
