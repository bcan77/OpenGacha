//! Arknights: Endfield CLI subcommands (split from `main.rs`).

use super::*;

pub(crate) fn cmd_endfield_cdn(args: &[String]) -> Result<()> {
    use og_core::games::endfield::cdn::{sync_endfield_cdn, EndfieldCdnOptions};
    let mut out_dir: Option<PathBuf> = None;
    let mut platform = "android".to_string();
    let mut region = "os".to_string();
    let mut profile = "core".to_string();
    let mut only_types: Option<Vec<u8>> = None;
    let mut jobs: usize = 8;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--platform" => platform = require_arg(args, &mut i, "--platform")?.to_string(),
            "--region" => region = require_arg(args, &mut i, "--region")?.to_string(),
            "--profile" => profile = require_arg(args, &mut i, "--profile")?.to_string(),
            "--types" => {
                let raw = require_arg(args, &mut i, "--types")?;
                let mut parsed = Vec::new();
                for part in raw.split(',') {
                    let t = part.trim();
                    if !t.is_empty() {
                        parsed.push(t.parse::<u8>().map_err(|e| {
                            OzError::InvalidFormat(format!("Invalid --types byte '{t}': {e}"))
                        })?);
                    }
                }
                only_types = Some(parsed);
            }
            "--jobs" => {
                jobs = require_arg(args, &mut i, "--jobs")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --jobs: {e}")))?;
            }
            "--json" => as_json = true,
            other => return Err(OzError::InvalidFormat(format!("Unknown endfield-cdn option: {other}"))),
        }
        i += 1;
    }
    let Some(out_dir) = out_dir else {
        return Err(OzError::InvalidFormat("Usage: endfield-cdn --out <dir> [--platform android|windows|ios] [--region os|cn] [--profile manifests|core|full] [--types <csv>] [--jobs <N>] [--json]".into()));
    };
    let summary = sync_endfield_cdn(&EndfieldCdnOptions {
        out_dir,
        platform,
        region,
        profile,
        only_types,
        jobs,
    })?;
    if as_json {
        println!("{}", serde_json::to_string_pretty(&summary)?);
    } else {
        println!(
            "Endfield {} ({}/{}, profile={}): total={} downloaded={} skipped={} failed={} ({:.2} GiB / {:.2} GiB)",
            summary.version,
            summary.platform,
            summary.region,
            summary.profile,
            summary.total_files,
            summary.downloaded,
            summary.skipped,
            summary.failed,
            summary.bytes_downloaded as f64 / (1024.0 * 1024.0 * 1024.0),
            summary.bytes_total as f64 / (1024.0 * 1024.0 * 1024.0),
        );
    }
    Ok(())
}

pub(crate) fn cmd_endfield_vfs(args: &[String]) -> Result<()> {
    use og_core::games::endfield::crypto::process_lua_bytes;
    use og_core::games::endfield::vfs::{block_type_name, VfsArchive};
    let mut root: Option<PathBuf> = None;
    let mut list_mode = false;
    let mut filter: Option<String> = None;
    let mut limit: usize = 50;
    let mut extract_sub: Option<String> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut decrypt_lua = false;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
            "--list" => list_mode = true,
            "--filter" => filter = Some(require_arg(args, &mut i, "--filter")?.to_ascii_lowercase()),
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--extract" => extract_sub = Some(require_arg(args, &mut i, "--extract")?.to_ascii_lowercase()),
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--decrypt-lua" => decrypt_lua = true,
            "--json" => as_json = true,
            other => return Err(OzError::InvalidFormat(format!("Unknown endfield-vfs option: {other}"))),
        }
        i += 1;
    }
    let Some(root) = root else {
        return Err(OzError::InvalidFormat("Usage: endfield-vfs --root <dir> [--list] [--filter <substr>] [--limit <N>] [--extract <substr> --out <dir>] [--decrypt-lua] [--json]".into()));
    };
    let arch = VfsArchive::open(&root)?;
    if let Some(sub) = extract_sub {
        let Some(out_dir) = out_dir else {
            return Err(OzError::InvalidFormat("--extract requires --out <dir>".into()));
        };
        let mut extracted = 0usize;
        let mut bytes_out = 0u64;
        for blk in &arch.blocks {
            for chk in &blk.chunks {
                if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                    continue;
                }
                for f in &chk.files {
                    if !f.file_name.to_ascii_lowercase().contains(&sub) {
                        continue;
                    }
                    let mut data = arch.extract_file_bytes(&blk.dir_name, &chk.chunk_file_name, f)?;
                    if decrypt_lua && f.file_name.to_ascii_lowercase().ends_with(".lua") {
                        data = process_lua_bytes(&data)?;
                    }
                    let rel = f.file_name.replace('\\', "/");
                    let dest = out_dir.join(rel.trim_start_matches('/'));
                    if let Some(p) = dest.parent() {
                        fs::create_dir_all(p)?;
                    }
                    fs::write(&dest, &data)?;
                    bytes_out += data.len() as u64;
                    extracted += 1;
                    if limit > 0 && extracted >= limit {
                        break;
                    }
                }
                if limit > 0 && extracted >= limit {
                    break;
                }
            }
            if limit > 0 && extracted >= limit {
                break;
            }
        }
        println!("{}", json!({ "extracted": extracted, "bytes": bytes_out, "out_dir": out_dir.display().to_string() }));
        return Ok(());
    }

    let mut summary_blocks = Vec::new();
    let mut total_chunks = 0usize;
    let mut total_files = 0usize;
    let mut sample_files: Vec<serde_json::Value> = Vec::new();
    for blk in &arch.blocks {
        let present_chunks = blk
            .chunks
            .iter()
            .filter(|c| arch.chunk_path(&blk.dir_name, &c.chunk_file_name).is_file())
            .count();
        let file_cnt: usize = blk.chunks.iter().map(|c| c.files.len()).sum();
        total_chunks += blk.chunks.len();
        total_files += file_cnt;
        summary_blocks.push(json!({
            "dir": blk.dir_name,
            "type": blk.block_type,
            "name": block_type_name(blk.block_type),
            "code_version": blk.code_version,
            "version": blk.version,
            "chunks": blk.chunks.len(),
            "chunks_present": present_chunks,
            "files": file_cnt,
            "bytes": blk.group_chunks_length,
        }));
        if list_mode && sample_files.len() < limit {
            for chk in &blk.chunks {
                for f in &chk.files {
                    if let Some(ref flt) = filter {
                        if !f.file_name.to_ascii_lowercase().contains(flt) {
                            continue;
                        }
                    }
                    sample_files.push(json!({
                        "dir": blk.dir_name,
                        "type": blk.block_type,
                        "chunk": chk.chunk_file_name,
                        "file": f.file_name,
                        "size": f.length,
                        "encrypted": f.use_encrypt,
                    }));
                    if sample_files.len() >= limit {
                        break;
                    }
                }
                if sample_files.len() >= limit {
                    break;
                }
            }
        }
    }
    if as_json {
        println!(
            "{}",
            serde_json::to_string_pretty(&json!({
                "vfs_root": arch.vfs_root.display().to_string(),
                "block_manifests": arch.blocks.len(),
                "total_chunks": total_chunks,
                "total_files": total_files,
                "blocks": summary_blocks,
                "sample_files": sample_files,
            }))?
        );
    } else {
        println!(
            "VFS root: {} ({} .blc manifests, {total_chunks} chunks, {total_files} files)",
            arch.vfs_root.display(),
            arch.blocks.len()
        );
        for b in &summary_blocks {
            println!(
                "  type={:3} {:20} dir={} codeVer={} ver={} chunks={}/{} files={} size={:.2} MiB",
                b["type"].as_u64().unwrap_or(0),
                b["name"].as_str().unwrap_or("?"),
                b["dir"].as_str().unwrap_or(""),
                b["code_version"].as_i64().unwrap_or(0),
                b["version"].as_i64().unwrap_or(0),
                b["chunks_present"].as_u64().unwrap_or(0),
                b["chunks"].as_u64().unwrap_or(0),
                b["files"].as_u64().unwrap_or(0),
                b["bytes"].as_u64().unwrap_or(0) as f64 / (1024.0 * 1024.0),
            );
        }
        if !sample_files.is_empty() {
            println!("Sample files ({}):", sample_files.len());
            for sf in &sample_files {
                println!(
                    "  [{}] {} ({} B, enc={})",
                    sf["dir"].as_str().unwrap_or(""),
                    sf["file"].as_str().unwrap_or(""),
                    sf["size"].as_u64().unwrap_or(0),
                    sf["encrypted"].as_bool().unwrap_or(false),
                );
            }
        }
    }
    Ok(())
}

