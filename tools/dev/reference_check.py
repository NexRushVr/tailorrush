# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that skills and docs only reference entry points that exist.

Usage (repo root):
    python tools/dev/reference_check.py

Verifies publishable documentation across the repo, omitting ignored local files:
- every `Tools/Avatar Pipeline/...` menu path matches a [MenuItem] in tools/unity/Editor
  (a prefix of a real menu path also counts, for folder references);
- every `tools/run.py <module>` names an orchestrator module with a CLI;
- every `AvatarPipeline.<...>.<Method>` batch/static reference names a class and method
  that exist in the C# sources;
- every plugin-root skill path or repo-relative `tools/...`/`docs/...`/`examples/...`
  path in backticks exists.

Exit code 0 = all references resolve, 1 = problems (printed).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from name_scan import is_link, iter_entries

REPO = Path(__file__).resolve().parents[2]

_STR = r'"(?:[^"\\]|\\.)*"'
_PIECE = r'(?:' + _STR + r'|[A-Za-z_][\w.]*)'
MENU_ARG_RE = re.compile(r'MenuItem\(\s*(' + _PIECE + r'(?:\s*\+\s*' + _PIECE + r')*)')
CONST_RE = re.compile(r'const\s+string\s+(\w+)\s*=\s*([^;]+);')


def resolve_menu_paths(cs_sources):
    """[MenuItem] paths, resolving `const string` pieces joined with '+'."""
    consts = {}
    for text in cs_sources:
        for name, expr in CONST_RE.findall(text):
            consts[name] = expr.strip()

    def evaluate(expr, depth=0):
        out = []
        for part in re.findall(_PIECE, expr):
            part = part.strip()
            if part.startswith('"') and part.endswith('"'):
                out.append(part[1:-1])
            elif depth < 5:
                name = part.split(".")[-1]
                if name not in consts:
                    return None
                val = evaluate(consts[name], depth + 1)
                if val is None:
                    return None
                out.append(val)
            else:
                return None
        return "".join(out)

    menus = set()
    for text in cs_sources:
        for arg in MENU_ARG_RE.findall(text):
            val = evaluate(arg)
            if val:
                menus.add(val.strip())
    return menus
MENU_REF_RE = re.compile(r"Tools/Avatar Pipeline/[^`\"'\n|]*")
RUNPY_RE = re.compile(r"tools/run\.py\"?\s+([a-z_-]+)")
CS_REF_RE = re.compile(r"\bAvatarPipeline(?:\.[A-Z][A-Za-z]+)+\.([A-Z][A-Za-z]+)\b")
PATH_REF_RE = re.compile(r"(?:\$\{CLAUDE_PLUGIN_ROOT\}/|`)((?:tools|docs|examples|skills)/[A-Za-z0-9_./\\-]+)")


def main() -> int:
    files = [path.relative_to(REPO) for path in iter_entries(REPO)
             if not is_link(path) and path.is_file()]
    available = set(files) | {parent for path in files for parent in path.parents}
    cs_sources = [
        (REPO / path).read_text(encoding="utf-8", errors="replace")
        for path in files
        if path.suffix == ".cs" and path.is_relative_to("tools/unity/Editor")
    ]
    menus = resolve_menu_paths(cs_sources)
    all_cs = "\n".join(cs_sources)

    modules = set()
    for path in files:
        if path.parent != Path("tools/orchestrator") or path.suffix != ".py":
            continue
        text = (REPO / path).read_text(encoding="utf-8", errors="replace")
        if "__main__" in text or "def _main" in text or "def main" in text:
            modules.add(path.stem)

    problems = []
    seen = set()
    docs = [path for path in files if path.suffix == ".md" and
            (len(path.parts) == 1 or path.parts[0] in {"docs", "skills", "tools"})]
    for path in sorted(docs):
        rel = path.as_posix()
        text = (REPO / path).read_text(encoding="utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            for ref in MENU_REF_RE.findall(line):
                ref = ref.strip()
                # drop a trailing ")" that closes surrounding prose, not the label
                while ref.endswith(")") and ref.count("(") < ref.count(")"):
                    ref = ref[:-1].rstrip()
                ref = ref.rstrip(".,;:")
                if ref.endswith("...") and ref not in menus:
                    ref = ref[:-3]
                if ref.rstrip("/") in ("Tools/Avatar Pipeline", ""):
                    continue
                ok = ref in menus or any(m.startswith(ref.rstrip("/")) for m in menus)
                if not ok:
                    problems.append(f"{rel}:{n}: unknown menu path '{ref}'")
            for mod in RUNPY_RE.findall(line):
                if mod.replace("-", "_") not in modules:
                    problems.append(f"{rel}:{n}: tools/run.py module '{mod}' has no CLI")
            for m in re.finditer(r"\bAvatarPipeline(?:\.[A-Za-z]+)+", line):
                parts = m.group(0).split(".")
                if len(parts) < 3:
                    continue
                cls, member = parts[-2], parts[-1]
                if not re.search(r"\bclass\s+" + re.escape(cls) + r"\b", all_cs):
                    # namespace-only reference such as AvatarPipeline.Variants
                    if not re.search(r"\bclass\s+" + re.escape(member) + r"\b", all_cs) and \
                            not re.search(r"namespace\s+" + re.escape(".".join(parts)) + r"\b", all_cs):
                        problems.append(f"{rel}:{n}: unknown C# reference '{m.group(0)}'")
                    continue
                if not re.search(r"\b" + re.escape(member) + r"\s*\(", all_cs) and \
                        not re.search(r"\b(class|const|static)\b[^\n]*\b" + re.escape(member) + r"\b", all_cs):
                    problems.append(f"{rel}:{n}: unknown member '{m.group(0)}'")
            for ref in PATH_REF_RE.findall(line):
                clean = ref.replace("\\", "/").rstrip(".,;:)/")
                if "<" in clean or "*" in clean:
                    continue
                if Path(clean) not in available:
                    key = (rel, clean)
                    if key not in seen:
                        seen.add(key)
                        problems.append(f"{rel}:{n}: path does not exist '{clean}'")

    for p in problems:
        print(p)
    if problems:
        print(f"\nreference_check: {len(problems)} problem(s)")
        return 1
    print(f"reference_check: clean ({len(menus)} menu items, {len(modules)} CLI modules)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
