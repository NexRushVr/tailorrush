# Poiyomi Toon materials

Poiyomi Toon is the pipeline's default avatar shader. It is free and covers decals,
global masks and UV tile discard. Unlock materials with the `unlock-mats` skill before
editing them.

## Shader selection and upgrades

**Scope missing-shader repair to the outfit's materials.**
For materials made for Toon, use the installed `.poiyomi/Poiyomi Toon` shader. A
project-wide repair pass can rebind unrelated materials whose shader is also missing.

**Unlock materials before upgrading Poiyomi Toon.**
An upgrade can remove the original shaders that locked materials need. Unlock while
the original shader GUID still resolves. Thry looks up the `OriginalShaderGUID` tag
first and then tries the name. Toon 9.3.64 includes the 9.0, 9.1 and 9.2 shaders under
Old Versions with their original GUIDs.

**Compare materials before and after an upgrade.**
Render a baseline under the same lighting, angles and exposure. Recheck values that
the newer shader uses for the first time and use the unlocked shader to inspect its
full property list. Reapply custom render queues after switching shaders, refresh
keywords with Thry and check for unresolved texture GUIDs with
`python tools/run.py material_deps check "<project>"`.

**Clear stale `OriginalShader` tags on donor materials before cloning them.**
Materials that name an unlock target that no longer exists pass that tag to every copy made
from them, and the copies hit the pink trap on their first lock/unlock cycle.

## Lock state

**Check the lock state at the start of every material-editing call.**
A locked material bakes all values into a generated shader and strips disabled features;
only properties tagged `<Property>Animated` stay live. Edits then produce plausible but
impossible renders. One decal configured on a locked head material painted the whole face,
and was misdiagnosed as a shader bug for three debug cycles. A locked material's shader is
named `Hidden/Locked/<original path>/...`. Thry detects locks by that name. Guard with
`mat.shader.name.StartsWith("Hidden/Locked/")`; also testing whether the shader's asset path
starts with `Assets/_LockedShaderCache/` costs nothing. A locked material whose generated
shader was deleted shows the error shader and still carries the `AllLockedGUIDS` tag.

**Play mode, VRCFury test copies, SDK builds and uploads lock materials silently.**
That includes the user entering play mode between your calls. Leave materials unlocked at
rest; uploads lock them anyway, so staying unlocked costs nothing. The SDK build locks the
material assets themselves, not only copies, and every build leaves new folders in
`Assets/_LockedShaderCache`. A build check also locked a material in place because it was not
yet in the saved scene's dependencies. Save the scene before build checks. Afterwards,
review changes and restore only the material files and generated cache entries the build touched.

**Unlock only materials whose original shader resolves by GUID and that aren't on a keep-locked
list; never "Unlock All".**
Some materials intentionally stay locked. Before reusing a donor avatar's textures, verify
that the donor and target assets' terms allow the reuse ([licensing](licensing.md)). Thry resolves
`OriginalShaderGUID` first, then tries the shader name. Skip materials whose original shader GUID
doesn't resolve and those on an explicit keep-locked list.
Apply both checks to shaders under "Old Versions". The `unlock-mats` skill does this
automatically.

**After unlocking a purchased material, diff its texture slots against the locked file.**
Unlocking restores the textures Thry stashed in `_stripped_tex_*` tags at lock time, which is
the pre-lock state. One vendor had reassigned a hair matcap after locking; unlocking swapped
the old one back and the hair changed colour. Compare every texture slot with the committed
locked `.mat`, and judge the unlock by rendering it against the locked look.

