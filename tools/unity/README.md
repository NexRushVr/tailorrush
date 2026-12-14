# Unity editor scripts

Editor-only C# that the pipeline runs inside a VRChat avatar project: attach a
fitted outfit FBX, bind vendor materials, wire VRCFury toggles, replay PhysBones,
repair bone bindings, capture thumbnails and look sheets, check the performance
rank.

| Folder | Namespace | What |
|---|---|---|
| `Editor/Core/` | `AvatarPipeline` | outfit pipeline, wiring, materials, PhysBones, bones, QA |
| `Editor/UI/` | `AvatarPipeline.UI` | texture optimizer, budget planner, colorways, variant preview, heel helper |
| `Editor/Variants/` | `AvatarPipeline.Variants` | derived avatar roots, colorway roots, audits (menus under `Tools/Avatar Pipeline/Variants/`; details in `Editor/Variants/README.md`) |
| `Editor/Importer/` | `AvatarPipeline` | post-import verification report used by `tools/importer` |

Reflection looks up SDK and VRCFury component types for local edits and build checks.
TailorRush never signs in to VRChat or publishes.

## Install

The orchestrator installs the scripts for you: `python tools/run.py unity_runner ...`
mirrors `tools/unity/Editor/` into `<project>/Assets/Editor/AvatarPipeline/`.

Manual install: copy the `Core/`, `UI/`, `Variants/` and `Importer/` folders into
`<project>/Assets/Editor/AvatarPipeline/`. There is no `.asmdef`; the scripts compile
into `Assembly-CSharp-Editor`. Remove older copies of these tools from the project
first, because two copies of one class fail the whole editor assembly (CS0101).

