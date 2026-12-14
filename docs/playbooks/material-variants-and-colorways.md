# Material variants and colorways

Most outfits ship several colorways, and most of what you pay for goes unused unless you
turn them into something wearable. There are three ways to deliver a look: an in-avatar
picker, a build-time recipe applied before publishing, or a separate avatar root with its
own blueprint. Each costs something different (VRAM, upload time, maintenance). This
playbook covers building colorway materials that don't break toggles, choosing a delivery,
keeping derived roots in sync, and never publishing one look over another. Unity tooling
for derived roots and colorway roots lives in `tools/unity/Editor/Variants/`; see
`tools/unity/README.md` for menu items and `examples/` for placeholder variant specs.

## What a colorway is

**Vendor colorways are usually base-colour texture swaps; every other map is shared.**
Generate colorway materials by forcing the main texture to the colorway's base-colour map and
keeping normal, metallic, roughness and occlusion from the default material. That makes
generation deterministic and sidesteps broken vendor colorway materials. Swapping the main
texture works even on a locked Poiyomi material, because textures are not baked into the locked
shader.

**Check whether the colorways really differ.**
Some vendor colorways recolour only accents, so two looks read as near-duplicates in game.
A side-by-side texture sheet and a render of each look settle it before you build anything.

**Drop the colorway the main avatar already wears.**
A vendor palette usually includes the default look, often with a byte-identical base-colour
texture. Building a root for it publishes a twin. Compare the textures (or file hashes) against
what the main root wears first, and delete any derived root whose swap changed nothing.

**Check whether the colorways are hue rotations of one another.**
Use one 8-bit hue slider when the colors are rotations of a common base. In a synthetic
four-color example, one extra texture can cover the hue-based options without four texture
sets. Black, grey and white need separate treatment.

**Expect vendor colorway data to be inconsistent.**
Colorway `.mat` files can be stubs (a few dozen properties on an unrelated shader), base
materials are themselves one of the colorways, and FBX slot names don't tell you which material
a piece wears. Texture names drift too (spaces, double spaces, a family missing a colorway). Fail
loudly per family, and keep the default material where a family has no texture for a colorway.

**An "alt" line can be a different finish, not just a recolour.**
Diff the material settings, not only the textures, before treating a line as colour-only.

## GUID-stable material copies

**Generate one material per family and colorway, and update it in place when regenerating.**
Deleting and re-creating a generated `.mat` gives it a new GUID, and every toggle, material
swap and variant root that referenced the old one breaks. Prune generated materials that no
recipe accounts for anymore.

