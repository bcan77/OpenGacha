//! Native parallel Rust HSR Asset Map builder (`opengacha-rs --game hsr build-asset-map`).
//!
//! Full Schema v2 parity with `openhkrpg/indexer.py`:
//! - Classifies `Characters`, `Monsters`, `NPCs`, `Props`, `Stages`, `Effects`, `Story`, `UI`, `Audio`, `Other`
//! - Applies `has_mesh` demotion rules so animation/data-only folders stay out of 3D categories
//! - Organizes `Stages` into curated world folders (`chapter00`–`chapter05`) with natural zone sorting
//! - Precomputes `player_body_types`, `emotion_blocks`, and `common_anim_blocks` so Python never
//!   re-scans 250 MB+ `hsr_index.jsonl` files at export time
//! - Supports both direct `.block` scanning (`--write-jsonl`, `--progress`) and `--from-jsonl`
//!   re-aggregation using Windows-safe `crate::atomic_replace_file`.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use rayon::prelude::*;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::bundle::parse_any_bundle;
use crate::game::GameProfile;
use crate::games::hsr::discover_hsr_layout;
use crate::unity::{
    class_id_name, SerializedFile, UnityAnimator, UnityAssetBundle, UnityGameObject,
};
use crate::{atomic_replace_file, OgError, Result};

pub const HSR_MAP_SCHEMA_VERSION: u32 = 3;

const ASSET_EXTS: [&str; 5] = ["block", "asb", "blk", "unity3d", "bundle"];
const AUDIO_EXTS: [&str; 2] = ["pck", "bnk"];

fn friendly_sprite_pack_label(folder: &str) -> String {
    match folder {
        "ui" => "UI Elements & Icons".to_string(),
        "quest" => "Quest & Mission Art".to_string(),
        "mappics" => "Map & Minimap Pics".to_string(),
        "itemicon" => "Item Icons".to_string(),
        "itemfigures" => "Item Figures".to_string(),
        "skillicons" => "Character Skill Icons".to_string(),
        "rogue" => "Simulated Universe UI".to_string(),
        "tutorialpic" => "Tutorial Illustrations".to_string(),
        "bufficon" => "Buff & Status Icons".to_string(),
        "drawcardpic" => "Warp / Splash Art".to_string(),
        "pictalkcg" => "Story CG & Cutscene Art".to_string(),
        "avatarroundicon" => "Character Round Portraits".to_string(),
        "avatariconteam" => "Character Team Portraits".to_string(),
        "avataricon" => "Character Portraits".to_string(),
        "avatarshopicon" => "Character Shop Portraits".to_string(),
        "monsterfigure" => "Enemy & Boss Figures".to_string(),
        "mostericon" => "Enemy Icons".to_string(),
        "monsterroundicon" => "Enemy Round Icons".to_string(),
        "monstermiddleicon" => "Enemy Medium Icons".to_string(),
        "emoji" => "Chat Stickers & Emojis".to_string(),
        "battle" => "Combat HUD & Icons".to_string(),
        "chronicle" => "Travel Log & Events".to_string(),
        "gridfight" => "Event Minigame Art".to_string(),
        "trialrole" => "Trial Character Art".to_string(),
        "tarotbook" => "Tarot & Lore Cards".to_string(),
        "travelbrochure" => "Travel Brochure Art".to_string(),
        "tabicon" => "Menu Tab Icons".to_string(),
        "mission" => "Mission Icons".to_string(),
        "collaboration" => "Collaboration Art".to_string(),
        _ => clean_token(folder),
    }
}

fn known_char_name(id: &str) -> Option<&'static str> {
    match id {
        "blackswan" => Some("Black Swan"),
        "danheng" => Some("Dan Heng"),
        "danhengil" => Some("Dan Heng • Imbibitor Lunae"),
        "danhengpt" => Some("Dan Heng • Permansor Terrae"),
        "fuxuan" => Some("Fu Xuan"),
        "jingliu" => Some("Jingliu"),
        "jingyuan" => Some("Jing Yuan"),
        "silverwolf" => Some("Silver Wolf"),
        "march7th" => Some("March 7th"),
        "drratio" | "dr_ratio" => Some("Dr. Ratio"),
        "qingque" => Some("Qingque"),
        "tingyun" => Some("Tingyun"),
        "yukong" => Some("Yukong"),
        "ruanmei" => Some("Ruan Mei"),
        "playerboy" => Some("Trailblazer (Caelus)"),
        "playergirl" => Some("Trailblazer (Stelle)"),
        "topaz" => Some("Topaz & Numby"),
        "theherta" => Some("The Herta"),
        "aventurinew" => Some("Aventurine (Alt)"),
        "cyrenenpc" => Some("Cyrene (NPC)"),
        _ => None,
    }
}

fn world_info(ch: &str) -> Option<(&'static str, &'static str, u32)> {
    match ch {
        "chapter00" => Some(("Herta Space Station & Astral Express", "n", 0)),
        "chapter01" => Some(("Jarilo-VI (Belobog)", "m", 1)),
        "chapter02" => Some(("The Xianzhou Luofu", "x", 2)),
        "chapter03" => Some(("Penacony", "p", 3)),
        "chapter04" => Some(("Amphoreus", "a", 4)),
        "chapter05" => Some(("Planarcadia", "b", 5)),
        "chapterta" => Some(("Tech & Test Stages", "", 90)),
        "common" => Some(("Shared & Boss Arenas", "", 91)),
        _ => None,
    }
}

fn stage_kind_order(kind: &str) -> u32 {
    match kind {
        "hub" => 0,
        "zone" => 1,
        "landmark" => 2,
        "combat" => 3,
        "kit" => 4,
        "test" => 5,
        _ => 9,
    }
}

fn chapter_landmarks(ch: &str) -> &'static [&'static str] {
    match ch {
        "chapter00" => &[
            "barcarriage",
            "traincarriage",
            "parlorcarriage",
            "station",
            "roguelobby",
        ],
        "chapter01" => &[
            "square",
            "undercity",
            "hotel",
            "museum",
            "boxingring",
            "machinehouse",
            "cinema",
            "snowfield",
            "station",
        ],
        "chapter02" => &[
            "suigarden",
            "wharf",
            "jianmu",
            "sichen",
            "alabastrum",
            "sanctum",
            "backalley",
        ],
        "chapter03" => &[
            "operahouse",
            "shoppingstreet",
            "hotel",
            "cinema",
            "dreamedge",
            "exilecolony",
            "clock",
            "downtown",
        ],
        "chapter05" => &["school", "lilong", "hotel"],
        _ => &[],
    }
}

