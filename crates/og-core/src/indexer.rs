//! Parallel pure-Rust whole-game bundle scanner (`scan-blks`) and OZ v5 JSONL index dumper (`dump-index`).

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::{Component, Path, PathBuf};
use std::sync::OnceLock;
use std::time::Instant;

use rayon::prelude::*;
use regex::Regex;
use serde::Serialize;
use serde_json::json;

use crate::bundle::parse_any_bundle;
use crate::game::GameProfile;
use crate::unity::{
    cab_basename_lower, class_id_name, SerializedFile, UnityAnimator, UnityAssetBundle,
    UnityGameObject, UnityMonoBehaviourHeader, UnityMonoScript, UnityObjectInfo,
};
use crate::{OgError, Result};

const BUNDLE_EXTENSIONS: [&str; 6] = ["blk", "block", "asb", "unity3d", "bundle", "ab"];

/// Indexed Unity asset record discovered inside a bundle container.
#[derive(Debug, Clone, Serialize)]
pub struct ScannedAsset {
    pub blk: String,
    pub cab: String,
    pub path_id: i64,
    pub class_id: i32,
    pub class_name: String,
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub container_path: Option<String>,
}

/// Summary report emitted by `scan_blocks_dir`.
#[derive(Debug, Clone, Serialize)]
pub struct BlkScanSummary {
    pub blk_count: usize,
    pub cab_count: usize,
    pub object_count: usize,
    pub elapsed_ms: f64,
    pub class_counts: BTreeMap<String, usize>,
    pub assets: Vec<ScannedAsset>,
}

/// Summary statistics emitted by `dump_oz_index_jsonl`.
#[derive(Debug, Clone, Serialize)]
pub struct OzIndexDumpStats {
    pub blk_count: usize,
    pub failed_count: usize,
    pub cab_count: usize,
    pub record_count: usize,
    pub elapsed_ms: f64,
}

fn is_bundle_file(path: &Path) -> bool {
    path.extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| BUNDLE_EXTENSIONS.iter().any(|ext| e.eq_ignore_ascii_case(ext)))
}

fn collect_bundle_files(root: &Path, out: &mut Vec<PathBuf>) -> Result<()> {
    if root.is_file() {
        out.push(root.to_path_buf());
        return Ok(());
    }
    if !root.is_dir() {
        return Err(OgError::InvalidFormat(format!(
            "Bundle path does not exist: {}",
            root.display()
        )));
    }
    for entry in fs::read_dir(root)? {
        let p = entry?.path();
        if p.is_dir() {
            collect_bundle_files(&p, out)?;
        } else if is_bundle_file(&p) {
            out.push(p);
        }
    }
    Ok(())
}

/// Parallel Rayon scan of all `.blk` / `.asb` / `.unity3d` / `.bundle` files under `blocks_dir`.
pub fn scan_blocks_dir(
    blocks_dir: &Path,
    class_filter: Option<&HashSet<i32>>,
    name_filter: &str,
) -> Result<BlkScanSummary> {
    scan_blocks_dir_for(blocks_dir, GameProfile::Auto, class_filter, name_filter)
}