pub(crate) fn cmd_endfield_probe(args: &[String]) -> Result<()> {
    use og_core::games::endfield::vfs::VfsArchive;
    let mut root: Option<PathBuf> = None;
    let mut limit: usize = 15;
    let mut block_type: Option<u8> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--block-type" => {
                block_type = Some(
                    require_arg(args, &mut i, "--block-type")?
                        .parse::<u8>()
                        .map_err(|e| OzError::InvalidFormat(format!("Invalid --block-type: {e}")))?,
                );
            }
            "--json" => as_json = true,
            other => return Err(OzError::InvalidFormat(format!("Unknown endfield-probe option: {other}"))),
        }
        i += 1;
    }
    let Some(root) = root else {
        return Err(OzError::InvalidFormat("Usage: endfield-probe --root <dir> [--limit <N>] [--block-type <u8>] [--json]".into()));
    };
    let arch = VfsArchive::open(&root)?;
    let mut bundles_ok = 0usize;
    let mut bundles_err = 0usize;
    let mut sf_ok = 0usize;
    let mut sf_err = 0usize;
    let mut total_objects = 0usize;
    let mut unity_versions: BTreeMap<String, usize> = BTreeMap::new();
    let mut class_counts: BTreeMap<String, usize> = BTreeMap::new();
    let mut errors: Vec<String> = Vec::new();
    let mut probed = 0usize;

    for blk in &arch.blocks {
        if let Some(bt) = block_type {
            if blk.block_type != bt {
                continue;
            }
        } else if !matches!(blk.block_type, 2 | 11) {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                let fl = f.file_name.to_ascii_lowercase();
                if !fl.ends_with(".ab") && !fl.ends_with(".bundle") {
                    continue;
                }
                if probed >= limit {
                    break;
                }
                probed += 1;
                let raw = match arch.extract_file_bytes(&blk.dir_name, &chk.chunk_file_name, f) {
                    Ok(b) => b,
                    Err(e) => {
                        bundles_err += 1;
                        if errors.len() < 10 {
                            errors.push(format!("{}: extract failed: {e}", f.file_name));
                        }
                        continue;
                    }
                };
                match parse_any_bundle(&raw, GameProfile::ArknightsEndfield) {
                    Ok(containers) => {
                        bundles_ok += 1;
                        for bc in containers {
                            for entry in bc.files {
                                if entry.path.ends_with(".resS") || entry.path.ends_with(".resource") {
                                    continue;
                                }
                                match SerializedFile::parse_with_profile(
                                    &entry.data,
                                    GameProfile::ArknightsEndfield,
                                ) {
                                    Ok(sf) => {
                                        sf_ok += 1;
                                        *unity_versions.entry(sf.unity_version.clone()).or_insert(0) += 1;
                                        total_objects += sf.objects.len();
                                        for obj in &sf.objects {
                                            let cname = class_id_name(obj.class_id).to_string();
                                            *class_counts.entry(cname).or_insert(0) += 1;
                                        }
                                    }
                                    Err(e) => {
                                        sf_err += 1;
                                        if errors.len() < 10 {
                                            errors.push(format!("{}::{}: {e}", f.file_name, entry.path));
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Err(e) => {
                        bundles_err += 1;
                        let head: String = raw.iter().take(16).map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(" ");
                        if errors.len() < 10 {
                            errors.push(format!("{} ({} B, head=[{head}]): {e}", f.file_name, raw.len()));
                        }
                    }
                }
            }
            if probed >= limit {
                break;
            }
        }
        if probed >= limit {
            break;
        }
    }

    let mut top_classes: Vec<(String, usize)> = class_counts.into_iter().collect();
    top_classes.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
    top_classes.truncate(20);
    let doc = json!({
        "probed": probed,
        "bundles_ok": bundles_ok,
        "bundles_err": bundles_err,
        "serialized_files_ok": sf_ok,
        "serialized_files_err": sf_err,
        "total_objects": total_objects,
        "unity_versions": unity_versions,
        "top_classes": top_classes,
        "sample_errors": errors,
    });
    if as_json {
        println!("{}", serde_json::to_string_pretty(&doc)?);
    } else {
        println!(
            "Probed {probed} Endfield bundle(s): bundles={bundles_ok} ok / {bundles_err} err, serialized_files={sf_ok} ok / {sf_err} err, objects={total_objects}"
        );
        println!("Unity versions: {unity_versions:?}");
        println!("Top classes: {:?}", &top_classes[..top_classes.len().min(12)]);
        for e in &errors {
            println!("  ERR: {e}");
        }
    }
    Ok(())
}

pub(crate) fn cmd_endfield_manifest(args: &[String]) -> Result<()> {
    use og_core::games::endfield::manifest::EndfieldManifest;
    use og_core::games::endfield::vfs::VfsArchive;
    let mut root: Option<PathBuf> = None;
    let mut filter: Option<String> = None;
    let mut stats_only = false;
    let mut out_path: Option<PathBuf> = None;
    let mut limit: usize = 50;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
            "--filter" => filter = Some(require_arg(args, &mut i, "--filter")?.to_string()),
            "--stats" => stats_only = true,
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--json" => as_json = true,
            other => {
                return Err(OzError::InvalidFormat(format!(
                    "Unknown endfield-manifest option: {other}"
                )));
            }
        }
        i += 1;
    }
    let Some(root) = root else {
        return Err(OzError::InvalidFormat(
            "Usage: endfield-manifest --root <dir> [--filter <substr>] [--stats] [--out <catalog.json>] [--limit <N>] [--json]".into(),
        ));
    };
    let arch = VfsArchive::open(&root)?;
    let manifest = EndfieldManifest::from_vfs(&arch)?;
    let stats = manifest.stats();
    let matches = if let Some(ref q) = filter {
        manifest.search_bundles(q)
    } else if !stats_only || out_path.is_some() {
        manifest.search_bundles("")
    } else {
        Vec::new()
    };

    if let Some(ref op) = out_path {
        if let Some(parent) = op.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)?;
            }
        }
        let mut catalog: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for (bname, paths) in &matches {
            catalog.insert(bname.clone(), paths.clone());
        }
        let payload = json!({
            "stats": &stats,
            "bundles": catalog,
        });
        fs::write(op, serde_json::to_vec_pretty(&payload)?)?;
    }

    let sample: Vec<serde_json::Value> = matches
        .iter()
        .take(limit)
        .map(|(b, paths)| {
            let preview: Vec<&String> = paths.iter().take(5).collect();
            json!({ "bundle": b, "asset_count": paths.len(), "sample_paths": preview })
        })
        .collect();

    if as_json {
        println!(
            "{}",
            serde_json::to_string_pretty(&json!({
                "stats": stats,
                "matched_bundles": matches.len(),
                "sample": sample,
                "wrote": out_path.as_ref().map(|p| p.display().to_string()),
            }))?
        );
    } else {
        println!(
            "BundleManifest v{}: {} bundles ({} with assets), {} asset paths, {} dep edges",
            stats.version_tag,
            stats.bundle_count,
            stats.bundles_with_assets,
            stats.asset_path_count,
            stats.bundle_dep_edges
        );
        println!("Categories: {:?}", stats.categories);
        if !stats_only && !sample.is_empty() {
            println!("Matched bundles: {} (showing {})", matches.len(), sample.len());
            for row in &sample {
                println!(
                    "  {} ({} assets) {:?}",
                    row["bundle"].as_str().unwrap_or(""),
                    row["asset_count"].as_u64().unwrap_or(0),
                    row["sample_paths"]
                );
            }
        }
        if let Some(ref op) = out_path {
            println!("Wrote catalog: {}", op.display());
        }
    }
    Ok(())
}

