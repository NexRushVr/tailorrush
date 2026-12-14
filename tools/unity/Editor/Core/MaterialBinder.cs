// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>Only this outfit's materials participate in variant and fuzzy matching.</summary>
    public static class MaterialBinder
    {
        public const string POIYOMI_TOON_SHADER = ".poiyomi/Poiyomi Toon";

        static readonly StringComparer Names = StringComparer.OrdinalIgnoreCase;

        // Reject generic labels even with common exporter suffixes (Material.001, Skin 2).
        static readonly HashSet<string> Generic = new HashSet<string>(Names)
        {
            "body", "skin", "face", "hair", "eye", "eyes", "base", "default", "standard",
            "material", "materials", "mat", "new", "none", "unnamed", "lambert", "blinn",
            "black", "white", "grey", "gray", "red", "blue", "green", "pink", "purple",
            "yellow", "orange", "brown", "silver", "gold", "metal", "cloth", "fabric",
            "leather", "transparent", "color", "colour", "dark", "light", "diffuse"
        };

        static bool SpecificSlot(string name)
        {
            var spaced = System.Text.RegularExpressions.Regex.Replace(name ?? "", @"(?<=[a-z])(?=[A-Z])", " ");
            var words = System.Text.RegularExpressions.Regex.Split(spaced, @"[\W_\d]+");
            return words.Any(w => w.Length > 1 && !Generic.Contains(w) && !Names.Equals(w, "Instance"));
        }

        public static string[] ImportCompanionsAndBind(GameObject outfit, IList<string> unitypackagePaths,
            string preferredToken = null, string[] companionMaterials = null, string materialFolder = null,
            string[] companionOwners = null)
        {
            // The package plan lists exact .mat files. Its parent folders may also
            // contain unrelated purchases, including materials with identical names.
            AssetDatabase.Refresh();
            AssetDatabase.SaveAssets();
            var owners = new Dictionary<string, string>(Names);
            for (int i = 0; companionMaterials != null && i < companionMaterials.Length; i++)
                owners[companionMaterials[i]] = companionOwners != null && i < companionOwners.Length
                    ? companionOwners[i] ?? "" : "";
            var folder = (materialFolder ?? "").Replace('\\', '/').TrimEnd('/') + "/";
            bool manual = folder.StartsWith("Assets/", StringComparison.Ordinal) && folder.Length > 7
                          && !folder.Contains("../") && !folder.Contains("./") && !folder.Contains("//");
            var purchases = new Dictionary<string, Dictionary<string, Material>>(Names);
            var selected = new Dictionary<string, Material>(Names);
            var project = new Dictionary<string, Material>(Names);
            foreach (var path in AssetDatabase.FindAssets("t:Material").Select(AssetDatabase.GUIDToAssetPath)
                                              .OrderBy(p => p, Names))
            {
                if (!path.EndsWith(".mat", StringComparison.OrdinalIgnoreCase)
                    || path.StartsWith("Packages/com.vrcfury.temp/", StringComparison.OrdinalIgnoreCase)
                    || path.StartsWith("Packages/nadena.dev.ndmf/__Generated/", StringComparison.OrdinalIgnoreCase)
                    || path.StartsWith("Library/", StringComparison.OrdinalIgnoreCase)) continue;
                var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
                if (mat == null) continue;
                var pool = manual && path.StartsWith(folder, StringComparison.OrdinalIgnoreCase) ? selected : project;
                if (owners.TryGetValue(path, out var owner))
                {
                    if (!purchases.TryGetValue(owner, out pool))
                        purchases[owner] = pool = new Dictionary<string, Material>(Names);
                }
                if (!pool.ContainsKey(mat.name)) pool[mat.name] = mat;
                else if (pool == project) project[mat.name] = null; // Ambiguous outside the outfit.
            }

            var missing = new List<string>();
            var renderers = new List<Renderer>();
            renderers.AddRange(outfit.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true));
            renderers.AddRange(outfit.GetComponentsInChildren<MeshRenderer>(includeInactive: true));
            foreach (var r in renderers)
            {
                string garment = r.gameObject.name;
                var scopes = purchases.OrderByDescending(p => p.Key.Split('|').Contains(garment, Names))
                                      .Select(p => p.Value).Concat(new[] { selected }).ToArray();
                // Prefab overrides must be serialized, or Unity restores the FBX default on save.
                var so = PrefabUtility.IsPartOfPrefabInstance(r) ? new SerializedObject(r) : null;
                var array = so == null ? null : so.FindProperty("m_Materials");
                var mats = r.sharedMaterials;
                bool changed = false;
                for (int i = 0; i < mats.Length; i++)
                {
                    var element = array != null && array.isArray && i < array.arraySize
                        ? array.GetArrayElementAtIndex(i) : null;
                    var current = element == null ? mats[i] : element.objectReferenceValue as Material;
                    string slot = current == null ? "" : current.name;
                    string label = garment + " slot[" + i + "] " + (slot.Length == 0 ? "<unnamed>" : slot);
                    string reason = "exact slot";
                    Material match = null;
                    // Finish the exact slot pass across all purchases and the manual folder first.
                    foreach (bool exact in new[] { true, false })
                    {
                        foreach (var scope in scopes)
                        {
                            if (exact) scope.TryGetValue(slot, out match);
                            else match = TryFindMaterial(scope, garment, slot, preferredToken, out reason);
                            if (match == null) continue;
                            reason = (scope == selected ? "material folder " : "companion ") + reason;
                            break;
                        }
                        if (match != null) break;
                    }
                    if (match == null)
                    {
                        if (!SpecificSlot(slot)) reason = "generic or empty slot";
                        else if (!project.TryGetValue(slot, out match)) reason = "no exact project slot match";
                        else reason = match == null ? "ambiguous project slot" : "exact project slot";
                    }
                    if (so != null && element == null)
                    {
                        match = null;
                        reason = "prefab slot unavailable";
                    }
                    if (match == null) missing.Add(label);
                    else if (match != current)
                    {
                        if (element != null) element.objectReferenceValue = match;
                        else mats[i] = match;
                        changed = true;
                    }
                    Debug.Log(OutfitPipeline.SENTINEL_PREFIX + " MaterialBinder: " + label
                              + " -> " + (match == null ? "<none>" : AssetDatabase.GetAssetPath(match))
                              + " reason=" + reason);
                }
                if (!changed) continue;
                if (so != null)
                {
                    so.ApplyModifiedPropertiesWithoutUndo();
                    PrefabUtility.RecordPrefabInstancePropertyModifications(r);
                }
                else r.sharedMaterials = mats;
                EditorUtility.SetDirty(r);
            }

            if (missing.Count > 0)
                Debug.LogWarning(OutfitPipeline.SENTINEL_PREFIX + " Missing vendor materials: " + string.Join(", ", missing));
            UpgradePoiyomiShaders(renderers);
            return missing.ToArray();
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
                                        string goName, string slotName, string preferredToken, out string reason)
        {
            reason = "exact garment";
            if (matsByName.Count == 0) return null;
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
                    if (Generic.Contains(st)) continue;
                    foreach (var mt in matTokens)
                    {
                        if (Generic.Contains(mt)) continue;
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

                bool hasPreferred = !string.IsNullOrEmpty(preferredToken)
                    && matName.IndexOf(preferredToken, StringComparison.OrdinalIgnoreCase) >= 0;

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
            reason = bestHasPreferred ? "fuzzy with preferred token" : "fuzzy";
            if (bestName != null) return matsByName[bestName];

            // Fallback: nothing token-matched. If caller set a preferred_token
            // (e.g. "Red"), grab the shortest material name containing it.
            // Solves the case where an outfit has a sub-mesh ('Cardigan') whose
            // name token doesn't appear in any vendor material — better to
            // assign the user's chosen variant flavor than leave it null.
            if (!string.IsNullOrEmpty(preferredToken))
            {
                reason = "preferred token fallback";
                string fallback = null;
                int fallbackLen = int.MaxValue;
                foreach (var kv in matsByName)
                {
                    var matName = kv.Key;
                    if (matName.IndexOf(preferredToken, StringComparison.OrdinalIgnoreCase) >= 0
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
