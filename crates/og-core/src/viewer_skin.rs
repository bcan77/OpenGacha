//! Pure-Rust skeletal animation evaluation, GPU bone palette packing, CPU skinning, and morph target blending.
//!
//! Designed for zero-allocation in-process calls via `og-ffi` (60 FPS viewport) as well as CLI/unit parity tests.

use rayon::prelude::*;

#[inline]
pub fn mat4_identity() -> [f32; 16] {
    [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
}

#[inline]
pub fn mat4_mul(a: &[f32; 16], b: &[f32; 16]) -> [f32; 16] {
    let mut out = [0.0f32; 16];
    for r in 0..4 {
        let ar = r * 4;
        let a0 = a[ar];
        let a1 = a[ar + 1];
        let a2 = a[ar + 2];
        let a3 = a[ar + 3];
        out[ar] = a0 * b[0] + a1 * b[4] + a2 * b[8] + a3 * b[12];
        out[ar + 1] = a0 * b[1] + a1 * b[5] + a2 * b[9] + a3 * b[13];
        out[ar + 2] = a0 * b[2] + a1 * b[6] + a2 * b[10] + a3 * b[14];
        out[ar + 3] = a0 * b[3] + a1 * b[7] + a2 * b[11] + a3 * b[15];
    }
    out
}

#[inline]
pub fn mat4_transpose(m: &[f32; 16]) -> [f32; 16] {
    [
        m[0], m[4], m[8], m[12],
        m[1], m[5], m[9], m[13],
        m[2], m[6], m[10], m[14],
        m[3], m[7], m[11], m[15],
    ]
}

#[inline]
fn load_mat4(slice: &[f32], index: usize) -> [f32; 16] {
    let base = index * 16;
    let mut m = [0.0f32; 16];
    m.copy_from_slice(&slice[base..base + 16]);
    m
}

#[inline]
fn store_mat4(slice: &mut [f32], index: usize, m: &[f32; 16]) {
    let base = index * 16;
    slice[base..base + 16].copy_from_slice(m);
}

/// Evaluate a piecewise-linear scalar curve (`openzenless/viewer3d.py::_eval_scalar_curve`).
#[inline]
pub fn eval_scalar_curve(times: &[f32], vals: &[f32], t: f32) -> f32 {
    if times.is_empty() || vals.is_empty() {
        return 0.0;
    }
    if times.len() == 1 || t <= times[0] {
        return vals[0];
    }
    let last = times.len() - 1;
    if t >= times[last] {
        return vals[last.min(vals.len() - 1)];
    }
    let pp = times.partition_point(|&x| x <= t);
    let idx = pp.saturating_sub(1).min(times.len() - 2);
    let dt = times[idx + 1] - times[idx];
    let a = if dt > 1e-6 { (t - times[idx]) / dt } else { 0.0 };
    vals[idx] * (1.0 - a) + vals[idx + 1] * a
}

/// Evaluate a piecewise-linear vec3 curve (`vals` flat `N * 3`).
#[inline]
pub fn eval_vec3_curve(times: &[f32], vals: &[f32], t: f32) -> [f32; 3] {
    if times.is_empty() || vals.len() < 3 {
        return [0.0, 0.0, 0.0];
    }
    if times.len() == 1 || t <= times[0] {
        return [vals[0], vals[1], vals[2]];
    }
    let last = times.len() - 1;
    if t >= times[last] {
        let o = last * 3;
        return [vals[o], vals[o + 1], vals[o + 2]];
    }
    let pp = times.partition_point(|&x| x <= t);
    let idx = pp.saturating_sub(1).min(times.len() - 2);
    let dt = times[idx + 1] - times[idx];
    let a = if dt > 1e-6 { (t - times[idx]) / dt } else { 0.0 };
    let b0 = idx * 3;
    let b1 = (idx + 1) * 3;
    let ia = 1.0 - a;
    [
        vals[b0] * ia + vals[b1] * a,
        vals[b0 + 1] * ia + vals[b1 + 1] * a,
        vals[b0 + 2] * ia + vals[b1 + 2] * a,
    ]
}

/// Evaluate a quaternion curve with shortest-path slerp (`vals` flat `N * 4`, `[x, y, z, w]`).
#[inline]
pub fn eval_quat_curve(times: &[f32], vals: &[f32], t: f32) -> [f32; 4] {
    if times.is_empty() || vals.len() < 4 {
        return [0.0, 0.0, 0.0, 1.0];
    }
    let mut q = if times.len() == 1 || t <= times[0] {
        [vals[0], vals[1], vals[2], vals[3]]
    } else if t >= times[times.len() - 1] {
        let o = (times.len() - 1) * 4;
        [vals[o], vals[o + 1], vals[o + 2], vals[o + 3]]
    } else {
        let pp = times.partition_point(|&x| x <= t);
        let idx = pp.saturating_sub(1).min(times.len() - 2);
        let dt = times[idx + 1] - times[idx];
        let a = if dt > 1e-6 { (t - times[idx]) / dt } else { 0.0 };
        let b0 = idx * 4;
        let b1 = (idx + 1) * 4;
        let q0 = [vals[b0], vals[b0 + 1], vals[b0 + 2], vals[b0 + 3]];
        let mut q1 = [vals[b1], vals[b1 + 1], vals[b1 + 2], vals[b1 + 3]];
        let mut dot = q0[0] * q1[0] + q0[1] * q1[1] + q0[2] * q1[2] + q0[3] * q1[3];
        if dot < 0.0 {
            q1 = [-q1[0], -q1[1], -q1[2], -q1[3]];
            dot = -dot;
        }
        if dot > 0.9995 {
            let ia = 1.0 - a;
            [
                q0[0] * ia + q1[0] * a,
                q0[1] * ia + q1[1] * a,
                q0[2] * ia + q1[2] * a,
                q0[3] * ia + q1[3] * a,
            ]
        } else {
            let d = dot.clamp(-1.0, 1.0);
            let omega = (d as f64).acos();
            let sin_o = omega.sin();
            let w0 = (((1.0 - a as f64) * omega).sin() / sin_o) as f32;
            let w1 = ((a as f64 * omega).sin() / sin_o) as f32;
            [
                q0[0] * w0 + q1[0] * w1,
                q0[1] * w0 + q1[1] * w1,
                q0[2] * w0 + q1[2] * w1,
                q0[3] * w0 + q1[3] * w1,
            ]
        }
    };
    let norm = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]).sqrt();
    if norm > 1e-6 {
        let inv = 1.0 / norm;
        q[0] *= inv;
        q[1] *= inv;
        q[2] *= inv;
        q[3] *= inv;
        q
    } else {
        [0.0, 0.0, 0.0, 1.0]
    }
}

