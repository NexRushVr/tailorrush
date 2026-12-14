// SPDX-License-Identifier: GPL-3.0-or-later
using System.IO;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    /// <summary>
    /// Render a 1200x900 RGB PNG of the avatar from a front-facing camera.
    /// The VRChat SDK requires a thumbnail for first-time avatar uploads.
    /// Saves to Assets/AvatarPipeline/Thumbnails/&lt;avatar root name&gt;_thumb.png;
    /// Select that PNG in the SDK Builder when publishing a new avatar.
    ///
    /// Best-effort: requires Unity to have graphics (i.e. NOT -nographics).
    /// In headless graphics-disabled mode, returns null and the caller can
    /// fall back to a placeholder or skip the thumbnail.
    /// </summary>
    public static class ThumbnailCapture
    {
        // VRChat expects 1200x900 RGB (no alpha). 1024x1024 RGBA causes
        // the SDK's image upload to fail silently ("Failed to upload file").
        const int W = 1200;
        const int H = 900;
        public const string DIR = "Assets/AvatarPipeline/Thumbnails";

        /// <summary>Project-relative thumbnail path for an avatar root name.</summary>
        public static string AssetPathFor(string avatarName)
        {
            var safe = avatarName ?? "avatar";
            foreach (var c in Path.GetInvalidFileNameChars()) safe = safe.Replace(c, '_');
            return $"{DIR}/{safe}_thumb.png";
        }

        /// <summary>Returns the on-disk path of the saved thumbnail, or null on failure.</summary>
        public static string Capture(GameObject avatar)
        {
            if (avatar == null) return null;

            // Under -nographics every render reads back as a flat grey image. Writing it
            // would put a blank picture on the avatar's upload page, so skip loudly.
            if (SystemInfo.graphicsDeviceType == UnityEngine.Rendering.GraphicsDeviceType.Null)
            {
                Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} WARN: thumbnail skipped: no graphics device " +
                                 "(Unity runs -nographics). Capture it from the editor, or run the batch step with graphics.");
                return null;
            }

            // Ensure output directory exists
            if (!Directory.Exists(DIR)) Directory.CreateDirectory(DIR);
            var assetPath = AssetPathFor(avatar.name);
            var absPath = Path.GetFullPath(assetPath);

            GameObject camGo = null;
            RenderTexture rt = null;
            Texture2D tex = null;
            // Scripted renders with async shader compilation capture Unity's
            // cyan "still compiling" placeholder instead of the real material
            // (it has shipped as an upload thumbnail). Compile synchronously
            // for the capture and restore the setting afterwards.
            bool prevAsync = ShaderUtil.allowAsyncCompilation;
            try
            {
                ShaderUtil.allowAsyncCompilation = false;

                // Compute a sensible framing: position camera in front of avatar, looking at chest height.
                var bounds = ComputeRendererBounds(avatar);
                var center = bounds.center;
                var height = bounds.size.y;
                var dist = bounds.size.magnitude * 1.1f;
                if (dist < 1.0f) dist = 2.5f;

                camGo = new GameObject("__AvatarPipelineThumbCam");
                camGo.hideFlags = HideFlags.HideAndDontSave;
                var cam = camGo.AddComponent<Camera>();
                cam.transform.position = new Vector3(center.x, center.y + height * 0.10f, center.z + dist);
                cam.transform.LookAt(new Vector3(center.x, center.y + height * 0.10f, center.z));
                cam.fieldOfView = 35f;
                cam.nearClipPlane = 0.05f;
                cam.farClipPlane = 100f;
                cam.clearFlags = CameraClearFlags.SolidColor;
                cam.backgroundColor = new Color(0.15f, 0.15f, 0.18f, 1f);

                // RT can be the standard ARGB32; what matters is the Texture2D
                // format we ReadPixels INTO — RGB24 has no alpha channel, so
                // EncodeToPNG produces RGB PNG (no transparency).
                rt = new RenderTexture(W, H, 24, RenderTextureFormat.ARGB32);
                rt.Create();
                cam.targetTexture = rt;
                cam.aspect = (float)W / H;
                cam.Render(); // warm-up: forces the variants to compile
                cam.Render();

                tex = new Texture2D(W, H, TextureFormat.RGB24, mipChain: false);
                RenderTexture.active = rt;
                tex.ReadPixels(new Rect(0, 0, W, H), 0, 0);
                tex.Apply();
                RenderTexture.active = null;

                if (IsUniform(tex))
                {
                    Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} WARN: thumbnail render came out as one flat colour " +
                                     "(no graphics output, or the avatar is outside the camera); not saved.");
                    return null;
                }

                File.WriteAllBytes(absPath, tex.EncodeToPNG());
                AssetDatabase.ImportAsset(assetPath, ImportAssetOptions.ForceUpdate);

                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} thumbnail captured -> {assetPath}");
                return absPath;
            }
            catch (System.Exception e)
            {
                Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} thumbnail capture failed: {e.Message} " +
                                 $"(usually means Unity is running -nographics; thumbnail must be set manually)");
                return null;
            }
            finally
            {
                ShaderUtil.allowAsyncCompilation = prevAsync;
                if (camGo != null) Object.DestroyImmediate(camGo);
                if (rt != null) Object.DestroyImmediate(rt);
                if (tex != null) Object.DestroyImmediate(tex);
            }
        }

        /// <summary>True when every sampled pixel has the same colour (a blank render).</summary>
        public static bool IsUniform(Texture2D tex)
        {
            if (tex == null) return true;
            var first = tex.GetPixel(0, 0);
            int stepX = Mathf.Max(1, tex.width / 48), stepY = Mathf.Max(1, tex.height / 36);
            for (int y = 0; y < tex.height; y += stepY)
                for (int x = 0; x < tex.width; x += stepX)
                {
                    var c = tex.GetPixel(x, y);
                    if (Mathf.Abs(c.r - first.r) > 0.01f || Mathf.Abs(c.g - first.g) > 0.01f || Mathf.Abs(c.b - first.b) > 0.01f)
                        return false;
                }
            return true;
        }

        /// <summary>"Assets/..." form of an absolute path inside the project; "" for null.</summary>
        public static string ToProjectRelative(string absPath)
        {
            if (string.IsNullOrEmpty(absPath)) return "";
            var project = Path.GetFullPath(Directory.GetCurrentDirectory()).Replace('\\', '/').TrimEnd('/') + "/";
            var p = Path.GetFullPath(absPath).Replace('\\', '/');
            return p.StartsWith(project, System.StringComparison.OrdinalIgnoreCase) ? p.Substring(project.Length) : p;
        }

        static Bounds ComputeRendererBounds(GameObject root)
        {
            var renderers = root.GetComponentsInChildren<Renderer>(includeInactive: false);
            if (renderers.Length == 0)
                return new Bounds(root.transform.position, Vector3.one);

            var b = renderers[0].bounds;
            for (int i = 1; i < renderers.Length; i++) b.Encapsulate(renderers[i].bounds);
            return b;
        }
    }
}
