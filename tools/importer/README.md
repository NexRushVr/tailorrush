# Purchased-avatar importer

Run a prepared recipe to import a purchased VRChat avatar, write an import report and
attempt a local Git snapshot. Use the Creator Companion template or an existing avatar project.
Check the warnings and confirm the snapshot, if enabled. Use the [backup tool](../backup/README.md)
for versioned bundles stored outside the project.

```
recipe.json
  -> copy the VCC Avatar template to <projects root>\<name>
  -> install VPM packages from the local cache or copy permitted packages from your own installs
  -> register the project with VCC/ALCOM (settings.json, text splice + backup)
  -> local-only git repo + scaffold commit           (tools\backup\Initialize-ProjectGit.ps1)
  -> strip bundled folders out of the packages that ask for it   (src\strip_unitypackage.py)
  -> Unity batch mode: warm-up run, then one -importPackage run per .unitypackage
  -> Unity batch mode: AvatarPipeline.AvatarImportReport.Run -> JSON report
  -> attempt a local Git snapshot of the imported state (unless -NoGit)
  -> one line appended to <home>\imports.jsonl
```

It never uploads anything and never opens the Unity editor window.

The recipe format, how to inspect `.unitypackage` files before importing, and a package-name
cheat sheet are in [RECIPE.md](RECIPE.md).

## Prerequisites

- Windows 10/11 with Windows PowerShell 5.1 (`powershell.exe`, part of Windows).
- Unity Hub with the editor version the VRChat SDK requires (2022.3.22f1 at the time of
  writing). Batch mode uses the license Hub activated; the free Personal license is fine.
- The VRChat Creator Companion (VCC), which ships the Avatar project template. ALCOM works for
  the package cache; see Known limitations for ALCOM-only machines.
- Every VPM package in the recipe installed at least once through VCC, ALCOM or the vrc-get CLI
  (into any project), so its zip sits in the local cache.
- Git for Windows on `PATH`, unless you pass `-NoGit`.
- Python 3.10+ on `PATH` (`python` or `python3`) when a recipe strips a package
  (`excludePrefixes` / `relocate` in RECIPE.md).
- The purchased `.unitypackage` files, downloaded, and the projects root folder, created.

## Where settings come from

| Setting | Resolution order |
|---|---|
| Pipeline home (`<home>`) | env `AVATAR_PIPELINE_HOME`, else `%USERPROFILE%\.avatar-pipeline` |
| Projects root | `-Root`, env `AVATAR_PIPELINE_PROJECTS_ROOT`, the active profile's `unity_projects_root` (`<home>\active_profile` names `<home>\profiles\<Name>.json`), else an error |
| Unity editor | `-UnityExe`, env `AVATAR_PIPELINE_UNITY_EXE`, the Unity Hub install of the wanted version, else an error |
| Wanted editor version | recipe `unityVersion`, the existing project's (with `-Force`), the template's `ProjectVersion.txt`, else `2022.3.22f1` |
| Downloads (relative `.unitypackage` paths) | `-DownloadsDir`, env `AVATAR_PIPELINE_DOWNLOADS`, else `%USERPROFILE%\Downloads` |
| Recipe | `-Recipe` as a path, else `<home>\recipes\<Recipe>.json` |
| Project template | `-TemplatePath`, `%LOCALAPPDATA%\Programs\VRChat Creator Companion\Templates\Avatar`, `%LOCALAPPDATA%\VRChatCreatorCompanion\VRCTemplates\Avatar` |
| Package cache | `%LOCALAPPDATA%\VRChatCreatorCompanion\Repos` |
| Run log | `<home>\imports.jsonl` |

Unity Hub installs are looked up under `Program Files\Unity\Hub\Editor\<version>\Editor\Unity.exe`
and under the custom location set in Hub > Preferences > Installs. The active profile's
`unity_exe` is deliberately not used here: a new project needs the editor version it was made
for, not the one your base avatar uses.

## Commands

In Windows PowerShell, set `$repo` to the path where you cloned TailorRush. Copy the
[example recipe](../../examples/recipes/ExampleAvatar.json) into your recipes folder:

```powershell
$repo = "<path to your TailorRush clone>"
$pipelineHome = $env:AVATAR_PIPELINE_HOME
if (-not $pipelineHome) { $pipelineHome = Join-Path $HOME '.avatar-pipeline' }
$recipes = Join-Path $pipelineHome 'recipes'
$recipe = Join-Path $recipes 'ExampleAvatar.json'
New-Item -ItemType Directory -Force -Path $recipes | Out-Null
if (-not (Test-Path -LiteralPath $recipe)) {
    Copy-Item -LiteralPath "$repo\examples\recipes\ExampleAvatar.json" -Destination $recipe
}
```

Edit `$recipe` with your avatar, package names and paths. Choose an existing parent
folder for the new Unity project, then run the dry run:

