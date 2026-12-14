// SPDX-License-Identifier: GPL-3.0-or-later
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Report-only check for pieces that sit in the wrong place. A skinned mesh follows
    /// its bones, so a wrong parent object is harmless; what really displaces a piece is:
    ///   * render bounds far from the hips (the piece is culled when you look at it,
    ///     or it lives metres away)
    ///   * null bone slots (vertices pinned at the bind pose, they stretch in motion)
    ///   * bones that resolve outside this avatar root
    ///   * a null rootBone
    ///   * a static MeshRenderer whose mesh sits far from the bone it hangs under
    /// Inactive pieces are included. Bounds are taken from the serialized localBounds /
    /// mesh bounds, so inactive objects are measured the same way the culler sees them.
    /// </summary>
    public static class PlacementAudit
    {
        const string Tool = "placement";
        public const float HorizontalLimit = 0.6f;
        public const float AboveHipsLimit = 1.2f;
        public const float BelowHipsLimit = 1.4f;
        public const float StaticMeshToParentLimit = 1.0f;

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Placement Audit", false, 80)]
        static void Menu() { Run(); }

        /// <summary>Audits every avatar root in the open scene. Safe over Unity MCP.</summary>
        public static string Run()
        {
            return Run(null);
        }

        /// <summary>Audits one root (null = all roots).</summary>
        public static string Run(string rootName)
        {
            bool ok;
            return Audit(string.IsNullOrEmpty(rootName) ? null : new List<string> { rootName }, out ok);
        }

        /// <summary>-executeMethod AvatarPipeline.Variants.PlacementAudit.RunBatch [-scene path] [-root "Name"]...</summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                bool ok;
                Audit(VariantsArgs.GetAll("-root"), out ok);
                return ok;
            });
        }

        static string Audit(IList<string> names, out bool ok)
        {
            var scene = SceneManager.GetActiveScene();
            var roots = SceneAvatars.ResolveTargets(scene, names, Tool, out ok);
            if (!ok)
            {
                VariantsLog.Fail(Tool, "unknown root name(s)");
                return "ERROR: unknown root name(s)";
            }
            int problems = 0;
            foreach (var root in roots) problems += AuditRoot(root);

            VariantsLog.Done(new JsonOut().Str("tool", "variants.placement").Str("scene", scene.path)
                .Num("roots", roots.Count).Num("problems", problems));
            return "placement: " + roots.Count + " root(s), " + problems + " renderer(s) with problems";
        }

        static int AuditRoot(GameObject root)
        {
            string head = "'" + root.name + "' [" + SceneAvatars.IdLabel(root) + "]";
            var hips = AvatarBones.Find(root, HumanBodyBones.Hips);
            if (hips == null) VariantsLog.Warn(Tool, head + ": no hips bone found; distance checks skipped");
            var owned = new HashSet<Transform>(root.GetComponentsInChildren<Transform>(true));
            int problems = 0;

            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                var findings = new List<string>();
                var smr = r as SkinnedMeshRenderer;
                Vector3? center = WorldBoundsCenter(r);

                if (hips != null && center.HasValue)
                {
                    var d = center.Value - hips.position;
                    float horizontal = new Vector2(d.x, d.z).magnitude;
                    if (horizontal > HorizontalLimit || d.y > AboveHipsLimit || d.y < -BelowHipsLimit)
                        findings.Add("bounds centre far from hips (horizontal " + horizontal.ToString("F2") + " m, vertical " + d.y.ToString("F2") + " m)");
                }

                if (smr != null && smr.sharedMesh != null)
                {
                    var bones = smr.bones ?? new Transform[0];
                    int nulls = 0, foreign = 0;
                    foreach (var b in bones)
                    {
                        if (b == null) nulls++;
                        else if (!owned.Contains(b)) foreign++;
                    }
                    if (nulls > 0) findings.Add(nulls + " null bone slot(s) of " + bones.Length);
                    if (foreign > 0) findings.Add(foreign + " bone(s) outside this avatar root");
                    if (smr.rootBone == null && bones.Length > 0) findings.Add("rootBone is null (culling bounds are wrong)");
                }
                else if (smr == null && center.HasValue && r.transform.parent != null)
                {
                    float toParent = (center.Value - r.transform.parent.position).magnitude;
                    if (toParent > StaticMeshToParentLimit)
                        findings.Add("static mesh sits " + toParent.ToString("F2") + " m from its parent '" + r.transform.parent.name + "'");
                }

                if (findings.Count == 0) continue;
                problems++;
                VariantsLog.Warn(Tool, head + " '" + HierarchyQuery.RelativePath(r.transform, root.transform) + "' (" + r.GetType().Name
                    + ", active " + (r.gameObject.activeInHierarchy ? "yes" : "no") + "): " + string.Join("; ", findings.ToArray()));
            }
            VariantsLog.Info(Tool, head + ": " + problems + " renderer(s) with problems" + (hips != null ? " (hips '" + hips.name + "')" : ""));
            return problems;
        }

        /// <summary>World centre of the bounds the culler uses; null when there is no mesh.</summary>
        internal static Vector3? WorldBoundsCenter(Renderer r)
        {
            var smr = r as SkinnedMeshRenderer;
            if (smr != null)
            {
                if (smr.sharedMesh == null) return null;
                var space = smr.rootBone != null ? smr.rootBone : smr.transform;
                return space.localToWorldMatrix.MultiplyPoint3x4(smr.localBounds.center);
            }
            var filter = r.GetComponent<MeshFilter>();
            if (filter == null || filter.sharedMesh == null) return null;
            return r.transform.localToWorldMatrix.MultiplyPoint3x4(filter.sharedMesh.bounds.center);
        }
    }
}
