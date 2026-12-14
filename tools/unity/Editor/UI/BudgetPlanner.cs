// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline.UI
{
    /// <summary>
    /// VRAM budget planner for VRChat avatars.
    ///
    /// User flow: "I want this avatar under 150 MB. What are my options?"
    ///
    /// Plan() walks four optimization tiers in dry-run mode (no actual reimport),
    /// reporting how much each tier would save and whether it would land the
    /// avatar under the requested budget. Tiers go from least → most aggressive:
    ///
    ///   Default     — body 2k / major 1k / accessory 512 / tiny 256
    ///   Aggressive  — body 1k / major 512 / accessory 256 / tiny 128
    ///   Quest       — body 1k / major 512 / accessory 128 / tiny 64
    ///   Floor       — body 512 / major 256 / accessory 128 / tiny 64
    ///
    /// If even Floor doesn't hit the target, RemovalCandidates() returns a
    /// ranked list of renderers sorted by VRAM contribution so the user (or UI)
    /// can prompt for content removal: "Drop 'Mesh - Backpack' to save 38 MB?"
    ///
    /// Apply a chosen tier by calling TextureOptimizer.OptimizeAvatar with the
    /// tier's config. Apply a removal by disabling/destroying the renderer's
    /// GameObject (or, in the pipeline flow, by turning off the outfit /
    /// piece toggle that contains it).
    /// </summary>
    public static class BudgetPlanner
    {
        const string SENTINEL = "[AVATAR_PIPELINE]";

        // -------- public API --------

        /// <summary>
        /// Compute the current estimated VRAM of every texture referenced by
        /// the avatar's renderers. Best-effort: assumes RGBA32 (4 bytes/texel)
        /// at the imported max size. Real VRAM depends on compression + mips,
        /// but the *ratio* is what matters for budget decisions.
        /// </summary>
        public static long EstimateAvatarVram(GameObject avatarRoot)
        {
            long total = 0;
            foreach (var (_, importer) in WalkImporters(avatarRoot))
            {
                int s = importer.maxTextureSize;
                total += (long)s * s * 4L;
            }
            return total;
        }

        /// <summary>
        /// Build a budget plan. Returns ordered tiers each with their projected
        /// savings + whether they land the avatar under the target. Always
        /// includes a removal-candidates section regardless of whether tiers
        /// alone are enough — the UI can choose to surface or hide it.
        /// </summary>
        public static BudgetPlan Plan(GameObject avatarRoot, long targetBytes)
        {
            var plan = new BudgetPlan
            {
                targetBytes = targetBytes,
                currentBytes = EstimateAvatarVram(avatarRoot),
                steps = new List<BudgetStep>(),
                removableRenderers = new List<RemovalCandidate>(),
            };

            // Each tier is dry-run previewed; resulting bytes = current - projected savings.
            var tiers = new[]
            {
                ("Default",   "Size-aware shrink (2k face/body, 1k major, 512 accessory, 256 tiny)", OptimizerConfig.Default(),    false),
                ("Aggressive","One bucket lower across the board",                                    OptimizerConfig.Aggressive(), false),
                ("Quest",     "Quest-grade caps; visibly lower quality on PC",                        OptimizerConfig.Quest(),      false),
                ("Floor",     "Last-resort floor before removing content",                            OptimizerConfig.Floor(),      true ),
            };

            foreach (var (name, desc, cfg, drastic) in tiers)
            {
                var report = TextureOptimizer.PreviewAvatar(avatarRoot, cfg);
                long resultingBytes = Math.Max(0, plan.currentBytes - report.estimatedVramSavedBytes);
                plan.steps.Add(new BudgetStep
                {
                    name = name,
                    description = desc,
                    config = cfg,
                    savingsBytes = report.estimatedVramSavedBytes,
                    resultingBytes = resultingBytes,
                    underBudget = resultingBytes <= targetBytes,
                    drasticQuality = drastic,
                    texturesShrunk = report.texturesShrunk,
                });
            }

            plan.achievableViaShrinking = plan.steps.Any(s => s.underBudget);
            plan.removableRenderers = ComputeRemovalCandidates(avatarRoot);
            return plan;
        }

        /// <summary>
        /// Per-renderer VRAM contribution, sorted largest first. Used as the
        /// destructive-fallback option when shrinking alone can't hit budget.
        /// Each candidate's savings = sum of its uniquely-owned textures'
        /// imported sizes (textures shared with other renderers don't count
        /// toward removable savings — removing one renderer doesn't free a
        /// texture another renderer still uses).
        /// </summary>
        public static List<RemovalCandidate> RemovalCandidates(GameObject avatarRoot)
            => ComputeRemovalCandidates(avatarRoot);

        // -------- impl --------

        static List<RemovalCandidate> ComputeRemovalCandidates(GameObject avatarRoot)
        {
            // First pass: collect (rendererName → set of asset paths) AND
            // count how many distinct renderers reference each asset path.
            var rendererTextures = new Dictionary<string, HashSet<string>>();
            var refCount = new Dictionary<string, int>();
            var importerByPath = new Dictionary<string, TextureImporter>();

            var renderers = new List<Renderer>();
            renderers.AddRange(avatarRoot.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true));
            renderers.AddRange(avatarRoot.GetComponentsInChildren<MeshRenderer>(includeInactive: true));

            foreach (var r in renderers)
            {
                if (r == null) continue;
                var key = r.gameObject.name;
                if (!rendererTextures.TryGetValue(key, out var set))
                    rendererTextures[key] = set = new HashSet<string>();

                foreach (var mat in r.sharedMaterials)
                {
                    if (mat == null) continue;
                    foreach (var prop in mat.GetTexturePropertyNames())
                    {
                        var tex = mat.GetTexture(prop);
                        if (tex == null) continue;
                        var path = AssetDatabase.GetAssetPath(tex);
                        if (string.IsNullOrEmpty(path)) continue;
                        if (path.StartsWith("Library/", StringComparison.OrdinalIgnoreCase)) continue;

                        if (set.Add(path))
                        {
                            // First time THIS renderer references this path
                            refCount[path] = refCount.GetValueOrDefault(path, 0) + 1;
                            if (!importerByPath.ContainsKey(path))
                            {
                                if (AssetImporter.GetAtPath(path) is TextureImporter ti)
                                    importerByPath[path] = ti;
                            }
                        }
                    }
                }
            }

            // Second pass: VRAM saved by removing renderer R = sum of bytes
            // for textures owned ONLY by R (refCount == 1). Shared textures
            // contribute nothing to the savings.
            var candidates = new List<RemovalCandidate>();
            foreach (var (rendererName, paths) in rendererTextures)
            {
                long uniqueBytes = 0;
                long sharedBytes = 0;
                int uniqueTextures = 0;
                int sharedTextures = 0;
                foreach (var p in paths)
                {
                    if (!importerByPath.TryGetValue(p, out var imp)) continue;
                    int s = imp.maxTextureSize;
                    long bytes = (long)s * s * 4L;
                    if (refCount[p] == 1) { uniqueBytes += bytes; uniqueTextures++; }
                    else                  { sharedBytes += bytes; sharedTextures++; }
                }
                candidates.Add(new RemovalCandidate
                {
                    rendererName = rendererName,
                    uniqueVramBytes = uniqueBytes,
                    sharedVramBytes = sharedBytes,
                    uniqueTextureCount = uniqueTextures,
                    sharedTextureCount = sharedTextures,
                });
            }

            candidates.Sort((a, b) => b.uniqueVramBytes.CompareTo(a.uniqueVramBytes));
            return candidates;
        }

        static IEnumerable<(string assetPath, TextureImporter importer)> WalkImporters(GameObject avatarRoot)
        {
            if (avatarRoot == null) yield break;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            var renderers = new List<Renderer>();
            renderers.AddRange(avatarRoot.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true));
            renderers.AddRange(avatarRoot.GetComponentsInChildren<MeshRenderer>(includeInactive: true));

            foreach (var r in renderers)
            {
                if (r == null) continue;
                foreach (var mat in r.sharedMaterials)
                {
                    if (mat == null) continue;
                    foreach (var prop in mat.GetTexturePropertyNames())
                    {
                        var tex = mat.GetTexture(prop);
                        if (tex == null) continue;
                        var path = AssetDatabase.GetAssetPath(tex);
                        if (string.IsNullOrEmpty(path)) continue;
                        if (path.StartsWith("Library/", StringComparison.OrdinalIgnoreCase)) continue;
                        if (!seen.Add(path)) continue;
                        if (AssetImporter.GetAtPath(path) is TextureImporter importer)
                            yield return (path, importer);
                    }
                }
            }
        }
    }

    [Serializable]
    public class BudgetPlan
    {
        public long targetBytes;
        public long currentBytes;
        public bool achievableViaShrinking;        // any tier lands under target?
        public List<BudgetStep> steps;             // ordered: Default, Aggressive, Quest, Floor
        public List<RemovalCandidate> removableRenderers; // sorted: largest unique VRAM first
    }

    public class BudgetStep
    {
        public string name;
        public string description;
        public OptimizerConfig config;             // pass to TextureOptimizer.OptimizeAvatar() to apply
        public long savingsBytes;
        public long resultingBytes;
        public bool underBudget;
        public bool drasticQuality;                // hint to UI: warn user before applying
        public int texturesShrunk;
    }

    [Serializable]
    public class RemovalCandidate
    {
        public string rendererName;
        public long uniqueVramBytes;               // VRAM that disappears if this renderer is removed
        public long sharedVramBytes;               // VRAM still used by other renderers — doesn't count
        public int uniqueTextureCount;
        public int sharedTextureCount;
    }

    /// <summary>
    /// Convenience menu entry: print a budget plan against a fixed target so
    /// the user can see what the planner would suggest without running the UI.
    /// </summary>
    public static class BudgetPlannerMenu
    {
        const string SENTINEL = "[AVATAR_PIPELINE]";

        // Shortcut targets line up with VRChat's PC perf-rank texture-memory
        // thresholds: 75 MB = Good, 150 MB = Poor. Many events accept
        // Medium-or-better, which sits between these.
        //
        // Menu labels stay hardcoded — Unity's [MenuItem] needs a
        // compile-time string. The tier values themselves come from
        // <home>/config.json (unity.budget_planner.tiers_mb); the literals
        // below are the fallback used when the config file is missing, and a
        // Python drift test compares them with the orchestrator defaults.

        static long Tier(int index, long fallbackMb)
        {
            var tiers = AvatarPipeline.PipelineConfig.GetBudgetTiersMb(null);
            long mb = (tiers != null && index < tiers.Length) ? tiers[index] : fallbackMb;
            return mb * 1024L * 1024L;
        }

        [MenuItem("Tools/Avatar Pipeline/Optimize/Plan Budget (75 MB — Good)")]
        public static void Plan75Mb() => PrintPlanForTarget(Tier(0, 75));

        [MenuItem("Tools/Avatar Pipeline/Optimize/Plan Budget (150 MB — Poor)")]
        public static void Plan150Mb() => PrintPlanForTarget(Tier(1, 150));

        static void PrintPlanForTarget(long targetBytes)
        {
            GameObject avatar;
            try
            {
                avatar = AvatarRoots.Require(null, allowSelection: true);
            }
            catch (Exception e)
            {
                AvatarPipeline.OutfitPipeline.LogError($"BudgetPlanner: {e.Message}");
                return;
            }
            try
            {
                var plan = BudgetPlanner.Plan(avatar, targetBytes);
                Debug.Log(
                    $"{SENTINEL} BudgetPlanner: target {Mb(targetBytes)}, " +
                    $"current {Mb(plan.currentBytes)}, " +
                    $"achievable via shrinking = {plan.achievableViaShrinking}");
                foreach (var s in plan.steps)
                {
                    Debug.Log(
                        $"{SENTINEL}   [{(s.underBudget ? "UNDER" : "over ")}] {s.name,-12} " +
                        $"shrinks {s.texturesShrunk,3} → {Mb(s.resultingBytes)}  " +
                        $"(saves {Mb(s.savingsBytes)})");
                }
                if (!plan.achievableViaShrinking && plan.removableRenderers.Count > 0)
                {
                    Debug.Log($"{SENTINEL}   Floor still over budget. Removal candidates (largest first):");
                    foreach (var c in plan.removableRenderers.Take(8))
                        Debug.Log(
                            $"{SENTINEL}     {c.rendererName,-32} " +
                            $"unique {Mb(c.uniqueVramBytes)} ({c.uniqueTextureCount} tex), " +
                            $"shared {Mb(c.sharedVramBytes)} ({c.sharedTextureCount} tex)");
                }

                var done = new JsonObj();
                done.Set("entry", "BudgetPlanner");
                done.Set("avatar", avatar.name);
                done.Set("target_mb", (int)(targetBytes / (1024L * 1024L)));
                done.Set("current_mb", (float)(plan.currentBytes / 1024.0 / 1024.0));
                done.Set("achievable_via_shrinking", plan.achievableViaShrinking);
                AvatarPipeline.OutfitPipeline.LogDone(done);
            }
            catch (Exception e)
            {
                AvatarPipeline.OutfitPipeline.LogError(e);
            }
        }

        static string Mb(long b) => $"{b / 1024.0 / 1024.0:0.0} MB";
    }
}
