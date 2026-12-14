# QA and verification

Most expensive mistakes here came from trusting evidence that looked right: a clipping
percentage, a Blender preview, a scripted render with a stale pose, editor stats before the
build ran. This playbook lists the renders Claude and humans can judge reliably, the numbers
that lie, strain screens for posed garments, how to measure the built avatar instead of the
editor scene, motion tests, how to judge candidates and check them in game, and a deterministic
checklist before upload.

## Blender renders Claude can judge

**Render flat solid previews for fit and shaded previews for texture.**
Solid grey renders undersell texture quality and caused false "the quality is bad" reactions;
shaded previews of vendor PBR don't show how the toon shader will look either. Use each for what
it shows.

**Paint the body red under grey garments to find poke-through.**
A Workbench render in object-colour mode with the body red and garments grey: any red pixel on a
garment is body showing through. Distinct flat colours per garment show piece boundaries at a
glance, with cavity and shadow on.

**Look from below.**
Front, side and back views miss the usual failure zones: armpits, inner thighs, lower chest, straps,
hems, soles and the back waistband face downward. Add low front and back shots, a straight-up
shot, and close-ups framed on the relevant bones.

**Label every tile and build contact sheets without extra dependencies.**
Burn the view name in with the render stamp note and tile images with numpy (`foreach_get` on the
pixels, flipping row order), so a sheet reads on its own.

**Use your own orthographic camera for headless renders.**
A base file's scene camera may have a misleading long lens.

**Probe the EEVEE engine ID instead of hardcoding it.**
Blender 4.x accepts `BLENDER_EEVEE_NEXT` and 5.0 accepts `BLENDER_EEVEE`; each rejects the other.
Pick whichever appears in the render engine enum.

**Remove temporary colour attributes before exporting.**
The FBX exporter ships colour attributes, including heatmaps added for QA.

**Render between placement steps.**
A 30-second multi-angle render after each combined move, rotate or scale step catches misplacement
before it compounds; the top view exposes left-right errors and back views expose wing and tail
errors.

