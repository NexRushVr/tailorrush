# Per-outfit graft flow (tools/blender/fit)

Headless Blender tools for putting a purchased outfit on your base avatar **while
keeping the vendor's geometry and weights**: graft the outfit onto your armature,
compare it with the vendor's own fit, conform it to a reshaped body, rig any unrigged
pieces, clear skin and layer poke-through, make garment weights follow the body where
it moves, audit at rest and in extreme poses, copy body shape keys onto the garments,
and export a verified FBX for Unity.

Start from the [isolated review folder](../../../docs/when-it-fails.md) in a
fresh PowerShell window. This keeps headless configuration and extension files
away from your regular Blender setup.

Every tool is a small script with `--help`. They share `_common.py` (argument
parsing, object lookup with helpful errors and the console sentinel). Outputs go to the
files you name. Local diagnosis summaries go under the TailorRush home. The rules behind them
are in `docs/playbooks/blender-fitting.md` and `docs/playbooks/weights-and-bones.md`.

## Graft flow or auto-fit pipeline?

| Use this graft flow when | Use `tools/blender/outfit_pipeline_cli.py` (auto-fit) when |
|---|---|
| The outfit ships **rigged to your base, or to a sibling of it** (same bone naming family: shared bones sit within millimetres, or a few cm off as a whole) | The outfit is rigged to a **different body** (other proportions or bone names) |
| The garments are **flowy, flared, winged, layered or structured** (skirts, capes, wings, cups, frills) with the vendor's own bone chains for PhysBones | The garments are simple and tight and need **shrink-wrap fitting + weight transfer** (Elastic Clothing Fit, Robust Weight Transfer) |
| You want the vendor's shapes and weights kept, and you do any taste shaping by hand | You want a fully automatic best effort and accept that fitting reshapes the garment |

Shrink-wrap fitting pulls every vertex toward the nearest body surface: it
collapses skirt flares onto the legs and mangles wings and multi-layer outfits.
Grafting keeps them intact. If you are unsure, run `graft_outfit.py` first and
read `rest_deviation_mm` / `parity_worst` in its report (below): millimetre
parity means the graft flow is right; a few cm of uniform offset is handled by
the re-rest; bones that disagree in proportion mean the auto-fit pipeline.

## Conventions

**Running a tool** (Windows PowerShell; `$blender` is your `blender.exe`, e.g.
`$env:AVATAR_PIPELINE_BLENDER_EXE`):

```powershell
& $blender --background --factory-startup ExampleBase.blend `
    --python tools\blender\fit\audit_rest_clipping.py -- --help
```

Everything after Blender's `--` belongs to the tool. Use Blender 4.5 LTS or 5.0
for the headless pipeline. The release smoke check uses 5.0.1.

**Avatar names.** Every tool accepts `--body-mesh` (default `Body`), `--armature`
(default `Armature`) and `--face-mesh` (default: an object called `Face` if the
file has one; use `--face-mesh=` for none in Windows PowerShell 5.1). Pass the values from your profile
(`blender_body_mesh`, `blender_armature`, `blender_face_mesh`). A separate head
mesh matters: on a headless body, hoods and collars would otherwise measure
against the neck stump.

**Output.** Tools that change the file write `--out <path>.blend` and refuse to
run without it; `--save` overwrites the opened `.blend` on purpose (Blender keeps
a `.blend1` backup). Audits and renders never save. `--report <file.json>` also
writes the report to disk. Keep one checkpoint per step
(`ExampleOutfit_01_graft.blend`, `_02_static.blend`, ...) so any step can be
redone from the previous one, and never run a tool on a `.blend` that is open in
the Blender UI (the UI copy goes stale; saving it would undo the tool's work).

**Console contract** (what the orchestrator and skills parse):

```
[AVATAR_PIPELINE] REPORT {...}                 full report of the run
[AVATAR_PIPELINE] DONE {"tool", "out", "files"}
[AVATAR_PIPELINE] ERROR: <tool>: <message>     exit code 1 (2 for bad arguments)
```

**Units** are metres (`0.0015` = 1.5 mm) unless the flag says `-mm`.

**Name lists** use `|`: `--garments "Top|Skirt|Choker"`. List flags can also be
repeated. `--garment-prefix ExampleOutfit` selects every mesh whose name starts
with the prefix; `--exclude "Hair|Ears"` removes base meshes from a default
selection. Name pairs use `=`: `--fold "Left leg=Leg_L|Left knee=Knee_L"`.

**Bone-name matching.** Side detection (left/right probing) and the arm patterns
work on name tokens: `LeftUpperArm`, `UpperArm_L`, `upper_arm.L` and `Left arm`
all read as an arm on the left side. Humanoid roles (`Hips`, `LeftUpperLeg`,
`RightLowerArm`, `LeftFoot`, ... Unity's HumanBodyBones names) resolve through a
built-in list of common names (`Leg_L`, `UpperLeg_L`, `LeftUpperLeg`, `thigh.L`,
`LeftUpLeg`, `J_Bip_L_UpperLeg`, ...). When a role resolves wrongly or not at
all, pass `--bone-map '{"LeftUpperLeg": "MyThigh_L"}'` (inline JSON or a file).

**Vendor files.** The audits that compare with the vendor (`audit_vendor_baseline.py`,
`audit_shape_fidelity.py`, `audit_layers.py`) import the vendor FBX into the open file
without saving and pair its meshes with yours by name (Blender's `.001` suffix and stray
spaces ignored). When your names differ (you dropped a vendor tag), they fall back to a
normalised name, but only when it is unique on both sides; `--strip-token "by VendorA"`
removes such a tag first. Per-vertex comparisons need your piece to keep the vendor's
vertex count and order, which the graft does.

## The flow, step by step

Placeholders: base `ExampleBase.blend`, vendor file `VendorA_ExampleOutfit.fbx`,
outfit meshes named `ExampleOutfit ...`.

See the [two-package walkthrough](../../../docs/when-it-fails.md#two-separately-bought-pieces)
for sequential grafts and a verified combined export.

### 1. Graft the outfit: `graft_outfit.py`

Imports the vendor FBX into your base, folds vendor vertex groups onto your bone
names, re-rests the vendor rest pose onto yours, merges the vendor-only bone
chains that carry weight (hierarchy and bone roll kept; shared-named parents map
to your bones), binds every outfit mesh to your armature with the vendor weights,
records the bones it added on the armature, and deletes the vendor armature.

```powershell
& $blender --background ExampleBase.blend --factory-startup `
    --python tools\blender\fit\graft_outfit.py -- `
    --fbx VendorA_ExampleOutfit.fbx --armature Armature --out ExampleOutfit_01_graft.blend
