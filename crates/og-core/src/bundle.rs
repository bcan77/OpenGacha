//! Unified multi-game asset bundle container layer (`mhy0` / `mhy1` + standard `UnityFS`).

use rayon::prelude::*;

use crate::game::GameProfile;
use crate::mhy::{lz4_decompress, parse_blk_bundles, MhyBundle};
use crate::{OgError, Result};

/// Underlying container format for an unpacked bundle archive.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BundleFormat {
    Mhy0,
    Mhy1,
    UnityFs,
    EndfieldVfs,
}

/// Single embedded file entry (`CAB-*`, `.resS`, `.resource`) inside a bundle container.
#[derive(Debug, Clone)]
pub struct BundleEntry {
    pub path: String,
    pub flags: u32,
    pub data: Vec<u8>,
}

/// Unified decoded bundle returned by `parse_any_bundle`.
#[derive(Debug, Clone)]
pub struct BundleContainer {
    pub offset: usize,
    pub signature: String,
    pub format: BundleFormat,
    pub is_oodle: bool,
    pub files: Vec<BundleEntry>,
}

impl From<MhyBundle> for BundleContainer {
    fn from(b: MhyBundle) -> Self {
        let format = if b.signature == "mhy0" {
            BundleFormat::Mhy0
        } else {
            BundleFormat::Mhy1
        };
        Self {
            offset: b.offset,
            signature: b.signature,
            format,
            is_oodle: b.is_oodle,
            files: b
                .files
                .into_iter()
                .map(|f| BundleEntry {
                    path: f.path,
                    flags: f.flags,
                    data: f.data,
                })
                .collect(),
        }
    }
}

fn read_cstr(raw: &[u8], pos: &mut usize) -> Result<String> {
    let start = *pos;
    let rel_end = raw[start..]
        .iter()
        .position(|&b| b == 0)
        .ok_or_else(|| OgError::InvalidFormat("Unterminated C string in UnityFS header".into()))?;
    *pos = start + rel_end + 1;
    Ok(String::from_utf8_lossy(&raw[start..start + rel_end]).into_owned())
}

#[inline]
fn read_be_u16(raw: &[u8], pos: &mut usize) -> Result<u16> {
    if *pos + 2 > raw.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF reading UnityFS u16".into()));
    }
    let v = u16::from_be_bytes(raw[*pos..*pos + 2].try_into().unwrap());
    *pos += 2;
    Ok(v)
}

#[inline]
fn read_be_u32(raw: &[u8], pos: &mut usize) -> Result<u32> {
    if *pos + 4 > raw.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF reading UnityFS u32".into()));
    }
    let v = u32::from_be_bytes(raw[*pos..*pos + 4].try_into().unwrap());
    *pos += 4;
    Ok(v)
}

#[inline]
fn read_be_u64(raw: &[u8], pos: &mut usize) -> Result<u64> {
    if *pos + 8 > raw.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF reading UnityFS u64".into()));
    }
    let v = u64::from_be_bytes(raw[*pos..*pos + 8].try_into().unwrap());
    *pos += 8;
    Ok(v)
}

fn align16(pos: usize) -> usize {
    (pos + 15) & !15
}

fn decompress_unityfs_chunk(cmp: &[u8], uncomp_size: usize, flags: u32) -> Result<Vec<u8>> {
    match flags & 0x3F {
        0 => {
            if cmp.len() != uncomp_size {
                return Err(OgError::InvalidFormat(format!(
                    "UnityFS uncompressed block length mismatch: got {}, expected {uncomp_size}",
                    cmp.len()
                )));
            }
            Ok(cmp.to_vec())
        }
        2 | 3 => {
            let mut out = vec![0u8; uncomp_size];
            let written = lz4_decompress(cmp, &mut out)?;
            if written != uncomp_size {
                return Err(OgError::InvalidFormat(format!(
                    "UnityFS LZ4 size mismatch: got {written}, expected {uncomp_size}"
                )));
            }
            Ok(out)
        }
        1 => Err(OgError::InvalidFormat(
            "UnityFS LZMA compression (type 1) is not yet supported in og-core".into(),
        )),
        other => Err(OgError::InvalidFormat(format!(
            "Unsupported UnityFS compression type: {other}"
        ))),
    }
}

