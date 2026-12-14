# Roadmap

| Feature | Status | What you can do today |
|---|---|---|
| Automatic fit | Ships as a tool | Run the [Blender fit](../tools/blender/README.md) to reshape, reweight and export an outfit. Review the fit before wiring it in Unity. |
| Graft fit | Ships as a tool | Use the [staged graft tools](../tools/blender/fit/README.md) to preserve the outfit maker's weights and carry over extra bones on compatible rigs. |
| Fit audit sheets | Ships as a tool | Generate pictures and measurements to spot gaps and skin poking through clothes. See the [fit tools](../tools/blender/fit/README.md). |
| Motion study | Ships as a tool | The [motion study](../tools/blender/motion/README.md) samples standing and leg poses to check sag and clipping. The Unity study is compile-checked only. |
| Material binding | Ships as a tool | [Unity wiring](../tools/unity/README.md) can assign the outfit's materials to the imported model. |
| Create materials from loose textures | Planned | `prep` lists the maps. [Set up free Poiyomi Toon by hand](when-it-fails.md#materials) for the slots flagged by Unity wiring. |
| Colour picker toggles | Ships as a tool | Wire [in-game colour choices](../skills/material-variants/SKILL.md) from configured materials. |
| Heels toggle | Documented recipe | The Unity helper sets the foot shape. The agent wires the toggle to show the shoes and control the shape. No avatar lift by default, so heeled shoes can sit below the floor. See the [outfit skill](../skills/add-outfit/SKILL.md). |
| Recording copy | Documented recipe | Make a [separate avatar root for recording](playbooks/upload-and-blueprints.md#recording-copies) with the texture compressor removed. Source textures and upload limits determine what fits. |
| Private publish | Documented SDK workflow | Run the [pre-upload checks](../skills/upload/SKILL.md), then select **Private** and publish with the VRChat SDK Builder. |
| Quest conversion | Planned | TailorRush supports PC. The SDK guide describes how to [pair a separately prepared Android build](playbooks/upload-and-blueprints.md#android-pairs). |
| AI asset generation | Planned | See [AI asset generation](#ai-asset-generation) below. |

See [results from the author's runs](results.md) for measured development examples and public-tool verification.

## AI asset generation

Prompt -> reference image -> 3D model (a local image-to-3D server such as TRELLIS.2 or
Hunyuan3D-2, Tripo, Rodin) -> cleanup, scaling from bone spans, rigging (cloth, drape, rigid,
new PhysBone chain, body part), decimation to a triangle budget, PBR texture extraction ->
Unity material build and PhysBones. Free/local backends first, paid backends behind an
explicit opt-in. Generated models are imported in their native format: a backend asked for
quad topology returns FBX (glTF has no quads), and converting that to GLB triangulates it.

## Kitbash and body work

Purchased head on a headless body (placement landmarks, armature merge, neck seam
normals and tone), body shaping with shape keys, porting outfits between bodies of
different topology (surface-relative transfer; a same-topology reshape is handled by
`tools/blender/fit/conform_body_key.py`), hair and ear grafts, custom sub-rig grafts,
helper-bone muscle deformation.

## Texture authoring

UV-space position bakes, analytic 3D skin-tone and makeup masks, 3D-projected
tattoo sheets, mesh-derived lip/teeth/eye masks, generated matcaps, ramps and pore
normals.

## Optimization and platform variants

Decimation that preserves shape keys, decimated twin roots with mesh swaps, lighter
"club" roots from drop tables, the Quest/Android conversion pipeline, texture budget
planning per platform, Blender-free FBX penetration scanning.

## Tooling

- Local web control center over the orchestrator (health, runs, ledger).
- Look-baseline applier (bake an exported parameter preset into expression defaults).
- UV-tile cutout region toggles for merged avatars.
- Store download-page parsing for bundle intake.
- A VPM listing so the Unity editor scripts install through ALCOM/VCC.
- Cloud backup of the outfit library.
