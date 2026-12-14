---
name: fix-fit
description: Diagnose a TailorRush fit that looks wrong, hangs loose, clips in rest or motion, or stopped with a tool error. Use audits to choose one reversible correction and show before and after.
---

Read [AGENTS.md](../../AGENTS.md) and the matching stage in [When TailorRush fails](../../docs/when-it-fails.md). In commands, `${CLAUDE_PLUGIN_ROOT}` is the repository folder. The user can also paste a [diagnosis prompt](../../docs/prompts.md#explain-this-error) into another tool.

1. Identify the last good checkpoint and the failed or visually incorrect trial. Capture the exact error, the intended rest keys and toggle states, and a same-angle picture if sharing is allowed. Use `python "${CLAUDE_PLUGIN_ROOT}/tools/run.py" help-prompt ExampleOutfit` for a local summary, or point it at a saved `--log` and `--report`.
2. Classify the problem by a measurement. Use the alignment probe for placement, `audit_fit.py` or the vendor baseline for silhouette, `audit_rest_clipping.py` for body crossings, `audit_layers.py` for paired layers, `pose_clip_audit.py` for motion, and `export_fbx.py --verify-existing` for an export failure. Verify achieved poses and inspect rest and clothed views. Read the [fit tool commands](../../tools/blender/fit/README.md) for exact arguments.
3. Pick the matching guide entry and make one local change on a fresh checkpoint. Leave the base and vendor files intact. Keep hardware rigid and retain weights and keys unless the user approves a specific change. Pause if the mapping, coverage, target ease, asset permission or motion tradeoff needs the user's judgment.
4. Repeat the same measurement in the same pose and layer state. Show the before and after views and relevant counts or distances. Mention the first regression and keep the earlier checkpoint if it looks or moves better.
5. For export, require the re-import verdict. Ask before advancing a careful fit to Unity. Keep all work local and leave publishing to the user.
