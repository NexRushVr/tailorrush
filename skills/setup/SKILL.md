---
name: setup
description: First-time setup and health check for TailorRush - install checklist (Blender + fit add-ons, Unity 2022.3 + VRChat SDK + VRCFury, Creator Companion or ALCOM, MCP bridges), create the avatar profile, run the doctor, set up local git backups. Use when someone installs the plugin, says "set up", "doctor", "check my setup", "something is not configured", adds a new base avatar, or when any other TailorRush skill fails a precondition.
---

# Setup and doctor

Goal: the user ends with a profile for their base avatar, a doctor run with no FAIL
lines, and (optionally) live MCP control of Blender and Unity plus local git backups
of their Unity projects.

Claude Code substitutes `${CLAUDE_PLUGIN_ROOT}` in this skill. For a regular Windows
PowerShell terminal, follow the [setup walkthrough](../../README.md#run-it-without-an-ai-agent)
from the repository root.

Reference while you work: `${CLAUDE_PLUGIN_ROOT}/docs/playbooks/unity-project-setup.md`,
`${CLAUDE_PLUGIN_ROOT}/docs/playbooks/mcp-and-automation.md`,
`${CLAUDE_PLUGIN_ROOT}/tools/mcp/README.md`.

## 1. Run the doctor first

```powershell
python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" doctor
```

It prints PASS / WARN / FAIL lines with a fix hint each (`--json` for machine
output, `--profile NAME` for a non-active profile). Work through FAILs top to bottom,
then WARNs the user cares about. Re-run after each fix. Never print or paste secrets,
tokens or `env` values from the user's Claude config.

## 2. Install checklist (only what the doctor flags)

Ask before installing anything; point to the official download pages.

| Need | Notes |
|---|---|
| Windows 10/11, Python 3.10+ on PATH, git | The tools assume Windows PowerShell 5.1. |
| Blender for the headless pipeline | Use 4.5 LTS or 5.0. Pin `blender_exe` or `AVATAR_PIPELINE_BLENDER_EXE` if a newer version is installed for live MCP. |
| Elastic Clothing Fit add-on (optional) | Free, https://github.com/VRC-Staples/Elastic-Clothing-Fit. Used by the full automatic fit; without it the pipeline skips the elastic fit with a warning. |
| Robust Weight Transfer add-on (optional) | https://jinxxy.com/SentFromSpaceVR/robust-weight-transfer. Without it the pipeline uses Blender's Data Transfer. Its dependencies are tied to the Blender version they were installed for. |
| Unity Hub + VRChat's Unity 2022.3 editor | Activate Unity Personal in Hub if needed. Match the project's editor version. |
| VRChat Creator Companion or ALCOM, optional `vrc-get` | The optional `vrc-get` CLI (for favorites) is available through `winget install anatawa12.vrc-get`. Offline importer packages use the local cache. |
| Base Unity project packages | VRChat SDK Avatars, VRCFury for toggles, and the avatar's shader (Poiyomi Toon is the default). Optional tools include Modular Avatar, Avatar Optimizer and LAC (Lilxyzw Avatar Compressor). |
| 7-Zip | For `.7z` / `.rar` outfit archives. |

## 3. Create the profile

A profile tells every tool where the user's base avatar lives and what its objects
are called. Gather the facts instead of guessing:

1. Ask for the base avatar `.blend`. For users who want Unity wiring, also
   gather the Unity base project and the folder for outfit projects.
2. Get the exact body, armature and optional face object names from the Blender Outliner or Blender MCP.
   Verify those names with the probe using the executable path the doctor printed:
   ```powershell
   & "<blender.exe>" --background "<base.blend>" --python "${CLAUDE_PLUGIN_ROOT}/tools/blender/probes/probe_base.py" -- --body-mesh Body --armature Armature --face-mesh Face
   ```
   Replace `Body`, `Armature` and `Face` with the actual names. If the probe reports a missing
   object, check the Blender Outliner or Blender MCP again before saving the profile.
3. For Unity wiring, find the main scene in the Unity project (`Assets/**/*.unity` that contains the avatar).
4. Create and activate it:
   ```powershell
   python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" profiles init ExampleBase `
     --base-blend "D:/Avatars/ExampleBase/ExampleBase.blend" `
     --unity-base-project "D:/VRChatProjects/ExampleBase" `
     --unity-scene "Assets/ExampleBase/ExampleBase.unity" `
     --projects-root "D:/VRChatProjects" `
     --body-mesh Body --armature Armature --face-mesh Face `
     --naming-template "ExampleBase{outfit}"
   python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" profiles use ExampleBase
   python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" profiles validate
   ```
   For Blender-only use, omit the three Unity flags. Use `run_blender` or
   `pipeline --skip-unity` and set up the Unity fields later if needed.
   `profiles list` / `profiles show` inspect existing ones. Profiles live in
   `~/.avatar-pipeline/profiles/` (or `$env:AVATAR_PIPELINE_HOME`), never in the plugin folder.

## 4. Live MCP control (optional, recommended)

Check what is already registered first: `claude mcp list`. Register **at most one**
Blender MCP server and one Unity MCP server.

**Blender** (Blender 5.1+ with Blender's official MCP extension; see the MCP README for
enabling it). The installed plugin folder changes on every update, so copy the bridge
to a stable place and register that copy:

```powershell
$home_ = if ($env:AVATAR_PIPELINE_HOME) { $env:AVATAR_PIPELINE_HOME } else { Join-Path $HOME '.avatar-pipeline' }
New-Item -ItemType Directory -Force (Join-Path $home_ 'mcp') | Out-Null
Copy-Item "${CLAUDE_PLUGIN_ROOT}/tools/mcp/blender_lab_bridge.py" (Join-Path $home_ 'mcp/blender_lab_bridge.py') -Force
claude mcp add --transport stdio --scope user tailorrush-blender -- python (Join-Path $home_ 'mcp/blender_lab_bridge.py')
python (Join-Path $home_ 'mcp/blender_lab_bridge.py') --check
```

If they already run the community `blender-mcp` add-on on port 9876, don't add a second
server: both use the same port and the symptoms look like a broken Blender.

**Unity**: MCP for Unity, a package in the base project plus a matching server installed once
with `uv tool install mcpforunityserver==X.Y.Z` and registered as the installed
`mcp-for-unity` executable. Follow the Unity section of the MCP README exactly (matched
versions, uv tool install rather than `uvx`, don't update an embedded copy through Package
Manager). Claude Code must be restarted before new MCP tools appear.

## 5. Local git backups (recommended)

Unity avatar projects are big and break in ways a restore fixes in seconds. Offer:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "${CLAUDE_PLUGIN_ROOT}/tools/backup/Initialize-ProjectGit.ps1" -Path "D:/VRChatProjects/ExampleBase"
powershell -NoProfile -ExecutionPolicy Bypass -File "${CLAUDE_PLUGIN_ROOT}/tools/backup/Backup-AvatarProjects.ps1" -Root "D:/VRChatProjects"
```

These are local-only repositories (the scripts refuse projects with a remote); restore
recipes and scheduling are in `${CLAUDE_PLUGIN_ROOT}/tools/backup/README.md`.

## 6. Finish

Run the doctor again and show the user the summary. Tell them the next skills:
`import-avatar` (new purchased avatar), `add-outfit` (outfits), `material-variants`,
`upload`, `unlock-mats`.