pub(crate) fn cmd_endfield_table(args: &[String]) -> Result<()> {
    use og_core::games::endfield::sparkbuffer::parse_spark_buffer;
    use og_core::games::endfield::vfs::VfsArchive;
    let mut root: Option<PathBuf> = None;
    let mut list_only = false;
    let mut filter: Option<String> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut limit: Option<usize> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
            "--list" => list_only = true,
            "--filter" => filter = Some(require_arg(args, &mut i, "--filter")?.to_ascii_lowercase()),
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--limit" => {
                limit = Some(
                    require_arg(args, &mut i, "--limit")?
                        .parse::<usize>()
                        .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?,
                );
            }
            "--json" => as_json = true,
            other => {
                return Err(OzError::InvalidFormat(format!(
                    "Unknown endfield-table option: {other}"
                )));
            }
        }
        i += 1;
    }
    let Some(root) = root else {
        return Err(OzError::InvalidFormat(
            "Usage: endfield-table --root <dir> [--list] [--filter <substr>] [--out <dir>] [--limit <N>] [--json]".into(),
        ));
    };
    let arch = VfsArchive::open(&root)?;
    let mut targets = Vec::new();
    for blk in &arch.blocks {
        if blk.block_type != 18 {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                let low = f.file_name.to_ascii_lowercase();
                if !low.ends_with(".bytes") {
                    continue;
                }
                if let Some(ref q) = filter {
                    if !low.contains(q) {
                        continue;
                    }
                }
                targets.push((blk.dir_name.as_str(), chk.chunk_file_name.as_str(), f));
                if let Some(max) = limit {
                    if targets.len() >= max {
                        break;
                    }
                }
            }
            if let Some(max) = limit {
                if targets.len() >= max {
                    break;
                }
            }
        }
    }

    if list_only {
        let names: Vec<&str> = targets.iter().map(|(_, _, f)| f.file_name.as_str()).collect();
        if as_json {
            println!("{}", serde_json::to_string_pretty(&json!({ "count": names.len(), "files": names }))?);
        } else {
            println!("Found {} SparkBuffer .bytes table(s)", names.len());
            for n in names {
                println!("  {n}");
            }
        }
        return Ok(());
    }

    if let Some(ref od) = out_dir {
        fs::create_dir_all(od)?;
    }

    let ok = AtomicUsize::new(0);
    let err = AtomicUsize::new(0);
    let done = AtomicUsize::new(0);
    let total_tables = targets.len();
    let table_step = (total_tables / 10).max(50);
    let results: Vec<(String, Option<String>, Option<String>)> = targets
        .par_iter()
        .map(|(dir_name, chk_name, info)| {
            let raw = match arch.extract_file_bytes(dir_name, chk_name, info) {
                Ok(b) => b,
                Err(e) => {
                    err.fetch_add(1, Ordering::Relaxed);
                    let d = done.fetch_add(1, Ordering::Relaxed) + 1;
                    if !as_json && total_tables > 1 && (d % table_step == 0 || d == total_tables) {
                        println!(
                            "[{d}/{total_tables}] Decoded SparkBuffer tables (ok so far: {}/{total_tables})",
                            ok.load(Ordering::Relaxed)
                        );
                    }
                    return (info.file_name.clone(), None, Some(format!("extract: {e}")));
                }
            };
            let res = match parse_spark_buffer(&raw) {
                Ok(tbl) => {
                    if let Some(ref od) = out_dir {
                        let stem = Path::new(&info.file_name)
                            .file_stem()
                            .and_then(|s| s.to_str())
                            .unwrap_or("table");
                        let dest = od.join(format!("{}.json", sanitize_asset_filename(stem, "table")));
                        if let Ok(js) = serde_json::to_vec_pretty(&tbl.data) {
                            let _ = fs::write(dest, js);
                        }
                    }
                    ok.fetch_add(1, Ordering::Relaxed);
                    (info.file_name.clone(), Some(tbl.name), None)
                }
                Err(e) => {
                    err.fetch_add(1, Ordering::Relaxed);
                    (info.file_name.clone(), None, Some(e.to_string()))
                }
            };
            let d = done.fetch_add(1, Ordering::Relaxed) + 1;
            if !as_json && total_tables > 1 && (d % table_step == 0 || d == total_tables) {
                println!(
                    "[{d}/{total_tables}] Decoded SparkBuffer tables (ok so far: {}/{total_tables})",
                    ok.load(Ordering::Relaxed)
                );
            }
            res
        })
        .collect();

    let sample_errors: Vec<String> = results
        .iter()
        .filter_map(|(f, _, e)| e.as_ref().map(|msg| format!("{f}: {msg}")))
        .take(15)
        .collect();
    let sample_ok: Vec<serde_json::Value> = results
        .iter()
        .filter_map(|(f, n, _)| n.as_ref().map(|rn| json!({ "file": f, "root": rn })))
        .take(10)
        .collect();
    let doc = json!({
        "total": targets.len(),
        "decoded_ok": ok.load(Ordering::Relaxed),
        "failed": err.load(Ordering::Relaxed),
        "sample_ok": sample_ok,
        "sample_errors": sample_errors,
        "out_dir": out_dir.as_ref().map(|p| p.display().to_string()),
    });
    if as_json {
        println!("{}", serde_json::to_string_pretty(&doc)?);
    } else {
        println!(
            "SparkBuffer tables: {} ok / {} failed (total={})",
            doc["decoded_ok"], doc["failed"], doc["total"]
        );
        for e in &sample_errors {
            println!("  ERR: {e}");
        }
    }
    Ok(())
}

