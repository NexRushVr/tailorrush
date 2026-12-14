# SPDX-License-Identifier: GPL-3.0-or-later
"""Append-only JSONL ledger of every outfit run (<home>/uploads.jsonl).

One record per stage transition. Used to count uploads, resume failures and
restore an outfit's blueprint id on rebuilds. The ledger holds personal
blueprint ids - never commit it.

CLI::

    python tools/run.py state append <Outfit> <stage> [--blueprint-id avtr_...] [--note TEXT]
    python tools/run.py state status
    python tools/run.py state reconcile [--write]
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from . import paths

STAGES = (
    "started",
    "prep_done",
    "blender_done",
    "unity_imported",
    "unity_wired",
    "upload_done",
    "failed",
)

BLUEPRINT_ID_RE = re.compile(r"^avtr_[0-9a-f-]+$")


@dataclass
class Record:
    run_id: str
    outfit: str
    stage: str
    ts: str = ""
    # Which base-avatar profile the run belongs to. Two profiles can have an
    # outfit with the same name; blueprint restores are scoped by profile so a
    # rebuild never uploads over another base's avatar.
    profile: str | None = None
    avatar_name: str | None = None
    src_archive: str | None = None
    extracted_to: str | None = None
    blend_out: str | None = None
    fbx_out: str | None = None
    unity_project: str | None = None
    blueprint_id: str | None = None
    upload_ok: bool | None = None
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    duration_s: float | None = None

    def __post_init__(self):
        if not self.ts:
            self.ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_run_id() -> str:
    return uuid.uuid4().hex[:16]


def append(record: Record | dict) -> None:
    if isinstance(record, Record):
        record = asdict(record)
    log = paths.uploads_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _iter_records() -> Iterator[dict]:
    log = paths.uploads_log()
    if not log.is_file():
        return
    with log.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict):
                    yield rec


def _profile_matches(rec: dict, profile: str | None) -> bool:
    return profile is None or rec.get("profile") == profile


def last_for(outfit_name: str, profile: str | None = None) -> dict | None:
    last = None
    for rec in _iter_records():
        if rec.get("outfit") == outfit_name and _profile_matches(rec, profile):
            last = rec
    return last


def last_blueprint_id(outfit_name: str, profile: str | None = None) -> str | None:
    """Return the most recent non-empty blueprint_id seen for this outfit, or
    None if it's never been uploaded. Used to auto-restore the blueprint
    on rebuilds so re-uploads target the existing avatar instead of creating
    a new one each time. Pass ``profile`` to ignore other base avatars'
    records.
    """
    found = None
    for rec in _iter_records():
        if rec.get("outfit") != outfit_name or not _profile_matches(rec, profile):
            continue
        bid = rec.get("blueprint_id")
        if bid:
            found = bid  # keep latest
    return found


def count_uploads() -> int:
    return sum(1 for r in _iter_records() if r.get("upload_ok") is True)


def pending_resumable() -> list[dict]:
    """Return last record per (profile, outfit) whose stage is neither
    upload_done nor failed."""
    by_outfit: dict[tuple, dict] = {}
    for rec in _iter_records():
        outfit = rec.get("outfit")
        if outfit:
            by_outfit[(rec.get("profile"), outfit)] = rec
    return [
        rec for rec in by_outfit.values()
        if rec.get("stage") not in ("upload_done", "failed")
    ]


# ---------------------------------------------------------------------------
# A saved scene can supply a candidate ID. The user confirms any publish in
# SDK Content Manager before recording it in the local ledger.
_BLUEPRINT_RE = re.compile(r"(?m)^[ \t]*blueprintId:[ \t]*(avtr_[0-9a-f-]+)[ \t]*$")


def _scene_blueprints(scene_path: Path) -> set[str]:
    try:
        text = scene_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    return set(_BLUEPRINT_RE.findall(text))


def scan_clone_blueprints(profile=None) -> dict:
    """Scan every per-outfit clone project for its scene blueprintId.

    Projects are discovered under the profile's projects root by matching
    folder names against the profile's naming template.

    Returns {"base_id": ..., "clones": [{outfit, project, blueprint_id, verdict}]}
    Verdicts are "candidate" (one distinct ID outside the base), "no_id",
    "stale_base_id", or "ambiguous" (more than one distinct ID in the clone).
    """
    from . import profiles
    profile = profile or profiles.get_active_profile()
    scene_rel = Path(profile.unity_main_scene)
    base_ids = _scene_blueprints(profile.unity_base_project / scene_rel)
    base_id = next(iter(base_ids)) if len(base_ids) == 1 else None
    root = paths.unity_projects_root(profile)

    clones = []
    if not root.is_dir():
        return {"base_id": base_id, "clones": clones}
    base_norm = str(profile.unity_base_project.resolve()).lower()
    for d in sorted(root.iterdir()):
        if not d.is_dir() or str(d.resolve()).lower() == base_norm:
            continue
        outfit = profile.outfit_from_project_name(d.name)
        if not outfit:
            continue
        scene = d / scene_rel
        if not scene.is_file():
            continue
        ids = _scene_blueprints(scene)
        bid = next(iter(ids)) if len(ids) == 1 else None
        if len(ids) > 1:
            verdict = "ambiguous"
        elif not bid:
            verdict = "no_id"
        elif bid in base_ids:
            verdict = "stale_base_id"
        else:
            verdict = "candidate"
        clones.append({"outfit": outfit, "project": str(d),
                       "blueprint_id": bid, "verdict": verdict})
    return {"base_id": base_id, "clones": clones}


def reconcile(write: bool = False, profile=None,
              confirmed: dict[str, str] | None = None) -> list[dict]:
    """Preview scene-based ledger candidates or record explicitly confirmed outfit/ID pairs."""
    from . import profiles
    if write and not confirmed:
        raise ValueError("confirm at least one outfit and blueprint ID in SDK Content Manager first")
    profile = profile or profiles.get_active_profile()
    candidates = {
        c["outfit"]: c for c in scan_clone_blueprints(profile)["clones"]
        if c["verdict"] == "candidate"
    }
    if write:
        for outfit, blueprint_id in confirmed.items():
            if outfit not in candidates or candidates[outfit]["blueprint_id"] != blueprint_id:
                raise ValueError(f"{outfit}: confirmed ID does not match an unambiguous scene candidate")
        candidates = {outfit: candidates[outfit] for outfit in confirmed}

    result = []
    for outfit, candidate in sorted(candidates.items()):
        if last_blueprint_id(outfit, profile.name) == candidate["blueprint_id"]:
            continue
        if not write:
            result.append(candidate)
            continue
        rec = Record(
            run_id=new_run_id(), outfit=outfit, stage="upload_done", profile=profile.name,
            avatar_name=profile.avatar_name(outfit), unity_project=candidate["project"],
            blueprint_id=candidate["blueprint_id"], upload_ok=True,
            warnings=["confirmed by the user in SDK Content Manager"],
        )
        append(rec)
        result.append(asdict(rec))
    return result


def _blueprint_arg(value: str) -> str:
    import argparse
    if not BLUEPRINT_ID_RE.match(value):
        raise argparse.ArgumentTypeError(f"not a blueprint id (expected avtr_...): {value!r}")
    return value


def _main(argv: list[str] | None = None) -> int:
    import argparse
    from . import profiles
    ap = argparse.ArgumentParser(
        prog="run.py state",
        description="uploads.jsonl ledger tools (append / status / reconcile)")
    sub = ap.add_subparsers(dest="cmd", metavar="{append,status,reconcile}")
    sub.required = True

    ap_append = sub.add_parser("append", help="append one stage record")
    ap_append.add_argument("outfit")
    ap_append.add_argument("stage", choices=STAGES)
    ap_append.add_argument("--blueprint-id", default=None, type=_blueprint_arg)
    ap_append.add_argument("--unity-project", default=None)
    ap_append.add_argument("--profile", default=None,
                           help="profile name (default: the active profile, if any)")
    ap_append.add_argument("--note", action="append", default=[],
                           help="free-text warning line (repeatable)")

    sub.add_parser("status", help="funnel summary: last stage per outfit")

    ap_rec = sub.add_parser("reconcile",
                            help="preview clone scene IDs and record manually confirmed uploads")
    ap_rec.add_argument("--write", action="store_true",
                        help="record only the outfit/ID pairs supplied with --confirm")
    ap_rec.add_argument("--confirm", nargs=2, action="append", metavar=("OUTFIT", "AVATAR_ID"),
                        help="outfit and ID verified in SDK Content Manager (repeatable)")

    args = ap.parse_args(argv)

    if args.cmd == "append":
        profile_name = args.profile or profiles.active_profile_name()
        avatar = None
        if profile_name:
            try:
                avatar = profiles.load_profile(profile_name).avatar_name(args.outfit)
            except (FileNotFoundError, profiles.ProfileError, KeyError, ValueError):
                avatar = None
        rec = Record(run_id=new_run_id(), outfit=args.outfit, stage=args.stage,
                     profile=profile_name, avatar_name=avatar,
                     unity_project=args.unity_project,
                     blueprint_id=args.blueprint_id,
                     upload_ok=True if args.stage == "upload_done" else None,
                     warnings=list(args.note))
        append(rec)
        print(f"appended: {args.outfit} -> {args.stage}")
        return 0

    if args.cmd == "status":
        by_outfit: dict[tuple, dict] = {}
        for rec in _iter_records():
            if rec.get("outfit"):
                by_outfit[(rec.get("profile") or "", rec["outfit"])] = rec
        for (prof, outfit), rec in sorted(by_outfit.items(),
                                          key=lambda kv: kv[1].get("ts") or ""):
            bid = rec.get("blueprint_id") or ""
            print(f"{prof or '-':<16} {outfit:<28} {rec.get('stage', '?'):<14} {bid}")
        print(f"\n{len(by_outfit)} outfits, {count_uploads()} uploads logged ({paths.uploads_log()})")
        return 0

    if args.cmd == "reconcile":
        if bool(args.write) != bool(args.confirm):
            ap_rec.error("--write and --confirm OUTFIT AVATAR_ID must be used together")
        confirmed = dict(args.confirm or [])
        if args.confirm and len(confirmed) != len(args.confirm):
            ap_rec.error("confirm each outfit only once")
        try:
            recs = reconcile(write=args.write, confirmed=confirmed)
        except (FileNotFoundError, ValueError, profiles.ProfileError) as e:
            print(f"ERROR: {e}")
            return 1
        for r in recs:
            print(f"{'RECORDED' if args.write else 'candidate'}: {r['outfit']:<28} {r['blueprint_id']}")
        if not recs:
            print("No new unambiguous scene IDs to record.")
        elif not args.write:
            print("Verify each ID you intend to record in SDK Content Manager, then use "
                  "--write --confirm OUTFIT AVATAR_ID for the verified pair(s).")
        return 0
    return 1


class RunTimer:
    """Context manager that yields a Record builder pre-filled with run_id,
    outfit and profile.

    Usage:
        with RunTimer(outfit, profile="ExampleBase") as t:
            t.record(stage="prep_done", extracted_to=...)
            ...
    """

    def __init__(self, outfit: str, *, profile: str | None = None,
                 avatar_name: str | None = None):
        self.outfit = outfit
        self.profile = profile
        self.avatar_name = avatar_name
        self.run_id = new_run_id()
        self.start = 0.0

    def __enter__(self):
        self.start = time.monotonic()
        return self

    def __exit__(self, *exc):
        return False

    def record(self, *, stage: str, **fields) -> Record:
        fields.setdefault("profile", self.profile)
        fields.setdefault("avatar_name", self.avatar_name)
        rec = Record(
            run_id=self.run_id,
            outfit=self.outfit,
            stage=stage,
            duration_s=round(time.monotonic() - self.start, 2),
            **fields,
        )
        append(rec)
        return rec


if __name__ == "__main__":
    import sys
    sys.exit(_main())
