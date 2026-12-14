// SPDX-License-Identifier: GPL-3.0-or-later
// Batch-mode verification pass for a freshly imported avatar project.
//
// Opens every scene under Assets/, finds each VRCAvatarDescriptor, and writes a JSON report
// covering the things that actually block an upload: missing scripts (the usual symptom of a
// package that was never installed), pink materials, expression-parameter cost, a blueprint ID
// that came with the package, and the performance-rank inputs (tris / renderers / bones / physbones).
//
// Run:  Unity.exe -batchmode -nographics -quit -projectPath <p> \
//         -executeMethod AvatarPipeline.AvatarImportReport.Run -reportPath <out.json>
//
// Console contract: "[AVATAR_PIPELINE] DONE <json summary>" or "[AVATAR_PIPELINE] ERROR: <message>".
// The report defaults to Logs/import/avatar-import-report.json (Logs/ is never committed).
//
// Installed by the importer at Assets/Editor/AvatarPipeline/Importer/. Editor-only, so it is never
// part of an uploaded avatar. Safe to delete.

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline
{
    public static class AvatarImportReport
    {
        // Defined here so this file compiles on its own, without the rest of the pipeline scripts.
        const string SENTINEL_PREFIX = "[AVATAR_PIPELINE]";

        [Serializable]
        public class AvatarInfo
        {
            public string name;
            public string scene;
            public string hierarchyPath;
            public int skinnedMeshRenderers;
            public int meshRenderers;
            public int triangles;
            public int materialSlots;
            public int uniqueMaterials;
            public int missingMaterials;
            public int bones;
            public int physBones;
            public int physBoneColliders;
            public int contacts;
            public int constraints;
            public int audioSources;
            public int particleSystems;
            public int missingScripts;
            public int brokenShaders;
            public string[] shaders;
            public int lights;
            public string expressionParameters;
            public int expressionParameterCost;
            public int expressionParameterCount;
            public string expressionMenu;
            public string fxController;
            public bool hasLipSync;
            public bool hasEyeLook;
            public bool hasBlueprintId;
            public string[] vrcFuryComponents;
        }

        [Serializable]
        public class Report
        {
            public string generatedUtc;
            public string projectPath;
            public string unityVersion;
            public string[] scenes;
            public string[] packages;
            public int totalAssets;
            public AvatarInfo[] avatars;
            public string[] warnings;
        }

        [Serializable]
        class DoneSummary
        {
            public string report;
            public int avatars;
            public int warnings;
            public int missingScripts;
            public int brokenShaders;
            public int emptyMaterialSlots;
        }

        public static void Run()
        {
            try
            {
                RunInternal();
            }
            catch (Exception e)
            {
                Debug.LogError(SENTINEL_PREFIX + " ERROR: " + e.GetType().Name + ": " + e.Message);
                // The exception is swallowed to print the marker, so with -quit Unity would now exit 0.
                // Exit non-zero explicitly in batch mode; never close an interactive editor.
                if (Application.isBatchMode) EditorApplication.Exit(1);
                else throw;
            }
        }

        static void RunInternal()
        {
            var reportPath = GetArg("-reportPath") ?? Path.Combine(
                Directory.GetCurrentDirectory(), Path.Combine("Logs", Path.Combine("import", "avatar-import-report.json")));
            var reportDir = Path.GetDirectoryName(Path.GetFullPath(reportPath));
            if (!string.IsNullOrEmpty(reportDir)) Directory.CreateDirectory(reportDir);

            // In an interactive editor (for example when called through an MCP bridge) opening
            // scenes in Single mode would silently throw away unsaved work, and a dialog would
            // block the editor's main thread. Refuse instead, and put the user's scenes back after.
            SceneSetup[] originalSetup = null;
            if (!Application.isBatchMode)
            {
                for (var i = 0; i < EditorSceneManager.sceneCount; i++)
                {
                    if (EditorSceneManager.GetSceneAt(i).isDirty)
                        throw new InvalidOperationException(
                            "a loaded scene has unsaved changes; save it before running the import report");
                }
                originalSetup = EditorSceneManager.GetSceneManagerSetup();
            }

            var warnings = new List<string>();
            var avatars = new List<AvatarInfo>();

            var scenePaths = AssetDatabase.FindAssets("t:Scene")
                .Select(AssetDatabase.GUIDToAssetPath)
                .Where(p => p.StartsWith("Assets/"))
                .OrderBy(p => p)
                .ToArray();

            try
            {
                foreach (var scenePath in scenePaths)
                {
                    try
                    {
                        var scene = EditorSceneManager.OpenScene(scenePath, OpenSceneMode.Single);
                        foreach (var root in scene.GetRootGameObjects())
                        {
                            foreach (var descriptor in root.GetComponentsInChildren(
                                         TypeByName("VRC.SDK3.Avatars.Components.VRCAvatarDescriptor"), true))
                            {
                                avatars.Add(Describe(descriptor as Component, scenePath, warnings));
                            }
                        }
                    }
                    catch (Exception e)
                    {
                        warnings.Add(string.Format("scene '{0}' failed to open: {1}", scenePath, e.Message));
                    }
                }
            }
            finally
            {
                if (originalSetup != null && originalSetup.Length > 0 && originalSetup.All(s => !string.IsNullOrEmpty(s.path)))
                {
                    try { EditorSceneManager.RestoreSceneManagerSetup(originalSetup); }
                    catch (Exception e) { Debug.LogWarning(SENTINEL_PREFIX + " could not restore the open scenes: " + e.Message); }
                }
            }

            var report = new Report
            {
                generatedUtc = DateTime.UtcNow.ToString("o"),
                projectPath = Directory.GetCurrentDirectory(),
                unityVersion = Application.unityVersion,
                scenes = scenePaths,
                packages = Directory.Exists("Packages")
                    ? Directory.GetDirectories("Packages").Select(Path.GetFileName).OrderBy(x => x).ToArray()
                    : new string[0],
                totalAssets = AssetDatabase.FindAssets("").Length,
                avatars = avatars.ToArray(),
                warnings = warnings.ToArray()
            };

            File.WriteAllText(reportPath, JsonUtility.ToJson(report, true));

            var summary = new DoneSummary
            {
                report = Path.GetFullPath(reportPath),
                avatars = avatars.Count,
                warnings = warnings.Count,
                missingScripts = avatars.Sum(a => a.missingScripts),
                brokenShaders = avatars.Sum(a => a.brokenShaders),
                emptyMaterialSlots = avatars.Sum(a => a.missingMaterials)
            };
            Debug.Log(SENTINEL_PREFIX + " DONE " + JsonUtility.ToJson(summary));
        }

        static AvatarInfo Describe(Component descriptor, string scenePath, List<string> warnings)
        {
            var go = descriptor.gameObject;
            var info = new AvatarInfo
            {
                name = go.name,
                scene = scenePath,
                hierarchyPath = HierarchyPath(go.transform)
            };

            var smrs = go.GetComponentsInChildren<SkinnedMeshRenderer>(true);
            var mrs = go.GetComponentsInChildren<MeshRenderer>(true);
            info.skinnedMeshRenderers = smrs.Length;
            info.meshRenderers = mrs.Length;

            var materials = new HashSet<Material>();
            var bones = new HashSet<Transform>();

            foreach (var smr in smrs)
            {
                info.triangles += CountTriangles(smr.sharedMesh);
                CollectMaterials(smr.sharedMaterials, materials, info);
                if (smr.bones != null)
                    foreach (var b in smr.bones) if (b != null) bones.Add(b);
            }
            foreach (var mr in mrs)
            {
                var mf = mr.GetComponent<MeshFilter>();
                if (mf != null) info.triangles += CountTriangles(mf.sharedMesh);
                CollectMaterials(mr.sharedMaterials, materials, info);
            }

            info.uniqueMaterials = materials.Count;
            info.bones = bones.Count;

            // A material whose shader GUID did not resolve renders magenta in-game but is not
            // null and not a missing script, so nothing else in this report would catch it.
            // This is the check that proves a shader package version is actually compatible.
            var shaderCounts = new Dictionary<string, int>();
            foreach (var m in materials)
            {
                var shaderName = m.shader == null ? "<null>" : m.shader.name;
                if (m.shader == null || shaderName == "Hidden/InternalErrorShader") info.brokenShaders++;
                if (!shaderCounts.ContainsKey(shaderName)) shaderCounts[shaderName] = 0;
                shaderCounts[shaderName]++;
            }
            info.shaders = shaderCounts.Select(kv => kv.Key + " x" + kv.Value).OrderBy(x => x).ToArray();
            info.lights = go.GetComponentsInChildren<Light>(true).Length;
            info.audioSources = go.GetComponentsInChildren<AudioSource>(true).Length;
            info.particleSystems = go.GetComponentsInChildren<ParticleSystem>(true).Length;

            // Count SDK dynamics and VRCFury by type name: their assemblies are not referenced
            // here, and reflection keeps this file compiling even if a package is absent.
            // Constraint and contact counts are name heuristics.
            var fury = new List<string>();
            foreach (var c in go.GetComponentsInChildren<Component>(true))
            {
                if (c == null) { info.missingScripts++; continue; }
                var n = c.GetType().FullName ?? "";
                if (n.EndsWith("VRCPhysBone")) info.physBones++;
                else if (n.EndsWith("VRCPhysBoneCollider")) info.physBoneColliders++;
                else if (n.Contains("Contact") && n.Contains("VRC")) info.contacts++;
                else if (n.Contains("Constraint")) info.constraints++;
                else if (n.StartsWith("VF.") || n.Contains("VRCFury")) fury.Add(ShortName(n));
            }
            info.vrcFuryComponents = fury.GroupBy(x => x)
                .Select(g => g.Key + " x" + g.Count()).OrderBy(x => x).ToArray();

            ReadDescriptorFields(descriptor, info, warnings);
            info.hasBlueprintId = HasBlueprintId(go);

            if (info.missingScripts > 0)
                warnings.Add(string.Format("'{0}' has {1} missing script(s) - a package is probably not installed",
                    go.name, info.missingScripts));
            if (info.missingMaterials > 0)
                warnings.Add(string.Format("'{0}' has {1} empty material slot(s)", go.name, info.missingMaterials));
            if (info.brokenShaders > 0)
                warnings.Add(string.Format("'{0}' has {1} material(s) on the error shader - the shader package version is wrong or missing",
                    go.name, info.brokenShaders));
            if (info.hasBlueprintId)
                warnings.Add(string.Format("'{0}' carries a blueprint ID from the package - detach it before your first upload " +
                    "(an ID belongs to the account that created it)", go.name));

            return info;
        }

        static void ReadDescriptorFields(Component descriptor, AvatarInfo info, List<string> warnings)
        {
            var type = descriptor.GetType();

            var lipSync = type.GetField("lipSync");
            if (lipSync != null)
                info.hasLipSync = lipSync.GetValue(descriptor) != null &&
                                  lipSync.GetValue(descriptor).ToString() != "Default";

            var eyeLook = type.GetField("enableEyeLook");
            if (eyeLook != null) info.hasEyeLook = (bool)eyeLook.GetValue(descriptor);

            var paramsField = type.GetField("expressionParameters");
            if (paramsField != null)
            {
                var pars = paramsField.GetValue(descriptor) as ScriptableObject;
                if (pars != null)
                {
                    info.expressionParameters = AssetDatabase.GetAssetPath(pars);
                    var costMethod = pars.GetType().GetMethod("CalcTotalCost");
                    if (costMethod != null)
                        info.expressionParameterCost = (int)costMethod.Invoke(pars, null);
                    var parametersField = pars.GetType().GetField("parameters");
                    if (parametersField != null)
                    {
                        var arr = parametersField.GetValue(pars) as Array;
                        if (arr != null) info.expressionParameterCount = arr.Length;
                    }
                }
                else warnings.Add(string.Format("'{0}' has no expression parameters assigned", info.name));
            }

            var menuField = type.GetField("expressionsMenu");
            if (menuField != null)
            {
                var menu = menuField.GetValue(descriptor) as ScriptableObject;
                if (menu != null) info.expressionMenu = AssetDatabase.GetAssetPath(menu);
            }

            // baseAnimationLayers[4] is FX for a 3.0 avatar.
            var layersField = type.GetField("baseAnimationLayers");
            if (layersField != null)
            {
                var layers = layersField.GetValue(descriptor) as Array;
                if (layers != null)
                {
                    foreach (var layer in layers)
                    {
                        var ctrlField = layer.GetType().GetField("animatorController");
                        var typeField = layer.GetType().GetField("type");
                        if (ctrlField == null || typeField == null) continue;
                        if (typeField.GetValue(layer).ToString() != "FX") continue;
                        var ctrl = ctrlField.GetValue(layer) as UnityEngine.Object;
                        if (ctrl != null) info.fxController = AssetDatabase.GetAssetPath(ctrl);
                    }
                }
            }
        }

        static bool HasBlueprintId(GameObject go)
        {
            // PipelineManager lives in the SDK base assembly; read its blueprintId by reflection.
            foreach (var c in go.GetComponents<Component>())
            {
                if (c == null || !c.GetType().Name.EndsWith("PipelineManager")) continue;
                var field = c.GetType().GetField("blueprintId");
                if (field == null) continue;
                var id = field.GetValue(c) as string;
                return !string.IsNullOrEmpty(id);
            }
            return false;
        }

        static void CollectMaterials(Material[] mats, HashSet<Material> sink, AvatarInfo info)
        {
            if (mats == null) return;
            foreach (var m in mats)
            {
                info.materialSlots++;
                if (m == null) info.missingMaterials++;
                else sink.Add(m);
            }
        }

        static int CountTriangles(Mesh mesh)
        {
            if (mesh == null) return 0;
            var total = 0;
            for (var i = 0; i < mesh.subMeshCount; i++)
                if (mesh.GetTopology(i) == MeshTopology.Triangles)
                    total += (int)(mesh.GetIndexCount(i) / 3);
            return total;
        }

        static Type TypeByName(string fullName)
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                var t = asm.GetType(fullName);
                if (t != null) return t;
            }
            throw new Exception("Type not found: " + fullName + " (is the VRChat Avatars SDK installed?)");
        }

        static string ShortName(string fullName)
        {
            var i = fullName.LastIndexOf('.');
            return i < 0 ? fullName : fullName.Substring(i + 1);
        }

        static string HierarchyPath(Transform t)
        {
            var parts = new List<string>();
            while (t != null) { parts.Add(t.name); t = t.parent; }
            parts.Reverse();
            return string.Join("/", parts.ToArray());
        }

        static string GetArg(string name)
        {
            var args = Environment.GetCommandLineArgs();
            for (var i = 0; i < args.Length - 1; i++)
                if (args[i] == name) return args[i + 1];
            return null;
        }
    }
}
