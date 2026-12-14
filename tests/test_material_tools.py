# SPDX-License-Identifier: GPL-3.0-or-later
"""Material helper modules: streaming mipmaps, material texture dependencies and the
colorway sheet stitcher (plus its seam with ColorwaySheet.cs). Synthetic fixtures only.

Run:  python -m unittest tests.test_material_tools -v   (from the repo root)
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from helpers import HermeticTestCase, REPO_ROOT, captured_stdout, make_profile, run_cli, write

from orchestrator import colorway_sheet, material_deps, streaming_mips

SHEET_CS = REPO_ROOT / "tools" / "unity" / "Editor" / "Variants" / "ColorwaySheet.cs"


def texture_meta(guid: str, *, mips: int = 1, streaming: int = 0, shape: int = 1, newline: str = "\n") -> str:
    lines = [
        "fileFormatVersion: 2",
        f"guid: {guid}",
        "TextureImporter:",
        "  mipmaps:",
        "    mipMapMode: 0",
        f"    enableMipMap: {mips}",
        "    sRGBTexture: 1",
        f"  streamingMipmaps: {streaming}",
        "  streamingMipmapsPriority: 0",
        f"  textureShape: {shape}",
        "",
    ]
    return newline.join(lines)


def mat_text(slots: dict[str, str | None], stripped: dict[str, str] | None = None) -> str:
    tags = "".join(f"    {k}: {v}\n" for k, v in (stripped or {}).items())
    envs = ""
    for prop, guid in slots.items():
        ref = f"{{fileID: 2800000, guid: {guid}, type: 3}}" if guid else "{fileID: 0}"
        envs += f"    - {prop}:\n        m_Texture: {ref}\n        m_Scale: {{x: 1, y: 1}}\n        m_Offset: {{x: 0, y: 0}}\n"
    return ("%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n  m_Name: ExampleOutfit\n  stringTagMap:\n" + tags
            + "  m_SavedProperties:\n    serializedVersion: 3\n    m_TexEnvs:\n" + envs
            + "    m_Ints: []\n    m_Floats:\n    - _Cutoff: 0.5\n    m_Colors: []\n")


def g(n: int) -> str:
    return f"{n:032x}"


class TestStreamingMips(HermeticTestCase):
    def test_needs_fix_only_for_mipmapped_textures_without_streaming(self):
        self.assertTrue(streaming_mips.needs_fix(texture_meta(g(1))))
        self.assertFalse(streaming_mips.needs_fix(texture_meta(g(1), streaming=1)))
        self.assertFalse(streaming_mips.needs_fix(texture_meta(g(1), mips=0)))
        self.assertFalse(streaming_mips.needs_fix("guid: x\nModelImporter:\n  streamingMipmaps: 0\n  enableMipMap: 1\n"))

    def test_fix_keeps_crlf_and_everything_else(self):
        text = texture_meta(g(2), newline="\r\n")
        fixed = streaming_mips.fixed_text(text)
        self.assertIn("  streamingMipmaps: 1\r\n", fixed)
        self.assertEqual(fixed.replace("streamingMipmaps: 1", "streamingMipmaps: 0"), text)

    def test_scan_covers_assets_and_poiyomi_packages_and_flags_cubemaps(self):
        proj = self.tmp / "proj"
        write(proj / "Assets" / "Tex" / "a.png.meta", texture_meta(g(3)))
        write(proj / "Assets" / "Tex" / "ok.png.meta", texture_meta(g(4), streaming=1))
        write(proj / "Packages" / "com.poiyomi.toon" / "Cubes" / "Fallback.exr.meta", texture_meta(g(5), shape=2))
        write(proj / "Packages" / "com.example.other" / "b.png.meta", texture_meta(g(6)))
        found = streaming_mips.scan(proj)
        names = sorted(f.texture.name for f in found)
        self.assertEqual(names, ["Fallback.exr", "a.png"])
        self.assertTrue(next(f for f in found if f.texture.name == "Fallback.exr").cubemap)
        self.assertEqual(len(streaming_mips.scan(proj, all_packages=True)), 3)

    def test_cli_dry_run_changes_nothing_and_apply_fixes(self):
        proj = self.tmp / "proj"
        meta = write(proj / "Assets" / "a.png.meta", texture_meta(g(7)))
        rc, out = run_cli(streaming_mips._main, [str(proj)])
        self.assertEqual(rc, 0)
        self.assertIn("1 texture(s)", out)
        self.assertIn("streamingMipmaps: 0", meta.read_text(encoding="utf-8"))
        self.patch("orchestrator.unity_runner.unity_has_project_open", return_value=False)
        rc, out = run_cli(streaming_mips._main, [str(proj), "--apply"])
        self.assertEqual(rc, 0, out)
        self.assertIn("streamingMipmaps: 1", meta.read_text(encoding="utf-8"))

    def test_apply_refuses_an_open_project(self):
        proj = self.tmp / "proj"
        meta = write(proj / "Assets" / "a.png.meta", texture_meta(g(8)))
        self.patch("orchestrator.unity_runner.unity_has_project_open", return_value=True)
        rc, out = run_cli(streaming_mips._main, [str(proj), "--apply"])
        self.assertEqual(rc, 1)
        self.assertIn("streamingMipmaps: 0", meta.read_text(encoding="utf-8"))


class TestMaterialDeps(HermeticTestCase):
    def test_material_refs_reads_slots_empty_slots_and_stripped_tags(self):
        mat = write(self.tmp / "m.mat", mat_text({"_MainTex": g(10), "_BumpMap": None}, {"_stripped_tex__DetailTex": g(11)}))
        refs = {(r.prop, r.guid) for r in material_deps.material_refs(mat)}
        self.assertEqual(refs, {("_MainTex", g(10)), ("_BumpMap", None), ("_stripped_tex__DetailTex", g(11))})

    def test_check_ignores_builtin_resources_and_finds_missing(self):
        proj = self.tmp / "proj"
        write(proj / "Assets" / "T" / "main.png.meta", texture_meta(g(20)))
        write(proj / "Assets" / "M" / "skin.mat",
              mat_text({"_MainTex": g(20), "_BumpMap": g(21), "_Ramp": "0000000000000000f000000000000000"}))
        rc, out = run_cli(material_deps._main, ["check", str(proj)])
        self.assertEqual(rc, 1)
        self.assertIn("_BumpMap", out)
        self.assertNotIn("_MainTex", out)
        self.assertNotIn("_Ramp", out)

    def test_copy_plan_copies_with_meta_reports_conflicts_and_cleared_slots(self):
        src, dst = self.tmp / "src", self.tmp / "dst"
        for proj in (src, dst):
            write(proj / "Assets" / "T" / "main.png.meta", texture_meta(g(30)))
            write(proj / "Assets" / "T" / "main.png", data=b"PNG")
        write(src / "Assets" / "T" / "normal.png", data=b"NORMAL")
        write(src / "Assets" / "T" / "normal.png.meta", texture_meta(g(31)))
        write(src / "Assets" / "T" / "mask.png", data=b"MASK")
        write(src / "Assets" / "T" / "mask.png.meta", texture_meta(g(32)))
        write(dst / "Assets" / "T" / "mask.png.meta", texture_meta(g(99)))   # same path, other GUID
        write(src / "Assets" / "M" / "skin.mat", mat_text({"_MainTex": g(30), "_BumpMap": g(31), "_Mask": g(32), "_AO": g(33)}))
        write(dst / "Assets" / "M" / "skin.mat", mat_text({"_MainTex": g(30), "_BumpMap": g(31), "_Mask": g(32), "_AO": None}))
        mats = material_deps.materials(dst, None)
        plan = material_deps.plan_copy(src, dst, mats)
        self.assertEqual([d.relative_to(dst).as_posix() for _, d in plan.copies], ["Assets/T/normal.png"])
        self.assertEqual([c.relative_to(dst).as_posix() for c in plan.conflicts], ["Assets/T/mask.png"])
        self.assertEqual([r.prop for r in plan.cleared], ["_AO"])
        self.assertEqual(material_deps.apply_copy(plan), 1)
        self.assertEqual((dst / "Assets" / "T" / "normal.png").read_bytes(), b"NORMAL")
        self.assertIn(g(31), (dst / "Assets" / "T" / "normal.png.meta").read_text(encoding="utf-8"))

    def test_copy_reports_embedded_and_cached_package_references(self):
        src, dst = self.tmp / "src", self.tmp / "dst"
        for package, guid in [("Packages/com.example.embedded", g(41)),
                              ("Library/PackageCache/com.example.cached@1.0.0", g(42))]:
            tex = write(src / package / "Texture.png", data=b"PNG")
            write(tex.with_suffix(".png.meta"), texture_meta(guid))
        write(dst / "Assets" / "skin.mat", mat_text({"_MainTex": g(41), "_DetailTex": g(42)}))
        rc, out = run_cli(material_deps._main, ["copy", "--from", str(src), str(dst)])
        self.assertEqual(rc, 0, out)
        self.assertIn("install com.example.embedded in the target project", out)
        self.assertIn("install com.example.cached in the target project", out)
        self.assertIn("0 texture(s) to copy", out)

    def test_copy_cli_is_a_dry_run_by_default(self):
        src, dst = self.tmp / "src", self.tmp / "dst"
        write(src / "Assets" / "T" / "n.png", data=b"N")
        write(src / "Assets" / "T" / "n.png.meta", texture_meta(g(40)))
        write(dst / "Assets" / "M" / "a.mat", mat_text({"_BumpMap": g(40)}))
        rc, out = run_cli(material_deps._main, ["copy", "--from", str(src), str(dst)])
        self.assertEqual(rc, 0, out)
        self.assertIn("would copy", out)
        self.assertFalse((dst / "Assets" / "T" / "n.png").exists())


class TestColorwaySheet(HermeticTestCase):
    def test_python_and_csharp_agree_on_entry_point_and_flags(self):
        if not SHEET_CS.is_file():
            self.skipTest("ColorwaySheet.cs not in the repo")
        src = SHEET_CS.read_text(encoding="utf-8-sig")
        namespace, cls, method = colorway_sheet.METHOD.rsplit(".", 2)
        self.assertIn(f"namespace {namespace}", src)
        self.assertIn(f"public static class {cls}", src)
        self.assertIn(f"public static void {method}()", src)
        consts = dict(re.findall(r'const\s+string\s+(\w+)\s*=\s*"([^"]*)"\s*;', src))
        self.assertEqual(consts["OutArg"], colorway_sheet.OUT_ARG)
        self.assertEqual(consts["HideArg"], colorway_sheet.HIDE_ARG)
        self.assertEqual(consts["ViewsArg"], colorway_sheet.VIEWS_ARG)
        self.assertEqual(consts["SheetFile"], colorway_sheet.UNITY_SHEET)
        self.assertEqual(consts["IndexFile"], colorway_sheet.INDEX_FILE)

    def test_build_command_keeps_graphics_and_passes_flags(self):
        cmd = colorway_sheet.build_command("Unity.exe", Path("P"), "Assets/ExampleBase/ExampleBase.unity",
                                           Path("out"), Path("l.log"), hide="Underwear", views="front,back")
        self.assertNotIn("-nographics", cmd)
        self.assertEqual(cmd[cmd.index("-executeMethod") + 1], colorway_sheet.METHOD)
        self.assertEqual(cmd[cmd.index("-scene") + 1], "Assets/ExampleBase/ExampleBase.unity")
        self.assertEqual(cmd[cmd.index(colorway_sheet.HIDE_ARG) + 1], "Underwear")
        self.assertEqual(cmd[cmd.index(colorway_sheet.VIEWS_ARG) + 1], "front,back")

    def _tiles(self, d: Path, labels: list[str], views: list[str]) -> None:
        from PIL import Image, ImageDraw
        tiles = []
        for i, _ in enumerate(labels):
            row = []
            for v in views:
                im = Image.new("RGB", (64, 110), (33, 33, 38))
                ImageDraw.Draw(im).rectangle((20 + i, 10, 40, 100), fill=(200, 120, 120))
                name = f"{i}_{v}.png"
                im.save(d / name)
                row.append(name)
            tiles.append(row)
        write(d / colorway_sheet.INDEX_FILE, json.dumps({"root": "MyAvatar", "sheet": colorway_sheet.UNITY_SHEET,
                                                          "views": views, "labels": labels, "tiles": tiles}))

    def test_stitch_crops_to_a_shared_box_and_labels(self):
        if not colorway_sheet.have_pillow():
            self.skipTest("Pillow not installed")
        from PIL import Image
        d = self.tmp / "tiles"
        d.mkdir()
        self._tiles(d, ["MyAvatar", "MyAvatar [Colorway Red]"], ["front", "back"])
        with self.subTest("labelled sheet"):
            with captured_stdout():
                out = colorway_sheet.stitch(d)
            self.assertTrue(out.is_file())
            self.assertTrue((d / f"{colorway_sheet.LABELLED_STEM}.png").is_file())
            with Image.open(d / f"{colorway_sheet.LABELLED_STEM}.png") as im:
                w, h = im.size
            self.assertGreater(w, 2 * 20)
            self.assertGreater(h, 2 * 90)
        with self.subTest("shared crop box"):
            ims = []
            for i in range(2):
                with Image.open(d / f"{i}_front.png") as im:
                    ims.append(im.convert("RGB"))
            box = colorway_sheet.content_box(ims, pad=0)
            self.assertEqual(box, (20, 10, 41, 101))   # union of both figures, right/bottom exclusive

    def test_stitch_without_pillow_returns_the_unity_sheet(self):
        d = self.tmp / "tiles"
        write(d / colorway_sheet.INDEX_FILE, json.dumps({"root": "MyAvatar", "views": ["front"], "labels": ["MyAvatar"],
                                                          "tiles": [["0_front.png"]]}))
        self.patch_object(colorway_sheet, "have_pillow", lambda: False)
        with captured_stdout() as buf:
            out = colorway_sheet.stitch(d)
        self.assertIn("Pillow is not installed", buf.getvalue())
        self.assertEqual(out, d / colorway_sheet.UNITY_SHEET)

    def test_stitch_needs_the_index(self):
        with self.assertRaises(FileNotFoundError):
            colorway_sheet.load_index(self.tmp)

    def test_render_refuses_an_open_project(self):
        make_profile(self)
        self.patch("orchestrator.unity_runner.unity_has_project_open", return_value=True)
        launched = self.patch("orchestrator.colorway_sheet.subprocess.run")
        rc, out = run_cli(colorway_sheet._main, ["render", "--base"])
        self.assertEqual(rc, 1, out)
        self.assertIn("open; close it first", out)
        launched.assert_not_called()


if __name__ == "__main__":
    unittest.main()
