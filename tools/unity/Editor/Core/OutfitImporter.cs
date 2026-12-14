// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    public static class OutfitImporter
    {
        // FileAttributes exposes reparse points, but hard links need the Windows link count.
        [StructLayout(LayoutKind.Sequential)]
        struct FileInfoByHandle
        {
            public uint Attributes;
            public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Written;
            public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfoByHandle info);

        static void CheckAsset(string relative)
        {
            if (string.IsNullOrEmpty(relative) || !relative.StartsWith("Assets/", StringComparison.Ordinal))
                throw new IOException("Expected a project path under Assets/.");
            var path = Directory.GetCurrentDirectory();
            foreach (var part in relative.Split('/'))
            {
                if (part.Length == 0 || part.TrimEnd(' ', '.') != part || part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
                    throw new IOException("Unsafe project asset path: " + relative);
                path = Path.Combine(path, part);
                FileAttributes attributes;
                try { attributes = File.GetAttributes(path); }
                catch (FileNotFoundException) { continue; }
                catch (DirectoryNotFoundException) { continue; }
                if ((attributes & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("Linked project asset path: " + path);
            }
            if (!File.Exists(path)) return;
            using (var file = File.OpenRead(path))
            {
                FileInfoByHandle info;
                if (!GetFileInformationByHandle(file.SafeFileHandle, out info) || info.Links != 1)
                    throw new IOException("Shared or unverifiable project file: " + path);
            }
        }

        /// <summary>
        /// Project-relative asset path the outfit FBX is imported to:
        /// &lt;unity_outfit_import_dir&gt;/&lt;avatar_name or outfit_name&gt;.fbx.
        /// </summary>
        public static string AssetPathFor(OutfitArgs args)
        {
            if (string.IsNullOrEmpty(args.scene_path))
            {
                if (Application.isBatchMode)
                    throw new IOException("Batch wiring requires an explicit scene_path.");
                var active = UnityEditor.SceneManagement.EditorSceneManager.GetActiveScene();
                if (!active.IsValid() || string.IsNullOrEmpty(active.path) || !File.Exists(active.path))
                    throw new IOException("Save the active scene under Assets/ before wiring.");
                args.scene_path = active.path;
            }
            var dir = args.ImportDirOrDefault;
            if (!dir.StartsWith("Assets/", StringComparison.Ordinal) && dir != "Assets")
                throw new Exception($"unity_outfit_import_dir must be a project folder under Assets/ (got '{dir}')");
            var baseName = string.IsNullOrEmpty(args.avatar_name) ? args.outfit_name : args.avatar_name;
            if (string.IsNullOrEmpty(baseName) || baseName.Contains("/") || baseName.Contains("\\")
                || string.IsNullOrEmpty(args.scene_path) || !args.scene_path.EndsWith(".unity", StringComparison.OrdinalIgnoreCase))
                throw new IOException("Invalid prepared scene or FBX name.");
            var scene = args.scene_path.Replace('\\', '/');
            var destination = dir + "/" + baseName + ".fbx";
            CheckAsset(scene);
            CheckAsset(scene + ".meta");
            CheckAsset(destination);
            CheckAsset(destination + ".meta");
            return destination;
        }

        /// <summary>
        /// Copy the Blender-exported FBX into the project and import it.
        /// Returns the project-relative asset path.
        /// </summary>
        public static string Import(OutfitArgs args)
        {
            var sourceFbxAbs = args.outfit_fbx;
            if (string.IsNullOrEmpty(sourceFbxAbs) || !File.Exists(sourceFbxAbs))
                throw new FileNotFoundException($"FBX not found: {sourceFbxAbs}");

            var destRel = AssetPathFor(args);
            Directory.CreateDirectory(Path.GetDirectoryName(destRel));
            var destAbs = Path.Combine(Directory.GetCurrentDirectory(), destRel);

            File.Copy(sourceFbxAbs, destAbs, overwrite: true);
            AssetDatabase.ImportAsset(destRel, ImportAssetOptions.ForceUpdate);

            var importer = AssetImporter.GetAtPath(destRel) as ModelImporter;
            if (importer != null)
            {
                // Generic on purpose: the outfit is re-bound onto the avatar's
                // humanoid armature, not used as its own rig.
                importer.animationType = ModelImporterAnimationType.Generic;
                importer.importBlendShapes = true;
                importer.importVisibility = true;
                importer.importCameras = false;
                importer.importLights = false;
                importer.useFileScale = true;
                importer.SaveAndReimport();
            }

            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} imported FBX -> {destRel}");
            return destRel;
        }
    }
}
