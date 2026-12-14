# SPDX-License-Identifier: GPL-3.0-or-later
r"""Shared helpers for the per-outfit fit tools in tools/blender/fit/.

Every tool is a headless Blender script:

    blender --background <in.blend> --factory-startup \
        --python tools/blender/fit/<tool>.py -- [args]

Arguments after Blender's ``--`` separator are parsed with argparse. Console
contract (docs/dev/ARCHITECTURE.md):

    [AVATAR_PIPELINE] REPORT <json>   the tool's full report
    [AVATAR_PIPELINE] DONE <json>     {"tool", "out", "files"} on success
    [AVATAR_PIPELINE] ERROR: <msg>    on failure (exit code 1, 2 for bad args)

Mutating tools never write the input .blend unless --save is given; they write
--out <path>.blend instead. Audits and renders are report-only.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _cpu_preview import preview
import fit_help
from fit_provenance import fresh_outputs

from _humanoid import HUMANOID_CANDIDATES, humanoid_candidates

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_ray_tri

PREFIX = "[AVATAR_PIPELINE]"
# graft_outfit.py records the bones it added on the armature object (JSON list), so
# later tools can tell grafted garment chains from base-skeleton bones without
# guessing from the body's vertex groups. Not exported to FBX (no custom props).
GRAFT_PROP = "avatar_pipeline_grafted_bones"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_POSES = os.path.join(HERE, "poses_default.json")

DEFAULT_BODY = "Body"
DEFAULT_ARMATURE = "Armature"
DEFAULT_FACE = "Face"

# Arm/hand bone vocabulary for torso probing (pushout :noarms). Matched as whole
# name tokens, so "Arm" hits Arm_L, LeftUpperArm, upper_arm.L and "Left arm" but
# not "Armature"; side markers (_L/.L/Left/Right) never matter. The shoulder
# (clavicle) bone is deliberately NOT in the default set: it skins the top of the
# shoulder, and cutting those triangles out of the probe surface makes strap
# vertices measure against the neck/chest edge instead (bogus deep readings).
DEFAULT_ARM_PATTERNS = ["Arm", "UpperArm", "LowerArm", "ForeArm", "Elbow", "Wrist", "Hand",
                        "Thumb", "Index", "Middle", "Ring", "Little", "Pinky"]


class PipelineError(Exception):
    """User-facing failure: printed as the ERROR sentinel without a traceback."""


# ---- console contract ---------------------------------------------------------

_source_blend = ""
_last_report = None


def emit_report(report):
    global _last_report
    _last_report = report
    print("%s REPORT %s" % (PREFIX, json.dumps(report)), flush=True)


def write_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "x", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    return path


def finish(tool, report, args=None, out=None, files=None):
    """Print REPORT then DONE; also write the report to --report when given."""
    files = list(files or [])
    path = getattr(args, "report", None) if args is not None else None
    if path:
        files.append(write_json(os.path.abspath(path), report))
    emit_report(report)
    fit_help.record(tool, source=_source_blend, report=report, blender=bpy.app.version_string)
    print("%s DONE %s" % (PREFIX, json.dumps({"tool": tool, "out": out, "files": files})), flush=True)


def run(tool, main):
    """Run a tool's main(); any failure becomes the ERROR sentinel and exit code 1."""
    global _last_report, _source_blend
    _last_report = None
    _source_blend = Path(bpy.data.filepath).stem
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - every crash must reach the sentinel
        if not isinstance(exc, PipelineError) and not hasattr(exc, "anchor"):
            traceback.print_exc()
        fit_help.emit_error(tool, exc, source=_source_blend,
                            report=_last_report, blender=bpy.app.version_string)
        sys.exit(1)


# ---- arguments ----------------------------------------------------------------

class ArgParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        fit_help.emit_error(Path(self.prog).stem, f"{self.prog}: {message}",
                            source=_source_blend, blender=bpy.app.version_string)
        sys.exit(2)


def script_argv():
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def make_parser(tool, description, epilog=None):
    return ArgParser(prog=tool + ".py", description=description, epilog=epilog,
                     formatter_class=argparse.RawDescriptionHelpFormatter)


