// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Reflection;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Shared reflection helpers for the Avatar Pipeline editor scripts.
    /// VRChat SDK and VRCFury types are looked up by full name across all
    /// loaded assemblies, so these scripts never hard-reference those
    /// assemblies and still compile when a package is briefly missing.
    /// </summary>
    internal static class VrcReflection
    {
        const BindingFlags INSTANCE = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;

        public static Type FindType(string fullName)
        {
            if (string.IsNullOrEmpty(fullName)) return null;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                var t = asm.GetType(fullName);
                if (t != null) return t;
            }
            return null;
        }

        /// <summary>
        /// Point a freshly created VRCFury action at a renderer, using the field
        /// the installed VRCFury builder actually reads. Returns false (and
        /// field = null) when no usable field exists; the caller must treat
        /// that as a failed action instead of adding it.
        ///
        /// Checked against com.vrcfury.vrcfury 1.1426.0:
        ///   - MaterialPropertyAction has `[Obsolete] Renderer renderer` and
        ///     `GameObject renderer2`. MaterialPropertyActionBuilder only reads
        ///     renderer2. The renderer -> renderer2 migration lives in
        ///     Upgrade(fromVersion &lt; 1), and a script-created action is
        ///     serialized at the latest version (IUpgradeableOnBeforeSerialize),
        ///     so that migration never runs for it. Writing the obsolete field
        ///     "succeeds" and leaves renderer2 null: the toggle animates nothing.
        ///     renderer2 is a GameObject, so it gets renderer.gameObject.
        ///   - MaterialAction (material swap) has a live `Renderer renderer`
        ///     (its obsolete field is `obj`) and no renderer2;
        ///     MaterialSwapActionBuilder reads renderer.
        /// Obsolete fields are never written. The value is read back so a
        /// silent type mismatch surfaces as a failure.
        /// </summary>
        public static bool AssignRendererTarget(object action, Renderer renderer, out string field)
        {
            field = null;
            if (action == null || renderer == null) return false;
            var type = action.GetType();

            foreach (var name in new[] { "renderer2", "renderer" })
            {
                var f = type.GetField(name, INSTANCE);
                if (f == null || f.IsDefined(typeof(ObsoleteAttribute), inherit: false)) continue;

                object value = null;
                if (typeof(GameObject).IsAssignableFrom(f.FieldType))
                    value = renderer.gameObject;
                else if (f.FieldType.IsInstanceOfType(renderer))
                    value = renderer;
                if (value == null) continue;

                try { f.SetValue(action, value); }
                catch { continue; }

                if (f.GetValue(action) is UnityEngine.Object stored && stored != null)
                {
                    field = name;
                    return true;
                }
            }
            return false;
        }
    }
}
