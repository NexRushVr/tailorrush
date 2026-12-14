# SPDX-License-Identifier: GPL-3.0-or-later
r"""Fail if personal names, product names, machine paths or account IDs leak into the repo.

Usage (repo root):
    python tools/dev/name_scan.py            # scan the whole repo
    python tools/dev/name_scan.py docs tools # scan specific paths

Exit code 0 = clean, 1 = findings (reported as path:line: label),
2 = a scan could not run (for example, an invalid or missing explicit local term list).

Two sets of patterns:

- Generic patterns, kept here because they reveal nothing about anyone: Windows user paths
  (``X:\Users\<name>\``; placeholders such as ``<you>``, ``%USERNAME%`` or ``$env`` pass),
  Claude scratchpad paths, VRChat IDs (all-zero placeholders pass), and common credentials.
  The scan checks names as well as file contents.
- Your own terms, kept OUTSIDE the repo so the list itself never gets published: your handle,
  your real name, your avatar names, the products and creators you bought from, your own tool
  paths. They live in ``name_scan_terms.txt`` in the pipeline home (``$AVATAR_PIPELINE_HOME``,
  else ``~/.avatar-pipeline``); set ``AVATAR_PIPELINE_NAME_SCAN_TERMS=<path>`` to use another
  file. Without that file only the generic patterns run (CI does exactly that), and the scan
  says so.

Term list format: one regex per line, matched case-insensitively. Blank lines and lines that
start with ``#`` are ignored, and surrounding whitespace is stripped. ``label | regex`` (space,
bar, space) names the finding; write alternation inside a regex without spaces around the bar.
Wrap a term in ``(?-i:...)`` when it must match case exactly. A line that does not compile, or
that would match empty text (and so flag every line), stops the scan with exit code 2.

Patterns are intentionally blunt. If a generic technical word trips one, rephrase the text
rather than weakening the pattern. Exact strings that are allowed on purpose (the repo's own
GitHub slug, for example) live in ALLOWED_SUBSTRINGS.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

HOME_ENV = "AVATAR_PIPELINE_HOME"
TERMS_ENV = "AVATAR_PIPELINE_NAME_SCAN_TERMS"
DEFAULT_HOME_NAME = ".avatar-pipeline"
TERMS_FILE = "name_scan_terms.txt"
LOCAL_LABEL = "local term"

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", ".pytest_cache", "scratch"}

# Exact substrings removed from a line before matching.
ALLOWED_SUBSTRINGS = [
    "NexRushVr/tailorrush",
    '"name": "NexRush"',
    "TailorRush is by NexRush.",
    "Copyright (C) 2026 NexRush",
]

GENERIC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("windows user path", re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!<|%|\$|\{|you\b|YOU\b|name\b)", re.I)),
    ("claude scratchpad path", re.compile(r"AppData[\\/]+Local[\\/]+Temp[\\/]+claude", re.I)),
    ("avatar blueprint id", re.compile(r"avtr_(?!0{8}-0{4}-0{4}-0{4}-0{12})[0-9a-f]{8}", re.I)),
    ("world id", re.compile(r"wrld_(?!0{8})[0-9a-f]{8}", re.I)),
    ("user id", re.compile(r"usr_(?!0{8})[0-9a-f]{8}", re.I)),
    ("VRChat file id", re.compile(r"\bfile_(?!0{8})[0-9a-f]{8}", re.I)),
]

SECRET_PATTERNS = [
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("API key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}")),
    ("Google API key", re.compile(r"\bAIza[A-Za-z0-9_-]{35}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private key header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("webhook URL", re.compile(
        r"https://(?:(?:canary\.|ptb\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9_-]+"
        r"|hooks\.slack(?:-gov)?\.com/services/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+)",
        re.I,
    )),
    ("VRChat auth cookie", re.compile(r"\bauthcookie_[A-Za-z0-9_-]{12,}", re.I)),
    ("VRChat two-factor cookie", re.compile(r"""\btwoFactorAuth["']?\s*[:=]\s*["']?[A-Za-z0-9_-]{12,}""", re.I)),
    ("credential assignment", re.compile(
        r"""\b(?-i:(?:[A-Z0-9]+_)*(?:PASSWORD|PASSWD|SECRET|API_KEY|TOKEN))"""
        r"""(?:["']?\s*:\s*["']|["']?\s*=\s*["']?)"""
        r"""(?!(?:placeholder|example|dummy|redacted|changeme|your[-_]\w+|none|null|false|true)\b)"""
        r"""[A-Za-z0-9_/@.+!-][A-Za-z0-9_/@.+!=%$&*-]{5,}""", re.I,
    )),
    ("signed URL", re.compile(
        r"[?&](?:X-Amz-Signature|X-Goog-Signature|sig)=[A-Za-z0-9_%+/-]{16,}", re.I,
    )),
]
GENERIC_PATTERNS += SECRET_PATTERNS


class TermListError(Exception):
    """The local term list can't be used; ``problems`` holds one message per bad line."""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


def terms_path() -> Path:
    """Where the local term list lives (it may not exist)."""
    override = os.environ.get(TERMS_ENV, "").strip()
    if override:
        return Path(os.path.abspath(os.path.expanduser(override)))
    home = os.environ.get(HOME_ENV, "").strip()
    base = Path(os.path.abspath(os.path.expanduser(home))) if home else Path.home() / DEFAULT_HOME_NAME
    return base / TERMS_FILE