/// Parse a standard Unity `UnityFS` bundle (format versions 6/7/8+, None & LZ4/LZ4HC blocks).
pub fn parse_unityfs_bundle(raw: &[u8]) -> Result<BundleContainer> {
    let mut pos = 0usize;
    let sig = read_cstr(raw, &mut pos)?;
    if sig != "UnityFS" {
        return Err(OgError::InvalidFormat(format!(
            "Expected UnityFS signature, got '{sig}'"
        )));
    }

    let format_version = read_be_u32(raw, &mut pos)?;
    let _player_version = read_cstr(raw, &mut pos)?;
    let _engine_version = read_cstr(raw, &mut pos)?;
    let _total_size = read_be_u64(raw, &mut pos)?;
    let c_binfo_sz = read_be_u32(raw, &mut pos)? as usize;
    let u_binfo_sz = read_be_u32(raw, &mut pos)? as usize;
    let archive_flags = read_be_u32(raw, &mut pos)?;

    if format_version >= 7 {
        pos = align16(pos);
    }

    let (binfo_slice, blocks_start) = if (archive_flags & 0x80) != 0 {
        if c_binfo_sz > raw.len() {
            return Err(OgError::InvalidFormat(
                "UnityFS blocksInfo-at-end exceeds file size".into(),
            ));
        }
        (&raw[raw.len() - c_binfo_sz..], pos)
    } else {
        if pos + c_binfo_sz > raw.len() {
            return Err(OgError::InvalidFormat(
                "UnityFS blocksInfo exceeds file size".into(),
            ));
        }
        let s = &raw[pos..pos + c_binfo_sz];
        pos += c_binfo_sz;
        let bstart = if (archive_flags & 0x200) != 0 {
            align16(pos)
        } else {
            pos
        };
        (s, bstart)
    };

    let binfo = decompress_unityfs_chunk(binfo_slice, u_binfo_sz, archive_flags)?;
    let mut bcur = 16usize; // Skip 16-byte uncompressedDataHash
    if bcur > binfo.len() {
        return Err(OgError::InvalidFormat(
            "Truncated UnityFS blocksInfo header".into(),
        ));
    }

    let block_count = read_be_u32(&binfo, &mut bcur)? as usize;
    let mut block_specs = Vec::with_capacity(block_count);
    let mut total_uncomp = 0usize;
    let mut data_cursor = blocks_start;
    for _ in 0..block_count {
        let usz = read_be_u32(&binfo, &mut bcur)? as usize;
        let csz = read_be_u32(&binfo, &mut bcur)? as usize;
        let bflags = u32::from(read_be_u16(&binfo, &mut bcur)?);
        if data_cursor + csz > raw.len() {
            return Err(OgError::InvalidFormat(
                "UnityFS storage block extends beyond file boundary".into(),
            ));
        }
        block_specs.push((&raw[data_cursor..data_cursor + csz], usz, bflags));
        data_cursor += csz;
        total_uncomp = total_uncomp.saturating_add(usz);
    }

    let decoded_blocks: Vec<Result<Vec<u8>>> = block_specs
        .par_iter()
        .map(|&(slice, usz, bflags)| decompress_unityfs_chunk(slice, usz, bflags))
        .collect();

    let mut data_buf = Vec::with_capacity(total_uncomp);
    for chunk in decoded_blocks {
        data_buf.extend_from_slice(&chunk?);
    }

    let node_count = read_be_u32(&binfo, &mut bcur)? as usize;
    let mut files = Vec::with_capacity(node_count);
    for _ in 0..node_count {
        let off = read_be_u64(&binfo, &mut bcur)? as usize;
        let sz = read_be_u64(&binfo, &mut bcur)? as usize;
        let nflags = read_be_u32(&binfo, &mut bcur)?;
        let path = read_cstr(&binfo, &mut bcur)?;
        let end = off
            .checked_add(sz)
            .ok_or_else(|| OgError::InvalidFormat("UnityFS directory node overflow".into()))?;
        if end > data_buf.len() {
            return Err(OgError::InvalidFormat(format!(
                "UnityFS node '{path}' exceeds decoded buffer ({end} > {})",
                data_buf.len()
            )));
        }
        files.push(BundleEntry {
            path,
            flags: nflags,
            data: data_buf[off..end].to_vec(),
        });
    }

    Ok(BundleContainer {
        offset: 0,
        signature: "UnityFS".to_string(),
        format: BundleFormat::UnityFs,
        is_oodle: false,
        files,
    })
}

