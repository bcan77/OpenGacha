//! Native multi-chunk binary glTF 2.0 (`.glb`) merger (Phase 11A).
//!
//! Mirrors `openzenless/exporters.py::_merge_glbs()` with exact deduplication of samplers,
//! images (`(len, xxh64)` + byte-exact comparison), textures, non-image bufferViews, and
//! co-planar duplicate mesh culling across non-animated chunks.

use std::collections::{HashMap, HashSet};
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};

use serde::Serialize;
use serde_json::{json, Map, Value};

use crate::hash::xxh64;
use crate::{atomic_replace_file, OgError, Result};

const GLB_MAGIC: u32 = 0x4654_6C67; // "glTF"
const CHUNK_JSON: u32 = 0x4E4F_534A; // "JSON"
const CHUNK_BIN: u32 = 0x004E_4942; // "BIN\0"

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct GlbMergeStats {
    pub chunks: usize,
    pub images: usize,
    pub textures: usize,
    pub samplers: usize,
    pub nodes: usize,
    pub meshes: usize,
    pub materials: usize,
    pub culled_mesh_nodes: usize,
    pub bin_bytes: usize,
}

fn canonical_json(v: &Value) -> String {
    match v {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort_unstable();
            let mut out = String::from("{");
            for (i, k) in keys.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                out.push_str(&serde_json::to_string(k).unwrap_or_default());
                out.push(':');
                out.push_str(&canonical_json(&map[*k]));
            }
            out.push('}');
            out
        }
        Value::Array(arr) => {
            let mut out = String::from("[");
            for (i, item) in arr.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                out.push_str(&canonical_json(item));
            }
            out.push(']');
            out
        }
        _ => serde_json::to_string(v).unwrap_or_default(),
    }
}

fn remap_tex_refs(v: &mut Value, tex_map: &HashMap<usize, usize>) {
    match v {
        Value::Object(map) => {
            for (k, val) in map.iter_mut() {
                if k.ends_with("Texture") {
                    if let Value::Object(tmap) = val {
                        if let Some(old_i) = tmap.get("index").and_then(Value::as_u64) {
                            if let Some(&new_i) = tex_map.get(&(old_i as usize)) {
                                tmap.insert("index".to_string(), json!(new_i));
                            }
                            continue;
                        }
                    }
                }
                remap_tex_refs(val, tex_map);
            }
        }
        Value::Array(arr) => {
            for item in arr.iter_mut() {
                remap_tex_refs(item, tex_map);
            }
        }
        _ => {}
    }
}

/// Strip trailing Blender/Unity duplicate suffixes (`.\d+` or `\s*\(\d+\)`) from lowercased name.
fn strip_mesh_suffix(name: &str) -> String {
    let low = name.to_ascii_lowercase();
    let bytes = low.as_bytes();
    if bytes.is_empty() {
        return String::new();
    }
    // Check trailing `.\d+`
    if let Some(dot) = low.rfind('.') {
        let tail = &bytes[dot + 1..];
        if !tail.is_empty() && tail.iter().all(|b| b.is_ascii_digit()) {
            return low[..dot].trim().to_string();
        }
    }
    // Check trailing `\s*\(\d+\)`
    if bytes.last() == Some(&b')') {
        if let Some(open) = low.rfind('(') {
            let inner = &bytes[open + 1..bytes.len() - 1];
            if !inner.is_empty() && inner.iter().all(|b| b.is_ascii_digit()) {
                return low[..open].trim().to_string();
            }
        }
    }
    low.trim().to_string()
}

