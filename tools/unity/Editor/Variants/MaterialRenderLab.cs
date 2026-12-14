// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace AvatarPipeline.Variants
{
    /// <summary>Render lab spec (JSON). Schema: VARIANT-SPEC.md, section "Render lab spec".</summary>
    [Serializable]
    public class RenderLabSpec
    {
        public string root = "";
        /// <summary>Output folder name under Library/AvatarPipeline/renders/. Empty = spec file name.</summary>
        public string output_name = "";
        public Color background = new Color(0.12f, 0.12f, 0.14f, 1f);
        /// <summary>When false (default) every rig and shot is also rendered with the materials untouched.</summary>
        public bool skip_baseline;
        public RenderShot[] shots = new RenderShot[0];
        public LightingRig[] lighting_rigs = new LightingRig[0];
        public MaterialVariant[] variants = new MaterialVariant[0];
    }

    [Serializable]
    public class RenderShot
    {
        public string name = "full";
        /// <summary>Humanoid bone name ("Head"), renderer or object path/name, or empty for the whole avatar.</summary>
        public string target = "";
        /// <summary>Metres from the target; 0 = fit the target's bounds.</summary>
        public float distance;
        /// <summary>Degrees around the avatar; 0 = in front, 90 = the avatar's right side.</summary>
        public float yaw;
        /// <summary>Degrees above the target (positive looks down).</summary>
        public float pitch;
        public float fov = 30f;
        public int width = 900;
        public int height = 900;
    }

    [Serializable]
    public class LightingRig
    {
        public string name = "neutral";
        public Color ambient = new Color(0.35f, 0.35f, 0.38f, 1f);
        public RigLight[] lights = new RigLight[0];
    }

    [Serializable]
    public class RigLight
    {
        /// <summary>Directional light rotation relative to the avatar; y 180 lights the avatar's front.</summary>
        public Vector3 rotation = new Vector3(30f, 180f, 0f);
        public Color color = Color.white;
        public float intensity = 1f;
    }

    [Serializable]
    public class MaterialVariant
    {
        public string name = "";
        /// <summary>Material asset path; every slot on the root that uses it is varied.</summary>
        public string material = "";
        public string property = "";
        public float[] values = new float[0];
        public Color[] colors = new Color[0];
        /// <summary>Texture asset paths, or absolute file paths loaded without importing.</summary>
        public string[] textures = new string[0];
    }

    /// <summary>
    /// Renders material property variants on an avatar without changing any asset. Each
    /// value is applied to an in-memory copy of the material that temporarily replaces
    /// the original in the root's renderer slots; everything (slots, active states,
    /// lighting, shader compilation settings) is restored afterwards, so the scene and
    /// the material files are untouched.
    ///
    /// Output: Library/AvatarPipeline/renders/&lt;spec&gt;/&lt;rig&gt;__&lt;variant&gt;__&lt;value&gt;__&lt;shot&gt;.png
    /// plus index.json. Shaders are compiled synchronously during capture, and every
    /// image is checked for Unity's cyan "still compiling" placeholder and re-rendered
    /// when it shows up. Needs a graphics device (not -nographics).
    /// </summary>
    public static class MaterialRenderLab
    {
        const string Tool = "renderlab";
        public const string DefaultSpecPath = "Assets/AvatarPipeline/renderlab.json";
        public const string SpecArgName = "-renderSpec";
        const float CyanLimit = 0.002f;
        const int CaptureAttempts = 4;

        [MenuItem(VariantsPaths.MenuRoot + "Render Lab/Run Default Spec", false, 100)]
        static void Menu() { Run(DefaultSpecPath); }

        /// <summary>-executeMethod AvatarPipeline.Variants.MaterialRenderLab.RunBatch [-scene path] [-renderSpec path]</summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                return !Run(VariantsArgs.Get(SpecArgName) ?? DefaultSpecPath).StartsWith("ERROR", StringComparison.Ordinal);
            });
        }

        /// <summary>Renders every variant in the spec. Safe over Unity MCP (a long run can outlast the call timeout and still finish).</summary>
        public static string Run(string specPath)
        {
            if (string.IsNullOrEmpty(specPath)) specPath = DefaultSpecPath;
            if (EditorApplication.isPlayingOrWillChangePlaymode) return Fail("exit play mode first");
            if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null) return Fail("rendering needs a graphics device; run Unity without -nographics");

            var spec = LoadSpec(specPath);
            if (spec == null) return Fail(specPath + " could not be loaded (see the ERROR lines above)");

            var scene = SceneManager.GetActiveScene();
            string err;
            var root = SceneAvatars.FindUnique(scene, spec.root, out err);
            if (root == null) return Fail(err);

            var jobs = PrepareVariants(spec, root);
            if (jobs == null) return Fail("variant errors (see above); nothing was rendered");
            if (jobs.Count == 0 && spec.skip_baseline) return Fail("nothing to render: no variants and skip_baseline is true");

            string outName = VariantsPaths.SanitizeName(string.IsNullOrEmpty(spec.output_name) ? Path.GetFileNameWithoutExtension(specPath) : spec.output_name);
            string outDir = VariantsPaths.LibraryDir(Path.Combine("renders", outName));
            foreach (var old in Directory.GetFiles(outDir, "*.png")) File.Delete(old);

            var index = new RenderIndex { spec = specPath, root = root.name, generated_utc = DateTime.UtcNow.ToString("u") };
            var images = new List<RenderIndexEntry>();
            int cyanImages = 0;

            // ---- saved state ----
            bool asyncSetting = EditorSettings.asyncShaderCompilation;
            bool asyncAllowed = ShaderUtil.allowAsyncCompilation;
            var ambientMode = RenderSettings.ambientMode;
            var ambientLight = RenderSettings.ambientLight;
            float ambientIntensity = RenderSettings.ambientIntensity;
            bool fog = RenderSettings.fog;
            bool rootActive = root.activeSelf;
            var hidden = new Dictionary<GameObject, bool>();
            var originalMaterials = new Dictionary<Renderer, Material[]>();
            var temporary = new List<Object>();
            GameObject cameraObject = null;
            var lightObjects = new List<GameObject>();
            var probeUsage = new Dictionary<Renderer, LightProbeUsage>();

            try
            {
                EditorSettings.asyncShaderCompilation = false;
                ShaderUtil.allowAsyncCompilation = false;

                HideEverythingElse(root, hidden);
                // Renderers that blend baked light probes ignore the rig's ambient colour entirely
                // (measured: a flat red ambient left them unchanged, DynamicGI.UpdateEnvironment or
                // not). Sample the ambient probe for the capture instead; restored in finally.
                if (LightmapSettings.lightProbes != null && LightmapSettings.lightProbes.count > 0)
                {
                    foreach (var r in root.GetComponentsInChildren<Renderer>(true))
                    {
                        probeUsage[r] = r.lightProbeUsage;
                        r.lightProbeUsage = LightProbeUsage.Off;
                    }
                    VariantsLog.Info(Tool, "the scene has baked light probes; the avatar samples the rig's ambient instead for this capture");
                }
                if (!root.activeSelf) root.SetActive(true);
                RenderSettings.ambientMode = AmbientMode.Flat;
                RenderSettings.ambientIntensity = 1f;
                RenderSettings.fog = false;

                cameraObject = new GameObject("AvatarPipeline Render Lab Camera") { hideFlags = HideFlags.DontSave };
                var cam = cameraObject.AddComponent<Camera>();
                cam.enabled = false;
                cam.clearFlags = CameraClearFlags.SolidColor;
                var bg = spec.background;
                bg.a = 1f;
                cam.backgroundColor = bg;

                var shots = spec.shots.Length > 0 ? spec.shots : new[] { new RenderShot { name = "full", pitch = 5f } };
                var rigs = spec.lighting_rigs.Length > 0 ? spec.lighting_rigs : new[] { DefaultRig() };

                foreach (var job in jobs)
                    foreach (var slot in job.Slots)
                        if (!originalMaterials.ContainsKey(slot.Key)) originalMaterials[slot.Key] = slot.Key.sharedMaterials;

                foreach (var rig in rigs)
                {
                    foreach (var go in lightObjects) Object.DestroyImmediate(go);
                    lightObjects.Clear();
                    SetUpRig(rig, root.transform, lightObjects);
                    string rigName = VariantsPaths.SanitizeName(string.IsNullOrEmpty(rig.name) ? "rig" : rig.name);

                    if (!spec.skip_baseline)
                        cyanImages += Shoot(cam, root, shots, outDir, rigName, "baseline", "original", "", images);

                    foreach (var job in jobs)
                    {
                        for (int i = 0; i < job.Values.Count; i++)
                        {
                            var copy = new Material(job.Material) { name = job.Material.name + " (render lab)", hideFlags = HideFlags.DontSave };
                            temporary.Add(copy);
                            job.Values[i].Apply(copy, job.Property);
                            foreach (var group in job.Slots.GroupBy(s => s.Key))
                            {
                                var mats = originalMaterials[group.Key].ToArray();
                                foreach (var slot in group) mats[slot.Value] = copy;
                                group.Key.sharedMaterials = mats;
                            }
                            string label = i.ToString("00") + "-" + job.Values[i].Label;
                            cyanImages += Shoot(cam, root, shots, outDir, rigName, job.Name, label, job.Property, images);
                            foreach (var r in job.Slots.Select(s => s.Key).Distinct()) r.sharedMaterials = originalMaterials[r];
                        }
                    }
                }
            }
            catch (Exception e)
            {
                VariantsLog.Fail(Tool, e.GetType().Name + ": " + e.Message);
                Debug.LogException(e);
                return "ERROR: " + e.Message;
            }
            finally
            {
                foreach (var kv in originalMaterials)
                    if (kv.Key != null) kv.Key.sharedMaterials = kv.Value;
                foreach (var go in lightObjects)
                    if (go != null) Object.DestroyImmediate(go);
                if (cameraObject != null) Object.DestroyImmediate(cameraObject);
                foreach (var o in temporary)
                    if (o != null) Object.DestroyImmediate(o);
                foreach (var job in jobs ?? new List<VariantJob>())
                    foreach (var value in job.Values)
                        if (value.Texture != null && value.OwnsTexture) Object.DestroyImmediate(value.Texture);
                if (root != null && root.activeSelf != rootActive) root.SetActive(rootActive);
                foreach (var kv in hidden)
                    if (kv.Key != null) kv.Key.SetActive(kv.Value);
                foreach (var kv in probeUsage)
                    if (kv.Key != null) kv.Key.lightProbeUsage = kv.Value;
                RenderSettings.ambientMode = ambientMode;
                RenderSettings.ambientLight = ambientLight;
                RenderSettings.ambientIntensity = ambientIntensity;
                RenderSettings.fog = fog;
                EditorSettings.asyncShaderCompilation = asyncSetting;
                ShaderUtil.allowAsyncCompilation = asyncAllowed;
            }

            index.images = images.ToArray();
            File.WriteAllText(Path.Combine(outDir, "index.json"), JsonUtility.ToJson(index, true) + "\n");
            string relDir = VariantsPaths.ToProjectRelative(outDir) ?? outDir;
            if (cyanImages > 0)
                VariantsLog.Warn(Tool, cyanImages + " image(s) still show the cyan shader placeholder after " + CaptureAttempts + " attempts; run the lab again (shaders compile in the background after unlocks)");
            VariantsLog.Done(new JsonOut().Str("tool", "variants.renderlab").Str("spec", specPath).Str("root", root.name)
                .Str("out_dir", relDir).Num("images", images.Count).Num("cyan_images", cyanImages));
            return "render lab: " + images.Count + " image(s) in " + relDir + (cyanImages > 0 ? " (" + cyanImages + " with cyan placeholders)" : "");
        }

        static string Fail(string message)
        {
            VariantsLog.Fail(Tool, message);
            return "ERROR: " + message;
        }

        static LightingRig DefaultRig()
        {
            return new LightingRig
            {
                name = "neutral",
                ambient = new Color(0.35f, 0.35f, 0.38f, 1f),
                lights = new[] { new RigLight { rotation = new Vector3(30f, 160f, 0f), color = Color.white, intensity = 1.1f } }
            };
        }

        // ------------------------------------------------------------------ spec

        sealed class VariantValue
        {
            public float Number;
            public Color Colour;
            public Texture Texture;
            public bool OwnsTexture;
            public string Label;
            public int Kind; // 0 float, 1 colour, 2 texture

            public void Apply(Material material, string property)
            {
                if (Kind == 0) material.SetFloat(property, Number);
                else if (Kind == 1) material.SetColor(property, Colour);
                else material.SetTexture(property, Texture);
            }
        }

        sealed class VariantJob
        {
            public string Name;
            public Material Material;
            public string Property;
            public List<KeyValuePair<Renderer, int>> Slots = new List<KeyValuePair<Renderer, int>>();
            public List<VariantValue> Values = new List<VariantValue>();
        }

        /// <summary>Resolves materials, slots and values; null when any variant is invalid.</summary>
        static List<VariantJob> PrepareVariants(RenderLabSpec spec, GameObject root)
        {
            var jobs = new List<VariantJob>();
            int errors = 0;
            var renderers = root.GetComponentsInChildren<Renderer>(true);
            foreach (var v in spec.variants)
            {
                string label = "variant '" + v.name + "'";
                var material = string.IsNullOrEmpty(v.material) ? null : AssetDatabase.LoadAssetAtPath<Material>(v.material);
                if (material == null)
                {
                    VariantsLog.Error(Tool, label + ": no material asset at '" + v.material + "'");
                    errors++;
                    continue;
                }
                if (string.IsNullOrEmpty(v.property) || !material.HasProperty(v.property))
                {
                    VariantsLog.Error(Tool, label + ": material '" + material.name + "' has no property '" + v.property + "'"
                        + (PoiyomiLock.IsLocked(material) ? " (it is locked; " + PoiyomiLock.UnlockHint + ")" : ""));
                    errors++;
                    continue;
                }
                if (PoiyomiLock.IsLocked(material))
                    VariantsLog.Warn(Tool, label + ": '" + material.name + "' is a locked Poiyomi material, so property changes may not show; " + PoiyomiLock.UnlockHint);

                var job = new VariantJob { Name = VariantsPaths.SanitizeName(v.name), Material = material, Property = v.property };
                foreach (var r in renderers)
                {
                    var mats = r.sharedMaterials;
                    for (int i = 0; i < mats.Length; i++)
                        if (mats[i] == material) job.Slots.Add(new KeyValuePair<Renderer, int>(r, i));
                }
                if (job.Slots.Count == 0)
                {
                    VariantsLog.Error(Tool, label + ": no renderer under '" + root.name + "' uses " + v.material);
                    errors++;
                    continue;
                }

                foreach (var f in v.values)
                    job.Values.Add(new VariantValue { Kind = 0, Number = f, Label = f.ToString("0.###", CultureInfo.InvariantCulture) });
                foreach (var c in v.colors)
                    job.Values.Add(new VariantValue { Kind = 1, Colour = c, Label = "#" + ColorUtility.ToHtmlStringRGBA(c) });
                foreach (var t in v.textures)
                {
                    var value = LoadTexture(t);
                    if (value == null)
                    {
                        VariantsLog.Error(Tool, label + ": texture not found: " + t);
                        errors++;
                        continue;
                    }
                    job.Values.Add(value);
                }
                if (job.Values.Count == 0)
                {
                    VariantsLog.Error(Tool, label + ": needs at least one entry in values, colors or textures");
                    errors++;
                    continue;
                }
                jobs.Add(job);
                VariantsLog.Info(Tool, label + ": " + job.Values.Count + " value(s) of " + v.property + " on " + job.Slots.Count + " slot(s)");
            }
            if (errors > 0)
            {
                foreach (var job in jobs)
                    foreach (var value in job.Values)
                        if (value.OwnsTexture && value.Texture != null) Object.DestroyImmediate(value.Texture);
                return null;
            }
            return jobs;
        }

        /// <summary>Project texture assets load normally; other paths are read from disk without importing.</summary>
        static VariantValue LoadTexture(string path)
        {
            if (string.IsNullOrEmpty(path)) return null;
            string label = VariantsPaths.SanitizeName(Path.GetFileNameWithoutExtension(path));
            if (path.StartsWith("Assets/", StringComparison.Ordinal) || path.StartsWith("Packages/", StringComparison.Ordinal))
            {
                var asset = AssetDatabase.LoadAssetAtPath<Texture>(path);
                return asset == null ? null : new VariantValue { Kind = 2, Texture = asset, Label = label };
            }
            if (!Path.IsPathRooted(path) || !File.Exists(path)) return null;
            var texture = new Texture2D(2, 2, TextureFormat.RGBA32, true, false) { hideFlags = HideFlags.DontSave, name = label };
            if (!ImageConversion.LoadImage(texture, File.ReadAllBytes(path)))
            {
                Object.DestroyImmediate(texture);
                return null;
            }
            texture.Apply(true);
            return new VariantValue { Kind = 2, Texture = texture, OwnsTexture = true, Label = label };
        }

        static RenderLabSpec LoadSpec(string path)
        {
            var abs = VariantsPaths.ToAbsolute(path);
            if (!File.Exists(abs))
            {
                VariantsLog.Error(Tool, "render lab spec not found: " + path + " (copy examples/variants/renderlab.example.json)");
                return null;
            }
            string text = File.ReadAllText(abs);
            string parseError;
            var tree = JsonLint.Parse(text, out parseError);
            if (parseError != null)
            {
                VariantsLog.Error(Tool, path + ": " + parseError);
                return null;
            }

            var lint = new JsonLint();
            var top = lint.Object(tree, "renderlab", new[] { "root" }, new[] { "output_name", "background", "skip_baseline", "shots", "lighting_rigs", "variants" });
            lint.Expect(top, "root", JsonLint.Kind.String, "renderlab");
            lint.Expect(top, "output_name", JsonLint.Kind.String, "renderlab");
            lint.Expect(top, "skip_baseline", JsonLint.Kind.Bool, "renderlab");
            LintColor(lint, top, "background", "renderlab");

            var shotNodes = lint.ExpectArray(top, "shots", JsonLint.Kind.Object, "renderlab");
            var shotKeys = new List<Dictionary<string, object>>();
            if (shotNodes != null)
                for (int i = 0; i < shotNodes.Count; i++)
                {
                    string w = "shots[" + i + "]";
                    var s = lint.Object(shotNodes[i], w, new[] { "name" }, new[] { "target", "distance", "yaw", "pitch", "fov", "width", "height" });
                    lint.Expect(s, "name", JsonLint.Kind.String, w);
                    lint.Expect(s, "target", JsonLint.Kind.String, w);
                    foreach (var k in new[] { "distance", "yaw", "pitch", "fov", "width", "height" }) lint.Expect(s, k, JsonLint.Kind.Number, w);
                    shotKeys.Add(s ?? new Dictionary<string, object>());
                }

            var rigNodes = lint.ExpectArray(top, "lighting_rigs", JsonLint.Kind.Object, "renderlab");
            var rigKeys = new List<Dictionary<string, object>>();
            var lightKeys = new List<List<Dictionary<string, object>>>();
            if (rigNodes != null)
                for (int i = 0; i < rigNodes.Count; i++)
                {
                    string w = "lighting_rigs[" + i + "]";
                    var rig = lint.Object(rigNodes[i], w, new[] { "name" }, new[] { "ambient", "lights" });
                    lint.Expect(rig, "name", JsonLint.Kind.String, w);
                    LintColor(lint, rig, "ambient", w);
                    rigKeys.Add(rig ?? new Dictionary<string, object>());
                    var perLight = new List<Dictionary<string, object>>();
                    var lights = lint.ExpectArray(rig, "lights", JsonLint.Kind.Object, w);
                    if (lights != null)
                        for (int j = 0; j < lights.Count; j++)
                        {
                            string lw = w + ".lights[" + j + "]";
                            var l = lint.Object(lights[j], lw, new string[0], new[] { "rotation", "color", "intensity" });
                            lint.Expect(l, "intensity", JsonLint.Kind.Number, lw);
                            LintColor(lint, l, "color", lw);
                            var rot = lint.Expect(l, "rotation", JsonLint.Kind.Object, lw);
                            if (rot != null) lint.Object(rot, lw + ".rotation", new[] { "x", "y", "z" }, new string[0]);
                            perLight.Add(l ?? new Dictionary<string, object>());
                        }
                    lightKeys.Add(perLight);
                }

            var variantNodes = lint.ExpectArray(top, "variants", JsonLint.Kind.Object, "renderlab");
            if (variantNodes != null)
                for (int i = 0; i < variantNodes.Count; i++)
                {
                    string w = "variants[" + i + "]";
                    var v = lint.Object(variantNodes[i], w, new[] { "name", "material", "property" }, new[] { "values", "colors", "textures" });
                    lint.Expect(v, "name", JsonLint.Kind.String, w);
                    lint.Expect(v, "material", JsonLint.Kind.String, w);
                    lint.Expect(v, "property", JsonLint.Kind.String, w);
                    lint.ExpectArray(v, "values", JsonLint.Kind.Number, w);
                    lint.ExpectArray(v, "textures", JsonLint.Kind.String, w);
                    var colors = lint.ExpectArray(v, "colors", JsonLint.Kind.Object, w);
                    if (colors != null)
                        for (int j = 0; j < colors.Count; j++)
                            lint.Object(colors[j], w + ".colors[" + j + "]", new[] { "r", "g", "b" }, new[] { "a" });
                }

            foreach (var warning in lint.Warnings) VariantsLog.Warn(Tool, path + ": " + warning);
            foreach (var error in lint.Errors) VariantsLog.Error(Tool, path + ": " + error);
            if (lint.Errors.Count > 0) return null;

            var spec = JsonUtility.FromJson<RenderLabSpec>(text);
            if (spec == null) return null;
            if (spec.shots == null) spec.shots = new RenderShot[0];
            if (spec.lighting_rigs == null) spec.lighting_rigs = new LightingRig[0];
            if (spec.variants == null) spec.variants = new MaterialVariant[0];

            // keys that were left out get their documented defaults, whatever JsonUtility did
            if (top != null && !top.ContainsKey("background")) spec.background = new Color(0.12f, 0.12f, 0.14f, 1f);
            for (int i = 0; i < spec.shots.Length && i < shotKeys.Count; i++)
            {
                var s = spec.shots[i];
                var keys = shotKeys[i];
                if (!keys.ContainsKey("target")) s.target = "";
                if (!keys.ContainsKey("fov") || s.fov <= 1f) s.fov = 30f;
                if (!keys.ContainsKey("width") || s.width <= 0) s.width = 900;
                if (!keys.ContainsKey("height") || s.height <= 0) s.height = 900;
                if (!keys.ContainsKey("distance") || s.distance < 0f) s.distance = 0f;
            }
            for (int i = 0; i < spec.lighting_rigs.Length && i < rigKeys.Count; i++)
            {
                var rig = spec.lighting_rigs[i];
                if (!rigKeys[i].ContainsKey("ambient")) rig.ambient = new Color(0.35f, 0.35f, 0.38f, 1f);
                if (rig.lights == null) rig.lights = new RigLight[0];
                for (int j = 0; j < rig.lights.Length && j < lightKeys[i].Count; j++)
                {
                    var keys = lightKeys[i][j];
                    if (!keys.ContainsKey("rotation")) rig.lights[j].rotation = new Vector3(30f, 180f, 0f);
                    if (!keys.ContainsKey("color")) rig.lights[j].color = Color.white;
                    if (!keys.ContainsKey("intensity")) rig.lights[j].intensity = 1f;
                }
            }
            foreach (var v in spec.variants)
            {
                if (v.values == null) v.values = new float[0];
                if (v.colors == null) v.colors = new Color[0];
                if (v.textures == null) v.textures = new string[0];
            }
            if (variantNodes != null)
                for (int i = 0; i < spec.variants.Length && i < variantNodes.Count; i++)
                {
                    var node = variantNodes[i] as Dictionary<string, object>;
                    var colorNodes = node != null && node.ContainsKey("colors") ? node["colors"] as List<object> : null;
                    if (colorNodes == null) continue;
                    for (int j = 0; j < spec.variants[i].colors.Length && j < colorNodes.Count; j++)
                    {
                        var c = colorNodes[j] as Dictionary<string, object>;
                        if (c != null && !c.ContainsKey("a")) spec.variants[i].colors[j].a = 1f;
                    }
                }
            return spec;
        }

        static void LintColor(JsonLint lint, Dictionary<string, object> obj, string key, string where)
        {
            var node = lint.Expect(obj, key, JsonLint.Kind.Object, where);
            if (node != null) lint.Object(node, where + "." + key, new[] { "r", "g", "b" }, new[] { "a" });
        }

        // ------------------------------------------------------------------ rendering

        /// <summary>Deactivates every object that is not the root, one of its ancestors, or inside it.</summary>
        static void HideEverythingElse(GameObject root, Dictionary<GameObject, bool> hidden)
        {
            var keep = new HashSet<Transform>();
            for (var t = root.transform; t != null; t = t.parent) keep.Add(t);

            foreach (var top in root.scene.GetRootGameObjects())
            {
                if (keep.Contains(top.transform)) continue;
                hidden[top] = top.activeSelf;
                if (top.activeSelf) top.SetActive(false);
            }
            for (var t = root.transform; t.parent != null; t = t.parent)
            {
                foreach (Transform sibling in t.parent)
                {
                    if (sibling == t) continue;
                    hidden[sibling.gameObject] = sibling.gameObject.activeSelf;
                    if (sibling.gameObject.activeSelf) sibling.gameObject.SetActive(false);
                }
                if (!t.parent.gameObject.activeSelf)
                {
                    hidden[t.parent.gameObject] = false;
                    t.parent.gameObject.SetActive(true);
                }
            }
        }

        static void SetUpRig(LightingRig rig, Transform avatar, List<GameObject> lightObjects)
        {
            var ambient = rig.ambient;
            ambient.a = 1f;
            RenderSettings.ambientLight = ambient;
            foreach (var l in rig.lights ?? new RigLight[0])
            {
                var go = new GameObject("AvatarPipeline Render Lab Light") { hideFlags = HideFlags.DontSave };
                go.transform.rotation = avatar.rotation * Quaternion.Euler(l.rotation);
                var light = go.AddComponent<Light>();
                light.type = LightType.Directional;
                var color = l.color;
                color.a = 1f;
                light.color = color;
                light.intensity = l.intensity;
                light.shadows = LightShadows.None;
                lightObjects.Add(go);
            }
        }

        /// <summary>Renders every shot for the current material state. Returns the number of images that stayed cyan.</summary>
        static int Shoot(Camera cam, GameObject root, RenderShot[] shots, string outDir, string rig, string variant, string value, string property, List<RenderIndexEntry> images)
        {
            int cyanImages = 0;
            foreach (var shot in shots)
            {
                Vector3 point;
                float radius;
                if (!ResolveTarget(root, shot.target, out point, out radius))
                {
                    VariantsLog.Error(Tool, "shot '" + shot.name + "': target '" + shot.target + "' not found under '" + root.name + "'; skipped");
                    continue;
                }
                PlaceCamera(cam, root.transform, shot, point, radius);

                Texture2D image = null;
                float cyan = 1f;
                for (int attempt = 0; attempt < CaptureAttempts; attempt++)
                {
                    CompileVisibleMaterials(root);
                    if (image != null) Object.DestroyImmediate(image);
                    Capture(cam, shot.width, shot.height, false);
                    image = Capture(cam, shot.width, shot.height, true);
                    cyan = CyanFraction(image);
                    if (cyan < CyanLimit) break;
                }
                string file = VariantsPaths.SanitizeName(rig + "__" + variant + "__" + value + "__" + shot.name) + ".png";
                File.WriteAllBytes(Path.Combine(outDir, file), image.EncodeToPNG());
                Object.DestroyImmediate(image);
                bool isCyan = cyan >= CyanLimit;
                if (isCyan) cyanImages++;
                images.Add(new RenderIndexEntry { file = file, rig = rig, variant = variant, property = property, value = value, shot = shot.name, cyan_placeholder = isCyan });
                VariantsLog.Info(Tool, "rendered " + file + (isCyan ? " (cyan placeholder still visible)" : ""));
            }
            return cyanImages;
        }

        static bool ResolveTarget(GameObject root, string target, out Vector3 point, out float radius)
        {
            point = root.transform.position;
            radius = 0f;
            if (string.IsNullOrEmpty(target))
            {
                bool any = false;
                var bounds = new Bounds();
                foreach (var r in root.GetComponentsInChildren<Renderer>(false))
                {
                    if (!r.enabled) continue;
                    if (!any) bounds = r.bounds;
                    else bounds.Encapsulate(r.bounds);
                    any = true;
                }
                if (!any) return false;
                point = bounds.center;
                radius = bounds.extents.magnitude;
                return true;
            }

            HumanBodyBones bone;
            if (Enum.TryParse(target, true, out bone) && bone != HumanBodyBones.LastBone)
            {
                var t = AvatarBones.Find(root, bone);
                if (t != null)
                {
                    point = t.position;
                    return true;
                }
            }

            var found = HierarchyQuery.Resolve(root.transform, target);
            if (found.Count == 0) return false;
            var renderer = found[0].GetComponent<Renderer>();
            if (renderer != null)
            {
                point = renderer.bounds.center;
                radius = renderer.bounds.extents.magnitude;
            }
            else
            {
                point = found[0].position;
            }
            return true;
        }

        static void PlaceCamera(Camera cam, Transform avatar, RenderShot shot, Vector3 point, float radius)
        {
            float verticalFov = Mathf.Clamp(shot.fov, 1f, 170f);
            float aspect = (float)shot.width / Mathf.Max(1, shot.height);
            float horizontalFov = 2f * Mathf.Atan(Mathf.Tan(verticalFov * 0.5f * Mathf.Deg2Rad) * aspect) * Mathf.Rad2Deg;
            float fitFov = Mathf.Min(verticalFov, horizontalFov);
            float distance = shot.distance > 0f ? shot.distance
                : radius > 0f ? radius / Mathf.Sin(fitFov * 0.5f * Mathf.Deg2Rad) * 1.05f
                : 0.6f;

            var direction = avatar.rotation * (Quaternion.Euler(-shot.pitch, shot.yaw, 0f) * Vector3.forward);
            cam.transform.position = point + direction * distance;
            cam.transform.rotation = Quaternion.LookRotation(point - cam.transform.position, avatar.up);
            cam.fieldOfView = verticalFov;
            cam.nearClipPlane = Mathf.Max(0.005f, distance * 0.01f);
            cam.farClipPlane = distance + radius * 4f + 20f;
        }

        /// <summary>Synchronously compiles every pass the visible materials need.</summary>
        internal static void CompileVisibleMaterials(GameObject root)
        {
            foreach (var r in root.GetComponentsInChildren<Renderer>(false))
            {
                foreach (var m in r.sharedMaterials)
                {
                    if (m == null || m.shader == null) continue;
                    for (int pass = 0; pass < m.passCount; pass++)
                        if (!ShaderUtil.IsPassCompiled(m, pass)) ShaderUtil.CompilePass(m, pass, true);
                }
            }
        }

        internal static Texture2D Capture(Camera cam, int width, int height, bool read)
        {
            var rt = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB) { antiAliasing = 8 };
            var previous = RenderTexture.active;
            try
            {
                cam.targetTexture = rt;
                cam.Render();
                if (!read) return null;
                RenderTexture.active = rt;
                var image = new Texture2D(width, height, TextureFormat.RGB24, false);
                image.ReadPixels(new Rect(0, 0, width, height), 0, 0);
                image.Apply();
                return image;
            }
            finally
            {
                cam.targetTexture = null;
                RenderTexture.active = previous;
                rt.Release();
                Object.DestroyImmediate(rt);
            }
        }

        /// <summary>Share of pixels in Unity's flat cyan "shader compiling" colour.</summary>
        internal static float CyanFraction(Texture2D image)
        {
            var pixels = image.GetPixels32();
            if (pixels.Length == 0) return 0f;
            int cyan = 0;
            foreach (var p in pixels)
                if (p.r <= 8 && p.g >= 247 && p.b >= 247) cyan++;
            return (float)cyan / pixels.Length;
        }

        [Serializable]
        public class RenderIndex
        {
            public string spec = "";
            public string root = "";
            public string generated_utc = "";
            public RenderIndexEntry[] images = new RenderIndexEntry[0];
        }

        [Serializable]
        public class RenderIndexEntry
        {
            public string file = "";
            public string rig = "";
            public string variant = "";
            public string property = "";
            public string value = "";
            public string shot = "";
            public bool cyan_placeholder;
        }
    }
}
