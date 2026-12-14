---
name: unlock-mats
description: Unlock Poiyomi/Thry-locked materials in the connected Unity project before any material work. Use at the start of every material-editing session and again after any play-mode session, VRCFury test build, SDK build check or upload (all of them lock materials silently, including when the user enters play mode between your calls). Triggers - "unlock materials", "unlock mats", material edits that silently do nothing, a decal or feature rendering in a way the settings can't explain, or starting any Poiyomi material configuration.
---

# Reverse Thry shader optimization

Use the installed Thry shader optimizer on editable project materials tied to the user's
licensed shader installation.

Locked Poiyomi materials **silently ignore edits**. The locked shader bakes every
value and strips disabled features; only properties tagged `<Property>Animated`
stay live. Editing a locked material produces plausible but impossible renders
(for example a decal config on a locked head material painting the whole face,
because the lock-time state is what actually renders). That kind of bug burns a
full debug cycle, so check the lock state first.

Uses the Thry optimizer bundled with Poiyomi Toon. Needs Unity MCP (`execute_code`),
or a closed project for
the headless variant. Read `${CLAUDE_PLUGIN_ROOT}/docs/playbooks/poiyomi-materials.md`
("Lock state") for the wider trap list.

## Doctrine

1. **Run this at the start of every material-editing session**, and **again after
   any play-mode session, VRCFury "Build an Editor Test Copy", SDK build check or
   upload**, whether you or the user triggered it. All of them lock materials with
   no signal.
2. Inside long sessions, guard each material edit: a material is locked when
   `mat.shader.name.StartsWith("Hidden/Locked/")` (every generated shader has that
   name) or its shader lives under `Assets/_LockedShaderCache/` (a cheap extra check)
   -> run this skill first.
3. **Leave materials unlocked at rest.** Uploads re-lock automatically, so staying
   unlocked costs nothing and keeps edits honest.
4. **Never unlock everything blindly** (and don't press "Unlock All" in Thry's
   Material Lock Manager). Two filters decide:
   - **Keep-locked list.** Materials the project keeps locked on purpose (a locked set
     ported from another avatar together with its generated shaders, generated
     colorways) are listed in `Assets/AvatarPipeline/keep-locked.txt`: one
     project-relative path prefix per line, `#` for comments. Ask the user before
     adding to it.
   - **The original shader must resolve by GUID.** Thry looks the original shader up
     by the `OriginalShaderGUID` tag, then by name, then guesses. When the GUID isn't
     installed, an unlock moves the material to whatever shader has that name here,
     possibly another Poiyomi version. Those are reported and skipped.
   - Apply the same GUID check to shaders under "Old Versions".
5. **After unlocking purchased materials, look at the texture report.** Unlock
   restores the textures Thry stashed at lock time (`_stripped_tex_*` tags). A vendor
   who changed a texture after locking gets the old one back: in one case a hair matcap,
   which changed the hair colour. Compare against the committed locked `.mat` and a
   render of the locked look before continuing.

## Run it

**With the pipeline's editor scripts installed** (`Assets/Editor/AvatarPipeline/`), one
call does everything below, including the texture report:

```csharp
return AvatarPipeline.PoiyomiUnlock.Run();               // every material under Assets/
// return AvatarPipeline.PoiyomiUnlock.Run("MyAvatar");  // only that avatar root's materials
// return AvatarPipeline.PoiyomiUnlock.Run(null, false); // report only, change nothing
```

Menus: `Tools/Avatar Pipeline/Materials/Unlock Poiyomi Materials` and
`Tools/Avatar Pipeline/Materials/Report Locked Materials`.

**Headless**, when an editor's MCP bridge won't come back after an upload: close that
editor, then

```powershell
& "<Unity.exe>" -batchmode -projectPath <project> -executeMethod AvatarPipeline.PoiyomiUnlock.RunBatch -logFile unlock.log
```

