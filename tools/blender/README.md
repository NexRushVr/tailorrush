# Blender scripts

Headless Blender side of the outfit pipeline: take a purchased outfit FBX, put
it on your base avatar, and export an FBX that Unity can attach under the
avatar. Everything runs with `blender --background` (or over a Blender MCP
connection) and reports through the repo's console sentinel.

| Script | What it does |
|---|---|
| `outfit_pipeline.py` | The library. Every stage is a function you can call on its own: import, align, orient, Elastic Clothing Fit, re-parent, weight transfer, fit-to-body, clipping check, export, preview renders. `run_pipeline()` chains them into the full automatic fit. |
| `outfit_pipeline_cli.py` | Command-line wrapper for `run_pipeline()` (full automatic fit). |
| `checkpoint_pipeline.py` | Checkpoint graft: keep the vendor's weights, graft the vendor's extra bones onto your armature, no fitting. By default also runs the full automatic fit as a second, disposable variant; `--checkpoint-only` skips that. |
| `probes/probe_environment.py` | Blender version, scene objects, body-mesh candidates, which fit/weight add-ons are registered, add-on versions, Blender MCP state. |
| `probes/probe_base.py` | "Is my base .blend usable?" Checks the named body/armature/face, body vertex groups vs bones, humanoid bone lookups, add-ons. |
| `probes/probe_base_bones.py` | Sorted bone names of the open .blend (all armatures or one). |
| `probes/probe_fbx_flags.py` | Tries 10 FBX import flag combinations on an FBX that fails to import. |
| `probes/probe_fbx_in_base.py` | Imports an FBX inside the base .blend with name-collision workarounds. |
| `probes/probe_bone_alignment.py` | "Will this vendor rig align with my base?" Exact-name offsets, humanoid alias matches and a scale estimate from available torso or limb anchors. |
| `fit/` | The per-outfit graft flow that keeps vendor geometry and weights, plus the audits that compare a port with the vendor's own fit, conform to a reshaped body, layer, weight-rebind and duplicate-shell tools. Manual: [fit/README.md](fit/README.md). |
| `motion/` | Audits of PhysBone motion studies captured in Unity. Manual: [motion/README.md](motion/README.md). |

