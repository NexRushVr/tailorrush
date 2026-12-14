// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    public static class OutfitImporter
    {
        /// <summary>
        /// Project-relative asset path the outfit FBX is imported to:
        /// &lt;unity_outfit_import_dir&gt;/&lt;avatar_name or outfit_name&gt;.fbx.
        /// </summary>
        public static string AssetPathFor(OutfitArgs args)
        {
            var dir = args.ImportDirOrDefault;
            if (!dir.StartsWith("Assets/", StringComparison.Ordinal) && dir != "Assets")
                throw new Exception($"unity_outfit_import_dir must be a project folder under Assets/ (got '{dir}')");
            var baseName = string.IsNullOrEmpty(args.avatar_name) ? args.outfit_name : args.avatar_name;
            return $"{dir}/{baseName}.fbx";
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
