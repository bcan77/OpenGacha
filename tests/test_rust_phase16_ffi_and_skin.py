"""Parity & fallback tests for Rust Phase 16: `og-ffi` cdylib, 60 FPS viewer skinning/anim, and lazy `.ozam`."""
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None

from openzenless import audio_map, indexer, rust_bridge


def _build_synthetic_textmap(pairs: list[tuple[str, str]]) -> bytes:
    import struct

    buf = bytearray()
    buf += struct.pack("<IHHHH", 0x0C, 6, 8, 4, 0)
    buf += struct.pack("<iII", 8, 8, 0)
    buf += struct.pack("<I", len(pairs))
    slots_start = len(buf)
    buf += b"\x00" * (len(pairs) * 4)
    for i, (k, v) in enumerate(pairs):
        evt = len(buf)
        buf += struct.pack("<HHHH", 8, 12, 4, 8)
        tpos = len(buf)
        epos = slots_start + i * 4
        struct.pack_into("<I", buf, epos, tpos - epos)
        buf += struct.pack("<iII", tpos - evt, 0, 0)
        f0_pos = tpos + 4
        f1_pos = tpos + 8
        kb = k.encode("utf-8")
        k_off = len(buf)
        struct.pack_into("<I", buf, f0_pos, k_off - f0_pos)
        buf += struct.pack("<I", len(kb)) + kb + b"\x00"
        while len(buf) % 4:
            buf += b"\x00"
        vb = v.encode("utf-8")
        v_off = len(buf)
        struct.pack_into("<I", buf, f1_pos, v_off - f1_pos)
        buf += struct.pack("<I", len(vb)) + vb + b"\x00"
        while len(buf) % 4:
            buf += b"\x00"
    return bytes(buf)