`tools/dev/blender-smoke-test.ps1` exercises the fit pipeline, probes and staged fit tools
on a synthetic avatar (see [Smoke test](#smoke-test)).

## Requirements

- Blender 4.5 LTS or 5.0 for the headless pipeline. Use the same version to author
  the base .blend and run the pipeline. The release smoke check uses 5.0.1.
- Optional add-ons, installed and enabled in that Blender version:

| Add-on | Used for | Without it |
|---|---|---|
| [Elastic Clothing Fit](https://github.com/VRC-Staples/Elastic-Clothing-Fit) (module `elastic_fit`, operator `efit.fit`; tested 1.0.6) | Shrink-wraps each garment onto the body in the full automatic fit. | The full pipeline prints `[AVATAR_PIPELINE] WARN: Elastic Clothing Fit add-on not found ...` and continues without the fit (alignment, weight transfer and fit-to-body still run). |
| [Robust Weight Transfer](https://jinxxy.com/SentFromSpaceVR/robust-weight-transfer) (module `robust-weight-transfer`, operator `object.skin_weight_transfer`; tested 1.1.8) | Copies skin weights from the body to each garment, with inpainting. | Prints a WARN and uses Blender's built-in Data Transfer (vertex group weights, nearest face interpolated). |

The checkpoint graft needs neither add-on. Robust Weight Transfer ships compiled
Python dependencies for one Python version, so a Blender with a different
bundled Python may need them reinstalled. The pipeline also monkey-patches two
private Elastic Clothing Fit functions (`_efit_create_proxy`,
`_efit_create_hull_proxy`) because the add-on's own versions fail when driven
from a script; a future add-on update can rename them, in which case the patch
is skipped and fits may fail with "Could not create proxy mesh".

Headless runs load the add-ons enabled in your Blender preferences, the same as
the GUI. Add `--factory-startup` before the `.blend` to run without any
add-ons.

## Assumptions

- **Base `.blend`:** one armature and one skinned body mesh (optionally a face
  mesh). Pass their object names with `--body-mesh`, `--armature` and
  `--face-mesh` (defaults `Body`, `Armature`, `Face`). No script assumes the
  default names; the profile's `blender_body_mesh` / `blender_armature` /
  `blender_face_mesh` are what the orchestrator passes.
- **Bone names:** the vendor's rig and your base use the same humanoid bone
  names (`Hips`, `Spine`, `Chest`, `Neck`, `Head`, `LeftUpperLeg`, ...).
  Alignment and the checkpoint graft match bones by exact name. Preview region
  shots and `chest_clearance_pass` resolve bones through a synonym table
  (`hips`/`pelvis`, `chest`/`upperchest`/`spine2`, `leftfoot`/`foot.l`, ...).
- **Orientation:** the avatar faces **-Y** with +Z up, in metres, which is how a
  Unity-style humanoid FBX imports into Blender (Blender's front view looks
  along +Y at the face). Preview camera names (`front`, `back`, `side` = +X,
  `left` = -X) and the chest band's "in front" test rely on it; the avatar's
  right is -X.
- **Your base is never modified.** Both pipelines open the base and immediately
  Save As the output `.blend`.

## Full automatic fit vs checkpoint graft

| | Full automatic fit (`outfit_pipeline_cli.py`) | Checkpoint graft (`checkpoint_pipeline.py --checkpoint-only`) |
|---|---|---|
| Geometry | Aligned, oriented, shrink-wrapped by Elastic Clothing Fit, pushed out of the body | Aligned and oriented only; the vendor's shape is untouched |
| Weights | Vendor weights cleared; rebuilt from your body (Robust Weight Transfer or Data Transfer) | Vendor weights kept |
| Vendor-only bones (skirt, sleeve, tail, chest chains) | Dropped: those parts lose their physics | Grafted onto your armature so they stay drivable |
| Bind pose in Unity | Matches your skeleton (weights come from your body) | The vendor's; only correct when the vendor's base rests like yours |
| Pick it for | Body-hugging clothes (tops, bodysuits, pants, leggings) when you want a ready-to-wire FBX | Flared, flowy, layered or winged outfits the fitter would crush; or when you want to fit and weight by hand |

Shrink-wrap fitting pulls every vertex toward the nearest body surface: skirt
cones collapse onto the legs and wings get mangled. For those, use the
checkpoint and fit by hand. The checkpoint keeps the vendor's bind pose, so an
outfit rigged for a base that rests differently (taller, or rotated) will sit
wrong in Unity even though the Blender preview looks fine (a mesh at rest always
renders where it was modelled). Treat the checkpoint as a starting point for
manual fitting and weighting, and check the posed avatar in Unity before
trusting it.

Running `checkpoint_pipeline.py` without `--checkpoint-only` gives you both: the
checkpoint `.blend` to work on and an automatic-fit `.blend`/`.fbx` to compare
against or cherry-pick from.

## Command lines

Run these in Windows PowerShell from the repo or plugin root. Substitute the executable,
files and object names for your avatar. Blender arguments come before `--` and script
arguments follow it. Add `--face-mesh "FaceObject"` if the base has a separate face mesh.

```powershell
$blender = "<full path to blender.exe>"
$baseBlend = "D:\Avatars\ExampleBase.blend"
$outfitFbx = "D:\Outfits\ExampleOutfit.fbx"
$output = "D:\Outfits\fitted"
```

Full automatic fit:

```powershell
& $blender --background "$baseBlend" --python "tools/blender/outfit_pipeline_cli.py" -- `
    --outfit-name "ExampleOutfit" --fbx "$outfitFbx" --base-blend "$baseBlend" `
    --out-blend "$output\ExampleBaseExampleOutfit.blend" --out-fbx "$output\ExampleBaseExampleOutfit.fbx" `
    --body-mesh "Body" --armature "Armature"
```

Checkpoint graft only. Its optional FBX is **unverified**. Check it separately
with `export_fbx.py --verify-existing` against the checkpoint before using it
in Unity. Use fresh names for every output.

```powershell
& $blender --background "$baseBlend" --python "tools/blender/checkpoint_pipeline.py" -- `
    --outfit-name "ExampleOutfit" --fbx "$outfitFbx" --base-blend "$baseBlend" `
    --checkpoint-blend "$output\ExampleOutfit_checkpoint.blend" `
    --checkpoint-fbx "$output\ExampleOutfit_checkpoint.fbx" `
    --checkpoint-only --body-mesh "Body" --armature "Armature"
```

Checkpoint plus the automatic variant:

```powershell
& $blender --background "$baseBlend" --python "tools/blender/checkpoint_pipeline.py" -- `
    --outfit-name "ExampleOutfit" --fbx "$outfitFbx" --base-blend "$baseBlend" `
    --checkpoint-blend "$output\ExampleOutfit_checkpoint.blend" `
    --automated-blend "$output\ExampleOutfit-automated.blend" `
    --automated-fbx "$output\ExampleOutfit-automated.fbx" `
    --body-mesh "Body" --armature "Armature"
```

Probes (add `--out "<report.json>"` to write the report to disk):

```powershell
& $blender --background --python "tools/blender/probes/probe_environment.py"
& $blender --background "$baseBlend" --python "tools/blender/probes/probe_base.py" -- `
    --body-mesh "Body" --armature "Armature"
& $blender --background "$baseBlend" --python "tools/blender/probes/probe_base_bones.py" -- `
    --armature "Armature"
& $blender --background --python "tools/blender/probes/probe_fbx_flags.py" -- --fbx "$outfitFbx"
& $blender --background --python "tools/blender/probes/probe_fbx_in_base.py" -- `
    --base-blend "$baseBlend" --fbx "$outfitFbx" --armature "Armature"
& $blender --background "$baseBlend" --python "tools/blender/probes/probe_bone_alignment.py" -- `
    --fbx "$outfitFbx" --armature "Armature" --body-mesh "Body"
```

### Arguments

| Flag | Scripts | Meaning |
|---|---|---|
| `--outfit-name` | both pipelines | Name used for preview folders and the result. |
| `--fbx` | both pipelines, probes | The vendor outfit FBX. |
| `--base-blend` | both pipelines | Your base `.blend` (opened, never written). |
| `--out-blend`, `--out-fbx` | full fit | Outputs. |
| `--checkpoint-blend`, `--checkpoint-fbx` | checkpoint | Checkpoint outputs; the FBX is optional. |
| `--automated-blend`, `--automated-fbx` | checkpoint | Automatic-fit variant outputs; required unless `--checkpoint-only`. |
| `--checkpoint-only` | checkpoint | Skip the automatic-fit variant. |
| `--style` | both pipelines | `auto` (from outfit-name keywords), `default`, `preserve_shape`, `tight` or `loose`. Only affects the elastic fit and the fit-to-body offset. |
| `--body-mesh`, `--armature`, `--face-mesh` | all | Object names in your base (defaults `Body`, `Armature`, `Face`). |
| `--no-orient-rotation` | both pipelines | Disable the "outfit is Y-up, rotate -90X" heuristic (see limitations). |
| `--no-previews` | automatic fit and checkpoint automatic variant | Skip all preview renders. The orchestrator's `run_blender` and `pipeline` commands accept it too. |
| `--allow-burial "Mesh=Reason"` | automatic fit and checkpoint automatic variant | Record an intentional overlap for one measured garment. Repeat for each reviewed exception. `run_blender` accepts it too. |

## What the pipelines do

Full automatic fit (`run_pipeline`):

1. Open the base and Save As `--out-blend`.
2. Import the FBX (`ignore_leaf_bones`, `automatic_bone_orientation`, no
   animation or custom properties; retried once on the importer's "Context
   missing active object" flake) and apply transforms on the imported meshes.
3. Align: translate the outfit by the per-axis median offset between bones
   present by exact name on both rigs. Parented meshes inherit the rig translation.
   The pipeline checks the measured world-space delta of every vertex within 0.1 mm
   and stops on a mismatch. A mesh-only FBX aligns from vertex-group centers,
   then from bounding-box centers (less reliable).
4. Orient: rotate -90X if the outfit looks Y-up, rescale cm/tiny units,
   recentre if it is more than 0.5 m off.
5. Elastic Clothing Fit per mesh (`efit_passes` passes; rigid props such as
   heels, glasses, halos, wings, horns are skipped). Each mesh's largest vertex
   move is measured: the operator has reported success in background Blender
   while leaving real garments byte-identical, so an unmoved mesh prints a WARN
   and is listed in `fit_unchanged`. The automatic fit prints lost
   authored shape key names. Use the checkpoint graft to retain them.
6. Parent to your armature (`keep_transform`, exactly one Armature modifier).
7. Clear the vendor's vertex groups and transfer weights from your body, one
   mesh at a time: Robust Weight Transfer (surface inpaint, then point inpaint
   with a 1 m search), then Data Transfer nearest-vertex, then bind the whole
   mesh to the nearest bone (a WARN: fine for a prop, wrong for a garment). Any
   garment that is not a rigid prop and ends up weighted to at most one bone
   prints a WARN and is listed in `single_bone_meshes`.
8. Delete the vendor armature.
9. Fit-to-body: push cloth vertices that sit inside the body out to the body
   surface plus an offset, then lift cloth over sharp body features. Belts,
   straps, garters, cuffs, chokers and chains are skipped (a pushed rigid band
   floats like a hoop). Average and maximum movement describe the same set
   of moved vertices, using net world-space displacement after both passes.
10. Check every garment, including rigid pieces, against evaluated body and face.
    REJECT above 10% confirmed burial over 0.75 mm, or for crossings with both
    eight or more vertices and at least 0.5% of the garment confirmed over 3 mm
    deep. Smaller deep pockets and materially ambiguous signs require REVIEW.
    Open parts share a seam check. Closed components count as a union, even within one mesh.
    PASS can carry crossing warnings. Inspect the diagnostic blend and
    [rest views](../../docs/when-it-fails.md#automatic-fit-rejected).
    Set `AVATAR_PIPELINE_CPU_RENDER=1` for headless CPU previews if needed.
11. Export the armature and outfit meshes.
12. Render previews next to the FBX. `--no-previews` skips this step.
    An unknown `blender.previews.angle_preset` stops the automatic fit.

Checkpoint graft (`run_checkpoint`): steps 1-4, then graft every vendor bone
your armature lacks (at its aligned rest transform, parented to its nearest
vendor ancestor that exists on your armature or is grafted too, else to `Hips`,
`Pelvis` or `Root`), re-point the
Armature modifiers, delete the vendor armature, save, optionally export, render
previews.

## Outputs

- `.blend` and `.fbx` at the paths you passed. The FBX contains the armature and
  the outfit meshes; the body is only a fitting reference. Export settings:
  `FBX_SCALE_UNITS`, no leaf bones, all bones (PhysBone scaffold bones survive),
  Y primary / X secondary bone axes, -Z forward / Y up.
- Previews in `<out-fbx folder>/previews/<outfit-name>/` (checkpoint:
  `<checkpoint-blend folder>/previews/<outfit-name>_checkpoint/`), Workbench
  renders with the view name stamped on each tile:
  - `preview_<view>.png`: the `standard` angle preset, 9 eye-level/high views plus
    `frontlo_l`, `frontlo_r`, `backlo`, `under` aimed at armpits, inner thighs, hems and
    soles.
  - `region_<name>.png`: bone-anchored close-ups (hips front/back, chest
    front-low, shoulders, feet) for regions the outfit reaches.
  - `clip_body_<view>.png`: body painted red under grey cloth; any red on a
    garment is body poking through.
  - `clip_verts_<view>.png`: vertices the clipping check found inside the body.
  - `closeup_<mesh>_<view>.png`: the largest meshes framed alone on the body.
  - `sheet_overview.png`, `sheet_detail.png`: contact sheets of the above.
- Console: `[AVATAR_PIPELINE] DONE <json>` or `[AVATAR_PIPELINE] ERROR: <message>`
  (exit code 2). Lines tagged `[AVATAR_PIPELINE] WARN:` flag skipped add-ons.
  The full-fit JSON has `imported_meshes`, `fit_operator` (`efit.fit` or
  `null`), `fit_unchanged` (meshes Elastic Clothing Fit did not move) and
  `fit_moved_mm` (largest move per mesh), `weight_operator`
  (`object.skin_weight_transfer` or `object.data_transfer (fallback)`),
  `single_bone_meshes` (garments left skinned to one bone: treat a non-empty list
  as a failed fit), `warnings`, `fit_to_body_report`,
  `clipping_report`, `preview_dir` and the preview path lists. The checkpoint
  JSON has `checkpoint` (with `grafted_bones`, `meshes`, previews) and
  `automated` (`null` with `--checkpoint-only`).

## Configuration

`<home>/config.json` (home = `AVATAR_PIPELINE_HOME` or `~/.avatar-pipeline`),
`"blender"` section. Every key is optional; missing keys use the built-in
defaults.

| Key | Default | Notes |
|---|---|---|
| `efit_settings` | see `_HARDCODED_EFIT_SETTINGS` | Base Elastic Clothing Fit properties. |
| `style_presets` | `default`, `preserve_shape`, `tight`, `loose` | Per-style overrides; `fit_to_body_offset` (metres) sets the fit-to-body push per style. |
| `efit_passes` | 3 | Fit passes per mesh. |
| `clipping_threshold` | 0.05 | Fraction of vertices inside the body before a mesh is flagged. |
| `previews` | see `_HARDCODED_PREVIEWS` | `angle_preset` (`standard`/`legacy`/`minimal`), `resolution`, `closeups`, `region_shots`, `clipping_views`, `contact_sheet`, `max_renders`, ... |

Elastic Clothing Fit tuning learned the hard way:

- `fit_amount` of about 0.90 or more drags cloth through the body and collapses
  the mesh; every preset is capped at 0.85, and a higher value in `config.json`
  is clamped.
- How passes compound is disputed. One analysis models the remaining gap
  shrinking every pass, `1 - (1 - fit_amount)^passes` (three passes at 0.78 act
  like about 0.99, a near-full snap); another wrote `fit_amount^passes`. They
  predict opposite outcomes. The best observed result was a single pass near
  0.85 with proximity falloff ending around 4 cm, while `efit_passes` still
  defaults to 3: for shape-preserving results set `efit_passes` to 1 and compare
  a one-pass and a three-pass copy on renders and the median garment-to-skin
  distance (`docs/playbooks/blender-fitting.md`, Elastic Clothing Fit settings).
- The operator can report success without moving anything (seen twice in
  background Blender on real outfits); the pipeline measures every mesh and
  lists unmoved ones in `fit_unchanged`.
- `use_proxy_hull` is off: the add-on's own hull build fails from scripts. The
  pipeline patches in a working hull builder, so `refit_mesh()` turns it on.
- Clipping on one side only comes from an asymmetric vendor mesh or weights,
  not the fitter; fix that mesh rather than raising global settings.

Keyword lists: `<home>/vendors/*.json` files may define `rigid_keywords` (no
elastic fit, no push-out, no clipping check), `tight_keywords` and
`loose_keywords` (style auto-detection from the outfit name). When the folder
has no JSON files, generic English lists are used. Keywords match whole words
after splitting PascalCase, so `cap` does not match `Capelet` but `PartyHat`
matches `hat`.

## Using it over MCP

Import the module by path and pass the names explicitly:

```python
import sys
sys.path.insert(0, r"<plugin root>/tools/blender")
import outfit_pipeline as op
result = op.run_pipeline("ExampleOutfit", fbx, base, out_blend, out_fbx,
                         body_mesh="Body", armature="Armature", face_mesh="Face")
```

- The entry points `run_pipeline` and `checkpoint_pipeline.run_checkpoint` take
  `body_mesh`, `armature` and `face_mesh`, like the CLI flags. Stage functions
  take the same names as arguments (the armature argument is called
  `armature_name` there, e.g. `op.parent_to_armature(meshes, "Armature")`).
- Never assign `op.DEFAULT_BODY_MESH` and friends: a patched module global leaks
  into every later call in the same Blender session.
- For heavy outfits call the stages yourself, one mesh per call
  (`op.fit_elastic([mesh], "Body", style="tight")`), so Blender stays responsive
  and one failure doesn't poison the rest.
- `checkpoint_pipeline` re-imports its own copy of `outfit_pipeline` when it is
  imported; to patch a pipeline function for a checkpoint run, patch
  `checkpoint_pipeline.op`, not your separately imported `op`.
- Blender's MCP server refuses work while the user is in Edit mode or sculpting;
  ask them to return to Object mode.

Console utilities not called by the pipelines:

- `refit_mesh(mesh_name, body_mesh, fit_amount=0.82, offset=0.003, proximity_end=0.02)`:
  extra, tighter passes on one mesh that still clips.
- `chest_clearance_pass(meshes, body_mesh, armature_name, offset=0.004)`: after
  fit-to-body, move cloth in the chest area to the nearest body surface plus
  `offset` along the body normal (plus `extra_right_offset` on the avatar's right).
  This creates clearance for simulated chest deformation in Unity. The band runs from a
  little below the chest bone up to the neck bone and only covers cloth in front
  of the chest bone (-Y); vertices already farther out than `offset` are pulled
  in to it.
- `strip_blendshapes(meshes, face_mesh="Face")`: remove outfit shape keys (the
  face mesh is always kept unless `keep_face=False`).
- `cleanup_phantom_deform_bones(armature_name, mesh_names, dry_run=True)`:
  report or clear `use_deform` on bones no exported mesh is weighted to.
- `verify_clipping(meshes, body_mesh, collect_indices=True)` and
  `render_clipping_views(...)` on demand.

## Known limitations

- **Orientation heuristic:** the "Y-up" rule mistakes wide wings, floaties and
  capes for a lying-down mesh and tips the outfit onto its back. Check the
  `side` preview; rerun with `--no-orient-rotation` (after import most outfits
  are already upright). The "tiny, scale x100" rule can blow up an
  accessory-only FBX.
- **The rest clipping check triggers manual review.** It measures depth against the
  evaluated body and uses ray crossings for the sign. Open body seams can give mixed
  votes. It also reports actual triangle crossings. Compare the rest geometry, shape
  keys and `clip_body_*` or staged renders before changing the fit.
  [Automatic fit troubleshooting](../../docs/when-it-fails.md#automatic-fit-rejected)
- **Weight transfer drops vendor-only chains** (skirt, tail, chest bones). Use
  the checkpoint graft when those must keep moving.
- **Graft matching is exact-name.** If the vendor names a bone differently from
  your base (`VendorChest_L` vs `ChestSecondary_L` are fictional examples), a graft can
  keep the unused name. Substitute the exact names from your rigs and rename or reweight
  those groups, and re-parent decorations under your driven bones.
- **Automatic alignment is translation-only** and assumes similar proportions.
  Run `probe_bone_alignment.py` first. Its pose-independent scale estimate
  prefers Hips and Head and falls back to matching torso or limb spans.
  The report lists the actual bones and lengths used. The estimate is diagnostic.
- **Heels:** nothing adjusts feet for heels. Bases usually ship a foot-angle
  shape key that the Unity side toggles.
- **Import flake:** "Context missing active object" is retried once; if it
  still fails, run the pipeline again.
- Blender renders show fit and silhouette only; judge materials in Unity.

## Smoke test

```
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/blender-smoke-test.ps1 -KeepTemp
```

Builds a synthetic avatar (armature `SynthRig`, body `SynthBody`) and a
vendor-style outfit FBX (`Shirt` plus rigid `Glasses`, vendor rig 3 cm higher
with an extra `Hem_Root`/`Hem_Tip` chain) in a temp folder with a temp
`AVATAR_PIPELINE_HOME`. Runs the full fit, the checkpoint graft and every probe
with your add-ons, then the two pipelines again with `--factory-startup`.
Re-imports each exported FBX and checks the armature, outfit meshes, absence of
the body, and that vertex groups carry weights and match armature bones. It
prints which fit and weight path each run used, PASS/FAIL per check, and exits
1 on any failure. No purchased assets are involved.
