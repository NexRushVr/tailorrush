// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>colorways.json. Schema: VARIANT-SPEC.md, section "colorways.json".</summary>
    [Serializable]
    public class ColorwayConfig
    {
        /// <summary>Avatar root whose worn materials are recoloured. Empty = main_root of variants.json.</summary>
        public string root = "";
        /// <summary>Name of the variant root per colorway. Tokens: {main_root}, {colorway}.</summary>
        public string root_name_template = ColorwayMaterials.DefaultRootNameTemplate;
        public ColorwayFamily[] families = new ColorwayFamily[0];
    }

    [Serializable]
    public class ColorwayFamily
    {
        /// <summary>Case-insensitive substring of the material names (as worn by the root) in this family.</summary>
        public string material_name_contains = "";
        /// <summary>Asset folder searched (recursively) for this family's colorway textures.</summary>
        public string texture_folder = "";
        public string base_color_property = "_MainTex";
        public ColorwayTexture[] colorways = new ColorwayTexture[0];
    }

    [Serializable]
    public class ColorwayTexture
    {
        public string name = "";
        /// <summary>Case-insensitive substring that picks this colorway's base colour texture in texture_folder.</summary>
        public string texture_name_contains = "";
    }

    /// <summary>
    /// Vendors often ship colorways as extra base-colour textures for one material. This
    /// makes a real material per (family material, colorway) so a variant root can swap
    /// to it:
    ///   Assets/AvatarPipeline/Generated/&lt;variant root&gt;/&lt;material&gt;_&lt;colorway&gt;.mat
    /// Each copy is regenerated from the worn material on every run (shader, properties,
    /// keywords, tags, render queue) with only the base colour texture replaced, and is
    /// updated in place so its GUID never changes and nothing that references it breaks.
    /// A family without a texture for a colorway keeps the original material. Locked
    /// Poiyomi materials are skipped with a warning. Optionally merges one variant entry
    /// per colorway (material_swaps only) into variants.json.
    /// </summary>
    public static class ColorwayMaterials
    {
        public const string DefaultConfigPath = "Assets/AvatarPipeline/colorways.json";
        public const string ConfigArgName = "-colorwayConfig";
        public const string DefaultRootNameTemplate = "{main_root} [Colorway {colorway}]";
        const string Tool = "colorways";

        static readonly string[] NonColorWords = { "normal", "metal", "rough", "smooth", "gloss", "specular", "occlusion", "height", "emission", "emissive", "mask", "opacity", "displace" };
        static readonly string[] NonColorTokens = { "n", "nrm", "nor", "ao", "mr", "rma", "orm", "mra", "arm", "spec", "em", "emi" };

        [MenuItem(VariantsPaths.MenuRoot + "Colorways/Generate Materials", false, 40)]
        static void GenerateMenu() { Generate(); }

        [MenuItem(VariantsPaths.MenuRoot + "Colorways/Generate Materials And Update Spec", false, 41)]
        static void GenerateAndUpdateMenu() { Generate(null, true); }

        /// <summary>
        /// -executeMethod AvatarPipeline.Variants.ColorwayMaterials.RunBatch
        ///   [-scene path] [-colorwayConfig path] [-variantSpec path] [-updateSpec]
        /// </summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                return !Generate(null, VariantsArgs.Has("-updateSpec")).StartsWith("ERROR", StringComparison.Ordinal);
            });
        }

        /// <summary>Generates the colorway materials; with updateSpec also merges variant entries. Safe over Unity MCP.</summary>
        public static string Generate(string configPath = null, bool updateSpec = false, string specPath = null)
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) return Fail("exit play mode first");

            if (string.IsNullOrEmpty(configPath)) configPath = VariantsArgs.Get(ConfigArgName);
            if (string.IsNullOrEmpty(configPath)) configPath = DefaultConfigPath;
            var config = LoadConfig(configPath);
            if (config == null) return Fail(configPath + " could not be loaded (see the ERROR lines above)");

            specPath = VariantSpecIO.ResolvePath(specPath);
            VariantSpec spec = null;
            bool specExists = File.Exists(VariantsPaths.ToAbsolute(specPath));
            if (specExists)
            {
                var errors = new List<string>();
                var warnings = new List<string>();
                spec = VariantSpecIO.Load(specPath, errors, warnings);
                foreach (var w in warnings) VariantsLog.Warn("spec", w);
                foreach (var e in errors) VariantsLog.Error("spec", e);
                if (spec == null || errors.Count > 0)
                {
                    if (updateSpec) return Fail(specPath + " has errors; fix them before updating it");
                    spec = null;
                }
            }

            string rootName = !string.IsNullOrEmpty(config.root) ? config.root.Trim() : spec != null ? spec.main_root : "";
            if (string.IsNullOrEmpty(rootName))
                return Fail("no root: set \"root\" in " + configPath + " or main_root in " + specPath);
            string template = string.IsNullOrEmpty(config.root_name_template) ? DefaultRootNameTemplate : config.root_name_template;
            if (template.IndexOf("{colorway}", StringComparison.Ordinal) < 0)
                return Fail("root_name_template must contain {colorway}, otherwise every colorway gets the same root name");

            string err;
            var root = SceneAvatars.FindUnique(SceneManager.GetActiveScene(), rootName, out err);
            if (root == null) return Fail(err);

            var worn = new List<Material>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
                foreach (var m in r.sharedMaterials)
                    if (m != null && !worn.Contains(m)) worn.Add(m);

            // colorway name -> (from key, generated path), in config order
            var swapsByColorway = new List<KeyValuePair<string, List<KeyValuePair<string, string>>>>();
            var generatedSources = new Dictionary<string, Material>(StringComparer.OrdinalIgnoreCase);
            int created = 0, updated = 0, unchanged = 0, skippedLocked = 0, errorsCount = 0, missingTextures = 0;

            for (int fi = 0; fi < config.families.Length; fi++)
            {
                var family = config.families[fi];
                string fam = "families[" + fi + "] '" + family.material_name_contains + "'";
                if (string.IsNullOrEmpty(family.material_name_contains))
                {
                    VariantsLog.Error(Tool, fam + ": material_name_contains is empty");
                    errorsCount++;
                    continue;
                }
                string folder = (family.texture_folder ?? "").Replace('\\', '/').TrimEnd('/');
                if (!AssetDatabase.IsValidFolder(folder))
                {
                    VariantsLog.Error(Tool, fam + ": texture_folder '" + family.texture_folder + "' is not an asset folder");
                    errorsCount++;
                    continue;
                }
                string property = string.IsNullOrEmpty(family.base_color_property) ? "_MainTex" : family.base_color_property;

                var sources = worn.Where(m => m.name.IndexOf(family.material_name_contains, StringComparison.OrdinalIgnoreCase) >= 0).ToList();
                if (sources.Count == 0)
                {
                    VariantsLog.Warn(Tool, fam + ": no material worn by '" + rootName + "' has that in its name (skipped)");
                    continue;
                }
                var textures = AssetDatabase.FindAssets("t:Texture2D", new[] { folder })
                    .Select(guid => AssetDatabase.GUIDToAssetPath(guid)).Distinct().ToList();

                foreach (var source in sources)
                {
                    string sourcePath = AssetDatabase.GetAssetPath(source);
                    string mat = "'" + source.name + "'";
                    if (sourcePath.StartsWith(VariantsPaths.GeneratedRoot + "/", StringComparison.Ordinal))
                    {
                        VariantsLog.Warn(Tool, fam + ": " + mat + " is itself a generated material (" + sourcePath + "); the root should wear the original (skipped)");
                        continue;
                    }
                    if (PoiyomiLock.IsLocked(source))
                    {
                        VariantsLog.Warn(Tool, fam + ": " + mat + " is a locked Poiyomi material; " + PoiyomiLock.UnlockHint + " (skipped)");
                        skippedLocked++;
                        continue;
                    }
                    if (!source.HasProperty(property))
                    {
                        VariantsLog.Error(Tool, fam + ": " + mat + " (shader " + source.shader.name + ") has no property " + property + "; set base_color_property");
                        errorsCount++;
                        continue;
                    }
                    // standalone .mat files are matched by path, materials embedded in a model by name
                    string fromKey = sourcePath.EndsWith(".mat", StringComparison.OrdinalIgnoreCase) && AssetDatabase.IsMainAsset(source) ? sourcePath : source.name;

                    foreach (var colorway in family.colorways)
                    {
                        if (colorway == null || string.IsNullOrEmpty(colorway.name) || string.IsNullOrEmpty(colorway.texture_name_contains))
                        {
                            VariantsLog.Error(Tool, fam + ": a colorway needs both name and texture_name_contains");
                            errorsCount++;
                            continue;
                        }
                        string why;
                        var texture = PickTexture(textures, colorway.texture_name_contains, out why);
                        if (texture == null)
                        {
                            if (why == null)
                            {
                                VariantsLog.Info(Tool, fam + ": no texture containing '" + colorway.texture_name_contains + "' in " + folder + "; " + mat + " keeps its material in colorway '" + colorway.name + "'");
                                missingTextures++;
                            }
                            else
                            {
                                VariantsLog.Error(Tool, fam + ": colorway '" + colorway.name + "': " + why);
                                errorsCount++;
                            }
                            continue;
                        }

                        string variantName = template.Replace("{main_root}", rootName).Replace("{colorway}", colorway.name);
                        string dir = VariantsPaths.GeneratedRoot + "/" + VariantsPaths.SanitizeName(variantName);
                        string fileBase = VariantsPaths.SanitizeName(source.name + "_" + colorway.name);
                        string path = dir + "/" + fileBase + ".mat";

                        Material previous;
                        if (generatedSources.TryGetValue(path, out previous) && previous != source)
                        {
                            VariantsLog.Error(Tool, fam + ": two different materials named " + mat + " would both write " + path + "; rename one of them");
                            errorsCount++;
                            continue;
                        }
                        generatedSources[path] = source;

                        if (!VariantsPaths.EnsureAssetFolder(dir))
                        {
                            VariantsLog.Error(Tool, "cannot create folder " + dir);
                            errorsCount++;
                            continue;
                        }
                        string state = WriteMaterial(source, path, fileBase, property, texture);
                        if (state == "locked")
                        {
                            VariantsLog.Warn(Tool, path + " is locked, so it was not refreshed; " + PoiyomiLock.UnlockHint);
                            skippedLocked++;
                        }
                        else if (state == "created") created++;
                        else if (state == "updated") updated++;
                        else unchanged++;
                        if (state != "locked")
                            VariantsLog.Info(Tool, "colorway '" + colorway.name + "': " + mat + " -> " + path + " (" + property + " = " + Path.GetFileName(AssetDatabase.GetAssetPath(texture)) + ", " + state + ")");

                        AddSwap(swapsByColorway, variantName, fromKey, path);
                    }
                }
            }
            AssetDatabase.SaveAssets();

            var variantNames = swapsByColorway.Select(kv => kv.Key).ToList();
            bool specWritten = false;
            if (updateSpec)
            {
                if (errorsCount > 0)
                {
                    VariantsLog.Warn(Tool, "spec not updated because of the errors above");
                }
                else if (swapsByColorway.Count == 0)
                {
                    VariantsLog.Warn(Tool, "nothing generated, spec not updated");
                }
                else
                {
                    if (spec == null) spec = new VariantSpec { main_root = rootName };
                    MergeIntoSpec(spec, rootName, swapsByColorway);
                    VariantSpecIO.Save(spec, specPath);
                    specWritten = true;
                    VariantsLog.Info(Tool, "merged " + swapsByColorway.Count + " colorway variant(s) into " + specPath + "; run Rebuild All to build the roots");
                }
            }

            var payload = new JsonOut()
                .Str("tool", "variants.colorways")
                .Str("config", configPath)
                .Str("root", rootName)
                .Num("created", created).Num("updated", updated).Num("unchanged", unchanged)
                .Num("skipped_locked", skippedLocked).Num("missing_textures", missingTextures).Num("errors", errorsCount)
                .Strs("variants", variantNames)
                .Str("spec", specWritten ? specPath : null);
            if (errorsCount > 0)
            {
                VariantsLog.Info(Tool, "result " + payload);
                return Fail(errorsCount + " error(s) while generating colorway materials");
            }
            VariantsLog.Done(payload);
            return "colorways: created " + created + ", updated " + updated + ", unchanged " + unchanged + ", locked skipped " + skippedLocked
                + (specWritten ? "; spec updated with " + variantNames.Count + " variant(s)" : "");
        }

        static string Fail(string message)
        {
            VariantsLog.Fail(Tool, message);
            return "ERROR: " + message;
        }

        static ColorwayConfig LoadConfig(string path)
        {
            var abs = VariantsPaths.ToAbsolute(path);
            if (!File.Exists(abs))
            {
                VariantsLog.Error(Tool, "colorway config not found: " + path + " (copy examples/variants/colorways.example.json)");
                return null;
            }
            string text = File.ReadAllText(abs);
            string parseError;
            var tree = JsonLint.Parse(text, out parseError);
            if (parseError != null)
            {
                VariantsLog.Error(Tool, path + ": " + parseError);
                return null;
            }
            var lint = new JsonLint();
            var top = lint.Object(tree, "colorways", new[] { "families" }, new[] { "root", "root_name_template" });
            lint.Expect(top, "root", JsonLint.Kind.String, "colorways");
            lint.Expect(top, "root_name_template", JsonLint.Kind.String, "colorways");
            var families = lint.ExpectArray(top, "families", JsonLint.Kind.Object, "colorways");
            if (families != null)
            {
                for (int i = 0; i < families.Count; i++)
                {
                    string where = "families[" + i + "]";
                    var f = lint.Object(families[i], where, new[] { "material_name_contains", "texture_folder", "colorways" }, new[] { "base_color_property" });
                    lint.Expect(f, "material_name_contains", JsonLint.Kind.String, where);
                    lint.Expect(f, "texture_folder", JsonLint.Kind.String, where);
                    lint.Expect(f, "base_color_property", JsonLint.Kind.String, where);
                    var cws = lint.ExpectArray(f, "colorways", JsonLint.Kind.Object, where);
                    if (cws == null) continue;
                    for (int j = 0; j < cws.Count; j++)
                    {
                        string w = where + ".colorways[" + j + "]";
                        var c = lint.Object(cws[j], w, new[] { "name", "texture_name_contains" }, new string[0]);
                        lint.Expect(c, "name", JsonLint.Kind.String, w);
                        lint.Expect(c, "texture_name_contains", JsonLint.Kind.String, w);
                    }
                }
            }
            foreach (var w in lint.Warnings) VariantsLog.Warn(Tool, path + ": " + w);
            foreach (var e in lint.Errors) VariantsLog.Error(Tool, path + ": " + e);
            if (lint.Errors.Count > 0) return null;

            var config = JsonUtility.FromJson<ColorwayConfig>(text);
            if (config == null) return null;
            if (config.families == null) config.families = new ColorwayFamily[0];
            foreach (var f in config.families)
                if (f != null && f.colorways == null) f.colorways = new ColorwayTexture[0];
            config.families = config.families.Where(f => f != null).ToArray();
            return config;
        }

        /// <summary>
        /// The one base-colour texture whose file name contains <paramref name="token"/>.
        /// Obvious non-colour maps (normal, metallic, AO, mask...) are ignored when more
        /// than one file matches. Returns null with why == null when nothing matches, or
        /// with a reason when the choice is ambiguous.
        /// </summary>
        static Texture PickTexture(List<string> texturePaths, string token, out string why)
        {
            why = null;
            var candidates = texturePaths
                .Where(p => Path.GetFileNameWithoutExtension(p).IndexOf(token, StringComparison.OrdinalIgnoreCase) >= 0)
                .ToList();
            if (candidates.Count == 0) return null;
            if (candidates.Count > 1)
            {
                var colour = candidates.Where(p => !LooksLikeNonColorMap(Path.GetFileNameWithoutExtension(p))).ToList();
                if (colour.Count == 1) candidates = colour;
                else
                {
                    why = candidates.Count + " textures contain '" + token + "' (" + string.Join(", ", candidates.Take(6).Select(p => Path.GetFileName(p)).ToArray())
                        + (candidates.Count > 6 ? ", ..." : "") + "); make texture_name_contains more specific";
                    return null;
                }
            }
            return AssetDatabase.LoadAssetAtPath<Texture>(candidates[0]);
        }

        static bool LooksLikeNonColorMap(string fileName)
        {
            var lower = fileName.ToLowerInvariant();
            foreach (var word in NonColorWords)
                if (lower.Contains(word)) return true;
            foreach (var token in lower.Split('_', '-', ' ', '.'))
                if (Array.IndexOf(NonColorTokens, token) >= 0) return true;
            return false;
        }

        /// <summary>
        /// Creates or refreshes the generated material in place. Returns "created",
        /// "updated", "unchanged" or "locked" (an existing locked copy is left alone).
        /// </summary>
        static string WriteMaterial(Material source, string path, string assetName, string property, Texture texture)
        {
            var target = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (target != null && PoiyomiLock.IsLocked(target)) return "locked";

            bool create = target == null;
            string before = null;
            if (create)
            {
                target = new Material(source);
            }
            else
            {
                before = EditorJsonUtility.ToJson(target);
            }

            EditorUtility.CopySerialized(source, target);
            target.name = assetName;
            target.hideFlags = HideFlags.None;
            target.SetTexture(property, texture);

            if (create)
            {
                AssetDatabase.CreateAsset(target, path);
                return "created";
            }
            if (EditorJsonUtility.ToJson(target) == before) return "unchanged";
            EditorUtility.SetDirty(target);
            return "updated";
        }

        static void AddSwap(List<KeyValuePair<string, List<KeyValuePair<string, string>>>> byColorway, string variantName, string fromKey, string path)
        {
            List<KeyValuePair<string, string>> list = null;
            foreach (var kv in byColorway)
                if (kv.Key == variantName) list = kv.Value;
            if (list == null)
            {
                list = new List<KeyValuePair<string, string>>();
                byColorway.Add(new KeyValuePair<string, List<KeyValuePair<string, string>>>(variantName, list));
            }
            if (!list.Any(p => p.Key == fromKey)) list.Add(new KeyValuePair<string, string>(fromKey, path));
        }

        /// <summary>
        /// One variant per colorway. Existing entries keep everything else (drops, ids,
        /// pairs, other swaps); a swap for the same "from" on every renderer is updated.
        /// </summary>
        static void MergeIntoSpec(VariantSpec spec, string rootName, List<KeyValuePair<string, List<KeyValuePair<string, string>>>> byColorway)
        {
            if (string.IsNullOrEmpty(spec.main_root)) spec.main_root = rootName;
            var variants = spec.variants.ToList();
            foreach (var kv in byColorway)
            {
                var v = spec.Find(kv.Key);
                bool isNew = v == null;
                if (isNew)
                {
                    v = new VariantDefinition { name = kv.Key, source = rootName == spec.main_root ? "" : rootName };
                    variants.Add(v);
                }
                var swaps = v.material_swaps.ToList();
                int added = 0, changed = 0;
                foreach (var pair in kv.Value)
                {
                    var existing = swaps.FirstOrDefault(s => s.from == pair.Key && (s.renderer == "*" || s.renderer == "") && s.slot < 0);
                    if (existing == null)
                    {
                        swaps.Add(new MaterialSwap { renderer = "*", slot = -1, from = pair.Key, to = pair.Value });
                        added++;
                    }
                    else if (existing.to != pair.Value)
                    {
                        existing.to = pair.Value;
                        changed++;
                    }
                }
                v.material_swaps = swaps.ToArray();
                VariantsLog.Info(Tool, (isNew ? "added variant '" : "updated variant '") + kv.Key + "': " + added + " swap(s) added, " + changed + " changed");
            }
            spec.variants = variants.ToArray();
        }
    }
}
