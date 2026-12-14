# Unity project setup

Most Unity-side breakage in this pipeline is not VRChat-specific: a clone that silently
lost files, a batch run against a project that was open, a prefab edit that reverted on
save, or a re-exported FBX that scrambled bone bindings. These rules cover project tooling,
cloning, batchmode, humanoid import, scripted prefab edits, attaching an outfit, and the
bone repair after an FBX overwrite. The tools assume Unity 2022.3 (the VRChat editor line).

## Creator Companion, ALCOM and vrc-get

**Check the environment first.**
Run `python tools/run.py doctor` before the first batch run, so a missing editor, profile or
path shows up in seconds rather than halfway through an import.

**Script package installs with vrc-get.**
ALCOM is a GUI over vrc-get and both read the same Creator Companion settings, so
`vrc-get install <package-id> [version] -p <project> -y` works with the repositories you
added in the GUI and no other setup.

**Register new projects in `settings.json`; Refresh does not scan disk.**
VCC, ALCOM and vrc-get list only the paths in `userProjects` inside
Creator Companion and ALCOM share `settings.json`. Close the apps before registration.
The shared registrar preserves the file's UTF-8 encoding and other settings, and creates
a timestamped backup with the original access controls. Keep the backups private because
they can contain repository subscriptions and credentials. Unity Hub has its own project list.

**Delete the template's `package.json` when scaffolding from the VCC Avatar template.**
It claims a project-template identity that Unity tries to parse.

**Launch the exact editor from `ProjectSettings/ProjectVersion.txt`.**
Read `m_EditorVersion` and use that Hub-installed editor for batch runs. Fall back to the
newest 2022.3.x only when there is no exact match. `AVATAR_PIPELINE_UNITY_EXE` or the
profile's `unity_exe` overrides detection.

## Cloning projects safely

**Clone projects and packages you have permission to copy and keep copies local.**
Exclude generated caches and Git metadata by absolute path. Use an empty destination.
Verify its package files before opening it in Unity.

```powershell
robocopy $src $dst /E /XJ /XD "$src\Library" "$src\Temp" "$src\Logs" "$src\obj" "$src\Build" "$src\Builds" "$src\.git"
robocopy "$src\Packages" "$dst\Packages" /E /XO /XJ
```

Use full paths with `/XD` so package source folders named `Library` remain eligible.

**Close Unity on the source project before cloning.**
A running or leftover `Unity.exe` holds `Library/ArtifactDB` and the copy fails partway.

**Don't copy base-only helper scripts into clones that also receive a canonical copy.**
Two copies of one class fail compilation with `CS0101` and block the whole Editor assembly,
so nothing in the pipeline runs. The install location for pipeline scripts is
`Assets/Editor/AvatarPipeline/`; keep other copies out of clones.

**Clone from a base whose asset GUIDs stay identical.**
Later repairs can preserve references when you copy authorized asset files with their
`.meta` files and use the same package versions.

**Check that every texture the base's materials reference exists in the base itself.**
A base can render fine while its materials point at texture files that were never copied into
it (its own Library still resolves them). Every clone made from it loses those maps on import:
normal maps and masks go missing, and shaded surfaces can look flat.
`python tools/run.py material_deps check <project>` lists references that resolve nowhere.
Use `material_deps copy --from <source> <project>` between your own licensed projects for
assets whose terms permit copying. Review the plan before adding `--apply`. Package-owned
references are reported for resolution by installing the package in the target. For a slot
Unity cleared to `fileID: 0`, restore the permitted material from a snapshot or rebind the slot.

