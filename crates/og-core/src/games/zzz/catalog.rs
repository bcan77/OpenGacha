//! Full native Zenless Zone Zero asset catalog & classifier engine (Phase 19).
//!
//! Mirrors `openzenless/catalog.py` with exact lookup tables, classification logic,
//! family tree nesting, W-Engine runtime overrides, and custom-sorted output order.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::Path;
use std::sync::OnceLock;

use regex::Regex;
use serde_json::{json, Map, Value};

const FULL_ANIM_THRESHOLD: usize = 90;

const CHAR_PROXY_STEMS: &[&str] = &["Belle", "Wise"];

const CHAR_ALT_FORM_PARENTS: &[(&str, &str)] = &[
    ("SilverAnby", "Anbi"),
    ("SPBilly", "Billy"),
    ("AriaRobot", "AriaIdol"),
    ("Lindverne", "Sunbringer"),
    ("CampusLead", "Sunbringer"),
];

const COMPANION_TOKENS: &[&str] = &[
    "anastacia", "drusilla", "wood", "kuriaki", "kuriakiweapon",
    "cat", "pot", "ghost", "case", "motor", "maozi",
    "yuansymedium", "summonedruthlessfiend", "windeye", "windregion",
];

const ATTACHMENT_SUFFIXES: &[&str] = &["Weapon", "Cockpit", "Floater", "Mecha", "Vehicle", "Sr"];
const ATTACHMENT_TOKENS: &[&str] = &[
    "weapon", "cockpit", "floater", "mecha", "vehicle", "sr",
    "disc", "hand", "leg", "handl", "handr", "legl", "legr",
];

const CHAR_CODENAME_ALIASES: &[(&str, &str)] = &[
    ("Anbi", "Anby"),
    ("Aokaku", "Soukaku"),
    ("AriaIdol", "Aria"),
    ("Azural", "Dialyn"),
    ("BanYue", "Banyue"),
    ("Brujas", "Orphie & Magus"),
    ("CampusLead", "Dracaene"),
    ("Clara", "Piper"),
    ("HugoVlad", "Hugo Vlad"),
    ("JaneDoe", "Jane Doe"),
    ("Jufufu", "Ju Fufu"),
    ("Lisa", "Grace"),
    ("Longinus", "Soldier 11"),
    ("Misty", "The Storyteller"),
    ("NangongYu", "Nangong Yu"),
    ("Norano", "Komano Manato"),
    ("Nostradamus", "Nicole"),
    ("OokumaMari", "Koleda"),
    ("PanYinhu", "Pan Yinhu"),
    ("Pheony", "Phoenix"),
    ("Pryce", "Roxy Ifrita Pryce"),
    ("QingYi", "Qingyi"),
    ("SilverAnby", "Soldier 0 - Anby"),
    ("SPBilly", "Starlight - Billy"),
    ("Summer", "Sunna"),
    ("Sunbringer", "Eldreda"),
    ("Tsubaki", "Nekomata"),
    ("Unagi", "Miyabi"),
    ("XiaoZhao", "Zhao"),
    ("YiXuan", "Yixuan"),
    ("Zhenzhen", "Ye Shunguang"),
    ("ZhuYuan", "Zhu Yuan"),
];

const CHAR_FULL_NAMES: &[(&str, &str)] = &[
    ("Alice", "Alice Thymefield"), ("Anbi", "Anby Demara"), ("Anton", "Anton Ivanov"),
    ("Aokaku", "Soukaku"), ("Aria", "Aria"), ("AriaIdol", "Aria"), ("Astra", "Astra Yao"),
    ("Azural", "Dialyn"), ("BanYue", "Banyue"), ("Ben", "Ben Bigger"), ("Billy", "Billy Kid"),
    ("Brujas", "Orphie Magnusson & Magus"), ("Burnice", "Burnice White"), ("Caesar", "Caesar King"),
    ("CampusLead", "Dracaene Sunbringer"), ("Cissia", "Cissia"), ("Clara", "Piper Wheel"),
    ("Claret", "Claret Flint"), ("Corin", "Corin Wickes"), ("Ellen", "Ellen Joe"),
    ("Evelyn", "Evelyn Chevalier"), ("Harumasa", "Asaba Harumasa"), ("HugoVlad", "Hugo Vlad"),
    ("JaneDoe", "Jane Doe"), ("Jufufu", "Ju Fufu"), ("Kafka", "Kafka"), ("Lighter", "Lighter"),
    ("Lindverne", "Lindverne Sunbringer"), ("Lisa", "Grace Howard"), ("Longinus", "Soldier 11"),
    ("Lucia", "Lucia Elowen"), ("Lucy", "Luciana de Montefio"), ("Lycaon", "Von Lycaon"),
    ("Misty", "The Storyteller"), ("NangongYu", "Nangong Yu"), ("Norano", "Komano Manato"),
    ("Norma", "Norma Hollowell"), ("Nostradamus", "Nicole Demara"), ("OokumaMari", "Koleda Belobog"),
    ("PanYinhu", "Pan Yinhu"), ("Pheony", "Phoenix Reffaella"), ("Promeia", "Promeia"),
    ("Pryce", "Roxy Ifrita Pryce"), ("Pulchra", "Pulchra Fellini"), ("Pyrois", "Pyrois"),
    ("QingYi", "Qingyi"), ("Remielle", "Remielle Dan"), ("RemielleOrigin", "Remielle Dan"),
    ("Rina", "Alexandrina Sebastiane"), ("Robin", "Robin"), ("Seed", "Seed"), ("Seth", "Seth Lowell"),
    ("Severian", "Severian Lowell"), ("Sigrid", "Sigrid de L'Azur"), ("SilverAnby", "Soldier 0 - Anby"),
    ("SPBilly", "Starlight - Billy Kid"), ("Summer", "Sunna"), ("Sunbringer", "Eldreda Sunbringer"),
    ("Trigger", "Trigger"), ("Tsubaki", "Nekomiya Mana"), ("Unagi", "Hoshimi Miyabi"),
    ("Velina", "Velina Airgid"), ("Vivian", "Vivian Banshee"), ("XiaoZhao", "Zhao"),
    ("Yanagi", "Tsukishiro Yanagi"), ("YiXuan", "Yixuan"), ("Yidhari", "Yidhari Murphy"),
    ("Yuzuha", "Ukinami Yuzuha"), ("Zhenzhen", "Ye Shunguang"), ("ZhuYuan", "Zhu Yuan"),
];

