# Performance basics

Purchased outfits are heavy, and stacking a few of them is what usually pushes an avatar
down a rank. This is the short version: the limits that matter for an upload, what the rank
counts, why a main avatar isn't built for the rank, texture resolution, and how to choose and
combine optimizers without breaking the build. Deep optimization (decimation, Android
conversion) is a roadmap topic.

## Rank limits that matter

PC limits per rank, from VRChat's creator documentation as of mid-2026. Check the current
docs before relying on exact numbers.

| Stat | Excellent | Good | Medium | Poor |
|---|---|---|---|---|
| Triangles | 32,000 | 70,000 | 70,000 | 70,000 |
| Texture memory | 40 MB | 75 MB | 110 MB | 150 MB |
| Skinned meshes | 1 | 2 | 8 | 16 |
| Basic meshes | 4 | 8 | 16 | 24 |
| Material slots | 4 | 8 | 16 | 32 |
| Bones | 75 | 150 | 256 | 400 |
| PhysBone components | 4 | 8 | 16 | 32 |
| PhysBone affected transforms | 16 | 64 | 128 | 256 |
| PhysBone colliders | 4 | 8 | 16 | 32 |
| PhysBone collision checks | 32 | 128 | 256 | 512 |

**The overall rank is the worst single category.**
One stat over the line decides it, so find the binding stat before optimizing anything else.

**On PC, anything over 70,000 triangles is Very Poor.**
Good, Medium and Poor share the same triangle cap. An illustrative reduction from 150,000 to
120,000 triangles cuts geometry while leaving the triangle rank Very Poor.

**Texture memory and slot counts are what usually drop the rank.**
Texture memory steps up 40, 75, 110, 150 MB, and material slots and PhysBone components double
per rank. Accumulated outfits, not any single outfit, push an avatar down.

**Know who will see it.**
Mobile clients hide Poor and Very Poor avatars by default, many events require Poor or better,
and a custom fallback avatar must be Good or better.

