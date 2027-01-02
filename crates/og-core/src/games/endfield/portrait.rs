//! Shared pure-Rust Arknights: Endfield portrait/sprite extractor with O(1) bundle lookup.

use std::collections::HashMap;
use std::path::Path;

use crate::games::endfield::bundle::load_endfield_workspace;
use crate::games::endfield::manifest::normalize_bundle_name;
use crate::games::endfield::vfs::VfsArchive;
use crate::texture::{
    crop_sprite_rgba, decode_texture_rgba_in_cab, write_png_rgba, DecodedImage, UnitySprite,
    UnityTexture2D,
};
use crate::Result;

/// Persistent opened Endfield VFS handle with an O(1) bundle-name index for fast repeated reads.
pub struct EndfieldVfsSession {
    pub archive: VfsArchive,
    bundle_index: HashMap<String, (usize, usize, usize)>,
}

impl EndfieldVfsSession {
    pub fn open(game_root: &Path) -> Result<Self> {
        let archive = VfsArchive::open(game_root)?;
        let mut bundle_index: HashMap<String, (usize, usize, usize)> = HashMap::new();
        for (bi, blk) in archive.blocks.iter().enumerate() {
            if !matches!(blk.block_type, 2 | 11) {
                continue;
            }
            for (ci, chk) in blk.chunks.iter().enumerate() {
                if !archive
                    .chunk_path(&blk.dir_name, &chk.chunk_file_name)
                    .is_file()
                {
                    continue;
                }
                for (fi, f) in chk.files.iter().enumerate() {
                    let norm = normalize_bundle_name(&f.file_name);
                    if !norm.ends_with(".ab") && !norm.ends_with(".bundle") {
                        continue;
                    }
                    bundle_index.entry(norm.clone()).or_insert((bi, ci, fi));
                    if let Some(base) = Path::new(&norm).file_name().and_then(|s| s.to_str()) {
                        bundle_index
                            .entry(base.to_string())
                            .or_insert((bi, ci, fi));
                    }
                }
            }
        }
        Ok(Self {
            archive,
            bundle_index,
        })
    }

    pub fn extract_portrait(
        &self,
        bundle_name: &str,
        portrait_name: Option<&str>,
        out_path: &Path,
    ) -> Result<bool> {
        let norm = normalize_bundle_name(bundle_name);
        let base = Path::new(&norm)
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or(&norm);
        let Some(&(bi, ci, fi)) = self
            .bundle_index
            .get(&norm)
            .or_else(|| self.bundle_index.get(base))
        else {
            return Ok(false);
        };
        let blk = &self.archive.blocks[bi];
        let chk = &blk.chunks[ci];
        let finfo = &chk.files[fi];
        let targets = [(blk.dir_name.as_str(), chk.chunk_file_name.as_str(), finfo)];
        extract_endfield_portrait_from_targets(&self.archive, &targets, portrait_name, out_path)
    }
}

fn portrait_match_rank(name: &str, needle: &str) -> u8 {
    let low = name.to_ascii_lowercase();
    if low == needle {
        3
    } else if low.contains(needle) || (!low.is_empty() && needle.contains(&low)) {
        2
    } else {
        0
    }
}

/// Extract the best matching Texture2D/Sprite portrait from a single bundle name in `archive`.
pub fn extract_endfield_portrait_from_vfs(
    archive: &VfsArchive,
    bundle_name: &str,
    portrait_name: Option<&str>,
    out_path: &Path,
) -> Result<bool> {
    let norm_want = normalize_bundle_name(bundle_name);
    let base_want = Path::new(&norm_want)
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or(&norm_want);

    let mut targets = Vec::new();
    'outer: for blk in &archive.blocks {
        if !matches!(blk.block_type, 2 | 11) {
            continue;
        }
        for chk in &blk.chunks {
            if !archive
                .chunk_path(&blk.dir_name, &chk.chunk_file_name)
                .is_file()
            {
                continue;
            }
            for f in &chk.files {
                let norm = normalize_bundle_name(&f.file_name);
                if !norm.ends_with(".ab") && !norm.ends_with(".bundle") {
                    continue;
                }
                let base = Path::new(&norm)
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or(&norm);
                if norm == norm_want || base == base_want {
                    targets.push((blk.dir_name.as_str(), chk.chunk_file_name.as_str(), f));
                    break 'outer;
                }
            }
        }
    }
    if targets.is_empty() {
        return Ok(false);
    }
    extract_endfield_portrait_from_targets(archive, &targets, portrait_name, out_path)
}

