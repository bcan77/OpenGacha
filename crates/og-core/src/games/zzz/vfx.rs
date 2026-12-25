//! Native ZZZ VFX index scanner (parallel Rayon + memchr byte scan) and raw Unity binary parsers.
//!
//! Mirrors `openzenless/vfx.py` (`_scan_eff_and_evpat_index`, `parse_unity_transform_raw`,
//! `parse_unity_gameobject_raw`, `parse_particle_system_raw`, `parse_particle_renderer_raw`).

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fs;
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use rayon::prelude::*;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Number, Value};

use crate::{atomic_replace_file, Result};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct VfxIndexEntry {
    pub name: String,
    pub blk: String,
    pub cab: String,
    pub key: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct VfxIndexScan {
    pub eff_prefabs: Vec<VfxIndexEntry>,
    pub evpats: Vec<VfxIndexEntry>,
}

#[derive(Deserialize)]
struct RawVfxRec<'a> {
    #[serde(rename = "type", default)]
    ty: std::borrow::Cow<'a, str>,
    #[serde(default)]
    name: std::borrow::Cow<'a, str>,
    #[serde(default)]
    blk: std::borrow::Cow<'a, str>,
    #[serde(default)]
    cab: std::borrow::Cow<'a, str>,
    #[serde(default)]
    key: std::borrow::Cow<'a, str>,
}

#[inline]
fn line_has_vfx_token(line: &[u8]) -> bool {
    let mut off = 0usize;
    while let Some(rel) = line[off..].iter().position(|&b| b == b'"') {
        let start = off + rel + 1;
        if start >= line.len() {
            return false;
        }
        let rest = &line[start..];
        let b0 = rest[0];
        if (b0 == b'E' && rest.starts_with(b"Eff_"))
            || (b0 == b'A' && rest.starts_with(b"AnimatorEventPattern_"))
        {
            return true;
        }
        off = start;
    }
    false
}

fn scan_chunk_lines(chunk: &[u8]) -> (Vec<VfxIndexEntry>, Vec<VfxIndexEntry>) {
    let mut effs = Vec::new();
    let mut evs = Vec::new();
    let mut pos = 0usize;
    while pos < chunk.len() {
        let next_nl = chunk[pos..]
            .iter()
            .position(|&b| b == b'\n')
            .map(|rel| pos + rel)
            .unwrap_or(chunk.len());
        let line = chunk[pos..next_nl].trim_ascii();
        pos = next_nl.saturating_add(1);
        if line.is_empty() || !line_has_vfx_token(line) {
            continue;
        }
        let Ok(rec) = serde_json::from_slice::<RawVfxRec<'_>>(line) else {
            continue;
        };
        if rec.ty == "GameObject" && rec.name.starts_with("Eff_") {
            effs.push(VfxIndexEntry {
                name: rec.name.into_owned(),
                blk: rec.blk.into_owned(),
                cab: rec.cab.into_owned(),
                key: rec.key.into_owned(),
            });
        } else if rec.ty == "MonoBehaviour"
            && rec.name.starts_with("AnimatorEventPattern_")
            && rec.name.ends_with("_Effect")
        {
            evs.push(VfxIndexEntry {
                name: rec.name.into_owned(),
                blk: rec.blk.into_owned(),
                cab: rec.cab.into_owned(),
                key: rec.key.into_owned(),
            });
        }
    }
    (effs, evs)
}

fn split_newline_chunks<'a>(data: &'a [u8], target_chunk: usize) -> Vec<&'a [u8]> {
    if data.is_empty() {
        return Vec::new();
    }
    if data.len() <= target_chunk {
        return vec![data];
    }
    let mut out = Vec::with_capacity((data.len() / target_chunk) + 2);
    let mut start = 0usize;
    while start < data.len() {
        let mut end = (start + target_chunk).min(data.len());
        if end < data.len() {
            if let Some(rel) = data[end..].iter().position(|&b| b == b'\n') {
                end += rel + 1;
            } else {
                end = data.len();
            }
        }
        out.push(&data[start..end]);
        start = end;
    }
    out
}

/// Parallel Rayon scan of `oz_index_records.jsonl` for `Eff_*` and `AnimatorEventPattern_*_Effect`.
pub fn scan_vfx_index_jsonl(jsonl_path: &Path) -> Result<VfxIndexScan> {
    let data = fs::read(jsonl_path)?;
    const TARGET_CHUNK: usize = 2 * 1024 * 1024;
    let chunks = split_newline_chunks(&data, TARGET_CHUNK);
    let partials: Vec<(Vec<VfxIndexEntry>, Vec<VfxIndexEntry>)> = chunks
        .par_iter()
        .map(|chunk| scan_chunk_lines(chunk))
        .collect();

    let mut eff_best: HashMap<String, VfxIndexEntry> = HashMap::new();
    let mut evpats: Vec<VfxIndexEntry> = Vec::new();
    let mut seen_ev: HashSet<(String, String)> = HashSet::new();

    for (chunk_effs, chunk_evs) in partials {
        for entry in chunk_effs {
            match eff_best.get(&entry.name) {
                None => {
                    eff_best.insert(entry.name.clone(), entry);
                }
                Some(prev) if !entry.key.is_empty() && prev.key.is_empty() => {
                    eff_best.insert(entry.name.clone(), entry);
                }
                _ => {}
            }
        }
        for entry in chunk_evs {
            if seen_ev.insert((entry.name.clone(), entry.cab.clone())) {
                evpats.push(entry);
            }
        }
    }

    let mut eff_prefabs: Vec<VfxIndexEntry> = eff_best.into_values().collect();
    eff_prefabs.sort_by(|a, b| a.name.cmp(&b.name));
    evpats.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(VfxIndexScan {
        eff_prefabs,
        evpats,
    })
}

#[inline]
fn r_i32(data: &[u8], off: usize) -> i32 {
    i32::from_le_bytes(data[off..off + 4].try_into().unwrap())
}

#[inline]
fn r_u32(data: &[u8], off: usize) -> u32 {
    u32::from_le_bytes(data[off..off + 4].try_into().unwrap())
}

#[inline]
fn r_u16(data: &[u8], off: usize) -> u16 {
    u16::from_le_bytes(data[off..off + 2].try_into().unwrap())
}

#[inline]
fn r_i64(data: &[u8], off: usize) -> i64 {
    i64::from_le_bytes(data[off..off + 8].try_into().unwrap())
}

#[inline]
fn r_f32(data: &[u8], off: usize) -> f32 {
    f32::from_le_bytes(data[off..off + 4].try_into().unwrap())
}

#[inline]
fn safe_f(v: f32, default: f32, lo: f32, hi: f32) -> f32 {
    if v.is_finite() && v >= lo && v <= hi {
        v
    } else {
        default
    }
}

#[inline]
fn round3(v: f32) -> f32 {
    (v * 1000.0).round() / 1000.0
}

#[derive(Debug, Clone, Serialize)]
pub struct ParsedTransformRaw {
    pub go_file_id: i32,
    pub go_path_id: i64,
    pub local_rot: [f32; 4],
    pub local_pos: [f32; 3],
    pub local_scale: [f32; 3],
    pub children_path_ids: Vec<i64>,
    pub father_path_id: i64,
}

