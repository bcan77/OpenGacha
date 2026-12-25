"""Parity tests for OpenGacha Rust Phase 11 (11A–11D)."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

os.environ.setdefault("OPENZENLESS_TELEMETRY_NO_SEND", "1")

from openzenless import cdn_downloader, exporters, indexer, rust_bridge, vfx  # noqa: E402


def _make_glb(doc: dict, bin_bytes: bytes) -> bytes:
    jb = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    jpad = (-len(jb)) & 3
    if jpad:
        jb += b" " * jpad
    bb = bin_bytes
    bpad = (-len(bb)) & 3
    if bpad:
        bb += b"\x00" * bpad
    total = 12 + 8 + len(jb) + (8 + len(bb) if bb else 0)
    out = bytearray()
    out += struct.pack("<III", 0x46546C67, 2, total)
    out += struct.pack("<II", len(jb), 0x4E4F534A)
    out += jb
    if bb:
        out += struct.pack("<II", len(bb), 0x004E4942)
        out += bb
    return bytes(out)


def _parse_glb(raw: bytes) -> tuple[dict, bytes]:
    magic, _ver, total = struct.unpack_from("<III", raw, 0)
    assert magic == 0x46546C67
    pos = 12
    jdata: dict = {}
    bdata = b""
    while pos + 8 <= min(total, len(raw)):
        clen, ctype = struct.unpack_from("<II", raw, pos)
        pos += 8
        payload = raw[pos : pos + clen]
        pos += clen
        if ctype == 0x4E4F534A:
            jdata = json.loads(payload.decode("utf-8"))
        elif ctype == 0x004E4942:
            bdata = payload
    return jdata, bdata


def _build_res_dat_chain(stride: int = 36) -> bytes:
    buf = bytearray()
    buf += struct.pack("<i", 3) + b"Res\x00"
    # 3 assets with unsigned 64-bit high-bit path hashes -> bundles 0, 1, 2
    hi_ph = (1 << 63) + 101
    assets = [(0, hi_ph), (1, 202), (2, 303)]
    buf += struct.pack("<i", len(assets))
    for bi, ph in assets:
        buf += struct.pack("<IQ", bi, ph)
    # 3 bundles: 0 -> [1], 1 -> [2], 2 -> []
    bundles = [
        (0, (1 << 63) + 1000, 0xAAAA, 0, 0, 1),
        (1, 2000, 0xBBBB, 0, 1, 2),
        (2, 3000, 0xCCCC, 0, 2, 2),
    ]
    buf += struct.pack("<i", len(bundles))
    for bi, bhname, bh, off, cs, ce in bundles:
        rec = bytearray(stride)
        struct.pack_into("<IQQIII", rec, 0, bi, bhname, bh, off, cs, ce)
        buf += rec
    # 3 blocks
    buf += struct.pack("<i", 3)
    for blkh in (111, 222, 333):
        buf += struct.pack("<QB", blkh, 0)
    while len(buf) % 4:
        buf += b"\x00"
    # 2 children: bundle 1, bundle 2
    buf += struct.pack("<iII", 2, 1, 2)
    return bytes(buf)


def _odin_str(s: str, utf16: bool = False) -> bytes:
    if utf16:
        enc = s.encode("utf-16le")
        return bytes((1,)) + struct.pack("<I", len(enc) // 2) + enc
    enc = s.encode("utf-8")
    return bytes((0,)) + struct.pack("<I", len(enc)) + enc


def _build_evpat_dat() -> bytes:
    p = bytearray()
    p += bytes((0x03,)) + _odin_str("patterns") + bytes((0x06,)) + struct.pack("<q", 1)
    p += bytes((0x04,))
    p += bytes((0x27,)) + _odin_str("name") + _odin_str("Attack_Combo_01", utf16=True)
    p += bytes((0x03,)) + _odin_str("entries") + bytes((0x06,)) + struct.pack("<q", 1)
    p += bytes((0x04,))
    p += bytes((0x27,)) + _odin_str("EffectPatternName") + _odin_str("Eff_Blade_Flash")
    p += bytes((0x1F,)) + _odin_str("normalizedTime") + struct.pack("<f", 0.375)
    p += bytes((0x17,)) + _odin_str("frame") + struct.pack("<i", 12)
    p += bytes((0x1F,)) + _odin_str("OverrideScaleX") + struct.pack("<f", 1.5)
    p += bytes((0x03,)) + _odin_str("EffectConfigPosRot")
    p += bytes((0x03,)) + _odin_str("TargetOption")
    p += bytes((0x27,)) + _odin_str("AttachPoint") + _odin_str("Hand_R")
    p += bytes((0x05,))
    p += bytes((0x03,)) + _odin_str("Offset")
    p += bytes((0x03,)) + _odin_str("PositionOffset")
    p += bytes((0x1F,)) + _odin_str("x") + struct.pack("<f", 0.5)
    p += bytes((0x1F,)) + _odin_str("y") + struct.pack("<f", -1.25)
    p += bytes((0x1F,)) + _odin_str("z") + struct.pack("<f", 2.0)
    p += bytes((0x05,))
    p += bytes((0x03,)) + _odin_str("AngleOffset")
    p += bytes((0x1F,)) + _odin_str("x") + struct.pack("<f", 15.0)
    p += bytes((0x1F,)) + _odin_str("y") + struct.pack("<f", 0.0)
    p += bytes((0x1F,)) + _odin_str("z") + struct.pack("<f", -30.0)
    p += bytes((0x05, 0x05, 0x05, 0x05, 0x07, 0x05, 0x05, 0x07, 0x05, 0x31))
    hdr = bytearray(32)
    struct.pack_into("<I", hdr, 28, 0)
    return bytes(hdr) + struct.pack("<I", len(p)) + bytes(p)


class TestRustPhase11(unittest.TestCase):
    def setUp(self):
        if not rust_bridge.is_rust_accelerator_available():
            self.skipTest("opengacha-rs binary not available")

    def test_11a_merge_glb_parity(self):
        img = b"\x89PNG\r\n\x1a\nTESTPNGDATA"
        pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
        idx = struct.pack("<3H", 0, 1, 2)
        parts = []
        off = 0
        spans = []
        for b in (img, pos, idx):
            spans.append((off, len(b)))
            pad = (-len(b)) & 3
            parts.append(b + b"\x00" * pad)
            off += len(b) + pad
        bin_bytes = b"".join(parts)

        def make_doc(mesh_name: str, tx: float) -> dict:
            return {
                "asset": {"version": "2.0"},
                "scene": 0,
                "scenes": [{"nodes": [0]}],
                "nodes": [{"name": "MeshNode", "mesh": 0, "translation": [tx, 0.0, 0.0]}],
                "meshes": [{"name": mesh_name, "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
                "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
                "textures": [{"source": 0, "sampler": 0}],
                "images": [{"bufferView": 0, "mimeType": "image/png"}],
                "samplers": [{"magFilter": 9729, "wrapS": 10497}],
                "bufferViews": [
                    {"buffer": 0, "byteOffset": spans[0][0], "byteLength": spans[0][1]},
                    {"buffer": 0, "byteOffset": spans[1][0], "byteLength": spans[1][1]},
                    {"buffer": 0, "byteOffset": spans[2][0], "byteLength": spans[2][1]},
                ],
                "accessors": [
                    {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 0.0]},
                    {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"},
                ],
                "buffers": [{"byteLength": len(bin_bytes)}],
            }

        with tempfile.TemporaryDirectory(prefix="og_p11a_") as td:
            d = Path(td)
            c0 = d / "c0.glb"
            c1 = d / "c1.glb"
            c2 = d / "c2.glb"
            c0.write_bytes(_make_glb(make_doc("Wall.001", 0.0), bin_bytes))
            c1.write_bytes(_make_glb(make_doc("Wall (2)", 0.0), bin_bytes))
            c2.write_bytes(_make_glb(make_doc("Wall", 5.0), bin_bytes))
            out_py = d / "py.glb"
            out_rs = d / "rs.glb"

            with mock.patch.object(rust_bridge, "merge_glbs_fast", return_value=None):
                self.assertEqual(exporters._merge_glbs([c0, c1, c2], out_py), 0)
            res = rust_bridge.merge_glbs_fast([c0, c1, c2], out_rs)
            self.assertIsNotNone(res)
            assert res is not None
            self.assertEqual(res["stats"]["culled_mesh_nodes"], 1)

            py_doc, _ = _parse_glb(out_py.read_bytes())
            rs_doc, _ = _parse_glb(out_rs.read_bytes())
            self.assertEqual(len(rs_doc["images"]), len(py_doc["images"]))
            self.assertEqual(len(rs_doc["textures"]), len(py_doc["textures"]))
            self.assertEqual(len(rs_doc["samplers"]), len(py_doc["samplers"]))
            self.assertEqual(len(rs_doc["nodes"]), len(py_doc["nodes"]))
            self.assertEqual(
                ["mesh" in n for n in rs_doc["nodes"]],
                ["mesh" in n for n in py_doc["nodes"]],
            )
            self.assertEqual(
                [m["pbrMetallicRoughness"]["baseColorTexture"]["index"] for m in rs_doc["materials"]],
                [m["pbrMetallicRoughness"]["baseColorTexture"]["index"] for m in py_doc["materials"]],
            )

    def test_11b_res_dat_hop_and_cdn_fast_path(self):
        with tempfile.TemporaryDirectory(prefix="og_p11b_") as td:
            d = Path(td)
            raw = _build_res_dat_chain(36)
            dat_p = d / "res.dat"
            dat_p.write_bytes(raw)
            parsed = indexer.parse_nap_res_dat(raw)
            hi_ph = (1 << 63) + 101
            # Build graph dict compatible with vfx.collect_dep_bundles_hops
            mv = memoryview(raw)
            n_len, = struct.unpack_from("<i", mv, 0)
            pos = (4 + max(0, n_len) + 3) & ~3
            n_assets, = struct.unpack_from("<i", mv, pos)
            pos += 4
            assets_start = pos
            pos += n_assets * 12
            n_bundles, = struct.unpack_from("<i", mv, pos)
            pos += 4
            bundles_start = pos
            bs, bfmt, n_blocks, blocks_start, n_children, children_start = indexer._detect_nap_bundle_layout(mv, bundles_start, n_bundles)
            bundle_meta = list(struct.iter_unpack(bfmt, mv[bundles_start : bundles_start + n_bundles * bs]))
            graph = {
                "blocks": [f"{bh}.blk" for bh, _ in struct.iter_unpack("<QB", mv[blocks_start : blocks_start + n_blocks * 9])],
                "n_blocks": n_blocks,
                "bundle_meta": bundle_meta,
                "n_bundles": n_bundles,
                "children_arr": mv[children_start : children_start + n_children * 4].cast("I"),
                "n_children": n_children,
                "ph_to_bundle": parsed["ph_to_bundle"],
                "bhname_to_bundle": parsed["bhname_to_bundle"],
            }

            for hops in (0, 1, 2):
                py_blks, py_bhs = vfx.collect_dep_bundles_hops(graph, path_hashes=[str(hi_ph)], hops=hops)
                rs = rust_bridge.resolve_nap_res_dat_fast(dat_p, path_hashes=[str(hi_ph)], include_deps=True, hops=hops)
                self.assertIsNotNone(rs)
                assert rs is not None
                self.assertEqual(rs["blks"], py_blks)
                self.assertEqual(rs["bundle_hashes"], py_bhs)

            # Check signed negative string representation for high-bit hash + map_index_jsonl
            signed_ph = hi_ph - (1 << 64)
            idx_p = d / "oz_index_records.jsonl"
            idx_p.write_text(
                json.dumps({"type": "Texture2D", "name": "Eff_Spark", "key": str(signed_ph)}) + "\n",
                encoding="utf-8",
            )
            rs_idx = rust_bridge.resolve_nap_res_dat_fast(
                dat_p, path_hashes=[str(signed_ph)], include_deps=True, hops=1, map_index_jsonl=idx_p
            )
            self.assertIsNotNone(rs_idx)
            assert rs_idx is not None
            self.assertEqual(rs_idx["blks"], ["111.blk", "222.blk"])
            self.assertEqual(rs_idx["bh_to_names"], {str((1 << 63) + 1000): ["eff_spark"]})

            # Verify cdn_downloader routes through Rust without calling ensure_cdn_nap_index
            class _FakeAsset:
                def __init__(self, name: str):
                    self.name = name

            fake_asset = _FakeAsset("Blocks/111.blk")
            fake_info = {"version": "3.4.0", "manifests_by_field": {"game": "fake"}}
            with (
                mock.patch.object(cdn_downloader, "fetch_zzz_cdn_info", return_value=fake_info),
                mock.patch.object(cdn_downloader, "_load_manifest_assets", return_value=[fake_asset]),
                mock.patch.object(cdn_downloader, "ensure_cdn_nap_res_dat_file", return_value=dat_p),
                mock.patch.object(cdn_downloader, "ensure_cdn_nap_index", side_effect=AssertionError("should not parse Res.dat in Python")),
                mock.patch.object(cdn_downloader, "download_targeted_assets", return_value=[]) as dl_mock,
                mock.patch.object(rust_bridge, "resolve_nap_res_dat_fast", wraps=rust_bridge.resolve_nap_res_dat_fast) as rs_mock,
            ):
                cdn_downloader.resolve_and_download_targeted_blks(d, path_hashes=[hi_ph], include_deps=True)
            rs_mock.assert_called_once()
            dl_mock.assert_called_once()

    def test_11c_vfx_evpat_and_raw_dir_parity(self):
        with tempfile.TemporaryDirectory(prefix="og_p11c_") as td:
            d = Path(td)
            ev_dat = d / "AnimatorEventPattern_Test_Effect.dat"
            ev_bytes = _build_evpat_dat()
            ev_dat.write_bytes(ev_bytes)

            py_ev = {k: [asdict(t) for t in v] for k, v in vfx.parse_animator_event_pattern_raw(ev_bytes).items()}
            rs_ev = rust_bridge.parse_vfx_evpat_fast(ev_dat)
            self.assertIsNotNone(rs_ev)
            self.assertEqual(rs_ev, py_ev)

            raw_dir = d / "raw"
            (raw_dir / "Transform").mkdir(parents=True)
            (raw_dir / "ParticleSystemRenderer").mkdir(parents=True)
            (raw_dir / "ParticleSystem").mkdir(parents=True)

            tbuf = bytearray(68)
            struct.pack_into("<iq", tbuf, 0, 0, 42)
            struct.pack_into("<f", tbuf, 24, 1.0)
            struct.pack_into("<3f", tbuf, 28, 1.0, 2.0, 3.0)
            struct.pack_into("<3f", tbuf, 40, 1.0, 1.0, 1.0)
            struct.pack_into("<q", tbuf, 60, 99)
            (raw_dir / "Transform" / "t0.dat").write_bytes(tbuf)

            pr_on = bytearray(160)
            struct.pack_into("<iqB", pr_on, 0, 0, 42, 1)
            struct.pack_into("<H", pr_on, 0x8E, 4)
            (raw_dir / "ParticleSystemRenderer" / "r0.dat").write_bytes(pr_on)

            pr_off = bytearray(160)
            struct.pack_into("<iqB", pr_off, 0, 0, 43, 0)
            (raw_dir / "ParticleSystemRenderer" / "r1.dat").write_bytes(pr_off)

            ps = bytearray(160)
            struct.pack_into("<iqf", ps, 0, 0, 42, 1.5)
            (raw_dir / "ParticleSystem" / "ps_alpha.dat").write_bytes(ps)

            rs_raw = rust_bridge.parse_vfx_raw_dir_fast(raw_dir)
            self.assertIsNotNone(rs_raw)
            assert rs_raw is not None
            py_tr = vfx.parse_unity_transform_raw(bytes(tbuf))
            py_pr = vfx.parse_particle_renderer_raw(bytes(pr_on))
            py_ps = vfx.parse_particle_system_raw(bytes(ps))
            assert py_tr and py_pr and py_ps
            self.assertEqual(rs_raw["transforms"][42]["local_pos"], list(py_tr["local_pos"]))
            self.assertIn(42, rs_raw["renderers"])
            self.assertNotIn(43, rs_raw["renderers"])
            self.assertEqual(rs_raw["renderers"][42]["render_mode"], py_pr["render_mode"])
            self.assertEqual(len(rs_raw["particle_systems"]), 1)
            self.assertEqual(rs_raw["particle_systems"][0]["stem"], "ps_alpha")
            self.assertAlmostEqual(rs_raw["particle_systems"][0]["length_in_sec"], py_ps["length_in_sec"], places=3)

    def test_11d_cab_map_write_and_retarget_byte_exact(self):
        with tempfile.TemporaryDirectory(prefix="og_p11d_") as td:
            d = Path(td)
            entries = {
                f"cab-{i}": ((0, float(i)), f"CAB-{i:04x}" if i % 2 else f"cab-{i:04x}", f"Blocks/{i}.blk", i * 16, [f"dep-{i}"])
                for i in range(600)
            }
            out_py = d / "py.bin"
            out_rs = d / "rs.bin"

            with mock.patch.object(rust_bridge, "write_cab_map_fast", return_value=False):
                indexer._write_cab_map_bin(entries, r"C:\Old\Blocks", out_py)
            self.assertTrue(rust_bridge.write_cab_map_fast(entries, r"C:\Old\Blocks", out_rs))

            sha_py = hashlib.sha256(out_py.read_bytes()).hexdigest()
            sha_rs = hashlib.sha256(out_rs.read_bytes()).hexdigest()
            self.assertEqual(sha_rs, sha_py)

            # Same base case-insensitive -> untouched
            self.assertTrue(rust_bridge.retarget_cab_map_fast(out_rs, r"c:\old\blocks"))
            self.assertEqual(hashlib.sha256(out_rs.read_bytes()).hexdigest(), sha_py)

            # New base -> byte-exact match with Python retarget
            with mock.patch.object(rust_bridge, "retarget_cab_map_fast", return_value=None):
                self.assertTrue(indexer._retarget_cab_map_base(out_py, r"D:\Games\ZZZ\StreamingAssets\Blocks"))
            self.assertTrue(rust_bridge.retarget_cab_map_fast(out_rs, r"D:\Games\ZZZ\StreamingAssets\Blocks"))
            self.assertEqual(
                hashlib.sha256(out_rs.read_bytes()).hexdigest(),
                hashlib.sha256(out_py.read_bytes()).hexdigest(),
            )


if __name__ == "__main__":
    unittest.main()
