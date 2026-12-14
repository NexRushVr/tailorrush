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
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// One side-by-side reference sheet of every colorway: the main root plus each variant in
    /// variants.json that swaps materials, front and back, the way the avatar looks in game.
    ///
    /// What makes it "in game" rather than "editor rest state":
    ///   * The VRCFury resting state is reproduced on a temporary copy: every Toggle's off
    ///     state first (objects a toggle turns on are hidden), then the on state of default-on
    ///     toggles and of sliders at their default position (material properties lerped from
    ///     the material's rest value, blendshapes, material swaps). A slider whose rest value
    ///     is black (a two-way hue or saturation slider) therefore renders at its in-game
    ///     default. Logic checked against VRCFury 1.1430 (ToggleBuilder / RestingStateService).
    ///   * Each variant's recipe (drop, set_active, material_swaps, blendshapes) is applied to
    ///     the copy, so the variant roots don't need to be rebuilt first.
    ///   * Skinned meshes are baked (BakeMesh(mesh, false), a unit-scale proxy at the renderer's
    ///     position and rotation), because the editor's skinned render path serves a stale pose.
    ///   * Arms are lowered from a T-pose towards an A-pose using the humanoid bones.
    ///
    /// Nothing in the open scene is touched: the root is copied into a preview scene with its
    /// own lights, and every material change happens on in-memory copies. Proxies sample the
    /// ambient probe only (light probes off), so baked probes in the scene can't override the
    /// sheet's lighting. Needs a graphics device (no -nographics).
    ///
    /// Output (default Library/AvatarPipeline/colorway-sheet/&lt;root&gt;/): &lt;index&gt;_&lt;view&gt;.png tiles,
    /// colorway_sheet.png (columns = colorways, rows = views, no labels) and sheet.json (labels,
    /// views, files). `python tools/run.py colorway_sheet stitch &lt;dir&gt;` crops and labels it.
    /// </summary>
    public static class ColorwaySheet
    {
        const string Tool = "colorway-sheet";
        public const string OutArg = "-sheetOut";
        public const string HideArg = "-sheetHide";
        public const string ViewsArg = "-sheetViews";
        public const string SheetFile = "colorway_sheet.png";
        public const string IndexFile = "sheet.json";
        const int TileW = 640;
        const int TileH = 1100;
        const float Fov = 24f;
        const float ArmDropDegrees = 62f;   // below horizontal; a T-pose arm ends roughly at an A-pose

        static readonly Dictionary<string, float> ViewYaw = new Dictionary<string, float>
        {
            { "front", 0f }, { "back", 180f }, { "left", -90f }, { "right", 90f }, { "threequarter", 35f },
        };

        [MenuItem(VariantsPaths.MenuRoot + "Colorways/Render Colorway Sheet", false, 42)]
        static void Menu()
        {
            string sheetPath;
            var result = Render(null, null, null, null, null, out sheetPath);
            if (!result.StartsWith("ERROR", StringComparison.Ordinal) && !Application.isBatchMode && !string.IsNullOrEmpty(sheetPath))
                EditorUtility.RevealInFinder(sheetPath);   // Library/AvatarPipeline/colorway-sheet/<root>/colorway_sheet.png
        }

        /// <summary>
        /// -executeMethod AvatarPipeline.Variants.ColorwaySheet.RunBatch (needs graphics)
        ///   [-scene path] [-variantSpec path] [-sheetOut dir] [-sheetHide "BaseLayer,Armature/Prop"]
        ///   [-sheetViews front,back] [-variant "name"]...
        /// </summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                var only = VariantsArgs.GetAll("-variant");
                var result = Render(null, VariantsArgs.Get(OutArg), VariantsArgs.Get(HideArg), VariantsArgs.Get(ViewsArg),
                                    only.Count > 0 ? string.Join(";", only.ToArray()) : null);
                return !result.StartsWith("ERROR", StringComparison.Ordinal);
            });
        }

        /// <summary>
        /// Renders the sheet. specPath: variants.json (default Assets/AvatarPipeline/variants.json;
        /// without it only the main root is rendered). outDir: absolute or project-relative.
        /// hide: comma-separated names, paths or globs hidden on every colorway (base layer to hide
        /// that the outfit replaces, a prop). views: comma list of front, back, left, right,
        /// threequarter. variants: ';'-separated variant names (default: every variant that swaps
        /// materials). Safe over Unity MCP; a long sheet can outlast the call and still finish.
        /// </summary>
        public static string Render(string specPath = null, string outDir = null, string hide = null, string views = null, string variants = null)
        {
            string sheetPath;
            return Render(specPath, outDir, hide, views, variants, out sheetPath);
        }

        /// <summary>As above; sheetPath receives the written colorway_sheet.png (null on failure).</summary>
        static string Render(string specPath, string outDir, string hide, string views, string variants, out string sheetPath)
        {
            sheetPath = null;
            if (EditorApplication.isPlayingOrWillChangePlaymode) return Fail("exit play mode first");
            if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null) return Fail("no graphics device (Unity runs -nographics); run with graphics");

            var viewList = (string.IsNullOrEmpty(views) ? "front,back" : views).Split(',').Select(v => v.Trim().ToLowerInvariant()).Where(v => v.Length > 0).ToList();
            foreach (var v in viewList)
                if (!ViewYaw.ContainsKey(v)) return Fail("unknown view '" + v + "' (use " + string.Join(", ", ViewYaw.Keys.ToArray()) + ")");

            // ---- spec and entries ----
            specPath = VariantSpecIO.ResolvePath(specPath);
            VariantSpec spec = null;
            if (File.Exists(VariantsPaths.ToAbsolute(specPath)))
            {
                var errors = new List<string>();
                spec = VariantSpecIO.Load(specPath, errors, new List<string>());
                foreach (var e in errors) VariantsLog.Error(Tool, "spec: " + e);
                if (spec == null || errors.Count > 0) return Fail(specPath + " has errors; run Validate Spec");
            }
            string err;
            var root = QueueAudit.ResolveMainRoot(spec != null ? spec.main_root : null, out err);
            if (root == null) return Fail(err);

            var wanted = string.IsNullOrEmpty(variants) ? null
                : new HashSet<string>(variants.Split(';').Select(s => s.Trim()).Where(s => s.Length > 0));
            var entries = new List<KeyValuePair<string, List<VariantDefinition>>>();
            entries.Add(new KeyValuePair<string, List<VariantDefinition>>(root.name, new List<VariantDefinition>()));
            if (spec != null)
            {
                foreach (var v in spec.variants)
                {
                    if (v == null || string.IsNullOrEmpty(v.name)) continue;
                    bool pick = wanted != null ? wanted.Contains(v.name)
                        : v.material_swaps != null && v.material_swaps.Length > 0 && string.IsNullOrEmpty(v.platform_pair_of);
                    if (!pick) continue;
                    var chain = Chain(spec, v);
                    if (chain == null)
                    {
                        VariantsLog.Warn(Tool, "variant '" + v.name + "': its source chain does not lead back to '" + spec.main_root + "' (skipped)");
                        continue;
                    }
                    entries.Add(new KeyValuePair<string, List<VariantDefinition>>(v.name, chain));
                }
                if (wanted != null)
                    foreach (var w in wanted)
                        if (spec.Find(w) == null) VariantsLog.Warn(Tool, "no variant named '" + w + "' in " + specPath);
            }
            else
            {
                VariantsLog.Info(Tool, specPath + " not found: rendering '" + root.name + "' only");
            }

            outDir = string.IsNullOrEmpty(outDir) ? DefaultOutDir(root.name) : VariantsPaths.ToAbsolute(outDir);
            Directory.CreateDirectory(outDir);
            foreach (var old in Directory.GetFiles(outDir, "*.png")) File.Delete(old);
            var hideList = (hide ?? "").Split(',').Select(s => s.Trim()).Where(s => s.Length > 0).ToList();

            // ---- render ----
            bool asyncSetting = EditorSettings.asyncShaderCompilation;
            bool asyncAllowed = ShaderUtil.allowAsyncCompilation;
            var preview = EditorSceneManager.NewPreviewScene();
            var temporary = new List<Object>();
            var tiles = new List<string>();
            int cyanImages = 0, defaults = 0;
            bool lightingOverridden = false;
            Texture2D sheet = null;
            try
            {
                EditorSettings.asyncShaderCompilation = false;
                ShaderUtil.allowAsyncCompilation = false;

                AddLight(preview, "key", new Vector3(30f, 200f, 0f), 1.0f);
                AddLight(preview, "fill", new Vector3(15f, 140f, 0f), 0.45f);
                var camGo = new GameObject("__ColorwaySheetCamera");
                SceneManager.MoveGameObjectToScene(camGo, preview);
                var cam = camGo.AddComponent<Camera>();
                cam.scene = preview;
                cam.cameraType = CameraType.Preview;
                cam.enabled = false;
                cam.clearFlags = CameraClearFlags.SolidColor;
                cam.backgroundColor = new Color(0.13f, 0.13f, 0.15f, 1f);
                cam.fieldOfView = Fov;
                cam.aspect = (float)TileW / TileH;

                sheet = new Texture2D(TileW * entries.Count, TileH * viewList.Count, TextureFormat.RGB24, false);
                Bounds? frame = null;
                for (int e = 0; e < entries.Count; e++)
                {
                    var holder = new GameObject("__ColorwaySheetHolder");
                    SceneManager.MoveGameObjectToScene(holder, preview);
                    try
                    {
                        var clone = Object.Instantiate(root);
                        SceneManager.MoveGameObjectToScene(clone, preview);
                        clone.transform.SetParent(holder.transform, false);
                        clone.transform.localPosition = Vector3.zero;
                        clone.transform.localRotation = Quaternion.identity;
                        clone.name = root.name;

                        clone.SetActive(true);

                        var removedToggles = new HashSet<string>();
                        foreach (var def in entries[e].Value)
                            ApplyRecipe(clone, def, removedToggles, entries[e].Key);
                        CopyMaterials(clone, temporary);
                        defaults = ApplyVrcFuryRestingState(clone, removedToggles, temporary);
                        // after the resting state, so a default-on toggle can't bring a hidden piece back
                        foreach (var pattern in hideList)
                            foreach (var t in HierarchyQuery.Resolve(clone.transform, pattern)) t.gameObject.SetActive(false);
                        LowerArms(clone);
                        var bounds = BuildProxies(clone, holder, temporary);
                        if (bounds == null)
                        {
                            VariantsLog.Error(Tool, entries[e].Key + ": nothing visible to render (skipped)");
                            continue;
                        }
                        if (frame == null) frame = bounds;   // one framing for every column keeps the scale equal

                        for (int vi = 0; vi < viewList.Count; vi++)
                        {
                            PlaceCamera(cam, frame.Value, ViewYaw[viewList[vi]]);
                            Texture2D image = null;
                            float cyan = 1f;
                            for (int attempt = 0; attempt < 4; attempt++)
                            {
                                MaterialRenderLab.CompileVisibleMaterials(holder);
                                if (image != null) Object.DestroyImmediate(image);
                                Unsupported.SetOverrideLightingSettings(preview);
                                lightingOverridden = true;
                                RenderSettings.ambientMode = AmbientMode.Flat;
                                RenderSettings.ambientLight = new Color(0.42f, 0.41f, 0.44f);
                                RenderSettings.fog = false;
                                MaterialRenderLab.Capture(cam, TileW, TileH, false);   // warm-up frame
                                image = MaterialRenderLab.Capture(cam, TileW, TileH, true);
                                Unsupported.RestoreOverrideLightingSettings();
                                lightingOverridden = false;
                                cyan = MaterialRenderLab.CyanFraction(image);
                                if (cyan < 0.002f) break;
                            }
                            string file = e + "_" + viewList[vi] + ".png";
                            File.WriteAllBytes(Path.Combine(outDir, file), image.EncodeToPNG());
                            sheet.SetPixels(e * TileW, (viewList.Count - 1 - vi) * TileH, TileW, TileH, image.GetPixels());
                            Object.DestroyImmediate(image);
                            tiles.Add(file);
                            if (cyan >= 0.002f) cyanImages++;
                        }
                        VariantsLog.Info(Tool, "rendered '" + entries[e].Key + "' (" + defaults + " VRCFury resting-state change(s))");
                    }
                    finally
                    {
                        Object.DestroyImmediate(holder);
                    }
                }

                sheet.Apply();
                File.WriteAllBytes(Path.Combine(outDir, SheetFile), sheet.EncodeToPNG());
                File.WriteAllText(Path.Combine(outDir, IndexFile), IndexJson(root.name, entries.Select(k => k.Key).ToList(), viewList) + "\n");
            }
            catch (Exception ex)
            {
                Debug.LogException(ex);
                return Fail(ex.GetType().Name + ": " + ex.Message);
            }
            finally
            {
                if (lightingOverridden) Unsupported.RestoreOverrideLightingSettings();
                foreach (var o in temporary) if (o != null) Object.DestroyImmediate(o);
                if (sheet != null) Object.DestroyImmediate(sheet);
                EditorSceneManager.ClosePreviewScene(preview);
                EditorSettings.asyncShaderCompilation = asyncSetting;
                ShaderUtil.allowAsyncCompilation = asyncAllowed;
            }

            if (cyanImages > 0)
                VariantsLog.Warn(Tool, cyanImages + " tile(s) still show the cyan compile placeholder; run it again (shaders compile in the background after unlocks)");
            sheetPath = Path.Combine(outDir, SheetFile).Replace('\\', '/');
            VariantsLog.Done(new JsonOut().Str("tool", "variants.colorway-sheet").Str("root", root.name).Num("colorways", entries.Count)
                .Strs("views", viewList).Str("sheet", sheetPath).Str("out_dir", outDir.Replace('\\', '/')).Num("cyan_tiles", cyanImages));
            return "colorway sheet: " + entries.Count + " colorway(s) x " + viewList.Count + " view(s) -> " + sheetPath;
        }

        // ------------------------------------------------------------------ recipe

        /// <summary>The variant and its sources up to the main root, source first; null when the chain is broken.</summary>
        static List<VariantDefinition> Chain(VariantSpec spec, VariantDefinition v)
        {
            var chain = new List<VariantDefinition>();
            var cur = v;
            for (int guard = 0; guard < 16 && cur != null; guard++)
            {
                chain.Insert(0, cur);
                string src = spec.SourceOf(cur);
                if (src == spec.main_root) return chain;
                cur = spec.Find(src);
            }
            return null;
        }

        static void ApplyRecipe(GameObject clone, VariantDefinition v, HashSet<string> removedToggles, string label)
        {
            foreach (var p in v.drop ?? new string[0])
                foreach (var t in HierarchyQuery.Resolve(clone.transform, p)) Object.DestroyImmediate(t.gameObject);
            foreach (var s in v.set_active ?? new ActiveState[0])
                foreach (var t in HierarchyQuery.Resolve(clone.transform, s.path)) t.gameObject.SetActive(s.active);
            foreach (var t in v.remove_vrcfury_toggles ?? new string[0]) removedToggles.Add(t);

            foreach (var swap in v.material_swaps ?? new MaterialSwap[0])
            {
                var to = string.IsNullOrEmpty(swap.to) ? null : AssetDatabase.LoadAssetAtPath<Material>(swap.to);
                if (to == null)
                {
                    VariantsLog.Warn(Tool, label + ": material swap target '" + swap.to + "' not found (generate it first)");
                    continue;
                }
                Material fromMat = !string.IsNullOrEmpty(swap.from) && swap.from.EndsWith(".mat", StringComparison.OrdinalIgnoreCase)
                    ? AssetDatabase.LoadAssetAtPath<Material>(swap.from) : null;
                string fromName = !string.IsNullOrEmpty(swap.from) && fromMat == null ? swap.from : null;
                foreach (var r in HierarchyQuery.ResolveRenderers(clone.transform, swap.renderer))
                {
                    var mats = r.sharedMaterials;
                    bool changed = false;
                    for (int i = 0; i < mats.Length; i++)
                    {
                        if (swap.slot >= 0 && i != swap.slot) continue;
                        bool match = fromMat != null ? mats[i] == fromMat
                            : fromName != null ? mats[i] != null && mats[i].name == fromName
                            : swap.slot >= 0;
                        if (!match) continue;
                        mats[i] = to;
                        changed = true;
                    }
                    if (changed) r.sharedMaterials = mats;
                }
            }

            foreach (var b in v.blendshapes ?? new BlendshapeWeight[0])
            {
                var targets = string.IsNullOrEmpty(b.renderer) || b.renderer == "*"
                    ? clone.GetComponentsInChildren<SkinnedMeshRenderer>(true).ToList()
                    : HierarchyQuery.ResolveRenderers(clone.transform, b.renderer).OfType<SkinnedMeshRenderer>().ToList();
                foreach (var smr in targets)
                {
                    if (smr.sharedMesh == null) continue;
                    int idx = smr.sharedMesh.GetBlendShapeIndex(b.shape);
                    if (idx >= 0) smr.SetBlendShapeWeight(idx, b.weight);
                }
            }
        }

        /// <summary>Every renderer of the copy gets in-memory material copies, so defaults never touch an asset.</summary>
        static void CopyMaterials(GameObject clone, List<Object> temporary)
        {
            foreach (var r in clone.GetComponentsInChildren<Renderer>(true))
            {
                var src = r.sharedMaterials;
                var copies = new Material[src.Length];
                for (int i = 0; i < src.Length; i++)
                {
                    if (src[i] == null) continue;
                    copies[i] = new Material(src[i]) { name = src[i].name, hideFlags = HideFlags.DontSave };
                    temporary.Add(copies[i]);
                }
                r.sharedMaterials = copies;
            }
        }

        // ------------------------------------------------------------------ VRCFury resting state

        sealed class ToggleInfo
        {
            public SerializedProperty Actions;
            public bool IncludeInRest;
            public bool Slider;
            public float Fraction;
        }

        /// <summary>
        /// Reproduces VRCFury's resting state on the copy: off state of every toggle, then the on
        /// state of toggles included in rest (default-on, sliders unless "inactive at zero" at 0,
        /// both flipped by "invert rest logic"). Returns the number of changes made.
        /// </summary>
        static int ApplyVrcFuryRestingState(GameObject clone, HashSet<string> removed, List<Object> temporary)
        {
            if (!VrcFuryToggles.VrcFuryInstalled) return 0;
            var toggles = new List<ToggleInfo>();
            var keepAlive = new List<SerializedObject>();
            foreach (var c in VrcFuryToggles.All(clone))
            {
                var so = new SerializedObject(c);
                keepAlive.Add(so);
                var content = VrcFuryToggles.ToggleContent(so);
                if (content == null) continue;
                var name = content.FindPropertyRelative("name");
                if (name != null && removed.Contains(name.stringValue)) continue;
                bool slider = Bool(content, "slider");
                float def = Float(content, "defaultSliderValue");
                bool include = slider ? (!Bool(content, "sliderInactiveAtZero") || def > 0f) : Bool(content, "defaultOn");
                if (Bool(content, "invertRestLogic")) include = !include;
                var actions = content.FindPropertyRelative("state.actions");
                if (actions == null || !actions.isArray) continue;
                toggles.Add(new ToggleInfo { Actions = actions, IncludeInRest = include, Slider = slider, Fraction = slider ? Mathf.Clamp01(def) : 1f });
            }

            var original = new Dictionary<GameObject, bool>();
            foreach (var t in toggles)
                foreach (var a in Elements(t.Actions))
                {
                    var obj = ObjectOf(a);
                    if (obj != null && !original.ContainsKey(obj)) original[obj] = obj.activeSelf;
                }

            int changes = 0;
            // pass 1: every toggle's off state (only object toggles change anything; off = rest for the rest)
            foreach (var t in toggles)
                foreach (var a in Elements(t.Actions))
                {
                    var obj = ObjectOf(a);
                    if (obj == null) continue;
                    int mode = ModeOf(a);
                    bool state = mode == 0 ? false : mode == 1 ? true : original[obj];
                    if (obj.activeSelf != state) { obj.SetActive(state); changes++; }
                }
            // pass 2: the on state of toggles included in rest
            foreach (var t in toggles)
            {
                if (!t.IncludeInRest) continue;
                foreach (var a in Elements(t.Actions))
                {
                    string type = a.managedReferenceFullTypename ?? "";
                    if (type.EndsWith("ObjectToggleAction", StringComparison.Ordinal))
                    {
                        var obj = ObjectOf(a);
                        if (obj == null) continue;
                        int mode = ModeOf(a);
                        bool state = mode == 0 ? true : mode == 1 ? false : !original[obj];
                        if (obj.activeSelf != state) { obj.SetActive(state); changes++; }
                    }
                    else if (type.EndsWith("MaterialPropertyAction", StringComparison.Ordinal))
                    {
                        changes += ApplyMaterialProperty(clone, a, t.Fraction);
                    }
                    else if (type.EndsWith("BlendShapeAction", StringComparison.Ordinal))
                    {
                        changes += ApplyBlendShape(clone, a, t.Slider, t.Fraction);
                    }
                    else if (type.EndsWith("MaterialAction", StringComparison.Ordinal))
                    {
                        changes += ApplyMaterialSwap(a, temporary);
                    }
                }
            }
            return changes;
        }

        static int ApplyMaterialProperty(GameObject clone, SerializedProperty a, float fraction)
        {
            var propName = a.FindPropertyRelative("propertyName");
            if (propName == null || string.IsNullOrEmpty(propName.stringValue)) return 0;
            string prop = propName.stringValue;
            var typeProp = a.FindPropertyRelative("propertyType");
            int type = typeProp != null ? typeProp.enumValueIndex : 4;   // Float, Color, Vector, St, LegacyAuto
            IEnumerable<Renderer> targets;
            if (Bool(a, "affectAllMeshes")) targets = clone.GetComponentsInChildren<Renderer>(true);
            else
            {
                var go = a.FindPropertyRelative("renderer2");
                var target = go != null ? go.objectReferenceValue as GameObject : null;
                if (target == null)
                {
                    // Older data carries only the legacy Renderer field; VRCFury migrates it to
                    // renderer2 when it loads, so read it the same way (vrcfury-scripting.md).
                    var legacy = a.FindPropertyRelative("renderer");
                    var legacyRef = legacy != null && legacy.propertyType == SerializedPropertyType.ObjectReference
                        ? legacy.objectReferenceValue : null;
                    var legacyComponent = legacyRef as Component;
                    target = legacyComponent != null ? legacyComponent.gameObject : legacyRef as GameObject;
                }
                if (target == null) return 0;
                targets = target.GetComponents<Renderer>();
            }
            int n = 0;
            foreach (var r in targets)
                foreach (var m in r.sharedMaterials)   // a renderer-level property reaches every slot that has it
                {
                    if (m == null || !m.HasProperty(prop)) continue;
                    if (type == 1 && m.HasColor(prop))
                    {
                        var c = a.FindPropertyRelative("valueColor");
                        if (c != null) { m.SetColor(prop, Color.Lerp(m.GetColor(prop), c.colorValue, fraction)); n++; }
                    }
                    else if (type == 2 && m.HasVector(prop))
                    {
                        var v = a.FindPropertyRelative("valueVector");
                        if (v != null) { m.SetVector(prop, Vector4.Lerp(m.GetVector(prop), v.vector4Value, fraction)); n++; }
                    }
                    else if ((type == 0 || type == 4) && m.HasFloat(prop))
                    {
                        float rest = m.GetFloat(prop);
                        m.SetFloat(prop, rest + fraction * (Float(a, "value") - rest));
                        n++;
                    }
                }
            return n;
        }

        static int ApplyBlendShape(GameObject clone, SerializedProperty a, bool slider, float fraction)
        {
            var shapeProp = a.FindPropertyRelative("blendShape");
            if (shapeProp == null || string.IsNullOrEmpty(shapeProp.stringValue)) return 0;
            float value = Float(a, "blendShapeValue");
            var rProp = a.FindPropertyRelative("renderer");
            var single = rProp != null ? rProp.objectReferenceValue as SkinnedMeshRenderer : null;
            var targets = Bool(a, "allRenderers") || single == null
                ? clone.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                : new[] { single };
            int n = 0;
            foreach (var smr in targets)
            {
                if (smr == null || smr.sharedMesh == null) continue;
                int idx = smr.sharedMesh.GetBlendShapeIndex(shapeProp.stringValue);
                if (idx < 0) continue;
                float rest = smr.GetBlendShapeWeight(idx);
                smr.SetBlendShapeWeight(idx, slider ? rest + fraction * (value - rest) : value);
                n++;
            }
            return n;
        }

        static int ApplyMaterialSwap(SerializedProperty a, List<Object> temporary)
        {
            var rProp = a.FindPropertyRelative("renderer");
            var r = rProp != null ? rProp.objectReferenceValue as Renderer : null;
            var idxProp = a.FindPropertyRelative("materialIndex");
            var objRef = a.FindPropertyRelative("mat.objRef");
            var mat = objRef != null ? objRef.objectReferenceValue as Material : null;
            if (mat == null)
            {
                var id = a.FindPropertyRelative("mat.id");
                if (id != null && !string.IsNullOrEmpty(id.stringValue))
                    mat = AssetDatabase.LoadAssetAtPath<Material>(AssetDatabase.GUIDToAssetPath(id.stringValue.Split('|')[0]));
            }
            if (r == null || mat == null || idxProp == null) return 0;
            var mats = r.sharedMaterials;
            int i = idxProp.intValue;
            if (i < 0 || i >= mats.Length) return 0;
            var copy = new Material(mat) { name = mat.name, hideFlags = HideFlags.DontSave };
            temporary.Add(copy);
            mats[i] = copy;
            r.sharedMaterials = mats;
            return 1;
        }

        static IEnumerable<SerializedProperty> Elements(SerializedProperty array)
        {
            for (int i = 0; i < array.arraySize; i++) yield return array.GetArrayElementAtIndex(i);
        }

        static GameObject ObjectOf(SerializedProperty action)
        {
            if (!(action.managedReferenceFullTypename ?? "").EndsWith("ObjectToggleAction", StringComparison.Ordinal)) return null;
            var p = action.FindPropertyRelative("obj");
            return p != null ? p.objectReferenceValue as GameObject : null;
        }

        static int ModeOf(SerializedProperty action)
        {
            var p = action.FindPropertyRelative("mode");
            return p != null ? p.enumValueIndex : 0;   // TurnOn, TurnOff, Toggle
        }

        static bool Bool(SerializedProperty parent, string name)
        {
            var p = parent.FindPropertyRelative(name);
            return p != null && p.propertyType == SerializedPropertyType.Boolean && p.boolValue;
        }

        static float Float(SerializedProperty parent, string name)
        {
            var p = parent.FindPropertyRelative(name);
            return p != null && p.propertyType == SerializedPropertyType.Float ? p.floatValue : 0f;
        }

        // ------------------------------------------------------------------ pose, proxies, camera

        /// <summary>Rotates each upper arm so the arm points 62 degrees below horizontal, from any rest pose.</summary>
        static void LowerArms(GameObject clone)
        {
            var root = clone.transform;
            foreach (var pair in new[] { new[] { HumanBodyBones.LeftUpperArm, HumanBodyBones.LeftLowerArm }, new[] { HumanBodyBones.RightUpperArm, HumanBodyBones.RightLowerArm } })
            {
                var upper = AvatarBones.Find(clone, pair[0]);
                var lower = AvatarBones.Find(clone, pair[1]);
                if (upper == null || lower == null) continue;
                var dir = (lower.position - upper.position).normalized;
                if (dir.sqrMagnitude < 1e-6f) continue;
                float side = Mathf.Sign(Vector3.Dot(dir, root.right));
                if (side == 0f) side = pair[0] == HumanBodyBones.LeftUpperArm ? -1f : 1f;
                var target = (root.right * side * Mathf.Cos(ArmDropDegrees * Mathf.Deg2Rad) - root.up * Mathf.Sin(ArmDropDegrees * Mathf.Deg2Rad)).normalized;
                upper.rotation = Quaternion.FromToRotation(dir, target) * upper.rotation;
            }
        }

        /// <summary>Bakes every visible skinned mesh into a static proxy; returns the bounds of what will render.</summary>
        static Bounds? BuildProxies(GameObject clone, GameObject holder, List<Object> temporary)
        {
            Bounds? bounds = null;
            foreach (var smr in clone.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (!smr.enabled || !smr.gameObject.activeInHierarchy || smr.sharedMesh == null) continue;
                var mesh = new Mesh { hideFlags = HideFlags.DontSave };
                smr.BakeMesh(mesh, false);   // false: world scale in the renderer's frame, for a unit-scale proxy
                mesh.RecalculateBounds();
                temporary.Add(mesh);
                var go = new GameObject("__proxy_" + smr.name);
                go.transform.SetParent(holder.transform, false);
                go.transform.SetPositionAndRotation(smr.transform.position, smr.transform.rotation);
                go.AddComponent<MeshFilter>().sharedMesh = mesh;
                var mr = go.AddComponent<MeshRenderer>();
                mr.sharedMaterials = smr.sharedMaterials;
                mr.lightProbeUsage = LightProbeUsage.Off;
                mr.reflectionProbeUsage = ReflectionProbeUsage.Off;
                smr.enabled = false;
                bounds = Encapsulate(bounds, mr.bounds);
            }
            foreach (var mr in clone.GetComponentsInChildren<MeshRenderer>(true))
            {
                if (!mr.enabled || !mr.gameObject.activeInHierarchy) continue;
                mr.lightProbeUsage = LightProbeUsage.Off;
                bounds = Encapsulate(bounds, mr.bounds);
            }
            return bounds;
        }

        static Bounds Encapsulate(Bounds? acc, Bounds b)
        {
            if (acc == null) return b;
            var r = acc.Value;
            r.Encapsulate(b);
            return r;
        }

        static void PlaceCamera(Camera cam, Bounds frame, float yaw)
        {
            float half = Mathf.Max(frame.extents.y, frame.extents.x / cam.aspect) * 1.08f;
            float dist = half / Mathf.Tan(Fov * 0.5f * Mathf.Deg2Rad) + frame.extents.z;
            var dir = Quaternion.Euler(0f, yaw, 0f) * Vector3.forward;   // the avatar faces +Z
            cam.transform.position = frame.center + dir * dist;
            cam.transform.rotation = Quaternion.LookRotation(frame.center - cam.transform.position, Vector3.up);
            cam.nearClipPlane = Mathf.Max(0.01f, dist * 0.02f);
            cam.farClipPlane = dist * 3f + 10f;
        }

        static GameObject AddLight(Scene preview, string name, Vector3 euler, float intensity)
        {
            var go = new GameObject("__ColorwaySheet_" + name);
            SceneManager.MoveGameObjectToScene(go, preview);
            var l = go.AddComponent<Light>();
            l.type = LightType.Directional;
            l.intensity = intensity;
            l.shadows = LightShadows.None;
            go.transform.rotation = Quaternion.Euler(euler);
            return go;
        }

        static string DefaultOutDir(string rootName)
        {
            var dir = VariantsPaths.LibraryDir("colorway-sheet");
            return string.IsNullOrEmpty(rootName) ? dir : Path.Combine(dir, VariantsPaths.SanitizeName(rootName));
        }

        static string IndexJson(string root, List<string> labels, List<string> views)
        {
            var sb = new StringBuilder();
            sb.Append("{\"root\":").Append(JsonOut.Quote(root));
            sb.Append(",\"tile_width\":").Append(TileW.ToString(CultureInfo.InvariantCulture));
            sb.Append(",\"tile_height\":").Append(TileH.ToString(CultureInfo.InvariantCulture));
            sb.Append(",\"sheet\":").Append(JsonOut.Quote(SheetFile));
            sb.Append(",\"views\":[").Append(string.Join(",", views.Select(JsonOut.Quote).ToArray())).Append(']');
            sb.Append(",\"labels\":[").Append(string.Join(",", labels.Select(JsonOut.Quote).ToArray())).Append(']');
            sb.Append(",\"tiles\":[");
            for (int i = 0; i < labels.Count; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append('[').Append(string.Join(",", views.Select(v => JsonOut.Quote(i + "_" + v + ".png")).ToArray())).Append(']');
            }
            sb.Append("]}");
            return sb.ToString();
        }

        static string Fail(string message)
        {
            VariantsLog.Fail(Tool, message);
            return "ERROR: " + message;
        }
    }
}
