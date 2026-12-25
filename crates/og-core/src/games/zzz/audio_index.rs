//! Native parallel Wwise audio indexer & group scanner (Phase 13A).
//!
//! Mirrors `openzenless/audio_map.py` (`normalize_voice_lang`, `index_local_voice_lines`,
//! `_scan_bnk_didx_stream`, `index_local_audio_tracks`) and `openzenless/exporters.py`
//! (`_infer_audio_lang_hint`, `scan_audio_groups`).

use std::collections::{BTreeMap, BTreeSet};
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use rayon::prelude::*;
use serde::Serialize;

use crate::audio_map::AudioMap;
use crate::containers::{parse_akpk, AkpkArchive, AkpkEntryKind};
use crate::Result;

/// Normalize Wwise language labels (e.g. `English(EN)`) to short codes (`EN`/`JP`/`CN`/`KR`).
pub fn normalize_voice_lang(lang: &str) -> String {
    let trimmed = lang.trim();
    let low = trimmed.to_lowercase();
    if low.contains("english") || low.contains("(en)") || low == "en" {
        return "EN".to_string();
    }
    if low.contains("japanese") || low.contains("(jp)") || matches!(low.as_str(), "jp" | "ja") {
        return "JP".to_string();
    }
    if low.contains("chinese") || low.contains("(prc)") || low.contains("(cn)") || matches!(low.as_str(), "cn" | "zh") {
        return "CN".to_string();
    }
    if low.contains("korean") || low.contains("(kr)") || matches!(low.as_str(), "kr" | "ko") {
        return "KR".to_string();
    }
    if trimmed.is_empty() { "Other".to_string() } else { trimmed.to_string() }
}

/// Infer default audio language bucket from a `.pck` or `.bnk` path.
pub fn infer_audio_lang_hint(pck: &Path) -> String {
    let norm = pck.to_string_lossy().replace('\\', "/");
    if norm.contains("/En/") {
        return "English".to_string();
    }
    if let Some(parent_name) = pck.parent().and_then(|p| p.file_name()).and_then(|s| s.to_str()) {
        if matches!(parent_name, "En" | "Jp" | "Cn" | "Kr") {
            return parent_name.to_string();
        }
    }
    "SFX".to_string()
}

/// Seek-read BKHD + DIDX chunks from a `.bnk` inside an open `.pck` stream without reading DATA.
pub fn scan_bnk_didx_stream(fh: &mut File, bnk_off: u64, bnk_size: u64) -> (u32, Vec<u32>) {
    if bnk_size < 16 {
        return (0, Vec::new());
    }
    let end = bnk_off.saturating_add(bnk_size);
    let mut pos = bnk_off;
    let mut bank_id = 0u32;
    let mut wem_ids = Vec::new();
    let mut hdr = [0u8; 8];
    while pos.saturating_add(8) <= end {
        if fh.seek(SeekFrom::Start(pos)).is_err() || fh.read_exact(&mut hdr).is_err() {
            break;
        }
        let tag = &hdr[0..4];
        let chunk_sz = u64::from(u32::from_le_bytes(hdr[4..8].try_into().unwrap()));
        let pl_start = pos + 8;
        let pl_end = end.min(pl_start.saturating_add(chunk_sz));
        if tag == b"BKHD" && pl_end.saturating_sub(pl_start) >= 8 {
            let mut bk = [0u8; 8];
            if fh.read_exact(&mut bk).is_ok() {
                bank_id = u32::from_le_bytes(bk[4..8].try_into().unwrap());
            }
        } else if tag == b"DIDX" {
            let to_read = (pl_end.saturating_sub(pl_start)).min(2 * 1024 * 1024) as usize;
            let mut didx = vec![0u8; to_read];
            let got = fh.read(&mut didx).unwrap_or(0);
            let n = got / 12;
            wem_ids.reserve(n);
            for i in 0..n {
                let wid = u32::from_le_bytes(didx[i * 12..i * 12 + 4].try_into().unwrap());
                wem_ids.push(wid);
            }
        } else if tag == b"DATA" {
            break;
        }
        pos = pl_start.saturating_add(chunk_sz);
    }
    (bank_id, wem_ids)
}

fn collect_pcks(root: &Path) -> Vec<PathBuf> {
    if root.is_file() {
        return vec![root.to_path_buf()];
    }
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(rd) = std::fs::read_dir(&dir) else { continue };
        for ent in rd.flatten() {
            let p = ent.path();
            if p.is_dir() {
                stack.push(p);
            } else if p.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("pck")) {
                out.push(p);
            }
        }
    }
    out.sort();
    out
}