```

Outputs `ExampleOutfit_01_graft.blend` and `ExampleOutfit_01_graft.blend.graft.json`.
**Read these report numbers every time:**

| Key | Meaning |
|---|---|
| `missing_groups` | vendor vertex groups with no bone to live on; the run aborts. Map them with `--fold Vendor=Yours` (a rename, or a weight merge when your bone already has that group) |
| `rest_deviation_mm` | worst shared-bone distance between the vendor rest pose and yours (ignoring `--rerest-exempt-prefix` bones). Above 5 mm the outfit is re-rested |
| `rest_deviation_weighted_mm` | the most-deviating shared bones that carry garment weight: `[bone, mm, weight mass]` |
| `rerest_trigger_weighted`, `rerest_note` | whether the bone that tripped the gate carries any garment weight. A finger, toe or face bone can differ because of a stance change: build a `--no-rerest` graft too and let `audit_vendor_baseline.py` decide |
| `weighted_delta_spread_mm` | how far the garment-weighted bones' deltas spread around their median; a large spread means the re-rest reshapes rather than translates the set |
| `re_rested`, `rerest_max_shift_mm` | whether vertices/bones were transported, and by how much |
| `rerest_rigid` | `overridden` bones and, under `implied_by_exempt`, the exempt bones that moved with their parent |
| `unweighted_verts` | per mesh: vertices with no weight at all, how many took a weighted neighbour's weights and displacement, `max_shift_mm`, and any `unresolved` |
| `unrigged_meshes` | meshes with no weights at all (rig them in step 3) |
| `parity_worst` | worst same-named bone head distance (information only) |
| `extra_roots`, `bones_added`, `skipped_unweighted` | grafted chains, and unweighted vendor-only chains left out |

Why re-rest: vendor files are often rigged to a variant of the base (a heeled or
shifted skeleton 9-13 cm off). Raw vertices then float by exactly that offset on
the arms and torso while leg pieces hide it by sliding along the limb. The
re-rest moves every vertex (and every grafted bone) by the weight-blended per-bone
**translation** between the two rest poses. It is translation-only on purpose:
blending the full rest matrices mixes the rigs' bone-roll conventions and shears
smooth surfaces into shards.

Key options:

| Situation | Option |
|---|---|
| Vendor bones use other names (`Left leg` for your `Leg_L`) | `--fold "Left leg=Leg_L|Left knee=Knee_L"`; chains rooted under a folded bone are parented through the map |
| Your base has custom bones deliberately placed away from stock (e.g. a replaced chest chain) | `--rerest-exempt-prefix ChestSecondary`: they do not trip the gate, and when another bone trips it they move with their nearest non-exempt parent (otherwise garments weighted to them are dragged by the full offset). `--no-exempt-rigid` restores the old behaviour |
| Only head, ear or such custom bones deviate, yet the gate trips | `--no-rerest`: transporting through deliberate offsets is a net loss |
| The gate trips on a bone no garment weights (`rerest_trigger_weighted: false`) | build both grafts and compare them with `audit_vendor_baseline.py` |
| A garment has a sharp weight transition onto a deliberately offset sub-rig and shears | `--rerest-rigid "ChestSecondary=Chest"`: bones starting with the prefix move with the anchor bone's delta. Use a prefix that covers the whole sub-rig |
| Decorations whose weights mix bones with different deltas drift off the garment under them | correct those meshes after the graft, or graft them in a separate `--no-rerest` pass |
| Outfit authored on a heeled variant that stands raised, and you skip the re-rest | `--drop-to-hips` (translates the whole import by the hips height difference first). With a re-rest the per-bone transport already removes a uniform raise |
| Shoes should keep their heel pose for a heels shape key, or the vendor's foot and toe bones are raised by different amounts | `--rigid-via-hips "ExampleOutfit Heels"`: moved rigidly by the hips delta (a per-bone re-rest shears them); chains weighted only by such meshes ride along |
| You want every vendor-only chain, weighted or not | `--graft-unweighted` |
| You only want unweighted vertices reported, not repaired | `--keep-unweighted` |
| The importer crashes with a KeyError in `set_pose_matrix` | `--safe-import`, as a last resort: it **drops the last bone of every chain with its weights** and re-orients vendor bones |

If the source FBX was a whole avatar export (another body's skeleton rides along),
clean up with `strip_unweighted_bones.py` (step 10).

### 2. Compare with the vendor's own fit: `audit_vendor_baseline.py`, `audit_shape_fidelity.py`

The vendor fitted every garment to their base body; that fit is the target. Run both
audits on the graft (and again after every step that moves geometry).

```powershell
& $blender --background ExampleOutfit_01_graft.blend --factory-startup `
    --python tools\blender\fit\audit_vendor_baseline.py -- `
    --vendor-fbx VendorA_ExampleOutfit.fbx --vendor-base stock_flat.blend --vendor-base stock_heeled.blend `
    --vendor-body Body --heels-key Heels --footwear "ExampleOutfit Heels|ExampleOutfit Stockings"

& $blender --background ExampleOutfit_01_graft.blend --factory-startup `
    --python tools\blender\fit\audit_shape_fidelity.py -- --vendor-fbx VendorA_ExampleOutfit.fbx
