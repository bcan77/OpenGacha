"""Pure-stdlib unit tests for `openzenless.updater`, `openzenless.telemetry`, CLI flags, and D1 schema."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from openzenless import cli, config as cfg, error_reporting, telemetry, updater


class _FakeHttpResponse:
    def __init__(self, payload: dict | list, status: int = 200):
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class UpdaterAndTelemetryTests(unittest.TestCase):
    def test_version_parsing_and_asset_selection(self):
        self.assertTrue(updater.is_newer_version("v1.2.10", "1.2.9"))
        self.assertTrue(updater.is_newer_version("1.3.0", "v1.3.0-beta.1"))
        self.assertFalse(updater.is_newer_version("v1.2.0", "1.2.0"))
        self.assertFalse(updater.is_newer_version("invalid-tag", "1.2.0"))

        assets = [
            {"name": "OpenZenless-1.3.0-x86_64.exe.sha256", "browser_download_url": "https://example.invalid/exe.sha256", "size": 90},
            {"name": "OpenZenless-1.3.0-x86_64.exe", "browser_download_url": "https://example.invalid/OpenZenless.exe", "size": 12345},
            {"name": "OpenZenless-1.3.0-x86_64.AppImage.zsync", "browser_download_url": "https://example.invalid/app.zsync", "size": 500},
            {"name": "OpenZenless-1.3.0-x86_64.AppImage", "browser_download_url": "https://example.invalid/OpenZenless.AppImage", "size": 54321},
        ]
        win_asset = updater.select_release_asset(assets, system="Windows", machine="AMD64")
        self.assertEqual(win_asset["name"], "OpenZenless-1.3.0-x86_64.exe")
        lin_asset = updater.select_release_asset(assets, system="Linux", machine="x86_64")
        self.assertEqual(lin_asset["name"], "OpenZenless-1.3.0-x86_64.AppImage")
        mac_asset = updater.select_release_asset(assets, system="Darwin", machine="arm64")
        self.assertIsNone(mac_asset)
        self.assertEqual(telemetry.normalize_os_name("Darwin"), "macos")
        self.assertEqual(telemetry.normalize_os_name("Windows"), "windows")
        self.assertEqual(telemetry.normalize_os_name("Linux"), "linux")

    def test_check_for_updates_lifecycle_throttle_skip_and_errors(self):
        sample_rel = {
            "tag_name": "v1.3.0",
            "name": "OpenZenless v1.3.0",
            "body": "- Added Patch Diff & Daily Users counter",
            "html_url": "https://github.com/bcan77/OpenZenless/releases/tag/v1.3.0",
            "published_at": "2026-12-13T12:00:00Z",
            "assets": [
                {"name": "OpenZenless-1.3.0-x86_64.AppImage", "browser_download_url": "https://example.invalid/oz.AppImage", "size": 1000},
            ],
        }

        with tempfile.TemporaryDirectory() as td:
            old_cfg = cfg.CONFIG_FILE
            cfg.CONFIG_FILE = Path(td) / "config.json"
            try:
                with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(sample_rel)):
                    res = updater.check_for_updates(current_version="1.2.0", force=False)
                self.assertEqual(res["status"], "update_available")
                self.assertTrue(res["update_available"])
                self.assertEqual(res["latest_version"], "1.3.0")

                # Second non-forced check hits throttle without network
                with mock.patch("urllib.request.urlopen", side_effect=AssertionError("should be throttled")):
                    throttled = updater.check_for_updates(current_version="1.2.0", force=False)
                self.assertEqual(throttled["status"], "throttled")

                # Skip version suppresses non-forced alerts even when interval resets
                cfg.set_skipped_update_version("1.3.0")
                cfg.set_last_update_check_ts(0.0)
                with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(sample_rel)):
                    skipped = updater.check_for_updates(current_version="1.2.0", force=False)
                self.assertEqual(skipped["status"], "skipped")
                self.assertTrue(skipped["skipped"])

                # Forced manual check shows the update anyway & up-to-date when on same version
                with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(sample_rel)):
                    forced = updater.check_for_updates(current_version="1.2.0", force=True)
                    self.assertEqual(forced["status"], "update_available")
                    current = updater.check_for_updates(current_version="1.3.0", force=True)
                    self.assertEqual(current["status"], "up_to_date")

                # Auto-check opt-out env
                with mock.patch.dict(os.environ, {"OPENZENLESS_AUTO_UPDATE_CHECK": "0"}):
                    disabled = updater.check_for_updates(current_version="1.2.0", force=False)
                self.assertEqual(disabled["status"], "disabled")

                # Network failure never raises
                with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
                    err = updater.check_for_updates(current_version="1.2.0", force=True)
                self.assertEqual(err["status"], "error")
                self.assertIn("offline", err["error"])
            finally:
                cfg.CONFIG_FILE = old_cfg

    def test_daily_counter_hash_dedup_opt_out_and_cli(self):
        id_d1_a = telemetry.compute_daily_client_id("secret-salt", "2026-12-13")
        id_d1_b = telemetry.compute_daily_client_id("secret-salt", "2026-12-13")
        id_d2 = telemetry.compute_daily_client_id("secret-salt", "2026-12-14")
        self.assertEqual(len(id_d1_a), 32)
        self.assertEqual(id_d1_a, id_d1_b)
        self.assertNotEqual(id_d1_a, id_d2)
        self.assertNotIn("secret-salt", id_d1_a)

        with tempfile.TemporaryDirectory() as td:
            old_cfg = cfg.CONFIG_FILE
            cfg.CONFIG_FILE = Path(td) / "config.json"
            clean_env = {
                "DO_NOT_TRACK": "",
                "OPENZENLESS_TELEMETRY": "",
                "OPENZENLESS_DAILY_COUNTER": "",
                "OPENZENLESS_TELEMETRY_NO_SEND": "",
            }
            try:
                with mock.patch.dict(os.environ, clean_env):
                    self.assertIsNone(cfg.get_telemetry_consent())
                    self.assertFalse(cfg.is_telemetry_enabled())
                    self.assertTrue(cfg.needs_telemetry_prompt())

                    disabled_def = telemetry.send_daily_active_ping(
                        app_version="1.4.0",
                        endpoint="https://example.workers.dev",
                    )
                    self.assertEqual(disabled_def["status"], "disabled")

                    cfg.set_telemetry_consent(True)
                    self.assertTrue(cfg.is_telemetry_enabled())
                    self.assertFalse(cfg.needs_telemetry_prompt())

                    seen_reqs = []

                    def _fake_open(req, timeout=0):
                        seen_reqs.append((req.full_url, json.loads(req.data.decode("utf-8"))))
                        return _FakeHttpResponse({"ok": True, "day": "2026-12-13", "daily_users": 42})

                    with mock.patch("urllib.request.urlopen", side_effect=_fake_open):
                        r1 = telemetry.send_daily_active_ping(app_version="1.2.0", endpoint="https://example.workers.dev")
                        r2 = telemetry.send_daily_active_ping(app_version="1.2.0", endpoint="https://example.workers.dev")
                    self.assertEqual(r1["status"], "ok")
                    self.assertEqual(r1["daily_users"], 42)
                    self.assertEqual(r2["status"], "already_pinged")
                    self.assertEqual(len(seen_reqs), 1)
                    self.assertEqual(seen_reqs[0][0], "https://example.workers.dev/ping")
                    self.assertEqual(seen_reqs[0][1]["version"], "1.2.0")

                    # Respect DO_NOT_TRACK and config toggle
                    cfg.set_last_dau_ping_day("")
                    with mock.patch.dict(os.environ, {"DO_NOT_TRACK": "1"}):
                        dnt = telemetry.send_daily_active_ping(app_version="1.2.0")
                    self.assertEqual(dnt["status"], "disabled")

                    # Network failure leaves last_dau_ping_day empty
                    with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timeout")):
                        err = telemetry.send_daily_active_ping(app_version="1.2.0", force=True)
                    self.assertEqual(err["status"], "error")
                    self.assertEqual(cfg.get_last_dau_ping_day(), "")

                    # CLI telemetry & check-update subcommands
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        rc_dis = cli.main(["telemetry", "--disable", "--json"])
                    self.assertEqual(rc_dis, 0)
                    self.assertFalse(json.loads(buf.getvalue())["enabled"])

                    buf2 = io.StringIO()
                    with contextlib.redirect_stdout(buf2):
                        rc_en = cli.main(["telemetry", "--enable", "--status", "--json"])
                    self.assertEqual(rc_en, 0)
                    self.assertTrue(json.loads(buf2.getvalue())["enabled"])

                    upd_buf = io.StringIO()
                    with (
                        mock.patch(
                            "urllib.request.urlopen",
                            return_value=_FakeHttpResponse({"tag_name": "v9.9.9", "html_url": "https://github.com/bcan77/OpenZenless/releases"}),
                        ),
                        contextlib.redirect_stdout(upd_buf),
                    ):
                        rc_upd = cli.main(["check-update", "--json"])
                    self.assertEqual(rc_upd, 0)
                    self.assertTrue(json.loads(upd_buf.getvalue())["update_available"])
            finally:
                cfg.CONFIG_FILE = old_cfg

    def test_export_crash_telemetry_and_auto_submit(self):
        with tempfile.TemporaryDirectory() as td:
            old_cfg = cfg.CONFIG_FILE
            cfg.CONFIG_FILE = Path(td) / "config.json"
            reports_dir = Path(td) / "crashes"
            clean_env = {
                "DO_NOT_TRACK": "",
                "OPENZENLESS_TELEMETRY": "",
                "OPENZENLESS_DAILY_COUNTER": "",
                "OPENZENLESS_TELEMETRY_NO_SEND": "",
            }
            try:
                with mock.patch.dict(os.environ, clean_env):
                    self.assertEqual(
                        telemetry.send_export_telemetry(category="characters", status="done", duration_ms=120)["status"],
                        "disabled",
                    )
                    self.assertEqual(
                        telemetry.send_crash_telemetry({"fingerprint": "fp1", "title": "Err"})["status"],
                        "disabled",
                    )

                    rep_off = error_reporting.capture_error_report(
                        title="Unit Test Offline Failure",
                        message="should not auto submit when opted out",
                        context="unit_opt_out",
                        reports_dir=reports_dir,
                    )
                    self.assertFalse(rep_off["auto_submitted"])

                    cfg.set_telemetry_consent(True)
                    posted = []

                    def _fake_open(req, timeout=0):
                        posted.append((req.full_url, json.loads(req.data.decode("utf-8"))))
                        return _FakeHttpResponse({"ok": True})

                    with mock.patch("urllib.request.urlopen", side_effect=_fake_open):
                        exp_res = telemetry.send_export_telemetry(
                            category="maps",
                            status="done",
                            duration_ms=4321,
                            app_version="1.4.0",
                            endpoint="https://example.workers.dev",
                        )
                        crash_res = telemetry.send_crash_telemetry(
                            {
                                "fingerprint": "abc123def456",
                                "context": "export",
                                "title": "RuntimeError: test crash",
                                "message": "boom",
                                "traceback": "Traceback...",
                                "breadcrumbs": ["step1", "step2"],
                            },
                            app_version="1.4.0",
                            endpoint="https://example.workers.dev",
                        )
                    self.assertEqual(exp_res["status"], "ok")
                    self.assertEqual(crash_res["status"], "ok")
                    self.assertEqual(posted[0][0], "https://example.workers.dev/telemetry/export")
                    self.assertEqual(posted[0][1]["duration_ms"], 4321)
                    self.assertEqual(posted[1][0], "https://example.workers.dev/telemetry/crash")
                    self.assertEqual(posted[1][1]["fingerprint"], "abc123def456")

                    with mock.patch("openzenless.telemetry.send_crash_telemetry_async") as mock_send_async:
                        rep_on = error_reporting.capture_error_report(
                            title="Unit Test Auto Submit Failure",
                            message="auto submits when opted in",
                            context="unit_opt_in",
                            reports_dir=reports_dir,
                        )
                    self.assertTrue(rep_on["auto_submitted"])
                    mock_send_async.assert_called_once()
            finally:
                cfg.CONFIG_FILE = old_cfg

    def test_crash_telemetry_payload_keeps_long_displayed_message_and_traceback(self):
        posted: list[tuple[str, dict]] = []

        def _fake_open(req, timeout=0):
            posted.append((req.full_url, json.loads(req.data.decode("utf-8"))))
            return _FakeHttpResponse({"ok": True})

        long_msg = "Client error detail: " + ("E" * 1900)
        long_tb = "T" * 11000
        with (
            mock.patch.object(cfg, "is_telemetry_enabled", return_value=True),
            mock.patch.object(cfg, "get_or_create_anonymous_salt", return_value="testsalt"),
            mock.patch("urllib.request.urlopen", side_effect=_fake_open),
        ):
            res = telemetry.send_crash_telemetry(
                {
                    "fingerprint": "fp-long",
                    "context": "export",
                    "title": "Export failed",
                    "message": long_msg,
                    "traceback": long_tb,
                    "breadcrumbs": [],
                },
                app_version="1.5.2",
                endpoint="https://example.workers.dev",
            )
        self.assertEqual(res.get("status"), "ok")
        payload = posted[0][1]
        self.assertEqual(payload["message"], long_msg)
        self.assertEqual(payload["traceback"], long_tb)

        worker_src = (Path(__file__).resolve().parent.parent / "workers" / "dau-counter" / "src" / "index.js").read_text(encoding="utf-8")
        self.assertIn("normalizeText(body?.message, 2000)", worker_src)
        self.assertIn('truncateHeadTail(body?.traceback || "", 12000, 3000)', worker_src)

    def test_d1_worker_schema_sql_deduplicates_daily_pings(self):
        schema_path = Path(__file__).resolve().parent.parent / "workers" / "dau-counter" / "schema.sql"
        conn = sqlite3.connect(":memory:")
        try:
            conn.executescript(schema_path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT OR IGNORE INTO daily_pings (day, client_hash, os, version, first_seen_at) VALUES (?, ?, ?, ?, ?)",
                ("2026-12-13", "hash_a", "linux", "1.2.0", 100),
            )
            conn.execute(
                "INSERT OR IGNORE INTO daily_pings (day, client_hash, os, version, first_seen_at) VALUES (?, ?, ?, ?, ?)",
                ("2026-12-13", "hash_a", "linux", "1.2.0", 200),
            )
            conn.execute(
                "INSERT OR IGNORE INTO daily_pings (day, client_hash, os, version, first_seen_at) VALUES (?, ?, ?, ?, ?)",
                ("2026-12-13", "hash_b", "windows", "1.2.0", 300),
            )
            cnt = conn.execute("SELECT COUNT(*) FROM daily_pings WHERE day = ?", ("2026-12-13",)).fetchone()[0]
            self.assertEqual(cnt, 2)

            conn.execute(
                "INSERT INTO export_events (day, client_hash, os, version, category, status, duration_ms, item_count, error_code, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("2026-12-13", "hash_a", "linux", "1.4.0", "characters", "done", 850, 1, "", 100),
            )
            conn.execute(
                "INSERT INTO crash_reports (fingerprint, version, context, title, message, traceback, breadcrumbs, os, count, resolved, first_seen_at, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("fp_001", "1.4.0", "export", "ValueError", "bad", "tb", "[]", "linux", 1, 0, 100, 100),
            )
            conn.execute(
                "INSERT INTO rate_limits (day, client_hash, event_count) VALUES (?, ?, ?)",
                ("2026-12-13", "hash_a", 2),
            )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM export_events").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM crash_reports WHERE resolved = 0").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT event_count FROM rate_limits WHERE day = ?", ("2026-12-13",)).fetchone()[0], 2)
        finally:
            conn.close()

    def test_detect_source_kind(self):
        self.assertEqual(cfg.detect_source_kind(None), "unknown")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            self.assertEqual(cfg.detect_source_kind(base / "missing"), "unknown")

            zzz_cdn = base / "zzz_cdn"
            zzz_cdn.mkdir()
            (zzz_cdn / ".openzenless_cdn_state.json").write_text('{"mode":"on_demand"}', encoding="utf-8")
            self.assertEqual(cfg.detect_source_kind(zzz_cdn), "pc_cdn")

            hsr_cdn = base / "hsr_cdn"
            hsr_cdn.mkdir()
            (hsr_cdn / ".hsr_cdn_state.json").write_text("{}", encoding="utf-8")
            self.assertEqual(cfg.detect_source_kind(hsr_cdn), "pc_cdn")

            zzz_android = base / "com.HoYoverse.Nap" / "files" / "Audio" / "Android"
            zzz_android.mkdir(parents=True)
            self.assertEqual(cfg.detect_source_kind(base / "com.HoYoverse.Nap"), "android")

            hsr_android = base / "com.HoYoverse.hkrpgoversea" / "files" / "Asb" / "Android"
            hsr_android.mkdir(parents=True)
            self.assertEqual(cfg.detect_source_kind(base / "com.HoYoverse.hkrpgoversea"), "android")

            zzz_pc = base / "zzz_pc"
            (zzz_pc / "ZenlessZoneZero_Data").mkdir(parents=True)
            self.assertEqual(cfg.detect_source_kind(zzz_pc), "pc_local")

            hsr_pc = base / "hsr_pc"
            (hsr_pc / "StarRail_Data").mkdir(parents=True)
            (hsr_pc / "StarRail.exe").write_bytes(b"")
            self.assertEqual(cfg.detect_source_kind(hsr_pc), "pc_local")


if __name__ == "__main__":
    unittest.main()
