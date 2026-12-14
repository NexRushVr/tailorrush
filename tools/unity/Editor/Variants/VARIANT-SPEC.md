# Variants JSON files

Three JSON files drive the Variants tools. They are plain JSON (no comments) and
JsonUtility-compatible: objects, arrays and arrays of objects, never dictionaries.
Before anything runs, each loader reports **unknown keys as warnings** (usually a typo
that would otherwise be ignored silently) and **missing required keys or wrong value
types as errors**.

| File | Default location | Batch flag | Read by |
|---|---|---|---|
| `variants.json` | `Assets/AvatarPipeline/variants.json` | `-variantSpec <path>` | VariantRootBuilder, BlueprintGuard, ColorwayMaterials (Update Spec), audits (role labels) |
| `colorways.json` | `Assets/AvatarPipeline/colorways.json` | `-colorwayConfig <path>` | ColorwayMaterials |
| render lab spec | `Assets/AvatarPipeline/renderlab.json` | `-renderSpec <path>` | MaterialRenderLab |

Paths inside the files and on the command line can be project-relative (`Assets/...`)
or absolute. Examples with placeholder names live in `examples/variants/`.

Tools that write `variants.json` (Capture Blueprint IDs, Colorways
with Update Spec, and a rebuild that records an id it found on an existing root)
rewrite the whole file in JsonUtility formatting. Keys the schema does not know are not
preserved.

---

## variants.json

```json
{
    "main_root": "MyAvatar",
    "variants": [
        { "name": "MyAvatar [Colorway Red]", "material_swaps": [ { "renderer": "*", "slot": -1, "from": "...", "to": "..." } ] },
        { "name": "MyAvatar [Quest]", "drop": [ "ExampleOutfit_Cape" ], "platform_pair_of": "MyAvatar" }
    ]
}
```

### Top level

| Key | Type | Required | Meaning |
|---|---|---|---|
| `main_root` | string | yes | Name of the source-of-truth avatar root. Exactly one GameObject with a VRCAvatarDescriptor must carry this name in the open scene. It is never modified. |
| `variants` | array of variant | no | The derived roots. |

### Variant

