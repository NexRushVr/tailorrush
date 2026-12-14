# SPDX-License-Identifier: GPL-3.0-or-later
r"""Judge an audited motion study: which garments sink into the body while standing still,
which clip when walking, and whether a firm hold actually helped. Plain Python (no Blender).

Inputs: <study dir>/audit.json from audit_motion_study.py, and optionally the Garment Colliders
report (Library/AvatarPipeline/garment_colliders_report.json, written by
AvatarPipeline.GarmentColliders) to map each garment to the PhysBone chains that move it.

Rules (measured; docs/playbooks/physbones.md "Standing sag"):
  STANDING SAG  at least 25 more vertices inside the body once settled (neutral) than at the
                authored rest, and at least 5 mm deep. Visible standing still, so a defect.
                The hip-zone chains that move the garment are the firm-hold candidates.
  WALKING       at least 150 motion-induced vertices inside in the stride or high-step pose.
                Split by cause: a chain moves the garment (colliders, travel, tuning) or no
                chain does (skin weights; colliders cannot help).
  FIRM CHECK    --before <verdict that asked for the firm hold> --firmed "chainA|chainB": per
                firmed chain, the standing excess (settled minus rest) over the sagging
                garments it moves must drop by at least 30%; keep those, revert the rest.

    python tools/blender/motion/judge_motion_study.py <study dir> [--chains <garment colliders report>]
        [--root "MyAvatar"] [--out verdict.json] [--before verdict_before.json --firmed "A|B"]

Prints the verdict and, when something sags, the -firm regex for
AvatarPipeline.GarmentColliders.ApplyBatch, and writes verdict.json (firm check under
"firm_check": "keep", "drop", "keep_regex"). Exit 0 = no standing sag (walking clips are
reported but don't fail), 3 = standing sag, 1 = error, 2 = bad arguments.
"""
import argparse
import json
import re
import sys
from pathlib import Path

PREFIX = "[AVATAR_PIPELINE]"
TOOL = "judge_motion_study"
SAG_VERTS, SAG_MM, WALK_VERTS, FIRM_GAIN = 25, 5.0, 150, 0.30
WALK_POSES = ("stride", "step_high")
ALL_POSES = ("stride", "step_high", "seated", "squat", "side_left", "kick_back")


