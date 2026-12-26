"""Compatibility checks for legacy/VM OpenGL contexts in the native 3D viewer."""
from __future__ import annotations

from pathlib import Path
import tempfile
import types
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


@unittest.skipIf(viewer3d is None, "viewer3d dependencies not installed")
class ViewerGLDriverEdgeCaseTests(unittest.TestCase):
    def test_parse_version_and_extension_detection(self):
        self.assertEqual(viewer3d._parse_gl_version(" 2.1.0"), (2, 1))
        self.assertEqual(viewer3d._parse_gl_version("4.6.0 NVIDIA 566.03"), (4, 6))
        self.assertEqual(viewer3d._parse_gl_version("OpenGL ES 3.2"), (0, 0))
        self.assertEqual(viewer3d._parse_gl_version(""), (0, 0))
        exts = "GL_ARB_texture_non_power_of_two GL_EXT_texture_filter_anisotropic GL_EXT_framebuffer_object"
        self.assertTrue(viewer3d._gl_extension_supported(exts, "GL_EXT_texture_filter_anisotropic"))
        self.assertFalse(viewer3d._gl_extension_supported(exts, "GL_ARB_framebuffer_object"))

    def test_mipmap_entry_point_requires_core_or_fbo_extension(self):
        fake_gl = _FakeGL(b"2.1.0")
        self.assertIsNone(viewer3d._pick_generate_mipmap((2, 1), "GL_EXT_texture_filter_anisotropic", fake_gl))
        self.assertIsNotNone(viewer3d._pick_generate_mipmap((3, 0), "", fake_gl))
        self.assertIsNotNone(
            viewer3d._pick_generate_mipmap((2, 1), "GL_ARB_framebuffer_object", fake_gl)
        )
        self.assertIsNotNone(
            viewer3d._pick_generate_mipmap((2, 1), "GL_EXT_framebuffer_object", fake_gl)
        )

    def test_anisotropy_support_requires_extension_or_gl46(self):
        self.assertFalse(viewer3d._gl_aniso_supported((2, 1), "GL_ARB_framebuffer_object"))
        self.assertFalse(viewer3d._gl_aniso_supported((4, 5), "GL_ARB_framebuffer_object"))
        self.assertTrue(viewer3d._gl_aniso_supported((2, 1), "GL_EXT_texture_filter_anisotropic"))
        self.assertTrue(viewer3d._gl_aniso_supported((2, 1), "GL_ARB_texture_filter_anisotropic"))
        self.assertTrue(viewer3d._gl_aniso_supported((4, 6), ""))

    def test_query_gl_extensions_falls_back_to_glgetstringi_for_core_contexts(self):
        class _CoreGL:
            GL_EXTENSIONS = 0x1F03

            def __init__(self):
                self.calls = 0

            def glGetString(self, _name):
                return None

            def glGetIntegerv(self, pname):
                if pname == 0x821D:
                    return 2
                return 0

            def glGetStringi(self, name, idx):
                self.calls += 1
                return [b"GL_ARB_framebuffer_object", b"GL_EXT_texture_filter_anisotropic"][idx]

        fake = _CoreGL()
        exts = viewer3d._query_gl_extensions(fake)
        self.assertEqual(fake.calls, 2)
        self.assertTrue(viewer3d._gl_extension_supported(exts, "GL_EXT_texture_filter_anisotropic"))

    def test_shader_failure_isolated_from_other_programs(self):
        class _FakeProgram:
            def __init__(self, _parent):
                self.sources = []

            def addShaderFromSourceCode(self, _kind, src):
                self.sources.append(src)
                return True

            def link(self):
                return viewer3d._TOON_FRAG not in self.sources

            def uniformLocation(self, _name):
                return 0

        vp = types.SimpleNamespace()
        vp._make_shader_program = types.MethodType(viewer3d.GLBViewport._make_shader_program, vp)
        with mock.patch.object(viewer3d, "QOpenGLShaderProgram", _FakeProgram):
            viewer3d.GLBViewport._init_shader_programs(vp)
        self.assertIsNone(vp._toon_prog)
        self.assertEqual(vp._u_locs, {})
        self.assertIsNotNone(vp._sky_prog)
        self.assertTrue(vp._sky_u_locs)
        self.assertIsNotNone(vp._vfx_prog)
        self.assertTrue(vp._vfx_u_locs)

    def test_projection_handles_zero_viewport_dimensions(self):
        fake_gl = mock.Mock()
        vp = types.SimpleNamespace(scene=None, distance=3.0)
        with mock.patch.object(viewer3d, "gl", fake_gl):
            proj = viewer3d.GLBViewport._set_projection(vp, 0, 0)
        self.assertEqual(proj.shape, (4, 4))
        self.assertTrue(fake_gl.glFrustum.called)

    def test_unknown_context_state_and_failed_context_reporting(self):
        emitted = []
        vp = types.SimpleNamespace(
            _gl_supported=None,
            _gl_unavailable_reason="",
            gl_capability_changed=types.SimpleNamespace(emit=lambda ok, reason: emitted.append((ok, reason))),
        )
        self.assertTrue(viewer3d.GLBViewport.gl_is_supported(vp))
        viewer3d.GLBViewport._set_gl_unsupported(vp, "driver context creation failed")
        self.assertFalse(viewer3d.GLBViewport.gl_is_supported(vp))
        self.assertEqual(viewer3d.GLBViewport.gl_unavailable_reason(vp), "driver context creation failed")
        self.assertEqual(emitted, [(False, "driver context creation failed")])

    def test_viewer_source_guards_extension_and_context_edge_cases(self):
        src = (Path(__file__).resolve().parent.parent / "openzenless" / "viewer3d.py").read_text(encoding="utf-8")
        for token in (
            "_check_gl_context_ready",
            "_mipmap_fn",
            "_aniso_supported",
            "_drain_gl_errors",
            "_init_shader_programs",
            "OpenGL context could not be created",
            "glGenerateMipmap",
        ):
            self.assertIn(token, src)
        self.assertIn("timer.start(1500)", src)
        self.assertIn("timer.setSingleShot(True)", src)

    def test_scan_viewer_exports_prunes_heavy_dirs_and_dedups_roots(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            expected_glbs = [
                root / "Exports" / "Avatar_Test" / "Avatar_Test.glb",
                root / "Characters" / "Alice" / "Model" / "Alice.glb",
                root / "HSR" / "Characters" / "Kafka" / "Kafka.glb",
                root / "Maps_Combined" / "Stage_A_full.glb",
            ]
            for p in expected_glbs:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"glb")
            vfx_manifest = root / "Effects" / "Eff_Boom" / "vfx_bundle.json"
            vfx_manifest.parent.mkdir(parents=True, exist_ok=True)
            vfx_manifest.write_text("{}", encoding="utf-8")
            (vfx_manifest.parent / "nested" / "ignored.glb").parent.mkdir(parents=True, exist_ok=True)
            (vfx_manifest.parent / "nested" / "ignored.glb").write_bytes(b"glb")
            for skip_dir in ("AnimationClip", "Audio", "Texture2D", "UI_Sprites"):
                bad = root / skip_dir / "should_skip.glb"
                bad.parent.mkdir(parents=True, exist_ok=True)
                bad.write_bytes(b"glb")
                bad_vfx = root / skip_dir / "vfx_bundle.json"
                bad_vfx.write_text("{}", encoding="utf-8")

            glbs, vfxs = viewer3d.scan_viewer_exports([root, root / "Exports"])
            self.assertEqual(sorted(p.resolve() for p in glbs), sorted(p.resolve() for p in expected_glbs))
            self.assertEqual([p.resolve() for p in vfxs], [vfx_manifest.resolve()])

    def test_set_scene_does_not_disable_gl_before_context_initializes(self):
        updates = []
        unsupported_calls = []
        vp = types.SimpleNamespace(
            _gl_supported=None,
            isValid=lambda: False,
            isVisible=lambda: True,
            context=lambda: None,
            _set_gl_unsupported=lambda reason: unsupported_calls.append(reason),
            _free_skin_vbos=lambda delete_gl=False: None,
            _vbo_chunks=[],
            _sm_vbo_idx={},
            _sm_idx_bytes={},
            _sm_idx_counts={},
            tex_ids={},
            _tex_max_mip={},
            _active_tex_lod=-1,
            _reset_scene_state=lambda: None,
            scene=None,
            _build_cull_arrays=lambda: None,
            reset_camera=lambda: None,
            update=lambda: updates.append(True),
        )
        sentinel = object()
        with mock.patch.object(viewer3d, "_release_os_memory"):
            viewer3d.GLBViewport.set_scene(vp, sentinel)
        self.assertIsNone(vp._gl_supported)
        self.assertEqual(unsupported_calls, [])
        self.assertIs(vp.scene, sentinel)
        self.assertEqual(updates, [True])


class WindowsSidecarPackagingTests(unittest.TestCase):
    def test_build_script_bundles_mingw_runtime_dlls(self):
        sh = (Path(__file__).resolve().parent.parent / "packaging" / "build_windows_exe.sh").read_text(encoding="utf-8")
        for dll in ("libstdc++-6.dll", "libgcc_s_seh-1.dll", "libwinpthread-1.dll"):
            self.assertIn(dll, sh)


if __name__ == "__main__":
    unittest.main()
