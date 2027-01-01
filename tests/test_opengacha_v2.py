"""Tests for OpenGacha v2.0.0: MainLauncher registry/installer, Endfield theme, audit fixes, Phase 4 Rust, and offscreen Qt RSS."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from openzenless import config as cfg, diagnostics, diff, relaunch, rust_bridge
from opengacha import installer, theme
from opengacha.registry import GameDescriptor, GameRegistry, load_game_manifest
from tests.test_diff import _build_res_dat

ROOT = Path(__file__).resolve().parent.parent


class OpenGachaRegistryAndInstallerTests(unittest.TestCase):
    def test_registry_registers_zzz_and_supports_extension(self):
        reg = GameRegistry(discover_external=False)
        zzz = reg.get("zzz")
        self.assertIsNotNone(zzz)
        self.assertEqual(zzz.branch, "ZenlessZoneZero")
        self.assertEqual(zzz.status, "available")
        req_ids = {c.id for c in zzz.components if c.required}
        self.assertEqual(req_ids, {"opengacha_rs"})

        custom = GameDescriptor(
            id="hsr",
            name="Honkai: Star Rail",
            short_code="HSR // RPG",
            subtitle="Test slot",
            engine_tag="UNITY // ASB",
            branch="HonkaiStarRail",
            status="available",
            accent_color="#38bdf8",
            module_package="openhkrpg",
            repo_archive_url="",
            components=(),
        )
        reg.register_game(custom)
        self.assertIsNotNone(reg.get("hsr"))

    def test_installer_gates_launch_installs_required_and_relocks_on_uninstall(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            games_dir = base / "games"
            tools_dir = base / "tools"
            cache_dir = base / "cache"
            fake_rs = base / ("opengacha-rs.exe" if cfg.is_windows() else "opengacha-rs")
            fake_rs.write_bytes(b"#!/bin/sh\necho opengacha-rs 2.0.0\n")
            if not cfg.is_windows():
                fake_rs.chmod(0o755)

            reg = GameRegistry(discover_external=False)
            with (
                mock.patch.object(cfg, "GAMES_DIR", games_dir),
                mock.patch.object(cfg, "TOOLS_DIR", tools_dir),
                mock.patch.object(cfg, "CACHE_DIR", cache_dir),
                mock.patch.object(installer, "_find_bundled_rust_source", return_value=fake_rs),
                mock.patch.object(installer, "_verify_rust_binary", return_value=True),
            ):
                # Fresh install state must block launching until HoYoverse Common Assets is deployed
                before = installer.inspect_game_install("zzz", registry=reg)
                self.assertFalse(before["ready"])
                self.assertEqual(set(before["missing_required"]), {"opengacha_rs"})

                after = installer.install_required_components("zzz", registry=reg)
                self.assertTrue(after["ready"])
                self.assertEqual(after["missing_required"], [])
                self.assertTrue((games_dir / "zzz" / "manifest.json").is_file())
                manifest = load_game_manifest("zzz")
                self.assertTrue(manifest["components"]["opengacha_rs"]["installed"])

                ok, _ = installer.uninstall_component("zzz", "opengacha_rs", registry=reg)
                self.assertTrue(ok)
                relocked = installer.inspect_game_install("zzz", registry=reg)
                self.assertFalse(relocked["ready"])
                self.assertEqual(relocked["missing_required"], ["opengacha_rs"])

    def test_remote_module_archive_extraction_strips_github_root(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            zpath = base / "zzz.zip"
            dest = base / "installed"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("OpenGacha-ZenlessZoneZero/openzenless/__init__.py", "__version__ = '2.0.0'\n")
                zf.writestr("OpenGacha-ZenlessZoneZero/game_module.json", '{"id":"zzz"}\n')
                zf.writestr("OpenGacha-ZenlessZoneZero/README.md", "ignored\n")
                zf.writestr("OpenGacha-ZenlessZoneZero/../../escape.txt", "blocked\n")
            reg = GameRegistry(discover_external=False)
            installer._extract_module_archive(zpath, dest, reg.get("zzz"))
            self.assertTrue((dest / "openzenless" / "__init__.py").is_file())
            self.assertTrue((dest / "game_module.json").is_file())
            self.assertFalse((dest / "README.md").exists())
            self.assertFalse((base / "escape.txt").exists())

    def test_tools_py_includes_dotnet_selfcontained_and_nodereuse_fix(self):
        src = (ROOT / "openzenless" / "tools.py").read_text(encoding="utf-8")
        self.assertIn("-p:SelfContained=true", src)
        self.assertIn("-nodeReuse:false", src)
        self.assertIn('shutil.rmtree(stale, ignore_errors=True)', src)


class EndfieldThemeAndAuditFixTests(unittest.TestCase):
    def test_endfield_qss_tokens_and_bounded_pixmap_cache_lru(self):
        self.assertIn("#f5d800", theme.ENDFIELD_QSS)
        self.assertIn("#0d0d0f", theme.ENDFIELD_QSS)
        self.assertIn("QFrame#gameCardSelected", theme.ENDFIELD_QSS)
        self.assertIn("QListWidget#categoryNav", theme.ENDFIELD_QSS)
        self.assertNotIn("border-radius: 6px", theme.ENDFIELD_QSS)
        self.assertNotIn("border-radius: 10px", theme.ENDFIELD_QSS)

        # Ensure zero legacy blue-slate tokens remain in studio GUI modules
        import re

        bad_pat = re.compile(r"#(?:131824|101521|0b0f19|1e293b|253047|1f2739|94a3b8|cbd5e1|93c5fd)\b", re.IGNORECASE)
        for rel in ("openzenless/gui.py", "openzenless/ui_panels.py"):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(bad_pat.findall(txt), [], msg=f"Legacy blue-slate colors remain in {rel}")

        # Verify official ZZZ game icon & wordmark logo assets exist
        self.assertTrue((ROOT / "assets" / "games" / "zzz_icon.png").is_file())
        self.assertTrue((ROOT / "assets" / "games" / "zzz_logo.png").is_file())

        from opengacha import game_art

        zzz = GameRegistry(discover_external=False).get("zzz")
        self.assertEqual(game_art.resolve_game_icon_path(zzz).name, "zzz_icon.png")
        self.assertEqual(game_art.resolve_game_logo_path(zzz).name, "zzz_logo.png")

        cache = theme.BoundedPixmapCache(max_items=16)
        for i in range(20):
            cache[f"k{i}"] = i
        self.assertEqual(len(cache), 16)
        self.assertNotIn("k0", cache)
        self.assertIn("k19", cache)
        # Access k4 to refresh it, then insert one more -> k5 evicted instead of k4
        _ = cache["k4"]
        cache["k20"] = 20
        self.assertIn("k4", cache)
        self.assertNotIn("k5", cache)

    def test_safe_opengl_opt_out_and_relaunch_env_pop(self):
        with mock.patch.dict(os.environ, {"OPENGACHA_SAFE_GL": "0", "QT_OPENGL": "software"}, clear=False):
            self.assertFalse(cfg.should_use_safe_opengl())
        with mock.patch.dict(os.environ, {"OPENGACHA_SAFE_GL": "", "OPENZENLESS_SAFE_GL": "0"}, clear=False):
            self.assertFalse(cfg.should_use_safe_opengl())
        with mock.patch.dict(os.environ, {"OPENGACHA_SAFE_GL": "1"}, clear=False):
            self.assertTrue(cfg.should_use_safe_opengl())

        # Helper source must pop None env keys so Restart Normally drops QT_OPENGL=software
        self.assertIn("if v is None:", relaunch._HELPER_SOURCE)
        self.assertIn("env.pop(str(k), None)", relaunch._HELPER_SOURCE)
        plan = diagnostics.restart_plan(safe_gl=False)
        self.assertEqual(plan["env"]["OPENGACHA_SAFE_GL"], "0")
        self.assertEqual(plan["env"]["OPENZENLESS_SAFE_GL"], "0")
        self.assertIsNone(plan["env"]["QT_OPENGL"])

    def test_patch_diff_preserves_previous_baseline_path(self):
        old_raw = _build_res_dat(44, assets=[(0, 1111)], bundles=[(0, 1001, 0xAA, 0, 0, 0)], blocks=[9001, 9003], children=[0] * 270_000)
        new_raw = _build_res_dat(44, assets=[(0, 2222)], bundles=[(0, 1002, 0xBB, 0, 0, 0)], blocks=[9001, 8002], children=[0] * 270_000)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "build"
            root.mkdir()
            cur = Path(td) / "local_res.dat"
            state = Path(td) / "state"
            cur.write_bytes(old_raw)
            r1 = diff.check_for_patch_diff(root, state_dir=state, current_path=cur, refresh=False, include_mapped=False)
            self.assertEqual(r1["status"], "first_run")
            cur.write_bytes(new_raw)
            r2 = diff.check_for_patch_diff(root, state_dir=state, current_path=cur, refresh=False, include_mapped=False)
            self.assertEqual(r2["status"], "update")
            prev_p = Path(r2["previous_baseline_path"])
            self.assertTrue(prev_p.is_file())
            self.assertEqual(prev_p.read_bytes(), old_raw)

    def test_viewer3d_paintgl_drains_gl_errors(self):
        src = (ROOT / "openzenless" / "viewer3d.py").read_text(encoding="utf-8")
        paint_idx = src.index("def paintGL(self):")
        clear_idx = src.index("gl.glClearColor", paint_idx)
        self.assertIn("self._drain_gl_errors()", src[paint_idx:clear_idx])


class RustPhase4BridgeTests(unittest.TestCase):
    def test_get_rust_engine_info_and_dump_oz_index_fast_unit(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            blk = base / "123.blk"
            blk.write_bytes(b"blk")
            out_j = base / "idx.jsonl"
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **_kw):
                seen_cmds.append(list(cmd))
                if "games" in cmd:
                    return mock.MagicMock(
                        returncode=0,
                        stdout=json.dumps({"engine": "opengacha-rs", "version": "2.0.0", "games": []}),
                        stderr="",
                    )
                out_p = Path(cmd[cmd.index("--out") + 1])
                out_p.write_text('{"k":"cab","blk":"123.blk","cab":"CAB-1","off":0,"meshes":0,"deps":[]}\n', encoding="utf-8")
                return mock.MagicMock(returncode=0, stdout="Dumped OZ index\n", stderr="")

            rust_bridge._RUST_INFO_CACHE.clear()
            with (
                mock.patch.object(rust_bridge, "find_rust_bin", return_value=Path("/fake/opengacha-rs")),
                mock.patch.object(rust_bridge.subprocess, "run", side_effect=fake_run),
            ):
                info = rust_bridge.get_rust_engine_info(use_cache=False)
                self.assertEqual(info["engine"], "opengacha-rs")
                ok = rust_bridge.dump_oz_index_fast([blk], out_j, base_dir=base)
                self.assertTrue(ok)
                self.assertIn("dump-index", seen_cmds[-1])
                self.assertIn("--game", seen_cmds[-1])

    def test_live_opengacha_rs_games_json(self):
        bin_p = ROOT / "target" / "release" / ("opengacha-rs.exe" if cfg.is_windows() else "opengacha-rs")
        if not bin_p.is_file():
            self.skipTest("target/release/opengacha-rs not built")
        proc = subprocess.run([str(bin_p), "games", "--json"], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc["engine"], "opengacha-rs")
        self.assertEqual(doc["version"], "2.6.2")
        self.assertIn("Native OZ Indexer (dump-index)", doc["capabilities"])
        self.assertIn("Native ShaderLab Extractor", doc["capabilities"])
        self.assertIn("Native Rigged Character/Map Scene GLB", doc["capabilities"])
        self.assertIn("Wwise IMA ADPCM + Extensible PCM", doc["capabilities"])
        self.assertIn("UnityFS", doc["capabilities"])


class RustPhase5ZeroCliTests(unittest.TestCase):
    def test_shader_type_is_rust_native(self):
        self.assertIn("Shader", rust_bridge.RUST_NATIVE_CONVERT_TYPES)

    def test_character_map_and_shader_exports_work_without_legacy_cli(self):
        from openzenless import exporters

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            blk = base / "1001.blk"
            blk.write_bytes(b"blk")
            out_dir = base / "out"
            out_dir.mkdir()

            def fake_scene_glb(_blks, scene_out, **_kw):
                scene_out = Path(scene_out)
                scene_out.parent.mkdir(parents=True, exist_ok=True)
                scene_out.write_bytes(b"glTF" + b"\x00" * 32)
                return scene_out

            fake_char = {
                "TestAgent": {
                    "prefab_blk": str(blk),
                    "prefab_cab": "cab-1",
                    "prefab_key": "deadbeef",
                    "mesh_blks": [str(blk)],
                    "anim_blks": [],
                    "anim_keys": [],
                }
            }
            fake_map = {
                "TestMap": {
                    "base_scene": {"blk": str(blk), "cab": "cab-map"},
                    "extra_scenes": [],
                    "streaming": {},
                }
            }
            with (
                mock.patch.object(cfg, "can_run_cli", return_value=False),
                mock.patch.object(cfg, "find_blender", return_value=None),
                mock.patch.object(rust_bridge, "is_rust_accelerator_available", return_value=True),
                mock.patch.object(rust_bridge, "export_scene_glb_fast", side_effect=fake_scene_glb),
                mock.patch.object(exporters, "load_oz_character_index", return_value=fake_char),
                mock.patch.object(exporters, "load_oz_map_index", return_value=fake_map),
                mock.patch.object(exporters, "load_shader_blocks", return_value=[str(blk)]),
                mock.patch.object(exporters, "ensure_required_blks", return_value=[blk]),
                mock.patch.object(exporters, "export_blks_batch", return_value=0) as mock_batch,
            ):
                rc_char = exporters.export_character_full("TestAgent", out_dir=out_dir, game_root=base)
                self.assertEqual(rc_char, 0)
                self.assertTrue((out_dir / "TestAgent" / "TestAgent.glb").is_file())

                rc_map = exporters.export_scene_map("TestMap", out_dir=out_dir, game_root=base)
                self.assertEqual(rc_map, 0)
                self.assertTrue((out_dir / "TestMap" / "TestMap.glb").is_file())

                # Shader export invokes native Rust batch and creates shaders_index.json without CLI
                sh_dir = out_dir / "Shaders"
                sh_dir.mkdir(parents=True, exist_ok=True)
                (sh_dir / "Toon.shader").write_text('Shader "ZZZ/Toon" { SubShader { Pass { Name "ForwardBase" } } }\n', encoding="utf-8")
                rc_sh = exporters.export_game_shaders(out_dir, game_root=base)
                self.assertEqual(rc_sh, 0)
                self.assertTrue(mock_batch.called)
                self.assertTrue((sh_dir / "shaders_index.json").is_file())


class OffscreenQtLauncherAndMemoryTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("PySide6") is not None, "PySide6 not installed")
    def test_launcher_gating_lazy_viewer_and_rss_budget(self):
        script = r"""
