// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Blueprint id rules for derived roots. Two roots that carry the same id publish
    /// over each other, so every id that is pinned, restored or captured goes through
    /// these checks. The only allowed sharing is a declared cross-platform pair: a
    /// mobile variant with platform_pair_of = &lt;PC root&gt; uses that root's id.
    /// </summary>
    public static class BlueprintGuard
    {
        const string Tool = "blueprint";

        public static bool IsValidFormat(string id)
        {
            return !string.IsNullOrEmpty(id) && id.StartsWith("avtr_", StringComparison.Ordinal) && id.Length > 10;
        }

        /// <summary>Root names allowed to carry the same id as <paramref name="name"/> (itself included).</summary>
        internal static HashSet<string> PairGroup(VariantSpec spec, string name)
        {
            var group = new HashSet<string>(StringComparer.Ordinal) { name };
            if (spec == null) return group;
            var self = spec.Find(name);
            string pcName = self != null && !string.IsNullOrEmpty(self.platform_pair_of) ? self.platform_pair_of : name;
            group.Add(pcName);
            foreach (var v in spec.variants)
                if (v.platform_pair_of == pcName) group.Add(v.name);
            return group;
        }

        /// <summary>
        /// The id of a pair target (a variant or the main root): the spec value when set,
        /// otherwise whatever the scene root carries. Empty when neither has one.
        /// </summary>
        internal static string PairIdFor(VariantSpec spec, string pairName, Scene scene, out string error)
        {
            error = null;
            string specId = "";
            var pairVariant = spec.Find(pairName);
            if (pairVariant != null) specId = VariantSpecIO.NormalizeId(pairVariant.blueprint_id);

            string sceneId = "";
            var roots = SceneAvatars.Named(scene, pairName);
            if (roots.Count > 1)
            {
                error = roots.Count + " avatar roots are named '" + pairName + "'";
                return "";
            }
            if (roots.Count == 1) sceneId = VariantSpecIO.NormalizeId(SceneAvatars.GetBlueprintId(roots[0]));

            if (specId != "" && sceneId != "" && specId != sceneId)
            {
                error = "platform pair '" + pairName + "' has id " + specId + " in the spec but " + sceneId + " in the scene";
                return "";
            }
            return specId != "" ? specId : sceneId;
        }

        /// <summary>
        /// Everything other than the owner's pair group that carries <paramref name="id"/>:
        /// scene avatar roots (minus <paramref name="ignoreRoots"/>) and spec entries.
        /// </summary>
        internal static List<string> FindConflicts(string id, string ownerName, VariantSpec spec, Scene scene, ICollection<GameObject> ignoreRoots)
        {
            var conflicts = new List<string>();
            if (string.IsNullOrEmpty(id)) return conflicts;
            var group = PairGroup(spec, ownerName);

            foreach (var root in SceneAvatars.AllRoots(scene))
            {
                if (ignoreRoots != null && ignoreRoots.Contains(root)) continue;
                if (VariantSpecIO.NormalizeId(SceneAvatars.GetBlueprintId(root)) != id) continue;
                if (group.Contains(root.name)) continue;
                string hint = root.name.StartsWith(SceneAvatars.TestCopyPrefix, StringComparison.Ordinal) || root.name.EndsWith("(Clone)", StringComparison.Ordinal)
                    ? " (a leftover editor build copy: delete it)"
                    : "";
                conflicts.Add("scene root '" + root.name + "'" + hint);
            }
            if (spec != null)
            {
                foreach (var v in spec.variants)
                {
                    if (group.Contains(v.name)) continue;
                    if (VariantSpecIO.NormalizeId(v.blueprint_id) == id) conflicts.Add("spec variant '" + v.name + "'");
                }
            }
            return conflicts;
        }

        [MenuItem(VariantsPaths.MenuRoot + "Capture Blueprint IDs From Scene", false, 21)]
        static void CaptureMenu()
        {
            CaptureFromScene();
        }

        /// <summary>
        /// Copies ids that variant roots carry in the scene (for example after a manual
        /// Build and Publish from the SDK panel) into variants.json when the spec has none.
        /// Conflicts are reported, never overwritten. Safe over Unity MCP.
        /// </summary>
        public static string CaptureFromScene(string specPath = null)
        {
            specPath = VariantSpecIO.ResolvePath(specPath);
            var errors = new List<string>();
            var warnings = new List<string>();
            var spec = VariantSpecIO.Load(specPath, errors, warnings);
            foreach (var w in warnings) VariantsLog.Warn(Tool, w);
            if (spec == null || errors.Count > 0)
            {
                foreach (var e in errors) VariantsLog.Error(Tool, e);
                VariantsLog.Fail(Tool, "cannot capture: " + specPath + " has errors");
                return "ERROR: " + specPath + " has errors (see console)";
            }

            var scene = SceneManager.GetActiveScene();
            var captured = new List<string>();
            int problems = 0;
            foreach (var v in spec.variants)
            {
                var roots = SceneAvatars.Named(scene, v.name);
                if (roots.Count != 1)
                {
                    if (roots.Count > 1)
                    {
                        VariantsLog.Error(Tool, roots.Count + " roots are named '" + v.name + "'; skipped");
                        problems++;
                    }
                    continue;
                }
                string sceneId = VariantSpecIO.NormalizeId(SceneAvatars.GetBlueprintId(roots[0]));
                string specId = VariantSpecIO.NormalizeId(v.blueprint_id);
                if (sceneId == "" || sceneId == specId) continue;

                if (!string.IsNullOrEmpty(v.platform_pair_of))
                {
                    string pairError;
                    var pairId = PairIdFor(spec, v.platform_pair_of, scene, out pairError);
                    if (pairId == sceneId) continue; // derived from the pair on every rebuild, not recorded
                }
                if (specId != "")
                {
                    VariantsLog.Error(Tool, "'" + v.name + "' carries " + sceneId + " in the scene but the spec records " + specId + "; fix one of them by hand");
                    problems++;
                    continue;
                }
                if (!IsValidFormat(sceneId))
                {
                    VariantsLog.Error(Tool, "'" + v.name + "' carries a malformed id '" + sceneId + "'; not captured");
                    problems++;
                    continue;
                }
                var conflicts = FindConflicts(sceneId, v.name, spec, scene, new[] { roots[0] });
                if (conflicts.Count > 0)
                {
                    VariantsLog.Error(Tool, "'" + v.name + "' id " + sceneId + " is also used by " + string.Join(", ", conflicts.ToArray()) + "; not captured");
                    problems++;
                    continue;
                }
                v.blueprint_id = sceneId;
                captured.Add(v.name);
                VariantsLog.Info(Tool, "captured " + sceneId + " for '" + v.name + "' from the scene");
            }
            if (captured.Count > 0) VariantSpecIO.Save(spec, specPath);

            var payload = new JsonOut().Str("tool", "variants.capture").Str("spec", specPath)
                .Strs("captured", captured).Num("problems", problems);
            if (problems > 0)
            {
                VariantsLog.Fail(Tool, problems + " problem(s) while capturing ids (see console)");
                return "ERROR: captured " + captured.Count + ", problems " + problems;
            }
            VariantsLog.Done(payload);
            return "captured " + captured.Count + " id(s)";
        }
    }
}
