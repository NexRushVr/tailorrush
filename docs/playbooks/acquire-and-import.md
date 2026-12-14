# Acquire and import

A purchase rarely arrives as one clean archive. Expect loose FBX variants per base,
materials that only exist inside a `.unitypackage`, texture zips with generic names and
a readme written for a different base than yours. This playbook covers getting all of
that into Blender and Unity without breaking anything, and without losing track of what
you are allowed to do with it.

## Before you open anything

**Record the licence terms for each purchase before you modify or upload it.**
Write a short per-purchase note: public or private uploads, commercial use,
redistribution, use as a base for new work, required credits and content tags. Keep it
next to your performance numbers and open items. See [licensing.md](licensing.md).

**Keep purchased files outside any shared repo and outside Unity's `Assets/` until you
mean to import them.**
A pristine copy outside `Assets/` is your rollback source and never gets imported twice by
accident. Nothing purchased is ever committed to this repo.

**Pick the FBX variant rigged for the base closest to yours.**
Clothing vendors ship one FBX per base, with a base token in the filename. The closest
base means less cross-body fitting later. Strip those tokens when deriving a clean outfit
name, and keep the token list per vendor in `~/.avatar-pipeline/vendors/VendorA.json` so it
grows as you meet new bases.

**Match companion downloads by normalized name and byte size.**
Browsers strip `&`, `'` and `,` from saved filenames, and many bundles share names like
`PBR.zip`. Normalize both sides (lowercase, strip those characters, collapse whitespace)
and require an exact byte-size match. Leave true collisions flagged as ambiguous instead of
guessing.

**Prep copies the selected download by default.** Use `prep --move` only when the original
should leave Downloads. For a loose FBX, automatic companion selection requires the full download
name, optionally followed by a material or texture label. Prep lists uncertain matches and copies
only the selected companions. Inspect candidate packages before passing `--companion "<package>"`.
Unity prep skips a package with a bundled shader install until you strip the install and select
the stripped package.

**Prep each package of a combined outfit separately.** Prep selects one FBX per call.
Point `AVATAR_PIPELINE_LIBRARY` at a writable outfit library before running prep.
Keep the two source FBXs for the staged graft and for the paired layer audit.

```powershell
$env:AVATAR_PIPELINE_LIBRARY = "D:/Outfits/Library"
python tools/run.py prep "ExampleTop.zip" --name ExampleTop
python tools/run.py prep "ExampleBottom.zip" --name ExampleBottom
```

**Render an asset before deciding what it is.**
Download and archive names lie. A file named for one garment turned out to be a different
piece more than once. A quick multi-angle render settles it before you wire anything.

## Inspect packages before importing

**Treat a `.unitypackage` as the tar.gz it is, and list it first.**
Each top-level folder is a GUID holding `asset`, `asset.meta` and `pathname`. Pulling only
the `pathname` entries takes seconds even for large packages. The body or outfit mesh is
usually the biggest `.fbx` in the size listing. `python tools/run.py unitypackage_inspect
<package> --json` gives the same path list plus materials, top-level folders and bundled
installs without extracting anything.

```powershell
New-Item -ItemType Directory -Path inspect -Force | Out-Null
& "$env:SystemRoot\System32\tar.exe" -xzf ExampleOutfit.unitypackage -C inspect --include="*/pathname"
& "$env:SystemRoot\System32\tar.exe" -tvzf ExampleOutfit.unitypackage
```

**Call Windows' own `tar.exe` by its full path.**
In PowerShell `tar` resolves to Windows' bsdtar, which has `--include`. Git Bash, and any
shell tool that runs through it, puts GNU tar first on `PATH`, and GNU tar has no `--include`,
so the same command fails there.

**Compare path-to-GUID maps across packages to decide one project or two.**
Same path and same GUID means the same asset exported from the same project, so the
packages coexist. Same path with a different GUID is a real conflict and needs separate
projects. If the scene, FX controller, parameters asset and body FBX all share GUIDs, it is
one avatar exported twice (for example a base and a face-tracking build): import only the
superset, or the loser's duplicate clips linger as orphans. Check the scene paths before
counting shared GUIDs.

**Look inside the package for what the loose files lack.**
The package can hold the only copy of the real materials, some textures and the vendor's
PhysBone setup. An FBX-embedded placeholder material may be assigned while the proper one
sits unused. Textures that seem missing often turn up in nested zips.

**Some outfits ship their FBX only inside the package.**
You can extract it for Blender without opening Unity. Also watch for texture-only
companion zips being mistaken for separate outfits, and companion zips that carry extra
FBX pieces.