```powershell
$projectsRoot = Read-Host 'Full path to an existing projects folder'
powershell -NoProfile -ExecutionPolicy Bypass -File "$repo\tools\importer\src\Invoke-AvatarImport.ps1" `
    -Recipe "$recipe" -Root "$projectsRoot" -DryRun
# After the dry run passes:
powershell -NoProfile -ExecutionPolicy Bypass -File "$repo\tools\importer\src\Invoke-AvatarImport.ps1" `
    -Recipe "$recipe" -Root "$projectsRoot"
```

`-ExecutionPolicy Bypass` is there because Windows blocks unsigned scripts by default.

| Switch | Effect |
|---|---|
| `-DryRun` | Print the plan and every problem, then exit (0 = ready, 1 = problems). |
| `-Root <folder>` | Projects root for this run. |
| `-UnityExe <path>` | Use this `Unity.exe` (a version mismatch is a warning). |
| `-DownloadsDir <folder>` | Base folder for relative `.unitypackage` paths. |
| `-TemplatePath <folder>` | Use this Avatar project template. |
| `-Force` | Reuse an existing project folder. Listed packages are reinstalled; nothing else is deleted. |
| `-SkipImport` | Scaffold only: no `.unitypackage` import. |
| `-SkipWarmup` | Skip the bare first Unity run. |
| `-SkipReport` | Skip the verification pass. |
| `-NoRegister` | Do not edit the VCC/ALCOM `settings.json`. |
| `-NoGit` | No local git repo and no commits. |
| `-TimeoutMinutes <n>` | Limit per Unity run (default 60). |

The building blocks also work on their own from a PowerShell prompt:

```powershell
Push-Location -LiteralPath $repo
powershell -NoProfile -ExecutionPolicy Bypass -Command "& .\tools\importer\src\New-AvatarProject.ps1 -Name ExampleAvatar -Root D:\VRChatProjects -Packages @{ 'com.vrchat.base' = '3.10.5'; 'com.vrchat.avatars' = '3.10.5' }"
Pop-Location
powershell -NoProfile -ExecutionPolicy Bypass -File "$repo\tools\importer\src\Import-UnityPackages.ps1" -ProjectPath D:\VRChatProjects\ExampleAvatar -PackagePaths "$HOME\Downloads\ExampleAvatar FT.unitypackage"
python "$repo\tools\importer\src\strip_unitypackage.py" --in "$HOME\Downloads\ExampleAvatar.unitypackage" --exclude-prefix "Assets/_PoiyomiShaders" --dry-run
```

