//! Pure-Rust ZZZ PortraitCatalog metadata matcher (Phase 19).
//!
//! Mirrors `openzenless/portraits.py::PortraitCatalog` normalization and fallback resolution.

use std::collections::HashMap;
use std::path::Path;
use std::sync::OnceLock;

use regex::Regex;
use serde_json::{json, Value};

const ENKA_IMG_BASE: &str = "https://enka.network";

fn avatar_stem_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)^avatar_(?:male|female)_size\d+_(.+)$").unwrap())
}

fn abs_enka_url(rel: Option<&str>) -> String {
    let s = rel.unwrap_or("").trim();
    if s.is_empty() {
        return String::new();
    }
    if s.starts_with("http://") || s.starts_with("https://") {
        s.to_string()
    } else if s.starts_with('/') {
        format!("{ENKA_IMG_BASE}{s}")
    } else {
        format!("{ENKA_IMG_BASE}/{s}")
    }
}

fn valid_hex_color(v: Option<&str>, fallback: &str) -> String {
    let s = v.unwrap_or("").trim();
    if (s.len() == 4 || s.len() == 7) && s.starts_with('#') {
        s.to_string()
    } else {
        fallback.to_string()
    }
}

fn element_label(raw: &str) -> &str {
    match raw {
        "Elec" => "Electric",
        "Physics" => "Physical",
        "Fire" => "Fire",
        "Ice" => "Ice",
        "Ether" => "Ether",
        "FireFrost" => "Frost",
        "AuricEther" => "Auric Ink",
        "Lumen" => "Lumen",
        "Wind" => "Wind",
        "ZhenZhenAssault" => "Honed Edge",
        "GenesisFlare" => "Genesis Flare",
        other => other,
    }
}

fn element_color(label: &str) -> &'static str {
    match label {
        "Electric" => "#38bdf8",
        "Physical" => "#eab308",
        "Fire" => "#f97316",
        "Ice" => "#67e8f9",
        "Frost" => "#60a5fa",
        "Ether" => "#c084fc",
        "Auric Ink" => "#a855f7",
        "Lumen" => "#fde047",
        "Wind" => "#34d399",
        "Honed Edge" => "#fb7185",
        "Genesis Flare" => "#f97316",
        _ => "#94a3b8",
    }
}

fn rank_from_num(n: i64) -> (&'static str, &'static str) {
    match n {
        4 => ("S", "#f59e0b"),
        3 => ("A", "#a855f7"),
        2 => ("B", "#38bdf8"),
        _ => ("", "#94a3b8"),
    }
}

pub fn extract_char_stem(char_key: &str) -> String {
    let c = char_key.trim().to_lowercase();
    let mut raw = if let Some(cap) = avatar_stem_re().captures(&c) {
        cap[1].to_string()
    } else {
        c.rsplit('_').next().unwrap_or("").to_string()
    };
    for sfx in ["_weapon", "_cockpit", "_floater", "_mecha", "_vehicle", "_sr"] {
        if let Some(st) = raw.strip_suffix(sfx) {
            raw = st.to_string();
            break;
        }
    }
    raw.replace('_', "")
}

pub fn candidate_stems(char_key: &str) -> Vec<String> {
    let c = char_key.trim().to_lowercase();
    if c.is_empty() {
        return Vec::new();
    }
    let mut out = Vec::new();
    if let Some(cap) = avatar_stem_re().captures(&c) {
        let tail = &cap[1];
        for cand in [tail.replace('_', ""), tail.split('_').next().unwrap_or("").to_string()] {
            if !cand.is_empty() && !out.contains(&cand) {
                out.push(cand);
            }
        }
    }
    if let Some(last) = c.rsplit('_').next() {
        if !last.is_empty() && !out.iter().any(|x| x == last) {
            out.push(last.to_string());
        }
    }
    out
}

