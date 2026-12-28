//! Pure-Rust Arknights: Endfield asset catalog builder (`endfield_catalog_v2`)
//! combining `BundleManifest` (`1CDDBF1F`), `VfsArchive` chunk availability, and
//! decoded `SparkBuffer` metadata tables (`I18nTextTable_EN`, `CharacterTable`,
//! `CharTypeTable`, `CharProfessionTable`, `WeaponBasicTable`,
//! `DisplayEnemyTypeTable`, `EnemyTemplateDisplayInfoTable`,
//! `EnemyDisplayInfoTable`, `FactoryBuildingTable`, `DomainDataTable`,
//! `MapIdTable`).

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::Path;

use serde::Serialize;
use serde_json::Value;

use crate::games::endfield::manifest::{normalize_bundle_name, EndfieldManifest};
use crate::games::endfield::sparkbuffer::parse_spark_buffer;
use crate::games::endfield::vfs::VfsArchive;
use crate::{OgError, Result};

#[derive(Debug, Clone, Default, Serialize)]
pub struct CatalogEntry {
    pub id: String,
    pub name: String,
    pub category: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub subtitle: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rarity: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub profession: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub department: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub element: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub element_color: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub weapon_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sub_category: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub region: Option<String>,
    pub bundles: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub anim_bundles: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub icon_bundle: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub icon_name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pck_path: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub table_name: Option<String>,
    pub asset_count: usize,
    pub size_bytes: u64,
    pub has_mesh: bool,
    pub present: bool,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub sample_paths: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct EndfieldCatalog {
    pub schema: String,
    pub game_root: String,
    pub manifest_version: String,
    pub bundle_count: usize,
    pub asset_path_count: usize,
    pub dep_edges: usize,
    pub category_counts: BTreeMap<String, usize>,
    pub entries: Vec<CatalogEntry>,
}

struct CharMeta {
    name: String,
    rarity: Option<i64>,
    profession: Option<String>,
    department: Option<String>,
    element: Option<String>,
    element_color: Option<String>,
    weapon_type: Option<String>,
    default_weapon_id: Option<String>,
}

struct WeaponMeta {
    name: String,
    rarity: Option<i64>,
    model_path: Option<String>,
    weapon_type_key: &'static str,
    weapon_type_label: &'static str,
}

struct FactoryBuildingMeta {
    name: String,
    quick_bar_type: String,
    icon_on_panel: String,
    bg_on_panel: String,
}

struct TaggedGroup {
    grp: BundleGroup,
    sub_category: Option<String>,
    region: Option<String>,
    display_name: Option<String>,
}

impl Default for TaggedGroup {
    fn default() -> Self {
        Self {
            grp: BundleGroup::default(),
            sub_category: None,
            region: None,
            display_name: None,
        }
    }
}

fn load_table_json(arch: &VfsArchive, file_stem_lower: &str) -> Option<Value> {
    for blk in &arch.blocks {
        if blk.block_type != 18 {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                let low = f.file_name.to_ascii_lowercase();
                let stem = Path::new(&low)
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .unwrap_or("");
                if stem == file_stem_lower {
                    let raw = arch
                        .extract_file_bytes(&blk.dir_name, &chk.chunk_file_name, f)
                        .ok()?;
                    let tbl = parse_spark_buffer(&raw).ok()?;
                    return Some(tbl.data);
                }
            }
        }
    }
    None
}

fn build_i18n_map(val: Option<Value>) -> HashMap<String, String> {
    let mut out = HashMap::new();
    let Some(Value::Object(map)) = val else {
        return out;
    };
    out.reserve(map.len());
    for (k, v) in map {
        if let Some(s) = v.as_str() {
            if !s.is_empty() {
                out.insert(k, s.to_string());
            }
        }
    }
    out
}

pub(crate) fn resolve_i18n_value(v: Option<&Value>, i18n: &HashMap<String, String>) -> String {
    let Some(v) = v else {
        return String::new();
    };
    if let Some(s) = v.as_str() {
        return s.trim().to_string();
    }
    if let Some(obj) = v.as_object() {
        if let Some(id_val) = obj.get("id") {
            let key = match id_val {
                Value::String(s) => s.clone(),
                Value::Number(n) => n.to_string(),
                _ => String::new(),
            };
            if !key.is_empty() && key != "0" {
                if let Some(resolved) = i18n.get(&key) {
                    if !resolved.trim().is_empty() {
                        return resolved.trim().to_string();
                    }
                }
            }
        }
        if let Some(txt) = obj.get("text").and_then(Value::as_str) {
            if !txt.trim().is_empty() {
                return txt.trim().to_string();
            }
        }
    }
    String::new()
}

pub(crate) fn prettify_id(raw: &str) -> String {
    let mut parts = Vec::new();
    for tok in raw.split(['_', '-', '/', ':']) {
        let t = tok.trim();
        if t.is_empty() {
            continue;
        }
        let mut chars = t.chars();
        if let Some(first) = chars.next() {
            let mut w = String::new();
            w.extend(first.to_uppercase());
            w.push_str(&chars.as_str().to_ascii_lowercase());
            parts.push(w);
        }
    }
    if parts.is_empty() {
        raw.to_string()
    } else {
        parts.join(" ")
    }
}

pub(crate) fn weapon_type_label(wt: i64) -> Option<(&'static str, &'static str)> {
    match wt {
        1 => Some(("sword", "Sword")),
        2 => Some(("arts_unit", "Arts Unit")),
        3 => Some(("great_sword", "Great Sword")),
        5 => Some(("polearm", "Polearm")),
        6 => Some(("handcannon", "Handcannon")),
        _ => None,
    }
}

fn infer_weapon_type_from_id(wid: &str) -> (&'static str, &'static str) {
    if wid.starts_with("wpn_sword_") {
        ("sword", "Sword")
    } else if wid.starts_with("wpn_claym_") {
        ("great_sword", "Great Sword")
    } else if wid.starts_with("wpn_funnel_") {
        ("arts_unit", "Arts Unit")
    } else if wid.starts_with("wpn_lance_") {
        ("polearm", "Polearm")
    } else if wid.starts_with("wpn_pistol_") {
        ("handcannon", "Handcannon")
    } else {
        ("misc", "Misc / Prop")
    }
}

pub(crate) fn classify_factory_role(quick_bar_type: &str, id: &str) -> (&'static str, &'static str) {
    match quick_bar_type {
        "electric_machine" => ("electric_machine", "Power & Grid"),
        "source_machine" => ("source_machine", "Extraction & Mining"),
        "basic_machine" => ("basic_machine", "Processing Units"),
        "assemble_machine" => ("assemble_machine", "Synthesis & Reactors"),
        "storage" => ("storage", "Logistics & Depots"),
        "battle_machine" => ("battle_machine", "Combat Towers & Turrets"),
        "extra_machine" => ("extra_machine", "Field Mobility & Support"),
        "soil" => ("soil", "Agriculture & Hydroponics"),
        _ => {
            if id.contains("hub") || id.contains("core") {
                ("core_hub", "Core Hubs & PAC")
            } else {
                ("decor_special", "Decor & Special Facilities")
            }
        }
    }
}

fn classify_interactive(id: &str) -> (&'static str, &'static str) {
    if id.contains("spaceship") {
        ("spaceship", "OMV Dijiang & Spaceship")
    } else if id.contains("platform")
        || id.contains("bridge")
        || id.contains("elevator")
        || id.contains("lift")
        || id.contains("door")
        || id.contains("gate")
    {
        ("platform", "Platforms, Bridges & Doors")
    } else if id.contains("chess")
        || id.contains("matrix")
        || id.contains("maze")
        || id.contains("two_state")
        || id.contains("switch")
        || id.contains("laser")
        || id.contains("mirror")
        || id.contains("pillar")
        || id.contains("puzzle")
    {
        ("puzzle", "Puzzles & Mechanisms")
    } else if id.contains("doodad")
        || id.contains("core")
        || id.contains("factory")
        || id.contains("corp")
        || id.contains("generator")
        || id.contains("pipe")
        || id.contains("gas")
    {
        ("doodad", "World Doodads & Cores")
    } else if id.contains("drop_")
        || id.contains("collection")
        || id.contains("mushroom")
        || id.contains("plant")
        || id.contains("chest")
        || id.contains("box")
        || id.contains("crate")
        || id.contains("pie")
        || id.contains("stone")
    {
        ("collectible", "Collectibles, Crates & Flora")
    } else if id.contains("dungeon")
        || id.contains("trigger")
        || id.contains("balloon")
        || id.contains("portal")
        || id.contains("teleporter")
        || id.contains("beacon")
    {
        ("portal", "Portals, Triggers & Landmarks")
    } else {
        ("mechanism", "Other World Mechanisms")
    }
}

