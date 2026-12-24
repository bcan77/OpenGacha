"""Parity tests for Rust Port Phases 6, 7, 8, 9, and 10 against pure-Python references."""
from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

from openhkrpg import indexer as hsr_idx
from openzenless import cdn_downloader, diff, rust_bridge, vfx

try:
    from openzenless import viewer3d
except ImportError:
    viewer3d = None  # type: ignore[assignment]


def _synthetic_res_dat(blocks: list[int], assets: list[tuple[int, int]], bundles: list[tuple[int, int, int, int]]) -> bytes:
    buf = bytearray()
    buf += struct.pack("<i", 3) + b"Res\x00"
    buf += struct.pack("<i", len(assets))
    for bi, ph in assets:
        buf += struct.pack("<IQ", bi, ph)
    buf += struct.pack("<i", len(bundles))
    for bi, bhname, cs, ce in bundles:
        rec = bytearray(36)
        struct.pack_into("<IQQIII", rec, 0, bi, bhname, 0xABCD, 0, cs, ce)
        buf += rec
    buf += struct.pack("<i", len(blocks))
    for bh in blocks:
        buf += struct.pack("<QB", bh, 0)
    while len(buf) % 4 != 0:
        buf += b"\x00"
    buf += struct.pack("<i", 0)
    return bytes(buf)


def _pb_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if not v:
            out.append(b)
            return bytes(out)
        out.append(b | 0x80)


def _pb_bytes(field: int, data: bytes) -> bytes:
    return _pb_varint((field << 3) | 2) + _pb_varint(len(data)) + data


def _pb_uint(field: int, val: int) -> bytes:
    return _pb_varint(field << 3) + _pb_varint(val)


