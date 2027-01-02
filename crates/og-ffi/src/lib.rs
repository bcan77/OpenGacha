//! Zero-overhead C-ABI shared library (`cdylib`) exposing `og-core` in-process to Python `ctypes`.

use std::collections::BTreeMap;
use std::ffi::c_void;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::Path;
use std::ptr;
use std::slice;

use og_core::anim_parse::parse_unity_anim_file;
use og_core::audio_map::{load_ozam, AudioMap};
use og_core::glb_loader::decode_glb_to_scene;
use og_core::hash::{wwise_fnv1_32, wwise_fnv1_64, xxh64};
use og_core::obj_loader::{decode_obj_to_bytes, ObjDecodeMode};
use og_core::sophon::decode_sophon_manifest;
use og_core::textmap::parse_zzz_flatbuffer_textmap;
use og_core::viewer_skin::{
    apply_morph_targets, build_gpu_bone_palette, eval_skeleton_frame, skin_mesh_2bone_legacy,
    skin_mesh_kbone, SkeletonEvalParams,
};
use serde_json::{json, Value};

#[inline]
unsafe fn slice_from_raw<'a, T>(ptr: *const T, len: usize) -> Option<&'a [T]> {
    if len == 0 {
        Some(&[])
    } else if ptr.is_null() {
        None
    } else {
        Some(slice::from_raw_parts(ptr, len))
    }
}

#[inline]
unsafe fn slice_from_raw_mut<'a, T>(ptr: *mut T, len: usize) -> Option<&'a mut [T]> {
    if len == 0 {
        Some(&mut [])
    } else if ptr.is_null() {
        None
    } else {
        Some(slice::from_raw_parts_mut(ptr, len))
    }
}

#[inline]
unsafe fn str_from_raw<'a>(ptr: *const u8, len: usize) -> Option<&'a str> {
    let bytes = slice_from_raw(ptr, len)?;
    std::str::from_utf8(bytes).ok()
}

#[inline]
unsafe fn write_out_buf(data: Vec<u8>, out_ptr: *mut *mut u8, out_len: *mut usize) -> i32 {
    if out_ptr.is_null() || out_len.is_null() {
        return -1;
    }
    let boxed = data.into_boxed_slice();
    let len = boxed.len();
    let ptr = Box::into_raw(boxed) as *mut u8;
    *out_ptr = ptr;
    *out_len = len;
    0
}

#[no_mangle]
pub extern "C" fn og_ffi_version() -> u32 {
    1
}

#[no_mangle]
pub unsafe extern "C" fn og_free_buf(ptr: *mut u8, len: usize) {
    if !ptr.is_null() && len > 0 {
        let _ = catch_unwind(AssertUnwindSafe(|| {
            drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(ptr, len)));
        }));
    }
}

#[no_mangle]
pub unsafe extern "C" fn og_xxh64(data: *const u8, len: usize, seed: u64) -> u64 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(bytes) = slice_from_raw(data, len) else {
            return 0;
        };
        xxh64(bytes, seed)
    }))
    .unwrap_or(0)
}

#[no_mangle]
pub unsafe extern "C" fn og_wwise_fnv1_64(data: *const u8, len: usize) -> u64 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(s) = str_from_raw(data, len) else {
            return 0;
        };
        wwise_fnv1_64(s)
    }))
    .unwrap_or(0)
}

#[no_mangle]
pub unsafe extern "C" fn og_wwise_fnv1_32(data: *const u8, len: usize) -> u32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(s) = str_from_raw(data, len) else {
            return 0;
        };
        wwise_fnv1_32(s)
    }))
    .unwrap_or(0)
}

