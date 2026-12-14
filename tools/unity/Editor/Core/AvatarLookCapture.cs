// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Render the avatar AS UNITY SEES IT — actual bound materials (Poiyomi),
    /// real shading — from 4 angles under 3 lighting rigs, composed into one
    /// contact sheet. This is the "in-game truth" preview Blender renders
    /// can't provide: judge the look BEFORE uploading instead of
    /// round-tripping through VRChat.
    ///
    /// Sheet layout: rows = rigs (day / club / sunset), cols = angles
    /// (front / right 3-4 / left 3-4 / back).
    ///
    /// Output dir: env AVATAR_PIPELINE_LOOK_DIR if set (absolute), else
    /// &lt;project&gt;/Temp/AvatarPipelineLook/. Writes look_&lt;rig&gt;_&lt;angle&gt;.png
    /// tiles + sheet_unity_look.png.
    ///
    /// Requires graphics (NOT -nographics) — same constraint as ThumbnailCapture.
    /// </summary>
    public static class AvatarLookCapture
    {
        const int TILE_W = 512;
        const int TILE_H = 640;
        public const string LOOK_DIR_ENV_VAR = "AVATAR_PIPELINE_LOOK_DIR";
        const string SCENE_ARG = "-lookScene";

        static readonly (string name, float yaw)[] ANGLES =
        {
            ("front", 0f), ("right34", 40f), ("left34", -40f), ("back", 180f),
        };

        [MenuItem("Tools/Avatar Pipeline/Avatar/Capture Look Sheet")]
        public static void CaptureFromMenu()
        {
            GameObject avatar;
            try
            {
                avatar = AvatarRoots.Require(null, allowSelection: true);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError($"LookCapture: {e.Message}");
                return;
            }
            var sheet = CaptureAndReport(avatar);
            if (sheet != null && !Application.isBatchMode) EditorUtility.RevealInFinder(sheet);
        }

        /// <summary>
        /// Batchmode entry (needs graphics, so no -nographics). Scene:
        /// "-lookScene &lt;path&gt;" on the command line, else the args file's
        /// scene_path, else the active profile's unity_main_scene. Avatar: the
        /// args file's avatar_root_name, else the only root in the scene.
        /// Run: Unity -batchmode -quit -projectPath &lt;proj&gt;
        ///      -executeMethod AvatarPipeline.AvatarLookCapture.RunBatch [-lookScene Assets/...unity]
        /// </summary>
        public static void RunBatch()
        {
            try
            {
                var args = OutfitPipeline.TryLoadArgs();
                string scenePath = CommandLineValue(SCENE_ARG);
                if (string.IsNullOrEmpty(scenePath)) scenePath = OutfitPipeline.ConfiguredScene(args);
                if (string.IsNullOrEmpty(scenePath))
                    throw new Exception(
                        $"no scene: pass {SCENE_ARG} <path>, write scene_path to {PipelineConfig.ARGS_FILE}, " +
                        "or set unity_main_scene in the active profile");

                var scene = OutfitPipeline.OpenSceneIfNeeded(scenePath);
                var avatar = AvatarRoots.Require(scene, args?.avatar_root_name, allowSelection: false);
                CaptureAndReport(avatar);
            }
            catch (Exception e)
            {
                OutfitPipeline.LogError($"LookCapture: {e.Message}");
            }
        }

        static string CaptureAndReport(GameObject avatar)
        {
            var outDir = OutDir();
            var sheet = Capture(avatar, outDir);
            if (sheet == null)
            {
                OutfitPipeline.LogError("LookCapture: capture failed (see the warning above; usually -nographics)");
                return null;
            }
            var done = new JsonObj();
            done.Set("entry", "AvatarLookCapture");
            done.Set("avatar", avatar.name);
            done.Set("sheet", sheet.Replace('\\', '/'));
            done.Set("out_dir", outDir.Replace('\\', '/'));
            OutfitPipeline.LogDone(done);
            return sheet;
        }

        static string OutDir()
        {
            var env = Environment.GetEnvironmentVariable(LOOK_DIR_ENV_VAR);
            return string.IsNullOrEmpty(env) ? Path.GetFullPath("Temp/AvatarPipelineLook") : env;
        }

        static string CommandLineValue(string flag)
        {
            var args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (args[i] == flag) return args[i + 1];
            return null;
        }

        /// <summary>Returns the sheet path, or null on failure (e.g. -nographics).</summary>
        public static string Capture(GameObject avatar, string outDir)
        {
            string tag = OutfitPipeline.SENTINEL_PREFIX;
            // Under -nographics every tile reads back flat grey; a sheet of those looks
            // like a broken avatar. Refuse instead of writing it.
            if (SystemInfo.graphicsDeviceType == UnityEngine.Rendering.GraphicsDeviceType.Null)
            {
                Debug.LogWarning($"{tag} WARN: look sheet skipped: no graphics device (Unity runs -nographics)");
                return null;
            }
            Directory.CreateDirectory(outDir);

            var rigs = new List<LightRig>
            {
                new LightRig("day", new Color(0.52f, 0.52f, 0.55f),
                             new Color(0.68f, 0.70f, 0.75f),
                             sunColor: Color.white, sunIntensity: 1.05f,
                             sunEuler: new Vector3(50f, 30f, 0f)),
                new LightRig("club", new Color(0.05f, 0.05f, 0.09f),
                             new Color(0.05f, 0.05f, 0.07f),
                             sunColor: new Color(0.55f, 0.35f, 0.95f), sunIntensity: 0.55f,
                             sunEuler: new Vector3(20f, -35f, 0f),
                             fill: new Color(0.10f, 0.75f, 0.85f), fillIntensity: 0.5f),
                new LightRig("sunset", new Color(0.24f, 0.15f, 0.11f),
                             new Color(0.30f, 0.18f, 0.15f),
                             sunColor: new Color(1.0f, 0.62f, 0.38f), sunIntensity: 1.0f,
                             sunEuler: new Vector3(12f, 140f, 0f)),
            };

            var bounds = ComputeRendererBounds(avatar);
            var center = bounds.center;
            float dist = Mathf.Max(bounds.size.magnitude * 0.95f, 1.6f);

            // save scene lighting state
            var savedAmbientMode = RenderSettings.ambientMode;
            var savedAmbient = RenderSettings.ambientLight;
            var sceneLights = UnityEngine.Object.FindObjectsOfType<Light>();
            var savedEnabled = new Dictionary<Light, bool>();
            foreach (var l in sceneLights) { savedEnabled[l] = l.enabled; }
            var savedProbeUsage = new Dictionary<Renderer, UnityEngine.Rendering.LightProbeUsage>();

            GameObject camGo = null;
            var tempLights = new List<GameObject>();
            RenderTexture rt = null;
            Texture2D tile = null, sheet = null;
            // Scripted renders with async shader compilation capture Unity's
            // cyan "still compiling" placeholder instead of the real material.
            // Compile synchronously for the capture; restored in finally.
            bool prevAsync = ShaderUtil.allowAsyncCompilation;
            try
            {
                ShaderUtil.allowAsyncCompilation = false;
                foreach (var l in sceneLights) l.enabled = false;
                RenderSettings.ambientMode = UnityEngine.Rendering.AmbientMode.Flat;
                // Renderers that blend baked light probes ignore the rigs' ambient colours (measured
                // in Unity 2022.3: unchanged under a flat red ambient, with or without
                // DynamicGI.UpdateEnvironment). Sample the ambient probe for the capture instead.
                if (LightmapSettings.lightProbes != null && LightmapSettings.lightProbes.count > 0)
                {
                    foreach (var r in avatar.GetComponentsInChildren<Renderer>(true))
                    {
                        savedProbeUsage[r] = r.lightProbeUsage;
                        r.lightProbeUsage = UnityEngine.Rendering.LightProbeUsage.Off;
                    }
                    Debug.Log($"{tag} look capture: the scene has baked light probes; the avatar samples the rig ambient instead");
                }

                camGo = new GameObject("__AvatarPipelineLookCam") { hideFlags = HideFlags.HideAndDontSave };
                var cam = camGo.AddComponent<Camera>();
                cam.fieldOfView = 30f;
                cam.nearClipPlane = 0.05f;
                cam.farClipPlane = 100f;
                cam.clearFlags = CameraClearFlags.SolidColor;
                cam.aspect = (float)TILE_W / TILE_H;

                rt = new RenderTexture(TILE_W, TILE_H, 24, RenderTextureFormat.ARGB32);
                rt.Create();
                cam.targetTexture = rt;
                tile = new Texture2D(TILE_W, TILE_H, TextureFormat.RGB24, false);
                sheet = new Texture2D(TILE_W * ANGLES.Length, TILE_H * rigs.Count, TextureFormat.RGB24, false);

                for (int r = 0; r < rigs.Count; r++)
                {
                    var rig = rigs[r];
                    RenderSettings.ambientLight = rig.ambient;
                    cam.backgroundColor = rig.background;

                    foreach (var go in tempLights) UnityEngine.Object.DestroyImmediate(go);
                    tempLights.Clear();
                    tempLights.Add(MakeLight("sun", LightType.Directional, rig.sunColor,
                                             rig.sunIntensity, Quaternion.Euler(rig.sunEuler)));
                    if (rig.fillIntensity > 0f)
                        tempLights.Add(MakeLight("fill", LightType.Directional, rig.fill,
                                                 rig.fillIntensity,
                                                 Quaternion.Euler(rig.sunEuler + new Vector3(-10f, 180f, 0f))));

                    for (int a = 0; a < ANGLES.Length; a++)
                    {
                        var (angleName, yaw) = ANGLES[a];
                        var offset = Quaternion.Euler(0f, yaw, 0f) * new Vector3(0f, 0f, dist);
                        cam.transform.position = center + offset + Vector3.up * (bounds.size.y * 0.02f);
                        cam.transform.LookAt(center);
                        if (r == 0 && a == 0) cam.Render(); // warm-up: forces the variants to compile
                        cam.Render();

                        RenderTexture.active = rt;
                        tile.ReadPixels(new Rect(0, 0, TILE_W, TILE_H), 0, 0);
                        tile.Apply();
                        RenderTexture.active = null;

                        File.WriteAllBytes(Path.Combine(outDir, $"look_{rig.name}_{angleName}.png"),
                                           tile.EncodeToPNG());
                        // sheet rows top-down: row r at the TOP for rig order — Texture2D
                        // origin is bottom-left, so invert the row index.
                        sheet.SetPixels((a * TILE_W), (rigs.Count - 1 - r) * TILE_H,
                                        TILE_W, TILE_H, tile.GetPixels());
                    }
                }

                sheet.Apply();
                var sheetPath = Path.Combine(outDir, "sheet_unity_look.png");
                File.WriteAllBytes(sheetPath, sheet.EncodeToPNG());
                Debug.Log($"{tag} look sheet captured -> {sheetPath} " +
                          $"({rigs.Count} rigs x {ANGLES.Length} angles)");
                return sheetPath;
            }
            catch (Exception e)
            {
                Debug.LogWarning($"{tag} look capture failed: {e.Message} " +
                                 "(usually means Unity is running -nographics)");
                return null;
            }
            finally
            {
                ShaderUtil.allowAsyncCompilation = prevAsync;
                foreach (var go in tempLights) if (go != null) UnityEngine.Object.DestroyImmediate(go);
                if (camGo != null) UnityEngine.Object.DestroyImmediate(camGo);
                if (rt != null) UnityEngine.Object.DestroyImmediate(rt);
                if (tile != null) UnityEngine.Object.DestroyImmediate(tile);
                if (sheet != null) UnityEngine.Object.DestroyImmediate(sheet);
                foreach (var kv in savedEnabled) if (kv.Key != null) kv.Key.enabled = kv.Value;
                foreach (var kv in savedProbeUsage) if (kv.Key != null) kv.Key.lightProbeUsage = kv.Value;
                RenderSettings.ambientMode = savedAmbientMode;
                RenderSettings.ambientLight = savedAmbient;
            }
        }

        struct LightRig
        {
            public string name;
            public Color ambient, background, sunColor, fill;
            public float sunIntensity, fillIntensity;
            public Vector3 sunEuler;

            public LightRig(string name, Color ambient, Color background,
                            Color sunColor, float sunIntensity, Vector3 sunEuler,
                            Color fill = default, float fillIntensity = 0f)
            {
                this.name = name; this.ambient = ambient; this.background = background;
                this.sunColor = sunColor; this.sunIntensity = sunIntensity;
                this.sunEuler = sunEuler; this.fill = fill; this.fillIntensity = fillIntensity;
            }
        }

        static GameObject MakeLight(string name, LightType type, Color color,
                                    float intensity, Quaternion rotation)
        {
            var go = new GameObject($"__AvatarPipelineLook_{name}") { hideFlags = HideFlags.HideAndDontSave };
            var light = go.AddComponent<Light>();
            light.type = type;
            light.color = color;
            light.intensity = intensity;
            light.shadows = LightShadows.Soft;
            go.transform.rotation = rotation;
            return go;
        }

        static Bounds ComputeRendererBounds(GameObject root)
        {
            var renderers = root.GetComponentsInChildren<Renderer>(includeInactive: false);
            if (renderers.Length == 0) return new Bounds(root.transform.position, Vector3.one);
            var b = renderers[0].bounds;
            for (int i = 1; i < renderers.Length; i++) b.Encapsulate(renderers[i].bounds);
            return b;
        }
    }
}
