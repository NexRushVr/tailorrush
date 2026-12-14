# SPDX-License-Identifier: GPL-3.0-or-later
"""Rewrite a .unitypackage without some of its assets, optionally moving others.

A .unitypackage is a gzipped tar of ``<guid>/asset``, ``<guid>/asset.meta`` and
``<guid>/pathname``. Avatar packages sometimes bundle a whole shader install (typically
``Assets/_PoiyomiShaders``). Importing that next to the VPM copy of the same shader collides
on GUIDs, and Unity resolves a GUID collision by writing the incoming file over the asset
that already owns the GUID, inside the VPM package. Stripping the bundled folder before the
import avoids that.

``--relocate`` keeps an asset (and its GUID, so references still resolve) but imports it at
a new path under ``Assets/``. It cannot beat a GUID the project already owns: Unity maps the
incoming asset onto the existing one, wherever that lives.

The output is written with a bare 10-byte gzip header (no FNAME flag), the way Unity's own
exporter writes it. Unity skips a package whose gzip header carries a file name without an
error: the import exits 0 and nothing is imported. Python's ``tarfile`` mode ``"w:gz"`` writes
such a header whenever it knows the file name.

The report also lists the stripped GUIDs that kept assets still reference (materials pointing
at a bundled shader or texture, for example). Those must be provided at the same GUID by the
package you install instead, or the references break.

CLI (from the repo root, PowerShell; ``--dry-run`` writes nothing)::

    python tools/importer/src/strip_unitypackage.py --in "ExampleAvatar.unitypackage" `
        --out "D:/VRChatProjects/ExampleAvatar/VendorPackages/ExampleAvatar (stripped).unitypackage" `
        --exclude-prefix "Assets/_PoiyomiShaders" [--relocate "Assets/old.png=Assets/new.png"] [--json]

The last line is ``[AVATAR_PIPELINE] DONE <json>`` (exit 0) or
``[AVATAR_PIPELINE] ERROR: <message>`` (exit 1).
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import re
import sys
import tarfile
from pathlib import Path

SENTINEL = "[AVATAR_PIPELINE]"

# Text-serialized Unity assets whose YAML can reference other assets by GUID. Binary assets
# (textures, models, audio) are never scanned; their .meta files always are.
YAML_EXTENSIONS = {
    ".mat", ".prefab", ".unity", ".asset", ".controller", ".overridecontroller", ".anim",
    ".mask", ".playable", ".signal", ".physicmaterial", ".physicsmaterial2d", ".lighting",
    ".rendertexture", ".cubemap", ".flare", ".mixer", ".spriteatlas", ".terrainlayer",
    ".guiskin", ".fontsettings", ".brush",
}
GUID_REF_RE = re.compile(rb"guid: ?([0-9a-f]{32})")
YAML_SCAN_LIMIT = 256 * 1024 * 1024  # don't hold anything bigger than this in memory


class StripError(Exception):
    """A problem with the inputs; reported as the ERROR sentinel."""


def _member_parts(name: str) -> list[str]:
    """``./<guid>/pathname`` and ``<guid>/pathname`` both give ``[guid, "pathname"]``."""
    while name.startswith("./"):
        name = name[2:]
    return name.lstrip("/").split("/")


def read_pathnames(src: Path) -> dict[str, str]:
    """GUID -> asset path. A separate pass, because a ``pathname`` member can come after the
    asset it names in the stream."""
    paths: dict[str, str] = {}
    with tarfile.open(src, "r|gz") as tf:
        for m in tf:
            parts = _member_parts(m.name)
            if len(parts) == 2 and parts[1] == "pathname" and m.isfile():
                raw = tf.extractfile(m).read().decode("utf-8", errors="replace")
                lines = raw.splitlines()
                # Some exporters append a second line (for example "00") after the path.
                paths[parts[0]] = lines[0].strip() if lines else ""
    return paths


def normalize_prefix(prefix: str) -> str:
    """Forward slashes, no trailing slash. "Assets/X/" and "Assets/X" mean the same folder."""
    p = prefix.strip().replace("\\", "/").rstrip("/")
    if not p:
        raise StripError("--exclude-prefix must not be empty")
    return p


def is_excluded(path: str, prefixes: list[str]) -> bool:
    """True for the folder itself and everything below it, never for a sibling such as
    ``Assets/_PoiyomiShadersExtra`` when the prefix is ``Assets/_PoiyomiShaders``."""
    return any(path == pre or path.startswith(pre + "/") for pre in prefixes)


def parse_relocations(items: list[str]) -> dict[str, str]:
    """``old=new`` pairs -> {old: new}, with the target checked for safety."""
    out: dict[str, str] = {}
    targets: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise StripError(f"--relocate needs 'old/path=new/path', got {item!r}")
        old, new = (s.strip().replace("\\", "/") for s in item.split("=", 1))
        if not old or not new:
            raise StripError(f"--relocate needs both paths, got {item!r}")
        parts = new.split("/")
        if parts[0] != "Assets" or len(parts) < 2 or any(p in ("", ".", "..") for p in parts):
            raise StripError(f"--relocate target must be a plain path under Assets/, got {new!r}")
        if old in out:
            raise StripError(f"--relocate names {old!r} twice")
        if new in targets:
            raise StripError(f"--relocate sends both {targets[new]!r} and {old!r} to {new!r}")
        out[old] = new
        targets[new] = old
    return out


def plan(paths: dict[str, str], prefixes: list[str], relocate: dict[str, str]):
    """Return (drop, moved): the GUIDs to leave out and GUID -> new path for relocated ones.
    A relocated asset is kept even when it sits inside an excluded folder."""
    missing = sorted(set(relocate) - set(paths.values()))
    if missing:
        raise StripError(f"--relocate source not in package: {missing}")
    moved = {g: relocate[p] for g, p in paths.items() if p in relocate}
    drop = {g for g, p in paths.items() if is_excluded(p, prefixes) and g not in moved}
    staying = {p for g, p in paths.items() if g not in drop and g not in moved}
    clashes = sorted(t for t in moved.values() if t in staying)
    if clashes:
        raise StripError(f"--relocate target already used by another asset in the package: {clashes}")
    return drop, moved


def gzip_flags(path: Path) -> int:
    """The FLG byte of a gzip header (0 = bare header, 0x08 = a file name follows)."""
    with open(path, "rb") as f:
        head = f.read(4)
    if len(head) < 4 or head[:2] != b"\x1f\x8b":
        raise StripError(f"{path} is not gzip data")
    return head[3]


def _scan_refs(data: bytes, owner: str, targets: set[str], refs: dict[str, set[str]]) -> None:
    for g in GUID_REF_RE.findall(data):
        guid = g.decode("ascii")
        if guid in targets:
            refs.setdefault(guid, set()).add(owner)


def _is_yaml(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in YAML_EXTENSIONS


def _same_file(a: Path, b: Path) -> bool:
    if b.exists():
        try:
            return os.path.samefile(a, b)
        except OSError:
            pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def strip(src, dst=None, exclude_prefixes=(), relocate=None, level: int = 6,
          dry_run: bool = False) -> dict:
    """Write ``dst`` = ``src`` minus the excluded assets. Returns the report dict.

    With ``dry_run`` nothing is written; the report still lists what would be dropped and
    which stripped GUIDs the kept assets reference."""
    src = Path(src)
    if not src.is_file():
        raise StripError(f"input not found: {src}")
    if not dry_run:
        if dst is None:
            raise StripError("--out is required unless --dry-run")
        dst = Path(dst)
        if _same_file(src, dst):
            raise StripError("--out must be a different file from --in (the input would be destroyed)")
    if not 0 <= level <= 9:
        raise StripError(f"--level must be 0-9, got {level}")

    prefixes = [normalize_prefix(p) for p in exclude_prefixes]
    reloc = parse_relocations(list(relocate or []))
    paths = read_pathnames(src)
    if not paths:
        raise StripError(f"no assets found in {src}; is it a .unitypackage?")
    drop, moved = plan(paths, prefixes, reloc)

    refs: dict[str, set[str]] = {}
    kept = 0
    if dry_run:
        with tarfile.open(src, "r|gz") as tin:
            for m in tin:
                parts = _member_parts(m.name)
                guid = parts[0]
                if guid in drop or not m.isfile() or len(parts) != 2:
                    continue
                owner = paths.get(guid, guid)
                if parts[1] == "asset.meta" or (parts[1] == "asset" and _is_yaml(owner)
                                                 and m.size <= YAML_SCAN_LIMIT):
                    _scan_refs(tin.extractfile(m).read(), owner, drop, refs)
        kept = len(paths) - len(drop)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".partial")
        try:
            # filename="" is load-bearing: with None, GzipFile takes the name of the open file
            # and writes FLG.FNAME, and Unity then skips the package without an error.
            with open(tmp, "wb") as raw, \
                    gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=level) as gz, \
                    tarfile.open(src, "r|gz") as tin, \
                    tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tout:
                for m in tin:
                    parts = _member_parts(m.name)
                    guid = parts[0]
                    if guid in drop:
                        continue
                    leaf = parts[1] if len(parts) == 2 else ""
                    if leaf == "pathname" and m.isfile():
                        kept += 1
                        if guid in moved:
                            data = (moved[guid] + "\n").encode("utf-8")
                            info = tarfile.TarInfo(m.name)
                            info.size, info.mtime, info.mode = len(data), m.mtime, m.mode
                            tout.addfile(info, io.BytesIO(data))
                            continue
                    owner = paths.get(guid, guid)
                    if m.isfile() and drop and (leaf == "asset.meta" or (
                            leaf == "asset" and _is_yaml(owner) and m.size <= YAML_SCAN_LIMIT)):
                        data = tin.extractfile(m).read()
                        _scan_refs(data, owner, drop, refs)
                        tout.addfile(m, io.BytesIO(data))
                        continue
                    tout.addfile(m, tin.extractfile(m) if m.isfile() else None)
            os.replace(tmp, dst)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    report = {
        "input": str(src),
        "output": None if dry_run else str(dst),
        "dry_run": dry_run,
        "exclude_prefixes": prefixes,
        "assets_in": len(paths),
        "dropped": len(drop),
        "relocated": [{"guid": g, "from": paths[g], "to": t} for g, t in sorted(moved.items())],
        "assets_out": kept,
        "dropped_still_referenced": [
            {"guid": g, "path": paths[g], "referenced_by": sorted(owners)}
            for g, owners in sorted(refs.items(), key=lambda kv: paths[kv[0]])
        ],
    }
    if not dry_run:
        report["gzip_flags"] = gzip_flags(dst)
    return report


def _print_human(r: dict) -> None:
    print(f"assets in source : {r['assets_in']}")
    print(f"dropped          : {r['dropped']}  (prefixes: {', '.join(r['exclude_prefixes']) or 'none'})")
    print(f"relocated        : {len(r['relocated'])}")
    for x in r["relocated"]:
        print(f"    {x['guid']}  {x['from']}  ->  {x['to']}")
    print(f"assets in output : {r['assets_out']}" + ("  (dry run, nothing written)" if r["dry_run"] else ""))
    refs = r["dropped_still_referenced"]
    if refs:
        print(f"stripped GUIDs the kept assets still reference: {len(refs)}"
              " (the installed package must provide each at the same GUID)")
        for x in refs:
            more = len(x["referenced_by"]) - 1
            tail = f" (+{more} more)" if more > 0 else ""
            print(f"    {x['guid']}  {x['path']}  <- {x['referenced_by'][0]}{tail}")
    if not r["dry_run"]:
        print(f"output           : {r['output']}  (gzip flags {r['gzip_flags']})")


def _summary(r: dict) -> dict:
    keys = ("output", "dry_run", "assets_in", "dropped", "assets_out")
    out = {k: r[k] for k in keys}
    out["relocated"] = len(r["relocated"])
    out["dropped_still_referenced"] = len(r["dropped_still_referenced"])
    if "gzip_flags" in r:
        out["gzip_flags"] = r["gzip_flags"]
    return out


def _main(argv: list[str] | None = None) -> int:
    # Vendor paths are often non-ASCII and a legacy console code page must not kill the run.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(
        prog="strip_unitypackage.py",
        description="Rewrite a .unitypackage without a bundled folder (for example Assets/_PoiyomiShaders).")
    ap.add_argument("--in", dest="src", required=True, help="the original .unitypackage (never modified)")
    ap.add_argument("--out", dest="dst", help="the stripped copy to write (required unless --dry-run)")
    ap.add_argument("--exclude-prefix", action="append", default=[], metavar="PATH",
                    help="asset path prefix to drop, the folder entry included; repeatable")
    ap.add_argument("--relocate", action="append", default=[], metavar="OLD=NEW",
                    help="keep the asset and its GUID but import it at NEW (under Assets/); repeatable")
    ap.add_argument("--level", type=int, default=6, help="gzip level for the output, 0-9 (default 6)")
    ap.add_argument("--dry-run", action="store_true",
                    help="report what would be dropped and still referenced; write nothing")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    a = ap.parse_args(argv)
    try:
        report = strip(a.src, a.dst, a.exclude_prefix, a.relocate, a.level, a.dry_run)
    except (StripError, OSError, EOFError, tarfile.TarError) as e:
        print(f"{SENTINEL} ERROR: {e}")
        return 1
    if a.json:
        print(json.dumps(report, indent=2))
    else:
        _print_human(report)
    # ASCII-escaped so a caller decoding stdout with any code page gets exact paths back.
    print(f"{SENTINEL} DONE {json.dumps(_summary(report), ensure_ascii=True)}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
