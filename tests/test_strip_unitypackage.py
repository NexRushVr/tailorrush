# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/importer/src/strip_unitypackage.py: strip a bundled folder out of a .unitypackage.

Every package here is synthetic and written to a real temp file. Never test the header through
an in-memory buffer: tarfile's "w:gz" only writes the file-name flag when it knows a file name,
so a BytesIO round trip passes even with the bug Unity cares about.

Run:  python -m unittest discover -s tests -p test_strip_unitypackage.py -v   (from the repo root)
"""
from __future__ import annotations

import gzip
import io
import json
import tarfile
import unittest
from pathlib import Path

from helpers import HermeticTestCase, REPO_ROOT, load_module_from_path, make_unitypackage, run_cli

strip_mod = load_module_from_path(REPO_ROOT / "tools" / "importer" / "src" / "strip_unitypackage.py",
                                  "avp_strip_unitypackage")

SHADER_GUID = "f1" * 16
MAT_GUID = "a1" * 16


def members(path: Path) -> dict[str, bytes]:
    """name -> payload for every file member of a .unitypackage."""
    out = {}
    with tarfile.open(path, "r:gz") as tf:
        for m in tf:
            if m.isfile():
                out[m.name] = tf.extractfile(m).read()
    return out


def pathnames(path: Path) -> dict[str, str]:
    return {name.split("/")[0]: data.decode("utf-8")
            for name, data in members(path).items() if name.endswith("/pathname")}


def build_raw(path: Path, entries: list[tuple[str, bytes]]) -> Path:
    """A package with members in exactly this order (tarfile "w:gz", so FNAME is set)."""
    with tarfile.open(path, "w:gz") as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return path


class StripFixture(HermeticTestCase):
    def setUp(self):
        super().setUp()
        material = (f"%YAML 1.1\nMaterial:\n  m_Shader: {{fileID: 4800000, guid: {SHADER_GUID}, type: 3}}\n"
                    ).encode("utf-8")
        self.src = make_unitypackage(self.tmp / "in" / "ExampleAvatar.unitypackage", [
            ("f0" * 16, "Assets/_PoiyomiShaders", b"", b"folderAsset: yes"),
            (SHADER_GUID, "Assets/_PoiyomiShaders/Shaders/Toon.shader", b"Shader {}", b"guid: f1"),
            ("f2" * 16, "Assets/_PoiyomiShaders/Textures/Default.png", b"png", b"guid: f2"),
            ("e1" * 16, "Assets/_PoiyomiShadersExtra/keep.txt", b"keep", b"guid: e1"),
            (MAT_GUID, "Assets/MyAvatar/Body.mat", material, b"guid: a1"),
            ("b1" * 16, "Assets/MyAvatar/Body.fbx", b"fbx bytes", b"guid: b1"),
        ])
        self.out = self.tmp / "project" / "VendorPackages" / "ExampleAvatar (stripped).unitypackage"


class TestStrip(StripFixture):
    def test_strips_prefix_and_writes_bare_gzip_header(self):
        self.assertEqual(strip_mod.gzip_flags(self.src), 0x08, "fixture should carry FNAME like tarfile writes it")
        report = strip_mod.strip(self.src, self.out, ["Assets/_PoiyomiShaders"])

        with open(self.out, "rb") as f:
            head = f.read(10)
        self.assertEqual(head[:2], b"\x1f\x8b")
        self.assertEqual(head[3], 0, "the output must have a bare 10-byte gzip header")
        self.assertEqual(report["gzip_flags"], 0)
        gzip.decompress(self.out.read_bytes())  # well-formed stream

        kept = pathnames(self.out)
        self.assertEqual(set(kept), {"e1" * 16, MAT_GUID, "b1" * 16})
        self.assertEqual((report["assets_in"], report["dropped"], report["assets_out"]), (6, 3, 3))
        src, out = members(self.src), members(self.out)
        for name, data in out.items():
            self.assertEqual(data, src[name], name)

    def test_trailing_slash_prefix_drops_the_folder_entry_too(self):
        report = strip_mod.strip(self.src, self.out, ["Assets\\_PoiyomiShaders\\"])
        self.assertNotIn("f0" * 16, pathnames(self.out))
        self.assertEqual(report["dropped"], 3)

    def test_relocate_keeps_guid_and_counts_in_output(self):
        report = strip_mod.strip(self.src, self.out, ["Assets/_PoiyomiShaders"],
                                 ["Assets/_PoiyomiShaders/Textures/Default.png=Assets/MyAvatar/Default.png"])
        out = members(self.out)
        guid = "f2" * 16
        self.assertEqual(out[f"{guid}/pathname"], b"Assets/MyAvatar/Default.png\n")
        self.assertEqual(out[f"{guid}/asset"], b"png")
        self.assertEqual(report["dropped"], 2)
        self.assertEqual(report["assets_out"], 4, "relocated assets count as output assets")
        self.assertEqual(report["relocated"],
                         [{"guid": guid, "from": "Assets/_PoiyomiShaders/Textures/Default.png",
                           "to": "Assets/MyAvatar/Default.png"}])

    def test_missing_relocate_source_fails_without_output(self):
        with self.assertRaises(strip_mod.StripError) as ctx:
            strip_mod.strip(self.src, self.out, [], ["Assets/Nope.png=Assets/MyAvatar/Nope.png"])
        self.assertIn("not in package", str(ctx.exception))
        self.assertFalse(self.out.exists())
        self.assertFalse(self.out.parent.exists() and any(self.out.parent.iterdir()))

    def test_refuses_same_input_and_output(self):
        before = self.src.read_bytes()
        rc, out = run_cli(strip_mod._main, ["--in", str(self.src), "--out", str(self.src),
                                            "--exclude-prefix", "Assets/_PoiyomiShaders"])
        self.assertEqual(rc, 1)
        self.assertIn("[AVATAR_PIPELINE] ERROR:", out)
        self.assertEqual(self.src.read_bytes(), before)

    def test_pathname_after_asset_is_handled(self):
        g = "c1" * 16
        src = build_raw(self.tmp / "in" / "late.unitypackage", [
            (f"{g}/asset", b"shader"), (f"{g}/asset.meta", b"guid: c1"),
            (f"{g}/pathname", b"Assets/_PoiyomiShaders/Late.shader\n00"),
            (f"{'d1' * 16}/asset", b"keep"), (f"{'d1' * 16}/pathname", b"Assets/MyAvatar/Keep.asset"),
        ])
        report = strip_mod.strip(src, self.out, ["Assets/_PoiyomiShaders"])
        self.assertEqual(set(members(self.out)), {f"{'d1' * 16}/asset", f"{'d1' * 16}/pathname"})
        self.assertEqual(report["dropped"], 1)

    def test_non_ascii_paths_round_trip(self):
        g = "9a" * 16
        name = "Assets/MyAvatar/テクスチャ/Base Ünï.png"
        src = make_unitypackage(self.tmp / "in" / "utf8.unitypackage", [(g, name, b"png", None)])
        report = strip_mod.strip(src, self.out, [], [f"{name}=Assets/MyAvatar/Textures/ベース.png"])
        self.assertEqual(pathnames(self.out)[g], "Assets/MyAvatar/Textures/ベース.png\n")
        self.assertEqual(report["relocated"][0]["from"], name)


class TestStripSafety(StripFixture):
    def test_relocate_target_must_be_a_plain_path_under_assets(self):
        for bad in ("Packages/x.png", "Assets/../x.png", "Assets/", "x.png", "Assets/a//b.png"):
            with self.subTest(target=bad), self.assertRaises(strip_mod.StripError):
                strip_mod.strip(self.src, self.out, [], [f"Assets/MyAvatar/Body.fbx={bad}"])

    def test_relocate_target_cannot_overwrite_a_kept_asset(self):
        with self.assertRaises(strip_mod.StripError) as ctx:
            strip_mod.strip(self.src, self.out, [],
                            ["Assets/_PoiyomiShaders/Textures/Default.png=Assets/MyAvatar/Body.fbx"])
        self.assertIn("already used", str(ctx.exception))

    def test_reports_stripped_guids_the_kept_assets_still_reference(self):
        report = strip_mod.strip(self.src, None, ["Assets/_PoiyomiShaders"], dry_run=True)
        self.assertEqual(report["dropped_still_referenced"],
                         [{"guid": SHADER_GUID, "path": "Assets/_PoiyomiShaders/Shaders/Toon.shader",
                           "referenced_by": ["Assets/MyAvatar/Body.mat"]}])
        self.assertFalse(self.out.exists(), "a dry run writes nothing")
        written = strip_mod.strip(self.src, self.out, ["Assets/_PoiyomiShaders"])
        self.assertEqual(written["dropped_still_referenced"], report["dropped_still_referenced"])

    def test_failed_write_leaves_no_partial_file(self):
        def boom(*args, **kwargs):
            raise OSError("disk full")
        self.patch_object(strip_mod, "_scan_refs", boom)
        with self.assertRaises(OSError):
            strip_mod.strip(self.src, self.out, ["Assets/_PoiyomiShaders"])
        self.assertEqual(list(self.out.parent.iterdir()), [])

    def test_cli_ends_with_done_sentinel(self):
        rc, out = run_cli(strip_mod._main, ["--in", str(self.src), "--out", str(self.out),
                                            "--exclude-prefix", "Assets/_PoiyomiShaders", "--json"])
        self.assertEqual(rc, 0)
        last = out.strip().splitlines()[-1]
        self.assertTrue(last.startswith("[AVATAR_PIPELINE] DONE "), last)
        summary = json.loads(last[len("[AVATAR_PIPELINE] DONE "):])
        self.assertEqual((summary["assets_out"], summary["gzip_flags"]), (3, 0))


class TestInspectReportsBundledInstalls(StripFixture):
    def test_bundled_folder_and_top_folders(self):
        from orchestrator import unitypackage_inspect
        info = unitypackage_inspect.inspect(self.src)
        self.assertEqual([(b["prefix"], b["assets"]) for b in info.bundled],
                         [("Assets/_PoiyomiShaders", 3)])
        self.assertEqual(info.top_folders["Assets/_PoiyomiShaders"], 3)
        self.assertEqual(info.top_folders["Assets/MyAvatar"], 2)

    def test_nested_bundle_gives_the_full_prefix(self):
        from orchestrator import unitypackage_inspect
        found = unitypackage_inspect.bundled_installs(
            ["Assets/VendorA/_PoiyomiShaders/Shaders/Toon.shader", "Assets/VendorA/Body.fbx"])
        self.assertEqual([b["prefix"] for b in found], ["Assets/VendorA/_PoiyomiShaders"])


if __name__ == "__main__":
    unittest.main()
