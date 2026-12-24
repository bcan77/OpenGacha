"""Offline unit tests for automatic crash capture, redaction, GitHub URL building, and settings."""
from __future__ import annotations

import getpass
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openzenless import config as cfg, error_reporting


class TestErrorReporting(unittest.TestCase):
    def setUp(self):
        error_reporting._RECENT_FINGERPRINTS.clear()
        self._no_send_patch = mock.patch.dict(os.environ, {"OPENZENLESS_TELEMETRY_NO_SEND": "1"})
        self._no_send_patch.start()

    def tearDown(self):
        self._no_send_patch.stop()

    def test_sanitize_text_redacts_home_and_username(self):
        home = str(Path.home())
        user = os.environ.get("USER") or os.environ.get("USERNAME") or getpass.getuser()
        sample = f"Traceback: File {home}/Documents/secret.py -> /home/{user}/data and C:\\Users\\{user}\\file.txt"
        cleaned = error_reporting.sanitize_text(sample)
        self.assertNotIn(home, cleaned)
        self.assertIn("<HOME>", cleaned)
        if len(user) >= 3:
            self.assertNotIn(f"/home/{user}", cleaned)
            self.assertIn("<USER>", cleaned)

    def test_capture_deduplication_and_pruning(self):
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td)
            error_reporting.record_breadcrumb("Opened Basic tab")
            try:
                raise RuntimeError("synthetic boom")
            except RuntimeError as exc:
                rep1 = error_reporting.capture_error_report(exc_info=exc, context="unit", reports_dir=rdir)
                rep2 = error_reporting.capture_error_report(exc_info=exc, context="unit", reports_dir=rdir)
            self.assertFalse(rep1["deduplicated"])
            self.assertTrue(rep2["deduplicated"])
            self.assertTrue(Path(rep1["md_path"]).is_file())
            self.assertTrue(Path(rep1["json_path"]).is_file())
            self.assertIn("Opened Basic tab", rep1["markdown"])

            listed = error_reporting.list_crash_reports(reports_dir=rdir)
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["id"], rep1["id"])

            # Verify pruning caps total stored report pairs
            for i in range(error_reporting.MAX_SAVED_REPORTS + 5):
                (rdir / f"report_20260101_{i:04d}.json").write_text("{}", encoding="utf-8")
                (rdir / f"report_20260101_{i:04d}.md").write_text("# r", encoding="utf-8")
            error_reporting._prune_old_reports(rdir)
            self.assertLessEqual(len(list(rdir.glob("report_*.json"))), error_reporting.MAX_SAVED_REPORTS)

            removed = error_reporting.clear_crash_reports(reports_dir=rdir)
            self.assertGreater(removed, 0)
            self.assertEqual(error_reporting.list_crash_reports(reports_dir=rdir), [])

    def test_build_github_issue_url_and_truncation(self):
        small = error_reporting.capture_error_report(
            title="Simple failure",
            message="Short message",
            context="unit",
            save=False,
        )
        url_small = error_reporting.build_github_issue_url(small)
        self.assertTrue(url_small.startswith(cfg.GITHUB_ISSUES_URL + "?"))
        self.assertIn("labels=bug%2Cauto-report", url_small)

        huge = {
            "id": "huge",
            "title": "Massive traceback",
            "context": "unit",
            "timestamp": "2026-12-02 00:00:00 UTC",
            "message": "fail",
            "traceback": "X" * 20000,
            "diagnostics": small["diagnostics"],
            "breadcrumbs": [],
        }
        huge["markdown"] = error_reporting.format_report_markdown(huge)
        url_huge = error_reporting.build_github_issue_url(huge)
        self.assertLessEqual(len(url_huge), error_reporting.MAX_GITHUB_URL_LEN)
        self.assertIn("Truncated", url_huge)

    def test_auto_error_reporting_config_and_env_override(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "config.json"
            with (
                mock.patch.object(cfg, "CONFIG_FILE", cfg_file),
                mock.patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop("OPENZENLESS_AUTO_ERROR_REPORT", None)
                self.assertTrue(cfg.is_auto_error_reporting_enabled())
                cfg.set_auto_error_reporting(False)
                self.assertFalse(cfg.is_auto_error_reporting_enabled())
                with mock.patch.dict(os.environ, {"OPENZENLESS_AUTO_ERROR_REPORT": "1"}):
                    self.assertTrue(cfg.is_auto_error_reporting_enabled())
                with mock.patch.dict(os.environ, {"OPENZENLESS_AUTO_ERROR_REPORT": "0"}):
                    self.assertFalse(cfg.is_auto_error_reporting_enabled())

    def test_report_handled_error_sends_exact_client_message(self):
        captured: list[dict] = []
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.dict(os.environ, {"OPENZENLESS_TELEMETRY_NO_SEND": "0"}),
            mock.patch.object(cfg, "is_telemetry_enabled", return_value=True),
            mock.patch.object(cfg, "CRASH_REPORTS_DIR", Path(td)),
            mock.patch("openzenless.telemetry.send_crash_telemetry_async") as mock_async,
        ):
            mock_async.side_effect = lambda rep, **_kw: captured.append(rep)
            rep = error_reporting.report_handled_error(
                title="Export failed",
                message="CLI exited 1: Missing shader cache\nsecond line",
                context="export",
                details="full export log",
            )
            self.assertTrue(rep["auto_submitted"])
            mock_async.assert_called_once()
        self.assertEqual(captured[0]["message"], "CLI exited 1: Missing shader cache\nsecond line")
        self.assertEqual(captured[0]["traceback"], "full export log")

    def test_wait_for_telemetry_sends_synchronously_for_fatal_startup(self):
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.dict(os.environ, {"OPENZENLESS_TELEMETRY_NO_SEND": "0"}),
            mock.patch.object(cfg, "is_telemetry_enabled", return_value=True),
            mock.patch.object(cfg, "CRASH_REPORTS_DIR", Path(td)),
            mock.patch("openzenless.telemetry.send_crash_telemetry", return_value={"status": "ok"}) as mock_sync,
            mock.patch("openzenless.telemetry.send_crash_telemetry_async") as mock_async,
        ):
            try:
                raise RuntimeError("startup boom")
            except RuntimeError as exc:
                rep = error_reporting.capture_error_report(
                    exc_info=exc,
                    title="OpenZenless startup failed",
                    context="startup",
                    wait_for_telemetry=True,
                )
            self.assertTrue(rep["auto_submitted"])
            mock_sync.assert_called_once()
            self.assertEqual(mock_sync.call_args.kwargs.get("timeout"), 3.0)
            mock_async.assert_not_called()
            self.assertEqual(mock_sync.call_args.args[0]["message"], "startup boom")

    def test_install_global_error_hooks_captures_without_recursion(self):
        captured: list[dict] = []
        orig_sys = sys.excepthook
        try:
            with (
                mock.patch.object(cfg, "is_auto_error_reporting_enabled", return_value=True),
                tempfile.TemporaryDirectory() as td,
                mock.patch.object(cfg, "CRASH_REPORTS_DIR", Path(td)),
                mock.patch.object(error_reporting, "_ORIG_SYS_EXCEPTHOOK", lambda *_a: None),
            ):
                error_reporting.install_global_error_hooks(on_report=captured.append, include_qt=False)
                try:
                    raise ValueError("unhandled test boom")
                except ValueError as exc:
                    sys.excepthook(type(exc), exc, exc.__traceback__)
                self.assertEqual(len(captured), 1)
                self.assertIn("ValueError", captured[0]["title"])
                self.assertTrue(Path(captured[0]["md_path"]).is_file())
        finally:
            sys.excepthook = orig_sys

    def test_truncate_head_tail_preserves_final_error_line(self):
        verbose = ("[Info] Loading block\n" * 800) + "ERROR: No .blk files resolved for YiXuan"
        trimmed = error_reporting._truncate_head_tail(verbose, max_len=2000, head_len=400)
        self.assertLessEqual(len(trimmed), 2000)
        self.assertIn("[Info] Loading block", trimmed[:400])
        self.assertIn("ERROR: No .blk files resolved for YiXuan", trimmed)

    def test_extract_meaningful_error_skips_bare_exit_code(self):
        from openzenless import task_queue

        logs = [
            "[Info] Scanning...",
            "ERROR: No .blk files resolved for Avatar_Female_Size03_YiXuan under <HOME>\\CDN",
            "Done cleanup",
        ]
        msg = task_queue.extract_meaningful_error(logs, 2, "Exited with code 2")
        self.assertIn("No .blk files resolved", msg)
        self.assertIn("(exit 2)", msg)
        self.assertEqual(task_queue.extract_meaningful_error([], 2, "Exited with code 2"), "Exited with code 2")
        self.assertEqual(task_queue.extract_meaningful_error(logs, 2, "Disk full"), "Disk full")

    def test_merge_prebuilt_entry_preserves_meshes_and_bundle_hashes(self):
        import json
        import zipfile
        from openzenless import indexer

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            map_dir = base / "map"
            map_dir.mkdir()
            jsonl = base / "records.jsonl"
            jsonl.write_text(
                json.dumps({
                    "k": "ab",
                    "blk": "Blocks/243478405.blk",
                    "cab": "CAB-87aff49ef780cd56b9da66beaeef1e1e",
                    "key": "Assets/Characters/Avatar_Female_Size02_Anbi.prefab",
                    "type": "GameObject",
                    "name": "Avatar_Female_Size02_Anbi",
                }) + "\n",
                encoding="utf-8",
            )
            fake_zip = base / "prebuilt_index.zip"
            with zipfile.ZipFile(fake_zip, "w") as zf:
                zf.writestr("oz_characters_index.json", json.dumps({
                    "version": 4,
                    "characters": {
                        "Avatar_Female_Size02_Anbi": {
                            "prefab_blk": "Blocks/2547500901.blk",
                            "prefab_cab": "CAB-87aff49ef780cd56b9da66beaeef1e1e",
                            "prefab_key": "10491841778352947063",
                            "prefab_name": "Avatar_Female_Size02_Anbi",
                            "mesh_blks": ["Blocks/111.blk", "Blocks/222.blk"],
                            "extra_cabs": ["CAB-mesh1", "CAB-mesh2"],
                            "dep_blks": ["Blocks/333.blk"],
                            "bundle_hashes": ["999888777"],
                            "anim_blks": ["Blocks/444.blk"],
                            "anim_keys": ["555"],
                            "embedded_meshes": 0,
                        }
                    },
                }))
                zf.writestr("oz_maps_index.json", json.dumps({"version": 5, "maps": {}}))
                zf.writestr("oz_entities_index.json", json.dumps({"version": 4}))
                zf.writestr("oz_media_index.json", json.dumps({}))
                zf.writestr("fonts_index_auto.json", json.dumps({"blocks": []}))
                zf.writestr("shaders_index_auto.json", json.dumps({"blocks": []}))
            with mock.patch.object(indexer, "PREBUILT_INDEX_ZIP", fake_zip):
                indexer._build_oz_indexes_from_jsonl(
                    jsonl, map_dir, base, write_cab_map=False, merge_prebuilt=True
                )
            out = json.loads((map_dir / "oz_characters_index.json").read_text(encoding="utf-8"))
            anby = out["characters"]["Avatar_Female_Size02_Anbi"]
            self.assertIn("Blocks/111.blk", anby["mesh_blks"])
            self.assertIn("CAB-mesh1", anby["extra_cabs"])
            self.assertIn("999888777", anby["bundle_hashes"])
            self.assertIn("333.blk", anby["dep_blks"])
            self.assertEqual(anby["prefab_key"], "Assets/Characters/Avatar_Female_Size02_Anbi.prefab")

    def test_send_export_telemetry_includes_extended_fields(self):
        import json
        from openzenless import telemetry

        captured = []

        class _Resp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_a): return False
            def read(self): return b'{"ok":true}'

        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.object(cfg, "CONFIG_FILE", Path(td) / "cfg.json"),
            mock.patch.object(cfg, "is_telemetry_enabled", return_value=True),
            mock.patch("urllib.request.urlopen", side_effect=lambda req, timeout=0: (captured.append((req, json.loads(req.data.decode()))), _Resp())[1]),
        ):
            res = telemetry.send_export_telemetry(
                category="characters",
                status="failed",
                duration_ms=2715,
                error_code="ERROR: missing blk (exit 2)",
                game="zzz",
                item_name="Export: Anby (Anbi)",
                engine="rust->cli",
                source_kind="pc_cdn",
                log_tail=f"File {Path.home()}\\foo\\bar.blk\nERROR: missing",
                app_version="2.4.0",
                endpoint="https://example.workers.dev",
            )
        self.assertEqual(res["status"], "ok")
        req, body = captured[0]
        self.assertEqual(req.headers.get("User-agent"), "OpenGacha/2.4.0")
        self.assertEqual(body["game"], "zzz")
        self.assertEqual(body["item_name"], "Export: Anby (Anbi)")
        self.assertEqual(body["engine"], "rust->cli")
        self.assertEqual(body["source_kind"], "pc_cdn")
        self.assertIn("<HOME>", body["log_tail"])
        self.assertNotIn(str(Path.home()), body["log_tail"])


if __name__ == "__main__":
    unittest.main()
