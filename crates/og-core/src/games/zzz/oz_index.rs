//! Native ZZZ OZ v5 indexer, incremental JSONL merger, and streaming media index builder (Phase 12).
//!
//! Mirrors `openzenless/indexer.py` (`_merge_incremental_records`, `_build_oz_indexes_from_jsonl`,
//! `rebuild_media_index_from_asset_map`) with parallel chunked Rayon parsing and deterministic
//! line-order folding for exact parity across all 8 JSON outputs and `Maps/ZZZ.bin`.

use std::borrow::Cow;
use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fs::{self, File};
use std::io::{BufRead, BufReader, BufWriter, Write};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use rayon::prelude::*;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

use crate::games::zzz::cab_map::{write_cab_map_bin, CabMapEntry};
use crate::hash::xxh64;
use crate::{atomic_replace_file, Result};

type BlkPrio = (i64, f64);

#[inline]
fn cmp_prio(a: BlkPrio, b: BlkPrio) -> Ordering {
    a.0.cmp(&b.0).then_with(|| a.1.total_cmp(&b.1))
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct MergeJsonlStats {
    pub kept_old: usize,
    pub appended_new: usize,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct TextMapMeta {
    #[serde(default)]
    pub textmap_en_blk: String,
    #[serde(default)]
    pub total_text_entries: usize,
    #[serde(default)]
    pub cutscene_subtitle_count: usize,
}

#[derive(Debug, Clone, Default)]
pub struct OzIndexBuildOptions {
    pub jsonl_paths: Vec<PathBuf>,
    pub out_dir: PathBuf,
    pub prio_map: HashMap<String, BlkPrio>,
    pub order_map: HashMap<String, i64>,
    pub game_root: Option<PathBuf>,
    pub cab_out: Option<PathBuf>,
    pub cab_base_win: Option<String>,
    pub sub_sec_blocks: Vec<String>,
    pub sub_sec_samples: Vec<String>,
    pub textmap_meta: Option<TextMapMeta>,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct OzIndexBuildSummary {
    pub characters: usize,
    pub monsters: usize,
    pub npcs: usize,
    pub weapons: usize,
    pub props: usize,
    pub spine: usize,
    pub maps: usize,
    pub fonts: usize,
    pub shaders: usize,
    pub cabs: usize,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct MediaRebuildSummary {
    pub spine: usize,
    pub ui_sprite_packs: BTreeMap<String, usize>,
    pub data_packs: BTreeMap<String, usize>,
    pub shaders: usize,
}

fn write_json_atomic(path: &Path, value: &Value) -> Result<()> {
    if let Some(par) = path.parent() {
        if !par.as_os_str().is_empty() {
            fs::create_dir_all(par)?;
        }
    }
    let tmp = path.with_file_name(format!(
        "{}.tmp",
        path.file_name().and_then(|s| s.to_str()).unwrap_or("out.json")
    ));
    let bytes = serde_json::to_vec_pretty(value)?;
    {
        let f = File::create(&tmp)?;
        let mut w = BufWriter::with_capacity(1 << 20, f);
        w.write_all(&bytes)?;
        w.flush()?;
    }
    atomic_replace_file(&tmp, path)
}

#[inline]
fn extract_blk_fast(line: &str) -> Option<String> {
    if let Some(pos) = line.find("\"blk\":") {
        let rest = line[pos + 6..].trim_start();
        if let Some(after_q) = rest.strip_prefix('"') {
            if let Some(end_q) = after_q.find('"') {
                let raw = &after_q[..end_q];
                if !raw.contains('\\') {
                    return Some(raw.to_string());
                }
            }
        }
    }
    let v: Value = serde_json::from_str(line).ok()?;
    Some(v.get("blk")?.as_str()?.to_string())
}

/// Merge unchanged rows from `old_records` with newly scanned `shard_jsonls` atomically.
pub fn merge_incremental_oz_jsonl(
    old_records: &Path,
    shard_jsonls: &[PathBuf],
    unchanged_rels: &HashSet<String>,
    out_records: &Path,
) -> Result<MergeJsonlStats> {
    if let Some(par) = out_records.parent() {
        if !par.as_os_str().is_empty() {
            fs::create_dir_all(par)?;
        }
    }
    let unchanged_low: HashSet<String> = unchanged_rels
        .iter()
        .map(|s| s.replace('\\', "/").to_lowercase())
        .collect();
    let tmp_out = out_records.with_extension("jsonl.tmp");
    let mut stats = MergeJsonlStats::default();
    {
        let f_out = File::create(&tmp_out)?;
        let mut w = BufWriter::with_capacity(4 << 20, f_out);
        if old_records.is_file() && !unchanged_low.is_empty() {
            let f_in = File::open(old_records)?;
            let mut r = BufReader::with_capacity(4 << 20, f_in);
            let mut line = String::new();
            while r.read_line(&mut line)? > 0 {
                let s = line.trim();
                if !s.is_empty() {
                    if let Some(blk_val) = extract_blk_fast(s) {
                        let norm = blk_val.replace('\\', "/").to_lowercase();
                        if unchanged_low.contains(&norm) {
                            w.write_all(s.as_bytes())?;
                            w.write_all(b"\n")?;
                            stats.kept_old += 1;
                        }
                    }
                }
                line.clear();
            }
        }
        for sj in shard_jsonls {
            if !sj.is_file() {
                continue;
            }
            let f_in = File::open(sj)?;
            let mut r = BufReader::with_capacity(4 << 20, f_in);
            let mut line = String::new();
            while r.read_line(&mut line)? > 0 {
                let s = line.trim();
                if !s.is_empty() {
                    w.write_all(s.as_bytes())?;
                    w.write_all(b"\n")?;
                    stats.appended_new += 1;
                }
                line.clear();
            }
        }
        w.flush()?;
    }
    atomic_replace_file(&tmp_out, out_records)?;
    Ok(stats)
}

// ---------------------------------------------------------------------------
// Compiled regexes mirroring openzenless/indexer.py
// ---------------------------------------------------------------------------

struct OzRegexes {
    char_base: Regex,
    char_us_model: Regex,
    char_comp_bare: Regex,
    bangboo_base: Regex,
    ani_char: Regex,
    ent_ani: Regex,
    wengine_ani: Regex,
    char_maincity_fb: Regex,
    char_fb_base: Regex,
    char_fb_us: Regex,
    char_anim_target: Regex,
    alpha_head: Regex,
    wk_split: Regex,
    entity_paren_num: Regex,
    monster_bare: Regex,
    npc_bare: Regex,
    weapon_tf: Regex,
    weapon_bare: Regex,
    prop_bare: Regex,
    monster_tag: Regex,
    npc_tag: Regex,
    norm_char_pair: Regex,
    pname_core_tail: Regex,
    avatar_prefix: Regex,
    camel_stem: Regex,
    spine_ext: Regex,
    subtitle_clip: Regex,
    game_cfg: Regex,
    ui_buckets: Vec<Regex>,
}

const UI_SPRITE_BUCKETS: &[(&str, &str, &str)] = &[
    ("portraits", "Dialogue Portraits & Character Art", r"^(?:Gal[Gg]ame_|Role|Avatar|IconRole|IDPhoto)"),
    ("npc_bangboo_icons", "NPC & Bangboo Icons", r"^(?:IconNPC|BangbooMicro|IconBangboo|RidubooPart_)"),
    ("mindscape", "Mindscape Cinema Art", r"^Mindscape"),
    ("wengines", "W-Engine Icons", r"^Weapon_"),
    ("monsters", "Monster & Boss Icons", r"^(?:Monster_|IconMonster_)"),
    ("loading", "Loading Screens", r"^Loading_"),
    ("comics_story", "Story Comics & Chapters", r"^(?:C0\d_|O0\d_|Chapter\d|Comic)"),
    ("cards_wallpapers", "Namecards, Wallpapers & Inter-Knot", r"^(?:Callingcard|LiveWallpaper|IconInterKnot|ItemProfile)"),
    ("emojis_stickers", "Emojis, Stickers & Proxy Cosmetics", r"^(?:IconEmoji|icon_(?:Belle|Wise)_)"),
    ("disks_relics", "Drive Discs, Relics & Cards", r"^(?:Relic|Disc|Equip|Card)"),
    ("buffs_items", "Buff & Item Icons", r"^(?:IconBuff_|[Ii]tem_)"),
    ("activities_events", "Events, Fishing & Minigames", r"^(?:Activity|Fish|Event|Arcade)"),
    ("stages_ui", "Stage, Collection & UI Icons", r"^(?:Stage_|Collection_|Journey_|SideBar_|Tutorial_|Zenkov_)"),
    (
        "ui_chrome",
        "Common UI Frames, Backgrounds & Controls",
        r"^(?:Background|Bg|Img|Text|Icon_|UISprite|Btn|Frame|Line|Mask|Shadow|Gradient|Blur|Arrow|Title|Tip|Tab|Panel|Window|Pop|Dialog|Common|De\d|De_)",
    ),
    (
        "other_sprites",
        "Misc UI Sprites",
        r"^(?!(?:Gal[Gg]ame_|Role|Avatar|IconRole|IDPhoto|IconNPC|BangbooMicro|IconBangboo|RidubooPart_|Mindscape|Weapon_|Monster_|IconMonster_|Loading_|C0\d_|O0\d_|Chapter\d|Comic|Callingcard|LiveWallpaper|IconInterKnot|ItemProfile|IconEmoji|icon_(?:Belle|Wise)_|Relic|Disc|Equip|Card|IconBuff_|[Ii]tem_|Activity|Fish|Event|Arcade|Stage_|Collection_|Journey_|SideBar_|Tutorial_|Zenkov_|Background|Bg|Img|Text|Icon_|UISprite|Btn|Frame|Line|Mask|Shadow|Gradient|Blur|Arrow|Title|Tip|Tab|Panel|Window|Pop|Dialog|Common|De\d|De_))",
    ),
];

fn oz_rx() -> &'static OzRegexes {
    static RX: OnceLock<OzRegexes> = OnceLock::new();
    RX.get_or_init(|| OzRegexes {
        char_base: Regex::new(r"^(?:Avatar_(?:Male|Female)_Size\d+_[A-Za-z0-9]+|Avatar_Bangboo_[A-Za-z0-9]+)$").unwrap(),
        char_us_model: Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_[A-Za-z0-9]+)_([A-Za-z0-9]+)(?:_([A-Za-z0-9]+))?_Model$").unwrap(),
        char_comp_bare: Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_[A-Za-z0-9]+)_([A-Za-z0-9]+)(?:_([A-Za-z0-9]+))?$").unwrap(),
        bangboo_base: Regex::new(r"^((?:Avatar_)?Bangboo_[A-Z][A-Za-z0-9]*)$").unwrap(),
        ani_char: Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_[A-Za-z0-9]+(?:_[A-Za-z0-9]+){0,2}|(?:Avatar_)?Bangboo_[A-Za-z0-9]+)_Ani_").unwrap(),
        ent_ani: Regex::new(r"^((?:Monster|NPC|Weapon|Device|Item|Destruction)_[A-Za-z0-9_]+?)_Ani_").unwrap(),
        wengine_ani: Regex::new(r"^(Weapon_[A-Z]_(?:Common_\d+|\d+))_(?:Ani_)?(?:Idle|Transform|Show)(?:_[A-Za-z0-9_]+)?$").unwrap(),
        char_maincity_fb: Regex::new(r"^Avatar_MainCity_Size(\d+)_(Belle|Wise)([A-Za-z0-9]+)_MainCity$").unwrap(),
        char_fb_base: Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_[A-Za-z0-9]+|Avatar_Bangboo_[A-Za-z0-9]+)_(?:Fighting|MainCity|UI|NPC)$").unwrap(),
        char_fb_us: Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_[A-Za-z0-9]+)_([A-Za-z0-9]+)(?:_([A-Za-z0-9]+))?_(?:Fighting|MainCity|UI|NPC)$").unwrap(),
        char_anim_target: Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_)([A-Za-z0-9]+)(?:_([A-Za-z0-9_]+))?$").unwrap(),
        alpha_head: Regex::new(r"^[A-Za-z][a-z]*").unwrap(),
        wk_split: Regex::new(r"^(Wood|Kuriaki)([A-Z][A-Za-z0-9]*)$").unwrap(),
        entity_paren_num: Regex::new(r"\(\d+\)$").unwrap(),
        monster_bare: Regex::new(r"^Monster_(?:Boss_)?[A-Za-z0-9]+$").unwrap(),
        npc_bare: Regex::new(r"^NPC_[A-Za-z0-9]+$").unwrap(),
        weapon_tf: Regex::new(r"(?i)_Transform_(?:Idle|Loop|Start)$").unwrap(),
        weapon_bare: Regex::new(r"^Weapon_[A-Z]_[A-Za-z0-9_]+$").unwrap(),
        prop_bare: Regex::new(r"^(?:Item|Device|Destruction|ScaryNight|BangbooPark_Prop|Common_Prop|SkyScraper_Prop|Drop_Item|MainCity_Prop|InLevelItem_Prop)_[A-Za-z0-9]+(?:_[A-Za-z0-9]+){0,2}$").unwrap(),
        monster_tag: Regex::new(r"^Monster_(?:Boss_|Elite_|Normal_)").unwrap(),
        npc_tag: Regex::new(r"^NPC_(?:(?:Male|Female|Boy|Girl|Child)_)?(?:Size\d+_)?").unwrap(),
        norm_char_pair: Regex::new(r"^(avatar_(?:male|female)_size\d+_[a-z0-9]+)_([a-z0-9]+)$").unwrap(),
        pname_core_tail: Regex::new(r"_(?:Model|Fighting|MainCity|UI|NPC)$").unwrap(),
        avatar_prefix: Regex::new(r"^Avatar_(?:Male|Female)_Size\d+_").unwrap(),
        camel_stem: Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_)([A-Z][a-z]+)[A-Z].*$").unwrap(),
        spine_ext: Regex::new(r"(?i)\.(skel|atlas)(?:\.(?:txt|bytes))?$").unwrap(),
        subtitle_clip: Regex::new(r"^C\d{2,3}_CS\d{2,3}(?:_[A-Za-z0-9]+)?$").unwrap(),
        game_cfg: Regex::new(r"^(?:Group|Floor|Stage|ViewObject|Card|Abyss|AbyssS2|ActivityBattleAbility)_").unwrap(),
        ui_buckets: UI_SPRITE_BUCKETS[..UI_SPRITE_BUCKETS.len() - 1]
            .iter()
            .map(|(_, _, pat)| Regex::new(pat).unwrap())
            .collect(),
    })
}

