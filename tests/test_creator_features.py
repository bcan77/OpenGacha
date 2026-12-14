"""Offline unit tests for content-creator features (lights, VFX filtering, root motion, morphs, Blender export, shaders)."""
from __future__ import annotations

import ast
import json
import pathlib
import struct
import tempfile
import types
import unittest
import zlib
from types import SimpleNamespace

try:
    import numpy as np
except Exception:
    np = None

from openzenless import exporters, lighting, vfx

try:
    from openzenless import viewer3d
except Exception:
    viewer3d = None


def _make_bone(name: str, parent: int, pos=(0.0, 0.0, 0.0)) -> viewer3d.GLBone:
    rw = np.eye(4, dtype=np.float32)
    rw[:3, 3] = np.array(pos, dtype=np.float32)
    return viewer3d.GLBone(
        name=name,
        parent=parent,
        translation=np.array(pos, dtype=np.float32),
        rotation=np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32),
        scale=np.array([1.0, 1.0, 1.0], dtype=np.float32),
        rest_world=rw,
    )


def _new_headless_viewport(scene: viewer3d.GLScene) -> SimpleNamespace:
    vp = SimpleNamespace()
    viewer3d.GLBViewport._reset_scene_state(vp)
    vp.scene = scene
    vp._gpu_skin_supported = False
    vp._gpu_skin_active = False
    vp.wireframe = False
    vp.root_motion_enabled = True
    vp.follow_cam_enabled = True
    vp.target = np.zeros(3, dtype=np.float32)
    vp._bone_palette = None
    vp._skin_palette_offsets = []
    vp._skin_ident_row = 0
    vp._skin_sm_morph_meta = {}
    vp._static_sm_morph_meta = {}
    vp._morph_vbo_updates = []
    vp.isValid = lambda: False
    vp.update = lambda: None
    vp._prepare_bone_binding = types.MethodType(viewer3d.GLBViewport._prepare_bone_binding, vp)
    vp._apply_morph_targets = types.MethodType(viewer3d.GLBViewport._apply_morph_targets, vp)
    vp._apply_skinning_frame = types.MethodType(viewer3d.GLBViewport._apply_skinning_frame, vp)
    vp._eval_animated_bones = types.MethodType(viewer3d.GLBViewport._eval_animated_bones, vp)
    vp._lookup_curve = viewer3d.GLBViewport._lookup_curve
    return vp


