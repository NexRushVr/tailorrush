// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Headless PhysBone motion study: what garments actually do once the PhysBones settle and
    /// the legs move. Batch only; it enters play mode and quits Unity when done.
    ///
    /// It clones one avatar root into an empty scene, strips the clone to its rig, renderers,
    /// PhysBones, colliders and constraints (no VRCFury, no SDK build, Animator disabled), enters
    /// play mode so the SDK simulates the PhysBones, drives the humanoid legs through a pose set
    /// and bakes every active skinned mesh at each pose. Nothing in the project is saved.
    /// tools/blender/motion/audit_motion_study.py then counts garment vertices inside the body
    /// per pose and region, and how far the settled standing shape is from the authored rest.
    ///
    /// Poses (rotations about the avatar's right and forward axes; the clone faces +Z):
    ///   neutral (settle), stride, step_high, seated, squat, side_left, kick_back, return.
    /// Each pose blends in for 1 s and holds 2.5 s (-studyHold to change), so a run takes about
    /// 45 s. Raw bakes are tens of MB to 1 GB: keep the output out of Assets and delete it after.
    ///
    ///   Unity -batchmode -projectPath &lt;p&gt; -executeMethod AvatarPipeline.MotionStudy.RunBatch
    ///         -studyOut &lt;dir&gt; [-scene Assets/x.unity] [-studyRoot "MyAvatar"] [-bodyMesh Body] [-studyHold 2.5]
    ///
    /// Do NOT pass -quit: Unity has to stay up through play mode; the study exits by itself
    /// (0 = done, 1 = error; error.txt / done.txt in the output folder). Never run it on a project
    /// that is open in the editor.
    /// </summary>
    public static class MotionStudy
    {
        const string TAG = OutfitPipeline.SENTINEL_PREFIX + " motion-study:";
        const string KEY = "AvatarPipeline.MotionStudy";
        const string CLONE = "MotionStudyClone";
        const double Blend = 1.0;
        const double TimeoutSeconds = 600.0;

        public static readonly string[] PoseNames = { "neutral", "stride", "step_high", "seated", "squat", "side_left", "kick_back", "return" };
        static readonly HumanBodyBones[] LegBones = { HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg };

        /// <summary>Pose = humanoid bone -> (axis: 'x' right / 'z' forward, degrees). -x on a thigh = leg forward.</summary>
        static Dictionary<HumanBodyBones, KeyValuePair<char, float>> Pose(string name)
        {
            var d = new Dictionary<HumanBodyBones, KeyValuePair<char, float>>();
            void Set(HumanBodyBones b, char axis, float deg) { d[b] = new KeyValuePair<char, float>(axis, deg); }
            switch (name)
            {
                case "stride":
                    Set(HumanBodyBones.LeftUpperLeg, 'x', -40); Set(HumanBodyBones.LeftLowerLeg, 'x', 30);
                    Set(HumanBodyBones.RightUpperLeg, 'x', 25); Set(HumanBodyBones.RightLowerLeg, 'x', 15);
                    break;
                case "step_high":
                    Set(HumanBodyBones.LeftUpperLeg, 'x', -75); Set(HumanBodyBones.LeftLowerLeg, 'x', 80);
                    break;
                case "seated":
                    Set(HumanBodyBones.LeftUpperLeg, 'x', -85); Set(HumanBodyBones.LeftLowerLeg, 'x', 95);
                    Set(HumanBodyBones.RightUpperLeg, 'x', -85); Set(HumanBodyBones.RightLowerLeg, 'x', 95);
                    break;
                case "squat":
                    Set(HumanBodyBones.LeftUpperLeg, 'x', -100); Set(HumanBodyBones.LeftLowerLeg, 'x', 125);
                    Set(HumanBodyBones.RightUpperLeg, 'x', -100); Set(HumanBodyBones.RightLowerLeg, 'x', 125);
                    break;
                case "side_left":
                    Set(HumanBodyBones.LeftUpperLeg, 'z', -40);
                    break;
                case "kick_back":
                    Set(HumanBodyBones.RightUpperLeg, 'x', 40); Set(HumanBodyBones.RightLowerLeg, 'x', 30);
                    break;
            }
            return d;
        }

        // ------------------------------------------------------------------ edit-mode setup

        public static void RunBatch()
        {
            try
            {
                if (!Application.isBatchMode) throw new Exception("MotionStudy is batch only (it enters play mode and quits Unity)");
                var outDir = GetArg("-studyOut");
                if (string.IsNullOrEmpty(outDir)) outDir = Path.Combine(Path.GetFullPath(Path.Combine(Application.dataPath, "..")), PipelineConfig.LIBRARY_DIR, "motion_study");
                outDir = Path.GetFullPath(outDir);
                Directory.CreateDirectory(outDir);
                foreach (var f in new[] { "done.txt", "error.txt" }) File.Delete(Path.Combine(outDir, f));
                float hold = 2.5f;
                var holdArg = GetArg("-studyHold");
                if (!string.IsNullOrEmpty(holdArg)) hold = float.Parse(holdArg, CultureInfo.InvariantCulture);

                var args = OutfitPipeline.TryLoadArgs();
                var scenePath = GetArg("-scene");
                if (string.IsNullOrEmpty(scenePath)) scenePath = OutfitPipeline.ConfiguredScene(args);
                var scene = OutfitPipeline.OpenSceneIfNeeded(scenePath);
                var rootName = GetArg("-studyRoot");
                if (string.IsNullOrEmpty(rootName)) rootName = args?.avatar_root_name;
                var root = AvatarRoots.Require(scene, rootName, allowSelection: false);
                var bodyMesh = GetArg("-bodyMesh");
                if (string.IsNullOrEmpty(bodyMesh)) bodyMesh = OutfitPipeline.ConfiguredBodyMesh(args) ?? "Body";

                var clone = UnityEngine.Object.Instantiate(root);
                clone.name = CLONE;
                clone.SetActive(true);
                clone.transform.SetPositionAndRotation(Vector3.zero, Quaternion.identity);
                StripForSimulation(clone);

                // humanoid bones, resolved while the Animator still carries its avatar
                var paths = new Dictionary<HumanBodyBones, string>();
                foreach (var b in LegBones.Concat(new[] { HumanBodyBones.Hips, HumanBodyBones.Spine, HumanBodyBones.LeftFoot, HumanBodyBones.RightFoot }))
                {
                    var t = GarmentColliders.Human(clone, b);
                    if (t == null) throw new Exception("humanoid bone " + b + " not found on '" + root.name + "' (the study needs a humanoid avatar)");
                    paths[b] = AnimationUtility.CalculateTransformPath(t, clone.transform);
                }
                foreach (var a in clone.GetComponentsInChildren<Animator>(true)) a.enabled = false;

                var study = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
                UnityEngine.SceneManagement.SceneManager.MoveGameObjectToScene(clone, study);
                UnityEngine.SceneManagement.SceneManager.SetActiveScene(study);
                EditorSceneManager.CloseScene(scene, true);
                new GameObject("Study Camera").AddComponent<Camera>();

                WriteMeta(outDir, clone, root.name, bodyMesh, paths, hold);
                File.WriteAllText(Path.Combine(outDir, "physbones.json"), DumpPhysBones(clone));
                Capture(outDir, clone, bodyMesh, "rest");

                SessionState.SetString(KEY + ".out", outDir);
                SessionState.SetString(KEY + ".body", bodyMesh);
                SessionState.SetString(KEY + ".paths", string.Join("|", LegBones.Select(b => paths[b]).ToArray()));
                SessionState.SetFloat(KEY + ".hold", hold);
                SessionState.SetFloat(KEY + ".started", (float)EditorApplication.timeSinceStartup);
                SessionState.SetString(KEY, "starting");
                // registered here for projects that enter play mode without a domain reload;
                // after a reload Hooks() registers them again from SessionState
                EditorApplication.playModeStateChanged -= OnPlayMode;
                EditorApplication.playModeStateChanged += OnPlayMode;
                EditorApplication.update -= Watchdog;
                EditorApplication.update += Watchdog;
                Debug.Log(TAG + " root '" + root.name + "' cloned and stripped; entering play mode");
                EditorApplication.EnterPlaymode();
            }
            catch (Exception e)
            {
                Fail(e);
            }
        }

        /// <summary>Keep only what the simulation and the bake need.</summary>
        static void StripForSimulation(GameObject clone)
        {
            var pb = VrcReflection.FindType(GarmentColliders.PHYSBONE_TYPE);
            var col = VrcReflection.FindType(GarmentColliders.COLLIDER_TYPE);
            bool Keep(Component c)
            {
                if (c == null || c is Transform || c is Renderer || c is MeshFilter || c is Animator) return true;
                var t = c.GetType();
                if ((pb != null && pb.IsAssignableFrom(t)) || (col != null && col.IsAssignableFrom(t))) return true;
                return t.Name.Contains("Constraint");
            }
            for (int pass = 0; pass < 2; pass++)   // second pass: components other components required
                foreach (var c in clone.GetComponentsInChildren<Component>(true).Reverse())
                    if (!Keep(c)) UnityEngine.Object.DestroyImmediate(c);
        }

        // ------------------------------------------------------------------ play-mode driver

        static GameObject _clone;
        static List<Transform> _legs;
        static Dictionary<Transform, Quaternion> _rest, _from;
        static int _stage;
        static double _stageStart;
        static float _hold;
        static string _out, _body;

        [InitializeOnLoadMethod]
        static void Hooks()
        {
            if (string.IsNullOrEmpty(SessionState.GetString(KEY, ""))) return;
            EditorApplication.playModeStateChanged += OnPlayMode;
            EditorApplication.update += Watchdog;
        }

        static void Watchdog()
        {
            var state = SessionState.GetString(KEY, "");
            if (state != "starting" && state != "running") return;
            if (EditorApplication.timeSinceStartup - SessionState.GetFloat(KEY + ".started", 0f) > TimeoutSeconds)
                Fail(new Exception("timed out after " + TimeoutSeconds + " s (state " + state + ")"));
        }

        static void OnPlayMode(PlayModeStateChange change)
        {
            if (change != PlayModeStateChange.EnteredPlayMode || SessionState.GetString(KEY, "") != "starting") return;
            try
            {
                _out = SessionState.GetString(KEY + ".out", "");
                _body = SessionState.GetString(KEY + ".body", "Body");
                _hold = SessionState.GetFloat(KEY + ".hold", 2.5f);
                _clone = GameObject.Find(CLONE);
                if (_clone == null) throw new Exception("study clone missing after entering play mode");
                _legs = SessionState.GetString(KEY + ".paths", "").Split('|').Select(p => _clone.transform.Find(p)).ToList();
                if (_legs.Count != LegBones.Length || _legs.Any(t => t == null)) throw new Exception("leg bones not found on the study clone");
                _rest = _legs.ToDictionary(t => t, t => t.localRotation);
                _from = _rest.ToDictionary(kv => kv.Key, kv => kv.Value);
                _stage = 0;
                _stageStart = EditorApplication.timeSinceStartup;
                SessionState.SetString(KEY, "running");
                EditorApplication.update += Tick;
                Debug.Log(TAG + " simulating " + PoseNames.Length + " poses");
            }
            catch (Exception e)
            {
                Fail(e);
            }
        }

        static void Tick()
        {
            if (!Application.isPlaying || SessionState.GetString(KEY, "") != "running") return;
            try
            {
                double t = EditorApplication.timeSinceStartup - _stageStart;
                var pose = Pose(PoseNames[_stage]);
                float k = Mathf.SmoothStep(0f, 1f, Mathf.Clamp01((float)(t / Blend)));
                for (int i = 0; i < _legs.Count; i++)
                {
                    var bone = _legs[i];
                    var target = _rest[bone];
                    if (pose.TryGetValue(LegBones[i], out var spec))
                    {
                        var axis = spec.Key == 'x' ? _clone.transform.right : _clone.transform.forward;
                        target = Quaternion.AngleAxis(spec.Value, bone.parent.InverseTransformDirection(axis)) * _rest[bone];
                    }
                    bone.localRotation = Quaternion.Slerp(_from[bone], target, k);
                }
                if (t >= Blend + _hold)
                {
                    Capture(_out, _clone, _body, PoseNames[_stage]);
                    foreach (var bone in _legs) _from[bone] = bone.localRotation;
                    _stage++;
                    _stageStart = EditorApplication.timeSinceStartup;
                    if (_stage >= PoseNames.Length) Finish();
                }
            }
            catch (Exception e)
            {
                Fail(e);
            }
        }

        static void Finish()
        {
            EditorApplication.update -= Tick;
            EditorApplication.update -= Watchdog;
            File.WriteAllText(Path.Combine(_out, "done.txt"), "ok");
            SessionState.EraseString(KEY);
            var done = new JsonObj();
            done.Set("entry", "MotionStudy");
            done.Set("out", _out.Replace('\\', '/'));
            done.Set("poses", PoseNames.Length);
            OutfitPipeline.LogDone(done);
            // exit straight from play mode: nothing is saved, and a delayed call never fires in batch
            EditorApplication.Exit(0);
        }

        static void Fail(Exception e)
        {
            EditorApplication.update -= Tick;
            EditorApplication.update -= Watchdog;
            var outDir = SessionState.GetString(KEY + ".out", "");
            SessionState.EraseString(KEY);
            try { if (!string.IsNullOrEmpty(outDir)) File.WriteAllText(Path.Combine(outDir, "error.txt"), e.ToString()); } catch { }
            OutfitPipeline.LogError("motion-study: " + e.Message);
            Debug.LogException(e);
            if (Application.isBatchMode) EditorApplication.Exit(1);
        }

        // ------------------------------------------------------------------ output

        /// <summary>Every active skinned mesh baked in world space: &lt;out&gt;/&lt;pose&gt;/&lt;n&gt;.bin + index.json.</summary>
        static void Capture(string outDir, GameObject clone, string bodyMesh, string pose)
        {
            var dir = Path.Combine(outDir, pose);
            Directory.CreateDirectory(dir);
            var index = new StringBuilder("[");
            int n = 0;
            foreach (var r in clone.GetComponentsInChildren<SkinnedMeshRenderer>(false))
            {
                if (!r.enabled || r.sharedMesh == null) continue;
                var mesh = new Mesh();
                r.BakeMesh(mesh, true);
                var verts = mesh.vertices;
                var tris = mesh.triangles;
                var file = "m" + n.ToString(CultureInfo.InvariantCulture) + ".bin";
                using (var w = new BinaryWriter(File.Create(Path.Combine(dir, file))))
                {
                    w.Write(verts.Length);
                    w.Write(tris.Length);
                    foreach (var v in verts)
                    {
                        var p = r.transform.TransformPoint(v);
                        w.Write(p.x); w.Write(p.y); w.Write(p.z);
                    }
                    foreach (var i in tris) w.Write(i);
                }
                UnityEngine.Object.DestroyImmediate(mesh);
                index.Append(n == 0 ? "" : ",").Append("{\"name\":").Append(Q(r.name)).Append(",\"path\":")
                     .Append(Q(AnimationUtility.CalculateTransformPath(r.transform, clone.transform))).Append(",\"file\":").Append(Q(file))
                     .Append(",\"body\":").Append(r.name == bodyMesh ? "true" : "false").Append('}');
                n++;
            }
            index.Append(']');
            File.WriteAllText(Path.Combine(dir, "index.json"), index.ToString());
            Debug.Log(TAG + " captured " + pose + " (" + n + " meshes)");
        }

        static void WriteMeta(string outDir, GameObject clone, string rootName, string bodyMesh, Dictionary<HumanBodyBones, string> paths, float hold)
        {
            float H(HumanBodyBones b) { return clone.transform.Find(paths[b]).position.y; }
            float foot = Mathf.Min(H(HumanBodyBones.LeftFoot), H(HumanBodyBones.RightFoot));
            float size = Mathf.Clamp((H(HumanBodyBones.Hips) - foot) / 0.88f, 0.3f, 3f);
            var sb = new StringBuilder("{");
            sb.Append("\"root\":").Append(Q(rootName));
            sb.Append(",\"body_mesh\":").Append(Q(bodyMesh));
            sb.Append(",\"knee_y\":").Append(F((H(HumanBodyBones.LeftLowerLeg) + H(HumanBodyBones.RightLowerLeg)) * 0.5f));
            sb.Append(",\"hips_y\":").Append(F(H(HumanBodyBones.Hips)));
            sb.Append(",\"spine_y\":").Append(F(H(HumanBodyBones.Spine)));
            sb.Append(",\"foot_y\":").Append(F(foot));
            sb.Append(",\"size\":").Append(F(size));
            sb.Append(",\"hold_s\":").Append(F(hold));
            sb.Append(",\"poses\":[").Append(string.Join(",", new[] { "rest" }.Concat(PoseNames).Select(Q).ToArray())).Append(']');
            sb.Append('}');
            File.WriteAllText(Path.Combine(outDir, "meta.json"), sb.ToString());
        }

        /// <summary>Chains and colliders as configured on the clone, for the report.</summary>
        static string DumpPhysBones(GameObject root)
        {
            var sb = new StringBuilder("{\"chains\":[");
            var pbType = VrcReflection.FindType(GarmentColliders.PHYSBONE_TYPE);
            bool first = true;
            if (pbType != null)
                foreach (var pb in root.GetComponentsInChildren(pbType, true))
                {
                    if (pb == null) continue;
                    var so = new SerializedObject(pb);
                    var rt = so.FindProperty("rootTransform")?.objectReferenceValue as Transform;
                    if (rt == null) rt = pb.transform;
                    var cols = new List<string>();
                    var list = so.FindProperty("colliders");
                    if (list != null && list.isArray)
                        for (int i = 0; i < list.arraySize; i++)
                            if (list.GetArrayElementAtIndex(i).objectReferenceValue is Component c && c != null) cols.Add(Q(c.gameObject.name));
                    sb.Append(first ? "" : ",").Append("{\"root\":").Append(Q(AnimationUtility.CalculateTransformPath(rt, root.transform)))
                      .Append(",\"name\":").Append(Q(rt.name));
                    foreach (var f in new[] { "pull", "spring", "stiffness", "gravity", "immobile", "radius", "maxAngleX" })
                        sb.Append(",\"").Append(f).Append("\":").Append(F(so.FindProperty(f)?.floatValue ?? 0f));
                    sb.Append(",\"colliders\":[").Append(string.Join(",", cols.ToArray())).Append("]}");
                    first = false;
                }
            sb.Append("]}");
            return sb.ToString();
        }

        static string Q(string s) { return JsonWriter.Str(s ?? ""); }
        static string F(float v) { return v.ToString("0.#####", CultureInfo.InvariantCulture); }

        static string GetArg(string flag)
        {
            var a = Environment.GetCommandLineArgs();
            for (int i = 0; i < a.Length - 1; i++) if (string.Equals(a[i], flag, StringComparison.OrdinalIgnoreCase)) return a[i + 1];
            return null;
        }
    }
}