const WENGINE_CATALOG: &[(&str, &str, &str)] = &[
    ("Weapon_A_1011", "Demara Battery Mark II", "Anby"),
    ("Weapon_A_1031", "The Vault", "Nicole"),
    ("Weapon_A_1051", "Test-A-Lucia-1051", "Yidhari"),
    ("Weapon_A_1061", "Housekeeper", "Corin"),
    ("Weapon_A_1081", "Starlight Engine Replica", "Billy"),
    ("Weapon_A_1111", "Drill Rig - Red Axis", "Anton"),
    ("Weapon_A_1121", "Big Cylinder", "Ben"),
    ("Weapon_A_1131", "Bashful Demon", "Soukaku"),
    ("Weapon_A_1151", "Kaboom the Cannon", "Lucy"),
    ("Weapon_A_1271", "Peacekeeper - Specialized", "Seth"),
    ("Weapon_A_1281", "Roaring Ride", "Piper"),
    ("Weapon_A_1351", "Box Cutter", "Pulchra"),
    ("Weapon_A_1421", "Tremor Trigram Vessel", "Pan Yinhu"),
    ("Weapon_A_1441", "Grill O'Wisp", "Komano Manato"),
    ("Weapon_A_Common_01", "Street Superstar", ""),
    ("Weapon_A_Common_02", "Slice of Time", ""),
    ("Weapon_A_Common_03", "Rainforest Gourmet", ""),
    ("Weapon_A_Common_04", "Starlight Engine", ""),
    ("Weapon_A_Common_05", "Steam Oven", ""),
    ("Weapon_A_Common_06", "Precious Fossilized Core", ""),
    ("Weapon_A_Common_07", "Original Transmorpher", ""),
    ("Weapon_A_Common_08", "Weeping Gemini", ""),
    ("Weapon_A_Common_09", "Electro-Lip Gloss", ""),
    ("Weapon_A_Common_10", "Bunny Band", ""),
    ("Weapon_A_Common_11", "Spring Embrace", ""),
    ("Weapon_A_Common_12", "Puzzle Sphere", ""),
    ("Weapon_A_Common_13", "Gilded Blossom", ""),
    ("Weapon_A_Common_14", "Radiowave Journey", ""),
    ("Weapon_A_Common_15", "Marcato Desire", ""),
    ("Weapon_A_Common_16", "Reel Projector", ""),
    ("Weapon_A_Common_17", "Catty Luck", ""),
    ("Weapon_A_Common_18", "Boisterous Echoes", ""),
    ("Weapon_A_Common_19", "Cauldron of Clarity", ""),
    ("Weapon_A_Common_20", "The Simmering Pot", ""),
    ("Weapon_A_Common_21", "Bloodmarrow Coffer", ""),
    ("Weapon_A_Common_22", "Candlelit Scheme", ""),
    ("Weapon_B_Common_01", "[Lunar] Pleniluna", ""),
    ("Weapon_B_Common_02", "[Lunar] Decrescent", ""),
    ("Weapon_B_Common_03", "[Lunar] Noviluna", ""),
    ("Weapon_B_Common_04", "[Reverb] Mark I", ""),
    ("Weapon_B_Common_05", "[Reverb] Mark II", ""),
    ("Weapon_B_Common_06", "[Reverb] Mark III", ""),
    ("Weapon_B_Common_07", "[Vortex] Revolver", ""),
    ("Weapon_B_Common_08", "[Vortex] Arrow", ""),
    ("Weapon_B_Common_09", "[Vortex] Hatchet", ""),
    ("Weapon_B_Common_10", "[Magnetic Storm] Alpha", ""),
    ("Weapon_B_Common_11", "[Magnetic Storm] Bravo", ""),
    ("Weapon_B_Common_12", "[Magnetic Storm] Charlie", ""),
    ("Weapon_B_Common_13", "[Identity] Base", ""),
    ("Weapon_B_Common_14", "[Identity] Inflection", ""),
    ("Weapon_B_Common_15", "[Cinder] Cobalt", ""),
    ("Weapon_B_Common_16", "[Lunar] Semiluna", ""),
    ("Weapon_S_01", "Cannon Rotor", ""),
    ("Weapon_S_02", "Unfettered Game Ball", ""),
    ("Weapon_S_03", "Six Shooter", ""),
    ("Weapon_S_Common_01", "Cannon Rotor", ""),
    ("Weapon_S_Common_02", "Unfettered Game Ball", ""),
    ("Weapon_S_Common_03", "Six Shooter", ""),
    ("Weapon_S_Common_04", "Sol Exuvia", ""),
    ("Weapon_S_1021", "Steel Cushion", "Nekomata"),
    ("Weapon_S_1041", "The Brimstone", "Soldier 11"),
    ("Weapon_S_1051", "Kraken's Cradle", "Yidhari"),
    ("Weapon_S_1071", "Tusks of Fury", "Caesar"),
    ("Weapon_S_1091", "Hailstorm Shrine", "Miyabi"),
    ("Weapon_S_1101", "Hellfire Gears", "Koleda"),
    ("Weapon_S_1141", "The Restrained", "Lycaon"),
    ("Weapon_S_1161", "Blazing Laurel", "Lighter"),
    ("Weapon_S_1171", "Flamemaker Shaker", "Burnice"),
    ("Weapon_S_1181", "Fusion Compiler", "Grace"),
    ("Weapon_S_1191", "Deep Sea Visitor", "Ellen"),
    ("Weapon_S_1201", "Zanshin Herb Case", "Harumasa"),
    ("Weapon_S_1211", "Weeping Cradle", "Rina"),
    ("Weapon_S_1221", "Timeweaver", "Yanagi"),
    ("Weapon_S_1241", "Riot Suppressor Mark VI", "Zhu Yuan"),
    ("Weapon_S_1251", "Ice-Jade Teapot", "Qingyi"),
    ("Weapon_S_1261", "Sharpened Stinger", "Jane Doe"),
    ("Weapon_S_1291", "Myriad Eclipse", "Hugo Vlad"),
    ("Weapon_S_1301", "Bellicose Blaze", "Orphie & Magus"),
    ("Weapon_S_1311", "Elegant Vanity", "Astra"),
    ("Weapon_S_1321", "Heartstring Nocturne", "Evelyn"),
    ("Weapon_S_1331", "Flight of Fancy", "Vivian"),
    ("Weapon_S_1341", "Half-Sugar Bunny", "Zhao"),
    ("Weapon_S_1361", "Spectral Gaze", "Trigger"),
    ("Weapon_S_1371", "Qingming Birdcage", "Yixuan"),
    ("Weapon_S_1381", "Severed Innocence", "Soldier 0 - Anby"),
    ("Weapon_S_1391", "Roaring Fur-nace", "Ju Fufu"),
    ("Weapon_S_1401", "Practiced Perfection", "Alice"),
    ("Weapon_S_1411", "Metanukimorphosis", "Yuzuha"),
    ("Weapon_S_1431", "Cloudcleave Radiance", "Ye Shunguang"),
    ("Weapon_S_1451", "Dreamlit Hearth", "Lucia"),
    ("Weapon_S_1461", "Cordis Germina", "Seed"),
    ("Weapon_S_1471", "Wrathful Vajra", "Banyue"),
    ("Weapon_S_1481", "Yesterday Calls", "Dialyn"),
    ("Weapon_S_1491", "Thoughtbop", "Sunna"),
    ("Weapon_S_1501", "Angel in the Shell", "Aria"),
    ("Weapon_S_1511", "Neon Fantasies", "Nangong Yu"),
    ("Weapon_S_1521", "Serpentine Seeker", "Cissia"),
    ("Weapon_S_1531", "Starlight Rider Faceplate", "Starlight - Billy"),
    ("Weapon_S_1541", "Frostfall Sickle", "Promeia"),
    ("Weapon_S_1551", "Sol Exuvia", ""),
    ("Weapon_S_1561", "Joyau Dore", "Velina"),
    ("Weapon_S_1571", "Chief Sidekick", "Norma"),
    ("Weapon_S_1581", "Ode of Resurrected Wings", "Remielle"),
    ("Weapon_S_1591", "Knight's Extolment", "Sigrid"),
    ("Weapon_S_1601", "", "Sunbringer"),
    ("Weapon_S_1611", "Crimson Thirst", "Claret"),
    ("Weapon_S_1621", "Crimson Moon Casket", "Roxy Ifrita Pryce"),
    ("Weapon_S_1631", "Incarcerating Grip", "Severian"),
    ("Weapon_S_1641", "Plume of Rebirth", "Phoenix"),
    ("Weapon_S_1651", "", "Kafka"),
    ("Weapon_S_1661", "", "Robin"),
];

const BOSS_STEMS: &[&str] = &[
    "bellum", "blackmazingergoldenbomb", "boringmachine", "complexcorrupted",
    "covenantguardian", "geppetto", "hollowvenger", "hugovlad", "isolde",
    "isoldethedefiler", "janedoe", "materialhandler", "mentormevorakh",
    "metalgorilla", "molttarasquemixer", "mors", "namelessone", "nineveh",
    "norano", "notoriousdeadendbutcher", "notoriousmarionette", "notoriouspompey",
    "palicus", "piledriver", "pompey", "pulchra", "sacrificebringer", "sobek",
    "symbioticetherealsinner", "tarasquemixer", "typhondestroyer", "tyrantpompey",
    "unagiillusion", "vessel", "wanderinghunter", "zeromazingergoldenbomb",
];

const NPC_OBJECT_STEMS: &[&str] = &[
    "a", "airdropbox", "arcadeboard", "bossfishonhook", "centralcomputinghub",
    "colorbossfishonhook", "data", "destroy", "dice", "domainoccupy", "dummy",
    "hddcar", "hello", "hellocar", "key", "keycar", "levelkeypoint", "mainmecha",
    "questshowareatpoint", "share_gameboy", "share_phone", "targetpoint",
    "teleport", "trash", "typeaid",
];

const NPC_COMBAT_TOKENS: &[&str] = &[
    "soldier", "solider", "jaeger", "patroller", "securityoperative", "thug",
    "centurion", "materialhandler", "mazinger", "goldenbomb", "strangephan", "vesper",
];

const MINIGAME_TOKENS: &[&str] = &[
    "sidescroll", "cardsidescroll", "pinball", "autobattle", "defensebattle", "surfing",
    "musicbattle", "mindmaze", "savearia", "summerbattle", "shootingrange", "virtualstage",
    "autochess", "knockout", "megarobot", "platformer",
];

struct CatRx {
    char_re: Regex,
    bangboo_re: Regex,
    w_rank: Regex,
    dup_num: Regex,
    paren_tail: Regex,
    ws: Regex,
    alpha_head: Regex,
    sib_stem: Regex,
    mon_sfx: Regex,
    glued: Vec<(Regex, &'static str)>,
}

fn cat_rx() -> &'static CatRx {
    static RX: OnceLock<CatRx> = OnceLock::new();
    RX.get_or_init(|| CatRx {
        char_re: Regex::new(r"^Avatar_(Male|Female)_Size(\d+)_(.+)$").unwrap(),
        bangboo_re: Regex::new(r"^(?:Avatar_)?Bangboo_(.+)$").unwrap(),
        w_rank: Regex::new(r"^Weapon_([ABS])_").unwrap(),
        dup_num: Regex::new(r"^(.+)_(\d+)$").unwrap(),
        paren_tail: Regex::new(r"\s*\([^)]*\)$").unwrap(),
        ws: Regex::new(r"\s+").unwrap(),
        alpha_head: Regex::new(r"^[a-z]+").unwrap(),
        sib_stem: Regex::new(r"^([A-Z][a-z]+)[A-Z].*$").unwrap(),
        mon_sfx: Regex::new(r"(?:grey|pro|red|purple|slime)+$").unwrap(),
        glued: vec![
            (Regex::new(r"\bIrisofthe\b").unwrap(), "Iris of the"),
            (Regex::new(r"\bTrailsof\b").unwrap(), "Trails of"),
            (Regex::new(r"\bOfthe\b").unwrap(), "of the"),
            (Regex::new(r"\bAndthe\b").unwrap(), "and the"),
            (Regex::new(r"\bIsoldethe\b").unwrap(), "Isolde the"),
            (Regex::new(r"\bHACMecha\b").unwrap(), "HAC Mecha"),
            (Regex::new(r"\bLAAndroid\b").unwrap(), "LA Android"),
            (Regex::new(r"\bUAVRaven\b").unwrap(), "UAV Raven"),
            (Regex::new(r"\bUVARaven\b").unwrap(), "UVA Raven"),
            (Regex::new(r"\bNPCWorksite\b").unwrap(), "NPC Worksite"),
            (Regex::new(r"\bSolider\b").unwrap(), "Soldier"),
        ],
    })
}

fn alias_lookup(raw: &str) -> Option<&'static str> {
    CHAR_CODENAME_ALIASES.iter().find(|(k, _)| *k == raw).map(|(_, v)| *v)
}

fn full_name_lookup(raw: &str) -> Option<&'static str> {
    CHAR_FULL_NAMES.iter().find(|(k, _)| *k == raw).map(|(_, v)| *v)
}

/// Return the verified full character name for `cid` if present in `CHAR_FULL_NAMES`.
pub fn char_full_name(cid: &str) -> &'static str {
    parse_char(cid).and_then(|(_, _, raw)| full_name_lookup(raw)).unwrap_or("")
}

/// Return `(wengine_id, wengine_name)` for an agent character ID if known.
pub fn get_agent_signature_wengine(
    char_id: &str,
    wmap: &HashMap<String, (String, String)>,
) -> Option<(String, String)> {
    let (_, _, raw) = parse_char(char_id)?;
    let alias = alias_lookup(raw).map(str::to_string).unwrap_or_else(|| split_camel(raw));
    let full = full_name_lookup(raw).unwrap_or("");
    let mut keys = HashSet::new();
    for s in [raw, alias.as_str(), full] {
        let low = s.to_lowercase();
        if !low.is_empty() {
            keys.insert(low);
        }
    }
    let mut matches: Vec<(i32, String, String)> = Vec::new();
    for (wid, (wname, owner)) in wmap {
        if owner.is_empty() || wname.is_empty() {
            continue;
        }
        let ol = owner.to_lowercase();
        let hit = keys.contains(&ol)
            || keys.iter().any(|k| !k.is_empty() && (ol.starts_with(k.as_str()) || k.ends_with(&format!(" {ol}"))));
        if hit {
            let prio = if wid.starts_with("Weapon_S_") { 0 } else { 1 };
            matches.push((prio, wid.clone(), wname.clone()));
        }
    }
    matches.sort();
    matches.into_iter().next().map(|(_, wid, wn)| (wid, wn))
}

