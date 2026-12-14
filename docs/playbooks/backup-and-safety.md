# Backup and safety

Snapshots can recover broken bone bindings, corrupted toggles and partially deleted projects.
Keep a restorable copy before changing a project and keep purchased files local.

## Local-only git for every Unity project

**Make every avatar project a git repo with no remote.**
Purchased assets must never be pushed anywhere. Ignore `Library/`, `Temp/`, `obj/`, `Logs/` and
`UserSettings/`, and set `core.longpaths=true` and `core.autocrlf=false`. The snapshot tooling in
`tools/backup/` refuses to commit when a remote exists; after committing by hand, confirm
`git remote` prints nothing.

**Commit before every risky operation.**
FBX overwrites, editor tooling passes, material rollouts, Poiyomi upgrades and any script that
touches many projects. A named commit (`pre-<operation>`) turns a disaster into one command.

**Snapshot daily, committing only projects that changed.**
A daily run that skips unchanged projects keeps history useful without empty commits. For a
second copy, keep dated Git bundles on another local drive so earlier snapshots remain available.

**Budget disk for binary history.**
For an illustrative budget, 50 clones with 1 GB of history each would use 50 GB just for
Git data. Measure actual history size before cloning or archiving a group of projects.

**Use git as first-line recovery, with Unity closed.**
Prefer a restore over manual surgery whenever the damage postdates the last commit. Let Unity
re-import when you reopen.

```powershell
git restore .                                   # undo everything since the last commit
# Review and remove only temporary files you can attribute to this run.
git reset --hard <hash>                         # roll the project back to a snapshot
git checkout <hash> -- "Assets/Models/MyAvatar.fbx"   # get one overwritten file back
```

**Roll back a bad batch across many projects with git, then re-run the fixed script.**
Find each project's last commit before the batch (for example
`git log --invert-grep --grep='^<batch subject>'`), restore the damaged files from it, and run the
corrected, idempotent script again.

**Force-add package defaults you changed inside a gitignored `Packages/` folder.**
Edits to files inside a VPM package are untracked when `Packages/` is ignored and are lost on a
package upgrade. Force-add them and re-apply after upgrades.

**Keep regenerable build output out of git.**
NDMF's generated-assets folder and clone-system caches are rebuilt on every build and only bloat
history.

## Blender files

**Save dated checkpoints per phase, and back up before every mutation script.**
Mutation scripts should save a dated backup before they start. One checkpoint per phase means a bad
step costs that step, not the outfit.

**Never write a `.blend` headless while it is open in the GUI.**
The user's in-memory copy goes stale: disk has the fix, memory has the old state. They must
File > Revert without saving first, because saving writes the stale copy back over the fix. Check
`bpy.data.is_dirty` and coordinate before touching an open file.

**Rescue `.blend1` and `.blend2` before saving again.**
Blender's rolling backups rotate on save. If one of them is the only good copy, copy it to a real
filename first.

**Keep pristine copies outside Unity's `Assets/` folder.**
Backups inside `Assets/` get imported as duplicates.

**Restore textures from git before re-running a non-idempotent bake.**
Gain or tint passes applied twice compound.

## Unity projects

**Never delete a Unity project that is open.**
The editor holds `Temp/UnityLockfile` and some DLLs. A recursive delete removes `Assets/` before it
hits the locked file and leaves a half-wiped project. Probe first by renaming the lockfile onto
itself and by checking running `Unity.exe` command lines for the project path
([unity-project-setup.md](unity-project-setup.md#batchmode-rules)); if either says open, refuse
and ask the user to close Unity.

**Never run batchmode against a project that is open in the editor.**
See [unity-project-setup.md](unity-project-setup.md#batchmode-rules).

**Back up the scene or commit before scene surgery.**
Deleting duplicate outfits, bones or toggles is easy to get wrong and hard to reconstruct.

**Back up the Creator Companion's `settings.json` before rewriting it.**
It holds the only copy of your package listing subscriptions.

**After an editor or bridge wedge, check `git status` before trusting what is in memory.**
Disk state is usually intact; reload the scene from disk if the project is clean.

## Capture before deleting

**Dump full component data before removing toggles, meshes or PhysBones.**
A names-only capture proved impossible to restore. Serialize every field (actions, host paths,
materials, transforms) with `EditorJsonUtility.ToJson` plus the root and path, and write a short
restore note beside it.

**Snapshot PhysBones before any PhysBone write.**
See [physbones.md](physbones.md#carry-tuning-across-projects).

**Version config files and migrate them with a backup.**
A config file seeded once from defaults never receives later fixes, such as a clamp on a
collapsing fit value. `~/.avatar-pipeline/config.json` is seeded from code defaults and upgraded by
versioned migrations; a migration should back the file up first and merge newer defaults without
replacing your edits.

## Scripts that touch many projects

**Work on closed projects and preview changes before applying them.**
Check for an open editor and uncommitted changes immediately before each run. Keep a list
of paths created or changed by the driver and stage only the reviewed paths. Leave concurrent
edits for the user to review.

**Tag each project before a multi-project pass.**
Keep a loadable copy of the previous scene. When a script runs for one project, merge its
new result into the existing report so entries for other projects remain available.

**Audit, review, apply and verify one closed project at a time.**
Use read-only checks to identify which projects need changes. After user review, run the
idempotent change and verify each root by reopening the saved scene
([qa-and-verification.md](qa-and-verification.md)).

**Re-measure before repeating changes on many projects.**
Check the current values for each project, especially hand-tuned colliders and parameters.

**Scope temporary edits to the paths the driver owns.**
Record `HEAD` and the starting status. Record which files the driver creates or modifies.
Before cleanup, compare the changed paths and file contents against that record. If another
path changed, or a file changed again since the driver last wrote it, stop for review.
Otherwise remove only the temporary files and their generated `.meta` files from this run,
and restore only the tracked paths it changed. Recheck `HEAD` and status. After interruption,
use the same recorded paths for recovery.

**Optionally record the process version for each project.**
A local record of the process version, step versions and outcomes helps identify which roots
used a later fit or build step. Verify a new step on one root before running it across colorways.

**Never duplicate scripted objects you only meant to copy.**
A shared serialized reference can rewrite the template action across multiple projects.
Record and restore the affected paths if that happens
([vrcfury-scripting.md](vrcfury-scripting.md#serializereference-traps)).

**Review `.meta` diffs after installing shared editor scripts.**
A filename-pattern asset postprocessor re-imported a Poiyomi texture wrongly in every project it
was copied into.

## Nothing purchased in shared repos

**Never commit vendor meshes, textures, `.unitypackage` files, vendor readmes or renders of
purchased assets to a shared repo.**
This repo's `.gitignore` blocks the common formats; don't force-add around it. Share profiles,
recipes, settings and scripts with placeholders instead. See [licensing.md](licensing.md).