pub(crate) fn cmd_endfield_audio(args: &[String]) -> Result<()> {
    use og_core::games::endfield::audio::{extract_akpk_to_dir, AkpkPackage};
    use og_core::games::endfield::vfs::VfsArchive;
    let mut root: Option<PathBuf> = None;
    let mut list_only = false;
    let mut filter: Option<String> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut decode_wav = false;
    let mut limit: Option<usize> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
            "--list" => list_only = true,
            "--filter" => filter = Some(require_arg(args, &mut i, "--filter")?.to_ascii_lowercase()),
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--wav" => decode_wav = true,
            "--limit" => {
                limit = Some(
                    require_arg(args, &mut i, "--limit")?
                        .parse::<usize>()
                        .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?,
                );
            }
            "--json" => as_json = true,
            other => {
                return Err(OzError::InvalidFormat(format!(
                    "Unknown endfield-audio option: {other}"
                )));
            }
        }
        i += 1;
    }
    let Some(root) = root else {
        return Err(OzError::InvalidFormat(
            "Usage: endfield-audio --root <dir> [--list] [--filter <substr>] [--out <dir>] [--wav] [--limit <N>] [--json]".into(),
        ));
    };
    let arch = VfsArchive::open(&root)?;
    let mut pcks = Vec::new();
    for blk in &arch.blocks {
        if !matches!(blk.block_type, 1 | 9 | 12 | 21 | 101 | 102 | 103 | 104) {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                let low = f.file_name.to_ascii_lowercase();
                if !low.ends_with(".pck") {
                    continue;
                }
                if let Some(ref q) = filter {
                    if !low.contains(q) {
                        continue;
                    }
                }
                pcks.push((blk.dir_name.as_str(), chk.chunk_file_name.as_str(), f));
            }
        }
    }

    if list_only || out_dir.is_none() {
        let mut items = Vec::new();
        for (dir_name, chk_name, info) in pcks.iter().take(limit.unwrap_or(50)) {
            let entry = match arch.extract_file_bytes(dir_name, chk_name, info) {
                Ok(raw) => match AkpkPackage::parse(raw) {
                    Ok(pkg) => json!({
                        "file": info.file_name,
                        "encrypted": pkg.was_encrypted,
                        "bnks": pkg.bnk_count,
                        "entries": pkg.entries.len(),
                        "languages": pkg.languages,
                    }),
                    Err(e) => json!({ "file": info.file_name, "error": e.to_string() }),
                },
                Err(e) => json!({ "file": info.file_name, "error": e.to_string() }),
            };
            items.push(entry);
        }
        if as_json {
            println!("{}", serde_json::to_string_pretty(&json!({ "pck_count": pcks.len(), "items": items }))?);
        } else {
            println!("Found {} present Endfield .pck archive(s)", pcks.len());
            for it in &items {
                println!("  {it}");
            }
        }
        return Ok(());
    }

    let od = out_dir.unwrap();
    fs::create_dir_all(&od)?;
    let mut remaining = limit;
    let mut total_entries = 0usize;
    let mut extracted = 0usize;
    let mut decoded_wav = 0usize;
    let mut skipped_plugin = 0usize;
    let mut failed = 0usize;
    let mut per_pck = Vec::new();

    let total_pcks = pcks.len();
    for (idx, (dir_name, chk_name, info)) in pcks.into_iter().enumerate() {
        if let Some(0) = remaining {
            break;
        }
        let raw = arch.extract_file_bytes(dir_name, chk_name, info)?;
        let stem = Path::new(&info.file_name)
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("pck");
        let sub_dir = od.join(sanitize_asset_filename(stem, "pck"));
        match extract_akpk_to_dir(raw, &sub_dir, decode_wav, remaining) {
            Ok(st) => {
                total_entries += st.total_entries;
                extracted += st.extracted;
                decoded_wav += st.decoded_wav;
                skipped_plugin += st.skipped_plugin;
                failed += st.failed;
                if let Some(ref mut rem) = remaining {
                    let used = st.extracted + st.skipped_plugin + st.failed;
                    *rem = rem.saturating_sub(used);
                }
                if !as_json {
                    println!(
                        "[{}/{total_pcks}] Unpacked {} entries (wav={}) from {} (extracted so far: {extracted}/{total_entries})",
                        idx + 1,
                        st.extracted,
                        st.decoded_wav,
                        info.file_name
                    );
                }
                per_pck.push(json!({ "file": info.file_name, "stats": st }));
            }
            Err(e) => {
                failed += 1;
                per_pck.push(json!({ "file": info.file_name, "error": e.to_string() }));
            }
        }
    }

    let doc = json!({
        "total_entries": total_entries,
        "extracted": extracted,
        "decoded_wav": decoded_wav,
        "skipped_plugin": skipped_plugin,
        "failed": failed,
        "packages": per_pck,
    });
    if as_json {
        println!("{}", serde_json::to_string_pretty(&doc)?);
    } else {
        println!(
            "Endfield audio: extracted={extracted} decoded_wav={decoded_wav} skipped_plugin={skipped_plugin} failed={failed} (total_entries={total_entries})"
        );
    }
    Ok(())
}

