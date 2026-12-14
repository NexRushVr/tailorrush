// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Reads &lt;home&gt;/config.json, the single source of truth for global
    /// tuning shared between the Python orchestrator and these Unity-side
    /// tools. &lt;home&gt; is $AVATAR_PIPELINE_HOME when set, else
    /// ~/.avatar-pipeline. Editing the JSON changes behavior on both sides on
    /// the next launch.
    ///
    /// The Python side (tools/orchestrator config) seeds the file with bundled
    /// defaults. From Unity we only READ it; if it's missing or malformed we
    /// fall through to the in-code defaults, so a project that only has the
    /// editor scripts (no orchestrator) still works.
    ///
    /// Also holds the cross-language contract names the C# side needs (see
    /// docs/dev/ARCHITECTURE.md): home dir, args file, manifests dir, default
    /// outfit import dir and the EditorPrefs prefix.
    ///
    /// JsonUtility caveat: it can't round-trip Dictionary&lt;string, T&gt;,
    /// so the per-tier subtree is parsed as a flat object with explicit
    /// fields per tier (default/aggressive/quest/floor). The Python side
    /// writes the same shape.
    /// </summary>
    public static class PipelineConfig
    {
        // Console-log prefix; matches the rest of the editor scripts
        // (TextureOptimizer / BudgetPlanner / OutfitPipeline).
        const string SENTINEL = "[AVATAR_PIPELINE]";

        // --- contract names (docs/dev/ARCHITECTURE.md) ----------------------
        public const string HOME_ENV_VAR = "AVATAR_PIPELINE_HOME";
        public const string HOME_DIR_NAME = ".avatar-pipeline";
        public const string LIBRARY_DIR = "Library/AvatarPipeline";
        public const string ARGS_FILE = LIBRARY_DIR + "/outfit_args.json";
        public const string MANIFESTS_DIR = "Assets/AvatarPipeline/Manifests";
        public const string DEFAULT_OUTFIT_IMPORT_DIR = "Assets/AvatarPipeline/Outfits";
        public const string EDITOR_PREFS_PREFIX = "AvatarPipeline.";
        public const string PHYSBONE_SNAPSHOT_SUBDIR = "physbone_snapshots";
        public const string DEFAULT_PROFILE = "default";

        const string CONFIG_FILE_NAME = "config.json";
        const string ACTIVE_PROFILE_FILE_NAME = "active_profile";

        // Cached parse — read once per editor session. Use ReloadFromDisk()
        // to invalidate after manual edits.
        static RootConfig _cached;
        static bool _loaded;
        static bool _logged;

        /// <summary>Resolved user data home: $AVATAR_PIPELINE_HOME, else ~/.avatar-pipeline.</summary>
        public static string GetHomeDir()
        {
            var env = Environment.GetEnvironmentVariable(HOME_ENV_VAR);
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrEmpty(env))
            {
                // Match the Python and Blender side, which expand a leading "~".
                if (env == "~") return home;
                if (env.StartsWith("~/") || env.StartsWith("~\\")) return Path.Combine(home, env.Substring(2));
                return env;
            }
            return Path.Combine(home, HOME_DIR_NAME);
        }

        /// <summary>Resolved path to &lt;home&gt;/config.json.</summary>
        public static string GetConfigPath()
        {
            return Path.Combine(GetHomeDir(), CONFIG_FILE_NAME);
        }

        /// <summary>
        /// Name stored in &lt;home&gt;/active_profile, or null when the file is
        /// missing or empty. Never throws.
        /// </summary>
        public static string GetActiveProfileName()
        {
            try
            {
                var path = Path.Combine(GetHomeDir(), ACTIVE_PROFILE_FILE_NAME);
                if (!File.Exists(path)) return null;
                var name = File.ReadAllText(path).Trim();
                return string.IsNullOrEmpty(name) ? null : name;
            }
            catch
            {
                return null;
            }
        }

        /// <summary>
        /// The active profile (&lt;home&gt;/profiles/&lt;active_profile&gt;.json), or
        /// null when there is none or it can't be read. Only the fields the
        /// editor scripts use are mapped; see the profile schema in
        /// docs/dev/ARCHITECTURE.md. Never throws.
        /// </summary>
        public static ProfileInfo GetActiveProfile()
        {
            var name = GetActiveProfileName();
            if (name == null) return null;
            try
            {
                var path = Path.Combine(GetHomeDir(), "profiles", name + ".json");
                if (!File.Exists(path)) return null;
                var info = JsonUtility.FromJson<ProfileInfo>(File.ReadAllText(path));
                if (info != null && string.IsNullOrEmpty(info.name)) info.name = name;
                return info;
            }
            catch
            {
                return null;
            }
        }

        /// <summary>
        /// Get the texture-optimizer settings for a tier ("default",
        /// "aggressive", "quest", "floor"). Returns the in-code defaults
        /// (passed via <paramref name="fallback"/>) if the config file is
        /// missing, malformed, or doesn't contain the requested tier.
        /// </summary>
        public static TextureOptimizerTier GetTextureOptimizer(string tier, TextureOptimizerTier fallback)
        {
            var root = LoadOrDefault();
            if (root == null || root.unity == null || root.unity.texture_optimizer == null)
                return fallback;

            TextureOptimizerTier t = null;
            switch ((tier ?? "").ToLowerInvariant())
            {
                case "default":    t = root.unity.texture_optimizer.@default; break;
                case "aggressive": t = root.unity.texture_optimizer.aggressive; break;
                case "quest":      t = root.unity.texture_optimizer.quest; break;
                case "floor":      t = root.unity.texture_optimizer.floor; break;
            }

            // JsonUtility produces a fresh instance with all-zero numeric
            // fields when the JSON object is missing — distinguish "key was
            // present" from "key absent" by looking for any non-zero value.
            if (t == null || (t.fullBodySize == 0 && t.majorPieceSize == 0 &&
                              t.accessorySize == 0 && t.tinyPropSize == 0))
            {
                return fallback;
            }
            return t;
        }

        /// <summary>
        /// Budget planner shortcut tiers in MB. Returns <paramref name="fallback"/>
        /// when config is missing.
        /// </summary>
        public static int[] GetBudgetTiersMb(int[] fallback)
        {
            var root = LoadOrDefault();
            if (root == null || root.unity == null || root.unity.budget_planner == null
                || root.unity.budget_planner.tiers_mb == null
                || root.unity.budget_planner.tiers_mb.Length == 0)
            {
                return fallback;
            }
            return root.unity.budget_planner.tiers_mb;
        }

        /// <summary>
        /// unity.piece_name_strip_prefixes: prefixes OutfitWirer removes from
        /// piece names before they become menu entries (for example a vendor
        /// name every mesh starts with). Default: empty.
        /// </summary>
        public static string[] GetPieceNameStripPrefixes()
        {
            var root = LoadOrDefault();
            return CleanList(root?.unity?.piece_name_strip_prefixes);
        }

        /// <summary>
        /// unity.strip_contact_prefixes: normalized name prefixes of the
        /// interaction features StripInteractionContacts removes. Default: empty
        /// (the tool then does nothing).
        /// </summary>
        public static string[] GetStripContactPrefixes()
        {
            var root = LoadOrDefault();
            return CleanList(root?.unity?.strip_contact_prefixes);
        }

        /// <summary>
        /// unity.poiyomi_shader: explicit shader name MaterialBinder rebinds
        /// missing-shader materials to. Empty = auto-detect (see MaterialBinder).
        /// </summary>
        public static string GetPoiyomiShaderName()
        {
            var root = LoadOrDefault();
            var s = root?.unity?.poiyomi_shader;
            return string.IsNullOrWhiteSpace(s) ? null : s.Trim();
        }

        /// <summary>Drop the in-process cache so the next call re-reads the file.</summary>
        public static void ReloadFromDisk()
        {
            _cached = null;
            _loaded = false;
            _logged = false;
        }

        // -------------------------------------------------------------------
        // Internals
        // -------------------------------------------------------------------

        static string[] CleanList(string[] raw)
        {
            if (raw == null) return Array.Empty<string>();
            var list = new List<string>();
            foreach (var s in raw)
                if (!string.IsNullOrWhiteSpace(s)) list.Add(s);
            return list.ToArray();
        }

        static RootConfig LoadOrDefault()
        {
            if (_loaded) return _cached;
            _loaded = true;

            string path = GetConfigPath();
            if (!File.Exists(path))
            {
                LogMissingOnce(path);
                _cached = null;
                return null;
            }

            try
            {
                string json = File.ReadAllText(path);
                _cached = JsonUtility.FromJson<RootConfig>(json);
            }
            catch (Exception ex)
            {
                Debug.Log($"{SENTINEL} config.json parse failed ({ex.Message}); using built-in defaults");
                _cached = null;
            }
            return _cached;
        }

        static void LogMissingOnce(string path)
        {
            if (_logged) return;
            _logged = true;
            // Info-level (Debug.Log, not LogWarning) — the common case for
            // users who installed only the editor scripts without the Python
            // orchestrator. Single line, not a warning.
            Debug.Log($"{SENTINEL} config not found at {path}, using built-in defaults");
        }

        // -------------------------------------------------------------------
        // [Serializable] mirror of the JSON schema. JsonUtility only knows
        // about explicit fields and arrays — no Dictionary<>. Per-tier
        // structure uses named fields rather than a dict so it round-trips.
        // -------------------------------------------------------------------

        [Serializable]
        class RootConfig
        {
            public int version;
            public UnitySection unity;
            // The blender.* subtree is owned by the Python side and not
            // modelled here. Unknown fields are ignored by JsonUtility.
        }

        [Serializable]
        class UnitySection
        {
            public TextureOptimizerSection texture_optimizer;
            public BudgetPlannerSection budget_planner;
            public string[] piece_name_strip_prefixes;
            public string[] strip_contact_prefixes;
            public string poiyomi_shader;
        }

        [Serializable]
        class TextureOptimizerSection
        {
            // 'default' is a C# keyword — escape with @.
            public TextureOptimizerTier @default;
            public TextureOptimizerTier aggressive;
            public TextureOptimizerTier quest;
            public TextureOptimizerTier floor;
        }

        [Serializable]
        public class TextureOptimizerTier
        {
            public int fullBodySize;
            public int majorPieceSize;
            public int accessorySize;
            public int tinyPropSize;
            public float fullBodyRatio;
            public float majorPieceRatio;
            public float accessoryRatio;
            public int helperTextureMax;
        }

        [Serializable]
        class BudgetPlannerSection
        {
            public int[] tiers_mb;
            public string[] tier_labels;
        }

        /// <summary>Profile fields the editor scripts read (a subset of the profile JSON).</summary>
        [Serializable]
        public class ProfileInfo
        {
            public string name;
            public string unity_main_scene;
            public string blender_body_mesh;
            public string blender_armature;
            public string unity_outfit_import_dir;
        }
    }
}