```

`audit_vendor_baseline.py` measures each vendor piece against the vendor's base body and
your piece against your body (signed distance along the body normal, median and p10) and
reports the deviation. Pass every candidate base (`.blend` or `.fbx`; flat and heeled
variants, sibling bases): it keeps the one that seats the most vendor pieces within
`--seated-mm` (10 mm), a choice that never looks at your port. No candidate seating
anything is reported as `unmeasurable`, never as clean.

| Option | Default | Meaning |
|---|---|---|
| `--vendor-fbx` | (required) | the vendor's outfit FBX |
| `--vendor-base` | repeatable, choose this or `--no-vendor-body` | vendor base body candidates |
| `--no-vendor-body` | off | target-body gap and shape fidelity for a garment-only purchase |
| `--vendor-body` | `--body-mesh`, else the largest mesh | body object inside `--vendor-base` |
| `--heels-key`, `--footwear` | none | pieces measured against your body with the heels key on |
| `--pass-mm` | 8 | within this of the vendor's fit passes; flags `OFF` beyond it |
| `--seated-mm` | 10 | base choice threshold |
| `--buckets`, `--bucket-min` | 5, 20 | dominant-bone buckets per piece (needs the vendor's vertex order) |
| `--strip-token` | none | text removed before the fallback name match |

For a garment-only purchase, replace the `--vendor-base` flags with
`--no-vendor-body`. The report gives median and p10 gap to your body and
shape displacement after removing the global translation when vertex count
and order match the original. It explicitly marks vendor-body gap, deviation
from the vendor's fit and vendor-body bone buckets as unavailable.

Flags per piece: `OFF` (more than `--pass-mm` from the vendor's fit), `BURIED` (your p10
below -3 mm while the vendor's is not), `TIGHTER` (more than 5 mm tighter; on a loose piece
the silhouette is lost). Read the `buckets` (`[bone, verts, vendor mm, yours mm, deviation]`):
a whole-piece median can hide a large local deviation. A headless body uses its neck stump
for head-piece measurements on both sides. Compare long decorations relative to their length.

`audit_shape_fidelity.py` subtracts the vendor original vertex by vertex with the stance
offset removed: a faithful transport reads 0.0 mm (`--rigid-mm`, default 1). It reports
bbox extents (`Z-STRETCH` when Z grew more than 10 mm with X/Y within 5 mm), the bone
buckets that moved most, and whether the set moved consistently (`summary.consistency`:
`uniform` when every piece's median is within 2 mm of the others). A deliberate conform
(step 3) reads "reshaped" on purpose: judge it by a width-only bbox change.

### 3. Conform to a reshaped body: `conform_body_key.py`

When your body is a sculpted copy of the vendor's stock body (same topology), garments
that hug a region you reshaped float or bury. This moves them by the body's own reshape:
a shape key on your body holds the stock shape, so the reshape per body vertex is known
(basis minus stock), and each garment vertex takes it at its nearest point on the
stock-shaped body. A two-surface retarget can slide vertices and stretch or bury the
cloth. Check the conform in the shape audit and against the vendor baseline.

```powershell
& $blender --background ExampleOutfit_01_graft.blend --factory-startup `
    --python tools\blender\fit\conform_body_key.py -- `
    --garments "ExampleOutfit Shorts|ExampleOutfit Garters|ExampleOutfit Top" `
    --stock-source stock_base.blend --heels-key Heels --out ExampleOutfit_02_conform.blend
```

| Option | Default | Meaning |
|---|---|---|
| `--stock-key` | `StockBody` | body shape key with the stock shape |
| `--stock-source`, `--stock-object` | none, `--body-mesh` | author `--stock-key` from this stock `.blend`/`.fbx` first (same vertex count and order) |
| `--stock-align` | `median` | remove the stock body's median offset (a raised stance) when authoring; `none` keeps it |
| `--author-only` | off | only add the key and save |
| `--heels-key` | none | evaluate the stock-shaped body with this key on (garments authored on heeled feet) |
| `--far` | 0.06 | vertices farther than this follow their nearest anchored vertex (bows, hems, charms) |
| `--smooth` | 4 | delta smoothing passes over each garment |
| `--no-bones`, `--base-bones` | off, graft record | grafted bones move with the vertices they drive |

Include the whole soft set (where your body equals stock the delta is about zero, so
layered pieces stay consistent) and leave rigid props out. Report per mesh: moved
median/p90/max mm, `dist_to_stock_median_mm`, bbox before/after. Then rerun step 2.

### 3b. Feet and shoes: `restore_from_vendor.py`, `seat_shoes.py`

A heeled vendor rig that rests the foot steeper than your flat-resting foot (your base
arches the foot with a shape key) makes the re-rest move every toe-weighted vertex
rigidly; footed bodysuits, stockings and socks then show their toes jutting forward at
ankle height while a distance audit reads 0% buried. `restore_from_vendor.py` moves each
vertex back toward the vendor's shape by its weight on the `--bones` bones (default
`Foot|Toe|Toes|ToeBase|Ankle`; the foot bone matters too, toes alone left a spike), with the
stance offset measured on the unaffected vertices, then clears the restored vertices
`--clearance-mm` (1.2) off the body with `--heels-key` on.

