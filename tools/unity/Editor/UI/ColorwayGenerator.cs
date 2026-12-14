// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline.UI
{
    /// <summary>
    /// Many vendors ship colorways as TEXTURES on a single material, not as
    /// separate .mat files — e.g. one "Dress.mat" plus
    /// "Dress!_BLACK GOLD_Base_color", "Dress_RED_Base_color",
    /// "Dress_SEQUIN_GOLDBLACK_Base_color"... The Material Variants swapper only
    /// swaps .mat ASSETS, so those colorways were invisible. This generator
    /// makes a real .mat per colorway (a duplicate of the base material with
    /// _MainTex swapped) so they become pickable/swappable. Only the assigned
    /// one uploads to VRChat.
    ///
    /// Matching is ANCHORED ON THE MATERIAL NAME (fuzzy, whole-project): for a
    /// material "Dress" we find every base-color texture whose name starts with
    /// "Dress" + a separator (incl. "!") and ends in a base-color suffix; the
    /// middle is the colorway label. This survives vendor quirks like the "!",
    /// multi-token variants, and textures stored in a different folder.
    ///
    /// Re-running re-creates existing colorway .mat files (their GUIDs change),
    /// so re-point any toggle that references an earlier copy.
    /// </summary>
    public static class ColorwayGenerator
    {
        const string SENTINEL = "[AVATAR_PIPELINE]";
        static readonly string[] SkipPrefixes = {
            "Packages/", "Library/",
        };
        // base-color map suffix, e.g. "..._Base_color" / "...BaseMap" / "...Albedo"
        const string BaseColorSuffix = @"(base[_ ]?color|basemap|albedo(transparency)?)";

        /// <summary>
        /// Generate colorway materials for the selected GameObject's renderers.
        /// Dialog-free: the result goes to the console.
        /// </summary>
        [MenuItem("Tools/Avatar Pipeline/Materials/Generate Colorways")]
        public static void Menu()
        {
            var go = Selection.activeGameObject;
            if (go == null)
            {
                AvatarPipeline.OutfitPipeline.LogError("Generate Colorways: select the avatar or outfit GameObject first.");
                return;
            }
            try
            {
                int made = GenerateForOutfit(go);
                AssetDatabase.SaveAssets();
                Debug.Log($"{SENTINEL} Generate Colorways: generated {made} colorway material(s) for '{go.name}'. " +
                          "Use Tools/Avatar Pipeline/Materials/Preview Variants to swap.");

                var done = new JsonObj();
                done.Set("entry", "ColorwayGenerator");
                done.Set("selection", go.name);
                done.Set("materials_created", made);
                AvatarPipeline.OutfitPipeline.LogDone(done);
            }
            catch (Exception e)
            {
                AvatarPipeline.OutfitPipeline.LogError(e);
            }
        }

        static Texture GetMainTex(Material m)
        {
            if (m.HasProperty("_MainTex") && m.GetTexture("_MainTex") != null) return m.GetTexture("_MainTex");
            if (m.HasProperty("_BaseMap") && m.GetTexture("_BaseMap") != null) return m.GetTexture("_BaseMap");
            return null;
        }

        static void SetMainTex(Material m, Texture t)
        {
            if (m.HasProperty("_MainTex")) m.SetTexture("_MainTex", t);
            if (m.HasProperty("_BaseMap")) m.SetTexture("_BaseMap", t);
        }

        public static int GenerateForOutfit(GameObject root)
        {
            // Unique materials on the outfit/avatar renderers.
            var mats = new HashSet<Material>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
                foreach (var m in r.sharedMaterials)
                    if (m != null) mats.Add(m);

            // All base-color textures in the project (name, path), minus package/library dirs.
            var baseColorTex = new List<(string name, string path)>();
            var suffixRe = new Regex(BaseColorSuffix + "$", RegexOptions.IgnoreCase);
            foreach (var guid in AssetDatabase.FindAssets("t:Texture2D"))
            {
                var path = AssetDatabase.GUIDToAssetPath(guid);
                if (SkipPrefixes.Any(p => path.StartsWith(p, StringComparison.OrdinalIgnoreCase))) continue;
                var nm = Path.GetFileNameWithoutExtension(path);
                if (suffixRe.IsMatch(nm)) baseColorTex.Add((nm, path));
            }

            int made = 0;
            foreach (var mat in mats)
            {
                if (string.IsNullOrEmpty(mat.name)) continue;
                // Anchor on the material name; allow "!", spaces, _ , - as the
                // family/variant separator; capture the middle as the label.
                var rx = new Regex(
                    "^" + Regex.Escape(mat.name) + @"[!\s_\-]+(?<var>.+?)[_ ]" + BaseColorSuffix + "$",
                    RegexOptions.IgnoreCase);
                var cur = GetMainTex(mat);

                string outDir = null;
                foreach (var (nm, path) in baseColorTex)
                {
                    var m = rx.Match(nm);
                    if (!m.Success) continue;
                    var tex = AssetDatabase.LoadAssetAtPath<Texture2D>(path);
                    if (tex == null || tex == cur) continue;

                    if (outDir == null)
                    {
                        // Put colorways next to the texture they came from.
                        var texDir = Path.GetDirectoryName(path).Replace("\\", "/");
                        outDir = texDir + "/Colorways";
                        if (!AssetDatabase.IsValidFolder(outDir))
                            AssetDatabase.CreateFolder(texDir, "Colorways");
                    }
                    var variant = m.Groups["var"].Value.Trim();
                    var newName = $"{mat.name} ({variant})";
                    var newPath = $"{outDir}/{Sanitize(newName)}.mat";
                    if (AssetDatabase.LoadAssetAtPath<Material>(newPath) != null)
                        AssetDatabase.DeleteAsset(newPath);
                    var dup = new Material(mat) { name = newName };
                    SetMainTex(dup, tex);
                    AssetDatabase.CreateAsset(dup, newPath);
                    made++;
                    Debug.Log($"{SENTINEL}   colorway '{newName}' <- {Path.GetFileName(path)}");
                }
            }
            return made;
        }

        static string Sanitize(string raw)
        {
            foreach (var c in Path.GetInvalidFileNameChars()) raw = raw.Replace(c, '_');
            return raw;
        }
    }
}
