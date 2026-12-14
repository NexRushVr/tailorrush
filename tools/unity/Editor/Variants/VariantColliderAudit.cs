// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// PhysBone colliders on derived roots compared with their source root, plus a sanity
    /// check every root gets on its own.
    ///
    /// The defect this exists for: a collider's position, rotation, radius and height are
    /// fields of the component, in the space of its bone. A tool that computed them from
    /// scene world coordinates on roots staged side by side baked the staging offset into
    /// every variant's collider (position -1.6, 0.1, -0.06 instead of 0, 0.17, 0). The
    /// transforms looked identical, the scene looked fine, and after upload each variant's
    /// colliders sat metres to the side: every colorway walked through its own skirt.
    ///
    /// Checks:
    ///   * every root: a collider whose centre sits more than 0.5 m from its own bone;
    ///   * each derived root against its source: the same collider (same path) whose
    ///     position field differs by 5 cm or more (the staging artifact, fixed by Align),
    ///     or by more than 0.5 mm (reported, never overwritten: it may be deliberate), and
    ///     differences in rotation, radius, height or shape;
    ///   * each derived root against its source: the same PhysBone chain bound to
    ///     different colliders, or with different radius, travel, pull or gravity
    ///     (reported only; colorways should swing like their source).
    ///
    /// Source of each derived root: -source "Name" for all, else variants.json
    /// (main_root / source), else the naming convention "MyAvatar [Variant]" -> "MyAvatar".
    /// Align copies position, rotation, radius, height, shape and insideBounds from the
    /// source collider when the position is off by 5 cm or more, then saves the scene.
    /// Transforms are never touched.
    /// </summary>
    public static class VariantColliderAudit
    {
        const string Tool = "variant-colliders";
        public const float StagingArtifact = 0.05f;
        public const float SmallDiff = 0.0005f;
        public const float FarFromBone = 0.5f;
        const string ColliderType = "VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBoneCollider";
        const string PhysBoneType = "VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone";

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Variant Colliders", false, 85)]
        static void ReportMenu() { Report(); }

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Align Variant Colliders", false, 86)]
        static void AlignMenu() { Align(); }

        /// <summary>Report only, every root of the open scene. Safe over Unity MCP.</summary>
        public static string Report() { bool ok; return Run(false, null, null, out ok); }

        /// <summary>Fix staging-offset colliders on derived roots and save. Safe over Unity MCP.</summary>
        public static string Align() { bool ok; return Run(true, null, null, out ok); }

        /// <summary>-executeMethod AvatarPipeline.Variants.VariantColliderAudit.RunBatch [-scene path] [-root "Name"]... [-source "Name"] [-apply]</summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                bool ok;
                Run(VariantsArgs.Has("-apply"), VariantsArgs.GetAll("-root"), VariantsArgs.Get("-source"), out ok);
                return ok;
            });
        }

        sealed class ColData
        {
            public Component comp;
            public SerializedObject so;
            public string key;
            public Vector3 position;
            public Quaternion rotation;
            public float radius, height;
            public int shape;
            public bool inside;
            public string space;
        }

        static string Run(bool apply, IList<string> names, string sourceOverride, out bool ok)
        {
            ok = true;
            var scene = SceneManager.GetActiveScene();
            if (Application.isPlaying)
            {
                ok = false;
                VariantsLog.Fail(Tool, "exit play mode first");
                return "ERROR: play mode";
            }
            if (VariantsTypes.Find(ColliderType) == null)
            {
                ok = false;
                VariantsLog.Fail(Tool, "VRCPhysBoneCollider type not found (is the VRChat Avatars SDK installed?)");
                return "ERROR: no VRChat SDK";
            }
            var targets = SceneAvatars.ResolveTargets(scene, names, Tool, out ok);
            if (!ok)
            {
                VariantsLog.Fail(Tool, "unknown root name(s)");
                return "ERROR: unknown root name(s)";
            }
            targets = targets.Where(r => !r.name.StartsWith(SceneAvatars.TestCopyPrefix)).ToList();
            var all = SceneAvatars.AllRoots(scene).Where(r => !r.name.StartsWith(SceneAvatars.TestCopyPrefix)).ToList();
            var sources = ResolveSources(all, sourceOverride);

            int far = 0, misaligned = 0, small = 0, otherDiffs = 0, aligned = 0, chainDiffs = 0, compared = 0;
            foreach (var root in targets)
            {
                var mine = Colliders(root);
                foreach (var c in mine)
                {
                    var spaceT = c.so.FindProperty("rootTransform")?.objectReferenceValue as Transform;
                    if (spaceT == null) spaceT = c.comp.transform;
                    float d = (spaceT.TransformPoint(c.position) - spaceT.position).magnitude;
                    if (d > FarFromBone)
                    {
                        far++;
                        VariantsLog.Warn(Tool, "'" + root.name + "' collider '" + c.key + "' centre sits " + d.ToString("F2")
                            + " m from its bone (a position written in world space ships the collider off the body)");
                    }
                }

                GameObject src;
                if (!sources.TryGetValue(root, out src) || src == null || src == root) continue;
                compared++;
                var theirs = Colliders(src).ToDictionary(c => c.key, c => c);
                bool changed = false;
                foreach (var c in mine)
                {
                    ColData s;
                    if (!theirs.TryGetValue(c.key, out s)) continue;
                    float dp = (c.position - s.position).magnitude;
                    var diffs = new List<string>();
                    if (Quaternion.Angle(c.rotation, s.rotation) > 1f) diffs.Add("rotation " + Quaternion.Angle(c.rotation, s.rotation).ToString("F1") + " deg");
                    if (Mathf.Abs(c.radius - s.radius) > 1e-4f) diffs.Add("radius " + c.radius.ToString("F4") + " vs " + s.radius.ToString("F4"));
                    if (Mathf.Abs(c.height - s.height) > 1e-4f) diffs.Add("height " + c.height.ToString("F4") + " vs " + s.height.ToString("F4"));
                    if (c.shape != s.shape) diffs.Add("shape");
                    if (c.inside != s.inside) diffs.Add("insideBounds");
                    if (c.space != s.space) diffs.Add("rootTransform '" + c.space + "' vs '" + s.space + "'");

                    if (dp >= StagingArtifact)
                    {
                        misaligned++;
                        VariantsLog.Warn(Tool, "'" + root.name + "' collider '" + c.key + "' position is " + dp.ToString("F3")
                            + " m off its source '" + src.name + "' (staging offset baked in?)" + (apply ? " -> aligned" : " (run Align Variant Colliders)"));
                        if (apply)
                        {
                            CopyFields(s.so, c.so);
                            SceneAvatars.RecordPrefabChange(c.comp);
                            aligned++;
                            changed = true;
                        }
                    }
                    else if (dp > SmallDiff)
                    {
                        small++;
                        VariantsLog.Info(Tool, "'" + root.name + "' collider '" + c.key + "' position differs from '" + src.name + "' by "
                            + (dp * 1000f).ToString("F1") + " mm (left alone; may be deliberate)");
                    }
                    if (diffs.Count > 0 && dp < StagingArtifact)
                    {
                        otherDiffs++;
                        VariantsLog.Info(Tool, "'" + root.name + "' collider '" + c.key + "' differs from '" + src.name + "': " + string.Join(", ", diffs.ToArray()));
                    }
                }
                chainDiffs += CompareChains(root, src);
                if (changed) VariantsBatch.SaveSceneQuietly(scene, Tool);
            }

            VariantsLog.Done(new JsonOut().Str("tool", "variants." + Tool).Str("scene", scene.path).Bool("apply", apply)
                .Num("roots", targets.Count).Num("compared", compared).Num("far_from_bone", far).Num("misaligned", misaligned)
                .Num("aligned", aligned).Num("small_diffs", small).Num("other_diffs", otherDiffs).Num("chain_diffs", chainDiffs));
            return "variant colliders: " + targets.Count + " root(s), " + compared + " compared with a source, " + far + " far from their bone, "
                   + misaligned + " misaligned" + (apply ? " (" + aligned + " aligned)" : "") + ", " + chainDiffs + " chain difference(s)";
        }

        /// <summary>Derived root -> source root.</summary>
        static Dictionary<GameObject, GameObject> ResolveSources(List<GameObject> roots, string sourceOverride)
        {
            var map = new Dictionary<GameObject, GameObject>();
            Func<string, GameObject> byName = n => roots.FirstOrDefault(r => r.name == n);
            if (!string.IsNullOrEmpty(sourceOverride))
            {
                var src = byName(sourceOverride);
                if (src == null) VariantsLog.Warn(Tool, "-source '" + sourceOverride + "' is not an avatar root in this scene");
                else foreach (var r in roots) if (r != src) map[r] = src;
                return map;
            }

            var path = VariantSpecIO.ResolvePath(null);
            if (System.IO.File.Exists(VariantsPaths.ToAbsolute(path)))
            {
                var errors = new List<string>();
                var warnings = new List<string>();
                var spec = VariantSpecIO.Load(path, errors, warnings);
                if (spec != null && spec.variants != null)
                    foreach (var v in spec.variants)
                    {
                        var r = byName(v.name);
                        var s = byName(spec.SourceOf(v));
                        if (r != null && s != null) map[r] = s;
                    }
            }

            foreach (var r in roots)
            {
                if (map.ContainsKey(r)) continue;
                int i = r.name.IndexOf(" [", StringComparison.Ordinal);
                if (i <= 0) continue;
                var s = byName(r.name.Substring(0, i));
                if (s != null) map[r] = s;
            }
            return map;
        }

        static List<ColData> Colliders(GameObject root)
        {
            var type = VariantsTypes.Find(ColliderType);
            var res = new List<ColData>();
            var perObject = new Dictionary<GameObject, int>();
            foreach (var c in root.GetComponentsInChildren(type, true))
            {
                if (c == null) continue;
                int n;
                perObject.TryGetValue(c.gameObject, out n);
                perObject[c.gameObject] = n + 1;
                var so = new SerializedObject(c);
                var space = so.FindProperty("rootTransform")?.objectReferenceValue as Transform;
                res.Add(new ColData
                {
                    comp = c,
                    so = so,
                    key = HierarchyQuery.RelativePath(c.transform, root.transform) + (n > 0 ? "#" + n : ""),
                    position = so.FindProperty("position")?.vector3Value ?? Vector3.zero,
                    rotation = Normalized(so.FindProperty("rotation")?.quaternionValue ?? Quaternion.identity),
                    radius = so.FindProperty("radius")?.floatValue ?? 0f,
                    height = so.FindProperty("height")?.floatValue ?? 0f,
                    shape = so.FindProperty("shapeType")?.enumValueIndex ?? 0,
                    inside = so.FindProperty("insideBounds")?.boolValue ?? false,
                    space = space == null ? "" : HierarchyQuery.RelativePath(space, root.transform),
                });
            }
            return res;
        }

        static Quaternion Normalized(Quaternion q)
        {
            return q.x == 0f && q.y == 0f && q.z == 0f && q.w == 0f ? Quaternion.identity : q;
        }

        static void CopyFields(SerializedObject from, SerializedObject to)
        {
            foreach (var f in new[] { "position", "rotation", "radius", "height", "shapeType", "insideBounds" })
            {
                var a = from.FindProperty(f);
                if (a != null) to.CopyFromSerializedProperty(a);
            }
            to.ApplyModifiedProperties();
        }

        /// <summary>Same-path PhysBone chains: collider lists and the values that change the swing.</summary>
        static int CompareChains(GameObject root, GameObject src)
        {
            var type = VariantsTypes.Find(PhysBoneType);
            if (type == null) return 0;
            Func<GameObject, Dictionary<string, Component>> chains = go =>
            {
                var d = new Dictionary<string, Component>();
                foreach (var pb in go.GetComponentsInChildren(type, true))
                {
                    if (pb == null) continue;
                    var rt = new SerializedObject(pb).FindProperty("rootTransform")?.objectReferenceValue as Transform;
                    var key = HierarchyQuery.RelativePath(rt != null ? rt : pb.transform, go.transform);
                    if (!d.ContainsKey(key)) d[key] = pb;
                }
                return d;
            };
            var mine = chains(root);
            var theirs = chains(src);
            int diffs = 0;
            foreach (var kv in mine)
            {
                Component other;
                if (!theirs.TryGetValue(kv.Key, out other)) continue;
                var a = new SerializedObject(kv.Value);
                var b = new SerializedObject(other);
                var notes = new List<string>();
                var ca = ColliderPaths(a, root.transform);
                var cb = ColliderPaths(b, src.transform);
                var lacks = cb.Where(p => !ca.Contains(p)).ToList();
                var extra = ca.Where(p => !cb.Contains(p)).ToList();
                if (lacks.Count > 0) notes.Add("lacks colliders [" + string.Join(", ", lacks.ToArray()) + "]");
                if (extra.Count > 0) notes.Add("has extra colliders [" + string.Join(", ", extra.ToArray()) + "]");
                foreach (var f in new[] { "radius", "maxAngleX", "pull", "gravity" })
                {
                    var pa = a.FindProperty(f);
                    var pbp = b.FindProperty(f);
                    if (pa == null || pbp == null) continue;
                    if (Mathf.Abs(pa.floatValue - pbp.floatValue) > 1e-4f)
                        notes.Add(f + " " + pa.floatValue.ToString("0.###") + " vs " + pbp.floatValue.ToString("0.###"));
                }
                if (notes.Count == 0) continue;
                diffs++;
                VariantsLog.Warn(Tool, "'" + root.name + "' chain '" + kv.Key + "' differs from '" + src.name + "': " + string.Join("; ", notes.ToArray()));
            }
            return diffs;
        }

        static HashSet<string> ColliderPaths(SerializedObject pb, Transform root)
        {
            var set = new HashSet<string>();
            var list = pb.FindProperty("colliders");
            if (list == null || !list.isArray) return set;
            for (int i = 0; i < list.arraySize; i++)
            {
                var c = list.GetArrayElementAtIndex(i).objectReferenceValue as Component;
                if (c == null) continue;
                set.Add(c.transform.IsChildOf(root) ? HierarchyQuery.RelativePath(c.transform, root) : "(outside the root) " + c.name);
            }
            return set;
        }
    }
}