fn alt_parent_lookup(raw: &str) -> Option<&'static str> {
    CHAR_ALT_FORM_PARENTS.iter().find(|(k, _)| *k == raw).map(|(_, v)| *v)
}

fn group_priority(grp: &str) -> i32 {
    match grp {
        "W-Engines — S-Rank" => 0,
        "W-Engines — A-Rank" => 1,
        "W-Engines — B-Rank" => 2,
        "W-Engines" => 3,
        "Belle Accessories" => 4,
        "Wise Accessories" => 5,
        "Items" => 6,
        "Devices & Interactables" => 7,
        "Destructibles" => 8,
        "Props — Main City" => 9,
        "Props — Skyscraper / Hollow" => 10,
        "Props — Common / Shared" => 11,
        "Props — Bangboo Park" => 12,
        "Props — Pickups & Level Items" => 13,
        "Props — Minigames & Events" => 14,
        "Props — Misc & Story" => 15,
        _ => 99,
    }
}

/// Exact lookaround-free equivalent of Python `split_camel`.
pub fn split_camel(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut s = String::with_capacity(text.len() + 8);
    for i in 0..chars.len() {
        if i > 0 {
            let prev = chars[i - 1];
            let cur = chars[i];
            let cond1 = (prev.is_ascii_lowercase() || prev.is_ascii_digit()) && cur.is_ascii_uppercase();
            let cond2 = prev.is_ascii_uppercase()
                && cur.is_ascii_uppercase()
                && i + 1 < chars.len()
                && chars[i + 1].is_ascii_lowercase();
            if cond1 || cond2 {
                s.push(' ');
            }
        }
        s.push(chars[i]);
    }
    let mut out = s.trim().to_string();
    for (rx, rep) in &cat_rx().glued {
        out = rx.replace_all(&out, *rep).into_owned();
    }
    cat_rx().ws.replace_all(&out, " ").trim().to_string()
}

fn parse_char(cid: &str) -> Option<(&str, &str, &str)> {
    let cap = cat_rx().char_re.captures(cid)?;
    Some((cap.get(1)?.as_str(), cap.get(2)?.as_str(), cap.get(3)?.as_str()))
}

fn raw_token_classify(tok: &str) -> &'static str {
    let low = tok.to_lowercase();
    if ATTACHMENT_TOKENS.contains(&low.as_str()) {
        return "attachment";
    }
    if COMPANION_TOKENS.contains(&low.as_str()) {
        return "companion";
    }
    if let Some(m) = cat_rx().alpha_head.find(&low) {
        if COMPANION_TOKENS.contains(&m.as_str()) {
            return "companion";
        }
    }
    ""
}

fn is_renamed_alias(raw: &str, alias: &str) -> bool {
    split_camel(raw).to_lowercase().replace(' ', "") != alias.to_lowercase().replace(' ', "")
}