class TestCreatorFeatures(unittest.TestCase):
    def test_parse_unity_light_raw_types_and_render_settings(self):
        # Spot(0), Directional(1), Point(2)
        for type_id, expected_type in ((0, "spot"), (1, "directional"), (2, "point")):
            buf = bytearray(56)
            struct.pack_into("<iq", buf, 0, 0, 999001 + type_id)
            buf[12] = 1  # m_Enabled = True
            struct.pack_into("<2i", buf, 16, type_id, 0)
            struct.pack_into("<7f", buf, 24, 1.0, 0.85, 0.6, 1.0, 2.5, 18.0, 48.0)
            parsed = lighting.parse_unity_light_raw(bytes(buf))
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed["type"], expected_type)
            self.assertEqual(parsed["go_path_id"], 999001 + type_id)
            self.assertAlmostEqual(parsed["intensity"], 2.5, places=2)
            self.assertAlmostEqual(parsed["range"], 18.0, places=2)
            self.assertAlmostEqual(parsed["spot_angle"], 48.0, places=2)

        # Disabled light returns None
        disabled = bytearray(56)
        struct.pack_into("<iq", disabled, 0, 0, 123)
        disabled[12] = 0
        struct.pack_into("<2i", disabled, 16, 2, 0)
        struct.pack_into("<7f", disabled, 24, 1.0, 1.0, 1.0, 1.0, 2.0, 10.0, 30.0)
        self.assertIsNone(lighting.parse_unity_light_raw(bytes(disabled)))

        # RenderSettings binary header (0x00 fog, 0x04 fog col, 0x24 sky, 0x44 ground)
        rs_buf = bytearray(0x58)
        rs_buf[0] = 1
        struct.pack_into("<4f", rs_buf, 0x04, 0.3, 0.4, 0.5, 1.0)
        struct.pack_into("<4f", rs_buf, 0x24, 0.72, 0.81, 0.94, 1.0)
        struct.pack_into("<4f", rs_buf, 0x44, 0.18, 0.20, 0.24, 1.0)
        rs = lighting.parse_unity_render_settings_raw(bytes(rs_buf))
        self.assertTrue(rs["fog_enabled"])
        self.assertEqual(rs["fog_color"], [0.3, 0.4, 0.5])
        self.assertEqual(rs["ambient_sky"], [0.72, 0.81, 0.94])
        self.assertEqual(rs["ambient_ground"], [0.18, 0.2, 0.24])

    def test_resolve_transform_world_hierarchy_negates_x_for_gltf(self):
        parent_pid = 100
        child_go = 201
        tr_by_pid = {
            parent_pid: {
                "go_path_id": 101,
                "father_path_id": 0,
                "local_pos": (2.0, 5.0, -1.0),
                "local_rot": (0.0, 0.0, 0.0, 1.0),
                "local_scale": (1.0, 1.0, 1.0),
            }
        }
        tr_by_go = {
            child_go: {
                "go_path_id": child_go,
                "father_path_id": parent_pid,
                "local_pos": (1.5, -2.0, 4.0),
                "local_rot": (0.0, 0.0, 0.0, 1.0),
                "local_scale": (1.0, 1.0, 1.0),
            }
        }
        res = lighting.resolve_transform_world(child_go, tr_by_go, tr_by_pid)
        self.assertIsNotNone(res)
        pos_gltf, dir_gltf = res  # type: ignore[misc]
        self.assertEqual(pos_gltf, [-3.5, 3.0, 3.0])
        self.assertEqual(dir_gltf, [0.0, 0.0, 1.0])

    def test_collect_lights_reconstructs_shifted_transform_pathids(self):
        with tempfile.TemporaryDirectory() as td:
            adir = pathlib.Path(td)
            (adir / "Transform").mkdir()
            (adir / "Light").mkdir()

            def _tr_bytes(go_pid: int, pos: tuple[float, float, float], children: list[int], father_pid: int) -> bytes:
                out = bytearray()
                out += struct.pack("<iq4f3f3fi", 0, go_pid, 0.0, 0.0, 0.0, 1.0, *pos, 1.0, 1.0, 1.0, len(children))
                for c in children:
                    out += struct.pack("<iq", 0, c)
                out += struct.pack("<iq", 0, father_pid)
                return bytes(out)

            # Real Transform PathIDs 5110 (parent) and 5111 (child), written as #5192 and #5193 (+82 shift)
            (adir / "Transform" / "Transform#5192.dat").write_bytes(_tr_bytes(101, (10.0, 20.0, 30.0), [5111], 0))
            (adir / "Transform" / "Transform#5193.dat").write_bytes(_tr_bytes(102, (2.0, 5.0, -4.0), [], 5110))

            lt_buf = bytearray(56)
            struct.pack_into("<iq", lt_buf, 0, 0, 102)
            lt_buf[12] = 1
            struct.pack_into("<2i", lt_buf, 16, 2, 0)  # point
            struct.pack_into("<7f", lt_buf, 24, 1.0, 0.9, 0.8, 1.0, 3.0, 15.0, 60.0)
            (adir / "Light" / "Light#9001.dat").write_bytes(bytes(lt_buf))

            dirs, locs, rss = [], [], []
            lighting._collect_lights_from_asset_dir(adir, dirs, locs, rss)
            self.assertEqual(len(locs), 1)
            # Parent + child Unity X=12.0 -> glTF X=-12.0, Y=25.0, Z=26.0
            self.assertEqual(locs[0]["pos"], [-12.0, 25.0, 26.0])

    def test_vfx_utility_mask_texture_filter(self):
        self.assertTrue(vfx._is_utility_vfx_tex("Eff_Mask_01"))
        self.assertTrue(vfx._is_utility_vfx_tex("Eff_Noise_Dissolve_02"))
        self.assertTrue(vfx._is_utility_vfx_tex("Eff_Distort_Wave"))
        self.assertTrue(vfx._is_utility_vfx_tex("T_Ramp_Gradient_01"))
        self.assertFalse(vfx._is_utility_vfx_tex("Eff_Flare_106"))
        self.assertFalse(vfx._is_utility_vfx_tex("Eff_MeleeTrail_253"))
        self.assertFalse(vfx._is_utility_vfx_tex("Eff_Glow_Soft"))

    @unittest.skipIf(viewer3d is None or np is None, "viewer3d/numpy dependencies not installed")
    def test_parse_unity_anim_stream_full_parses_blendshape_float_curves_and_preserves_6tuple(self):
        crc_blink = str(zlib.crc32(b"Face_EyeBlink") & 0xFFFFFFFF)
        anim_yaml = f"""%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!74 &7400000
AnimationClip:
  m_Name: Test_Facial_Clip
  m_StopTime: 1.0
  m_RotationCurves: []
  m_EulerCurves: []
  m_PositionCurves: []
  m_ScaleCurves: []
  m_FloatCurves:
  - curve:
      serializedVersion: 2
      m_Curve:
      - serializedVersion: 3
        time: 0
        value: 0
      - serializedVersion: 3
        time: 0.5
        value: 100
      - serializedVersion: 3
        time: 1
        value: 0
    attribute: blendShape.{crc_blink}
    path: Lindverne_Face
  m_PPtrCurves: []
"""
        with tempfile.TemporaryDirectory() as td:
            ap = pathlib.Path(td) / "Test_Facial_Clip.anim"
            ap.write_text(anim_yaml, encoding="utf-8")
            six = viewer3d._parse_unity_anim_stream(ap)
            self.assertEqual(len(six), 6)
            self.assertEqual(six[0], "Test_Facial_Clip")
            full = viewer3d._parse_unity_anim_stream_full(ap)
            self.assertEqual(len(full), 7)
            bs = full[6]
            self.assertIn(crc_blink, bs)
            ts, vs = bs[crc_blink]
            self.assertEqual(len(ts), 3)
            # Unity 0..100 normalized to 0..1 glTF morph target weights
            self.assertAlmostEqual(float(vs[0]), 0.0, places=4)
            self.assertAlmostEqual(float(vs[1]), 1.0, places=4)
            self.assertAlmostEqual(float(vs[2]), 0.0, places=4)

    @unittest.skipIf(viewer3d is None or np is None, "viewer3d/numpy dependencies not installed")
    def test_root_motion_toggle_follow_cam_and_face_overlay_morphs(self):
        crc_smile = str(zlib.crc32(b"Smile") & 0xFFFFFFFF)
        bones = [
            _make_bone("Root", -1),
            _make_bone("Bip001", 0, (0.0, 0.9, 0.0)),
            _make_bone("Skn_Wis_Eye_L", 1, (-0.1, 0.5, 0.1)),
        ]
        bind_pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32)
        smile_delta = np.array([[0.0, 0.25, 0.0], [0.0, 0.5, 0.0]], dtype=np.float32)
        sm = viewer3d.GLSubMesh(
            positions=bind_pos.copy(),
            normals=np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float32),
            uvs=None,
            indices=np.array([0, 1, 0], dtype=np.uint32),
            color=np.ones(4, dtype=np.float32),
            morph_targets=[("Smile", smile_delta)],
            morph_crc_map={crc_smile: 0, "smile": 0},
        )
        scene = viewer3d.GLScene(
            source_path=pathlib.Path("/tmp/test_model.glb"),
            submeshes=[sm],
            center=np.zeros(3, dtype=np.float32),
            radius=1.0,
            bmin_y=0.0,
            vertex_count=2,
            triangle_count=1,
            bones=bones,
        )
        # Combat clip with large XZ travel (> 0.65m triggers legacy lock_xz=True!)
        body_clip = viewer3d.UnityAnimClip(
            path=pathlib.Path("/tmp/attack_lunge.anim"),
            name="Attack_Lunge",
            duration=1.0,
            rot_curves={},
            pos_curves={
                "Bip001": (
                    np.array([0.0, 1.0], dtype=np.float32),
                    np.array([[0.0, 0.9, 0.0], [-2.5, 0.9, 1.5]], dtype=np.float32),
                )
            },
            scale_curves={},
        )
        face_clip = viewer3d.UnityAnimClip(
            path=pathlib.Path("/tmp/facial_smile.anim"),
            name="Facial_Smile",
            duration=1.0,
            rot_curves={
                "Skn_Wis_Eye_L": (
                    np.array([0.0, 1.0], dtype=np.float32),
                    np.array([[0.0, 0.0, 0.0, 1.0], [0.0, 0.2588, 0.0, 0.9659]], dtype=np.float32),
                )
            },
            pos_curves={},
            scale_curves={},
            blendshape_curves={crc_smile: (np.array([0.0, 1.0], dtype=np.float32), np.array([0.0, 1.0], dtype=np.float32))},
        )

        vp = _new_headless_viewport(scene)
        viewer3d.GLBViewport.set_animation(vp, body_clip)
        self.assertTrue(vp._anim_bip_lock_xz)

        # With root_motion_enabled=True, Bip001 moves in XZ at t=1.0 AND follow_cam updates target
        vp.root_motion_enabled = True
        vp.follow_cam_enabled = True
        viewer3d.GLBViewport.set_anim_time(vp, 0.0)
        viewer3d.GLBViewport.set_anim_time(vp, 0.999)
        w_rm = viewer3d.GLBViewport._eval_animated_bones(vp)
        self.assertGreater(abs(float(w_rm[1][0, 3])) + abs(float(w_rm[1][2, 3])), 2.0)
        self.assertGreater(float(np.linalg.norm(vp.target[[0, 2]])), 2.0)

        # With root_motion_enabled=False, Bip001 XZ locks at 0
        vp.root_motion_enabled = False
        w_lock = viewer3d.GLBViewport._eval_animated_bones(vp)
        self.assertAlmostEqual(float(w_lock[1][0, 3]), 0.0, places=4)
        self.assertAlmostEqual(float(w_lock[1][2, 3]), 0.0, places=4)

        # Layering face_clip evaluates blendShape morphs & facial bone rotation
        vp.face_anim_clip = face_clip
        vp.face_anim_time = 0.999
        vp._last_morph_sig = None
        viewer3d.GLBViewport._apply_skinning_frame(vp)
        self.assertAlmostEqual(float(sm.positions[1, 1]), 0.5, places=2)
        w_face = viewer3d.GLBViewport._eval_animated_bones(vp)
        # Facial eye bone rotated away from identity
        self.assertGreater(abs(float(w_face[2][0, 2])), 0.1)

    def test_blender_convert_exporters_and_no_scene_char_editor_guards(self):
        root = pathlib.Path(__file__).resolve().parents[1] / "openzenless"
        bc_src = (root / "blender_convert.py").read_text(encoding="utf-8")
        for token in ("ZZZ_Toon_Shader", "Scene_Lights", "_organize_bone_collections", "_mat_emis_json", "blendShape."):
            self.assertIn(token, bc_src, f"blender_convert.py missing {token}")

        self.assertTrue(callable(exporters.export_map_lights))
        self.assertTrue(callable(exporters.export_game_shaders))

        v3d_src = (root / "viewer3d.py").read_text(encoding="utf-8")
        self.assertNotIn("Add Character to Scene...", v3d_src)
        for token in ("Green Screen", "Transparent PNG", "u_num_lights", "u_is_billboard", "face_anim_combo"):
            self.assertIn(token, v3d_src)

    @unittest.skipIf(viewer3d is None or np is None, "viewer3d/numpy dependencies not installed")
    def test_face_anim_clip_and_bone_classification(self):
        for yes_clip in (
            "Avatar_Female_Size02_Anbi_Ani_Galgame_Facial_Happy.anim",
            "Avatar_Female_Size02_Lindverne_Ani_Gal_Facial_Blink_Idle.anim",
            "Facial_Smile.anim",
        ):
            self.assertTrue(viewer3d.is_face_anim_clip(yes_clip), yes_clip)
        for no_clip in (
            "Avatar_Female_Size02_Anbi_Ani_Attack_Normal_01.anim",
            "Avatar_Female_Size02_Anbi_Ani_Galgame_Happy_Loop.anim",
            "Avatar_Female_Size02_Anbi_Ani_UI_MainPage_01.anim",
            "Surface_Walk.anim",
        ):
            self.assertFalse(viewer3d.is_face_anim_clip(no_clip), no_clip)

        for yes_bone in ("Eye_L", "Eye_R", "Skn_Wis_Eye_L", "Bdy_M_Mouth", "Ctr_Down_Teeth", "Ctr_L_Ear_01"):
            self.assertIsNotNone(viewer3d._FACE_BONE_RE.search(yes_bone), yes_bone)
        for no_bone in (
            "Bip001 L Forearm",
            "Bip001_L_ForeTwist",
            "Bip001 L Thigh_Twis",
            "AvatarCollider",
            "Avatar_Female_Size02_BelleSwimwear",
            "Avatar_Male_Size01_Wise",
        ):
            self.assertIsNone(viewer3d._FACE_BONE_RE.search(no_bone), no_bone)

        bones = [
            _make_bone("Root", -1),
            _make_bone("Bip001", 0, (0.0, 0.9, 0.0)),
            _make_bone("Skn_Wis_Eye_L", 1, (-0.1, 0.5, 0.1)),
        ]
        sm = viewer3d.GLSubMesh(
            positions=np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32),
            normals=np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float32),
            uvs=None,
            indices=np.array([0, 1, 0], dtype=np.uint32),
            color=np.ones(4, dtype=np.float32),
        )
        scene = viewer3d.GLScene(
            source_path=pathlib.Path("/tmp/test_face_only.glb"),
            submeshes=[sm],
            center=np.zeros(3, dtype=np.float32),
            radius=1.0,
            bmin_y=0.0,
            vertex_count=2,
            triangle_count=1,
            bones=bones,
        )
        face_clip = viewer3d.UnityAnimClip(
            path=pathlib.Path("/tmp/facial_smile.anim"),
            name="Facial_Smile",
            duration=1.0,
            rot_curves={
                "Bip001": (
                    np.array([0.0, 1.0], dtype=np.float32),
                    np.array([[0.0, 0.0, 0.0, 1.0], [0.0, 0.7071, 0.0, 0.7071]], dtype=np.float32),
                ),
                "Skn_Wis_Eye_L": (
                    np.array([0.0, 1.0], dtype=np.float32),
                    np.array([[0.0, 0.0, 0.0, 1.0], [0.0, 0.2588, 0.0, 0.9659]], dtype=np.float32),
                ),
            },
            pos_curves={
                "Bip001": (
                    np.array([0.0, 1.0], dtype=np.float32),
                    np.array([[0.0, 0.9, 0.0], [3.0, 0.9, 2.0]], dtype=np.float32),
                ),
            },
            scale_curves={},
        )
        vp = _new_headless_viewport(scene)
        vp.anim_clip = None
        vp.face_anim_clip = face_clip
        vp.face_anim_time = 0.999
        worlds = viewer3d.GLBViewport._eval_animated_bones(vp)
        self.assertAlmostEqual(float(worlds[1][0, 3]), 0.0, places=4)
        self.assertAlmostEqual(float(worlds[1][2, 3]), 0.0, places=4)
        self.assertGreater(abs(float(worlds[2][0, 2])), 0.1)

    @staticmethod
    def _build_minimal_emissive_glb(out_path: pathlib.Path, materials: list[dict]) -> pathlib.Path:
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGBA", (2, 2), (80, 160, 220, 255)).save(buf, format="PNG")
        png_bytes = buf.getvalue()
        pos_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
        nrm_bytes = struct.pack("<9f", 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)
        uv_bytes = struct.pack("<6f", 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)
        idx_bytes = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"
        png_pad = b"\x00" * ((4 - (len(png_bytes) % 4)) % 4)
        bin_blob = pos_bytes + nrm_bytes + uv_bytes + idx_bytes + png_bytes + png_pad
        prims = [
            {"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "indices": 3, "material": mi}
            for mi in range(len(materials))
        ]
        gltf = {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": out_path.stem, "mesh": 0}],
            "meshes": [{"name": "Mesh", "primitives": prims}],
            "materials": materials,
            "textures": [{"source": 0}],
            "images": [{"mimeType": "image/png", "bufferView": 4}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes)},
                {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(nrm_bytes)},
                {"buffer": 0, "byteOffset": len(pos_bytes) + len(nrm_bytes), "byteLength": len(uv_bytes)},
                {"buffer": 0, "byteOffset": len(pos_bytes) + len(nrm_bytes) + len(uv_bytes), "byteLength": 6},
                {"buffer": 0, "byteOffset": len(pos_bytes) + len(nrm_bytes) + len(uv_bytes) + len(idx_bytes), "byteLength": len(png_bytes)},
            ],
            "buffers": [{"byteLength": len(bin_blob)}],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
                {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
                {"bufferView": 2, "componentType": 5126, "count": 3, "type": "VEC2"},
                {"bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR"},
            ],
        }
        jbytes = json.dumps(gltf).encode("utf-8")
        jpad = b" " * ((4 - (len(jbytes) % 4)) % 4)
        jchunk = jbytes + jpad
        total = 12 + 8 + len(jchunk) + 8 + len(bin_blob)
        hdr = struct.pack("<3I", 0x46546C67, 2, total)
        ch0 = struct.pack("<2I", len(jchunk), 0x4E4F534A) + jchunk
        ch1 = struct.pack("<2I", len(bin_blob), 0x004E4942) + bin_blob
        out_path.write_bytes(hdr + ch0 + ch1)
        return out_path

    @unittest.skipIf(viewer3d is None or np is None, "viewer3d/numpy dependencies not installed")
    def test_character_emissive_guard_in_viewer3d_and_blender_convert(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            mat_dir = td_p / "Material"
            mat_dir.mkdir()
            (mat_dir / "MAT_Anbi_Hair.json").write_text(json.dumps({
                "m_Shader": {"Name": "miHoYo/Character/NapAvatarStandard"},
                "m_SavedProperties": {
                    "m_Floats": {"_Emission": 0.0},
                    "m_Colors": {"_EmissionColor": {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}},
                    "m_TexEnvs": {},
                },
            }))
            (mat_dir / "MAT_Anbi_Weapon_Fire.json").write_text(json.dumps({
                "m_Shader": {"Name": "miHoYo/Character/NapAvatarStandard"},
                "m_SavedProperties": {
                    "m_Floats": {"_Emission": 1.0},
                    "m_Colors": {"_EmissionColor": {"r": 1.5, "g": 1.5, "b": 1.5, "a": 1.0}},
                    "m_TexEnvs": {},
                },
            }))
            char_glb = self._build_minimal_emissive_glb(
                td_p / "Avatar_Test_Anbi.glb",
                [
                    {
                        "name": "MAT_Anbi_Hair.001",
                        "emissiveFactor": [1, 1, 1],
                        "emissiveTexture": {"index": 0},
                        "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
                    },
                    {
                        "name": "MAT_Anbi_Weapon_Fire.001",
                        "emissiveFactor": [1, 1, 1],
                        "emissiveTexture": {"index": 0},
                        "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
                    },
                ],
            )
            char_scene = viewer3d.load_glb_scene(char_glb)
            self.assertEqual(len(char_scene.submeshes), 2)
            for sm in char_scene.submeshes:
                self.assertEqual(sm.emissive_factor, (0.0, 0.0, 0.0))
                self.assertFalse(sm.emissive_use_base)

            stage_dir = td_p / "Stage_Dir"
            stage_dir.mkdir()
            stage_glb = self._build_minimal_emissive_glb(
                stage_dir / "Stage_NeonTest.glb",
                [
                    {
                        "name": "MAT_Neon_Sign",
                        "emissiveFactor": [1, 1, 1],
                        "emissiveTexture": {"index": 0},
                        "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
                    },
                ],
            )
            stage_scene = viewer3d.load_glb_scene(stage_glb)
            self.assertEqual(len(stage_scene.submeshes), 1)
            self.assertTrue(stage_scene.submeshes[0].emissive_use_base)
            self.assertEqual(stage_scene.submeshes[0].emissive_factor, (1.0, 1.0, 1.0))

        bc_path = pathlib.Path(__file__).resolve().parents[1] / "openzenless" / "blender_convert.py"
        bc_src = bc_path.read_text(encoding="utf-8")
        ast.parse(bc_src, filename=str(bc_path))
        self.assertIn("_em_enabled", bc_src)
        self.assertIn("_is_char_sh", bc_src)


if __name__ == "__main__":
    unittest.main()
