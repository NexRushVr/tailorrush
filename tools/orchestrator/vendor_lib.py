# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-user vendor library.

Vendor-specific knowledge - base-variant filename tokens, material-naming
conventions, rigid-prop / loose / tight keyword sets - lives in
user-extensible JSON files instead of code::

    <home>/vendors/<Vendor>.json      # home = AVATAR_PIPELINE_HOME or ~/.avatar-pipeline

Pipeline code calls into this module instead of carrying constants. The
input filename is regex-matched against each vendor's ``match_patterns``;
on match, that vendor's keywords are used. When no vendor matches (or when
the caller doesn't know which vendor produced an outfit), use
:func:`get_combined_keywords` to fall back to the union of all vendor sets.

On the first read, :func:`_ensure_storage` creates the directory and seeds
``_defaults.json`` - a synthetic catch-all holding only generic knowledge:
the rigid/loose/tight mesh keyword sets the Blender stage uses to classify
meshes, and an empty ``base_tokens`` list. Nothing vendor-specific is ever
seeded; ``examples/vendors/VendorA.json`` in the repo shows the format.

Clothing vendors usually ship one FBX per supported base avatar and put a
token for that base in the filename. List those tokens under
``base_tokens`` (in ``_defaults.json`` or a vendor file) so prep strips
them when deriving a clean outfit name.

JSON shape (all fields optional; missing keys -> empty defaults)::

    {
      "name": "VendorA",
      "match_patterns": ["vendora", "vendor_a"],
      "base_tokens": ["BASE_A", "BASE_B"],
      "rigid_keywords": ["heel", "boot"],
      "loose_keywords": ["cape", "cloak"],
      "tight_keywords": ["bodysuit", "leotard"],
      "material_naming": "Dress {variant}.mat",
      "notes": "..."
    }

``base_variants`` is accepted as an alias of ``base_tokens`` when reading.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import config as _config


# ----------------------------------------------------------------------
# Storage layout (resolved at call time)
# ----------------------------------------------------------------------

DEFAULTS_NAME = "_defaults"


def vendors_dir() -> Path:
    return _config.home_dir() / "vendors"


# ----------------------------------------------------------------------
# Vendor dataclass
# ----------------------------------------------------------------------

@dataclass
class Vendor:
    name: str = ""
    match_patterns: list[str] = field(default_factory=list)
    base_tokens: list[str] = field(default_factory=list)
    rigid_keywords: list[str] = field(default_factory=list)
    loose_keywords: list[str] = field(default_factory=list)
    tight_keywords: list[str] = field(default_factory=list)
    material_naming: str = ""
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Vendor":
        """Construct from a JSON-decoded dict; missing keys -> defaults."""
        tokens = data.get("base_tokens")
        if tokens is None:
            tokens = data.get("base_variants")
        return cls(
            name=str(data.get("name", "") or ""),
            match_patterns=[str(x) for x in (data.get("match_patterns") or [])],
            base_tokens=[str(x) for x in (tokens or [])],
            rigid_keywords=[str(x) for x in (data.get("rigid_keywords") or [])],
            loose_keywords=[str(x) for x in (data.get("loose_keywords") or [])],
            tight_keywords=[str(x) for x in (data.get("tight_keywords") or [])],
            material_naming=str(data.get("material_naming", "") or ""),
            notes=str(data.get("notes", "") or ""),
        )

    def to_dict(self) -> dict:
        return asdict(self)


# ----------------------------------------------------------------------
# Bundled defaults - generic mesh-classification knowledge only.
# ----------------------------------------------------------------------

# Rigid props that shouldn't be elastic-fit to the body (they're not
# body-conforming garments). They still get aligned + parented + weight-
# transferred - just no efit.fit. The Blender stage matches them as WHOLE
# WORDS so substrings inside other words don't trigger. The same lists are
# the Blender scripts' fallback when no vendors dir exists.
_DEFAULT_RIGID = [
    "heel", "heels", "boot", "boots", "shoe", "shoes", "sandal", "sandals",
    "glass", "glasses", "goggle", "goggles", "mask", "visor",
    "earring", "earrings", "bracelet", "watch",
    "crown", "tiara", "hat", "cap", "horn", "horns",
    "wing", "wings", "halo",
]

