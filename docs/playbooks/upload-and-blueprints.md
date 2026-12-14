# Upload and blueprints

Publishing under the wrong blueprint ID replaces that avatar. Use the checks below, then
publish through the VRChat SDK's **Build & Publish** flow. Set test avatars to **Private**.

## Blueprint ID basics

**The SDK uploads to whatever blueprint ID the root's PipelineManager carries.**
A cloned project carries the source avatar's ID and would overwrite it. After cloning, clear
`blueprintId` (and `contentId`) on every PipelineManager under the avatar, adding one if it is
missing, so the first upload creates a new avatar.

**Clear IDs through `SerializedObject`.**
On a prefab instance, a reflection or direct assignment reverts on save. The SDK then saw the old
ID and failed with "Loaded data for an avatar we do not own" followed by a null reference. See
[unity-project-setup.md](unity-project-setup.md#prefab-edits-by-script).

```csharp
var so = new SerializedObject(pipelineManager);
so.FindProperty("blueprintId").stringValue = "";
so.ApplyModifiedPropertiesWithoutUndo();
if (PrefabUtility.IsPartOfPrefabInstance(pipelineManager))
    PrefabUtility.RecordPrefabInstancePropertyModifications(pipelineManager);
```

**Never let two roots share an ID, and check before every build.**
Roots sharing an ID silently publish over each other. The only deliberate exception is a PC
root and its Android root ([material-variants-and-colorways.md](material-variants-and-colorways.md#blueprint-discipline-for-variants-and-android-pairs)).

**Confirm the target when a scene holds several avatar descriptors.**
Know exactly which root the SDK panel has selected before building.

**Preserve IDs across rebuilds.**
If a rebuild clears a root's ID, the next upload creates a brand-new avatar instead of updating.
Restore the last known ID before wiring, and read a derived root's own ID before destroying it.

**Keep live IDs out of helper scripts.**
A script with a hardcoded live ID, copied into clones, is a one-click overwrite.

**Check Content Manager after a failed publish.**
If publishing fails partway through, check the SDK's Content Manager. If a new avatar already
exists, decide whether to update it or delete it there and clear the blueprint ID before retrying.

## Before uploading

**Enable streaming mipmaps on mipmapped textures, including cubemaps and package textures.**
SDK validation can block a build when a mipmapped texture lacks Streaming Mip Maps. Textures
added after a previous publish still need checking. With the project closed, run
`python tools/run.py streaming_mips <project> --apply`. Edits under a gitignored `Packages/`
folder need a force-add if you want them in your
[project snapshot](backup-and-safety.md#local-only-git-for-every-unity-project).

**Resolve SDK import warnings and save the scene.**
Check read/write flags, legacy blendshape normals and texture import settings in the Builder.
Use the SDK's fixes where appropriate. Save the scene and take a project snapshot before
building. SDK and VRCFury builds can lock materials and rewrite shader cache files.

**Check a heavy root with the SDK's Build & Test option.**
Download size and unpacked size are separate SDK limits. Review validation and bundle warnings
before publishing.

**Run the pre-upload checks.**
Zero missing scripts, zero null bone slots on every renderer, zero empty material slots, no
duplicate blueprint IDs, no stale test-copy roots, no duplicate outfit instances, parameters
reported, rank measured on a built copy. The full list is in
[qa-and-verification.md](qa-and-verification.md#pre-upload-checklist).

**Mesh assets a script generates need Read/Write enabled in their `.meta`.**
A prop mesh written as an `.obj` by a build step (a spawnable prop) failed VRChat's upload
validation until its importer had `isReadable: 1` (and legacy blendshape normals on, like the other
models). Set both when the script writes the asset, not by hand afterwards.

**Build from the exact commit you mean to ship.**
Record the commit (or tag) each upload was built from. Rebuilding an older avatar from a later
checkout, or re-running a step that regenerates a mesh from an unfixed source, silently undid
earlier fixes.

**A scripted build that stalls is usually waiting on a modal dialog.**
Third-party build hooks, physics plugins and the SDK can open
dialogs mid-build that freeze scripted and MCP-driven editors without a log line. Find the editor's
open dialog windows, read their text, and fix the cause in the recipe or report it to the user;
don't let a timer click through them
([mcp-and-automation.md](mcp-and-automation.md#single-connections-and-modal-dialogs)).

**Title-less toggles on built-in parameters must stay title-less on every root.**
Otherwise validation fails with "parameter is not defined"
([vrcfury-scripting.md](vrcfury-scripting.md#menu-mechanics)).

## Thumbnails

**Use a 1200 × 900 RGB PNG for the SDK Builder's thumbnail picker.**

**Check captured thumbnails for shader placeholders.**
Warm shaders before capturing and open the image to check that it shows the avatar. Frame it
around the feature that distinguishes the variant, such as a full-body shot for a long skirt.
Select the image in the SDK Builder.

## Publishing in the SDK Builder

1. Confirm the assets' terms allow the intended upload. Use local testing if permission is unclear.
   Open **VRChat SDK > Show Control Panel > Builder** and sign in.
2. Select the intended root and check its blueprint ID. A new test root needs a blank ID.
   An update needs the intended private test avatar's ID.
3. Review validation, the name, description, thumbnail and content tags. Choose **Private**
   for a test avatar, then click **Build & Publish** and handle the agreement in the panel.
4. Wait for the SDK result and verify the avatar in the SDK's Content Manager or in VRChat.
   Confirm the name, visibility, content tags and intended platform. Save the scene.

Publish one avatar at a time. If the SDK reports a rate limit, stop.

## Private uploads and the ledger

Keep test uploads private and follow the asset's [licence](licensing.md#default-posture).
On updates, check that the existing content tags are still set and update the name and
description if they identify a build version.

Once the SDK confirms a publish, save the scene so the assigned blueprint ID persists.
Variant projects can use `AvatarPipeline.Variants.BlueprintGuard.CaptureFromScene()` to save
their current IDs to the spec. For outfit project copies, `python tools/run.py state reconcile`
previews candidate IDs from saved scenes. After checking the target avatar and ID in SDK
Content Manager, record only the verified pair with
`python tools/run.py state reconcile --write --confirm ExampleOutfit "<verified avatar ID>"`.
Keep real blueprint IDs in your local project and ledger.

## Recording copies

**Make a separate recording root with source-resolution textures when it fits the upload limits.**
Duplicate the main root and remove its build-time texture compressor. The copy uses the
textures at their imported sizes. Import at source resolution for the full-size result
([texture setup](performance-basics.md#textures)). Assign a separate blueprint ID, check
bundle size with a local build, and reduce helper maps if needed. Choose **Private** when
publishing a permitted recording avatar.

Refresh the copy at milestones. When a rebuild of the main root invalidates material or
controller references, regenerate the recording root before the next recording build and
verify both IDs. Check permission for public or promotional footage and include any required
credits. Keep purchased-asset renders out of the repository.

## Android pairs

**Finalize the PC build first, then build Android as its own root or clone under the same ID.**
Upload the PC root, switch the build target, and upload the separately built Android root under
the same blueprint ID. VRChat treats them as one cross-platform avatar and the Android upload
doesn't overwrite the PC build. Conversion outputs are copies, so re-run the conversion after any
PC change. The conversion pipeline itself is a roadmap topic.

**SDK preprocess failure dialogs are modal.**
They freeze an MCP-driven editor until dismissed
([mcp-and-automation.md](mcp-and-automation.md#single-connections-and-modal-dialogs)).
