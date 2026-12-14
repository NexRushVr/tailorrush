// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;

namespace AvatarPipeline.UI
{
    /// <summary>
    /// Best-effort auto-wire for high-heel foot-angle blendshapes.
    ///
    /// Background: VRChat has no standard blendshape convention for "foot
    /// angled into a heel". The dominant
    /// JP-base pattern is a creator-supplied blendshape (e.g. `kisekae_Foot`,
    /// `Foot Hill`, `heel`, `tiptoe`, JP `ヒール` / `フィート`) that the
    /// outfit author asks the buyer to set to 100. Naming is NOT consistent
    /// across bases; some have no such blendshape at all.
    ///
    /// This tool:
    ///   1. Finds the avatar's body mesh and scans its blendshapes for names
    ///      matching the known heel/foot patterns.
    ///   2. Finds renderers in the avatar that look like heels (boots, shoes,
    ///      heels) by GameObject name.
    ///   3. Shows a preview dialog spelling out what was found, what will be
    ///      attempted, and the specific reasons it could fail.
    ///   4. On user confirm, sets the matching blendshape's weight to 100 on
    ///      the body's SkinnedMeshRenderer.
    ///
    /// INTERACTIVE ONLY: the preview, the pick-among-matches step and the
    /// confirmation are modal dialogs, so never call the menu item through
    /// Unity MCP or batch mode. Analyze() is dialog-free and scriptable.
    ///
    /// Deliberate limitations:
    ///   - Sets a resting blendshape value. For an outfit toggle, wire a separate VRCFury
    ///     Blendshape Action using the outfit skill or the VRCFury playbook.
    ///   - Doesn't auto-detect ambiguous matches: if 2+ blendshapes match,
    ///     the dialog asks the user to pick (or cancel) rather than guess.
    ///   - Doesn't validate heel-renderer detection — if no renderers match
    ///     the heel patterns the tool still offers to apply (the blendshape
    ///     is what matters; the renderer scan is informational).
    /// </summary>
    public static class HeelAutoWire
    {
        const string SENTINEL = "[AVATAR_PIPELINE]";

        // Known heel/foot-angle blendshape names across bases. Whole-word-ish
        // matches so "Bodysuit" doesn't trip "tiptoe" etc.
        static readonly Regex _heelBlendshapePattern = new Regex(
            @"(?i)(kisekae_foot|foot[\s_-]*hill|^heel$|tiptoe|ヒール|フィート|highheel|high[\s_-]*heel)");

        // Renderer-name pattern for heel detection (informational only).
        static readonly Regex _heelRendererPattern = new Regex(
            @"(?i)(?<![A-Za-z])(heel|heels|boot|boots|shoe|shoes|pump|stiletto)(?![A-Za-z])");

        // ---------------------------------------------------------------

        [MenuItem("Tools/Avatar Pipeline/Cleanup/Set Heel Foot Pose (Interactive)")]
        public static void RunFromMenu()
        {
            var scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            var avatar = AvatarRoots.Resolve(scene, null, allowSelection: true, out var error);
            if (avatar == null)
            {
                Debug.LogWarning($"{SENTINEL} HeelAutoWire: {error}");
                EditorUtility.DisplayDialog(
                    "Heel auto-wire",
                    "Couldn't pick the avatar in the active scene.\n\n" + error,
                    "OK");
                return;
            }

            var analysis = Analyze(avatar);
            ShowPreviewAndMaybeApply(avatar, analysis);
        }

        // ---------------------------------------------------------------
        // Analysis
        // ---------------------------------------------------------------

        public class Analysis
        {
            public SkinnedMeshRenderer bodyMesh;
            public List<HeelBlendshape> matchedBlendshapes = new List<HeelBlendshape>();
            public int totalBlendshapesScanned;
            public List<string> heelRendererNames = new List<string>();
        }

        public class HeelBlendshape
        {
            public int index;
            public string name;
            public float currentWeight;
        }

        public static Analysis Analyze(GameObject avatarRoot)
        {
            var a = new Analysis();
            // Body mesh: pick the SkinnedMeshRenderer with the most blendshapes
            // — that's almost always the avatar body (or the face on split bases).
            var smrs = avatarRoot.GetComponentsInChildren<SkinnedMeshRenderer>(includeInactive: true);
            SkinnedMeshRenderer best = null;
            int bestCount = -1;
            foreach (var smr in smrs)
            {
                if (smr == null || smr.sharedMesh == null) continue;
                int n = smr.sharedMesh.blendShapeCount;
                if (n > bestCount) { bestCount = n; best = smr; }
            }
            a.bodyMesh = best;
            if (best == null || best.sharedMesh == null) return a;

            a.totalBlendshapesScanned = best.sharedMesh.blendShapeCount;
            for (int i = 0; i < a.totalBlendshapesScanned; i++)
            {
                string name = best.sharedMesh.GetBlendShapeName(i);
                if (_heelBlendshapePattern.IsMatch(name))
                {
                    a.matchedBlendshapes.Add(new HeelBlendshape
                    {
                        index = i,
                        name = name,
                        currentWeight = best.GetBlendShapeWeight(i),
                    });
                }
            }

            // Heel renderer detection (informational)
            foreach (var r in smrs)
            {
                if (r == null) continue;
                if (_heelRendererPattern.IsMatch(r.gameObject.name))
                    a.heelRendererNames.Add(r.gameObject.name);
            }
            foreach (var r in avatarRoot.GetComponentsInChildren<MeshRenderer>(includeInactive: true))
            {
                if (r == null) continue;
                if (_heelRendererPattern.IsMatch(r.gameObject.name))
                    a.heelRendererNames.Add(r.gameObject.name);
            }

            return a;
        }