#[derive(Debug, Clone, Serialize)]
pub struct ParsedGameObjectRaw {
    pub component_path_ids: Vec<i64>,
    pub name: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ParsedParticleSystemRaw {
    pub go_file_id: i32,
    pub go_path_id: i64,
    pub length_in_sec: f32,
    pub looping: bool,
    pub start_lifetime: f32,
    pub start_speed: f32,
    pub start_size: f32,
    pub start_color: [f32; 4],
    pub emission_rate: f32,
    pub burst_count: u32,
    pub shape_radius: f32,
    pub shape_angle: f32,
    pub gravity: f32,
}

#[derive(Debug, Clone, Serialize)]
pub struct ParsedParticleRendererRaw {
    pub go_file_id: i32,
    pub go_path_id: i64,
    pub enabled: bool,
    pub render_mode: u16,
    pub material_pptrs: Vec<(i32, i64)>,
    pub mesh_pptr: Option<[i64; 2]>,
}

/// Parse a stripped Unity Transform `.dat` (64+ bytes).
pub fn parse_unity_transform_raw(data: &[u8]) -> Option<ParsedTransformRaw> {
    if data.len() < 64 {
        return None;
    }
    let go_fid = r_i32(data, 0);
    let go_pid = r_i64(data, 4);
    let (rx, ry, rz, rw) = (r_f32(data, 12), r_f32(data, 16), r_f32(data, 20), r_f32(data, 24));
    let (px, py, pz) = (r_f32(data, 28), r_f32(data, 32), r_f32(data, 36));
    let (sx, sy, sz) = (r_f32(data, 40), r_f32(data, 44), r_f32(data, 48));
    let n_ch = r_i32(data, 52);
    let mut children = Vec::new();
    let mut pos = 56usize;
    if (0..=512).contains(&n_ch) && pos + (n_ch as usize) * 12 + 12 <= data.len() {
        for _ in 0..n_ch {
            let cpid = r_i64(data, pos + 4);
            pos += 12;
            if cpid != 0 {
                children.push(cpid);
            }
        }
    }
    let father_pid = if pos + 12 <= data.len() {
        r_i64(data, pos + 4)
    } else if data.len() >= 12 {
        r_i64(data, data.len() - 8)
    } else {
        0
    };
    Some(ParsedTransformRaw {
        go_file_id: go_fid,
        go_path_id: go_pid,
        local_rot: [
            safe_f(rx, 0.0, -2.0, 2.0),
            safe_f(ry, 0.0, -2.0, 2.0),
            safe_f(rz, 0.0, -2.0, 2.0),
            safe_f(rw, 1.0, -2.0, 2.0),
        ],
        local_pos: [
            safe_f(px, 0.0, -1e4, 1e4),
            safe_f(py, 0.0, -1e4, 1e4),
            safe_f(pz, 0.0, -1e4, 1e4),
        ],
        local_scale: [
            safe_f(sx, 1.0, 0.001, 1000.0),
            safe_f(sy, 1.0, 0.001, 1000.0),
            safe_f(sz, 1.0, 0.001, 1000.0),
        ],
        children_path_ids: children,
        father_path_id: father_pid,
    })
}

/// Parse Unity GameObject raw `.dat` for component PathIDs and `m_Name`.
pub fn parse_unity_gameobject_raw(data: &[u8]) -> Option<ParsedGameObjectRaw> {
    if data.len() < 16 {
        return None;
    }
    let n_comp = r_i32(data, 0);
    if !(0..=256).contains(&n_comp) || 4 + (n_comp as usize) * 12 + 8 > data.len() {
        return None;
    }
    let mut component_path_ids = Vec::with_capacity(n_comp as usize);
    let mut pos = 4usize;
    for _ in 0..n_comp {
        component_path_ids.push(r_i64(data, pos + 4));
        pos += 12;
    }
    pos += 4;
    if pos + 4 > data.len() {
        return Some(ParsedGameObjectRaw {
            component_path_ids,
            name: String::new(),
        });
    }
    let nlen = r_u32(data, pos) as usize;
    pos += 4;
    let name = if nlen <= 1024 && pos + nlen <= data.len() {
        String::from_utf8_lossy(&data[pos..pos + nlen]).into_owned()
    } else {
        String::new()
    };
    Some(ParsedGameObjectRaw {
        component_path_ids,
        name,
    })
}

#[inline]
fn is_clean_float(v: f32) -> bool {
    v.is_finite() && (v == 0.0 || v.abs() >= 1e-4)
}

#[inline]
fn is_valid_rgba(r: f32, g: f32, b: f32, a: f32) -> bool {
    is_clean_float(r)
        && is_clean_float(g)
        && is_clean_float(b)
        && is_clean_float(a)
        && (0.0..=3.5).contains(&r)
        && (0.0..=3.5).contains(&g)
        && (0.0..=3.5).contains(&b)
        && (0.05..=1.0).contains(&a)
        && (r + g + b) > 0.05
        && !(r == 1.0 && g == 1.0 && b == 1.0 && a == 1.0)
}

/// Heuristically extract core timing, color, speed, and size from Unity ParticleSystem `.dat`.
pub fn parse_particle_system_raw(data: &[u8]) -> Option<ParsedParticleSystemRaw> {
    if data.len() < 96 {
        return None;
    }
    let go_fid = r_i32(data, 0);
    let go_pid = r_i64(data, 4);
    let c = [
        r_f32(data, 28),
        r_f32(data, 24),
        r_f32(data, 20),
        r_f32(data, 16),
        r_f32(data, 12),
    ];
    let mut length_sec = 5.0f32;
    let mut found_len = false;
    for cand in c {
        if cand.is_finite() && (0.15..=60.0).contains(&cand) && cand != 1.0 {
            length_sec = cand;
            found_len = true;
            break;
        }
    }
    if !found_len {
        for cand in c {
            if cand.is_finite() && (0.15..=60.0).contains(&cand) {
                length_sec = cand;
                break;
            }
        }
    }

    let mut rgba = [1.0f32, 1.0, 1.0, 0.85];
    let mut matched_mmg = false;
    if data.len() > 0x80 + 204 {
        let limit = (data.len() - 204).min(0x1600);
        let mut off = 0x80usize;
        while off < limit {
            let mode_u32 = r_u32(data, off);
            if mode_u32 <= 4 {
                let gmode = r_u32(data, off + 196);
                let nck = data[off + 200];
                let nak = data[off + 201];
                let pad = r_u16(data, off + 202);
                if gmode <= 2 && (2..=8).contains(&nck) && (2..=8).contains(&nak) && pad == 0 {
                    let c0 = r_u16(data, off + 164);
                    let a0 = r_u16(data, off + 180);
                    if c0 == 0 || a0 == 0 {
                        let mc = [
                            r_f32(data, off + 4),
                            r_f32(data, off + 8),
                            r_f32(data, off + 12),
                            r_f32(data, off + 16),
                        ];
                        let k0 = [
                            r_f32(data, off + 36),
                            r_f32(data, off + 40),
                            r_f32(data, off + 44),
                            r_f32(data, off + 48),
                        ];
                        if mc
                            .iter()
                            .chain(k0.iter())
                            .all(|&x| is_clean_float(x) && (-0.01..=20.0).contains(&x))
                        {
                            let src = if (mode_u32 == 1 || mode_u32 == 3)
                                && (k0[0] + k0[1] + k0[2]) > 0.05
                                && k0[3] >= 0.05
                            {
                                k0
                            } else {
                                mc
                            };
                            let (r, g, b, a) = (
                                src[0].max(0.0),
                                src[1].max(0.0),
                                src[2].max(0.0),
                                src[3].max(0.0),
                            );
                            let mx = 1.0f32.max(r).max(g).max(b);
                            rgba = [
                                round3(r / mx),
                                round3(g / mx),
                                round3(b / mx),
                                round3(a.clamp(0.05, 1.0)),
                            ];
                            matched_mmg = true;
                            break;
                        }
                    }
                }
            }
            off += 4;
        }
    }

    if !matched_mmg && data.len() > 0x40 + 16 {
        let mut fallback_rgba = None;
        let scan_end = (data.len() - 16).min(0x700);
        let mut off = 0x40usize;
        let mut found = false;
        while off < scan_end {
            let (r, g, b, a) = (
                r_f32(data, off),
                r_f32(data, off + 4),
                r_f32(data, off + 8),
                r_f32(data, off + 12),
            );
            if !is_valid_rgba(r, g, b, a) {
                off += 4;
                continue;
            }
            if r == 0.0
                && off + 20 <= data.len()
                && is_valid_rgba(
                    r_f32(data, off + 4),
                    r_f32(data, off + 8),
                    r_f32(data, off + 12),
                    r_f32(data, off + 16),
                )
            {
                off += 4;
                continue;
            }
            let mx = 1.0f32.max(r).max(g).max(b);
            let cand = [round3(r / mx), round3(g / mx), round3(b / mx), round3(a)];
            if r > 0.0 || g > 0.0 {
                rgba = cand;
                found = true;
                break;
            }
            if fallback_rgba.is_none() {
                fallback_rgba = Some(cand);
            }
            off += 4;
        }
        if !found {
            if let Some(fb) = fallback_rgba {
                rgba = fb;
            }
        }
    }

    let looping = length_sec > 1.8;
    let start_lifetime = (length_sec * 0.45).clamp(0.15, 2.5);
    let mut start_speed = 0.8f32;
    let mut start_size = 0.25f32;
    let mut mid_floats = Vec::new();
    let end_mid = (data.len().saturating_sub(4)).min(0x600);
    let mut off = 0x80usize;
    while off < end_mid {
        let v = r_f32(data, off);
        if v.is_finite()
            && (0.02..=60.0).contains(&v)
            && (v - 1.0).abs() > 1e-4
            && (v - 5.0).abs() > 1e-4
        {
            mid_floats.push(v);
        }
        off += 4;
    }
    if let Some(&s) = mid_floats.iter().find(|&&v| (0.04..=1.5).contains(&v)) {
        start_size = round3(s.clamp(0.08, 0.8));
    }
    if let Some(&sp) = mid_floats
        .iter()
        .filter(|&&v| (0.2..=12.0).contains(&v))
        .nth(1)
    {
        start_speed = round3(sp.min(6.0));
    }

    Some(ParsedParticleSystemRaw {
        go_file_id: go_fid,
        go_path_id: go_pid,
        length_in_sec: round3(length_sec),
        looping,
        start_lifetime: round3(start_lifetime),
        start_speed,
        start_size,
        start_color: rgba,
        emission_rate: 18.0,
        burst_count: if looping { 0 } else { 6 },
        shape_radius: 0.12,
        shape_angle: 25.0,
        gravity: 0.0,
    })
}

/// Parse Unity ParticleSystemRenderer `.dat` for render mode and material/mesh PPtr hints.
pub fn parse_particle_renderer_raw(data: &[u8]) -> Option<ParsedParticleRendererRaw> {
    if data.len() < 120 {
        return None;
    }
    let go_fid = r_i32(data, 0);
    let go_pid = r_i64(data, 4);
    let enabled = data[12] != 0;
    let mat_cnt = r_u32(data, 0x40) as usize;
    let mut material_pptrs = Vec::new();
    if (1..=8).contains(&mat_cnt) && 0x44 + mat_cnt * 12 <= data.len() {
        for i in 0..mat_cnt {
            let fid = r_i32(data, 0x44 + i * 12);
            let pid = r_i64(data, 0x44 + i * 12 + 4);
            if pid != 0 {
                material_pptrs.push((fid, pid));
            }
        }
    }
    let render_mode = if data.len() >= 0x92 {
        let rm = r_u16(data, 0x8E);
        if rm <= 4 { rm } else { 0 }
    } else {
        0
    };
    let mut mesh_pptr = None;
    if data.len() >= 0xFC {
        for off in [0xECusize, 0xE8, 0xF0, 0xF4] {
            if off + 12 <= data.len() {
                let mf = r_i32(data, off);
                let mp = r_i64(data, off + 4);
                if (1..=64).contains(&mf) && mp.unsigned_abs() > 10_000 {
                    mesh_pptr = Some([i64::from(mf), mp]);
                    break;
                }
            }
        }
    }
    Some(ParsedParticleRendererRaw {
        go_file_id: go_fid,
        go_path_id: go_pid,
        enabled,
        render_mode,
        material_pptrs,
        mesh_pptr,
    })
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct EffectTrigger {
    pub anim_state: String,
    pub effect_name: String,
    pub normalized_time: f64,
    pub frame: i64,
    pub frame_length: i64,
    pub max_frame: bool,
    pub attach_bone: String,
    pub follow_attach: bool,
    pub pos_offset: [f64; 3],
    pub rot_offset: [f64; 3],
    pub scale: [f64; 3],
}

#[derive(Debug, Clone, Serialize)]
pub struct RawParticleSystemEntry {
    pub stem: String,
    #[serde(flatten)]
    pub ps: ParsedParticleSystemRaw,
}

#[derive(Debug, Clone, Serialize)]
pub struct RawVfxDirParsed {
    pub transforms: BTreeMap<String, ParsedTransformRaw>,
    pub renderers: BTreeMap<String, ParsedParticleRendererRaw>,
    pub particle_systems: Vec<RawParticleSystemEntry>,
}

fn read_odin_string(buf: &[u8], pos: usize) -> Option<(String, usize)> {
    if pos + 5 > buf.len() {
        return None;
    }
    let char_size = buf[pos];
    let char_len = r_u32(buf, pos + 1) as usize;
    let start = pos + 5;
    if char_len > 1_000_000 {
        return None;
    }
    if char_size == 1 {
        let byte_len = char_len.checked_mul(2)?;
        let end = start.checked_add(byte_len)?;
        if end > buf.len() {
            return None;
        }
        let units: Vec<u16> = buf[start..end]
            .as_chunks::<2>()
            .0
            .iter()
            .map(|c| u16::from_le_bytes(*c))
            .collect();
        Some((String::from_utf16_lossy(&units), end))
    } else {
        let end = start.checked_add(char_len)?;
        if end > buf.len() {
            return None;
        }
        Some((String::from_utf8_lossy(&buf[start..end]).into_owned(), end))
    }
}

#[inline]
fn odin_put(target: &mut Value, name: Option<&str>, val: Value) {
    match target {
        Value::Array(arr) => arr.push(val),
        Value::Object(map) => {
            if let Some(n) = name.filter(|s| !s.is_empty()) {
                map.insert(n.to_string(), val);
            } else {
                let items = map
                    .entry("_items".to_string())
                    .or_insert_with(|| Value::Array(Vec::new()));
                if let Value::Array(arr) = items {
                    arr.push(val.clone());
                }
                map.insert("_".to_string(), val);
            }
        }
        _ => {}
    }
}

#[inline]
fn odin_flush(stack: &mut Vec<(Option<String>, Value)>) {
    if stack.len() > 1 {
        let (nm, node) = stack.pop().unwrap();
        odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), node);
    }
}