**Read Poiyomi Toon version strings in vendor readmes as compatibility ranges.**
A note like "7.3 up to 9.x" means the materials work across that range, not that you need
the oldest version. Check the shader GUIDs or the locked shader version inside the package
and install the matching Poiyomi Toon release through VCC or ALCOM. A separate shader `.unitypackage`
in the download is then redundant; a copy bundled inside the avatar package itself is worse
(next section).

## Avatar packages that bundle a shader install

**Never import a shader install bundled inside an avatar package next to the VPM copy.**
Some avatar packages carry a full shader install under `Assets/_PoiyomiShaders`. The same
GUIDs may already exist in the VPM package, and Unity can overwrite those files at import.
The package inspector reports the folder as
`BUNDLED`. Strip it and import the stripped copy: give the recipe entry `excludePrefixes`
([RECIPE.md](../../tools/importer/RECIPE.md#unitypackages)), or run the tool yourself.

```powershell
python tools/importer/src/strip_unitypackage.py --in "ExampleAvatar.unitypackage" `
    --out "D:\VRChatProjects\ExampleAvatar\VendorPackages\ExampleAvatar (stripped).unitypackage" `
    --exclude-prefix "Assets/_PoiyomiShaders"
```

Write the copy into the project's `VendorPackages\` folder: Unity ignores it outside `Assets\`,
and the project's `.gitignore` excludes `*.unitypackage`, so a paid package never lands in a
commit. The original download stays untouched.

**List the stripped GUIDs the avatar still references before you strip.**
Materials can point at textures inside the bundled folder. `--dry-run` writes nothing and
lists every stripped GUID that a kept material, prefab, scene or `.meta` still references; the
package you install instead must provide each dependency at the same GUID. For a missing
texture, relocate it only if its asset terms permit it, or rebuild with an authorized texture.

**`--relocate` can't beat a GUID the project already owns.**
It keeps an asset and its GUID but imports it at a new path under `Assets/`. When the project
already holds that GUID, Unity maps the incoming asset onto the existing file wherever it lives
and ignores the new path: a relocated default texture landed on the copy inside `Packages/`.
That is harmless when the existing copy is the same file.

**A repacked package whose gzip header carries a file name imports nothing, silently.**
Unity skips the stream: the batch run exits 0 within seconds, logs no compile error and imports
no asset. Python's `tarfile` mode `"w:gz"` writes that header (the `FNAME` flag) whenever it
knows the output file name, so any script that repacks a `.unitypackage` that way produces one.
Unity's own exporter and `strip_unitypackage.py` write the bare 10-byte header: byte 3 of the
file, the flags, is 0. In the import log the tell is no `Start importing Assets/...` line after
`Import package from`; `Import-UnityPackages.ps1` counts those lines per package and warns at
zero (zero also happens when every asset was already in the project unchanged). Observed with
Unity 2022.3.22f1: the first repacked package imported nothing, the same content with a bare
header imported 239 assets.

## Do not import vendor scenes onto a different base

**Fit from the FBX and cherry-pick materials; don't import vendor prefabs or scenes onto
your base.**
Vendor scenes are built for the vendor's base. Importing them onto yours gives broken
material references and duplicate structure. Take the closest-base FBX to Blender and bind
only the materials and textures you need.

**Split outfits that toggle pieces by UV-tile discard into one object per piece.**
Some vendors ship a whole wardrobe as one or two skinned meshes and hide pieces with
Poiyomi UV tile discard on a second UV channel. Classify faces by (material slot,
floor(mean UV1)), copy the object per piece, delete the other faces, drop the discard UV
channel and prune unused groups. Fail loudly on any unmapped bucket. Remove vertex groups
by names collected up front, because index-based removal shifts indices and deletes the
wrong groups. Discarded faces are still skinned, so discard is not cheaper than disabling
an object.

## Blender import

**Import vendor FBXs with leaf bones ignored, automatic bone orientation, no animation
and no custom properties.**
Mixed bone and non-bone hierarchies otherwise crash the importer with a `KeyError` inside
`set_pose_matrix`. If an FBX still fails, try the flag combinations one at a time in an
empty scene, then inside your base `.blend` to rule out name collisions with your
armature.

```python
bpy.ops.import_scene.fbx(filepath=path, ignore_leaf_bones=True,
    automatic_bone_orientation=True, use_anim=False, use_custom_props=False)
```

**Set an active object before the first import after opening or saving a file.**
Right after `open_mainfile` or `save_as` the importer's internal edit-mode switch fails with
"Context missing active object". Set an active mesh or armature and call
`view_layer.update()` first. Some rigs need a `VIEW_3D` context override for the import and
others fail with one, so keep the override as a per-run toggle.

**Apply transforms on the imported meshes straight away.**
The FBX axis conversion lands as an object rotation that breaks every proximity operator
later. Details in [blender-fitting.md](blender-fitting.md#alignment-and-orientation).

## Unity import

**Scaffold purchased avatars from a recipe, not by hand in the Creator Companion.**
`tools/importer/` turns a recipe (packages, `.unitypackage` list, notes) into a project.
The recipe also records what the creator's readme asked for versus what was actually
installed, so the next avatar from the same corner of the ecosystem is a lookup, not a
search.

**Install VPM packages from the Creator Companion cache for repeatable, offline projects.**
VCC keeps every package it ever installed as a complete zip under
`%LOCALAPPDATA%\VRChatCreatorCompanion\Repos\<package-id>\`. Installing means extracting
into `Packages/<package-id>/` and writing `Packages/vpm-manifest.json` with both
`dependencies` and a correct `locked` section, or VCC re-resolves and downloads again. Two
filename schemes coexist (`vrc-get-<id>-<ver>.zip` and the older `<id>-<ver>.zip`). A
package that was never installed once through the GUI or CLI is not in the cache.

**Script online installs with vrc-get.**
`vrc-get install <package-id> [version] -p <project> -y` uses the same repository list as
ALCOM and VCC, so there is no extra setup.

**In batchmode, import packages with the `-importPackage` switch, one Unity run per
package.**
`AssetDatabase.ImportPackage` called from `-executeMethod` only queues the import, and
`-quit` can cut it off. One run per package makes failures attributable. Warm a fresh
project with a bare run first so SDK and shader first-import noise lands in its own log.
Import-only runs exit 0 even with compile errors, so grep the log for `error CS`, and count
the `Start importing Assets/` lines after `Import package from`: zero means nothing arrived
([a repacked package can be skipped silently](#avatar-packages-that-bundle-a-shader-install)).

**From editor scripts, import synchronously or extract the package yourself.**
`AssetDatabase.ImportPackage(path, false)` is asynchronous. A wiring step that runs right
after it binds before the import finishes, and the placeholder names it binds look exactly
like vendor material names. Use the internal synchronous import through reflection, or
extract the package into `Assets/` with its `.meta` files before Unity opens and then call
`AssetDatabase.Refresh`.

**Repoint vendor materials whose shader GUID you don't have.**
Materials that reference a missing shader can import as `InternalErrorShader`. For materials
made for Poiyomi Toon, resolve the original shader and unlock any locked materials first.
Then use the installed Toon shader and run Thry's keyword fix. Check saved textures and
properties after rebinding. Limit the pass to the outfit's own materials. See
[poiyomi-materials.md](poiyomi-materials.md#binding-vendor-materials).

**Unlock purchased avatars' materials before upgrading Poiyomi Toon.**
Thry resolves a locked material's `OriginalShaderGUID` before its shader name. Unlock while
that original shader still resolves. After unlocking, compare every texture slot with the
committed locked material. Thry restores the textures it recorded at lock time, which can
undo a later texture change. See
[poiyomi-materials.md](poiyomi-materials.md#shader-selection-and-upgrades).

**Run a verifier right after import.**
Find the descriptor and SDK components by type name through reflection so the verifier
still compiles when a package is missing, which is exactly when you need the report. The
signal that matters most is `missingScripts > 0`: a dependency was never installed. Also
flag materials on `Hidden/InternalErrorShader` (not null, so nothing else catches them),
empty material slots, missing expression parameters and the FX controller.

**Relink broken prefab links on duplicated vendor variants from an intact sibling.**
A vendor's duplicated scene variant can show a Missing Prefab while its siblings are
fine. Copy the intact instance from another variant or re-instantiate from the package
path.

**Check VRCFury's missing-path warnings after importing a vendor update.**
When a vendor moves a prop under a new parent, existing toggle and hue clips still target
the old path and silently do nothing in game.

**Expect a blocking lighting-fix dialog on the first play-mode entry of a fresh Poiyomi
project.**
The editor looks hung and MCP calls time out with no error until it is dismissed. See
[mcp-and-automation.md](mcp-and-automation.md#single-connections-and-modal-dialogs).
