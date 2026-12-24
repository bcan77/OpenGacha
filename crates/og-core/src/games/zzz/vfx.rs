//! Native ZZZ VFX index scanner (parallel Rayon + memchr byte scan) and raw Unity binary parsers.
//!
//! Mirrors `openzenless/vfx.py` (`_scan_eff_and_evpat_index`, `parse_unity_transform_raw`,
//! `parse_unity_gameobject_raw`, `parse_particle_system_raw`, `parse_particle_renderer_raw`).

use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::Path;

use rayon::prelude::*;
use serde::{Deserialize, Serialize};

use crate::Result;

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
}
