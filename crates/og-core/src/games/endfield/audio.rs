//! Pure-Rust Arknights: Endfield `:)xD` encrypted AKPK audio package parser and WEM/WAV extractor.

use std::collections::HashMap;
use std::fs;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};

use rayon::prelude::*;
use serde::Serialize;

use crate::audio_decode::decode_wem_to_wav;
use crate::games::endfield::crypto::{decrypt_akpk_vfs, decrypt_akpk_wem};
use crate::{OgError, Result};

const ENCRYPTED_MAGIC: &[u8; 4] = b":)xD";
const AKPK_MAGIC: &[u8; 4] = b"AKPK";
const BKHD_MAGIC: &[u8; 4] = b"BKHD";
const DIDX_MAGIC: &[u8; 4] = b"DIDX";
const DATA_MAGIC: &[u8; 4] = b"DATA";
const RIFF_MAGIC: &[u8; 4] = b"RIFF";
const RIFX_MAGIC: &[u8; 4] = b"RIFX";
const PLUG_MAGIC: &[u8; 4] = b"PLUG";

#[derive(Debug, Clone, Serialize)]
pub struct WemEntry {
    pub id: u64,
    pub offset: u64,
    pub size: u64,
    pub language: Option<String>,
    pub from_bank: bool,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct AkpkExtractStats {
    pub total_entries: usize,
    pub extracted: usize,
    pub decoded_wav: usize,
    pub skipped_plugin: usize,
    pub failed: usize,
}

/// Decrypted Endfield AKPK package holding in-memory header + decrypted BNK slices.
pub struct AkpkPackage {
    data: Vec<u8>,
    pub languages: HashMap<u32, String>,
    pub entries: Vec<WemEntry>,
    pub bnk_count: usize,
    pub was_encrypted: bool,
}

#[inline]
fn read_u32_le(data: &[u8], off: usize) -> Result<u32> {
    let end = off.checked_add(4).ok_or_else(|| {
        OgError::InvalidFormat("AKPK offset overflow".into())
    })?;
    if end > data.len() {
        return Err(OgError::InvalidFormat(format!(
            "AKPK read out of bounds: offset={off}, len={}",
            data.len()
        )));
    }
    Ok(u32::from_le_bytes(data[off..end].try_into().unwrap()))
}

#[inline]
fn read_u64_le(data: &[u8], off: usize) -> Result<u64> {
    let lo = u64::from(read_u32_le(data, off)?);
    let hi = u64::from(read_u32_le(data, off + 4)?);
    Ok(lo | (hi << 32))
}

impl AkpkPackage {
    /// Parse an Endfield `.pck` archive; if magic is `:)xD`, decrypts the header in place.
    pub fn parse(mut data: Vec<u8>) -> Result<Self> {
        if data.len() < 24 {
            return Err(OgError::InvalidFormat("AKPK data too short".into()));
        }
        let was_encrypted = &data[0..4] == ENCRYPTED_MAGIC;
        if was_encrypted {
            let header_size = read_u32_le(&data, 4)? as usize;
            if header_size < 4 {
                return Err(OgError::InvalidFormat("Encrypted AKPK header_size < 4".into()));
            }
            let enc_len = header_size - 4;
            let enc_end = 12usize.checked_add(enc_len).ok_or_else(|| {
                OgError::InvalidFormat("Encrypted AKPK header overflow".into())
            })?;
            if enc_end > data.len() {
                return Err(OgError::InvalidFormat(format!(
                    "Encrypted AKPK header exceeds file size ({enc_end} > {})",
                    data.len()
                )));
            }
            decrypt_akpk_vfs(&mut data[12..enc_end], header_size as u32, 0);
            data[0..4].copy_from_slice(AKPK_MAGIC);
            data[8..12].copy_from_slice(&1u32.to_le_bytes());
        }
        if &data[0..4] != AKPK_MAGIC {
            return Err(OgError::InvalidFormat("Invalid AKPK magic".into()));
        }

        let header_size = read_u32_le(&data, 4)?;
        let _flag = read_u32_le(&data, 8)?;
        let lang_sz = read_u32_le(&data, 12)?;
        let banks_sz = read_u32_le(&data, 16)?;
        let sounds_sz = read_u32_le(&data, 20)?;
        let mut pos = 24usize;
        let externals_sz = if lang_sz
            .saturating_add(banks_sz)
            .saturating_add(sounds_sz)
            .saturating_add(0x10)
            < header_size
            && pos + 4 <= data.len()
        {
            let v = read_u32_le(&data, pos)?;
            pos += 4;
            v
        } else {
            0
        };

        let mut pkg = Self {
            data,
            languages: HashMap::new(),
            entries: Vec::new(),
            bnk_count: 0,
            was_encrypted,
        };

        pkg.parse_languages(pos, lang_sz as usize)?;
        pos = pos.saturating_add(lang_sz as usize);
        pkg.parse_sector(pos, banks_sz as usize, false, false)?;
        pos = pos.saturating_add(banks_sz as usize);
        pkg.parse_sector(pos, sounds_sz as usize, true, false)?;
        pos = pos.saturating_add(sounds_sz as usize);
        pkg.parse_sector(pos, externals_sz as usize, true, true)?;
        Ok(pkg)
    }

