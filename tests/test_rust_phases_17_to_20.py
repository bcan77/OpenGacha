"""Parity & fallback tests for Rust Phases 17–20 (materials, fs_scan, zip, validate, catalog, app_utils)."""
from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from openzenless import adb_import, catalog, config as cfg, containers, error_reporting, indexer, rust_bridge, storage, task_queue, updater


def _write_csharp_str(buf: bytearray, s: str) -> None:
    b = s.encode("utf-8")
    n = len(b)
    while n >= 0x80:
        buf.append((n & 0x7F) | 0x80)
        n >>= 7
    buf.append(n)
    buf += b


def _make_cab_map(base_win: str, entries: list[tuple[str, str, int, list[str]]]) -> bytes:
    buf = bytearray()
    _write_csharp_str(buf, base_win)
    buf += struct.pack("<i", len(entries))
    for cab, blk_rel, off, deps in entries:
        _write_csharp_str(buf, cab)
        _write_csharp_str(buf, blk_rel)
        buf += struct.pack("<qi", off, len(deps))
        for d in deps:
            _write_csharp_str(buf, d)
    return bytes(buf)


class TestRustPhases17To20(unittest.TestCase):
    def _has_rust(self) -> bool:
        return rust_bridge.is_rust_accelerator_available() or rust_bridge.is_rust_ffi_available()

    def test_phase17_materials_fs_scan_and_apk_extract(self):
        if not self._has_rust():
            self.skipTest("Rust engine not built")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mat_dir = root / "Material"
            mat_dir.mkdir(parents=True)
            (mat_dir / "Mat_A.json").write_text(json.dumps({
                "m_Shader": {"Name": "Character/NapAvatar"},
                "m_SavedProperties": {
                    "m_Floats": {"_AlphaClip": 1.0, "_Cutoff": 0.4, "_Cull": 0.0, "_Emission": 0.0},
                    "m_Colors": {"_BaseColor": {"r": 0.5, "g": 0.6, "b": 0.7, "a": 1.0}},
                    "m_TexEnvs": {"_BaseMap": {"m_Texture": {"m_PathID": 9001, "m_Name": "Char_Body_D.png"}}},
                },
            }), encoding="utf-8")
            (mat_dir / "Mat_W.json").write_text(json.dumps({
                "m_Shader": {"Name": "Scene/Water"},
                "m_SavedProperties": {
                    "m_Floats": {},
                    "m_Colors": {"_ShallowColor": {"r": 0.2, "g": 0.4, "b": 0.6}},
                    "m_TexEnvs": {"_MainTex": {"m_Texture": {"m_PathID": 9001}}},
                },
            }), encoding="utf-8")
            pid_p = root / "tex_pathid_auto.json"
            pid_p.write_text(json.dumps({"9001": ["Char_Body_D", "Blocks/100.blk"]}), encoding="utf-8")

            rs_mats = rust_bridge.load_game_materials_fast(root)
            with mock.patch.object(rust_bridge, "load_game_materials_fast", return_value=None):
                py_mats = indexer.load_game_materials(root)
            self.assertEqual(rs_mats, py_mats)

            rs_rmt = rust_bridge.resolve_material_textures_fast(root, pid_p)
            with mock.patch.object(rust_bridge, "resolve_material_textures_fast", return_value=None), mock.patch.object(cfg, "CACHE_DIR", root):
                (root / "asset_map").mkdir()
                (root / "asset_map" / "tex_pathid_auto.json").write_text(pid_p.read_text("utf-8"), encoding="utf-8")
                py_rmt = indexer.resolve_material_textures(root)
            self.assertEqual(rs_rmt, py_rmt)

            # Block priority ordering
            game = root / "game"
            bdir = game / "Blocks"
            (bdir / "Data").mkdir(parents=True)
            (bdir / "200.blk").write_bytes(b"aaaa")
            (bdir / "Data" / "100.blk").write_bytes(b"bbbbbb")
            (game / "res_version_persist").write_text(
                json.dumps({"files": [{"remoteName": "Blocks/Data/100.blk"}, {"remoteName": "Blocks/200.blk"}]}),
                encoding="utf-8",
            )
            rs_ord = rust_bridge.collect_ordered_blks_fast(game, game, [bdir])
            with mock.patch.object(rust_bridge, "collect_ordered_blks_fast", return_value=None):
                py_ord = cfg.collect_ordered_blks_with_prio(game, use_cache=False)
            self.assertEqual([p.name for p in rs_ord[1]], [p.name for p in py_ord[1]])
            self.assertEqual(rs_ord[2]["100.blk"][0], py_ord[2]["100.blk"][0])

            # dir_stats_fast & storage
            self.assertEqual(storage.dir_size_bytes(bdir), 10)
            self.assertEqual(adb_import._measure_local_dir(bdir), (2, 10))

            # APK extract (Store + Deflate + traversal rejection)
            apk = root / "pack.apk"
            with zipfile.ZipFile(apk, "w") as zf:
                zf.writestr("assets/Blocks/a.blk", b"STORED_DATA", compress_type=zipfile.ZIP_STORED)
                zf.writestr("assets/Blocks/b.blk", b"DEFLATED_" * 50, compress_type=zipfile.ZIP_DEFLATED)
                zf.writestr("assets/Blocks/../evil.blk", b"NOPE")
            out_rs = root / "ext_rs"
            cnt = adb_import._extract_unity_asset_pack_blocks(apk, out_rs)
            self.assertEqual(cnt, 2)
            self.assertEqual((out_rs / "assets/Blocks/a.blk").read_bytes(), b"STORED_DATA")
            self.assertEqual((out_rs / "assets/Blocks/b.blk").read_bytes(), b"DEFLATED_" * 50)
            self.assertFalse((out_rs / "evil.blk").exists())

    def test_phase18_validate_bundle_supplementary_and_textmap(self):
        if not rust_bridge.is_rust_accelerator_available():
            self.skipTest("opengacha-rs CLI not built")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            py_dir = root / "py_map"
            rs_dir = root / "rs_map"
            for d in (py_dir, rs_dir):
                d.mkdir()
                (d / "oz_characters_index.json").write_text(json.dumps({
                    "version": 4,
                    "characters": {
                        "Avatar_Female_Size02_SeedCockpit": {
                            "prefab_blk": "1.blk", "prefab_cab": "CAB-1", "prefab_key": "k1",
                            "prefab_name": "SeedCockpit_MainCity", "extra_cabs": ["CAB-2"],
                            "mesh_blks": ["1.blk"], "embedded_meshes": 0, "anim_blks": [], "anim_keys": [],
                        },
                        "Avatar_Female_Size02_Seed_Cockpit": {
                            "prefab_blk": "2.blk", "prefab_cab": "CAB-3", "prefab_key": "k3",
                            "prefab_name": "SeedCockpit_Model", "extra_cabs": ["CAB-4"],
                            "mesh_blks": ["2.blk"], "embedded_meshes": 1, "anim_blks": ["9.blk"], "anim_keys": ["ak1"],
                        },
                        "Avatar_Male_Size02_EmptyStub": {
                            "prefab_blk": "3.blk", "prefab_cab": "", "prefab_key": "",
                            "prefab_name": "Stub", "extra_cabs": [], "mesh_blks": [], "embedded_meshes": 0,
                            "anim_blks": [], "anim_keys": [],
                        },
                    },
                }), encoding="utf-8")
                (d / "oz_entities_index.json").write_text(json.dumps({
                    "version": 4,
                    "monsters": {
                        "Monster_DeadEndButcher": {"prefab_blk": "4.blk", "mesh_blks": [], "extra_cabs": [], "anim_blks": ["5.blk"], "anim_keys": ["b1"]},
                        "Monster_NotoriousDeadEndButcher": {"prefab_blk": "4.blk", "mesh_blks": ["4.blk"], "extra_cabs": ["CAB-9"], "anim_blks": [], "anim_keys": []},
                    },
                    "npcs": {},
                    "weapons": {
                        "Weapon_A_1011": {"prefab_blk": "6.blk", "mesh_blks": ["6.blk"], "extra_cabs": [], "anim_blks": [], "anim_keys": []},
                        "Weapon_A_1011_Transform_Idle": {"prefab_blk": "7.blk", "mesh_blks": [], "extra_cabs": [], "anim_blks": [], "anim_keys": ["wi1"], "prefab_key": "wi_pk"},
                    },
                    "props": {
                        "Prop_Test_collider": {"prefab_blk": "8.blk", "mesh_blks": [], "extra_cabs": [], "anim_blks": [], "anim_keys": []},
                    },
                }), encoding="utf-8")
                (d / "oz_maps_index.json").write_text(json.dumps({
                    "version": 5,
                    "maps": {
                        "MainCity": {"base_scene": {"blk": "10.blk", "cab": "CAB-m1"}},
                        "MainCity_Streaming": {"base_scene": {"blk": "11.blk", "cab": "CAB-m2"}},
                    },
                }), encoding="utf-8")
                (d / "oz_blk_bundle_hashes.json").write_text(json.dumps({"version": 1, "blks": {"2.blk": ["111", "222"]}}), encoding="utf-8")

            cab_bytes = _make_cab_map("C:\\Old", [
                ("CAB-3", "Blocks\\2.blk", 0, ["CAB-4"]),
                ("CAB-4", "Blocks\\20.blk", 16, []),
            ])
            cab_rs = root / "rs.bin"
            cab_py = root / "py.bin"
            cab_rs.write_bytes(cab_bytes)
            cab_py.write_bytes(cab_bytes)

            rs_rep = rust_bridge.validate_zzz_index_fast(rs_dir, cab_bin=cab_rs, target_base_win="D:\\New", fix=True, allow_scan=False)
            self.assertIsNotNone(rs_rep)
            with mock.patch.object(rust_bridge, "validate_zzz_index_fast", return_value=None), \
                 mock.patch.object(cfg, "CLI_DIR", root / "cli"):
                (root / "cli" / "Maps").mkdir(parents=True)
                (root / "cli" / "Maps" / "ZZZ.bin").write_bytes(cab_bytes)
                py_rep = indexer.validate_and_repair_indexes(map_dir=py_dir, game_root=None, fix=True, allow_cli_scan=False)

            self.assertEqual(rs_rep["checked"], py_rep["checked"])
            self.assertEqual(rs_rep["remaining_issues"], py_rep["remaining_issues"])
            for fn in ("oz_characters_index.json", "oz_entities_index.json", "oz_maps_index.json", "character_index_auto.json", "stage_index_auto.json"):
                self.assertEqual(
                    json.loads((rs_dir / fn).read_text("utf-8")),
                    json.loads((py_dir / fn).read_text("utf-8")),
                    msg=f"Mismatch in {fn}",
                )

            # bundle_prebuilt_index_snapshot
            out_zip = root / "prebuilt.zip"
            got_z = rust_bridge.bundle_prebuilt_index_fast(rs_dir, out_zip, cab_bin=cab_rs)
            self.assertEqual(got_z, out_zip)
            with zipfile.ZipFile(out_zip) as zf:
                names = set(zf.namelist())
                self.assertIn("oz_characters_index.json", names)
                self.assertIn("oz_maps_index.json", names)

            # search_textmap & export_textmap_subset exact parity
            rows = [(f"CS_{i:04d}", f"Dialogue line Anby {i}") for i in range(600)]
            kv = dict(rows)
            rs_hits = rust_bridge.search_textmap_fast(kv, "anby 059", mode="subtitles", limit=50)
            with mock.patch.object(rust_bridge, "search_textmap_fast", return_value=None):
                py_hits = indexer.search_textmap(kv, "anby 059", mode="subtitles", limit=50)
            self.assertEqual(rs_hits, py_hits)
            for ext in ("json", "txt", "srt"):
                p_rs = root / f"sub_rs.{ext}"
                p_py = root / f"sub_py.{ext}"
                rust_bridge.export_textmap_subset_fast(rows[:10], p_rs, fmt=ext)
                with mock.patch.object(rust_bridge, "export_textmap_subset_fast", return_value=None):
                    indexer.export_textmap_subset(rows[:10], p_py, fmt=ext)
                self.assertEqual(p_rs.read_text("utf-8"), p_py.read_text("utf-8"), msg=f"Mismatch for {ext}")

    def test_phase19_catalog_full_parity(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("libopengacha_ffi not built")
        chars = {
            "Avatar_Female_Size02_Anbi": {"mesh_blks": ["a.blk"], "anim_keys": [f"k{i}" for i in range(100)]},
            "Avatar_Female_Size02_AnbiSwim": {"mesh_blks": ["b.blk"], "anim_keys": []},
            "Avatar_Female_Size02_SilverAnby": {"mesh_blks": ["c.blk"], "anim_keys": [f"s{i}" for i in range(95)]},
            "Avatar_Female_Size02_Lucy": {"mesh_blks": ["d.blk"], "anim_keys": [f"l{i}" for i in range(92)]},
            "Avatar_Female_Size02_Lucy_Wood_Princess": {"mesh_blks": ["e.blk"], "anim_keys": []},
            "Avatar_Female_Size02_Sunbringer": {"mesh_blks": ["f.blk"], "anim_keys": [f"sb{i}" for i in range(95)]},
            "Avatar_Female_Size02_Lindverne": {"mesh_blks": ["g.blk"], "anim_keys": [f"lv{i}" for i in range(95)]},
            "Avatar_Female_Size02_LindverneMoonlit": {"mesh_blks": ["h.blk"], "anim_keys": []},
            "Avatar_Female_Size02_AriaIdol": {"mesh_blks": ["i.blk"], "anim_keys": [f"ai{i}" for i in range(95)]},
            "Avatar_Female_Size02_AriaRobot": {"mesh_blks": ["j.blk"], "anim_keys": [f"ar{i}" for i in range(95)]},
            "Avatar_Female_Size02_AriaRobotNote": {"mesh_blks": ["k.blk"], "anim_keys": []},
            "Bangboo_Butler001": {"mesh_blks": ["bb.blk"], "extra_cabs": ["c1"], "anim_keys": ["bk1"]},
            "Avatar_Bangboo_Butler": {"mesh_blks": ["bb.blk"], "extra_cabs": [], "anim_keys": []},
        }
        monsters = {
            "Monster_Pompey": {"mesh_blks": ["m1.blk"], "anim_count": 10},
            "Monster_TestPro": {"mesh_blks": ["m2.blk"], "anim_count": 5},
            "Monster_Slime": {"mesh_blks": ["m3.blk"], "anim_count": 2},
        }
        npcs = {
            "NPC_1001": {"mesh_blks": ["n1.blk"]},
            "NPC_Eous": {"mesh_blks": ["n2.blk"]},
            "NPC_ArcadeBoard": {"mesh_blks": ["n3.blk"]},
            "NPC_ThugLeader": {"mesh_blks": ["n4.blk"]},
            "NPC_BelobogAlice": {"mesh_blks": ["n5.blk"]},
        }
        weapons = {"Weapon_S_1091": {"mesh_blks": ["w1.blk"], "subtype": "wengine"}}
        props = {
            "MainCity_Prop_Bench": {"mesh_blks": ["p1.blk"]},
            "Device_Lever": {"mesh_blks": ["p2.blk"], "subtype": "device"},
        }
        maps = {
            "MainCity": {"base_scene": {"blk": "mc.blk"}},
            "MainCity_2": {"base_scene": {"blk": "mc2.blk"}},
            "MainCity_Streaming": {"base_scene": {"blk": "mcs.blk"}},
            "Stage_Hollow_01": {"streaming": {"sector_count": 10, "resolved_count": 8}},
            "Login_Test": {"base_scene": {"blk": "lg.blk"}},
        }

        def _fix_sort(info: dict) -> dict:
            if isinstance(info.get("sort"), list):
                info["sort"] = tuple(info["sort"])
            return info

        def _fix_tree_sort(node: dict) -> dict:
            _fix_sort(node)
            for ch in node.get("tree_children") or ():
                if isinstance(ch, dict):
                    _fix_tree_sort(ch)
            return node

        rs_chars = rust_bridge.catalog_op_fast("apply_variant_animations", json.loads(json.dumps(chars)))
        py_chars = catalog.apply_variant_animations(json.loads(json.dumps(chars)))
        self.assertEqual(rs_chars, py_chars)

        rs_cls_raw = rust_bridge.catalog_op_fast("classify_characters", rs_chars)
        self.assertIsInstance(rs_cls_raw, dict)
        rs_cls = {k: _fix_sort(v) for k, v in rs_cls_raw.items() if isinstance(v, dict)}
        rs_tree = rust_bridge.catalog_op_fast("build_character_tree", {"index": rs_chars, "include_bangboo": False})
        self.assertIsInstance(rs_tree, list)
        for g in rs_tree:
            if isinstance(g.get("primary_info"), dict):
                _fix_sort(g["primary_info"])
            for c in g.get("children") or ():
                if isinstance(c, dict):
                    _fix_sort(c)
            for tc in g.get("tree_children") or ():
                if isinstance(tc, dict):
                    _fix_tree_sort(tc)
        rs_bb = {str(k): v for k, v in rust_bridge.catalog_op_fast("classify_bangboo", rs_chars)}
        rs_mon = {str(k): v for k, v in rust_bridge.catalog_op_fast("classify_monsters", monsters)}
        rs_npc = {str(k): v for k, v in rust_bridge.catalog_op_fast("classify_npcs", npcs)}
        tm_p = cfg.CACHE_DIR / "asset_map" / "oz_textmap_names.json"
        rs_wp = {
            str(k): v
            for k, v in rust_bridge.catalog_op_fast(
                "classify_weapons_props",
                {"weapons": weapons, "props": props},
                textmap_names_path=tm_p if tm_p.is_file() else None,
            )
        }
        rs_maps = rust_bridge.catalog_op_fast("classify_maps", maps)

        py_cls = catalog.classify_characters(py_chars)
        py_tree = catalog.build_character_tree(py_chars)
        py_bb = catalog.classify_bangboo(py_chars)
        py_mon = catalog.classify_monsters(monsters)
        py_npc = catalog.classify_npcs(npcs)
        py_wp = catalog.classify_weapons_props(weapons, props)
        py_maps = catalog.classify_maps(maps)

        self.assertEqual(rs_cls, py_cls)
        self.assertEqual(rs_tree, py_tree)
        self.assertEqual(list(rs_bb.items()), list(py_bb.items()))
        self.assertEqual(list(rs_mon.items()), list(py_mon.items()))
        self.assertEqual(list(rs_npc.items()), list(py_npc.items()))
        self.assertEqual(list(rs_wp.items()), list(py_wp.items()))
        self.assertEqual(rs_maps, py_maps)

    def test_parse_akpk_ffi_parity(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("libopengacha_ffi not built")
        with tempfile.TemporaryDirectory() as td:
            pck_p = Path(td) / "mini.pck"
            lang_map = struct.pack("<I", 0)
            bnk_tbl = struct.pack("<I", 0)
            wem_entry = struct.pack("<IIIII", 12345, 16, 64, 10, 0)
            wem_tbl = struct.pack("<I", 1) + wem_entry
            ext_entry = struct.pack("<QIIII", 0x0102030405060708, 16, 32, 20, 1)
            ext_tbl = struct.pack("<I", 1) + ext_entry
            hdr_sz = 20 + len(lang_map) + len(bnk_tbl) + len(wem_tbl) + len(ext_tbl)
            hdr = b"AKPK" + struct.pack("<IIIIII", hdr_sz, 1, len(lang_map), len(bnk_tbl), len(wem_tbl), len(ext_tbl))
            pck_p.write_bytes(hdr + lang_map + bnk_tbl + wem_tbl + ext_tbl + b"\x00" * 512)
            with mock.patch.object(rust_bridge, "find_rust_bin", return_value=None):
                rs_doc = rust_bridge.parse_akpk_fast(pck_p)
                via_containers = containers.parse_akpk(pck_p)
            with mock.patch.object(rust_bridge, "find_rust_ffi_lib", return_value=None):
                py_doc = containers.parse_akpk(pck_p)
            self.assertEqual(rs_doc, py_doc)
            self.assertEqual(via_containers, py_doc)

    def test_phase20_app_utils_parity(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("libopengacha_ffi not built")
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "blob.bin"
            payload = b"OpenGacha Rust Phase 20 " * 500
            fp.write_bytes(payload)
            self.assertEqual(updater.sha256_file(fp), hashlib.sha256(payload).hexdigest())
        sample = ("Traceback line " + str(Path.home()) + "/foo/bar\n") * 20
        rs_s = error_reporting.sanitize_text(sample)
        with mock.patch.object(rust_bridge, "find_rust_ffi_lib", return_value=None):
            py_s = error_reporting.sanitize_text(sample)
        self.assertEqual(rs_s, py_s)
        self.assertTrue(updater.is_newer_version("v2.5.0", "2.4.1"))
        self.assertEqual(task_queue._parse_progress_hint("[3/4] done"), 75)
        self.assertEqual(task_queue.extract_meaningful_error(["ERROR: bad blk"], 1, "Exited with code 1"), "ERROR: bad blk (exit 1)")


if __name__ == "__main__":
    unittest.main()
