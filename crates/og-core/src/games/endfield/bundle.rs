//! Pure-Rust parser for Arknights: Endfield scrambled inner UnityFS (`VFSFile`) bundles.

use crate::bundle::{BundleContainer, BundleEntry, BundleFormat};
use crate::game::GameProfile;
use crate::games::endfield::crypto::{
    decrypt_0x80_block, decrypt_vfs_block, is_known_0x80_seed, lz4inv_decompress,
    VFS_0X80_MAX_COMPRESSED_SIZE,
};
use crate::games::endfield::vfs::{VfsArchive, VfsFileInfo};
use crate::mhy::lz4_decompress;
use crate::unity::UnityWorkspace;
use crate::{OgError, Result};
use rayon::prelude::*;

const ARCHIVE_BLOCKS_INFO_AT_END: u32 = 0x80;
const ARCHIVE_BLOCK_INFO_PADDING: u32 = 0x200;
const MAX_BLOCKS_INFO_SIZE: usize = 64 * 1024 * 1024;
const MAX_TOTAL_UNCOMPRESSED: u64 = 2 * 1024 * 1024 * 1024;
const MAX_NODE_SIZE: u64 = 512 * 1024 * 1024;

#[inline]
fn be_u16(b: &[u8], cur: &mut usize) -> Result<u16> {
    if *cur + 2 > b.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in Endfield VFS bundle (u16)".into()));
    }
    let v = u16::from_be_bytes(b[*cur..*cur + 2].try_into().unwrap());
    *cur += 2;
    Ok(v)
}

#[inline]
fn be_u32(b: &[u8], cur: &mut usize) -> Result<u32> {
    if *cur + 4 > b.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in Endfield VFS bundle (u32)".into()));
    }
    let v = u32::from_be_bytes(b[*cur..*cur + 4].try_into().unwrap());
    *cur += 4;
    Ok(v)
}

#[inline]
fn le_u32(b: &[u8], cur: &mut usize) -> Result<u32> {
    if *cur + 4 > b.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in Endfield VFS bundle (le u32)".into()));
    }
    let v = u32::from_le_bytes(b[*cur..*cur + 4].try_into().unwrap());
    *cur += 4;
    Ok(v)
}

#[inline]
fn u8_at(b: &[u8], cur: &mut usize) -> Result<u8> {
    if *cur + 1 > b.len() {
        return Err(OgError::InvalidFormat("Unexpected EOF in Endfield VFS bundle (u8)".into()));
    }
    let v = b[*cur];
    *cur += 1;
    Ok(v)
}

#[inline]
fn concat_u16(hi: u8, lo: u8) -> u16 {
    (u16::from(hi) << 8) | u16::from(lo)
}

#[inline]
fn concat_u32(hi: u16, lo: u16) -> u32 {
    (u32::from(hi) << 16) | u32::from(lo)
}

#[inline]
fn concat_u64(hi: u32, lo: u32) -> u64 {
    (u64::from(hi) << 32) | u64::from(lo)
}

/// Detect Endfield retail scrambled UnityFS header (`VFSUtils.IsValidHeader`).
pub fn is_endfield_vfs_bundle(raw: &[u8]) -> bool {
    if raw.len() < 40 {
        return false;
    }
    let a = u32::from_be_bytes(raw[0..4].try_into().unwrap());
    let b = u32::from_be_bytes(raw[4..8].try_into().unwrap());
    let x = a ^ 0x4A92_F0CD;
    let c1 = x.wrapping_mul(4) & 0xFFFF_0000;
    let c2 = x.rotate_right(14);
    let c3 = c1 ^ c2 ^ 0xD8B1_E637;
    b == c3
}

struct VfsStorageBlock {
    flags: u16,
    uncompressed_size: u32,
    compressed_size: u32,
    extra: u32,
}

struct VfsNode {
    path: String,
    flags: u32,
    offset: u64,
    size: u64,
}