import os, sys, tempfile
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from openzenless import config as cfg
from openzenless import gui as zzz_gui
from opengacha import installer, theme
from opengacha.launcher_gui import build_launcher_window_class
from opengacha.registry import GameRegistry

with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    cfg.GAMES_DIR = base / "games"
    cfg.TOOLS_DIR = base / "tools"
    cfg.CACHE_DIR = base / "cache"
    cfg.CONFIG_DIR = base / "config"
    cfg.CONFIG_FILE = cfg.CONFIG_DIR / "config.json"

    app = QApplication(sys.argv)
    theme.configure_low_ram_qt(app)
    app.setStyleSheet(theme.ENDFIELD_QSS)

    reg = GameRegistry(discover_external=False)
    LauncherCls = build_launcher_window_class()
    with mock.patch.object(installer, "_find_bundled_rust_source", return_value=None):
        lwin = LauncherCls(registry=reg)
        lwin.show()
        app.processEvents()
        assert not lwin.btn_launch.isEnabled(), "Launch must stay locked before required install"
        assert "LOCKED" in lwin.btn_launch.text()
        zzz_card = lwin._game_cards["zzz"]
        assert not zzz_card.icon_lbl.pixmap().isNull(), "Game card must render real ZZZ icon pixmap"
        assert not lwin.hero_logo_lbl.pixmap().isNull(), "Launcher hero must render ZZZ wordmark logo pixmap"

        # Simulate installed required state -> launch must unlock
        fake_rs = base / "opengacha-rs"
        fake_rs.write_bytes(b"rs")
        with (
            mock.patch.object(installer, "_find_bundled_rust_source", return_value=fake_rs),
            mock.patch.object(installer, "_verify_rust_binary", return_value=True),
        ):
            installer.install_required_components("zzz", registry=reg)
        lwin.refresh_all()
        app.processEvents()
        assert lwin.btn_launch.isEnabled(), "Launch must unlock once required components are installed"
        assert "LOCKED" not in lwin.btn_launch.text()
        launcher_rss = theme.get_process_rss_mb()
        lwin.close()

    # Check ZZZ studio lazy 3D viewer & cropped logo
    os.environ["_OG_BUILD_ONLY"] = "1"
    try:
        _bf, BlkExplorerCls = zzz_gui.launch_gui(base)
    finally:
        os.environ.pop("_OG_BUILD_ONLY", None)
    swin = BlkExplorerCls(base)
    swin.show()
    app.processEvents()
    from openzenless import rust_bridge as _rb
    with mock.patch.object(_rb, "is_rust_accelerator_available", return_value=True):
        swin._refresh_version_badge()
        assert "Rust" in swin.status_tools_pill.text(), f"Expected Rust pill, got {swin.status_tools_pill.text()}"
    assert swin.viewer_widget is None, "3D Viewer must be lazy-loaded, not created at startup"
    assert isinstance(swin._pix_cache, theme.BoundedPixmapCache)
    studio_rss = theme.get_process_rss_mb()
    swin.close()
    print(f"RSS_LAUNCHER_MB={launcher_rss:.1f} RSS_STUDIO_MB={studio_rss:.1f}")
    assert launcher_rss < 400.0, f"Launcher RSS too high: {launcher_rss:.1f} MB"
    assert studio_rss < 400.0, f"Studio RSS too high: {studio_rss:.1f} MB"
