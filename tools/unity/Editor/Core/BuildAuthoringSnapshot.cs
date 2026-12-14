// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline
{
    /// <summary>
    /// Preserves material and shader-cache files changed by a local build test.
    /// Restore reports any on-disk scene changes for review.
    /// </summary>
    internal sealed class BuildAuthoringSnapshot
    {
        const string LockCache = "Assets/_LockedShaderCache";

        readonly Dictionary<string, byte[]> files = new Dictionary<string, byte[]>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string, byte[]> scenes = new Dictionary<string, byte[]>(StringComparer.OrdinalIgnoreCase);
        readonly HashSet<string> cacheEntries = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        public static BuildAuthoringSnapshot Take()
        {
            var snap = new BuildAuthoringSnapshot();
            foreach (var guid in AssetDatabase.FindAssets("t:Material", new[] { "Assets" }))
            {
                var path = AssetDatabase.GUIDToAssetPath(guid);
                if (path.EndsWith(".mat", StringComparison.OrdinalIgnoreCase)) snap.Add(path);
            }
            snap.Add("Thry/presets_known_materials.txt");
            if (Directory.Exists("Assets"))
                foreach (var p in Directory.GetFiles("Assets", "presets_known_materials.txt", SearchOption.AllDirectories)) snap.Add(p);
            if (Directory.Exists(LockCache))
            {
                foreach (var p in Directory.GetFiles(LockCache, "*.thrylock", SearchOption.AllDirectories)) snap.Add(p);
                foreach (var e in Directory.GetFileSystemEntries(LockCache)) snap.cacheEntries.Add(Path.GetFileName(e));
            }
            for (int i = 0; i < SceneManager.sceneCount; i++)
            {
                var path = SceneManager.GetSceneAt(i).path;
                if (!string.IsNullOrEmpty(path) && File.Exists(path)) snap.scenes[path] = File.ReadAllBytes(path);
            }
            return snap;
        }

        void Add(string path)
        {
            path = path.Replace('\\', '/');
            if (File.Exists(path) && !files.ContainsKey(path)) files[path] = File.ReadAllBytes(path);
        }

        /// <summary>Puts the snapshot back. Returns a one-line summary; never throws.</summary>
        public string Restore()
        {
            if (Application.isPlaying) return "not restored: the editor is in play mode";
            int restored = 0, removed = 0;
            var problems = new List<string>();
            var reimport = new List<string>();
            foreach (var kv in files)
            {
                try
                {
                    if (File.Exists(kv.Key) && File.ReadAllBytes(kv.Key).SequenceEqual(kv.Value)) continue;
                    File.WriteAllBytes(kv.Key, kv.Value);
                    restored++;
                    if (kv.Key.EndsWith(".mat", StringComparison.OrdinalIgnoreCase)) reimport.Add(kv.Key);
                }
                catch (Exception e) { problems.Add(kv.Key + ": " + e.Message); }
            }
            foreach (var path in reimport)
            {
                AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceUpdate);
                var m = AssetDatabase.LoadAssetAtPath<Material>(path);
                // bytes are back but the loaded object can still report the lock: import once more
                if (m != null && m.shader != null && m.shader.name.StartsWith("Hidden/Locked/", StringComparison.Ordinal)
                    && !Encoding.UTF8.GetString(files[path]).Contains("Hidden/Locked"))
                    AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceUpdate);
            }
            if (Directory.Exists(LockCache))
            {
                foreach (var e in Directory.GetFileSystemEntries(LockCache))
                {
                    var name = Path.GetFileName(e);
                    if (name.EndsWith(".meta", StringComparison.OrdinalIgnoreCase) || cacheEntries.Contains(name)) continue;
                    if (AssetDatabase.DeleteAsset(LockCache + "/" + name)) removed++;
                    else problems.Add("could not remove " + LockCache + "/" + name);
                }
            }
            var changedScenes = new List<string>();
            foreach (var kv in scenes)
                if (File.Exists(kv.Key) && !File.ReadAllBytes(kv.Key).SequenceEqual(kv.Value)) changedScenes.Add(kv.Key);

            var summary = "authoring files: " + restored + " of " + files.Count + " restored, " + removed + " new lock-cache entries removed";
            if (changedScenes.Count > 0) summary += "; scene changed on disk during the build (not restored, check git diff): " + string.Join(", ", changedScenes.ToArray());
            if (problems.Count > 0) summary += "; problems: " + string.Join("; ", problems.ToArray());
            return summary;
        }
    }
}
