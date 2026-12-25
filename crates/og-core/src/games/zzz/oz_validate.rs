//! Native OZ v5 index validator, repair engine, and `prebuilt_index.zip` bundler (Phase 18).
//!
//! Mirrors `openzenless/indexer.py::validate_and_repair_indexes` and `bundle_prebuilt_index_snapshot`.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

use crate::fs_scan::collect_ordered_blks_with_prio;
use crate::game::GameProfile;
use crate::games::zzz::cab_map::{
    compute_transitive_dep_blks, read_cab_map_entries, retarget_cab_map_base,
};
use crate::games::zzz::oz_index::{
    merge_streaming_layer_scenes_pub, resolve_char_model_key_pub, score_model_candidate_pub,
    write_json_atomic_pub,
};
use crate::games::zzz::res_dat::NapResDat;
use crate::hash::xxh64;
use crate::indexer::dump_oz_index_jsonl;
use crate::zip_io::write_zip_deflate;
use crate::Result;

const NAP_INDEX_BLK_NAME: &str = "2837526243.blk";

fn wengine_ani_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"^(Weapon_[A-Z]_(?:Common_\d+|\d+))_(?:Ani_)?(?:Idle|Transform|Show)(?:_[A-Za-z0-9_]+)?$")
            .unwrap()
    })
}

fn transform_sfx_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)_Transform_(?:Idle|Loop|Start)$").unwrap())
}

fn char_stem_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_[A-Z][a-z]+)").unwrap())
}

fn p_core_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"_(?:Model|Fighting|MainCity|UI|NPC)$").unwrap())
}

fn avatar_strip_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^Avatar_(?:Male|Female)_Size\d+_").unwrap())
}

#[derive(Debug, Clone)]
pub struct ValidateOptions {
    pub map_dir: PathBuf,
    pub game_root: Option<PathBuf>,
    pub files_root: Option<PathBuf>,
    pub blk_dirs: Vec<PathBuf>,
    pub cab_bin: Option<PathBuf>,
    pub target_base_win: Option<String>,
    pub sections_index_file: Option<PathBuf>,
    pub fix: bool,
    pub allow_scan: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BundlePrebuiltOptions {
    pub map_dir: PathBuf,
    pub out_zip: PathBuf,
    pub game_root: Option<PathBuf>,
    pub files_root: Option<PathBuf>,
    pub blk_dirs: Vec<PathBuf>,
    pub cab_bin: Option<PathBuf>,
    pub target_base_win: Option<String>,
    pub sections_index_file: Option<PathBuf>,
    pub res_dat_cache: Option<PathBuf>,
}

fn norm_blk_ref(b: &str) -> String {
    let s = b.replace('\\', "/").trim().to_string();
    if s.is_empty() {
        return String::new();
    }
    let low = s.to_lowercase();
    if low.starts_with("blocks/") {
        return format!("Blocks/{}", &s[7..]);
    }
    if let Some(pos) = low.rfind("/blocks/") {
        return format!("Blocks/{}", &s[pos + 8..]);
    }
    let bn = Path::new(&s).file_name().and_then(|x| x.to_str()).unwrap_or(&s);
    format!("Blocks/{bn}")
}

fn blk_bn(b: &str) -> String {
    let norm = b.replace('\\', "/");
    Path::new(&norm).file_name().and_then(|x| x.to_str()).unwrap_or(&norm).to_string()
}

fn arr_nonempty(rec: &Map<String, Value>, k: &str) -> bool {
    rec.get(k).and_then(Value::as_array).map(|a| !a.is_empty()).unwrap_or(false)
}

fn get_i64(rec: &Map<String, Value>, k: &str) -> i64 {
    rec.get(k).and_then(|v| v.as_i64().or_else(|| v.as_f64().map(|f| f as i64))).unwrap_or(0)
}

fn get_str<'a>(rec: &'a Map<String, Value>, k: &str) -> &'a str {
    rec.get(k).and_then(Value::as_str).unwrap_or("")
}

fn get_str_vec(rec: &Map<String, Value>, k: &str) -> Vec<String> {
    rec.get(k)
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(|v| v.as_str().map(str::to_string)).collect())
        .unwrap_or_default()
}

fn is_zero_mesh_rec(rec: &Map<String, Value>) -> bool {
    !(arr_nonempty(rec, "mesh_blks") || arr_nonempty(rec, "extra_cabs") || get_i64(rec, "embedded_meshes") > 0)
}

fn fold_anim_into(parent: &mut Map<String, Value>, src: &Map<String, Value>, include_self_key: bool) -> bool {
    let mut changed = false;
    let mut ablks: Vec<String> = Vec::new();
    let mut ab_seen: HashSet<String> = HashSet::new();
    for raw_b in get_str_vec(parent, "anim_blks") {
        let nb = norm_blk_ref(&raw_b);
        if !nb.is_empty() && ab_seen.insert(nb.to_lowercase()) {
            ablks.push(nb);
        }
    }
    let mut src_blks = Vec::new();
    if include_self_key {
        src_blks.push(get_str(src, "prefab_blk").to_string());
    }
    src_blks.extend(get_str_vec(src, "anim_blks"));
    for raw_b in src_blks {
        let nb = norm_blk_ref(&raw_b);
        if !nb.is_empty() && ab_seen.insert(nb.to_lowercase()) {
            ablks.push(nb);
            changed = true;
        }
    }

    let mut akeys = get_str_vec(parent, "anim_keys");
    let mut ak_seen: HashSet<String> = akeys.iter().cloned().collect();
    let mut src_keys = Vec::new();
    if include_self_key {
        src_keys.push(get_str(src, "prefab_key").to_string());
    }
    src_keys.extend(get_str_vec(src, "anim_keys"));
    for raw_k in src_keys {
        let sk = raw_k.trim().to_string();
        if !sk.is_empty() && ak_seen.insert(sk.clone()) {
            akeys.push(sk);
            changed = true;
        }
    }
    if changed {
        let cur_ac = get_i64(parent, "anim_count").max(akeys.len() as i64);
        parent.insert("anim_blks".into(), json!(ablks));
        parent.insert("anim_keys".into(), json!(akeys));
        parent.insert("anim_count".into(), json!(cur_ac));
    }
    changed
}

fn read_json_map(path: &Path) -> Option<Map<String, Value>> {
    let raw = fs::read(path).ok()?;
    let text = String::from_utf8_lossy(&raw);
    match serde_json::from_str::<Value>(&text).ok()? {
        Value::Object(m) => Some(m),
        _ => None,
    }
}

fn resolve_blk_in_dirs(blk_dirs: &[PathBuf], blk_ref: &str) -> Option<PathBuf> {
    let bn = blk_bn(blk_ref);
    if bn.is_empty() {
        return None;
    }
    let norm = blk_ref.replace('\\', "/");
    let rel_tail = norm.split_once("Blocks/").map(|x| x.1).unwrap_or(norm.as_str());
    for d in blk_dirs {
        let c1 = d.join(rel_tail);
        if c1.is_file() { return Some(c1); }
        let c2 = d.join(&bn);
        if c2.is_file() { return Some(c2); }
        let c3 = d.join("Data").join(&bn);
        if c3.is_file() { return Some(c3); }
    }
    None
}

fn extract_nap_res_dat_bytes(idx_blk: &Path, cache_file: Option<&Path>) -> Option<Vec<u8>> {
    if let Some(cf) = cache_file {
        if let (Ok(bm), Ok(cm)) = (fs::metadata(idx_blk), fs::metadata(cf)) {
            if let (Ok(bt), Ok(ct)) = (bm.modified(), cm.modified()) {
                if ct >= bt && cm.len() > 1024 {
                    if let Ok(raw) = fs::read(cf) {
                        return Some(raw);
                    }
                }
            }
        }
    }
    let raw = fs::read(idx_blk).ok()?;
    let bundles = crate::bundle::parse_any_bundle(&raw, GameProfile::ZenlessZoneZero).ok()?;
    let mut best: Option<Vec<u8>> = None;
    for bundle in &bundles {
        for entry in &bundle.files {
            if entry.path.ends_with(".resS") || entry.path.ends_with(".resource") {
                continue;
            }
            let Ok(sf) = crate::unity::SerializedFile::parse_with_profile(&entry.data, GameProfile::ZenlessZoneZero) else {
                continue;
            };
            for ta in sf.extract_text_assets(&entry.data) {
                if ta.data.len() > 1024 && best.as_ref().map(|b| ta.data.len() > b.len()).unwrap_or(true) {
                    best = Some(ta.data);
                }
            }
        }
    }
    if let (Some(raw), Some(cf)) = (&best, cache_file) {
        if let Some(par) = cf.parent() {
            let _ = fs::create_dir_all(par);
        }
        let _ = fs::write(cf, raw);
    }
    best
}

