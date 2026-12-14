# Variants: derived avatar roots, colorways and audits

Unity editor scripts in the namespace `AvatarPipeline.Variants`, installed with the rest
of `tools/unity/Editor/` at `Assets/Editor/AvatarPipeline/`. Menu:
**Tools > Avatar Pipeline > Variants**. JSON formats: [VARIANT-SPEC.md](VARIANT-SPEC.md).
Placeholder examples: `examples/variants/`.

Requirements: Unity 2022.3 with the VRChat Avatars SDK. VRCFury and NDMF are used when
installed. Every VRChat SDK, VRCFury and NDMF type is reached by reflection, so the
scripts still compile when a package is missing or moves a type.

## The design: derived roots in one scene

One avatar project, one scene, several avatar roots side by side:

- **The main root is the source of truth.** All authoring (outfits, toggles, PhysBones,
  materials) happens on it.
- **Every variant is a derived root**: a colorway, a lighter build, or a separately
  prepared Android build. `variants.json` says how each one differs from its source (drop objects,
  switch objects, swap materials, set blendshapes, remove toggles). *Rebuild* deletes
  the variant root and makes it again from the source. Variant roots are never edited
  by hand; the next rebuild would erase it.
- **Each root keeps its own blueprint id.** A rebuild restores the id the variant
  already had, never inherits the source's id, and refuses to create two roots with one
  id (they would publish over each other). Ids are also recorded in `variants.json` so
  deleting a root by accident does not lose one.
- **Quest/Android pairing.** Convert the mobile root yourself. TailorRush fits PC avatars
  and can pair a separately prepared Android root with its PC blueprint via `platform_pair_of`.
  Publish the PC root, rebuild the mobile root with the shared ID, switch the build target
  to Android, and publish that root. Quest conversion is planned.

Why not the alternatives:

- *Separate projects per variant*: every later fix has to be repeated in every project.
- *Everything as in-avatar toggles*: every colorway's textures stay in memory and in the
  download, and VRChat's performance rank counts disabled objects and material slots
  too. Only genuine absence makes a variant lighter.

What reaches variants without a rebuild: mesh data of a re-imported model file (the
roots share the asset). Everything else (objects, toggles, materials, PhysBones) needs
*Rebuild All*.

