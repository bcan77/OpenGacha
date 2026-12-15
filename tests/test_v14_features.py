"""Pure-stdlib unit tests for OpenZenless v1.4.0 features (storage, rust_bridge, textmap, audio tracks, config, CLI)."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openzenless import audio_map, cdn_downloader, cli, config as cfg, indexer, rust_bridge, storage


def _build_synthetic_bnk(bank_id: int, wem_ids: list[int]) -> bytes:
    bkhd = struct.pack("<II", 135, bank_id) + b"\x00" * 16
    didx = b"".join(struct.pack("<III", wid, idx * 8, 8) for idx, wid in enumerate(wem_ids))
    data = b"RIFF\x00\x00\x00\x00" * max(1, len(wem_ids))
    return (
        b"BKHD" + struct.pack("<I", len(bkhd)) + bkhd
        + b"DIDX" + struct.pack("<I", len(didx)) + didx
        + b"DATA" + struct.pack("<I", len(data)) + data
    )


def _build_synthetic_akpk(pck_path: Path, bnk_bytes: bytes, wem_bytes: bytes) -> None:
    bnk_tbl_size = 4 + 20
    wem_tbl_size = 4 + 20
    ext_tbl_size = 0
    data_start = 28 + bnk_tbl_size + wem_tbl_size
    bnk_off = data_start
    wem_off = data_start + len(bnk_bytes)
    hdr = b"AKPK" + struct.pack("<IIIIII", data_start - 8, 1, 0, bnk_tbl_size, wem_tbl_size, ext_tbl_size)
    bnk_tbl = struct.pack("<IIIII", 9001, 1, len(bnk_bytes), bnk_off, 0)
    wem_tbl = struct.pack("<IIIII", 777001, 1, len(wem_bytes), wem_off, 0)
    pck_path.parent.mkdir(parents=True, exist_ok=True)
    pck_path.write_bytes(hdr + struct.pack("<I", 1) + bnk_tbl + struct.pack("<I", 1) + wem_tbl + bnk_bytes + wem_bytes)


class V14FeaturesTests(unittest.TestCase):
    def test_config_voice_langs_export_history_and_consent(self):
        with tempfile.TemporaryDirectory() as td:
            old_cfg, old_hist = cfg.CONFIG_FILE, cfg.EXPORT_HISTORY_FILE
            cfg.CONFIG_FILE = Path(td) / "config.json"
            cfg.EXPORT_HISTORY_FILE = Path(td) / "export_history.json"
            clean_env = {"DO_NOT_TRACK": "", "OPENZENLESS_TELEMETRY": "", "OPENZENLESS_DAILY_COUNTER": ""}
            try:
                with mock.patch.dict(os.environ, clean_env):
                    self.assertEqual(cfg.get_cdn_voice_langs(), ["en-us"])
                    self.assertEqual(
                        cfg.set_cdn_voice_langs(["JA-JP", "xx-invalid", "zh-cn", "ja-jp"]),
                        ["ja-jp", "zh-cn"],
                    )
                    self.assertEqual(cfg.get_cdn_voice_langs(), ["ja-jp", "zh-cn"])
                    self.assertEqual(cfg.set_cdn_voice_langs([]), [])
                    self.assertEqual(cfg.get_cdn_voice_langs(), [])

                    cfg.record_export_history({
                        "title": "Export: Ellen",
                        "category": "characters",
                        "item_id": "Avatar_Female_Size02_Ellen",
                        "status": "done",
                        "duration_ms": 1450,
                        "dest_dir": td,
                    })
                    hist = cfg.get_export_history(10)
                    self.assertEqual(len(hist), 1)
                    self.assertEqual(hist[0]["category"], "characters")
                    self.assertEqual(hist[0]["item_id"], "Avatar_Female_Size02_Ellen")
                    self.assertEqual(hist[0]["duration_ms"], 1450)
                    cfg.clear_export_history()
                    self.assertEqual(cfg.get_export_history(10), [])

                    self.assertIsNone(cfg.get_telemetry_consent())
                    self.assertTrue(cfg.needs_telemetry_prompt())
                    cfg.set_telemetry_consent(False)
                    self.assertFalse(cfg.get_telemetry_consent())
                    self.assertFalse(cfg.is_telemetry_enabled())
                    self.assertFalse(cfg.needs_telemetry_prompt())
            finally:
                cfg.CONFIG_FILE, cfg.EXPORT_HISTORY_FILE = old_cfg, old_hist

    def test_storage_scan_remove_component_and_safe_cache_clearing(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            old_tools, old_cache, old_crash = cfg.TOOLS_DIR, cfg.CACHE_DIR, cfg.CRASH_REPORTS_DIR
            cfg.TOOLS_DIR = base / "tools"
            cfg.CACHE_DIR = base / "cache"
            cfg.CRASH_REPORTS_DIR = base / "crashes"
            try:
                vgm = cfg.TOOLS_DIR / "vgmstream" / "vgmstream-cli"
                vgm.parent.mkdir(parents=True, exist_ok=True)
                vgm.write_bytes(b"123456")

                wav_cache = cfg.CACHE_DIR / "audio_preview" / "sample.wav"
                wav_cache.parent.mkdir(parents=True, exist_ok=True)
                wav_cache.write_bytes(b"RIFF" + b"\x00" * 32)

                local_root = base / "LocalZZZ"
                local_blk = local_root / "files" / "Blocks" / "100.blk"
                local_blk.parent.mkdir(parents=True, exist_ok=True)
                local_blk.write_bytes(b"blk-local")

                cdn_root = base / "CdnZZZ"
                cdn_sa = cdn_root / "ZenlessZoneZero_Data" / "StreamingAssets"
                (cdn_sa / ".openzenless_cdn_state.json").parent.mkdir(parents=True, exist_ok=True)
                (cdn_sa / ".openzenless_cdn_state.json").write_text(json.dumps({"mode": "on_demand"}), encoding="utf-8")
                cdn_blk = cfg.resolve_files_root(cdn_root) / "Blocks" / "200.blk"
                cdn_blk.parent.mkdir(parents=True, exist_ok=True)
                cdn_blk.write_bytes(b"blk-cdn")

                snap_local = storage.scan_storage_components(local_root)
                vgm_row = next(c for c in snap_local["components"] if c["id"] == "vgmstream")
                self.assertTrue(vgm_row["installed"])
                self.assertEqual(vgm_row["size_bytes"], 6)
                blk_local_row = next(c for c in snap_local["caches"] if c["id"] == "cdn_blks")
                self.assertTrue(blk_local_row["protected"])
                self.assertFalse(blk_local_row["safe_to_clear"])

                ok_refuse, _ = storage.clear_cache_bucket("cdn_blks", game_root=local_root)
                self.assertFalse(ok_refuse)
                self.assertTrue(local_blk.is_file())

                ok_cdn, _ = storage.clear_cache_bucket("cdn_blks", game_root=cdn_root)
                self.assertTrue(ok_cdn)
                self.assertFalse(cdn_blk.exists())

                ok_unk, _ = storage.remove_component("not_a_real_tool")
                self.assertFalse(ok_unk)
                ok_rem, _ = storage.remove_component("vgmstream")
                self.assertTrue(ok_rem)
                self.assertFalse(vgm.exists())

                ok_wav, _ = storage.clear_cache_bucket("audio_preview", game_root=local_root)
                self.assertTrue(ok_wav)
                self.assertFalse(wav_cache.exists())
            finally:
                cfg.TOOLS_DIR, cfg.CACHE_DIR, cfg.CRASH_REPORTS_DIR = old_tools, old_cache, old_crash

    def test_rust_bridge_binary_discovery(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            exe_name = "openzenless-rs.exe" if cfg.is_windows() else "openzenless-rs"
            fake_bin = base / exe_name
            fake_bin.write_bytes(b"fake-bin")
            with mock.patch.dict(os.environ, {"OPENZENLESS_RS_BIN": str(fake_bin)}):
                self.assertEqual(rust_bridge.find_rust_bin(), fake_bin)
                self.assertTrue(rust_bridge.is_rust_accelerator_available())

            old_tools, old_app = cfg.TOOLS_DIR, cfg.APP_DIR
            cfg.TOOLS_DIR, cfg.APP_DIR = base / "no_tools", base / "no_app"
            try:
                with (
                    mock.patch.dict(os.environ, {"OPENZENLESS_RS_BIN": str(base / "missing"), "PATH": ""}),
                    mock.patch("shutil.which", return_value=None),
                ):
                    self.assertIsNone(rust_bridge.find_rust_bin())
                    self.assertFalse(rust_bridge.is_rust_accelerator_available())
            finally:
                cfg.TOOLS_DIR, cfg.APP_DIR = old_tools, old_app

    def test_indexer_textmap_search_and_export(self):
        kv = {
            "CS_Intro_01": "Welcome to New Eridu, Proxy.",
            "Avatar_Ellen_Bio": "Victoria Housekeeping shark maid.",
            "Weapon_DeepSea_01": "Deep Sea Visitor",
            "UI_Ok": "Confirm",
        }
        self.assertEqual([k for k, _ in indexer.search_textmap(kv, "new eridu", mode="subtitles")], ["CS_Intro_01"])
        self.assertEqual([k for k, _ in indexer.search_textmap(kv, "ellen", mode="characters")], ["Avatar_Ellen_Bio"])
        self.assertEqual([k for k, _ in indexer.search_textmap(kv, "deep", mode="items")], ["Weapon_DeepSea_01"])
        self.assertEqual(len(indexer.search_textmap(kv, "", mode="all", limit=2)), 2)

        with tempfile.TemporaryDirectory() as td:
            rows = [("CS_Intro_01", "Welcome to New Eridu, Proxy.")]
            p_json = indexer.export_textmap_subset(rows, Path(td) / "out.json", fmt="json")
            p_txt = indexer.export_textmap_subset(rows, Path(td) / "out.txt", fmt="txt")
            p_srt = indexer.export_textmap_subset(rows, Path(td) / "out.srt", fmt="srt")
            self.assertEqual(json.loads(p_json.read_text(encoding="utf-8")), {"CS_Intro_01": "Welcome to New Eridu, Proxy."})
            self.assertIn("CS_Intro_01\tWelcome to New Eridu, Proxy.", p_txt.read_text(encoding="utf-8"))
            srt_txt = p_srt.read_text(encoding="utf-8")
            self.assertIn("00:00:00,000 --> 00:00:03,000", srt_txt)
            self.assertIn("[CS_Intro_01] Welcome to New Eridu, Proxy.", srt_txt)

    def test_index_local_audio_tracks_pck_wem_and_bnk(self):
        with tempfile.TemporaryDirectory() as td:
            files_root = Path(td) / "files"
            pck_p = files_root / "Audio" / "10100.pck"
            bnk_bytes = _build_synthetic_bnk(555666, [888001, 888002])
            _build_synthetic_akpk(pck_p, bnk_bytes, b"RIFF" + b"\x00" * 16)

            amap = audio_map.OpenZenlessAudioMap(
                paths={},
                ext_keys={},
                wem_keys={"777001": r"Events\BGM_City\777001", "888001": r"Events\Play_Slash_01"},
                languages=audio_map.WWISE_LANGUAGES,
                meta={},
            )
            res = audio_map.index_local_audio_tracks(files_root, amap)
            self.assertEqual(len(res["music_sfx"]), 1)
            self.assertEqual(res["music_sfx"][0]["name"], "777001")
            self.assertEqual(res["music_sfx"][0]["folder"], "Events/BGM_City")
            self.assertEqual(len(res["soundbanks"]), 1)
            sb = res["soundbanks"][0]
            self.assertEqual(sb["bank_id"], "555666")
            self.assertEqual(sb["wem_ids"], [888001, 888002])
            self.assertEqual(sb["wem_count"], 2)
            self.assertEqual(sb["event_names"], ["Events/Play_Slash_01"])

    def test_cli_storage_and_textmap_search_json(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            old_tools, old_cache, old_crash = cfg.TOOLS_DIR, cfg.CACHE_DIR, cfg.CRASH_REPORTS_DIR
            cfg.TOOLS_DIR, cfg.CACHE_DIR, cfg.CRASH_REPORTS_DIR = base / "tools", base / "cache", base / "crashes"
            try:
                tm_cache = cfg.CACHE_DIR / "asset_map" / "textmap_cache.json"
                tm_cache.parent.mkdir(parents=True, exist_ok=True)
                tm_cache.write_text(
                    json.dumps({"Avatar_Ellen": "Ellen Joe", "CS_01": "Fade to black"}),
                    encoding="utf-8",
                )

                s_buf = io.StringIO()
                with contextlib.redirect_stdout(s_buf):
                    rc_s = cli.main(["storage", "--scan", "--root", str(base), "--json"])
                self.assertEqual(rc_s, 0)
                s_doc = json.loads(s_buf.getvalue())
                self.assertIn("components", s_doc)
                self.assertIn("caches", s_doc)

                t_buf = io.StringIO()
                with contextlib.redirect_stdout(t_buf):
                    rc_t = cli.main(["textmap-search", "ellen", "--mode", "characters", "--root", str(base), "--json"])
                self.assertEqual(rc_t, 0)
                t_rows = json.loads(t_buf.getvalue())
                self.assertEqual(t_rows, [{"id": "Avatar_Ellen", "text": "Ellen Joe"}])
            finally:
                cfg.TOOLS_DIR, cfg.CACHE_DIR, cfg.CRASH_REPORTS_DIR = old_tools, old_cache, old_crash

    def test_rust_bridge_preview_and_text_unpack_helpers(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            blk = base / "100.blk"
            blk.write_bytes(b"mhy1")
            out_tex = base / "tex"
            out_txt = base / "txt"

            with mock.patch("openzenless.rust_bridge.find_rust_bin", return_value=None):
                self.assertIsNone(rust_bridge.export_preview_textures_fast([blk], out_tex))
                self.assertIsNone(rust_bridge.unpack_text_assets_fast(blk, out_txt))

            fake_bin = base / "openzenless-rs"
            fake_bin.write_bytes(b"rs")

            def _fake_export_run(cmd, **_kwargs):
                out_dir = Path(cmd[cmd.index("--out") + 1])
                png = out_dir / "Texture2D" / "UI_Icon.png"
                png.parent.mkdir(parents=True, exist_ok=True)
                png.write_bytes(b"\x89PNG\r\n\x1a\n1234")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch("openzenless.rust_bridge.find_rust_bin", return_value=fake_bin),
                mock.patch("subprocess.run", side_effect=_fake_export_run) as mrun,
            ):
                pngs = rust_bridge.export_preview_textures_fast([blk], out_tex, asset_filter="UI_")
                self.assertIsNotNone(pngs)
                self.assertEqual([p.name for p in pngs], ["UI_Icon.png"])
                called_cmd = mrun.call_args[0][0]
                self.assertEqual(called_cmd[:2], [str(fake_bin), "export"])
                self.assertIn("--filter", called_cmd)

            def _fake_unpack_run(cmd, **_kwargs):
                out_dir = Path(cmd[cmd.index("--out") + 1])
                dat = out_dir / "TextMap_EN.bytes"
                dat.parent.mkdir(parents=True, exist_ok=True)
                dat.write_bytes(b"TMAP" * 64)
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch("openzenless.rust_bridge.find_rust_bin", return_value=fake_bin),
                mock.patch("subprocess.run", side_effect=_fake_unpack_run),
            ):
                files = rust_bridge.unpack_text_assets_fast(blk, out_txt)
                self.assertIsNotNone(files)
                self.assertEqual([p.name for p in files], ["TextMap_EN.bytes"])

    def test_targeted_cdn_download_respects_voice_langs_for_pcks(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            old_cfg = cfg.CONFIG_FILE
            cfg.CONFIG_FILE = base / "config.json"
            try:
                cfg.set_cdn_voice_langs(["ja-jp"])
                game_asset = cdn_downloader.SophonAsset(
                    name="ZenlessZoneZero_Data/StreamingAssets/Blocks/100.blk",
                    size=10,
                    md5="a",
                    asset_type=0,
                    chunks=(),
                )
                jp_asset = cdn_downloader.SophonAsset(
                    name="ZenlessZoneZero_Data/StreamingAssets/Audio/JP/Voice.pck",
                    size=20,
                    md5="b",
                    asset_type=0,
                    chunks=(),
                )
                game_man = {"manifest": {"id": "m_game"}}
                jp_man = {"manifest": {"id": "m_jp"}}
                info = {
                    "version": "2.6.0",
                    "manifests_by_field": {"game": game_man, "ja-jp": jp_man},
                }

                def _fake_load(man):
                    if man is game_man:
                        return [game_asset]
                    if man is jp_man:
                        return [jp_asset]
                    return []

                with (
                    mock.patch("openzenless.cdn_downloader.fetch_zzz_cdn_info", return_value=info),
                    mock.patch("openzenless.cdn_downloader._load_manifest_assets", side_effect=_fake_load),
                    mock.patch("openzenless.cdn_downloader.download_pc_build", return_value=base) as mdl,
                ):
                    cdn_downloader.download_targeted_assets(base, ["Voice.pck"], region="global")
                    self.assertEqual(mdl.call_args.kwargs["profile"], "assets")
                    self.assertEqual(mdl.call_args.kwargs["voice_langs"], ("ja-jp",))

                    cdn_downloader.download_targeted_assets(base, ["100.blk"], region="global")
                    self.assertEqual(mdl.call_args.kwargs["profile"], "blocks")
                    self.assertEqual(mdl.call_args.kwargs["voice_langs"], ())
            finally:
                cfg.CONFIG_FILE = old_cfg

    def test_extract_english_textmap_uses_rust_bridge_without_cli(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            blk = base / "files" / "Blocks" / "Data" / "tm.blk"
            blk.parent.mkdir(parents=True, exist_ok=True)
            blk.write_bytes(b"mhy1")
            fake_dat = base / "TextMap_EN.bytes"
            fake_dat.write_bytes(b"X" * 1_100_000)

            with (
                mock.patch("openzenless.indexer.find_english_textmap_blk", return_value=blk),
                mock.patch("openzenless.config.can_run_cli", return_value=False),
                mock.patch("openzenless.rust_bridge.is_rust_accelerator_available", return_value=True),
                mock.patch("openzenless.rust_bridge.unpack_text_assets_fast", return_value=[fake_dat]),
                mock.patch("openzenless.indexer.parse_zzz_flatbuffer_textmap", return_value={"CS_01": "Hello Proxy"}),
            ):
                kv, used_blk = indexer.extract_english_textmap(base)
                self.assertEqual(kv, {"CS_01": "Hello Proxy"})
                self.assertEqual(used_blk, blk)

    def test_gui_ux_more_drawer_queue_click_and_uncapped_blk_inspection(self):
        from openzenless import gui

        gui_path = Path(__file__).resolve().parents[1] / "openzenless" / "gui.py"
        src = gui_path.read_text(encoding="utf-8")
        ast.parse(src, filename=str(gui_path))

        # Queue button must not pass QPushButton.clicked(bool) directly into _toggle_queue_drawer(force)
        self.assertIn("btn_queue_toggle.clicked.connect(lambda _checked=False: self._toggle_queue_drawer())", src)
        self.assertNotIn("btn_queue_toggle.clicked.connect(self._toggle_queue_drawer)", src)

        # Basic/Character detail actions must cap row1 to 2 normal buttons + More ▾ reveal toggle
        self.assertIn("self.btn_basic_more", src)
        self.assertIn("self.basic_more_panel", src)
        self.assertNotIn("uniq[:250]", src)

        # Inspecting >250 map blocks must report all present blocks instead of truncating at 250
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            bdir = base / "com.HoYoverse.Nap" / "files" / "Blocks"
            bdir.mkdir(parents=True, exist_ok=True)
            names = []
            for i in range(310):
                p = bdir / f"{100000 + i}.blk"
                p.write_bytes(b"ABCD")
                names.append(f"Blocks/{p.name}")
            found, total, total_bytes = gui.inspect_blk_sources(base, names)
            self.assertEqual(found, 310)
            self.assertEqual(total, 310)
            self.assertEqual(total_bytes, 310 * 4)

    def test_blender_convert_cached_numpy_alpha_stats_and_progress(self):
        bc_path = Path(__file__).resolve().parents[1] / "openzenless" / "blender_convert.py"
        src = bc_path.read_text(encoding="utf-8")
        ast.parse(src, filename=str(bc_path))

        # Must cache and vectorize alpha stats via PNG IHDR fast-path + NumPy foreach_get
        self.assertIn("_img_alpha_cache = {}", src)
        self.assertIn("img.pixels.foreach_get(_buf)", src)
        self.assertIn("b'IHDR'", src)
        self.assertNotIn("vals = [px[i] for i in range(3, n, step)]", src)
        self.assertIn("if not (_gm['alpha_clip'] or _gm['blend']):", src)
        self.assertIn("print(f'Polishing {len(bpy.data.materials)} material(s)", src)
        self.assertIn("print(f'Exporting GLB ({len(bpy.data.objects)} objects", src)

    def test_vector_icon_kind_resolution_and_rendering(self):
        from openzenless import gui

        gui_path = Path(__file__).resolve().parents[1] / "openzenless" / "gui.py"
        src = gui_path.read_text(encoding="utf-8")
        self.assertNotIn("_make_fallback_avatar", src)
        self.assertEqual(gui.CATEGORY_ACCENTS.get("vfx"), "#c084fc")

        expected_pairs = [
            (("maps", "", ""), "maps"),
            (("characters", "", ""), "characters"),
            (("bangboo", "", ""), "bangboo"),
            (("monsters", "", ""), "monsters"),
            (("npcs", "", ""), "npcs"),
            (("weapons", "", "wengine"), "wengine"),
            (("weapons", "", "char_weapon"), "weapons"),
            (("props", "", ""), "props"),
            (("vfx", "", ""), "vfx"),
            (("media2d", "sprite_pack", ""), "media2d"),
            (("media2d", "spine", ""), "spine"),
            (("spine", "", ""), "spine"),
            (("audio", "voice_line", ""), "voice"),
            (("audio", "mapped_group", ""), "audio"),
            (("textmap", "", ""), "textmap"),
            (("fonts", "", ""), "fonts"),
            (("multi", "", ""), "multi"),
            (("unknown", "", ""), "default"),
        ]
        for (cat, sub, kk), exp_kind in expected_pairs:
            self.assertEqual(gui.resolve_vector_icon_kind(cat, sub, kk), exp_kind)

        try:
            import os
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication
        except ImportError:
            return

        _app = QApplication.instance() or QApplication([])
        for _, kind in expected_pairs:
            for sz, badge in ((18, False), (26, True), (70, True)):
                pix = gui.render_vector_icon_pixmap(kind, sz, "#38bdf8", badge=badge)
                self.assertFalse(pix.isNull(), f"{kind}@{sz}")
                self.assertEqual((pix.width(), pix.height()), (sz, sz))
                img = pix.toImage()
                non_empty = any(img.pixelColor(x, y).alpha() > 0 for y in range(sz) for x in range(sz))
                self.assertTrue(non_empty, f"transparent bitmap for {kind}@{sz}")

    def test_gui_multiselect_more_and_map_export_dir_fixes(self):
        from openzenless import error_reporting

        root = Path(__file__).resolve().parents[1]
        gui_src = (root / "openzenless" / "gui.py").read_text(encoding="utf-8")
        ui_src = (root / "openzenless" / "ui_panels.py").read_text(encoding="utf-8")
        err_src = (root / "openzenless" / "error_reporting.py").read_text(encoding="utf-8")
        bc_src = (root / "openzenless" / "blender_convert.py").read_text(encoding="utf-8")

        self.assertIn("self.btn_basic_more.setEnabled(True)", gui_src)
        self.assertIn('"maps": cfg.FINAL_ROOT / "Exports" / r["id"]', gui_src)
        self.assertIn('"maps": [Path("Exports") / item_id, Path("Exports") / "Maps" / item_id', gui_src)
        self.assertIn("except RuntimeError:", ui_src)
        self.assertIn("cfg.find_blender()", err_src)
        self.assertIn("Importing merged GLB", bc_src)
        diag = error_reporting.collect_diagnostics()
        self.assertIn("rust=", diag["tools_ok"])
        self.assertIn("blender=", diag["tools_ok"])


if __name__ == "__main__":
    unittest.main()