#[inline]
fn json_f64(v: f64) -> Value {
    let clean = if v.is_finite() { v } else { 0.0 };
    Number::from_f64(clean)
        .map(Value::Number)
        .unwrap_or(Value::Number(Number::from(0)))
}

/// Decode OdinSerializer AOT payload from a raw Unity MonoBehaviour `.dat`.
pub fn parse_odin_monobehaviour_raw(data: &[u8]) -> Value {
    if data.len() < 40 {
        return Value::Object(Map::new());
    }
    let nlen = r_u32(data, 28) as usize;
    if nlen > 4096 {
        return Value::Object(Map::new());
    }
    let mut pos = 32 + ((nlen + 3) & !3);
    if pos + 8 > data.len() {
        return Value::Object(Map::new());
    }
    if r_u32(data, pos) == 0 {
        pos += 4;
    }
    if pos + 4 > data.len() {
        return Value::Object(Map::new());
    }
    let byte_len = r_u32(data, pos) as usize;
    pos += 4;
    let end = data.len().min(pos.saturating_add(byte_len));
    if byte_len == 0 || pos >= data.len() {
        return Value::Object(Map::new());
    }

    let mut type_names: HashMap<i32, String> = HashMap::new();
    let mut stack: Vec<(Option<String>, Value)> =
        vec![(Some("_root".to_string()), Value::Object(Map::new()))];

    let read_type = |q: usize, tnames: &mut HashMap<i32, String>| -> Option<(Option<String>, usize)> {
        if q >= end {
            return Some((None, q));
        }
        match data[q] {
            0x2F => {
                if q + 5 > end {
                    return None;
                }
                let tid = r_i32(data, q + 1);
                let (tnm, nq) = read_odin_string(data, q + 5)?;
                tnames.insert(tid, tnm.clone());
                Some((Some(tnm), nq))
            }
            0x30 => {
                if q + 5 > end {
                    return None;
                }
                let tid = r_i32(data, q + 1);
                Some((tnames.get(&tid).cloned(), q + 5))
            }
            _ => Some((None, q)),
        }
    };

    while pos < end {
        let tag = data[pos];
        pos += 1;
        match tag {
            0x01 | 0x02 | 0x03 | 0x04 => {
                let nm = if tag == 0x01 || tag == 0x03 {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                let Some((tnm, np)) = read_type(pos, &mut type_names) else { break };
                pos = np;
                if tag == 0x01 || tag == 0x02 {
                    if pos + 4 > end {
                        break;
                    }
                    pos += 4;
                }
                let mut map = Map::new();
                if let Some(t) = tnm {
                    map.insert("_type".to_string(), Value::String(t));
                }
                stack.push((nm, Value::Object(map)));
            }
            0x05 => odin_flush(&mut stack),
            0x06 => {
                if pos + 8 > end {
                    break;
                }
                pos += 8;
                if stack.len() > 1 {
                    stack.last_mut().unwrap().1 = Value::Array(Vec::new());
                }
            }
            0x07 => {}
            0x08 | 0x09 => {
                let nm = if tag == 0x08 {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 8 > end {
                    break;
                }
                let cnt = r_i32(data, pos).max(0) as usize;
                let elem_sz = r_i32(data, pos + 4).max(0) as usize;
                pos = pos.saturating_add(8).saturating_add(cnt.saturating_mul(elem_sz));
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), Value::Null);
            }
            0x0A | 0x0B => {
                let nm = if tag == 0x0A {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 4 > end {
                    break;
                }
                pos += 4;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), Value::Null);
            }
            0x0C | 0x0D | 0x17 | 0x18 | 0x19 | 0x1A => {
                let nm = if matches!(tag, 0x0C | 0x17 | 0x19) {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 4 > end {
                    break;
                }
                let val = if tag == 0x19 || tag == 0x1A {
                    Value::Number(Number::from(r_u32(data, pos)))
                } else {
                    Value::Number(Number::from(r_i32(data, pos)))
                };
                pos += 4;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), val);
            }
            0x0E => {
                let Some((nm, np)) = read_odin_string(data, pos) else { break };
                pos = np;
                if pos + 16 > end {
                    break;
                }
                pos += 16;
                odin_put(&mut stack.last_mut().unwrap().1, Some(&nm), Value::Null);
            }
            0x0F => {
                let Some((nm, np)) = read_odin_string(data, pos) else { break };
                let Some((val, np2)) = read_odin_string(data, np) else { break };
                pos = np2;
                odin_put(&mut stack.last_mut().unwrap().1, Some(&nm), Value::String(val));
            }
            0x10 => {
                let Some((val, np)) = read_odin_string(data, pos) else { break };
                pos = np;
                odin_put(&mut stack.last_mut().unwrap().1, None, Value::String(val));
            }
            0x11 | 0x12 | 0x13 | 0x14 | 0x2B | 0x2C => {
                let nm = if matches!(tag, 0x11 | 0x13 | 0x2B) {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 1 > end {
                    break;
                }
                let b = data[pos];
                pos += 1;
                let val = if tag == 0x2B || tag == 0x2C {
                    Value::Bool(b != 0)
                } else {
                    Value::Number(Number::from(b))
                };
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), val);
            }
            0x15 | 0x16 | 0x29 | 0x2A => {
                let nm = if matches!(tag, 0x15 | 0x29) {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 2 > end {
                    break;
                }
                let val = Value::Number(Number::from(r_u16(data, pos)));
                pos += 2;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), val);
            }
            0x1B | 0x1C | 0x1D | 0x1E => {
                let nm = if matches!(tag, 0x1B | 0x1D) {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 8 > end {
                    break;
                }
                let val = if tag < 0x1D {
                    Value::Number(Number::from(r_i64(data, pos)))
                } else {
                    Value::Number(Number::from(u64::from_le_bytes(data[pos..pos + 8].try_into().unwrap())))
                };
                pos += 8;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), val);
            }
            0x1F | 0x20 => {
                let nm = if tag == 0x1F {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 4 > end {
                    break;
                }
                let v = f64::from(r_f32(data, pos));
                pos += 4;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), json_f64(v));
            }
            0x21 | 0x22 => {
                let nm = if tag == 0x21 {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 8 > end {
                    break;
                }
                let v = f64::from_le_bytes(data[pos..pos + 8].try_into().unwrap());
                pos += 8;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), json_f64(v));
            }
            0x23 | 0x24 | 0x25 | 0x26 => {
                let nm = if matches!(tag, 0x23 | 0x25) {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                if pos + 16 > end {
                    break;
                }
                pos += 16;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), Value::Null);
            }
            0x27 | 0x28 => {
                let nm = if tag == 0x27 {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                let Some((val, np)) = read_odin_string(data, pos) else { break };
                pos = np;
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), Value::String(val));
            }
            0x2D | 0x2E => {
                let nm = if tag == 0x2D {
                    let Some((s, np)) = read_odin_string(data, pos) else { break };
                    pos = np;
                    Some(s)
                } else {
                    None
                };
                odin_put(&mut stack.last_mut().unwrap().1, nm.as_deref(), Value::Null);
            }
            _ => break,
        }
    }

    while stack.len() > 1 {
        odin_flush(&mut stack);
    }
    stack.pop().map(|(_, v)| v).unwrap_or_else(|| Value::Object(Map::new()))
}

fn value_as_f64(v: Option<&Value>, def: f64) -> f64 {
    match v {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(def),
        Some(Value::Bool(b)) => if *b { 1.0 } else { 0.0 },
        Some(Value::String(s)) => s.parse::<f64>().unwrap_or(def),
        _ => def,
    }
}

