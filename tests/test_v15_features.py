"""Tests for in-app updates, Diagnostics & Repair Center, and automatic What's New detection."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from openzenless import config as cfg, diagnostics, diff, relaunch, updater
from tests.test_diff import _build_res_dat


class _FakeDownloadResponse:
    def __init__(self, data: bytes, headers: dict | None = None):
        self._data = data
        self._pos = 0
        self.headers = headers or {}

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            out = self._data[self._pos:]
            self._pos = len(self._data)
            return out
        out = self._data[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _FakeJsonResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _FakePopen:
    pid = 424242

    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        self.kwargs = kwargs


class InAppUpdaterTests(unittest.TestCase):
    def _release(self):
        data = b"x" * (512 * 1024)
        digest = hashlib.sha256(data).hexdigest()
        names = (
            "OpenZenless-1.6.0-win64-x64.exe",
            "OpenZenless-1.6.0-x86_64.AppImage",
        )
        assets = []
        for name in names:
            assets.extend([
                {
                    "name": name,
                    "browser_download_url": f"https://example.invalid/{name}",
                    "size": len(data),
                    "digest": f"sha256:{digest}",
                },
                {
                    "name": name + ".sha256",
                    "browser_download_url": f"https://example.invalid/{name}.sha256",
                    "size": 80,
                },
            ])
        return {
            "tag_name": "v1.6.0",
            "name": "OpenZenless v1.6.0",
            "body": "notes",
            "html_url": "https://example.invalid/release",
            "published_at": "2026-12-19T00:00:00Z",
            "assets": assets,
        }, data, digest

    def test_check_for_updates_preserves_digest_and_checksum_url(self):
        rel, _data, digest = self._release()
        with tempfile.TemporaryDirectory() as td:
            old_cfg = cfg.CONFIG_FILE
            cfg.CONFIG_FILE = Path(td) / "config.json"
            try:
                with mock.patch("urllib.request.urlopen", return_value=_FakeJsonResponse(rel)):
                    res = updater.check_for_updates(current_version="1.5.2", force=True)
            finally:
                cfg.CONFIG_FILE = old_cfg
        self.assertEqual(res["status"], "update_available")
        asset = res["asset"]
        self.assertEqual(asset["digest"], f"sha256:{digest}")
        self.assertEqual(asset["checksum_url"], f"https://example.invalid/{asset['name']}.sha256")

    def test_download_update_verifies_digest_reuses_cache_and_reports_progress(self):
        rel, data, digest = self._release()
        info = {"latest_version": "1.6.0", "asset": updater.select_release_asset(rel["assets"])}
        progress: list[tuple[int, int, str]] = []
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("urllib.request.urlopen", return_value=_FakeDownloadResponse(data, {"Content-Length": str(len(data))})) as open_m:
                res = updater.download_update(info, dest_dir=td, progress_cb=lambda d, t, m: progress.append((d, t, m)))
            self.assertEqual(open_m.call_count, 1)
            self.assertTrue(res["verified"])
            self.assertEqual(res["sha256"], digest)
            self.assertTrue(Path(res["path"]).is_file())
            self.assertEqual(progress[-1][0], len(data))
            self.assertEqual(progress[-1][1], len(data))

            with mock.patch("urllib.request.urlopen", side_effect=AssertionError("should reuse cached file")):
                again = updater.download_update(info, dest_dir=td)
            self.assertTrue(again["reused"])
            self.assertEqual(again["sha256"], digest)

    def test_download_update_rejects_bad_digest_and_honors_cancel(self):
        rel, data, _digest = self._release()
        selected = updater.select_release_asset(rel["assets"])
        bad = dict(selected)
        bad["digest"] = "sha256:" + ("0" * 64)
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("urllib.request.urlopen", return_value=_FakeDownloadResponse(data)):
                with self.assertRaises(ValueError):
                    updater.download_update({"latest_version": "1.6.0", "asset": bad}, dest_dir=td)
            self.assertFalse(Path(td, "1.6.0", bad["name"]).exists())
            self.assertFalse(list(Path(td).rglob("*.part")))

            ev = threading.Event()
            ev.set()
            with mock.patch("urllib.request.urlopen", return_value=_FakeDownloadResponse(data)):
                with self.assertRaises(updater.UpdateCancelled):
                    updater.download_update(
                        {"latest_version": "1.6.0", "asset": selected},
                        dest_dir=td,
                        cancel_event=ev,
                    )

    def test_install_rollback_target_detection_and_helper_launch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "OpenZenless-1.5.2-x86_64.exe"
            target.write_bytes(b"old")
            new_file = root / "OpenZenless-1.6.0-x86_64.exe"
            new_file.write_bytes(b"new")
            backup = target.with_name(target.name + ".previous")
            env = {"OPENZENLESS_LAUNCHER_EXE": str(target)}
            with mock.patch.dict(os.environ, env, clear=False):
                with mock.patch.object(cfg, "is_windows", return_value=True), mock.patch.object(cfg, "is_linux", return_value=False):
                    self.assertTrue(updater.is_self_update_supported())
                    self.assertEqual(updater.current_update_target(), target)
                    with mock.patch.object(relaunch, "replace_after_exit", return_value={"helper": "h", "pid": 1}) as rep:
                        staged = updater.install_downloaded_update({"path": str(new_file)}, None)
                    self.assertEqual(rep.call_args.args, (target, new_file))
                    self.assertEqual(rep.call_args.kwargs["backup"], backup)
                    self.assertEqual(rep.call_args.kwargs["command"], [str(target)])
                    self.assertEqual(staged["target"], str(target))

                    backup.write_bytes(b"old")
                    self.assertTrue(updater.rollback_available())
                    with mock.patch.object(relaunch, "replace_after_exit", return_value={"helper": "h", "pid": 1}) as rep2:
                        rb = updater.rollback_update()
                    self.assertEqual(rep2.call_args.args, (target, backup))
                    self.assertEqual(rb["restored_from"], str(backup))

    def test_appimage_target_detection(self):
        with tempfile.TemporaryDirectory() as td:
            appimage = Path(td) / "OpenZenless.AppImage"
            appimage.write_bytes(b"appimage")
            with mock.patch.dict(os.environ, {"APPIMAGE": str(appimage)}, clear=False):
                with mock.patch.object(cfg, "is_windows", return_value=False), mock.patch.object(cfg, "is_linux", return_value=True):
                    self.assertEqual(updater.current_update_target(), appimage)
                    self.assertTrue(updater.is_self_update_supported())

    def test_relaunch_config_payloads_and_detached_spawn(self):
        with tempfile.TemporaryDirectory() as td:
            old_data = cfg.DATA_DIR
            cfg.DATA_DIR = Path(td)
            try:
                script, config = relaunch.prepare_relaunch(
                    ["/bin/app", "--safe"],
                    env={"OPENZENLESS_SAFE_GL": "1"},
                    wait_pid=1234,
                )
                payload = json.loads(config.read_text(encoding="utf-8"))
                self.assertEqual(payload["action"], "run")
                self.assertEqual(payload["command"], ["/bin/app", "--safe"])
                self.assertEqual(payload["env"]["OPENZENLESS_SAFE_GL"], "1")
                self.assertEqual(payload["wait_pid"], 1234)
                self.assertTrue(script.is_file())
                self.assertIn("_detached_popen", script.read_text(encoding="utf-8"))

                script2, config2 = relaunch.prepare_replace(
                    "/opt/App",
                    "/tmp/new",
                    backup="/opt/App.previous",
                    command=["/opt/App"],
                    restart=True,
                )
                payload2 = json.loads(config2.read_text(encoding="utf-8"))
                self.assertEqual(payload2["action"], "replace")
                self.assertEqual(payload2["backup"], "/opt/App.previous")
                self.assertEqual(payload2["target"], "/opt/App")
                self.assertEqual(payload2["new_file"], "/tmp/new")
                self.assertTrue(script2.is_file())

                with mock.patch.object(relaunch.subprocess, "Popen", side_effect=lambda *a, **k: _FakePopen(*a, **k)) as popen:
                    out = relaunch.restart_after_exit(["/bin/app"], env={"A": "B"})
                self.assertEqual(out["pid"], 424242)
                self.assertEqual(popen.call_args.args[0], [relaunch.sys.executable, out["helper"], out["config"]])
            finally:
                cfg.DATA_DIR = old_data


class DiagnosticsTests(unittest.TestCase):
    def test_restart_plans_for_launcher_appimage_and_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            launcher = root / "OpenZenless.exe"
            launcher.write_bytes(b"exe")
            appimage = root / "OpenZenless.AppImage"
            appimage.write_bytes(b"app")
            with mock.patch.dict(os.environ, {"OPENZENLESS_LAUNCHER_EXE": str(launcher), "APPIMAGE": ""}, clear=False):
                with mock.patch.object(cfg, "is_windows", return_value=True), mock.patch.object(cfg, "is_linux", return_value=False):
                    plan = diagnostics.restart_plan(safe_gl=True, repair=True)
                self.assertEqual(plan["kind"], "launcher")
                self.assertEqual(plan["command"], [str(launcher), "--safe-gl", "--repair"])
                self.assertEqual(plan["env"]["OPENZENLESS_SAFE_GL"], "1")
                self.assertEqual(plan["env"]["QT_OPENGL"], "software")

            with mock.patch.dict(os.environ, {"OPENZENLESS_LAUNCHER_EXE": "", "APPIMAGE": str(appimage)}, clear=False):
                with mock.patch.object(cfg, "is_windows", return_value=False), mock.patch.object(cfg, "is_linux", return_value=True):
                    plan2 = diagnostics.restart_plan(safe_gl=False)
                self.assertEqual(plan2["kind"], "appimage")
                self.assertEqual(plan2["command"], [str(appimage)])
                self.assertEqual(plan2["env"], {
                    "OPENGACHA_SAFE_GL": "0",
                    "OPENZENLESS_SAFE_GL": "0",
                    "QT_OPENGL": None,
                })

            with mock.patch.dict(os.environ, {"OPENZENLESS_LAUNCHER_EXE": "", "APPIMAGE": ""}, clear=False):
                with mock.patch.object(cfg, "is_windows", return_value=False), mock.patch.object(cfg, "is_linux", return_value=False):
                    plan3 = diagnostics.restart_plan(safe_gl=True)
            self.assertEqual(plan3["kind"], "source")
            self.assertEqual(plan3["env"]["QT_OPENGL"], "software")

    def test_restart_repair_use_relaunch_helper(self):
        with mock.patch.object(diagnostics, "restart_plan", return_value={"kind": "source", "command": ["cmd"], "env": {"X": "1"}}):
            with mock.patch.object(relaunch, "restart_after_exit", return_value={"helper": "h", "pid": 1}) as ra:
                res = diagnostics.restart_app(safe_gl=True)
            self.assertEqual(ra.call_args.args[0], ["cmd"])
            self.assertEqual(res["kind"], "source")
        with mock.patch.object(diagnostics, "restart_plan", return_value={"kind": "launcher", "command": ["app.exe", "--repair"], "env": {}}):
            with mock.patch.object(relaunch, "restart_after_exit", return_value={"helper": "h", "pid": 1}) as ra:
                res = diagnostics.repair_installation()
            self.assertEqual(ra.call_args.args[0], ["app.exe", "--repair"])
            self.assertEqual(res["kind"], "launcher")

    def test_environment_snapshot_and_log_tail(self):
        env = diagnostics.collect_environment(None)
        for key in ("app_version", "platform", "python", "qt", "safe_gl", "gpu", "env", "data_dir", "disk"):
            self.assertIn(key, env)
        text = diagnostics.format_snapshot({"environment": env, "health": {}})
        self.assertIn("OpenGacha Diagnostics", text)
        self.assertIn("Safe OpenGL:", text)
        gl_ok = {
            "ok": True,
            "version": "4.6.0",
            "renderer": "Test GPU",
            "vendor": "Test",
            "glsl": "4.60",
            "max_texture": 16384,
            "extension_count": 120,
            "shader_ok": True,
        }
        gl_txt = diagnostics.format_gl_info(gl_ok)
        self.assertIn("OpenGL Probe", gl_txt)
        self.assertIn("4.6.0", gl_txt)
        self.assertIn("Shader compile:   OK", gl_txt)
        self.assertIn("FAILED", diagnostics.format_gl_info({"ok": False, "error": "no context"}))

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "app.log"
            p.write_text("a" * 100 + "TAIL", encoding="utf-8")
            self.assertEqual(diagnostics.read_log_tail(p, max_bytes=4), "TAIL")
            self.assertEqual(diagnostics.read_log_tail(Path(td) / "missing.log"), "")


class AutoPatchDiffTests(unittest.TestCase):
    def _dat(self, blocks: list[int], assets: list[tuple[int, int]], bundles: list[tuple[int, int, int, int, int, int]]) -> bytes:
        return _build_res_dat(44, assets=assets, bundles=bundles, blocks=blocks, children=[0] * 270_000)

    def test_check_for_patch_diff_baseline_update_and_no_change(self):
        old_raw = self._dat([9001, 9003], [(0, 1111)], [(0, 1001, 0xAA, 0, 0, 0)])
        new_raw = self._dat([9001, 8002], [(0, 2222)], [(0, 1002, 0xBB, 0, 0, 0)])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "build"
            root.mkdir()
            cur = Path(td) / "local_res.dat"
            state = Path(td) / "state"
            cur.write_bytes(old_raw)
            r1 = diff.check_for_patch_diff(root, state_dir=state, current_path=cur, refresh=False, include_mapped=False)
            self.assertEqual(r1["status"], "first_run")
            self.assertTrue((state / "baseline.dat").is_file())
            self.assertTrue((state / "baseline.json").is_file())

            cur.write_bytes(new_raw)
            r2 = diff.check_for_patch_diff(root, state_dir=state, current_path=cur, refresh=False, include_mapped=False)
            self.assertEqual(r2["status"], "update")
            self.assertTrue(r2["has_new_assets"])
            self.assertEqual(r2["report"]["added_blocks"], ["8002.blk"])
            self.assertEqual(r2["report"]["removed_blocks"], ["9003.blk"])
            self.assertEqual(r2["report"]["added_asset_hashes"], {2222})
            self.assertEqual((state / "baseline.dat").read_bytes(), new_raw)
            self.assertEqual(r2["mapped"], {})

            r3 = diff.check_for_patch_diff(root, state_dir=state, current_path=cur, refresh=False, include_mapped=False)
            self.assertEqual(r3["status"], "no_change")
            self.assertFalse(r3["has_new_assets"])

            other_root = Path(td) / "other_build"
            other_root.mkdir()
            r4 = diff.check_for_patch_diff(other_root, state_dir=state, current_path=cur, refresh=False, include_mapped=False)
            self.assertEqual(r4["status"], "first_run")
            meta = json.loads((state / "baseline.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["game_root"], str(other_root.resolve()))

    def test_check_for_patch_diff_handles_missing_and_corrupt_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "build"
            root.mkdir()
            state = Path(td) / "state"
            with mock.patch.object(diff, "find_current_res_dat", return_value=None):
                missing = diff.check_for_patch_diff(root, state_dir=state, refresh=False, include_mapped=False)
            self.assertEqual(missing["status"], "unavailable")
            gone = diff.check_for_patch_diff(root, state_dir=state, current_path=Path(td) / "nope.dat", refresh=False, include_mapped=False)
            self.assertEqual(gone["status"], "error")

            cur = Path(td) / "cur.dat"
            cur.write_bytes(b"\x00" * 1_100_000)
            bad = diff.check_for_patch_diff(root, state_dir=state, current_path=cur, refresh=False, include_mapped=False)
            self.assertEqual(bad["status"], "error")

    def test_find_current_res_dat_uses_cached_local_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            old_cache = cfg.CACHE_DIR
            cfg.CACHE_DIR = Path(td) / "cache"
            try:
                man = cfg.CACHE_DIR / "cdn_manifests"
                man.mkdir(parents=True)
                local = man / "local_res.dat"
                local.write_bytes(b"\x00" * 1_050_000)
                with mock.patch.object(cfg, "is_cdn_workspace_root", return_value=False), mock.patch.object(cfg, "resolve_blk_path", return_value=None):
                    found = diff.find_current_res_dat(Path(td) / "build", refresh=False)
                self.assertEqual(found, local)
            finally:
                cfg.CACHE_DIR = old_cache

    def test_auto_patch_diff_setting_roundtrip_and_env_override(self):
        with tempfile.TemporaryDirectory() as td:
            old_cfg = cfg.CONFIG_FILE
            cfg.CONFIG_FILE = Path(td) / "config.json"
            try:
                with mock.patch.dict(os.environ, {"OPENZENLESS_AUTO_PATCH_DIFF": ""}, clear=False):
                    self.assertTrue(cfg.is_auto_patch_diff_enabled())
                    cfg.set_auto_patch_diff(False)
                    self.assertFalse(cfg.is_auto_patch_diff_enabled())
                with mock.patch.dict(os.environ, {"OPENZENLESS_AUTO_PATCH_DIFF": "1"}, clear=False):
                    self.assertTrue(cfg.is_auto_patch_diff_enabled())
                with mock.patch.dict(os.environ, {"OPENZENLESS_AUTO_PATCH_DIFF": "0"}, clear=False):
                    self.assertFalse(cfg.is_auto_patch_diff_enabled())
            finally:
                cfg.CONFIG_FILE = old_cfg


class V15GuiAndLauncherStaticTests(unittest.TestCase):
    def test_gui_wires_update_diagnostics_and_auto_whats_new(self):
        root = Path(__file__).resolve().parent.parent
        gui_src = (root / "openzenless" / "gui.py").read_text(encoding="utf-8", errors="replace")
        for token in (
            "class UpdateInstallDialog(QDialog):",
            "class DiagnosticsDialog(QDialog):",
            "Download && Install",
            "Install && Restart",
            "Test OpenGL",
            "Restart in Safe Mode",
            "Repair Installation",
            "Rollback Last Update",
            "Diagnostics && Repair...",
            "Auto What's New on Game Updates",
            "check_for_patch_diff_async",
            "initial_result",
            "Auto-detected game update",
        ):
            self.assertIn(token, gui_src)

    def test_win_launcher_exports_target_for_in_app_update_and_diagnostics(self):
        src = (Path(__file__).resolve().parent.parent / "packaging" / "win_launcher.cpp").read_text(encoding="utf-8", errors="replace")
        self.assertIn('SetEnvironmentVariableW(L"OPENZENLESS_LAUNCHER_EXE", exe_path.c_str())', src)


if __name__ == "__main__":
    unittest.main()
