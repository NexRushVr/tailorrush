# Changelog

## 0.4.1

- In 0.4.0, running `export_fbx.py` or `compare_fbx_meshes.py` without the documented `--factory-startup` flag could remove installed add-on libraries. Fixed in 0.4.1. Disable and re-enable the affected add-on or reinstall it to restore its libraries.

- Fit a placed top and trousers together, keep hardware rigid and optionally adjust cloth weights or flexible bands. Check sitting, squatting and layer crossings before export.
- Keep factory-mode verification and test runs in separate Blender settings and extension folders.
- Check the face and extra collision meshes. Flag uncertain open edges and small deep pockets for picture review. Show progress on large garments.
- Keep previous checkpoints safe. Verify staged FBXs before saving to the chosen name. Block stale reuse after launch failures, changed inputs or profile changes.
- Protect the Unity base during wiring and carry selected material packages from both purchases into the project copy.
- Hide private paths in diagnostic prompts, report probe and layer measurements, and offer CPU rendering for headless systems.
- Measure clipping against the evaluated body, including boots and linings. Automatic fit still rejects hard garments with serious clipping and points to the staged route.
- Check automatic and staged FBX exports by re-importing them. Verify materials, bone hierarchy and effective skin weights, and block automatic reuse after a failed fit.
- Run Blender-only profiles through the fit without Unity. Reject ambiguous multi-rig imports and apply mesh-only alignment once per hierarchy.
- Add a troubleshooting guide, two-package walkthrough, portable AI prompts and a fix-fit skill. Save a local diagnosis prompt with private paths removed using `help-prompt`.
- Audit garments from separate packages or without a vendor body, and probe humanoid rigs with different bone naming conventions.
- Report lost shape keys, displacement, pose twist and crossing triangles. Flag layer clearance regressions and let headless fits skip previews.

Known issues in 0.4.1, found in a full Unity run and planned for 0.4.2:

- Unity wiring can assign a similarly named material from another outfit in the project. Check each garment's material slots before you upload.
- Outfits that ship only loose textures come in as plain grey. Set up their materials by hand.
- Use a short `--projects-root`, such as `D:\VRC`. In a very long folder path, Unity can fail to import some shader files while TailorRush still reports `ok = True`.

## 0.4.0

First public release, 2026-12-13.

- Fit purchased outfits with automatic and staged graft workflows in Blender.
- Wire fitted outfits, materials and menu toggles in a Unity project copy. Replay base PhysBone snapshots and use the PhysBones playbook for new chains.
- Review fit previews, local build checks and optional lighting sheets.
- Follow the setup, careful-mode and PowerShell walkthroughs to prepare an avatar for
  manual publishing in the VRChat SDK Builder.

History before the public release is not included.
