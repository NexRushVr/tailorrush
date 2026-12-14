// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// Console output for the Variants tools. Every message is forced onto one line
    /// because the Unity MCP console bridge truncates multi-line log entries.
    ///
    ///   [AVATAR_PIPELINE] VARIANTS &lt;tool&gt; ...        progress, one line per operation
    ///   [AVATAR_PIPELINE] VARIANTS WARN &lt;tool&gt; ...   skipped or suspicious, run continues
    ///   [AVATAR_PIPELINE] VARIANTS ERROR &lt;tool&gt; ... an operation failed
    ///   [AVATAR_PIPELINE] DONE {"tool":"variants.&lt;tool&gt;",...}   terminal success
    ///   [AVATAR_PIPELINE] ERROR: variants.&lt;tool&gt;: ...          terminal failure
    /// </summary>
    internal static class VariantsLog
    {
        public const string Prefix = "[AVATAR_PIPELINE]";
        const string Tag = Prefix + " VARIANTS ";

        public static void Info(string tool, string message)
        {
            Debug.Log(Tag + tool + " " + OneLine(message));
        }

        public static void Warn(string tool, string message)
        {
            Debug.LogWarning(Tag + "WARN " + tool + " " + OneLine(message));
        }

        public static void Error(string tool, string message)
        {
            Debug.LogError(Tag + "ERROR " + tool + " " + OneLine(message));
        }

        public static void Done(JsonOut payload)
        {
            Debug.Log(Prefix + " DONE " + OneLine(payload.ToString()));
        }

        public static void Fail(string tool, string message)
        {
            Debug.LogError(Prefix + " ERROR: variants." + tool + ": " + OneLine(message));
        }

        public static string OneLine(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            return s.Replace("\r\n", " | ").Replace('\n', ' ').Replace('\r', ' ');
        }
    }

    /// <summary>Command-line flags for -executeMethod entry points.</summary>
    internal static class VariantsArgs
    {
        public static string Get(string flag)
        {
            var args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase)) return args[i + 1];
            return null;
        }

        public static List<string> GetAll(string flag)
        {
            var result = new List<string>();
            var args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase)) result.Add(args[i + 1]);
            return result;
        }

        public static bool Has(string flag)
        {
            foreach (var a in Environment.GetCommandLineArgs())
                if (string.Equals(a, flag, StringComparison.OrdinalIgnoreCase)) return true;
            return false;
        }
    }

    /// <summary>Project paths and asset-folder helpers.</summary>
    internal static class VariantsPaths
    {
        public const string MenuRoot = "Tools/Avatar Pipeline/Variants/";
        public const string GeneratedRoot = "Assets/AvatarPipeline/Generated";
        public const string LibraryRoot = "Library/AvatarPipeline";

        public static string ProjectRoot
        {
            get { return Path.GetFullPath(Path.Combine(Application.dataPath, "..")); }
        }

        /// <summary>Absolute path for an absolute or project-relative path.</summary>
        public static string ToAbsolute(string path)
        {
            if (string.IsNullOrEmpty(path)) return path;
            if (Path.IsPathRooted(path)) return Path.GetFullPath(path);
            return Path.GetFullPath(Path.Combine(ProjectRoot, path));
        }

        /// <summary>"Assets/..." style path when the file lives inside the project, else null.</summary>
        public static string ToProjectRelative(string path)
        {
            if (string.IsNullOrEmpty(path)) return null;
            var abs = ToAbsolute(path).Replace('\\', '/');
            var root = ProjectRoot.Replace('\\', '/').TrimEnd('/') + "/";
            if (!abs.StartsWith(root, StringComparison.OrdinalIgnoreCase)) return null;
            return abs.Substring(root.Length);
        }

        /// <summary>A file or folder name without characters that break paths or globs.</summary>
        public static string SanitizeName(string name)
        {
            if (string.IsNullOrEmpty(name)) return "unnamed";
            var sb = new StringBuilder();
            foreach (var ch in name)
            {
                if (ch == '[' || ch == ']') continue;
                if (Array.IndexOf(Path.GetInvalidFileNameChars(), ch) >= 0 || ch == '/' || ch == '\\') sb.Append('_');
                else sb.Append(ch);
            }
            var s = sb.ToString();
            while (s.Contains("  ")) s = s.Replace("  ", " ");
            s = s.Trim().Trim('.').Trim();
            return s.Length == 0 ? "unnamed" : s;
        }

        /// <summary>Create "Assets/A/B/C" folder by folder. Returns false on failure.</summary>
        public static bool EnsureAssetFolder(string folder)
        {
            folder = folder.Replace('\\', '/').TrimEnd('/');
            if (AssetDatabase.IsValidFolder(folder)) return true;
            var parts = folder.Split('/');
            if (parts.Length == 0 || parts[0] != "Assets") return false;
            var current = "Assets";
            for (int i = 1; i < parts.Length; i++)
            {
                var next = current + "/" + parts[i];
                if (!AssetDatabase.IsValidFolder(next))
                {
                    var guid = AssetDatabase.CreateFolder(current, parts[i]);
                    if (string.IsNullOrEmpty(guid)) return false;
                }
                current = next;
            }
            return true;
        }

        /// <summary>Absolute path of &lt;project&gt;/Library/AvatarPipeline/&lt;sub&gt;, created.</summary>
        public static string LibraryDir(string sub)
        {
            var dir = Path.Combine(ProjectRoot, LibraryRoot, sub);
            Directory.CreateDirectory(dir);
            return dir;
        }
    }

    /// <summary>Batch (-executeMethod) plumbing shared by every entry point.</summary>
    internal static class VariantsBatch
    {
        /// <summary>
        /// Runs a batch body and, in batchmode, exits Unity with 0 on success and 1 on
        /// failure. The body is responsible for its DONE / ERROR sentinel; an escaping
        /// exception is reported here.
        /// </summary>
        public static void Run(string tool, Func<bool> body)
        {
            bool ok = false;
            try
            {
                ok = body();
            }
            catch (Exception e)
            {
                VariantsLog.Fail(tool, e.GetType().Name + ": " + e.Message);
                Debug.LogException(e);
                ok = false;
            }
            if (Application.isBatchMode) EditorApplication.Exit(ok ? 0 : 1);
        }

        /// <summary>
        /// Opens the scene named by -scene (project-relative or absolute) when given,
        /// then checks that a scene with content is loaded. Interactive and MCP entry
        /// points never call this: they always work on the scene that is open.
        /// </summary>
        public static bool PrepareSceneFromArgs(string tool)
        {
            var scenePath = VariantsArgs.Get("-scene");
            if (!string.IsNullOrEmpty(scenePath))
            {
                var rel = VariantsPaths.ToProjectRelative(scenePath) ?? scenePath.Replace('\\', '/');
                if (!File.Exists(VariantsPaths.ToAbsolute(rel)))
                {
                    VariantsLog.Fail(tool, "scene not found: " + scenePath);
                    return false;
                }
                if (SceneManager.GetActiveScene().path != rel)
                {
                    EditorSceneManager.OpenScene(rel, OpenSceneMode.Single);
                    VariantsLog.Info(tool, "opened scene " + rel);
                }
            }
            var scene = SceneManager.GetActiveScene();
            if (!scene.IsValid() || !scene.isLoaded || scene.rootCount == 0)
            {
                VariantsLog.Fail(tool, "no scene with content is loaded; pass -scene Assets/<path>.unity");
                return false;
            }
            return true;
        }

        /// <summary>Saves a scene that already has a path. Never opens a Save As dialog.</summary>
        public static bool SaveSceneQuietly(Scene scene, string tool)
        {
            if (!scene.IsValid()) return false;
            if (string.IsNullOrEmpty(scene.path))
            {
                VariantsLog.Warn(tool, "the scene has never been saved, so it was not saved automatically; save it yourself");
                return false;
            }
            EditorSceneManager.MarkSceneDirty(scene);
            return EditorSceneManager.SaveScene(scene);
        }
    }

    /// <summary>Minimal one-object JSON writer for DONE payloads and small reports.</summary>
    internal sealed class JsonOut
    {
        readonly StringBuilder sb = new StringBuilder("{");
        bool first = true;

        JsonOut Key(string key)
        {
            if (!first) sb.Append(',');
            first = false;
            sb.Append(Quote(key)).Append(':');
            return this;
        }

        public JsonOut Str(string key, string value)
        {
            Key(key).sb.Append(value == null ? "null" : Quote(value));
            return this;
        }

        public JsonOut Num(string key, double value)
        {
            Key(key).sb.Append(value.ToString("0.######", CultureInfo.InvariantCulture));
            return this;
        }

        public JsonOut Bool(string key, bool value)
        {
            Key(key).sb.Append(value ? "true" : "false");
            return this;
        }

        public JsonOut Strs(string key, IEnumerable<string> values)
        {
            Key(key).sb.Append('[');
            bool f = true;
            foreach (var v in values)
            {
                if (!f) sb.Append(',');
                f = false;
                sb.Append(v == null ? "null" : Quote(v));
            }
            sb.Append(']');
            return this;
        }

        public JsonOut Raw(string key, string rawJson)
        {
            Key(key).sb.Append(string.IsNullOrEmpty(rawJson) ? "null" : rawJson);
            return this;
        }

        public override string ToString()
        {
            return sb.ToString() + "}";
        }

        public static string Quote(string s)
        {
            var o = new StringBuilder("\"");
            foreach (var ch in s)
            {
                switch (ch)
                {
                    case '"': o.Append("\\\""); break;
                    case '\\': o.Append("\\\\"); break;
                    case '\n': o.Append("\\n"); break;
                    case '\r': o.Append("\\r"); break;
                    case '\t': o.Append("\\t"); break;
                    default:
                        if (ch < 0x20) o.Append("\\u").Append(((int)ch).ToString("x4"));
                        else o.Append(ch);
                        break;
                }
            }
            return o.Append('"').ToString();
        }
    }
}
