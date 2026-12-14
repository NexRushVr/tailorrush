// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline
{
    /// <summary>
    /// Finds avatar roots (GameObjects carrying a VRCAvatarDescriptor) and picks
    /// the one a tool should act on. Every tool resolves its avatar here, so a
    /// scene with several roots (an in-place project holding a base avatar and
    /// derived roots like "MyAvatar [Quest]") never gets the wrong one silently.
    ///
    /// Resolution order (Resolve / Require):
    ///   1. An explicit root name (args file avatar_root_name, or a caller
    ///      parameter). It must match exactly one root.
    ///   2. Menu calls only (allowSelection): the root that contains the
    ///      current Selection.
    ///   3. The only root in the scene.
    ///   4. Otherwise fail, listing the candidates. Never "first one wins".
    ///
    /// The descriptor type is resolved by reflection like everywhere else, so
    /// this compiles without the VRChat SDK.
    /// </summary>
    public static class AvatarRoots
    {
        public const string DESCRIPTOR_TYPE = "VRC.SDK3.Avatars.Components.VRCAvatarDescriptor";

        // Resolved once per domain (a domain reload clears it).
        static Type _descriptorType;

        static Type DescriptorType()
        {
            if (_descriptorType == null) _descriptorType = VrcReflection.FindType(DESCRIPTOR_TYPE);
            return _descriptorType;
        }

        /// <summary>
        /// Every GameObject in <paramref name="scene"/> that carries a
        /// VRCAvatarDescriptor (inactive ones included), in hierarchy order.
        /// Empty when the scene is invalid or the SDK isn't loaded.
        /// </summary>
        public static List<GameObject> FindAll(Scene scene)
        {
            var result = new List<GameObject>();
            var descriptorType = DescriptorType();
            if (descriptorType == null || !scene.IsValid() || !scene.isLoaded) return result;
            foreach (var root in scene.GetRootGameObjects())
            {
                foreach (var c in root.GetComponentsInChildren(descriptorType, includeInactive: true))
                {
                    if (c == null) continue;
                    var go = c.gameObject;
                    if (!result.Contains(go)) result.Add(go);
                }
            }
            return result;
        }

        public static List<GameObject> FindAllInActiveScene()
        {
            return FindAll(SceneManager.GetActiveScene());
        }

        /// <summary>
        /// The nearest ancestor (or self) carrying a VRCAvatarDescriptor, or null.
        /// </summary>
        public static GameObject OwningRoot(Transform t)
        {
            var descriptorType = DescriptorType();
            if (descriptorType == null) return null;
            for (var cur = t; cur != null; cur = cur.parent)
            {
                if (cur.GetComponent(descriptorType) != null) return cur.gameObject;
            }
            return null;
        }

        /// <summary>
        /// Resolve the avatar root to act on in <paramref name="scene"/>.
        /// Returns null and a human-readable <paramref name="error"/> when
        /// nothing or more than one root qualifies.
        /// </summary>
        public static GameObject Resolve(Scene scene, string rootName, bool allowSelection, out string error)
        {
            error = null;
            if (DescriptorType() == null)
            {
                error = "VRCAvatarDescriptor type not found (is the VRChat Avatars SDK installed?)";
                return null;
            }
            var roots = FindAll(scene);
            string sceneLabel = scene.IsValid() ? (string.IsNullOrEmpty(scene.path) ? scene.name : scene.path) : "<no scene>";

            if (!string.IsNullOrEmpty(rootName))
            {
                var named = roots.Where(r => r.name == rootName).ToList();
                if (named.Count == 1) return named[0];
                error = named.Count == 0
                    ? $"no avatar root named '{rootName}' in scene '{sceneLabel}'. Candidates: {Describe(roots)}"
                    : $"{named.Count} avatar roots are named '{rootName}' in scene '{sceneLabel}'; rename one so the name is unique";
                return null;
            }

            if (allowSelection && Selection.activeGameObject != null)
            {
                var owner = OwningRoot(Selection.activeGameObject.transform);
                if (owner != null && roots.Contains(owner)) return owner;
            }

            if (roots.Count == 1) return roots[0];

            error = roots.Count == 0
                ? $"no GameObject with a VRCAvatarDescriptor in scene '{sceneLabel}'"
                : $"{roots.Count} avatar roots in scene '{sceneLabel}' and none was named. " +
                  (allowSelection
                      ? "Select the avatar root (or anything under it) and run again. "
                      : "Set avatar_root_name in the args file. ") +
                  $"Candidates: {Describe(roots)}";
            return null;
        }

        /// <summary>Resolve in the active scene or throw with the resolver's message.</summary>
        public static GameObject Require(string rootName, bool allowSelection)
        {
            return Require(SceneManager.GetActiveScene(), rootName, allowSelection);
        }

        /// <summary>Resolve in <paramref name="scene"/> or throw with the resolver's message.</summary>
        public static GameObject Require(Scene scene, string rootName, bool allowSelection)
        {
            var go = Resolve(scene, rootName, allowSelection, out var error);
            if (go == null) throw new Exception(error);
            return go;
        }

        /// <summary>"'A', 'B [Quest]'" style list for error messages.</summary>
        public static string Describe(IEnumerable<GameObject> roots)
        {
            var names = roots.Where(r => r != null).Select(r => $"'{r.name}'").ToList();
            return names.Count == 0 ? "(none)" : string.Join(", ", names);
        }
    }
}
