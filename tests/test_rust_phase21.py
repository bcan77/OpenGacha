"""Tests for Phase 21 in-process FFI, Endfield settings/auto-detect, and _run_rs cancellation."""
from __future__ import annotations

import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from openendfield import gui as ef_gui, settings as ef_settings
from openhkrpg import indexer as hsr_idx
from openzenless import rust_bridge


def _minimal_pcm16_wem() -> bytes:
    samples = (0, 1200, -1200, 500, -500, 0)
    data = struct.pack(f"<{len(samples)}h", *samples)
    hdr = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
    fmt = struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16)
    return hdr + fmt + b"data" + struct.pack("<I", len(data)) + data


def _minimal_bnk(bank_id: int = 12345) -> bytes:
    bkhd_body = struct.pack("<II", 140, bank_id) + b"\x00" * 8
    return b"BKHD" + struct.pack("<I", len(bkhd_body)) + bkhd_body


class RustPhase21Tests(unittest.TestCase):
    def test_hsr_classify_path_ffi_matches_expected(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("opengacha_ffi not built")
        res = rust_bridge.hsr_classify_path_fast(
            "assets/asbres/characters/avatar/firefly/avatar_00/model.prefab"
        )
        if res is None:
            self.skipTest("og_hsr_classify_path unavailable in loaded FFI library")
        cat, gkey, disp, meta = res
        self.assertEqual(cat, "Characters")
        self.assertEqual(gkey, "assets/asbres/characters/avatar/firefly/avatar_00")
        self.assertEqual(disp, "Firefly")
        self.assertIsNone(meta)
        # Ensure hsr_idx delegates cleanly
        self.assertEqual(
            hsr_idx.classify_hsr_path_detailed(
                "assets/asbres/characters/avatar/firefly/avatar_00/model.prefab"
            ),
            res,
        )

    def test_parse_bnk_and_decode_wem_via_in_process_ffi(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("opengacha_ffi not built")
        with tempfile.TemporaryDirectory() as td:
            bnk_p = Path(td) / "test.bnk"
            bnk_p.write_bytes(_minimal_bnk(777))
            with mock.patch.object(rust_bridge, "find_rust_bin", return_value=None):
                parsed = rust_bridge.parse_bnk_fast(bnk_p)
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed["bank_id"], 777)
            self.assertEqual(parsed["version"], 140)
            self.assertEqual(parsed["entries"], [])

            wem_p = Path(td) / "test.wem"
            wav_p = Path(td) / "test.wav"
            wem_p.write_bytes(_minimal_pcm16_wem())
            with mock.patch.object(rust_bridge, "find_rust_bin", return_value=None):
                ok = rust_bridge.decode_wem_to_wav_fast(wem_p, wav_p)
            self.assertTrue(ok)
            self.assertTrue(wav_p.is_file())
            self.assertEqual(wav_p.read_bytes()[:4], b"RIFF")

    def test_endfield_ffi_session_handles_invalid_root_safely(self):
        sess = rust_bridge.EndfieldFfiSession("/nonexistent_endfield_path_xyz")
        self.assertFalse(sess.is_open)
        self.assertIsNone(sess.extract_portrait("main/x.ab", "foo", "/tmp/x.png"))
        sess.close()

    @unittest.skipUnless(
        Path("/mnt/extra/Endfield_Android_1.7.2/VFS").is_dir(),
        "Local Endfield build not present",
    )
    def test_endfield_ffi_session_live_portrait_extract(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("opengacha_ffi not built")
        sess = rust_bridge.EndfieldFfiSession("/mnt/extra/Endfield_Android_1.7.2")
        if not sess.is_open:
            self.skipTest("og_endfield_open unavailable in loaded FFI library")
        try:
            with tempfile.TemporaryDirectory() as td:
                out_png = Path(td) / "perlica.png"
                res = sess.extract_portrait(
                    "main/1f346699872b45b1c026d214.ab",
                    "chr_0004_pelica",
                    out_png,
                )
                self.assertTrue(res)
                self.assertTrue(out_png.is_file())
                self.assertEqual(out_png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        finally:
            sess.close()

    def test_endfield_settings_auto_detect_and_run_rs_cancel(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fake_install = base / "Endfield"
            (fake_install / "VFS").mkdir(parents=True)
            with mock.patch.dict("os.environ", {"ENDFIELD_GAME_ROOT": str(fake_install)}):
                hits = ef_settings.scan_existing_endfield_installs()
                self.assertIn(fake_install, hits)
                self.assertEqual(ef_settings.auto_detect_endfield_game_root(), fake_install)

            ev = threading.Event()
            ev.set()
            with mock.patch.object(ef_gui.rust_bridge, "find_rust_bin", return_value=Path(sys.executable)):
                rc, _ = ef_gui._run_rs(["-c", "import time; time.sleep(10)"], cancel_ev=ev)
            self.assertEqual(rc, 130)


if __name__ == "__main__":
    unittest.main()
