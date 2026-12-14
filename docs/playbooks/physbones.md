# PhysBones

Outfits bring new bone chains, and new chains have no physics until you give them some.
Tuning also has to survive cloning projects, re-exporting FBXs and porting between
avatars. This playbook covers snapshots, creating PhysBones for new chains, angle limits,
binding the body colliders to garment chains without pushing anything at rest, skirts and
bows that sink into the body while standing, a dance-friendly feel, build-time physics
plugins, the bone drift that editor tooling can introduce, and a checklist to run after
every outfit is wired. Values below are starting points that were tuned in game on real
avatars; tune by feel from there. Verify the collider rules on each rebuilt avatar.

## Carry tuning across projects

**Tune once on the base, snapshot to JSON, and replay into every clone.**
Snapshots live at `~/.avatar-pipeline/physbone_snapshots/<profile>/<avatar>.json`. Replaying
them keeps a new outfit project's dynamics identical to the base without manual setup; the
profile's `physbone_reference_scene` is the fallback source.

**Store references as avatar-relative paths and load in two passes.**
Save each PhysBone, collider and contact with transform, GameObject and component references
as paths relative to the avatar (assets as GUID plus path). Create every component first, then
apply fields, so collider references resolve. Two pitfalls: skipping a GameObject because it
already has a PhysBone drops a second PhysBone on the same bone, and `GetComponent` lookups are
ambiguous when one GameObject has several colliders.

**Match bones between slightly different skeletons in tiers.**
Try an explicit override map, then the exact relative path, then a normalized leaf name
(lowercase, `.001`, `_end` and trailing "root" stripped, ties broken by ancestor names), then
the nearest bone within about 5 cm that doesn't switch sides. Write whatever still doesn't
match to JSON with its nearest and closest-name candidates, so a person or Claude can fill the
override map and re-run.

**Snapshot before any PhysBone change, and serialize before deleting.**
A PhysBone is dead when none of its chain bones carries weight on the remaining meshes, but
keep an explicit list for functional unskinned rigs such as contact systems. Serialize every
PhysBone and collider (with bone names and paths) before removal so they can be restored or
remapped.

**Port a feel by structure, not just values.**
Identical values on a segmented layout (extra components on sub-roots) gave about four times
less bounce than one component owning the whole subtree. Diff every serialized field on the
live components, including `endpointPosition`, `multiChildType`, `rootTransform` and
`ignoreOtherPhysBones`, which never show up in a casual comparison. Scale collider radii by the
ratio of the two avatars' human scales.

**Read vendor PhysBone tuning from the package before hand-tuning.**
Unpacked package assets are Unity YAML; find PhysBone components by the PhysBone script GUID
and group values per chain. Convert radius and endpoint for a vendor armature scaled by 100 and
for your fit scale. When the components sit on prefab-stripped objects and can't be matched,
fall back to recipe defaults.

## New chains need their own PhysBones

**Recovery tools only copy chains that already exist; clone a tuned template onto each new
chain root.**
Copy a well-tuned component (a tail is a good template) with
`ComponentUtility.CopyComponent` and `PasteComponentAsNew` onto each new root. Then, through
`SerializedObject`, clear `rootTransform` (use self) and set `endpointPosition`. The grab, pose
and collision permission fields serialize as integers (1 = allow).

**Chains ending on childless bones need an endpoint of about one segment length.**
Without `endpointPosition` the last segment doesn't simulate, and the endpoint is the lever
arm: a short chain with no endpoint barely moves at any tuning. Vendors often say "Y between 0.01
and 0.1"; use roughly one segment (about 0.05 on short strands, 0.1 on normal-length bones).

**A PhysBone root is never simulated.**
A PhysBone on a childless leaf with no endpoint drives nothing, and jiggle silently doesn't run.
Re-root it on the parent or delete it. Animating a root bone is fine (the chain adds sway);
animating simulated children gets overridden.

