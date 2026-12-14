# Weights and bones

Fitting moves vertices; weights decide whether they stay put once the avatar moves. This
playbook covers weight transfer, grafting vendor bones while keeping vendor weights,
harmonizing garment weights so cloth follows jiggling skin, bone renames and orphan
groups, humanoid naming, and the export and re-import checks that catch silent losses.

## Stage order

**Run the Blender stage in this order: import, apply transforms, align, re-parent,
clear groups, transfer weights, drop the vendor armature, export.**
Each step assumes the previous one. Tells that something ran out of order: weight
transfer falls back to point inpainting with a handful of groups, push-out moves 0
vertices, or the outfit lies on the floor in previews.

**Re-parent outfit meshes with `keep_transform` and exactly one Armature modifier.**
Without `keep_transform`, meshes parented to a vendor armature at identity come out rotated
90 degrees when your armature has an object rotation. Then remove every existing Armature
modifier (vendor leftovers whose object is `None` still export as phantom skin clusters)
and add one that points at your armature.

```python
bpy.ops.object.parent_set(type="ARMATURE_NAME", keep_transform=True)
```

**Take body mesh, armature and face mesh names from the profile.**
Scripts that default the body to `Body` fail on a base that names it differently, with
"source mesh not found" and skipped fit steps. Every Blender script here takes
`--body-mesh`, `--armature` and `--face-mesh` after Blender's `--` separator. Don't patch
module globals instead; the change leaks into later calls in the same Blender session.

**Never let a garment skinned to a single bone pass silently.**
When fit or weight transfer fails, a garment can end up bound rigidly to the hips. This can
affect multiple projects and reach published variants. Detect it per garment: one distinct
weighted bone (in Unity, one
distinct bone index across the mesh) is legitimate only for rigid props such as a hat on
the head. The automatic fit validates the names up front, prints a WARN when a garment
falls back to the wholesale nearest-bone bind, and lists every non-prop garment left on at
most one bone in the DONE payload's `single_bone_meshes`; treat a non-empty list as a
failed fit.

## Weight transfer

Observed with Robust Weight Transfer 1.1.8 (operator `object.skin_weight_transfer`,
settings in `scene.robust_weight_transfer_settings`).

**Clear the vertex groups weight transfer will rebuild before running it.**
Robust Weight Transfer reuses existing groups with matching names and never deletes stale
ones. Vendor groups named after the vendor skeleton survive and point Unity at bones your
avatar doesn't drive, which shows up as bone-bind explosions.

**Run it one mesh at a time with its own override, and keep a fallback chain.**
With several meshes selected, one mesh with loose parts ("Failed weight inpainting on X")
made every other mesh fail and fall through to a rigid bind. Fallback order that worked:
surface inpainting, then point inpainting with `max_distance` 1.0, then Blender's
`object.data_transfer` with `VGROUP_WEIGHTS` / `NEAREST` (active = body, selected = body and
target, `use_reverse_transfer=False`, because reversing flips the direction), then binding
everything to the nearest bone.

**Its Python dependencies are tied to Blender's bundled Python version.**
The add-on installs scipy, libigl and friends into a per-Python folder. A Blender with a
different bundled Python needs them reinstalled, and a pinned wheel may not exist for the
newer Python: Robust Weight Transfer 1.1.8 lacked its dependencies for Blender 5.2's
Python 3.13 and only ran with the ones installed for Blender 4.5 (Python 3.11). The pipeline
stays on the version where it worked. Test the add-on before moving a pipeline to a new
Blender.

**Copy weights by vertex index when a garment is an edited copy of the original mesh.**
A hand-sculpted or refitted copy that kept the vendor's (or a donor's) vertex order should
take the original weights index for index, not a nearest-surface transfer, which can carry
over the very gradient you are trying to remove. Prove the correspondence first: the same
vertex count is not enough, so compare the triangle list (a hash of it) and the per-vertex
UVs.

**Weights do not need to sum to 1.**
Blender's Armature modifier and Unity both normalize per vertex at deform time. Only
relative proportions matter; sums between 0.26 and 1.93 deformed correctly.

