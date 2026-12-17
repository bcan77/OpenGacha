"""Compatibility checks for legacy/VM OpenGL contexts in the native 3D viewer."""
from __future__ import annotations

from pathlib import Path
import unittest
from unittest import mock

try:
    from openzenless import viewer3d
except Exception:
    viewer3d = None


class _FakeGL:
    GL_VERSION = 0x1F02
    GL_RENDERER = 0x1F01

    def __init__(self, version, renderer=b"Test Renderer", missing=(), error=None):
        self._version = version
        self._renderer = renderer
        self._missing = set(missing)
        self._error = error

    def glGetString(self, name):
        if self._error is not None:
            raise self._error
        if name == self.GL_VERSION:
            return self._version
        if name == self.GL_RENDERER:
            return self._renderer
        return b""

    def __getattr__(self, name):
        if name in self._missing:
            return None
        if name.startswith("gl"):
            return lambda *a, **k: None
        raise AttributeError(name)


@unittest.skipIf(viewer3d is None, "viewer3d dependencies not installed")
class ViewerGLCompatTests(unittest.TestCase):
    def test_accepts_opengl_2_1_and_newer(self):
        for version in (b"2.1.0", b"3.3.0 Compatibility Profile", b"4.6.0 NVIDIA 566.03"):
            fake = _FakeGL(version, b"Test GPU")
            with mock.patch.object(viewer3d, "gl", fake):
                ok, reason = viewer3d.check_gl_compatibility()
            self.assertTrue(ok, f"{version!r} -> {reason}")
            self.assertEqual(reason, "")

    def test_rejects_windows_gdi_generic_opengl_1_1(self):
        fake = _FakeGL(b"1.1.0", b"GDI Generic")
        with mock.patch.object(viewer3d, "gl", fake):
            ok, reason = viewer3d.check_gl_compatibility()
        self.assertFalse(ok)
        self.assertIn("1.1", reason)
        self.assertIn("GDI Generic", reason)

    def test_rejects_missing_modern_functions(self):
        fake = _FakeGL(b"2.1.0", b"Legacy Driver", missing=("glActiveTexture",))
        with mock.patch.object(viewer3d, "gl", fake):
            ok, reason = viewer3d.check_gl_compatibility()
        self.assertFalse(ok)
        self.assertIn("glActiveTexture", reason)

    def test_rejects_unparseable_or_failed_probe(self):
        with mock.patch.object(viewer3d, "gl", _FakeGL(b"OpenGL ES 3.2")):
            ok, reason = viewer3d.check_gl_compatibility()
        self.assertFalse(ok)
        self.assertIn("unrecognized", reason)
        with mock.patch.object(viewer3d, "gl", _FakeGL(b"", error=RuntimeError("no context"))):
            ok, reason = viewer3d.check_gl_compatibility()
        self.assertFalse(ok)
        self.assertIn("no context", reason)


class WindowsSidecarPackagingTests(unittest.TestCase):
    def test_build_script_bundles_mingw_runtime_dlls(self):
        sh = (Path(__file__).resolve().parent.parent / "packaging" / "build_windows_exe.sh").read_text(encoding="utf-8")
        for dll in ("libstdc++-6.dll", "libgcc_s_seh-1.dll", "libwinpthread-1.dll"):
            self.assertIn(dll, sh)


if __name__ == "__main__":
    unittest.main()
