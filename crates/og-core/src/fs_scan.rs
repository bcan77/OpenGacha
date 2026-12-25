//! Parallel Rayon directory sizing and `.blk` priority discovery (Phase 17).
//!
//! Matches `openzenless/config.py::load_res_version_order`, `collect_ordered_blks_with_prio`,
//! `openzenless/storage.py::dir_size_bytes`, and `openzenless/adb_import.py::_measure_local_dir`.

use std::collections::HashMap;
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::time::UNIX_EPOCH;

use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::Result;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DirSizeStat {
    pub path: String,
    pub exists: bool,
    pub bytes: u64,
    pub files: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OrderedBlksResult {
    pub common_base: String,
    pub ordered: Vec<String>,
    pub prio_lookup: HashMap<String, (i64, f64)>,
}

fn dir_stat_recursive(path: &Path) -> (u64, u64) {
    let Ok(rd) = fs::read_dir(path) else {
        return (0, 0);
    };
    let entries: Vec<_> = rd.filter_map(|e| e.ok()).collect();
    entries
        .into_par_iter()
        .map(|entry| {
            let Ok(ft) = entry.file_type() else {
                return (0u64, 0u64);
            };
            if ft.is_symlink() {
                return (0u64, 0u64);
            }
            if ft.is_dir() {
                dir_stat_recursive(&entry.path())
            } else if ft.is_file() {
                let sz = entry.metadata().map(|m| m.len()).unwrap_or(0);
                (sz, 1u64)
            } else {
                (0u64, 0u64)
            }
        })
        .reduce(|| (0u64, 0u64), |a, b| (a.0 + b.0, a.1 + b.1))
}

/// Measure byte size and file count for multiple paths in parallel without following symlinks.
pub fn dir_stats_parallel(roots: &[PathBuf]) -> Vec<DirSizeStat> {
    roots
        .par_iter()
        .map(|p| {
            let Ok(meta) = fs::symlink_metadata(p) else {
                return DirSizeStat {
                    path: p.to_string_lossy().to_string(),
                    exists: false,
                    bytes: 0,
                    files: 0,
                };
            };
            if meta.is_file() {
                DirSizeStat {
                    path: p.to_string_lossy().to_string(),
                    exists: true,
                    bytes: meta.len(),
                    files: 1,
                }
            } else if meta.is_dir() {
                let (bytes, files) = dir_stat_recursive(p);
                DirSizeStat {
                    path: p.to_string_lossy().to_string(),
                    exists: true,
                    bytes,
                    files,
                }
            } else {
                DirSizeStat {
                    path: p.to_string_lossy().to_string(),
                    exists: p.exists(),
                    bytes: 0,
                    files: 0,
                }
            }
        })
        .collect()
}

/// Parse `res_version_persist` / `data_version_persist` into `{blk_rel_or_name: priority_index}`.
pub fn parse_res_version_order(files_root: &Path) -> HashMap<String, i64> {
    let mut cands = Vec::new();
    for name in ["res_version_persist", "data_version_persist"] {
        let mut places = vec![files_root.join(name)];
        if let Some(parent) = files_root.parent() {
            places.push(parent.join(name));
            places.push(parent.join("Persistent").join(name));
        }
        for cand in places {
            if cand.is_file() {
                cands.push(cand);
            }
        }
    }

    let mut order: HashMap<String, i64> = HashMap::new();
    let mut idx: i64 = 0;
    for cand in cands {
        let Ok(raw) = fs::read(&cand) else {
            continue;
        };
        let text = String::from_utf8_lossy(&raw);
        let Ok(Value::Object(root)) = serde_json::from_str::<Value>(&text) else {
            continue;
        };
        let Some(Value::Array(entries)) = root.get("files") else {
            continue;
        };
        for item in entries {
            let Some(obj) = item.as_object() else {
                continue;
            };
            let remote = obj
                .get("remoteName")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .replace('\\', "/");
            if !remote.to_lowercase().ends_with(".blk") {
                continue;
            }
            let rel = if let Some((_, tail)) = remote.split_once("Blocks/") {
                tail
            } else {
                remote.trim_start_matches('/')
            };
            let base = Path::new(rel)
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or(rel);
            order.entry(rel.to_string()).or_insert(idx);
            order.entry(base.to_string()).or_insert(idx);
            idx += 1;
        }
    }
    order
}

fn collect_blks_recursive(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(rd) = fs::read_dir(dir) else {
        return;
    };
    let mut subdirs = Vec::new();
    for entry in rd.filter_map(|e| e.ok()) {
        let path = entry.path();
        let Ok(ft) = entry.file_type() else {
            continue;
        };
        if ft.is_dir() {
            subdirs.push(path);
        } else if ft.is_file()
            && path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("blk"))
                .unwrap_or(false)
        {
            out.push(path);
        }
    }
    for sub in subdirs {
        collect_blks_recursive(&sub, out);
    }
}