def parse_args(parser):
    args = parser.parse_args(script_argv())
    out = getattr(args, "out", None)
    sidecar = out + ".graft.json" if out and parser.prog == "graft_outfit.py" else None
    outputs = [out, getattr(args, "report", None), sidecar]
    if getattr(args, "save", False) and parser.prog == "graft_outfit.py":
        outputs.append(bpy.data.filepath + ".graft.json")
    # Existing inputs (including hard links) are protected by exclusive creation.
    for folder in (getattr(args, "render_dir", None), getattr(args, "out_dir", None)):
        if folder and os.path.lexists(folder) and (not Path(folder).is_dir() or any(Path(folder).iterdir())):
            raise PipelineError("use a fresh render directory")
    fresh_outputs([bpy.data.filepath], outputs)
    return args


def add_name_args(parser):
    """--body-mesh/--armature/--face-mesh; every tool accepts all three so the
    orchestrator can pass the profile names uniformly."""
    g = parser.add_argument_group("avatar names (profile blender_body_mesh / blender_armature / blender_face_mesh)")
    g.add_argument("--body-mesh", default=DEFAULT_BODY, help="body mesh object (default: %(default)s)")
    g.add_argument("--armature", default=DEFAULT_ARMATURE, help="armature object (default: %(default)s)")
    g.add_argument("--face-mesh", default=None,
                   help="separate head/face mesh probed together with the body "
                        "(default: 'Face' when present; pass '' for none)")
    return g


def add_output_args(parser):
    g = parser.add_argument_group("output")
    g.add_argument("--out", help="write the result to this .blend (the input file is left untouched)")
    g.add_argument("--save", action="store_true", help="overwrite the input .blend instead of writing --out")
    g.add_argument("--report", help="also write the JSON report to this file")
    return g


def add_report_arg(parser):
    parser.add_argument("--report", help="also write the JSON report to this file")


def add_garment_args(parser, default_note):
    g = parser.add_argument_group("garment selection (%s)" % default_note)
    g.add_argument("--garments", action="append", default=[], metavar='"A|B"',
                   help="exact mesh names, '|'-separated (repeatable)")
    g.add_argument("--garment-prefix", action="append", default=[], metavar="PREFIX",
                   help="every mesh whose name starts with PREFIX (repeatable)")
    g.add_argument("--exclude", action="append", default=[], metavar='"A|B"',
                   help="mesh names to leave out, e.g. base hair or ears (repeatable)")
    return g


def add_heels_arg(parser, help_text):
    parser.add_argument("--heels-key", default=None, metavar="KEY", help=help_text)


def split_list(values):
    """Repeatable '|'-separated name lists -> ordered unique names."""
    out = []
    for v in values or []:
        for part in v.split("|"):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def parse_pairs(values, flag):
    """Repeatable 'A=B' lists separated by '|' or ',' -> {A: B}."""
    out = {}
    for v in values or []:
        for part in re.split(r"[|,]", v):
            if not part.strip():
                continue
            if "=" not in part:
                raise PipelineError("%s expects NAME=NAME pairs, got '%s'" % (flag, part.strip()))
            a, b = part.split("=", 1)
            out[a.strip()] = b.strip()
    return out


