// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// variants.json: the main avatar root plus the derived roots rebuilt from it.
    /// JsonUtility-compatible (plain fields, arrays of objects, no dictionaries).
    /// Schema and semantics: tools/unity/Editor/Variants/VARIANT-SPEC.md.
    /// </summary>
    [Serializable]
    public class VariantSpec
    {
        /// <summary>Name of the source-of-truth avatar root in the scene.</summary>
        public string main_root = "";
        public VariantDefinition[] variants = new VariantDefinition[0];

        public VariantDefinition Find(string name)
        {
            if (variants == null || string.IsNullOrEmpty(name)) return null;
            foreach (var v in variants)
                if (v != null && v.name == name) return v;
            return null;
        }

        /// <summary>Source root name of a variant ("" means the main root).</summary>
        public string SourceOf(VariantDefinition v)
        {
            return v == null || string.IsNullOrEmpty(v.source) ? main_root : v.source;
        }
    }

    [Serializable]
    public class VariantDefinition
    {
        /// <summary>Name of the derived root this entry builds.</summary>
        public string name = "";
        /// <summary>Root to clone; empty = main_root. May name another variant.</summary>
        public string source = "";
        /// <summary>Objects removed from the clone: child paths, names or globs.</summary>
        public string[] drop = new string[0];
        public ActiveState[] set_active = new ActiveState[0];
        public MaterialSwap[] material_swaps = new MaterialSwap[0];
        public BlendshapeWeight[] blendshapes = new BlendshapeWeight[0];
        /// <summary>VRCFury Toggle menu paths whose components are removed from the clone.</summary>
        public string[] remove_vrcfury_toggles = new string[0];
        /// <summary>Captured after the first upload. Empty = new avatar.</summary>
        public string blueprint_id = "";
        /// <summary>Android/iOS variant: name of the PC root (a variant or main_root) whose blueprint id it shares.</summary>
        public string platform_pair_of = "";
    }

    [Serializable]
    public class ActiveState
    {
        public string path = "";
        public bool active;
    }

    [Serializable]
    public class MaterialSwap
    {
        /// <summary>"*" = every renderer; otherwise a path, name or glob.</summary>
        public string renderer = "*";
        /// <summary>Material slot index; -1 = any slot.</summary>
        public int slot = -1;
        /// <summary>Material asset path (".mat") or material name to replace; empty = whatever is in the slot.</summary>
        public string from = "";
        /// <summary>Material asset path to put in the matching slots.</summary>
        public string to = "";
    }

    [Serializable]
    public class BlendshapeWeight
    {
        /// <summary>"*" = every skinned mesh that has the shape; otherwise a path, name or glob.</summary>
        public string renderer = "";
        public string shape = "";
        public float weight;
    }

    /// <summary>Loading, linting and saving variants.json.</summary>
    public static class VariantSpecIO
    {
        public const string DefaultPath = "Assets/AvatarPipeline/variants.json";
        public const string ArgName = "-variantSpec";
        /// <summary>The documentation placeholder. Always treated as "no id".</summary>
        public const string PlaceholderBlueprintId = "avtr_00000000-0000-0000-0000-000000000000";

        /// <summary>explicit path, else -variantSpec, else Assets/AvatarPipeline/variants.json.</summary>
        public static string ResolvePath(string explicitPath)
        {
            if (!string.IsNullOrEmpty(explicitPath)) return explicitPath;
            var arg = VariantsArgs.Get(ArgName);
            return string.IsNullOrEmpty(arg) ? DefaultPath : arg;
        }

        /// <summary>Trimmed id; the all-zero placeholder and whitespace become "".</summary>
        public static string NormalizeId(string id)
        {
            var s = (id ?? "").Trim();
            return s == PlaceholderBlueprintId ? "" : s;
        }

        /// <summary>
        /// Parses and lints the spec. Returns null when the file is missing or unparsable;
        /// schema problems land in <paramref name="errors"/> / <paramref name="warnings"/>.
        /// </summary>
        public static VariantSpec Load(string path, List<string> errors, List<string> warnings)
        {
            var abs = VariantsPaths.ToAbsolute(path);
            if (!File.Exists(abs))
            {
                errors.Add("variant spec not found: " + path + " (copy examples/variants/variants.example.json to Assets/AvatarPipeline/variants.json)");
                return null;
            }
            string text;
            try
            {
                text = File.ReadAllText(abs);
            }
            catch (Exception e)
            {
                errors.Add("cannot read " + path + ": " + e.Message);
                return null;
            }

            string parseError;
            var tree = JsonLint.Parse(text, out parseError);
            if (parseError != null)
            {
                errors.Add(path + ": " + parseError);
                return null;
            }
            var lint = new JsonLint();
            Lint(tree, lint);
            errors.AddRange(lint.Errors);
            warnings.AddRange(lint.Warnings);

            VariantSpec spec;
            try
            {
                spec = JsonUtility.FromJson<VariantSpec>(text);
            }
            catch (Exception e)
            {
                errors.Add(path + ": " + e.Message);
                return null;
            }
            if (spec == null)
            {
                errors.Add(path + ": empty spec");
                return null;
            }
            Normalize(spec);
            return spec;
        }

        public static void Save(VariantSpec spec, string path)
        {
            Normalize(spec);
            var abs = VariantsPaths.ToAbsolute(path);
            var dir = Path.GetDirectoryName(abs);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(abs, JsonUtility.ToJson(spec, true) + "\n");
            var rel = VariantsPaths.ToProjectRelative(abs);
            if (rel != null && rel.StartsWith("Assets/", StringComparison.Ordinal))
                AssetDatabase.ImportAsset(rel, ImportAssetOptions.ForceSynchronousImport);
        }

        /// <summary>Replaces nulls with empty values and trims names.</summary>
        public static void Normalize(VariantSpec spec)
        {
            if (spec == null) return;
            spec.main_root = (spec.main_root ?? "").Trim();
            if (spec.variants == null) spec.variants = new VariantDefinition[0];
            var clean = new List<VariantDefinition>();
            foreach (var v in spec.variants)
            {
                if (v == null) continue;
                v.name = (v.name ?? "").Trim();
                v.source = (v.source ?? "").Trim();
                v.blueprint_id = (v.blueprint_id ?? "").Trim();
                v.platform_pair_of = (v.platform_pair_of ?? "").Trim();
                if (v.drop == null) v.drop = new string[0];
                if (v.set_active == null) v.set_active = new ActiveState[0];
                if (v.material_swaps == null) v.material_swaps = new MaterialSwap[0];
                if (v.blendshapes == null) v.blendshapes = new BlendshapeWeight[0];
                if (v.remove_vrcfury_toggles == null) v.remove_vrcfury_toggles = new string[0];
                foreach (var s in v.set_active) if (s != null) s.path = s.path ?? "";
                foreach (var m in v.material_swaps)
                {
                    if (m == null) continue;
                    m.renderer = string.IsNullOrEmpty(m.renderer) ? "*" : m.renderer.Trim();
                    m.from = (m.from ?? "").Trim();
                    m.to = (m.to ?? "").Trim();
                }
                foreach (var b in v.blendshapes)
                {
                    if (b == null) continue;
                    b.renderer = (b.renderer ?? "").Trim();
                    b.shape = b.shape ?? "";
                }
                clean.Add(v);
            }
            spec.variants = clean.ToArray();
        }

        static readonly string[] VariantRequired = { "name" };
        static readonly string[] VariantOptional =
        {
            "source", "drop", "set_active", "material_swaps", "blendshapes",
            "remove_vrcfury_toggles", "blueprint_id", "platform_pair_of"
        };

        static void Lint(object tree, JsonLint lint)
        {
            var root = lint.Object(tree, "spec", new[] { "main_root" }, new[] { "variants" });
            if (root == null) return;
            lint.Expect(root, "main_root", JsonLint.Kind.String, "spec");
            var variants = lint.ExpectArray(root, "variants", JsonLint.Kind.Object, "spec");
            if (variants == null) return;
            for (int i = 0; i < variants.Count; i++)
            {
                string where = "variants[" + i + "]";
                var v = lint.Object(variants[i], where, VariantRequired, VariantOptional);
                if (v == null) continue;
                foreach (var key in new[] { "name", "source", "blueprint_id", "platform_pair_of" })
                    lint.Expect(v, key, JsonLint.Kind.String, where);
                lint.ExpectArray(v, "drop", JsonLint.Kind.String, where);
                lint.ExpectArray(v, "remove_vrcfury_toggles", JsonLint.Kind.String, where);

                var setActive = lint.ExpectArray(v, "set_active", JsonLint.Kind.Object, where);
                if (setActive != null)
                    for (int j = 0; j < setActive.Count; j++)
                    {
                        string w = where + ".set_active[" + j + "]";
                        var o = lint.Object(setActive[j], w, new[] { "path", "active" }, new string[0]);
                        lint.Expect(o, "path", JsonLint.Kind.String, w);
                        lint.Expect(o, "active", JsonLint.Kind.Bool, w);
                    }

                var swaps = lint.ExpectArray(v, "material_swaps", JsonLint.Kind.Object, where);
                if (swaps != null)
                    for (int j = 0; j < swaps.Count; j++)
                    {
                        string w = where + ".material_swaps[" + j + "]";
                        var o = lint.Object(swaps[j], w, new[] { "slot", "to" }, new[] { "renderer", "from" });
                        lint.Expect(o, "renderer", JsonLint.Kind.String, w);
                        lint.Expect(o, "slot", JsonLint.Kind.Number, w);
                        lint.Expect(o, "from", JsonLint.Kind.String, w);
                        lint.Expect(o, "to", JsonLint.Kind.String, w);
                    }

                var shapes = lint.ExpectArray(v, "blendshapes", JsonLint.Kind.Object, where);
                if (shapes != null)
                    for (int j = 0; j < shapes.Count; j++)
                    {
                        string w = where + ".blendshapes[" + j + "]";
                        var o = lint.Object(shapes[j], w, new[] { "renderer", "shape", "weight" }, new string[0]);
                        lint.Expect(o, "renderer", JsonLint.Kind.String, w);
                        lint.Expect(o, "shape", JsonLint.Kind.String, w);
                        lint.Expect(o, "weight", JsonLint.Kind.Number, w);
                    }
            }
        }
    }
}
