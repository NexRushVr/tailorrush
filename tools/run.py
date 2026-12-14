# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point for the orchestrator: ``python tools/run.py <module> [args...]``.

Puts ``tools/`` on ``sys.path`` and runs ``orchestrator.<module>`` as
``__main__`` (like ``python -m``), so skills and people never need to ``cd``
or set PYTHONPATH::

    python tools/run.py doctor
    python tools/run.py profiles list
    python tools/run.py pipeline ExampleOutfit.zip --mode clone

Plugin skills call the same entry point by its absolute path.
``python tools/run.py --help`` lists the runnable modules.
"""
from __future__ import annotations

import ast
import runpy
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
PACKAGE = "orchestrator"
PACKAGE_DIR = TOOLS_DIR / PACKAGE


def runnable_modules() -> list[tuple[str, str]]:
    """(module, one-line summary) for every orchestrator module with a CLI.

    Read from source with ``ast`` instead of importing, so one broken module
    can't hide the others from ``--help``.
    """
    out: list[tuple[str, str]] = []
    for py in sorted(PACKAGE_DIR.glob("*.py")):
        if py.name.startswith("_"):
            continue
        try:
            text = py.read_text(encoding="utf-8")
        except OSError:
            continue
        if "__name__ == \"__main__\"" not in text and "__name__ == '__main__'" not in text:
            continue
        try:
            doc = ast.get_docstring(ast.parse(text)) or ""
        except SyntaxError:
            doc = "(does not parse)"
        summary = doc.strip().splitlines()[0] if doc.strip() else ""
        cli_name = "help-prompt" if py.stem == "help_prompt" else py.stem
        out.append((cli_name, summary))
    return out


def _usage() -> str:
    lines = [
        "usage: python tools/run.py <module> [args...]",
        "       python tools/run.py <module> --help",
        "",
        "modules:",
    ]
    mods = runnable_modules()
    width = max((len(m) for m, _ in mods), default=0)
    for name, summary in mods:
        lines.append(f"  {name:<{width}}  {summary}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    # Tool output includes paths and Unity/Blender log lines; never let a
    # legacy console code page kill a run over one unencodable character.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    if not argv or argv[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0

    module = argv[0]
    if module.startswith(PACKAGE + "."):
        module = module[len(PACKAGE) + 1:]
    known = {name for name, _ in runnable_modules()}
    if module not in known:
        print(f"unknown module: {argv[0]}\n", file=sys.stderr)
        print(_usage(), file=sys.stderr)
        return 2

    if str(TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(TOOLS_DIR))
    sys.argv = [f"run.py {module}", *argv[1:]]
    # run_module executes the module as __main__; its own sys.exit(...) sets
    # the process exit code.
    python_module = module.replace("-", "_")
    runpy.run_module(f"{PACKAGE}.{python_module}", run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
