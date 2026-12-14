// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline.UI
{
    /// <summary>
    /// Size-aware texture downsizer for VRChat avatars. Vendor outfits routinely
    /// ship 2k–4k textures for tiny props (rings, buttons, buckles) which blows
    /// up VRAM with no visible benefit. The fundamental insight: a texture's
    /// useful resolution scales with how much screen space the mesh covers, and
    /// that's directly proportional to the mesh's physical size relative to the
    /// avatar. A ring that's 3% of avatar height never shows more than a few
    /// pixels at typical viewing distance, so 4k is wasted. A bodysuit that's
    /// 80% of avatar height genuinely benefits from 2k.
    ///
    /// Algorithm: for each Renderer, compute (mesh longest bbox dim) / (avatar
    /// longest bbox dim) and bucket:
    ///
    ///   - ratio &gt;= 0.60  → fullBodySize     (default 2048) — body, full bodysuit, hair
    ///   - ratio &gt;= 0.30  → majorPieceSize   (default 1024) — dress, suit, coat
    ///   - ratio &gt;= 0.10  → accessorySize    (default  512) — boots, gloves, helmet
    ///   - ratio &lt; 0.10   → tinyPropSize     (default  256) — rings, buttons, earrings
    ///
    /// Plus two overrides:
    ///   - Materials whose name contains "Face" or "Skin" are forced to
    ///     fullBodySize regardless of mesh size — faces are zoomed on by
    ///     default in social VR and need their detail.
    ///   - Helper textures (any property NOT _MainTex / _BaseMap, e.g. normals,
    ///     AO, spec, metallic) are additionally clamped at helperTextureMax
    ///     (default 256) regardless of class — they don't carry visible color.
    ///
    /// Only shrinks — never upscales. Non-destructive: every importer change
    /// writes a JSON sidecar to a backup folder, and `Restore(folder)` reads
    /// those back to revert any/all of the shrinkage.
    ///
    /// Doesn't touch shader assignments, doesn't change compression settings,
    /// doesn't dedupe textures, doesn't integrate with an avatar optimizer
    /// (Avatar Optimizer, LAC) — just resize. Compose with one later if desired.
    /// </summary>
    public static class TextureOptimizer
    {
        // Console-log prefix. Mirrors AvatarPipeline.OutfitPipeline.SENTINEL_PREFIX,
        // defined locally like the other optimizer/planner scripts.
        const string SENTINEL = "[AVATAR_PIPELINE]";

        // ---------------------------------------------------------------
        // Heuristics. Most classification comes from MESH SIZE relative to
        // the avatar's overall bounds — see ClassifyByRendererSize. Two
        // exceptions are name-driven:
        //
        //   1. Face / Skin tokens force full-body resolution regardless of
        //      bbox size. A face mesh might only be 12% of avatar height,
        //      but it's the focal point of every social interaction so we
        //      always keep it sharp.
        //   2. Helper-texture props (not _MainTex / _BaseMap) get an extra
        //      clamp — normals/AO/spec maps don't carry visible color.
        // ---------------------------------------------------------------

        // Whole-word match for Face/Skin (forces fullBodySize override).
        // "Body" is intentionally NOT in here — body meshes are usually
        // ~100% of avatar height anyway and the size heuristic handles
        // them naturally; including "Body" here would also accidentally
        // trip on outfit names like "Bodysuit" or "Bodice".
        static readonly Regex _faceSkinOverride = new Regex(
            @"(?i)(?<![A-Za-z])(Face|Skin)(?![A-Za-z])");

        // Texture properties that act as the visible color/albedo. Anything
        // OTHER than these is treated as a helper map and clamped harder.
        static readonly HashSet<string> _mainTexProps = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "_MainTex", "_BaseMap",
        };

        // ---------------------------------------------------------------
        // Public API
        // ---------------------------------------------------------------

        /// <summary>
        /// Dry-run version of OptimizeAvatar — returns the same report (counts,
        /// estimated savings, per-asset notes) without modifying any importer.
        /// Used by BudgetPlanner to preview multiple aggressiveness tiers and
        /// pick the right one for a target VRAM budget.
        /// </summary>
        public static OptimizationReport PreviewAvatar(GameObject avatarRoot, OptimizerConfig cfg = null)
        {
            return OptimizeAvatar(avatarRoot, cfg, dryRun: true);
        }

        public static OptimizationReport OptimizeAvatar(GameObject avatarRoot, OptimizerConfig cfg = null)
        {
            return OptimizeAvatar(avatarRoot, cfg, dryRun: false);
        }

        static OptimizationReport OptimizeAvatar(GameObject avatarRoot, OptimizerConfig cfg, bool dryRun)
        {
            cfg = cfg ?? new OptimizerConfig();
            var report = new OptimizationReport
            {
                texturesScanned = 0,
                texturesShrunk = 0,
                estimatedVramSavedBytes = 0,
                notes = new List<string>(),
            };
            if (avatarRoot == null)
            {
                Debug.LogWarning($"{SENTINEL} TextureOptimizer: avatarRoot is null, nothing to do");
                return report;
            }

            // Make sure the backup folder exists and is in Assets/ if possible
            // (so it's tracked, but not strictly required).
            EnsureBackupFolder(cfg.backupFolder);

            // Collect (texture, classSize) pairs. We may see the same texture
            // asset across multiple materials; track via assetPath to avoid
            // double-processing.
            var seenAssetPaths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            var renderers = new List<Renderer>();
            renderers.AddRange(avatarRoot.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true));
            renderers.AddRange(avatarRoot.GetComponentsInChildren<MeshRenderer>(includeInactive: true));

            // Compute the avatar's overall bounding box so each renderer's
            // size can be expressed as a ratio. We use the longest dimension
            // (typically Y for a standing avatar but accommodates avatars in
            // T-pose — both arms outstretched can give a wider X than Y) so
            // ratio is consistent regardless of pose.
            float avatarLongestDim = ComputeAvatarLongestDim(renderers);
            if (avatarLongestDim <= 0f)
            {
                Debug.LogWarning(
                    $"{SENTINEL} TextureOptimizer: could not measure avatar bounds; size heuristic disabled, falling back to majorPieceSize for all renderers");
            }
            else
            {
                Debug.Log(
                    $"{SENTINEL} TextureOptimizer: avatar longest dimension = {avatarLongestDim:0.00}m");
            }

            // Mass-edit window — defers reimport notifications until Stop.
            // In dry-run mode we still wrap so the called helpers can detect
            // the mode via the dryRun flag; no actual writes happen.
            if (!dryRun) AssetDatabase.StartAssetEditing();
            try
            {
                foreach (var r in renderers)
                {
                    if (r == null) continue;
                    var meshHint = r.gameObject.name ?? "";

                    // Per-renderer class size + a debug hint describing why.
                    int rendererClassSize = ClassifyByRendererSize(r, avatarLongestDim, cfg);
                    string sizeRatioHint = DescribeRendererClass(r, avatarLongestDim, cfg);

                    foreach (var mat in r.sharedMaterials)
                    {
                        if (mat == null) continue;
                        var matHint = mat.name ?? "";

                        // Face/skin override: regardless of mesh size, anything
                        // whose mesh OR material name contains Face/Skin is
                        // forced to fullBodySize (faces are zoomed on in VR).
                        bool isFaceSkin = _faceSkinOverride.IsMatch(meshHint) || _faceSkinOverride.IsMatch(matHint);
                        int classSize = isFaceSkin ? cfg.fullBodySize : rendererClassSize;
                        string classHint = isFaceSkin ? "face/skin override" : sizeRatioHint;

                        var propNames = mat.GetTexturePropertyNames();
                        foreach (var prop in propNames)
                        {
                            var tex = mat.GetTexture(prop);
                            if (tex == null) continue;

                            var path = AssetDatabase.GetAssetPath(tex);
                            if (string.IsNullOrEmpty(path)) continue;
                            // Skip built-in / package textures — can't reimport those.
                            if (path.StartsWith("Library/", StringComparison.OrdinalIgnoreCase)) continue;
                            if (path.StartsWith("Resources/unity_builtin", StringComparison.OrdinalIgnoreCase)) continue;
                            if (!seenAssetPaths.Add(path)) continue;

                            report.texturesScanned++;

                            int targetSize = _mainTexProps.Contains(prop)
                                ? classSize
                                : Math.Min(classSize, cfg.helperTextureMax);

                            TryShrinkImporter(path, prop, meshHint, matHint, classHint, targetSize, cfg, report, dryRun);
                        }
                    }
                }
            }
            finally
            {
                if (!dryRun)
                {
                    AssetDatabase.StopAssetEditing();
                    AssetDatabase.SaveAssets();
                    AssetDatabase.Refresh();
                }
            }

            string verb = dryRun ? "would shrink" : "shrunk";
            Debug.Log(
                $"{SENTINEL} TextureOptimizer{(dryRun ? " (preview)" : "")}: scanned {report.texturesScanned}, " +
                $"{verb} {report.texturesShrunk}, ~{FormatMb(report.estimatedVramSavedBytes)} saved");
            return report;
        }

        /// <summary>
        /// Reads every JSON sidecar under <paramref name="backupFolder"/> and
        /// resets the corresponding TextureImporter back to its captured
        /// original maxTextureSize. Returns the count of importers restored.
        /// Idempotent — safe to call repeatedly; sidecars stay on disk so the
        /// user can re-restore after another optimize run.
        /// </summary>
        public static int Restore(string backupFolder)
        {
            if (string.IsNullOrEmpty(backupFolder) || !Directory.Exists(backupFolder))
            {
                Debug.LogWarning(
                    $"{SENTINEL} TextureOptimizer: backup folder not found: {backupFolder}");
                return 0;
            }

            int restored = 0;
            var jsons = Directory.GetFiles(backupFolder, "*.json");
            AssetDatabase.StartAssetEditing();
            try
            {
                foreach (var jsonPath in jsons)
                {
                    BackupSidecar sc = null;
                    try
                    {
                        sc = JsonUtility.FromJson<BackupSidecar>(File.ReadAllText(jsonPath));
                    }
                    catch (Exception ex)
                    {
                        Debug.LogWarning(
                            $"{SENTINEL} TextureOptimizer: bad sidecar {jsonPath}: {ex.Message}");
                        continue;
                    }
                    if (sc == null || string.IsNullOrEmpty(sc.asset_path)) continue;

                    var importer = AssetImporter.GetAtPath(sc.asset_path) as TextureImporter;
                    if (importer == null) continue;
                    if (importer.maxTextureSize == sc.original_max_size) continue;

                    importer.maxTextureSize = sc.original_max_size;
                    importer.SaveAndReimport();
                    restored++;
                }
            }
            finally
            {
                AssetDatabase.StopAssetEditing();
                AssetDatabase.SaveAssets();
                AssetDatabase.Refresh();
            }

            Debug.Log(
                $"{SENTINEL} TextureOptimizer: restored {restored}/{jsons.Length} importers from {backupFolder}");
            return restored;
        }

        // ---------------------------------------------------------------
        // Internals
        // ---------------------------------------------------------------

        /// <summary>
        /// Pick a target size based on how big this renderer's mesh is
        /// relative to the avatar's overall bounds. Returns a config-supplied
        /// resolution per bucket. If the avatar's longest dim couldn't be
        /// measured (no renderers / disabled bounds), falls back to
        /// majorPieceSize so we don't accidentally over- or under-shrink.
        /// </summary>
        static int ClassifyByRendererSize(Renderer r, float avatarLongestDim, OptimizerConfig cfg)
        {
            if (avatarLongestDim <= 0f) return cfg.majorPieceSize;
            float meshLongest = MaxDim(r.bounds.size);
            if (meshLongest <= 0f) return cfg.tinyPropSize;
            float ratio = meshLongest / avatarLongestDim;
            if (ratio >= cfg.fullBodyRatio) return cfg.fullBodySize;
            if (ratio >= cfg.majorPieceRatio) return cfg.majorPieceSize;
            if (ratio >= cfg.accessoryRatio) return cfg.accessorySize;
            return cfg.tinyPropSize;
        }

        /// <summary>
        /// Build a debug string like "ratio=0.42 → major piece" so each shrunk
        /// texture's note explains why it ended up at the size it did.
        /// </summary>
        static string DescribeRendererClass(Renderer r, float avatarLongestDim, OptimizerConfig cfg)
        {
            if (avatarLongestDim <= 0f) return "no avatar bounds → major piece";
            float meshLongest = MaxDim(r.bounds.size);
            if (meshLongest <= 0f) return "zero mesh bounds → tiny prop";
            float ratio = meshLongest / avatarLongestDim;
            string bucket =
                ratio >= cfg.fullBodyRatio ? "full body" :
                ratio >= cfg.majorPieceRatio ? "major piece" :
                ratio >= cfg.accessoryRatio ? "accessory" :
                "tiny prop";
            return $"ratio={ratio:0.00} → {bucket}";
        }

        /// <summary>
        /// Combine all renderer bounds into a single AABB and return its
        /// longest dimension. World-space — uses Renderer.bounds (which is
        /// the encapsulating world-space AABB after skinning). Returns 0 if
        /// no renderers had usable bounds.
        /// </summary>
        static float ComputeAvatarLongestDim(IEnumerable<Renderer> renderers)
        {
            bool started = false;
            Bounds combined = new Bounds(Vector3.zero, Vector3.zero);
            foreach (var r in renderers)
            {
                if (r == null) continue;
                var b = r.bounds;
                // SkinnedMeshRenderer.bounds can be zero-sized in edit mode if
                // the mesh hasn't been baked; skip those — they'd corrupt the
                // overall AABB if encapsulated naively.
                if (b.size == Vector3.zero) continue;
                if (!started)
                {
                    combined = b;
                    started = true;
                }
                else
                {
                    combined.Encapsulate(b);
                }
            }
            return started ? MaxDim(combined.size) : 0f;
        }

        static float MaxDim(Vector3 v) => Mathf.Max(v.x, Mathf.Max(v.y, v.z));

        static void TryShrinkImporter(
            string assetPath, string textureProp, string meshHint, string matHint, string classHint,
            int targetSize, OptimizerConfig cfg, OptimizationReport report, bool dryRun)
        {
            var importer = AssetImporter.GetAtPath(assetPath) as TextureImporter;
            if (importer == null) return;

            int current = importer.maxTextureSize;
            if (current <= targetSize) return;   // already small enough — only shrink, never upscale

            if (!dryRun)
            {
                // Capture original to a JSON sidecar BEFORE mutating, so a
                // subsequent Restore(folder) can revert exactly this change.
                var guid = AssetDatabase.AssetPathToGUID(assetPath);
                if (string.IsNullOrEmpty(guid)) guid = Guid.NewGuid().ToString("N");
                string sidecar = Path.Combine(cfg.backupFolder, guid + ".json");
                if (!File.Exists(sidecar))
                {
                    // Don't overwrite an existing sidecar — preserve the FIRST
                    // captured original size across multiple optimize runs.
                    try
                    {
                        File.WriteAllText(sidecar, JsonUtility.ToJson(new BackupSidecar
                        {
                            asset_path = assetPath,
                            original_max_size = current,
                        }, prettyPrint: true));
                    }
                    catch (Exception ex)
                    {
                        Debug.LogWarning(
                            $"{SENTINEL} TextureOptimizer: failed to write backup sidecar {sidecar}: {ex.Message}");
                    }
                }

                importer.maxTextureSize = targetSize;
                importer.SaveAndReimport();
            }

            // Best-effort VRAM estimate: assume RGBA32 (4 bytes/pixel) at the
            // imported max size. Real VRAM depends on compression + mips, but
            // the *ratio* is what matters for the savings number.
            long oldBytes = (long)current * current * 4L;
            long newBytes = (long)targetSize * targetSize * 4L;
            long saved = Math.Max(0, oldBytes - newBytes);
            report.estimatedVramSavedBytes += saved;
            report.texturesShrunk++;
            report.notes.Add(
                $"{assetPath}  [{textureProp}]  {current}->{targetSize}  ({meshHint}/{matHint}, {classHint})  ~{FormatMb(saved)}");
        }

        static void EnsureBackupFolder(string folder)
        {
            if (string.IsNullOrEmpty(folder)) return;
            try { Directory.CreateDirectory(folder); }
            catch (Exception ex)
            {
                Debug.LogWarning(
                    $"{SENTINEL} TextureOptimizer: could not create backup folder '{folder}': {ex.Message}");
            }
        }

        static string FormatMb(long b)
        {
            if (b <= 0) return "0 MB";
            return $"{b / 1024.0 / 1024.0:0.0} MB";
        }

        // ---------------------------------------------------------------
        // JSON sidecar shape
        // ---------------------------------------------------------------

        [Serializable]
        class BackupSidecar
        {
            public string asset_path;
            public int original_max_size;
        }
    }

    // ------------------------------------------------------------------
    // Public config + report DTOs
    // ------------------------------------------------------------------

    [Serializable]
    public class OptimizerConfig
    {
        // Resolution buckets — picked by the size-ratio classifier per renderer.
        public int fullBodySize = 2048;       // ratio >= fullBodyRatio
        public int majorPieceSize = 1024;     // ratio >= majorPieceRatio
        public int accessorySize = 512;       // ratio >= accessoryRatio
        public int tinyPropSize = 256;        // ratio <  accessoryRatio

        // Ratio thresholds — (mesh longest bbox dim / avatar longest bbox dim).
        // 0.6 = mesh is 60% of avatar's largest extent (e.g. body, full bodysuit, hair)
        // 0.3 = major piece (dress, suit, coat)
        // 0.1 = accessory (boots, gloves, helmet)
        // <0.1 = tiny prop (rings, buttons, earrings)
        public float fullBodyRatio = 0.60f;
        public float majorPieceRatio = 0.30f;
        public float accessoryRatio = 0.10f;

        // Helper textures (anything not _MainTex/_BaseMap — normals, AO, spec,
        // metallic) get an additional clamp regardless of class.
        public int helperTextureMax = 256;

        // Where backup sidecars land for non-destructive Restore().
        public string backupFolder = "Assets/AvatarPipeline/_TextureBackup";

        // ---------- presets, ordered least → most aggressive ----------
        //
        // Values are read from <home>/config.json (unity.texture_optimizer)
        // via PipelineConfig, which silently falls back to the in-code
        // defaults when the file isn't present, so a single config edit
        // changes both the Python and Unity sides. The fallback values here
        // MUST match the orchestrator's bundled config defaults; a Python
        // drift test compares the two.

        /// <summary>Default tier. 2k face/body, 1k major piece, 512 accessory, 256 tiny.</summary>
        public static OptimizerConfig Default() => FromTier("default", new OptimizerConfig
        {
            fullBodySize = 2048,
            majorPieceSize = 1024,
            accessorySize = 512,
            tinyPropSize = 256,
            fullBodyRatio = 0.60f,
            majorPieceRatio = 0.30f,
            accessoryRatio = 0.10f,
            helperTextureMax = 256,
        });

        /// <summary>Step every bucket down by one. Useful when default isn't enough VRAM cut.</summary>
        public static OptimizerConfig Aggressive() => FromTier("aggressive", new OptimizerConfig
        {
            fullBodySize = 1024,
            majorPieceSize = 512,
            accessorySize = 256,
            tinyPropSize = 128,
            fullBodyRatio = 0.60f,
            majorPieceRatio = 0.30f,
            accessoryRatio = 0.10f,
            helperTextureMax = 128,
        });

        /// <summary>Quest-grade. 1k cap on body, helpers down to 64, tiny props at 64.</summary>
        public static OptimizerConfig Quest() => FromTier("quest", new OptimizerConfig
        {
            fullBodySize = 1024,
            majorPieceSize = 512,
            accessorySize = 128,
            tinyPropSize = 64,
            fullBodyRatio = 0.60f,
            majorPieceRatio = 0.30f,
            accessoryRatio = 0.10f,
            helperTextureMax = 64,
        });

        /// <summary>Floor — last resort before content removal. Forces everything to 256/64.</summary>
        public static OptimizerConfig Floor() => FromTier("floor", new OptimizerConfig
        {
            fullBodySize = 512,
            majorPieceSize = 256,
            accessorySize = 128,
            tinyPropSize = 64,
            fullBodyRatio = 0.60f,
            majorPieceRatio = 0.30f,
            accessoryRatio = 0.10f,
            helperTextureMax = 64,
        });

        /// <summary>
        /// Build an OptimizerConfig from the named tier in
        /// &lt;home&gt;/config.json, copying values onto the supplied
        /// fallback. Fields the JSON didn't supply (zero in the JsonUtility
        /// parse) keep the fallback's value — so partial config files work.
        /// The <c>backupFolder</c> field always uses the in-code default
        /// (it's a project-relative Unity path, not global tuning).
        /// </summary>
        static OptimizerConfig FromTier(string tier, OptimizerConfig fallback)
        {
            var raw = AvatarPipeline.PipelineConfig.GetTextureOptimizer(
                tier,
                new AvatarPipeline.PipelineConfig.TextureOptimizerTier
                {
                    fullBodySize = fallback.fullBodySize,
                    majorPieceSize = fallback.majorPieceSize,
                    accessorySize = fallback.accessorySize,
                    tinyPropSize = fallback.tinyPropSize,
                    fullBodyRatio = fallback.fullBodyRatio,
                    majorPieceRatio = fallback.majorPieceRatio,
                    accessoryRatio = fallback.accessoryRatio,
                    helperTextureMax = fallback.helperTextureMax,
                });
            return new OptimizerConfig
            {
                fullBodySize     = raw.fullBodySize     != 0 ? raw.fullBodySize     : fallback.fullBodySize,
                majorPieceSize   = raw.majorPieceSize   != 0 ? raw.majorPieceSize   : fallback.majorPieceSize,
                accessorySize    = raw.accessorySize    != 0 ? raw.accessorySize    : fallback.accessorySize,
                tinyPropSize     = raw.tinyPropSize     != 0 ? raw.tinyPropSize     : fallback.tinyPropSize,
                fullBodyRatio    = raw.fullBodyRatio    != 0f ? raw.fullBodyRatio    : fallback.fullBodyRatio,
                majorPieceRatio  = raw.majorPieceRatio  != 0f ? raw.majorPieceRatio  : fallback.majorPieceRatio,
                accessoryRatio   = raw.accessoryRatio   != 0f ? raw.accessoryRatio   : fallback.accessoryRatio,
                helperTextureMax = raw.helperTextureMax != 0 ? raw.helperTextureMax : fallback.helperTextureMax,
                backupFolder     = fallback.backupFolder,
            };
        }
    }

    public class OptimizationReport
    {
        public int texturesScanned;
        public int texturesShrunk;
        public long estimatedVramSavedBytes;   // best-effort: sum of (oldArea - newArea) * 4 bytes
        public List<string> notes;             // one human-readable line per shrunk asset
    }

    // ------------------------------------------------------------------
    // Menu entry — the avatar comes from AvatarRoots: the selected avatar
    // root (or anything under it), else the only avatar in the scene.
    // ------------------------------------------------------------------

    public static class TextureOptimizerMenu
    {
        const string SENTINEL = "[AVATAR_PIPELINE]";

        [MenuItem("Tools/Avatar Pipeline/Optimize/Textures")]
        public static void OptimizeActiveAvatar()
        {
            GameObject avatar;
            try
            {
                avatar = AvatarRoots.Require(null, allowSelection: true);
            }
            catch (Exception e)
            {
                AvatarPipeline.OutfitPipeline.LogError($"TextureOptimizer: {e.Message}; nothing to optimize");
                return;
            }

            try
            {
                var cfg = new OptimizerConfig();
                var report = TextureOptimizer.OptimizeAvatar(avatar, cfg);

                // Per-asset notes are useful when something looks wrong; keep them
                // at info level so they don't flood the console on routine runs.
                if (report.notes != null)
                {
                    foreach (var note in report.notes)
                        Debug.Log($"{SENTINEL} TextureOptimizer:   {note}");
                }

                var done = new JsonObj();
                done.Set("entry", "TextureOptimizer");
                done.Set("avatar", avatar.name);
                done.Set("textures_scanned", report.texturesScanned);
                done.Set("textures_shrunk", report.texturesShrunk);
                done.Set("estimated_mb_saved", (float)(report.estimatedVramSavedBytes / 1024.0 / 1024.0));
                done.Set("backup_folder", cfg.backupFolder);
                AvatarPipeline.OutfitPipeline.LogDone(done);
            }
            catch (Exception e)
            {
                AvatarPipeline.OutfitPipeline.LogError(e);
            }
        }
    }
}
