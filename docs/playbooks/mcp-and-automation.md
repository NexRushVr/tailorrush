# MCP and automation

Claude drives Blender and Unity two ways: live, through MCP bridges into a running editor,
and headless, through saved scripts run in batch. Both work; they fail differently. MCP is
best for probing, rendering and verifying a session the user also has open. Saved headless
scripts are best for anything destructive, because they are re-runnable, reviewable and
leave checkpoints. This playbook covers setup traps for both bridges, conventions for code
sent over them, and the plumbing (menu items, args files, console sentinels) that ties
batch and live runs to the same entry points.

## Blender MCP

**Two Blender MCP add-ons on one port give "Incomplete JSON response".**
Blender's official MCP extension (Blender 5.1 and later) and the third-party `blender-mcp`
add-on both default to TCP port 9876 but frame messages differently. With both enabled, or with
a client for one talking to the other, the port accepts connections and every reply is
unparseable. It is a protocol mismatch, not a Blender bug: enable exactly one add-on and
register exactly one matching MCP server.

**The official extension needs a stdio bridge, and `strict_json` is mandatory.**
It runs a raw TCP server speaking NUL-terminated JSON, not MCP over stdio. The bridge at
`tools/mcp/blender_lab_bridge.py` adapts it for Claude Code. Requests look like
`{"type": "execute", "code": "...", "strict_json": true}` followed by a NUL byte; omitting
`strict_json` returns an internal error. To return a value, assign a **dict** to a variable named
`result` (it starts as `{}`; any other type is rejected with an error); `print` output comes back
as stdout. Restart Claude Code after `claude mcp add` before the tool
appears.

**Check which port the add-on is really listening on.**
One GUI session listened on a different port than the default, and a server started at launch
accepted nothing until it was stopped and started again.

**The Blender MCP socket refuses work while the user is sculpting or in Edit mode.**
Ask them to return to Object mode and leave Blender idle.

**Reload the pipeline module inside each MCP payload.**
Force a re-import so script edits apply without restarting Blender, and patch the module instance
the pipeline actually imported, not a second copy.

**Blender's Python can't import the orchestrator package.**
A guarded import silently falls back to defaults. Blender-side scripts read shared config JSON
straight from disk and keep prints ASCII, because Windows consoles crash on non-ASCII output.

## Blender headless

**Probe with MCP; mutate with saved scripts.**
Run destructive mesh, weight and export steps as saved headless scripts, one per phase, saving a
checkpoint `.blend` after each. Use live MCP for inspection, screenshots and verification. Failures
become auditable and every step is reversible.

**Pass mesh names and complex arguments explicitly.**
Blender scripts here take `--body-mesh`, `--armature` and `--face-mesh` after Blender's `--`
separator; the outfit entry point is `tools/blender/outfit_pipeline_cli.py` (see its `--help`). Pass
anything complex through a temporary JSON file keyed by output name, because tuples and `None`
don't survive argv and parallel passes would otherwise clobber each other.

**Print one sentinel line and parse only that.**
`[AVATAR_PIPELINE] DONE <json>` or `[AVATAR_PIPELINE] ERROR: <message>`, read from the merged
stdout stream.

**In background mode, hidden objects silently ignore selection.**
An object with `hide_viewport` set ignores `select_set`, so operators like shade smooth fail their
poll while `modifier_apply` still works. Clear `hide_viewport` and `hide_set` before selecting, or
use bmesh flags instead of operators.

**Edit-mode operators can fail silently in `--background`.**
For splitting throwaway geometry, use bmesh in Object mode. Never round-trip a shape-keyed mesh
through `bmesh.from_mesh`/`to_mesh`, which wiped its shape keys; select through
`bmesh.from_edit_mesh` and delete with the edit-mode operator, which updates every key.

**Open a fresh `temp_override` for each operator that changes mode.**
An override built from `bpy.context.copy()` snapshots the context; later operators in the same
block poll against the stale mode and fail.

