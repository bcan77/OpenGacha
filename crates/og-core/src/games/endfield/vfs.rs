//! Pure-Rust Arknights: Endfield outer VFS (`.blc` manifest + `.chk` chunk) loader.

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use rayon::prelude::*;
use serde::Serialize;

use crate::game::{resolve_files_root_for, GameProfile};
use crate::games::endfield::crypto::{
    crc32_ieee, ChaCha20, VFS_BLOCK_HEAD_LEN, VFS_CHACHA20_KEY, VFS_PROTO_VERSION,
};
use crate::{OgError, Result};

/// Human-readable label for an Endfield VFS `BlockType` byte.
/// Unknown newer types (e.g. v1.7.2 types `22`, `23`, `105`–`108`) are preserved as `"Unknown"`.
pub fn block_type_name(code: u8) -> &'static str {
    match code {
        0 => "None",
        1 => "InitAudio",
        2 => "InitBundle",
        3 => "InitialExtendData",
        4 => "BundleManifest",
        5 => "IFixPatchOut",
        6 => "AuditStreaming",
        7 => "AuditDynamicStreaming",
        8 => "AuditIV",
        9 => "AuditAudio",
        10 => "AuditVideo",
        11 => "Bundle",
        12 => "Audio",
        13 => "Video",
        14 => "IV",
        15 => "Streaming",
        16 => "DynamicStreaming",
        17 => "Lua",
        18 => "Table",
        19 => "JsonData",
        20 => "ExtendData",
        21 => "HotfixAudio",
        101 => "AudioChinese",
        102 => "AudioEnglish",
        103 => "AudioJapanese",
        104 => "AudioKorean",
        255 => "Raw",
        _ => "Unknown",
    }
}

/// Known directory hash name for standard Endfield VFS block types.
pub fn known_block_dir(code: u8) -> Option<&'static str> {
    match code {
        1 => Some("07A1BB91"),
        2 => Some("0CE8FA57"),
        3 => Some("3C9D9D2D"),
        4 => Some("1CDDBF1F"),
        5 => Some("DAFE52C9"),
        6 => Some("6432320A"),
        7 => Some("B9358E30"),
        8 => Some("06223FE2"),
        9 => Some("1EBAF5C6"),
        10 => Some("2E6CE44D"),
        11 => Some("7064D8E2"),
        12 => Some("24ED34CF"),
        13 => Some("55FC21C6"),
        14 => Some("A63D7E6A"),
        15 => Some("C3442D43"),
        16 => Some("23D53F5D"),
        17 => Some("19E3AE45"),
        18 => Some("42A8FCA6"),
        19 => Some("775A31D1"),
        20 => Some("D6E622F7"),
        21 => Some("F151B649"),
        101 => Some("E1E7D7CE"),
        102 => Some("A31457D0"),
        103 => Some("F668D4EE"),
        104 => Some("E9D31017"),
        _ => None,
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct VfsFileInfo {
    pub file_name: String,
    pub file_name_hash: i64,
    pub file_chunk_md5: String,
    pub file_data_md5: String,
    pub offset: u64,
    pub length: u64,
    pub block_type: u8,
    pub use_encrypt: bool,
    pub iv_seed: i64,
    pub file_tag: u8,
}

#[derive(Debug, Clone, Serialize)]
pub struct VfsChunkInfo {
    pub md5_name: String,
    pub content_md5: String,
    pub chunk_file_name: String,
    pub length: u64,
    pub block_type: u8,
    pub main_tag: u8,
    pub files: Vec<VfsFileInfo>,
}

#[derive(Debug, Clone, Serialize)]
pub struct VfsBlockMainInfo {
    pub dir_name: String,
    pub version: i32,
    pub code_version: i32,
    pub group_cfg_name: String,
    pub group_cfg_hash_name: i64,
    pub group_file_info_num: i32,
    pub group_chunks_length: u64,
    pub block_type: u8,
    pub chunks: Vec<VfsChunkInfo>,
}

#[derive(Debug, Clone)]
pub struct VfsArchive {
    pub vfs_root: PathBuf,
    pub blocks: Vec<VfsBlockMainInfo>,
}

#[inline]
fn bytes_to_upper_hex(b: &[u8]) -> String {
    let mut s = String::with_capacity(b.len() * 2);
    for &x in b {
        use std::fmt::Write;
        let _ = write!(s, "{x:02X}");
    }
    s
}

#[inline]
fn read_u8(data: &[u8], cur: &mut usize) -> Result<u8> {
    if *cur + 1 > data.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in .blc manifest (u8)".into()));
    }
    let v = data[*cur];
    *cur += 1;
    Ok(v)
}