/// Build a row-major 4x4 TRS matrix matching `openzenless/viewer3d.py::_trs_to_mat4`.
#[inline]
pub fn trs_to_mat4(t: [f32; 3], q: [f32; 4], s: [f32; 3]) -> [f32; 16] {
    let (x, y, z, w) = (q[0], q[1], q[2], q[3]);
    let (xx, yy, zz) = (x * x, y * y, z * z);
    let (xy, xz, yz) = (x * y, x * z, y * z);
    let (wx, wy, wz) = (w * x, w * y, w * z);
    [
        (1.0 - 2.0 * (yy + zz)) * s[0],
        (2.0 * (xy - wz)) * s[1],
        (2.0 * (xz + wy)) * s[2],
        t[0],
        (2.0 * (xy + wz)) * s[0],
        (1.0 - 2.0 * (xx + zz)) * s[1],
        (2.0 * (yz - wx)) * s[2],
        t[1],
        (2.0 * (xz - wy)) * s[0],
        (2.0 * (yz + wx)) * s[1],
        (1.0 - 2.0 * (xx + yy)) * s[2],
        t[2],
        0.0,
        0.0,
        0.0,
        1.0,
    ]
}

/// Flat per-bone curve/binding description for zero-allocation frame evaluation.
pub struct SkeletonEvalParams<'a> {
    pub n_bones: usize,
    pub parents: &'a [i32],
    pub is_primary_tree: &'a [u8],
    pub u_rest: &'a [f32],
    pub u_rest_local: &'a [f32],
    pub inv_u_rest: &'a [f32],
    pub pos_time_off: &'a [u32],
    pub pos_time_len: &'a [u32],
    pub pos_val_off: &'a [u32],
    pub rot_time_off: &'a [u32],
    pub rot_time_len: &'a [u32],
    pub rot_val_off: &'a [u32],
    pub scl_time_off: &'a [u32],
    pub scl_time_len: &'a [u32],
    pub scl_val_off: &'a [u32],
    pub bone_eval_t: &'a [f32],
    pub bone_rm_mode: &'a [u8],
    pub bone_y_off: &'a [f32],
    pub bone_x_off: &'a [f32],
    pub bone_z_off: &'a [f32],
    pub all_times: &'a [f32],
    pub all_vec3: &'a [f32],
    pub all_quat: &'a [f32],
    pub pos_scale: f32,
    pub rm_on: bool,
    pub display_scale: f32,
    pub primary_bones: &'a [i32],
}

