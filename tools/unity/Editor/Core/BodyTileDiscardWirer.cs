// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Hides regions of the avatar body mesh under covering outfits using
    /// Poiyomi's UV Tile Discard feature. Integration modes:
    ///
    ///   1. Hardcode (Mode.HardcodeMaterial): writes _UDIMDiscardRow{r}_{c} = 1
    ///      directly on the body material asset. Always-on; survives play mode
    ///      and avatar build. Use when the outfit is the only one on the avatar
    ///      OR you never expose the underlying body region.
    ///
    ///   2. Toggle-driven (Mode.WireToVRCFuryToggle): adds a VRCFury
    ///      MaterialPropertyAction to the named toggle's state so the tile is
    ///      driven to 1 only while the outfit toggle is ON.
    ///
    ///   3. Both: hardcode + toggle action.
    ///
    /// Tile coordinates depend on each base avatar's UV layout: look up which
    /// tiles cover which body region in the body texture / Poiyomi tile-discard
    /// map. Discard deletes fragments, so only discard a tile the outfit fully
    /// covers, or the uncovered part becomes a hole.
    ///
    /// The UV Tile Discard properties only exist on UNLOCKED Poiyomi materials.
    /// </summary>
    public static class BodyTileDiscardWirer
    {
        const string SENTINEL = "[AVATAR_PIPELINE] tile-discard:";

        public enum Mode { HardcodeMaterial, WireToVRCFuryToggle, Both }

        public class TileDiscardSpec
        {
            public GameObject avatar;                        // avatar root GO
            // Body SMR GameObject name. Empty = args file body_mesh, else the
            // active profile's blender_body_mesh, else "Body".
            public string bodyRendererName;
            public int materialIndex = 0;                    // slot on the body SMR
            public (int row, int col)[] tiles;               // e.g. new[]{(3,2),(2,3)}
            public Mode mode = Mode.HardcodeMaterial;
            public string toggleName;                        // VRCFury toggle.name (when WireToVRCFuryToggle/Both)
        }

        public class Result
        {
            public int hardcodedTiles;
            public int actionsAdded;
            public int actionsSkipped;
            public List<string> warnings = new List<string>();
        }

        public static Result Wire(TileDiscardSpec spec)
        {
            var result = new Result();
            if (spec == null || spec.avatar == null)
            {
                result.warnings.Add("avatar is null");
                Debug.LogError($"{SENTINEL} avatar is null"); return result;
            }
            if (spec.tiles == null || spec.tiles.Length == 0)
            {
                result.warnings.Add("no tiles specified");
                Debug.LogError($"{SENTINEL} no tiles specified"); return result;
            }

            string bodyName = spec.bodyRendererName;
            if (string.IsNullOrEmpty(bodyName))
                bodyName = OutfitPipeline.ConfiguredBodyMesh(OutfitPipeline.TryLoadArgs()) ?? "Body";

            var bodySmr = spec.avatar.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                .FirstOrDefault(s => s.gameObject.name == bodyName);
            if (bodySmr == null)
            {
                result.warnings.Add($"Body SMR '{bodyName}' not found");
                Debug.LogError($"{SENTINEL} Body SMR '{bodyName}' not found");
                return result;
            }

            if (spec.mode == Mode.HardcodeMaterial || spec.mode == Mode.Both)
                HardcodeMaterial(bodySmr, spec.materialIndex, spec.tiles, result);

            if (spec.mode == Mode.WireToVRCFuryToggle || spec.mode == Mode.Both)
                WireToToggle(spec.avatar, bodySmr, spec.materialIndex, spec.toggleName, spec.tiles, result);

            EditorSceneManager.MarkSceneDirty(spec.avatar.scene);
            Debug.Log($"{SENTINEL} finished — hardcoded={result.hardcodedTiles}, actions added={result.actionsAdded}, skipped={result.actionsSkipped}");
            return result;
        }

        static void HardcodeMaterial(SkinnedMeshRenderer bodySmr, int matIndex, (int r, int c)[] tiles, Result result)
        {
            var mats = bodySmr.sharedMaterials;
            if (matIndex < 0 || matIndex >= mats.Length)
            {
                result.warnings.Add($"materialIndex {matIndex} out of range (mats={mats.Length})");
                return;
            }
            var mat = mats[matIndex];
            if (mat == null) { result.warnings.Add("body material is null"); return; }

            // A locked material bakes its values; SetFloat on it is a silent no-op.
            if (MaterialBinder.IsLockedPoiyomi(mat))
            {
                result.warnings.Add($"material '{mat.name}' is locked; unlock it first");
                Debug.LogWarning(
                    $"{SENTINEL} WARN material '{mat.name}' is locked by Poiyomi/Thry; skipped the hardcoded tiles. " +
                    "Unlock it first (skill: unlock-mats) and re-run.");
                return;
            }

            foreach (var (r, c) in tiles)
            {
                string prop = $"_UDIMDiscardRow{r}_{c}";
                if (!mat.HasProperty(prop))
                {
                    result.warnings.Add($"material '{mat.name}' has no property {prop} (not a Poiyomi material?)");
                    Debug.LogWarning($"{SENTINEL} {mat.name} has no {prop} — not a Poiyomi material with UV Tile Discard?");
                    continue;
                }
                mat.SetFloat(prop, 1f);
                Debug.Log($"{SENTINEL} hardcoded {mat.name}.{prop} = 1");
                result.hardcodedTiles++;
            }
            EditorUtility.SetDirty(mat);
            AssetDatabase.SaveAssets();
        }

        static void WireToToggle(
            GameObject avatar, SkinnedMeshRenderer bodySmr, int matIndex,
            string toggleName, (int r, int c)[] tiles, Result result)
        {
            if (string.IsNullOrEmpty(toggleName))
            {
                result.warnings.Add("toggleName required for WireToVRCFuryToggle mode");
                return;
            }

            var TVRCFury = VrcReflection.FindType("VF.Model.VRCFury");
            var TToggle = VrcReflection.FindType("VF.Model.Feature.Toggle");
            var TState = VrcReflection.FindType("VF.Model.State");
            var TAction = VrcReflection.FindType("VF.Model.StateAction.MaterialPropertyAction");
            if (TVRCFury == null || TToggle == null || TState == null || TAction == null)
            {
                result.warnings.Add("VRCFury types not resolvable");
                Debug.LogError($"{SENTINEL} VRCFury types not all resolvable");
                return;
            }

            var contentField = TVRCFury.GetField("content", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            var nameField = TToggle.GetField("name", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            var stateField = TToggle.GetField("state", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            var actionsField = TState.GetField("actions", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);

            // Locate the toggle by name across all VRCFury components on the avatar
            Component toggleComp = null;
            object toggleFeature = null;
            foreach (var comp in avatar.GetComponentsInChildren(TVRCFury, true))
            {
                var feat = contentField.GetValue(comp);
                if (feat == null || !TToggle.IsInstanceOfType(feat)) continue;
                var n = (string)nameField.GetValue(feat);
                if (n == toggleName) { toggleComp = comp; toggleFeature = feat; break; }
            }
            if (toggleFeature == null)
            {
                result.warnings.Add($"toggle '{toggleName}' not found");
                Debug.LogError($"{SENTINEL} toggle '{toggleName}' not found");
                return;
            }
            if (PrefabUtility.IsPartOfPrefabInstance(toggleComp))
                Debug.LogWarning(
                    $"{SENTINEL} WARN toggle '{toggleName}' lives inside a prefab instance; VRCFury builds read the " +
                    "prefab's SerializeReference content, not scene overrides. Unpack the prefab if the tiles don't hide in a build.");

            var state = stateField.GetValue(toggleFeature);
            if (state == null)
            {
                state = Activator.CreateInstance(TState);
                stateField.SetValue(toggleFeature, state);
            }
            var actionsList = actionsField.GetValue(state) as System.Collections.IList;
            if (actionsList == null)
            {
                actionsList = (System.Collections.IList)Activator.CreateInstance(actionsField.FieldType);
                actionsField.SetValue(state, actionsList);
            }

            // Track existing properties so re-runs are idempotent
            var existing = new HashSet<string>();
            foreach (var act in actionsList)
            {
                if (act == null || act.GetType() != TAction) continue;
                var pn = GetField(act, "propertyName") ?? GetField(act, "property");
                if (pn is string s) existing.Add(s);
            }

            foreach (var (r, c) in tiles)
            {
                string prop = $"_UDIMDiscardRow{r}_{c}";
                if (existing.Contains(prop))
                {
                    Debug.Log($"{SENTINEL}   {prop} already wired, skipping");
                    result.actionsSkipped++;
                    continue;
                }
                // One NEW action per tile. Actions are [SerializeReference]:
                // never reuse or duplicate an existing action object, or the
                // copies share one managed object and edits corrupt both.
                var act = Activator.CreateInstance(TAction);
                // renderer2 (a GameObject) is the field the builder reads; the
                // [Obsolete] renderer field would store the SMR and leave
                // renderer2 null, so the toggle would animate nothing.
                bool setR = VrcReflection.AssignRendererTarget(act, bodySmr, out var rendererField);
                bool setP = TrySetField(act, "propertyName", prop) || TrySetField(act, "property", prop);
                bool setV = TrySetField(act, "value", 1.0f) || TrySetField(act, "amount", 1.0f);
                TrySetField(act, "materialIndex", matIndex);
                if (!setR || !setP || !setV)
                {
                    result.warnings.Add($"failed to populate action {prop} (r={setR},p={setP},v={setV})");
                    continue;
                }
                actionsList.Add(act);
                Debug.Log($"{SENTINEL}   added action {prop} -> 1 on {bodySmr.gameObject.name} (via {rendererField})");
                result.actionsAdded++;
            }

            var markDirty = TVRCFury.GetMethod("MarkDirty", BindingFlags.Public | BindingFlags.Static);
            markDirty?.Invoke(null, new object[] { toggleComp });
            EditorUtility.SetDirty(toggleComp);
        }

        static bool TrySetField(object o, string name, object value)
        {
            var f = o.GetType().GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (f == null) return false;
            try
            {
                if (value is float fv && f.FieldType != typeof(float) && f.FieldType == typeof(double))
                    value = (double)fv;
                f.SetValue(o, value);
                return true;
            } catch { return false; }
        }

        static object GetField(object o, string name)
        {
            var f = o.GetType().GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            return f == null ? null : f.GetValue(o);
        }
    }
}