**Render the vendor's own piece on the vendor's base body, framed like yours.**
Load the vendor FBX onto the vendor's base body and render it with the same cameras, flat colours
and heels state as your fit, side by side. On spiked cups, neck stacking and shoes the numbers
kept lying while the pair of renders settled it at once; on one vendor's stock heeled body the
vendor's own shoe showed the toes through the platform, which proved a "too tight" reading was a
stance artefact ([blender-fitting.md](blender-fitting.md#diagnose-against-the-vendors-own-fit)).

## Numbers that lie

**Clipping percentages rank meshes; they don't pass or fail them.**
A mismatched body pose can inflate the burial score, and a skirt can enclose leg space
by design. Compare median garment-to-skin distance and confirm with the red-body render.

**Render before chasing clearance numbers.**
Automated audits mislead on flared gowns, torn or inner layers, hoods, centre-line creases and T-pose
underarms, and heeled-rest bodies need the heel pose applied when measuring legwear. Compare with a
render of the raw vendor piece.

**Never compare raw Blender vertices with baked Unity vertices.**
`v.co` in Blender is un-skinned and `BakeMesh` in Unity is skinned; mixing them invented a
centimetre gap. The definitive test: instantiate a fresh copy of the exported FBX in the scene and
bake both it and the live avatar the same way. A match within a few mm means the scene faithfully
reflects the export.

**Judge hair fit visually.**
Nearest-surface coverage can't tell a cap behind the skull from a braid in front of it; the metric
ranked the worse hair as better.

**Measure torso widths with arm vertices excluded by weight.**
Drop vertices whose dominant group is an arm or hand bone; an absolute-X clamp can't separate the
arms from the shoulder band in T-pose.

**Measure before claiming a cause.**
Several confident diagnoses were wrong until measured. Render the A/B and diff numerically
([working-with-claude.md](working-with-claude.md#probe-first-then-build)).

**A distance to the body is only meaningful next to the vendor's own.**
An ornament can have a large standoff by design. A top's median can also hide a large local
deviation near a chest bone. Compare each piece with the vendor's piece on the vendor's base,
group measurements by dominant bone, and check shape fidelity as well as distance
([vendor baseline](blender-fitting.md#diagnose-against-the-vendors-own-fit)).

**Judge every physics fix on two numbers: vertices inside the body and how far the shape moved.**
A skirt that clears the body can still stand away from its authored silhouette. Report
both measurements against the authored rest
([Standing sag](physbones.md#standing-sag)).

**Native PhysBone runs don't repeat exactly; A/B a weight change on the same bone motion.**
Variation between identical simulations can exceed the effect of a weight change. Record
one bone motion and bake each candidate on that recording to isolate the effect of its weights.

**Verify a batch pass by re-reading the saved scene for every root, not by its own summary.**
Reopen the saved scene and verify every root independently. A per-chain log can cover just
one root and leave broken variants undetected. Use the same check across projects
([backup and safety](backup-and-safety.md#scripts-that-touch-many-projects)).

## Strain screens

Read the crossing triangle count alongside vertex burial. A triangle can
cross the body even if all its vertices clear the burial test. After a pose
bake, check the final geometry in every pose and review the stretch numbers and
renders before keeping the candidate.

**Measure deformation as edge-length and triangle-area ratios per region, never by bounding box.**
Rotating a rigid panel changes its bounding-box width without stretching anything; a 20 mm edge
that becomes 50 mm is 2.5x stretch whichever way it faces. Compare the same edges and triangles
posed against rest at the same body setting, per region (inner thighs, pelvis, chest roots
and centre line, armpits, elbows, knees). Report the worst value and p95/p99 by region.
Screening levels that worked: stretch 1.5x, compression 0.5x, triangle area 2.0x and
0.25x. They flag candidates; they are not tolerances. Keep the edge and area checks separate: one
triangle collapsed below 0.25x with no edge flagged. Give every body setting (slider value, heels
on or off) its own rest reference. Screen the matching body region in the same pose to see
whether the defect starts in the body or garment ([weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion)).
`pose_clip_audit.py` reports `max_stretch` and `edges_over_2x` per pose and garment.

**Pose each leg sideways on its own, and check the pose went where its label says.**
Bands weighted to the opposite leg and inner-thigh panels pulled by the thigh can fail
only in a side lift. Test each leg at 30, 60 and 90 degrees, plus front knee lifts, seated,
spread, squat, arms up, down and forward, and a torso twist. Verify the achieved direction
and angle. Define poses about world axes
and convert them into each bone's frame (`bone.matrix_local.to_3x3().inverted() @ axis`), so one
pose file bends every rig the same way whatever its bone rolls. `pose_clip_audit.py` ships the
side-leg poses that way and reports the `achieved` angle and tail position of every posed bone
([blender-fitting.md](blender-fitting.md#clipping-checks)).

**Audit chest garments by swinging the simulated chest bones to their limit.**
A static audit can pass a top that clips in motion. Pose the simulated bones, with and without
their children, to positive and negative half and full angles about two axes. Count vertices that
cross the skin relative to rest and report the largest edge stretch.
`pose_clip_audit.py --swing "ChestSecondary_L|ChestSecondary_R"` does this, and `rebind_region_weights.py` audits
its own fix the same way
([weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion)).

**After any clearance or push, compare the edited vertices and every incident edge and triangle
with the mesh before it.**
Nearest-surface pushes can clear the body while creating spikes, folded triangles or broken trim:
small detail edges can stretch even when the garment clears the body. Measure physical
millimetres against the mesh before the correction and against the
vendor original, with no automatic rescaling (it would hide a fitting warp). A smaller penetration
count is not permission to skip this.

**Report fit reviews with separate statuses.**
Keep `capture_completed` (data was collected), `screen_status` (numeric candidates found or not),
`visual_review` (which images were actually opened), `runtime_review` (built avatar and physics,
or not tested) and `fit_status` (needs review, verified for the stated coverage, or not tested)
apart. A clean numeric screen is not approval, and rendered images nobody opened are not visual
evidence. Keep each new failure as a regression case: the pose, region, body setting and image.

## Bind pose and export integrity

**Bind-pose problems are invisible in Blender rest renders.**
A mesh at rest renders at its modelled position, so a vendor rig whose rest pose differs from yours
looks perfect in Blender and misplaced once Unity rebinds it. Before trusting an outfit that was not
reweighted to your body, render the posed avatar in Unity with graphics on, and read the numeric
bone parity report rather than bone names alone.

**Re-import every exported FBX into an empty scene and count.**
Meshes, bones, vertices, shape keys, vertex groups and material names per mesh. The exporter has
dropped large meshes without a warning
([weights-and-bones.md](weights-and-bones.md#verify-the-export)).

## Unity renders

**Judge materials and looks in Unity with the real shader.**
Blender critique loops on colour stop converging because EEVEE is not the toon shader. Capture the
avatar in Unity from four angles under several lighting setups (bright day, dark club with coloured
fill, warm sunset), turning scene lights off and restoring them afterwards, and tile the shots into
one sheet. The batch entry is `AvatarPipeline.AvatarLookCapture.RunBatch`, and it needs an
invocation with graphics.

**Lighting verdicts only settle in game, across several worlds.**
Use the Unity sheet to find shading problems, then compare the material in bright, dim and
coloured world lighting before applying it across variants.

**Disable async shader compilation before every render batch, and warm shaders a frame earlier.**
A solid cyan render is Unity's "still compiling" placeholder, not a broken material. Set
`ShaderUtil.allowAsyncCompilation = false` and `EditorSettings.asyncShaderCompilation = false`
before each batch, not once per session, because it can turn itself back on. Right after unlocking
or keyword changes, do a throwaway render in an earlier editor call, then capture, and gate the
image on a cyan pixel count.

**Scripted bone or blendshape changes don't reach `Camera.Render`.**
The skinning is stale, so the render shows the old pose while material edits do show. Bake the
renderer (`BakeMesh`), put the result on a temporary MeshFilter and MeshRenderer at the renderer's
transform, disable the original, render, then restore. Check that the bake actually moved vertices
before trusting any comparison.

**Bake proxies with `BakeMesh(mesh, false)` and place them at unit scale.**
`false` bakes in world scale, in the renderer's position and rotation, so a proxy with scale 1
at the renderer's transform matches. `true` bakes true local space, which needs the renderer's
own scale on the proxy (or its `localToWorldMatrix` for measurements); with a unit-scale proxy
it threw a hair renderer with a tiny import scale kilometres away.

**Renderers that blend baked light probes ignore a capture rig's ambient colour.**
When the scene has baked light probes, a flat red ambient left a probe-lit renderer unchanged,
and a three-rig render ladder came back identical. Set the captured renderers'
`lightProbeUsage` to Off for the shot (restore it after) or render in a preview scene; the look
sheet, Render Lab and colorway sheet do this. Without baked probes, flat ambient changes apply at
once (measured in Unity 2022.3.22). `DynamicGI.UpdateEnvironment()` is not needed for flat
ambient and did not help probe-lit renderers; if you call it anyway, never set
`RenderSettings.skybox` to null first, which zeroes the scene's `m_IndirectSpecularColor` and
gets saved with the scene.

**Isolate what you measure.**
Use the camera's culling mask so other bright parts don't pass a threshold, draw the rest of the
mesh in black in the same pass so the depth buffer hides unseen geometry, and copy UVs onto partial
meshes, or the shader samples texel (0,0) and the region ignores texture edits entirely.

**Render material variants in memory.**
For shader A/B work, clone the material, apply property, keyword and texture changes (loading trial
textures from disk so they never enter the asset database), render with a temporary camera while
other roots are hidden, and restore everything in a `finally` block. A spec file lets Claude shoot
dozens of variants without a domain reload.

**Edit-mode renders show every mesh regardless of toggle defaults.**
Hide default-off pieces before judging a look, and re-hide them after an FBX re-import, which resets
prefab active states.

## Measure the built avatar, not the editor

**The SDK panel rates the scene before the build runs.**
Build-time tools can strip unused bones and PhysBones or merge meshes and materials. For a
synthetic example, a project could have 100 PhysBone components before build and 60 in the test
copy. Record both numbers so it's clear which one came from the build.

**Measure a local test copy.**
`AvatarPipeline.Variants.BuildStats.Measure(root, "auto")` tries the VRCFury editor test copy
first, then NDMF manual bake, then rates the scene root. Check the reported source because
only the VRCFury path includes VRCFury's changes. The tool uses the SDK's public performance
calculator and destroys the temporary copy. For an NDMF-only check, bake the saved root so
the plugin resolves prefab override references. Use the SDK Builder for local build validation
and VRChat's in-game performance panel to confirm the final rating.

**Inspect the built avatar before publishing.**
Use the SDK Builder for validation and a local test build. Check the avatar identity, bundle
size, parameter cost, menu, bones, materials and render queues. Optimizers can rename and merge
meshes and textures, so match by role or stable asset reference when comparing the built copy.
Check every face material and any material the built animator swaps in
([render queue guidance](poiyomi-materials.md#render-queues-for-sheer-materials)).

**Read the failing callback before blaming your own change.**
Third-party build plugins can fail on their own, including when a plugin contacts its own
server or needs initialization through its inspector. The first `<Type>.OnPreprocessAvatar`
frame in an error stack can identify the failing plugin. Diagnose and resolve it before
continuing to the SDK Builder.

**Test copies and uploads lock Poiyomi materials.**
Unlock materials before editing or rendering after a build
([poiyomi-materials.md](poiyomi-materials.md#lock-state)).

**Log one line per stat.**
The MCP console bridge truncates multi-line log messages, so a tagged line per finding parses
reliably.

## Play mode and moving tests

**Prefer editor-only verification over play mode, except for PhysBone behaviour.**
The VRCFury test copy and NDMF manual bake need no play mode. Check settled standing and
representative movements locally before publishing. The [motion study](../../tools/blender/motion/README.md)
is an optional diagnostic. Its Unity simulation is compile-checked only. Review the
per-pose audit and `WALK` findings even if the judge exits successfully.

**If you need play mode, hide the other avatar roots first and save everything.**
With many active roots, entering play mode can be slow. Remember each root's active state,
deactivate the ones you aren't testing, then restore them. Keep live bridge queries small.
After an interrupted play-mode session, check `git status` and the saved scene.

**Null bones only show in motion; move the avatar after every FBX swap.**
Vertices on a null bone sit at bind pose, so static renders and edit-mode checks pass. Scan all
renderers for null bones and verify movement with a baked pose before uploading
([Unity project setup](unity-project-setup.md#re-exported-fbx-bone-repair)).

**Settle dangly pieces with teleport-shake bakes, and check plain standing too.**
Measure settled clearance after a few shakes and again after the avatar stands still for a few
seconds. Soft settings can let skirts and bows sink without any motion
([Standing sag](physbones.md#standing-sag)).

**Guard scripted edits against play mode.**
Changes made in play mode are discarded.

**PhysBone studies can run headless, in play mode, in batchmode.**
`AvatarPipeline.MotionStudy.RunBatch` is compile-checked only. For this optional diagnostic,
launch Unity with `-batchmode` and graphics as described in the
[motion study guide](../../tools/blender/motion/README.md). The tool copies the root to an empty
scene, disables the Animator, drives the humanoid leg joints and bakes each renderer at
each settled pose. Give the bakes a separate output folder outside `Assets/`.

**A motion test must check that bones return to where they started.**
A test that measures residual motion can pass a chest chain that stays compressed. Compare
bone positions against the starting pose after bouncing and leaning. Use the 2 mm residual
threshold as a starting point. When animations depend on PhysBone outputs,
feed each chain's `_Squish`, `_Stretch`, `_Angle`, `_IsGrabbed` and `_IsPosed` parameters into the
FX controller every frame, or the test can't reproduce what the client does.

## Judging candidates

**Write the pass criteria before building, and score every line in the report.**
A criteria file written first (what is measured, in which poses, what counts as a pass) made every
miss visible and stopped goalposts moving. Score each line PASS or MISS with its number.

**Make the gates relative: no worse than the previous version, or than the vendor's own model.**
An absolute physics gate failed every reference, including the vendor's own outfit on the vendor's
own body. What held up for skirts: a sustained entry is the same vertex more than 2 mm inside the
body for at least three 60 Hz frames while the reference's is not; tolerate up to 14 mm deep and 34
frames, plus at most one new visible break of 0.33 s or less per motion. For each motion, report
better, same or worse with the number, and judge the whole table; one worse row is a note for your
review ([physbones.md](physbones.md#collision-checks-a-soft-budget)).

**Check that a limit measures the defect, not the fix.**
Check that the threshold measures the visible defect. Judge hand fixes by visible skin, with
crossing counts as supporting evidence. If a candidate improves the outcome you want but misses
a threshold, document the miss and review the images before deciding.

**Have a separate judge review each candidate before release.**
Give a different reviewer the user's goal, criteria, measurements, pictures and diff. Ask
for a verdict before sharing the builder's recommendation. Have the reviewer name any visible
regression, change outside the brief or claim they could not verify. Build candidates with a
SHIP or SHIP WITH NOTES verdict for the user to publish.

**Compare motion blind.**
For physics A/B, give the judge paired clips with randomized labels and synchronized views, plus
the measurements for both directions; it judged follow-through and visible breaks without knowing
which was new.

**Judge at the distances people see.**
Compare stills at mirror distance and close up, plus a continuous turn under bright and
club lighting. Judge the rendered avatar. A softened highlight can be invisible from a
distance and obvious in a close-up.

**Lead with one pick and one picture.**
Long result dumps are hard to follow. Show the recommended option and one labelled comparison
sheet first, with the other options a constant away, then the numbers for anyone who wants them.

## In-game checks

**Upload a candidate as its own private review avatar before it replaces anything.**
Use a separate test avatar so you can compare it with the current version in the same
world. Confirm the test avatar uses the approved base appearance. Switch the live build
only after reviewing the test version.

**Use a short checklist per version in the poses that changed.**
Name the pose and place, what should improve, what should stay consistent and how to
restore the previous build. For example, sit with knees raised and compare both leg
hems, then lie down and check whether the skirt stays clear of the legs. Saved menu
values are kept per avatar ID, so reset the avatar when testing a new default.

**Keep "not yet worn" visible until it is.**
Record each version as measured, judged or worn, and don't call a change confirmed from renders or
a judge verdict. Several fixes here are still waiting for that check, and say so.

## Pre-upload checklist

Deterministic checks, no judgement needed. Find SDK types by name through reflection so the audit
still compiles when a package is missing.

| Check | Pass |
|---|---|
| Missing scripts | 0 |
| Null bone slots, every renderer including base meshes | 0 |
| Weighted bones deviating from bind pose | 0 |
| Body-hugging garments skinned to a single bone (the automatic fit's `single_bone_meshes`) | none |
| Garment vertices with no weight at all (the graft's `unweighted_verts`) | 0 unresolved |
| Empty material slots, `InternalErrorShader` or null shaders | 0 |
| Renderer bounds centres far from the hips | none |
| Bones resolving outside the avatar root, null root bones | none |
| Duplicate outfit instances, stale test-copy roots | none |
| Two roots sharing a blueprint ID (except PC/Android pairs) | none |
| Hip-zone garment chains missing a thigh collider they can reach, every root | 0 (`Tools/Avatar Pipeline/PhysBones/Garment Colliders/Verify`) |
| Moving points, end bones included, inside a bound collider at rest | 0 (the same Verify run) |
| Collider fields on derived roots vs their source root | 0 misaligned, 0 far from their bone (`Tools/Avatar Pipeline/Variants/Audit/Variant Colliders`) |
| Standing sag and clipping in movement | Check movement and clipping manually in the intended poses and compare with the previous version |
| PhysBone colliders and collision checks on the built avatar | reported, and in the changelog |
| Meshes generated by a build step | `isReadable: 1` in their `.meta` |
| Name and description | match the version being uploaded |
| Content tags on the live record | the same before and after the upload |
| Toggles writing the same property on the same renderer | audited |
| VRCFury missing-path warnings | 0 |
| Parameter cost | reported |
| Rank | measured on a built copy |
| Streaming mipmaps on mipmapped textures, cubemaps and package textures included | on |
| Bundle within VRChat's download and unpacked limits | checked with a local build for heavy roots |
| Thumbnail | 1200 x 900 RGB, not cyan |
| Materials | unlocked at rest, or deliberately locked |
| Scene saved before the build | yes |
| Upload rights and blueprint | Check the base, outfit and add-on terms. Verify the selected root, with a blank ID for a new test or the intended existing ID for an update |
| After publishing | Verify the updated avatar and Private visibility in the SDK before recording it |

**Know what actually displaces a piece.**
For skinned meshes a wrong parent GameObject is harmless, because vertices follow bones. Real
displacement comes from bones outside the avatar root, null bone slots, a null root bone, a
bind-pose mismatch, or a static MeshRenderer authored in another space. Audit every root, including
inactive pieces.
