//! Native AnimeStudio AssetsHelper CABMap (`Maps/ZZZ.bin`) writer and streaming retargeter (Phase 11D).
//!
//! Mirrors `openzenless/indexer.py` (`_read_csharp_str`, `_write_csharp_str`, `_write_cab_map_bin`,
//! and `_retarget_cab_map_base`) with zero-copy streaming retargeting and atomic file replacement.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, BufWriter, Read, Seek, SeekFrom, Write};
use std::path::Path;

use crate::{atomic_replace_file, OgError, Result};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CabMapEntry {
    pub cab_name: String,
    pub blk_rel: String,
    pub offset: i64,
    pub deps: Vec<String>,
}

/// Read a .NET `BinaryReader` 7-bit length-prefixed UTF-8 string from `buf[pos..]`.
pub fn read_csharp_str(buf: &[u8], mut pos: usize) -> Result<(String, usize)> {
    let mut ln: usize = 0;
    let mut shift: u32 = 0;
    loop {
        if pos >= buf.len() {
            return Err(OgError::InvalidFormat("Truncated C# 7-bit string length".into()));
        }
        let b = buf[pos];
        pos += 1;
        ln |= ((b & 0x7F) as usize) << shift;
        if (b & 0x80) == 0 {
            break;
        }
        shift += 7;
        if shift > 28 {
            return Err(OgError::InvalidFormat("Invalid C# 7-bit string length overflow".into()));
        }
    }
    let end = pos
        .checked_add(ln)
        .ok_or_else(|| OgError::InvalidFormat("C# string length overflow".into()))?;
    if end > buf.len() {
        return Err(OgError::InvalidFormat("Truncated C# string payload".into()));
    }
    let s = String::from_utf8_lossy(&buf[pos..end]).into_owned();
    Ok((s, end))
}

/// Write a .NET `BinaryWriter` 7-bit length-prefixed UTF-8 string.
pub fn write_csharp_str<W: Write>(w: &mut W, s: &str) -> Result<()> {
    let bytes = s.as_bytes();
    let mut n = bytes.len();
    let mut hdr = [0u8; 5];
    let mut hlen = 0usize;
    while n >= 0x80 {
        hdr[hlen] = ((n & 0x7F) | 0x80) as u8;
        hlen += 1;
        n >>= 7;
    }
    hdr[hlen] = n as u8;
    hlen += 1;
    w.write_all(&hdr[..hlen])?;
    if !bytes.is_empty() {
        w.write_all(bytes)?;
    }
    Ok(())
}

/// Write a `Maps/ZZZ.bin` CABMap atomically, sorting entries case-insensitively by `cab_name`.
pub fn write_cab_map_bin(
    entries: &mut [CabMapEntry],
    base_folder_win: &str,
    out_bin: &Path,
) -> Result<usize> {
    if let Some(par) = out_bin.parent() {
        if !par.as_os_str().is_empty() {
            fs::create_dir_all(par)?;
        }
    }
    entries.sort_by(|a, b| a.cab_name.to_lowercase().cmp(&b.cab_name.to_lowercase()));
    let tmp = out_bin.with_extension("bin.tmp");
    {
        let f = File::create(&tmp)?;
        let mut w = BufWriter::with_capacity(1 << 20, f);
        write_csharp_str(&mut w, base_folder_win)?;
        w.write_all(&(entries.len() as i32).to_le_bytes())?;
        for ent in entries.iter() {
            write_csharp_str(&mut w, &ent.cab_name)?;
            let rel_win = if ent.blk_rel.contains('/') {
                ent.blk_rel.replace('/', "\\")
            } else {
                ent.blk_rel.clone()
            };
            write_csharp_str(&mut w, &rel_win)?;
            w.write_all(&ent.offset.to_le_bytes())?;
            w.write_all(&(ent.deps.len() as i32).to_le_bytes())?;
            for dep in &ent.deps {
                write_csharp_str(&mut w, dep)?;
            }
        }
        w.flush()?;
    }
    atomic_replace_file(&tmp, out_bin)?;
    Ok(entries.len())
}

