# SPDX-License-Identifier: GPL-3.0-or-later
"""Archive extraction, FBX discovery, outfit-name derivation, and library organization.

Runs locally (no Blender/Unity involvement). Produces an organized outfit
library entry under ``<library>/<OutfitName>/`` (library =
``AVATAR_PIPELINE_LIBRARY``, config ``library.outfits_dir``, or
``~/Documents/AvatarPipeline/outfits``)::

    archive/   <- copy of the original download and selected companions
    extracted/ <- unpacked source files
    exported/  <- post-Blender FBX (filled in later)
    metadata.json <- run record

Returns the FBX path the Blender stage should import. The library holds
purchased files - keep it outside any shared repo.

CLI::

    python tools/run.py prep [archive-or-substring] [--name ExampleOutfit] [--move]
        [--companion <reviewed.unitypackage> ...]
"""
from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from fit_help import HelpArgumentParser, emit_error
from fit_provenance import _digest

from . import config as _config
from . import paths
from . import vendor_lib as _vendor_lib


# Base-variant tokens that vendors append/prepend to FBX filenames to indicate
# which base avatar the outfit was rigged against. None of them is the user's
# own base, so the Blender Elastic Clothing Fit step does cross-body matching.
#
# Sourced from the user-extensible vendor library (<home>/vendors/*.json
# "base_tokens", see orchestrator.vendor_lib). Nothing is bundled.
def _known_base_tokens() -> tuple[str, ...]:
    """Read the union of base tokens across every vendor JSON.

    Lazy so users can add new vendors without restarting the interpreter.
    """
    return tuple(_vendor_lib.get_combined_base_tokens())


def __getattr__(name):  # PEP 562 - `from prep import KNOWN_BASE_TOKENS`
    if name == "KNOWN_BASE_TOKENS":
        return _known_base_tokens()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Companion file extensions that often ship alongside an FBX outfit:
COMPANION_EXTS = {".unitypackage", ".zip", ".7z", ".rar", ".png", ".jpg", ".tga", ".psd"}


@dataclass
class PrepResult:
    outfit_name: str
    src_archive: Path | None        # original location (may have been moved)
    archived_to: Path | None        # new location inside outfit library, or None if FBX-direct
    extracted_to: Path              # extracted/ folder
    fbx_path: Path                  # the FBX inside extracted/ (or copied in)
    candidate_names: list[str]
    companions: list[Path] | None = None   # other files copied into archive/ (unitypackages, texture zips)
    loose_texture_sets: list[dict] = field(default_factory=list)


_TEXTURE = re.compile(
    r"(?:(?P<set>.+?)[_ .-]+)?(?:base[_ -]?colou?r|albedo|normal(?:[_ -]?(?:opengl|directx|gl|dx))?"
    r"|metallic|roughness|mixed[_ -]?ao|ao|emission|opacity|alpha)\.(?:png|tga|jpe?g|tiff?|exr)$", re.I)


def loose_texture_sets(root: Path, *, loose_fbx: Path | None = None) -> list[dict]:
    """Inventory maps for manual assignment. Never search a whole downloads tree."""
    if loose_fbx:
        candidates = [p for p in root.iterdir()
                      if p.stem.casefold().startswith(loose_fbx.stem.casefold() + "_") and p.is_file()]
        for folder in root.iterdir():
            if folder.name.lower() in ("textures", "maps") and folder.is_dir():
                candidates.extend(folder.rglob("*"))
    else:
        candidates = root.rglob("*")
    groups = {}
    for p in sorted(candidates):
        match = _TEXTURE.fullmatch(p.name)
        if match and p.is_file():
            stem = match["set"] or p.parent.name
            # Some exporters repeat the texture-set name on just the opacity map.
            first, _, rest = stem.partition("_")
            if first.casefold() == rest.casefold():
                stem = rest
            key = (p.parent.absolute().as_posix(), stem)
            groups.setdefault(key, []).append(p.name)
    return [{"folder": folder, "name": stem, "files": files} for (folder, stem), files in groups.items()]


# ---------- archive selection ----------