/// Profile-aware parallel Rayon scan across bundle containers.
pub fn scan_blocks_dir_for(
    blocks_dir: &Path,
    profile: GameProfile,
    class_filter: Option<&HashSet<i32>>,
    name_filter: &str,
) -> Result<BlkScanSummary> {
    let t0 = Instant::now();
    let mut blks = Vec::new();
    collect_bundle_files(blocks_dir, &mut blks)?;
    blks.sort();
    let blk_count = blks.len();
    let filter_lc = name_filter.trim().to_ascii_lowercase();

    struct PerBlkOut {
        cabs: usize,
        total_objs: usize,
        counts: BTreeMap<String, usize>,
        assets: Vec<ScannedAsset>,
    }

    let per_blk: Vec<PerBlkOut> = blks
        .par_iter()
        .filter_map(|blk_path| {
            let raw = fs::read(blk_path).ok()?;
            let bundles = parse_any_bundle(&raw, profile).ok()?;
            let blk_name = blk_path
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_string();

            let mut out = PerBlkOut {
                cabs: 0,
                total_objs: 0,
                counts: BTreeMap::new(),
                assets: Vec::new(),
            };

            for bundle in bundles {
                for entry in bundle.files {
                    let base = cab_basename_lower(&entry.path);
                    if base.ends_with(".ress") || base.ends_with(".resource") {
                        continue;
                    }
                    let Ok(sf) = SerializedFile::parse_with_profile(&entry.data, profile) else {
                        continue;
                    };
                    out.cabs += 1;
                    out.total_objs += sf.objects.len();

                    let mut ab_paths: HashMap<i64, String> = HashMap::new();
                    for obj in &sf.objects {
                        if obj.class_id == 142 {
                            if let Ok(ab) = UnityAssetBundle::parse(&sf, &entry.data, obj) {
                                for (k, pptr) in ab.container {
                                    if pptr.file_id == 0 && !pptr.is_null() {
                                        ab_paths.insert(pptr.path_id, k);
                                    }
                                }
                            }
                        }
                    }

                    for obj in &sf.objects {
                        let cname = class_id_name(obj.class_id);
                        *out.counts.entry(cname.to_string()).or_insert(0) += 1;
                        if let Some(cf) = class_filter {
                            if !cf.contains(&obj.class_id) {
                                continue;
                            }
                        }
                        let cpath = ab_paths.get(&obj.path_id).cloned();
                        let name = sf.read_object_name(&entry.data, obj).unwrap_or_default();
                        if !filter_lc.is_empty() {
                            let name_hit = name.to_ascii_lowercase().contains(&filter_lc);
                            let path_hit = cpath
                                .as_deref()
                                .is_some_and(|p| p.to_ascii_lowercase().contains(&filter_lc));
                            if !name_hit && !path_hit {
                                continue;
                            }
                        }
                        if name.is_empty() && cpath.is_none() && class_filter.is_none() {
                            continue;
                        }
                        out.assets.push(ScannedAsset {
                            blk: blk_name.clone(),
                            cab: base.clone(),
                            path_id: obj.path_id,
                            class_id: obj.class_id,
                            class_name: cname.to_string(),
                            name,
                            container_path: cpath,
                        });
                    }
                }
            }
            Some(out)
        })
        .collect();

    let mut cab_count = 0usize;
    let mut object_count = 0usize;
    let mut class_counts: BTreeMap<String, usize> = BTreeMap::new();
    let mut assets = Vec::new();
    for part in per_blk {
        cab_count += part.cabs;
        object_count += part.total_objs;
        for (k, v) in part.counts {
            *class_counts.entry(k).or_insert(0) += v;
        }
        assets.extend(part.assets);
    }

    Ok(BlkScanSummary {
        blk_count,
        cab_count,
        object_count,
        elapsed_ms: t0.elapsed().as_secs_f64() * 1000.0,
        class_counts,
        assets,
    })
}

fn oz_prefab_dir_regex() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        Regex::new(r"Assets/NapResources/NapStreaming/([A-Za-z0-9_.\-]+)/Prefab/?").unwrap()
    })
}

fn oz_mesh_path_regex() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        Regex::new(r"(?i)Assets/[A-Za-z0-9_./\- ()]+\.mesh").unwrap()
    })
}

fn is_oz_sector_token(tok: &str) -> bool {
    if tok.starts_with("MC_") {
        return false;
    }
    let bytes = tok.as_bytes();
    if bytes.len() < 3 || !bytes[0].is_ascii_uppercase() {
        return false;
    }
    let Some(us_pos) = bytes.iter().position(|&b| b == b'_') else {
        return false;
    };
    if us_pos == 0 || us_pos > 6 {
        return false;
    }
    if !bytes[..us_pos]
        .iter()
        .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
    {
        return false;
    }
    let rest = &tok[us_pos + 1..];
    let digits = rest.strip_suffix("_HLOD").unwrap_or(rest);
    !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit())
}