fn extract_endfield_portrait_from_targets(
    archive: &VfsArchive,
    targets: &[(&str, &str, &crate::games::endfield::vfs::VfsFileInfo)],
    portrait_name: Option<&str>,
    out_path: &Path,
) -> Result<bool> {
    let (ws, _, _) = load_endfield_workspace(archive, targets)?;
    let needle_owned = portrait_name
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty());
    let needle_ref = needle_owned.as_deref();

    let mut best_portrait: Option<(i64, DecodedImage)> = None;

    for (ci, cab) in ws.files.iter().enumerate() {
        for obj in &cab.sf.objects {
            match obj.class_id {
                28 => {
                    if let Ok(tex) = UnityTexture2D::parse(&cab.sf, &cab.raw, obj) {
                        let rank = needle_ref.map_or(0u8, |n| portrait_match_rank(&tex.name, n));
                        if needle_ref.is_some() && rank == 0 {
                            continue;
                        }
                        if let Ok(img) = decode_texture_rgba_in_cab(&tex, Some(&ws), Some(ci)) {
                            if img.width >= 32 && img.height >= 32 {
                                let area = i64::from(img.width) * i64::from(img.height);
                                let aspect = (img.width.max(img.height) as f64)
                                    / (img.width.min(img.height).max(1) as f64);
                                let area_score = if aspect <= 1.6 { area * 2 } else { area };
                                let score = i64::from(rank) * 1_000_000_000_000 + area_score;
                                if best_portrait.as_ref().is_none_or(|(s, _)| score > *s) {
                                    best_portrait = Some((score, img));
                                }
                            }
                        }
                    }
                }
                213 if needle_ref.is_some() => {
                    if let Ok(sp) = UnitySprite::parse(&cab.sf, &cab.raw, obj) {
                        let needle = needle_ref.unwrap_or("");
                        let rank = portrait_match_rank(&sp.name, needle);
                        if rank >= 2 {
                            if let Some((tci, tobj)) = ws.resolve_pptr(ci, sp.texture) {
                                let tcab = &ws.files[tci];
                                if let Ok(utex) = UnityTexture2D::parse(&tcab.sf, &tcab.raw, tobj) {
                                    if let Ok(img) =
                                        decode_texture_rgba_in_cab(&utex, Some(&ws), Some(tci))
                                    {
                                        let cropped = crop_sprite_rgba(&img, sp.rect);
                                        if cropped.width >= 32 && cropped.height >= 32 {
                                            let area = i64::from(cropped.width)
                                                * i64::from(cropped.height);
                                            let aspect = (cropped.width.max(cropped.height) as f64)
                                                / (cropped.width.min(cropped.height).max(1)
                                                    as f64);
                                            let area_score =
                                                if aspect <= 1.6 { area * 2 } else { area };
                                            let score = i64::from(rank) * 1_000_000_000_000
                                                + 500_000_000_000
                                                + area_score;
                                            if best_portrait
                                                .as_ref()
                                                .is_none_or(|(s, _)| score > *s)
                                            {
                                                best_portrait = Some((score, cropped));
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                _ => {}
            }
        }
    }

    if let Some((_, img)) = best_portrait {
        if let Some(parent) = out_path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent)?;
            }
        }
        write_png_rgba(&img, out_path)?;
        return Ok(true);
    }
    Ok(false)
}