def load_json_arg(value, flag):
    """A JSON file path or an inline JSON object/array string."""
    if value is None:
        return None
    v = value.strip()
    try:
        if v.startswith("{") or v.startswith("["):
            return json.loads(v)
        with open(os.path.abspath(v), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as exc:
        raise PipelineError("%s: cannot read JSON from '%s' (%s)" % (flag, value, exc))


# ---- output .blend --------------------------------------------------------------

def check_output(args):
    """Resolve where a mutating tool may write. Called before any work."""
    src = bpy.data.filepath
    if args.save and args.out:
        raise PipelineError("pass either --out or --save, not both")
    if args.save:
        if not src:
            raise PipelineError("--save needs an input .blend (none was opened)")
        return src
    if not args.out:
        raise PipelineError("no output given: pass --out <path>.blend (or --save to overwrite the input .blend)")
    out = os.path.abspath(args.out)
    if not out.lower().endswith(".blend"):
        raise PipelineError("--out must be a .blend path: %s" % out)
    if src and os.path.normcase(out) == os.path.normcase(os.path.abspath(src)):
        raise PipelineError("--out is the input file; pass --save to overwrite it on purpose")
    return out


def save_blend(path):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    ensure_object_mode()
    if bpy.data.filepath and Path(bpy.data.filepath).resolve() == Path(path).resolve():
        # Only the explicit --save route reaches the current file.
        result = bpy.ops.wm.save_mainfile()
        if "FINISHED" not in result:
            raise PipelineError("Blender did not finish saving the checkpoint")
    else:
        from fit_provenance import promote
        import uuid
        dest = Path(path)
        temp = dest.with_name("." + uuid.uuid4().hex + ".blend")
        result = bpy.ops.wm.save_as_mainfile(filepath=str(temp), copy=True)
        if "FINISHED" not in result or not temp.is_file() or not temp.stat().st_size:
            raise PipelineError("Blender did not finish saving the checkpoint")
        promote(temp, dest)
    return path


def ensure_object_mode():
    # a .blend saved in edit mode reopens in edit mode, and edit-mode data
    # overwrites scripted mesh edits when the mode is left
    ob = bpy.context.view_layer.objects.active
    if ob is not None and ob.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")


# ---- objects, bones, garments ----------------------------------------------------

def _candidates_msg(kind):
    names = sorted(o.name for o in bpy.data.objects if kind is None or o.type == kind)
    label = (kind or "").lower() or "all"
    if not names:
        return "no %s objects in this file" % label
    shown = ", ".join(names[:40]) + (" ..." if len(names) > 40 else "")
    return "%s objects in this file: %s" % (label, shown)


def find_object(name, kind=None):
    o = bpy.data.objects.get(name)
    if o is None:
        # vendor FBX object names often carry trailing spaces
        o = next((x for x in bpy.data.objects if x.name.strip() == name.strip()), None)
    if o is not None and kind and o.type != kind:
        return None
    return o


def get_object(name, kind, what):
    o = bpy.data.objects.get(name) or next(
        (x for x in bpy.data.objects if x.name.strip() == name.strip()), None)
    if o is None:
        raise PipelineError("%s '%s' not found; %s" % (what, name, _candidates_msg(kind)))
    if kind and o.type != kind:
        raise PipelineError("%s '%s' is a %s, not a %s; %s" % (what, name, o.type, kind, _candidates_msg(kind)))
    return o


def add_collision_args(parser):
    parser.add_argument("--collision-mesh", action="append", default=[], metavar="NAME",
                        help="additional collision surface (repeatable)")


def collision_objects(args):
    items = [get_body(args), get_face(args)]
    items.extend(get_object(n, "MESH", "--collision-mesh") for n in args.collision_mesh)
    return list(dict.fromkeys(o for o in items if o is not None))


def collision_surface(objects):
    tree, verts, _, tris = surface(objects)
    if not tris:
        raise PipelineError("the evaluated collision surface has no triangles")
    return tree, verts, tris


def get_body(args):
    return get_object(args.body_mesh, "MESH", "body mesh (--body-mesh)")


def get_armature(args):
    return get_object(args.armature, "ARMATURE", "armature (--armature)")


def get_face(args):
    """The optional separate head mesh. Many bases have none."""
    if args.face_mesh == "":
        return None
    if args.face_mesh is None:
        return find_object(DEFAULT_FACE, "MESH")
    return get_object(args.face_mesh, "MESH", "face mesh (--face-mesh)")


def require_bone(arm, name, what):
    b = arm.data.bones.get(name)
    if b is not None:
        return b
    toks = set(name_tokens(name))
    near = [x.name for x in arm.data.bones if toks & set(name_tokens(x.name))][:15]
    hint = ("; similar bones: " + ", ".join(near)) if near else (
        "; bones: " + ", ".join(x.name for x in list(arm.data.bones)[:30]))
    raise PipelineError("%s '%s' is not a bone of armature '%s'%s" % (what, name, arm.name, hint))


def require_shape_key(obj, key, flag):
    sk = obj.data.shape_keys
    if sk is None or key not in sk.key_blocks:
        have = [k.name for k in sk.key_blocks] if sk else []
        raise PipelineError("%s '%s' is not a shape key of '%s'; its keys: %s"
                            % (flag, key, obj.name, ", ".join(have[:40]) or "none"))
    return sk.key_blocks[key]


def select_garments(args, skip=(), default_all=False):
    """Meshes chosen by --garments/--garment-prefix minus --exclude and `skip`.
    With no selection: every other mesh when default_all, else an error."""
    names = split_list(args.garments)
    prefixes = tuple(p for p in (args.garment_prefix or []) if p)
    exclude = set(split_list(args.exclude)) | {o.name for o in skip if o is not None}
    picked = []
    for n in names:
        o = get_object(n, "MESH", "garment")
        if o.name not in exclude and o not in picked:
            picked.append(o)
    if prefixes:
        hits = sorted((o for o in bpy.data.objects if o.type == "MESH" and o.name.startswith(prefixes)
                       and o.name not in exclude), key=lambda o: o.name)
        if not hits:
            raise PipelineError("no mesh name starts with %s; %s" % (list(prefixes), _candidates_msg("MESH")))
        picked += [o for o in hits if o not in picked]
    if not names and not prefixes:
        if not default_all:
            raise PipelineError('no garments selected: pass --garments "A|B" or --garment-prefix P; %s'
                                % _candidates_msg("MESH"))
        picked = sorted((o for o in bpy.data.objects if o.type == "MESH" and o.name not in exclude),
                        key=lambda o: o.name)
    return picked


# ---- base skeleton vs grafted chains -----------------------------------------------

def base_bone_names(path, arm_name):
    """Bone names of the untouched base: a .blend (armature `arm_name`) or a JSON list."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise PipelineError("--base-bones file not found: %s" % path)
    if path.lower().endswith(".json"):
        data = load_json_arg(path, "--base-bones")
        names = data.get("bones") if isinstance(data, dict) else data
        if not isinstance(names, list):
            raise PipelineError("--base-bones JSON must be a list of bone names (or {\"bones\": [...]})")
        return set(names)
    if bpy.data.filepath and os.path.normcase(path) == os.path.normcase(os.path.abspath(bpy.data.filepath)):
        raise PipelineError("--base-bones is the open file itself; point it at the untouched base .blend")
    with bpy.data.libraries.load(path, link=True) as (data_from, data_to):
        if arm_name not in data_from.objects:
            raise PipelineError("--base-bones %s has no object '%s'; objects: %s"
                                % (path, arm_name, ", ".join(sorted(data_from.objects)[:40])))
        data_to.objects = [arm_name]
    ob = data_to.objects[0]
    try:
        if ob is None or ob.type != "ARMATURE":
            raise PipelineError("--base-bones: '%s' in %s is not an armature" % (arm_name, path))
        return {b.name for b in ob.data.bones}
    finally:
        if ob is not None and ob.library is not None:
            bpy.data.libraries.remove(ob.library)


def record_grafted_bones(arm, names):
    """Add `names` to the armature's grafted-bone record (union with earlier grafts)."""
    have = grafted_bones(arm) or set()
    arm[GRAFT_PROP] = json.dumps(sorted(have | set(names)))


def grafted_bones(arm):
    """Bones graft_outfit.py added to this armature, or None when it has no record."""
    raw = arm.get(GRAFT_PROP) if arm is not None else None
    if raw is None:
        return None
    try:
        names = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return {n for n in names if n in arm.data.bones}


def garment_chain_bones(arm, base_bones_arg=None):
    """(bones that belong to garment chains, source). Garment chains are the bones
    grafted onto the base: from --base-bones (armature minus the base skeleton),
    else the graft record on the armature. None when neither is available."""
    if arm is None:
        return None, "none"
    if base_bones_arg:
        base = base_bone_names(base_bones_arg, arm.name)
        return {b.name for b in arm.data.bones} - base, "base_bones"
    rec = grafted_bones(arm)
    if rec is not None:
        return rec, "graft_record"
    return None, "none"


# ---- geometry helpers --------------------------------------------------------------

def world_geometry(obj):
    """(verts, vertex normals, triangles) of the evaluated mesh in world space."""
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = bpy.data.meshes.new_from_object(evaluated)
    try:
        me.calc_loop_triangles()
        mw = evaluated.matrix_world
        m3 = mw.to_3x3()
        verts = [mw @ v.co for v in me.vertices]
        nrm = [(m3 @ v.normal).normalized() for v in me.vertices]
        tris = [tuple(t.vertices) for t in me.loop_triangles]
    finally:
        bpy.data.meshes.remove(me)
    return verts, nrm, tris


def surface(objs):
    """Combined world-space surface of several meshes: (bvh, verts, normals, tris)."""
    verts, nrm, tris = [], [], []
    for o in objs:
        if o is None:
            continue
        v, n, t = world_geometry(o)
        off = len(verts)
        verts += v
        nrm += n
        tris += [tuple(i + off for i in tri) for tri in t]
    return BVHTree.FromPolygons(verts, tris), verts, nrm, tris


def triangle_crossings(one, other):
    """Count triangle pairs that cross; exclude coplanar and endpoint-only contact."""
    def edge_crosses(first, second):
        for i, start in enumerate(first):
            edge = first[(i + 1) % 3] - start
            length_sq = edge.length_squared
            if length_sq < 1e-14:
                continue
            hit = intersect_ray_tri(*second, edge, start, True)
            if hit is not None and 1e-6 < (hit - start).dot(edge) / length_sq < 1 - 1e-6:
                return True
        return False

    tree_a, verts_a, tris_a = one
    tree_b, verts_b, tris_b = other
    count = 0
    for i, j in tree_a.overlap(tree_b):
        a = [verts_a[k] for k in tris_a[i]]
        b = [verts_b[k] for k in tris_b[j]]
        if edge_crosses(a, b) or edge_crosses(b, a):
            count += 1
    return count


def signed_offset(bvh, verts, nrm, tris, p, radius=1.0):
    """(signed distance along the surface normal, distance, tri index) of p, or None."""
    co, _n, ti, d = bvh.find_nearest(p, radius)
    if co is None:
        return None
    vi = min(tris[ti], key=lambda k: (verts[k] - co).length)
    return (p - co).dot(nrm[vi]), d, ti


def bary(p, a, b, c):
    """Barycentric weights of p (on or near triangle abc); degenerate -> nearest corner."""
    v0, v1, v2 = b - a, c - a, p - a
    d00, d01, d11 = v0.dot(v0), v0.dot(v1), v1.dot(v1)
    d20, d21 = v2.dot(v0), v2.dot(v1)
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-18:
        ds = [(p - a).length, (p - b).length, (p - c).length]
        k = ds.index(min(ds))
        return tuple(1.0 if j == k else 0.0 for j in range(3))
    v = max(0.0, (d11 * d20 - d01 * d21) / den)
    w = max(0.0, (d00 * d21 - d01 * d20) / den)
    s = v + w
    if s > 1.0:
        v, w = v / s, w / s
    return (1.0 - v - w, v, w)


def dominant_groups(obj):
    """Per vertex: name of its heaviest vertex group ('<none>' when unweighted)."""
    gn = {g.index: g.name for g in obj.vertex_groups}
    out = []
    for v in obj.data.vertices:
        best, bw = "<none>", 0.0
        for g in v.groups:
            if g.weight > bw:
                best, bw = gn.get(g.group, "?"), g.weight
        out.append(best)
    return out


def write_mesh_positions(obj, local_deltas):
    """Add per-vertex LOCAL deltas to the basis and every shape key (keys store absolute
    coordinates, so they move with the basis), then mirror the reference key into the
    mesh vertices: tools that read .co would otherwise see the stale shape."""
    me = obj.data
    if me.shape_keys:
        for kb in me.shape_keys.key_blocks:
            for i, d in enumerate(local_deltas):
                if d is not None:
                    kb.data[i].co += d
        ref = me.shape_keys.reference_key.data
        for i in range(len(me.vertices)):
            me.vertices[i].co = ref[i].co
    else:
        for i, d in enumerate(local_deltas):
            if d is not None:
                me.vertices[i].co += d
    me.update()


def median(vals):
    s = sorted(vals)
    return s[len(s) // 2] if s else 0.0


def pctl(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * q))] if sorted_vals else 0.0