fn bytes_to_latin1(raw: &[u8]) -> String {
    raw.iter().map(|&b| char::from(b)).collect()
}

fn format_blk_rel(blk_path: &Path, base_dir: Option<&Path>) -> String {
    if let Some(base) = base_dir {
        if let Ok(rel) = blk_path.strip_prefix(base) {
            let s = rel.to_string_lossy().replace('\\', "/");
            if !rel.components().any(|c| matches!(c, Component::ParentDir)) && !s.is_empty() {
                return s;
            }
        }
        if let (Ok(abs_blk), Ok(abs_base)) = (fs::canonicalize(blk_path), fs::canonicalize(base)) {
            if let Ok(rel) = abs_blk.strip_prefix(&abs_base) {
                let s = rel.to_string_lossy().replace('\\', "/");
                if !s.is_empty() {
                    return s;
                }
            }
        }
    }
    let norm = blk_path.to_string_lossy().replace('\\', "/");
    let low = norm.to_ascii_lowercase();
    if let Some(idx) = low.find("/blocks/") {
        return norm[idx + "/blocks/".len()..].to_string();
    }
    blk_path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_string()
}

fn extract_stream_sectors(raw: &[u8]) -> Vec<String> {
    let mut seen: HashSet<String> = HashSet::new();
    let mut sectors: Vec<String> = Vec::new();
    let mut pos = 0usize;
    while pos + 8 <= raw.len() {
        let slen_i = i32::from_le_bytes(raw[pos..pos + 4].try_into().unwrap());
        if (3..=64).contains(&slen_i) {
            let slen = slen_i as usize;
            let pad = (4 - (slen & 3)) & 3;
            let end = pos + 4 + slen + pad;
            if end <= raw.len() {
                let pad_ok = raw[pos + 4 + slen..end].iter().all(|&b| b == 0);
                if pad_ok {
                    let chars_ok = raw[pos + 4..pos + 4 + slen]
                        .iter()
                        .all(|&b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_');
                    if chars_ok {
                        let tok = std::str::from_utf8(&raw[pos + 4..pos + 4 + slen]).unwrap_or("");
                        if is_oz_sector_token(tok) && seen.insert(tok.to_string()) {
                            sectors.push(tok.to_string());
                        }
                    }
                }
            }
        }
        pos += 4;
    }
    sectors
}

struct PerBlkIndexResult {
    cabs: usize,
    lines: Vec<String>,
}

fn index_single_bundle_to_jsonl(
    blk_path: &Path,
    base_dir: Option<&Path>,
    profile: GameProfile,
) -> Result<PerBlkIndexResult> {
    let raw = fs::read(blk_path)?;
    let bundles = parse_any_bundle(&raw, profile)?;
    let blk_rel = format_blk_rel(blk_path, base_dir);

    struct LoadedSf {
        cab: String,
        cab_lower: String,
        data: Vec<u8>,
        sf: SerializedFile,
        info_by_id: HashMap<i64, UnityObjectInfo>,
    }

    let mut sfs: Vec<LoadedSf> = Vec::new();
    for bundle in bundles {
        for entry in bundle.files {
            let cab_lower = cab_basename_lower(&entry.path);
            if cab_lower.ends_with(".ress") || cab_lower.ends_with(".resource") {
                continue;
            }
            let Ok(sf) = SerializedFile::parse_with_profile(&entry.data, profile) else {
                continue;
            };
            let mut info_by_id = HashMap::with_capacity(sf.objects.len());
            for oi in &sf.objects {
                info_by_id.insert(oi.path_id, *oi);
            }
            sfs.push(LoadedSf {
                cab: entry.path,
                cab_lower,
                data: entry.data,
                sf,
                info_by_id,
            });
        }
    }

    let mut lines: Vec<String> = Vec::new();
    let mut emitted_font = false;
    let mut emitted_shader = false;
    let mut target_scripts: HashMap<(String, i64), String> = HashMap::new();
    let mut has_target_scripts = false;

    for lsf in &sfs {
        let mut mesh_count = 0usize;
        let cab_low = &lsf.cab_lower;
        if cab_low.starts_with("buildplayer-") && !cab_low.ends_with(".sharedassets") {
            lines.push(json!({"k": "scene", "blk": blk_rel, "cab": lsf.cab}).to_string());
        }
        for oi in &lsf.sf.objects {
            match oi.class_id {
                43 => mesh_count += 1,
                128 if !emitted_font => {
                    emitted_font = true;
                    lines.push(json!({"k": "font", "blk": blk_rel}).to_string());
                }
                48 if !emitted_shader => {
                    emitted_shader = true;
                    lines.push(json!({"k": "shader", "blk": blk_rel}).to_string());
                }
                115 => {
                    if let Ok(ms) = UnityMonoScript::parse(&lsf.sf, &lsf.data, oi) {
                        let cls = if !ms.class_name.is_empty() {
                            ms.class_name
                        } else {
                            ms.name
                        };
                        if cls.eq_ignore_ascii_case("NapStreamingData")
                            || cls.eq_ignore_ascii_case("NapLodController")
                        {
                            target_scripts.insert((cab_low.clone(), oi.path_id), cls);
                            has_target_scripts = true;
                        }
                    }
                }
                _ => {}
            }
        }
        let deps: Vec<&str> = lsf
            .sf
            .externals
            .iter()
            .map(|x| x.file_name.as_str())
            .collect();
        lines.push(
            json!({
                "k": "cab",
                "blk": blk_rel,
                "cab": lsf.cab,
                "off": 0u64,
                "meshes": mesh_count,
                "deps": deps,
            })
            .to_string(),
        );
    }

    let mut main_container_by_id: HashMap<(String, i64), String> = HashMap::new();
    let mut preload_container_by_id: HashMap<(String, i64), String> = HashMap::new();

    for lsf in &sfs {
        let cab_low = &lsf.cab_lower;
        for oi in &lsf.sf.objects {
            if oi.class_id != 142 {
                continue;
            }
            let Ok(ab) = UnityAssetBundle::parse(&lsf.sf, &lsf.data, oi) else {
                continue;
            };
            for (key, preload_index, preload_size, asset) in &ab.container_entries {
                let mut main_type = "";
                let mut main_name = String::new();
                if asset.file_id == 0 {
                    if let Some(main_oi) = lsf.info_by_id.get(&asset.path_id) {
                        main_type = class_id_name(main_oi.class_id);
                        main_container_by_id
                            .insert((cab_low.clone(), main_oi.path_id), key.clone());
                        main_name = match main_oi.class_id {
                            1 => UnityGameObject::parse(&lsf.sf, &lsf.data, main_oi)
                                .map(|g| g.name)
                                .unwrap_or_default(),
                            95 => UnityAnimator::parse(&lsf.sf, &lsf.data, main_oi)
                                .ok()
                                .filter(|a| a.game_object.file_id == 0)
                                .and_then(|a| lsf.info_by_id.get(&a.game_object.path_id))
                                .and_then(|go_oi| {
                                    UnityGameObject::parse(&lsf.sf, &lsf.data, go_oi).ok()
                                })
                                .map(|g| g.name)
                                .unwrap_or_default(),
                            _ => lsf
                                .sf
                                .read_object_name(&lsf.data, main_oi)
                                .unwrap_or_default(),
                        };
                    }
                }
                if has_target_scripts && !ab.preload_table.is_empty() && *preload_size > 0 {
                    let safe_start = (*preload_index).max(0) as usize;
                    let safe_end = ((*preload_index).saturating_add(*preload_size)).max(0) as usize;
                    let clamped_end = safe_end.min(ab.preload_table.len());
                    if safe_start < clamped_end {
                        for pptr in &ab.preload_table[safe_start..clamped_end] {
                            if pptr.file_id == 0 {
                                preload_container_by_id
                                    .entry((cab_low.clone(), pptr.path_id))
                                    .or_insert_with(|| key.clone());
                            }
                        }
                    }
                }
                lines.push(
                    json!({
                        "k": "ab",
                        "blk": blk_rel,
                        "cab": lsf.cab,
                        "key": key,
                        "type": main_type,
                        "name": main_name,
                    })
                    .to_string(),
                );
            }
        }
    }

    for lsf in &sfs {
        let cab_low = &lsf.cab_lower;
        for oi in &lsf.sf.objects {
            if oi.class_id != 114 {
                continue;
            }
            let Ok(mb) = UnityMonoBehaviourHeader::parse(&lsf.sf, &lsf.data, oi) else {
                continue;
            };
            let script_name = if mb.script.path_id != 0 {
                let script_cab = if mb.script.file_id == 0 {
                    Some(cab_low.clone())
                } else if mb.script.file_id > 0 {
                    lsf.sf
                        .externals
                        .get((mb.script.file_id - 1) as usize)
                        .map(|ext| cab_basename_lower(&ext.file_name))
                } else {
                    None
                };
                script_cab
                    .and_then(|sc| target_scripts.get(&(sc, mb.script.path_id)))
                    .map(String::as_str)
                    .unwrap_or("")
            } else {
                ""
            };

            let obj_name = mb.name.as_str();
            let is_stream = script_name.eq_ignore_ascii_case("NapStreamingData")
                || obj_name
                    .to_ascii_lowercase()
                    .contains("napstreamingdata");
            let is_lod = script_name.eq_ignore_ascii_case("NapLodController")
                || (script_name.is_empty() && (32..=16_384).contains(&oi.byte_size));

            if is_stream {
                let payload = mb.raw_payload(&lsf.sf, &lsf.data, oi);
                if payload.is_empty() {
                    continue;
                }
                let text = bytes_to_latin1(payload);
                let (map_name, prefab_dir) = match oz_prefab_dir_regex().captures(&text) {
                    Some(cap) => (
                        cap[1].to_string(),
                        cap[0].trim_end_matches('/').to_string(),
                    ),
                    None => (obj_name.to_string(), String::new()),
                };
                let sectors = extract_stream_sectors(payload);
                let container = main_container_by_id
                    .get(&(cab_low.clone(), oi.path_id))
                    .or_else(|| preload_container_by_id.get(&(cab_low.clone(), oi.path_id)))
                    .map(String::as_str)
                    .unwrap_or("");
                lines.push(
                    json!({
                        "k": "stream",
                        "blk": blk_rel,
                        "cab": lsf.cab,
                        "key": container,
                        "size": oi.byte_size,
                        "map": map_name,
                        "prefab_dir": prefab_dir,
                        "sectors": sectors,
                    })
                    .to_string(),
                );
            } else if is_lod {
                let payload = mb.raw_payload(&lsf.sf, &lsf.data, oi);
                if payload.is_empty() {
                    continue;
                }
                let text = bytes_to_latin1(payload);
                if script_name.is_empty() {
                    let low_t = text.to_ascii_lowercase();
                    if !low_t.contains("assets/") || !low_t.contains(".mesh") {
                        continue;
                    }
                }
                let mut seen_paths: HashSet<String> = HashSet::new();
                let mut go_name: Option<String> = None;
                for m in oz_mesh_path_regex().find_iter(&text) {
                    let mp = m.as_str();
                    if !seen_paths.insert(mp.to_ascii_lowercase()) {
                        continue;
                    }
                    let gn = go_name.get_or_insert_with(|| {
                        if mb.game_object.file_id == 0 {
                            lsf.info_by_id
                                .get(&mb.game_object.path_id)
                                .and_then(|go_oi| {
                                    UnityGameObject::parse(&lsf.sf, &lsf.data, go_oi).ok()
                                })
                                .map(|g| g.name)
                                .unwrap_or_default()
                        } else {
                            String::new()
                        }
                    });
                    lines.push(
                        json!({
                            "k": "lod",
                            "blk": blk_rel,
                            "cab": lsf.cab,
                            "go": gn.as_str(),
                            "mesh_path": mp,
                        })
                        .to_string(),
                    );
                }
            }
        }
    }

    Ok(PerBlkIndexResult {
        cabs: sfs.len(),
        lines,
    })
}

/// Pure-Rust parallel drop-in replacement for AnimeStudio's `AS_DUMP_OZ_INDEX` JSONL dump.
pub fn dump_oz_index_jsonl(
    inputs: &[PathBuf],
    base_dir: Option<&Path>,
    out_jsonl: &Path,
    profile: GameProfile,
) -> Result<OzIndexDumpStats> {
    let t0 = Instant::now();
    let mut all_paths: Vec<PathBuf> = Vec::new();
    for inp in inputs {
        collect_bundle_files(inp, &mut all_paths)?;
    }
    all_paths.sort();
    all_paths.dedup();

    if let Some(parent) = out_jsonl.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent)?;
        }
    }
    let file = File::create(out_jsonl)?;
    let mut writer = BufWriter::with_capacity(256 * 1024, file);

    let mut cab_count = 0usize;
    let mut record_count = 0usize;
    let mut failed_count = 0usize;

    // Process in bounded chunks so peak RAM stays modest even on 2,500+ .blk builds.
    let chunk_size = 64usize;
    for chunk in all_paths.chunks(chunk_size) {
        let results: Vec<Result<PerBlkIndexResult>> = chunk
            .par_iter()
            .map(|p| index_single_bundle_to_jsonl(p, base_dir, profile))
            .collect();
        for res in results {
            match res {
                Ok(part) => {
                    cab_count += part.cabs;
                    for line in part.lines {
                        writeln!(writer, "{line}")?;
                        record_count += 1;
                    }
                }
                Err(_) => {
                    failed_count += 1;
                }
            }
        }
    }
    writer.flush()?;

    Ok(OzIndexDumpStats {
        blk_count: all_paths.len(),
        failed_count,
        cab_count,
        record_count,
        elapsed_ms: t0.elapsed().as_secs_f64() * 1000.0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn scan_blocks_dir_handles_empty_directory_and_missing_path() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_blk_scan_{nanos}"));
        fs::create_dir_all(&tmp).unwrap();
        let summary = scan_blocks_dir(&tmp, None, "").unwrap();
        assert_eq!(summary.blk_count, 0);
        assert_eq!(summary.object_count, 0);
        assert!(scan_blocks_dir(&tmp.join("does_not_exist"), None, "").is_err());
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn sector_token_matcher_matches_oz_dump_rules() {
        assert!(is_oz_sector_token("A_01"));
        assert!(is_oz_sector_token("CITY1_042_HLOD"));
        assert!(!is_oz_sector_token("MC_01"));
        assert!(!is_oz_sector_token("lower_01"));
        assert!(!is_oz_sector_token("A_"));
        assert!(!is_oz_sector_token("ABCDEFG_1"));
    }

    #[test]
    fn extract_stream_sectors_decodes_aligned_length_prefixed_tokens() {
        let mut buf = Vec::new();
        // "A_01" (len 4, pad 0)
        buf.extend_from_slice(&4i32.to_le_bytes());
        buf.extend_from_slice(b"A_01");
        // "MC_02" (excluded)
        buf.extend_from_slice(&5i32.to_le_bytes());
        buf.extend_from_slice(b"MC_02\0\0\0");
        // "ST_12_HLOD" (len 10, pad 2)
        buf.extend_from_slice(&10i32.to_le_bytes());
        buf.extend_from_slice(b"ST_12_HLOD\0\0");
        let got = extract_stream_sectors(&buf);
        assert_eq!(got, vec!["A_01", "ST_12_HLOD"]);
    }

    #[test]
    fn format_blk_rel_prefers_base_dir_then_blocks_segment() {
        let p = Path::new("/game/files/Blocks/sub/12345.blk");
        assert_eq!(format_blk_rel(p, Some(Path::new("/game/files/Blocks"))), "sub/12345.blk");
        assert_eq!(format_blk_rel(p, None), "sub/12345.blk");
    }
}