/// Evaluate world bone matrices and delta skinning matrices into caller-owned buffers.
pub fn eval_skeleton_frame(
    p: &SkeletonEvalParams<'_>,
    out_worlds: &mut [f32],
    out_delta_mats: &mut [f32],
) -> bool {
    let n = p.n_bones;
    if n == 0
        || p.parents.len() < n
        || p.is_primary_tree.len() < n
        || p.u_rest.len() < n * 16
        || p.u_rest_local.len() < n * 16
        || p.inv_u_rest.len() < n * 16
        || p.pos_time_off.len() < n
        || p.pos_time_len.len() < n
        || p.pos_val_off.len() < n
        || p.rot_time_off.len() < n
        || p.rot_time_len.len() < n
        || p.rot_val_off.len() < n
        || p.scl_time_off.len() < n
        || p.scl_time_len.len() < n
        || p.scl_val_off.len() < n
        || p.bone_eval_t.len() < n
        || p.bone_rm_mode.len() < n
        || p.bone_y_off.len() < n
        || p.bone_x_off.len() < n
        || p.bone_z_off.len() < n
        || out_worlds.len() < n * 16
        || out_delta_mats.len() < n * 16
    {
        return false;
    }

    let ident = mat4_identity();
    for i in 0..n {
        let par = p.parents[i];
        if par < 0 || (par as usize) >= i {
            let m = load_mat4(p.u_rest, i);
            store_mat4(out_worlds, i, &m);
            continue;
        }
        let pw = load_mat4(out_worlds, par as usize);
        let p_len = p.pos_time_len[i] as usize;
        let r_len = p.rot_time_len[i] as usize;
        let s_len = p.scl_time_len[i] as usize;
        if p.is_primary_tree[i] == 0 || (p_len == 0 && r_len == 0 && s_len == 0) {
            let loc = load_mat4(p.u_rest_local, i);
            let w = mat4_mul(&pw, &loc);
            store_mat4(out_worlds, i, &w);
            continue;
        }

        let eval_t = p.bone_eval_t[i];
        let rest_loc = load_mat4(p.u_rest_local, i);
        let pos = if p_len > 0 {
            let toff = p.pos_time_off[i] as usize;
            let voff = p.pos_val_off[i] as usize;
            if toff + p_len > p.all_times.len() || voff + p_len * 3 > p.all_vec3.len() {
                return false;
            }
            let pv = eval_vec3_curve(
                &p.all_times[toff..toff + p_len],
                &p.all_vec3[voff..voff + p_len * 3],
                eval_t,
            );
            let sx = pv[0] * p.pos_scale;
            let sy = pv[1] * p.pos_scale;
            let sz = pv[2] * p.pos_scale;
            let mode = p.bone_rm_mode[i];
            if mode == 1 || mode == 2 {
                let y_val = sy - p.bone_y_off[i];
                if p.rm_on {
                    [-sx - p.bone_x_off[i], y_val, sz - p.bone_z_off[i]]
                } else {
                    [0.0, y_val, 0.0]
                }
            } else {
                [-sx, sy, sz]
            }
        } else {
            [rest_loc[3], rest_loc[7], rest_loc[11]]
        };

        let scl = if s_len > 0 {
            let toff = p.scl_time_off[i] as usize;
            let voff = p.scl_val_off[i] as usize;
            if toff + s_len > p.all_times.len() || voff + s_len * 3 > p.all_vec3.len() {
                return false;
            }
            eval_vec3_curve(
                &p.all_times[toff..toff + s_len],
                &p.all_vec3[voff..voff + s_len * 3],
                eval_t,
            )
        } else {
            [1.0, 1.0, 1.0]
        };

        let loc = if r_len > 0 {
            let toff = p.rot_time_off[i] as usize;
            let voff = p.rot_val_off[i] as usize;
            if toff + r_len > p.all_times.len() || voff + r_len * 4 > p.all_quat.len() {
                return false;
            }
            let q = eval_quat_curve(
                &p.all_times[toff..toff + r_len],
                &p.all_quat[voff..voff + r_len * 4],
                eval_t,
            );
            let rot = [q[0], -q[1], -q[2], q[3]];
            trs_to_mat4(pos, rot, scl)
        } else {
            let mut m = rest_loc;
            m[3] = pos[0];
            m[7] = pos[1];
            m[11] = pos[2];
            if s_len > 0 {
                m[0] *= scl[0];
                m[4] *= scl[0];
                m[8] *= scl[0];
                m[1] *= scl[1];
                m[5] *= scl[1];
                m[9] *= scl[1];
                m[2] *= scl[2];
                m[6] *= scl[2];
                m[10] *= scl[2];
            }
            m
        };

        let w = mat4_mul(&pw, &loc);
        store_mat4(out_worlds, i, &w);
    }

    for i in 0..n {
        store_mat4(out_delta_mats, i, &ident);
    }
    let scale_disp = p.display_scale != 1.0;
    for &bi in p.primary_bones {
        if bi < 0 || (bi as usize) >= n {
            continue;
        }
        let idx = bi as usize;
        let w = load_mat4(out_worlds, idx);
        let inv = load_mat4(p.inv_u_rest, idx);
        let mut dm = mat4_mul(&w, &inv);
        if scale_disp {
            dm[3] *= p.display_scale;
            dm[7] *= p.display_scale;
            dm[11] *= p.display_scale;
        }
        store_mat4(out_delta_mats, idx, &dm);
    }
    true
}