        // ---------------------------------------------------------------
        // Preview + apply
        // ---------------------------------------------------------------

        static void ShowPreviewAndMaybeApply(GameObject avatar, Analysis a)
        {
            var sb = new StringBuilder();
            sb.AppendLine($"Avatar: {avatar.name}");
            sb.AppendLine($"Body mesh: {(a.bodyMesh != null ? a.bodyMesh.name : "(not found)")}");
            sb.AppendLine($"Blendshapes scanned: {a.totalBlendshapesScanned}");
            sb.AppendLine();
            sb.AppendLine($"Heel renderer candidates ({a.heelRendererNames.Count}):");
            if (a.heelRendererNames.Count == 0)
                sb.AppendLine("  (none — pattern didn't match any renderer name)");
            else
                foreach (var n in a.heelRendererNames) sb.AppendLine($"  • {n}");
            sb.AppendLine();
            sb.AppendLine($"Foot/heel blendshape matches ({a.matchedBlendshapes.Count}):");
            if (a.matchedBlendshapes.Count == 0)
            {
                sb.AppendLine("  (none — this base may not have a heel blendshape)");
            }
            else
            {
                foreach (var bs in a.matchedBlendshapes)
                    sb.AppendLine($"  • '{bs.name}'  (currently weight={bs.currentWeight:0})");
            }

            // Decide path
            if (a.bodyMesh == null)
            {
                sb.AppendLine();
                sb.AppendLine("ABORT: no body mesh found.");
                EditorUtility.DisplayDialog("Heel auto-wire — preview", sb.ToString(), "OK");
                return;
            }
            if (a.matchedBlendshapes.Count == 0)
            {
                sb.AppendLine();
                sb.AppendLine("Nothing to do — no matching blendshape.");
                sb.AppendLine();
                sb.AppendLine("Heel handling on this avatar (if any) will need manual setup: " +
                              "a VRCFury Blendshape Action on the heels toggle, plus a floor lift if the feet sink.");
                EditorUtility.DisplayDialog("Heel auto-wire — no match", sb.ToString(), "OK");
                return;
            }

            HeelBlendshape chosen;
            if (a.matchedBlendshapes.Count == 1)
            {
                chosen = a.matchedBlendshapes[0];
            }
            else
            {
                // Ambiguous — let user pick via a sequence of dialogs.
                chosen = PickAmongMatches(a.matchedBlendshapes);
                if (chosen == null) return; // user cancelled
            }

            // Build the explanation + caveats.
            sb.AppendLine();
            sb.AppendLine("WILL ATTEMPT:");
            sb.AppendLine($"  Set body mesh blendshape '{chosen.name}' to weight 100.");
            sb.AppendLine($"  ({chosen.currentWeight:0} → 100)");
            sb.AppendLine();
            sb.AppendLine("WHY THIS COULD FAIL:");
            sb.AppendLine("  • Wrong blendshape — name patterns are heuristic. The picked");
            sb.AppendLine("    shape might point the foot the wrong way, deform the leg,");
            sb.AppendLine("    or have nothing to do with heels on this base.");
            sb.AppendLine("  • Permanent change — this directly sets the body mesh's");
            sb.AppendLine("    blendshape weight. It's NOT toggle-bound to the heels");
            sb.AppendLine("    piece-toggle. Disabling the heels in-game won't reset");
            sb.AppendLine("    the foot. Revert by setting the weight back to 0 in the");
            sb.AppendLine("    Body inspector (or undo immediately after applying).");
            sb.AppendLine("  • For toggle-bound behavior: manually add a VRCFury");
            sb.AppendLine("    Blendshape Action to the heels piece-toggle (drives this");
            sb.AppendLine("    blendshape to 100 when on, 0 when off). Out of scope for");
            sb.AppendLine("    this tool.");
            sb.AppendLine("  • Blendshape index drift — the named lookup uses the current");
            sb.AppendLine("    body mesh's blendshape order. If you swap to a different");
            sb.AppendLine("    body mesh later, this writes to a different shape.");

            bool ok = EditorUtility.DisplayDialog(
                "Heel auto-wire — preview",
                sb.ToString(),
                "Apply",
                "Cancel");
            if (!ok)
            {
                Debug.Log($"{SENTINEL} HeelAutoWire: cancelled");
                return;
            }

            ApplyDirectBlendshape(a.bodyMesh, chosen);
        }

        static HeelBlendshape PickAmongMatches(List<HeelBlendshape> matches)
        {
            for (int i = 0; i < matches.Count; i++)
            {
                var bs = matches[i];
                bool yes = EditorUtility.DisplayDialog(
                    $"Heel auto-wire — pick blendshape ({i + 1}/{matches.Count})",
                    $"Multiple matches found. Use this one?\n\n" +
                    $"  '{bs.name}'  (currently weight={bs.currentWeight:0})\n\n" +
                    $"Yes = pick this one. No = try the next match. Cancel = abort.",
                    "Yes",
                    i == matches.Count - 1 ? "Cancel" : "Next");
                if (yes) return bs;
            }
            return null;
        }

        static void ApplyDirectBlendshape(SkinnedMeshRenderer body, HeelBlendshape chosen)
        {
            Undo.RecordObject(body, "Heel auto-wire");
            body.SetBlendShapeWeight(chosen.index, 100f);
            EditorUtility.SetDirty(body);
            Debug.Log(
                $"{SENTINEL} HeelAutoWire: set '{chosen.name}' (idx {chosen.index}) " +
                $"to 100 on '{body.name}'.  Undo to revert.");
        }
    }
}
