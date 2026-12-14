---
name: material-variants
description: Material versions and variant avatars in Unity - colorways generated from vendor texture sets, in-avatar material pickers, derived variant roots (colorway or lighter PC builds) rebuilt from one main avatar root with their own blueprint IDs (Quest conversion is on the roadmap), look sheets and material render comparisons. Use when the user wants colour options, "make a red version", "another colorway", "a variant of my avatar", material A/B renders, or when variant roots are out of date after changing the main avatar.
---

# Material versions and variant avatars

Everything here runs inside an open Unity project through Unity MCP (or batch mode for the
rebuild and audits). Read first:
`${CLAUDE_PLUGIN_ROOT}/docs/playbooks/material-variants-and-colorways.md`,
`${CLAUDE_PLUGIN_ROOT}/docs/playbooks/poiyomi-materials.md`,
`${CLAUDE_PLUGIN_ROOT}/tools/unity/Editor/Variants/README.md` (menus, static methods,
MCP safety) and `VARIANT-SPEC.md` beside it (JSON formats).

The editor scripts must be in the project (`Assets/Editor/AvatarPipeline/`). If they
aren't, install them with
`python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" unity_runner --refresh-base` for the profile's
base project, or copy `${CLAUDE_PLUGIN_ROOT}/tools/unity/Editor/` there and let Unity compile.

## Always first

1. **Unlock materials** you will touch (`unlock-mats` skill, or
   `return AvatarPipeline.PoiyomiUnlock.Run();`). Locked Poiyomi materials silently ignore
   edits, and play mode, VRCFury test copies, SDK build checks and uploads re-lock them.
2. **Commit the project** if it's a git repo. Rebuilds replace GameObjects.
3. Ask what the user actually wants, then pick the lightest mechanism:

| Want | Mechanism | Why |
|---|---|---|
| Switch colours in-game on one avatar | Material picker toggles (VRCFury exclusive toggles swapping materials) | One upload; but every colorway's textures stay in the download and memory |
| Several colours as separate avatars | Colorway variant roots | Only the chosen textures ship with each avatar |
| A lighter PC build | Variant root with `drop` / material swaps | Performance rank counts disabled objects and slots; only real absence helps |
| Compare looks before deciding | Material Render Lab or a look sheet | Renders with real materials, nothing saved |
| One local review picture of every colorway | Colorway sheet | Previews VRCFury defaults in Unity |
| Sheer layers flicker or show through each other | Render queue audit and auto ladder | Breaks per-root queue ties by distance to the body; dry run first |
| Another avatar's skin look on this one | Rebuild the look or reuse permitted inputs on your licensed shader install | Check the donor and target asset licences. See [Porting materials](../../docs/playbooks/poiyomi-materials.md#porting-materials-between-avatars) |

## Colorways from vendor texture sets

Vendors often ship colour variants as texture sets, not materials. Make real material
copies with stable GUIDs:

1. Copy `${CLAUDE_PLUGIN_ROOT}/examples/variants/colorways.example.json` to
   `Assets/AvatarPipeline/colorways.json`. Point each family at the material it recolours
   (`material_name_contains`), the texture folder and the colorway texture name tokens.
2. Generate (MCP-safe):
   `return AvatarPipeline.Variants.ColorwayMaterials.Generate(null, true, null);`
   (`updateSpec=true` also adds one variant per colorway to `variants.json`).
3. For a simple in-avatar picker instead, `Tools/Avatar Pipeline/Materials/Generate Colorways`
   creates materials next to the originals; wire them as exclusive VRCFury toggles
   (`vrcfury-scripting.md`: `enableExclusiveTag` must be true, and every action is a fresh
   instance).

## Variant roots

1. Copy `${CLAUDE_PLUGIN_ROOT}/examples/variants/variants.example.json` to
   `Assets/AvatarPipeline/variants.json`; set `main_root`, describe each variant (`drop`,
   `set_active`, `material_swaps`, `blendshapes`, `remove_vrcfury_toggles`,
   `platform_pair_of` for an Android twin of a PC variant).
2. `return AvatarPipeline.Variants.VariantRootBuilder.Validate();` - fix every problem.
3. `return AvatarPipeline.Variants.VariantRootBuilder.RebuildAll();` - read the
   `[AVATAR_PIPELINE] VARIANTS` console lines; a long rebuild can outlast the MCP call and
   still finish, so read the console before retrying (rebuilds are idempotent).
4. Check: `PlacementAudit.Run()`, `BoundsFix.Run(false)`, and for the real post-build rank
   `BuildStats.Measure("<root>", "ndmf")` (the VRCFury mode locks Poiyomi materials).
5. Never hand-edit a variant root; change the main root or the spec, then rebuild.
6. Keep extra roots inactive while working; each active root slows play mode.

**Blueprint IDs:** every root keeps its own. The builder restores a variant's existing ID,
never inherits the main root's, and refuses duplicates. Only a `platform_pair_of` Android
variant shares its PC root's ID. Uploading is the `upload` skill.

## Render queues

Run after every new outfit, after binding or replacing vendor materials, and when the user
reports flicker or one layer showing through another:

1. `return AvatarPipeline.Variants.QueueAudit.Audit();` lists per-root ties, a face or other
   depth writer drawing after see-through cloth, a depth writer above 2500 (missing from world
   AO), alpha blending parked at the geometry queue and plain cutouts saved at 2000. Read the
   WARN lines.
2. `return AvatarPipeline.Variants.QueueAudit.AutoLadder();` is the dry run of the fix (main
   root from `variants.json`, body mesh from the args file or profile; pass them as arguments
   otherwise). It keeps vendor ladders, moves only tied alpha-blended materials outward by +5
   in order of their distance from the body, and carries the queues to every root by slot.
3. Show the plan, commit the project, then `AutoLadder(null, true)` and run the audit again.

What the tool only reports: a depth-writing face above 2500 (move the head to 2450 after the
user agrees), self-overlapping sheer meshes (Poiyomi Early Z fixes them but changes the look:
render both and let the user pick), and one material drawn by several renderers (a queue can't
order it against itself). Rules in `${CLAUDE_PLUGIN_ROOT}/docs/playbooks/poiyomi-materials.md`
("Render queues for sheer materials").

## Judge looks with real renders

- **Material Render Lab** (A/B property ladders without saving materials): copy
  `examples/variants/renderlab.example.json` to `Assets/AvatarPipeline/renderlab.json`, then
  `return AvatarPipeline.Variants.MaterialRenderLab.Run("Assets/AvatarPipeline/renderlab.json");`
  Images land in `Library/AvatarPipeline/renders/`.
- **Look sheet** of the whole avatar under several light rigs:
  `python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" look_sheet --base` (base project) or
  `look_sheet <Outfit>`.
- **Colorway sheet**, the last step of every colorway set: the main root and each variant that
  swaps materials, front and back, previewing VRCFury's toggle defaults in Unity. In an open editor
  `return AvatarPipeline.Variants.ColorwaySheet.Render(null, null, "<base layer to hide>");`
  then `python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" colorway_sheet stitch <dir from the DONE line>`;
  from a closed project `python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" colorway_sheet render <Outfit> --hide "<name>"`.
  Render shoes on when they came with the outfit.

Check the asset terms before opening any purchased file or preview for AI review. If
permission is unclear or restricted, have the user review the local images and give you
only unrestricted reports. Check media terms and required credits before sharing
renders or footage publicly. Keep purchased-asset renders out of the repository.
