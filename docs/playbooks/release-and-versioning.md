# Release and versioning

Small changes to straps, colliders and textures are easier to review and roll back when
each one is a replayable build step with a version, changelog entry and Git tag. The
names, versions and measurements below are illustrative.

## Build the avatar from a recipe of steps

**Make every change a step that a build replays on a fresh copy of the base root.**
Each step is one editor method tagged with the version that introduced it, plus its data (meshes,
weight tables, presets) in a folder beside it. The build copies the base root, runs every step in
version order and prints the version it reached. If you automate releases in your project,
compare the printed version with the intended release before preparing an upload. Store
each step's inputs with the recipe so earlier builds can be replayed.

**Keep the measured alternatives one constant away.**
A step that tried several options (a firm or a flowy skirt preset, two collider sets, a reduced
and a full texture) keeps them all behind one constant, with the chosen one as the default. Going
back to the other option is a one-line change and a rebuild, not a new job.

**Order steps by what they touch, not only by date.**
A step that rewrites every renderer (trimming unused skinning bones) belongs last in the recipe.
Any later step that swaps a mesh or adds bone references needs that step's proof re-run on the
merged recipe ([performance-basics.md](performance-basics.md#a-main-avatar-is-not-built-for-the-rank)).
When two branches change the same materials or meshes, whichever lands second gets a combined
proof before release.

## One change per version

**Ship each change as its own version.**
Record unrelated fixes as separate versions so you can identify each change in game. One publish
can include several versions, each with its own entry.

**Number versions in release order, not in the order work started.**
Assign the release version when a work branch merges so the version numbers follow what you can test in game.

**Tag every release in the project's local git.**
`v1.6.0` on the commit the build came from. The tag is the way back and the record of what was
uploaded ([upload-and-blueprints.md](upload-and-blueprints.md#before-uploading)).

## The changelog entry

**Write what changed in game and how to verify it.**
Include the version and date, why the change was made, before-and-after measurements,
any trade-offs and the rollback steps. Record the collider and collision-check counts from
the built avatar, and call out what still needs testing.

```
## 1.6.0 (example) - Skirt holds its shape on a back roll

Synthetic example: the rear panel folds into the seat by 10 mm after the fix, down from 40 mm.
- Cause: two rear branches swing farther inward than the others.
- Fix: add a 30-degree limit to two rear branches in their own PhysBone.
- Tradeoff: about 5% less rear-panel sway in the test pose.
- Built cost: 18 to 19 PhysBone components, 10 colliders and 800 collision checks.
- Review: check the back roll in game.
- Rollback: switch off the step or rebuild from tag v1.5.9.
```

**Edit a changelog as bytes if your scripts touch it.**
A script that inserted entries through Python's text helpers silently converted a CRLF file to LF,
which showed up as a whole-file diff. Read and write bytes, or keep the file's newline style
explicitly.

## Rollback

**Roll back by switching one step off, rebuilding, and uploading as the next version.**
Uploading an old tag over the live avatar would make the version in the avatar
list go backwards and hide which change was removed; a new version whose entry says "1.6.0's skirt
change switched off" keeps the history readable. Keep the step's code: it may come back.

## Merging work, one version at a time

**Do each topic in its own project clone and branch, and merge them one at a time.**
Use a project copy for each topic and check free disk space before cloning. Merge one branch,
renumber the step, rebuild from its recipe and verify the printed version. Update the changelog,
commit and tag the result, then prepare the thumbnail. You publish it in the SDK Builder.
Afterward, restore incidental build changes and verify the blueprint IDs in each scene.

**Prepare measured fixes for review.**
A fix with a SHIP verdict can be built and made ready for you to publish. Review appearance
changes and any new avatar roots yourself before proceeding.

**Refresh the recording copy at milestones.**
Not after every version; see [upload-and-blueprints.md](upload-and-blueprints.md#recording-copies)
for what it is and the release order that keeps its scene valid. Lighter versions are their own
roots ([performance-basics.md](performance-basics.md#lighter-versions-are-separate-roots)), and
review copies are their own private avatars
([qa-and-verification.md](qa-and-verification.md#in-game-checks)).
