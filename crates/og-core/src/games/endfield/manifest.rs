//! Pure-Rust Arknights: Endfield `BundleManifest` (`1CDDBF1F`, outer Brotli) parser and asset catalog.
//!
//! Layout inside outer Brotli stream:
//! `0xFF11FF11` | UTF-16LE str | `0xF1F2F3F4` | 2× UTF-16LE str |
//! sections: `assets`, `deps`, `bundles` (48-byte records), `strings` | 4-byte trailer.
//! Each asset path inside `strings` is individually Brotli-compressed UTF-16LE.

use std::collections::{BTreeMap, HashMap};
use std::io::Read;

use rayon::prelude::*;
use serde::Serialize;

use crate::games::endfield::vfs::VfsArchive;
use crate::{OgError, Result};

const MAX_MANIFEST_BYTES: usize = 256 * 1024 * 1024;
const MAX_PATH_BYTES: usize = 1024 * 1024;
const MAGIC_START: u32 = 0xFF11_FF11;
const MAGIC_SECOND: u32 = 0xF1F2_F3F4;

#[derive(Debug, Clone, Serialize)]
pub struct ManifestStats {
    pub version_tag: String,
    pub bundle_count: usize,
    pub bundles_with_assets: usize,
    pub asset_path_count: usize,
    pub bundle_dep_edges: usize,
    pub categories: BTreeMap<String, usize>,
}

/// Decoded Endfield `BundleManifest` mapping every `<hash>.ab` bundle to its original Unity paths.
#[derive(Debug, Clone)]
pub struct EndfieldManifest {
    pub version_tag: String,
    pub bundle_names: Vec<String>,
    /// Keyed by lowercase normalized bundle name (e.g. `"abc123.ab"`).
    pub paths_by_bundle: HashMap<String, Vec<String>>,
    /// Reverse index keyed by lowercased Unity asset path.
    pub bundle_by_path: HashMap<String, String>,
    /// Best-effort bundle dependency adjacency list keyed by lowercase bundle name.
    pub bundle_deps: HashMap<String, Vec<String>>,
}

fn brotli_decompress_capped(input: &[u8], max_bytes: usize, buf_size: usize) -> Result<Vec<u8>> {
    let chunk_sz = buf_size.max(64);
    let mut dec = brotli_decompressor::Decompressor::new(input, chunk_sz);
    let mut out = Vec::new();
    let mut buf = vec![0u8; chunk_sz.min(64 * 1024)];
    loop {
        let n = dec
            .read(&mut buf)
            .map_err(|e| OgError::InvalidFormat(format!("BundleManifest Brotli decode failed: {e}")))?;
        if n == 0 {
            break;
        }
        if out.len().saturating_add(n) > max_bytes {
            return Err(OgError::InvalidFormat(
                "BundleManifest decompressed size exceeds safety limit".into(),
            ));
        }
        out.extend_from_slice(&buf[..n]);
    }
    Ok(out)
}

#[derive(Clone, Copy)]
struct Section {
    start: usize,
    end: usize,
}

fn require_range(offset: usize, len: usize, end: usize) -> Result<()> {
    match offset.checked_add(len) {
        Some(stop) if stop <= end => Ok(()),
        _ => Err(OgError::InvalidFormat(
            "BundleManifest contains truncated or out-of-range record".into(),
        )),
    }
}

#[inline]
fn read_u32(data: &[u8], off: usize, end: usize) -> Result<u32> {
    require_range(off, 4, end)?;
    Ok(u32::from_le_bytes(data[off..off + 4].try_into().unwrap()))
}

#[inline]
fn read_usize(data: &[u8], off: usize, end: usize) -> Result<usize> {
    let v = read_u32(data, off, end)?;
    if v > i32::MAX as u32 {
        return Err(OgError::InvalidFormat(
            "BundleManifest contains oversized index".into(),
        ));
    }
    Ok(v as usize)
}

fn decode_utf16le(bytes: &[u8]) -> Result<String> {
    if bytes.len() % 2 != 0 {
        return Err(OgError::InvalidFormat(
            "BundleManifest UTF-16LE string has odd byte length".into(),
        ));
    }
    let units: Vec<u16> = bytes
        .chunks_exact(2)
        .map(|c| u16::from_le_bytes([c[0], c[1]]))
        .collect();
    String::from_utf16(&units)
        .map_err(|_| OgError::InvalidFormat("BundleManifest contains invalid UTF-16LE".into()))
}

