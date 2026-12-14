// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Surgically removes built-in interaction features (contact-driven
    /// effects a base avatar ships, e.g. a "headpat" or "boop" reaction) from a
    /// VRChat avatar. Which features go is configured, never hardcoded:
    /// normalized name prefixes from the args file (strip_contact_prefixes),
    /// else config unity.strip_contact_prefixes. With no prefixes configured
    /// the tool logs that and does nothing.
    ///
    /// Removes, in order:
    ///   1. Scene/prefab GameObjects whose name matches a prefix (and their
    ///      particle/child objects) — typically under a "Contacts" parent.
    ///      Similar features (headpat, boop, poke) survive unless their own
    ///      prefix is listed.
    ///   2. FX AnimatorController layers whose name (or trailing path segment)
    ///      matches, plus any AnimatorController parameters that become fully
    ///      orphaned.
    ///   3. VRCExpressionsMenu controls (recursively) that match, or whose
    ///      subMenu asset name matches.
    ///   4. VRCExpressionParameters entries clearly belonging to the features
    ///      (only when no surviving menu control or FX layer references them).
    ///
    /// These edits change the shared FX controller, menu and parameter assets
    /// IN PLACE (not copies), so every avatar using those assets is affected.
    /// Commit (or back up) the project first.
    ///
    /// VRChat SDK types are accessed via reflection (no hard VRC.* using),
    /// mirroring OutfitWirer.cs / PhysBoneRecovery.cs conventions.
    /// UnityEditor.Animations.AnimatorController is a Unity editor type and is
    /// referenced directly.
    /// </summary>
    public static class StripInteractionContacts
    {
        const string PREFIX = "[AVATAR_PIPELINE] strip-contacts:";

        // A name "matches" only if, after lowercasing and stripping spaces /
        // underscores / dashes, it STARTS WITH one of these tokens. This keeps
        // the match surgical: unrelated contacts never match. Set per run.
        static string[] _matchPrefixes = Array.Empty<string>();

        public class StripResult
        {
            public bool configured;
            public int gameObjects, fxLayers, fxParams, menuControls, expressionParams;
            public int Total => gameObjects + fxLayers + fxParams + menuControls + expressionParams;
        }

        [MenuItem("Tools/Avatar Pipeline/Cleanup/Strip Interaction Contacts")]
        public static void StripMenu()
        {
            try
            {
                var avatar = AvatarRoots.Require(null, allowSelection: true);
                var r = Run(avatar);

                var done = new JsonObj();
                done.Set("entry", "StripInteractionContacts");
                done.Set("avatar", avatar.name);
                done.Set("configured", r.configured);
                done.Set("game_objects", r.gameObjects);
                done.Set("fx_layers", r.fxLayers);
                done.Set("fx_params", r.fxParams);
                done.Set("menu_controls", r.menuControls);
                done.Set("expression_params", r.expressionParams);
                OutfitPipeline.LogDone(done);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError($"strip interaction contacts: {e.Message}");
            }
        }

        /// <summary>
        /// Non-interactive entry point. <paramref name="avatar"/> null = the only
        /// avatar in the active scene. <paramref name="prefixes"/> null = args file
        /// strip_contact_prefixes, else config unity.strip_contact_prefixes.
        /// Idempotent: running again after a successful strip is a no-op (logs
        /// zero removals). Returns what was removed.
        /// </summary>
        public static StripResult Run(GameObject avatar = null, IList<string> prefixes = null)
        {
            try
            {
                if (avatar == null)
                    avatar = AvatarRoots.Require(null, allowSelection: false);

                _matchPrefixes = ResolvePrefixes(prefixes);
                if (_matchPrefixes.Length == 0)
                {
                    Debug.Log(
                        $"{PREFIX} no feature prefixes configured (args strip_contact_prefixes / config " +
                        "unity.strip_contact_prefixes); nothing to strip");
                    return new StripResult { configured = false };
                }

                Debug.Log($"{PREFIX} START avatar='{avatar.name}' prefixes=[{string.Join(", ", _matchPrefixes)}] " +
                          "(edits the shared FX controller, menu and parameter assets in place)");

                int goRemoved = StripGameObjects(avatar);
                int layerRemoved = 0;
                int paramRemovedAC = 0;
                int menuRemoved = 0;
                int exprParamRemoved = 0;

                var descriptor = GetAvatarDescriptor(avatar);
                if (descriptor == null)
                {
                    Debug.LogWarning(
                        $"{PREFIX} no VRCAvatarDescriptor component found on '{avatar.name}' — " +
                        "skipped FX/menu/param stripping (GameObject pass still ran)");
                }
                else
                {
                    // Collect every parameter name referenced by SURVIVING
                    // menu controls + FX layers BEFORE we know which we delete,
                    // so the conservative orphan check has a reference set.
                    var fxControllers = GetFxControllers(descriptor);

                    StripFxLayers(fxControllers, out layerRemoved, out paramRemovedAC);
                    menuRemoved = StripExpressionsMenu(descriptor);
                    exprParamRemoved = StripExpressionParameters(descriptor, fxControllers);
                }

                // Persist scene changes.
                var scene = avatar.scene;
                if (scene.IsValid())
                {
                    EditorSceneManager.MarkSceneDirty(scene);
                    EditorSceneManager.SaveScene(scene);
                }
                AssetDatabase.SaveAssets();
                AssetDatabase.Refresh();

                Debug.Log(
                    $"{PREFIX} summary: GameObjects={goRemoved}, FX-layers={layerRemoved}, " +
                    $"FX-params={paramRemovedAC}, menu-controls={menuRemoved}, " +
                    $"expression-params={exprParamRemoved}");

                return new StripResult
                {
                    configured = true,
                    gameObjects = goRemoved,
                    fxLayers = layerRemoved,
                    fxParams = paramRemovedAC,
                    menuControls = menuRemoved,
                    expressionParams = exprParamRemoved,
                };
            }
            catch (Exception e)
            {
                Debug.LogError($"{PREFIX} failed: {e.Message}\n{e.StackTrace}");
                throw;
            }
        }

        static string[] ResolvePrefixes(IList<string> explicitPrefixes)
        {
            IEnumerable<string> raw = explicitPrefixes;
            if (raw == null)
            {
                var args = OutfitPipeline.TryLoadArgs();
                if (args?.strip_contact_prefixes != null && args.strip_contact_prefixes.Length > 0)
                    raw = args.strip_contact_prefixes;
                else
                    raw = PipelineConfig.GetStripContactPrefixes();
            }
            return raw
                .Select(NormalizeName)
                .Where(p => !string.IsNullOrEmpty(p))
                .Distinct()
                .ToArray();
        }

        // ------------------------------------------------------------------
        // 1. Scene / prefab GameObjects
        // ------------------------------------------------------------------

        static int StripGameObjects(GameObject avatar)
        {
            // Collect matching transforms first (don't mutate while iterating).
            // We only collect the OUTERMOST matching object on any branch:
            // destroying it cascades to its own particle/child objects, and
            // collecting children too would double-count / null-ref.
            var matches = new List<Transform>();
            var all = avatar.GetComponentsInChildren<Transform>(includeInactive: true);
            foreach (var t in all)
            {
                if (t == null || t == avatar.transform) continue;
                if (!MatchesFeatureName(t.name)) continue;
                // Skip if an ancestor already matched (it'll be destroyed and
                // take this one with it).
                bool ancestorMatched = false;
                var p = t.parent;
                while (p != null && p != avatar.transform)
                {
                    if (MatchesFeatureName(p.name)) { ancestorMatched = true; break; }
                    p = p.parent;
                }
                if (!ancestorMatched) matches.Add(t);
            }

            int removed = 0;
            foreach (var t in matches)
            {
                if (t == null) continue; // already destroyed via an earlier cascade
                string path = GetScenePath(t);
                UnityEngine.Object.DestroyImmediate(t.gameObject);
                Debug.Log($"{PREFIX} removed GameObject: {path}");
                removed++;
            }
            if (removed == 0)
                Debug.Log($"{PREFIX} no matching GameObjects found (already clean)");
            return removed;
        }

        // ------------------------------------------------------------------
        // 2. FX AnimatorController layers + orphaned parameters
        // ------------------------------------------------------------------

        static void StripFxLayers(List<AnimatorController> controllers,
            out int layersRemoved, out int paramsRemoved)
        {
            layersRemoved = 0;
            paramsRemoved = 0;

            foreach (var ac in controllers)
            {
                if (ac == null) continue;

                // Remove matching layers from the end (RemoveLayer shifts
                // indices, so iterating descending keeps indices valid).
                var layers = ac.layers;
                for (int i = layers.Length - 1; i >= 0; i--)
                {
                    var layer = layers[i];
                    if (layer == null) continue;
                    if (!MatchesFeatureName(layer.name)) continue;
                    Debug.Log(
                        $"{PREFIX} removed FX layer: '{layer.name}' " +
                        $"(controller '{ac.name}', index {i})");
                    ac.RemoveLayer(i);
                    layersRemoved++;
                }

                // Conservative orphan-parameter cleanup. Only remove a
                // parameter if its name looks feature-specific AND nothing
                // remaining in the controller references it.
                var referenced = CollectReferencedParameterNames(ac);
                var parameters = ac.parameters;
                for (int i = parameters.Length - 1; i >= 0; i--)
                {
                    var p = parameters[i];
                    if (p == null) continue;
                    if (!LooksLikeFeatureParam(p.name)) continue;
                    if (referenced.Contains(p.name))
                    {
                        Debug.Log(
                            $"{PREFIX} keeping AnimatorController param '{p.name}' " +
                            $"(still referenced by a surviving layer in '{ac.name}')");
                        continue;
                    }
                    Debug.Log(
                        $"{PREFIX} removed orphaned AnimatorController param: " +
                        $"'{p.name}' (controller '{ac.name}')");
                    ac.RemoveParameter(i);
                    paramsRemoved++;
                }

                EditorUtility.SetDirty(ac);
            }
        }

        /// <summary>
        /// Every parameter name referenced by any state / transition /
        /// blend-tree / state-behaviour in the controller's CURRENT (post
        /// layer-removal) state. Used so we never delete a parameter a
        /// surviving layer still needs.
        /// </summary>
        static HashSet<string> CollectReferencedParameterNames(AnimatorController ac)
        {
            var set = new HashSet<string>();
            foreach (var layer in ac.layers)
            {
                if (layer == null || layer.stateMachine == null) continue;
                CollectFromStateMachine(layer.stateMachine, set);
            }
            return set;
        }

        static void CollectFromStateMachine(AnimatorStateMachine sm, HashSet<string> set)
        {
            if (sm == null) return;

            foreach (var t in sm.anyStateTransitions) AddTransitionConditions(t, set);
            foreach (var t in sm.entryTransitions) AddTransitionConditions(t, set);

            foreach (var cs in sm.states)
            {
                var st = cs.state;
                if (st == null) continue;

                if (st.timeParameterActive && !string.IsNullOrEmpty(st.timeParameter))
                    set.Add(st.timeParameter);
                if (st.speedParameterActive && !string.IsNullOrEmpty(st.speedParameter))
                    set.Add(st.speedParameter);
                if (st.mirrorParameterActive && !string.IsNullOrEmpty(st.mirrorParameter))
                    set.Add(st.mirrorParameter);
                if (st.cycleOffsetParameterActive && !string.IsNullOrEmpty(st.cycleOffsetParameter))
                    set.Add(st.cycleOffsetParameter);

                foreach (var t in st.transitions) AddTransitionConditions(t, set);
                CollectFromMotion(st.motion, set);
                CollectFromBehaviours(st.behaviours, set);
            }

            foreach (var child in sm.stateMachines)
                CollectFromStateMachine(child.stateMachine, set);
        }

        static void AddTransitionConditions(AnimatorTransitionBase t, HashSet<string> set)
        {
            if (t == null || t.conditions == null) return;
            foreach (var c in t.conditions)
                if (!string.IsNullOrEmpty(c.parameter)) set.Add(c.parameter);
        }

        static void CollectFromMotion(Motion m, HashSet<string> set)
        {
            var bt = m as BlendTree;
            if (bt == null) return;
            if (!string.IsNullOrEmpty(bt.blendParameter)) set.Add(bt.blendParameter);
            if (!string.IsNullOrEmpty(bt.blendParameterY)) set.Add(bt.blendParameterY);
            foreach (var child in bt.children)
            {
                if (!string.IsNullOrEmpty(child.directBlendParameter))
                    set.Add(child.directBlendParameter);
                CollectFromMotion(child.motion, set);
            }
        }

        static void CollectFromBehaviours(StateMachineBehaviour[] behaviours, HashSet<string> set)
        {
            if (behaviours == null) return;
            foreach (var b in behaviours)
            {
                if (b == null) continue;
                // VRC Avatar Parameter Driver (and similar) reference param
                // names via reflection-visible fields. Walk serialized props
                // for any string field literally equal to a known param —
                // but cheap heuristic: collect string field values that look
                // like parameter names so we never orphan-delete one a driver
                // still writes. Conservative.
                var so = new SerializedObject(b);
                var it = so.GetIterator();
                bool enter = true;
                while (it.NextVisible(enter))
                {
                    enter = false;
                    if (it.propertyType == SerializedPropertyType.String &&
                        !string.IsNullOrEmpty(it.stringValue))
                        set.Add(it.stringValue);
                }
            }
        }

        // ------------------------------------------------------------------
        // 3. VRCExpressionsMenu tree (reflection)
        // ------------------------------------------------------------------

        static int StripExpressionsMenu(object descriptor)
        {
            var menu = GetReflectedValue(descriptor, "expressionsMenu") as ScriptableObject;
            if (menu == null)
            {
                Debug.Log($"{PREFIX} no expressionsMenu assigned — nothing to strip");
                return 0;
            }

            int removed = 0;
            var visited = new HashSet<ScriptableObject>();
            StripMenuRecursive(menu, visited, ref removed);
            if (removed == 0)
                Debug.Log($"{PREFIX} no matching menu controls found (already clean)");
            return removed;
        }

        static void StripMenuRecursive(ScriptableObject menu,
            HashSet<ScriptableObject> visited, ref int removed)
        {
            if (menu == null || !visited.Add(menu)) return;

            // controls : List<VRCExpressionsMenu.Control>
            var controlsObj = GetReflectedValue(menu, "controls");
            var controlsList = controlsObj as System.Collections.IList;
            if (controlsList == null) return;

            bool changed = false;
            for (int i = controlsList.Count - 1; i >= 0; i--)
            {
                var control = controlsList[i];
                if (control == null) continue;

                var ctrlName = GetReflectedValue(control, "name") as string;
                var subMenu = GetReflectedValue(control, "subMenu") as ScriptableObject;

                bool nameMatch = MatchesFeatureName(ctrlName);
                bool subMatch = subMenu != null && MatchesFeatureName(subMenu.name);

                if (nameMatch || subMatch)
                {
                    string why = nameMatch
                        ? $"name='{ctrlName}'"
                        : $"subMenu='{(subMenu != null ? subMenu.name : "?")}'";
                    Debug.Log(
                        $"{PREFIX} removed menu control: {why} (from menu '{menu.name}')");
                    if (subMenu != null)
                        Debug.Log(
                            $"{PREFIX}   note: submenu asset now orphaned (not deleted): " +
                            $"'{AssetDatabase.GetAssetPath(subMenu)}'");
                    controlsList.RemoveAt(i);
                    removed++;
                    changed = true;
                    continue;
                }

                // Not a match — recurse into its submenu so nested matching
                // controls deeper in the tree are still caught.
                if (subMenu != null)
                    StripMenuRecursive(subMenu, visited, ref removed);
            }

            if (changed)
            {
                EditorUtility.SetDirty(menu);
                AssetDatabase.SaveAssets();
            }
        }

        // ------------------------------------------------------------------
        // 4. VRCExpressionParameters (reflection)
        // ------------------------------------------------------------------

        static int StripExpressionParameters(object descriptor, List<AnimatorController> fxControllers)
        {
            var exprParams = GetReflectedValue(descriptor, "expressionParameters") as ScriptableObject;
            if (exprParams == null)
            {
                Debug.Log($"{PREFIX} no expressionParameters assigned — nothing to strip");
                return 0;
            }

            // parameters : VRCExpressionParameters.Parameter[]
            var arrField = exprParams.GetType().GetField("parameters",
                BindingFlags.Public | BindingFlags.Instance);
            if (arrField == null)
            {
                Debug.LogWarning($"{PREFIX} VRCExpressionParameters.parameters field not found");
                return 0;
            }

            var arr = arrField.GetValue(exprParams) as Array;
            if (arr == null || arr.Length == 0) return 0;

            // Reference set: any param name still referenced by a surviving FX
            // layer (controllers were already pruned in StripFxLayers).
            var referenced = new HashSet<string>();
            foreach (var ac in fxControllers)
                if (ac != null)
                    foreach (var n in CollectReferencedParameterNames(ac))
                        referenced.Add(n);
            // Also: any param name still referenced by a surviving menu control.
            var menu = GetReflectedValue(descriptor, "expressionsMenu") as ScriptableObject;
            if (menu != null)
                CollectMenuParameterNames(menu, new HashSet<ScriptableObject>(), referenced);

            var kept = new List<object>();
            int removed = 0;
            for (int i = 0; i < arr.Length; i++)
            {
                var p = arr.GetValue(i);
                if (p == null) { continue; }
                var pName = GetReflectedValue(p, "name") as string;

                if (LooksLikeFeatureParam(pName) && !referenced.Contains(pName))
                {
                    Debug.Log($"{PREFIX} removed expression parameter: '{pName}'");
                    removed++;
                    continue;
                }
                if (LooksLikeFeatureParam(pName))
                    Debug.Log(
                        $"{PREFIX} keeping expression parameter '{pName}' " +
                        "(still referenced by a surviving FX layer or menu control)");
                kept.Add(p);
            }

            if (removed > 0)
            {
                var elemType = arr.GetType().GetElementType();
                var newArr = Array.CreateInstance(elemType, kept.Count);
                for (int i = 0; i < kept.Count; i++) newArr.SetValue(kept[i], i);
                arrField.SetValue(exprParams, newArr);
                EditorUtility.SetDirty(exprParams);
                AssetDatabase.SaveAssets();
            }
            else
            {
                Debug.Log($"{PREFIX} no matching expression parameters removed");
            }
            return removed;
        }

        /// <summary>
        /// Collect the parameter names driven by every control in a menu tree
        /// (control.parameter.name and control.subParameters[].name). Used to
        /// avoid deleting an expression parameter a surviving control needs.
        /// </summary>
        static void CollectMenuParameterNames(ScriptableObject menu,
            HashSet<ScriptableObject> visited, HashSet<string> sink)
        {
            if (menu == null || !visited.Add(menu)) return;
            var controls = GetReflectedValue(menu, "controls") as System.Collections.IList;
            if (controls == null) return;
            foreach (var control in controls)
            {
                if (control == null) continue;

                var prm = GetReflectedValue(control, "parameter");
                var prmName = prm != null ? GetReflectedValue(prm, "name") as string : null;
                if (!string.IsNullOrEmpty(prmName)) sink.Add(prmName);

                var subPrms = GetReflectedValue(control, "subParameters") as System.Collections.IEnumerable;
                if (subPrms != null)
                    foreach (var sp in subPrms)
                    {
                        if (sp == null) continue;
                        var spName = GetReflectedValue(sp, "name") as string;
                        if (!string.IsNullOrEmpty(spName)) sink.Add(spName);
                    }

                var sub = GetReflectedValue(control, "subMenu") as ScriptableObject;
                if (sub != null) CollectMenuParameterNames(sub, visited, sink);
            }
        }

        // ------------------------------------------------------------------
        // Matching helpers
        // ------------------------------------------------------------------

        /// <summary>
        /// True when the normalized name STARTS WITH a configured prefix.
        /// Surgical: "Contacts" or an unlisted "Headpat" never match. Handles
        /// both GameObject names ("Example Headpat", "Example Headpat R Particles")
        /// and slash-pathed layer/menu names ("Settings/Contacts/Example Headpat",
        /// "Contacts - Example Headpat") by also testing the trailing path segment.
        /// </summary>
        static bool MatchesFeatureName(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return false;

            if (StartsWithFeature(raw)) return true;

            // Layer / menu names are often pathy: "Settings/Contacts/Example Headpat"
            // or "Contacts - Example Headpat". Test the segment after the last '/',
            // and the part after a " - " separator.
            int slash = raw.LastIndexOf('/');
            if (slash >= 0 && slash + 1 < raw.Length && StartsWithFeature(raw.Substring(slash + 1)))
                return true;

            int dash = raw.LastIndexOf(" - ", StringComparison.Ordinal);
            if (dash >= 0 && dash + 3 < raw.Length && StartsWithFeature(raw.Substring(dash + 3)))
                return true;

            return false;
        }

        static bool StartsWithFeature(string s)
        {
            var n = NormalizeName(s);
            foreach (var pre in _matchPrefixes)
                if (n.StartsWith(pre, StringComparison.Ordinal)) return true;
            return false;
        }

        /// <summary>Lowercase, strip spaces / underscores / dashes.</summary>
        static string NormalizeName(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            var sb = new System.Text.StringBuilder(s.Length);
            foreach (var ch in s)
            {
                if (ch == ' ' || ch == '_' || ch == '-') continue;
                sb.Append(char.ToLowerInvariant(ch));
            }
            return sb.ToString();
        }

        /// <summary>
        /// Conservative param-name test. A parameter "looks like" a feature
        /// param if its normalized form CONTAINS a configured prefix (covers
        /// "ExampleHeadpat", "Example_Headpat", "Contacts/ExampleHeadpat", etc.). It is
        /// only ever actually removed when no surviving
        /// layer/state/transition/menu references it.
        /// </summary>
        static bool LooksLikeFeatureParam(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return false;
            var n = NormalizeName(raw);
            foreach (var pre in _matchPrefixes)
                if (n.Contains(pre)) return true;
            return false;
        }

        // ------------------------------------------------------------------
        // Reflection helpers (mirror OutfitWirer.cs conventions)
        // ------------------------------------------------------------------

        /// <summary>
        /// The avatar's VRCAvatarDescriptor component (as a plain object — its
        /// type lives in the VRC SDK assembly and is reflection-only here).
        /// </summary>
        static object GetAvatarDescriptor(GameObject avatar)
        {
            var descriptorType = VrcReflection.FindType("VRC.SDK3.Avatars.Components.VRCAvatarDescriptor");
            if (descriptorType == null)
            {
                Debug.LogWarning($"{PREFIX} VRCAvatarDescriptor type not found");
                return null;
            }
            var comp = avatar.GetComponentInChildren(descriptorType, includeInactive: true);
            return comp;
        }

        /// <summary>
        /// Read a public instance field or property by name. Returns null if absent. Field is tried first, then
        /// property — matches how OutfitWirer reads SerializeReference fields.
        /// </summary>
        static object GetReflectedValue(object obj, string memberName)
        {
            if (obj == null) return null;
            var type = obj.GetType();
            const BindingFlags flags =
                BindingFlags.Public | BindingFlags.Instance;

            // Walk up the hierarchy so inherited fields/props resolve too.
            for (var t = type; t != null; t = t.BaseType)
            {
                var f = t.GetField(memberName, flags | BindingFlags.DeclaredOnly);
                if (f != null) return f.GetValue(obj);
                var p = t.GetProperty(memberName, flags | BindingFlags.DeclaredOnly);
                if (p != null && p.CanRead) return p.GetValue(obj);
            }
            return null;
        }

        /// <summary>
        /// FX-layer AnimatorControllers from descriptor.baseAnimationLayers.
        /// Each CustomAnimLayer is a struct with an `isDefault` bool, a `type`
        /// enum (FX == 5 in VRChat SDK3) and an `animatorController` runtime
        /// reference that is, in the editor, an
        /// UnityEditor.Animations.AnimatorController. We include any non-default
        /// layer whose animatorController is an AnimatorController (covers FX
        /// plus any other custom layer that hosts the contact logic).
        /// </summary>
        static List<AnimatorController> GetFxControllers(object descriptor)
        {
            var result = new List<AnimatorController>();
            var seen = new HashSet<AnimatorController>();

            foreach (var fieldName in new[] { "baseAnimationLayers", "specialAnimationLayers" })
            {
                var layers = GetReflectedValue(descriptor, fieldName) as System.Collections.IEnumerable;
                if (layers == null) continue;
                foreach (var layer in layers)
                {
                    if (layer == null) continue;
                    var ac = GetReflectedValue(layer, "animatorController") as AnimatorController;
                    if (ac == null) continue;
                    if (seen.Add(ac))
                    {
                        result.Add(ac);
                        var typeVal = GetReflectedValue(layer, "type");
                        Debug.Log(
                            $"{PREFIX} found controller '{ac.name}' " +
                            $"(layer type={typeVal}) with {ac.layers.Length} layer(s)");
                    }
                }
            }

            if (result.Count == 0)
                Debug.LogWarning(
                    $"{PREFIX} no AnimatorControllers resolved from descriptor " +
                    "baseAnimationLayers/specialAnimationLayers — FX layer strip skipped");
            return result;
        }

        static string GetScenePath(Transform t)
        {
            var stack = new Stack<string>();
            var cur = t;
            while (cur != null) { stack.Push(cur.name); cur = cur.parent; }
            return string.Join("/", stack);
        }
    }
}
