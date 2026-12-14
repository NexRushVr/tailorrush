# MCP bridges for Blender and Unity

MCP lets Claude drive a **live** editor session: inspect a scene, take renders, verify a fit,
wire a component. Destructive or repeatable work (fitting, weight transfer, exports, batch
imports) stays in saved headless scripts; see `tools/blender`, `tools/unity` and
[docs/playbooks/mcp-and-automation.md](../../docs/playbooks/mcp-and-automation.md).

- **Blender**: Blender's official MCP extension plus `blender_lab_bridge.py` from this folder.
- **Unity**: MCP for Unity, a Unity package plus a Python server installed with `uv`.
  `unity_bridge.py` talks directly to the editor when the server is unavailable.

## Blender: `blender_lab_bridge.py`

Blender's official MCP extension (Blender 5.1 and newer) runs a plain TCP server inside Blender
that speaks NUL-terminated JSON, not MCP. Claude Code speaks MCP over stdio. The bridge is the
missing half: a small stdio MCP server (Python standard library only) with one tool,
`execute_blender_code`, that forwards each call to the extension and returns its result, printed
output and errors as text.

### Requirements

- Blender 5.1 or newer.
- Python 3.10 or newer on `PATH` (`python --version`). The bridge uses the standard library.
- Claude Code.

### 1. Install the extension in Blender

Follow the instructions at <https://www.blender.org/lab/mcp-server/>. The extension comes from
the Blender Lab extensions repository, is listed as **MCP** (maintainer Blender Lab) and
requires Blender 5.1. Once installed it appears under Edit > Preferences > Add-ons as **MCP**.

### 2. Start its server

1. Edit > Preferences > System > Network: turn on **Allow Online Access**. The add-on refuses to
   start without it, even though it only listens on `localhost`.
2. Edit > Preferences > Add-ons > MCP:
   - **Host** `localhost` and **Port** `9876` are the defaults.
   - **Auto Start** (on by default) starts the server shortly after Blender launches. Otherwise
     press **Start MCP Bridge Server**. The panel then shows "Server is running".
   - **Log** prints every request and response status to Blender's system console.
3. After changing the port, stop and start the server, and check the panel: a session can keep
   listening on the old port until the server is restarted.

Headless Blender can serve too (no deferred responses in that mode):

```powershell
blender --online-mode --background D:\Work\scene.blend --command blender_mcp --port 9876
```

### 3. Register the bridge with Claude Code

From a clone of this repository:

```powershell
claude mcp add --transport stdio --scope user tailorrush-blender -- python <path to repo>/tools/mcp/blender_lab_bridge.py
```

- `--scope user` registers the bridge for every project. Omit it to use the current project only.
- If `python` is not Python 3 on your machine, use the launcher: `-- py -3 <path>/tools/mcp/blender_lab_bridge.py`.
- For a non-default port: `claude mcp add --transport stdio --scope user --env BLENDER_MCP_PORT=9877 tailorrush-blender -- python <path>/tools/mcp/blender_lab_bridge.py`.
- Restart Claude Code (or reconnect with `/mcp`) before `execute_blender_code` shows up.
  `claude mcp get tailorrush-blender` shows what was registered.
- TailorRush connects to Blender over loopback by default. `--allow-remote` opts into
  plaintext, unauthenticated TCP for the configured `BLENDER_MCP_HOST`. Use it only on a
  trusted LAN.

**Plugin installs.** The setup skill copies the bridge to a stable path before registering it.
If you maintain your own plugin, declare the server in `.mcp.json` at the plugin root or in
the manifest's `mcpServers` field. In the server's `args`, use Claude Code's plugin-root
substitution to locate `tools/mcp/blender_lab_bridge.py` inside the installed plugin.

Register exactly one Blender MCP server, whichever way you choose.

### 4. Check the connection

```powershell
python tools/mcp/blender_lab_bridge.py --check     # one trivial call: prints Blender's version and open file, or why it failed
python tools/mcp/blender_lab_bridge.py --help      # usage and environment variables; never connects
python tools/mcp/blender_lab_bridge.py --version
```

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `BLENDER_MCP_HOST` | `localhost` | Host the extension listens on. |
| `BLENDER_MCP_PORT` | `9876` | Must match the Port in the add-on preferences. |
| `BLENDER_MCP_CONNECT_TIMEOUT` | `10` | Seconds to wait for the TCP connection. |
| `BLENDER_MCP_TIMEOUT` | `300` | Seconds to wait for one call's reply. Raise it for long renders. |