def newest_archive_in_downloads(within_hours: int = 24) -> Path | None:
    downloads = paths.downloads_dir()
    if not downloads.is_dir():
        return None
    cutoff = 0.0
    if within_hours:
        import time
        cutoff = time.time() - within_hours * 3600
    candidates = [
        p for p in downloads.iterdir()
        if p.is_file() and p.suffix.lower() in paths.ARCHIVE_EXTS
        and p.stat().st_mtime >= cutoff
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def resolve_source(arg: str | None) -> Path:
    """Resolve user input to a concrete archive or FBX file.

    Accepts: explicit path, filename substring (matches in Downloads), or None
    (newest archive in last 24h).
    """
    downloads = paths.downloads_dir()
    if arg is None:
        found = newest_archive_in_downloads()
        if found is None:
            raise FileNotFoundError(f"No archive found in {downloads} in the last 24h.")
        return found

    p = Path(arg)
    if p.exists():
        return p

    # Substring match in Downloads
    if downloads.is_dir():
        matches = [
            f for f in downloads.iterdir()
            if f.is_file() and arg.lower() in f.name.lower()
            and f.suffix.lower() in (paths.ARCHIVE_EXTS | paths.FBX_EXTS)
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(
                f"Multiple matches in {downloads} for {arg!r}: "
                + ", ".join(m.name for m in matches)
            )

    raise FileNotFoundError(f"Could not resolve source: {arg}")


# ---------- name derivation ----------

# Boundaries are "not a letter or digit" rather than \b, so versions glued on
# with "_" ("Outfit_v1.2") are stripped too.
_VERSION_RE = re.compile(r"(?<![A-Za-z0-9])[vV]?\d+(\.\d+)+(?![A-Za-z0-9])")
# Two strip patterns for "by <author>". Both are case-sensitive (we run them
# separately) - the lowercase `by` form requires explicit separators on both
# sides; the capital `By` form requires PascalCase-ish boundaries.
# [sep]by[sep] or [sep]by[Capital] - covers " by ", "_by_", "-by-", "_byAuthor", "_By_Author"
_BY_LOWER_RE = re.compile(r"[\s_\-]+[Bb]y(?:[\s_\-]+|(?=[A-Z])).*$")
# PascalCase: lowercase letter then "By" then uppercase - covers "FooByAuthor"
_BY_PASCAL_RE = re.compile(r"(?<=[a-z])By(?=[A-Z]).*$")


def derive_outfit_name(filename: str) -> tuple[str, list[str]]:
    """Return (best_guess, alternative_candidates).

    Strips: leading '!', version numbers, '_by_<author>' suffix, file extension,
    the base tokens listed in the vendor library (``base_tokens``), then
    PascalCase-ifies words.
    """
    stem = Path(filename).stem
    # Some archives have nested suffixes like "1.0.1.7"; strip leading '!'
    cleaned = stem.lstrip("!").strip()

    # Strip "by ..." suffix (lower-case form first, then PascalCase form)
    cleaned = _BY_LOWER_RE.sub("", cleaned)
    cleaned = _BY_PASCAL_RE.sub("", cleaned)
    # Strip known base tokens (longest first so "BASE_A Mesh" beats "BASE_A").
    # Separators count as boundaries so tokens glued on with "_" still match.
    for token in sorted(_known_base_tokens(), key=len, reverse=True):
        cleaned = re.sub(
            rf"(?<![A-Za-z0-9]){re.escape(token)}(?![A-Za-z0-9])", "", cleaned,
            flags=re.IGNORECASE,
        )
    # Strip versions
    cleaned = _VERSION_RE.sub("", cleaned)
    # Collapse separators
    parts = re.split(r"[\s_\-.]+", cleaned)
    parts = [p for p in parts if p and not p.isdigit()]

    # PascalCase
    def _pc(s: str) -> str:
        if not s:
            return ""
        # Preserve interior caps if already PascalCase-ish
        if any(c.isupper() for c in s[1:]):
            return s[0].upper() + s[1:]
        return s[0].upper() + s[1:].lower()

    best = "".join(_pc(p) for p in parts) or "Outfit"

    candidates = [best]
    # Alt: drop common words
    common = {"Outfit", "Set", "Costume", "Clothes", "Clothing", "Avatar"}
    alt = "".join(p for p in (_pc(x) for x in parts) if p not in common)
    if alt and alt != best:
        candidates.append(alt)
    # Alt: just first non-trivial word
    if parts:
        first = _pc(parts[0])
        if first and first not in candidates:
            candidates.append(first)

    return best, candidates


# ---------- extraction ----------

def find_seven_zip() -> Path | None:
    """Locate 7-Zip: config ``tools.seven_zip_exe`` > PATH > Program Files."""
    configured = _config.get_tool_exe("seven_zip_exe")
    if configured:
        p = Path(configured)
        if p.is_file():
            return p
        print(f"[prep] config tools.seven_zip_exe not found: {p}; searching PATH")
    for name in ("7z", "7za"):
        found = shutil.which(name)
        if found:
            return Path(found)
    for var, fallback in (("ProgramFiles", "C:/Program Files"),
                          ("ProgramFiles(x86)", "C:/Program Files (x86)")):
        cand = Path(os.environ.get(var) or fallback) / "7-Zip" / "7z.exe"
        if cand.is_file():
            return cand
    return None


def _extract_zip(src: Path, dst: Path) -> None:
    # zipfile strips absolute paths and ".." components on extraction.
    with zipfile.ZipFile(src) as zf:
        zf.extractall(dst)


def _extract_7z_or_rar(src: Path, dst: Path) -> None:
    """Use 7-Zip if available; falls back to py7zr/rarfile if installed."""
    seven_zip = find_seven_zip()
    if seven_zip:
        result = subprocess.run(
            [str(seven_zip), "x", "-y", f"-o{dst}", str(src)],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"7z failed: {result.stderr}")
        return

    if src.suffix.lower() == ".7z":
        try:
            import py7zr  # type: ignore
        except ImportError as e:
            raise RuntimeError(
                "Need 7-Zip (https://www.7-zip.org/, or set tools.seven_zip_exe in "
                "config.json) or `pip install py7zr` to extract .7z archives"
            ) from e
        with py7zr.SevenZipFile(src) as z:
            z.extractall(path=dst)
        return

    if src.suffix.lower() == ".rar":
        try:
            import rarfile  # type: ignore
        except ImportError as e:
            raise RuntimeError(
                "Need 7-Zip (https://www.7-zip.org/, or set tools.seven_zip_exe in "
                "config.json) or `pip install rarfile` to extract .rar archives"
            ) from e
        with rarfile.RarFile(src) as rf:
            rf.extractall(path=dst)
        return

    raise RuntimeError(f"Don't know how to extract {src.suffix}")


def extract(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    suf = src.suffix.lower()
    if suf == ".zip":
        _extract_zip(src, dst)
    else:
        _extract_7z_or_rar(src, dst)


_COMPANION_ROLES = {"material", "materials", "mat", "mats", "texture", "textures", "maps", "pbr"}
_GENERIC_NAME_WORDS = _COMPANION_ROLES | {
    "outfit", "set", "dress", "skirt", "by", "the", "and", "for", "vrchat", "avatar", "fbx", "zip",
}


def _name_words(stem: str) -> list[str]:
    # Split CamelCase but keep acronyms together and retain product versions.
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", stem)
    return re.findall(r"[^\W_]+", spaced.casefold())


def select_companions(primary_name: str, candidates: list[Path]) -> tuple[list[Path], list[Path]]:
    """Select at most one strong match per file type and report plausible alternatives.

    The entire original stem must match, with only material/texture suffix words
    allowed after a multiword name. An outfit's library label is not evidence.
    """
    identity = _name_words(Path(primary_name).stem)
    distinctive = {word for word in identity if any(c.isalpha() for c in word)} - _GENERIC_NAME_WORDS
    strong: dict[str, list[Path]] = {}
    plausible: list[Path] = []
    for candidate in candidates:
        words = _name_words(candidate.stem)
        if not distinctive.intersection(words):
            continue
        plausible.append(candidate)
        suffix = words[len(identity):]
        if words[:len(identity)] == identity and (
            not suffix or (len(identity) > 1 and set(suffix) <= _COMPANION_ROLES)
        ):
            ext = candidate.suffix.lower()
            kind = "archive" if ext in paths.ARCHIVE_EXTS else ext
            strong.setdefault(kind, []).append(candidate)
    selected = [matches[0] for matches in strong.values() if len(matches) == 1]
    return selected, [p for p in plausible if p not in selected]


def find_companions(primary: Path, outfit_name: str, *, include_packages: bool = True) -> list[Path]:
    """Find loose companion files next to the source and surface uncertain matches."""
    candidates = sorted(p for p in primary.parent.iterdir()
                        if p != primary and p.suffix.lower() in COMPANION_EXTS and p.is_file())
    if not include_packages:
        candidates = [p for p in candidates if p.suffix.lower() != ".unitypackage"]
    selected, skipped = select_companions(primary.name, candidates)
    for candidate in skipped:
        print(f"[prep] skipped uncertain companion: {candidate}")
    if any(p.suffix.lower() == ".unitypackage" for p in skipped):
        print(f"[prep] For {outfit_name}, inspect candidate packages and pass a confirmed path with --companion.")
    return selected


def find_fbx(root: Path) -> Path:
    """Find the most likely outfit FBX inside an extracted folder.

    Heuristics: pick the largest FBX (avoids tiny accessory FBXs); if none,
    raise. Bundles that ship one FBX per base avatar may need an explicit
    choice - pass the FBX path directly in that case.
    """
    candidates = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".fbx"]
    if not candidates:
        raise FileNotFoundError(f"No .fbx found under {root}")
    return max(candidates, key=lambda p: p.stat().st_size)


# ---------- top-level ----------

def read_metadata(outfit_name: str) -> dict:
    """Return an outfit's metadata.json as a dict ({} when missing/unreadable)."""
    meta_path = paths.outfit_metadata_path(outfit_name)
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_metadata(outfit_name: str, **fields) -> Path:
    """Update (merge) metadata.json for an outfit. Returns the path."""
    meta_path = paths.outfit_metadata_path(outfit_name)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_metadata(outfit_name)
    existing.update({k: v for k, v in fields.items() if v is not None})
    existing.setdefault("outfit_name", outfit_name)
    existing.setdefault("created", datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"))
    existing["updated"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    meta_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    return meta_path


def _stringify(obj):
    if isinstance(obj, Path):
        return str(obj).replace("\\", "/")
    return obj


def extract_and_locate_fbx(
    source: str | Path | None,
    outfit_name_override: str | None = None,
    *,
    move_archive: bool = False,
    companion_packages: list[Path] | None = None,
) -> PrepResult:
    """Resolve source -> organize into outfit library -> return FBX path.

    Side effects:
        - Creates `<library>/<OutfitName>/{archive,extracted,exported}/`
        - Copies the selected source and companions into `archive/`
        - Moves the selected source instead if move_archive=True
        - Extracts archive into `extracted/`
        - Writes metadata.json
    """
    src = resolve_source(str(source) if source else None)
    is_fbx = src.suffix.lower() in paths.FBX_EXTS

    guess, candidates = derive_outfit_name(src.name)
    outfit_name = outfit_name_override or guess

    archive_dir = paths.outfit_archive_dir(outfit_name)
    extracted_dir = paths.outfit_extracted_dir(outfit_name)
    source_sha256 = _digest(src)
    if extracted_dir.is_dir() and any(extracted_dir.iterdir()):
        previous = read_metadata(outfit_name)
        archived = archive_dir / Path(previous.get("src_filename") or "").name
        if (not archived.is_file() or _digest(archived) != source_sha256
                or previous.get("source_sha256", source_sha256) != source_sha256):
            raise ValueError(f"Library entry {outfit_name!r} already contains extracted files from "
                             "a different or unverified source. Use a new outfit name or the original archive.")
    explicit: dict[Path, Path] = {}
    for package in companion_packages or []:
        if package.suffix.lower() != ".unitypackage" or not package.is_file():
            raise ValueError(f"--companion requires an existing .unitypackage file: {package}")
        target = archive_dir / package.name
        other = explicit.get(target, target)
        if other.exists() and not filecmp.cmp(package, other, shallow=False):
            raise ValueError(f"Different companion files share the archive name {package.name!r}")
        explicit[target] = package

    paths.outfit_exported_dir(outfit_name).mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    archived_to = archive_dir / src.name
    if archived_to.exists():
        if not filecmp.cmp(src, archived_to, shallow=False):
            raise ValueError(f"The archived copy differs from {src}. Use a new outfit name.")
    else:
        shutil.copy2(src, archived_to)

    companions_src: list[Path] = []
    if is_fbx:
        companions_src = find_companions(src, outfit_name, include_packages=not explicit)
        extracted_dir.mkdir(parents=True, exist_ok=True)
        fbx = extracted_dir / src.name
        if not fbx.exists():
            shutil.copy2(archived_to, fbx)
    else:
        if not extracted_dir.exists() or not any(extracted_dir.iterdir()):
            extract(archived_to, extracted_dir)
        fbx = find_fbx(extracted_dir)

    companion_copies = {archive_dir / c.name: c for c in companions_src}
    companion_copies.update(explicit)
    archived_companions: list[Path] = []
    for target, source_file in companion_copies.items():
        if target.exists() and not filecmp.cmp(source_file, target, shallow=False):
            print(f"[prep] skipped companion with different contents at {target}")
            continue
        if not target.exists():
            shutil.copy2(source_file, target)
        archived_companions.append(target)
        print(f"[prep] selected companion: {target}")
    texture_sets = loose_texture_sets(src.parent if is_fbx else extracted_dir, loose_fbx=src if is_fbx else None)
    for group in texture_sets:
        print(f"[prep] loose texture set {group['name']} in {group['folder']} - {', '.join(group['files'])}")
    write_metadata(
        outfit_name,
        loose_texture_sets=texture_sets,
        src_filename=src.name,
        source_sha256=source_sha256,
        archived_to=_stringify(archived_to),
        extracted_to=_stringify(extracted_dir),
        primary_fbx=_stringify(fbx),
        source_kind="fbx" if is_fbx else "archive",
        companions=[_stringify(p) for p in archived_companions],
        selected_unitypackages=[p.name for p in archived_companions if p.suffix.lower() == ".unitypackage"],
    )
    if move_archive and not src.samefile(archived_to):
        # Recheck the copy before removing the original in case it changed during prep.
        if not filecmp.cmp(src, archived_to, shallow=False):
            raise ValueError(f"The source changed during prep and was kept: {src}")
        src.unlink()
    return PrepResult(
        outfit_name=outfit_name,
        src_archive=src,
        archived_to=archived_to,
        extracted_to=extracted_dir,
        fbx_path=fbx,
        candidate_names=candidates,
        companions=archived_companions,
        loose_texture_sets=texture_sets,
    )


# ---------- CLI ----------

def _main(argv: list[str] | None = None):
    ap = HelpArgumentParser(prog="run.py prep", description="Extract outfit archive and locate FBX.")
    ap.tool = "prep"
    ap.add_argument("source", nargs="?", help="archive path or substring (defaults to newest in Downloads)")
    ap.add_argument("--name", help="override derived outfit name")
    ap.add_argument("--move", action="store_true", help="move the original download after successful prep")
    ap.add_argument("--no-move", action="store_true", help="compatibility flag; copying is the default")
    ap.add_argument("--companion", action="append", type=Path, metavar="PACKAGE",
                    help="copy a confirmed .unitypackage in place of automatic package selection (repeatable)")
    args = ap.parse_args(argv)

    try:
        result = extract_and_locate_fbx(args.source, args.name, move_archive=args.move,
                                        companion_packages=args.companion)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        emit_error("prep", exc, outfit=args.name or "")
        return 1
    print(f"outfit_name:     {result.outfit_name}")
    print(f"name candidates: {result.candidate_names}")
    print(f"src_archive:     {result.src_archive}")
    print(f"archived_to:     {result.archived_to}")
    print(f"extracted_to:    {result.extracted_to}")
    print(f"fbx_path:        {result.fbx_path}")


if __name__ == "__main__":
    raise SystemExit(_main())
