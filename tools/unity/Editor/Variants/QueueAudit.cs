// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Render-queue audit and tie breaker for avatar roots.
    ///
    /// The see-through / flicker class of transparency bugs is a queue TIE, not a wrong order:
    /// two alpha-blended materials on one queue, drawn by different renderers, have no fixed
    /// order. Above queue 2500 Unity sorts them by renderer bounds-centre distance, so the
    /// order flips as the camera moves. A vendor queue ladder (distinct queues per layer)
    /// already breaks ties and is kept: the goal is distinct and ordered, never "everything
    /// at 3000".
    ///
    /// Ties are counted PER ROOT, over the materials that root actually wears. Colorway
    /// materials of different roots share a queue legitimately (one colorway per root), so a
    /// project-wide grep of .mat files is a triage screen, never a fix list.
    ///
    ///   Audit(root)            report per root, changes nothing
    ///   AutoLadder(root, apply) measures how deep each tied material sits (median distance
    ///                           of its triangles to the body mesh), keeps the innermost on
    ///                           its queue and steps the others outward by +5. Alpha blends
    ///                           back to front, so the innermost layer takes the lowest queue.
    ///                           Also lifts alpha-blended materials parked at or below the
    ///                           geometry queue (2000) to 3000 and moves plain cutouts saved
    ///                           at 2000 or below to 2450. Dry run unless apply is true.
    ///   ApplyLadder(spec, ...)  "MaterialName=3010;Other=3020" for materials on the main root.
    ///
    /// Queues found on the main root are carried to every other root by material SLOT
    /// (renderer path + slot index), never by material name, so a colorway material in the
    /// same slot gets the same queue. Opaque materials are never moved.
    ///
    /// Warnings (no automatic fix):
    ///   late-depth  an opaque, depth-writing material above queue 2500. The built-in camera
    ///               depth texture only holds queues up to 2500, so world AO and depth of field
    ///               treat it as background. For a face, 2450 keeps it before sheer cloth.
    ///   face-late   a depth writer on a transparent queue at or after alpha-blended cloth that
    ///               does not write depth on another renderer: it can paint over nearer cloth.
    ///   self-order  alpha blended with depth write and no Poiyomi Early Z: overlapping layers
    ///               inside one mesh show in stored triangle order. A queue can't fix that.
    ///   cutout-check a cutout between 2001 and 2449 (may be a deliberate stencil ladder).
    /// </summary>
    public static class QueueAudit
    {
        const string Tool = "queue";
        const int Step = 5;
        const int OpaqueRangeEnd = 2500;   // last queue Unity treats as opaque (depth texture, front-to-back sort)
        const int AlphaTestQueue = 2450;
        const int TransparentQueue = 3000;

        // ------------------------------------------------------------------ menus

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Render Queue Audit", false, 120)]
        static void AuditMenu() { Audit(); }

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Render Queue Auto Ladder (Dry Run)", false, 121)]
        static void AutoLadderDryMenu() { AutoLadder(); }

        [MenuItem(VariantsPaths.MenuRoot + "Audit/Render Queue Auto Ladder (Apply)", false, 122)]
        static void AutoLadderApplyMenu() { AutoLadder(null, true); }

        /// <summary>
        /// -executeMethod AvatarPipeline.Variants.QueueAudit.RunBatch
        ///   [-scene path] [-root "name"]... [-queueMode audit|autoladder|ladder]
        ///   [-queueLadder "Mat=3010;Other=3020"] [-bodyMesh name] [-apply]
        /// </summary>
        public static void RunBatch()
        {
            VariantsBatch.Run(Tool, () =>
            {
                if (!VariantsBatch.PrepareSceneFromArgs(Tool)) return false;
                string mode = (VariantsArgs.Get("-queueMode") ?? "audit").Trim().ToLowerInvariant();
                bool apply = VariantsArgs.Has("-apply");
                string body = VariantsArgs.Get("-bodyMesh");
                var roots = VariantsArgs.GetAll("-root");
                string result;
                if (mode == "audit")
                {
                    if (roots.Count == 0) result = Audit();
                    else
                    {
                        result = "";
                        foreach (var r in roots) result += Audit(r) + " ";
                    }
                }
                else if (mode == "autoladder") result = AutoLadder(roots.Count > 0 ? roots[0] : null, apply, body);
                else if (mode == "ladder") result = ApplyLadder(VariantsArgs.Get("-queueLadder"), roots.Count > 0 ? roots[0] : null, apply);
                else result = Fail("-queueMode must be audit, autoladder or ladder (got '" + mode + "')");
                return !result.StartsWith("ERROR", StringComparison.Ordinal);
            });
        }

        // ------------------------------------------------------------------ material state

        /// <summary>How a material draws: queue, blend, depth write, cutout, stencil, Early Z.</summary>
        internal sealed class DrawState
        {
            public int Queue;
            public bool Blended;
            public bool ZWrite;
            public bool Cutout;
            public bool Stencil;
            public bool EarlyZ;

            public string Label()
            {
                return (Blended ? "blend" : Cutout ? "cutout" : "opaque") + (ZWrite ? "+zw" : "-zw") + (EarlyZ ? "+earlyz" : "");
            }
        }

        /// <summary>
        /// Reads the render state from the material's saved values, so locked Poiyomi materials
        /// (whose generated shader may drop the property) still classify correctly.
        /// Blended = any blend other than One/Zero, so premultiplied (1/10) and additive count.
        /// </summary>
        internal static DrawState Classify(Material m)
        {
            var s = new DrawState { Queue = m.renderQueue };
            float src = SavedFloat(m, "_SrcBlend", -1f);
            float dst = SavedFloat(m, "_DstBlend", -1f);
            string renderType = m.GetTag("RenderType", true, "");
            if (src >= 0f && dst >= 0f)
                s.Blended = !(Mathf.Approximately(src, 1f) && Mathf.Approximately(dst, 0f));
            else
                s.Blended = renderType == "Transparent" || (s.Queue > OpaqueRangeEnd && renderType != "Opaque" && renderType != "TransparentCutout");

            float zw = SavedFloat(m, "_ZWrite", -1f);
            s.ZWrite = zw >= 0f ? zw > 0.5f : !s.Blended;

            float mode = SavedFloat(m, "_Mode", -1f);
            s.Cutout = !s.Blended && (Mathf.Approximately(mode, 1f) || renderType == "TransparentCutout");

            float stencilRef = SavedFloat(m, "_StencilRef", 0f);
            float stencilPass = SavedFloat(m, "_StencilPassOp", 0f);
            float stencilComp = SavedFloat(m, "_StencilCompareFunction", 8f);
            s.Stencil = stencilRef > 0.5f || stencilPass > 0.5f || (stencilComp >= 0f && !Mathf.Approximately(stencilComp, 8f));

            s.EarlyZ = SavedFloat(m, "_RenderingEarlyZEnabled", 0f) > 0.5f;
            return s;
        }

        /// <summary>The material's value for a float property, read from its saved properties when the shader lacks it.</summary>
        internal static float SavedFloat(Material m, string name, float fallback)
        {
            if (m == null) return fallback;
            if (m.HasProperty(name)) return m.GetFloat(name);
            var so = new SerializedObject(m);
            var floats = so.FindProperty("m_SavedProperties.m_Floats");
            if (floats == null || !floats.isArray) return fallback;
            for (int i = 0; i < floats.arraySize; i++)
            {
                var e = floats.GetArrayElementAtIndex(i);
                var k = e.FindPropertyRelative("first");
                if (k == null || k.stringValue != name) continue;
                var v = e.FindPropertyRelative("second");
                return v == null ? fallback : v.floatValue;
            }
            return fallback;
        }

        // ------------------------------------------------------------------ draws

        sealed class Draw
        {
            public Renderer Renderer;
            public string Path;        // renderer path relative to the root
            public int Slot;
            public Material Material;
            public DrawState State;
            public bool ActiveAtRest;
            public string Role { get { return Path + "#" + Slot; } }
        }

        static List<Draw> CollectDraws(GameObject root)
        {
            var draws = new List<Draw>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                if (!(r is SkinnedMeshRenderer) && !(r is MeshRenderer)) continue;
                // a nested avatar root (a second descriptor below this one) belongs to that root
                if (SceneAvatars.OwningRoot(r.transform) != root) continue;
                string path = HierarchyQuery.RelativePath(r.transform, root.transform);
                bool active = r.enabled && r.gameObject.activeInHierarchy;
                var mats = r.sharedMaterials;
                for (int i = 0; i < mats.Length; i++)
                {
                    if (mats[i] == null) continue;
                    draws.Add(new Draw { Renderer = r, Path = path, Slot = i, Material = mats[i], State = Classify(mats[i]), ActiveAtRest = active });
                }
            }
            return draws;
        }

        /// <summary>Blended draws grouped by queue where at least two different renderers take part.</summary>
        static List<KeyValuePair<int, List<Draw>>> Ties(List<Draw> draws)
        {
            var result = new List<KeyValuePair<int, List<Draw>>>();
            foreach (var g in draws.Where(d => d.State.Blended).GroupBy(d => d.State.Queue).OrderBy(g => g.Key))
            {
                var list = g.ToList();
                if (list.Select(d => d.Renderer).Distinct().Count() < 2) continue;
                result.Add(new KeyValuePair<int, List<Draw>>(g.Key, list));
            }
            return result;
        }

        // ------------------------------------------------------------------ audit

        /// <summary>Report ties and render-order risks per avatar root. Changes nothing. Safe over Unity MCP.</summary>
        public static string Audit(string rootName = null)
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) return Fail("exit play mode first");
            var scene = SceneManager.GetActiveScene();
            bool ok;
            var roots = SceneAvatars.ResolveTargets(scene, string.IsNullOrEmpty(rootName) ? null : new[] { rootName }, Tool, out ok);
            if (!ok) return Fail("root not found (see the ERROR lines above)");
            if (roots.Count == 0) return Fail("no avatar root in the open scene");

            int ties = 0, toggledTies = 0, lateDepth = 0, faceLate = 0, selfOrder = 0, cutoutFix = 0, cutoutCheck = 0, lowBlend = 0;
            foreach (var root in roots)
            {
                var draws = CollectDraws(root);
                foreach (var t in Ties(draws))
                {
                    bool allActive = t.Value.All(d => d.ActiveAtRest);
                    var mats = t.Value.Select(d => d.Material).Distinct().ToList();
                    string what = string.Join(", ", t.Value.Select(d => d.Material.name + " on " + d.Path).Distinct().ToArray());
                    string kind = allActive ? "TIE" : "TIE when toggled on";
                    if (allActive) ties++; else toggledTies++;
                    string extra = mats.Count == 1
                        ? "; one material on several renderers: a queue can't order these (merge the meshes or use Early Z)"
                        : "";
                    VariantsLog.Warn(Tool, root.name + ": " + kind + " q=" + t.Key + ": " + what + extra);
                }

                var seen = new HashSet<Material>();
                foreach (var d in draws)
                {
                    if (!seen.Add(d.Material)) continue;
                    var s = d.State;
                    if (!s.Blended && s.ZWrite && s.Queue > OpaqueRangeEnd)
                    {
                        lateDepth++;
                        VariantsLog.Warn(Tool, root.name + ": late-depth " + d.Material.name + " (" + s.Label() + ", q=" + s.Queue + ") on " + d.Path
                            + ": queues above 2500 are not in the camera depth texture, so world AO and depth of field treat it as background; a face belongs on 2450");
                    }
                    if (s.Blended && s.Queue <= 2000)
                    {
                        lowBlend++;
                        VariantsLog.Warn(Tool, root.name + ": blend-in-geometry " + d.Material.name + " (q=" + s.Queue + ") on " + d.Path
                            + ": alpha blending at the geometry queue has no defined order; Auto Ladder lifts it to 3000");
                    }
                    if (s.Blended && s.ZWrite && !s.EarlyZ)
                    {
                        selfOrder++;
                        VariantsLog.Info(Tool, root.name + ": self-order candidate " + d.Material.name + " (q=" + s.Queue + ") on " + d.Path
                            + ": overlapping layers inside one mesh show in stored triangle order; a queue can't fix that (Poiyomi Early Z can, and changes the look)");
                    }
                    if (s.Cutout && !s.Stencil && s.Queue < AlphaTestQueue)
                    {
                        if (s.Queue <= 2000)
                        {
                            cutoutFix++;
                            VariantsLog.Warn(Tool, root.name + ": cutout-low " + d.Material.name + " (q=" + s.Queue + ") on " + d.Path + ": cutouts belong on 2450; Auto Ladder moves it");
                        }
                        else
                        {
                            cutoutCheck++;
                            VariantsLog.Info(Tool, root.name + ": cutout-check " + d.Material.name + " (q=" + s.Queue + ") on " + d.Path + ": below 2450 on purpose? (left alone)");
                        }
                    }
                }

                // a depth writer on a transparent queue at or after non-depth-writing cloth on another renderer
                var writers = new HashSet<Material>();
                foreach (var w in draws.Where(d => d.State.ZWrite && d.State.Queue > OpaqueRangeEnd))
                {
                    if (writers.Contains(w.Material)) continue;
                    var cloth = draws.FirstOrDefault(c => c.Renderer != w.Renderer && c.State.Blended && !c.State.ZWrite
                                                          && c.State.Queue > OpaqueRangeEnd && c.State.Queue <= w.State.Queue);
                    if (cloth == null) continue;
                    writers.Add(w.Material);
                    faceLate++;
                    VariantsLog.Warn(Tool, root.name + ": face-late " + w.Material.name + " (" + w.State.Label() + ", q=" + w.State.Queue + ") on " + w.Path
                        + " draws at or after " + cloth.Material.name + " (q=" + cloth.State.Queue + ", no depth write) on " + cloth.Path
                        + ": it can paint over nearer cloth; give it a lower queue than the cloth (2450 for an opaque face)");
                }
                VariantsLog.Info(Tool, root.name + ": " + draws.Count + " material slot(s) checked");
            }

            VariantsLog.Done(new JsonOut().Str("tool", "variants.queue").Str("mode", "audit").Num("roots", roots.Count)
                .Num("ties", ties).Num("ties_when_toggled", toggledTies).Num("late_depth", lateDepth).Num("face_late", faceLate)
                .Num("self_order", selfOrder).Num("blend_in_geometry", lowBlend).Num("cutout_low", cutoutFix).Num("cutout_check", cutoutCheck));
            return "queue audit: " + roots.Count + " root(s), " + ties + " tie(s) at rest, " + toggledTies + " more when toggled on, "
                + lateDepth + " late-depth, " + faceLate + " face-late, " + selfOrder + " self-order candidate(s), "
                + lowBlend + " blend-in-geometry, " + cutoutFix + " cutout-low";
        }

        // ------------------------------------------------------------------ ladders

        /// <summary>
        /// Plans (and with apply=true writes) the minimal queue changes on the main root and
        /// carries them to every other root by slot. Root: the argument, else main_root of
        /// variants.json, else the args file's avatar_root_name, else the only root. Body mesh:
        /// the argument, else -bodyMesh, else args body_mesh / the active profile, else "Body".
        /// </summary>
        public static string AutoLadder(string rootName = null, bool apply = false, string bodyMesh = null)
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) return Fail("exit play mode first");
            string err;
            var root = ResolveMainRoot(rootName, out err);
            if (root == null) return Fail(err);

            if (string.IsNullOrEmpty(bodyMesh)) bodyMesh = VariantsArgs.Get("-bodyMesh");
            if (string.IsNullOrEmpty(bodyMesh)) bodyMesh = OutfitPipeline.ConfiguredBodyMesh(OutfitPipeline.TryLoadArgs());
            if (string.IsNullOrEmpty(bodyMesh)) bodyMesh = "Body";
            var body = root.GetComponentsInChildren<SkinnedMeshRenderer>(true).FirstOrDefault(s => s.gameObject.name == bodyMesh);
            if (body == null)
                return Fail("body renderer '" + bodyMesh + "' not found under '" + root.name + "'; pass bodyMesh / -bodyMesh or set body_mesh in the args file");
            var bodyPoints = SampleBody(body);
            if (bodyPoints.Count == 0) return Fail("could not sample the body mesh '" + bodyMesh + "'");

            var draws = CollectDraws(root);
            var plan = new Dictionary<Material, int>();
            var reasons = new Dictionary<Material, string>();

            // 1. alpha blends parked at or below the geometry queue go to the transparent range
            foreach (var d in draws)
            {
                if (plan.ContainsKey(d.Material)) continue;
                if (d.State.Blended && d.State.Queue <= 2000)
                {
                    plan[d.Material] = TransparentQueue;
                    reasons[d.Material] = "blend-in-geometry";
                }
                else if (d.State.Cutout && !d.State.Stencil && d.State.Queue <= 2000)
                {
                    plan[d.Material] = AlphaTestQueue;
                    reasons[d.Material] = "cutout-low";
                }
            }

            // 2. break ties, using the queues after step 1
            Func<Draw, int> queueOf = d => plan.ContainsKey(d.Material) ? plan[d.Material] : d.State.Queue;
            var taken = new HashSet<int>(draws.Select(queueOf));
            var depthCache = new Dictionary<Material, float>();
            int unfixable = 0;
            foreach (var g in draws.Where(d => d.State.Blended).GroupBy(queueOf).OrderBy(g => g.Key).ToList())
            {
                var list = g.ToList();
                if (list.Select(d => d.Renderer).Distinct().Count() < 2) continue;
                var mats = list.Select(d => d.Material).Distinct().ToList();
                if (mats.Count < 2)
                {
                    unfixable++;
                    VariantsLog.Warn(Tool, root.name + ": q=" + g.Key + ": '" + mats[0].name + "' is drawn by "
                        + list.Select(d => d.Renderer).Distinct().Count() + " renderers; a queue can't order one material against itself (merge the meshes or use Early Z)");
                    continue;
                }
                foreach (var m in mats)
                    if (!depthCache.ContainsKey(m)) depthCache[m] = DepthOf(root, m, bodyPoints);
                var ordered = mats.OrderBy(m => depthCache[m]).ToList();
                int q = g.Key;
                VariantsLog.Info(Tool, root.name + ": tie at q=" + g.Key + ": " + string.Join(", ", ordered.Select(m => m.name + " (" + FormatDepth(depthCache[m]) + ")").ToArray()));
                for (int i = 1; i < ordered.Count; i++)
                {
                    int next = q;
                    do { next += Step; } while (taken.Contains(next));
                    if (g.Key <= OpaqueRangeEnd && next > OpaqueRangeEnd)
                    {
                        unfixable++;
                        VariantsLog.Warn(Tool, root.name + ": '" + ordered[i].name + "' would cross from the opaque range into the transparent range (q " + next
                            + "); left on " + g.Key + " for you to decide");
                        continue;
                    }
                    taken.Add(next);
                    q = next;
                    plan[ordered[i]] = next;
                    reasons[ordered[i]] = "tie at " + g.Key + ", depth " + FormatDepth(depthCache[ordered[i]]);
                }
            }

            return Commit(root, plan, reasons, apply, "autoladder", unfixable);
        }

        /// <summary>
        /// Explicit ladder: "MaterialName=3010;Other=3020" with names as worn by the main root.
        /// Carried to the other roots by slot like AutoLadder. Dry run unless apply is true.
        /// </summary>
        public static string ApplyLadder(string spec, string rootName = null, bool apply = false)
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) return Fail("exit play mode first");
            if (string.IsNullOrEmpty(spec)) return Fail("empty ladder; pass \"MaterialName=3010;Other=3020\"");
            string err;
            var root = ResolveMainRoot(rootName, out err);
            if (root == null) return Fail(err);

            var wanted = new Dictionary<string, int>();
            foreach (var part in spec.Split(';'))
            {
                if (part.Trim().Length == 0) continue;
                int eq = part.LastIndexOf('=');
                int q;
                if (eq <= 0 || !int.TryParse(part.Substring(eq + 1).Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out q) || q < 0 || q > 5000)
                    return Fail("bad ladder entry '" + part.Trim() + "' (want Name=Queue with 0..5000)");
                wanted[part.Substring(0, eq).Trim()] = q;
            }

            var plan = new Dictionary<Material, int>();
            var reasons = new Dictionary<Material, string>();
            var seenNames = new HashSet<string>();
            foreach (var d in CollectDraws(root))
            {
                int q;
                if (!wanted.TryGetValue(d.Material.name, out q)) continue;
                if (!seenNames.Add(d.Material.name) && !plan.ContainsKey(d.Material)) continue;
                if (!d.State.Blended)
                {
                    VariantsLog.Warn(Tool, root.name + ": '" + d.Material.name + "' is not alpha blended (" + d.State.Label() + "); opaque materials are never moved");
                    continue;
                }
                plan[d.Material] = q;
                reasons[d.Material] = "ladder";
            }
            foreach (var name in wanted.Keys)
                if (!seenNames.Contains(name))
                    VariantsLog.Warn(Tool, root.name + ": no material named '" + name + "' on this root");
            return Commit(root, plan, reasons, apply, "ladder", 0);
        }

        static string Commit(GameObject root, Dictionary<Material, int> plan, Dictionary<Material, string> reasons, bool apply, string mode, int unfixable)
        {
            // role (renderer path + slot) -> queue, learned from the main root
            var roleQueue = new Dictionary<string, int>();
            foreach (var d in CollectDraws(root))
            {
                int q;
                if (plan.TryGetValue(d.Material, out q)) roleQueue[d.Role] = q;
            }

            var final = new Dictionary<Material, int>(plan);
            var origin = new Dictionary<Material, string>();
            foreach (var m in plan.Keys) origin[m] = root.name;
            int conflicts = 0;
            foreach (var other in SceneAvatars.AllRoots(root.scene))
            {
                if (other == root || other.name.StartsWith(SceneAvatars.TestCopyPrefix, StringComparison.Ordinal)) continue;
                foreach (var d in CollectDraws(other))
                {
                    int q;
                    if (!roleQueue.TryGetValue(d.Role, out q) || !d.State.Blended) continue;
                    int existing;
                    if (final.TryGetValue(d.Material, out existing))
                    {
                        if (existing != q)
                        {
                            conflicts++;
                            VariantsLog.Warn(Tool, other.name + ": '" + d.Material.name + "' fills slots that want q=" + existing + " and q=" + q + "; left unchanged");
                            final.Remove(d.Material);
                        }
                        continue;
                    }
                    final[d.Material] = q;
                    origin[d.Material] = other.name;
                    if (!reasons.ContainsKey(d.Material)) reasons[d.Material] = "same slot as on " + root.name;
                }
            }

            int planned = 0, changed = 0, skipped = 0;
            foreach (var kv in final.OrderBy(k => k.Value))
            {
                var m = kv.Key;
                if (m.renderQueue == kv.Value) continue;
                string path = AssetDatabase.GetAssetPath(m);
                string why = reasons.ContainsKey(m) ? reasons[m] : mode;
                if (string.IsNullOrEmpty(path) || !path.EndsWith(".mat", StringComparison.OrdinalIgnoreCase) || !path.StartsWith("Assets/", StringComparison.Ordinal))
                {
                    skipped++;
                    VariantsLog.Warn(Tool, "'" + m.name + "' is not a .mat under Assets/ (" + (string.IsNullOrEmpty(path) ? "in-memory" : path) + "); extract it before changing its queue (skipped)");
                    continue;
                }
                planned++;
                VariantsLog.Info(Tool, (apply ? "set " : "would set ") + m.name + " q " + m.renderQueue + " -> " + kv.Value + " (" + why + ", " + origin[m] + ") " + path
                    + (PoiyomiLock.IsLocked(m) ? " [locked: the queue still applies; set it again after any shader switch]" : ""));
                if (!apply) continue;
                m.renderQueue = kv.Value;
                EditorUtility.SetDirty(m);
                AssetDatabase.SaveAssetIfDirty(m);   // only this asset: never flush unrelated pending material fix-ups
                changed++;
            }

            VariantsLog.Done(new JsonOut().Str("tool", "variants.queue").Str("mode", mode).Str("root", root.name).Bool("applied", apply)
                .Num("planned", planned).Num("changed", changed).Num("skipped", skipped).Num("conflicts", conflicts).Num("unfixable", unfixable));
            string summary = mode + " on '" + root.name + "': " + planned + " change(s) " + (apply ? "applied" : "planned (dry run; pass apply=true to write)")
                + (skipped > 0 ? ", " + skipped + " skipped" : "") + (conflicts > 0 ? ", " + conflicts + " slot conflict(s)" : "")
                + (unfixable > 0 ? ", " + unfixable + " left for you (see WARN lines)" : "");
            return apply && planned > 0 ? summary + "; run the audit again to confirm" : summary;
        }

        // ------------------------------------------------------------------ geometry

        static List<Vector3> SampleBody(SkinnedMeshRenderer body)
        {
            var pts = new List<Vector3>();
            var mesh = new Mesh();
            try
            {
                body.BakeMesh(mesh, true);    // true: true local space, so localToWorldMatrix maps it to world
                var vs = mesh.vertices;
                var l2w = body.transform.localToWorldMatrix;
                int step = Mathf.Max(1, vs.Length / 4000);
                for (int i = 0; i < vs.Length; i += step) pts.Add(l2w.MultiplyPoint3x4(vs[i]));
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(mesh);
            }
            return pts;
        }

        /// <summary>Median distance (metres) from the material's own triangles on this root to the nearest body sample.</summary>
        static float DepthOf(GameObject root, Material mat, List<Vector3> body)
        {
            var ds = new List<float>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                var ms = r.sharedMaterials;
                if (Array.IndexOf(ms, mat) < 0) continue;
                var smr = r as SkinnedMeshRenderer;
                var mf = r.GetComponent<MeshFilter>();
                Mesh mesh = null;
                bool temp = false;
                if (smr != null && smr.sharedMesh != null) { mesh = new Mesh(); smr.BakeMesh(mesh, true); temp = true; }
                else if (mf != null) mesh = mf.sharedMesh;
                if (mesh == null) continue;
                try
                {
                    var l2w = r.transform.localToWorldMatrix;
                    var verts = mesh.vertices;
                    for (int s = 0; s < ms.Length && s < mesh.subMeshCount; s++)
                    {
                        if (ms[s] != mat) continue;
                        var tris = mesh.GetTriangles(s);
                        int step = Mathf.Max(3, (tris.Length / 3 / 260) * 3);
                        for (int i = 0; i < tris.Length; i += step)
                        {
                            var p = l2w.MultiplyPoint3x4(verts[tris[i]]);
                            float best = float.MaxValue;
                            for (int b = 0; b < body.Count; b += 3)
                            {
                                float d = (body[b] - p).sqrMagnitude;
                                if (d < best) best = d;
                            }
                            ds.Add(Mathf.Sqrt(best));
                        }
                    }
                }
                finally
                {
                    if (temp) UnityEngine.Object.DestroyImmediate(mesh);
                }
            }
            if (ds.Count == 0) return float.MaxValue;
            ds.Sort();
            return ds[ds.Count / 2];
        }

        static string FormatDepth(float d)
        {
            return d == float.MaxValue ? "no geometry" : (d * 1000f).ToString("0.0", CultureInfo.InvariantCulture) + " mm";
        }

        // ------------------------------------------------------------------ helpers

        /// <summary>argument, else main_root of variants.json, else args avatar_root_name, else the only root.</summary>
        internal static GameObject ResolveMainRoot(string rootName, out string error)
        {
            error = null;
            var scene = SceneManager.GetActiveScene();
            if (string.IsNullOrEmpty(rootName))
            {
                string specPath = VariantSpecIO.ResolvePath(null);
                if (System.IO.File.Exists(VariantsPaths.ToAbsolute(specPath)))
                {
                    var spec = VariantSpecIO.Load(specPath, new List<string>(), new List<string>());
                    if (spec != null && !string.IsNullOrEmpty(spec.main_root)) rootName = spec.main_root;
                }
            }
            if (string.IsNullOrEmpty(rootName))
            {
                var args = OutfitPipeline.TryLoadArgs();
                if (args != null && !string.IsNullOrEmpty(args.avatar_root_name)) rootName = args.avatar_root_name;
            }
            if (!string.IsNullOrEmpty(rootName)) return SceneAvatars.FindUnique(scene, rootName, out error);
            var all = SceneAvatars.AllRoots(scene);
            if (all.Count == 1) return all[0];
            error = all.Count == 0
                ? "no avatar root in the open scene"
                : all.Count + " avatar roots and none named: pass the root name, or set main_root in variants.json (" + string.Join(", ", all.Select(g => g.name).ToArray()) + ")";
            return null;
        }

        static string Fail(string message)
        {
            VariantsLog.Fail(Tool, message);
            return "ERROR: " + message;
        }
    }
}