fn mat4_from_node(nd: &Map<String, Value>) -> [[f64; 4]; 4] {
    if let Some(arr) = nd.get("matrix").and_then(Value::as_array) {
        if arr.len() >= 16 {
            let m = |i: usize| arr[i].as_f64().unwrap_or(0.0);
            return [
                [m(0), m(4), m(8), m(12)],
                [m(1), m(5), m(9), m(13)],
                [m(2), m(6), m(10), m(14)],
                [m(3), m(7), m(11), m(15)],
            ];
        }
    }
    let read_arr = |key: &str, idx: usize, def: f64| -> f64 {
        nd.get(key)
            .and_then(Value::as_array)
            .and_then(|a| a.get(idx))
            .and_then(Value::as_f64)
            .unwrap_or(def)
    };
    let (tx, ty, tz) = (
        read_arr("translation", 0, 0.0),
        read_arr("translation", 1, 0.0),
        read_arr("translation", 2, 0.0),
    );
    let (x, y, z, w) = (
        read_arr("rotation", 0, 0.0),
        read_arr("rotation", 1, 0.0),
        read_arr("rotation", 2, 0.0),
        read_arr("rotation", 3, 1.0),
    );
    let (sx, sy, sz) = (
        read_arr("scale", 0, 1.0),
        read_arr("scale", 1, 1.0),
        read_arr("scale", 2, 1.0),
    );
    let (xx, yy, zz) = (x * x, y * y, z * z);
    let (xy, xz, yz) = (x * y, x * z, y * z);
    let (xw, yw, zw) = (x * w, y * w, z * w);
    [
        [(1.0 - 2.0 * (yy + zz)) * sx, (2.0 * (xy - zw)) * sy, (2.0 * (xz + yw)) * sz, tx],
        [(2.0 * (xy + zw)) * sx, (1.0 - 2.0 * (xx + zz)) * sy, (2.0 * (yz - xw)) * sz, ty],
        [(2.0 * (xz - yw)) * sx, (2.0 * (yz + xw)) * sy, (1.0 - 2.0 * (xx + yy)) * sz, tz],
        [0.0, 0.0, 0.0, 1.0],
    ]
}

fn mat4_mul(a: &[[f64; 4]; 4], b: &[[f64; 4]; 4]) -> [[f64; 4]; 4] {
    let mut out = [[0.0f64; 4]; 4];
    for r in 0..4 {
        for c in 0..4 {
            out[r][c] = a[r][0] * b[0][c]
                + a[r][1] * b[1][c]
                + a[r][2] * b[2][c]
                + a[r][3] * b[3][c];
        }
    }
    out
}

#[inline]
fn round4_i64(v: f64) -> i64 {
    let r = (v * 10_000.0).round() as i64;
    if r == 0 { 0 } else { r }
}

fn parse_glb_chunks<'a>(raw: &'a [u8], label: &str) -> Result<(Value, &'a [u8])> {
    if raw.len() < 12 {
        return Err(OgError::InvalidFormat(format!("Truncated GLB header in {label}")));
    }
    let magic = u32::from_le_bytes(raw[0..4].try_into().unwrap());
    if magic != GLB_MAGIC {
        return Err(OgError::InvalidFormat(format!("Invalid GLB magic in {label}")));
    }
    let total_len = (u32::from_le_bytes(raw[8..12].try_into().unwrap()) as usize).min(raw.len());
    let mut pos = 12usize;
    let mut jdata = Value::Object(Map::new());
    let mut bdata: &'a [u8] = &[];
    while pos + 8 <= total_len {
        let clen = u32::from_le_bytes(raw[pos..pos + 4].try_into().unwrap()) as usize;
        let ctype = u32::from_le_bytes(raw[pos + 4..pos + 8].try_into().unwrap());
        pos += 8;
        let end = pos.saturating_add(clen).min(raw.len());
        let payload = &raw[pos..end];
        pos = end;
        if ctype == CHUNK_JSON {
            jdata = serde_json::from_slice(payload)?;
        } else if ctype == CHUNK_BIN {
            bdata = payload;
        }
    }
    Ok((jdata, bdata))
}

#[inline]
fn append_bin(bin_buf: &mut Vec<u8>, bytes: &[u8]) -> (usize, usize) {
    let off = bin_buf.len();
    let ln = bytes.len();
    bin_buf.extend_from_slice(bytes);
    let pad = (4 - (ln & 3)) & 3;
    if pad > 0 {
        bin_buf.resize(bin_buf.len() + pad, 0);
    }
    (off, ln)
}

#[inline]
fn read_vec3(v: &Value) -> Option<[f64; 3]> {
    let a = v.as_array()?;
    if a.len() < 3 {
        return None;
    }
    Some([a[0].as_f64()?, a[1].as_f64()?, a[2].as_f64()?])
}