```powershell
& $blender --background ExampleOutfit_02_conform.blend --factory-startup `
    --python tools\blender\fit\restore_from_vendor.py -- --vendor-fbx VendorA_ExampleOutfit.fbx `
    --garments "ExampleOutfit Bodysuit" --heels-key Heels --out ExampleOutfit_02b_toes.blend
```

Shoes from a vendor whose heeled stance raises foot and toe bones by different amounts are
grafted with `--rigid-via-hips` (a per-bone re-rest shears them) and then seated:
`seat_shoes.py` ray-casts every sole-facing body vertex down to the shoe (with the heels
key on) and reports the sole-to-insole gap per side in five buckets front to back
(negative = the foot is inside the platform). `--apply --target-mm 4` moves the shoe (all
shape keys) and the bones starting with `--bone-prefix` rigidly so the median gap becomes
the target. Aim for 2-7 mm. For such vendors this, not the vendor-baseline sweep, is the
shoe criterion.

```powershell
& $blender --background ExampleOutfit_02b_toes.blend --factory-startup `
    --python tools\blender\fit\seat_shoes.py -- --shoe "ExampleOutfit Heels" --heels-key Heels
& $blender --background ExampleOutfit_02b_toes.blend --factory-startup `
    --python tools\blender\fit\seat_shoes.py -- --shoe "ExampleOutfit Heels" --heels-key Heels `
    --apply --target-mm 4 --bone-prefix HeelChain --out ExampleOutfit_02c_shoes.blend
```

### 4. Rig unrigged pieces: `rig_static_pieces.py`

For mesh-only products and weightless props (they would import in Unity as static
renderers). Modes per piece: `transfer` (nearest-surface weights from the body, for
hugging pieces), `bone:<Bone>` (rigid to one bone, for props), `feet` (split between
the two foot bones, each half rigid; for shoes).

```powershell
& $blender --background ExampleOutfit_02_conform.blend --factory-startup `
    --python tools\blender\fit\rig_static_pieces.py -- `
    --piece "ExampleOutfit Belt:transfer" --piece "ExampleOutfit Halo:bone:Head" `
    --piece "ExampleOutfit Shoes:feet" --out ExampleOutfit_03_static.blend
```

Add `--fbx <mesh_only.fbx>` to import the pieces first. The foot bones resolve by
name (`--left-foot-bone`/`--right-foot-bone` to override); the left/right split
uses the bones' own positions.

### 5. Look, then measure: `render_fit_sheet.py` and `audit_fit.py`

```powershell
& $blender --background ExampleOutfit_03_static.blend --factory-startup `
    --python tools\blender\fit\render_fit_sheet.py -- `
    --out-dir renders\ExampleOutfit --tag 03_static --show "Ears" --hair "Hair"

& $blender --background ExampleOutfit_03_static.blend --factory-startup `
    --python tools\blender\fit\audit_fit.py -- --garment-prefix ExampleOutfit --heels-key Heels
```

The sheet renders front / three-quarter / back / neck-and-face tiles in Workbench:
body in skin tone, each garment in its own flat colour, framed from the body's
bounds. Use it for fit and silhouette only; judge materials in Unity.

`audit_fit.py` prints a table and reports, per garment and per body state (flat,
plus heeled with `--heels-key`): buried % and worst depth along the body normal,
median signed offset, 95th-percentile gap, and unsigned median / p90 / max distance
to the skin. **Gate on medians per garment class**: hugging pieces under ~12 mm,
over ~25 mm means floating (usually a missed re-rest or a piece parked beside the
body by the vendor). Deep "buried" readings on flared gowns, torn or inner layers,
hoods and centre-line creases are often by design; confirm on the render before
fixing anything. For "is this what the vendor intended", use step 2.

### Tight fit on a placed garment

Use `tighten_fit.py` after the graft and baseline. Read the
[two-package example](../../../docs/when-it-fails.md#two-separately-bought-pieces)
for the complete rest, layer and pose checks and the acceptance command.

```powershell
& $blender --background --factory-startup ExampleOutfit_02.blend `
    --python tools/blender/fit/tighten_fit.py -- `
    --body-mesh Body --armature Armature --face-mesh Face `
    --piece Top:1.6 --piece Trousers:11 --keep-below Trousers:0.12 `
    --transfer-weights --out ExampleOutfit_03.blend --report tight.json