Keep extra roots **inactive** while you work (new variant roots are created inactive):
every active avatar root makes entering play mode slower. Prefer editor-side checks
(*Build Stats*, VRCFury's editor test copy) over play mode.

## Step by step

1. **Commit the project** (local git). Rebuilds replace GameObjects; git is the undo.
2. Copy `examples/variants/variants.example.json` to `Assets/AvatarPipeline/variants.json`.
   Set `main_root` to your avatar root's name and describe the variants.
3. *(Colorways)* Copy `examples/variants/colorways.example.json` to
   `Assets/AvatarPipeline/colorways.json`, point the families at the texture folders,
   unlock the worn Poiyomi materials, then run **Colorways > Generate Materials And
   Update Spec**. This writes the materials and one variant per colorway.
4. Run **Validate Spec**. It checks the spec against the scene (names, sources, pairs,
   blueprint ids) and changes nothing.
5. Run **Rebuild All**. One console line per operation; fix every ERROR, read the
   WARN lines. The scene is saved.
6. Check the result: **Audit > Placement Audit**, **Audit > Report Bad Bounds** (then
   **Fix Bad Bounds** on the main root if needed, and rebuild), **Audit > Build Stats
   (Selected Root)** on a variant for the real post-build rank, **Audit > Avatar
   Inventory** for a JSON overview, and **Audit > Variant Colliders** after any collider
   change (see [Variant Colliders](#variant-colliders)).
7. Run [the blueprint checks below](#uploads), then publish the selected variant yourself
   from the SDK Builder. For a new variant, run **Capture Blueprint IDs From Scene** afterwards.
8. After changing the main root: **Rebuild All**, check, upload the variants you want.

## Menu items

All under `Tools/Avatar Pipeline/Variants/`.

| Menu item | What it does |
|---|---|
| Rebuild All | Rebuilds every variant in `variants.json`, saves the scene. |
| Rebuild Selected | Rebuilds the variants whose roots are selected in the Hierarchy. |
| Rebuild By Name... | Small window listing the variants with a Rebuild button each. |
| Validate Spec | Checks spec and scene, changes nothing. |
| Capture Blueprint IDs From Scene | Records ids that variant roots carry (for example after a manual upload) into the spec. |
| Colorways/Generate Materials | Creates or refreshes colorway materials from `colorways.json`. |
| Colorways/Generate Materials And Update Spec | The same, then adds or updates one variant per colorway. |
| Colorways/Render Colorway Sheet | Renders the main root and every variant that swaps materials, front and back, with VRCFury's in-game resting state applied to temporary copies; writes tiles, `colorway_sheet.png` and `sheet.json` under `Library/AvatarPipeline/colorway-sheet/<root>/`. Needs graphics. |
| Audit/Placement Audit | Reports far-away bounds, null or foreign bones, null root bones, misplaced static meshes. |
| Audit/Report Bad Bounds | Lists skinned meshes whose culling bounds sit far from the hips. |
| Audit/Fix Bad Bounds | Recomputes those bounds from the baked mesh and saves the scene. |
| Audit/Build Stats (Selected Root) | Builds a throwaway copy and logs the SDK performance rating per category, the built menu's size and the parameter cost. |
| Audit/Avatar Inventory | Writes `Library/AvatarPipeline/inventory/<root>.json` for every root. |
| Audit/Variant Colliders | Colliders far from their own bone on every root; colliders and chains on derived roots that differ from their source root (see [Variant Colliders](#variant-colliders)). Changes nothing. |
| Audit/Align Variant Colliders | Copies collider fields from the source root where a variant's collider position is 5 cm or more off (the staging-offset defect); never touches transforms; saves the scene. |
| Audit/Render Queue Audit | Per root: alpha-blended queue ties, depth writers above 2500 (missing from world AO), a depth writer drawing after see-through cloth, self-overlapping sheer meshes, alpha blends at the geometry queue, cutouts saved at 2000. Changes nothing. |
| Audit/Render Queue Auto Ladder (Dry Run) | Plans the minimal fix on the main root: lifts alpha blends parked at or below 2000 to 3000, moves plain cutouts saved at 2000 or below to 2450, breaks ties by distance to the body (+5 per layer, vendor ladders kept), and carries the queues to every root by slot. |
| Audit/Render Queue Auto Ladder (Apply) | The same, written to the `.mat` files (commit first). |
| Render Lab/Run Default Spec | Runs `Assets/AvatarPipeline/renderlab.json`. While it runs, the root's renderers sample the rig ambient instead of baked light probes. |

## Batch entry points (-executeMethod)

Every entry point accepts `-scene Assets/<path>.unity` (otherwise the scene Unity opened
is used), ends with a `[AVATAR_PIPELINE] DONE {json}` or `[AVATAR_PIPELINE] ERROR: ...`
line and exits with 0 or 1. Run them with `-batchmode -logFile <file>` and read the log.

| Method | Flags |
|---|---|
| `AvatarPipeline.Variants.VariantRootBuilder.RunBatch` | `-variantSpec <path>`, `-variant "<name>"` (repeatable, default all), `-validateOnly` |
| `AvatarPipeline.Variants.ColorwayMaterials.RunBatch` | `-colorwayConfig <path>`, `-variantSpec <path>`, `-updateSpec` |
| `AvatarPipeline.Variants.PlacementAudit.RunBatch` | `-root "<name>"` (repeatable, default all) |
| `AvatarPipeline.Variants.BoundsFix.RunBatch` | `-root "<name>"` (repeatable), `-fix` (default: report only) |
| `AvatarPipeline.Variants.BuildStats.RunBatch` | `-root "<name>"` (repeatable, default all), `-statsMode auto\|vrcfury\|ndmf\|scene` |
| `AvatarPipeline.Variants.AvatarInventory.RunBatch` | `-root "<name>"` (repeatable, default all) |
| `AvatarPipeline.Variants.MaterialRenderLab.RunBatch` | `-renderSpec <path>`; needs graphics, so no `-nographics` |
| `AvatarPipeline.Variants.VariantColliderAudit.RunBatch` | `-root "<name>"` (repeatable, default all), `-source "<name>"` (default from `variants.json`, else "Name [Variant]" -> "Name"), `-apply` (default: report only; aligns and saves) |
| `AvatarPipeline.Variants.QueueAudit.RunBatch` | `-queueMode audit\|autoladder\|ladder` (default audit), `-root "<name>"` (repeatable for audit; the main root for the ladders), `-bodyMesh <name>`, `-queueLadder "Mat=3010;Other=3020"`, `-apply` (default: dry run) |
| `AvatarPipeline.Variants.ColorwaySheet.RunBatch` | `-variantSpec <path>`, `-sheetOut <dir>`, `-sheetHide "BaseLayer,Prop"`, `-sheetViews front,back` (also left, right, threequarter), `-variant "<name>"` (repeatable); needs graphics, so no `-nographics` |

Uploads have no batch entry: VRChat uploads need an interactive, signed-in editor.

## Scripting and Unity MCP

Static methods for `execute_code` (fully qualified, for example
`return AvatarPipeline.Variants.VariantRootBuilder.RebuildAll();`). Each returns a short
summary string and logs the same sentinel lines as the menu. None of them opens a modal
dialog.

| Method | Over Unity MCP |
|---|---|
| `VariantRootBuilder.RebuildAll(specPath = null)` / `RebuildByName(name, specPath = null)` / `RebuildSelected(specPath = null)` / `Validate(specPath = null)` | Safe. A large rebuild can outlast the call timeout and still finish; read the console before retrying (a retried rebuild is harmless, it is idempotent). |
| `BlueprintGuard.CaptureFromScene(specPath = null)` | Safe. |
| `ColorwayMaterials.Generate(configPath = null, updateSpec = false, specPath = null)` | Safe. |
| `PlacementAudit.Run(rootName = all)` / `BoundsFix.Run(fix, rootName = all)` / `AvatarInventory.Dump(rootName = all)` | Safe. |
| `BuildStats.Measure(root, mode = "auto")` | Prefer the open editor. It tries VRCFury's editor test copy, then the NDMF bake, then reports scene metrics. VRCFury can lock Poiyomi materials, and third-party hooks can show dialogs. Use SDK Builder for validation. |
| `MaterialRenderLab.Run(specPath)` | Safe; many images can outlast the call timeout and still finish. |
| `VariantColliderAudit.Report()` / `Align()` | Safe. Report changes nothing; Align fixes staging-offset colliders on derived roots and saves the scene. |
| `QueueAudit.Audit(rootName = all)` / `AutoLadder(rootName = null, apply = false, bodyMesh = null)` / `ApplyLadder(spec, rootName = null, apply = false)` | Safe. The main root comes from the argument, else `main_root` in `variants.json`, else the args file's `avatar_root_name`, else the only root; the body mesh from the argument, `-bodyMesh`, the args file or the active profile, else `Body`. Apply writes only the materials it changes (`SaveAssetIfDirty`). |
| `ColorwaySheet.Render(specPath = null, outDir = null, hide = null, views = null, variants = null)` | Safe; the open scene is never touched (preview scene, in-memory material copies). A long sheet can outlast the call and still finish; read the DONE line. `python tools/run.py colorway_sheet stitch <dir>` labels and crops it. |

## Console output

- `[AVATAR_PIPELINE] VARIANTS <tool> ...` one line per operation or stat
- `[AVATAR_PIPELINE] VARIANTS WARN <tool> ...` skipped or suspicious, the run continues
- `[AVATAR_PIPELINE] VARIANTS ERROR <tool> ...` an operation failed
- `[AVATAR_PIPELINE] DONE {"tool":"variants.<tool>",...}` the run finished
- `[AVATAR_PIPELINE] ERROR: variants.<tool>: <message>` the run failed

Every message is a single line (the Unity MCP console bridge truncates multi-line entries).

## Uploads

Run **Validate Spec** and confirm the selected root's Pipeline Manager has the expected ID.
Leave it blank for a new test avatar. Resolve ID conflicts before building. A PC and Android
pair is the only case that shares an ID. Check that the active build target matches the root.

Use the VRChat SDK Builder to run **Build & Test** and review the results. The user then
chooses **Private** for a test avatar and clicks **Build & Publish**. Save the scene after
the SDK confirms the upload. Use **Capture Blueprint IDs From Scene** to record a new variant's
ID in the spec before the next rebuild. See the
[upload playbook](../../../../docs/playbooks/upload-and-blueprints.md) for more checks.

## Variant Colliders

PhysBone collider fields (position, rotation, radius, height) live in the space of their
bone. A tool that computed them from scene world coordinates on roots staged side by side
baked the staging offset into every variant: the scene looked right, and after upload each
colorway walked through its own skirt
([material-variants-and-colorways.md](../../../../docs/playbooks/material-variants-and-colorways.md#derived-variant-roots-in-one-scene)).
**Audit > Variant Colliders** checks:

- every root: colliders whose centre sits more than 0.5 m from their own bone;
- each derived root against its source: the same collider (by path) with a position field
  5 cm or more off (fixed by **Align Variant Colliders**), 0.5 mm to 5 cm off (reported
  only), or a different rotation, radius, height, shape or insideBounds;
- each derived root against its source: the same PhysBone chain bound to different
  colliders or with a different radius, travel, pull or gravity (reported only; colorways
  should swing like their source).

The source of each derived root comes from `-source`, else `variants.json`, else the naming
convention "Name [Variant]" -> "Name". Align copies position, rotation, radius, height,
shape and insideBounds from the source collider and never touches transforms.

## Known limits

- **Queue Audit reads render state from saved material values.** A shader without
  `_SrcBlend`/`_DstBlend` is classified by its RenderType tag and queue. Ties count only between
  different renderers; one material drawn by several renderers is reported, not fixed.
- **Colorway Sheet poses arms from the humanoid bones** (62 degrees below horizontal from any
  rest pose) and frames every column with the main root's bounds; avatars without a humanoid
  Animator render in their rest pose.

- **Build Stats ratings in batch mode.** If the public SDK calculator fails in batch,
  Build Stats falls back to raw counts. Review the output's measurement source and use
  the SDK Builder for a local validation build.
- **Placement Audit reports intentional offsets too.** A prop that is placed away from the
  body on purpose (a held or world-dropped item) is flagged; read the path before fixing.
- **Colorways need unlocked materials.** Vendor materials that ship locked (pre-built
  "optimized" shaders) are skipped; unlock or rebuild them on the installed shader first.

## Patterns not shipped in v1

These worked in practice and are described generically for a later version:

- **Lighter PC root from a drop table.** Beyond `drop`: bake the rest state of dropped
  default-on toggles into the copy, cap PhysBone chain depth through `ignoreTransforms`,
  prune colliders, strip unused submeshes into generated mesh assets, pre-combine meshes
  that share a material, and let an optimizer merge the rest onto a new empty renderer
  (never onto the body renderer itself).
- **Quest/Android conversion pipeline.** Build the mobile variant from the lighter root,
  convert it with VRCQuestTools, atlas materials after conversion, bake colour
  adjustments into the converted textures (mobile shaders ignore them, and there is no
  cutout), and rate it with the mobile performance limits.
- **Decimated twin with a mesh swap.** For every skinned mesh, swap in the same-named
  mesh from a decimated model file, rebuild the bone array by bone name, keep blendshape
  weights by name and report any null bone. Generated mesh assets shared by several roots
  are reused, never deleted and recreated, or the other roots lose their mesh.
- **Menu regrouping.** Rename VRCFury toggle menu paths from a table, add action-less
  duplicates on a shared global parameter to show one control in two menus, reorder
  menus, and add actions as fresh instances (never duplicated serialized references,
  which share one object and corrupt the original).
