//! Native parallel Rust HSR Asset Map builder (`opengacha-rs --game hsr build-asset-map`).
//!
//! Scans `.block` / `.asb` / `.blk` containers in a single Rayon pass with bounded chunking,
//! groups `assets/asbres/...` container records by category, includes `.pck` / `.bnk` audio
//! packages, and emits `hsr_asset_map.json` directly with zero Python JSONL overhead.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};
use std::time::Instant;

use rayon::prelude::*;
use serde::Serialize;

use crate::bundle::parse_any_bundle;
use crate::game::GameProfile;
use crate::games::hsr::{classify_hsr_asset_name, discover_hsr_layout, HsrAssetCategory};
use crate::unity::{class_id_name, SerializedFile, UnityAssetBundle};
use crate::{OgError, Result};

const ASSET_EXTS: [&str; 5] = ["block", "asb", "blk", "unity3d", "bundle"];
const AUDIO_EXTS: [&str; 2] = ["pck", "bnk"];

#[derive(Debug, Clone, Serialize)]
pub struct HsrMapEntry {
    pub category: String,
    pub key: String,
    pub display: String,
    pub sample_path: String,
    pub blocks: Vec<String>,
    pub cabs: Vec<String>,
    pub types: BTreeMap<String, usize>,
    pub count: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub size: Option<u64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct HsrAssetMap {
    pub game: &'static str,
    pub game_root: String,
    pub asb_dir: String,
    pub elapsed_s: f64,
    pub blocks_indexed: usize,
    pub failed_blocks: usize,
    pub total_cabs: usize,
    pub total_assets: usize,
    pub category_counts: BTreeMap<String, usize>,
    pub type_counts: BTreeMap<String, usize>,
    pub entries: Vec<HsrMapEntry>,
}

fn category_label(cat: HsrAssetCategory) -> &'static str {
    match cat {
        HsrAssetCategory::Character => "Characters",
        HsrAssetCategory::Monster => "Monsters",
        HsrAssetCategory::Npc => "NPCs",
        HsrAssetCategory::Weapon => "Weapons",
        HsrAssetCategory::Stage => "Stages",
        HsrAssetCategory::Ui => "UI",
        HsrAssetCategory::Prop => "Props",
        HsrAssetCategory::Effect => "Effects",
        HsrAssetCategory::Story => "Story",
        HsrAssetCategory::Unknown => "Other",
    }
}

fn strip_prefix_token(stem: &str) -> &str {
    const PREFIXES: [&str; 12] = [
        "lightcone",
        "character",
        "monster",
        "avatar",
        "weapon",
        "sprite",
        "stage",
        "boss",
        "char",
        "prop",
        "art",
        "npc",
    ];
    let lower = stem.to_ascii_lowercase();
    for p in PREFIXES {
        if let Some(rest) = lower.strip_prefix(p) {
            if let Some(after) = rest.strip_prefix('_').or_else(|| rest.strip_prefix('-')) {
                let trim_len = stem.len() - after.len();
                return &stem[trim_len..];
            }
        }
    }
    for p in ["ui", "eff"] {
        if let Some(rest) = lower.strip_prefix(p) {
            if let Some(after) = rest.strip_prefix('_').or_else(|| rest.strip_prefix('-')) {
                let trim_len = stem.len() - after.len();
                return &stem[trim_len..];
            }
        }
    }
    stem
}