# Fully-detached flowing garments: fit with the "loose" style so they are
# not shrink-wrapped onto the body.
_DEFAULT_LOOSE = [
    "cape", "cloak", "robe", "kimono",
    "ballgown", "ball gown", "gown",
    "petticoat", "tutu",
    "wings",
]

# Skin-tight garments: fit with the "tight" style.
_DEFAULT_TIGHT = [
    "bodysuit", "catsuit", "leggings", "pantyhose", "tights", "stockings",
    "skintight", "skin tight", "compression", "swimsuit", "bikini",
    "leotard", "spandex", "latex",
]


def _bundled_defaults_vendor() -> Vendor:
    return Vendor(
        name=DEFAULTS_NAME,
        match_patterns=[],
        base_tokens=[],
        rigid_keywords=list(_DEFAULT_RIGID),
        loose_keywords=list(_DEFAULT_LOOSE),
        tight_keywords=list(_DEFAULT_TIGHT),
        material_naming="",
        notes=(
            "Bundled fallback, always loaded. Supplies the generic rigid/loose/"
            "tight mesh keyword sets used when an outfit's vendor isn't "
            "recognized. Add the filename tokens your vendors use for base "
            "avatars (one FBX per base) to base_tokens so prep strips them "
            "from derived outfit names. Vendor-specific rules go in their own "
            "<Vendor>.json next to this file."
        ),
    )


# ----------------------------------------------------------------------
# Storage I/O
# ----------------------------------------------------------------------

def _ensure_storage() -> Path:
    """Create the vendors dir and seed ``_defaults.json`` if it is missing.

    Runs on the first read, never on import. Only ``_defaults.json`` is ever
    written, and never over an existing file (the user's edits win). It is
    re-seeded when absent even if other vendor files exist, because the
    Blender stage reads keyword sets from whatever JSON is present - a lone
    user vendor file without keywords would otherwise switch off rigid-prop
    detection.
    """
    d = vendors_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{DEFAULTS_NAME}.json"
    if not path.exists():
        path.write_text(
            json.dumps(_bundled_defaults_vendor().to_dict(), indent=2) + "\n",
            encoding="utf-8",
        )
    return d


def _warn_vendor_permissions(exc: OSError) -> None:
    print(f"[vendor_lib] cannot create {vendors_dir()} ({exc}); using bundled defaults. "
          "Check the account's folder permissions and sandbox access, or set "
          "AVATAR_PIPELINE_HOME to a writable folder. AVATAR_PIPELINE_LIBRARY "
          "controls where prep stores outfit files.")


def ensure_defaults_file() -> Path | None:
    """Seed ``<home>/vendors/_defaults.json`` if missing; never raises.

    Called before every Blender launch: the Blender scripts read keyword sets
    straight from ``<home>/vendors/*.json`` and use their built-in lists only
    when that folder holds no JSON at all, so a user vendor file sitting there
    alone would otherwise leave rigid-prop detection with no keywords.
    Returns the vendors dir, or None when it can't be written.
    """
    try:
        return _ensure_storage()
    except OSError as e:
        _warn_vendor_permissions(e)
        return None


def load_all() -> dict[str, Vendor]:
    """Read every ``*.json`` file under the vendors dir. Returns ``{name: Vendor}``.

    Files that fail to parse are skipped (logged). The ``_defaults`` entry is
    always present: from disk when readable, else the bundled copy.
    """
    try:
        d = _ensure_storage()
    except OSError as e:
        _warn_vendor_permissions(e)
        return {DEFAULTS_NAME: _bundled_defaults_vendor()}
    out: dict[str, Vendor] = {}
    for path in sorted(d.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"[vendor_lib] skipping {path.name}: {e}")
            continue
        if not isinstance(data, dict):
            print(f"[vendor_lib] skipping {path.name}: top-level is not an object")
            continue
        vendor = Vendor.from_dict(data)
        if not vendor.name:
            # Fall back to the file stem if the JSON didn't supply a name
            vendor.name = path.stem
        out[vendor.name] = vendor
    out.setdefault(DEFAULTS_NAME, _bundled_defaults_vendor())
    return out