/// Pack GPU skinning bone palette texture rows (transposed 4x4 matrices matching `viewer3d.py::L5719-5738`).
#[allow(clippy::too_many_arguments)]
pub fn build_gpu_bone_palette(
    delta_mats: &[f32],
    n_bones: usize,
    skin_jbones: &[i32],
    skin_rest_mats: &[f32],
    skin_offsets: &[u32],
    skin_counts: &[u32],
    ident_row: i32,
    out_palette: &mut [f32],
    palette_rows: usize,
) -> bool {
    if palette_rows < n_bones
        || delta_mats.len() < n_bones * 16
        || out_palette.len() < palette_rows * 16
        || skin_offsets.len() != skin_counts.len()
        || skin_rest_mats.len() < skin_jbones.len() * 16
    {
        return false;
    }

    for i in 0..n_bones {
        let m = load_mat4(delta_mats, i);
        store_mat4(out_palette, i, &mat4_transpose(&m));
    }
    let ident = mat4_identity();
    let mut cursor = 0usize;
    for sidx in 0..skin_counts.len() {
        let off = skin_offsets[sidx] as usize;
        let cnt = skin_counts[sidx] as usize;
        if cursor + cnt > skin_jbones.len() {
            return false;
        }
        if off + cnt <= palette_rows {
            for k in 0..cnt {
                let bi = skin_jbones[cursor + k];
                let dm = if bi >= 0 && (bi as usize) < n_bones {
                    load_mat4(delta_mats, bi as usize)
                } else {
                    ident
                };
                let rm = load_mat4(skin_rest_mats, cursor + k);
                let ms = mat4_mul(&dm, &rm);
                store_mat4(out_palette, off + k, &mat4_transpose(&ms));
            }
        }
        cursor += cnt;
    }
    if ident_row >= 0 && (ident_row as usize) < palette_rows {
        store_mat4(out_palette, ident_row as usize, &ident);
    }
    true
}

