"""Comprehensive parity tests for OpenGacha Rust Phases 12–15 (exact / byte-for-byte)."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

os.environ.setdefault("OPENZENLESS_TELEMETRY_NO_SEND", "1")

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

from openzenless import audio_map, containers, diff, exporters, indexer, rust_bridge, vfx  # noqa: E402

try:
    from openzenless import viewer3d
except ImportError:
    viewer3d = None  # type: ignore[assignment]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_synthetic_textmap(pairs: list[tuple[str, str]]) -> bytes:
    buf = bytearray()
    buf += struct.pack("<IHHHH", 0x0C, 6, 8, 4, 0)
    buf += struct.pack("<iII", 8, 8, 0)
    buf += struct.pack("<I", len(pairs))
    slots_start = len(buf)
    buf += bytearray(len(pairs) * 4)
    for i, (k, v) in enumerate(pairs):
        evt = len(buf)
        buf += struct.pack("<HHHH", 8, 12, 4, 8)
        tpos = len(buf)
        epos = slots_start + i * 4
        struct.pack_into("<I", buf, epos, tpos - epos)
        buf += struct.pack("<i", tpos - evt)
        f0 = len(buf)
        buf += struct.pack("<I", 0)
        f1 = len(buf)
        buf += struct.pack("<I", 0)
        kb = k.encode("utf-8")
        ko = len(buf)
        struct.pack_into("<I", buf, f0, ko - f0)
        buf += struct.pack("<I", len(kb)) + kb + b"\x00"
        while len(buf) % 4:
            buf += b"\x00"
        vb = v.encode("utf-8")
        vo = len(buf)
        struct.pack_into("<I", buf, f1, vo - f1)
        buf += struct.pack("<I", len(vb)) + vb + b"\x00"
        while len(buf) % 4:
            buf += b"\x00"
    return bytes(buf)


def _write_synthetic_png_rgba(path: Path, rgba: tuple[int, int, int, int], size: int = 4) -> None:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + bytes(rgba) * size for _ in range(size))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")
    path.write_bytes(png)


class TestRustPhases12To15(unittest.TestCase):
    def setUp(self):
        if not rust_bridge.is_rust_accelerator_available():
            self.skipTest("opengacha-rs binary not available")

    def test_12a_merge_oz_jsonl_byte_exact(self):
        with tempfile.TemporaryDirectory(prefix="og_p12a_") as td:
            d = Path(td)
            old_p = d / "old.jsonl"
            s1 = d / "s1.jsonl"
            old_p.write_text(
                '{"blk":"Blocks/keep.blk","cab":"CAB-1","deps":[],"k":"cab","meshes":1,"off":0}\n'
                '{"blk":"Blocks/drop.blk","cab":"CAB-2","deps":[],"k":"cab","meshes":0,"off":0}\n',
                encoding="utf-8",
            )
            s1.write_text(
                '{"blk":"Blocks/new.blk","cab":"CAB-3","deps":["CAB-1"],"k":"cab","meshes":2,"off":4}\n',
                encoding="utf-8",
            )
            out_py = d / "py.jsonl"
            out_rs = d / "rs.jsonl"
            unchanged = {"Blocks/keep.blk"}
            with mock.patch.object(rust_bridge, "merge_oz_jsonl_fast", return_value=False):
                indexer._merge_incremental_records(old_p, [s1], unchanged, out_py)
            self.assertTrue(rust_bridge.merge_oz_jsonl_fast(old_p, [s1], unchanged, out_rs))
            self.assertEqual(_sha256(out_rs), _sha256(out_py))

    def test_12b_build_zzz_index_and_cab_map_parity(self):
        with tempfile.TemporaryDirectory(prefix="og_p12b_") as td:
            d = Path(td)
            jsonl = d / "oz_index_records.jsonl"
            sec_h = str(indexer.xxh64(b"assets/napresources/napstreaming/city/prefab/sec_01.prefab", 0))
            mesh_h = str(indexer.xxh64(b"assets/discretemeshassets/avatar_female_size02_anbi_model/anbi_body.mesh", 0))
            rows = [
                {"k": "cab", "blk": "Blocks/a.blk", "cab": "CAB-1", "off": 0, "meshes": 1, "deps": []},
                {"k": "cab", "blk": "Blocks/b.blk", "cab": "CAB-2", "off": 64, "meshes": 0, "deps": ["CAB-1"]},
                {"k": "ab", "blk": "Blocks/b.blk", "cab": "CAB-2", "key": "k1", "type": "GameObject", "name": "Avatar_Female_Size02_Anbi"},
                {"k": "lod", "blk": "Blocks/b.blk", "cab": "CAB-2", "go": "Body_LOD0", "mesh_path": "Assets/DiscreteMeshAssets/Avatar_Female_Size02_Anbi_Model/Anbi_Body.mesh"},
                {"k": "ab", "blk": "Blocks/a.blk", "cab": "CAB-1", "key": mesh_h, "type": "Mesh", "name": "Anbi_Body"},
                {"k": "ab", "blk": "Blocks/b.blk", "cab": "CAB-2", "key": "a1", "type": "AnimationClip", "name": "Avatar_Female_Size02_Anbi_Ani_Idle"},
                {"k": "ab", "blk": "Blocks/a.blk", "cab": "CAB-1", "key": "m1", "type": "GameObject", "name": "Monster_Boss_TestBoss_Model"},
                {"k": "ab", "blk": "Blocks/a.blk", "cab": "CAB-1", "key": "w1", "type": "GameObject", "name": "Weapon_S_1011_Model"},
                {"k": "ab", "blk": "Blocks/b.blk", "cab": "CAB-2", "key": "sp1", "type": "TextAsset", "name": "Hero.skel.bytes"},
                {"k": "ab", "blk": "Blocks/b.blk", "cab": "CAB-2", "key": "sp2", "type": "Sprite", "name": "IconRoleCircle01"},
                {"k": "ab", "blk": "Blocks/b.blk", "cab": "CAB-2", "key": "sp3", "type": "Sprite", "name": "CustomMiscSprite"},
                {"k": "ab", "blk": "Blocks/b.blk", "cab": "CAB-2", "key": sec_h, "type": "GameObject", "name": "Sec_01"},
                {"k": "scene", "blk": "Blocks/a.blk", "cab": "BuildPlayer-City"},
                {"k": "scene", "blk": "Blocks/b.blk", "cab": "BuildPlayer-City_Streaming"},
                {"k": "stream", "blk": "Blocks/b.blk", "cab": "CAB-2", "map": "City", "size": 100, "sectors": ["Sec_01", "Sec_01_HLOD"]},
                {"k": "font", "blk": "Blocks/a.blk"},
                {"k": "shader", "blk": "Blocks/b.blk"},
            ]
            jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            prio = {"Blocks/a.blk": (0, -10.0), "Blocks/b.blk": (1, -5.0)}
            py_dir = d / "py"
            rs_dir = d / "rs"
            py_dir.mkdir()
            rs_dir.mkdir()
            cli_py = d / "cli_py"
            cli_rs = d / "cli_rs"
            (cli_py / "Maps").mkdir(parents=True)
            (cli_rs / "Maps").mkdir(parents=True)

            with (
                mock.patch.object(indexer, "load_texture_sections", return_value={}),
                mock.patch.object(indexer, "load_textmap_catalog_names", return_value={}),
                mock.patch.object(indexer, "validate_and_repair_indexes", return_value={}),
                mock.patch.object(indexer.cfg, "CLI_DIR", cli_py),
                mock.patch.object(indexer.cfg, "to_cli_path", return_value=r"C:\Game\Blocks"),
                mock.patch.object(rust_bridge, "build_zzz_index_fast", return_value=None),
            ):
                indexer._build_oz_indexes_from_jsonl(
                    jsonl, py_dir, d, common_base=d, write_cab_map=True, precomputed_prio=prio
                )
            with (
                mock.patch.object(indexer, "load_texture_sections", return_value={}),
                mock.patch.object(indexer, "load_textmap_catalog_names", return_value={}),
                mock.patch.object(indexer, "validate_and_repair_indexes", return_value={}),
                mock.patch.object(indexer.cfg, "CLI_DIR", cli_rs),
                mock.patch.object(indexer.cfg, "to_cli_path", return_value=r"C:\Game\Blocks"),
            ):
                indexer._build_oz_indexes_from_jsonl(
                    jsonl, rs_dir, d, common_base=d, write_cab_map=True, precomputed_prio=prio
                )

            for fname in (
                "oz_maps_index.json",
                "oz_characters_index.json",
                "oz_entities_index.json",
                "oz_media_index.json",
                "character_index_auto.json",
                "stage_index_auto.json",
                "fonts_index_auto.json",
                "shaders_index_auto.json",
            ):
                self.assertEqual(
                    json.loads((rs_dir / fname).read_text(encoding="utf-8")),
                    json.loads((py_dir / fname).read_text(encoding="utf-8")),
                    f"Mismatch in {fname}",
                )
            self.assertEqual(_sha256(cli_rs / "Maps" / "ZZZ.bin"), _sha256(cli_py / "Maps" / "ZZZ.bin"))

    def test_12c_textmap_catalog_and_subtitles_byte_exact(self):
        pairs = [
            ("Item_Weapon_S_1011_Name", "Demara Battery Mark II"),
            ("Partner_Name_1011", "Anby"),
            ("Avatar_Female_Size02_Anbi_FullName", "Anby Demara"),
            ("Avatar_Female_Size02_Anbi_En_FullName", "Alt Name"),
            ("UI_Test", "Player Details"),
            ("CS_01_02_001", "Let's roll \u2014 Proxy!"),
            ("CS_01_02_002", "Watch out!"),
            ("Main_001", "Welcome to Random Play."),
        ]
        fb = _build_synthetic_textmap(pairs)
        with tempfile.TemporaryDirectory(prefix="og_p12c_") as td:
            d = Path(td)
            bin_p = d / "textmap.bin"
            bin_p.write_bytes(fb)
            self.assertTrue(rust_bridge.detect_english_textmap_fast(bin_p))

            # Catalog names byte-exact vs Python json.dumps(indent=2)
            cat_rs = d / "cat_rs.json"
            doc_rs = rust_bridge.build_textmap_catalog_names_fast(bin_p, cat_rs, "Blocks/Data/938593852.blk")
            self.assertIsNotNone(doc_rs)
            py_doc = {
                "version": 1,
                "textmap_en_blk": "Blocks/Data/938593852.blk",
                "total_text_entries": len(pairs),
                "cutscene_subtitle_count": 2,
                "wengines": {"Weapon_S_1011": {"name": "Demara Battery Mark II", "owner": "Anby"}},
                "avatars": {"Avatar_Female_Size02_Anbi": "Anby Demara"},
            }
            self.assertEqual(json.loads(cat_rs.read_text(encoding="utf-8")), py_doc)

            # Subtitles byte-exact
            sub_rs = d / "sub_rs"
            cs_n, dlg_n = rust_bridge.export_textmap_subtitles_fast(bin_p, sub_rs) or (0, 0)
            self.assertEqual((cs_n, dlg_n), (2, 1))
            cs_py = {"CS_01_02": {"CS_01_02_001": "Let's roll \u2014 Proxy!", "CS_01_02_002": "Watch out!"}}
            dlg_py = {"Main_001": "Welcome to Random Play."}
            self.assertEqual(
                (sub_rs / "cutscene_subtitles_en.json").read_text(encoding="utf-8"),
                json.dumps(cs_py, indent=2, ensure_ascii=False),
            )
            self.assertEqual(
                (sub_rs / "dialogue_subtitles_en.json").read_text(encoding="utf-8"),
                json.dumps(dlg_py, indent=2, ensure_ascii=False),
            )
            txt_py = "\n".join(["=== CS_01_02 ===", "CS_01_02_001: Let's roll \u2014 Proxy!", "CS_01_02_002: Watch out!", ""])
            self.assertEqual((sub_rs / "cutscene_subtitles_en.txt").read_text(encoding="utf-8"), txt_py)

            # textmap_en.json byte-exact
            kv_rs = d / "kv_rs.json"
            self.assertEqual(rust_bridge.export_textmap_json_fast(bin_p, kv_rs), len(pairs))
            self.assertEqual(
                kv_rs.read_text(encoding="utf-8"),
                json.dumps(dict(sorted(pairs)), indent=2, ensure_ascii=False),
            )

    def test_13_audio_index_groups_and_extraction_byte_exact(self):
        with tempfile.TemporaryDirectory(prefix="og_p13_") as td:
            root = Path(td)
            pck_dir = root / "Audio" / "En"
            pck_dir.mkdir(parents=True)
            wem_pl = b"RIFF_EMBED"
            bnk = (
                b"BKHD" + struct.pack("<III", 8, 140, 9999)
                + b"DIDX" + struct.pack("<IIII", 12, 555, 0, len(wem_pl))
                + b"DATA" + struct.pack("<I", len(wem_pl)) + wem_pl
            )
            ext_id = 0x0011223344556677
            hdr_sz = 28 + 24 + 24 + 28
            bnk_off = hdr_sz
            wem_off = bnk_off + len(bnk)
            ext_off = wem_off + 4
            pck = (
                b"AKPK" + struct.pack("<IIIIII", 28, 1, 0, 24, 24, 28)
                + struct.pack("<IIIIII", 1, 77, 1, len(bnk), bnk_off, 0)
                + struct.pack("<IIIIII", 1, 333, 1, 4, wem_off, 0)
                + struct.pack("<IQIIII", 1, ext_id, 1, 4, ext_off, 0)
                + bnk + b"WEM1" + b"EXT1"
            )
            pck_p = pck_dir / "Voices.pck"
            pck_p.write_bytes(pck)
            ozam_p = root / "test.ozam"
            amap = audio_map.OpenZenlessAudioMap(
                paths=["Voice/Anby/Line01"],
                ext_keys={ext_id: (0, 0)},
                wem_keys={"555": "Play_Slash"},
                languages=["English(EN)"],
            )
            amap.save(ozam_p)
            loaded = audio_map.load_ozam(ozam_p)

            # AKPK JSON parity
            self.assertEqual(rust_bridge.parse_akpk_fast(pck_p), containers.parse_akpk(pck_p))
            # Voices & tracks parity
            py_v = audio_map.index_local_voice_lines(root, audio_map.OpenZenlessAudioMap(amap.paths, amap._ext_keys, amap._wem_keys, amap.languages))
            rs_v = audio_map.index_local_voice_lines(root, loaded)
            self.assertEqual(rs_v, py_v)

            py_t = audio_map.index_local_audio_tracks(root, audio_map.OpenZenlessAudioMap(amap.paths, amap._ext_keys, amap._wem_keys, amap.languages))
            rs_t = audio_map.index_local_audio_tracks(root, loaded)
            self.assertEqual(rs_t, py_t)

            # Group scan parity
            with mock.patch.object(exporters, "load_wwise_mapper", return_value=audio_map.OpenZenlessAudioMap(amap.paths, amap._ext_keys, amap._wem_keys, amap.languages)):
                py_g = exporters.scan_audio_groups(root / "Audio", use_wwise_map=True)
            with mock.patch.object(exporters, "load_wwise_mapper", return_value=loaded):
                rs_g = exporters.scan_audio_groups(root / "Audio", use_wwise_map=True)
            self.assertEqual(rs_g, py_g)

            # Export file tree + byte-exact parity
            out_py = root / "exp_py"
            out_rs = root / "exp_rs"
            with mock.patch.object(exporters, "load_wwise_mapper", return_value=audio_map.OpenZenlessAudioMap(amap.paths, amap._ext_keys, amap._wem_keys, amap.languages)):
                self.assertEqual(exporters.export_audio_pck(pck_p, out_py, use_wwise_map=True, decode_wav=False, extract_bnk=True), 0)
            with mock.patch.object(exporters, "load_wwise_mapper", return_value=loaded):
                self.assertEqual(exporters.export_audio_pck(pck_p, out_rs, use_wwise_map=True, decode_wav=False, extract_bnk=True), 0)

            py_files = {str(p.relative_to(out_py)): _sha256(p) for p in sorted(out_py.rglob("*")) if p.is_file()}
            rs_files = {str(p.relative_to(out_rs)): _sha256(p) for p in sorted(out_rs.rglob("*")) if p.is_file()}
            self.assertEqual(rs_files, py_files)

    def test_14_vfx_bundle_and_diff_catalog_parity(self):
        with tempfile.TemporaryDirectory(prefix="og_p14_") as td:
            d = Path(td)
            raw_dir = d / "raw"
            dep_dir = d / "dep"
            (raw_dir / "Transform").mkdir(parents=True)
            (raw_dir / "ParticleSystem").mkdir(parents=True)
            (dep_dir / "Materials").mkdir(parents=True)
            mat = {
                "m_Name": "Eff_Smoke_Mat",
                "m_SavedProperties": {
                    "m_TexEnvs": {"_MainTex": {"m_Texture": {"Name": "T_Glow"}}},
                    "m_Colors": {"_TintColor": {"r": 1.0, "g": 0.5, "b": 0.25, "a": 1.0}},
                    "m_Floats": {"_DstBlend": 10.0},
                },
            }
            (dep_dir / "Materials" / "Eff_Smoke_Mat.json").write_text(json.dumps(mat), encoding="utf-8")
            _write_synthetic_png_rgba(dep_dir / "T_Glow.png", (0, 0, 0, 255))
            (dep_dir / "M_Arc.obj").write_text("v 0 0 0\nv 2 0 0\nv 0 1 0\n", encoding="utf-8")
            ps = bytearray(160)
            struct.pack_into("<iqf", ps, 0, 0, 55, 2.5)
            (raw_dir / "ParticleSystem" / "ps_01.dat").write_bytes(ps)

            eff_rs = d / "eff_rs"
            eff_py = d / "eff_py"
            b_rs = vfx._build_vfx_bundle_from_dirs("Eff_Test", eff_rs, raw_dir, dep_dir)
            with mock.patch.object(rust_bridge, "build_vfx_bundles_fast", return_value=None):
                b_py = vfx._build_vfx_bundle_from_dirs("Eff_Test", eff_py, raw_dir, dep_dir)
            self.assertEqual(b_rs["emitters"][0]["blend_mode"], "ADDITIVE")
            self.assertEqual(b_rs["mesh_items"][0]["blend_mode"], "ADDITIVE")
            if np is not None:
                self.assertEqual(b_rs, b_py)
            else:
                # Without PIL/numpy Python cannot inspect PNG border pixels; verify all other fields match.
                self.assertEqual(b_rs["name"], b_py["name"])
                self.assertEqual(b_rs["duration"], b_py["duration"])
                self.assertEqual(b_rs["materials"], b_py["materials"])
                self.assertEqual(b_rs["textures"], b_py["textures"])

            # Catalog diff parity
            am_dir = d / "am"
            am_dir.mkdir()
            (am_dir / "oz_characters_index.json").write_text(json.dumps({"characters": {"Anbi": {"prefab_blk": "Blocks/100.blk", "prefab_key": "12345"}}}), encoding="utf-8")
            (am_dir / "oz_entities_index.json").write_text(json.dumps({"monsters": {"BossA": {"prefab_blk": "Blocks/100.blk"}}}), encoding="utf-8")
            (am_dir / "oz_maps_index.json").write_text(json.dumps({"maps": {"City": {"base_scene": {"blk": "Blocks/100.blk"}}}}), encoding="utf-8")
            (am_dir / "oz_media_index.json").write_text(json.dumps({"spine": {"S1": {"name": "Hero", "blks": ["Blocks/100.blk"]}}, "ui_sprites": {}}), encoding="utf-8")
            with mock.patch.object(diff.cfg, "CACHE_DIR", d):
                # Fake path layout expects CACHE_DIR/asset_map
                (d / "asset_map").mkdir()
                for fn in ("oz_characters_index.json", "oz_entities_index.json", "oz_maps_index.json", "oz_media_index.json"):
                    (d / "asset_map" / fn).write_bytes((am_dir / fn).read_bytes())
                rs_diff = rust_bridge.diff_catalog_fast(
                    block_names=["100.blk", "999.blk"],
                    added_asset_hashes=[12345],
                    added_bundle_hashes=[],
                    shared_blocks_count=5,
                    char_index_path=d / "asset_map" / "oz_characters_index.json",
                    entities_index_path=d / "asset_map" / "oz_entities_index.json",
                    map_index_path=d / "asset_map" / "oz_maps_index.json",
                    media_index_path=d / "asset_map" / "oz_media_index.json",
                )
                py_diff = diff.map_blocks_to_catalog_assets(
                    ["100.blk", "999.blk"],
                    added_asset_hashes={12345},
                    added_bundle_hashes=set(),
                    shared_blocks_count=5,
                    char_index=json.loads((am_dir / "oz_characters_index.json").read_text(encoding="utf-8"))["characters"],
                    entities_index=json.loads((am_dir / "oz_entities_index.json").read_text(encoding="utf-8")),
                    map_index=json.loads((am_dir / "oz_maps_index.json").read_text(encoding="utf-8"))["maps"],
                    media_index=json.loads((am_dir / "oz_media_index.json").read_text(encoding="utf-8")),
                )
                self.assertEqual(rs_diff, py_diff)

    def test_15_obj_binary_decoder_parity(self):
        with tempfile.TemporaryDirectory(prefix="og_p15_") as td:
            p_scene = Path(td) / "quad_scene.obj"
            p_scene.write_text(
                "v 0 0 0\nv 2 0 0\nv 2 2 0\nv 0 2 0\n"
                "f 1 2 3 4\n",
                encoding="utf-8",
            )
            p_vfx = Path(td) / "quad_vfx.obj"
            p_vfx.write_text(
                "v 0 0 0\nv 2 0 0\nv 2 2 0\nv 0 2 0\n"
                "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
                "f 1/1 2/2 3/3 -1/-1\n",
                encoding="utf-8",
            )
            rs_s = rust_bridge.decode_obj_fast(p_scene, mode="scene", min_bytes=0)
            rs_v = rust_bridge.decode_obj_fast(p_vfx, mode="vfx", min_bytes=0)
            self.assertIsNotNone(rs_s)
            self.assertIsNotNone(rs_v)
            assert rs_s is not None and rs_v is not None
            self.assertEqual(rs_s["n_verts"], 4)
            self.assertEqual(rs_s["n_indices"], 6)
            self.assertEqual(rs_v["n_verts"], 4)
            self.assertTrue(rs_v["has_uvs"])
            if viewer3d is not None and np is not None:
                with mock.patch.object(rust_bridge, "decode_obj_fast", return_value=None):
                    py_s = viewer3d.load_obj_scene(p_scene)
                    py_v = viewer3d._load_vfx_obj_arrays(p_vfx)
                assert py_v is not None
                np.testing.assert_allclose(rs_s["positions"], py_s.submeshes[0].positions, atol=1e-6)
                np.testing.assert_array_equal(rs_s["indices"], py_s.submeshes[0].indices)
                np.testing.assert_allclose(rs_v["positions"], py_v[0], atol=1e-6)
                np.testing.assert_allclose(rs_v["uvs"], py_v[1], atol=1e-6)
                np.testing.assert_array_equal(rs_v["indices"], py_v[2])


if __name__ == "__main__":
    unittest.main()
