//! Parallel Unity Material JSON loader and material-to-texture PathID resolver (Phase 17).
//!
//! Matches `openzenless/indexer.py::load_game_materials` and `resolve_material_textures` exactly.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::Result;

const RESOLVE_TEX_SLOTS: &[&str] = &[
    "_MainTex",
    "_BaseMap",
    "_BaseColorMap",
    "_Diffuse",
    "_Albedo",
    "_MainTex0",
    "_BaseColor",
    "_ColorMap",
];

const LOAD_TEX_SLOTS: &[&str] = &[
    "_BaseMap",
    "_BaseColorMap",
    "_ColorIDMap",
    "_MainTex",
    "_DiffuseTex",
    "_Diffuse",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GameMaterialInfo {
    pub shader: String,
    pub is_decal: bool,
    pub is_water: bool,
    pub color: Option<[f64; 4]>,
    pub alpha_clip: bool,
    pub cutoff: f64,
    pub blend: bool,
    pub double_sided: bool,
    pub emissive_enabled: bool,
    pub is_char_shader: bool,
    pub smoothness: f64,
    pub specular: f64,
    pub rim_glow: f64,
    pub rim_color: [f64; 3],
    pub shallow_tint: [f64; 3],
    pub shadow_tint: [f64; 3],
    pub spec_color: [f64; 3],
    pub main_tex: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct MaterialTexResolveResult {
    pub mat_to_tex: BTreeMap<String, String>,
    pub needed_blks: Vec<String>,
    pub needed_tex: Vec<String>,
}

#[inline]
fn val_to_f64(v: Option<&Value>, default: f64) -> f64 {
    match v {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(default),
        Some(Value::Bool(b)) => if *b { 1.0 } else { 0.0 },
        Some(Value::String(s)) => s.trim().parse::<f64>().unwrap_or(default),
        _ => default,
    }
}

#[inline]
fn dict_color_f64(obj: Option<&Value>, k: &str, default: f64) -> f64 {
    obj.and_then(|v| v.as_object())
        .and_then(|m| m.get(k))
        .map(|v| val_to_f64(Some(v), default))
        .unwrap_or(default)
}

#[inline]
fn tex_name_stem_lower(name: &str) -> String {
    let trimmed = name.trim();
    Path::new(trimmed.replace('\\', "/").as_str())
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(trimmed)
        .to_lowercase()
}

fn sorted_json_files(dir: &Path) -> Vec<PathBuf> {
    let Ok(rd) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut out: Vec<PathBuf> = rd
        .filter_map(|e| e.ok().map(|x| x.path()))
        .filter(|p| {
            p.extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("json"))
                .unwrap_or(false)
        })
        .collect();
    out.sort();
    out
}

fn collect_materials_subdirs(root: &Path, out: &mut Vec<PathBuf>) {
    let Ok(rd) = fs::read_dir(root) else {
        return;
    };
    let mut entries: Vec<PathBuf> = rd.filter_map(|e| e.ok().map(|x| x.path())).collect();
    entries.sort();
    for p in entries {
        if p.is_dir() {
            if p.file_name().and_then(|n| n.to_str()) == Some("Materials") {
                out.push(p.clone());
            }
            collect_materials_subdirs(&p, out);
        }
    }
}

/// Parse Unity `Material/*.json` sidecar files in parallel, preserving exact Python precedence & parity.
pub fn load_game_materials(model_dir: &Path) -> Result<BTreeMap<String, GameMaterialInfo>> {
    let mut json_files = Vec::new();
    for cand in [model_dir.join("Material"), model_dir.join("Animator").join("Materials")] {
        if cand.is_dir() {
            json_files.extend(sorted_json_files(&cand));
        }
    }
    if model_dir.is_dir() {
        let mut mat_subs = Vec::new();
        collect_materials_subdirs(model_dir, &mut mat_subs);
        mat_subs.sort();
        for sub in mat_subs {
            json_files.extend(sorted_json_files(&sub));
        }
    }
    if json_files.is_empty() {
        return Ok(BTreeMap::new());
    }

    let mut seen_keys: HashSet<String> = HashSet::new();
    let mut deduped: Vec<(String, PathBuf)> = Vec::new();
    for p in json_files {
        let Some(stem) = p.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        let key = stem.to_lowercase();
        if seen_keys.insert(key.clone()) {
            deduped.push((key, p));
        }
    }

    // Parse JSON files in parallel, keeping deterministic index order.
    let parsed_opt: Vec<Option<(String, Value)>> = deduped
        .into_par_iter()
        .map(|(key, path)| {
            let raw = fs::read(&path).ok()?;
            let s = String::from_utf8_lossy(&raw);
            let val: Value = serde_json::from_str(&s).ok()?;
            Some((key, val))
        })
        .collect();

    let mut parsed: Vec<(String, Value)> = Vec::with_capacity(parsed_opt.len());
    let mut pid_to_tex: HashMap<i64, String> = HashMap::new();
    for item in parsed_opt.into_iter().flatten() {
        if let Some(te_scan) = item
            .1
            .get("m_SavedProperties")
            .and_then(|sp| sp.get("m_TexEnvs"))
            .and_then(|t| t.as_object())
        {
            for sv in te_scan.values() {
                let Some(tx) = sv.get("m_Texture").and_then(|t| t.as_object()) else {
                    continue;
                };
                let Some(pid) = tx.get("m_PathID").and_then(|v| {
                    if v.is_boolean() { None } else { v.as_i64() }
                }) else {
                    continue;
                };
                if pid == 0 {
                    continue;
                }
                let nm = tx
                    .get("m_Name")
                    .or_else(|| tx.get("Name"))
                    .and_then(|v| v.as_str())
                    .map(str::trim)
                    .unwrap_or("");
                if !nm.is_empty() {
                    pid_to_tex.entry(pid).or_insert_with(|| tex_name_stem_lower(nm));
                }
            }
        }
        parsed.push(item);
    }

    let mut out = BTreeMap::new();
    for (key, d) in parsed {
        let Some(root) = d.as_object() else {
            continue;
        };
        let shader_obj = root.get("m_Shader").and_then(|v| v.as_object());
        let shader = shader_obj
            .and_then(|s| s.get("Name").or_else(|| s.get("m_Name")))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let sh_low = shader.to_lowercase();
        let sp = root.get("m_SavedProperties").and_then(|v| v.as_object());
        let fl = sp.and_then(|m| m.get("m_Floats")).and_then(|v| v.as_object());
        let cl = sp.and_then(|m| m.get("m_Colors")).and_then(|v| v.as_object());
        let te = sp.and_then(|m| m.get("m_TexEnvs")).and_then(|v| v.as_object());

        let col_d = cl.and_then(|m| m.get("_BaseColor").or_else(|| m.get("_Color")));
        let shallow_d = cl.and_then(|m| m.get("_ShallowColor"));
        let deep_d = cl.and_then(|m| m.get("_DeepColor"));
        let shadow_d = cl.and_then(|m| m.get("_ShadowColor"));
        let spec_d = cl.and_then(|m| m.get("_SpecularColor"));
        let rim_d = cl.and_then(|m| m.get("_RimGlowLightColor"));

        let rim_color = if rim_d.and_then(|v| v.as_object()).is_some() {
            let rr = dict_color_f64(rim_d, "r", 1.0);
            let rg = dict_color_f64(rim_d, "g", 1.0);
            let rb = dict_color_f64(rim_d, "b", 1.0);
            let max_c = rr.max(rg).max(rb).max(1e-4);
            let scale = if max_c < 0.8 { (1.0 / max_c).min(1.8) } else { 1.0 };
            [
                (rr * scale).clamp(0.0, 1.0),
                (rg * scale).clamp(0.0, 1.0),
                (rb * scale).clamp(0.0, 1.0),
            ]
        } else {
            [1.0, 1.0, 1.0]
        };

        let mut main_tex: Option<String> = None;
        let mut fallback_non_diff: Option<String> = None;
        if let Some(te_map) = te {
            for &slot in LOAD_TEX_SLOTS {
                let Some(tx) = te_map
                    .get(slot)
                    .and_then(|sv| sv.get("m_Texture"))
                    .and_then(|t| t.as_object())
                else {
                    continue;
                };
                let mut cand: Option<String> = None;
                if let Some(nm) = tx.get("m_Name").or_else(|| tx.get("Name")).and_then(|v| v.as_str()) {
                    let tr = nm.trim();
                    if !tr.is_empty() {
                        cand = Some(tex_name_stem_lower(tr));
                    }
                }
                if cand.is_none() {
                    if let Some(pid) = tx.get("m_PathID").and_then(|v| {
                        if v.is_boolean() { None } else { v.as_i64() }
                    }) {
                        if pid != 0 {
                            cand = pid_to_tex.get(&pid).cloned();
                        }
                    }
                }
                if let Some(c) = cand {
                    if c.ends_with("_n") || c.ends_with("_m") {
                        if fallback_non_diff.is_none() {
                            fallback_non_diff = Some(c);
                        }
                        continue;
                    }
                    main_tex = Some(c);
                    break;
                }
            }
        }
        if main_tex.is_none() {
            main_tex = fallback_non_diff;
        }

        let is_water = sh_low.contains("water")
            || (main_tex.is_none()
                && key.contains("_water_")
                && shallow_d.and_then(|v| v.as_object()).is_some());

        let mut mat_color: Option<[f64; 4]> = if col_d.and_then(|v| v.as_object()).is_some() {
            Some([
                dict_color_f64(col_d, "r", 1.0),
                dict_color_f64(col_d, "g", 1.0),
                dict_color_f64(col_d, "b", 1.0),
                dict_color_f64(col_d, "a", 1.0),
            ])
        } else {
            None
        };

        if is_water && main_tex.is_none() {
            mat_color = if shallow_d.and_then(|v| v.as_object()).is_some()
                && deep_d.and_then(|v| v.as_object()).is_some()
            {
                Some([
                    dict_color_f64(shallow_d, "r", 0.14) * 0.65 + dict_color_f64(deep_d, "r", 0.0) * 0.35,
                    dict_color_f64(shallow_d, "g", 0.38) * 0.65 + dict_color_f64(deep_d, "g", 0.71) * 0.35,
                    dict_color_f64(shallow_d, "b", 0.48) * 0.65 + dict_color_f64(deep_d, "b", 1.0) * 0.35,
                    0.78,
                ])
            } else if shallow_d.and_then(|v| v.as_object()).is_some() {
                Some([
                    dict_color_f64(shallow_d, "r", 0.14),
                    dict_color_f64(shallow_d, "g", 0.38),
                    dict_color_f64(shallow_d, "b", 0.48),
                    0.78,
                ])
            } else {
                Some([0.14, 0.42, 0.56, 0.78])
            };
        }

        let is_transparent_sh = sh_low.contains("transparent");
        let is_glass_key = key == "glass" || key.contains("_glass");
        let is_decal = (shader.is_empty() && te.map(|m| m.contains_key("_BaseColorMap")).unwrap_or(false))
            || key.contains("_decal_");
        let raw_alpha_clip = val_to_f64(fl.and_then(|m| m.get("_AlphaClip")), 0.0) >= 0.5;
        let cutoff = val_to_f64(fl.and_then(|m| m.get("_Cutoff")), 0.5);
        let raw_blend = val_to_f64(fl.and_then(|m| m.get("_Blend")), 0.0) >= 0.5;

        let (alpha_clip, blend) = if main_tex.is_none() && (is_transparent_sh || is_glass_key) {
            if let Some(mc) = mat_color.as_mut() {
                if mc[3] <= 0.05 {
                    mc[3] = 0.32;
                }
            }
            (false, true)
        } else if is_transparent_sh && raw_alpha_clip && cutoff >= 0.95 {
            (false, true)
        } else {
            (raw_alpha_clip, raw_blend || is_transparent_sh || is_water)
        };

        let em_flag = fl.and_then(|m| m.get("_Emission").or_else(|| m.get("_EmissionEnabled")));
        let emissive_enabled = match em_flag {
            None | Some(Value::Null) => true,
            Some(v) => val_to_f64(Some(v), 0.0) > 0.5,
        };
        let is_char_shader = sh_low.contains("character/") || sh_low.contains("napavatar");
        let smoothness = val_to_f64(fl.and_then(|m| m.get("_AlbedoSmoothness")), 0.05).clamp(0.025, 0.14);
        let specular = (val_to_f64(fl.and_then(|m| m.get("_ToonSpecular")), 0.015) * 12.0
            + val_to_f64(fl.and_then(|m| m.get("_SpecIntensity")), 0.1) * 0.55)
            .clamp(0.06, 0.85);
        let rim_glow = val_to_f64(fl.and_then(|m| m.get("_RimGlow")), 0.35).clamp(0.0, 1.0);
        let double_sided = val_to_f64(fl.and_then(|m| m.get("_Cull")), 2.0) < 0.5;

        let shallow_tint = if shallow_d.and_then(|v| v.as_object()).is_some() {
            [
                dict_color_f64(shallow_d, "r", 0.94).clamp(0.65, 1.0),
                dict_color_f64(shallow_d, "g", 0.91).clamp(0.65, 1.0),
                dict_color_f64(shallow_d, "b", 0.93).clamp(0.65, 1.0),
            ]
        } else {
            [0.94, 0.91, 0.93]
        };
        let shadow_tint = if shadow_d.and_then(|v| v.as_object()).is_some() {
            [
                dict_color_f64(shadow_d, "r", 0.84).clamp(0.62, 1.0),
                dict_color_f64(shadow_d, "g", 0.80).clamp(0.62, 1.0),
                dict_color_f64(shadow_d, "b", 0.86).clamp(0.62, 1.0),
            ]
        } else {
            [0.84, 0.80, 0.86]
        };
        let spec_color = if spec_d.and_then(|v| v.as_object()).is_some() {
            [
                dict_color_f64(spec_d, "r", 1.0).clamp(0.0, 1.4),
                dict_color_f64(spec_d, "g", 1.0).clamp(0.0, 1.4),
                dict_color_f64(spec_d, "b", 1.0).clamp(0.0, 1.4),
            ]
        } else {
            [1.0, 1.0, 1.0]
        };

        out.insert(
            key,
            GameMaterialInfo {
                shader,
                is_decal,
                is_water,
                color: mat_color,
                alpha_clip,
                cutoff,
                blend,
                double_sided,
                emissive_enabled,
                is_char_shader,
                smoothness,
                specular,
                rim_glow,
                rim_color,
                shallow_tint,
                shadow_tint,
                spec_color,
                main_tex,
            },
        );
    }

    Ok(out)
}

/// Zero-DOM streaming scan of `tex_pathid_auto.json` extracting only the requested `m_PathID` keys.
fn lookup_tex_pathids(tex_pathid_json: &Path, wanted: &HashSet<String>) -> HashMap<String, (String, String)> {
    use serde::de::{IgnoredAny, MapAccess, Visitor};
    use serde::Deserializer;
    use std::borrow::Cow;

    if wanted.is_empty() || !tex_pathid_json.is_file() {
        return HashMap::new();
    }
    let Ok(raw) = fs::read(tex_pathid_json) else {
        return HashMap::new();
    };

    struct TexPidVisitor<'a> {
        wanted: &'a HashSet<String>,
        found: HashMap<String, (String, String)>,
    }

    impl<'de, 'a> Visitor<'de> for &mut TexPidVisitor<'a> {
        type Value = ();

        fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            formatter.write_str("a JSON object mapping PathID strings to [tex_name, blk_name] pairs")
        }

        fn visit_map<M>(self, mut map: M) -> std::result::Result<(), M::Error>
        where
            M: MapAccess<'de>,
        {
            while let Some(key) = map.next_key::<Cow<'de, str>>()? {
                if self.wanted.contains(key.as_ref()) {
                    let val: Value = map.next_value()?;
                    if let Value::Array(arr) = val {
                        if arr.len() == 2 {
                            if let (Some(tn), Some(blk)) = (arr[0].as_str(), arr[1].as_str()) {
                                self.found
                                    .insert(key.into_owned(), (tn.to_string(), blk.to_string()));
                            }
                        }
                    }
                    if self.found.len() == self.wanted.len() {
                        while map.next_entry::<IgnoredAny, IgnoredAny>()?.is_some() {}
                        break;
                    }
                } else {
                    map.next_value::<IgnoredAny>()?;
                }
            }
            Ok(())
        }
    }

    let mut de = serde_json::Deserializer::from_slice(&raw);
    let mut visitor = TexPidVisitor {
        wanted,
        found: HashMap::with_capacity(wanted.len()),
    };
    let _ = de.deserialize_map(&mut visitor);
    visitor.found
}

