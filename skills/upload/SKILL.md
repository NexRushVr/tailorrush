---
name: upload
description: >-
  Check a prepared VRChat avatar before the user publishes it in the SDK Builder. Use when the user says "check before I publish", "upload" or "publish privately".
---

# Prepare a private upload

Read `${CLAUDE_PLUGIN_ROOT}/docs/playbooks/upload-and-blueprints.md` and the
[pre-upload checklist](../../docs/playbooks/qa-and-verification.md#pre-upload-checklist).

## Run the checks

1. Check that the base, outfit and add-on terms allow the intended upload. If permission is
   unclear, stop at local testing. Confirm the project, scene, avatar root and platform with the user. For a new test avatar,
   use a separate root such as `MyAvatar [Test]`. Its Pipeline Manager needs a blank blueprint ID.
   If a test root inherited an ID, select that root, choose **Detach** in its Pipeline Manager
   and save the scene. For an update, verify that the ID belongs to the intended test avatar.
2. Check for missing scripts, bones, materials and duplicate roots or blueprint IDs. For variant
   projects, compare the scene with the spec using the
   [blueprint check](../../tools/unity/Editor/Variants/README.md#uploads).
3. Verify streaming mipmaps and test outfit motion, toggles and parameters. For a heavy avatar,
   review the SDK's **Build & Test** results and size warnings. Save the scene.
4. Show the selected root, platform, validation results and planned **Private** visibility.
   Review the thumbnail and preserve the existing content tags on updates.

## The user publishes in Unity

The user opens **VRChat SDK > Show Control Panel > Builder**, signs in there, selects the
checked root, chooses **Private** and clicks **Build & Publish**. The user handles the
copyright agreement and checks the result in the SDK. Publish one avatar at a time. If the SDK
reports a rate limit, stop.

After a confirmed publish, save the scene and record the test avatar's assigned blueprint ID
locally, as described in the [ledger and variant guidance](../../docs/playbooks/upload-and-blueprints.md#private-uploads-and-the-ledger).
For a PC and Android pair, [follow the shared-ID workflow](../../docs/playbooks/upload-and-blueprints.md#android-pairs).