pub(crate) fn classify_table(stem_low: &str) -> (&'static str, &'static str) {
    if stem_low.contains("factory")
        || stem_low.contains("blueprint")
        || stem_low.contains("machine")
        || stem_low.contains("formula")
        || stem_low.contains("power")
    {
        ("factory", "AIC Factory & Recipes")
    } else if stem_low.contains("spaceship") || stem_low.contains("room") {
        ("spaceship", "OMV Dijiang & Spaceship")
    } else if stem_low.contains("weapon")
        || stem_low.contains("equip")
        || stem_low.contains("gem")
        || stem_low.contains("suit")
    {
        ("weapons", "Weapons & Equipment")
    } else if stem_low.contains("enemy") || stem_low.contains("monster") || stem_low.contains("drop") {
        ("monsters", "Enemies & Drops")
    } else if stem_low.contains("char")
        || stem_low.contains("skill")
        || stem_low.contains("talent")
        || stem_low.contains("attr")
        || stem_low.contains("potential")
        || stem_low.contains("gacha")
    {
        ("characters", "Characters & Combat")
    } else if stem_low.contains("map")
        || stem_low.contains("domain")
        || stem_low.contains("dungeon")
        || stem_low.contains("level")
        || stem_low.contains("scene")
        || stem_low.contains("region")
        || stem_low.contains("zone")
    {
        ("maps", "Worlds, Maps & Dungeons")
    } else if stem_low.contains("audio")
        || stem_low.contains("i18n")
        || stem_low.contains("voice")
        || stem_low.contains("dialog")
        || stem_low.contains("text")
        || stem_low.contains("sns")
    {
        ("audio", "Audio & Localization")
    } else {
        ("config", "Core & System Config")
    }
}

fn normalize_hex_color(raw: &str) -> Option<String> {
    let s = raw.trim().trim_start_matches('#');
    if s.len() == 6 && s.chars().all(|c| c.is_ascii_hexdigit()) {
        Some(format!("#{}", s.to_ascii_uppercase()))
    } else {
        None
    }
}

fn is_anim_path(low: &str) -> bool {
    low.ends_with(".anim") || low.ends_with(".controller") || low.contains("/morphanim/")
}

fn is_icon_path(low: &str) -> bool {
    (low.ends_with(".png") || low.ends_with(".tga") || low.ends_with(".psd") || low.ends_with(".sprite"))
        && (low.contains("icon") || low.contains("head") || low.contains("avatar") || low.contains("portrait"))
}

fn path_file_stem_lower(path: &str) -> String {
    Path::new(path)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
}

fn extract_id_token(low: &str, prefix: &str) -> Option<String> {
    let mut best: Option<&str> = None;
    let mut search = low;
    while let Some(idx) = search.find(prefix) {
        let after = &search[idx..];
        let end = after
            .find(|c: char| !c.is_ascii_alphanumeric() && c != '_')
            .unwrap_or(after.len());
        let tok = after[..end].trim_end_matches('_');
        if tok.len() > prefix.len() {
            best = Some(tok);
            break;
        }
        search = &after[prefix.len()..];
    }
    best.map(|s| s.to_string())
}

fn canonical_entity_key(tok: &str, prefix: &str, max_parts: usize) -> String {
    let parts: Vec<&str> = tok.split('_').collect();
    if parts.len() >= max_parts {
        parts[..max_parts].join("_")
    } else if !tok.is_empty() {
        tok.to_string()
    } else {
        prefix.trim_end_matches('_').to_string()
    }
}

fn match_factory_id(candidate: &str, by_id: &HashMap<String, FactoryBuildingMeta>, by_len: &[String]) -> Option<String> {
    if by_id.contains_key(candidate) {
        return Some(candidate.to_string());
    }
    for bid in by_len {
        if candidate.len() > bid.len()
            && candidate.starts_with(bid.as_str())
            && candidate.as_bytes().get(bid.len()) == Some(&b'_')
        {
            return Some(bid.clone());
        }
    }
    None
}

fn parse_scene_group(low: &str, region_names: &HashMap<String, String>) -> Option<(String, String, &'static str, String)> {
    let segs: Vec<&str> = low.split('/').collect();
    let idx = segs.iter().position(|s| *s == "scenes")?;
    let tier = *segs.get(idx + 1)?;
    let seg1 = *segs.get(idx + 2)?;
    if seg1.is_empty() || seg1.contains('.') {
        return None;
    }
    let seg2_raw = segs.get(idx + 3).copied().unwrap_or("overview");
    let seg2 = seg2_raw.split('.').next().unwrap_or("overview");
    let seg2 = if seg2.is_empty() { "overview" } else { seg2 };

    let (world_id, zone_id) = if let Some(_rest) = seg1.strip_prefix("indie_") {
        ("indie".to_string(), format!("{seg1}_{seg2}"))
    } else {
        (seg1.to_string(), seg2.to_string())
    };

    let (default_region, default_kind): (&str, &str) = match world_id.as_str() {
        "map01" => ("Valley IV", "zone"),
        "map02" => ("Wuling", "zone"),
        "base01" | "spaceship" => ("Talos-II / OMV Dijiang", "hub"),
        "dung01" => ("Valley IV Dungeons", "dungeon"),
        "dung02" => ("Wuling Dungeons", "dungeon"),
        "indie" => ("Special & Activity Stages", "activity"),
        _ => ("Other Scenes", "zone"),
    };
    let region = region_names
        .get(&world_id)
        .cloned()
        .unwrap_or_else(|| default_region.to_string());

    let is_kit = tier == "lunascenes"
        || ["terrain", "navmesh", "hlod", "farbatch", "bake", "lightmap"]
            .iter()
            .any(|k| zone_id.contains(k));
    let sub_cat = if is_kit { "terrain_kit" } else { default_kind };
    let key = format!("{world_id}/{zone_id}");
    Some((key, region, sub_cat, zone_id))
}

#[derive(Default)]
struct BundleGroup {
    model_bundles: Vec<(u8, String)>,
    anim_bundles: Vec<(u8, String)>,
    icon: Option<(u8, String, String)>,
    asset_count: usize,
    sample_paths: Vec<String>,
}

impl BundleGroup {
    fn note_sample(&mut self, path: &str) {
        self.asset_count += 1;
        if self.sample_paths.len() < 4 && !self.sample_paths.iter().any(|p| p == path) {
            self.sample_paths.push(path.to_string());
        }
    }

    fn push_model(&mut self, prio: u8, bname: &str, path: &str) {
        self.note_sample(path);
        if let Some(cur) = self.model_bundles.iter_mut().find(|(_, b)| b == bname) {
            if prio > cur.0 {
                cur.0 = prio;
            }
        } else {
            self.model_bundles.push((prio, bname.to_string()));
        }
    }

    fn push_anim(&mut self, prio: u8, bname: &str, path: &str) {
        self.note_sample(path);
        if let Some(cur) = self.anim_bundles.iter_mut().find(|(_, b)| b == bname) {
            if prio > cur.0 {
                cur.0 = prio;
            }
        } else {
            self.anim_bundles.push((prio, bname.to_string()));
        }
    }

    fn push_icon(&mut self, prio: u8, bname: &str, path: &str) {
        self.note_sample(path);
        let stem = path_file_stem_lower(path);
        let replace = match &self.icon {
            None => true,
            Some((cur_p, cur_b, _)) => prio > *cur_p || (prio == *cur_p && bname < cur_b.as_str()),
        };
        if replace {
            self.icon = Some((prio, bname.to_string(), stem));
        }
    }