const IGNORE_MODEL_SUFFIXES: &[&str] = &[
    "ui", "npc", "maincity", "lod1", "lod2", "lod3", "transform",
    "unitcompmanager", "chatplus", "chatplustest", "mindmaze", "musicactivity",
    "quest", "ld", "show", "story", "activity", "camera", "default", "fx",
    "fighting", "fishing", "surfing", "sensorypose", "timeline", "sneak",
    "aircombat", "tranfer", "airobot", "acc", "drone", "horse", "armored", "funnel",
];

const COMPANION_WEAPON_TOKENS: &[&str] = &[
    "weapon", "anastacia", "drusilla", "wood", "kuriaki", "kuriakiweapon",
    "cat", "pot", "ghost", "case", "motor", "maozi", "yuansymedium",
    "disc", "cockpit", "floater", "sr", "summonedruthlessfiend",
    "windeye", "windregion", "hand", "leg",
];

const ENTITY_NOISE_SUFFIXES: &[&str] = &[
    "_lod1", "_lod2", "_lod3", "_hairshadow", "_col", "_collider", "_collier",
    "_proxy", "_shadow", "_fx", "_effect", "_maincity", "_npc", "_ui",
    "_timeline", "_transform", "_fighting",
];

const PROP_MODEL_PREFIXES: &[&str] = &[
    "Item_", "Device_", "Destruction_", "Pinball_", "PinballBall_",
    "Gacha_Prop_", "ScaryNight_", "Remielle_FaceMask", "Laboratory_",
    "Cs_Item_", "Interface_Prop_", "NPCShare_Prop_", "Follower_", "Summon_",
];

#[inline]
fn is_ignored_suffix(s: &str) -> bool {
    let low = s.to_ascii_lowercase();
    IGNORE_MODEL_SUFFIXES.contains(&low.as_str())
}

#[inline]
fn is_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

#[inline]
fn is_companion_token(seg: &str) -> bool {
    let low = seg.to_ascii_lowercase();
    if COMPANION_WEAPON_TOKENS.contains(&low.as_str()) {
        return true;
    }
    if let Some(m) = oz_rx().alpha_head.find(seg) {
        let h = m.as_str().to_ascii_lowercase();
        return h == "wood" || h == "kuriaki";
    }
    false
}

fn resolve_char_model_key(aname: &str) -> Option<(String, &'static str)> {
    if aname.is_empty() || aname.contains('(') {
        return None;
    }
    if aname == "Avatar_Female_Size02_OldSeedSr_NPC" {
        return Some(("Avatar_Male_Size03_SeedSr".to_string(), "fallback"));
    }
    if aname == "Avatar_Female_Size02_LindverneMainStory" {
        return Some(("Avatar_Female_Size02_Lindverne".to_string(), "base"));
    }
    let rx = oz_rx();
    if rx.char_base.is_match(aname) {
        return Some((aname.to_string(), "base"));
    }
    if rx.bangboo_base.is_match(aname) {
        let tok = aname.split_once('_').map(|x| x.1).unwrap_or("");
        return (!is_ignored_suffix(tok)).then(|| (aname.to_string(), "base"));
    }
    if let Some(stem_m) = aname.strip_suffix("_Model") {
        if rx.char_base.is_match(stem_m) {
            return Some((stem_m.to_string(), "model"));
        }
        if rx.bangboo_base.is_match(stem_m) {
            let tok = stem_m.split_once('_').map(|x| x.1).unwrap_or("");
            return (!is_ignored_suffix(tok)).then(|| (stem_m.to_string(), "model"));
        }
        if let Some(cap) = rx.char_us_model.captures(aname) {
            let mut segs: Vec<&str> = Vec::with_capacity(2);
            if let Some(g2) = cap.get(2) { segs.push(g2.as_str()); }
            if let Some(g3) = cap.get(3) { segs.push(g3.as_str()); }
            if segs.iter().any(|s| is_digits(s) || is_ignored_suffix(s)) {
                return None;
            }
            if segs.iter().any(|s| is_companion_token(s)) {
                return Some((format!("{}_{}", &cap[1], segs.join("_")), "model"));
            }
            if segs.len() == 1 {
                return Some((format!("{}{}", &cap[1], segs[0]), "model"));
            }
        }
        return None;
    }
    if let Some(cap) = rx.char_comp_bare.captures(aname) {
        let mut segs: Vec<&str> = Vec::with_capacity(2);
        if let Some(g2) = cap.get(2) { segs.push(g2.as_str()); }
        if let Some(g3) = cap.get(3) { segs.push(g3.as_str()); }
        if !segs.iter().any(|s| is_digits(s) || is_ignored_suffix(s))
            && segs.iter().any(|s| is_companion_token(s))
        {
            let mut norm_segs: Vec<String> = Vec::with_capacity(3);
            for s in segs {
                if let Some(wcap) = rx.wk_split.captures(s) {
                    norm_segs.push(wcap[1].to_string());
                    norm_segs.push(wcap[2].to_string());
                } else {
                    norm_segs.push(s.to_string());
                }
            }
            return Some((format!("{}_{}", &cap[1], norm_segs.join("_")), "base"));
        }
    }
    if let Some(cap) = rx.char_maincity_fb.captures(aname) {
        let gender = if &cap[2] == "Belle" { "Female" } else { "Male" };
        return Some((format!("Avatar_{gender}_Size{}_{}{}", &cap[1], &cap[2], &cap[3]), "fallback"));
    }
    if let Some(cap) = rx.char_fb_base.captures(aname) {
        return Some((cap[1].to_string(), "fallback"));
    }
    if let Some(cap) = rx.char_fb_us.captures(aname) {
        let mut segs: Vec<&str> = Vec::with_capacity(2);
        if let Some(g2) = cap.get(2) { segs.push(g2.as_str()); }
        if let Some(g3) = cap.get(3) { segs.push(g3.as_str()); }
        if !segs.iter().any(|s| is_digits(s) || is_ignored_suffix(s)) {
            if segs.iter().any(|s| is_companion_token(s)) {
                return Some((format!("{}_{}", &cap[1], segs.join("_")), "fallback"));
            }
            if segs.len() == 1 {
                return Some((format!("{}{}", &cap[1], segs[0]), "fallback"));
            }
        }
    }
    None
}

fn resolve_char_anim_target(cbase: &str) -> Option<(String, bool)> {
    let rx = oz_rx();
    if rx.bangboo_base.is_match(cbase) {
        let tok = cbase.split_once('_').map(|x| x.1).unwrap_or("");
        return (!is_ignored_suffix(tok)).then(|| (cbase.to_string(), false));
    }
    let cap = rx.char_anim_target.captures(cbase)?;
    let prefix = &cap[1];
    let head = if &cap[2] == "Seed2" { "Seed" } else { &cap[2] };
    let tail = cap.get(3).map(|m| m.as_str()).unwrap_or("");
    let mut parts: Vec<&str> = tail.split('_').filter(|s| !s.is_empty()).collect();
    let mut is_default = false;
    if let Some(last) = parts.last() {
        let ll = last.to_ascii_lowercase();
        if ll == "default" {
            is_default = true;
            parts.pop();
        } else if matches!(ll.as_str(), "face" | "electirc" | "electric") {
            parts.pop();
        }
    }
    if parts.iter().any(|p| is_digits(p) || is_ignored_suffix(p)) {
        return None;
    }
    if parts.is_empty() {
        return Some((format!("{prefix}{head}"), is_default));
    }
    if parts.iter().any(|p| is_companion_token(p)) || parts.len() > 1 {
        return Some((format!("{prefix}{head}_{}", parts.join("_")), is_default));
    }
    Some((format!("{prefix}{head}{}", parts[0]), is_default))
}

fn classify_entity_gameobject(aname: &str) -> Option<(&'static str, &'static str, String, &'static str)> {
    if aname.is_empty() || aname.contains('(') || aname.contains("_Ani_") {
        return None;
    }
    let is_model = aname.ends_with("_Model");
    let stem = if is_model { &aname[..aname.len() - 6] } else { aname };
    let stem_low = stem.to_lowercase();
    let rx = oz_rx();
    if ENTITY_NOISE_SUFFIXES.iter().any(|sfx| stem_low.ends_with(sfx))
        || stem_low.ends_with("collider")
        || stem_low.ends_with("collier")
        || rx.entity_paren_num.is_match(stem)
    {
        return None;
    }
    let slot = if is_model { "model" } else { "base" };
    if stem.starts_with("Monster_") {
        if is_model || rx.monster_bare.is_match(stem) {
            let sub = if stem.starts_with("Monster_Boss_") { "boss" } else { "enemy" };
            return Some(("monsters", sub, stem.to_string(), slot));
        }
        return None;
    }
    if stem.starts_with("NPC_") {
        if is_model || rx.npc_bare.is_match(stem) {
            let sub = if stem.as_bytes().get(4).is_some_and(u8::is_ascii_digit) { "numeric" } else { "named" };
            return Some(("npcs", sub, stem.to_string(), slot));
        }
        return None;
    }
    if stem.starts_with("Weapon_") {
        if rx.weapon_tf.is_match(stem) {
            return None;
        }
        if is_model || rx.weapon_bare.is_match(stem) {
            return Some(("weapons", "wengine", stem.to_string(), slot));
        }
        return None;
    }
    if is_model && (stem.starts_with("Belle_") || stem.starts_with("Wise_")) {
        return Some(("weapons", "accessory", stem.to_string(), "model"));
    }
    if is_model && PROP_MODEL_PREFIXES.iter().any(|p| stem.starts_with(p)) {
        let sub = if stem.starts_with("Item_") {
            "item"
        } else if stem.starts_with("Device_") {
            "device"
        } else if stem.starts_with("Destruction_") {
            "destruction"
        } else {
            "prop"
        };
        return Some(("props", sub, stem.to_string(), "model"));
    }
    if !is_model && rx.prop_bare.is_match(stem) {
        let sub = if stem.starts_with("Item_") {
            "item"
        } else if stem.starts_with("Device_") {
            "device"
        } else if stem.starts_with("Destruction_") {
            "destruction"
        } else {
            "prop"
        };
        return Some(("props", sub, stem.to_string(), "base"));
    }
    None
}

fn resolve_entity_anim_targets(cbase: &str) -> Vec<(&'static str, String)> {
    let rx = oz_rx();
    if let Some(cap) = rx.wengine_ani.captures(cbase) {
        return vec![("weapons", cap[1].to_string())];
    }
    if cbase.starts_with("Monster_") {
        let mut out = vec![("monsters", cbase.to_string())];
        let no_tag = rx.monster_tag.replace(cbase, "Monster_");
        if no_tag != cbase {
            out.push(("monsters", no_tag.into_owned()));
        }
        return out;
    }
    if cbase.starts_with("NPC_") {
        let mut out = vec![("npcs", cbase.to_string())];
        let norm = rx.npc_tag.replace(cbase, "NPC_");
        if norm != cbase {
            out.push(("npcs", norm.into_owned()));
        }
        return out;
    }
    if cbase.starts_with("Weapon_") {
        return vec![("weapons", cbase.to_string())];
    }
    if cbase.starts_with("Device_") || cbase.starts_with("Item_") || cbase.starts_with("Destruction_") {
        return vec![("props", cbase.to_string())];
    }
    Vec::new()
}

fn norm_char_key(name: &str) -> String {
    let mut low = name.trim().to_lowercase();
    if let Some(rest) = low.strip_prefix("avatar_bangboo_") {
        low = format!("bangboo_{rest}");
    }
    if low.starts_with("bangboo_") {
        if low.len() > "bangboo_".len() + 3 && low.ends_with("001") {
            low.truncate(low.len() - 3);
        }
        return low;
    }
    if let Some(cap) = oz_rx().norm_char_pair.captures(&low) {
        return format!("{}{}", &cap[1], &cap[2]);
    }
    low
}

// ---------------------------------------------------------------------------
// Media Collector
// ---------------------------------------------------------------------------

struct SpineAccum {
    name: String,
    skel_names: Vec<String>,
    atlas_names: Vec<String>,
    seen_skel: HashSet<String>,
    seen_atlas: HashSet<String>,
    blks: HashSet<String>,
    keys: Vec<String>,
    seen_keys: HashSet<String>,
}

struct SpriteBucketAccum {
    key: &'static str,
    label: &'static str,
    count: usize,
    blks: HashSet<String>,
    name_pattern: &'static str,
    samples: Vec<String>,
}

struct DataPackAccum {
    key: &'static str,
    label: &'static str,
    count: usize,
    blks: HashSet<String>,
    types: &'static [&'static str],
    name_pattern: &'static str,
    samples: Vec<String>,
}

struct MediaCollector {
    spine: BTreeMap<String, SpineAccum>,
    tex_blks_by_stem: HashMap<String, HashSet<String>>,
    sprites: Vec<SpriteBucketAccum>,
    data_packs: Vec<DataPackAccum>,
    font_blks: HashSet<String>,
    shader_blks: HashSet<String>,
    voice_data_blks: HashSet<String>,
}

