// SPDX-License-Identifier: GPL-3.0-or-later
// Avatar Pipeline BoneRepairTool
// Repairs SkinnedMeshRenderer bone bindings after a skeleton-changing FBX overwrite.
//
// Why this exists: scene avatars are usually connected prefab instances of a prefab
// wrapping the base avatar FBX. Re-exporting that FBX from Blender with a changed bone
// set makes Unity re-sync every instance: bones are destroyed and re-created as new
// objects, and every SMR bones[] entry pointing at a destroyed bone goes null - the
// mesh then collapses toward the origin ("skin spikes to the ground").
//
// What it does, per avatar (every GameObject with a VRCAvatarDescriptor in the scene):
//   1. Re-creates bones that are referenced by a mesh but missing entirely, sourcing
//      name/parent/local TRS from that mesh's own FBX asset (parents first).
//   2. Grafts skeleton bones present in the base FBX armature but absent under the
//      avatar (e.g. newly added tip/end bones) as scene objects. The base FBX is the one
//      behind the body renderer: args body_mesh (else the active profile's
//      blender_body_mesh), else the SMR with the most bones.
//   3. Rebinds every null bones[] slot by bone name, accepting a candidate only if
//      its world pose matches the mesh bindpose within 5 mm / 2 deg.
//   4. Re-points drifted slots (bound to a same-named duplicate that is off its
//      bindpose, e.g. a few-degree accessory-root drift baked in by editor tooling)
//      when a candidate that passes validation exists.
//   5. Verifies (0 nulls, 0 deviants), saves the scene only if clean, logs
//      "[AVATAR_PIPELINE] bonerepair:" lines and a DONE / ERROR sentinel.
//
// Run from the menu after any skeleton-changing FBX export, or headless:
//   Unity.exe -batchmode -quit -projectPath <proj>
//     -executeMethod AvatarPipeline.BoneRepairTool.RunHeadless
//     [-bonerepairScene Assets/ExampleBase/ExampleBase.unity]
// Scene: -bonerepairScene, else the args file's scene_path, else the active profile's
// unity_main_scene, else the active scene.