fn extract_vec3(obj: Option<&Value>, default: [f64; 3]) -> [f64; 3] {
    let Some(Value::Object(map)) = obj else {
        return default;
    };
    if map.contains_key("x") && map.contains_key("y") && map.contains_key("z") {
        return [
            value_as_f64(map.get("x"), 0.0),
            value_as_f64(map.get("y"), 0.0),
            value_as_f64(map.get("z"), 0.0),
        ];
    }
    if let Some(Value::Array(items)) = map.get("_items") {
        if items.len() >= 3 {
            return [
                value_as_f64(items.first(), 0.0),
                value_as_f64(items.get(1), 0.0),
                value_as_f64(items.get(2), 0.0),
            ];
        }
        if items.len() == 1 {
            let v = value_as_f64(items.first(), 0.0);
            return [v, v, v];
        }
    }
    default
}

fn value_as_nonempty_str<'a>(map: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    map.get(key).and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty())
}

/// Parse ZZZ `AnimatorEventPattern_*_Effect.dat` into `{anim_state: [EffectTrigger, ...]}`.
pub fn parse_animator_event_pattern_raw(data: &[u8]) -> BTreeMap<String, Vec<EffectTrigger>> {
    let tree = parse_odin_monobehaviour_raw(data);
    let mut out: BTreeMap<String, Vec<EffectTrigger>> = BTreeMap::new();
    let Some(patterns) = tree.get("patterns").and_then(Value::as_array) else {
        return out;
    };
    for pat in patterns {
        let Some(pmap) = pat.as_object() else { continue };
        let Some(state_name) = value_as_nonempty_str(pmap, "name") else { continue };
        let Some(entries) = pmap.get("entries").and_then(Value::as_array) else { continue };
        let mut triggers = Vec::new();
        for ent in entries {
            let Some(emap) = ent.as_object() else { continue };
            let Some(eff_name) = value_as_nonempty_str(emap, "EffectPatternName") else { continue };
            let mut attach = value_as_nonempty_str(emap, "AttachPointName")
                .or_else(|| value_as_nonempty_str(emap, "FollowAttachPointName"))
                .unwrap_or("")
                .to_string();
            let mut pos_off = [0.0f64; 3];
            let mut rot_off = [0.0f64; 3];
            if let Some(cpr) = emap.get("EffectConfigPosRot").and_then(Value::as_object) {
                if attach.is_empty() {
                    if let Some(tgt) = cpr.get("TargetOption").and_then(Value::as_object) {
                        attach = value_as_nonempty_str(tgt, "AttachPoint")
                            .or_else(|| value_as_nonempty_str(tgt, "PointName"))
                            .or_else(|| value_as_nonempty_str(tgt, "NodePoint"))
                            .unwrap_or("")
                            .to_string();
                    }
                }
                if let Some(off_grp) = cpr.get("Offset").and_then(Value::as_object) {
                    pos_off = extract_vec3(off_grp.get("PositionOffset"), [0.0; 3]);
                    rot_off = extract_vec3(off_grp.get("AngleOffset"), [0.0; 3]);
                }
            }
            let sx = value_as_f64(emap.get("OverrideScaleX"), 1.0);
            let sy = value_as_f64(emap.get("OverrideScaleY"), 1.0);
            let sz = value_as_f64(emap.get("OverrideScaleZ"), 1.0);
            let follow = emap
                .get("FollowAttachPoint")
                .map(|v| match v {
                    Value::Bool(b) => *b,
                    Value::Number(n) => n.as_f64().unwrap_or(0.0) != 0.0,
                    Value::String(s) => !s.is_empty(),
                    Value::Null => false,
                    _ => true,
                })
                .unwrap_or(true);
            let max_frame = emap
                .get("maxFrame")
                .map(|v| match v {
                    Value::Bool(b) => *b,
                    Value::Number(n) => n.as_f64().unwrap_or(0.0) != 0.0,
                    Value::String(s) => !s.is_empty(),
                    _ => false,
                })
                .unwrap_or(false);
            triggers.push(EffectTrigger {
                anim_state: state_name.to_string(),
                effect_name: eff_name.to_string(),
                normalized_time: value_as_f64(emap.get("normalizedTime"), 0.0),
                frame: value_as_f64(emap.get("frame"), 0.0) as i64,
                frame_length: value_as_f64(emap.get("frameLength"), 0.0) as i64,
                max_frame,
                attach_bone: attach,
                follow_attach: follow,
                pos_offset: pos_off,
                rot_offset: rot_off,
                scale: [
                    if sx > 0.0 { sx } else { 1.0 },
                    if sy > 0.0 { sy } else { 1.0 },
                    if sz > 0.0 { sz } else { 1.0 },
                ],
            });
        }
        if !triggers.is_empty() {
            out.entry(state_name.to_string()).or_default().extend(triggers);
        }
    }
    out
}

fn sorted_dat_files(dir: &Path) -> Vec<PathBuf> {
    if !dir.is_dir() {
        return Vec::new();
    }
    let Ok(rd) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut files: Vec<PathBuf> = rd
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_file()
                && p.extension()
                    .and_then(|e| e.to_str())
                    .is_some_and(|e| e.eq_ignore_ascii_case("dat"))
        })
        .collect();
    files.sort();
    files
}

/// Parse all `Transform/*.dat`, `ParticleSystemRenderer/*.dat`, and `ParticleSystem/*.dat` under `raw_dir` in parallel.
pub fn parse_vfx_raw_dir(raw_dir: &Path) -> RawVfxDirParsed {
    let t_files = sorted_dat_files(&raw_dir.join("Transform"));
    let r_files = sorted_dat_files(&raw_dir.join("ParticleSystemRenderer"));
    let p_files = sorted_dat_files(&raw_dir.join("ParticleSystem"));

    let t_parsed: Vec<Option<ParsedTransformRaw>> = t_files
        .par_iter()
        .map(|p| fs::read(p).ok().and_then(|b| parse_unity_transform_raw(&b)))
        .collect();
    let mut transforms = BTreeMap::new();
    for tr in t_parsed.into_iter().flatten() {
        transforms.insert(tr.go_path_id.to_string(), tr);
    }

    let r_parsed: Vec<Option<ParsedParticleRendererRaw>> = r_files
        .par_iter()
        .map(|p| fs::read(p).ok().and_then(|b| parse_particle_renderer_raw(&b)))
        .collect();
    let mut renderers = BTreeMap::new();
    for pr in r_parsed.into_iter().flatten() {
        if pr.enabled {
            renderers.insert(pr.go_path_id.to_string(), pr);
        }
    }

    let p_parsed: Vec<Option<RawParticleSystemEntry>> = p_files
        .par_iter()
        .map(|p| {
            let stem = p.file_stem()?.to_string_lossy().into_owned();
            let bytes = fs::read(p).ok()?;
            let ps = parse_particle_system_raw(&bytes)?;
            Some(RawParticleSystemEntry { stem, ps })
        })
        .collect();
    let particle_systems: Vec<RawParticleSystemEntry> = p_parsed.into_iter().flatten().collect();

    RawVfxDirParsed {
        transforms,
        renderers,
        particle_systems,
    }
}

// ---------------------------------------------------------------------------
// Phase 14A: Complete native VFX Material, PNG border luminance, OBJ bounds & bundle builder
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ParsedVfxMaterial {
    pub name: String,
    pub diffuse_tex: String,
    pub mask_tex: String,
    pub tint: [f64; 4],
    pub blend_mode: String,
    pub uv_scroll: [f64; 2],
    pub double_sided: bool,
    #[serde(default)]
    pub diffuse_rel: String,
    #[serde(default)]
    pub mask_rel: String,
    #[serde(skip_serializing)]
    pub stem_low: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct VfxBundleBuildReq {
    pub eff_name: String,
    pub eff_dir: PathBuf,
    pub raw_dir: PathBuf,
    pub dep_dir: PathBuf,
    #[serde(default)]
    pub allowed_names: Option<Vec<String>>,
    #[serde(default = "default_true")]
    pub allow_unfiltered_dep_fallback: bool,
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Deserialize)]
pub struct VfxBatchSpec {
    pub shared_dep_dir: PathBuf,
    pub items: Vec<VfxBundleBuildReq>,
}

fn vfx_util_rx() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        Regex::new(r"(?i)(?:^|_)(?:mask|noise|dissolve|disslove|distort|diortion|ramp|lut|vat|normal|bump|flow|uv)(?:_|$|[0-9])").unwrap()
    })
}

/// Return true if texture stem is a VFX mask/noise/distortion utility lookup rather than a visible sprite.
pub fn is_utility_vfx_tex(stem: &str) -> bool {
    if !vfx_util_rx().is_match(stem) {
        return false;
    }
    let low = stem.to_lowercase();
    !["flare", "glow", "spark", "trail", "slash", "beam", "ring", "fire", "hit", "star"]
        .iter()
        .any(|h| low.contains(h))
}

/// Return true when a PNG has solid alpha (>=250) and dark edges (opaque black-background additive map).
pub fn is_black_bg_opaque_png(path: &Path) -> bool {
    if !path.is_file() {
        return false;
    }
    let Ok(raw) = fs::read(path) else { return false };
    if raw.len() < 8 || &raw[..8] != b"\x89PNG\r\n\x1a\n" {
        return false;
    }
    let mut decoder = png::Decoder::new(Cursor::new(&raw));
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let Ok(mut reader) = decoder.read_info() else { return false };
    let Some(buf_sz) = reader.output_buffer_size() else { return false };
    let mut buf = vec![0u8; buf_sz];
    let Ok(info) = reader.next_frame(&mut buf) else { return false };
    let w = info.width as usize;
    let h = info.height as usize;
    if w == 0 || h == 0 {
        return false;
    }
    let frame = &buf[..info.buffer_size()];
    let pixel_rgba = |x: usize, y: usize| -> [u8; 4] {
        let i = y * w + x;
        match info.color_type {
            png::ColorType::Rgba => {
                let o = i * 4;
                [frame[o], frame[o + 1], frame[o + 2], frame[o + 3]]
            }
            png::ColorType::Rgb => {
                let o = i * 3;
                [frame[o], frame[o + 1], frame[o + 2], 255]
            }
            png::ColorType::GrayscaleAlpha => {
                let o = i * 2;
                [frame[o], frame[o], frame[o], frame[o + 1]]
            }
            png::ColorType::Grayscale => {
                let g = frame[i];
                [g, g, g, 255]
            }
            _ => [255, 255, 255, 255],
        }
    };
    match info.color_type {
        png::ColorType::Rgba => {
            if frame.chunks_exact(4).any(|px| px[3] < 250) {
                return false;
            }
        }
        png::ColorType::GrayscaleAlpha => {
            if frame.chunks_exact(2).any(|px| px[1] < 250) {
                return false;
            }
        }
        _ => {}
    }
    let row_rgb_mean = |y: usize| -> f64 {
        let mut s = 0u64;
        for x in 0..w {
            let p = pixel_rgba(x, y);
            s += u64::from(p[0]) + u64::from(p[1]) + u64::from(p[2]);
        }
        s as f64 / (w * 3) as f64
    };
    let col_rgb_mean = |x: usize| -> f64 {
        let mut s = 0u64;
        for y in 0..h {
            let p = pixel_rgba(x, y);
            s += u64::from(p[0]) + u64::from(p[1]) + u64::from(p[2]);
        }
        s as f64 / (h * 3) as f64
    };
    let border_lum = (row_rgb_mean(0) + row_rgb_mean(h - 1) + col_rgb_mean(0) + col_rgb_mean(w - 1)) / 4.0 / 255.0;
    border_lum < 0.25
}