#[inline]
fn split_rel_dir_name(rel_path: &str, fallback_stem: &str) -> (String, String) {
    let rel_unix = rel_path.replace('\\', "/");
    let trimmed = rel_unix.trim_start_matches('/');
    let (folder, stem) = match trimmed.rsplit_once('/') {
        Some((dir, file)) => (dir.to_string(), if file.is_empty() { fallback_stem.to_string() } else { file.to_string() }),
        None => (String::new(), if trimmed.is_empty() { fallback_stem.to_string() } else { trimmed.to_string() }),
    };
    (folder, stem)
}

#[inline]
fn entry_stem_lower(name: &str) -> String {
    Path::new(name)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(name)
        .to_lowercase()
}

#[derive(Debug, Clone, Serialize)]
pub struct VoiceLineGroup {
    pub rel_path: String,
    pub stem: String,
    pub folder: String,
    pub langs: BTreeMap<String, (String, u64, u32, String)>,
}

#[derive(Debug, Clone, Serialize)]
pub struct MusicSfxTrack {
    pub id: String,
    pub name: String,
    pub rel_path: String,
    pub folder: String,
    pub lang: String,
    pub pck_path: String,
    pub offset: u64,
    pub size: u32,
    pub stem: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct SoundBankTrack {
    pub id: String,
    pub name: String,
    pub bank_id: String,
    pub pck_path: String,
    pub offset: u64,
    pub size: u32,
    pub wem_ids: Vec<u32>,
    pub wem_count: usize,
    pub event_names: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct LocalAudioTracksIndex {
    pub voices: Vec<VoiceLineGroup>,
    pub music_sfx: Vec<MusicSfxTrack>,
    pub soundbanks: Vec<SoundBankTrack>,
}

#[derive(Debug, Clone, Serialize)]
pub struct AudioGroupInfo {
    pub group_key: String,
    pub label: String,
    pub pck_paths: Vec<String>,
    pub entries: Vec<(String, u64, u32, String, bool)>,
    pub count: usize,
    pub bnk_count: usize,
    pub total_size: u64,
}

/// Index all local `.pck` `Wwise EXT` voice clips grouped by canonical path across EN/JP/CN/KR.
pub fn index_local_voice_lines(files_root: &Path, amap: Option<&AudioMap>) -> Result<Vec<VoiceLineGroup>> {
    let Some(map) = amap else { return Ok(Vec::new()) };
    let audio_dir = files_root.join("Audio");
    if !audio_dir.is_dir() {
        return Ok(Vec::new());
    }
    let pcks = collect_pcks(&audio_dir);
    let parsed: Vec<(PathBuf, Option<AkpkArchive>)> = pcks
        .into_par_iter()
        .map(|p| {
            let ak = parse_akpk(&p).ok();
            (p, ak)
        })
        .collect();

    let mut grouped: BTreeMap<String, VoiceLineGroup> = BTreeMap::new();
    for (pck, ak_opt) in parsed {
        let Some(ak) = ak_opt else { continue };
        let pck_str = pck.to_string_lossy().into_owned();
        for e in &ak.entries {
            if e.kind != AkpkEntryKind::Ext {
                continue;
            }
            let stem = entry_stem_lower(&e.name);
            let Some((rel_path, lang)) = map.get_key(&stem) else { continue };
            if rel_path.is_empty() {
                continue;
            }
            let key = rel_path.to_lowercase();
            let grp = grouped.entry(key).or_insert_with(|| {
                let (folder, nm) = split_rel_dir_name(rel_path, &stem);
                VoiceLineGroup {
                    rel_path: rel_path.to_string(),
                    stem: nm,
                    folder,
                    langs: BTreeMap::new(),
                }
            });
            grp.langs.insert(normalize_voice_lang(lang), (pck_str.clone(), e.offset, e.size, stem));
        }
    }
    Ok(grouped.into_values().collect())
}

/// Single-pass parallel index of Voices (`Wwise EXT`), Music/SFX (`Wwise WEM`), and SoundBanks (`Wwise BNK`).
pub fn index_local_audio_tracks(files_root: &Path, amap: Option<&AudioMap>) -> Result<LocalAudioTracksIndex> {
    let audio_dir = files_root.join("Audio");
    if !audio_dir.is_dir() {
        return Ok(LocalAudioTracksIndex {
            voices: Vec::new(),
            music_sfx: Vec::new(),
            soundbanks: Vec::new(),
        });
    }
    let pcks = collect_pcks(&audio_dir);
    let parsed: Vec<(PathBuf, Option<(AkpkArchive, Vec<(usize, u32, Vec<u32>)>)>)> = pcks
        .into_par_iter()
        .map(|p| {
            let Ok(ak) = parse_akpk(&p) else { return (p, None) };
            let mut bnk_meta = Vec::new();
            let has_bnk = ak.entries.iter().any(|e| e.kind == AkpkEntryKind::Bnk);
            if has_bnk {
                if let Ok(mut fh) = File::open(&p) {
                    for (idx, e) in ak.entries.iter().enumerate() {
                        if e.kind == AkpkEntryKind::Bnk {
                            let (bank_id, wem_ids) = scan_bnk_didx_stream(&mut fh, e.offset, u64::from(e.size));
                            bnk_meta.push((idx, bank_id, wem_ids));
                        }
                    }
                }
            }
            (p, Some((ak, bnk_meta)))
        })
        .collect();

    let mut voices_grouped: BTreeMap<String, VoiceLineGroup> = BTreeMap::new();
    let mut music_sfx: Vec<MusicSfxTrack> = Vec::new();
    let mut soundbanks: Vec<SoundBankTrack> = Vec::new();

    for (pck, opt) in parsed {
        let Some((ak, bnk_meta)) = opt else { continue };
        let pck_str = pck.to_string_lossy().into_owned();
        let pck_stem = pck.file_stem().and_then(|s| s.to_str()).unwrap_or("");
        for e in &ak.entries {
            let stem = entry_stem_lower(&e.name);
            match e.kind {
                AkpkEntryKind::Ext => {
                    let Some(map) = amap else { continue };
                    let Some((rel_path, lang)) = map.get_key(&stem) else { continue };
                    if rel_path.is_empty() {
                        continue;
                    }
                    let key = rel_path.to_lowercase();
                    let grp = voices_grouped.entry(key).or_insert_with(|| {
                        let (folder, nm) = split_rel_dir_name(rel_path, &stem);
                        VoiceLineGroup {
                            rel_path: rel_path.to_string(),
                            stem: nm,
                            folder,
                            langs: BTreeMap::new(),
                        }
                    });
                    grp.langs.insert(normalize_voice_lang(lang), (pck_str.clone(), e.offset, e.size, stem));
                }
                AkpkEntryKind::Wem => {
                    let (rel_path, lang) = match amap.and_then(|m| m.get_key(&stem)) {
                        Some((r, l)) => (
                            if r.is_empty() { format!("{pck_stem}/{stem}") } else { r.to_string() },
                            if l.is_empty() { "SFX".to_string() } else { l.to_string() },
                        ),
                        None => (format!("{pck_stem}/{stem}"), "SFX".to_string()),
                    };
                    let (folder, nm) = split_rel_dir_name(&rel_path, &stem);
                    music_sfx.push(MusicSfxTrack {
                        id: format!("{pck_stem}:{stem}"),
                        name: nm,
                        rel_path,
                        folder,
                        lang,
                        pck_path: pck_str.clone(),
                        offset: e.offset,
                        size: e.size,
                        stem,
                    });
                }
                AkpkEntryKind::Bnk => {}
            }
        }
        for (eidx, bank_id, wem_ids) in bnk_meta {
            let be = &ak.entries[eidx];
            let mut ev_names = Vec::new();
            if let Some(map) = amap {
                for wid in wem_ids.iter().take(40) {
                    if let Some((hit, _)) = map.get_key(&wid.to_string()) {
                        if !hit.is_empty() {
                            ev_names.push(hit.replace('\\', "/"));
                        }
                    }
                }
            }
            ev_names.truncate(12);
            let wem_count = wem_ids.len();
            let capped_wems = wem_ids.into_iter().take(200).collect();
            soundbanks.push(SoundBankTrack {
                id: format!("{pck_stem}:{}.bnk", be.id),
                name: if be.name.is_empty() { format!("{}.bnk", be.id) } else { be.name.clone() },
                bank_id: if bank_id != 0 { bank_id.to_string() } else { be.id.to_string() },
                pck_path: pck_str.clone(),
                offset: be.offset,
                size: be.size,
                wem_ids: capped_wems,
                wem_count,
                event_names: ev_names,
            });
        }
    }

    music_sfx.sort_by(|a, b| a.rel_path.to_lowercase().cmp(&b.rel_path.to_lowercase()).then_with(|| a.id.cmp(&b.id)));
    soundbanks.sort_by(|a, b| a.id.to_lowercase().cmp(&b.id.to_lowercase()));
    Ok(LocalAudioTracksIndex {
        voices: voices_grouped.into_values().collect(),
        music_sfx,
        soundbanks,
    })
}

/// Fast parallel AKPK header scan grouping mapped WEMs and SoundBanks by category/voice pack.
pub fn scan_audio_groups(audio_root: &Path, amap: Option<&AudioMap>) -> Result<Vec<AudioGroupInfo>> {
    if !audio_root.exists() {
        return Ok(Vec::new());
    }
    let pcks = collect_pcks(audio_root);
    let parsed: Vec<(PathBuf, Option<AkpkArchive>)> = pcks
        .into_par_iter()
        .map(|p| {
            let ak = parse_akpk(&p).ok();
            (p, ak)
        })
        .collect();

    struct GroupAccum {
        group_key: String,
        label: String,
        pck_paths: BTreeSet<String>,
        entries: Vec<(String, u64, u32, String, bool)>,
        count: usize,
        bnk_count: usize,
        total_size: u64,
    }

    let mut groups: BTreeMap<String, GroupAccum> = BTreeMap::new();
    for (pck, ak_opt) in parsed {
        let Some(ak) = ak_opt else { continue };
        let lang_hint = infer_audio_lang_hint(&pck);
        let pck_str = pck.to_string_lossy().into_owned();
        let pck_stem = pck.file_stem().and_then(|s| s.to_str()).unwrap_or("");
        for e in &ak.entries {
            let ename = &e.name;
            let is_bnk = e.kind == AkpkEntryKind::Bnk || ename.to_lowercase().ends_with(".bnk");
            let is_wem = ename.to_lowercase().ends_with(".wem");
            let stem = entry_stem_lower(ename);
            let mapped = if is_wem { amap.and_then(|m| m.get_key(&stem)) } else { None };
            let (gkey, label, rel_dest) = if let Some((rel_path, raw_lang)) = mapped {
                let eff_lang = if raw_lang.is_empty() { lang_hint.as_str() } else { raw_lang };
                let lang = eff_lang.split('(').next().unwrap_or(eff_lang).trim();
                let rel_unix = rel_path.replace('\\', "/");
                let rel_trim = rel_unix.trim_start_matches('/');
                let parts: Vec<&str> = rel_trim.split('/').filter(|p| !p.is_empty()).collect();
                let g_sub = if parts.len() >= 2 {
                    format!("{}/{}", parts[0], parts[1])
                } else {
                    parts.first().copied().unwrap_or("Misc").to_string()
                };
                (
                    format!("{lang}/{g_sub}"),
                    format!("{lang} \u{2014} {g_sub}"),
                    format!("{lang}/{rel_trim}.wem"),
                )
            } else if is_bnk {
                (
                    format!("_bnk/{pck_stem}"),
                    format!("SoundBanks (.bnk) \u{2014} {pck_stem}"),
                    format!("{lang_hint}/SoundBanks/{pck_stem}/{ename}"),
                )
            } else {
                (
                    format!("_unresolved/{lang_hint}/{pck_stem}"),
                    format!("Unresolved SFX \u{2014} {pck_stem} ({lang_hint})"),
                    format!("{lang_hint}/_Unresolved/{pck_stem}/{ename}"),
                )
            };
            let grp = groups.entry(gkey.clone()).or_insert_with(|| GroupAccum {
                group_key: gkey,
                label,
                pck_paths: BTreeSet::new(),
                entries: Vec::new(),
                count: 0,
                bnk_count: 0,
                total_size: 0,
            });
            grp.pck_paths.insert(pck_str.clone());
            grp.entries.push((pck_str.clone(), e.offset, e.size, rel_dest, is_bnk));
            grp.count += 1;
            if is_bnk {
                grp.bnk_count += 1;
            }
            grp.total_size += u64::from(e.size);
        }
    }

    let mut out: Vec<AudioGroupInfo> = groups
        .into_values()
        .map(|g| AudioGroupInfo {
            group_key: g.group_key,
            label: g.label,
            pck_paths: g.pck_paths.into_iter().collect(),
            entries: g.entries,
            count: g.count,
            bnk_count: g.bnk_count,
            total_size: g.total_size,
        })
        .collect();
    out.sort_by(|a, b| {
        a.group_key
            .starts_with('_')
            .cmp(&b.group_key.starts_with('_'))
            .then_with(|| a.label.to_lowercase().cmp(&b.label.to_lowercase()))
    });
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn indexes_synthetic_pck_voices_tracks_and_groups() {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let root = std::env::temp_dir().join(format!("og_aud_idx_{nanos}"));
        let pck_dir = root.join("Audio").join("En");
        std::fs::create_dir_all(&pck_dir).unwrap();

        // Build minimal BKHD + DIDX + DATA bank containing 1 WEM (id=555)
        let wem_pl = b"RIFF_DUMMY";
        let mut bnk = Vec::new();
        bnk.extend_from_slice(b"BKHD");
        bnk.extend_from_slice(&8u32.to_le_bytes());
        bnk.extend_from_slice(&140u32.to_le_bytes());
        bnk.extend_from_slice(&9999u32.to_le_bytes());
        bnk.extend_from_slice(b"DIDX");
        bnk.extend_from_slice(&12u32.to_le_bytes());
        bnk.extend_from_slice(&555u32.to_le_bytes());
        bnk.extend_from_slice(&0u32.to_le_bytes());
        bnk.extend_from_slice(&(wem_pl.len() as u32).to_le_bytes());
        bnk.extend_from_slice(b"DATA");
        bnk.extend_from_slice(&(wem_pl.len() as u32).to_le_bytes());
        bnk.extend_from_slice(wem_pl);

        let ext_id: u64 = 0x0011_2233_4455_6677;
        let hdr_sz = 28 + 24 + 24 + 28; // 104
        let bnk_off = hdr_sz as u32;
        let wem_off = bnk_off + bnk.len() as u32;
        let ext_off = wem_off + 4;
        let mut pck = Vec::new();
        pck.extend_from_slice(b"AKPK");
        pck.extend_from_slice(&28u32.to_le_bytes());
        pck.extend_from_slice(&1u32.to_le_bytes());
        pck.extend_from_slice(&0u32.to_le_bytes());
        pck.extend_from_slice(&24u32.to_le_bytes());
        pck.extend_from_slice(&24u32.to_le_bytes());
        pck.extend_from_slice(&28u32.to_le_bytes());
        pck.extend_from_slice(&1u32.to_le_bytes());
        pck.extend_from_slice(&77u32.to_le_bytes());
        pck.extend_from_slice(&1u32.to_le_bytes());
        pck.extend_from_slice(&(bnk.len() as u32).to_le_bytes());
        pck.extend_from_slice(&bnk_off.to_le_bytes());
        pck.extend_from_slice(&0u32.to_le_bytes());
        pck.extend_from_slice(&1u32.to_le_bytes());
        pck.extend_from_slice(&333u32.to_le_bytes());
        pck.extend_from_slice(&1u32.to_le_bytes());
        pck.extend_from_slice(&4u32.to_le_bytes());
        pck.extend_from_slice(&wem_off.to_le_bytes());
        pck.extend_from_slice(&0u32.to_le_bytes());
        pck.extend_from_slice(&1u32.to_le_bytes());
        pck.extend_from_slice(&ext_id.to_le_bytes());
        pck.extend_from_slice(&1u32.to_le_bytes());
        pck.extend_from_slice(&4u32.to_le_bytes());
        pck.extend_from_slice(&ext_off.to_le_bytes());
        pck.extend_from_slice(&0u32.to_le_bytes());
        pck.extend_from_slice(&bnk);
        pck.extend_from_slice(b"WEM1");
        pck.extend_from_slice(b"EXT1");
        std::fs::write(pck_dir.join("Voices.pck"), &pck).unwrap();

        let mut ext_keys = crate::hash::FastU64Map::default();
        ext_keys.insert(ext_id, (0, 0));
        let mut wem_keys = HashMap::new();
        wem_keys.insert("555".to_string(), "Play_Slash".to_string());
        let amap = AudioMap {
            paths: vec!["Voice/Anby/Line01".to_string()],
            ext_keys,
            wem_keys,
            languages: vec!["English(EN)".to_string()],
            meta: serde_json::Map::new(),
            source_format: "native_ozam".to_string(),
        };

        let voices = index_local_voice_lines(&root, Some(&amap)).unwrap();
        assert_eq!(voices.len(), 1);
        assert!(voices[0].langs.contains_key("EN"));

        let tracks = index_local_audio_tracks(&root, Some(&amap)).unwrap();
        assert_eq!(tracks.voices.len(), 1);
        assert_eq!(tracks.music_sfx.len(), 1);
        assert_eq!(tracks.soundbanks.len(), 1);
        assert_eq!(tracks.soundbanks[0].bank_id, "9999");
        assert_eq!(tracks.soundbanks[0].event_names, vec!["Play_Slash"]);

        let groups = scan_audio_groups(&root.join("Audio"), Some(&amap)).unwrap();
        assert_eq!(groups.len(), 3);
        assert_eq!(groups[0].group_key, "English/Voice/Anby");

        let _ = std::fs::remove_dir_all(&root);
    }
}