fn load_map_of_objs(doc: &Option<Map<String, Value>>, key: &str) -> BTreeMap<String, Map<String, Value>> {
    let mut out = BTreeMap::new();
    if let Some(m) = doc {
        if let Some(Value::Object(inner)) = m.get(key) {
            for (k, v) in inner {
                if let Value::Object(obj) = v {
                    out.insert(k.clone(), obj.clone());
                }
            }
        }
    }
    out
}

/// Full native parity port of `openzenless/indexer.py::validate_and_repair_indexes`.
pub fn validate_and_repair_indexes(opts: &ValidateOptions) -> Result<Value> {
    let mdir = &opts.map_dir;
    let chars_p = mdir.join("oz_characters_index.json");
    let ents_p = mdir.join("oz_entities_index.json");
    let maps_p = mdir.join("oz_maps_index.json");
    let compat_chars_p = mdir.join("character_index_auto.json");
    let compat_stages_p = mdir.join("stage_index_auto.json");
    let bhs_p = mdir.join("oz_blk_bundle_hashes.json");

    let mut repaired: BTreeMap<&'static str, usize> = BTreeMap::new();
    for k in [
        "cab_map_retargeted", "entity_leaks_removed", "wengine_anims_folded",
        "prop_anims_folded", "aliases_merged", "chars_repaired_models",
        "entities_repaired_mesh_deps", "stubs_pruned", "dep_blks_fixed",
        "bundle_hashes_fixed", "anim_counts_fixed", "maps_merged",
        "compat_synced", "media_repaired",
    ] {
        repaired.insert(k, 0);
    }
    let mut pruned_keys: Vec<String> = Vec::new();

    let chars_doc = read_json_map(&chars_p);
    let mut chars_dict = load_map_of_objs(&chars_doc, "characters");

    let ents_doc_opt = read_json_map(&ents_p);
    let ents_ver = ents_doc_opt
        .as_ref()
        .and_then(|d| d.get("version"))
        .and_then(Value::as_i64)
        .unwrap_or(4);
    let mut ents_buckets: [BTreeMap<String, Map<String, Value>>; 4] = [
        load_map_of_objs(&ents_doc_opt, "monsters"),
        load_map_of_objs(&ents_doc_opt, "npcs"),
        load_map_of_objs(&ents_doc_opt, "weapons"),
        load_map_of_objs(&ents_doc_opt, "props"),
    ];
    let cat_names = ["monsters", "npcs", "weapons", "props"];

    let maps_doc = read_json_map(&maps_p);
    let mut maps_dict: BTreeMap<String, Value> = maps_doc
        .as_ref()
        .and_then(|d| d.get("maps"))
        .and_then(Value::as_object)
        .map(|m| m.iter().map(|(k, v)| (k.clone(), v.clone())).collect())
        .unwrap_or_default();

    let mut blk_bhs_map: HashMap<String, Vec<String>> = HashMap::new();
    if let Some(bd) = read_json_map(&bhs_p) {
        let src = bd.get("blks").and_then(Value::as_object).unwrap_or(&bd);
        for (k, v) in src {
            if let Value::Array(arr) = v {
                blk_bhs_map.insert(
                    k.clone(),
                    arr.iter().filter_map(|x| x.as_str().map(str::to_string)).collect(),
                );
            }
        }
    }

    let mut precomputed_prio: HashMap<String, (i64, f64)> = HashMap::new();
    if let (Some(groot), Some(froot)) = (&opts.game_root, &opts.files_root) {
        if groot.exists() && !opts.blk_dirs.is_empty() {
            if let Ok(ord) = collect_ordered_blks_with_prio(groot, froot, &opts.blk_dirs) {
                precomputed_prio = ord.prio_lookup;
            }
        }
    }

    let mut cab_to_blk: HashMap<String, String> = HashMap::new();
    let mut cab_to_deps: HashMap<String, Vec<String>> = HashMap::new();
    let mut cab_name_by_low: HashMap<String, String> = HashMap::new();
    if let Some(cab_bin) = &opts.cab_bin {
        if cab_bin.is_file() {
            if let Ok((cur_base, raw_cabs)) = read_cab_map_entries(cab_bin) {
                if opts.fix {
                    if let Some(target_base) = &opts.target_base_win {
                        if !target_base.is_empty() && cur_base.to_lowercase() != target_base.to_lowercase() {
                            if retarget_cab_map_base(cab_bin, target_base).unwrap_or(false) {
                                *repaired.get_mut("cab_map_retargeted").unwrap() += 1;
                            }
                        }
                    }
                }
                for (cl, (blk_rel, _off, deps)) in raw_cabs {
                    cab_to_blk.insert(cl.clone(), blk_bn(&blk_rel));
                    cab_to_deps.insert(cl.clone(), deps.into_iter().map(|d| d.to_lowercase()).collect());
                    let display_c = if cl.starts_with("cab-") {
                        format!("CAB-{}", &cl[4..])
                    } else {
                        cl.clone()
                    };
                    cab_name_by_low.insert(cl, display_c);
                }
            }
        }
    }

    let mut dirty_chars = false;
    let mut dirty_ents = false;
    let mut dirty_maps = false;

    // Pass 1: Remove leaked animations/colliders/state wrappers from entities
    if opts.fix && ents_doc_opt.is_some() {
        let w_keys: Vec<String> = ents_buckets[2].keys().cloned().collect();
        for k in w_keys {
            let Some(v) = ents_buckets[2].get(&k).cloned() else { continue };
            if transform_sfx_re().is_match(&k) {
                let parent_k = transform_sfx_re().replace(&k, "").to_string();
                if let Some(parent) = ents_buckets[2].get_mut(&parent_k) {
                    fold_anim_into(parent, &v, true);
                    *repaired.get_mut("wengine_anims_folded").unwrap() += 1;
                }
                ents_buckets[2].remove(&k);
                *repaired.get_mut("entity_leaks_removed").unwrap() += 1;
                pruned_keys.push(format!("weapons:{k}"));
                dirty_ents = true;
                continue;
            }
            if !is_zero_mesh_rec(&v) { continue; }
            let wm = wengine_ani_re().captures(&k).map(|c| c[1].to_string());
            if wm.is_some() || k.contains("_Ani_") {
                let parent_k = wm.unwrap_or_else(|| k.split_once("_Ani_").map(|x| x.0).unwrap_or("").to_string());
                if let Some(parent) = ents_buckets[2].get_mut(&parent_k) {
                    fold_anim_into(parent, &v, true);
                    *repaired.get_mut("wengine_anims_folded").unwrap() += 1;
                }
                ents_buckets[2].remove(&k);
                *repaired.get_mut("entity_leaks_removed").unwrap() += 1;
                pruned_keys.push(format!("weapons:{k}"));
                dirty_ents = true;
            }
        }
        let p_keys: Vec<String> = ents_buckets[3].keys().cloned().collect();
        for k in p_keys {
            let Some(v) = ents_buckets[3].get(&k).cloned() else { continue };
            if !is_zero_mesh_rec(&v) { continue; }
            let kl = k.to_lowercase();
            let is_leak = k.contains("_Ani_")
                || [
                    "collider", "collier", "_effect", "_fx",
                    "_maincity", "_npc", "_ui", "_timeline", "_transform", "_fighting",
                ]
                .iter()
                .any(|sfx| kl.ends_with(sfx));
            if is_leak {
                if let Some((parent_k, _)) = k.split_once("_Ani_") {
                    if let Some(parent) = ents_buckets[3].get_mut(parent_k) {
                        fold_anim_into(parent, &v, true);
                        *repaired.get_mut("prop_anims_folded").unwrap() += 1;
                    }
                }
                ents_buckets[3].remove(&k);
                *repaired.get_mut("entity_leaks_removed").unwrap() += 1;
                pruned_keys.push(format!("props:{k}"));
                dirty_ents = true;
            }
        }
        for ci in [0usize, 1usize] {
            let keys: Vec<String> = ents_buckets[ci].keys().cloned().collect();
            for k in keys {
                let Some(v) = ents_buckets[ci].get(&k).cloned() else { continue };
                if !is_zero_mesh_rec(&v) { continue; }
                if let Some((parent_k, _)) = k.split_once("_Ani_") {
                    if let Some(parent) = ents_buckets[ci].get_mut(parent_k) {
                        fold_anim_into(parent, &v, true);
                    }
                    ents_buckets[ci].remove(&k);
                    *repaired.get_mut("entity_leaks_removed").unwrap() += 1;
                    pruned_keys.push(format!("{}:{k}", cat_names[ci]));
                    dirty_ents = true;
                }
            }
        }
    }

    // Pass 2: Merge duplicate character alias keys safely
    if opts.fix && !chars_dict.is_empty() {
        let mut explicit_dups: Vec<(String, String)> = vec![
            ("Avatar_Female_Size02_Seed_Cockpit".into(), "Avatar_Female_Size02_SeedCockpit".into()),
            ("Avatar_Female_Size02_LindverneMainStory".into(), "Avatar_Female_Size02_Lindverne".into()),
        ];
        let mut by_cab_key: BTreeMap<(String, String), Vec<String>> = BTreeMap::new();
        for (ck, cv) in &chars_dict {
            let pcab = get_str(cv, "prefab_cab").to_lowercase();
            let pkey = get_str(cv, "prefab_key").to_string();
            if !pcab.is_empty() && !pkey.is_empty() {
                by_cab_key.entry((pcab, pkey)).or_default().push(ck.clone());
            }
        }
        for group in by_cab_key.values() {
            if group.len() >= 2 {
                let base_c = group.iter().min_by_key(|s| s.len()).unwrap();
                for dup_c in group {
                    if dup_c != base_c && dup_c.to_lowercase().starts_with(&base_c.to_lowercase()) {
                        explicit_dups.push((dup_c.clone(), base_c.clone()));
                    }
                }
            }
        }
        let is_fb = |rec: &Map<String, Value>| {
            let pn = get_str(rec, "prefab_name");
            pn.ends_with("_MainCity") || pn.ends_with("_NPC") || pn.ends_with("_UI")
        };
        for (dup_c, canon_c) in explicit_dups {
            if chars_dict.contains_key(&dup_c) && chars_dict.contains_key(&canon_c) {
                let dup_rec = chars_dict.get(&dup_c).cloned().unwrap();
                if let Some(canon_rec) = chars_dict.get_mut(&canon_c) {
                    if is_fb(canon_rec) && !is_fb(&dup_rec) && !is_zero_mesh_rec(&dup_rec) {
                        for fld in [
                            "prefab_blk", "prefab_cab", "prefab_key", "prefab_name",
                            "extra_cabs", "mesh_blks", "embedded_meshes", "dep_blks", "bundle_hashes",
                        ] {
                            if let Some(val) = dup_rec.get(fld) {
                                canon_rec.insert(fld.into(), val.clone());
                            }
                        }
                    }
                    fold_anim_into(canon_rec, &dup_rec, false);
                }
                chars_dict.remove(&dup_c);
                *repaired.get_mut("aliases_merged").unwrap() += 1;
                pruned_keys.push(format!("char_alias:{dup_c}->{canon_c}"));
                dirty_chars = true;
            }
        }
    }

    // Pass 3: Repair zero-mesh characters & entities using in-process og-core scan
    let zero_chars: Vec<String> = chars_dict
        .iter()
        .filter(|(_, v)| is_zero_mesh_rec(v))
        .map(|(k, _)| k.clone())
        .collect();
    let mut zero_ents: Vec<(usize, String)> = Vec::new();
    for ci in 0..4 {
        for (ek, ev) in &ents_buckets[ci] {
            if is_zero_mesh_rec(ev) {
                zero_ents.push((ci, ek.clone()));
            }
        }
    }

    if opts.fix && opts.allow_scan && (!zero_chars.is_empty() || !zero_ents.is_empty()) && !opts.blk_dirs.is_empty() {
        let mut scan_blk_map: BTreeMap<String, PathBuf> = BTreeMap::new();
        let add_cand = |smap: &mut BTreeMap<String, PathBuf>, blk_ref: &str| {
            let bn = blk_bn(blk_ref);
            if bn.is_empty() || bn == NAP_INDEX_BLK_NAME {
                return;
            }
            let bl = bn.to_lowercase();
            if smap.contains_key(&bl) {
                return;
            }
            if let Some(rp) = resolve_blk_in_dirs(&opts.blk_dirs, &bn) {
                smap.insert(bl, rp);
            }
        };

        let mut char_stems = HashSet::new();
        for ck in &zero_chars {
            let rec = &chars_dict[ck];
            add_cand(&mut scan_blk_map, get_str(rec, "prefab_blk"));
            for b in get_str_vec(rec, "dep_blks") { add_cand(&mut scan_blk_map, &b); }
            for b in get_str_vec(rec, "anim_blks") { add_cand(&mut scan_blk_map, &b); }
            if let Some(cap) = char_stem_re().captures(ck) {
                char_stems.insert(cap[1].to_string());
            }
        }
        for (ck, cv) in &chars_dict {
            if char_stems.iter().any(|st| ck.starts_with(st.as_str()))
                || ck == "Avatar_Female_Size02_Seed"
                || ck == "Avatar_Female_Size03_SigridTraversing"
            {
                add_cand(&mut scan_blk_map, get_str(cv, "prefab_blk"));
                for b in get_str_vec(cv, "mesh_blks") { add_cand(&mut scan_blk_map, &b); }
                for b in get_str_vec(cv, "dep_blks").into_iter().take(8) { add_cand(&mut scan_blk_map, &b); }
            }
        }
        for (ci, ek) in &zero_ents {
            let ev = &ents_buckets[*ci][ek];
            add_cand(&mut scan_blk_map, get_str(ev, "prefab_blk"));
            let pcab = get_str(ev, "prefab_cab").to_lowercase();
            if let Some(deps) = cab_to_deps.get(&pcab) {
                for dc in deps {
                    if let Some(dbn) = cab_to_blk.get(dc) {
                        add_cand(&mut scan_blk_map, dbn);
                    }
                }
            }
            if (*ci == 0 || *ci == 1) && scan_blk_map.len() < 350 {
                for b in get_str_vec(ev, "dep_blks").into_iter().take(6) { add_cand(&mut scan_blk_map, &b); }
            }
            if scan_blk_map.len() >= 380 { break; }
        }

        if !scan_blk_map.is_empty() {
            let blk_prio_val = |bref: &str| -> (i64, f64) {
                let norm = bref.replace('\\', "/");
                let rel_b = norm.split_once("Blocks/").map(|x| x.1).unwrap_or(norm.as_str());
                let bn = blk_bn(rel_b);
                precomputed_prio
                    .get(&norm)
                    .or_else(|| precomputed_prio.get(rel_b))
                    .or_else(|| precomputed_prio.get(&format!("Blocks/{rel_b}")))
                    .or_else(|| precomputed_prio.get(&bn))
                    .copied()
                    .unwrap_or((999_999, 0.0))
            };

            let mut cab_mc: HashMap<(String, String), i64> = HashMap::new();
            let mut ab_by_key: HashMap<String, ((i64, f64), String, String, String, String)> = HashMap::new();
            let mut mesh_by_name: BTreeMap<String, ((i64, f64), String, String, String)> = BTreeMap::new();
            let mut mesh_by_name_ci: HashMap<String, ((i64, f64), String, String, String)> = HashMap::new();
            let mut lods_by_cab: HashMap<(String, String), Vec<(String, String)>> = HashMap::new();
            let mut lods_by_folder: HashMap<String, Vec<(String, String)>> = HashMap::new();
            let mut lods_fseen: HashMap<String, HashSet<(String, String)>> = HashMap::new();
            type CandTuple = ((i64, f64), String, String, String, String);
            let mut char_cands: HashMap<String, HashMap<&'static str, Vec<CandTuple>>> = HashMap::new();

            let ingest_scan_rows = |rows_path: &Path,
                                    cab_mc: &mut HashMap<(String, String), i64>,
                                    cab_to_blk: &mut HashMap<String, String>,
                                    cab_name_by_low: &mut HashMap<String, String>,
                                    cab_to_deps: &mut HashMap<String, Vec<String>>,
                                    ab_by_key: &mut HashMap<String, ((i64, f64), String, String, String, String)>,
                                    mesh_by_name: &mut BTreeMap<String, ((i64, f64), String, String, String)>,
                                    mesh_by_name_ci: &mut HashMap<String, ((i64, f64), String, String, String)>,
                                    lods_by_cab: &mut HashMap<(String, String), Vec<(String, String)>>,
                                    lods_by_folder: &mut HashMap<String, Vec<(String, String)>>,
                                    lods_fseen: &mut HashMap<String, HashSet<(String, String)>>,
                                    char_cands: &mut HashMap<String, HashMap<&'static str, Vec<CandTuple>>>| {
                if let Ok(text) = fs::read_to_string(rows_path) {
                    for line in text.lines() {
                        let Ok(Value::Object(r)) = serde_json::from_str::<Value>(line) else { continue };
                        let rk = r.get("k").and_then(Value::as_str).unwrap_or("");
                        let rblk = r.get("blk").and_then(Value::as_str).unwrap_or("");
                        if rblk.is_empty() { continue; }
                        let rbp = blk_prio_val(rblk);
                        match rk {
                            "cab" => {
                                let rcab = r.get("cab").and_then(Value::as_str).unwrap_or("");
                                if !rcab.is_empty() {
                                    let cl = rcab.to_lowercase();
                                    let mc = r.get("meshes").and_then(Value::as_i64).unwrap_or(0);
                                    let k1 = (rblk.to_lowercase(), cl.clone());
                                    let e1 = cab_mc.entry(k1).or_insert(0);
                                    *e1 = (*e1).max(mc);
                                    let k2 = (blk_bn(rblk).to_lowercase(), cl.clone());
                                    let e2 = cab_mc.entry(k2).or_insert(0);
                                    *e2 = (*e2).max(mc);
                                    cab_to_blk.entry(cl.clone()).or_insert_with(|| blk_bn(rblk));
                                    cab_name_by_low.entry(cl.clone()).or_insert_with(|| rcab.to_string());
                                    if !cab_to_deps.contains_key(&cl) {
                                        let deps = r.get("deps").and_then(Value::as_array)
                                            .map(|a| a.iter().filter_map(|v| v.as_str().map(|s| s.to_lowercase())).collect())
                                            .unwrap_or_default();
                                        cab_to_deps.insert(cl, deps);
                                    }
                                }
                            }
                            "ab" => {
                                let key = r.get("key").and_then(Value::as_str).unwrap_or("");
                                let rcab = r.get("cab").and_then(Value::as_str).unwrap_or("");
                                let atype = r.get("type").and_then(Value::as_str).unwrap_or("");
                                let aname = r.get("name").and_then(Value::as_str).unwrap_or("");
                                if !key.is_empty() {
                                    let replace = ab_by_key.get(key).map(|prev| rbp < prev.0).unwrap_or(true);
                                    if replace {
                                        ab_by_key.insert(key.into(), (rbp, rblk.into(), rcab.into(), atype.into(), aname.into()));
                                    }
                                }
                                if (atype == "GameObject" || atype == "Animator") && !aname.is_empty() {
                                    if let Some((ckey, slot)) = resolve_char_model_key_pub(aname) {
                                        char_cands.entry(ckey).or_default().entry(slot).or_default().push((
                                            rbp, rblk.into(), rcab.into(), key.into(), aname.into(),
                                        ));
                                    }
                                }
                                if atype == "Mesh" && !aname.is_empty() {
                                    let r1 = mesh_by_name.get(aname).map(|p| rbp < p.0).unwrap_or(true);
                                    if r1 {
                                        mesh_by_name.insert(aname.into(), (rbp, rblk.into(), rcab.into(), key.into()));
                                    }
                                    let al = aname.to_lowercase();
                                    let r2 = mesh_by_name_ci.get(&al).map(|p| rbp < p.0).unwrap_or(true);
                                    if r2 {
                                        mesh_by_name_ci.insert(al, (rbp, rblk.into(), rcab.into(), key.into()));
                                    }
                                }
                            }
                            "lod" => {
                                let rcab = r.get("cab").and_then(Value::as_str).unwrap_or("");
                                let go_n = r.get("go").and_then(Value::as_str).unwrap_or("");
                                let mp = r.get("mesh_path").and_then(Value::as_str).unwrap_or("");
                                if !rcab.is_empty() && !mp.is_empty() {
                                    lods_by_cab.entry((rblk.to_lowercase(), rcab.to_lowercase())).or_default().push((go_n.into(), mp.into()));
                                    let mpl = mp.to_lowercase();
                                    if let Some((_, tail)) = mpl.split_once("/discretemeshassets/") {
                                        let folder = tail.split('/').next().unwrap_or("");
                                        if !folder.is_empty() {
                                            let pair = (go_n.to_string(), mp.to_string());
                                            if lods_fseen.entry(folder.into()).or_default().insert(pair.clone()) {
                                                lods_by_folder.entry(folder.into()).or_default().push(pair);
                                            }
                                        }
                                    }
                                }
                            }
                            _ => {}
                        }
                    }
                }
            };

            let tmp_scan = std::env::temp_dir().join(format!("og_val_{}", std::process::id()));
            let _ = fs::create_dir_all(&tmp_scan);
            let r1_list: Vec<PathBuf> = scan_blk_map.values().cloned().collect();
            let r1_jsonl = tmp_scan.join("r1.jsonl");
            let base_opt = opts.files_root.as_deref();
            if dump_oz_index_jsonl(&r1_list, base_opt, &r1_jsonl, GameProfile::ZenlessZoneZero).is_ok() {
                ingest_scan_rows(
                    &r1_jsonl, &mut cab_mc, &mut cab_to_blk, &mut cab_name_by_low, &mut cab_to_deps,
                    &mut ab_by_key, &mut mesh_by_name, &mut mesh_by_name_ci, &mut lods_by_cab,
                    &mut lods_by_folder, &mut lods_fseen, &mut char_cands,
                );
            }
            // Round 2: Resolve missing LOD .mesh path hashes via Res.dat
            let mut r2_blks = Vec::new();
            if let Some(idx_blk) = resolve_blk_in_dirs(&opts.blk_dirs, NAP_INDEX_BLK_NAME) {
                if let Some(raw_res) = extract_nap_res_dat_bytes(&idx_blk, None) {
                    if let Ok(res_dat) = NapResDat::parse(&raw_res) {
                        let mut missing_hashes = Vec::new();
                        let mut seen_mh = HashSet::new();
                        for ck in &zero_chars {
                            let rec = &chars_dict[ck];
                            let mut c_lods: Vec<(String, String)> = Vec::new();
                            if let Some(slots) = char_cands.get(ck) {
                                for slot in ["base", "model", "fallback"] {
                                    if let Some(list) = slots.get(slot) {
                                        for (_, rblk, rcab, _, _) in list {
                                            if let Some(ll) = lods_by_cab.get(&(rblk.to_lowercase(), rcab.to_lowercase())) {
                                                c_lods.extend(ll.iter().cloned());
                                            }
                                        }
                                    }
                                }
                            }
                            for fkey in [get_str(rec, "prefab_name").to_lowercase(), format!("{}_model", ck.to_lowercase())] {
                                if let Some(ll) = lods_by_folder.get(&fkey) {
                                    c_lods.extend(ll.iter().cloned());
                                }
                            }
                            for (gn, mp) in c_lods {
                                let gl = gn.to_lowercase();
                                let ml = mp.to_lowercase();
                                if gl.contains("hairshadow") || ml.contains("hairshadow") || gl.ends_with("_lod3") || ml.contains("_lod3.mesh") {
                                    continue;
                                }
                                let mh = xxh64(ml.as_bytes(), 0);
                                let mhs = mh.to_string();
                                if !ab_by_key.contains_key(&mhs) && seen_mh.insert(mh) {
                                    missing_hashes.push(mh);
                                }
                            }
                        }
                        if !missing_hashes.is_empty() {
                            for bn in res_dat.resolve_blks(&missing_hashes, &[], false) {
                                let bl = bn.to_lowercase();
                                if !scan_blk_map.contains_key(&bl) {
                                    if let Some(rp) = resolve_blk_in_dirs(&opts.blk_dirs, &bn) {
                                        scan_blk_map.insert(bl, rp.clone());
                                        r2_blks.push(rp);
                                    }
                                }
                            }
                        }
                    }
                }
            }
            if !r2_blks.is_empty() {
                let r2_jsonl = tmp_scan.join("r2.jsonl");
                if dump_oz_index_jsonl(&r2_blks, opts.files_root.as_deref(), &r2_jsonl, GameProfile::ZenlessZoneZero).is_ok() {
                    ingest_scan_rows(
                        &r2_jsonl, &mut cab_mc, &mut cab_to_blk, &mut cab_name_by_low, &mut cab_to_deps,
                        &mut ab_by_key, &mut mesh_by_name, &mut mesh_by_name_ci, &mut lods_by_cab,
                        &mut lods_by_folder, &mut lods_fseen, &mut char_cands,
                    );
                }
            }
            let _ = fs::remove_dir_all(&tmp_scan);

            let resolve_repair = |key_name: &str, rec: &mut Map<String, Value>, cand_slots: Option<&HashMap<&'static str, Vec<CandTuple>>>| -> bool {
                let mut changed_r = false;
                let cur_blk = norm_blk_ref(get_str(rec, "prefab_blk"));
                let mut cur_cab = get_str(rec, "prefab_cab").to_string();
                let mut cur_key = get_str(rec, "prefab_key").to_string();
                let mut cur_pname = get_str(rec, "prefab_name").to_string();

                let mut chosen_lods: Vec<(String, String)> = Vec::new();
                if let Some(slots) = cand_slots {
                    let mut all_rc: Vec<(&'static str, &CandTuple)> = Vec::new();
                    for slot in ["base", "model", "fallback"] {
                        if let Some(list) = slots.get(slot) {
                            for c in list { all_rc.push((slot, c)); }
                        }
                    }
                    let live_rc: Vec<(&'static str, &CandTuple)> = all_rc
                        .iter()
                        .copied()
                        .filter(|(_, (_, rblk, rcab, _, _))| {
                            cab_to_blk.is_empty()
                                || rcab.is_empty()
                                || cab_to_blk.get(&rcab.to_lowercase()).map(String::as_str).unwrap_or(&blk_bn(rblk)).eq_ignore_ascii_case(&blk_bn(rblk))
                        })
                        .collect();
                    let pool = if live_rc.is_empty() { all_rc } else { live_rc };
                    let mut best: Option<(crate::games::zzz::oz_index::ModelScore, &CandTuple, Vec<(String, String)>, i64)> = None;
                    for (slot, cand) in pool {
                        let (rbp, rblk, rcab, _, rpname) = cand;
                        let clods = lods_by_cab.get(&(rblk.to_lowercase(), rcab.to_lowercase())).cloned().unwrap_or_default();
                        let c_emb = cab_mc.get(&(rblk.to_lowercase(), rcab.to_lowercase())).copied()
                            .or_else(|| cab_mc.get(&(blk_bn(rblk).to_lowercase(), rcab.to_lowercase())).copied())
                            .unwrap_or(0);
                        let sc = score_model_candidate_pub(slot, *rbp, &clods, c_emb, rpname);
                        if best.as_ref().map(|b| crate::games::zzz::oz_index::cmp_model_score_pub(&sc, &b.0).is_gt()).unwrap_or(true) {
                            best = Some((sc, cand, clods, c_emb));
                        }
                    }
                    if let Some((_, (_, rblk, rcab, rkey, rpname), clods, emb_m)) = best {
                        if !clods.is_empty() || emb_m > 0 {
                            chosen_lods = clods;
                            let nb = norm_blk_ref(rblk);
                            if nb != cur_blk || *rcab != cur_cab || *rkey != cur_key || *rpname != cur_pname {
                                rec.insert("prefab_blk".into(), json!(nb));
                                rec.insert("prefab_cab".into(), json!(rcab));
                                rec.insert("prefab_key".into(), json!(rkey));
                                rec.insert("prefab_name".into(), json!(rpname));
                                cur_cab = rcab.clone(); cur_key = rkey.clone(); cur_pname = rpname.clone();
                                changed_r = true;
                            }
                            if emb_m > get_i64(rec, "embedded_meshes") {
                                rec.insert("embedded_meshes".into(), json!(emb_m));
                                changed_r = true;
                            }
                        }
                    }
                }
                if chosen_lods.is_empty() {
                    for fkey in [cur_pname.to_lowercase(), format!("{}_model", key_name.to_lowercase())] {
                        if let Some(ll) = lods_by_folder.get(&fkey) {
                            chosen_lods = ll.clone();
                            break;
                        }
                    }
                }

                let mut extra_cabs = get_str_vec(rec, "extra_cabs");
                let mut extra_set: HashSet<String> = extra_cabs.iter().map(|c| c.to_lowercase()).collect();
                let mut mesh_blks: Vec<String> = get_str_vec(rec, "mesh_blks").into_iter().map(|b| norm_blk_ref(&b)).filter(|b| !b.is_empty()).collect();
                let mut mesh_set: HashSet<String> = mesh_blks.iter().map(|b| b.to_lowercase()).collect();

                for (gn, mp) in &chosen_lods {
                    let gl = gn.to_lowercase();
                    let ml = mp.to_lowercase();
                    if gl.contains("hairshadow") || ml.contains("hairshadow") || gl.ends_with("_lod3") || ml.contains("_lod3.mesh") {
                        continue;
                    }
                    let mh = xxh64(ml.as_bytes(), 0).to_string();
                    let hit = ab_by_key.get(&mh).map(|x| (x.1.clone(), x.2.clone())).or_else(|| {
                        let stem = Path::new(mp).file_stem().and_then(|s| s.to_str()).unwrap_or("");
                        mesh_by_name.get(stem).or_else(|| mesh_by_name_ci.get(&stem.to_lowercase())).map(|x| (x.1.clone(), x.2.clone()))
                    });
                    if let Some((m_blk, m_cab)) = hit {
                        let m_blk_n = norm_blk_ref(&m_blk);
                        if !m_cab.is_empty() && m_cab.to_lowercase() != cur_cab.to_lowercase() && extra_set.insert(m_cab.to_lowercase()) {
                            extra_cabs.push(m_cab);
                            changed_r = true;
                        }
                        if !m_blk_n.is_empty() && mesh_set.insert(m_blk_n.to_lowercase()) {
                            mesh_blks.push(m_blk_n);
                            changed_r = true;
                        }
                    }
                }

                if extra_cabs.is_empty() && get_i64(rec, "embedded_meshes") == 0 {
                    let p_core = p_core_re().replace(&cur_pname, "").to_string();
                    let mut pfs = Vec::new();
                    for p in [
                        format!("SeparateMesh_{key_name}_Model_"),
                        format!("SeparateMesh_{key_name}_"),
                        format!("SeparateMesh_{p_core}_Model_"),
                        format!("SeparateMesh_{p_core}_"),
                    ] {
                        if !pfs.contains(&p) { pfs.push(p); }
                    }
                    let mut short_pfs = Vec::new();
                    for bt in [key_name, p_core.as_str()] {
                        if bt.starts_with("Weapon_") || bt.starts_with("Device_") || bt.starts_with("Item_") { continue; }
                        let s1 = avatar_strip_re().replace(bt, "").to_string();
                        let s2 = bt.rsplit('_').next().unwrap_or(bt).to_string();
                        for sc in [s1, s2] {
                            if sc.len() >= 3 {
                                for sfx in ["_Body", "_Face", "_Hair", "_Neck", "_Bag"] {
                                    short_pfs.push(format!("{sc}{sfx}"));
                                }
                            }
                        }
                    }
                    for (mname, (_, m_blk, m_cab, _)) in &mesh_by_name {
                        let is_match = pfs.iter().any(|pf| mname.starts_with(pf.as_str()))
                            || short_pfs.iter().any(|pf| mname.starts_with(pf.as_str()));
                        if !is_match { continue; }
                        let low = mname.to_lowercase();
                        if low.ends_with("_lod1") || low.ends_with("_lod2") || low.ends_with("_lod3") || low.contains("hairshadow") {
                            continue;
                        }
                        let m_blk_n = norm_blk_ref(m_blk);
                        if !m_cab.is_empty() && m_cab.to_lowercase() != cur_cab.to_lowercase() && extra_set.insert(m_cab.to_lowercase()) {
                            extra_cabs.push(m_cab.clone());
                            changed_r = true;
                        }
                        if !m_blk_n.is_empty() && mesh_set.insert(m_blk_n.to_lowercase()) {
                            mesh_blks.push(m_blk_n);
                            changed_r = true;
                        }
                    }
                }

                if extra_cabs.is_empty() && get_i64(rec, "embedded_meshes") == 0 && !cur_cab.is_empty() {
                    if let Some(deps) = cab_to_deps.get(&cur_cab.to_lowercase()) {
                        for dcl in deps {
                            let Some(mbn) = cab_to_blk.get(dcl) else { continue };
                            let mc = cab_mc.get(&(mbn.to_lowercase(), dcl.clone())).copied()
                                .or_else(|| cab_mc.get(&(format!("blocks/{}", mbn.to_lowercase()), dcl.clone())).copied())
                                .unwrap_or(0);
                            if mc > 0 {
                                let orig_c = cab_name_by_low.get(dcl).cloned().unwrap_or_else(|| dcl.clone());
                                let m_blk_n = format!("Blocks/{mbn}");
                                if *dcl != cur_cab.to_lowercase() && extra_set.insert(orig_c.to_lowercase()) {
                                    extra_cabs.push(orig_c);
                                    changed_r = true;
                                }
                                if mesh_set.insert(m_blk_n.to_lowercase()) {
                                    mesh_blks.push(m_blk_n);
                                    changed_r = true;
                                }
                            }
                        }
                    }
                }
                if changed_r {
                    rec.insert("extra_cabs".into(), json!(extra_cabs));
                    rec.insert("mesh_blks".into(), json!(mesh_blks));
                }
                let _ = cur_key;
                changed_r
            };

            for ck in &zero_chars {
                if let Some(rec) = chars_dict.get_mut(ck) {
                    if resolve_repair(ck, rec, char_cands.get(ck)) {
                        if !is_zero_mesh_rec(rec) {
                            *repaired.get_mut("chars_repaired_models").unwrap() += 1;
                        }
                        dirty_chars = true;
                    }
                }
            }
            for (ci, ek) in &zero_ents {
                if let Some(ev) = ents_buckets[*ci].get_mut(ek) {
                    if resolve_repair(ek, ev, None) {
                        if !is_zero_mesh_rec(ev) {
                            *repaired.get_mut("entities_repaired_mesh_deps").unwrap() += 1;
                        }
                        dirty_ents = true;
                    }
                }
            }
        }
    }

    // Pass 4: Prune empty stubs & duplicate monster wrappers
    if opts.fix && !chars_dict.is_empty() {
        let keys: Vec<String> = chars_dict.keys().cloned().collect();
        for ck in keys {
            let prune = chars_dict
                .get(&ck)
                .map(|r| is_zero_mesh_rec(r) && !arr_nonempty(r, "anim_keys") && !arr_nonempty(r, "anim_blks"))
                .unwrap_or(false);
            if prune {
                chars_dict.remove(&ck);
                *repaired.get_mut("stubs_pruned").unwrap() += 1;
                pruned_keys.push(format!("char_stub:{ck}"));
                dirty_chars = true;
            }
        }
    }
    if opts.fix && ents_doc_opt.is_some() {
        let has_butcher = ents_buckets[0].get("Monster_DeadEndButcher").map(is_zero_mesh_rec).unwrap_or(false)
            && (ents_buckets[0].contains_key("Monster_NotoriousDeadEndButcher")
                || ents_buckets[0].contains_key("Monster_EtherealDeadEndButcher"));
        if has_butcher {
            let src = ents_buckets[0].remove("Monster_DeadEndButcher").unwrap();
            let tgt_key = if ents_buckets[0].contains_key("Monster_NotoriousDeadEndButcher") {
                "Monster_NotoriousDeadEndButcher"
            } else {
                "Monster_EtherealDeadEndButcher"
            };
            if let Some(tgt) = ents_buckets[0].get_mut(tgt_key) {
                fold_anim_into(tgt, &src, true);
            }
            *repaired.get_mut("stubs_pruned").unwrap() += 1;
            pruned_keys.push("monsters:Monster_DeadEndButcher".into());
            dirty_ents = true;
        }
    }

    // Pass 5: Normalize paths, dep_blks, bundle_hashes, anim_counts, maps merge & compat sync
    let reconcile_record = |rec: &mut Map<String, Value>, rep: &mut BTreeMap<&'static str, usize>| -> bool {
        let mut changed = false;
        let mut pb = norm_blk_ref(get_str(rec, "prefab_blk"));
        let pcab_low = get_str(rec, "prefab_cab").to_lowercase();
        if !cab_to_blk.is_empty() && !pcab_low.is_empty() {
            if let Some(live_bn) = cab_to_blk.get(&pcab_low) {
                if !live_bn.is_empty() && !blk_bn(&pb).eq_ignore_ascii_case(live_bn) {
                    pb = norm_blk_ref(&format!("Blocks/{live_bn}"));
                }
            }
        }
        if pb != get_str(rec, "prefab_blk") {
            rec.insert("prefab_blk".into(), json!(pb));
            changed = true;
        }
        for lk in ["mesh_blks", "anim_blks"] {
            let orig_l = get_str_vec(rec, lk);
            let mut new_l = Vec::new();
            let mut seen_l = HashSet::new();
            for item in &orig_l {
                let ni = norm_blk_ref(item);
                if !ni.is_empty() && seen_l.insert(ni.to_lowercase()) {
                    new_l.push(ni);
                }
            }
            if new_l != orig_l {
                rec.insert(lk.into(), json!(new_l));
                changed = true;
            }
        }
        let orig_deps = get_str_vec(rec, "dep_blks");
        let mut dep_set: BTreeSet<String> = orig_deps.iter().filter(|d| !d.is_empty()).map(|d| blk_bn(d)).collect();
        let before_n = dep_set.len();
        if !pb.is_empty() { dep_set.insert(blk_bn(&pb)); }
        for mb in get_str_vec(rec, "mesh_blks") { dep_set.insert(blk_bn(&mb)); }
        if !cab_to_blk.is_empty() {
            let mut seeds = vec![get_str(rec, "prefab_cab").to_string()];
            seeds.extend(get_str_vec(rec, "extra_cabs"));
            for b in compute_transitive_dep_blks(&seeds, &cab_to_blk, &cab_to_deps) {
                dep_set.insert(b);
            }
        }
        let sorted_deps: Vec<String> = dep_set.into_iter().collect();
        if sorted_deps != orig_deps || sorted_deps.len() != before_n {
            rec.insert("dep_blks".into(), json!(sorted_deps));
            changed = true;
            *rep.get_mut("dep_blks_fixed").unwrap() += 1;
        }
        if !blk_bhs_map.is_empty() && !arr_nonempty(rec, "bundle_hashes") {
            let mut bhs = Vec::new();
            let mut seen_b = HashSet::new();
            let mut cand_blks = vec![pb.clone()];
            cand_blks.extend(get_str_vec(rec, "mesh_blks"));
            cand_blks.extend(sorted_deps);
            for cb in cand_blks {
                let bn = blk_bn(&cb).to_lowercase();
                if let Some(list) = blk_bhs_map.get(&bn) {
                    for bh in list.iter().take(4) {
                        if seen_b.insert(bh.clone()) {
                            bhs.push(bh.clone());
                        }
                    }
                    if !bhs.is_empty() { break; }
                }
            }
            if !bhs.is_empty() {
                rec.insert("bundle_hashes".into(), json!(bhs));
                changed = true;
                *rep.get_mut("bundle_hashes_fixed").unwrap() += 1;
            }
        }
        let akeys = get_str_vec(rec, "anim_keys");
        if rec.contains_key("anim_count") || !akeys.is_empty() {
            let cur_ac = get_i64(rec, "anim_count");
            let target_ac = if !akeys.is_empty() { cur_ac.max(akeys.len() as i64) } else { cur_ac };
            if rec.get("anim_count").and_then(Value::as_i64) != Some(target_ac) {
                rec.insert("anim_count".into(), json!(target_ac));
                changed = true;
                *rep.get_mut("anim_counts_fixed").unwrap() += 1;
            }
        }
        changed
    };

    if opts.fix {
        for cv in chars_dict.values_mut() {
            if reconcile_record(cv, &mut repaired) { dirty_chars = true; }
        }
        for ci in 0..4 {
            for ev in ents_buckets[ci].values_mut() {
                if reconcile_record(ev, &mut repaired) { dirty_ents = true; }
            }
        }
        if !maps_dict.is_empty() {
            let before_m = maps_dict.len();
            merge_streaming_layer_scenes_pub(&mut maps_dict);
            if maps_dict.len() != before_m {
                *repaired.get_mut("maps_merged").unwrap() += before_m - maps_dict.len();
                dirty_maps = true;
            }
            for mv in maps_dict.values_mut() {
                let Some(m_entry) = mv.as_object_mut() else { continue };
                let orig_d = get_str_vec(m_entry, "dep_blks");
                let mut dep_s: BTreeSet<String> = orig_d.iter().filter(|d| !d.is_empty()).map(|d| blk_bn(d)).collect();
                if let Some(b) = m_entry.get("base_scene").and_then(Value::as_object).and_then(|o| o.get("blk")).and_then(Value::as_str) {
                    if !b.is_empty() { dep_s.insert(blk_bn(b)); }
                }
                if let Some(arr) = m_entry.get("extra_scenes").and_then(Value::as_array) {
                    for es in arr {
                        if let Some(b) = es.as_object().and_then(|o| o.get("blk")).and_then(Value::as_str) {
                            if !b.is_empty() { dep_s.insert(blk_bn(b)); }
                        }
                    }
                }
                if let Some(st) = m_entry.get("streaming").and_then(Value::as_object) {
                    if let Some(mb) = st.get("manifest_blk").and_then(Value::as_str) {
                        if !mb.is_empty() { dep_s.insert(blk_bn(mb)); }
                    }
                    if let Some(arr) = st.get("blks").and_then(Value::as_array) {
                        for sb in arr {
                            if let Some(s) = sb.as_str() {
                                if !s.is_empty() { dep_s.insert(blk_bn(s)); }
                            }
                        }
                    }
                }
                let nsdeps: Vec<String> = dep_s.into_iter().collect();
                if nsdeps != orig_d {
                    m_entry.insert("dep_blks".into(), json!(nsdeps));
                    *repaired.get_mut("dep_blks_fixed").unwrap() += 1;
                    dirty_maps = true;
                }
            }
        }

        if dirty_chars && chars_p.is_file() {
            let obj: Map<String, Value> = chars_dict.iter().map(|(k, v)| (k.clone(), Value::Object(v.clone()))).collect();
            write_json_atomic_pub(&chars_p, &json!({"version": 4, "characters": obj}))?;
        }
        if dirty_ents && ents_p.is_file() {
            let mut out_e = Map::new();
            out_e.insert("version".into(), json!(ents_ver));
            for ci in 0..4 {
                let b: Map<String, Value> = ents_buckets[ci].iter().map(|(k, v)| (k.clone(), Value::Object(v.clone()))).collect();
                out_e.insert(cat_names[ci].into(), Value::Object(b));
            }
            write_json_atomic_pub(&ents_p, &Value::Object(out_e))?;
        }
        if dirty_maps && maps_p.is_file() {
            let m_obj: Map<String, Value> = maps_dict.iter().map(|(k, v)| (k.clone(), v.clone())).collect();
            write_json_atomic_pub(&maps_p, &json!({"version": 5, "maps": m_obj}))?;
        }
        if !chars_dict.is_empty() && (dirty_chars || !compat_chars_p.is_file()) {
            let mut compat_c = Map::new();
            for (cn, info) in &chars_dict {
                let mut blks_c = Vec::new();
                let mut add_b = |b: &str| {
                    if !b.is_empty() && !blks_c.iter().any(|x: &String| x == b) {
                        blks_c.push(b.to_string());
                    }
                };
                add_b(get_str(info, "prefab_blk"));
                for b in get_str_vec(info, "mesh_blks") { add_b(&b); }
                for b in get_str_vec(info, "anim_blks") { add_b(&b); }
                compat_c.insert(cn.clone(), json!({"blocks": blks_c}));
            }
            write_json_atomic_pub(&compat_chars_p, &json!({"characters": compat_c}))?;
            *repaired.get_mut("compat_synced").unwrap() += 1;
        }
        if !maps_dict.is_empty() && (dirty_maps || !compat_stages_p.is_file()) {
            let mut compat_m = Map::new();
            for (mn, info_v) in &maps_dict {
                let Some(info) = info_v.as_object() else { continue };
                let mut blks_m = Vec::new();
                let mut add_b = |b: &str| {
                    if !b.is_empty() && !blks_m.iter().any(|x: &String| x == b) {
                        blks_m.push(b.to_string());
                    }
                };
                if let Some(st) = info.get("streaming").and_then(Value::as_object) {
                    if let Some(arr) = st.get("blks").and_then(Value::as_array) {
                        for v in arr { if let Some(s) = v.as_str() { add_b(s); } }
                    }
                }
                if let Some(b) = info.get("base_scene").and_then(Value::as_object).and_then(|o| o.get("blk")).and_then(Value::as_str) {
                    add_b(b);
                }
                if let Some(arr) = info.get("extra_scenes").and_then(Value::as_array) {
                    for es in arr {
                        if let Some(b) = es.as_object().and_then(|o| o.get("blk")).and_then(Value::as_str) {
                            add_b(b);
                        }
                    }
                }
                compat_m.insert(mn.clone(), json!({"blocks": blks_m}));
            }
            write_json_atomic_pub(&compat_stages_p, &json!({"stages": compat_m}))?;
            *repaired.get_mut("compat_synced").unwrap() += 1;
        }

        // Repair oz_media_index.json subtitles pattern/blocks & textmap_en metadata
        let media_p = mdir.join("oz_media_index.json");
        if media_p.is_file() {
            if let Some(mut media_doc) = read_json_map(&media_p) {
                let mut dirty_media = false;
                let tm_doc = read_json_map(&mdir.join("oz_textmap_names.json")).unwrap_or_default();
                let tm_blk = get_str(&tm_doc, "textmap_en_blk").trim().to_string();
                let tm_total = get_i64(&tm_doc, "total_text_entries");
                let tm_cs = get_i64(&tm_doc, "cutscene_subtitle_count");
                let sub_sec = opts
                    .sections_index_file
                    .as_deref()
                    .and_then(read_json_map)
                    .and_then(|m| m.get("CameraAnim/SubtitleJSON").and_then(Value::as_object).cloned());
                if let Some(Value::Object(dpacks)) = media_doc.get_mut("data_packs") {
                    if let Some(Value::Object(sub_dp)) = dpacks.get_mut("subtitles") {
                        let want_pat = r"(?i)(?:subtitle|^C\d{2,3}_CS\d{2,3})";
                        if get_str(sub_dp, "name_pattern") != want_pat {
                            sub_dp.insert("name_pattern".into(), json!(want_pat));
                            dirty_media = true;
                        }
                        let orig_blks = get_str_vec(sub_dp, "blks");
                        let orig_samples = get_str_vec(sub_dp, "samples");
                        let mut blks_s = orig_blks.clone();
                        let mut samples_s = orig_samples.clone();
                        let mut timing_cnt = 0i64;
                        if let Some(ss) = &sub_sec {
                            let sblocks = get_str_vec(ss, "blocks");
                            if !sblocks.is_empty() {
                                for sb in sblocks {
                                    let sb_rel = if sb.contains('/') { sb } else { format!("Blocks/{}", blk_bn(&sb)) };
                                    if !blks_s.contains(&sb_rel) {
                                        blks_s.push(sb_rel);
                                        dirty_media = true;
                                    }
                                }
                                let ssmps = get_str_vec(ss, "samples");
                                for smp in ssmps.iter().take(8) {
                                    let bs = blk_bn(smp);
                                    if !samples_s.contains(&bs) && samples_s.len() < 8 {
                                        samples_s.push(bs);
                                        dirty_media = true;
                                    }
                                }
                                timing_cnt = if !ssmps.is_empty() { ssmps.len() as i64 } else { samples_s.len() as i64 };
                            }
                        }
                        if !tm_blk.is_empty() && !blks_s.contains(&tm_blk) {
                            blks_s.push(tm_blk.clone());
                            dirty_media = true;
                        }
                        let cur_cnt = get_i64(sub_dp, "count");
                        let want_cnt = if tm_cs > 0 { tm_cs + timing_cnt } else { cur_cnt.max(timing_cnt) };
                        if blks_s != orig_blks {
                            sub_dp.insert("blks".into(), json!(blks_s));
                            dirty_media = true;
                        }
                        if samples_s != orig_samples {
                            sub_dp.insert("samples".into(), json!(samples_s));
                            dirty_media = true;
                        }
                        if want_cnt > cur_cnt {
                            sub_dp.insert("count".into(), json!(want_cnt));
                            dirty_media = true;
                        }
                        if dirty_media {
                            *repaired.get_mut("media_repaired").unwrap() += 1;
                        }
                    }
                    if !tm_blk.is_empty() && tm_total > 0 {
                        let tm_existing = dpacks.get("textmap_en").and_then(Value::as_object).cloned();
                        let need_tm = tm_existing.as_ref().map(|d| {
                            get_i64(d, "count") < tm_total || !get_str_vec(d, "blks").contains(&tm_blk)
                        }).unwrap_or(true);
                        if need_tm {
                            let mut new_blks = tm_existing.as_ref().map(|d| get_str_vec(d, "blks")).unwrap_or_default();
                            if !new_blks.contains(&tm_blk) { new_blks.push(tm_blk.clone()); }
                            let cur_tm_cnt = tm_existing.as_ref().map(|d| get_i64(d, "count")).unwrap_or(0);
                            let samples = tm_existing.as_ref().map(|d| get_str_vec(d, "samples")).filter(|s| !s.is_empty()).unwrap_or_else(|| {
                                vec![
                                    "CS_00_00_010..CS_* (Cutscene subtitles)".into(),
                                    "Item_Weapon_*_Name (W-Engines)".into(),
                                    "Avatar_*_FullName (Agents)".into(),
                                ]
                            });
                            dpacks.insert("textmap_en".into(), json!({
                                "label": "English Game Text & Dialogue (TextMap)",
                                "count": cur_tm_cnt.max(tm_total),
                                "blks": new_blks,
                                "types": ["TextAsset"],
                                "name_pattern": "",
                                "samples": samples,
                            }));
                            dirty_media = true;
                            *repaired.get_mut("media_repaired").unwrap() += 1;
                        }
                    }
                }
                if dirty_media {
                    write_json_atomic_pub(&media_p, &Value::Object(media_doc))?;
                }
            }
        }
    }

    let rem_zero_chars: Vec<String> = chars_dict
        .iter()
        .filter(|(_, v)| is_zero_mesh_rec(v))
        .map(|(k, _)| k.clone())
        .collect();
    let mut rem_zero_ents = Map::new();
    if ents_doc_opt.is_some() {
        for ci in 0..4 {
            let cnt = ents_buckets[ci].values().filter(|v| is_zero_mesh_rec(v)).count();
            rem_zero_ents.insert(cat_names[ci].into(), json!(cnt));
        }
    }
    Ok(json!({
        "map_dir": mdir.to_string_lossy(),
        "checked": {
            "characters": chars_dict.len(),
            "monsters": ents_buckets[0].len(),
            "npcs": ents_buckets[1].len(),
            "weapons": ents_buckets[2].len(),
            "props": ents_buckets[3].len(),
            "maps": maps_dict.len(),
        },
        "repaired": repaired,
        "pruned_keys": pruned_keys,
        "remaining_issues": {
            "zero_mesh_characters": rem_zero_chars,
            "zero_mesh_entities": rem_zero_ents,
        },
    }))
}