@unittest.skipUnless(rust_bridge.find_rust_bin() is not None, "opengacha-rs binary not built")
class RustPhases6To9ParityTests(unittest.TestCase):
    def test_phase6_hsr_asset_map_v2_from_jsonl_matches_python(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            jsonl = base / "hsr_index.jsonl"
            out_rs = base / "rs_map.json"
            out_py = base / "py_map.json"
            lines = [
                json.dumps({"k": "cab", "blk": "1.block", "cab": "CAB-1"}),
                json.dumps({"k": "ab", "blk": "1.block", "cab": "CAB-1", "key": "Assets/AsbRes/Characters/Avatar/Acheron/Avatar_00/body.mesh", "type": "Mesh", "name": "Body"}),
                json.dumps({"k": "ab", "blk": "2.block", "cab": "CAB-2", "key": "Assets/AsbRes/Characters/Avatar/Kafka/Avatar_00/idle.anim", "type": "AnimationClip", "name": "Idle"}),
                json.dumps({"k": "ab", "blk": "3.block", "cab": "CAB-3", "key": "Assets/AsbRes/CharacterPrefabs/Player/Player_Lady_Acheron_00.prefab", "type": "GameObject", "name": "Player_Lady_Acheron_00"}),
                json.dumps({"k": "ab", "blk": "4.block", "cab": "CAB-4", "key": "Assets/AsbRes/Characters/EmotionClip/Avatar/acheron_00/emo.anim", "type": "AnimationClip", "name": "Emo_Blink"}),
                json.dumps({"k": "ab", "blk": "5.block", "cab": "CAB-5", "key": "Assets/AsbRes/Characters/Avatar/00_Common/Animation/Lady/walk.anim", "type": "AnimationClip", "name": "Avatar_Lady_Adv_Ani_Walk"}),
                json.dumps({"k": "ab", "blk": "6.block", "cab": "CAB-6", "key": "Assets/AsbRes/Stages/OriginalResPos/Chapter03/Chap03_P01_Golden.prefab", "type": "Mesh", "name": "Golden"}),
                json.dumps({"k": "ab", "blk": "7.block", "cab": "CAB-7", "key": "Assets/AsbRes/Stages/OriginalResPos/Chapter03/Chap03_P02_Nav.asset", "type": "TextAsset", "name": "Nav"}),
                json.dumps({"k": "ab", "blk": "8.block", "cab": "CAB-8", "key": "Assets/AsbRes/Stages/ActivityProp/ActivityProp_Chess/p.prefab", "type": "Mesh", "name": "Chess"}),
            ]
            jsonl.write_text("\n".join(lines) + "\n", encoding="utf-8")

            rs_doc = hsr_idx._aggregate_jsonl_to_map(jsonl, base, base, out_rs, blocks_indexed=8)
            with mock.patch.object(rust_bridge, "find_rust_bin", return_value=None):
                py_doc = hsr_idx._aggregate_jsonl_to_map(jsonl, base, base, out_py, blocks_indexed=8)

            self.assertEqual(rs_doc["schema_version"], 3)
            self.assertEqual(rs_doc["category_counts"], py_doc["category_counts"])
            self.assertEqual(rs_doc["portrait_icon_blocks"], py_doc["portrait_icon_blocks"])
            self.assertEqual(rs_doc["total_cabs"], py_doc["total_cabs"])
            self.assertEqual(rs_doc["total_assets"], py_doc["total_assets"])
            self.assertEqual(rs_doc["player_body_types"], {"acheron_00": "lady"})
            self.assertEqual(rs_doc["emotion_blocks"], {"acheron_00": ["4.block"]})
            self.assertEqual(rs_doc["common_anim_blocks"], {"lady": ["5.block"]})
            rs_keys = [(e["category"], e["key"], e["display"], e.get("curated")) for e in rs_doc["entries"]]
            py_keys = [(e["category"], e["key"], e["display"], e.get("curated")) for e in py_doc["entries"]]
            self.assertEqual(rs_keys, py_keys)

    @unittest.skipIf(np is None or viewer3d is None, "numpy/viewer3d optional deps not installed")
    def test_phase7_parse_unity_anim_fast_matches_python(self):
        with tempfile.TemporaryDirectory() as td:
            anim_p = Path(td) / "clip.anim"
            anim_p.write_text(
                "%YAML 1.1\n"
                "AnimationClip:\n"
                "  m_Name: Test_Clip\n"
                "  m_RotationCurves:\n"
                "  - curve:\n"
                "      m_Curve:\n"
                "      - time: 0\n"
                "        value: {x: 0, y: 0, z: 0, w: 1}\n"
                "      - time: 0.75\n"
                "        value: {x: 0.1, y: 0.2, z: 0.3, w: 0.92736185}\n"
                "    path: Root/Spine\n"
                "  m_EulerCurves:\n"
                "  - curve:\n"
                "      m_Curve:\n"
                "      - time: 0\n"
                "        value: {x: 15, y: 45, z: -20}\n"
                "    path: Root/Head\n"
                "  m_PositionCurves:\n"
                "  - curve:\n"
                "      m_Curve:\n"
                "      - time: 0\n"
                "        value: {x: 1.2, y: -0.5, z: 3.4}\n"
                "    path: Root/Spine\n"
                "  m_ScaleCurves:\n"
                "  - curve:\n"
                "      m_Curve:\n"
                "      - time: 0\n"
                "        value: {x: 1, y: 1.1, z: 0.9}\n"
                "    path: Root/Spine\n"
                "  m_FloatCurves:\n"
                "  - curve:\n"
                "      m_Curve:\n"
                "      - time: 0\n"
                "        value: 0\n"
                "      - time: 0.5\n"
                "        value: 80\n"
                "    attribute: blendShape.Blink_L\n"
                "    path: Face\n"
                "  m_StopTime: 1.5\n",
                encoding="utf-8",
            )
            rs_res = rust_bridge.parse_unity_anim_fast(anim_p, min_bytes=0)
            self.assertIsNotNone(rs_res)
            r_name, r_dur, r_rot, r_pos, r_scale, r_bs = rs_res

            with mock.patch.object(rust_bridge, "parse_unity_anim_fast", return_value=None):
                viewer3d._ANIM_CLIP_CACHE.clear()
                py_clip = viewer3d.load_unity_anim(anim_p)

            self.assertEqual(r_name, py_clip.name)
            self.assertAlmostEqual(r_dur, py_clip.duration, places=5)
            for rd, pd in ((r_rot, py_clip.rot_curves), (r_pos, py_clip.pos_curves), (r_scale, py_clip.scale_curves), (r_bs, py_clip.blendshape_curves)):
                self.assertEqual(set(rd.keys()), set(pd.keys()))
                for k in pd:
                    np.testing.assert_allclose(rd[k][0], pd[k][0], atol=1e-5)
                    np.testing.assert_allclose(rd[k][1], pd[k][1], atol=1e-5)

    def test_phase8_res_dat_diff_sophon_json_and_md5_verify(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            old_p = base / "old.dat"
            new_p = base / "new.dat"
            old_p.write_bytes(_synthetic_res_dat([111, 222], [(0, 101)], [(0, 1000, 0, 0)]))
            new_p.write_bytes(_synthetic_res_dat([111, 333], [(0, 101), (1, 202)], [(0, 1000, 0, 0), (1, 2000, 0, 0)]))
            rs_diff = rust_bridge.diff_res_dat_files_fast(old_p, new_p)
            py_diff = diff.diff_res_dat_bytes(old_p.read_bytes(), new_p.read_bytes())
            self.assertEqual(rs_diff, py_diff)

            chunk = _pb_bytes(1, b"c0") + _pb_bytes(2, b"abcd") + _pb_uint(3, 0) + _pb_uint(4, 10) + _pb_uint(5, 20)
            asset = _pb_bytes(1, b"Blocks/1.blk") + _pb_bytes(2, chunk) + _pb_uint(3, 0) + _pb_uint(4, 20) + _pb_bytes(5, b"1234")
            pb_p = base / "manifest.pb"
            pb_p.write_bytes(_pb_bytes(1, asset))
            rs_assets = rust_bridge.decode_sophon_manifest_fast(pb_p)
            py_assets = cdn_downloader._decode_sophon_manifest(pb_p.read_bytes())
            self.assertEqual(len(rs_assets), len(py_assets))
            self.assertEqual(rs_assets[0]["name"], py_assets[0].name)
            self.assertEqual(rs_assets[0]["chunks"][0]["decompressed_size"], py_assets[0].chunks[0].decompressed_size)

            good = base / "a.bin"
            bad = base / "b.bin"
            good.write_bytes(b"hello world")
            bad.write_bytes(b"wrong data")
            good_md5 = hashlib.md5(b"hello world").hexdigest()
            verified = rust_bridge.verify_files_md5_fast(base, [("a.bin", 11, good_md5), ("b.bin", 10, good_md5)])
            self.assertEqual(verified, {"a.bin"})

    def test_phase9_scan_vfx_index_fast_matches_python(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            amap = base / "asset_map"
            amap.mkdir()
            jsonl = amap / "oz_index_records.jsonl"
            jsonl.write_text(
                "\n".join([
                    json.dumps({"k": "ab", "type": "GameObject", "name": "Eff_Fire", "blk": "1.blk", "cab": "CAB-1", "key": ""}),
                    json.dumps({"k": "ab", "type": "GameObject", "name": "Eff_Fire", "blk": "2.blk", "cab": "CAB-2", "key": "assets/eff_fire.prefab"}),
                    json.dumps({"k": "ab", "type": "GameObject", "name": "Eff_Ice", "blk": "3.blk", "cab": "CAB-3", "key": "assets/eff_ice.prefab"}),
                    json.dumps({"k": "ab", "type": "MonoBehaviour", "name": "AnimatorEventPattern_Anby_Effect", "blk": "4.blk", "cab": "CAB-4", "key": "k1"}),
                ]) + "\n",
                encoding="utf-8",
            )
            rs_eff, rs_ev = rust_bridge.scan_vfx_index_fast(jsonl, min_bytes=0)
            old_cache = vfx.cfg.CACHE_DIR
            vfx.cfg.CACHE_DIR = base
            vfx._EFF_PREFAB_CACHE = None
            vfx._EVPAT_CACHE = None
            try:
                with mock.patch.object(rust_bridge, "scan_vfx_index_fast", return_value=None):
                    py_eff, py_ev = vfx._scan_eff_and_evpat_index()
            finally:
                vfx.cfg.CACHE_DIR = old_cache
                vfx._EFF_PREFAB_CACHE = None
                vfx._EVPAT_CACHE = None
            self.assertEqual(rs_eff, py_eff)
            self.assertEqual(rs_ev, py_ev)

    @unittest.skipIf(np is None or viewer3d is None, "numpy/viewer3d optional deps not installed")
    def test_phase10_decode_glb_scene_fast_matches_python(self):
        import io
        from PIL import Image

        img = Image.new("RGBA", (2, 2), (255, 64, 32, 200))
        png_buf = io.BytesIO()
        img.save(png_buf, format="PNG")
        png_bytes = png_buf.getvalue()

        blob = bytearray()
        pos_off = len(blob)
        blob += struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
        nrm_off = len(blob)
        blob += struct.pack("<9f", 0, 0, 1, 0, 0, 1, 0, 0, 1)
        uv_off = len(blob)
        blob += struct.pack("<6f", 0, 0, 1, 0, 0, 1)
        idx_off = len(blob)
        blob += struct.pack("<3H", 0, 1, 2)
        while len(blob) % 4:
            blob += b"\x00"
        png_off = len(blob)
        blob += png_bytes
        while len(blob) % 4:
            blob += b"\x00"

        gltf_doc = {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "TriNode", "mesh": 0, "translation": [2.0, -1.0, 0.5]}],
            "meshes": [{
                "name": "TriMesh",
                "primitives": [{
                    "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                    "indices": 3,
                    "material": 0,
                }],
            }],
            "materials": [{
                "name": "TestMat",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
                    "baseColorTexture": {"index": 0},
                },
            }],
            "textures": [{"source": 0}],
            "images": [{"bufferView": 4, "mimeType": "image/png"}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": pos_off, "byteLength": 36},
                {"buffer": 0, "byteOffset": nrm_off, "byteLength": 36},
                {"buffer": 0, "byteOffset": uv_off, "byteLength": 24},
                {"buffer": 0, "byteOffset": idx_off, "byteLength": 6},
                {"buffer": 0, "byteOffset": png_off, "byteLength": len(png_bytes)},
            ],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 2, "componentType": 5126, "count": 3, "type": "VEC2"},
                {"bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR"},
            ],
            "buffers": [{"byteLength": len(blob)}],
        }
        jbytes = json.dumps(gltf_doc).encode("utf-8")
        while len(jbytes) % 4:
            jbytes += b" "
        total = 12 + 8 + len(jbytes) + 8 + len(blob)
        glb = (
            struct.pack("<III", 0x46546C67, 2, total)
            + struct.pack("<II", len(jbytes), 0x4E4F534A)
            + jbytes
            + struct.pack("<II", len(blob), 0x004E4942)
            + bytes(blob)
        )
        with tempfile.TemporaryDirectory() as td:
            glb_p = Path(td) / "tri.glb"
            glb_p.write_bytes(glb)
            fast = rust_bridge.decode_glb_scene_fast(glb_p, min_bytes=0)
            self.assertIsNotNone(fast)
            rs_sc = viewer3d._postprocess_decoded_glb_scene(glb_p, fast)
            with mock.patch.object(rust_bridge, "decode_glb_scene_fast", return_value=None):
                py_sc = viewer3d.load_glb_scene(glb_p)

            self.assertEqual(len(rs_sc.submeshes), len(py_sc.submeshes))
            self.assertEqual(rs_sc.vertex_count, py_sc.vertex_count)
            self.assertEqual(rs_sc.triangle_count, py_sc.triangle_count)
            self.assertEqual(len(rs_sc.bones or ()), len(py_sc.bones or ()))
            np.testing.assert_allclose(rs_sc.center, py_sc.center, atol=1e-4)
            np.testing.assert_allclose(rs_sc.submeshes[0].positions, py_sc.submeshes[0].positions, atol=1e-4)
            np.testing.assert_allclose(rs_sc.submeshes[0].normals, py_sc.submeshes[0].normals, atol=1e-4)
            self.assertEqual(rs_sc.submeshes[0].tex_rgba, py_sc.submeshes[0].tex_rgba)


if __name__ == "__main__":
    unittest.main()
