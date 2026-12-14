# Use TailorRush with any tool

Run commands from this repository. In a skill, `${CLAUDE_PLUGIN_ROOT}` means this repository folder. Substitute its path if your tool does not expand that variable. Skills are plain Markdown instructions. [Copy-and-paste prompts](docs/prompts.md) and [Troubleshooting](docs/when-it-fails.md)

## Ground rules

- Confirm the user owns or may use the assets. Keep purchased assets and previews local unless their terms permit sharing and the user agrees. Share scrubbed reports when possible.
- Use exact object and bone names from the profile and Outliner. Keep the original base blend, vendor archive and original Unity project intact. Work in named copies and save a new checkpoint per change.
- Preserve the body, rig, existing shape keys, vendor chains, intended layer order and toggle defaults while fitting. Use the free Poiyomi Toon shader for the documented material workflow.
- Check the rest pictures, fitted layers and achieved poses before export. Wait for the user's choice and approval before editing weights, bone mappings, silhouette, key defaults or coverage. Ask when a reference, permission or choice of root is unclear. Wait for a separate approval before wiring a project in careful mode.
- Check the local SDK build and exact avatar root. The user reviews and any private publish happens manually in SDK Builder.
- Keep repo text name-neutral. Keep purchased files, personal paths and real avatar IDs outside Git. See [repository checks](CLAUDE.md) when changing TailorRush itself.

## Stages and skills

| Task | Command or check | Instructions |
|---|---|---|
| Set up a base | `python -B tools/run.py profiles validate` and `python -B tools/run.py doctor` | [setup](skills/setup/SKILL.md) |
| Create a Unity project from an owned avatar package | Inspect the package before importing | [import-avatar](skills/import-avatar/SKILL.md) |
| Prep and fit an outfit | `python -B tools/run.py prep "<archive>" --name ExampleOutfit`, then `probe_bone_alignment.py` | [add-outfit](skills/add-outfit/SKILL.md) |
| Try a simple automatic fit | `python -B tools/run.py run_blender ExampleOutfit "<fbx_path printed by prep>"` | [automatic fit](docs/when-it-fails.md#automatic-fit) |
| Fit in careful mode | Start with either the checkpoint or the graft, then run the baseline, clearance, layer and pose tools on successive copies | [add-outfit](skills/add-outfit/SKILL.md) and [step-by-step commands](tools/blender/fit/README.md) |
| Investigate a failure or bad fit | `python -B tools/run.py help-prompt ExampleOutfit`, then the smallest matching audit | [fix-fit](skills/fix-fit/SKILL.md) |
| Verify and wire | Run `export_fbx.py`, require `verified: true`, then `python -B tools/run.py unity_runner ExampleOutfit "<verified.fbx>" --mode clone --avatar-root "<root>"` | [add-outfit](skills/add-outfit/SKILL.md) |
| Edit materials or colourways | Inspect the exact renderer and shader first | [unlock-mats](skills/unlock-mats/SKILL.md) and [material-variants](skills/material-variants/SKILL.md) |
| Review a private test | Check the precise root, outfit toggles, movement and local SDK build | [upload](skills/upload/SKILL.md) |

## Find the evidence

- Prep prints the picked FBX and extracted path. The library contains the vendor files and prep metadata. `AVATAR_PIPELINE_LIBRARY` sets the library location.
- Blender prints `[AVATAR_PIPELINE] ERROR`, `REPORT` and `DONE` lines. Save the terminal log. Staged tools can write named JSON reports with `--report`. Probes use `--out`. Graft writes a `.blend.graft.json` beside the new checkpoint.
- Automatic output blends and FBXs follow the active profile's output path. Previews are beside the FBX under `previews/`. Rejected fits can leave a diagnostic blend, and `*.fbx.fit-run.json` records whether the latest automatic export is verified.
- `help-prompt` writes under `~/.avatar-pipeline/help-prompts/` or the active `AVATAR_PIPELINE_HOME`. Local summaries are stored under `fit-diagnostics/` in the same home.
- Unity writes args and logs under `Library/AvatarPipeline/` in the selected project and the outfit manifest under `Assets/AvatarPipeline/Manifests/`. Read these and the local build output before handing off. [Unity file locations](tools/unity/README.md#files-the-scripts-write)