# ---- FBX import and name pairing ----------------------------------------------------

def import_fbx_objects(path):
    """Import an FBX into the open file; returns the new objects."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise PipelineError("FBX not found: %s" % path)
    ensure_object_mode()
    pre = set(bpy.data.objects)
    # right after a file load the importer's internal mode_set fails its poll
    # without an active object
    anchor = next((o for o in bpy.data.objects if o.type in ("ARMATURE", "MESH")), None)
    if anchor is not None:
        bpy.context.view_layer.objects.active = anchor
        bpy.context.view_layer.update()
    res = bpy.ops.import_scene.fbx(filepath=path)
    if "FINISHED" not in res:
        raise PipelineError("FBX import did not finish (%s): %s" % (res, path))
    return [o for o in bpy.data.objects if o not in pre]


def remove_objects(objs):
    """Remove objects; duplicates and already-removed objects are skipped."""
    for o in list(objs):
        try:
            if o is not None and bpy.data.objects.get(o.name) == o:
                bpy.data.objects.remove(o, do_unlink=True)
        except ReferenceError:
            continue


def link_for_eval(objs):
    """Objects appended from another .blend are in no scene, and their matrix_world is
    not evaluated (it reads as identity): link them (and their parents) to the scene
    and update. Returns every object linked here, for remove_objects()."""
    linked = []
    coll = bpy.context.scene.collection
    for o in objs:
        while o is not None:
            if o not in linked and not o.users_collection:
                coll.objects.link(o)
                linked.append(o)
            o = o.parent
    bpy.context.view_layer.update()
    return linked


def norm_name(n):
    """Strip Blender's .001 collision suffix and the stray spaces vendor names carry."""
    return re.sub(r"\.\d{3}$", "", n or "").strip()


