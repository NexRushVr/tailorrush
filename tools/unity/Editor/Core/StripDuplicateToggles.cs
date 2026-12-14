// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Removes duplicate VRCFury toggle holders ("VRCFury_Toggle_*") that older
    /// pipeline runs (before BuildVRCFuryToggleHolder gained its replace-by-name
    /// guard) left stacked on an avatar — the cause of "two sets of toggles,
    /// multiple menus deep". Keeps one holder per distinct name PER AVATAR ROOT
    /// (a derived root such as "MyAvatar [Quest]" legitimately carries its own
    /// copy of every holder); drops the rest.
    /// Non-destructive to geometry/materials — only touches toggle-holder GOs.
    /// </summary>
    public static class StripDuplicateToggles
    {
        const string SENTINEL = "[AVATAR_PIPELINE]";
        const string PREFIX = "VRCFury_Toggle_";

        [MenuItem("Tools/Avatar Pipeline/Cleanup/Dedupe Toggles")]
        public static void Menu()
        {
            try
            {
                int removed = DedupeLoadedScenes();
                EditorSceneManager.MarkAllScenesDirty();
                EditorSceneManager.SaveOpenScenes();
                Debug.Log($"{SENTINEL} Dedupe Toggles: removed {removed} duplicate holder(s)");

                var done = new JsonObj();
                done.Set("entry", "StripDuplicateToggles");
                done.Set("removed", removed);
                OutfitPipeline.LogDone(done);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError(e);
            }
        }

        public static int DedupeLoadedScenes()
        {
            // Include inactive so toggled-off holders are seen too.
            var holders = Resources.FindObjectsOfTypeAll<Transform>()
                .Where(t => t != null && t.gameObject != null
                            && t.gameObject.name.StartsWith(PREFIX)
                            && t.gameObject.scene.IsValid()           // scene objects only (not prefab assets)
                            && !EditorUtility.IsPersistent(t.gameObject))
                .Select(t => t.gameObject)
                .ToList();

            int removed = 0;
            // Group by owning avatar root (or the scene root for strays) + name.
            foreach (var grp in holders.GroupBy(go => (OwnerOf(go), go.name)))
            {
                var items = grp.ToList();
                // Keep the first; destroy the rest.
                for (int i = 1; i < items.Count; i++)
                {
                    UnityEngine.Object.DestroyImmediate(items[i]);
                    removed++;
                }
                if (items.Count > 1)
                    Debug.Log($"{SENTINEL}   '{grp.Key.Item2}' under '{grp.Key.Item1.name}': kept 1, removed {items.Count - 1}");
            }
            return removed;
        }

        static GameObject OwnerOf(GameObject holder)
        {
            var owner = AvatarRoots.OwningRoot(holder.transform);
            return owner != null ? owner : holder.transform.root.gameObject;
        }
    }
}
