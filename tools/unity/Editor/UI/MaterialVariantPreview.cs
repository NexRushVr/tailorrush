// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline.UI
{
    /// <summary>
    /// Editor-only material variant previewer. Vendors often ship many
    /// material options (colorways) as separate .mat assets — they all land in
    /// the project when the companion unitypackage is imported. This window lets
    /// you swap any outfit material slot between those options in the editor to
    /// compare looks. Only the material you LEAVE assigned ships to VRChat —
    /// unreferenced .mat assets are not uploaded — so previewing every option
    /// costs nothing at upload time.
    /// </summary>
    public class MaterialVariantPreview : EditorWindow
    {
        [MenuItem("Tools/Avatar Pipeline/Materials/Preview Variants")]
        static void Open() => GetWindow<MaterialVariantPreview>("Material Variants");

        GameObject root;
        Vector2 scroll;
        // path-prefixes whose materials are NOT outfit-variant candidates
        static readonly string[] SkipPrefixes = {
            "Packages/", "Library/",
        };
        Material[] allCandidates = Array.Empty<Material>();
        Renderer[] renderers = Array.Empty<Renderer>();
        string bodyMeshName;

        void OnGUI()
        {
            EditorGUILayout.HelpBox(
                "Pick the outfit root (or the avatar). Scan, then swap each slot to compare " +
                "colorways. Only the assigned material uploads to VRChat.", MessageType.Info);
            root = (GameObject)EditorGUILayout.ObjectField("Outfit / Avatar root", root, typeof(GameObject), true);
            if (GUILayout.Button("Scan"))
                Scan();

            if (renderers.Length == 0)
            {
                EditorGUILayout.LabelField("(scan to list outfit material slots)");
                return;
            }

            scroll = EditorGUILayout.BeginScrollView(scroll);
            foreach (var r in renderers)
            {
                if (r == null) continue;
                EditorGUILayout.LabelField(r.gameObject.name, EditorStyles.boldLabel);
                var mats = r.sharedMaterials;
                for (int i = 0; i < mats.Length; i++)
                {
                    var cur = mats[i];
                    // Candidates relevant to this slot: share a >=4-char token with
                    // the current material name or the renderer name.
                    var options = RelevantCandidates(cur, r.gameObject.name).ToList();
                    var names = new List<string> { cur != null ? "= " + cur.name : "(none)" };
                    names.AddRange(options.Select(m => m.name));
                    int sel = EditorGUILayout.Popup($"  slot {i}", 0, names.ToArray());
                    if (sel > 0)
                    {
                        AssignMaterial(r, i, options[sel - 1]);
                        GUIUtility.ExitGUI();
                    }
                }
            }
            EditorGUILayout.EndScrollView();
        }

        void Scan()
        {
            if (root == null) { renderers = Array.Empty<Renderer>(); return; }
            // The profile's body mesh (args file, else active profile) is a base part too.
            bodyMeshName = AvatarPipeline.OutfitPipeline.ConfiguredBodyMesh(AvatarPipeline.OutfitPipeline.TryLoadArgs());
            renderers = root.GetComponentsInChildren<Renderer>(true)
                .Where(r => !IsBasePart(r.gameObject.name))
                .ToArray();
            var found = new List<Material>();
            foreach (var guid in AssetDatabase.FindAssets("t:Material").Take(8000))
            {
                var path = AssetDatabase.GUIDToAssetPath(guid);
                if (SkipPrefixes.Any(p => path.StartsWith(p, StringComparison.OrdinalIgnoreCase))) continue;
                if (path.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase)) continue; // embedded defaults
                var m = AssetDatabase.LoadAssetAtPath<Material>(path);
                if (m != null) found.Add(m);
            }
            allCandidates = found.ToArray();
        }

        /// <summary>
        /// Base avatar parts are not outfit slots: the profile's body mesh, plus
        /// the common body/face/hair names.
        /// </summary>
        bool IsBasePart(string n)
        {
            if (!string.IsNullOrEmpty(bodyMeshName) && n == bodyMeshName) return true;
            n = n.ToLowerInvariant();
            return n == "body" || n.StartsWith("body") || n == "face" || n == "hair";
        }

        static IEnumerable<string> Tokens(string s)
        {
            if (string.IsNullOrEmpty(s)) yield break;
            var spaced = System.Text.RegularExpressions.Regex.Replace(s, @"(?<=[a-z])(?=[A-Z])", " ");
            foreach (var raw in spaced.Split(new[] { ' ', '_', '-', '.', '\'', '/', '(', ')' },
                                             StringSplitOptions.RemoveEmptyEntries))
                if (raw.Length >= 4) yield return raw.ToLowerInvariant();
        }

        IEnumerable<Material> RelevantCandidates(Material cur, string rendName)
        {
            var keys = new HashSet<string>(Tokens(cur != null ? cur.name : "").Concat(Tokens(rendName)));
            if (keys.Count == 0) return allCandidates;
            var hits = allCandidates.Where(m => Tokens(m.name).Any(keys.Contains)).ToList();
            return hits.Count > 0 ? hits : allCandidates;
        }

        static void AssignMaterial(Renderer r, int slot, Material mat)
        {
            // Prefab-instance-safe assignment (records override that survives save).
            var so = new SerializedObject(r);
            var arr = so.FindProperty("m_Materials");
            if (arr != null && slot < arr.arraySize)
            {
                arr.GetArrayElementAtIndex(slot).objectReferenceValue = mat;
                so.ApplyModifiedProperties();
                if (PrefabUtility.IsPartOfPrefabInstance(r))
                    PrefabUtility.RecordPrefabInstancePropertyModifications(r);
                EditorUtility.SetDirty(r);
                Debug.Log($"[AVATAR_PIPELINE] Material Variants: {r.gameObject.name} slot {slot} -> {mat.name}");
            }
        }
    }
}
