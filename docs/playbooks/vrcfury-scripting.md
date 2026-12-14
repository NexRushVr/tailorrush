# VRCFury scripting

VRCFury is the toggle and wiring layer here. Its model classes are internal and stored as
`[SerializeReference]` objects, so the usual Unity editing paths fail silently: fields
that don't persist, obsolete fields that accept a value and do nothing, and duplicated
actions that share one object. Script it carefully, then verify by building. Field names
below were observed with VRCFury 1.1288 through 1.1430 and read from 1.1414 and 1.1418
source; check them against your installed version.

## Model basics

**The types are internal; reach them through reflection.**
The component is `VF.Model.VRCFury` with a `content` field holding one feature, such as
`VF.Model.Feature.Toggle`. A toggle's `state.actions` list holds `VF.Model.StateAction.*`
objects. A toggle's `name` is its full menu path, with `/` as the folder separator.

**Clone a working component instead of constructing one.**
`ComponentUtility.CopyComponent(existing)` followed by `PasteComponentAsNew(host)` deep-copies
the content and keeps every flag you would otherwise rediscover (slider, saved, default
slider value, transitions). Then retarget the name, property and renderer.

**Fresh instances skip VRCFury's upgrade migrations.**
Objects you create are saved at the latest model version, so set current field names
yourself rather than legacy ones. After wiring, call `VRCFury.MarkDirty` (through reflection)
and `EditorUtility.SetDirty`, then save.

**Make wiring idempotent.**
Re-running an import-and-wire step stacked duplicate outfit objects and toggle holders.
Replace same-named holders before creating new ones.

**Guard every mutating call with `Application.isPlaying`.**
Scene and VRCFury edits made in play mode are discarded, and VRCFury consumes its components
during the build.

## SerializeReference traps

**Never duplicate a `SerializeReference` array element.**
`SerializedProperty.DuplicateCommand()` makes the copy point at the same managed object, so
editing the copy rewrites the template. This silently corrupted toggle actions across a whole
set of cloned projects. Insert a new element and assign a fresh instance; growing
`arraySize` instead creates null references.

```csharp
actions.InsertArrayElementAtIndex(n);
var elem = actions.GetArrayElementAtIndex(n);
// managedReferenceFullTypename is "<assembly> <namespace.type>"
elem.managedReferenceValue = System.Activator.CreateInstance(templateType);
```

Copy the `version` field from the template and set the rest in a second `SerializedObject`
pass. Cloning a whole component with `CopyComponent`/`PasteComponentAsNew` is safe.

**Unpack prefab instances before editing VRCFury content.**
`SerializedObject` edits on a prefab instance persist to the scene as managed-reference
overrides, but the VRCFury build reads the prefab's original values. Unpack completely first,
then edit plain scene data. Unpacking drops existing managed-reference overrides, so re-apply
them afterwards.

**Read the wiring back from a fresh `SerializedObject` after saving.**
Print the stored `objectReferenceValue`, not the variable you meant to store. Several traps
below report success and store nothing.

## Actions

**Material property actions: set `renderer2` to the renderer's GameObject.**
`MaterialPropertyAction.renderer` is obsolete and ignored by the builder, which reads only
`renderer2`, typed `GameObject`. Code like `TrySet("renderer") || TrySet("renderer2")`
succeeds on the obsolete field and animates nothing. Assigning a `SkinnedMeshRenderer` to
`renderer2` through `objectReferenceValue` stores null with no error; six sliders once shipped
driving nothing this way. Pass `smr.gameObject`, one action per renderer.

**When auditing existing actions, count one as resolved if `renderer2` or the legacy
`renderer` resolves.**
Older serialized material property, material swap and blendshape actions carry both fields,
the legacy one often `fileID: 0`, and VRCFury migrates legacy data when it loads it. An audit
that judged `renderer` alone reported about 40 false "no renderer" findings per root. A
blendshape action with `allRenderers` set or no renderer means every mesh. This is about
reading data; new wiring still writes `renderer2` only.

**Material swap actions use `renderer`, `materialIndex` and a `GuidMaterial`.**
`MaterialAction.mat` is a wrapper, not a `Material`. Build it through its implicit conversion
(`op_Implicit(Material)` via reflection); when setting it through `SerializedProperty`, set
both the object reference and the `id` string (`guid|Assets/path.mat`).