**The bundle has size limits of its own, separate from the rank.**
The SDK checks the download and unpacked bundle sizes separately from the rank.
A recording copy without texture compression can approach the unpacked limit even when its
download is much smaller. Review the size warnings from a local SDK test build
([upload-and-blueprints.md](upload-and-blueprints.md#before-uploading)).

## A main avatar is not built for the rank

**For the avatar you wear most, look first; don't chase the rank.**
An illustrative PC avatar with 150,000 triangles remains Very Poor after a 30,000-triangle
reduction. Keep your preferred look on the main avatar and put a lighter design in a
[separate root](#lighter-versions-are-separate-roots).

**Watch PhysBone collision checks and the download.**
Report both with every version. Use a soft
[collision-check budget](physbones.md#collision-checks-a-soft-budget) for the intended space.

**Trim skinning bones only with a per-bone weight proof.**
The SDK can count bones that no vertex uses. For example, removing 120 zero-weight
references from a rig with 480 counted bones can make the reported count 360. Keep every
positively weighted bone, its weights and bind pose, weighted ancestors and renderer root
bones. Compare baked vertices across poses, scaling, tracking and toggle states. Confirm that
grabbable PhysBones still work. Run this trim last and repeat the proof after later skinning edits.

**Share byte-identical textures; don't count on compressing menu icons.**
In a synthetic example, replacing three identical 2 MiB imports with one saves 4 MiB of
uncompressed texture storage. Measure the built download separately. Compression settings
that save GPU memory can still increase download size.

## Lighter versions are separate roots

**Build a lighter variant as its own root and avatar.**
A short hairstyle can remove the need for leg and seat colliders. An illustrative change could
cut collision checks from 900 to 500 and triangles from 150,000 to 120,000 while keeping the rank
Very Poor. Give the variant its own blueprint ID and measure it on a built copy.

**Keep proven trims switchable for that root.**
Test the smallest set of texture caps that saves measurable memory or download size. Inspect
the result close up and keep the full-resolution imports available.

## What counts

**Disabled objects, components and animation-referenced materials still count.**
A default-off toggle doesn't improve the rank, and hidden outfits still cost texture memory.
Light variants have to remove objects, either in a derived root or through build-time deletion
([material-variants-and-colorways.md](material-variants-and-colorways.md#derived-variant-roots-in-one-scene)).

**Material slots count while toggled off.**
Dropping an optional piece or merging it is the only way to lower the count; an atlas is the next
step down.

**Measure the base before blaming the new outfit.**
A performance report once showed the base avatar alone was already over the triangle cap; the
additions were a small fraction.

**Convert single-bone skinned accessories to static meshes under their bone.**
If every weighted vertex of a skinned renderer goes to one bone, replace it with a MeshFilter and
MeshRenderer child of that bone whose local transform equals the mesh's bind pose for that bone.
It renders the same, skips skinning, and counts against the looser basic-mesh budget.

**Measure the built avatar, not the editor scene.**
The SDK panel rates the pre-build scene; build-time optimizers change the numbers. See
[qa-and-verification.md](qa-and-verification.md#measure-the-built-avatar-not-the-editor).

## Textures

**Import every texture at its full source resolution and let a build-time compressor size the
main avatar.**
A low importer limit can soften skin and cloth before the build-time compressor runs.
Compare full-source imports at the same camera distance and check the built download and texture
memory. Let the compressor choose sizes on the main avatar and keep an eye on unpacked size.
See [recording copies](upload-and-blueprints.md#recording-copies). Importer settings are
project-wide, so check the bundle sizes of other roots, especially those without a build-time
compressor. Preserve each texture's format and colour space.

**Cap textures by role or by on-screen size only for a lighter version.**
For a separate light root: normal maps 1024, base colour 2048, metallic, roughness, height, mask and
occlusion maps 512, emission 1024; or by on-screen size, comparing each renderer's longest bounds
side with the avatar's (0.6 or more gets 2048, 0.3 gets 1024, 0.1 gets 512, smaller 256, faces and
skin at full size). Make the smaller copies through the recipe on that root only, never by changing
the shared import settings: a global importer change also shrank the recording copy. Measure from
the source size, remember platform overrides beat the default, and keep a record so you can undo.

**Prefer a build-time compressor to editing texture import settings by hand.**
It is non-destructive and doesn't touch the source assets.

**Small masked features break under aggressive caps.**
A thin mask feature at a lower resolution quantizes into jagged edges
([poiyomi-materials.md](poiyomi-materials.md#decals-global-masks-and-detail-albedo)).

## Optimizer choice

**Pick one optimizer stack, test it on a built copy, and write the choice down.**
Community guides default to a particular optimizer, so without a recorded decision Claude keeps
proposing it. Record the stack in your project notes.

**Compare optimizer and compressor stacks on your build.**
Compare optimizer and compressor combinations on a VRCFury test copy. A useful comparison
records each stack's texture memory, bones, PhysBone components and build errors. If using
d4rkAvatarOptimizer with VRCFury, check the package's Apply on Upload and material-lock guidance.

**Don't combine LAC's texture compression with material merging on the same root.**
LAC swaps textures by cloning materials during the build, so Avatar Optimizer's merge steps can't
find their source materials ("source materials are not in the renderer"). On roots that merge
meshes or materials, remove LAC and use Avatar Optimizer's max texture size; keep LAC on plain
roots. The clones are named `<material>_clone`, which also breaks anything keyed on material
names after the build: audits matching built materials, and Poiyomi renamed properties whose
suffix comes from the material name
([vrcfury-scripting.md](vrcfury-scripting.md#actions)). Leave LAC off variants meant for
recording at full quality.

**Don't combine build-time texture compression with hooks that snapshot materials.**
A third-party build hook that snapshots after NDMF can capture references to compressed textures in
a temporary container. Those references break when Unity removes the temporary build data.

**Host Avatar Optimizer's Merge Skinned Mesh on a new empty renderer, never on the body.**
The merge replaces the host renderer's mesh, so placing it on the body discarded the body geometry
(invisible skin in game). Create an empty skinned renderer (copy root bone, anchor and bounds from
the body) and list the body as one of its sources.

**Pre-combine same-material pieces when slot counts matter.**
Merge Skinned Mesh kept one slot per source even when sources shared a material, so the slot count
didn't drop.

**Keep slider-driven renderers in their own merge group.**
A material property slider animates every slot of its renderer; after a merge, a hair colour slider
turned metal trim black. Toggles animating a property on many renderers also make VRCFury clone
materials per slot, which blocks deduplication. Even unmerged, the action's rest value comes from
the first slot that has the property ([vrcfury-scripting.md](vrcfury-scripting.md#actions)).

**Don't merge outfit meshes by hand in Blender if you want per-piece toggles.**
Keep pieces separate and let build-time tools merge what they safely can.

**Ask before decimating.**
Some creators value quality over rank; decimating before approval produced meshes that were
rejected. Decimation workflows are a roadmap topic.

## PhysBone budget

**Tuning values never change the rank; component, transform and collider counts do.**
Consolidate chains under one root component with `multiChildType` Ignore, cap chain depth with
`ignoreTransforms`, and prune colliders. Details in
[physbones.md](physbones.md#physbone-budget).
