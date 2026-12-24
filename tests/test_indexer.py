"""Unit tests for indexer FlatBuffer TextMap decoding and entity/sprite rules."""
from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openzenless import indexer


def _build_synthetic_textmap_flatbuffer(pairs: list[tuple[str, str]]) -> bytes:
    """Build a valid forward-offset FlatBuffer matching ZZZ's TextMap header (root=12, vt=6)."""
    # Bytes 0..4: root=12 | 4..6: pad | 6..12: root_vt (6, 8, 4) | 12..20: root_table (soff=6, vec_rel)
    root_pos = 12
    root_vt_pos = 6
    vec_pos = 20
    entry_vt_pos = vec_pos + 4 + 4 * len(pairs)
    entry_start = entry_vt_pos + 8  # entry_vt is 8 bytes (<HHHH)
    str_start = entry_start + 12 * len(pairs)

    buf = bytearray(str_start)
    struct.pack_into("<I", buf, 0, root_pos)
    struct.pack_into("<HHH", buf, root_vt_pos, 6, 8, 4)
    struct.pack_into("<iI", buf, root_pos, root_pos - root_vt_pos, vec_pos - (root_pos + 4))
    struct.pack_into("<I", buf, vec_pos, len(pairs))
    struct.pack_into("<HHHH", buf, entry_vt_pos, 8, 12, 4, 8)

    def _add_str(s: str) -> int:
        while len(buf) % 4:
            buf.append(0)
        pos = len(buf)
        raw = s.encode("utf-8")
        buf.extend(struct.pack("<I", len(raw)))
        buf.extend(raw)
        buf.append(0)
        return pos

    for i, (k, v) in enumerate(pairs):
        t_pos = entry_start + i * 12
        struct.pack_into("<I", buf, vec_pos + 4 + i * 4, t_pos - (vec_pos + 4 + i * 4))
        k_pos = _add_str(k)
        v_pos = _add_str(v)
        struct.pack_into(
            "<iII",
            buf,
            t_pos,
            t_pos - entry_vt_pos,
            k_pos - (t_pos + 4),
            v_pos - (t_pos + 8),
        )
    return bytes(buf)


def _build_synthetic_nap_res_dat(bundle_stride: int, trailing_bytes: bytes = b"") -> bytes:
    """Build a minimal synthetic `Res.dat` payload with 36-byte (3.4+) or 44-byte (<=3.3) bundle records."""
    buf = bytearray()
    name = b"Res"
    buf.extend(struct.pack("<I", len(name)) + name)
    while len(buf) % 4:
        buf.append(0)

    # 2 assets: <IQ (bundle_idx, path_hash)
    buf.extend(struct.pack("<i", 2))
    buf.extend(struct.pack("<IQ", 0, 1111))
    buf.extend(struct.pack("<IQ", 1, 2222))

    # 2 bundles
    buf.extend(struct.pack("<i", 2))
    if bundle_stride == 36:
        buf.extend(struct.pack("<IQQIIII", 0, 1001, 0xAA, 0, 0, 1, 123))
        buf.extend(struct.pack("<IQQIIII", 1, 1002, 0xBB, 4096, 1, 1, 456))
    elif bundle_stride == 44:
        buf.extend(struct.pack("<IQQIIIIII", 0, 1001, 0xAA, 0, 0, 1, 1, 2, 123))
        buf.extend(struct.pack("<IQQIIIIII", 1, 1002, 0xBB, 4096, 1, 1, 3, 4, 456))
    else:
        raise ValueError(f"Unsupported test bundle stride: {bundle_stride}")

    # 2 blocks: <QB (block_hash, location) padded to 4 bytes
    buf.extend(struct.pack("<i", 2))
    buf.extend(struct.pack("<QB", 9001, 0))
    buf.extend(struct.pack("<QB", 9002, 0))
    while len(buf) % 4:
        buf.append(0)

    # 1 child bundle reference: bundle 0 -> bundle 1
    buf.extend(struct.pack("<i", 1))
    buf.extend(struct.pack("<I", 1))
    buf.extend(trailing_bytes)
    return bytes(buf)


