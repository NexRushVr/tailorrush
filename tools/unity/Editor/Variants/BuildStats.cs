// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Measures a local build copy. This tool does not publish or make network calls of its own.
    /// The SDK panel rates
    /// the pre-build scene; build-time tools (VRCFury, NDMF plugins, optimizers) change
    /// meshes, materials, bones and PhysBones before upload. This builds a throwaway copy
    /// and rates it with the SDK's own AvatarPerformance calculator:
    ///   auto    VRCFury editor test copy, then NDMF manual bake, then the scene root
    ///   vrcfury VRCFury editor test copy only
    ///   ndmf    NDMF manual bake only (VRCFury does not run)
    ///   scene   the root as it is (pre-build)
    /// One console line per stat, plus the built menu and parameter cost. The copy is
    /// deleted and the scene is never saved. Other avatar roots are deactivated during the
    /// build and restored afterwards. A VRCFury test copy locks Poiyomi materials: measure
    /// what you need, unlock once. Use the SDK Builder for final validation.
    /// </summary>
    public static class BuildStats
    {
        const string Tool = "stats";
        const string NdmfManualOutput = "Assets/ZZZ_GeneratedAssets";
        const BindingFlags AnyStatic = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
        const BindingFlags PublicInstance = BindingFlags.Public | BindingFlags.Instance;

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Build Stats (Selected Root)", false, 83)]
        static void Menu()
        {
            var go = Selection.activeGameObject;
            var root = go == null ? null : SceneAvatars.OwningRoot(go.transform);
            if (root == null)
            {
                VariantsLog.Fail(Tool, "select an avatar root (or anything under it) in the Hierarchy first");
                return;
            }
            Measure(root.name);
        }

        public static string Measure(string rootName)
        {
            return Measure(rootName, "auto");
        }

        /// <summary>mode: auto | vrcfury | ndmf | scene. Safe over Unity MCP, see the README caveats.</summary>
        public static string Measure(string rootName, string mode)
        {
            bool ok;
            return MeasureInternal(rootName, mode, out ok);
        }

        /// <summary>-executeMethod AvatarPipeline.Variants.BuildStats.RunBatch [-scene path] [-root "Name"]... [-statsMode auto|vrcfury|ndmf|scene]</summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                var names = VariantsArgs.GetAll("-root");
                if (names.Count == 0) names = SceneAvatars.AllRoots(SceneManager.GetActiveScene()).Select(g => g.name).Distinct().ToList();
                string mode = VariantsArgs.Get("-statsMode") ?? "auto";
                bool all = true;
                foreach (var n in names)
                {
                    bool ok;
                    MeasureInternal(n, mode, out ok);
                    all &= ok;
                }
                return all;
            });
        }

        static string MeasureInternal(string rootName, string mode, out bool ok)
        {
            ok = false;
            mode = string.IsNullOrEmpty(mode) ? "auto" : mode.Trim().ToLowerInvariant();
            if (mode != "auto" && mode != "vrcfury" && mode != "ndmf" && mode != "scene") return Fail("mode must be auto, vrcfury, ndmf or scene");
            if (EditorApplication.isPlayingOrWillChangePlaymode) return Fail("exit play mode first");

            var scene = SceneManager.GetActiveScene();
            string err;
            var root = SceneAvatars.FindUnique(scene, rootName, out err);
            if (root == null) return Fail(err);

            var target = EditorUserBuildSettings.activeBuildTarget;
            bool mobile = target == BuildTarget.Android || target == BuildTarget.iOS;
            var hidden = new Dictionary<GameObject, bool>();
            var previousSelection = Selection.objects;
            GameObject built = null;
            string source = null;
            bool deleteNdmfOutput = false;
            string why;
            JsonOut payload;
            try
            {
                foreach (var other in SceneAvatars.AllRoots(scene))
                {
                    if (other == root || root.transform.IsChildOf(other.transform) || other.transform.IsChildOf(root.transform)) continue;
                    hidden[other] = other.activeSelf;
                    if (other.activeSelf) other.SetActive(false);
                }

                if (mode == "auto" || mode == "vrcfury")
                {
                    built = BuildVrcFuryTestCopy(root, scene, out why);
                    if (built != null) source = "vrcfury-test-copy";
                    else if (mode == "vrcfury") return Fail("'" + rootName + "': " + why);
                    else VariantsLog.Info(Tool, "'" + rootName + "': VRCFury test copy not used (" + why + ")");
                }
                if (built == null && (mode == "auto" || mode == "ndmf"))
                {
                    bool existed = AssetDatabase.IsValidFolder(NdmfManualOutput);
                    built = BuildNdmf(root, out why);
                    deleteNdmfOutput = !existed && AssetDatabase.IsValidFolder(NdmfManualOutput);
                    if (built != null) source = "ndmf-manual-bake";
                    else if (mode == "ndmf") return Fail("'" + rootName + "': " + why);
                    else VariantsLog.Info(Tool, "'" + rootName + "': NDMF bake not used (" + why + ")");
                }
                if (built == null)
                {
                    built = root;
                    source = "scene-pre-build";
                    if (mode == "auto") VariantsLog.Warn(Tool, "'" + rootName + "': no build tool available, rating the scene root (build-time optimizers did not run)");
                }
                payload = Report(rootName, built, source, mobile);
            }
            finally
            {
                if (built != null && built != root) Object.DestroyImmediate(built);
                foreach (var kv in hidden)
                    if (kv.Key != null) kv.Key.SetActive(kv.Value);
                Selection.objects = previousSelection;
                if (deleteNdmfOutput) AssetDatabase.DeleteAsset(NdmfManualOutput);
            }

            if (source == "vrcfury-test-copy")
                VariantsLog.Warn(Tool, "the VRCFury test copy locked Poiyomi materials; finish measuring first, then unlock once (unlocking recompiles shaders and can take a while)");
            VariantsLog.Done(payload);
            ok = true;
            return "stats for '" + rootName + "' (" + source + ") logged";
        }

        static string Fail(string message)
        {
            VariantsLog.Fail(Tool, message);
            return "ERROR: " + message;
        }

        static GameObject BuildVrcFuryTestCopy(GameObject root, Scene scene, out string why)
        {
            why = null;
            var type = VariantsTypes.Find("VF.Menu.VRCFuryTestCopyMenuItem");
            if (type == null)
            {
                why = "VRCFury is not installed";
                return null;
            }
            var method = type.GetMethod("RunBuildTestCopy", AnyStatic, null, Type.EmptyTypes, null);
            if (method == null)
            {
                why = "this VRCFury version has no RunBuildTestCopy()";
                return null;
            }
            string expected = SceneAvatars.TestCopyPrefix + " for " + root.name;
            foreach (var stale in scene.GetRootGameObjects())
                if (stale.name == expected) Object.DestroyImmediate(stale);

            var before = new HashSet<int>(scene.GetRootGameObjects().Select(g => g.GetInstanceID()));
            Selection.activeGameObject = root;
            try
            {
                method.Invoke(null, null);
            }
            catch (TargetInvocationException e)
            {
                why = "VRCFury build failed: " + (e.InnerException ?? e).Message;
                return null;
            }
            foreach (var go in scene.GetRootGameObjects())
                if (!before.Contains(go.GetInstanceID()) && go.name.StartsWith(SceneAvatars.TestCopyPrefix, StringComparison.Ordinal)) return go;
            why = "VRCFury produced no test copy (see its messages in the console)";
            return null;
        }

        static GameObject BuildNdmf(GameObject root, out string why)
        {
            why = null;
            var type = VariantsTypes.Find("nadena.dev.ndmf.AvatarProcessor");
            if (type == null)
            {
                why = "NDMF is not installed";
                return null;
            }
            var manual = type.GetMethods(BindingFlags.Public | BindingFlags.Static).FirstOrDefault(m =>
                m.Name == "ManualProcessAvatar" && m.GetParameters().Length == 2 && m.GetParameters()[0].ParameterType == typeof(GameObject));
            var legacy = type.GetMethod("ProcessAvatarUI", BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(GameObject) }, null);
            if (manual == null && legacy == null)
            {
                why = "this NDMF version has no manual bake entry point";
                return null;
            }
            try
            {
                var result = manual != null
                    ? manual.Invoke(null, new object[] { root, null })
                    : legacy.Invoke(null, new object[] { root });
                var go = result as GameObject;
                if (go == null) why = "NDMF returned no baked avatar";
                return go;
            }
            catch (TargetInvocationException e)
            {
                why = "NDMF bake failed: " + (e.InnerException ?? e).Message;
                return null;
            }
        }

        static JsonOut Report(string label, GameObject built, string source, bool mobile)
        {
            string head = "'" + label + "' " + (mobile ? "mobile" : "pc") + " [" + source + "]";
            var payload = new JsonOut().Str("tool", "variants.stats").Str("root", label).Str("source", source).Str("platform", mobile ? "mobile" : "pc");

            string overall;
            string why;
            var rows = new List<string[]>();
            if (TrySdkStats(built, mobile, rows, out overall, out why))
            {
                VariantsLog.Info(Tool, head + " | Overall = " + overall);
                payload.Str("overall", overall);
                var stats = new JsonOut();
                foreach (var row in rows)
                {
                    VariantsLog.Info(Tool, head + " | " + row[0] + " = " + row[1] + " -> " + row[2]);
                    stats.Str(row[0], row[1] + " -> " + row[2]);
                }
                payload.Raw("stats", stats.ToString());
            }
            else
            {
                VariantsLog.Warn(Tool, head + ": the SDK performance calculator is unavailable (" + why + "); raw counts only, no ratings");
                var c = AvatarCounts.Compute(built);
                var raw = new List<KeyValuePair<string, long>>
                {
                    new KeyValuePair<string, long>("Triangles", c.Triangles),
                    new KeyValuePair<string, long>("SkinnedMeshes", c.SkinnedMeshes),
                    new KeyValuePair<string, long>("MeshRenderers", c.MeshRenderers),
                    new KeyValuePair<string, long>("MaterialSlots", c.MaterialSlots),
                    new KeyValuePair<string, long>("Bones", c.UniqueBones),
                    new KeyValuePair<string, long>("PhysBones", c.PhysBones),
                    new KeyValuePair<string, long>("PhysBoneTransformsApprox", c.PhysBoneTransforms),
                    new KeyValuePair<string, long>("PhysBoneColliders", c.PhysBoneColliders),
                    new KeyValuePair<string, long>("Contacts", c.Contacts),
                    new KeyValuePair<string, long>("Constraints", c.Constraints)
                };
                var stats = new JsonOut();
                foreach (var kv in raw)
                {
                    VariantsLog.Info(Tool, head + " | " + kv.Key + " = " + kv.Value);
                    stats.Num(kv.Key, kv.Value);
                }
                payload.Raw("stats", stats.ToString());
            }

            int count, bits;
            if (ExpressionParameterCost(built, out count, out bits))
            {
                VariantsLog.Info(Tool, head + " | ExpressionParameters = " + count + " (" + bits + " synced bits)");
                payload.Num("parameters", count).Num("parameter_bits", bits);
            }
            int controls, rootControls, submenus;
            if (MenuSize(built, out controls, out rootControls, out submenus))
            {
                VariantsLog.Info(Tool, head + " | Menu = " + controls + " controls in " + (submenus + 1) + " menus (" + rootControls + " at the root)");
                payload.Num("menu_controls", controls).Num("menu_root_controls", rootControls).Num("menu_submenus", submenus);
            }
            return payload;
        }

        /// <summary>Counts the expression menu tree of the (built) avatar, following submenus once each.</summary>
        static bool MenuSize(GameObject go, out int controls, out int rootControls, out int submenus)
        {
            controls = rootControls = submenus = 0;
            var descriptor = SceneAvatars.Descriptor(go);
            var field = descriptor == null ? null : descriptor.GetType().GetField("expressionsMenu", PublicInstance);
            var menu = field == null ? null : field.GetValue(descriptor) as ScriptableObject;
            if (menu == null) return false;
            var seen = new HashSet<ScriptableObject>();
            var queue = new Queue<ScriptableObject>();
            queue.Enqueue(menu);
            seen.Add(menu);
            bool first = true;
            while (queue.Count > 0)
            {
                var current = queue.Dequeue();
                var list = current.GetType().GetField("controls", PublicInstance);
                var items = list == null ? null : list.GetValue(current) as System.Collections.IEnumerable;
                if (items == null) continue;
                foreach (var control in items)
                {
                    if (control == null) continue;
                    controls++;
                    if (first) rootControls++;
                    var sub = control.GetType().GetField("subMenu", PublicInstance);
                    var child = sub == null ? null : sub.GetValue(control) as ScriptableObject;
                    if (child != null && seen.Add(child))
                    {
                        submenus++;
                        queue.Enqueue(child);
                    }
                }
                first = false;
            }
            return true;
        }

        /// <summary>The SDK's AvatarPerformance ratings, via reflection. Rows are {category, value, rating}.</summary>
        static bool TrySdkStats(GameObject go, bool mobile, List<string[]> rows, out string overall, out string why)
        {
            overall = null;
            why = null;
            var statsType = VariantsTypes.Find("VRC.SDKBase.Validation.Performance.Stats.AvatarPerformanceStats");
            var perfType = VariantsTypes.Find("VRC.SDKBase.Validation.Performance.AvatarPerformance");
            var categoryType = VariantsTypes.Find("VRC.SDKBase.Validation.Performance.AvatarPerformanceCategory");
            if (statsType == null || perfType == null || categoryType == null)
            {
                why = "AvatarPerformance types not found";
                return false;
            }
            var ctor = statsType.GetConstructor(new[] { typeof(bool) });
            var calculate = perfType.GetMethod("CalculatePerformanceStats", BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(string), typeof(GameObject), statsType, typeof(bool) }, null);
            var rateAll = statsType.GetMethod("CalculateAllPerformanceRatings", new[] { typeof(bool) });
            var rating = statsType.GetMethod("GetPerformanceRatingForCategory", new[] { categoryType });
            if (ctor == null || calculate == null || rateAll == null || rating == null)
            {
                why = "unexpected AvatarPerformance API in this SDK";
                return false;
            }
            try
            {
                var stats = ctor.Invoke(new object[] { mobile });
                calculate.Invoke(null, new object[] { go.name, go, stats, mobile });
                rateAll.Invoke(stats, new object[] { mobile });
                foreach (var category in Enum.GetValues(categoryType))
                {
                    string name = category.ToString();
                    if (name == "None") continue;
                    string rated;
                    try { rated = Convert.ToString(rating.Invoke(stats, new[] { category }), CultureInfo.InvariantCulture); }
                    catch { continue; }
                    if (name == "Overall")
                    {
                        overall = rated;
                        continue;
                    }
                    string value = ValueOf(stats, name);
                    if (value == null && (string.IsNullOrEmpty(rated) || rated == "None")) continue;
                    rows.Add(new[] { name, value ?? "?", rated });
                }
                if (overall == null) overall = "?";
                return true;
            }
            catch (Exception e)
            {
                why = (e is TargetInvocationException && e.InnerException != null ? e.InnerException : e).Message;
                return false;
            }
        }

        static string ValueOf(object stats, string category)
        {
            switch (category)
            {
                case "PhysBoneComponentCount": return NestedMember(stats, "physBone", "componentCount");
                case "PhysBoneTransformCount": return NestedMember(stats, "physBone", "transformCount");
                case "PhysBoneColliderCount": return NestedMember(stats, "physBone", "colliderCount");
                case "PhysBoneCollisionCheckCount": return NestedMember(stats, "physBone", "collisionCheckCount");
                case "AABB": return Member(stats, "aabb");
                case "TextureMegabytes":
                    var mb = Member(stats, "textureMegabytes");
                    return mb == null ? null : mb + " MB";
            }
            return Member(stats, char.ToLowerInvariant(category[0]) + category.Substring(1));
        }

        static string NestedMember(object obj, string outer, string inner)
        {
            var value = RawMember(obj, outer);
            return value == null ? null : Member(value, inner);
        }

        static string Member(object obj, string name)
        {
            var value = RawMember(obj, name);
            if (value == null) return null;
            if (value is float) return ((float)value).ToString("0.##", CultureInfo.InvariantCulture);
            if (value is double) return ((double)value).ToString("0.##", CultureInfo.InvariantCulture);
            if (value is Bounds) return "size " + ((Bounds)value).size.ToString("F2");
            return Convert.ToString(value, CultureInfo.InvariantCulture);
        }

        static object RawMember(object obj, string name)
        {
            if (obj == null) return null;
            var type = obj.GetType();
            var field = type.GetField(name, PublicInstance);
            if (field != null) return field.GetValue(obj);
            var property = type.GetProperty(name, PublicInstance);
            return property == null || property.GetIndexParameters().Length > 0 ? null : property.GetValue(obj, null);
        }

        static bool ExpressionParameterCost(GameObject go, out int count, out int bits)
        {
            count = 0;
            bits = 0;
            var descriptor = SceneAvatars.Descriptor(go);
            if (descriptor == null) return false;
            var field = descriptor.GetType().GetField("expressionParameters", PublicInstance);
            var parameters = field == null ? null : field.GetValue(descriptor) as ScriptableObject;
            if (parameters == null) return false;
            var cost = parameters.GetType().GetMethod("CalcTotalCost", PublicInstance, null, Type.EmptyTypes, null);
            var list = parameters.GetType().GetField("parameters", PublicInstance);
            var array = list == null ? null : list.GetValue(parameters) as Array;
            count = array == null ? 0 : array.Length;
            if (cost == null) return array != null;
            bits = Convert.ToInt32(cost.Invoke(parameters, null), CultureInfo.InvariantCulture);
            return true;
        }
    }
}