pub struct PortraitCatalog {
    chars_by_name: HashMap<String, Value>,
    chars_by_stem: HashMap<String, Value>,
    char_stem_prefixes: Vec<(String, Value)>,
    weapons_by_code: HashMap<String, Value>,
}

impl PortraitCatalog {
    pub fn from_docs(avatars_doc: Option<&Value>, weapons_doc: Option<&Value>) -> Self {
        let mut chars_by_name = HashMap::new();
        let mut chars_by_stem = HashMap::new();
        if let Some(Value::Object(map)) = avatars_doc {
            for raw in map.values() {
                let Some(obj) = raw.as_object() else { continue };
                let name = obj.get("Name").and_then(Value::as_str).unwrap_or("").trim();
                if name.is_empty() {
                    continue;
                }
                let norm = normalize_char(raw);
                chars_by_name.insert(name.to_lowercase(), norm.clone());
                if let Some(stem) = name.rsplit('_').next() {
                    let sl = stem.to_lowercase();
                    if !sl.is_empty() {
                        chars_by_stem.entry(sl).or_insert(norm);
                    }
                }
            }
        }
        let mut char_stem_prefixes: Vec<(String, Value)> = chars_by_stem
            .iter()
            .filter(|(st, _)| st.len() >= 4)
            .map(|(st, v)| (st.clone(), v.clone()))
            .collect();
        char_stem_prefixes.sort_by(|a, b| b.0.len().cmp(&a.0.len()));

        let mut weapons_by_code = HashMap::new();
        if let Some(Value::Object(map)) = weapons_doc {
            for raw in map.values() {
                let Some(obj) = raw.as_object() else { continue };
                let norm_w = normalize_weapon(raw);
                let item_name = obj.get("ItemName").and_then(Value::as_str).unwrap_or("").trim();
                if let Some(mid) = item_name.strip_prefix("Item_").and_then(|s| s.strip_suffix("_Name")) {
                    let code = mid.to_lowercase();
                    if !code.is_empty() {
                        weapons_by_code.insert(code, norm_w.clone());
                    }
                }
                let img_path = obj.get("ImagePath").and_then(Value::as_str).unwrap_or("").trim();
                if !img_path.is_empty() {
                    if let Some(stem) = Path::new(img_path).file_stem().and_then(|s| s.to_str()) {
                        let sl = stem.to_lowercase();
                        if !sl.is_empty() {
                            weapons_by_code.entry(sl).or_insert(norm_w);
                        }
                    }
                }
            }
        }
        Self { chars_by_name, chars_by_stem, char_stem_prefixes, weapons_by_code }
    }

    pub fn lookup_character(&self, char_key: &str, member_ids: &[String]) -> Option<Value> {
        let key_s = char_key.trim();
        let key_stem = if !key_s.is_empty() { extract_char_stem(key_s) } else { String::new() };
        let local_exact = if !key_stem.is_empty() { local_char_entry(&key_stem) } else { None };
        if !key_s.is_empty() {
            let last = key_s.rsplit('_').next().unwrap_or("").to_lowercase();
            let hit = self.chars_by_name.get(&key_s.to_lowercase()).or_else(|| self.chars_by_stem.get(&last));
            if let Some(enka_exact) = hit {
                if let Some(le) = local_exact {
                    if key_stem.ends_with("moonlit")
                        || matches!(key_stem.as_str(), "lindverne" | "campuslead" | "robincosmic")
                    {
                        let mut merged = enka_exact.clone();
                        if let Some(o) = merged.as_object_mut() {
                            o.insert("circle_url".into(), le["circle_url"].clone());
                            o.insert("portrait_url".into(), le["portrait_url"].clone());
                        }
                        return Some(merged);
                    }
                }
                return Some(enka_exact.clone());
            }
        }
        if let Some(le) = local_exact {
            return Some(le);
        }

        for cand in std::iter::once(key_s).chain(member_ids.iter().map(String::as_str)) {
            let c = cand.trim();
            if c.is_empty() {
                continue;
            }
            if let Some(hit) = self.chars_by_name.get(&c.to_lowercase()) {
                return Some(hit.clone());
            }
            let stems = candidate_stems(c);
            for st in &stems {
                if let Some(hit) = self.chars_by_stem.get(st) {
                    return Some(hit.clone());
                }
            }
            for st in &stems {
                for (prefix, entry) in &self.char_stem_prefixes {
                    if st.starts_with(prefix) {
                        return Some(entry.clone());
                    }
                }
            }
        }
        let mut local_prefixes: Vec<&str> = LOCAL_CHAR_KEYS.to_vec();
        local_prefixes.sort_by(|a, b| b.len().cmp(&a.len()));
        for cand in std::iter::once(key_s).chain(member_ids.iter().map(String::as_str)) {
            let c = cand.trim();
            if c.is_empty() { continue; }
            let st = extract_char_stem(c);
            if let Some(le) = local_char_entry(&st) {
                return Some(le);
            }
            for lp in &local_prefixes {
                if st.starts_with(lp) {
                    return local_char_entry(lp);
                }
            }
        }
        None
    }

