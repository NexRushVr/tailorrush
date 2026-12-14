# When TailorRush fails

Start at the last stage that worked. Keep the inputs and last good checkpoint. Save each trial with a fresh name and change one thing at a time.

Use a new PowerShell window in the TailorRush folder for these commands. This
window gives headless Blender a private configuration and extension directory.
Close it after the trial. Open the regular Blender application separately. Use the exact object names from your base's Blender Outliner. Use a fresh review folder for each attempt. The example uses a temporary folder outside
the checkout. Copy approved work to permanent private storage before clearing temporary files.
If graphics drivers crash in headless mode, set `$env:AVATAR_PIPELINE_CPU_RENDER = '1'`
before starting. That selects Cycles on the CPU for previews and pose pictures.

```powershell
$blender = Read-Host 'Path to blender.exe'
$base = Read-Host 'Path to the original base blend'
$body = Read-Host 'Exact body mesh name'
$rig = Read-Host 'Exact armature name'
$face = Read-Host 'Separate face mesh name, or Enter for none'
$review = Join-Path ([IO.Path]::GetTempPath()) ('fit-review-' + [guid]::NewGuid())
[IO.Directory]::CreateDirectory($review) | Out-Null
$env:BLENDER_USER_CONFIG = [IO.Directory]::CreateDirectory((Join-Path $review 'config')).FullName
$env:BLENDER_USER_EXTENSIONS = [IO.Directory]::CreateDirectory((Join-Path $review 'extensions')).FullName
Write-Host "Blender config $env:BLENDER_USER_CONFIG"

function Invoke-FitTool($blend, $tool) {
    & $blender --background --factory-startup $blend --python "tools/blender/fit/$tool.py" -- `
        --body-mesh $body --armature $rig "--face-mesh=$face" @args
    $script:fitExit = $LASTEXITCODE
    if ($fitExit -ne 0 -and $tool -ne 'audit_rest_clipping') { throw "$tool failed ($fitExit)" }
}
```

`python -B tools/run.py help-prompt ExampleOutfit` prints the path to a paste-ready diagnosis in your TailorRush home. Omit the outfit name for the latest recorded error. Use `--log` and `--report` to point it at a saved terminal log and audit JSON. It drops absolute paths and masks known usernames and runs locally. Review remaining file and mesh names before sharing.

## Setup

**What you see.** `No Blender found`, `cannot write to ~/.avatar-pipeline`, an invalid profile, or missing Unity paths.

**Why.** The executable, profile or work folder may be missing or inaccessible. Empty Unity fields are normal in a Blender-only profile.

**Check.** Run `python -B tools/run.py doctor`. Read the first failing check and confirm the active profile.

**Next.** Use a writable home if this shell cannot write to the default location. Create a Blender-only profile or run `profiles use` on an existing profile. Use `--skip-unity` with `pipeline` while you fit in Blender. [Setup walkthrough](../README.md#check-your-setup-and-create-a-profile)

```powershell
$env:AVATAR_PIPELINE_HOME = Join-Path $review 'tailorrush-home'
$env:AVATAR_PIPELINE_BLENDER_EXE = $blender
python -B tools/run.py profiles init ExampleBase --base-blend $base --body-mesh $body --armature $rig "--face-mesh=$face"
python -B tools/run.py profiles use ExampleBase
python -B tools/run.py profiles validate
python -B tools/run.py doctor
```

> Diagnose my TailorRush setup from the doctor output and the relevant profile fields with paths shortened. Identify the first incorrect path or missing dependency and give one check. Keep the avatar files and editor versions intact. Ask before changing an installation or profile.

## Prep

**What you see.** Prep says `cannot create`, finds no FBX, or prints an `fbx_path` for the wrong body.

**Why.** The library may be unwritable, the archive may need 7-Zip, or prep picked the largest FBX from another body variant.

**Check.** Compare `fbx_path` and the files in `extracted_to` with the vendor's supported-body list.

**Next.** Set a writable library and prep the confirmed FBX under a fresh name. For an unclear material companion, use `python -B tools/run.py unitypackage_inspect "<package>" --json` before importing. [Intake playbook](playbooks/acquire-and-import.md)

```powershell
$env:AVATAR_PIPELINE_LIBRARY = Join-Path $review 'library'
$download = Read-Host 'Path to the archive or confirmed loose FBX'
python -B tools/run.py prep "$download" --name ExampleOutfit
```

> Review my prep log, archive file list and intended avatar body. Identify the matching FBX and likely material companion. Keep the original download and library files in place. Ask if the package identity, supported body or permission is unclear.

## Probe

**What you see.** Few exact bone matches, `hips/head not resolved on both rigs`, `ambiguous import: multiple armatures`, or an unexpected alignment delta.

**Why.** Partial rigs often omit Head and use other names for thighs or knees. The alias and torso or limb scale reports can still supply evidence. A multi-rig import needs a separate confirmed source for each piece.

**Check.** Run the original FBX through the alignment probe. Compare exact matches, alias anchors, scale spans and per-bone offsets. A scale from one span is a clue.

```powershell
$vendorFbx = Read-Host 'Path to the confirmed source FBX'
& $blender --background --factory-startup $base --python tools/blender/probes/probe_bone_alignment.py -- `
    --fbx $vendorFbx --armature $rig --body-mesh $body --out "$review/probe.json"
```