fn parse_bundle_list_arg(spec: &str) -> Result<Vec<String>> {
    use og_core::games::endfield::manifest::normalize_bundle_name;
    let raw_items: Vec<String> = if let Some(fpath) = spec.strip_prefix('@') {
        fs::read_to_string(fpath)?
            .lines()
            .map(|l| l.trim().to_string())
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .collect()
    } else {
        spec.split(',')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect()
    };
    Ok(raw_items
        .into_iter()
        .map(|s| normalize_bundle_name(&s))
        .collect())
}

pub(crate) fn cmd_endfield_catalog(args: &[String]) -> Result<()> {
    use og_core::games::endfield::catalog::{build_endfield_catalog, write_catalog_json};
    let mut root: Option<PathBuf> = None;
    let mut out_path: Option<PathBuf> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--json" => as_json = true,
            other => {
                return Err(OzError::InvalidFormat(format!(
                    "Unknown endfield-catalog option: {other}"
                )));
            }
        }
        i += 1;
    }
    let (Some(root), Some(out_path)) = (root, out_path) else {
        return Err(OzError::InvalidFormat(
            "Usage: endfield-catalog --root <dir> --out <catalog.json> [--json]".into(),
        ));
    };
    let catalog = build_endfield_catalog(&root)?;
    write_catalog_json(&catalog, &out_path)?;
    if as_json {
        println!(
            "{}",
            serde_json::to_string_pretty(&json!({
                "schema": catalog.schema,
                "out": out_path.display().to_string(),
                "manifest_version": catalog.manifest_version,
                "bundle_count": catalog.bundle_count,
                "asset_path_count": catalog.asset_path_count,
                "dep_edges": catalog.dep_edges,
                "total_entries": catalog.entries.len(),
                "category_counts": catalog.category_counts,
            }))?
        );
    } else {
        println!(
            "Built Endfield catalog: {} entries across {} categories -> {} (bundles={}, assets={}, deps={})",
            catalog.entries.len(),
            catalog.category_counts.len(),
            out_path.display(),
            catalog.bundle_count,
            catalog.asset_path_count,
            catalog.dep_edges
        );
        println!("Categories: {:?}", catalog.category_counts);
    }
    Ok(())
}