"""
        proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("RSS_LAUNCHER_MB=", proc.stdout)
        print(f"\n[Offscreen Qt Check] {proc.stdout.strip()}")

    @unittest.skipUnless(importlib.util.find_spec("PySide6") is not None, "PySide6 not installed")
    def test_windows_never_grow_on_click_or_long_text(self):
        script = r"""
import os, sys, tempfile
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication
from openzenless import config as cfg
from openzenless import gui as zzz_gui
from opengacha import installer, theme
from opengacha.launcher_gui import build_launcher_window_class
from opengacha.registry import GameRegistry

with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    cfg.GAMES_DIR = base / "games"
    cfg.TOOLS_DIR = base / "tools"
    cfg.CACHE_DIR = base / "cache"
    cfg.CONFIG_DIR = base / "config"
    cfg.CONFIG_FILE = cfg.CONFIG_DIR / "config.json"

    app = QApplication(sys.argv)
    theme.configure_low_ram_qt(app)
    app.setStyleSheet(theme.ENDFIELD_QSS)

    def pump():
        app.processEvents()
        app.processEvents()

    # 1. OpenGachaLauncherWindow
    reg = GameRegistry(discover_external=False)
    LauncherCls = build_launcher_window_class()
    with mock.patch.object(installer, "_find_bundled_rust_source", return_value=None):
        lwin = LauncherCls(registry=reg)
        lwin.show()
        pump()
        assert lwin.width() <= 1180, f"Launcher initial width too large: {lwin.width()}"
        assert lwin.minimumSizeHint().width() <= 960, (
            f"Launcher initial minSizeHint width too large: {lwin.minimumSizeHint().width()}"
        )
        lwin.hero_meta.setText("DIR // " + "/very/long/install/path" * 10)
        lwin.prog_lbl.setText("DOWNLOADING: https://example.com/" + "a" * 180)
        lwin.select_game("zzz")
        lwin.btn_console.setChecked(True)
        pump()
        assert lwin.width() <= 1180, f"Launcher grew after updates: {lwin.width()}"
        assert lwin.minimumSizeHint().width() <= 960, (
            f"Launcher minSizeHint grew after updates: {lwin.minimumSizeHint().width()}"
        )
        print(f"LAUNCHER_OK size=({lwin.width()},{lwin.height()}) minHint=({lwin.minimumSizeHint().width()},{lwin.minimumSizeHint().height()})")
        lwin.close()

    # 2. BlkExplorerWindow
    os.environ["_OG_BUILD_ONLY"] = "1"
    try:
        _bf, BlkExplorerCls = zzz_gui.launch_gui(base)
    finally:
        os.environ.pop("_OG_BUILD_ONLY", None)
    swin = BlkExplorerCls(base)
    swin.resize(1200, 700)
    swin.show()
    pump()
    assert swin.minimumSizeHint().width() <= 960, (
        f"Studio initial minSizeHint width too large: {swin.minimumSizeHint().width()}"
    )
    assert swin.minimumSizeHint().height() <= 600, (
        f"Studio initial minSizeHint height too large: {swin.minimumSizeHint().height()}"
    )

    swin.basic_title.setText("Avatar_Female_Size02_" + "VeryLongToken_" * 12)
    swin.basic_subtitle.setText("CHARACTERS • " + "VeryLongId_" * 15)
    swin.basic_out_lbl.setText("Export To: " + "/long/export/folder" * 10)
    swin._set_stat_cards([
        ("Variant Group", "Avatar_" + "X" * 120),
        ("Local Sources", "148/148 .blk (2.45 GB) — " + "Y" * 100),
        ("Meshes", "124 mesh • 98 .blk"),
        ("Signature", "Deep Sea Visitor — " + "Z" * 100),
    ])
    swin.btn_basic_more.setEnabled(True)
    swin.btn_basic_more.setChecked(True)
    swin.sprite_gallery.setVisible(True)
    pump()
    assert swin.width() == 1200, f"Studio width grew on detail/more/sprite: {swin.width()}"
    assert swin.height() <= 700, f"Studio height grew on detail/more/sprite: {swin.height()}"
    assert swin.minimumSizeHint().height() <= 680, (
        f"Studio minSizeHint height too large with More+SpriteGallery: {swin.minimumSizeHint().height()}"
    )

    swin.toast_banner.show_toast("Queued " + "A" * 215, kind="success", action_text="Open Folder", action_cb=lambda: None)
    pump()
    assert swin.width() == 1200, f"Studio width grew on long toast: {swin.width()}"
    assert swin.minimumSizeHint().width() <= 960, (
        f"Studio minSizeHint width grew on long toast: {swin.minimumSizeHint().width()}"
    )
    swin.toast_banner.hide()

    swin._toggle_queue_drawer(True)
    swin.queue_summary_lbl.setText("Running 1/12 — " + "VeryLongTaskTitle_" * 10)
    pump()
    assert swin.width() == 1200, f"Studio width grew on queue drawer: {swin.width()}"
    assert swin.minimumSizeHint().width() <= 960, (
        f"Studio minSizeHint width grew on queue drawer: {swin.minimumSizeHint().width()}"
    )
    swin._toggle_queue_drawer(False)

    swin._switch_mode(1)
    swin.tabs.setCurrentIndex(1)
    swin.preview_img.setPixmap(QPixmap(2048, 2048))
    pump()
    assert swin.width() == 1200, f"Studio width grew on 2048px preview: {swin.width()}"
    assert swin.height() <= 700, f"Studio height grew on 2048px preview: {swin.height()}"

    swin._switch_mode(2)
    vw = swin.viewer_widget
    vw.btn_weapons.setVisible(True)
    vw.btn_extract_fx.setVisible(True)
    vw.btn_lights.setVisible(True)
    vw.anim_bar_widget.setVisible(True)
    vw.anim_combo.addItem("A" * 90)
    vw.face_anim_combo.addItem("F" * 90)
    pump()
    assert swin.width() == 1200, f"Studio width grew in 3D Studio mode: {swin.width()}"
    assert swin.minimumSizeHint().width() <= 980, (
        f"Studio minSizeHint width grew in 3D Studio mode: {swin.minimumSizeHint().width()}"
    )
    print(f"STUDIO_OK size=({swin.width()},{swin.height()}) minHint=({swin.minimumSizeHint().width()},{swin.minimumSizeHint().height()})")
    swin.close()
