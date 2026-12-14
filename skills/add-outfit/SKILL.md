---
name: add-outfit
description: Put a purchased outfit on the user's VRChat avatar - unpack the download, probe the rigs, fit in Blender (full automatic Elastic Clothing Fit + Robust Weight Transfer, or the graft flow that keeps the vendor's weights and bone chains), review renders, wire it in Unity (FBX import, bone rebind, vendor materials, VRCFury toggles, PhysBones), check the look and performance, and hand off to a private upload. Use when the user says "add outfit", "fit this outfit", "put <outfit> on my avatar", or hands over an outfit archive, FBX, or store download.
---

# Add an outfit

`${CLAUDE_PLUGIN_ROOT}` is this plugin's folder. Python entry point:
`python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" <module> ...`.

Read the playbook for a stage before doing that stage for the first time in a session:
`${CLAUDE_PLUGIN_ROOT}/docs/playbooks/` - `acquire-and-import.md`, `blender-fitting.md`,
`weights-and-bones.md`, `unity-project-setup.md`, `vrcfury-scripting.md`,
`poiyomi-materials.md`, `physbones.md`, `qa-and-verification.md`, `working-with-claude.md`.
The tool manuals are `tools/blender/README.md`, `tools/blender/fit/README.md` and
`tools/unity/README.md` under the plugin root.

## Ground rules

- **The user approves appearance changes.** Show options for fit, garment pieces and colours.
  Measure and verify the changes.
- **Never modify the base.** Blender work writes new `.blend`/`.fbx` files; Unity work
  happens in a clone or in a project the user explicitly chose (never the profile's base
  project in place).
- **Probe, then build; render between steps.** Numbers first, then look at the images.
- **Commit before risky Unity steps** if the project is a git repo (see `tools/backup/`).
- **Never upload from this skill.** Finish at "ready to upload" and hand off to `upload`.

## Careful mode

Use careful mode for the first outfit. Replace the example names before pasting this prompt.

```text
Fit ExampleOutfit to ExampleBase in careful mode. Keep my original download and use
a new Unity project copy. Probe first and save a Blender checkpoint before edits.

Stop and ask for my explicit yes separately before each of these steps:
1. Reweighting the outfit.
2. Exporting the fitted FBX.
3. Wiring the outfit in Unity.
4. Applying colliders. Show me the collider audit first.
5. Preparing to publish. Show me the target avatar and the intended Private visibility.

At each stop, show me the input, destination and proposed change. Wait for my yes
before starting that step. Use individual tools so these stops stay separate.
Hand off to the upload skill only after I approve. I'll publish it from the SDK Builder.
```

The one-shot `python tools/run.py pipeline` command runs the selected stages straight through.
`run_blender` also combines fitting, reweighting and export. Use staged tools for approval stops.

## 0. Preconditions

```powershell
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" doctor
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" profiles show
```

No active profile, or FAIL lines -> run the `setup` skill first. Require `vpm_vrcfury` PASS
before wiring outfit toggles. Several profiles -> ask
which avatar the outfit is for, then `profiles use <Name>`.

Ask where the result should live:
- **clone** (default): a new project `<projects root>/<naming template>` copied from the base.
- **in-place**: an existing avatar project that collects outfits as toggles (`--project`).
  If it holds several avatar roots, get the root name for `--avatar-root`.

## 1. Acquire

```powershell
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" prep "<archive path or name substring>" --name ExampleOutfit
```

