// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline
{
    /// <summary>
    /// Binds the avatar's body colliders to outfit PhysBone chains, measured, so skirts,
    /// aprons, bows and tails stop passing through the legs, without pushing anything at
    /// rest. Audit, apply and verify modes; every avatar root in the scene is processed
    /// (colorway variants included) unless roots are named.
    ///
    /// The rules (docs/playbooks/physbones.md, "Binding body colliders to garment chains"):
    ///   * Colliders act on the points the solver MOVES: every bone below the chain root,
    ///     minus the static first-level children of a multi-child chain set to Ignore,
    ///     minus ignoreTransforms and subtrees owned by a deeper PhysBone, PLUS the virtual
    ///     end bone of each leaf when the chain has an endpointPosition.
    ///   * A collider is bound only when every moving point clears it at rest by the chain
    ///     radius (8 mm by default) plus a 4 mm margin, so nothing is pushed on load.
    ///   * Colliders out of the chain's reach (farthest point + 10 cm) are skipped.
    ///   * Hip-zone chains (moving points between knee height and the spine, near the leg or
    ///     hip colliders; found by geometry, whatever the parent bone) REQUIRE the thigh
    ///     collider of each leg within 12 cm, except the leg the chain hangs from. A missing
    ///     thigh that is too close for the gate gets the chain radius shrunk to gap - 2 mm
    ///     (minimum 3 mm); closer than that is reported as blocked.
    ///   * Thighs come first and in left/right pairs; optional colliders fill up to 4.
    ///   * A chain that gains a thigh collider gets at least 90 degrees of Angle travel,
    ///     unless the same chain on another root already has that thigh: then it copies
    ///     that root's travel (colorway variants catch up instead of diverging).
    ///   * Existing bindings are never removed. Chains of the base avatar (listed in its
    ///     PhysBone snapshot) and chains named in skip_chains are never touched.
    ///   * Optional (-retune): chains still on a vendor-stiff preset (pull above 0.4, arm
    ///     chains excluded) get the garment-flow preset and are recorded in the managed
    ///     list; -firm "regex" gives managed chains the firm hold (pull 0.25, gravity 0.05).
    ///   * After apply the scene is saved, reloaded from disk in batch mode, and every root
    ///     is verified: no moving point inside a bound collider at rest that was not there
    ///     before.
    ///
    /// Distances are world metres; zone sizes scale with the avatar's hip height, heights
    /// come from the humanoid Animator. VRChat types are reached through SerializedObject
    /// and reflection, so this compiles without the SDK.
    ///
    /// Config (optional, first found): -gcConfig &lt;path&gt;, Assets/AvatarPipeline/GarmentColliders/config.json,
    /// &lt;home&gt;/garment_colliders.json. See GcConfig for the fields.
    ///
    /// Batch:
    ///   -executeMethod AvatarPipeline.GarmentColliders.AuditBatch   (report only)
    ///   -executeMethod AvatarPipeline.GarmentColliders.ApplyBatch   [-retune] [-firm "regex"] [-allChains]
    ///   -executeMethod AvatarPipeline.GarmentColliders.VerifyBatch
    ///   common flags: [-scene Assets/x.unity] [-root "Name"]... [-baseSnapshot file.json]
    ///                 [-gcConfig file.json] [-gcReport out.json]
    /// Exit codes: 0 clean, 1 error, 2 apply left blocked chains, 3 audit/verify findings.
    /// </summary>
    public static class GarmentColliders
    {
        const string TAG = OutfitPipeline.SENTINEL_PREFIX + " garment-colliders:";
        const string MENU = "Tools/Avatar Pipeline/PhysBones/Garment Colliders/";
        public const string PHYSBONE_TYPE = "VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone";
        public const string COLLIDER_TYPE = "VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBoneCollider";
        public const string PROJECT_CONFIG = "Assets/AvatarPipeline/GarmentColliders/config.json";
        public const string MANAGED_FILE = "Assets/AvatarPipeline/GarmentColliders/managed_chains.json";
        public const string HOME_CONFIG = "garment_colliders.json";
        public const string REPORT_FILE = PipelineConfig.LIBRARY_DIR + "/garment_colliders_report.json";

        // Measured thresholds (world metres / degrees). Zone sizes are multiplied by the
        // avatar's size factor (hip height / 0.88 m); radii and margins are not.
        public const float ChainRadius = 0.008f;
        public const float GateMargin = 0.004f;
        public const float FitMargin = 0.002f;
        public const float MinRadius = 0.003f;
        public const float ReachSlack = 0.10f;
        public const float ZoneNear = 0.20f;
        public const float ThighReach = 0.12f;
        public const float HipSideOffset = 0.035f;
        public const float WaistAboveSpine = 0.02f;
        public const float MinTravel = 90f;
        public const int MaxColliders = 4;
        public const float StiffPull = 0.4f;
        const float ReferenceHipHeight = 0.88f;

        public const string RoleThighL = "thigh_left", RoleThighR = "thigh_right";
        public const string RoleHipSideL = "hip_side_left", RoleHipSideR = "hip_side_right";
        public const string RoleHips = "hips", RoleChest = "chest", RoleArmL = "arm_left", RoleArmR = "arm_right";
        static readonly string[] HipZoneOrder = { RoleThighL, RoleThighR, RoleHipSideL, RoleHipSideR, RoleHips, RoleChest };
        static readonly string[] CandidateRoles = { RoleThighL, RoleThighR, RoleHipSideL, RoleHipSideR, RoleHips, RoleChest, RoleArmL, RoleArmR };

        // ------------------------------------------------------------------ config

        /// <summary>
        /// Optional JSON config. Role lists name collider GameObjects (exact names) and
        /// override the automatic role, which comes from the humanoid bone the collider
        /// sits on. skip_chains takes chain root names or root-relative paths that are
        /// never touched (hair, the base's own jiggle chains, anything hand-tuned).
        /// </summary>
        [Serializable]
        public class GcConfig
        {
            public string[] thigh_left, thigh_right, hip_side_left, hip_side_right, hips, chest, arm_left, arm_right;
            public string[] ignore_colliders;
            public string[] skip_chains;
            public string base_snapshot;
            public float chain_radius = ChainRadius;
            public int max_colliders = MaxColliders;
        }

        [Serializable] class ManagedList { public List<string> chains = new List<string>(); }

        [Serializable]
        public class ChainRow
        {
            public string root, chain, verdict, limit;
            public bool hipZone, armDriven, managed;
            public string ridesLeg;
            public int movingPoints, zonePoints;
            public float nearestThighMm, radiusMm, maxAngle, pull, gravity;
            public string[] bound, required, missing, added, rejected, notes, drives;
        }

        [Serializable]
        public class Report
        {
            public string mode, scene, configSource, baseSource;
            public int roots, chains, outfitChains, hipZoneChains, missingThighs, blocked;
            public int collidersAdded, radiusFitted, travelChanged, retuned, firmed;
            public int pushesBefore, pushesAfter, newPushes;
            public string[] pushes, newPushList, warnings;
            public ChainRow[] rows;
        }

        // ------------------------------------------------------------------ entry points

        [MenuItem(MENU + "Audit", false, 40)]
        static void AuditMenu() { Audit(); }

        [MenuItem(MENU + "Apply", false, 41)]
        static void ApplyMenu() { Apply(false); }

        [MenuItem(MENU + "Apply and Retune Stiff Chains", false, 42)]
        static void ApplyRetuneMenu() { Apply(true); }

        [MenuItem(MENU + "Verify", false, 43)]
        static void VerifyMenu() { Verify(); }

        /// <summary>Report only, every root of the active scene. MCP-safe.</summary>
        public static string Audit() { return RunSafe("audit", new Options()).summary; }

        /// <summary>Bind missing colliders on every root of the active scene, save, verify. MCP-safe.</summary>
        public static string Apply(bool retune) { return RunSafe("apply", new Options { retune = retune }).summary; }

        /// <summary>Zero push at rest and required thighs, every root of the active scene. MCP-safe.</summary>
        public static string Verify() { return RunSafe("verify", new Options()).summary; }

        public static void AuditBatch() { Batch("audit"); }
        public static void ApplyBatch() { Batch("apply"); }
        public static void VerifyBatch() { Batch("verify"); }

        class Options
        {
            public bool retune, allChains, batch;
            public string firm, baseSnapshot, configPath, reportPath;
            public List<string> roots = new List<string>();
        }

        class Outcome { public string summary = ""; public int exitCode; }

        static void Batch(string mode)
        {
            var o = new Options
            {
                batch = true,
                retune = HasArg("-retune"),
                allChains = HasArg("-allChains"),
                firm = GetArg("-firm"),
                baseSnapshot = GetArg("-baseSnapshot"),
                configPath = GetArg("-gcConfig"),
                reportPath = GetArg("-gcReport"),
                roots = GetArgs("-root"),
            };
            int code = 1;
            try
            {
                var scenePath = GetArg("-scene");
                if (string.IsNullOrEmpty(scenePath)) scenePath = OutfitPipeline.ConfiguredScene(OutfitPipeline.TryLoadArgs());
                OutfitPipeline.OpenSceneIfNeeded(scenePath);
                code = RunSafe(mode, o).exitCode;
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError(e);
                code = 1;
            }
            if (Application.isBatchMode) EditorApplication.Exit(code);
        }

        static Outcome RunSafe(string mode, Options o)
        {
            try
            {
                return Run(mode, o);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError("garment-colliders " + mode + ": " + e.Message);
                Debug.LogException(e);
                return new Outcome { summary = "ERROR: " + e.Message, exitCode = 1 };
            }
        }

        // ------------------------------------------------------------------ main flow

        static Outcome Run(string mode, Options o)
        {
            if (Application.isPlaying) throw new Exception("exit play mode first (changes made in play mode are discarded)");
            if (VrcReflection.FindType(PHYSBONE_TYPE) == null || VrcReflection.FindType(COLLIDER_TYPE) == null)
                throw new Exception("VRCPhysBone types not found (is the VRChat Avatars SDK installed?)");

            var scene = SceneManager.GetActiveScene();
            if (!scene.IsValid() || !scene.isLoaded) throw new Exception("no scene is open");
            bool apply = mode == "apply";
            if (apply && !o.batch && scene.isDirty)
                throw new Exception("the scene has unsaved changes; save it first so the apply can be reverted with git or by reopening");

            string configSource;
            var cfg = LoadConfig(o.configPath, out configSource);
            var managed = LoadManaged();
            var report = new Report { mode = mode, scene = scene.path, configSource = configSource };
            var warnings = new List<string>();
            var roots = ResolveRoots(scene, o.roots);

            string baseSource;
            var baseChains = LoadBaseChains(o.baseSnapshot, cfg, roots, out baseSource, warnings);
            report.baseSource = baseSource;
            bool haveSkipInfo = baseChains.Count > 0 || (cfg.skip_chains != null && cfg.skip_chains.Length > 0);
            if (!haveSkipInfo)
            {
                var msg = "no base chain list: no PhysBone snapshot of the base was found and skip_chains is empty, "
                          + "so every PhysBone counts as an outfit chain (pass -baseSnapshot, set physbone_snapshot_json "
                          + "in the args file, or list skip_chains in " + PROJECT_CONFIG + ")";
                if (apply && !o.allChains) throw new Exception(msg + "; refusing to apply without -allChains");
                warnings.Add(msg);
            }

            Regex firmRx = string.IsNullOrEmpty(o.firm) ? null : new Regex(o.firm);

            // pushes that exist before anything changes are reported, not blocked on
            var contexts = roots.Select(r => BuildContext(r, cfg, baseChains, managed, warnings)).ToList();
            var before = new HashSet<string>(contexts.SelectMany(PushesAtRest));
            report.pushesBefore = before.Count;

            var rows = new List<ChainRow>();
            var plans = new List<Plan>();
            foreach (var ctx in contexts)
            {
                foreach (var ch in ctx.chains)
                {
                    var row = Describe(ctx, ch);
                    if (!ch.skip && mode != "verify")
                    {
                        var plan = PlanChain(ctx, ch, contexts, cfg, o.retune, firmRx, row);
                        if (plan != null) plans.Add(plan);
                    }
                    rows.Add(row);
                }
            }

            if (apply && plans.Count > 0)
            {
                foreach (var p in plans) Execute(p, managed);

                // verify in memory before anything is written: a new push at rest stops the save
                roots = ResolveRoots(scene, o.roots);
                contexts = roots.Select(r => BuildContext(r, cfg, baseChains, managed, warnings)).ToList();
                var fresh = contexts.SelectMany(PushesAtRest).Where(k => !before.Contains(k)).ToList();
                if (fresh.Count > 0)
                {
                    OutfitPipeline.LogError("garment-colliders: NOT SAVED, " + fresh.Count + " new moving point(s) would sit inside a bound collider at rest: "
                                            + string.Join(", ", fresh.Take(6).ToArray()) + ". Reopen the scene without saving to discard the change.");
                    return new Outcome { summary = "ERROR: not saved, new pushes at rest", exitCode = 1 };
                }

                SaveManaged(managed);
                if (!string.IsNullOrEmpty(scene.path))
                {
                    EditorSceneManager.MarkSceneDirty(scene);
                    if (!EditorSceneManager.SaveScene(scene)) throw new Exception("could not save " + scene.path);
                    Log("saved " + scene.path);
                    if (o.batch)
                    {
                        scene = EditorSceneManager.OpenScene(scene.path, OpenSceneMode.Single);
                        Log("reloaded " + scene.path + " from disk for verification");
                    }
                }
                else
                {
                    warnings.Add("the scene has never been saved, so it was not saved; verification ran on the open scene");
                }
                // re-measure every root from the saved (in batch: reloaded) scene
                roots = ResolveRoots(scene, o.roots);
                contexts = roots.Select(r => BuildContext(r, cfg, baseChains, managed, warnings)).ToList();
                var after = contexts.SelectMany(PushesAtRest).ToList();
                report.pushesAfter = after.Count;
                fresh = after.Where(k => !before.Contains(k)).ToList();
                report.newPushes = fresh.Count;
                report.newPushList = fresh.Take(40).ToArray();
                // refresh verdicts after the change
                var refreshed = new List<ChainRow>();
                foreach (var ctx in contexts)
                    foreach (var ch in ctx.chains)
                    {
                        var row = Describe(ctx, ch);
                        var old = rows.FirstOrDefault(r => r.root == row.root && r.chain == row.chain);
                        if (old != null)
                        {
                            row.added = old.added; row.rejected = old.rejected; row.notes = old.notes;
                            if (old.verdict != null && old.verdict.StartsWith("BLOCKED") && row.missing.Length > 0) row.verdict = old.verdict;
                        }
                        refreshed.Add(row);
                    }
                rows = refreshed;
                report.pushes = after.Take(40).ToArray();
            }
            else
            {
                report.pushesAfter = before.Count;
                report.pushes = before.Take(40).ToArray();
                report.newPushList = new string[0];
            }

            report.roots = contexts.Count;
            report.rows = rows.ToArray();
            report.chains = rows.Count;
            report.outfitChains = rows.Count(r => r.verdict != "SKIPPED");
            report.hipZoneChains = rows.Count(r => r.hipZone && r.verdict != "SKIPPED");
            report.missingThighs = rows.Where(r => r.verdict != "SKIPPED").Sum(r => r.missing.Length);
            report.blocked = rows.Count(r => r.verdict != null && r.verdict.StartsWith("BLOCKED"));
            report.collidersAdded = plans.Sum(p => p.add.Count);
            report.radiusFitted = plans.Count(p => p.newRadiusWorld.HasValue && p.radiusShrunk);
            report.travelChanged = plans.Count(p => p.newMaxAngle.HasValue);
            report.retuned = plans.Count(p => p.retune != null);
            report.firmed = plans.Count(p => p.firm);
            report.warnings = warnings.Distinct().ToArray();
            foreach (var w in report.warnings) Debug.LogWarning(TAG + " WARN " + w);

            var reportPath = string.IsNullOrEmpty(o.reportPath) ? REPORT_FILE : o.reportPath;
            var reportDir = Path.GetDirectoryName(Path.GetFullPath(reportPath));
            if (!string.IsNullOrEmpty(reportDir)) Directory.CreateDirectory(reportDir);
            File.WriteAllText(reportPath, JsonUtility.ToJson(report, true));

            foreach (var r in rows.Where(r => r.verdict != "SKIPPED" && (r.hipZone || (r.added != null && r.added.Length > 0) || r.missing.Length > 0)))
                Log(string.Format("{0} / {1}: {2} zone={3}/{4} thigh {5}mm bound=[{6}]{7}{8}{9}",
                    r.root, r.chain, r.verdict, r.zonePoints, r.movingPoints, r.nearestThighMm.ToString("F0"),
                    string.Join(",", r.bound),
                    r.added != null && r.added.Length > 0 ? " added=[" + string.Join(",", r.added) + "]" : "",
                    r.missing.Length > 0 ? " missing=[" + string.Join(",", r.missing) + "]" : "",
                    r.notes != null && r.notes.Length > 0 ? " (" + string.Join("; ", r.notes) + ")" : ""));
            foreach (var p in report.pushes.Take(12)) Log("push at rest: " + p);

            var done = new JsonObj();
            done.Set("entry", "GarmentColliders." + mode);
            done.Set("scene", scene.path ?? "");
            done.Set("roots", report.roots);
            done.Set("outfit_chains", report.outfitChains);
            done.Set("hip_zone_chains", report.hipZoneChains);
            done.Set("missing_thighs", report.missingThighs);
            done.Set("blocked", report.blocked);
            done.Set("colliders_added", report.collidersAdded);
            done.Set("radius_fitted", report.radiusFitted);
            done.Set("travel_changed", report.travelChanged);
            done.Set("retuned", report.retuned);
            done.Set("firmed", report.firmed);
            done.Set("pushes_at_rest", report.pushesAfter);
            done.Set("new_pushes", report.newPushes);
            done.Set("report", reportPath.Replace('\\', '/'));

            int code = 0;
            if (report.newPushes > 0)
            {
                OutfitPipeline.LogError("garment-colliders: the saved scene has " + report.newPushes + " new moving point(s) inside a bound collider at rest: "
                                        + string.Join(", ", report.newPushList.Take(6).ToArray()) + ". Revert the scene with git.");
                return new Outcome { summary = "ERROR: new pushes at rest, see " + reportPath, exitCode = 1 };
            }
            if (mode == "apply" && report.blocked > 0) code = 2;
            else if (mode != "apply" && (report.missingThighs > 0 || report.pushesAfter > 0)) code = 3;
            done.Set("exit_code", code);
            OutfitPipeline.LogDone(done);

            var summary = string.Format("{0}: {1} root(s), {2} outfit chain(s), {3} hip-zone, {4} missing thigh binding(s), {5} blocked, {6} collider(s) added, {7} push(es) at rest; report {8}",
                mode, report.roots, report.outfitChains, report.hipZoneChains, report.missingThighs, report.blocked,
                report.collidersAdded, report.pushesAfter, reportPath);
            return new Outcome { summary = summary, exitCode = code };
        }

        // ------------------------------------------------------------------ model

        internal sealed class Col
        {
            public Component comp;
            public string path, role = "";
            public bool sphere, plane, inside;
            public Vector3 center, axis;
            public float radius, half;

            public float Gap(Vector3 p)
            {
                if (plane) return float.MaxValue;
                if (sphere) return (p - center).magnitude - radius;
                var d = p - center;
                float along = Mathf.Clamp(Vector3.Dot(d, axis), -half, half);
                return (d - axis * along).magnitude - radius;
            }

            public bool Usable { get { return !plane && !inside; } }
        }

        internal struct Point { public Vector3 pos; public string name; }

        internal sealed class Chain
        {
            public Component comp;
            public Transform root;
            public string path;
            public bool skip, armDriven, managed;
            public string ridesLeg = "";
            public float radiusSerialized, radiusWorld, radiusFactor;
            public string limit;
            public float maxAngleX, pull, gravity;
            public List<Component> colliders = new List<Component>();
            public List<Point> moving = new List<Point>();
            public HashSet<Transform> bones = new HashSet<Transform>();
            public float reach;
        }

        internal sealed class Ctx
        {
            public GameObject root;
            public List<Col> cols = new List<Col>();
            public Dictionary<Component, Col> colByComp = new Dictionary<Component, Col>();
            public List<Chain> chains = new List<Chain>();
            public Dictionary<string, HashSet<Transform>> garmentBones = new Dictionary<string, HashSet<Transform>>();
            public bool zoneKnown;
            public float lowH, highH, size = 1f;
            public Transform legL, legR;

            public float H(Vector3 p) { return Vector3.Dot(p - root.transform.position, root.transform.up); }
        }

        sealed class Plan
        {
            public Ctx ctx;
            public Chain chain;
            public List<Col> add = new List<Col>();
            public float? newRadiusWorld;
            public bool radiusShrunk;
            public float? newMaxAngle;
            public bool setAngleLimit;
            public float[] retune;   // pull, spring, stiffness, gravity, gravityFalloff, immobile, maxAngle
            public bool firm;
        }

        // ------------------------------------------------------------------ context

        static Ctx BuildContext(GameObject root, GcConfig cfg, HashSet<string> baseChains, ManagedList managed, List<string> warnings)
        {
            var ctx = new Ctx { root = root };
            var hips = Human(root, HumanBodyBones.Hips);
            var spine = Human(root, HumanBodyBones.Spine);
            var kneeL = Human(root, HumanBodyBones.LeftLowerLeg);
            var kneeR = Human(root, HumanBodyBones.RightLowerLeg);
            var footL = Human(root, HumanBodyBones.LeftFoot);
            var footR = Human(root, HumanBodyBones.RightFoot);
            ctx.legL = Human(root, HumanBodyBones.LeftUpperLeg);
            ctx.legR = Human(root, HumanBodyBones.RightUpperLeg);

            if (hips != null && footL != null && footR != null)
                ctx.size = Mathf.Clamp((ctx.H(hips.position) - Mathf.Min(ctx.H(footL.position), ctx.H(footR.position))) / ReferenceHipHeight, 0.3f, 3f);
            if (kneeL != null && kneeR != null && spine != null)
            {
                ctx.zoneKnown = true;
                ctx.lowH = (ctx.H(kneeL.position) + ctx.H(kneeR.position)) * 0.5f;
                ctx.highH = ctx.H(spine.position) + WaistAboveSpine * ctx.size;
            }
            else warnings.Add("'" + root.name + "': humanoid knees/spine not found, hip-zone checks skipped");

            // colliders and their roles
            var colType = VrcReflection.FindType(COLLIDER_TYPE);
            var named = NamedRoles(cfg);
            var ignored = new HashSet<string>(cfg.ignore_colliders ?? new string[0]);
            var armL = new[] { Human(root, HumanBodyBones.LeftUpperArm), Human(root, HumanBodyBones.LeftLowerArm) };
            var armR = new[] { Human(root, HumanBodyBones.RightUpperArm), Human(root, HumanBodyBones.RightLowerArm) };
            var chestBones = new[] { spine, Human(root, HumanBodyBones.Chest), Human(root, HumanBodyBones.UpperChest) };
            var stopAt = new HashSet<Transform>(new[] { kneeL, kneeR, Human(root, HumanBodyBones.LeftHand), Human(root, HumanBodyBones.RightHand),
                                                        Human(root, HumanBodyBones.Neck), Human(root, HumanBodyBones.Head) }.Where(t => t != null));
            foreach (var c in root.GetComponentsInChildren(colType, true))
            {
                if (c == null) continue;
                var col = ReadCollider(c, root.transform);
                if (ignored.Contains(c.gameObject.name)) col.role = "";
                else if (named.TryGetValue(c.gameObject.name, out var role)) col.role = role;
                else col.role = AutoRole(col, c, hips, ctx.legL, ctx.legR, armL, armR, chestBones, stopAt, ctx.size);
                ctx.cols.Add(col);
                ctx.colByComp[c] = col;
            }

            // chains
            var pbType = VrcReflection.FindType(PHYSBONE_TYPE);
            var pbs = root.GetComponentsInChildren(pbType, true).Where(c => c != null).ToList();
            var chainRoots = new Dictionary<Component, Transform>();
            foreach (var pb in pbs)
            {
                var so = new SerializedObject(pb);
                var rt = so.FindProperty("rootTransform")?.objectReferenceValue as Transform;
                chainRoots[pb] = rt != null ? rt : pb.transform;
            }
            var skipNames = new HashSet<string>(cfg.skip_chains ?? new string[0]);
            var humanBones = HumanBoneSet(root);
            var armRoots = new[] { HumanBodyBones.LeftShoulder, HumanBodyBones.RightShoulder, HumanBodyBones.LeftUpperArm, HumanBodyBones.RightUpperArm }
                .Select(b => Human(root, b)).Where(t => t != null).ToList();
            var managedSet = new HashSet<string>(managed.chains);
            foreach (var pb in pbs)
            {
                var ch = ReadChain(pb, chainRoots[pb], root.transform);
                var others = new HashSet<Transform>(chainRoots.Values.Where(t => t != ch.root));
                ch.moving = MovingPoints(pb, ch.root, others);
                ch.bones = ChainBones(pb, ch.root, others);
                ch.reach = ch.moving.Count == 0 ? 0f : ch.moving.Max(p => (p.pos - ch.root.position).magnitude);
                ch.skip = baseChains.Contains(ch.path) || skipNames.Contains(ch.path) || skipNames.Contains(ch.root.name)
                          || humanBones.Contains(ch.root) || ch.root == root.transform;
                ch.armDriven = armRoots.Any(a => IsUnder(ch.root, a));
                if (ctx.legL != null && IsUnder(ch.root, ctx.legL)) ch.ridesLeg = "L";
                else if (ctx.legR != null && IsUnder(ch.root, ctx.legR)) ch.ridesLeg = "R";
                ch.managed = managedSet.Contains(ch.path);
                ctx.chains.Add(ch);
            }

            // which skinned meshes each bone moves (weight above 1%), for the report
            foreach (var smr in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (smr == null || smr.sharedMesh == null) continue;
                var bonesArr = smr.bones;
                var set = new HashSet<Transform>();
                BoneWeight[] weights;
                try { weights = smr.sharedMesh.boneWeights; } catch { continue; }
                foreach (var w in weights)
                {
                    AddBone(set, bonesArr, w.boneIndex0, w.weight0);
                    AddBone(set, bonesArr, w.boneIndex1, w.weight1);
                    AddBone(set, bonesArr, w.boneIndex2, w.weight2);
                    AddBone(set, bonesArr, w.boneIndex3, w.weight3);
                }
                ctx.garmentBones[HierarchyPath(smr.transform, root.transform)] = set;
            }
            return ctx;
        }

        static void AddBone(HashSet<Transform> set, Transform[] bones, int index, float weight)
        {
            if (weight > 0.01f && index >= 0 && index < bones.Length && bones[index] != null) set.Add(bones[index]);
        }

        static Col ReadCollider(Component c, Transform avatarRoot)
        {
            var so = new SerializedObject(c);
            var rt = so.FindProperty("rootTransform")?.objectReferenceValue as Transform;
            var space = rt != null ? rt : c.transform;
            var shape = EnumName(so.FindProperty("shapeType"));
            float scale = MaxAbs(space.lossyScale);
            var localPos = so.FindProperty("position")?.vector3Value ?? Vector3.zero;
            var localRot = so.FindProperty("rotation")?.quaternionValue ?? Quaternion.identity;
            if (localRot.x == 0f && localRot.y == 0f && localRot.z == 0f && localRot.w == 0f) localRot = Quaternion.identity;
            float r = (so.FindProperty("radius")?.floatValue ?? 0f) * scale;
            float h = (so.FindProperty("height")?.floatValue ?? 0f) * scale;
            return new Col
            {
                comp = c,
                path = HierarchyPath(c.transform, avatarRoot),
                sphere = shape == "Sphere",
                plane = shape == "Plane",
                inside = so.FindProperty("insideBounds")?.boolValue ?? false,
                center = space.TransformPoint(localPos),
                axis = ((space.rotation * localRot) * Vector3.up).normalized,
                radius = r,
                half = Mathf.Max(0f, h * 0.5f - r),
            };
        }

        static Chain ReadChain(Component pb, Transform chainRoot, Transform avatarRoot)
        {
            var so = new SerializedObject(pb);
            var ch = new Chain { comp = pb, root = chainRoot, path = HierarchyPath(chainRoot, avatarRoot) };
            ch.radiusSerialized = so.FindProperty("radius")?.floatValue ?? 0f;
            ch.radiusFactor = CurveMax(so.FindProperty("radiusCurve")) * MaxAbs(pb.transform.lossyScale);
            ch.radiusWorld = ch.radiusSerialized * ch.radiusFactor;
            ch.limit = EnumName(so.FindProperty("limitType"));
            ch.maxAngleX = so.FindProperty("maxAngleX")?.floatValue ?? 0f;
            ch.pull = so.FindProperty("pull")?.floatValue ?? 0f;
            ch.gravity = so.FindProperty("gravity")?.floatValue ?? 0f;
            var list = so.FindProperty("colliders");
            if (list != null && list.isArray)
                for (int i = 0; i < list.arraySize; i++)
                {
                    var c = list.GetArrayElementAtIndex(i).objectReferenceValue as Component;
                    if (c != null) ch.colliders.Add(c);
                }
            return ch;
        }

        /// <summary>
        /// Points the solver moves: bones below the chain root (minus the static first-level
        /// children of a multi-child Ignore chain, ignoreTransforms subtrees and subtrees owned
        /// by another PhysBone), plus each leaf's endpoint end bone. A "fan" skirt (a root with
        /// a ring of leaf bones) moves only through those end bones.
        /// </summary>
        internal static List<Point> MovingPoints(Component pb, Transform chainRoot, HashSet<Transform> otherRoots)
        {
            var so = new SerializedObject(pb);
            var ignore = ObjectList<Transform>(so.FindProperty("ignoreTransforms"));
            bool staticKids = chainRoot.childCount > 1 && EnumName(so.FindProperty("multiChildType")) == "Ignore";
            var endpoint = so.FindProperty("endpointPosition")?.vector3Value ?? Vector3.zero;
            bool hasEnd = endpoint != Vector3.zero;
            var res = new List<Point>();
            var stack = new Stack<KeyValuePair<Transform, int>>();
            stack.Push(new KeyValuePair<Transform, int>(chainRoot, 0));
            while (stack.Count > 0)
            {
                var kv = stack.Pop();
                var t = kv.Key;
                int depth = kv.Value;
                if (depth > 0 && !(staticKids && depth == 1)) res.Add(new Point { pos = t.position, name = t.name });
                int kids = 0;
                for (int i = 0; i < t.childCount; i++)
                {
                    var c = t.GetChild(i);
                    if (ignore.Contains(c) || otherRoots.Contains(c)) continue;
                    kids++;
                    stack.Push(new KeyValuePair<Transform, int>(c, depth + 1));
                }
                if (kids == 0 && hasEnd) res.Add(new Point { pos = t.TransformPoint(endpoint), name = t.name + "/end" });
            }
            return res;
        }

        /// <summary>Every bone below the root a garment can be weighted to for this chain to move it.</summary>
        static HashSet<Transform> ChainBones(Component pb, Transform chainRoot, HashSet<Transform> otherRoots)
        {
            var ignore = ObjectList<Transform>(new SerializedObject(pb).FindProperty("ignoreTransforms"));
            var res = new HashSet<Transform>();
            var stack = new Stack<Transform>();
            for (int i = 0; i < chainRoot.childCount; i++) stack.Push(chainRoot.GetChild(i));
            while (stack.Count > 0)
            {
                var t = stack.Pop();
                if (ignore.Contains(t) || otherRoots.Contains(t)) continue;
                res.Add(t);
                for (int i = 0; i < t.childCount; i++) stack.Push(t.GetChild(i));
            }
            return res;
        }

        static string AutoRole(Col col, Component c, Transform hips, Transform legL, Transform legR,
                               Transform[] armL, Transform[] armR, Transform[] chest, HashSet<Transform> stopAt, float size)
        {
            if (!col.Usable) return "";
            var so = new SerializedObject(c);
            var rt = so.FindProperty("rootTransform")?.objectReferenceValue as Transform;
            for (var t = rt != null ? rt : c.transform; t != null; t = t.parent)
            {
                if (stopAt.Contains(t)) return "";
                if (legL != null && t == legL) return RoleThighL;
                if (legR != null && t == legR) return RoleThighR;
                if (armL.Contains(t)) return RoleArmL;
                if (armR.Contains(t)) return RoleArmR;
                if (chest.Contains(t)) return RoleChest;
                if (hips != null && t == hips)
                {
                    if (legL == null || legR == null) return RoleHips;
                    // a collider on the hips bone offset towards one leg is a hip-side capsule
                    var lateral = (legL.position - legR.position).normalized;
                    float side = Vector3.Dot(col.center - hips.position, lateral);
                    if (Mathf.Abs(side) <= HipSideOffset * size) return RoleHips;
                    return side > 0 ? RoleHipSideL : RoleHipSideR;
                }
            }
            return "";
        }

        static Dictionary<string, string> NamedRoles(GcConfig cfg)
        {
            var map = new Dictionary<string, string>();
            void Add(string[] names, string role) { foreach (var n in names ?? new string[0]) if (!string.IsNullOrEmpty(n)) map[n] = role; }
            Add(cfg.thigh_left, RoleThighL); Add(cfg.thigh_right, RoleThighR);
            Add(cfg.hip_side_left, RoleHipSideL); Add(cfg.hip_side_right, RoleHipSideR);
            Add(cfg.hips, RoleHips); Add(cfg.chest, RoleChest);
            Add(cfg.arm_left, RoleArmL); Add(cfg.arm_right, RoleArmR);
            return map;
        }

        // ------------------------------------------------------------------ analysis

        static List<Point> ZonePoints(Ctx ctx, Chain ch)
        {
            if (!ctx.zoneKnown || ch.armDriven) return new List<Point>();
            var near = ctx.cols.Where(c => c.Usable && (c.role == RoleThighL || c.role == RoleThighR || c.role == RoleHipSideL
                                                         || c.role == RoleHipSideR || c.role == RoleHips)).ToList();
            if (near.Count == 0) return new List<Point>();
            float zone = ZoneNear * ctx.size;
            return ch.moving.Where(p =>
            {
                float h = ctx.H(p.pos);
                return h >= ctx.lowH && h <= ctx.highH && near.Any(c => c.Gap(p.pos) < zone);
            }).ToList();
        }

        static bool Covers(Ctx ctx, Chain ch, string role)
        {
            return ch.colliders.Any(c => ctx.colByComp.TryGetValue(c, out var col) && col.role == role);
        }

        static List<string> RequiredThighs(Ctx ctx, Chain ch, List<Point> zone, out float nearestThigh)
        {
            nearestThigh = float.MaxValue;
            var req = new List<string>();
            if (zone.Count == 0) return req;
            foreach (var role in new[] { RoleThighL, RoleThighR })
            {
                var thighs = ctx.cols.Where(c => c.Usable && c.role == role).ToList();
                if (thighs.Count == 0) continue;
                float g = zone.Min(p => thighs.Min(c => c.Gap(p.pos)));
                nearestThigh = Mathf.Min(nearestThigh, g);
                bool rides = (role == RoleThighL && ch.ridesLeg == "L") || (role == RoleThighR && ch.ridesLeg == "R");
                if (g < ThighReach * ctx.size && !rides) req.Add(role);
            }
            return req;
        }

        static ChainRow Describe(Ctx ctx, Chain ch)
        {
            var row = new ChainRow
            {
                root = ctx.root.name,
                chain = ch.path,
                armDriven = ch.armDriven,
                ridesLeg = ch.ridesLeg,
                managed = ch.managed,
                movingPoints = ch.moving.Count,
                radiusMm = ch.radiusWorld * 1000f,
                limit = ch.limit,
                maxAngle = ch.maxAngleX,
                pull = ch.pull,
                gravity = ch.gravity,
                bound = ch.colliders.Select(c => c.gameObject.name).ToArray(),
                required = new string[0], missing = new string[0], added = new string[0],
                rejected = new string[0], notes = new string[0], drives = new string[0],
            };
            if (ch.skip) { row.verdict = "SKIPPED"; return row; }
            var zone = ZonePoints(ctx, ch);
            row.zonePoints = zone.Count;
            row.hipZone = zone.Count > 0;
            float nearest;
            var req = RequiredThighs(ctx, ch, zone, out nearest);
            row.nearestThighMm = nearest == float.MaxValue ? -1f : nearest * 1000f;
            row.required = req.ToArray();
            row.missing = req.Where(r => !Covers(ctx, ch, r)).ToArray();
            row.drives = ctx.garmentBones.Where(kv => kv.Value.Overlaps(ch.bones)).Select(kv => kv.Key).ToArray();
            row.verdict = row.missing.Length == 0 ? "OK" : "MISSING " + string.Join("+", row.missing);
            return row;
        }

        static IEnumerable<string> PushesAtRest(Ctx ctx)
        {
            foreach (var ch in ctx.chains)
            {
                if (ch.skip) continue;
                foreach (var c in ch.colliders)
                {
                    if (!ctx.colByComp.TryGetValue(c, out var col) || !col.Usable) continue;
                    foreach (var p in ch.moving)
                        if (col.Gap(p.pos) - ch.radiusWorld <= 0f)
                            yield return ctx.root.name + "/" + ch.path + "/" + p.name + " vs " + col.path;
                }
            }
        }

        // ------------------------------------------------------------------ planning

        static Plan PlanChain(Ctx ctx, Chain ch, List<Ctx> all, GcConfig cfg, bool retune, Regex firmRx, ChainRow row)
        {
            var plan = new Plan { ctx = ctx, chain = ch };
            var notes = new List<string>();
            var rejected = new List<string>();
            var zone = ZonePoints(ctx, ch);
            bool hipZone = zone.Count > 0;
            var required = new HashSet<string>(row.missing);
            float defaultRadius = cfg.chain_radius > 0f ? cfg.chain_radius : ChainRadius;
            int cap = cfg.max_colliders > 0 ? cfg.max_colliders : MaxColliders;

            // A chain with no colliders yet gets the default collision radius; a chain that already
            // collides keeps its own (raising it could push it out of colliders it already has).
            float radius = ch.radiusWorld;
            if (ch.colliders.Count == 0 && radius < defaultRadius) radius = defaultRadius;
            float reach = ch.reach + ReachSlack * ctx.size;

            if (ch.moving.Count > 0)
            {
                // required thighs first, in L/R order
                foreach (var role in new[] { RoleThighL, RoleThighR })
                {
                    if (!required.Contains(role)) continue;
                    var options = ctx.cols.Where(c => c.Usable && c.role == role).Select(c => new { c, gap = ch.moving.Min(p => c.Gap(p.pos)) }).ToList();
                    var asIs = options.Where(x => x.gap >= radius + GateMargin).OrderBy(x => x.gap).FirstOrDefault();
                    if (asIs != null)
                    {
                        plan.add.Add(asIs.c);
                        notes.Add(asIs.c.comp.gameObject.name + " gap " + Mm(asIs.gap) + " ok");
                        continue;
                    }
                    var best = options.OrderByDescending(x => x.gap).FirstOrDefault();
                    if (best != null && best.gap - FitMargin >= MinRadius)
                    {
                        radius = Mathf.Min(radius, best.gap - FitMargin);
                        plan.radiusShrunk = true;
                        plan.add.Add(best.c);
                        notes.Add(best.c.comp.gameObject.name + " gap " + Mm(best.gap) + " -> radius " + Mm(radius));
                    }
                    else if (best != null)
                    {
                        var blocker = ch.moving.OrderBy(p => best.c.Gap(p.pos)).First();
                        rejected.Add(best.c.comp.gameObject.name + " BLOCKED gap " + Mm(best.gap) + " @" + blocker.name);
                        row.verdict = "BLOCKED " + role + " (needs a fitted collider or a reshape)";
                    }
                }

                // optional colliders up to the cap
                var have = new HashSet<string>(ch.colliders.Select(c => ctx.colByComp.TryGetValue(c, out var col) ? col.role : "").Where(r => r != ""));
                foreach (var a in plan.add) have.Add(a.role);
                var scored = new List<KeyValuePair<float, Col>>();
                foreach (var role in CandidateRoles)
                {
                    if (have.Contains(role) || required.Contains(role)) continue;
                    if (ch.armDriven && (role == RoleThighL || role == RoleThighR)) continue;
                    var opts = ctx.cols.Where(c => c.Usable && c.role == role && !ch.colliders.Contains(c.comp)).ToList();
                    if (opts.Count == 0) continue;
                    var best = opts.Select(c => new { c, gap = ch.moving.Min(p => c.Gap(p.pos)) }).OrderBy(x => x.gap).ToList();
                    var pass = best.FirstOrDefault(x => x.gap >= radius + GateMargin);
                    var nearestOpt = best[0];
                    if (nearestOpt.gap > reach) continue;   // out of reach: pure runtime cost
                    if (pass != null && pass.gap <= reach) scored.Add(new KeyValuePair<float, Col>(pass.gap, pass.c));
                    else rejected.Add(nearestOpt.c.comp.gameObject.name + " " + Mm(nearestOpt.gap));
                }
                IEnumerable<Col> ordered = hipZone
                    ? HipZoneOrder.Select(r => scored.FirstOrDefault(kv => kv.Value.role == r).Value).Where(v => v != null)
                    : scored.OrderBy(kv => kv.Key).Select(kv => kv.Value);
                int total = ch.colliders.Count + plan.add.Count;
                foreach (var c in ordered)
                {
                    if (total >= cap) break;
                    plan.add.Add(c);
                    total++;
                }
            }

            if (Math.Abs(radius - ch.radiusWorld) > 1e-6f && plan.add.Count > 0) plan.newRadiusWorld = radius;
            else plan.radiusShrunk = false;

            // retune vendor-stiff chains (arm chains keep their own, see the sleeve rule)
            bool retuned = false;
            if (retune && !ch.armDriven && ch.pull > StiffPull)
            {
                plan.retune = hipZone
                    ? new[] { 0.15f, 0.35f, 0.05f, 0.25f, 0.2f, 0.1f, 60f }
                    : new[] { 0.25f, 0.40f, 0.08f, 0.20f, 0.2f, 0.1f, 45f };
                retuned = true;
                notes.Add("retuned from pull " + ch.pull.ToString("F2") + " to the garment-flow preset");
            }

            // travel for chains that gain a thigh collider
            bool gainsThigh = plan.add.Any(c => c.role == RoleThighL || c.role == RoleThighR);
            string limitAfter = retuned ? "Angle" : ch.limit;
            float angleAfter = retuned ? plan.retune[6] : ch.maxAngleX;
            if (gainsThigh && limitAfter == "Angle")
            {
                var reference = ReferenceTravel(ctx, ch, all, plan.add.Where(c => c.role == RoleThighL || c.role == RoleThighR).Select(c => c.role).ToList());
                if (reference.HasValue)
                {
                    if (Math.Abs(reference.Value - angleAfter) > 0.01f) plan.newMaxAngle = reference.Value;
                    notes.Add("catches up with another root's same chain (travel " + reference.Value.ToString("F0") + ")");
                }
                else if (angleAfter < MinTravel)
                {
                    plan.newMaxAngle = MinTravel;
                    notes.Add("angle " + angleAfter.ToString("F0") + " -> " + MinTravel.ToString("F0"));
                }
            }

            // firm hold on chains this tool manages
            if (firmRx != null && firmRx.IsMatch(ch.root.name))
            {
                if (ch.managed || retuned) { plan.firm = true; notes.Add("firm hold (pull 0.25, gravity 0.05)"); }
                else notes.Add("firm SKIPPED: not a managed chain (hand-tuned or never retuned by this tool)");
            }

            // never create a push at rest: check the final radius against every collider the chain will have
            if (plan.add.Count > 0 || plan.newRadiusWorld.HasValue)
            {
                float finalR = plan.newRadiusWorld ?? ch.radiusWorld;
                var existing = new HashSet<string>(ch.colliders.Where(c => ctx.colByComp.ContainsKey(c))
                    .SelectMany(c => ch.moving.Where(p => ctx.colByComp[c].Usable && ctx.colByComp[c].Gap(p.pos) - ch.radiusWorld <= 0f)
                                              .Select(p => p.name + "|" + ctx.colByComp[c].path)));
                var fresh = new List<string>();
                foreach (var c in ch.colliders.Where(cc => ctx.colByComp.ContainsKey(cc)).Select(cc => ctx.colByComp[cc]).Concat(plan.add))
                {
                    if (!c.Usable) continue;
                    foreach (var p in ch.moving)
                        if (c.Gap(p.pos) - finalR <= 0f && !existing.Contains(p.name + "|" + c.path)) fresh.Add(p.name + " vs " + c.path);
                }
                if (fresh.Count > 0)
                {
                    notes.Add("plan dropped: it would push " + string.Join(", ", fresh.Take(4).ToArray()) + " at rest");
                    plan.add.Clear();
                    plan.newRadiusWorld = null;
                    plan.newMaxAngle = null;
                    row.verdict = "BLOCKED (plan would push at rest)";
                }
            }

            row.added = plan.add.Select(c => c.comp.gameObject.name).ToArray();
            row.rejected = rejected.ToArray();
            row.notes = notes.ToArray();
            bool changes = plan.add.Count > 0 || plan.newRadiusWorld.HasValue || plan.newMaxAngle.HasValue || plan.retune != null || plan.firm;
            return changes ? plan : null;
        }

        /// <summary>Travel of the same chain on another root that already covers these thighs, if any.</summary>
        static float? ReferenceTravel(Ctx ctx, Chain ch, List<Ctx> all, List<string> roles)
        {
            foreach (var other in all)
            {
                if (other == ctx) continue;
                var twin = other.chains.FirstOrDefault(c => c.path == ch.path);
                if (twin == null || twin.limit != "Angle") continue;
                if (roles.All(r => Covers(other, twin, r))) return twin.maxAngleX;
            }
            return null;
        }

        static void Execute(Plan p, ManagedList managed)
        {
            var so = new SerializedObject(p.chain.comp);
            if (p.add.Count > 0)
            {
                var list = so.FindProperty("colliders");
                foreach (var c in p.add)
                {
                    int slot = -1;
                    for (int i = 0; i < list.arraySize; i++)
                        if (list.GetArrayElementAtIndex(i).objectReferenceValue == null) { slot = i; break; }
                    if (slot < 0) { slot = list.arraySize; list.arraySize = slot + 1; }
                    list.GetArrayElementAtIndex(slot).objectReferenceValue = c.comp;
                }
            }
            if (p.newRadiusWorld.HasValue && p.chain.radiusFactor > 1e-6f)
                so.FindProperty("radius").floatValue = p.newRadiusWorld.Value / p.chain.radiusFactor;
            if (p.retune != null)
            {
                SetFloat(so, "pull", p.retune[0]);
                SetFloat(so, "spring", p.retune[1]);
                SetFloat(so, "stiffness", p.retune[2]);
                SetFloat(so, "gravity", p.retune[3]);
                SetFloat(so, "gravityFalloff", p.retune[4]);
                SetFloat(so, "immobile", p.retune[5]);
                SetEnum(so, "limitType", "Angle");
                SetFloat(so, "maxAngleX", p.retune[6]);
                if (!managed.chains.Contains(p.chain.path)) managed.chains.Add(p.chain.path);
            }
            if (p.newMaxAngle.HasValue) SetFloat(so, "maxAngleX", p.newMaxAngle.Value);
            if (p.firm)
            {
                SetFloat(so, "pull", 0.25f);
                SetFloat(so, "gravity", 0.05f);
            }
            so.ApplyModifiedProperties();
            if (PrefabUtility.IsPartOfPrefabInstance(p.chain.comp)) PrefabUtility.RecordPrefabInstancePropertyModifications(p.chain.comp);
            EditorUtility.SetDirty(p.chain.comp);
            Log("changed " + p.ctx.root.name + " / " + p.chain.path + ": added [" + string.Join(",", p.add.Select(c => c.comp.gameObject.name).ToArray()) + "]"
                + (p.newRadiusWorld.HasValue ? " radius " + Mm(p.newRadiusWorld.Value) : "")
                + (p.newMaxAngle.HasValue ? " maxAngle " + p.newMaxAngle.Value.ToString("F0") : "")
                + (p.retune != null ? " retuned" : "") + (p.firm ? " firm" : ""));
        }

        // ------------------------------------------------------------------ inputs

        static List<GameObject> ResolveRoots(Scene scene, List<string> names)
        {
            var all = AvatarRoots.FindAll(scene).Where(r => !r.name.StartsWith("VRCF Test Copy")).ToList();
            if (names == null || names.Count == 0)
            {
                if (all.Count == 0) throw new Exception("no avatar root (VRCAvatarDescriptor) in scene '" + scene.path + "'");
                return all;
            }
            var res = new List<GameObject>();
            foreach (var n in names)
            {
                var hits = all.Where(r => r.name == n).ToList();
                if (hits.Count != 1) throw new Exception((hits.Count == 0 ? "no avatar root named '" : "several avatar roots named '") + n + "'. Candidates: " + AvatarRoots.Describe(all));
                res.Add(hits[0]);
            }
            return res;
        }

        static GcConfig LoadConfig(string explicitPath, out string source)
        {
            var candidates = new List<string>();
            if (!string.IsNullOrEmpty(explicitPath)) candidates.Add(explicitPath);
            candidates.Add(PROJECT_CONFIG);
            candidates.Add(Path.Combine(PipelineConfig.GetHomeDir(), HOME_CONFIG));
            foreach (var p in candidates)
            {
                if (!File.Exists(p))
                {
                    if (p == explicitPath) throw new FileNotFoundException("config not found: " + p);
                    continue;
                }
                var cfg = JsonUtility.FromJson<GcConfig>(File.ReadAllText(p));
                if (cfg == null) throw new Exception("could not parse " + p);
                source = p.Replace('\\', '/');
                return cfg;
            }
            source = "defaults";
            return new GcConfig();
        }

        static ManagedList LoadManaged()
        {
            if (!File.Exists(MANAGED_FILE)) return new ManagedList();
            try { return JsonUtility.FromJson<ManagedList>(File.ReadAllText(MANAGED_FILE)) ?? new ManagedList(); }
            catch { return new ManagedList(); }
        }

        static void SaveManaged(ManagedList managed)
        {
            if (managed.chains.Count == 0 && !File.Exists(MANAGED_FILE)) return;
            Directory.CreateDirectory(Path.GetDirectoryName(MANAGED_FILE));
            managed.chains.Sort(StringComparer.Ordinal);
            File.WriteAllText(MANAGED_FILE, JsonUtility.ToJson(managed, true));
            AssetDatabase.ImportAsset(MANAGED_FILE);
        }

        /// <summary>
        /// Chain-root paths of the base avatar, from its PhysBone snapshot: -baseSnapshot, the
        /// config's base_snapshot, the args file's physbone_snapshot_json, then
        /// &lt;home&gt;/physbone_snapshots/&lt;profile&gt;/&lt;root&gt;.json, then the only snapshot in that folder.
        /// </summary>
        static HashSet<string> LoadBaseChains(string explicitPath, GcConfig cfg, List<GameObject> roots, out string source, List<string> warnings)
        {
            var result = new HashSet<string>();
            source = "none";
            var args = OutfitPipeline.TryLoadArgs();
            var paths = new List<string>();
            if (!string.IsNullOrEmpty(explicitPath)) paths.Add(explicitPath);
            if (!string.IsNullOrEmpty(cfg.base_snapshot)) paths.Add(cfg.base_snapshot);
            if (!string.IsNullOrEmpty(args?.physbone_snapshot_json)) paths.Add(args.physbone_snapshot_json);
            var dir = Path.Combine(PipelineConfig.GetHomeDir(), PipelineConfig.PHYSBONE_SNAPSHOT_SUBDIR, PhysBoneSnapshot.ResolveProfileName(args));
            foreach (var r in roots) paths.Add(Path.Combine(dir, r.name + ".json"));
            if (Directory.Exists(dir))
            {
                var files = Directory.GetFiles(dir, "*.json");
                if (files.Length == 1) paths.Add(files[0]);
            }
            foreach (var p in paths)
            {
                if (!File.Exists(p))
                {
                    if (p == explicitPath) throw new FileNotFoundException("base snapshot not found: " + p);
                    continue;
                }
                try
                {
                    var root = MiniJson.Parse(File.ReadAllText(p)) as Dictionary<string, object>;
                    var comps = root?.GetOrDefault("components") as List<object>;
                    if (comps == null) continue;
                    foreach (var o in comps)
                    {
                        var c = o as Dictionary<string, object>;
                        var type = c?.GetOrDefault("type") as string;
                        if (type == null || !(type == PHYSBONE_TYPE || type.EndsWith(".VRCPhysBone"))) continue;
                        var compPath = c.GetOrDefault("path") as string;
                        string rootPath = null;
                        if (c.GetOrDefault("fields") is List<object> fields)
                            foreach (var f in fields)
                                if (f is Dictionary<string, object> fd && (fd.GetOrDefault("name") as string) == "rootTransform")
                                    rootPath = fd.GetOrDefault("value") as string;
                        result.Add(!string.IsNullOrEmpty(rootPath) ? rootPath : compPath ?? "");
                    }
                    source = p.Replace('\\', '/');
                    return result;
                }
                catch (Exception e)
                {
                    warnings.Add("could not read base snapshot " + p + ": " + e.Message);
                }
            }
            return result;
        }

        // ------------------------------------------------------------------ helpers

        /// <summary>Humanoid bone via the Animator, or the avatar's human description when inactive. No name guessing.</summary>
        internal static Transform Human(GameObject root, HumanBodyBones bone)
        {
            var animator = root.GetComponent<Animator>();
            if (animator == null) animator = root.GetComponentInChildren<Animator>(true);
            if (animator == null) return null;
            if (animator.isActiveAndEnabled && animator.isHuman)
            {
                try
                {
                    var t = animator.GetBoneTransform(bone);
                    if (t != null) return t;
                }
                catch { }
            }
            var avatar = animator.avatar;
            if (avatar == null || !avatar.isHuman) return null;
            string humanName = HumanTrait.BoneName[(int)bone];
            foreach (var hb in avatar.humanDescription.human)
            {
                if (hb.humanName != humanName) continue;
                foreach (var t in root.GetComponentsInChildren<Transform>(true))
                    if (t.name == hb.boneName) return t;
            }
            return null;
        }

        static HashSet<Transform> HumanBoneSet(GameObject root)
        {
            var set = new HashSet<Transform>();
            foreach (HumanBodyBones b in Enum.GetValues(typeof(HumanBodyBones)))
            {
                if (b == HumanBodyBones.LastBone) continue;
                var t = Human(root, b);
                if (t != null) set.Add(t);
            }
            return set;
        }

        static bool IsUnder(Transform t, Transform ancestor)
        {
            for (var cur = t; cur != null; cur = cur.parent) if (cur == ancestor) return true;
            return false;
        }

        static string HierarchyPath(Transform t, Transform root)
        {
            return t == root ? "" : AnimationUtility.CalculateTransformPath(t, root);
        }

        static string EnumName(SerializedProperty p)
        {
            if (p == null || p.propertyType != SerializedPropertyType.Enum) return "";
            var names = p.enumNames;
            return p.enumValueIndex >= 0 && p.enumValueIndex < names.Length ? names[p.enumValueIndex] : "";
        }

        static void SetEnum(SerializedObject so, string field, string value)
        {
            var p = so.FindProperty(field);
            if (p == null || p.propertyType != SerializedPropertyType.Enum) return;
            int i = Array.IndexOf(p.enumNames, value);
            if (i >= 0) p.enumValueIndex = i;
        }

        static void SetFloat(SerializedObject so, string field, float value)
        {
            var p = so.FindProperty(field);
            if (p != null && p.propertyType == SerializedPropertyType.Float) p.floatValue = value;
        }

        static HashSet<T> ObjectList<T>(SerializedProperty p) where T : UnityEngine.Object
        {
            var set = new HashSet<T>();
            if (p == null || !p.isArray) return set;
            for (int i = 0; i < p.arraySize; i++)
                if (p.GetArrayElementAtIndex(i).objectReferenceValue is T t && t != null) set.Add(t);
            return set;
        }

        /// <summary>Largest value of the radius curve over the chain (1 when there is no curve).</summary>
        static float CurveMax(SerializedProperty p)
        {
            if (p == null || p.propertyType != SerializedPropertyType.AnimationCurve) return 1f;
            var curve = p.animationCurveValue;
            if (curve == null || curve.length == 0) return 1f;
            float max = 0f;
            for (int i = 0; i <= 20; i++) max = Mathf.Max(max, curve.Evaluate(i / 20f));
            return max > 0f ? max : 1f;
        }

        static float MaxAbs(Vector3 v) { return Mathf.Max(Mathf.Abs(v.x), Mathf.Max(Mathf.Abs(v.y), Mathf.Abs(v.z))); }

        static string Mm(float metres) { return (metres * 1000f).ToString("F1") + "mm"; }

        static void Log(string message) { Debug.Log(TAG + " " + message.Replace('\n', ' ')); }

        static string GetArg(string flag)
        {
            var a = Environment.GetCommandLineArgs();
            for (int i = 0; i < a.Length - 1; i++) if (string.Equals(a[i], flag, StringComparison.OrdinalIgnoreCase)) return a[i + 1];
            return null;
        }

        static List<string> GetArgs(string flag)
        {
            var res = new List<string>();
            var a = Environment.GetCommandLineArgs();
            for (int i = 0; i < a.Length - 1; i++) if (string.Equals(a[i], flag, StringComparison.OrdinalIgnoreCase)) res.Add(a[i + 1]);
            return res;
        }

        static bool HasArg(string flag)
        {
            return Environment.GetCommandLineArgs().Any(a => string.Equals(a, flag, StringComparison.OrdinalIgnoreCase));
        }
    }
}
