# Prompts for any AI tool

Paste a prompt into the tool of your choice. With a local coding tool, point it at this repository. With a chat tool, provide the linked instructions and only the logs, measurements or pictures you have permission to share. [Agent instructions](../AGENTS.md) and [Troubleshooting](when-it-fails.md)

## Check my setup

> Check my TailorRush setup using AGENTS.md and skills/setup/SKILL.md. I will provide my doctor output, Blender and Unity versions, the exact object names in the base blend, and the profile fields with paths shortened. Identify the first failure and run or give the one command that confirms it. Use a Blender-only profile if I only need to fit. Keep my installed editors and base files intact. Ask before editing a profile or installing or upgrading anything.

## Fit one outfit in careful mode

> Fit my licensed outfit in TailorRush careful mode. I will provide local paths or approved reports for the vendor FBX and base blend, plus the intended fit and toggle states. Prep and probe, then save a graft checkpoint and show rest views before changing shape or weights. Compare rest clipping, signed layer results if relevant, achieved poses, key names and export verification. Keep originals and the base rig, body and defaults intact. Ask me to choose the fit and approve changes to weights, export and Unity preparation. Handle everything locally and leave publishing to me.

## Two separately bought pieces

> Fit these two outfits together using the two-package walkthrough in docs/when-it-fails.md. I will supply the original FBX for each package, the base blend names and approved pictures. Prep and probe each piece, propose any bone aliases, graft each onto the same checkpoint in order, audit the fit individually and check the overlap and poses together. Keep keys, original weights and accessory sizes while fitting. Ask if a mapped bone, visible layer or target silhouette is unclear. Show the paired results, then ask before verified combined export and Unity preparation.

## It is too loose or too tight

> Diagnose my fit using skills/fix-fit/SKILL.md. I will provide the placed blend or approved views, the original vendor reference, and rest and gap reports. Measure the flexible region, choose a regional gap target, and make one cloth-only trial on a fresh checkpoint. Compare silhouette, clearance, hardware positions and keys before and after. Keep the base, weights, pattern and hardware size intact. Ask before choosing final ease, applying proxy motion without a reliable vertex match, or exporting.

## It clips when I sit

> Diagnose my seated clipping using skills/fix-fit/SKILL.md and the weights and poses section of docs/when-it-fails.md. I will provide the neutral and seated images, achieved angles, audit JSON and the layer state. Check that the pose actually sits, then compare depth, body/cloth triangle crossings and strain in rest and common bends. Keep the base skeleton and hardware intact. Ask before changing weights, pose clearance or layer defaults. Stop if the correction harms the rest fit or another common pose.

## Is this safe to use?

> Review my TailorRush candidate for local use. I will provide the verified export report, authorized fit and pose views, the Unity manifest and build log, and the asset permissions I have. Check the garment-only FBX, bone and weight parity, actual avatar root, material bindings and toggle behavior. Call out what still needs my judgment before I use the build. Keep my source files, Unity scene, avatar record and defaults intact. Ask me when any evidence, permission or root identity is uncertain. Leave any publish to me in SDK Builder.

## Explain this error

> Explain this TailorRush error in plain language. I will paste the output file from python tools/run.py help-prompt and can supply the indicated report or a local screenshot. Use the linked guide section to tell me what failed, one way to verify it, and one reversible next action. Keep all original files and choices intact. Ask for the smallest missing log or report before guessing, and ask before changing a rig, weight, key, default or project.