def canon_name(n, strip_tokens=()):
    n = norm_name(n).lower()
    for t in strip_tokens:
        if t:
            n = n.replace(t.lower(), "")
    return re.sub(r"[^a-z0-9]", "", n)


def pair_meshes(ours, theirs, strip_tokens=()):
    """[(our_obj, their_obj)] paired by exact normalised name, else by a canonical name
    (lowercase alphanumerics, minus strip_tokens) ONLY when it is unique on both sides:
    a loose fallback on a multi-piece set would pair the wrong meshes silently."""
    by_name = {}
    our_names = {}
    for o in theirs:
        by_name.setdefault(norm_name(o.name), []).append(o)
    for o in ours:
        our_names.setdefault(norm_name(o.name), []).append(o)
    pairs, used = [], set()
    rest = []
    for o in ours:
        key = norm_name(o.name)
        hits = by_name.get(key, [])
        if len(hits) == 1 and len(our_names[key]) == 1:
            t = hits[0]
            pairs.append((o, t))
            used.add(t.name)
        else:
            rest.append(o)
    if rest:
        oc, tc = {}, {}
        for o in ours:
            oc.setdefault(canon_name(o.name, strip_tokens), []).append(o)
        for t in theirs:
            if t.name not in used:
                tc.setdefault(canon_name(t.name, strip_tokens), []).append(t)
        for o in rest:
            c = canon_name(o.name, strip_tokens)
            if len(oc.get(c, [])) == 1 and len(tc.get(c, [])) == 1:
                pairs.append((o, tc[c][0]))
                used.add(tc[c][0].name)
    return pairs


