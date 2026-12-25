//! Pure-Rust FlatBuffer localization TextMap parser for Zenless Zone Zero.

#[inline]
fn read_le_u16(slice: &[u8], off: usize) -> u16 {
    u16::from_le_bytes(slice[off..off + 2].try_into().unwrap())
}

#[inline]
fn read_le_u32(slice: &[u8], off: usize) -> u32 {
    u32::from_le_bytes(slice[off..off + 4].try_into().unwrap())
}

#[inline]
fn read_le_i32(slice: &[u8], off: usize) -> i32 {
    i32::from_le_bytes(slice[off..off + 4].try_into().unwrap())
}

fn find_flatbuffer_start(buf: &[u8]) -> Option<usize> {
    if buf.len() < 24 {
        return None;
    }

    // Check AnimeStudio Raw TextAsset header: <u32 name_len><name_bytes><pad4><u32 data_len><payload>
    let nlen = read_le_u32(buf, 0) as usize;
    if (1..=128).contains(&nlen) && 8 + nlen < buf.len() {
        let pos = (4 + nlen + 3) & !3;
        if pos + 8 <= buf.len() {
            let dlen = read_le_u32(buf, pos) as usize;
            if (16..=buf.len() - (pos + 4)).contains(&dlen) {
                let candidate = pos + 4;
                if candidate + 4 <= buf.len()
                    && &buf[candidate..candidate + 4] == b"\x0c\x00\x00\x00"
                {
                    return Some(candidate);
                }
            }
        }
    }

    const SIG: &[u8] = b"\x0c\x00\x00\x00\x00\x00\x06\x00\x08\x00\x04\x00\x06\x00";
    if let Some(pos) = buf.windows(SIG.len()).position(|w| w == SIG) {
        return Some(pos);
    }
    if buf.starts_with(b"\x0c\x00\x00\x00") {
        return Some(0);
    }
    None
}

fn read_fb_string(mv: &[u8], pos: usize) -> String {
    if pos + 4 > mv.len() {
        return String::new();
    }
    let rel = read_le_u32(mv, pos) as usize;
    let Some(s_off) = pos.checked_add(rel) else {
        return String::new();
    };
    if s_off + 4 > mv.len() {
        return String::new();
    }
    let slen = read_le_u32(mv, s_off) as usize;
    if slen > 1_000_000 || s_off + 4 + slen > mv.len() {
        return String::new();
    }
    String::from_utf8_lossy(&mv[s_off + 4..s_off + 4 + slen]).into_owned()
}

/// Decode a ZZZ FlatBuffer localization TextAsset (`[(key, text)]`). Pass `limit == 0` for all entries.
pub fn parse_zzz_flatbuffer_textmap(buf: &[u8], limit: usize) -> Vec<(String, String)> {
    let Some(start) = find_flatbuffer_start(buf) else {
        return Vec::new();
    };
    let mv = &buf[start..];
    if mv.len() < 16 {
        return Vec::new();
    }

    let root = read_le_u32(mv, 0) as usize;
    if root + 4 > mv.len() {
        return Vec::new();
    }
    let vt_rel = i64::from(read_le_i32(mv, root));
    let vt_off_i = root as i64 - vt_rel;
    if vt_off_i < 0 {
        return Vec::new();
    }
    let vt_off = vt_off_i as usize;
    if vt_off + 6 > mv.len() {
        return Vec::new();
    }
    let vt_sz = read_le_u16(mv, vt_off) as usize;
    if vt_sz < 6 {
        return Vec::new();
    }
    let f0 = read_le_u16(mv, vt_off + 4) as usize;
    if root + f0 + 4 > mv.len() {
        return Vec::new();
    }
    let vec_rel = read_le_u32(mv, root + f0) as usize;
    let Some(vec_pos) = (root + f0).checked_add(vec_rel) else {
        return Vec::new();
    };
    if vec_pos + 4 > mv.len() {
        return Vec::new();
    }
    let vec_len = read_le_u32(mv, vec_pos) as usize;
    if vec_len > 2_000_000
        || vec_len
            .checked_mul(4)
            .and_then(|b| vec_pos.checked_add(4 + b))
            .is_none_or(|e| e > mv.len())
    {
        return Vec::new();
    }

    let n = if limit > 0 {
        vec_len.min(limit)
    } else {
        vec_len
    };
    let mut out = Vec::with_capacity(n);

    for i in 0..n {
        let epos = vec_pos + 4 + i * 4;
        let t_rel = read_le_u32(mv, epos) as usize;
        let Some(tpos) = epos.checked_add(t_rel) else {
            continue;
        };
        if tpos + 4 > mv.len() {
            continue;
        }
        let evt_rel = i64::from(read_le_i32(mv, tpos));
        let evt_i = tpos as i64 - evt_rel;
        if evt_i < 0 {
            continue;
        }
        let evt = evt_i as usize;
        if evt + 8 > mv.len() {
            continue;
        }
        let ev_sz = read_le_u16(mv, evt) as usize;
        if ev_sz < 8 {
            continue;
        }
        let fo0 = read_le_u16(mv, evt + 4) as usize;
        let fo1 = read_le_u16(mv, evt + 6) as usize;
        if fo0 != 0 && fo1 != 0 && tpos + fo0 + 4 <= mv.len() && tpos + fo1 + 4 <= mv.len() {
            out.push((
                read_fb_string(mv, tpos + fo0),
                read_fb_string(mv, tpos + fo1),
            ));
        }
    }

    out
}