    fn push_bundle(&mut self, bname: &str, is_anim: bool, is_icon: bool, path: &str) {
        if is_icon {
            self.push_icon(1, bname, path);
        } else if is_anim {
            self.push_anim(1, bname, path);
        } else {
            self.push_model(1, bname, path);
        }
    }

    fn finish_models(&mut self, limit: usize, prefer_top_tier: bool) -> Vec<String> {
        self.model_bundles
            .sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
        let top_prio = self.model_bundles.first().map(|(p, _)| *p).unwrap_or(0);
        let mut out: Vec<String> = self
            .model_bundles
            .iter()
            .filter(|(p, _)| !prefer_top_tier || top_prio < 3 || *p == top_prio)
            .map(|(_, b)| b.clone())
            .collect();
        out.truncate(limit);
        out
    }

    fn finish_anims(&mut self, limit: usize) -> Vec<String> {
        self.anim_bundles
            .sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
        self.anim_bundles
            .iter()
            .take(limit)
            .map(|(_, b)| b.clone())
            .collect()
    }

    fn finish_icon(&self) -> (Option<String>, Option<String>) {
        match &self.icon {
            Some((_, b, s)) => (
                Some(b.clone()),
                if s.is_empty() { None } else { Some(s.clone()) },
            ),
            None => (None, None),
        }
    }
}

