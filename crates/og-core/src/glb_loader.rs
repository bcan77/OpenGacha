//! Native parallel glTF 2.0 / GLB scene pre-decoder emitting compact binary `OGSCEN01` (Phase 10).
//!
//! Offloads JSON/BIN parsing, accessor decoding, bone/skin hierarchy matrix walks, primitive
//! vertex/normal transformation & skinning, morph target transforms, and embedded PNG texture
//! decoding + box downsampling to Rayon worker threads. Zero new Cargo dependencies.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs::{self, File};
use std::io::{BufWriter, Cursor, Write};
use std::path::Path;

use rayon::prelude::*;
use serde_json::Value;

use crate::{atomic_replace_file, OgError, Result};

pub const OGSCEN_MAGIC: &[u8; 8] = b"OGSCEN01";
pub const OGSCEN_VERSION: u32 = 1;

const GLB_MAGIC: u32 = 0x4654_6C67; // "glTF"
const CHUNK_JSON: u32 = 0x4E4F_534A; // "JSON"
const CHUNK_BIN: u32 = 0x004E_4942; // "BIN\0"

#[derive(Debug, Clone)]
pub struct GlbImageRgba {
    pub img_idx: u32,
    pub width: u32,
    pub height: u32,
    pub min_alpha: u8,
    pub mean_alpha: f32,
    pub rgba: Vec<u8>,
}

#[derive(Debug, Clone)]
pub struct GlbBone {
    pub name: String,
    pub parent: i32,
    pub translation: [f32; 3],
    pub rotation: [f32; 4],
    pub scale: [f32; 3],
    /// Row-major 4x4 matrix (matches NumPy layout directly).
    pub rest_world: [f32; 16],
}

#[derive(Debug, Clone)]
pub struct GlbSkin {
    pub joint_bones: Vec<i32>,
    /// Flat row-major 4x4 matrices (`joint_bones.len() * 16`).
    pub rest_mats: Vec<f32>,
}

#[derive(Debug, Clone)]
pub struct GlbSubmesh {
    pub node_name: String,
    pub mesh_name: String,
    pub mat_name: String,
    pub color: [f32; 4],
    pub has_bcf: bool,
    pub alpha_mode: u8, // 0=OPAQUE, 1=MASK, 2=BLEND
    pub alpha_cutoff: f32,
    pub double_sided: bool,
    pub metallic: f32,
    pub roughness: f32,
    pub emissive_factor: [f32; 3],
    pub bct_src: i32,
    pub em_src: i32,
    pub bct_tex_idx: i32,
    pub em_tex_idx: i32,
    pub skin_idx: i32,
    pub is_180y_obj: bool,
    pub center: [f32; 3],
    pub bound_radius: f32,
    pub pmin: [f32; 3],
    pub pmax: [f32; 3],
    pub positions: Vec<f32>, // n_verts * 3
    pub normals: Vec<f32>,   // n_verts * 3
    pub uvs: Option<Vec<f32>>,
    pub indices: Vec<u32>,
    pub bind_positions: Option<Vec<f32>>,
    pub bind_normals: Option<Vec<f32>>,
    pub skin_joints: Option<Vec<i32>>,  // n_verts * 4
    pub skin_weights: Option<Vec<f32>>, // n_verts * 4
    pub morph_targets: Vec<(String, Vec<f32>)>,
}

#[derive(Debug, Clone)]
pub struct DecodedGlbScene {
    pub center: [f32; 3],
    pub radius: f32,
    pub bmin_y: f32,
    pub total_verts: u32,
    pub total_tris: u32,
    pub images: Vec<GlbImageRgba>,
    pub bones: Vec<GlbBone>,
    pub skins: Vec<GlbSkin>,
    pub submeshes: Vec<GlbSubmesh>,
}

#[inline]
fn read_u32_le(b: &[u8], off: usize) -> u32 {
    u32::from_le_bytes(b[off..off + 4].try_into().unwrap())
}