**Render queue belongs to the slot.**
A piece can mix a transparent garment slot with an opaque trim slot; collapsing to one queue
per piece drags the trim into the transparent pass. Store the queue per slot and apply it to
whichever colorway lands there. Colorway materials of different roots share a queue on
purpose, because a root wears one colorway: count queue ties per root, never across the
project. Variants > Audit > Render Queue Auto Ladder carries the main root's queues to every
root by slot (see
[poiyomi-materials.md](poiyomi-materials.md#render-queues-for-sheer-materials)).

**Recolour a locked look by duplicating the material, not by animating colour.**
Animating a colour on a locked shader does nothing unless that property was tagged animated
before locking. Duplicate the material, unlock, recolour, and swap the renderer slot. Copying
an unlocked material to another project needs the same shader GUID installed there; a locked
material ports when its generated shader travels with it
([poiyomi-materials.md](poiyomi-materials.md#porting-materials-between-avatars)).

**Bake a tint into textures when other toggles fight over the animated properties.**
When other toggles' off values keep overwriting the properties a tint needs, bake the tinted
texture (a linear-space multiply through a mask channel) and swap materials. Re-run the bake
after any base texture edit, with a self-check that the output matches the previous version
outside the intentionally changed regions.

**Carry `Animated` tags and rest values when copying materials.**
A property copy drops them; see
[poiyomi-materials.md](poiyomi-materials.md#binding-vendor-materials).

## Recolour mechanics

**Hue can't rotate near-white art, and saturation only scales the colour that is there.**
A hue slider on a white or grey texture does nothing, and a saturation slider on a
low-chroma albedo only reaches pastels. For recolourable hair, use a white
texture times a `_Color` tint, and rest a two-way saturation slider at -1 (VRCFury sliders
start at the material's rest value), so the slider runs from grey to full colour.

**A Global Theme Colour gives an independent colour, black and white included.**
Poiyomi features that take a theme index (emission, RGBA masks, decals) can use one of four
theme colours, driven by `_GlobalThemeHue<N>`, `_GlobalThemeSaturation<N>` and
`_GlobalThemeValue<N>`. Seed the colour saturated (pure red), or hue has nothing to rotate. With
the old S/V method (`_GlobalThemeSaturationMethod<N> 0`) saturation -1 gives white and value
-1 gives black, so one "shade" slider moving saturation +1 to -1 and value -1 to +1 together
sweeps black, dark, pure, pastel and white. Index N+1 selects Theme Colour N; 0 is off. The
emission case is in [poiyomi-materials.md](poiyomi-materials.md#emission).

**When card UVs overlap, put colour masks in vertex colours.**
Cards can share the same UV strip. For a synthetic test, give two overlapping cards the same
UVs and different vertex colours. A UV mask colours both. Paint each style into a separate
vertex-colour channel (front streak, tips, split, underlayer) and use
Poiyomi Toon's RGBA Color Masking with Vertex Colors as the mask type. Enable one layer per
channel, then use Replace with the existing albedo and tint it with a theme colour.
This reuses the albedo and adds four bytes per vertex. Give each style its own layer so
its toggle controls that channel independently. Bake the colour attribute into the FBX
and check the result on the built avatar.
[Poiyomi Toon RGBA Color Masking](https://www.poiyomi.com/10.0/color-and-normals/rgba-color-masking)

## Choosing how to deliver a look

| Delivery | Switch in game | Cost | Good for |
|---|---|---|---|
| In-avatar picker (material swap toggles) | Yes | Every colorway's textures stay in VRAM and the download | Two or three favourites |
| Hue slider | Yes | 8 bits, little VRAM | Colorways that are hue rotations |
| Build-time look recipe | No (re-publish) | Nothing extra on the avatar | Many looks on one avatar slot |
| Derived root per look | Pick the avatar | One upload and one blueprint per look; every batch edit touches every root | Looks you really want as separate avatars |
| Recording copy | Pick the avatar | The same root without the texture compressor; can sit close to the bundle size limit | Recording or photos at full texture quality |
| Separate project per look | Pick the avatar | Every future fix multiplied by project count | Avoid |

**Build an in-avatar picker as exclusive toggles.**
One toggle per variant, the same exclusive tag on all of them with `enableExclusiveTag` set,
exactly one default-on, and a material swap action on every renderer that uses the slot
([vrcfury-scripting.md](vrcfury-scripting.md#exclusive-tags-and-pickers)).

**Count VRAM before building an in-avatar picker.**
A 4096 x 4096 base-colour texture is roughly 17 MB of GPU memory compressed; a dozen extra
colorway textures can more than double an avatar's texture memory, and hidden materials still
count ([performance-basics.md](performance-basics.md#what-counts)).

**Build derived roots for the looks you want to keep as separate avatars.**
Each root adds scene data and QA work. Keep the other colorways in the recipe and publish
each selected avatar yourself in the SDK Builder.

**Colorway tools that map slots by mesh name should skip missing pieces with a count, not abort.**
Renaming a mesh otherwise drops it from every look silently.

**Set up colorway swaps before atlasing, or keep swapped materials out of the atlas.**
Atlasing only merges same-shader materials, and swap toggles break once their materials are
merged.

## Derived variant roots in one scene

**Author on the source root only; derive variants with one idempotent rebuild command.**
The rebuild destroys the stale variant root, instantiates the source, offsets it in the scene,
applies the look recipe and strips what that variant drops, then leaves it inactive. Never
hand-edit a derived root; the next rebuild erases it. Mesh data edits reach every root through
shared FBX references with no rebuild; structure, toggle and material changes need the rebuild.

**`Instantiate` copies the source's blueprint ID: read the old variant's ID first and write it
back.**
Otherwise the variant silently publishes over the main avatar. A variant with no ID yet stays
blank, and its first publish creates a new avatar. Never let a rebuild inherit the source's ID.

**Mirror every root's blueprint ID to a JSON sidecar and refuse duplicates.**
Write the sidecar on every change, immediately, independent of saving the scene, so an editor
crash can't lose a minted ID. Refuse to capture an ID already recorded for another root, flag any
two scene roots sharing an ID, and auto-clear known variant IDs off the source root. Deleting a
derived root by hand without the sidecar loses its minted ID from the project.

**Rebuild in dependency order.**
When one family of roots derives from another (colorway roots, then optimized twins of each),
run the rebuilds in that order after a source change.

**Collider fields belong to their bone: never compute them in scene world space.**
Roots stand side by side, so writing a collider position in world coordinates can bake in
the staging offset. The variants then simulate with colliders away from the cloth. Run
Variants > Audit > Variant Colliders after any collider change. Align Variant Colliders
copies the fields back from the source root
([physbones.md](physbones.md#binding-body-colliders-to-garment-chains)).

**Fix a variant by copying its source, not by re-running a generic fix on it.**
A variant that lacks a collider binding its source chain has should get the source's colliders
and travel. Fixing nine variants independently gave them 90 degrees of travel against their
source's 60, and the colorways swung differently. The Variant Colliders audit also lists chains
that differ from their source.

**A recording copy is a derived root with only the texture compressor removed.**
Changed in 0.3.0: no own texture copies and no resolution tiers. Import every texture at its full
source resolution on the shared importers ([performance-basics.md](performance-basics.md#textures)),
so the main root's compressor sizes them there and the copy without it ships them as they are.
Derive it from the source root, remove the compressor (LAC) and give it its own blueprint ID. It
can land close to VRChat's unpacked bundle limit, so size-check it before minting
([upload-and-blueprints.md](upload-and-blueprints.md#recording-copies)); if it is over, hold the
largest helper maps at a lower import size and list them.

**Never `CopySerialized` onto an existing Mesh asset, and reuse generated meshes across rebuilds.**
Copying onto an existing mesh asset crashed the editor. Deleting and re-creating a generated
mesh broke other roots still referencing it, which surfaced at upload as a removed viseme
blendshape. Reuse the asset when vertex, submesh and blendshape counts match, and when swapping
`sharedMesh`, save blendshape weights by name and restore them.

**Keep a reference root for avatar-copy effects free of build components.**
An effect that spawns a copy can duplicate the menu when the reference carries VRCFury
or optimizer components. Strip those components and empty toggle hosts, and bake
toggle values into a material copy refreshed from the live material on every rebuild (shader,
properties, queue, passes, `Animated` tags).

**True light variants remove objects; toggled-off pieces still count.**
See [performance-basics.md](performance-basics.md#what-counts).

**Delete stale VRCFury test-copy roots in the rebuild script, and hide the other roots before
play mode.**
See [qa-and-verification.md](qa-and-verification.md#play-mode-and-moving-tests).

## Look sheets and renders

**Judge looks from labelled Unity renders with the real materials, side by side.**
Render every candidate from the same angles under the same lighting and let the user pick
([working-with-claude.md](working-with-claude.md#you-choose-the-fit-and-appearance)).

**Decide what a render shows: the avatar at rest, or the outfit.**
Hide default-off pieces for an at-rest view. For an outfit showcase, turn the outfit's own
toggles on explicitly and label the sheet with the state you rendered.

**Review colourways side by side in Unity.**
Variants > Colorways > Render Colorway Sheet shows front and back views at the same scale
using temporary preview copies. It applies VRCFury's default toggle and slider states.
Use `hide` for a base clothing layer that the outfit replaces. The Unity PNG is available
without Pillow. With Pillow, `python tools/run.py colorway_sheet stitch <dir>` adds labelled
PNG and JPG outputs. The resting-state preview is experimental and was checked on a synthetic
avatar. Keep purchased-asset previews local unless their terms permit the intended sharing.

**Give every variant a thumbnail that is a render of that variant, framed where the colorway
lives.**
Frame the thumbnail around what changes, such as the shoes for a footwear colourway or
the full body for a long skirt. Show pieces that default off for the capture and hide the base
layer
they replace hidden, or you get two pairs of shoes), without saving the scene. Updating an
existing avatar keeps its old thumbnail, so replace the image as its own step
([upload-and-blueprints.md](upload-and-blueprints.md#thumbnails)).

## Blueprint discipline for variants and Android pairs

**Each root owns exactly one blueprint ID.**
The one deliberate exception is a PC root and its Android root sharing an ID.

**Pair an Android build by uploading it under its PC root's ID.**
Upload the PC root, switch the build target, and upload the separately built Android root under
the same ID; VRChat treats them as one cross-platform avatar and the Android upload doesn't
overwrite the PC build. Build scripts should leave the Android root blank so the user pairs it
deliberately.

**Keep live blueprint IDs out of helper scripts.**
A helper that hardcodes a live ID and gets copied into cloned projects is a one-click overwrite of
a live avatar.

**Create a new avatar for a variant only after clearing its ID on purpose.**
Tools refuse to create a new avatar while the root carries an ID; clear it deliberately, create,
then record the new ID. The rest of the upload discipline is in
[upload-and-blueprints.md](upload-and-blueprints.md).