def parse_terms(text: str, source: str = TERMS_FILE) -> list[tuple[str, re.Pattern[str]]]:
    """Compile a term list (see the module docstring). Raises TermListError on any bad line."""
    patterns: list[tuple[str, re.Pattern[str]]] = []
    problems: list[str] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        label, rx = LOCAL_LABEL, line
        if " | " in line:
            head, rx = line.split(" | ", 1)
            label, rx = head.strip() or LOCAL_LABEL, rx.strip()
        if not rx:
            problems.append(f"{source}:{n}: empty regex")
            continue
        try:
            pat = re.compile(rx, re.I)
        except re.error as e:
            problems.append(f"{source}:{n}: invalid regex {rx!r}: {e}")
            continue
        if pat.search("") is not None:
            problems.append(f"{source}:{n}: regex {rx!r} matches empty text, so it would flag every line")
            continue
        patterns.append((label, pat))
    if problems:
        raise TermListError(problems)
    return patterns


def load_local_terms(path: Path | None = None) -> tuple[list[tuple[str, re.Pattern[str]]], Path | None]:
    """(patterns, file used). No file at the default location = ([], None).

    A file named by AVATAR_PIPELINE_NAME_SCAN_TERMS must exist: a typo there would otherwise
    turn the personal checks off without a word.
    """
    explicit = path is not None or bool(os.environ.get(TERMS_ENV, "").strip())
    path = Path(path) if path is not None else terms_path()
    if not path.is_file():
        if explicit:
            raise TermListError([f"{path}: term list not found ({TERMS_ENV} names it)"])
        return [], None
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise TermListError([f"{path}: cannot read the term list: {e}"]) from e
    return parse_terms(text, str(path)), path


def active_patterns() -> tuple[list[tuple[str, re.Pattern[str]]], Path | None]:
    """Generic patterns plus the local term list (if any), and the list's path (or None)."""
    local, used = load_local_terms()
    return GENERIC_PATTERNS + local, used


def describe_terms(used: Path | None, count: int) -> str:
    """One line for reports: which patterns ran."""
    if used is None:
        return (f"no local term list at {terms_path()}; checked generic patterns only "
                f"(put your own names there, see tools/dev/name_scan.py)")
    return f"generic patterns + {count} local term(s) from {used}"


def is_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def is_python_cache(name: str) -> bool:
    folded = name.casefold()
    return folded == "__pycache__" or folded.endswith((".pyc", ".pyo"))


def iter_entries(root: Path):
    """Use Git's publishable paths at the repo root, or walk a standalone export."""
    if root == REPO and (root / ".git").exists():
        result = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root, stdout=subprocess.PIPE, check=True,
        )
        seen = set()
        for name in filter(None, result.stdout.decode("utf-8").split("\0")):
            relative = Path(name)
            for part in (*reversed(relative.parents), relative):
                if part == Path("."):
                    continue
                path = root / part
                try:
                    linked = is_link(path)
                except FileNotFoundError:
                    break
                if path not in seen:
                    seen.add(path)
                    yield path
                if linked:
                    break
        return

    if is_link(root):
        return
    if is_python_cache(root.name) or not root.is_dir():
        yield root
        return
    for path in sorted(root.iterdir()):
        if path.name not in SKIP_DIRS and not re.search(r"\.bak-\d{8}$", path.name):
            yield path
            if not is_python_cache(path.name) and not is_link(path) and path.is_dir():
                yield from iter_entries(path)


def scan_text(text: str, patterns: list[tuple[str, re.Pattern[str]]] | None = None):
    """Yield (line_number, label) for each pattern found on each line.

    patterns None = active_patterns() (generic + local list; raises TermListError).
    """
    if patterns is None:
        patterns = active_patterns()[0]
    for n, line in enumerate(text.splitlines(), 1):
        probe = line
        for allowed in ALLOWED_SUBSTRINGS:
            probe = probe.replace(allowed, "")
        for label, pat in patterns:
            if pat.search(probe):
                yield n, label


def scan(paths: list[Path], patterns: list[tuple[str, re.Pattern[str]]] | None = None) -> int:
    if patterns is None:
        patterns = active_patterns()[0]
    findings = 0
    seen = set()
    redacted_dirs = set()
    for root in paths:
        for path in iter_entries(root):
            if path in seen:
                continue
            seen.add(path)
            if any(parent in redacted_dirs for parent in path.parents):
                continue
            if is_python_cache(path.name):
                print("name_scan: [redacted path]: Python cache or bytecode in release files")
                findings += 1
                continue
            name_findings = list(scan_text(path.name, patterns))
            if name_findings:
                redacted_dirs.add(path)
                for _, label in name_findings:
                    print(f"name_scan: [redacted path]: name: {label}")
                    findings += 1
                continue
            if is_link(path) or not path.is_file():
                continue
            # Include extensionless and hidden text sources. Binary assets are
            # independently blocked by the staged-file guard.
            data = path.read_bytes()
            if b"\0" in data:
                continue
            text = data.decode("utf-8-sig", errors="replace")
            rel = path.relative_to(REPO) if path.is_relative_to(REPO) else path
            for n, label in scan_text(text, patterns):
                print(f"{rel}:{n}: {label}")
                findings += 1
    return findings


def main(argv: list[str]) -> int:
    # A finding can quote non-ASCII text; a cp1252 console must not crash the scan mid-report.
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    try:
        patterns, used = active_patterns()
    except TermListError as e:
        for p in e.problems:
            print(f"name_scan: {p}")
        print("name_scan: fix the local term list (one regex per line, see tools/dev/name_scan.py)")
        return 2
    summary = describe_terms(used, len(patterns) - len(GENERIC_PATTERNS))
    if used is None:
        print(f"name_scan: {summary}")
    roots = [Path(a).resolve() for a in argv] if argv else [REPO]
    try:
        count = scan(roots, patterns)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"name_scan: {e}", file=sys.stderr)
        return 2
    if count:
        print(f"\nname_scan: {count} finding(s)")
        return 1
    print("name_scan: clean" if used is None else f"name_scan: clean ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
