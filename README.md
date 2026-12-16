# TailorRush

> **AI-assisted:** built with help from AI coding tools.

Fit the VRChat outfits you buy to your own avatar. An AI agent (Claude Code) does most of the
Blender and Unity work. In careful mode the agent stops after every step for your OK; the default runs straight through and shows you the pictures.

TailorRush is by NexRush. Copyright (C) 2026 NexRush.

It bundles three things: **skills** that tell Claude how to run each stage, the **tools** those
skills drive (Python orchestrator, headless Blender scripts, Unity editor scripts, a PowerShell
avatar importer), and **playbooks** with the hard-won rules behind every step. Nothing
purchased is included; you bring your own avatar and outfits.

TailorRush covers the **outfit pipeline** and **materials & variants**. AI asset generation, kitbashing
heads and bodies, texture authoring and deep optimization are on the [roadmap](docs/roadmap.md).

## Start here

Use this if you play VRChat on PC and want help fitting an outfit to your avatar.
TailorRush never signs in to VRChat and never publishes. You publish your private test avatar
yourself in the VRChat SDK Builder.

Before step 1, have these ready:

- **Windows 10 or 11.** The AI route needs Claude Code and a Claude Code plan.
  You can also [run the tools from PowerShell](#run-it-without-an-ai-agent).
- **An avatar you own and can edit.** Before fitting, you'll need an editable Blender
  `.blend` copy with the avatar's body and rig, plus a Unity avatar project with a saved
  scene containing that avatar. Use the creator's Blender file, or import their avatar
  FBX into Blender and save a `.blend` copy. For a Unity project from avatar packages,
  follow the creator's instructions or use the [avatar importer](tools/importer/README.md).
- **An outfit with an `.fbx` file.** An FBX contains the outfit's 3D model and can include
  its rig. Start with a simple fitted top made for your base. Skirts, capes and winged
  outfits can need the [graft workflow](tools/blender/fit/README.md) to keep their shape, weights
   and bones. If it comes as a `.unitypackage`, import it into a separate Unity project. Copy
   the matching raw `.fbx` from that project's on-disk `Assets/` folder and pass the FBX to `prep`.
   Keep the original `.unitypackage` for `--companion`. See [outfit intake](docs/playbooks/acquire-and-import.md).

| Step | Where to do it | You're ready when |
|---|---|---|
| **1. Install Git and Python 3.10+.** Put Python on PATH when installing so Windows can find it. | Open a fresh **Windows PowerShell** window in any folder. Run `git --version` and `python --version`. | Both commands print a version number and Python is 3.10 or newer. |
| **2. Install Blender and the Unity tools.** Follow the [requirements](#requirements). Install Unity Hub, activate Unity Personal in Hub if needed, and install the editor called for by Creator Companion or ALCOM. For an existing project, match `ProjectSettings/ProjectVersion.txt`. | Use the installers and project manager. | Blender opens your base `.blend`, and Unity opens your avatar scene with SDK Avatars, VRCFury and the avatar's shader installed. |
| **3. Get Claude Code and the plugin.** Follow the [Claude Code](https://code.claude.com) installation instructions, then the [plugin install steps](#install). | In **Windows PowerShell**, run `claude` from the folder where you'll work on your avatar and sign in. At the **Claude Code prompt**, enter the `/plugin` commands and reload there. | The plugin shows as installed in `/plugin` after reloading. |
| **4. Set up your avatar profile.** Give Claude your base `.blend`, Unity project, saved scene and folder for outfit projects. It checks the names of the body and rig in Blender. | At the **Claude Code prompt**, type "set up TailorRush". | The profile is active and the doctor shows `0 FAIL` and `vpm_vrcfury` PASS. |
| **5. Fit one outfit in careful mode.** Review each stage before the agent continues. | At the **Claude Code prompt**, ask "Fit ExampleOutfit to ExampleBase in careful mode. Use a new Unity project copy and keep my original download." Replace both example names. The [full careful-mode prompt](skills/add-outfit/SKILL.md#careful-mode) lists the approval stops. | Review the previews and project copy before [publishing privately](skills/upload/SKILL.md). |

See [Requirements](#requirements) for versions and optional extras, [How a run goes](#how-a-run-goes)
for the fitting stages, and the [roadmap](docs/roadmap.md) for feature status.

## Run it without an AI agent

Use the same Blender and Unity setup and base files from [Start here](#start-here).
Clone the repository using the command in [Install](#install). Run every block
below in **Windows PowerShell**, from the clone's top folder (the one containing
`README.md` and `tools/run.py`). At the prompts, paste paths without surrounding quotes.
On one two-purchase trial, automatic fitting rejected both pieces. The
[two-piece walkthrough](docs/when-it-fails.md#two-separately-bought-pieces)
took the same purchases through prep, bone mapping, grafting and tightening.
The combined fit passed the rest audit and FBX re-import check. The layer probe
still flagged the waist and the deep bends showed contact and stretching.
A 0.4.1 development build then attached that fit in a real Unity project copy with every bone
bound and the toggles created. It also showed the material and path problems [fixed in 0.4.2](CHANGELOG.md).
Materials, the upload build and the in-game fit still need your own checks. Use the
[agent instructions](AGENTS.md) or [copy-and-paste prompts](docs/prompts.md) with any tool.

Stuck at any stage? See [When TailorRush fails](docs/when-it-fails.md).

### Check your setup and create a profile

```powershell
python -B tools/run.py doctor
```

On a fresh setup, a missing profile is expected. The Unity project checks run after you
create one. For a new profile, use the object names as shown in Blender's Outliner.
If you already have a profile for this base, set `$profileName` to its name, skip the
initialization block and start at `profiles use`.

```powershell
$profileName = Read-Host 'Short name for this base avatar'
$baseBlend = Read-Host 'Full path to the base blend file'
$unityProject = Read-Host 'Full path to the base Unity project folder'
$unityScene = Read-Host 'Scene path inside the Unity project, starting with Assets/'
$projectsRoot = Read-Host 'Full path to the folder for outfit project copies'
$bodyMesh = Read-Host 'Body mesh object name in Blender'
$armature = Read-Host 'Armature (rig) object name in Blender'
$faceMesh = Read-Host 'Separate face mesh object name, or Enter if body and head are combined'
$profileArgs = @('--base-blend', $baseBlend, '--unity-base-project', $unityProject,
    '--unity-scene', $unityScene, '--projects-root', $projectsRoot,
    '--body-mesh', $bodyMesh, '--armature', $armature)
if ($faceMesh) { $profileArgs += @('--face-mesh', $faceMesh) }
python -B tools/run.py profiles init "$profileName" @profileArgs
if ($LASTEXITCODE -ne 0) { throw 'Profile creation failed. Check the name and paths.' }
```

Activate and check the Unity-enabled profile.

```powershell
python -B tools/run.py profiles use "$profileName"
if ($LASTEXITCODE -ne 0) { throw 'Could not activate the profile.' }
python -B tools/run.py profiles validate
if ($LASTEXITCODE -ne 0) { throw 'Profile validation failed.' }
python -B tools/run.py profiles show
python -B tools/run.py doctor
```

For a Blender-only setup, use this complete block instead of the Unity blocks.

```powershell
$profileName = Read-Host 'Short name for this base avatar'
$baseBlend = Read-Host 'Full path to the base blend file'
$bodyMesh = Read-Host 'Body mesh object name'
$armature = Read-Host 'Armature object name'
$faceMesh = Read-Host 'Face mesh name or Enter for none'
python -B tools/run.py profiles init "$profileName" --base-blend "$baseBlend" `
    --body-mesh "$bodyMesh" --armature "$armature" "--face-mesh=$faceMesh"
if ($LASTEXITCODE) { throw 'Profile creation failed' }
python -B tools/run.py profiles use "$profileName"
if ($LASTEXITCODE -ne 0) { throw 'Could not activate the profile.' }
python -B tools/run.py profiles validate
if ($LASTEXITCODE -ne 0) { throw 'Profile validation failed.' }
python -B tools/run.py profiles show
python -B tools/run.py doctor
```

Unity checks such as `vpm_vrcfury` show INFO (skipped) until Unity is configured.
Use `run_blender` or `pipeline --skip-unity`. Create a separate Unity-enabled
profile using the first block before preparing a project.

For a combined body and head, pressing Enter omits `--face-mesh`. The first automatic fit
works without a separate face mesh.

For a Unity-enabled profile, confirm that the active profile, base project and scene shown by profiles show match the ones
you intend to fit. Look for `OK` from validation, `0 FAIL` from the doctor and `vpm_vrcfury` PASS.
If VRCFury is missing under **Manage Project**, add its package repository
(`https://vcc.vrcfury.com`) to VCC or ALCOM, install VRCFury in the base project, then rerun `doctor`.

### Copy the download and fit the outfit

```powershell
$outfitFile = Read-Host 'Path to an outfit .fbx, .zip, .7z, or .rar (7-Zip recommended for .7z and .rar)'
python -B tools/run.py prep "$outfitFile" --name ExampleOutfit
```

Prep prints `fbx_path` and leaves the original download in place. It picks the largest FBX.
Check that the chosen
FBX is for your base. If prep picked the wrong file from a bundle, rerun it with the
correct loose FBX and a fresh outfit name. Use that name for the remaining commands.

For loose FBX files, check the companions and uncertain matches in the prep output.
For archives, inspect the printed `extracted_to` folder for a material `.unitypackage`.
For either input, inspect any likely package with
`python -B tools/run.py unitypackage_inspect "<package>" --json`. Select it explicitly before wiring.

```powershell
$materialPackage = Read-Host 'Full path to the confirmed material package'
python -B tools/run.py prep "$outfitFile" --name ExampleOutfit --companion "$materialPackage"
```

Unity prep skips packages with bundled shader installs. See [how to strip them](docs/playbooks/acquire-and-import.md#avatar-packages-that-bundle-a-shader-install).
Use the automatic Blender fit below for a simple fitted garment. For outfits that need the
vendor's bones or weights preserved, follow the [graft workflow](tools/blender/fit/README.md).
For two purchases, follow the [combined fit walkthrough](docs/when-it-fails.md#two-separately-bought-pieces).

```powershell
python -B tools/run.py pipeline --name ExampleOutfit --skip-prep --skip-unity
```

Look for `ok = True` and the output paths `out_blend` and `out_fbx`. If `fit_unchanged` or
`single_bone_meshes` lists any meshes, stop before wiring and investigate the fit. Check the
renders in `previews/ExampleOutfit` beside the FBX for skin poking through or distorted cloth.
A successful export can carry clipping warnings. Review them before wiring. If the tool
rejects the fit, open the [automatic fit troubleshooting entry](docs/when-it-fails.md#automatic-fit-rejected).
The [Blender guide](tools/blender/README.md)
covers automatic fit, grafting and hand fitting.

### Wire a project copy and review it

Continue once you are happy with the fit. In the base project's saved Unity scene, find the
GameObject with the **VRC Avatar Descriptor** in its Inspector. Copy its exact Hierarchy name,
especially if the scene has multiple avatars. Keep the project copy closed while wiring.

```powershell
$avatarRoot = Read-Host 'Exact avatar root GameObject name'
python -B tools/run.py pipeline --name ExampleOutfit --skip-prep --skip-blender --avatar-root "$avatarRoot"
python -B tools/run.py state status
```

`--skip-blender` requires the latest verified automatic FBX, unchanged vendor and base files and the same profile settings. Pass a
separately verified staged FBX directly to `unity_runner` as shown in the walkthrough.
Look for `ok = True`, the `unity_project` path, and `unity_wired` in the status list.
Supply a 1200 × 900 RGB PNG for Builder, or run
`python -B tools/run.py run_unity ExampleOutfit "<project>" --graphics` with the copy closed to
rerun wiring and capture a thumbnail **before final review**. Repeat the review after any
later wiring run. Open the copy and check its look, movement and toggles using the
[pre-upload checklist](docs/playbooks/qa-and-verification.md#pre-upload-checklist).
Confirm your assets' terms allow the upload. In [SDK Builder](docs/playbooks/upload-and-blueprints.md#publishing-in-the-sdk-builder),
verify the selected root and its blueprint ID. A new test avatar needs a blank ID
([Detach instructions](skills/upload/SKILL.md)). An update needs the intended private test avatar's ID.
Choose **Private**, publish yourself and confirm the result in Content Manager.
For a separate Unity preview under simulated day, club and sunset lights, close the copy and run
`python -B tools/run.py look_sheet ExampleOutfit`.

## What it costs

If you already own the avatar and outfit, the command-only route can cost $0 extra
when your assets work with the free tools and shaders.

| Piece | Cost | What to expect |
|---|---|---|
| TailorRush | Free and open source | Bring your own avatar and outfit. |
| Blender, Unity Personal | Free | Blender fits the outfit. Unity Personal can build the avatar. |
| VRCFury, Poiyomi Toon | Free | VRCFury provides outfit toggles. Toon is the default shader. |
| Elastic Clothing Fit | Free, optional | Without it, automatic fitting skips the elastic fit step. |
| Robust Weight Transfer | Paid, optional | Without it, automatic fitting uses Blender's built-in Data Transfer, which can leave rougher joint bends. Grafting keeps the creator's weights and can skip this add-on. |
| Claude Code | Claude Code plan required for the AI route | The PowerShell route has no AI usage cost. |


## What leaves your PC

| Part of the workflow | What happens to your data |
|---|---|
| Blender and Unity | Fitting, rendering and Unity wiring process your models and textures locally. |
| An AI agent, if you use one | Files it opens, images it views, command output and reports can be sent to its AI provider. That can include purchased material if the agent reads it or sees it in a preview. |
| Package sources | `favorites` uses `vrc-get install` against your configured VPM repositories, including during clone setup when `favorites_on_clone` is enabled. |
| Live Blender bridge | Loopback by default. With `--allow-remote`, it can send Python source over plaintext, unauthenticated TCP to the configured remote Blender host. |
| Local Git backups | Optional Git snapshots and bundles stay on your PC when you keep them on a local drive. |
| VRChat upload | VRChat receives the built avatar, including for a **Private** upload. |

Check your AI provider's retention and training settings. Check each [asset's terms](docs/playbooks/licensing.md)
before an AI service sees its files or previews. If AI permission is unclear or restricted,
review the previews locally and share only reports that contain no restricted material.

## Files it can move or replace

- **Downloads.** Prep and pipeline copy the chosen download by default. Use `prep --move`
  to move that one download after prep succeeds, then run the pipeline with `--skip-prep`.
  Prep always copies selected companions. The old `--no-move` flag is still accepted.
- **Fitted Blender files.** Find `out_blend` and `out_fbx` in the result. These go to the profile's
  Blender output folder, beside the base file by default. Use a fresh outfit name for a new fit. Existing blends and FBXs are protected. A failed attempt invalidates automatic reuse even if the prior file remains.
  The fitting tools reject an output path that points to the base `.blend`.
- **Unity project copies.** By default, TailorRush wires the fitted outfit in a separate
  copy of your Unity base project. `--force` deletes a recognized clone and rebuilds it from
  the base. Keep a backup outside the clone to recover changes after a force rebuild.
  Older copies without a TailorRush marker need a fresh destination for a new clone.
- **Imported outfit FBX.** Rerunning Unity wiring overwrites the imported outfit FBX in
  the clone and replaces the wired outfit in the scene.
- **An existing Unity project.** `--mode in-place` edits the project you choose with
  `--project`. Material and variant tools operate in the project you open. The explicit
  `unity_runner --refresh-base` command installs editor scripts into the base project.
- **Recovery.** Staged grafting saves the `.blend` checkpoints you create. Optional [local Git
  snapshots](tools/backup/README.md) cover committed Unity project files. A bundle stored
  outside the clone preserves that commit history even if the project copy is deleted.

### Resume an interrupted outfit

Run `python -B tools/run.py state status` in **Windows PowerShell** from the repo folder
to see the last logged stage. Check the actual files before skipping a stage. If you
were using an agent, give it the outfit name and the paths to the files you kept.

| What you have | Where to pick up |
|---|---|
| The outfit is already in the library | Reuse the same `--name` with `--skip-prep`. Add `--skip-unity` to stop for another fit review. |
| You have a fitted FBX in the expected output folder | Use `--skip-prep --skip-blender` with the same `--name` to start at Unity. |
| The Unity clone was prepared before wiring stopped | Close that project in Unity. Rerun `python -B tools/run.py run_unity ExampleOutfit "<project>"` with the clone's path. |
| The fit needs work | Open a saved `.blend` checkpoint. Save the hand fit as a new checkpoint and [export and verify it](tools/blender/fit/README.md). Use a fresh named export such as `ExampleOutfit_03.fbx`. Pass the reviewed FBX explicitly to `unity_runner` and then run `run_unity`. |

**Upgrading from 0.4.0.** Old exports and prepared arguments lack verification records.
Run prep and the automatic fit again with fresh outputs, then prepare the Unity copy.
Alternatively, verify a separate staged export and prepare the copy with that FBX using `unity_runner`.

If the clone already has `Library/AvatarPipeline/outfit_args.json`, edit its `avatar_root_name`
to correct the target before running `run_unity`. After the standalone command prints
`ok = True` for the intended clone, record the successful stage:

```powershell
python -B tools/run.py state append ExampleOutfit unity_wired --unity-project "<project>"
```

## Requirements

- Windows 10 or 11, Python 3.10+ and Git.
- Blender 4.5 LTS or 5.0 for the headless pipeline. Without
  [Elastic Clothing Fit](https://github.com/VRC-Staples/Elastic-Clothing-Fit) the elastic step is skipped.
  Without [Robust Weight Transfer](https://jinxxy.com/SentFromSpaceVR/robust-weight-transfer)
  the automatic fit uses Blender's Data Transfer.
- Unity Hub with an active Unity licence, the Unity 2022.3 editor used by VRChat, and
  VRChat Creator Companion or ALCOM. Install VRChat SDK Avatars, VRCFury and your avatar's
  shader in the base project. Poiyomi Toon is the default.
- Optional for PowerShell runs: 7-Zip for `.7z` and `.rar` archives and `vrc-get` for favorites.
- For the plugin: [Claude Code](https://code.claude.com) with a Claude Code plan.
- Optional for live control: Blender 5.1+ with Blender's official MCP extension, and
  [MCP for Unity](https://github.com/CoplayDev/unity-mcp).

The `setup` skill checks all of this for you.

## Before you start

- **Windows only.** The tools use Windows PowerShell, robocopy and Windows install paths.
- **Robust Weight Transfer is sold separately.** Without it, the full automatic fit uses
  Blender's built-in Data Transfer: it works, but the weights are rougher. Elastic Clothing Fit
  is free. The graft flow keeps the vendor's own weights and needs neither.
- **Claude usage.** A fitting session can hit your plan's usage limit; if that happens, wait for the reset
  and tell Claude to continue where it stopped.

## Install

Open Claude Code in the folder where you work on your avatar. At the Claude Code prompt,
run these commands, then use `/reload-plugins`.

```
/plugin marketplace add https://github.com/NexRushVr/tailorrush.git
/plugin install tailorrush@tailorrush
```

Ask Claude `set up TailorRush`. It checks your setup, creates a profile for your base avatar
and walks you through optional MCP connections and backups.

**PowerShell-only setup.** Clone the tools into your workspace and follow the
[command walkthrough](#run-it-without-an-ai-agent).

```powershell
git clone https://github.com/NexRushVr/tailorrush.git
cd tailorrush
```

**Updating.** Run `/plugin marketplace update tailorrush` and update TailorRush from `/plugin`.
See [CHANGELOG.md](CHANGELOG.md) for version details.

**Working on the tools themselves:** clone the repo, add your clone as the marketplace
(`/plugin marketplace add C:\path\to\clone`), enable the pre-commit guard once with
`powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/install-git-hooks.ps1`, and read [CLAUDE.md](CLAUDE.md)
before changing anything. Put your own names (your handle, your avatar names, the products you
own) in your local term list, `~/.avatar-pipeline/name_scan_terms.txt`, one regex per line, so
the guard catches them; the repo only ships generic patterns.

## Gotchas

TailorRush keeps its internal `Avatar Pipeline` identifiers stable across releases. These
include `~/.avatar-pipeline/`, `~/Documents/AvatarPipeline/outfits`, the `AVATAR_PIPELINE_*`
variables, the `AvatarPipeline` C# namespace, the **Tools > Avatar Pipeline** menu
and the `[AVATAR_PIPELINE]` log marker. The setup check is titled **TailorRush doctor**.

- **Blender and Unity outside Program Files aren't found automatically.** Steam or portable
  Blender and custom Unity Hub install folders need `AVATAR_PIPELINE_BLENDER_EXE` /
  `AVATAR_PIPELINE_UNITY_EXE` or the `blender_exe` / `unity_exe` fields in your profile.
  If you install Blender 5.1+ for MCP alongside the pipeline's Blender, pin the latter
  with `blender_exe` or `AVATAR_PIPELINE_BLENDER_EXE`. Auto-detection picks the newest install.
- **The avatar importer needs the official Creator Companion's Avatar template.** On an
  ALCOM-only machine, create the project in ALCOM first, then run the importer with `-Force`.
- **Some avatar packages bundle their own Poiyomi** (`Assets/_PoiyomiShaders`). Never import that
  next to the VPM copy: give the recipe entry `excludePrefixes` and the importer strips it first
  (`tools/importer/RECIPE.md`).
- **Save and verify before publishing.** Use the SDK Builder for a local test and publish
  one avatar at a time. If the SDK reports a rate limit, stop.
- **Play mode, VRCFury test copies and uploads re-lock Poiyomi materials.** Edits to a locked
  material silently do nothing; ask Claude to unlock materials first (`unlock-mats`).
- **Grafted vendor bone chains get no PhysBones automatically.** Skirt, hat, bow and other
  secondary-motion chains carried over from the vendor rig are wired and weighted. Ask Claude to add
  PhysBones from a tuned template (`docs/playbooks/physbones.md`).
- **Batch wiring skips the upload thumbnail by default.** `run_unity` runs Unity without a
  graphics device, so the thumbnail is skipped with a warning; opt into capture with `--graphics`.
- **Vendor materials that ship locked can't be recoloured.** The colorway generator skips
  them; unlock or rebuild them on your installed shader first.

## Skills

Ask in plain language; Claude picks the skill.

| Skill | Say something like |
|---|---|
| `setup` | "set up TailorRush", "run the doctor", "add a profile for my new base" |
| `import-avatar` | "import this avatar I bought", "make a project for these unitypackages" |
| `add-outfit` | "add this outfit to my avatar", "fit the dress in Downloads" |
| `fix-fit` | "the fit floats", "it clips when I sit", "help with this fit error" |
| `material-variants` | "make a red colorway", "make a lighter variant", "compare these materials" |
| `upload` | "check this avatar before I publish it privately" |
| `unlock-mats` | "my material edits do nothing", before any Poiyomi work |

Claude shows renders for you to review. Quest conversion is on the [roadmap](docs/roadmap.md).

## How a run goes

1. **Prep.** `pipeline` copies the download into your outfit library, extracts archives
   and picks the largest FBX. Check that it matches your base.
2. **Automatic Blender fit.** The one-shot command runs fitting, weight transfer, export
   and previews together. The `auto` style picks a fit preset from the outfit name.
   In a staged run, you or the agent can probe the rigs and choose the
   [graft flow](tools/blender/fit/README.md) for garments that need their vendor weights or chains.
3. **Unity.** The pipeline makes a project copy by default, imports the FBX, rebinds bones by
   name, binds materials, wires VRCFury toggles and reports the performance rank. It can
   replay available PhysBone snapshots. `run_unity --graphics` captures a thumbnail, and
   `look_sheet` renders a separate Unity lighting preview.
4. **Your review.** Use the [pre-upload checklist](docs/playbooks/qa-and-verification.md#pre-upload-checklist)
   and choose **Private** in the SDK Builder when you're ready to publish.

The optional [motion study](tools/blender/motion/README.md) checks standing and leg poses
for sag and clipping. The public Unity simulation step is compile-checked only. Read the
per-pose audit and `WALK` findings even when the judge passes. The documented heel-toggle
recipe keeps the avatar and view at the same height by default. Heeled shoes may sit below
the floor. The [recording-copy recipe](docs/playbooks/upload-and-blueprints.md#recording-copies)
preserves source-resolution textures when imported at that size and the build fits upload limits.

## Repo map

| Path | What |
|---|---|
| [skills/](skills/) | The Claude skills |
| [docs/playbooks/](docs/playbooks/README.md) | Rules by topic: fitting, weights, Unity setup, VRCFury, Poiyomi, PhysBones, uploads, QA, release and versioning, MCP, licensing, working with Claude |
| [tools/orchestrator/](tools/orchestrator/) | Python: profiles, config, prep, Blender/Unity runners, ledger, doctor (`python tools/run.py <module>`) |
| [tools/blender/](tools/blender/README.md) | Headless Blender pipeline, probes, and the [graft-flow fit tools](tools/blender/fit/README.md) |
| [tools/unity/](tools/unity/README.md) | Unity editor scripts (outfit pipeline, materials, PhysBones, [variants](tools/unity/Editor/Variants/README.md)) |
| [tools/importer/](tools/importer/README.md) | Avatar import from a prepared recipe with a local report and optional Git snapshot |
| [tools/backup/](tools/backup/README.md) | Local-only git snapshots of your Unity projects |
| [tools/mcp/](tools/mcp/README.md) | Blender MCP bridge, MCP for Unity setup, and a direct Unity bridge client |
| [examples/](examples/) | Placeholder profile, config, recipe and variant specs |
| [docs/dev/ARCHITECTURE.md](docs/dev/ARCHITECTURE.md) | How the pieces connect, naming contract, verification commands |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each version |

## How much of this is tested

See [results from the author's runs](docs/results.md) for development measurements.

- **Python.** CI runs the unit suite, name scan and reference check.
- **Blender.** The [smoke test](tools/dev/blender-smoke-test.ps1) uses a synthetic avatar and
  outfit to exercise automatic fitting, grafting, probes and fit tools.
- **Unity.** Previous development checks covered grafted bones, material binding, outfit
  toggles, rerunning the wiring and rebuilding variant roots. Use the local build and
  play-mode checks on your own avatar before publishing.

Found a rough edge? Tell Claude to fix it in your clone, add the lesson to the right playbook,
and open a pull request.

## License and etiquette

TailorRush code, skills, playbooks and examples are licensed under
[GPL-3.0-or-later](LICENSE). See [code provenance](docs/dev/PROVENANCE.md) for upstream dependencies.

- Keep purchased assets and renders out of the repository in every format. The installed
  pre-commit hook blocks listed extensions and files Git detects as binary.
- Upload only when each asset's [license](docs/playbooks/licensing.md) permits it.
  Choose **Private** for test avatars and include any required credits.
- External tools and assets follow their own licenses.

### Credits

Optional credit for work made with TailorRush is appreciated.

### Trademarks

TailorRush is not affiliated with or endorsed by VRChat, Unity, Blender, Poiyomi, VRCFury or Anthropic.
VRChat is a trademark of VRChat Inc. Unity is a trademark or registered trademark of Unity
Technologies or its affiliates in the U.S. and elsewhere. [Unity trademark guidelines](https://unity.com/legal/branding-trademarks)