fn collect_blk_strings(v: &Value, out: &mut BTreeSet<String>) {
    match v {
        Value::String(s) => {
            if s.to_lowercase().ends_with(".blk") {
                out.insert(blk_bn(s));
            }
        }
        Value::Array(arr) => for x in arr { collect_blk_strings(x, out); },
        Value::Object(m) => for x in m.values() { collect_blk_strings(x, out); },
        _ => {}
    }
}

/// Full native parity port of `openzenless/indexer.py::bundle_prebuilt_index_snapshot`.
pub fn bundle_prebuilt_index_snapshot(opts: &BundlePrebuiltOptions) -> Result<PathBuf> {
    validate_and_repair_indexes(&ValidateOptions {
        map_dir: opts.map_dir.clone(),
        game_root: opts.game_root.clone(),
        files_root: opts.files_root.clone(),
        blk_dirs: opts.blk_dirs.clone(),
        cab_bin: opts.cab_bin.clone(),
        target_base_win: opts.target_base_win.clone(),
        sections_index_file: opts.sections_index_file.clone(),
        fix: true,
        allow_scan: false,
    })?;

    let mut cab_to_blk = HashMap::new();
    let mut cab_to_deps = HashMap::new();
    let mut cab_to_off = HashMap::new();
    if let Some(cb) = &opts.cab_bin {
        if cb.is_file() {
            if let Ok((_, raw_cabs)) = read_cab_map_entries(cb) {
                for (cl, (blk_rel, off, deps)) in raw_cabs {
                    let bn = blk_bn(&blk_rel);
                    cab_to_blk.insert(cl.clone(), bn.clone());
                    cab_to_off.insert(cl.clone(), (bn, off));
                    cab_to_deps.insert(cl, deps.into_iter().map(|d| d.to_lowercase()).collect());
                }
            }
        }
    }

    let mut cab_to_bh: HashMap<String, String> = HashMap::new();
    let mut blk_to_bhnames: HashMap<String, Vec<u64>> = HashMap::new();
    if !opts.blk_dirs.is_empty() {
        if let Some(idx_blk) = resolve_blk_in_dirs(&opts.blk_dirs, NAP_INDEX_BLK_NAME) {
            if let Some(raw_res) = extract_nap_res_dat_bytes(&idx_blk, opts.res_dat_cache.as_deref()) {
                if let Ok(res_dat) = NapResDat::parse(&raw_res) {
                    let mut blk_off_to_bh: HashMap<(String, i64), u64> = HashMap::with_capacity(res_dat.bundles.len());
                    for b in &res_dat.bundles {
                        if let Some(bn) = res_dat.blocks.get(b.block_idx as usize) {
                            let bname = blk_bn(bn);
                            blk_off_to_bh.insert((bname.clone(), b.offset as i64), b.bundle_hash);
                            blk_to_bhnames.entry(bname).or_default().push(b.bundle_hash_name);
                        }
                    }
                    for (cl, (bn, off)) in &cab_to_off {
                        if let Some(&bh) = blk_off_to_bh.get(&(bn.clone(), *off)) {
                            cab_to_bh.insert(cl.clone(), bh.to_string());
                        }
                    }
                }
            }
        }
    }

    let bhs_for_cabs = |cabs: &[String]| -> Vec<String> {
        let mut out = Vec::new();
        let mut seen = HashSet::new();
        for c in cabs {
            if !c.is_empty() {
                if let Some(bh) = cab_to_bh.get(&c.to_lowercase()) {
                    if seen.insert(bh.clone()) { out.push(bh.clone()); }
                }
            }
        }
        out
    };

    let mdir = &opts.map_dir;
    let chars_p = mdir.join("oz_characters_index.json");
    if let Some(mut cdoc) = read_json_map(&chars_p) {
        if let Some(Value::Object(cdict)) = cdoc.get_mut("characters") {
            for rv in cdict.values_mut() {
                if let Some(rec) = rv.as_object_mut() {
                    let mut seeds = vec![get_str(rec, "prefab_cab").to_string()];
                    seeds.extend(get_str_vec(rec, "extra_cabs"));
                    if !cab_to_blk.is_empty() {
                        rec.insert("dep_blks".into(), json!(compute_transitive_dep_blks(&seeds, &cab_to_blk, &cab_to_deps)));
                    }
                    let bhs = bhs_for_cabs(&seeds);
                    if !bhs.is_empty() { rec.insert("bundle_hashes".into(), json!(bhs)); }
                }
            }
        }
        write_json_atomic_pub(&chars_p, &Value::Object(cdoc))?;
    }

    let ents_p = mdir.join("oz_entities_index.json");
    if let Some(mut edoc) = read_json_map(&ents_p) {
        for cat_k in ["monsters", "npcs", "weapons", "props"] {
            if let Some(Value::Object(bucket)) = edoc.get_mut(cat_k) {
                for rv in bucket.values_mut() {
                    if let Some(rec) = rv.as_object_mut() {
                        let mut seeds = vec![get_str(rec, "prefab_cab").to_string()];
                        seeds.extend(get_str_vec(rec, "extra_cabs"));
                        if !cab_to_blk.is_empty() {
                            rec.insert("dep_blks".into(), json!(compute_transitive_dep_blks(&seeds, &cab_to_blk, &cab_to_deps)));
                        }
                        let bhs = bhs_for_cabs(&seeds);
                        if !bhs.is_empty() { rec.insert("bundle_hashes".into(), json!(bhs)); }
                    }
                }
            }
        }
        write_json_atomic_pub(&ents_p, &Value::Object(edoc))?;
    }

    let maps_p = mdir.join("oz_maps_index.json");
    if let Some(mut mdoc) = read_json_map(&maps_p) {
        if let Some(Value::Object(mdict)) = mdoc.get_mut("maps") {
            for mv in mdict.values_mut() {
                if let Some(m_entry) = mv.as_object_mut() {
                    let mut all_cabs = Vec::new();
                    if let Some(c) = m_entry.get("base_scene").and_then(Value::as_object).and_then(|o| o.get("cab")).and_then(Value::as_str) {
                        if !c.is_empty() { all_cabs.push(c.to_string()); }
                    }
                    if let Some(arr) = m_entry.get("extra_scenes").and_then(Value::as_array) {
                        for es in arr {
                            if let Some(c) = es.as_object().and_then(|o| o.get("cab")).and_then(Value::as_str) {
                                if !c.is_empty() { all_cabs.push(c.to_string()); }
                            }
                        }
                    }
                    if let Some(st) = m_entry.get("streaming").and_then(Value::as_object) {
                        if let Some(c) = st.get("manifest_cab").and_then(Value::as_str) {
                            if !c.is_empty() { all_cabs.push(c.to_string()); }
                        }
                        for c in get_str_vec(st, "cabs") {
                            if !c.is_empty() { all_cabs.push(c); }
                        }
                    }
                    if !cab_to_blk.is_empty() {
                        m_entry.insert("dep_blks".into(), json!(compute_transitive_dep_blks(&all_cabs, &cab_to_blk, &cab_to_deps)));
                    }
                    let bhs = bhs_for_cabs(&all_cabs);
                    if !bhs.is_empty() { m_entry.insert("bundle_hashes".into(), json!(bhs)); }
                }
            }
        }
        write_json_atomic_pub(&maps_p, &Value::Object(mdoc))?;
    }

    if !blk_to_bhnames.is_empty() {
        let mut ref_blks = BTreeSet::new();
        for fname in [
            "fonts_index_auto.json", "shaders_index_auto.json", "stage_prefix_blocks_auto.json",
            "stage_mat_mesh_blocks_auto.json", "tex_key_blocks_auto.json", "tex_noun_blocks_auto.json",
            "stage_index_auto.json",
        ] {
            let fp = mdir.join(fname);
            if let Ok(raw) = fs::read_to_string(&fp) {
                if let Ok(val) = serde_json::from_str::<Value>(&raw) {
                    collect_blk_strings(&val, &mut ref_blks);
                }
            }
        }
        if let Some(mdata) = read_json_map(&mdir.join("oz_media_index.json")) {
            for sec in ["spine", "ui_sprites", "data_packs"] {
                if let Some(Value::Object(sm)) = mdata.get(sec) {
                    for iv in sm.values() {
                        if let Some(im) = iv.as_object() {
                            for b in get_str_vec(im, "blks") { ref_blks.insert(blk_bn(&b)); }
                        }
                    }
                }
            }
        }
        if let Some(sp) = opts.sections_index_file.as_deref() {
            if let Some(sdata) = read_json_map(sp) {
                for iv in sdata.values() {
                    if let Some(im) = iv.as_object() {
                        for b in get_str_vec(im, "blocks") { ref_blks.insert(blk_bn(&b)); }
                    }
                }
            }
        }
        let mut out_bhs = Map::new();
        for bn in ref_blks {
            if let Some(bh_list) = blk_to_bhnames.get(&bn) {
                let sampled: Vec<String> = if bh_list.len() > 24 {
                    let step = (bh_list.len() / 24).max(1);
                    bh_list.iter().step_by(step).take(24).map(|h| h.to_string()).collect()
                } else {
                    bh_list.iter().map(|h| h.to_string()).collect()
                };
                out_bhs.insert(bn.to_lowercase(), json!(sampled));
            }
        }
        write_json_atomic_pub(&mdir.join("oz_blk_bundle_hashes.json"), &json!({"version": 1, "blks": out_bhs}))?;
    }

    let skip = ["zzz_assets_map.json", "oz_index_blk_state.json", "manifest.json"];
    let mut files: Vec<(String, PathBuf)> = fs::read_dir(mdir)?
        .filter_map(|e| e.ok().map(|x| x.path()))
        .filter(|p| {
            p.is_file()
                && p.extension().and_then(|e| e.to_str()).map(|e| e.eq_ignore_ascii_case("json")).unwrap_or(false)
                && !skip.contains(&p.file_name().and_then(|n| n.to_str()).unwrap_or(""))
        })
        .map(|p| (p.file_name().unwrap().to_string_lossy().to_string(), p))
        .collect();
    files.sort_by(|a, b| a.0.cmp(&b.0));
    write_zip_deflate(&files, &opts.out_zip, 9)?;
    Ok(opts.out_zip.clone())
}