pub(crate) fn cmd_endfield_export(args: &[String]) -> Result<()> {
    use og_core::games::endfield::bundle::load_endfield_workspace;
    use og_core::games::endfield::manifest::{normalize_bundle_name, EndfieldManifest};
    use og_core::games::endfield::vfs::VfsArchive;
    let mut root: Option<PathBuf> = None;
    let mut bundle_q: Option<String> = None;
    let mut explicit_bundles: Vec<String> = Vec::new();
    let mut anim_bundles: Vec<String> = Vec::new();
    let mut expand_deps = false;
    let mut filter: Option<String> = None;
    let mut block_type: Option<u8> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut scene_out: Option<PathBuf> = None;
    let mut portrait_out: Option<PathBuf> = None;
    let mut portrait_name: Option<String> = None;
    let mut animations_only = false;
    let mut do_textures = false;
    let mut do_meshes = false;
    let mut do_glb = false;
    let mut limit: usize = 50;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
            "--bundle" => bundle_q = Some(require_arg(args, &mut i, "--bundle")?.to_ascii_lowercase()),
            "--bundles" => explicit_bundles.extend(parse_bundle_list_arg(require_arg(args, &mut i, "--bundles")?)?),
            "--anim-bundles" => anim_bundles.extend(parse_bundle_list_arg(require_arg(args, &mut i, "--anim-bundles")?)?),
            "--deps" => expand_deps = true,
            "--filter" => filter = Some(require_arg(args, &mut i, "--filter")?.to_ascii_lowercase()),
            "--block-type" => {
                block_type = Some(
                    require_arg(args, &mut i, "--block-type")?
                        .parse::<u8>()
                        .map_err(|e| OzError::InvalidFormat(format!("Invalid --block-type: {e}")))?,
                );
            }
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--scene-out" => scene_out = Some(PathBuf::from(require_arg(args, &mut i, "--scene-out")?)),
            "--portrait-out" => portrait_out = Some(PathBuf::from(require_arg(args, &mut i, "--portrait-out")?)),
            "--portrait-name" => portrait_name = Some(require_arg(args, &mut i, "--portrait-name")?.to_ascii_lowercase()),
            "--animations-only" => animations_only = true,
            "--textures" => do_textures = true,
            "--meshes" => do_meshes = true,
            "--glb" => do_glb = true,
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--json" => as_json = true,
            other => {
                return Err(OzError::InvalidFormat(format!(
                    "Unknown endfield-export option: {other}"
                )));
            }
        }
        i += 1;
    }
    let Some(root) = root else {
        return Err(OzError::InvalidFormat(
            "Usage: endfield-export --root <dir> [--out <dir>] [--bundle <name>] [--bundles <csv|@file>] [--anim-bundles <csv|@file>] [--deps] [--filter <substr>] [--block-type <u8>] [--textures] [--meshes] [--glb] [--scene-out <glb>] [--animations-only] [--portrait-out <png>] [--portrait-name <substr>] [--limit <N>] [--json]".into(),
        ));
    };
    if out_dir.is_none() && scene_out.is_none() && portrait_out.is_none() {
        return Err(OzError::InvalidFormat(
            "endfield-export requires --out <dir>, --scene-out <glb>, or --portrait-out <png>".into(),
        ));
    }
    if scene_out.is_some() {
        do_glb = true;
    }
    if !do_textures && !do_meshes && !do_glb && !animations_only && portrait_out.is_none() {
        do_textures = true;
        do_meshes = true;
        do_glb = true;
    }

    let arch = VfsArchive::open(&root)?;
    let has_explicit = !explicit_bundles.is_empty() || !anim_bundles.is_empty();
    let mut wanted_bundles: Option<HashSet<String>> = None;
    let mut effective_limit = limit;

    if has_explicit {
        let total_cap = limit.max(512);
        let list = if expand_deps {
            if let Ok(manifest) = EndfieldManifest::from_vfs(&arch) {
                let mut seen: HashSet<String> = HashSet::new();
                let mut merged: Vec<String> = Vec::new();
                if !explicit_bundles.is_empty() {
                    let mcap = explicit_bundles.len().saturating_mul(64).max(256);
                    for b in manifest.dependency_closure(&explicit_bundles, mcap) {
                        if seen.insert(b.clone()) {
                            merged.push(b);
                            if merged.len() >= total_cap {
                                break;
                            }
                        }
                    }
                }
                if !anim_bundles.is_empty() && merged.len() < total_cap {
                    let acap = anim_bundles.len().saturating_mul(64).max(256);
                    for b in manifest.dependency_closure(&anim_bundles, acap) {
                        if seen.insert(b.clone()) {
                            merged.push(b);
                            if merged.len() >= total_cap {
                                break;
                            }
                        }
                    }
                }
                merged
            } else {
                let mut seeds = explicit_bundles;
                seeds.extend(anim_bundles);
                seeds
            }
        } else {
            let mut seeds = explicit_bundles;
            seeds.extend(anim_bundles);
            seeds
        };
        effective_limit = list.len().max(limit);
        wanted_bundles = Some(list.into_iter().collect());
    } else if let Some(ref q) = filter {
        if let Ok(manifest) = EndfieldManifest::from_vfs(&arch) {
            let hits = manifest.search_bundles(q);
            let seeds: Vec<String> = hits.into_iter().take(limit).map(|(b, _)| b).collect();
            let closure = manifest.dependency_closure(&seeds, limit.saturating_mul(4).max(16));
            effective_limit = closure.len().max(limit);
            wanted_bundles = Some(closure.into_iter().collect());
        }
    }

    let mut targets = Vec::new();
    for blk in &arch.blocks {
        if let Some(bt) = block_type {
            if blk.block_type != bt {
                continue;
            }
        } else if !matches!(blk.block_type, 2 | 11) {
            continue;
        }
        for chk in &blk.chunks {
            if !arch.chunk_path(&blk.dir_name, &chk.chunk_file_name).is_file() {
                continue;
            }
            for f in &chk.files {
                let norm = normalize_bundle_name(&f.file_name);
                if !norm.ends_with(".ab") && !norm.ends_with(".bundle") {
                    continue;
                }
                if let Some(ref bq) = bundle_q {
                    if !norm.contains(bq) {
                        continue;
                    }
                }
                if let Some(ref set) = wanted_bundles {
                    let base = Path::new(&norm)
                        .file_name()
                        .and_then(|s| s.to_str())
                        .unwrap_or(&norm);
                    if !set.contains(&norm) && !set.contains(base) {
                        continue;
                    }
                }
                targets.push((blk.dir_name.as_str(), chk.chunk_file_name.as_str(), f));
                if targets.len() >= effective_limit {
                    break;
                }
            }
            if targets.len() >= effective_limit {
                break;
            }
        }
        if targets.len() >= effective_limit {
            break;
        }
    }

    let (ws, loaded_bundles, skipped_bundles) = load_endfield_workspace(&arch, &targets)?;
    if let Some(ref od) = out_dir {
        fs::create_dir_all(od)?;
    }

    let mut tex_ok = 0usize;
    let mut tex_err = 0usize;
    let mut mesh_ok = 0usize;
    let mut mesh_err = 0usize;
    let mut glb_ok = 0usize;
    let mut glb_err = 0usize;
    let mut anim_ok = 0usize;
    let mut anim_err = 0usize;
    let mut anim_acl = 0usize;
    let mut ren_ok = 0usize;
    let mut ren_err = 0usize;
    let mut mat_ok = 0usize;
    let mut mat_err = 0usize;
    let mut sample_errors: Vec<String> = Vec::new();
    let mut record_err = |msg: String| {
        if sample_errors.len() < 15 {
            sample_errors.push(msg);
        }
    };

    let base_out = out_dir.clone().unwrap_or_else(|| {
        scene_out
            .as_ref()
            .and_then(|p| p.parent().map(Path::to_path_buf))
            .or_else(|| portrait_out.as_ref().and_then(|p| p.parent().map(Path::to_path_buf)))
            .unwrap_or_else(|| PathBuf::from("."))
    });
    let tex_dir = base_out.join("textures");
    let mesh_dir = base_out.join("meshes");
    let glb_dir = base_out.join("glb");
    let anim_dir = base_out.join("Animations");
    if do_textures && out_dir.is_some() {
        fs::create_dir_all(&tex_dir)?;
    }
    if do_meshes && out_dir.is_some() {
        fs::create_dir_all(&mesh_dir)?;
    }
    if do_glb && out_dir.is_some() && scene_out.is_none() {
        fs::create_dir_all(&glb_dir)?;
    }
    if animations_only {
        fs::create_dir_all(&anim_dir)?;
    }

    let mut best_portrait: Option<(i64, og_core::texture::DecodedImage)> = None;
    let mut portrait_written = false;
    let portrait_only = portrait_out.is_some() && !do_textures && !do_meshes && !do_glb && !animations_only;
    let portrait_match_rank = |name: &str, needle: &str| -> u8 {
        let low = name.to_ascii_lowercase();
        if low == needle {
            3
        } else if low.contains(needle) || (!low.is_empty() && needle.contains(&low)) {
            2
        } else {
            0
        }
    };
    let mut scene_mesh_count = 0usize;
    let mut scene_joint_count = 0usize;
    let mut scene_anim_count = 0usize;

    let tos = build_workspace_tos(&ws, true);
    for (ci, cab) in ws.files.iter().enumerate() {
        for obj in &cab.sf.objects {
            match obj.class_id {
                28 if (do_textures && out_dir.is_some()) || portrait_out.is_some() => {
                    match UnityTexture2D::parse(&cab.sf, &cab.raw, obj) {
                        Ok(tex) => {
                            let rank = portrait_name
                                .as_deref()
                                .map_or(0u8, |n| portrait_match_rank(&tex.name, n));
                            if portrait_only && portrait_name.is_some() && rank == 0 {
                                continue;
                            }
                            match decode_texture_rgba_in_cab(&tex, Some(&ws), Some(ci)) {
                                Ok(img) => {
                                    if portrait_out.is_some() && img.width >= 32 && img.height >= 32 {
                                        let area = i64::from(img.width) * i64::from(img.height);
                                        let aspect = (img.width.max(img.height) as f64)
                                            / (img.width.min(img.height).max(1) as f64);
                                        let area_score = if aspect <= 1.6 { area * 2 } else { area };
                                        let score = i64::from(rank) * 1_000_000_000_000 + area_score;
                                        if best_portrait.as_ref().is_none_or(|(s, _)| score > *s) {
                                            best_portrait = Some((score, img.clone()));
                                        }
                                    }
                                    if do_textures && out_dir.is_some() {
                                        let fname = format!(
                                            "{}_{}.png",
                                            sanitize_asset_filename(&tex.name, "tex"),
                                            obj.path_id
                                        );
                                        if write_png_rgba(&img, &tex_dir.join(fname)).is_ok() {
                                            tex_ok += 1;
                                        } else {
                                            tex_err += 1;
                                        }
                                    } else {
                                        tex_ok += 1;
                                    }
                                }
                                Err(e) => {
                                    tex_err += 1;
                                    record_err(format!("Texture2D '{}' ({}): {e}", tex.name, texture_format_name(tex.texture_format)));
                                }
                            }
                        }
                        Err(e) => {
                            tex_err += 1;
                            record_err(format!("Texture2D parse #{}: {e}", obj.path_id));
                        }
                    }
                }
                213 if portrait_out.is_some() && portrait_name.is_some() => {
                    if let Ok(sp) = UnitySprite::parse(&cab.sf, &cab.raw, obj) {
                        let needle = portrait_name.as_deref().unwrap_or("");
                        let rank = portrait_match_rank(&sp.name, needle);
                        if rank >= 2 {
                            if let Some((tci, tobj)) = ws.resolve_pptr(ci, sp.texture) {
                                let tcab = &ws.files[tci];
                                if let Ok(utex) = UnityTexture2D::parse(&tcab.sf, &tcab.raw, tobj) {
                                    if let Ok(img) = decode_texture_rgba_in_cab(&utex, Some(&ws), Some(tci)) {
                                        let cropped = crop_sprite_rgba(&img, sp.rect);
                                        if cropped.width >= 32 && cropped.height >= 32 {
                                            let area = i64::from(cropped.width) * i64::from(cropped.height);
                                            let aspect = (cropped.width.max(cropped.height) as f64)
                                                / (cropped.width.min(cropped.height).max(1) as f64);
                                            let area_score = if aspect <= 1.6 { area * 2 } else { area };
                                            let score = i64::from(rank) * 1_000_000_000_000 + 500_000_000_000 + area_score;
                                            if best_portrait.as_ref().is_none_or(|(s, _)| score > *s) {
                                                best_portrait = Some((score, cropped));
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                43 if (do_meshes || do_glb) && out_dir.is_some() => match UnityMesh::parse_in_cab(&cab.sf, &cab.raw, obj, Some(&ws), Some(ci)) {
                    Ok(mesh) => {
                        if do_meshes && !mesh.vertices.is_empty() {
                            let fname = format!(
                                "{}_{}.obj",
                                sanitize_asset_filename(&mesh.name, "mesh"),
                                obj.path_id
                            );
                            if fs::write(mesh_dir.join(fname), export_mesh_obj(&mesh)).is_ok() {
                                mesh_ok += 1;
                            } else {
                                mesh_err += 1;
                            }
                        } else if do_meshes {
                            mesh_ok += 1;
                        }
                        if do_glb && scene_out.is_none() && !mesh.vertices.is_empty() {
                            let fname = format!(
                                "{}_{}.glb",
                                sanitize_asset_filename(&mesh.name, "mesh"),
                                obj.path_id
                            );
                            match export_mesh_glb(&mesh, &[]) {
                                Ok(bytes) if fs::write(glb_dir.join(fname), &bytes).is_ok() => {
                                    glb_ok += 1;
                                }
                                Ok(_) => glb_err += 1,
                                Err(e) => {
                                    glb_err += 1;
                                    record_err(format!("Mesh GLB '{}': {e}", mesh.name));
                                }
                            }
                        }
                    }
                    Err(e) => {
                        mesh_err += 1;
                        record_err(format!("Mesh parse #{}: {e}", obj.path_id));
                    }
                },
                74 => match UnityAnimationClip::parse_in_cab(&cab.sf, &cab.raw, obj, Some(&ws), Some(ci), &tos) {
                    Ok(clip) => {
                        anim_ok += 1;
                        if clip.has_acl {
                            anim_acl += 1;
                        }
                        if animations_only {
                            let fname = format!(
                                "{}_{}.anim",
                                sanitize_asset_filename(&clip.name, "clip"),
                                obj.path_id
                            );
                            let _ = fs::write(anim_dir.join(fname), export_anim_yaml(&clip));
                        }
                    }
                    Err(e) => {
                        anim_err += 1;
                        record_err(format!("AnimationClip parse #{}: {e}", obj.path_id));
                    }
                },
                21 => match UnityMaterial::parse(&cab.sf, &cab.raw, obj) {
                    Ok(_) => mat_ok += 1,
                    Err(e) => {
                        mat_err += 1;
                        record_err(format!("Material parse #{}: {e}", obj.path_id));
                    }
                },
                137 => match og_core::unity::UnitySkinnedMeshRenderer::parse(&cab.sf, &cab.raw, obj) {
                    Ok(_) => ren_ok += 1,
                    Err(e) => {
                        ren_err += 1;
                        record_err(format!("SkinnedMeshRenderer parse #{}: {e}", obj.path_id));
                    }
                },
                23 => match og_core::unity::UnityMeshRenderer::parse(&cab.sf, &cab.raw, obj) {
                    Ok(_) => ren_ok += 1,
                    Err(e) => {
                        ren_err += 1;
                        record_err(format!("MeshRenderer parse #{}: {e}", obj.path_id));
                    }
                },
                _ => {}
            }
        }
        let total_cabs = ws.files.len();
        let cab_step = (total_cabs / 10).max(10);
        if !as_json && total_cabs > 1 && ((ci + 1) % cab_step == 0 || ci + 1 == total_cabs) {
            println!(
                "[{}/{total_cabs}] Processed Endfield bundles (tex={tex_ok}, mesh={mesh_ok}, anim={anim_ok})",
                ci + 1
            );
        }
    }

    if portrait_out.is_some() && portrait_only && best_portrait.is_none() {
        for (ci, cab) in ws.files.iter().enumerate() {
            for obj in &cab.sf.objects {
                if obj.class_id != 28 {
                    continue;
                }
                if let Ok(tex) = UnityTexture2D::parse(&cab.sf, &cab.raw, obj) {
                    if let Ok(img) = decode_texture_rgba_in_cab(&tex, Some(&ws), Some(ci)) {
                        if img.width >= 32 && img.height >= 32 {
                            let area = i64::from(img.width) * i64::from(img.height);
                            let aspect = (img.width.max(img.height) as f64)
                                / (img.width.min(img.height).max(1) as f64);
                            let score = if aspect <= 1.6 { area * 2 } else { area };
                            if best_portrait.as_ref().is_none_or(|(s, _)| score > *s) {
                                best_portrait = Some((score, img));
                            }
                        }
                    }
                }
            }
        }
    }

    if let (Some(ref pout), Some((_, ref img))) = (&portrait_out, &best_portrait) {
        if let Some(parent) = pout.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)?;
            }
        }
        if write_png_rgba(img, pout).is_ok() {
            portrait_written = true;
        }
    }

    if do_glb && (ren_ok > 0 || scene_out.is_some()) {
        let dest = scene_out.clone().unwrap_or_else(|| glb_dir.join("scene.glb"));
        let write_dest = |bytes: &[u8]| -> bool {
            if let Some(parent) = dest.parent() {
                if !parent.as_os_str().is_empty() {
                    if fs::create_dir_all(parent).is_err() {
                        return false;
                    }
                }
            }
            fs::write(&dest, bytes).is_ok()
        };
        let opts = SceneExportOptions {
            include_animations: true,
            ..Default::default()
        };
        let scene_err: Option<String> = match export_scene_glb_with_options(&ws, &opts) {
            Ok(sc) if sc.mesh_count > 0 => {
                scene_mesh_count = sc.mesh_count;
                scene_joint_count = sc.joint_count;
                scene_anim_count = sc.animation_count;
                if write_dest(&sc.glb) {
                    glb_ok += 1;
                } else {
                    glb_err += 1;
                }
                None
            }
            Ok(_) => Some(String::new()),
            Err(e) => Some(format!("Scene GLB export: {e}")),
        };
        // Fallback for Endfield ECS-instanced bundles (e.g. AIC Factory `.asset` files)
        // that contain standalone `Mesh` objects with zero `MeshRenderer` components.
        if let Some(err_msg) = scene_err {
            let mut mesh_glbs: Vec<Vec<u8>> = Vec::new();
            for (ci, cab) in ws.files.iter().enumerate() {
                for obj in &cab.sf.objects {
                    if obj.class_id != 43 {
                        continue;
                    }
                    if let Ok(mesh) = UnityMesh::parse_in_cab(&cab.sf, &cab.raw, obj, Some(&ws), Some(ci)) {
                        if !mesh.vertices.is_empty() && !mesh.indices.is_empty() {
                            if let Ok(bytes) = export_mesh_glb(&mesh, &[]) {
                                mesh_glbs.push(bytes);
                            }
                        }
                    }
                }
            }
            if !mesh_glbs.is_empty() {
                let final_glb: Vec<u8> = if mesh_glbs.len() == 1 {
                    mesh_glbs[0].clone()
                } else {
                    let refs: Vec<&[u8]> = mesh_glbs.iter().map(Vec::as_slice).collect();
                    match merge_glb_bytes(&refs) {
                        Ok((merged, _)) => merged,
                        Err(_) => mesh_glbs
                            .iter()
                            .max_by_key(|b| b.len())
                            .cloned()
                            .unwrap_or_default(),
                    }
                };
                if !final_glb.is_empty() && write_dest(&final_glb) {
                    scene_mesh_count = mesh_glbs.len();
                    glb_ok += 1;
                } else {
                    glb_err += 1;
                    record_err("Standalone mesh GLB fallback write failed".into());
                }
            } else if !err_msg.is_empty() {
                glb_err += 1;
                record_err(err_msg);
            }
        }
    }

    let doc = json!({
        "targets": targets.len(),
        "loaded_bundles": loaded_bundles,
        "skipped_bundles": skipped_bundles,
        "serialized_files": ws.files.len(),
        "textures_ok": tex_ok,
        "textures_err": tex_err,
        "meshes_ok": mesh_ok,
        "meshes_err": mesh_err,
        "glb_ok": glb_ok,
        "glb_err": glb_err,
        "scene_meshes": scene_mesh_count,
        "scene_joints": scene_joint_count,
        "scene_animations": scene_anim_count,
        "portrait_written": portrait_written,
        "animations_ok": anim_ok,
        "animations_err": anim_err,
        "animations_with_acl": anim_acl,
        "materials_ok": mat_ok,
        "materials_err": mat_err,
        "renderers_ok": ren_ok,
        "renderers_err": ren_err,
        "sample_errors": sample_errors,
    });
    if as_json {
        println!("{}", serde_json::to_string_pretty(&doc)?);
    } else {
        println!(
            "Endfield export: bundles={loaded_bundles} ok / {skipped_bundles} skip | tex={tex_ok}/{tex_err} mesh={mesh_ok}/{mesh_err} glb={glb_ok}/{glb_err} anim={anim_ok}/{anim_err}(acl={anim_acl}) mat={mat_ok}/{mat_err} ren={ren_ok}/{ren_err}"
        );
        for e in &sample_errors {
            println!("  ERR: {e}");
        }
    }
    Ok(())
}