/// Decode either a standard `UnityFS` bundle, HoYoverse `ENCR` `.block`, or `mhy0`/`mhy1` `.blk` container.
pub fn parse_any_bundle(raw: &[u8], profile: GameProfile) -> Result<Vec<BundleContainer>> {
    if raw.starts_with(b"ENCR\0") {
        return crate::encr::parse_encr_bundles(raw);
    }
    if raw.starts_with(b"UnityFS\0") {
        return Ok(vec![parse_unityfs_bundle(raw)?]);
    }
    if matches!(profile, GameProfile::ArknightsEndfield | GameProfile::Auto)
        && crate::games::endfield::bundle::is_endfield_vfs_bundle(raw)
    {
        return Ok(vec![crate::games::endfield::bundle::parse_endfield_bundle(
            raw,
        )?]);
    }
    let mhy_bundles = parse_blk_bundles(raw)?;
    Ok(mhy_bundles.into_iter().map(BundleContainer::from).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn build_synthetic_unityfs(entries: &[(&str, &[u8])], info_at_end: bool) -> Vec<u8> {
        let mut data_buf = Vec::new();
        let mut nodes_meta = Vec::new();
        for &(name, payload) in entries {
            let off = data_buf.len() as u64;
            data_buf.extend_from_slice(payload);
            nodes_meta.push((off, payload.len() as u64, 4u32, name));
        }

        let mut binfo = Vec::new();
        binfo.extend_from_slice(&[0u8; 16]); // hash
        binfo.extend_from_slice(&1u32.to_be_bytes()); // 1 uncompressed block
        binfo.extend_from_slice(&(data_buf.len() as u32).to_be_bytes());
        binfo.extend_from_slice(&(data_buf.len() as u32).to_be_bytes());
        binfo.extend_from_slice(&0u16.to_be_bytes()); // compression = none
        binfo.extend_from_slice(&(nodes_meta.len() as u32).to_be_bytes());
        for (off, sz, flags, name) in nodes_meta {
            binfo.extend_from_slice(&off.to_be_bytes());
            binfo.extend_from_slice(&sz.to_be_bytes());
            binfo.extend_from_slice(&flags.to_be_bytes());
            binfo.extend_from_slice(name.as_bytes());
            binfo.push(0);
        }

        let flags: u32 = if info_at_end { 0x80 } else { 0 };
        let mut out = Vec::new();
        out.extend_from_slice(b"UnityFS\0");
        out.extend_from_slice(&7u32.to_be_bytes());
        out.extend_from_slice(b"5.x.x\0");
        out.extend_from_slice(b"2021.3.20f1\0");
        let size_pos = out.len();
        out.extend_from_slice(&0u64.to_be_bytes()); // patched below
        out.extend_from_slice(&(binfo.len() as u32).to_be_bytes());
        out.extend_from_slice(&(binfo.len() as u32).to_be_bytes());
        out.extend_from_slice(&flags.to_be_bytes());
        while out.len() % 16 != 0 {
            out.push(0);
        }
        if info_at_end {
            out.extend_from_slice(&data_buf);
            out.extend_from_slice(&binfo);
        } else {
            out.extend_from_slice(&binfo);
            out.extend_from_slice(&data_buf);
        }
        let total = out.len() as u64;
        out[size_pos..size_pos + 8].copy_from_slice(&total.to_be_bytes());
        out
    }

    #[test]
    fn unityfs_roundtrip_head_and_tail_blocks_info() {
        let items: &[(&str, &[u8])] = &[
            ("CAB-abc123", b"hello serialized unity"),
            ("CAB-abc123.resS", b"\x01\x02\x03\x04\x05"),
        ];
        for at_end in [false, true] {
            let raw = build_synthetic_unityfs(items, at_end);
            let parsed = parse_any_bundle(&raw, GameProfile::UnityGeneric).unwrap();
            assert_eq!(parsed.len(), 1);
            assert_eq!(parsed[0].format, BundleFormat::UnityFs);
            assert_eq!(parsed[0].files.len(), 2);
            assert_eq!(parsed[0].files[0].path, "CAB-abc123");
            assert_eq!(parsed[0].files[0].data, items[0].1);
            assert_eq!(parsed[0].files[1].path, "CAB-abc123.resS");
            assert_eq!(parsed[0].files[1].data, items[1].1);
        }
    }
}