pub fn load_runtime_wengine_names(textmap_names_path: Option<&Path>) -> HashMap<String, (String, String)> {
    let mut merged: HashMap<String, (String, String)> = WENGINE_CATALOG
        .iter()
        .map(|(id, nm, ow)| ((*id).to_string(), ((*nm).to_string(), (*ow).to_string())))
        .collect();
    if let Some(p) = textmap_names_path {
        if let Ok(raw) = fs::read_to_string(p) {
            if let Ok(Value::Object(doc)) = serde_json::from_str::<Value>(&raw) {
                if let Some(Value::Object(raw_w)) = doc.get("wengines") {
                    for (wid, val) in raw_w {
                        let Some(obj) = val.as_object() else { continue };
                        let nm = obj.get("name").and_then(Value::as_str).unwrap_or("").trim();
                        let ow = obj.get("owner").and_then(Value::as_str).unwrap_or("").trim();
                        if !nm.is_empty() && !merged.contains_key(wid) {
                            merged.insert(wid.clone(), (nm.to_string(), ow.to_string()));
                        } else if !nm.is_empty() {
                            if let Some(cur) = merged.get_mut(wid) {
                                if cur.0.is_empty() {
                                    cur.0 = nm.to_string();
                                    if cur.1.is_empty() {
                                        cur.1 = ow.to_string();
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    merged
}

pub fn wengine_display_name(wid: &str, wmap: &HashMap<String, (String, String)>) -> String {
    let rank = cat_rx()
        .w_rank
        .captures(wid)
        .and_then(|c| c.get(1))
        .map(|m| m.as_str())
        .unwrap_or("");
    if let Some((wname, owner)) = wmap.get(wid) {
        if !wname.is_empty() {
            let tag = if !rank.is_empty() { format!("[{rank}] {wname}") } else { wname.clone() };
            return if !owner.is_empty() { format!("{tag} — {owner}") } else { tag };
        }
        if !owner.is_empty() {
            let stripped = cat_rx().w_rank.replace(wid, "").replace('_', " ");
            let base = split_camel(&stripped);
            let tag = if !rank.is_empty() { format!("[{rank}] {base}") } else { base };
            return format!("{tag} — {owner}");
        }
    }
    let clean = split_camel(&wid.strip_prefix("Weapon_").unwrap_or(wid).replace('_', " "));
    if !rank.is_empty() && !clean.starts_with(rank) {
        format!("[{rank}] {clean}")
    } else {
        clean
    }
}

pub fn display_name(cid: &str, base_id: Option<&str>) -> String {
    if let Some(cap) = cat_rx().bangboo_re.captures(cid) {
        let g1 = cap.get(1).map(|m| m.as_str()).unwrap_or("");
        let trimmed = g1.strip_suffix("001").unwrap_or(g1);
        let raw_bb = if trimmed.is_empty() { g1 } else { trimmed };
        return format!("{} (Bangboo)", split_camel(&raw_bb.replace('_', " ")));
    }
    if let Some((_g, _s, raw)) = parse_char(cid) {
        if let Some(bid) = base_id {
            if bid != cid {
                if let Some((_bg, _bs, braw)) = parse_char(bid) {
                    let bdisp = display_name(bid, None);
                    let paren_braw = format!("({braw})");
                    let base_clean = if bdisp.contains(&paren_braw) {
                        cat_rx().paren_tail.replace(&bdisp, "").trim().to_string()
                    } else {
                        bdisp
                    };
                    let raw_l = raw.to_lowercase();
                    let braw_l = braw.to_lowercase();
                    let raw_n = raw.replace('_', "").to_lowercase();
                    let braw_n = braw.replace('_', "").to_lowercase();
                    let rest = if raw_l.starts_with(&braw_l) && raw.len() > braw.len() {
                        split_camel(&raw[braw.len()..].trim_start_matches('_').replace('_', " "))
                    } else if raw_n.starts_with(&braw_n) && raw_n.len() > braw_n.len() {
                        let raw_nous = raw.replace('_', "");
                        split_camel(&raw_nous[braw.replace('_', "").len()..])
                    } else {
                        split_camel(&raw.replace('_', " "))
                    };
                    return if is_renamed_alias(braw, &base_clean) {
                        format!("{base_clean} — {rest} ({braw})")
                    } else {
                        format!("{base_clean} — {rest}")
                    };
                }
            }
        }
        if let Some(alias) = alias_lookup(raw) {
            return if is_renamed_alias(raw, alias) {
                format!("{alias} ({raw})")
            } else {
                alias.to_string()
            };
        }
        let mut best_ak: Option<(&'static str, &'static str)> = None;
        for &(ak, al) in CHAR_CODENAME_ALIASES {
            if raw.len() > ak.len() && raw.starts_with(ak) {
                let next = raw.as_bytes()[ak.len()];
                if next == b'_' || next.is_ascii_uppercase() {
                    if best_ak.map(|(b, _)| ak.len() > b.len()).unwrap_or(true) {
                        best_ak = Some((ak, al));
                    }
                }
            }
        }
        if let Some((ak, alias)) = best_ak {
            let rest = split_camel(&raw[ak.len()..].trim_start_matches('_').replace('_', " "));
            return if is_renamed_alias(ak, alias) {
                format!("{alias} — {rest} ({raw})")
            } else {
                format!("{alias} — {rest}")
            };
        }
        if let Some((head, tail)) = raw.split_once('_') {
            return format!("{} — {}", split_camel(head), split_camel(&tail.replace('_', " ")));
        }
        return split_camel(raw);
    }
    split_camel(&cid.strip_prefix("Avatar_").unwrap_or(cid).replace('_', " "))
}

pub fn short_child_label(cid: &str, parent_id: Option<&str>, kind: &str) -> String {
    let full = display_name(cid, if kind != "alt_form" { parent_id } else { None });
    if kind == "alt_form" {
        return format!("{} (Alt Form)", display_name(cid, None));
    }
    if let Some(pid) = parent_id {
        if let (Some((_, _, r)), Some((_, _, pr))) = (parse_char(cid), parse_char(pid)) {
            let rl = r.to_lowercase();
            let prl = pr.to_lowercase();
            let rn = r.replace('_', "").to_lowercase();
            let prn = pr.replace('_', "").to_lowercase();
            let rest = if rl.starts_with(&prl) && r.len() > pr.len() {
                split_camel(&r[pr.len()..].trim_start_matches('_').replace('_', " "))
            } else if rn.starts_with(&prn) && rn.len() > prn.len() {
                let r_nous = r.replace('_', "");
                split_camel(&r_nous[pr.replace('_', "").len()..])
            } else {
                String::new()
            };
            if !rest.is_empty() {
                return match kind {
                    "companion" => format!("{rest} (Companion)"),
                    "attachment" => format!("{rest} (Weapon / Part)"),
                    _ => rest,
                };
            }
        }
    }
    if let Some((_, tail_raw)) = full.split_once(" — ") {
        let tail = cat_rx().paren_tail.replace(tail_raw, "").trim().to_string();
        return match kind {
            "companion" => format!("{tail} (Companion)"),
            "attachment" => format!("{tail} (Weapon / Part)"),
            _ => tail,
        };
    }
    full
}

fn entry_len_arr(e: &Value, k: &str) -> usize {
    e.get(k).and_then(Value::as_array).map(|a| a.len()).unwrap_or(0)
}

fn entry_i64(e: &Value, k: &str) -> i64 {
    e.get(k).and_then(|v| v.as_i64().or_else(|| v.as_f64().map(|f| f as i64))).unwrap_or(0)
}

fn entry_has_model(e: &Value) -> bool {
    entry_len_arr(e, "mesh_blks") > 0 || entry_len_arr(e, "extra_cabs") > 0 || entry_i64(e, "embedded_meshes") > 0
}

pub fn find_variant_bases(index: &Map<String, Value>) -> HashMap<String, String> {
    let mut parsed: Vec<(String, String, String, String)> = Vec::new();
    let mut by_name_ci: HashMap<String, Vec<String>> = HashMap::new();
    for n in index.keys() {
        if let Some((g, s, nm)) = parse_char(n) {
            parsed.push((n.clone(), g.to_string(), s.to_string(), nm.to_string()));
            by_name_ci.entry(nm.to_lowercase()).or_default().push(n.clone());
        }
    }
    let mut out = HashMap::new();
    for (n, g, s, nm) in &parsed {
        let nm_nous = nm.replace('_', "");
        let mut best: Option<&str> = None;
        let mut best_blen: isize = -1;
        for (b, bg, bs, bnm) in &parsed {
            if b == n || bg != g || bs != s || bnm.len() >= nm.len() {
                continue;
            }
            let direct_ok = nm.starts_with(bnm.as_str()) && {
                let c = nm.as_bytes()[bnm.len()];
                c == b'_' || c.is_ascii_uppercase()
            };
            let nous_ok = !direct_ok
                && nm_nous.starts_with(bnm.as_str())
                && nm_nous.len() > bnm.len()
                && nm_nous.as_bytes()[bnm.len()].is_ascii_uppercase();
            if (direct_ok || nous_ok) && (bnm.len() as isize) > best_blen {
                best = Some(b.as_str());
                best_blen = bnm.len() as isize;
            }
        }
        if let Some(b) = best {
            out.insert(n.clone(), b.to_string());
            continue;
        }
        let nm_low = nm.to_lowercase();
        for &sfx in ATTACHMENT_SUFFIXES.iter().chain(COMPANION_TOKENS.iter()) {
            let sfx_l = sfx.to_lowercase();
            if nm.len() > sfx.len() && nm_low.ends_with(&sfx_l) {
                let stem = nm[..nm.len() - sfx.len()].trim_end_matches('_').to_lowercase();
                if let Some(cands) = by_name_ci.get(&stem) {
                    let filt: Vec<&String> = cands.iter().filter(|b| *b != n).collect();
                    if filt.len() == 1 {
                        out.insert(n.clone(), filt[0].clone());
                        break;
                    }
                }
            }
        }
    }
    out
}

#[derive(Debug, Clone)]
struct FamMeta {
    family_key: String,
    family_display: String,
    family_root: String,
    base_id: Option<String>,
    is_alt: bool,
    is_alt_skin: bool,
    rel_kind: &'static str,
    tier: i32,
}

fn find_family_roots(index: &Map<String, Value>, bases: &HashMap<String, String>) -> HashMap<String, FamMeta> {
    let mut by_raw: HashMap<&str, Vec<&String>> = HashMap::new();
    for cid in index.keys() {
        if let Some((_, _, raw)) = parse_char(cid) {
            by_raw.entry(raw).or_default().push(cid);
        }
    }
    let alt_parent_id = |cid: &str| -> Option<String> {
        let (_, _, raw) = parse_char(cid)?;
        let target_raw = alt_parent_lookup(raw)?;
        by_raw.get(target_raw)?.first().map(|s| (*s).clone())
    };
    let chain_root = |cid: &str| -> String {
        let mut cur = cid.to_string();
        let mut seen = HashSet::new();
        while let Some(b) = bases.get(&cur) {
            if !seen.insert(b.clone()) {
                break;
            }
            cur = b.clone();
        }
        cur
    };

    let mut sibling_groups: HashMap<(String, String, String), Vec<String>> = HashMap::new();
    for cid in index.keys() {
        if bases.contains_key(cid) || cat_rx().bangboo_re.is_match(cid) {
            continue;
        }
        let Some((g, s, raw)) = parse_char(cid) else { continue };
        if alt_parent_id(cid).is_some() {
            continue;
        }
        if let Some(cap) = cat_rx().sib_stem.captures(raw) {
            sibling_groups
                .entry((g.to_string(), s.to_string(), cap[1].to_string()))
                .or_default()
                .push(cid.clone());
        }
    }

    let mut sibling_primary: HashMap<String, String> = HashMap::new();
    let mut sibling_stem_of: HashMap<String, String> = HashMap::new();
    for ((_, _, stem), members) in sibling_groups {
        if members.len() < 2 {
            continue;
        }
        let prim = members
            .iter()
            .max_by(|a, b| {
                let ra = {
                    let e = index.get(*a).unwrap_or(&Value::Null);
                    let anims = entry_len_arr(e, "anim_keys");
                    let meshes = entry_len_arr(e, "mesh_blks") + entry_i64(e, "embedded_meshes").max(0) as usize + entry_len_arr(e, "extra_cabs");
                    let last = a.bytes().last().map(|c| -(c as i32)).unwrap_or(0);
                    (if anims > 0 { 1 } else { 0 }, anims, meshes, last, a.as_str())
                };
                let rb = {
                    let e = index.get(*b).unwrap_or(&Value::Null);
                    let anims = entry_len_arr(e, "anim_keys");
                    let meshes = entry_len_arr(e, "mesh_blks") + entry_i64(e, "embedded_meshes").max(0) as usize + entry_len_arr(e, "extra_cabs");
                    let last = b.bytes().last().map(|c| -(c as i32)).unwrap_or(0);
                    (if anims > 0 { 1 } else { 0 }, anims, meshes, last, b.as_str())
                };
                ra.cmp(&rb)
            })
            .cloned()
            .unwrap();
        for mc in members {
            sibling_primary.insert(mc.clone(), prim.clone());
            sibling_stem_of.insert(mc, stem.clone());
        }
    }

    let mut out = HashMap::new();
    for (cid, e) in index {
        if cat_rx().bangboo_re.is_match(cid) {
            continue;
        }
        let base_id = bases.get(cid).cloned();
        let root_id = chain_root(cid);
        let alt_top = alt_parent_id(&root_id);
        let (is_alt, is_alt_skin, family_root) = if let Some(ref at) = alt_top {
            if cid == &root_id { (true, false, at.clone()) } else { (false, true, at.clone()) }
        } else if let Some(sp) = sibling_primary.get(&root_id) {
            (false, false, sp.clone())
        } else {
            (false, false, root_id.clone())
        };

        let p_fam = parse_char(&family_root);
        let fam_display = if let Some(fstem) = sibling_stem_of.get(&family_root) {
            alias_lookup(fstem).map(str::to_string).unwrap_or_else(|| split_camel(fstem))
        } else if p_fam.map(|x| x.2 == "AriaIdol").unwrap_or(false) {
            "Aria".to_string()
        } else if p_fam.map(|x| x.2 == "Sunbringer").unwrap_or(false) {
            "Sunbringer".to_string()
        } else if let Some((_, _, fr)) = p_fam {
            alias_lookup(fr).map(str::to_string).unwrap_or_else(|| split_camel(fr))
        } else {
            display_name(&family_root, None)
        };
        let fam_key = fam_display.to_lowercase();

        let p_cur = parse_char(cid);
        let mut rel_kind: &'static str = "";
        let ref_parent = if base_id.is_some()
            && p_fam.is_some()
            && p_cur.is_some()
            && p_cur.unwrap().2.to_lowercase().starts_with(&p_fam.unwrap().2.to_lowercase())
        {
            Some(family_root.as_str())
        } else {
            base_id.as_deref()
        };
        if let (Some(rp), Some((_, _, cr))) = (ref_parent, p_cur) {
            let tail = if let Some((_, _, pr)) = parse_char(rp) {
                if cr.to_lowercase().starts_with(&pr.to_lowercase()) {
                    cr[pr.len()..].trim_start_matches('_')
                } else {
                    cr
                }
            } else {
                cr
            };
            for tok in tail.split('_').filter(|t| !t.is_empty()) {
                let rk = raw_token_classify(tok);
                if rk == "attachment" {
                    rel_kind = "attachment";
                    break;
                }
                if rk == "companion" {
                    rel_kind = "companion";
                }
            }
            if rel_kind.is_empty() {
                let rk = raw_token_classify(&tail.replace('_', ""));
                if !rk.is_empty() {
                    rel_kind = rk;
                }
            }
        }

        let has_model = entry_has_model(e);
        let anim_n = entry_len_arr(e, "anim_keys");
        let tier = if cid == &family_root {
            0
        } else if rel_kind == "attachment" {
            5
        } else if rel_kind == "companion" {
            4
        } else if is_alt {
            2
        } else if is_alt_skin {
            3
        } else if base_id.is_some() || (sibling_primary.contains_key(&root_id) && cid != &family_root) {
            1
        } else if !has_model && anim_n == 0 {
            6
        } else {
            0
        };

        let resolved_base = base_id.or_else(|| {
            if is_alt {
                alt_top
            } else if sibling_primary.contains_key(cid) && cid != &family_root {
                Some(family_root.clone())
            } else {
                None
            }
        });
        out.insert(
            cid.clone(),
            FamMeta {
                family_key: fam_key,
                family_display: fam_display,
                family_root,
                base_id: resolved_base,
                is_alt,
                is_alt_skin,
                rel_kind,
                tier,
            },
        );
    }
    out
}

pub fn apply_variant_animations(index: &mut Map<String, Value>) {
    let bases = find_variant_bases(index);
    let fam = find_family_roots(index, &bases);
    let mut updates: Vec<(String, Vec<Value>, Vec<Value>, Option<usize>, String)> = Vec::new();
    for (vid, fmeta) in &fam {
        if fmeta.rel_kind == "attachment" || fmeta.rel_kind == "companion" || fmeta.is_alt {
            continue;
        }
        let bid = bases.get(vid).cloned().or_else(|| {
            if fmeta.family_root != *vid { Some(fmeta.family_root.clone()) } else { None }
        });
        let Some(bid) = bid else { continue };
        let (Some(v), Some(b)) = (index.get(vid), index.get(&bid)) else { continue };
        if !v.is_object() || !b.is_object() {
            continue;
        }
        let b_blks = b.get("anim_blks").and_then(Value::as_array).cloned().unwrap_or_default();
        let b_keys = b.get("anim_keys").and_then(Value::as_array).cloned().unwrap_or_default();
        if b_blks.is_empty() && b_keys.is_empty() {
            continue;
        }
        let v_blks = v.get("anim_blks").and_then(Value::as_array).cloned().unwrap_or_default();
        let v_keys = v.get("anim_keys").and_then(Value::as_array).cloned().unwrap_or_default();
        if !v_blks.is_empty() || !v_keys.is_empty() {
            if !(v_keys.len() < 15 && b_keys.len() > v_keys.len()) {
                continue;
            }
            let dedup = |a: Vec<Value>, b: Vec<Value>| -> Vec<Value> {
                let mut seen = HashSet::new();
                let mut out = Vec::new();
                for item in a.into_iter().chain(b) {
                    if let Some(s) = item.as_str() {
                        if seen.insert(s.to_string()) {
                            out.push(item);
                        }
                    } else {
                        out.push(item);
                    }
                }
                out
            };
            let mb = dedup(v_blks.clone(), b_blks);
            let mk = dedup(v_keys.clone(), b_keys);
            if mk.len() <= v_keys.len() && mb.len() <= v_blks.len() {
                continue;
            }
            let cnt = mk.len();
            updates.push((vid.clone(), mb, mk, Some(cnt), bid));
        } else {
            updates.push((vid.clone(), b_blks, b_keys, None, bid));
        }
    }
    for (vid, mb, mk, cnt, bid) in updates {
        if let Some(obj) = index.get_mut(&vid).and_then(Value::as_object_mut) {
            obj.insert("anim_blks".to_string(), Value::Array(mb));
            obj.insert("anim_keys".to_string(), Value::Array(mk));
            if let Some(c) = cnt {
                obj.insert("anim_count".to_string(), json!(c));
            }
            obj.insert("anim_inherited_from".to_string(), Value::String(bid));
        }
    }
}

pub fn classify_characters(index: &Map<String, Value>) -> BTreeMap<String, Value> {
    let bases = find_variant_bases(index);
    let fam_info = find_family_roots(index, &bases);
    let cabs_by_id: HashMap<&str, usize> = index
        .iter()
        .map(|(k, v)| (k.as_str(), entry_len_arr(v, "extra_cabs")))
        .collect();

    let mut out = BTreeMap::new();
    for (cid, entry) in index {
        let mesh_n = entry_len_arr(entry, "mesh_blks");
        let extra_cabs_n = entry_len_arr(entry, "extra_cabs");
        let emb_n = entry_i64(entry, "embedded_meshes");
        let has_model = mesh_n > 0 || extra_cabs_n > 0 || emb_n > 0;
        let anim_n = entry_len_arr(entry, "anim_keys");
        let inherited = entry.get("anim_inherited_from").cloned().unwrap_or(Value::Null);
        let has_inherited = !inherited.is_null() && inherited.as_str().map(|s| !s.is_empty()).unwrap_or(true);
        let own_anims = if has_inherited { 0 } else { anim_n };
        let base = bases.get(cid).cloned();
        let fmeta = fam_info.get(cid);
        let p = parse_char(cid);

        let (kind, parent_id, fam_key, fam_display, fam_root, tier) = if cat_rx().bangboo_re.is_match(cid) {
            let d = display_name(cid, None);
            ("bangboo", None, d.to_lowercase(), d, cid.clone(), 0)
        } else {
            let pid = fmeta.and_then(|f| f.base_id.clone()).or_else(|| base.clone());
            let d_fb = display_name(cid, None);
            let fk = fmeta.map(|f| f.family_key.clone()).unwrap_or_else(|| d_fb.to_lowercase());
            let fd = fmeta.map(|f| f.family_display.clone()).unwrap_or(d_fb);
            let fr = fmeta.map(|f| f.family_root.clone()).unwrap_or_else(|| cid.clone());
            let tr = fmeta.map(|f| f.tier).unwrap_or(0);
            let rk = fmeta.map(|f| f.rel_kind).unwrap_or("");
            let is_alt = fmeta.map(|f| f.is_alt).unwrap_or(false);
            let is_proxy = parse_char(&fr).map(|x| CHAR_PROXY_STEMS.contains(&x.2)).unwrap_or(false);
            let knd = if !has_model && anim_n == 0 {
                "stub"
            } else if rk == "attachment" {
                "attachment"
            } else if rk == "companion" {
                "companion"
            } else if is_alt {
                "alt_form"
            } else if pid.is_some() && fr != *cid {
                "variant"
            } else if is_proxy {
                "proxy"
            } else if own_anims >= FULL_ANIM_THRESHOLD {
                "character"
            } else if own_anims > 0 {
                "limited"
            } else {
                "model"
            };
            (knd, pid, fk, fd, fr, tr)
        };

        let mut issues: Vec<String> = Vec::new();
        if kind == "stub" {
            issues.push("empty stub (no mesh or animation data)".to_string());
        } else {
            if !has_model {
                issues.push("no model/mesh data found in index".to_string());
            }
            if kind != "attachment" && kind != "companion" {
                if kind == "variant" && anim_n == 0 {
                    issues.push("base character has no animations to inherit".to_string());
                } else if (kind == "limited" || kind == "model") && anim_n == 0 {
                    issues.push("no animation clips found".to_string());
                }
            }
            if kind == "limited" {
                issues.push(format!("only {own_anims} animation clips (full sets have {FULL_ANIM_THRESHOLD}+)"));
            }
            if matches!(kind, "character" | "proxy" | "alt_form" | "limited") && mesh_n == 1 && extra_cabs_n == 1 {
                let has_fuller = bases
                    .iter()
                    .any(|(ocid, b)| b == cid && cabs_by_id.get(ocid.as_str()).copied().unwrap_or(0) > 1);
                if has_fuller {
                    issues.push("only 1 mesh CAB in base prefab; exporter will fall back to fuller variant if needed".to_string());
                }
            }
        }

        let cand_disp_base = base.as_deref().or_else(|| if cid != &fam_root { parent_id.as_deref() } else { None });
        let disp_base = cand_disp_base.and_then(|cb| {
            if cb != cid && matches!(kind, "variant" | "companion" | "attachment") {
                if let (Some((_, _, r)), Some((_, _, br))) = (p, parse_char(cb)) {
                    if r.replace('_', "").to_lowercase().starts_with(&br.replace('_', "").to_lowercase()) {
                        return Some(cb);
                    }
                }
            }
            None
        });
        let disp = display_name(cid, disp_base);
        let p_fam_root = parse_char(&fam_root);
        let fam_prefix_ok = p.is_some()
            && p_fam_root.is_some()
            && p.unwrap().2.replace('_', "").to_lowercase().starts_with(&p_fam_root.unwrap().2.replace('_', "").to_lowercase());
        let short_parent = if base.is_some() && fam_root != *cid && base.as_deref() != Some(&fam_root) && matches!(kind, "variant" | "companion" | "attachment") && fam_prefix_ok {
            Some(fam_root.as_str())
        } else {
            parent_id.as_deref().or(base.as_deref())
        };
        let is_alt_skin = fmeta.map(|f| f.is_alt_skin).unwrap_or(false);
        let short_lbl = if cid == &fam_root {
            disp.clone()
        } else if kind == "alt_form" {
            short_child_label(cid, short_parent, kind)
        } else if is_alt_skin && base.is_some() {
            let b = base.as_deref().unwrap();
            let bd = display_name(b, None);
            let base_clean = cat_rx().paren_tail.replace(&bd, "").trim().to_string();
            let tail_lbl = short_child_label(cid, Some(b), kind);
            format!("{base_clean} — {tail_lbl}")
        } else {
            let p_sp = short_parent.and_then(parse_char);
            if let (Some((_, _, spr)), Some((_, _, r))) = (p_sp, p) {
                if !r.replace('_', "").to_lowercase().starts_with(&spr.replace('_', "").to_lowercase()) {
                    let pa_root = base.as_deref().and_then(parse_char).and_then(|x| alt_parent_lookup(x.2));
                    if pa_root == Some("AriaIdol") && r.starts_with("Aria") {
                        let sl = split_camel(&r[4..]);
                        if let Some(rest) = sl.strip_prefix("Robot ") {
                            format!("Robot — {}", rest.trim())
                        } else {
                            sl
                        }
                    } else {
                        disp.clone()
                    }
                } else {
                    short_child_label(cid, short_parent, kind)
                }
            } else {
                short_child_label(cid, short_parent, kind)
            }
        };

        let out_base = base.or_else(|| if cid != &fam_root { parent_id } else { None });
        out.insert(
            cid.clone(),
            json!({
                "id": cid,
                "display": disp,
                "short_label": short_lbl,
                "kind": kind,
                "base": out_base,
                "family_key": fam_key,
                "family_display": fam_display,
                "family_root": fam_root,
                "mesh_count": mesh_n,
                "embedded_meshes": emb_n,
                "has_model": has_model,
                "anim_count": anim_n,
                "anim_inherited_from": inherited,
                "issues": issues,
                "sort": [fam_key, tier, disp.to_lowercase()],
            }),
        );
    }
    out
}

fn val_sort_tuple(v: &Value) -> (String, i64, String) {
    let arr = v.get("sort").and_then(Value::as_array);
    if let Some(a) = arr {
        (
            a.first().and_then(Value::as_str).unwrap_or("").to_string(),
            a.get(1).and_then(Value::as_i64).unwrap_or(0),
            a.get(2).and_then(Value::as_str).unwrap_or("").to_string(),
        )
    } else {
        (String::new(), 0, String::new())
    }
}

fn build_nested_tree_children(members: &[Value], primary: &Value) -> Vec<Value> {
    let root_id = primary.get("id").and_then(Value::as_str).unwrap_or("");
    let is_sunbringer = parse_char(root_id).map(|x| x.2 == "Sunbringer").unwrap_or(false);
    if is_sunbringer {
        let persona_stems = ["Sunbringer", "Lindverne", "CampusLead"];
        let persona_label = |s: &str| match s {
            "Sunbringer" => "Eldreda Sunbringer",
            "Lindverne" => "Lindverne Sunbringer",
            "CampusLead" => "Dracaene Sunbringer",
            _ => "",
        };
        let mut stem_to_member: HashMap<&str, &Value> = HashMap::new();
        for m in members {
            let mid = m.get("id").and_then(Value::as_str).unwrap_or("");
            if let Some((_, _, r)) = parse_char(mid) {
                if persona_stems.contains(&r) {
                    stem_to_member.entry(r).or_insert(m);
                }
            }
        }
        let persona_ids: HashSet<&str> = persona_stems
            .iter()
            .filter_map(|s| stem_to_member.get(s).and_then(|v| v.get("id").and_then(Value::as_str)))
            .collect();
        let mut used_ids: HashSet<String> = HashSet::new();
        let mut top_nodes = Vec::new();
        for p_stem in persona_stems {
            let Some(pm_info) = stem_to_member.get(p_stem) else { continue };
            let pid_p = pm_info.get("id").and_then(Value::as_str).unwrap_or("");
            used_ids.insert(pid_p.to_string());
            let p_label = persona_label(p_stem);
            let first_name = p_label.split_whitespace().next().unwrap_or(p_label);
            let mut sub_nodes = Vec::new();
            for cm in members {
                let cm_id = cm.get("id").and_then(Value::as_str).unwrap_or("");
                if cm_id == pid_p || persona_ids.contains(cm_id) {
                    continue;
                }
                if cm.get("base").and_then(Value::as_str) != Some(pid_p) {
                    continue;
                }
                used_ids.insert(cm_id.to_string());
                let suffix = parse_char(cm_id)
                    .map(|(_, _, r)| {
                        if r.to_lowercase().starts_with(&p_stem.to_lowercase()) {
                            r[p_stem.len()..].trim_start_matches('_').to_string()
                        } else {
                            String::new()
                        }
                    })
                    .unwrap_or_default();
                let kind = cm.get("kind").and_then(Value::as_str).unwrap_or("");
                let clabel = if kind == "attachment" {
                    let tail = split_camel(&suffix.replace('_', " "));
                    let tail = if tail.is_empty() { "Weapon".to_string() } else { tail };
                    format!("{first_name} — {tail}")
                } else {
                    let s_lbl = if suffix == "Moonlit" {
                        "Casual".to_string()
                    } else {
                        let sc = split_camel(&suffix.replace('_', " "));
                        if sc.is_empty() {
                            cm.get("short_label").and_then(Value::as_str).unwrap_or("").to_string()
                        } else {
                            sc
                        }
                    };
                    if kind == "variant" { format!("{first_name} ({s_lbl})") } else { format!("{first_name} — {s_lbl}") }
                };
                let mut node = cm.clone();
                if let Some(o) = node.as_object_mut() {
                    o.insert("tree_label".to_string(), Value::String(clabel));
                    o.insert("tree_children".to_string(), Value::Array(Vec::new()));
                }
                sub_nodes.push(node);
            }
            sub_nodes.sort_by(|a, b| {
                let ta = val_sort_tuple(a).1;
                let tb = val_sort_tuple(b).1;
                let la = a.get("tree_label").and_then(Value::as_str).unwrap_or("").to_lowercase();
                let lb = b.get("tree_label").and_then(Value::as_str).unwrap_or("").to_lowercase();
                ta.cmp(&tb).then_with(|| la.cmp(&lb))
            });
            let mut pnode = (*pm_info).clone();
            if let Some(o) = pnode.as_object_mut() {
                o.insert("tree_label".to_string(), Value::String(p_label.to_string()));
                o.insert("tree_children".to_string(), Value::Array(sub_nodes));
            }
            top_nodes.push(pnode);
        }
        for m in members {
            let mid = m.get("id").and_then(Value::as_str).unwrap_or("");
            if !used_ids.contains(mid) {
                let mut node = m.clone();
                let sl = m.get("short_label").cloned().unwrap_or(Value::String(String::new()));
                if let Some(o) = node.as_object_mut() {
                    o.insert("tree_label".to_string(), sl);
                    o.insert("tree_children".to_string(), Value::Array(Vec::new()));
                }
                top_nodes.push(node);
            }
        }
        return top_nodes;
    }

    let mut nodes: Vec<(String, Option<String>, String, Value)> = Vec::new();
    let mut id_to_idx: HashMap<String, usize> = HashMap::new();
    for m in members {
        let cid = m.get("id").and_then(Value::as_str).unwrap_or("");
        if cid == root_id {
            continue;
        }
        let mut node = m.clone();
        let sl = m.get("short_label").cloned().unwrap_or(Value::String(String::new()));
        if let Some(o) = node.as_object_mut() {
            o.insert("tree_label".to_string(), sl);
            o.insert("tree_children".to_string(), Value::Array(Vec::new()));
        }
        let pid = m.get("base").and_then(Value::as_str).map(str::to_string);
        let kind = m.get("kind").and_then(Value::as_str).unwrap_or("").to_string();
        id_to_idx.insert(cid.to_string(), nodes.len());
        nodes.push((cid.to_string(), pid, kind, node));
    }

    // Attach children bottom-up by reversing or cloning via parent mapping
    let mut children_of: HashMap<usize, Vec<usize>> = HashMap::new();
    let mut top_idxs: Vec<usize> = Vec::new();
    for (idx, (cid, pid_opt, kind, node)) in nodes.iter_mut().enumerate() {
        if let Some(pid) = pid_opt.as_deref() {
            if pid != cid && pid != root_id {
                if let Some(&pidx) = id_to_idx.get(pid) {
                    let lbl = short_child_label(cid, Some(pid), kind);
                    if let Some(o) = node.as_object_mut() {
                        o.insert("tree_label".to_string(), Value::String(lbl));
                    }
                    children_of.entry(pidx).or_default().push(idx);
                    continue;
                }
            }
        }
        top_idxs.push(idx);
    }

    fn materialize(idx: usize, nodes: &[Value], children_of: &HashMap<usize, Vec<usize>>, depth: usize) -> Value {
        let mut v = nodes[idx].clone();
        if depth < 16 {
            if let Some(ch) = children_of.get(&idx) {
                let arr: Vec<Value> = ch.iter().map(|&c| materialize(c, nodes, children_of, depth + 1)).collect();
                if let Some(o) = v.as_object_mut() {
                    o.insert("tree_children".to_string(), Value::Array(arr));
                }
            }
        }
        v
    }
    let raw_nodes: Vec<Value> = nodes.into_iter().map(|(_, _, _, v)| v).collect();
    top_idxs
        .into_iter()
        .map(|i| materialize(i, &raw_nodes, &children_of, 0))
        .collect()
}

pub fn build_character_tree(index: &Map<String, Value>, include_bangboo: bool) -> Vec<Value> {
    let cls = classify_characters(index);
    let mut families: HashMap<String, Vec<Value>> = HashMap::new();
    for info in cls.into_values() {
        if !include_bangboo && info.get("kind").and_then(Value::as_str) == Some("bangboo") {
            continue;
        }
        let fk = info.get("family_key").and_then(Value::as_str).unwrap_or("").to_string();
        families.entry(fk).or_default().push(info);
    }
    let mut groups = Vec::with_capacity(families.len());
    for (fkey, mut members) in families {
        members.sort_by(|a, b| val_sort_tuple(a).cmp(&val_sort_tuple(b)));
        let prim_idx = members
            .iter()
            .position(|m| m.get("id") == m.get("family_root"))
            .unwrap_or(0);
        let primary = members[prim_idx].clone();
        let pid = primary.get("id").and_then(Value::as_str).unwrap_or("").to_string();
        let children: Vec<Value> = members
            .iter()
            .filter(|m| m.get("id").and_then(Value::as_str) != Some(pid.as_str()))
            .cloned()
            .collect();
        let cnt_kind = |k: &str| children.iter().filter(|c| c.get("kind").and_then(Value::as_str) == Some(k)).count();
        let p_stem = parse_char(&pid).map(|x| x.2);
        let role = if primary.get("kind").and_then(Value::as_str) == Some("proxy")
            || p_stem.map(|s| CHAR_PROXY_STEMS.contains(&s)).unwrap_or(false)
        {
            "proxy"
        } else {
            "agent"
        };
        let mut all_issues = Vec::new();
        let mut seen_iss = HashSet::new();
        for m in &members {
            if let Some(arr) = m.get("issues").and_then(Value::as_array) {
                for iv in arr {
                    if let Some(s) = iv.as_str() {
                        if seen_iss.insert(s.to_string()) {
                            all_issues.push(Value::String(s.to_string()));
                        }
                    }
                }
            }
        }
        let is_mp = p_stem == Some("Sunbringer");
        let group_label = if is_mp {
            "Sunbringer(s)".to_string()
        } else {
            primary.get("display").and_then(Value::as_str).unwrap_or("").to_string()
        };
        let tree_children = build_nested_tree_children(&members, &primary);
        let mut member_ids = vec![Value::String(pid.clone())];
        for c in &children {
            if let Some(s) = c.get("id").and_then(Value::as_str) {
                member_ids.push(Value::String(s.to_string()));
            }
        }
        groups.push(json!({
            "family_key": fkey,
            "display": primary.get("display").cloned().unwrap_or(Value::String(String::new())),
            "group_label": group_label,
            "is_multi_persona": is_mp,
            "family_display": primary.get("family_display").cloned().unwrap_or(Value::String(String::new())),
            "primary_id": pid,
            "primary_info": primary,
            "role": role,
            "children": children,
            "tree_children": tree_children,
            "member_ids": member_ids,
            "skin_count": cnt_kind("variant"),
            "alt_count": cnt_kind("alt_form"),
            "companion_count": cnt_kind("companion"),
            "attachment_count": cnt_kind("attachment"),
            "issues": all_issues,
        }));
    }
    groups.sort_by(|a, b| {
        let la = a.get("group_label").and_then(Value::as_str).unwrap_or("").to_lowercase();
        let lb = b.get("group_label").and_then(Value::as_str).unwrap_or("").to_lowercase();
        la.cmp(&lb)
    });
    groups
}

/// Returns ordered `(key, value)` pairs preserving Python's exact sort order.
pub fn classify_bangboo(index: &Map<String, Value>) -> Vec<(String, Value)> {
    let mut by_stem: HashMap<String, ((i32, usize, usize, usize), String, &Value)> = HashMap::new();
    for (cid, e) in index {
        let Some(cap) = cat_rx().bangboo_re.captures(cid) else { continue };
        let raw = cap.get(1).map(|m| m.as_str()).unwrap_or("");
        if !raw.chars().next().map(|c| c.is_ascii_uppercase()).unwrap_or(false) {
            continue;
        }
        let key = raw.strip_suffix("001").unwrap_or(raw).to_lowercase();
        let score = (
            if cid.starts_with("Bangboo_") { 1 } else { 0 },
            entry_len_arr(e, "extra_cabs"),
            entry_len_arr(e, "anim_keys"),
            entry_len_arr(e, "mesh_blks"),
        );
        let replace = by_stem.get(&key).map(|(prev, _, _)| score > *prev).unwrap_or(true);
        if replace {
            by_stem.insert(key, (score, cid.clone(), e));
        }
    }
    let mut items: Vec<(String, Value)> = by_stem
        .into_values()
        .map(|(_, cid, e)| {
            let mesh_n = entry_len_arr(e, "mesh_blks");
            let cabs = entry_len_arr(e, "extra_cabs");
            let emb = entry_i64(e, "embedded_meshes");
            let anim_n = entry_len_arr(e, "anim_keys");
            let has_model = mesh_n > 0 || cabs > 0 || emb > 0;
            let mut issues = Vec::new();
            if !has_model {
                issues.push("no model/mesh data found in index");
            }
            if anim_n == 0 {
                issues.push("no animation clips found");
            }
            let disp = display_name(&cid, None);
            let disp = disp.strip_suffix(" (Bangboo)").unwrap_or(&disp).to_string();
            (
                cid.clone(),
                json!({
                    "id": cid,
                    "display": disp,
                    "kind": if has_model { "bangboo" } else { "stub" },
                    "mesh_count": mesh_n,
                    "anim_count": anim_n,
                    "has_model": has_model,
                    "issues": issues,
                }),
            )
        })
        .collect();
    items.sort_by(|a, b| {
        let da = a.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        let db = b.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        da.cmp(&db)
    });
    items
}

pub fn classify_monsters(monsters: &Map<String, Value>) -> Vec<(String, Value)> {
    let kind_ord = |k: &str| match k { "boss" => 0, "elite" => 1, "enemy" => 2, _ => 9 };
    let mut items: Vec<(String, Value)> = monsters
        .iter()
        .map(|(mid, e)| {
            let raw = mid.strip_prefix("Monster_Boss_").unwrap_or(mid);
            let raw = raw.strip_prefix("Monster_").unwrap_or(raw);
            let raw_head = raw.split('_').next().unwrap_or(raw).to_lowercase();
            let raw_stem = cat_rx().mon_sfx.replace(&raw_head, "");
            let is_boss = e.get("subtype").and_then(Value::as_str) == Some("boss")
                || mid.to_lowercase().contains("boss")
                || mid.starts_with("Monster_Notorious")
                || BOSS_STEMS.contains(&raw_head.as_str())
                || BOSS_STEMS.contains(&raw_stem.as_ref());
            let is_elite = !is_boss
                && (raw.ends_with("Pro")
                    || mid.starts_with("Monster_Miasma")
                    || mid.starts_with("Monster_Evolved")
                    || mid.starts_with("Monster_Shadow"));
            let kind = if is_boss { "boss" } else if is_elite { "elite" } else { "enemy" };
            let disp_base = split_camel(&raw.replace('_', " "));
            let disp = if is_boss {
                format!("{disp_base} (Boss)")
            } else if is_elite {
                format!("{disp_base} (Elite)")
            } else {
                disp_base
            };
            let ac = entry_i64(e, "anim_count");
            let anim_n = if ac != 0 { ac as usize } else { entry_len_arr(e, "anim_keys") };
            let mesh_n = entry_len_arr(e, "mesh_blks");
            let has_model = mesh_n > 0
                || entry_len_arr(e, "blocks") > 0
                || e.get("prefab_blk").and_then(Value::as_str).map(|s| !s.is_empty()).unwrap_or(false);
            (
                mid.clone(),
                json!({
                    "id": mid,
                    "display": disp,
                    "kind": kind,
                    "mesh_count": mesh_n,
                    "anim_count": anim_n,
                    "has_model": has_model,
                    "issues": [],
                }),
            )
        })
        .collect();
    items.sort_by(|a, b| {
        let ka = kind_ord(a.1.get("kind").and_then(Value::as_str).unwrap_or(""));
        let kb = kind_ord(b.1.get("kind").and_then(Value::as_str).unwrap_or(""));
        let da = a.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        let db = b.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        ka.cmp(&kb).then_with(|| da.cmp(&db))
    });
    items
}

pub fn classify_npcs(npcs: &Map<String, Value>) -> Vec<(String, Value)> {
    let kind_ord = |k: &str| match k {
        "named" => 0, "bangboo_npc" => 1, "combat_npc" => 2, "object_npc" => 3, "numeric" => 4, _ => 9,
    };
    let mut items: Vec<(String, Value)> = npcs
        .iter()
        .map(|(nid, e)| {
            let is_num = nid.chars().nth(4).map(|c| c.is_ascii_digit()).unwrap_or(false)
                || e.get("subtype").and_then(Value::as_str) == Some("numeric");
            let raw = nid.strip_prefix("NPC_").unwrap_or(nid);
            let low = raw.to_lowercase();
            let (kind, disp) = if is_num {
                ("numeric", raw.to_string())
            } else if low.contains("boo") || matches!(raw, "Eous" | "OfficerMeowji" | "RABByte") {
                ("bangboo_npc", split_camel(&raw.replace('_', " ")))
            } else if NPC_OBJECT_STEMS.contains(&low.as_str()) || low.starts_with("treasurebox") || low.starts_with("share_") {
                ("object_npc", split_camel(&raw.replace('_', " ")))
            } else if NPC_COMBAT_TOKENS.iter().any(|t| low.contains(t)) {
                ("combat_npc", split_camel(&raw.replace('_', " ")))
            } else {
                ("named", split_camel(&raw.replace('_', " ")))
            };
            let ac = entry_i64(e, "anim_count");
            let anim_n = if ac != 0 { ac as usize } else { entry_len_arr(e, "anim_keys") };
            let mesh_n = entry_len_arr(e, "mesh_blks");
            let has_model = mesh_n > 0
                || entry_len_arr(e, "blocks") > 0
                || e.get("prefab_blk").and_then(Value::as_str).map(|s| !s.is_empty()).unwrap_or(false);
            (
                nid.clone(),
                json!({
                    "id": nid,
                    "display": disp,
                    "kind": kind,
                    "mesh_count": mesh_n,
                    "anim_count": anim_n,
                    "has_model": has_model,
                    "issues": [],
                }),
            )
        })
        .collect();
    items.sort_by(|a, b| {
        let ka = kind_ord(a.1.get("kind").and_then(Value::as_str).unwrap_or(""));
        let kb = kind_ord(b.1.get("kind").and_then(Value::as_str).unwrap_or(""));
        let da = a.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        let db = b.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        ka.cmp(&kb).then_with(|| da.cmp(&db))
    });
    items
}

pub fn classify_weapons_props(
    weapons: &Map<String, Value>,
    props: &Map<String, Value>,
    textmap_names_path: Option<&Path>,
) -> Vec<(String, Value)> {
    let runtime_w = load_runtime_wengine_names(textmap_names_path);
    let mut merged: BTreeMap<String, &Value> = BTreeMap::new();
    for (k, v) in weapons {
        merged.insert(k.clone(), v);
    }
    for (k, v) in props {
        merged.insert(k.clone(), v);
    }
    let mut items: Vec<(String, Value)> = merged
        .into_iter()
        .map(|(eid, e)| {
            let sub = e.get("subtype").and_then(Value::as_str).unwrap_or("");
            let mut wname = String::new();
            let mut wowner = String::new();
            let (kind, grp, disp) = if eid.starts_with("Weapon_") || sub == "wengine" {
                let rank = cat_rx().w_rank.captures(&eid).and_then(|c| c.get(1)).map(|m| m.as_str()).unwrap_or("");
                let g = if !rank.is_empty() { format!("W-Engines — {rank}-Rank") } else { "W-Engines".to_string() };
                if let Some((wn, wo)) = runtime_w.get(&eid) {
                    wname = wn.clone();
                    wowner = wo.clone();
                }
                ("wengine", g, wengine_display_name(&eid, &runtime_w))
            } else if let Some(rest) = eid.strip_prefix("Belle_") {
                ("accessory", "Belle Accessories".to_string(), split_camel(&rest.replace('_', " ")))
            } else if let Some(rest) = eid.strip_prefix("Wise_") {
                ("accessory", "Wise Accessories".to_string(), split_camel(&rest.replace('_', " ")))
            } else if sub == "item" || eid.starts_with("Item_") {
                let rest = eid.strip_prefix("Item_").unwrap_or(&eid);
                ("item", "Items".to_string(), split_camel(&rest.replace('_', " ")))
            } else if sub == "device" || eid.starts_with("Device_") {
                let rest = eid.strip_prefix("Device_").unwrap_or(&eid);
                ("device", "Devices & Interactables".to_string(), split_camel(&rest.replace('_', " ")))
            } else if sub == "destruction" || eid.starts_with("Destruction_") {
                let rest = eid.strip_prefix("Destruction_").unwrap_or(&eid);
                ("destruction", "Destructibles".to_string(), split_camel(&rest.replace('_', " ")))
            } else {
                let (g, raw_p) = if let Some(r) = eid.strip_prefix("MainCity_Prop_") {
                    ("Props — Main City", r)
                } else if let Some(r) = eid.strip_prefix("SkyScraper_Prop_") {
                    ("Props — Skyscraper / Hollow", r)
                } else if let Some(r) = eid.strip_prefix("Common_Prop_") {
                    ("Props — Common / Shared", r)
                } else if let Some(r) = eid.strip_prefix("BangbooPark_Prop_") {
                    ("Props — Bangboo Park", r)
                } else if eid.starts_with("Drop_Item_") || eid.starts_with("InLevelItem_Prop_") {
                    let r = eid.strip_prefix("Drop_Item_").unwrap_or(&eid);
                    let r = r.strip_prefix("InLevelItem_Prop_").unwrap_or(r);
                    ("Props — Pickups & Level Items", r)
                } else if eid.starts_with("Pinball_")
                    || eid.starts_with("PinballBall_")
                    || eid.starts_with("Gacha_Prop_")
                    || eid.starts_with("ScaryNight_")
                {
                    ("Props — Minigames & Events", eid.as_str())
                } else {
                    ("Props — Misc & Story", eid.as_str())
                };
                ("prop", g.to_string(), split_camel(&raw_p.replace('_', " ")))
            };
            let mesh_n = entry_len_arr(e, "mesh_blks");
            let ac = entry_i64(e, "anim_count");
            let anim_n = if ac != 0 { ac as usize } else { entry_len_arr(e, "anim_keys") };
            let has_model = mesh_n > 0
                || entry_len_arr(e, "blocks") > 0
                || e.get("prefab_blk").and_then(Value::as_str).map(|s| !s.is_empty()).unwrap_or(false);
            let src = if weapons.contains_key(&eid) { "weapons" } else { "props" };
            (
                eid.clone(),
                json!({
                    "id": eid,
                    "display": disp,
                    "kind": kind,
                    "group_label": grp,
                    "wengine_name": wname,
                    "wengine_owner": wowner,
                    "mesh_count": mesh_n,
                    "anim_count": anim_n,
                    "has_model": has_model,
                    "category_src": src,
                    "issues": [],
                }),
            )
        })
        .collect();
    items.sort_by(|a, b| {
        let ga = a.1.get("group_label").and_then(Value::as_str).unwrap_or("");
        let gb = b.1.get("group_label").and_then(Value::as_str).unwrap_or("");
        let da = a.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        let db = b.1.get("display").and_then(Value::as_str).unwrap_or("").to_lowercase();
        group_priority(ga)
            .cmp(&group_priority(gb))
            .then_with(|| ga.to_lowercase().cmp(&gb.to_lowercase()))
            .then_with(|| da.cmp(&db))
    });
    items
}

fn classify_map_single(name: &str, entry: &Value) -> (&'static str, String) {
    let low = name.to_lowercase();
    let core = low.strip_prefix("stage_").unwrap_or(&low);
    let has_streaming = entry.get("streaming").map(|v| !v.is_null() && match v {
        Value::Object(m) => !m.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Bool(b) => *b,
        _ => true,
    }).unwrap_or(false);
    let cat = if low == "real_ecs" || low == "frontendgame" || low.starts_with("login_") {
        "internal"
    } else if has_streaming {
        "open"
    } else if low.starts_with("bangboo") || MINIGAME_TOKENS.iter().any(|t| low.contains(t)) {
        "minigame"
    } else if low.starts_with("stage_vr_") || low.contains("trainingroom") {
        "vr"
    } else if low.contains("npcworksite") {
        "npc"
    } else if low.contains("boss") {
        "boss"
    } else if low.starts_with("stage_zero_") {
        "zero"
    } else if low.starts_with("stage_") {
        "combat"
    } else {
        "hub"
    };
    let region = if low.starts_with("stage_") {
        split_camel(core.split('_').next().unwrap_or(core))
    } else {
        String::new()
    };
    (cat, region)
}

pub fn classify_maps(index: &Map<String, Value>) -> BTreeMap<String, Value> {
    let lowmap: HashMap<String, String> = index.keys().map(|k| (k.to_lowercase(), k.clone())).collect();
    let mut out: BTreeMap<String, Value> = BTreeMap::new();
    let mut layer_links: Vec<(String, String)> = Vec::new();
    for (name, entry) in index {
        let (cat, region) = classify_map_single(name, entry);
        let low = name.to_lowercase();
        let layer_of = if low.ends_with("_streaming") {
            lowmap
                .get(&low[..low.len() - "_streaming".len()])
                .filter(|p| *p != name)
                .cloned()
        } else {
            None
        };
        if let Some(ref p) = layer_of {
            layer_links.push((name.clone(), p.clone()));
        }
        let st = entry.get("streaming").and_then(Value::as_object);
        let sectors = st.and_then(|s| s.get("sector_count")).map(|v| v.as_i64().unwrap_or(0)).unwrap_or(0);
        let resolved = st.and_then(|s| s.get("resolved_count")).map(|v| v.as_i64().unwrap_or(0)).unwrap_or(0);
        let coverage = if sectors > 0 { json!((resolved as f64) / (sectors as f64)) } else { Value::Null };
        let extra_scenes = entry_len_arr(entry, "extra_scenes");
        let has_scene = entry.get("base_scene").map(|v| !v.is_null() && match v {
            Value::Object(m) => !m.is_empty(),
            _ => true,
        }).unwrap_or(false);
        let variant_of = if st.map(|m| m.is_empty()).unwrap_or(true) && cat == "hub" {
            cat_rx().dup_num.captures(name).and_then(|c| {
                let stem = c.get(1)?.as_str().to_lowercase();
                let bh = lowmap.get(&stem)?;
                if bh != name {
                    let bh_has_st = index
                        .get(bh)
                        .and_then(|v| v.get("streaming"))
                        .map(|v| match v { Value::Object(m) => !m.is_empty(), Value::Null => false, Value::Bool(b) => *b, _ => true })
                        .unwrap_or(false);
                    if !bh_has_st {
                        return Some(bh.clone());
                    }
                }
                None
            })
        } else {
            None
        };
        let mut issues = Vec::new();
        if sectors > 0 && resolved < sectors {
            issues.push(format!("only {resolved}/{sectors} streaming sectors resolved"));
        }
        if st.map(|m| m.is_empty()).unwrap_or(true) && !has_scene && extra_scenes == 0 {
            issues.push("no scene or streaming data".to_string());
        }
        out.insert(
            name.clone(),
            json!({
                "id": name,
                "category": cat,
                "region": region,
                "layer_of": layer_of,
                "variant_of": variant_of,
                "sectors": sectors,
                "coverage": coverage,
                "has_scene": has_scene,
                "extra_scenes": extra_scenes,
                "issues": issues,
            }),
        );
    }
    for (child, parent) in layer_links {
        let pcat = out.get(&parent).and_then(|v| v.get("category")).cloned();
        let preg = out.get(&parent).and_then(|v| v.get("region")).cloned();
        if let Some(co) = out.get_mut(&child).and_then(Value::as_object_mut) {
            if let Some(c) = pcat { co.insert("category".to_string(), c); }
            if let Some(r) = preg { co.insert("region".to_string(), r); }
        }
    }
    out
}

pub fn dispatch_catalog_op(op: &str, payload: &Value, textmap_names_path: Option<&Path>) -> Result<Value, String> {
    match op {
        "classify_characters" => {
            let obj = payload.as_object().ok_or("Expected object payload")?;
            Ok(Value::Object(classify_characters(obj).into_iter().collect()))
        }
        "build_character_tree" => {
            let idx = payload.get("index").and_then(Value::as_object).ok_or("Missing index")?;
            let inc = payload.get("include_bangboo").and_then(Value::as_bool).unwrap_or(false);
            Ok(Value::Array(build_character_tree(idx, inc)))
        }
        "apply_variant_animations" => {
            let mut idx = payload.as_object().cloned().ok_or("Expected object payload")?;
            apply_variant_animations(&mut idx);
            Ok(Value::Object(idx))
        }
        "classify_bangboo" => {
            let obj = payload.as_object().ok_or("Expected object payload")?;
            Ok(Value::Array(classify_bangboo(obj).into_iter().map(|(k, v)| json!([k, v])).collect()))
        }
        "classify_monsters" => {
            let obj = payload.as_object().ok_or("Expected object payload")?;
            Ok(Value::Array(classify_monsters(obj).into_iter().map(|(k, v)| json!([k, v])).collect()))
        }
        "classify_npcs" => {
            let obj = payload.as_object().ok_or("Expected object payload")?;
            Ok(Value::Array(classify_npcs(obj).into_iter().map(|(k, v)| json!([k, v])).collect()))
        }
        "classify_weapons_props" => {
            let w = payload.get("weapons").and_then(Value::as_object).ok_or("Missing weapons")?;
            let p = payload.get("props").and_then(Value::as_object).ok_or("Missing props")?;
            Ok(Value::Array(
                classify_weapons_props(w, p, textmap_names_path)
                    .into_iter()
                    .map(|(k, v)| json!([k, v]))
                    .collect(),
            ))
        }
        "classify_maps" => {
            let obj = payload.as_object().ok_or("Expected object payload")?;
            Ok(Value::Object(classify_maps(obj).into_iter().collect()))
        }
        "classify_all" => {
            let chars = payload.get("characters").and_then(Value::as_object).ok_or("Missing characters")?;
            let empty = Map::new();
            let monsters = payload.get("monsters").and_then(Value::as_object).unwrap_or(&empty);
            let npcs = payload.get("npcs").and_then(Value::as_object).unwrap_or(&empty);
            let weapons = payload.get("weapons").and_then(Value::as_object).unwrap_or(&empty);
            let props = payload.get("props").and_then(Value::as_object).unwrap_or(&empty);
            let maps = payload.get("maps").and_then(Value::as_object).unwrap_or(&empty);
            Ok(json!({
                "characters": classify_characters(chars),
                "tree": build_character_tree(chars, false),
                "bangboo": classify_bangboo(chars).into_iter().map(|(k, v)| json!([k, v])).collect::<Vec<_>>(),
                "monsters": classify_monsters(monsters).into_iter().map(|(k, v)| json!([k, v])).collect::<Vec<_>>(),
                "npcs": classify_npcs(npcs).into_iter().map(|(k, v)| json!([k, v])).collect::<Vec<_>>(),
                "weapons_props": classify_weapons_props(weapons, props, textmap_names_path).into_iter().map(|(k, v)| json!([k, v])).collect::<Vec<_>>(),
                "maps": classify_maps(maps),
            }))
        }
        _ => Err(format!("Unknown catalog op: {op}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn split_camel_and_classifiers_match_python() {
        assert_eq!(split_camel("IrisoftheHollow"), "Iris of the Hollow");
        assert_eq!(split_camel("HACMechaUnit"), "HAC Mecha Unit");
        assert_eq!(display_name("Avatar_Female_Size02_Anbi", None), "Anby (Anbi)");
        assert_eq!(char_full_name("Avatar_Female_Size02_Anbi"), "Anby Demara");
        let wmap = load_runtime_wengine_names(None);
        assert_eq!(
            get_agent_signature_wengine("Avatar_Female_Size02_Anbi", &wmap).map(|x| x.0),
            Some("Weapon_A_1011".to_string())
        );
        assert_eq!(display_name("Avatar_Bangboo_Butler001", None), "Butler (Bangboo)");

        let mut idx = Map::new();
        idx.insert("Avatar_Female_Size02_Anbi".into(), json!({"mesh_blks": ["a.blk"], "anim_keys": vec!["k"; 100]}));
        idx.insert("Avatar_Female_Size02_SilverAnby".into(), json!({"mesh_blks": ["b.blk"], "anim_keys": vec!["k"; 95]}));
        idx.insert("Avatar_Female_Size02_AnbiSwim".into(), json!({"mesh_blks": ["c.blk"], "anim_keys": []}));
        idx.insert("Bangboo_Butler001".into(), json!({"mesh_blks": ["d.blk"], "extra_cabs": ["c1"], "anim_keys": ["k1"]}));
        idx.insert("Avatar_Bangboo_Butler".into(), json!({"mesh_blks": ["d.blk"], "extra_cabs": [], "anim_keys": []}));

        apply_variant_animations(&mut idx);
        assert_eq!(
            idx["Avatar_Female_Size02_AnbiSwim"]["anim_inherited_from"].as_str(),
            Some("Avatar_Female_Size02_Anbi")
        );
        let cls = classify_characters(&idx);
        assert_eq!(cls["Avatar_Female_Size02_Anbi"]["kind"], "character");
        assert_eq!(cls["Avatar_Female_Size02_SilverAnby"]["kind"], "alt_form");
        assert_eq!(cls["Avatar_Female_Size02_AnbiSwim"]["kind"], "variant");
        let bb = classify_bangboo(&idx);
        assert_eq!(bb.len(), 1);
        assert_eq!(bb[0].0, "Bangboo_Butler001");
    }
}