/// Build the complete pure-Rust `EndfieldCatalog` (`endfield_catalog_v2`) from an Endfield VFS directory.
pub fn build_endfield_catalog(root: &Path) -> Result<EndfieldCatalog> {
    let arch = VfsArchive::open(root)?;
    let manifest = EndfieldManifest::from_vfs(&arch)?;

    // Fast lookup of locally present bundle sizes.
    let mut present_bundles: HashMap<String, u64> = HashMap::new();
    for blk in &arch.blocks {
        if !matches!(blk.block_type, 2 | 11) {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                let norm = normalize_bundle_name(&f.file_name);
                if norm.ends_with(".ab") || norm.ends_with(".bundle") {
                    present_bundles.insert(norm, f.length);
                }
            }
        }
    }

    // Load SparkBuffer metadata tables.
    let i18n = build_i18n_map(load_table_json(&arch, "i18ntexttable_en"));
    let char_table = load_table_json(&arch, "charactertable");
    let prof_table = load_table_json(&arch, "charprofessiontable");
    let char_type_table = load_table_json(&arch, "chartypetable");
    let weapon_table = load_table_json(&arch, "weaponbasictable");
    let enemy_type_table = load_table_json(&arch, "displayenemytypetable");
    let enemy_tpl_disp = load_table_json(&arch, "enemytemplatedisplayinfotable");
    let enemy_disp = load_table_json(&arch, "enemydisplayinfotable");
    let fac_table = load_table_json(&arch, "factorybuildingtable");
    let domain_table = load_table_json(&arch, "domaindatatable");
    let map_id_table = load_table_json(&arch, "mapidtable");

    // 1. Profession lookup
    let mut prof_names: HashMap<i64, String> = HashMap::new();
    if let Some(Value::Object(pmap)) = prof_table.as_ref() {
        for (k, v) in pmap {
            if let Ok(pid) = k.parse::<i64>() {
                let nm = resolve_i18n_value(v.get("name"), &i18n);
                if !nm.is_empty() && nm != "0" {
                    prof_names.insert(pid, nm);
                }
            }
        }
    }

    // 2. Element lookup (CharTypeTable)
    let mut element_meta: HashMap<String, (String, String)> = HashMap::new();
    if let Some(Value::Object(emap)) = char_type_table.as_ref() {
        for (k, v) in emap {
            let key = v
                .get("charTypeId")
                .and_then(Value::as_str)
                .unwrap_or(k.as_str())
                .to_ascii_lowercase();
            let mut nm = resolve_i18n_value(v.get("name"), &i18n);
            if nm.is_empty() || nm == "0" {
                nm = prettify_id(&key);
            }
            let color = v
                .get("color")
                .and_then(Value::as_str)
                .and_then(normalize_hex_color)
                .unwrap_or_else(|| "#8F8F99".to_string());
            element_meta.insert(key, (nm, color));
        }
    }

    // 3. Enemy display tier lookup
    let mut enemy_tier_names: HashMap<i64, String> = HashMap::new();
    if let Some(Value::Object(tmap)) = enemy_type_table.as_ref() {
        for (k, v) in tmap {
            if let Ok(tid) = k.parse::<i64>() {
                let nm = resolve_i18n_value(v.get("name"), &i18n);
                if !nm.is_empty() && nm != "0" {
                    enemy_tier_names.insert(tid, nm);
                }
            }
        }
    }

    // 4. Region display names from DomainDataTable & MapIdTable
    let mut region_names: HashMap<String, String> = HashMap::new();
    if let Some(Value::Object(mmap)) = map_id_table.as_ref() {
        for (mid, v) in mmap {
            let low = mid.to_ascii_lowercase();
            let nm = resolve_i18n_value(v.get("showName"), &i18n);
            if !nm.is_empty() && nm != "0" {
                let key = low.split('_').next().unwrap_or(&low).to_string();
                let label = if key == "base01" {
                    format!("{nm} / OMV Dijiang")
                } else {
                    nm
                };
                region_names.insert(key, label);
            }
        }
    }
    if let Some(Value::Object(dmap)) = domain_table.as_ref() {
        for v in dmap.values() {
            let nm = resolve_i18n_value(v.get("domainName").or_else(|| v.get("name")), &i18n);
            if nm.is_empty() || nm == "0" {
                continue;
            }
            if let Some(Value::Array(lgs)) = v.get("levelGroup") {
                for lg in lgs {
                    if let Some(s) = lg.as_str() {
                        let key = s.to_ascii_lowercase().split('_').next().unwrap_or("").to_string();
                        if !key.is_empty() {
                            region_names.entry(key).or_insert_with(|| nm.clone());
                        }
                    }
                }
            }
        }
    }

    // 5. Character metadata
    let mut char_meta: HashMap<String, CharMeta> = HashMap::new();
    if let Some(Value::Object(cmap)) = char_table.as_ref() {
        for (cid, v) in cmap {
            let low = cid.to_ascii_lowercase();
            let mut nm = resolve_i18n_value(v.get("name"), &i18n);
            if nm.is_empty() || nm == "0" {
                nm = resolve_i18n_value(v.get("engName"), &i18n);
            }
            if nm.is_empty() || nm == "0" {
                nm = prettify_id(cid);
            }
            if low == "chr_0002_endminm" && !nm.contains("(M)") {
                nm = format!("{nm} (M)");
            } else if low == "chr_0003_endminf" && !nm.contains("(F)") {
                nm = format!("{nm} (F)");
            }
            let rarity = v.get("rarity").and_then(Value::as_i64);
            let profession = v
                .get("profession")
                .and_then(Value::as_i64)
                .and_then(|p| prof_names.get(&p).cloned());
            let department = {
                let d = resolve_i18n_value(v.get("department"), &i18n);
                if d.is_empty() || d == "0" { None } else { Some(d) }
            };
            let (element, element_color) = v
                .get("charTypeId")
                .and_then(Value::as_str)
                .map(|s| s.to_ascii_lowercase())
                .and_then(|k| element_meta.get(&k).cloned())
                .map(|(n, c)| (Some(n), Some(c)))
                .unwrap_or((None, None));
            let weapon_type = v
                .get("weaponType")
                .and_then(Value::as_i64)
                .and_then(weapon_type_label)
                .map(|(_, lbl)| lbl.to_string());
            let default_weapon_id = v
                .get("defaultWeaponId")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
                .map(|s| s.to_ascii_lowercase());
            char_meta.insert(
                low,
                CharMeta {
                    name: nm,
                    rarity,
                    profession,
                    department,
                    element,
                    element_color,
                    weapon_type,
                    default_weapon_id,
                },
            );
        }
    }

    // 6. Weapon metadata
    let mut wpn_meta: HashMap<String, WeaponMeta> = HashMap::new();
    if let Some(Value::Object(wmap)) = weapon_table.as_ref() {
        for (wid, v) in wmap {
            let low = wid.to_ascii_lowercase();
            let mut nm = resolve_i18n_value(v.get("engName"), &i18n);
            if nm.is_empty() || nm == "0" {
                nm = resolve_i18n_value(v.get("name"), &i18n);
            }
            if nm.is_empty() || nm == "0" {
                nm = prettify_id(wid);
            }
            let rarity = v.get("rarity").and_then(Value::as_i64);
            let model_path = v
                .get("modelPath")
                .and_then(Value::as_str)
                .map(|s| s.to_ascii_lowercase());
            let (weapon_type_key, weapon_type_label) = v
                .get("weaponType")
                .and_then(Value::as_i64)
                .and_then(weapon_type_label)
                .unwrap_or_else(|| infer_weapon_type_from_id(&low));
            wpn_meta.insert(
                low,
                WeaponMeta {
                    name: nm,
                    rarity,
                    model_path,
                    weapon_type_key,
                    weapon_type_label,
                },
            );
        }
    }

    // 7. Enemy metadata (name + displayType)
    let mut enemy_meta: HashMap<String, (String, Option<i64>)> = HashMap::new();
    for src in [enemy_tpl_disp.as_ref(), enemy_disp.as_ref()] {
        if let Some(Value::Object(emap)) = src {
            for (eid, v) in emap {
                let low = eid.to_ascii_lowercase();
                if enemy_meta.contains_key(&low) {
                    continue;
                }
                let nm = resolve_i18n_value(v.get("name"), &i18n);
                let dt = v.get("displayType").and_then(Value::as_i64);
                if !nm.is_empty() && nm != "0" {
                    enemy_meta.insert(low, (nm, dt));
                }
            }
        }
    }

    // 8. FactoryBuildingTable metadata & lookup tables
    let mut fac_meta: HashMap<String, FactoryBuildingMeta> = HashMap::new();
    let mut fac_by_icon: HashMap<String, String> = HashMap::new();
    if let Some(Value::Object(fmap)) = fac_table.as_ref() {
        for (bid, v) in fmap {
            let low = bid.to_ascii_lowercase();
            let mut nm = resolve_i18n_value(v.get("name"), &i18n);
            if nm.is_empty() || nm == "0" {
                nm = prettify_id(bid);
            }
            let quick_bar_type = v
                .get("quickBarType")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_ascii_lowercase();
            let icon_on_panel = v
                .get("iconOnPanel")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_ascii_lowercase();
            let bg_on_panel = v
                .get("bgOnPanel")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_ascii_lowercase();
            if !icon_on_panel.is_empty() {
                fac_by_icon.entry(icon_on_panel.clone()).or_insert_with(|| low.clone());
            }
            if !bg_on_panel.is_empty() {
                fac_by_icon.entry(bg_on_panel.clone()).or_insert_with(|| low.clone());
            }
            fac_meta.insert(
                low,
                FactoryBuildingMeta {
                    name: nm,
                    quick_bar_type,
                    icon_on_panel,
                    bg_on_panel,
                },
            );
        }
    }
    let mut fac_ids_by_len: Vec<String> = fac_meta.keys().cloned().collect();
    fac_ids_by_len.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));

    // Group manifest bundles across standardized + custom Endfield categories.
    let mut char_groups: BTreeMap<String, BundleGroup> = BTreeMap::new();
    let mut wpn_groups: BTreeMap<String, BundleGroup> = BTreeMap::new();
    let mut monster_groups: BTreeMap<String, BundleGroup> = BTreeMap::new();
    let mut npc_groups: BTreeMap<String, BundleGroup> = BTreeMap::new();
    let mut factory_groups: BTreeMap<String, BundleGroup> = BTreeMap::new();
    let mut interactive_groups: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    let mut map_groups: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    let mut prop_groups: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    let mut vfx_groups: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    let mut media2d_groups: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    let mut story_levelseq: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    let mut story_cutscene: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    let mut story_dialog: BTreeMap<String, TaggedGroup> = BTreeMap::new();

    for (bname, paths) in &manifest.paths_by_bundle {
        for p in paths {
            let low = p.to_ascii_lowercase();
            let anim = is_anim_path(&low);
            let icon = is_icon_path(&low);
            let is_dialog = low.contains("/dialog/")
                || low.contains("/timeline/")
                || low.contains("/morphanim/");

            // Story & Cutscenes (capture curated dialog timelines / levelseq / cutscenetransition)
            if let Some(rest) = low.split("/gameplay/levelseq/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("");
                if !seg.is_empty() && !seg.contains('.') {
                    if story_levelseq.len() < 60 || story_levelseq.contains_key(seg) {
                        let tg = story_levelseq.entry(seg.to_string()).or_default();
                        tg.sub_category.get_or_insert_with(|| "levelseq".to_string());
                        tg.region.get_or_insert_with(|| "Level Sequences".to_string());
                        tg.grp.push_bundle(bname, anim, icon, p);
                    }
                    continue;
                }
            }
            if let Some(rest) = low.split("/gameplay/cutscenetransition/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("");
                let key = seg.split('.').next().unwrap_or("");
                if !key.is_empty() {
                    if story_cutscene.len() < 60 || story_cutscene.contains_key(key) {
                        let tg = story_cutscene.entry(key.to_string()).or_default();
                        tg.sub_category.get_or_insert_with(|| "cutscene".to_string());
                        tg.region.get_or_insert_with(|| "Cutscene Transitions".to_string());
                        tg.grp.push_bundle(bname, anim, icon, p);
                    }
                    continue;
                }
            }
            if let Some(rest) = low.split("/gameplay/dialog/timeline/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("");
                if !seg.is_empty() && !seg.contains('.') {
                    if story_dialog.len() < 60 || story_dialog.contains_key(seg) {
                        let tg = story_dialog.entry(seg.to_string()).or_default();
                        tg.sub_category.get_or_insert_with(|| "dialog".to_string());
                        tg.region.get_or_insert_with(|| "Dialog Timelines".to_string());
                        tg.grp.push_bundle(bname, anim, icon, p);
                    }
                    continue;
                }
            }

            // AIC Factory buildings & icons
            if let Some(rest) = low.split("/ciautogenerated/mobile/building/").nth(1) {
                if rest.ends_with(".asset") {
                    let stem = path_file_stem_lower(rest);
                    if let Some(bid) = match_factory_id(&stem, &fac_meta, &fac_ids_by_len) {
                        let prio = if stem == bid { 4 } else { 3 };
                        factory_groups.entry(bid).or_default().push_model(prio, bname, p);
                    }
                    continue;
                }
            }
            if let Some(rest) = low.split("/interactives/postmodels/int_fac_").nth(1) {
                if rest.ends_with(".prefab") {
                    let stem = path_file_stem_lower(rest);
                    let cleaned = stem
                        .strip_suffix("_ecs")
                        .unwrap_or(&stem)
                        .strip_suffix("_postmodel")
                        .unwrap_or(&stem);
                    if let Some(bid) = match_factory_id(cleaned, &fac_meta, &fac_ids_by_len) {
                        factory_groups.entry(bid).or_default().push_model(2, bname, p);
                        continue;
                    }
                }
            }
            if low.contains("/ui/sprites/factory/") {
                let prio = if low.contains("/buildingpaneliconbig/") {
                    Some(4u8)
                } else if low.contains("/buildingpanelicon/") {
                    Some(3u8)
                } else if low.contains("/machinebg/") {
                    Some(2u8)
                } else {
                    None
                };
                if let Some(pr) = prio {
                    let stem = path_file_stem_lower(&low);
                    if let Some(bid) = fac_by_icon.get(&stem) {
                        factory_groups.entry(bid.clone()).or_default().push_icon(pr, bname, p);
                        continue;
                    }
                }
            }

            // World Mechanisms & OMV Dijiang interactives (excluding int_fac_ owned by factory)
            if let Some(rest) = low.split("/interactives/postmodels/").nth(1) {
                if rest.ends_with(".prefab") {
                    let stem = path_file_stem_lower(rest);
                    if stem.starts_with("int_") && !stem.starts_with("int_fac_") {
                        let cid = stem
                            .strip_suffix("_ecs")
                            .unwrap_or(&stem)
                            .strip_suffix("_postmodel")
                            .unwrap_or(&stem)
                            .to_string();
                        if interactive_groups.len() < 300 || interactive_groups.contains_key(&cid) {
                            let (sub, reg) = classify_interactive(&cid);
                            let tg = interactive_groups.entry(cid).or_default();
                            tg.sub_category.get_or_insert_with(|| sub.to_string());
                            tg.region.get_or_insert_with(|| reg.to_string());
                            tg.grp.push_model(3, bname, p);
                        }
                        continue;
                    }
                }
            }

            // Characters (playable operators)
            if let Some(tok) = extract_id_token(&low, "chr_") {
                let key = canonical_entity_key(&tok, "chr_", 3);
                if char_meta.contains_key(&key) {
                    if is_dialog {
                        continue;
                    }
                    let grp = char_groups.entry(key).or_default();
                    if low.contains("/ui/sprites/charimg510/") {
                        grp.push_icon(4, bname, p);
                    } else if low.contains("/ui/sprites/charicon/") {
                        grp.push_icon(3, bname, p);
                    } else if low.contains("/ui/sprites/charhorheadicon/")
                        || low.contains("/ui/sprites/characterportrait/")
                        || low.contains("/ui/sprites/charroundicon/")
                    {
                        grp.push_icon(2, bname, p);
                    } else if icon {
                        grp.push_icon(1, bname, p);
                    } else if low.contains("/prefabs/uimodels/")
                        && low.ends_with(".controller")
                        && !low.contains("/decoitems/")
                    {
                        grp.push_anim(3, bname, p);
                    } else if low.contains("/entityanimator/character/")
                        && low.ends_with(".controller")
                    {
                        grp.push_anim(if low.contains("_optnew") { 1 } else { 2 }, bname, p);
                    } else if anim
                        && (low.contains("/character/") || low.contains("/characters/"))
                    {
                        grp.push_anim(1, bname, p);
                    } else if low.contains("/actors/postmodels/characters/")
                        && low.ends_with(".prefab")
                        && !low.contains("memory_shell")
                    {
                        grp.push_model(3, bname, p);
                    } else if low.contains("/prefabs/uimodels/")
                        && low.ends_with("_uimodel.prefab")
                    {
                        grp.push_model(2, bname, p);
                    }
                    continue;
                }
            }

            // Weapons & Gear
            if let Some(tok) = extract_id_token(&low, "wpn_") {
                let key = canonical_entity_key(&tok, "wpn_", 3);
                if wpn_meta.contains_key(&key) || low.contains("/prefabs/weapons/") {
                    let grp = wpn_groups.entry(key).or_default();
                    if low.contains("/ui/sprites/gachaweapon/") {
                        grp.push_icon(4, bname, p);
                    } else if low.contains("/ui/sprites/itemiconbig/") {
                        grp.push_icon(3, bname, p);
                    } else if low.contains("/ui/sprites/itemicon/") {
                        grp.push_icon(2, bname, p);
                    } else if icon {
                        grp.push_icon(1, bname, p);
                    } else if low.contains("/prefabs/weapons/")
                        && low.ends_with(".prefab")
                        && !low.contains("/effects/prefabs/")
                    {
                        grp.push_model(3, bname, p);
                    }
                }
                continue;
            }

            // Enemies & Bosses -> standardized `monsters` key
            if let Some(tok) = extract_id_token(&low, "eny_") {
                if !is_dialog {
                    let key = canonical_entity_key(&tok, "eny_", 3);
                    let grp = monster_groups.entry(key).or_default();
                    if low.contains("/ui/sprites/monstericon/") {
                        let stem = path_file_stem_lower(&low);
                        grp.push_icon(if stem.starts_with("adventure_") { 3 } else { 4 }, bname, p);
                    } else if icon {
                        grp.push_icon(1, bname, p);
                    } else if low.contains("/entityanimator/enemy/") && low.ends_with(".controller") {
                        grp.push_anim(3, bname, p);
                    } else if anim {
                        grp.push_anim(1, bname, p);
                    } else if low.contains("/actors/postmodels/enemies/")
                        && low.ends_with(".prefab")
                        && !low.contains("_death_postmodel")
                    {
                        grp.push_model(3, bname, p);
                    } else if low.ends_with(".prefab")
                        && !low.contains("/effects/")
                        && !low.contains("/projectile/")
                        && !low.contains("/abilityentity/")
                        && !low.contains("_death_postmodel")
                    {
                        grp.push_model(2, bname, p);
                    }
                }
                continue;
            }

            // NPCs
            if let Some(tok) = extract_id_token(&low, "npc_") {
                if !is_dialog {
                    let key = canonical_entity_key(&tok, "npc_", 3);
                    if npc_groups.len() < 400 || npc_groups.contains_key(&key) {
                        let grp = npc_groups.entry(key).or_default();
                        if icon {
                            grp.push_icon(2, bname, p);
                        } else if low.contains("/entityanimator/") && low.ends_with(".controller") {
                            grp.push_anim(3, bname, p);
                        } else if anim {
                            grp.push_anim(1, bname, p);
                        } else if low.contains("/actors/postmodels/") && low.ends_with(".prefab") {
                            grp.push_model(3, bname, p);
                        } else if low.ends_with(".prefab")
                            && !low.contains("/effects/")
                            && !low.contains("additionallights")
                            && !low.contains("cameratracks")
                        {
                            grp.push_model(2, bname, p);
                        }
                    }
                }
                continue;
            }

            // Maps & Stages -> standardized `maps` key
            if let Some((key, region, sub_cat, zone_id)) = parse_scene_group(&low, &region_names) {
                if map_groups.len() < 250 || map_groups.contains_key(&key) {
                    let tg = map_groups.entry(key).or_default();
                    if tg.region.is_none() {
                        tg.region = Some(region.clone());
                        tg.sub_category = Some(sub_cat.to_string());
                        tg.display_name = Some(format!("{} — {}", region, prettify_id(&zone_id)));
                    }
                    tg.grp.push_bundle(bname, anim, icon, p);
                }
                continue;
            }

            // Curated Props sub-groups
            if let Some(rest) = low.split("/prefabs/uimodels/decoitems/").nth(1) {
                if rest.ends_with(".prefab") {
                    let stem = path_file_stem_lower(rest);
                    let key = format!("deco:{stem}");
                    if prop_groups.len() < 250 || prop_groups.contains_key(&key) {
                        let tg = prop_groups.entry(key).or_default();
                        tg.sub_category.get_or_insert_with(|| "deco".to_string());
                        tg.region.get_or_insert_with(|| "Operator Deco Items".to_string());
                        tg.display_name.get_or_insert_with(|| prettify_id(&stem));
                        tg.grp.push_model(3, bname, p);
                    }
                    continue;
                }
            }
            if let Some(rest) = low.split("/prefabs/npcattachment/").nth(1) {
                if rest.ends_with(".prefab") {
                    let stem = path_file_stem_lower(rest);
                    let key = format!("handheld:{stem}");
                    if prop_groups.len() < 250 || prop_groups.contains_key(&key) {
                        let tg = prop_groups.entry(key).or_default();
                        tg.sub_category.get_or_insert_with(|| "handheld".to_string());
                        tg.region.get_or_insert_with(|| "NPC Handhelds".to_string());
                        tg.display_name.get_or_insert_with(|| prettify_id(&stem));
                        tg.grp.push_model(3, bname, p);
                    }
                    continue;
                }
            }
            if let Some(rest) = low.split("/arts/entity/item/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("");
                let stem = seg.split('.').next().unwrap_or("");
                if !stem.is_empty() {
                    let key = format!("item:{stem}");
                    if prop_groups.len() < 250 || prop_groups.contains_key(&key) {
                        let tg = prop_groups.entry(key).or_default();
                        tg.sub_category.get_or_insert_with(|| "item".to_string());
                        tg.region.get_or_insert_with(|| "3D Items".to_string());
                        tg.display_name.get_or_insert_with(|| prettify_id(stem));
                        tg.grp.push_bundle(bname, anim, icon, p);
                    }
                    continue;
                }
            }

            // UI & Sprites -> standardized `media2d` key
            if let Some(rest) = low.split("/gameplay/ui/").nth(1) {
                let mut parts = rest.split('/');
                let ui_kind = parts.next().unwrap_or("");
                let sub = parts.next().unwrap_or("");
                if matches!(ui_kind, "sprites" | "prefabs" | "textures" | "animations")
                    && !sub.is_empty()
                    && !sub.contains('.')
                {
                    let key = format!("{ui_kind}:{sub}");
                    if media2d_groups.len() < 160 || media2d_groups.contains_key(&key) {
                        let (sub_cat, reg) = if matches!(
                            sub,
                            "charicon"
                                | "characterportrait"
                                | "charimg510"
                                | "charhorheadicon"
                                | "charroundicon"
                                | "chargacha"
                                | "gachaweapon"
                                | "charbattleicon"
                                | "charremoteicon"
                                | "charremoteicon700"
                        ) {
                            ("portrait", "Portraits & Operator Art")
                        } else if sub.contains("factory") || sub.contains("blueprint") {
                            ("factory_ui", "Factory & Blueprint UI")
                        } else if matches!(sub, "levelmap" | "map" | "minimap") {
                            ("map_ui", "World Map UI")
                        } else if ui_kind == "prefabs" {
                            ("ui_prefab", "UI Screen Prefabs")
                        } else if ui_kind == "textures" {
                            ("texture_pack", "UI Textures")
                        } else {
                            ("sprite_pack", "UI Sprite Packs")
                        };
                        let tg = media2d_groups.entry(key).or_default();
                        tg.sub_category.get_or_insert_with(|| sub_cat.to_string());
                        tg.region.get_or_insert_with(|| reg.to_string());
                        tg.display_name.get_or_insert_with(|| prettify_id(sub));
                        tg.grp.push_bundle(bname, anim, icon, p);
                    }
                    continue;
                }
            }

            // VFX & Particles
            let vfx_info = if let Some(rest) = low.split("/gameplay/effects/prefabs/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("prefabs");
                let stem = seg.split('_').take(3).collect::<Vec<_>>().join("_");
                let stem = stem.split('.').next().unwrap_or("prefabs");
                Some(("prefab", "Effect Prefabs", stem.to_string()))
            } else if let Some(rest) = low.split("/gameplay/effects/vfx/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("vfx");
                let stem = seg.split('.').next().unwrap_or("vfx");
                Some(("vfx_graph", "VFX Graphs", stem.to_string()))
            } else if let Some(rest) = low.split("/arts/effects/map/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("map");
                Some(("map_fx", "Map Effects", seg.split('.').next().unwrap_or("map").to_string()))
            } else if let Some(rest) = low.split("/arts/effects/dialog/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("dialog");
                Some(("dialog_fx", "Dialog Effects", seg.split('.').next().unwrap_or("dialog").to_string()))
            } else if let Some(rest) = low.split("/arts/effects/commonassets/").nth(1) {
                let seg = rest.split('/').next().unwrap_or("common");
                Some(("common_fx", "Common Assets", seg.split('.').next().unwrap_or("common").to_string()))
            } else if EndfieldManifest::classify_path(&low) == "vfx" {
                Some(("misc_fx", "Other VFX", "misc".to_string()))
            } else {
                None
            };
            if let Some((sub_cat, reg, grp_stem)) = vfx_info {
                let key = format!("{sub_cat}:{grp_stem}");
                if vfx_groups.len() < 160 || vfx_groups.contains_key(&key) {
                    let tg = vfx_groups.entry(key).or_default();
                    tg.sub_category.get_or_insert_with(|| sub_cat.to_string());
                    tg.region.get_or_insert_with(|| reg.to_string());
                    tg.display_name.get_or_insert_with(|| prettify_id(&grp_stem));
                    tg.grp.push_bundle(bname, anim, icon, p);
                }
                continue;
            }

            // Remaining world props
            if EndfieldManifest::classify_path(&low) == "props" {
                let segs: Vec<&str> = low.split('/').collect();
                let seg = segs
                    .iter()
                    .position(|s| matches!(*s, "props" | "prop" | "items" | "item"))
                    .and_then(|i| segs.get(i + 1))
                    .copied()
                    .filter(|s| !s.contains('.') && !s.is_empty())
                    .unwrap_or("misc");
                let key = format!("world_prop:{seg}");
                if prop_groups.len() < 250 || prop_groups.contains_key(&key) {
                    let tg = prop_groups.entry(key).or_default();
                    tg.sub_category.get_or_insert_with(|| "world_prop".to_string());
                    tg.region.get_or_insert_with(|| "World Props".to_string());
                    tg.display_name.get_or_insert_with(|| prettify_id(seg));
                    tg.grp.push_bundle(bname, anim, icon, p);
                }
            }
        }
    }

    // Match WeaponBasicTable `modelPath` explicitly onto bundle names.
    for (wid, meta) in &wpn_meta {
        if let Some(mp) = &meta.model_path {
            let needle = format!("assets/beyond/dynamicassets/{mp}");
            if let Some(bname) = manifest.bundle_by_path.get(&needle) {
                wpn_groups.entry(wid.clone()).or_default().push_model(3, bname, &needle);
            }
        }
    }

    let summarize_bundles = |bundles: &[String], anims: &[String], icon: Option<&str>| -> (bool, u64) {
        let mut present = false;
        let mut bytes = 0u64;
        for b in bundles.iter().chain(anims.iter()) {
            if let Some(&sz) = present_bundles.get(b) {
                present = true;
                bytes = bytes.saturating_add(sz);
            }
        }
        if let Some(ic) = icon {
            if let Some(&sz) = present_bundles.get(ic) {
                present = true;
                bytes = bytes.saturating_add(sz);
            }
        }
        (present, bytes)
    };

    let mut entries: Vec<CatalogEntry> = Vec::new();

    // 1. Characters (skip empty placeholder entries like chr_9000_endmin)
    let mut char_keys: Vec<String> = char_meta.keys().cloned().collect();
    char_keys.sort();
    for cid in char_keys {
        let meta = char_meta.remove(&cid).unwrap();
        let mut grp = char_groups.remove(&cid).unwrap_or_default();
        let bundles = grp.finish_models(8, true);
        let anim_bundles = grp.finish_anims(16);
        let (icon_bundle, icon_name) = grp.finish_icon();
        if bundles.is_empty() && anim_bundles.is_empty() && icon_bundle.is_none() {
            continue;
        }
        let (present, size_bytes) =
            summarize_bundles(&bundles, &anim_bundles, icon_bundle.as_deref());
        let subtitle = match (&meta.element, &meta.profession) {
            (Some(el), Some(pr)) => Some(format!("{el} • {pr}")),
            (None, Some(pr)) => Some(pr.clone()),
            (Some(el), None) => Some(el.clone()),
            (None, None) => Some(cid.clone()),
        };
        entries.push(CatalogEntry {
            id: cid,
            name: meta.name,
            category: "characters".into(),
            subtitle,
            rarity: meta.rarity,
            profession: meta.profession,
            department: meta.department,
            element: meta.element,
            element_color: meta.element_color,
            weapon_type: meta.weapon_type,
            sub_category: meta.default_weapon_id,
            region: None,
            has_mesh: !bundles.is_empty(),
            bundles,
            anim_bundles,
            icon_bundle,
            icon_name,
            pck_path: None,
            table_name: None,
            asset_count: grp.asset_count,
            size_bytes,
            present,
            sample_paths: grp.sample_paths,
        });
    }

    // 2. Monsters (Enemies & Bosses)
    for (eid, mut grp) in monster_groups {
        let bundles = grp.finish_models(12, true);
        let anim_bundles = grp.finish_anims(16);
        let (icon_bundle, icon_name) = grp.finish_icon();
        let (present, size_bytes) =
            summarize_bundles(&bundles, &anim_bundles, icon_bundle.as_deref());
        let (nm, tier_label) = match enemy_meta.get(&eid) {
            Some((n, dt)) => {
                let tl = dt
                    .and_then(|t| enemy_tier_names.get(&t).cloned())
                    .unwrap_or_else(|| "Common".to_string());
                (n.clone(), tl)
            }
            None => (prettify_id(&eid), "Common".to_string()),
        };
        let sub_key = tier_label.to_ascii_lowercase();
        entries.push(CatalogEntry {
            id: eid,
            name: nm,
            category: "monsters".into(),
            subtitle: Some(format!("{tier_label} • {} asset(s)", grp.asset_count)),
            rarity: None,
            profession: None,
            department: None,
            element: None,
            element_color: None,
            weapon_type: None,
            sub_category: Some(sub_key),
            region: Some(tier_label),
            has_mesh: !bundles.is_empty(),
            bundles,
            anim_bundles,
            icon_bundle,
            icon_name,
            pck_path: None,
            table_name: None,
            asset_count: grp.asset_count,
            size_bytes,
            present,
            sample_paths: grp.sample_paths,
        });
    }

    // 3. NPCs
    for (nid, mut grp) in npc_groups {
        let bundles = grp.finish_models(8, true);
        let anim_bundles = grp.finish_anims(8);
        let (icon_bundle, icon_name) = grp.finish_icon();
        let (present, size_bytes) =
            summarize_bundles(&bundles, &anim_bundles, icon_bundle.as_deref());
        let is_special = ["bot", "drone", "pet", "animal", "creature", "cat", "dog", "bird", "fish"]
            .iter()
            .any(|kw| nid.contains(kw));
        let is_story = grp.sample_paths.iter().any(|sp| {
            let l = sp.to_ascii_lowercase();
            l.contains("/postmodels/npc/") || l.contains("/char")
        });
        let (sub, reg) = if is_special {
            ("special", "Special / Creatures")
        } else if is_story {
            ("story", "Story & Named NPCs")
        } else {
            ("world", "World NPCs")
        };
        entries.push(CatalogEntry {
            id: nid.clone(),
            name: prettify_id(&nid),
            category: "npcs".into(),
            subtitle: Some(format!("{reg} • {} asset(s)", grp.asset_count)),
            rarity: None,
            profession: None,
            department: None,
            element: None,
            element_color: None,
            weapon_type: None,
            sub_category: Some(sub.into()),
            region: Some(reg.into()),
            has_mesh: !bundles.is_empty(),
            bundles,
            anim_bundles,
            icon_bundle,
            icon_name,
            pck_path: None,
            table_name: None,
            asset_count: grp.asset_count,
            size_bytes,
            present,
            sample_paths: grp.sample_paths,
        });
    }

    // 4. Weapons & Gear
    let mut wpn_keys: HashSet<String> = wpn_meta.keys().cloned().collect();
    for (k, grp) in &wpn_groups {
        if !grp.model_bundles.is_empty() {
            wpn_keys.insert(k.clone());
        }
    }
    let mut wpn_sorted: Vec<String> = wpn_keys.into_iter().collect();
    wpn_sorted.sort();
    for wid in wpn_sorted {
        let (nm, rarity, wt_key, wt_label) = match wpn_meta.get(&wid) {
            Some(m) => (m.name.clone(), m.rarity, m.weapon_type_key, m.weapon_type_label),
            None => {
                let (k, l) = infer_weapon_type_from_id(&wid);
                (prettify_id(&wid), None, k, l)
            }
        };
        let mut grp = wpn_groups.remove(&wid).unwrap_or_default();
        let bundles = grp.finish_models(8, true);
        let anim_bundles = grp.finish_anims(8);
        let (icon_bundle, icon_name) = grp.finish_icon();
        let (present, size_bytes) =
            summarize_bundles(&bundles, &anim_bundles, icon_bundle.as_deref());
        let subtitle = match rarity {
            Some(r) => Some(format!("{r}★ • {wt_label}")),
            None => Some(wt_label.to_string()),
        };
        entries.push(CatalogEntry {
            id: wid,
            name: nm,
            category: "weapons".into(),
            subtitle,
            rarity,
            profession: None,
            department: None,
            element: None,
            element_color: None,
            weapon_type: Some(wt_label.into()),
            sub_category: Some(wt_key.into()),
            region: None,
            has_mesh: !bundles.is_empty(),
            bundles,
            anim_bundles,
            icon_bundle,
            icon_name,
            pck_path: None,
            table_name: None,
            asset_count: grp.asset_count,
            size_bytes,
            present,
            sample_paths: grp.sample_paths,
        });
    }

    // 5. AIC Factory & Grid
    let mut fac_keys: Vec<String> = fac_meta.keys().cloned().collect();
    fac_keys.sort();
    for bid in fac_keys {
        let meta = fac_meta.get(&bid).unwrap();
        let mut grp = factory_groups.remove(&bid).unwrap_or_default();
        let bundles = grp.finish_models(8, true);
        let anim_bundles = grp.finish_anims(4);
        let (icon_bundle, mut icon_name) = grp.finish_icon();
        if bundles.is_empty() && icon_bundle.is_none() {
            continue;
        }
        if icon_name.is_none() {
            if !meta.icon_on_panel.is_empty() {
                icon_name = Some(meta.icon_on_panel.clone());
            } else if !meta.bg_on_panel.is_empty() {
                icon_name = Some(meta.bg_on_panel.clone());
            }
        }
        let (sub_key, reg_label) = classify_factory_role(&meta.quick_bar_type, &bid);
        let (present, size_bytes) =
            summarize_bundles(&bundles, &anim_bundles, icon_bundle.as_deref());
        entries.push(CatalogEntry {
            id: bid,
            name: meta.name.clone(),
            category: "factory".into(),
            subtitle: Some(reg_label.to_string()),
            rarity: None,
            profession: None,
            department: None,
            element: None,
            element_color: None,
            weapon_type: None,
            sub_category: Some(sub_key.into()),
            region: Some(reg_label.into()),
            has_mesh: !bundles.is_empty(),
            bundles,
            anim_bundles,
            icon_bundle,
            icon_name,
            pck_path: None,
            table_name: None,
            asset_count: grp.asset_count,
            size_bytes,
            present,
            sample_paths: grp.sample_paths,
        });
    }

    // Helper for TaggedGroup categories
    let mut emit_tagged = |cat: &str,
                           groups: BTreeMap<String, TaggedGroup>,
                           max_model: usize,
                           max_anim: usize,
                           has_mesh_default: bool| {
        for (gid, mut tg) in groups {
            let bundles = tg.grp.finish_models(max_model, false);
            let anim_bundles = tg.grp.finish_anims(max_anim);
            let (icon_bundle, icon_name) = tg.grp.finish_icon();
            let (present, size_bytes) =
                summarize_bundles(&bundles, &anim_bundles, icon_bundle.as_deref());
            let nm = tg.display_name.unwrap_or_else(|| prettify_id(&gid));
            let subtitle = tg
                .region
                .as_deref()
                .map(|r| format!("{r} • {} asset(s)", tg.grp.asset_count))
                .unwrap_or_else(|| format!("{} asset(s)", tg.grp.asset_count));
            entries.push(CatalogEntry {
                id: gid,
                name: nm,
                category: cat.into(),
                subtitle: Some(subtitle),
                rarity: None,
                profession: None,
                department: None,
                element: None,
                element_color: None,
                weapon_type: None,
                sub_category: tg.sub_category,
                region: tg.region,
                has_mesh: has_mesh_default && !bundles.is_empty(),
                bundles,
                anim_bundles,
                icon_bundle,
                icon_name,
                pck_path: None,
                table_name: None,
                asset_count: tg.grp.asset_count,
                size_bytes,
                present,
                sample_paths: tg.grp.sample_paths,
            });
        }
    };

    emit_tagged("interactives", interactive_groups, 8, 0, true);
    emit_tagged("props", prop_groups, 16, 0, true);
    emit_tagged("maps", map_groups, 24, 0, true);
    emit_tagged("vfx", vfx_groups, 24, 0, false);
    emit_tagged("media2d", media2d_groups, 24, 0, false);

    // Merge story groups (capped at 160 total)
    let mut story_all: BTreeMap<String, TaggedGroup> = BTreeMap::new();
    for (prefix, src) in [
        ("levelseq:", story_levelseq),
        ("cutscene:", story_cutscene),
        ("dialog:", story_dialog),
    ] {
        for (k, tg) in src {
            if story_all.len() >= 160 {
                break;
            }
            story_all.insert(format!("{prefix}{k}"), tg);
        }
    }
    emit_tagged("story", story_all, 16, 8, false);

    // 6. Audio `.pck` archives
    for blk in &arch.blocks {
        if !matches!(blk.block_type, 1 | 9 | 12 | 21 | 101 | 102 | 103 | 104) {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                let low = f.file_name.to_ascii_lowercase();
                if !low.ends_with(".pck") {
                    continue;
                }
                let stem = Path::new(&f.file_name)
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .unwrap_or(&f.file_name);
                let (sub, reg) = if ["english", "chinese", "japanese", "korean", "voice"]
                    .iter()
                    .any(|kw| low.contains(kw))
                {
                    ("voice", "Voice Packs")
                } else if low.contains("init") {
                    ("init", "Init Audio")
                } else if low.contains("hotfix") {
                    ("hotfix", "Hotfix Audio")
                } else {
                    ("core", "Core SoundBanks & Streams")
                };
                entries.push(CatalogEntry {
                    id: low,
                    name: prettify_id(stem),
                    category: "audio".into(),
                    subtitle: Some(f.file_name.clone()),
                    rarity: None,
                    profession: None,
                    department: None,
                    element: None,
                    element_color: None,
                    weapon_type: None,
                    sub_category: Some(sub.into()),
                    region: Some(reg.into()),
                    bundles: Vec::new(),
                    anim_bundles: Vec::new(),
                    icon_bundle: None,
                    icon_name: None,
                    pck_path: Some(f.file_name.clone()),
                    table_name: None,
                    asset_count: 1,
                    size_bytes: f.length,
                    has_mesh: false,
                    present: true,
                    sample_paths: vec![f.file_name.clone()],
                });
            }
        }
    }

    // 7. SparkBuffer tables (categorized into 8 Endfield domains)
    let mut table_seen = HashSet::new();
    for blk in &arch.blocks {
        if blk.block_type != 18 {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                if !f.file_name.to_ascii_lowercase().ends_with(".bytes") {
                    continue;
                }
                let stem = Path::new(&f.file_name)
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .unwrap_or("table")
                    .to_string();
                let key = stem.to_ascii_lowercase();
                if !table_seen.insert(key.clone()) {
                    continue;
                }
                let (sub, reg) = classify_table(&key);
                entries.push(CatalogEntry {
                    id: key,
                    name: prettify_id(&stem),
                    category: "tables".into(),
                    subtitle: Some(f.file_name.clone()),
                    rarity: None,
                    profession: None,
                    department: None,
                    element: None,
                    element_color: None,
                    weapon_type: None,
                    sub_category: Some(sub.into()),
                    region: Some(reg.into()),
                    bundles: Vec::new(),
                    anim_bundles: Vec::new(),
                    icon_bundle: None,
                    icon_name: None,
                    pck_path: None,
                    table_name: Some(stem),
                    asset_count: 1,
                    size_bytes: f.length,
                    has_mesh: false,
                    present: true,
                    sample_paths: vec![f.file_name.clone()],
                });
            }
        }
    }

    let mut category_counts: BTreeMap<String, usize> = BTreeMap::new();
    for e in &entries {
        *category_counts.entry(e.category.clone()).or_insert(0) += 1;
    }

    let stats = manifest.stats();
    Ok(EndfieldCatalog {
        schema: "endfield_catalog_v2".into(),
        game_root: root.display().to_string(),
        manifest_version: stats.version_tag,
        bundle_count: stats.bundle_count,
        asset_path_count: stats.asset_path_count,
        dep_edges: stats.bundle_dep_edges,
        category_counts,
        entries,
    })
}

