# Playbooks

These playbooks cover outfit intake, Blender fitting, Unity materials and toggles, PhysBones,
variant avatars and private SDK publishing. Use the symptom index to troubleshoot or the
reading order to fit your first outfit.

## How to read them

Each rule is a bold one-line statement followed by why it matters or how to apply it. Facts
that depend on a tool version say so, for example "(observed with VRCFury 1.1288)". Where the
notes behind a rule disagreed and the question is still open, the rule states both
observations and a quick test to settle it. Examples use the repo's placeholders:
`ExampleBase` for the base avatar and profile, `MyAvatar` for an avatar root, `ExampleOutfit`,
`VendorA`, and `avtr_00000000-0000-0000-0000-000000000000` for a blueprint ID. Contract names
(home folder, env vars, sentinels, entry points) are defined in
[../dev/ARCHITECTURE.md](../dev/ARCHITECTURE.md).

## Reading order for a first outfit

1. [working-with-claude.md](working-with-claude.md): how to split work between you and Claude.
2. [backup-and-safety.md](backup-and-safety.md): set up local-only git before touching anything.
3. [licensing.md](licensing.md): record the purchase's terms.
4. [acquire-and-import.md](acquire-and-import.md): inspect packages, import the FBX.
5. [blender-fitting.md](blender-fitting.md): choose auto fit or checkpoint, align, fit, check.
6. [weights-and-bones.md](weights-and-bones.md): weights, grafts, export and re-import checks.
7. [unity-project-setup.md](unity-project-setup.md): clone the project, attach, repair bindings.
8. [poiyomi-materials.md](poiyomi-materials.md): bind and fix materials.
9. [vrcfury-scripting.md](vrcfury-scripting.md): toggles and menus.
10. [physbones.md](physbones.md): physics for the new chains.
11. [qa-and-verification.md](qa-and-verification.md): renders, built-avatar stats, checklist.
12. [upload-and-blueprints.md](upload-and-blueprints.md): private upload without overwriting anything.
13. [release-and-versioning.md](release-and-versioning.md): once the avatar is the one you wear, ship each change as its
    own version you can switch off again.

Reach for [material-variants-and-colorways.md](material-variants-and-colorways.md),
[performance-basics.md](performance-basics.md) and
[mcp-and-automation.md](mcp-and-automation.md) as the need comes up.

## If you're hitting this, read that

### Blender