/// Parse tab-separated CABMap rows (`cab\tblk_rel\toffset\tdep1,dep2,...`) and write `out_bin`.
pub fn write_cab_map_from_tsv(
    tsv_path: &Path,
    base_folder_win: &str,
    out_bin: &Path,
) -> Result<usize> {
    let f = File::open(tsv_path)?;
    let r = BufReader::with_capacity(1 << 20, f);
    let mut entries = Vec::new();
    for line_res in r.lines() {
        let line = line_res?;
        if line.is_empty() {
            continue;
        }
        let mut cols = line.splitn(4, '\t');
        let cab_name = cols.next().unwrap_or("").to_string();
        if cab_name.is_empty() {
            continue;
        }
        let blk_rel = cols.next().unwrap_or("").to_string();
        let offset = cols
            .next()
            .unwrap_or("0")
            .trim()
            .parse::<i64>()
            .map_err(|e| OgError::InvalidFormat(format!("Invalid CABMap offset: {e}")))?;
        let deps = match cols.next() {
            Some(s) if !s.is_empty() => s.split(',').filter(|d| !d.is_empty()).map(str::to_string).collect(),
            _ => Vec::new(),
        };
        entries.push(CabMapEntry {
            cab_name,
            blk_rel,
            offset,
            deps,
        });
    }
    write_cab_map_bin(&mut entries, base_folder_win, out_bin)
}

/// Stream-retarget the leading `BaseFolder` string of `cab_bin` without buffering the whole file.
///
/// Returns `Ok(false)` when the current base already matches `target_base_win` (case-insensitive),
/// or `Ok(true)` after atomically replacing `cab_bin`.
pub fn retarget_cab_map_base(cab_bin: &Path, target_base_win: &str) -> Result<bool> {
    if !cab_bin.is_file() {
        return Err(OgError::InvalidFormat(format!(
            "CABMap file not found: {}",
            cab_bin.display()
        )));
    }
    let mut src = File::open(cab_bin)?;
    let mut head = vec![0u8; 8192];
    let n = src.read(&mut head)?;
    let (cur_base, after_pos) = read_csharp_str(&head[..n], 0)?;
    if cur_base.to_lowercase() == target_base_win.to_lowercase() {
        return Ok(false);
    }

    src.seek(SeekFrom::Start(after_pos as u64))?;
    let tmp = cab_bin.with_extension("bin.tmp");
    {
        let dst = File::create(&tmp)?;
        let mut w = BufWriter::with_capacity(1 << 20, dst);
        let mut r = BufReader::with_capacity(1 << 20, src);
        write_csharp_str(&mut w, target_base_win)?;
        io::copy(&mut r, &mut w)?;
        w.flush()?;
    }
    atomic_replace_file(&tmp, cab_bin)?;
    Ok(true)
}

/// Read an existing `Maps/ZZZ.bin` CABMap in one pass into `(base_win, {cab_low: (blk_rel, off, deps)})`.
pub fn read_cab_map_entries(
    bin_path: &Path,
) -> Result<(String, HashMap<String, (String, i64, Vec<String>)>)> {
    let raw = fs::read(bin_path)?;
    let (base_win, mut pos) = read_csharp_str(&raw, 0)?;
    if pos + 4 > raw.len() {
        return Err(OgError::InvalidFormat("Truncated CABMap entry count".into()));
    }
    let count = i32::from_le_bytes(raw[pos..pos + 4].try_into().unwrap()).max(0) as usize;
    pos += 4;
    let mut entries: HashMap<String, (String, i64, Vec<String>)> =
        HashMap::with_capacity(count.min(2_000_000));
    for _ in 0..count {
        let (cab, p1) = read_csharp_str(&raw, pos)?;
        let (blk_rel, p2) = read_csharp_str(&raw, p1)?;
        if p2 + 12 > raw.len() {
            return Err(OgError::InvalidFormat("Truncated CABMap offset/dep_cnt".into()));
        }
        let off = i64::from_le_bytes(raw[p2..p2 + 8].try_into().unwrap());
        let dep_cnt = i32::from_le_bytes(raw[p2 + 8..p2 + 12].try_into().unwrap()).max(0) as usize;
        pos = p2 + 12;
        let mut deps = Vec::with_capacity(dep_cnt.min(1024));
        for _ in 0..dep_cnt {
            let (d, p_next) = read_csharp_str(&raw, pos)?;
            pos = p_next;
            deps.push(d);
        }
        entries.insert(cab.to_lowercase(), (blk_rel, off, deps));
    }
    Ok((base_win, entries))
}