```

Use one fresh checkpoint and JSON per run. This tool uses Blender's built-in
geometry queries. No fitting add-on is required. Check the intended rest keys,
outward normals and metre units first. Use a copy without topology changes,
other active modifiers or shared mesh data. The target is the nearest body
surface, so loose skirts, floating panels, headwear and misaligned pieces need
other placement work first.

- Repeat `--piece Name:gap_mm` from inner to outer. The largest connected
  island follows a smoothed displacement toward the skin. Use repeatable
  `--cloth Name:vertexIndex` to select fabric islands explicitly for that piece.
  Unselected islands translate rigidly with nearby cloth. The tool applies
  the same deltas to every shape key. Check seam continuity and trim positions.
- `--keep-below Name:height` fades in tightening over 8 cm above that world
  Z height in metres. Local clearance can still move cuffs. `--reach` limits
  attraction in metres (default 0.12).
- Optional `--fit-bands Name` treats broad horizontal loops as flexible. It
  tests islands wider in both horizontal dimensions than 4 cm and three times
  their height. Where each radial ray hits cloth it targets 6 mm standoff.
  Inspect `band_roots` and the side view. Omit this for rigid rings.
- Optional `--transfer-weights` interpolates body weights on cloth. It keeps
  recorded graft chain shares, mask groups and rigid hardware weights.
  This can change motion. Check ordinary steps as well as deep bends.
- A local pass resolves crossing triangles with up to 28 rounds. For another
  clearance pass use `--clearance-only` on the new checkpoint with the same
  fabric selection. Piece values then specify contact margins in millimetres.
  Inspect the final counts and rerun the audits. A large move or stretched
  panel calls for local editing on a copy.

### 6. Clear poke-through: `pushout_clearance.py`

Pushes garment vertices out of the body (and face) to a per-piece clearance: one
smoothed pass, then up to 10 guarded hard-clamp rounds that also sample triangle
centres and edge midpoints (vertices alone miss fabric sagging over domes). Probing
is side-matched (a left-weighted vertex never probes the right leg), and every shape
key receives the same offset.

```powershell
& $blender --background ExampleOutfit_03_static.blend --factory-startup `
    --python tools\blender\fit\pushout_clearance.py -- `
    --piece "ExampleOutfit Top:0.003:noarms" --piece "ExampleOutfit Choker:0.002" `
    --piece "ExampleOutfit Tights:0.0015:heels" --heels-key Heels `
    --out ExampleOutfit_04_fit.blend
```

- Typical clearances: 1.5-3 mm for hugging pieces, 2 mm for chokers and shoes.
  Resampled or decimated garments need more.
- `:noarms` for sleeveless torso pieces only: in T-pose an underarm vertex reads as
  "inside" the arm and would be dragged sideways. Arm/hand bones come from
  `--arm-bone-patterns` (default tokens: Arm, UpperArm, LowerArm, ForeArm, Elbow, Wrist,
  Hand and the finger names). The shoulder/clavicle bone is deliberately not in the list:
  cutting the shoulder top out of the probe makes strap vertices measure against the chest
  edge, where the probe can report false deep intersections. Add it only if your base skins the upper arm
  to the shoulder bone. Pieces that cover the arms (sleeves, arm cuffs) probe with arms,
  and gloves need a pass with arms: the arm-free probe hides the fingers.
- `:heels` for anything that reaches the foot on a base that rests with a heels shape
  key on.
- Rigid bands (belts, garters, cuffs, chains) cannot deform, so a push gives them a
  uniform standoff: keep their clearance at 2 mm or less, or leave them out entirely if
  they read as floating hoops (slight clipping looks better than a hoop). A choker whose
  fit already matches the vendor's skin-tight one stays out.
- Push-out can balloon a shirt that already stands away from the body. If the vendor garment was authored on the stock body and your body is reshaped,
  conform it first (step 3).
- Pieces the vendor seats into the body on purpose (a tail root, a collar inside a shoe)
  go back to their pre-clearance shape afterwards.
- `residual` counts vertices still inside the clearance band after the last round,
  not necessarily inside the skin; `residual_deepest_mm` is the real depth.

### 7. Layers: `audit_layers.py`, `layer_pushout.py`, `unpush_covered.py`

The body pass seats every piece against the body, layered or not. Re-measure each
outer/inner pair against the vendor's own overlap, then fix in whichever direction the
pair needs.

```powershell
& $blender --background ExampleOutfit_04_fit.blend --factory-startup `
    --python tools\blender\fit\audit_layers.py -- `
    --pair "ExampleOutfit Corset>ExampleOutfit Blouse" --vendor-fbx VendorA_ExampleOutfit.fbx

& $blender --background ExampleOutfit_04_fit.blend --factory-startup `
    --python tools\blender\fit\layer_pushout.py -- `
    --inner "ExampleOutfit Bodysuit" --piece "ExampleOutfit Stockings:0.0015:heels" --heels-key Heels `
    --out ExampleOutfit_05_layers.blend

& $blender --background ExampleOutfit_05_layers.blend --factory-startup `
    --python tools\blender\fit\unpush_covered.py -- --before ExampleOutfit_03_static.blend `
    --pair "ExampleOutfit Blouse=ExampleOutfit Corset" --outer-always-worn --out ExampleOutfit_05b_unpush.blend
```

| Tool | What it does | Key options |
|---|---|---|
| `audit_layers.py` | share of OUTER vertices inside the INNER surface (50 mm probe, facing \|dot\| >= 0.25) and the worst depth, for you and, with `--vendor-fbx`, for the vendor; flags a pair worse than max(2 x vendor, vendor + 0.5 points) | `--pair "Outer>Inner[,Inner2]"` (repeatable), `--vendor-fbx`, `--strip-token` |
| `layer_pushout.py` | pushes an outer garment out until it clears the inner ones (smoothed field, up to 4 rounds, near-perpendicular rims skipped, shape keys carried) | `--inner "A|B"`, `--piece "Mesh:clearance[:heels]"`, `--heels-key` |
| `unpush_covered.py` | reverts body clearance on inner vertices an outer garment covers (a ray along the body normal hits it within `--reach`, 40 mm), mask smoothed | `--before <pre-clearance .blend>`, `--pair "Inner=Outer[,Outer2]"`, `--outer-always-worn` (required), `--heels-key` |

For separate garment packages, repeat `--vendor-fbx` with the original FBX
for each piece. Both files must share the same coordinate space for the vendor
overlap to be meaningful. A missing or ambiguous match leaves the vendor
baseline unavailable for that pair and prints a warning.