fn known_hsr_zone(ch: &str, zone_id: &str) -> Option<(&'static str, &'static str)> {
    match (ch, zone_id) {
        // Chapter 00 — Herta Space Station & Astral Express
        ("chapter00", "barcarriage") => Some(("Astral Express — Parlor & Party Car", "hub")),
        ("chapter00", "traincarriage") => Some(("Astral Express — Passenger Car", "hub")),
        ("chapter00", "parlorcarriage") => Some(("Astral Express — Parlor Car", "hub")),
        ("chapter00", "station") => Some(("Master Control Zone", "hub")),
        ("chapter00", "roguelobby") => Some(("Simulated Universe Lobby", "hub")),
        ("chapter00", "n1") => Some(("Base Zone Corridor (N1)", "zone")),
        ("chapter00", "n101") => Some(("Base Zone (N101)", "zone")),
        ("chapter00", "n201") => Some(("Storage Zone (N201)", "zone")),
        ("chapter00", "n301") => Some(("Supply Zone (N301)", "zone")),
        ("chapter00", "n4") => Some(("Seclusion Zone — Control Room (N4)", "zone")),
        ("chapter00", "n401") => Some(("Seclusion Zone (N401)", "zone")),
        // Chapter 01 — Jarilo-VI (Belobog)
        ("chapter01", "square") => Some(("Administrative District", "hub")),
        ("chapter01", "undercity") => Some(("Boulder Town", "hub")),
        ("chapter01", "hotel") => Some(("Goethe Hotel", "landmark")),
        ("chapter01", "museum") => Some(("Belobog History & Culture Museum", "landmark")),
        ("chapter01", "boxingring") => Some(("Fight Club", "landmark")),
        ("chapter01", "machinehouse") => Some(("Svarog's Base (Machine House)", "landmark")),
        ("chapter01", "cinema") => Some(("Belobog Theater", "landmark")),
        ("chapter01", "station") => Some(("Belobog Tram Station", "landmark")),
        ("chapter01", "snowfield") => Some(("Outlying Snow Plains", "zone")),
        ("chapter01", "m01") => Some(("Jarilo-VI Zone M01", "zone")),
        ("chapter01", "m02") => Some(("Jarilo-VI Battle Area (M02)", "combat")),
        ("chapter01", "m1") => Some(("Outlying Snow Plains (M1)", "zone")),
        ("chapter01", "m101") => Some(("Outlying Snow Plains (M101)", "zone")),
        ("chapter01", "m2") => Some(("Backwater Bridge (M2)", "zone")),
        ("chapter01", "m201") => Some(("Backwater Pass (M201)", "zone")),
        ("chapter01", "m202") => Some(("Corridor of Fading Echoes (M202)", "zone")),
        ("chapter01", "m203") => Some(("Everwinter Hill (M203)", "zone")),
        ("chapter01", "m3") => Some(("Great Mine Tunnel (M3)", "zone")),
        ("chapter01", "m301") => Some(("Great Mine (M301)", "zone")),
        ("chapter01", "m302") => Some(("Rivet Town (M302)", "zone")),
        ("chapter01", "m303") => Some(("Robot Settlement (M303)", "zone")),
        ("chapter01", "m304") => Some(("Pillars of Creation (M304)", "zone")),
        ("chapter01", "m305") => Some(("Old Weapon Testing Ground (M305)", "zone")),
        // Chapter 02 — The Xianzhou Luofu
        ("chapter02", "x01") => Some(("Central Starskiff Haven (X01)", "hub")),
        ("chapter02", "x02") => Some(("Exalting Sanctum & Aurum Alley (X02)", "hub")),
        ("chapter02", "x03") => Some(("Scalegorge Boss Arena (X03)", "combat")),
        ("chapter02", "suigarden") => Some(("Fyxestroll Garden", "zone")),
        ("chapter02", "wharf") => Some(("Cloudford Wharf", "landmark")),
        ("chapter02", "jianmu") => Some(("Ambrosial Arbor (JianMu)", "landmark")),
        ("chapter02", "sichen") => Some(("Alchemy Commission — Sichen", "landmark")),
        ("chapter02", "alabastrum") => Some(("Alabastrum Hall", "landmark")),
        ("chapter02", "x101") => Some(("Cloudford (X101)", "zone")),
        ("chapter02", "x102") => Some(("Stargazer Navalia (X102)", "zone")),
        ("chapter02", "x201") => Some(("Divination Commission (X201)", "zone")),
        ("chapter02", "x202") => Some(("Artisanship Commission (X202)", "zone")),
        ("chapter02", "x301") => Some(("Alchemy Commission (X301)", "zone")),
        ("chapter02", "x302") => Some(("Scalegorge Waterscape (X302)", "zone")),
        ("chapter02", "x303") => Some(("Fyxestroll Garden — Maze (X303)", "zone")),
        ("chapter02", "x401") => Some(("The Shackling Prison (X401)", "zone")),
        ("chapter02", "x402") => Some(("The Skysplitter (X402)", "zone")),
        ("chapter02", "x403") => Some(("Luminary Wardance Arena (X403)", "combat")),
        // Chapter 03 — Penacony
        ("chapter03", "p00a") => Some(("The Reverie — Reality Lobby (P00A)", "hub")),
        ("chapter03", "p00b") => Some(("The Reverie — Reality (P00B)", "hub")),
        ("chapter03", "p01") => Some(("Golden Hour (P01)", "hub")),
        ("chapter03", "p03") => Some(("Dreamflux Reef (P03)", "hub")),
        ("chapter03", "p06") => Some(("Paperfold University College (P06)", "hub")),
        ("chapter03", "p07") => Some(("Penacony Zone P07", "zone")),
        ("chapter03", "p08") => Some(("Penacony Zone P08", "zone")),
        ("chapter03", "p101") => Some(("The Reverie — Dreamscape (P101)", "zone")),
        ("chapter03", "p102") => Some(("Clock Studios Theme Park (P102)", "zone")),
        ("chapter03", "p103") => Some(("Dream's Edge (P103)", "zone")),
        ("chapter03", "p201") => Some(("A Child's Dream (P201)", "zone")),
        ("chapter03", "p202") => Some(("Dewlight Pavilion (P202)", "zone")),
        ("chapter03", "p301") => Some(("SoulGlad Scorchsand Audition Venue (P301)", "zone")),
        ("chapter03", "p302") => Some(("Penacony Grand Theater (P302)", "zone")),
        ("chapter03", "p401") => Some(("The Radiant Feldspar (P401)", "hub")),
        ("chapter03", "operahouse") => Some(("Penacony Grand Theater — Stage", "landmark")),
        ("chapter03", "shoppingstreet") => Some(("Golden Hour — Shopping Street", "landmark")),
        ("chapter03", "hotel") => Some(("The Reverie Hotel (Shared)", "landmark")),
        ("chapter03", "cinema") => Some(("Clock Studios Cinema", "landmark")),
        ("chapter03", "dreamedge") => Some(("Dream's Edge — Skyline", "landmark")),
        ("chapter03", "exilecolony") => Some(("Dreamflux Reef — Colony Track", "landmark")),
        ("chapter03", "clock") => Some(("Clockie Plaza Landmarks", "landmark")),
        ("chapter03", "downtown") => Some(("Penacony Downtown", "landmark")),
        // Chapter 04 — Amphoreus
        ("chapter04", "a00") => Some(("Vortex of Genesis (A00)", "hub")),
        ("chapter04", "a01") => Some(("Okhema — Eternal Holy City (A01)", "hub")),
        ("chapter04", "a02") => Some(("Okhema — Marmoreal Palace (A02)", "hub")),
        ("chapter04", "a04") => Some(("Amphoreus Sanctuary (A04)", "hub")),
        ("chapter04", "a05") => Some(("Aedes Elysiae / Grove Hub (A05)", "hub")),
        ("chapter04", "a06") => Some(("Amphoreus Outpost (A06)", "hub")),
        ("chapter04", "a204") => Some(("Amphoreus Boss Arena (A204)", "combat")),
        // Chapter 05 — Planarcadia
        ("chapter05", "b01") => Some(("Planarcadia Hub (B01)", "hub")),
        ("chapter05", "b02") => Some(("Planarcadia District (B02)", "hub")),
        ("chapter05", "b21") => Some(("Planarcadia Plaza (B21)", "hub")),
        ("chapter05", "b51") => Some(("Planarcadia Racing Circuit (B51)", "hub")),
        ("chapter05", "b52") => Some(("Planarcadia District (B52)", "hub")),
        ("chapter05", "school") => Some(("Planarcadia Academy", "landmark")),
        ("chapter05", "lilong") => Some(("Planarcadia Lilong Alley", "landmark")),
        ("chapter05", "hotel") => Some(("Planarcadia Hotel", "landmark")),
        _ => None,
    }
}

fn stage_zone_code_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"(?i)(?:^|_)(n\d{1,3}|m\d{1,3}|x\d{2,3}|p\d{2,3}[a-z]?|a\d{2,3}|b\d{2,3})(?:_|$)")
            .unwrap()
    })
}