/// Parse an Endfield retail scrambled UnityFS (`VFSFile`) bundle into unified `BundleContainer`.
pub fn parse_endfield_bundle(raw: &[u8]) -> Result<BundleContainer> {
    if !is_endfield_vfs_bundle(raw) {
        return Err(OgError::InvalidFormat("Not an Endfield VFS bundle header".into()));
    }

    let mut cur = 8usize;
    let cmp_size_2 = be_u16(raw, &mut cur)?;
    let flags_2 = be_u32(raw, &mut cur)?;
    let mut enc_flags = be_u32(raw, &mut cur)?;
    let size_2 = be_u32(raw, &mut cur)?;
    let flags_1 = be_u32(raw, &mut cur)?;
    let uncmp_size_1 = be_u16(raw, &mut cur)?;
    let _unk1 = be_u32(raw, &mut cur)?;
    let uncmp_size_2 = be_u16(raw, &mut cur)?;
    let size_1 = be_u32(raw, &mut cur)?;
    let cmp_size_1 = be_u16(raw, &mut cur)?;
    let _unk2 = u8_at(raw, &mut cur)?;

    let cmp_binfo_sz = concat_u32(cmp_size_1 ^ cmp_size_2 ^ 0xA121, cmp_size_2)
        .rotate_right(18)
        ^ 0xF743_24EE;
    let uncmp_binfo_sz = concat_u32(uncmp_size_1 ^ uncmp_size_2 ^ 0xA121, uncmp_size_2)
        .rotate_right(18)
        ^ 0xF743_24EE;
    let declared_size = (concat_u64(size_1 ^ size_2 ^ 0xDAD7_6848, size_2).rotate_right(18)
        ^ 0xA4F1_A117_4781_6520) as u32 as u64;
    enc_flags ^= flags_2;
    let flags = flags_1 ^ flags_2 ^ 0xA7F4_9310;

    let cmp_len = cmp_binfo_sz as usize;
    let uncmp_len = uncmp_binfo_sz as usize;
    if uncmp_len > MAX_BLOCKS_INFO_SIZE || cmp_len > MAX_BLOCKS_INFO_SIZE {
        return Err(OgError::InvalidFormat(format!(
            "Endfield VFS header sanity check failed: uncmp={uncmp_len}, cmp={cmp_len}"
        )));
    }

    let binfo_off = if (flags & ARCHIVE_BLOCKS_INFO_AT_END) != 0 {
        declared_size
            .checked_sub(cmp_len as u64)
            .ok_or_else(|| OgError::InvalidFormat("Endfield VFS tail blocks info underflow".into()))?
            as usize
    } else if enc_flags >= 7 {
        48
    } else {
        40
    };
    if binfo_off + cmp_len > raw.len() {
        return Err(OgError::InvalidFormat("Endfield VFS block metadata out of bounds".into()));
    }

    let mut binfo_bytes = raw[binfo_off..binfo_off + cmp_len].to_vec();
    let binfo_uncompressed = if (flags & 0x3F) != 0 {
        decrypt_vfs_block(&mut binfo_bytes);
        let mut dec = vec![0u8; uncmp_len];
        let written = lz4_decompress(&binfo_bytes, &mut dec)?;
        if written != uncmp_len {
            return Err(OgError::InvalidFormat(format!(
                "Endfield VFS blocks info LZ4 size mismatch: {written} != {uncmp_len}"
            )));
        }
        dec
    } else {
        binfo_bytes
    };

    // Parse scrambled blocks info table.
    let mut bcur = 0usize;
    let enc_bcount = (le_u32(&binfo_uncompressed, &mut bcur)? ^ 0x8A7B_F723).swap_bytes();
    let b_lo = enc_bcount as u16;
    let b_hi = (enc_bcount >> 16) as u16;
    let blocks_count = concat_u32(b_lo ^ b_hi, b_lo).rotate_right(18) ^ 0x91CE_0A4F;
    if blocks_count > 10_000 {
        return Err(OgError::InvalidFormat(format!(
            "Endfield VFS blocksCount too large: {blocks_count}"
        )));
    }
    let mut blocks = Vec::with_capacity(blocks_count as usize);
    for _ in 0..blocks_count {
        let a = be_u16(&binfo_uncompressed, &mut bcur)?;
        let b = be_u16(&binfo_uncompressed, &mut bcur)?;
        let c = be_u16(&binfo_uncompressed, &mut bcur)?;
        let ef = be_u16(&binfo_uncompressed, &mut bcur)? ^ 0x9CD6;
        let d = be_u16(&binfo_uncompressed, &mut bcur)?;
        let a0 = ef as u8;
        let a1 = (ef >> 8) as u8;
        let bflags = c ^ concat_u16(a0 ^ a1, a0).rotate_left(14) ^ 0x523F;
        let uncomp = concat_u32(a ^ c ^ 0xA121, c).rotate_right(18) ^ 0xF743_24EE;
        let comp = concat_u32(b ^ d ^ 0xA121, d).rotate_right(18) ^ 0xF743_24EE;
        let extra = if (bflags & 0x80) != 0 {
            le_u32(&binfo_uncompressed, &mut bcur)?
        } else {
            0
        };
        blocks.push(VfsStorageBlock {
            flags: bflags,
            uncompressed_size: uncomp,
            compressed_size: comp,
            extra,
        });
    }

    // Parse scrambled directory nodes table.
    let enc_ncount = (le_u32(&binfo_uncompressed, &mut bcur)? ^ 0x5DE5_0A6B).swap_bytes();
    let n_lo = enc_ncount as u16;
    let n_hi = (enc_ncount >> 16) as u16;
    let nodes_count = concat_u32(n_lo ^ n_hi, n_lo).rotate_right(18) ^ 0xE4C1_D9F2;
    if nodes_count > 10_000 {
        return Err(OgError::InvalidFormat(format!(
            "Endfield VFS nodesCount too large: {nodes_count}"
        )));
    }
    let mut nodes = Vec::with_capacity(nodes_count as usize);
    for _ in 0..nodes_count {
        let a = be_u32(&binfo_uncompressed, &mut bcur)? ^ 0x8E06_A9F8;
        let b = be_u32(&binfo_uncompressed, &mut bcur)?;
        let c = be_u32(&binfo_uncompressed, &mut bcur)?;
        let d = be_u32(&binfo_uncompressed, &mut bcur)?;
        let mut name_bytes = Vec::with_capacity(32);
        while bcur < binfo_uncompressed.len() && name_bytes.len() < 64 {
            let bt = binfo_uncompressed[bcur];
            bcur += 1;
            if bt == 0 {
                break;
            }
            name_bytes.push(bt);
        }
        for (j, nb) in name_bytes.iter_mut().enumerate() {
            *nb ^= ((j as u8) ^ 0x97) & 0xFF;
        }
        let path = String::from_utf8_lossy(&name_bytes).into_owned();
        let e = be_u32(&binfo_uncompressed, &mut bcur)?;
        let a0 = a as u16;
        let a1 = (a >> 16) as u16;
        let nflags = concat_u32(a1 ^ a0, a0).rotate_right(18) ^ 0xF139_27C4 ^ b;
        let offset = concat_u64(d ^ c ^ 0xDAD7_6848, c).rotate_left(14) ^ 0xA4F1_A117_4781_6520;
        let size = concat_u64(b ^ e ^ 0xDAD7_6848, e).rotate_left(14) ^ 0xA4F1_A117_4781_6520;
        nodes.push(VfsNode {
            path,
            flags: nflags,
            offset,
            size,
        });
    }

    // Compute data range and validate layout.
    let mut data_off = if enc_flags >= 7 { 48usize } else { 40usize };
    if (flags & ARCHIVE_BLOCKS_INFO_AT_END) == 0 {
        let mut tmp = cmp_len;
        if (flags & ARCHIVE_BLOCK_INFO_PADDING) != 0 {
            tmp = (tmp + 15) & !15;
        }
        data_off += tmp;
    }
    let data_end = if (flags & ARCHIVE_BLOCKS_INFO_AT_END) != 0 {
        binfo_off
    } else {
        raw.len()
    };
    if data_end < data_off {
        return Err(OgError::InvalidFormat("Endfield VFS data range invalid".into()));
    }

    let mut total_cmp = 0u64;
    let mut total_uncmp = 0u64;
    for blk in &blocks {
        let is_prot = (blk.flags & 0x80) != 0;
        if !is_prot && blk.flags != 0 && blk.flags != 5 {
            return Err(OgError::InvalidFormat(format!(
                "Unsupported Endfield VFS block flags 0x{:X}",
                blk.flags
            )));
        }
        if !is_prot && blk.flags == 0 && blk.compressed_size != blk.uncompressed_size {
            return Err(OgError::InvalidFormat("Endfield VFS raw block size mismatch".into()));
        }
        total_cmp = total_cmp.saturating_add(u64::from(blk.compressed_size));
        total_uncmp = total_uncmp.saturating_add(u64::from(blk.uncompressed_size));
    }
    if total_cmp > (data_end - data_off) as u64 {
        return Err(OgError::InvalidFormat("Endfield VFS compressed blocks exceed slice".into()));
    }
    if total_uncmp >= MAX_TOTAL_UNCOMPRESSED {
        return Err(OgError::InvalidFormat("Endfield VFS decompressed data exceeds 2 GiB".into()));
    }
    for node in &nodes {
        if node.offset > total_uncmp || node.size > total_uncmp - node.offset || node.size > MAX_NODE_SIZE {
            return Err(OgError::InvalidFormat(format!(
                "Endfield VFS node '{}' out of bounds (off={}, sz={}, total={total_uncmp})",
                node.path, node.offset, node.size
            )));
        }
    }

    // Decode all blocks sequentially into the backing stream.
    let mut stream = Vec::with_capacity(total_uncmp as usize);
    let mut dpos = data_off;
    for blk in &blocks {
        let csz = blk.compressed_size as usize;
        let usz = blk.uncompressed_size as usize;
        if (blk.flags & 0x80) != 0 {
            if blk.flags == 0x85 && is_known_0x80_seed(blk.extra) && csz <= VFS_0X80_MAX_COMPRESSED_SIZE {
                let mut buf = raw[dpos..dpos + csz].to_vec();
                dpos += csz;
                if !decrypt_0x80_block(&mut buf, blk.extra) {
                    return Err(OgError::InvalidFormat(format!(
                        "Endfield VFS 0x80 seed 0x{:08X} rejected",
                        blk.extra
                    )));
                }
                let dec = lz4inv_decompress(&buf, usz)?;
                stream.extend_from_slice(&dec);
            } else {
                // Unknown 0x80 seed: zero-fill to preserve subsequent node offsets.
                stream.resize(stream.len() + usz, 0);
                dpos += csz;
            }
            continue;
        }
        match blk.flags {
            0 => {
                stream.extend_from_slice(&raw[dpos..dpos + usz]);
                dpos += usz;
            }
            5 => {
                let mut buf = raw[dpos..dpos + csz].to_vec();
                dpos += csz;
                decrypt_vfs_block(&mut buf);
                let dec = lz4inv_decompress(&buf, usz)?;
                stream.extend_from_slice(&dec);
            }
            other => {
                return Err(OgError::InvalidFormat(format!(
                    "Unsupported Endfield VFS block flags 0x{other:X}"
                )));
            }
        }
    }

    let mut files = Vec::with_capacity(nodes.len());
    for node in nodes {
        let off = node.offset as usize;
        let sz = node.size as usize;
        files.push(BundleEntry {
            path: node.path,
            flags: node.flags,
            data: stream[off..off + sz].to_vec(),
        });
    }
    Ok(BundleContainer {
        offset: 0,
        signature: "EndfieldVFS".to_string(),
        format: BundleFormat::EndfieldVfs,
        is_oodle: false,
        files,
    })
}