`layer_pushout.py` runs the signed pair audit before and after each outer
garment's push in the same rest and heel state. Review `paired_audit` for
regressions in overlap share or worst depth before using the trial output.
Leave rigid props out of `layer_pushout.py` (pushing shoes off a stocking diverged).
`unpush_covered.py` refuses to run without `--outer-always-worn`: when each layer has its
own toggle, the reverted inner vertices show skin as soon as the outer layer is off; keep
the body clearance there and judge every toggle combination on renders. The layer metric
misleads on open edges and bead chains stacked against a band; judge those on close-up
renders against the vendor's.

### 8. Make weights follow the body: `harmonize_weights.py`, `rebind_region_weights.py`

Garments that clip only **in motion** usually lack the body's weights where the skin
moves. For garment vertices near the body `harmonize_weights.py` samples the body's own
weights (4 nearest body vertices, inverse distance).

- `--mode flesh` (default): only the jiggle/flesh groups. Use it after loosening
  flesh PhysBones (dancing), when the skin jiggles under static cloth. Flesh weight is
  capped at 0.85, the vertex's other weights are rescaled to the remainder, vertices
  dominated by the garment's own chains keep their dynamics, and vendor weights stay
  where the body has no flesh weight.
- `--mode full`: every body group. Use it for extreme-pose clipping on humanoid bones
  (hips vs leg in a squat, elbows) on **limb-following pieces** (sleeves, gloves,
leggings). For straps and harnesses crossing secondary-motion regions, retain their vendor
weights and fit the geometry if full transfer distorts them in motion.

```powershell
& $blender --background ExampleOutfit_05_layers.blend --factory-startup `
    --python tools\blender\fit\harmonize_weights.py -- `
    --garments "ExampleOutfit Top|ExampleOutfit Shorts" --flesh-groups "ChestSecondary|SeatSecondary|ThighSecondary" `
    --out ExampleOutfit_06_harmonized.blend
```

`--flesh-groups` takes **substrings of your body's vertex-group names**. Substitute your
rig's own group names for the fictional examples above. Run the tool once
without it: the error lists the body groups that are not humanoid bones, which is
where the jiggle groups are. Do not list humanoid bones there. Keep hand-fitted drape
regions out of the selection, or narrow `--near` (a skirt may only want its waistband:
`--near 0.012`). Bones are never added or removed, so an in-place FBX swap keeps
working.

"The garment's own chains" are the bones the graft added: read from the graft record on
the armature, or from `--base-bones <base.blend|bones.json>` (bones beyond the base
skeleton). The report says which (`chain_source`) and lists `chain_groups`. Garment weight
on a base bone the body does not weight (an unsimulated centre chest root, say) is listed
as `zero_body_base_groups`: full mode replaces it, flesh mode leaves it and says so. Fix
those regions with `rebind_region_weights.py`:

```powershell
& $blender --background ExampleOutfit_06_harmonized.blend --factory-startup `
    --python tools\blender\fit\rebind_region_weights.py -- `
    --region-prefix ChestSecondary --garments "ExampleOutfit Top|ExampleOutfit Corset" --soft "ExampleOutfit Charm" `
    --swing "ChestSecondary_L|ChestSecondary_R" --out ExampleOutfit_06b_rebind.blend
```

For every garment vertex whose nearest skin point carries weight on `--region-prefix`
bones, the body-bone part of its weights is blended toward the body's barycentric weights
there; grafted chains keep their exact share and the rest geometry is untouched.

| Option | Default | Meaning |
|---|---|---|
| `--region-prefix` | (required, repeatable) | body bones of the region, e.g. `ChestSecondary` |
| `--soft "A|B"` | none | ornaments: targets smoothed `--soft-smooth` (12) passes, whole mesh tracked |
| `--rigid "A|B"` | none | one symmetric (L/R averaged) weight set for the whole mesh |
| `--solid "A|B"` | none | props resting on the region: every loose part moves as one unit |
| `--swing "A|B"` | body-weighted region bones | bones the self-audit swings together (repeatable: one set per flag) |
| `--ramp-lo`, `--ramp-hi` | 0.01, 0.12 | body region weight where blending starts / is full |
| `--near`, `--far` | 0.030, 0.070 | full blend within, no blend beyond this distance to the skin (m) |
| `--mask-smooth`, `--target-smooth` | 3, 6 | smoothing passes over the garment (the target smoothing stops tearing at the centre panel) |
| `--island` | 0.06 | loose parts smaller than this (m) move as one unit |

The self-audit swings the `--swing` bones by +-15 and +-28 degrees about their local X and
Z axes before and after; `summary` per garment gives motion-induced inside vertices, their
depth, worst edge stretch and edges stretched over 2x, before and after.

### 9. Audit again, in pose: `pose_clip_audit.py` and `pose_bake_clearance.py`

```powershell
& $blender --background ExampleOutfit_06b_rebind.blend --factory-startup `
    --python tools\blender\fit\pose_clip_audit.py -- `
    --garment-prefix ExampleOutfit --heels-key Heels --swing "ChestSecondary_L|ChestSecondary_R" --render-dir renders\ExampleOutfit\poses

& $blender --background ExampleOutfit_06b_rebind.blend --factory-startup `
    --python tools\blender\fit\pose_bake_clearance.py -- `
    --bake "squat:ExampleOutfit Leggings" --bake "elbowflex:ExampleOutfit Sleeves" `
    --heels-key Heels --out ExampleOutfit_07_posefix.blend