"""
        proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("LAUNCHER_OK", proc.stdout)
        self.assertIn("STUDIO_OK", proc.stdout)
        print(f"\n[Offscreen Qt Resize Guard] {proc.stdout.strip()}")


class BatchExportProgressAndWorkersTests(unittest.TestCase):
    def test_parse_progress_hint_formats(self):
        from openzenless.task_queue import _parse_progress_hint

        self.assertEqual(_parse_progress_hint("[14/68] Unpacked file.pck"), 20)
        self.assertEqual(_parse_progress_hint("Unpacked 2159 entries (mapped so far: 74696/383664)"), 19)
        self.assertEqual(_parse_progress_hint("Shader batch 3/10"), 30)
        self.assertEqual(_parse_progress_hint("Progress 42%"), 42)
        self.assertIsNone(_parse_progress_hint("No ratio here"))

    def test_audio_pck_reports_mapped_total_and_parallel_progress(self):
        from openzenless import exporters

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pck1 = base / "a.pck"
            pck2 = base / "b.pck"
            pck1.write_bytes(b"pck")
            pck2.write_bytes(b"pck")
            out_dir = base / "out"
            logs: list[str] = []

            class _FakeMapper:
                source_path = base / "fake.ozam"

                def stats(self):
                    return {"source_format": "native_ozam", "ext_key_count": 300, "wem_key_count": 100}

            with (
                mock.patch.object(exporters, "_ensure_audio_tools", return_value=False),
                mock.patch.object(exporters, "load_wwise_mapper", return_value=_FakeMapper()),
                mock.patch.object(
                    exporters.rust_bridge,
                    "extract_pck_openzenless_fast",
                    return_value={"entries_extracted": 5, "bnk_wems": 1, "mapped": 4, "wav_failed": 0},
                ),
            ):
                rc = exporters.export_audio_pck(
                    base, out_dir, use_wwise_map=True, decode_wav=False, extract_bnk=True, workers=2, log_cb=logs.append
                )
            self.assertEqual(rc, 0)
            joined = "\n".join(logs)
            self.assertIn("[1/2]", joined)
            self.assertIn("[2/2]", joined)
            self.assertIn("(mapped so far: 4/400)", joined)
            self.assertIn("(mapped so far: 8/400)", joined)
            self.assertIn("Audio Map matched: 8/400", joined)

    @unittest.skipUnless(importlib.util.find_spec("PySide6") is not None, "PySide6 not installed")
    def test_offscreen_export_dialog_workers_unlocked_and_progress_bar(self):
        script = r"""
