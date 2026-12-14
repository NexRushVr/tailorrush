// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.IO;
using UnityEngine;
using UnityEditor.SceneManagement;

namespace UnityEngine
{
    public static class Application { public static bool isBatchMode; }
    public static class Debug { public static void Log(string s) {} }
}
namespace UnityEditor.SceneManagement
{
    public class EditorSceneManager
    {
        public static EditorSceneManager active = new EditorSceneManager();
        public string path;
        public bool IsValid() { return true; }
        public static EditorSceneManager GetActiveScene() { return active; }
    }
}
namespace UnityEditor
{
    public enum ImportAssetOptions { ForceUpdate }
    public enum ModelImporterAnimationType { Generic }
    public class AssetDatabase { public static void ImportAsset(string p, ImportAssetOptions o) {} }
    public class AssetImporter { public static AssetImporter GetAtPath(string p) { return null; } }
    public class ModelImporter : AssetImporter
    {
        public ModelImporterAnimationType animationType;
        public bool importBlendShapes, importVisibility, importCameras, importLights, useFileScale;
        public void SaveAndReimport() {}
    }
}
namespace AvatarPipeline
{
    public class OutfitArgs
    {
        public string outfit_fbx, avatar_name, outfit_name = "Pair", scene_path, ImportDirOrDefault = "Assets";
    }
    public static class OutfitPipeline { public const string SENTINEL_PREFIX = "test"; }
    class Checks
    {
        static int failures;
        static void Check(bool batch, string active, string scene, bool allowed)
        {
            Application.isBatchMode = batch;
            EditorSceneManager.active.path = active;
            var args = new OutfitArgs { scene_path = scene };
            bool accepted;
            try
            {
                accepted = OutfitImporter.AssetPathFor(args) == "Assets/Pair.fbx"
                    && args.scene_path == "Assets/Main.unity";
            }
            catch (IOException) { accepted = false; }
            Console.WriteLine("batch={0} active={1} scene={2} accepted={3}", batch, active, scene, accepted);
            if (accepted != allowed) failures++;
        }

        public static int Main()
        {
            const string saved = "Assets/Main.unity";
            Check(false, saved, "", true);
            Check(false, "", "", false);
            Check(false, "Assets/Missing.unity", "", false);
            Check(false, "Assets/../Outside.unity", "", false);
            Check(true, saved, "", false);
            Check(true, "", saved, true);
            return failures;
        }
    }
}
