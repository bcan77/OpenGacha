//! Pure-Rust Gryphline / Hypergryph CDN manifest decoder and parallel file puller for Endfield.

use std::collections::HashSet;
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::time::Duration;

use rayon::prelude::*;
use serde::{Deserialize, Serialize};

use crate::games::endfield::crypto::decrypt_res_index;
use crate::hash::md5_file;
use crate::{atomic_replace_file, OgError, Result};

const OS_API_BASE: &str = "https://launcher.gryphline.com/api";
const CN_API_BASE: &str = "https://launcher.hypergryph.com/api";
const OS_GAME_APPCODE: &str = "YDUTE5gscDZ229CW";
const OS_LAUNCHER_APPCODE: &str = "TiaytKBUIEdoEwRT";
const CN_GAME_APPCODE: &str = "6LL0KJuqHBVz33WK";
const CN_LAUNCHER_APPCODE: &str = "abYeZZ16BPluCFyT";

#[derive(Debug, Clone)]
pub struct EndfieldCdnOptions {
    pub out_dir: PathBuf,
    pub platform: String,
    pub region: String,
    pub profile: String,
    pub only_types: Option<Vec<u8>>,
    pub jobs: usize,
}

#[derive(Debug, Clone, Serialize)]
pub struct EndfieldCdnSummary {
    pub version: String,
    pub res_version: String,
    pub platform: String,
    pub region: String,
    pub profile: String,
    pub total_files: usize,
    pub downloaded: usize,
    pub skipped: usize,
    pub failed: usize,
    pub bytes_downloaded: u64,
    pub bytes_total: u64,
}

#[derive(Debug, Deserialize)]
struct LatestGameRsp {
    version: String,
    pkg: LatestGamePkg,
}

#[derive(Debug, Deserialize)]
struct LatestGamePkg {
    file_path: String,
}

#[derive(Debug, Deserialize)]
struct LatestResourcesRsp {
    res_version: String,
    resources: Vec<ResourceEntry>,
}

#[derive(Debug, Deserialize, Serialize, Clone)]
struct ResourceEntry {
    name: String,
    version: String,
    path: String,
}

#[derive(Debug, Deserialize)]
struct IndexManifest {
    files: Vec<IndexFile>,
}

#[derive(Debug, Deserialize, Clone)]
struct IndexFile {
    name: String,
    #[serde(default)]
    size: u64,
    #[serde(default, rename = "type")]
    block_type: u8,
    #[serde(default)]
    md5: Option<String>,
}

fn normalize_platform(raw: &str) -> Result<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "android" => Ok("Android"),
        "windows" | "win" | "pc" => Ok("Windows"),
        "ios" => Ok("iOS"),
        "playstation" | "ps5" | "ps" => Ok("PlayStation"),
        other => Err(OgError::InvalidFormat(format!(
            "Unsupported Endfield platform '{other}' (expected android|windows|ios|playstation)"
        ))),
    }
}

fn normalize_region(raw: &str) -> Result<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "os" | "global" | "en" => Ok("os"),
        "cn" => Ok("cn"),
        other => Err(OgError::InvalidFormat(format!(
            "Unsupported Endfield region '{other}' (expected os|cn)"
        ))),
    }
}

fn allowed_types_for_profile(profile: &str) -> Result<Option<HashSet<u8>>> {
    match profile.trim().to_ascii_lowercase().as_str() {
        "manifests" | "manifest" => {
            Ok(Some([1, 2, 3, 4, 5, 17, 18, 19, 20].into_iter().collect()))
        }
        "core" => Ok(Some(
            [1, 2, 3, 4, 5, 11, 12, 15, 16, 17, 18, 19, 20, 21, 102]
                .into_iter()
                .collect(),
        )),
        "full" => Ok(None),
        other => Err(OgError::InvalidFormat(format!(
            "Unsupported Endfield CDN profile '{other}' (expected manifests|core|full)"
        ))),
    }
}