# ---- bone-name vocabulary ---------------------------------------------------------

_SPLIT = re.compile(r"[\s_.:\-]+")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def name_tokens(name):
    """'LeftUpperArm' -> [left, upper, arm]; 'Thigh Jiggle_L.1' -> [thigh, jiggle, l, 1]."""
    toks = []
    for part in _SPLIT.split(name or ""):
        toks.extend(t.lower() for t in _CAMEL.findall(part))
    return toks


def side_of_name(name):
    """'L', 'R' or 'M' from _L / .L / L_ / Left / Right side markers."""
    toks = set(name_tokens(name))
    left = bool(toks & {"l", "left"})
    right = bool(toks & {"r", "right"})
    if left and not right:
        return "L"
    if right and not left:
        return "R"
    return "M"


def compile_patterns(patterns):
    out = []
    for p in patterns:
        if any(c in p for c in "*?["):
            out.append(("glob", p.lower()))
        else:
            out.append(("tokens", name_tokens(p)))
    return out


def name_matches(name, compiled):
    """Token-sequence match ('UpperArm' matches 'LeftUpperArm'), or fnmatch for globs."""
    toks = None
    for kind, pat in compiled:
        if kind == "glob":
            if fnmatch.fnmatchcase(name.lower(), pat):
                return True
            continue
        if toks is None:
            toks = name_tokens(name)
        n = len(pat)
        if n and any(toks[i:i + n] == pat for i in range(len(toks) - n + 1)):
            return True
    return False


def resolve_bone(arm, role, bone_map=None):
    """Bone for a humanoid role (or a literal bone name): map first, then candidates."""
    by_lower = {b.name.lower(): b.name for b in arm.data.bones}
    if bone_map and role in bone_map:
        v = bone_map[role]
        cands = v if isinstance(v, list) else [v]
    else:
        cands = [role] + humanoid_candidates(role)
    for c in cands:
        hit = by_lower.get(str(c).lower())
        if hit:
            return hit
    return None


def resolve_bone_arg(arm, value, role, flag):
    """An explicit --x-bone value must exist; a missing one resolves through the role."""
    if value:
        return require_bone(arm, value, flag).name
    hit = resolve_bone(arm, role)
    if hit is None:
        raise PipelineError("could not find the %s bone of '%s' (tried %s); pass %s"
                            % (role, arm.name, ", ".join(humanoid_candidates(role)), flag))
    return hit


# ---- poses ------------------------------------------------------------------------

