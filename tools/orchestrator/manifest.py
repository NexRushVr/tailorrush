# SPDX-License-Identifier: GPL-3.0-or-later
"""Outfit manifest writer.

After a successful outfit run, write a JSON file describing the outfit into
the wired project at ``<project>/Assets/AvatarPipeline/Manifests/<Outfit>.json``.
Schema matches the Unity-side ``OutfitEntry`` [Serializable] class verbatim
(camelCase) so ``JsonUtility.FromJson<OutfitEntry>`` deserializes it directly.

Pipeline runs always pass the project they wired (a clone or the in-place
project the user chose), so the base project is never written to. Without an
explicit project the functions fall back to the active profile's base
project, which is only appropriate for reads.

Stat fields (statTris, statMaterials, etc.) are best-effort here - most
require walking the FBX or the imported Unity assets. Unknown values are
written as 0 / empty and can be backfilled later by a separate scan step.
"""
from __future__ import annotations

import datetime
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from . import paths


# Mirror of OutfitKind enum on Unity side: Base=0, Outfit=1.
KIND_BASE = 0
KIND_OUTFIT = 1

# Mirror of FitTier enum: Automated=0, Sculpted=1, PoseCorrected=2.
TIER_AUTOMATED = 0
TIER_SCULPTED = 1
TIER_POSE_CORRECTED = 2


@dataclass
class OutfitManifest:
    outfitName: str
    vendor: str = ""
    kind: int = KIND_OUTFIT
    tagline: str = ""
    materialVariants: list[str] = field(default_factory=list)
    defaultVariant: str = ""
    selectedVariant: str = ""
    meshNames: list[str] = field(default_factory=list)
    pieceEnabled: list[bool] = field(default_factory=list)
    rigidMeshes: list[str] = field(default_factory=list)
    physboneSeeds: list[str] = field(default_factory=list)
    thumbnailPath: str = ""
    approxSizeBytes: int = 0
    registeredOn: str = ""
    included: bool = False
    dailyDriver: bool = False
    fitTier: int = TIER_AUTOMATED
    fitNotes: str = ""
    statTris: int = 0
    statMaterials: int = 0
    statSkinnedMeshes: int = 0
    statPhysBones: int = 0
    statVramBytes: int = 0


def _manifest_path(outfit_name: str, unity_project: Path | None) -> Path:
    return paths.manifest_dir(unity_project) / f"{outfit_name}.json"


def write_manifest(
    outfit_name: str,
    *,
    unity_project: Path | None = None,
    vendor: str | None = None,
    fbx_path: Path | str | None = None,
    mesh_names: Iterable[str] | None = None,
    rigid_meshes: Iterable[str] | None = None,
    physbone_seeds: Iterable[str] | None = None,
    material_variants: Iterable[str] | None = None,
    default_variant: str | None = None,
    fit_tier: int = TIER_AUTOMATED,
    fit_notes: str = "",
    daily_driver: bool = False,
    extra_overrides: dict | None = None,
) -> Path:
    """Write/overwrite ``<manifest dir>/<outfit_name>.json``.

    If a manifest already exists, fields the caller didn't supply are kept
    from the existing file - so a follow-up call with only stats won't blow
    away the original meshNames list. A tier already promoted past
    Automated (hand-sculpted work) is never demoted by an automated re-run.

    Returns the path written.
    """
    out_path = _manifest_path(outfit_name, unity_project)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Start with the existing manifest if any, so partial updates are merged.
    if out_path.exists():
        try:
            data = json.loads(out_path.read_text(encoding="utf-8-sig"))
        except Exception:
            data = {}
    else:
        data = {}
    if not isinstance(data, dict):
        data = {}

    manifest = OutfitManifest(outfitName=outfit_name, **{
        k: v for k, v in data.items() if k in OutfitManifest.__dataclass_fields__ and k != "outfitName"
    })

    # Apply explicit caller args (only non-None overrides existing).
    if vendor is not None: manifest.vendor = vendor
    if mesh_names is not None: manifest.meshNames = list(mesh_names)
    if rigid_meshes is not None: manifest.rigidMeshes = list(rigid_meshes)
    if physbone_seeds is not None: manifest.physboneSeeds = list(physbone_seeds)
    if material_variants is not None: manifest.materialVariants = list(material_variants)
    if default_variant is not None: manifest.defaultVariant = default_variant
    if fit_notes: manifest.fitNotes = fit_notes
    if daily_driver: manifest.dailyDriver = True
    manifest.fitTier = max(int(manifest.fitTier or 0), int(fit_tier))

    # Auto-fill from disk
    if fbx_path is not None:
        fbx = Path(fbx_path)
        if fbx.exists():
            manifest.approxSizeBytes = fbx.stat().st_size

    # Default skinnedMeshes count if we can derive it
    if not manifest.statSkinnedMeshes and manifest.meshNames:
        manifest.statSkinnedMeshes = len(manifest.meshNames)
    if not manifest.statPhysBones and manifest.physboneSeeds:
        # Heuristic: physbone count ~ seeds (real number is per-component, not seed)
        manifest.statPhysBones = len(manifest.physboneSeeds)

    # Always refresh registered timestamp on (re)write - represents "last seen
    # by pipeline". A UI can use this to differentiate registered vs pending.
    manifest.registeredOn = datetime.date.today().isoformat()

    if extra_overrides:
        for k, v in extra_overrides.items():
            if hasattr(manifest, k):
                setattr(manifest, k, v)

    out_path.write_text(
        json.dumps(asdict(manifest), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return out_path


def read_manifest(outfit_name: str, *, unity_project: Path | None = None) -> dict | None:
    p = _manifest_path(outfit_name, unity_project)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def list_manifests(*, unity_project: Path | None = None) -> list[dict]:
    d = paths.manifest_dir(unity_project)
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8-sig")))
        except Exception:
            continue
    return out


def update_stats(
    outfit_name: str,
    *,
    unity_project: Path | None = None,
    tris: int | None = None,
    materials: int | None = None,
    skinned_meshes: int | None = None,
    phys_bones: int | None = None,
    vram_bytes: int | None = None,
) -> Path | None:
    """Backfill stat fields without touching anything else. Returns the
    path written, or None if the manifest doesn't exist.
    """
    p = _manifest_path(outfit_name, unity_project)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    if tris is not None: data["statTris"] = int(tris)
    if materials is not None: data["statMaterials"] = int(materials)
    if skinned_meshes is not None: data["statSkinnedMeshes"] = int(skinned_meshes)
    if phys_bones is not None: data["statPhysBones"] = int(phys_bones)
    if vram_bytes is not None: data["statVramBytes"] = int(vram_bytes)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def promote_tier(outfit_name: str, tier: int, notes: str = "", *,
                 unity_project: Path | None = None) -> Path | None:
    """Promote an outfit from automated to sculpted (or higher). Used when
    the user hand-edits a fitted outfit and wants to mark it as such so
    automated re-runs don't silently overwrite the manual work.
    """
    p = _manifest_path(outfit_name, unity_project)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    data["fitTier"] = int(tier)
    if notes:
        data["fitNotes"] = notes
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return p
