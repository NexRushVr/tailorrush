# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared test scaffolding: puts ``tools/`` on sys.path and isolates user data.

Every test case derives from :class:`HermeticTestCase`, which points
``AVATAR_PIPELINE_HOME`` (and clears the other pipeline env vars) at a fresh
temp dir per test, so the suite never reads or writes the real
``~/.avatar-pipeline``. Importing this module also sets a session-wide temp
home first, covering anything evaluated at import or class-setup time.

Run the suite from the repo root::

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import atexit
import contextlib
import importlib.abc
import importlib.util
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
import unittest.mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

PIPELINE_ENV_VARS = (
    "AVATAR_PIPELINE_HOME",
    "AVATAR_PIPELINE_BLENDER_EXE",
    "AVATAR_PIPELINE_UNITY_EXE",
    "AVATAR_PIPELINE_DOWNLOADS",
    "AVATAR_PIPELINE_LIBRARY",
    "AVATAR_PIPELINE_PROJECTS_ROOT",
    "AVATAR_PIPELINE_NAME_SCAN_TERMS",
)

_SESSION_DIR = Path(tempfile.mkdtemp(prefix="avp_session_"))
for _var in PIPELINE_ENV_VARS:
    os.environ.pop(_var, None)
os.environ["AVATAR_PIPELINE_HOME"] = str(_SESSION_DIR / "home")
atexit.register(shutil.rmtree, _SESSION_DIR, True)

UNITY_VERSION = "2022.3.22f1"


def clear_caches() -> None:
    try:
        from orchestrator import config
        config.clear_config_cache()
    except ImportError:
        pass