Give them to Claude Code with `--env NAME=value` on `claude mcp add`, or in the `env` block of the
plugin declaration.

### Writing code for `execute_blender_code`

- The code runs inside the live session with `bpy` available, and state persists between calls.
  Prefer small steps.
- Return data by assigning a **dict** to `result`, for example
  `result = {"objects": [o.name for o in bpy.data.objects]}`. Anything other than a dict is an
  error in extension 1.0.0. `print()` output comes back under `[stdout]`.
- `strict_json` (default false): false turns values JSON cannot hold into their `repr()`, true
  fails instead. Use true in tool code you control.
- Work that finishes later (a render started with `INVOKE_DEFAULT`): define
  `check_is_finished()` returning `None` while pending and a dict when done. The extension keeps
  the connection open for up to an hour in a GUI session; raise `BLENDER_MCP_TIMEOUT` to wait
  that long.
- The extension blocks `sys.exit()`, `bpy.ops.wm.quit_blender`, `wm.read_factory_settings`,
  `wm.read_factory_userpref` and `wm.read_userpref`.
- Requests run on Blender's main thread. While someone is sculpting, in an edit-mode tool or in a
  modal dialog, replies wait: ask them to return to Object mode and leave Blender idle.
- One connection at a time. Make calls one after another, never from parallel agents.
- Keep printed text ASCII; Windows consoles choke on other characters.
- A `.blend` saved by a newer Blender does not open in an older one. Do not save pipeline base
  files from a newer interactive build than the headless pipeline uses.

### Port 9876: the official extension vs the third-party `blender-mcp` add-on

The community `blender-mcp` add-on (with its `uvx blender-mcp` server) also listens on port 9876
by default, but speaks a different protocol: bare JSON with no terminator and no `strict_json`.
The port accepts connections either way, so the failure looks like a broken Blender:

- the community client talking to the official extension reports
  **"Incomplete JSON response received"**;
- this bridge talking to the community add-on gets no reply and times out with
  "something else owns the port".

**Run only one.** Enable exactly one of the two add-ons in Blender and register exactly one
matching server in Claude Code (`claude mcp list`, `claude mcp remove <name>`). If you really
need both, move one to another port in its preferences and point its client there. On Blender
older than 5.1 the community add-on is the only choice, and this bridge is not used.

### Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Cannot reach Blender's MCP add-on at localhost:9876` | Blender is not running, the server is not started, Allow Online Access is off, or the port differs. |
| `Timed out after 300s ... something else owns the port` | The community add-on holds the port (see above), or the code is slow: raise `BLENDER_MCP_TIMEOUT`. |
| `The result variable must be a dict` | Wrap the value: `result = {"value": value}`. |
| `... without the required 'strict_json' boolean key` | A client other than this bridge is talking to the official extension. |
| The tool is missing in Claude Code | Restart Claude Code or use `/mcp`; check `claude mcp get tailorrush-blender`. |
| Non-ASCII names arrive garbled in Blender | An old copy of the bridge read stdin with the ANSI code page. This version reads UTF-8. |

## Unity: MCP for Unity

MCP for Unity (CoplayDev, MIT) has two halves that must match:

