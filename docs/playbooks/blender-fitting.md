# Blender fitting

There are two ways to get a purchased outfit onto your base, and most bad results come
from using the wrong one. The auto fit shrinks cloth toward your body with Elastic
Clothing Fit and rebuilds weights from your body with Robust Weight Transfer. The
checkpoint (graft) flow keeps the vendor's geometry and weights, grafts the vendor's extra
bones onto your armature and leaves shaping to a human. Probe the rigs first; the numbers
usually pick the style. When a fit looks wrong, measure it against the vendor's own fit
before changing anything ([below](#diagnose-against-the-vendors-own-fit)). Weight and bone
details live in [weights-and-bones.md](weights-and-bones.md).

## Fork, don't edit the base

**Never write the base `.blend`; save a per-outfit working copy first.**
Open the profile's `blender_base_blend` and immediately save as a new file in
`blender_output_dir`. Keep dated checkpoint files per phase so a bad pass costs one step,
not the outfit. See [backup-and-safety.md](backup-and-safety.md#blender-files).

**Pin one Blender version for pipeline base files.**
A `.blend` saved in a newer Blender may not open in the Blender your headless pipeline
runs. Set `AVATAR_PIPELINE_BLENDER_EXE` or the profile's `blender_exe` explicitly;
auto-detection can miss Steam installs.

**Zero every non-Basis shape key on the body and garments before a scripted fit or
graft.**
A leftover preview weight changes the surface every probe measures against. Assert all
keys are 0 and fail loudly otherwise; set a key deliberately only when that is the fit
reference (for example a heels pose, below).

## Choose the fit style

| | Auto fit | Checkpoint (graft) |
|---|---|---|
| What it does | Align, shrink toward the body, transfer weights from the body, push out | Align, orient, graft vendor-only bones, keep vendor weights, parent, export |
| Best for | Body-hugging garments made for a base with different proportions | Flowy, flared, winged or sculpted garments; rigs that already match yours |
| Bind pose in Unity | Yours (weights come from your body) | The vendor's, unless the rigs match or you re-rest |
| Risk | Crushed detail, collapsed flares | Floating or rotated pieces when rest poses differ |

**Probe bone alignment before fitting; the numbers choose the style.**
Compare the head positions of humanoid bones present on both armatures. Within a few mm,
the vendor weights are already usable and grafting is the clean path. A uniform offset
means translate first. Large differences that vary per bone call for a re-rest or the automatic fit.

**Never shrink-wrap flared, flowy, winged or sculpted garments.**
A nearest-surface fit can pull skirts into the legs and flatten sculpted detail. For rigged
flowy outfits, graft the vendor's bones and keep the vendor weights. For unrigged skirts
and dresses, scale the hem to clear the hips, hang the waistband from the hip bone (or the
bodice from the chest) and only transfer weights.

**Offer a clean checkpoint alongside the auto fit.**
Many creators prefer an undeformed, oriented, bone-grafted checkpoint to shape by hand,
then want the Unity side automated. Produce both and ask which one to carry forward. For
structured pieces, compare a graft without re-rest against a hand-seated version before
wiring either one.

**Don't wire a raw checkpoint into Unity when the vendor's rest pose differs from yours.**
A mesh at rest always renders where it was modelled, so a Blender preview cannot show a
bind-pose problem. After Unity rebinds to your skeleton, a rotation mismatch shows as a
garment lying down or behind the body and a height mismatch as a garment sitting too low.
Re-rest, transfer weights, or render the posed avatar in Unity before trusting it (see
[qa-and-verification.md](qa-and-verification.md#bind-pose-and-export-integrity)).

**Classify each mesh's role, and fit one mesh per call.**
Heavy outfits fitted in one call can lock Blender for minutes, and one failure poisons the
batch. Decide each mesh's role by where it sits on the body, not by name regex alone.

| Role | Handling | Examples |
|---|---|---|
| Tight | Strong fit | Bodysuit, leggings, sleeves, gloves, stockings, corset |
| Default | Moderate fit | Most tops, dresses, ambiguous pieces |
| Loose | Light fit with falloff | Capes, robes, oversized hoodies |
| Rigid band | Tight fit, no push-out | Belts, straps, garters, cuffs, chokers, chains |
| Rigid prop | No fit; nearest-body weights or one bone | Heels, hats, glasses, halos, horns, wings |
| Free accessory | No fit; weights only | Hair, ears, tails, loose decorations |

**Match role keywords as whole words after splitting PascalCase.**
Substring matching misfires: `ring` matches inside a vendor's name, while `PartyHat` should
still match `hat`. Split `PascalCase`, lowercase, then compare words.

The default style comes from the profile's `fit_preferences.default_style`; the Blender
entry point is `tools/blender/outfit_pipeline_cli.py` and the graft, push-out and audit
helpers live in `tools/blender/fit/`.

## Alignment and orientation

**Apply location, rotation and scale on imported meshes before any proximity operator.**
FBX import stores the Y-up to Z-up conversion as an object rotation (often -90 degrees on
X), while your body may carry a different object rotation. Elastic Clothing Fit, Robust
Weight Transfer and BVH probes compare mesh-local coordinates. Symptoms when you skip this:
the fit "completes" without moving vertices, weight transfer falls back to point
inpainting with only a handful of groups, push-out moves 0 vertices, and previews show the
outfit lying on the floor.

```python
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
```

**Align by the per-axis median offset of shared bones.**
A vendor rig can sit uniformly above or below the target. If a synthetic rig's shared bone heads
all have the same offset, the per-axis median of the `head_local` differences gives the translation.
For mesh-only FBXs, estimate per-bone positions from the centroid of vertices weighted 0.5 or more
to each bone. An outfit's bounding box shifts with its silhouette, so verify any bounding-box estimate.

**Re-rest per-bone offsets with translation only.**
Move each vertex and grafted bone by its weight-blended per-bone rest translation.
Blending full rest matrices also mixes bone roll, which can shear surfaces and distort rigid pieces.
Uniform height offsets require only translation. `graft_outfit.py` re-rests when the worst shared
bone deviation exceeds 5 mm. Check the trigger and the garment's weights before using it.

**Read which bone tripped the re-rest, and check the bones the garments actually weight.**
The gate looks at every shared bone, including bones with no garment weight. In a synthetic
example, a shifted finger trips re-rest on a cape that has no finger weights. If the weighted bones
disagree, blending their deltas can pull the cape onto the body. Compare the standoff with and
without `--no-rerest`. Review `rest_deviation_weighted_mm` (with each bone's weight mass),
`rerest_trigger_weighted` and `weighted_delta_spread_mm` (how non-uniform the transport is).
a large spread. If only head, ear or chest secondary bones deviate, try skipping re-rest and use
the [vendor-baseline sweep](#diagnose-against-the-vendors-own-fit). An outfit authored in a
heeled stance still needs the Hips drop and a separate height check.

**Transport a deliberately offset sub-rig rigidly with its parent, every time.**
A deliberately offset chest sub-rig should move with its parent. Exclude it from the re-rest
gate and give it its parent's transform if another bone trips the gate. Otherwise, garments
weighted to that sub-rig can pull away from the body.
`--rerest-exempt-prefix ChestSecondary` uses the nearest non-exempt parent's delta
(`--no-exempt-rigid` disables that override). `--rerest-rigid "ChestSecondary=Chest"` sets it
explicitly. Substitute your rig's exact names and cover the entire sub-rig, including vendor
chains named for it. Check straps where weights transition between the sub-rig and its parent.

**Check decorations separately after a re-rest.**
A bow weighted to both leg and chest bones can move differently from the dress it decorates.
A shared-bone prefix override may also change the dress. Correct the ornament rigidly after
the graft, or graft it in a separate `--no-rerest` pass. Compare the two at the same stage.

**Find vertices with no weight at all before a re-rest.**
Unweighted vertices stay at the vendor stance and can produce spikes. `graft_outfit.py` gives
each one the weights of a weighted edge neighbour and the mean displacement of those neighbours,
flood-filling short runs (report: `unweighted_verts`, with `--keep-unweighted` to only
report). Meshes with no weights at all are listed as `unrigged_meshes`: rig those with
`rig_static_pieces.py`.

**Drop heeled-variant imports by the Hips height difference when you skip the re-rest.**
Outfits authored on a base's heeled variant stand several centimetres higher. With a
re-rest the per-bone transport removes that; without one (`--no-rerest`), translate the
whole import (meshes and bones) by vendor Hips Z minus yours before grafting
(`--drop-to-hips`). The reverse also happens: some flat sets rig the feet raised onto
platform soles, so move the shoes down by the foot delta after re-resting the body pieces.

**Distrust automatic orientation on winged or floaty outfits, and check a side render.**
A rule that rotates -90 degrees on X when the outfit's Y/Z extent ratio is large mistakes
wings, floaties and capes for a Y-up mesh and tips the outfit onto its back. After
transforms are applied, most outfits are already upright, so allow rotation to be disabled
or forced per outfit. A "tiny, so scale by 100" rule is equally hazardous for accessory-only
FBXs. Diagnose with the mesh-versus-bone displacement at rest.

**Move parked vendor sub-parts onto their limb before binding.**
Some vendors park sleeves or gloves beside the body at display positions with valid
weights, so they ride the limbs at a large offset. Find connected islands whose centroid is
far from skin and translate them onto the matching limb.

**Align attachments by their attachment slice, not the whole mesh.**
For cuffs, earrings and limb pieces, use the centroid of the top or bottom 10% of vertices
that meet the body.

**Rotate A-pose assets onto a T-pose base per side, and check the sign.**
Split at X=0 and rotate each half about its shoulder. A positive Y rotation in Blender
moves +X toward -Z, so the two sides need opposite signs; verify with a back view.

## Diagnose against the vendor's own fit

For a package sold without a base body, run `audit_vendor_baseline.py` with
`--no-vendor-body`. Inspect the gap to your body and the shape-fidelity
measurements. The comparison with the vendor's body is unavailable in this mode.

**Measure each piece twice: against the vendor's base body and against yours. The
difference is the error.**
The vendor's fit is the design reference. A decoration can sit well away from the body by
design. `audit_vendor_baseline.py` takes the vendor FBX and the vendor's base body and reports
per piece the median and p10 signed distance on both sides and the
deviation. Thresholds that worked: within 8 mm of the vendor's fit passes; more than 8 mm
off is a finding; a p10 below -3 mm where the vendor's is not means buried; more than 5 mm
tighter than the vendor means a loose piece lost its silhouette.

**Measure against the base the vendor actually fitted to, chosen by measurement.**
Flat and heeled stances can give very different distances for the same garment. Pass every
candidate base. The tool chooses the one where the most vendor pieces sit within 10 mm
of the body. Probe the rig even when the FBX name names a stance. When no candidate seats a
piece, the outfit is reported as unmeasurable.

**Check each outfit's height on its own; a fit audit can pass an outfit at the wrong height.**
An outfit authored on a heeled stance may sit too high even when its nearest-surface scores
look good. Read the graft report's Hips delta, compare landmarks such as waistband and knee
height with the vendor's original, and inspect a side render. Verify that the automatic base
choice matched the outfit's stance. The shape-fidelity audit removes the median offset, so check
height separately.

**Bucket every fit number by each vertex's dominant bone.**
A whole-piece median can hide a misplaced panel. Check the worst bone buckets when the
garment keeps the vendor's vertex order. For example, a large toe offset with small differences
above the ankle points to a stance mismatch.

**Compare the custom avatar mesh with the stock mesh before attributing a fit problem to body shape.**
With shared topology, diff the two bodies per vertex (radial distance, bucketed by bone).
For a synthetic example, suppose a custom body is 5 mm narrower at the thigh and unchanged at
the hips. A garment that grows around both regions deserves a closer look. Check which body
shape keys have nonzero weights.

**Never pick a fit candidate on distance to the body alone; also measure shape fidelity.**
Pushing cloth toward the body can improve its distance score while stretching a skirt or
lifting its waistband. `audit_shape_fidelity.py` compares with the vendor original vertex by
vertex after removing the stance offset. For a synthetic panel, growing from 200 to 220 mm in Z
with unchanged width and depth trips its vertical-stretch rule (Z grows over 10 mm with X and Y
within 5 mm). Geometry moved away from the body can read 0% buried.

**Keep a garment set consistent: never accept a transform that moves a piece its
neighbours didn't move.**
Pieces transported differently can separate and show skin. Run the shape audit on every
piece of the set, including pieces the fit pass didn't move.

**A loose garment far tighter than the vendor's has lost its silhouette.**
Loose garments are meant to stand away from the body. A large negative deviation from the
vendor baseline can reveal a lost silhouette. Compare the graft before and after re-rest to
identify where the distance changed.

**When a defect is reported, compare the weights with the vendor's first, to clear them.**
Compare each mesh's dominant-bone counts and weight mass with the vendor FBX. A high-waisted
garment can legitimately ride chest or spine bones. Check that any nearby accessory chain
actually carries weight before including it in the diagnosis.

## Refit from the vendor file, not on top of old fixes

This recipe binds the garment on the vendor body and releases it on the reshaped body.
The full order below has not been verified with the repo's tools. Compare the result with
the original fit in motion.

**When a shipped fit is bad, regenerate it from the vendor file in one pass instead of patching
it.**
Check for untransferred body reshapes, unapplied stance changes, re-rest displacement and
overdone clearance. Start with the vendor mesh and preserve its relationship to the stock body:
bind the garment to the stock surface and apply the matching body shape-key displacement. Use
the stance drop as needed, keep hard accessories rigid, and clear only newly buried spots. See
[weight harmonization](weights-and-bones.md#harmonizing-garment-weights-for-motion) for motion
and [the author's results](../results.md) for the prototype measurement. The public
[fit tools](../../tools/blender/fit/README.md) document their tested stages. Use the old fit as
the before image and review changes piece by piece.

**Check how earlier fit edits were made.**
Check whether you set the shape deliberately. If an automatic pass changed a
piece substantially, compare the new fit directly with the earlier shape and vendor original.

**Fit first: if your static fit buries less than the vendor's own fit, stop changing the mesh.**
On six outfits held for motion clipping, the refit sat inside the body less than the vendor's own
fit on the vendor's body in every static pose. Their remaining clipping in motion came from the
vendor's weights (front panels blended between thigh chains and hips) or cloth hanging far past
its chain bones ([physbones.md](physbones.md#collision-checks-a-soft-budget)).

**After a refit, re-check everything downstream: colliders, motion and every root that wears a
copy.**
A refit moves garment bones. A closer fit sank further into the hips once PhysBones settled, and
left chain bones inside a fitted thigh capsule at rest, so the zero-push gate and the motion study
have to run again ([physbones.md](physbones.md#standing-sag)). Roots that wear an old copy of a
garment mesh, or unpacked prefab roots, get nothing from a new FBX until their copies are
repointed or rebuilt and their bones synced.

**Judge a fit with an always-on underlayer hidden.**
A lining can show through a closer fit around the chest or centre-line creases when the avatar
moves. Hide the underlayer while reviewing the fit to see where the garment itself clips, then
check the desired visible layers separately in motion.

**Clear small residual burial outward only, per vertex, without mirroring.**
Push buried vertices outward and feather the result into their neighbours. Set a small
clearance target and cap movement. Bodies can be asymmetric, so measure both sides separately.
Mask out small details such as glove fingertips if a clearance pass distorts them.

**Compare with the vendor's promotional pictures.**
Render your fit textured from the vendor's camera angles and check that skin, cloth and
underlayers appear in the intended places.

## Elastic Clothing Fit settings

Observed with Elastic Clothing Fit 1.0.6.

**Keep fit amount at or below about 0.85.**
At 0.90 and above the fit can pull vertices through the body, flatten the chest silhouette
and collapse garment geometry. Starting presets include tight at about 0.85 with a 2 mm
offset and no falloff, and default at about 0.78, 4 mm, with smooth proximity falloff
ending at 4.5 cm; loose about 0.55, 12 mm, falloff ending at 15 cm. Clamp values loaded
from older config files too, because a restored config can bring a collapsing value back.

**Measure multi-pass compounding instead of trusting a formula.**
Each pass fits the result of the previous one. Render copies fitted with one and three passes
and compare garment-to-skin distance and silhouette. Start with one pass near 0.85, proximity
falloff ending around 4 cm, and no post-Laplacian smoothing.

**Leave the proxy hull off unless you retest it on your version.**
The hull option duplicates the body with an operator that fails in scripted and MCP
contexts, and the add-on then silently fits against the body directly. If you patch it,
replace the function in every module that imported it (the add-on binds the name at import
time), and restore the originals afterwards.

**Script it through scene properties, clear blockers in an override, and always apply or
cancel the preview.**
`efit.fit` reads `scene.efit_props.clothing_obj` and `body_obj`, not the selection. The
cloth may not have shape keys or unapplied modifiers, so run `efit.clear_blockers` inside a
`temp_override` that sets the active, selected and editable objects to the cloth. After each
fit call `efit.preview_apply` (or `preview_cancel` on error); a leftover preview makes the
next mesh fail with "context is incorrect".

**Verify that the fit moved vertices, every run.**
Operators can report success headless or over MCP and change nothing. Twice, on real
outfits, `efit.fit` returned FINISHED and echoed its settings in background Blender while
the mesh came out byte-identical, and once a live "Fit applied" wrote nothing on a heavy
scene; yet the same headless call moved this repo's synthetic smoke-test garment 5.7 mm,
so it is not always a no-op. The automatic fit now measures each mesh: the DONE payload
lists `fit_unchanged` and `fit_moved_mm`, and an unchanged mesh prints a WARN. If a mesh did
not move, fit it in a live Blender session or treat the result as unfitted.

**One-sided clipping comes from the vendor mesh or weights, not the fit settings.**
Shrink-wrap and BVH lookups are symmetric. If only one side clips, audit the outfit's
left/right weight ratios (one vendor mesh drove its right side 2-4x harder) before touching
your base or the global settings.

## Push-out and clearance

**Conform garments to a reshaped body by the body's own reshape, not by a
surface-to-surface retarget.**
When your body is a sculpted copy of the vendor's stock body (same topology), keep a shape
key on it that reverts it to the stock shape. The reshape at every body vertex is then
known exactly: basis minus stock. `conform_body_key.py` moves each garment vertex by that
delta, interpolated at its nearest point on the stock-shaped body; vertices more than 60 mm
away (bows, flared hems, charms) follow the nearest anchored vertex of their own mesh, the
field is smoothed four passes, every shape key moves along and grafted bones move with the
vertices they drive. It can author the stock key from the stock `.blend` or FBX
(`--stock-source`). Where your body equals stock the delta is about zero, so include the
whole soft set; layered pieces get one delta and stay consistent. Keep rigid props such as
shoes out. For a synthetic example, a custom body narrower at the thighs can leave
close-fitting legwear suspended after a plain graft. Compare the conform to the stock fit at
the thigh and at unaffected landmarks, such as the hem and waistband.

**Use a surface-relative retarget only as a judged fallback, piece by piece.**
A retarget maps each vertex's height above the nearest stock-surface point onto the
matching point of your surface. The two surface lookups can slide vertices, bury panels or
stretch hems. Use it when topology differs from the stock body. Generate graft-only and
retargeted candidates and keep a piece only when it wins on both the vendor baseline and
shape fidelity
([above](#diagnose-against-the-vendors-own-fit)).

**Never use radial push-out to seat an oversized garment.**
Radial push-out can balloon a shirt that already stands away from the body. Seat the garment
first and use push-out only for small residual intersections.

**Probe the body and head together, side-matched, with arms excluded only for sleeveless
torso pieces.**
Many bases are a headless body plus a separate head, and hood or collar vertices measured
against the neck stump read as 10 cm+ penetrations. Tag vertices and triangles by their
dominant `_L`/`_R` group and never let a left vertex probe right-side triangles, or
inner-thigh vertices oscillate between legs. In T-pose an underarm vertex reads as inside
the arm, so sleeveless torso pieces should probe a surface built from triangles not mostly
weighted to arm or hand bones (`pushout_clearance.py` `:noarms`). Anything that covers the
arms (a blouse with sleeves or a top with arm cuffs) probes with arms. Include the arms when
probing gloves so the surface includes the fingers.

**Push along body normals with convergence guards.**
Sample triangle centres and edge midpoints as well as vertices, because fabric sags through
domes between vertices. Only act where the face is roughly parallel to the body (absolute
dot above 0.3), the hit is shallow (above about -15 mm; deeper hits span a concavity) and cap
movement at about 4 mm per round. Skip vertices whose normal is near-perpendicular to the
probed body normal (the centre-line crease). Run one smoothed pass, then un-smoothed hard-clamp
rounds, because smoothing dilutes sharp local penetrations. Offsets that worked: about 3 mm
for tight clothing, 1 mm for loose, 5 mm for tight garments over sharp features.

**Leave rigid bands out of push-out.**
Belts, straps, garters, cuffs, chokers and chains are rigid loops; a uniform push leaves a
visible floating hoop. Slight clipping reads better. Tighten deformable bands instead and
check from the side.

**Leave or revert clearance where the vendor seats a piece into the body on purpose.**
Tail roots set into the body and a heel-warmer collar sitting inside the shoe are hidden by
design. Compare the positions and layer order with the vendor's fit before applying clearance.

**Move every shape key when a script moves the basis, and the mesh with the key.**
Shape keys store absolute positions. Moving only basis vertices silently changes every
key's effective delta, and activating a key drags vertices back. When a script edits the
key data instead, write the reference key back into the mesh vertices, or tools that read
the vertex coordinates (grafts, audits, the exporter's rest pose) see the stale shape.

**Render before chasing deep push-out numbers.**
The deepest "penetrations" are usually multi-layer garment interiors, designed holes (torn
stockings) or the inside face of a choker. The numbers flag candidates; the render decides.

**Fill the garment instead of shrinking it when it was sculpted for a bigger body.**
Automated settling (nearest point, normal rays, shrink-wrap plus smoothing) destroyed an
authored chest window in several attempts. Keep the vendor geometry, harmonize weights,
and grow the body with a rest shape key set in the `.blend`. Then re-run clearance on every
chest garment against the grown body; setting the key without re-clearancing pierced the
suits.

**Bring cups shaped for a larger chest toward the body.**
Scaling about a bone pivot can drag the edges through the skin. Move vertices along the body
normal by the smallest local gap minus a target clearance, then smooth. Give outer shells
more clearance so the layers keep their thickness. Use the previous rule for authored frames
and windows.

**Give a sheer or thin top a body shape key that dodges it, driven by the top's toggle.**
Where a sheer top shows the body pressing through at its contact points, author a body key
that pulls the skin under the top inward to at least a 3 mm gap, with extra flattening at
the apexes. Confine it to about 55 mm around the tips: strings and ribbons pressing the
skin should read as tension, and including them carved creases. Cap the pull at about
5.5 mm and smooth it four passes. Append the key last and drive it from the top's toggle,
and zero its rest weight in Unity: a re-added index inherited a stale weight of 100.

**Classify chest exposure before refitting.**
If cloth exists over the area but dips between peaks, refit tighter. If the neckline simply
has no vertices there, no setting helps: add an underlayer toggle, extend the mesh or accept
it. Judge from a chest-height camera, not a full-body preview. When a top uncovers the body
only in motion, add a lining that copies the body's weights and shape keys. Start with a small
offset such as 1.2 mm, parent it under the top so its toggle controls the lining, and verify
clearance across poses and in a headset.

**Hiding the body under clothing with UV tile discard deletes fragments.**
Uncovered parts of a discarded tile become holes to the skybox. Read
[poiyomi-materials.md](poiyomi-materials.md#uv-tile-discard) before reaching for it.

## Layered garments

**After the body clearance pass, re-measure every layer pair against the vendor's own
overlap.**
The body pass seats every piece against the skin, so a tucked blouse can emerge through a
corset even though both pieces pass a body-clearance audit. Use the layer audit to compare the
share of outer vertices inside the inner surface and the worst depth with the same measurements
on the vendor FBX. Preserve intentional overlaps, such as bow tails crossing a skirt.

**Push an outer layer off an inner one when the body pass moved the inner one out.**
Seating a bodysuit against a reshaped body can push it through the stockings worn over it.
The layer push-out tool moves an outer garment clear of inner garments with a smoothed field.
Pass the bodysuit as the inner layer and the stockings as the piece to move. Audit the pair again
and check the rendered result. Keep rigid props out of the pass.

**Revert clearance on covered inner vertices only when the outer layer is always worn.**
Where an inner piece is tucked under an outer one, the body is hidden anyway and clearance
buys nothing. `unpush_covered.py` puts covered inner vertices back to their pre-clearance
position (covered: a ray along the body normal hits the outer layer within 40 mm) and
smooths the mask so the visible part keeps its clearance. When layers have independent
toggles, keep body clearance and judge each toggle combination on renders. The tool requires
the outer-always-worn flag.

**Judge necklaces, collars and bead chains against the vendor on close-up renders.**
Open edges and closely stacked bands can mislead the layer metric. A thicker neck can
move a lower collar farther than the choker above it during body clearance. Use the vendor's
close-ups to preserve the order and standoff of both layers, and check the result from the side.

**Read the vendor's shape keys for layer states.**
A key named like "`<Outer> On - Reverted`" means the basis is the tucked shape (for example a
blouse fitted inside a corset) and the key restores the free garment.
Turn it on whenever the outer piece is off; the toggle side is in
[vrcfury-scripting.md](vrcfury-scripting.md#outfit-toggle-patterns).

## Clipping checks

**Use clipping percentages to rank meshes, not as a pass/fail gate.**
A posed body against a rest-pose outfit can report false intersections. A skirt can also
enclose the legs as part of its design.
Gate hugging garments on the median garment-to-skin distance instead (hugging under about
12 mm, floating over about 25 mm) and confirm with renders.

**Don't chase the worst-buried ranking.**
Accessories anchored into the head or body can legitimately rank as deeply buried.

**Account for secondary-motion bones whose bind poses are offset.**
If the bind poses carry non-rest offsets, the body can appear a different size in Blender
and Unity, making an apparently clean garment clip in Unity. Compare bind poses with the
bone world positions and fit against the Unity-equivalent shape, or weight the garment to
the same chest bones.

**Check extreme poses, not just rest.**
Squats and deep elbow flex expose clipping that rest-pose push-out cannot fix; the cure is
weight harmonization plus pose-space clearance
([weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion)).
Lift each leg sideways on its own as well (30, 60 and 90 degrees): bands weighted to the
opposite leg and inner-thigh panels pulled by the thigh only show there. `pose_clip_audit.py`
ships those poses with world-axis definitions that bend every rig the same way and reports
the angle each pose actually reached.

## Heels

**Treat heels as rigid props: no elastic fit, no push-out, no clipping check.**
Heel soles through the floor are expected in a rest-pose file. Bind them to the foot bones
or give them nearest-body weights.

**Find out which heel mechanism your base supports.**
Many bases ship a foot-angle shape key the heels are rigged against, with no standard name
(seen: `kisekae_Foot`, `Foot Hill`, `heel`, `tiptoe`, Japanese names). Drive it from the
heels toggle rather than setting it permanently, unless the base already rests on it (next
rule). Bases without one can hide the bare foot with UV tile discard, or you can sculpt the
sole to sit inside the shoe, which needs no toggle. A foot-bone rotation toggle works on
desktop but full-body tracking overrides it.

**Heel-toggle recipe for compatible avatars.**
Use the heel toggle to show or hide the shoes without moving the armature or first-person
view. If the base rests on a tiptoe shape key, keep that key on in both states unless the flat
shoes need a different pose. If the base rests flat, drive the key from the heel toggle. Check
foot clearance at the value the shoes were authored for. Heeled shoes may sit below the floor
with this setup. Offer a lift as an option where the floor contact matters.

**Hide the bare foot inside a shoe with a body shape key on the shoe's toggle.**
Where a bare foot shows through a shoe, make a body shape key that pulls only the covered
part of the foot in and drive it from the shoe's toggle. Check the rest pose and movement
with the shoe on and the uncovered foot with it off.

**Probe the sole to see how far the shoe sinks.**
Measure the lowest shoe vertex in the worn pose. A negative sole height means the avatar sinks
by that amount (what a lift would have to add); a positive height means the shoes were
authored floating, usually for a pre-lifted heeled base. Verify in game either way.

**Move shoes rigidly when the vendor's heeled stance raises foot and toe bones by
different amounts, then seat them on the insole.**
If the vendor's heeled stance raises foot and toe bones by different amounts, a per-bone
re-rest can shear the shoe. Graft with the rigid-via-hips setting. With the heel key on, measure
the gap between the sole and each insole. Shoes can need different rigid offsets. Use the shoe
seating tool and aim for a small clearance above the insole, around 2–7 mm as a starting point.
Confirm on a render with the foot in its actual worn pose.

**After re-resting a garment from a heeled vendor rig, check every toe- or foot-weighted
piece.**
When the target arches its foot with a shape key and the vendor rests its foot bone at an
angle, re-rest can send toe-weighted vertices toward the flat toe bone. A distance audit
can pass because displaced toes get farther from the body. Compare shape fidelity and render
the worn pose. Restore the vendor shape proportionally to foot and toe weight (the re-rest
displacement is linear in weight), using the stance offset measured
on the vertices that carry no foot weight, then clear 1.2 mm off the heeled body
(`restore_from_vendor.py`). Toe weight alone left a spike under the ball of the foot. Footed
bodysuits, stockings and socks are at risk; shoes weighted to the foot only are not.

**Key every foot-reaching garment when the body rests in a heels pose.**
If the body's heels shape key is on at rest, any legwear without a matching key floats or
penetrates. Transfer the key with a BVH nearest-surface delta plus Laplacian smoothing, and
fit and audit legwear against the heeled body. The Unity side of a heels toggle is in
[vrcfury-scripting.md](vrcfury-scripting.md#outfit-toggle-patterns). When you carry a
body-proportion key onto garments the same way, move compact ornament islands (gems, beads,
charms) rigidly by their mean delta so they keep their rest size; `propagate_shape_keys.py`
smooths the field but does not do this for you.

## Base mesh checks

**Scan the base body for duplicate coincident shells.**
Overlapping duplicate shells can z-fight and appear as missing chunks. The duplicate-shell
tool finds nearby loose parts with matching vertices and retains the outer shell. It starts
in dry-run mode. A fix changes topology, so re-export outfits that rely on the corrected base
and regenerate any reports that compare vertices by index.