class HermeticTestCase(unittest.TestCase):
    """Fresh temp dir + pipeline home per test; environment restored after."""

    def setUp(self) -> None:
        super().setUp()
        env_patch = unittest.mock.patch.dict(os.environ)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        # resolve() expands Windows 8.3 short names (e.g. RUNNER~1 on CI) so path comparisons match
        self.tmp = Path(tempfile.mkdtemp(prefix="avp_test_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        for var in PIPELINE_ENV_VARS:
            os.environ.pop(var, None)
        os.environ["AVATAR_PIPELINE_HOME"] = str(self.home)
        clear_caches()
        self.addCleanup(clear_caches)

    # ---- helpers ---------------------------------------------------------

    def patch(self, target: str, **kwargs):
        p = unittest.mock.patch(target, **kwargs)
        mocked = p.start()
        self.addCleanup(p.stop)
        return mocked

    def patch_object(self, obj, attr: str, value):
        p = unittest.mock.patch.object(obj, attr, value)
        p.start()
        self.addCleanup(p.stop)

    def chdir(self, path: Path) -> None:
        old = os.getcwd()
        os.chdir(path)
        self.addCleanup(os.chdir, old)


def write(path: Path, text: str = "", *, data: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if data is not None:
        path.write_bytes(data)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def make_unity_project(root: Path, *, version: str = UNITY_VERSION,
                       scene: str = "Assets/ExampleBase/ExampleBase.unity",
                       blueprint_id: str = "",
                       packages: dict[str, str] | None = None) -> Path:
    """Minimal on-disk Unity project: Assets/, ProjectVersion.txt, a scene and
    Packages/vpm-manifest.json."""
    write(root / "ProjectSettings" / "ProjectVersion.txt",
          f"m_EditorVersion: {version}\nm_EditorVersionWithRevision: {version} (000000000000)\n")
    write(root / scene, scene_text(blueprint_id))
    if packages is None:
        packages = {"com.vrchat.avatars": "3.10.2", "com.vrcfury.vrcfury": "1.1288.0"}
    manifest = {
        "dependencies": {k: {"version": v} for k, v in packages.items()},
        "locked": {k: {"version": v, "dependencies": {}} for k, v in packages.items()},
    }
    write(root / "Packages" / "vpm-manifest.json", json.dumps(manifest, indent=2))
    return root


def scene_text(blueprint_id: str = "") -> str:
    return (
        "%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n"
        f"  blueprintId: {blueprint_id}\n  someOtherField: 1\n"
    )


def fake_blueprint_id(n: int) -> str:
    """A syntactically valid, obviously fake blueprint id built at runtime."""
    return "avtr_" + f"{n:08x}-0000-4000-8000-{n:012x}"


def make_profile(test: HermeticTestCase, name: str = "ExampleBase", *, activate: bool = True,
                 **overrides):
    """Create base .blend + base Unity project + projects root under test.tmp,
    save a valid profile and (by default) make it active."""
    from orchestrator import profiles
    base_blend = write(test.tmp / "avatars" / name / f"{name}.blend", data=b"BLENDER-v500")
    project = make_unity_project(test.tmp / "projects" / name,
                                 scene=f"Assets/{name}/{name}.unity")
    data = {
        "name": name,
        "blender_base_blend": base_blend.as_posix(),
        "blender_body_mesh": "Body",
        "blender_armature": "Armature",
        "blender_face_mesh": "Face",
        "blender_output_dir": "",
        "unity_base_project": project.as_posix(),
        "unity_main_scene": f"Assets/{name}/{name}.unity",
        "unity_outfit_import_dir": "Assets/AvatarPipeline/Outfits",
        "unity_projects_root": (test.tmp / "projects").as_posix(),
        "outfit_naming_template": name + "{outfit}",
        "physbone_reference_scene": "",
        "fit_preferences": {"default_style": "default"},
        "blender_exe": "",
        "unity_exe": "",
    }
    data.update(overrides)
    profile = profiles.Profile.from_dict(data)
    profiles.save_profile(profile)
    if activate:
        profiles.set_active_profile(name)
    return profile


def make_unitypackage(path: Path, entries: list[tuple[str, str, bytes, bytes | None]]) -> Path:
    """Build a .unitypackage (tar.gz of GUID folders).

    ``entries`` = [(guid, pathname, asset_bytes, meta_bytes_or_None)].
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as tf:
        for guid, pathname, asset, meta in entries:
            for member_name, payload in ((f"{guid}/pathname", pathname.encode("utf-8")),
                                         (f"{guid}/asset", asset),
                                         (f"{guid}/asset.meta", meta)):
                if payload is None:
                    continue
                info = tarfile.TarInfo(member_name)
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
    return path


@contextlib.contextmanager
def captured_stdout():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        yield buf


def run_cli(main, argv: list[str]) -> tuple[int, str]:
    """Call a module's ``_main(argv)`` in-process; return (exit code, stdout)."""
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        try:
            rc = main(argv)
        except SystemExit as e:  # argparse errors
            rc = e.code if isinstance(e.code, int) else 1
    return int(rc or 0), buf.getvalue()


# ---------------------------------------------------------------------------
# Loading Blender-side modules in plain CPython (drift tests)
# ---------------------------------------------------------------------------

BLENDER_STUB_ROOTS = frozenset({
    "bpy", "bpy_extras", "bpy_types", "mathutils", "bmesh", "gpu", "gpu_extras",
    "blf", "idprop", "aud", "bl_math", "freestyle", "imbuf",
})


class _StubLoader(importlib.abc.Loader):
    def create_module(self, spec):
        module = unittest.mock.MagicMock(name=spec.name)
        module.__path__ = []
        return module

    def exec_module(self, module):
        return None


class _BlenderStubFinder(importlib.abc.MetaPathFinder):
    """Serves MagicMock modules for bpy/mathutils/bmesh/... (and submodules
    such as ``bpy.props``) so Blender scripts import under plain CPython."""

    def find_spec(self, fullname, path, target=None):
        if fullname.split(".")[0] in BLENDER_STUB_ROOTS:
            return importlib.util.spec_from_loader(fullname, _StubLoader())
        return None


_FINDER = _BlenderStubFinder()


def install_blender_stubs() -> None:
    if _FINDER not in sys.meta_path:
        sys.meta_path.insert(0, _FINDER)


def remove_blender_stubs() -> None:
    if _FINDER in sys.meta_path:
        sys.meta_path.remove(_FINDER)
    for name in list(sys.modules):
        if name.split(".")[0] in BLENDER_STUB_ROOTS and isinstance(sys.modules[name], unittest.mock.MagicMock):
            del sys.modules[name]


def load_module_from_path(path: Path, alias: str):
    """Load a script by path without leaving a __pycache__ in its folder
    (the Blender scripts live in another part of the repo)."""
    spec = importlib.util.spec_from_file_location(alias, str(path))
    module = importlib.util.module_from_spec(spec)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module