Check that the scripts compile without starting Unity:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/unity-compile-check.ps1 -Project D:/VRChatProjects/ExampleBase
```

## Requirements

| Dependency | Needed for |
|---|---|
| Unity 2022.3 (the VRChat editor version) | everything |
| VRChat SDK Avatars 3.7+ (`com.vrchat.avatars`) | avatar discovery, blueprint IDs, PhysBones, local build checks |
| VRCFury (optional) | outfit toggles, material pickers, tile-discard toggles (field names checked against 1.1426.0) |
| Poiyomi Toon (free, optional) | missing-shader repair, UV Tile Discard |
| A graphics device (Unity without `-nographics`) | thumbnails, look sheets |

## Outfit import and wiring choices

`OutfitImporter` uses the model's Unity skin-weight import settings. With
the usual **Standard (4 Bones)** setting, Unity limits imported vertices to
four influences. If the verified FBX needs more, select the imported FBX in
Unity, open its **Rig** import settings, choose **Skin Weights > Custom**,
and set **Max Bones/Vertex** to the smallest cap that preserves the intended
deformation. Use 16 if the garment needs up to 16. A higher cap retains more
weights but can increase skinning work and memory use. Check the target
platform and Quality settings, then compare baked deformation in motion.

`RunFromArgs` attaches the outfit and creates toggles. Exclusive replacement
of the default outfit, per-outfit hair overrides and rules that hide a body
layer while this outfit is active require authoring in the Unity project.
Turning off other outfit defaults only changes their initial state.

## Conventions

**Console sentinel.** Every batch entry point and every MCP-safe menu item below ends
with one of (the interactive heel helper and the variant preview window don't):

```
[AVATAR_PIPELINE] DONE {"entry":"RunFromArgs","outfit":"ExampleOutfit","avatar":"ExampleBaseExampleOutfit",...}
[AVATAR_PIPELINE] ERROR: <message>
```

Other lines use the same prefix: `[AVATAR_PIPELINE] START ...`, `[AVATAR_PIPELINE] WARN ...`,
and tagged detail lines such as
`[AVATAR_PIPELINE] picker: ...`. Detail lines never contain the DONE / ERROR tokens,
and library calls made inside a run (PhysBone replay, material binding) never print
DONE, so the orchestrator can treat the first `DONE` or `ERROR:` as the result.

**Clone paths.** Before copying, `unity_runner` and `pipeline` check copied files
and planned destinations, including generated `.meta` files for the FBX and
editor scripts. They stop at 260 Windows path characters. Unity can still
create longer paths during import. Choose a shorter `--projects-root` in `profiles init`.
After a verified automatic fit, set `AVATAR_PIPELINE_PROJECTS_ROOT` instead to keep the profile unchanged.
`--allow-long-paths` explicitly accepts the risk of missing imports.

**Batch warnings.** `ok` describes the wiring command. Check `import_failures`,
`compile_errors` and `warnings` in the DONE record before relying on the project.
The editor reports the log up to that point. The runner includes shutdown
messages in its final totals. Check the named log for the affected files.

**Material scope.** Exact slot names in all selected packages and the manual folder
come before fuzzy matches. Each pass tries purchases whose prep name or FBX
stem matches the renderer first. If those names differ, specify the exact renderer
with `unity_runner --companion-source ExampleTop=Jacket` or use
`--companion-source "ExampleTop=Jacket|Cuffs"` for several. Generic words like
Body earn no prefix match. If you imported a vendor package yourself, pass `--material-folder "Assets/VendorA/ExampleOutfit"` to
`unity_runner` or `pipeline`. Choose a folder dedicated to that purchase in the
base before cloning or in the selected copy for in-place mode. This also opts
its subfolders into fuzzy and colour matching. Elsewhere only a unique,
non-generic exact slot name can bind. Inspect each slot decision and the
`missing_material_slots` list in the DONE record.

Rerunning preparation keeps edited materials when the previous args record the
same package SHA-256 for that path and the original metadata and GUID match.
For a hand import or older args without that record, verify the purchase first,
then pass `--reuse-existing-materials` to `unity_runner`. A recorded package
mismatch, different metadata or a conflicting non-material file still stops preparation.

**Which avatar root.** A scene can hold several avatar roots (`MyAvatar`,
`MyAvatar [Quest]`, a leftover VRCFury test copy). Tools pick one like this:

1. An explicit name: `avatar_root_name` from the args file (args-driven entries). It
   must match exactly one root.
2. Menu items only: the root that contains the current Selection.
3. The only root in the scene.
4. Otherwise the tool stops with `ERROR:` and lists the candidates. It never picks the
   first one. Exceptions: **Repair Bone Bindings** repairs every root in the scene, and
   **Dedupe Toggles** works per root across all loaded scenes.

**Names.** Body mesh and armature names come from the args file (`body_mesh`,
`armature`), else from the active profile (`blender_body_mesh`, `blender_armature`).
`Body` and `Armature` are only the documented defaults.

**User data home.** `$AVATAR_PIPELINE_HOME`, else `~/.avatar-pipeline`. The scripts
read `config.json`, `active_profile` and `profiles/<Name>.json` there, and write
PhysBone snapshots to `physbone_snapshots/<profile>/<avatar root>.json`.

**Dialogs.** Nothing reachable from `RunFromArgs`, batch mode or the MCP-safe menu
items below opens a modal dialog. The two interactive-only items are marked.

## Menu items

All under `Tools/Avatar Pipeline/`. "MCP-safe" means dialog-free and fine to call with
Unity MCP `execute_menu_item` (select the avatar root first when the scene has several).

| Menu | Method | What it does | MCP-safe |
|---|---|---|---|
| `Pipeline/Run From Args` | `AvatarPipeline.OutfitPipeline.RunFromArgs` | Reads the args file; opens `scene_path`; imports the outfit FBX; renames a single root to `avatar_name`; attaches the outfit, grafts new bones (optional), rebinds skinned meshes and strips the FBX armature and duplicate body; binds vendor materials; wires VRCFury toggles; replays PhysBones (JSON snapshot, else reference scene); clears the blueprint ID and restores `preserve_blueprint_id`; captures the thumbnail; saves; logs the PC performance rank | yes |
| `Pipeline/Run From Args (Clean)` | `AvatarPipeline.OutfitPipeline.RunFromArgsClean` | Removes earlier copies of this outfit (GameObjects, toggle holders, FBX prefab instances) from the target root and from scene objects outside every root, then runs Run From Args. Other avatar roots are not touched | yes |
| `Avatar/Capture Look Sheet` | `AvatarPipeline.AvatarLookCapture.CaptureFromMenu` | Renders the avatar with its real materials from 4 angles under 3 light rigs, writes tiles and `sheet_unity_look.png`; while capturing, the avatar's renderers sample the rig ambient instead of the scene's baked light probes | yes (needs graphics) |
| `PhysBones/Snapshot to JSON` | `AvatarPipeline.PhysBoneSnapshot.SnapshotMenu` | Saves every PhysBone, collider and contact on the avatar to `<home>/physbone_snapshots/<profile>/<avatar root>.json` | yes |
| `PhysBones/Recover From Reference Scene` | `AvatarPipeline.PhysBoneRecovery.RecoverNoDialog` | Copies PhysBones, colliders and contacts from a reference scene (args `physbone_reference_scene`, else the scene remembered by the Pick Scene item) with tiered bone matching | yes |
| `PhysBones/Recover From Reference Scene (Pick Scene)` | `AvatarPipeline.PhysBoneRecovery.RecoverPickScene` | Same, choosing the scene with a file picker and remembering it | **no** (modal file picker; interactive only) |
| `PhysBones/Garment Colliders/Audit` | `AvatarPipeline.GarmentColliders.Audit` | Report only, every avatar root in the scene: outfit chains, hip-zone chains (by geometry), missing thigh colliders, candidate and rejected colliders, moving points inside a bound collider at rest. Writes `Library/AvatarPipeline/garment_colliders_report.json` (see [Garment Colliders](#garment-colliders)) | yes |
| `PhysBones/Garment Colliders/Apply` | `AvatarPipeline.GarmentColliders.Apply` | Adds missing body colliders to outfit chains on every root (zero push at rest, thighs first in pairs, radius fitted, at least 90 degrees of travel for thigh-bound chains, variants copy their twin's travel), never removes bindings, skips base and `skip_chains` chains. Refuses a scene with unsaved changes; verifies in memory before saving | yes |
| `PhysBones/Garment Colliders/Apply and Retune Stiff Chains` | `AvatarPipeline.GarmentColliders.Apply` | Apply, plus the garment-flow preset on chains still above pull 0.4 (arm chains excluded); records them in `managed_chains.json` | yes |
| `PhysBones/Garment Colliders/Verify` | `AvatarPipeline.GarmentColliders.Verify` | Every root: missing thigh bindings and moving points inside a bound collider at rest | yes |
| `Cleanup/Repair Bone Bindings` | `AvatarPipeline.BoneRepairTool.RepairActiveScene` | After a skeleton-changing FBX re-export: recreates missing bones, grafts new base-armature bones, rebuilds every `bones[]` in FBX order with pose validation, fixes drifted slots; saves only when 0 nulls and 0 deviants remain | yes |
| `Cleanup/Strip Interaction Contacts` | `AvatarPipeline.StripInteractionContacts.StripMenu` | Removes built-in contact features whose names start with the configured prefixes: GameObjects, FX layers, orphaned animator parameters, menu controls and expression parameters. Edits the shared controller, menu and parameter assets in place (commit first). With no prefixes configured it does nothing | yes |
| `Cleanup/Dedupe Toggles` | `AvatarPipeline.StripDuplicateToggles.Menu` | Keeps one `VRCFury_Toggle_*` holder per name per avatar root | yes |
| `Cleanup/Set Heel Foot Pose (Interactive)` | `AvatarPipeline.UI.HeelAutoWire.RunFromMenu` | Finds a heel foot-angle blendshape on the body, previews, and sets it to 100 after you confirm | **no** (modal dialogs; interactive only) |
| `Materials/Generate Colorways` | `AvatarPipeline.UI.ColorwayGenerator.Menu` | For the selected GameObject's materials, creates a `.mat` per base-color texture colorway (`<Material> (<variant>).mat` in a `Colorways/` folder next to the texture) | yes |
| `Materials/Preview Variants` | `AvatarPipeline.UI.MaterialVariantPreview` (window) | Editor window to swap outfit material slots between matching materials | opens a window; manual use |
| `Materials/Unlock Poiyomi Materials` | `AvatarPipeline.PoiyomiUnlock.Run` | Unlocks Thry-locked materials under `Assets/` whose original shader resolves by GUID and that aren't listed in `Assets/AvatarPipeline/keep-locked.txt`; reports would-retarget materials and texture slots the unlock changed | yes |
| `Materials/Report Locked Materials` | `AvatarPipeline.PoiyomiUnlock.Run` (report only) | Same filters, changes nothing | yes |
| `Optimize/Textures` | `AvatarPipeline.UI.TextureOptimizerMenu.OptimizeActiveAvatar` | Lowers texture importer max sizes by how big each mesh is relative to the avatar; writes restore sidecars to `Assets/AvatarPipeline/_TextureBackup/` | yes |
| `Optimize/Plan Budget (75 MB — Good)` | `AvatarPipeline.UI.BudgetPlannerMenu.Plan75Mb` | Dry-runs the Default / Aggressive / Quest / Floor tiers against the target and lists removal candidates | yes |
| `Optimize/Plan Budget (150 MB — Poor)` | `AvatarPipeline.UI.BudgetPlannerMenu.Plan150Mb` | Same against 150 MB (targets come from `unity.budget_planner.tiers_mb`) | yes |

## Batch entry points

Run with `Unity.exe -batchmode -quit -projectPath <project> -logFile <log> -executeMethod <method>`
and watch the log for the sentinel (batch mode writes only to `-logFile`).

| `-executeMethod` | Inputs | Notes |
|---|---|---|
| `AvatarPipeline.OutfitPipeline.RunFromArgs` | args file (required) | Exits non-zero on error. With `-nographics` (the `run_unity` default) the thumbnail is skipped with a `WARN` line instead of saving a blank image; use `run_unity --graphics` to capture it |
| `AvatarPipeline.OutfitPipeline.RunFromArgsClean` | args file (required) | As above, with the cleanup pass first |
| `AvatarPipeline.BoneRepairTool.RunHeadless` | optional `-bonerepairScene <path>`; else args `scene_path`; else the active profile's `unity_main_scene` | `EditorApplication.Exit(0)` when clean, `1` otherwise |
| `AvatarPipeline.AvatarLookCapture.RunBatch` | optional `-lookScene <path>`; else args `scene_path`; else the active profile's `unity_main_scene`; root from args `avatar_root_name`; output dir from `AVATAR_PIPELINE_LOOK_DIR` (default `<project>/Temp/AvatarPipelineLook/`) | Needs graphics: do not pass `-nographics` |
| `AvatarPipeline.AvatarImportReport.Run` | optional `-reportPath <out.json>` (default `Logs/import/avatar-import-report.json`) | Post-import audit of a freshly imported purchased avatar; run by `tools/importer` (see `tools/importer/README.md`). Also callable from an open editor; refuses when a scene has unsaved changes |
| `AvatarPipeline.PoiyomiUnlock.RunBatch` | optional `-unlockRoot "<root>"` (looked up in `-scene <path>`, else args `scene_path`, else profile `unity_main_scene`), `-reportOnly` | Filtered unlock for a closed project (for example when an editor's MCP bridge won't come back after an upload). Exits 0/1 |
| `AvatarPipeline.GarmentColliders.AuditBatch` / `ApplyBatch` / `VerifyBatch` | optional `-scene <path>` (else args `scene_path`, else profile `unity_main_scene`); `-root "Name"` (repeatable; default every root); `-baseSnapshot <json>`; `-gcConfig <json>`; `-gcReport <json>`; Apply only: `-retune`, `-firm "<regex>"`, `-allChains` | Exit 0 clean, 1 error, 2 apply left blocked chains, 3 audit/verify findings. Apply reloads the saved scene from disk and verifies every root |
| `AvatarPipeline.MotionStudy.RunBatch` | `-studyOut <dir>` (default `Library/AvatarPipeline/motion_study`), optional `-scene`, `-studyRoot "Name"` (else args `avatar_root_name`, else the only root), `-bodyMesh` (else args/profile, else `Body`), `-studyHold <s>` | **No `-quit`**: enters play mode and exits by itself (0 done, 1 error, 10-minute watchdog). Run with graphics. The Unity study is compile-checked only and saves nothing. Then `tools/blender/motion/` (see [Motion study](#motion-study)) |
| Variants batch methods | see `Editor/Variants/README.md` | `AvatarPipeline.Variants.VariantRootBuilder.RunBatch` and friends |

Use the VRChat SDK Builder to publish.

## Args file

`<project>/Library/AvatarPipeline/outfit_args.json`, written by the orchestrator. Flat
JSON (Unity's `JsonUtility` can't read nested objects); unknown keys are ignored.

| Field | Type | Used by | Meaning |
|---|---|---|---|
| `outfit_name` | string | all args-driven entries (required) | Outfit name; parent toggle menu name; holder names `VRCFury_Toggle_<outfit>[_<piece>]` |
| `outfit_fbx` | string | Run From Args (required) | Absolute path of the Blender-exported outfit FBX |
| `avatar_name` | string | Run From Args | Variant name: imported as `<import dir>/<avatar_name>.fbx` (else `<outfit_name>.fbx`); the single avatar root is renamed to it when `avatar_root_name` is empty |
| `avatar_root_name` | string | Run From Args, look sheet | Root to work on. Empty = the scene must hold exactly one root. A named root keeps its name (in-place projects share it between outfits) |
| `scene_path` | string | Run From Args, batch tools | Project-relative scene (`Assets/ExampleBase/ExampleBase.unity`). For menu wiring, leave empty to use the active saved scene under `Assets/`. Batch wiring requires an explicit path. The active scene stays open if it matches |
| `body_mesh` | string | Run From Args, Repair Bone Bindings, tile discard, variant preview | Body renderer name (empty = active profile's `blender_body_mesh`, else `Body`); a nested copy in the outfit FBX is stripped |
| `armature` | string | Run From Args, Repair Bone Bindings | Armature name (empty = active profile's `blender_armature`, else `Armature`) |
| `unity_outfit_import_dir` | string | Run From Args | Import folder under `Assets/` (default `Assets/AvatarPipeline/Outfits`) |
| `profile_name` (or `profile`) | string | PhysBone snapshot | Profile folder for snapshots (else `<home>/active_profile`, else `default`) |
| `companion_unitypackages` | string[] | Run From Args | Vendor material packages; already extracted into `Assets/` before Unity starts |
| `preserve_blueprint_id` | string | Run From Args | Restored after the ID is cleared, so the next upload updates that avatar |
| `material_package_sha256` | string[] | Preparation | Source package hash for each companion material, in the same order |
| `companion_materials` | string[] | Run From Args | Exact `.mat` asset paths staged by the selected packages |
| `companion_material_owners` | string[] | Run From Args | Renderer names per material separated by vertical bars. Defaults to the prep name and source FBX stem |
| `texture_folders` | string[] | Run From Args | Folders with loose texture sets reported by prep for manual material setup |
| `material_folder` | string | Run From Args | Optional hand-imported vendor folder under `Assets/` |
| `preferred_material_token` | string | Run From Args | Prefer materials whose name contains this colorway token |
| `physbone_snapshot_json` | string | Run From Args | Absolute path of a PhysBone snapshot; used when the file exists |
| `physbone_reference_scene` | string | Run From Args, Recover From Reference Scene | Absolute path of a scene with working PhysBones; used when no snapshot applies |
| `graft_new_bones` | bool | Run From Args | Graft bones that exist only in the outfit armature onto the avatar (default `false`) |
| `disable_other_outfit_toggles` | bool | Run From Args | Set `defaultOn=false` on the root's other outfit toggles (default `false`; in-place projects hold many outfits) |
| `strip_contact_prefixes` | string[] | Strip Interaction Contacts | Feature name prefixes; overrides `unity.strip_contact_prefixes` |

Example:

```json
{
  "outfit_name": "ExampleOutfit",
  "outfit_fbx": "D:/Avatars/ExampleBase/exports/ExampleBaseExampleOutfit.fbx",
  "avatar_name": "ExampleBaseExampleOutfit",
  "avatar_root_name": "",
  "profile_name": "ExampleBase",
  "scene_path": "Assets/ExampleBase/ExampleBase.unity",
  "body_mesh": "Body",
  "armature": "Armature",
  "unity_outfit_import_dir": "Assets/AvatarPipeline/Outfits",
  "companion_unitypackages": [],
  "preserve_blueprint_id": "avtr_00000000-0000-0000-0000-000000000000",
  "preferred_material_token": "",
  "physbone_reference_scene": "",
  "physbone_snapshot_json": "",
  "graft_new_bones": false,
  "disable_other_outfit_toggles": false,
  "strip_contact_prefixes": []
}
```

## DONE payloads

| `entry` | Other keys |
|---|---|
| `RunFromArgs` | `outfit`, `avatar`, `scene`, `fbx`, `thumbnail`, `blueprint_id`, `perf_rank` |
| `BoneRepairTool` | `scene`, `avatars`, `clean` |
| `AvatarLookCapture` | `avatar`, `sheet`, `out_dir` |
| `PhysBoneSnapshot` | `avatar`, `profile`, `path`, `components` |
| `PhysBoneRecovery` | `avatar`, `source_scene`, `copied`, `skipped`, `unmapped` |
| `StripInteractionContacts` | `avatar`, `configured`, `game_objects`, `fx_layers`, `fx_params`, `menu_controls`, `expression_params` |
| `StripDuplicateToggles` | `removed` |
| `TextureOptimizer` | `avatar`, `textures_scanned`, `textures_shrunk`, `estimated_mb_saved`, `backup_folder` |
| `BudgetPlanner` | `avatar`, `target_mb`, `current_mb`, `achievable_via_shrinking` |
| `ColorwayGenerator` | `selection`, `materials_created` |
| `PoiyomiUnlock` | `scope`, `unlock`, `locked`, `unlocked`, `would_unlock`, `failed`, `kept`, `would_retarget`, `unresolved`, `texture_changes` |
| `GarmentColliders.<mode>` | `scene`, `roots`, `outfit_chains`, `hip_zone_chains`, `missing_thighs`, `blocked`, `colliders_added`, `radius_fitted`, `travel_changed`, `retuned`, `firmed`, `pushes_at_rest`, `new_pushes`, `report`, `exit_code` |
| `MotionStudy` | `out`, `poses` |

## Config keys (`<home>/config.json`)

| Key | Default | Used by |
|---|---|---|
| `unity.texture_optimizer.{default,aggressive,quest,floor}` | in-code tiers (kept in sync with the orchestrator by a drift test) | TextureOptimizer presets, BudgetPlanner |
| `unity.budget_planner.tiers_mb` | `[75, 150]` | Plan Budget menu targets |
| `unity.poiyomi_shader` | `""` | Shader for missing-shader materials. Empty selects `.poiyomi/Poiyomi Toon`. If the selected shader is missing, the tool warns and leaves the materials as they are |
| `unity.piece_name_strip_prefixes` | `[]` | Prefixes removed from outfit piece names before they become toggle menu entries |
| `unity.strip_contact_prefixes` | `[]` | Features Strip Interaction Contacts removes (normalized: lowercase, no spaces, `_` or `-`) |

A missing or broken config file means in-code defaults; one info line is logged.

## Files the scripts write

| Path | Written by |
|---|---|
| `<unity_outfit_import_dir>/<avatar_name>.fbx` | Run From Args |
| `Assets/AvatarPipeline/Thumbnails/<avatar root>_thumb.png` (1200x900 RGB) | Run From Args; select the image in the SDK Builder |
| `Assets/AvatarPipeline/_TextureBackup/<guid>.json` | Optimize/Textures (restore with `AvatarPipeline.UI.TextureOptimizer.Restore(...)`) |
| `Assets/AvatarPipeline/Manifests/<Outfit>.json` | the orchestrator (not these scripts) |
| `<home>/physbone_snapshots/<profile>/<avatar root>.json` | Snapshot to JSON |
| `Library/AvatarPipeline/bone_mapping.json` | you: `"<source path>": "<destination path>"` overrides for PhysBone recovery |
| `Library/AvatarPipeline/bone_unmapped.json` | PhysBone recovery: bones it couldn't match, with nearest and closest-name candidates |
| `Assets/__AvatarPipeline_PhysBoneSource__.unity` | PhysBone recovery; temporary, deleted after use |
| EditorPrefs `AvatarPipeline.PhysBoneRecovery.SourceScene` | Recover From Reference Scene (Pick Scene) |
| `Assets/AvatarPipeline/keep-locked.txt` | you: project-relative path prefixes the unlock never touches (one per line, `#` comments) |
| `Library/AvatarPipeline/garment_colliders_report.json` | Garment Colliders (every mode; `-gcReport` overrides) |
| `Assets/AvatarPipeline/GarmentColliders/config.json`, `<home>/garment_colliders.json` | you: optional Garment Colliders config (see [Garment Colliders](#garment-colliders)) |
| `Assets/AvatarPipeline/GarmentColliders/managed_chains.json` | Garment Colliders with `-retune`: chains it retuned, the only ones `-firm` touches |
| `Library/AvatarPipeline/motion_study/` | Motion study: per-pose bakes, `done.txt` or `error.txt` (tens of MB to 1 GB; delete after the audit) |
| `Library/AvatarPipeline/colorway-sheet/<root>/` | Colorway sheet (Variants): tiles, `colorway_sheet.png`, `sheet.json` |

## Upload

Run the [pre-upload checks](../../docs/playbooks/upload-and-blueprints.md#before-uploading).
In the Unity editor, confirm the target root and blueprint ID in the VRChat SDK Builder.
Use **Build & Test** to review validation and size warnings for heavy avatars. When ready,
choose **Private** for the test avatar and publish it yourself with **Build & Publish**.
Save the scene after the SDK confirms the publish so the blueprint ID persists.

## Garment Colliders

Binds the avatar's body colliders to outfit PhysBone chains so skirts, aprons, bows and tails
stop passing through the legs, without pushing anything at rest. The rules and their
measurements are in
[docs/playbooks/physbones.md](../../docs/playbooks/physbones.md#binding-body-colliders-to-garment-chains).

- **Roles.** Each collider gets a role from the humanoid bone it sits on: thigh (upper leg),
  hip side or hips (on the hips bone, by sideways offset), chest (spine, chest, upper chest),
  arm. Colliders below the knee, on hands, neck or head get none. Config role lists override
  by exact GameObject name.
- **Base chains are hands-off.** They come from the base's PhysBone snapshot (`-baseSnapshot`,
  config `base_snapshot`, args `physbone_snapshot_json`, then
  `<home>/physbone_snapshots/<profile>/<root>.json`, then the only snapshot in that folder) plus
  config `skip_chains`. Apply refuses to run without either unless `-allChains` is passed.
- **Additive.** Existing bindings are never removed. Tuning values change only with `-retune`
  (chains above pull 0.4, recorded in `Assets/AvatarPipeline/GarmentColliders/managed_chains.json`)
  or `-firm` (managed chains only).
- **Variants.** Every root in the scene is processed, colorway variants included. On a scene
  with derived roots, also run Variants > Audit > Variant Colliders afterwards
  ([Editor/Variants/README.md](Editor/Variants/README.md#variant-colliders)).
- **Config** (optional, first found): `-gcConfig <path>`,
  `Assets/AvatarPipeline/GarmentColliders/config.json`, `<home>/garment_colliders.json`.

```json
{
  "skip_chains": ["Hair_Root", "Armature/Hips/Tail_Root"],
  "thigh_left": ["Leg_L"], "thigh_right": ["Leg_R"],
  "ignore_colliders": [],
  "chain_radius": 0.008,
  "max_colliders": 4
}
```

Other role lists: `hip_side_left`, `hip_side_right`, `hips`, `chest`, `arm_left`, `arm_right`.
Thresholds (world metres): chain radius 8 mm, gate margin 4 mm, fitted radius gap - 2 mm with a
3 mm floor, reach slack 10 cm, hip zone from knee height to just above the spine bone within
20 cm of a leg or hip collider, thigh required within 12 cm; zone distances scale with the
avatar's hip height.

## Motion study

The Unity simulation is an optional diagnostic and is compile-checked only. Review
the per-pose audits and `WALK` findings even when the judge passes.

`AvatarPipeline.MotionStudy.RunBatch` settles one avatar root in play mode, drives the humanoid
legs through eight poses and bakes every skinned mesh per pose;
`tools/blender/motion/audit_motion_study.py` and `judge_motion_study.py` turn that into vertices
inside the body per pose, standing sag and walking verdicts. Usage:
[tools/blender/motion/README.md](../blender/motion/README.md).

## Scripting through Unity MCP

`execute_code` runs a method body: fully qualify types, and remember that bridges up to
at least 10.2.0 compile C# 6 (no string interpolation). Useful calls:

| Call | What |
|---|---|
| `AvatarPipeline.AvatarRoots.Require(rootName, allowSelection)` | Resolve an avatar root with the rules above |
| `AvatarPipeline.OutfitWirer.AddVRCFuryToggle(avatar, outfit, outfitGo, extraTargets, disableOtherOutfitToggles)` | Toggle wiring on its own |
| `AvatarPipeline.RigidStaticConverter.Convert(avatar, outfitGo, anchorBone)` | Turn rigid skinned pieces (every vertex on one bone) into bone-parented MeshRenderers; pass the result as `extraTargets` |
| `AvatarPipeline.MaterialPickerWirer.Wire(spec)` | Exclusive material-swap toggles (one per variant) |
| `AvatarPipeline.BodyTileDiscardWirer.Wire(spec)` | Poiyomi UV Tile Discard, baked or driven by an outfit toggle |
| `AvatarPipeline.MaterialBinder.UpgradePoiyomiShaders(renderers)` | Missing-shader repair for specific renderers |
| `AvatarPipeline.StripInteractionContacts.Run(avatar, prefixes)` | Contact stripping with explicit prefixes |
| `AvatarPipeline.PhysBoneRecovery.LoadFromJson(path, avatar)` / `RunSafely(scenePath, avatar)` | PhysBone replay |
| `AvatarPipeline.PerfRankReporter.Report(avatar)` | PC performance-rank estimate |
| `AvatarPipeline.UI.TextureOptimizer.PreviewAvatar(avatar, cfg)` / `Restore(folder)` | Dry-run or undo the texture shrink |
| `AvatarPipeline.UI.BudgetPlanner.Plan(avatar, bytes)` | Budget plan object |
| `AvatarPipeline.UI.HeelAutoWire.Analyze(avatar)` | Heel blendshape detection without dialogs |
| `AvatarPipeline.PoiyomiUnlock.Run(rootName, unlock)` / `IsLocked(material)` | Filtered unlock (null root = every material under `Assets/`; `unlock: false` = report) and the lock test the tools use |

Material edits: unlock Poiyomi materials first (skill `unlock-mats`). Locked materials
(shader `Hidden/Locked/...`, a shader in `Assets/_LockedShaderCache/`, or Thry's
`AllLockedGUIDS` tag) are reported with a `WARN` and skipped, because edits to them
silently do nothing.

VRCFury wiring rules these scripts follow: `MaterialPropertyAction` targets go in
`renderer2` (a GameObject; the obsolete `renderer` field is ignored by the builder),
exclusive tags need `enableExclusiveTag = true`, and every action is a new instance
(a duplicated `[SerializeReference]` action is shared, so editing one edits all).
Toggles inside prefab instances are ignored by VRCFury builds; unpack them first.

Outside these scripts, two editor dialogs can still stall automation: VRCFury's
"out of parameter space" prompt (set VRCFury's parameter compressor to Compress) and
Thry's lighting-fix prompt on the first play-mode entry.

## Known limits

- PhysBone snapshot schema v1: a GameObject that already has a component of the same
  type is skipped (so a second PhysBone on one bone isn't restored), component
  references use `GetComponent(type)` (ambiguous with several colliders on one
  object), and paths must match exactly. Use Recover From Reference Scene for a
  skeleton that differs.
- The budget planner estimates VRAM from importer max size (4 bytes per texel), not
  from the real texture size or compression.
- Generate Colorways re-creates existing colorway materials, so their GUIDs change;
  re-point toggles that referenced an earlier copy.
- The performance rank counts active renderers only and skips texture memory,
  PhysBone transforms, colliders and contacts.