#[inline]
fn read_u16_le(data: &[u8], cur: &mut usize) -> Result<u16> {
    if *cur + 2 > data.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in .blc manifest (u16)".into()));
    }
    let v = u16::from_le_bytes(data[*cur..*cur + 2].try_into().unwrap());
    *cur += 2;
    Ok(v)
}

#[inline]
fn read_i32_le(data: &[u8], cur: &mut usize) -> Result<i32> {
    if *cur + 4 > data.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in .blc manifest (i32)".into()));
    }
    let v = i32::from_le_bytes(data[*cur..*cur + 4].try_into().unwrap());
    *cur += 4;
    Ok(v)
}

#[inline]
fn read_i64_le(data: &[u8], cur: &mut usize) -> Result<i64> {
    if *cur + 8 > data.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in .blc manifest (i64)".into()));
    }
    let v = i64::from_le_bytes(data[*cur..*cur + 8].try_into().unwrap());
    *cur += 8;
    Ok(v)
}

#[inline]
fn read_16(data: &[u8], cur: &mut usize) -> Result<[u8; 16]> {
    if *cur + 16 > data.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in .blc manifest (16B)".into()));
    }
    let v: [u8; 16] = data[*cur..*cur + 16].try_into().unwrap();
    *cur += 16;
    Ok(v)
}

fn read_str(data: &[u8], cur: &mut usize, len: usize) -> Result<String> {
    if *cur + len > data.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in .blc manifest (str)".into()));
    }
    let s = String::from_utf8_lossy(&data[*cur..*cur + len]).into_owned();
    *cur += len;
    Ok(s)
}

fn read_file_tag(data: &[u8], cur: &mut usize, code_version: i32) -> Result<u8> {
    if code_version <= 3 {
        return Ok(0);
    }
    if code_version >= 5 {
        let raw = read_i64_le(data, cur)?;
        return Ok(if raw == 1 { 1 } else { 0 });
    }
    let raw = read_i32_le(data, cur)?;
    Ok(if (raw as u8) == 1 { 1 } else { 0 })
}