fn avatar_variant_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^avatar_(\d+)").unwrap())
}

fn player_prefab_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)^player_([a-z]+)_([a-z0-9_]+)_([a-z0-9]+)$").unwrap())
}

fn world_token_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^w\d+$").unwrap())
}

fn py_stem(path_str: &str) -> &str {
    let base = path_str.rsplit('/').next().unwrap_or(path_str);
    if let Some(dot) = base.rfind('.') {
        if dot > 0 {
            return &base[..dot];
        }
    }
    base
}

fn py_title_word(word: &str) -> String {
    let mut out = String::with_capacity(word.len());
    let mut prev_alpha = false;
    for ch in word.chars() {
        if ch.is_alphabetic() {
            if !prev_alpha {
                for up in ch.to_uppercase() {
                    out.push(up);
                }
            } else {
                for lo in ch.to_lowercase() {
                    out.push(lo);
                }
            }
            prev_alpha = true;
        } else {
            out.push(ch);
            prev_alpha = false;
        }
    }
    out
}

pub fn clean_token(tok: &str) -> String {
    let low = tok.to_lowercase().replace('-', "_");
    let low = low.trim();
    if low.is_empty() {
        return String::new();
    }
    if let Some(name) = known_char_name(low) {
        return name.to_string();
    }
    let w_re = world_token_regex();
    let words: Vec<String> = low
        .replace('_', " ")
        .split_whitespace()
        .map(|w| {
            if w_re.is_match(w) {
                w.to_ascii_uppercase()
            } else {
                py_title_word(w)
            }
        })
        .collect();
    if words.is_empty() {
        tok.to_string()
    } else {
        words.join(" ")
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum NatPart {
    Num(u64),
    Text(String),
}

impl PartialOrd for NatPart {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for NatPart {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        match (self, other) {
            (NatPart::Num(a), NatPart::Num(b)) => a.cmp(b),
            (NatPart::Text(a), NatPart::Text(b)) => a.cmp(b),
            (NatPart::Num(_), NatPart::Text(_)) => std::cmp::Ordering::Less,
            (NatPart::Text(_), NatPart::Num(_)) => std::cmp::Ordering::Greater,
        }
    }
}

fn natural_sort_key(text: &str) -> Vec<NatPart> {
    let mut parts = Vec::new();
    let low = text.to_lowercase();
    let mut cur_digits = String::new();
    let mut cur_text = String::new();
    for ch in low.chars() {
        if ch.is_ascii_digit() {
            if !cur_text.is_empty() {
                parts.push(NatPart::Text(std::mem::take(&mut cur_text)));
            }
            cur_digits.push(ch);
        } else {
            if !cur_digits.is_empty() {
                let n = cur_digits.parse::<u64>().unwrap_or(0);
                cur_digits.clear();
                parts.push(NatPart::Num(n));
            }
            cur_text.push(ch);
        }
    }
    if !cur_digits.is_empty() {
        parts.push(NatPart::Num(cur_digits.parse::<u64>().unwrap_or(0)));
    }
    if !cur_text.is_empty() {
        parts.push(NatPart::Text(cur_text));
    }
    parts
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct HsrStageMeta {
    pub world_id: String,
    pub world_label: String,
    pub world_order: u32,
    pub zone_id: String,
    pub map_kind: String,
    pub curated: bool,
    pub filter: String,
}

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
    #[serde(flatten, skip_serializing_if = "Option::is_none")]
    pub stage_meta: Option<HsrStageMeta>,
}

#[derive(Debug, Clone, Serialize)]
pub struct HsrAssetMap {
    pub game: &'static str,
    pub schema_version: u32,
    pub game_root: String,
    pub asb_dir: String,
    pub built_at: String,
    pub elapsed_s: f64,
    pub blocks_indexed: usize,
    pub failed_chunks: usize,
    pub failed_blocks: usize,
    pub total_cabs: usize,
    pub total_assets: usize,
    pub category_counts: BTreeMap<String, usize>,
    pub type_counts: BTreeMap<String, usize>,
    pub player_body_types: BTreeMap<String, String>,
    pub emotion_blocks: BTreeMap<String, Vec<String>>,
    pub common_anim_blocks: BTreeMap<String, Vec<String>>,
    pub portrait_icon_blocks: BTreeMap<String, String>,
    pub entries: Vec<HsrMapEntry>,
}

fn classify_stage_path(
    n: &str,
    parts: &[&str],
) -> (&'static str, String, String, Option<HsrStageMeta>) {
    if n.starts_with("assets/asbres/level/") {
        let sub = parts.get(3).copied().unwrap_or("");
        let label = if !sub.is_empty() {
            format!("Level Data • {}", clean_token(sub))
        } else {
            "Level Data".to_string()
        };
        let key = format!("level/{sub}").trim_matches('/').to_string();
        return ("Other", key, label, None);
    }

    let sub = parts.get(3).copied().unwrap_or("");
    if sub == "activityprop" && parts.len() >= 5 {
        let prop_tok = parts[4];
        let clean_prop = prop_tok.strip_prefix("activityprop_").unwrap_or(prop_tok);
        return (
            "Props",
            format!("assets/asbres/stages/activityprop/{prop_tok}"),
            format!("Activity • {}", clean_token(clean_prop)),
            None,
        );
    }
    if sub == "scenelights" {
        return (
            "Other",
            "stage_data/scenelights".to_string(),
            "Stage Data • Scene Lights".to_string(),
            None,
        );
    }
    if sub == "bakedshadowmaps" {
        return (
            "Other",
            "stage_data/bakedshadowmaps".to_string(),
            "Stage Data • Baked Shadow Maps".to_string(),
            None,
        );
    }

    let ch = if sub == "originalrespos" && parts.len() >= 5 {
        let c = parts[4];
        if c == "interactiveprop" {
            if parts.len() >= 7 {
                return (
                    "Props",
                    parts[..7].join("/"),
                    format!("{} • {}", clean_token(parts[5]), clean_token(parts[6])),
                    None,
                );
            }
            if parts.len() >= 6 {
                return (
                    "Props",
                    parts[..6].join("/"),
                    clean_token(py_stem(parts[5])),
                    None,
                );
            }
            return (
                "Props",
                "assets/asbres/stages/originalrespos/interactiveprop".to_string(),
                "Interactive Props".to_string(),
                None,
            );
        }
        if c == "cutsceneprop" {
            if parts.len() >= 7 {
                return (
                    "Props",
                    parts[..7].join("/"),
                    format!("Cutscene • {}", clean_token(parts[6])),
                    None,
                );
            }
            if parts.len() >= 6 {
                return (
                    "Props",
                    parts[..6].join("/"),
                    format!("Cutscene • {}", clean_token(py_stem(parts[5]))),
                    None,
                );
            }
            return (
                "Props",
                "assets/asbres/stages/originalrespos/cutsceneprop".to_string(),
                "Cutscene Props".to_string(),
                None,
            );
        }
        if world_info(c).is_none() {
            return (
                "Other",
                format!("stage_data/{c}"),
                format!("Stage Data • {}", clean_token(c)),
                None,
            );
        }
        c
    } else if sub == "outputs" && parts.len() >= 5 {
        let c = parts[4];
        let out_sub = parts.get(5).copied().unwrap_or("");
        if out_sub != "polymers" || world_info(c).is_none() {
            let tok = if !out_sub.is_empty() { out_sub } else { c };
            return (
                "Other",
                format!("stage_data/{tok}"),
                format!("Stage Data • {}", clean_token(tok)),
                None,
            );
        }
        c
    } else {
        let key = format!("stage_data/{sub}").trim_matches('/').to_string();
        let label = if !sub.is_empty() {
            format!("Stage Data • {}", clean_token(sub))
        } else {
            "Stage Data".to_string()
        };
        return ("Other", key, label, None);
    };

    let (world_label, ch_letter, world_order) = world_info(ch).unwrap();
    let stem = py_stem(parts.last().copied().unwrap_or("")).to_lowercase();
    let mut zone_id = String::new();
    if !ch_letter.is_empty() {
        for cap in stage_zone_code_regex().captures_iter(&stem) {
            if let Some(m) = cap.get(1) {
                let cand = m.as_str().to_lowercase();
                if cand.starts_with(ch_letter) {
                    zone_id = cand;
                    break;
                }
            }
        }
    }
    if zone_id.is_empty() {
        for lm in chapter_landmarks(ch) {
            if stem.contains(lm) {
                zone_id = (*lm).to_string();
                break;
            }
        }
    }

    if !zone_id.is_empty() {
        let (disp, map_kind) = if let Some((d, k)) = known_hsr_zone(ch, &zone_id) {
            (d.to_string(), k.to_string())
        } else {
            let world_short = world_label
                .split(" — ")
                .next()
                .unwrap_or(world_label)
                .split(" (")
                .next()
                .unwrap_or(world_label);
            (
                format!("{world_short} Zone {}", zone_id.to_ascii_uppercase()),
                "zone".to_string(),
            )
        };
        let meta = HsrStageMeta {
            world_id: ch.to_string(),
            world_label: world_label.to_string(),
            world_order,
            zone_id: zone_id.clone(),
            map_kind,
            curated: ch != "chapterta" && ch != "common",
            filter: zone_id.clone(),
        };
        return (
            "Stages",
            format!("assets/asbres/stages/{ch}/{zone_id}"),
            disp,
            Some(meta),
        );
    }

    let (disp, map_kind) = if ch == "chapterta" {
        ("Tech & Test Stage Assets".to_string(), "test".to_string())
    } else if ch == "common" {
        ("Shared Stage Assets".to_string(), "kit".to_string())
    } else {
        (
            format!("{world_label} — Shared Architecture Kit"),
            "kit".to_string(),
        )
    };
    let meta = HsrStageMeta {
        world_id: ch.to_string(),
        world_label: world_label.to_string(),
        world_order,
        zone_id: "_shared_kit".to_string(),
        map_kind,
        curated: false,
        filter: String::new(),
    };
    (
        "Stages",
        format!("assets/asbres/stages/{ch}/_shared_kit"),
        disp,
        Some(meta),
    )
}

/// Classify an HSR asset path with full Schema v2 grouping and stage metadata.
pub fn classify_hsr_path_detailed(
    path: &str,
) -> (&'static str, String, String, Option<HsrStageMeta>) {
    let n = path.trim().to_lowercase().replace('\\', "/");
    classify_hsr_path_detailed_norm(&n)
}

fn classify_hsr_path_detailed_norm(
    n: &str,
) -> (&'static str, String, String, Option<HsrStageMeta>) {
    if n.is_empty() {
        return ("Other", "misc".to_string(), "Misc".to_string(), None);
    }
    let base = n.rsplit('/').next().unwrap_or(n);
    if base.ends_with(".pck") || base.ends_with(".bnk") {
        let disp = py_stem(base).replace('_', " ");
        return ("Audio", n.to_string(), disp, None);
    }
    let parts: Vec<&str> = n.split('/').collect();

    if n.starts_with("assets/asbres/characters/avatar/") && parts.len() >= 6 {
        let char_id = parts[4];
        let var_id = parts[5];
        if char_id.starts_with("00_") {
            return (
                "Other",
                format!("avatar_common/{char_id}"),
                format!("Common • {}", clean_token(char_id)),
                None,
            );
        }
        let name = known_char_name(char_id)
            .or_else(|| known_char_name(&char_id.replace('_', "")))
            .map(ToString::to_string)
            .unwrap_or_else(|| clean_token(char_id));
        let disp = if let Some(cap) = avatar_variant_regex().captures(var_id) {
            let num = cap.get(1).map(|m| m.as_str()).unwrap_or("00");
            if num != "00" {
                format!("{name} (Skin {num})")
            } else {
                name
            }
        } else {
            name
        };
        return (
            "Characters",
            format!("assets/asbres/characters/avatar/{char_id}/{var_id}"),
            disp,
            None,
        );
    }

    if n.starts_with("assets/asbres/characters/monster/") && parts.len() >= 5 {
        let mid = parts[4];
        return (
            "Monsters",
            format!("assets/asbres/characters/monster/{mid}"),
            clean_token(mid),
            None,
        );
    }

    if n.starts_with("assets/asbres/characters/npc/") && parts.len() >= 6 {
        if parts[4] == "common" {
            return (
                "NPCs",
                "assets/asbres/characters/npc/common".to_string(),
                "NPC Common Parts".to_string(),
                None,
            );
        }
        if parts.len() >= 7 {
            return (
                "NPCs",
                parts[..7].join("/"),
                format!("{} • {}", clean_token(parts[5]), clean_token(parts[6])),
                None,
            );
        }
        return ("NPCs", parts[..6].join("/"), clean_token(parts[5]), None);
    }

    if n.starts_with("assets/asbres/characters/interactiveprop/") && parts.len() >= 6 {
        return (
            "Props",
            format!("assets/asbres/characters/interactiveprop/{}/{}", parts[4], parts[5]),
            format!("{} • {}", clean_token(parts[4]), clean_token(parts[5])),
            None,
        );
    }
    if n.starts_with("assets/asbres/props/") && parts.len() >= 6 {
        return (
            "Props",
            format!("assets/asbres/props/{}/{}/{}", parts[3], parts[4], parts[5]),
            format!("{} • {}", clean_token(parts[4]), clean_token(parts[5])),
            None,
        );
    }

    if n.starts_with("assets/asbres/stages/") || n.starts_with("assets/asbres/level/") {
        return classify_stage_path(&n, &parts);
    }

    if n.starts_with("assets/asbres/effects/") && parts.len() >= 5 {
        return (
            "Effects",
            parts[..5].join("/"),
            format!("{} • {}", clean_token(parts[3]), clean_token(parts[4])),
            None,
        );
    }

    if n.starts_with("assets/asbres/story/") && parts.len() >= 5 {
        return (
            "Story",
            parts[..5].join("/"),
            format!("{} • {}", clean_token(parts[3]), clean_token(parts[4])),
            None,
        );
    }

    if n.starts_with("assets/asbres/characters/weapon/") && parts.len() >= 5 {
        let wid = parts[4];
        return (
            "Weapons",
            format!("assets/asbres/characters/weapon/{wid}"),
            clean_token(wid),
            None,
        );
    }

    if n.starts_with("assets/asbres/spriteoutput/") && parts.len() >= 4 {
        let folder = parts[3];
        match folder {
            "lightconemaxfigures" => {
                return (
                    "Weapons",
                    "assets/asbres/spriteoutput/lightconemaxfigures".to_string(),
                    "Light Cone Full Artwork".to_string(),
                    None,
                );
            }
            "lightconemediumicon" => {
                return (
                    "Weapons",
                    "assets/asbres/spriteoutput/lightconemediumicon".to_string(),
                    "Light Cone Icons".to_string(),
                    None,
                );
            }
            "lightconefigures" => {
                return (
                    "Weapons",
                    "assets/asbres/spriteoutput/lightconefigures".to_string(),
                    "Light Cone Figures".to_string(),
                    None,
                );
            }
            "relicfigures" => {
                return (
                    "Weapons",
                    "assets/asbres/spriteoutput/relicfigures".to_string(),
                    "Relics & Planar Ornaments".to_string(),
                    None,
                );
            }
            _ => {
                return (
                    "UI",
                    format!("assets/asbres/spriteoutput/{folder}"),
                    friendly_sprite_pack_label(folder),
                    None,
                );
            }
        }
    }
    if n.starts_with("assets/asbres/ui/") && parts.len() >= 4 {
        let folder = parts[3];
        return (
            "UI",
            format!("assets/asbres/ui/{folder}"),
            format!("UI Prefabs • {}", clean_token(folder)),
            None,
        );
    }

    let top = parts.get(2).copied().unwrap_or(parts[0]);
    let sub = parts.get(3).copied().unwrap_or("");
    let disp = if !sub.is_empty() {
        format!("{} • {}", clean_token(top), clean_token(sub))
    } else {
        clean_token(top)
    };
    let key = format!("{top}/{sub}").trim_matches('/').to_string();
    ("Other", key, disp, None)
}

fn format_utc_iso_now() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let days = (secs / 86_400) as i64;
    let rem = secs % 86_400;
    let hour = rem / 3600;
    let min = (rem % 3600) / 60;
    let sec = rem % 60;
    // Howard Hinnant civil-from-days conversion (proleptic Gregorian, UTC).
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let y = (yoe as i64) + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = if m <= 2 { y + 1 } else { y };
    format!("{year:04}-{m:02}-{d:02}T{hour:02}:{min:02}:{sec:02}Z")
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

fn resolve_asb_dir(game_root: &Path) -> Result<PathBuf> {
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
    Ok(asb_dir)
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
    stage_meta: Option<HsrStageMeta>,
}

#[derive(Default)]
struct MapAccumulator {
    groups: HashMap<(&'static str, String), GroupAgg>,
    type_counts: HashMap<String, usize>,
    player_body_types: BTreeMap<String, (String, bool)>,
    emotion_blocks: BTreeMap<String, BTreeSet<String>>,
    common_anim_blocks: BTreeMap<String, BTreeSet<String>>,
    portrait_icon_blocks: BTreeMap<String, (String, bool)>,
    total_cabs: usize,
    total_assets: usize,
}

impl MapAccumulator {
    fn merge(&mut self, other: MapAccumulator) {
        self.total_cabs += other.total_cabs;
        self.total_assets += other.total_assets;
        for (k, v) in other.type_counts {
            *self.type_counts.entry(k).or_insert(0) += v;
        }
        for (k, (btype, is_explicit)) in other.player_body_types {
            if is_explicit {
                self.player_body_types.insert(k, (btype, true));
            } else {
                self.player_body_types.entry(k).or_insert((btype, false));
            }
        }
        for (k, (blk, is_non_pre)) in other.portrait_icon_blocks {
            if is_non_pre {
                self.portrait_icon_blocks.insert(k, (blk, true));
            } else {
                self.portrait_icon_blocks.entry(k).or_insert((blk, false));
            }
        }
        for (k, v) in other.emotion_blocks {
            self.emotion_blocks.entry(k).or_default().extend(v);
        }
        for (k, v) in other.common_anim_blocks {
            self.common_anim_blocks.entry(k).or_default().extend(v);
        }
        for (mk, g) in other.groups {
            if let Some(dst) = self.groups.get_mut(&mk) {
                if dst.stage_meta.is_none() && g.stage_meta.is_some() {
                    dst.stage_meta = g.stage_meta;
                }
                dst.count += g.count;
                dst.blocks.extend(g.blocks);
                if dst.cabs.len() < 64 {
                    for cab in g.cabs {
                        if dst.cabs.len() >= 64 {
                            break;
                        }
                        dst.cabs.insert(cab);
                    }
                }
                for (tk, tv) in g.types {
                    *dst.types.entry(tk).or_insert(0) += tv;
                }
            } else {
                self.groups.insert(mk, g);
            }
        }
    }

    fn ingest_metadata(
        &mut self,
        key_low: &str,
        atype: &str,
        obj_name: &str,
        blk: &str,
    ) {
        if atype.eq_ignore_ascii_case("GameObject")
            && key_low.contains("characterprefabs/player/")
            && key_low.ends_with(".prefab")
        {
            let nml = obj_name.to_lowercase();
            if !nml.contains("_lod") && !nml.contains("phone") {
                if let Some(cap) = player_prefab_regex().captures(obj_name) {
                    let btype = cap[1].to_lowercase();
                    let char_tok = cap[2].to_lowercase();
                    let sfx = cap[3].to_lowercase();
                    self.player_body_types
                        .insert(format!("{char_tok}_{sfx}"), (btype.clone(), true));
                    self.player_body_types
                        .entry(format!("{char_tok}_00"))
                        .or_insert((btype, false));
                }
            }
        }
        if !blk.is_empty() && key_low.starts_with("assets/asbres/spriteoutput/avatariconteam/") {
            let stem = py_stem(key_low);
            if !stem.is_empty() {
                if key_low.contains("/avatarpre/") {
                    self.portrait_icon_blocks
                        .entry(stem.to_string())
                        .or_insert_with(|| (blk.to_string(), false));
                } else {
                    self.portrait_icon_blocks
                        .insert(stem.to_string(), (blk.to_string(), true));
                }
            }
        }
        if !blk.is_empty() && atype.eq_ignore_ascii_case("AnimationClip") {
            for prefix in [
                "characters/emotionclip/avatar/",
                "characters/emotion/avatar/",
            ] {
                if let Some(idx) = key_low.find(prefix) {
                    let rest = &key_low[idx + prefix.len()..];
                    if let Some(tok) = rest.split('/').next() {
                        if !tok.is_empty() {
                            self.emotion_blocks
                                .entry(tok.to_string())
                                .or_default()
                                .insert(blk.to_string());
                        }
                    }
                }
            }
            const COMMON_PREFIX: &str = "characters/avatar/00_common/animation/";
            if let Some(idx) = key_low.find(COMMON_PREFIX) {
                let rest = &key_low[idx + COMMON_PREFIX.len()..];
                if let Some(bt) = rest.split('/').next() {
                    if !bt.is_empty() {
                        self.common_anim_blocks
                            .entry(bt.to_string())
                            .or_default()
                            .insert(blk.to_string());
                    }
                }
            }
        }
    }

    fn ingest_ab(&mut self, key: &str, atype: &str, obj_name: &str, blk: &str, cab: &str) {
        self.total_assets += 1;
        if !atype.is_empty() {
            *self.type_counts.entry(atype.to_string()).or_insert(0) += 1;
        }
        let key_low = key.to_lowercase().replace('\\', "/");
        self.ingest_metadata(&key_low, atype, obj_name, blk);

        let (cat, gkey, disp, stage_meta) = classify_hsr_path_detailed_norm(key_low.trim());
        let map_key = (cat, gkey.clone());
        let ent = self.groups.entry(map_key).or_insert_with(|| GroupAgg {
            category: cat,
            key: gkey,
            display: disp,
            sample_path: key.to_string(),
            stage_meta: stage_meta.clone(),
            ..Default::default()
        });
        if ent.stage_meta.is_none() && stage_meta.is_some() {
            ent.stage_meta = stage_meta;
        }
        ent.count += 1;
        if !blk.is_empty() {
            ent.blocks.insert(blk.to_string());
        }
        if !cab.is_empty() && ent.cabs.len() < 64 {
            ent.cabs.insert(cab.to_string());
        }
        if !atype.is_empty() {
            *ent.types.entry(atype.to_string()).or_insert(0) += 1;
        }
    }

    fn finalize(
        self,
        game_root: &Path,
        asb_dir: &Path,
        blocks_indexed: usize,
        failed_chunks: usize,
        failed_blocks: usize,
        elapsed_s: f64,
    ) -> HsrAssetMap {
        let mut category_counts: BTreeMap<String, usize> = BTreeMap::new();
        let mut entries: Vec<HsrMapEntry> = Vec::with_capacity(self.groups.len());

        for g in self.groups.into_values() {
            let mut cat = g.category;
            let mut display = g.display;
            let has_mesh = g.types.get("Mesh").copied().unwrap_or(0) > 0;
            let mut stage_meta = g.stage_meta;
            if cat == "Characters" && !has_mesh {
                cat = "Other";
                display = format!("Anim/Mat • {display}");
            } else if cat == "Monsters" && !has_mesh {
                cat = "Other";
                display = format!("Monster Data • {display}");
            } else if cat == "NPCs" && !has_mesh {
                cat = "Other";
                display = format!("NPC Data • {display}");
            } else if cat == "Stages" && !has_mesh {
                cat = "Other";
                display = format!("Stage Data • {display}");
                stage_meta = None;
            }
            *category_counts.entry(cat.to_string()).or_insert(0) += 1;
            entries.push(HsrMapEntry {
                category: cat.to_string(),
                key: g.key,
                display,
                sample_path: g.sample_path,
                blocks: g.blocks.into_iter().collect(),
                cabs: g.cabs.into_iter().collect(),
                types: g.types,
                count: g.count,
                size: None,
                stage_meta: if cat == "Stages" { stage_meta } else { None },
            });
        }

        let layout = discover_hsr_layout(game_root);
        let audio_dir = layout.audio_dir.or_else(|| {
            for rel in [
                "StarRail_Data/StreamingAssets/Audio/AudioPackage",
                "StarRail_Data/StreamingAssets/Audio",
                "Audio/AudioPackage",
                "Audio",
            ] {
                let p = game_root.join(rel);
                if p.is_dir() {
                    return Some(p);
                }
            }
            None
        });
        if let Some(audio_root) = audio_dir {
            let mut audio_files = Vec::new();
            collect_files_with_exts(&audio_root, &AUDIO_EXTS, &mut audio_files);
            audio_files.sort();
            for p in audio_files {
                let rel = p
                    .strip_prefix(&audio_root)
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
                    stage_meta: None,
                });
            }
        }

        entries.sort_by(|a, b| {
            let a_stage = a.category == "Stages";
            let b_stage = b.category == "Stages";
            a.category
                .cmp(&b.category)
                .then_with(|| {
                    if a_stage && b_stage {
                        let am = a.stage_meta.as_ref();
                        let bm = b.stage_meta.as_ref();
                        am.map(|m| m.world_order)
                            .unwrap_or(99)
                            .cmp(&bm.map(|m| m.world_order).unwrap_or(99))
                            .then_with(|| {
                                stage_kind_order(am.map(|m| m.map_kind.as_str()).unwrap_or(""))
                                    .cmp(&stage_kind_order(
                                        bm.map(|m| m.map_kind.as_str()).unwrap_or(""),
                                    ))
                            })
                            .then_with(|| {
                                natural_sort_key(am.map(|m| m.zone_id.as_str()).unwrap_or(""))
                                    .cmp(&natural_sort_key(
                                        bm.map(|m| m.zone_id.as_str()).unwrap_or(""),
                                    ))
                            })
                            .then_with(|| a.display.to_lowercase().cmp(&b.display.to_lowercase()))
                    } else {
                        a.display
                            .to_lowercase()
                            .cmp(&b.display.to_lowercase())
                            .then_with(|| a.key.to_lowercase().cmp(&b.key.to_lowercase()))
                    }
                })
        });

        let type_counts: BTreeMap<String, usize> = self.type_counts.into_iter().collect();
        let emotion_blocks: BTreeMap<String, Vec<String>> = self
            .emotion_blocks
            .into_iter()
            .map(|(k, v)| (k, v.into_iter().collect()))
            .collect();
        let common_anim_blocks: BTreeMap<String, Vec<String>> = self
            .common_anim_blocks
            .into_iter()
            .map(|(k, v)| (k, v.into_iter().collect()))
            .collect();

        let player_body_types: BTreeMap<String, String> = self
            .player_body_types
            .into_iter()
            .map(|(k, (v, _))| (k, v))
            .collect();
        let portrait_icon_blocks: BTreeMap<String, String> = self
            .portrait_icon_blocks
            .into_iter()
            .map(|(k, (v, _))| (k, v))
            .collect();

        HsrAssetMap {
            game: "hsr",
            schema_version: HSR_MAP_SCHEMA_VERSION,
            game_root: game_root.to_string_lossy().into_owned(),
            asb_dir: asb_dir.to_string_lossy().into_owned(),
            built_at: format_utc_iso_now(),
            elapsed_s: (elapsed_s * 100.0).round() / 100.0,
            blocks_indexed,
            failed_chunks,
            failed_blocks,
            total_cabs: self.total_cabs,
            total_assets: self.total_assets,
            category_counts,
            type_counts,
            player_body_types,
            emotion_blocks,
            common_anim_blocks,
            portrait_icon_blocks,
            entries,
        }
    }
}

fn write_asset_map_atomic(doc: &HsrAssetMap, out_json: &Path) -> Result<()> {
    if let Some(parent) = out_json.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent)?;
        }
    }
    let tmp_name = format!(
        ".{}.{}.tmp",
        out_json
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or("hsr_asset_map.json"),
        std::process::id()
    );
    let tmp = out_json.with_file_name(tmp_name);
    let res = (|| -> Result<()> {
        let fh = File::create(&tmp)?;
        let mut bw = BufWriter::with_capacity(256 * 1024, fh);
        serde_json::to_writer_pretty(&mut bw, doc)?;
        bw.flush()?;
        Ok(())
    })();
    if let Err(err) = res {
        let _ = fs::remove_file(&tmp);
        return Err(err);
    }
    atomic_replace_file(&tmp, out_json)
}

