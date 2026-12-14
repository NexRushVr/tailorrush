// SPDX-License-Identifier: GPL-3.0-or-later
// Minimal in-memory editor surface to run the actual binder without a Unity project.
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEditor;

namespace UnityEngine
{
    public class GameObject
    {
        public string name;
        public Renderer renderer;
        public T[] GetComponentsInChildren<T>(bool includeInactive) =>
            new[] { renderer }.OfType<T>().ToArray();
    }
    public class Renderer { public GameObject gameObject; public Material[] sharedMaterials; }
    public class MeshRenderer : Renderer {}
    public class SkinnedMeshRenderer : Renderer {}
    public class Shader { public string name = "Installed"; public static Shader Find(string s) => null; }
    public class Material
    {
        public string name;
        public Shader shader = new Shader();
        public string GetTag(string s, bool b, string d) => d;
    }
    public static class Debug
    {
        public static List<string> lines = new List<string>();
        public static void Log(string s) { lines.Add(s); }
        public static void LogWarning(string s) { Log(s); }
    }
}

namespace UnityEditor
{
    public static class AssetDatabase
    {
        public static Dictionary<string, Material> assets = new Dictionary<string, Material>();
        public static string[] FindAssets(string filter) => assets.Keys.ToArray();
        public static string GUIDToAssetPath(string id) => id;
        public static T LoadAssetAtPath<T>(string p) where T : class => assets[p] as T;
        public static string GetAssetPath(object m) => assets.FirstOrDefault(p => p.Value == m).Key;
        public static void Refresh() {}
        public static void SaveAssets() {}
    }
    public static class EditorUtility { public static void SetDirty(object o) {} }
    public static class PrefabUtility
    {
        public static bool IsPartOfPrefabInstance(Renderer r) => r is SkinnedMeshRenderer;
        public static void RecordPrefabInstancePropertyModifications(Renderer r) {}
    }
    public class SerializedObject
    {
        Renderer r;
        public SerializedObject(object value) { r = value as Renderer; }
        public SerializedProperty FindProperty(string name) => new SerializedProperty { r = r };
        public void ApplyModifiedPropertiesWithoutUndo() {}
    }
    public class SerializedProperty
    {
        public Renderer r;
        int index;
        public bool isArray => true;
        public int arraySize => r.sharedMaterials.Length;
        public SerializedProperty GetArrayElementAtIndex(int i) => new SerializedProperty { r = r, index = i };
        public object objectReferenceValue
        {
            get => r.sharedMaterials[index];
            set => r.sharedMaterials[index] = (Material)value;
        }
    }
}

namespace AvatarPipeline
{
    public static class OutfitPipeline { public const string SENTINEL_PREFIX = "[AVATAR_PIPELINE]"; }
    public static class PipelineConfig { public static string GetPoiyomiShaderName() => null; }
    class Checks
    {
        static int failures;
        static void Check(string garment, string slot, string expected, string[] paths,
                          string[] companions = null, string folder = "", string token = "", string[] owners = null)
        {
            AssetDatabase.assets.Clear();
            foreach (var path in paths)
                AssetDatabase.assets[path] = new Material { name = System.IO.Path.GetFileNameWithoutExtension(path) };
            foreach (Renderer r in new Renderer[] { new MeshRenderer(), new SkinnedMeshRenderer() })
            {
                Debug.lines.Clear();
                r.gameObject = new GameObject { name = garment, renderer = r };
                var original = new Material { name = slot };
                r.sharedMaterials = new[] { original };
                var missing = MaterialBinder.ImportCompanionsAndBind(r.gameObject, new string[0], token,
                                                                      companions, folder, owners);
                var actual = r.sharedMaterials[0];
                string path = actual == original ? "(unchanged)" : AssetDatabase.GetAssetPath(actual);
                var decisions = Debug.lines.Where(s => s.Contains("MaterialBinder:") && s.Contains("slot[0]")).ToList();
                bool pass = path == (expected ?? "(unchanged)") && missing.Length == (expected == null ? 1 : 0)
                    && (expected != null || (missing[0].Contains(garment) && missing[0].Contains(slot)))
                    && decisions.Count == 1 && decisions[0].Contains(garment) && decisions[0].Contains(slot)
                    && decisions[0].Contains(expected ?? "<none>") && decisions[0].Contains("reason=");
                Console.WriteLine("{0} {1} {2}/{3} -> {4} | {5}", pass ? "PASS" : "FAIL",
                                  r.GetType().Name, garment, slot, path, string.Join(" ", decisions));
                if (!pass) failures++;
            }
        }

        public static int Main()
        {
            const string body = "Assets/Other/Body.mat";
            const string exact = "Assets/Old/Example Trim.mat";
            const string red = "Assets/Vendor/Example Trim Red.mat";
            const string blue = "Assets/Vendor/Example Trim Blue.mat";
            Check("Bodysuit", "Bodysuit", null, new[] { body });
            Check("Bodysuit", "Lining", null, new[] { "Assets/Old/Bodysuit.mat" });
            Check("Bodysuit", "Lining", null, new[] { red }, token: "Red");
            Check("Bodysuit", "Bodysuit", null, new[] { body }, new[] { body });
            const string suit = "Assets/Manual/Bodysuit.mat";
            const string variant = "Assets/Other/Bodysuit Red.mat";
            Check("Bodysuit", "Bodysuit", suit, new[] { suit, body }, new[] { body }, "Assets/Manual");
            Check("Bodysuit", "Bodysuit", suit, new[] { suit, variant }, new[] { variant }, "Assets/Manual");
            Check("Other", "Body", null, new[] { suit }, new[] { suit });
            const string top = "Assets/Z/Trim.mat";
            const string bottom = "Assets/A/Trim.mat";
            var pair = new[] { top, bottom };
            var owners = new[] { "Top|Bodysuit", "Bottom|Jeans" };
            Check("Bodysuit", "Trim", top, pair, pair, owners: owners);
            Check("Jeans", "Trim", bottom, pair, pair, owners: owners);
            Check("Bodysuit", "Trim Lining", top, pair, pair, owners: owners);
            foreach (var name in new[] { "Body", "Skin", "Default", "Material", "BLACK", "Material.001",
                                          "Default-Material", "New Material", "Skin 2", "White" })
                Check("Jeans", name, null, new[] { "Assets/Old/" + name + ".mat" });
            Check("Jeans", "Example Trim", exact, new[] { exact });
            Check("Jeans", "Example Trim", null, new[] { exact, "Assets/Else/Example Trim.mat" });
            Check("Jeans", "Example Trim", red, new[] { exact, blue, red }, new[] { red, blue }, token: "red");
            Check("Jeans", "Example Trim", blue, new[] { exact, blue, red }, new[] { blue }, token: "red");
            Check("Jeans", "Example Trim", red, new[] { exact, red }, folder: "Assets/Vendor");
            Check("Jeans", "Example Trim", null, new[] { red }, folder: "Assets/Vend");
            Check("Jeans", "Body", body, new[] { "Assets/Old/Body.mat", body }, new[] { body });
            Check("Jeans", "Example Trim", null, new[] { "Assets/Example Trim.fbx" });
            return failures;
        }
    }
}
