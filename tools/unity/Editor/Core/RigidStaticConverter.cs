// SPDX-License-Identifier: GPL-3.0-or-later
using System.Collections.Generic;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Converts RIGID SkinnedMeshRenderers (accessories whose every vertex
    /// follows one bone: rings, horns, badges, glasses) into static
    /// MeshFilter+MeshRenderer GameObjects parented under that bone.
    ///
    /// Why: VRChat's Good rank allows only 2 Skinned Mesh Renderers
    /// avatar-wide but 8 Basic Mesh Renderers. A rigid piece (every vertex
    /// weighted 1.0 to a single bone) renders identically as a plain
    /// MeshRenderer bone-parented under that bone: it skips per-frame
    /// skinning and counts against the much laxer Basic Mesh cap.
    ///
    /// Not part of Run From Args; call it from a script (e.g. Unity MCP
    /// execute_code) after the outfit is attached and its materials bound.
    ///
    /// Math: linear blend skinning with a single full-weight influence is
    ///     worldVertex = bone.localToWorldMatrix * bindposes[boneIndex] * v
    /// while a child of `bone` renders at
    ///     worldVertex = bone.localToWorldMatrix * childLocalMatrix * v
    /// so the replacement's LOCAL matrix must equal bindposes[boneIndex] —
    /// we decompose that matrix directly into local TRS.
    ///
    /// The shared FBX Mesh asset is reused as-is through the MeshFilter
    /// (skin data on a Mesh is simply ignored by MeshRenderer); the asset on
    /// disk is never modified.
    ///
    /// Order: run AFTER MaterialBinder (the new MeshRenderer copies the
    /// already-bound sharedMaterials) and BEFORE OutfitWirer.AddVRCFuryToggle
    /// (converted pieces live under avatar bones, OUTSIDE the outfit GO, so
    /// the caller must pass the returned list to the toggle wiring as
    /// extraTargets).
    /// </summary>
    public static class RigidStaticConverter
    {
        // Influences below this weight are treated as authoring noise.
        const float WEIGHT_EPS = 1e-4f;
        // Bindpose matrices whose elements differ less than this are equal.
        const float MATRIX_EPS = 1e-5f;

        /// <summary>
        /// Convert every truly-rigid SkinnedMeshRenderer under `outfit` to a
        /// static MeshFilter+MeshRenderer parented under its single bone
        /// (falling back to `anchorBoneName` looked up on the avatar when the
        /// SMR's bone reference is missing). Non-rigid pieces are left
        /// untouched and logged. Returns the newly created GameObjects.
        /// </summary>
        public static List<GameObject> Convert(GameObject avatar, GameObject outfit, string anchorBoneName)
        {
            var converted = new List<GameObject>();
            if (avatar == null || outfit == null)
            {
                Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: avatar or outfit is null - nothing to convert");
                return converted;
            }

            var smrs = outfit.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true);
            int skipped = 0;
            foreach (var smr in smrs)
            {
                if (smr == null) continue; // destroyed along with an earlier piece

                var mesh = smr.sharedMesh;
                if (mesh == null)
                {
                    Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: '{smr.name}' has no sharedMesh - skipping");
                    skipped++;
                    continue;
                }

                if (!TryGetSingleBoneIndex(smr, mesh, out int boneIndex, out string reason))
                {
                    Debug.LogWarning(
                        $"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: '{smr.name}' is not rigid " +
                        $"({reason}) - leaving as SkinnedMeshRenderer");
                    skipped++;
                    continue;
                }

                // Parent bone: smr.bones[boneIndex] already points at an
                // AVATAR transform (RebindSkinnedMeshes ran in AttachOutfit
                // and the nested armature copy is gone). Fall back to the
                // caller-supplied anchor bone looked up by name.
                var bones = smr.bones;
                Transform bone = boneIndex < bones.Length ? bones[boneIndex] : null;
                if (bone == null)
                {
                    bone = FindAvatarBone(avatar, outfit, anchorBoneName);
                    if (bone != null)
                        Debug.Log(
                            $"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: '{smr.name}' bones[{boneIndex}] " +
                            $"was null - fell back to anchor bone '{bone.name}'");
                }
                if (bone == null)
                {
                    Debug.LogWarning(
                        $"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: '{smr.name}' has no resolvable " +
                        $"parent bone (bones[{boneIndex}] null, anchor '{anchorBoneName}' not found) - skipping");
                    skipped++;
                    continue;
                }

                var srcGo = smr.gameObject;

                // Idempotent re-runs: a prior rigid conversion left a static
                // piece with this exact name under an avatar bone; purge it
                // so re-fits don't stack duplicates.
                int stale = PurgeStaleStatics(avatar, outfit, srcGo.name, converted);
                if (stale > 0)
                    Debug.Log(
                        $"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: purged {stale} stale static " +
                        $"piece(s) named '{srcGo.name}' from a prior run");

                // Since the parent IS the bone, the local matrix is exactly
                // the bindpose — decompose it directly.
                Matrix4x4 local = mesh.bindposes[boneIndex];

                var go = new GameObject(srcGo.name);
                go.layer = srcGo.layer;
                go.transform.SetParent(bone, worldPositionStays: false);
                go.transform.localPosition = (Vector3)local.GetColumn(3);
                go.transform.localRotation = local.rotation;
                go.transform.localScale = local.lossyScale;
                go.SetActive(srcGo.activeSelf);

                var mf = go.AddComponent<MeshFilter>();
                mf.sharedMesh = mesh; // shared FBX asset, reused as-is

                var mr = go.AddComponent<MeshRenderer>();
                mr.sharedMaterials = smr.sharedMaterials;
                mr.shadowCastingMode = smr.shadowCastingMode;
                mr.receiveShadows = smr.receiveShadows;
                mr.lightProbeUsage = smr.lightProbeUsage;
                mr.reflectionProbeUsage = smr.reflectionProbeUsage;
                // Keep the probe anchor unless it points into the GO we are
                // about to destroy (it would become a dangling reference).
                mr.probeAnchor =
                    smr.probeAnchor != null && smr.probeAnchor.IsChildOf(srcGo.transform)
                        ? null : smr.probeAnchor;
                mr.motionVectorGenerationMode = smr.motionVectorGenerationMode;
                mr.allowOcclusionWhenDynamic = smr.allowOcclusionWhenDynamic;
                mr.enabled = smr.enabled;

                Debug.Log(
                    $"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: '{go.name}' -> static MeshRenderer " +
                    $"under bone '{bone.name}' (verts={mesh.vertexCount}, boneIndex={boneIndex}, " +
                    $"mats={smr.sharedMaterials.Length})");

                // Drop the now-redundant skinned source.
                if (srcGo.transform == outfit.transform)
                {
                    // The SMR sits on the outfit ROOT - keep that GO alive
                    // (it is the parent-toggle target); remove the component.
                    Object.DestroyImmediate(smr);
                    Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter:   removed SMR component from outfit root (GO kept)");
                }
                else
                {
                    // Children are atypical (rigid pieces usually export flat)
                    // but move any up a level first so sibling pieces or
                    // other content nested by the exporter survive.
                    while (srcGo.transform.childCount > 0)
                    {
                        var child = srcGo.transform.GetChild(0);
                        child.SetParent(srcGo.transform.parent, worldPositionStays: true);
                        Debug.Log(
                            $"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter:   moved child '{child.name}' " +
                            $"up before destroying '{srcGo.name}'");
                    }
                    Object.DestroyImmediate(srcGo);
                }

                converted.Add(go);
            }

            Debug.Log(
                $"{OutfitPipeline.SENTINEL_PREFIX} RigidStaticConverter: converted {converted.Count} piece(s) " +
                $"to static MeshRenderers, skipped {skipped}");
            return converted;
        }

        /// <summary>
        /// True when every vertex of the mesh is effectively driven by ONE
        /// bone transform: either a single bone index is referenced by all
        /// nonzero weights, or several indices are referenced but they all
        /// map to the same Transform with matching bindposes (possible after
        /// the rebind's fallback-to-ancestor pass). Outputs the index whose
        /// bindpose places the static replacement.
        /// </summary>
        static bool TryGetSingleBoneIndex(SkinnedMeshRenderer smr, Mesh mesh, out int boneIndex, out string reason)
        {
            boneIndex = -1;
            reason = "";

            var weights = mesh.boneWeights;
            if (weights == null || weights.Length == 0)
            {
                reason = "mesh has no bone weights";
                return false;
            }

            // Collect every bone index that actually influences a vertex.
            var referenced = new HashSet<int>();
            foreach (var bw in weights)
            {
                if (bw.weight0 > WEIGHT_EPS) referenced.Add(bw.boneIndex0);
                if (bw.weight1 > WEIGHT_EPS) referenced.Add(bw.boneIndex1);
                if (bw.weight2 > WEIGHT_EPS) referenced.Add(bw.boneIndex2);
                if (bw.weight3 > WEIGHT_EPS) referenced.Add(bw.boneIndex3);
            }
            if (referenced.Count == 0)
            {
                reason = "all bone weights are zero";
                return false;
            }

            var bones = smr.bones;
            var bindposes = mesh.bindposes;
            Transform firstBone = null;
            int firstIndex = -1;
            foreach (var idx in referenced)
            {
                if (idx < 0 || idx >= bones.Length || idx >= bindposes.Length)
                {
                    reason = $"bone index {idx} out of range (bones={bones.Length}, bindposes={bindposes.Length})";
                    return false;
                }
                if (firstIndex < 0)
                {
                    firstIndex = idx;
                    firstBone = bones[idx];
                    continue;
                }
                if (bones[idx] != firstBone)
                {
                    reason = $"vertices are weighted to more than one bone ({referenced.Count} indices)";
                    return false;
                }
                if (!ApproximatelyEqual(bindposes[idx], bindposes[firstIndex]))
                {
                    reason = $"indices {firstIndex} and {idx} map to the same bone but bindposes differ";
                    return false;
                }
            }

            boneIndex = firstIndex;
            return true;
        }

        /// <summary>
        /// Destroy leftover static pieces from a PRIOR rigid conversion of
        /// the same asset: same name, MeshFilter+MeshRenderer, somewhere in
        /// the avatar but outside the freshly-attached outfit. `keep`
        /// protects GameObjects created earlier in THIS run.
        /// </summary>
        static int PurgeStaleStatics(GameObject avatar, GameObject outfit, string pieceName, List<GameObject> keep)
        {
            int purged = 0;
            foreach (var t in avatar.GetComponentsInChildren<Transform>(includeInactive: true))
            {
                if (t == null) continue; // destroyed earlier in this loop
                if (t.name != pieceName) continue;
                if (t.IsChildOf(outfit.transform)) continue;
                var go = t.gameObject;
                if (keep.Contains(go)) continue;
                if (go.GetComponent<MeshFilter>() == null || go.GetComponent<MeshRenderer>() == null) continue;
                Object.DestroyImmediate(go);
                purged++;
            }
            return purged;
        }

        /// <summary>First avatar transform named `boneName`, excluding the
        /// outfit subtree (mirrors the rebind's bone-lookup convention).</summary>
        static Transform FindAvatarBone(GameObject avatar, GameObject outfit, string boneName)
        {
            if (string.IsNullOrEmpty(boneName)) return null;
            foreach (var t in avatar.GetComponentsInChildren<Transform>(includeInactive: true))
            {
                if (t.IsChildOf(outfit.transform)) continue;
                if (t.name == boneName) return t;
            }
            return null;
        }

        static bool ApproximatelyEqual(Matrix4x4 a, Matrix4x4 b)
        {
            for (int i = 0; i < 16; i++)
            {
                if (Mathf.Abs(a[i] - b[i]) > MATRIX_EPS) return false;
            }
            return true;
        }
    }
}
