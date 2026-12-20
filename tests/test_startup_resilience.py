"""Tests for Windows/Linux startup resilience, PC game path detection, instant prebuilt index, and telemetry retries."""
from __future__ import annotations

import io
import json
import re
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.error

from openzenless import config as cfg
from openzenless import indexer, telemetry


class RunBatStaticTests(unittest.TestCase):
    def test_run_bat_uses_sys32_tar_launch_log_and_safe_expansion(self):
        bat = Path(__file__).resolve().parent.parent / "run.bat"
        txt = bat.read_text(encoding="utf-8", errors="replace")
        self.assertIn(r'!SYS32!\tar.exe', txt)
        self.assertIn("LAUNCH_LOG", txt)
        self.assertIn(":fail_setup", txt)
        self.assertIn(":check_py", txt)
        # Ensure UV_ZIP and VCREDIST_EXE are defined at top-level before :parse_args / any block
        hdr_end = txt.find(":parse_args")
        self.assertGreater(hdr_end, 0)
        self.assertIn('set "UV_ZIP=%DATA_DIR%\\uv-win.zip"', txt[:hdr_end])
        self.assertIn('set "VCREDIST_EXE=%DATA_DIR%\\vc_redist.x64.exe"', txt[:hdr_end])
        # Verify no variable assigned inside `if (...)` is referenced via %VAR% inside that same block
        self.assertNotIn("%UV_DL_OK%", txt)
        self.assertNotIn("%UV_EXT_OK%", txt)
        # Requirements changes must trigger a pip update instead of reusing a stale shared venv
        self.assertIn("REQ_HASH_FILE", txt)
        self.assertIn(":req_hash_matches", txt)
        self.assertIn(":write_req_hash", txt)
        self.assertIn(":install_reqs", txt)
        self.assertLess(txt.index(":req_hash_matches"), txt.index(":ready_venv"))
        # VC++ redist checks must cover ARM64 as well as x64 and normalize WOW64 architecture
        self.assertLess(txt.index('set "WIN_ARCH=%PROCESSOR_ARCHITECTURE%"'), txt.index(":parse_args"))
        self.assertIn("vc_redist.arm64.exe", txt)
        self.assertIn(":ensure_vcredist", txt)
        self.assertIn("Microsoft.VCRedist.2015+.arm64", txt)
        self.assertLess(txt.index(":ensure_vcredist"), txt.index(":fail_setup"))


class WindowsLauncherStaticTests(unittest.TestCase):
    def test_launcher_forwards_repair_and_writes_crash_reports(self):
        src = (Path(__file__).resolve().parent.parent / "packaging" / "win_launcher.cpp").read_text(encoding="utf-8", errors="replace")
        self.assertIn("WriteLauncherCrashReportW", src)
        self.assertIn('flag_repair ? L" --repair" : L""', src)
        self.assertIn("crash_reports", src)

    def test_launcher_and_config_share_extended_vm_display_tokens(self):
        from openzenless import config as cfg
        launcher = (Path(__file__).resolve().parent.parent / "packaging" / "win_launcher.cpp").read_text(encoding="utf-8", errors="replace")
        for tok in ("standard vga", "basic display", "svga", "qemu", "parsec", "teamviewer", "virtual display"):
            self.assertIn(tok, cfg._WINDOWS_VM_DISPLAY_TOKENS)
            self.assertIn(f'L"{tok}"', launcher)

    def test_handled_error_paths_capture_user_visible_messages(self):
        gui_src = (Path(__file__).resolve().parent.parent / "openzenless" / "gui.py").read_text(encoding="utf-8", errors="replace")
        for token in (
            "Export failed (",
            "Asset map failed",
            "Tool installation failed",
            "CDN info query failed",
            "CDN download failed",
            "ADB install failed",
            "Wireless ADB failed",
            "ADB import failed",
            "3D viewer dependency install failed",
            "OpenGacha startup failed",
        ):
            self.assertIn(token, gui_src)
        panels_src = (Path(__file__).resolve().parent.parent / "openzenless" / "ui_panels.py").read_text(encoding="utf-8", errors="replace")
        self.assertIn("report_handled_error", panels_src)
        cli_src = (Path(__file__).resolve().parent.parent / "openzenless" / "cli.py").read_text(encoding="utf-8", errors="replace")
        self.assertIn("Phone import failed", cli_src)
        self.assertIn("CLI {cmd} failed", cli_src)