`strip_unitypackage.py` rewrites a `.unitypackage` without the given folders
(`--exclude-prefix`, repeatable), optionally keeping single assets at a new path under
`Assets/` (`--relocate old=new`, the GUID is kept). `--dry-run` writes nothing and lists the stripped GUIDs that kept
assets still reference; `--json` prints the full report. The input is never modified, the output
is written to a temporary file and renamed only when complete, and its gzip header is the bare
10-byte form Unity reads (see
[acquire-and-import.md](../../docs/playbooks/acquire-and-import.md#avatar-packages-that-bundle-a-shader-install)).
The last line is `[AVATAR_PIPELINE] DONE <json>` or `[AVATAR_PIPELINE] ERROR: <message>`.

## What a run leaves behind

| Where | What |
|---|---|
| `<project>\Logs\import\00-warmup.log`, `01-<package>.log`, ... | One Unity log per run. Import runs exit 0 even with compile errors, so each log is searched for `error CS`, `Fatal Error` and `Unhandled Exception` and the hits are printed. Import logs are also counted for `Start importing Assets/` lines after `Import package from`; zero gets a warning, because Unity skips a package it cannot read without any error. |
| `<project>\VendorPackages\<name> (stripped).unitypackage` | The stripped copy of a package whose recipe entry has `excludePrefixes` or `relocate`. Outside `Assets\`, and ignored by the project's `.gitignore` (`*.unitypackage`). |
| `<project>\Logs\import\99-report.log` | The verification run's log. Success is its `[AVATAR_PIPELINE] DONE` line. |
| `<project>\Logs\import\avatar-import-report.json` | The verification report (below). `Logs\` is never committed. |
| `<project>\Assets\Editor\AvatarPipeline\Importer\AvatarImportReport.cs` | The verifier. Editor-only, never part of an upload, safe to delete. |
| Project git history | `Project scaffold: ...`, then `Import: <displayName>`. |
| `%LOCALAPPDATA%\VRChatCreatorCompanion\settings.json.bak-<project>` | The settings file as it was before registration. |
| `<home>\imports.jsonl` | One JSON object per run: status, recipe, project, editor, packages, stripped packages (source, output, dropped, kept, relocated, still-referenced counts), per-package import minutes, error-line and imported-asset counts, report path, avatar and warning counts, commit. |

The console's last line is `[AVATAR_PIPELINE] DONE <json>` (exit code 0) or
`[AVATAR_PIPELINE] ERROR: <message>` (exit code 1).

### The verification report

For every avatar descriptor in every scene under `Assets/`: triangles, skinned and plain mesh
renderers, material slots and empty slots, materials on Unity's error shader, a shader
histogram, bones, PhysBones, colliders, contacts, constraints, audio sources, particle systems,
lights, missing scripts, expression parameter cost and count, menu, FX controller, lip sync,
eye look, VRCFury components, and whether a blueprint ID came with the package. Then a list of
warnings. SDK and VRCFury types are reached by name through reflection, so the verifier compiles
and reports even when a package is missing, which is exactly when you want a report.

Run it again at any time with Unity closed:

```powershell
& "C:\Program Files\Unity\Hub\Editor\2022.3.22f1\Editor\Unity.exe" -batchmode -nographics -quit `
  -projectPath D:\VRChatProjects\ExampleAvatar -logFile D:\VRChatProjects\ExampleAvatar\Logs\import\report-again.log `
  -executeMethod AvatarPipeline.AvatarImportReport.Run
```

In an open editor (for example through Unity MCP's `execute_code`), `AvatarPipeline.AvatarImportReport.Run();`
works too: it refuses when a loaded scene has unsaved changes, and puts the open scenes back when done.

**Ready to upload** means: a descriptor, zero missing scripts, zero empty material slots, zero
materials on the error shader, no blueprint ID inherited from the package, expression parameters
assigned, an FX controller wired, and the performance numbers known. A parameter cost above 256
bits is not a blocker on its own when VRCFury compresses parameters at build time, but always
report it. Uploads stay manual and private.

## Why the offline package install works

VCC and ALCOM cache VPM packages as UPM zips:

```
%LOCALAPPDATA%\VRChatCreatorCompanion\Repos\<package-id>\vrc-get-<package-id>-<version>.zip
```

Those zips have `package.json` at the archive root, which is exactly what belongs in
`<project>\Packages\<package-id>\`. So installing a package is: extract the zip, then write
`Packages\vpm-manifest.json` with both a `dependencies` section and a correct `locked` section
(without `locked`, VCC re-resolves and re-downloads later). Older caches also hold
`<package-id>-<version>[-vcc].zip`; both names are read, and the newer scheme wins when a
version exists under both. Versions are compared ordinally, so a release ranks above its own
prereleases.

To copy packages you are licensed to use, see the [recipe guide](RECIPE.md#packagefolders).

## Why the batch-mode import looks the way it does

- `-importPackage` on the command line blocks until the import is finished.
  `AssetDatabase.ImportPackage` from `-executeMethod` only queues the work, and `-quit` can cut
  it off, so it is not used.
- One Unity run per package, so a failure points at one package.
- A bare warm-up run first: a fresh project imports the SDK and shader packages on its first
  launch, and mixing that into the first package's log makes both unreadable.
- Never against a project that is open in an editor. An open editor holds
  `Temp\UnityLockfile`; if that file can be opened exclusively, the editor is gone.
- Batch-mode stdout is empty; everything is judged from `-logFile`.
- The first compile after new editor scripts arrive can run without them, so a report run whose
  entry point is "not found" is retried once.
- `Start-Process` quotes nothing, so the command line is assembled and quoted by hand; paths
  with spaces survive.
- Unity skips a package it cannot read without logging an error: the run exits 0 in seconds and
  imports nothing. A repacked package whose gzip header names a file is the known case. Each
  import log is therefore counted for `Start importing Assets/` lines after `Import package
  from`, and zero is warned about (it is also what re-importing unchanged assets looks like).

## VCC and ALCOM registration

VCC and ALCOM list only the projects in the `userProjects` array of
`%LOCALAPPDATA%\VRChatCreatorCompanion\settings.json`; their Refresh button never scans the
disk. The importer inserts the new path into that array **as text** and keeps every other byte,
writes the result atomically, and keeps the previous file as `settings.json.bak-<project>`.
Keep these backups local. They can contain authentication headers for configured VPM repositories.

It never loads and re-saves the file with Windows PowerShell 5.1's `Get-Content` +
`ConvertFrom-Json`/`ConvertTo-Json`. That decodes the BOM-less UTF-8 file as ANSI and writes it
back double-encoded, adding a layer of mojibake to every non-ASCII repository name on every
write, and it
reformats the whole document. If you script this file yourself, use Python's `json` module or
an explicit UTF-8 text edit.

Registration is skipped while VCC or ALCOM is running, because the app can write its in-memory
copy back on exit. Add the project from the app's Projects page instead (Add Existing Project),
or close the app and re-run with `-Force`. Unity Hub keeps its own list; use Hub's
"Add project from disk" if you open projects from Hub.

## How Claude should run it

1. Read the creator's instructions, then write or update `<home>\recipes\<Name>.json` following
   [RECIPE.md](RECIPE.md). Never put a real recipe, vendor name or download path in this repo.
2. Inspect the `.unitypackage` files (RECIPE.md) before deciding what goes in `unityPackages`.
   Import a superset package alone; put conflicting variants in separate projects. When
   `unitypackage_inspect` reports a `BUNDLED` folder, give that entry `excludePrefixes`, and run
   `strip_unitypackage.py --dry-run` to list the stripped GUIDs the avatar still references.
3. Run `-DryRun` and fix the reported problems. Ask the user to install an uncached package
   through VCC or ALCOM.
4. Show the user the plan and get a yes: project path, editor, packages, and that Unity has
   neither this project nor a same-named one open. Ask them to close VCC/ALCOM or use
   `-NoRegister`.
5. Start the import as a **background** command; it runs longer than a shell tool call may
   block. Follow `<project>\Logs\import\*.log` while it runs and wait for the final
   `[AVATAR_PIPELINE] DONE` or `ERROR` line. Do not open the project in Unity or start a second
   batch run against it meanwhile.
6. Read `Logs\import\avatar-import-report.json` and report per avatar: missing scripts, empty
   material slots, error-shader materials, the blueprint-ID warning, triangles, bones,
   PhysBones and parameter bits. Mention any `error CS` lines from the import logs and any
   package that imported zero assets.
7. Never upload, never add a git remote to the project, never copy purchased files into this
   repository, and keep commit messages free of AI attribution.
8. After a failure, the `imports.jsonl` line and the per-run logs say where it stopped. Fix the
   cause and re-run with `-Force`; the project's git history holds the state before each step.

## Known limitations

- Offline install only covers packages already in the local cache (installed once through VCC,
  ALCOM or vrc-get). Packages installed from a git URL through Unity's Package Manager, such as
  MCP for Unity, are never in it; add those after the import.
- `vpmDependencies` are checked and reported, not installed. List every dependency in the
  recipe.
- The recipe's package list replaces the template's `vpm-manifest.json`. With `-Force` it is
  rewritten from the recipe again, so packages added later through VCC/ALCOM drop out of the
  manifest (their folders stay); add them to the recipe or re-add them in the app.
- `"latest"` means the newest version in your cache, not online, and can be a prerelease if
  that is all you have cached.
- The Avatar template comes from the Creator Companion. On an ALCOM-only machine, create an
  empty avatar project in ALCOM at `<projects root>\<name>` with the right editor version,
  close ALCOM, then run with `-Force` (and `-NoRegister`, since ALCOM already lists it). Or pass
  `-TemplatePath` to a template folder you have.
- A Creator Companion data folder in a non-default location is not detected.
- Registration is skipped while VCC or ALCOM is running. The registrar retains timestamped
  settings backups beside `settings.json` with the original access controls. The backup
  can include package source URLs and access credentials. Keep it local and private.
- Constraint and contact counts come from type names, and triangle counts include disabled
  renderers, so read them as upper bounds.
- Re-importing a `.unitypackage` overwrites assets you changed since. The import commit is your
  restore point (`tools\backup\README.md`).
- Windows only.

## Files

| Path | What it is |
|---|---|
| `src\Invoke-AvatarImport.ps1` | Entry point: recipe -> preflight / dry run -> scaffold -> import -> verify -> commit -> log |
| `src\New-AvatarProject.ps1` | Template copy, offline package install, VCC/ALCOM registration, local git |
| `src\Import-UnityPackages.ps1` | Batch-mode `.unitypackage` import, one Unity run per package, imported-asset count per log |
| `src\strip_unitypackage.py` | Rewrites a `.unitypackage` without bundled folders (for example `Assets/_PoiyomiShaders`), with a header Unity reads; tests in `tests/test_strip_unitypackage.py` |
| `src\VpmLocal.ps1` | Package cache lookup and install, folder-copy installs, downloader-zip detection, `vpm-manifest.json`, template lookup, safe `settings.json` registration |
| `src\ImporterCommon.ps1` | Settings resolution (home, profile, root, editor, downloads, Python), JSON helpers, Unity lock and command-line helpers, import-log asset count |
| `..\unity\Editor\Importer\AvatarImportReport.cs` | Batch-mode verifier (namespace `AvatarPipeline`), copied into each project. It lives in the shared Unity editor tree so the pipeline's script install keeps it too |
| `RECIPE.md` | Recipe schema, package inspection, package-name cheat sheet |

Compile-check the verifier against any avatar project with
`powershell -ExecutionPolicy Bypass -File tools\dev\unity-compile-check.ps1 -Project "<project>" -Source tools\unity\Editor\Importer`
(the default `-Source` already includes it).
