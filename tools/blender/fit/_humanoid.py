# SPDX-License-Identifier: GPL-3.0-or-later
"""Humanoid naming conventions and shared scale anchors."""

import re
from itertools import combinations
from statistics import median


# Humanoid role -> candidate bone names (first match wins, case-insensitive).
# Roles follow Unity's HumanBodyBones names. Override any of them with
# --bone-map '{"LeftUpperLeg": "MyThigh_L"}'.
HUMANOID_CANDIDATES = {
    "Hips": ["Hips", "Pelvis", "J_Bip_C_Hips", "mixamorig:Hips"],
    "Spine": ["Spine", "J_Bip_C_Spine", "mixamorig:Spine"],
    "Chest": ["Chest", "Spine1", "Spine.001", "J_Bip_C_Chest", "mixamorig:Spine1"],
    "UpperChest": ["UpperChest", "Upper Chest", "Spine2", "Spine.002", "J_Bip_C_UpperChest", "mixamorig:Spine2"],
    "Neck": ["Neck", "J_Bip_C_Neck", "mixamorig:Neck"],
    "Head": ["Head", "J_Bip_C_Head", "mixamorig:Head"],
}
_SIDED_CANDIDATES = {
    "Shoulder": ["Shoulder_{S}", "Shoulder.{S}", "{Side}Shoulder", "{Side} shoulder", "Clavicle_{S}",
                 "J_Bip_{S}_Shoulder", "mixamorig:{Side}Shoulder"],
    "UpperArm": ["Arm_{S}", "UpperArm_{S}", "UpperArm.{S}", "Upper_Arm_{S}", "upper_arm.{S}", "{Side}UpperArm",
                 "{Side} arm", "J_Bip_{S}_UpperArm", "mixamorig:{Side}Arm", "{Side}Arm"],
    "LowerArm": ["Elbow_{S}", "LowerArm_{S}", "LowerArm.{S}", "Lower_Arm_{S}", "ForeArm_{S}", "forearm.{S}",
                 "{Side}LowerArm", "{Side} elbow", "J_Bip_{S}_LowerArm", "mixamorig:{Side}ForeArm", "{Side}ForeArm"],
    "Hand": ["Wrist_{S}", "Hand_{S}", "Hand.{S}", "{Side}Hand", "{Side} wrist", "J_Bip_{S}_Hand",
             "mixamorig:{Side}Hand"],
    "UpperLeg": ["Leg_{S}", "UpperLeg_{S}", "UpperLeg.{S}", "Upper_Leg_{S}", "Thigh_{S}", "thigh.{S}",
                 "{Side}UpperLeg", "{Side} leg", "J_Bip_{S}_UpperLeg", "mixamorig:{Side}UpLeg", "{Side}UpLeg"],
    "LowerLeg": ["Knee_{S}", "LowerLeg_{S}", "LowerLeg.{S}", "Lower_Leg_{S}", "Shin_{S}", "shin.{S}", "Calf_{S}",
                 "{Side}LowerLeg", "{Side} knee", "J_Bip_{S}_LowerLeg", "mixamorig:{Side}Leg", "{Side}Leg"],
    "Foot": ["Foot_{S}", "Ankle_{S}", "Foot.{S}", "{Side}Foot", "{Side} ankle", "J_Bip_{S}_Foot",
             "mixamorig:{Side}Foot"],
    "Toes": ["Toe_{S}", "Toes_{S}", "Toe.{S}", "{Side}Toes", "{Side} toe", "{Side}ToeBase", "J_Bip_{S}_ToeBase",
             "mixamorig:{Side}ToeBase"],
}


def humanoid_candidates(role):
    if role in HUMANOID_CANDIDATES:
        return HUMANOID_CANDIDATES[role]
    for side, s in (("Left", "L"), ("Right", "R")):
        rest = role[len(side):]
        if role.startswith(side) and rest in _SIDED_CANDIDATES:
            return [t.format(Side=side, S=s) for t in _SIDED_CANDIDATES[rest]]
    return []


SIDES = ("Left", "Right")
PROBE_ROLES = tuple(HUMANOID_CANDIDATES) + tuple(side + role for role in _SIDED_CANDIDATES for side in SIDES)
TORSO_SPANS = (("Hips", "Spine"), ("Spine", "Chest"), ("Chest", "UpperChest"),
               ("Chest", "Neck"), ("Neck", "Head"))
LIMB_SPANS = tuple(
    (side + first, side + second)
    for side in SIDES
    for first, second in (("Shoulder", "UpperArm"), ("UpperArm", "LowerArm"),
                          ("LowerArm", "Hand"), ("UpperLeg", "LowerLeg"),
                          ("LowerLeg", "Foot"), ("Foot", "Toes"))
)


def _name_key(name):
    name = name.rsplit(":", 1)[-1]
    side = re.match(r"^(Left|Right|[LR][_. -])", name, re.I)
    if side:
        token = side.group(0)
        name = name[len(token):] + token[0]
    side = re.search(r"(Left|Right)$", name, re.I)
    if side:
        name = name[:side.start()] + side.group(0)[0]
    return re.sub(r"[^a-z0-9]", "", name.lower())


def probe_anchors(names):
    """Resolve strict humanoid aliases once per rig; never reuse a bone for two roles."""
    names = tuple(names)
    by_key = {}
    for name in names:
        by_key.setdefault(_name_key(name), []).append(name)
    found = {}
    used = set()
    for role in PROBE_ROLES:
        candidates = [role] + humanoid_candidates(role)
        # A suffixed Leg typically means thigh when Knee is also present.
        # With both an explicit UpperLeg and a Leg, Leg can denote the shin.
        # Prefer explicit UpperLeg/Thigh names before treating Leg as thigh.
        side = next((side for side in SIDES if role.startswith(side)), None)
        if side and role == side + "UpperLeg":
            leg = _name_key(side + "Leg")
            explicit = [name for name in candidates if _name_key(name) != leg]
            if not any(_name_key(name) in by_key for name in explicit):
                explicit.extend([f"Leg_{side[0]}", f"Leg.{side[0]}"])
            candidates = explicit
        for candidate in candidates:
            hits = [name for name in by_key.get(_name_key(candidate), ()) if name not in used]
            exact = [name for name in hits if name.casefold() == candidate.casefold()]
            match = exact if exact else hits
            if len(match) == 1:
                found[role] = match[0]
                used.add(match[0])
                break
    return found


def probe_scale(base, vendor):
    """Return (method, scale, usable spans) for matching world-space head positions."""
    def length(points, a, b):
        return sum((x - y) ** 2 for x, y in zip(points[a], points[b])) ** 0.5

    def measure(pairs):
        measured = []
        for a, b in pairs:
            if a in base and b in base and a in vendor and b in vendor:
                bl, vl = length(base, a, b), length(vendor, a, b)
                if min(bl, vl) > 1e-6:
                    measured.append((a, b, bl, vl))
        return measured

    spans = measure([("Hips", "Head")])
    method = "hips_head"
    if not spans:
        spans = measure(TORSO_SPANS + LIMB_SPANS)
        method = "median_torso_limb_spans"
    if not spans:
        shared = sorted(base.keys() & vendor.keys())
        candidates = measure(combinations(shared, 2))
        spans = [max(candidates, key=lambda pair: min(pair[2:]))] if candidates else []
        method = "widest_shared_span"
    if not spans:
        return None, None, []
    return method, median(bl / vl for _, _, bl, vl in spans), spans
