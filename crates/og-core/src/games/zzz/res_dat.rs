//! Zero-copy/low-allocation parser for ZZZ `NapAssetBundleIndexAsset` (`Res.dat` v3.3 & v3.4+).

use std::collections::BTreeSet;

use serde::Serialize;

use crate::hash::FastU64Map;
use crate::{OzError, Result};

const LAYOUT_CANDIDATES: [usize; 2] = [36, 44]; // ZZZ 3.4+ (36B) vs ZZZ <=3.3 (44B)

#[inline]
fn read_le_i32(slice: &[u8], off: usize) -> i32 {
    i32::from_le_bytes(slice[off..off + 4].try_into().unwrap())
}

#[inline]
fn read_le_u32(slice: &[u8], off: usize) -> u32 {
    u32::from_le_bytes(slice[off..off + 4].try_into().unwrap())
}

#[inline]
fn read_le_u64(slice: &[u8], off: usize) -> u64 {
    u64::from_le_bytes(slice[off..off + 8].try_into().unwrap())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BundleRecord {
    pub block_idx: u32,
    pub bundle_hash_name: u64,
    pub bundle_hash: u64,
    pub offset: u32,
    pub children_start: u32,
    pub children_end: u32,
}

#[derive(Debug, Clone)]
pub struct NapResDat {
    pub bundle_stride: usize,
    pub n_assets: usize,
    pub n_bundles: usize,
    pub n_blocks: usize,
    pub n_children: usize,
    pub blocks: Vec<String>,
    pub bundles: Vec<BundleRecord>,
    pub ph_to_bundle: FastU64Map<u32>,
    pub bhname_to_bundle: FastU64Map<u32>,
    pub children: Vec<u32>,
}

struct DetectedLayout {
    stride: usize,
    n_blocks: usize,
    blocks_start: usize,
    n_children: usize,
    children_start: usize,
}

fn detect_bundle_layout(
    raw: &[u8],
    bundles_start: usize,
    n_bundles: usize,
) -> Result<DetectedLayout> {
    let mv_len = raw.len();
    let mut sample_indices: Vec<usize> = (0..n_bundles.min(16)).collect();
    if n_bundles > 16 {
        sample_indices.push(n_bundles - 1);
    }

    let mut best: Option<(u8, DetectedLayout)> = None;
    for stride in LAYOUT_CANDIDATES {
        let Some(tbl_bytes) = n_bundles.checked_mul(stride) else {
            continue;
        };
        let Some(p_blocks) = bundles_start.checked_add(tbl_bytes) else {
            continue;
        };
        if p_blocks + 4 > mv_len {
            continue;
        }
        let nb_i = read_le_i32(raw, p_blocks);
        if nb_i < 0 {
            continue;
        }
        let n_blocks = nb_i as usize;
        let blocks_start = p_blocks + 4;

        let Some(blocks_bytes) = n_blocks.checked_mul(9) else {
            continue;
        };
        let Some(mut p_children) = blocks_start.checked_add(blocks_bytes) else {
            continue;
        };
        p_children = (p_children + 3) & !3;
        if p_children + 4 > mv_len {
            continue;
        }
        let nc_i = read_le_i32(raw, p_children);
        if nc_i < 0 {
            continue;
        }
        let n_children = nc_i as usize;
        let children_start = p_children + 4;
        let Some(children_bytes) = n_children.checked_mul(4) else {
            continue;
        };
        let Some(end) = children_start.checked_add(children_bytes) else {
            continue;
        };
        if end > mv_len {
            continue;
        }

        let mut rows_ok = true;
        for &idx in &sample_indices {
            let off = bundles_start + idx * stride;
            let bi = read_le_u32(raw, off) as usize;
            let cs = read_le_u32(raw, off + 24) as usize;
            let ce = read_le_u32(raw, off + 28) as usize;
            if cs > ce || ce > n_children || (n_blocks > 0 && bi > n_blocks) {
                rows_ok = false;
                break;
            }
        }
        if !rows_ok {
            continue;
        }

        let score = if end == mv_len { 2u8 } else { 1u8 };
        let cand = DetectedLayout {
            stride,
            n_blocks,
            blocks_start,
            n_children,
            children_start,
        };
        if best.as_ref().is_none_or(|b| score > b.0) {
            best = Some((score, cand));
            if score == 2 {
                break;
            }
        }
    }

    best.map(|(_, d)| d).ok_or_else(|| {
        OzError::InvalidFormat(format!(
            "Unsupported NapAssetBundleIndexAsset bundle layout (n_bundles={n_bundles}, size={mv_len})"
        ))
    })
}

impl NapResDat {
    /// Parse raw `NapAssetBundleIndexAsset` (`Res.dat`) bytes into fast lookup tables and dependency graph.
    pub fn parse(raw: &[u8]) -> Result<Self> {
        if raw.len() < 16 {
            return Err(OzError::InvalidFormat(
                "Res.dat buffer too short (< 16 bytes)".into(),
            ));
        }

        let n_len = read_le_i32(raw, 0);
        let mut pos = 4usize.saturating_add(n_len.max(0) as usize);
        pos = (pos + 3) & !3;
        if pos + 4 > raw.len() {
            return Err(OzError::InvalidFormat(
                "Truncated Res.dat asset count".into(),
            ));
        }

        let n_assets_i = read_le_i32(raw, pos);
        if n_assets_i < 0 {
            return Err(OzError::InvalidFormat(format!(
                "Negative asset count in Res.dat: {n_assets_i}"
            )));
        }
        let n_assets = n_assets_i as usize;
        let assets_start = pos + 4;
        pos = assets_start
            .checked_add(n_assets.saturating_mul(12))
            .ok_or_else(|| OzError::InvalidFormat("Res.dat asset table overflow".into()))?;
        if pos + 4 > raw.len() {
            return Err(OzError::InvalidFormat(
                "Truncated Res.dat bundle count".into(),
            ));
        }

        let n_bundles_i = read_le_i32(raw, pos);
        if n_bundles_i < 0 {
            return Err(OzError::InvalidFormat(format!(
                "Negative bundle count in Res.dat: {n_bundles_i}"
            )));
        }
        let n_bundles = n_bundles_i as usize;
        let bundles_start = pos + 4;

        let layout = detect_bundle_layout(raw, bundles_start, n_bundles)?;

        let mut blocks = Vec::with_capacity(layout.n_blocks);
        for rec in raw[layout.blocks_start..layout.blocks_start + layout.n_blocks * 9]
            .as_chunks::<9>()
            .0
        {
            let bh = read_le_u64(rec, 0);
            blocks.push(format!("{bh}.blk"));
        }

        let mut bundles = Vec::with_capacity(n_bundles);
        let mut bhname_to_bundle =
            FastU64Map::with_capacity_and_hasher(n_bundles, Default::default());
        for (b_idx, rec) in raw[bundles_start..bundles_start + n_bundles * layout.stride]
            .chunks_exact(layout.stride)
            .enumerate()
        {
            let block_idx = read_le_u32(rec, 0);
            let bundle_hash_name = read_le_u64(rec, 4);
            let bundle_hash = read_le_u64(rec, 12);
            let offset = read_le_u32(rec, 20);
            let children_start = read_le_u32(rec, 24);
            let children_end = read_le_u32(rec, 28);

            bundles.push(BundleRecord {
                block_idx,
                bundle_hash_name,
                bundle_hash,
                offset,
                children_start,
                children_end,
            });
            bhname_to_bundle.insert(bundle_hash_name, b_idx as u32);
        }

        let mut ph_to_bundle = FastU64Map::with_capacity_and_hasher(n_assets, Default::default());
        for rec in raw[assets_start..assets_start + n_assets * 12]
            .as_chunks::<12>()
            .0
        {
            let b_idx = read_le_u32(rec, 0);
            let ph = read_le_u64(rec, 4);
            ph_to_bundle.insert(ph, b_idx);
        }

        let mut children = Vec::with_capacity(layout.n_children);
        for rec in raw[layout.children_start..layout.children_start + layout.n_children * 4]
            .as_chunks::<4>()
            .0
        {
            children.push(read_le_u32(rec, 0));
        }

        Ok(Self {
            bundle_stride: layout.stride,
            n_assets,
            n_bundles,
            n_blocks: layout.n_blocks,
            n_children: layout.n_children,
            blocks,
            bundles,
            ph_to_bundle,
            bhname_to_bundle,
            children,
        })
    }

    /// Resolve `.blk` filenames and bundle hash names for asset path hashes and/or bundle hashes.
    ///
    /// When `include_deps` is true: `max_hops == None` walks the full transitive closure, while
    /// `max_hops == Some(k)` expands exactly `k` BFS dependency layers beyond the seed bundles.
    pub fn resolve_blks_and_bundles(
        &self,
        path_hashes: &[u64],
        bundle_hashes: &[u64],
        include_deps: bool,
        max_hops: Option<usize>,
    ) -> (Vec<String>, Vec<u64>) {
        let mut visited = vec![false; self.n_bundles];
        let mut frontier: Vec<usize> = Vec::new();
        let mut all_visited: Vec<usize> = Vec::new();

        for ph in path_hashes {
            if let Some(&b_idx) = self.ph_to_bundle.get(ph) {
                let bi = b_idx as usize;
                if bi < self.n_bundles && !visited[bi] {
                    visited[bi] = true;
                    frontier.push(bi);
                    all_visited.push(bi);
                }
            }
        }
        for bh in bundle_hashes {
            if let Some(&b_idx) = self.bhname_to_bundle.get(bh) {
                let bi = b_idx as usize;
                if bi < self.n_bundles && !visited[bi] {
                    visited[bi] = true;
                    frontier.push(bi);
                    all_visited.push(bi);
                }
            }
        }

        if include_deps {
            let mut depth = 0usize;
            while !frontier.is_empty() && max_hops.is_none_or(|lim| depth < lim) {
                let mut next_frontier = Vec::new();
                for cur_b in frontier {
                    let rec = self.bundles[cur_b];
                    let cs = rec.children_start as usize;
                    let ce = rec.children_end as usize;
                    if ce > cs && ce <= self.children.len() {
                        for &dep_b in &self.children[cs..ce] {
                            let di = dep_b as usize;
                            if di < self.n_bundles && !visited[di] {
                                visited[di] = true;
                                next_frontier.push(di);
                                all_visited.push(di);
                            }
                        }
                    }
                }
                frontier = next_frontier;
                depth += 1;
            }
        }

        let mut out_blocks = BTreeSet::new();
        let mut out_bhashes = BTreeSet::new();
        for bi in all_visited {
            let rec = self.bundles[bi];
            out_bhashes.insert(rec.bundle_hash_name);
            if let Some(blk_name) = self.blocks.get(rec.block_idx as usize) {
                out_blocks.insert(blk_name.clone());
            }
        }

        (
            out_blocks.into_iter().collect(),
            out_bhashes.into_iter().collect(),
        )
    }

    /// Resolve `.blk` filenames for asset path hashes and/or bundle hashes, optionally walking transitive dependencies.
    pub fn resolve_blks(
        &self,
        path_hashes: &[u64],
        bundle_hashes: &[u64],
        include_deps: bool,
    ) -> Vec<String> {
        self.resolve_blks_and_bundles(path_hashes, bundle_hashes, include_deps, None)
            .0
    }
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct ResDatStats {
    pub bundle_stride: usize,
    pub n_assets: usize,
    pub n_bundles: usize,
    pub n_blocks: usize,
    pub n_children: usize,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct ResDatDiff {
    pub old_stats: ResDatStats,
    pub new_stats: ResDatStats,
    pub shared_blocks_count: usize,
    pub added_blocks: Vec<String>,
    pub removed_blocks: Vec<String>,
    pub added_asset_hashes: Vec<u64>,
    pub added_bundle_hashes: Vec<u64>,
    pub added_asset_hashes_count: usize,
    pub removed_asset_hashes_count: usize,
    pub added_bundle_hashes_count: usize,
    pub removed_bundle_hashes_count: usize,
}

impl NapResDat {
    pub fn stats(&self) -> ResDatStats {
        ResDatStats {
            bundle_stride: self.bundle_stride,
            n_assets: self.n_assets,
            n_bundles: self.n_bundles,
            n_blocks: self.n_blocks,
            n_children: self.n_children,
        }
    }
}

/// Compare two parsed `Res.dat` manifests matching `openzenless/diff.py:diff_res_dat_bytes`.
pub fn diff_res_dat(old: &NapResDat, new: &NapResDat) -> ResDatDiff {
    let old_blocks: BTreeSet<&str> = old.blocks.iter().map(String::as_str).collect();
    let new_blocks: BTreeSet<&str> = new.blocks.iter().map(String::as_str).collect();
    let shared_blocks_count = old_blocks.intersection(&new_blocks).count();
    let added_blocks: Vec<String> = new_blocks
        .difference(&old_blocks)
        .map(|s| (*s).to_string())
        .collect();
    let removed_blocks: Vec<String> = old_blocks
        .difference(&new_blocks)
        .map(|s| (*s).to_string())
        .collect();

    let mut added_asset_hashes: Vec<u64> = new
        .ph_to_bundle
        .keys()
        .copied()
        .filter(|h| !old.ph_to_bundle.contains_key(h))
        .collect();
    added_asset_hashes.sort_unstable();
    let removed_asset_hashes_count = old
        .ph_to_bundle
        .keys()
        .filter(|h| !new.ph_to_bundle.contains_key(h))
        .count();

    let mut added_bundle_hashes: Vec<u64> = new
        .bhname_to_bundle
        .keys()
        .copied()
        .filter(|h| !old.bhname_to_bundle.contains_key(h))
        .collect();
    added_bundle_hashes.sort_unstable();
    let removed_bundle_hashes_count = old
        .bhname_to_bundle
        .keys()
        .filter(|h| !new.bhname_to_bundle.contains_key(h))
        .count();

    let added_asset_hashes_count = added_asset_hashes.len();
    let added_bundle_hashes_count = added_bundle_hashes.len();

    ResDatDiff {
        old_stats: old.stats(),
        new_stats: new.stats(),
        shared_blocks_count,
        added_blocks,
        removed_blocks,
        added_asset_hashes,
        added_bundle_hashes,
        added_asset_hashes_count,
        removed_asset_hashes_count,
        added_bundle_hashes_count,
        removed_bundle_hashes_count,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn build_synthetic_res_dat(stride: usize) -> Vec<u8> {
        let mut buf = Vec::new();
        // Header string: len 4 + "Res\0"
        buf.extend_from_slice(&3i32.to_le_bytes());
        buf.extend_from_slice(b"Res\x00"); // 8 bytes (aligned to 4)

        // 2 assets: ph 101 -> bundle 0, ph 202 -> bundle 1
        buf.extend_from_slice(&2i32.to_le_bytes());
        buf.extend_from_slice(&0u32.to_le_bytes());
        buf.extend_from_slice(&101u64.to_le_bytes());
        buf.extend_from_slice(&1u32.to_le_bytes());
        buf.extend_from_slice(&202u64.to_le_bytes());

        // 2 bundles:
        // bundle 0 -> block 0, bhname 1000, dep children [0..1] (= bundle 1)
        // bundle 1 -> block 1, bhname 2000, no deps
        buf.extend_from_slice(&2i32.to_le_bytes());
        for (bi, bhname, cs, ce) in [(0u32, 1000u64, 0u32, 1u32), (1u32, 2000u64, 0u32, 0u32)] {
            let mut rec = vec![0u8; stride];
            rec[0..4].copy_from_slice(&bi.to_le_bytes());
            rec[4..12].copy_from_slice(&bhname.to_le_bytes());
            rec[12..20].copy_from_slice(&0xABCDu64.to_le_bytes());
            rec[20..24].copy_from_slice(&0u32.to_le_bytes());
            rec[24..28].copy_from_slice(&cs.to_le_bytes());
            rec[28..32].copy_from_slice(&ce.to_le_bytes());
            buf.extend_from_slice(&rec);
        }

        // 2 blocks: 111.blk, 222.blk
        buf.extend_from_slice(&2i32.to_le_bytes());
        for bh in [111u64, 222u64] {
            buf.extend_from_slice(&bh.to_le_bytes());
            buf.push(0);
        }
        while buf.len() % 4 != 0 {
            buf.push(0);
        }

        // 1 child: bundle 1
        buf.extend_from_slice(&1i32.to_le_bytes());
        buf.extend_from_slice(&1u32.to_le_bytes());
        buf
    }

    #[test]
    fn parses_v34_36byte_and_v33_44byte_schemas_and_resolves_deps() {
        for stride in [36usize, 44usize] {
            let raw = build_synthetic_res_dat(stride);
            let res = NapResDat::parse(&raw).unwrap();
            assert_eq!(res.bundle_stride, stride);
            assert_eq!(res.n_assets, 2);
            assert_eq!(res.n_bundles, 2);
            assert_eq!(res.n_blocks, 2);
            assert_eq!(res.n_children, 1);

            assert_eq!(res.resolve_blks(&[101], &[], false), vec!["111.blk"]);
            assert_eq!(
                res.resolve_blks(&[101], &[], true),
                vec!["111.blk", "222.blk"]
            );
            assert_eq!(res.resolve_blks(&[], &[2000], true), vec!["222.blk"]);
        }
    }

    #[test]
    fn resolves_bounded_hops_and_returns_bundle_hashes() {
        let mut res = NapResDat::parse(&build_synthetic_res_dat(36)).unwrap();
        // Add chain: bundle 0 -> bundle 1 -> bundle 2 (block 333.blk)
        res.blocks.push("333.blk".to_string());
        res.n_blocks = 3;
        res.bundles.push(BundleRecord {
            block_idx: 2,
            bundle_hash_name: 3000,
            bundle_hash: 0x1234,
            offset: 0,
            children_start: 0,
            children_end: 0,
        });
        res.n_bundles = 3;
        res.children.push(2);
        res.n_children = res.children.len();
        res.bundles[1].children_start = 1;
        res.bundles[1].children_end = 2;

        assert_eq!(
            res.resolve_blks_and_bundles(&[101], &[], true, Some(0)),
            (vec!["111.blk".to_string()], vec![1000])
        );
        assert_eq!(
            res.resolve_blks_and_bundles(&[101], &[], true, Some(1)),
            (vec!["111.blk".to_string(), "222.blk".to_string()], vec![1000, 2000])
        );
        assert_eq!(
            res.resolve_blks_and_bundles(&[101], &[], true, Some(2)),
            (
                vec!["111.blk".to_string(), "222.blk".to_string(), "333.blk".to_string()],
                vec![1000, 2000, 3000]
            )
        );
        assert_eq!(
            res.resolve_blks_and_bundles(&[101], &[], true, None),
            (
                vec!["111.blk".to_string(), "222.blk".to_string(), "333.blk".to_string()],
                vec![1000, 2000, 3000]
            )
        );
    }

    #[test]
    fn diffs_two_synthetic_res_dat_manifests() {
        let old_res = NapResDat::parse(&build_synthetic_res_dat(36)).unwrap();
        let mut new_res = old_res.clone();
        new_res.blocks.push("333.blk".to_string());
        new_res.n_blocks = new_res.blocks.len();
        new_res.ph_to_bundle.insert(303, 1);
        new_res.ph_to_bundle.remove(&101);
        new_res.bhname_to_bundle.insert(3000, 1);

        let d = diff_res_dat(&old_res, &new_res);
        assert_eq!(d.shared_blocks_count, 2);
        assert_eq!(d.added_blocks, vec!["333.blk"]);
        assert!(d.removed_blocks.is_empty());
        assert_eq!(d.added_asset_hashes, vec![303]);
        assert_eq!(d.removed_asset_hashes_count, 1);
        assert_eq!(d.added_bundle_hashes, vec![3000]);
        assert_eq!(d.removed_bundle_hashes_count, 0);
    }
}
