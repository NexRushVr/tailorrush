// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEditorInternal;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline
{
    /// <summary>
    /// Cross-project PhysBone recovery. Copies VRCPhysBone, collider and
    /// contact components from a reference scene (another project's scene with
    /// a working setup on the same base) onto the active scene's avatar.
    /// Exact bone paths often drift between the two (the reference has extra
    /// chain bones, or names differ by case or suffix), so a destination bone
    /// is resolved in tiers:
    ///   Tier 0: explicit override from bone_mapping.json
    ///   Tier 1: exact relative-path match
    ///   Tier 2: fuzzy LEAF-NAME match (case/dot/underscore-insensitive +
    ///           common suffix/prefix stripping like ".001", "_End", "Root")
    ///   Tier 3: spatial — bone in dst at similar world position, same side
    ///   Tier 4: log to bone_unmapped.json (with nearest and closest-name
    ///           candidates) so a person or an AI agent can write override
    ///           mappings into bone_mapping.json
    ///
    /// Override file (optional, takes priority over all auto-tiers):
    ///   Library/AvatarPipeline/bone_mapping.json
    ///   {
    ///     "&lt;src relative path&gt;": "&lt;dst relative path&gt;",
    ///     ...
    ///   }
    /// Re-run after editing to pick up overrides.
    ///
    /// The JSON snapshot (PhysBoneSnapshot) is the preferred transport; this
    /// scene copy is the fallback when no snapshot exists. LoadFromJson below
    /// is the pipeline's wrapper around the snapshot loader.
    /// </summary>
    public static class PhysBoneRecovery
    {
        const string TEMP_SCENE_REL = "Assets/__AvatarPipeline_PhysBoneSource__.unity";
        const string SENTINEL = "[AVATAR_PIPELINE] physbone-recovery:";
        const string PREF_SRC_SCENE = PipelineConfig.EDITOR_PREFS_PREFIX + "PhysBoneRecovery.SourceScene";
        const string MAPPING_PATH = PipelineConfig.LIBRARY_DIR + "/bone_mapping.json";
        const string UNMAPPED_PATH = PipelineConfig.LIBRARY_DIR + "/bone_unmapped.json";

        const float SPATIAL_TOLERANCE_M = 0.05f; // 5cm — bones rarely differ more than this if they correspond

        public class RecoveryResult
        {
            public int copied;
            public int skipped;
            public int unmapped;
        }

        /// <summary>
        /// Non-interactive recovery for the selected (or only) avatar. Source
        /// scene: args file physbone_reference_scene, else the scene remembered
        /// in EditorPrefs by the "(Pick Scene)" variant. No dialogs, so MCP and
        /// scripts can call it.
        /// </summary>
        [MenuItem("Tools/Avatar Pipeline/PhysBones/Recover From Reference Scene")]
        public static void RecoverNoDialog()
        {
            var args = OutfitPipeline.TryLoadArgs();
            string srcAbs = args != null && !string.IsNullOrEmpty(args.physbone_reference_scene)
                ? args.physbone_reference_scene
                : EditorPrefs.GetString(PREF_SRC_SCENE, "");
            if (string.IsNullOrEmpty(srcAbs))
            {
                OutfitPipeline.LogError(
                    "no reference scene configured: set physbone_reference_scene in the args file, or run " +
                    "'Tools/Avatar Pipeline/PhysBones/Recover From Reference Scene (Pick Scene)' once to remember one.");
                return;
            }
            Debug.Log($"{SENTINEL} (no-dialog) using source: {srcAbs}");
            RunFromMenu(srcAbs);
        }

        /// <summary>
        /// Interactive variant: shows a file picker (a modal window — do not
        /// call through MCP or batch mode), remembers the choice in EditorPrefs,
        /// then runs the recovery.
        /// </summary>
        [MenuItem("Tools/Avatar Pipeline/PhysBones/Recover From Reference Scene (Pick Scene)")]
        public static void RecoverPickScene()
        {
            string remembered = EditorPrefs.GetString(PREF_SRC_SCENE, "");
            string startDir = !string.IsNullOrEmpty(remembered) ? Path.GetDirectoryName(remembered) : Application.dataPath;
            string srcAbs = EditorUtility.OpenFilePanel(
                "Pick the reference scene (with working PhysBones)", startDir, "unity");
            if (string.IsNullOrEmpty(srcAbs)) return;
            EditorPrefs.SetString(PREF_SRC_SCENE, srcAbs);
            RunFromMenu(srcAbs);
        }

        static void RunFromMenu(string srcAbs)
        {
            GameObject dst;
            try
            {
                dst = AvatarRoots.Require(null, allowSelection: true);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError(e.Message);
                return;
            }
            if (!RunSafely(srcAbs, dst, out var result))
            {
                OutfitPipeline.LogError($"PhysBone recovery from '{srcAbs}' failed (see the physbone-recovery line above)");
                return;
            }

            var done = new JsonObj();
            done.Set("entry", "PhysBoneRecovery");
            done.Set("avatar", dst.name);
            done.Set("source_scene", srcAbs);
            done.Set("copied", result.copied);
            done.Set("skipped", result.skipped);
            done.Set("unmapped", result.unmapped);
            OutfitPipeline.LogDone(done);
        }

        /// <summary>
        /// Recover onto <paramref name="dstAvatar"/> (null = the only avatar in
        /// the active scene). Returns true on success, false on any error (logged).
        /// </summary>
        public static bool RunSafely(string srcAbs, GameObject dstAvatar = null)
        {
            return RunSafely(srcAbs, dstAvatar, out _);
        }

        public static bool RunSafely(string srcAbs, GameObject dstAvatar, out RecoveryResult result)
        {
            result = new RecoveryResult();
            try { Run(srcAbs, dstAvatar, result); return true; }
            catch (Exception e)
            {
                Debug.LogError($"{SENTINEL} FAILED: {e.Message}\n{e.StackTrace}");
                CleanupTempScene();
                return false;
            }
        }

        /// <summary>
        /// JSON-snapshot variant. Reads the snapshot at <paramref name="jsonPath"/>
        /// and applies its components onto <paramref name="avatar"/> (null = the
        /// only avatar in the active scene), then saves the scene. Mirrors the
        /// scene-based flow without requiring a sibling Unity scene file.
        ///
        /// The snapshot is written by "Tools/Avatar Pipeline/PhysBones/Snapshot
        /// to JSON" — run that once on the base project to seed
        /// &lt;home&gt;/physbone_snapshots/&lt;profile&gt;/&lt;avatar&gt;.json.
        ///
        /// Returns true on success, false on any error (logged).
        /// </summary>
        public static bool LoadFromJson(string jsonPath, GameObject avatar)
        {
            try
            {
                if (avatar == null)
                    avatar = AvatarRoots.Require(null, allowSelection: false);
                int n = PhysBoneSnapshot.LoadFromJson(jsonPath, avatar);
                Debug.Log($"{SENTINEL} loaded {n} component(s) from JSON snapshot {jsonPath}");
                EditorSceneManager.MarkSceneDirty(avatar.scene);
                EditorSceneManager.SaveScene(avatar.scene);
                return true;
            }
            catch (Exception e)
            {
                Debug.LogError($"{SENTINEL} LoadFromJson FAILED: {e.Message}\n{e.StackTrace}");
                return false;
            }
        }

        static void Run(string srcAbs, GameObject dstAvatar, RecoveryResult result)
        {
            if (!File.Exists(srcAbs)) throw new FileNotFoundException(srcAbs);

            if (dstAvatar == null)
                dstAvatar = AvatarRoots.Require(null, allowSelection: false);
            var destScene = dstAvatar.scene;
            if (!destScene.IsValid()) throw new Exception("destination avatar is not in a valid scene");

            // Copy the source scene into THIS project as a temp asset so Unity
            // can load it (cross-project loading isn't supported). The temp scene
            // will reference assets that don't exist here — we don't simulate or
            // render it, just walk components, so warnings are OK.
            File.Copy(srcAbs, TEMP_SCENE_REL, overwrite: true);
            if (File.Exists(srcAbs + ".meta"))
                File.Copy(srcAbs + ".meta", TEMP_SCENE_REL + ".meta", overwrite: true);
            AssetDatabase.Refresh();

            // Load mapping overrides (if any) — these win over all auto-tiers
            var overrides = LoadOverrides();
            if (overrides.Count > 0)
                Debug.Log($"{SENTINEL} loaded {overrides.Count} mapping overrides from {MAPPING_PATH}");

            Scene srcScene = default;
            try
            {
                srcScene = EditorSceneManager.OpenScene(TEMP_SCENE_REL, OpenSceneMode.Additive);
                Debug.Log($"{SENTINEL} opened reference scene additively: {srcAbs}");

                var srcAvatar = ResolveSourceAvatar(srcScene, dstAvatar.name);
                Debug.Log($"{SENTINEL} src='{srcAvatar.name}', dst='{dstAvatar.name}'");

                // Build dst bone index for fuzzy + spatial lookups
                var matcher = new BoneMatcher(dstAvatar.transform);
                Debug.Log($"{SENTINEL} indexed {matcher.TotalBones} dst bones ({matcher.UniqueLeafNames} unique leaf names)");

                var pbType = VrcReflection.FindType("VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone");
                var pbcType = VrcReflection.FindType("VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBoneCollider");
                var contactSenderType = VrcReflection.FindType("VRC.SDK3.Dynamics.Contact.Components.VRCContactSender");
                var contactReceiverType = VrcReflection.FindType("VRC.SDK3.Dynamics.Contact.Components.VRCContactReceiver");
                if (pbType == null) throw new Exception("VRCPhysBone type not resolvable");

                var typesToCopy = new List<Type> { pbType };
                if (pbcType != null) typesToCopy.Add(pbcType);
                if (contactSenderType != null) typesToCopy.Add(contactSenderType);
                if (contactReceiverType != null) typesToCopy.Add(contactReceiverType);

                int totalCopied = 0, totalSkipped = 0;
                var unmapped = new List<Dictionary<string, object>>();
                foreach (var t in typesToCopy)
                    CopyAllOfType(srcAvatar.transform, dstAvatar.transform, t, matcher, overrides,
                        unmapped, ref totalCopied, ref totalSkipped);

                if (unmapped.Count > 0)
                    DumpUnmapped(unmapped);

                result.copied = totalCopied;
                result.skipped = totalSkipped;
                result.unmapped = unmapped.Count;
                Debug.Log($"{SENTINEL} done — copied {totalCopied}, skipped {totalSkipped}, unmapped {unmapped.Count}");
                if (unmapped.Count > 0)
                    Debug.LogWarning($"{SENTINEL} {unmapped.Count} bone(s) need manual mapping. Edit {MAPPING_PATH} and re-run.");
            }
            finally
            {
                if (srcScene.IsValid() && srcScene.isLoaded)
                    EditorSceneManager.CloseScene(srcScene, removeScene: true);
                CleanupTempScene();
            }

            EditorSceneManager.MarkSceneDirty(destScene);
            EditorSceneManager.SaveScene(destScene);
        }

        /// <summary>
        /// The reference scene's avatar: its only root, else the root named like
        /// the destination avatar. Several unrelated roots = error with the list.
        /// </summary>
        static GameObject ResolveSourceAvatar(Scene srcScene, string dstName)
        {
            var roots = AvatarRoots.FindAll(srcScene);
            if (roots.Count == 1) return roots[0];
            var named = roots.Where(r => r.name == dstName).ToList();
            if (named.Count == 1) return named[0];
            if (roots.Count == 0) throw new Exception("no VRCAvatarDescriptor in source scene");
            throw new Exception(
                $"source scene holds {roots.Count} avatar roots and none is uniquely named '{dstName}'. " +
                $"Candidates: {AvatarRoots.Describe(roots)}");
        }

        static void CopyAllOfType(Transform srcRoot, Transform dstRoot, Type compType,
            BoneMatcher matcher, Dictionary<string, string> overrides,
            List<Dictionary<string, object>> unmapped, ref int copied, ref int skipped)
        {
            int copiedT = 0, skippedT = 0, fuzzyT = 0, spatialT = 0;
            foreach (var srcT in srcRoot.GetComponentsInChildren<Transform>(true))
            {
                var components = srcT.GetComponents(compType);
                if (components.Length == 0) continue;

                string srcRel = GetRelativePath(srcT, srcRoot);
                Transform dstT;
                string tier;
                ResolveDstTransform(srcRel, srcT, srcRoot, dstRoot, matcher, overrides, out dstT, out tier);

                if (dstT == null)
                {
                    unmapped.Add(new Dictionary<string, object>
                    {
                        ["src_path"] = srcRel,
                        ["src_world_pos"] = SerializeVec(srcT.position),
                        ["src_leaf_name"] = srcT.name,
                        ["component_type"] = compType.Name,
                        ["nearby_dst_candidates"] = matcher.SuggestNearby(srcT.position, 8),
                        ["fuzzy_dst_candidates"] = matcher.SuggestFuzzy(srcT.name, 8),
                    });
                    Debug.LogWarning($"{SENTINEL}   UNMAPPED: src='{srcRel}' ({compType.Name}) — see {UNMAPPED_PATH}");
                    skippedT++;
                    continue;
                }

                if (tier == "fuzzy") fuzzyT++;
                else if (tier == "spatial") spatialT++;

                if (tier != "exact")
                    Debug.Log($"{SENTINEL}   {tier}-mapped: '{srcRel}' -> '{GetRelativePath(dstT, dstRoot)}'");

                foreach (var srcComp in components)
                {
                    if (dstT.GetComponent(compType) != null)
                    {
                        skippedT++;
                        continue;
                    }
                    var refSnapshot = SnapshotTransformReferences(srcComp, srcRoot);
                    if (!ComponentUtility.CopyComponent(srcComp)) continue;
                    if (!ComponentUtility.PasteComponentAsNew(dstT.gameObject)) continue;
                    var pasted = dstT.GetComponents(compType).Last();
                    RestoreTransformReferences(pasted, dstRoot, refSnapshot, matcher, overrides);
                    EditorUtility.SetDirty(pasted);
                    copiedT++;
                }
            }
            Debug.Log($"{SENTINEL}   {compType.Name}: copied={copiedT} (exact+{fuzzyT} fuzzy+{spatialT} spatial), skipped={skippedT}");
            copied += copiedT;
            skipped += skippedT;
        }

        static void ResolveDstTransform(string srcRel, Transform srcT, Transform srcRoot, Transform dstRoot,
            BoneMatcher matcher, Dictionary<string, string> overrides, out Transform dst, out string tier)
        {
            // T0: explicit override
            if (overrides.TryGetValue(srcRel, out var dstPath))
            {
                dst = dstPath == "" ? dstRoot : dstRoot.Find(dstPath);
                tier = "override";
                return;
            }
            // T1: exact path
            dst = srcRel == "" ? dstRoot : dstRoot.Find(srcRel);
            if (dst != null) { tier = "exact"; return; }
            // T2: fuzzy leaf-name match, biased toward path-prefix similarity
            dst = matcher.FindFuzzy(srcT.name, srcRel);
            if (dst != null) { tier = "fuzzy"; return; }
            // T3: spatial (within tolerance, prefer compatible side suffix)
            dst = matcher.FindSpatial(srcT.position, srcT.name, SPATIAL_TOLERANCE_M);
            if (dst != null) { tier = "spatial"; return; }
            tier = "unmapped";
        }

        static Dictionary<string, object> SnapshotTransformReferences(Component comp, Transform srcRoot)
        {
            var snapshot = new Dictionary<string, object>();
            var so = new SerializedObject(comp);
            var iter = so.GetIterator();
            bool enterChildren = true;
            while (iter.NextVisible(enterChildren))
            {
                enterChildren = false;
                if (iter.propertyType == SerializedPropertyType.ObjectReference)
                {
                    if (iter.objectReferenceValue is Transform t)
                        snapshot[iter.propertyPath] = GetRelativePath(t, srcRoot);
                    else if (iter.objectReferenceValue is GameObject g)
                        snapshot[iter.propertyPath] = "GO:" + GetRelativePath(g.transform, srcRoot);
                }
                else if (iter.isArray && iter.arrayElementType == "PPtr<$Transform>")
                {
                    var paths = new List<string>();
                    for (int i = 0; i < iter.arraySize; i++)
                    {
                        var e = iter.GetArrayElementAtIndex(i);
                        paths.Add(e.objectReferenceValue is Transform t ? GetRelativePath(t, srcRoot) : null);
                    }
                    snapshot[iter.propertyPath] = paths;
                }
            }
            return snapshot;
        }

        static void RestoreTransformReferences(Component pasted, Transform dstRoot,
            Dictionary<string, object> snapshot, BoneMatcher matcher, Dictionary<string, string> overrides)
        {
            if (snapshot.Count == 0) return;
            var so = new SerializedObject(pasted);
            foreach (var kv in snapshot)
            {
                var prop = so.FindProperty(kv.Key);
                if (prop == null) continue;
                if (kv.Value is string singlePath)
                {
                    var p = singlePath.StartsWith("GO:") ? singlePath.Substring(3) : singlePath;
                    var t = ResolveByPathSmart(p, dstRoot, matcher, overrides);
                    prop.objectReferenceValue = singlePath.StartsWith("GO:")
                        ? (UnityEngine.Object)(t != null ? t.gameObject : null)
                        : (UnityEngine.Object)t;
                }
                else if (kv.Value is List<string> paths)
                {
                    prop.arraySize = paths.Count;
                    for (int i = 0; i < paths.Count; i++)
                    {
                        var t = paths[i] == null ? null : ResolveByPathSmart(paths[i], dstRoot, matcher, overrides);
                        prop.GetArrayElementAtIndex(i).objectReferenceValue = t;
                    }
                }
            }
            so.ApplyModifiedPropertiesWithoutUndo();
        }

        static Transform ResolveByPathSmart(string srcPath, Transform dstRoot, BoneMatcher matcher,
            Dictionary<string, string> overrides)
        {
            if (overrides.TryGetValue(srcPath, out var dstPath))
                return dstPath == "" ? dstRoot : dstRoot.Find(dstPath);
            var direct = srcPath == "" ? dstRoot : dstRoot.Find(srcPath);
            if (direct != null) return direct;
            var leaf = srcPath.Contains("/") ? srcPath.Substring(srcPath.LastIndexOf('/') + 1) : srcPath;
            return matcher.FindFuzzy(leaf, srcPath);
        }

        // ---------- helpers below ----------

        class BoneMatcher
        {
            public int TotalBones;
            public int UniqueLeafNames;

            readonly Transform _root;
            readonly Transform[] _all;
            readonly Dictionary<string, List<Transform>> _byNormalizedName;

            public BoneMatcher(Transform root)
            {
                _root = root;
                _all = root.GetComponentsInChildren<Transform>(true);
                TotalBones = _all.Length;
                _byNormalizedName = new Dictionary<string, List<Transform>>();
                foreach (var t in _all)
                {
                    var k = Normalize(t.name);
                    if (!_byNormalizedName.TryGetValue(k, out var list))
                        _byNormalizedName[k] = list = new List<Transform>();
                    list.Add(t);
                }
                UniqueLeafNames = _byNormalizedName.Count;
            }

            public Transform FindFuzzy(string srcLeaf, string srcRelPath)
            {
                var k = Normalize(srcLeaf);
                if (!_byNormalizedName.TryGetValue(k, out var list) || list.Count == 0) return null;
                if (list.Count == 1) return list[0];
                // Tie-break: prefer the candidate whose ancestor path most closely
                // resembles srcRelPath (so e.g. multiple "Tail" entries find the
                // right one based on parent context).
                var srcParts = srcRelPath?.Split('/') ?? Array.Empty<string>();
                Transform best = null;
                int bestScore = -1;
                foreach (var cand in list)
                {
                    var dstRel = GetRelativePath(cand, _root) ?? "";
                    var dstParts = dstRel.Split('/');
                    int score = 0;
                    for (int i = 1; i <= Math.Min(srcParts.Length, dstParts.Length); i++)
                    {
                        if (Normalize(srcParts[srcParts.Length - i]) == Normalize(dstParts[dstParts.Length - i]))
                            score++;
                        else break;
                    }
                    if (score > bestScore) { bestScore = score; best = cand; }
                }
                return best;
            }

            public Transform FindSpatial(Vector3 srcWorld, string srcLeaf, float toleranceM)
            {
                Transform best = null;
                float bestDist = toleranceM;
                bool srcIsLeft = srcLeaf.EndsWith("_L") || srcLeaf.Contains("_L.") || srcLeaf.Contains("_Left");
                bool srcIsRight = srcLeaf.EndsWith("_R") || srcLeaf.Contains("_R.") || srcLeaf.Contains("_Right");
                foreach (var t in _all)
                {
                    float d = (t.position - srcWorld).magnitude;
                    if (d >= bestDist) continue;
                    // Side-discipline: if src is _L/_R, prefer dst with same side
                    bool dstIsLeft = t.name.EndsWith("_L") || t.name.Contains("_L.") || t.name.Contains("_Left");
                    bool dstIsRight = t.name.EndsWith("_R") || t.name.Contains("_R.") || t.name.Contains("_Right");
                    if (srcIsLeft && dstIsRight) continue;
                    if (srcIsRight && dstIsLeft) continue;
                    bestDist = d; best = t;
                }
                return best;
            }

            public List<Dictionary<string, object>> SuggestNearby(Vector3 srcWorld, int n)
            {
                return _all
                    .Select(t => new { t, d = (t.position - srcWorld).magnitude })
                    .OrderBy(x => x.d)
                    .Take(n)
                    .Select(x => new Dictionary<string, object>
                    {
                        ["path"] = GetRelativePath(x.t, _root),
                        ["dist_m"] = (float)Math.Round(x.d, 4),
                        ["world_pos"] = SerializeVec(x.t.position),
                    })
                    .ToList();
            }

            public List<string> SuggestFuzzy(string srcLeaf, int n)
            {
                var k = Normalize(srcLeaf);
                // Score by edit-distance against every leaf, keep top N.
                return _byNormalizedName.Keys
                    .OrderBy(name => LevenshteinDistance(k, name))
                    .Take(n)
                    .SelectMany(name => _byNormalizedName[name].Select(t => GetRelativePath(t, _root)))
                    .Distinct()
                    .Take(n)
                    .ToList();
            }
        }

        static string Normalize(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            s = s.ToLowerInvariant();
            // Strip trailing index suffixes (Tail.001 → tail, Hair_End → hair, SkirtRoot → skirt)
            s = Regex.Replace(s, @"\.\d+$", "");
            s = Regex.Replace(s, @"_end$", "");
            s = Regex.Replace(s, @"root$", ""); // "XRoot" vs "X" (a centre chest root vs the corresponding chest bone): collapse
            // Strip dots, underscores, dashes, spaces
            s = Regex.Replace(s, @"[\._\- ]", "");
            return s;
        }

        static int LevenshteinDistance(string a, string b)
        {
            if (a == b) return 0;
            if (a.Length == 0) return b.Length;
            if (b.Length == 0) return a.Length;
            var dp = new int[a.Length + 1, b.Length + 1];
            for (int i = 0; i <= a.Length; i++) dp[i, 0] = i;
            for (int j = 0; j <= b.Length; j++) dp[0, j] = j;
            for (int i = 1; i <= a.Length; i++)
                for (int j = 1; j <= b.Length; j++)
                {
                    int cost = a[i - 1] == b[j - 1] ? 0 : 1;
                    dp[i, j] = Math.Min(Math.Min(dp[i - 1, j] + 1, dp[i, j - 1] + 1), dp[i - 1, j - 1] + cost);
                }
            return dp[a.Length, b.Length];
        }

        static Dictionary<string, string> LoadOverrides()
        {
            var dict = new Dictionary<string, string>();
            if (!File.Exists(MAPPING_PATH)) return dict;
            try
            {
                var text = File.ReadAllText(MAPPING_PATH);
                // Hand-rolled tiny JSON object parser: we only support flat string→string maps
                var matches = Regex.Matches(text, "\"((?:\\\\.|[^\"\\\\])*)\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
                foreach (Match m in matches)
                    dict[Unescape(m.Groups[1].Value)] = Unescape(m.Groups[2].Value);
            }
            catch (Exception e)
            {
                Debug.LogWarning($"{SENTINEL} could not parse {MAPPING_PATH}: {e.Message}");
            }
            return dict;
        }

        static string Unescape(string s)
        {
            return s.Replace("\\\"", "\"").Replace("\\\\", "\\").Replace("\\/", "/");
        }

        static void DumpUnmapped(List<Dictionary<string, object>> unmapped)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(UNMAPPED_PATH));
            // Manual JSON emit — keep dependencies minimal.
            var sb = new System.Text.StringBuilder();
            sb.AppendLine("{");
            sb.AppendLine("  \"_doc\": \"Edit bone_mapping.json with src_path -> dst_path entries to override these. Then re-run Tools/Avatar Pipeline/PhysBones/Recover From Reference Scene.\",");
            sb.AppendLine("  \"unmapped\": [");
            for (int i = 0; i < unmapped.Count; i++)
            {
                var u = unmapped[i];
                sb.AppendLine("    {");
                sb.AppendLine($"      \"src_path\": {Quote(u["src_path"]?.ToString() ?? "")},");
                sb.AppendLine($"      \"src_leaf_name\": {Quote(u["src_leaf_name"]?.ToString() ?? "")},");
                sb.AppendLine($"      \"src_world_pos\": {SerializeVecJson((Vector3)u["src_world_pos"])},");
                sb.AppendLine($"      \"component_type\": {Quote(u["component_type"]?.ToString() ?? "")},");
                sb.AppendLine($"      \"nearby_dst_candidates\": {SerializeNearby((List<Dictionary<string, object>>)u["nearby_dst_candidates"])},");
                sb.AppendLine($"      \"fuzzy_dst_candidates\": {SerializeStringList((List<string>)u["fuzzy_dst_candidates"])}");
                sb.Append("    }");
                if (i < unmapped.Count - 1) sb.AppendLine(",");
                else sb.AppendLine();
            }
            sb.AppendLine("  ]");
            sb.AppendLine("}");
            File.WriteAllText(UNMAPPED_PATH, sb.ToString());
            Debug.Log($"{SENTINEL} wrote {unmapped.Count} unmapped entries -> {UNMAPPED_PATH}");
        }

        static string Quote(string s)
        {
            if (s == null) return "null";
            return "\"" + s.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
        }

        static Vector3 SerializeVec(Vector3 v) => new Vector3((float)Math.Round(v.x, 4), (float)Math.Round(v.y, 4), (float)Math.Round(v.z, 4));
        static string SerializeVecJson(Vector3 v) => $"[{v.x.ToString(System.Globalization.CultureInfo.InvariantCulture)}, {v.y.ToString(System.Globalization.CultureInfo.InvariantCulture)}, {v.z.ToString(System.Globalization.CultureInfo.InvariantCulture)}]";

        static string SerializeNearby(List<Dictionary<string, object>> list)
        {
            var sb = new System.Text.StringBuilder();
            sb.Append("[");
            for (int i = 0; i < list.Count; i++)
            {
                var x = list[i];
                if (i > 0) sb.Append(", ");
                sb.Append($"{{\"path\": {Quote(x["path"]?.ToString() ?? "")}, \"dist_m\": {x["dist_m"]?.ToString() ?? "0"}}}");
            }
            sb.Append("]");
            return sb.ToString();
        }

        static string SerializeStringList(List<string> list)
        {
            return "[" + string.Join(", ", list.Select(Quote)) + "]";
        }

        static void CleanupTempScene()
        {
            if (File.Exists(TEMP_SCENE_REL))
                AssetDatabase.DeleteAsset(TEMP_SCENE_REL);
        }

        static string GetRelativePath(Transform t, Transform root)
        {
            if (t == root) return "";
            var stack = new Stack<string>();
            var cur = t;
            while (cur != null && cur != root) { stack.Push(cur.name); cur = cur.parent; }
            if (cur != root) return null;
            return string.Join("/", stack);
        }
    }
}
