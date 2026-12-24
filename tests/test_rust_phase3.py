"""Tests for Phase 3 `openzenless-rs` bridge helpers and zero-Wine/zero-vgmstream routing."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from openzenless import config as cfg
from openzenless import containers, exporters, lighting, portraits, rust_bridge, vfx


def _fake_completed(returncode: int = 0, stdout: str = "", stderr: str = ""):
    return mock.MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)


class RustBridgePhase3UnitTests(unittest.TestCase):
    def test_decode_wem_to_wav_fast_checks_size_and_delete_flag(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wem = root / "clip.wem"
            wav = root / "clip.wav"
            wem.write_bytes(b"RIFF" + b"\x00" * 32)
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **_kw):
                seen_cmds.append(list(cmd))
                out_idx = cmd.index("--out") + 1
                Path(cmd[out_idx]).write_bytes(b"RIFF" + b"\x00" * 60)
                return _fake_completed(0)

            with (
                mock.patch.object(rust_bridge, "find_rust_bin", return_value=Path("/fake/openzenless-rs")),
                mock.patch.object(rust_bridge.subprocess, "run", side_effect=fake_run),
            ):
                self.assertTrue(rust_bridge.decode_wem_to_wav_fast(wem, wav, delete_wem=False))
                self.assertNotIn("--delete-wem", seen_cmds[0])

                wav.unlink()
                self.assertTrue(rust_bridge.decode_wem_to_wav_fast(wem, wav, delete_wem=True))
                self.assertIn("--delete-wem", seen_cmds[1])

            # Tiny <= 44B WAV output should be treated as failure
            wav.unlink()
            def fake_tiny(cmd, **_kw):
                out_idx = cmd.index("--out") + 1
                Path(cmd[out_idx]).write_bytes(b"tiny")
                return _fake_completed(0)

            with (
                mock.patch.object(rust_bridge, "find_rust_bin", return_value=Path("/fake/openzenless-rs")),
                mock.patch.object(rust_bridge.subprocess, "run", side_effect=fake_tiny),
            ):
                self.assertFalse(rust_bridge.decode_wem_to_wav_fast(wem, wav))

    def test_decode_wem_batch_fast_writes_and_cleans_tsv(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jobs = [
                (root / "a.wem", root / "out" / "a.wav"),
                (root / "b.wem", root / "out" / "b.wav"),
            ]
            captured_tsv: list[str] = []
            seen_tsv_paths: list[Path] = []
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **_kw):
                seen_cmds.append(list(cmd))
                tsv_p = Path(cmd[cmd.index("--jobs") + 1])
                seen_tsv_paths.append(tsv_p)
                captured_tsv.append(tsv_p.read_text(encoding="utf-8"))
                return _fake_completed(0, stdout="Decoded 2/2\n")

            logs: list[str] = []
            with (
                mock.patch.object(rust_bridge, "find_rust_bin", return_value=Path("/fake/openzenless-rs")),
                mock.patch.object(rust_bridge.subprocess, "run", side_effect=fake_run),
            ):
                ok = rust_bridge.decode_wem_batch_fast(jobs, delete_wem=True, log_cb=logs.append)

            self.assertTrue(ok)
            self.assertIn("--jobs", seen_cmds[0])
            self.assertIn("--delete-wem", seen_cmds[0])
            self.assertEqual(
                captured_tsv[0],
                f"{jobs[0][0]}\t{jobs[0][1]}\n{jobs[1][0]}\t{jobs[1][1]}\n",
            )
            self.assertFalse(seen_tsv_paths[0].exists())
            self.assertTrue(any("Decoded 2/2" in ln for ln in logs))

    def test_scan_blk_json_fast_passes_json_and_bytype(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            blk = root / "123.blk"
            blk.write_bytes(b"blk\x00")
            out_dir = root / "json_out"
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **_kw):
                seen_cmds.append(list(cmd))
                return _fake_completed(0, stdout="Exported 3 asset(s)\n")

            with (
                mock.patch.object(rust_bridge, "find_rust_bin", return_value=Path("/fake/openzenless-rs")),
                mock.patch.object(rust_bridge.subprocess, "run", side_effect=fake_run),
            ):
                ok, log_txt = rust_bridge.scan_blk_json_fast(blk, out_dir, types=["Material", "Mesh"])

            self.assertTrue(ok)
            self.assertIn("Exported 3", log_txt)
            cmd = seen_cmds[0]
            self.assertIn("--mode", cmd)
            self.assertEqual(cmd[cmd.index("--mode") + 1], "json")
            self.assertEqual(cmd[cmd.index("--group-assets") + 1], "bytype")
            self.assertEqual(cmd[cmd.index("--types") + 1], "Material,Mesh")

    def test_export_blks_fast_allowlist_modes_and_flags(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            b1 = root / "1.blk"
            b2 = root / "2.blk"
            hfile = root / "hashes.txt"
            out_dir = root / "out"

            with (
                mock.patch.object(rust_bridge, "find_rust_bin", return_value=Path("/fake/openzenless-rs")),
                mock.patch.object(rust_bridge.subprocess, "run") as m_run,
            ):
                m_run.return_value = _fake_completed(0)

                # Disallowed in Convert mode -> returns None without invoking binary
                self.assertIsNone(
                    rust_bridge.export_blks_fast([b1], out_dir, types=["GameObject"], export_mode="Convert")
                )
                self.assertIsNone(
                    rust_bridge.export_blks_fast([b1], out_dir, types=["AudioClip"], export_mode="Convert")
                )
                m_run.assert_not_called()

                # Supported Convert types -> single positional blk + flags
                rc1 = rust_bridge.export_blks_fast(
                    [b1],
                    out_dir,
                    types=["Texture2D", "Sprite", "TextAsset", "Material", "AnimationClip", "Font", "Mesh", "Shader"],
                    export_mode="Convert",
                    name_filter="Anbi_.*",
                    cab_filter="CAB-1234",
                    group_assets="BySource",
                    mesh_format="obj",
                )
                self.assertEqual(rc1, 0)
                cmd1 = m_run.call_args.args[0]
                self.assertIn(str(b1), cmd1)
                self.assertNotIn("--blk-list", cmd1)
                self.assertEqual(cmd1[cmd1.index("--mode") + 1], "convert")
                self.assertEqual(cmd1[cmd1.index("--filter-regex") + 1], "Anbi_.*")
                self.assertEqual(cmd1[cmd1.index("--cab-filter") + 1], "CAB-1234")
                self.assertEqual(cmd1[cmd1.index("--group-assets") + 1], "bysource")
                self.assertEqual(cmd1[cmd1.index("--format") + 1], "obj")

                # Multi-blk Raw/JSON allows arbitrary types + --blk-list + --container-hash-file
                blk_list_seen: list[str] = []
                blk_list_paths: list[Path] = []

                def fake_multi(cmd, **_kw):
                    lp = Path(cmd[cmd.index("--blk-list") + 1])
                    blk_list_paths.append(lp)
                    blk_list_seen.append(lp.read_text(encoding="utf-8"))
                    return _fake_completed(0)

                m_run.side_effect = fake_multi
                rc2 = rust_bridge.export_blks_fast(
                    [b1, b2],
                    out_dir,
                    types=["GameObject", "ParticleSystem"],
                    export_mode="Raw",
                    container_hash_file=hfile,
                )
                self.assertEqual(rc2, 0)
                cmd2 = m_run.call_args.args[0]
                self.assertEqual(cmd2[cmd2.index("--mode") + 1], "raw")
                self.assertEqual(cmd2[cmd2.index("--container-hash-file") + 1], str(hfile))
                self.assertEqual(blk_list_seen[0], f"{b1}\n{b2}\n")
                self.assertFalse(blk_list_paths[0].exists())

    def test_extract_map_lights_and_export_scene_glb_fast(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            b1 = root / "scene.blk"
            out_lights = root / "scene_lights.json"
            scene_glb = root / "scene.glb"
            tsv_contents: list[str] = []

            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **_kw):
                seen_cmds.append(list(cmd))
                if "extract-lights" in cmd:
                    tp = Path(cmd[cmd.index("--targets-file") + 1])
                    tsv_contents.append(tp.read_text(encoding="utf-8"))
                    Path(cmd[cmd.index("--out") + 1]).write_text('{"map":"MainCityStreet","lights":[]}', encoding="utf-8")
                elif "export" in cmd:
                    Path(cmd[cmd.index("--scene-out") + 1]).write_bytes(b"glTF" + b"\x00" * 16)
                return _fake_completed(0)

            with (
                mock.patch.object(rust_bridge, "find_rust_bin", return_value=Path("/fake/openzenless-rs")),
                mock.patch.object(rust_bridge.subprocess, "run", side_effect=fake_run),
            ):
                got_lights = rust_bridge.extract_map_lights_fast(
                    "MainCityStreet", [(b1, "CAB-abcd")], out_lights, max_lights=256
                )
                got_glb = rust_bridge.export_scene_glb_fast([b1], scene_glb, filter_substr="Hero")

            self.assertEqual(got_lights, out_lights)
            self.assertEqual(tsv_contents[0], f"{b1}\tCAB-abcd\n")
            self.assertEqual(got_glb, scene_glb)
            for c in seen_cmds:
                self.assertIn("--game", c)
                self.assertEqual(c[c.index("--game") + 1], "zzz")


class ZeroWineZeroVgmstreamRoutingTests(unittest.TestCase):
    def test_scan_blk_json_routes_through_rust_without_wine(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            blk = root / "1001.blk"
            blk.write_bytes(b"blk\x00")
            out_dir = root / "json"

            def fake_scan(blk_path, target_dir, *, types=None, log_cb=None):
                p = Path(target_dir) / "Texture2D" / "Hero.json"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('{"m_Name":"Hero"}', encoding="utf-8")
                return True, "[rust] ok"

            with (
                mock.patch.object(cfg, "CLI_EXE", root / "missing_cli.exe"),
                mock.patch.object(cfg, "can_run_cli", return_value=False),
                mock.patch.object(rust_bridge, "scan_blk_json_fast", side_effect=fake_scan),
            ):
                tdir, rows, log_txt = containers.scan_blk_json(blk, out_dir=out_dir)

            self.assertEqual(tdir, out_dir)
            self.assertEqual(log_txt, "[rust] ok")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["type"], "Texture2D")
            self.assertEqual(rows[0]["name"], "Hero")

    def test_lighting_extract_map_lights_routes_without_cli(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            blk = root / "Blocks" / "999.blk"
            blk.parent.mkdir(parents=True)
            blk.write_bytes(b"blk\x00")
            map_dir = root / "out_map"
            idx_mock = {
                "TestMap": {"base_scene": {"blk": "Blocks/999.blk", "cab": "CAB-1111"}}
            }

            def fake_lights(map_name, targets, out_path, *, max_lights=512, log_cb=None):
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(json.dumps({"map": map_name, "lights": []}), encoding="utf-8")
                return out_path

            with (
                mock.patch.object(cfg, "can_run_cli", return_value=False),
                mock.patch.object(rust_bridge, "is_rust_accelerator_available", return_value=True),
                mock.patch.object(lighting, "load_oz_map_index", return_value=idx_mock),
                mock.patch.object(rust_bridge, "extract_map_lights_fast", side_effect=fake_lights) as m_fast,
            ):
                out_p = lighting.extract_map_lights("TestMap", map_dir, game_root=root)

            self.assertEqual(out_p, map_dir / "scene_lights.json")
            m_fast.assert_called_once()

    def test_audio_helpers_work_via_rust_without_vgmstream(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing_vgm = root / "missing_vgmstream"
            cache_dir = root / "cache"
            with (
                mock.patch.object(cfg, "VGMSTREAM_CLI", missing_vgm),
                mock.patch.object(cfg, "CACHE_DIR", cache_dir),
                mock.patch.object(rust_bridge, "is_rust_accelerator_available", return_value=True),
            ):
                self.assertTrue(exporters._ensure_audio_tools(False, True))

                def fake_dec(wem_path, wav_path, *, delete_wem=False):
                    wav_path.write_bytes(b"RIFF" + b"\x00" * 60)
                    if delete_wem:
                        wem_path.unlink(missing_ok=True)
                    return True

                with mock.patch.object(rust_bridge, "decode_wem_to_wav_fast", side_effect=fake_dec):
                    out_wav = exporters._decode_wem_bytes_to_wav(b"RIFF" + b"\x01" * 40, "voice_1")
                    self.assertTrue(out_wav.is_file())
                    self.assertFalse(out_wav.with_suffix(".wem").exists())

                w_src = root / "batch.wem"
                w_dst = root / "batch.wav"
                w_src.write_bytes(b"RIFF")

                def fake_batch(jobs, *, delete_wem=True, log_cb=None):
                    for s, d in jobs:
                        d.write_bytes(b"RIFF" + b"\x00" * 60)
                        if delete_wem:
                            s.unlink(missing_ok=True)
                    return True

                with mock.patch.object(rust_bridge, "decode_wem_batch_fast", side_effect=fake_batch) as m_b:
                    exporters._decode_wav_jobs([(w_src, w_dst)])
                    m_b.assert_called_once()
                    self.assertTrue(w_dst.is_file())
                    self.assertFalse(w_src.exists())

    def test_exporters_export_blks_batch_routing_and_gameobject_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            b1 = root / "a.blk"
            b2 = root / "b.blk"
            b1.write_bytes(b"1")
            b2.write_bytes(b"2")
            out_dir = root / "out"

            with (
                mock.patch.object(cfg, "can_run_cli", return_value=False),
                mock.patch.object(cfg, "CLI_EXE", root / "missing_cli.exe"),
                mock.patch.object(rust_bridge, "is_rust_accelerator_available", return_value=True),
                mock.patch.object(rust_bridge, "export_blks_fast", return_value=0) as m_exp,
            ):
                rc_anim = exporters.export_blks_batch([b1, b2], out_dir, types=["AnimationClip"], export_mode="Convert")
                rc_raw = exporters.export_blks_batch([b1], out_dir, types=["GameObject"], export_mode="Raw")
                self.assertEqual(rc_anim, 0)
                self.assertEqual(rc_raw, 0)
                self.assertEqual(m_exp.call_count, 2)

                # GameObject in Convert mode must fall back to CLI (which raises when CLI missing)
                with self.assertRaises(FileNotFoundError):
                    exporters.export_blks_batch([b1], out_dir, types=["GameObject"], export_mode="Convert")

    def test_vfx_and_portraits_route_through_rust_without_wine(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            blk = root / "Blocks" / "555.blk"
            blk.parent.mkdir(parents=True)
            blk.write_bytes(b"blk\x00")
            rec_file = root / "cache" / "asset_map" / "oz_index_records.jsonl"
            rec_file.parent.mkdir(parents=True)
            rec_file.write_text(
                json.dumps({"type": "Texture2D", "name": "IconRoleAnbi", "blk": "Blocks/555.blk"}) + "\n",
                encoding="utf-8",
            )

            # 1. Portraits local icon extraction without Wine
            store = portraits.PortraitStore(cache_dir=root / "portraits")
            def fake_portrait_rust(blk_paths, out_dir, **_kw):
                png = Path(out_dir) / "Texture2D" / "IconRoleAnbi.png"
                png.parent.mkdir(parents=True, exist_ok=True)
                png.write_bytes(b"\x89PNG" + b"\x00" * 100)
                return 0

            with (
                mock.patch.object(cfg, "CACHE_DIR", root / "cache"),
                mock.patch.object(cfg, "can_run_cli", return_value=False),
                mock.patch.object(rust_bridge, "is_rust_accelerator_available", return_value=True),
                mock.patch.object(rust_bridge, "export_blks_fast", side_effect=fake_portrait_rust),
            ):
                got_icons = store.extract_local_icons(game_root=root, icon_names=["IconRoleAnbi"])
            self.assertIn("IconRoleAnbi", got_icons)
            self.assertTrue(got_icons["IconRoleAnbi"].is_file())

            # 2. VFX batch export without Wine
            vfx_out = root / "exports"
            prefabs = [{"name": "Eff_Test_Spark", "blk": "Blocks/555.blk", "cab": "CAB-9999", "key": "123"}]
            vfx_calls: list[tuple[str, str]] = []

            def fake_vfx_rust(blk_paths, out_dir, *, types, export_mode="Convert", mesh_format="glb", **_kw):
                vfx_calls.append((export_mode, mesh_format))
                return 0

            with (
                mock.patch.object(cfg, "can_run_cli", return_value=False),
                mock.patch.object(rust_bridge, "is_rust_accelerator_available", return_value=True),
                mock.patch.object(vfx, "find_vfx_prefabs", return_value=prefabs),
                mock.patch.object(vfx, "load_res_dat_graph", return_value=None),
                mock.patch.object(rust_bridge, "export_blks_fast", side_effect=fake_vfx_rust),
            ):
                res = vfx.export_vfx_batch(["Eff_Test_Spark"], game_root=root, out_root=vfx_out, force=True)

            self.assertIn("Eff_Test_Spark", res)
            self.assertTrue(res["Eff_Test_Spark"].is_file())
            self.assertEqual(vfx_calls, [("Raw", "glb"), ("Convert", "obj")])


if __name__ == "__main__":
    unittest.main()
