# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the automatic fit's signed rest clipping check on a saved Blender file."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C
import _rest_clipping as clipping

TOOL = "audit_rest_clipping"


def main():
    parser = C.make_parser(TOOL, __doc__)
    C.add_name_args(parser)
    C.add_collision_args(parser)
    parser.add_argument("--accept", metavar="NAME=REASON", action="append", default=[])
    C.add_garment_args(parser, "at least one garment mesh")
    C.add_report_arg(parser)
    parser.add_argument("--allow-burial", metavar="NAME=REASON", action="append", default=[])
    args = C.parse_args(parser)
    surfaces = C.collision_objects(args)
    garments = C.select_garments(args, skip=surfaces)
    armature = C.get_armature(args)
    reports = clipping.measure(surfaces[0], garments, armature=armature, extra=surfaces[1:])
    report = {"clipping_report": reports}
    try:
        clipping.enforce(reports, "the opened blend", overrides=args.allow_burial, accept=args.accept)
    except clipping.ClippingRejected:
        report["verdict"] = ("REJECT" if any(r.get("verdict") == "REJECT" for r in reports) else "REVIEW")
        if args.report:
            C.write_json(args.report, report)
        C.emit_report(report)
        raise
    report["verdict"] = max((r["verdict"] for r in reports), key=["PASS", "REVIEW", "REJECT"].index)
    C.finish(TOOL, report, args)


if __name__ == "__main__":
    C.run(TOOL, main)
