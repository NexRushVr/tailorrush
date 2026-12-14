// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace AvatarPipeline
{
    // Args file shape — written by the Python orchestrator (tools/orchestrator
    // unity runner) to Library/AvatarPipeline/outfit_args.json. The payload is
    // flat because JsonUtility cannot parse nested dictionaries; unknown keys
    // are ignored.
    [Serializable]
    public class OutfitArgs
    {
        public string outfit_name;
        // Absolute path of the Blender-exported outfit FBX.
        public string outfit_fbx;
        public string outfit_sha256;
        public string export_origin;
        public string automatic_source_sha256;
        // Name of the avatar variant (profile outfit_naming_template). Used as
        // the imported FBX file name and, when avatar_root_name is empty, as
        // the new name of the single avatar root.
        public string avatar_name;
        // Which avatar root to work on. Empty = the scene must hold exactly one
        // VRCAvatarDescriptor. When set, the root keeps its name (in-place
        // projects share one root between many outfits).
        public string avatar_root_name;
        public string scene_path;
        // Profile mesh/armature names. Empty = the active profile's names, else
        // the documented defaults "Body" / "Armature".
        public string body_mesh;
        public string armature;
        // Project-relative folder the outfit FBX is copied into. Empty =
        // Assets/AvatarPipeline/Outfits.
        public string unity_outfit_import_dir;
        // Active profile name; keys the PhysBone snapshot folder. Either key
        // is accepted (the orchestrator writes profile_name).
        public string profile;
        public string profile_name;
        public string[] material_package_sha256;  // per companion material, for preparation reruns
        public string[] companion_unitypackages;  // vendor mats packages (extracted Python-side) to bind
        public string[] companion_materials;
        public string[] companion_material_owners;
        public string material_folder;
        public string[] texture_folders;
        // If non-empty, after clearing blueprintId we restore THIS value, so the
        // SDK uploads as an UPDATE to the existing avatar rather than creating
        // a new one. Useful for re-fitting an outfit and replacing v1 with v2.
        public string preserve_blueprint_id;
        // Optional MaterialBinder hint: when several materials match a slot
        // (e.g. 24 "Dress *" colorway variants for the dress sub-meshes),
        // MaterialBinder prefers ones whose name contains this token. Lets you
        // pick a single flavor (e.g. "Red") to apply consistently across all
        // matching sub-meshes instead of getting a different variant on each.
        public string preferred_material_token;
        // Absolute path to a reference Unity scene that has working PhysBones
        // set up on the same base avatar. If non-empty (and no JSON snapshot is
        // used), RunFromArgs runs PhysBoneRecovery against this scene after
        // attaching the outfit.
        public string physbone_reference_scene;
        // Absolute path to a portable JSON snapshot of the PhysBone setup
        // (written by "Tools/Avatar Pipeline/PhysBones/Snapshot to JSON").
        // When set AND the file exists, this is preferred over the scene-based
        // recovery. The orchestrator decides which to populate.
        public string physbone_snapshot_json;

        // Graft NEW outfit bones (skirt/sleeve/tail chains etc. present in the
        // FBX armature but absent from the avatar) onto the avatar skeleton.
        // Set by the checkpoint flow so a vendor outfit that keeps its own rig
        // keeps its flowy bones drivable on the avatar.
        public bool graft_new_bones;
        // Flip defaultOn=false on every other "VRCFury_Toggle_*" holder so the
        // new outfit is the only one visible on first load. Off by default:
        // in-place projects hold many outfits and must not lose their defaults.
        public bool disable_other_outfit_toggles;
        // Normalized name prefixes for StripInteractionContacts. Empty = use
        // config unity.strip_contact_prefixes.
        public string[] strip_contact_prefixes;

        // --- documented defaults --------------------------------------------
        public string ImportDirOrDefault =>
            string.IsNullOrEmpty(unity_outfit_import_dir)
                ? PipelineConfig.DEFAULT_OUTFIT_IMPORT_DIR
                : unity_outfit_import_dir.Replace('\\', '/').TrimEnd('/');
        // profile or profile_name; null when neither is set.
        public string ProfileName => !string.IsNullOrEmpty(profile) ? profile
                                   : !string.IsNullOrEmpty(profile_name) ? profile_name : null;
    }

    public static class OutfitPipeline
    {
        public const string SENTINEL_PREFIX = "[AVATAR_PIPELINE]";
        public const string DONE = SENTINEL_PREFIX + " DONE";
        public const string ERROR = SENTINEL_PREFIX + " ERROR:";

        [MenuItem("Tools/Avatar Pipeline/Pipeline/Run From Args")]
        public static void RunFromArgs()
        {
            try
            {
                var args = LoadArgs();
                Debug.Log($"{SENTINEL_PREFIX} START run for {args.outfit_name}");

                OutfitImporter.AssetPathFor(args); // Validate before opening or modifying the scene.
                var scene = OpenSceneIfNeeded(args.scene_path);

                // Resolve the avatar BEFORE importing so a scene with several
                // roots fails fast, without touching the project.
                var avatar = AvatarRoots.Require(scene, args.avatar_root_name, allowSelection: false);

                var fbxPath = OutfitImporter.Import(args);
                AssetDatabase.SaveAssets();
                AssetDatabase.Refresh();

                // Clone projects carry one root per outfit variant: name it after
                // the variant. A named root (avatar_root_name) is shared, so it
                // keeps its name.
                if (string.IsNullOrEmpty(args.avatar_root_name) && !string.IsNullOrEmpty(args.avatar_name)
                    && avatar.name != args.avatar_name)
                    OutfitWirer.RenameAvatar(avatar, args.avatar_name);

                var outfitGo = OutfitWirer.AttachOutfit(avatar, args.outfit_name, fbxPath,
                    graftNewBones: args.graft_new_bones,
                    armatureName: ConfiguredArmature(args) ?? "Armature",
                    bodyMeshName: ConfiguredBodyMesh(args) ?? "Body");
                var missing = MaterialBinder.ImportCompanionsAndBind(outfitGo, args.companion_unitypackages,
                    args.preferred_material_token, args.companion_materials, args.material_folder,
                    args.companion_material_owners);

                OutfitWirer.AddVRCFuryToggle(avatar, args.outfit_name, outfitGo,
                    extraTargets: null,
                    disableOtherOutfitToggles: args.disable_other_outfit_toggles);

                // Auto-recover PhysBones. Prefer a portable JSON snapshot
                // (written by "Tools/Avatar Pipeline/PhysBones/Snapshot to JSON")
                // when present; otherwise fall back to the scene-based path that
                // copies components out of a reference scene. Cloned projects
                // don't carry a hand-tuned PhysBone setup, so this replay step
                // is what gives every new outfit clone its PhysBones.
                bool didJsonSnapshot = false;
                if (!string.IsNullOrEmpty(args.physbone_snapshot_json))
                {
                    if (File.Exists(args.physbone_snapshot_json))
                    {
                        Debug.Log($"{SENTINEL_PREFIX} auto-applying PhysBones from JSON snapshot {args.physbone_snapshot_json}");
                        PhysBoneRecovery.LoadFromJson(args.physbone_snapshot_json, avatar);
                        didJsonSnapshot = true;
                    }
                    else
                    {
                        Debug.LogWarning(
                            $"{SENTINEL_PREFIX} physbone_snapshot_json set but file " +
                            $"not found: {args.physbone_snapshot_json} — falling back to scene-based recovery");
                    }
                }
                if (!didJsonSnapshot && !string.IsNullOrEmpty(args.physbone_reference_scene))
                {
                    if (File.Exists(args.physbone_reference_scene))
                    {
                        Debug.Log($"{SENTINEL_PREFIX} auto-applying PhysBones from {args.physbone_reference_scene}");
                        PhysBoneRecovery.RunSafely(args.physbone_reference_scene, avatar);
                    }
                    else
                    {
                        Debug.LogWarning(
                            $"{SENTINEL_PREFIX} physbone_reference_scene set but file " +
                            $"not found: {args.physbone_reference_scene} — skipping auto-recovery");
                    }
                }

                BlueprintReset.Clear(avatar);

                // If the user wants to UPDATE an existing avatar (rather than
                // create a new one), restore the saved blueprint ID after the clear.
                if (!string.IsNullOrEmpty(args.preserve_blueprint_id))
                {
                    BlueprintReset.SetBlueprintId(avatar, args.preserve_blueprint_id);
                }

                // Capture a thumbnail PNG for the SDK panel. Requires graphics
                // and logs a warning under -nographics.
                var thumbnail = ThumbnailCapture.Capture(avatar);

                EditorSceneManager.MarkSceneDirty(avatar.scene);
                EditorSceneManager.SaveOpenScenes();
                AssetDatabase.SaveAssets();

                // Report VRChat PC perf metrics + rank so the user sees the
                // budget impact of the added outfit. Never let it break a run.
                string perfRank = "";
                try { perfRank = PerfRankReporter.Report(avatar).rank.ToString(); }
                catch (Exception perfEx) { Debug.LogWarning($"{SENTINEL_PREFIX} PERF RANK: reporter failed: {perfEx.Message}"); }

                var done = new JsonObj();
                done.Set("entry", "RunFromArgs");
                done.Set("outfit", args.outfit_name);
                done.Set("avatar", avatar.name);
                done.Set("scene", avatar.scene.path);
                done.Set("fbx", fbxPath);
                done.Set("thumbnail", ThumbnailCapture.ToProjectRelative(thumbnail));
                done.Set("blueprint_id", BlueprintReset.GetBlueprintId(avatar));
                done.Set("perf_rank", perfRank);
                done.SetRaw("missing_material_slots", "[" + string.Join(",", missing.Select(JsonWriter.Str)) + "]");
                done.SetRaw("texture_folders", "[" + string.Join(",",
                    (args.texture_folders ?? new string[0]).Select(JsonWriter.Str)) + "]");
                AddBatchDiagnostics(done);
                LogDone(done);
            }
            catch (Exception e)
            {
                LogError(e);
                throw;
            }
        }

        /// <summary>
        /// Same as RunFromArgs but first removes previously-attached copies of
        /// this outfit: outfit GameObjects, its VRCFury toggle holders and
        /// prefab instances of its FBX.
        ///
        /// Walks the target avatar's whole subtree plus scene objects that sit
        /// outside every avatar root, because earlier runs accumulated
        /// duplicates that direct-children cleanup missed (instances nested
        /// deeper, or stacked under prior toggle holders). Other avatar roots
        /// in the scene (derived roots) are never touched.
        /// </summary>
        [MenuItem("Tools/Avatar Pipeline/Pipeline/Run From Args (Clean)")]
        public static void RunFromArgsClean()
        {
            try
            {
                var args = LoadArgs();
                OutfitImporter.AssetPathFor(args); // Validate before opening or modifying the scene.
                var scene = OpenSceneIfNeeded(args.scene_path);

                int removed = AggressiveCleanup(scene, args);
                Debug.Log($"{SENTINEL_PREFIX} AggressiveCleanup: removed {removed} stale GameObject(s) from scene");
            }
            catch (Exception e)
            {
                LogError(e);
                throw;
            }

            RunFromArgs();
        }

        /// <summary>
        /// Destroy stale copies of the outfit (see RunFromArgsClean) and save
        /// the scene. Returns the count destroyed.
        /// </summary>
        static int AggressiveCleanup(Scene scene, OutfitArgs args)
        {
            string outfitName = args.outfit_name;
            // Resolve the avatar first: a mutating cleanup must know which
            // root it may touch.
            var avatar = AvatarRoots.Require(scene, args.avatar_root_name, allowSelection: false);
            var allAvatars = AvatarRoots.FindAll(scene);

            string outfitFbxPath = OutfitImporter.AssetPathFor(args);
            var outfitFbx = AssetDatabase.LoadAssetAtPath<GameObject>(outfitFbxPath);
            string toggleHolderName = $"VRCFury_Toggle_{outfitName}";

            int destroyed = 0;
            var allRoots = scene.GetRootGameObjects();
            Debug.Log($"{SENTINEL_PREFIX} AggressiveCleanup: scanning avatar '{avatar.name}' and {allRoots.Length} scene root(s)");
            var toDestroy = new List<GameObject>();
            var protectedRoots = new HashSet<GameObject>(allAvatars);
            foreach (var root in allRoots)
            {
                if (avatar.transform.IsChildOf(root.transform))
                {
                    CollectMatching(avatar, protectedRoots, outfitName, toggleHolderName, outfitFbx, toDestroy);
                    continue;
                }
                // Another avatar root lives under this scene root: leave it alone.
                if (allAvatars.Any(a => a != null && a.transform.IsChildOf(root.transform))) continue;
                CollectMatching(root, protectedRoots, outfitName, toggleHolderName, outfitFbx, toDestroy);
            }
            // Log what we found
            var nameCounts = new Dictionary<string, int>();
            foreach (var go in toDestroy)
            {
                if (go == null) continue;
                var k = go.name + (PrefabUtility.IsOutermostPrefabInstanceRoot(go) ? " [prefab-root]" : "");
                if (!nameCounts.ContainsKey(k)) nameCounts[k] = 0;
                nameCounts[k]++;
            }
            foreach (var kv in nameCounts)
                Debug.Log($"{SENTINEL_PREFIX}   to-destroy: {kv.Key} x{kv.Value}");
            foreach (var go in toDestroy)
            {
                if (go == null) continue;
                UnityEngine.Object.DestroyImmediate(go);
                destroyed++;
            }
            // Force scene to mark dirty so the destruction persists on save
            EditorSceneManager.MarkSceneDirty(scene);
            EditorSceneManager.SaveScene(scene);
            return destroyed;
        }

        static void CollectMatching(GameObject go, HashSet<GameObject> protectedRoots, string outfitName,
                                     string toggleHolderName, GameObject outfitFbx, List<GameObject> bucket)
        {
            if (go == null) return;
            bool match = false;

            // Never collect an avatar root itself, whatever its name.
            if (!protectedRoots.Contains(go))
            {
                // Match by name — works for our directly-created GameObjects (toggle holder)
                // and the renamed prefab-instance root. Per-piece toggle holders are
                // named "VRCFury_Toggle_{outfitName}_{piece}" — match by prefix so
                // they get cleaned up too on a re-run.
                if (go.name == outfitName ||
                    go.name == toggleHolderName ||
                    go.name.StartsWith(toggleHolderName + "_")) match = true;

                // Match prefab-instance ROOT only (NOT inner children). DestroyImmediate
                // on a child of a prefab instance doesn't actually remove it from the
                // parent — only destroying the root cascades. Use IsOutermostPrefabInstanceRoot
                // to check.
                if (!match && outfitFbx != null && PrefabUtility.IsOutermostPrefabInstanceRoot(go))
                {
                    var src = PrefabUtility.GetCorrespondingObjectFromOriginalSource(go);
                    if (src != null)
                    {
                        var srcRoot = src.transform.root.gameObject;
                        if (srcRoot == outfitFbx) match = true;
                    }
                }
            }

            if (match)
            {
                bucket.Add(go);
                return;  // root destruction cascades to children
            }
            // Snapshot children (avoid mutation while iterating)
            var kids = new List<GameObject>();
            foreach (Transform t in go.transform) kids.Add(t.gameObject);
            foreach (var k in kids)
                CollectMatching(k, protectedRoots, outfitName, toggleHolderName, outfitFbx, bucket);
        }

        /// <summary>Load the args file; throws when it is missing or has no outfit_name.</summary>
        public static OutfitArgs LoadArgs()
        {
            var path = PipelineConfig.ARGS_FILE;
            if (!File.Exists(path))
                throw new FileNotFoundException(
                    $"{path} not found — the orchestrator (python tools/run.py unity_runner ...) " +
                    "writes it before invoking Unity.");
            var args = JsonUtility.FromJson<OutfitArgs>(File.ReadAllText(path));
            if (args == null || string.IsNullOrEmpty(args.outfit_name))
                throw new Exception($"{path} missing outfit_name");
            Debug.Log($"{SENTINEL_PREFIX} loaded args from {path} (outfit={args.outfit_name})");
            return args;
        }

        /// <summary>
        /// Load the args file when it exists (any fields may be empty), else null.
        /// Used by tools that only borrow a few names from it (scene, root,
        /// body mesh, profile). Never throws.
        /// </summary>
        public static OutfitArgs TryLoadArgs()
        {
            var path = PipelineConfig.ARGS_FILE;
            if (!File.Exists(path)) return null;
            try
            {
                return JsonUtility.FromJson<OutfitArgs>(File.ReadAllText(path));
            }
            catch (Exception e)
            {
                Debug.LogWarning($"{SENTINEL_PREFIX} could not parse {path}: {e.Message}");
                return null;
            }
        }

        // --- names for tools that run outside a full outfit run ---------------
        // Args file first (it was written for this project), then the active
        // profile (base projects and menu use have no args file). Null = not
        // configured; each caller applies its own documented default.

        internal static string ConfiguredBodyMesh(OutfitArgs args)
        {
            if (!string.IsNullOrEmpty(args?.body_mesh)) return args.body_mesh;
            var p = PipelineConfig.GetActiveProfile();
            return string.IsNullOrEmpty(p?.blender_body_mesh) ? null : p.blender_body_mesh;
        }

        internal static string ConfiguredArmature(OutfitArgs args)
        {
            if (!string.IsNullOrEmpty(args?.armature)) return args.armature;
            var p = PipelineConfig.GetActiveProfile();
            return string.IsNullOrEmpty(p?.blender_armature) ? null : p.blender_armature;
        }

        internal static string ConfiguredScene(OutfitArgs args)
        {
            if (!string.IsNullOrEmpty(args?.scene_path)) return args.scene_path;
            var p = PipelineConfig.GetActiveProfile();
            return string.IsNullOrEmpty(p?.unity_main_scene) ? null : p.unity_main_scene;
        }

        /// <summary>
        /// Open <paramref name="scenePath"/> unless it is already the active
        /// scene (re-opening would discard unsaved edits). Empty = the active
        /// scene.
        /// </summary>
        internal static Scene OpenSceneIfNeeded(string scenePath)
        {
            var active = EditorSceneManager.GetActiveScene();
            if (string.IsNullOrEmpty(scenePath))
            {
                Debug.Log($"{SENTINEL_PREFIX} scene_path is empty; using the active scene '{active.path}'");
                return active;
            }
            scenePath = scenePath.Replace('\\', '/');
            if (active.IsValid() && string.Equals(active.path, scenePath, StringComparison.OrdinalIgnoreCase))
                return active;
            if (!File.Exists(scenePath))
                throw new FileNotFoundException($"scene not found: {scenePath}");
            return EditorSceneManager.OpenScene(scenePath, OpenSceneMode.Single);
        }

        // --- console sentinel -------------------------------------------------

        /// <summary>Emit "[AVATAR_PIPELINE] DONE {json}" (one line, parsed by the orchestrator).</summary>
        internal static void LogDone(JsonObj payload)
        {
            Debug.Log($"{DONE} {(payload ?? new JsonObj()).ToJson()}");
        }

        // Include failures preceding RunFromArgs in the raw batch sentinel.
        // The runner recomputes the totals after shutdown, including the log tail.
        static void AddBatchDiagnostics(JsonObj done)
        {
            if (!Application.isBatchMode) return;
            var argv = Environment.GetCommandLineArgs();
            int index = Array.FindIndex(argv, a => string.Equals(a, "-logFile", StringComparison.OrdinalIgnoreCase));
            if (index < 0 || index + 1 >= argv.Length || argv[index + 1] == "-") return;
            try
            {
                int imports = 0, compiles = 0;
                var compiler = new System.Text.RegularExpressions.Regex(@"(?i)\berror CS\d+\b|^\s*Shader error in ");
                using (var file = new FileStream(argv[index + 1], FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                using (var reader = new StreamReader(file))
                {
                    string line;
                    while ((line = reader.ReadLine()) != null)
                    {
                        if (line.Contains("Asset import failed")) imports++;
                        else if (compiler.IsMatch(line)) compiles++;
                    }
                }
                done.Set("import_failures", imports);
                done.Set("compile_errors", compiles);
                string summary = imports + (imports == 1 ? " import failure, " : " import failures, ")
                    + compiles + (compiles == 1 ? " compile error" : " compile errors");
                done.SetRaw("warnings", imports + compiles == 0 ? "[]" : "[" + JsonWriter.Str(summary) + "]");
            }
            catch (Exception ex)
            {
                done.SetRaw("warnings", "[" + JsonWriter.Str("Cannot read batch log: " + ex.Message) + "]");
            }
        }

        internal static void LogError(Exception e)
        {
            LogError(e.Message);
            Debug.LogError(e.StackTrace);
        }

        internal static void LogError(string message)
        {
            string line = message.Replace("\r", " ").Replace("\n", " ").Trim();
            Debug.LogError(ERROR + " " + line + " See docs/when-it-fails.md#unity-wiring");
        }
    }
}