#[inline]
fn skin_one_kbone_vert(
    v: usize,
    bind_pos: &[f32],
    bind_nrm: &[f32],
    joints: &[i32],
    weights: &[f32],
    k_infl: usize,
    skin_mats: &[f32],
    n_skin_mats: usize,
    op: &mut [f32],
    on: &mut [f32],
) {
    let pb = v * 3;
    let px = bind_pos[pb];
    let py = bind_pos[pb + 1];
    let pz = bind_pos[pb + 2];
    let nx = bind_nrm[pb];
    let ny = bind_nrm[pb + 1];
    let nz = bind_nrm[pb + 2];

    let mut ox = 0.0f32;
    let mut oy = 0.0f32;
    let mut oz = 0.0f32;
    let mut onx = 0.0f32;
    let mut ony = 0.0f32;
    let mut onz = 0.0f32;
    let jb = v * k_infl;
    for c in 0..k_infl {
        let w = weights[jb + c];
        if w <= 1e-6 {
            continue;
        }
        let jraw = joints[jb + c];
        let j = if jraw < 0 {
            0usize
        } else if (jraw as usize) >= n_skin_mats {
            n_skin_mats - 1
        } else {
            jraw as usize
        };
        let mb = j * 16;
        ox += w * (skin_mats[mb] * px + skin_mats[mb + 1] * py + skin_mats[mb + 2] * pz + skin_mats[mb + 3]);
        oy += w * (skin_mats[mb + 4] * px + skin_mats[mb + 5] * py + skin_mats[mb + 6] * pz + skin_mats[mb + 7]);
        oz += w * (skin_mats[mb + 8] * px + skin_mats[mb + 9] * py + skin_mats[mb + 10] * pz + skin_mats[mb + 11]);
        onx += w * (skin_mats[mb] * nx + skin_mats[mb + 1] * ny + skin_mats[mb + 2] * nz);
        ony += w * (skin_mats[mb + 4] * nx + skin_mats[mb + 5] * ny + skin_mats[mb + 6] * nz);
        onz += w * (skin_mats[mb + 8] * nx + skin_mats[mb + 9] * ny + skin_mats[mb + 10] * nz);
    }
    op[0] = ox;
    op[1] = oy;
    op[2] = oz;
    let len = (onx * onx + ony * ony + onz * onz).sqrt().max(1e-6);
    let inv = 1.0 / len;
    on[0] = onx * inv;
    on[1] = ony * inv;
    on[2] = onz * inv;
}

