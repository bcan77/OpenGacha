//! Native Wavefront `.obj` binary pre-decoder emitting compact `OGOBJ01` (Phase 15).
//!
//! Mirrors `openzenless/viewer3d.py` (`load_obj_scene` and `_load_vfx_obj_arrays`).

use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

use crate::Result;

pub const OGOBJ_MAGIC: &[u8; 8] = b"OGOBJ01\0";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObjDecodeMode {
    Scene,
    Vfx,
}

#[inline]
fn resolve_obj_index(tok: &str, len: usize) -> Option<usize> {
    let v = tok.parse::<isize>().ok()?;
    let idx = if v > 0 { v - 1 } else { len as isize + v };
    if idx >= 0 && (idx as usize) < len {
        Some(idx as usize)
    } else {
        None
    }
}

fn encode_ogobj(
    has_uvs: bool,
    positions: &[f32],
    uvs: &[f32],
    indices: &[u32],
    center: [f32; 3],
    radius: f32,
    bmin_y: f32,
) -> Vec<u8> {
    let n_verts = (positions.len() / 3) as u32;
    let n_indices = indices.len() as u32;
    let flags = if has_uvs { 1u32 } else { 0u32 };
    let cap = 40
        + positions.len() * 4
        + if has_uvs { uvs.len() * 4 } else { 0 }
        + indices.len() * 4;
    let mut out = Vec::with_capacity(cap);
    out.extend_from_slice(OGOBJ_MAGIC);
    out.extend_from_slice(&flags.to_le_bytes());
    out.extend_from_slice(&n_verts.to_le_bytes());
    out.extend_from_slice(&n_indices.to_le_bytes());
    for v in center {
        out.extend_from_slice(&v.to_le_bytes());
    }
    out.extend_from_slice(&radius.to_le_bytes());
    out.extend_from_slice(&bmin_y.to_le_bytes());
    for &v in positions {
        out.extend_from_slice(&v.to_le_bytes());
    }
    if has_uvs {
        for &v in uvs {
            out.extend_from_slice(&v.to_le_bytes());
        }
    }
    for &idx in indices {
        out.extend_from_slice(&idx.to_le_bytes());
    }
    out
}