```

The audit poses the armature (default poses: `squat`, `elbowflex`, `elbowflex2` and each
leg lifted sideways on its own to 30/60/90 degrees, `side_leg_L_30` ... `side_leg_R_90`)
and reports vertex burial, depth, motion-induced burial, worst edge stretch,
and crossing garment/body triangle pairs. Zero buried vertices can coexist
with crossing triangles. The crossing metric excludes coplanar and endpoint-only
contact and uses geometry before material opacity. `achieved` reports the
bone's rest-to-pose rotation relative to its parent, including twist, and its
world-space tail displacement. `--swing "Bone|Bone"` adds +-15/+-28 degree swings of those
bones about their local X and Z axes (jiggle bones: regions that do not follow the skin show
up as `motion`); `--no-file-poses` runs only the swings. It renders back and three-quarter
views per pose with `--render-dir`. Fix humanoid-bone clipping with `harmonize_weights.py
--mode full` on limb-following pieces, then `pose_bake_clearance.py`: it pushes buried
vertices out in the pose and carries the correction back to rest through each vertex's
inverse skinning matrix. The bake then re-measures the final geometry in rest
and every requested pose. Review the reported crossings, burial and stretch
before keeping the result.

**Poses file.** `poses_default.json` keys poses by humanoid role. A value is either
`[x, y, z]` pose-bone Euler degrees in each bone's LOCAL space, or
`{"axis": [x, y, z], "deg": d}`: d degrees about a WORLD axis (Z up, avatar facing -Y, its
left side at +X), converted into each bone's own frame, so it bends every rig the same way
whatever its bone rolls (the side-leg poses use this). Local axes follow each rig's bone
rolls, so check the renders and `achieved` once per base: the squat must fold the legs
forward and the elbow poses must bring the forearm toward the shoulder. If one bends the
wrong way, copy the file, flip the sign or move the angle to another axis (or rewrite it
as a world-axis entry), and pass `--poses my_poses.json` (a `"bone_map"` object inside the
file works like `--bone-map`). `elbowflex` and `elbowflex2` exist because the correct elbow
axis differs between rigs; drop the one that bends backwards. Tiny residuals where two body
parts pinch the garment (elbow pressed into a waist strap) are not reachable in real motion
and can stay.

### 10. Copy body shape keys onto garments: `propagate_shape_keys.py`

A garment over a region that a body shape key moves floats or penetrates whenever
the key is on (foot-reaching pieces on a base that rests with a heels key at 100, or
a body-shape slider). Each garment vertex near the body's basis surface takes the
interpolated delta of the nearest body face, smoothed over the garment, into a
same-named key. VRCFury and Modular Avatar blendshape actions drive every renderer
that has the key name, so no extra wiring is needed.

```powershell
& $blender --background ExampleOutfit_07_posefix.blend --factory-startup `
    --python tools\blender\fit\propagate_shape_keys.py -- `
    --key Heels --garments "ExampleOutfit Tights|ExampleOutfit Shoes" --out ExampleOutfit_08_keys.blend
```

`--gate` (default 0.05 m) limits it to vertices near the body, so wings and loose
pieces stay untouched. Keys are appended last (an existing key of that name is
removed and re-added), keeping Unity's index-based blendshape weights on older keys
valid. It copies the garment's current basis, so run it once the garment sits where
you want it; later pushout and pose-bake passes carry existing keys along. The report's
`gap_before_mm` / `gap_after_mm` are the moved vertices' distance to the keyed body
without and with the new key. Compact ornaments (gems, beads) on a body-proportion key keep
their size better when moved rigidly by their mean delta; this tool smooths but does not do
that.

### 11. Export and verify: `export_fbx.py`, `compare_fbx_meshes.py`

```powershell
& $blender --background ExampleOutfit_08_keys.blend --factory-startup `
    --python tools\blender\fit\export_fbx.py -- `
    --garment-prefix ExampleOutfit --out exports\ExampleBaseExampleOutfit.fbx
```

Choose a fresh output. The tool checks a sibling candidate and promotes only
a verified FBX. A failed candidate is not a Unity input. Armature influence
masks are unsupported. Bake them on a copy before verification.

Exports the armature plus the chosen meshes with fixed settings (FBX_SCALE_UNITS,
no baked space transform, -Z forward / Y up, Y primary / X secondary bone axis, no
leaf bones, all bones kept), then re-imports the file into an empty scene.
Verification checks the exact mesh names, vertex and key counts, material slot
names in order, bone names and parents, and normalized per-vertex bone weights
within an absolute tolerance of 0.0001. Outfit exports must exclude the body and
face. Use `--verify-existing FILE` in place of `--out FILE` to compare an
existing FBX to the source blend without rewriting it.

- **Outfit FBX** (added to the avatar with VRCFury or Modular Avatar): armature +
  outfit meshes only. Never include the body, or the outfit can render on a ghost body
  tied to the FBX's own skeleton.
- **Whole-avatar FBX** (replacing the avatar model): add `--include-body` and
  `--extra "Hair|Ears"`.

A garment must have a matching Armature modifier and effective bone weights on
every vertex. Use `--ignore-weight-group "Mesh=Mask"` for a known non-deformation group.
Use `--rigid "Mesh=Bone"` for an intentionally unskinned object parented directly to the
named bone. Both options are repeatable and recorded in the report. A shape key left
non-zero produces a warning. After swapping a re-exported FBX
into a Unity project, run the bone repair tool and check every skinned mesh for null
bone references before uploading; broken references only show in motion.

Re-exporting a fix from an older `.blend`? First prove it still reproduces the live FBX:

```powershell
& $blender --background --factory-startup --python tools\blender\fit\compare_fbx_meshes.py -- `
    --a exports\ExampleBaseExampleOutfit_live.fbx --b exports\ExampleBaseExampleOutfit_check.fbx
```

