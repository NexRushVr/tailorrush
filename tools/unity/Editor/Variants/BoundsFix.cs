// SPDX-License-Identifier: GPL-3.0-or-later
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Repairs SkinnedMeshRenderer bounds that sit nowhere near the avatar. A skinned
    /// mesh draws from its bones but is culled with localBounds (in rootBone space);
    /// imported garments often keep bounds from the vendor's scene, metres away, so the
    /// piece pops in and out or vanishes when looked at directly.
    ///
    /// A renderer is "bad" when its bounds centre is further from the hips than the
    /// PlacementAudit limits. The fix bakes the current pose, measures the real extents
    /// in rootBone space and writes them to localBounds. Report mode changes nothing.
    /// </summary>
    public static class BoundsFix
    {
        const string Tool = "bounds";

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Report Bad Bounds", false, 81)]
        static void ReportMenu() { Run(false); }

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Fix Bad Bounds", false, 82)]
        static void FixMenu() { Run(true); }

        /// <summary>Reports (fix=false) or fixes bad bounds on every avatar root. Safe over Unity MCP.</summary>
        public static string Run(bool fix)
        {
            return Run(fix, null);
        }

        public static string Run(bool fix, string rootName)
        {
            bool ok;
            return Execute(fix, string.IsNullOrEmpty(rootName) ? null : new List<string> { rootName }, out ok);
        }

        /// <summary>-executeMethod AvatarPipeline.Variants.BoundsFix.RunBatch [-scene path] [-root "Name"]... [-fix]</summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                bool ok;
                Execute(VariantsArgs.Has("-fix"), VariantsArgs.GetAll("-root"), out ok);
                return ok;
            });
        }

        /// <summary>Fixing saves the scene when anything changed.</summary>
        static string Execute(bool fix, IList<string> names, out bool ok)
        {
            if (fix && EditorApplication.isPlayingOrWillChangePlaymode)
            {
                ok = false;
                VariantsLog.Fail(Tool, "exit play mode first");
                return "ERROR: exit play mode first";
            }
            var scene = SceneManager.GetActiveScene();
            var roots = SceneAvatars.ResolveTargets(scene, names, Tool, out ok);
            if (!ok)
            {
                VariantsLog.Fail(Tool, "unknown root name(s)");
                return "ERROR: unknown root name(s)";
            }

            VariantSpec spec = null;
            string specPath = VariantSpecIO.ResolvePath(null);
            if (System.IO.File.Exists(VariantsPaths.ToAbsolute(specPath)))
                spec = VariantSpecIO.Load(specPath, new List<string>(), new List<string>());

            int bad = 0, fixedCount = 0;
            var fixedVariants = new List<string>();
            foreach (var root in roots)
            {
                var hips = AvatarBones.Find(root, HumanBodyBones.Hips);
                if (hips == null)
                {
                    VariantsLog.Warn(Tool, "'" + root.name + "': no hips bone found; skipped");
                    continue;
                }
                foreach (var smr in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                {
                    var center = PlacementAudit.WorldBoundsCenter(smr);
                    if (!center.HasValue) continue;
                    var d = center.Value - hips.position;
                    float horizontal = new Vector2(d.x, d.z).magnitude;
                    if (horizontal <= PlacementAudit.HorizontalLimit && d.y <= PlacementAudit.AboveHipsLimit && d.y >= -PlacementAudit.BelowHipsLimit) continue;
                    bad++;

                    string path = "'" + root.name + "' '" + HierarchyQuery.RelativePath(smr.transform, root.transform) + "'";
                    Bounds real;
                    if (!MeasureLocalBounds(smr, out real))
                    {
                        VariantsLog.Warn(Tool, path + ": bounds are " + horizontal.ToString("F2") + " m from the hips but the mesh could not be baked");
                        continue;
                    }
                    VariantsLog.Info(Tool, path + ": localBounds centre " + smr.localBounds.center.ToString("F3") + " size " + smr.localBounds.size.ToString("F3")
                        + " (" + horizontal.ToString("F2") + " m from the hips) -> measured centre " + real.center.ToString("F3") + " size " + real.size.ToString("F3")
                        + " in '" + (smr.rootBone != null ? smr.rootBone.name : smr.name) + "' space" + (fix ? "" : " (report only)"));
                    if (!fix) continue;

                    var so = new SerializedObject(smr);
                    var aabb = so.FindProperty("m_AABB");
                    var centerProp = aabb == null ? null : aabb.FindPropertyRelative("m_Center");
                    var extentProp = aabb == null ? null : aabb.FindPropertyRelative("m_Extent");
                    if (centerProp != null && extentProp != null)
                    {
                        centerProp.vector3Value = real.center;
                        extentProp.vector3Value = real.extents;
                        so.ApplyModifiedPropertiesWithoutUndo();
                    }
                    else
                    {
                        smr.localBounds = real;
                    }
                    SceneAvatars.RecordPrefabChange(smr);
                    fixedCount++;
                    if (spec != null && spec.Find(root.name) != null && !fixedVariants.Contains(root.name)) fixedVariants.Add(root.name);
                }
            }
            if (fix && fixedCount > 0) VariantsBatch.SaveSceneQuietly(scene, Tool);
            foreach (var name in fixedVariants)
                VariantsLog.Warn(Tool, "'" + name + "' is a variant root; the next rebuild replaces it, so fix its source root too");
            VariantsLog.Done(new JsonOut().Str("tool", "variants.bounds").Str("scene", scene.path).Bool("fix", fix)
                .Num("roots", roots.Count).Num("bad", bad).Num("fixed", fixedCount));
            return "bounds: " + bad + " bad, " + fixedCount + " fixed" + (fix ? "" : " (report only)");
        }

        /// <summary>
        /// Real extents of the current pose in rootBone space. BakeMesh output of a
        /// skinned mesh already includes the renderer's world scale (relative to its
        /// position and rotation); a mesh without bone weights comes out in raw local space.
        /// </summary>
        internal static bool MeasureLocalBounds(SkinnedMeshRenderer smr, out Bounds bounds)
        {
            bounds = new Bounds();
            var mesh = smr.sharedMesh;
            if (mesh == null || mesh.vertexCount == 0) return false;
            var baked = new Mesh();
            try
            {
                smr.BakeMesh(baked);
                var vertices = baked.vertices;
                if (vertices.Length == 0) return false;
                bool skinned = mesh.HasVertexAttribute(VertexAttribute.BlendIndices) && smr.bones != null && smr.bones.Length > 0;
                var toWorld = skinned
                    ? Matrix4x4.TRS(smr.transform.position, smr.transform.rotation, Vector3.one)
                    : smr.transform.localToWorldMatrix;
                var space = smr.rootBone != null ? smr.rootBone : smr.transform;
                var toSpace = space.worldToLocalMatrix * toWorld;
                var min = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
                var max = new Vector3(float.MinValue, float.MinValue, float.MinValue);
                for (int i = 0; i < vertices.Length; i++)
                {
                    var p = toSpace.MultiplyPoint3x4(vertices[i]);
                    min = Vector3.Min(min, p);
                    max = Vector3.Max(max, p);
                }
                bounds = new Bounds((min + max) * 0.5f, max - min);
                return true;
            }
            finally
            {
                Object.DestroyImmediate(baked);
            }
        }
    }
}