/// CPU linear-blend skinning with `k_infl` bone influences per vertex (Rayon parallel for >= 8192 verts).
#[allow(clippy::too_many_arguments)]
pub fn skin_mesh_kbone(
    bind_pos: &[f32],
    bind_nrm: &[f32],
    joints: &[i32],
    weights: &[f32],
    n_verts: usize,
    k_infl: usize,
    skin_mats: &[f32],
    n_skin_mats: usize,
    out_pos: &mut [f32],
    out_nrm: &mut [f32],
) -> bool {
    if n_verts == 0 {
        return true;
    }
    if k_infl == 0
        || n_skin_mats == 0
        || bind_pos.len() < n_verts * 3
        || bind_nrm.len() < n_verts * 3
        || joints.len() < n_verts * k_infl
        || weights.len() < n_verts * k_infl
        || skin_mats.len() < n_skin_mats * 16
        || out_pos.len() < n_verts * 3
        || out_nrm.len() < n_verts * 3
    {
        return false;
    }

    if n_verts >= 8192 {
        out_pos[..n_verts * 3]
            .par_chunks_mut(3)
            .zip(out_nrm[..n_verts * 3].par_chunks_mut(3))
            .enumerate()
            .for_each(|(v, (op, on))| {
                skin_one_kbone_vert(
                    v,
                    bind_pos,
                    bind_nrm,
                    joints,
                    weights,
                    k_infl,
                    skin_mats,
                    n_skin_mats,
                    op,
                    on,
                );
            });
    } else {
        for v in 0..n_verts {
            let pb = v * 3;
            let op = &mut out_pos[pb..pb + 3];
            let on = &mut out_nrm[pb..pb + 3];
            skin_one_kbone_vert(
                v,
                bind_pos,
                bind_nrm,
                joints,
                weights,
                k_infl,
                skin_mats,
                n_skin_mats,
                op,
                on,
            );
        }
    }
    true
}

/// CPU 2-bone legacy skinning matching `openzenless/viewer3d.py::L5773-5787`.
#[allow(clippy::too_many_arguments)]
pub fn skin_mesh_2bone_legacy(
    rest_pos: &[f32],
    rest_nrm: &[f32],
    bi0: &[i32],
    bi1: &[i32],
    w0: &[f32],
    w1: &[f32],
    n_verts: usize,
    delta_mats: &[f32],
    n_bones: usize,
    out_pos: &mut [f32],
    out_nrm: &mut [f32],
) -> bool {
    if n_verts == 0 {
        return true;
    }
    if n_bones == 0
        || rest_pos.len() < n_verts * 3
        || rest_nrm.len() < n_verts * 3
        || bi0.len() < n_verts
        || bi1.len() < n_verts
        || w0.len() < n_verts
        || w1.len() < n_verts
        || delta_mats.len() < n_bones * 16
        || out_pos.len() < n_verts * 3
        || out_nrm.len() < n_verts * 3
    {
        return false;
    }

    let clamp_b = |b: i32| -> usize {
        if b < 0 {
            0
        } else if (b as usize) >= n_bones {
            n_bones - 1
        } else {
            b as usize
        }
    };

    let apply_vert = |v: usize, op: &mut [f32], on: &mut [f32]| {
        let pb = v * 3;
        let px = rest_pos[pb];
        let py = rest_pos[pb + 1];
        let pz = rest_pos[pb + 2];
        let nx = rest_nrm[pb];
        let ny = rest_nrm[pb + 1];
        let nz = rest_nrm[pb + 2];
        let m0 = clamp_b(bi0[v]) * 16;
        let m1 = clamp_b(bi1[v]) * 16;
        let a = w0[v];
        let b = w1[v];
        let p0x = delta_mats[m0] * px + delta_mats[m0 + 1] * py + delta_mats[m0 + 2] * pz + delta_mats[m0 + 3];
        let p0y = delta_mats[m0 + 4] * px + delta_mats[m0 + 5] * py + delta_mats[m0 + 6] * pz + delta_mats[m0 + 7];
        let p0z = delta_mats[m0 + 8] * px + delta_mats[m0 + 9] * py + delta_mats[m0 + 10] * pz + delta_mats[m0 + 11];
        let p1x = delta_mats[m1] * px + delta_mats[m1 + 1] * py + delta_mats[m1 + 2] * pz + delta_mats[m1 + 3];
        let p1y = delta_mats[m1 + 4] * px + delta_mats[m1 + 5] * py + delta_mats[m1 + 6] * pz + delta_mats[m1 + 7];
        let p1z = delta_mats[m1 + 8] * px + delta_mats[m1 + 9] * py + delta_mats[m1 + 10] * pz + delta_mats[m1 + 11];
        op[0] = a * p0x + b * p1x;
        op[1] = a * p0y + b * p1y;
        op[2] = a * p0z + b * p1z;

        let n0x = delta_mats[m0] * nx + delta_mats[m0 + 1] * ny + delta_mats[m0 + 2] * nz;
        let n0y = delta_mats[m0 + 4] * nx + delta_mats[m0 + 5] * ny + delta_mats[m0 + 6] * nz;
        let n0z = delta_mats[m0 + 8] * nx + delta_mats[m0 + 9] * ny + delta_mats[m0 + 10] * nz;
        let n1x = delta_mats[m1] * nx + delta_mats[m1 + 1] * ny + delta_mats[m1 + 2] * nz;
        let n1y = delta_mats[m1 + 4] * nx + delta_mats[m1 + 5] * ny + delta_mats[m1 + 6] * nz;
        let n1z = delta_mats[m1 + 8] * nx + delta_mats[m1 + 9] * ny + delta_mats[m1 + 10] * nz;
        let onx = a * n0x + b * n1x;
        let ony = a * n0y + b * n1y;
        let onz = a * n0z + b * n1z;
        let len = (onx * onx + ony * ony + onz * onz).sqrt().max(1e-6);
        let inv = 1.0 / len;
        on[0] = onx * inv;
        on[1] = ony * inv;
        on[2] = onz * inv;
    };

    if n_verts >= 8192 {
        out_pos[..n_verts * 3]
            .par_chunks_mut(3)
            .zip(out_nrm[..n_verts * 3].par_chunks_mut(3))
            .enumerate()
            .for_each(|(v, (op, on))| apply_vert(v, op, on));
    } else {
        for v in 0..n_verts {
            let pb = v * 3;
            apply_vert(v, &mut out_pos[pb..pb + 3], &mut out_nrm[pb..pb + 3]);
        }
    }
    true
}