fn extract_rand_str(file_path: &str) -> Result<String> {
    // Example: https://.../1.7.2_0JZrgEJ21r1lBwTl/files
    let trimmed = file_path.trim_end_matches('/');
    let seg = trimmed
        .strip_suffix("/files")
        .unwrap_or(trimmed)
        .rsplit('/')
        .next()
        .unwrap_or("");
    if let Some((_, rand)) = seg.rsplit_once('_') {
        if !rand.is_empty() {
            return Ok(rand.to_string());
        }
    }
    Err(OgError::InvalidFormat(format!(
        "Could not extract rand_str from pkg.file_path '{file_path}'"
    )))
}

fn version_minor(ver: &str) -> String {
    let mut parts = ver.split('.');
    match (parts.next(), parts.next()) {
        (Some(maj), Some(min)) => format!("{maj}.{min}"),
        _ => ver.to_string(),
    }
}

fn fetch_json<T: for<'de> Deserialize<'de>>(agent: &ureq::Agent, url: &str) -> Result<T> {
    let resp = agent
        .get(url)
        .set("User-Agent", "Mozilla/5.0")
        .call()
        .map_err(|e| OgError::InvalidFormat(format!("HTTP GET failed for {url}: {e}")))?;
    let text = resp
        .into_string()
        .map_err(|e| OgError::InvalidFormat(format!("HTTP body read failed for {url}: {e}")))?;
    Ok(serde_json::from_str(&text)?)
}

fn fetch_text(agent: &ureq::Agent, url: &str) -> Result<String> {
    let resp = agent
        .get(url)
        .set("User-Agent", "Mozilla/5.0")
        .call()
        .map_err(|e| OgError::InvalidFormat(format!("HTTP GET failed for {url}: {e}")))?;
    resp.into_string()
        .map_err(|e| OgError::InvalidFormat(format!("HTTP body read failed for {url}: {e}")))
}

fn sanitize_rel_path(rel: &str) -> Result<PathBuf> {
    let clean = rel.replace('\\', "/");
    let mut out = PathBuf::new();
    for seg in clean.split('/') {
        if seg.is_empty() || seg == "." {
            continue;
        }
        if seg == ".." || seg.contains(':') {
            return Err(OgError::InvalidFormat(format!(
                "Refusing unsafe CDN relative path '{rel}'"
            )));
        }
        out.push(seg);
    }
    if out.as_os_str().is_empty() {
        return Err(OgError::InvalidFormat(format!("Empty CDN relative path '{rel}'")));
    }
    Ok(out)
}

fn download_one(
    agent: &ureq::Agent,
    url: &str,
    dest: &Path,
    expected_size: u64,
    expected_md5: Option<&str>,
) -> Result<(bool, u64)> {
    let norm_md5 = expected_md5
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| s.len() == 32);

    if dest.is_file() {
        if let Ok(meta) = fs::metadata(dest) {
            if expected_size == 0 || meta.len() == expected_size {
                if let Some(ref want) = norm_md5 {
                    if md5_file(dest).map(|g| g == *want).unwrap_or(false) {
                        return Ok((false, 0));
                    }
                } else {
                    return Ok((false, 0));
                }
            }
        }
    }

    if let Some(parent) = dest.parent() {
        fs::create_dir_all(parent)?;
    }
    let part = dest.with_extension(format!(
        "{}.part",
        dest.extension().and_then(|s| s.to_str()).unwrap_or("bin")
    ));

    let mut last_err = None;
    for attempt in 1..=3 {
        let res = (|| -> Result<u64> {
            let resp = agent
                .get(url)
                .set("User-Agent", "Mozilla/5.0")
                .call()
                .map_err(|e| OgError::InvalidFormat(format!("GET {url}: {e}")))?;
            let mut reader = resp.into_reader();
            let mut out = File::create(&part)?;
            let mut buf = vec![0u8; 256 * 1024];
            let mut written = 0u64;
            loop {
                let n = reader.read(&mut buf)?;
                if n == 0 {
                    break;
                }
                out.write_all(&buf[..n])?;
                written += n as u64;
            }
            out.flush()?;
            drop(out);
            if expected_size > 0 && written != expected_size {
                return Err(OgError::InvalidFormat(format!(
                    "Size mismatch for {}: got {written}, expected {expected_size}",
                    dest.display()
                )));
            }
            if let Some(ref want) = norm_md5 {
                let got = md5_file(&part)?;
                if got != *want {
                    return Err(OgError::InvalidFormat(format!(
                        "MD5 mismatch for {}: got {got}, expected {want}",
                        dest.display()
                    )));
                }
            }
            atomic_replace_file(&part, dest)?;
            Ok(written)
        })();
        match res {
            Ok(bytes) => return Ok((true, bytes)),
            Err(e) => {
                let _ = fs::remove_file(&part);
                last_err = Some(e);
                if attempt < 3 {
                    std::thread::sleep(Duration::from_millis(500 * attempt));
                }
            }
        }
    }
    Err(last_err.unwrap_or_else(|| OgError::InvalidFormat(format!("Download failed: {url}"))))
}

