//! Pure-Rust ZIP/ZIP64 reader & DEFLATE writer using only existing `flate2` (zero new crates, Phase 17).

use std::fs::{self, File};
use std::io::{BufWriter, Read, Seek, SeekFrom, Write};
use std::path::{Component, Path, PathBuf};

use flate2::read::DeflateDecoder;
use flate2::write::DeflateEncoder;
use flate2::{Compression, Crc};
use rayon::prelude::*;
use serde::{Deserialize, Serialize};

use crate::{atomic_replace_file, OgError, Result};

const SIG_EOCD: u32 = 0x0605_4b50;
const SIG_ZIP64_LOCATOR: u32 = 0x0706_4b50;
const SIG_ZIP64_EOCD: u32 = 0x0606_4b50;
const SIG_CD_HEADER: u32 = 0x0201_4b50;
const SIG_LOCAL_HEADER: u32 = 0x0403_4b50;

#[inline]
fn r_u16(b: &[u8], o: usize) -> u16 {
    u16::from_le_bytes(b[o..o + 2].try_into().unwrap())
}

#[inline]
fn r_u32(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes(b[o..o + 4].try_into().unwrap())
}

#[inline]
fn r_u64(b: &[u8], o: usize) -> u64 {
    u64::from_le_bytes(b[o..o + 8].try_into().unwrap())
}

