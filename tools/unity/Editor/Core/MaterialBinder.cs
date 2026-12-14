// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Binds the outfit FBX's mesh material slots to matching Material assets
    /// from the vendor's companion packages, so the avatar looks correct
    /// without manual drag-drop.
    ///
    /// Strategy:
    ///   1. Companion .unitypackage files are extracted into Assets/ Python-side
    ///      before Unity opens (AssetDatabase.ImportPackage is async and
    ///      silently no-ops in batch mode); here we just refresh.
    ///   2. Scan the project for Material assets (skipping generated folders).
    ///   3. For each renderer under the attached outfit, look up a Material
    ///      whose name best-matches the slot's current material name OR the
    ///      mesh's GameObject name.
    ///   4. Rebind missing-shader materials used by the outfit to the installed
    ///      Poiyomi shader, skipping (and reporting) Thry-locked materials.
    ///
    /// Vendor materials assume vendor body bones, but materials themselves
    /// are bones-agnostic (just shaders + textures), so reusing them on the
    /// re-fitted mesh is fine.
    /// </summary>
    public static class MaterialBinder
    {
        public const string POIYOMI_TOON_SHADER = ".poiyomi/Poiyomi Toon";

        // Optional global hint (set by ImportCompanionsAndBind from outfit_args).
        // When multiple materials match a slot, prefer ones whose name contains
        // this token. Empty/null = no preference (use existing scoring).
        static string _preferredToken;

        public static void ImportCompanionsAndBind(GameObject outfit, IList<string> unitypackagePaths)
        {
            ImportCompanionsAndBind(outfit, unitypackagePaths, preferredToken: null);
        }

        public static void ImportCompanionsAndBind(GameObject outfit, IList<string> unitypackagePaths, string preferredToken)
        {
            _preferredToken = string.IsNullOrEmpty(preferredToken) ? null : preferredToken.ToLowerInvariant();
            if (_preferredToken != null)
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} MaterialBinder: preferred variant token = '{_preferredToken}'");
            ImportAndBindImpl(outfit, unitypackagePaths);
        }

        static void ImportAndBindImpl(GameObject outfit, IList<string> unitypackagePaths)
        {
            // Companion .unitypackage files were extracted Python-side, because
            // AssetDatabase.ImportPackage(..., false) is async + UI-dependent and
            // silently no-ops in batch mode. Refresh so newly-deposited files are
            // seen, then bind.
            AssetDatabase.Refresh();
            AssetDatabase.SaveAssets();
            if (unitypackagePaths != null && unitypackagePaths.Count > 0)
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} MaterialBinder: {unitypackagePaths.Count} companion package(s) listed in args");

            // Build a name → Material lookup of every Material in the project.
            // Skip VRCFury and NDMF temp-build folders — those contain
            // generated/cloned material copies that get nuked on every
            // rebuild. Binding to them creates dangling references.
            var skipPathPrefixes = new[]
            {
                "Packages/com.vrcfury.temp/",
                "Packages/nadena.dev.ndmf/__Generated/",
                "Library/",
            };
            var allMatGuids = AssetDatabase.FindAssets("t:Material");
            var materialByName = new Dictionary<string, Material>(StringComparer.OrdinalIgnoreCase);
            int skipped = 0;
            foreach (var guid in allMatGuids.Take(5000))
            {
                var path = AssetDatabase.GUIDToAssetPath(guid);
                bool skip = false;
                foreach (var prefix in skipPathPrefixes)
                {
                    if (path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    {
                        skip = true; break;
                    }
                }
                // Embedded FBX materials are the importer's default stand-ins —
                // often named EXACTLY like the mesh's slot (e.g. an outfit FBX
                // that ships a "VendorA Bodysuit" material). They are never the
                // textured vendor material we want; worse, the exact-slot-name
                // match below would grab the blank embedded default (== current)
                // and block the real companion .mat from ever binding. Exclude
                // them from the candidate pool.
                if (!skip && path.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
                    skip = true;
                if (skip) { skipped++; continue; }
                var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
                if (mat == null) continue;
                if (!materialByName.ContainsKey(mat.name))
                    materialByName[mat.name] = mat;
            }
            if (skipped > 0)
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} MaterialBinder: skipped {skipped} materials in temp/generated/FBX-embedded paths");

            int bound = 0, slots = 0;
            // Walk both SMR and MR — weightless props (heels, badges) import as
            // plain MeshRenderers.
            var renderers = new List<Renderer>();
            renderers.AddRange(outfit.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true));
            renderers.AddRange(outfit.GetComponentsInChildren<MeshRenderer>(includeInactive: true));
            foreach (var r in renderers)
            {
                int slotCount = r.sharedMaterials.Length;
                slots += slotCount;
                bool isPrefabInstance = PrefabUtility.IsPartOfPrefabInstance(r);

                if (isPrefabInstance)
                {
                    // CRITICAL: prefab-instance components require SerializedObject for
                    // material assignment to actually persist as a recorded prefab override.
                    // Setting smr.sharedMaterials = newArray directly only updates the
                    // runtime component; on save, Unity reapplies the prefab default and
                    // the override comes out as NULL in the YAML. Same gotcha as
                    // PipelineManager.blueprintId.
                    var so = new SerializedObject(r);
                    var spArr = so.FindProperty("m_Materials");
                    if (spArr == null || !spArr.isArray) continue;
                    bool changed = false;
                    for (int i = 0; i < spArr.arraySize && i < slotCount; i++)
                    {
                        var spElem = spArr.GetArrayElementAtIndex(i);
                        var current = spElem.objectReferenceValue as Material;
                        var match = TryFindMaterial(materialByName, r.gameObject.name, current?.name);
                        if (match != null && match != current)
                        {
                            spElem.objectReferenceValue = match;
                            bound++;
                            changed = true;
                        }
                    }
                    if (changed)
                    {
                        so.ApplyModifiedPropertiesWithoutUndo();
                        PrefabUtility.RecordPrefabInstancePropertyModifications(r);
                        EditorUtility.SetDirty(r);
                    }
                }
                else
                {
                    // Plain (non-prefab) renderer — direct array mutation works.
                    var mats = r.sharedMaterials;
                    bool changed = false;
                    for (int i = 0; i < mats.Length; i++)
                    {
                        var current = mats[i];
                        var match = TryFindMaterial(materialByName, r.gameObject.name, current?.name);
                        if (match != null && match != current)
                        {
                            mats[i] = match;
                            bound++;
                            changed = true;
                        }
                    }
                    if (changed)
                    {
                        r.sharedMaterials = mats;
                        EditorUtility.SetDirty(r);
                    }
                }
            }

            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} MaterialBinder: bound {bound}/{slots} material slots " +
                      $"(prefab-aware via SerializedObject; companion packages were extracted Python-side)");

            // After material assignment, rebind the outfit's missing-shader
            // materials to the installed Poiyomi shader. The VRChat SDK panel
            // prompts for this manually; doing it here lets the avatar upload
            // cleanly without intervention.
            UpgradePoiyomiShaders(renderers);
        }

        /// <summary>
        /// Programmatic equivalent of Poiyomi's "switch to the latest shader"
        /// button on its error-shader inspector, scoped to the materials the
        /// given renderers use: every such material whose shader is null or
        /// the error shader gets rebound to the Poiyomi shader picked by
        /// ResolvePoiyomiShader. Scoped on purpose — a project-wide pass would
        /// also force unrelated materials (another avatar's, or a shader family
        /// that simply isn't installed) onto Poiyomi.
        /// </summary>
        public static int UpgradePoiyomiShaders(IEnumerable<Renderer> renderers)
        {
            const string errorShaderName = "Hidden/InternalErrorShader";
            var candidates = new List<Material>();
            var seen = new HashSet<Material>();
            foreach (var r in renderers)
            {
                if (r == null) continue;
                foreach (var mat in r.sharedMaterials)
                {
                    if (mat == null || !seen.Add(mat)) continue;
                    if (mat.shader == null || mat.shader.name == errorShaderName)
                        candidates.Add(mat);
                }
            }
            if (candidates.Count == 0)
            {
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} Poiyomi upgrade: no missing-shader materials among {seen.Count} outfit material(s)");
                return 0;
            }

            var shader = ResolvePoiyomiShader(candidates.Count);
            if (shader == null) return 0;

            int swapped = 0, locked = 0;
            foreach (var mat in candidates)
            {
                // A Thry-locked material whose locked shader is missing also shows
                // the error shader. Swapping its shader would orphan the lock
                // state, so report it instead of editing.
                if (IsLockedPoiyomi(mat))
                {
                    locked++;
                    Debug.LogWarning(
                        $"{OutfitPipeline.SENTINEL_PREFIX} WARN material '{mat.name}' ({AssetDatabase.GetAssetPath(mat)}) " +
                        "is locked by Poiyomi/Thry and its locked shader is missing; skipped. Unlock it first " +
                        "(skill: unlock-mats) and re-run.");
                    continue;
                }
                // Use SerializedObject (matches what the button does) so the
                // change persists through asset save.
                var so = new SerializedObject(mat);
                so.FindProperty("m_Shader").objectReferenceValue = shader;
                so.ApplyModifiedPropertiesWithoutUndo();
                EditorUtility.SetDirty(mat);
                swapped++;
            }
            if (swapped > 0)
                AssetDatabase.SaveAssets();
            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} Poiyomi upgrade: rebound '{shader.name}' on {swapped}/{candidates.Count} " +
                      $"missing-shader outfit material(s) ({locked} locked, skipped)");
            return swapped;
        }

        /// <summary>
        /// Target shader for missing-shader materials. Uses unity.poiyomi_shader
        /// when configured and Poiyomi Toon by default. Returns null with a
        /// warning when the selected shader is missing.
        /// </summary>
        public static Shader ResolvePoiyomiShader(int pendingMaterials)
        {
            var configured = PipelineConfig.GetPoiyomiShaderName();
            if (configured != null)
            {
                var s = Shader.Find(configured);
                if (s == null)
                    Debug.LogWarning(
                        $"{OutfitPipeline.SENTINEL_PREFIX} WARN config unity.poiyomi_shader '{configured}' is not installed; " +
                        $"leaving {pendingMaterials} missing-shader material(s) alone");
                return s;
            }
            var toon = Shader.Find(POIYOMI_TOON_SHADER);
            if (toon != null) return toon;
            Debug.LogWarning(
                $"{OutfitPipeline.SENTINEL_PREFIX} WARN Poiyomi Toon is not installed ('{POIYOMI_TOON_SHADER}'); " +
                $"leaving {pendingMaterials} missing-shader material(s) alone");
            return null;
        }

        /// <summary>
        /// True when Poiyomi's Thry shader optimizer has locked this material.
        /// A locked material bakes its values into a generated shader, so
        /// scripted property edits silently do nothing. Checks:
        ///   - shader name starts with "Hidden/Locked/" (Thry's locked shader
        ///     prefix),
        ///   - shader asset lives in Assets/_LockedShaderCache (newer Thry
        ///     cache),
        ///   - the "AllLockedGUIDS" tag Thry writes on lock and clears on unlock
        ///     (survives when the locked shader itself went missing).
        /// </summary>
        public static bool IsLockedPoiyomi(Material m)
        {
            if (m == null) return false;
            var shader = m.shader;
            if (shader != null)
            {
                if (shader.name.StartsWith("Hidden/Locked/", StringComparison.Ordinal)) return true;
                var shaderPath = AssetDatabase.GetAssetPath(shader) ?? "";
                if (shaderPath.StartsWith("Assets/_LockedShaderCache/", StringComparison.OrdinalIgnoreCase)) return true;
            }
            return !string.IsNullOrEmpty(m.GetTag("AllLockedGUIDS", false, string.Empty));
        }

        // Words too generic to be useful for matching (e.g. mesh "VendorA Short Dress"
        // shouldn't match material "Short Vest" via the word "Short").
        static readonly HashSet<string> _stopWords = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "the", "and", "of", "for", "by", "with", "set", "v1", "v2", "v3",
            "short", "long", "small", "large", "thin", "thick", "low", "high",
            "add", "addon", "on", "off", "001", "002", "003",
        };

        // Role keyword groups. If a mesh-role keyword is in the mesh name AND a
        // DIFFERENT role-group keyword is in a material name, that material is
        // penalized — prevents "Bottoms" picking up a "Wings" material through a
        // shared collection-name token (a real mis-bind seen on a vendor set).
        static readonly Dictionary<string, string> _roleKeywords = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            // chest/torso roles map to "torso" group
            ["bodysuit"] = "torso", ["catsuit"] = "torso", ["leotard"] = "torso",
            ["bodysuite"] = "torso", ["bikini"] = "torso", ["top"] = "torso",
            ["bra"] = "torso", ["corset"] = "torso", ["jacket"] = "torso",
            ["shirt"] = "torso", ["dress"] = "torso", ["coat"] = "torso",
            // sleeves/arms
            ["sleeve"] = "arms", ["sleeves"] = "arms", ["glove"] = "arms",
            ["gloves"] = "arms", ["bracelet"] = "arms",
            // bottoms/legs
            ["bottoms"] = "legs", ["pants"] = "legs", ["shorts"] = "legs",
            ["leggings"] = "legs", ["skirt"] = "legs", ["panties"] = "legs",
            ["thong"] = "legs", ["tights"] = "legs", ["stocking"] = "legs",
            ["stockings"] = "legs", ["thigh"] = "legs", ["thighs"] = "legs",
            // wings/back
            ["wing"] = "wings", ["wings"] = "wings",
            // chains/accessory metal
            ["chain"] = "metal", ["chains"] = "metal", ["metal"] = "metal",
            ["accessor"] = "metal", ["accessory"] = "metal", ["accessories"] = "metal",
            ["strap"] = "metal", ["buckle"] = "metal", ["cuff"] = "metal",
            // feet/heels
            ["heel"] = "feet", ["heels"] = "feet", ["shoe"] = "feet",
            ["shoes"] = "feet", ["boot"] = "feet", ["boots"] = "feet",
        };

        static string ResolveRole(string name)
        {
            if (string.IsNullOrEmpty(name)) return null;
            // Tokenize but DON'T stop-word filter (we want short names like "top")
            var spaced = System.Text.RegularExpressions.Regex.Replace(name, @"(?<=[a-z])(?=[A-Z])", " ");
            spaced = System.Text.RegularExpressions.Regex.Replace(spaced, @"\.\d+|\(Instance\)", "");
            foreach (var raw in spaced.Split(new[] { ' ', '\t', '_', '-', '\'', '.', '/', '\\', '!', ',' },
                                              StringSplitOptions.RemoveEmptyEntries))
            {
                var t = raw.ToLowerInvariant();
                if (_roleKeywords.TryGetValue(t, out var role)) return role;
            }
            return null;
        }

        /// <summary>
        /// Find the best Material match using token-overlap + role-conflict scoring.
        /// Slot-name (the FBX-internal material slot label) is treated as primary
        /// signal; GO name is secondary. Materials whose role group conflicts with
        /// the mesh's role group get a heavy penalty (e.g. "Bottoms" mesh shouldn't
        /// pick up "Wings" material even if they share a collection token).
        /// Tiebreaks: shortest material name wins.
        /// </summary>
        static Material TryFindMaterial(Dictionary<string, Material> matsByName,
                                        string goName, string slotName)
        {
            // Exact slot-name or GO-name match wins outright.
            if (!string.IsNullOrEmpty(slotName) && matsByName.TryGetValue(slotName, out var m2)) return m2;
            if (!string.IsNullOrEmpty(goName) && matsByName.TryGetValue(goName, out var m1)) return m1;

            // Slot-name is primary. If absent, fall back to GO name for tokens.
            var slotTokens = Tokenize(slotName).ToHashSet(StringComparer.OrdinalIgnoreCase);
            var goTokens = Tokenize(goName).ToHashSet(StringComparer.OrdinalIgnoreCase);
            if (slotTokens.Count == 0 && goTokens.Count == 0) return null;
            string meshRole = ResolveRole(goName) ?? ResolveRole(slotName);

            string bestName = null;
            int bestScore = int.MinValue;
            int bestLen = int.MaxValue;
            bool bestHasPreferred = false;
            foreach (var kv in matsByName)
            {
                var matName = kv.Key;
                var matTokens = Tokenize(matName).ToList();

                // SLOT tokens score 2x (primary), GO tokens score 1x (secondary).
                int score = 0;
                foreach (var t in matTokens)
                {
                    if (slotTokens.Contains(t)) score += 2;
                    else if (goTokens.Contains(t)) score += 1;
                }

                // Stem/prefix bonus: handles abbreviations such as
                // "cardi" <-> "cardigan".
                foreach (var st in slotTokens.Concat(goTokens))
                {
                    if (st.Length < 4) continue;
                    foreach (var mt in matTokens)
                    {
                        if (mt.Length < 4) continue;
                        if (st == mt) continue;
                        // Either is prefix of the other (min 4 char overlap)
                        if (mt.StartsWith(st) || st.StartsWith(mt))
                            score += 1;
                    }
                }

                // Role conflict penalty.
                string matRole = ResolveRole(matName);
                if (meshRole != null && matRole != null && meshRole != matRole)
                    score -= 5; // hard penalty

                if (score <= 0) continue;

                bool hasPreferred = _preferredToken != null
                    && matName.IndexOf(_preferredToken, StringComparison.OrdinalIgnoreCase) >= 0;

                bool wins =
                    (hasPreferred && !bestHasPreferred) ||
                    (hasPreferred == bestHasPreferred && score > bestScore) ||
                    (hasPreferred == bestHasPreferred && score == bestScore && matName.Length < bestLen);
                if (wins)
                {
                    bestScore = score;
                    bestLen = matName.Length;
                    bestName = matName;
                    bestHasPreferred = hasPreferred;
                }
            }
            if (bestName != null) return matsByName[bestName];

            // Fallback: nothing token-matched. If caller set a preferred_token
            // (e.g. "Red"), grab the shortest material name containing it.
            // Solves the case where an outfit has a sub-mesh ('Cardigan') whose
            // name token doesn't appear in any vendor material — better to
            // assign the user's chosen variant flavor than leave it null.
            if (_preferredToken != null)
            {
                string fallback = null;
                int fallbackLen = int.MaxValue;
                foreach (var kv in matsByName)
                {
                    var matName = kv.Key;
                    if (matName.IndexOf(_preferredToken, StringComparison.OrdinalIgnoreCase) >= 0
                        && matName.Length < fallbackLen)
                    {
                        fallbackLen = matName.Length;
                        fallback = matName;
                    }
                }
                if (fallback != null) return matsByName[fallback];
            }
            return null;
        }

        /// <summary>Lowercase, split on space/punctuation/PascalCase, drop short + stop words.</summary>
        static IEnumerable<string> Tokenize(string s)
        {
            if (string.IsNullOrEmpty(s)) yield break;
            // Insert spaces at PascalCase boundaries: "ShortPleatedSkirt" → "Short Pleated Skirt"
            var spaced = System.Text.RegularExpressions.Regex.Replace(s, @"(?<=[a-z])(?=[A-Z])", " ");
            // Strip ".001" / ".002" Unity-instance suffixes and "(Instance)"
            spaced = System.Text.RegularExpressions.Regex.Replace(spaced, @"\.\d+|\(Instance\)", "");
            foreach (var raw in spaced.Split(new[] { ' ', '\t', '_', '-', '\'', '.', '/', '\\', '!', ',' },
                                              StringSplitOptions.RemoveEmptyEntries))
            {
                var t = raw.ToLowerInvariant();
                if (t.Length < 4) continue;
                if (_stopWords.Contains(t)) continue;
                yield return t;
            }
        }
    }
}
