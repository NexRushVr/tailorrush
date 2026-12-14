// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Type lookups by full name. The VRChat SDK and VRCFury are never referenced at
    /// compile time, so these scripts keep compiling when a package is missing or an
    /// SDK update moves an assembly.
    /// </summary>
    internal static class VariantsTypes
    {
        public const string Descriptor = "VRC.SDK3.Avatars.Components.VRCAvatarDescriptor";
        public const string PipelineManager = "VRC.Core.PipelineManager";
        public const string VrcFury = "VF.Model.VRCFury";

        static readonly Dictionary<string, Type> cache = new Dictionary<string, Type>();

        public static Type Find(string fullName)
        {
            if (string.IsNullOrEmpty(fullName)) return null;
            Type t;
            if (cache.TryGetValue(fullName, out t) && t != null) return t;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                try
                {
                    t = asm.GetType(fullName, false);
                }
                catch
                {
                    t = null;
                }
                if (t != null)
                {
                    cache[fullName] = t;
                    return t;
                }
            }
            return null;
        }
    }

    /// <summary>Avatar roots in a scene and their blueprint ids.</summary>
    internal static class SceneAvatars
    {
        public const string TestCopyPrefix = "VRCF Test Copy";

        /// <summary>Every GameObject carrying a VRCAvatarDescriptor, inactive included, in hierarchy order.</summary>
        public static List<GameObject> AllRoots(Scene scene)
        {
            var result = new List<GameObject>();
            var type = VariantsTypes.Find(VariantsTypes.Descriptor);
            if (type == null || !scene.IsValid() || !scene.isLoaded) return result;
            foreach (var go in scene.GetRootGameObjects())
            {
                foreach (var c in go.GetComponentsInChildren(type, true))
                {
                    if (c != null && !result.Contains(c.gameObject)) result.Add(c.gameObject);
                }
            }
            return result;
        }

        public static List<GameObject> Named(Scene scene, string name)
        {
            var result = new List<GameObject>();
            foreach (var go in AllRoots(scene))
                if (go.name == name) result.Add(go);
            return result;
        }

        /// <summary>The single avatar root with this name, or null plus a reason.</summary>
        public static GameObject FindUnique(Scene scene, string name, out string error)
        {
            error = null;
            if (VariantsTypes.Find(VariantsTypes.Descriptor) == null)
            {
                error = "VRCAvatarDescriptor type not found (is the VRChat Avatars SDK installed?)";
                return null;
            }
            var found = Named(scene, name);
            if (found.Count == 1) return found[0];
            error = found.Count == 0
                ? "no avatar root named '" + name + "' in the open scene"
                : found.Count + " avatar roots are named '" + name + "'; delete or rename the extras";
            return null;
        }

        /// <summary>The nearest ancestor (or self) with a VRCAvatarDescriptor.</summary>
        public static GameObject OwningRoot(Transform t)
        {
            var type = VariantsTypes.Find(VariantsTypes.Descriptor);
            if (type == null) return null;
            for (var cur = t; cur != null; cur = cur.parent)
                if (cur.GetComponent(type) != null) return cur.gameObject;
            return null;
        }

        public static bool HasDescriptor(GameObject go)
        {
            var type = VariantsTypes.Find(VariantsTypes.Descriptor);
            return type != null && go != null && go.GetComponent(type) != null;
        }

        public static Component Descriptor(GameObject go)
        {
            var type = VariantsTypes.Find(VariantsTypes.Descriptor);
            return type == null || go == null ? null : go.GetComponent(type);
        }

        public static Component PipelineManagerOf(GameObject go)
        {
            var type = VariantsTypes.Find(VariantsTypes.PipelineManager);
            return type == null || go == null ? null : go.GetComponent(type);
        }

        public static string GetBlueprintId(GameObject go)
        {
            var pm = PipelineManagerOf(go);
            return pm == null ? "" : GetBlueprintId(pm);
        }

        public static string GetBlueprintId(Component pipelineManager)
        {
            if (pipelineManager == null) return "";
            var so = new SerializedObject(pipelineManager);
            var p = so.FindProperty("blueprintId");
            return p == null ? "" : (p.stringValue ?? "").Trim();
        }

        /// <summary>
        /// Writes the id through SerializedObject so it also sticks on prefab instances,
        /// then reads it back from a fresh SerializedObject.
        /// </summary>
        public static bool SetBlueprintId(Component pipelineManager, string id)
        {
            if (pipelineManager == null) return false;
            var so = new SerializedObject(pipelineManager);
            var p = so.FindProperty("blueprintId");
            if (p == null) return false;
            p.stringValue = id ?? "";
            so.ApplyModifiedPropertiesWithoutUndo();
            if (PrefabUtility.IsPartOfPrefabInstance(pipelineManager))
                PrefabUtility.RecordPrefabInstancePropertyModifications(pipelineManager);
            EditorUtility.SetDirty(pipelineManager);
            return GetBlueprintId(pipelineManager) == (id ?? "");
        }

        public static void RecordPrefabChange(UnityEngine.Object obj)
        {
            if (obj == null) return;
            if (PrefabUtility.IsPartOfPrefabInstance(obj)) PrefabUtility.RecordPrefabInstancePropertyModifications(obj);
            EditorUtility.SetDirty(obj);
        }

        public static string PathOf(Transform t)
        {
            if (t == null) return "";
            var sb = new StringBuilder(t.name);
            for (var cur = t.parent; cur != null; cur = cur.parent) sb.Insert(0, cur.name + "/");
            return sb.ToString();
        }

        /// <summary>
        /// Roots an audit should look at: the named ones (each must exist exactly once),
        /// or every avatar root in the scene when no names are given.
        /// </summary>
        public static List<GameObject> ResolveTargets(Scene scene, IList<string> names, string tool, out bool ok)
        {
            ok = true;
            if (names == null || names.Count == 0) return AllRoots(scene);
            var result = new List<GameObject>();
            foreach (var n in names)
            {
                string err;
                var go = FindUnique(scene, n, out err);
                if (go == null)
                {
                    VariantsLog.Error(tool, err);
                    ok = false;
                }
                else if (!result.Contains(go))
                {
                    result.Add(go);
                }
            }
            return result;
        }

        /// <summary>"avtr_..." or "NEW" for log lines.</summary>
        public static string IdLabel(GameObject root)
        {
            string id = GetBlueprintId(root);
            return id == "" ? "NEW" : id;
        }
    }

    /// <summary>Resolves the names, paths and globs used in the Variants JSON files.</summary>
    internal static class HierarchyQuery
    {
        /// <summary>Path of <paramref name="t"/> below <paramref name="root"/> ("" for the root itself).</summary>
        public static string RelativePath(Transform t, Transform root)
        {
            return AnimationUtility.CalculateTransformPath(t, root);
        }

        public static bool IsGlob(string pattern)
        {
            return pattern.IndexOf('*') >= 0 || pattern.IndexOf('?') >= 0;
        }

        /// <summary>
        /// Objects below <paramref name="root"/> (never the root itself) matching:
        ///   "Armature/Hips/Tail"  exact path relative to the root
        ///   "Tail"                every object with exactly this name
        ///   "Tail*", "*/Hips/*"   globs: '*' and '?' stay inside one name, '**' crosses '/'.
        ///                         A glob without '/' matches names, with '/' whole paths.
        /// Inactive objects are included.
        /// </summary>
        public static List<Transform> Resolve(Transform root, string pattern)
        {
            var result = new List<Transform>();
            if (root == null || string.IsNullOrEmpty(pattern)) return result;
            pattern = pattern.Trim().Trim('/');
            if (pattern.Length == 0) return result;

            if (IsGlob(pattern))
            {
                bool pathMode = pattern.IndexOf('/') >= 0;
                var rx = GlobToRegex(pattern);
                foreach (var t in root.GetComponentsInChildren<Transform>(true))
                {
                    if (t == root) continue;
                    var subject = pathMode ? RelativePath(t, root) : t.name;
                    if (rx.IsMatch(subject)) result.Add(t);
                }
                return result;
            }

            if (pattern.IndexOf('/') >= 0)
            {
                var found = root.Find(pattern);
                if (found != null) result.Add(found);
                return result;
            }

            foreach (var t in root.GetComponentsInChildren<Transform>(true))
                if (t != root && t.name == pattern) result.Add(t);
            return result;
        }

        /// <summary>Renderers selected by "*" (all), a path, a name or a glob.</summary>
        public static List<Renderer> ResolveRenderers(Transform root, string pattern)
        {
            var result = new List<Renderer>();
            if (string.IsNullOrEmpty(pattern) || pattern.Trim() == "*")
            {
                result.AddRange(root.GetComponentsInChildren<Renderer>(true));
                return result;
            }
            foreach (var t in Resolve(root, pattern))
            {
                var r = t.GetComponent<Renderer>();
                if (r != null) result.Add(r);
            }
            return result;
        }

        static Regex GlobToRegex(string glob)
        {
            var sb = new StringBuilder("^");
            for (int i = 0; i < glob.Length; i++)
            {
                char c = glob[i];
                if (c == '*')
                {
                    if (i + 1 < glob.Length && glob[i + 1] == '*') { sb.Append(".*"); i++; }
                    else sb.Append("[^/]*");
                }
                else if (c == '?') sb.Append("[^/]");
                else sb.Append(Regex.Escape(c.ToString()));
            }
            sb.Append('$');
            return new Regex(sb.ToString(), RegexOptions.CultureInvariant);
        }
    }

    /// <summary>Humanoid bone lookup that also works on inactive roots.</summary>
    internal static class AvatarBones
    {
        /// <summary>
        /// 1. Animator.GetBoneTransform on an active humanoid,
        /// 2. the avatar asset's human description (works while inactive),
        /// 3. a transform whose name equals the bone name, then one containing it.
        /// </summary>
        public static Transform Find(GameObject root, HumanBodyBones bone)
        {
            if (root == null) return null;
            var animator = root.GetComponent<Animator>();
            if (animator == null) animator = root.GetComponentInChildren<Animator>(true);
            if (animator != null)
            {
                if (animator.isActiveAndEnabled && animator.isHuman)
                {
                    Transform t = null;
                    try { t = animator.GetBoneTransform(bone); } catch { t = null; }
                    if (t != null) return t;
                }
                var avatar = animator.avatar;
                if (avatar != null && avatar.isHuman)
                {
                    string humanName = HumanTrait.BoneName[(int)bone];
                    foreach (var hb in avatar.humanDescription.human)
                    {
                        if (hb.humanName != humanName) continue;
                        var t = FindByName(root.transform, hb.boneName, false);
                        if (t != null) return t;
                    }
                }
            }
            var exact = FindByName(root.transform, bone.ToString(), false);
            return exact != null ? exact : FindByName(root.transform, bone.ToString(), true);
        }

        static Transform FindByName(Transform root, string name, bool contains)
        {
            foreach (var t in root.GetComponentsInChildren<Transform>(true))
            {
                if (contains ? t.name.IndexOf(name, StringComparison.OrdinalIgnoreCase) >= 0
                             : string.Equals(t.name, name, StringComparison.OrdinalIgnoreCase))
                    return t;
            }
            return null;
        }
    }

    /// <summary>VRCFury components read through SerializedObject (their model types are internal).</summary>
    internal static class VrcFuryToggles
    {
        public static bool IsVrcFury(Component c)
        {
            return c != null && c.GetType().FullName == VariantsTypes.VrcFury;
        }

        /// <summary>The "content" property when it holds a Toggle feature, else null.</summary>
        public static SerializedProperty ToggleContent(SerializedObject so)
        {
            var content = so.FindProperty("content");
            if (content == null || content.propertyType != SerializedPropertyType.ManagedReference) return null;
            var typeName = content.managedReferenceFullTypename;
            if (string.IsNullOrEmpty(typeName) || !typeName.EndsWith("VF.Model.Feature.Toggle", StringComparison.Ordinal)) return null;
            return content;
        }

        /// <summary>Menu path of a VRCFury Toggle component, or null for other features.</summary>
        public static string MenuPath(Component c)
        {
            if (!IsVrcFury(c)) return null;
            var content = ToggleContent(new SerializedObject(c));
            if (content == null) return null;
            var name = content.FindPropertyRelative("name");
            return name == null ? null : name.stringValue;
        }

        public static List<Component> All(GameObject root)
        {
            var result = new List<Component>();
            foreach (var c in root.GetComponentsInChildren<Component>(true))
                if (IsVrcFury(c)) result.Add(c);
            return result;
        }

        public static bool VrcFuryInstalled
        {
            get { return VariantsTypes.Find(VariantsTypes.VrcFury) != null; }
        }
    }

    /// <summary>Poiyomi / Thry lock detection.</summary>
    internal static class PoiyomiLock
    {
        public const string UnlockHint =
            "unlock it first (Thry's lock toggle in the material inspector, or the unlock-mats skill) and run again";

        /// <summary>
        /// Locked materials render from a generated shader named "Hidden/Locked/...".
        /// Editor test copies can also leave a locked shader under Assets/_LockedShaderCache
        /// that keeps its display name, so both are checked.
        /// </summary>
        public static bool IsLocked(Material m)
        {
            if (m == null || m.shader == null) return false;
            if (m.shader.name.StartsWith("Hidden/Locked/", StringComparison.Ordinal)) return true;
            var path = AssetDatabase.GetAssetPath(m.shader);
            return !string.IsNullOrEmpty(path) && path.StartsWith("Assets/_LockedShaderCache/", StringComparison.Ordinal);
        }
    }
}