fn read_utf16_str(data: &[u8], cur: &mut usize, end: usize, is_char_count: bool) -> Result<String> {
    let count = read_usize(data, *cur, end)?;
    let byte_len = if is_char_count {
        count.checked_mul(2).ok_or_else(|| {
            OgError::InvalidFormat("BundleManifest string length overflow".into())
        })?
    } else {
        count
    };
    require_range(*cur + 4, byte_len, end)?;
    let s = decode_utf16le(&data[*cur + 4..*cur + 4 + byte_len])?;
    *cur += 4 + byte_len;
    Ok(s)
}

fn read_section(data: &[u8], cur: &mut usize) -> Result<Section> {
    let size = read_usize(data, *cur, data.len())?;
    let start = *cur + 4;
    require_range(start, size, data.len())?;
    let sec = Section {
        start,
        end: start + size,
    };
    *cur = sec.end;
    Ok(sec)
}

fn relative_offset(sec: Section, rel: usize) -> Result<usize> {
    let abs = sec.start.checked_add(rel).ok_or_else(|| {
        OgError::InvalidFormat("BundleManifest relative offset overflow".into())
    })?;
    require_range(abs, 4, sec.end)?;
    Ok(abs)
}

pub fn normalize_bundle_name(value: &str) -> String {
    let s = value.replace('\\', "/");
    let lower = s.to_ascii_lowercase();
    for prefix in [
        "data/bundles/windows/",
        "data/bundles/android/",
        "data/bundles/ios/",
        "data/bundles/",
    ] {
        if lower.starts_with(prefix) {
            return s[prefix.len()..].to_ascii_lowercase();
        }
    }
    lower
}

fn validate_virtual_path(value: &str, is_bundle: bool) -> Result<String> {
    let s = value.replace('\\', "/");
    if s.is_empty()
        || s.chars().any(|c| c == ':' || c.is_control())
        || s.split('/').any(|p| p.is_empty() || p == "." || p == "..")
        || (is_bundle && !s.to_ascii_lowercase().ends_with(".ab"))
    {
        return Err(OgError::InvalidFormat(format!(
            "BundleManifest contains invalid relative path: {s:?}"
        )));
    }
    Ok(s)
}

/// Parse direct forward bundle dependency indices from `strings[row+16]`
/// (`u32 count` + `count * u32` LE indices).
///
/// The 48-byte `bundles` row layout verified against live `manifest.hgmmap` is:
/// - `+0`:  `u32 bundle_index`
/// - `+4`:  `u32 name_offset` (UTF-16LE in `strings`)
/// - `+8`:  `u32 all_forward_deps_offset` (precomputed transitive forward deps)
/// - `+12`: `u32 direct_reverse_deps_offset` (bundles depending on this bundle)
/// - `+16`: `u32 direct_forward_deps_offset` (bundles this bundle depends on)
fn parse_bundle_row_deps(
    data: &[u8],
    strings: Section,
    bundles: Section,
    bundle_names: &[String],
) -> HashMap<String, Vec<String>> {
    let mut out = HashMap::new();
    let b_cnt = bundle_names.len();
    for (i, bname) in bundle_names.iter().enumerate() {
        let row = bundles.start + 4 + i * 48;
        let Ok(rel) = read_usize(data, row + 16, bundles.end) else {
            continue;
        };
        let Ok(abs) = relative_offset(strings, rel) else {
            continue;
        };
        let Ok(count) = read_usize(data, abs, strings.end) else {
            continue;
        };
        if count == 0 || count > b_cnt {
            continue;
        }
        let byte_len = match count.checked_mul(4) {
            Some(n) => n,
            None => continue,
        };
        if require_range(abs + 4, byte_len, strings.end).is_err() {
            continue;
        }
        let mut list = Vec::with_capacity(count);
        let mut valid = true;
        for k in 0..count {
            let dep_idx = u32::from_le_bytes(
                data[abs + 4 + k * 4..abs + 8 + k * 4].try_into().unwrap(),
            ) as usize;
            if dep_idx >= b_cnt {
                valid = false;
                break;
            }
            list.push(bundle_names[dep_idx].clone());
        }
        if valid && !list.is_empty() {
            out.insert(bname.clone(), list);
        }
    }
    out
}