impl MediaCollector {
    fn new() -> Self {
        let sprites = UI_SPRITE_BUCKETS
            .iter()
            .map(|&(k, lbl, pat)| SpriteBucketAccum {
                key: k,
                label: lbl,
                count: 0,
                blks: HashSet::new(),
                name_pattern: pat,
                samples: Vec::new(),
            })
            .collect();
        let data_packs = vec![
            DataPackAccum {
                key: "subtitles",
                label: "Cutscene & Dialogue Subtitles",
                count: 0,
                blks: HashSet::new(),
                types: &["TextAsset"],
                name_pattern: r"(?i)(?:subtitle|^C\d{2,3}_CS\d{2,3})",
                samples: Vec::new(),
            },
            DataPackAccum {
                key: "textmap_en",
                label: "English Game Text & Dialogue (TextMap)",
                count: 0,
                blks: HashSet::new(),
                types: &["TextAsset"],
                name_pattern: "",
                samples: Vec::new(),
            },
            DataPackAccum {
                key: "cloth_configs",
                label: "Cloth Physics Configs (.cloth)",
                count: 0,
                blks: HashSet::new(),
                types: &["TextAsset"],
                name_pattern: r"\.cloth$",
                samples: Vec::new(),
            },
            DataPackAccum {
                key: "human_configs",
                label: "Human / Rig Configs (.human)",
                count: 0,
                blks: HashSet::new(),
                types: &["TextAsset"],
                name_pattern: r"\.human$",
                samples: Vec::new(),
            },
            DataPackAccum {
                key: "story_graphs",
                label: "Dialogue & Story Graphs",
                count: 0,
                blks: HashSet::new(),
                types: &["TextAsset"],
                name_pattern: r"^(?:GroupGraph|DateGraph|DateBubbleGraph)_",
                samples: Vec::new(),
            },
            DataPackAccum {
                key: "game_configs",
                label: "Level, Ability & Combat Configs",
                count: 0,
                blks: HashSet::new(),
                types: &["TextAsset"],
                name_pattern: r"^(?:Group|Floor|Stage|ViewObject|Card|Abyss|AbyssS2|ActivityBattleAbility)_",
                samples: Vec::new(),
            },
        ];
        Self {
            spine: BTreeMap::new(),
            tex_blks_by_stem: HashMap::new(),
            sprites,
            data_packs,
            font_blks: HashSet::new(),
            shader_blks: HashSet::new(),
            voice_data_blks: HashSet::new(),
        }
    }

    fn feed(&mut self, atype: &str, aname: &str, blk: &str, key: &str) {
        if atype == "Font" && !blk.is_empty() {
            self.font_blks.insert(blk.to_string());
            return;
        }
        if atype == "Shader" && !blk.is_empty() {
            self.shader_blks.insert(blk.to_string());
            return;
        }
        if aname.is_empty() {
            return;
        }
        if atype == "TextAsset" && aname == "VoiceData" && !blk.is_empty() {
            self.voice_data_blks.insert(blk.to_string());
            return;
        }
        let rx = oz_rx();
        if atype == "TextAsset" {
            if let Some(cap) = rx.spine_ext.captures(aname) {
                let stem = rx.spine_ext.replace(aname, "").trim().to_string();
                if !stem.is_empty() {
                    let sk = stem.to_lowercase();
                    let kind = cap[1].to_ascii_lowercase();
                    let sp = self.spine.entry(sk).or_insert_with(|| SpineAccum {
                        name: stem,
                        skel_names: Vec::new(),
                        atlas_names: Vec::new(),
                        seen_skel: HashSet::new(),
                        seen_atlas: HashSet::new(),
                        blks: HashSet::new(),
                        keys: Vec::new(),
                        seen_keys: HashSet::new(),
                    });
                    if kind == "skel" && sp.seen_skel.insert(aname.to_string()) {
                        sp.skel_names.push(aname.to_string());
                    } else if kind == "atlas" && sp.seen_atlas.insert(aname.to_string()) {
                        sp.atlas_names.push(aname.to_string());
                    }
                    if !blk.is_empty() {
                        sp.blks.insert(blk.to_string());
                    }
                    if !key.is_empty() && sp.seen_keys.insert(key.to_string()) {
                        sp.keys.push(key.to_string());
                    }
                }
                return;
            }
            let low = aname.to_lowercase();
            let dp_idx = if low.ends_with(".cloth") {
                2
            } else if low.ends_with(".human") {
                3
            } else if low.contains("subtitle")
                || rx.subtitle_clip.is_match(aname)
                || (!key.is_empty() && key.to_lowercase().contains("subtitle"))
            {
                0
            } else if aname.starts_with("GroupGraph_")
                || aname.starts_with("DateGraph_")
                || aname.starts_with("DateBubbleGraph_")
            {
                4
            } else if rx.game_cfg.is_match(aname) {
                5
            } else {
                return;
            };
            let dp = &mut self.data_packs[dp_idx];
            dp.count += 1;
            if !blk.is_empty() {
                dp.blks.insert(blk.to_string());
            }
            if dp.samples.len() < 8 && !dp.samples.iter().any(|x| x == aname) {
                dp.samples.push(aname.to_string());
            }
        } else if atype == "Sprite" {
            let mut matched = rx.ui_buckets.len(); // fallback: other_sprites
            for (i, cre) in rx.ui_buckets.iter().enumerate() {
                if cre.is_match(aname) {
                    matched = i;
                    break;
                }
            }
            let sb = &mut self.sprites[matched];
            sb.count += 1;
            if !blk.is_empty() {
                sb.blks.insert(blk.to_string());
            }
            if sb.samples.len() < 8 && !sb.samples.iter().any(|x| x == aname) {
                sb.samples.push(aname.to_string());
            }
        } else if atype == "Texture2D" && !blk.is_empty() {
            let low = aname.to_lowercase();
            if low.contains("spine") || low.contains("ui") || self.tex_blks_by_stem.len() < 120_000 {
                self.tex_blks_by_stem
                    .entry(low)
                    .or_default()
                    .insert(blk.to_string());
            }
        }
    }

    fn finalize(
        mut self,
        sub_sec_blocks: &[String],
        sub_sec_samples: &[String],
        textmap_meta: Option<&TextMapMeta>,
        sort_blk: &mut impl FnMut(&str) -> BlkPrio,
    ) -> (Value, Vec<String>, Vec<String>, usize, BTreeMap<String, usize>, BTreeMap<String, usize>) {
        let mut sort_set = |set: &HashSet<String>| -> Vec<String> {
            let mut v: Vec<String> = set.iter().cloned().collect();
            v.sort_by(|a, b| cmp_prio(sort_blk(a), sort_blk(b)).then_with(|| a.cmp(b)));
            v
        };

        let mut spine_out = Map::new();
        for (sk, sp) in &self.spine {
            let mut blks = sp.blks.clone();
            if let Some(t_hit) = self.tex_blks_by_stem.get(sk) {
                blks.extend(t_hit.iter().cloned());
            }
            for idx_tex in 2..=4 {
                if let Some(t_hit2) = self.tex_blks_by_stem.get(&format!("{sk}_{idx_tex}")) {
                    blks.extend(t_hit2.iter().cloned());
                }
            }
            let mut skel_names = sp.skel_names.clone();
            skel_names.sort();
            let mut atlas_names = sp.atlas_names.clone();
            atlas_names.sort();
            let out_name = if spine_out.contains_key(&sp.name) {
                format!("{}_{sk}", sp.name)
            } else {
                sp.name.clone()
            };
            spine_out.insert(
                out_name,
                json!({
                    "name": sp.name,
                    "skel_names": skel_names,
                    "atlas_names": atlas_names,
                    "blks": sort_set(&blks),
                    "keys": sp.keys,
                }),
            );
        }

        let mut sprites_out = Map::new();
        let mut sprite_counts = BTreeMap::new();
        for sb in &self.sprites {
            sprite_counts.insert(sb.key.to_string(), sb.count);
            sprites_out.insert(
                sb.key.to_string(),
                json!({
                    "label": sb.label,
                    "count": sb.count,
                    "blks": sort_set(&sb.blks),
                    "name_pattern": sb.name_pattern,
                    "samples": sb.samples,
                }),
            );
        }

        if !sub_sec_blocks.is_empty() {
            let sub_dp = &mut self.data_packs[0];
            for b in sub_sec_blocks {
                if !b.contains('/') {
                    let base = Path::new(b).file_name().and_then(|s| s.to_str()).unwrap_or(b);
                    sub_dp.blks.insert(format!("Blocks/{base}"));
                } else {
                    sub_dp.blks.insert(b.clone());
                }
            }
            for smp in sub_sec_samples.iter().take(8) {
                let bs = Path::new(smp).file_name().and_then(|s| s.to_str()).unwrap_or(smp);
                if sub_dp.samples.len() < 8 && !sub_dp.samples.iter().any(|x| x == bs) {
                    sub_dp.samples.push(bs.to_string());
                }
            }
            if sub_dp.count == 0 {
                sub_dp.count = if sub_sec_samples.is_empty() {
                    sub_dp.samples.len()
                } else {
                    sub_sec_samples.len()
                };
            }
        }

        if let Some(tm) = textmap_meta {
            let tm_blk = tm.textmap_en_blk.trim();
            if !tm_blk.is_empty() {
                let sub_dp = &mut self.data_packs[0];
                sub_dp.blks.insert(tm_blk.to_string());
                if tm.cutscene_subtitle_count > 0 {
                    sub_dp.count = sub_dp.count.max(tm.cutscene_subtitle_count) + sub_dp.samples.len();
                }
                let tm_dp = &mut self.data_packs[1];
                tm_dp.blks.insert(tm_blk.to_string());
                tm_dp.count = tm_dp.count.max(tm.total_text_entries);
                if tm_dp.samples.is_empty() {
                    tm_dp.samples = vec![
                        "CS_00_00_010..CS_* (Cutscene subtitles)".to_string(),
                        "Item_Weapon_*_Name (W-Engines)".to_string(),
                        "Avatar_*_FullName (Agents)".to_string(),
                    ];
                }
            }
        }

        let sorted_shaders = sort_set(&self.shader_blks);
        let sorted_fonts = sort_set(&self.font_blks);
        let sorted_voice = sort_set(&self.voice_data_blks);

        let mut data_out = Map::new();
        let mut data_counts = BTreeMap::new();
        for dp in &self.data_packs {
            data_counts.insert(dp.key.to_string(), dp.count);
            data_out.insert(
                dp.key.to_string(),
                json!({
                    "label": dp.label,
                    "count": dp.count,
                    "blks": sort_set(&dp.blks),
                    "types": dp.types,
                    "name_pattern": dp.name_pattern,
                    "samples": dp.samples,
                }),
            );
        }
        data_counts.insert("shaders".to_string(), sorted_shaders.len());
        data_out.insert(
            "shaders".to_string(),
            json!({
                "label": "Unity Shaders",
                "count": sorted_shaders.len(),
                "blks": sorted_shaders,
                "types": ["Shader"],
                "name_pattern": "",
                "samples": [],
            }),
        );

        let spine_cnt = spine_out.len();
        let media = json!({
            "version": 4,
            "spine": spine_out,
            "ui_sprites": sprites_out,
            "data_packs": data_out,
            "voice_data_blocks": sorted_voice,
        });
        (media, sorted_fonts, sorted_shaders, spine_cnt, sprite_counts, data_counts)
    }
}

// ---------------------------------------------------------------------------
// Compact row parser for parallel JSONL reading
// ---------------------------------------------------------------------------

#[derive(Deserialize)]
struct RawOzRow<'a> {
    #[serde(default)]
    k: Cow<'a, str>,
    #[serde(default)]
    blk: Cow<'a, str>,
    #[serde(default)]
    cab: Cow<'a, str>,
    #[serde(default)]
    off: i64,
    #[serde(default)]
    meshes: i64,
    #[serde(default)]
    deps: Vec<Cow<'a, str>>,
    #[serde(default)]
    key: Cow<'a, str>,
    #[serde(rename = "type", default)]
    atype: Cow<'a, str>,
    #[serde(default)]
    name: Cow<'a, str>,
    #[serde(default)]
    map: Cow<'a, str>,
    #[serde(default)]
    prefab_dir: Cow<'a, str>,
    #[serde(default)]
    size: i64,
    #[serde(default)]
    sectors: Vec<Cow<'a, str>>,
    #[serde(default)]
    go: Cow<'a, str>,
    #[serde(default)]
    mesh_path: Cow<'a, str>,
}

enum OwnedOzRow {
    Cab { blk: String, cab: String, off: i64, meshes: i64, deps: Vec<String> },
    Ab { blk: String, cab: String, key: String, atype: String, name: String },
    Scene { blk: String, cab: String },
    Stream { blk: String, cab: String, map: String, prefab_dir: String, size: i64, sectors: Vec<String> },
    Lod { blk: String, cab: String, go: String, mesh_path: String },
    Font { blk: String },
    Shader { blk: String },
}

fn parse_jsonl_chunk(chunk: &[u8]) -> Vec<OwnedOzRow> {
    let mut out = Vec::new();
    let mut pos = 0usize;
    while pos < chunk.len() {
        let nl = chunk[pos..]
            .iter()
            .position(|&b| b == b'\n')
            .map(|r| pos + r)
            .unwrap_or(chunk.len());
        let line = chunk[pos..nl].trim_ascii();
        pos = nl.saturating_add(1);
        if line.is_empty() {
            continue;
        }
        let Ok(row) = serde_json::from_slice::<RawOzRow<'_>>(line) else {
            continue;
        };
        if row.blk.is_empty() {
            continue;
        }
        match row.k.as_ref() {
            "cab" => {
                if !row.cab.is_empty() {
                    out.push(OwnedOzRow::Cab {
                        blk: row.blk.into_owned(),
                        cab: row.cab.into_owned(),
                        off: row.off,
                        meshes: row.meshes,
                        deps: row.deps.into_iter().filter(|d| !d.is_empty()).map(Cow::into_owned).collect(),
                    });
                }
            }
            "ab" => {
                out.push(OwnedOzRow::Ab {
                    blk: row.blk.into_owned(),
                    cab: row.cab.into_owned(),
                    key: row.key.into_owned(),
                    atype: row.atype.into_owned(),
                    name: row.name.into_owned(),
                });
            }
            "scene" => {
                let low = row.cab.to_lowercase();
                if low.starts_with("buildplayer-") && !low.ends_with(".sharedassets") {
                    out.push(OwnedOzRow::Scene {
                        blk: row.blk.into_owned(),
                        cab: row.cab.into_owned(),
                    });
                }
            }
            "stream" => {
                let mname = row.map.trim();
                if !mname.is_empty() {
                    let pdir = if row.prefab_dir.is_empty() {
                        format!("Assets/NapResources/NapStreaming/{mname}/Prefab")
                    } else {
                        row.prefab_dir.trim_end_matches('/').to_string()
                    };
                    out.push(OwnedOzRow::Stream {
                        blk: row.blk.into_owned(),
                        cab: row.cab.into_owned(),
                        map: mname.to_string(),
                        prefab_dir: pdir,
                        size: row.size,
                        sectors: row.sectors.into_iter().filter(|s| !s.is_empty()).map(Cow::into_owned).collect(),
                    });
                }
            }
            "lod" => {
                if !row.cab.is_empty() && !row.mesh_path.is_empty() {
                    out.push(OwnedOzRow::Lod {
                        blk: row.blk.into_owned(),
                        cab: row.cab.into_owned(),
                        go: row.go.into_owned(),
                        mesh_path: row.mesh_path.into_owned(),
                    });
                }
            }
            "font" => out.push(OwnedOzRow::Font { blk: row.blk.into_owned() }),
            "shader" => out.push(OwnedOzRow::Shader { blk: row.blk.into_owned() }),
            _ => {}
        }
    }
    out
}