class TestIndexer(unittest.TestCase):
    def test_flatbuffer_textmap_decoder_raw_and_prefixed(self):
        pairs = [
            ("CS_00_00_010", "The legacy of Helios Academy..."),
            ("Item_Weapon_S_1191_Name", "Deep Sea Visitor"),
            ("Avatar_Female_Size02_Ellen_FullName", "Ellen Joe"),
        ]
        fb = _build_synthetic_textmap_flatbuffer(pairs)
        self.assertEqual(indexer.parse_zzz_flatbuffer_textmap(fb), dict(pairs))

        # Wrap inside AnimeStudio Raw TextAsset header (<u32 name_len><name><pad4><u32 len><payload>)
        name = b"TextMap_EN"
        hdr = bytearray(struct.pack("<I", len(name)) + name)
        while len(hdr) % 4:
            hdr.append(0)
        hdr.extend(struct.pack("<I", len(fb)))
        wrapped = bytes(hdr) + fb
        self.assertEqual(indexer.parse_zzz_flatbuffer_textmap(wrapped), dict(pairs))

    def test_entity_classifier_filters_transform_state_wrappers(self):
        self.assertEqual(
            indexer._classify_entity_gameobject("Weapon_S_1191"),
            ("weapons", "wengine", "Weapon_S_1191", "base"),
        )
        self.assertIsNone(indexer._classify_entity_gameobject("Weapon_S_Common_02_Transform_Idle"))
        self.assertIsNone(indexer._classify_entity_gameobject("Weapon_S_Common_02_Transform_Loop"))
        self.assertIsNone(indexer._classify_entity_gameobject("Weapon_S_Common_02_Transform_Start"))

    def test_ui_sprite_buckets_partition_without_overlap_except_other(self):
        self.assertEqual(len(indexer._UI_SPRITE_BUCKET_RES), 15)
        matched = [
            k for k, _, _, rx in indexer._UI_SPRITE_BUCKET_RES if rx and rx.search("Weapon_S_1191_Icon")
        ]
        self.assertEqual(matched, ["wengines"])
        matched_emoji = [
            k for k, _, _, rx in indexer._UI_SPRITE_BUCKET_RES if rx and rx.search("IconEmoji_01")
        ]
        self.assertEqual(matched_emoji, ["emojis_stickers"])

    def test_parse_nap_res_dat_v33_and_v34_schemas(self):
        for stride, trailing in ((44, b"\x00" * 16), (36, b"")):
            raw = _build_synthetic_nap_res_dat(stride, trailing_bytes=trailing)
            parsed = indexer.parse_nap_res_dat(raw)
            self.assertEqual(parsed["bundle_stride"], stride)
            self.assertEqual(parsed["n_assets"], 2)
            self.assertEqual(parsed["n_bundles"], 2)
            self.assertEqual(parsed["blocks"], ["9001.blk", "9002.blk"])
            self.assertEqual(parsed["blk_off_to_bundle"][("9002.blk", 4096)], (1, 1002))
            self.assertEqual(
                parsed["resolve_blks"](path_hashes=[1111], include_deps=False),
                ["9001.blk"],
            )
            self.assertEqual(
                sorted(parsed["resolve_blks"](path_hashes=[1111], include_deps=True)),
                ["9001.blk", "9002.blk"],
            )

    def test_sync_incremental_index_reuses_main_state_even_for_cdn_root(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            game_root = tmp / "game"
            blocks_dir = game_root / "ZenlessZoneZero_Data" / "StreamingAssets" / "Blocks"
            blocks_dir.mkdir(parents=True)
            blk = blocks_dir / "12345.blk"
            blk.write_bytes(b"blk")

            cache_dir = tmp / "cache"
            map_dir = cache_dir / "asset_map"
            map_dir.mkdir(parents=True)
            cli_dir = tmp / "cli"
            (cli_dir / "Maps").mkdir(parents=True)

            files_root = indexer.cfg.resolve_files_root(game_root)
            with (
                mock.patch.object(indexer.cfg, "CACHE_DIR", cache_dir),
                mock.patch.object(indexer.cfg, "CLI_DIR", cli_dir),
                mock.patch.object(indexer.cfg, "is_cdn_workspace_root", return_value=True),
                mock.patch.object(indexer.subprocess, "run") as subp_run,
            ):
                common_base, _, _ = indexer.cfg.collect_ordered_blks_with_prio(game_root, use_cache=False)
                rel = indexer._blk_rel_for_state(blk, common_base)
                st = blk.stat()
                (map_dir / "oz_index_blk_state.json").write_text(
                    json.dumps({"version": 1, "files_root": str(files_root), "blks": {rel: [st.st_size, st.st_mtime_ns]}}),
                    encoding="utf-8",
                )
                (map_dir / "oz_index_records.jsonl").write_text("{}\n", encoding="utf-8")
                cab_bin = cli_dir / "Maps" / "ZZZ.bin"
                indexer._write_cab_map_bin({}, "Z:\\stale_base", cab_bin)
                (cli_dir / "Maps" / "ZZZ.ozmeta.json").write_text(
                    json.dumps({"version": 2, "files_root": str(files_root), "blk_count": 1}),
                    encoding="utf-8",
                )

                logs: list[str] = []
                ok = indexer.sync_ondemand_blks_index(game_root, log_cb=logs.append)
                self.assertTrue(ok)
                subp_run.assert_not_called()
                self.assertFalse(any("Scanning" in m for m in logs))
                retargeted, _ = indexer._read_csharp_str(cab_bin.read_bytes(), 0)
                self.assertEqual(retargeted, indexer.cfg.to_cli_path(common_base))

    def test_active_index_records_path_finds_workspace_jsonl(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cache_dir = tmp / "cache"
            game_root = tmp / "cdn_game"
            blocks_dir = game_root / "ZenlessZoneZero_Data" / "StreamingAssets" / "Blocks"
            blocks_dir.mkdir(parents=True)
            files_root = indexer.cfg.resolve_files_root(game_root)
            ws_dir = cache_dir / "workspaces" / indexer._ws_hash(files_root)
            ws_dir.mkdir(parents=True)
            ws_rec = ws_dir / "oz_index_records.jsonl"
            ws_rec.write_text("{}\n", encoding="utf-8")

            with mock.patch.object(indexer.cfg, "CACHE_DIR", cache_dir):
                found = indexer.active_index_records_path(game_root)
                self.assertEqual(found, ws_rec)

    def test_merge_prebuilt_skips_stale_dep_blks_when_complete_and_merges_maps(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            map_dir = tmp / "asset_map"
            map_dir.mkdir(parents=True)
            rec = tmp / "recs.jsonl"
            rows = [
                {"k": "cab", "blk": "Blocks/pc_prefab.blk", "cab": "CAB-hero", "off": 0, "meshes": 0, "deps": ["cab-mesh1", "cab-mesh2"]},
                {"k": "cab", "blk": "Blocks/pc_mesh.blk", "cab": "CAB-mesh1", "off": 0, "meshes": 1, "deps": []},
                {"k": "cab", "blk": "Blocks/pc_mesh.blk", "cab": "CAB-mesh2", "off": 0, "meshes": 1, "deps": []},
                {"k": "ab", "blk": "Blocks/pc_prefab.blk", "cab": "CAB-hero", "key": "111", "type": "GameObject", "name": "Monster_TestBoss"},
                {"k": "ab", "blk": "Blocks/pc_mesh.blk", "cab": "CAB-mesh1", "key": "222", "type": "Mesh", "name": "SeparateMesh_Monster_TestBoss_Body"},
                {"k": "ab", "blk": "Blocks/pc_mesh.blk", "cab": "CAB-mesh2", "key": "333", "type": "Mesh", "name": "SeparateMesh_Monster_TestBoss_Head"},
                {"k": "lod", "blk": "Blocks/pc_prefab.blk", "cab": "CAB-hero", "go": "Body", "mesh_path": "Assets/SeparateMesh_Monster_TestBoss_Body.mesh"},
                {"k": "lod", "blk": "Blocks/pc_prefab.blk", "cab": "CAB-hero", "go": "Head", "mesh_path": "Assets/SeparateMesh_Monster_TestBoss_Head.mesh"},
                {"k": "scene", "blk": "Blocks/pc_map.blk", "cab": "BuildPlayer-Stage_TestMap"},
            ]
            rec.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            fake_ents = {
                "monsters": {
                    "Monster_TestBoss": {
                        "prefab_blk": "Blocks/android_old.blk",
                        "prefab_cab": "CAB-hero",
                        "prefab_key": "111",
                        "extra_cabs": ["CAB-mesh1", "CAB-mesh2"],
                        "mesh_blks": ["Blocks/android_mesh.blk"],
                        "dep_blks": ["android_dep.blk"],
                        "bundle_hashes": ["999"],
                    },
                    "Monster_Incomplete": {
                        "prefab_blk": "Blocks/android_inc.blk",
                        "prefab_cab": "CAB-inc",
                        "prefab_key": "444",
                        "extra_cabs": ["CAB-inc-m1"],
                        "mesh_blks": ["Blocks/android_inc_m.blk"],
                        "dep_blks": ["android_inc_dep.blk"],
                        "bundle_hashes": ["888"],
                    },
                }
            }
            fake_maps = {
                "maps": {
                    "Stage_TestMap": {
                        "base_scene": {"blk": "Blocks/android_map.blk", "cab": "BuildPlayer-Stage_TestMap"},
                        "streaming": {"manifest_blk": "Blocks/st.blk", "blks": ["Blocks/st1.blk"], "cabs": ["CAB-s1"], "hashes": ["555"], "resolved_count": 1},
                        "dep_blks": ["android_map_dep.blk"],
                        "bundle_hashes": ["777"],
                    }
                }
            }
            fake_prebuilt = {
                "oz_entities_index.json": fake_ents,
                "oz_maps_index.json": fake_maps,
                "oz_characters_index.json": {"characters": {}},
                "oz_media_index.json": {},
                "fonts_index_auto.json": {"blocks": []},
                "shaders_index_auto.json": {"blocks": []},
            }
            with (
                mock.patch.object(indexer, "PREBUILT_INDEX_ZIP", rec),
                mock.patch.object(indexer, "_read_prebuilt_json", side_effect=lambda fn: fake_prebuilt.get(fn, {})),
                mock.patch.object(indexer, "validate_and_repair_indexes"),
                mock.patch.object(indexer.cfg, "CACHE_DIR", tmp),
            ):
                indexer._build_oz_indexes_from_jsonl(
                    rec, map_dir, tmp, write_cab_map=False, merge_prebuilt=True
                )

            ents = json.loads((map_dir / "oz_entities_index.json").read_text(encoding="utf-8"))
            boss = ents["monsters"]["Monster_TestBoss"]
            self.assertNotIn("android_dep.blk", boss["dep_blks"])
            self.assertNotIn("Blocks/android_mesh.blk", boss["mesh_blks"])
            self.assertIn("999", boss["bundle_hashes"])
            inc = ents["monsters"]["Monster_Incomplete"]
            self.assertIn("android_inc_dep.blk", inc["dep_blks"])

            maps = json.loads((map_dir / "oz_maps_index.json").read_text(encoding="utf-8"))
            st_map = maps["maps"]["Stage_TestMap"]
            self.assertEqual(st_map["base_scene"]["blk"], "Blocks/pc_map.blk")
            self.assertEqual(st_map["streaming"]["blks"], ["Blocks/st1.blk"])
            self.assertIn("777", st_map["bundle_hashes"])
            self.assertIn("android_map_dep.blk", st_map["dep_blks"])

    def test_export_oz_entry_forwards_pulled_blks_and_sibling_weapon_refs(self):
        from openzenless import exporters

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pulled_blk = tmp / "pc_resolved.blk"
            pulled_blk.write_bytes(b"blk")
            captured: dict = {}

            def fake_ensure(_root, req_blks, path_hashes=(), bundle_hashes=(), **_kw):
                captured["req_blks"] = list(req_blks)
                captured["path_hashes"] = list(path_hashes)
                captured["bundle_hashes"] = list(bundle_hashes)
                return [pulled_blk]

            def fake_rust(*_args, extra_blks=(), **_kw):
                captured["extra_blks"] = list(extra_blks)
                return 0

            entries = {
                "Avatar_Female_Size02_Anbi": {
                    "prefab_blk": "Blocks/old_anbi.blk",
                    "prefab_key": "101",
                    "bundle_hashes": ["201"],
                },
                "Avatar_Female_Size02_Anbi_Weapon": {
                    "prefab_blk": "Blocks/old_wpn.blk",
                    "prefab_key": "102",
                    "bundle_hashes": ["202"],
                },
            }
            with (
                mock.patch.object(exporters, "ensure_required_blks", side_effect=fake_ensure),
                mock.patch.object(exporters, "load_oz_character_index", return_value=entries),
                mock.patch.object(exporters.rust_bridge, "is_rust_accelerator_available", return_value=True),
                mock.patch.object(exporters, "_export_oz_entry_rust", side_effect=fake_rust),
            ):
                rc = exporters._export_oz_entry(
                    "Avatar_Female_Size02_Anbi",
                    entries["Avatar_Female_Size02_Anbi"],
                    entries,
                    out_dir=tmp / "out",
                    game_root=tmp,
                )
            self.assertEqual(rc, 0)
            self.assertIn("old_wpn.blk", captured["req_blks"])
            self.assertIn("102", captured["path_hashes"])
            self.assertIn("202", captured["bundle_hashes"])
            self.assertEqual(captured["extra_blks"], [pulled_blk])


if __name__ == "__main__":
    unittest.main()