    fn parse_languages(&mut self, start: usize, size: usize) -> Result<()> {
        if size < 4 || start.saturating_add(size) > self.data.len() {
            return Ok(());
        }
        let count = read_u32_le(&self.data, start)? as usize;
        let mut pos = start + 4;
        for _ in 0..count {
            if pos + 8 > start + size {
                break;
            }
            let rel_off = read_u32_le(&self.data, pos)? as usize;
            let lang_id = read_u32_le(&self.data, pos + 4)?;
            pos += 8;
            let sp = start.saturating_add(rel_off);
            if sp >= self.data.len() {
                continue;
            }
            let name = if sp + 2 <= self.data.len() && (self.data[sp] == 0 || self.data[sp + 1] == 0)
            {
                let mut units = Vec::new();
                let mut p = sp;
                while p + 1 < self.data.len() && units.len() < 32 {
                    let u = u16::from_le_bytes([self.data[p], self.data[p + 1]]);
                    if u == 0 {
                        break;
                    }
                    units.push(u);
                    p += 2;
                }
                String::from_utf16_lossy(&units)
            } else {
                let end = (sp + 16).min(self.data.len());
                let mut p = sp;
                while p < end && self.data[p] != 0 {
                    p += 1;
                }
                String::from_utf8_lossy(&self.data[sp..p]).into_owned()
            };
            self.languages.insert(lang_id, name);
        }
        Ok(())
    }

    fn parse_sector(
        &mut self,
        start: usize,
        size: usize,
        is_sounds: bool,
        is_externals: bool,
    ) -> Result<()> {
        if size < 4 || start.saturating_add(size) > self.data.len() {
            return Ok(());
        }
        let file_count = read_u32_le(&self.data, start)? as usize;
        if file_count == 0 {
            return Ok(());
        }
        let entry_size = (size - 4) / file_count;
        if entry_size < 20 {
            return Err(OgError::InvalidFormat(format!(
                "AKPK sector entry_size too small: {entry_size}"
            )));
        }
        let alt_mode = entry_size == 0x18;
        let mut pos = start + 4;

        for _ in 0..file_count {
            let file_id_low = u64::from(read_u32_le(&self.data, pos)?);
            let mut p = pos + 4;
            let file_id_high = if alt_mode && is_externals {
                let h = u64::from(read_u32_le(&self.data, p)?);
                p += 4;
                Some(h)
            } else {
                None
            };
            let block_size = u64::from(read_u32_le(&self.data, p)?);
            p += 4;
            let entry_len = if alt_mode && is_externals {
                let l = u64::from(read_u32_le(&self.data, p)?);
                p += 4;
                l
            } else if alt_mode {
                let l = read_u64_le(&self.data, p)?;
                p += 8;
                l
            } else {
                let l = u64::from(read_u32_le(&self.data, p)?);
                p += 4;
                l
            };
            let mut offset = u64::from(read_u32_le(&self.data, p)?);
            p += 4;
            let lang_id = read_u32_le(&self.data, p)?;
            if block_size != 0 {
                offset = offset.saturating_mul(block_size);
            }
            let language = self.languages.get(&lang_id).cloned();
            let final_id = match file_id_high {
                Some(hi) => (hi << 32) | file_id_low,
                None => file_id_low,
            };

            if !is_sounds {
                let bnk_start = offset as usize;
                let bnk_end = bnk_start.saturating_add(entry_len as usize);
                if bnk_end <= self.data.len() && bnk_end > bnk_start {
                    decrypt_akpk_vfs(&mut self.data[bnk_start..bnk_end], file_id_low as u32, 0);
                    self.bnk_count += 1;
                    for (wem_id, wem_off, wem_sz) in parse_bnk_didx(&self.data, bnk_start, bnk_end) {
                        self.entries.push(WemEntry {
                            id: u64::from(wem_id),
                            offset: u64::from(wem_off),
                            size: u64::from(wem_sz),
                            language: language.clone(),
                            from_bank: true,
                        });
                    }
                }
            } else {
                self.entries.push(WemEntry {
                    id: final_id,
                    offset,
                    size: entry_len,
                    language,
                    from_bank: false,
                });
            }

            pos += entry_size;
        }
        Ok(())
    }