(`-unlockRoot "MyAvatar"` limits it to one root and opens `-scene Assets/<path>.unity` to find
it, else the profile's main scene; `-reportOnly` changes nothing). Read the
`[AVATAR_PIPELINE] DONE` line in the log.

**Without the pipeline scripts**, paste this into `execute_code`. It compiles under
CodeDom C# 6 (no string interpolation, no local functions, no tuples, no `out var`):

```csharp
if (UnityEngine.Application.isPlaying) return "ABORT: exit play mode first";
System.Type thry = null;
foreach (var asm in System.AppDomain.CurrentDomain.GetAssemblies()) {
  foreach (var tn in new string[] { "Thry.ThryEditor.ShaderOptimizer", "Thry.ShaderOptimizer" }) {
    var tt = asm.GetType(tn);
    if (tt != null) { thry = tt; break; }
  }
  if (thry != null) break;
}
if (thry == null) return "Thry ShaderOptimizer not found (is Poiyomi installed?)";
System.Reflection.MethodInfo method = null;
foreach (var mi in thry.GetMethods())
  if (mi.Name == "SetLockedForAllMaterials" && mi.GetParameters().Length == 6) method = mi;
if (method == null) return "SetLockedForAllMaterials(6 parameters) not found on " + thry.FullName + "; adapt the call";
var keep = new System.Collections.Generic.List<string>();
var keepFile = "Assets/AvatarPipeline/keep-locked.txt";
if (System.IO.File.Exists(keepFile))
  foreach (var raw in System.IO.File.ReadAllLines(keepFile)) {
    var line = raw.Trim().Replace('\\', '/');
    if (line.Length > 0 && !line.StartsWith("#")) keep.Add(line);
  }
var list = new System.Collections.Generic.List<Material>();
var before = new System.Collections.Generic.Dictionary<Material, System.Collections.Generic.Dictionary<string, Texture>>();
var skipped = new System.Collections.Generic.List<string>();
foreach (var g in UnityEditor.AssetDatabase.FindAssets("t:Material", new string[] { "Assets" })) {
  var p = UnityEditor.AssetDatabase.GUIDToAssetPath(g);
  var m = UnityEditor.AssetDatabase.LoadAssetAtPath<Material>(p);
  if (m == null || m.shader == null) continue;
  var shaderPath = UnityEditor.AssetDatabase.GetAssetPath(m.shader) ?? "";
  bool locked = m.shader.name.StartsWith("Hidden/Locked/") || shaderPath.StartsWith("Assets/_LockedShaderCache/")
    || (m.shader.name == "Hidden/InternalErrorShader" && m.GetTag("AllLockedGUIDS", false, "").Length > 0);
  if (!locked) continue;
  bool kept = false;
  foreach (var k in keep) if (p.StartsWith(k, System.StringComparison.OrdinalIgnoreCase)) kept = true;
  if (kept) { skipped.Add("kept " + p); continue; }
  var guid = m.GetTag("OriginalShaderGUID", false, "");
  var guidPath = guid.Length == 0 ? "" : UnityEditor.AssetDatabase.GUIDToAssetPath(guid);
  if (guidPath.Length == 0 || UnityEditor.AssetDatabase.LoadAssetAtPath<Shader>(guidPath) == null) {
    skipped.Add("original GUID not installed, would retarget to '" + m.GetTag("OriginalShader", false, "") + "': " + p);
    continue;
  }
  var tex = new System.Collections.Generic.Dictionary<string, Texture>();
  foreach (var prop in m.GetTexturePropertyNames())
    if (m.HasProperty(prop) && m.GetTexture(prop) != null) tex[prop] = m.GetTexture(prop);
  before[m] = tex;
  list.Add(m);
}
// (materials, lockState 0 = unlock, showProgressbar, showDialog, allowCancel, materialProperty)
method.Invoke(null, new object[] { list, 0, true, false, false, null });
UnityEditor.AssetDatabase.SaveAssets();
int still = 0;
var changed = new System.Collections.Generic.List<string>();
foreach (var m in list) {
  if (m.shader.name.StartsWith("Hidden/Locked/")) { still++; continue; }
  foreach (var kv in before[m]) {
    var now = m.HasProperty(kv.Key) ? m.GetTexture(kv.Key) : null;
    if (now != kv.Value) changed.Add(m.name + "." + kv.Key + ": " + kv.Value.name + " -> " + (now == null ? "none" : now.name));
  }
}
return "unlocked " + (list.Count - still) + " (failed: " + still + "); skipped " + skipped.Count
  + " [" + string.Join("; ", skipped.ToArray()) + "]; texture changes " + changed.Count
  + " [" + string.Join("; ", changed.ToArray()) + "]";
```

Report the numbers to the user. `failed > 0` means an unlock genuinely broke; inspect
that material's `OriginalShaderGUID` before continuing. A "would retarget" material is
only unlocked when the user wants it moved to the installed shader: do it for that
material alone and compare renders before and after.

## Scope variants

- **Avatar only** (faster): `AvatarPipeline.PoiyomiUnlock.Run("MyAvatar")`, or in the
  snippet replace the `FindAssets` loop with the avatar's renderers,
  `foreach (var r in root.GetComponentsInChildren<Renderer>(true)) foreach (var m in r.sharedMaterials) ...`,
  keeping the same filters.
- **Detection only** (no changes): `AvatarPipeline.PoiyomiUnlock.Run(null, false)`, or
  run the snippet's loop and return the list without invoking the unlock. Use it when
  you only need to know whether a play session or test build happened.

## After a build check or upload

The SDK build locks the material assets themselves and leaves new folders in
`Assets/_LockedShaderCache`. In a project under local git whose materials were unlocked
and committed before the build, put back only what the build touched and remove the
cache folders it created:

```powershell
git -C <project> status --short -- "*.mat" Assets/_LockedShaderCache
git -C <project> restore -- <each .mat the build locked>
git -C <project> clean -fdq -- Assets/_LockedShaderCache
```

Never restore a material that has your own uncommitted edits; run the unlock for those
instead. Save the scene before a build check: a material that wasn't in the saved
scene's dependencies yet was locked in place by one.

## Related facts

- The lock survives in the material's `stringTagMap`: `OriginalShader`,
  `OriginalShaderGUID`, `AllLockedGUIDS`, `OriginalKeywords` (the authoritative
  keyword list on a locked material; `m_ValidKeywords` is empty while locked) and
  `_stripped_tex_<property>` (textures moved out of their slots at lock time).
- Disk check without Unity: search the `.mat` file for `AllLockedGUIDS`. The shader
  GUID line is not reliable because locked shaders use generated GUIDs.
- A locked material whose generated shader was deleted shows the error shader and
  still has `AllLockedGUIDS`; unlocking it (GUID permitting) is the recovery.
- Unlock materials before upgrading Poiyomi Toon while their original shader
  GUIDs still resolve. Verify their appearance and textures after the upgrade.