**Inherit body weights for new geometry with a Data Transfer modifier.**
Vertex group weights, `POLYINTERP_NEAREST`, object transform space. Destination groups must
already exist for name matching. Re-add the Armature modifier after applying, then add any
extra bones' groups.

## Keeping vendor weights with a graft

**Graft only the weighted vendor-only bones.**
Decompose before acting. Name-matched bones need nothing, because groups bind by name once
the mesh points at your armature. Skip vendor-only bones with no weight unless you need
them as part of a retained chain.

**Create grafted bones from world matrices, then set the length, so roll survives.**
Converting local coordinates between armatures with different object rotations lands bones
wrongly rotated. Go through world space, set `use_connect=False`, and put grafted bones in
the parent's bone collection or they are invisible in the viewport.

```python
nb = arm.data.edit_bones.new(name)
nb.head, nb.tail = (0, 0, 0), (0, 1, 0)
nb.matrix = arm.matrix_world.inverted() @ (vendor.matrix_world @ vendor_bone.matrix)
nb.length = vendor_bone.length
nb.use_connect = False
```

**Turn Blender's X-mirror off before a script or a person moves bones.**
With X-mirror on, editing one bone of a left/right pair rewrites its partner. A vendor's
asymmetric skirt or wing rig can then move away from its cloth. Clear the armature's
use_mirror_x setting in edit mode. Compare each grafted bone with the vendor's position and
recheck a corrected chain in motion.

**Keep a vendor end bone under one of your PhysBone chains at the vendor's parent-relative
offset.**
A vendor rig can extend a simulated chain, such as a chest or ear tip. Placing the tip at its
old world position can shorten the chain's lever and damp the motion. Preserve the
parent-relative offset, whether the tip carries weights or serves as an endpoint. Apply this
to continuations of a base chain by name so independent decorations retain their placement.

**Record which bones the graft added.**
Later steps need to tell grafted garment chains from base-skeleton bones. Guessing from the
body's vertex groups ("a group the body lacks is a garment chain") misfiles any base bone the
body happens not to weight. `graft_outfit.py` stores the bones it added on the armature
object (custom property `avatar_pipeline_grafted_bones`, not exported to the FBX);
`harmonize_weights.py` and `conform_body_key.py` read it, or take `--base-bones` with the
untouched base `.blend`.

**Parent each grafted bone by its vendor parent's name, through your rename map.**
One rule handles chain-internal links and chain roots, because roots' vendor parents
(`Hips`, elbows) exist on your armature by name. If you fold vendor names onto yours,
resolve parents through the same map, or a chain rooted under a folded bone falls back to
`Hips` and swings from the wrong pivot.

**Anchor grafted chains to your parent bone's position on differently proportioned bases.**
A grafted chain keeps the vendor's absolute height. Shift each chain by (your parent bone's
world position minus the vendor parent's), then convert back to your armature's local
space, so ears, tails and wings sit correctly.

**Reweight with a hybrid pass that preserves flowy weights.**
Strip only the groups weight transfer can rebuild (the bones your body mesh is weighted to,
plus mismatched vendor names for the same anatomy) and keep jiggle, flowy and accessory
groups. Run the transfer without its clear-all step. Then per vertex, scale the new
body-bone weights to `1 - sum(kept flowy weights)`. A plain Normalize All dilutes flowy
regions by about half.

**Fold mismatched names for the same anatomy onto your driven bones.**
If the vendor uses `VendorChest_L` and your rig uses `ChestSecondary_L` for the same joint,
grafting can leave weights on a bone with no PhysBone. Use the exact names from both
rigs. Add the mismatched names to the strip set so transfer rebuilds weights on your driven bones. Re-parent
decorations under your driven bones. Once a graft is merged into a Unity scene, a later FBX
change does not re-run it; fix already-grafted scenes with `SetParent(parent, true)` on the
GameObjects.

**Keep one bone naming convention per profile across Blender and Unity.**
If the `.blend` used for weight transfer names bones differently from the Unity avatar,
outfits carry groups that fall back to ancestors in Unity and lose their jiggle.

**Strip vertex groups for bones your base doesn't have before export.**
Vendor FBXs carry bones from their source avatar (alternate hair rigs, for example). Any
vertex with weight on them falls back to an ancestor such as the head in Unity and smears.

