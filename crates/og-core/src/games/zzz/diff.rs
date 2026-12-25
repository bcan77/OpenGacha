//! Native patch-diff catalog mapper (Phase 14B).
//!
//! Mirrors `openzenless/diff.py::map_blocks_to_catalog_assets()` and optionally computes
//! `Res.dat` diffs in the same invocation.

use std::collections::{BTreeSet, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use serde::Deserialize;
use serde_json::{json, Value};

use crate::games::zzz::res_dat::{diff_res_dat, NapResDat};
use crate::Result;

#[derive(Debug, Clone, Deserialize, Default)]
pub struct CatalogDiffRequest {
    #[serde(default)]
    pub block_names: Vec<String>,
    #[serde(default)]
    pub added_asset_hashes: Option<Vec<Value>>,
    #[serde(default)]
    pub added_bundle_hashes: Option<Vec<Value>>,
    #[serde(default)]
    pub shared_blocks_count: Option<usize>,
    #[serde(default)]
    pub old_res_dat: Option<PathBuf>,
    #[serde(default)]
    pub new_res_dat: Option<PathBuf>,
    #[serde(default)]
    pub char_index_path: Option<PathBuf>,
    #[serde(default)]
    pub entities_index_path: Option<PathBuf>,
    #[serde(default)]
    pub map_index_path: Option<PathBuf>,
    #[serde(default)]
    pub media_index_path: Option<PathBuf>,
    #[serde(default)]
    pub char_index: Option<Value>,
    #[serde(default)]
    pub entities_index: Option<Value>,
    #[serde(default)]
    pub map_index: Option<Value>,
    #[serde(default)]
    pub media_index: Option<Value>,
}

fn norm_blk_name(v: Option<&Value>) -> String {
    let Some(s) = v.and_then(|x| match x {
        Value::String(st) => Some(st.as_str()),
        _ => None,
    }) else {
        return String::new();
    };
    let clean = s.replace('\\', "/");
    let trimmed = clean.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    Path::new(trimmed)
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or(trimmed)
        .to_string()
}

fn parse_hash_val(v: &Value) -> Option<u64> {
    match v {
        Value::Number(n) => n.as_u64().or_else(|| n.as_i64().map(|x| x as u64)),
        Value::String(s) => {
            let t = s.trim();
            if t.is_empty() {
                return None;
            }
            if let Some(hex) = t.strip_prefix("0x").or_else(|| t.strip_prefix("0X")) {
                u64::from_str_radix(hex, 16).ok()
            } else {
                t.parse::<u64>().ok().or_else(|| t.parse::<i64>().ok().map(|x| x as u64))
            }
        }
        _ => None,
    }
}

fn collect_hashes(arr: Option<&Vec<Value>>) -> HashSet<u64> {
    let mut out = HashSet::new();
    if let Some(items) = arr {
        for item in items {
            if let Some(h) = parse_hash_val(item) {
                out.insert(h);
            }
        }
    }
    out
}

fn entry_primary_blocks(entry: &Value) -> BTreeSet<String> {
    let mut blks = BTreeSet::new();
    let Some(obj) = entry.as_object() else { return blks };
    for field in ["prefab_blk", "blk"] {
        let bn = norm_blk_name(obj.get(field));
        if !bn.is_empty() {
            blks.insert(bn);
        }
    }
    for field in ["mesh_blks", "anim_blks", "blocks", "blks"] {
        if let Some(arr) = obj.get(field).and_then(Value::as_array) {
            for item in arr {
                let bn = norm_blk_name(Some(item));
                if !bn.is_empty() {
                    blks.insert(bn);
                }
            }
        }
    }
    blks
}

fn map_primary_blocks(entry: &Value) -> BTreeSet<String> {
    let mut blks = BTreeSet::new();
    let Some(obj) = entry.as_object() else { return blks };
    if let Some(st) = obj.get("streaming").and_then(Value::as_object) {
        let bn = norm_blk_name(st.get("manifest_blk"));
        if !bn.is_empty() {
            blks.insert(bn);
        }
        if let Some(arr) = st.get("blks").and_then(Value::as_array) {
            for item in arr {
                let bn = norm_blk_name(Some(item));
                if !bn.is_empty() {
                    blks.insert(bn);
                }
            }
        }
    }
    if let Some(bs) = obj.get("base_scene").and_then(Value::as_object) {
        let bn = norm_blk_name(bs.get("blk"));
        if !bn.is_empty() {
            blks.insert(bn);
        }
    }
    if let Some(extras) = obj.get("extra_scenes").and_then(Value::as_array) {
        for es in extras {
            if let Some(em) = es.as_object() {
                let bn = norm_blk_name(em.get("blk"));
                if !bn.is_empty() {
                    blks.insert(bn);
                }
            }
        }
    }
    blks
}

fn entry_hashes(entry: &Value) -> (HashSet<u64>, HashSet<u64>) {
    let mut ph = HashSet::new();
    let mut bh = HashSet::new();
    let Some(obj) = entry.as_object() else { return (ph, bh) };
    if let Some(pk) = obj.get("prefab_key").and_then(parse_hash_val) {
        ph.insert(pk);
    }
    if let Some(st) = obj.get("streaming").and_then(Value::as_object) {
        if let Some(arr) = st.get("hashes").and_then(Value::as_array) {
            for item in arr {
                if let Some(h) = parse_hash_val(item) {
                    ph.insert(h);
                }
            }
        }
    }
    if let Some(arr) = obj.get("bundle_hashes").and_then(Value::as_array) {
        for item in arr {
            if let Some(h) = parse_hash_val(item) {
                bh.insert(h);
            }
        }
    }
    (ph, bh)
}

fn load_json_opt(inline: Option<&Value>, path: Option<&PathBuf>) -> Result<Value> {
    if let Some(v) = inline {
        return Ok(v.clone());
    }
    if let Some(p) = path {
        if p.is_file() {
            let raw = fs::read(p)?;
            return Ok(serde_json::from_slice(&raw)?);
        }
    }
    Ok(json!({}))
}

fn unwrap_dict<'a>(v: &'a Value, inner_key: &str) -> Option<&'a serde_json::Map<String, Value>> {
    let map = v.as_object()?;
    if let Some(inner) = map.get(inner_key).and_then(Value::as_object) {
        return Some(inner);
    }
    Some(map)
}

