// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Filtered unlock of Poiyomi / Thry-locked materials, the scripted form of the unlock-mats
    /// skill. Calls the Thry shader optimizer bundled with Poiyomi Toon.
    ///
    /// Locked = the shader is named "Hidden/Locked/..." (every generated shader is), or lives in
    /// Assets/_LockedShaderCache/, or the material shows the error shader but still carries
    /// Thry's AllLockedGUIDS tag (its generated shader was deleted).
    ///
    /// A locked material is unlocked only when
    ///   * it is not on the keep-locked list (Assets/AvatarPipeline/keep-locked.txt: one
    ///     project-relative path prefix per line, '#' comments), and
    ///   * its OriginalShaderGUID tag resolves to a shader in this project. Thry resolves the
    ///     GUID first, then the shader name, then guesses, so a ported set whose original GUID is
    ///     missing would be retargeted to whatever shader has that name here (possibly another
    ///     version). Those are reported, never unlocked.
    /// Materials using an "Old Versions" shader follow the same GUID check.
    ///
    /// After unlocking, every texture slot that held a texture before and holds a different one
    /// now is reported: unlock restores the textures Thry stashed in _stripped_tex_* tags at lock
    /// time, which can undo a texture change made after locking.
    /// </summary>
    public static class PoiyomiUnlock
    {
        public const string KeepLockedFile = "Assets/AvatarPipeline/keep-locked.txt";
        const string Tag = OutfitPipeline.SENTINEL_PREFIX + " unlock:";

        [MenuItem("Tools/Avatar Pipeline/Materials/Report Locked Materials")]
        static void ReportMenu() { Run(null, false); }

        [MenuItem("Tools/Avatar Pipeline/Materials/Unlock Poiyomi Materials")]
        static void UnlockMenu() { Run(null, true); }

        /// <summary>
        /// -executeMethod AvatarPipeline.PoiyomiUnlock.RunBatch [-unlockRoot "name" [-scene path]] [-reportOnly]
        /// For an editor whose MCP bridge won't come back: close it and run this headless.
        /// Without -unlockRoot no scene is needed (every material under Assets/). With it, the
        /// root is looked up in -scene, else the args file's scene_path, else the active
        /// profile's unity_main_scene (a batch editor starts with an empty scene).
        /// </summary>
        public static void RunBatch()
        {
            bool ok = false;
            try
            {
                var rootName = CommandLine("-unlockRoot");
                if (!string.IsNullOrEmpty(rootName))
                {
                    var scenePath = CommandLine("-scene");
                    if (string.IsNullOrEmpty(scenePath)) scenePath = OutfitPipeline.ConfiguredScene(OutfitPipeline.TryLoadArgs());
                    if (string.IsNullOrEmpty(scenePath) && Application.isBatchMode)
                        throw new InvalidOperationException("-unlockRoot needs a scene: pass -scene Assets/<path>.unity " +
                                                            "(no args file or active profile names one)");
                    OutfitPipeline.OpenSceneIfNeeded(scenePath);
                }
                var result = Run(rootName, !HasFlag("-reportOnly"));
                ok = !result.StartsWith("ERROR", StringComparison.Ordinal);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError("unlock: " + e.Message);
            }
            if (Application.isBatchMode) EditorApplication.Exit(ok ? 0 : 1);
        }

        /// <summary>True when Thry has locked this material (see the class summary).</summary>
        public static bool IsLocked(Material m)
        {
            if (m == null || m.shader == null) return false;
            if (m.shader.name.StartsWith("Hidden/Locked/", StringComparison.Ordinal)) return true;
            var path = AssetDatabase.GetAssetPath(m.shader);
            if (!string.IsNullOrEmpty(path) && path.StartsWith("Assets/_LockedShaderCache/", StringComparison.Ordinal)) return true;
            return m.shader.name == "Hidden/InternalErrorShader" && !string.IsNullOrEmpty(m.GetTag("AllLockedGUIDS", false, ""));
        }

        /// <summary>
        /// rootName null or empty = every material under Assets/; otherwise the materials on that
        /// avatar root's renderers. unlock false = report only. Safe over Unity MCP; returns a
        /// one-line summary and logs one line per material plus the DONE sentinel.
        /// </summary>
        public static string Run(string rootName = null, bool unlock = true)
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                return Fail("exit play mode first (play mode and VRCFury test copies lock materials again)");

            var candidates = new List<Material>();
            if (string.IsNullOrEmpty(rootName))
            {
                foreach (var guid in AssetDatabase.FindAssets("t:Material", new[] { "Assets" }))
                {
                    var m = AssetDatabase.LoadAssetAtPath<Material>(AssetDatabase.GUIDToAssetPath(guid));
                    if (m != null) candidates.Add(m);
                }
            }
            else
            {
                GameObject root;
                try { root = AvatarRoots.Require(rootName, allowSelection: false); }
                catch (Exception e) { return Fail(e.Message); }
                foreach (var r in root.GetComponentsInChildren<Renderer>(true))
                    foreach (var m in r.sharedMaterials)
                        if (m != null && !candidates.Contains(m)
                            && AssetDatabase.GetAssetPath(m).StartsWith("Assets/", StringComparison.Ordinal))
                            candidates.Add(m);
            }

            var keep = KeepLockedPrefixes();
            var toUnlock = new List<Material>();
            int kept = 0, retarget = 0, unresolved = 0, locked = 0;
            foreach (var m in candidates)
            {
                if (!IsLocked(m)) continue;
                locked++;
                string path = AssetDatabase.GetAssetPath(m);
                if (keep.Any(p => path.StartsWith(p, StringComparison.OrdinalIgnoreCase)))
                {
                    kept++;
                    Debug.Log($"{Tag} kept locked (keep-locked list): {path}");
                    continue;
                }
                string guid = m.GetTag("OriginalShaderGUID", false, "");
                string guidPath = string.IsNullOrEmpty(guid) ? "" : AssetDatabase.GUIDToAssetPath(guid);
                if (!string.IsNullOrEmpty(guidPath) && AssetDatabase.LoadAssetAtPath<Shader>(guidPath) != null)
                {
                    toUnlock.Add(m);
                    continue;
                }
                string original = m.GetTag("OriginalShader", false, "");
                if (!string.IsNullOrEmpty(original) && Shader.Find(original) != null)
                {
                    retarget++;
                    Debug.LogWarning($"{Tag} WARN not unlocked, would retarget: {path} was locked from a shader that isn't " +
                                     $"installed (GUID {guid}); unlocking would move it to whatever '{original}' is here. " +
                                     "Unlock it by hand only if you mean that, and compare renders");
                }
                else
                {
                    unresolved++;
                    Debug.LogWarning($"{Tag} WARN not unlocked, original shader not found: {path} ('{original}', GUID {guid})");
                }
            }

            int failed = 0, textureChanges = 0;
            if (unlock && toUnlock.Count > 0)
            {
                var thry = VrcReflection.FindType("Thry.ThryEditor.ShaderOptimizer") ?? VrcReflection.FindType("Thry.ShaderOptimizer");
                if (thry == null) return Fail("Thry ShaderOptimizer not found (is Poiyomi installed?)");
                var method = thry.GetMethods(BindingFlags.Public | BindingFlags.Static)
                    .FirstOrDefault(mi => mi.Name == "SetLockedForAllMaterials" && mi.GetParameters().Length == 6);
                if (method == null) return Fail("Thry's SetLockedForAllMaterials(6 parameters) not found on " + thry.FullName + "; adapt the call");

                var before = toUnlock.ToDictionary(m => m, Textures);
                // (materials, lockState 0 = unlock, progress bar, dialog, allow cancel, material property)
                method.Invoke(null, new object[] { toUnlock, 0, !Application.isBatchMode, false, false, null });
                AssetDatabase.SaveAssets();

                foreach (var m in toUnlock)
                {
                    string path = AssetDatabase.GetAssetPath(m);
                    if (IsLocked(m))
                    {
                        failed++;
                        Debug.LogWarning($"{Tag} WARN still locked after unlock: {path}; check its OriginalShaderGUID");
                        continue;
                    }
                    var after = Textures(m);
                    foreach (var kv in before[m])
                    {
                        Texture now;
                        after.TryGetValue(kv.Key, out now);
                        if (now == kv.Value) continue;
                        textureChanges++;
                        Debug.LogWarning($"{Tag} WARN texture changed on unlock: {path} {kv.Key} '{kv.Value.name}' -> " +
                                         $"'{(now == null ? "none" : now.name)}' (unlock restores the pre-lock texture; compare with the locked file and a render)");
                    }
                    Debug.Log($"{Tag} unlocked {path} -> {m.shader.name}");
                }
            }
            else
            {
                foreach (var m in toUnlock) Debug.Log($"{Tag} {(unlock ? "nothing to do for" : "would unlock")} {AssetDatabase.GetAssetPath(m)}");
            }

            var done = new JsonObj();
            done.Set("entry", "PoiyomiUnlock");
            done.Set("scope", string.IsNullOrEmpty(rootName) ? "project" : rootName);
            done.Set("unlock", unlock);
            done.Set("locked", locked);
            done.Set("unlocked", unlock ? toUnlock.Count - failed : 0);
            done.Set("would_unlock", unlock ? 0 : toUnlock.Count);
            done.Set("failed", failed);
            done.Set("kept", kept);
            done.Set("would_retarget", retarget);
            done.Set("unresolved", unresolved);
            done.Set("texture_changes", textureChanges);
            OutfitPipeline.LogDone(done);
            return (unlock ? $"unlocked {toUnlock.Count - failed}" : $"would unlock {toUnlock.Count}")
                + $" of {locked} locked (failed {failed}, kept {kept}, would retarget {retarget}, unresolved {unresolved}, "
                + $"texture changes {textureChanges})";
        }

        static Dictionary<string, Texture> Textures(Material m)
        {
            var result = new Dictionary<string, Texture>();
            foreach (var prop in m.GetTexturePropertyNames())
            {
                if (!m.HasProperty(prop)) continue;
                var t = m.GetTexture(prop);
                if (t != null) result[prop] = t;
            }
            return result;
        }

        static List<string> KeepLockedPrefixes()
        {
            var result = new List<string>();
            if (!File.Exists(KeepLockedFile)) return result;
            foreach (var raw in File.ReadAllLines(KeepLockedFile))
            {
                var line = raw.Trim().Replace('\\', '/');
                if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal)) continue;
                result.Add(line);
            }
            return result;
        }

        static string CommandLine(string flag)
        {
            var args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase)) return args[i + 1];
            return null;
        }

        static bool HasFlag(string flag)
        {
            return Environment.GetCommandLineArgs().Any(a => string.Equals(a, flag, StringComparison.OrdinalIgnoreCase));
        }

        static string Fail(string message)
        {
            OutfitPipeline.LogError("unlock: " + message);
            return "ERROR: " + message;
        }
    }
}