def load_poses(arm, poses_arg, bone_map_arg, only=None):
    """{pose: {bone_name: rotation}} from a roles-based pose JSON. A rotation is either
    [x, y, z] Euler degrees in the bone's LOCAL space (depends on the rig's bone
    rolls), or {"axis": [x, y, z], "deg": d}: d degrees about a WORLD axis (Z up,
    avatar facing -Y, its left side at +X), converted into each bone's own frame, so
    one file bends every rig the same way whatever its bone rolls."""
    path = poses_arg or DEFAULT_POSES
    data = load_json_arg(path, "--poses") or {}
    poses = data.get("poses")
    if not isinstance(poses, dict) or not poses:
        raise PipelineError("--poses %s has no 'poses' object" % path)
    bone_map = dict(data.get("bone_map") or {})
    bone_map.update(load_json_arg(bone_map_arg, "--bone-map") or {})
    wanted = list(only or poses.keys())
    unknown = [p for p in wanted if p not in poses]
    if unknown:
        raise PipelineError("unknown pose(s) %s; %s defines: %s" % (unknown, path, ", ".join(poses)))
    resolved, missing, used_map = {}, {}, {}
    for pname in wanted:
        resolved[pname] = {}
        for role, rot in poses[pname].items():
            if isinstance(rot, dict):
                ax = rot.get("axis")
                if not (isinstance(ax, list) and len(ax) == 3) or "deg" not in rot:
                    raise PipelineError("pose '%s' role '%s' needs {\"axis\": [x, y, z], \"deg\": d}"
                                        % (pname, role))
                value = {"axis": tuple(float(a) for a in ax), "deg": float(rot["deg"])}
            elif isinstance(rot, list) and len(rot) == 3:
                value = tuple(float(a) for a in rot)
            else:
                raise PipelineError("pose '%s' role '%s' needs [x, y, z] degrees or {axis, deg}" % (pname, role))
            bn = resolve_bone(arm, role, bone_map)
            if bn is None:
                missing.setdefault(pname, []).append(role)
                continue
            used_map[role] = bn
            resolved[pname][bn] = value
    if missing:
        raise PipelineError("pose roles with no matching bone in '%s': %s; map them with "
                            "--bone-map '{\"LeftUpperLeg\": \"<bone>\"}'" % (arm.name, missing))
    return resolved, used_map


class PoseState:
    """Poses an armature by per-bone Euler rotations and restores it afterwards."""

    def __init__(self, arm):
        self.arm = arm
        self.pose_position = arm.data.pose_position
        self.saved = [(pb, pb.rotation_mode, pb.rotation_quaternion.copy(), pb.rotation_euler.copy(),
                       tuple(pb.rotation_axis_angle)) for pb in arm.pose.bones]
        arm.data.pose_position = "POSE"  # a rest-position toggle would silently ignore every pose

    def clear(self):
        for pb in self.arm.pose.bones:
            pb.rotation_mode = "XYZ"
            pb.rotation_euler = (0.0, 0.0, 0.0)
            pb.rotation_quaternion = Quaternion()
        bpy.context.view_layer.update()

    def apply(self, spec):
        self.clear()
        w3 = self.arm.matrix_world.to_3x3()
        for bn, rot in spec.items():
            pb = self.arm.pose.bones[bn]
            if isinstance(rot, dict):
                # world axis -> this bone's rest frame (rest frames move with the parent
                # chain, so a child hinge still bends about its own axis)
                local = (w3 @ pb.bone.matrix_local.to_3x3()).inverted() @ Vector(rot["axis"])
                pb.rotation_mode = "QUATERNION"
                pb.rotation_quaternion = Quaternion(local.normalized(), math.radians(rot["deg"]))
            else:
                pb.rotation_euler = Euler(tuple(math.radians(a) for a in rot))
        bpy.context.view_layer.update()

    def achieved(self, spec):
        """Measure rest-to-posed rotation relative to the parent and world tail travel."""
        out = {}
        mw = self.arm.matrix_world
        for bn in spec:
            pb = self.arm.pose.bones[bn]
            rest_t, pose_t = mw @ pb.bone.tail_local, mw @ pb.tail
            rest, posed = pb.bone.matrix_local, pb.matrix
            if pb.parent:
                rest = pb.parent.bone.matrix_local.inverted_safe() @ rest
                posed = pb.parent.matrix.inverted_safe() @ posed
            delta = rest.to_quaternion().rotation_difference(posed.to_quaternion())
            angle = math.degrees(delta.angle)
            ang = min(angle, 360.0 - angle)
            out[bn] = {"deg": round(ang, 2), "tail_shift": [round(c, 4) for c in (pose_t - rest_t)]}
        return out

    def restore(self):
        for pb, mode, q, e, aa in self.saved:
            pb.rotation_mode = mode
            pb.rotation_quaternion = q
            pb.rotation_euler = e
            pb.rotation_axis_angle = aa
        self.arm.data.pose_position = self.pose_position
        bpy.context.view_layer.update()