/// Map changed `.blk` filenames / hashes to catalog entries matching `openzenless/diff.py`.
pub fn map_blocks_to_catalog_assets(req: &CatalogDiffRequest) -> Result<Value> {
    let mut target_blks: BTreeSet<String> = req
        .block_names
        .iter()
        .map(|b| {
            let s = b.replace('\\', "/");
            let t = s.trim();
            if t.is_empty() {
                String::new()
            } else {
                Path::new(t)
                    .file_name()
                    .and_then(|n| n.to_str())
                    .unwrap_or(t)
                    .to_string()
            }
        })
        .filter(|s| !s.is_empty())
        .collect();

    let mut hashes_mode = req.added_asset_hashes.is_some() || req.added_bundle_hashes.is_some();
    let mut ph_set = collect_hashes(req.added_asset_hashes.as_ref());
    let mut bh_set = collect_hashes(req.added_bundle_hashes.as_ref());
    let mut shared_blocks_count = req.shared_blocks_count;
    let mut res_diff_json: Option<Value> = None;

    if let (Some(old_p), Some(new_p)) = (&req.old_res_dat, &req.new_res_dat) {
        let old_res = NapResDat::parse(&fs::read(old_p)?)?;
        let new_res = NapResDat::parse(&fs::read(new_p)?)?;
        let d = diff_res_dat(&old_res, &new_res);
        target_blks.extend(d.added_blocks.iter().cloned());
        ph_set.extend(d.added_asset_hashes.iter().copied());
        bh_set.extend(d.added_bundle_hashes.iter().copied());
        shared_blocks_count = Some(d.shared_blocks_count);
        hashes_mode = true;
        res_diff_json = Some(serde_json::to_value(&d)?);
    }

    let allow_blk_match = !hashes_mode || shared_blocks_count.is_none_or(|c| c > 0);

    let chars_v = load_json_opt(req.char_index.as_ref(), req.char_index_path.as_ref())?;
    let ents_v = load_json_opt(req.entities_index.as_ref(), req.entities_index_path.as_ref())?;
    let maps_v = load_json_opt(req.map_index.as_ref(), req.map_index_path.as_ref())?;
    let media_v = load_json_opt(req.media_index.as_ref(), req.media_index_path.as_ref())?;

    let mut matched_blks: BTreeSet<String> = BTreeSet::new();

    let eval_match = |rec: &Value, primary_blks: &BTreeSet<String>| -> Option<Vec<String>> {
        if hashes_mode {
            let (eph, ebh) = entry_hashes(rec);
            if eph.iter().any(|h| ph_set.contains(h)) || ebh.iter().any(|h| bh_set.contains(h)) {
                let hits: Vec<String> = primary_blks.intersection(&target_blks).cloned().collect();
                if !hits.is_empty() {
                    return Some(hits);
                }
                return Some(primary_blks.iter().cloned().collect());
            }
            if !eph.is_empty() || !ebh.is_empty() {
                return None;
            }
        }
        if allow_blk_match {
            let hits: Vec<String> = primary_blks.intersection(&target_blks).cloned().collect();
            if !hits.is_empty() {
                return Some(hits);
            }
        }
        None
    };

    let mut characters = Vec::new();
    if let Some(cmap) = unwrap_dict(&chars_v, "characters") {
        let mut keys: Vec<&String> = cmap.keys().collect();
        keys.sort();
        for cid in keys {
            let rec = &cmap[cid];
            let pblks = entry_primary_blocks(rec);
            if let Some(hits) = eval_match(rec, &pblks) {
                matched_blks.extend(hits.iter().cloned());
                characters.push(json!({"id": cid, "matched_blocks": hits}));
            }
        }
    }

    let mut ent_buckets = serde_json::Map::new();
    for bucket_key in ["monsters", "npcs", "weapons", "props"] {
        let mut rows = Vec::new();
        if let Some(bmap) = ents_v.get(bucket_key).and_then(Value::as_object) {
            let mut keys: Vec<&String> = bmap.keys().collect();
            keys.sort();
            for eid in keys {
                let rec = &bmap[eid];
                let pblks = entry_primary_blocks(rec);
                if let Some(hits) = eval_match(rec, &pblks) {
                    matched_blks.extend(hits.iter().cloned());
                    rows.push(json!({"id": eid, "category_src": bucket_key, "matched_blocks": hits}));
                }
            }
        }
        ent_buckets.insert(bucket_key.to_string(), Value::Array(rows));
    }

    let mut maps = Vec::new();
    if let Some(mmap) = unwrap_dict(&maps_v, "maps") {
        let mut keys: Vec<&String> = mmap.keys().collect();
        keys.sort();
        for mid in keys {
            let rec = &mmap[mid];
            let pblks = map_primary_blocks(rec);
            if let Some(hits) = eval_match(rec, &pblks) {
                matched_blks.extend(hits.iter().cloned());
                maps.push(json!({"id": mid, "matched_blocks": hits}));
            }
        }
    }

    let mut spine = Vec::new();
    if allow_blk_match {
        if let Some(smap) = media_v.get("spine").and_then(Value::as_object) {
            let mut keys: Vec<&String> = smap.keys().collect();
            keys.sort();
            for sid in keys {
                let rec = &smap[sid];
                let pblks = entry_primary_blocks(rec);
                let hits: Vec<String> = pblks.intersection(&target_blks).cloned().collect();
                if !hits.is_empty() {
                    matched_blks.extend(hits.iter().cloned());
                    let label = rec.get("name").and_then(Value::as_str).unwrap_or(sid.as_str());
                    spine.push(json!({"id": sid, "label": label, "matched_blocks": hits}));
                }
            }
        }
    }

    let mut ui_sprites = Vec::new();
    if allow_blk_match {
        if let Some(umap) = media_v.get("ui_sprites").and_then(Value::as_object) {
            let mut keys: Vec<&String> = umap.keys().collect();
            keys.sort();
            for skey in keys {
                let rec = &umap[skey];
                let pblks = entry_primary_blocks(rec);
                let hits: Vec<String> = pblks.intersection(&target_blks).cloned().collect();
                if !hits.is_empty() {
                    matched_blks.extend(hits.iter().cloned());
                    let label = rec.get("label").and_then(Value::as_str).unwrap_or(skey.as_str());
                    ui_sprites.push(json!({"id": skey, "label": label, "matched_blocks": hits}));
                }
            }
        }
    }

    let unmapped_blocks: Vec<String> = target_blks.difference(&matched_blks).cloned().collect();
    let mut out = json!({
        "characters": characters,
        "monsters": ent_buckets["monsters"],
        "npcs": ent_buckets["npcs"],
        "weapons": ent_buckets["weapons"],
        "props": ent_buckets["props"],
        "maps": maps,
        "spine": spine,
        "ui_sprites": ui_sprites,
        "unmapped_blocks": unmapped_blocks,
    });
    if let Some(rd) = res_diff_json {
        if let Some(m) = out.as_object_mut() {
            m.insert("res_diff".to_string(), rd);
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn maps_blocks_and_hashes_matching_python_semantics() {
        let req = CatalogDiffRequest {
            block_names: vec!["Blocks/100.blk".into(), "999.blk".into()],
            added_asset_hashes: Some(vec![json!("12345")]),
            added_bundle_hashes: Some(vec![]),
            shared_blocks_count: Some(10),
            char_index: Some(json!({
                "Anbi": {"prefab_blk": "Blocks/100.blk", "prefab_key": "12345"},
                "Old": {"prefab_blk": "Blocks/100.blk", "prefab_key": "777"}
            })),
            entities_index: Some(json!({"monsters": {"BossA": {"prefab_blk": "Blocks/100.blk"}}})),
            map_index: Some(json!({"City": {"base_scene": {"blk": "Blocks/100.blk"}}})),
            media_index: Some(json!({"spine": {"S1": {"name": "Hero", "blks": ["Blocks/100.blk"]}}})),
            ..Default::default()
        };
        let res = map_blocks_to_catalog_assets(&req).unwrap();
        assert_eq!(res["characters"].as_array().unwrap().len(), 1);
        assert_eq!(res["characters"][0]["id"], "Anbi");
        assert_eq!(res["monsters"].as_array().unwrap().len(), 1);
        assert_eq!(res["maps"].as_array().unwrap().len(), 1);
        assert_eq!(res["spine"].as_array().unwrap().len(), 1);
        assert_eq!(res["unmapped_blocks"], json!(["999.blk"]));
    }
}