/// Stream-decode a Wavefront `.obj` file into compact binary `OGOBJ01` bytes.
pub fn decode_obj_to_bytes(path: &Path, mode: ObjDecodeMode) -> Result<Vec<u8>> {
    let f = File::open(path)?;
    let mut r = BufReader::with_capacity(1 << 20, f);
    let mut line = String::new();

    match mode {
        ObjDecodeMode::Scene => {
            let mut positions: Vec<f32> = Vec::new();
            let mut indices: Vec<u32> = Vec::new();
            while r.read_line(&mut line)? > 0 {
                if let Some(rest) = line.strip_prefix("v ") {
                    let mut it = rest.split_whitespace();
                    if let (Some(x), Some(y), Some(z)) = (it.next(), it.next(), it.next()) {
                        if let (Ok(fx), Ok(fy), Ok(fz)) =
                            (x.parse::<f32>(), y.parse::<f32>(), z.parse::<f32>())
                        {
                            positions.push(fx);
                            positions.push(fy);
                            positions.push(fz);
                        }
                    }
                } else if let Some(rest) = line.strip_prefix("f ") {
                    let mut fidxs: Vec<u32> = Vec::new();
                    for tok in rest.split_whitespace() {
                        let first = tok.split('/').next().unwrap_or("");
                        if let Ok(v) = first.parse::<i64>() {
                            fidxs.push((v - 1) as u32);
                        }
                    }
                    if fidxs.len() >= 3 {
                        let i0 = fidxs[0];
                        for k in 1..fidxs.len() - 1 {
                            indices.push(i0);
                            indices.push(fidxs[k]);
                            indices.push(fidxs[k + 1]);
                        }
                    }
                }
                line.clear();
            }
            let (center, radius, bmin_y) = if !positions.is_empty() {
                let mut bmin = [f32::INFINITY; 3];
                let mut bmax = [f32::NEG_INFINITY; 3];
                for tri in positions.as_chunks::<3>().0 {
                    for k in 0..3 {
                        bmin[k] = bmin[k].min(tri[k]);
                        bmax[k] = bmax[k].max(tri[k]);
                    }
                }
                let ctr = [
                    (bmin[0] + bmax[0]) * 0.5,
                    (bmin[1] + bmax[1]) * 0.5,
                    (bmin[2] + bmax[2]) * 0.5,
                ];
                let dx = bmax[0] - bmin[0];
                let dy = bmax[1] - bmin[1];
                let dz = bmax[2] - bmin[2];
                let rad = (0.5 * (dx * dx + dy * dy + dz * dz).sqrt()).max(0.05);
                (ctr, rad, bmin[1])
            } else {
                ([0.0, 0.0, 0.0], 1.0, 0.0)
            };
            Ok(encode_ogobj(false, &positions, &[], &indices, center, radius, bmin_y))
        }
        ObjDecodeMode::Vfx => {
            let mut raw_pos: Vec<[f32; 3]> = Vec::new();
            let mut raw_uv: Vec<[f32; 2]> = Vec::new();
            let mut verts: Vec<f32> = Vec::new();
            let mut uvs: Vec<f32> = Vec::new();
            let mut indices: Vec<u32> = Vec::new();
            let mut vmap: HashMap<(usize, Option<usize>), u32> = HashMap::new();
            while r.read_line(&mut line)? > 0 {
                if let Some(rest) = line.strip_prefix("v ") {
                    let mut it = rest.split_whitespace();
                    if let (Some(x), Some(y), Some(z)) = (it.next(), it.next(), it.next()) {
                        if let (Ok(fx), Ok(fy), Ok(fz)) =
                            (x.parse::<f32>(), y.parse::<f32>(), z.parse::<f32>())
                        {
                            raw_pos.push([fx, fy, fz]);
                        }
                    }
                } else if let Some(rest) = line.strip_prefix("vt ") {
                    let mut it = rest.split_whitespace();
                    if let (Some(u), Some(v)) = (it.next(), it.next()) {
                        if let (Ok(fu), Ok(fv)) = (u.parse::<f32>(), v.parse::<f32>()) {
                            raw_uv.push([fu, 1.0 - fv]);
                        }
                    }
                } else if let Some(rest) = line.strip_prefix("f ") {
                    if !raw_pos.is_empty() {
                        let mut face_vi: Vec<u32> = Vec::new();
                        for tok in rest.split_whitespace() {
                            let mut segs = tok.split('/');
                            let s0 = segs.next().unwrap_or("");
                            let vi = if !s0.is_empty() {
                                resolve_obj_index(s0, raw_pos.len())
                            } else {
                                None
                            };
                            let Some(vi) = vi else { continue };
                            let s1 = segs.next().unwrap_or("");
                            let ti = if !s1.is_empty() && !raw_uv.is_empty() {
                                resolve_obj_index(s1, raw_uv.len())
                            } else {
                                None
                            };
                            let key = (vi, ti);
                            let out_i = *vmap.entry(key).or_insert_with(|| {
                                let idx = (verts.len() / 3) as u32;
                                let p = raw_pos[vi];
                                verts.extend_from_slice(&p);
                                if let Some(t_i) = ti {
                                    let uv = raw_uv[t_i];
                                    uvs.extend_from_slice(&uv);
                                } else {
                                    uvs.extend_from_slice(&[0.0, 0.0]);
                                }
                                idx
                            });
                            face_vi.push(out_i);
                        }
                        if face_vi.len() >= 3 {
                            let i0 = face_vi[0];
                            for k in 1..face_vi.len() - 1 {
                                indices.push(i0);
                                indices.push(face_vi[k]);
                                indices.push(face_vi[k + 1]);
                            }
                        }
                    }
                }
                line.clear();
            }
            Ok(encode_ogobj(true, &verts, &uvs, &indices, [0.0, 0.0, 0.0], 1.0, 0.0))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn decodes_obj_scene_and_vfx_modes_with_quads_and_negative_indices() {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let p = std::env::temp_dir().join(format!("og_obj_{nanos}.obj"));
        std::fs::write(
            &p,
            "v 0 0 0\nv 2 0 0\nv 2 2 0\nv 0 2 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3 -1/-1\n",
        )
        .unwrap();

        let sb = decode_obj_to_bytes(&p, ObjDecodeMode::Scene).unwrap();
        assert_eq!(&sb[0..8], OGOBJ_MAGIC);
        assert_eq!(u32::from_le_bytes(sb[8..12].try_into().unwrap()), 0);
        assert_eq!(u32::from_le_bytes(sb[12..16].try_into().unwrap()), 4);
        assert_eq!(u32::from_le_bytes(sb[16..20].try_into().unwrap()), 6);
        let cx = f32::from_le_bytes(sb[20..24].try_into().unwrap());
        let cy = f32::from_le_bytes(sb[24..28].try_into().unwrap());
        assert!((cx - 1.0).abs() < 1e-6 && (cy - 1.0).abs() < 1e-6);

        let vb = decode_obj_to_bytes(&p, ObjDecodeMode::Vfx).unwrap();
        assert_eq!(u32::from_le_bytes(vb[8..12].try_into().unwrap()), 1);
        assert_eq!(u32::from_le_bytes(vb[12..16].try_into().unwrap()), 4);
        assert_eq!(u32::from_le_bytes(vb[16..20].try_into().unwrap()), 6);
        let uv_off = 40 + 4 * 3 * 4;
        let first_v = f32::from_le_bytes(vb[uv_off + 4..uv_off + 8].try_into().unwrap());
        assert!((first_v - 1.0).abs() < 1e-6); // 1.0 - 0.0
        let _ = std::fs::remove_file(&p);
    }
}