    pub fn lookup_weapon(&self, weapon_key: &str) -> Option<Value> {
        let k = weapon_key.trim().to_lowercase();
        if k.is_empty() { return None; }
        self.weapons_by_code.get(&k).cloned().or_else(|| local_weapon_entry(&k))
    }
}

fn normalize_char(raw: &Value) -> Value {
    let rnum = raw.get("Rarity").and_then(Value::as_i64).unwrap_or(0);
    let (rank, rank_color) = rank_from_num(rnum);
    let elems: Vec<String> = raw
        .get("ElementTypes")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(Value::as_str).filter(|s| !s.is_empty()).map(|s| element_label(s).to_string()).collect())
        .unwrap_or_default();
    let element = elems.join(" / ");
    let elem_col = elems.first().map(|e| element_color(e)).unwrap_or("#94a3b8");
    let specialty = raw.get("ProfessionType").and_then(Value::as_str).unwrap_or("");
    let colors = raw.get("Colors").and_then(Value::as_object);
    let accent_raw = colors.and_then(|c| c.get("Mindscape").or_else(|| c.get("Accent"))).and_then(Value::as_str);
    let accent = valid_hex_color(accent_raw, rank_color);
    let bp = raw.get("BaseProps").and_then(Value::as_object);
    let bpi = |k: &str| bp.and_then(|m| m.get(k)).and_then(Value::as_i64).unwrap_or(0);
    let weapon_id = raw.get("WeaponId").and_then(|v| v.as_i64().or_else(|| v.as_f64().map(|f| f as i64)));
    json!({
        "rank": rank, "rank_color": rank_color, "element": element, "element_color": elem_col,
        "specialty": specialty, "accent": accent,
        "circle_url": abs_enka_url(raw.get("CircleIcon").and_then(Value::as_str)),
        "portrait_url": abs_enka_url(raw.get("Image").and_then(Value::as_str)),
        "weapon_id": weapon_id,
        "base_stats": {"hp": bpi("11101"), "atk": bpi("12101"), "def": bpi("13101"), "impact": bpi("12201")},
    })
}

fn normalize_weapon(raw: &Value) -> Value {
    let rnum = raw.get("Rarity").and_then(Value::as_i64).unwrap_or(0);
    let (rank, rank_color) = rank_from_num(rnum);
    json!({
        "rank": rank, "rank_color": rank_color,
        "specialty": raw.get("ProfessionType").and_then(Value::as_str).unwrap_or(""),
        "accent": rank_color,
        "icon_url": abs_enka_url(raw.get("ImagePath").and_then(Value::as_str)),
    })
}

const LOCAL_CHAR_KEYS: &[&str] = &[
    "belle", "wise", "sunbringer", "sunbringermoonlit", "lindverne", "lindvernemoonlit",
    "campuslead", "campusleadmoonlit", "kafka", "robin", "robincosmic", "misty",
];

