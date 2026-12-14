// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline
{
    public static class OutfitWirer
    {
        public static void RenameAvatar(GameObject avatar, string newName)
        {
            avatar.name = newName;
            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} renamed avatar GO -> {newName}");
        }

        /// <summary>
        /// Instantiate the outfit FBX prefab (<paramref name="fbxAssetPath"/>)
        /// under the avatar, snap its transform to identity, rebind its skinned
        /// meshes to the avatar skeleton and strip the FBX's own armature copy.
        /// Returns the instantiated GameObject.
        ///
        /// graftNewBones: for outfits whose FBX armature carries NEW bones
        /// (skirt/sleeve/tail chains the avatar skeleton doesn't have, e.g. a
        /// vendor rig kept by the checkpoint flow). Without grafting, the rebind
        /// falls back to an ancestor and the strip-armature step destroys those
        /// bones. Grafting moves new-bone subtrees out of the FBX's nested
        /// armature onto the avatar's matching parent bone BEFORE rebind, so
        /// they survive and can carry a VRCPhysBone.
        ///
        /// armatureName / bodyMeshName come from the profile (args armature /
        /// body_mesh); "Armature" / "Body" are only the documented defaults.
        /// </summary>
        public static GameObject AttachOutfit(GameObject avatar, string outfitName, string fbxAssetPath,
                                              bool graftNewBones = false,
                                              string armatureName = "Armature",
                                              string bodyMeshName = "Body")
        {
            var fbxRoot = AssetDatabase.LoadAssetAtPath<GameObject>(fbxAssetPath);
            if (fbxRoot == null)
                throw new Exception($"Outfit FBX not found in AssetDatabase: {fbxAssetPath}");

            // Delete any pre-existing outfit GOs of the same name at the avatar root
            // (re-runs on the same project would otherwise stack copies).
            int killed = 0;
            for (int i = avatar.transform.childCount - 1; i >= 0; i--)
            {
                var child = avatar.transform.GetChild(i);
                if (child.name == outfitName)
                {
                    UnityEngine.Object.DestroyImmediate(child.gameObject);
                    killed++;
                }
            }
            if (killed > 0)
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} removed {killed} pre-existing '{outfitName}' GO(s) before re-attaching");

            var instance = (GameObject)PrefabUtility.InstantiatePrefab(fbxRoot, avatar.transform);
            instance.name = outfitName;
            instance.transform.localPosition = Vector3.zero;
            instance.transform.localRotation = Quaternion.identity;
            instance.transform.localScale = Vector3.one;

            // === DIAGNOSTIC: render summary of the imported prefab ===
            int smrCount = instance.GetComponentsInChildren<SkinnedMeshRenderer>(true).Length;
            int mrCount = instance.GetComponentsInChildren<MeshRenderer>(true).Length;
            int mfCount = instance.GetComponentsInChildren<MeshFilter>(true).Length;
            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} imported prefab: SMR={smrCount}, MR={mrCount}, MF={mfCount}");
            // Per-SMR summary: bones-array length, rootBone name, mesh+bind-pose counts
            foreach (var smr in instance.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                var mesh = smr.sharedMesh;
                int verts = mesh != null ? mesh.vertexCount : -1;
                int bp = mesh != null ? mesh.bindposes.Length : -1;
                int bw = mesh != null ? mesh.boneWeights.Length : -1;
                Debug.Log(
                    $"{OutfitPipeline.SENTINEL_PREFIX}   SMR '{smr.gameObject.name}': " +
                    $"bones[]={smr.bones.Length} rootBone={(smr.rootBone != null ? smr.rootBone.name : "<null>")} " +
                    $"verts={verts} bindposes={bp} boneWeights={bw}");
            }

            // Graft must run BEFORE the rebind builds its bone lookup so the
            // moved bones are found by name like any other avatar bone.
            if (graftNewBones)
            {
                // Unity forbids reparenting a child OUT of a prefab instance —
                // unpack first. Costs the FBX-prefab link, which is fine here
                // (re-running the pipeline replaces the whole outfit instance).
                if (PrefabUtility.IsPartOfPrefabInstance(instance))
                    PrefabUtility.UnpackPrefabInstance(
                        instance, PrefabUnpackMode.OutermostRoot, InteractionMode.AutomatedAction);
                int grafted = GraftNewBones(avatar, instance, armatureName);
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} grafted {grafted} new bone subtree(s) onto avatar skeleton");
            }

            // ORDER MATTERS: re-bind FIRST, then strip the nested armature.
            // If we strip first, smr.bones[i] becomes a dangling reference to a
            // destroyed GameObject and we can't read its name to look up the
            // matching bone on the avatar's armature.
            RebindSkinnedMeshes(avatar, instance);

            // Now that bones point at the avatar's armature, the imported FBX's
            // own armature copy is unused dead weight — remove it.
            var nestedArmature = instance.transform.Find(armatureName);
            if (nestedArmature != null)
            {
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} stripping nested '{armatureName}' from imported outfit");
                UnityEngine.Object.DestroyImmediate(nestedArmature.gameObject);
            }

            // Defensive: strip any nested body mesh from the imported prefab.
            // Blender exports can include the avatar body as a fitting
            // reference; the duplicate would render alongside the real body
            // and (per VRCFury build-time bone resolution) end up wearing the
            // outfit instead of the real avatar.
            var nestedBody = string.IsNullOrEmpty(bodyMeshName) ? null : instance.transform.Find(bodyMeshName);
            if (nestedBody != null)
            {
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} stripping duplicate '{bodyMeshName}' mesh from imported outfit");
                UnityEngine.Object.DestroyImmediate(nestedBody.gameObject);
            }

            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} attached outfit '{outfitName}' under avatar");
            return instance;
        }

        /// <summary>
        /// Move bone subtrees that exist in the imported FBX's nested armature
        /// but NOT on the avatar onto the avatar's matching parent bone,
        /// preserving world transforms. Returns the number of subtrees moved.
        /// </summary>
        static int GraftNewBones(GameObject avatar, GameObject outfit, string armatureName)
        {
            var nested = outfit.transform.Find(armatureName);
            if (nested == null)
            {
                Debug.LogWarning($"{OutfitPipeline.SENTINEL_PREFIX} GraftNewBones: no nested '{armatureName}' in outfit FBX");
                return 0;
            }

            // Avatar bone lookup, excluding the outfit subtree itself.
            var boneByName = new Dictionary<string, Transform>();
            foreach (var t in avatar.GetComponentsInChildren<Transform>(includeInactive: true))
            {
                if (t.IsChildOf(outfit.transform)) continue;
                if (!boneByName.ContainsKey(t.name)) boneByName[t.name] = t;
            }

            // Walk the nested armature top-down. The FIRST node on a path
            // whose name is unknown to the avatar but whose parent IS known
            // is a graft root — move the whole subtree, don't descend.
            var graftRoots = new List<(Transform node, Transform newParent)>();
            var stack = new Stack<Transform>();
            foreach (Transform c in nested) stack.Push(c);
            while (stack.Count > 0)
            {
                var t = stack.Pop();
                if (!boneByName.ContainsKey(t.name) && t.parent != null &&
                    boneByName.TryGetValue(t.parent.name, out var avatarParent))
                {
                    graftRoots.Add((t, avatarParent));
                    continue;
                }
                foreach (Transform c in t) stack.Push(c);
            }

            foreach (var (node, newParent) in graftRoots)
            {
                // Instance sits at identity under the avatar, so world
                // positions already line up with the Blender-authored pose.
                node.SetParent(newParent, worldPositionStays: true);
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX}   grafted '{node.name}' under '{newParent.name}'");
            }
            return graftRoots.Count;
        }

        static void RebindSkinnedMeshes(GameObject avatar, GameObject outfit)
        {
            // Build the bone-name lookup from the WHOLE avatar, but excluding
            // the just-attached outfit subtree (otherwise we'd self-rebind to
            // the FBX-internal armature we're about to destroy).
            //
            // Why not just under the avatar's armature? Vendor outfits often
            // weight to physics bones (chest, coat or dress chains) that the
            // user has set up on the avatar but parented OUTSIDE the main
            // armature subtree (e.g. under the body, under specific bones, or
            // in a PhysBones container). Searching the whole avatar finds them.
            var allTransforms = avatar.GetComponentsInChildren<Transform>(includeInactive: true);
            var boneByName = new Dictionary<string, Transform>();
            foreach (var t in allTransforms)
            {
                // Skip transforms inside the outfit subtree we're rebinding.
                if (t.IsChildOf(outfit.transform)) continue;
                if (!boneByName.ContainsKey(t.name))
                    boneByName[t.name] = t;
            }
            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} bone lookup built from full avatar: {boneByName.Count} unique names");

            foreach (var smr in outfit.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true))
            {
                // Snapshot the original bone NAMES while their Transforms are still
                // valid (i.e., before any DestroyImmediate elsewhere). Going through
                // an intermediate name array means a later strip-armature step
                // doesn't break us — names live on as plain strings.
                var oldBones = smr.bones;
                var oldBoneNames = new string[oldBones.Length];
                for (int i = 0; i < oldBones.Length; i++)
                    oldBoneNames[i] = oldBones[i] != null ? oldBones[i].name : null;

                var newBones = new Transform[oldBones.Length];
                int rebound = 0;
                int fallback = 0;
                int unresolved = 0;
                var fallbackExamples = new List<string>();
                for (int i = 0; i < oldBones.Length; i++)
                {
                    var name = oldBoneNames[i];
                    if (name != null && boneByName.TryGetValue(name, out var t))
                    {
                        newBones[i] = t;
                        rebound++;
                        continue;
                    }
                    // Bone not on avatar (e.g. a vendor physics bone). Walk up the
                    // FBX armature parent chain and use the first ancestor that DOES
                    // exist on the avatar. This loses physics motion for that vertex
                    // influence but keeps it correctly anchored to the body so it
                    // doesn't dangle to bind pose and explode after strip-armature.
                    Transform fb = null;
                    if (oldBones[i] != null)
                    {
                        var p = oldBones[i].parent;
                        while (p != null)
                        {
                            if (boneByName.TryGetValue(p.name, out var pt)) { fb = pt; break; }
                            p = p.parent;
                        }
                    }
                    if (fb != null)
                    {
                        newBones[i] = fb;
                        fallback++;
                        if (fallbackExamples.Count < 6)
                            fallbackExamples.Add($"{name}->{fb.name}");
                    }
                    else
                    {
                        // Last resort: leave the original (will dangle, but
                        // at least we logged it for visibility).
                        newBones[i] = oldBones[i];
                        unresolved++;
                    }
                }

                // Persist via SerializedObject so prefab-instance overrides stick.
                // smr.bones = newBones alone does NOT register a prefab override —
                // on the next domain reload (or right after we destroy the nested
                // armature) the array reverts/dangles and the mesh ends up in
                // T-pose. Same trap as materials and blueprintId.
                var so = new SerializedObject(smr);
                var bonesProp = so.FindProperty("m_Bones");
                bonesProp.arraySize = newBones.Length;
                for (int i = 0; i < newBones.Length; i++)
                    bonesProp.GetArrayElementAtIndex(i).objectReferenceValue = newBones[i];

                // Re-bind the rootBone (often "Hips") via the same path.
                Transform newRoot = smr.rootBone;
                if (smr.rootBone != null && boneByName.TryGetValue(smr.rootBone.name, out var rootMatch))
                    newRoot = rootMatch;
                so.FindProperty("m_RootBone").objectReferenceValue = newRoot;

                so.ApplyModifiedPropertiesWithoutUndo();
                PrefabUtility.RecordPrefabInstancePropertyModifications(smr);
                EditorUtility.SetDirty(smr);

                // Verify the write actually took on the prefab instance — read
                // back via SMR API after save, compare to expectation.
                var verifyBones = smr.bones;
                int verified = 0;
                for (int i = 0; i < newBones.Length; i++)
                {
                    if (i < verifyBones.Length && verifyBones[i] == newBones[i] && newBones[i] != null)
                        verified++;
                }

                Debug.Log(
                    $"{OutfitPipeline.SENTINEL_PREFIX} rebound {rebound}/{oldBones.Length} on " +
                    $"{smr.name} (fallback-to-ancestor {fallback}, unresolved {unresolved}, " +
                    $"verified-after-write {verified}, " +
                    $"rootBone={(newRoot != null ? newRoot.name : "<null>")})");
                if (fallbackExamples.Count > 0)
                    Debug.Log(
                        $"{OutfitPipeline.SENTINEL_PREFIX}   {smr.name} fallbacks: " +
                        string.Join(", ", fallbackExamples));
                if (unresolved > 0)
                    Debug.LogWarning(
                        $"{OutfitPipeline.SENTINEL_PREFIX}   {smr.name}: {unresolved} bones could " +
                        $"not be resolved to any avatar transform — those vertices may dangle.");
            }
        }

        /// <summary>
        /// Add VRCFury Toggles for the outfit: a parent toggle for the whole
        /// outfit plus one per piece at "&lt;outfit&gt;/&lt;piece&gt;".
        ///
        /// Verified shape (com.vrcfury.vrcfury 1.1426.0):
        ///   VF.Model.VRCFury.content : FeatureModel  (SerializeReference)
        ///   VF.Model.Feature.Toggle  : NewFeatureModel
        ///       string name; State state; bool saved; bool defaultOn; ...
        ///   VF.Model.State.actions   : List&lt;Action&gt;  (SerializeReference)
        ///   VF.Model.StateAction.ObjectToggleAction
        ///       GameObject obj; Mode mode = TurnOn|TurnOff|Toggle
        ///
        /// All of these are `internal` types — reflection is required from
        /// outside the VRCFury assembly.
        ///
        /// extraTargets: pieces that live OUTSIDE outfitGo (e.g. rigid pieces
        /// RigidStaticConverter moved under avatar bones) get one extra
        /// ObjectToggleAction each on the SAME parent toggle, plus their own
        /// per-piece toggles (they are MeshRenderer-based, so the
        /// SkinnedMeshRenderer walk below cannot see them). Null or empty keeps
        /// the single-target behavior.
        ///
        /// disableOtherOutfitToggles: also flip defaultOn=false on every other
        /// outfit toggle holder of this avatar. Off by default — an in-place
        /// project holds many outfits and they must keep their defaults.
        /// </summary>
        public static void AddVRCFuryToggle(GameObject avatar, string outfitName, GameObject outfitGo,
                                            IList<GameObject> extraTargets = null,
                                            bool disableOtherOutfitToggles = false)
        {
            var types = ResolveVRCFuryTypes();
            if (types == null) return;

            // Opt-in: disable pre-existing outfit toggles on the avatar (base
            // outfits, earlier runs for other outfits, etc.). For a project
            // cloned for exactly this outfit, the new outfit is what the user
            // wants visible; anything else can be re-enabled from the menu.
            if (disableOtherOutfitToggles)
            {
                int disabled = DisableExistingOutfitToggles(avatar, exceptOutfitName: outfitName, types: types);
                if (disabled > 0)
                    Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} disabled {disabled} pre-existing outfit toggle(s) (set defaultOn=false)");
            }

            // Parent toggle: turns the WHOLE outfit on/off. defaultOn=true so
            // the new outfit is visible on first load. User can toggle off via menu.
            // Extra targets (converted rigid pieces living under avatar bones
            // rather than under outfitGo) are flipped by the SAME toggle via
            // one additional ObjectToggleAction per target.
            var parentTargets = new List<GameObject> { outfitGo };
            if (extraTargets != null)
            {
                foreach (var extra in extraTargets)
                {
                    if (extra != null) parentTargets.Add(extra);
                }
            }
            BuildVRCFuryToggleHolder(
                avatar,
                holderName: $"VRCFury_Toggle_{outfitName}",
                menuName: outfitName,
                targets: parentTargets,
                defaultOn: true,
                types: types);
            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} VRCFury Toggle '{outfitName}' wired (defaultOn=true, parent)");
            if (parentTargets.Count > 1)
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX}   parent toggle also flips {parentTargets.Count - 1} extra target(s) outside the outfit GO");

            // Per-piece toggles: one per SkinnedMeshRenderer GameObject. defaultOn=true
            // so each piece is visible when the parent outfit is on; users can tap
            // a sub-toggle to hide individual pieces (e.g. cardigan off, dress on).
            // Menu path uses outfit-name prefix so VRCFury renders these in a
            // submenu under the parent toggle (slash-delimited names = menu folder).
            var stripPrefixes = PipelineConfig.GetPieceNameStripPrefixes();
            int pieceCount = 0;
            foreach (var smr in outfitGo.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true))
            {
                var pieceName = SanitizePieceName(smr.gameObject.name, stripPrefixes);
                BuildVRCFuryToggleHolder(
                    avatar,
                    holderName: $"VRCFury_Toggle_{outfitName}_{pieceName}",
                    menuName: $"{outfitName}/{pieceName}",
                    targets: new List<GameObject> { smr.gameObject },
                    defaultOn: true,
                    types: types);
                pieceCount++;
            }
            // Extra targets are MeshRenderer-based (converted rigid pieces),
            // so the SkinnedMeshRenderer walk above misses them — give each
            // its own per-piece toggle too.
            if (extraTargets != null)
            {
                foreach (var extra in extraTargets)
                {
                    if (extra == null) continue;
                    var pieceName = SanitizePieceName(extra.name, stripPrefixes);
                    BuildVRCFuryToggleHolder(
                        avatar,
                        holderName: $"VRCFury_Toggle_{outfitName}_{pieceName}",
                        menuName: $"{outfitName}/{pieceName}",
                        targets: new List<GameObject> { extra },
                        defaultOn: true,
                        types: types);
                    pieceCount++;
                }
            }
            Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX} VRCFury per-piece toggles: {pieceCount} created under '{outfitName}/' submenu");
        }

        /// <summary>
        /// Resolved VRCFury reflection types — bundled so callers don't repeat
        /// the type-lookup boilerplate.
        /// </summary>
        class VRCFuryTypes
        {
            public Type VRCFury, Toggle, State, ObjectToggleAction;
        }

        /// <summary>
        /// Walk the avatar's children for VRCFury components whose Toggle
        /// targets a non-current-outfit GameObject, and flip their defaultOn
        /// to false. Used (opt-in) to suppress pre-existing outfits so the
        /// freshly-added outfit is what shows up on first load.
        ///
        /// Skips:
        ///   - The toggle for the current outfit (matched by name prefix)
        ///   - Sub-piece toggles whose menu path is `&lt;outfit&gt;/&lt;piece&gt;`
        ///   - Any VRCFury component whose content isn't a Toggle (e.g.
        ///     ArmatureLink, FullController, etc. — leave those alone so the
        ///     avatar's structural setup is preserved)
        /// </summary>
        static int DisableExistingOutfitToggles(GameObject avatar, string exceptOutfitName, VRCFuryTypes types)
        {
            string ownPrefix = $"VRCFury_Toggle_{exceptOutfitName}";
            int changed = 0;

            var contentField = types.VRCFury.GetField("content",
                BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (contentField == null) return 0;

            // Only touch VRCFury components whose holder GameObject is named
            // like an outfit toggle holder. Avoids accidentally disabling
            // VRCFury setups on avatar bones (ArmatureLink, hair physbones'
            // VRCFury, etc.).
            foreach (var comp in avatar.GetComponentsInChildren(types.VRCFury, includeInactive: true))
            {
                var go = comp.gameObject;
                // Skip our own outfit's parent + sub-piece toggle holders
                if (go.name == ownPrefix || go.name.StartsWith(ownPrefix + "_")) continue;
                // Only consider holders that look like outfit toggles. Conservative.
                if (!go.name.StartsWith("VRCFury_Toggle_")) continue;

                var feature = contentField.GetValue(comp);
                if (feature == null || !types.Toggle.IsInstanceOfType(feature)) continue;

                var defOnField = types.Toggle.GetField("defaultOn",
                    BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                if (defOnField == null) continue;

                bool current = (bool)defOnField.GetValue(feature);
                if (!current) continue; // already off

                defOnField.SetValue(feature, false);
                var markDirty = types.VRCFury.GetMethod("MarkDirty", BindingFlags.Public | BindingFlags.Static);
                markDirty?.Invoke(null, new object[] { comp });
                EditorUtility.SetDirty(comp);
                changed++;
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX}   disabled toggle holder: {go.name}");
            }
            return changed;
        }

        static VRCFuryTypes ResolveVRCFuryTypes()
        {
            var t = new VRCFuryTypes
            {
                VRCFury = VrcReflection.FindType("VF.Model.VRCFury"),
                Toggle = VrcReflection.FindType("VF.Model.Feature.Toggle"),
                State = VrcReflection.FindType("VF.Model.State"),
                ObjectToggleAction = VrcReflection.FindType("VF.Model.StateAction.ObjectToggleAction"),
            };
            if (t.VRCFury == null || t.Toggle == null || t.State == null || t.ObjectToggleAction == null)
            {
                Debug.LogWarning(
                    $"{OutfitPipeline.SENTINEL_PREFIX} VRCFury types not all resolvable " +
                    $"(VRCFury={t.VRCFury}, Toggle={t.Toggle}, State={t.State}, " +
                    $"ObjectToggleAction={t.ObjectToggleAction}) — skipping toggle wiring.");
                return null;
            }
            return t;
        }

        static void BuildVRCFuryToggleHolder(
            GameObject avatar, string holderName, string menuName, IList<GameObject> targets,
            bool defaultOn, VRCFuryTypes types)
        {
            // Replace any existing holders by the same name (anywhere in the avatar
            // tree — old runs may have left them at root or under a folder GO like
            // "<Outfit>_Toggles"). Otherwise re-runs accumulate duplicate toggles.
            var existing = avatar.GetComponentsInChildren<Transform>(includeInactive: true)
                .Where(t => t != avatar.transform && t.gameObject.name == holderName)
                .Select(t => t.gameObject)
                .ToList();
            foreach (var dup in existing)
                UnityEngine.Object.DestroyImmediate(dup);
            if (existing.Count > 0)
                Debug.Log($"{OutfitPipeline.SENTINEL_PREFIX}   replaced {existing.Count} pre-existing holder(s) named '{holderName}'");

            // The holder is a NEW child GameObject (not part of any prefab
            // instance), so its VRCFury content is plain scene data. VRCFury
            // ignores prefab-instance overrides of SerializeReference content at
            // build time, which is why we never edit an existing prefab's toggle.
            var holder = new GameObject(holderName);
            holder.transform.SetParent(avatar.transform, false);
            var component = holder.AddComponent(types.VRCFury);

            // Build State { actions = [one ObjectToggleAction per target] }.
            // Every State, list and action is a fresh instance: actions are
            // [SerializeReference], and reusing or duplicating one object across
            // toggles makes them share it, so editing one silently edits all.
            var state = Activator.CreateInstance(types.State);
            var actionsField = types.State.GetField("actions",
                BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            var modeField = types.ObjectToggleAction.GetField("mode",
                BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (actionsField != null)
            {
                var listType = actionsField.FieldType;
                var list = Activator.CreateInstance(listType);
                var addMethod = listType.GetMethod("Add");
                foreach (var target in targets)
                {
                    if (target == null) continue;
                    // Build ObjectToggleAction { obj = target, mode = TurnOn }.
                    // Mode enum: 0=TurnOn, 1=TurnOff, 2=Toggle. TurnOn pairs with
                    // defaultOn so VRCFury sets correct initial scene state at
                    // build time.
                    var action = Activator.CreateInstance(types.ObjectToggleAction);
                    SetFieldIfExists(action, "obj", target);
                    if (modeField != null)
                        modeField.SetValue(action, Enum.ToObject(modeField.FieldType, 0));
                    addMethod.Invoke(list, new object[] { action });
                }
                actionsField.SetValue(state, list);
            }

            var toggle = Activator.CreateInstance(types.Toggle);
            SetFieldIfExists(toggle, "name", menuName);
            SetFieldIfExists(toggle, "state", state);
            SetFieldIfExists(toggle, "saved", true);
            SetFieldIfExists(toggle, "defaultOn", defaultOn);

            var contentField = types.VRCFury.GetField("content",
                BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (contentField == null)
            {
                Debug.LogError($"{OutfitPipeline.SENTINEL_PREFIX} VRCFury.content field not found");
                return;
            }
            contentField.SetValue(component, toggle);

            var markDirty = types.VRCFury.GetMethod("MarkDirty", BindingFlags.Public | BindingFlags.Static);
            markDirty?.Invoke(null, new object[] { component });
            EditorUtility.SetDirty(component);
        }

        /// <summary>
        /// Strip characters that would break VRCFury menu paths, plus any
        /// configured prefix (config unity.piece_name_strip_prefixes).
        /// </summary>
        static string SanitizePieceName(string raw, IList<string> stripPrefixes)
        {
            // VRCFury treats '/' as a menu-path separator and apostrophes as
            // regular chars but they look bad in menus. Drop both.
            var s = raw.Replace("'", "").Replace("/", "_").Replace("\"", "");
            // Strip configured prefixes (e.g. a vendor name every piece of an
            // outfit starts with) for cleaner menus. Compared after the
            // character cleanup above, so configure them without apostrophes.
            if (stripPrefixes != null)
            {
                foreach (var prefix in stripPrefixes)
                {
                    if (string.IsNullOrEmpty(prefix)) continue;
                    if (s.StartsWith(prefix, StringComparison.Ordinal) && s.Length > prefix.Length)
                    {
                        s = s.Substring(prefix.Length);
                        break;
                    }
                }
            }
            return s.Trim();
        }

        // --- helpers ---

        static void SetFieldIfExists(object obj, string fieldName, object value)
        {
            var f = obj.GetType().GetField(fieldName,
                BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (f != null) f.SetValue(obj, value);
        }
    }
}
