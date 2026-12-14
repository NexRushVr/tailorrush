# Architecture and naming contract

This is the source of truth for how the pieces of this repo fit together. Python,
Blender scripts, Unity C# and the Claude skills all depend on the names below.
Change a contract name in one place and you must change it everywhere, in the
same commit.

## What the repo is

One git repo that is three things at once:

1. **A Claude Code plugin marketplace** with a single plugin, `tailorrush`
   (`.claude-plugin/marketplace.json` + `.claude-plugin/plugin.json` at the repo
   root, plugin `source: "./"`). Installing it gives Claude the skills in
   `skills/`.
2. **A toolkit** the skills drive: a Python orchestrator, headless Blender
   scripts, Unity editor scripts, a PowerShell avatar importer, and small dev
   tools. All of it lives inside the plugin directory so an installed plugin can
   use the plugin path that Claude Code substitutes when it loads a skill.
3. **A playbook**: the docs in `docs/` explain the workflow and checks for different avatar bases.

## Layout

```
.claude-plugin/        marketplace.json, plugin.json
skills/<name>/SKILL.md Claude skills (plus references/ where needed)
tools/
  orchestrator/        Python package: profiles, config, prep, Blender/Unity runners, ledger, doctor
  blender/             headless Blender scripts (bpy); fit/ holds the graft/pushout/audit tools
  unity/Editor/        Unity editor scripts, copied into projects at Assets/Editor/AvatarPipeline/
    Core/              outfit pipeline, wiring, materials, physbones, QA
    UI/                optimizer/budget/colorway/preview windows
    Variants/          derived avatar roots, colorway roots, audits
    Importer/          post-import verification report used by tools/importer
  importer/            PowerShell (+ one Python helper): purchased avatar -> Unity project
                       (recipes, offline VPM, package stripping)
  backup/              local-only git snapshots of Unity projects
  mcp/                 stdio bridge for Blender's official MCP extension; direct client
                       for the MCP for Unity editor bridge
  dev/                 compile check, name scan, Blender smoke test
tests/                 Python unittest suite (hermetic)
examples/              example profile, config, recipes, variant specs (placeholders only)
docs/                  playbooks and guides
```

## Cross-language contract