**Set an active object right after `open_mainfile`.**
Otherwise the next `mode_set` throws "context missing active object".

**When monkey-patching an add-on, replace the symbol in every module that holds it.**
A module that did `from .pipeline import x` keeps the original reference.

**Re-run intermittent background crashes before debugging them.**
Random exit code 11 in `--background` runs came from a third-party add-on's background thread (the
unofficial CATS plugin), not from the scene.

**Moving to a new Blender version is a migration, not a reinstall.**
Add-ons are per version: copy the pipeline-critical ones, then run a headless `addon_enable` plus
save-preferences check (a traceback means removed APIs). The extension-install CLI can silently do
nothing where `bpy.ops.extensions.package_install` works. Regression-test the known breaking
changes (legacy Action API, dict-style ID property access, float32 mathutils, the EEVEE engine ID),
then A/B a known outfit on both versions via `AVATAR_PIPELINE_BLENDER_EXE` before repointing
profiles. Add-ons with compiled dependencies can lag a Python bump.

**Don't write a `.blend` headless while it is open in the GUI.**
See [backup-and-safety.md](backup-and-safety.md#blender-files).

## MCP for Unity

**Install the MCP for Unity bridge in base projects you clone.**
Every clone can then be driven live instead of through minutes-long batch runs that can't touch an
open project.

**Pair the Unity bridge and the server on the same stable tag.**
Use the latest stable tag so the Unity package and the `mcpforunityserver` PyPI version match.
Sort tags with `sort -V`, because `v10` sorts before `v9` as text. Version skew was tolerated for
weeks, but matched pairs avoid silent tool-schema drift. A new server version applies in the next
Claude session. (Observed with MCP for Unity 10.2.0.)

**Install the server as a persistent uv tool rather than launching it through `uvx`.**
`uvx` keeps a resident `uv.exe` parent per running server and can accumulate cached
environments across launches. Install once with `uv tool install mcpforunityserver==X.Y.Z` and register the installed
`mcp-for-unity` executable with `claude mcp add`; update with
`uv tool install mcpforunityserver==X.Y.Z --force`. Edit registrations with the `claude mcp`
commands, not by hand: several live sessions rewrite `~/.claude.json`. Commands are in
[tools/mcp/README.md](../../tools/mcp/README.md).

**Never update an embedded bridge package through the Package Manager UI.**
If the package folder lives in `Packages/` (embedded), it shadows the manifest's git URL, so Update
re-clones for nothing, and once it hung the editor in a modal "Registering packages..." dialog that
ignored Cancel for 45 minutes. To update: close Unity, back up the folder, copy the package folder
from the stable tag over it, update the server to the same version, relaunch.

**An `--offline` flag in a `uvx` launch can leave the server running with no tools.**
With an incomplete cache, dependency resolution fails quietly. Remove the flag (or switch to the
uv tool install above) and reconnect with `/mcp`.

**When the MCP server didn't start, talk to the editor's bridge directly.**
If the stdio server times out at session start, its tools never appear in that session, even
after the editor reconnects. The editor side still listens on `127.0.0.1` (6401 for the first
editor in one setup, the next port for a second; each editor writes its port to
`~/.unity-mcp/unity-mcp-port-<hash>.json` with the project path). The protocol is a
`WELCOME UNITY-MCP 1 FRAMING=1` line, then 8-byte big-endian length frames of UTF-8 JSON such as
`{"type":"execute_code","params":{"action":"execute","code":"..."}}`.
`python tools/mcp/unity_bridge.py exec --project <project> "<code>"` is a standard-library client.

**If the bridge drops, reconnect from Claude Code.**
Re-adding the bridge inside Unity doesn't restore the session; use `/mcp`.

**Treat the bridge's synced skill folder as managed.**
The package can download its own operator skill into `~/.claude/skills` with an ownership marker.
Don't hand-edit or vendor it; keep avatar-specific doctrine in separate skills.

**Check MCP registration with TailorRush doctor.**
`python -B tools/run.py doctor` reports server names and registration scopes without
printing arguments, headers or environment values.

## execute_code conventions

**Code runs as a method body.**
No top-level `using` directives: fully qualify types, and write `UnityEngine.Object` because
`Object` is ambiguous.

**Assume C# 6.**
Bridges up to at least 10.2.0 compile `execute_code` with CodeDom: no string interpolation,
local functions or tuples. Code that stays inside those limits runs everywhere.

**Some bridge builds lack `execute_code`.**
Ship a compiled editor script with a `[MenuItem]`, request a refresh and compile, then call
`execute_menu_item`.

**Guard every mutation with `Application.isPlaying`.**
Play-mode edits are discarded, and VRCFury consumes its components during the build.

**Make every step idempotent; the bridge retries timed-out commands.**
A timed-out call can run again, so side effects repeat. Large FBX re-imports time out and still
complete, and work scheduled through `delayCall` is retried too.

**The bridge cuts every command at 30 s, but the C# keeps running: start long work and poll.**
A call that runs longer returns "Command processing timed out after 30000 ms" while the build
or bake carries on in the editor, and the retry rule above can start it a second time.
Give long work an entry point that returns `STARTED` or `BUSY` at once and reports through a
file or one tagged log line, then poll with short calls.

**Leave the bridge's safety checks on; put deletions in reviewed editor code.**
With safety checks on, `execute_code` refuses calls such as `AssetDatabase.DeleteAsset`. Turning
them off for a payload works, but a deletion belongs in a compiled editor script that can be read
and re-run, not in a one-off snippet.

**Two editors can run at once; route each call, and check where it landed.**
Pin a session with `set_active_instance` or pass the instance per call. With three or more
editors open, instances de-registered while busy and calls silently landed on the wrong editor.
Start every payload that changes anything with an identity check, for example
`if (!UnityEngine.Application.dataPath.Contains("/MyAvatar/")) return "WRONG EDITOR " + UnityEngine.Application.dataPath;`.
Don't close an editor through the bridge with `EditorApplication.Exit`; save, then end that
process by its PID.

**Log one tagged line per finding.**
The console bridge truncates multi-line messages.

**After a wedge, trust disk over memory.**
Unity can stay responsive while the bridge dies. Check `git status`; if the project is clean,
reload the scene from disk rather than trusting dirty in-memory state.

## Single connections and modal dialogs

**Each MCP bridge serves one connection; call it sequentially.**
Parallel sub-agents against the same Blender or Unity bridge collide. Fan out analysis, not bridge
calls.

**No modal dialogs in any code path automation can reach.**
`EditorUtility.DisplayDialog` and file panels block Unity's main thread, which is where bridge
commands run, so the bridge deadlocks. Log results with a recognizable prefix and offer a no-dialog
entry point.

**Know the modals that freeze automation.**
VRCFury's "Out of parameter space" prompt in Ask mode
([vrcfury-scripting.md](vrcfury-scripting.md#parameters)), Poiyomi's automatic lighting-fix dialog
on the first play-mode entry of a fresh project, the SDK's preprocess-callback failure dialog,
Package Manager's "Registering packages", Thry's informational "Unlocked Shader" box during a local
SDK build (VRCFury suppresses the lock there), and a "not initialized" dialog from a third-party
build component that was added by script without the set-up its own inspector normally does (call
that inspector's initialise method through reflection when wiring it). When the editor looks hung and MCP calls time out, read the dialog and report it. Never answer or dismiss
an SDK publish, sign-in or agreement prompt.

**Search the avatar for stray copies of a build-time plugin's components before a scripted
build.**
A duplicate or uninitialized build component can stop a local test build. Compare the
components with those configured by the plugin's inspector and follow the plugin's own
initialization workflow. Local editor automation can inspect third-party settings and
report dialogs. Leave SDK sign-in, agreements and publishing to the user.

## Driving a GUI editor unattended

**Set up deferred editor work on the update loop.**
Use a one-shot `EditorApplication.update` callback. Keep multi-step state in `SessionState`
so the work survives a domain reload. Use batchmode for repeatable validation on closed projects.

## Menu items, args files and sentinels

**MCP menu execution can't pass arguments; use an args file and a console marker.**
Write the job's JSON to `<project>/Library/AvatarPipeline/outfit_args.json`, invoke the menu item
under `Tools/Avatar Pipeline/` live or the same method with `-executeMethod` in batch, and poll for
`[AVATAR_PIPELINE] DONE <json>` or `[AVATAR_PIPELINE] ERROR: <message>`. Define the marker constant
in each file so scripts compile standalone. Menu items and entry points are listed in
`tools/unity/README.md`.

**Detect success by the marker, not the exit code.**
Batch entry points have exited 0 on failure, and import-only runs exit 0 with compile errors
([unity-project-setup.md](unity-project-setup.md#batchmode-rules)).

**Read VRCFury build output from the log, not console type filters.**
Reflect over `UnityEditor.LogEntries` or tail `Editor.log` and grep the text.

## Headless or MCP

| Task | Use |
|---|---|
| Change Blender geometry, weights, bones, exports | Saved headless script with a checkpoint |
| Inspect a live Blender or Unity session, take screenshots | MCP |
| Unity work on a project that is closed | Batchmode with `-logFile` and sentinels |
| Unity work on a project open in the editor | MCP (batch fails on the project lock) |
| Renders, thumbnails, look sheets | A graphics-on editor: MCP, or batch without `-nographics` |
| Local performance preview | VRCFury editor test copy or `BuildStats.RunBatch -statsMode auto`. Check the output for the actual source and validate builds in SDK Builder ([build checks](vrcfury-scripting.md#verify-by-building)) |
| Publish an avatar | The user works in the VRChat SDK Builder ([upload-and-blueprints.md](upload-and-blueprints.md#publishing-in-the-sdk-builder)) |
| Unattended local work that needs an interactive editor | A script-launched editor for local work, using `Unity.exe -projectPath ... -executeMethod ... -logFile ...` without `-batchmode` |
| Unity work when the MCP server didn't start this session | `tools/mcp/unity_bridge.py` straight to the editor's bridge |

## Windows environment traps

**Windows PowerShell 5.1 has sharp edges for tooling.**
Under `Set-StrictMode`, reading an absent JSON property is a terminating error, so look it up
through `PSObject.Properties[name]`. Redirecting a native command's stderr (`2>$null`) wraps lines
in error records and flips `$?` even on exit 0. There is no ternary, `??` or `-AsHashtable`.
`Get-Content -Raw` decodes UTF-8 files without a BOM as ANSI, and `Tee-Object` writes UTF-16.
Variable names are case-insensitive: a `$Scenes` parameter silently replaced a per-project
`$scenes` list inside the loop. The repo's syntax check is
`powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/ps-syntax-check.ps1`.

**Poll a log another process appends to; don't tail-follow it.**
On Windows a `tail -F` monitor on a driver's log held the file, and the driver's `Add-Content`
then failed silently. Read it periodically from a remembered byte offset instead.

**Make completion markers unique per run.**
A wait on a fixed "RUN DONE" line in a report fired early because notes in the same file quoted
the marker. Put a run ID in the marker, or watch the tool's own log rather than a shared file.

**Make executable paths explicit.**
Auto-detection that scans Program Files misses Steam installs. Set `AVATAR_PIPELINE_BLENDER_EXE`
and `AVATAR_PIPELINE_UNITY_EXE`, or the profile's `blender_exe` and `unity_exe`, then run
`python tools/run.py doctor`.
