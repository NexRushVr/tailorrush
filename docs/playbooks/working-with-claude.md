# Working with Claude

Claude can probe rigs, run Blender scripts, wire Unity projects through MCP and render
review sheets. Ask for measurements and previews before approving changes to fit or appearance.

## Probe first, then build

**Dump the rigs to JSON before writing placement code.**
Bone names and positions, mesh bounds and vertex group names for the base and every source asset.
Guessed names (`Hand` versus `Wrist`) silently return nothing, and a probe file caught a missing
bone before any placement code was written.

**Measure before claiming a cause.**
Several confident diagnoses were wrong until measured. Render the A/B and diff it
numerically, bake the mesh and count moved vertices, read the value back from disk.

**Decompose problems that sound big.**
Filter out name-matched bones and unweighted extras to identify which vendor-only chains need grafting.

**Read the numbers the tools already print.**
Check the bone-parity report during the graft. Large per-bone offsets can explain floating garments in Unity.

**Suspect the invisible mechanism before blaming the tool.**
Locked materials, cached saved parameters, stale skinning in scripted renders, raw-versus-skinned
coordinates and a second toggle writing the same property each produced "impossible" results that
looked like shader or plugin bugs.

## Render between steps

**Render several angles after every placement step.**
About 30 seconds per render; it catches misalignment before it compounds. Save a checkpoint
`.blend` per phase so a bad step rolls back cheaply.