| Thing | Name |
|---|---|
| User data home | `~/.avatar-pipeline/` (override with env `AVATAR_PIPELINE_HOME`; tests always set it to a temp dir) |
| Profiles | `<home>/profiles/<Name>.json`, active one named in `<home>/active_profile` |
| Global tuning | `<home>/config.json` (seeded from code defaults, versioned migrations) |
| Vendor rules | `<home>/vendors/*.json` (user-supplied; repo ships only placeholder examples) |
| Upload ledger | `<home>/uploads.jsonl` |
| Avatar import recipes and run log | `<home>/recipes/<Name>.json` (bare `-Recipe <Name>` lookups), `<home>/imports.jsonl` |
| PhysBone snapshots | `<home>/physbone_snapshots/<profile>/<avatar>.json` |
| Name-scan term list | `<home>/name_scan_terms.txt` (your personal terms for `tools/dev/name_scan.py` and the pre-commit guard; local only, never committed; env `AVATAR_PIPELINE_NAME_SCAN_TERMS=<path>` points at another file) |
| Env vars | `AVATAR_PIPELINE_HOME`, `AVATAR_PIPELINE_BLENDER_EXE`, `AVATAR_PIPELINE_UNITY_EXE`, `AVATAR_PIPELINE_DOWNLOADS`, `AVATAR_PIPELINE_LIBRARY`, `AVATAR_PIPELINE_PROJECTS_ROOT`, `AVATAR_PIPELINE_NAME_SCAN_TERMS` |
| Python entry point | `python tools/run.py <module> [args]` runs `orchestrator.<module>` with `tools/` on `sys.path`. Plugin skills use the absolute path to the same entry point. |
| Blender script names flags | `--body-mesh`, `--armature`, `--face-mesh` (after Blender's `--` separator) |
| Console sentinel | `[AVATAR_PIPELINE] DONE <json>` and `[AVATAR_PIPELINE] ERROR: <message>`; other tagged lines use the same prefix |
| C# namespaces | `AvatarPipeline` (Core), `AvatarPipeline.UI`, `AvatarPipeline.Variants` |
| Unity menu root | `Tools/Avatar Pipeline/` |
| Install location in a project | `Assets/Editor/AvatarPipeline/` (no asmdef; compiles into Assembly-CSharp-Editor) |
| Args file | `<project>/Library/AvatarPipeline/outfit_args.json` |
| Outfit manifests | `<project>/Assets/AvatarPipeline/Manifests/<Outfit>.json` |
| Default outfit FBX import dir | `Assets/AvatarPipeline/Outfits` (profile `unity_outfit_import_dir` overrides) |
| Keep-locked materials | `<project>/Assets/AvatarPipeline/keep-locked.txt` (path prefixes the Poiyomi unlock never touches) |
| Garment Colliders files | config `<project>/Assets/AvatarPipeline/GarmentColliders/config.json`, else `<home>/garment_colliders.json`; tool-written `<project>/Assets/AvatarPipeline/GarmentColliders/managed_chains.json`; report `<project>/Library/AvatarPipeline/garment_colliders_report.json` |
| Motion study default output | `<project>/Library/AvatarPipeline/motion_study/` |
| EditorPrefs keys | prefixed `AvatarPipeline.` |
| Batch entry points | `AvatarPipeline.OutfitPipeline.RunFromArgs`, `AvatarPipeline.BoneRepairTool.RunHeadless`, `AvatarPipeline.AvatarLookCapture.RunBatch`, `AvatarPipeline.AvatarImportReport.Run`, `AvatarPipeline.PoiyomiUnlock.RunBatch`, `AvatarPipeline.GarmentColliders.AuditBatch`/`ApplyBatch`/`VerifyBatch`, `AvatarPipeline.MotionStudy.RunBatch`, `AvatarPipeline.Variants.VariantRootBuilder.RunBatch`, `AvatarPipeline.Variants.QueueAudit.RunBatch`, `AvatarPipeline.Variants.ColorwaySheet.RunBatch`, `AvatarPipeline.Variants.VariantColliderAudit.RunBatch` (etc.; each listed in tools/unity/README.md or tools/unity/Editor/Variants/README.md) |
| Blender MCP bridge env vars | `BLENDER_MCP_HOST`, `BLENDER_MCP_PORT`, `BLENDER_MCP_CONNECT_TIMEOUT`, `BLENDER_MCP_TIMEOUT` (bridge-local) |

### Profile schema

```json
{
  "name": "ExampleBase",
  "blender_base_blend": "D:/Avatars/ExampleBase/ExampleBase.blend",
  "blender_body_mesh": "Body",
  "blender_armature": "Armature",
  "blender_face_mesh": "Face",
  "blender_output_dir": "",
  "unity_base_project": "D:/VRChatProjects/ExampleBase",
  "unity_main_scene": "Assets/ExampleBase/ExampleBase.unity",
  "unity_outfit_import_dir": "Assets/AvatarPipeline/Outfits",
  "unity_projects_root": "D:/VRChatProjects",
  "outfit_naming_template": "ExampleBase{outfit}",
  "physbone_reference_scene": "",
  "fit_preferences": { "default_style": "default" },
  "blender_exe": "",
  "unity_exe": ""
}
```

`blender_output_dir` defaults to the folder of `blender_base_blend`.
The editor executable fields default to auto-detection. Blender-only profiles
may omit `unity_base_project`, `unity_main_scene` and `unity_projects_root`
or leave them blank. Unity wiring requires the project and scene. Clone mode
also requires the projects root, which `AVATAR_PIPELINE_PROJECTS_ROOT` can set.

Mesh and armature names always come from the profile. No script may assume the
body is called `Body`; `Body`/`Armature`/`Face` are only the documented defaults.

## Rules every tool follows

- **Never modify the user's base files in place.** Blender work forks the base
  `.blend`; Unity work happens in a project the user chose or a clone.
- **No modal dialogs** in any code path that batchmode, MCP or a script can
  reach. Report through the console sentinel instead.
- **The user publishes private test avatars.** The tools prepare the project and run local
  checks. The user reviews the selected root, handles the content agreement and confirms
  the result in the VRChat SDK Builder before recording it in the local ledger.
- **Blueprint IDs are never copied between avatar roots.** Clearing, restoring
  and capturing IDs is explicit.
- **Nothing purchased is ever committed.** No vendor meshes, textures,
  .unitypackages, readmes, or renders of purchased assets.
- **Poiyomi Toon:** use the free Toon shader by default. Unlock materials before
  editing them.
- **Windows first.** The tools assume Windows 10/11, Windows PowerShell 5.1,
  Blender 4.5 LTS or 5.0 for headless fitting, and Unity 2022.3 (the VRChat editor version).

## Naming rules

Code, documentation, examples and tests use fictional names for projects and assets. The
public creator byline in the README and canonical slug (`NexRushVr/tailorrush`) are intentional. Public *tools*
are fine (Blender, Unity, VRChat SDK, VRCFury, Modular Avatar, NDMF, Poiyomi,
Avatar Optimizer, LAC, VRCQuestTools, Elastic Clothing Fit, Robust Weight
Transfer, CATS, vrc-get, ALCOM).

Placeholder vocabulary:

| Use | Placeholder |
|---|---|
| Base avatar / profile | `ExampleBase` |
| Avatar root GameObject | `MyAvatar` |
| Derived root | `MyAvatar [Quest]`, `MyAvatar [Colorway Red]` |
| Outfit | `ExampleOutfit` |
| Outfit vendor | `VendorA` |
| Purchased avatar (importer) | `ExampleAvatar` |
| Blueprint ID | `avtr_00000000-0000-0000-0000-000000000000` |

`python tools/dev/name_scan.py` enforces this and must exit 0 before a commit; the pre-commit
guard (`tools/dev/precommit_check.py`) runs the same patterns on staged content. They come in
two parts:

- **Generic patterns in the repo**, which reveal nothing about anyone: Windows user paths
  (placeholders such as `<you>` or `%USERNAME%` pass), Claude scratchpad paths, and
  `avtr_`/`wrld_`/`usr_` ids (the all-zero placeholder passes).
- **Your personal terms, outside the repo** in `<home>/name_scan_terms.txt`: your handle, your
  real name, your avatar names, the products and creators you bought from, your own tool paths.
  One regex per line, matched case-insensitively (`(?-i:...)` for an exact-case term), `#`
  comments and blank lines ignored, optional `label | regex`. Publishing a list of names would
  publish the names, so this file is never committed.

Without a local list both tools check the generic patterns only and say so in one line (CI runs
that way). A line that doesn't compile, or would match empty text, stops them with exit code 2.
Exact strings allowed on purpose (the repo's own GitHub slug) live in `ALLOWED_SUBSTRINGS`.

## Verification

| What | Command |
|---|---|
| Python | `python -m unittest discover -s tests -v` (repo root) |
| Unity C# | `powershell -ExecutionPolicy Bypass -File tools/dev/unity-compile-check.ps1 -Project "<avatar project>"` |
| Blender | `powershell -ExecutionPolicy Bypass -File tools/dev/blender-smoke-test.ps1` (synthetic avatar, no purchased assets) |
| PowerShell syntax | `powershell -ExecutionPolicy Bypass -File tools/dev/ps-syntax-check.ps1` |
| Names | `python tools/dev/name_scan.py` |
| Skill/doc references (menus, CLI modules, C# members, paths) | `python tools/dev/reference_check.py` |
| Plugin | `claude plugin validate .` |