fn local_char_entry(stem: &str) -> Option<Value> {
    let (rank, rank_col, elem, elem_col, spec, accent, url) = match stem {
        "belle" => ("", "#94a3b8", "", "#94a3b8", "Proxy", "#38bdf8", "https://enka.network/ui/zzz/IconRoleGeneralBell.png"),
        "wise" => ("", "#94a3b8", "", "#94a3b8", "Proxy", "#38bdf8", "https://enka.network/ui/zzz/IconRoleGeneralWise.png"),
        "sunbringer" => ("S", "#f59e0b", "Genesis Flare", "#f97316", "Armorer", "#f97316", "https://enka.network/ui/zzz/IconRoleCircle1601.png"),
        "sunbringermoonlit" => ("S", "#f59e0b", "Genesis Flare", "#f97316", "Armorer", "#f97316", "https://enka.network/ui/zzz/IconRoleCircle1601_01.png"),
        "lindverne" => ("S", "#f59e0b", "Genesis Flare", "#f97316", "Armorer", "#f97316", "local://IconRoleCircle1602.png"),
        "lindvernemoonlit" => ("S", "#f59e0b", "Genesis Flare", "#f97316", "Armorer", "#f97316", "local://IconRoleCircle1602_01.png"),
        "campuslead" => ("S", "#f59e0b", "Genesis Flare", "#f97316", "Armorer", "#f97316", "local://IconRoleCircle1603.png"),
        "campusleadmoonlit" => ("S", "#f59e0b", "Genesis Flare", "#f97316", "Armorer", "#f97316", "local://IconRoleCircle1603_01.png"),
        "kafka" => ("S", "#f59e0b", "", "#94a3b8", "", "#c084fc", "https://enka.network/ui/zzz/IconRoleCircle1651.png"),
        "robin" => ("S", "#f59e0b", "", "#94a3b8", "", "#60a5fa", "https://enka.network/ui/zzz/IconRoleCircle1661.png"),
        "robincosmic" => ("S", "#f59e0b", "", "#94a3b8", "", "#60a5fa", "https://enka.network/ui/zzz/IconRoleCircle1661_01.png"),
        "misty" => ("", "#94a3b8", "", "#94a3b8", "Upcoming", "#38bdf8", "bundled://misty_storyteller.png"),
        _ => return None,
    };
    Some(json!({
        "rank": rank, "rank_color": rank_col, "element": elem, "element_color": elem_col,
        "specialty": spec, "accent": accent, "circle_url": url, "portrait_url": url,
        "weapon_id": null, "base_stats": {},
    }))
}

fn local_weapon_entry(key: &str) -> Option<Value> {
    let icon = match key {
        "weapon_s_1601" => "local://Weapon_S_1601.png",
        "weapon_s_1651" => "local://Weapon_S_1651.png",
        "weapon_s_1661" => "local://Weapon_S_1661.png",
        _ => return None,
    };
    Some(json!({"rank": "S", "rank_color": "#f59e0b", "specialty": "", "accent": "#f59e0b", "icon_url": icon}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_local_and_enka_portraits() {
        let avatars = json!({
            "1011": {"Name": "Avatar_Female_Size02_Anbi", "Rarity": 3, "ElementTypes": ["Elec"], "ProfessionType": "Stun", "CircleIcon": "/ui/zzz/Anbi.png", "BaseProps": {"11101": 100}}
        });
        let cat = PortraitCatalog::from_docs(Some(&avatars), None);
        let hit = cat.lookup_character("Avatar_Female_Size02_Anbi", &[]).unwrap();
        assert_eq!(hit["rank"], "A");
        assert_eq!(hit["element"], "Electric");
        assert_eq!(hit["circle_url"], "https://enka.network/ui/zzz/Anbi.png");
        let misty = cat.lookup_character("Avatar_Female_Size02_Misty", &[]).unwrap();
        assert_eq!(misty["circle_url"], "bundled://misty_storyteller.png");
    }
}