impl EndfieldManifest {
    /// Parse a Brotli-compressed Endfield `BundleManifest` binary payload.
    pub fn from_bytes(raw: &[u8]) -> Result<Self> {
        let data = brotli_decompress_capped(raw, MAX_MANIFEST_BYTES, 64 * 1024)?;
        Self::from_decompressed(&data)
    }

    /// Parse an already-decompressed `BundleManifest` buffer.
    pub fn from_decompressed(data: &[u8]) -> Result<Self> {
        if read_u32(data, 0, data.len())? != MAGIC_START {
            return Err(OgError::InvalidFormat(
                "BundleManifest start marker mismatch (expected 0xFF11FF11)".into(),
            ));
        }
        let mut cur = 4usize;
        let version_tag = read_utf16_str(data, &mut cur, data.len(), true)?;
        if read_u32(data, cur, data.len())? != MAGIC_SECOND {
            return Err(OgError::InvalidFormat(
                "BundleManifest second marker mismatch (expected 0xF1F2F3F4)".into(),
            ));
        }
        cur += 4;
        let _str1 = read_utf16_str(data, &mut cur, data.len(), true)?;
        let _str2 = read_utf16_str(data, &mut cur, data.len(), true)?;

        let assets = read_section(data, &mut cur)?;
        let _deps = read_section(data, &mut cur)?;
        let bundles = read_section(data, &mut cur)?;
        let strings = read_section(data, &mut cur)?;
        if data.len().saturating_sub(cur) != 4 {
            return Err(OgError::InvalidFormat(format!(
                "BundleManifest trailing layout changed (remaining={} bytes)",
                data.len().saturating_sub(cur)
            )));
        }

        // Parse 48-byte bundle records.
        let bundle_count = read_usize(data, bundles.start, bundles.end)?;
        let expected_bundles_len = 4usize
            .checked_add(bundle_count.checked_mul(48).ok_or_else(|| {
                OgError::InvalidFormat("BundleManifest bundle table overflow".into())
            })?)
            .ok_or_else(|| OgError::InvalidFormat("BundleManifest bundle table overflow".into()))?;
        if bundles.end - bundles.start != expected_bundles_len {
            return Err(OgError::InvalidFormat(
                "BundleManifest bundle record layout changed (expected 48B rows)".into(),
            ));
        }
        let mut bundle_names = Vec::with_capacity(bundle_count);
        for i in 0..bundle_count {
            let row = bundles.start + 4 + i * 48;
            if read_usize(data, row, bundles.end)? != i {
                return Err(OgError::InvalidFormat(
                    "BundleManifest bundle indexes are not contiguous".into(),
                ));
            }
            let rel = read_usize(data, row + 4, bundles.end)?;
            let mut str_cur = relative_offset(strings, rel)?;
            let raw_name = read_utf16_str(data, &mut str_cur, strings.end, false)?;
            let valid = validate_virtual_path(&raw_name, true)?;
            bundle_names.push(normalize_bundle_name(&valid));
        }

        // Validate slotted asset table.
        let count = read_usize(data, assets.start, assets.end)?;
        if count == 0 {
            return Err(OgError::InvalidFormat(
                "BundleManifest contains no asset records".into(),
            ));
        }
        let slot_bytes = count.checked_mul(8).ok_or_else(|| {
            OgError::InvalidFormat("BundleManifest slot table overflow".into())
        })?;
        require_range(assets.start + 4, slot_bytes, assets.end)?;
        let slots_end = assets.start + 4 + slot_bytes;
        let expected_records = count.checked_mul(24).ok_or_else(|| {
            OgError::InvalidFormat("BundleManifest asset table overflow".into())
        })?;
        if assets.end - slots_end != expected_records {
            return Err(OgError::InvalidFormat(
                "BundleManifest asset record layout changed (expected 24B rows)".into(),
            ));
        }

        let mut ranges: Vec<(usize, usize)> = Vec::new();
        let mut total = 0usize;
        let mut slot_cur = assets.start + 4;
        while slot_cur < slots_end {
            let rel = read_usize(data, slot_cur, assets.end)?;
            let len = read_usize(data, slot_cur + 4, assets.end)?;
            slot_cur += 8;
            if len == 0 {
                continue;
            }
            let abs = relative_offset(assets, rel)?;
            if abs < slots_end {
                return Err(OgError::InvalidFormat(
                    "BundleManifest slot points into slot metadata".into(),
                ));
            }
            let span = len.checked_mul(24).ok_or_else(|| {
                OgError::InvalidFormat("BundleManifest slot span overflow".into())
            })?;
            require_range(abs, span, assets.end)?;
            total = total.saturating_add(len);
            ranges.push((abs, len));
        }
        if total != count {
            return Err(OgError::InvalidFormat(
                "BundleManifest slot counts do not cover the asset table".into(),
            ));
        }
        ranges.sort_unstable_by_key(|r| r.0);
        let mut check_cur = slots_end;
        for (abs, len) in ranges {
            if abs != check_cur {
                return Err(OgError::InvalidFormat(
                    "BundleManifest slots overlap or leave gaps".into(),
                ));
            }
            check_cur += len * 24;
        }
        if check_cur != assets.end {
            return Err(OgError::InvalidFormat(
                "BundleManifest asset table is incomplete".into(),
            ));
        }

        // Collect (bundle_index, compressed_path_slice) pairs, then decompress in parallel via Rayon.
        let mut jobs: Vec<(usize, &[u8])> = Vec::with_capacity(count);
        let mut at = slots_end;
        while at < assets.end {
            let path_rel = read_usize(data, at + 8, assets.end)?;
            let bundle_idx = read_usize(data, at + 12, assets.end)?;
            if bundle_idx >= bundle_count {
                return Err(OgError::InvalidFormat(
                    "BundleManifest asset references unknown bundle index".into(),
                ));
            }
            let path_at = relative_offset(strings, path_rel)?;
            let size = read_usize(data, path_at, strings.end)?;
            require_range(path_at + 4, size, strings.end)?;
            jobs.push((bundle_idx, &data[path_at + 4..path_at + 4 + size]));
            at += 24;
        }

        // Zero-syscall reusable per-thread Brotli allocator pool (avoids 369k 4 MiB mmap/munmap calls).
        struct PooledSlice<T>(Vec<T>);
        impl<T> Default for PooledSlice<T> {
            fn default() -> Self {
                Self(Vec::new())
            }
        }
        impl<T> brotli_decompressor::SliceWrapper<T> for PooledSlice<T> {
            fn slice(&self) -> &[T] {
                &self.0
            }
        }
        impl<T> brotli_decompressor::SliceWrapperMut<T> for PooledSlice<T> {
            fn slice_mut(&mut self) -> &mut [T] {
                &mut self.0
            }
        }
        struct PoolAlloc<T>(std::rc::Rc<std::cell::RefCell<Vec<Vec<T>>>>);
        impl<T> Clone for PoolAlloc<T> {
            fn clone(&self) -> Self {
                Self(std::rc::Rc::clone(&self.0))
            }
        }
        impl<T: Default + Copy> brotli_decompressor::Allocator<T> for PoolAlloc<T> {
            type AllocatedMemory = PooledSlice<T>;
            fn alloc_cell(&mut self, len: usize) -> PooledSlice<T> {
                let mut pool = self.0.borrow_mut();
                if let Some(idx) = pool.iter().position(|v| v.len() >= len) {
                    let mut v = pool.swap_remove(idx);
                    if v.len() > len {
                        v.truncate(len);
                    }
                    // Zero small metadata tables; large ringbuffers are written before read.
                    if len <= 65_536 {
                        v.fill(T::default());
                    }
                    return PooledSlice(v);
                }
                PooledSlice(vec![T::default(); len])
            }
            fn free_cell(&mut self, data: PooledSlice<T>) {
                if data.0.capacity() > 0 {
                    let mut v = data.0;
                    let cap = v.capacity();
                    if cap >= 65_536 && v.len() < cap {
                        v.resize(cap, T::default());
                    }
                    self.0.borrow_mut().push(v);
                }
            }
        }
        struct BrotliScratch {
            out: Vec<u8>,
            u8s: std::rc::Rc<std::cell::RefCell<Vec<Vec<u8>>>>,
            u32s: std::rc::Rc<std::cell::RefCell<Vec<Vec<u32>>>>,
            hc: std::rc::Rc<std::cell::RefCell<Vec<Vec<brotli_decompressor::HuffmanCode>>>>,
        }
        let decoded: Vec<(usize, String)> = jobs
            .into_par_iter()
            .map_init(
                || BrotliScratch {
                    out: vec![0u8; 4096],
                    u8s: std::rc::Rc::new(std::cell::RefCell::new(Vec::new())),
                    u32s: std::rc::Rc::new(std::cell::RefCell::new(Vec::new())),
                    hc: std::rc::Rc::new(std::cell::RefCell::new(Vec::new())),
                },
                |sc, (b_idx, comp)| {
                    // For tiny streams whose first byte indicates lgwin=22, BrotliDecoderDecompress
                    // still requests a 4 MiB ringbuffer, which PoolAlloc reuses across all paths on this thread.
                    let mut state = brotli_decompressor::BrotliState::new(
                        PoolAlloc(std::rc::Rc::clone(&sc.u8s)),
                        PoolAlloc(std::rc::Rc::clone(&sc.u32s)),
                        PoolAlloc(std::rc::Rc::clone(&sc.hc)),
                    );
                    let mut avail_in = comp.len();
                    let mut in_off = 0usize;
                    let mut avail_out = sc.out.len();
                    let mut out_off = 0usize;
                    let mut written = 0usize;
                    let res = brotli_decompressor::BrotliDecompressStream(
                        &mut avail_in,
                        &mut in_off,
                        comp,
                        &mut avail_out,
                        &mut out_off,
                        &mut sc.out,
                        &mut written,
                        &mut state,
                    );
                    let path_str = if matches!(res, brotli_decompressor::BrotliResult::ResultSuccess)
                    {
                        decode_utf16le(&sc.out[..out_off])?
                    } else {
                        let raw_utf16 = brotli_decompress_capped(comp, MAX_PATH_BYTES, 4096)?;
                        decode_utf16le(&raw_utf16)?
                    };
                    let valid = validate_virtual_path(&path_str, false)?;
                    Ok((b_idx, valid))
                },
            )
            .collect::<Result<Vec<_>>>()?;

        let mut paths_by_bundle: HashMap<String, Vec<String>> = HashMap::new();
        let mut bundle_by_path: HashMap<String, String> = HashMap::with_capacity(decoded.len());
        for (b_idx, asset_path) in decoded {
            let bname = &bundle_names[b_idx];
            bundle_by_path
                .entry(asset_path.to_ascii_lowercase())
                .or_insert_with(|| bname.clone());
            paths_by_bundle
                .entry(bname.clone())
                .or_default()
                .push(asset_path);
        }
        for paths in paths_by_bundle.values_mut() {
            paths.sort_unstable();
            paths.dedup();
        }

        let bundle_deps = parse_bundle_row_deps(data, strings, bundles, &bundle_names);

        Ok(Self {
            version_tag,
            bundle_names,
            paths_by_bundle,
            bundle_by_path,
            bundle_deps,
        })
    }