using System.Collections.Generic;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline
{
    public static class BoneRepairTool
    {
        const float PosTol = 0.005f;
        const float AngTol = 2f;
        const string TAG = "[AVATAR_PIPELINE] bonerepair:";

        [MenuItem("Tools/Avatar Pipeline/Cleanup/Repair Bone Bindings")]
        public static void RepairActiveScene()
        {
            var scene = SceneManager.GetActiveScene();
            try
            {
                bool clean = RepairScene(scene, OutfitPipeline.TryLoadArgs(), out string report, out int avatars);
                // NOTE: no EditorUtility.DisplayDialog here. A modal blocks Unity's main thread,
                // which deadlocks MCP/automation invoking this menu item (its commands run on that
                // same thread). Result goes to the Console instead.
                Report(scene, clean, report, avatars);
            }
            catch (System.Exception e)
            {
                OutfitPipeline.LogError(e);
            }
        }

        public static void RunHeadless()
        {
            bool clean = false;
            try
            {
                var args = OutfitPipeline.TryLoadArgs();
                string scenePath = null;
                var cmd = System.Environment.GetCommandLineArgs();
                for (int i = 0; i < cmd.Length - 1; i++)
                    if (cmd[i] == "-bonerepairScene") scenePath = cmd[i + 1];
                if (string.IsNullOrEmpty(scenePath)) scenePath = OutfitPipeline.ConfiguredScene(args);

                Scene scene;
                if (!string.IsNullOrEmpty(scenePath))
                    scene = EditorSceneManager.OpenScene(scenePath);
                else
                {
                    scene = SceneManager.GetActiveScene();
                    if (string.IsNullOrEmpty(scene.path))
                        throw new System.Exception(
                            $"no scene: pass -bonerepairScene <path>, write scene_path to {PipelineConfig.ARGS_FILE}, " +
                            "or set unity_main_scene in the active profile");
                }

                clean = RepairScene(scene, args, out string report, out int avatars);
                Report(scene, clean, report, avatars);
            }
            catch (System.Exception e)
            {
                OutfitPipeline.LogError(e);
                clean = false;
            }
            EditorApplication.Exit(clean ? 0 : 1);
        }

        static void Report(Scene scene, bool clean, string report, int avatars)
        {
            Debug.Log(TAG + " " + (clean ? "clean" : "ISSUES REMAIN") + "\n" + report);
            if (clean)
            {
                var done = new JsonObj();
                done.Set("entry", "BoneRepairTool");
                done.Set("scene", scene.path);
                done.Set("avatars", avatars);
                done.Set("clean", true);
                OutfitPipeline.LogDone(done);
            }
            else
            {
                OutfitPipeline.LogError(avatars == 0
                    ? $"bone repair: no avatar root in scene '{scene.path}'"
                    : $"bone repair: issues remain in scene '{scene.path}' (scene NOT saved; see the bonerepair report above)");
            }
        }

        static bool RepairScene(Scene scene, OutfitArgs args, out string report, out int avatars)
        {
            var sb = new System.Text.StringBuilder();
            var fbxCache = new Dictionary<string, GameObject>();
            bool allClean = true;
            avatars = 0;

            foreach (var root in AvatarRoots.FindAll(scene))
            {
                avatars++;
                RepairAvatar(root, args, fbxCache, sb);
                if (!Verify(root, sb)) allClean = false;
            }
            if (avatars == 0) allClean = false;

            EditorSceneManager.MarkSceneDirty(scene);
            if (allClean) EditorSceneManager.SaveScene(scene);
            report = sb.ToString();
            return allClean;
        }

        static void RepairAvatar(GameObject root, OutfitArgs args, Dictionary<string, GameObject> fbxCache, System.Text.StringBuilder sb)
        {
            var byName = new Dictionary<string, List<Transform>>();
            foreach (var t in root.GetComponentsInChildren<Transform>(true)) AddName(byName, t);

            // 1. bones referenced by meshes but missing entirely -> re-create from each mesh's FBX.
            // Canonical bone count is bindposes.Length; a scene bones[] array of any other
            // length is itself corruption (mis-maps weights) and gets normalized in step 3.
            // The FBX SMR's bones[] order is authoritative for bindposes[]. Any mesh whose
            // source FBX SMR exists gets a FULL re-order rebind in step 3, so we collect every
            // FBX-referenced bone name (not just names under null slots): a stale scene bones[]
            // can be full-length and non-null yet in the WRONG ORDER after a skeleton re-export.
            var needed = new Dictionary<string, string>(); // bone name -> fbx asset path
            var smrs = new List<SkinnedMeshRenderer>();
            SkinnedMeshRenderer namedBody = null, mostBones = null;
            int mostBonesCount = -1;
            string bodyName = OutfitPipeline.ConfiguredBodyMesh(args);
            foreach (var s in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (s.sharedMesh == null) continue;
                int n = s.sharedMesh.bindposes.Length;
                if (bodyName != null && s.name == bodyName) namedBody = s;
                if (n > mostBonesCount) { mostBonesCount = n; mostBones = s; }
                if (n == 0) continue;
                var src = SourceSmr(s, fbxCache);
                if (src == null) { sb.AppendLine("  " + s.name + ": no source SMR in FBX (skipped)"); continue; }
                smrs.Add(s);
                for (int i = 0; i < n && i < src.bones.Length; i++)
                {
                    if (src.bones[i] == null) continue;
                    string nm = src.bones[i].name;
                    if (!byName.ContainsKey(nm) && !needed.ContainsKey(nm))
                        needed[nm] = AssetDatabase.GetAssetPath(s.sharedMesh);
                }
            }
            int created = 0;
            foreach (var ap in new HashSet<string>(needed.Values))
                created += CreateMissing(fbxCache[ap].transform, byName,
                    ft => needed.ContainsKey(ft.name) && needed[ft.name] == ap, sb);

            // 2. graft base-skeleton bones absent under the avatar (new tips etc.)
            var bodySmr = namedBody ?? mostBones;
            if (bodyName != null && namedBody == null)
                sb.AppendLine("  body mesh '" + bodyName + "' not found under " + root.name +
                              "; using the renderer with the most bones" + (mostBones != null ? " ('" + mostBones.name + "')" : ""));
            int grafted = 0;
            if (bodySmr != null)
            {
                var baseFbx = LoadFbx(AssetDatabase.GetAssetPath(bodySmr.sharedMesh), fbxCache);
                Transform baseArm = null;
                string armName = OutfitPipeline.ConfiguredArmature(args);
                // Profile armature name (documented default "Armature"): an exact
                // child name wins, else a child containing it ("Armature.001").
                string armKey = armName ?? "Armature";
                if (baseFbx != null)
                {
                    foreach (Transform c in baseFbx.transform)
                        if (c.name == armKey) baseArm = c;
                    if (baseArm == null)
                        foreach (Transform c in baseFbx.transform)
                            if (c.name.Contains(armKey)) baseArm = c;
                }
                if (baseArm != null)
                    grafted = CreateMissing(baseArm, byName, ft => ft != baseArm, sb);
                else if (baseFbx != null)
                    sb.AppendLine("  base armature '" + armKey + "' not found in " +
                                  AssetDatabase.GetAssetPath(bodySmr.sharedMesh) + " (graft skipped)");
            }

            // 3. FULL re-order rebind: rebuild bones[] so bones[i] is the scene bone named by
            // the FBX SMR at index i (the authority for bindposes[i]), pose-validated in world
            // space. This repairs null slots, wrong-length arrays, AND stale bone ORDER at once.
            int bound = 0, failed = 0, reordered = 0;
            foreach (var s in smrs)
            {
                var src = SourceSmr(s, fbxCache);
                if (src == null) continue;
                var bind = s.sharedMesh.bindposes;
                int n = bind.Length;
                var oldBones = s.bones;
                var bones = new Transform[n];
                var meshM = s.transform.localToWorldMatrix;
                Undo.RecordObject(s, "Reorder-rebind bones");
                int changedHere = 0;
                for (int i = 0; i < n; i++)
                {
                    string nm = (i < src.bones.Length && src.bones[i]) ? src.bones[i].name : null;
                    var best = BestCandidate(byName, nm, meshM * bind[i].inverse, out float d, out float a);
                    if (best != null && d < PosTol && a < AngTol) { bones[i] = best; bound++; }
                    else
                    {
                        // keep any prior binding at this index rather than nulling it
                        if (i < oldBones.Length) bones[i] = oldBones[i];
                        failed++;
                        if (failed <= 8) sb.AppendLine(string.Format(
                            "  {0}[{1}] '{2}' unresolved (best d={3:F4} a={4:F2})", s.name, i, nm, d, a));
                    }
                    if (i >= oldBones.Length || bones[i] != oldBones[i]) changedHere++;
                }
                if (changedHere > 0) reordered++;
                s.bones = bones;
                EditorUtility.SetDirty(s);
            }
            if (reordered > 0) sb.AppendLine("  rebuilt bones[] order on " + reordered + " renderer(s)");

            // 4. drifted slots: re-point to a same-named candidate that passes validation
            int drift = 0;
            foreach (var s in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (s.sharedMesh == null || s.bones.Length == 0) continue;
                var bind = s.sharedMesh.bindposes;
                var meshM = s.transform.localToWorldMatrix;
                var bones = s.bones;
                bool changed = false;
                int nd = Mathf.Min(bones.Length, bind.Length);
                for (int i = 0; i < nd; i++)
                {
                    if (bones[i] == null) continue;
                    var exp = meshM * bind[i].inverse;
                    if (PoseOk(bones[i], exp)) continue;
                    var best = BestCandidate(byName, bones[i].name, exp, out float d, out float a);
                    if (best != null && best != bones[i] && d < PosTol && a < AngTol)
                    { Undo.RecordObject(s, "Rebind drifted"); bones[i] = best; changed = true; drift++; }
                }
                if (changed) { s.bones = bones; EditorUtility.SetDirty(s); }
            }

            sb.AppendLine(root.name + ": created=" + created + " grafted=" + grafted +
                          " rebound=" + bound + " unresolved=" + failed + " driftFixed=" + drift);
        }

        // create bones from an FBX subtree that are absent from byName; parents first
        static int CreateMissing(Transform fbxRoot, Dictionary<string, List<Transform>> byName,
            System.Func<Transform, bool> filter, System.Text.StringBuilder sb)
        {
            int created = 0;
            foreach (var ft in fbxRoot.GetComponentsInChildren<Transform>(true)) // depth-first
            {
                if (ft == fbxRoot || !filter(ft) || byName.ContainsKey(ft.name)) continue;
                string pn = ft.parent ? ft.parent.name : null;
                if (pn == null || !byName.ContainsKey(pn))
                { sb.AppendLine("  cannot create " + ft.name + " (parent '" + pn + "' not in avatar)"); continue; }
                var go = new GameObject(ft.name);
                Undo.RegisterCreatedObjectUndo(go, "Avatar Pipeline create bone");
                go.transform.SetParent(byName[pn][0], false);
                go.transform.localPosition = ft.localPosition;
                go.transform.localRotation = ft.localRotation;
                go.transform.localScale = ft.localScale;
                AddName(byName, go.transform);
                created++;
            }
            return created;
        }

        static bool Verify(GameObject root, System.Text.StringBuilder sb)
        {
            int nulls = 0, dev = 0;
            foreach (var s in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (s.sharedMesh == null || s.bones.Length == 0) continue;
                var bind = s.sharedMesh.bindposes;
                var meshM = s.transform.localToWorldMatrix;
                if (s.bones.Length != bind.Length) { sb.AppendLine("  " + s.name + " WARN bones=" + s.bones.Length + " bindposes=" + bind.Length); }
                int n = Mathf.Min(s.bones.Length, bind.Length);
                for (int i = 0; i < n; i++)
                {
                    if (s.bones[i] == null) { nulls++; continue; }
                    if (!PoseOk(s.bones[i], meshM * bind[i].inverse)) dev++;
                }
            }
            sb.AppendLine(root.name + " verify: nulls=" + nulls + " deviants=" + dev);
            return nulls == 0 && dev == 0;
        }

        static bool PoseOk(Transform t, Matrix4x4 expected)
        {
            return Vector3.Distance(t.position, (Vector3)expected.GetColumn(3)) <= PosTol
                && Quaternion.Angle(t.rotation, expected.rotation) <= AngTol;
        }

        static Transform BestCandidate(Dictionary<string, List<Transform>> byName, string name,
            Matrix4x4 expected, out float bestD, out float bestA)
        {
            bestD = float.MaxValue; bestA = float.MaxValue;
            if (name == null || !byName.ContainsKey(name)) return null;
            Vector3 ep = expected.GetColumn(3);
            Quaternion er = expected.rotation;
            Transform best = null;
            foreach (var c in byName[name])
            {
                if (c == null) continue;
                float d = Vector3.Distance(c.position, ep);
                if (d < bestD) { bestD = d; bestA = Quaternion.Angle(c.rotation, er); best = c; }
            }
            return best;
        }

        static SkinnedMeshRenderer SourceSmr(SkinnedMeshRenderer s, Dictionary<string, GameObject> fbxCache)
        {
            var fbx = LoadFbx(AssetDatabase.GetAssetPath(s.sharedMesh), fbxCache);
            if (fbx == null) return null;
            foreach (var x in fbx.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                if (x.sharedMesh == s.sharedMesh) return x;
            return null;
        }

        static GameObject LoadFbx(string path, Dictionary<string, GameObject> cache)
        {
            if (string.IsNullOrEmpty(path)) return null;
            if (!cache.ContainsKey(path)) cache[path] = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            return cache[path];
        }

        static void AddName(Dictionary<string, List<Transform>> byName, Transform t)
        {
            if (!byName.TryGetValue(t.name, out var list)) { list = new List<Transform>(); byName[t.name] = list; }
            list.Add(t);
        }
    }
}