class RestPose:
    """Evaluate meshes at the armature's rest pose. Garments are measured from
    raw rest coordinates. A body left posed can produce misleading burial counts."""

    def __init__(self, arm):
        self.arm = arm
        self.prev = None

    def __enter__(self):
        if self.arm is not None:
            self.prev = self.arm.data.pose_position
            self.arm.data.pose_position = "REST"
            bpy.context.view_layer.update()
        return self

    def __exit__(self, *exc):
        if self.arm is not None:
            self.arm.data.pose_position = self.prev
            bpy.context.view_layer.update()
        return False


# ---- mesh helpers -------------------------------------------------------------------

def set_shape_key(objs, key, value):
    """Set `key` on every object that has it; returns what restore_values() needs."""
    saved = []
    if not key:
        return saved
    for o in objs:
        sk = o.data.shape_keys if (o is not None and o.type == "MESH") else None
        kb = sk.key_blocks.get(key) if sk else None
        if kb is not None:
            saved.append((kb, kb.value))
            kb.value = value
    bpy.context.view_layer.update()
    return saved


def restore_values(saved):
    for kb, v in saved:
        kb.value = v
    bpy.context.view_layer.update()


def evaluated_mesh_copy(obj):
    """Stand-alone copy of the evaluated mesh (modifiers + shape keys); remove it after use."""
    dg = bpy.context.evaluated_depsgraph_get()
    return bpy.data.meshes.new_from_object(obj.evaluated_get(dg))


def mesh_adjacency(me):
    adj = [[] for _ in range(len(me.vertices))]
    for e in me.edges:
        a, b = e.vertices
        adj[a].append(b)
        adj[b].append(a)
    return adj


def world_bounds(objs):
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for o in objs:
        mw = o.matrix_world
        for v in o.data.vertices:
            w = mw @ v.co
            for k in range(3):
                if w[k] < lo[k]:
                    lo[k] = w[k]
                if w[k] > hi[k]:
                    hi[k] = w[k]
    return Vector(lo), Vector(hi)


def mm(x):
    return round(x * 1000.0, 1)


def unhide(obj):
    """Hidden objects silently ignore select_set in background mode; returns a restore tuple."""
    state = (obj, obj.hide_get(), obj.hide_viewport)
    obj.hide_viewport = False
    obj.hide_set(False)
    return state


def rehide(state):
    obj, hidden, hide_viewport = state
    obj.hide_set(hidden)
    obj.hide_viewport = hide_viewport


def parent_keep_world(obj, arm):
    """Parent to the armature without moving the object (a plain `obj.parent = arm`
    re-applies the armature's own rotation/scale on imported rigs). Object-type
    parenting only: the Armature modifier does the deforming."""
    mw = obj.matrix_world.copy()
    obj.parent = arm
    obj.parent_type = "OBJECT"
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_world = mw


def bind_to_armature(obj, arm):
    """Exactly one Armature modifier pointing at `arm` (vendor leftovers whose object
    is None still export as phantom skin clusters), parented keeping world."""
    for mod in list(obj.modifiers):
        if mod.type == "ARMATURE":
            obj.modifiers.remove(mod)
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    parent_keep_world(obj, arm)


# ---- rendering ------------------------------------------------------------------------

def use_eevee(scene):
    """EEVEE's engine id is BLENDER_EEVEE_NEXT on 4.2-4.5 and BLENDER_EEVEE again on 5.x."""
    for ident in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            scene.render.engine = ident
            return ident
        except TypeError:
            continue
    raise PipelineError("no EEVEE render engine in this Blender build")


def add_camera(scene, name, lens):
    cd = bpy.data.cameras.new(name)
    cam = bpy.data.objects.new(name, cd)
    scene.collection.objects.link(cam)
    scene.camera = cam
    cd.lens = lens
    return cam


def aim_camera(cam, target, yaw_deg, dist):
    """Yaw 0 looks at the avatar's front (Blender avatars face -Y), 180 at its back."""
    yaw = math.radians(yaw_deg)
    cam.location = target + Vector((math.sin(yaw) * dist, -math.cos(yaw) * dist, 0.0))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