struct BlkScanRec {
    failed: bool,
    cabs: usize,
    cab_lines: Vec<String>,
    ab_rows: Vec<(String, String, String, String, String)>, // (key, type_name, obj_name, blk_name, cab_name)
}

fn scan_one_block(path: &Path, build_jsonl: bool) -> BlkScanRec {
    let mut out = BlkScanRec {
        failed: false,
        cabs: 0,
        cab_lines: Vec::new(),
        ab_rows: Vec::new(),
    };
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
            let Ok(sf) = SerializedFile::parse_with_profile(&entry.data, GameProfile::HonkaiStarRail) else {
                continue;
            };
            out.cabs += 1;
            let obj_by_pid: HashMap<i64, usize> = sf
                .objects
                .iter()
                .enumerate()
                .map(|(i, o)| (o.path_id, i))
                .collect();
            if build_jsonl {
                let mesh_count = sf.objects.iter().filter(|o| o.class_id == 43).count();
                let deps: Vec<&str> = sf.externals.iter().map(|x| x.file_name.as_str()).collect();
                out.cab_lines.push(
                    json!({
                        "k": "cab",
                        "blk": blk_name,
                        "cab": entry.path,
                        "off": 0u64,
                        "meshes": mesh_count,
                        "deps": deps,
                    })
                    .to_string(),
                );
            }
            for obj in &sf.objects {
                if obj.class_id != 142 {
                    continue;
                }
                let Ok(ab) = UnityAssetBundle::parse(&sf, &entry.data, obj) else {
                    continue;
                };
                for (key, _pi, _ps, pptr) in ab.container_entries {
                    let mut tname = "";
                    let mut obj_name = String::new();
                    if pptr.file_id == 0 && !pptr.is_null() {
                        if let Some(&oi) = obj_by_pid.get(&pptr.path_id) {
                            let o = &sf.objects[oi];
                            tname = class_id_name(o.class_id);
                            obj_name = match o.class_id {
                                1 => UnityGameObject::parse(&sf, &entry.data, o)
                                    .map(|g| g.name)
                                    .unwrap_or_default(),
                                95 => UnityAnimator::parse(&sf, &entry.data, o)
                                    .ok()
                                    .filter(|a| a.game_object.file_id == 0)
                                    .and_then(|a| obj_by_pid.get(&a.game_object.path_id))
                                    .and_then(|&goi| {
                                        UnityGameObject::parse(&sf, &entry.data, &sf.objects[goi])
                                            .ok()
                                    })
                                    .map(|g| g.name)
                                    .unwrap_or_default(),
                                _ => sf.read_object_name(&entry.data, o).unwrap_or_default(),
                            };
                        }
                    }
                    out.ab_rows.push((
                        key,
                        tname.to_string(),
                        obj_name,
                        blk_name.clone(),
                        entry.path.clone(),
                    ));
                }
            }
        }
    }
    out
}

