# Import recipe format

One JSON file per purchased avatar. It says which VPM packages the project needs, which
`.unitypackage` files to import (in order), and records what you learned while reading the
creator's instructions, so the next avatar from the same corner of the ecosystem is a lookup
instead of a search.

A complete placeholder example lives at
[`examples/recipes/ExampleAvatar.json`](../../examples/recipes/ExampleAvatar.json).

## Where recipes live

Recipes name purchased products and point at your downloads, so they are **your data, not
repo content**. Keep them in `<home>\recipes\` (`<home>` is `%AVATAR_PIPELINE_HOME%`, or
`%USERPROFILE%\.avatar-pipeline` when that is not set). Then `-Recipe ExampleAvatar` finds
`<home>\recipes\ExampleAvatar.json`. A full path to a recipe anywhere else works too.

Never commit a real recipe to this repository.

## Fields

JSON has no comments, so documentation-only fields are ordinary keys the scripts ignore.

| Field | Required | Used by the scripts | Meaning |
|---|---|---|---|
| `name` | yes | yes | Project folder name, created as `<projects root>\<name>`. Must be a valid Windows folder name. |
| `displayName` | no | log, commit message | Human name for the purchase. Defaults to `name`. |
| `vendor` | no | log | Store or creator name, for your own records. |
| `unityVersion` | no | yes | Editor version to import with. Default: the template's `ProjectVersion.txt` (for an existing project, its own), else `2022.3.22f1`. |
| `packages` | no | yes | Object of VPM package id -> exact version or `"latest"`. Installed offline from the Creator Companion cache. |
| `packageFolders` | no | yes | VPM package ID to an installed folder for a package you are licensed to use and allowed to copy. |
| `unityPackages` | no | yes | Array of `.unitypackage` entries, imported in this order, one Unity run each. A path (absolute, or relative to the downloads folder), or an object that also strips folders out of the package first. |
| `purchased` | no | no | Purchase date. |
| `creatorUpdate` | no | no | The creator's version or changelog line you imported. |
| `packageMapping` | no | no | Creator's wording -> the VPM id it really means. |
| `notes` | no | no | Findings worth keeping: package structure, shaders, bundled systems, license terms. |

### `packages`

```json
"packages": {
  "com.vrchat.base": "3.10.5",
  "com.vrchat.avatars": "3.10.5",
  "com.vrcfury.vrcfury": "latest"
}
```

- `"latest"` picks the newest version **in your local cache**, which is not necessarily the
  newest release online. Pin exact versions for anything the avatar is sensitive to (the shader
  package above all).
- The list replaces the template's own `Packages\vpm-manifest.json`, so it must include
  `com.vrchat.base` and `com.vrchat.avatars`. `-DryRun` warns when the avatar SDK is missing.
- Leave `packages` out entirely to keep the template's manifest; VCC/ALCOM then resolves the
  SDK online the first time the project is opened there.
- Each package must have been installed **once** through the Creator Companion, ALCOM or the
  vrc-get CLI (into any project) so its zip is in
  `%LOCALAPPDATA%\VRChatCreatorCompanion\Repos\<id>\`. `-DryRun` lists what is cached and what
  is not.
- Some paid packages need sign-in or install steps in each project. Follow the vendor's
  installer and licence for the target project.
- Packages installed from a git URL through Unity's Package Manager (for example MCP for Unity)
  are not VPM packages and are never in that cache. Add them after the import.

### `unityPackages`

```json
"unityPackages": [
  "ExampleAvatar FT.unitypackage",
  "D:/Purchases/VendorA/ExampleAvatar Extras.unitypackage"
]
```

A relative entry is resolved against the downloads folder: `-DownloadsDir`, else
`%AVATAR_PIPELINE_DOWNLOADS%`, else `%USERPROFILE%\Downloads`. Forward or back slashes both
work; in JSON a backslash must be written as `\\`.

List only what belongs in one project. Decide that by inspecting the packages first (next
section), not by importing everything the store gave you.

An entry can also be an object, for an avatar package that bundles a shader install (or
anything else the project gets from VPM instead):

```json
"unityPackages": [
  {
    "path": "ExampleAvatar.unitypackage",
    "excludePrefixes": ["Assets/_PoiyomiShaders"],
    "relocate": { "Assets/_PoiyomiShaders/Textures/Example.png": "Assets/ExampleAvatar/Example.png" }
  },
  "ExampleAvatar Extras.unitypackage"
]
```

| Key | Meaning |
|---|---|
| `path` | The `.unitypackage`, as in a plain entry. |
| `excludePrefixes` | Asset path prefixes to leave out: the folder itself and everything under it (`Assets/_PoiyomiShaders` never matches `Assets/_PoiyomiShadersExtra`). |
| `relocate` | `old path -> new path under Assets/` for assets to keep from an excluded folder. The GUID stays the same, so references still resolve; a GUID the project already owns wins over the new path. |

After the scaffold the importer writes the stripped copy to
`<project>\VendorPackages\<name> (stripped).unitypackage` with
`tools/importer/src/strip_unitypackage.py` (needs Python on `PATH`) and imports that instead;
the download is never modified. The run log records what was dropped, and the importer warns
when kept assets still reference a stripped GUID: the package you install must provide each
one at the same GUID. The rules behind this are in
[acquire-and-import.md](../../docs/playbooks/acquire-and-import.md#avatar-packages-that-bundle-a-shader-install).

### `packageFolders`

This example copies the free Poiyomi Toon package from an existing project. Use
`packageFolders` for packages you are licensed to use and whose terms allow copying.

```json
"packageFolders": {
  "com.poiyomi.toon": "D:/VRChatProjects/ExampleBase/Packages/com.poiyomi.toon"
}
```

Use an absolute path with Unity closed on the target. The importer writes the package into
`vpm-manifest.json` and gives the folder priority if the same ID appears in `packages`.

## Before writing a recipe: inspect the packages

A `.unitypackage` is a gzipped tar of `<guid>/asset`, `<guid>/asset.meta` and `<guid>/pathname`.
Windows' own `tar.exe` reads it, and extracting only the `pathname` entries takes seconds even for
a 1 GB package because everything else is skipped. That gives a path -> GUID map:

```powershell
function Get-UnityPackageMap([string]$Package) {
    $out = Join-Path $env:TEMP ('upkg-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $out | Out-Null
    tar.exe -xzf $Package -C $out --include="*/pathname"
    $map = @{}
    foreach ($d in Get-ChildItem $out -Directory) {
        $path = (Get-Content -LiteralPath (Join-Path $d.FullName 'pathname') -TotalCount 1 -Encoding UTF8).Trim()
        $map[$path] = $d.Name
    }
    Remove-Item $out -Recurse -Force
    $map
}

$a = Get-UnityPackageMap "$HOME\Downloads\ExampleAvatar.unitypackage"
$b = Get-UnityPackageMap "$HOME\Downloads\ExampleAvatar FT.unitypackage"
$shared   = @($a.Keys | Where-Object { $b.ContainsKey($_) })
$sameGuid = @($shared | Where-Object { $a[$_] -eq $b[$_] })
$conflict = @($shared | Where-Object { $a[$_] -ne $b[$_] })
"A: {0}  B: {1}  shared paths: {2}  same GUID: {3}  different GUID: {4}" -f $a.Count, $b.Count, $shared.Count, $sameGuid.Count, $conflict.Count
@($a.Keys) + @($b.Keys) | Where-Object { $_ -like '*.unity' } | Sort-Object -Unique   # the scenes decide it
```

Reading the result:

- **Same path, same GUID** across packages: the same asset exported from the same project.
  The packages coexist in one project.
- **Same path, different GUID**: a real conflict. The second import overwrites the first;
  those variants need separate projects (separate recipes).
- **Same path and GUID for the scene, the FX controller, the parameters asset and the body
  FBX**: not two variants at all, but one avatar exported twice (typically a base package and a
  face-tracking package that is a superset of it). Importing both leaves the first package's
  duplicate animation clips behind as orphans. Import only the superset. Check the *scene*
  paths before counting shared GUIDs: real variants usually ship one scene each.

To find the body mesh (the biggest `.fbx`, whatever the creator named it), list sizes with
`tar.exe -tvzf <package>` and match the largest `<guid>/asset` entries against the map.

`tar.exe` here is Windows' own bsdtar, which is what PowerShell finds. Git Bash puts GNU tar
first on `PATH`, and GNU tar has no `--include`; from there call
`/c/Windows/System32/tar.exe`, or use
`python tools/run.py unitypackage_inspect <package> --json`, which also lists top-level folders
and flags bundled shader installs.

Also look inside the vendor's download for things the recipe must account for:

- A shader install bundled inside the avatar package (`unitypackage_inspect` reports
  `BUNDLED Assets/_PoiyomiShaders`). Never import it next to the VPM copy: the GUIDs collide
  and Unity overwrites the package's files. Use an object entry with `excludePrefixes`, and
  run `python tools/importer/src/strip_unitypackage.py --in <package> --exclude-prefix <prefix>
  --dry-run` first to see which stripped GUIDs the avatar still references.

- A bundled shader `.unitypackage` whose name is a version *range* ("7.3.50 up to 9.3.64"): that
  is compatibility, not a version. Find the shader version the shipped materials or locked
  shaders declare and pin that exact version from VPM instead of importing the bundle.
- Systems bundled inside the avatar package (locomotion, dances, props): do not also install a
  VPM copy of the same system.
- The license terms. Record them in `notes` before you modify or upload anything; many avatars
  allow private uploads only and forbid redistribution or reuse as a base.

## Package name cheat sheet

Creator READMEs name packages the way people say them. These are the VPM IDs of common tools.
Record any additional IDs in `packageMapping` so they stay with the purchase. Add-ons from individual creators (limb scaling, physics plugins and the like) come
from their own listings; record their ids in `packageMapping` as you meet them.

| Creator's README says | VPM package id |
|---|---|
| VRChat SDK, VRCSDK3 Avatars | `com.vrchat.base` + `com.vrchat.avatars` |
| VRCFury | `com.vrcfury.vrcfury` |
| Poiyomi Toon (any "X up to Y" range) | `com.poiyomi.toon`, pinned to the version the materials declare |
| Modular Avatar | `nadena.dev.modular-avatar` (needs `nadena.dev.ndmf`) |
| NDMF | `nadena.dev.ndmf` |
| Avatar Optimizer (AAO) | `com.anatawa12.avatar-optimizer` |
| LAC (avatar compressor) | `dev.limitex.avatar-compressor` (needs `nadena.dev.ndmf`) |
| VRCQuestTools | `com.github.kurotu.vrc-quest-tools` |
| Gesture Manager | `vrchat.blackstartx.gesture-manager` |
| Avatar 3.0 Manager | `dev.vrlabs.av3manager` |
| VRCFT face tracking templates | `adjerry91.vrcft.templates` |
| Avatar Performance Tools | `de.thryrallo.vrc.avatar-performance-tools` |

Apart from the VRChat SDK, each of these comes from a community VPM listing that has to be added
to VCC or ALCOM once (in VCC: Settings > Packages > Add Repository) before the package can be
installed, and so cached.

## Checklist for a new recipe

1. Copy `examples/recipes/ExampleAvatar.json` to `<home>\recipes\<Name>.json`.
2. Set `name`, `displayName`, `vendor`, `purchased`.
3. Translate the creator's package list into `packages` (cheat sheet above), and record each
   translation in `packageMapping`.
4. Inspect the `.unitypackage` files and list only the ones that belong together in
   `unityPackages`. Write down why in `notes`. Give any package with a bundled shader install
   an object entry with `excludePrefixes`.
5. Record the license terms in `notes`.
6. Run `Invoke-AvatarImport.ps1 -Recipe <Name> -DryRun` and fix every problem it lists.
