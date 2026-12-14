// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Reflection;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Computes the avatar's VRChat PC performance metrics (triangles,
    /// material slots, skinned/basic mesh counts, bones, PhysBone components)
    /// and the resulting performance rank, then logs a single SENTINEL_PREFIX
    /// block so the user can see the budget impact of the just-added outfit.
    ///
    /// Called at the very end of OutfitPipeline.RunFromArgs (after wiring +
    /// toggle + physbone steps, before the final DONE log). Wrapped in a
    /// try/catch by the caller so a metrics failure never breaks a run.
    ///
    /// VRC type access (VRCPhysBone) is reflection-only, matching the policy
    /// in OutfitWirer and the other tools. Thresholds are the published
    /// VRChat PC avatar-performance ranks, hardcoded below.
    ///
    /// NOTE: texture-memory ranking is intentionally skipped (requires
    /// per-texture GPU-format size estimation that is expensive and brittle
    /// in batch mode). The overall rank is the WORST category across the
    /// metrics we DO compute. Triangles above the Good limit (70000) is the
    /// hard PC cliff -> VeryPoor.
    /// </summary>
    public static class PerfRankReporter
    {
        const string PHYSBONE_TYPE = "VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone";

        // VRChat PC performance ranks, best (0) to worst (4). Order matters:
        // we take the numerically-highest (worst) rank across all metrics.
        public enum Rank { Excellent = 0, Good = 1, Medium = 2, Poor = 3, VeryPoor = 4 }

        public struct PerfReport
        {
            public int triangles;
            public int materialSlots;
            public int skinnedMeshes;
            public int basicMeshes;
            public int bones;
            public int physBones;
            public Rank rank;
            public string summary;   // the ASCII one-line summary that was logged
        }

        // --- PC rank thresholds (inclusive upper bounds per rank) ----------
        // Triangles: Excellent<=32000, Good<=70000; anything over 70000 is the
        // VeryPoor cliff on PC (no Medium/Poor band for tris on PC).
        const int TRIS_EXCELLENT = 32000;
        const int TRIS_GOOD = 70000;

        // Per-metric thresholds: value at index r is the inclusive max for that
        // rank. A metric is "OVER" at a given rank when it exceeds that bound.
        // [Excellent, Good, Medium, Poor]; anything beyond Poor is VeryPoor.
        static readonly int[] SKINNED = { 1, 2, 8, 16 };
        static readonly int[] BASIC = { 4, 8, 16, 24 };
        static readonly int[] MATSLOTS = { 4, 8, 16, 32 };
        static readonly int[] BONES = { 75, 150, 256, 400 };
        static readonly int[] PHYSBONES = { 4, 8, 16, 32 };

        /// <summary>
        /// Walk the avatar hierarchy, compute PC perf metrics + rank, and log a
        /// SENTINEL_PREFIX block. Returns the computed report. Counts only
        /// renderers that are enabled AND on an active-in-hierarchy GameObject
        /// (matches what VRChat's own analyzer counts at runtime).
        /// </summary>
        public static PerfReport Report(GameObject avatar)
        {
            var rep = new PerfReport();
            if (avatar == null)
            {
                Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} PERF RANK: avatar is null -- skipped");
                rep.summary = "avatar null";
                return rep;
            }

            int skippedMeshes = 0;

            // --- Skinned mesh renderers --------------------------------------
            var smrs = avatar.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true);
            foreach (var smr in smrs)
            {
                if (smr == null) continue;
                if (!IsCounted(smr)) continue;
                rep.skinnedMeshes++;
                rep.materialSlots += SlotCount(smr.sharedMaterials);
                rep.triangles += TriCount(smr.sharedMesh, ref skippedMeshes);
            }

            // --- Basic (static) mesh renderers -------------------------------
            var mrs = avatar.GetComponentsInChildren<MeshRenderer>(includeInactive: true);
            foreach (var mr in mrs)
            {
                if (mr == null) continue;
                if (!IsCounted(mr)) continue;
                rep.basicMeshes++;
                rep.materialSlots += SlotCount(mr.sharedMaterials);
                // Triangles for a basic mesh come from the sibling MeshFilter.
                var mf = mr.GetComponent<MeshFilter>();
                if (mf != null)
                    rep.triangles += TriCount(mf.sharedMesh, ref skippedMeshes);
            }

            // --- Bones (best-effort) -----------------------------------------
            rep.bones = CountBones(avatar);

            // --- PhysBone components (reflection) ----------------------------
            rep.physBones = CountPhysBones(avatar);

            // --- Rank: worst category ---------------------------------------
            Rank trisRank = RankTriangles(rep.triangles);
            Rank skinnedRank = RankMetric(rep.skinnedMeshes, SKINNED);
            Rank basicRank = RankMetric(rep.basicMeshes, BASIC);
            Rank matRank = RankMetric(rep.materialSlots, MATSLOTS);
            Rank boneRank = RankMetric(rep.bones, BONES);
            Rank pbRank = RankMetric(rep.physBones, PHYSBONES);

            Rank worst = trisRank;
            if (skinnedRank > worst) worst = skinnedRank;
            if (basicRank > worst) worst = basicRank;
            if (matRank > worst) worst = matRank;
            if (boneRank > worst) worst = boneRank;
            if (pbRank > worst) worst = pbRank;
            rep.rank = worst;

            // --- Build ASCII summary. Each metric shows value/<budget at the
            // overall rank> and is tagged OVER when it is what holds the rank
            // down (i.e. its own rank equals the worst rank and is non-trivial).
            string tris = FmtTris(rep.triangles, trisRank, worst);
            string mat = Fmt("matSlots", rep.materialSlots, MATSLOTS, matRank, worst);
            string skin = Fmt("skinned", rep.skinnedMeshes, SKINNED, skinnedRank, worst);
            string basic = Fmt("basic", rep.basicMeshes, BASIC, basicRank, worst);
            string bone = Fmt("bones", rep.bones, BONES, boneRank, worst);
            string pb = Fmt("pb", rep.physBones, PHYSBONES, pbRank, worst);

            rep.summary = $"{rep.rank}  ({tris}, {mat}, {skin}, {basic}, {bone}, {pb})";
            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} PERF RANK: {rep.summary}");

            if (skippedMeshes > 0)
                Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} PERF RANK: skipped {skippedMeshes} unreadable/null mesh(es) when counting triangles -- tri count may be low");

            if (rep.triangles > TRIS_GOOD)
                Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} PERF RANK: WARNING tris {rep.triangles} > {TRIS_GOOD} -- PC triangle CLIFF, avatar is VeryPoor and may be hidden/blocked by safety settings");

            return rep;
        }

        // --- counting helpers ---------------------------------------------

        /// <summary>
        /// A renderer counts toward perf budget only if it is enabled and its
        /// GameObject is active in the hierarchy (active-in-prefab). Uses the
        /// real bool fields, so Unity's fake-null on the component itself is
        /// not a concern (callers already null-checked the component).
        /// </summary>
        static bool IsCounted(Renderer r)
        {
            return r.enabled && r.gameObject.activeInHierarchy;
        }

        static int SlotCount(Material[] mats)
        {
            // Count slots, not unique materials -- VRChat budgets per slot.
            // A null sharedMaterials array (rare) contributes nothing.
            return mats != null ? mats.Length : 0;
        }

        /// <summary>
        /// Triangle count for a mesh, robust to non-readable meshes. Uses
        /// GetIndexCount per submesh (works even when mesh.triangles would
        /// throw on a non-readable mesh) and divides by 3. Increments
        /// skipped on null or on any access that throws.
        /// </summary>
        static int TriCount(Mesh mesh, ref int skipped)
        {
            if (mesh == null) { skipped++; return 0; }
            try
            {
                long indices = 0;
                int sub = mesh.subMeshCount;
                for (int i = 0; i < sub; i++)
                    indices += (long)mesh.GetIndexCount(i);
                return (int)(indices / 3);
            }
            catch (Exception)
            {
                // Non-readable mesh or other access failure -- skip + note.
                skipped++;
                return 0;
            }
        }

        /// <summary>
        /// Best-effort bone count: distinct, non-null transforms referenced by
        /// every counted SkinnedMeshRenderer's bones array across the avatar.
        /// This matches VRChat's "bones" metric better than walking the whole
        /// Armature (which would include unused/helper transforms). Falls back
        /// to 0 if there are no skinned meshes.
        /// </summary>
        static int CountBones(GameObject avatar)
        {
            var distinct = new System.Collections.Generic.HashSet<Transform>();
            var smrs = avatar.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true);
            foreach (var smr in smrs)
            {
                if (smr == null) continue;
                if (!IsCounted(smr)) continue;
                var bones = smr.bones;
                if (bones == null) continue;
                foreach (var b in bones)
                {
                    if (b != null) distinct.Add(b);
                }
            }
            return distinct.Count;
        }

        /// <summary>
        /// Count VRCPhysBone components on the avatar via reflection. Affected-
        /// transform counting is intentionally omitted (not cheaply available);
        /// only component count is reported. Returns 0 if the SDK type is
        /// absent.
        /// </summary>
        static int CountPhysBones(GameObject avatar)
        {
            var pbType = VrcReflection.FindType(PHYSBONE_TYPE);
            if (pbType == null) return 0;
            var comps = avatar.GetComponentsInChildren(pbType, includeInactive: true);
            if (comps == null) return 0;
            int n = 0;
            foreach (var c in comps)
            {
                // Skip components on inactive GameObjects? VRChat counts all
                // PhysBone components in the build regardless of active state,
                // so count every non-null one we find.
                if (c != null) n++;
            }
            return n;
        }

        // --- ranking helpers ----------------------------------------------

        static Rank RankTriangles(int tris)
        {
            if (tris <= TRIS_EXCELLENT) return Rank.Excellent;
            if (tris <= TRIS_GOOD) return Rank.Good;
            return Rank.VeryPoor; // PC tri cliff: no Medium/Poor band
        }

        /// <summary>
        /// Rank a metric against its [Excellent, Good, Medium, Poor] inclusive
        /// upper bounds; a value above the Poor bound is VeryPoor.
        /// </summary>
        static Rank RankMetric(int value, int[] bounds)
        {
            if (value <= bounds[0]) return Rank.Excellent;
            if (value <= bounds[1]) return Rank.Good;
            if (value <= bounds[2]) return Rank.Medium;
            if (value <= bounds[3]) return Rank.Poor;
            return Rank.VeryPoor;
        }

        // --- formatting helpers -------------------------------------------

        /// <summary>
        /// Format "label value/budget" where budget is the inclusive max for
        /// the OVERALL rank, appending " OVER" when this metric's own rank is
        /// worse than the overall would be without it (i.e. it ties the worst
        /// rank and that rank is below Excellent). The budget shown is the
        /// bound for the rank one better than this metric pushed to, so the
        /// user sees what they exceeded.
        /// </summary>
        static string Fmt(string label, int value, int[] bounds, Rank metricRank, Rank worst)
        {
            // Budget to display: the bound of the BEST rank this value still
            // satisfies' next tier -- in practice show the Good bound as the
            // reference budget (index 1), matching the example output
            // "matSlots 4/8". For metrics pushed past Good, show the bound of
            // the rank just below the metric's rank so "OVER" reads sensibly.
            int budget = ReferenceBudget(bounds, metricRank);
            string s = $"{label} {value}/{budget}";
            if (metricRank == worst && worst > Rank.Excellent)
                s += " OVER";
            return s;
        }

        static string FmtTris(int value, Rank trisRank, Rank worst)
        {
            // Tris budget reference is always the Good limit (the meaningful PC
            // ceiling); Excellent avatars still show /70000 for context but are
            // never tagged OVER unless tris is the worst metric.
            string s = $"tris {value}/{TRIS_GOOD}";
            if (trisRank == worst && worst > Rank.Excellent)
                s += (value > TRIS_GOOD) ? " CLIFF" : " OVER";
            return s;
        }

        /// <summary>
        /// Pick the budget number to display next to a metric. Use the Good
        /// bound (index 1) as the headline budget for Excellent/Good metrics
        /// (matches the example "matSlots 4/8"); for metrics that fell to
        /// Medium or worse, show the bound of the tier they just exceeded so
        /// the OVER tag points at a real threshold.
        /// </summary>
        static int ReferenceBudget(int[] bounds, Rank metricRank)
        {
            switch (metricRank)
            {
                case Rank.Excellent: return bounds[1]; // show Good budget
                case Rank.Good: return bounds[1];      // at/within Good budget
                case Rank.Medium: return bounds[1];    // exceeded Good -> show Good
                case Rank.Poor: return bounds[2];      // exceeded Medium -> show Medium
                default: return bounds[3];             // VeryPoor -> show Poor
            }
        }
    }
}
