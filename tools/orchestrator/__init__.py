# SPDX-License-Identifier: GPL-3.0-or-later
"""Avatar pipeline orchestrator (stdlib-only Python).

Run any module through the repo entry point so ``tools/`` is on ``sys.path``::

    python tools/run.py <module> [args...]

Importing a module never writes to disk; user data under the pipeline home
(``AVATAR_PIPELINE_HOME`` or ``~/.avatar-pipeline``) is created lazily on the
first read or write that needs it.
"""
from pathlib import Path as _Path


def run_py_command() -> str:
    """The command prefix for hints printed to the user: the absolute
    ``tools/run.py`` of this copy, so it works from a clone and from the
    installed plugin folder alike."""
    return f'python "{(_Path(__file__).resolve().parent.parent / "run.py").as_posix()}"'