**Clear blueprint IDs in every clone immediately.**
A clone keeps the source avatar's ID and would upload over it. See
[upload-and-blueprints.md](upload-and-blueprints.md#blueprint-id-basics).

**Touch a marker file, the main scene and `ProjectVersion.txt` after cloning.**
Copy tools preserve timestamps, so fresh clones sort as old in Unity Hub and ALCOM.

**Include the MCP for Unity package in any base project you clone.**
Each clone can then be driven live. The batchmode fallback takes minutes per operation and
cannot run while the editor has the project open.

## Batchmode rules

**Never run batchmode against a project that is open in the editor, and check right before
launching.**
The editor holds `Temp/UnityLockfile`; a batch run fails or, worse, fights the open session.
Drive the open editor through MCP instead ([mcp-and-automation.md](mcp-and-automation.md)).
A crashed editor can leave a stale lockfile. A held lock and a stale file behave
differently when probed. Also read the
command lines of running `Unity.exe` processes (`Get-CimInstance Win32_Process -Filter
"Name='Unity.exe'"`): that catches an editor that is still starting, including one another
session opened seconds after your previous batch finished, and says which project it holds. Match
the project path with a boundary on both sides, or `...\MyAvatar` also matches
`...\MyAvatarRed`. `unity_runner.unity_has_project_open` does both.

**Batch output goes only to `-logFile`; detect success by sentinel, not exit code.**
In batchmode stdout is empty. Tail the log for the pipeline's own markers,
`[AVATAR_PIPELINE] DONE <json>` and `[AVATAR_PIPELINE] ERROR: <message>`, and read the log
once more after the process exits because the last lines land after your last poll.
Import-only runs exit 0 even with compile errors, so grep for `error CS` too.

**Batch entry points should exit non-zero on failure.**
Wrap the work in try/catch and call `EditorApplication.Exit(1)` on error, `Exit(0)` only on
success, and log the DONE marker. Entries that always exit 0 leave wrappers grepping logs.
The pipeline's entry points are listed in `tools/unity/README.md`, for example
`-executeMethod AvatarPipeline.OutfitPipeline.RunFromArgs`.

**Write job arguments to `Library/`, not `Temp/`.**
Unity may clear `Temp/` when a project opens or recompiles. The pipeline writes
`<project>/Library/AvatarPipeline/outfit_args.json` with flat fields, because `JsonUtility`
cannot parse nested dictionaries.

**Keep sweeps idempotent, and run long batches in the background.**
An import-and-wire run took 4-5 minutes per outfit. Rather than fitting runs under a shell
tool's foreground timeout, start long ones with the tool's background execution and read the
log as it grows ([mcp-and-automation.md](mcp-and-automation.md#driving-a-gui-editor-unattended)).
Piping batch output through `tee | tail` hid progress entirely; grep the log instead. Separate
batch runs on different closed projects can run side by side (three at once took about 110 s per
project); uploads cannot.

**A "read-only" batch run still writes at shutdown: clear dirty flags before exiting.**
Unity runs `SaveAssets` when it exits, and an inventory-only batch run wrote pending shader
fix-ups into nine materials. Before `EditorApplication.Exit`, clear every pending write
(`EditorUtility.ClearDirty` on each object in `Resources.FindObjectsOfTypeAll<UnityEngine.Object>()`
that `EditorUtility.IsDirty` reports), then compare `git status` with what it was before the run
and restore every tracked file that was clean before it started. Batch sessions also flip flags in
`ProjectSettings/ProjectSettings.asset`, and a first material lock in a never-uploaded clone left
untracked `Assets/_LockedShaderCache` entries; delete those too. After a run that was meant to
change something, review the diff for the same churn before committing.

**Expect scene-file churn you didn't make, and compare scenes by component counts.**
A scene saved in batchmode gets RenderSettings `m_IndirectSpecularColor` zeroed; restore that line.
A scene saved from the GUI reorders YAML blocks, so a diff shows hundreds of "deleted" lines that
are only moves; compare per-root component counts instead of line counts. The VRChat SDK re-adds
a "VRC Mobile" quality level to `ProjectSettings/QualitySettings.asset` on every GUI editor start.

**Run the headless compile check twice before chasing phantom errors.**
The first compile after adding new `.cs` files can log `CS0103`/`CS0234` from the pre-import
pass. Check for the second compile in the log.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/unity-compile-check.ps1 -Project "<avatar project>"
```

**Steps that render need an invocation without `-nographics`.**
Thumbnails and look sheets need graphics; run them as a separate invocation rather than
inside the `-nographics` wiring pass.

**Windows consoles crash on non-ASCII log output.**
Default cp1252 consoles raise `UnicodeEncodeError` on symbols common in Unity logs and kill
the log stream mid-run. Print with an ASCII-replace fallback and keep help text ASCII.

**Windows PowerShell 5.1 traps in batch wrappers.**
`Tee-Object -Append` writes UTF-16, so mixed logs become unsearchable (use
`Out-File -Append -Encoding utf8`). `Start-Process -ArgumentList` joins arrays without
quoting, so paths with spaces reach Unity split. `Start-Process` on `Unity.exe` returns
immediately because Unity is a GUI-subsystem program; wait for the log marker.

## Humanoid import traps

**"Transform not found in HumanDescription": fix names and regenerate, not bone by bone.**
Common causes are a stray space before the side suffix, skipped chain numbering, and an
empty `human: []` in the `.fbx.meta`, which counts as specified so auto-generation never
runs. Normalize names in Blender, then regenerate the mapping or copy a known-good `.meta`
with the same GUID from a working version of the base.

**Regenerate the humanoid mapping after adding or reparenting a humanoid bone.**
The old `.meta` keeps stale transform paths and limbs bind wrongly (moving one arm moved the
whole avatar). Move the `.meta` aside, re-import, Configure, and reassign the Avatar asset.

**Before debugging "not in T-pose", confirm the FBX is newer than the `.blend`.**
Then diff bones' connect flags (an accidental connect moves a bone head), look for
near-180-degree rolls on the legs and check for unapplied object rotations. A bone-by-bone
dump diffed against a known-good export isolates it quickly.

**Muscle-preview distortion in Configure Avatar is not a bug.**
The test poses are extremes. Judge the rig at rest or idle; "fixing" preview-only distortion
degrades the real pose.

**Import mesh-donor FBXs with rig Generic and materials None.**
When an FBX is imported only to swap renderer meshes, a project postprocessor may default
the rig to None and import zero skinned meshes.

**Never ship filename-pattern AssetPostprocessors in a shared script drop.**
A hook matching `*_mask.png` also caught Poiyomi's own RGBA mask and reimported it as a
single-channel texture in every project the scripts were copied into. Limit postprocessors
to a dedicated folder or label, and review `.meta` diffs after installing editor scripts.

## Prefab edits by script

**Write prefab-instance fields through `SerializedObject`, then read them back.**
Assigning `smr.bones`, `renderer.sharedMaterials` or a PipelineManager's `blueprintId`
directly changes only the live value; Unity restores the prefab value on save or reload.
That shows up as T-posed meshes, material overrides saved as null, or a blueprint ID that
comes back.

```csharp
var so = new SerializedObject(renderer);
var mats = so.FindProperty("m_Materials");
mats.GetArrayElementAtIndex(0).objectReferenceValue = mat;
so.ApplyModifiedPropertiesWithoutUndo();
if (PrefabUtility.IsPartOfPrefabInstance(renderer))
    PrefabUtility.RecordPrefabInstancePropertyModifications(renderer);
```

**Unpack a prefab instance before re-parenting its children or editing VRCFury content.**
Unity silently refuses to move a child out of a prefab instance; one wiring script created a
new empty group on every run instead. VRCFury content has its own trap
([vrcfury-scripting.md](vrcfury-scripting.md#serializereference-traps)).

**Search prefab blendshape overrides before debugging shaders or UVs.**
A leftover override setting a fit-under-clothing blendshape to 100 made a mesh look
collapsed. Materials were a red herring because prefabs bind them by GUID.

**Mine the live scene and prefab YAML when porting a setup; notes drift.**
Split the file on `--- !u!`, use class IDs (1 GameObject, 4 Transform, 114 MonoBehaviour,
137 SkinnedMeshRenderer) and resolve GUIDs through a project-wide `.meta` scan. Toggle
configs, PhysBone values and per-renderer materials read out cleanly.

**YAML can't expand an FBX prefab instance; dump it from Unity instead.**
Objects inside an FBX prefab instance are stored only as overrides under hashed file IDs. The
Mesh ID can be reproduced (`AssetImporter.MakeLocalFileIDWithHash(43, name, 0)`, internal), but
about a thousand candidate identifier strings failed to reproduce the GameObject and renderer
IDs. Calling the internal `AssetImporter.LocalFileIDToClassID` by reflection crashed the editor,
and heavy reflection loops over the hash dropped the MCP bridge. A batch script that opens the
scene and writes the resolved hierarchy to JSON, never saving, takes about 40 s per closed
project.

**Re-running an attach must replace, not add.**
Scripts that instantiate an outfit should first destroy same-named earlier instances and
dedupe toggle holders. Match by outermost prefab root, walk the whole scene, and save
immediately. Stacked hidden copies inflated one bundle to about ten times its size and broke
the upload.

**Detect outfits instantiated twice.**
A double merge can place identical meshes both inside a container and directly under the
avatar root, doubling triangles with no visual tell and duplicating bone chains. Keep the set
the toggles reference. A duplicate bone is dead only if its whole subtree has zero weight on
every renderer and no PhysBone; when scanning references, skip `Transform` (hierarchy links)
and `SkinnedMeshRenderer` (its slots null out harmlessly).

**Weightless props import as MeshRenderers.**
Material binders and toggle wiring must handle `Renderer`, not only `SkinnedMeshRenderer`.

**Delete stale VRCFury test-copy roots before enumerating avatars.**
A crashed test build leaves a full extra avatar at the origin that confuses root scans and
can end up saved.

## Attaching an outfit

**Graft new bones, rebind by name, then strip the outfit's armature.**
Put the outfit under the avatar at identity. Move bone subtrees that exist only in the
outfit onto the avatar's matching parents (unpack first). Rebind each renderer slot by bone
name against the whole avatar, excluding the outfit subtree, because physics bones often
live outside the armature. Save the bone names before deleting anything, then delete the
outfit's nested armature. Strip first and `bones[]` points at destroyed objects with the
names gone.

**Graft bones the avatar lacks on the Unity side.**
Rebinding to the avatar and stripping the FBX armature destroys bones the avatar doesn't
have. Weightless tip bones can live as scene objects so they survive re-imports.

**Fix stale renderer bounds.**
A SkinnedMeshRenderer is culled by `localBounds` relative to its root bone. Vendor imports
often carry bounds from the vendor's scene, metres away, so a piece renders on the body and
vanishes when looked at directly. Bake the mesh in rest pose, measure extents in root-bone
space and write `localBounds`. Audit by comparing each bounds centre to the hips.

**Static meshes authored in avatar space must cancel their parent bone's transform.**
A static mesh exported in rest-pose avatar space and parented under a bone needs the avatar
root's world position and rotation plus scale compensation for the bone's lossy scale. A
plain local offset put one lying on the floor behind the avatar.

**Give every renderer the same probe anchor.**
See [poiyomi-materials.md](poiyomi-materials.md#head-and-body-lighting-parity).

## Re-exported FBX bone repair

**After an FBX overwrite that changes the bone set, run the bone repair before anything else.**
When scene avatars are connected prefab instances, Unity destroys and recreates changed bones.
Two corruptions share one symptom (skin spiking toward the origin): null slots in
`SkinnedMeshRenderer.bones`, and a stale slot order where `bones[i]` no longer matches the
rebaked bindposes[i]. Displaced bind poses can cause skin spikes with zero null entries. Use the
FBX renderer's bones array order as the authority. Rebind each slot to the scene bone of that
name, accepting it only when its world pose matches
`smr.localToWorldMatrix * bindposes[i].inverse` within about 5 mm and 2 degrees, judged on
weighted bones only. Recreate missing bones from the FBX, parents first, and save only at
zero nulls and zero deviants. The tool's batch entry is
`-executeMethod AvatarPipeline.BoneRepairTool.RunHeadless`; its menu lives under
`Tools/Avatar Pipeline/` (see `tools/unity/README.md`).

**Null bones are invisible at rest; check in motion.**
Vertices on a null bone sit exactly at bind pose, so edit-mode checks and static renders pass,
then stretch metres when the avatar moves. Base meshes can carry scene-serialized bone
overrides that break while freshly wired outfit meshes stay clean. After every FBX swap, scan
all renderers for null entries and verify with a moving bake
([qa-and-verification.md](qa-and-verification.md#play-mode-and-moving-tests)).

**Swap a base FBX by overwriting the file and keeping its `.meta`.**
References follow the GUID in the `.meta`. Skip projects that are open or have uncommitted
changes, dry-run by default, and diff mesh and bone names so vanished items are flagged.

**PhysBone and collider tuning survives a re-export.**
Those components sit on bones that persist, so after an export you repair bindings, not
tuning.

**Check scene blendshape weights after every mesh swap.**
Two observations to reconcile. One: after a re-export that reordered shape keys, scene
weights landed on the wrong keys, which matches Unity storing renderer weights as an
index-ordered array. Two: after a re-export with the same key order, a stale weight "survived
by name" and pushed the body through a new fit. Both fit index storage, since an unchanged
order looks name-stable. Quick test: before the swap, dump every
`sharedMesh.GetBlendShapeName(i)` with `GetBlendShapeWeight(i)`; after it, dump again and
compare by name. Either way, append new keys at the end, zero a new key's weight explicitly,
and save sculpt weights by name so you can reapply them.

## Using an avatar in another project

**Set up a lighting test in a local project.**
Use your own synthetic geometry or assets explicitly cleared for transfer into the test
project. Bring in only the permitted meshes and textures, install the shader independently,
and rebuild editable materials in that project. Keep the lighting test and all its
dependencies out of any world build intended for upload. Check the world build's
dependency report because the SDK can include assets referenced by `EditorOnly` objects.
