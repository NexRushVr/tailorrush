# SPDX-License-Identifier: GPL-3.0-or-later
r"""Smoke test for tools/blender/fit: every fit tool in flow order on synthetic assets.

    blender --background --factory-startup \
        --python tools/dev/blender_smoke/fit_tools_smoke.py -- --blender-out <tempdir>
    python tools/dev/blender_smoke/fit_tools_smoke.py --blender-out <tempdir> [--blender <blender.exe>]

Builds the fixture (fit_fixture.py), then runs each tool as its own headless Blender
process on temp copies and checks the results. Prints PASS/FAIL per check and exits
1 when any check fails. Nothing purchased is involved; everything is written under
--blender-out (default: a fresh temp folder, left in place for inspection; per-run
logs in <out>/logs).

Blender: --blender, else AVATAR_PIPELINE_BLENDER_EXE, else the Blender running this
script. --skip-render skips the Workbench contact sheet (machines without a GPU).
With --inspect (inside Blender) this file instead prints facts about the open .blend.
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import time

try:
    import bpy
    from mathutils import Vector
except ImportError:  # plain Python: drive Blender as a subprocess only
    bpy = None

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(HERE))
FIT = os.path.join(TOOLS, "blender", "fit")
FIXTURE = os.path.join(HERE, "fit_fixture.py")
SENT = "[AVATAR_PIPELINE] "
FACTS = "[FIT_SMOKE] FACTS "
NAMES = ["--armature", "SynthRig", "--body-mesh", "SynthBody"]
ARM_Z = 1.33        # fit_fixture.py arm height
SKIRT_ROLL = 35.0   # fit_fixture.py vendor SkirtChain roll


def script_args():
    if bpy is not None:
        return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return sys.argv[1:]


# ---- inspector (runs inside Blender) -----------------------------------------------

def dump_facts():
    data = {"objects": {}, "bones": {}}
    for o in bpy.data.objects:
        e = {"type": o.type, "parent": o.parent.name if o.parent else None}
        if o.type == "MESH":
            e["verts"] = len(o.data.vertices)
            e["armature_mods"] = [m.object.name if m.object else None for m in o.modifiers if m.type == "ARMATURE"]
            gn = {g.index: g.name for g in o.vertex_groups}
            sums, dom = {}, {}
            for v in o.data.vertices:
                best, bw = None, 0.0
                for g in v.groups:
                    nm = gn.get(g.group, "?")
                    sums[nm] = sums.get(nm, 0.0) + g.weight
                    if g.weight > bw:
                        best, bw = nm, g.weight
                if best:
                    dom.setdefault(best, []).append(o.matrix_world @ v.co)
            e["weights"] = {k: round(s, 4) for k, s in sums.items()}
            e["unweighted"] = sum(1 for v in o.data.vertices if not any(g.weight > 0 for g in v.groups))
            e["dominant_centroids"] = {k: [round(c, 4) for c in sum(vs, Vector()) / len(vs)] for k, vs in dom.items()}
            sk = o.data.shape_keys
            if sk:
                basis = sk.key_blocks[0]
                n = len(o.data.vertices)
                e["keys"] = {k.name: {"max_delta": round(max((k.data[i].co - basis.data[i].co).length
                                                             for i in range(n)), 5), "value": round(k.value, 3)}
                             for k in sk.key_blocks[1:]}
        elif o.type == "ARMATURE":
            for b in o.data.bones:
                roll = bpy.types.Bone.AxisRollFromMatrix(b.matrix_local.to_3x3())[1]
                data["bones"][b.name] = {"parent": b.parent.name if b.parent else None,
                                         "head": [round(c, 4) for c in o.matrix_world @ b.head_local],
                                         "roll_deg": round(math.degrees(roll), 2)}
        data["objects"][o.name] = e
    print(FACTS + json.dumps(data), flush=True)


# ---- driver -----------------------------------------------------------------------------

class Smoke:
    def __init__(self, blender, out_dir):
        self.blender = blender
        self.out = out_dir
        self.logs = os.path.join(out_dir, "logs")
        os.makedirs(self.logs, exist_ok=True)
        self.results = []

    def path(self, name):
        return os.path.join(self.out, name)

    def check(self, name, ok, detail=""):
        ok = bool(ok)
        self.results.append((name, ok, detail))
        print("%s  %s%s" % ("PASS" if ok else "FAIL", name, ("  (%s)" % detail) if detail else ""), flush=True)
        return ok

    def blender_run(self, label, script, blend=None, args=()):
        cmd = [self.blender, "--background"] + ([blend] if blend else []) + [
            "--factory-startup", "--python", script, "--"] + list(args)
        t0 = time.time()
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
        text = proc.stdout.decode("utf-8", errors="replace")
        with open(os.path.join(self.logs, label + ".log"), "w", encoding="utf-8") as f:
            f.write(" ".join('"%s"' % c if " " in c else c for c in cmd) + "\n\n" + text)
        res = {"rc": proc.returncode, "report": None, "done": None, "errors": [], "facts": None,
               "secs": round(time.time() - t0, 1)}
        for line in text.splitlines():
            if line.startswith(SENT + "REPORT "):
                res["report"] = json.loads(line[len(SENT + "REPORT "):])
            elif line.startswith(SENT + "DONE "):
                res["done"] = json.loads(line[len(SENT + "DONE "):])
            elif line.startswith(SENT + "ERROR:"):
                res["errors"].append(line[len(SENT + "ERROR:"):].strip())
            elif line.startswith(FACTS):
                res["facts"] = json.loads(line[len(FACTS):])
        return res

    def tool(self, label, tool, blend, args):
        res = self.blender_run(label, os.path.join(FIT, tool + ".py"), blend, list(NAMES) + list(args))
        ok = res["rc"] == 0 and res["done"] is not None and not res["errors"]
        self.check("%s runs (%s, %ss)" % (label, tool, res["secs"]), ok,
                   "" if ok else "rc=%s %s; see logs/%s.log" % (res["rc"], res["errors"][:1], label))
        return res

    def facts(self, blend):
        res = self.blender_run("inspect_" + os.path.splitext(os.path.basename(blend))[0],
                               os.path.abspath(__file__), blend, ["--inspect"])
        return res["facts"] or {"objects": {}, "bones": {}}


def dig(d, *keys, default=None):
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return default
        d = d[k]
    return d


def run_smoke(s, skip_render):
    fx = s.blender_run("fixture", FIXTURE, None, ["--out-dir", s.out])
    base, fbx = s.path("synth_base.blend"), s.path("synth_vendor.fbx")
    if not s.check("fixture builds synth_base.blend + synth_vendor.fbx",
                   fx["rc"] == 0 and os.path.isfile(base) and os.path.isfile(fbx), "see logs/fixture.log"):
        return

    # 1. graft (default: weighted vendor chains only)
    g1 = s.path("01_graft.blend")
    stock, wrong = s.path("synth_stock.blend"), s.path("synth_wrongbase.blend")
    r = s.tool("graft", "graft_outfit", base, ["--fbx", fbx, "--rerest-exempt-prefix", "ChestSecondary", "--out", g1])
    rep = r["report"] or {}
    s.check("graft re-rested the offset arm bone", rep.get("re_rested") is True, str(rep.get("rest_deviation_mm")))
    top_w = (rep.get("rest_deviation_weighted_mm") or [[None, 0]])[0]
    s.check("graft names the garment-weighted bone that drove the re-rest",
            top_w[0] == "UpperArm_L" and 14.0 < top_w[1] < 16.0 and rep.get("rerest_trigger_weighted") is True,
            str(rep.get("rest_deviation_weighted_mm")))
    implied = dig(rep, "rerest_rigid", "implied_by_exempt", default={})
    s.check("exempt prefix implies the rigid override (ChestSecondary_* -> Chest)",
            implied.get("ChestSecondary_L") == "Chest" and implied.get("ChestSecondaryCenter") == "Chest", str(implied))
    uw = dig(rep, "unweighted_verts", "Top", default={})
    s.check("graft repairs the unweighted sleeve vertex (moved with its neighbours)",
            uw.get("found") == 1 and uw.get("repaired") == 1 and 14.0 < uw.get("max_shift_mm", 0) < 16.0, str(uw))
    s.check("graft reports the unrigged piece", "Buckle" in rep.get("unrigged_meshes", []),
            str(rep.get("unrigged_meshes")))
    s.check("graft wrote the .graft.json sidecar", os.path.isfile(g1 + ".graft.json"))
    f1 = s.facts(g1)
    bones = f1["bones"]
    s.check("grafted chain exists and is parented (SkirtChain_0 -> Hips -> _1 -> _2)",
            dig(bones, "SkirtChain_0", "parent") == "Hips" and dig(bones, "SkirtChain_1", "parent") == "SkirtChain_0"
            and dig(bones, "SkirtChain_2", "parent") == "SkirtChain_1")
    s.check("unweighted vendor chain skipped by default", "Unused_0" not in bones and
            "Unused_0" in rep.get("skipped_unweighted", []))
    s.check("grafted bones keep the vendor roll", abs(dig(bones, "SkirtChain_1", "roll_deg", default=0) - SKIRT_ROLL) < 0.5,
            "roll %s, vendor %s" % (dig(bones, "SkirtChain_1", "roll_deg"), SKIRT_ROLL))
    top = dig(f1, "objects", "Top", default={})
    s.check("Top bound to SynthRig", top.get("armature_mods") == ["SynthRig"] and top.get("parent") == "SynthRig",
            str(top.get("armature_mods")))
    lz = dig(top, "dominant_centroids", "UpperArm_L", default=[0, 0, 0])[2]
    rz = dig(top, "dominant_centroids", "UpperArm_R", default=[0, 0, 0])[2]
    s.check("re-rest moved the left sleeve onto the arm", abs(lz - ARM_Z) < 0.003 and abs(rz - ARM_Z) < 0.003,
            "sleeve z L %.4f R %.4f, arm %.2f" % (lz, rz, ARM_Z))
    s.check("no vertex of Top is left without weight", top.get("unweighted") == 0, str(top.get("unweighted")))

    # 1b. shape fidelity and vendor baseline against the vendor's own fit
    r = s.tool("shape_fidelity", "audit_shape_fidelity", g1, ["--vendor-fbx", fbx])
    pieces = dig(r, "report", "pieces", default={})
    arm_b = [b for b in dig(pieces, "Top", "buckets", default=[]) if b[0] == "UpperArm_L"]
    s.check("shape fidelity: Wrap and Buckle rigid, the re-rested sleeve bucket reads ~15 mm",
            dig(pieces, "Wrap", "median_mm", default=99) <= 1.0 and dig(pieces, "Buckle", "median_mm", default=99) <= 1.0
            and bool(arm_b) and 13.0 < arm_b[0][2] < 17.0, "UpperArm_L bucket %s" % arm_b)
    r = s.tool("baseline", "audit_vendor_baseline", g1, ["--vendor-fbx", fbx, "--vendor-base", wrong,
                                                         "--vendor-base", stock, "--vendor-body", "SynthBody"])
    rep = r["report"] or {}
    spine = [b for b in dig(rep, "pieces", "Top", "buckets", default=[]) if b[0] == "Spine"]
    s.check("vendor baseline picks the base that seats the vendor pieces", rep.get("vendor_base") == "synth_stock.blend",
            str(rep.get("base_candidates")))
    s.check("vendor baseline: the waist bucket reads ~10 mm tighter than the vendor's fit",
            bool(spine) and -12.0 < spine[0][4] < -6.0, "Spine bucket %s" % spine)
    r = s.tool("baseline_wrong", "audit_vendor_baseline", g1, ["--vendor-fbx", fbx, "--vendor-base", wrong,
                                                               "--vendor-body", "SynthBody"])
    s.check("vendor baseline reports a base that seats nothing as unmeasurable",
            dig(r, "report", "unmeasurable") is True, str(dig(r, "report", "reason")))
    r = s.tool("baseline_garment_only", "audit_vendor_baseline", g1, [
        "--vendor-fbx", s.path("synth_top.fbx"), "--no-vendor-body", "--garments", "Top"])
    piece = dig(r, "report", "pieces", "Top", default={})
    s.check("garment-only report gives target gap and vendor shape fidelity",
            piece.get("ours_median_mm") is not None and piece.get("vendor_median_mm") is None
            and dig(piece, "shape_fidelity", "median_mm") is not None)
    cf = s.path("01d_conform.blend")
    r = s.tool("conform", "conform_body_key", g1, ["--stock-source", stock, "--garments", "Top|Wrap", "--out", cf])
    cm = dig(r, "report", "meshes", default={})
    s.check("conform moves the waist out by the body's own reshape and leaves the rest",
            7.0 < dig(cm, "Top", "max_mm", default=0) < 13.0 and dig(cm, "Wrap", "max_mm", default=99) < 2.0
            and dig(r, "report", "authored", "stance_offset_mm", default=99) < 0.5,
            "Top %s, Wrap %s" % (dig(cm, "Top", "max_mm"), dig(cm, "Wrap", "max_mm")))
    r = s.tool("baseline_conform", "audit_vendor_baseline", cf, ["--vendor-fbx", fbx, "--vendor-base", stock,
                                                                 "--vendor-body", "SynthBody"])
    spine = [b for b in dig(r, "report", "pieces", "Top", "buckets", default=[]) if b[0] == "Spine"]
    s.check("after the conform the waist bucket matches the vendor's fit", bool(spine) and abs(spine[0][4]) < 3.0,
            "Spine bucket %s" % spine)

    # 1c. restore part of a garment to the vendor shape by bone weight; seat the shoes
    r = s.tool("restore", "restore_from_vendor", g1, ["--vendor-fbx", fbx, "--garments", "Top", "--bones", "UpperArm",
                                                      "--out", s.path("01e_restored.blend")])
    rs = dig(r, "report", "meshes", "Top", default={})
    s.check("restore_from_vendor puts the re-rested sleeve back on the vendor shape and clears it",
            rs.get("restored", 0) > 0 and 14.0 < rs.get("shift_max_mm", 0) < 16.0
            and rs.get("pushed_to_clearance", 0) > 0, str(rs))
    r = s.tool("seat_measure", "seat_shoes", g1, ["--shoe", "Heels"])
    g0 = dig(r, "report", "median_gap_mm", default=0)
    r = s.tool("seat_apply", "seat_shoes", g1, ["--shoe", "Heels", "--apply", "--target-mm", "4",
                                                "--out", s.path("01f_seated.blend")])
    g2 = dig(r, "report", "median_gap_after_mm", default=99)
    s.check("seat_shoes finds the foot inside the platform and seats it on the insole",
            g0 < -5 and abs(g2 - 4.0) < 1.0, "median gap %s -> %s mm" % (g0, g2))

    # 2. strip unweighted bones on a graft that kept everything
    gall = s.path("01b_graft_all.blend")
    s.tool("graft_unweighted", "graft_outfit", base, ["--fbx", fbx, "--graft-unweighted", "--out", gall])
    r = s.tool("strip_check", "strip_unweighted_bones", gall, ["--base-bones", base, "--check"])
    s.check("strip --check lists only the unweighted chain",
            sorted(dig(r, "report", "removed", default=[])) == ["Unused_0", "Unused_1"],
            str(dig(r, "report", "removed")))
    stripped = s.path("01c_stripped.blend")
    s.tool("strip", "strip_unweighted_bones", gall, ["--base-bones", base, "--out", stripped])
    fs = s.facts(stripped)
    s.check("strip removed Unused_* and kept the weighted SkirtChain",
            "Unused_0" not in fs["bones"] and "SkirtChain_2" in fs["bones"])

    # 3. rig the unweighted Buckle from the body
    st = s.path("02_static.blend")
    s.tool("rig_static", "rig_static_pieces", g1, ["--piece", "Buckle:transfer", "--out", st])
    f2 = s.facts(st)
    buckle = dig(f2, "objects", "Buckle", default={})
    s.check("Buckle is rigged (weights + Armature modifier + parent)",
            sum(buckle.get("weights", {}).values()) > 0 and buckle.get("armature_mods") == ["SynthRig"]
            and buckle.get("parent") == "SynthRig", str(buckle.get("weights")))
    s.check("body weights untouched by the transfer",
            dig(f2, "objects", "SynthBody", "weights") == dig(f1, "objects", "SynthBody", "weights"))

    # 4. pushout, audited before and after
    r = s.tool("audit_before", "audit_fit", st, ["--garments", "Top", "--heels-key", "Heels"])
    before = dig(r, "report", "meshes", "Top", "flat", default={})
    pu = s.path("03_pushout.blend")
    s.tool("pushout", "pushout_clearance", st, ["--piece", "Top:0.0015:noarms", "--out", pu])
    r = s.tool("audit_after", "audit_fit", pu, ["--garments", "Top"])
    after = dig(r, "report", "meshes", "Top", "flat", default={})
    b_n, a_n = before.get("buried", -1), after.get("buried", -1)
    s.check("pushout reduces intersecting vertices", b_n > 0 and 0 <= a_n < b_n and after.get("buried_pct", 100) <= 1.0,
            "buried %s -> %s" % (b_n, a_n))

    # 4b. layers: the Wrap band is authored inside the Top
    r = s.tool("layers_before", "audit_layers", pu, ["--pair", "Wrap>Top",
               "--vendor-fbx", s.path("synth_top.fbx"), "--vendor-fbx", s.path("synth_wrap.fbx")])
    lb = (dig(r, "report", "pairs", default=[{}]) or [{}])[0]
    ly = s.path("03b_layers.blend")
    r = s.tool("layer_pushout", "layer_pushout", pu, ["--inner", "Top", "--piece", "Wrap:0.0015", "--out", ly])
    lp = dig(r, "report", "pieces", "Wrap", default={})
    r = s.tool("layers_after", "audit_layers", ly, ["--pair", "Wrap>Top", "--vendor-fbx", fbx])
    la = (dig(r, "report", "pairs", default=[{}]) or [{}])[0]
    s.check("layer audit sees the band inside the Top, with a vendor column",
            lb.get("ours_pct", 0) > 0 and lb.get("vendor_pct") is not None, str(lb))
    s.check("layer_pushout clears the band off the Top",
            lp.get("end_verts", 1e9) < lp.get("start_verts", 0) and la.get("ours_pct", 1e9) < lb.get("ours_pct", 0),
            "verts %s -> %s, pct %s -> %s" % (lp.get("start_verts"), lp.get("end_verts"), lb.get("ours_pct"),
                                              la.get("ours_pct")))
    paired = dig(lp, "paired_audit", "Top", default={})
    s.check("layer push records the independent signed audit before and after",
            paired.get("before_pct") == lb.get("ours_pct") and paired.get("after_pct") == la.get("ours_pct")
            and paired.get("regressed") == (la.get("ours_pct") > lb.get("ours_pct")
                                            or la.get("ours_worst_mm") < lb.get("ours_worst_mm")), str(paired))
    r = s.blender_run("unpush_guard", os.path.join(FIT, "unpush_covered.py"), pu,
                      NAMES + ["--before", st, "--pair", "Top=Wrap", "--out", s.path("03c_unpush_refused.blend")])
    s.check("unpush_covered refuses without --outer-always-worn", r["rc"] == 1 and bool(r["errors"]),
            str(r["errors"][:1]))
    r = s.tool("unpush", "unpush_covered", pu, ["--before", st, "--pair", "Top=Wrap", "--outer-always-worn",
                                                "--out", s.path("03c_unpush.blend")])
    s.check("unpush_covered reverts covered Top verts", dig(r, "report", "pairs", "Top", "reverted", default=0) > 0,
            str(dig(r, "report", "pairs", "Top")))

    # 5. harmonize (flesh, then full on a side copy)
    hz = s.path("04_harmonized.blend")
    r = s.tool("harmonize", "harmonize_weights", pu, ["--garments", "Top", "--flesh-groups", "ChestSecondary", "--out", hz])
    s.check("harmonize (flesh) changed garment verts", dig(r, "report", "total", default=0) > 0,
            "total %s" % dig(r, "report", "total"))
    fh = s.facts(hz)
    s.check("Top now carries the body's ChestSecondary_L weights", dig(fh, "objects", "Top", "weights", "ChestSecondary_L", default=0) > 0)
    hrep = r["report"] or {}
    s.check("harmonize reads garment chains from the graft record, not from the body's groups",
            hrep.get("chain_source") == "graft_record" and "ChestSecondaryCenter" not in hrep.get("chain_groups", [])
            and "SkirtChain_0" in hrep.get("chain_groups", []), "%s %s" % (hrep.get("chain_source"), hrep.get("chain_groups")))
    s.check("harmonize (flesh) reports the base bone the body does not weight",
            "ChestSecondaryCenter" in hrep.get("zero_body_base_groups", []), str(hrep.get("zero_body_base_groups")))
    r = s.tool("harmonize_full", "harmonize_weights", pu, ["--mode", "full", "--garments", "Top",
                                                          "--out", s.path("04b_harmonized_full.blend")])
    s.check("harmonize (full) changed garment verts", dig(r, "report", "total", default=0) > 0)
    fp, ff = s.facts(pu), s.facts(s.path("04b_harmonized_full.blend"))
    c0 = dig(fp, "objects", "Top", "weights", "ChestSecondaryCenter", default=0)
    c1 = dig(ff, "objects", "Top", "weights", "ChestSecondaryCenter", default=0)
    s.check("harmonize (full) replaces weight on a base bone the body does not use", c0 > 0 and c1 < 0.5 * c0,
            "ChestSecondaryCenter mass %s -> %s" % (c0, c1))

    # 5b. rebind the chest region onto the body's chest bones
    r = s.tool("rebind", "rebind_region_weights", pu, ["--region-prefix", "ChestSecondary", "--garments", "Top",
                                                       "--swing", "ChestSecondary_L|ChestSecondary_R", "--out", s.path("04c_rebind.blend")])
    ch = dig(r, "report", "changes", "Top", default={})
    sm = dig(r, "report", "summary", "Top", default={})
    s.check("rebind moves centre-bone weight onto the body's chest bones",
            ch.get("verts", 0) > 0 and ch.get("zero_body_region_after", 1e9) < 0.5 * ch.get("zero_body_region_before", 0),
            str(ch))
    s.check("rebind self-audit: deepest motion-induced burial and over-stretched edges do not grow",
            "motion_before" in sm and sm.get("motion_mm_after", 1e9) <= sm.get("motion_mm_before", -1)
            and sm.get("edges_over_2x_after", 1e9) <= sm.get("edges_over_2x_before", -1), str(sm))

    # contract: a mutating tool without --out/--save fails and leaves its input alone
    mtime = os.path.getmtime(pu)
    r = s.blender_run("no_output_guard", os.path.join(FIT, "harmonize_weights.py"), pu,
                      NAMES + ["--garments", "Top", "--flesh-groups", "ChestSecondary"])
    s.check("no --out/--save -> ERROR sentinel, input untouched",
            r["rc"] == 1 and r["errors"] and os.path.getmtime(pu) == mtime, str(r["errors"][:1]))

    # 6. pose audit + pose bake
    r = s.tool("pose_audit", "pose_clip_audit", hz, ["--garments", "Top", "--heels-key", "Heels",
                                                     "--swing", "ChestSecondary_L|ChestSecondary_R"])
    poses = dig(r, "report", "poses", default={})
    s.check("pose audit produces a report for every default pose",
            all(isinstance(dig(poses, p, "Top", "buried"), int) for p in ("squat", "elbowflex", "elbowflex2")),
            "bone_map %s" % dig(r, "report", "bone_map"))
    ach = dig(r, "report", "achieved", default={})
    lft = dig(ach, "side_leg_L_90", "UpperLeg_L", default={})
    rgt = dig(ach, "side_leg_R_90", "UpperLeg_R", default={})
    s.check("world-axis side lifts reach 90 degrees outward on both legs",
            abs(lft.get("deg", 0) - 90) < 1.0 and lft.get("tail_shift", [0])[0] > 0.1
            and abs(rgt.get("deg", 0) - 90) < 1.0 and rgt.get("tail_shift", [0])[0] < -0.1, "L %s R %s" % (lft, rgt))
    s.check("swing poses report motion-induced burial and edge stretch",
            isinstance(dig(poses, "swing1_x+28", "Top", "motion"), int)
            and isinstance(dig(poses, "swing1_z-15", "Top", "max_stretch"), float), str(dig(poses, "swing1_x+28", "Top")))
    twist = s.path("twist.json")
    with open(twist, "w", encoding="utf-8") as fp:
        json.dump({"poses": {"twist": {"Spine": [0, 22, 0]}}}, fp)
    r = s.tool("pose_twist", "pose_clip_audit", hz, ["--poses", twist, "--garments", "Top"])
    turn = dig(r, "report", "achieved", "twist", "Spine", default={})
    s.check("pose audit measures twist even when the bone tail stays still",
            abs(turn.get("deg", 0) - 22) < 0.01 and max(map(abs, turn.get("tail_shift", [1]))) < 0.001, str(turn))
    s.check("pose audit counts crossing triangle pairs", dig(poses, "squat", "Top", "triangle_intersections", default=0) > 0)
    bk = s.path("05_posebake.blend")
    r = s.tool("pose_bake", "pose_bake_clearance", hz, ["--bake", "squat,elbowflex:Top", "--out", bk])
    s.check("pose bake reports its rounds and the final pose verdict",
            bool(dig(r, "report", "rounds"))
            and isinstance(dig(r, "report", "poses", "squat", "Top", "triangle_intersections"), int)
            and isinstance(dig(r, "report", "poses", "squat", "Top", "buried"), int))

    # 7. propagate the heels key onto the garment
    kd = s.path("06_keys.blend")
    s.tool("propagate", "propagate_shape_keys", bk, ["--key", "Heels", "--garments", "Top", "--out", kd])
    fk = s.facts(kd)
    heel = dig(fk, "objects", "Top", "keys", "Heels", default={})
    s.check("propagate_shape_keys adds the Heels key to Top", heel.get("max_delta", 0) > 1e-4, str(heel))

    # 8. render sheet + export
    if skip_render:
        print("SKIP  render_fit_sheet (--skip-render)")
    else:
        sheet_dir = s.path("sheet")
        r = s.tool("render_sheet", "render_fit_sheet", kd, ["--out-dir", sheet_dir, "--tag", "smoke",
                                                          "--garments", "Top|Buckle", "--width", "240", "--height", "400"])
        s.check("contact sheet written", os.path.isfile(os.path.join(sheet_dir, "smoke_contact_sheet.png")))
    out_fbx = s.path(os.path.join("export", "ExampleOutfit.fbx"))
    r = s.tool("export", "export_fbx", kd, ["--garments", "Top|Buckle", "--out", out_fbx])
    rep = r["report"] or {}
    s.check("export_fbx re-import count matches", rep.get("verified") is True and os.path.isfile(out_fbx)
            and len(dig(rep, "reimport", "meshes", default={})) == len(rep.get("shipped", {})) == 2,
            "shipped %s, re-imported %s" % (sorted(rep.get("shipped", {})), sorted(dig(rep, "reimport", "meshes", default={}))))

    # 9. compare two exports; find duplicate shells on the base
    early = s.path(os.path.join("export", "Early.fbx"))
    s.tool("export_early", "export_fbx", hz, ["--garments", "Top|Buckle", "--out", early])
    r = s.blender_run("compare_same", os.path.join(FIT, "compare_fbx_meshes.py"), None, NAMES + ["--a", out_fbx, "--b", out_fbx])
    s.check("compare_fbx_meshes: an FBX matches itself", dig(r, "done") is not None and r["rc"] == 0
            and dig(r, "report", "identical") is True, str(r["errors"][:1]))
    r = s.blender_run("compare_diff", os.path.join(FIT, "compare_fbx_meshes.py"), None, NAMES + ["--a", early, "--b", out_fbx])
    s.check("compare_fbx_meshes: a later stage differs on Top", dig(r, "report", "identical") is False
            and "Top" in dig(r, "report", "geometry_diff", default=[]), str(dig(r, "report", "geometry_diff")))
    mtime = os.path.getmtime(base)
    r = s.tool("shells_dry", "find_duplicate_shells", base, [])
    pr = dig(r, "report", "pairs", default=[])
    s.check("find_duplicate_shells finds the one coincident pair (dry run writes nothing)",
            dig(r, "report", "pair_count") == 1 and os.path.getmtime(base) == mtime
            and pr and pr[0]["removed_off_surface_mm"] < pr[0]["kept_off_surface_mm"], str(pr))
    r = s.tool("shells_apply", "find_duplicate_shells", base, ["--apply", "--out", s.path("09_shells.blend")])
    rp = r["report"] or {}
    s.check("find_duplicate_shells --apply deletes the inner shell and keeps the shape keys",
            rp.get("verts_after") == rp.get("verts_before", 0) - 8
            and rp.get("shape_keys_after") == rp.get("shape_keys_before"), str(rp))


def main():
    a = script_args()
    if "--inspect" in a:
        dump_facts()
        return 0
    out = os.path.abspath(a[a.index("--blender-out") + 1]) if "--blender-out" in a else tempfile.mkdtemp(prefix="fit_smoke_")
    blender = a[a.index("--blender") + 1] if "--blender" in a else (
        os.environ.get("AVATAR_PIPELINE_BLENDER_EXE") or (bpy.app.binary_path if bpy is not None else ""))
    if not blender or not os.path.isfile(blender):
        print("FAIL  no Blender executable: pass --blender or set AVATAR_PIPELINE_BLENDER_EXE")
        return 1
    os.makedirs(out, exist_ok=True)
    print("fit smoke: %s\n  out: %s" % (blender, out), flush=True)
    s = Smoke(blender, out)
    try:
        run_smoke(s, "--skip-render" in a)
    except Exception as exc:  # noqa: BLE001 - a crash in the driver is a failure, not a traceback exit
        import traceback
        traceback.print_exc()
        s.check("smoke driver completed", False, "%s: %s" % (type(exc).__name__, exc))
    failed = [r for r in s.results if not r[1]]
    print("\nfit smoke: %d/%d checks passed%s" % (len(s.results) - len(failed), len(s.results),
                                                  "" if not failed else " - FAILED: " + "; ".join(r[0] for r in failed)))
    return 1 if failed or not s.results else 0


if __name__ == "__main__":
    sys.exit(main())