**Next.** Pick a single-rig FBX. For confirmed aliases, add `--fold "Left thigh=Thigh_L|Left knee=Knee_L"` to the graft in the [two-package walkthrough](#two-separately-bought-pieces), substituting your bone names. Compare neutral front and side views. Stop at an ambiguous side or weighted bone. [Alignment playbook](playbooks/blender-fitting.md#alignment-and-orientation)

> Use my probe JSON, mesh and bone inventory, and neutral pictures. Compare alias sides, pose and scale. Propose a fold map for confirmed roles. Preserve the base skeleton and transforms. Ask before choosing an ambiguous rig or mapping an uncertain weighted bone.

## Automatic fit

**What you see.** `fit_unchanged` lists the garment, `single_bone_meshes` lists flexible cloth, or a winged piece tips over.

**Why.** The fitter can report success without moving the mesh. Weight transfer may fall back to one bone, which can be fine for a rigid item. The orientation guess can flip a floaty mesh.

**Check.** Compare the DONE fields `fit_operator`, `fit_unchanged` and `single_bone_meshes` with the rest view.

**Next.** Check the add-ons with `python -B tools/run.py doctor`. For a confirmed wrong rotation, use `python -B tools/run.py run_blender ExampleTrial "<fbx_path printed by prep>" --no-orient-rotation`. For unchanged or rigid flexible cloth, start the [staged fit](#staged-fit) from the original vendor FBX. [Fit styles](playbooks/blender-fitting.md#choose-the-fit-style)

> Diagnose this automatic fit from the DONE or ERROR line, add-on checks and before/after rest views. Check mesh movement, orientation and weight fallback. Preserve my input files and base. Ask before rotating a rig, replacing weights or keeping a single-bone fallback on cloth.

### Automatic fit rejected

**What you see.** `automatic fit rejected` with counts and depth or `deep crossings`. A diagnostic blend is saved before export. The fit may stop before making previews.

**Why.** The automatic gate measures the evaluated body and garment surfaces in world space with the armature at rest and the current body shape keys. Ray crossings determine whether a vertex is inside. The nearest distance gives the depth. All garments are measured, including footwear, stockings and linings. The body, separate face and any extra surfaces named with repeatable `--collision-mesh`
on the rest and pose tools or automatic Blender CLI collide together. REJECT means more
than 10% confirmed burial deeper than 0.75 mm, or crossing triangles with at least
eight confirmed vertices over 3 mm deep and at least 0.5% of the garment that deep.
Missing geometry also stops the run. Confirmation requires unanimous ray signs.
On open bodies, inward evidence needs an inward nearest-surface sign and six
additional escape checks. Material conflicts or smaller deep pockets give REVIEW.
Inspect `deep_components` even if a single panel is the only problem. PASS may
still carry a shallow crossing warning. Crossings can exist with zero buried vertices. Tiny contact within 0.75 mm and a few mixed ray votes at open edges may be harmless. Unmeasurable geometry needs inspection.

**Check.** Run the same signed rest audit on the saved diagnostic blend, then render it if you need to locate the crossing.

```powershell
$piece = Read-Host 'Exact garment mesh name in the fit'
$failedBlend = Join-Path $review 'auto.blend'
$autoFbx = Join-Path $review 'auto.fbx'
& $blender --background $base --python tools/blender/outfit_pipeline_cli.py -- `
    --outfit-name ExampleOutfit --fbx $vendorFbx --base-blend $base --out-blend $failedBlend `
    --out-fbx $autoFbx --style default --body-mesh $body --armature $rig "--face-mesh=$face" `
    --no-previews 2>&1 | Tee-Object -FilePath "$review/auto.log"
Invoke-FitTool $failedBlend audit_rest_clipping --garments $piece --report "$review/rest.json"
Invoke-FitTool $failedBlend render_fit_sheet --garments $piece --out-dir "$review/rest-views"
python -B tools/run.py help-prompt ExampleOutfit --log "$review/auto.log" --report "$review/rest.json"
```

The first command recreates the failed fit if you need a diagnostic copy. Match the original run's style and orientation options when comparing numbers. If you already have the failure blend and log, set `$failedBlend` and go straight to the audit. REJECT and unresolved REVIEW exit nonzero and still write JSON.
For open-body uncertainty, use the [recorded review procedure](#tight-cloth-and-local-clearance)
on that same blend with the correct garment names. A staged acceptance does not
authorize automatic reuse. Export to a fresh path after the other checks.

**Next.** Check the [probe](#probe) and start the [staged graft walkthrough](#two-separately-bought-pieces) from the original FBX. Set the expected body shape keys when comparing the rest views. For confirmed intentional burial, use `--allow-burial "Mesh=Reason"` on the audit, `run_blender`, `pipeline` or the automatic Blender script. It keeps the measurement and prints each named exception. Use a genuine reason after examining the clothed views.

> My TailorRush auto fit rejected. I will share the ERROR, probe, rest JSON and neutral pictures from the saved blend. Locate the body crossing and check alignment, depth and shape keys. Pick a staged graft or one local clearance trial. Keep the body, rig, vendor keys and hardware intact. Ask before allowing burial, changing weights or exporting.

### Shape keys disappear

**What you see.** `Elastic Clothing Fit removed shape keys from <mesh>`, or a garment slider disappears.

**Why.** The automatic fitter cleared blockers. An authored key can matter even at a zero default.

**Check.** Compare the **Shape Keys** names and values in Blender's Object Data Properties on the source import and trial.

**Next.** Graft the original FBX using `graft_outfit.py` below. Retest the named key on the staged result before export. [Graft flow](../tools/blender/fit/README.md)

> Compare my source garment key list, auto-fit log and trial key list. Identify the lost key and check it on a staged graft. Preserve the base and authored key defaults and motion. Ask before dropping a key or changing what it drives.

## Staged fit

**What you see.** An aligned garment hangs loose around the hips, or a skin-tight top traces each ridge on the body.

**Why.** The graft preserved the cut for a wider body. A tight fit to a detailed surface can pick up ridges. Drape, cuffs and hardware can make a whole-mesh median look high.

**Check.** Compare the same flexible cloth region in the rest views and gap audit. Use a side view to confirm which areas really float.

```powershell
$placed = Read-Host 'Path to the placed graft blend'
Invoke-FitTool $placed audit_fit --garments $piece --report "$review/gap-before.json"
```

**Next.** Run a Tight staged pass on a cloth-only proxy from the already placed garment. In a trial blend, duplicate the flexible fabric as `ClothTrial` without keys, rig modifiers or hardware. With Elastic Clothing Fit enabled, run the one-pass command below in Blender's Python Console. Replace `Body` with your body mesh name. Start with an offset of 0.006 m for fitted denim, 0.003 m for snug cloth, or 0.0015 m for a stretch top. Compare regional median gaps near 5 to 7 mm, 2 to 4 mm and 1 to 2 mm respectively. Keep deliberate ease around bends. Apply only the reviewed cloth displacement to the original garment. With verified vertex correspondence, carry the same local delta to the basis and each shape key. If correspondence is uncertain, leave the proxy as a visual trial and fit the original geometry locally.

```python
import sys
sys.path.insert(0, r"<TailorRush folder>/tools/blender")
import outfit_pipeline as op
op.refit_mesh("ClothTrial", "Body", extra_passes=1, fit_amount=0.82, offset=0.006, proximity_end=0.04)
```

For a top that traces body detail, fit the cloth to a duplicate of the evaluated body called `FitSurface`. Use a Smooth modifier on the duplicate (start with factor 0.5 and 10 repeats), then fit using `FitSurface` and the 0.0015 m offset. Recheck against the original body with `audit_rest_clipping`. If the fit reports no movement, check whether the add-on applied its preview before changing the offset. [Elastic settings and displacement checks](playbooks/blender-fitting.md#elastic-clothing-fit-settings)

> I will share the placed graft, the vendor reference and approved rest views and gap reports. Choose the fabric region and one gap target for a Tight cloth-only trial or a smoothed target. Measure the same region again. Keep the body, rig, weights, keys, hardware and pattern intact. Ask before applying proxy motion if the vertex correspondence or silhouette is uncertain.

### Hardware and pockets

**What you see.** A thigh strap and buckle float after the leg got slimmer, or a pocket has sunk into the fabric.

**Why.** The band kept its original circumference, or the pocket lost panel-to-backing depth. Some buckle standoff is part of its design.

**Check.** Compare side close-ups before and after. Measure the band-to-cloth gap, buckle dimensions and pocket depth against the vendor reference.

**Next.** In a trial, scale the band loop only in its own plane around its center. Start with the target loop circumference divided by its current circumference. Move the buckle as a rigid unit with its attachment. Translate the pocket's outer panel along its local outward axis by the missing thickness, blending the move to zero at its attached edge. Remeasure and inspect the bend view. [Region-specific clearance](playbooks/blender-fitting.md#push-out-and-clearance)

> Use these vendor and fit close-ups to measure band clearance, buckle dimensions and pocket depth. Re-seat only the affected band or pocket on a copy. Keep the buckle rigid and preserve the source keys, body, rig and weights. Ask before moving an attachment bone or changing visible standoff.

### No vendor body

**What you see.** The archive has cloth and a partial rig only, or the baseline asks for a vendor body you lack.

**Why.** It can still measure your body's gap and changes to the original cloth. The vendor's on-body gap is unavailable. Vertex-wise fidelity needs matching topology and order.

**Check and next.** Run the baseline for that piece. Compare the target gap and shape change with authorized vendor pictures. Replace `--no-vendor-body` with `--vendor-base <path>` only when you have the correct licensed body. [Baseline options](../tools/blender/fit/README.md#2-compare-with-the-vendors-own-fit-audit_vendor_baselinepy-audit_shape_fidelitypy)

```powershell
Invoke-FitTool $placed audit_vendor_baseline --vendor-fbx $vendorFbx --no-vendor-body `
    --garments $piece --report "$review/baseline.json"
```

> I will share the original FBX inventory, target gap and fidelity report, and approved vendor pictures. Measure what can be compared with my body and the original cloth. Preserve the existing shape and base. Ask before assuming a vendor body or a new target silhouette.

## Layers

**What you see.** Tights show through rips, an inner layer shows through opaque cloth, or a push claims improvement while `paired_audit` gets worse.

**Why.** Underlayers visible through authored holes are expected when both are on. Through opaque fabric, check for either a mesh crossing or an incorrect cutout. A signed probe can count across an open rim.

**Check.** Compare a textured view and an opaque clay view with the inner layer off and on. Read the paired audit's overlap share and worst depth.

**Next.** Keep intended holes. Push only solid cloth that crosses, and keep the prior fit if the signed audit or the visuals regress. For vendor pair comparisons, both original FBXs must share a coordinate space. [Layer playbook](playbooks/blender-fitting.md#layered-garments)

```powershell
Invoke-FitTool $placed audit_layers --pair "Trousers>Top" --report "$review/layers.json"
Invoke-FitTool $placed layer_pushout --inner Top --piece "Trousers:0.0015" --out "$review/layer-trial.blend"
Invoke-FitTool "$review/layer-trial.blend" audit_layers --pair "Trousers>Top" --report "$review/layers-trial.json"
```

> I will share the paired layer audits and same-angle textured and opaque views. Find the authored holes, open-edge readings and actual crossings. Suggest one local trial and compare both reports. Keep rips, textures, defaults, rig and hardware intact. Ask before closing a hole or changing layer order.

### Two separately bought pieces

Use the [setup](#setup) above. This example combines a top and trousers whose waist overlaps the top. For a single rejected garment, run only its prep, probe, graft and audits and export its exact mesh name.

```powershell
$topDownload = Read-Host 'Top archive or loose FBX'
$bottomDownload = Read-Host 'Trousers archive or loose FBX'
$env:AVATAR_PIPELINE_LIBRARY = Join-Path $review 'library'
python -B tools/run.py prep "$topDownload" --name ExampleTop
if ($LASTEXITCODE) { throw "Check prep and probe results" }
python -B tools/run.py prep "$bottomDownload" --name ExampleBottom
if ($LASTEXITCODE) { throw "Check prep and probe results" }
$topFbx = Read-Host 'Top fbx_path from prep'
$bottomFbx = Read-Host 'Trousers fbx_path from prep'
$top = Read-Host 'Exact top mesh name'
$bottom = Read-Host 'Exact trousers mesh name'
$garments = "$top|$bottom"

& $blender --background --factory-startup $base --python tools/blender/probes/probe_bone_alignment.py -- `
    --fbx $topFbx --armature $rig --body-mesh $body --out "$review/top-probe.json"
if ($LASTEXITCODE) { throw "Check prep and probe results" }
& $blender --background --factory-startup $base --python tools/blender/probes/probe_bone_alignment.py -- `
    --fbx $bottomFbx --armature $rig --body-mesh $body --out "$review/bottom-probe.json"
if ($LASTEXITCODE) { throw "Check prep and probe results" }
```

Check alias roles and sides. Replace the empty arrays in the next block with the mappings for each purchase as needed, for example `@('--fold', 'Left thigh=Thigh_L|Left knee=Knee_L')`. Examine any unweighted or ambiguous region before continuing. [Graft options](../tools/blender/fit/README.md#1-graft-the-outfit-graft_outfitpy)

If a whole branch needs the same translation, combine the aliases and a
reviewed `--rerest-rigid` pair. For instance, use
`@('--fold', 'Shoulder.L=Shoulder_L|Shoulder.R=Shoulder_R', '--rerest-rigid', 'ChestDetail=Chest')`.
Keep the empty array for a garment that needs neither option. A matching
name alone cannot establish the correct mapping.

```powershell
$topGraftArgs = @()
$bottomGraftArgs = @()
$topGraft = Join-Path $review '01-top.blend'
$pairGraft = Join-Path $review '02-pair.blend'
Invoke-FitTool $base graft_outfit --fbx $topFbx --out $topGraft @topGraftArgs
Invoke-FitTool $topGraft graft_outfit --fbx $bottomFbx --out $pairGraft @bottomGraftArgs

Invoke-FitTool $pairGraft audit_vendor_baseline --vendor-fbx $topFbx --no-vendor-body `
    --garments $top --report "$review/top-baseline.json"
Invoke-FitTool $pairGraft audit_vendor_baseline --vendor-fbx $bottomFbx --no-vendor-body `
    --garments $bottom --report "$review/bottom-baseline.json"
Invoke-FitTool $pairGraft audit_layers --pair "$bottom>$top" --vendor-fbx $topFbx `
    --vendor-fbx $bottomFbx --report "$review/layers-before.json"
```

Check the chest and hip anchors in the graft against the Outliner. If the
placement is wrong, start in a new review folder with corrected mappings.
Keep the base's intended body keys active.

### Tight cloth and local clearance

The following trial is for a close stretch top under looser trousers. Inspect the
connected parts in Edit Mode with Select Linked. By default only the largest island
in each object is cloth. Other islands follow it by rigid translation. If the fabric
has separate panels, pass `--cloth "Mesh:vertexIndex"` once per fabric island in
**both** commands. Pick a seed on each panel. For a one-piece garment with hardware
joined by edges, separate the rigid detail on a copy first. Skip this trial for
loose drapes, disconnected multi-part trim that must move as one assembly, or a
garment on the wrong limb.

The trial assumes metres and +Z up. The two numbers after the piece names are
**millimetres**. Change the cuff height in world metres to suit the avatar, or
omit `--keep-below`. Use `--fit-bands` only after confirming the trousers have flexible horizontal straps. Omit it for rigid loops. Run inside to outside. Only use `--transfer-weights` after
approving the change to body-driven cloth weights. Inspect the
[Tight tool options](../tools/blender/fit/README.md#tight-fit-on-a-placed-garment)
before choosing a target.

```powershell
$placedPair = Join-Path $review '03-tight.blend'
Invoke-FitTool $pairGraft tighten_fit --piece ($top + ':1.6') --piece ($bottom + ':11') `
    --fit-bands $bottom --keep-below ($bottom + ':0.12') --transfer-weights --out $placedPair --report "$review/tight.json"
```

Look at the gap change, trim placement, key movement and openings. Keep this
checkpoint or set `$placedPair` to the named copy you have just reviewed.
The second command resolves remaining local triangle contacts without another
shrink pass. A zero final contact count means this step needed no further move.

```powershell
$clearance = Join-Path $review '04-clearance.blend'
Invoke-FitTool $placedPair tighten_fit --clearance-only --piece ($top + ':1') --piece ($bottom + ':2') `
    --out $clearance --report "$review/clearance.json"
Invoke-FitTool $clearance audit_rest_clipping --garments $garments --report "$review/pair-rest.json"
$restExit = $fitExit
if (!(Test-Path "$review/pair-rest.json")) { throw 'Missing rest evidence' }
$rest = Get-Content -Raw "$review/pair-rest.json" | ConvertFrom-Json
if ($rest.verdict -eq 'REJECT') { throw 'Rejected fit. Correct the checkpoint and repeat the audits.' }
if ($restExit -and $rest.verdict -ne 'REVIEW') { throw 'Rest audit failed' }
Invoke-FitTool $clearance render_fit_sheet --garments $garments --out-dir "$review/pair-views"
if ($restExit) { throw 'Review the views before recording a decision.' }
```

For **REJECT**, inspect the affected area with `render_fit_sheet` on the rejected
blend. In Blender, select the garment, inspect the reported island seed in Edit
Mode and use Select Linked. Check overlap from the back and side. On a fresh copy
move only the buried cloth outward with a small proportional edit or adjust the gap
and repeat from the graft. Carry the same displacement to every shape key. Re-seat
any loose trim as a unit. Choose new output and report paths for each trial. Repeat
the rest, layer, picture and motion checks on the same changed copy.

For **REVIEW**, inspect the full-resolution pictures and the local seam on the
actual mesh. If the skin is visibly covered and an open edge explains the uncertain
sign, record the picture filename and reason for each flagged mesh. Never use this
for visible clipping, missing rays or a rejection. For example, if only the top
needs review, run the following after inspecting its seam.

```powershell
$reason = Read-Host 'Rest picture filename and reason the flagged region is acceptable'
Invoke-FitTool $clearance audit_rest_clipping --garments $garments `
    --accept "$top=$reason" --report "$review/pair-reviewed.json"
$restExit = $fitExit
if ($restExit) { throw 'Unresolved review' }
```

After a PASS or recorded review, run the remaining checks. The signed layer probe can
read across an open rim or a trim loop. Compare the flagged area with the actual
triangle count and the pictures. A zero crossing count alone cannot establish layer
order. Check the achieved angles. Small hidden contact in a deep sit or squat can be
normal. Skin showing in ordinary movement, overstretched faces or floating buckles
need another local trial. See [weights and poses](#weights-and-poses).

```powershell
if ($restExit -ne 0) { throw 'A successful rest audit is required' }
Invoke-FitTool $clearance audit_layers --pair "$bottom>$top" --vendor-fbx $topFbx `
    --vendor-fbx $bottomFbx --report "$review/layers-after.json"
Invoke-FitTool $clearance pose_clip_audit --garments $garments --pose squat --pose sit `
    --report "$review/pair-pose.json" --render-dir "$review/pair-poses"
```

In one trial the final rest check passed and the layer triangle count fell
to zero. The signed layer probe still flagged the waist. Sitting and squatting
showed contact and high local stretch. Check the waist from both sides, then
test each motion at partial bends. For visible stretching, work on a copy.
Check the weight split between the hips and each thigh on the affected cloth
vertices, adjust only those weights and repeat all audits. Keep rigid details
together. Check ordinary movement before deciding whether the result is wearable.

For a technical round-trip check, export the **same** checkpoint. Keep automatic
output files separate. Stop if verification fails. Wait for the wearer's review
of the views, layer order and motion before using this fit in a real project.

```powershell
if ($restExit -ne 0) { throw 'Rest audit has not passed review' }
$combined = Join-Path $review 'ExampleCombined.fbx'
Invoke-FitTool $clearance export_fbx --garments $garments --out $combined --report "$review/export.json"
if ((Get-Content -Raw "$review/export.json" | ConvertFrom-Json).verified -ne $true) { throw 'Unverified FBX' }
```

### Prepare and wire the combined outfit

When the purchase includes a separate material package, inspect it first and add
`--companion "path-to-reviewed.unitypackage"` to that purchase's **prep** command
above. Repeat for every approved package. Check `selected_unitypackages` in each
library entry's `metadata.json`. With no material packages, both lists can be empty.
Loose textures may need manual material setup. Keep the same library and home.
Create and activate a [Unity-enabled profile](../README.md#check-your-setup-and-create-a-profile)
for this base in that home. Validate it and close the project before preparing a fresh clone.

```powershell
$avatarRoot = Read-Host 'Exact root with the VRC Avatar Descriptor in Unity'
python -B tools/run.py unity_runner ExampleCombined "$combined" --mode clone --avatar-root "$avatarRoot" `
    --graft-new-bones --companion-source ExampleTop --companion-source ExampleBottom
if ($LASTEXITCODE) { throw 'Project preparation failed' }
```

Review the prepared args and companion list. With approval to wire the closed
copy, paste the returned `unity_project` path using ordinary single backslashes.

```powershell
$clone = Read-Host 'Prepared unity_project folder'
python -B tools/run.py run_unity ExampleCombined "$clone"
if ($LASTEXITCODE) { throw 'Inspect the Unity log before continuing' }
```

Check both material sets, bone bindings and achieved poses in the copy. If its
args file is lost, prepare a fresh copy with both sources again.

> I will provide two licensed source FBXs, base object names, the probes and approved previews. Prep each piece, propose any aliases, graft in sequence and measure individual fit, layers and poses before a combined export. Keep both sources, base, vendor keys and rigid hardware intact. Ask before changing aliases, silhouette, weights or layering, and before export or Unity preparation.

## Weights and poses

**What you see.** The garment looks good at rest but crosses skin at the seat, knee or crotch in a sit or squat. You may see triangles crossing despite zero buried vertices.

**Why.** The skin and cloth may move differently, or a deep bend pinches the cloth between body parts. Small hidden contact in an extreme pose can be acceptable. Visible skin in an ordinary sit or step needs a closer look.

**Check.** Look at the achieved pose direction and angle. Compare rest and motion pictures along with point depth, triangle pairs and edge stretch.

```powershell
Invoke-FitTool $placed pose_clip_audit --garments $piece --pose squat `
    --report "$review/squat.json" --render-dir "$review/squat-views"
```

**Next.** If the pose goes the wrong way, copy the [pose definitions](../tools/blender/fit/poses_default.json), adjust the angle or local axis, and pass `--poses`. For limb-following cloth, try a limited sample with `Invoke-FitTool $placed harmonize_weights --mode full --near 0.012 --garments $piece --out "$review/weights-trial.blend"` on a new outfit checkpoint. Test one clearance bake with `pose_bake_clearance.py --bake "squat:Mesh" --rounds 1` after reviewing the pose. Recheck rest and the layer audit, and keep the previous checkpoint if ordinary motion or visible stretch gets worse. [Pose and bake commands](../tools/blender/fit/README.md#9-audit-again-in-pose-pose_clip_auditpy-and-pose_bake_clearancepy)

> I will provide rest and pose pictures, achieved angles, burial, crossings and strain reports. Locate the contact in common poses versus extreme ones. Suggest one bounded change on a copy. Keep base bones, body, garment chains and hardware intact. Ask before reweighting or baking clearance. Stop if the pose is mislabeled or bends backwards.

## Export verdict

**What you see.** `re-import verification failed`, `vertices without effective bone weights`, missing material slots or bone parents, or `--skip-blender cannot reuse`.

**Why.** The FBX differs from its source, a garment has incomplete skinning, or the latest auto run did not verify this FBX. A mask group can legitimately lack a matching bone. An unskinned rigid piece may have a direct bone parent.

**Check.** Verify the exact FBX from its source blend and read `problems` and `weight_parity`.

```powershell
$existingFbx = Read-Host 'Path to the FBX to verify'
Invoke-FitTool $placed export_fbx --garments $piece --verify-existing $existingFbx --report "$review/verify.json"
```

**Next.** Fix the named binding, weights, slot or bone hierarchy on the fit copy. Pass `--ignore-weight-group "Mesh=Mask"` for an explicitly non-skin group. Pass `--rigid "Mesh=Bone"` for an intentionally unskinned object parented directly to that bone. Export to a new file and check `verified: true`. After a rejected auto rerun, use a successful new fit or pass a separately verified staged FBX to `unity_runner`. [Export verification](../tools/blender/fit/README.md#11-export-and-verify-export_fbxpy-compare_fbx_meshespy)

> I will share the source blend and FBX names, the verification JSON and last error. Identify the first missing mesh, slot, bone parent or weight. Preserve the reviewed source and previous exports. Ask before treating a group as a mask, declaring a rigid parent, changing weights or wiring Unity.

## Unity wiring

**What you see.** Null bones, more than one matching root, or a verified garment bends differently after import.

**Why.** The wiring may have chosen the wrong root or missed a bone. Standard skin weights cap imported influences at four per vertex. Many garments already use four or fewer.

**Check.** Compare a matched bend in Unity and Blender. Inspect the garment's bone bindings and **Rig > Skin Weights** on the imported FBX.

**Next.** Prepare a closed project copy with the exact root as in the two-piece walkthrough. Include `--graft-new-bones` when the verified export contains new chains. If Blender used more than four weights where the bend changed, use **Skin Weights > Custom** and set **Max Bones/Vertex** to the smallest useful cap (up to 16 in the documented case), then apply and recheck. Higher caps increase skinning work and memory. [Unity import choices](../tools/unity/README.md#outfit-import-and-wiring-choices)

> I will give you the editor log, manifest, FBX verification and matched bends. Check the selected avatar root, null bones and influence counts. Use only a project copy and preserve the base, existing record and defaults. Ask before changing the import cap or wiring another root.

## Materials

**Needs materials.** Wiring can finish with grey FBX placeholders. Use the slots
and texture folders in the warning. Repeat these steps for each set of maps.

1. Copy the matching textures into a new outfit folder under `Assets/`. Create a
   material using free **Poiyomi Toon** and put `BaseColor` in Main Texture.
2. Select the normal texture, set Texture Type to **Normal map** and click Apply.
   Leave OpenGL as supplied. For DirectX enable **Flip Green Channel** once.
   Assign it under [Color & Normals](https://www.poiyomi.com/color-and-normals).
3. Turn off sRGB on data masks. In [Reflections & Specular](https://www.poiyomi.com/shading/reflections-and-specular),
   pack Metallic into red and Roughness into green with **Inverted** checked
   for green. Smoothness is `1 - roughness`. Keep the reflection and specular
   masks white unless supplied. Use MixedAO for occlusion and Emission for glow if needed.
4. For sharp holes, choose **Cutout**, put the opacity map in Alpha Map and
   adjust Alpha Cutoff. Check that the intended holes show through.
5. Drag the material into the named renderer slot. Save, reopen and check the
   colour, surface highlights, seams and cutouts under the same lighting.


**What you see.** A pink garment, wrong rip opacity, or a colour edit that has no effect.

**Why.** A texture or shader can be missing, a cutout can be disabled, or a Poiyomi Toon material can be locked.

**Check.** Inspect the affected renderer's material slot, shader and texture. Compare opacity in the textured rest view.

**Next.** Restore the binding and use free Poiyomi Toon for this setup. Unlock the affected material for edits, enable the feature you need, and compare under the same lighting. Try **Cutout** for a crisp authored hole. Recheck after Play Mode or a build, which can relock materials. [Poiyomi Toon lock state](playbooks/poiyomi-materials.md#lock-state)

> I will share the slot list, shader and texture settings and same-light pictures. Diagnose the missing binding, lock or opacity setting. Change only the affected material on a copy and keep the textures and intended rips. Ask before changing a render queue, shader package or outfit colour.

## In-game

**What you see.** The avatar looks right in the editor, but toggles, layers or motion differ in VRChat.

**Why.** The built avatar can differ from the editor view. Previously worn avatars can remember toggle values. Lighting and saved defaults can also explain a difference.

**Check.** Use a local SDK test and compare the intended toggle states in rest, stepping and sitting. Record the exact root, pose and layer that show the issue.

**Next.** Test the intended defaults or have the owner try an avatar reset if saved values are involved. Go back to the earliest stage where the problem appears. Any private publish is the owner's step in SDK Builder. [In-game checks](playbooks/qa-and-verification.md#in-game-checks)

> I will share a local test clip or screenshots, toggle values, manifest and build log. Find where the problem first appears and give one check to confirm it. Keep existing defaults, project and avatar record intact. Ask before resets, changing defaults or any publish.
