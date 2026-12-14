---
name: import-avatar
description: Run a prepared recipe to import a purchased VRChat avatar into Unity, generate an import report and attempt a local Git snapshot. Use for a full avatar from .unitypackage files and the creator's setup instructions. For single outfits, use add-outfit.
---

# Import a purchased avatar

Everything runs from `${CLAUDE_PLUGIN_ROOT}/tools/importer/`. Read its `README.md` and
`RECIPE.md` before the first run on a machine; the rules behind the steps are in
`${CLAUDE_PLUGIN_ROOT}/docs/playbooks/acquire-and-import.md` and
`${CLAUDE_PLUGIN_ROOT}/docs/playbooks/licensing.md`.

The importer uses a VCC template or an already prepared project and packages available
locally. Review the import report and confirm that the Git snapshot succeeded, if enabled.
Use the [backup tool](../../tools/backup/README.md) for versioned bundles outside the project.

## 1. Gather the purchase

1. Find the downloaded `.unitypackage` files (usually in Downloads) and the creator's
   readme or store page instructions. Note the **license terms** (private uploads only?
   edits allowed? redistribution?) in the recipe `notes` so they travel with the project.
2. Inspect each package before importing; it's cheap and catches the common traps
   (materials only inside a package, a scene that would overwrite yours, packages that
   need a specific shader or SDK version):
   ```powershell
   python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" unitypackage_inspect "<path>.unitypackage" --json
   ```
   **A `bundled` entry (for example `Assets/_PoiyomiShaders`) is a shader install inside the
   avatar package. Never import it next to the VPM copy:** the GUIDs collide and Unity
   overwrites the package's own files. Give that `unityPackages` entry `excludePrefixes` in
   the recipe (RECIPE.md), and first list which stripped GUIDs the avatar still references:
   ```powershell
   python "${CLAUDE_PLUGIN_ROOT}/tools/importer/src/strip_unitypackage.py" --in "<path>.unitypackage" --exclude-prefix "Assets/_PoiyomiShaders" --dry-run
   ```
   Every GUID it lists must exist at the same GUID in the package you install (or be kept
   with a `relocate` entry). Tell the user what was stripped and why.
3. Work out the import order and required VPM packages from the creator's instructions
   (base package first, then add-ons such as face tracking, then optional extras).
   `RECIPE.md` has a package-name cheat sheet.

## 2. Write the recipe

Copy `${CLAUDE_PLUGIN_ROOT}/examples/recipes/ExampleAvatar.json` to
`~/.avatar-pipeline/recipes/<Name>.json` (or `$env:AVATAR_PIPELINE_HOME/recipes/`) and
fill it in. Keep purchased file names out of any repository; the recipe lives in the
user's home folder.

## 3. Preflight, then import

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "${CLAUDE_PLUGIN_ROOT}/tools/importer/src/Invoke-AvatarImport.ps1" -Recipe <Name> -DryRun
```

The dry run resolves the projects root (from `-Root`, `AVATAR_PIPELINE_PROJECTS_ROOT`, or
the active profile), the Unity editor for the wanted version, every package path and every
cached VPM package, and writes nothing. Fix every problem it lists. Common ones:

- **Package not in cache** - install it once through VCC/ALCOM (any project), then rerun.
- **Python not found** - only needed when an entry strips a package; install Python 3.10+.
- **Unity version missing** - install it through Unity Hub.
- **VCC or ALCOM is running** - registration is skipped; close the app or pass `-NoRegister`
  and register the project in the app afterwards.

Then the real run (background it):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "${CLAUDE_PLUGIN_ROOT}/tools/importer/src/Invoke-AvatarImport.ps1" -Recipe <Name>
```

The last line is `[AVATAR_PIPELINE] DONE <json>` or `[AVATAR_PIPELINE] ERROR: <message>`.
A warning that a package imported zero assets means Unity skipped it (or everything was already
there): check the run's `Logs/import/0N-*.log` before trusting the report.

## 4. Read the report

The verification pass writes `<project>/Logs/import/avatar-import-report.json`: one entry
per avatar root (`triangles`, `materialSlots`, `missingMaterials`, `missingScripts`,
`brokenShaders` and the shader list, `bones`, `physBones`, `contacts`, `constraints`,
expression parameter count and cost, `hasBlueprintId`, VRCFury components) plus a
`warnings` list. Summarize it for the user and flag anything that needs a decision:

- **A blueprint ID already set** on a purchased prefab belongs to the creator's upload.
  Clear it before the user's first upload (see the `upload` skill).
- **Missing shaders** usually mean a required shader package or version is missing.
  Check the creator's requirements and install the matching Poiyomi Toon version when
  applicable. Unlock materials before editing (`unlock-mats`).
- **Several avatar roots** (variants shipped side by side) - ask which one they want as
  their main avatar.

## 5. Hand off

- Offer to create a profile for this avatar if they'll fit outfits to it (`setup`, step 3).
  They'll need a Blender base (`.blend` or the creator's FBX opened in Blender).
- Remind them the project is a local-only git repo; `Backup-AvatarProjects.ps1` keeps
  snapshots (see `${CLAUDE_PLUGIN_ROOT}/tools/backup/README.md`).
- Don't upload from here. Uploading is its own step with its own checks (`upload`).
