# Results from the author's runs

These figures describe individual runs on purchased outfits in the author's development build.
Results vary by garment and pose.

| What was measured | Before → after | Run |
|---|---:|---|
| Fit deviation from the creator's own fit, 95th percentile (p95) | 12.8 → 1.5 mm | Author's development build, purchased outfit, one run, author's measure |
| Area of outfit sunk into the body | 260 → 0 cm² | Author's development build, purchased outfit, one run, fit comparison |
| Area of skin poking through the outfit | 383 → 5 cm² | Author's development build, purchased outfit, one run, fit comparison |
| Stocking close-up fit deviation | 24.3 → 0.5 mm | Author's development build, purchased outfit, one run, placed on the body versus fitted |
| Fit deviation from the creator's own fit, p95 | 46 mm → under 1 mm | Author's development build, purchased outfit, one run, worst of six outfits in a prototype of the method |
| Skin crossings at the glove edge | 848 → 1 | Author's development build, purchased outfit, one run, 13 hand poses, manual recipe, no shipped tool measures it |
| Skirt fold depth with the avatar lying on its back | 63 → 16.5 mm | Author's development build, purchased outfit, one run, lying-on-back pose |

## Verification of the public tools

The public Blender smoke test exercises automatic fit and FBX export with add-ons and
fallbacks, checkpoint grafting, probes and the staged fit tools on synthetic assets. It
verifies that the exported FBX contains a skinned outfit and no body mesh. The Python
unit suite checks the orchestrator's contracts and file handling.

The Unity motion-study code has been compile-checked only. It drives the legs and compares
settled standing and leg poses for sag and skin intersections. The measurements above
do not verify the public Unity simulation. Previous development runs exercised Unity
wiring, material binding, VRCFury toggles and variant rebuilds. See the [roadmap](roadmap.md)
for current feature status and the [motion study guide](../tools/blender/motion/README.md)
for the optional diagnostic. Review per-pose audits and WALK findings even when the judge exits successfully.
