# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-output proof that the latest automatic fit produced a verified FBX."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import uuid
from pathlib import Path


def fresh_outputs(inputs, outputs):
    """Reject aliases, nested output files and existing destinations before any writes."""
    blocked = [Path(p).resolve() for p in inputs if p]
    for raw in outputs:
        if not raw:
            continue
        if os.name == "nt" and ":" in os.path.splitdrive(str(raw))[1]:
            raise ValueError("output cannot name an alternate file stream")
        path = Path(raw).resolve()
        for other in blocked:
            if (path == other or other in path.parents or path in other.parents
                    or (path.exists() and other.exists() and path.samefile(other))):
                raise ValueError(f"output {raw} overlaps an input or another output, choose a fresh path")
        if os.path.lexists(raw):
            raise ValueError(f"output already exists: {raw}. Use a fresh checkpoint name.")
        blocked.append(path)


def promote(candidate, dest):
    """Atomic, same-volume, no-clobber publication of a verified candidate."""
    if os.name == "nt":
        os.rename(candidate, dest)  # Windows refuses an existing destination
    else:
        os.link(candidate, dest)
        os.unlink(candidate)


def _marker(fbx: Path) -> Path:
    return fbx.with_suffix(fbx.suffix + ".fit-run.json")


def _write(fbx: Path, data: dict) -> None:
    target = _marker(fbx)
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temp, target)


def _digest(fbx: Path) -> str:
    digest = hashlib.sha256()
    with fbx.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextlib.contextmanager
def fit_attempt(fbx: Path, *, source=None, profile=None, launcher=False):
    """Hold a per-output OS lock so a crashed runner cannot leave a live lock."""
    # Resolve the directory (including junctions), never follow the final FBX link.
    fbx = fbx.parent.resolve() / fbx.name
    fbx.parent.mkdir(parents=True, exist_ok=True)
    lock = fbx.with_suffix(fbx.suffix + ".fit-run.lock")
    for path in (_marker(fbx), lock):
        if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
            raise ValueError("unsafe fit marker or lock alias")
        for asset in (source, profile.blender_base_blend if profile else None):
            if asset and path == Path(asset).resolve():
                raise ValueError("fit marker or lock overlaps an input")
    with lock.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            lock_file = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            lock_file = lambda: fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            lock_file()
        except OSError as exc:
            raise RuntimeError("another automatic fit is already using this FBX output") from exc
        token = uuid.uuid4().hex
        _write(fbx, {"status": "running", "token": token})
        try:
            inputs = _inputs(source, profile) if profile else {}
            attempt = {"token": token, "verified": not launcher}
            yield attempt
            if not attempt["verified"]:
                _write(fbx, {"status": "failed"})
                return
            if profile and inputs != _inputs(source, profile):
                raise ValueError("automatic fit inputs changed during the run")
            _write(fbx, {"status": "verified", "sha256": _digest(fbx), **inputs})
        except BaseException:
            _write(fbx, {"status": "failed"})
            raise


def _inputs(source, profile):
    def fingerprint(path):
        return hashlib.sha256((str(Path(path).resolve()) + _digest(Path(path))).encode()).hexdigest()
    settings = json.dumps(profile.to_dict(), sort_keys=True)
    return {"source": _digest(Path(source)), "base": fingerprint(profile.blender_base_blend),
            "profile": hashlib.sha256(settings.encode()).hexdigest()}


def export_origin(fbx, automatic):
    """Classify once at preparation. A moved profile cannot erase a fit marker."""
    marker = _marker(fbx)
    if fbx.resolve() != automatic.resolve() and not os.path.lexists(marker):
        return "staged", ""
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("status") == "verified":
            return "automatic", data.get("source", "")
    except (ValueError, OSError):
        pass
    return "automatic", ""


def launched_attempt(fbx, token):
    if json.loads(_marker(fbx).read_text(encoding="utf-8")) != {"status": "running", "token": token}:
        raise ValueError("automatic fit no longer matches its launcher")
    return contextlib.nullcontext()


def reuse_problem(fbx: Path, *, source=None, profile=None) -> str | None:
    """Reject an absent, stale, modified or unverified automatic export."""
    try:
        mark = json.loads(_marker(fbx).read_text(encoding="utf-8"))
        inputs = _inputs(source, profile) if profile else {}
        if (not fbx.is_symlink() and not _marker(fbx).is_symlink() and isinstance(mark, dict)
                and mark.get("status") == "verified" and mark.get("sha256") == _digest(fbx)
                and all(mark.get(k) == v for k, v in inputs.items())):
            return None
    except (ValueError, OSError):
        pass
    return (
        f"--skip-blender cannot reuse {fbx}: the latest automatic fit has no matching verified FBX. "
        "Rerun the fit, or verify a reviewed staged export and pass it explicitly to unity_runner."
    )