def parse(argv=None):
    p = argparse.ArgumentParser(prog=TOOL, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("study", help="motion study folder holding audit.json")
    p.add_argument("--chains", help="Garment Colliders report JSON (maps garments to the chains that move them)")
    p.add_argument("--root", help="avatar root name in the chains report (default: the study's root)")
    p.add_argument("--out", help="verdict JSON (default: <study>/verdict.json)")
    p.add_argument("--before", help="the verdict that asked for the firm hold (enables the firm check)")
    p.add_argument("--firmed", help="'|'-separated chain names the firm hold was applied to")
    return p.parse_args(argv)


def leaf(path):
    return path.split("/")[-1]


def judge(audit, rows, before=None, firmed=None):
    """Pure function: audit dict, chain rows (Garment Colliders report rows for one root)."""
    g = audit["garments"]
    rest, neutral = g.get("rest", {}), g.get("neutral", {})

    def chains_for(garment):
        return sorted({leaf(r["chain"]) for r in rows
                       if r.get("hipZone") and r.get("verdict") != "SKIPPED" and garment in (r.get("drives") or [])})

    def any_chain(garment):
        return any(garment in (r.get("drives") or []) for r in rows if r.get("verdict") != "SKIPPED")

    sag, walk = [], []
    for key, n in neutral.items():
        r0 = rest.get(key, {}).get("inside", 0)
        if n["inside"] - r0 >= SAG_VERTS and n["max_mm"] >= SAG_MM:
            sag.append({"garment": key, "rest": r0, "standing": n["inside"], "max_mm": n["max_mm"],
                        "shape_p50_mm": n.get("dev_p50_mm", 0.0), "chains": chains_for(key)})
    for key in neutral:
        per = {p: g[p][key] for p in ALL_POSES if p in g and key in g[p]}
        w = max((per[p]["motion"] for p in WALK_POSES if p in per), default=0)
        if w >= WALK_VERTS:
            worst = max(per, key=lambda p: per[p]["motion"])
            walk.append({"garment": key, "walk_motion": w, "worst_pose": worst, "worst_motion": per[worst]["motion"],
                         "worst_mm": per[worst]["max_mm"], "regions": per[worst]["regions"],
                         "cause": "chain" if any_chain(key) else "weights" if rows else "unknown"})

    firm = sorted({c for s in sag for c in s["chains"]})
    verdict = {"root": audit.get("root"), "standing_sag": sag, "walking": walk,
               "firm_regex": ("^(" + "|".join(re.escape(c) for c in firm) + ")$") if firm else "",
               "pass": not sag}
    if before and before.get("standing_sag"):
        if firmed is None:
            firmed = {c for s in before["standing_sag"] for c in s["chains"]}
        judged = [s for s in before["standing_sag"] if firmed & set(s["chains"])]
        after = {s["garment"]: neutral.get(s["garment"], {}).get("inside", 0) - rest.get(s["garment"], {}).get("inside", 0)
                 for s in judged}
        keep, drop = [], []
        for c in sorted(firmed):
            mine = [s for s in judged if c in s["chains"]]
            b0 = sum(s["standing"] - s["rest"] for s in mine)
            b1 = sum(after[s["garment"]] for s in mine)
            (keep if mine and b1 <= (1 - FIRM_GAIN) * b0 else drop).append(c)
        verdict["firm_check"] = {
            "excess_before": sum(s["standing"] - s["rest"] for s in judged),
            "excess_after": sum(after.values()), "keep": keep, "drop": drop,
            "keep_regex": ("^(" + "|".join(re.escape(c) for c in keep) + ")$") if keep else "",
            "garments": [{"garment": s["garment"], "before": s["standing"] - s["rest"], "after": after[s["garment"]]} for s in judged],
        }
    return verdict


def main(argv=None):
    a = parse(argv)
    study = Path(a.study)
    audit_path = study / "audit.json"
    if not audit_path.is_file():
        print("%s ERROR: %s: %s not found (run audit_motion_study.py first)" % (PREFIX, TOOL, audit_path))
        return 1
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    rows = []
    if a.chains:
        report = json.loads(Path(a.chains).read_text(encoding="utf-8-sig"))
        root = a.root or audit.get("root")
        rows = [r for r in report.get("rows", []) if r.get("root") == root]
        if not rows:
            print("%s WARN %s: no chain rows for root '%s' in %s" % (PREFIX, TOOL, root, a.chains))
    before = json.loads(Path(a.before).read_text(encoding="utf-8-sig")) if a.before else None
    firmed = set(filter(None, a.firmed.split("|"))) if a.firmed else None
    v = judge(audit, rows, before, firmed)
    out = Path(a.out) if a.out else study / "verdict.json"
    out.write_text(json.dumps(v, indent=1), encoding="utf-8")

    print("%s: %d garment(s) sink in standing, %d clip when walking" % (TOOL, len(v["standing_sag"]), len(v["walking"])))
    for s in v["standing_sag"]:
        print("   SAG  %-40s inside rest %d -> standing %d (deepest %.0f mm, shape p50 %.0f mm)  chains %s"
              % (leaf(s["garment"])[:40], s["rest"], s["standing"], s["max_mm"], s["shape_p50_mm"],
                 ", ".join(s["chains"]) or "(no hip-zone chain moves it)"))
    for w in v["walking"]:
        print("   WALK %-40s stride/step %d verts; worst %s %d (%.0f mm) cause=%s %s"
              % (leaf(w["garment"])[:40], w["walk_motion"], w["worst_pose"], w["worst_motion"], w["worst_mm"], w["cause"], w["regions"]))
    if "firm_check" in v:
        fc = v["firm_check"]
        print("   FIRM standing excess %d -> %d; keep [%s] revert [%s]"
              % (fc["excess_before"], fc["excess_after"], ", ".join(fc["keep"]), ", ".join(fc["drop"])))
    if v["firm_regex"]:
        print("   firm candidates: -firm \"%s\"" % v["firm_regex"])
    print("%s REPORT %s" % (PREFIX, json.dumps({"tool": TOOL, "sag": len(v["standing_sag"]), "walking": len(v["walking"]),
                                                  "firm_regex": v["firm_regex"], "pass": v["pass"]})))
    print("%s DONE %s" % (PREFIX, json.dumps({"tool": TOOL, "out": str(out), "files": [str(out)]})))
    return 0 if v["pass"] else 3


if __name__ == "__main__":
    sys.exit(main())
