// SPDX-License-Identifier: GPL-3.0-or-later
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Clears, restores and reads the VRChat blueprint ID on an avatar's
    /// PipelineManager. The SDK uploads to whatever blueprintId the avatar
    /// carries, so a cloned project would overwrite the source avatar's upload:
    /// the pipeline clears the ID on every run and restores the ledger's ID
    /// (preserve_blueprint_id) when the upload should update an existing
    /// avatar. IDs are never copied between avatar roots.
    ///
    /// Choose Private in the SDK Builder when publishing the avatar.
    /// </summary>
    public static class BlueprintReset
    {
        /// <summary>Clear the VRChat blueprint ID so this avatar uploads as a NEW avatar.
        ///
        /// Important: avatars are usually prefab INSTANCES. A raw reflection
        /// `f.SetValue(pm, "")` sets the runtime value but doesn't register a
        /// prefab override modification, so Unity reapplies the prefab's
        /// original value on save. Use SerializedObject to clear properly —
        /// that's the canonical Editor-API that records overrides.
        /// </summary>
        public static void Clear(GameObject avatar)
        {
            var pmType = VrcReflection.FindType("VRC.Core.PipelineManager");
            if (pmType == null)
            {
                Debug.LogError($"{OutfitPipeline.SENTINEL_PREFIX} PipelineManager type not found");
                return;
            }

            // Walk avatar + ALL descendants — sometimes the PipelineManager is on
            // a child (rare but happens with vendor-built avatars). Clear them all.
            var pms = avatar.GetComponentsInChildren(pmType, includeInactive: true);
            if (pms.Length == 0)
            {
                var added = avatar.AddComponent(pmType);
                pms = new[] { added };
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} added PipelineManager to avatar (none existed)");
            }

            foreach (var pm in pms)
            {
                var so = new SerializedObject(pm);
                bool changed = false;
                foreach (var prop in new[] { "blueprintId", "contentId" })
                {
                    var sp = so.FindProperty(prop);
                    if (sp != null && sp.propertyType == SerializedPropertyType.String && sp.stringValue != "")
                    {
                        sp.stringValue = "";
                        changed = true;
                    }
                }
                if (changed)
                {
                    so.ApplyModifiedPropertiesWithoutUndo();
                    // Belt + suspenders: ensure the prefab override is recorded
                    if (PrefabUtility.IsPartOfPrefabInstance(pm))
                        PrefabUtility.RecordPrefabInstancePropertyModifications(pm);
                    EditorUtility.SetDirty(pm);
                    Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} cleared blueprintId on {pm.gameObject.name} (was a {(PrefabUtility.IsPartOfPrefabInstance(pm) ? "prefab instance" : "regular component")})");
                }
                else
                {
                    Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} blueprintId on {pm.gameObject.name} already empty");
                }
            }
        }

        /// <summary>Set blueprintId to a specific value so the avatar uploads as an
        /// UPDATE to that existing avatar (vs. creating a new one). Same SerializedObject
        /// pattern as Clear() so the prefab override actually persists.</summary>
        public static void SetBlueprintId(GameObject avatar, string blueprintId)
        {
            var pmType = VrcReflection.FindType("VRC.Core.PipelineManager");
            if (pmType == null) return;
            var pms = avatar.GetComponentsInChildren(pmType, includeInactive: true);
            foreach (var pm in pms)
            {
                var so = new SerializedObject(pm);
                var sp = so.FindProperty("blueprintId");
                if (sp != null && sp.propertyType == SerializedPropertyType.String)
                {
                    sp.stringValue = blueprintId;
                    so.ApplyModifiedPropertiesWithoutUndo();
                    if (PrefabUtility.IsPartOfPrefabInstance(pm))
                        PrefabUtility.RecordPrefabInstancePropertyModifications(pm);
                    EditorUtility.SetDirty(pm);
                    Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} restored blueprintId={blueprintId} on {pm.gameObject.name}");
                }
            }
        }

        /// <summary>
        /// blueprintId of the PipelineManager on the avatar root itself (the one
        /// the SDK uploads with), or "" when there is none.
        /// </summary>
        public static string GetBlueprintId(GameObject avatar)
        {
            if (avatar == null) return "";
            var pmType = VrcReflection.FindType("VRC.Core.PipelineManager");
            if (pmType == null) return "";
            var pm = avatar.GetComponent(pmType);
            if (pm == null) return "";
            var property = new SerializedObject(pm).FindProperty("blueprintId");
            return property == null ? "" : (property.stringValue ?? "").Trim();
        }
    }
}