Set `AVATAR_PIPELINE_LIBRARY` in your shell to choose a writable outfit library.
Prep copies the download there (default `~/Documents/AvatarPipeline/outfits`),
extracts it and picks the largest FBX. Use `--move` only when the user asks to move the original.
Companions are always copied. For a two-package outfit, run prep for each piece
with a distinct name, such as `ExampleTop` and `ExampleBottom`. Probe each
FBX, graft the two pieces in sequence, then pass both original FBXs with
repeatable `--vendor-fbx` flags to the paired layer audit. Follow the
[two-package walkthrough](../../docs/when-it-fails.md#two-separately-bought-pieces)
for the combined fit, export, and Unity preparation.
Check the pick: vendors often ship one FBX per supported base. Choose the variant rigged
to the user's base family when there is one. Inspect companion `.unitypackage` files
(materials, textures, PhysBone presets) with
`python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" unitypackage_inspect <pkg> --json`.
Review the skipped candidates and the archive's extracted contents. Ask the user when a package's
identity is unclear. Rerun prep with `--companion "<confirmed package path>"` to select it. Strip any
bundled shader install first. Confirm the asset terms before the agent opens any asset or preview.
If permission is unclear or restricted, ask the user to inspect local previews and provide
only unrestricted reports.

## 2. Probe and pick the fit style

```powershell
& "<blender.exe>" --background "<base.blend>" --python "${CLAUDE_PLUGIN_ROOT}/tools/blender/probes/probe_bone_alignment.py" -- --fbx "<outfit.fbx>" --armature "Armature" --body-mesh "Body"
```

Use the profile's names. Then decide with the user (the playbook has the full table):

| Probe says | Garments | Style |
|---|---|---|
| Shared bones within millimetres, or a uniform few-cm offset | anything, especially flowy, flared, winged, layered | **Graft flow** (`tools/blender/fit/`), keeps vendor shapes, weights and bone chains |
| Bones disagree in proportion / different body | tight clothes (tops, bodysuits, pants) | **Full automatic fit** |
| Unsure, or the user wants to shape by hand | any | **Checkpoint + automatic variant** (both files, compare) |

## 3. Blender

**Careful mode.** Create the checkpoint with `checkpoint_pipeline.py --checkpoint-only`
using the [checkpoint command](../../tools/blender/README.md) and omit `--checkpoint-fbx`.
This keeps the vendor weights and saves the checkpoint without running the automatic variant
or exporting. Review the clothed fit with the user. If fit changes are needed, work on the
checkpoint with Blender's tools and save a new `.blend`. Wait for approval to reweight, then
use the applicable staged weight tool below or reweight manually and save a separate
checkpoint. Show the resulting weight and pose checks. After a separate approval, run
[export_fbx.py](../../tools/blender/fit/README.md) on the reviewed checkpoint.

**One-shot automatic Blender fit.** This command fits, reweights and exports
together. Add `--no-previews` to skip rendering. Excessive burial or deep
crossings return an error and leave a diagnostic blend. Use the
[clipping troubleshooting entry](../../docs/when-it-fails.md#automatic-fit-rejected)
to measure the rest fit and choose a staged graft. Stop before Unity when the
fit errors or the export re-import fails.

```powershell
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" run_blender ExampleOutfit "<fbx_path printed by prep>" --style auto
```

**Graft flow**: run the tools in `tools/blender/fit/` in order, one checkpoint `.blend` per
step, each as
`& "<blender.exe>" --background "<previous step>.blend" --factory-startup --python "${CLAUDE_PLUGIN_ROOT}/tools/blender/fit/<tool>.py" -- <args>`
(arguments and examples per tool in `tools/blender/fit/README.md`):

`graft_outfit` -> `audit_vendor_baseline` + `audit_shape_fidelity` (against the vendor's own
fit) -> `conform_body_key` (only when the body is a reshaped stock body) ->
`restore_from_vendor` / `seat_shoes` (re-rested toes, shoe insoles) -> `rig_static_pieces`
(unrigged props) -> `render_fit_sheet` + `audit_fit` -> `pushout_clearance` -> `audit_layers`
(+ `layer_pushout` / `unpush_covered`) -> `harmonize_weights` / `rebind_region_weights`
(chest garments weighted to a bone the body doesn't use) -> `pose_clip_audit`
(+ `pose_bake_clearance`) -> `propagate_shape_keys` (heels and body keys) -> `export_fbx`.

Read each step's `[AVATAR_PIPELINE] REPORT` numbers (the README says which matter) before
moving on. In the graft report, check `rest_deviation_weighted_mm` and
`rerest_trigger_weighted` (a finger or toe tripping the re-rest: build a `--no-rerest` graft
too and let the vendor-baseline audit choose) and `unweighted_verts`. Rerun the two vendor
audits after every step that moves geometry, and re-export from an older `.blend` only after
`compare_fbx_meshes` shows it still matches the live FBX.

**Review before Unity:**
- Full automatic fit: a non-empty `fit_unchanged` in the DONE payload means Elastic Clothing
  Fit did not move that mesh (it can report success headless and change nothing); a
  non-empty `single_bone_meshes` means a garment is rigid to one bone. Treat either as a
  failed fit.
- A fit that "looks wrong" is diagnosed against the vendor's own fit first
  (`docs/playbooks/blender-fitting.md`, "Diagnose against the vendor's own fit"), not by
  tuning push-out.
- In `pose_clip_audit`, check `achieved` (the pose reached its label) before trusting
  `motion`, `triangle_intersections` and `max_stretch`; the numbers flag candidates, renders decide
  (`docs/playbooks/qa-and-verification.md`, "Strain screens").
- For assets and previews cleared for AI review, open the renders and inspect them. Use clay
  for fit and shaded views for materials. Red body showing through cloth indicates clipping.
- Otherwise, have the user inspect the local images and describe the findings without
  sending restricted materials. Ask for their approval before proceeding in careful mode.
- An exported FBX must re-import with the armature plus outfit meshes and **no body mesh**;
  the tools verify this, don't skip their verdict.
- Winged or floaty outfit tipped onto its back -> rerun with `--no-orient-rotation`.

## 4. Unity

Prepare the project (clone or in-place, installs the editor scripts, writes the args file):

```powershell
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" unity_runner ExampleOutfit "<fitted.fbx>" --mode clone --avatar-root "MyAvatar"
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" unity_runner ExampleOutfit "<fitted.fbx>" --mode in-place --project "<project>" --avatar-root MyAvatar
```

Add `--graft-new-bones` when the FBX carries grafted vendor chains.

Then run the wiring, **either** headless (the project must not be open in Unity):

```powershell
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" run_unity ExampleOutfit "<project>"
```

To change the saved root, correct `avatar_root_name` in `Library/AvatarPipeline/outfit_args.json` before wiring. An explicit `--avatar-root` must match it. Add `--graphics` for thumbnail capture.

Without `--graphics` Unity runs `-nographics`: faster, but the upload thumbnail is skipped (a
`WARN` line). Add `--graphics` when the avatar will be published for the first time. A first
run on a fresh clone imports the whole project; expect several minutes.

**or** live through Unity MCP with the project open: execute the menu item
`Tools/Avatar Pipeline/Pipeline/Run From Args`, then read the console for
`[AVATAR_PIPELINE] DONE {...}` or `[AVATAR_PIPELINE] ERROR: ...`. Only call menu items the
Unity README marks MCP-safe; dialogs freeze the bridge.

After prep, `python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" pipeline --name ExampleOutfit --skip-prep`
runs automatic fit and Unity together. In careful mode, continue with individual commands and approvals.

**Follow-ups, as the outfit needs them** (all in the playbooks):
- Materials look wrong or edits do nothing -> `unlock-mats` first, then fix bindings.
- Grafted vendor chains need PhysBones: copy a tuned template and set `endpointPosition` on
  leaf chains (`physbones.md`), before the collider pass below.
- Heels: one toggle shows the shoes and sets the body's foot-angle blendshape (leave it on in both
  states if the base rests on it). No armature lift by default (it moves the view); offer a lift
  only if the user asks. Heeled shoes can sit below the floor without a lift
  (`blender-fitting.md`, "Heels").
- Body poking through: fix the fit first; hiding body regions with UV tile discard only
  where the cloth provably covers them.
- Colour options or variant avatars -> `material-variants`.
- A re-exported base FBX with changed bones -> `Tools/Avatar Pipeline/Cleanup/Repair Bone Bindings`.

**Then, on every outfit** (save the scene first and get approval before applying in careful mode):
- **Body colliders on the outfit's PhysBone chains.** Execute
  `Tools/Avatar Pipeline/PhysBones/Garment Colliders/Audit` and read the chain lines, then
  `Tools/Avatar Pipeline/PhysBones/Garment Colliders/Apply` and
  `Tools/Avatar Pipeline/PhysBones/Garment Colliders/Verify`: it must end with 0 missing thigh
  bindings and 0 moving points inside a bound collider at rest. It never removes bindings and
  skips the base's chains (from its PhysBone snapshot) and anything in `skip_chains`
  (`Assets/AvatarPipeline/GarmentColliders/config.json`); add chains the user tuned by hand
  there. Use **Apply and Retune Stiff Chains** only when the user has not tuned the outfit's
  chains.
- **Render queues.** `return AvatarPipeline.Variants.QueueAudit.Audit();` lists alpha-blend
  ties per root and changes nothing. Fix ties with the auto ladder (dry run first,
  `material-variants` skill "Render queues"). A depth-writing face above 2500 or a
  self-overlapping sheer mesh is the user's call, with renders.

## 5. Verify, record, hand off

```powershell
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" look_sheet ExampleOutfit
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" state append ExampleOutfit unity_wired --unity-project "<project>"
```

For an in-place project, add `--project "<project>"` to `look_sheet`. Close the project before
running `look_sheet`, `colorway_sheet render` or the optional motion study in batch.

- Generate the Unity look sheet under simulated lighting. Open its images only if the
  asset terms permit AI review. Otherwise hand the local sheet to the user.
- Run the post-wire checks in the PhysBones playbook and verify movement and clipping manually.
  The [motion study](../../tools/blender/motion/README.md) is optional and compile-checked only
  on the Unity side. Read per-pose results and `WALK` findings even when the judge passes.
  Compare fitted colliders and firmer settings with the user before changing garment motion.
- Check performance rank and toggles. `AvatarPipeline.Variants.BuildStats.Measure("<root>", "auto")`
  reports which local measurement path it used. Report the built collider and collision-check
  counts when available. Use the SDK Builder for validation.
- If the outfit has colorways, prepare a local review sheet and apply the same AI-use check:
  `python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" colorway_sheet render ExampleOutfit --hide "<base layer to hide>"`
  (or `return AvatarPipeline.Variants.ColorwaySheet.Render();` in an open editor, then
  `python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" colorway_sheet stitch "<project>/Library/AvatarPipeline/colorway-sheet/<root>"`). It shows
   the VRCFury toggle defaults in Unity. If shoes that came with the outfit are missing,
   ask the user whether they should default on.
- Tell the user what remains. Open the project, check in play mode or a VRCFury test copy,
  unlock materials afterwards and save the scene. Follow the `upload` skill for the checks,
  then hand off to the user to publish in the SDK Builder.
