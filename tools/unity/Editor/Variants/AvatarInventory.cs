// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Writes a JSON inventory per avatar root to Library/AvatarPipeline/inventory/&lt;root&gt;.json:
    /// every renderer (inactive included) with triangles, bones and material slots
    /// (shader, lock state), PhysBones, contacts, constraints and VRCFury toggles.
    /// Useful for planning drop lists and budgets, and for reading an avatar without
    /// clicking through the hierarchy. Never modifies the scene.
    /// </summary>
    public static class AvatarInventory
    {
        const string Tool = "inventory";

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Avatar Inventory", false, 84)]
        static void Menu() { Dump(); }

        /// <summary>Inventories every avatar root in the open scene. Safe over Unity MCP.</summary>
        public static string Dump()
        {
            return Dump(null);
        }

        public static string Dump(string rootName)
        {
            bool ok;
            return Execute(string.IsNullOrEmpty(rootName) ? null : new List<string> { rootName }, out ok);
        }

        /// <summary>-executeMethod AvatarPipeline.Variants.AvatarInventory.RunBatch [-scene path] [-root "Name"]...</summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                bool ok;
                Execute(VariantsArgs.GetAll("-root"), out ok);
                return ok;
            });
        }

        static string Execute(IList<string> names, out bool ok)
        {
            var scene = SceneManager.GetActiveScene();
            var roots = SceneAvatars.ResolveTargets(scene, names, Tool, out ok);
            if (!ok)
            {
                VariantsLog.Fail(Tool, "unknown root name(s)");
                return "ERROR: unknown root name(s)";
            }

            VariantSpec spec = null;
            string specPath = VariantSpecIO.ResolvePath(null);
            if (File.Exists(VariantsPaths.ToAbsolute(specPath)))
                spec = VariantSpecIO.Load(specPath, new List<string>(), new List<string>());

            string dir = VariantsPaths.LibraryDir("inventory");
            var files = new List<string>();
            foreach (var root in roots)
            {
                var report = Build(root, scene, spec);
                string file = Path.Combine(dir, VariantsPaths.SanitizeName(root.name) + ".json");
                File.WriteAllText(file, JsonUtility.ToJson(report, true) + "\n");
                string rel = VariantsPaths.ToProjectRelative(file) ?? file;
                files.Add(rel);
                VariantsLog.Info(Tool, "'" + root.name + "' [" + (report.blueprint_id == "" ? "NEW" : report.blueprint_id) + "] " + report.role
                    + ": " + report.triangles + " tris, " + report.renderer_count + " renderers (" + report.skinned_mesh_count + " skinned), "
                    + report.material_slots + " material slots, " + report.unique_bones + " bones, " + report.physbone_count + " PhysBones ("
                    + report.physbone_transforms_approx + " transforms approx), " + report.contact_count + " contacts, "
                    + report.vrcfury_toggles.Length + " VRCFury toggles -> " + rel);
            }
            VariantsLog.Done(new JsonOut().Str("tool", "variants.inventory").Str("scene", scene.path).Strs("files", files));
            return "inventory: " + files.Count + " file(s) in " + (VariantsPaths.ToProjectRelative(dir) ?? dir);
        }

        static InventoryReport Build(GameObject root, Scene scene, VariantSpec spec)
        {
            var counts = AvatarCounts.Compute(root);
            string id = SceneAvatars.GetBlueprintId(root);
            var report = new InventoryReport
            {
                generated_utc = DateTime.UtcNow.ToString("u"),
                scene = scene.path,
                root = root.name,
                active = root.activeSelf,
                blueprint_id = id,
                role = spec == null ? "unmanaged" : root.name == spec.main_root ? "main" : spec.Find(root.name) != null ? "variant" : "unmanaged",
                position = root.transform.position,
                triangles = counts.Triangles,
                renderer_count = counts.Renderers,
                skinned_mesh_count = counts.SkinnedMeshes,
                mesh_renderer_count = counts.MeshRenderers,
                material_slots = counts.MaterialSlots,
                unique_bones = counts.UniqueBones,
                null_bone_slots = counts.NullBoneSlots,
                physbone_count = counts.PhysBones,
                physbone_transforms_approx = counts.PhysBoneTransforms,
                physbone_collider_count = counts.PhysBoneColliders,
                contact_count = counts.Contacts,
                constraint_count = counts.Constraints
            };

            var renderers = new List<InventoryRenderer>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                var smr = r as SkinnedMeshRenderer;
                var mesh = AvatarCounts.MeshOf(r);
                var item = new InventoryRenderer
                {
                    path = HierarchyQuery.RelativePath(r.transform, root.transform),
                    type = r.GetType().Name,
                    active_in_hierarchy = r.gameObject.activeInHierarchy,
                    enabled = r.enabled,
                    triangles = AvatarCounts.CountTriangles(mesh),
                    vertices = mesh == null ? 0 : mesh.vertexCount,
                    blendshapes = mesh == null ? 0 : mesh.blendShapeCount,
                    mesh = mesh == null ? "" : mesh.name
                };
                if (smr != null)
                {
                    var bones = smr.bones ?? new Transform[0];
                    item.bones = bones.Length;
                    foreach (var b in bones) if (b == null) item.null_bones++;
                    item.root_bone = smr.rootBone == null ? "" : HierarchyQuery.RelativePath(smr.rootBone, root.transform);
                }
                var slots = new List<InventorySlot>();
                var mats = r.sharedMaterials;
                for (int i = 0; i < mats.Length; i++)
                {
                    var m = mats[i];
                    slots.Add(new InventorySlot
                    {
                        index = i,
                        material = m == null ? "" : m.name,
                        asset_path = m == null ? "" : AssetDatabase.GetAssetPath(m),
                        shader = m == null || m.shader == null ? "" : m.shader.name,
                        locked = PoiyomiLock.IsLocked(m)
                    });
                }
                item.slots = slots.ToArray();
                renderers.Add(item);
            }
            report.renderers = renderers.ToArray();

            var physbones = new List<InventoryPhysBone>();
            var contacts = new List<InventoryContact>();
            foreach (var c in root.GetComponentsInChildren<Component>(true))
            {
                if (c == null) continue;
                string typeName = c.GetType().Name;
                if (typeName == "VRCPhysBone")
                {
                    int ignored, colliders;
                    Transform chainRoot;
                    int transforms = AvatarCounts.MeasurePhysBone(c, out ignored, out colliders, out chainRoot);
                    physbones.Add(new InventoryPhysBone
                    {
                        path = HierarchyQuery.RelativePath(c.transform, root.transform),
                        root_transform = chainRoot == null ? "" : HierarchyQuery.RelativePath(chainRoot, root.transform),
                        transforms_approx = transforms,
                        ignored = ignored,
                        colliders = colliders
                    });
                }
                else if (typeName == "VRCContactSender" || typeName == "VRCContactReceiver")
                {
                    var so = new SerializedObject(c);
                    var parameter = so.FindProperty("parameter");
                    contacts.Add(new InventoryContact
                    {
                        path = HierarchyQuery.RelativePath(c.transform, root.transform),
                        type = typeName,
                        parameter = parameter != null && parameter.propertyType == SerializedPropertyType.String ? parameter.stringValue : ""
                    });
                }
            }
            report.physbones = physbones.ToArray();
            report.contacts = contacts.ToArray();

            var toggles = new List<InventoryToggle>();
            foreach (var c in VrcFuryToggles.All(root))
            {
                var so = new SerializedObject(c);
                var content = VrcFuryToggles.ToggleContent(so);
                if (content == null) continue;
                toggles.Add(new InventoryToggle
                {
                    menu_path = StringOf(content, "name"),
                    host = HierarchyQuery.RelativePath(c.transform, root.transform),
                    saved = BoolOf(content, "saved"),
                    default_on = BoolOf(content, "defaultOn"),
                    slider = BoolOf(content, "slider"),
                    global_parameter = BoolOf(content, "useGlobalParam") ? StringOf(content, "globalParam") : ""
                });
            }
            report.vrcfury_toggles = toggles.ToArray();
            return report;
        }

        static string StringOf(SerializedProperty parent, string name)
        {
            var p = parent.FindPropertyRelative(name);
            return p != null && p.propertyType == SerializedPropertyType.String ? p.stringValue : "";
        }

        static bool BoolOf(SerializedProperty parent, string name)
        {
            var p = parent.FindPropertyRelative(name);
            return p != null && p.propertyType == SerializedPropertyType.Boolean && p.boolValue;
        }

        [Serializable]
        public class InventoryReport
        {
            public string tool = "variants.inventory";
            public string generated_utc = "";
            public string scene = "";
            public string root = "";
            public bool active;
            public string blueprint_id = "";
            public string role = "";
            public Vector3 position;
            public long triangles;
            public int renderer_count;
            public int skinned_mesh_count;
            public int mesh_renderer_count;
            public int material_slots;
            public int unique_bones;
            public int null_bone_slots;
            public int physbone_count;
            public int physbone_transforms_approx;
            public int physbone_collider_count;
            public int contact_count;
            public int constraint_count;
            public InventoryRenderer[] renderers = new InventoryRenderer[0];
            public InventoryPhysBone[] physbones = new InventoryPhysBone[0];
            public InventoryContact[] contacts = new InventoryContact[0];
            public InventoryToggle[] vrcfury_toggles = new InventoryToggle[0];
        }

        [Serializable]
        public class InventoryRenderer
        {
            public string path = "";
            public string type = "";
            public bool active_in_hierarchy;
            public bool enabled;
            public long triangles;
            public int vertices;
            public int blendshapes;
            public int bones;
            public int null_bones;
            public string root_bone = "";
            public string mesh = "";
            public InventorySlot[] slots = new InventorySlot[0];
        }

        [Serializable]
        public class InventorySlot
        {
            public int index;
            public string material = "";
            public string asset_path = "";
            public string shader = "";
            public bool locked;
        }

        [Serializable]
        public class InventoryPhysBone
        {
            public string path = "";
            public string root_transform = "";
            public int transforms_approx;
            public int ignored;
            public int colliders;
        }

        [Serializable]
        public class InventoryContact
        {
            public string path = "";
            public string type = "";
            public string parameter = "";
        }

        [Serializable]
        public class InventoryToggle
        {
            public string menu_path = "";
            public string host = "";
            public bool saved;
            public bool default_on;
            public bool slider;
            public string global_parameter = "";
        }
    }

    /// <summary>Raw scene counts shared by the inventory and the stats fallback.</summary>
    internal sealed class AvatarCounts
    {
        public long Triangles;
        public int Renderers, SkinnedMeshes, MeshRenderers, MaterialSlots, UniqueBones, NullBoneSlots;
        public int PhysBones, PhysBoneTransforms, PhysBoneColliders, Contacts, Constraints;

        public static AvatarCounts Compute(GameObject root)
        {
            var counts = new AvatarCounts();
            var bones = new HashSet<Transform>();
            var colliders = new HashSet<UnityEngine.Object>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                var mesh = MeshOf(r);
                if (mesh == null) continue;
                counts.Renderers++;
                counts.Triangles += CountTriangles(mesh);
                counts.MaterialSlots += r.sharedMaterials.Length;
                var smr = r as SkinnedMeshRenderer;
                if (smr == null)
                {
                    counts.MeshRenderers++;
                    continue;
                }
                counts.SkinnedMeshes++;
                foreach (var b in smr.bones ?? new Transform[0])
                {
                    if (b == null) counts.NullBoneSlots++;
                    else bones.Add(b);
                }
            }
            counts.UniqueBones = bones.Count;

            foreach (var c in root.GetComponentsInChildren<Component>(true))
            {
                if (c == null) continue;
                string typeName = c.GetType().Name;
                if (typeName == "VRCPhysBone")
                {
                    counts.PhysBones++;
                    int ignored, pbColliders;
                    Transform chainRoot;
                    counts.PhysBoneTransforms += MeasurePhysBone(c, out ignored, out pbColliders, out chainRoot);
                    var so = new SerializedObject(c);
                    var list = so.FindProperty("colliders");
                    if (list != null && list.isArray)
                        for (int i = 0; i < list.arraySize; i++)
                        {
                            var o = list.GetArrayElementAtIndex(i).objectReferenceValue;
                            if (o != null) colliders.Add(o);
                        }
                }
                else if (typeName == "VRCContactSender" || typeName == "VRCContactReceiver")
                {
                    counts.Contacts++;
                }
                else if (c is UnityEngine.Animations.IConstraint || (typeName.StartsWith("VRC", StringComparison.Ordinal) && typeName.EndsWith("Constraint", StringComparison.Ordinal)))
                {
                    counts.Constraints++;
                }
            }
            counts.PhysBoneColliders = colliders.Count;
            return counts;
        }

        public static Mesh MeshOf(Renderer r)
        {
            var smr = r as SkinnedMeshRenderer;
            if (smr != null) return smr.sharedMesh;
            var filter = r.GetComponent<MeshFilter>();
            return filter == null ? null : filter.sharedMesh;
        }

        public static long CountTriangles(Mesh mesh)
        {
            if (mesh == null) return 0;
            long tris = 0;
            for (int i = 0; i < mesh.subMeshCount; i++)
                if (mesh.GetTopology(i) == MeshTopology.Triangles) tris += (long)(mesh.GetIndexCount(i) / 3);
            return tris;
        }

        /// <summary>
        /// Transforms a PhysBone moves: its root transform and descendants, minus ignored
        /// subtrees. An approximation of the SDK's count (endpoints are not added).
        /// </summary>
        public static int MeasurePhysBone(Component physBone, out int ignored, out int colliders, out Transform chainRoot)
        {
            var so = new SerializedObject(physBone);
            var rootProp = so.FindProperty("rootTransform");
            chainRoot = rootProp != null && rootProp.objectReferenceValue != null ? rootProp.objectReferenceValue as Transform : null;
            if (chainRoot == null) chainRoot = physBone.transform;

            var skip = new HashSet<Transform>();
            ignored = 0;
            var ignore = so.FindProperty("ignoreTransforms");
            if (ignore != null && ignore.isArray)
            {
                for (int i = 0; i < ignore.arraySize; i++)
                {
                    var t = ignore.GetArrayElementAtIndex(i).objectReferenceValue as Transform;
                    if (t == null) continue;
                    ignored++;
                    foreach (var d in t.GetComponentsInChildren<Transform>(true)) skip.Add(d);
                }
            }
            colliders = 0;
            var list = so.FindProperty("colliders");
            if (list != null && list.isArray)
                for (int i = 0; i < list.arraySize; i++)
                    if (list.GetArrayElementAtIndex(i).objectReferenceValue != null) colliders++;

            int count = 0;
            foreach (var d in chainRoot.GetComponentsInChildren<Transform>(true))
                if (!skip.Contains(d)) count++;
            return count;
        }
    }
}