- the Unity package `com.coplaydev.unity-mcp` ("MCP for Unity") inside each project, and
- the Python server `mcpforunityserver`, installed once as a uv tool
  (install [uv](https://docs.astral.sh/uv/) first).

**Install.** Pick the latest stable tag `vX.Y.Z` of the package repository
(`git ls-remote --tags https://github.com/CoplayDev/unity-mcp.git`, sorted with `sort -V`
because `v10` sorts before `v9` as plain text). Then:

1. Unity: Window > Package Manager > + > Add package from git URL:
   `https://github.com/CoplayDev/unity-mcp.git?path=/MCPForUnity#vX.Y.Z` (needs git on `PATH`).
   Add it to the base project you clone from, so every clone can be driven live.
2. Claude Code, with the same version, installed once as a uv tool:

   ```powershell
   uv tool install mcpforunityserver==X.Y.Z
   claude mcp add --transport stdio --scope user UnityMCP -- (Join-Path $env:USERPROFILE '.local\bin\mcp-for-unity.exe')
   ```

   `uv tool dir --bin` prints the folder the executable lands in if it differs. Launching the
   server with `uvx --from mcpforunityserver==X.Y.Z mcp-for-unity` also works, but `uvx` keeps a
   resident `uv.exe` parent next to every running server and can accumulate cached
   environments across launches. Window > MCP for Unity
   in the editor can also set up the Claude Code registration.

**Keep the pair matched.** The package tag and the server version should be the same stable
release; skew can work for a while, but matched pairs avoid silent tool-schema drift. A changed
server version takes effect in the next Claude Code session. If you launch through `uvx`, never
add `--offline` to its arguments: with an incomplete cache the server starts and exposes no
tools. Change registrations with `claude mcp` commands, not by editing `~/.claude.json`: several
live sessions rewrite that file.

**Do not update an embedded copy through the Package Manager UI.** When
`Packages/com.coplaydev.unity-mcp/` is a folder inside the project (embedded: copied in, or
installed from a VPM listing), it shadows any git URL in the manifest. Package Manager's Update
then re-clones for nothing and has hung the editor in a modal "Registering packages..." dialog
that ignored Cancel. Update by hand instead:

```powershell
# With Unity closed, choose a new staging folder and pin the same release for package and server.
$stage = Join-Path $env:TEMP ("unity-mcp-" + [guid]::NewGuid())
git clone --depth 1 --branch vX.Y.Z https://github.com/CoplayDev/unity-mcp.git "$stage"
uv tool install mcpforunityserver==X.Y.Z --force
```

Check the embedded package folder and its parents for links or junctions before changing
anything. Keep the old package in a dated backup folder outside the project, then copy
the contents of `$stage\MCPForUnity` into a new, empty
`Packages/com.coplaydev.unity-mcp/` folder. The old package stays available for rollback.

Then start Unity and a new Claude Code session. If the project's `vpm-manifest.json` still lists
the package at an older version, a VCC/ALCOM resolve may put that version back; use one install
method per project.

The package can sync its own operator skill into `~/.claude/skills`. Treat that folder as managed
and keep avatar-specific instructions in this plugin's skills. `execute_code` conventions, modal
dialogs that freeze the bridge, and when to prefer batch mode are in
[docs/playbooks/mcp-and-automation.md](../../docs/playbooks/mcp-and-automation.md).

### Talking to the editor without the server: `unity_bridge.py`

When the MCP for Unity server times out at the start of a Claude Code session, its tools never
appear in that session, even after the editor reconnects. The editor side of the bridge keeps
listening, and `unity_bridge.py` (Python standard library only) talks to it directly:

```powershell
python tools/mcp/unity_bridge.py port --project D:\VRChatProjects\MyAvatar
python tools/mcp/unity_bridge.py exec --project D:\VRChatProjects\MyAvatar "return UnityEngine.Application.dataPath;"
python tools/mcp/unity_bridge.py exec --port 6401 @snippet.cs
python tools/mcp/unity_bridge.py console --project D:\VRChatProjects\MyAvatar --filter "[AVATAR_PIPELINE]"
```

- Protocol (observed with MCP for Unity 10.2.0): a `WELCOME UNITY-MCP 1 FRAMING=1` line, then
  8-byte big-endian length frames of UTF-8 JSON in both directions.
- Each editor writes its port to `~/.unity-mcp/unity-mcp-port-<hash>.json` together with its
  project path; `--project` picks the newest file for that project. The files are never cleaned
  up, so a stale one can name a port nobody listens on; the client then says so.
- The bridge cuts every command at 30 s while the C# keeps running in the editor. Start long
  work with a call that returns at once, then poll.
- Safety checks stay on unless you pass `--unsafe`; with them on, calls such as
  `AssetDatabase.DeleteAsset` are refused. Put deletions in reviewed editor scripts instead.
- The code is a method body compiled as C# 6: `return` a string, fully qualify types, write
  `UnityEngine.Object`.