fn common_ancestor(paths: &[PathBuf]) -> Option<PathBuf> {
    if paths.is_empty() {
        return None;
    }
    let comps: Vec<Vec<Component<'_>>> = paths.iter().map(|p| p.components().collect()).collect();
    let min_len = comps.iter().map(|c| c.len()).min()?;
    let mut out = PathBuf::new();
    for i in 0..min_len {
        let first = &comps[0][i];
        if comps.iter().all(|c| &c[i] == first) {
            out.push(first.as_os_str());
        } else {
            break;
        }
    }
    if out.as_os_str().is_empty() { None } else { Some(out) }
}

#[inline]
fn to_posix_rel(path: &Path, base: &Path) -> Option<String> {
    let rel = path.strip_prefix(base).ok()?;
    let parts: Vec<String> = rel
        .components()
        .map(|c| c.as_os_str().to_string_lossy().to_string())
        .collect();
    Some(parts.join("/"))
}

/// Collect ordered unique `.blk` paths across `blk_dirs`, matching `config.py::collect_ordered_blks_with_prio`.
pub fn collect_ordered_blks_with_prio(
    game_root: &Path,
    files_root: &Path,
    blk_dirs: &[PathBuf],
) -> Result<OrderedBlksResult> {
    let order_map = parse_res_version_order(files_root);
    let resolved_dirs: Vec<PathBuf> = blk_dirs
        .iter()
        .map(|d| fs::canonicalize(d).unwrap_or_else(|_| d.clone()))
        .collect();
    let common_base = if resolved_dirs.len() > 1 {
        common_ancestor(&resolved_dirs)
            .unwrap_or_else(|| fs::canonicalize(game_root).unwrap_or_else(|_| game_root.to_path_buf()))
    } else if let Some(first) = resolved_dirs.first() {
        first
            .parent()
            .map(Path::to_path_buf)
            .unwrap_or_else(|| fs::canonicalize(files_root).unwrap_or_else(|_| files_root.to_path_buf()))
    } else {
        fs::canonicalize(files_root).unwrap_or_else(|_| files_root.to_path_buf())
    };

    // Walk blk_dirs in parallel.
    let found_per_dir: Vec<(PathBuf, Vec<PathBuf>)> = blk_dirs
        .par_iter()
        .map(|bdir| {
            let mut list = Vec::new();
            collect_blks_recursive(bdir, &mut list);
            (bdir.clone(), list)
        })
        .collect();

    let all_items: Vec<(PathBuf, PathBuf)> = found_per_dir
        .into_iter()
        .flat_map(|(bdir, files)| files.into_iter().map(move |p| (bdir.clone(), p)))
        .collect();

    // Stat & compute keys in parallel.
    let records: Vec<(String, i64, f64, PathBuf, String)> = all_items
        .into_par_iter()
        .map(|(bdir, p)| {
            let fname = p
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("")
                .to_string();
            let rel_in_blocks = to_posix_rel(&p, &bdir).unwrap_or_else(|| fname.clone());
            let resolved_p = fs::canonicalize(&p).unwrap_or_else(|_| p.clone());
            let rel_common = to_posix_rel(&resolved_p, &common_base).unwrap_or_else(|| rel_in_blocks.clone());
            let prio = order_map
                .get(&rel_in_blocks)
                .copied()
                .or_else(|| order_map.get(&fname).copied())
                .unwrap_or(999_999);
            let mt = fs::metadata(&p)
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0);
            (rel_common, prio, -mt, p, fname)
        })
        .collect();

    let mut by_rel: HashMap<String, (i64, f64, PathBuf, String)> = HashMap::new();
    for (rel_common, prio, neg_mt, p, fname) in records {
        match by_rel.get(&rel_common) {
            None => {
                by_rel.insert(rel_common, (prio, neg_mt, p, fname));
            }
            Some((prev_p, prev_mt, _, _)) => {
                if (prio, neg_mt) < (*prev_p, *prev_mt) {
                    by_rel.insert(rel_common, (prio, neg_mt, p, fname));
                }
            }
        }
    }

    let mut items: Vec<(String, i64, f64, PathBuf, String)> = by_rel
        .into_iter()
        .map(|(rc, (prio, neg_mt, p, fname))| (rc, prio, neg_mt, p, fname))
        .collect();
    items.sort_by(|a, b| {
        a.1.cmp(&b.1)
            .then_with(|| a.2.total_cmp(&b.2))
            .then_with(|| a.0.cmp(&b.0))
    });

    let mut ordered = Vec::with_capacity(items.len());
    let mut prio_lookup = HashMap::with_capacity(items.len() * 2);
    for (rel_common, prio, neg_mt, p, fname) in items {
        ordered.push(p.to_string_lossy().to_string());
        let pv = (prio, neg_mt);
        prio_lookup.entry(rel_common.clone()).or_insert(pv);
        prio_lookup.entry(fname).or_insert(pv);
        if let Some((_, tail)) = rel_common.split_once("/Blocks/") {
            prio_lookup.entry(format!("Blocks/{tail}")).or_insert(pv);
        } else if rel_common.starts_with("Blocks/") {
            prio_lookup.entry(rel_common).or_insert(pv);
        }
    }

    Ok(OrderedBlksResult {
        common_base: common_base.to_string_lossy().to_string(),
        ordered,
        prio_lookup,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn scans_dir_sizes_and_orders_blks_by_res_version() {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_fs_scan_test_{nanos}"));
        let bdir = tmp.join("Blocks");
        fs::create_dir_all(bdir.join("Data")).unwrap();
        fs::write(bdir.join("200.blk"), b"abcd").unwrap();
        fs::write(bdir.join("Data").join("100.blk"), b"123456").unwrap();
        fs::write(
            tmp.join("res_version_persist"),
            r#"{"files":[{"remoteName":"Blocks/Data/100.blk"},{"remoteName":"Blocks/200.blk"}]}"#,
        )
        .unwrap();

        let stats = dir_stats_parallel(&[bdir.clone()]);
        assert_eq!(stats.len(), 1);
        assert!(stats[0].exists);
        assert_eq!(stats[0].files, 2);
        assert_eq!(stats[0].bytes, 10);

        let ord = collect_ordered_blks_with_prio(&tmp, &tmp, &[bdir]).unwrap();
        assert_eq!(ord.ordered.len(), 2);
        assert!(ord.ordered[0].ends_with("100.blk"));
        assert!(ord.ordered[1].ends_with("200.blk"));
        assert_eq!(ord.prio_lookup.get("100.blk").map(|x| x.0), Some(0));
        assert_eq!(ord.prio_lookup.get("200.blk").map(|x| x.0), Some(1));

        let _ = fs::remove_dir_all(&tmp);
    }
}