    /// Locate and parse `BundleManifest` directly from VFS block type `4` (`1CDDBF1F`).
    pub fn from_vfs(archive: &VfsArchive) -> Result<Self> {
        for blk in &archive.blocks {
            if blk.block_type != 4 {
                continue;
            }
            for chk in &blk.chunks {
                if !archive.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                    continue;
                }
                for f in &chk.files {
                    let raw = archive.extract_file_bytes(&blk.dir_name, &chk.chunk_file_name, f)?;
                    if let Ok(m) = Self::from_bytes(&raw) {
                        return Ok(m);
                    }
                    if let Ok(m) = Self::from_decompressed(&raw) {
                        return Ok(m);
                    }
                }
            }
        }
        Err(OgError::InvalidFormat(
            "BundleManifest (VFS block type 4 / 1CDDBF1F) not found or unreadable".into(),
        ))
    }

    /// Classify an Endfield Unity asset path into a human-friendly category.
    pub fn classify_path(path: &str) -> &'static str {
        let low = path.to_ascii_lowercase();
        if low.contains("/character/") || low.contains("/characters/") || low.contains("/chr_") {
            "characters"
        } else if low.contains("/weapon/") || low.contains("/weapons/") || low.contains("/wpn_") {
            "weapons"
        } else if low.contains("/enemy/") || low.contains("/enemies/") || low.contains("/eny_") {
            "enemies"
        } else if low.contains("/npc/") {
            "npcs"
        } else if low.contains("/scene/") || low.contains("/scenes/") || low.contains("/level/") {
            "scenes"
        } else if low.contains("/ui/") || low.contains("/sprite") || low.contains("/icon") {
            "ui"
        } else if low.contains("/effect/") || low.contains("/vfx/") || low.contains("/fx/") {
            "vfx"
        } else if low.contains("/animation") || low.ends_with(".anim") {
            "animations"
        } else if low.contains("/shader") || low.ends_with(".shader") {
            "shaders"
        } else if low.contains("/audio") || low.contains("/sound") {
            "audio"
        } else if low.contains("/factory") || low.contains("/fac_") {
            "factory"
        } else if low.contains("/prop") || low.contains("/item") {
            "props"
        } else {
            "other"
        }
    }

    pub fn stats(&self) -> ManifestStats {
        let mut categories: BTreeMap<String, usize> = BTreeMap::new();
        let mut asset_path_count = 0usize;
        for paths in self.paths_by_bundle.values() {
            asset_path_count += paths.len();
            for p in paths {
                *categories.entry(Self::classify_path(p).to_string()).or_insert(0) += 1;
            }
        }
        ManifestStats {
            version_tag: self.version_tag.clone(),
            bundle_count: self.bundle_names.len(),
            bundles_with_assets: self.paths_by_bundle.len(),
            asset_path_count,
            bundle_dep_edges: self.bundle_deps.values().map(Vec::len).sum(),
            categories,
        }
    }

    pub fn search_bundles(&self, query: &str) -> Vec<(String, Vec<String>)> {
        let needle = query.to_ascii_lowercase();
        let mut hits: Vec<(String, Vec<String>)> = self
            .paths_by_bundle
            .iter()
            .filter_map(|(bname, paths)| {
                if needle.is_empty() || bname.contains(&needle) {
                    return Some((bname.clone(), paths.clone()));
                }
                let matched: Vec<String> = paths
                    .iter()
                    .filter(|p| p.to_ascii_lowercase().contains(&needle))
                    .cloned()
                    .collect();
                if matched.is_empty() {
                    None
                } else {
                    Some((bname.clone(), matched))
                }
            })
            .collect();
        hits.sort_by(|a, b| a.0.cmp(&b.0));
        hits
    }

    /// Return the bundle plus best-effort transitive dependencies (lowercased `.ab` names).
    pub fn dependency_closure(&self, seeds: &[String], max_bundles: usize) -> Vec<String> {
        let mut seen: HashMap<String, ()> = HashMap::new();
        let mut queue: Vec<String> = Vec::new();
        for s in seeds {
            let norm = normalize_bundle_name(s);
            if seen.insert(norm.clone(), ()).is_none() {
                queue.push(norm);
            }
        }
        let mut idx = 0usize;
        while idx < queue.len() && queue.len() < max_bundles {
            let cur = queue[idx].clone();
            idx += 1;
            if let Some(deps) = self.bundle_deps.get(&cur) {
                for d in deps {
                    if queue.len() >= max_bundles {
                        break;
                    }
                    if seen.insert(d.clone(), ()).is_none() {
                        queue.push(d.clone());
                    }
                }
            }
        }
        queue
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn encode_utf16_chars(s: &str) -> Vec<u8> {
        let units: Vec<u16> = s.encode_utf16().collect();
        let mut out = Vec::with_capacity(4 + units.len() * 2);
        out.extend_from_slice(&(units.len() as u32).to_le_bytes());
        for u in units {
            out.extend_from_slice(&u.to_le_bytes());
        }
        out
    }

    fn encode_utf16_bytes(s: &str) -> Vec<u8> {
        let raw: Vec<u8> = s.encode_utf16().flat_map(u16::to_le_bytes).collect();
        let mut out = Vec::with_capacity(4 + raw.len());
        out.extend_from_slice(&(raw.len() as u32).to_le_bytes());
        out.extend_from_slice(&raw);
        out
    }

    fn write_section(buf: &mut Vec<u8>, payload: &[u8]) {
        buf.extend_from_slice(&(payload.len() as u32).to_le_bytes());
        buf.extend_from_slice(payload);
    }

    /// Minimal uncompressed Brotli block (ISUNCOMPRESSED=1) for unit tests.
    fn brotli_uncompressed_block(payload: &[u8]) -> Vec<u8> {
        // WBITS=16 (bitstream: 0b0001 -> 4 bits? Actually WBITS=16 is 0), use 1-bit '0' => WBITS=16.
        // Better: encode bit stream cleanly LSB-first.
        struct BitWriter {
            bytes: Vec<u8>,
            cur: u8,
            bits: u8,
        }
        impl BitWriter {
            fn new() -> Self {
                Self { bytes: Vec::new(), cur: 0, bits: 0 }
            }
            fn push(&mut self, val: u64, n: u8) {
                for i in 0..n {
                    let b = ((val >> i) & 1) as u8;
                    self.cur |= b << self.bits;
                    self.bits += 1;
                    if self.bits == 8 {
                        self.bytes.push(self.cur);
                        self.cur = 0;
                        self.bits = 0;
                    }
                }
            }
            fn align_byte(&mut self) {
                if self.bits != 0 {
                    self.bytes.push(self.cur);
                    self.cur = 0;
                    self.bits = 0;
                }
            }
            fn finish(mut self) -> Vec<u8> {
                self.align_byte();
                self.bytes
            }
        }
        let mut bw = BitWriter::new();
        bw.push(0, 1); // WBITS = 16
        bw.push(0, 1); // ISLAST = 0
        bw.push(0, 2); // MNIBBLES = 0 (4 nibbles)
        bw.push((payload.len() - 1) as u64, 16);
        bw.push(1, 1); // ISUNCOMPRESSED = 1
        bw.align_byte();
        bw.bytes.extend_from_slice(payload);
        // Final empty last metablock
        bw.push(1, 1); // ISLAST = 1
        bw.push(1, 1); // ISLASTEMPTY = 1
        bw.finish()
    }

    #[test]
    fn parses_synthetic_bundle_manifest() {
        let asset_path = "Assets/Beyond/Characters/chr_0001.prefab";
        let utf16_asset: Vec<u8> = asset_path.encode_utf16().flat_map(u16::to_le_bytes).collect();
        let comp_asset = brotli_uncompressed_block(&utf16_asset);

        // strings section: bundle name at 0, compressed asset path right after
        let mut strings = Vec::new();
        strings.extend_from_slice(&encode_utf16_bytes("Data/Bundles/Android/abc123.ab"));
        let path_off = strings.len() as u32;
        strings.extend_from_slice(&(comp_asset.len() as u32).to_le_bytes());
        strings.extend_from_slice(&comp_asset);

        // bundles section: 1 row of 48B
        let mut bundles = Vec::new();
        bundles.extend_from_slice(&1u32.to_le_bytes());
        let mut row = [0u8; 48];
        row[0..4].copy_from_slice(&0u32.to_le_bytes());
        row[4..8].copy_from_slice(&0u32.to_le_bytes());
        bundles.extend_from_slice(&row);

        // assets section: count=1, 1 slot (8B) pointing to offset 12, 1 record (24B)
        let mut assets = Vec::new();
        assets.extend_from_slice(&1u32.to_le_bytes());
        assets.extend_from_slice(&12u32.to_le_bytes()); // rel offset to slots_end
        assets.extend_from_slice(&1u32.to_le_bytes()); // len = 1
        let mut rec = [0u8; 24];
        rec[8..12].copy_from_slice(&path_off.to_le_bytes());
        rec[12..16].copy_from_slice(&0u32.to_le_bytes());
        assets.extend_from_slice(&rec);

        let mut dec = Vec::new();
        dec.extend_from_slice(&MAGIC_START.to_le_bytes());
        dec.extend_from_slice(&encode_utf16_chars("1.7.2"));
        dec.extend_from_slice(&MAGIC_SECOND.to_le_bytes());
        dec.extend_from_slice(&encode_utf16_chars("a"));
        dec.extend_from_slice(&encode_utf16_chars("b"));
        write_section(&mut dec, &assets);
        write_section(&mut dec, &[]);
        write_section(&mut dec, &bundles);
        write_section(&mut dec, &strings);
        dec.extend_from_slice(&0u32.to_le_bytes()); // 4-byte trailer

        let m = EndfieldManifest::from_decompressed(&dec).unwrap();
        assert_eq!(m.version_tag, "1.7.2");
        assert_eq!(m.bundle_names, vec!["abc123.ab"]);
        assert_eq!(
            m.paths_by_bundle.get("abc123.ab").unwrap(),
            &vec![asset_path.to_string()]
        );
        assert_eq!(EndfieldManifest::classify_path(asset_path), "characters");
    }

    #[test]
    fn parses_direct_forward_deps_from_row_plus_16() {
        let asset_path = "Assets/Beyond/Characters/chr_0001.prefab";
        let utf16_asset: Vec<u8> = asset_path.encode_utf16().flat_map(u16::to_le_bytes).collect();
        let comp_asset = brotli_uncompressed_block(&utf16_asset);

        let mut strings = Vec::new();
        let name0_off = strings.len() as u32;
        strings.extend_from_slice(&encode_utf16_bytes("Data/Bundles/Android/abc123.ab"));
        let name1_off = strings.len() as u32;
        strings.extend_from_slice(&encode_utf16_bytes("Data/Bundles/Android/dep456.ab"));
        let path_off = strings.len() as u32;
        strings.extend_from_slice(&(comp_asset.len() as u32).to_le_bytes());
        strings.extend_from_slice(&comp_asset);
        // Direct forward deps array for bundle 0: [count=1, dep_idx=1]
        let fwd0_off = strings.len() as u32;
        strings.extend_from_slice(&1u32.to_le_bytes());
        strings.extend_from_slice(&1u32.to_le_bytes());
        // Direct reverse deps array at +12 points to [count=0] to ensure we do NOT read +12
        let rev0_off = strings.len() as u32;
        strings.extend_from_slice(&0u32.to_le_bytes());

        let mut bundles = Vec::new();
        bundles.extend_from_slice(&2u32.to_le_bytes());
        let mut row0 = [0u8; 48];
        row0[0..4].copy_from_slice(&0u32.to_le_bytes());
        row0[4..8].copy_from_slice(&name0_off.to_le_bytes());
        row0[12..16].copy_from_slice(&rev0_off.to_le_bytes());
        row0[16..20].copy_from_slice(&fwd0_off.to_le_bytes());
        bundles.extend_from_slice(&row0);
        let mut row1 = [0u8; 48];
        row1[0..4].copy_from_slice(&1u32.to_le_bytes());
        row1[4..8].copy_from_slice(&name1_off.to_le_bytes());
        row1[12..16].copy_from_slice(&rev0_off.to_le_bytes());
        row1[16..20].copy_from_slice(&rev0_off.to_le_bytes());
        bundles.extend_from_slice(&row1);

        let mut assets = Vec::new();
        assets.extend_from_slice(&1u32.to_le_bytes());
        assets.extend_from_slice(&12u32.to_le_bytes());
        assets.extend_from_slice(&1u32.to_le_bytes());
        let mut rec = [0u8; 24];
        rec[8..12].copy_from_slice(&path_off.to_le_bytes());
        rec[12..16].copy_from_slice(&0u32.to_le_bytes());
        assets.extend_from_slice(&rec);

        let mut dec = Vec::new();
        dec.extend_from_slice(&MAGIC_START.to_le_bytes());
        dec.extend_from_slice(&encode_utf16_chars("1.7.2"));
        dec.extend_from_slice(&MAGIC_SECOND.to_le_bytes());
        dec.extend_from_slice(&encode_utf16_chars("a"));
        dec.extend_from_slice(&encode_utf16_chars("b"));
        write_section(&mut dec, &assets);
        write_section(&mut dec, &[]);
        write_section(&mut dec, &bundles);
        write_section(&mut dec, &strings);
        dec.extend_from_slice(&0u32.to_le_bytes());

        let m = EndfieldManifest::from_decompressed(&dec).unwrap();
        assert_eq!(
            m.dependency_closure(&["abc123.ab".into()], 10),
            vec!["abc123.ab".to_string(), "dep456.ab".to_string()]
        );
    }
}