/// Decrypt and parse an Endfield `.blc` block manifest (`codeVersion` 3, 4, or 5).
pub fn parse_blc(dir_name: &str, raw: &[u8], verify_crc: bool) -> Result<VfsBlockMainInfo> {
    if raw.len() < VFS_BLOCK_HEAD_LEN + 4 {
        return Err(OgError::InvalidFormat(format!(
            "Endfield .blc '{dir_name}' too short ({} bytes)",
            raw.len()
        )));
    }
    let nonce: [u8; 12] = raw[..VFS_BLOCK_HEAD_LEN].try_into().unwrap();
    let mut dec = raw[VFS_BLOCK_HEAD_LEN..].to_vec();
    let mut cipher = ChaCha20::new(&VFS_CHACHA20_KEY, &nonce, 1);
    cipher.apply_keystream(&mut dec);

    if verify_crc {
        let body_len = dec.len() - 4;
        let expected = u32::from_le_bytes(dec[body_len..].try_into().unwrap());
        let actual = crc32_ieee(&dec[..body_len]);
        if expected != actual {
            return Err(OgError::InvalidFormat(format!(
                "CRC32 mismatch in .blc '{dir_name}': expected 0x{expected:08X}, got 0x{actual:08X}"
            )));
        }
    }

    let body = &dec[..dec.len() - 4];
    let mut cur = 0usize;
    let raw_ver = read_i32_le(body, &mut cur)?;
    let (code_version, version) = if raw_ver < 11 {
        (raw_ver, read_i32_le(body, &mut cur)?)
    } else {
        (3, raw_ver)
    };
    let group_name_len = read_u16_le(body, &mut cur)? as usize;
    let group_cfg_name = read_str(body, &mut cur, group_name_len)?;
    let group_cfg_hash_name = read_i64_le(body, &mut cur)?;
    let group_file_info_num = read_i32_le(body, &mut cur)?;
    let group_chunks_length = read_i64_le(body, &mut cur)?.max(0) as u64;
    let block_type = read_u8(body, &mut cur)?;
    let chunk_count = read_i32_le(body, &mut cur)?;
    if chunk_count < 0 || chunk_count > 1_000_000 {
        return Err(OgError::InvalidFormat(format!(
            "Invalid chunk count {chunk_count} in .blc '{dir_name}'"
        )));
    }

    let mut chunks = Vec::with_capacity(chunk_count as usize);
    for _ in 0..chunk_count {
        let md5_name_bytes = read_16(body, &mut cur)?;
        let content_md5_bytes = read_16(body, &mut cur)?;
        let md5_name = bytes_to_upper_hex(&md5_name_bytes);
        let content_md5 = bytes_to_upper_hex(&content_md5_bytes);
        let chunk_file_name = format!("{md5_name}.chk");
        let length = read_i64_le(body, &mut cur)?.max(0) as u64;
        let chunk_block_type = read_u8(body, &mut cur)?;
        let main_tag = read_file_tag(body, &mut cur, code_version)?;
        let file_count = read_i32_le(body, &mut cur)?;
        if file_count < 0 || file_count > 5_000_000 {
            return Err(OgError::InvalidFormat(format!(
                "Invalid file count {file_count} in .blc '{dir_name}'"
            )));
        }
        let mut files = Vec::with_capacity(file_count as usize);
        for _ in 0..file_count {
            let fn_len = read_u16_le(body, &mut cur)? as usize;
            let file_name = read_str(body, &mut cur, fn_len)?;
            let file_name_hash = read_i64_le(body, &mut cur)?;
            let file_chunk_md5 = bytes_to_upper_hex(&read_16(body, &mut cur)?);
            let file_data_md5 = bytes_to_upper_hex(&read_16(body, &mut cur)?);
            let offset = read_i64_le(body, &mut cur)?.max(0) as u64;
            let length = read_i64_le(body, &mut cur)?.max(0) as u64;
            let file_block_type = read_u8(body, &mut cur)?;
            let use_encrypt = read_u8(body, &mut cur)? != 0;
            let iv_seed = if use_encrypt {
                read_i64_le(body, &mut cur)?
            } else {
                0
            };
            let file_tag = read_file_tag(body, &mut cur, code_version)?;
            files.push(VfsFileInfo {
                file_name,
                file_name_hash,
                file_chunk_md5,
                file_data_md5,
                offset,
                length,
                block_type: file_block_type,
                use_encrypt,
                iv_seed,
                file_tag,
            });
        }
        chunks.push(VfsChunkInfo {
            md5_name,
            content_md5,
            chunk_file_name,
            length,
            block_type: chunk_block_type,
            main_tag,
            files,
        });
    }

    Ok(VfsBlockMainInfo {
        dir_name: dir_name.to_string(),
        version,
        code_version,
        group_cfg_name,
        group_cfg_hash_name,
        group_file_info_num,
        group_chunks_length,
        block_type,
        chunks,
    })
}

/// Resolve the `VFS/` folder under a game install root, StreamingAssets folder, or direct `VFS/` folder.
pub fn resolve_vfs_root(game_root: &Path) -> PathBuf {
    let fr = resolve_files_root_for(GameProfile::ArknightsEndfield, game_root);
    let cand = fr.join("VFS");
    if cand.is_dir() {
        return cand;
    }
    let direct = game_root.join("VFS");
    if direct.is_dir() {
        return direct;
    }
    game_root.to_path_buf()
}

impl VfsArchive {
    /// Dynamically discover and parse every `<DIR>/<DIR>.blc` manifest in parallel.
    pub fn open(game_root: &Path) -> Result<Self> {
        let vfs_root = resolve_vfs_root(game_root);
        if !vfs_root.is_dir() {
            return Err(OgError::InvalidFormat(format!(
                "Endfield VFS directory not found under {}",
                game_root.display()
            )));
        }
        let mut blc_targets: Vec<(String, PathBuf)> = Vec::new();
        for entry in std::fs::read_dir(&vfs_root)? {
            let entry = entry?;
            let path = entry.path();
            if !path.is_dir() {
                continue;
            }
            let Some(dir_name) = path.file_name().and_then(|s| s.to_str()) else {
                continue;
            };
            let blc_path = path.join(format!("{dir_name}.blc"));
            if blc_path.is_file() {
                blc_targets.push((dir_name.to_string(), blc_path));
            }
        }
        blc_targets.sort_by(|a, b| a.0.cmp(&b.0));

        let mut blocks: Vec<VfsBlockMainInfo> = blc_targets
            .into_par_iter()
            .map(|(dir_name, blc_path)| {
                let raw = std::fs::read(&blc_path)?;
                parse_blc(&dir_name, &raw, true)
            })
            .collect::<Result<Vec<_>>>()?;
        blocks.sort_by(|a, b| a.block_type.cmp(&b.block_type).then(a.dir_name.cmp(&b.dir_name)));
        Ok(Self { vfs_root, blocks })
    }