| Symptom | Read |
|---|---|
| Outfit lies on its back or sits rotated 90 degrees after import | [blender-fitting.md](blender-fitting.md#alignment-and-orientation) |
| Fit "completes" but vertices didn't move, and weight transfer uses point inpainting with few groups | [blender-fitting.md](blender-fitting.md#alignment-and-orientation) |
| Fit reports success but a mesh is unchanged (`fit_unchanged` in the DONE payload) | [blender-fitting.md](blender-fitting.md#elastic-clothing-fit-settings) |
| An oversized or loose garment came out shrink-wrapped after the graft | [blender-fitting.md](blender-fitting.md#alignment-and-orientation) |
| Chest cups pop off the body after a graft | [blender-fitting.md](blender-fitting.md#alignment-and-orientation) |
| A single spike sticks out of a garment in game | [blender-fitting.md](blender-fitting.md#alignment-and-orientation) |
| A piece looks floating or too tight, and you can't tell whether it's a bug | [blender-fitting.md](blender-fitting.md#diagnose-against-the-vendors-own-fit) |
| Whole outfit sits too high, yet the fit audits pass | [blender-fitting.md](blender-fitting.md#diagnose-against-the-vendors-own-fit) |
| A shipped fit is bad and earlier fix passes made it worse | [blender-fitting.md](blender-fitting.md#refit-from-the-vendor-file-not-on-top-of-old-fixes) |
| An always-on underlayer shows through a closer fit | [blender-fitting.md](blender-fitting.md#refit-from-the-vendor-file-not-on-top-of-old-fixes) |
| One garment piece looks stretched, or "pulled" by its neighbour | [blender-fitting.md](blender-fitting.md#diagnose-against-the-vendors-own-fit) |
| Skirt or flared garment collapsed onto the legs | [blender-fitting.md](blender-fitting.md#choose-the-fit-style) |
| Garment crushed, chest vanished into the torso after fitting | [blender-fitting.md](blender-fitting.md#elastic-clothing-fit-settings) |
| Clipping on one side only | [blender-fitting.md](blender-fitting.md#elastic-clothing-fit-settings) |
| Belt, garter or choker floats off the body like a hoop | [blender-fitting.md](blender-fitting.md#push-out-and-clearance) |
| Tight shirt ballooned after push-out | [blender-fitting.md](blender-fitting.md#push-out-and-clearance) |
| Thigh bands or shorts float on a slimmer body after a clean graft | [blender-fitting.md](blender-fitting.md#push-out-and-clearance) |
| Inner layer pokes through the outer one after clearance, or a bodysuit pierces stockings | [blender-fitting.md](blender-fitting.md#layered-garments) |
| Clipping percentages look alarming | [blender-fitting.md](blender-fitting.md#clipping-checks) |
| Heels lift the avatar and the first-person view | [blender-fitting.md](blender-fitting.md#heels) |
| Heels sink into the floor or float, or feet sink into the platform or hover above the insole | [blender-fitting.md](blender-fitting.md#heels) |
| Footed bodysuit or stocking looks flat-footed, toes jut forward at the ankle | [blender-fitting.md](blender-fitting.md#heels) |
| Chunks flicker out of fingers or nails | [blender-fitting.md](blender-fitting.md#base-mesh-checks) |
| Outfit hard-clips the body and doesn't deform at all | [weights-and-bones.md](weights-and-bones.md#stage-order) |
| Fingers explode or vertices collapse to the origin after renaming bones | [weights-and-bones.md](weights-and-bones.md#renames-orphans-and-symmetry) |
| One side of an asymmetric vendor chain sits centimetres off its cloth | [weights-and-bones.md](weights-and-bones.md#keeping-vendor-weights-with-a-graft) |
| A strap tears in a split, or stands off and folds at the hip like a doll joint | [weights-and-bones.md](weights-and-bones.md#smallest-fix-on-a-clean-source) |
| The body itself hinges like a doll at the hip when a leg lifts | [weights-and-bones.md](weights-and-bones.md#smallest-fix-on-a-clean-source) |
| Skin pokes out at the edge of a tight glove or cuff | [weights-and-bones.md](weights-and-bones.md#smallest-fix-on-a-clean-source) |
| Right side weighted to left bones after symmetrizing | [weights-and-bones.md](weights-and-bones.md#renames-orphans-and-symmetry) |
| Garter or thigh band stretches across to the other leg when one leg lifts | [weights-and-bones.md](weights-and-bones.md#renames-orphans-and-symmetry) |
| Chest decorations don't bounce; region follows undriven bones | [weights-and-bones.md](weights-and-bones.md#keeping-vendor-weights-with-a-graft) |
| Flowy parts lost their motion after reweighting | [weights-and-bones.md](weights-and-bones.md#keeping-vendor-weights-with-a-graft) |
| The chest clips through a top only in motion | [weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion) |
| A mesh is missing from the exported FBX | [weights-and-bones.md](weights-and-bones.md#export) |
| Outfit renders invisible in Unity after export | [weights-and-bones.md](weights-and-bones.md#export) |
| "Incomplete JSON response" from Blender MCP | [mcp-and-automation.md](mcp-and-automation.md#blender-mcp) |

### Unity project and import

| Symptom | Read |
|---|---|
| Batch import "did nothing": exit 0 in seconds, no errors, no assets | [acquire-and-import.md](acquire-and-import.md#avatar-packages-that-bundle-a-shader-install) |
| Import bound placeholder materials | [acquire-and-import.md](acquire-and-import.md#unity-import) |
| Two packages of one avatar: import both or one? | [acquire-and-import.md](acquire-and-import.md#inspect-packages-before-importing) |
| Avatar package carries its own `Assets/_PoiyomiShaders` | [acquire-and-import.md](acquire-and-import.md#avatar-packages-that-bundle-a-shader-install) |
| Files inside a VPM package changed after importing an avatar | [acquire-and-import.md](acquire-and-import.md#avatar-packages-that-bundle-a-shader-install) |
| `tar ... --include` fails ("unrecognized option") | [acquire-and-import.md](acquire-and-import.md#inspect-packages-before-importing) |
| Fresh clone fails to compile with `CS0234` or `CS0101` | [unity-project-setup.md](unity-project-setup.md#cloning-projects-safely) |
| Clone's skin looks flat and washed out, base looks fine | [unity-project-setup.md](unity-project-setup.md#cloning-projects-safely) |
| New project doesn't show up in ALCOM or VCC | [unity-project-setup.md](unity-project-setup.md#creator-companion-alcom-and-vrc-get) |
| "Transform not found in HumanDescription" | [unity-project-setup.md](unity-project-setup.md#humanoid-import-traps) |
| Scripted material or bone change reverted after save | [unity-project-setup.md](unity-project-setup.md#prefab-edits-by-script) |
| Skin spikes to the floor, or a limb stretches metres when moving | [unity-project-setup.md](unity-project-setup.md#re-exported-fbx-bone-repair) |
| Garment disappears when you look straight at it | [unity-project-setup.md](unity-project-setup.md#attaching-an-outfit) |
| Triangles doubled with no visible difference | [unity-project-setup.md](unity-project-setup.md#prefab-edits-by-script) |

### Materials and toggles

| Symptom | Read |
|---|---|
| Material edit does nothing, or renders in a way the settings can't explain | [poiyomi-materials.md](poiyomi-materials.md#lock-state) |
| Colours changed after unlocking a purchased avatar | [poiyomi-materials.md](poiyomi-materials.md#lock-state) |
| Unlock pass skips materials whose original shader is missing | [poiyomi-materials.md](poiyomi-materials.md#lock-state) |
| Copied materials render pink in another project | [poiyomi-materials.md](poiyomi-materials.md#lock-state) |
| Enabled a feature by script and nothing changed | [poiyomi-materials.md](poiyomi-materials.md#keyword-gating) |
| Materials turned pink after a Poiyomi upgrade or restart | [poiyomi-materials.md](poiyomi-materials.md#shader-selection-and-upgrades) |
| Sheer outfit flickers, or the skybox shows through the body | [poiyomi-materials.md](poiyomi-materials.md#render-queues-for-sheer-materials) |
| A sheer layer shows or hides depending on which arm is in front | [poiyomi-materials.md](poiyomi-materials.md#render-queues-for-sheer-materials) |
| Face paints over a sleeve or band in front of it | [poiyomi-materials.md](poiyomi-materials.md#render-queues-for-sheer-materials) |
| Face pale or washed out next to the body in worlds with AO or bloom | [poiyomi-materials.md](poiyomi-materials.md#render-queues-for-sheer-materials) |
| Hole in the body under an outfit | [poiyomi-materials.md](poiyomi-materials.md#uv-tile-discard) |
| Face lit differently from the body, visible line at the jaw | [poiyomi-materials.md](poiyomi-materials.md#head-and-body-lighting-parity) |
| Glow colour moves twice as far as the hue slider, or its hue slider does nothing | [poiyomi-materials.md](poiyomi-materials.md#emission) |
| Teeth glow in dark worlds | [poiyomi-materials.md](poiyomi-materials.md#emission) |
| Ported skin renders chrome or metallic | [poiyomi-materials.md](poiyomi-materials.md#porting-materials-between-avatars) |
| Skin turned brown or black after copying another avatar's settings | [poiyomi-materials.md](poiyomi-materials.md#porting-materials-between-avatars) |
| Toggle or slider does nothing in game | [vrcfury-scripting.md](vrcfury-scripting.md#actions) |
| A material looks wrong at rest only on a renderer with several materials | [vrcfury-scripting.md](vrcfury-scripting.md#actions) |
| Several exclusive toggles fight over one material layer | [vrcfury-scripting.md](vrcfury-scripting.md#actions) |
| Editing one scripted toggle changed another | [vrcfury-scripting.md](vrcfury-scripting.md#serializereference-traps) |
| Menu order differs from the hierarchy, or a "Next" page appeared | [vrcfury-scripting.md](vrcfury-scripting.md#menu-mechanics) |
| "Out of parameter space" dialog, or worry about 256 bits | [vrcfury-scripting.md](vrcfury-scripting.md#parameters) |
| New defaults don't show in game; toggles look "on by default" | [vrcfury-scripting.md](vrcfury-scripting.md#saved-parameters-and-defaults) |
| Saved toggle states reset after a menu reorganization | [vrcfury-scripting.md](vrcfury-scripting.md#saved-parameters-and-defaults) |
| OSC presets stopped matching parameters | [vrcfury-scripting.md](vrcfury-scripting.md#parameters) |
| Colorway toggles broke after regenerating materials | [material-variants-and-colorways.md](material-variants-and-colorways.md#guid-stable-material-copies) |
| Hue slider does nothing on white or pale hair | [material-variants-and-colorways.md](material-variants-and-colorways.md#recolour-mechanics) |

### Physics

| Symptom | Read |
|---|---|
| Last bone of a chain doesn't move | [physbones.md](physbones.md#new-chains-need-their-own-physbones) |
| Sleeves follow the arm like rigid "mega arms" | [physbones.md](physbones.md#anti-clip-without-colliders) |
| Skirt, apron or tail goes through the legs when walking or sitting | [physbones.md](physbones.md#binding-body-colliders-to-garment-chains) |
| Garment pops outward or changes shape the moment the avatar loads | [physbones.md](physbones.md#binding-body-colliders-to-garment-chains) |
| Colorway variants walk through their skirt after upload; the main avatar doesn't | [physbones.md](physbones.md#binding-body-colliders-to-garment-chains) |
| Skirt front lifts, floats off the hips, or flips up like a tutu after adding colliders | [physbones.md](physbones.md#colliders) |
| Skirt clips the legs, but a firmer preset made it stiff | [physbones.md](physbones.md#standing-sag) |
| Skirt folds deep into the seat in one pose only | [physbones.md](physbones.md#standing-sag) |
| Collision checks keep climbing with every fix | [physbones.md](physbones.md#collision-checks-a-soft-budget) |
| Long hair cuts through the chest or back when looking up, or won't fall when upside down | [physbones.md](physbones.md#collision-checks-a-soft-budget) |
| Coat or dress panel clips in motion although the static fit is fine | [physbones.md](physbones.md#collision-checks-a-soft-budget) |
| Skirt, bow or tail sinks into the hips or seat while standing still | [physbones.md](physbones.md#standing-sag) |
| Hair and jiggle feel stiff while dancing | [physbones.md](physbones.md#dance-friendly-feel) |
| Chest physics stays compressed after motion | [physbones.md](physbones.md#build-time-physics-plugins) |
| Accessories started clipping after an editor tooling pass | [physbones.md](physbones.md#bone-drift-after-editor-tooling) |
| Same feel values, much less bounce than on another avatar | [physbones.md](physbones.md#carry-tuning-across-projects) |
| Clipping only while moving, and no PhysBone chain moves the garment | [weights-and-bones.md](weights-and-bones.md#harmonizing-garment-weights-for-motion) |
| Clipping only while moving, on a garment a PhysBone chain moves | [physbones.md](physbones.md#colliders) |

### Verification, upload and automation

| Symptom | Read |
|---|---|
| Scripted render or thumbnail is solid cyan | [qa-and-verification.md](qa-and-verification.md#unity-renders) |
| Scripted render shows the old pose or blendshape | [qa-and-verification.md](qa-and-verification.md#unity-renders) |
| Look renders come out identical under every light rig | [qa-and-verification.md](qa-and-verification.md#unity-renders) |
| Fine in Blender, misplaced in Unity | [qa-and-verification.md](qa-and-verification.md#bind-pose-and-export-integrity) |
| SDK panel rank disagrees with the game | [qa-and-verification.md](qa-and-verification.md#measure-the-built-avatar-not-the-editor) |
| VRCFury test copy thrown away in batch; no built copy to measure | [vrcfury-scripting.md](vrcfury-scripting.md#verify-by-building) |
| Build or upload fails inside another package's preprocess callback | [qa-and-verification.md](qa-and-verification.md#measure-the-built-avatar-not-the-editor) |
| Build stops on a physics plugin's "not initialized" or "no bone configured" dialog | [physbones.md](physbones.md#build-time-physics-plugins) |
| Entering play mode takes forever | [qa-and-verification.md](qa-and-verification.md#play-mode-and-moving-tests) |
| A variant uploaded over the main avatar | [upload-and-blueprints.md](upload-and-blueprints.md#blueprint-id-basics) |
| SDK blocks on mipmapped textures without streaming mips | [upload-and-blueprints.md](upload-and-blueprints.md#before-uploading) |
| A publish failed partway through | [upload-and-blueprints.md](upload-and-blueprints.md#before-uploading) |
| The SDK says "you are doing it too quickly. slow down!" | [upload-and-blueprints.md](upload-and-blueprints.md#publishing-in-the-sdk-builder) |
| "Failed to upload file" on a new avatar | [upload-and-blueprints.md](upload-and-blueprints.md#thumbnails) |
| A generated prop mesh fails upload validation | [upload-and-blueprints.md](upload-and-blueprints.md#before-uploading) |
| A build stalls on a dialog | [upload-and-blueprints.md](upload-and-blueprints.md#before-uploading) |
| Recording copy is missing a fix, or its scene has broken references after a rebuild | [upload-and-blueprints.md](upload-and-blueprints.md#recording-copies) |
| Every saved menu value reset after adding a controller | [vrcfury-scripting.md](vrcfury-scripting.md#outfit-toggle-patterns) |
| Can't tell which change you are seeing in game, or how to undo one | [release-and-versioning.md](release-and-versioning.md) |
| A judge or criterion holds a candidate that looks clearly better | [qa-and-verification.md](qa-and-verification.md#judging-candidates) |
| Should the main avatar's textures be capped, or the rank chased? | [performance-basics.md](performance-basics.md#a-main-avatar-is-not-built-for-the-rank) |
| Invisible skin in game after optimizing | [performance-basics.md](performance-basics.md#optimizer-choice) |
| Rank still Very Poor with outfits toggled off | [performance-basics.md](performance-basics.md#what-counts) |
| Unity MCP server listed, or the editor connected, but no tools this session | [mcp-and-automation.md](mcp-and-automation.md#mcp-for-unity) |
| Editor frozen on "Registering packages" | [mcp-and-automation.md](mcp-and-automation.md#mcp-for-unity) |
| Editor looks hung and MCP calls time out silently | [mcp-and-automation.md](mcp-and-automation.md#single-connections-and-modal-dialogs) |
| MCP call times out at 30 s but the work finishes anyway | [mcp-and-automation.md](mcp-and-automation.md#execute_code-conventions) |
| A bridge call changed the wrong project | [mcp-and-automation.md](mcp-and-automation.md#execute_code-conventions) |
| Automation stalls until someone clicks the Unity window | [mcp-and-automation.md](mcp-and-automation.md#driving-a-gui-editor-unattended) |
| A "read-only" batch run changed materials or the scene | [unity-project-setup.md](unity-project-setup.md#batchmode-rules) |
| Batch run started while another editor had the project open | [unity-project-setup.md](unity-project-setup.md#batchmode-rules) |
| Your open `.blend` shows old state after a script ran | [backup-and-safety.md](backup-and-safety.md#blender-files) |
| Can I share this texture, matcap or edit? | [licensing.md](licensing.md) |
| Claude keeps stacking fixes on the same symptom | [working-with-claude.md](working-with-claude.md#one-root-cause-fix-over-stacked-band-aids) |

## The playbooks

| Playbook | Covers |
|---|---|
| [acquire-and-import.md](acquire-and-import.md) | Purchase intake, package inspection, bundled shader installs, Blender and Unity import |
| [blender-fitting.md](blender-fitting.md) | Auto fit versus checkpoint, alignment and re-rest, the vendor-baseline diagnosis, refitting from the vendor file, fit settings, conform and push-out, layered garments, clipping checks, heels and shoes, base mesh checks |
| [weights-and-bones.md](weights-and-bones.md) | Weight transfer, grafts, X-mirror, harmonization, chest rebinds, smallest fix on a clean source, corrective shapes, band and side hygiene, renames, export and re-import |
| [unity-project-setup.md](unity-project-setup.md) | VCC, ALCOM and vrc-get, cloning, batchmode, open-project checks, humanoid, prefab edits, bone repair |
| [vrcfury-scripting.md](vrcfury-scripting.md) | Toggles, actions, exclusive tags, menu build order, parameters, saved defaults, world-locked props |
| [poiyomi-materials.md](poiyomi-materials.md) | Toon shader selection, locking, keywords, binding, queues, discard, decals, lighting parity |
| [material-variants-and-colorways.md](material-variants-and-colorways.md) | Colorway materials, delivery options, derived roots, variant blueprints |
| [physbones.md](physbones.md) | Snapshots, new chains, angle limits, collider binding, flowy skirts with fitted colliders, standing sag, the collision-check budget, hair colliders, dance feel, build-time plugins, bone drift, post-wire checklist |
| [upload-and-blueprints.md](upload-and-blueprints.md) | Blueprint IDs, local build checks, thumbnails, SDK publishing, content tags, the ledger, recording copies, Android pairs |
| [qa-and-verification.md](qa-and-verification.md) | Renders, misleading numbers, strain screens, built-avatar stats and bundle audits, motion tests, judging candidates, in-game checks, pre-upload checklist |
| [release-and-versioning.md](release-and-versioning.md) | Build recipes of steps, one change per version, changelog entries with collider counts, rollback, merging work one version at a time |
| [mcp-and-automation.md](mcp-and-automation.md) | Blender and Unity MCP, the direct bridge client, headless scripts, sentinels, modal dialogs, unattended GUI editors |
| [performance-basics.md](performance-basics.md) | Rank limits, what counts, why a main avatar isn't built for the rank, lighter versions, texture resolution, optimizer choice |
| [backup-and-safety.md](backup-and-safety.md) | Local Git snapshots, checkpoints, recovery and scripts that touch many projects |
| [licensing.md](licensing.md) | Terms per purchase, sharing and reuse, shader assets |
| [working-with-claude.md](working-with-claude.md) | Probing, rendering, taste calls, handoffs, multi-agent reviews, an orchestrator with workers and judges |

## Roadmap topics, not covered yet

See the [roadmap](../roadmap.md) for features planned beyond outfit fitting.

- **AI 3D generation**: prompt to reference image to 3D model, cleanup, rigging and budgets.
- **Kitbashing heads and bodies**: head placement, armature merges, neck seams, body shaping,
  porting outfits between bodies of different topology (same-topology reshapes are covered by
  `tools/blender/fit/conform_body_key.py`).
- **Texture authoring**: skin-tone and makeup masks, tattoos and other UV-space bakes, mesh-derived masks,
  generated matcaps and ramps.
- **Deep optimization**: decimation that preserves shape keys, decimated twin roots, and the
  Quest/Android conversion pipeline.
