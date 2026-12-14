# Motion study

The optional Unity simulation step is compile-checked only. Read each per-pose audit and
the judge's `WALK` findings even when it exits successfully.

Measure what garments do once the PhysBones settle and the legs move: skirts and bows that
sink into the body while the avatar just stands there, and clips in a stride, a high step,
sitting and squatting. No collider check can see standing sag; only a settled simulation does.
The rules behind the thresholds are in
[docs/playbooks/physbones.md](../../../docs/playbooks/physbones.md#standing-sag).

Three pieces:

| Step | Tool | Runs in |
|---|---|---|
| 1. Simulate and bake | `AvatarPipeline.MotionStudy.RunBatch` (`tools/unity/Editor/Core/MotionStudy.cs`) | Unity, batch only |
| 2. Measure | `tools/blender/motion/audit_motion_study.py` | Blender `--background` |
| 3. Judge | `tools/blender/motion/judge_motion_study.py` | plain Python |

## 1. Simulate (Unity, project closed)

```powershell
& $unity -batchmode -projectPath D:\VRChatProjects\ExampleBase `
    -executeMethod AvatarPipeline.MotionStudy.RunBatch -logFile study.log `
    -studyOut D:\Studies\ExampleOutfit_before -studyRoot "MyAvatar" -bodyMesh Body
```

Do not pass `-quit`: Unity stays up through play mode and exits by itself (0 = done, 1 =
error, with `done.txt` or `error.txt` in the output folder; a 10-minute watchdog stops a stuck
run). It clones the root into an empty scene, strips it to rig, renderers, PhysBones, colliders
and constraints, disables the Animator, enters play mode, drives the humanoid legs through
neutral, stride, high step, seated, squat, side raise, back kick and return (1 s blend, 2.5 s
hold each, about 45 s in all) and bakes every active skinned mesh at each pose. Nothing in the
project is saved. Keep `-studyOut` outside `Assets/`; the bakes are tens of MB to 1 GB, so
delete them once audited. `-scene`, `-studyRoot` and `-bodyMesh` default to the args file and
active profile, like the other batch entries.

## 2. Measure (Blender)

```powershell
& $blender --background --factory-startup --python tools\blender\motion\audit_motion_study.py -- `
    D:\Studies\ExampleOutfit_before --exclude "Face|Hair" --render
```

Counts garment vertices more than 1 mm under the baked body whose nearest skin point lies
between the knees and just above the spine, per pose and region (hip or thigh, front, side or
back), the motion-induced ones (inside in that pose but not standing), and how far each
garment's settled shape moved from the authored rest (p50/p95 mm). Writes `audit.json` into the
study folder; `--render` adds front, side and back Workbench views per pose. `--body-mesh`
overrides the body renderer the study marked; `--exclude` takes renderer names or prefixes to
leave out (face, hair, ears). Blender exits 0 when the audit is written and 1 on an error (with an
`[AVATAR_PIPELINE] ERROR:` line).

## 3. Judge

```powershell
python tools\blender\motion\judge_motion_study.py D:\Studies\ExampleOutfit_before `
    --chains D:\VRChatProjects\ExampleBase\Library\AvatarPipeline\garment_colliders_report.json
```

The chains report comes from `AvatarPipeline.GarmentColliders.AuditBatch` (or the
`Tools/Avatar Pipeline/PhysBones/Garment Colliders/Audit` menu) on the same project; it maps
each garment to the PhysBone chains that move it. The judge prints:

- **SAG**: at least 25 more vertices inside once settled than at rest, at least 5 mm deep, with
  the hip-zone chains that move the garment and a `-firm` regex for them.
- **WALK**: at least 150 motion-induced vertices in the stride or high step, with the cause:
  `chain` (colliders, travel and tuning can help) or `weights` (no chain moves the garment;
  fix the skin weights).

It writes `verdict.json` into the study folder (`--out` elsewhere). Exit 0 = no standing sag
(WALK lines are reported but don't fail the run), 3 = at least one SAG, 1 = error (no
`audit.json` in the study folder), 2 = bad arguments.

## Firm hold, then check it helped

The firm hold (pull 0.25, gravity 0.05) is only for chains Garment Colliders manages (ones it
retuned from a stiff vendor preset); hand-tuned chains are reported, never changed. It fixes
standing sag but can reduce skirt sway. Compare both before keeping the change. On skirts, try fitted skirt-only thigh, belly and seat capsules first and firm only
what still sinks ([physbones.md](../../../docs/playbooks/physbones.md#standing-sag)).

1. Commit the project.
2. `-executeMethod AvatarPipeline.GarmentColliders.ApplyBatch -firm "<regex from the judge>"`.
3. Run the study again into a new folder, audit it, and judge it against the first verdict:
   `judge_motion_study.py <new study> --chains <report> --before <first study>\verdict.json --firmed "ChainA|ChainB"`.
4. Read `firm_check` in the new `verdict.json` (the console prints the same lists as
   `keep [...] revert [...]`). Keep the chains under `firm_check.keep` (standing excess down by
   30% or more). If any are under `firm_check.drop`, restore the scene with git and apply again
   with `-firm "<firm_check.keep_regex>"`. The exit code ignores the firm check; read the lists.

Not every standing clip is gravity: a garment the standing pose's skinning pushes into the body
gets no better with a firmer chain, and the check catches that.