    pub fn chunk_path(&self, block_dir: &str, chunk_file: &str) -> PathBuf {
        self.vfs_root.join(block_dir).join(chunk_file)
    }

    /// Extract and (if flagged) ChaCha20-decrypt a single VFS file entry from its `.chk` chunk.
    pub fn extract_file_bytes(
        &self,
        block_dir: &str,
        chunk_file: &str,
        entry: &VfsFileInfo,
    ) -> Result<Vec<u8>> {
        let path = self.chunk_path(block_dir, chunk_file);
        let mut f = File::open(&path)?;
        f.seek(SeekFrom::Start(entry.offset))?;
        let mut buf = vec![0u8; entry.length as usize];
        f.read_exact(&mut buf)?;
        if entry.use_encrypt {
            let mut nonce = [0u8; 12];
            nonce[..4].copy_from_slice(&VFS_PROTO_VERSION.to_le_bytes());
            nonce[4..12].copy_from_slice(&entry.iv_seed.to_le_bytes());
            let mut cipher = ChaCha20::new(&VFS_CHACHA20_KEY, &nonce, 1);
            cipher.apply_keystream(&mut buf);
        }
        Ok(buf)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blc_v5_encrypt_parse_roundtrip() {
        let mut body = Vec::new();
        body.extend_from_slice(&5i32.to_le_bytes()); // code_version = 5
        body.extend_from_slice(&42i32.to_le_bytes()); // version = 42
        let gname = b"Bundle";
        body.extend_from_slice(&(gname.len() as u16).to_le_bytes());
        body.extend_from_slice(gname);
        body.extend_from_slice(&12345i64.to_le_bytes()); // hash name
        body.extend_from_slice(&1i32.to_le_bytes()); // file info num
        body.extend_from_slice(&16i64.to_le_bytes()); // chunks len
        body.push(11); // BlockType::Bundle
        body.extend_from_slice(&1i32.to_le_bytes()); // chunk count = 1

        let md5: [u8; 16] = [0xAA; 16];
        body.extend_from_slice(&md5); // md5_name
        body.extend_from_slice(&[0xBB; 16]); // content_md5
        body.extend_from_slice(&16i64.to_le_bytes()); // chunk len
        body.push(11); // chunk block type
        body.extend_from_slice(&0i64.to_le_bytes()); // main_tag (v5 = i64)
        body.extend_from_slice(&1i32.to_le_bytes()); // file count = 1

        let fname = b"test/sample.ab";
        body.extend_from_slice(&(fname.len() as u16).to_le_bytes());
        body.extend_from_slice(fname);
        body.extend_from_slice(&999i64.to_le_bytes()); // file_name_hash
        body.extend_from_slice(&[0x11; 16]); // file_chunk_md5
        body.extend_from_slice(&[0x22; 16]); // file_data_md5
        body.extend_from_slice(&0i64.to_le_bytes()); // offset
        body.extend_from_slice(&16i64.to_le_bytes()); // len
        body.push(11); // file_block_type
        body.push(1); // use_encrypt = true
        body.extend_from_slice(&0x0102_0304_0506_0708i64.to_le_bytes()); // iv_seed
        body.extend_from_slice(&1i64.to_le_bytes()); // file_tag = Audit

        let crc = crc32_ieee(&body);
        body.extend_from_slice(&crc.to_le_bytes());

        let nonce: [u8; 12] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
        let mut enc = body;
        let mut cipher = ChaCha20::new(&VFS_CHACHA20_KEY, &nonce, 1);
        cipher.apply_keystream(&mut enc);

        let mut raw = Vec::with_capacity(12 + enc.len());
        raw.extend_from_slice(&nonce);
        raw.extend_from_slice(&enc);

        let parsed = parse_blc("7064D8E2", &raw, true).unwrap();
        assert_eq!(parsed.code_version, 5);
        assert_eq!(parsed.version, 42);
        assert_eq!(parsed.block_type, 11);
        assert_eq!(parsed.chunks.len(), 1);
        assert_eq!(parsed.chunks[0].chunk_file_name, format!("{}.chk", "AA".repeat(16)));
        assert_eq!(parsed.chunks[0].files[0].file_name, "test/sample.ab");
        assert!(parsed.chunks[0].files[0].use_encrypt);
        assert_eq!(parsed.chunks[0].files[0].iv_seed, 0x0102_0304_0506_0708);
        assert_eq!(parsed.chunks[0].files[0].file_tag, 1);
    }
}