**Scale actions lerp from the object's scene scale.**
`ScaleAction` takes an object and a multiplier. Set the scene scale to the minimum you want and
make the multiplier the maximum, so sliding up means bigger.

**Two toggles writing the same property, blendshape or object: the later layer silently wins.**
That includes the losing toggle's OFF values. A direct blend tree can still reset a
shared property to its rest value when a simple toggle has no explicit off clip. Test
on your version: build a test copy with two toggles on one property, turn the earlier one on and
the later one off, and read the property. Either way, audit every (property, renderer) pair
before wiring and fold duplicates into one toggle. Layer order
follows the host GameObjects' hierarchy order, so sibling order is a correctness concern. For
looks that must never be overridden, bake them into textures and swap materials
([material-variants-and-colorways.md](material-variants-and-colorways.md#guid-stable-material-copies)).

**Give each choice its own property; never let several toggles animate one shared selector.**
A look picker built as one material layer whose channel index (or any other selector value)
several toggles animate doesn't work: every toggle that is off still writes its rest value, so
the off states overwrite the active choice. Build one feature layer per choice, each with its own
enable or strength, and give each toggle only its own layer's property.

**Sliders lerp from the material's rest value; the rest value is the slider minimum.**
Renderers that follow one slider need identical rest values. A bidirectional slider forces the
rest to an extreme, so a mesh can look black in the editor while in-game defaults are right.
Verify a slider position as `rest + position * (target - rest)`, not by looking at the scene.
Negative targets work; VRCFury doesn't clamp.

**On a renderer with several materials, a material property action takes its rest value from
the first slot that has the property.**
The action animates the property on every slot of the renderer, but VRCFury samples the resting
value from the first material that carries it. With a locked face material that bakes emission
1.5 in slot 0 and the eye material in slot 2, the eyes glowed at rest and an upload went out that
way. Give the target material a property name of its own: a Poiyomi renamed animated property
(`Animated` tag value 2, [poiyomi-materials.md](poiyomi-materials.md#lock-state)) with the
action pointing at the renamed name, or split the renderer. Pin the rename suffix in the
material's `thry_rename_suffix` tag: LAC copies materials as `<name>_clone` during the build,
before the lock, so a suffix derived from the material name stops matching the animation curves.
Verify on a built copy.

**A toggle's off state is the scene's rest value; ship a feature that shows at rest as a "Hide"
toggle.**
VRCFury's off state always writes what the scene has at rest. For a feature that should be
visible when the avatar loads (a tattoo layer, say), leave it on in the scene and wire a "Hide
..." toggle that turns it off, rather than a default-on toggle, which is saved and restored per
client ([Saved parameters and defaults](#saved-parameters-and-defaults)).

**Animate strength, not keyword-gated feature enables.**
Keywords are baked into the material. See
[poiyomi-materials.md](poiyomi-materials.md#keyword-gating).

## Exclusive tags and pickers

**Set `enableExclusiveTag = true` along with `exclusiveTag`.**
The builder honours the tag only when the flag is on. Scripted pickers built without it let
several variants be on at once, and the last layer wins.

**Build a material picker as one toggle per variant.**
Give every variant the same exclusive tag, make exactly one default-on, and put a material
action on every renderer that uses the slot. Details in
[material-variants-and-colorways.md](material-variants-and-colorways.md#choosing-how-to-deliver-a-look).

## Menu mechanics

**The toggle name is the menu path; rename it to move it.**
Write the full path (`Folder/Sub/Item`): a bare name lands in the root menu, which is how one
batch of scripted toggles ended up at the top level. Reserve MoveMenuItem for entries you don't
control.

**Know VRCFury's menu build order (observed with VRCFury 1.1418).**
FullController menus are merged first. Toggles are added next, in feature order, which is the
hierarchy order of their host GameObjects. MoveMenuItem runs inside a service that is numbered
before every component feature, so moved items land at the front of the destination folder
(after base-menu items), not at the end; it matches names loosely. Then comes a stable sort by
feature order, then ReorderMenuItem, then pagination: a folder with more than 8 controls becomes
7 controls plus a "Next" submenu, recursively (OverrideMenuSettings renames "Next"). A ninth
entry in the root menu pushes the eighth onto a "Next" page.

**Move whole folders, and place a third-party prefab's menu from your own host object.**
A MoveMenuItem that empties a folder by moving its items out leaves the empty folder behind;
moving the folder path itself leaves nothing. Keep a package's VRCFury prefab as an untouched
prefab instance (the build reads the prefab's own values, not instance overrides) and put a
MoveMenuItem (from its folder to, for example, `Settings/<Folder>`) and a ReorderMenuItem on a
host object of your own to keep prefab overrides out of this step.

**Verify menus on a built copy; menus added during the build aren't in the sources.**
Build-time plugins can add their own folders while the avatar builds (seen with a build-time
physics plugin adding a physics folder). Compare built menus, with "Next" pages
joined back together, against a reference root and an explicit list of allowed differences.

**Show one control in two submenus with an action-less duplicate toggle sharing a global
parameter.**

**A toggle with no menu item needs an empty title and no icon.**
`addMenuItem` is not serialized: it resets to true after a save, reload or `Instantiate`. The
builder only skips the menu item when the toggle has neither a title nor an icon. Derived roots
built from a toggle on VRChat's built-in `MuteSelf` gained a menu control, and SDK validation
failed with "parameter is not defined".

**Built-in parameters and contacts give zero-bit effects.**
A title-less toggle bound to the built-in `MuteSelf` global parameter can show a mask while
muted without a synced bit or menu item. A proximity contact receiver that is not local-only
writes a float on every client, also for free.

## Parameters

**Over 256 bits is not a wall; VRCFury compresses.**
For a synthetic example, 140 authored bits can grow to 300 after build and be packed
into the 256-bit synced budget. Report the actual authored and built costs. Compressed
parameters can sync later, so keep time-sensitive toggles natively synced.

**Set the parameter compressor to Compress for unattended builds.**
The "Out of parameter space" dialog appears only in Ask mode. The setting is the per-machine
EditorPref `com.vrcfury.parameterCompressor` (0 Compress, 1 Ask, 2 Fail; also under VRCFury's
settings menu). Ask mode's modal stalls batch and MCP builds. If a build still fails on
parameters, compression genuinely couldn't fit it.

**An empty custom expression parameters asset drops the SDK defaults.**
Assigning one removes the SDK's default emote and face-blend parameters (about 24 bits).

**Match VRCFury parameters by suffix; the `VF<n>_` prefix changes between builds.**
The number is a build counter that shifts when components are added, removed or reordered, so
OSC presets and settings tools break silently. Strip the prefix, treat spaces and underscores
as equal, give generated toggles stable explicit names, and add a post-build check that every
externally referenced parameter still exists.

## Saved parameters and defaults

**Saved parameters ignore new defaults for anyone who already loaded the avatar.**
VRChat caches saved values per client, so a changed default won't show on your own account
after re-upload. Reset saved parameters or check on a separate test avatar you control.

**Use unsaved toggles for mechanisms and anything that must spawn off.**
A saved toggle restores its last state, so a feature left on reads as "on by default". Keep
momentary show features and internal state unsaved, and review every toggle and slider
default after bulk edits.

**Defaults that point at deleted options load the avatar broken.**
After deleting geometry for an option selected by an Int or toggle default, the avatar spawned
bald. Re-point defaults to kept options and zero deleted toggles that defaulted on.

**Renaming a saved toggle resets its saved value for everyone who wears the avatar.**
Toggles without an explicit global parameter use the label to derive the parameter name.
Give toggles stable explicit names before reorganizing a menu. Tell the user which saved
values will reset and which defaults will change.

**VRCFury's in-game default look is its resting state, not the scene.**
At build time VRCFury first applies every toggle's off state (an object that a toggle turns on
rests hidden, one it turns off rests visible), then the on state of every toggle included in
rest: default-on toggles, and sliders unless "inactive at zero" is set with a default of 0, both
flipped by "invert rest logic". Sliders rest at their default position,
`rest + default * (target - rest)` ([Actions](#actions)). That is why edit-mode renders show
pieces the game hides.
The colorway sheet (`AvatarPipeline.Variants.ColorwaySheet`) reproduces this on temporary
copies. (Read from VRCFury 1.1430's ToggleBuilder and RestingStateService.)

## Outfit toggle patterns

**A heels toggle shows the shoes; by default it doesn't lift the avatar.**
A lift moves the first-person view. Use the toggle to show the shoes and set the foot-angle
blendshape on all matching renderers. On a tiptoe base, keep the shape on in both states if
appropriate. Heeled shoes can sit below the floor without a lift. If you choose a lift for
a particular shoe, add a clip that raises the armature by the measured sole height and
update that clip in place on reruns. See the [heel fitting guide](blender-fitting.md#heels).

**A VRCFury FullController on the avatar root renumbers every generated parameter.**
Adding one there shifted every `VF<n>_` name, so every saved menu value reset once after the
upload. Put new controllers on the last child of the root instead, and see
[Parameters](#parameters) for matching by suffix.

**Hide covered body with a material property action on the outfit's toggle.**
Drive the body's discard tile only while the outfit is on, and only when cloth provably covers
it ([poiyomi-materials.md](poiyomi-materials.md#uv-tile-discard)).

**For sheer garments, pull the body in with a toggle-driven shape key instead of pushing the
cloth out.**
Author a body shape key that moves skin inward to a minimum gap near the garment's apex
regions, ship it at 0 and drive it from the garment's toggle.

**Check which toggles hide skin before removing a garment.**
A shoe or sock toggle may also discard a skin tile, leaving holes when the covering piece is
gone. Some "garments" are decal layers on the skin with no geometry to delete.

**Remove a bundled interaction feature across all four systems.**
Delete its GameObjects (outermost match), its FX layers (highest index first), animator
parameters no longer referenced by transitions, blend trees or behaviours, its menu controls
(search submenus) and then unused expression parameters. Match on normalized name prefixes so
similar features survive, and commit first: these edits change shared controller and menu
assets in place.

**Serialize dead toggles to JSON before deleting them.**
Toggles whose every target is missing are dead menu entries. Save each with its root, host
path and menu name first so a wrong deletion can be rebuilt.

## World-locked props

**Use a world drop action inside a normal toggle.**
VRCFury's droppable component is a legacy shim that migrates into a Toggle holding a
`WorldDropAction`. The builder inserts a `Droppable` node with a zero-offset parent constraint
to the original parent, animates `FreezeToWorld`, disables other constraints on the object, and
drives it from a float parameter. As an action it can share a state with object toggles.

**Whatever pose the parent has at drop time is what stays.**
Parent the droppable to an upright, floor-level anchor, or make it grab-and-place with a
posable PhysBone (all motion values 0, posing and grab movement on; mark it animated if the
menu animates grabbing). A held copy and a placed copy can share one mesh as two GameObjects.

**Only the drop parameter syncs, not the position.**
Each remote client freezes wherever its copy of the anchor was when the parameter flipped.
Plant while standing still.

**Check Android builds separately.**
Without VRC Constraints in the SDK, the builder returns early on non-desktop targets. VRCFury
leaves `RebakeOffsetsWhenUnfrozen` at its default; don't change it. Make drop parameters
unsaved so a dropped state doesn't freeze at a stale spot on reload.

## Verify by building

**Build, then walk the generated controller.**
Use a VRCFury editor test copy (or play mode with the other roots hidden). Iterate the built
copy's `baseAnimationLayers`, their clips, and `AnimationUtility.GetCurveBindings` plus
`GetObjectReferenceCurveBindings`, and count bindings per path. VRCFury collapses simple toggles
into one direct blend tree, so look for clips inside it, not a layer per toggle. Parameter
cost: `expressionParameters.CalcTotalCost()`.

**Use the SDK Builder for local build validation.**
For a local metrics preview, `AvatarPipeline.Variants.BuildStats.Measure(root, "auto")`
uses a VRCFury editor test copy when available, then NDMF manual bake, then scene statistics.
Check which source ran before comparing metrics. If a callback fails, diagnose it in the
editor and run the SDK Builder's checks on the intended root.

**Don't rely on console type filters during a VRCFury build.**
VRCFury logs progress entries in a way that makes type filters return everything. Read the log
entries through `UnityEditor.LogEntries` by reflection, or tail `Editor.log`, and grep the text.

**Test copies and play mode lock Poiyomi materials.**
Unlock afterwards with the `unlock-mats` skill before editing any material
([poiyomi-materials.md](poiyomi-materials.md#lock-state)).