/// Extract and parse a list of Endfield VFS `.ab` files in parallel into a `UnityWorkspace`.
/// Returns `(workspace, loaded_bundles, skipped_or_missing_bundles)`.
pub fn load_endfield_workspace(
    archive: &VfsArchive,
    targets: &[(&str, &str, &VfsFileInfo)],
) -> Result<(UnityWorkspace, usize, usize)> {
    let results: Vec<Option<(String, BundleContainer)>> = targets
        .par_iter()
        .map(|(dir_name, chunk_name, info)| {
            if !archive.chunk_path(dir_name, chunk_name).is_file() {
                return None;
            }
            let raw = archive.extract_file_bytes(dir_name, chunk_name, info).ok()?;
            let bc = parse_endfield_bundle(&raw).ok()?;
            Some((info.file_name.clone(), bc))
        })
        .collect();

    let mut ws = UnityWorkspace::default();
    let mut loaded = 0usize;
    let mut skipped = 0usize;
    for item in results {
        match item {
            Some((name, bc)) => {
                ws.add_bundle_container(name, bc, GameProfile::ArknightsEndfield);
                loaded += 1;
            }
            None => skipped += 1,
        }
    }
    Ok((ws, loaded, skipped))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::bundle::parse_any_bundle;
    use crate::game::GameProfile;
    use crate::games::endfield::crypto::decrypt_0x80_block;

    fn lz4inv_encode_single_literal_run(payload: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        let mut n = payload.len();
        if n < 15 {
            let mut token = 0u8;
            token |= (n as u8) & 0b0011;
            token |= ((n as u8) & 0b1100) << 2;
            out.push(token);
        } else {
            out.push(0b0011_0011); // lit = 15, enc = 0
            n -= 15;
            while n >= 255 {
                out.push(255);
                n -= 255;
            }
            out.push(n as u8);
        }
        out.extend_from_slice(payload);
        out
    }

    fn build_synthetic_endfield_bundle(payload: &[u8], use_0x85: bool) -> Vec<u8> {
        let mut blk_cmp = lz4inv_encode_single_literal_run(payload);
        let blk_flags: u16 = if use_0x85 {
            assert!(decrypt_0x80_block(&mut blk_cmp, 0x0BDD_C1B0));
            0x85
        } else {
            decrypt_vfs_block(&mut blk_cmp);
            5
        };

        // Build unencrypted blocksInfo + directoryInfo (header flags = 0).
        let mut binfo = Vec::new();
        let bcnt_scr = (1u32 ^ 0x91CE_0A4F).rotate_left(18);
        let b_lo = bcnt_scr as u16;
        let b_hi = b_lo ^ ((bcnt_scr >> 16) as u16);
        let enc_bcount = concat_u32(b_hi, b_lo).swap_bytes() ^ 0x8A7B_F723;
        binfo.extend_from_slice(&enc_bcount.to_le_bytes());

        // Block record descramble inversion:
        // Choose c = 0x1111, d = 0x2222 so a, b, ef follow algebraically.
        let c: u16 = 0x1111;
        let d: u16 = 0x2222;
        let u_scr = (payload.len() as u32 ^ 0xF743_24EE).rotate_left(18);
        let c_scr = (blk_cmp.len() as u32 ^ 0xF743_24EE).rotate_left(18);
        let c_val = u_scr as u16;
        let a_val = ((u_scr >> 16) as u16) ^ c_val ^ 0xA121;
        let d_val = c_scr as u16;
        let b_val = ((c_scr >> 16) as u16) ^ d_val ^ 0xA121;
        let _ = (c, d);
        let fl_scr = (blk_flags ^ c_val ^ 0x523F).rotate_right(14);
        let a0 = fl_scr as u8;
        let a1 = a0 ^ ((fl_scr >> 8) as u8);
        let ef_raw = (concat_u16(a1, a0)) ^ 0x9CD6;
        binfo.extend_from_slice(&a_val.to_be_bytes());
        binfo.extend_from_slice(&b_val.to_be_bytes());
        binfo.extend_from_slice(&c_val.to_be_bytes());
        binfo.extend_from_slice(&ef_raw.to_be_bytes());
        binfo.extend_from_slice(&d_val.to_be_bytes());
        if use_0x85 {
            binfo.extend_from_slice(&0x0BDD_C1B0u32.to_le_bytes());
        }

        // Node count = 1
        let ncnt_scr = (1u32 ^ 0xE4C1_D9F2).rotate_left(18);
        let n_lo = ncnt_scr as u16;
        let n_hi = n_lo ^ ((ncnt_scr >> 16) as u16);
        let enc_ncount = concat_u32(n_hi, n_lo).swap_bytes() ^ 0x5DE5_0A6B;
        binfo.extend_from_slice(&enc_ncount.to_le_bytes());

        let b_n: u32 = 0x1020_3040;
        let off_scr = (0u64 ^ 0xA4F1_A117_4781_6520).rotate_right(14);
        let c_n = off_scr as u32;
        let d_n = ((off_scr >> 32) as u32) ^ c_n ^ 0xDAD7_6848;
        let sz_scr = (payload.len() as u64 ^ 0xA4F1_A117_4781_6520).rotate_right(14);
        let e_n = sz_scr as u32;
        let b_n = ((sz_scr >> 32) as u32) ^ e_n ^ 0xDAD7_6848 ^ (b_n & 0);
        let nf_scr = (4u32 ^ b_n ^ 0xF139_27C4).rotate_left(18);
        let a0_n = nf_scr as u16;
        let a1_n = a0_n ^ ((nf_scr >> 16) as u16);
        let a_n = concat_u32(a1_n, a0_n) ^ 0x8E06_A9F8;

        binfo.extend_from_slice(&a_n.to_be_bytes());
        binfo.extend_from_slice(&b_n.to_be_bytes());
        binfo.extend_from_slice(&c_n.to_be_bytes());
        binfo.extend_from_slice(&d_n.to_be_bytes());
        for (j, &bt) in b"CAB-endfield".iter().enumerate() {
            binfo.push(bt ^ ((j as u8) ^ 0x97));
        }
        binfo.push(0);
        binfo.extend_from_slice(&e_n.to_be_bytes());

        // Header magic + scrambled header (flags = 0, enc_flags = 0 -> offset 40)
        let mut out = vec![0u8; 40];
        let magic_a: u32 = 0x1234_5678;
        let x = magic_a ^ 0x4A92_F0CD;
        let magic_b = (x.wrapping_mul(4) & 0xFFFF_0000) ^ x.rotate_right(14) ^ 0xD8B1_E637;
        out[0..4].copy_from_slice(&magic_a.to_be_bytes());
        out[4..8].copy_from_slice(&magic_b.to_be_bytes());

        let total_size = (40 + binfo.len() + blk_cmp.len()) as u64;
        let cmp_h = (binfo.len() as u32 ^ 0xF743_24EE).rotate_left(18);
        let cmp_2 = cmp_h as u16;
        let cmp_1 = ((cmp_h >> 16) as u16) ^ cmp_2 ^ 0xA121;
        let uncmp_h = cmp_h;
        let uncmp_2 = uncmp_h as u16;
        let uncmp_1 = ((uncmp_h >> 16) as u16) ^ uncmp_2 ^ 0xA121;
        let sz_h = (total_size ^ 0xA4F1_A117_4781_6520).rotate_left(18);
        let sz_2 = sz_h as u32;
        let sz_1 = ((sz_h >> 32) as u32) ^ sz_2 ^ 0xDAD7_6848;
        let flags_2: u32 = 0x55AA_33CC;
        let flags_1 = 0u32 ^ flags_2 ^ 0xA7F4_9310;
        let enc_fl_raw = 0u32 ^ flags_2;

        let mut h = Vec::with_capacity(33);
        h.extend_from_slice(&cmp_2.to_be_bytes());
        h.extend_from_slice(&flags_2.to_be_bytes());
        h.extend_from_slice(&enc_fl_raw.to_be_bytes());
        h.extend_from_slice(&sz_2.to_be_bytes());
        h.extend_from_slice(&flags_1.to_be_bytes());
        h.extend_from_slice(&uncmp_1.to_be_bytes());
        h.extend_from_slice(&0u32.to_be_bytes());
        h.extend_from_slice(&uncmp_2.to_be_bytes());
        h.extend_from_slice(&sz_1.to_be_bytes());
        h.extend_from_slice(&cmp_1.to_be_bytes());
        h.push(0);
        // Header spans 8..41, blocksInfo starts at 40 (matching VFSFile.cs).
        out[8..40].copy_from_slice(&h[..32]);
        out.extend_from_slice(&binfo);
        out.extend_from_slice(&blk_cmp);
        out
    }

    #[test]
    fn parses_synthetic_endfield_vfs_bundle_type5_and_0x85() {
        let payload = b"hello endfield unityfs vfs bundle payload!";
        for use_0x85 in [false, true] {
            let raw = build_synthetic_endfield_bundle(payload, use_0x85);
            assert!(is_endfield_vfs_bundle(&raw));
            let parsed = parse_any_bundle(&raw, GameProfile::ArknightsEndfield).unwrap();
            assert_eq!(parsed.len(), 1);
            assert_eq!(parsed[0].format, BundleFormat::EndfieldVfs);
            assert_eq!(parsed[0].files.len(), 1);
            assert_eq!(parsed[0].files[0].path, "CAB-endfield");
            assert_eq!(parsed[0].files[0].data, payload);
        }
    }
}
