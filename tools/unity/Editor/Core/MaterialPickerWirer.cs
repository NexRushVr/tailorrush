// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Generic VRCFury Material Toggle picker wirer. Creates N exclusive-tag
    /// toggles that swap a material slot on a list of SMRs at runtime.
    ///
    /// Use case: outfits that ship several BaseColor variants in one folder
    /// (vendors commonly ship 5-6). After the standard Run From Args attaches
    /// the outfit, call this with:
    ///
    ///     MaterialPickerWirer.Wire(new MaterialPickerSpec {
    ///         avatar = avatar,                          // root GO under VRCAvatarDescriptor
    ///         menuPath = "Materials/Bodysuit Color",    // grouped under one menu folder
    ///         exclusiveTag = "BodysuitColor",           // VRCFury exclusive group key
    ///         variantMaterials = new[] {
    ///             AssetDatabase.LoadAssetAtPath&lt;Material&gt;(".../Color1.mat"),
    ///             ...
    ///         },
    ///         variantNames = new[] { "Color 1", "Color 2", ... },
    ///         targetRendererNames = new[] { "Bodysuit", "Sleeves", "Bottoms" },
    ///         materialIndex = 0,
    ///         defaultIndex = 3, // 0-based; the active variant on first load
    ///         saved = true,
    ///     });
    ///
    /// Idempotent: removes existing pickers with the same exclusiveTag prefix
    /// before creating new ones.
    ///
    /// VRCFury reflection notes (checked against com.vrcfury.vrcfury 1.1426.0):
    ///   - VF.Model.StateAction.MaterialAction: `Renderer renderer`,
    ///     `int materialIndex`, `GuidMaterial mat` (the obsolete field is
    ///     `obj`). `mat` is typed VF.Model.GuidMaterial, NOT
    ///     UnityEngine.Material; its implicit operator from Material fills the
    ///     object reference and id.
    ///   - VF.Model.Feature.Toggle has `name`, `state`, `saved`, `defaultOn`,
    ///     `exclusiveTag` and `enableExclusiveTag`. ToggleBuilder only honours
    ///     exclusiveTag when enableExclusiveTag is true — without it the
    ///     variants are NOT mutually exclusive and the last layer wins.
    /// </summary>
    public static class MaterialPickerWirer
    {
        const string SENTINEL = "[AVATAR_PIPELINE] picker:";

        public class MaterialPickerSpec
        {
            public GameObject avatar;
            public string menuPath = "Materials/Color";   // VRCFury menu folder; toggles named "<menuPath>/<variantName>"
            public string exclusiveTag = "Color";          // VRCFury exclusive-tag group key
            public Material[] variantMaterials;
            public string[] variantNames;                  // human-readable names; defaults to "Color 1..N"
            public string[] targetRendererNames;           // SMR GameObject names to apply on
            public int materialIndex = 0;                  // slot index on each SMR
            public int defaultIndex = 0;                   // 0-based variant index that's defaultOn
            public bool saved = true;                      // VRCFury saved=true → persist user choice
            public string holderPrefix = "VRCFury_";       // GameObject name prefix; full name = "<prefix><exclusiveTag>_<i+1>"
        }

        public class WireResult
        {
            public int created;
            public int removedExisting;
            public List<string> warnings = new List<string>();
        }

        public static WireResult Wire(MaterialPickerSpec spec)
        {
            var result = new WireResult();
            if (spec == null || spec.avatar == null)
            {
                result.warnings.Add("avatar is null");
                Debug.LogError($"{SENTINEL} avatar is null");
                return result;
            }
            if (spec.variantMaterials == null || spec.variantMaterials.Length == 0)
            {
                result.warnings.Add("no variants");
                Debug.LogError($"{SENTINEL} no variantMaterials provided");
                return result;
            }
            if (spec.targetRendererNames == null || spec.targetRendererNames.Length == 0)
            {
                result.warnings.Add("no target renderer names");
                Debug.LogError($"{SENTINEL} no targetRendererNames provided");
                return result;
            }

            // Resolve target SMRs by name
            var targetSMRs = spec.avatar.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                .Where(s => spec.targetRendererNames.Contains(s.gameObject.name))
                .ToArray();
            if (targetSMRs.Length == 0)
            {
                result.warnings.Add($"no target SMRs found from {string.Join(",", spec.targetRendererNames)}");
                Debug.LogError($"{SENTINEL} {result.warnings.Last()}");
                return result;
            }
            Debug.Log($"{SENTINEL} target SMRs: {string.Join(", ", targetSMRs.Select(s => s.gameObject.name))}");

            // Resolve VRCFury types via reflection (so this script doesn't hard-link the assembly).
            var TVRCFury = VrcReflection.FindType("VF.Model.VRCFury");
            var TToggle = VrcReflection.FindType("VF.Model.Feature.Toggle");
            var TState = VrcReflection.FindType("VF.Model.State");
            var TMatAct = VrcReflection.FindType("VF.Model.StateAction.MaterialAction");
            var TActionBase = VrcReflection.FindType("VF.Model.StateAction.Action");
            var TGuidMat = VrcReflection.FindType("VF.Model.GuidMaterial");
            if (TVRCFury == null || TToggle == null || TState == null || TMatAct == null || TGuidMat == null)
            {
                var msg = $"VRCFury types not all resolvable: VRCFury={TVRCFury} Toggle={TToggle} State={TState} MaterialAction={TMatAct} GuidMaterial={TGuidMat}";
                result.warnings.Add(msg);
                Debug.LogError($"{SENTINEL} {msg}");
                return result;
            }

            // Default variantNames to "Color 1..N" if not provided
            var names = new string[spec.variantMaterials.Length];
            for (int i = 0; i < names.Length; i++)
            {
                var given = spec.variantNames != null && i < spec.variantNames.Length ? spec.variantNames[i] : null;
                names[i] = string.IsNullOrEmpty(given) ? $"Color {i + 1}" : given;
            }

            // Remove any prior holders with this prefix+tag combo (idempotent)
            string prefix = $"{spec.holderPrefix}{spec.exclusiveTag}_";
            foreach (var child in spec.avatar.transform.Cast<Transform>().ToList())
            {
                if (child.name.StartsWith(prefix))
                {
                    UnityEngine.Object.DestroyImmediate(child.gameObject);
                    result.removedExisting++;
                }
            }
            if (result.removedExisting > 0)
                Debug.Log($"{SENTINEL} removed {result.removedExisting} prior picker holder(s) with prefix '{prefix}'");

            // Build the holders
            for (int i = 0; i < spec.variantMaterials.Length; i++)
            {
                var mat = spec.variantMaterials[i];
                if (mat == null)
                {
                    result.warnings.Add($"variant {i} material is null");
                    continue;
                }

                var holder = new GameObject($"{prefix}{i + 1}");
                holder.transform.SetParent(spec.avatar.transform, false);
                var vrcfury = holder.AddComponent(TVRCFury);

                // actions list with the right element type
                var listType = typeof(List<>).MakeGenericType(TActionBase ?? TMatAct);
                var actionsList = (System.Collections.IList)Activator.CreateInstance(listType);

                foreach (var smr in targetSMRs)
                {
                    // One NEW action (and GuidMaterial) per renderer per variant.
                    // Actions are [SerializeReference]: a shared or duplicated
                    // instance would make every toggle edit the same object.
                    var action = Activator.CreateInstance(TMatAct);
                    if (!VrcReflection.AssignRendererTarget(action, smr, out _))
                    {
                        result.warnings.Add($"MaterialAction has no usable renderer field for '{smr.gameObject.name}'");
                        Debug.LogError($"{SENTINEL} MaterialAction has no usable renderer field — VRCFury model changed? Skipped '{smr.gameObject.name}'");
                        continue;
                    }
                    SetField(action, "materialIndex", spec.materialIndex);

                    // Wrap Material in GuidMaterial. The implicit operator is what
                    // the checked VRCFury version provides; the field names are a
                    // fallback for older builds.
                    object guidMat = null;
                    var op = TGuidMat.GetMethod("op_Implicit", new[] { typeof(Material) });
                    if (op != null) guidMat = op.Invoke(null, new object[] { mat });
                    if (guidMat == null)
                    {
                        guidMat = Activator.CreateInstance(TGuidMat);
                        if (!TrySetField(guidMat, "mat", mat) &&
                            !TrySetField(guidMat, "material", mat) &&
                            !TrySetField(guidMat, "_mat", mat))
                        {
                            result.warnings.Add($"could not wrap material '{mat.name}' in GuidMaterial");
                            continue;
                        }
                    }
                    SetField(action, "mat", guidMat);

                    actionsList.Add(action);
                }

                var state = Activator.CreateInstance(TState);
                SetField(state, "actions", actionsList);

                var toggle = Activator.CreateInstance(TToggle);
                SetField(toggle, "name", $"{spec.menuPath}/{names[i]}");
                SetField(toggle, "state", state);
                SetField(toggle, "saved", spec.saved);
                SetField(toggle, "defaultOn", i == spec.defaultIndex);
                if (!string.IsNullOrEmpty(spec.exclusiveTag))
                {
                    SetField(toggle, "exclusiveTag", spec.exclusiveTag);
                    // Without this flag VRCFury ignores the tag entirely.
                    SetField(toggle, "enableExclusiveTag", true);
                }

                var contentField = TVRCFury.GetField("content", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                if (contentField != null) contentField.SetValue(vrcfury, toggle);

                var markDirty = TVRCFury.GetMethod("MarkDirty", BindingFlags.Public | BindingFlags.Static);
                markDirty?.Invoke(null, new object[] { vrcfury });
                EditorUtility.SetDirty(vrcfury);
                result.created++;
                Debug.Log($"{SENTINEL} created {holder.name} -> '{spec.menuPath}/{names[i]}' (defaultOn={i == spec.defaultIndex})");
            }

            EditorSceneManager.MarkSceneDirty(spec.avatar.scene);
            EditorSceneManager.SaveScene(spec.avatar.scene);
            Debug.Log($"{SENTINEL} finished — created {result.created} toggle(s), removed {result.removedExisting} prior, saved scene");
            return result;
        }

        // --- Convenience: auto-detect variants from a folder, wire them up ---

        /// <summary>
        /// One-shot wirer that scans a texture folder for BaseColor variants
        /// (matching the same naming as the orchestrator's material variant
        /// scan), derives or creates one Material per variant from a template,
        /// then wires the picker.
        ///
        /// Returns the WireResult plus the variant Material array used.
        /// </summary>
        public static (WireResult, Material[]) AutoDetectAndWire(
            GameObject avatar,
            string textureFolder,
            string templateMatPath,
            string menuPath,
            string exclusiveTag,
            string[] targetRendererNames,
            int materialIndex = 0,
            int defaultIndex = 0)
        {
            var variants = DetectBaseColorVariants(textureFolder, templateMatPath);
            if (variants.Count == 0)
            {
                var w = new WireResult();
                w.warnings.Add($"no BaseColor variants found under {textureFolder}");
                Debug.LogWarning($"{SENTINEL} {w.warnings.Last()}");
                return (w, Array.Empty<Material>());
            }
            var mats = variants.ToArray();
            var spec = new MaterialPickerSpec
            {
                avatar = avatar,
                menuPath = menuPath,
                exclusiveTag = exclusiveTag,
                variantMaterials = mats,
                targetRendererNames = targetRendererNames,
                materialIndex = materialIndex,
                defaultIndex = Math.Min(defaultIndex, mats.Length - 1),
            };
            return (Wire(spec), mats);
        }

        /// <summary>
        /// Scan a texture folder for *_BaseColor [0-9]+.png variants. For
        /// each variant, ensure a sibling Material exists derived from the
        /// template (copy the .mat and swap _MainTex). Returns the loaded
        /// Material[] in numeric order.
        /// </summary>
        public static List<Material> DetectBaseColorVariants(string textureFolder, string templateMatPath)
        {
            var result = new List<Material>();
            if (!AssetDatabase.IsValidFolder(textureFolder))
            {
                Debug.LogError($"{SENTINEL} invalid texture folder: {textureFolder}");
                return result;
            }
            var template = AssetDatabase.LoadAssetAtPath<Material>(templateMatPath);
            if (template == null)
            {
                Debug.LogError($"{SENTINEL} template Material not found at {templateMatPath}");
                return result;
            }

            // Find _MainTex texture asset of the template — used to discover the BaseColor variant set
            var templateMain = template.HasProperty("_MainTex") ? template.GetTexture("_MainTex") : null;
            if (templateMain == null)
            {
                Debug.LogWarning($"{SENTINEL} template has no _MainTex; can't auto-detect variants");
                return result;
            }

            // Match files in folder whose stem looks like "<base> BaseColor N" or "<base>_BaseColor N"
            var allTextures = AssetDatabase.FindAssets("t:Texture2D", new[] { textureFolder })
                .Select(AssetDatabase.GUIDToAssetPath)
                .Where(p => p.StartsWith(textureFolder + "/", StringComparison.OrdinalIgnoreCase) ||
                            p.Equals(textureFolder, StringComparison.OrdinalIgnoreCase))
                .OrderBy(p => p)
                .ToList();
            // Filter to BaseColor-with-trailing-number stems
            var rgx = new System.Text.RegularExpressions.Regex(@"BaseColor\s*(\d+)$", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
            var found = new List<(int idx, string path)>();
            foreach (var p in allTextures)
            {
                var stem = Path.GetFileNameWithoutExtension(p);
                var m = rgx.Match(stem);
                if (m.Success) found.Add((int.Parse(m.Groups[1].Value), p));
            }
            found.Sort((a, b) => a.idx.CompareTo(b.idx));
            if (found.Count == 0)
            {
                Debug.LogWarning($"{SENTINEL} no BaseColor [N] variants found in {textureFolder}");
                return result;
            }

            // Materials live next to the template
            string matDir = Path.GetDirectoryName(templateMatPath).Replace("\\", "/");
            string matStem = Path.GetFileNameWithoutExtension(templateMatPath);

            foreach (var (idx, texPath) in found)
            {
                string variantMatPath = $"{matDir}/{matStem}_Color{idx}.mat";
                if (!File.Exists(variantMatPath))
                {
                    // Duplicate template via AssetDatabase + swap _MainTex
                    if (!AssetDatabase.CopyAsset(templateMatPath, variantMatPath))
                    {
                        Debug.LogWarning($"{SENTINEL} CopyAsset failed for {variantMatPath}");
                        continue;
                    }
                    var m = AssetDatabase.LoadAssetAtPath<Material>(variantMatPath);
                    var tex = AssetDatabase.LoadAssetAtPath<Texture2D>(texPath);
                    if (m != null && tex != null && m.HasProperty("_MainTex"))
                    {
                        m.SetTexture("_MainTex", tex);
                        EditorUtility.SetDirty(m);
                    }
                    AssetDatabase.SaveAssets();
                    Debug.Log($"{SENTINEL} created variant {variantMatPath} (BaseColor {idx})");
                }
                var mat = AssetDatabase.LoadAssetAtPath<Material>(variantMatPath);
                if (mat != null) result.Add(mat);
            }
            return result;
        }

        // ---- helpers ----
        static void SetField(object o, string name, object value)
        {
            var f = o.GetType().GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (f != null) f.SetValue(o, value);
        }

        static bool TrySetField(object o, string name, object value)
        {
            var f = o.GetType().GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (f == null) return false;
            try { f.SetValue(o, value); return true; } catch { return false; }
        }
    }
}