class TestRustPhase16FfiAndSkin(unittest.TestCase):
    def test_ffi_available_and_hash_parity(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("libopengacha_ffi not built")
        for sample in (b"", b"abc", b"assets/discretemeshassets/anbi/body.mesh", b"x" * 1024):
            self.assertEqual(rust_bridge.xxh64_ffi(sample, 0), indexer.xxh64(sample, 0))
            self.assertEqual(rust_bridge.xxh64_ffi(sample, 42), indexer.xxh64(sample, 42))
        for txt in ("english(en)/ex/story/line_01.wem", "Play_VO_Anbi", ""):
            self.assertEqual(rust_bridge.wwise_fnv1_64_ffi(txt), audio_map.wwise_fnv1_64(txt))
            self.assertEqual(rust_bridge.wwise_fnv1_32_ffi(txt), audio_map.wwise_fnv1_32(txt))

    def test_textmap_and_obj_ffi_parity(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("libopengacha_ffi not built")
        pairs = [("Avatar_Anby", "Anby Demara"), ("CS_01_01", "Hello!"), ("UI_Ok", "OK")]
        raw = _build_synthetic_textmap(pairs)
        rs_tm = rust_bridge.parse_zzz_flatbuffer_textmap_ffi(raw, 0)
        with mock.patch.object(rust_bridge, "find_rust_ffi_lib", return_value=None):
            py_tm = indexer.parse_zzz_flatbuffer_textmap(raw, 0)
        self.assertEqual(rs_tm, py_tm)
        self.assertEqual(rust_bridge.parse_zzz_flatbuffer_textmap_ffi(raw, 1), {"Avatar_Anby": "Anby Demara"})

        with tempfile.TemporaryDirectory() as td:
            obj_p = Path(td) / "tiny.obj"
            obj_p.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n", encoding="utf-8")
            got = rust_bridge.decode_obj_fast(obj_p, mode="scene", min_bytes=10_000)
            self.assertIsNotNone(got)
            self.assertEqual(got["n_verts"], 3)
            self.assertEqual(got["n_indices"], 3)

    def test_ozam_lazy_ffi_handle_parity_and_fallback(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("libopengacha_ffi not built")
        h1 = audio_map.wwise_fnv1_64("english(en)/ex/story/line_01.wem")
        h2 = audio_map.wwise_fnv1_64("japanese(jp)/ex/story/line_02.wem")
        orig = audio_map.OpenZenlessAudioMap(
            paths=["Ex\\Story\\Line_01", "Ex\\Story\\Line_02"],
            ext_keys={h1: (0, 1), h2: (1, 2)},
            wem_keys={"42": "Events\\Play_Test\\42"},
            meta={"built_at": 123},
        )
        with tempfile.TemporaryDirectory() as td:
            oz_p = Path(td) / "test.ozam"
            orig.save(oz_p)
            rs_map = audio_map.load_ozam(oz_p)
            self.assertFalse(rs_map._materialized)
            with mock.patch.object(rust_bridge, "find_rust_ffi_lib", return_value=None):
                py_map = audio_map.load_ozam(oz_p)
            self.assertTrue(py_map._materialized)
            self.assertEqual(rs_map.stats(), py_map.stats())
            for k in (f"{h1:016x}", f"{h2:016x}", "42", "42.wem", "0000000000000000", "99999"):
                self.assertEqual(rs_map.get_key(k, addLang=False), py_map.get_key(k, addLang=False))
                self.assertEqual(rs_map.get_key(k, addLang=True), py_map.get_key(k, addLang=True))
            # Lazy materialization check
            self.assertEqual(rs_map.paths, py_map.paths)
            self.assertEqual(rs_map._ext_keys, py_map._ext_keys)
            self.assertEqual(rs_map._wem_keys, py_map._wem_keys)
            # Round-trip save after FFI load
            oz_p2 = Path(td) / "test2.ozam"
            rs_map.save(oz_p2)
            self.assertEqual(audio_map.load_ozam(oz_p2).stats(), py_map.stats())

    @unittest.skipIf(np is None, "numpy not installed")
    def test_eval_skeleton_palette_skinning_and_morph_parity(self):
        if not rust_bridge.is_rust_ffi_available():
            self.skipTest("libopengacha_ffi not built")
        from openzenless import viewer3d

        n_b = 4
        parents = np.array([-1, 0, 1, 2], dtype=np.int32)
        is_prim = np.array([1, 1, 1, 1], dtype=np.uint8)
        u_rest = np.repeat(np.eye(4, dtype=np.float32)[None, :, :], n_b, axis=0)
        u_rest_local = np.repeat(np.eye(4, dtype=np.float32)[None, :, :], n_b, axis=0)
        u_rest_local[1, :3, 3] = [0.0, 1.0, 0.0]
        u_rest_local[2, :3, 3] = [0.2, 0.5, -0.1]
        u_rest_local[3, :3, 3] = [0.0, 0.3, 0.0]
        inv_u_rest = np.linalg.inv(u_rest).astype(np.float32)

        times = np.array([0.0, 0.5, 1.0], dtype=np.float32)
        pos_v = np.array([[1.0, 2.0, 3.0], [1.5, 2.5, 2.0], [2.0, 3.0, 1.0]], dtype=np.float32)
        scl_v = np.array([[1.0, 1.0, 1.0], [1.2, 0.8, 1.1], [1.0, 1.0, 1.0]], dtype=np.float32)
        ang = math.pi * 0.5
        q_v = np.array([
            [0.0, 0.0, 0.0, 1.0],
            [0.0, -math.sin(ang * 0.5), 0.0, -math.cos(ang * 0.5)],  # antipodal flip
            [0.0, 0.0, math.sin(0.3), math.cos(0.3)],
        ], dtype=np.float32)

        pto = np.array([0, 0, 0, 0], dtype=np.uint32)
        ptl = np.array([0, 3, 0, 0], dtype=np.uint32)
        pvo = np.array([0, 0, 0, 0], dtype=np.uint32)
        sto = np.array([0, 0, 3, 0], dtype=np.uint32)
        stl = np.array([0, 0, 3, 0], dtype=np.uint32)
        svo = np.array([0, 0, 9, 0], dtype=np.uint32)
        rto = np.array([0, 6, 0, 0], dtype=np.uint32)
        rtl = np.array([0, 3, 0, 0], dtype=np.uint32)
        rvo = np.array([0, 0, 0, 0], dtype=np.uint32)
        all_t = np.concatenate([times, times, times]).astype(np.float32)
        all_v3 = np.concatenate([pos_v.reshape(-1), scl_v.reshape(-1)]).astype(np.float32)
        all_q = q_v.reshape(-1).astype(np.float32)
        rm_mode = np.array([0, 2, 0, 0], dtype=np.uint8)
        y_off = np.array([0.0, 0.5, 0.0, 0.0], dtype=np.float32)
        x_off = np.array([0.0, 0.1, 0.0, 0.0], dtype=np.float32)
        z_off = np.array([0.0, -0.2, 0.0, 0.0], dtype=np.float32)
        eval_t = np.array([0.25, 0.25, 0.7, 0.25], dtype=np.float32)
        p_bones = np.array([0, 1, 2, 3], dtype=np.int32)

        for rm_on in (True, False):
            ow = np.empty((n_b, 4, 4), dtype=np.float32)
            od = np.empty((n_b, 4, 4), dtype=np.float32)
            ok = rust_bridge.eval_skeleton_frame_ffi(
                n_b, parents, is_prim, u_rest, u_rest_local, inv_u_rest,
                pto, ptl, pvo, rto, rtl, rvo, sto, stl, svo,
                eval_t, rm_mode, y_off, x_off, z_off,
                all_t, all_v3, all_q, 1.0, rm_on, 2.0, p_bones, ow, od,
            )
            self.assertTrue(ok)
            py_w = [u_rest[0]]
            p1 = viewer3d._eval_vec3_curve(times, pos_v, 0.25)
            pos1 = np.array([-p1[0] - 0.1, p1[1] - 0.5, p1[2] + 0.2] if rm_on else [0.0, p1[1] - 0.5, 0.0], dtype=np.float32)
            q1 = viewer3d._eval_quat_curve(times, q_v, 0.25)
            rot1 = np.array([q1[0], -q1[1], -q1[2], q1[3]], dtype=np.float32)
            py_w.append(py_w[0] @ viewer3d._trs_to_mat4(pos1, rot1, np.ones(3, dtype=np.float32)))
            s2 = viewer3d._eval_vec3_curve(times, scl_v, 0.7)
            loc2 = u_rest_local[2].copy()
            loc2[:3, 0] *= s2[0]; loc2[:3, 1] *= s2[1]; loc2[:3, 2] *= s2[2]
            py_w.append(py_w[1] @ loc2)
            py_w.append(py_w[2] @ u_rest_local[3])
            self.assertLess(float(np.max(np.abs(ow - np.stack(py_w, axis=0)))), 1e-5)

        # GPU palette check
        pal_rs = np.zeros((10, 4, 4), dtype=np.float32)
        jb = np.array([1, 2, 3], dtype=np.int32)
        rsm = np.repeat(np.eye(4, dtype=np.float32)[None, :, :], 3, axis=0)
        self.assertTrue(rust_bridge.build_gpu_bone_palette_ffi(
            od, n_b, jb, rsm, np.array([4], dtype=np.uint32), np.array([3], dtype=np.uint32), 9, pal_rs, 10,
        ))
        self.assertLess(float(np.max(np.abs(pal_rs[4] - (od[1] @ rsm[0]).T))), 1e-5)
        self.assertTrue(np.allclose(pal_rs[9], np.eye(4, dtype=np.float32)))

        # k-bone skinning (both sequential < 8192 and Rayon >= 8192, k=4 and k=8)
        rng = np.random.default_rng(7)
        for n_v, k in ((128, 4), (9000, 8)):
            bp = rng.normal(size=(n_v, 3)).astype(np.float32)
            bn = rng.normal(size=(n_v, 3)).astype(np.float32)
            J = rng.integers(0, n_b, size=(n_v, k), dtype=np.int32)
            W = rng.uniform(0.0, 1.0, size=(n_v, k)).astype(np.float32)
            W /= W.sum(axis=1, keepdims=True)
            op = np.empty_like(bp)
            on = np.empty_like(bn)
            self.assertTrue(rust_bridge.skin_mesh_kbone_ffi(bp, bn, J, W, od, op, on))
            ref_p = np.zeros_like(bp)
            ref_n = np.zeros_like(bn)
            for c in range(k):
                wc = W[:, c : c + 1]
                M = od[J[:, c]]
                ref_p += wc * (np.einsum("vij,vj->vi", M[:, :3, :3], bp) + M[:, :3, 3])
                ref_n += wc * np.einsum("vij,vj->vi", M[:, :3, :3], bn)
            ref_n /= np.maximum(np.linalg.norm(ref_n, axis=1, keepdims=True), 1e-6)
            self.assertLess(float(np.max(np.abs(op - ref_p))), 1e-4)
            self.assertLess(float(np.max(np.abs(on - ref_n))), 1e-5)

        # 2-bone legacy skinning
        bi0 = rng.integers(0, n_b, size=(64,), dtype=np.int32)
        bi1 = rng.integers(0, n_b, size=(64,), dtype=np.int32)
        w0 = rng.uniform(0.0, 1.0, size=(64,)).astype(np.float32)
        w1 = 1.0 - w0
        bp2 = bp[:64].copy(); bn2 = bn[:64].copy()
        op2 = np.empty_like(bp2); on2 = np.empty_like(bn2)
        self.assertTrue(rust_bridge.skin_mesh_2bone_legacy_ffi(bp2, bn2, bi0, bi1, w0, w1, od, op2, on2))
        M0 = od[bi0]; M1 = od[bi1]
        p0 = np.einsum("vij,vj->vi", M0[:, :3, :3], bp2) + M0[:, :3, 3]
        p1 = np.einsum("vij,vj->vi", M1[:, :3, :3], bp2) + M1[:, :3, 3]
        self.assertLess(float(np.max(np.abs(op2 - (w0[:, None] * p0 + w1[:, None] * p1)))), 1e-4)

        # Morph targets
        td = rng.normal(size=(3, 32, 3)).astype(np.float32)
        tw = np.array([0.5, 0.0, -1.2], dtype=np.float32)
        bp3 = bp[:32].copy()
        m_out = np.empty_like(bp3)
        self.assertTrue(rust_bridge.apply_morph_targets_ffi(bp3, td, tw, m_out))
        ref_m = bp3 + tw[0] * td[0] + tw[2] * td[2]
        self.assertLess(float(np.max(np.abs(m_out - ref_m))), 1e-5)


if __name__ == "__main__":
    unittest.main()