/// Merge multiple GLB payloads in memory into a single deduplicated GLB binary.
pub fn merge_glb_bytes(chunks: &[&[u8]]) -> Result<(Vec<u8>, GlbMergeStats)> {
    if chunks.is_empty() {
        return Err(OgError::InvalidFormat("No GLB chunks provided to merge".into()));
    }

    let mut asset = json!({"version": "2.0", "generator": "OpenGacha GLB Merger"});
    let mut ext_used: Vec<String> = Vec::new();
    let mut ext_used_set: HashSet<String> = HashSet::new();
    let mut ext_req: Vec<String> = Vec::new();
    let mut ext_req_set: HashSet<String> = HashSet::new();
    let mut scene_nodes: Vec<usize> = Vec::new();

    let mut nodes: Vec<Value> = Vec::new();
    let mut meshes: Vec<Value> = Vec::new();
    let mut materials: Vec<Value> = Vec::new();
    let mut textures: Vec<Value> = Vec::new();
    let mut images: Vec<Value> = Vec::new();
    let mut samplers: Vec<Value> = Vec::new();
    let mut accessors: Vec<Value> = Vec::new();
    let mut buffer_views: Vec<Value> = Vec::new();
    let mut skins: Vec<Value> = Vec::new();
    let mut animations: Vec<Value> = Vec::new();
    let mut cameras: Vec<Value> = Vec::new();

    let mut img_hash_to_idx: HashMap<(usize, u64), Vec<(usize, usize, usize)>> = HashMap::new();
    let mut sampler_to_idx: HashMap<String, usize> = HashMap::new();
    let mut tex_to_idx: HashMap<(Option<usize>, Option<usize>, String), usize> = HashMap::new();
    let mut seen_chunk_geo: HashSet<(String, usize, [i64; 6])> = HashSet::new();
    let mut culled_mesh_nodes = 0usize;
    let mut bin_buf: Vec<u8> = Vec::new();

    for (cidx, raw) in chunks.iter().enumerate() {
        let (jdata, bdata) = parse_glb_chunks(raw, &format!("chunk[{cidx}]"))?;
        let jmap = match jdata.as_object() {
            Some(m) => m,
            None => continue,
        };
        if cidx == 0 {
            if let Some(a) = jmap.get("asset") {
                asset = a.clone();
            }
        }
        if let Some(arr) = jmap.get("extensionsUsed").and_then(Value::as_array) {
            for e in arr.iter().filter_map(Value::as_str) {
                if ext_used_set.insert(e.to_string()) {
                    ext_used.push(e.to_string());
                }
            }
        }
        if let Some(arr) = jmap.get("extensionsRequired").and_then(Value::as_array) {
            for e in arr.iter().filter_map(Value::as_str) {
                if ext_req_set.insert(e.to_string()) {
                    ext_req.push(e.to_string());
                }
            }
        }

        let empty_vec: Vec<Value> = Vec::new();
        let c_bvs = jmap.get("bufferViews").and_then(Value::as_array).unwrap_or(&empty_vec);

        let mut samp_map: HashMap<usize, usize> = HashMap::new();
        for (i, s) in jmap.get("samplers").and_then(Value::as_array).unwrap_or(&empty_vec).iter().enumerate() {
            let sk = canonical_json(s);
            let n_idx = *sampler_to_idx.entry(sk).or_insert_with(|| {
                let idx = samplers.len();
                samplers.push(s.clone());
                idx
            });
            samp_map.insert(i, n_idx);
        }

        let mut img_bv_indices: HashSet<usize> = HashSet::new();
        let mut img_map: HashMap<usize, usize> = HashMap::new();
        for (i, im) in jmap.get("images").and_then(Value::as_array).unwrap_or(&empty_vec).iter().enumerate() {
            let mut im_copy = im.clone();
            if let Some(obv) = im.get("bufferView").and_then(Value::as_u64).map(|v| v as usize) {
                img_bv_indices.insert(obv);
                if let Some(bv) = c_bvs.get(obv).and_then(Value::as_object) {
                    let boff = bv.get("byteOffset").and_then(Value::as_u64).unwrap_or(0) as usize;
                    let blen = bv.get("byteLength").and_then(Value::as_u64).unwrap_or(0) as usize;
                    let end = boff.saturating_add(blen).min(bdata.len());
                    let img_bytes = if boff <= bdata.len() { &bdata[boff..end] } else { &[] };
                    let key = (img_bytes.len(), xxh64(img_bytes, 0));
                    let found = img_hash_to_idx.get(&key).and_then(|cands| {
                        cands.iter().find_map(|&(idx, off, len)| {
                            if off + len <= bin_buf.len() && &bin_buf[off..off + len] == img_bytes {
                                Some(idx)
                            } else {
                                None
                            }
                        })
                    });
                    if let Some(existing_idx) = found {
                        img_map.insert(i, existing_idx);
                        continue;
                    }
                    let (noff, nlen) = append_bin(&mut bin_buf, img_bytes);
                    let nbv_idx = buffer_views.len();
                    buffer_views.push(json!({"buffer": 0, "byteOffset": noff, "byteLength": nlen}));
                    if let Some(m) = im_copy.as_object_mut() {
                        m.insert("bufferView".to_string(), json!(nbv_idx));
                    }
                    let n_idx = images.len();
                    images.push(im_copy);
                    img_hash_to_idx.entry(key).or_default().push((n_idx, noff, nlen));
                    img_map.insert(i, n_idx);
                    continue;
                }
            }
            let n_idx = images.len();
            images.push(im_copy);
            img_map.insert(i, n_idx);
        }

        let mut tex_map: HashMap<usize, usize> = HashMap::new();
        for (i, tx) in jmap.get("textures").and_then(Value::as_array).unwrap_or(&empty_vec).iter().enumerate() {
            let mut tx_copy = tx.clone();
            if let Some(m) = tx_copy.as_object_mut() {
                if let Some(src) = m.get("source").and_then(Value::as_u64).map(|v| v as usize) {
                    if let Some(&ns) = img_map.get(&src) {
                        m.insert("source".to_string(), json!(ns));
                    }
                }
                if let Some(sm) = m.get("sampler").and_then(Value::as_u64).map(|v| v as usize) {
                    if let Some(&ns) = samp_map.get(&sm) {
                        m.insert("sampler".to_string(), json!(ns));
                    }
                }
            }
            let src_k = tx_copy.get("source").and_then(Value::as_u64).map(|v| v as usize);
            let smp_k = tx_copy.get("sampler").and_then(Value::as_u64).map(|v| v as usize);
            let ext_k = tx_copy
                .get("extensions")
                .map(canonical_json)
                .unwrap_or_else(|| "null".to_string());
            let tkey = (src_k, smp_k, ext_k);
            let n_idx = *tex_to_idx.entry(tkey).or_insert_with(|| {
                let idx = textures.len();
                textures.push(tx_copy);
                idx
            });
            tex_map.insert(i, n_idx);
        }

        let mut bv_map: HashMap<usize, usize> = HashMap::new();
        for (i, bv) in c_bvs.iter().enumerate() {
            if img_bv_indices.contains(&i) {
                continue;
            }
            let boff = bv.get("byteOffset").and_then(Value::as_u64).unwrap_or(0) as usize;
            let blen = bv.get("byteLength").and_then(Value::as_u64).unwrap_or(0) as usize;
            let end = boff.saturating_add(blen).min(bdata.len());
            let slice = if boff <= bdata.len() { &bdata[boff..end] } else { &[] };
            let (noff, nlen) = append_bin(&mut bin_buf, slice);
            let mut nbv = bv.clone();
            if let Some(m) = nbv.as_object_mut() {
                m.insert("buffer".to_string(), json!(0));
                m.insert("byteOffset".to_string(), json!(noff));
                m.insert("byteLength".to_string(), json!(nlen));
            }
            bv_map.insert(i, buffer_views.len());
            buffer_views.push(nbv);
        }

        let acc_base = accessors.len();
        let c_accs = jmap.get("accessors").and_then(Value::as_array).unwrap_or(&empty_vec);
        for acc in c_accs {
            let mut ac = acc.clone();
            if let Some(m) = ac.as_object_mut() {
                if let Some(bv_i) = m.get("bufferView").and_then(Value::as_u64).map(|v| v as usize) {
                    if let Some(&nbv) = bv_map.get(&bv_i) {
                        m.insert("bufferView".to_string(), json!(nbv));
                    }
                }
                if let Some(sp) = m.get_mut("sparse").and_then(Value::as_object_mut) {
                    for sub in ["indices", "values"] {
                        if let Some(sm) = sp.get_mut(sub).and_then(Value::as_object_mut) {
                            if let Some(bv_i) = sm.get("bufferView").and_then(Value::as_u64).map(|v| v as usize) {
                                if let Some(&nbv) = bv_map.get(&bv_i) {
                                    sm.insert("bufferView".to_string(), json!(nbv));
                                }
                            }
                        }
                    }
                }
            }
            accessors.push(ac);
        }

        let mat_base = materials.len();
        for mat in jmap.get("materials").and_then(Value::as_array).unwrap_or(&empty_vec) {
            let mut mc = mat.clone();
            remap_tex_refs(&mut mc, &tex_map);
            materials.push(mc);
        }

        let mesh_base = meshes.len();
        let c_meshes = jmap.get("meshes").and_then(Value::as_array).unwrap_or(&empty_vec);
        for mesh in c_meshes {
            let mut ms = mesh.clone();
            if let Some(prims) = ms.as_object_mut().and_then(|m| m.get_mut("primitives")).and_then(Value::as_array_mut) {
                for pr in prims.iter_mut() {
                    if let Some(pm) = pr.as_object_mut() {
                        if let Some(attrs) = pm.get_mut("attributes").and_then(Value::as_object_mut) {
                            for v in attrs.values_mut() {
                                if let Some(idx) = v.as_u64() {
                                    *v = json!(idx as usize + acc_base);
                                }
                            }
                        }
                        if let Some(idx) = pm.get("indices").and_then(Value::as_u64) {
                            pm.insert("indices".to_string(), json!(idx as usize + acc_base));
                        }
                        if let Some(idx) = pm.get("material").and_then(Value::as_u64) {
                            pm.insert("material".to_string(), json!(idx as usize + mat_base));
                        }
                        if let Some(targets) = pm.get_mut("targets").and_then(Value::as_array_mut) {
                            for tg in targets.iter_mut() {
                                if let Some(tm) = tg.as_object_mut() {
                                    for v in tm.values_mut() {
                                        if let Some(idx) = v.as_u64() {
                                            *v = json!(idx as usize + acc_base);
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            meshes.push(ms);
        }

        let cam_base = cameras.len();
        for cam in jmap.get("cameras").and_then(Value::as_array).unwrap_or(&empty_vec) {
            cameras.push(cam.clone());
        }

        let c_scenes = jmap.get("scenes").and_then(Value::as_array).unwrap_or(&empty_vec);
        let c_sidx = jmap.get("scene").and_then(Value::as_u64).unwrap_or(0) as usize;
        let c_nodes = jmap.get("nodes").and_then(Value::as_array).unwrap_or(&empty_vec);
        let c_anims = jmap.get("animations").and_then(Value::as_array).unwrap_or(&empty_vec);

        let mut skipped_mesh_nodes: HashSet<usize> = HashSet::new();
        if c_anims.is_empty() && c_sidx < c_scenes.len() {
            let mut mesh_bounds: Vec<(String, usize, Option<([f64; 3], [f64; 3])>)> = Vec::with_capacity(c_meshes.len());
            for cm in c_meshes {
                let bm = strip_mesh_suffix(cm.get("name").and_then(Value::as_str).unwrap_or(""));
                let mut lmin = [f64::INFINITY; 3];
                let mut lmax = [f64::NEG_INFINITY; 3];
                let mut has_b = false;
                let mut tris = 0usize;
                for pr in cm.get("primitives").and_then(Value::as_array).unwrap_or(&empty_vec) {
                    if let Some(pa_idx) = pr
                        .get("attributes")
                        .and_then(|a| a.get("POSITION"))
                        .and_then(Value::as_u64)
                        .map(|v| v as usize)
                    {
                        if let Some(pa) = c_accs.get(pa_idx) {
                            if let (Some(mn), Some(mx)) = (
                                pa.get("min").and_then(read_vec3),
                                pa.get("max").and_then(read_vec3),
                            ) {
                                has_b = true;
                                for k in 0..3 {
                                    lmin[k] = lmin[k].min(mn[k]);
                                    lmax[k] = lmax[k].max(mx[k]);
                                }
                            }
                        }
                    }
                    if let Some(ii) = pr.get("indices").and_then(Value::as_u64).map(|v| v as usize) {
                        if let Some(ia) = c_accs.get(ii) {
                            tris += ia.get("count").and_then(Value::as_u64).unwrap_or(0) as usize / 3;
                        }
                    }
                }
                mesh_bounds.push((bm, tris, if has_b { Some((lmin, lmax)) } else { None }));
            }

            let ident = [
                [1.0, 0.0, 0.0, 0.0],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
                [0.0, 0.0, 0.0, 1.0],
            ];
            let mut stack: Vec<(usize, [[f64; 4]; 4])> = Vec::new();
            if let Some(roots) = c_scenes[c_sidx].get("nodes").and_then(Value::as_array) {
                for rn in roots.iter().rev() {
                    if let Some(idx) = rn.as_u64() {
                        stack.push((idx as usize, ident));
                    }
                }
            }
            while let Some((ni, pm)) = stack.pop() {
                let Some(cnd) = c_nodes.get(ni).and_then(Value::as_object) else {
                    continue;
                };
                let wm = mat4_mul(&pm, &mat4_from_node(cnd));
                if let Some(mi) = cnd.get("mesh").and_then(Value::as_u64).map(|v| v as usize) {
                    if let Some((bm, tris, Some((lmin, lmax)))) = mesh_bounds.get(mi) {
                        if *tris > 0 {
                            let mut wmin = [f64::INFINITY; 3];
                            let mut wmax = [f64::NEG_INFINITY; 3];
                            for &cx in &[lmin[0], lmax[0]] {
                                for &cy in &[lmin[1], lmax[1]] {
                                    for &cz in &[lmin[2], lmax[2]] {
                                        for k in 0..3 {
                                            let w = wm[k][0] * cx + wm[k][1] * cy + wm[k][2] * cz + wm[k][3];
                                            wmin[k] = wmin[k].min(w);
                                            wmax[k] = wmax[k].max(w);
                                        }
                                    }
                                }
                            }
                            let gkey = (
                                bm.clone(),
                                *tris,
                                [
                                    round4_i64(wmin[0]),
                                    round4_i64(wmin[1]),
                                    round4_i64(wmin[2]),
                                    round4_i64(wmax[0]),
                                    round4_i64(wmax[1]),
                                    round4_i64(wmax[2]),
                                ],
                            );
                            if !seen_chunk_geo.insert(gkey) {
                                skipped_mesh_nodes.insert(ni);
                                culled_mesh_nodes += 1;
                            }
                        }
                    }
                }
                if let Some(ch_arr) = cnd.get("children").and_then(Value::as_array) {
                    for ch in ch_arr.iter().rev() {
                        if let Some(ci) = ch.as_u64() {
                            stack.push((ci as usize, wm));
                        }
                    }
                }
            }
        }

        let node_base = nodes.len();
        let skin_base = skins.len();
        for (ni, nd) in c_nodes.iter().enumerate() {
            let mut nc = nd.clone();
            if let Some(m) = nc.as_object_mut() {
                if let Some(ch) = m.get_mut("children").and_then(Value::as_array_mut) {
                    for v in ch.iter_mut() {
                        if let Some(idx) = v.as_u64() {
                            *v = json!(idx as usize + node_base);
                        }
                    }
                }
                if skipped_mesh_nodes.contains(&ni) {
                    m.remove("mesh");
                } else if let Some(idx) = m.get("mesh").and_then(Value::as_u64) {
                    m.insert("mesh".to_string(), json!(idx as usize + mesh_base));
                }
                if let Some(idx) = m.get("skin").and_then(Value::as_u64) {
                    m.insert("skin".to_string(), json!(idx as usize + skin_base));
                }
                if let Some(idx) = m.get("camera").and_then(Value::as_u64) {
                    m.insert("camera".to_string(), json!(idx as usize + cam_base));
                }
            }
            nodes.push(nc);
        }

        for sk in jmap.get("skins").and_then(Value::as_array).unwrap_or(&empty_vec) {
            let mut sc = sk.clone();
            if let Some(m) = sc.as_object_mut() {
                if let Some(idx) = m.get("inverseBindMatrices").and_then(Value::as_u64) {
                    m.insert("inverseBindMatrices".to_string(), json!(idx as usize + acc_base));
                }
                if let Some(idx) = m.get("skeleton").and_then(Value::as_u64) {
                    m.insert("skeleton".to_string(), json!(idx as usize + node_base));
                }
                if let Some(joints) = m.get_mut("joints").and_then(Value::as_array_mut) {
                    for v in joints.iter_mut() {
                        if let Some(idx) = v.as_u64() {
                            *v = json!(idx as usize + node_base);
                        }
                    }
                }
            }
            skins.push(sc);
        }

        for an in c_anims {
            let mut ac = an.clone();
            if let Some(m) = ac.as_object_mut() {
                if let Some(smps) = m.get_mut("samplers").and_then(Value::as_array_mut) {
                    for sm in smps.iter_mut() {
                        if let Some(smm) = sm.as_object_mut() {
                            if let Some(idx) = smm.get("input").and_then(Value::as_u64) {
                                smm.insert("input".to_string(), json!(idx as usize + acc_base));
                            }
                            if let Some(idx) = smm.get("output").and_then(Value::as_u64) {
                                smm.insert("output".to_string(), json!(idx as usize + acc_base));
                            }
                        }
                    }
                }
                if let Some(chs) = m.get_mut("channels").and_then(Value::as_array_mut) {
                    for ch in chs.iter_mut() {
                        if let Some(tg) = ch.as_object_mut().and_then(|c| c.get_mut("target")).and_then(Value::as_object_mut) {
                            if let Some(idx) = tg.get("node").and_then(Value::as_u64) {
                                tg.insert("node".to_string(), json!(idx as usize + node_base));
                            }
                        }
                    }
                }
            }
            animations.push(ac);
        }

        if c_sidx < c_scenes.len() {
            if let Some(roots) = c_scenes[c_sidx].get("nodes").and_then(Value::as_array) {
                for rn in roots {
                    if let Some(idx) = rn.as_u64() {
                        scene_nodes.push(idx as usize + node_base);
                    }
                }
            }
        }
    }

    let mut merged = Map::new();
    merged.insert("asset".to_string(), asset);
    merged.insert("scene".to_string(), json!(0));
    merged.insert("scenes".to_string(), json!([{"nodes": scene_nodes}]));
    if !ext_used.is_empty() {
        merged.insert("extensionsUsed".to_string(), json!(ext_used));
    }
    if !ext_req.is_empty() {
        merged.insert("extensionsRequired".to_string(), json!(ext_req));
    }
    let stats = GlbMergeStats {
        chunks: chunks.len(),
        images: images.len(),
        textures: textures.len(),
        samplers: samplers.len(),
        nodes: nodes.len(),
        meshes: meshes.len(),
        materials: materials.len(),
        culled_mesh_nodes,
        bin_bytes: bin_buf.len(),
    };
    for (k, arr) in [
        ("nodes", nodes),
        ("meshes", meshes),
        ("materials", materials),
        ("textures", textures),
        ("images", images),
        ("samplers", samplers),
        ("accessors", accessors),
        ("bufferViews", buffer_views),
        ("skins", skins),
        ("animations", animations),
        ("cameras", cameras),
    ] {
        if !arr.is_empty() {
            merged.insert(k.to_string(), Value::Array(arr));
        }
    }
    if !bin_buf.is_empty() {
        merged.insert("buffers".to_string(), json!([{"byteLength": bin_buf.len()}]));
    }

    let mut json_bytes = serde_json::to_vec(&Value::Object(merged))?;
    let jpad = (4 - (json_bytes.len() & 3)) & 3;
    if jpad > 0 {
        json_bytes.resize(json_bytes.len() + jpad, b' ');
    }
    let has_bin = !bin_buf.is_empty();
    let total_glb = 12 + 8 + json_bytes.len() + if has_bin { 8 + bin_buf.len() } else { 0 };
    let mut out = Vec::with_capacity(total_glb);
    out.extend_from_slice(&GLB_MAGIC.to_le_bytes());
    out.extend_from_slice(&2u32.to_le_bytes());
    out.extend_from_slice(&(total_glb as u32).to_le_bytes());
    out.extend_from_slice(&(json_bytes.len() as u32).to_le_bytes());
    out.extend_from_slice(&CHUNK_JSON.to_le_bytes());
    out.extend_from_slice(&json_bytes);
    if has_bin {
        out.extend_from_slice(&(bin_buf.len() as u32).to_le_bytes());
        out.extend_from_slice(&CHUNK_BIN.to_le_bytes());
        out.extend_from_slice(&bin_buf);
    }
    Ok((out, stats))
}

/// Merge multiple `.glb` files on disk and atomically write the combined GLB to `out_path`.
pub fn merge_glb_files(chunk_paths: &[PathBuf], out_path: &Path) -> Result<GlbMergeStats> {
    if chunk_paths.is_empty() {
        return Err(OgError::InvalidFormat("No GLB chunk files specified".into()));
    }
    let mut raw_chunks: Vec<Vec<u8>> = Vec::with_capacity(chunk_paths.len());
    for cp in chunk_paths {
        raw_chunks.push(fs::read(cp)?);
    }
    let slices: Vec<&[u8]> = raw_chunks.iter().map(Vec::as_slice).collect();
    let (merged, stats) = merge_glb_bytes(&slices)?;
    if let Some(par) = out_path.parent() {
        if !par.as_os_str().is_empty() {
            fs::create_dir_all(par)?;
        }
    }
    let tmp = out_path.with_extension("glb.tmp");
    {
        let f = File::create(&tmp)?;
        let mut w = BufWriter::with_capacity(1 << 20, f);
        w.write_all(&merged)?;
        w.flush()?;
    }
    atomic_replace_file(&tmp, out_path)?;
    Ok(stats)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn build_glb(doc: Value, bin: &[u8]) -> Vec<u8> {
        let mut jb = serde_json::to_vec(&doc).unwrap();
        let jpad = (4 - (jb.len() & 3)) & 3;
        jb.resize(jb.len() + jpad, b' ');
        let mut bb = bin.to_vec();
        let bpad = (4 - (bb.len() & 3)) & 3;
        bb.resize(bb.len() + bpad, 0);
        let total = 12 + 8 + jb.len() + if bb.is_empty() { 0 } else { 8 + bb.len() };
        let mut out = Vec::with_capacity(total);
        out.extend_from_slice(&GLB_MAGIC.to_le_bytes());
        out.extend_from_slice(&2u32.to_le_bytes());
        out.extend_from_slice(&(total as u32).to_le_bytes());
        out.extend_from_slice(&(jb.len() as u32).to_le_bytes());
        out.extend_from_slice(&CHUNK_JSON.to_le_bytes());
        out.extend_from_slice(&jb);
        if !bb.is_empty() {
            out.extend_from_slice(&(bb.len() as u32).to_le_bytes());
            out.extend_from_slice(&CHUNK_BIN.to_le_bytes());
            out.extend_from_slice(&bb);
        }
        out
    }

    #[test]
    fn merges_dedups_images_samplers_textures_and_culls_coplanar_mesh() {
        let img = b"\x89PNG\r\n\x1a\nFAKEIMG1";
        let pos: [f32; 9] = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0];
        let idx: [u16; 3] = [0, 1, 2];
        let mut bin = Vec::new();
        let (img_off, img_len) = append_bin(&mut bin, img);
        let pos_bytes: Vec<u8> = pos.iter().flat_map(|v| v.to_le_bytes()).collect();
        let (pos_off, pos_len) = append_bin(&mut bin, &pos_bytes);
        let idx_bytes: Vec<u8> = idx.iter().flat_map(|v| v.to_le_bytes()).collect();
        let (idx_off, idx_len) = append_bin(&mut bin, &idx_bytes);

        let make_doc = |mesh_name: &str, tx: f64| {
            json!({
                "asset": {"version": "2.0"},
                "scene": 0,
                "scenes": [{"nodes": [0]}],
                "nodes": [{"name": "N", "mesh": 0, "translation": [tx, 0.0, 0.0]}],
                "meshes": [{"name": mesh_name, "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
                "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
                "textures": [{"source": 0, "sampler": 0}],
                "images": [{"bufferView": 0, "mimeType": "image/png"}],
                "samplers": [{"magFilter": 9729, "wrapS": 10497}],
                "bufferViews": [
                    {"buffer": 0, "byteOffset": img_off, "byteLength": img_len},
                    {"buffer": 0, "byteOffset": pos_off, "byteLength": pos_len},
                    {"buffer": 0, "byteOffset": idx_off, "byteLength": idx_len}
                ],
                "accessors": [
                    {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 0.0]},
                    {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"}
                ],
                "buffers": [{"byteLength": bin.len()}]
            })
        };

        let c0 = build_glb(make_doc("Wall.001", 0.0), &bin);
        let c1 = build_glb(make_doc("Wall (2)", 0.0), &bin); // exact duplicate -> culled
        let c2 = build_glb(make_doc("Wall", 5.0), &bin); // shifted -> kept
        let (merged_bytes, stats) = merge_glb_bytes(&[&c0, &c1, &c2]).unwrap();
        assert_eq!(stats.chunks, 3);
        assert_eq!(stats.images, 1);
        assert_eq!(stats.textures, 1);
        assert_eq!(stats.samplers, 1);
        assert_eq!(stats.nodes, 3);
        assert_eq!(stats.culled_mesh_nodes, 1);

        let (doc, _) = parse_glb_chunks(&merged_bytes, "merged").unwrap();
        let nodes = doc["nodes"].as_array().unwrap();
        assert!(nodes[0].get("mesh").is_some());
        assert!(nodes[1].get("mesh").is_none());
        assert!(nodes[2].get("mesh").is_some());
        assert_eq!(doc["materials"][1]["pbrMetallicRoughness"]["baseColorTexture"]["index"], 0);
    }
}