**Move judgement to the target renderer when feedback stops converging.**
When critique of Blender renders starts repeating or contradicting the render, switch to Unity
renders with the real shader ([qa-and-verification.md](qa-and-verification.md#unity-renders)).

## You choose the fit and appearance

Claude renders labelled options, recommends one and waits. You choose how tight the
garment sits, which pieces to keep and how the materials should look.

**Confirm asset swaps, decimation and overwrites before acting.**
Ask for approval before reducing a mesh, substituting an asset or overwriting work.

**Ask which details matter in a reference image.**
Confirm whether the reference shows shape, material, placement or another detail.

**Record recurring project choices.**
Put fit defaults in `fit_preferences`. Record the approved silhouette, shader settings and
checkpoint requirements in the project notes.

**Record approvals for changes across projects.**
Write the approved project list, scope and date in the plan. Update the plan if the user
changes the scope. Publishing an avatar is a separate user step in the SDK Builder.

**Never downscope a feature silently to fit a number.**
Report the parameter cost, triangle count or texture memory as a fact and let the user decide.

**Some work is a backlog, not a sprint.**
If the user says a topic is something to play with over time, don't drive it to completion.

## Show results where the user can see them

**Put labelled comparison sheets in a numbered folder per review round, and open it.**
Chat file previews were not visible in every client. Copy the sheets into a project research folder
(one numbered subfolder per round), open it with `explorer.exe`, and list the paths in the reply,
composite sheet first.

**Match what the user will actually see.**
Hide default-off pieces, use the heels or pose the avatar really rests in, and frame from the camera
angle the user reviews from.

## One root-cause fix over stacked band-aids

**When a symptom resists local fixes, stop and find the mechanism.**
Iterating geometry hacks on a chest clipping problem (extra push-out, inflating the body,
asymmetric offsets) compounded error and eroded trust. The cause was a bind-pose difference,
and one clean fix made the earlier hacks optional. Say so when you change course.

**Name a half-measure as a half-measure.**
Growing the body to fill a garment without re-running clearance on the garments pierced them.
Finish the recipe, or state exactly what is left.

**Measure each project before applying a shared fix.**
Measure each project first; a sweep built from an older audit would have regressed newer work
([backup-and-safety.md](backup-and-safety.md#scripts-that-touch-many-projects)).

## Offer a clean checkpoint alongside auto-fit

**Deliver the auto fit and an undeformed checkpoint side by side, and ask which to carry
forward.**
Auto fitting deforms artistic garments, and many creators prefer an oriented, bone-grafted,
vendor-weighted checkpoint to shape by hand, then want the Unity side (materials, toggles,
PhysBones) automated. Details in [blender-fitting.md](blender-fitting.md#choose-the-fit-style).

## Handoff docs

**Keep one CURRENT STATE block as the single source of truth.**
Volatile facts (what is uploaded, which file is current, open items) live in one place. Topic docs
link to it instead of copying numbers that go stale.

**Write handoffs as hard rules, current state, ordered next steps and gotchas.**
When reality turns out different, add a dated correction at the top instead of silently rewriting
history.

**Record decisions with dates and who made them.**
"Removal confirmed by the user on this date" prevents the next session from undoing it.

**Keep reusable tools and run records with the project.**
Store the materials needed to resume the work in the project notes or local run ledger.

**When a fix teaches something new, add the rule to the right playbook.**
That is how this folder was built.

## Multi-agent survey and synthesis

**Run parallel survey agents, then a synthesis pass that re-verifies claims on disk.**
Tag every claim as verified, survey-reported or unverified, and record corrections to the surveys.
Separate "broken" from "unverified" from "definitively fine".

**End with a ranked do and do-not list with costs.**
A read-only review should finish in decisions the user can make, not a pile of findings.

**Add a completeness critic.**
A separate agent reading all the surveys catches contradictions between them.

**Pair critique agents with different focuses, and stop when they repeat themselves.**
One looking at silhouette and anatomy, one at colour and materials, fed multi-angle renders,
converge quickly; once feedback repeats or contradicts the render, move validation to the real
renderer.

**Brief sub-agents with self-contained instructions.**
Read first, goal, build, verify, don't, report. Plan waves around file overlap, and never point
parallel agents at the same MCP bridge; each bridge serves one connection
([mcp-and-automation.md](mcp-and-automation.md#single-connections-and-modal-dialogs)).

**Gate multi-phase work with deterministic validators.**
Checks such as faces inside their UV tile, material versus preset diffs, animation clips touching
only the intended properties and the performance rank run the same way every time.

## An orchestrator, workers and judges

An orchestrator can coordinate a series of small releases. Workers and reviewers can be any
coding agent with access to the project's tools.

**Have one coordinator plan, brief workers and merge changes.**
The coordinator maintains the state file, reads reports and comparison sheets, and merges
reviewed fixes one version at a time
([release-and-versioning.md](release-and-versioning.md)).

**Give each worker one topic, its own project copy and a dedicated output folder.**
In the brief, name the project and branch, evidence folder, starting version, the user's
goal, pass criteria, files in scope and required report. Keep standing workflow rules in a
shared reference for the workers.

**Every candidate gets an independent judge.**
A separate agent with the criteria, metrics, pictures and diff, which writes its verdict (SHIP,
SHIP WITH NOTES, HOLD or REJECT) before reading the builder's recommendation
([qa-and-verification.md](qa-and-verification.md#judging-candidates)). A HOLD goes back to the
worker as a new round with the judge's points; two holds on a barely visible issue are a reason to
park it, with the branch kept.

**Lead with one labelled comparison sheet.**
Show the recommended option and ask the user to make appearance decisions. A measured
fix with a SHIP verdict can be built and handed to the user to publish.

**Check when workers finish.**
Use completion notifications and review completed results against the project criteria.

**Read the clock before writing a time into a note.**
Guessed times in notes ran hours off and confused the next session.

## Session hygiene with a shared editor

**Check lock and play-mode state at the start of every call when the user shares the editor.**
The user entering play mode between calls silently re-locks materials and discards scene edits
([poiyomi-materials.md](poiyomi-materials.md#lock-state)).

**Check tool results and project state.**
Read the `[AVATAR_PIPELINE] DONE` marker and returned value before reporting success.
After the user publishes, confirm the result in the SDK before updating the local ledger.

**Check for other sessions before touching a project.**
Before starting a batch run, check for an editor already using the project and for
uncommitted changes left by another session.

**Surface costs before spending money.**
Prefer free and local backends, and never let a paid service run without an explicit yes.