/// Download Endfield CDN resources for the selected platform/profile in pure Rust.
pub fn sync_endfield_cdn(opts: &EndfieldCdnOptions) -> Result<EndfieldCdnSummary> {
    let platform = normalize_platform(&opts.platform)?;
    let region = normalize_region(&opts.region)?;
    let (api_base, appcode, launcher_appcode, channel) = if region == "cn" {
        (CN_API_BASE, CN_GAME_APPCODE, CN_LAUNCHER_APPCODE, 1)
    } else {
        (OS_API_BASE, OS_GAME_APPCODE, OS_LAUNCHER_APPCODE, 6)
    };
    let type_filter: Option<HashSet<u8>> = if let Some(ref custom) = opts.only_types {
        Some(custom.iter().copied().collect())
    } else {
        allowed_types_for_profile(&opts.profile)?
    };

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(20))
        .timeout_read(Duration::from_secs(120))
        .build();

    let latest_url = format!(
        "{api_base}/game/get_latest?appcode={appcode}&launcher_appcode={launcher_appcode}&channel={channel}&sub_channel={channel}&launcher_sub_channel={channel}&disk_type=0&patch_encrypt=true"
    );
    eprintln!("[endfield-cdn] Querying {region}/{platform} latest build metadata...");
    let latest: LatestGameRsp = fetch_json(&agent, &latest_url)?;
    let ver_minor = version_minor(&latest.version);
    let rand_str = extract_rand_str(&latest.pkg.file_path)?;

    let res_url = format!(
        "{api_base}/game/get_latest_resources?appcode={appcode}&game_version={ver_minor}&version={}&platform={platform}&rand_str={rand_str}",
        latest.version
    );
    let res_rsp: LatestResourcesRsp = fetch_json(&agent, &res_url)?;
    eprintln!(
        "[endfield-cdn] Found Endfield v{} ({platform}/{region}), res_version={}",
        latest.version, res_rsp.res_version
    );

    let mut queue: Vec<(String, PathBuf, u64, Option<String>)> = Vec::new();
    for res in &res_rsp.resources {
        let idx_name = if res.name.contains("main") {
            "index_main.json"
        } else if res.name.contains("initial") {
            "index_initial.json"
        } else {
            "index_main.json"
        };
        let idx_url = format!("{}/{idx_name}", res.path.trim_end_matches('/'));
        let enc_text = fetch_text(&agent, &idx_url)?;
        let dec_bytes = decrypt_res_index(&enc_text)?;
        let manifest: IndexManifest = serde_json::from_slice(&dec_bytes)?;
        for entry in manifest.files {
            let is_blc = entry.name.to_ascii_lowercase().ends_with(".blc");
            if let Some(ref allowed) = type_filter {
                if !is_blc && !allowed.contains(&entry.block_type) {
                    continue;
                }
            }
            let rel = sanitize_rel_path(&entry.name)?;
            let url = format!("{}/{}", res.path.trim_end_matches('/'), entry.name.trim_start_matches('/'));
            queue.push((url, opts.out_dir.join(rel), entry.size, entry.md5));
        }
    }

    fs::create_dir_all(&opts.out_dir)?;
    let state_doc = serde_json::json!({
        "game": "endfield",
        "version": latest.version,
        "res_version": res_rsp.res_version,
        "platform": platform,
        "region": region,
        "profile": opts.profile,
        "resources": res_rsp.resources,
    });
    fs::write(
        opts.out_dir.join(".endfield_cdn_state.json"),
        serde_json::to_string_pretty(&state_doc)?,
    )?;

    let total_files = queue.len();
    let bytes_total: u64 = queue.iter().map(|q| q.2).sum();
    eprintln!(
        "[endfield-cdn] Plan: {total_files} files ({:.2} GiB), profile={}, jobs={}",
        bytes_total as f64 / (1024.0 * 1024.0 * 1024.0),
        opts.profile,
        opts.jobs.max(1)
    );

    let done_cnt = AtomicUsize::new(0);
    let dl_cnt = AtomicUsize::new(0);
    let skip_cnt = AtomicUsize::new(0);
    let fail_cnt = AtomicUsize::new(0);
    let bytes_dl = AtomicU64::new(0);
    let bytes_seen = AtomicU64::new(0);

    let pool = rayon::ThreadPoolBuilder::new()
        .num_threads(opts.jobs.clamp(1, 32))
        .build()
        .map_err(|e| OgError::InvalidFormat(format!("Failed to create thread pool: {e}")))?;

    let first_err: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);
    pool.install(|| {
        queue.par_iter().for_each(|(url, dest, sz, md5)| {
            match download_one(&agent, url, dest, *sz, md5.as_deref()) {
                Ok((downloaded, nbytes)) => {
                    if downloaded {
                        dl_cnt.fetch_add(1, Ordering::Relaxed);
                        bytes_dl.fetch_add(nbytes, Ordering::Relaxed);
                    } else {
                        skip_cnt.fetch_add(1, Ordering::Relaxed);
                    }
                    let done = done_cnt.fetch_add(1, Ordering::Relaxed) + 1;
                    let seen = bytes_seen.fetch_add(*sz, Ordering::Relaxed) + *sz;
                    if done == total_files || done % 10 == 0 || (downloaded && nbytes >= 64 * 1024 * 1024) {
                        eprintln!(
                            "[endfield-cdn] [{done}/{total_files}] {:.2}/{:.2} GiB (dl={}, skip={}, fail={})",
                            seen as f64 / (1024.0 * 1024.0 * 1024.0),
                            bytes_total as f64 / (1024.0 * 1024.0 * 1024.0),
                            dl_cnt.load(Ordering::Relaxed),
                            skip_cnt.load(Ordering::Relaxed),
                            fail_cnt.load(Ordering::Relaxed),
                        );
                    }
                }
                Err(e) => {
                    fail_cnt.fetch_add(1, Ordering::Relaxed);
                    done_cnt.fetch_add(1, Ordering::Relaxed);
                    eprintln!("[endfield-cdn] ERROR: {e}");
                    let mut guard = first_err.lock().unwrap();
                    if guard.is_none() {
                        *guard = Some(e.to_string());
                    }
                }
            }
        });
    });

    let failed = fail_cnt.load(Ordering::Relaxed);
    if failed > 0 {
        let msg = first_err.into_inner().unwrap().unwrap_or_default();
        return Err(OgError::InvalidFormat(format!(
            "Endfield CDN sync finished with {failed} failed file(s): {msg}"
        )));
    }

    Ok(EndfieldCdnSummary {
        version: latest.version,
        res_version: res_rsp.res_version,
        platform: platform.to_string(),
        region: region.to_string(),
        profile: opts.profile.clone(),
        total_files,
        downloaded: dl_cnt.load(Ordering::Relaxed),
        skipped: skip_cnt.load(Ordering::Relaxed),
        failed,
        bytes_downloaded: bytes_dl.load(Ordering::Relaxed),
        bytes_total,
    })
}