import os, sys, tempfile
from pathlib import Path
from unittest import mock
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["OPENZENLESS_TELEMETRY_NO_SEND"] = "1"
from PySide6.QtWidgets import QApplication, QLabel
from openzenless import config as cfg, gui as zgui

with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    (base / "Blocks").mkdir()
    (base / "Audio").mkdir()
    cfg.CACHE_DIR = base / "cache"
    cfg.CONFIG_DIR = base / "config"
    cfg.CONFIG_FILE = cfg.CONFIG_DIR / "config.json"

    app = QApplication(sys.argv)
    os.environ["_OG_BUILD_ONLY"] = "1"
    try:
        _bf, BlkExplorerCls = zgui.launch_gui(base)
    finally:
        os.environ.pop("_OG_BUILD_ONLY", None)
    win = BlkExplorerCls(base)
    # Trigger ExportDialog class lookup via open_batch_export_dialog monkeypatch
    captured = {}
    from PySide6.QtWidgets import QDialog
    def _cap(self):
        captured["dlg"] = self
        return QDialog.Rejected
    with mock.patch.object(QDialog, "exec", _cap):
        win.open_batch_export_dialog()
    dlg = captured["dlg"]
    for scope in ("audio", "full", "map", "fonts", "assets"):
        idx = dlg.scope_combo.findData(scope)
        dlg.scope_combo.setCurrentIndex(idx)
        app.processEvents()
        assert dlg.spin_workers.isEnabled(), f"spin_workers disabled on scope {scope}"
    labels = [w.text() for w in dlg.findChildren(QLabel)]
    assert "Workers:" in labels, f"Missing 'Workers:' label in {labels}"
    dlg._on_log_line("[5/10] Unpacked 10 entries (mapped so far: 50/100)")
    assert dlg.progress_bar.value() == 50, dlg.progress_bar.value()
    dlg.close()
    win.close()
print("EXPORT_DIALOG_OK")
"""
        proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("EXPORT_DIALOG_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