**Transfer editable materials against the shader installed in the destination.**
A locked material references a generated shader, which can be missing after a transfer.
Start from an unlocked, editable material and see [Porting materials between avatars](#porting-materials-between-avatars)
for licence and dependency checks.

**In a measure-tweak-measure loop with test copies, stay locked and unlock once at the end.**
Each test copy generates new locked shaders that recompiled for 15-25 minutes on every later
domain reload, which also kills the MCP bridge. Batch the measurements.

**Read locked materials from `OriginalKeywords`, not `m_ValidKeywords`.**
On a locked material `m_ValidKeywords` is empty. The authoritative list is the
`OriginalKeywords` string tag (trust its `POI_*` and `_LIGHTINGMODE_*` entries). The
`Thry_MaterialPropertyNotes` tag survives locking and carries the vendor's own section labels,
and `*Animated` tags reveal menu-driven properties. Without Unity, grep a `.mat` for
`AllLockedGUIDS` to see whether it is locked.

**Count a feature as used only when its gate is on and it has a texture or non-zero
strength.**
Poiyomi defaults most enable flags to 1, so flag dumps say every material "uses" everything.
Vendor slots can also be populated but inert: a blank normal map at a high scale, a detail
normal at scale 0.

**Revert inspector foldout churn before committing.**
Opening a material in the inspector writes cosmetic foldout state (`m_*Category`,
`m_start_*`) into the `.mat`.

**An `Animated` tag value of 2 means animated and renamed; pin the suffix.**
The locked shader exposes the property with a suffix, `<Property>_<suffix>`, so two materials
on one renderer can be animated separately (see
[vrcfury-scripting.md](vrcfury-scripting.md#actions) for why that matters). The suffix is the
`thry_rename_suffix` tag, defaulting to the material's name at lock time, and build-time
material cloners rename materials first: LAC's texture compressor locks `<name>_clone`, so a
curve aimed at `_<Property>_<name>` binds to nothing. Set `thry_rename_suffix` to a fixed value
and point the animation at `<Property>_<that value>`. A hand-authored curve on the bare name
binds to nothing either. Tag value 1 means animated under the plain name. Check the built
animator after changing Thry or LAC.

## Keyword gating

**(9.x) Feature toggles are keyword-gated; setting the float alone does nothing.**
Poiyomi reuses stock Unity keyword names to stay under the keyword cap, so the pairs look
unrelated. Set both, or set the float and run `FixKeywords`.

| Property | Keyword |
|---|---|
| `_MatcapEnable` | `POI_MATCAP0` |
| `_Matcap2Enable` | `COLOR_GRADING_HDR_3D` |
| `_Matcap3Enable` | `POI_MATCAP2` |
| `_Matcap4Enable` | `POI_MATCAP3` |
| `_EnableRimLighting` | `_GLOSSYREFLECTIONS_OFF` |
| `_DetailEnabled` | `FINALPASS` |
| `_MochieBRDF` | `MOCHIE_PBR` |
| `_GlitterEnable` | `_SUNDISK_SIMPLE` |
| `_MainColorAdjustToggle` | `COLOR_GRADING_HDR` |
| `_EnableAniso` | `POI_ANISOTROPICS` |

`_LightingMode` is a keyword enum (`_LIGHTINGMODE_TEXTURERAMP` 0 through `_SDF` 8). Mode 5,
Flat, is the shader default, so on an unfamiliar material it usually means "never
configured", not a style choice.

**The hue-shift toggle is a foldout; the real gate is colour adjust.**
`_MainHueShiftToggle` is a UI-only toggle. Hue shift, saturation and brightness only run with
`_MainColorAdjustToggle` on (keyword `COLOR_GRADING_HDR`). A hair-tie material that lacked that
keyword (and `_EMISSION`) ignored every colour slider while its floats said "on".

**Never call `DisableKeyword` directly; set the float and run `FixKeywords`.**
A raw keyword change produced magenta, uncompiled variant combinations.

**Keywords can't be animated: keep the keyword on and animate strength from 0.**
Tag the strength property `<Property>Animated` before locking, and verify the off state
renders identically to the feature being absent.

**Apply rendering presets by setting every property in the preset yourself.**
Thry's preset actions don't fire on a scripted `SetFloat("_Mode", ...)`. Set mode, blend
factors, ZWrite, render queue and the RenderType tag, then run `FixKeywords`. The
force-opaque flag alone doesn't make a transparent-mode material opaque; the full opaque
preset does. When a sheer material renders solid, check that flag first, since vendors ship it
on.

**Run `FixKeywords` after each step when isolating a keyword-gated problem.**
Reverting a float can leave the section active until Thry reconciles its keywords.

## Binding vendor materials

**Bind by FBX slot name through an alias map, never by position.**
Imported slots carry placeholder names, Blender slot order doesn't match Unity submesh order,
and project materials get renamed. Build an explicit slot-name-to-material table per mesh.
When slots already hold project materials, read the original names from the prefab source
renderer (`PrefabUtility.GetCorrespondingObjectFromSource`). Search `Renderer`, not only
`SkinnedMeshRenderer`.

**Exclude FBX-embedded and generated materials from the candidates.**
Embedded materials are named exactly like the slots, so an exact-name match grabs the blank
embedded one. Skip VRCFury temp folders and NDMF generated folders, which are rebuilt on every
build. Score by token overlap, penalize conflicting garment roles (legs versus wings), and let
the user pin a colorway token so every piece gets the same variant.

**Pick vendor variants by name token straight from the package's path list.**
Vendors typically name materials `<Piece> <Variant>.mat`; list them from the `.unitypackage`
without importing and let the user choose.

**Build real materials in Unity; Blender materials don't reach VRChat.**
Only slot names, per-face material indices and UVs survive the FBX. Name slots cleanly in
Blender so binding by name works.

**If you build vendor materials from a template, replay the vendor's `.mat` values.**
Copying your base's material and binding only `_MainTex` and `_BumpMap` leaves untextured trim
slots wearing the template's texture (a halo rendered as a black ring). Parse the vendor
`.mat` YAML and replay the families that describe the garment: `_Matcap*`, `_Decal*`,
`_Glitter*`, `_Rim*`, `_Mochie*`, `_CubeMap*`, `_MainColorAdjust*`, `_Alpha*`, `_Mode`,
`_Cutoff`, `_Cull`, the blend factors and `_Color`; clear `_MainTex` where the vendor had none.
Keep your own lighting, AO, outline, tile-discard and detail settings, and keep the vendor's
render queues (see [Render queues](#render-queues-for-sheer-materials)). Binding the vendor's
own `.mat` files, as `MaterialBinder` does, avoids all of this.

**Bake a separate opacity map into alpha, and make single-sided cards double-sided.**
Some vendors ship a separate opacity map and base-colour PNGs whose alpha is something else.
Bake the opacity into each colorway's alpha (or use `_AlphaMask`). Feathers and lace read best
as Cutout at 2450 with alpha to coverage enabled and `_Cull 0` for single-sided
geometry. Separate metallic and
roughness maps go into one packed `_MochieMetallicMaps` (R metallic, G smoothness as
1 - roughness in the recipe that worked, with the channel selectors set explicitly); confirm on
a glossy region by render. An albedo without alpha in Cutout mode is simply opaque.

**Rebuild a material in place by rewriting the `.mat` body and keeping its `.meta`.**
The FBX slot remap and every toggle still resolve through the GUID.

**Fix texture import types after binding.**
Normal maps as Normal map, masks linear (sRGB off), cubemaps as Cubemap, generated matcaps
with Clamp wrap. Keep alpha at 255 in channel-packed mask textures, because compression
garbles RGB wherever alpha is 0.

**A material overwrite drops animation plumbing.**
`CopyPropertiesFromMaterial` copies the donor's rest values but not the `Animated` tags,
global-mask assignments or colour-adjust masks, which kills or inverts toggles. After any
overwrite, diff the `Animated` tags and the rest value of every VRCFury-driven property against
a backup.

## Porting materials between avatars

**Check shader and texture permissions before porting.**
Check the donor and target asset terms before reusing textures or materials
([licensing](licensing.md)). Transfer permitted textures with their `.meta` files
and bind the material to the Toon shader installed in the destination. Check references with
`python tools/run.py material_deps check <project> <folder>`.

**Verify intentional material changes.**
Compare saved properties, texture slots, shader references, render queue and Thry tags.
Compare authorized copies by hash. Render the donor and target in the same light rig
with camera framing aligned to the features you are comparing.

**Check whether the shader uses vertex colours as masks.**
A material can use vertex colour channels for rim masks, matcaps or emission. Inspect
the material notes and channel values on the target mesh. Repaint or transfer only
permitted inputs and compare close-up renders. Check that tile discard uses the
intended UV channel on the target.

**On a different UV layout, transplant the shading recipe, not the material.**
Carry what depends on view and light: the lighting block, ramp, rims 1-2, matcaps 1-2 with their
textures, subsurface scattering, specular and reflection, clear coat, tiled detail normal and
the gradation LUT. Never carry colour adjust (`_Saturation`, `_MainBrightness`, `_MainGamma`,
`_MainHueShift*`: they are tuned to the donor's albedo, so a saturation value can turn skin
brown), theme-colour indices, or anything bound to the donor's UVs (masks, decals, emission,
global masks, a detail texture that is the donor's albedo, matcap layers the donor masked by UV
and blended with Replace or Multiply, which turned a whole body black). Then re-tune your own
colour adjust. Six transplanted recipes gave six distinct skins in editor renders.

**Your menu toggles drive properties by name, not by meaning.**
On a ported material the same property can be a different feature: a tan slider drove the
donor's fishnet decal, and a blush toggle its upper-lip decal. Remove or rewire the toggles of
every renderer that gets another creator's material.

**A ported locked material is frozen.**
Sections disabled at lock time are stripped and the masking of enabled ones is baked, so
putting a texture into a "free" decal slot showed nothing. Properties tagged `Animated` stay
live, so toggles can still drive those without a relock. Adding a feature means unlocking
(which retargets to whatever shader the original GUID or name resolves to locally) and locking
again; do it in the donor project when you can, with a render before and after.

## Render queues for sheer materials

**Transparency bugs are queue ties, not a wrong order: break ties, and keep any vendor ladder.**
Two alpha-blended materials on one queue, drawn by different renderers, have no fixed order.
Above 2500 Unity sorts them by renderer bounds-centre distance, so which one wins flips as the
camera moves: flicker and see-through where layers overlap. A vendor that ships distinct queues
per layer (2450, 2460, 2500, 2550 in one set) has already broken the ties, and flattening that
to 3000 creates the bug. The goal is distinct and ordered, never "everything at 3000". A
repoint keeps blend state (source 5, destination 10) but can leave the queue at 2000; alpha
blending at the geometry queue sorts with the opaque body and can depth-reject it, so the
skybox shows through the chest. Move those into the transparent range. Genuinely opaque
materials stay where they are.

**Count ties per avatar root, and identify a material's role by its slot.**
Equivalent colorways on different roots can share queue 3010. A tie matters only among
materials that render on the same root. Map each material to a renderer path and slot
index, then carry the order across roots by slot.
slot, never by parsing material names. Two submeshes of one renderer share one sorting
distance, so the camera doesn't flip them; one material drawn by several renderers can't be
ordered against itself by a queue at all.

**Order a ladder by measured distance to the body: the innermost layer takes the lowest queue.**
Alpha blends back to front. Use distance from the body to assign lower queues to inner
layers. For a synthetic test, use two cloth layers on queues 3010 and 3020. Render Queue Audit
reports ties per root, and Render Queue Auto Ladder plans a new order in dry-run mode
(see the [variant tools](../../tools/unity/Editor/Variants/README.md)).

**A depth-writing face must draw before cloth that doesn't write depth.**
Use an opaque proxy head and a transparent cloth layer to check sorting. A depth-writing
head on queue 3000 can draw over a nearer sleeve when both are in the transparent range.
Test a lower head queue and inspect the real render state: queue, blend factors, ZWrite,
ZTest and shader variant. Update every head material that a toggle can swap in.

**Put an opaque, depth-writing head on 2450, not 2990 or 3000.**
The built-in camera depth texture only includes queues up to 2500. At 2990 or 3000, an
opaque proxy head can disappear from that texture and lose ambient occlusion or depth of
field. Queue 2450 keeps the head in the depth texture after the body at 2000 and before
sheer cloth at 3000. Verify any separate eyes or mouth material in the same test.
Measured with Post Processing's Scalable Ambient Obscurance in editor renders; every world and
mirror has not been checked, and an effect that really uses the grab pass captures less of the
scene when it draws earlier (untested).

**A queue can't order the triangles inside one mesh: sheer self-overlap needs Early Z, which is
a look decision.**
In one alpha-blended, depth-writing mesh, stored triangle order determines which overlapping
surface draws first. Test by rendering a synthetic folded mesh with reversed triangle order.
Poiyomi's Rendering ▸ Early Z (`_RenderingEarlyZEnabled`) draws the nearest layer and can avert
order-dependent overlap. It writes depth even where alpha is low, so compare it with the
original look, especially around cut-outs. This diagnostic was checked in the editor.

**A veil or see-through hat must draw after the eyes and hair it covers.**
Put the translucent layer above all face, eye and hair queues it can overlap. Check the
result from the front, in profile and with expressions, and inspect mesh clearance separately.

**Move plain cutouts saved at 2000 to 2450.**
Vendor Cutout materials (`_Mode 1`) shipped with an explicit 2000 look fine but draw interleaved
with the opaque body and before other cutouts. 2450 is the alpha-test queue. Leave cutouts
between 2001 and 2449 alone until you know why: an eye at 2449 under hair at 2450 can be a
deliberate stencil ladder.

**Depth-writing garments on 3000 or above draw over nearer world transparency on 3000.**
Glass, haze and particles in a world can lose against such a garment while skin behind the same
glass doesn't. Not reproduced; keep it in mind when a report mentions effects or windows.

**Render queue belongs to the slot, not the colorway or the piece.**
Pieces often mix a transparent garment slot with an opaque trim slot. Custom queues survive
lock and unlock but must be set again after a shader switch.

**TransClipping gives soft card edges with depth write; it only sorts cleanly where alpha is
near 0 or 1.**
Mode 9 at queue 2460 with ZWrite on and a 0.01 cutoff gives alpha-blended edges while writing
depth, which suits hair cards whose alpha is mostly solid or empty. Where alpha has in-between
values over large areas (sheer cloth), the stored triangle order decides what shows through, as
above. Fade at 3000 with ZWrite off sorts by object centre and back strands pop in front.

**Dissolve toggles need cutout or transparent mode.**
Animate the dissolve alpha in a transition clip and verify the transition on the skinned
mesh.

## UV tile discard

**UV tile discard deletes fragments; it doesn't hide them.**
Any part of a discarded tile the cloth doesn't cover is a hole to the skybox. Only discard a
body tile when a raycast along body normals proves cloth covers it; proximity can count adjacent surfaces that never cover the skin. The tile properties (`_UDIMDiscardRow{r}_{c}`) exist only
on unlocked materials, so `HasProperty` returning false usually means the material is locked.
Which tile covers which region depends on each base's UV layout.

**For precise hiding, move only the occluded body faces into an empty tile.**
Raycast each body face along its normal against the cloth (about the cloth's standoff plus
1-2 mm), move those faces' discard UVs into a free tile, and discard that tile from the outfit's
toggle. Use a different free tile per outfit, or toggles fight.

**Poiyomi discards by integer tile and samples the fraction.**
Shifting UVs by exactly one tile keeps the texture identical, which is how bases without a
foot blendshape hide bare feet inside heels.

**Keep every face inside one tile, and remember mirrored UVs can't discard per side.**
Validate automatically: no UVs outside the grid, no faces spanning tiles.

**On merged avatars, the tile is the piece boundary, not the material slot.**
Straps, trim and metal materials are shared by many garments, so deleting by material slot
tears pieces off garments you kept. Find the discard channel by bucketing faces per tile on each
UV layer, and get piece-to-tile from the FX clips' tile curves (0 = shown). Toggle state is
invisible in Blender.

**Third-party outfits usually lack the body blendshapes stock outfits use.**
Stock outfits often hide the body with a shrink blendshape rather than discard. Without a
matching blendshape, leave discard off unless coverage is proven.

## Decals, global masks and detail albedo

**Textureless decals masked by a global-mask channel give four recolorable layers from one
texture.**
Leave the decal texture empty, put the colour in `_DecalColorN`, and select a mask channel with
`_DecalNGlobalMask`: the digit is the texture and the letter the channel (1R=1 through 1A=4,
2R=5 through 2A=8), and "texture 2" is `_GlobalMaskTexture1`. Gate the masks with
`_GlobalMaskTexturesEnable` and keyword `POI_GLOBALMASK_TEXTURES`. Positive masks (feature
white) want mask blend Multiply (2). Import masks linear, fill alpha, and remember an unassigned
global mask texture reads 1.0 everywhere.

**The decal blend type is an enum; Multiply keeps the painted detail.**
Replace 0, Darken 1, Multiply 2, Lighten 5, Screen 6, Subtract 7, Add 8, Overlay 9, Mixed 20.
Replace discards the albedo inside the mask, including painted gradients and lines.

**Decal colour isn't animatable, but decal brightness and saturation are.**
Hue rotation can never reach black; brightness at -1 can. The colour-adjust enable for decals
is a UI foldout, not a gate, while the decal hue-shift enable is a real runtime gate that new
slots need set.

**Out of decal slots: detail albedo is a fifth maskable multiply layer.**
With a neutral detail texture it reduces to `lerp(1, tint, mask * intensity)`, with its own
global-mask slot separate from the detail normal. Animate the intensity from 0. Assign an
explicit neutral sRGB-128 texture, because an empty detail texture makes the locked and unlocked
shaders disagree.

**Small masked features need resolution more than a better format.**
A small feature in a 1024 block-compressed mask quantized into a sawtooth edge; 2048 fixed it.
Build-time texture-size clamps on optimized variants bring the problem back.

## Emission

**Emission that uses the base colour as its map already follows the base hue slider.**
With `_EmissionBaseColorAsMap 1` the emission samples the base colour after `_MainHueShift`
has rotated it, so the glow follows the hue slider by itself. Adding an `_EmissionHueShift` action to the same radial shifts it twice. The second
action is only right for a flat `_EmissionColor` or an emission map of its own: then enable the
emission hue shift (a plain float gate, no keyword), tag `_EmissionHueShift` animated and add
it to the same radial, with no new parameter or texture.

**For a glow colour independent of the albedo, use a Global Theme Colour.**
Set `_EmissionBaseColorAsMap 0` and `_EmissionColorThemeIndex 1` (index N+1 is Theme Colour N,
0 is off), seed `_GlobalThemeColor0` with a saturated colour, and drive `_GlobalThemeHue0`,
`_GlobalThemeSaturation0` and `_GlobalThemeValue0` from radials, tagged animated. Emission hue
and saturation can't colour a greyscale emission map because saturation multiplies the
existing chroma. Compare a generated grey texture with a saturated theme colour using the same rig.

**For a neon tint that keeps the painted pattern, use the texture as its own emission map.**
`_EmissionBaseColorAsMap 0`, `_EmissionMap` set to the material's own `_MainTex`, and a
saturated `_EmissionColor` tint the art without flattening it.
Compare with "Override base colour" on a generated pale
texture to check for clipping to white.

**Judge emission in a dark rig.**
Compare a generated light strand in bright and dark rigs. A glow can be hard to see in the
bright render.

**Dark decal ink can't glow; put the glow on an emission slot masked by alpha.**
Decal emission is colour times alpha times strength. Mask the emission with the sheet's alpha,
not RGB, so dilation padding doesn't leave a halo.

**Don't light teeth with emission; it outlives the shading it was meant to fix.**
Emission used to compensate for a dark ramp can leave teeth visibly glowing after the
ramp changes. Compare the teeth with the cheek with the jaw open in studio, dim and dark
rigs. Recheck any compensating emission or additive matcap when changing the shading.

## Shading levers

**A skin's "feel" comes from a few view and light settings, not from its paint.**
Render the same synthetic mesh with different lighting, rim and matcap values, then choose
the appearance with the user. Start with the illustrative settings below.

| Setting | "Flat and bright" example | "Formed" example | What it does |
|---|---|---|---|
| `_ShadowStrength` / `_ShadowOffset` | 0.12 / +0.35 | 0.70 / -0.125 | Independent controls for shadow darkness and where the terminator sits |
| `_ShadowColor` | grey (0.87) | cool (0.70, 0.75, 0.85) | A cool shadow makes lit skin read warmer; grey only dims |
| `_LightingMinLightBrightness` | 0.08 | 0 | Whether the skin can go fully dark |
| `_LightingIgnoreAmbientColor` | 1 | 0 | Whether the world's ambient tint reaches the skin |
| Rim 1 / rim 2 | white, blend 1.0 / white | dark red (0.49, 0.09, 0.09) at 0.65 / black at 0.43 | Bright edge glow versus a warm edge bleed over a dark grazing band |
| Matcap 1 | Multiply 0.03 | Multiply 0.24 + Mixed 0.17 | View-tracking darkening of surfaces turning away; the biggest form lever |
| Clear coat | 0.2 | 1.0, reflections about 0.5 | Gloss |
| Gradation LUT `_MainGradationTex` | off | on | A tone curve on the albedo |

The multiply matcap is not real ambient occlusion; it darkens by view angle only. On an
outlined avatar the outline carries the silhouette, so see the rim rule under
[Head and body lighting parity](#head-and-body-lighting-parity) before copying rim values.

**Clamps keep a skin readable in dark worlds at the price of never going dark.**
Compare clamped and unclamped shading on a generated sample in a dark rig. Minimum
brightness around 0.05–0.08 and monochromatic around 0.2–0.4 are starting points.

**Gate sheen to lit surfaces with the matcap light mask.**
`_Matcap*LightMask` at 0.5–1.0 confines the effect to lit surfaces.

**Know what each matcap blend does.**
Multiply only darkens and is strongest at grazing angles, so a mid-grey matcap at about
0.2-0.28 acts as view-tracking occlusion. Mixed brightens in proportion to albedo without
shifting hue; Add pushes toward the matcap's own colour and clips. A base-colour mix around
0.74-0.85 lets one matcap serve any skin tone, and the light mask confines shine to lit
surfaces.

**TextureRamp lighting has no per-region shadow lever, and the AO map slot does nothing on a
soft ramp.**
The shadow-strength mask properties only work in Multilayer Math mode and are inert under
TextureRamp. `_LightingAOMaps` moved skin pixels by less than 1/255 under studio, side and
ambient light on a soft ramp. Fix regions that shade wrong (teeth, mouth interior) in the albedo
or with a matcap, and keep the ramp's shadow end neutral grey if non-skin geometry shares the
material. Baked self-occlusion multiplied into the albedo gave 25-30/255 crease depth at no
runtime cost (mask the eye whites, and floor pinched tips with `max(ao, local - 0.12)`); whether
that much shading suits every world is a taste call for the headset, not the editor.

**Turning glitter off doesn't remove sparkle.**
Strong Mochie specular on a pushed normal map makes the same small bright glints. The lighting
mode called Skin and the separate subsurface-scattering toggle are different controls; don't
enable both because of their names.

**Start hair shading with anisotropic highlights.**
Anisotropic specular follows the strand direction. If you plan to start from a shader
preset, check the terms of that preset for your intended use. The SP_*Hair section presets
use _EnableAniso and the POI_ANISOTROPICS keyword.
`_AnisoAdd` controls shine. Try 0.1 for subtle shine, 0.4 for glossy and 0.8 for silvery.

**Draw eyes through hair with stencil or queue order, not ZTest.**
None of 69 surveyed eye materials overrides ZTest. Writer: `_StencilCompareFunction 8` (Always),
`_StencilPassOp 2` (Replace); reader: compare 5 or 6 (Greater, NotEqual), pass 0 (Keep).
Poiyomi's shipped "Eyes Over Hair" stencil presets are inert (the only writer compares Equal
with Ref 255 against a cleared buffer); copy the `SP_Stencilled Outline` idiom instead (Ref 25,
writer Always/Replace, reader NotEqual).

**Recolour irises without touching sclera or pupil with saturation -1.**
`_Saturation -1` with colour adjust on removes the iris colour but leaves white and black alone,
so one slider recolours only the coloured part. `_MainColorAdjustTexture` (R hue, G brightness,
B saturation, A gamma) masks colour adjust per region.

**A white-looking material in the Scene view is a view setting.**
Flat lighting mode renders without scene lighting in the default Scene view; toggle the Scene
view's lighting and effects. It doesn't affect uploads.

## Head and body lighting parity

**Keep head and body lighting settings identical.**
Head and body meet at a visible seam. Any difference in shadow strength or offset, minimum light
or lighting mode shows as a line at the jaw. Tune the face through albedo, decals and a stronger
rim instead. Queue matters too: a head above 2500 misses world AO that the body gets
([Render queues](#render-queues-for-sheer-materials)).

**Split the head submesh when the skin and the eyes need different shading.**
Eyes, mouth and facial skin often share one head material, so a new lighting mode for the skin
also changes the eyes. Copy the face mesh and partition its triangles into skin, emote and
eyes/mouth slots, keeping vertices, normals, UVs, skinning and every blendshape; the eyes/mouth
slot keeps the original material and its own queue. The split mesh is a frozen copy: redo it
after every FBX re-export.

**Anchor every renderer's light probes to one chest bone.**
With no probe anchor, each renderer samples probes at its own bounds centre (hips versus head),
so head and body light differently in any world with a vertical light gradient. Set the anchor
override on every renderer of the avatar, outfits included.

**Turn off cubemap emission on faces unless you mean it.**
It resolves black in the editor and to the world skybox in game, which makes a face glow under
bright skies.

**Without outlines, the rim light carries the silhouette.**
On outlined avatars the ink line defines the silhouette, so rims can be wide, soft and partial.
Don't copy an outlined donor's rim values onto an outline-free look; tune by render. Blend
strength is the most diagnostic number.

**Judge materials in Unity renders, not Blender previews.**
EEVEE doesn't reproduce Poiyomi. See
[qa-and-verification.md](qa-and-verification.md#unity-renders). Lighting verdicts only settle
in game across several worlds: a skin that passed every editor rig read "harsh" in clubs.

**Resolve texture GUIDs before reusing a material setup.**
The GUID identifies the file's source. Confirm the terms of that specific file before
copying or sharing it. See [shader material licensing](licensing.md#reusing-shader-assets-and-settings).