/// Build the structured Schema v2 HSR Asset Map directly in Rust with optional JSONL output & progress.
pub fn build_hsr_asset_map_with_options(
    game_root: &Path,
    out_json: &Path,
    max_blocks: usize,
    chunk_size: usize,
    write_jsonl: Option<&Path>,
    emit_progress: bool,
) -> Result<HsrAssetMap> {
    let t0 = Instant::now();
    let asb_dir = resolve_asb_dir(game_root)?;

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

    let mut jsonl_writer: Option<BufWriter<File>> = if let Some(jp) = write_jsonl {
        if let Some(parent) = jp.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)?;
            }
        }
        let fh = File::create(jp)?;
        Some(BufWriter::with_capacity(512 * 1024, fh))
    } else {
        None
    };

    let mut acc = MapAccumulator::default();
    let mut failed_blocks = 0usize;
    let total = blocks.len();
    let step = chunk_size.max(1);
    let mut done = 0usize;

    for chunk in blocks.chunks(step) {
        let recs: Vec<BlkScanRec> = chunk
            .par_iter()
            .map(|p| scan_one_block(p, jsonl_writer.is_some()))
            .collect();
        for r in recs {
            if r.failed {
                failed_blocks += 1;
            }
            acc.total_cabs += r.cabs;
            if let Some(jw) = jsonl_writer.as_mut() {
                for ln in r.cab_lines {
                    writeln!(jw, "{ln}")?;
                }
            }
            for (key, tname, obj_name, blk_name, cab_name) in r.ab_rows {
                if let Some(jw) = jsonl_writer.as_mut() {
                    let line = json!({
                        "k": "ab",
                        "blk": blk_name,
                        "cab": cab_name,
                        "key": key,
                        "type": tname,
                        "name": obj_name,
                    })
                    .to_string();
                    writeln!(jw, "{line}")?;
                }
                acc.ingest_ab(&key, &tname, &obj_name, &blk_name, &cab_name);
            }
        }
        done = (done + chunk.len()).min(total);
        if emit_progress {
            println!("PROGRESS {done}/{total}");
            let _ = std::io::stdout().flush();
        }
    }
    if let Some(mut jw) = jsonl_writer {
        jw.flush()?;
    }

    let doc = acc.finalize(
        game_root,
        &asb_dir,
        blocks.len(),
        0,
        failed_blocks,
        t0.elapsed().as_secs_f64(),
    );
    write_asset_map_atomic(&doc, out_json)?;
    Ok(doc)
}