fn split_line_chunks<'a>(buf: &'a [u8], target_bytes: usize) -> Vec<&'a [u8]> {
    let mut chunks = Vec::new();
    let mut start = 0usize;
    while start < buf.len() {
        let mut end = (start + target_bytes).min(buf.len());
        if end < buf.len() {
            if let Some(rel) = buf[end..].iter().position(|&b| b == b'\n') {
                end += rel + 1;
            } else {
                end = buf.len();
            }
        }
        chunks.push(&buf[start..end]);
        start = end;
    }
    chunks
}

type CandRow = (BlkPrio, String, String, String, String); // (bp, blk, cab, key, name)
pub(crate) fn write_json_atomic_pub(path: &Path, value: &Value) -> Result<()> {
    write_json_atomic(path, value)
}

pub(crate) fn resolve_char_model_key_pub(aname: &str) -> Option<(String, &'static str)> {
    resolve_char_model_key(aname)
}

pub(crate) fn score_model_candidate_pub(
    slot: &str,
    bp: BlkPrio,
    lods: &[(String, String)],
    emb: i64,
    prefab_name: &str,
) -> ModelScore {
    score_model_candidate(slot, bp, lods, emb, prefab_name)
}

pub(crate) fn cmp_model_score_pub(a: &ModelScore, b: &ModelScore) -> Ordering {
    cmp_model_score(*a, *b)
}

pub(crate) fn merge_streaming_layer_scenes_pub(maps_dict: &mut BTreeMap<String, Value>) {
    merge_streaming_layer_scenes(maps_dict);
}

pub(crate) type ModelScore = (i32, i32, i32, usize, usize, i32, i64, i32, i32, i64, f64);

fn cmp_model_score(a: ModelScore, b: ModelScore) -> Ordering {
    a.0.cmp(&b.0)
        .then(a.1.cmp(&b.1))
        .then(a.2.cmp(&b.2))
        .then(a.3.cmp(&b.3))
        .then(a.4.cmp(&b.4))
        .then(a.5.cmp(&b.5))
        .then(a.6.cmp(&b.6))
        .then(a.7.cmp(&b.7))
        .then(a.8.cmp(&b.8))
        .then(a.9.cmp(&b.9))
        .then_with(|| a.10.total_cmp(&b.10))
}

fn score_model_candidate(
    slot: &str,
    bp: BlkPrio,
    lods: &[(String, String)],
    emb: i64,
    prefab_name: &str,
) -> ModelScore {
    let mut valid_lods = 0usize;
    let mut non_weapon = 0usize;
    for (gn, mp) in lods {
        let gl = gn.to_lowercase();
        let ml = mp.to_lowercase();
        if gl.contains("hairshadow")
            || ml.contains("hairshadow")
            || gl.ends_with("_lod3")
            || ml.contains("_lod3.mesh")
        {
            continue;
        }
        valid_lods += 1;
        let stem = Path::new(mp).file_stem().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
        if !gl.contains("weapon") && !stem.contains("weapon") {
            non_weapon += 1;
        }
    }
    let has_any = if valid_lods > 0 || emb > 0 { 1 } else { 0 };
    let has_body = if non_weapon > 0 { 1 } else { 0 };
    let is_combat_base = if slot == "base" && has_any == 1 { 1 } else { 0 };
    let slot_rank = if slot == "base" { 2 } else if slot == "model" { 1 } else { 0 };
    let mut fb_rank = 0;
    if slot == "fallback" && !prefab_name.is_empty() {
        let pl = prefab_name.to_lowercase();
        if pl.ends_with("_fighting") {
            fb_rank = 3;
        } else if pl.ends_with("_npc") {
            fb_rank = 2;
        } else if pl.ends_with("_ui") {
            fb_rank = 1;
        }
    }
    (
        has_any,
        has_body,
        is_combat_base,
        non_weapon,
        valid_lods,
        if emb > 0 { 1 } else { 0 },
        emb,
        slot_rank,
        fb_rank,
        -bp.0,
        -bp.1,
    )
}

fn compute_transitive_dep_blks(
    seed_cabs: &[String],
    cab_to_blk: &HashMap<String, String>,
    cab_to_deps: &HashMap<String, Vec<String>>,
) -> Vec<String> {
    let mut visited: HashSet<String> = HashSet::new();
    let mut queue: Vec<String> = Vec::new();
    for c in seed_cabs {
        if !c.is_empty() {
            let dl = c.to_lowercase();
            if visited.insert(dl.clone()) {
                queue.push(dl);
            }
        }
    }
    while let Some(cab) = queue.pop() {
        if let Some(deps) = cab_to_deps.get(&cab) {
            for dep in deps {
                if !dep.is_empty() && visited.insert(dep.clone()) {
                    queue.push(dep.clone());
                }
            }
        }
    }
    let mut out: BTreeSet<String> = BTreeSet::new();
    for c in &visited {
        if let Some(b) = cab_to_blk.get(c) {
            out.insert(b.clone());
        }
    }
    out.into_iter().collect()
}

fn merge_streaming_layer_scenes(maps_dict: &mut BTreeMap<String, Value>) {
    let low_to_key: HashMap<String, String> = maps_dict
        .keys()
        .map(|k| (k.to_lowercase(), k.clone()))
        .collect();
    let mut pending: Vec<(String, String, String, String)> = Vec::new();
    for (mname, entry) in maps_dict.iter() {
        let low = mname.to_lowercase();
        if !low.ends_with("_streaming") || entry.get("streaming").is_some() {
            continue;
        }
        let stem = &low[..low.len() - "_streaming".len()];
        let Some(parent) = low_to_key.get(stem) else { continue };
        if parent == mname {
            continue;
        }
        if let Some(bs) = entry.get("base_scene").and_then(Value::as_object) {
            let blk = bs.get("blk").and_then(Value::as_str).unwrap_or("");
            if !blk.is_empty() {
                let cab = bs.get("cab").and_then(Value::as_str).unwrap_or("");
                pending.push((mname.clone(), parent.clone(), blk.to_string(), cab.to_string()));
            }
        }
    }
    for (child, parent, blk, cab) in pending {
        if let Some(pentry) = maps_dict.get_mut(&parent).and_then(Value::as_object_mut) {
            let mut seen: HashSet<(String, String)> = HashSet::new();
            if let Some(pbs) = pentry.get("base_scene").and_then(Value::as_object) {
                seen.insert((
                    pbs.get("blk").and_then(Value::as_str).unwrap_or("").to_string(),
                    pbs.get("cab").and_then(Value::as_str).unwrap_or("").to_string(),
                ));
            }
            let mut extras = pentry
                .get("extra_scenes")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default();
            for e in &extras {
                if let Some(em) = e.as_object() {
                    seen.insert((
                        em.get("blk").and_then(Value::as_str).unwrap_or("").to_string(),
                        em.get("cab").and_then(Value::as_str).unwrap_or("").to_string(),
                    ));
                }
            }
            if seen.insert((blk.clone(), cab.clone())) {
                extras.push(json!({"blk": blk, "cab": cab}));
                pentry.insert("extra_scenes".to_string(), Value::Array(extras));
            }
        }
        maps_dict.remove(&child);
    }
}

fn blk_prio_lookup(
    blk_rel: &str,
    prio_map: &HashMap<String, BlkPrio>,
    order_map: &HashMap<String, i64>,
    cache: &mut HashMap<String, BlkPrio>,
) -> BlkPrio {
    if let Some(&hit) = cache.get(blk_rel) {
        return hit;
    }
    let norm = blk_rel.replace('\\', "/");
    let rel_in_blocks = norm
        .split_once("Blocks/")
        .map(|x| x.1)
        .unwrap_or(norm.as_str());
    let base = Path::new(rel_in_blocks)
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or(rel_in_blocks);
    let val = prio_map
        .get(&norm)
        .or_else(|| prio_map.get(rel_in_blocks))
        .or_else(|| prio_map.get(&format!("Blocks/{rel_in_blocks}")))
        .or_else(|| prio_map.get(base))
        .copied()
        .unwrap_or_else(|| {
            let p = order_map
                .get(rel_in_blocks)
                .or_else(|| order_map.get(base))
                .copied()
                .unwrap_or(999_999);
            (p, 0.0)
        });
    cache.insert(blk_rel.to_string(), val);
    val
}

fn push_unique_str(vec: &mut Vec<String>, seen: &mut HashSet<String>, val: &str) {
    if !val.is_empty() && seen.insert(val.to_string()) {
        vec.push(val.to_string());
    }
}