/// Apply morph target deltas: `out_pos = bind_pos + sum_{t: |w_t| > 1e-6} w_t * target_deltas[t]`.
pub fn apply_morph_targets(
    bind_pos: &[f32],
    target_deltas: &[f32],
    target_weights: &[f32],
    n_targets: usize,
    n_verts: usize,
    out_pos: &mut [f32],
) -> bool {
    let stride = n_verts * 3;
    if bind_pos.len() < stride
        || out_pos.len() < stride
        || target_weights.len() < n_targets
        || target_deltas.len() < n_targets * stride
    {
        return false;
    }
    out_pos[..stride].copy_from_slice(&bind_pos[..stride]);
    for (t, &w) in target_weights.iter().take(n_targets).enumerate() {
        if w.abs() <= 1e-6 {
            continue;
        }
        let d = &target_deltas[t * stride..(t + 1) * stride];
        for i in 0..stride {
            out_pos[i] += w * d[i];
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn eval_curves_and_trs_match_expected() {
        let times = [0.0f32, 1.0];
        assert!((eval_scalar_curve(&times, &[2.0, 6.0], 0.25) - 3.0).abs() < 1e-6);
        let v = eval_vec3_curve(&times, &[0.0, 1.0, 2.0, 4.0, 5.0, 6.0], 0.5);
        assert!((v[0] - 2.0).abs() < 1e-6 && (v[1] - 3.0).abs() < 1e-6 && (v[2] - 4.0).abs() < 1e-6);

        // Antipodal quaternion shortest-path slerp
        let q0 = [0.0f32, 0.0, 0.0, 1.0];
        let angle = std::f32::consts::FRAC_PI_2;
        let q1_neg = [0.0f32, -(angle * 0.5).sin(), 0.0, -(angle * 0.5).cos()];
        let qs = eval_quat_curve(&times, &[q0[0], q0[1], q0[2], q0[3], q1_neg[0], q1_neg[1], q1_neg[2], q1_neg[3]], 0.5);
        let half_q = angle * 0.25;
        assert!((qs[1] - half_q.sin()).abs() < 1e-5);
        assert!((qs[3] - half_q.cos()).abs() < 1e-5);

        let m = trs_to_mat4([1.0, 2.0, 3.0], [0.0, 0.0, 0.0, 1.0], [2.0, 3.0, 4.0]);
        assert_eq!(m[0], 2.0);
        assert_eq!(m[5], 3.0);
        assert_eq!(m[10], 4.0);
        assert_eq!(m[3], 1.0);
        assert_eq!(m[7], 2.0);
        assert_eq!(m[11], 3.0);
    }

    #[test]
    fn eval_skeleton_skinning_and_morph_work() {
        let ident = mat4_identity();
        let mut u_rest = [0.0f32; 32];
        u_rest[0..16].copy_from_slice(&ident);
        u_rest[16..32].copy_from_slice(&ident);
        let mut u_rest_local = u_rest;
        u_rest_local[16 + 7] = 1.0;
        let inv_u_rest = u_rest;
        let parents = [-1i32, 0];
        let primary_tree = [1u8, 1];
        let pos_t = [0.0f32, 1.0];
        let pos_v = [2.0f32, 3.0, 4.0, 2.0, 3.0, 4.0];
        let params = SkeletonEvalParams {
            n_bones: 2,
            parents: &parents,
            is_primary_tree: &primary_tree,
            u_rest: &u_rest,
            u_rest_local: &u_rest_local,
            inv_u_rest: &inv_u_rest,
            pos_time_off: &[0, 0],
            pos_time_len: &[0, 2],
            pos_val_off: &[0, 0],
            rot_time_off: &[0, 0],
            rot_time_len: &[0, 0],
            rot_val_off: &[0, 0],
            scl_time_off: &[0, 0],
            scl_time_len: &[0, 0],
            scl_val_off: &[0, 0],
            bone_eval_t: &[0.0, 0.5],
            bone_rm_mode: &[0, 2],
            bone_y_off: &[0.0, 1.0],
            bone_x_off: &[0.0, 0.5],
            bone_z_off: &[0.0, 0.25],
            all_times: &pos_t,
            all_vec3: &pos_v,
            all_quat: &[],
            pos_scale: 1.0,
            rm_on: true,
            display_scale: 2.0,
            primary_bones: &[0, 1],
        };
        let mut worlds = [0.0f32; 32];
        let mut deltas = [0.0f32; 32];
        assert!(eval_skeleton_frame(&params, &mut worlds, &mut deltas));
        // rm_on: [-2.0 - 0.5, 3.0 - 1.0, 4.0 - 0.25] = [-2.5, 2.0, 3.75]
        assert!((worlds[16 + 3] - (-2.5)).abs() < 1e-6);
        assert!((worlds[16 + 7] - 2.0).abs() < 1e-6);
        assert!((worlds[16 + 11] - 3.75).abs() < 1e-6);
        // display_scale = 2.0 on delta_mats translation
        assert!((deltas[16 + 3] - (-5.0)).abs() < 1e-6);

        let mut out_pos = [0.0f32; 3];
        let mut out_nrm = [0.0f32; 3];
        assert!(skin_mesh_kbone(
            &[1.0, 0.0, 0.0],
            &[0.0, 1.0, 0.0],
            &[1, 0, 0, 0],
            &[1.0, 0.0, 0.0, 0.0],
            1,
            4,
            &deltas,
            2,
            &mut out_pos,
            &mut out_nrm,
        ));
        assert!((out_pos[0] - (-4.0)).abs() < 1e-5);
        assert!((out_nrm[1] - 1.0).abs() < 1e-5);

        assert!(skin_mesh_2bone_legacy(
            &[0.0, 0.0, 0.0],
            &[0.0, 0.0, 1.0],
            &[0],
            &[1],
            &[0.5],
            &[0.5],
            1,
            &deltas,
            2,
            &mut out_pos,
            &mut out_nrm,
        ));
        assert!((out_pos[0] - (-2.5)).abs() < 1e-5);

        let mut m_out = [0.0f32; 3];
        assert!(apply_morph_targets(&[1.0, 2.0, 3.0], &[0.5, -1.0, 2.0], &[2.0], 1, 1, &mut m_out));
        assert_eq!(m_out, [2.0, 0.0, 7.0]);
    }
}