/// Backward-compatible wrapper around `build_hsr_asset_map_with_options`.
pub fn build_hsr_asset_map(
    game_root: &Path,
    out_json: &Path,
    max_blocks: usize,
    chunk_size: usize,
) -> Result<HsrAssetMap> {
    build_hsr_asset_map_with_options(game_root, out_json, max_blocks, chunk_size, None, false)
}

#[derive(Deserialize)]
struct RawJsonlRec<'a> {
    #[serde(default)]
    k: &'a str,
    #[serde(default)]
    key: std::borrow::Cow<'a, str>,
    #[serde(rename = "type", default)]
    atype: std::borrow::Cow<'a, str>,
    #[serde(default)]
    name: std::borrow::Cow<'a, str>,
    #[serde(default)]
    blk: std::borrow::Cow<'a, str>,
    #[serde(default)]
    block: std::borrow::Cow<'a, str>,
    #[serde(default)]
    cab: std::borrow::Cow<'a, str>,
}

fn parse_jsonl_chunk(chunk: &[u8]) -> MapAccumulator {
    let mut acc = MapAccumulator::default();
    for raw_line in chunk.split(|&b| b == b'\n') {
        let line = raw_line.trim_ascii();
        if line.is_empty() {
            continue;
        }
        let Ok(rec) = serde_json::from_slice::<RawJsonlRec<'_>>(line) else {
            continue;
        };
        if rec.k == "cab" {
            acc.total_cabs += 1;
            continue;
        }
        if rec.k != "ab" {
            continue;
        }
        let blk = if !rec.blk.is_empty() {
            rec.blk.as_ref()
        } else {
            rec.block.as_ref()
        };
        acc.ingest_ab(
            rec.key.as_ref(),
            rec.atype.as_ref(),
            rec.name.as_ref(),
            blk,
            rec.cab.as_ref(),
        );
    }
    acc
}