/// Build all 8 OZ v5 index JSON files and optional `Maps/ZZZ.bin` from `oz_index_records.jsonl`.
pub fn build_oz_indexes_from_jsonl(opts: &OzIndexBuildOptions) -> Result<OzIndexBuildSummary> {
    fs::create_dir_all(&opts.out_dir)?;
    let mut prio_cache: HashMap<String, BlkPrio> = HashMap::new();

    let mut cab_entries: HashMap<String, (BlkPrio, String, String, i64, Vec<String>)> = HashMap::new();
    let mut cab_mesh_counts: HashMap<(String, String), i64> = HashMap::new();
    let mut ab_by_key: HashMap<String, (BlkPrio, String, String, String, String)> = HashMap::new();
    let mut char_cands: BTreeMap<String, HashMap<&'static str, Vec<CandRow>>> = BTreeMap::new();
    let mut ent_cands: [BTreeMap<String, HashMap<&'static str, Vec<CandRow>>>; 4] = Default::default();
    let mut ent_subtypes: [HashMap<String, &'static str>; 4] = Default::default();
    let mut mesh_by_name: BTreeMap<String, (BlkPrio, String, String, String)> = BTreeMap::new();
    let mut mesh_by_name_ci: HashMap<String, (BlkPrio, String, String, String)> = HashMap::new();
    let mut char_anis_primary: HashMap<String, HashMap<String, (BlkPrio, String, String)>> = HashMap::new();
    let mut char_anis_default: HashMap<String, HashMap<String, (BlkPrio, String, String)>> = HashMap::new();
    let mut ent_anis: HashMap<(&'static str, String), BTreeMap<String, (BlkPrio, String, String)>> = HashMap::new();
    let mut scenes: BTreeMap<String, (BlkPrio, String, String)> = BTreeMap::new();
    let mut streams: BTreeMap<String, ((i64, i64, i64, f64), String, String, String, Vec<String>)> = BTreeMap::new();
    let mut lods_by_cab: HashMap<(String, String), Vec<(String, String)>> = HashMap::new();
    let mut lods_by_folder: HashMap<String, Vec<(String, String)>> = HashMap::new();
    let mut lods_by_folder_seen: HashMap<String, HashSet<(String, String)>> = HashMap::new();
    let mut media_collector = MediaCollector::new();

    let rx = oz_rx();
    let cat_idx = |c: &str| -> usize {
        match c {
            "monsters" => 0,
            "npcs" => 1,
            "weapons" => 2,
            _ => 3,
        }
    };

    for jp in &opts.jsonl_paths {
        if !jp.is_file() {
            continue;
        }
        let buf = fs::read(jp)?;
        let chunks = split_line_chunks(&buf, 8 << 20);
        let parsed_chunks: Vec<Vec<OwnedOzRow>> = chunks
            .par_iter()
            .map(|c| parse_jsonl_chunk(c))
            .collect();

        for rows in parsed_chunks {
            for row in rows {
                match row {
                    OwnedOzRow::Cab { blk, cab, off, meshes, deps } => {
                        let bp = blk_prio_lookup(&blk, &opts.prio_map, &opts.order_map, &mut prio_cache);
                        let mc_entry = cab_mesh_counts.entry((blk.clone(), cab.clone())).or_insert(0);
                        if meshes > *mc_entry {
                            *mc_entry = meshes;
                        }
                        let cl = cab.to_lowercase();
                        let replace = match cab_entries.get(&cl) {
                            None => true,
                            Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                        };
                        if replace {
                            cab_entries.insert(cl, (bp, cab, blk, off, deps));
                        }
                    }
                    OwnedOzRow::Ab { blk, cab, key, atype, name } => {
                        let bp = blk_prio_lookup(&blk, &opts.prio_map, &opts.order_map, &mut prio_cache);
                        if !key.is_empty() {
                            let replace = match ab_by_key.get(&key) {
                                None => true,
                                Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                            };
                            if replace {
                                ab_by_key.insert(key.clone(), (bp, blk.clone(), cab.clone(), atype.clone(), name.clone()));
                            }
                        }
                        if matches!(atype.as_str(), "TextAsset" | "Sprite" | "Texture2D" | "Font" | "Shader") {
                            media_collector.feed(&atype, &name, &blk, &key);
                        }
                        if (atype == "GameObject" || atype == "Animator") && !name.is_empty() {
                            if let Some((ckey, slot)) = resolve_char_model_key(&name) {
                                char_cands.entry(ckey).or_default().entry(slot).or_default().push((bp, blk.clone(), cab.clone(), key.clone(), name.clone()));
                            } else if let Some((cat_k, sub_t, ekey, slot)) = classify_entity_gameobject(&name) {
                                let ci = cat_idx(cat_k);
                                ent_subtypes[ci].entry(ekey.clone()).or_insert(sub_t);
                                ent_cands[ci].entry(ekey).or_default().entry(slot).or_default().push((bp, blk.clone(), cab.clone(), key.clone(), name.clone()));
                            }
                        }
                        if atype == "Mesh" && !name.is_empty() {
                            let rep = match mesh_by_name.get(&name) {
                                None => true,
                                Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                            };
                            if rep {
                                mesh_by_name.insert(name.clone(), (bp, blk.clone(), cab.clone(), key.clone()));
                            }
                            let alow = name.to_lowercase();
                            let rep_ci = match mesh_by_name_ci.get(&alow) {
                                None => true,
                                Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                            };
                            if rep_ci {
                                mesh_by_name_ci.insert(alow, (bp, blk.clone(), cab.clone(), key.clone()));
                            }
                        }
                        if !name.is_empty() && !key.is_empty() {
                            if name.contains("_Ani_") {
                                if let Some(cap) = rx.ani_char.captures(&name) {
                                    if let Some((target_k, is_def)) = resolve_char_anim_target(&cap[1]) {
                                        let bucket = if is_def { &mut char_anis_default } else { &mut char_anis_primary };
                                        let cmap = bucket.entry(target_k).or_default();
                                        let rep = match cmap.get(&name) {
                                            None => true,
                                            Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                                        };
                                        if rep {
                                            cmap.insert(name, (bp, blk, key));
                                        }
                                    }
                                } else if let Some(cap) = rx.ent_ani.captures(&name) {
                                    for (ecat, ename) in resolve_entity_anim_targets(&cap[1]) {
                                        let emap = ent_anis.entry((ecat, ename)).or_default();
                                        let rep = match emap.get(&name) {
                                            None => true,
                                            Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                                        };
                                        if rep {
                                            emap.insert(name.clone(), (bp, blk.clone(), key.clone()));
                                        }
                                    }
                                }
                            } else if let Some(cap) = rx.wengine_ani.captures(&name) {
                                let emap = ent_anis.entry(("weapons", cap[1].to_string())).or_default();
                                let rep = match emap.get(&name) {
                                    None => true,
                                    Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                                };
                                if rep {
                                    emap.insert(name, (bp, blk, key));
                                }
                            }
                        }
                    }
                    OwnedOzRow::Scene { blk, cab } => {
                        let bp = blk_prio_lookup(&blk, &opts.prio_map, &opts.order_map, &mut prio_cache);
                        let sname = cab["BuildPlayer-".len()..].to_string();
                        let rep = match scenes.get(&sname) {
                            None => true,
                            Some(prev) => cmp_prio(bp, prev.0) == Ordering::Less,
                        };
                        if rep {
                            scenes.insert(sname, (bp, blk, cab));
                        }
                    }
                    OwnedOzRow::Stream { blk, cab, map, prefab_dir, size, sectors } => {
                        let bp = blk_prio_lookup(&blk, &opts.prio_map, &opts.order_map, &mut prio_cache);
                        let sp = (bp.0, -(sectors.len() as i64), -size, bp.1);
                        let rep = match streams.get(&map) {
                            None => true,
                            Some(prev) => {
                                sp.0.cmp(&prev.0.0)
                                    .then(sp.1.cmp(&prev.0.1))
                                    .then(sp.2.cmp(&prev.0.2))
                                    .then_with(|| sp.3.total_cmp(&prev.0.3))
                                    == Ordering::Less
                            }
                        };
                        if rep {
                            streams.insert(map, (sp, blk, cab, prefab_dir, sectors));
                        }
                    }
                    OwnedOzRow::Lod { blk, cab, go, mesh_path } => {
                        lods_by_cab.entry((blk, cab)).or_default().push((go.clone(), mesh_path.clone()));
                        let mp_low = mesh_path.to_lowercase();
                        if let Some((_, tail)) = mp_low.split_once("/discretemeshassets/") {
                            let folder = tail.split_once('/').map(|x| x.0).unwrap_or(tail);
                            if !folder.is_empty() {
                                let pair = (go, mesh_path);
                                if lods_by_folder_seen.entry(folder.to_string()).or_default().insert(pair.clone()) {
                                    lods_by_folder.entry(folder.to_string()).or_default().push(pair);
                                }
                            }
                        }
                    }
                    OwnedOzRow::Font { blk } => {
                        media_collector.font_blks.insert(blk);
                    }
                    OwnedOzRow::Shader { blk } => {
                        media_collector.shader_blks.insert(blk);
                    }
                }
            }
        }
    }

    let cab_to_blk: HashMap<String, String> = cab_entries
        .iter()
        .map(|(cl, (_, _, blk_rel, _, _))| {
            let norm = blk_rel.replace('\\', "/");
            let bn = Path::new(&norm).file_name().and_then(|s| s.to_str()).unwrap_or(&norm);
            (cl.clone(), bn.to_string())
        })
        .collect();
    let cab_to_deps: HashMap<String, Vec<String>> = cab_entries
        .iter()
        .map(|(cl, (_, _, _, _, deps))| (cl.clone(), deps.iter().map(|d| d.to_lowercase()).collect()))
        .collect();

    // Build maps_dict
    let scenes_ci: HashMap<String, String> = scenes.keys().map(|s| (s.to_lowercase(), s.clone())).collect();
    let mut paired_scenes: HashSet<String> = HashSet::new();
    let mut maps_dict: BTreeMap<String, Value> = BTreeMap::new();

    for (mname, (_, m_blk, m_cab, prefab_dir, sectors)) in &streams {
        let mut stream_blks = Vec::new();
        let mut stream_blk_set = HashSet::new();
        let mut stream_cabs = Vec::new();
        let mut stream_cab_set = HashSet::new();
        let mut hashes = Vec::new();
        let mut non_hlod_total = 0usize;
        for sec in sectors {
            if sec.ends_with("_HLOD") {
                continue;
            }
            non_hlod_total += 1;
            let path_lower = format!("{prefab_dir}/{sec}.prefab").to_lowercase();
            let h = xxh64(path_lower.as_bytes(), 0).to_string();
            if let Some((_, p_blk, p_cab, _, _)) = ab_by_key.get(&h) {
                hashes.push(h);
                push_unique_str(&mut stream_blks, &mut stream_blk_set, p_blk);
                push_unique_str(&mut stream_cabs, &mut stream_cab_set, p_cab);
            }
        }
        let resolved_count = hashes.len();
        let mut entry = Map::new();
        entry.insert(
            "streaming".to_string(),
            json!({
                "manifest_blk": m_blk,
                "manifest_cab": m_cab,
                "blks": stream_blks,
                "cabs": stream_cabs,
                "hashes": hashes,
                "sector_count": non_hlod_total,
                "resolved_count": resolved_count,
            }),
        );
        let sc_key = if scenes.contains_key(mname) {
            Some(mname.as_str())
        } else {
            scenes_ci.get(&mname.to_lowercase()).map(String::as_str)
        };
        if let Some(sk) = sc_key {
            let (_, s_blk, s_cab) = &scenes[sk];
            entry.insert("base_scene".to_string(), json!({"blk": s_blk, "cab": s_cab}));
            paired_scenes.insert(sk.to_string());
        }
        maps_dict.insert(mname.clone(), Value::Object(entry));
    }

    let maps_ci: HashMap<String, String> = maps_dict.keys().map(|m| (m.to_lowercase(), m.clone())).collect();
    for (sname, (_, s_blk, s_cab)) in &scenes {
        if paired_scenes.contains(sname) {
            continue;
        }
        if let Some(mk) = maps_ci.get(&sname.to_lowercase()) {
            if let Some(obj) = maps_dict.get_mut(mk).and_then(Value::as_object_mut) {
                if !obj.contains_key("base_scene") {
                    obj.insert("base_scene".to_string(), json!({"blk": s_blk, "cab": s_cab}));
                }
            }
        } else {
            maps_dict.insert(sname.clone(), json!({"base_scene": {"blk": s_blk, "cab": s_cab}}));
        }
    }

    merge_streaming_layer_scenes(&mut maps_dict);
    for m_entry in maps_dict.values_mut() {
        let mut seed_cabs = Vec::new();
        if let Some(bs) = m_entry.get("base_scene").and_then(Value::as_object) {
            if let Some(c) = bs.get("cab").and_then(Value::as_str) {
                seed_cabs.push(c.to_string());
            }
        }
        if let Some(extras) = m_entry.get("extra_scenes").and_then(Value::as_array) {
            for es in extras {
                if let Some(c) = es.get("cab").and_then(Value::as_str) {
                    seed_cabs.push(c.to_string());
                }
            }
        }
        if let Some(st) = m_entry.get("streaming").and_then(Value::as_object) {
            if let Some(mc) = st.get("manifest_cab").and_then(Value::as_str) {
                seed_cabs.push(mc.to_string());
            }
            if let Some(cs) = st.get("cabs").and_then(Value::as_array) {
                for c in cs.iter().filter_map(Value::as_str) {
                    seed_cabs.push(c.to_string());
                }
            }
        }
        let dep_blks = compute_transitive_dep_blks(&seed_cabs, &cab_to_blk, &cab_to_deps);
        if let Some(obj) = m_entry.as_object_mut() {
            obj.insert("dep_blks".to_string(), json!(dep_blks));
        }
    }

    // Animation lookup normalized maps
    let mut ani_primary_by_norm: HashMap<String, HashMap<String, (BlkPrio, String, String)>> = HashMap::new();
    let mut ani_default_by_norm: HashMap<String, HashMap<String, (BlkPrio, String, String)>> = HashMap::new();
    for (src, dst) in [
        (&char_anis_primary, &mut ani_primary_by_norm),
        (&char_anis_default, &mut ani_default_by_norm),
    ] {
        for (cbase, cmap) in src {
            let dm = dst.entry(norm_char_key(cbase)).or_default();
            for (aname, aval) in cmap {
                let rep = match dm.get(aname) {
                    None => true,
                    Some(prev) => cmp_prio(aval.0, prev.0) == Ordering::Less,
                };
                if rep {
                    dm.insert(aname.clone(), aval.clone());
                }
            }
        }
    }

    let cab_name_by_low: HashMap<String, String> = cab_entries
        .iter()
        .map(|(cl, (_, cab, _, _, _))| (cl.clone(), cab.clone()))
        .collect();
    let cab_mesh_counts_ci: HashMap<(String, String), i64> = cab_mesh_counts
        .iter()
        .map(|((b, c), &mc)| ((b.to_lowercase(), c.to_lowercase()), mc))
        .collect();

    let is_live_cab = |b_blk: &str, b_cab: &str| -> bool {
        if b_cab.is_empty() {
            return true;
        }
        match cab_entries.get(&b_cab.to_lowercase()) {
            None => true,
            Some(ce) => ce.2 == b_blk,
        }
    };

    let resolve_model_entry = |cname: &str,
                               cands: &HashMap<&'static str, Vec<CandRow>>,
                               all_cands: &BTreeMap<String, HashMap<&'static str, Vec<CandRow>>>,
                               ani_map: &BTreeMap<String, (BlkPrio, String, String)>,
                               allow_variant_fallback: bool,
                               subtype: Option<&'static str>|
     -> Option<Value> {
        let mut all_slot_cands: Vec<(&'static str, &CandRow)> = Vec::new();
        for slot in ["base", "model", "fallback"] {
            if let Some(list) = cands.get(slot) {
                for cand in list {
                    all_slot_cands.push((slot, cand));
                }
            }
        }
        let live_cands: Vec<(&'static str, &CandRow)> = all_slot_cands
            .iter()
            .copied()
            .filter(|&(_, c)| is_live_cab(&c.1, &c.2))
            .collect();
        let pool = if live_cands.is_empty() { &all_slot_cands } else { &live_cands };
        let mut best: Option<(ModelScore, &CandRow, Vec<(String, String)>, i64)> = None;
        for &(slot, cand) in pool {
            let lods = lods_by_cab.get(&(cand.1.clone(), cand.2.clone())).map(Vec::as_slice).unwrap_or(&[]);
            let emb = cab_mesh_counts.get(&(cand.1.clone(), cand.2.clone())).copied().unwrap_or(0);
            let sc = score_model_candidate(slot, cand.0, lods, emb, &cand.4);
            if best.as_ref().is_none_or(|b| cmp_model_score(sc, b.0) == Ordering::Greater) {
                best = Some((sc, cand, lods.to_vec(), emb));
            }
        }
        let (_, mut chosen, mut chosen_lods, mut emb_meshes) = best?;

        if allow_variant_fallback && chosen_lods.is_empty() && emb_meshes == 0 {
            let cname_low = cname.to_lowercase();
            let model_hint = format!("{cname_low}_model");
            let mut alt: Option<((i32, usize, i64, f64), &CandRow, Vec<(String, String)>)> = None;
            for ocands in all_cands.values() {
                for oslot in ["base", "model", "fallback"] {
                    let Some(list) = ocands.get(oslot) else { continue };
                    for cand in list {
                        if cand.4 == chosen.4 || !cand.4.to_lowercase().starts_with(&cname_low) {
                            continue;
                        }
                        let Some(olods) = lods_by_cab.get(&(cand.1.clone(), cand.2.clone())) else { continue };
                        if olods.is_empty() || !olods.iter().any(|(_, mp)| mp.to_lowercase().contains(&model_hint)) {
                            continue;
                        }
                        let score = (if is_live_cab(&cand.1, &cand.2) { 1 } else { 0 }, olods.len(), -cand.0.0, -cand.0.1);
                        let better = match &alt {
                            None => true,
                            Some(a) => {
                                score.0.cmp(&a.0.0)
                                    .then(score.1.cmp(&a.0.1))
                                    .then(score.2.cmp(&a.0.2))
                                    .then_with(|| score.3.total_cmp(&a.0.3))
                                    == Ordering::Greater
                            }
                        };
                        if better {
                            alt = Some((score, cand, olods.clone()));
                        }
                    }
                }
            }
            if let Some((_, c, l)) = alt {
                chosen = c;
                chosen_lods = l;
                emb_meshes = cab_mesh_counts.get(&(chosen.1.clone(), chosen.2.clone())).copied().unwrap_or(0);
            }
        }

        let (_, p_blk, p_cab, p_key, pname) = chosen;
        if chosen_lods.is_empty() {
            for fkey in [pname.to_lowercase(), format!("{}_model", cname.to_lowercase())] {
                if let Some(l) = lods_by_folder.get(&fkey) {
                    chosen_lods = l.clone();
                    break;
                }
            }
        }

        let mut extra_cabs = Vec::new();
        let mut extra_cab_set = HashSet::new();
        let mut mesh_blks = Vec::new();
        let mut mesh_blk_set = HashSet::new();

        for (go_name, mesh_path) in &chosen_lods {
            let gl = go_name.to_lowercase();
            let ml = mesh_path.to_lowercase();
            if gl.contains("hairshadow") || ml.contains("hairshadow") || gl.ends_with("_lod3") || ml.contains("_lod3.mesh") {
                continue;
            }
            let mh = xxh64(ml.as_bytes(), 0).to_string();
            let hit = ab_by_key.get(&mh).map(|v| (v.1.as_str(), v.2.as_str())).or_else(|| {
                let stem = Path::new(mesh_path).file_stem().and_then(|s| s.to_str()).unwrap_or("");
                mesh_by_name
                    .get(stem)
                    .or_else(|| mesh_by_name_ci.get(&stem.to_lowercase()))
                    .map(|v| (v.1.as_str(), v.2.as_str()))
            });
            if let Some((m_blk, m_cab)) = hit {
                if !m_cab.is_empty() && m_cab != p_cab {
                    push_unique_str(&mut extra_cabs, &mut extra_cab_set, m_cab);
                }
                push_unique_str(&mut mesh_blks, &mut mesh_blk_set, m_blk);
            }
        }

        if extra_cabs.is_empty() && emb_meshes == 0 {
            let pname_core = rx.pname_core_tail.replace(pname, "").into_owned();
            let mut prefixes: Vec<String> = Vec::new();
            for pf in [
                format!("SeparateMesh_{cname}_Model_"),
                format!("SeparateMesh_{cname}_"),
                format!("SeparateMesh_{pname_core}_Model_"),
                format!("SeparateMesh_{pname_core}_"),
            ] {
                if !prefixes.contains(&pf) {
                    prefixes.push(pf);
                }
            }
            let mut short_cands: Vec<String> = Vec::new();
            for base_tok in [cname, pname_core.as_str()] {
                if base_tok.starts_with("Weapon_") || base_tok.starts_with("Device_") || base_tok.starts_with("Item_") {
                    continue;
                }
                let stripped = rx.avatar_prefix.replace(base_tok, "").into_owned();
                if stripped.len() >= 3 && !short_cands.contains(&stripped) {
                    short_cands.push(stripped);
                }
                let tail_tok = base_tok.rsplit('_').next().unwrap_or(base_tok);
                if tail_tok.len() >= 3 && !short_cands.iter().any(|s| s == tail_tok) {
                    short_cands.push(tail_tok.to_string());
                }
            }
            let mut short_prefixes: Vec<String> = Vec::new();
            for sc in &short_cands {
                for pfx in ["_Body", "_Face", "_Hair", "_Neck", "_Bag"] {
                    short_prefixes.push(format!("{sc}{pfx}"));
                }
            }
            for (mname, (_, m_blk, m_cab, _)) in &mesh_by_name {
                let is_sep = prefixes.iter().any(|pf| mname.starts_with(pf));
                let is_short = short_prefixes.iter().any(|pf| mname.starts_with(pf));
                if !(is_sep || is_short) {
                    continue;
                }
                let low = mname.to_lowercase();
                if low.ends_with("_lod1") || low.ends_with("_lod2") || low.ends_with("_lod3") || low.contains("hairshadow") {
                    continue;
                }
                if !m_cab.is_empty() && m_cab != p_cab {
                    push_unique_str(&mut extra_cabs, &mut extra_cab_set, m_cab);
                }
                push_unique_str(&mut mesh_blks, &mut mesh_blk_set, m_blk);
            }
        }

        if extra_cabs.is_empty() && emb_meshes == 0 && !p_cab.is_empty() {
            if let Some(deps) = cab_to_deps.get(&p_cab.to_lowercase()) {
                for dcl in deps {
                    let Some(m_blk_bn) = cab_to_blk.get(dcl) else { continue };
                    let m_blk_full = format!("Blocks/{m_blk_bn}");
                    let mc = cab_mesh_counts_ci
                        .get(&(m_blk_full.to_lowercase(), dcl.clone()))
                        .copied()
                        .unwrap_or(0);
                    let mc = if mc > 0 {
                        mc
                    } else {
                        cab_mesh_counts_ci
                            .get(&(m_blk_bn.to_lowercase(), dcl.clone()))
                            .copied()
                            .unwrap_or(0)
                    };
                    if mc > 0 {
                        let orig_cab = cab_name_by_low.get(dcl).map(String::as_str).unwrap_or(dcl.as_str());
                        if !orig_cab.is_empty() && orig_cab != p_cab {
                            push_unique_str(&mut extra_cabs, &mut extra_cab_set, orig_cab);
                        }
                        push_unique_str(&mut mesh_blks, &mut mesh_blk_set, &m_blk_full);
                    }
                }
            }
        }

        if cname.starts_with("Bangboo_") {
            let has_model_prefab = pname.ends_with("_Model") || cands.contains_key("model");
            if !(has_model_prefab || !chosen_lods.is_empty() || emb_meshes > 0 || !extra_cabs.is_empty()) {
                return None;
            }
        }

        let mut anim_blks = Vec::new();
        let mut anim_blk_set = HashSet::new();
        let mut anim_keys = Vec::new();
        let mut anim_key_set = HashSet::new();
        for (_, a_blk, a_key) in ani_map.values() {
            push_unique_str(&mut anim_blks, &mut anim_blk_set, a_blk);
            push_unique_str(&mut anim_keys, &mut anim_key_set, a_key);
        }

        let mut seed_cabs = Vec::with_capacity(1 + extra_cabs.len());
        seed_cabs.push(p_cab.clone());
        seed_cabs.extend(extra_cabs.iter().cloned());
        let dep_blks = compute_transitive_dep_blks(&seed_cabs, &cab_to_blk, &cab_to_deps);

        let mut obj = Map::new();
        obj.insert("prefab_blk".to_string(), json!(p_blk));
        obj.insert("prefab_cab".to_string(), json!(p_cab));
        obj.insert("prefab_key".to_string(), json!(p_key));
        obj.insert("prefab_name".to_string(), json!(pname));
        obj.insert("extra_cabs".to_string(), json!(extra_cabs));
        obj.insert("mesh_blks".to_string(), json!(mesh_blks));
        obj.insert("embedded_meshes".to_string(), json!(emb_meshes));
        obj.insert("anim_blks".to_string(), json!(anim_blks));
        obj.insert("anim_keys".to_string(), json!(anim_keys));
        obj.insert("anim_count".to_string(), json!(ani_map.len()));
        obj.insert("dep_blks".to_string(), json!(dep_blks));
        if let Some(sub) = subtype {
            obj.insert("subtype".to_string(), json!(sub));
        }
        Some(Value::Object(obj))
    };

    let collect_char_anis = |cname: &str| -> BTreeMap<String, (BlkPrio, String, String)> {
        let nk = norm_char_key(cname);
        let mut merged: BTreeMap<String, (BlkPrio, String, String)> = BTreeMap::new();
        if let Some(prim) = char_anis_primary.get(cname).or_else(|| ani_primary_by_norm.get(&nk)) {
            for (k, v) in prim {
                merged.insert(k.clone(), v.clone());
            }
        }
        let mut seen_actions: HashSet<String> = merged
            .keys()
            .filter_map(|an| an.split_once("_Ani_").map(|x| x.1.to_lowercase()))
            .collect();
        if let Some(dflt) = char_anis_default.get(cname).or_else(|| ani_default_by_norm.get(&nk)) {
            for (aname, aval) in dflt {
                let act = aname
                    .split_once("_Ani_")
                    .map(|x| x.1.to_lowercase())
                    .unwrap_or_else(|| aname.to_lowercase());
                if seen_actions.insert(act) {
                    merged.insert(aname.clone(), aval.clone());
                }
            }
        }
        if merged.is_empty() || cname.contains("Remielle") {
            if let Some(cap) = rx.camel_stem.captures(cname) {
                let stem = format!("{}{}", &cap[1], &cap[2]);
                if !char_cands.contains_key(&stem) {
                    for src_m in [&char_anis_primary, &char_anis_default] {
                        if let Some(extra) = src_m.get(&stem) {
                            for (aname, aval) in extra {
                                let act = aname
                                    .split_once("_Ani_")
                                    .map(|x| x.1.to_lowercase())
                                    .unwrap_or_else(|| aname.to_lowercase());
                                if seen_actions.insert(act) {
                                    merged.insert(aname.clone(), aval.clone());
                                }
                            }
                        }
                    }
                }
            }
        }
        merged
    };

    let mut chars_dict: BTreeMap<String, Value> = BTreeMap::new();
    for (cname, cands_c) in &char_cands {
        if !cands_c.contains_key("base") && !cands_c.contains_key("model") {
            continue;
        }
        let ani_map = collect_char_anis(cname);
        if let Some(rec) = resolve_model_entry(cname, cands_c, &char_cands, &ani_map, true, None) {
            chars_dict.insert(cname.clone(), rec);
        }
    }

    let empty_anis: BTreeMap<String, (BlkPrio, String, String)> = BTreeMap::new();
    let cat_names = ["monsters", "npcs", "weapons", "props"];
    let mut entities_maps: [BTreeMap<String, Value>; 4] = Default::default();
    for ci in 0..4 {
        let cat_k = cat_names[ci];
        for (ekey, cands_e) in &ent_cands[ci] {
            let ani_map = ent_anis.get(&(cat_k, ekey.clone())).unwrap_or(&empty_anis);
            let sub = ent_subtypes[ci].get(ekey).copied().unwrap_or("");
            if let Some(rec) = resolve_model_entry(ekey, cands_e, &ent_cands[ci], ani_map, false, Some(sub)) {
                entities_maps[ci].insert(ekey.clone(), rec);
            }
        }
    }

    let (media_dict, sorted_fonts, sorted_shaders, spine_cnt, _, _) = media_collector.finalize(
        &opts.sub_sec_blocks,
        &opts.sub_sec_samples,
        opts.textmap_meta.as_ref(),
        &mut |b| blk_prio_lookup(b, &opts.prio_map, &opts.order_map, &mut prio_cache),
    );

    // Write all 8 JSON files atomically
    write_json_atomic(
        &opts.out_dir.join("oz_maps_index.json"),
        &json!({"version": 5, "maps": maps_dict}),
    )?;
    write_json_atomic(
        &opts.out_dir.join("oz_characters_index.json"),
        &json!({"version": 4, "characters": chars_dict}),
    )?;
    write_json_atomic(
        &opts.out_dir.join("oz_entities_index.json"),
        &json!({
            "version": 4,
            "monsters": entities_maps[0],
            "npcs": entities_maps[1],
            "weapons": entities_maps[2],
            "props": entities_maps[3],
        }),
    )?;
    write_json_atomic(&opts.out_dir.join("oz_media_index.json"), &media_dict)?;

    let mut compat_chars: BTreeMap<String, Value> = BTreeMap::new();
    for (cname, info) in &chars_dict {
        let mut blks = Vec::new();
        let mut seen = HashSet::new();
        if let Some(pb) = info.get("prefab_blk").and_then(Value::as_str) {
            push_unique_str(&mut blks, &mut seen, pb);
        }
        for k in ["mesh_blks", "anim_blks"] {
            if let Some(arr) = info.get(k).and_then(Value::as_array) {
                for b in arr.iter().filter_map(Value::as_str) {
                    push_unique_str(&mut blks, &mut seen, b);
                }
            }
        }
        compat_chars.insert(cname.clone(), json!({"blocks": blks}));
    }
    write_json_atomic(
        &opts.out_dir.join("character_index_auto.json"),
        &json!({"characters": compat_chars}),
    )?;

    let mut compat_stages: BTreeMap<String, Value> = BTreeMap::new();
    for (mname, info) in &maps_dict {
        let mut blks = Vec::new();
        let mut seen = HashSet::new();
        if let Some(arr) = info.get("streaming").and_then(|s| s.get("blks")).and_then(Value::as_array) {
            for b in arr.iter().filter_map(Value::as_str) {
                push_unique_str(&mut blks, &mut seen, b);
            }
        }
        if let Some(bs) = info.get("base_scene").and_then(|s| s.get("blk")).and_then(Value::as_str) {
            push_unique_str(&mut blks, &mut seen, bs);
        }
        if let Some(extras) = info.get("extra_scenes").and_then(Value::as_array) {
            for es in extras {
                if let Some(eb) = es.get("blk").and_then(Value::as_str) {
                    push_unique_str(&mut blks, &mut seen, eb);
                }
            }
        }
        compat_stages.insert(mname.clone(), json!({"blocks": blks}));
    }
    write_json_atomic(
        &opts.out_dir.join("stage_index_auto.json"),
        &json!({"stages": compat_stages}),
    )?;
    write_json_atomic(
        &opts.out_dir.join("fonts_index_auto.json"),
        &json!({"blocks": sorted_fonts}),
    )?;
    write_json_atomic(
        &opts.out_dir.join("shaders_index_auto.json"),
        &json!({"blocks": sorted_shaders}),
    )?;

    let mut cab_count = 0usize;
    if let (Some(cab_out), Some(base_win)) = (&opts.cab_out, &opts.cab_base_win) {
        if !cab_entries.is_empty() {
            let mut entries: Vec<CabMapEntry> = cab_entries
                .into_values()
                .map(|(_, cab_name, blk_rel, offset, deps)| CabMapEntry {
                    cab_name,
                    blk_rel,
                    offset,
                    deps,
                })
                .collect();
            cab_count = write_cab_map_bin(&mut entries, base_win, cab_out)?;
        }
    }

    Ok(OzIndexBuildSummary {
        characters: chars_dict.len(),
        monsters: entities_maps[0].len(),
        npcs: entities_maps[1].len(),
        weapons: entities_maps[2].len(),
        props: entities_maps[3].len(),
        spine: spine_cnt,
        maps: maps_dict.len(),
        fonts: sorted_fonts.len(),
        shaders: sorted_shaders.len(),
        cabs: cab_count,
    })
}

/// Stream `zzz_assets_map.json` to rebuild only `oz_media_index.json` & `shaders_index_auto.json`.
pub fn rebuild_media_index_from_asset_map(
    am_path: &Path,
    out_dir: &Path,
    prio_map: &HashMap<String, BlkPrio>,
    sub_sec_blocks: &[String],
    sub_sec_samples: &[String],
    textmap_meta: Option<&TextMapMeta>,
) -> Result<MediaRebuildSummary> {
    fs::create_dir_all(out_dir)?;
    let mut mc = MediaCollector::new();
    let f = File::open(am_path)?;
    let mut r = BufReader::with_capacity(4 << 20, f);
    let mut line = String::new();
    let (mut cur_name, mut cur_cont, mut cur_src, mut cur_type) =
        (String::new(), String::new(), String::new(), String::new());

    let extract_q = |s: &str, pfx_len: usize| -> String {
        let Some(i) = s[pfx_len..].find('"').map(|x| x + pfx_len) else { return String::new() };
        let Some(j) = s.rfind('"') else { return String::new() };
        if j > i { s[i + 1..j].to_string() } else { String::new() }
    };

    while r.read_line(&mut line)? > 0 {
        let s = line.trim();
        if let Some(first) = s.as_bytes().first() {
            if *first == b'"' {
                if s.starts_with("\"Name\":") {
                    cur_name = extract_q(s, 7);
                } else if s.starts_with("\"Container\":") {
                    cur_cont = extract_q(s, 12);
                } else if s.starts_with("\"Source\":") {
                    cur_src = extract_q(s, 9);
                } else if s.starts_with("\"Type\":") {
                    cur_type = extract_q(s, 7);
                }
            } else if *first == b'}' {
                if matches!(cur_type.as_str(), "TextAsset" | "Sprite" | "Texture2D" | "Font" | "Shader") {
                    let blk = if cur_src.is_empty() {
                        String::new()
                    } else {
                        let norm = cur_src.replace("\\\\", "/").replace('\\', "/");
                        if let Some((_, tail)) = norm.split_once("/Blocks/") {
                            format!("Blocks/{tail}")
                        } else {
                            Path::new(&norm).file_name().and_then(|x| x.to_str()).unwrap_or(&norm).to_string()
                        }
                    };
                    mc.feed(&cur_type, &cur_name, &blk, &cur_cont);
                }
                cur_name.clear();
                cur_cont.clear();
                cur_src.clear();
                cur_type.clear();
            }
        }
        line.clear();
    }

    let empty_order = HashMap::new();
    let mut cache = HashMap::new();
    let (media_dict, _, sorted_shaders, spine_cnt, ui_counts, data_counts) = mc.finalize(
        sub_sec_blocks,
        sub_sec_samples,
        textmap_meta,
        &mut |b| blk_prio_lookup(b, prio_map, &empty_order, &mut cache),
    );
    write_json_atomic(&out_dir.join("oz_media_index.json"), &media_dict)?;
    if !sorted_shaders.is_empty() {
        write_json_atomic(
            &out_dir.join("shaders_index_auto.json"),
            &json!({"shaders": {"blocks": sorted_shaders}}),
        )?;
    }
    let _ = data_counts;
    Ok(MediaRebuildSummary {
        spine: spine_cnt,
        ui_sprite_packs: ui_counts,
        data_packs: data_counts,
        shaders: sorted_shaders.len(),
    })
}

/// Stream `zzz_assets_map.json` -> build `oz_entities_index.json`, `oz_media_index.json`,
/// `shaders_index_auto.json`, `fonts_index_auto.json`, and upgrade `oz_characters_index.json` (Phase 18).
pub fn build_supplementary_indexes_from_asset_map(map_dir: &Path) -> Result<Value> {
    let am_path = map_dir.join("zzz_assets_map.json");
    if !am_path.is_file() {
        return Err(crate::OgError::InvalidFormat(format!(
            "Asset map not found: {}",
            am_path.display()
        )));
    }
    let sep_dev_re = Regex::new(r"^SeparateMesh_((?:Device|Destruction)_[A-Za-z0-9]+(?:_[A-Za-z0-9]+)?)(?:_\d+)?_").unwrap();
    let us_strip_re = Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_)([A-Za-z0-9]+)_([A-Za-z0-9]+)$").unwrap();
    let rx = oz_rx();

    let mut mc = MediaCollector::new();
    let mut ent_records: [BTreeMap<String, (String, String, String, BTreeSet<String>, BTreeSet<String>, &'static str, bool)>; 4] = Default::default();
    let mut ent_anis: HashMap<(usize, String), Vec<(String, String, String)>> = HashMap::new();
    let mut char_new_cands: BTreeMap<String, (String, String, String, BTreeSet<String>, BTreeSet<String>)> = BTreeMap::new();
    let mut char_anis_primary: HashMap<String, Vec<(String, String, String)>> = HashMap::new();
    let mut char_anis_default: HashMap<String, Vec<(String, String, String)>> = HashMap::new();
    let mut sep_mesh_blks: HashMap<String, BTreeSet<String>> = HashMap::new();

    let cat_idx = |c: &str| match c {
        "monsters" => 0,
        "npcs" => 1,
        "weapons" => 2,
        _ => 3,
    };
    let blk_ref = |src: &str| -> String {
        if src.is_empty() { return String::new(); }
        let norm = src.replace("\\\\", "/").replace('\\', "/");
        if let Some((_, tail)) = norm.split_once("/Blocks/") {
            format!("Blocks/{tail}")
        } else {
            Path::new(&norm).file_name().and_then(|x| x.to_str()).unwrap_or(&norm).to_string()
        }
    };
    let extract_q = |s: &str, pfx_len: usize| -> String {
        let Some(i) = s[pfx_len..].find('"').map(|x| x + pfx_len) else { return String::new() };
        let Some(j) = s.rfind('"') else { return String::new() };
        if j > i { s[i + 1..j].to_string() } else { String::new() }
    };

    let f = File::open(&am_path)?;
    let mut r = BufReader::with_capacity(4 << 20, f);
    let mut line = String::new();
    let (mut cur_name, mut cur_cont, mut cur_src, mut cur_type) =
        (String::new(), String::new(), String::new(), String::new());

    while r.read_line(&mut line)? > 0 {
        let s = line.trim();
        if let Some(&first) = s.as_bytes().first() {
            if first == b'"' {
                if s.starts_with("\"Name\":") { cur_name = extract_q(s, 7); }
                else if s.starts_with("\"Container\":") { cur_cont = extract_q(s, 12); }
                else if s.starts_with("\"Source\":") { cur_src = extract_q(s, 9); }
                else if s.starts_with("\"Type\":") { cur_type = extract_q(s, 7); }
            } else if first == b'}' && !cur_type.is_empty() {
                let blk = blk_ref(&cur_src);
                match cur_type.as_str() {
                    "TextAsset" | "Sprite" | "Texture2D" | "Font" | "Shader" => {
                        mc.feed(&cur_type, &cur_name, &blk, &cur_cont);
                    }
                    "Animator" if !cur_name.is_empty() => {
                        if let Some((ckey, slot)) = resolve_char_model_key(&cur_name) {
                            let rec = char_new_cands.entry(ckey).or_insert_with(|| {
                                (blk.clone(), cur_cont.clone(), cur_name.clone(), BTreeSet::new(), BTreeSet::new())
                            });
                            if !blk.is_empty() {
                                rec.3.insert(blk.clone());
                                rec.4.insert(blk.clone());
                            }
                            if slot == "model" && cur_name.ends_with("_Model") {
                                if !blk.is_empty() { rec.0 = blk.clone(); }
                                if !cur_cont.is_empty() { rec.1 = cur_cont.clone(); }
                                rec.2 = cur_name.clone();
                            }
                        } else if let Some((cat_k, sub_t, ekey, slot)) = classify_entity_gameobject(&cur_name) {
                            let ci = cat_idx(cat_k);
                            let rec = ent_records[ci].entry(ekey).or_insert_with(|| {
                                (blk.clone(), cur_cont.clone(), cur_name.clone(), BTreeSet::new(), BTreeSet::new(), sub_t, false)
                            });
                            if !blk.is_empty() {
                                rec.3.insert(blk.clone());
                                rec.4.insert(blk.clone());
                            }
                            if slot == "model" && cur_name.ends_with("_Model") {
                                if !blk.is_empty() { rec.0 = blk.clone(); }
                                if !cur_cont.is_empty() { rec.1 = cur_cont.clone(); }
                                rec.2 = cur_name.clone();
                            }
                        }
                    }
                    "Mesh" if cur_name.starts_with("SeparateMesh_") => {
                        if cur_name.starts_with("SeparateMesh_Monster_")
                            || cur_name.starts_with("SeparateMesh_NPC_")
                            || cur_name.starts_with("SeparateMesh_Device_")
                            || cur_name.starts_with("SeparateMesh_Destruction_")
                        {
                            if let Some(cap) = sep_dev_re.captures(&cur_name) {
                                let dkey = cap[1].to_string();
                                let sub_t = if dkey.starts_with("Device_") { "device" } else { "destruction" };
                                let rec = ent_records[3].entry(dkey.clone()).or_insert_with(|| {
                                    (blk.clone(), String::new(), dkey, BTreeSet::new(), BTreeSet::new(), sub_t, true)
                                });
                                if !blk.is_empty() {
                                    rec.3.insert(blk.clone());
                                    rec.4.insert(blk.clone());
                                }
                            }
                            if cur_name.starts_with("SeparateMesh_Monster_") || cur_name.starts_with("SeparateMesh_NPC_") {
                                let rest = &cur_name["SeparateMesh_".len()..];
                                let toks: Vec<&str> = rest.split('_').collect();
                                if toks.len() >= 2 && !blk.is_empty() {
                                    sep_mesh_blks.entry(format!("{}_{}", toks[0], toks[1])).or_default().insert(blk.clone());
                                    if toks.len() >= 3 {
                                        sep_mesh_blks.entry(format!("{}_{}_{}", toks[0], toks[1], toks[2])).or_default().insert(blk.clone());
                                    }
                                }
                            }
                        }
                    }
                    "AnimationClip" if !cur_name.is_empty() => {
                        if cur_name.contains("_Ani_") {
                            if let Some(cap) = rx.ani_char.captures(&cur_name) {
                                if let Some((tk, is_def)) = resolve_char_anim_target(&cap[1]) {
                                    let dst = if is_def { &mut char_anis_default } else { &mut char_anis_primary };
                                    dst.entry(tk).or_default().push((cur_name.clone(), blk.clone(), cur_cont.clone()));
                                }
                            } else if let Some(cap) = rx.ent_ani.captures(&cur_name) {
                                for (ecat, ename) in resolve_entity_anim_targets(&cap[1]) {
                                    ent_anis.entry((cat_idx(ecat), ename)).or_default().push((cur_name.clone(), blk.clone(), cur_cont.clone()));
                                }
                            }
                        } else if let Some(cap) = rx.wengine_ani.captures(&cur_name) {
                            ent_anis.entry((2, cap[1].to_string())).or_default().push((cur_name.clone(), blk.clone(), cur_cont.clone()));
                        }
                    }
                    _ => {}
                }
                cur_name.clear();
                cur_cont.clear();
                cur_src.clear();
                cur_type.clear();
            }
        }
        line.clear();
    }

    let cat_names = ["monsters", "npcs", "weapons", "props"];
    let mut ents_out = Map::new();
    ents_out.insert("version".into(), json!(4));
    for ci in 0..4 {
        let mut bucket = Map::new();
        for (ekey, (pblk, pkey, pname, mblks, blocks, sub_t, _)) in &ent_records[ci] {
            let mut mblks_set = mblks.clone();
            if let Some(sb) = sep_mesh_blks.get(ekey) {
                mblks_set.extend(sb.iter().cloned());
            }
            let mut ablks = BTreeSet::new();
            let mut akeys = Vec::new();
            let mut seen_k = HashSet::new();
            let mut seen_aname = HashSet::new();
            if let Some(list) = ent_anis.get(&(ci, ekey.clone())) {
                for (aname, ablk, akey) in list {
                    seen_aname.insert(aname.clone());
                    if !ablk.is_empty() { ablks.insert(ablk.clone()); }
                    if !akey.is_empty() && seen_k.insert(akey.clone()) { akeys.push(akey.clone()); }
                }
            }
            let mut all_b = blocks.clone();
            all_b.extend(mblks_set.iter().cloned());
            all_b.extend(ablks.iter().cloned());
            let ac = if !seen_aname.is_empty() { seen_aname.len() } else { akeys.len() };
            bucket.insert(
                ekey.clone(),
                json!({
                    "prefab_blk": pblk, "prefab_cab": "", "prefab_key": pkey, "prefab_name": pname,
                    "extra_cabs": [], "mesh_blks": mblks_set.into_iter().collect::<Vec<_>>(),
                    "embedded_meshes": 0, "anim_blks": ablks.into_iter().collect::<Vec<_>>(),
                    "anim_keys": akeys, "anim_count": ac, "blocks": all_b.into_iter().collect::<Vec<_>>(),
                    "subtype": sub_t, "source": "asset_map",
                }),
            );
        }
        ents_out.insert(cat_names[ci].into(), Value::Object(bucket));
    }

    let empty_prio = HashMap::new();
    let empty_order = HashMap::new();
    let mut cache = HashMap::new();
    let (media_dict, sorted_fonts, sorted_shaders, spine_cnt, ui_counts, _) = mc.finalize(
        &[],
        &[],
        None,
        &mut |b| blk_prio_lookup(b, &empty_prio, &empty_order, &mut cache),
    );
    write_json_atomic(&map_dir.join("oz_entities_index.json"), &Value::Object(ents_out))?;
    write_json_atomic(&map_dir.join("oz_media_index.json"), &media_dict)?;
    write_json_atomic(&map_dir.join("shaders_index_auto.json"), &json!({"blocks": sorted_shaders}))?;
    let fonts_p = map_dir.join("fonts_index_auto.json");
    if !sorted_fonts.is_empty() && !fonts_p.is_file() {
        write_json_atomic(&fonts_p, &json!({"blocks": sorted_fonts}))?;
    }

    // Upgrade oz_characters_index.json non-destructively
    let oz_chars_p = map_dir.join("oz_characters_index.json");
    if oz_chars_p.is_file() {
        if let Ok(raw) = fs::read_to_string(&oz_chars_p) {
            if let Ok(Value::Object(mut oz_data)) = serde_json::from_str::<Value>(&raw) {
                let gather_clips = |ckey: &str| -> (Vec<String>, Vec<String>) {
                    let mut seen_act = HashSet::new();
                    let mut ablks = Vec::new();
                    let mut ab_set = HashSet::new();
                    let mut akeys = Vec::new();
                    let mut ak_set = HashSet::new();
                    let mut cands_keys = vec![ckey.to_string()];
                    let us = us_strip_re.replace(ckey, "${1}${2}${3}").to_string();
                    if us != ckey { cands_keys.push(us); }
                    if let Some(rest) = ckey.strip_prefix("Avatar_Bangboo_") {
                        cands_keys.push(format!("Bangboo_{rest}"));
                    }
                    let mut push_from = |src: &HashMap<String, Vec<(String, String, String)>>, key: &str| {
                        if let Some(list) = src.get(key) {
                            for (aname, ablk, akey) in list {
                                let act = aname.split_once("_Ani_").map(|x| x.1).unwrap_or(aname).to_lowercase();
                                if !seen_act.insert(act) { continue; }
                                if !ablk.is_empty() && ab_set.insert(ablk.clone()) { ablks.push(ablk.clone()); }
                                if !akey.is_empty() && ak_set.insert(akey.clone()) { akeys.push(akey.clone()); }
                            }
                        }
                    };
                    for src in [&char_anis_primary, &char_anis_default] {
                        for ck in &cands_keys { push_from(src, ck); }
                    }
                    if ckey.contains("Remielle") {
                        for src in [&char_anis_primary, &char_anis_default] {
                            push_from(src, "Avatar_Female_Size02_Remielle");
                        }
                    }
                    (ablks, akeys)
                };

                if let Some(Value::Object(chars)) = oz_data.get_mut("characters") {
                    let stale: Vec<String> = chars
                        .iter()
                        .filter(|(_, v)| v.get("source").and_then(Value::as_str) == Some("asset_map"))
                        .map(|(k, _)| k.clone())
                        .collect();
                    for k in stale { chars.remove(&k); }
                    let existing_keys: Vec<String> = chars.keys().cloned().collect();
                    for ck in existing_keys {
                        let Some(entry) = chars.get_mut(&ck).and_then(Value::as_object_mut) else { continue };
                        let pcab = entry.get("prefab_cab").and_then(Value::as_str).unwrap_or("");
                        let ecabs_empty = entry.get("extra_cabs").and_then(Value::as_array).map(|a| a.is_empty()).unwrap_or(true);
                        let emb0 = entry.get("embedded_meshes").and_then(Value::as_i64).unwrap_or(0) == 0;
                        let pname = entry.get("prefab_name").and_then(Value::as_str).unwrap_or("");
                        let pblk = entry.get("prefab_blk").and_then(Value::as_str).unwrap_or("");
                        let mblks_eq = entry.get("mesh_blks").and_then(Value::as_array)
                            .map(|a| {
                                let want: Vec<&str> = if !pblk.is_empty() { vec![pblk] } else { vec![] };
                                let got: Vec<&str> = a.iter().filter_map(Value::as_str).collect();
                                got == want
                            })
                            .unwrap_or(false);
                        if !pcab.is_empty() && ecabs_empty && emb0 && !pname.ends_with("_Model") && mblks_eq {
                            entry.insert("mesh_blks".into(), json!([]));
                        }
                        let (ablks, akeys) = gather_clips(&ck);
                        let cur_ak_len = entry.get("anim_keys").and_then(Value::as_array).map(|a| a.len()).unwrap_or(0);
                        if !akeys.is_empty() && akeys.len() > cur_ak_len {
                            let mut ex_b: Vec<String> = entry.get("anim_blks").and_then(Value::as_array)
                                .map(|a| a.iter().filter_map(|v| v.as_str().map(str::to_string)).collect()).unwrap_or_default();
                            let mut ex_bs: HashSet<String> = ex_b.iter().cloned().collect();
                            for b in ablks { if ex_bs.insert(b.clone()) { ex_b.push(b); } }
                            let mut ex_k: Vec<String> = entry.get("anim_keys").and_then(Value::as_array)
                                .map(|a| a.iter().filter_map(|v| v.as_str().map(str::to_string)).collect()).unwrap_or_default();
                            let mut ex_ks: HashSet<String> = ex_k.iter().cloned().collect();
                            for k in akeys { if ex_ks.insert(k.clone()) { ex_k.push(k); } }
                            entry.insert("anim_blks".into(), json!(ex_b));
                            entry.insert("anim_keys".into(), json!(ex_k));
                        }
                    }
                    let mut existing_by_norm: HashMap<String, String> = HashMap::new();
                    for k in chars.keys() {
                        let kl = k.to_lowercase();
                        existing_by_norm.insert(kl.clone(), k.clone());
                        existing_by_norm.insert(kl.replace('_', ""), k.clone());
                        if let Some(rest) = kl.strip_prefix("avatar_bangboo_") {
                            existing_by_norm.insert(format!("bangboo_{rest}"), k.clone());
                        }
                    }
                    for (nkey, (pblk, pkey, pname, mblks, blocks)) in char_new_cands {
                        let nlow = nkey.to_lowercase();
                        let alt_b = nlow.strip_prefix("avatar_bangboo_").map(|r| format!("bangboo_{r}")).unwrap_or_else(|| nlow.clone());
                        let hit = existing_by_norm.get(&nlow)
                            .or_else(|| existing_by_norm.get(&nlow.replace('_', "")))
                            .or_else(|| existing_by_norm.get(&alt_b))
                            .cloned();
                        if let Some(hk) = hit {
                            if let Some(ex) = chars.get_mut(&hk).and_then(Value::as_object_mut) {
                                let empty_mb = ex.get("mesh_blks").and_then(Value::as_array).map(|a| a.is_empty()).unwrap_or(true);
                                let pn_eff = ex.get("prefab_name").and_then(Value::as_str).unwrap_or(&pname);
                                if !mblks.is_empty() && empty_mb && pn_eff.ends_with("_Model") {
                                    ex.insert("mesh_blks".into(), json!(mblks.into_iter().collect::<Vec<_>>()));
                                }
                            }
                            continue;
                        }
                        let (ablks, akeys) = gather_clips(&nkey);
                        let mut all_b = blocks;
                        all_b.extend(ablks.iter().cloned());
                        chars.insert(nkey.clone(), json!({
                            "prefab_blk": pblk, "prefab_cab": "", "prefab_key": pkey, "prefab_name": pname,
                            "extra_cabs": [], "mesh_blks": mblks.into_iter().collect::<Vec<_>>(),
                            "embedded_meshes": 0, "anim_blks": ablks, "anim_keys": akeys,
                            "blocks": all_b.into_iter().collect::<Vec<_>>(), "source": "asset_map",
                        }));
                        existing_by_norm.insert(nlow.clone(), nkey.clone());
                        existing_by_norm.insert(nlow.replace('_', ""), nkey);
                    }
                    oz_data.insert("version".into(), json!(4));
                    write_json_atomic(&oz_chars_p, &Value::Object(oz_data))?;
                }
            }
        }
    }

    let _ = crate::games::zzz::oz_validate::validate_and_repair_indexes(
        &crate::games::zzz::oz_validate::ValidateOptions {
            map_dir: map_dir.to_path_buf(),
            game_root: None,
            files_root: None,
            blk_dirs: Vec::new(),
            cab_bin: None,
            target_base_win: None,
            sections_index_file: None,
            fix: true,
            allow_scan: false,
        },
    );

    let rep_ents = fs::read_to_string(&map_dir.join("oz_entities_index.json"))
        .ok()
        .and_then(|s| serde_json::from_str::<Value>(&s).ok());
    let cnt = |cat: &str| {
        rep_ents.as_ref().and_then(|d| d.get(cat)).and_then(Value::as_object).map(|m| m.len()).unwrap_or(0)
    };
    Ok(json!({
        "monsters": cnt("monsters"),
        "npcs": cnt("npcs"),
        "weapons": cnt("weapons"),
        "props": cnt("props"),
        "spine": spine_cnt,
        "ui_sprite_packs": ui_counts,
        "shaders": sorted_shaders.len(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn merges_jsonl_and_builds_oz_v5_indexes_and_cab_map() {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(format!("og_oz_idx_{nanos}"));
        fs::create_dir_all(&dir).unwrap();

        let old_p = dir.join("old.jsonl");
        let shard_p = dir.join("shard.jsonl");
        let merged_p = dir.join("merged.jsonl");
        fs::write(
            &old_p,
            "{\"k\":\"cab\",\"blk\":\"Blocks/keep.blk\",\"cab\":\"CAB-1\",\"off\":0,\"meshes\":1,\"deps\":[]}\n\
             {\"k\":\"cab\",\"blk\":\"Blocks/drop.blk\",\"cab\":\"CAB-9\",\"off\":0,\"meshes\":0,\"deps\":[]}\n",
        )
        .unwrap();
        let sec_hash = xxh64(b"assets/napresources/napstreaming/testmap/prefab/sec_01.prefab", 0);
        let mesh_hash = xxh64(b"assets/discretemeshassets/avatar_female_size02_anbi_model/anbi_body.mesh", 0);
        fs::write(
            &shard_p,
            format!(
                "{{\"k\":\"cab\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"off\":16,\"meshes\":2,\"deps\":[\"CAB-1\"]}}\n\
                 {{\"k\":\"ab\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"key\":\"k1\",\"type\":\"GameObject\",\"name\":\"Avatar_Female_Size02_Anbi\"}}\n\
                 {{\"k\":\"lod\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"go\":\"Body_LOD0\",\"mesh_path\":\"Assets/DiscreteMeshAssets/Avatar_Female_Size02_Anbi_Model/Anbi_Body.mesh\"}}\n\
                 {{\"k\":\"ab\",\"blk\":\"Blocks/keep.blk\",\"cab\":\"CAB-1\",\"key\":\"{mesh_hash}\",\"type\":\"Mesh\",\"name\":\"Anbi_Body\"}}\n\
                 {{\"k\":\"ab\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"key\":\"a1\",\"type\":\"AnimationClip\",\"name\":\"Avatar_Female_Size02_Anbi_Ani_Idle\"}}\n\
                 {{\"k\":\"ab\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"key\":\"sp1\",\"type\":\"TextAsset\",\"name\":\"Hero.skel.bytes\"}}\n\
                 {{\"k\":\"ab\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"key\":\"sp2\",\"type\":\"Sprite\",\"name\":\"IconRoleCircle01\"}}\n\
                 {{\"k\":\"ab\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"key\":\"{sec_hash}\",\"type\":\"GameObject\",\"name\":\"Sec_01\"}}\n\
                 {{\"k\":\"scene\",\"blk\":\"Blocks/keep.blk\",\"cab\":\"BuildPlayer-TestMap\"}}\n\
                 {{\"k\":\"scene\",\"blk\":\"Blocks/new.blk\",\"cab\":\"BuildPlayer-TestMap_Streaming\"}}\n\
                 {{\"k\":\"stream\",\"blk\":\"Blocks/new.blk\",\"cab\":\"CAB-2\",\"map\":\"TestMap\",\"size\":10,\"sectors\":[\"Sec_01\",\"Sec_01_HLOD\"]}}\n\
                 {{\"k\":\"font\",\"blk\":\"Blocks/keep.blk\"}}\n\
                 {{\"k\":\"shader\",\"blk\":\"Blocks/new.blk\"}}\n"
            ),
        )
        .unwrap();

        let keep: HashSet<String> = ["blocks/keep.blk".to_string()].into_iter().collect();
        let ms = merge_incremental_oz_jsonl(&old_p, &[shard_p], &keep, &merged_p).unwrap();
        assert_eq!(ms.kept_old, 1);
        assert_eq!(ms.appended_new, 13);

        let out_dir = dir.join("out");
        let cab_out = dir.join("ZZZ.bin");
        let sum = build_oz_indexes_from_jsonl(&OzIndexBuildOptions {
            jsonl_paths: vec![merged_p],
            out_dir: out_dir.clone(),
            cab_out: Some(cab_out.clone()),
            cab_base_win: Some("C:\\Game\\Blocks".to_string()),
            ..Default::default()
        })
        .unwrap();
        assert_eq!(sum.characters, 1);
        assert_eq!(sum.maps, 1);
        assert_eq!(sum.spine, 1);
        assert_eq!(sum.fonts, 1);
        assert_eq!(sum.shaders, 1);
        assert_eq!(sum.cabs, 2);
        assert!(cab_out.is_file());

        let maps_doc: Value = serde_json::from_slice(&fs::read(out_dir.join("oz_maps_index.json")).unwrap()).unwrap();
        assert_eq!(maps_doc["maps"]["TestMap"]["streaming"]["resolved_count"], 1);
        assert_eq!(maps_doc["maps"]["TestMap"]["extra_scenes"].as_array().unwrap().len(), 1);
        let _ = fs::remove_dir_all(&dir);
    }
}