#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn og_eval_skeleton_frame(
    n_bones: usize,
    parents: *const i32,
    is_primary_tree: *const u8,
    u_rest: *const f32,
    u_rest_local: *const f32,
    inv_u_rest: *const f32,
    pos_time_off: *const u32,
    pos_time_len: *const u32,
    pos_val_off: *const u32,
    rot_time_off: *const u32,
    rot_time_len: *const u32,
    rot_val_off: *const u32,
    scl_time_off: *const u32,
    scl_time_len: *const u32,
    scl_val_off: *const u32,
    bone_eval_t: *const f32,
    bone_rm_mode: *const u8,
    bone_y_off: *const f32,
    bone_x_off: *const f32,
    bone_z_off: *const f32,
    all_times: *const f32,
    all_times_len: usize,
    all_vec3: *const f32,
    all_vec3_len: usize,
    all_quat: *const f32,
    all_quat_len: usize,
    pos_scale: f32,
    rm_on: u8,
    display_scale: f32,
    primary_bones: *const i32,
    primary_bones_len: usize,
    out_worlds: *mut f32,
    out_delta_mats: *mut f32,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(parents_s) = slice_from_raw(parents, n_bones) else { return -1 };
        let Some(prim_tree_s) = slice_from_raw(is_primary_tree, n_bones) else { return -1 };
        let Some(u_rest_s) = slice_from_raw(u_rest, n_bones * 16) else { return -1 };
        let Some(u_rest_local_s) = slice_from_raw(u_rest_local, n_bones * 16) else { return -1 };
        let Some(inv_u_rest_s) = slice_from_raw(inv_u_rest, n_bones * 16) else { return -1 };
        let Some(pto) = slice_from_raw(pos_time_off, n_bones) else { return -1 };
        let Some(ptl) = slice_from_raw(pos_time_len, n_bones) else { return -1 };
        let Some(pvo) = slice_from_raw(pos_val_off, n_bones) else { return -1 };
        let Some(rto) = slice_from_raw(rot_time_off, n_bones) else { return -1 };
        let Some(rtl) = slice_from_raw(rot_time_len, n_bones) else { return -1 };
        let Some(rvo) = slice_from_raw(rot_val_off, n_bones) else { return -1 };
        let Some(sto) = slice_from_raw(scl_time_off, n_bones) else { return -1 };
        let Some(stl) = slice_from_raw(scl_time_len, n_bones) else { return -1 };
        let Some(svo) = slice_from_raw(scl_val_off, n_bones) else { return -1 };
        let Some(bet) = slice_from_raw(bone_eval_t, n_bones) else { return -1 };
        let Some(brm) = slice_from_raw(bone_rm_mode, n_bones) else { return -1 };
        let Some(byo) = slice_from_raw(bone_y_off, n_bones) else { return -1 };
        let Some(bxo) = slice_from_raw(bone_x_off, n_bones) else { return -1 };
        let Some(bzo) = slice_from_raw(bone_z_off, n_bones) else { return -1 };
        let Some(times_s) = slice_from_raw(all_times, all_times_len) else { return -1 };
        let Some(vec3_s) = slice_from_raw(all_vec3, all_vec3_len) else { return -1 };
        let Some(quat_s) = slice_from_raw(all_quat, all_quat_len) else { return -1 };
        let Some(p_bones) = slice_from_raw(primary_bones, primary_bones_len) else { return -1 };
        let Some(ow) = slice_from_raw_mut(out_worlds, n_bones * 16) else { return -1 };
        let Some(od) = slice_from_raw_mut(out_delta_mats, n_bones * 16) else { return -1 };

        let params = SkeletonEvalParams {
            n_bones,
            parents: parents_s,
            is_primary_tree: prim_tree_s,
            u_rest: u_rest_s,
            u_rest_local: u_rest_local_s,
            inv_u_rest: inv_u_rest_s,
            pos_time_off: pto,
            pos_time_len: ptl,
            pos_val_off: pvo,
            rot_time_off: rto,
            rot_time_len: rtl,
            rot_val_off: rvo,
            scl_time_off: sto,
            scl_time_len: stl,
            scl_val_off: svo,
            bone_eval_t: bet,
            bone_rm_mode: brm,
            bone_y_off: byo,
            bone_x_off: bxo,
            bone_z_off: bzo,
            all_times: times_s,
            all_vec3: vec3_s,
            all_quat: quat_s,
            pos_scale,
            rm_on: rm_on != 0,
            display_scale,
            primary_bones: p_bones,
        };
        if eval_skeleton_frame(&params, ow, od) { 0 } else { -2 }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn og_build_gpu_bone_palette(
    delta_mats: *const f32,
    n_bones: usize,
    skin_jbones: *const i32,
    skin_jbones_len: usize,
    skin_rest_mats: *const f32,
    skin_offsets: *const u32,
    skin_counts: *const u32,
    n_skins: usize,
    ident_row: i32,
    out_palette: *mut f32,
    palette_rows: usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(dm) = slice_from_raw(delta_mats, n_bones * 16) else { return -1 };
        let Some(jb) = slice_from_raw(skin_jbones, skin_jbones_len) else { return -1 };
        let Some(rm) = slice_from_raw(skin_rest_mats, skin_jbones_len * 16) else { return -1 };
        let Some(so) = slice_from_raw(skin_offsets, n_skins) else { return -1 };
        let Some(sc) = slice_from_raw(skin_counts, n_skins) else { return -1 };
        let Some(op) = slice_from_raw_mut(out_palette, palette_rows * 16) else { return -1 };
        if build_gpu_bone_palette(dm, n_bones, jb, rm, so, sc, ident_row, op, palette_rows) {
            0
        } else {
            -2
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn og_skin_mesh_kbone(
    bind_pos: *const f32,
    bind_nrm: *const f32,
    joints: *const i32,
    weights: *const f32,
    n_verts: usize,
    k_infl: usize,
    skin_mats: *const f32,
    n_skin_mats: usize,
    out_pos: *mut f32,
    out_nrm: *mut f32,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(bp) = slice_from_raw(bind_pos, n_verts * 3) else { return -1 };
        let Some(bn) = slice_from_raw(bind_nrm, n_verts * 3) else { return -1 };
        let Some(j) = slice_from_raw(joints, n_verts * k_infl) else { return -1 };
        let Some(w) = slice_from_raw(weights, n_verts * k_infl) else { return -1 };
        let Some(sm) = slice_from_raw(skin_mats, n_skin_mats * 16) else { return -1 };
        let Some(op) = slice_from_raw_mut(out_pos, n_verts * 3) else { return -1 };
        let Some(on) = slice_from_raw_mut(out_nrm, n_verts * 3) else { return -1 };
        if skin_mesh_kbone(bp, bn, j, w, n_verts, k_infl, sm, n_skin_mats, op, on) { 0 } else { -2 }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn og_skin_mesh_2bone_legacy(
    rest_pos: *const f32,
    rest_nrm: *const f32,
    bi0: *const i32,
    bi1: *const i32,
    w0: *const f32,
    w1: *const f32,
    n_verts: usize,
    delta_mats: *const f32,
    n_bones: usize,
    out_pos: *mut f32,
    out_nrm: *mut f32,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(rp) = slice_from_raw(rest_pos, n_verts * 3) else { return -1 };
        let Some(rn) = slice_from_raw(rest_nrm, n_verts * 3) else { return -1 };
        let Some(b0) = slice_from_raw(bi0, n_verts) else { return -1 };
        let Some(b1) = slice_from_raw(bi1, n_verts) else { return -1 };
        let Some(ww0) = slice_from_raw(w0, n_verts) else { return -1 };
        let Some(ww1) = slice_from_raw(w1, n_verts) else { return -1 };
        let Some(dm) = slice_from_raw(delta_mats, n_bones * 16) else { return -1 };
        let Some(op) = slice_from_raw_mut(out_pos, n_verts * 3) else { return -1 };
        let Some(on) = slice_from_raw_mut(out_nrm, n_verts * 3) else { return -1 };
        if skin_mesh_2bone_legacy(rp, rn, b0, b1, ww0, ww1, n_verts, dm, n_bones, op, on) { 0 } else { -2 }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn og_apply_morph_targets(
    bind_pos: *const f32,
    target_deltas: *const f32,
    target_weights: *const f32,
    n_targets: usize,
    n_verts: usize,
    out_pos: *mut f32,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let stride = n_verts * 3;
        let Some(bp) = slice_from_raw(bind_pos, stride) else { return -1 };
        let Some(td) = slice_from_raw(target_deltas, n_targets * stride) else { return -1 };
        let Some(tw) = slice_from_raw(target_weights, n_targets) else { return -1 };
        let Some(op) = slice_from_raw_mut(out_pos, stride) else { return -1 };
        if apply_morph_targets(bp, td, tw, n_targets, n_verts, op) { 0 } else { -2 }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_parse_unity_anim_file(
    path: *const u8,
    path_len: usize,
    max_keys: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else { return -1 };
        let parsed = match parse_unity_anim_file(Path::new(pstr), max_keys) {
            Ok(v) => v,
            Err(_) => return -2,
        };
        let mut buf = Vec::with_capacity(64 * 1024);
        if parsed.write_oganim(&mut buf).is_err() {
            return -3;
        }
        write_out_buf(buf, out_ptr, out_len)
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_decode_obj_file(
    path: *const u8,
    path_len: usize,
    mode_vfx: u8,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else { return -1 };
        let mode = if mode_vfx != 0 { ObjDecodeMode::Vfx } else { ObjDecodeMode::Scene };
        match decode_obj_to_bytes(Path::new(pstr), mode) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -2,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_decode_glb_file(
    path: *const u8,
    path_len: usize,
    max_tex_dim: u32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else { return -1 };
        let scene = match decode_glb_to_scene(Path::new(pstr), max_tex_dim) {
            Ok(v) => v,
            Err(_) => return -2,
        };
        let mut buf = Vec::with_capacity(256 * 1024);
        if scene.write_ogscene(&mut buf).is_err() {
            return -3;
        }
        write_out_buf(buf, out_ptr, out_len)
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_parse_textmap_bytes(
    data: *const u8,
    len: usize,
    limit: u32,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(bytes) = slice_from_raw(data, len) else { return -1 };
        let entries = parse_zzz_flatbuffer_textmap(bytes, limit as usize);
        let mut map = BTreeMap::new();
        for (k, v) in entries {
            map.insert(k, v);
        }
        match serde_json::to_vec(&map) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -2,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_decode_sophon_manifest(
    data: *const u8,
    len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(bytes) = slice_from_raw(data, len) else { return -1 };
        let assets = match decode_sophon_manifest(bytes) {
            Ok(v) => v,
            Err(_) => return -2,
        };
        match serde_json::to_vec(&assets) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -3,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_ozam_open(path: *const u8, path_len: usize) -> *mut c_void {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else {
            return std::ptr::null_mut();
        };
        match load_ozam(Path::new(pstr)) {
            Ok(amap) => Box::into_raw(Box::new(amap)) as *mut c_void,
            Err(_) => std::ptr::null_mut(),
        }
    }))
    .unwrap_or(std::ptr::null_mut())
}

#[no_mangle]
pub unsafe extern "C" fn og_ozam_close(handle: *mut c_void) {
    if !handle.is_null() {
        let _ = catch_unwind(AssertUnwindSafe(|| {
            drop(Box::from_raw(handle as *mut AudioMap));
        }));
    }
}

#[no_mangle]
pub unsafe extern "C" fn og_ozam_lookup_key(
    handle: *const c_void,
    key: *const u8,
    key_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if handle.is_null() {
            return -1;
        }
        let Some(kstr) = str_from_raw(key, key_len) else { return -1 };
        let amap = &*(handle as *const AudioMap);
        match amap.get_key(kstr) {
            Some((rel, lang)) => {
                let mut payload = Vec::with_capacity(rel.len() + 1 + lang.len());
                payload.extend_from_slice(rel.as_bytes());
                payload.push(0);
                payload.extend_from_slice(lang.as_bytes());
                let rc = write_out_buf(payload, out_ptr, out_len);
                if rc == 0 { 1 } else { rc }
            }
            None => 0,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_ozam_stats_json(
    handle: *const c_void,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if handle.is_null() {
            return -1;
        }
        let amap = &*(handle as *const AudioMap);
        let obj = json!({
            "source_format": amap.source_format,
            "path_count": amap.paths.len(),
            "ext_key_count": amap.ext_keys.len(),
            "wem_key_count": amap.wem_keys.len(),
            "languages": amap.languages,
            "meta": amap.meta,
        });
        match serde_json::to_vec(&obj) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -2,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_ozam_dump_binary(
    handle: *const c_void,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if handle.is_null() {
            return -1;
        }
        let amap = &*(handle as *const AudioMap);
        let paths_blob = amap.paths.join("\n").into_bytes();
        let wem_val: Value = serde_json::to_value(&amap.wem_keys).unwrap_or(Value::Object(Default::default()));
        let wem_blob = serde_json::to_vec(&wem_val).unwrap_or_else(|_| b"{}".to_vec());
        let mut buf = Vec::with_capacity(12 + paths_blob.len() + amap.ext_keys.len() * 13 + wem_blob.len());
        buf.extend_from_slice(&(paths_blob.len() as u32).to_le_bytes());
        buf.extend_from_slice(&paths_blob);
        buf.extend_from_slice(&(amap.ext_keys.len() as u32).to_le_bytes());
        for (&h, &(p_idx, l_idx)) in &amap.ext_keys {
            buf.extend_from_slice(&h.to_le_bytes());
            buf.extend_from_slice(&p_idx.to_le_bytes());
            buf.push(l_idx);
        }
        buf.extend_from_slice(&(wem_blob.len() as u32).to_le_bytes());
        buf.extend_from_slice(&wem_blob);
        write_out_buf(buf, out_ptr, out_len)
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_load_game_materials(
    model_dir: *const u8,
    model_dir_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(model_dir, model_dir_len) else { return -1 };
        let mats = match og_core::materials::load_game_materials(Path::new(pstr)) {
            Ok(v) => v,
            Err(_) => return -2,
        };
        match serde_json::to_vec(&mats) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -3,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_resolve_material_textures(
    dest_dir: *const u8,
    dest_dir_len: usize,
    tex_pathid_json: *const u8,
    tex_pathid_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(dstr) = str_from_raw(dest_dir, dest_dir_len) else { return -1 };
        let Some(tstr) = str_from_raw(tex_pathid_json, tex_pathid_len) else { return -1 };
        let res = match og_core::materials::resolve_material_textures(Path::new(dstr), Path::new(tstr)) {
            Ok(v) => v,
            Err(_) => return -2,
        };
        match serde_json::to_vec(&res) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -3,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_scan_blocks_prio(
    game_root: *const u8,
    game_root_len: usize,
    files_root: *const u8,
    files_root_len: usize,
    blk_dirs_json: *const u8,
    blk_dirs_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(gr) = str_from_raw(game_root, game_root_len) else { return -1 };
        let Some(fr) = str_from_raw(files_root, files_root_len) else { return -1 };
        let Some(bd_raw) = str_from_raw(blk_dirs_json, blk_dirs_len) else { return -1 };
        let blk_dirs: Vec<std::path::PathBuf> = match serde_json::from_str::<Vec<String>>(bd_raw) {
            Ok(v) => v.into_iter().map(std::path::PathBuf::from).collect(),
            Err(_) => return -2,
        };
        let res = match og_core::fs_scan::collect_ordered_blks_with_prio(Path::new(gr), Path::new(fr), &blk_dirs) {
            Ok(v) => v,
            Err(_) => return -3,
        };
        match serde_json::to_vec(&res) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -4,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_dir_sizes(
    paths_json: *const u8,
    paths_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(raw) = str_from_raw(paths_json, paths_len) else { return -1 };
        let paths: Vec<std::path::PathBuf> = match serde_json::from_str::<Vec<String>>(raw) {
            Ok(v) => v.into_iter().map(std::path::PathBuf::from).collect(),
            Err(_) => return -2,
        };
        let stats = og_core::fs_scan::dir_stats_parallel(&paths);
        match serde_json::to_vec(&stats) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -3,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_catalog_dispatch(
    op: *const u8,
    op_len: usize,
    payload: *const u8,
    payload_len: usize,
    tmn_path: *const u8,
    tmn_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(op_s) = str_from_raw(op, op_len) else { return -1 };
        let Some(pl_s) = str_from_raw(payload, payload_len) else { return -1 };
        let val: Value = match serde_json::from_str(pl_s) {
            Ok(v) => v,
            Err(_) => return -2,
        };
        let tmn_opt = if tmn_len > 0 && !tmn_path.is_null() {
            str_from_raw(tmn_path, tmn_len).map(Path::new)
        } else {
            None
        };
        let out = match og_core::games::zzz::catalog::dispatch_catalog_op(op_s, &val, tmn_opt) {
            Ok(v) => v,
            Err(_) => return -3,
        };
        match serde_json::to_vec(&out) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -4,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_search_textmap_json(
    kv_json: *const u8,
    kv_len: usize,
    query: *const u8,
    query_len: usize,
    mode: *const u8,
    mode_len: usize,
    limit: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(kv_s) = str_from_raw(kv_json, kv_len) else { return -1 };
        let Some(q_s) = str_from_raw(query, query_len) else { return -1 };
        let Some(m_s) = str_from_raw(mode, mode_len) else { return -1 };
        let entries: Vec<(String, String)> = match serde_json::from_str::<Value>(kv_s) {
            Ok(Value::Object(m)) => m
                .into_iter()
                .map(|(k, v)| (k, v.as_str().map(str::to_string).unwrap_or_else(|| v.to_string())))
                .collect(),
            _ => return -2,
        };
        let rows = og_core::textmap::search_textmap_entries(&entries, q_s, m_s, limit);
        match serde_json::to_vec(&rows) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -3,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_sha256_file(
    path: *const u8,
    path_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else { return -1 };
        match og_core::app_utils::sha256_file(Path::new(pstr)) {
            Ok(hex) => write_out_buf(hex.into_bytes(), out_ptr, out_len),
            Err(_) => -2,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_sanitize_text(
    text: *const u8,
    text_len: usize,
    home: *const u8,
    home_len: usize,
    user: *const u8,
    user_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(ts) = str_from_raw(text, text_len) else { return -1 };
        let Some(hs) = str_from_raw(home, home_len) else { return -1 };
        let Some(us) = str_from_raw(user, user_len) else { return -1 };
        let clean = og_core::app_utils::sanitize_text(ts, hs, us);
        write_out_buf(clean.into_bytes(), out_ptr, out_len)
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_parse_akpk_file(
    path: *const u8,
    path_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else { return -1 };
        let ak = match og_core::containers::parse_akpk(Path::new(pstr)) {
            Ok(v) => v,
            Err(_) => return -2,
        };
        let entries: Vec<_> = ak
            .entries
            .iter()
            .map(|e| {
                json!({
                    "type": e.kind.as_type_str(),
                    "name": e.name,
                    "id": e.id.to_string(),
                    "offset": e.offset,
                    "size": e.size,
                    "lang_id": e.lang_id,
                })
            })
            .collect();
        let obj = json!({
            "header_size": ak.header_size,
            "version": ak.version,
            "lang_map_size": ak.lang_map_size,
            "bnk_table_size": ak.bnk_table_size,
            "wem_table_size": ak.wem_table_size,
            "ext_table_size": ak.ext_table_size,
            "entries": entries,
        });
        match serde_json::to_vec(&obj) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -3,
        }
    }))
    .unwrap_or(-99)
}

// ---------- Phase 21: Zero-Subprocess In-Process Endfield, HSR & Wwise FFI ----------

#[no_mangle]
pub unsafe extern "C" fn og_endfield_open(
    root: *const u8,
    root_len: usize,
) -> *mut std::ffi::c_void {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(rstr) = str_from_raw(root, root_len) else {
            return ptr::null_mut();
        };
        let sess = match og_core::games::endfield::portrait::EndfieldVfsSession::open(Path::new(rstr))
        {
            Ok(s) => s,
            Err(_) => return ptr::null_mut(),
        };
        Box::into_raw(Box::new(sess)) as *mut std::ffi::c_void
    }))
    .unwrap_or(ptr::null_mut())
}

#[no_mangle]
pub unsafe extern "C" fn og_endfield_close(handle: *mut std::ffi::c_void) {
    if !handle.is_null() {
        let _ = catch_unwind(AssertUnwindSafe(|| {
            drop(Box::from_raw(
                handle as *mut og_core::games::endfield::portrait::EndfieldVfsSession,
            ));
        }));
    }
}

#[no_mangle]
pub unsafe extern "C" fn og_endfield_extract_portrait(
    handle: *mut std::ffi::c_void,
    bundle: *const u8,
    bundle_len: usize,
    name: *const u8,
    name_len: usize,
    out_path: *const u8,
    out_path_len: usize,
) -> i32 {
    if handle.is_null() {
        return -1;
    }
    catch_unwind(AssertUnwindSafe(|| {
        let sess = &*(handle as *const og_core::games::endfield::portrait::EndfieldVfsSession);
        let Some(bstr) = str_from_raw(bundle, bundle_len) else {
            return -1;
        };
        let Some(ostr) = str_from_raw(out_path, out_path_len) else {
            return -1;
        };
        let pname = if name.is_null() || name_len == 0 {
            None
        } else {
            str_from_raw(name, name_len)
        };
        match sess.extract_portrait(bstr, pname, Path::new(ostr)) {
            Ok(true) => 1,
            Ok(false) => 0,
            Err(_) => -2,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_hsr_classify_path(
    path: *const u8,
    path_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else {
            return -1;
        };
        let (cat, gkey, disp, meta) =
            og_core::games::hsr::map::classify_hsr_path_detailed(pstr);
        let stage_meta = meta.map(|m| {
            json!({
                "world_id": m.world_id,
                "world_label": m.world_label,
                "world_order": m.world_order,
                "zone_id": m.zone_id,
                "map_kind": m.map_kind,
                "curated": m.curated,
                "filter": m.filter,
            })
        });
        let obj = json!({
            "category": cat,
            "group_key": gkey,
            "display_name": disp,
            "stage_meta": stage_meta,
        });
        match serde_json::to_vec(&obj) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -3,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_parse_bnk_file(
    path: *const u8,
    path_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(pstr) = str_from_raw(path, path_len) else {
            return -1;
        };
        let raw = match std::fs::read(Path::new(pstr)) {
            Ok(b) => b,
            Err(_) => return -2,
        };
        let parsed = match og_core::containers::parse_bnk(&raw) {
            Ok(v) => v,
            Err(_) => return -3,
        };
        let entries: Vec<_> = parsed
            .entries
            .iter()
            .map(|e| {
                json!({
                    "type": "Wwise BNK WEM",
                    "name": e.name,
                    "id": e.id.to_string(),
                    "offset": e.offset,
                    "size": e.size,
                    "lang_id": 0,
                })
            })
            .collect();
        let obj = json!({
            "version": parsed.version,
            "bank_id": parsed.bank_id,
            "chunks": parsed.chunks,
            "entries": entries,
        });
        match serde_json::to_vec(&obj) {
            Ok(buf) => write_out_buf(buf, out_ptr, out_len),
            Err(_) => -4,
        }
    }))
    .unwrap_or(-99)
}

#[no_mangle]
pub unsafe extern "C" fn og_decode_wem_bytes(
    data: *const u8,
    data_len: usize,
    out_ptr: *mut *mut u8,
    out_len: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(slice) = slice_from_raw(data, data_len) else {
            return -1;
        };
        match og_core::audio_decode::decode_wem_to_wav(slice) {
            Ok(wav) => write_out_buf(wav, out_ptr, out_len),
            Err(_) => -2,
        }
    }))
    .unwrap_or(-99)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn phase21_hsr_classify_and_invalid_endfield_handle() {
        let sample = b"assets/asbres/characters/avatar/firefly/avatar_00/foo.prefab";
        let mut out_p: *mut u8 = ptr::null_mut();
        let mut out_l: usize = 0;
        let rc = unsafe { og_hsr_classify_path(sample.as_ptr(), sample.len(), &mut out_p, &mut out_l) };
        assert_eq!(rc, 0);
        let bytes = unsafe { std::slice::from_raw_parts(out_p, out_l).to_vec() };
        unsafe { og_free_buf(out_p, out_l) };
        let val: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
        assert_eq!(val["category"], "Characters");
        assert_eq!(val["display_name"], "Firefly");

        let bad_root = b"/nonexistent_endfield_root_xyz";
        let h = unsafe { og_endfield_open(bad_root.as_ptr(), bad_root.len()) };
        assert!(h.is_null());
        unsafe { og_endfield_close(h) };
    }

    #[test]
    fn phase21_parse_bnk_and_decode_wem_errors_safely() {
        let mut out_p: *mut u8 = ptr::null_mut();
        let mut out_l: usize = 0;
        let bad_path = b"/nonexistent_file_xyz.bnk";
        assert_eq!(
            unsafe { og_parse_bnk_file(bad_path.as_ptr(), bad_path.len(), &mut out_p, &mut out_l) },
            -2
        );
        let bad_wem = b"NOT_A_WEM";
        assert_eq!(
            unsafe { og_decode_wem_bytes(bad_wem.as_ptr(), bad_wem.len(), &mut out_p, &mut out_l) },
            -2
        );
    }

    #[test]
    fn phase21_decode_pcm16_wem_bytes_roundtrip() {
        // Minimal valid RIFF/WAVE PCM16 mono 8kHz WEM (4 samples)
        let mut wem = Vec::new();
        let pcm = [0i16, 1000, -1000, 0];
        let data_sz = (pcm.len() * 2) as u32;
        wem.extend_from_slice(b"RIFF");
        wem.extend_from_slice(&(36u32 + data_sz).to_le_bytes());
        wem.extend_from_slice(b"WAVEfmt ");
        wem.extend_from_slice(&16u32.to_le_bytes());
        wem.extend_from_slice(&1u16.to_le_bytes()); // PCM
        wem.extend_from_slice(&1u16.to_le_bytes()); // mono
        wem.extend_from_slice(&8000u32.to_le_bytes());
        wem.extend_from_slice(&16000u32.to_le_bytes());
        wem.extend_from_slice(&2u16.to_le_bytes());
        wem.extend_from_slice(&16u16.to_le_bytes());
        wem.extend_from_slice(b"data");
        wem.extend_from_slice(&data_sz.to_le_bytes());
        for s in pcm {
            wem.extend_from_slice(&s.to_le_bytes());
        }
        let mut out_p: *mut u8 = ptr::null_mut();
        let mut out_l: usize = 0;
        let rc = unsafe { og_decode_wem_bytes(wem.as_ptr(), wem.len(), &mut out_p, &mut out_l) };
        assert_eq!(rc, 0);
        assert!(out_l >= 44 + data_sz as usize);
        let head = unsafe { std::slice::from_raw_parts(out_p, 4) };
        assert_eq!(head, b"RIFF");
        unsafe { og_free_buf(out_p, out_l) };
    }
}