    /// Extract raw WEM bytes for `entry`, decrypting with `entry.id` when not already RIFF/RIFX/PLUG.
    pub fn extract_wem(&self, entry: &WemEntry) -> Result<Vec<u8>> {
        let start = usize::try_from(entry.offset)
            .map_err(|_| OgError::InvalidFormat("WEM offset overflows usize".into()))?;
        let size = usize::try_from(entry.size)
            .map_err(|_| OgError::InvalidFormat("WEM size overflows usize".into()))?;
        let end = start
            .checked_add(size)
            .ok_or_else(|| OgError::InvalidFormat("WEM range overflow".into()))?;
        if end > self.data.len() {
            return Err(OgError::InvalidFormat(format!(
                "WEM out of bounds: offset={start}, size={size}, data_len={}",
                self.data.len()
            )));
        }
        let mut buf = self.data[start..end].to_vec();
        if buf.len() >= 4
            && &buf[0..4] != RIFF_MAGIC
            && &buf[0..4] != RIFX_MAGIC
            && &buf[0..4] != PLUG_MAGIC
        {
            decrypt_akpk_wem(&mut buf, entry.id as u32);
        }
        Ok(buf)
    }

    /// Wwise plugin media uses a length-prefixed `PLUG` container rather than a RIFF WEM.
    pub fn is_plugin_data(data: &[u8]) -> bool {
        data.len() >= 8
            && &data[0..4] == PLUG_MAGIC
            && u32::from_le_bytes(data[4..8].try_into().unwrap()) as usize == data.len() - 8
    }
}

/// Walk chunks inside a decrypted BNK (`BKHD` -> optional chunks -> `DIDX` + `DATA`).
fn parse_bnk_didx(data: &[u8], start: usize, end: usize) -> Vec<(u32, u32, u32)> {
    let mut out = Vec::new();
    if end.saturating_sub(start) < 8 || &data[start..start + 4] != BKHD_MAGIC {
        return out;
    }
    let mut pos = start;
    let mut didx_entries: Option<(usize, usize)> = None;
    let mut data_payload: Option<usize> = None;
    while pos + 8 <= end {
        let tag = &data[pos..pos + 4];
        let csz = u32::from_le_bytes(data[pos + 4..pos + 8].try_into().unwrap()) as usize;
        let payload = pos + 8;
        let next = payload.saturating_add(csz);
        if next > end {
            break;
        }
        if tag == DIDX_MAGIC {
            didx_entries = Some((payload, csz));
        } else if tag == DATA_MAGIC {
            data_payload = Some(payload);
            break;
        }
        pos = next;
    }
    let (Some((d_start, d_sz)), Some(data_off)) = (didx_entries, data_payload) else {
        return out;
    };
    let n_wems = d_sz / 12;
    out.reserve(n_wems);
    for i in 0..n_wems {
        let p = d_start + i * 12;
        let wem_id = u32::from_le_bytes(data[p..p + 4].try_into().unwrap());
        let wem_rel = u32::from_le_bytes(data[p + 4..p + 8].try_into().unwrap());
        let wem_sz = u32::from_le_bytes(data[p + 8..p + 12].try_into().unwrap());
        out.push((wem_id, (data_off as u32).wrapping_add(wem_rel), wem_sz));
    }
    out
}

/// Extract (and optionally decode to PCM16 `.wav`) entries from an Endfield `.pck` in parallel.
pub fn extract_akpk_to_dir(
    pck_bytes: Vec<u8>,
    out_dir: &Path,
    decode_wav: bool,
    limit: Option<usize>,
) -> Result<AkpkExtractStats> {
    let pkg = AkpkPackage::parse(pck_bytes)?;
    fs::create_dir_all(out_dir)?;
    let slice = match limit {
        Some(n) => &pkg.entries[..pkg.entries.len().min(n)],
        None => &pkg.entries,
    };
    let extracted = AtomicUsize::new(0);
    let decoded_wav = AtomicUsize::new(0);
    let skipped_plugin = AtomicUsize::new(0);
    let failed = AtomicUsize::new(0);

    slice.par_iter().for_each(|entry| {
        let wem = match pkg.extract_wem(entry) {
            Ok(b) => b,
            Err(_) => {
                failed.fetch_add(1, Ordering::Relaxed);
                return;
            }
        };
        if AkpkPackage::is_plugin_data(&wem) {
            skipped_plugin.fetch_add(1, Ordering::Relaxed);
            return;
        }
        let stem = match &entry.language {
            Some(lang) if !lang.is_empty() && !lang.eq_ignore_ascii_case("sfx") => {
                format!("{lang}_{}", entry.id)
            }
            _ => format!("{}", entry.id),
        };
        if decode_wav {
            match decode_wem_to_wav(&wem) {
                Ok(wav) => {
                    let path = out_dir.join(format!("{stem}.wav"));
                    if fs::write(path, wav).is_ok() {
                        extracted.fetch_add(1, Ordering::Relaxed);
                        decoded_wav.fetch_add(1, Ordering::Relaxed);
                    } else {
                        failed.fetch_add(1, Ordering::Relaxed);
                    }
                }
                Err(_) => {
                    let path = out_dir.join(format!("{stem}.wem"));
                    let _ = fs::write(path, wem);
                    failed.fetch_add(1, Ordering::Relaxed);
                }
            }
        } else {
            let path = out_dir.join(format!("{stem}.wem"));
            if fs::write(path, wem).is_ok() {
                extracted.fetch_add(1, Ordering::Relaxed);
            } else {
                failed.fetch_add(1, Ordering::Relaxed);
            }
        }
    });

    Ok(AkpkExtractStats {
        total_entries: pkg.entries.len(),
        extracted: extracted.load(Ordering::Relaxed),
        decoded_wav: decoded_wav.load(Ordering::Relaxed),
        skipped_plugin: skipped_plugin.load(Ordering::Relaxed),
        failed: failed.load(Ordering::Relaxed),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decrypts_header_and_extracts_wem_from_encrypted_akpk() {
        let lang_sec = 0u32.to_le_bytes(); // 0 languages
        let bank_sec = 0u32.to_le_bytes(); // 0 banks
        // 1 sound entry (entry_size=20): id=77, block=1, size=12, off=56, lang=0
        let mut sound_sec = Vec::new();
        sound_sec.extend_from_slice(&1u32.to_le_bytes());
        sound_sec.extend_from_slice(&77u32.to_le_bytes());
        sound_sec.extend_from_slice(&1u32.to_le_bytes());
        sound_sec.extend_from_slice(&12u32.to_le_bytes());
        sound_sec.extend_from_slice(&56u32.to_le_bytes());
        sound_sec.extend_from_slice(&0u32.to_le_bytes());

        let header_size = 4 + 4 + 4 + 4 + lang_sec.len() + bank_sec.len() + sound_sec.len();
        let mut pck = Vec::new();
        pck.extend_from_slice(ENCRYPTED_MAGIC);
        pck.extend_from_slice(&(header_size as u32).to_le_bytes());
        pck.extend_from_slice(&0u32.to_le_bytes()); // scrambled flag
        let mut inner = Vec::new();
        inner.extend_from_slice(&(lang_sec.len() as u32).to_le_bytes());
        inner.extend_from_slice(&(bank_sec.len() as u32).to_le_bytes());
        inner.extend_from_slice(&(sound_sec.len() as u32).to_le_bytes());
        inner.extend_from_slice(&lang_sec);
        inner.extend_from_slice(&bank_sec);
        inner.extend_from_slice(&sound_sec);
        decrypt_akpk_vfs(&mut inner, header_size as u32, 0);
        pck.extend_from_slice(&inner);
        assert_eq!(pck.len(), 56);

        let mut wem = b"RIFF\x04\x00\x00\x00WAVE".to_vec();
        decrypt_akpk_wem(&mut wem, 77);
        pck.extend_from_slice(&wem);

        let pkg = AkpkPackage::parse(pck).unwrap();
        assert!(pkg.was_encrypted);
        assert_eq!(pkg.entries.len(), 1);
        let out = pkg.extract_wem(&pkg.entries[0]).unwrap();
        assert_eq!(&out, b"RIFF\x04\x00\x00\x00WAVE");
    }
}