fn split_jsonl_chunks(data: &[u8], target_chunk_bytes: usize) -> Vec<&[u8]> {
    if data.is_empty() {
        return Vec::new();
    }
    let step = target_chunk_bytes.max(1);
    let mut chunks = Vec::new();
    let mut start = 0usize;
    while start < data.len() {
        let mut end = start.saturating_add(step).min(data.len());
        if end < data.len() {
            if let Some(rel_nl) = data[end..].iter().position(|&b| b == b'\n') {
                end += rel_nl + 1;
            } else {
                end = data.len();
            }
        }
        chunks.push(&data[start..end]);
        start = end;
    }
    chunks
}

/// Stream an existing `hsr_index.jsonl` and emit a Schema v3 `hsr_asset_map.json` atomically.
pub fn build_hsr_asset_map_from_jsonl(
    raw_jsonl: &Path,
    game_root: &Path,
    out_json: &Path,
    blocks_indexed: usize,
    failed_chunks: usize,
) -> Result<HsrAssetMap> {
    let t0 = Instant::now();
    let asb_dir = resolve_asb_dir(game_root).unwrap_or_else(|_| game_root.to_path_buf());
    let data = fs::read(raw_jsonl)?;
    let acc = if data.len() >= 256 * 1024 {
        let n_parts = (rayon::current_num_threads() * 2).max(4);
        let chunk_sz = (data.len() / n_parts).clamp(256 * 1024, 2 * 1024 * 1024);
        let chunks = split_jsonl_chunks(&data, chunk_sz);
        let partials: Vec<MapAccumulator> = chunks
            .par_iter()
            .map(|c| parse_jsonl_chunk(c))
            .collect();
        let mut merged = MapAccumulator::default();
        for part in partials {
            merged.merge(part);
        }
        merged
    } else {
        parse_jsonl_chunk(&data)
    };

    let doc = acc.finalize(
        game_root,
        &asb_dir,
        blocks_indexed,
        failed_chunks,
        0,
        t0.elapsed().as_secs_f64(),
    );
    write_asset_map_atomic(&doc, out_json)?;
    Ok(doc)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classifies_hsr_schema_v2_paths_and_stages() {
        let (cat, gkey, disp, meta) =
            classify_hsr_path_detailed("Assets/AsbRes/Characters/Avatar/DanHengIL/Avatar_00/foo.prefab");
        assert_eq!(cat, "Characters");
        assert_eq!(gkey, "assets/asbres/characters/avatar/danhengil/avatar_00");
        assert_eq!(disp, "Dan Heng • Imbibitor Lunae");
        assert!(meta.is_none());

        let (cat, gkey, disp, meta) =
            classify_hsr_path_detailed("Assets/AsbRes/Stages/OriginalResPos/Chapter03/Chap03_P01_Golden.prefab");
        assert_eq!(cat, "Stages");
        assert_eq!(gkey, "assets/asbres/stages/chapter03/p01");
        assert_eq!(disp, "Golden Hour (P01)");
        let sm = meta.unwrap();
        assert_eq!(sm.world_id, "chapter03");
        assert_eq!(sm.map_kind, "hub");
        assert!(sm.curated);

        let (cat, _, disp, _) =
            classify_hsr_path_detailed("Assets/AsbRes/Stages/ActivityProp/ActivityProp_Chess/foo.prefab");
        assert_eq!(cat, "Props");
        assert_eq!(disp, "Activity • Chess");

        let (cat, _, disp, _) =
            classify_hsr_path_detailed("Assets/AsbRes/Stages/SceneLights/x.prefab");
        assert_eq!(cat, "Other");
        assert_eq!(disp, "Stage Data • Scene Lights");
    }

    #[test]
    fn from_jsonl_applies_mesh_demotion_and_precomputes_metadata() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_hsr_map_v2_{nanos}"));
        fs::create_dir_all(&tmp).unwrap();
        let jsonl = tmp.join("hsr_index.jsonl");
        let out_json = tmp.join("hsr_asset_map.json");
        let lines = [
            r#"{"k":"cab","blk":"1.block","cab":"CAB-1"}"#,
            r#"{"k":"ab","blk":"1.block","cab":"CAB-1","key":"Assets/AsbRes/Characters/Avatar/Acheron/Avatar_00/body.mesh","type":"Mesh","name":"Body"}"#,
            r#"{"k":"ab","blk":"2.block","cab":"CAB-2","key":"Assets/AsbRes/Characters/Avatar/Kafka/Avatar_00/anim.anim","type":"AnimationClip","name":"Idle"}"#,
            r#"{"k":"ab","blk":"3.block","cab":"CAB-3","key":"Assets/AsbRes/CharacterPrefabs/Player/Player_Lady_Acheron_00.prefab","type":"GameObject","name":"Player_Lady_Acheron_00"}"#,
            r#"{"k":"ab","blk":"4.block","cab":"CAB-4","key":"Assets/AsbRes/Characters/EmotionClip/Avatar/acheron_00/emo.anim","type":"AnimationClip","name":"Emo_Blink"}"#,
            r#"{"k":"ab","blk":"5.block","cab":"CAB-5","key":"Assets/AsbRes/Characters/Avatar/00_Common/Animation/Lady/walk.anim","type":"AnimationClip","name":"Avatar_Lady_Adv_Ani_Walk"}"#,
            r#"{"k":"ab","blk":"6.block","cab":"CAB-6","key":"Assets/AsbRes/Stages/OriginalResPos/Chapter01/Chap01_M101_Snow.prefab","type":"Mesh","name":"Snow"}"#,
            r#"{"k":"ab","blk":"7.block","cab":"CAB-7","key":"Assets/AsbRes/Stages/OriginalResPos/Chapter01/Chap01_M201_Nav.asset","type":"TextAsset","name":"Nav"}"#,
        ];
        fs::write(&jsonl, lines.join("\n") + "\n").unwrap();

        let doc = build_hsr_asset_map_from_jsonl(&jsonl, &tmp, &out_json, 7, 0).unwrap();
        assert_eq!(doc.schema_version, 3);
        assert_eq!(doc.total_cabs, 1);
        assert_eq!(doc.total_assets, 7);
        assert_eq!(
            doc.player_body_types.get("acheron_00").map(String::as_str),
            Some("lady")
        );
        assert_eq!(
            doc.emotion_blocks.get("acheron_00"),
            Some(&vec!["4.block".to_string()])
        );
        assert_eq!(
            doc.common_anim_blocks.get("lady"),
            Some(&vec!["5.block".to_string()])
        );
        assert_eq!(doc.category_counts.get("Characters").copied(), Some(1));
        assert_eq!(doc.category_counts.get("Stages").copied(), Some(1));
        let kafka_demoted = doc
            .entries
            .iter()
            .find(|e| e.key.contains("/kafka/"))
            .unwrap();
        assert_eq!(kafka_demoted.category, "Other");
        assert!(kafka_demoted.display.starts_with("Anim/Mat • "));
        assert!(doc
            .entries
            .iter()
            .any(|e| e.key.contains("/m201") && e.category == "Other" && e.stage_meta.is_none()));

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn parallel_jsonl_chunks_match_single_chunk_exactly() {
        let mut lines = vec![
            r#"{"k":"cab","blk":"1.block","cab":"CAB-1"}"#.to_string(),
            r#"{"k":"ab","blk":"1.block","cab":"CAB-1","key":"Assets/AsbRes/Characters/Avatar/Acheron/Avatar_00/body.mesh","type":"Mesh","name":"Body"}"#.to_string(),
            r#"{"k":"ab","blk":"2.block","cab":"CAB-2","key":"Assets/AsbRes/CharacterPrefabs/Player/Player_Maid_Acheron_00.prefab","type":"GameObject","name":"Player_Maid_Acheron_00"}"#.to_string(),
            r#"{"k":"ab","blk":"3.block","cab":"CAB-3","key":"Assets/AsbRes/CharacterPrefabs/Player/Player_Lady_Acheron_00.prefab","type":"GameObject","name":"Player_Lady_Acheron_00"}"#.to_string(),
            r#"{"k":"ab","blk":"4.block","cab":"CAB-4","key":"Assets/AsbRes/SpriteOutput/AvatarIconTeam/AvatarPre/1308.png","type":"Sprite","name":"1308"}"#.to_string(),
            r#"{"k":"ab","blk":"5.block","cab":"CAB-5","key":"Assets/AsbRes/SpriteOutput/AvatarIconTeam/1308.png","type":"Sprite","name":"1308"}"#.to_string(),
            r#"{"k":"ab","blk":"6.block","cab":"CAB-6","key":"Assets/AsbRes/Characters/Avatar/Acheron/Avatar_00/tex.png","type":"Texture2D","name":"Tex"}"#.to_string(),
            r#"{"k":"ab","blk":"7.block","cab":"CAB-7","key":"Assets/AsbRes/Stages/OriginalResPos/Chapter01/Chap01_M101_Snow.prefab","type":"Mesh","name":"Snow"}"#.to_string(),
        ];
        lines.push(r#"{"k":"ab","blk":"8.block","cab":"CAB-8","key":"Assets/AsbRes/Characters/EmotionClip/Avatar/acheron_00/emo.anim","type":"AnimationClip","name":"Emo"}"#.to_string());
        lines.push(r#"{"k":"ab","blk":"9.block","cab":"CAB-9","key":"Assets/AsbRes/Characters/Avatar/00_Common/Animation/Lady/walk.anim","type":"AnimationClip","name":"Walk"}"#.to_string());
        let data = (lines.join("\n") + "\n").into_bytes();

        let seq_acc = parse_jsonl_chunk(&data);
        let chunks = split_jsonl_chunks(&data, 120);
        assert!(chunks.len() >= 4, "expected multi-chunk split, got {}", chunks.len());
        let mut par_acc = MapAccumulator::default();
        for c in chunks {
            par_acc.merge(parse_jsonl_chunk(c));
        }

        let root = Path::new("/tmp");
        let seq = seq_acc.finalize(root, root, 9, 0, 0, 0.0);
        let par = par_acc.finalize(root, root, 9, 0, 0, 0.0);
        assert_eq!(seq.total_cabs, par.total_cabs);
        assert_eq!(seq.total_assets, par.total_assets);
        assert_eq!(seq.category_counts, par.category_counts);
        assert_eq!(seq.type_counts, par.type_counts);
        assert_eq!(seq.player_body_types, par.player_body_types);
        assert_eq!(seq.emotion_blocks, par.emotion_blocks);
        assert_eq!(seq.common_anim_blocks, par.common_anim_blocks);
        assert_eq!(seq.portrait_icon_blocks, par.portrait_icon_blocks);
        assert_eq!(
            serde_json::to_value(&seq.entries).unwrap(),
            serde_json::to_value(&par.entries).unwrap()
        );
    }
}