fn title_case_ascii(s: &str) -> String {
    s.split_whitespace()
        .map(|w| {
            let mut chs = w.chars();
            match chs.next() {
                None => String::new(),
                Some(first) => first.to_ascii_uppercase().to_string() + chs.as_str(),
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

fn friendly_display_name(key: &str, fallback: &str) -> String {
    let norm = key.replace('\\', "/");
    let norm = norm.trim();
    if norm.to_ascii_lowercase().starts_with("assets/asbres/characters/avatar/") {
        let parts: Vec<&str> = norm.split('/').collect();
        if parts.len() >= 6 {
            let char_name = title_case_ascii(&parts[4].replace('_', " "));
            let variant = parts[5].replace('_', " ").trim().to_string();
            return if !variant.is_empty() {
                format!("{char_name} ({variant})")
            } else {
                char_name
            };
        }
    }
    let src = if !norm.is_empty() { norm } else { fallback };
    let stem = Path::new(src)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(fallback);
    let cleaned = strip_prefix_token(stem).replace('_', " ");
    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        stem.to_string()
    } else {
        trimmed.to_string()
    }
}

fn collect_files_with_exts(root: &Path, exts: &[&str], out: &mut Vec<PathBuf>) {
    let Ok(rd) = fs::read_dir(root) else {
        return;
    };
    for ent in rd.flatten() {
        let p = ent.path();
        if p.is_dir() {
            collect_files_with_exts(&p, exts, out);
        } else if p
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| exts.iter().any(|x| e.eq_ignore_ascii_case(x)))
        {
            out.push(p);
        }
    }
}

#[derive(Default)]
struct GroupAgg {
    category: &'static str,
    key: String,
    display: String,
    sample_path: String,
    blocks: BTreeSet<String>,
    cabs: BTreeSet<String>,
    types: BTreeMap<String, usize>,
    count: usize,
}

#[derive(Default)]
struct BlkRecs {
    failed: bool,
    cabs: usize,
    assets: usize,
    rows: Vec<(&'static str, String, String, String, String, String)>, // (cat, gkey, raw_key, blk_name, cab_name, type_name)
}

fn scan_one_block(path: &Path) -> BlkRecs {
    let mut out = BlkRecs::default();
    let blk_name = path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_string();
    let Ok(raw) = fs::read(path) else {
        out.failed = true;
        return out;
    };
    let Ok(bundles) = parse_any_bundle(&raw, GameProfile::HonkaiStarRail) else {
        out.failed = true;
        return out;
    };
    for bundle in bundles {
        for entry in bundle.files {
            if entry.path.ends_with(".resS") || entry.path.ends_with(".resource") {
                continue;
            }
            let Ok(sf) = SerializedFile::parse(&entry.data) else {
                continue;
            };
            out.cabs += 1;
            let obj_by_pid: HashMap<i64, usize> = sf
                .objects
                .iter()
                .enumerate()
                .map(|(i, o)| (o.path_id, i))
                .collect();
            for obj in &sf.objects {
                if obj.class_id != 142 {
                    continue;
                }
                let Ok(ab) = UnityAssetBundle::parse(&sf, &entry.data, obj) else {
                    continue;
                };
                for (key, pptr) in ab.container {
                    if pptr.file_id != 0 || pptr.is_null() {
                        continue;
                    }
                    let Some(&oi) = obj_by_pid.get(&pptr.path_id) else {
                        continue;
                    };
                    let o = &sf.objects[oi];
                    let cat = classify_hsr_asset_name(&key);
                    let cat_str = category_label(cat);
                    let norm = key.replace('\\', "/");
                    let parts: Vec<&str> = norm.split('/').collect();
                    let gkey = if cat == HsrAssetCategory::Character
                        && parts.len() >= 6
                        && parts[3].eq_ignore_ascii_case("avatar")
                    {
                        parts[..6].join("/")
                    } else if parts.len() >= 5 {
                        parts[..5].join("/")
                    } else {
                        norm.clone()
                    };
                    let tname = class_id_name(o.class_id).to_string();
                    out.assets += 1;
                    out.rows.push((
                        cat_str,
                        gkey,
                        norm,
                        blk_name.clone(),
                        entry.path.clone(),
                        tname,
                    ));
                }
            }
        }
    }
    out
}

/// Build the structured HSR Asset Map JSON directly in Rust using bounded Rayon chunks.
pub fn build_hsr_asset_map(
    game_root: &Path,
    out_json: &Path,
    max_blocks: usize,
    chunk_size: usize,
) -> Result<HsrAssetMap> {
    let t0 = Instant::now();
    let layout = discover_hsr_layout(game_root);
    let asb_dir = layout.asb_dir.unwrap_or_else(|| {
        let win = game_root
            .join("StarRail_Data")
            .join("StreamingAssets")
            .join("Asb")
            .join("Windows");
        if win.is_dir() {
            win
        } else {
            game_root.to_path_buf()
        }
    });
    if !asb_dir.is_dir() {
        return Err(OgError::InvalidFormat(format!(
            "HSR Asb directory does not exist: {}",
            asb_dir.display()
        )));
    }

    let mut blocks = Vec::new();
    collect_files_with_exts(&asb_dir, &ASSET_EXTS, &mut blocks);
    blocks.sort();
    if max_blocks > 0 && blocks.len() > max_blocks {
        blocks.truncate(max_blocks);
    }
    if blocks.is_empty() {
        return Err(OgError::InvalidFormat(format!(
            "No HSR container files found under {}",
            asb_dir.display()
        )));
    }

    let mut groups: HashMap<(&'static str, String), GroupAgg> = HashMap::new();
    let mut category_counts: BTreeMap<String, usize> = BTreeMap::new();
    let mut type_counts: BTreeMap<String, usize> = BTreeMap::new();
    let mut total_cabs = 0usize;
    let mut total_assets = 0usize;
    let mut failed_blocks = 0usize;

    let step = chunk_size.max(1);
    for chunk in blocks.chunks(step) {
        let recs: Vec<BlkRecs> = chunk.par_iter().map(|p| scan_one_block(p)).collect();
        for r in recs {
            if r.failed {
                failed_blocks += 1;
            }
            total_cabs += r.cabs;
            total_assets += r.assets;
            for (cat_str, gkey, raw_key, blk_name, cab_name, tname) in r.rows {
                *type_counts.entry(tname.clone()).or_insert(0) += 1;
                let map_key = (cat_str, gkey.clone());
                let ent = groups.entry(map_key).or_insert_with(|| {
                    *category_counts.entry(cat_str.to_string()).or_insert(0) += 1;
                    GroupAgg {
                        category: cat_str,
                        display: friendly_display_name(&raw_key, &blk_name),
                        sample_path: raw_key.clone(),
                        key: gkey,
                        ..Default::default()
                    }
                });
                ent.count += 1;
                ent.blocks.insert(blk_name);
                if ent.cabs.len() < 64 {
                    ent.cabs.insert(cab_name);
                }
                *ent.types.entry(tname).or_insert(0) += 1;
            }
        }
    }

    let mut entries: Vec<HsrMapEntry> = groups
        .into_values()
        .map(|g| HsrMapEntry {
            category: g.category.to_string(),
            key: g.key,
            display: g.display,
            sample_path: g.sample_path,
            blocks: g.blocks.into_iter().collect(),
            cabs: g.cabs.into_iter().collect(),
            types: g.types,
            count: g.count,
            size: None,
        })
        .collect();

    if let Some(audio_dir) = layout.audio_dir {
        let mut audio_files = Vec::new();
        collect_files_with_exts(&audio_dir, &AUDIO_EXTS, &mut audio_files);
        audio_files.sort();
        for p in audio_files {
            let rel = p
                .strip_prefix(&audio_dir)
                .unwrap_or(&p)
                .to_string_lossy()
                .replace('\\', "/");
            let disp = p
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("audio")
                .replace('_', " ");
            let fname = p
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_string();
            let sz = fs::metadata(&p).map(|m| m.len()).ok();
            let mut types = BTreeMap::new();
            types.insert("AudioPackage".to_string(), 1);
            *category_counts.entry("Audio".to_string()).or_insert(0) += 1;
            entries.push(HsrMapEntry {
                category: "Audio".to_string(),
                key: rel,
                display: disp,
                sample_path: p.to_string_lossy().into_owned(),
                blocks: vec![fname],
                cabs: Vec::new(),
                types,
                count: 1,
                size: sz,
            });
        }
    }

    entries.sort_by(|a, b| {
        a.category
            .cmp(&b.category)
            .then_with(|| a.display.to_ascii_lowercase().cmp(&b.display.to_ascii_lowercase()))
            .then_with(|| a.key.to_ascii_lowercase().cmp(&b.key.to_ascii_lowercase()))
    });

    let doc = HsrAssetMap {
        game: "hsr",
        game_root: game_root.to_string_lossy().into_owned(),
        asb_dir: asb_dir.to_string_lossy().into_owned(),
        elapsed_s: (t0.elapsed().as_secs_f64() * 100.0).round() / 100.0,
        blocks_indexed: blocks.len(),
        failed_blocks,
        total_cabs,
        total_assets,
        category_counts,
        type_counts,
        entries,
    };

    if let Some(parent) = out_json.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp = out_json.with_extension("json.tmp");
    {
        let fh = File::create(&tmp)?;
        let mut bw = BufWriter::new(fh);
        serde_json::to_writer_pretty(&mut bw, &doc)?;
        bw.flush()?;
    }
    fs::rename(&tmp, out_json)?;
    Ok(doc)
}