# ----------------------------------------------------------------------
# Lookup
# ----------------------------------------------------------------------

def match(filename: str) -> Vendor | None:
    """Return the first vendor whose ``match_patterns`` matches ``filename``.

    Patterns are interpreted as case-insensitive regular expressions and
    searched (not fullmatch) against ``filename``. The synthetic
    ``_defaults`` vendor is never returned as a match.
    """
    if not filename:
        return None
    for name, vendor in load_all().items():
        if name == DEFAULTS_NAME:
            continue
        for pat in vendor.match_patterns:
            if not pat:
                continue
            try:
                if re.search(pat, filename, re.IGNORECASE):
                    return vendor
            except re.error:
                # Fall back to a literal substring search if the pattern
                # isn't a valid regex (lets users write plain tokens).
                if pat.lower() in filename.lower():
                    return vendor
    return None


def get_combined_keywords() -> dict[str, list[str]]:
    """Return rigid/loose/tight keyword sets aggregated across every vendor.

    Used by the pipeline when the vendor isn't known (e.g. because we're
    classifying an in-scene mesh that wasn't tagged with its source FBX).
    The ``_defaults`` vendor contributes the generic sets.
    """
    rigid: list[str] = []
    loose: list[str] = []
    tight: list[str] = []
    seen_rigid: set[str] = set()
    seen_loose: set[str] = set()
    seen_tight: set[str] = set()
    for vendor in load_all().values():
        for kw in vendor.rigid_keywords:
            kl = kw.lower()
            if kl not in seen_rigid:
                seen_rigid.add(kl)
                rigid.append(kw)
        for kw in vendor.loose_keywords:
            kl = kw.lower()
            if kl not in seen_loose:
                seen_loose.add(kl)
                loose.append(kw)
        for kw in vendor.tight_keywords:
            kl = kw.lower()
            if kl not in seen_tight:
                seen_tight.add(kl)
                tight.append(kw)
    return {"rigid": rigid, "loose": loose, "tight": tight}


def get_combined_base_tokens() -> list[str]:
    """Return the union of every vendor's ``base_tokens`` (``_defaults.json``
    included), used by ``prep.derive_outfit_name``."""
    out: list[str] = []
    seen: set[str] = set()
    for vendor in load_all().values():
        for tok in vendor.base_tokens:
            if tok and tok not in seen:
                seen.add(tok)
                out.append(tok)
    return out


# ----------------------------------------------------------------------
# CLI: `python tools/run.py vendor_lib list|match <filename>`
# ----------------------------------------------------------------------

def _cli_list() -> int:
    vendors = load_all()
    print(f"vendors dir: {vendors_dir()}")
    for name, v in vendors.items():
        patterns = ", ".join(v.match_patterns) if v.match_patterns else "-"
        tokens = ", ".join(v.base_tokens) if v.base_tokens else "-"
        print(f"  {name}: patterns=[{patterns}]  base_tokens=[{tokens}]")
        if v.material_naming:
            print(f"    material_naming: {v.material_naming}")
        if v.notes:
            print(f"    notes: {v.notes}")
    return 0


def _cli_match(filename: str) -> int:
    v = match(filename)
    if v is None:
        print(f"no vendor matched {filename!r}")
        return 1
    print(f"matched vendor: {v.name}")
    print(json.dumps(v.to_dict(), indent=2))
    return 0


def _main(argv: list[str] | None = None) -> int:
    import sys
    args = list(argv if argv is not None else sys.argv[1:])
    if not args or args[0] in {"-h", "--help", "help"}:
        print("usage: python tools/run.py vendor_lib list")
        print("       python tools/run.py vendor_lib match <filename>")
        return 0
    cmd = args[0]
    if cmd == "list":
        return _cli_list()
    if cmd == "match":
        if len(args) < 2:
            print("usage: python tools/run.py vendor_lib match <filename>")
            return 2
        return _cli_match(args[1])
    print(f"unknown command: {cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