/// Resolve `Material/*.json` diffuse texture `m_PathID` references via `tex_pathid_auto.json`.
pub fn resolve_material_textures(
    dest_dir: &Path,
    tex_pathid_json: &Path,
) -> Result<MaterialTexResolveResult> {
    let mat_dir = dest_dir.join("Material");
    if !mat_dir.is_dir() || !tex_pathid_json.is_file() {
        return Ok(MaterialTexResolveResult::default());
    }
    let files = sorted_json_files(&mat_dir);
    if files.is_empty() {
        return Ok(MaterialTexResolveResult::default());
    }

    let extracted: Vec<Option<(String, String)>> = files
        .into_par_iter()
        .map(|mp| {
            let stem = mp.file_stem()?.to_str()?.to_lowercase();
            let raw = fs::read(&mp).ok()?;
            let s = String::from_utf8_lossy(&raw);
            let d: Value = serde_json::from_str(&s).ok()?;
            let tex_envs = d
                .get("m_SavedProperties")
                .and_then(|sp| sp.get("m_TexEnvs"))
                .and_then(|te| te.as_object())?;
            for &slot in RESOLVE_TEX_SLOTS {
                let Some(mt) = tex_envs
                    .get(slot)
                    .and_then(|tv| tv.get("m_Texture"))
                    .and_then(|v| v.as_object())
                else {
                    continue;
                };
                if mt.get("IsNull").and_then(|v| v.as_bool()).unwrap_or(false) {
                    continue;
                }
                if let Some(pid_v) = mt.get("m_PathID") {
                    let valid = match pid_v {
                        Value::Number(n) => n.as_i64().map(|x| x != 0).unwrap_or(false),
                        Value::String(st) => !st.is_empty() && st != "0",
                        _ => false,
                    };
                    if valid {
                        let pid_s = match pid_v {
                            Value::String(st) => st.clone(),
                            other => other.to_string(),
                        };
                        return Some((stem, pid_s));
                    }
                }
            }
            None
        })
        .collect();

    let wanted: HashSet<String> = extracted
        .iter()
        .filter_map(|x| x.as_ref().map(|(_, p)| p.clone()))
        .collect();
    if wanted.is_empty() {
        return Ok(MaterialTexResolveResult::default());
    }

    let pid_map = lookup_tex_pathids(tex_pathid_json, &wanted);
    let mut res = MaterialTexResolveResult::default();
    let mut seen_blks = HashSet::new();
    let mut seen_tex = HashSet::new();

    for (stem, pid) in extracted.into_iter().flatten() {
        if let Some((tname, blk)) = pid_map.get(&pid) {
            res.mat_to_tex.insert(stem, tname.to_lowercase());
            if !blk.is_empty() && seen_blks.insert(blk.clone()) {
                res.needed_blks.push(blk.clone());
            }
            if !tname.is_empty() && seen_tex.insert(tname.clone()) {
                res.needed_tex.push(tname.clone());
            }
        }
    }
    Ok(res)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn loads_materials_and_resolves_pathids() {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_mat_test_{nanos}"));
        let mat_dir = tmp.join("Material");
        fs::create_dir_all(&mat_dir).unwrap();
        fs::write(
            mat_dir.join("Mat_A.json"),
            r#"{
                "m_Shader": {"Name": "Character/NapAvatar"},
                "m_SavedProperties": {
                    "m_Floats": {"_AlphaClip": 1.0, "_Cutoff": 0.4, "_Cull": 0.0, "_Emission": 0.0},
                    "m_Colors": {"_BaseColor": {"r": 0.5, "g": 0.6, "b": 0.7, "a": 1.0}},
                    "m_TexEnvs": {
                        "_BaseMap": {"m_Texture": {"m_PathID": 12345, "m_Name": "Char_Body_D.png"}}
                    }
                }
            }"#,
        )
        .unwrap();
        fs::write(
            mat_dir.join("Mat_Water.json"),
            r#"{
                "m_Shader": {"Name": "Scene/Water"},
                "m_SavedProperties": {
                    "m_Floats": {},
                    "m_Colors": {"_ShallowColor": {"r": 0.2, "g": 0.4, "b": 0.6}},
                    "m_TexEnvs": {
                        "_MainTex": {"m_Texture": {"m_PathID": 12345}}
                    }
                }
            }"#,
        )
        .unwrap();
        let pid_json = tmp.join("tex_pathid_auto.json");
        fs::write(&pid_json, r#"{"12345": ["Char_Body_D", "Blocks/100.blk"]}"#).unwrap();

        let loaded = load_game_materials(&tmp).unwrap();
        assert_eq!(loaded.len(), 2);
        let a = &loaded["mat_a"];
        assert!(a.is_char_shader && a.alpha_clip && a.double_sided && !a.emissive_enabled);
        assert_eq!(a.main_tex.as_deref(), Some("char_body_d"));
        let w = &loaded["mat_water"];
        assert!(w.is_water && w.blend);
        assert_eq!(w.main_tex.as_deref(), Some("char_body_d")); // cross-material pid_to_tex

        let res = resolve_material_textures(&tmp, &pid_json).unwrap();
        assert_eq!(res.mat_to_tex.get("mat_a").map(String::as_str), Some("char_body_d"));
        assert_eq!(res.needed_blks, vec!["Blocks/100.blk".to_string()]);
        assert_eq!(res.needed_tex, vec!["Char_Body_D".to_string()]);

        let _ = fs::remove_dir_all(&tmp);
    }
}