/// Check if the first 5 values look like an English TextMap matching `openzenless/indexer.py`.
pub fn is_english_textmap_sample(entries: &[(String, String)]) -> bool {
    if entries.is_empty() {
        return false;
    }
    let sample: Vec<&str> = entries.iter().take(5).map(|(_, v)| v.as_str()).collect();
    if sample.iter().any(|v| {
        matches!(
            *v,
            "Player Details" | "Check Info" | "Edit Note" | "Add Friend" | "Block Chat"
        )
    }) {
        return true;
    }
    let mut ascii_letters = 0usize;
    let mut non_ascii = 0usize;
    for v in sample {
        for ch in v.chars() {
            if ch.is_ascii_alphabetic() {
                ascii_letters += 1;
            } else if (ch as u32) > 127 {
                non_ascii += 1;
            }
        }
    }
    ascii_letters >= 15 && non_ascii == 0
}

fn json_escape_ascii_str(s: &str, out: &mut String) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\x08' => out.push_str("\\b"),
            '\x0C' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                use std::fmt::Write as _;
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c if (c as u32) > 127 => {
                use std::fmt::Write as _;
                let mut buf = [0u16; 2];
                for u in c.encode_utf16(&mut buf) {
                    let _ = write!(out, "\\u{u:04x}");
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Serialize a `serde_json::Value` identically to Python `json.dumps(obj, indent=2)` (`ensure_ascii=True`).
pub fn to_python_json_pretty_ascii(v: &serde_json::Value) -> String {
    fn write_val(v: &serde_json::Value, depth: usize, out: &mut String) {
        match v {
            serde_json::Value::Null => out.push_str("null"),
            serde_json::Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
            serde_json::Value::Number(n) => out.push_str(&n.to_string()),
            serde_json::Value::String(s) => json_escape_ascii_str(s, out),
            serde_json::Value::Array(arr) => {
                if arr.is_empty() {
                    out.push_str("[]");
                    return;
                }
                out.push_str("[\n");
                for (i, item) in arr.iter().enumerate() {
                    for _ in 0..(depth + 1) {
                        out.push_str("  ");
                    }
                    write_val(item, depth + 1, out);
                    if i + 1 < arr.len() {
                        out.push(',');
                    }
                    out.push('\n');
                }
                for _ in 0..depth {
                    out.push_str("  ");
                }
                out.push(']');
            }
            serde_json::Value::Object(map) => {
                if map.is_empty() {
                    out.push_str("{}");
                    return;
                }
                out.push_str("{\n");
                let len = map.len();
                for (i, (k, val)) in map.iter().enumerate() {
                    for _ in 0..(depth + 1) {
                        out.push_str("  ");
                    }
                    json_escape_ascii_str(k, out);
                    out.push_str(": ");
                    write_val(val, depth + 1, out);
                    if i + 1 < len {
                        out.push(',');
                    }
                    out.push('\n');
                }
                for _ in 0..depth {
                    out.push_str("  ");
                }
                out.push('}');
            }
        }
    }
    let mut out = String::new();
    write_val(v, 0, &mut out);
    out
}

/// Build `oz_textmap_names.json` object matching `openzenless/indexer.py::build_textmap_catalog_names`.
pub fn build_textmap_catalog_names(entries: &[(String, String)], blk_rel: &str) -> serde_json::Value {
    use regex::Regex;
    use serde_json::json;
    use std::collections::{BTreeMap, HashMap};

    let mut kv: HashMap<&str, &str> = HashMap::with_capacity(entries.len());
    for (k, v) in entries {
        kv.insert(k.as_str(), v.as_str());
    }

    let rx_weng = Regex::new(r"^Item_(Weapon_[A-Za-z0-9_]+)_Name$").unwrap();
    let rx_wid4 = Regex::new(r"^Weapon_[ABS]_(\d{4})$").unwrap();
    let rx_av = Regex::new(r"^(Avatar_(?:Male|Female)_Size\d+_[A-Za-z0-9]+)_(?:En_)?FullName$").unwrap();
    let rx_cs = Regex::new(r"^CS\d").unwrap();

    let mut wengines: BTreeMap<String, serde_json::Value> = BTreeMap::new();
    let mut avatars: BTreeMap<String, String> = BTreeMap::new();
    let mut cs_count = 0usize;

    for (&k, &v) in &kv {
        if k.starts_with("CS_") || k.starts_with("Cutscene") || rx_cs.is_match(k) {
            cs_count += 1;
        }
        if !v.is_empty() {
            if let Some(cap) = rx_weng.captures(k) {
                let wid = &cap[1];
                let mut owner = String::new();
                if let Some(m_id) = rx_wid4.captures(wid) {
                    let aid = &m_id[1];
                    if let Some(&prof) = kv.get(format!("Profile_323{aid}_name").as_str()) {
                        if let Some(rest) = prof.strip_prefix("Agent Avatar:") {
                            owner = rest.trim().to_string();
                        }
                    }
                    if owner.is_empty() {
                        if let Some(&s) = kv.get(format!("Partner_Name_{aid}").as_str()) {
                            owner = s.trim().to_string();
                        }
                    }
                    if owner.is_empty() {
                        if let Some(&s) = kv.get(format!("Chat_PartnerName_{aid}").as_str()) {
                            owner = s.trim().to_string();
                        }
                    }
                    if owner.is_empty() {
                        if let Some(&s) = kv.get(format!("Arcade_Player_Name_10{aid}").as_str()) {
                            owner = s.trim().to_string();
                        }
                    }
                }
                wengines.insert(wid.to_string(), json!({"name": v, "owner": owner}));
            }
            if let Some(cap) = rx_av.captures(k) {
                let av = cap[1].to_string();
                if k.contains("_En_FullName") {
                    avatars.entry(av).or_insert_with(|| v.to_string());
                } else {
                    avatars.insert(av, v.to_string());
                }
            }
        }
    }

    // Preserve insertion order when emitting via `to_python_json_pretty_ascii` (serde_json::Map is BTreeMap)
    let mut doc = serde_json::Map::new();
    doc.insert("version".to_string(), json!(1));
    doc.insert("textmap_en_blk".to_string(), json!(blk_rel));
    doc.insert("total_text_entries".to_string(), json!(kv.len()));
    doc.insert("cutscene_subtitle_count".to_string(), json!(cs_count));
    doc.insert("wengines".to_string(), json!(wengines));
    doc.insert("avatars".to_string(), json!(avatars));
    serde_json::Value::Object(doc)
}

/// Export `cutscene_subtitles_en.json`, `cutscene_subtitles_en.txt`, and `dialogue_subtitles_en.json`.
pub fn export_subtitles_from_entries(
    entries: &[(String, String)],
    dest_dir: &std::path::Path,
) -> crate::Result<(usize, usize)> {
    use regex::Regex;
    use std::collections::BTreeMap;
    use std::fs;

    let mut kv: BTreeMap<&str, &str> = BTreeMap::new();
    for (k, v) in entries {
        kv.insert(k.as_str(), v.as_str());
    }
    let rx_cs = Regex::new(r"^CS\d").unwrap();
    let mut cs_groups: BTreeMap<String, BTreeMap<String, String>> = BTreeMap::new();
    let mut dialogue_lines: BTreeMap<String, String> = BTreeMap::new();
    let mut cs_total = 0usize;

    for (k, v) in kv {
        if k.starts_with("CS_") || k.starts_with("Cutscene") || rx_cs.is_match(k) {
            let mut parts = k.split('_');
            let grp_k = match (parts.next(), parts.next(), parts.next()) {
                (Some(a), Some(b), Some(c)) => format!("{a}_{b}_{c}"),
                _ => k.split('_').next().unwrap_or(k).to_string(),
            };
            cs_groups
                .entry(grp_k)
                .or_default()
                .insert(k.to_string(), v.to_string());
            cs_total += 1;
        } else if !v.is_empty()
            && (k.starts_with("Main_")
                || k.starts_with("GalGame_")
                || k.starts_with("PartnerTalk_")
                || k.starts_with("Side_")
                || k.starts_with("Companion_")
                || k.starts_with("Comic_"))
        {
            dialogue_lines.insert(k.to_string(), v.to_string());
        }
    }

    fs::create_dir_all(dest_dir)?;
    let write_atomic = |name: &str, bytes: &[u8]| -> crate::Result<()> {
        let target = dest_dir.join(name);
        let tmp = dest_dir.join(format!("{name}.tmp"));
        fs::write(&tmp, bytes)?;
        crate::atomic_replace_file(&tmp, &target)
    };

    write_atomic(
        "cutscene_subtitles_en.json",
        serde_json::to_string_pretty(&cs_groups)?.as_bytes(),
    )?;

    let mut txt_lines: Vec<String> = Vec::new();
    for (grp_k, grp) in &cs_groups {
        txt_lines.push(format!("=== {grp_k} ==="));
        for (lk, lv) in grp {
            txt_lines.push(format!("{lk}: {lv}"));
        }
        txt_lines.push(String::new());
    }
    write_atomic("cutscene_subtitles_en.txt", txt_lines.join("\n").as_bytes())?;

    write_atomic(
        "dialogue_subtitles_en.json",
        serde_json::to_string_pretty(&dialogue_lines)?.as_bytes(),
    )?;

    Ok((cs_total, dialogue_lines.len()))
}

/// Filter TextMap `(id, text)` entries matching `openzenless/indexer.py::search_textmap`.
pub fn search_textmap_entries(
    entries: &[(String, String)],
    query: &str,
    mode: &str,
    limit: usize,
) -> Vec<(String, String)> {
    let terms: Vec<String> = query
        .split_whitespace()
        .map(|t| t.trim().to_lowercase())
        .filter(|t| !t.is_empty())
        .collect();
    let m = mode.trim().to_lowercase();
    let cap = limit.max(1);
    let mut out = Vec::new();
    for (k, v) in entries {
        if m == "subtitles" {
            let ok = k.starts_with("CS_")
                || k.starts_with("Cutscene")
                || k.starts_with("Story")
                || k.starts_with("Dialogue")
                || k.starts_with("Talk")
                || k.starts_with("Chat")
                || k.starts_with("AVG")
                || k.contains("Subtitle");
            if !ok { continue; }
        } else if m == "characters" {
            let ok = k.starts_with("Avatar_")
                || k.starts_with("Agent")
                || k.starts_with("Partner_")
                || k.starts_with("Profile_")
                || k.starts_with("Arcade_Player_");
            if !ok { continue; }
        } else if m == "items" {
            let ok = k.starts_with("Item_")
                || k.starts_with("Weapon_")
                || k.starts_with("Equip_")
                || k.starts_with("Bangboo")
                || k.starts_with("DriveDisc");
            if !ok { continue; }
        }
        if !terms.is_empty() {
            let hay = format!("{k}\n{v}").to_lowercase();
            if !terms.iter().all(|t| hay.contains(t.as_str())) {
                continue;
            }
        }
        out.push((k.clone(), v.clone()));
        if out.len() >= cap {
            break;
        }
    }
    out
}

fn fmt_srt_ts(sec: usize) -> String {
    let hrs = sec / 3600;
    let rem = sec % 3600;
    let mins = rem / 60;
    let s = rem % 60;
    format!("{hrs:02}:{mins:02}:{s:02},000")
}

/// Export filtered TextMap `(id, text)` rows as `.json`, `.txt`, or `.srt`.
pub fn export_textmap_subset(
    rows: &[(String, String)],
    out_path: &std::path::Path,
    fmt: &str,
) -> crate::Result<std::path::PathBuf> {
    if let Some(parent) = out_path.parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent)?;
        }
    }
    let ext = out_path.extension().and_then(|e| e.to_str()).unwrap_or("");
    let kind = if !fmt.trim().is_empty() {
        fmt.trim().to_lowercase()
    } else if !ext.is_empty() {
        ext.to_lowercase()
    } else {
        "json".to_string()
    };
    let body = if kind == "txt" {
        if rows.is_empty() {
            String::new()
        } else {
            let mut s = rows.iter().map(|(k, v)| format!("{k}\t{v}")).collect::<Vec<_>>().join("\n");
            s.push('\n');
            s
        }
    } else if kind == "srt" {
        if rows.is_empty() {
            String::new()
        } else {
            let mut s = rows
                .iter()
                .enumerate()
                .map(|(idx, (k, v))| {
                    let t0 = fmt_srt_ts(idx * 3);
                    let t1 = fmt_srt_ts((idx + 1) * 3);
                    format!("{}\n{t0} --> {t1}\n[{k}] {v}", idx + 1)
                })
                .collect::<Vec<_>>()
                .join("\n\n");
            s.push('\n');
            s
        }
    } else {
        let mut map = serde_json::Map::new();
        for (k, v) in rows {
            map.insert(k.clone(), serde_json::Value::String(v.clone()));
        }
        serde_json::to_string_pretty(&serde_json::Value::Object(map))?
    };
    std::fs::write(out_path, body.as_bytes())?;
    Ok(out_path.to_path_buf())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn build_synthetic_textmap(pairs: &[(&str, &str)]) -> Vec<u8> {
        // Root at 0x0c -> vtable at 0x04 -> root[0]=8 -> vtable=[6, 8, 4] -> field0=4
        // vector at 0x18
        let mut buf = Vec::new();
        buf.extend_from_slice(&0x0Cu32.to_le_bytes()); // 0x00 root offset
        buf.extend_from_slice(&6u16.to_le_bytes()); // 0x04 vt_sz
        buf.extend_from_slice(&8u16.to_le_bytes()); // 0x06 tbl_sz
        buf.extend_from_slice(&4u16.to_le_bytes()); // 0x08 field0 off
        buf.extend_from_slice(&0u16.to_le_bytes()); // 0x0A pad
        buf.extend_from_slice(&8i32.to_le_bytes()); // 0x0C root -> vtable back-offset = 8
        buf.extend_from_slice(&8u32.to_le_bytes()); // 0x10 vec offset rel to 0x10 -> 0x18
        buf.extend_from_slice(&0u32.to_le_bytes()); // 0x14 pad

        // 0x18: vector length + placeholder offsets
        let vec_pos = buf.len();
        buf.extend_from_slice(&(pairs.len() as u32).to_le_bytes());
        let slots_start = buf.len();
        buf.resize(slots_start + pairs.len() * 4, 0);

        for (i, (k, v)) in pairs.iter().enumerate() {
            // Entry vtable (8 bytes: sz=8, tbl=12, fo0=4, fo1=8)
            let evt = buf.len();
            buf.extend_from_slice(&8u16.to_le_bytes());
            buf.extend_from_slice(&12u16.to_le_bytes());
            buf.extend_from_slice(&4u16.to_le_bytes());
            buf.extend_from_slice(&8u16.to_le_bytes());

            let tpos = buf.len();
            let epos = slots_start + i * 4;
            let rel_t = (tpos - epos) as u32;
            buf[epos..epos + 4].copy_from_slice(&rel_t.to_le_bytes());

            buf.extend_from_slice(&((tpos - evt) as i32).to_le_bytes()); // back-offset to evt
            let f0_pos = buf.len();
            buf.extend_from_slice(&0u32.to_le_bytes()); // string k offset
            let f1_pos = buf.len();
            buf.extend_from_slice(&0u32.to_le_bytes()); // string v offset

            let k_off = buf.len();
            buf[f0_pos..f0_pos + 4].copy_from_slice(&((k_off - f0_pos) as u32).to_le_bytes());
            buf.extend_from_slice(&(k.len() as u32).to_le_bytes());
            buf.extend_from_slice(k.as_bytes());
            buf.push(0);
            while buf.len() % 4 != 0 {
                buf.push(0);
            }

            let v_off = buf.len();
            buf[f1_pos..f1_pos + 4].copy_from_slice(&((v_off - f1_pos) as u32).to_le_bytes());
            buf.extend_from_slice(&(v.len() as u32).to_le_bytes());
            buf.extend_from_slice(v.as_bytes());
            buf.push(0);
            while buf.len() % 4 != 0 {
                buf.push(0);
            }
        }
        let _ = vec_pos;
        buf
    }

    #[test]
    fn parses_raw_and_prefixed_textmaps() {
        let fb =
            build_synthetic_textmap(&[("Avatar_Anby", "Anby Demara"), ("Stage_01", "Random Play")]);
        let parsed = parse_zzz_flatbuffer_textmap(&fb, 0);
        assert_eq!(
            parsed,
            vec![
                ("Avatar_Anby".to_string(), "Anby Demara".to_string()),
                ("Stage_01".to_string(), "Random Play".to_string()),
            ]
        );

        // Wrap with AnimeStudio Raw TextAsset header
        let mut wrapped = Vec::new();
        wrapped.extend_from_slice(&7u32.to_le_bytes());
        wrapped.extend_from_slice(b"TextMap");
        wrapped.push(0); // pad to 12
        wrapped.extend_from_slice(&(fb.len() as u32).to_le_bytes());
        wrapped.extend_from_slice(&fb);

        let limited = parse_zzz_flatbuffer_textmap(&wrapped, 1);
        assert_eq!(limited.len(), 1);
        assert_eq!(limited[0].0, "Avatar_Anby");
    }

    #[test]
    fn detects_english_builds_catalog_names_and_exports_subtitles() {
        let pairs = vec![
            ("Item_Weapon_S_1011_Name", "Demara Battery"),
            ("Partner_Name_1011", "Anby"),
            ("Avatar_Female_Size02_Anbi_FullName", "Anby Demara"),
            ("Avatar_Female_Size02_Anbi_En_FullName", "Should Not Override"),
            ("CS_01_02_001", "Action!"),
            ("Main_001", "Hello proxy"),
            ("Info_1", "Player Details"),
        ];
        let fb = build_synthetic_textmap(&pairs);
        let entries = parse_zzz_flatbuffer_textmap(&fb, 0);
        assert!(is_english_textmap_sample(&entries));
        let cat = build_textmap_catalog_names(&entries, "Blocks/Data/938593852.blk");
        assert_eq!(cat["wengines"]["Weapon_S_1011"]["name"], "Demara Battery");
        assert_eq!(cat["wengines"]["Weapon_S_1011"]["owner"], "Anby");
        assert_eq!(cat["avatars"]["Avatar_Female_Size02_Anbi"], "Anby Demara");
        assert_eq!(cat["cutscene_subtitle_count"], 1);

        let dir = std::env::temp_dir().join("og_tm_sub_test");
        let _ = std::fs::remove_dir_all(&dir);
        let (cs_n, dlg_n) = export_subtitles_from_entries(&entries, &dir).unwrap();
        assert_eq!(cs_n, 1);
        assert_eq!(dlg_n, 1);
        assert!(dir.join("cutscene_subtitles_en.json").is_file());
        assert!(dir.join("cutscene_subtitles_en.txt").is_file());
        assert!(dir.join("dialogue_subtitles_en.json").is_file());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