#[derive(Debug, Clone)]
pub struct ZipEntryMeta {
    pub name: String,
    pub method: u16,
    pub comp_size: u64,
    pub uncomp_size: u64,
    pub local_header_offset: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ApkExtractStats {
    pub extracted_files: usize,
    pub blk_count: usize,
    pub total_bytes: u64,
}

/// Parse ZIP32 or ZIP64 Central Directory entries from `zip_path`.
pub fn list_zip_entries(zip_path: &Path) -> Result<Vec<ZipEntryMeta>> {
    let mut fh = File::open(zip_path)?;
    let file_len = fh.metadata()?.len();
    if file_len < 22 {
        return Err(OgError::InvalidFormat("ZIP file too small".into()));
    }
    let tail_len = file_len.min(65_557) as usize;
    let tail_start = file_len - tail_len as u64;
    fh.seek(SeekFrom::Start(tail_start))?;
    let mut tail = vec![0u8; tail_len];
    fh.read_exact(&mut tail)?;

    let mut eocd_rel: Option<usize> = None;
    for i in (0..=tail_len.saturating_sub(22)).rev() {
        if r_u32(&tail, i) == SIG_EOCD {
            let comment_len = r_u16(&tail, i + 20) as usize;
            if i + 22 + comment_len == tail_len {
                eocd_rel = Some(i);
                break;
            }
        }
    }
    let eocd_rel = eocd_rel.ok_or_else(|| OgError::InvalidFormat("ZIP EOCD not found".into()))?;
    let eocd_abs = tail_start + eocd_rel as u64;
    let mut cd_entries = r_u16(&tail, eocd_rel + 10) as u64;
    let mut cd_size = r_u32(&tail, eocd_rel + 12) as u64;
    let mut cd_offset = r_u32(&tail, eocd_rel + 16) as u64;

    if (cd_entries == 0xFFFF || cd_size == 0xFFFF_FFFF || cd_offset == 0xFFFF_FFFF) && eocd_abs >= 20 {
        fh.seek(SeekFrom::Start(eocd_abs - 20))?;
        let mut loc = [0u8; 20];
        fh.read_exact(&mut loc)?;
        if r_u32(&loc, 0) == SIG_ZIP64_LOCATOR {
            let z64_off = r_u64(&loc, 8);
            fh.seek(SeekFrom::Start(z64_off))?;
            let mut z64 = [0u8; 56];
            fh.read_exact(&mut z64)?;
            if r_u32(&z64, 0) == SIG_ZIP64_EOCD {
                cd_entries = r_u64(&z64, 32);
                cd_size = r_u64(&z64, 40);
                cd_offset = r_u64(&z64, 48);
            }
        }
    }

    fh.seek(SeekFrom::Start(cd_offset))?;
    let mut cd = vec![0u8; cd_size as usize];
    fh.read_exact(&mut cd)?;

    let mut out = Vec::with_capacity(cd_entries.min(1_000_000) as usize);
    let mut pos = 0usize;
    while pos + 46 <= cd.len() && (out.len() as u64) < cd_entries {
        if r_u32(&cd, pos) != SIG_CD_HEADER {
            break;
        }
        let method = r_u16(&cd, pos + 10);
        let mut comp_size = r_u32(&cd, pos + 20) as u64;
        let mut uncomp_size = r_u32(&cd, pos + 24) as u64;
        let fname_len = r_u16(&cd, pos + 28) as usize;
        let extra_len = r_u16(&cd, pos + 30) as usize;
        let comment_len = r_u16(&cd, pos + 32) as usize;
        let mut local_off = r_u32(&cd, pos + 42) as u64;
        let name_start = pos + 46;
        let extra_start = name_start + fname_len;
        let next_pos = extra_start + extra_len + comment_len;
        if next_pos > cd.len() {
            break;
        }
        let name = String::from_utf8_lossy(&cd[name_start..extra_start]).to_string();
        let extra = &cd[extra_start..extra_start + extra_len];
        if uncomp_size == 0xFFFF_FFFF || comp_size == 0xFFFF_FFFF || local_off == 0xFFFF_FFFF {
            let mut ep = 0usize;
            while ep + 4 <= extra.len() {
                let tag = r_u16(extra, ep);
                let sz = r_u16(extra, ep + 2) as usize;
                let data_end = ep + 4 + sz;
                if data_end > extra.len() {
                    break;
                }
                if tag == 0x0001 {
                    let mut zp = ep + 4;
                    if uncomp_size == 0xFFFF_FFFF && zp + 8 <= data_end {
                        uncomp_size = r_u64(extra, zp);
                        zp += 8;
                    }
                    if comp_size == 0xFFFF_FFFF && zp + 8 <= data_end {
                        comp_size = r_u64(extra, zp);
                        zp += 8;
                    }
                    if local_off == 0xFFFF_FFFF && zp + 8 <= data_end {
                        local_off = r_u64(extra, zp);
                    }
                }
                ep = data_end;
            }
        }
        out.push(ZipEntryMeta {
            name,
            method,
            comp_size,
            uncomp_size,
            local_header_offset: local_off,
        });
        pos = next_pos;
    }
    Ok(out)
}

fn is_safe_apk_block_path(name: &str) -> Option<String> {
    if name.ends_with('/') {
        return None;
    }
    let p = Path::new(name);
    for comp in p.components() {
        if matches!(comp, Component::ParentDir | Component::RootDir | Component::Prefix(_)) {
            return None;
        }
    }
    let norm = name.trim_start_matches('/');
    if !norm.starts_with("assets/Blocks/") {
        return None;
    }
    Some(norm.to_string())
}

fn extract_one_entry(zip_path: &Path, entry: &ZipEntryMeta, dest: &Path) -> Result<u64> {
    let mut fh = File::open(zip_path)?;
    fh.seek(SeekFrom::Start(entry.local_header_offset))?;
    let mut lh = [0u8; 30];
    fh.read_exact(&mut lh)?;
    if r_u32(&lh, 0) != SIG_LOCAL_HEADER {
        return Err(OgError::InvalidFormat(format!(
            "Invalid local header for {}",
            entry.name
        )));
    }
    let fn_len = r_u16(&lh, 26) as u64;
    let ex_len = r_u16(&lh, 28) as u64;
    fh.seek(SeekFrom::Start(entry.local_header_offset + 30 + fn_len + ex_len))?;

    let mut out = BufWriter::with_capacity(256 * 1024, File::create(dest)?);
    let limited = fh.take(entry.comp_size);
    let written = match entry.method {
        0 => {
            let mut rdr = limited;
            std::io::copy(&mut rdr, &mut out)?
        }
        8 => {
            let mut dec = DeflateDecoder::new(limited);
            std::io::copy(&mut dec, &mut out)?
        }
        other => {
            return Err(OgError::InvalidFormat(format!(
                "Unsupported ZIP method {other} for {}",
                entry.name
            )));
        }
    };
    out.flush()?;
    Ok(written)
}

/// Extract `assets/Blocks/**` safely in parallel from an Android APK / asset-pack ZIP.
pub fn extract_apk_asset_blocks(apk_path: &Path, extract_root: &Path) -> Result<ApkExtractStats> {
    fs::create_dir_all(extract_root)?;
    let root_canon = fs::canonicalize(extract_root)?;
    let entries = list_zip_entries(apk_path)?;
    let mut jobs: Vec<(ZipEntryMeta, PathBuf, bool)> = Vec::new();
    for e in entries {
        let Some(norm) = is_safe_apk_block_path(&e.name) else {
            continue;
        };
        let dest = root_canon.join(&norm);
        if !dest.starts_with(&root_canon) {
            continue;
        }
        let is_blk = norm.to_lowercase().ends_with(".blk");
        if let Some(parent) = dest.parent() {
            fs::create_dir_all(parent)?;
        }
        jobs.push((e, dest, is_blk));
    }

    let results: Result<Vec<(bool, u64)>> = jobs
        .par_iter()
        .map(|(entry, dest, is_blk)| {
            let bytes = extract_one_entry(apk_path, entry, dest)?;
            Ok((*is_blk, bytes))
        })
        .collect();
    let stats_vec = results?;
    let mut blk_count = 0usize;
    let mut total_bytes = 0u64;
    for (is_blk, bytes) in &stats_vec {
        if *is_blk {
            blk_count += 1;
        }
        total_bytes += *bytes;
    }
    Ok(ApkExtractStats {
        extracted_files: stats_vec.len(),
        blk_count,
        total_bytes,
    })
}

/// Write a standard Python-compatible DEFLATE ZIP archive atomically (temp + replace).
pub fn write_zip_deflate(files: &[(String, PathBuf)], out_zip: &Path, level: u32) -> Result<usize> {
    if let Some(parent) = out_zip.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp_name = format!(
        ".{}.{}.tmp",
        out_zip.file_name().and_then(|s| s.to_str()).unwrap_or("out.zip"),
        std::process::id()
    );
    let tmp_path = out_zip.with_file_name(tmp_name);
    let mut out = BufWriter::with_capacity(512 * 1024, File::create(&tmp_path)?);

    struct CdRecord {
        name: Vec<u8>,
        crc: u32,
        comp_size: u32,
        uncomp_size: u32,
        local_off: u32,
    }

    let mut cd_records = Vec::with_capacity(files.len());
    let mut offset: u64 = 0;
    let comp_level = Compression::new(level.min(9));

    for (arcname, path) in files {
        let data = fs::read(path)?;
        let mut crc_h = Crc::new();
        crc_h.update(&data);
        let crc = crc_h.sum();

        let mut enc = DeflateEncoder::new(Vec::new(), comp_level);
        enc.write_all(&data)?;
        let comp = enc.finish()?;

        let name_bytes = arcname.replace('\\', "/").into_bytes();
        let uncomp_u32 = data.len() as u32;
        let comp_u32 = comp.len() as u32;
        let local_off = offset as u32;

        // Local file header (30 bytes + name)
        out.write_all(&SIG_LOCAL_HEADER.to_le_bytes())?;
        out.write_all(&20u16.to_le_bytes())?; // version needed
        out.write_all(&0u16.to_le_bytes())?;  // flags
        out.write_all(&8u16.to_le_bytes())?;  // method = deflate
        out.write_all(&0u16.to_le_bytes())?;  // mod time
        out.write_all(&0u16.to_le_bytes())?;  // mod date
        out.write_all(&crc.to_le_bytes())?;
        out.write_all(&comp_u32.to_le_bytes())?;
        out.write_all(&uncomp_u32.to_le_bytes())?;
        out.write_all(&(name_bytes.len() as u16).to_le_bytes())?;
        out.write_all(&0u16.to_le_bytes())?;  // extra len
        out.write_all(&name_bytes)?;
        out.write_all(&comp)?;
        offset += 30 + name_bytes.len() as u64 + comp.len() as u64;

        cd_records.push(CdRecord {
            name: name_bytes,
            crc,
            comp_size: comp_u32,
            uncomp_size: uncomp_u32,
            local_off,
        });
    }

    let cd_start = offset;
    for rec in &cd_records {
        out.write_all(&SIG_CD_HEADER.to_le_bytes())?;
        out.write_all(&20u16.to_le_bytes())?; // version made by
        out.write_all(&20u16.to_le_bytes())?; // version needed
        out.write_all(&0u16.to_le_bytes())?;  // flags
        out.write_all(&8u16.to_le_bytes())?;  // method = deflate
        out.write_all(&0u16.to_le_bytes())?;  // mod time
        out.write_all(&0u16.to_le_bytes())?;  // mod date
        out.write_all(&rec.crc.to_le_bytes())?;
        out.write_all(&rec.comp_size.to_le_bytes())?;
        out.write_all(&rec.uncomp_size.to_le_bytes())?;
        out.write_all(&(rec.name.len() as u16).to_le_bytes())?;
        out.write_all(&0u16.to_le_bytes())?;  // extra len
        out.write_all(&0u16.to_le_bytes())?;  // comment len
        out.write_all(&0u16.to_le_bytes())?;  // disk start
        out.write_all(&0u16.to_le_bytes())?;  // internal attrs
        out.write_all(&0u32.to_le_bytes())?;  // external attrs
        out.write_all(&rec.local_off.to_le_bytes())?;
        out.write_all(&rec.name)?;
        offset += 46 + rec.name.len() as u64;
    }

    let cd_size = (offset - cd_start) as u32;
    let cd_count = cd_records.len() as u16;
    out.write_all(&SIG_EOCD.to_le_bytes())?;
    out.write_all(&0u16.to_le_bytes())?;
    out.write_all(&0u16.to_le_bytes())?;
    out.write_all(&cd_count.to_le_bytes())?;
    out.write_all(&cd_count.to_le_bytes())?;
    out.write_all(&cd_size.to_le_bytes())?;
    out.write_all(&(cd_start as u32).to_le_bytes())?;
    out.write_all(&0u16.to_le_bytes())?;
    out.flush()?;
    drop(out);

    atomic_replace_file(&tmp_path, out_zip)?;
    Ok(cd_records.len())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn zip_roundtrip_and_traversal_rejection() {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_zip_test_{nanos}"));
        fs::create_dir_all(&tmp).unwrap();
        let good = tmp.join("good.blk");
        let evil = tmp.join("evil.blk");
        fs::write(&good, b"BLOCKDATA_1234567890_BLOCKDATA").unwrap();
        fs::write(&evil, b"NOPE").unwrap();
        let zpath = tmp.join("test.apk");
        let n = write_zip_deflate(
            &[
                ("assets/Blocks/100.blk".to_string(), good),
                ("assets/Blocks/../evil.blk".to_string(), evil.clone()),
                ("/assets/Blocks/abs.blk".to_string(), evil),
            ],
            &zpath,
            6,
        )
        .unwrap();
        assert_eq!(n, 3);
        let out_dir = tmp.join("out");
        let st = extract_apk_asset_blocks(&zpath, &out_dir).unwrap();
        assert_eq!(st.extracted_files, 1);
        assert_eq!(st.blk_count, 1);
        assert_eq!(
            fs::read(out_dir.join("assets/Blocks/100.blk")).unwrap(),
            b"BLOCKDATA_1234567890_BLOCKDATA"
        );
        assert!(!tmp.join("evil.blk").is_dir());
        let _ = fs::remove_dir_all(&tmp);
    }
}