It compares per mesh the vertex positions (`--pos-tol-mm`, 0.05), skin weights
(`--weight-tol`, 0.001), shape-key names and the bone list, and lists `geometry_diff`,
`weight_diff`, `only_a`, `only_b` and `identical`. FBX bytes are not deterministic, so a
hash cannot do this. `--fail-on-diff` exits 1 on any difference. After the fix only the
meshes you meant to change may differ.

### 12. Clean up bones: `strip_unweighted_bones.py`

Deletes extra bones (bones not in your base skeleton) whose whole subtree carries no
weight on **any** mesh in the file, plus their empty vertex groups. Base bones such as
PhysBone roots and end bones are never candidates.

```powershell
# see what would go
& $blender --background ExampleOutfit_01_graft.blend --factory-startup `
    --python tools\blender\fit\strip_unweighted_bones.py -- --base-bones ExampleBase.blend --check
# apply
& $blender --background ExampleOutfit_01_graft.blend --factory-startup `
    --python tools\blender\fit\strip_unweighted_bones.py -- --base-bones ExampleBase.blend `
    --out ExampleOutfit_01b_stripped.blend
```

`--base-bones` reads the armature (same `--armature` name) from the untouched base
`.blend`, or a JSON list of bone names. `--prefix Hair_` limits candidates to one
family, for example the chain of an accessory mesh you deleted; it also works without
`--base-bones`.

### Base check: `find_duplicate_shells.py`

Scan a new base for overlapping duplicate shells. They can z-fight and appear as missing pieces.

```powershell
& $blender --background ExampleBase.blend --factory-startup `
    --python tools\blender\fit\find_duplicate_shells.py --
& $blender --background ExampleBase.blend --factory-startup `
    --python tools\blender\fit\find_duplicate_shells.py -- --apply --out ExampleBase_shellfix.blend
```

Dry run by default. Pairs are loose parts with the same vertex count (`--max-verts`, 128),
centroids within `--centroid-mm` (2) and vertices matching within `--match-mm` (0.5) on
average; the shell farther from the main surface is kept, the inner one deleted (shape keys
kept). `--mesh` scans another mesh than the body. It changes the topology: re-export every
outfit from the fixed base.

## All tools

| Tool | Purpose | Writes |
|---|---|---|
| `graft_outfit.py` | vendor FBX onto your armature: fold, re-rest, graft weighted chains, repair unweighted vertices, rebind | `--out` .blend + `.graft.json` |
| `audit_vendor_baseline.py` | each piece's distance to your body vs the vendor piece's distance to the vendor body, with base choice and bone buckets | report only |
| `audit_shape_fidelity.py` | per-vertex shape change vs the vendor original, bbox, set consistency | report only |
| `conform_body_key.py` | move garments by your body's own reshape (stock key), authoring the key if needed | `--out` .blend |
| `restore_from_vendor.py` | move part of a garment back to the vendor's shape by its weight on chosen bones (re-rested toes), then clear it | `--out` .blend |
| `seat_shoes.py` | sole-to-insole gap per side; `--apply` moves the shoe and its bones rigidly to a target gap | report, or `--out` .blend with `--apply` |
| `rig_static_pieces.py` | rig unrigged meshes (transfer / bone / feet) | `--out` .blend |
| `pushout_clearance.py` | push garments out of body + face to a clearance | `--out` .blend |
| `audit_layers.py` | outer-inside-inner share per layer pair, vs the vendor | report only |
| `layer_pushout.py` | push an outer garment off inner garments | `--out` .blend |
| `unpush_covered.py` | revert body clearance on inner vertices an always-worn outer layer covers | `--out` .blend |
| `harmonize_weights.py` | body-sampled weights on near garment vertices (flesh / full) | `--out` .blend |
| `rebind_region_weights.py` | a garment region's weights onto the body's own bones there, with a swing self-audit | `--out` .blend |
| `audit_fit.py` | rest-pose fit statistics per garment, flat and heeled | report only |
| `tighten_fit.py` | placed fabric, optional weight transfer, rigid trim and local clearance | new blend and report |
| `audit_rest_clipping.py` | same signed rest clipping screen as automatic fit, including depth and triangle crossings | report only |
| `pose_clip_audit.py` | buried vertices, motion-induced burial, edge stretch and achieved angles in extreme poses and jiggle swings, optional renders | report (+ PNGs) |
| `pose_bake_clearance.py` | pose-space pushout carried back to rest | `--out` .blend |
| `propagate_shape_keys.py` | copy body shape keys onto garments | `--out` .blend |
| `export_fbx.py` | fixed-settings FBX + re-import verification | `.fbx` + report |
| `compare_fbx_meshes.py` | two FBXs mesh by mesh: positions, weights, keys, bones | report only |
| `render_fit_sheet.py` | Workbench contact sheet, flat colour per garment | PNGs |
| `strip_unweighted_bones.py` | delete weightless extra bone subtrees | `--out` .blend (or `--check`) |
| `find_duplicate_shells.py` | coincident duplicate loose parts (z-fighting) on a base | report, or `--out` .blend with `--apply` |
| `poses_default.json` | default extreme poses by humanoid role (local or world-axis) | - |

## Smoke test

```powershell
& $blender --background --factory-startup `
    --python tools\dev\blender_smoke\fit_tools_smoke.py -- --blender-out $env:TEMP\fit_smoke
```

Builds a synthetic base, a stock and a wrong base, and a vendor outfit
(`tools/dev/blender_smoke/fit_fixture.py`, no purchased assets), runs every tool above
as separate Blender processes, and prints PASS/FAIL per check (exit code 1 on any
failure). Logs land in `<out>\logs`. `--skip-render` skips the contact sheet on machines
without a GPU.