class PcGameDetectionTests(unittest.TestCase):
    def test_rejects_home_drive_root_and_unrelated_dirs(self):
        self.assertFalse(cfg.is_valid_game_root(Path.home()))
        self.assertFalse(cfg.is_valid_game_root(Path.home().parent))
        self.assertFalse(cfg.is_valid_game_root(Path(Path.home().anchor)))
        with tempfile.TemporaryDirectory() as td:
            unrelated = Path(td) / "RandomUserDocs"
            (unrelated / "SubA" / "SubB" / "SubC").mkdir(parents=True)
            (unrelated / "SubA" / "SubB" / "SubC" / "mod.pck").write_bytes(b"AKPK")
            self.assertFalse(cfg.is_valid_game_root(unrelated))

    def test_accepts_pc_hoyoplay_epic_and_persistent_layouts(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)

            # 1. HoYoPlay parent folder -> games/ZenlessZoneZero Game/...
            hyp = tmp / "HoYoPlay"
            hyp_sa = hyp / "games" / "ZenlessZoneZero Game" / "ZenlessZoneZero_Data" / "StreamingAssets"
            (hyp_sa / "Blocks").mkdir(parents=True)
            (hyp_sa.parent / "Persistent" / "Blocks").mkdir(parents=True)
            self.assertTrue(cfg.is_valid_game_root(hyp))
            self.assertEqual(cfg.resolve_files_root(hyp), hyp_sa)
            blk_dirs = cfg.find_blk_dirs(hyp)
            self.assertIn(hyp_sa / "Blocks", blk_dirs)
            self.assertIn(hyp_sa.parent / "Persistent" / "Blocks", blk_dirs)

            # 2. Epic Games layout -> ZenlessZoneZero/ZenlessZoneZero Game/...
            epic = tmp / "EpicZZZ"
            epic_sa = epic / "ZenlessZoneZero" / "ZenlessZoneZero Game" / "ZenlessZoneZero_Data" / "StreamingAssets"
            (epic_sa / "Blocks").mkdir(parents=True)
            self.assertTrue(cfg.is_valid_game_root(epic))
            self.assertEqual(cfg.resolve_files_root(epic), epic_sa)

            # 3. Persistent-only Blocks under ZenlessZoneZero_Data
            pers = tmp / "PersistOnly"
            (pers / "ZenlessZoneZero_Data" / "StreamingAssets").mkdir(parents=True)
            (pers / "ZenlessZoneZero_Data" / "Persistent" / "Blocks").mkdir(parents=True)
            self.assertTrue(cfg.is_valid_game_root(pers))


class InstantPrebuiltIndexTests(unittest.TestCase):
    def test_has_asset_map_unpacks_prebuilt_for_full_pc_install(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pc_root = tmp / "ZenlessZoneZero Game"
            sa = pc_root / "ZenlessZoneZero_Data" / "StreamingAssets"
            (sa / "Blocks").mkdir(parents=True)
            cache_dir = tmp / "cache"
            ext_root = tmp / "ext"
            with (
                mock.patch.object(cfg, "CACHE_DIR", cache_dir),
                mock.patch.object(cfg, "EXTRACTOR_ROOT", ext_root),
            ):
                self.assertTrue(indexer.has_asset_map(pc_root))
                self.assertTrue((cache_dir / "asset_map" / "oz_characters_index.json").is_file())
                self.assertTrue((cache_dir / "asset_map" / "oz_maps_index.json").is_file())


class TelemetryResilienceTests(unittest.TestCase):
    def test_telemetry_retries_once_on_transient_error_and_uses_10s_timeout(self):
        seen_timeouts: list[float] = []
        calls = {"n": 0}

        class _Resp:
            status = 200

            def read(self):
                return json.dumps({"ok": True, "day": "2026-12-16"}).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        def fake_urlopen(req, timeout=0):
            seen_timeouts.append(float(timeout))
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.URLError("transient dns timeout")
            return _Resp()

        with (
            mock.patch.object(cfg, "is_telemetry_enabled", return_value=True),
            mock.patch.object(cfg, "get_last_dau_ping_day", return_value=""),
            mock.patch.object(cfg, "set_last_dau_ping_day"),
            mock.patch.object(cfg, "get_or_create_anonymous_salt", return_value="testsalt"),
            mock.patch.object(telemetry.urllib.request, "urlopen", side_effect=fake_urlopen),
        ):
            res = telemetry.send_daily_active_ping(app_version="1.5.0")

        self.assertEqual(res.get("status"), "ok")
        self.assertEqual(calls["n"], 2)
        self.assertTrue(all(t >= 10.0 for t in seen_timeouts))


if __name__ == "__main__":
    unittest.main()
