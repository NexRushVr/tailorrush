// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline
{
    /// <summary>
    /// Versioned JSON snapshot of VRCPhysBone / VRCPhysBoneCollider /
    /// VRCContactSender / VRCContactReceiver components on an avatar.
    ///
    /// A portable file artifact that replaces copying components out of a
    /// reference scene (PhysBoneRecovery), stored at
    /// &lt;home&gt;/physbone_snapshots/&lt;profile&gt;/&lt;avatar&gt;.json. The
    /// snapshot captures every SerializedProperty's value using a small
    /// kind-tagged schema; on load we re-resolve Transform / GameObject /
    /// Component references by path under the destination avatar root.
    ///
    /// JSON schema (current version 1):
    ///   {
    ///     "version": 1,
    ///     "avatar_base": "MyAvatar",
    ///     "components": [
    ///       {
    ///         "type": "VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone",
    ///         "path": "Armature/Hips/Tail_Root",
    ///         "fields": [
    ///           { "name": "rootTransform", "kind": "transform", "value": "Armature/Hips/Tail_Root" },
    ///           { "name": "ignoreTransforms", "kind": "transformArray", "value": ["...", "..."] },
    ///           { "name": "colliders", "kind": "componentArray",
    ///             "value": [{ "type": "VRC...VRCPhysBoneCollider", "path": "Armature/.../Hand" }] },
    ///           { "name": "integrationType", "kind": "enum", "value": 1 },
    ///           { "name": "pull", "kind": "float", "value": 0.2 },
    ///           ...
    ///         ]
    ///       }
    ///     ]
    ///   }
    ///
    /// Field kinds: bool, int, float, string, enum, vector2, vector3, vector4,
    /// quaternion, color, animationCurve, transform, gameObject, component,
    /// transformArray, gameObjectArray, componentArray, intArray, floatArray,
    /// stringArray, generic (raw JSON, fallback).
    ///
    /// Known limits of schema v1: the loader skips a GameObject that already
    /// has a component of the same type (so re-runs don't stack copies, but a
    /// second PhysBone on one bone is not restored); component references
    /// resolve with GetComponent(type), which is ambiguous when one GameObject
    /// holds several colliders; paths must match exactly (use PhysBoneRecovery's
    /// bone matching for a skeleton that differs).
    /// </summary>
    public static class PhysBoneSnapshot
    {
        const string SENTINEL = "[AVATAR_PIPELINE] physbone-snapshot:";
        public const int SCHEMA_VERSION = 1;

        // ---------------------------------------------------------------
        // Menu item
        // ---------------------------------------------------------------

        /// <summary>
        /// Snapshot the selected (or only) avatar of the active scene to
        /// &lt;home&gt;/physbone_snapshots/&lt;profile&gt;/&lt;avatar&gt;.json. Profile =
        /// args file profile name, else &lt;home&gt;/active_profile, else "default".
        /// Dialog-free; the result goes to the console.
        /// </summary>
        [MenuItem("Tools/Avatar Pipeline/PhysBones/Snapshot to JSON")]
        public static void SnapshotMenu()
        {
            try
            {
                var scene = EditorSceneManager.GetActiveScene();
                if (!scene.IsValid())
                    throw new Exception("no active scene. Open the base avatar scene first.");
                var avatar = AvatarRoots.Require(scene, null, allowSelection: true);

                string profile = ResolveProfileName(OutfitPipeline.TryLoadArgs());
                string outPath = ResolveSnapshotPath(profile, avatar.name);
                int count = SnapshotToFile(avatar, outPath);

                Debug.Log($"{SENTINEL} wrote {count} component(s) to {outPath}");
                if (!Application.isBatchMode) EditorUtility.RevealInFinder(outPath);

                var done = new JsonObj();
                done.Set("entry", "PhysBoneSnapshot");
                done.Set("avatar", avatar.name);
                done.Set("profile", profile);
                done.Set("path", outPath);
                done.Set("components", count);
                OutfitPipeline.LogDone(done);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError($"PhysBone snapshot failed: {e.Message}");
            }
        }

        // ---------------------------------------------------------------
        // Snapshot (write)
        // ---------------------------------------------------------------

        public static int SnapshotToFile(GameObject avatar, string outPath)
        {
            if (avatar == null) throw new ArgumentNullException(nameof(avatar));
            var typesToCapture = ResolveCaptureTypes();

            var components = new List<JsonObj>();
            foreach (var t in typesToCapture)
            {
                var comps = avatar.GetComponentsInChildren(t, includeInactive: true);
                foreach (var c in comps)
                {
                    if (c == null) continue;
                    var rel = GetRelativePath(((Component)c).transform, avatar.transform);
                    if (rel == null) continue;
                    var entry = new JsonObj();
                    entry.Set("type", t.FullName);
                    entry.Set("path", rel);
                    entry.SetRaw("fields", SerializeFields((Component)c, avatar.transform));
                    components.Add(entry);
                }
            }

            var root = new JsonObj();
            root.Set("version", SCHEMA_VERSION);
            root.Set("avatar_base", avatar.name);
            root.Set("generated_utc", DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture));
            root.SetRaw("components", JsonWriter.Array(components.Select(o => o.ToJson()).ToList()));

            Directory.CreateDirectory(Path.GetDirectoryName(outPath));
            var compact = root.ToJson();
            File.WriteAllText(outPath, JsonPretty.Format(compact), new UTF8Encoding(false));
            return components.Count;
        }

        static string SerializeFields(Component comp, Transform avatarRoot)
        {
            var arr = new List<string>();
            var so = new SerializedObject(comp);
            var iter = so.GetIterator();
            bool enterChildren = true;
            while (iter.NextVisible(enterChildren))
            {
                enterChildren = false;
                // Skip Unity-internal fields
                if (iter.propertyPath == "m_Script") continue;
                if (iter.propertyPath.StartsWith("m_GameObject")) continue;
                if (iter.propertyPath.StartsWith("m_Enabled")) continue;
                if (iter.propertyPath == "m_ObjectHideFlags") continue;
                if (iter.propertyPath == "m_PrefabInstance") continue;
                if (iter.propertyPath == "m_PrefabAsset") continue;
                if (iter.propertyPath == "m_EditorHideFlags") continue;
                if (iter.propertyPath == "m_EditorClassIdentifier") continue;
                if (iter.propertyPath == "m_Name") continue;

                var field = SerializeOneField(iter, avatarRoot);
                if (field != null) arr.Add(field);
            }
            return JsonWriter.Array(arr);
        }

        static string SerializeOneField(SerializedProperty p, Transform avatarRoot)
        {
            var name = p.name;
            switch (p.propertyType)
            {
                case SerializedPropertyType.Boolean:
                    return Field(name, "bool", JsonWriter.Bool(p.boolValue));
                case SerializedPropertyType.Integer:
                case SerializedPropertyType.LayerMask:
                case SerializedPropertyType.Character:
                    return Field(name, "int", JsonWriter.Int(p.intValue));
                case SerializedPropertyType.Float:
                    return Field(name, "float", JsonWriter.Float(p.floatValue));
                case SerializedPropertyType.String:
                    return Field(name, "string", JsonWriter.Str(p.stringValue));
                case SerializedPropertyType.Enum:
                    return Field(name, "enum", JsonWriter.Int(p.intValue));
                case SerializedPropertyType.Vector2:
                    return Field(name, "vector2", JsonWriter.Vec(new[] { p.vector2Value.x, p.vector2Value.y }));
                case SerializedPropertyType.Vector3:
                    return Field(name, "vector3", JsonWriter.Vec(new[] { p.vector3Value.x, p.vector3Value.y, p.vector3Value.z }));
                case SerializedPropertyType.Vector4:
                    return Field(name, "vector4", JsonWriter.Vec(new[] { p.vector4Value.x, p.vector4Value.y, p.vector4Value.z, p.vector4Value.w }));
                case SerializedPropertyType.Quaternion:
                    var q = p.quaternionValue;
                    return Field(name, "quaternion", JsonWriter.Vec(new[] { q.x, q.y, q.z, q.w }));
                case SerializedPropertyType.Color:
                    var c = p.colorValue;
                    return Field(name, "color", JsonWriter.Vec(new[] { c.r, c.g, c.b, c.a }));
                case SerializedPropertyType.AnimationCurve:
                    return Field(name, "animationCurve", SerializeCurve(p.animationCurveValue));
                case SerializedPropertyType.ObjectReference:
                {
                    var obj = p.objectReferenceValue;
                    if (obj == null)
                        return Field(name, "objectRefNull", "null");
                    if (obj is Transform t)
                    {
                        var rp = GetRelativePath(t, avatarRoot);
                        return Field(name, "transform", JsonWriter.Str(rp));
                    }
                    if (obj is GameObject g)
                    {
                        var rp = GetRelativePath(g.transform, avatarRoot);
                        return Field(name, "gameObject", JsonWriter.Str(rp));
                    }
                    if (obj is Component co)
                    {
                        var rp = GetRelativePath(co.transform, avatarRoot);
                        var inner = new JsonObj();
                        inner.Set("type", co.GetType().FullName);
                        inner.Set("path", rp);
                        return Field(name, "component", inner.ToJson());
                    }
                    // Asset references (Materials, AnimationClips, etc.) — store
                    // by GUID + asset path so they can re-resolve in dest project
                    // if the asset is shared. For PhysBones this is rare.
                    var assetPath = AssetDatabase.GetAssetPath(obj);
                    if (!string.IsNullOrEmpty(assetPath))
                    {
                        var inner = new JsonObj();
                        inner.Set("type", obj.GetType().FullName);
                        inner.Set("assetPath", assetPath);
                        inner.Set("guid", AssetDatabase.AssetPathToGUID(assetPath));
                        return Field(name, "asset", inner.ToJson());
                    }
                    return null; // unrecognized object ref — skip
                }
                case SerializedPropertyType.Generic:
                    if (p.isArray)
                        return SerializeArray(p, avatarRoot);
                    // Nested struct (e.g. UnityEvent, custom struct). Walk children.
                    return SerializeNestedGeneric(p, avatarRoot);
                default:
                    return null;
            }
        }

        static string SerializeArray(SerializedProperty p, Transform avatarRoot)
        {
            var name = p.name;
            var elemType = p.arrayElementType;

            // Specialized array kinds for clean human-readable output
            if (elemType == "PPtr<$Transform>")
            {
                var items = new List<string>();
                for (int i = 0; i < p.arraySize; i++)
                {
                    var e = p.GetArrayElementAtIndex(i);
                    if (e.objectReferenceValue is Transform t)
                        items.Add(JsonWriter.Str(GetRelativePath(t, avatarRoot)));
                    else
                        items.Add("null");
                }
                return Field(name, "transformArray", JsonWriter.Array(items));
            }
            if (elemType == "PPtr<$GameObject>")
            {
                var items = new List<string>();
                for (int i = 0; i < p.arraySize; i++)
                {
                    var e = p.GetArrayElementAtIndex(i);
                    if (e.objectReferenceValue is GameObject g)
                        items.Add(JsonWriter.Str(GetRelativePath(g.transform, avatarRoot)));
                    else
                        items.Add("null");
                }
                return Field(name, "gameObjectArray", JsonWriter.Array(items));
            }
            // Component arrays (e.g. VRCPhysBone.colliders is List<VRCPhysBoneColliderBase>).
            if (elemType.StartsWith("PPtr<$"))
            {
                var items = new List<string>();
                for (int i = 0; i < p.arraySize; i++)
                {
                    var e = p.GetArrayElementAtIndex(i);
                    var obj = e.objectReferenceValue;
                    if (obj is Component co)
                    {
                        var inner = new JsonObj();
                        inner.Set("type", co.GetType().FullName);
                        inner.Set("path", GetRelativePath(co.transform, avatarRoot));
                        items.Add(inner.ToJson());
                    }
                    else
                    {
                        items.Add("null");
                    }
                }
                return Field(name, "componentArray", JsonWriter.Array(items));
            }
            if (elemType == "int")
            {
                var items = new List<string>();
                for (int i = 0; i < p.arraySize; i++)
                    items.Add(JsonWriter.Int(p.GetArrayElementAtIndex(i).intValue));
                return Field(name, "intArray", JsonWriter.Array(items));
            }
            if (elemType == "float")
            {
                var items = new List<string>();
                for (int i = 0; i < p.arraySize; i++)
                    items.Add(JsonWriter.Float(p.GetArrayElementAtIndex(i).floatValue));
                return Field(name, "floatArray", JsonWriter.Array(items));
            }
            if (elemType == "string")
            {
                var items = new List<string>();
                for (int i = 0; i < p.arraySize; i++)
                    items.Add(JsonWriter.Str(p.GetArrayElementAtIndex(i).stringValue));
                return Field(name, "stringArray", JsonWriter.Array(items));
            }

            // Generic array of structs — walk each element, serializing as nested object.
            var elements = new List<string>();
            for (int i = 0; i < p.arraySize; i++)
            {
                elements.Add(SerializeNestedGeneric(p.GetArrayElementAtIndex(i), avatarRoot));
            }
            return Field(name, "genericArray", JsonWriter.Array(elements));
        }

        static string SerializeNestedGeneric(SerializedProperty p, Transform avatarRoot)
        {
            // Walk visible children of this generic property and serialize each
            // as a sub-field. Returns a JSON object with "subfields": [...].
            var children = new List<string>();
            var copy = p.Copy();
            var end = copy.GetEndProperty();
            bool enterChildren = true;
            while (copy.NextVisible(enterChildren) && !SerializedProperty.EqualContents(copy, end))
            {
                enterChildren = false;
                var f = SerializeOneField(copy, avatarRoot);
                if (f != null) children.Add(f);
            }
            var obj = new JsonObj();
            obj.Set("kind", "generic");
            obj.SetRaw("subfields", JsonWriter.Array(children));
            return obj.ToJson();
        }

        static string SerializeCurve(AnimationCurve curve)
        {
            if (curve == null) return "null";
            var keys = new List<string>();
            foreach (var k in curve.keys)
            {
                var ko = new JsonObj();
                ko.Set("time", k.time);
                ko.Set("value", k.value);
                ko.Set("inTangent", k.inTangent);
                ko.Set("outTangent", k.outTangent);
                ko.Set("inWeight", k.inWeight);
                ko.Set("outWeight", k.outWeight);
                ko.Set("weightedMode", (int)k.weightedMode);
                keys.Add(ko.ToJson());
            }
            var co = new JsonObj();
            co.SetRaw("keys", JsonWriter.Array(keys));
            co.Set("preWrapMode", (int)curve.preWrapMode);
            co.Set("postWrapMode", (int)curve.postWrapMode);
            return co.ToJson();
        }

        static string Field(string name, string kind, string rawValue)
        {
            var o = new JsonObj();
            o.Set("name", name);
            o.Set("kind", kind);
            o.SetRaw("value", rawValue);
            return o.ToJson();
        }

        // ---------------------------------------------------------------
        // Load
        // ---------------------------------------------------------------

        public static int LoadFromJson(string jsonPath, GameObject avatar)
        {
            if (string.IsNullOrEmpty(jsonPath)) throw new ArgumentNullException(nameof(jsonPath));
            if (!File.Exists(jsonPath)) throw new FileNotFoundException(jsonPath);
            if (avatar == null) throw new ArgumentNullException(nameof(avatar));

            var text = File.ReadAllText(jsonPath, Encoding.UTF8);
            var root = MiniJson.Parse(text) as Dictionary<string, object>;
            if (root == null) throw new Exception("snapshot root is not a JSON object");

            var version = ToInt(root.GetOrDefault("version"), 1);
            if (version > SCHEMA_VERSION)
                throw new Exception($"snapshot version {version} is newer than supported {SCHEMA_VERSION}");

            var components = root.GetOrDefault("components") as List<object>;
            if (components == null) throw new Exception("snapshot missing 'components' array");

            int applied = 0;
            int skipped = 0;

            // Pass 1: create components on the right GameObjects (without
            // restoring inter-component refs yet — those need every collider
            // to exist first).
            // We store (created Component, fields list) for pass 2.
            var pending = new List<(Component comp, List<object> fields)>();
            foreach (var raw in components)
            {
                if (!(raw is Dictionary<string, object> entry)) continue;
                var typeName = entry.GetOrDefault("type") as string;
                var relPath = entry.GetOrDefault("path") as string ?? "";
                var fields = entry.GetOrDefault("fields") as List<object> ?? new List<object>();

                var compType = FindType(typeName);
                if (compType == null)
                {
                    Debug.LogWarning($"{SENTINEL} type not found: {typeName}");
                    skipped++;
                    continue;
                }

                Transform dstT = relPath == "" ? avatar.transform : avatar.transform.Find(relPath);
                if (dstT == null)
                {
                    dstT = EnsurePathExists(avatar.transform, relPath);
                    Debug.Log($"{SENTINEL} created missing GameObject at '{relPath}'");
                }

                if (dstT.GetComponent(compType) != null)
                {
                    skipped++;
                    continue;
                }

                var pasted = dstT.gameObject.AddComponent(compType);
                pending.Add((pasted, fields));
                applied++;
            }

            // Pass 2: apply field values now that all components exist.
            foreach (var (comp, fields) in pending)
            {
                ApplyFields(comp, fields, avatar.transform);
            }

            Debug.Log($"{SENTINEL} loaded {applied} component(s) from {jsonPath} (skipped {skipped})");
            return applied;
        }

        static void ApplyFields(Component comp, List<object> fields, Transform avatarRoot)
        {
            var so = new SerializedObject(comp);
            foreach (var raw in fields)
            {
                if (!(raw is Dictionary<string, object> f)) continue;
                var name = f.GetOrDefault("name") as string;
                var kind = f.GetOrDefault("kind") as string;
                if (string.IsNullOrEmpty(name)) continue;
                var prop = so.FindProperty(name);
                if (prop == null) continue;
                ApplyOneField(prop, kind, f.GetOrDefault("value"), avatarRoot);
            }
            so.ApplyModifiedPropertiesWithoutUndo();
            EditorUtility.SetDirty(comp);
        }

        static void ApplyOneField(SerializedProperty prop, string kind, object value, Transform avatarRoot)
        {
            try
            {
                switch (kind)
                {
                    case "bool":
                        prop.boolValue = ToBool(value);
                        break;
                    case "int":
                    case "enum":
                        prop.intValue = ToInt(value, 0);
                        break;
                    case "float":
                        prop.floatValue = ToFloat(value, 0f);
                        break;
                    case "string":
                        prop.stringValue = value as string ?? "";
                        break;
                    case "vector2":
                    {
                        var arr = value as List<object>;
                        if (arr != null && arr.Count >= 2)
                            prop.vector2Value = new Vector2(ToFloat(arr[0]), ToFloat(arr[1]));
                        break;
                    }
                    case "vector3":
                    {
                        var arr = value as List<object>;
                        if (arr != null && arr.Count >= 3)
                            prop.vector3Value = new Vector3(ToFloat(arr[0]), ToFloat(arr[1]), ToFloat(arr[2]));
                        break;
                    }
                    case "vector4":
                    {
                        var arr = value as List<object>;
                        if (arr != null && arr.Count >= 4)
                            prop.vector4Value = new Vector4(ToFloat(arr[0]), ToFloat(arr[1]), ToFloat(arr[2]), ToFloat(arr[3]));
                        break;
                    }
                    case "quaternion":
                    {
                        var arr = value as List<object>;
                        if (arr != null && arr.Count >= 4)
                            prop.quaternionValue = new Quaternion(ToFloat(arr[0]), ToFloat(arr[1]), ToFloat(arr[2]), ToFloat(arr[3]));
                        break;
                    }
                    case "color":
                    {
                        var arr = value as List<object>;
                        if (arr != null && arr.Count >= 4)
                            prop.colorValue = new Color(ToFloat(arr[0]), ToFloat(arr[1]), ToFloat(arr[2]), ToFloat(arr[3]));
                        break;
                    }
                    case "animationCurve":
                        prop.animationCurveValue = ParseCurve(value as Dictionary<string, object>);
                        break;
                    case "transform":
                    {
                        var p = value as string;
                        prop.objectReferenceValue = string.IsNullOrEmpty(p) ? avatarRoot : avatarRoot.Find(p);
                        break;
                    }
                    case "gameObject":
                    {
                        var p = value as string;
                        var t = string.IsNullOrEmpty(p) ? avatarRoot : avatarRoot.Find(p);
                        prop.objectReferenceValue = t != null ? t.gameObject : null;
                        break;
                    }
                    case "component":
                    {
                        var inner = value as Dictionary<string, object>;
                        if (inner == null) { prop.objectReferenceValue = null; break; }
                        prop.objectReferenceValue = ResolveComponentRef(inner, avatarRoot);
                        break;
                    }
                    case "objectRefNull":
                        prop.objectReferenceValue = null;
                        break;
                    case "asset":
                    {
                        var inner = value as Dictionary<string, object>;
                        prop.objectReferenceValue = ResolveAssetRef(inner);
                        break;
                    }
                    case "transformArray":
                    {
                        var arr = value as List<object> ?? new List<object>();
                        prop.arraySize = arr.Count;
                        for (int i = 0; i < arr.Count; i++)
                        {
                            var p = arr[i] as string;
                            prop.GetArrayElementAtIndex(i).objectReferenceValue =
                                string.IsNullOrEmpty(p) ? null : (UnityEngine.Object)avatarRoot.Find(p);
                        }
                        break;
                    }
                    case "gameObjectArray":
                    {
                        var arr = value as List<object> ?? new List<object>();
                        prop.arraySize = arr.Count;
                        for (int i = 0; i < arr.Count; i++)
                        {
                            var p = arr[i] as string;
                            var t = string.IsNullOrEmpty(p) ? null : avatarRoot.Find(p);
                            prop.GetArrayElementAtIndex(i).objectReferenceValue = t != null ? t.gameObject : null;
                        }
                        break;
                    }
                    case "componentArray":
                    {
                        var arr = value as List<object> ?? new List<object>();
                        prop.arraySize = arr.Count;
                        for (int i = 0; i < arr.Count; i++)
                        {
                            var inner = arr[i] as Dictionary<string, object>;
                            prop.GetArrayElementAtIndex(i).objectReferenceValue =
                                inner == null ? null : ResolveComponentRef(inner, avatarRoot);
                        }
                        break;
                    }
                    case "intArray":
                    {
                        var arr = value as List<object> ?? new List<object>();
                        prop.arraySize = arr.Count;
                        for (int i = 0; i < arr.Count; i++)
                            prop.GetArrayElementAtIndex(i).intValue = ToInt(arr[i], 0);
                        break;
                    }
                    case "floatArray":
                    {
                        var arr = value as List<object> ?? new List<object>();
                        prop.arraySize = arr.Count;
                        for (int i = 0; i < arr.Count; i++)
                            prop.GetArrayElementAtIndex(i).floatValue = ToFloat(arr[i], 0f);
                        break;
                    }
                    case "stringArray":
                    {
                        var arr = value as List<object> ?? new List<object>();
                        prop.arraySize = arr.Count;
                        for (int i = 0; i < arr.Count; i++)
                            prop.GetArrayElementAtIndex(i).stringValue = arr[i] as string ?? "";
                        break;
                    }
                    case "genericArray":
                    {
                        var arr = value as List<object> ?? new List<object>();
                        prop.arraySize = arr.Count;
                        for (int i = 0; i < arr.Count; i++)
                        {
                            var inner = arr[i] as Dictionary<string, object>;
                            if (inner == null) continue;
                            var subfields = inner.GetOrDefault("subfields") as List<object>;
                            if (subfields == null) continue;
                            ApplySubfields(prop.GetArrayElementAtIndex(i), subfields, avatarRoot);
                        }
                        break;
                    }
                    case "generic":
                    {
                        var inner = value as Dictionary<string, object>;
                        if (inner == null) break;
                        var subfields = inner.GetOrDefault("subfields") as List<object>;
                        if (subfields != null) ApplySubfields(prop, subfields, avatarRoot);
                        break;
                    }
                }
            }
            catch (Exception e)
            {
                Debug.LogWarning($"{SENTINEL} apply field '{prop.propertyPath}' kind={kind} failed: {e.Message}");
            }
        }

        static void ApplySubfields(SerializedProperty parent, List<object> subfields, Transform avatarRoot)
        {
            foreach (var raw in subfields)
            {
                if (!(raw is Dictionary<string, object> f)) continue;
                var name = f.GetOrDefault("name") as string;
                var kind = f.GetOrDefault("kind") as string;
                if (string.IsNullOrEmpty(name)) continue;
                var sub = parent.FindPropertyRelative(name);
                if (sub == null) continue;
                ApplyOneField(sub, kind, f.GetOrDefault("value"), avatarRoot);
            }
        }

        static UnityEngine.Object ResolveComponentRef(Dictionary<string, object> inner, Transform avatarRoot)
        {
            var typeName = inner.GetOrDefault("type") as string;
            var path = inner.GetOrDefault("path") as string ?? "";
            var t = FindType(typeName);
            if (t == null) return null;
            var dst = string.IsNullOrEmpty(path) ? avatarRoot : avatarRoot.Find(path);
            if (dst == null) return null;
            return dst.GetComponent(t);
        }

        static UnityEngine.Object ResolveAssetRef(Dictionary<string, object> inner)
        {
            if (inner == null) return null;
            var guid = inner.GetOrDefault("guid") as string;
            string path = null;
            if (!string.IsNullOrEmpty(guid))
                path = AssetDatabase.GUIDToAssetPath(guid);
            if (string.IsNullOrEmpty(path))
                path = inner.GetOrDefault("assetPath") as string;
            if (string.IsNullOrEmpty(path)) return null;
            var typeName = inner.GetOrDefault("type") as string;
            var t = FindType(typeName) ?? typeof(UnityEngine.Object);
            return AssetDatabase.LoadAssetAtPath(path, t);
        }

        static AnimationCurve ParseCurve(Dictionary<string, object> obj)
        {
            if (obj == null) return new AnimationCurve();
            var keys = obj.GetOrDefault("keys") as List<object> ?? new List<object>();
            var kfs = new List<Keyframe>();
            foreach (var raw in keys)
            {
                if (!(raw is Dictionary<string, object> k)) continue;
                var kf = new Keyframe(
                    ToFloat(k.GetOrDefault("time")),
                    ToFloat(k.GetOrDefault("value")),
                    ToFloat(k.GetOrDefault("inTangent")),
                    ToFloat(k.GetOrDefault("outTangent")));
                kf.inWeight = ToFloat(k.GetOrDefault("inWeight"));
                kf.outWeight = ToFloat(k.GetOrDefault("outWeight"));
                kf.weightedMode = (WeightedMode)ToInt(k.GetOrDefault("weightedMode"), 0);
                kfs.Add(kf);
            }
            var curve = new AnimationCurve(kfs.ToArray());
            curve.preWrapMode = (WrapMode)ToInt(obj.GetOrDefault("preWrapMode"), 0);
            curve.postWrapMode = (WrapMode)ToInt(obj.GetOrDefault("postWrapMode"), 0);
            return curve;
        }

        // ---------------------------------------------------------------
        // Path resolution
        // ---------------------------------------------------------------

        /// <summary>
        /// &lt;home&gt;/physbone_snapshots/&lt;profile&gt;/&lt;avatar&gt;.json (home =
        /// $AVATAR_PIPELINE_HOME or ~/.avatar-pipeline). Creates the folder.
        /// Empty profile = "default".
        /// </summary>
        public static string ResolveSnapshotPath(string profile, string avatarName)
        {
            string dir = Path.Combine(PipelineConfig.GetHomeDir(), PipelineConfig.PHYSBONE_SNAPSHOT_SUBDIR,
                SafeFileName(string.IsNullOrEmpty(profile) ? PipelineConfig.DEFAULT_PROFILE : profile));
            Directory.CreateDirectory(dir);
            return Path.Combine(dir, SafeFileName(avatarName) + ".json").Replace('\\', '/');
        }

        /// <summary>args "profile"/"profile_name", else &lt;home&gt;/active_profile, else "default".</summary>
        public static string ResolveProfileName(OutfitArgs args)
        {
            return args?.ProfileName ?? PipelineConfig.GetActiveProfileName() ?? PipelineConfig.DEFAULT_PROFILE;
        }

        static string SafeFileName(string raw)
        {
            var s = string.IsNullOrEmpty(raw) ? "unnamed" : raw;
            foreach (var c in Path.GetInvalidFileNameChars()) s = s.Replace(c, '_');
            return s;
        }

        // ---------------------------------------------------------------
        // Helpers
        // ---------------------------------------------------------------

        static List<Type> ResolveCaptureTypes()
        {
            var pb = FindType("VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone");
            var pbc = FindType("VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBoneCollider");
            var cs = FindType("VRC.SDK3.Dynamics.Contact.Components.VRCContactSender");
            var cr = FindType("VRC.SDK3.Dynamics.Contact.Components.VRCContactReceiver");
            if (pb == null) throw new Exception("VRCPhysBone type not resolvable — VRChat SDK installed?");
            var list = new List<Type> { pb };
            if (pbc != null) list.Add(pbc);
            if (cs != null) list.Add(cs);
            if (cr != null) list.Add(cr);
            return list;
        }

        static string GetRelativePath(Transform t, Transform root)
        {
            if (t == null || root == null) return null;
            if (t == root) return "";
            var stack = new Stack<string>();
            var cur = t;
            while (cur != null && cur != root)
            {
                stack.Push(cur.name);
                cur = cur.parent;
            }
            if (cur != root) return null;
            return string.Join("/", stack);
        }

        static Transform EnsurePathExists(Transform root, string path)
        {
            if (string.IsNullOrEmpty(path)) return root;
            var parts = path.Split('/');
            var cur = root;
            foreach (var name in parts)
            {
                Transform child = null;
                foreach (Transform c in cur)
                    if (c.name == name) { child = c; break; }
                if (child == null)
                {
                    var go = new GameObject(name);
                    go.transform.SetParent(cur, worldPositionStays: false);
                    child = go.transform;
                }
                cur = child;
            }
            return cur;
        }

        static Type FindType(string fullName)
        {
            return VrcReflection.FindType(fullName);
        }

        // ---------------------------------------------------------------
        // Conversion helpers (MiniJson returns object/double/long/etc.)
        // ---------------------------------------------------------------

        static int ToInt(object o, int fallback = 0)
        {
            if (o == null) return fallback;
            if (o is long l) return (int)l;
            if (o is int i) return i;
            if (o is double d) return (int)d;
            if (o is float f) return (int)f;
            if (o is string s && int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out var r)) return r;
            return fallback;
        }

        static float ToFloat(object o, float fallback = 0f)
        {
            if (o == null) return fallback;
            if (o is double d) return (float)d;
            if (o is float f) return f;
            if (o is long l) return l;
            if (o is int i) return i;
            if (o is string s && float.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var r)) return r;
            return fallback;
        }

        static bool ToBool(object o)
        {
            if (o is bool b) return b;
            if (o is long l) return l != 0;
            if (o is double d) return d != 0;
            if (o is string s) return s == "true" || s == "True" || s == "1";
            return false;
        }
    }

    // -------------------------------------------------------------------
    // Tiny JSON writer + parser. Avoids adding a Newtonsoft dependency.
    // -------------------------------------------------------------------

    internal class JsonObj
    {
        readonly List<KeyValuePair<string, string>> _entries = new List<KeyValuePair<string, string>>();
        public void Set(string key, string value) => _entries.Add(new KeyValuePair<string, string>(key, JsonWriter.Str(value)));
        public void Set(string key, int value) => _entries.Add(new KeyValuePair<string, string>(key, JsonWriter.Int(value)));
        public void Set(string key, float value) => _entries.Add(new KeyValuePair<string, string>(key, JsonWriter.Float(value)));
        public void Set(string key, bool value) => _entries.Add(new KeyValuePair<string, string>(key, JsonWriter.Bool(value)));
        public void SetRaw(string key, string rawJson) => _entries.Add(new KeyValuePair<string, string>(key, rawJson));

        public string ToJson(bool indent = false)
        {
            var sb = new StringBuilder();
            sb.Append('{');
            for (int i = 0; i < _entries.Count; i++)
            {
                if (i > 0) sb.Append(indent ? ", " : ",");
                sb.Append(JsonWriter.Str(_entries[i].Key));
                sb.Append(':');
                sb.Append(_entries[i].Value);
            }
            sb.Append('}');
            return sb.ToString();
        }
    }

    internal static class JsonWriter
    {
        public static string Bool(bool v) => v ? "true" : "false";
        public static string Int(int v) => v.ToString(CultureInfo.InvariantCulture);
        public static string Float(float v)
        {
            if (float.IsNaN(v)) return "0";
            if (float.IsPositiveInfinity(v)) return "3.4028235E+38";
            if (float.IsNegativeInfinity(v)) return "-3.4028235E+38";
            return v.ToString("R", CultureInfo.InvariantCulture);
        }
        public static string Str(string s)
        {
            if (s == null) return "null";
            var sb = new StringBuilder(s.Length + 2);
            sb.Append('"');
            foreach (var ch in s)
            {
                switch (ch)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\b': sb.Append("\\b"); break;
                    case '\f': sb.Append("\\f"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (ch < 0x20) sb.AppendFormat(CultureInfo.InvariantCulture, "\\u{0:X4}", (int)ch);
                        else sb.Append(ch);
                        break;
                }
            }
            sb.Append('"');
            return sb.ToString();
        }
        public static string Vec(float[] xs)
        {
            var sb = new StringBuilder();
            sb.Append('[');
            for (int i = 0; i < xs.Length; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append(Float(xs[i]));
            }
            sb.Append(']');
            return sb.ToString();
        }
        public static string Array(List<string> items)
        {
            var sb = new StringBuilder();
            sb.Append('[');
            for (int i = 0; i < items.Count; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append(items[i]);
            }
            sb.Append(']');
            return sb.ToString();
        }
    }

    // -------------------------------------------------------------------
    // MiniJson: a small recursive-descent JSON parser written for this
    // snapshot format and covered by this repository's license. Its output
    // shapes follow Calvin Rien's MiniJSON (Dictionary<string,object> /
    // List<object> / string / long / double / bool / null), which is where
    // the name comes from, but it is an independent implementation and
    // contains no MiniJSON code. (MiniJSON itself is MIT licensed, not
    // public domain.) Sufficient for the snapshot schema: no trailing
    // commas, no comments.
    // -------------------------------------------------------------------

    internal static class MiniJson
    {
        public static object Parse(string text)
        {
            if (string.IsNullOrEmpty(text)) return null;
            return new Parser(text).ParseValue();
        }

        sealed class Parser
        {
            readonly string _s;
            int _i;
            public Parser(string s) { _s = s; _i = 0; }

            public object ParseValue()
            {
                SkipWhitespace();
                if (_i >= _s.Length) return null;
                char c = _s[_i];
                if (c == '{') return ParseObject();
                if (c == '[') return ParseArray();
                if (c == '"') return ParseString();
                if (c == '-' || (c >= '0' && c <= '9')) return ParseNumber();
                if (Match("true")) return true;
                if (Match("false")) return false;
                if (Match("null")) return null;
                throw new Exception($"unexpected char '{c}' at {_i}");
            }

            Dictionary<string, object> ParseObject()
            {
                var dict = new Dictionary<string, object>();
                _i++; // skip {
                SkipWhitespace();
                if (_i < _s.Length && _s[_i] == '}') { _i++; return dict; }
                while (true)
                {
                    SkipWhitespace();
                    var key = ParseString();
                    SkipWhitespace();
                    if (_i >= _s.Length || _s[_i] != ':') throw new Exception("expected ':'");
                    _i++;
                    var value = ParseValue();
                    dict[key] = value;
                    SkipWhitespace();
                    if (_i >= _s.Length) throw new Exception("unexpected end in object");
                    if (_s[_i] == ',') { _i++; continue; }
                    if (_s[_i] == '}') { _i++; return dict; }
                    throw new Exception($"expected ',' or '}}' at {_i}");
                }
            }

            List<object> ParseArray()
            {
                var list = new List<object>();
                _i++; // skip [
                SkipWhitespace();
                if (_i < _s.Length && _s[_i] == ']') { _i++; return list; }
                while (true)
                {
                    list.Add(ParseValue());
                    SkipWhitespace();
                    if (_i >= _s.Length) throw new Exception("unexpected end in array");
                    if (_s[_i] == ',') { _i++; continue; }
                    if (_s[_i] == ']') { _i++; return list; }
                    throw new Exception($"expected ',' or ']' at {_i}");
                }
            }

            string ParseString()
            {
                if (_s[_i] != '"') throw new Exception($"expected '\"' at {_i}");
                _i++;
                var sb = new StringBuilder();
                while (_i < _s.Length)
                {
                    char c = _s[_i++];
                    if (c == '"') return sb.ToString();
                    if (c == '\\' && _i < _s.Length)
                    {
                        char esc = _s[_i++];
                        switch (esc)
                        {
                            case '"': sb.Append('"'); break;
                            case '\\': sb.Append('\\'); break;
                            case '/': sb.Append('/'); break;
                            case 'b': sb.Append('\b'); break;
                            case 'f': sb.Append('\f'); break;
                            case 'n': sb.Append('\n'); break;
                            case 'r': sb.Append('\r'); break;
                            case 't': sb.Append('\t'); break;
                            case 'u':
                                if (_i + 4 > _s.Length) throw new Exception("bad \\u escape");
                                sb.Append((char)int.Parse(_s.Substring(_i, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                                _i += 4;
                                break;
                            default: sb.Append(esc); break;
                        }
                    }
                    else sb.Append(c);
                }
                throw new Exception("unterminated string");
            }

            object ParseNumber()
            {
                int start = _i;
                if (_s[_i] == '-') _i++;
                while (_i < _s.Length && ((_s[_i] >= '0' && _s[_i] <= '9') || _s[_i] == '.' || _s[_i] == 'e' || _s[_i] == 'E' || _s[_i] == '+' || _s[_i] == '-'))
                    _i++;
                var token = _s.Substring(start, _i - start);
                if (token.IndexOfAny(new[] { '.', 'e', 'E' }) < 0 && long.TryParse(token, NumberStyles.Integer, CultureInfo.InvariantCulture, out var l))
                    return l;
                return double.Parse(token, NumberStyles.Float, CultureInfo.InvariantCulture);
            }

            bool Match(string token)
            {
                if (_i + token.Length > _s.Length) return false;
                for (int k = 0; k < token.Length; k++)
                    if (_s[_i + k] != token[k]) return false;
                _i += token.Length;
                return true;
            }

            void SkipWhitespace()
            {
                while (_i < _s.Length && char.IsWhiteSpace(_s[_i])) _i++;
            }
        }
    }

    internal static class DictExt
    {
        public static object GetOrDefault(this Dictionary<string, object> d, string key)
            => d != null && d.TryGetValue(key, out var v) ? v : null;
    }

    // Re-format compact JSON with 2-space indentation. Non-validating; trusts
    // its own writer's output. Strings (between unescaped quotes) are passed
    // through verbatim.
    internal static class JsonPretty
    {
        public static string Format(string compact)
        {
            var sb = new StringBuilder(compact.Length * 2);
            int depth = 0;
            bool inString = false;
            for (int i = 0; i < compact.Length; i++)
            {
                char c = compact[i];
                if (inString)
                {
                    sb.Append(c);
                    if (c == '\\' && i + 1 < compact.Length) { sb.Append(compact[++i]); continue; }
                    if (c == '"') inString = false;
                    continue;
                }
                switch (c)
                {
                    case '"':
                        inString = true;
                        sb.Append(c);
                        break;
                    case '{':
                    case '[':
                        sb.Append(c);
                        depth++;
                        sb.Append('\n');
                        sb.Append(' ', depth * 2);
                        break;
                    case '}':
                    case ']':
                        depth--;
                        sb.Append('\n');
                        sb.Append(' ', depth * 2);
                        sb.Append(c);
                        break;
                    case ',':
                        sb.Append(c);
                        sb.Append('\n');
                        sb.Append(' ', depth * 2);
                        break;
                    case ':':
                        sb.Append(": ");
                        break;
                    default:
                        sb.Append(c);
                        break;
                }
            }
            return sb.ToString();
        }
    }
}