| Key | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | required | Name of the derived root GameObject. Unique, different from `main_root`, not ending in ` (building)` and not starting with `VRCF Test Copy`. |
| `source` | string | `""` = `main_root` | Root to copy: `main_root` or another variant. Variants are built after their source in the same run; a cycle is an error. |
| `drop` | string[] | `[]` | Objects removed from the copy (see [Selecting objects](#selecting-objects)). |
| `set_active` | `{path, active}`[] | `[]` | Objects switched on or off. Both keys required. |
| `material_swaps` | `{renderer, slot, from, to}`[] | `[]` | Material slot replacements. `slot` and `to` required. |
| `blendshapes` | `{renderer, shape, weight}`[] | `[]` | Blendshape weights written on the copy. All three keys required. |
| `remove_vrcfury_toggles` | string[] | `[]` | Menu paths of VRCFury Toggles to remove (the Toggle's name, for example `Outfit/Cape`). |
| `blueprint_id` | string | `""` | The VRChat avatar id this root publishes to. Empty until the first publish. Use Capture Blueprint IDs From Scene afterwards. See [Blueprint ids](#blueprint-ids). |
| `platform_pair_of` | string | `""` | For an Android/iOS variant: the PC root (`main_root` or a variant) it shares a blueprint id with. |

### Selecting objects

`drop`, `set_active[].path` and the `renderer` fields accept:

| Form | Example | Matches |
|---|---|---|
| Path | `Armature/Hips/Spine/Tail` | That exact path below the variant root |
| Name | `Tail` | Every object named exactly `Tail`, at any depth |
| Name glob | `*Particles*` | Every object whose name matches (`*` any run of characters, `?` one character) |
| Path glob | `Armature/**/Cape_*` | Every object whose path matches (`*` and `?` stay inside one name, `**` crosses `/`) |
| `*` | `*` | `renderer` only: every renderer (material swaps) or every skinned mesh that has the shape (blendshapes) |

Inactive objects are included, names are case-sensitive, and the variant root itself is
never matched.

### Order of operations

For every variant, on a temporary copy named `<name> (building)`:

1. Copy `source` and clear every blueprint id the copy inherited.
2. `remove_vrcfury_toggles`
3. `drop`
4. `set_active`
5. `material_swaps`, in list order
6. `blendshapes`
7. Checks on the finished copy:
   - references that are now missing (for example a toggle still pointing at a dropped object): warning;
   - references that still point into the source root: remapped to the same path in the copy, or an error when that object no longer exists;
   - a VRCFury toggle driven by a VRChat built-in parameter (for example `MuteSelf`) that has a menu name or icon: warning. VRCFury adds a menu item for such a toggle on copied roots and the SDK then rejects the upload; give the toggle an empty name and no icon on the main root.

Only when no operation reported an **error** does the copy replace the existing variant
root: same parent, sibling position, world position, rotation and active state, and
then the blueprint id is pinned. A variant that did not exist yet is placed
`1.5 m × (its index + 1)` along +X from the main root and left **inactive**. After any
error the copy is deleted and the existing root stays exactly as it was. A variant whose
source failed in the same run is skipped.

**Warnings never stop a rebuild.** A pattern that matches nothing is a warning, because
pieces get renamed and removed on the main root all the time; a missing material asset
is an error.

### Operations in detail

**drop**: all patterns are resolved first, then the outermost matches are destroyed
(children go with their parents). The rebuild refuses (error) when a skinned mesh that
stays would lose a bone or its root bone: vertices weighted to a deleted bone stay at the
bind pose and stretch as soon as the avatar moves. Drop that mesh as well, or drop less.

**set_active**: `active` is written to every match; the log reports how many changed.

**material_swaps**:

| Key | Meaning |
|---|---|
| `renderer` | `*` (default) or a path / name / glob. |
| `slot` | Material slot index, or `-1` for any slot. Required. |
| `from` | A `.mat` asset path (that exact asset), a material name (any material with that name, useful for materials embedded in a model file), or `""` for whatever the slot holds. An empty `from` needs a specific `renderer` and `slot >= 0`. |
| `to` | Material asset path. Required; a missing asset is an error. |

**blendshapes**: `weight` uses the SkinnedMeshRenderer inspector scale (usually 0-100).
With `renderer: "*"` every skinned mesh that has the shape is set. Weights written here
are the rest state of the variant; toggles that animate the same shape still override
them in game.

**remove_vrcfury_toggles**: removes each VRCFury component whose Toggle name equals the
path exactly. The objects and blendshapes the toggle controlled keep whatever state they
have on the copy, so pin that state with `set_active` / `blendshapes`. The host
GameObject is kept. Ignored with a warning when VRCFury is not installed.

### Blueprint ids

Two roots that carry the same blueprint id publish over each other. Every id the tools
pin, restore or capture goes through the same rules:

1. **Resolution on rebuild**, before the scene changes: the id in the spec; otherwise
   the id the existing variant root carries (then written into the spec); otherwise,
   for a variant with `platform_pair_of`, the pair's id (not written into the spec, it
   is derived again on every rebuild); otherwise empty, which means "new avatar".
2. **Never inherited.** The copy's ids are cleared right after copying.
3. **No duplicates.** The id may not appear on any other avatar root in the scene or
   on any other variant in the spec. Leftover editor copies (`VRCF Test Copy ...`,
   `...(Clone)`) count too. The only exception is a platform pair: a mobile variant, its
   PC root, and other mobile variants of the same PC root.
4. **Conflicts stop, they never overwrite.** Spec and scene disagreeing, a pair with two
   different ids, or a malformed id (not `avtr_...`) fails that variant with nothing
   changed.
5. The documentation placeholder `avtr_00000000-0000-0000-0000-000000000000` is always
   treated as empty.
6. **Capture.** After a successful SDK publish, save the scene and run
   *Capture Blueprint IDs From Scene* to record the ID in the spec.

**Platform pairs.** A mobile variant with `platform_pair_of` uploads under its PC
root's id, so VRChat treats both as one cross-platform avatar:

1. Publish the PC root from the SDK Builder with the Windows build target. Save and capture its ID.
2. Rebuild; the mobile variant gets the same id pinned.
3. Switch the build target to Android (File > Build Settings) and upload the mobile
   variant.

Verify the target platform and selected root in the SDK Builder for each publish.

---

## colorways.json

Vendors often ship colorways as extra base-colour textures for one material, which a
material swap cannot use directly. ColorwayMaterials makes one real material per
(material, colorway) and can add a variant per colorway to `variants.json`.

```json
{
    "root": "MyAvatar",
    "root_name_template": "{main_root} [Colorway {colorway}]",
    "families": [
        {
            "material_name_contains": "ExampleOutfit",
            "texture_folder": "Assets/VendorA/ExampleOutfit/Textures",
            "base_color_property": "_MainTex",
            "colorways": [
                { "name": "Red", "texture_name_contains": "ExampleOutfit_Red_BaseColor" }
            ]
        }
    ]
}
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `root` | string | `main_root` of variants.json | Avatar root whose worn materials are recoloured. |
| `root_name_template` | string | `{main_root} [Colorway {colorway}]` | Variant root name per colorway. Must contain `{colorway}`. |
| `families` | array | required | One entry per texture set. |
| `families[].material_name_contains` | string | required | Case-insensitive part of the name of the materials worn by `root` (any renderer, inactive included). |
| `families[].texture_folder` | string | required | Asset folder searched recursively for this family's colorway textures. |
| `families[].base_color_property` | string | `_MainTex` | Texture property replaced in the copy. |
| `families[].colorways[].name` | string | required | Colorway name, used in the variant name and file names. |
| `families[].colorways[].texture_name_contains` | string | required | Case-insensitive part of the texture file name for this colorway. |

What happens for each worn material that matches a family, per colorway:

- **Texture choice.** Exactly one texture in the folder must contain the token. When
  several do, obvious non-colour maps (normal, metallic, roughness, AO, mask, height,
  emission, ...) are ignored; if the choice is still ambiguous that colorway is an error
  that lists the candidates. When **no** texture matches, the material simply keeps its
  original in that colorway (an info line, not an error), because vendors often skip a
  colorway for some pieces.
- **Output.** `Assets/AvatarPipeline/Generated/<variant root name without brackets>/<material>_<colorway>.mat`.
- **Regeneration.** Every run copies the worn material again (shader, properties,
  keywords, tags, render queue) and replaces only the base colour texture. An existing
  file is **updated in place**, so its GUID and everything referencing it survive.
  Do not hand-edit generated materials; edit the worn material and run again.
- **Locked Poiyomi materials are skipped** with a warning: a worn material that is
  locked is not copied, and a generated copy that got locked (for example by an upload
  or a test build) is not refreshed. Unlock first.
- Materials already inside `Assets/AvatarPipeline/Generated/` are never used as sources.

With **Update Spec**, each colorway that produced at least one material becomes a
variant named from the template, with one `material_swaps` entry per material
(`renderer "*"`, `slot -1`, `from` = the worn material's `.mat` path, or its name when
it is embedded in a model file). Existing variants keep everything else (drops, ids,
pairs, other swaps); a swap with the same `from` is updated. The spec is not touched
when there were errors.

---

## Render lab spec

Renders material property variants on an avatar without changing any asset. Output goes
to `Library/AvatarPipeline/renders/<output_name>/` (existing PNGs there are deleted
first) as `<rig>__<variant>__<NN-value>__<shot>.png`, plus `index.json`.

```json
{
    "root": "MyAvatar",
    "output_name": "body-shading",
    "background": { "r": 0.12, "g": 0.12, "b": 0.14, "a": 1 },
    "skip_baseline": false,
    "shots": [ { "name": "face", "target": "Head", "distance": 0.55, "yaw": 0, "pitch": 5, "fov": 30, "width": 900, "height": 900 } ],
    "lighting_rigs": [ { "name": "daylight", "ambient": { "r": 0.45, "g": 0.45, "b": 0.48, "a": 1 }, "lights": [ { "rotation": { "x": 35, "y": 160, "z": 0 }, "color": { "r": 1, "g": 0.97, "b": 0.92, "a": 1 }, "intensity": 1.1 } ] } ],
    "variants": [ { "name": "shadow", "material": "Assets/ExampleBase/Materials/Body.mat", "property": "_ShadowStrength", "values": [0.5, 0.7, 0.9] } ]
}
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `root` | string | required | Avatar root to render. |
| `output_name` | string | spec file name | Output folder name. |
| `background` | colour | dark grey | Camera clear colour (alpha ignored). |
| `skip_baseline` | bool | `false` | When false, every rig and shot is also rendered with the materials untouched (`baseline__original`). |
| `shots` | array | one `full` shot | Camera framings. |
| `shots[].name` | string | required | Used in file names. |
| `shots[].target` | string | `""` | A humanoid bone name (`Head`, `Hips`, `Chest`, ...), a renderer or object path / name / glob, or empty for the whole avatar. |
| `shots[].distance` | number | `0` | Metres from the target. `0` fits the target's bounds (a bone target without bounds uses 0.6 m). |
| `shots[].yaw` | number | `0` | Degrees around the avatar: 0 = in front, 90 = the avatar's right side, 180 = behind. |
| `shots[].pitch` | number | `0` | Degrees above the target; positive looks down. |
| `shots[].fov` | number | `30` | Vertical field of view. |
| `shots[].width`, `height` | number | `900` | Image size in pixels. |
| `lighting_rigs` | array | one neutral rig | Each rig renders every shot and variant again. |
| `lighting_rigs[].name` | string | required | Used in file names. |
| `lighting_rigs[].ambient` | colour | grey | Flat ambient colour. |
| `lighting_rigs[].lights[]` | `{rotation, color, intensity}` | none | Directional lights without shadows. `rotation` is relative to the avatar: `{x: 30, y: 180}` shines on the avatar's front from above. |
| `variants` | array | `[]` | Property variants. |
| `variants[].name` | string | required | Used in file names. |
| `variants[].material` | string | required | Material asset path. Every slot under `root` that uses it is varied. |
| `variants[].property` | string | required | Shader property. It must exist on the material. |
| `variants[].values` | number[] | | One render per float value. |
| `variants[].colors` | colour[] | | One render per colour (`a` defaults to 1). |
| `variants[].textures` | string[] | | One render per texture: a project asset path, or an absolute file path that is loaded from disk without importing (as an sRGB colour texture). |

A colour is `{ "r": 0-1, "g": 0-1, "b": 0-1, "a": 0-1 }`. Each variant needs at least one
entry in `values`, `colors` or `textures`; they may be combined.

How a run behaves:

- Each value is applied to an in-memory copy of the material that temporarily replaces
  it in the root's renderer slots. Slots, active states, ambient settings and the shader
  compilation settings are restored afterwards; material files are never written.
- All other objects in the scene are deactivated during the run and restored afterwards,
  so only the rig's lights reach the avatar.
- Asynchronous shader compilation is switched off for the run, every visible pass is
  compiled synchronously before each capture, a throwaway render warms the shaders, and
  each image is checked for Unity's flat cyan "shader compiling" colour and captured again
  (up to four attempts). Images that still show it are flagged in `index.json` and in a
  warning.
- A locked Poiyomi material only responds to properties that stayed animatable when it
  was locked; the lab warns, unlock it for honest results.
- Needs a graphics device: in batch mode run Unity **without** `-nographics`.