/// Walk transitive CAB dependencies via BFS and return sorted unique `.blk` filenames.
pub fn compute_transitive_dep_blks(
    seed_cabs: &[String],
    cab_to_blk: &HashMap<String, String>,
    cab_to_deps: &HashMap<String, Vec<String>>,
) -> Vec<String> {
    let mut visited: HashSet<String> = HashSet::new();
    let mut queue: Vec<String> = Vec::new();
    for c in seed_cabs {
        if !c.is_empty() {
            let cl = c.to_lowercase();
            if visited.insert(cl.clone()) {
                queue.push(cl);
            }
        }
    }
    while let Some(cab) = queue.pop() {
        if let Some(deps) = cab_to_deps.get(&cab) {
            for d in deps {
                if !d.is_empty() {
                    let dl = d.to_lowercase();
                    if visited.insert(dl.clone()) {
                        queue.push(dl);
                    }
                }
            }
        }
    }
    let out: BTreeSet<String> = visited
        .into_iter()
        .filter_map(|c| cab_to_blk.get(&c).cloned())
        .collect();
    out.into_iter().collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn csharp_str_roundtrip_and_cab_map_write_retarget() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("og_cab_map_{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        let long_s = "Z:\\".to_string() + &"a".repeat(300);
        let mut buf = Vec::new();
        write_csharp_str(&mut buf, &long_s).unwrap();
        let (decoded, pos) = read_csharp_str(&buf, 0).unwrap();
        assert_eq!(decoded, long_s);
        assert_eq!(pos, buf.len());

        let tsv = dir.join("entries.tsv");
        fs::write(
            &tsv,
            "CAB-zeta\tBlocks/1.blk\t128\tCAB-alpha,CAB-beta\nCAB-Alpha\tBlocks\\2.blk\t0\t\n",
        )
        .unwrap();
        let out_bin = dir.join("ZZZ.bin");
        assert_eq!(write_cab_map_from_tsv(&tsv, "C:\\Game\\Blocks", &out_bin).unwrap(), 2);

        let raw1 = fs::read(&out_bin).unwrap();
        let (b1, p) = read_csharp_str(&raw1, 0).unwrap();
        assert_eq!(b1, "C:\\Game\\Blocks");
        let count = i32::from_le_bytes(raw1[p..p + 4].try_into().unwrap());
        assert_eq!(count, 2);
        let (first_cab, p2) = read_csharp_str(&raw1, p + 4).unwrap();
        assert_eq!(first_cab, "CAB-Alpha");
        let (first_blk, _) = read_csharp_str(&raw1, p2).unwrap();
        assert_eq!(first_blk, "Blocks\\2.blk");

        // Same base (different case) -> no rewrite
        assert!(!retarget_cab_map_base(&out_bin, "c:\\game\\blocks").unwrap());
        // Different base -> rewrites header only; tail is byte-exact
        assert!(retarget_cab_map_base(&out_bin, "D:\\NewRoot\\StreamingAssets\\Blocks").unwrap());
        let raw2 = fs::read(&out_bin).unwrap();
        let (b2, p_new) = read_csharp_str(&raw2, 0).unwrap();
        assert_eq!(b2, "D:\\NewRoot\\StreamingAssets\\Blocks");
        assert_eq!(&raw1[p..], &raw2[p_new..]);

        let _ = fs::remove_dir_all(&dir);
    }
}