**An ancestor fallback keeps vertices attached but removes their motion.**
Binding missing physics bones to their nearest existing ancestor stops vertices snapping to
bind pose, but that part no longer moves. To keep the motion, graft the chain and give it a
PhysBone ([physbones.md](physbones.md#new-chains-need-their-own-physbones)).

## Harmonizing garment weights for motion

**Clipping only in motion means the garment lacks the body's jiggle weights.**
Bodies are fully weighted to flesh and jiggle bones; fitted clothing often has those groups
missing or partial. Stiff PhysBones hide it, and loosening them makes skin move under static
cloth.

**Hip-crease clipping in a stride is a weight problem; colliders can't reach it.**
Close-fitting layers with no weight on moving PhysBone chains can clip at the hip crease
in strides or high steps. Check garment leg and hip weights
([PhysBone checks](physbones.md#colliders)).

**Harmonize: sample body weights onto garment vertices near the skin.**
For garment vertices within about 2.5 cm of the body, replace their flesh-group weights with
body-sampled weights (4-nearest inverse-distance), cap flesh ownership at about 0.85 and
rescale the other groups to fill the remainder. Skip vertices dominated by the garment's own
chains, keep vendor weights where the body sample is about zero (hand-fitted drape), and use
a tighter band (about 1.2 cm, waistband only) on loose skirts. "The garment's own chains"
means the grafted vendor bones (from the graft record or `--base-bones`), not "groups the
body lacks": a base bone the body does not weight is not a chain, and keeping its weight
leaves that region static.

**Make chest garments follow the bones that move the body and its PhysBones.**
An aligned top can still clip if its weights follow a centre chest root while the body
follows the simulated side bones. Compare the garment's weights with the nearest skin
weights on the same bones. The region rebind tool transfers the relevant weights and
smooths them across the garment. Treat compact loose details as a unit and smooth the
centre panel to prevent tearing. Swing each simulated side bone to half and full limits,
count skin crossings, and check edge stretch before and after the change.

**Give every small rigid piece inside a garment one weight set, and smooth straps along the
mesh.**
Nearby vertices of a rigid ornament can mix chest weights differently and distort in
motion. Average weights within each compact component. Smooth straps and flexible accessory
chains along the mesh, and keep four normalized influences. Compare the stretched edges in
a Unity bake and check the result in a headset.

**Use full humanoid harmonization on limb-following pieces.**
For sleeves, gloves and leggings, measure intersections in a squat or deep elbow flex.
Harmonize the weights, then transport local pose-space clearance back to rest through
the inverse blended skinning matrix. Move the shape keys with the edited vertices.
For straps that cross the hips, start with the vendor's weights and check every local change in
motion ([Smallest fix on a clean source](#smallest-fix-on-a-clean-source)).

**Diagnose inner-thigh and pelvis strain with one leg lifted sideways.**
Lift each leg sideways to 30, 60 and 90 degrees separately. Compare edge stretch and
triangle area on both the garment and skin. A small strap detail can need a local weight
gradient. If the body's own inner-thigh edge collapses in the vendor reference too, correct
the body shape before adapting the garment.

## Smallest fix on a clean source

When a garment tears, stands off or bends oddly in motion, compare its weights with the
untouched vendor file before you add another correction.

**Before reweighting a garment, diff its weights with the clean vendor original.**
For each edge, measure length and the largest change in a bone's weight across it. A sharp
jump on a short edge can split the cloth in a stretch pose. For a synthetic garment example,
compare a strap with an abrupt thigh-weight step to the same strap with a smooth transition.

**If the vendor item is clean, refit from it and patch only the broken points.**
Keep the vendor's weights and smooth the few vertices that cause the defect. Compare the
strap in standing, seated and split poses. A broad fix that pins the strap to the pelvis
can stop tearing but leave it floating as the thigh moves.

**A piece over the hip bone sits on the pelvis, a piece that wraps the thigh rides the leg, and the
handover sits on the skin's own crease.**
An underlayer that ends above the handover can follow the pelvis. A garment that crosses the
handover needs a short weight gradient along the skin's crease.

**Check the skin before blaming the garment.**
A front crease can fold when the thigh swings while the seat stays weighted to the pelvis.
Compare the stock body on its own. Try a pose-driven body corrective when the skin itself is
the cause, and give the garment matching shapes. Check neutral and nearby poses, and budget
the mesh data and any contacts that drive the corrective.

**Pull skin in under a tight edge with a body shape key on the garment's toggle.**
Pull skin under a tight glove edge inward with a body shape key driven by the glove's toggle.
Add small local glove clearance only where needed. Compare the same hand poses with the
glove on and verify the hand's shape with it off. See the [author's glove result](../results.md)
and the [sheer-top technique](blender-fitting.md#push-out-and-clearance).

**Weight chest panels to follow the underlying skin.**
If a panel follows separate garment bones, the chest can move out from under it in motion.
Use `rebind_region_weights.py` to sample the skin's weights through that region
([harmonizing weights](#harmonizing-garment-weights-for-motion)). Check the edges of the panel
in the same poses before and after each change.

**Fix a motion-only defect with motion-only shape keys, and leave the standing mesh alone.**
When a hip corrective stretches a garment edge, author a matching garment shape key driven
by the same pose input. Compare the left and right gaps in the failing pose and verify that
the standing mesh stayed the same.

## Renames, orphans and symmetry

**Rename chained bones through temporary names.**
Renaming a bone to a name another bone still has makes Blender suffix `.001`, leaving vertex
groups that point at no bone; those vertices collapse to the origin ("exploding fingers").
Before export, scan every mesh for groups that don't exist on the armature.

**Never delete a bone that any kept mesh still weights.**
That skin spikes to the floor in Unity. Total each bone's weight across the meshes you keep,
remove only top-most subtrees with zero weight, and abort if a name-matched candidate still
carries weight. Keep PhysBone scaffold bones (chest, seat and ear roots) that outfits bind to
even when the base mesh doesn't weight them.

**Remove unwanted pieces and their bones in Blender, not by deleting GameObjects in Unity.**
The FBX exports the whole armature, so deleting a mesh in Unity leaves orphan bone transforms
that still count against budgets. Prefix generic vendor bone names (`Bangs_1` and similar)
before merging so a later asset can't collide.

**Clean up weightless orphan bones deliberately.**
Deleting a bone leaves a same-named vertex group, and an older separate outfit FBX can bring
the bone back as a weightless scene object. Confirm zero real weight, repoint zero-weight
renderer slots to `Hips`, then delete the orphans.

**Keep every band on its own limb: check each band island for opposite-limb weight.**
A band can have normalized weights and still stretch when it follows the opposite thigh.
Sample each band from the same-side skin, preserving the pelvis and same-side leg influences.
Lift each leg separately and check stretch and skin clearance before and after.

**Never symmetrize a skinned mesh with Blender's Symmetrize.**
It copies vertex group membership verbatim without swapping `_L`/`_R`, so the overwritten
side stays weighted to the wrong bones. Use a KD-tree mirror that swaps group names and audit
total weight per side. For symmetrizing unskinned base geometry, use the topology-aware
operator with a threshold near 1 mm; 5 mm snapped inner-thigh vertices to the centreline and
fused the legs.

**Keep the base skeleton intact: add chains as leaves, never rename or insert parents.**
Armature-merge tools match recursively by name and fail silently into duplicate child
skeletons, and PhysBones reference transforms directly. Add accessory chains under `Head`,
`Hips` or `Chest`. When adding a chest sub-rig, preserve the base's stock bone names so
vendor outfits can still reference them.

**After joining armatures, fold duplicate bones back and bake transforms first.**
Joining a hair or head armature creates duplicates like `Head.001`. Re-parent its children to
the real bone (connect off) and delete it. Bake object-level transforms into mesh data,
including every shape key, before joining.

**Bind new meshes with an Armature modifier, or set the parent inverse.**
Setting `obj.parent` to an armature that has an object rotation applies the rotation twice.
Use only an Armature modifier, or set
`matrix_parent_inverse = armature.matrix_world.inverted()` first.

**Scale attached parts around their dominant bone, not the mesh centroid.**
Scaling a multi-part mesh around its global centroid throws forearm and calf pieces to the
chest or floor.

## Humanoid naming

**Normalize bone names in Blender before export.**
Unity's humanoid mapping chokes on name quirks: a stray space before the side suffix
(`Ring Finger _L`) and skipped chain numbering (thumb `01` then `03`). Fixing the Unity
mapping bone by bone finds one trap at a time; fix the names and regenerate the mapping
([unity-project-setup.md](unity-project-setup.md#humanoid-import-traps)).

**Map `UpperChest` to where a chest tracker sits, and re-transfer outfit weights after.**
One full-body tracking setup drove the highest mapped spine bone from a tracker on the upper
sternum, so `UpperChest` was mapped there. Its weight came only from `Chest`, with a
smoothstep band between about 30% and 90% of the Chest-to-Neck height so no crease forms.
Existing outfits then need their weights transferred again.

## Export

**Use one fixed FBX export profile for Unity.**
`apply_unit_scale` with `FBX_SCALE_UNITS`, `bake_space_transform=False`, forward `-Z`, up
`Y`, primary bone axis `Y`, secondary `X`, no leaf bones, face smoothing, no animation.
`SCALE_NONE` produces scale-100 bind poses that render invisible once renderers are rebound
to a scale-1 armature, and `bake_space_transform=True` silently dropped heavy meshes (40k+
vertices, 100+ groups) with no error.

```python
bpy.ops.export_scene.fbx(filepath=out, use_selection=True,
    apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS",
    bake_space_transform=False, axis_forward="-Z", axis_up="Y",
    primary_bone_axis="Y", secondary_bone_axis="X", add_leaf_bones=False,
    use_armature_deform_only=False, mesh_smooth_type="FACE", bake_anim=False)
```

**Keep non-deform scaffold bones in the export.**
`use_armature_deform_only=False` keeps PhysBone scaffold bones that no mesh weights. If you
switch to deform-only, first clear `use_deform` on phantom bones that no exported mesh has a
group for, after a dry run.

**Export only the armature and the outfit meshes for an outfit FBX.**
If the outfit FBX also contains the body, Unity can render the outfit on a ghost body tied
to the FBX's own skeleton. Whole-avatar exports are a different, deliberate workflow.

**Unhide objects before selecting them for export.**
`select_set` silently does nothing on hidden objects, and in background mode `hide_viewport`
blocks selection while `modifier_apply` still works. Clear both hide flags.

**A single exported piece needs an Armature modifier to stay skinned.**
A mesh with vertex groups but no Armature modifier or parent exports unskinned. Re-export only
the pieces that changed rather than the whole avatar when you can.

**Purge preview objects and temporary colour attributes before export.**
Leftover preview duplicates and cameras export as extra meshes, and the FBX exporter ships
colour attributes, including heatmaps you added for QA.

**Append new shape keys at the end; never insert.**
Unity scene data applies blendshape weights to existing renderers, so reordering keys can
move weights onto the wrong key. Regenerate a key by removing and re-adding it at the end.
The Unity side of this is in
[unity-project-setup.md](unity-project-setup.md#re-exported-fbx-bone-repair).

## Verify the export

**Re-import every exported FBX into an empty scene and compare counts.**
Print meshes, vertices, shape keys, vertex groups, material names and bones per mesh, and
compare with the source file. It is the only reliable way to catch a mesh the exporter
dropped without a warning.

**Before re-exporting a fix from an old `.blend`, prove it still reproduces the live FBX.**
Export the file unchanged and compare it with the FBX the avatar ships, mesh by mesh:
positions, weights, shape-key names and bones (`compare_fbx_meshes.py`). FBX bytes are not
deterministic. Compare decoded meshes for drift before editing. If the garment has drifted, copy the live
positions back into the `.blend` first (same vertex count; shape keys keep their deltas),
then apply the fix, export and compare again: only the meshes you meant to change may
differ, and only in what the fix changes.

**Export to a new FBX unless you have planned the bone repair.**
Overwriting an FBX that Unity scenes instance with a changed bone set breaks renderer bone
bindings in every instance. See
[unity-project-setup.md](unity-project-setup.md#re-exported-fbx-bone-repair).