/// Atomically serialize `EndfieldCatalog` JSON to `out_path`.
pub fn write_catalog_json(catalog: &EndfieldCatalog, out_path: &Path) -> Result<()> {
    if let Some(parent) = out_path.parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent)?;
        }
    }
    let tmp = out_path.with_file_name(format!(
        ".{}.{}.tmp",
        out_path
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or("catalog"),
        std::process::id()
    ));
    let bytes = serde_json::to_vec_pretty(catalog)?;
    std::fs::write(&tmp, bytes)?;
    std::fs::rename(&tmp, out_path).map_err(OgError::Io)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_i18n_and_direct_strings() {
        let mut i18n = HashMap::new();
        i18n.insert("12345".into(), "Perlica".into());

        let v_direct = Value::String("Direct".into());
        assert_eq!(resolve_i18n_value(Some(&v_direct), &i18n), "Direct");

        let v_obj = serde_json::json!({ "id": 12345, "text": "" });
        assert_eq!(resolve_i18n_value(Some(&v_obj), &i18n), "Perlica");

        let v_fallback = serde_json::json!({ "id": 99999, "text": "Fallback" });
        assert_eq!(resolve_i18n_value(Some(&v_fallback), &i18n), "Fallback");
    }

    #[test]
    fn extracts_and_canonicalizes_entity_tokens() {
        let p = "assets/beyond/dynamicassets/characters/chr_0004_pelica/chr_0004_pelica_body.prefab";
        let tok = extract_id_token(p, "chr_").unwrap();
        assert_eq!(canonical_entity_key(&tok, "chr_", 3), "chr_0004_pelica");
        assert_eq!(prettify_id("wpn_claym_0003"), "Wpn Claym 0003");
    }

    #[test]
    fn classifies_weapon_types_factory_roles_and_tables() {
        assert_eq!(weapon_type_label(1), Some(("sword", "Sword")));
        assert_eq!(weapon_type_label(2), Some(("arts_unit", "Arts Unit")));
        assert_eq!(weapon_type_label(3), Some(("great_sword", "Great Sword")));
        assert_eq!(weapon_type_label(5), Some(("polearm", "Polearm")));
        assert_eq!(weapon_type_label(6), Some(("handcannon", "Handcannon")));
        assert_eq!(weapon_type_label(99), None);

        assert_eq!(
            classify_factory_role("battle_machine", "battle_cannon_1"),
            ("battle_machine", "Combat Towers & Turrets")
        );
        assert_eq!(
            classify_factory_role("", "sp_hub_1"),
            ("core_hub", "Core Hubs & PAC")
        );
        assert_eq!(
            classify_factory_role("electric_machine", "power_pole_2"),
            ("electric_machine", "Power & Grid")
        );

        assert_eq!(
            classify_table("factorybuildingtable"),
            ("factory", "AIC Factory & Recipes")
        );
        assert_eq!(
            classify_table("spaceshiproomtable"),
            ("spaceship", "OMV Dijiang & Spaceship")
        );
        assert_eq!(
            classify_table("weaponbasictable"),
            ("weapons", "Weapons & Equipment")
        );
        assert_eq!(
            classify_table("i18ntexttable_en"),
            ("audio", "Audio & Localization")
        );

        let regions = HashMap::from([("map01".to_string(), "Valley IV".to_string())]);
        let parsed = parse_scene_group(
            "assets/beyond/scenes/mainstory/map01/lv006/chunk.prefab",
            &regions,
        )
        .unwrap();
        assert_eq!(parsed.0, "map01/lv006");
        assert_eq!(parsed.1, "Valley IV");
        assert_eq!(parsed.2, "zone");

        let kit = parse_scene_group(
            "assets/beyond/scenes/mobile/map02/terrain/t0.asset",
            &regions,
        )
        .unwrap();
        assert_eq!(kit.0, "map02/terrain");
        assert_eq!(kit.2, "terrain_kit");
    }
}