#[inline]
fn mat4_identity() -> [f32; 16] {
    [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
}

#[inline]
fn mat4_mul(a: &[f32; 16], b: &[f32; 16]) -> [f32; 16] {
    let mut out = [0f32; 16];
    for r in 0..4 {
        for c in 0..4 {
            out[r * 4 + c] = a[r * 4] * b[c]
                + a[r * 4 + 1] * b[4 + c]
                + a[r * 4 + 2] * b[8 + c]
                + a[r * 4 + 3] * b[12 + c];
        }
    }
    out
}

#[inline]
fn trs_to_mat4(t: [f32; 3], q: [f32; 4], s: [f32; 3]) -> [f32; 16] {
    let [x, y, z, w] = q;
    let xx = x * x;
    let yy = y * y;
    let zz = z * z;
    let xy = x * y;
    let xz = x * z;
    let yz = y * z;
    let wx = w * x;
    let wy = w * y;
    let wz = w * z;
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

fn mat3_inv_transpose(m: &[f32; 16]) -> [f32; 9] {
    let a = m[0];
    let b = m[1];
    let c = m[2];
    let d = m[4];
    let e = m[5];
    let f = m[6];
    let g = m[8];
    let h = m[9];
    let i = m[10];

    let c00 = e * i - f * h;
    let c01 = -(d * i - f * g);
    let c02 = d * h - e * g;
    let c10 = -(b * i - c * h);
    let c11 = a * i - c * g;
    let c12 = -(a * h - b * g);
    let c20 = b * f - c * e;
    let c21 = -(a * f - c * d);
    let c22 = a * e - b * d;
    let det = a * c00 + b * c01 + c * c02;
    if det.abs() < 1e-12 || !det.is_finite() {
        return [a, b, c, d, e, f, g, h, i];
    }
    let inv = 1.0 / det;
    // Cofactor matrix divided by det IS already inverse-transpose!
    [
        c00 * inv, c01 * inv, c02 * inv,
        c10 * inv, c11 * inv, c12 * inv,
        c20 * inv, c21 * inv, c22 * inv,
    ]
}

fn read_json_vec_f32<const N: usize>(v: Option<&Value>, default: [f32; N]) -> [f32; N] {
    let Some(arr) = v.and_then(Value::as_array) else {
        return default;
    };
    if arr.len() < N {
        return default;
    }
    let mut out = default;
    for i in 0..N {
        out[i] = arr[i].as_f64().unwrap_or(f64::from(default[i])) as f32;
    }
    out
}

fn node_local_mat4(node: &Value) -> ([f32; 16], [f32; 3], [f32; 4], [f32; 3]) {
    if let Some(arr) = node.get("matrix").and_then(Value::as_array) {
        if arr.len() >= 16 {
            // glTF column-major -> row-major transpose.
            let mut m = [0f32; 16];
            for col in 0..4 {
                for row in 0..4 {
                    m[row * 4 + col] = arr[col * 4 + row].as_f64().unwrap_or(0.0) as f32;
                }
            }
            let t = [m[3], m[7], m[11]];
            let sx = (m[0] * m[0] + m[4] * m[4] + m[8] * m[8]).sqrt();
            let sy = (m[1] * m[1] + m[5] * m[5] + m[9] * m[9]).sqrt();
            let sz = (m[2] * m[2] + m[6] * m[6] + m[10] * m[10]).sqrt();
            return (m, t, [0.0, 0.0, 0.0, 1.0], [sx, sy, sz]);
        }
    }
    let t = read_json_vec_f32(node.get("translation"), [0.0, 0.0, 0.0]);
    let q = read_json_vec_f32(node.get("rotation"), [0.0, 0.0, 0.0, 1.0]);
    let s = read_json_vec_f32(node.get("scale"), [1.0, 1.0, 1.0]);
    (trs_to_mat4(t, q, s), t, q, s)
}

fn type_components(ty: &str) -> usize {
    match ty {
        "SCALAR" => 1,
        "VEC2" => 2,
        "VEC3" => 3,
        "VEC4" | "MAT2" => 4,
        "MAT3" => 9,
        "MAT4" => 16,
        _ => 1,
    }
}

fn comp_size(ct: u64) -> usize {
    match ct {
        5120 | 5121 => 1,
        5122 | 5123 => 2,
        5125 | 5126 => 4,
        _ => 4,
    }
}

fn read_scalar_f32(blob: &[u8], off: usize, ct: u64, normalized: bool) -> f32 {
    match ct {
        5126 => f32::from_le_bytes(blob[off..off + 4].try_into().unwrap()),
        5125 => u32::from_le_bytes(blob[off..off + 4].try_into().unwrap()) as f32,
        5123 => {
            let v = u16::from_le_bytes(blob[off..off + 2].try_into().unwrap()) as f32;
            if normalized { v / 65535.0 } else { v }
        }
        5122 => {
            let v = i16::from_le_bytes(blob[off..off + 2].try_into().unwrap()) as f32;
            if normalized { (v / 32767.0).max(-1.0) } else { v }
        }
        5121 => {
            let v = blob[off] as f32;
            if normalized { v / 255.0 } else { v }
        }
        5120 => {
            let v = (blob[off] as i8) as f32;
            if normalized { (v / 127.0).max(-1.0) } else { v }
        }
        _ => 0.0,
    }
}

fn read_accessor_f32(gltf: &Value, blob: &[u8], acc_idx: usize) -> Option<(Vec<f32>, usize, usize)> {
    let acc = gltf.get("accessors")?.get(acc_idx)?;
    let bv_idx = acc.get("bufferView")?.as_u64()? as usize;
    let bv = gltf.get("bufferViews")?.get(bv_idx)?;
    let count = acc.get("count")?.as_u64()? as usize;
    let ct = acc.get("componentType")?.as_u64()?;
    let ncomp = type_components(acc.get("type")?.as_str()?);
    let normalized = acc.get("normalized").and_then(Value::as_bool).unwrap_or(false);
    let cs = comp_size(ct);
    let elem_bytes = cs * ncomp;
    let bv_off = bv.get("byteOffset").and_then(Value::as_u64).unwrap_or(0) as usize;
    let acc_off = acc.get("byteOffset").and_then(Value::as_u64).unwrap_or(0) as usize;
    let stride = bv
        .get("byteStride")
        .and_then(Value::as_u64)
        .map(|v| v as usize)
        .filter(|&v| v > 0)
        .unwrap_or(elem_bytes);
    let base = bv_off.checked_add(acc_off)?;
    if count == 0 {
        return Some((Vec::new(), 0, ncomp));
    }
    let last_end = base.checked_add((count - 1).checked_mul(stride)?)?.checked_add(elem_bytes)?;
    if last_end > blob.len() {
        return None;
    }

    let mut out = Vec::with_capacity(count * ncomp);
    if ct == 5126 && stride == elem_bytes {
        let total_bytes = count * elem_bytes;
        for chunk in blob[base..base + total_bytes].chunks_exact(4) {
            out.push(f32::from_le_bytes(chunk.try_into().unwrap()));
        }
    } else {
        for i in 0..count {
            let row = base + i * stride;
            for c in 0..ncomp {
                out.push(read_scalar_f32(blob, row + c * cs, ct, normalized));
            }
        }
    }
    Some((out, count, ncomp))
}

fn read_accessor_u32(gltf: &Value, blob: &[u8], acc_idx: usize) -> Option<(Vec<u32>, usize, usize)> {
    let acc = gltf.get("accessors")?.get(acc_idx)?;
    let bv_idx = acc.get("bufferView")?.as_u64()? as usize;
    let bv = gltf.get("bufferViews")?.get(bv_idx)?;
    let count = acc.get("count")?.as_u64()? as usize;
    let ct = acc.get("componentType")?.as_u64()?;
    let ncomp = type_components(acc.get("type")?.as_str()?);
    let cs = comp_size(ct);
    let elem_bytes = cs * ncomp;
    let bv_off = bv.get("byteOffset").and_then(Value::as_u64).unwrap_or(0) as usize;
    let acc_off = acc.get("byteOffset").and_then(Value::as_u64).unwrap_or(0) as usize;
    let stride = bv
        .get("byteStride")
        .and_then(Value::as_u64)
        .map(|v| v as usize)
        .filter(|&v| v > 0)
        .unwrap_or(elem_bytes);
    let base = bv_off.checked_add(acc_off)?;
    if count == 0 {
        return Some((Vec::new(), 0, ncomp));
    }
    let last_end = base.checked_add((count - 1).checked_mul(stride)?)?.checked_add(elem_bytes)?;
    if last_end > blob.len() {
        return None;
    }

    let mut out = Vec::with_capacity(count * ncomp);
    for i in 0..count {
        let row = base + i * stride;
        for c in 0..ncomp {
            let off = row + c * cs;
            let val = match ct {
                5125 => u32::from_le_bytes(blob[off..off + 4].try_into().unwrap()),
                5123 => u32::from(u16::from_le_bytes(blob[off..off + 2].try_into().unwrap())),
                5121 => u32::from(blob[off]),
                5122 => i16::from_le_bytes(blob[off..off + 2].try_into().unwrap()).max(0) as u32,
                5120 => (blob[off] as i8).max(0) as u32,
                _ => 0,
            };
            out.push(val);
        }
    }
    Some((out, count, ncomp))
}

fn downsample_rgba_box(src: &[u8], w: u32, h: u32, max_dim: u32) -> (Vec<u8>, u32, u32) {
    if max_dim == 0 || (w <= max_dim && h <= max_dim) {
        return (src.to_vec(), w, h);
    }
    let scale = (max_dim as f64) / (w.max(h) as f64);
    let nw = ((w as f64) * scale).round().max(1.0) as u32;
    let nh = ((h as f64) * scale).round().max(1.0) as u32;
    let mut dst = vec![0u8; (nw as usize) * (nh as usize) * 4];
    for dy in 0..nh {
        let sy0 = ((dy as u64) * (h as u64) / (nh as u64)) as u32;
        let sy1 = ((((dy + 1) as u64) * (h as u64) + (nh as u64) - 1) / (nh as u64))
            .min(u64::from(h))
            .max(u64::from(sy0 + 1)) as u32;
        for dx in 0..nw {
            let sx0 = ((dx as u64) * (w as u64) / (nw as u64)) as u32;
            let sx1 = ((((dx + 1) as u64) * (w as u64) + (nw as u64) - 1) / (nw as u64))
                .min(u64::from(w))
                .max(u64::from(sx0 + 1)) as u32;
            let mut sum = [0u32; 4];
            let mut cnt = 0u32;
            for sy in sy0..sy1 {
                let row_off = (sy as usize) * (w as usize) * 4;
                for sx in sx0..sx1 {
                    let o = row_off + (sx as usize) * 4;
                    sum[0] += u32::from(src[o]);
                    sum[1] += u32::from(src[o + 1]);
                    sum[2] += u32::from(src[o + 2]);
                    sum[3] += u32::from(src[o + 3]);
                    cnt += 1;
                }
            }
            let out_o = ((dy as usize) * (nw as usize) + (dx as usize)) * 4;
            let div = cnt.max(1);
            dst[out_o] = (sum[0] / div) as u8;
            dst[out_o + 1] = (sum[1] / div) as u8;
            dst[out_o + 2] = (sum[2] / div) as u8;
            dst[out_o + 3] = (sum[3] / div) as u8;
        }
    }
    (dst, nw, nh)
}

fn decode_embedded_png(img_idx: u32, raw: &[u8], max_dim: u32) -> Option<GlbImageRgba> {
    if raw.len() < 8 || &raw[..8] != b"\x89PNG\r\n\x1a\n" {
        return None;
    }
    let mut decoder = png::Decoder::new(Cursor::new(raw));
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = decoder.read_info().ok()?;
    let buf_sz = reader.output_buffer_size()?;
    let mut buf = vec![0u8; buf_sz];
    let info = reader.next_frame(&mut buf).ok()?;
    let frame = &buf[..info.buffer_size()];
    let w = info.width;
    let h = info.height;
    let npx = (w as usize).checked_mul(h as usize)?;
    let rgba_full = match info.color_type {
        png::ColorType::Rgba => frame.to_vec(),
        png::ColorType::Rgb => {
            let mut out = Vec::with_capacity(npx * 4);
            for p in frame.chunks_exact(3) {
                out.extend_from_slice(&[p[0], p[1], p[2], 255]);
            }
            out
        }
        png::ColorType::GrayscaleAlpha => {
            let mut out = Vec::with_capacity(npx * 4);
            for p in frame.chunks_exact(2) {
                out.extend_from_slice(&[p[0], p[0], p[0], p[1]]);
            }
            out
        }
        png::ColorType::Grayscale => {
            let mut out = Vec::with_capacity(npx * 4);
            for &g in frame {
                out.extend_from_slice(&[g, g, g, 255]);
            }
            out
        }
        _ => return None,
    };
    let (rgba, fw, fh) = downsample_rgba_box(&rgba_full, w, h, max_dim);
    let mut min_a = 255u8;
    let mut sum_a = 0u64;
    let mut cnt_a = 0u64;
    for chunk in rgba.chunks_exact(4) {
        let a = chunk[3];
        if a < min_a {
            min_a = a;
        }
        sum_a += u64::from(a);
        cnt_a += 1;
    }
    let mean_a = if cnt_a > 0 {
        (sum_a as f64 / cnt_a as f64) as f32
    } else {
        255.0
    };
    Some(GlbImageRgba {
        img_idx,
        width: fw,
        height: fh,
        min_alpha: min_a,
        mean_alpha: mean_a,
        rgba,
    })
}

fn parse_glb_chunks(raw: &[u8]) -> Result<(Value, &[u8])> {
    if raw.len() < 12 {
        return Err(OgError::InvalidFormat("GLB buffer too short".into()));
    }
    let magic = read_u32_le(raw, 0);
    let version = read_u32_le(raw, 4);
    if magic != GLB_MAGIC || version != 2 {
        return Err(OgError::InvalidFormat(format!(
            "Unsupported GLB header (magic=0x{magic:08x}, version={version})"
        )));
    }
    let mut pos = 12usize;
    let mut json_slice: Option<&[u8]> = None;
    let mut bin_slice: &[u8] = &[];
    while pos + 8 <= raw.len() {
        let clen = read_u32_le(raw, pos) as usize;
        let ctype = read_u32_le(raw, pos + 4);
        pos += 8;
        let Some(end) = pos.checked_add(clen) else {
            break;
        };
        if end > raw.len() {
            break;
        }
        if ctype == CHUNK_JSON && json_slice.is_none() {
            json_slice = Some(&raw[pos..end]);
        } else if ctype == CHUNK_BIN && bin_slice.is_empty() {
            bin_slice = &raw[pos..end];
        }
        pos = end;
    }
    let jbytes = json_slice.ok_or_else(|| OgError::InvalidFormat("GLB missing JSON chunk".into()))?;
    let gltf: Value = serde_json::from_slice(jbytes)?;
    Ok((gltf, bin_slice))
}

fn compute_node_world_mats(nodes: &[Value]) -> Vec<[f32; 16]> {
    let mut parent = vec![-1i32; nodes.len()];
    for (i, n) in nodes.iter().enumerate() {
        if let Some(ch) = n.get("children").and_then(Value::as_array) {
            for c in ch {
                if let Some(ci) = c.as_u64() {
                    if (ci as usize) < nodes.len() {
                        parent[ci as usize] = i as i32;
                    }
                }
            }
        }
    }
    let mut locals = Vec::with_capacity(nodes.len());
    for n in nodes {
        locals.push(node_local_mat4(n).0);
    }
    let mut worlds: Vec<Option<[f32; 16]>> = vec![None; nodes.len()];
    fn resolve(
        i: usize,
        parent: &[i32],
        locals: &[[f32; 16]],
        worlds: &mut [Option<[f32; 16]>],
    ) -> [f32; 16] {
        if let Some(w) = worlds[i] {
            return w;
        }
        let p = parent[i];
        let w = if p < 0 {
            locals[i]
        } else {
            let pw = resolve(p as usize, parent, locals, worlds);
            mat4_mul(&pw, &locals[i])
        };
        worlds[i] = Some(w);
        w
    }
    for i in 0..nodes.len() {
        resolve(i, &parent, &locals, &mut worlds);
    }
    worlds
        .into_iter()
        .map(|w| w.unwrap_or_else(mat4_identity))
        .collect()
}

/// Decode a `.glb` file into a pre-transformed `DecodedGlbScene` using Rayon.
/// When `max_tex_dim == 0`, applies adaptive sizing matching `cfg.adaptive_viewer_max_tex_dim`.
pub fn decode_glb_to_scene(path: &Path, max_tex_dim: u32) -> Result<DecodedGlbScene> {
    let raw = fs::read(path)?;
    decode_glb_bytes_to_scene(&raw, max_tex_dim)
}

/// Decode raw `.glb` bytes into a pre-transformed `DecodedGlbScene`.
pub fn decode_glb_bytes_to_scene(raw: &[u8], max_tex_dim: u32) -> Result<DecodedGlbScene> {
    let (gltf, blob) = parse_glb_chunks(raw)?;
    let empty_vec = Vec::new();
    let nodes = gltf.get("nodes").and_then(Value::as_array).unwrap_or(&empty_vec);
    let meshes = gltf.get("meshes").and_then(Value::as_array).unwrap_or(&empty_vec);
    let materials = gltf.get("materials").and_then(Value::as_array).unwrap_or(&empty_vec);
    let textures = gltf.get("textures").and_then(Value::as_array).unwrap_or(&empty_vec);
    let images = gltf.get("images").and_then(Value::as_array).unwrap_or(&empty_vec);
    let scenes = gltf.get("scenes").and_then(Value::as_array).unwrap_or(&empty_vec);
    let skins_json = gltf.get("skins").and_then(Value::as_array).unwrap_or(&empty_vec);
    let buffer_views = gltf.get("bufferViews").and_then(Value::as_array).unwrap_or(&empty_vec);
    let scene_idx = gltf.get("scene").and_then(Value::as_u64).unwrap_or(0) as usize;

    let root_nodes: Vec<usize> = if let Some(sc) = scenes.get(scene_idx) {
        sc.get("nodes")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(Value::as_u64)
                    .map(|v| v as usize)
                    .filter(|&i| i < nodes.len())
                    .collect()
            })
            .unwrap_or_default()
    } else {
        (0..nodes.len()).collect()
    };

    let node_worlds = compute_node_world_mats(nodes);

    let mut skin_joint_nodes = HashSet::<usize>::new();
    for sk in skins_json {
        if let Some(joints) = sk.get("joints").and_then(Value::as_array) {
            for j in joints {
                if let Some(ji) = j.as_u64() {
                    skin_joint_nodes.insert(ji as usize);
                }
            }
        }
    }

    let mut bones = Vec::<GlbBone>::new();
    let mut node_to_bone = HashMap::<usize, i32>::new();
    fn visit_bone(
        node_idx: usize,
        parent_world: [f32; 16],
        parent_bone: i32,
        nodes: &[Value],
        skin_joint_nodes: &HashSet<usize>,
        bones: &mut Vec<GlbBone>,
        node_to_bone: &mut HashMap<usize, i32>,
    ) {
        let Some(node) = nodes.get(node_idx) else {
            return;
        };
        let (loc, t, q, s) = node_local_mat4(node);
        let world = mat4_mul(&parent_world, &loc);
        let mut b_idx = -1i32;
        if node.get("mesh").is_none() || skin_joint_nodes.contains(&node_idx) {
            b_idx = bones.len() as i32;
            node_to_bone.insert(node_idx, b_idx);
            bones.push(GlbBone {
                name: node
                    .get("name")
                    .and_then(Value::as_str)
                    .filter(|x| !x.is_empty())
                    .map(ToString::to_string)
                    .unwrap_or_else(|| format!("node_{node_idx}")),
                parent: parent_bone,
                translation: t,
                rotation: q,
                scale: s,
                rest_world: world,
            });
        }
        let next_parent = if b_idx >= 0 { b_idx } else { parent_bone };
        if let Some(ch) = node.get("children").and_then(Value::as_array) {
            for c in ch {
                if let Some(ci) = c.as_u64() {
                    visit_bone(ci as usize, world, next_parent, nodes, skin_joint_nodes, bones, node_to_bone);
                }
            }
        }
    }
    let ident = mat4_identity();
    for &rn in &root_nodes {
        visit_bone(rn, ident, -1, nodes, &skin_joint_nodes, &mut bones, &mut node_to_bone);
    }

    let mut skins = Vec::<GlbSkin>::with_capacity(skins_json.len());
    for sk in skins_json {
        let joints: Vec<usize> = sk
            .get("joints")
            .and_then(Value::as_array)
            .map(|arr| arr.iter().filter_map(Value::as_u64).map(|v| v as usize).collect())
            .unwrap_or_default();
        if joints.is_empty() {
            skins.push(GlbSkin {
                joint_bones: Vec::new(),
                rest_mats: Vec::new(),
            });
            continue;
        }
        let ibm_opt = sk
            .get("inverseBindMatrices")
            .and_then(Value::as_u64)
            .and_then(|ai| read_accessor_f32(&gltf, blob, ai as usize));
        let mut rest_mats = Vec::with_capacity(joints.len() * 16);
        let mut joint_bones = Vec::with_capacity(joints.len());
        let mut neutral_slots = Vec::new();
        for (k, &ji) in joints.iter().enumerate() {
            let bi = node_to_bone.get(&ji).copied().unwrap_or(-1);
            joint_bones.push(bi);
            let ibm = if let Some((ref vals, cnt, _)) = ibm_opt {
                if k < cnt && (k + 1) * 16 <= vals.len() {
                    // Column-major -> row-major transpose.
                    let mut m = [0f32; 16];
                    for col in 0..4 {
                        for row in 0..4 {
                            m[row * 4 + col] = vals[k * 16 + col * 4 + row];
                        }
                    }
                    m
                } else {
                    mat4_identity()
                }
            } else {
                mat4_identity()
            };
            let nw = node_worlds.get(ji).copied().unwrap_or_else(mat4_identity);
            rest_mats.extend_from_slice(&mat4_mul(&nw, &ibm));
            if bi >= 0
                && bones
                    .get(bi as usize)
                    .is_some_and(|b| b.name.to_ascii_lowercase().starts_with("neutral_bone"))
            {
                neutral_slots.push(k);
            }
        }
        if !neutral_slots.is_empty() {
            let non_neutral: Vec<i32> = joint_bones
                .iter()
                .copied()
                .filter(|&bi| {
                    bi >= 0
                        && bones
                            .get(bi as usize)
                            .is_some_and(|b| !b.name.to_ascii_lowercase().starts_with("neutral_bone"))
                })
                .collect();
            let fallback = non_neutral
                .iter()
                .copied()
                .find(|&bi| {
                    matches!(
                        bones[bi as usize].name.to_ascii_lowercase().as_str(),
                        "bip001 head" | "bip002 head" | "bip003 head" | "head" | "head_m"
                    )
                })
                .or_else(|| non_neutral.first().copied())
                .or_else(|| {
                    bones.iter().position(|b| {
                        matches!(
                            b.name.to_ascii_lowercase().as_str(),
                            "bip001 head"
                                | "bip002 head"
                                | "bip003 head"
                                | "head_m"
                                | "bip001 pelvis"
                                | "bip002 pelvis"
                                | "bip003 pelvis"
                                | "root_m"
                                | "pelvis"
                                | "hips"
                        )
                    })
                    .map(|i| i as i32)
                });
            if let Some(fb) = fallback {
                for k in neutral_slots {
                    joint_bones[k] = fb;
                }
            }
        }
        skins.push(GlbSkin {
            joint_bones,
            rest_mats,
        });
    }

    // Collect primitive tasks in exact DFS traversal order matching Python.
    let mut tasks = Vec::<(usize, usize, usize, [f32; 16])>::new();
    fn visit_tasks(
        node_idx: usize,
        parent_mat: [f32; 16],
        nodes: &[Value],
        meshes: &[Value],
        tasks: &mut Vec<(usize, usize, usize, [f32; 16])>,
    ) {
        let Some(node) = nodes.get(node_idx) else {
            return;
        };
        let (loc, _, _, _) = node_local_mat4(node);
        let world = mat4_mul(&parent_mat, &loc);
        if let Some(mi) = node.get("mesh").and_then(Value::as_u64) {
            if let Some(mesh) = meshes.get(mi as usize) {
                if let Some(prims) = mesh.get("primitives").and_then(Value::as_array) {
                    for pi in 0..prims.len() {
                        tasks.push((node_idx, mi as usize, pi, world));
                    }
                }
            }
        }
        if let Some(ch) = node.get("children").and_then(Value::as_array) {
            for c in ch {
                if let Some(ci) = c.as_u64() {
                    visit_tasks(ci as usize, world, nodes, meshes, tasks);
                }
            }
        }
    }
    for &rn in &root_nodes {
        visit_tasks(rn, ident, nodes, meshes, &mut tasks);
    }

    let submeshes: Vec<GlbSubmesh> = tasks
        .par_iter()
        .filter_map(|&(node_idx, mesh_idx, prim_idx, world)| {
            let node = nodes.get(node_idx)?;
            let mesh = meshes.get(mesh_idx)?;
            let prim = mesh.get("primitives")?.get(prim_idx)?;
            let n_name = node.get("name").and_then(Value::as_str).unwrap_or("").to_string();
            let m_name = mesh.get("name").and_then(Value::as_str).unwrap_or("").to_string();

            let mat_idx = prim.get("material").and_then(Value::as_u64).map(|v| v as usize);
            let mat = mat_idx.and_then(|i| materials.get(i));
            let mat_name = mat
                .and_then(|m| m.get("name"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            let hint = format!("{n_name} {m_name} {mat_name}").to_ascii_lowercase();
            if hint.contains("hairshadow") || hint.contains("shadowproxy") {
                return None;
            }

            let attrs = prim.get("attributes")?;
            let pos_acc = attrs.get("POSITION")?.as_u64()? as usize;
            let (pos_raw, n_verts, _) = read_accessor_f32(&gltf, blob, pos_acc)?;
            if pos_raw.len() < n_verts * 3 {
                return None;
            }
            let nrm_raw = attrs
                .get("NORMAL")
                .and_then(Value::as_u64)
                .and_then(|a| read_accessor_f32(&gltf, blob, a as usize));
            let uv_raw = attrs
                .get("TEXCOORD_0")
                .or_else(|| attrs.get("TEXCOORD_1"))
                .and_then(Value::as_u64)
                .and_then(|a| read_accessor_f32(&gltf, blob, a as usize));
            let indices = if let Some(ia) = prim.get("indices").and_then(Value::as_u64) {
                read_accessor_u32(&gltf, blob, ia as usize)?.0
            } else {
                (0..n_verts as u32).collect()
            };

            let skin_idx_opt = node.get("skin").and_then(Value::as_u64).map(|v| v as usize);
            let jnt_acc = attrs.get("JOINTS_0").and_then(Value::as_u64).map(|v| v as usize);
            let wgt_acc = attrs.get("WEIGHTS_0").and_then(Value::as_u64).map(|v| v as usize);
            let use_skin = match (skin_idx_opt, jnt_acc, wgt_acc) {
                (Some(si), Some(ja), Some(wa))
                    if skins.get(si).is_some_and(|s| !s.joint_bones.is_empty()) =>
                {
                    Some((si, ja, wa))
                }
                _ => None,
            };

            let mut sub_skin_idx = -1i32;
            let mut pos_w = vec![0f32; n_verts * 3];
            let mut nrm_w = vec![0f32; n_verts * 3];
            let mut bind_positions = None;
            let mut bind_normals = None;
            let mut skin_joints = None;
            let mut skin_weights = None;

            if let Some((si, ja, wa)) = use_skin {
                if let (Some((jraw, jcnt, jnc)), Some((wraw, wcnt, wnc))) = (
                    read_accessor_u32(&gltf, blob, ja),
                    read_accessor_f32(&gltf, blob, wa),
                ) {
                    let skin = &skins[si];
                    let n_j = skin.joint_bones.len() as u32;
                    let mut j_out = vec![0i32; n_verts * 4];
                    let mut w_out = vec![0f32; n_verts * 4];
                    let mut bp = vec![0f32; n_verts * 3];
                    let mut bn = vec![0f32; n_verts * 3];
                    for v in 0..n_verts {
                        let px = pos_raw[v * 3];
                        let py = pos_raw[v * 3 + 1];
                        let pz = pos_raw[v * 3 + 2];
                        bp[v * 3] = px;
                        bp[v * 3 + 1] = py;
                        bp[v * 3 + 2] = pz;
                        let (nx, ny, nz) = match nrm_raw.as_ref() {
                            Some((nr, nc, _)) if v < *nc => (nr[v * 3], nr[v * 3 + 1], nr[v * 3 + 2]),
                            _ => (0.0, 1.0, 0.0),
                        };
                        bn[v * 3] = nx;
                        bn[v * 3 + 1] = ny;
                        bn[v * 3 + 2] = nz;

                        let mut wsum = 0.0f32;
                        for c in 0..4 {
                            let jv = if v < jcnt && c < jnc { jraw[v * jnc + c] } else { 0 };
                            let wv = if v < wcnt && c < wnc { wraw[v * wnc + c] } else { 0.0 };
                            if jv < n_j && wv > 0.0 {
                                j_out[v * 4 + c] = jv as i32;
                                w_out[v * 4 + c] = wv;
                                wsum += wv;
                            }
                        }
                        if wsum < 1e-8 {
                            w_out[v * 4] = 1.0;
                            wsum = 1.0;
                        }
                        let inv_w = 1.0 / wsum;
                        let mut opx = 0.0f32;
                        let mut opy = 0.0f32;
                        let mut opz = 0.0f32;
                        let mut onx = 0.0f32;
                        let mut ony = 0.0f32;
                        let mut onz = 0.0f32;
                        for c in 0..4 {
                            let w = w_out[v * 4 + c] * inv_w;
                            w_out[v * 4 + c] = w;
                            if w == 0.0 {
                                continue;
                            }
                            let mo = (j_out[v * 4 + c] as usize) * 16;
                            let m = &skin.rest_mats[mo..mo + 16];
                            opx += w * (m[0] * px + m[1] * py + m[2] * pz + m[3]);
                            opy += w * (m[4] * px + m[5] * py + m[6] * pz + m[7]);
                            opz += w * (m[8] * px + m[9] * py + m[10] * pz + m[11]);
                            if nrm_raw.is_some() {
                                onx += w * (m[0] * nx + m[1] * ny + m[2] * nz);
                                ony += w * (m[4] * nx + m[5] * ny + m[6] * nz);
                                onz += w * (m[8] * nx + m[9] * ny + m[10] * nz);
                            }
                        }
                        pos_w[v * 3] = opx;
                        pos_w[v * 3 + 1] = opy;
                        pos_w[v * 3 + 2] = opz;
                        if nrm_raw.is_some() {
                            let len = (onx * onx + ony * ony + onz * onz).sqrt().max(1e-6);
                            nrm_w[v * 3] = onx / len;
                            nrm_w[v * 3 + 1] = ony / len;
                            nrm_w[v * 3 + 2] = onz / len;
                        } else {
                            nrm_w[v * 3 + 1] = 1.0;
                        }
                    }
                    sub_skin_idx = si as i32;
                    bind_positions = Some(bp);
                    bind_normals = Some(bn);
                    skin_joints = Some(j_out);
                    skin_weights = Some(w_out);
                }
            }

            let norm_mat = mat3_inv_transpose(&world);
            if sub_skin_idx < 0 {
                for v in 0..n_verts {
                    let px = pos_raw[v * 3];
                    let py = pos_raw[v * 3 + 1];
                    let pz = pos_raw[v * 3 + 2];
                    pos_w[v * 3] = world[0] * px + world[1] * py + world[2] * pz + world[3];
                    pos_w[v * 3 + 1] = world[4] * px + world[5] * py + world[6] * pz + world[7];
                    pos_w[v * 3 + 2] = world[8] * px + world[9] * py + world[10] * pz + world[11];
                    if let Some((ref nr, nc, _)) = nrm_raw {
                        if v < nc {
                            let nx = nr[v * 3];
                            let ny = nr[v * 3 + 1];
                            let nz = nr[v * 3 + 2];
                            let onx = norm_mat[0] * nx + norm_mat[1] * ny + norm_mat[2] * nz;
                            let ony = norm_mat[3] * nx + norm_mat[4] * ny + norm_mat[5] * nz;
                            let onz = norm_mat[6] * nx + norm_mat[7] * ny + norm_mat[8] * nz;
                            let len = (onx * onx + ony * ony + onz * onz).sqrt().max(1e-6);
                            nrm_w[v * 3] = onx / len;
                            nrm_w[v * 3 + 1] = ony / len;
                            nrm_w[v * 3 + 2] = onz / len;
                            continue;
                        }
                    }
                    nrm_w[v * 3 + 1] = 1.0;
                }
            }

            let uvs = uv_raw.map(|(vals, cnt, nc)| {
                let mut out = vec![0f32; n_verts * 2];
                let lim = cnt.min(n_verts);
                for v in 0..lim {
                    out[v * 2] = vals[v * nc];
                    if nc >= 2 {
                        out[v * 2 + 1] = vals[v * nc + 1];
                    }
                }
                out
            });

            let mut pmin = [f32::INFINITY; 3];
            let mut pmax = [f32::NEG_INFINITY; 3];
            if n_verts > 0 {
                for v in 0..n_verts {
                    for k in 0..3 {
                        let val = pos_w[v * 3 + k];
                        if val < pmin[k] { pmin[k] = val; }
                        if val > pmax[k] { pmax[k] = val; }
                    }
                }
            } else {
                pmin = [0.0; 3];
                pmax = [0.0; 3];
            }
            let center = [
                (pmin[0] + pmax[0]) * 0.5,
                (pmin[1] + pmax[1]) * 0.5,
                (pmin[2] + pmax[2]) * 0.5,
            ];
            let dx = (pmax[0] - pmin[0]) * 0.5;
            let dy = (pmax[1] - pmin[1]) * 0.5;
            let dz = (pmax[2] - pmin[2]) * 0.5;
            let bound_radius = (dx * dx + dy * dy + dz * dz).sqrt().max(0.001);

            let mut color = [0.78f32, 0.80, 0.85, 1.0];
            let mut has_bcf = false;
            let mut alpha_mode = 0u8;
            let mut alpha_cutoff = 0.5f32;
            let mut double_sided = false;
            let mut metallic = 0.0f32;
            let mut roughness = 0.92f32;
            let mut emissive_factor = [0.0f32; 3];
            let mut bct_tex_idx = -1i32;
            let mut bct_src = -1i32;
            let mut em_tex_idx = -1i32;
            let mut em_src = -1i32;

            if let Some(m) = mat {
                alpha_mode = match m
                    .get("alphaMode")
                    .and_then(Value::as_str)
                    .unwrap_or("OPAQUE")
                    .to_ascii_uppercase()
                    .as_str()
                {
                    "MASK" => 1,
                    "BLEND" => 2,
                    _ => 0,
                };
                if let Some(ac) = m.get("alphaCutoff").and_then(Value::as_f64) {
                    alpha_cutoff = ac as f32;
                }
                double_sided = m.get("doubleSided").and_then(Value::as_bool).unwrap_or(false);
                emissive_factor = read_json_vec_f32(m.get("emissiveFactor"), [0.0; 3]);
                if let Some(ei) = m.get("emissiveTexture").and_then(|t| t.get("index")).and_then(Value::as_u64) {
                    em_tex_idx = ei as i32;
                    if let Some(src) = textures.get(ei as usize).and_then(|t| t.get("source")).and_then(Value::as_u64) {
                        em_src = src as i32;
                    }
                }
                if let Some(pbr) = m.get("pbrMetallicRoughness") {
                    if pbr.get("baseColorFactor").is_some() {
                        color = read_json_vec_f32(pbr.get("baseColorFactor"), color);
                        has_bcf = true;
                    }
                    if let Some(mf) = pbr.get("metallicFactor").and_then(Value::as_f64) {
                        metallic = (mf as f32).clamp(0.0, 1.0);
                    }
                    if let Some(rf) = pbr.get("roughnessFactor").and_then(Value::as_f64) {
                        roughness = (rf as f32).clamp(0.05, 1.0);
                    }
                    if let Some(bi) = pbr.get("baseColorTexture").and_then(|t| t.get("index")).and_then(Value::as_u64) {
                        bct_tex_idx = bi as i32;
                        if let Some(src) = textures.get(bi as usize).and_then(|t| t.get("source")).and_then(Value::as_u64) {
                            bct_src = src as i32;
                        }
                    }
                }
            }

            let is_180y_obj = if sub_skin_idx < 0 {
                if let Some(nr) = node.get("rotation").and_then(Value::as_array) {
                    if nr.len() >= 4 {
                        let rx = nr[0].as_f64().unwrap_or(0.0).abs();
                        let ry = nr[1].as_f64().unwrap_or(0.0).abs();
                        let rz = nr[2].as_f64().unwrap_or(0.0).abs();
                        let rw = nr[3].as_f64().unwrap_or(1.0).abs();
                        ry > 0.99 && rx < 0.05 && rz < 0.05 && rw < 0.05
                    } else {
                        false
                    }
                } else {
                    false
                }
            } else {
                false
            };

            let mut morph_targets = Vec::new();
            if let Some(targets) = prim.get("targets").and_then(Value::as_array) {
                let tnames = mesh
                    .get("extras")
                    .and_then(|e| e.get("targetNames"))
                    .and_then(Value::as_array)
                    .or_else(|| {
                        prim.get("extras")
                            .and_then(|e| e.get("targetNames"))
                            .and_then(Value::as_array)
                    });
                for (tidx, tdict) in targets.iter().enumerate() {
                    let Some(pa) = tdict.get("POSITION").and_then(Value::as_u64) else {
                        continue;
                    };
                    let Some((mut td, tcnt, _)) = read_accessor_f32(&gltf, blob, pa as usize) else {
                        continue;
                    };
                    if tcnt != n_verts || td.len() < n_verts * 3 {
                        continue;
                    }
                    if sub_skin_idx < 0 {
                        for v in 0..n_verts {
                            let dx = td[v * 3];
                            let dy = td[v * 3 + 1];
                            let dz = td[v * 3 + 2];
                            td[v * 3] = world[0] * dx + world[1] * dy + world[2] * dz;
                            td[v * 3 + 1] = world[4] * dx + world[5] * dy + world[6] * dz;
                            td[v * 3 + 2] = world[8] * dx + world[9] * dy + world[10] * dz;
                        }
                    }
                    let tname = tnames
                        .and_then(|arr| arr.get(tidx))
                        .and_then(Value::as_str)
                        .map(ToString::to_string)
                        .unwrap_or_else(|| format!("target_{tidx}"));
                    morph_targets.push((tname, td));
                }
            }

            Some(GlbSubmesh {
                node_name: n_name,
                mesh_name: m_name,
                mat_name,
                color,
                has_bcf,
                alpha_mode,
                alpha_cutoff,
                double_sided,
                metallic,
                roughness,
                emissive_factor,
                bct_src,
                em_src,
                bct_tex_idx,
                em_tex_idx,
                skin_idx: sub_skin_idx,
                is_180y_obj,
                center,
                bound_radius,
                pmin,
                pmax,
                positions: pos_w,
                normals: nrm_w,
                uvs,
                indices,
                bind_positions,
                bind_normals,
                skin_joints,
                skin_weights,
                morph_targets,
            })
        })
        .collect();

    // Adaptive texture dim when caller passes 0.
    let eff_max_dim = if max_tex_dim > 0 {
        max_tex_dim
    } else if images.len() > 200 {
        512
    } else if images.len() > 80 {
        1024
    } else {
        2048
    };

    // Decode all referenced embedded PNG images in parallel via Rayon.
    let mut img_caps = BTreeMap::<u32, u32>::new();
    for sm in &submeshes {
        if sm.bct_src >= 0 {
            img_caps.insert(sm.bct_src as u32, eff_max_dim);
        }
        if sm.em_src >= 0 && sm.em_src != sm.bct_src {
            img_caps
                .entry(sm.em_src as u32)
                .or_insert_with(|| eff_max_dim.min(256));
        }
    }
    let img_jobs: Vec<(u32, u32)> = img_caps.into_iter().collect();
    let decoded_images: Vec<GlbImageRgba> = img_jobs
        .par_iter()
        .filter_map(|&(idx, cap)| {
            let img = images.get(idx as usize)?;
            let bv_idx = img.get("bufferView")?.as_u64()? as usize;
            let bv = buffer_views.get(bv_idx)?;
            let off = bv.get("byteOffset").and_then(Value::as_u64).unwrap_or(0) as usize;
            let len = bv.get("byteLength")?.as_u64()? as usize;
            let end = off.checked_add(len)?;
            if end > blob.len() {
                return None;
            }
            decode_embedded_png(idx, &blob[off..end], cap)
        })
        .collect();

    let mut bmin = [f32::INFINITY; 3];
    let mut bmax = [f32::NEG_INFINITY; 3];
    let mut total_verts = 0u32;
    let mut total_tris = 0u32;
    for sm in &submeshes {
        let nv = (sm.positions.len() / 3) as u32;
        total_verts = total_verts.saturating_add(nv);
        total_tris = total_tris.saturating_add((sm.indices.len() / 3) as u32);
        if nv > 0 {
            for k in 0..3 {
                if sm.pmin[k] < bmin[k] { bmin[k] = sm.pmin[k]; }
                if sm.pmax[k] > bmax[k] { bmax[k] = sm.pmax[k]; }
            }
        }
    }
    let (center, radius, bmin_y) = if submeshes.is_empty() || !bmin[0].is_finite() {
        ([0.0; 3], 1.0, 0.0)
    } else {
        let c = [
            (bmin[0] + bmax[0]) * 0.5,
            (bmin[1] + bmax[1]) * 0.5,
            (bmin[2] + bmax[2]) * 0.5,
        ];
        let dx = bmax[0] - bmin[0];
        let dy = bmax[1] - bmin[1];
        let dz = bmax[2] - bmin[2];
        let r = (0.5 * (dx * dx + dy * dy + dz * dz).sqrt()).max(0.05);
        (c, r, bmin[1])
    };

    Ok(DecodedGlbScene {
        center,
        radius,
        bmin_y,
        total_verts,
        total_tris,
        images: decoded_images,
        bones,
        skins,
        submeshes,
    })
}

#[inline]
fn write_str<W: Write>(w: &mut W, s: &str) -> Result<()> {
    let b = s.as_bytes();
    w.write_all(&(b.len() as u32).to_le_bytes())?;
    w.write_all(b)?;
    Ok(())
}

fn write_f32s<W: Write>(w: &mut W, vals: &[f32]) -> Result<()> {
    let mut buf = Vec::with_capacity(vals.len() * 4);
    for &v in vals {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    w.write_all(&buf)?;
    Ok(())
}

fn write_i32s<W: Write>(w: &mut W, vals: &[i32]) -> Result<()> {
    let mut buf = Vec::with_capacity(vals.len() * 4);
    for &v in vals {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    w.write_all(&buf)?;
    Ok(())
}

fn write_u32s<W: Write>(w: &mut W, vals: &[u32]) -> Result<()> {
    let mut buf = Vec::with_capacity(vals.len() * 4);
    for &v in vals {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    w.write_all(&buf)?;
    Ok(())
}

impl DecodedGlbScene {
    /// Serialize the pre-decoded scene into compact little-endian `OGSCEN01` format.
    pub fn write_ogscene<W: Write>(&self, w: &mut W) -> Result<()> {
        w.write_all(OGSCEN_MAGIC)?;
        w.write_all(&OGSCEN_VERSION.to_le_bytes())?;
        write_f32s(w, &self.center)?;
        w.write_all(&self.radius.to_le_bytes())?;
        w.write_all(&self.bmin_y.to_le_bytes())?;
        w.write_all(&self.total_verts.to_le_bytes())?;
        w.write_all(&self.total_tris.to_le_bytes())?;

        w.write_all(&(self.images.len() as u32).to_le_bytes())?;
        for img in &self.images {
            w.write_all(&img.img_idx.to_le_bytes())?;
            w.write_all(&img.width.to_le_bytes())?;
            w.write_all(&img.height.to_le_bytes())?;
            w.write_all(&[img.min_alpha])?;
            w.write_all(&img.mean_alpha.to_le_bytes())?;
            w.write_all(&(img.rgba.len() as u32).to_le_bytes())?;
            w.write_all(&img.rgba)?;
        }

        w.write_all(&(self.bones.len() as u32).to_le_bytes())?;
        for b in &self.bones {
            write_str(w, &b.name)?;
            w.write_all(&b.parent.to_le_bytes())?;
            write_f32s(w, &b.translation)?;
            write_f32s(w, &b.rotation)?;
            write_f32s(w, &b.scale)?;
            write_f32s(w, &b.rest_world)?;
        }

        w.write_all(&(self.skins.len() as u32).to_le_bytes())?;
        for sk in &self.skins {
            w.write_all(&(sk.joint_bones.len() as u32).to_le_bytes())?;
            write_i32s(w, &sk.joint_bones)?;
            write_f32s(w, &sk.rest_mats)?;
        }

        w.write_all(&(self.submeshes.len() as u32).to_le_bytes())?;
        for sm in &self.submeshes {
            write_str(w, &sm.node_name)?;
            write_str(w, &sm.mesh_name)?;
            write_str(w, &sm.mat_name)?;
            write_f32s(w, &sm.color)?;
            w.write_all(&[
                u8::from(sm.has_bcf),
                sm.alpha_mode,
                u8::from(sm.double_sided),
                u8::from(sm.is_180y_obj),
            ])?;
            w.write_all(&sm.alpha_cutoff.to_le_bytes())?;
            w.write_all(&sm.metallic.to_le_bytes())?;
            w.write_all(&sm.roughness.to_le_bytes())?;
            write_f32s(w, &sm.emissive_factor)?;
            w.write_all(&sm.bct_src.to_le_bytes())?;
            w.write_all(&sm.em_src.to_le_bytes())?;
            w.write_all(&sm.bct_tex_idx.to_le_bytes())?;
            w.write_all(&sm.em_tex_idx.to_le_bytes())?;
            w.write_all(&sm.skin_idx.to_le_bytes())?;
            write_f32s(w, &sm.center)?;
            w.write_all(&sm.bound_radius.to_le_bytes())?;
            write_f32s(w, &sm.pmin)?;
            write_f32s(w, &sm.pmax)?;

            let n_verts = (sm.positions.len() / 3) as u32;
            let n_indices = sm.indices.len() as u32;
            let has_uvs = u8::from(sm.uvs.is_some());
            let has_skin = u8::from(
                sm.bind_positions.is_some()
                    && sm.bind_normals.is_some()
                    && sm.skin_joints.is_some()
                    && sm.skin_weights.is_some(),
            );
            w.write_all(&n_verts.to_le_bytes())?;
            w.write_all(&n_indices.to_le_bytes())?;
            w.write_all(&[has_uvs, has_skin])?;
            w.write_all(&(sm.morph_targets.len() as u32).to_le_bytes())?;
            write_f32s(w, &sm.positions)?;
            write_f32s(w, &sm.normals)?;
            if let Some(ref uvs) = sm.uvs {
                write_f32s(w, uvs)?;
            }
            write_u32s(w, &sm.indices)?;
            if has_skin != 0 {
                write_f32s(w, sm.bind_positions.as_deref().unwrap())?;
                write_f32s(w, sm.bind_normals.as_deref().unwrap())?;
                write_i32s(w, sm.skin_joints.as_deref().unwrap())?;
                write_f32s(w, sm.skin_weights.as_deref().unwrap())?;
            }
            for (mname, mdeltas) in &sm.morph_targets {
                write_str(w, mname)?;
                write_f32s(w, mdeltas)?;
            }
        }
        Ok(())
    }

    pub fn save_ogscene(&self, out_path: &Path) -> Result<()> {
        if let Some(parent) = out_path.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)?;
            }
        }
        let tmp = out_path.with_file_name(format!(
            ".{}.{}.tmp",
            out_path
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("scene.ogscene"),
            std::process::id()
        ));
        let res = (|| -> Result<()> {
            let fh = File::create(&tmp)?;
            let mut bw = BufWriter::with_capacity(512 * 1024, fh);
            self.write_ogscene(&mut bw)?;
            bw.flush()?;
            Ok(())
        })();
        if let Err(err) = res {
            let _ = fs::remove_file(&tmp);
            return Err(err);
        }
        atomic_replace_file(&tmp, out_path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn make_2x2_png() -> Vec<u8> {
        let mut out = Vec::new();
        {
            let mut enc = png::Encoder::new(Cursor::new(&mut out), 2, 2);
            enc.set_color(png::ColorType::Rgba);
            enc.set_depth(png::BitDepth::Eight);
            let mut w = enc.write_header().unwrap();
            let pixels = [
                255, 0, 0, 255, 0, 255, 0, 255,
                0, 0, 255, 128, 255, 255, 255, 255,
            ];
            w.write_image_data(&pixels).unwrap();
        }
        out
    }

    fn build_synthetic_glb() -> Vec<u8> {
        let mut bin = Vec::<u8>::new();
        let pos: [f32; 9] = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0];
        let nrm: [f32; 9] = [0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0];
        let uv: [f32; 6] = [0.0, 0.0, 1.0, 0.0, 0.0, 1.0];
        let idx: [u16; 3] = [0, 1, 2];
        let png_bytes = make_2x2_png();

        let pos_off = bin.len();
        for f in pos { bin.extend_from_slice(&f.to_le_bytes()); }
        let nrm_off = bin.len();
        for f in nrm { bin.extend_from_slice(&f.to_le_bytes()); }
        let uv_off = bin.len();
        for f in uv { bin.extend_from_slice(&f.to_le_bytes()); }
        let idx_off = bin.len();
        for u in idx { bin.extend_from_slice(&u.to_le_bytes()); }
        while bin.len() % 4 != 0 { bin.push(0); }
        let png_off = bin.len();
        bin.extend_from_slice(&png_bytes);
        while bin.len() % 4 != 0 { bin.push(0); }

        let gltf = json!({
            "asset": { "version": "2.0" },
            "scene": 0,
            "scenes": [{ "nodes": [0] }],
            "nodes": [{ "name": "TriNode", "mesh": 0, "translation": [2.0, 0.0, 0.0] }],
            "meshes": [{
                "name": "TriMesh",
                "primitives": [{
                    "attributes": { "POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2 },
                    "indices": 3,
                    "material": 0
                }]
            }],
            "materials": [{
                "name": "TestMat",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
                    "baseColorTexture": { "index": 0 }
                }
            }],
            "textures": [{ "source": 0 }],
            "images": [{ "bufferView": 4, "mimeType": "image/png" }],
            "bufferViews": [
                { "buffer": 0, "byteOffset": pos_off, "byteLength": 36 },
                { "buffer": 0, "byteOffset": nrm_off, "byteLength": 36 },
                { "buffer": 0, "byteOffset": uv_off, "byteLength": 24 },
                { "buffer": 0, "byteOffset": idx_off, "byteLength": 6 },
                { "buffer": 0, "byteOffset": png_off, "byteLength": png_bytes.len() }
            ],
            "accessors": [
                { "bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3" },
                { "bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3" },
                { "bufferView": 2, "componentType": 5126, "count": 3, "type": "VEC2" },
                { "bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR" }
            ],
            "buffers": [{ "byteLength": bin.len() }]
        });
        let mut json_bytes = serde_json::to_vec(&gltf).unwrap();
        while json_bytes.len() % 4 != 0 { json_bytes.push(b' '); }

        let total_len = 12 + 8 + json_bytes.len() + 8 + bin.len();
        let mut glb = Vec::with_capacity(total_len);
        glb.extend_from_slice(&GLB_MAGIC.to_le_bytes());
        glb.extend_from_slice(&2u32.to_le_bytes());
        glb.extend_from_slice(&(total_len as u32).to_le_bytes());
        glb.extend_from_slice(&(json_bytes.len() as u32).to_le_bytes());
        glb.extend_from_slice(&CHUNK_JSON.to_le_bytes());
        glb.extend_from_slice(&json_bytes);
        glb.extend_from_slice(&(bin.len() as u32).to_le_bytes());
        glb.extend_from_slice(&CHUNK_BIN.to_le_bytes());
        glb.extend_from_slice(&bin);
        glb
    }

    #[test]
    fn decodes_synthetic_glb_with_png_and_writes_ogscene() {
        let glb = build_synthetic_glb();
        let sc = decode_glb_bytes_to_scene(&glb, 2048).unwrap();
        assert_eq!(sc.submeshes.len(), 1);
        assert_eq!(sc.total_verts, 3);
        assert_eq!(sc.total_tris, 1);
        assert_eq!(sc.images.len(), 1);
        assert_eq!(sc.images[0].width, 2);
        assert_eq!(sc.images[0].min_alpha, 128);
        assert!((sc.submeshes[0].positions[0] - 2.0).abs() < 1e-6);

        let mut out = Vec::new();
        sc.write_ogscene(&mut out).unwrap();
        assert_eq!(&out[..8], OGSCEN_MAGIC);
        assert_eq!(read_u32_le(&out, 8), 1);
    }
}
