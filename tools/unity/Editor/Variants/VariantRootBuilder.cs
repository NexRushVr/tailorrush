// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;
using Debug = UnityEngine.Debug;
using Object = UnityEngine.Object;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Rebuilds derived avatar roots from variants.json. The main root is the source of
    /// truth; every variant root is a fresh copy of its source with the variant's
    /// operations applied, so anything done by hand on a variant root is replaced on
    /// the next rebuild.
    ///
    /// Per variant:
    ///   1. Resolve the blueprint id before touching the scene: the spec value, else the
    ///      id the existing variant root carries, else (for a mobile variant with
    ///      platform_pair_of) the PC root's id. Conflicting or duplicated ids fail the
    ///      variant and leave the scene alone.
    ///   2. Clone the source, clear every blueprint id the clone inherited, then apply
    ///      remove_vrcfury_toggles, drop, set_active, material_swaps, blendshapes.
    ///   3. Only when every operation succeeded: replace the old root (keeping its
    ///      position, parent, sibling order and active state) and pin the id.
    /// Idempotent: running it twice gives the same scene.
    /// </summary>
    public static class VariantRootBuilder
    {
        const string Tool = "rebuild";
        const string BuildingSuffix = " (building)";
        const float NewRootSpacing = 1.5f;
        const int MaxReferenceLogLines = 20;

        // VRChat built-in animator parameters. A titled VRCFury toggle driven by one of
        // these gets a menu item on copied roots, which fails SDK upload validation.
        static readonly HashSet<string> BuiltinParameters = new HashSet<string>(StringComparer.Ordinal)
        {
            "IsLocal", "PreviewMode", "Viseme", "Voice", "GestureLeft", "GestureRight", "GestureLeftWeight",
            "GestureRightWeight", "AngularY", "VelocityX", "VelocityY", "VelocityZ", "VelocityMagnitude", "Upright",
            "Grounded", "Seated", "AFK", "TrackingType", "VRMode", "MuteSelf", "InStation", "Earmuffs",
            "IsOnFriendsList", "AvatarVersion", "IsAnimatorEnabled", "ScaleModified", "ScaleFactor",
            "ScaleFactorInverse", "EyeHeightAsMeters", "EyeHeightAsPercent"
        };

        sealed class Outcome
        {
            public bool Ok;
            public string Summary;
        }

        sealed class OpCounts
        {
            public int Errors, Warnings, TogglesRemoved, Dropped, ActiveChanged, SlotsSwapped, ShapesSet, RefsRemapped;
        }

        // ------------------------------------------------------------------ menus

        [MenuItem(VariantsPaths.MenuRoot + "Rebuild All", false, 1)]
        static void RebuildAllMenu() { RebuildAll(); }

        [MenuItem(VariantsPaths.MenuRoot + "Rebuild Selected", false, 2)]
        static void RebuildSelectedMenu() { RebuildSelected(); }

        [MenuItem(VariantsPaths.MenuRoot + "Rebuild By Name...", false, 3)]
        static void RebuildByNameMenu() { VariantRebuildWindow.Open(); }

        [MenuItem(VariantsPaths.MenuRoot + "Validate Spec", false, 20)]
        static void ValidateMenu() { Validate(); }

        // ------------------------------------------------------------------ public entry points (MCP-safe)

        /// <summary>Rebuilds every variant in the spec. Saves the scene.</summary>
        public static string RebuildAll(string specPath = null)
        {
            return Execute(specPath, null, false).Summary;
        }

        /// <summary>Rebuilds one variant by its root name. Saves the scene.</summary>
        public static string RebuildByName(string variantName, string specPath = null)
        {
            return Execute(specPath, new List<string> { variantName ?? "" }, false).Summary;
        }

        /// <summary>Rebuilds the variants whose roots are selected in the Hierarchy.</summary>
        public static string RebuildSelected(string specPath = null)
        {
            var names = new List<string>();
            foreach (var go in Selection.gameObjects)
            {
                var owner = SceneAvatars.OwningRoot(go.transform);
                var n = owner != null ? owner.name : go.transform.root.name;
                if (!names.Contains(n)) names.Add(n);
            }
            if (names.Count == 0)
            {
                VariantsLog.Fail(Tool, "select a variant root (or anything under it) in the Hierarchy first");
                return "ERROR: nothing selected";
            }
            return Execute(specPath, names, false).Summary;
        }

        /// <summary>Checks the spec against the scene without changing anything.</summary>
        public static string Validate(string specPath = null)
        {
            return Execute(specPath, null, true).Summary;
        }

        /// <summary>
        /// -executeMethod AvatarPipeline.Variants.VariantRootBuilder.RunBatch
        ///   [-scene Assets/.../Scene.unity] [-variantSpec path] [-variant "Name"]... [-validateOnly]
        /// </summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                var names = VariantsArgs.GetAll("-variant");
                return Execute(null, names.Count > 0 ? names : null, VariantsArgs.Has("-validateOnly")).Ok;
            });
        }

        // ------------------------------------------------------------------ run

        static Outcome Execute(string specPathArg, IList<string> only, bool validateOnly)
        {
            string tool = validateOnly ? "validate" : Tool;
            var timer = Stopwatch.StartNew();

            if (EditorApplication.isPlayingOrWillChangePlaymode) return Failed(tool, "exit play mode first");
            if (EditorApplication.isCompiling) return Failed(tool, "wait until script compilation has finished");

            string specPath = VariantSpecIO.ResolvePath(specPathArg);
            var errors = new List<string>();
            var warnings = new List<string>();
            var spec = VariantSpecIO.Load(specPath, errors, warnings);
            foreach (var w in warnings) VariantsLog.Warn("spec", w);
            foreach (var e in errors) VariantsLog.Error("spec", e);
            if (spec == null || errors.Count > 0)
                return Failed(tool, specPath + " has " + Math.Max(1, errors.Count) + " error(s); nothing was changed");

            var scene = SceneManager.GetActiveScene();
            var structural = ValidateStructure(spec, scene);
            foreach (var e in structural) VariantsLog.Error(tool, e);
            if (structural.Count > 0) return Failed(tool, "the spec does not match the scene (" + structural.Count + " problem(s)); nothing was changed");

            var selected = new List<VariantDefinition>();
            if (only == null)
            {
                selected.AddRange(spec.variants);
            }
            else
            {
                int unknown = 0;
                foreach (var n in only)
                {
                    if (n == spec.main_root)
                    {
                        VariantsLog.Warn(tool, "'" + n + "' is the main root (the source of truth); it is never rebuilt");
                        continue;
                    }
                    var v = spec.Find(n);
                    if (v == null)
                    {
                        VariantsLog.Error(tool, "no variant named '" + n + "' in " + specPath);
                        unknown++;
                        continue;
                    }
                    if (!selected.Contains(v)) selected.Add(v);
                }
                if (unknown > 0) return Failed(tool, unknown + " unknown variant name(s); nothing was changed");
                if (selected.Count == 0) return Failed(tool, "nothing to rebuild");
            }

            if (!validateOnly) SweepLeftovers(scene);

            // sources before the variants derived from them (LINQ OrderBy is stable)
            selected = selected.OrderBy(v => Depth(spec, v)).ToList();

            bool specDirty = false;
            var done = new List<string>();
            var failed = new List<string>();
            foreach (var v in selected)
            {
                string failedAncestor = FailedAncestor(spec, v, failed);
                if (failedAncestor != null)
                {
                    VariantsLog.Error(tool, "'" + v.name + "' skipped: its source '" + failedAncestor + "' failed in this run");
                    failed.Add(v.name);
                    continue;
                }
                bool ok;
                try
                {
                    ok = BuildOne(spec, v, Array.IndexOf(spec.variants, v), scene, validateOnly, ref specDirty);
                }
                catch (Exception e)
                {
                    VariantsLog.Error(tool, "'" + v.name + "': " + e.GetType().Name + ": " + e.Message);
                    Debug.LogException(e);
                    ok = false;
                }
                if (ok) done.Add(v.name);
                else failed.Add(v.name);
            }

            if (!validateOnly && done.Count > 0)
            {
                VariantsBatch.SaveSceneQuietly(scene, tool);
                AssetDatabase.SaveAssets();
            }
            if (specDirty) VariantSpecIO.Save(spec, specPath);

            if (!validateOnly && only != null)
            {
                foreach (var name in done)
                    foreach (var dep in spec.variants)
                        if (spec.SourceOf(dep) == name && !selected.Contains(dep))
                            VariantsLog.Info(tool, "'" + dep.name + "' is built from '" + name + "'; rebuild it too to pick up this change");
            }

            int roots = SceneAvatars.AllRoots(scene).Count;
            if (!validateOnly && roots > 2)
                VariantsLog.Info(tool, "reminder: the scene holds " + roots + " avatar roots; deactivate the ones you are not testing before entering play mode (every active root slows play mode down)");

            var payload = new JsonOut()
                .Str("tool", "variants." + tool)
                .Str("spec", specPath)
                .Str("scene", scene.path)
                .Strs(validateOnly ? "valid" : "rebuilt", done)
                .Strs("failed", failed)
                .Num("seconds", Math.Round(timer.Elapsed.TotalSeconds, 1));

            if (failed.Count > 0)
            {
                VariantsLog.Info(tool, "result " + payload);
                return Failed(tool, failed.Count + " variant(s) failed: " + string.Join(", ", failed.ToArray()) + " (see the ERROR lines above)");
            }
            VariantsLog.Done(payload);
            return new Outcome
            {
                Ok = true,
                Summary = (validateOnly ? "valid: " : "rebuilt: ") + done.Count + " variant(s)" + (done.Count > 0 ? " (" + string.Join(", ", done.ToArray()) + ")" : "")
            };
        }

        static Outcome Failed(string tool, string message)
        {
            VariantsLog.Fail(tool, message);
            return new Outcome { Ok = false, Summary = "ERROR: " + message };
        }

        /// <summary>Removes VRCFury test copies and half-built roots left by a crashed run.</summary>
        static void SweepLeftovers(Scene scene)
        {
            foreach (var go in scene.GetRootGameObjects())
            {
                bool testCopy = go.name.StartsWith(SceneAvatars.TestCopyPrefix, StringComparison.Ordinal);
                bool halfBuilt = go.name.EndsWith(BuildingSuffix, StringComparison.Ordinal) && SceneAvatars.HasDescriptor(go);
                if (!testCopy && !halfBuilt) continue;
                VariantsLog.Info(Tool, "deleting leftover root '" + go.name + "'" + (testCopy ? " (stale VRCFury test copy)" : " (interrupted rebuild)"));
                Object.DestroyImmediate(go);
            }
        }

        /// <summary>Spec-level checks that need no cloning.</summary>
        static List<string> ValidateStructure(VariantSpec spec, Scene scene)
        {
            var problems = new List<string>();
            if (string.IsNullOrEmpty(spec.main_root))
            {
                problems.Add("main_root is empty");
            }
            else
            {
                string err;
                if (SceneAvatars.FindUnique(scene, spec.main_root, out err) == null) problems.Add("main_root: " + err);
            }

            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var v in spec.variants)
            {
                string label = "variant '" + v.name + "'";
                if (string.IsNullOrEmpty(v.name)) { problems.Add("a variant has an empty name"); continue; }
                if (!seen.Add(v.name)) problems.Add(label + " is listed more than once");
                if (v.name == spec.main_root) problems.Add(label + " has the same name as main_root");
                if (v.name.EndsWith(BuildingSuffix, StringComparison.Ordinal) || v.name.StartsWith(SceneAvatars.TestCopyPrefix, StringComparison.Ordinal))
                    problems.Add(label + " uses a reserved name");

                string source = spec.SourceOf(v);
                if (source == v.name) problems.Add(label + " uses itself as source");
                else if (source != spec.main_root && spec.Find(source) == null) problems.Add(label + ": source '" + source + "' is neither main_root nor a variant");
                if (Depth(spec, v) < 0) problems.Add(label + ": its source chain loops back to itself");

                if (!string.IsNullOrEmpty(v.platform_pair_of))
                {
                    var pair = spec.Find(v.platform_pair_of);
                    if (v.platform_pair_of == v.name) problems.Add(label + " is its own platform pair");
                    else if (v.platform_pair_of != spec.main_root && pair == null) problems.Add(label + ": platform_pair_of '" + v.platform_pair_of + "' is neither main_root nor a variant");
                    else if (pair != null && !string.IsNullOrEmpty(pair.platform_pair_of)) problems.Add(label + ": its pair '" + pair.name + "' is itself paired; point both mobile variants at the PC root");
                }

                string id = VariantSpecIO.NormalizeId(v.blueprint_id);
                if (id != "" && !BlueprintGuard.IsValidFormat(id)) problems.Add(label + ": blueprint_id '" + id + "' is not an avtr_ id");
            }

            foreach (var a in spec.variants)
            {
                string id = VariantSpecIO.NormalizeId(a.blueprint_id);
                if (id == "") continue;
                var group = BlueprintGuard.PairGroup(spec, a.name);
                foreach (var b in spec.variants)
                {
                    if (string.CompareOrdinal(a.name, b.name) >= 0) continue;
                    if (VariantSpecIO.NormalizeId(b.blueprint_id) == id && !group.Contains(b.name))
                        problems.Add("variants '" + a.name + "' and '" + b.name + "' record the same blueprint id " + id);
                }
            }
            return problems;
        }

        /// <summary>Number of variant hops to the main root; -1 on a cycle.</summary>
        static int Depth(VariantSpec spec, VariantDefinition v)
        {
            var seen = new HashSet<string>(StringComparer.Ordinal);
            int depth = 0;
            var cur = v;
            while (true)
            {
                if (!seen.Add(cur.name)) return -1;
                string source = spec.SourceOf(cur);
                if (source == spec.main_root) return depth;
                var next = spec.Find(source);
                if (next == null) return depth;
                depth++;
                cur = next;
            }
        }

        static string FailedAncestor(VariantSpec spec, VariantDefinition v, List<string> failed)
        {
            var seen = new HashSet<string>(StringComparer.Ordinal);
            var cur = spec.Find(spec.SourceOf(v));
            while (cur != null && seen.Add(cur.name))
            {
                if (failed.Contains(cur.name)) return cur.name;
                cur = spec.Find(spec.SourceOf(cur));
            }
            return null;
        }

        // ------------------------------------------------------------------ one variant

        static bool BuildOne(VariantSpec spec, VariantDefinition v, int index, Scene scene, bool validateOnly, ref bool specDirty)
        {
            string tool = validateOnly ? "validate" : Tool;
            string label = "'" + v.name + "'";
            string sourceName = spec.SourceOf(v);

            var existing = SceneAvatars.Named(scene, v.name);
            if (existing.Count > 1)
            {
                VariantsLog.Error(tool, label + ": " + existing.Count + " roots already carry this name; delete the extras first");
                return false;
            }
            GameObject old = existing.Count == 1 ? existing[0] : null;

            string err;
            var source = SceneAvatars.FindUnique(scene, sourceName, out err);
            if (source == null)
            {
                VariantsLog.Error(tool, label + ": source " + err + (spec.Find(sourceName) != null ? " (rebuild that variant first)" : ""));
                return false;
            }

            // ---- blueprint id, decided before the scene changes ----
            string specId = VariantSpecIO.NormalizeId(v.blueprint_id);
            if (v.blueprint_id == VariantSpecIO.PlaceholderBlueprintId)
                VariantsLog.Info(tool, label + ": blueprint_id is the documentation placeholder; treated as empty");
            string sceneId = old != null ? VariantSpecIO.NormalizeId(SceneAvatars.GetBlueprintId(old)) : "";
            if (specId != "" && sceneId != "" && specId != sceneId)
            {
                VariantsLog.Error(tool, label + ": the spec records " + specId + " but the existing root carries " + sceneId + "; fix one of them by hand (nothing was changed)");
                return false;
            }
            string id = specId != "" ? specId : sceneId;
            string origin = specId != "" ? "spec" : (sceneId != "" ? "existing root" : "");
            bool fromPair = false;
            if (!string.IsNullOrEmpty(v.platform_pair_of))
            {
                string pairError;
                string pairId = BlueprintGuard.PairIdFor(spec, v.platform_pair_of, scene, out pairError);
                if (pairError != null)
                {
                    VariantsLog.Error(tool, label + ": " + pairError);
                    return false;
                }
                if (id == "" && pairId != "")
                {
                    id = pairId;
                    fromPair = true;
                    origin = "platform pair '" + v.platform_pair_of + "'";
                }
                else if (id != "" && pairId != "" && id != pairId)
                {
                    VariantsLog.Error(tool, label + ": carries " + id + " but its platform pair '" + v.platform_pair_of + "' has " + pairId + "; a cross-platform pair must share one id (nothing was changed)");
                    return false;
                }
                else if (pairId == "")
                {
                    VariantsLog.Info(tool, label + ": platform pair '" + v.platform_pair_of + "' has no blueprint id yet; upload that PC root first, then rebuild this variant to pin the shared id");
                }
            }
            if (id != "" && !BlueprintGuard.IsValidFormat(id))
            {
                VariantsLog.Error(tool, label + ": blueprint id '" + id + "' is malformed (nothing was changed)");
                return false;
            }
            if (id != "")
            {
                var ignore = new List<GameObject>();
                if (old != null) ignore.Add(old);
                var conflicts = BlueprintGuard.FindConflicts(id, v.name, spec, scene, ignore);
                if (conflicts.Count > 0)
                {
                    VariantsLog.Error(tool, label + ": blueprint id " + id + " is also used by " + string.Join(", ", conflicts.ToArray()) + "; two roots with one id publish over each other (nothing was changed)");
                    return false;
                }
            }

            if (validateOnly)
            {
                VariantsLog.Info(tool, label + ": ok (source '" + sourceName + "', " + CountOps(v) + " operation(s), blueprint " + (id == "" ? "NEW" : id + " from " + origin) + ")");
                return true;
            }

            // ---- build on a temporary clone; the old root stays until everything worked ----
            var timer = Stopwatch.StartNew();
            var clone = Object.Instantiate(source);
            clone.name = v.name + BuildingSuffix;
            var ops = new OpCounts();
            bool keep;
            try
            {
                ClearInheritedIds(clone, sourceName, label);
                if (id != "" && SceneAvatars.PipelineManagerOf(clone) == null)
                {
                    VariantsLog.Error(Tool, label + ": the source root has no PipelineManager, so blueprint " + id + " cannot be pinned; add one to '" + sourceName + "' and rebuild");
                    ops.Errors++;
                }
                RemoveToggles(clone, v, ops, label);
                Drop(clone, v, ops, label);
                ApplyActive(clone, v, ops, label);
                SwapMaterials(clone, v, ops, label);
                ApplyBlendshapes(clone, v, ops, label);
                CheckGlobalParameterToggles(clone, ops, label);
                ScanReferences(clone, source, ops, label);
                keep = ops.Errors == 0;
            }
            catch (Exception e)
            {
                VariantsLog.Error(Tool, label + ": " + e.GetType().Name + ": " + e.Message);
                Debug.LogException(e);
                keep = false;
            }
            if (!keep)
            {
                Object.DestroyImmediate(clone);
                VariantsLog.Error(Tool, label + ": not rebuilt (" + ops.Errors + " error(s)); " + (old != null ? "the existing root was left untouched" : "no root was created"));
                return false;
            }

            // ---- swap in ----
            Transform parent = null;
            int sibling = -1;
            bool active = false;
            Vector3 position;
            Quaternion rotation;
            if (old != null)
            {
                parent = old.transform.parent;
                sibling = old.transform.GetSiblingIndex();
                active = old.activeSelf;
                position = old.transform.position;
                rotation = old.transform.rotation;
                Object.DestroyImmediate(old);
            }
            else
            {
                string mainErr;
                var main = SceneAvatars.FindUnique(scene, spec.main_root, out mainErr);
                var anchor = main != null ? main.transform : source.transform;
                position = anchor.position + Vector3.right * NewRootSpacing * (index + 1);
                rotation = source.transform.rotation;
            }
            clone.transform.SetParent(parent, true);
            clone.transform.position = position;
            clone.transform.rotation = rotation;
            if (sibling >= 0) clone.transform.SetSiblingIndex(sibling);
            clone.name = v.name;
            clone.SetActive(active);

            if (id != "")
            {
                var pm = SceneAvatars.PipelineManagerOf(clone);
                if (!SceneAvatars.SetBlueprintId(pm, id))
                {
                    VariantsLog.Error(Tool, label + ": could not pin blueprint " + id + " on the new root; set it by hand before uploading");
                    return false;
                }
                if (!fromPair && specId == "")
                {
                    v.blueprint_id = id;
                    specDirty = true;
                    VariantsLog.Info(Tool, label + ": recorded blueprint " + id + " (found on the existing root) in the spec");
                }
            }

            VariantsLog.Info(Tool, label + ": rebuilt from '" + sourceName + "' in " + timer.Elapsed.TotalSeconds.ToString("0.0") + "s"
                + " (toggles removed " + ops.TogglesRemoved + ", objects dropped " + ops.Dropped + ", active changed " + ops.ActiveChanged
                + ", slots swapped " + ops.SlotsSwapped + ", blendshapes set " + ops.ShapesSet + ", references remapped " + ops.RefsRemapped
                + ", warnings " + ops.Warnings + ") blueprint " + (id == "" ? "NEW (the first upload mints it)" : id + " from " + origin)
                + (old == null ? ", new root placed at x+" + (NewRootSpacing * (index + 1)).ToString("0.0") + "m and left inactive" : ""));
            return true;
        }

        static int CountOps(VariantDefinition v)
        {
            return v.drop.Length + v.set_active.Length + v.material_swaps.Length + v.blendshapes.Length + v.remove_vrcfury_toggles.Length;
        }

        static string Rel(Transform t, GameObject root)
        {
            if (t == null) return "(none)";
            if (t == root.transform) return "(root)";
            return HierarchyQuery.RelativePath(t, root.transform);
        }

        static string Abbrev(List<string> items, int max)
        {
            if (items.Count <= max) return string.Join(", ", items.ToArray());
            return string.Join(", ", items.Take(max).ToArray()) + " (+" + (items.Count - max) + " more)";
        }

        // ------------------------------------------------------------------ operations

        static void ClearInheritedIds(GameObject clone, string sourceName, string label)
        {
            var type = VariantsTypes.Find(VariantsTypes.PipelineManager);
            if (type == null) return;
            foreach (var pm in clone.GetComponentsInChildren(type, true))
            {
                string inherited = SceneAvatars.GetBlueprintId(pm);
                if (inherited == "") continue;
                SceneAvatars.SetBlueprintId(pm, "");
                VariantsLog.Info(Tool, label + ": cleared blueprint " + inherited + " inherited from '" + sourceName + "'"
                    + (pm.gameObject == clone ? "" : " on '" + Rel(pm.transform, clone) + "'"));
            }
        }

        static void RemoveToggles(GameObject clone, VariantDefinition v, OpCounts ops, string label)
        {
            if (v.remove_vrcfury_toggles.Length == 0) return;
            if (!VrcFuryToggles.VrcFuryInstalled)
            {
                VariantsLog.Warn(Tool, label + ": VRCFury is not installed; remove_vrcfury_toggles ignored");
                ops.Warnings++;
                return;
            }
            var components = VrcFuryToggles.All(clone);
            foreach (var menuPath in v.remove_vrcfury_toggles)
            {
                if (string.IsNullOrEmpty(menuPath)) continue;
                var hosts = new List<string>();
                foreach (var c in components)
                {
                    if (c == null || VrcFuryToggles.MenuPath(c) != menuPath) continue;
                    hosts.Add(Rel(c.transform, clone));
                    Object.DestroyImmediate(c);
                }
                if (hosts.Count == 0)
                {
                    VariantsLog.Warn(Tool, label + ": remove_vrcfury_toggles '" + menuPath + "' matched no VRCFury toggle (skipped)");
                    ops.Warnings++;
                    continue;
                }
                ops.TogglesRemoved += hosts.Count;
                VariantsLog.Info(Tool, label + ": removed VRCFury toggle '" + menuPath + "' from " + Abbrev(hosts, 5)
                    + " (the objects it controlled keep their current state; set them with set_active / blendshapes)");
            }
        }

        static void Drop(GameObject clone, VariantDefinition v, OpCounts ops, string label)
        {
            if (v.drop.Length == 0) return;
            var root = clone.transform;
            var perPattern = new List<KeyValuePair<string, List<Transform>>>();
            var all = new List<Transform>();
            foreach (var pattern in v.drop)
            {
                if (string.IsNullOrEmpty(pattern) || pattern.Trim().Length == 0) continue;
                var found = HierarchyQuery.Resolve(root, pattern);
                if (found.Count == 0)
                {
                    VariantsLog.Warn(Tool, label + ": drop '" + pattern + "' matched nothing (skipped)");
                    ops.Warnings++;
                    continue;
                }
                perPattern.Add(new KeyValuePair<string, List<Transform>>(pattern, found));
                foreach (var t in found)
                    if (!all.Contains(t)) all.Add(t);
            }
            if (all.Count == 0) return;

            var outermost = all.Where(t => !all.Any(o => o != t && t.IsChildOf(o))).ToList();
            var doomed = new HashSet<Transform>();
            foreach (var t in outermost)
                foreach (var d in t.GetComponentsInChildren<Transform>(true)) doomed.Add(d);

            // A skinned mesh that stays must keep every bone it is weighted to; a missing
            // bone pins its vertices at the bind pose and they stretch as soon as you move.
            int blocked = 0;
            foreach (var smr in clone.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (doomed.Contains(smr.transform)) continue;
                Transform example = null;
                int count = 0;
                foreach (var b in smr.bones)
                {
                    if (b == null || !doomed.Contains(b)) continue;
                    count++;
                    if (example == null) example = b;
                }
                if (smr.rootBone != null && doomed.Contains(smr.rootBone))
                {
                    count++;
                    if (example == null) example = smr.rootBone;
                }
                if (count == 0) continue;
                blocked++;
                VariantsLog.Error(Tool, label + ": drop would delete " + count + " bone(s) that '" + Rel(smr.transform, clone)
                    + "' still uses (for example '" + Rel(example, clone) + "'); drop that renderer too, or drop less");
            }
            if (blocked > 0)
            {
                ops.Errors += blocked;
                return;
            }

            var lines = new List<string>();
            foreach (var kv in perPattern)
            {
                var paths = kv.Value.Select(t => Rel(t, clone)).ToList();
                lines.Add("drop '" + kv.Key + "' removed " + paths.Count + " object(s): " + Abbrev(paths, 5));
            }
            foreach (var t in outermost)
            {
                Object.DestroyImmediate(t.gameObject);
                ops.Dropped++;
            }
            foreach (var line in lines) VariantsLog.Info(Tool, label + ": " + line);
        }

        static void ApplyActive(GameObject clone, VariantDefinition v, OpCounts ops, string label)
        {
            foreach (var s in v.set_active)
            {
                if (s == null || string.IsNullOrEmpty(s.path)) continue;
                var found = HierarchyQuery.Resolve(clone.transform, s.path);
                if (found.Count == 0)
                {
                    VariantsLog.Warn(Tool, label + ": set_active '" + s.path + "' matched nothing (skipped)");
                    ops.Warnings++;
                    continue;
                }
                int changed = 0;
                foreach (var t in found)
                {
                    if (t.gameObject.activeSelf == s.active) continue;
                    t.gameObject.SetActive(s.active);
                    SceneAvatars.RecordPrefabChange(t.gameObject);
                    changed++;
                }
                ops.ActiveChanged += changed;
                VariantsLog.Info(Tool, label + ": set_active '" + s.path + "' = " + (s.active ? "true" : "false") + " on " + found.Count + " object(s) (" + changed + " changed)");
            }
        }

        static void SwapMaterials(GameObject clone, VariantDefinition v, OpCounts ops, string label)
        {
            foreach (var swap in v.material_swaps)
            {
                if (swap == null) continue;
                string desc = "material swap [" + swap.renderer + (swap.slot >= 0 ? " slot " + swap.slot : "") + "] '"
                    + (swap.from == "" ? "(any)" : swap.from) + "' -> '" + swap.to + "'";

                var to = string.IsNullOrEmpty(swap.to) ? null : AssetDatabase.LoadAssetAtPath<Material>(swap.to);
                if (to == null)
                {
                    VariantsLog.Error(Tool, label + ": " + desc + ": no material asset at 'to' (generate it first, for example with Colorways/Generate Materials)");
                    ops.Errors++;
                    continue;
                }
                Material fromMat = null;
                string fromName = null;
                if (swap.from == "")
                {
                    if (swap.renderer == "*" || swap.slot < 0)
                    {
                        VariantsLog.Error(Tool, label + ": " + desc + ": an empty 'from' needs a specific renderer and slot");
                        ops.Errors++;
                        continue;
                    }
                }
                else if (swap.from.EndsWith(".mat", StringComparison.OrdinalIgnoreCase))
                {
                    fromMat = AssetDatabase.LoadAssetAtPath<Material>(swap.from);
                    if (fromMat == null)
                    {
                        VariantsLog.Error(Tool, label + ": " + desc + ": no material asset at 'from'");
                        ops.Errors++;
                        continue;
                    }
                }
                else if (swap.from.IndexOf('/') >= 0 || swap.from.IndexOf('\\') >= 0)
                {
                    VariantsLog.Error(Tool, label + ": " + desc + ": 'from' must be a .mat asset path or a material name");
                    ops.Errors++;
                    continue;
                }
                else
                {
                    fromName = swap.from;
                }

                var renderers = HierarchyQuery.ResolveRenderers(clone.transform, swap.renderer);
                if (renderers.Count == 0)
                {
                    VariantsLog.Warn(Tool, label + ": " + desc + ": no renderer matched (skipped)");
                    ops.Warnings++;
                    continue;
                }
                int slots = 0, touched = 0, tooShort = 0;
                foreach (var r in renderers)
                {
                    var so = new SerializedObject(r);
                    var mats = so.FindProperty("m_Materials");
                    if (mats == null) continue;
                    if (swap.slot >= mats.arraySize)
                    {
                        tooShort++;
                        continue;
                    }
                    bool changed = false;
                    for (int i = 0; i < mats.arraySize; i++)
                    {
                        if (swap.slot >= 0 && i != swap.slot) continue;
                        var element = mats.GetArrayElementAtIndex(i);
                        var current = element.objectReferenceValue as Material;
                        bool match = fromMat != null ? current == fromMat
                            : fromName != null ? current != null && current.name == fromName
                            : true;
                        if (!match) continue;
                        slots++;
                        if (current == to) continue;
                        element.objectReferenceValue = to;
                        changed = true;
                    }
                    if (!changed) continue;
                    so.ApplyModifiedPropertiesWithoutUndo();
                    SceneAvatars.RecordPrefabChange(r);
                    touched++;
                }
                ops.SlotsSwapped += slots;
                if (slots == 0)
                {
                    VariantsLog.Warn(Tool, label + ": " + desc + ": matched no material slot"
                        + (tooShort > 0 ? " (" + tooShort + " renderer(s) have fewer slots than " + (swap.slot + 1) + ")" : "") + " (skipped)");
                    ops.Warnings++;
                }
                else
                {
                    VariantsLog.Info(Tool, label + ": " + desc + ": " + slots + " slot(s) matched, " + touched + " renderer(s) changed");
                }
            }
        }

        static void ApplyBlendshapes(GameObject clone, VariantDefinition v, OpCounts ops, string label)
        {
            foreach (var b in v.blendshapes)
            {
                if (b == null) continue;
                if (string.IsNullOrEmpty(b.shape))
                {
                    VariantsLog.Error(Tool, label + ": a blendshapes entry has an empty shape name");
                    ops.Errors++;
                    continue;
                }
                bool every = string.IsNullOrEmpty(b.renderer) || b.renderer == "*";
                var smrs = every
                    ? clone.GetComponentsInChildren<SkinnedMeshRenderer>(true).ToList()
                    : HierarchyQuery.ResolveRenderers(clone.transform, b.renderer).OfType<SkinnedMeshRenderer>().ToList();
                string desc = "blendshape '" + b.shape + "' = " + b.weight.ToString("0.###") + " on '" + (every ? "*" : b.renderer) + "'";
                if (smrs.Count == 0)
                {
                    VariantsLog.Warn(Tool, label + ": " + desc + ": no skinned mesh matched (skipped)");
                    ops.Warnings++;
                    continue;
                }
                int set = 0;
                var missing = new List<string>();
                foreach (var smr in smrs)
                {
                    var mesh = smr.sharedMesh;
                    int idx = mesh == null ? -1 : mesh.GetBlendShapeIndex(b.shape);
                    if (idx < 0)
                    {
                        missing.Add(Rel(smr.transform, clone));
                        continue;
                    }
                    smr.SetBlendShapeWeight(idx, b.weight);
                    SceneAvatars.RecordPrefabChange(smr);
                    set++;
                }
                ops.ShapesSet += set;
                if (set == 0)
                {
                    VariantsLog.Warn(Tool, label + ": " + desc + ": no matched skinned mesh has that shape (skipped)");
                    ops.Warnings++;
                }
                else
                {
                    VariantsLog.Info(Tool, label + ": " + desc + ": set on " + set + " renderer(s)" + (!every && missing.Count > 0 ? ", missing on " + Abbrev(missing, 5) : ""));
                }
            }
        }

        static void CheckGlobalParameterToggles(GameObject clone, OpCounts ops, string label)
        {
            if (!VrcFuryToggles.VrcFuryInstalled) return;
            foreach (var c in VrcFuryToggles.All(clone))
            {
                var so = new SerializedObject(c);
                var content = VrcFuryToggles.ToggleContent(so);
                if (content == null) continue;
                var useGlobal = content.FindPropertyRelative("useGlobalParam");
                var param = content.FindPropertyRelative("globalParam");
                if (useGlobal == null || param == null || !useGlobal.boolValue || !BuiltinParameters.Contains(param.stringValue)) continue;
                var title = content.FindPropertyRelative("name");
                var icon = content.FindPropertyRelative("enableIcon");
                bool hasTitle = title != null && !string.IsNullOrEmpty(title.stringValue);
                bool hasIcon = icon != null && icon.boolValue;
                if (!hasTitle && !hasIcon) continue;
                VariantsLog.Warn(Tool, label + ": VRCFury toggle '" + (hasTitle ? title.stringValue : "(icon only)") + "' on '" + Rel(c.transform, clone)
                    + "' is driven by the built-in parameter '" + param.stringValue + "' and has a menu " + (hasTitle ? "name" : "icon")
                    + "; VRCFury adds a menu item for it on copied roots and the SDK then rejects the upload. Clear its name and icon on the main root.");
                ops.Warnings++;
            }
        }

        /// <summary>
        /// After cloning, every scene reference inside the clone should point into the
        /// clone. Missing references (often left by drop) are reported. References that
        /// still point into the source root are remapped by relative path, or reported
        /// as errors when the target no longer exists in the clone.
        /// </summary>
        static void ScanReferences(GameObject clone, GameObject source, OpCounts ops, string label)
        {
            int missing = 0, missingScripts = 0, unresolved = 0, logged = 0;
            var cloneRoot = clone.transform;
            var sourceRoot = source.transform;
            foreach (var c in clone.GetComponentsInChildren<Component>(true))
            {
                if (c == null)
                {
                    missingScripts++;
                    continue;
                }
                if (c is Transform) continue;
                var so = new SerializedObject(c);
                var it = so.GetIterator();
                bool changed = false;
                while (it.Next(true))
                {
                    if (it.propertyType != SerializedPropertyType.ObjectReference) continue;
                    var obj = it.objectReferenceValue;
                    if (obj == null)
                    {
                        if (it.objectReferenceInstanceIDValue == 0) continue;
                        missing++;
                        if (logged++ < MaxReferenceLogLines)
                            VariantsLog.Warn(Tool, label + ": missing reference " + c.GetType().Name + "." + it.propertyPath + " on '" + Rel(c.transform, clone) + "'");
                        continue;
                    }
                    if (EditorUtility.IsPersistent(obj)) continue;
                    var go = obj as GameObject;
                    var comp = obj as Component;
                    var t = go != null ? go.transform : comp != null ? comp.transform : null;
                    if (t == null || t.IsChildOf(cloneRoot) || !t.IsChildOf(sourceRoot)) continue;

                    string path = HierarchyQuery.RelativePath(t, sourceRoot);
                    var target = path.Length == 0 ? cloneRoot : cloneRoot.Find(path);
                    UnityEngine.Object replacement = null;
                    if (target != null)
                    {
                        if (go != null) replacement = target.gameObject;
                        else replacement = MatchComponent(target, comp);
                    }
                    if (replacement == null)
                    {
                        unresolved++;
                        VariantsLog.Error(Tool, label + ": " + c.GetType().Name + "." + it.propertyPath + " on '" + Rel(c.transform, clone)
                            + "' points into the source root ('" + path + "') and that object does not exist in the variant");
                        continue;
                    }
                    it.objectReferenceValue = replacement;
                    changed = true;
                    ops.RefsRemapped++;
                }
                if (changed) so.ApplyModifiedPropertiesWithoutUndo();
            }
            if (logged > MaxReferenceLogLines)
                VariantsLog.Warn(Tool, label + ": " + (logged - MaxReferenceLogLines) + " more missing reference(s) not listed");
            if (missing > 0)
            {
                VariantsLog.Warn(Tool, label + ": " + missing + " missing reference(s) in the variant (dropped objects that toggles or components still point at, or broken references copied from the source)");
                ops.Warnings++;
            }
            if (missingScripts > 0)
            {
                VariantsLog.Warn(Tool, label + ": " + missingScripts + " missing script component(s) copied from the source (a package is not installed)");
                ops.Warnings++;
            }
            if (ops.RefsRemapped > 0)
                VariantsLog.Info(Tool, label + ": remapped " + ops.RefsRemapped + " reference(s) that still pointed into the source root");
            ops.Errors += unresolved;
        }

        static Component MatchComponent(Transform target, Component original)
        {
            var type = original.GetType();
            var sourceList = original.GetComponents(type);
            int idx = Array.IndexOf(sourceList, original);
            var targetList = target.GetComponents(type);
            return idx >= 0 && idx < targetList.Length ? targetList[idx] : null;
        }
    }

    /// <summary>Non-modal picker behind "Rebuild By Name...".</summary>
    internal sealed class VariantRebuildWindow : EditorWindow
    {
        VariantSpec spec;
        string specPath;
        string problem;
        Vector2 scroll;

        public static void Open()
        {
            var window = GetWindow<VariantRebuildWindow>(true, "Rebuild Variant Root", true);
            window.minSize = new Vector2(420, 240);
            window.Reload();
            window.Show();
        }

        void Reload()
        {
            specPath = VariantSpecIO.ResolvePath(null);
            var errors = new List<string>();
            var warnings = new List<string>();
            spec = VariantSpecIO.Load(specPath, errors, warnings);
            problem = errors.Count > 0 ? string.Join("\n", errors.ToArray()) : null;
        }

        void OnGUI()
        {
            EditorGUILayout.LabelField("Spec", specPath ?? "");
            if (GUILayout.Button("Reload spec")) Reload();
            if (!string.IsNullOrEmpty(problem)) EditorGUILayout.HelpBox(problem, MessageType.Error);
            if (spec == null) return;

            EditorGUILayout.LabelField("Main root", spec.main_root);
            scroll = EditorGUILayout.BeginScrollView(scroll);
            foreach (var v in spec.variants)
            {
                EditorGUILayout.BeginHorizontal();
                string id = VariantSpecIO.NormalizeId(v.blueprint_id);
                EditorGUILayout.LabelField(v.name, "from " + spec.SourceOf(v) + (id == "" ? "  (new)" : "  " + id));
                if (GUILayout.Button("Rebuild", GUILayout.Width(80)))
                {
                    string name = v.name;
                    EditorApplication.delayCall += () => VariantRootBuilder.RebuildByName(name);
                }
                EditorGUILayout.EndHorizontal();
            }
            EditorGUILayout.EndScrollView();
            if (GUILayout.Button("Rebuild All"))
                EditorApplication.delayCall += () => VariantRootBuilder.RebuildAll();
        }
    }
}