**Audit coverage both ways: orphaned flowy bones and double coverage.**
One component on a chain root drives the whole subtree, so compute the union of each root's
descendants and add PhysBones for any flowy bone outside it. Then look for roots that sit
inside another component's chain.

**Overlapping coverage is not additive: the innermost component wins.**
A bone inside a root PhysBone's chain that also has its own PhysBone is driven only by its own,
and VRChat warns. Inner duplicates tuned like the root are redundant and can go; removing them
loses any per-side tuning, so ask before changing a base's own set. One root component with
`multiChildType` Ignore can replace many per-chain components.

## Anti-clip without colliders

**A forward-tilted Angle limit stops a skirt folding inward; it does not stop a rising thigh.**
An Angle cone with pitch around -30 to -45 degrees, on bones whose roll was recalculated around
a centred 3D cursor in Blender, physically stops fabric rotating inward at rest, with no hip
collider. A vendor skirt recipe that held up standing: Advanced integration, pull 0.67, momentum
about 0.48, stiffness 0.1, gravity 0, Angle 45 with -40 tilt, radius curve small at the waist
and full at the hem. The same stiff vendor preset shipped with no colliders went through the
legs when walking, on dozens of chains: the limit holds the cloth's rest direction, and a
stepping or seated thigh rises straight into it. Bind the thigh colliders as well
([Binding body colliders to garment chains](#binding-body-colliders-to-garment-chains)).

**Tilt only bones that grow inward.**
For each accessory chain, take the dot product of the bone's horizontal rest direction with the
outward direction from the spine. Positive means an untilted cone (about 45 degrees) can only
restrict motion toward the body. Negative means it needs a calibrated tilt or a roll fix; a
blind -40 on the wrong roll pushes a bow into the body.

**Don't angle-limit sleeves, sashes or hanging chains; their recipe is for them only.**
The skirt recipe on a sleeve keeps the chain within 45 degrees of the arm's rest direction, so
raising the arm drags the whole sleeve along ("mega arms"). For sleeves, sashes and hanging
chains use no limit, gravity about 0.8, pull and momentum about 0.3, stiffness 0 and immobile 0.
Skirts, ruffles and anything hanging over the hips need gentler settings. At gravity 0.8,
cloth can sink into the thighs even while standing. Start with pull around 0.15–0.25,
gravity around 0.05–0.25, stiffness around 0.05 and immobile around 0.1. For more drape,
try pull 0.075 and gravity 0.035 with fitted colliders ([Standing sag](#standing-sag)).

**Audit stock accessory PhysBones.**
They often ship Simplified, with no limit and null collider slots, which is no anti-clip at all.

**Guard dangly pieces on secondary-motion bones with a collider on the moving bone plus an angle limit.**
A sphere collider childed to the moving bone rides the motion, and the angle limit bounds the
chain even on a frame that tunnels through. For small wings that hang over the chest, sample
the collider size from the body and check that the wings clear it at rest and in motion. Open
the angle limit if the wings look stiff. Verify settled clearance with teleport-shake bakes.

## Binding body colliders to garment chains

**Bind the body colliders to every outfit chain; nothing does it on its own.**
Replaying the base's PhysBones restores the base's own chains, and a template cloned onto a new
chain carries whatever colliders the template had. A skirt preset without thigh colliders
can pass through the legs when walking. Run the **Garment Colliders** audit, then apply and
verify the bindings. Review candidates that would push a chain at rest
([Unity tool guide](../../tools/unity/README.md)).

**Colliders act on bones: bind one only when every moving point clears it at rest.**
A collider whose shape already contains a chain bone shoves the garment outward the moment the
avatar loads. Measure each point's gap to the collider surface and bind only when every point
clears it by the chain's collision radius plus a margin (8 mm radius and 4 mm margin worked).
A capsule enclosing the hips can push a garment chain out at rest even when nearby
thigh capsules have adequate clearance. Audit each binding and reject a collider when any
moving point fails its gap check. On every root, verify that all moving points clear their
bound colliders at rest and the approved silhouette holds on load.

**Chains whose bones hug the body stay collider-free.**
A chain that passes through or rests against a body capsule would pop away from the skin if
bound to it. Keep its tuning and leave the nearby collider unbound.

**Measure the points the solver moves, end bones included.**
The chain root never moves, and with `multiChildType` Ignore on a root with several children
the first-level children don't either; `ignoreTransforms` subtrees and subtrees owned by a deeper
PhysBone are not this chain's. Each leaf with an `endpointPosition` adds a virtual end bone that
does move and collide. A fixed waist point can wrongly veto a thigh collider if included in
the test. In a fan-style skirt rig, the virtual ends can be the only moving points. Include
them so you catch collisions that would push the garment out at load.

**Thigh capsules are the colliders for anything hanging over the legs; bind them in pairs.**
Walking and sitting clips come from a thigh rising into the cloth, and thigh capsules sit clear
of a skirt's waist bones, so skirts, aprons, low bows and tails get both thighs first, then the
hip-side capsules, the hips and the chest, about four in all. Picking the nearest colliders gave
one skirt the right thigh without the left, so it collided on one side only. A chain that hangs
from a leg bone (thigh-band pompoms, garter bows) rides that leg and sits inside its own thigh
capsule: never require or bind that side.

**Find hip-zone chains by where their moving points hang, not by parent bone or name.**
Aprons, harness tails and front and back bows hang from `Chest` or `Spine`. A check that skipped
chest- and arm-parented chains (to skip sleeves) reported every skirt chain bound while an apron
had no thigh colliders. The geometry rule that worked: a chain is in the hip zone when any moving
point lies between knee height and just above the spine bone and within 20 cm of a leg or hip
collider; it needs the thigh collider of each leg within 12 cm. Exclude chains driven by an arm.
Two classifier bugs to avoid: a vertical-span test alone flagged sleeves, chest pieces and a pearl
chain as skirts, and a name test `Contains("arm")` matched "Armature" and excluded every chain on
the avatar. Use humanoid bones or exact names.

**When one bone is too close, shrink that chain's radius instead of dropping the collider.**
Set the chain's collision radius to the gap minus 2 mm, but not below 3 mm, and the thigh still
binds with zero push at rest. Closer than that, report the chain as blocked: it needs a fitted
collider or a reshape. Verify each added binding in the saved scene and check for push at rest.

**Skip colliders a chain can't reach.**
Ignore a collider farther from the chain than its own reach (its farthest moving point from the
root) plus some swing margin. This keeps upper-body chains from binding distant thigh colliders.

**Give a chain bound to the thigh colliders at least 90 degrees of travel.**
A short Angle limit can hold a front apron back as a raised thigh drives through it. Compare
the seated and squat poses after increasing travel. Cloth can still pass between sparse chain
bones. Check the rendered apron as well as the bone positions.

**Add colliders; never replace a chain's list or re-run an automated pass over hand-tuned
chains.**
Fix only missing bindings. Preserve the existing collider list, the base's own chains and
hand-tuned chains on an explicit hands-off list. Garment Colliders reads the base chains from
the PhysBone snapshot and skip list from its config. It changes tuning only on chains it has
adopted. Verify which chains were tuned by hand before adding them to the skip list. Prefab
overrides can silently remove collider bindings from wing chains.

**Verify every root from the saved scene, and let variants copy their source.**
Open the saved scene and check bindings on every root. When a variant lacks a binding
its source has, copy the source's colliders and travel so the colorways move consistently.

**Collider fields are in bone space: never write them from scene world coordinates.**
A collider's position, rotation, radius and height belong to the component, in its bone's space.
A world-space fit can bake a variant's staging offset into the collider field even when the
scene looks right. Write collider specs root-relative and store the collider fields in bone
space. Run
`Tools/Avatar Pipeline/Variants/Audit/Variant Colliders` after any collider change on a scene with
derived roots ([material-variants-and-colorways.md](material-variants-and-colorways.md#derived-variant-roots-in-one-scene)).

## Colliders

**Under a skirt, use only fitted, skirt-only belly and seat capsules; never colliders the skirt can
rest on.**
A hips capsule often includes the skirt's waist bones. A capsule the skirt rests on can also
push the skirt away from its authored shape. Fit one capsule per thigh, one at the lower
belly and one at the seat from the baked body. Bind them to skirt chains only. Check that
every moving bone and virtual tip has clearance at rest after accounting for its own collision
radius. A synthetic example might start with a 1 mm clearance margin and compare the side step
and hip sway against the thigh-only setup. Fit a hip-side capsule the same way by sampling the
body cross-section at the collider's height.

**Stock colliders were sized for someone else's body; fit them to yours.**
A stock capsule can leave parts of the skin uncovered or push cloth away where it was already
clear. Size capsules from baked cross-sections and render collider proxies over the body to
check the fit.

**Pair fitted thigh capsules with flexible skirt settings.**
Start with one skirt-only capsule per thigh. Test a stride, high step, seated pose and squat.
Try two shorter capsules along the measured thigh centre line if one leaves gaps. Fit each
radius from its local cross-section and cap it so the rest pose stays clear of moving bones.
Check sway as well as penetration. A firm hold can reduce both, so use the loosest settings
that keep the shape stable. For an apron that hangs in front of the thighs, compare the stock
capsule with a fitted chain radius and more angle travel.

**Colliders can't stop skinned clothing clipping moving flesh; find out which one you have.**
Colliders push PhysBone chains, not skinned meshes. If no chain moves the clipping garment (no
weight above about 1% on any bone below a PhysBone root), inspect the garment's weights.
Close-fitting layers can clip at the hip crease in a stride or high step. On the chest, first check
that the top follows the simulated left and right chest bones. Weights on an un-driven
centre chest root will miss that motion. Then fix the weights
([weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion)) or use a
shrink blendshape driven by the garment's toggle.

**Use a radius curve when a chain root sits off the body.**
A flat radius holds the whole band off the colliders; small at the root and full at the tips
lets the skirt drape.

**Wire the colliders stock setups already ship.**
Many setups carry colliders that no chain references (null slots). A head sphere for hair,
chest capsule for ponytails, hips and thigh capsules for skirts and tails; bind them to outfit
chains with the gate above.

**Keep collision checks affordable.**
Checks scale with affected bones times colliders. Skip colliders out of a chain's reach, prune
colliders that sit inside a larger one, and cap each chain at about four. The thigh colliders are
not optional for anything that hangs over the legs; leave them off sleeves, hair and chest
pieces. Angle limits cost nothing.

**Grab handles inside a jiggle subtree need World immobility and their own exclusions.**
A stretchable pull handle (Simplified, stretch above 0, grab movement set) parented inside a
soft PhysBone subtree pins itself in avatar space under All Motion immobility while the parent
swings, so it tears and snaps. Use World immobility, disable collision if your base has
colliders the vendor's base didn't, and add the handle to every ancestor PhysBone's ignore list.

## Standing sag

**Soft garment settings can let a skirt or bow sink into the body while the avatar stands
still.**
A flexible garment-flow preset can let a flared skirt or bow sink after its PhysBones settle.
The [motion study](../../tools/blender/motion/README.md) is a separate check that moves one
root's legs through a stride, high step, seated pose, squat, side raise and back kick. The
public Unity simulation is compile-checked only, as described in the [roadmap](../roadmap.md).
Compare the settled standing pose with the authored rest on two measures: vertices inside
the body and how far the shape moved. A skirt held clear by colliders can still be visibly deformed.

**Keep skirts flowy and stop the clipping with colliders, not by stiffening the chain.**
A firm hold can reduce clipping and sway. A more flexible starting
preset uses pull 0.075, gravity 0.035, spring 0.40, stiffness 0.08, immobile 0.30 and an 8 mm
chain radius. Open the angle limits and add fitted skirt-only capsules from
[Colliders](#colliders). Compare clipping and sway in every motion. Cloth can still cross
the body between the simulated points even if every bone clears its capsule.

**Fix one bad pose with a local limit on the few branches that cause it.**
Apply an angle limit to the affected rear branches in their own PhysBone component and leave
the other branches on the original preset. Check the rear fold, standing hem and sway in
nearby poses. See the [author's development result](../results.md).

**A firm hold (pull 0.25, gravity 0.05) fixes sag that comes from gravity; use it only on a chain
that sinks while standing.**
Compare displacement from the authored shape and the number of buried vertices before and
after the settings change. Recheck after a refit, because the closer garment can settle
differently. Try fitted colliders first and firm only the chains that still sink.

**Firm a chain only where it measurably helps, and judge each chain on its own.**
A standing clip can come from skinning. Compare the authored and settled standing poses to
isolate sag. As a screening starting point, look for at least 25 additional vertices inside
and depth of at least 5 mm. Keep the change where standing excess drops by 30% or more.
Judge per chain and report hand-tuned chains for manual review.

## Dance-friendly feel

**Use World immobility, not All Motion.**
World damps only locomotion sliding; dancing and play-space motion pass through. All Motion
damps the dance itself.

**Low pull, moderate spring, near-zero stiffness, and an angle limit on every chain.**
Low pull gives trailing follow-through; without limits it lets hair flop through the face.

**Set gravity falloff whenever you use gravity.**
Gravity with falloff 0 sags permanently at rest when pull is low.

**Give dangly accessories real gravity.**
About 0.25-0.35 so they swing with mass instead of floating.

Starting values that were A/B tested in game (immobile type World throughout):

| Region | Pull | Spring | Stiffness | Gravity / falloff | Immobile | Limit |
|---|---|---|---|---|---|---|
| Hair, short bangs | 0.03 | 0.55 | 0.10 | 0.10 / 0 | 0.8 | Angle 20 |
| Hair, long ponytail | 0.02 | 0.65 | 0.02 | 0.15 / 0 | 0.8 | Angle 50 |
| Animal ears | 0.03 | 0.65 | 0.05 | 0 | 0.8 | Angle 12 |
| Tail | 0.10 | 0.50 | 0.05 | 0.15 / 0.5 | 0.5 | Angle 40 |
| Chest secondary bones | 0.04 | 0.95 | 0.05 | 0.025 / 1.0 | 0.6 | Angle 28 |
| Seat secondary bones | 0.02 | 0.95 | 0.01 | 0.08 / 0.7 | 0.2 | Angle 35 |
| Thigh secondary bones | 0.10 | 0.45 | 0.15 | as shipped | 0.5 | Angle 25 |
| Skirt | 0.10 | 0.40 | 0.08 | 0.20 / 0 | 0.3 | as shipped |
| Bows, charms | 0.15 | 0.80 | as shipped | 0.35 / 0 | 0 | Angle 35-45 |
| Wings | 0.20 | 0.30 | as shipped | as shipped | 0.5 | Angle 40 |

The skirt and bow rows are soft. Check the settled standing pose for sinking and try fitted
colliders before stiffening a chain. Chains bound to the thigh colliders need enough Angle travel
for the intended poses ([Standing sag](#standing-sag)).

**Use `multiChildType` First when the root bone carries most of the mesh weight.**
Ignore pins the root while the children move, which can stop the chest chain moving.

**Tuning values never change the performance rank.**
Only component, affected-transform and collider counts do, so don't add components at a rank
edge; see [performance-basics.md](performance-basics.md#physbone-budget).

**Loosened flesh PhysBones expose missing garment weights.**
Harmonize garments after retuning
([weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion)).

**Full-body tracking dancers should check client settings before changing the avatar.**
With locomotion animations on, floor work drags default crouch blends into the body. Settings
like that, and the spine mode, change the feel more than a PhysBone value does.

## Build-time physics plugins

**Build-time body-physics plugins replace your PhysBones during the build.**
Plugins can replace chest secondary chains in an NDMF pass and install their own roots,
colliders, contacts and menu. Check a VRCFury editor test copy or an NDMF manual bake to see the
built result ([local build checks](qa-and-verification.md#measure-the-built-avatar-not-the-editor)).

**Set such a plugin up the way its inspector would, and remove stray copies.**
Writing its fields through `SerializedObject` skips what its custom inspector does on first
display (a version string, preset arrays filled from its own folders), and the build then stops
on a "not initialized" modal. Call the vendor editor's initialise methods by reflection, or open
the inspector once by hand. A second, unconfigured copy of the config component left on the
avatar root popped a "no chest bone configured" dialog on every build: search the whole avatar
for every instance, not only the one you set up.

**A fitted collider can keep a chest chain compressed after motion.**
Compare rest and settled bone positions. Change one setting at a time on a test copy and check
whether a collider is preventing the chain from returning to rest. Removing a collider can
increase overlap at the motion limit. Test both the rebound and the extremes, and remember
that existing saved menu values can override a changed default
([VRCFury parameters](vrcfury-scripting.md#saved-parameters-and-defaults)).

## Bone drift after editor tooling

**When accessories "suddenly" clip after an editor tooling pass, compare scene bones with the
FBX in world space.**
The signature: local diffs show many bones off by one identical small angle (about 6 degrees,
twice), while the world diff relative to the armature shows one humanoid bone rotated and its
accessory children counter-rotated to hold their world pose. In game the animator restores the
humanoid bone, so the accessories rotate the other way into the body. A deliberately re-parented
accessory shows a big local delta that isn't a defect.

**Fix it from the FBX, then verify every bone.**
Back up the scene, reset the rotated humanoid bone and its counter-rotated children to the FBX
local transforms, restore deliberately re-parented bones to their FBX world pose (keeping the new
parent), and confirm every bone's world delta against the FBX is zero.

**Check whether the drift is baked into the source `.blend` before re-exporting.**
In one case the rotated chest was in the Blender source itself, so every Unity fix regressed on
the next export.

**A scene override on a chest bone rotation can look like a weight problem.**
Compare scene transforms to the body renderer's bind poses in world space. A single non-zero
rotation override cascades down the chain. Snap to the bind poses, not the FBX prefab transforms,
which can disagree with the bind poses if the rest pose was edited after binding.

**Outfit tooling must never modify existing avatar bones.**
PhysBones reference transforms and expect chains intact. Touch only the outfit subtree and the
outfit renderers' bone arrays; add bones additively and fix foreign weights on the outfit.

**PhysBone and collider tuning survives an FBX re-export.**
The components sit on bones that persist; repair the bindings, don't retune
([unity-project-setup.md](unity-project-setup.md#re-exported-fbx-bone-repair)).

## Collision checks: a soft budget

**Treat collision checks as a soft target, and report the count with every version.**
Collision checks are the bones times colliders the SDK counts on the built avatar. Set a
soft budget for the intended use and use a lower one for a lighter variant. An illustrative
budget could be 900 checks for the main avatar and 500 for the lighter root. Record both
collider and collision-check counts in the changelog. Show the higher-cost and trimmed
options side by side when they look different
([release-and-versioning.md](release-and-versioning.md)).

**Agree on acceptable clipping before testing each pose.**
Report where the candidate is better, the same or worse, using depth or vertex counts.
Review the measured differences against the clipping allowance for each scenario
before choosing a candidate
([qa-and-verification.md](qa-and-verification.md#judging-candidates)).

**Scope each new collider to the chains it protects, and reuse colliders before adding them.**
Each additional binding increases collision cost. Reuse a skirt's thigh or hip-side collider
for long hair only if the moving hair can reach it, and check for settling and push in sitting,
kneeling and side poses. Add a hair-only seat collider if those checks still show a need.

**Keep long hair out of the torso with one capsule for the back chain and a slim guide under the
skin.**
Start with a local render, then verify in game. Bind a chest capsule to
the back hair chain and add a slim back guide just under the skin. Compare look-up and leaning
poses with and without the guides. Record the built collision-check budget and look for visible
bumps before adding extra colliders.

**Open the hair's Angle range if it should fall when the avatar is inverted.**
An Angle limit tuned for standing can hold up inverted hair. Compare how far it drops with how
much the standing drape moves before keeping the change.

**Accept collision cost where it removes a lot of visible skin.**
Front flaps may need additional waist chains and fitted capsules. Compare visible skin in
walking and seated poses and report the change in built collision checks and PhysBone
components. Keep a higher-cost setup when the visual improvement warrants it.

**Cloth that hangs far past its chain bones needs rig work, not colliders.**
If the static fit compares well with the vendor baseline but the panel clips in motion, inspect
its weights and how far it extends past the last simulated bone. Colliders move bones.
Reweight panels to the thigh chains or add chain levels and columns where the cloth needs
them. Compare the resulting clearance and collision cost in every affected pose.

## PhysBone budget

**Trim transforms without deleting weighted bones.**
Build-time optimizers won't remove weighted chain tips. Cap chain depth by adding bones past a
depth to `ignoreTransforms` (they ride rigidly on their parent), make tiny decorative chains
static, remove one-bone secondary-motion components and prune nested colliders. Check the
current SDK rank thresholds. For example, the PC Medium limits for these metrics are
16 components, 128 transforms and 256 collision checks.

## Post-wire physics checklist

Run this after the outfit is attached, its materials and toggles are wired and the base
PhysBones are replayed. Take local snapshots of changes you want to keep before testing in a
headset or publishing.

1. **Every new chain has a PhysBone**, with an endpoint on childless leaves
   ([New chains need their own PhysBones](#new-chains-need-their-own-physbones)), and the base's
   tuning came from its snapshot ([Carry tuning across projects](#carry-tuning-across-projects)).
2. **Chest garments follow the simulated chest bones**, checked in Blender before export
   ([weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion)). After the
   FBX swap, every renderer has no null bones and as many bones as bind poses.
3. **Garment Colliders: Audit, read it, Apply, Verify.**
   `Tools/Avatar Pipeline/PhysBones/Garment Colliders/Audit` lists the hip-zone chains, missing
   thigh colliders, candidate and rejected colliders, and pushes at rest. Apply adds only what is
   missing and saves; Verify must end with 0 missing thigh bindings and 0 moving points inside a
   bound collider at rest. A blocked chain needs a fitted collider or a reshape. Use
   **Apply and Retune Stiff Chains** only when chains are still on a stiff vendor preset you have
   not tuned yourself.
4. **Derived roots match their source.** `Tools/Avatar Pipeline/Variants/Audit/Variant Colliders`
   must show 0 colliders far from their bone and 0 misaligned, and every chain difference must be
   deliberate. **Align Variant Colliders** fixes staging-offset colliders.
5. **Standing sag and walking clips, in a settled simulation of the main root**
   ([Standing sag](#standing-sag)): the motion study and its judge
   ([tools/blender/motion/README.md](../../tools/blender/motion/README.md)). On skirts, answer
   sinking with fitted skirt-only colliders first; firm only chains that still sink, judge each
   chain, revert what did not help, and compare the resulting sway.
6. **Sort what is left.** A garment a chain moves: colliders (fitted thigh, belly and seat
   capsules), travel and tuning, or a local limit on the few branches that cause one bad pose. A
   garment no chain moves, or cloth far past its chain bones: weights and rig work
   ([Colliders](#colliders), [Collision checks](#collision-checks-a-soft-budget)). Write the new
   collider and collision-check counts down.
7. **Build-time physics plugins** are checked on the built copy
   ([Build-time physics plugins](#build-time-physics-plugins)).
8. **The user checks in a headset**: walk, high step, sit, squat, lean, bounce and stop, and both
   sides come back to rest. Then the private upload
   ([upload-and-blueprints.md](upload-and-blueprints.md)).