#[inline]
fn round3_f64(v: f64) -> f64 {
    let r = (v * 1000.0).round() / 1000.0;
    if r == 0.0 { 0.0 } else { r }
}

/// Parse Unity VFX Material JSON matching `openzenless/vfx.py::parse_vfx_material_json`.
pub fn parse_vfx_material_json(mat_json: &Value, mat_name: &str) -> ParsedVfxMaterial {
    let sp = mat_json.get("m_SavedProperties").and_then(Value::as_object);
    let tex_envs = sp.and_then(|s| s.get("m_TexEnvs")).and_then(Value::as_object);
    let colors = sp.and_then(|s| s.get("m_Colors")).and_then(Value::as_object);
    let floats = sp.and_then(|s| s.get("m_Floats")).and_then(Value::as_object);

    let tex_name = |entry: &Value| -> String {
        entry
            .get("m_Texture")
            .and_then(|t| t.get("Name"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string()
    };

    let mut diffuse_tex = String::new();
    let mut mask_tex = String::new();
    if let Some(te) = tex_envs {
        for slot in ["_MainTex", "_BaseMap", "_BaseTex", "_AlbedoTex", "_DiffuseTex"] {
            if let Some(entry) = te.get(slot) {
                let nm = tex_name(entry);
                if !nm.is_empty() {
                    diffuse_tex = nm;
                    break;
                }
            }
        }
        if diffuse_tex.is_empty() {
            for (k, entry) in te {
                let nm = tex_name(entry);
                let kl = k.to_lowercase();
                if !nm.is_empty() && !kl.contains("noise") && !kl.contains("dissolve") && !kl.contains("distort") {
                    diffuse_tex = nm;
                    break;
                }
            }
        }
        for slot in ["_MaskTex", "_MaskMap", "_AlphaTex", "_DissolveMap", "_DissloveTex"] {
            if let Some(entry) = te.get(slot) {
                let nm = tex_name(entry);
                if !nm.is_empty() {
                    mask_tex = nm;
                    break;
                }
            }
        }
    }

    let mut tint = [1.0, 1.0, 1.0, 1.0];
    if let Some(cs) = colors {
        for slot in ["_TintColor", "_Color", "_BaseColor", "_MainColor", "_Color01", "_EmissionColor"] {
            if let Some(c) = cs.get(slot).and_then(Value::as_object) {
                if let (Some(r), Some(g), Some(b)) = (
                    c.get("r").and_then(Value::as_f64),
                    c.get("g").and_then(Value::as_f64),
                    c.get("b").and_then(Value::as_f64),
                ) {
                    let a = c.get("a").and_then(Value::as_f64).unwrap_or(1.0);
                    if (r + g + b) > 0.01 || slot != "_EmissionColor" {
                        let mx = 1.0f64.max(r).max(g).max(b);
                        tint = [
                            round3_f64(r / mx),
                            round3_f64(g / mx),
                            round3_f64(b / mx),
                            round3_f64(a.clamp(0.05, 1.0)),
                        ];
                        break;
                    }
                }
            }
        }
    }

    let mut uv_scroll = [0.0, 0.0];
    if let Some(fl) = floats {
        let pick = |keys: &[&str]| -> f64 {
            for &k in keys {
                let v = fl.get(k).and_then(Value::as_f64).unwrap_or(0.0);
                if v != 0.0 {
                    return v;
                }
            }
            0.0
        };
        let us = pick(&["_MainTexSpeedU", "_USpeed", "_SpeedU"]);
        let vs = pick(&["_MainTexSpeedV", "_VSpeed", "_SpeedV"]);
        if us != 0.0 || vs != 0.0 {
            uv_scroll = [
                f64::from(safe_f(us as f32, 0.0, -20.0, 20.0)),
                f64::from(safe_f(vs as f32, 0.0, -20.0, 20.0)),
            ];
        }
    }
    if uv_scroll == [0.0, 0.0] {
        if let Some(cs) = colors {
            for slot in ["_MainTexSpeed", "_Speed", "_UVSpeed", "_FlowSpeed"] {
                if let Some(c) = cs.get(slot).and_then(Value::as_object) {
                    let us = c.get("r").and_then(Value::as_f64).unwrap_or(0.0);
                    let vs = c.get("g").and_then(Value::as_f64).unwrap_or(0.0);
                    if us.abs() > 1e-4 || vs.abs() > 1e-4 {
                        uv_scroll = [
                            f64::from(safe_f(us as f32, 0.0, -20.0, 20.0)),
                            f64::from(safe_f(vs as f32, 0.0, -20.0, 20.0)),
                        ];
                        break;
                    }
                }
            }
        }
    }

    let dst_blend = floats
        .and_then(|fl| fl.get("_DstBlend"))
        .and_then(Value::as_f64)
        .unwrap_or(0.0);
    let fallback_name = mat_json.get("m_Name").and_then(Value::as_str).unwrap_or("");
    let final_name = if mat_name.is_empty() { fallback_name } else { mat_name };
    let mlow = final_name.to_lowercase();
    let mut additive = (dst_blend - 1.0).abs() < 0.05
        || ["add", "glow", "flash", "flare", "spark", "beam", "slash"]
            .iter()
            .any(|t| mlow.contains(t));
    if ["smoke", "dust", "decal", "distortion", "diortion"]
        .iter()
        .any(|t| mlow.contains(t))
    {
        additive = false;
    }

    ParsedVfxMaterial {
        name: final_name.to_string(),
        diffuse_tex,
        mask_tex,
        tint,
        blend_mode: if additive { "ADDITIVE" } else { "ALPHA" }.to_string(),
        uv_scroll,
        double_sided: true,
        diffuse_rel: String::new(),
        mask_rel: String::new(),
        stem_low: String::new(),
    }
}

fn collect_ext_recursive(dir: &Path, ext: &str) -> Vec<PathBuf> {
    if !dir.is_dir() {
        return Vec::new();
    }
    let mut out = Vec::new();
    let mut stack = vec![dir.to_path_buf()];
    while let Some(cur) = stack.pop() {
        let Ok(rd) = fs::read_dir(&cur) else { continue };
        for ent in rd.flatten() {
            let p = ent.path();
            if p.is_dir() {
                stack.push(p);
            } else if p.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case(ext)) {
                out.push(p);
            }
        }
    }
    out.sort();
    out
}

/// Parse all VFX Material JSONs under `search_dir` in parallel with deterministic sorted dedup.
pub fn collect_dir_materials(search_dir: &Path) -> Vec<ParsedVfxMaterial> {
    let files: Vec<PathBuf> = collect_ext_recursive(search_dir, "json")
        .into_iter()
        .filter(|jp| {
            let parent = jp.parent().and_then(|p| p.file_name()).and_then(|s| s.to_str()).unwrap_or("");
            let stem = jp.file_stem().and_then(|s| s.to_str()).unwrap_or("");
            matches!(parent, "Materials" | "Material") || stem.to_lowercase().starts_with("eff_")
        })
        .collect();

    let parsed: Vec<Option<ParsedVfxMaterial>> = files
        .par_iter()
        .map(|jp| {
            let raw = fs::read(jp).ok()?;
            let val: Value = serde_json::from_slice(&raw).ok()?;
            if !val.as_object()?.contains_key("m_SavedProperties") {
                return None;
            }
            let stem = jp.file_stem()?.to_string_lossy().into_owned();
            let mut m = parse_vfx_material_json(&val, &stem);
            m.stem_low = stem.to_lowercase();
            Some(m)
        })
        .collect();

    let mut out = Vec::new();
    let mut seen = HashSet::new();
    for m in parsed.into_iter().flatten() {
        if seen.insert(m.name.to_lowercase()) {
            out.push(m);
        }
    }
    out
}

/// Parse bounding span & center of an exported `.obj` file matching `openzenless/vfx.py::_parse_obj_bounds`.
pub fn parse_obj_bounds(obj_path: &Path) -> (f64, [f64; 3]) {
    let Ok(text) = fs::read_to_string(obj_path) else {
        return (1.0, [0.0, 0.0, 0.0]);
    };
    let mut mn = [1e9f64; 3];
    let mut mx = [-1e9f64; 3];
    let mut n_v = 0usize;
    for line in text.lines() {
        if let Some(rest) = line.strip_prefix("v ") {
            let mut it = rest.split_whitespace();
            if let (Some(xs), Some(ys), Some(zs)) = (it.next(), it.next(), it.next()) {
                if let (Ok(x), Ok(y), Ok(z)) = (xs.parse::<f64>(), ys.parse::<f64>(), zs.parse::<f64>()) {
                    mn[0] = mn[0].min(x); mn[1] = mn[1].min(y); mn[2] = mn[2].min(z);
                    mx[0] = mx[0].max(x); mx[1] = mx[1].max(y); mx[2] = mx[2].max(z);
                    n_v += 1;
                }
            }
        }
    }
    if n_v == 0 {
        return (1.0, [0.0, 0.0, 0.0]);
    }
    let span = (mx[0] - mn[0]).max(mx[1] - mn[1]).max(mx[2] - mn[2]).max(0.01);
    let ctr = [(mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5];
    (span, ctr)
}

/// Assemble `vfx_bundle.json` and copy filtered assets matching `openzenless/vfx.py::_build_vfx_bundle_from_dirs`.
pub fn build_vfx_bundle_from_dirs(
    req: &VfxBundleBuildReq,
    shared_dep_mats: Option<&[ParsedVfxMaterial]>,
) -> Result<Value> {
    let tex_dir = req.eff_dir.join("textures");
    let mesh_dir = req.eff_dir.join("meshes");
    let anim_dir = req.eff_dir.join("anims");
    fs::create_dir_all(&tex_dir)?;
    fs::create_dir_all(&mesh_dir)?;
    fs::create_dir_all(&anim_dir)?;

    let allowed_set: HashSet<String> = req
        .allowed_names
        .as_ref()
        .map(|v| v.iter().map(|s| s.to_lowercase()).collect())
        .unwrap_or_default();
    let mut filter_active = !allowed_set.is_empty();
    let eff_tokens: Vec<String> = req
        .eff_name
        .to_lowercase()
        .split(['_', '-'])
        .filter(|t| {
            t.len() >= 4
                && !matches!(*t, "eff" | "attack" | "mainstory" | "skill" | "trail" | "flash" | "loop")
        })
        .map(str::to_string)
        .collect();

    let raw_mats = collect_dir_materials(&req.raw_dir);
    let owned_dep_mats;
    let dep_mats: &[ParsedVfxMaterial] = match shared_dep_mats {
        Some(m) => m,
        None => {
            owned_dep_mats = collect_dir_materials(&req.dep_dir);
            &owned_dep_mats
        }
    };

    let mut mat_list: Vec<ParsedVfxMaterial> = Vec::new();
    let mut seen_mats: HashSet<String> = HashSet::new();
    let mut ref_tex_names: HashSet<String> = HashSet::new();
    fn push_mat(
        pm: &ParsedVfxMaterial,
        mat_list: &mut Vec<ParsedVfxMaterial>,
        seen_mats: &mut HashSet<String>,
        ref_tex_names: &mut HashSet<String>,
    ) {
        if seen_mats.insert(pm.name.to_lowercase()) {
            let mut cm = pm.clone();
            cm.diffuse_rel.clear();
            cm.mask_rel.clear();
            if !cm.diffuse_tex.is_empty() {
                ref_tex_names.insert(cm.diffuse_tex.to_lowercase());
            }
            if !cm.mask_tex.is_empty() {
                ref_tex_names.insert(cm.mask_tex.to_lowercase());
            }
            mat_list.push(cm);
        }
    }

    for rm in &raw_mats {
        push_mat(rm, &mut mat_list, &mut seen_mats, &mut ref_tex_names);
    }
    for dm in dep_mats {
        if !filter_active {
            push_mat(dm, &mut mat_list, &mut seen_mats, &mut ref_tex_names);
            continue;
        }
        let dt = dm.diffuse_tex.to_lowercase();
        let mt = dm.mask_tex.to_lowercase();
        if (!dt.is_empty() && allowed_set.contains(&dt))
            || (!mt.is_empty() && allowed_set.contains(&mt))
            || (!dm.stem_low.is_empty() && allowed_set.contains(&dm.stem_low))
        {
            push_mat(dm, &mut mat_list, &mut seen_mats, &mut ref_tex_names);
        }
    }

    let dep_pngs = collect_ext_recursive(&req.dep_dir, "png");
    let dep_objs = collect_ext_recursive(&req.dep_dir, "obj");
    let mut fallback_tok_filter = false;
    if filter_active && mat_list.is_empty() {
        let any_dep_hit = dep_pngs.iter().chain(dep_objs.iter()).any(|p| {
            p.file_stem()
                .and_then(|s| s.to_str())
                .is_some_and(|s| allowed_set.contains(&s.to_lowercase()))
        });
        if !any_dep_hit {
            filter_active = false;
            fallback_tok_filter = !req.allow_unfiltered_dep_fallback;
            if req.allow_unfiltered_dep_fallback {
                for dm in dep_mats {
                    push_mat(dm, &mut mat_list, &mut seen_mats, &mut ref_tex_names);
                }
            } else if !eff_tokens.is_empty() {
                for dm in dep_mats {
                    let dt = dm.diffuse_tex.to_lowercase();
                    if eff_tokens.iter().any(|t| dt.contains(t) || dm.stem_low.contains(t)) {
                        push_mat(dm, &mut mat_list, &mut seen_mats, &mut ref_tex_names);
                    }
                }
            }
        }
    }

    let allowed_tex: HashSet<String> = if filter_active {
        allowed_set.union(&ref_tex_names).cloned().collect()
    } else {
        HashSet::new()
    };
    let dep_tex_wanted = |stem_low: &str| -> bool {
        if filter_active {
            allowed_tex.contains(stem_low)
        } else if fallback_tok_filter && !eff_tokens.is_empty() {
            eff_tokens.iter().any(|t| stem_low.contains(t))
        } else {
            !fallback_tok_filter
        }
    };
    let dep_asset_wanted = |stem_low: &str| -> bool {
        if filter_active {
            allowed_set.contains(stem_low)
        } else if fallback_tok_filter && !eff_tokens.is_empty() {
            eff_tokens.iter().any(|t| stem_low.contains(t))
        } else {
            !fallback_tok_filter
        }
    };

    let mut tex_map: BTreeMap<String, String> = BTreeMap::new();
    for p in collect_ext_recursive(&req.raw_dir, "png") {
        if let Some(fname) = p.file_name().and_then(|s| s.to_str()) {
            let dst = tex_dir.join(fname);
            if !dst.exists() {
                let _ = fs::copy(&p, &dst);
            }
            if let Some(stem) = p.file_stem().and_then(|s| s.to_str()) {
                tex_map.insert(stem.to_lowercase(), format!("textures/{fname}"));
            }
        }
    }
    for p in &dep_pngs {
        let stem_low = p.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
        if !dep_tex_wanted(&stem_low) {
            continue;
        }
        if let Some(fname) = p.file_name().and_then(|s| s.to_str()) {
            let dst = tex_dir.join(fname);
            if !dst.exists() {
                let _ = fs::copy(p, &dst);
            }
            tex_map.insert(stem_low, format!("textures/{fname}"));
        }
    }

    for m in &mut mat_list {
        m.diffuse_rel = tex_map.get(&m.diffuse_tex.to_lowercase()).cloned().unwrap_or_default();
        m.mask_rel = tex_map.get(&m.mask_tex.to_lowercase()).cloned().unwrap_or_default();
    }

    let mut mesh_list: Vec<(String, String, f64, [f64; 3])> = Vec::new();
    let mut seen_meshes: HashSet<String> = HashSet::new();
    for (is_raw, op) in collect_ext_recursive(&req.raw_dir, "obj")
        .into_iter()
        .map(|p| (true, p))
        .chain(dep_objs.into_iter().map(|p| (false, p)))
    {
        let stem = op.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_string();
        if !is_raw && !dep_asset_wanted(&stem.to_lowercase()) {
            continue;
        }
        let Some(fname) = op.file_name().and_then(|s| s.to_str()) else { continue };
        if !seen_meshes.insert(fname.to_lowercase()) {
            continue;
        }
        let dst = mesh_dir.join(fname);
        if !dst.exists() {
            let _ = fs::copy(&op, &dst);
        }
        let (span, ctr) = parse_obj_bounds(&dst);
        mesh_list.push((
            stem,
            format!("meshes/{fname}"),
            round3_f64(span),
            [round3_f64(ctr[0]), round3_f64(ctr[1]), round3_f64(ctr[2])],
        ));
    }

    let mut anim_files: Vec<String> = Vec::new();
    let mut seen_anims: HashSet<String> = HashSet::new();
    for (is_raw, ap) in collect_ext_recursive(&req.raw_dir, "anim")
        .into_iter()
        .map(|p| (true, p))
        .chain(collect_ext_recursive(&req.dep_dir, "anim").into_iter().map(|p| (false, p)))
    {
        let stem_low = ap.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
        if !is_raw && !dep_asset_wanted(&stem_low) {
            continue;
        }
        let Some(fname) = ap.file_name().and_then(|s| s.to_str()) else { continue };
        if !seen_anims.insert(fname.to_lowercase()) {
            continue;
        }
        let dst = anim_dir.join(fname);
        if !dst.exists() {
            let _ = fs::copy(&ap, &dst);
        }
        anim_files.push(format!("anims/{fname}"));
    }

    let raw_parsed = parse_vfx_raw_dir(&req.raw_dir);
    let prefab_mats: Vec<&ParsedVfxMaterial> = {
        let f: Vec<&ParsedVfxMaterial> = mat_list
            .iter()
            .filter(|m| !m.diffuse_rel.is_empty() || m.tint != [1.0, 1.0, 1.0, 1.0])
            .collect();
        if f.is_empty() { mat_list.iter().collect() } else { f }
    };
    let tex_rels: Vec<String> = tex_map.values().cloned().collect();
    let visible_tex_rels: Vec<String> = {
        let f: Vec<String> = tex_rels
            .iter()
            .filter(|t| {
                let st = Path::new(t).file_stem().and_then(|s| s.to_str()).unwrap_or("");
                !is_utility_vfx_tex(st)
            })
            .cloned()
            .collect();
        if f.is_empty() { tex_rels.clone() } else { f }
    };
    let visible_mats: Vec<&ParsedVfxMaterial> = {
        let f: Vec<&ParsedVfxMaterial> = prefab_mats
            .iter()
            .copied()
            .filter(|m| {
                if m.diffuse_rel.is_empty() {
                    return true;
                }
                let st = Path::new(&m.diffuse_rel).file_stem().and_then(|s| s.to_str()).unwrap_or("");
                !is_utility_vfx_tex(st)
            })
            .collect();
        if f.is_empty() { prefab_mats.clone() } else { f }
    };

    let mut black_bg_cache: HashMap<String, bool> = HashMap::new();
    let mut eff_blend_mode = |mat_opt: Option<&ParsedVfxMaterial>, trel: &str| -> String {
        if let Some(m) = mat_opt {
            if m.blend_mode == "ADDITIVE" {
                return "ADDITIVE".to_string();
            }
        }
        if !trel.is_empty() {
            let is_blk = *black_bg_cache
                .entry(trel.to_string())
                .or_insert_with(|| is_black_bg_opaque_png(&req.eff_dir.join(trel)));
            if is_blk {
                return "ADDITIVE".to_string();
            }
        }
        mat_opt.map(|m| m.blend_mode.clone()).unwrap_or_else(|| "ADDITIVE".to_string())
    };

    let mut emitters: Vec<Value> = Vec::new();
    for (idx, pe) in raw_parsed.particle_systems.iter().enumerate() {
        let gkey = pe.ps.go_path_id.to_string();
        let tr = raw_parsed.transforms.get(&gkey);
        let pr = raw_parsed.renderers.get(&gkey);
        let mat_opt = if visible_mats.is_empty() { None } else { Some(visible_mats[idx % visible_mats.len()]) };
        let mut tex_rel = mat_opt
            .filter(|m| !m.diffuse_rel.is_empty())
            .map(|m| m.diffuse_rel.clone())
            .unwrap_or_else(|| {
                if visible_tex_rels.is_empty() {
                    String::new()
                } else {
                    visible_tex_rels[idx % visible_tex_rels.len()].clone()
                }
            });
        if !tex_rel.is_empty()
            && !visible_tex_rels.is_empty()
            && is_utility_vfx_tex(Path::new(&tex_rel).file_stem().and_then(|s| s.to_str()).unwrap_or(""))
        {
            tex_rel = visible_tex_rels[idx % visible_tex_rels.len()].clone();
        }
        let sc = pe.ps.start_color;
        let tint = mat_opt
            .map(|m| m.tint)
            .unwrap_or([f64::from(sc[0]), f64::from(sc[1]), f64::from(sc[2]), f64::from(sc[3])]);
        let combined = [
            round3_f64((f64::from(sc[0]) * tint[0]).clamp(0.05, 1.0)),
            round3_f64((f64::from(sc[1]) * tint[1]).clamp(0.05, 1.0)),
            round3_f64((f64::from(sc[2]) * tint[2]).clamp(0.05, 1.0)),
            round3_f64((f64::from(sc[3]) * tint[3]).clamp(0.15, 1.0)),
        ];
        let mut lpos = tr.map(|t| t.local_pos).unwrap_or([0.0, 0.0, 0.0]);
        let dist = (f64::from(lpos[0]).powi(2) + f64::from(lpos[1]).powi(2) + f64::from(lpos[2]).powi(2)).sqrt();
        if dist > 5.0 {
            lpos = [0.0, 0.0, 0.0];
        }
        let rmode = pr.map(|p| p.render_mode).unwrap_or(0);
        let mesh_rel = if rmode == 4 && !mesh_list.is_empty() {
            mesh_list[idx % mesh_list.len()].1.clone()
        } else {
            String::new()
        };
        emitters.push(json!({
            "id": pe.stem,
            "local_pos": lpos,
            "local_rot": tr.map(|t| t.local_rot).unwrap_or([0.0, 0.0, 0.0, 1.0]),
            "local_scale": tr.map(|t| t.local_scale).unwrap_or([1.0, 1.0, 1.0]),
            "duration": pe.ps.length_in_sec,
            "looping": pe.ps.looping,
            "start_lifetime": pe.ps.start_lifetime,
            "start_speed": pe.ps.start_speed,
            "start_size": round3_f64(f64::from(pe.ps.start_size).clamp(0.08, 0.75)),
            "color": combined,
            "emission_rate": round3_f64(f64::from(pe.ps.emission_rate).min(18.0)),
            "burst_count": pe.ps.burst_count,
            "shape_radius": pe.ps.shape_radius,
            "shape_angle": pe.ps.shape_angle,
            "gravity": pe.ps.gravity,
            "render_mode": rmode,
            "blend_mode": eff_blend_mode(mat_opt, &tex_rel),
            "uv_scroll": mat_opt.map(|m| m.uv_scroll).unwrap_or([0.0, 0.0]),
            "texture": tex_rel,
            "mesh": mesh_rel,
        }));
    }

    let mut mesh_items: Vec<Value> = Vec::new();
    for (idx, me) in mesh_list.iter().enumerate() {
        let mat_opt = if visible_mats.is_empty() { None } else { Some(visible_mats[idx % visible_mats.len()]) };
        let mut tex_rel = mat_opt
            .filter(|m| !m.diffuse_rel.is_empty())
            .map(|m| m.diffuse_rel.clone())
            .unwrap_or_else(|| {
                if visible_tex_rels.is_empty() {
                    String::new()
                } else {
                    visible_tex_rels[idx % visible_tex_rels.len()].clone()
                }
            });
        if !tex_rel.is_empty()
            && !visible_tex_rels.is_empty()
            && is_utility_vfx_tex(Path::new(&tex_rel).file_stem().and_then(|s| s.to_str()).unwrap_or(""))
        {
            tex_rel = visible_tex_rels[idx % visible_tex_rels.len()].clone();
        }
        mesh_items.push(json!({
            "name": me.0,
            "obj": me.1,
            "span": me.2,
            "texture": tex_rel,
            "blend_mode": eff_blend_mode(mat_opt, &tex_rel),
            "tint": mat_opt.map(|m| m.tint).unwrap_or([1.0, 0.85, 0.65, 0.85]),
            "uv_scroll": mat_opt.map(|m| m.uv_scroll).unwrap_or([0.4, 0.0]),
        }));
    }

    if emitters.is_empty() && mesh_items.is_empty() && !visible_tex_rels.is_empty() {
        let mat_opt = visible_mats.first().copied();
        let trel0 = &visible_tex_rels[0];
        emitters.push(json!({
            "id": "FallbackGlow",
            "local_pos": [0.0, 0.0, 0.0],
            "local_rot": [0.0, 0.0, 0.0, 1.0],
            "local_scale": [1.0, 1.0, 1.0],
            "duration": 1.2,
            "looping": req.eff_name.to_lowercase().contains("loop"),
            "start_lifetime": 0.65,
            "start_speed": 0.5,
            "start_size": 0.45,
            "color": mat_opt.map(|m| m.tint).unwrap_or([1.0, 0.85, 0.55, 0.85]),
            "emission_rate": 12.0,
            "burst_count": 4,
            "shape_radius": 0.15,
            "shape_angle": 30.0,
            "gravity": 0.0,
            "render_mode": 0,
            "blend_mode": eff_blend_mode(mat_opt, trel0),
            "uv_scroll": [0.0, 0.0],
            "texture": trel0,
            "mesh": "",
        }));
    }

    let mut max_dur = 1.5f64;
    let mut any_loop = req.eff_name.to_lowercase().contains("loop");
    for em in &emitters {
        let d = em.get("duration").and_then(Value::as_f64).unwrap_or(1.5);
        if d > max_dur {
            max_dur = d;
        }
        if em.get("looping").and_then(Value::as_bool).unwrap_or(false) {
            any_loop = true;
        }
    }
    let sorted_tex_rels: Vec<String> = tex_rels.into_iter().collect::<BTreeSet<_>>().into_iter().collect();
    let bundle = json!({
        "name": req.eff_name,
        "duration": round3_f64(max_dur),
        "looping": any_loop,
        "emitters": emitters,
        "mesh_items": mesh_items,
        "materials": mat_list,
        "textures": sorted_tex_rels,
        "anims": anim_files,
    });
    let out_path = req.eff_dir.join("vfx_bundle.json");
    let tmp = req.eff_dir.join("vfx_bundle.json.tmp");
    fs::write(&tmp, serde_json::to_vec_pretty(&bundle)?)?;
    atomic_replace_file(&tmp, &out_path)?;
    Ok(bundle)
}

/// Build a batch of VFX bundles in parallel sharing parsed dependency materials.
pub fn build_vfx_bundles_batch(spec: &VfxBatchSpec) -> Result<BTreeMap<String, String>> {
    let shared_mats = collect_dir_materials(&spec.shared_dep_dir);
    let results: Vec<Result<(String, String)>> = spec
        .items
        .par_iter()
        .map(|item| {
            build_vfx_bundle_from_dirs(item, Some(&shared_mats))?;
            Ok((
                item.eff_name.clone(),
                item.eff_dir.join("vfx_bundle.json").to_string_lossy().into_owned(),
            ))
        })
        .collect();
    let mut out = BTreeMap::new();
    for r in results {
        let (k, v) = r?;
        out.insert(k, v);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn scans_vfx_jsonl_with_dedup_key_preference_and_sorting() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_vfx_scan_{nanos}.jsonl"));
        let lines = [
            r#"{"k":"ab","type":"GameObject","name":"Eff_Zeta","blk":"a.blk","cab":"CAB-1","key":""}"#,
            r#"{"k":"ab","type":"GameObject","name":"Eff_Zeta","blk":"b.blk","cab":"CAB-2","key":"assets/eff_zeta.prefab"}"#,
            r#"{"k":"ab","type":"GameObject","name":"Eff_Alpha","blk":"c.blk","cab":"CAB-3","key":"assets/eff_alpha.prefab"}"#,
            r#"{"k":"ab","type":"GameObject","name":"NotAnEffect","blk":"d.blk","cab":"CAB-4","key":"assets/x.prefab"}"#,
            r#"{"k":"ab","type":"MonoBehaviour","name":"AnimatorEventPattern_Anby_Effect","blk":"e.blk","cab":"CAB-5","key":"k1"}"#,
            r#"{"k":"ab","type":"MonoBehaviour","name":"AnimatorEventPattern_Anby_Effect","blk":"e.blk","cab":"CAB-5","key":"dup"}"#,
            r#"{"k":"ab","type":"MonoBehaviour","name":"AnimatorEventPattern_Anby_Sound","blk":"e.blk","cab":"CAB-6","key":"skip"}"#,
        ];
        fs::write(&tmp, lines.join("\n") + "\n").unwrap();
        let res = scan_vfx_index_jsonl(&tmp).unwrap();
        assert_eq!(res.eff_prefabs.len(), 2);
        assert_eq!(res.eff_prefabs[0].name, "Eff_Alpha");
        assert_eq!(res.eff_prefabs[1].name, "Eff_Zeta");
        assert_eq!(res.eff_prefabs[1].blk, "b.blk");
        assert_eq!(res.evpats.len(), 1);
        assert_eq!(res.evpats[0].name, "AnimatorEventPattern_Anby_Effect");
        let _ = fs::remove_file(&tmp);
    }

    #[test]
    fn parses_raw_transform_and_particle_system() {
        let mut tbuf = vec![0u8; 68];
        tbuf[0..4].copy_from_slice(&0i32.to_le_bytes());
        tbuf[4..12].copy_from_slice(&42i64.to_le_bytes());
        tbuf[24..28].copy_from_slice(&1.0f32.to_le_bytes());
        tbuf[28..32].copy_from_slice(&2.5f32.to_le_bytes());
        tbuf[40..44].copy_from_slice(&1.5f32.to_le_bytes());
        tbuf[44..48].copy_from_slice(&1.5f32.to_le_bytes());
        tbuf[48..52].copy_from_slice(&1.5f32.to_le_bytes());
        tbuf[52..56].copy_from_slice(&0i32.to_le_bytes());
        tbuf[60..68].copy_from_slice(&99i64.to_le_bytes());
        let tr = parse_unity_transform_raw(&tbuf).unwrap();
        assert_eq!(tr.go_path_id, 42);
        assert_eq!(tr.local_pos[0], 2.5);
        assert_eq!(tr.father_path_id, 99);

        let mut pbuf = vec![0u8; 160];
        pbuf[4..12].copy_from_slice(&77i64.to_le_bytes());
        pbuf[12..16].copy_from_slice(&1.2f32.to_le_bytes());
        let ps = parse_particle_system_raw(&pbuf).unwrap();
        assert_eq!(ps.go_path_id, 77);
        assert!((ps.length_in_sec - 1.2).abs() < 1e-3);
        assert!(!ps.looping);
        assert_eq!(ps.burst_count, 6);
    }

    fn push_odin_str(buf: &mut Vec<u8>, s: &str, utf16: bool) {
        if utf16 {
            buf.push(1);
            let units: Vec<u16> = s.encode_utf16().collect();
            buf.extend_from_slice(&(units.len() as u32).to_le_bytes());
            for u in units {
                buf.extend_from_slice(&u.to_le_bytes());
            }
        } else {
            buf.push(0);
            buf.extend_from_slice(&(s.len() as u32).to_le_bytes());
            buf.extend_from_slice(s.as_bytes());
        }
    }

    #[test]
    fn parses_odin_evpat_utf8_utf16_and_raw_dir() {
        let mut payload = Vec::new();
        // Named node "patterns" -> StartOfArray (1)
        payload.push(0x03);
        push_odin_str(&mut payload, "patterns", false);
        payload.push(0x06);
        payload.extend_from_slice(&1i64.to_le_bytes());
        // Pattern element
        payload.push(0x04);
        payload.push(0x27);
        push_odin_str(&mut payload, "name", false);
        push_odin_str(&mut payload, "Attack_01", true);
        // entries array
        payload.push(0x03);
        push_odin_str(&mut payload, "entries", false);
        payload.push(0x06);
        payload.extend_from_slice(&1i64.to_le_bytes());
        // entry object
        payload.push(0x04);
        payload.push(0x27);
        push_odin_str(&mut payload, "EffectPatternName", false);
        push_odin_str(&mut payload, "Eff_Slash_01", false);
        payload.push(0x1F);
        push_odin_str(&mut payload, "normalizedTime", false);
        payload.extend_from_slice(&0.5f32.to_le_bytes());
        payload.push(0x03);
        push_odin_str(&mut payload, "EffectConfigPosRot", false);
        payload.push(0x03);
        push_odin_str(&mut payload, "TargetOption", false);
        payload.push(0x27);
        push_odin_str(&mut payload, "AttachPoint", false);
        push_odin_str(&mut payload, "Weapon_R", false);
        payload.push(0x05); // TargetOption
        payload.push(0x03);
        push_odin_str(&mut payload, "Offset", false);
        payload.push(0x03);
        push_odin_str(&mut payload, "PositionOffset", false);
        payload.push(0x1F);
        push_odin_str(&mut payload, "x", false);
        payload.extend_from_slice(&1.25f32.to_le_bytes());
        payload.push(0x1F);
        push_odin_str(&mut payload, "y", false);
        payload.extend_from_slice(&2.5f32.to_le_bytes());
        payload.push(0x1F);
        push_odin_str(&mut payload, "z", false);
        payload.extend_from_slice(&(-0.5f32).to_le_bytes());
        payload.push(0x05); // PositionOffset
        payload.push(0x05); // Offset
        payload.push(0x05); // EffectConfigPosRot
        payload.push(0x05); // entry
        payload.push(0x07);
        payload.push(0x05); // entries
        payload.push(0x05); // pattern
        payload.push(0x07);
        payload.push(0x05); // patterns
        payload.push(0x31);

        let mut dat = vec![0u8; 32];
        dat[28..32].copy_from_slice(&0u32.to_le_bytes()); // nlen = 0
        dat.extend_from_slice(&(payload.len() as u32).to_le_bytes());
        dat.extend_from_slice(&payload);

        let ev = parse_animator_event_pattern_raw(&dat);
        let list = ev.get("Attack_01").expect("missing Attack_01");
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].effect_name, "Eff_Slash_01");
        assert_eq!(list[0].attach_bone, "Weapon_R");
        assert_eq!(list[0].pos_offset, [1.25, 2.5, -0.5]);
        assert!((list[0].normalized_time - 0.5).abs() < 1e-6);

        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(format!("og_vfx_raw_{nanos}"));
        fs::create_dir_all(dir.join("Transform")).unwrap();
        fs::create_dir_all(dir.join("ParticleSystem")).unwrap();
        let mut tbuf = vec![0u8; 68];
        tbuf[4..12].copy_from_slice(&123i64.to_le_bytes());
        tbuf[24..28].copy_from_slice(&1.0f32.to_le_bytes());
        fs::write(dir.join("Transform/t1.dat"), &tbuf).unwrap();
        let mut pbuf = vec![0u8; 160];
        pbuf[4..12].copy_from_slice(&123i64.to_le_bytes());
        pbuf[12..16].copy_from_slice(&2.0f32.to_le_bytes());
        fs::write(dir.join("ParticleSystem/ps_a.dat"), &pbuf).unwrap();
        let parsed = parse_vfx_raw_dir(&dir);
        assert!(parsed.transforms.contains_key("123"));
        assert_eq!(parsed.particle_systems.len(), 1);
        assert_eq!(parsed.particle_systems[0].stem, "ps_a");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn builds_vfx_bundle_with_material_obj_and_black_bg_png() {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let root = std::env::temp_dir().join(format!("og_vfx_bld_{nanos}"));
        let raw_dir = root.join("raw");
        let dep_dir = root.join("dep");
        let eff_dir = root.join("eff");
        fs::create_dir_all(raw_dir.join("Transform")).unwrap();
        fs::create_dir_all(raw_dir.join("ParticleSystem")).unwrap();
        fs::create_dir_all(dep_dir.join("Materials")).unwrap();

        let mat = serde_json::json!({
            "m_Name": "Eff_Smoke_Mat",
            "m_SavedProperties": {
                "m_TexEnvs": {"_MainTex": {"m_Texture": {"Name": "T_Glow"}}},
                "m_Colors": {"_TintColor": {"r": 1.0, "g": 0.5, "b": 0.25, "a": 1.0}},
                "m_Floats": {"_DstBlend": 10.0}
            }
        });
        fs::write(dep_dir.join("Materials/Eff_Smoke_Mat.json"), serde_json::to_vec(&mat).unwrap()).unwrap();
        // Write 4x4 opaque black PNG -> triggers ADDITIVE override!
        let mut png_bytes = Vec::new();
        {
            let mut enc = png::Encoder::new(&mut png_bytes, 4, 4);
            enc.set_color(png::ColorType::Rgba);
            enc.set_depth(png::BitDepth::Eight);
            let mut wr = enc.write_header().unwrap();
            let px: Vec<u8> = [0u8, 0, 0, 255].repeat(16);
            wr.write_image_data(&px).unwrap();
        }
        fs::write(dep_dir.join("T_Glow.png"), &png_bytes).unwrap();
        fs::write(dep_dir.join("M_Arc.obj"), "v 0 0 0\nv 2 0 0\nv 0 1 0\n").unwrap();

        let mut pbuf = vec![0u8; 160];
        pbuf[4..12].copy_from_slice(&55i64.to_le_bytes());
        pbuf[12..16].copy_from_slice(&2.5f32.to_le_bytes());
        fs::write(raw_dir.join("ParticleSystem/ps_01.dat"), &pbuf).unwrap();

        assert!(is_black_bg_opaque_png(&dep_dir.join("T_Glow.png")));
        let b = build_vfx_bundle_from_dirs(
            &VfxBundleBuildReq {
                eff_name: "Eff_Test".into(),
                eff_dir: eff_dir.clone(),
                raw_dir,
                dep_dir,
                allowed_names: None,
                allow_unfiltered_dep_fallback: true,
            },
            None,
        )
        .unwrap();
        assert_eq!(b["emitters"][0]["blend_mode"], "ADDITIVE");
        assert_eq!(b["mesh_items"][0]["span"], 2.0);
        assert!(eff_dir.join("vfx_bundle.json").is_file());
        let _ = fs::remove_dir_all(&root);
    }
}
