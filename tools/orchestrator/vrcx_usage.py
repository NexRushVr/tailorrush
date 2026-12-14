# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only avatar usage from VRCX's local database: which avatars are actually worn.

VRCX, a public desktop companion for VRChat, keeps a SQLite file at
``%APPDATA%\\VRCX\\VRCX.sqlite3``. For each signed-in VRChat user it has a table named
``usr<user id without dashes>_avatar_history`` with one row per avatar: ``avatar_id``,
``created_at`` (when it was last switched to) and ``time`` (milliseconds worn).

Use the report to see which avatars you return to. VRCX records only while it runs, so
its history covers the avatar switches and wear time it observed.

The database is opened read-only through a ``mode=ro`` URI (VRCX may be running) and nothing is
written. The report aggregates every account history in this database. It shows numbered
rows and wear time by default. Use --show-ids in your own terminal for IDs and last-worn
dates. Output captured by an AI agent may be sent to its provider.

CLI::

    python tools/run.py vrcx_usage [--db PATH] [--ids FILE] [--top N] [--json] [avtr_... ...]

Without ids it lists every avatar in the history, most worn first. With ids (arguments, or a
file: any ``avtr_...`` tokens in it are used) it reports exactly those, worn ones first.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

ID_RE = re.compile(r"avtr_[0-9a-fA-F-]{36}")
HISTORY_LIKE = "%\\_avatar\\_history"


def default_db() -> Path:
    return Path(os.environ.get("APPDATA", os.path.expanduser("~"))) / "VRCX" / "VRCX.sqlite3"


def read_usage(db: Path) -> dict[str, dict]:
    """``{avatar_id: {"hours": float, "last_worn": str}}`` summed over every user's history table."""
    db = Path(db)
    if not db.is_file():
        raise FileNotFoundError(f"VRCX database not found: {db}")
    uri = "file:" + db.resolve().as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=20)
    try:
        cur = con.cursor()
        tables = [r[0] for r in cur.execute(
            "select name from sqlite_master where type='table' and name like ? escape '\\'", (HISTORY_LIKE,))]
        usage: dict[str, dict] = {}
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            for avatar_id, created, ms in cur.execute(f"select avatar_id, created_at, time from {quoted}"):
                if not avatar_id:
                    continue
                row = usage.setdefault(avatar_id, {"hours": 0.0, "last_worn": ""})
                row["hours"] += (ms or 0) / 3_600_000.0
                if (created or "") > row["last_worn"]:
                    row["last_worn"] = created or ""
        return usage
    finally:
        con.close()


def rank(usage: dict[str, dict], ids: list[str] | None = None) -> list[dict]:
    """Rows sorted most worn first; with ``ids``, exactly those ids (unworn ones get 0 hours)."""
    keys = list(dict.fromkeys(ids)) if ids else list(usage)
    rows = []
    for avatar_id in keys:
        u = usage.get(avatar_id)
        rows.append({"avatar_id": avatar_id,
                     "hours": round(u["hours"], 2) if u else 0.0,
                     "last_worn": (u["last_worn"][:10] if u else ""),
                     "in_history": u is not None})
    rows.sort(key=lambda r: (-r["hours"], r["avatar_id"]))
    return rows


def ids_from_text(text: str) -> list[str]:
    return ID_RE.findall(text or "")


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run.py vrcx_usage", description="Read-only avatar usage from VRCX's database (most worn first).")
    ap.add_argument("ids", nargs="*", help="avatar ids to report (default: every avatar in the history)")
    ap.add_argument("--db", type=Path, default=None, help="VRCX.sqlite3 (default: %%APPDATA%%/VRCX/VRCX.sqlite3)")
    ap.add_argument("--ids", dest="ids_file", type=Path, default=None, help="file with avatar ids (any avtr_ tokens)")
    ap.add_argument("--top", type=int, default=0, help="only the first N rows")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    ap.add_argument("--show-ids", action="store_true",
                    help="include full avatar IDs and last-worn dates (for local use)")
    args = ap.parse_args(argv)

    ids = ids_from_text(" ".join(args.ids))
    if args.ids_file:
        ids += ids_from_text(args.ids_file.read_text(encoding="utf-8", errors="replace"))
    try:
        usage = read_usage(args.db or default_db())
    except (FileNotFoundError, sqlite3.Error) as e:
        print(f"ERROR: {e}")
        return 1
    rows = rank(usage, ids or None)
    if args.top > 0:
        rows = rows[:args.top]
    if not args.show_ids:
        rows = [{"rank": n, "hours": row["hours"], "in_history": row["in_history"]}
                for n, row in enumerate(rows, 1)]
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    worn = sum(1 for r in rows if r["hours"] > 0)
    for r in rows:
        detail = (f"{r['last_worn'] or '-':<10}  {r['avatar_id']}"
                  if args.show_ids else f"#{r['rank']}")
        print(f"{r['hours']:>8.2f} h  {detail}")
    print(f"{worn} of {len(rows)} worn (VRCX records only while it runs)")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
