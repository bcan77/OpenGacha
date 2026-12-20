"""Windows compatibility regression tests for paths, stdio, launcher, updater, and bootstrap."""
from __future__ import annotations

import sys
import errno
import os
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from openzenless import config as cfg
from openzenless import diagnostics, relaunch, updater


ROOT = Path(__file__).resolve().parent.parent


class EnvPathTests(unittest.TestCase):
    def test_env_path_strips_quotes_and_expands_tokens(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "Game Root"
            target.mkdir()
            with mock.patch.dict(os.environ, {"OZ_TEST_PATH": f'"{target}"'}, clear=False):
                self.assertEqual(cfg.env_path("OZ_TEST_PATH"), target)
            with mock.patch.dict(os.environ, {"OZ_TEST_PATH": f"  '{target}'  "}, clear=False):
                self.assertEqual(cfg.env_path("OZ_TEST_PATH"), target)
            with mock.patch.dict(os.environ, {"OZ_TEST_PATH": '""'}, clear=False):
                self.assertIsNone(cfg.env_path("OZ_TEST_PATH"))
            with mock.patch.dict(os.environ, {"OZ_TEST_BASE": td, "OZ_TEST_PATH": "$OZ_TEST_BASE/child"}, clear=False):
                self.assertEqual(cfg.env_path("OZ_TEST_PATH"), Path(td) / "child")

    def test_game_root_and_update_target_accept_quoted_env_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ZZZ Game Root"
            root.mkdir()
            with mock.patch.dict(os.environ, {"ZZZ_GAME_ROOT": f'"{root}"'}, clear=False):
                self.assertEqual(cfg.detect_default_game_root(), root)
                self.assertTrue(cfg.has_saved_game_root())

            launcher = Path(td) / "OpenZenless Launcher.exe"
            launcher.write_bytes(b"exe")
            with mock.patch.dict(os.environ, {"OPENZENLESS_LAUNCHER_EXE": f'"{launcher}"'}, clear=False):
                with mock.patch.object(cfg, "is_windows", return_value=True), mock.patch.object(cfg, "is_linux", return_value=False):
                    self.assertEqual(updater.current_update_target(), launcher)
                    plan = diagnostics.restart_plan(safe_gl=True)
                    self.assertEqual(plan["kind"], "launcher")
                    self.assertEqual(plan["command"], [str(launcher), "--safe-gl"])


class StdioHardeningTests(unittest.TestCase):
    def test_reconfigures_existing_streams_to_utf8_with_replacement(self):
        class FakeStream:
            def __init__(self):
                self.calls = []

            def reconfigure(self, **kwargs):
                self.calls.append(kwargs)

        out, err = FakeStream(), FakeStream()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            cfg.ensure_stdio_handles()
        self.assertEqual(out.calls, [{"encoding": "utf-8", "errors": "replace"}])
        self.assertEqual(err.calls, [{"encoding": "utf-8", "errors": "replace"}])

    def test_redirects_missing_pythonw_streams_to_utf8_log(self):
        old_handle = cfg._STDIO_LOG_FH
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "openzenless.log"
            try:
                cfg._STDIO_LOG_FH = None
                with mock.patch.dict(os.environ, {"OPENZENLESS_LAUNCH_LOG": str(log_path)}, clear=False):
                    with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
                        cfg.ensure_stdio_handles()
                        self.assertIs(sys.stdout, sys.stderr)
                        sys.stdout.write("héllo ✓\n")
                        sys.stdout.flush()
                self.assertIn("héllo ✓", log_path.read_text(encoding="utf-8"))
            finally:
                if cfg._STDIO_LOG_FH is not None and not cfg._STDIO_LOG_FH.closed:
                    cfg._STDIO_LOG_FH.close()
                cfg._STDIO_LOG_FH = old_handle


class UpdaterCompatTests(unittest.TestCase):
    def test_directory_writable_checks_real_write_access(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertTrue(updater._directory_writable(Path(td)))
            self.assertFalse(updater._directory_writable(Path(td) / "missing"))
            f = Path(td) / "file"
            f.write_bytes(b"x")
            self.assertFalse(updater._directory_writable(f))
        with mock.patch.object(updater.tempfile, "mkstemp", side_effect=PermissionError("denied")):
            with tempfile.TemporaryDirectory() as td:
                self.assertFalse(updater._directory_writable(Path(td)))

    def test_helper_replace_falls_back_when_cross_device_replace_fails(self):
        compile(relaunch._HELPER_SOURCE, "<relaunch-helper>", "exec")
        ns: dict = {"__name__": "oz_helper_test"}
        exec(compile(relaunch._HELPER_SOURCE, "<relaunch-helper>", "exec"), ns)
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "download.bin"
            dst = base / "OpenZenless.exe"
            src.write_bytes(b"new-binary")
            dst.write_bytes(b"old-binary")
            real_replace = os.replace
            state = {"calls": 0}

            def flaky_replace(a, b):
                state["calls"] += 1
                if state["calls"] == 1:
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                return real_replace(a, b)

            with mock.patch.object(os, "replace", side_effect=flaky_replace):
                ns["_replace_file"](str(src), str(dst))
            self.assertEqual(dst.read_bytes(), b"new-binary")
            self.assertEqual(state["calls"], 2)
            self.assertEqual(list(base.glob(".OpenZenless.exe.oznew-*")), [])


class WindowsBootstrapStaticTests(unittest.TestCase):
    def test_run_bat_uses_utf8_codepage_sysnative_and_safe_launch(self):
        txt = (ROOT / "run.bat").read_text(encoding="utf-8", errors="replace")
        self.assertIn("chcp 65001", txt)
        self.assertIn("Sysnative", txt)
        self.assertIn("where python3", txt)
        self.assertIn("!PS_EXE!", txt)
        self.assertIn("!CURL_EXE!", txt)
        self.assertIn('start "" "!VENV_PYW!"', txt)
        self.assertIn(r'"!VENV_PY!" "!HERE!\opengacha.py" !APP_ARGS!', txt)
        self.assertNotIn('for /f "tokens=*" %%A in ("%APP_ARGS%")', txt)
        self.assertNotIn('if /i "%APP_ARGS%"=="gui"', txt)
        self.assertLess(txt.index(":args_done"), txt.index("setlocal EnableDelayedExpansion"))
        self.assertGreater(txt.index("setlocal EnableDelayedExpansion"), txt.index("set \"APP_ARGS=%APP_ARGS% %1\""))
        self.assertIn("setlocal DisableDelayedExpansion", txt)

    def test_launcher_manifest_and_windows_quoting_rules(self):
        manifest = ROOT / "packaging" / "win_launcher.manifest"
        tree = ET.parse(manifest)
        body = manifest.read_text(encoding="utf-8")
        self.assertEqual(tree.getroot().tag.endswith("assembly"), True)
        for token in ("asInvoker", "PerMonitorV2", "longPathAware", "supportedOS"):
            self.assertIn(token, body)
        build = (ROOT / "packaging" / "build_windows_exe.sh").read_text(encoding="utf-8")
        self.assertIn('1 24 "win_launcher.manifest"', build)
        self.assertIn("packaging/win_launcher.manifest", build)

        src = (ROOT / "packaging" / "win_launcher.cpp").read_text(encoding="utf-8", errors="replace")
        self.assertIn("backslashes * 2 + 1", src)
        self.assertIn("backslashes * 2", src)
        self.assertIn("SystemExePathW", src)
        self.assertIn("RunCmdWaitW", src)
        self.assertIn("RunCmdPipedHiddenW", src)
        self.assertIn("CREATE_NO_WINDOW", src)
        self.assertIn("RT_RCDATA", src)
        self.assertIn("IMAGE_DIRECTORY_ENTRY_SECURITY", src)
        self.assertNotIn("-ExecutionPolicy Bypass", src)
        self.assertNotIn("OpenZenless Error", src)
        self.assertNotIn("OpenZenless Startup Error", src)
        self.assertNotIn("OpenZenless Launch Error", src)
        self.assertIn('101 RCDATA "payload.zip"', build)
        self.assertIn("sign_windows.sh", build)

        helper = (ROOT / "openzenless" / "relaunch.py").read_text(encoding="utf-8", errors="replace")
        self.assertIn("_replace_file", helper)
        self.assertIn("winerror", helper)


if __name__ == "__main__":
    unittest.main()
