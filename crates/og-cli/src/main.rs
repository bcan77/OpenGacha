//! Native zero-runtime-dependency Phase 4 multi-game CLI for OpenGacha (`opengacha-rs`).

use std::collections::{BTreeMap, HashMap, HashSet};
use std::env;
use std::fs::{self, File};
use std::io::{BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use og_core::anim::{build_workspace_tos, export_anim_yaml, UnityAnimationClip};
use og_core::anim_parse::{parse_anim_dir_to_oganim, parse_unity_anim_file};
use og_core::audio_decode::{decode_wem_files_parallel, decode_wem_to_wav};
use og_core::audio_map::{
    build_audio_map_from_game_root, build_audio_map_from_records, harvest_event_names, load_ozam,
    parse_voicedata_text, scan_audio_pcks, AudioMap,
};
use og_core::containers::{
    detect_magic, extract_audio_entries_batch, extract_bnk_wems, extract_pck_entries,
    extract_pck_openzenless, format_hex_dump, human_size, parse_akpk, parse_bnk, AkpkEntryKind,
    AudioEntryJob, PckExtractOptions,
};
use og_core::hash::FastU64Set;
use og_core::bundle::parse_any_bundle;
use og_core::game::GameProfile;
use og_core::games::zzz::audio_index::{
    index_local_audio_tracks, index_local_voice_lines, scan_audio_groups,
};
use og_core::games::zzz::cab_map::{retarget_cab_map_base, write_cab_map_from_tsv};
use og_core::games::zzz::diff::{map_blocks_to_catalog_assets, CatalogDiffRequest};
use og_core::games::zzz::oz_index::{
    build_oz_indexes_from_jsonl, merge_incremental_oz_jsonl, rebuild_media_index_from_asset_map,
    OzIndexBuildOptions, TextMapMeta,
};
use og_core::games::zzz::vfx::{
    build_vfx_bundles_batch, parse_animator_event_pattern_raw, parse_vfx_raw_dir,
    scan_vfx_index_jsonl, VfxBatchSpec,
};
use og_core::glb_loader::decode_glb_to_scene;
use og_core::glb_merge::{merge_glb_bytes, merge_glb_files};
use og_core::obj_loader::{decode_obj_to_bytes, ObjDecodeMode};
use og_core::indexer::{dump_oz_index_jsonl, scan_blocks_dir_for};
use og_core::lighting::extract_scene_lights;
use og_core::mesh::{
    export_mesh_glb, export_mesh_obj, export_scene_glb_with_options, SceneExportOptions, UnityMesh,
};
use og_core::res_dat::{diff_res_dat, NapResDat};
use og_core::sophon::{
    decode_sophon_manifest, verify_sophon_files_parallel, SophonVerifyItem,
};
use og_core::textmap::{
    build_textmap_catalog_names, export_subtitles_from_entries, is_english_textmap_sample,
    parse_zzz_flatbuffer_textmap, to_python_json_pretty_ascii,
};
use og_core::texture::{
    crop_sprite_rgba, decode_texture_rgba_in_cab, texture_format_name, write_png_rgba, UnitySprite,
    UnityTexture2D,
};
use og_core::unity::{
    cab_basename_lower, class_id_from_name, class_id_name, SerializedFile, UnityAssetBundle,
    UnityFont, UnityGameObject, UnityMaterial, UnityShader, UnityTransform, UnityWorkspace,
};
use og_core::{resolve_files_root, OzError, Result};
use rayon::prelude::*;
use regex::RegexBuilder;
use serde_json::json;

const VERSION: &str = env!("CARGO_PKG_VERSION");

fn print_help() {
    println!(
        "\
opengacha-rs {VERSION} (Phases 1–20 + og-ffi — multi-game UnityFS + mhy0/mhy1 + HSR ENCR + native OZ v5/HSR indexers + TextMap/subtitles + Wwise suite + VFX/diff + GLB/OBJ/anim/MD5 + materials/fs/zip/catalog/app-utils)

USAGE:
    opengacha-rs [--game <auto|zzz|genshin|hsr|hi3|endfield|unity>] <COMMAND> [OPTIONS]

COMMANDS:
    games [--json]
        List supported game profiles and native engine capabilities.
    inspect <file> [--hex <bytes>]
        Detect container magic, size, container summary, and optional hex dump.
    bundle-list, blk-list <file> [--objects] [--limit <N>]
        Decrypt UnityFS or mhy0/mhy1 .blk bundles and list CAB entries (and Unity objects with --objects).
    bundle-unpack, blk-unpack <file> --out <dir> [--text-assets-only]
        Decrypt and unpack raw CAB files or TextAssets from a bundle file.
    dump-index [<blk_or_dir>...] [--blk-list <file>] [--base-dir <dir>] --out <file.jsonl>
        Pure-Rust parallel Rayon drop-in replacement for AnimeStudio AS_DUMP_OZ_INDEX JSONL dumping.
    build-asset-map <game_root> --out <map.json> [--max-blocks <N>] [--chunk-size <N>]
                    [--write-jsonl <path>] [--from-jsonl <path>] [--blocks-indexed <N>]
                    [--failed-chunks <N>] [--progress]
        Build Schema v2 HSR Asset Map directly from `.block` files or re-aggregate raw JSONL.
    parse-anim <in.anim> (--stdout | --out <out.oganim>) [--max-keys <N>]
    parse-anim --dir <in_dir> --out <out_dir> [--max-keys <N>]
        Streaming Unity YAML `.anim` parser emitting compact binary `.oganim` v1.
    decode-glb <in.glb> (--stdout | --out <out.ogscene>) [--max-tex-dim <N>]
        Parallel Rayon glTF 2.0 / GLB scene pre-decoder emitting compact binary `OGSCEN01`.
    diff-res-dat <old.dat> <new.dat> [--json] [--out <file.json>]
        Compare two ZZZ `Res.dat` manifests natively.
    scan-vfx <oz_index_records.jsonl> [--json]
        Fast streaming scan for ZZZ `Eff_*` prefabs and `AnimatorEventPattern_*_Effect`.
    merge-glb [<chunk.glb>...] [--list <chunks.txt>] --out <merged.glb> [--json]
        Merge multiple GLB chunks with image/sampler/texture dedup and co-planar mesh culling.
    parse-vfx [--evpat <file_or_dir>]... [--raw-dir <dir>]
        Parse OdinSerializer AnimatorEventPattern `.dat` files and/or raw VFX prefab directories (JSON stdout).
    cab-map retarget <ZZZ.bin> --base <new_base_win>
    cab-map write --entries-tsv <tsv> --base <base_win> --out <ZZZ.bin>
        Stream-retarget or atomically write AnimeStudio CABMap (`Maps/ZZZ.bin`).
    merge-oz-jsonl --old <old.jsonl> --unchanged-file <rels.txt> [--shard <s.jsonl>]... --out <out.jsonl> [--json]
        Merge unchanged OZ index JSONL rows with new shard outputs atomically.
    build-zzz-index <in.jsonl>... --out-dir <dir> [--prio-json <p.json>] [--order-json <o.json>] [--cab-out <ZZZ.bin> --cab-base <base_win>] [--meta-json <m.json>] [--json]
        Build all 8 ZZZ OZ v5 index JSON files + optional `Maps/ZZZ.bin` natively.
    rebuild-zzz-media <zzz_assets_map.json> --out-dir <dir> [--prio-json <p.json>] [--meta-json <m.json>] [--json]
        Stream `zzz_assets_map.json` to rebuild `oz_media_index.json` & `shaders_index_auto.json`.
    audio-index <root> [--map <ozam>] --mode voices|tracks|groups [--json]
        Parallel Wwise `.pck` / `.bnk` voice, music/SFX, soundbank, and group indexer.
    audio-extract-entries --jobs <jobs.json> --out <dir> [--map <ozam>] [--extract-bnk] [--wav] [--json]
        Extract selected `.pck` audio entries in parallel (with optional BNK unpack & WAV decode).
    bnk-info <file.bnk> [--json]
        Parse Wwise SoundBank headers (`BKHD` / `DIDX` / `DATA`).
    build-vfx-bundle --spec <spec.json>
        Build one or more `vfx_bundle.json` outputs in parallel with native Material/PNG/OBJ parsing.
    diff-catalog --spec <spec.json>
        Diff `Res.dat` and/or map changed `.blk`s and hashes onto OZ catalog JSONs.
    decode-obj <in.obj> (--stdout | --out <out.ogobj>) [--mode scene|vfx]
        Stream-decode Wavefront `.obj` geometry into compact binary `OGOBJ01`.
    export <blk_or_dir>... --out <dir> [OPTIONS]
        Drop-in pure-Rust AnimeStudio.CLI replacement (no Wine / .NET).
        Options: --blk-list <file> --types <csv> --mode convert|raw|json --filter <substr>
                 --filter-regex <rx> --container-hash-file <file> --anim-hash-file <file>
                 --cab-filter <substr> --group-assets bytype|bysource --format glb|obj
                 --scene [--scene-out <glb>] [--skip-proxies] [--no-animations] [--no-individual]
    extract-lights --map-name <name> --out <scene_lights.json> [--max-lights 512] [--target <blk[::cab]>]... [--targets-file <tsv>]
        Extract Unity Light + RenderSettings scene lighting JSON cleanly without AnimeStudio.CLI.
    scan-blks <blocks_dir> [--out <map.json>] [--types <csv>] [--filter <substr>] [--limit <N>]
        Parallel Rayon scan across all bundle files (.blk/.asb/.unity3d/.bundle) in a directory.
    pck-list <file.pck> [--map <ozam>] [--limit <N>]
        List AKPK entry counts and sample/all entries (with optional .ozam path mapping).
    pck-extract <file.pck> --out <dir> [--map <ozam>] [--ext-only] [--extract-bnk] [--wav]
        Extract .bnk/.wem payloads from a Wwise .pck organized by .ozam paths (with parallel WAV decode).
    wem-decode <in.wem_or_dir>... [--out <out.wav_or_dir>] [--jobs <tsv>] [--delete-wem]
        Decode Wwise .wem (Vorbis 0xFFFF / PCM / ADPCM) to PCM16 .wav without vgmstream-cli.
    audio-map stats --map <ozam> [--root <game_root>]
        Inspect an .ozam map and optionally measure live .pck EXT coverage.
    audio-map lookup --map <ozam> <key...>
        Resolve one or more 16-hex EXT hashes or 32-bit WEM IDs.
    audio-map build --out <ozam> [--root <game_root>] [--voicedata <file_or_dir>...]
        Build an .ozam map directly from a game install (--root) or extracted VoiceData files.
    res-dat <file.dat> [--extract-out <out.dat>] [--resolve-path <u64>]... [--resolve-bundle <u64>]... [--resolve-file <req.json>] [--hops <N>] [--no-deps] [--json]
        Parse ZZZ Res.dat (v3.3 44B / v3.4+ 36B) and resolve .blk dependency closures.
    textmap <file.bin_or_blk> [--search <query>] [--limit <N>] [--out <file.json|.srt>]
        Decode a ZZZ FlatBuffer localization TextMap TextAsset (raw binary or inside a .blk).
    sophon <manifest.pb> [--filter <substr>] [--limit <N>] [--json]
        Decode a raw Sophon protobuf manifest and summarize (or dump JSON) assets/chunks/bytes.
    sophon verify --root <dir> --jobs <tsv>
        Verify local CDN files in parallel via pure-Rust streaming MD5 (`rel\\tsize\\tmd5`).
    endfield-cdn --out <dir> [--platform android|windows|ios] [--region os|cn] [--profile manifests|core|full] [--types <csv>] [--jobs <N>] [--json]
        Pure-Rust Gryphline/Hypergryph CDN manifest decoder and parallel file puller for Arknights: Endfield.
    endfield-vfs --root <dir> [--list] [--filter <substr>] [--limit <N>] [--extract <substr> --out <dir>] [--decrypt-lua] [--json]
        Decrypt and inspect/extract Endfield `.blc`/`.chk` outer VFS archives (ChaCha20 + CRC32 + optional Lua XXTEA).
    endfield-probe --root <dir> [--limit <N>] [--block-type <u8>] [--json]
        Extract real Endfield `.ab` bundles from VFS chunks and probe inner UnityFS + SerializedFile decoding.
    endfield-manifest --root <dir> [--filter <substr>] [--stats] [--out <catalog.json>] [--limit <N>] [--json]
        Parse Endfield `BundleManifest` (`1CDDBF1F`) and map `.ab` hashes to original Unity asset paths.
    endfield-table --root <dir> [--list] [--filter <substr>] [--out <dir>] [--limit <N>] [--json]
        Decode Endfield `SparkBuffer` binary `.bytes` tables (`42A8FCA6`) into JSON.
    endfield-audio --root <dir> [--list] [--filter <substr>] [--out <dir>] [--wav] [--limit <N>] [--json]
        Decrypt Endfield `:)xD` AKPK `.pck` audio archives and extract/decode WEM to PCM16 WAV.
    endfield-catalog --root <dir> --out <catalog.json> [--json]
        Build Studio-ready Endfield catalog JSON from `BundleManifest`, VFS chunk state, and SparkBuffer tables.
    endfield-export --root <dir> [--out <dir>] [--bundle <name>] [--bundles <csv|@file>] [--anim-bundles <csv|@file>] [--deps] [--filter <substr>] [--block-type <u8>] [--textures] [--meshes] [--glb] [--scene-out <glb>] [--animations-only] [--portrait-out <png>] [--limit <N>] [--json]
        Export Endfield textures (PNG), meshes (OBJ), animations (YAML), portraits (PNG), and scenes/models (GLB) directly from VFS bundles.
    --version, -V
        Print version information.
    --help, -h
        Print this help text."
    );
}

fn require_arg<'a>(args: &'a [String], i: &mut usize, flag: &str) -> Result<&'a str> {
    *i += 1;
    args.get(*i)
        .map(String::as_str)
        .ok_or_else(|| OzError::InvalidFormat(format!("Missing value after {flag}")))
}

fn parse_u64_id(s: &str) -> Result<u64> {
    let trimmed = s.trim();
    if let Some(hex) = trimmed
        .strip_prefix("0x")
        .or_else(|| trimmed.strip_prefix("0X"))
    {
        u64::from_str_radix(hex, 16)
            .map_err(|e| OzError::InvalidFormat(format!("Invalid hex u64 '{s}': {e}")))
    } else {
        trimmed
            .parse::<u64>()
            .map_err(|e| OzError::InvalidFormat(format!("Invalid u64 '{s}': {e}")))
    }
}

fn cmd_inspect(args: &[String]) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut hex_bytes: usize = 0;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--hex" => {
                hex_bytes = require_arg(args, &mut i, "--hex")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --hex count: {e}")))?;
            }
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let path = file.ok_or_else(|| OzError::InvalidFormat("inspect requires <file>".into()))?;
    let meta = fs::metadata(&path)?;
    let (magic, head) = detect_magic(&path);
    println!("File: {}", path.display());
    println!("Size: {} bytes ({})", meta.len(), human_size(meta.len()));
    println!("Type: {magic}");

    if head.starts_with(b"AKPK") {
        let ak = parse_akpk(&path)?;
        let n_bnk = ak
            .entries
            .iter()
            .filter(|e| e.kind == AkpkEntryKind::Bnk)
            .count();
        let n_wem = ak
            .entries
            .iter()
            .filter(|e| e.kind == AkpkEntryKind::Wem)
            .count();
        let n_ext = ak
            .entries
            .iter()
            .filter(|e| e.kind == AkpkEntryKind::Ext)
            .count();
        println!(
            "AKPK: version={} header={}B entries={} (BNK={}, WEM={}, EXT={})",
            ak.version,
            ak.header_size,
            ak.entries.len(),
            n_bnk,
            n_wem,
            n_ext
        );
    } else if head.starts_with(b"BKHD") {
        let raw = fs::read(&path)?;
        let bnk = parse_bnk(&raw)?;
        println!(
            "BNK: version={} bank_id={} chunks={:?} wems={}",
            bnk.version,
            bnk.bank_id,
            bnk.chunks,
            bnk.entries.len()
        );
    } else if head.starts_with(og_core::audio_map::OZAM_MAGIC) {
        let amap = load_ozam(&path)?;
        println!(
            "OZAM: paths={} ext_keys={} wem_keys={} languages={:?}",
            amap.paths.len(),
            amap.ext_keys.len(),
            amap.wem_keys.len(),
            amap.languages
        );
    }

    if hex_bytes > 0 {
        let mut fh = BufReader::new(File::open(&path)?);
        let mut buf = vec![0u8; hex_bytes];
        let n = fh.read(&mut buf)?;
        buf.truncate(n);
        println!("\n{}", format_hex_dump(&buf, 0));
    }
    Ok(())
}

fn cmd_pck_list(args: &[String]) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut map_path: Option<PathBuf> = None;
    let mut limit: usize = 25;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--map" => map_path = Some(PathBuf::from(require_arg(args, &mut i, "--map")?)),
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--json" => as_json = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let pck_path =
        file.ok_or_else(|| OzError::InvalidFormat("pck-list requires <file.pck>".into()))?;
    let amap = match &map_path {
        Some(mp) => Some(load_ozam(mp)?),
        None => None,
    };

    let t0 = Instant::now();
    let ak = parse_akpk(&pck_path)?;
    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;

    if as_json {
        let entries: Vec<_> = ak
            .entries
            .iter()
            .map(|e| {
                json!({
                    "type": e.kind.as_type_str(),
                    "name": e.name,
                    "id": e.id.to_string(),
                    "offset": e.offset,
                    "size": e.size,
                    "lang_id": e.lang_id,
                })
            })
            .collect();
        println!(
            "{}",
            serde_json::to_string(&json!({
                "header_size": ak.header_size,
                "version": ak.version,
                "lang_map_size": ak.lang_map_size,
                "bnk_table_size": ak.bnk_table_size,
                "wem_table_size": ak.wem_table_size,
                "ext_table_size": ak.ext_table_size,
                "entries": entries,
            }))?
        );
        return Ok(());
    }

    let mut n_bnk = 0usize;
    let mut n_wem = 0usize;
    let mut n_ext = 0usize;
    for e in &ak.entries {
        match e.kind {
            AkpkEntryKind::Bnk => n_bnk += 1,
            AkpkEntryKind::Wem => n_wem += 1,
            AkpkEntryKind::Ext => n_ext += 1,
        }
    }
    println!(
        "PCK {}: entries={} (BNK={}, WEM={}, EXT={}) parsed in {dt_ms:.2} ms",
        pck_path.display(),
        ak.entries.len(),
        n_bnk,
        n_wem,
        n_ext
    );

    let show = if limit == 0 {
        ak.entries.len()
    } else {
        limit.min(ak.entries.len())
    };
    for e in &ak.entries[..show] {
        let mapped = amap.as_ref().and_then(|m| {
            let k = if e.kind == AkpkEntryKind::Ext {
                format!("{:016x}", e.id)
            } else {
                e.id.to_string()
            };
            m.get_key(&k)
        });
        match mapped {
            Some((rel, lang)) if !lang.is_empty() => println!(
                "  [{}] {} ({}, off=0x{:x}) -> {}/{}",
                e.kind.as_type_str(),
                e.name,
                human_size(u64::from(e.size)),
                e.offset,
                lang,
                rel
            ),
            Some((rel, _)) => println!(
                "  [{}] {} ({}, off=0x{:x}) -> {}",
                e.kind.as_type_str(),
                e.name,
                human_size(u64::from(e.size)),
                e.offset,
                rel
            ),
            None => println!(
                "  [{}] {} ({}, off=0x{:x})",
                e.kind.as_type_str(),
                e.name,
                human_size(u64::from(e.size)),
                e.offset
            ),
        }
    }
    Ok(())
}

fn collect_files_with_ext(path: &Path, ext: &str, out: &mut Vec<PathBuf>) {
    if path.is_file() {
        if path
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case(ext))
        {
            out.push(path.to_path_buf());
        }
        return;
    }
    if let Ok(rd) = fs::read_dir(path) {
        let mut entries: Vec<PathBuf> = rd.filter_map(|e| e.ok().map(|d| d.path())).collect();
        entries.sort();
        for p in entries {
            collect_files_with_ext(&p, ext, out);
        }
    }
}

fn cmd_pck_extract(args: &[String]) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut map_path: Option<PathBuf> = None;
    let mut ext_only = false;
    let mut decode_wav = false;
    let mut extract_bnk = false;
    let mut layout = String::new();
    let mut limit: usize = 0;
    let mut multi_pck = false;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--map" => map_path = Some(PathBuf::from(require_arg(args, &mut i, "--map")?)),
            "--layout" => layout = require_arg(args, &mut i, "--layout")?.to_ascii_lowercase(),
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--multi-pck" => multi_pck = true,
            "--json" => as_json = true,
            "--ext-only" => ext_only = true,
            "--wav" => decode_wav = true,
            "--extract-bnk" => extract_bnk = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let pck_path =
        file.ok_or_else(|| OzError::InvalidFormat("pck-extract requires <file.pck|.bnk>".into()))?;
    let out =
        out_dir.ok_or_else(|| OzError::InvalidFormat("pck-extract requires --out <dir>".into()))?;
    let amap: Option<AudioMap> = match &map_path {
        Some(mp) => Some(load_ozam(mp)?),
        None => None,
    };

    if layout == "openzenless" || layout == "opengacha" {
        let t0 = Instant::now();
        let st = extract_pck_openzenless(
            &pck_path,
            &out,
            amap.as_ref(),
            &PckExtractOptions {
                limit,
                multi_pck,
                extract_bnk,
                decode_wav,
            },
        )?;
        let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
        if as_json {
            println!(
                "{}",
                serde_json::to_string(&json!({
                    "stats": st,
                    "elapsed_ms": elapsed_ms,
                }))?
            );
        } else {
            println!(
                "Extracted {} entries (+{} .bnk WEMs, mapped={}, wav_decoded={}, wav_failed={}) in {elapsed_ms:.1} ms",
                st.entries_extracted, st.bnk_wems, st.mapped, st.wav_decoded, st.wav_failed
            );
        }
        return Ok(());
    }

    let t0 = Instant::now();
    let stats = extract_pck_entries(&pck_path, &out, amap.as_ref(), ext_only)?;

    let mut bnk_wems = 0usize;
    if extract_bnk {
        let mut bnks = Vec::new();
        collect_files_with_ext(&out, "bnk", &mut bnks);
        for bnk_p in bnks {
            let Ok(raw_bnk) = fs::read(&bnk_p) else {
                continue;
            };
            let Ok(wems) = extract_bnk_wems(&raw_bnk) else {
                continue;
            };
            if wems.is_empty() {
                continue;
            }
            let stem = bnk_p
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("SoundBank");
            let sub_dir = bnk_p.parent().unwrap_or(&out).join(stem);
            fs::create_dir_all(&sub_dir)?;
            for (wid, wbytes) in wems {
                fs::write(sub_dir.join(format!("{wid}.wem")), wbytes)?;
                bnk_wems += 1;
            }
        }
    }

    let mut wav_msg = String::new();
    if decode_wav {
        let mut wems = Vec::new();
        collect_files_with_ext(&out, "wem", &mut wems);
        if !wems.is_empty() {
            let jobs: Vec<(PathBuf, PathBuf)> = wems
                .into_iter()
                .map(|p| {
                    let dst = p.with_extension("wav");
                    (p, dst)
                })
                .collect();
            let ws = decode_wem_files_parallel(&jobs, true);
            wav_msg = format!(
                ", wav_decoded={} failed={} ({:.2} ms)",
                ws.decoded, ws.failed, ws.elapsed_ms
            );
        }
    }

    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;
    println!(
        "Extracted {} files ({} mapped, {} unmapped, bnk_wems={bnk_wems}, {}{wav_msg}) to {} in {dt_ms:.2} ms",
        stats.extracted,
        stats.mapped,
        stats.unmapped,
        human_size(stats.bytes_written),
        out.display()
    );
    Ok(())
}

fn cmd_wem_decode(args: &[String]) -> Result<()> {
    let mut inputs: Vec<PathBuf> = Vec::new();
    let mut out_path: Option<PathBuf> = None;
    let mut jobs_tsv: Option<PathBuf> = None;
    let mut delete_wem = false;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--jobs" => jobs_tsv = Some(PathBuf::from(require_arg(args, &mut i, "--jobs")?)),
            "--delete-wem" => delete_wem = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => inputs.push(PathBuf::from(pos)),
        }
        i += 1;
    }

    if let Some(tsv) = jobs_tsv {
        let raw = fs::read_to_string(&tsv)?;
        let mut jobs: Vec<(PathBuf, PathBuf)> = Vec::new();
        for line in raw.lines() {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            let mut parts = trimmed.splitn(2, '\t');
            let src = parts.next().unwrap_or("").trim();
            let dst = parts.next().unwrap_or("").trim();
            if src.is_empty() {
                continue;
            }
            let src_p = PathBuf::from(src);
            let dst_p = if dst.is_empty() {
                src_p.with_extension("wav")
            } else {
                PathBuf::from(dst)
            };
            jobs.push((src_p, dst_p));
        }
        let stats = decode_wem_files_parallel(&jobs, delete_wem);
        println!(
            "Decoded {} WEM -> WAV (failed={}) in {:.2} ms",
            stats.decoded, stats.failed, stats.elapsed_ms
        );
        if stats.decoded == 0 && stats.failed > 0 {
            return Err(OzError::InvalidFormat(format!(
                "All {} WEM decode job(s) failed",
                stats.failed
            )));
        }
        return Ok(());
    }

    if inputs.is_empty() {
        return Err(OzError::InvalidFormat(
            "wem-decode requires <in.wem_or_dir>... or --jobs <tsv>".into(),
        ));
    }

    if inputs.len() == 1 && inputs[0].is_file() {
        let src = &inputs[0];
        let dst = match out_path {
            Some(ref p)
                if p.extension()
                    .and_then(|e| e.to_str())
                    .is_some_and(|e| e.eq_ignore_ascii_case("wav")) =>
            {
                p.clone()
            }
            Some(ref dir) => {
                fs::create_dir_all(dir)?;
                dir.join(
                    src.file_stem()
                        .and_then(|s| s.to_str())
                        .unwrap_or("decoded"),
                )
                .with_extension("wav")
            }
            None => src.with_extension("wav"),
        };
        let t0 = Instant::now();
        let raw = fs::read(src)?;
        let wav = decode_wem_to_wav(&raw)?;
        if let Some(par) = dst.parent() {
            fs::create_dir_all(par)?;
        }
        fs::write(&dst, &wav)?;
        if delete_wem && dst != *src {
            let _ = fs::remove_file(src);
        }
        println!(
            "Decoded {} -> {} ({}) in {:.2} ms",
            src.display(),
            dst.display(),
            human_size(wav.len() as u64),
            t0.elapsed().as_secs_f64() * 1000.0
        );
        return Ok(());
    }

    let mut wems: Vec<PathBuf> = Vec::new();
    for inp in &inputs {
        collect_files_with_ext(inp, "wem", &mut wems);
    }
    if wems.is_empty() {
        return Err(OzError::InvalidFormat(
            "No .wem files found in inputs".into(),
        ));
    }
    if let Some(ref dir) = out_path {
        fs::create_dir_all(dir)?;
    }
    let jobs: Vec<(PathBuf, PathBuf)> = wems
        .into_iter()
        .map(|src| {
            let dst = match out_path {
                Some(ref dir) => dir
                    .join(
                        src.file_stem()
                            .and_then(|s| s.to_str())
                            .unwrap_or("decoded"),
                    )
                    .with_extension("wav"),
                None => src.with_extension("wav"),
            };
            (src, dst)
        })
        .collect();
    let stats = decode_wem_files_parallel(&jobs, delete_wem);
    println!(
        "Decoded {} WEM -> WAV (failed={}) in {:.2} ms",
        stats.decoded, stats.failed, stats.elapsed_ms
    );
    if stats.decoded == 0 && stats.failed > 0 {
        return Err(OzError::InvalidFormat(format!(
            "All {} WEM decode job(s) failed",
            stats.failed
        )));
    }
    Ok(())
}

fn collect_voicedata_files(path: &Path, out: &mut Vec<PathBuf>) {
    if path.is_file() {
        out.push(path.to_path_buf());
        return;
    }
    if let Ok(rd) = fs::read_dir(path) {
        let mut entries: Vec<PathBuf> = rd.filter_map(|e| e.ok().map(|d| d.path())).collect();
        entries.sort();
        for p in entries {
            if p.is_dir() {
                collect_voicedata_files(&p, out);
            } else {
                out.push(p);
            }
        }
    }
}

fn cmd_audio_map(args: &[String]) -> Result<()> {
    let Some(sub) = args.first().map(String::as_str) else {
        return Err(OzError::InvalidFormat(
            "audio-map requires subcommand: stats | lookup | build".into(),
        ));
    };
    let rest = &args[1..];

    match sub {
        "stats" => {
            let mut map_path: Option<PathBuf> = None;
            let mut root_path: Option<PathBuf> = None;
            let mut i = 0;
            while i < rest.len() {
                match rest[i].as_str() {
                    "--map" => map_path = Some(PathBuf::from(require_arg(rest, &mut i, "--map")?)),
                    "--root" => {
                        root_path = Some(PathBuf::from(require_arg(rest, &mut i, "--root")?))
                    }
                    other => {
                        return Err(OzError::InvalidFormat(format!(
                            "Unknown option for audio-map stats: {other}"
                        )));
                    }
                }
                i += 1;
            }
            let mp = map_path.ok_or_else(|| {
                OzError::InvalidFormat("audio-map stats requires --map <ozam>".into())
            })?;
            let t0 = Instant::now();
            let amap = load_ozam(&mp)?;
            let load_ms = t0.elapsed().as_secs_f64() * 1000.0;
            println!(
                "OZAM {}: paths={} ext_keys={} wem_keys={} (loaded in {load_ms:.2} ms)",
                mp.display(),
                amap.paths.len(),
                amap.ext_keys.len(),
                amap.wem_keys.len()
            );

            if let Some(root) = root_path {
                let t1 = Instant::now();
                let scan = scan_audio_pcks(&root);
                let scan_ms = t1.elapsed().as_secs_f64() * 1000.0;
                let matched_ext = scan
                    .ext_hashes
                    .iter()
                    .filter(|h| amap.ext_keys.contains_key(h))
                    .count();
                let matched_wem = scan
                    .wem_ids
                    .iter()
                    .filter(|w| amap.wem_keys.contains_key(&w.to_string()))
                    .count();
                let pct = if !scan.ext_hashes.is_empty() {
                    matched_ext as f64 * 100.0 / scan.ext_hashes.len() as f64
                } else {
                    0.0
                };
                println!(
                    "PCK scan ({} .pck files in {scan_ms:.2} ms): scan_ext={} matched={} ({pct:.2}%) | scan_wem={} wem_mapped={} | sb_pcks={}",
                    scan.pck_count,
                    scan.ext_hashes.len(),
                    matched_ext,
                    scan.wem_ids.len(),
                    matched_wem,
                    scan.soundbank_pcks.len()
                );
            }
            Ok(())
        }
        "lookup" => {
            let mut map_path: Option<PathBuf> = None;
            let mut keys: Vec<String> = Vec::new();
            let mut i = 0;
            while i < rest.len() {
                match rest[i].as_str() {
                    "--map" => map_path = Some(PathBuf::from(require_arg(rest, &mut i, "--map")?)),
                    s if s.starts_with('-') => {
                        return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
                    }
                    pos => keys.push(pos.to_string()),
                }
                i += 1;
            }
            let mp = map_path.ok_or_else(|| {
                OzError::InvalidFormat("audio-map lookup requires --map <ozam>".into())
            })?;
            if keys.is_empty() {
                return Err(OzError::InvalidFormat(
                    "audio-map lookup requires at least one key".into(),
                ));
            }
            let amap = load_ozam(&mp)?;
            for k in &keys {
                match amap.get_key(k) {
                    Some((rel, lang)) => println!("{k} -> [{lang}] {rel}"),
                    None => println!("{k} -> (not found)"),
                }
            }
            Ok(())
        }
        "build" => {
            let mut sources: Vec<PathBuf> = Vec::new();
            let mut out_path: Option<PathBuf> = None;
            let mut root_path: Option<PathBuf> = None;
            let mut i = 0;
            while i < rest.len() {
                match rest[i].as_str() {
                    "--voicedata" => {
                        sources.push(PathBuf::from(require_arg(rest, &mut i, "--voicedata")?))
                    }
                    "--out" => out_path = Some(PathBuf::from(require_arg(rest, &mut i, "--out")?)),
                    "--root" => {
                        root_path = Some(PathBuf::from(require_arg(rest, &mut i, "--root")?))
                    }
                    other => {
                        return Err(OzError::InvalidFormat(format!(
                            "Unknown option for audio-map build: {other}"
                        )));
                    }
                }
                i += 1;
            }
            if sources.is_empty() && root_path.is_none() {
                return Err(OzError::InvalidFormat(
                    "audio-map build requires --root <game_root> or --voicedata <file_or_dir>"
                        .into(),
                ));
            }
            let out = out_path.ok_or_else(|| {
                OzError::InvalidFormat("audio-map build requires --out <ozam>".into())
            })?;

            let t0 = Instant::now();
            let amap = if sources.is_empty() {
                let root = root_path.as_ref().unwrap();
                build_audio_map_from_game_root(root)?
            } else {
                let mut files = Vec::new();
                for s in &sources {
                    collect_voicedata_files(s, &mut files);
                }
                let mut all_entries = Vec::new();
                let mut all_events = Vec::new();
                for f in &files {
                    let raw = fs::read(f)?;
                    let vd = parse_voicedata_text(&raw);
                    all_entries.extend(vd.entries);
                    all_events.extend(vd.all_external_events);
                }

                let (local_ext, local_wem, sb_pcks, ev_map) = if let Some(root) = &root_path {
                    let scan = scan_audio_pcks(root);
                    let ev = harvest_event_names(&resolve_files_root(root), &all_events);
                    (scan.ext_hashes, scan.wem_ids, scan.soundbank_pcks, Some(ev))
                } else {
                    (FastU64Set::default(), HashSet::new(), Vec::new(), None)
                };

                build_audio_map_from_records(
                    &all_entries,
                    &all_events,
                    &local_ext,
                    &local_wem,
                    &sb_pcks,
                    ev_map.as_ref(),
                )
            };
            amap.save_ozam(&out)?;
            let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;
            println!(
                "Built {} in {dt_ms:.2} ms: paths={} ext_keys={} wem_keys={} meta={}",
                out.display(),
                amap.paths.len(),
                amap.ext_keys.len(),
                amap.wem_keys.len(),
                serde_json::Value::Object(amap.meta)
            );
            Ok(())
        }
        other => Err(OzError::InvalidFormat(format!(
            "Unknown audio-map subcommand: {other}"
        ))),
    }
}

fn parse_json_u64_id(v: &serde_json::Value) -> Option<u64> {
    match v {
        serde_json::Value::Number(n) => n.as_u64().or_else(|| n.as_i64().map(|x| x as u64)),
        serde_json::Value::String(s) => {
            let t = s.trim();
            if t.is_empty() {
                return None;
            }
            if let Some(hex) = t.strip_prefix("0x").or_else(|| t.strip_prefix("0X")) {
                u64::from_str_radix(hex, 16).ok()
            } else {
                t.parse::<u64>()
                    .ok()
                    .or_else(|| t.parse::<i64>().ok().map(|x| x as u64))
            }
        }
        _ => None,
    }
}

fn collect_json_u64_ids(arr: Option<&serde_json::Value>) -> Vec<u64> {
    let mut out = Vec::new();
    if let Some(serde_json::Value::Array(items)) = arr {
        for item in items {
            if let Some(id) = parse_json_u64_id(item) {
                out.push(id);
            }
        }
    }
    out
}

fn map_index_bhashes_to_names(
    res: &NapResDat,
    idx_jsonl: &Path,
    target_bhashes: &HashSet<u64>,
) -> Result<BTreeMap<String, Vec<String>>> {
    use std::collections::BTreeSet;
    use std::io::BufRead;

    let mut mapped: HashMap<u64, BTreeSet<String>> = HashMap::new();
    if target_bhashes.is_empty() || !idx_jsonl.is_file() {
        return Ok(BTreeMap::new());
    }
    let f = File::open(idx_jsonl)?;
    let reader = BufReader::with_capacity(1 << 20, f);
    for line_res in reader.lines() {
        let line = line_res?;
        if !(line.contains("\"Texture2D\"")
            || line.contains("\"Mesh\"")
            || line.contains("\"AnimationClip\"")
            || line.contains("\"Material\""))
        {
            continue;
        }
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&line) else {
            continue;
        };
        let ty = v.get("type").and_then(serde_json::Value::as_str).unwrap_or("");
        if !matches!(ty, "Texture2D" | "Mesh" | "AnimationClip" | "Material") {
            continue;
        }
        let nm = v
            .get("name")
            .and_then(serde_json::Value::as_str)
            .unwrap_or("")
            .trim()
            .to_lowercase();
        if nm.is_empty() {
            continue;
        }
        let Some(key_u64) = v.get("key").and_then(parse_json_u64_id) else {
            continue;
        };
        let matched = if target_bhashes.contains(&key_u64) {
            Some(key_u64)
        } else if let Some(&bi) = res.ph_to_bundle.get(&key_u64) {
            let bidx = bi as usize;
            if bidx < res.n_bundles {
                let bh = res.bundles[bidx].bundle_hash_name;
                if target_bhashes.contains(&bh) {
                    Some(bh)
                } else {
                    None
                }
            } else {
                None
            }
        } else {
            None
        };
        if let Some(bh) = matched {
            mapped.entry(bh).or_default().insert(nm);
        }
    }
    let mut out = BTreeMap::new();
    for (bh, set) in mapped {
        out.insert(bh.to_string(), set.into_iter().collect());
    }
    Ok(out)
}

fn cmd_res_dat(args: &[String]) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut extract_out: Option<PathBuf> = None;
    let mut resolve_file: Option<PathBuf> = None;
    let mut resolve_paths: Vec<u64> = Vec::new();
    let mut resolve_bundles: Vec<u64> = Vec::new();
    let mut include_deps = true;
    let mut max_hops: Option<usize> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--extract-out" => {
                extract_out = Some(PathBuf::from(require_arg(args, &mut i, "--extract-out")?))
            }
            "--resolve-file" => {
                resolve_file = Some(PathBuf::from(require_arg(args, &mut i, "--resolve-file")?))
            }
            "--resolve-path" => {
                resolve_paths.push(parse_u64_id(require_arg(args, &mut i, "--resolve-path")?)?)
            }
            "--resolve-bundle" => resolve_bundles.push(parse_u64_id(require_arg(
                args,
                &mut i,
                "--resolve-bundle",
            )?)?),
            "--hops" => {
                max_hops = Some(
                    require_arg(args, &mut i, "--hops")?
                        .parse::<usize>()
                        .map_err(|e| OzError::InvalidFormat(format!("Invalid --hops: {e}")))?,
                );
            }
            "--no-deps" => include_deps = false,
            "--json" => as_json = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let path = file.ok_or_else(|| OzError::InvalidFormat("res-dat requires <file.dat|.blk>".into()))?;
    let raw = fs::read(&path)?;
    let t0 = Instant::now();
    let (res, extracted_slice): (NapResDat, Vec<u8>) = match NapResDat::parse(&raw) {
        Ok(parsed) => (parsed, raw),
        Err(direct_err) => {
            let bundles = parse_any_bundle(&raw, GameProfile::ZenlessZoneZero).map_err(|_| direct_err)?;
            let mut found: Option<(NapResDat, Vec<u8>)> = None;
            'outer: for bundle in &bundles {
                for entry in &bundle.files {
                    let Ok(sf) = SerializedFile::parse_with_profile(&entry.data, GameProfile::ZenlessZoneZero) else {
                        continue;
                    };
                    let mut objs: Vec<_> = sf.objects.iter().collect();
                    objs.sort_unstable_by(|a, b| b.byte_size.cmp(&a.byte_size));
                    for obj in objs {
                        if obj.byte_size < 16 {
                            break;
                        }
                        let Some(slice) = sf.object_slice(&entry.data, obj) else {
                            continue;
                        };
                        if let Ok(parsed) = NapResDat::parse(slice) {
                            found = Some((parsed, slice.to_vec()));
                            break 'outer;
                        }
                        if slice.len() > 20 {
                            let name_len =
                                i32::from_le_bytes([slice[0], slice[1], slice[2], slice[3]]);
                            if name_len >= 0 && name_len <= 128 {
                                // Skip Unity NamedObject header + aligned name + raw byte array if wrapped as TextAsset
                                let mut cur = (4 + name_len as usize + 3) & !3;
                                if cur + 4 <= slice.len() {
                                    let blen = u32::from_le_bytes([
                                        slice[cur],
                                        slice[cur + 1],
                                        slice[cur + 2],
                                        slice[cur + 3],
                                    ]) as usize;
                                    cur += 4;
                                    if blen >= 16 && cur + blen <= slice.len() {
                                        let inner = &slice[cur..cur + blen];
                                        if let Ok(parsed) = NapResDat::parse(inner) {
                                            found = Some((parsed, inner.to_vec()));
                                            break 'outer;
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            found.ok_or_else(|| {
                OzError::InvalidFormat(format!(
                    "No valid NapAssetBundleIndexAsset (Res.dat) object found inside {}",
                    path.display()
                ))
            })?
        }
    };
    if let Some(dest) = extract_out {
        if let Some(par) = dest.parent() {
            if !par.as_os_str().is_empty() {
                fs::create_dir_all(par)?;
            }
        }
        let tmp_dest = dest.with_extension("dat.tmp");
        fs::write(&tmp_dest, &extracted_slice)?;
        og_core::atomic_replace_file(&tmp_dest, &dest)?;
    }
    let parse_ms = t0.elapsed().as_secs_f64() * 1000.0;

    if let Some(req_path) = resolve_file {
        let req_raw = fs::read_to_string(&req_path)?;
        let req: serde_json::Value = serde_json::from_str(&req_raw)?;
        let default_deps = req
            .get("include_deps")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(include_deps);
        let default_hops = match req.get("hops") {
            Some(serde_json::Value::Number(n)) => n.as_u64().map(|v| v as usize),
            Some(serde_json::Value::Null) => None,
            _ => max_hops,
        };
        let map_idx = req
            .get("map_index_jsonl")
            .and_then(serde_json::Value::as_str)
            .filter(|s| !s.is_empty())
            .map(PathBuf::from);
        let t1 = Instant::now();
        if let Some(queries) = req.get("queries").and_then(serde_json::Value::as_array) {
            let mut results = serde_json::Map::new();
            let mut all_bhs: HashSet<u64> = HashSet::new();
            for q in queries {
                let qid = q
                    .get("id")
                    .and_then(serde_json::Value::as_str)
                    .unwrap_or("")
                    .to_string();
                let phs = collect_json_u64_ids(q.get("path_hashes"));
                let bhs = collect_json_u64_ids(q.get("bundle_hashes"));
                let deps = q
                    .get("include_deps")
                    .and_then(serde_json::Value::as_bool)
                    .unwrap_or(default_deps);
                let hops = match q.get("hops") {
                    Some(serde_json::Value::Number(n)) => n.as_u64().map(|v| v as usize),
                    Some(serde_json::Value::Null) => None,
                    _ => default_hops,
                };
                let (blks, bhashes) = res.resolve_blks_and_bundles(&phs, &bhs, deps, hops);
                for &bh in &bhashes {
                    all_bhs.insert(bh);
                }
                let bh_strs: Vec<String> = bhashes.into_iter().map(|h| h.to_string()).collect();
                results.insert(
                    qid,
                    json!({ "blks": blks, "bundle_hashes": bh_strs }),
                );
            }
            let bh_to_names = if let Some(idxp) = map_idx {
                map_index_bhashes_to_names(&res, &idxp, &all_bhs)?
            } else {
                BTreeMap::new()
            };
            let res_ms = t1.elapsed().as_secs_f64() * 1000.0;
            println!(
                "{}",
                serde_json::to_string(&json!({
                    "stats": res.stats(),
                    "parse_ms": parse_ms,
                    "resolve_ms": res_ms,
                    "results": results,
                    "bh_to_names": bh_to_names,
                }))?
            );
            return Ok(());
        } else {
            let phs = collect_json_u64_ids(req.get("path_hashes"));
            let bhs = collect_json_u64_ids(req.get("bundle_hashes"));
            let (blks, bhashes) = res.resolve_blks_and_bundles(&phs, &bhs, default_deps, default_hops);
            let bh_set: HashSet<u64> = bhashes.iter().copied().collect();
            let bh_to_names = if let Some(idxp) = map_idx {
                map_index_bhashes_to_names(&res, &idxp, &bh_set)?
            } else {
                BTreeMap::new()
            };
            let bh_strs: Vec<String> = bhashes.into_iter().map(|h| h.to_string()).collect();
            let res_ms = t1.elapsed().as_secs_f64() * 1000.0;
            println!(
                "{}",
                serde_json::to_string(&json!({
                    "stats": res.stats(),
                    "parse_ms": parse_ms,
                    "resolve_ms": res_ms,
                    "blks": blks,
                    "bundle_hashes": bh_strs,
                    "bh_to_names": bh_to_names,
                }))?
            );
            return Ok(());
        }
    }

    if as_json {
        let t1 = Instant::now();
        let (blks, bhashes) = if !resolve_paths.is_empty() || !resolve_bundles.is_empty() {
            res.resolve_blks_and_bundles(&resolve_paths, &resolve_bundles, include_deps, max_hops)
        } else {
            (Vec::new(), Vec::new())
        };
        let bh_strs: Vec<String> = bhashes.into_iter().map(|h| h.to_string()).collect();
        let res_ms = t1.elapsed().as_secs_f64() * 1000.0;
        println!(
            "{}",
            serde_json::to_string(&json!({
                "stats": res.stats(),
                "parse_ms": parse_ms,
                "resolve_ms": res_ms,
                "blks": blks,
                "bundle_hashes": bh_strs,
            }))?
        );
        return Ok(());
    }

    println!(
        "Res.dat {}: stride={} assets={} bundles={} blocks={} children={} bytes={} (parsed in {parse_ms:.2} ms)",
        path.display(),
        res.bundle_stride,
        res.n_assets,
        res.n_bundles,
        res.n_blocks,
        res.n_children,
        extracted_slice.len()
    );

    if !resolve_paths.is_empty() || !resolve_bundles.is_empty() {
        let t1 = Instant::now();
        let (blks, _) =
            res.resolve_blks_and_bundles(&resolve_paths, &resolve_bundles, include_deps, max_hops);
        let res_ms = t1.elapsed().as_secs_f64() * 1000.0;
        println!(
            "Resolved {} .blk file(s) (include_deps={include_deps}) in {res_ms:.3} ms:",
            blks.len()
        );
        for b in blks {
            println!("  {b}");
        }
    }
    Ok(())
}

fn cmd_textmap(args: &[String], profile: GameProfile) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut search: Option<String> = None;
    let mut limit: usize = 25;
    let mut out_path: Option<PathBuf> = None;
    let mut detect_english = false;
    let mut catalog_names_out: Option<PathBuf> = None;
    let mut blk_rel = String::new();
    let mut export_subtitles_dir: Option<PathBuf> = None;
    let mut json_kv_out: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--search" => {
                search = Some(require_arg(args, &mut i, "--search")?.to_ascii_lowercase())
            }
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--detect-english" => detect_english = true,
            "--catalog-names" => {
                catalog_names_out = Some(PathBuf::from(require_arg(args, &mut i, "--catalog-names")?))
            }
            "--blk-rel" => blk_rel = require_arg(args, &mut i, "--blk-rel")?.to_string(),
            "--export-subtitles" => {
                export_subtitles_dir = Some(PathBuf::from(require_arg(args, &mut i, "--export-subtitles")?))
            }
            "--json-kv" => json_kv_out = Some(PathBuf::from(require_arg(args, &mut i, "--json-kv")?)),
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let path = file.ok_or_else(|| OzError::InvalidFormat("textmap requires <file.bin_or_blk>".into()))?;
    let raw = fs::read(&path)?;
    let t0 = Instant::now();
    let parse_lim = if detect_english { 5 } else { 0 };
    let entries = if path
        .extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| e.eq_ignore_ascii_case("blk") || e.eq_ignore_ascii_case("bundle") || e.eq_ignore_ascii_case("unity3d"))
    {
        let mut best: Vec<(String, String)> = Vec::new();
        for b in parse_any_bundle(&raw, profile)? {
            for f in &b.files {
                if f.path.ends_with(".resS") || f.path.ends_with(".resource") {
                    continue;
                }
                let Ok(sf) = SerializedFile::parse_with_profile(&f.data, profile) else {
                    continue;
                };
                for ta in sf.extract_text_assets(&f.data) {
                    if detect_english && ta.data.len() < 5_000_000 {
                        continue;
                    }
                    if (catalog_names_out.is_some() || export_subtitles_dir.is_some() || json_kv_out.is_some())
                        && ta.data.len() < 1_000_000
                    {
                        continue;
                    }
                    let cand = parse_zzz_flatbuffer_textmap(&ta.data, parse_lim);
                    if cand.len() > best.len() {
                        best = cand;
                    }
                }
            }
        }
        best
    } else {
        parse_zzz_flatbuffer_textmap(&raw, parse_lim)
    };
    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;

    if detect_english {
        println!(
            "{}",
            serde_json::to_string(&json!({
                "is_english": is_english_textmap_sample(&entries),
                "sample_count": entries.len(),
                "elapsed_ms": dt_ms,
            }))?
        );
        return Ok(());
    }

    if let Some(cat_out) = catalog_names_out {
        if entries.is_empty() {
            return Err(OzError::InvalidFormat("No TextMap entries decoded".into()));
        }
        let doc = build_textmap_catalog_names(&entries, &blk_rel);
        if let Some(par) = cat_out.parent() {
            if !par.as_os_str().is_empty() {
                fs::create_dir_all(par)?;
            }
        }
        let tmp = cat_out.with_file_name(format!(
            "{}.tmp",
            cat_out.file_name().and_then(|s| s.to_str()).unwrap_or("oz_textmap_names.json")
        ));
        fs::write(&tmp, to_python_json_pretty_ascii(&doc))?;
        og_core::atomic_replace_file(&tmp, &cat_out)?;
        println!(
            "{}",
            serde_json::to_string(&json!({
                "out": cat_out.display().to_string(),
                "total_text_entries": doc["total_text_entries"],
                "cutscene_subtitle_count": doc["cutscene_subtitle_count"],
                "wengines": doc["wengines"].as_object().map_or(0, |m| m.len()),
                "avatars": doc["avatars"].as_object().map_or(0, |m| m.len()),
                "elapsed_ms": dt_ms,
            }))?
        );
        return Ok(());
    }

    if let Some(sub_dir) = export_subtitles_dir {
        if entries.is_empty() {
            return Err(OzError::InvalidFormat("No TextMap entries decoded".into()));
        }
        let (cs_total, dlg_total) = export_subtitles_from_entries(&entries, &sub_dir)?;
        println!(
            "{}",
            serde_json::to_string(&json!({
                "cutscene_lines": cs_total,
                "dialogue_lines": dlg_total,
                "elapsed_ms": dt_ms,
            }))?
        );
        return Ok(());
    }

    if let Some(kv_out) = json_kv_out {
        if entries.is_empty() {
            return Err(OzError::InvalidFormat("No TextMap entries decoded".into()));
        }
        let mut sorted_kv: BTreeMap<&str, &str> = BTreeMap::new();
        for (k, v) in &entries {
            sorted_kv.insert(k.as_str(), v.as_str());
        }
        if let Some(par) = kv_out.parent() {
            if !par.as_os_str().is_empty() {
                fs::create_dir_all(par)?;
            }
        }
        let tmp = kv_out.with_file_name(format!(
            "{}.tmp",
            kv_out.file_name().and_then(|s| s.to_str()).unwrap_or("textmap_en.json")
        ));
        fs::write(&tmp, serde_json::to_vec_pretty(&sorted_kv)?)?;
        og_core::atomic_replace_file(&tmp, &kv_out)?;
        println!(
            "{}",
            serde_json::to_string(&json!({
                "out": kv_out.display().to_string(),
                "count": sorted_kv.len(),
                "elapsed_ms": dt_ms,
            }))?
        );
        return Ok(());
    }

    let mut map: HashMap<&str, &str> = HashMap::with_capacity(entries.len());
    for (k, v) in &entries {
        map.insert(k.as_str(), v.as_str());
    }
    println!(
        "TextMap {}: {} rows ({} unique keys) decoded in {dt_ms:.2} ms",
        path.display(),
        entries.len(),
        map.len()
    );

    let mut matched: Vec<(&str, &str)> = Vec::new();
    for (k, v) in &entries {
        if let Some(q) = &search {
            if !k.to_ascii_lowercase().contains(q) && !v.to_ascii_lowercase().contains(q) {
                continue;
            }
        }
        matched.push((k.as_str(), v.as_str()));
    }
    if let Some(out) = &out_path {
        if let Some(par) = out.parent() {
            if !par.as_os_str().is_empty() {
                fs::create_dir_all(par)?;
            }
        }
        let is_srt = out
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("srt"));
        let slice = if limit > 0 {
            &matched[..limit.min(matched.len())]
        } else {
            &matched[..]
        };
        if is_srt {
            let mut body = String::new();
            for (idx, (k, v)) in slice.iter().enumerate() {
                body.push_str(&format!("{}\n00:00:00,000 --> 00:00:05,000\n[{k}] {v}\n\n", idx + 1));
            }
            fs::write(out, body)?;
        } else {
            let rows: Vec<_> = slice.iter().map(|(k, v)| json!({"id": k, "text": v})).collect();
            fs::write(out, serde_json::to_string_pretty(&rows)?)?;
        }
        println!("Wrote {} row(s) -> {}", slice.len(), out.display());
        return Ok(());
    }

    let n_show = if limit == 0 {
        matched.len()
    } else {
        limit.min(matched.len())
    };
    for (k, v) in &matched[..n_show] {
        println!("  {k} = {v}");
    }
    Ok(())
}

fn cmd_sophon(args: &[String]) -> Result<()> {
    if args.first().map(String::as_str) == Some("verify") {
        let mut root: Option<PathBuf> = None;
        let mut jobs_file: Option<PathBuf> = None;
        let mut i = 1usize;
        while i < args.len() {
            match args[i].as_str() {
                "--root" => root = Some(PathBuf::from(require_arg(args, &mut i, "--root")?)),
                "--jobs" => jobs_file = Some(PathBuf::from(require_arg(args, &mut i, "--jobs")?)),
                s => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
            }
            i += 1;
        }
        let root_p =
            root.ok_or_else(|| OzError::InvalidFormat("sophon verify requires --root <dir>".into()))?;
        let jobs_p = jobs_file
            .ok_or_else(|| OzError::InvalidFormat("sophon verify requires --jobs <tsv>".into()))?;
        let text = fs::read_to_string(&jobs_p)?;
        let mut items = Vec::new();
        for line in text.lines() {
            if line.trim().is_empty() {
                continue;
            }
            let mut cols = line.split('\t');
            let rel = cols.next().unwrap_or("").trim();
            let sz_s = cols.next().unwrap_or("0").trim();
            let md5 = cols.next().unwrap_or("").trim();
            if rel.is_empty() {
                continue;
            }
            let expected_size = sz_s.parse::<u64>().unwrap_or(0);
            items.push(SophonVerifyItem {
                rel_path: rel.to_string(),
                expected_size,
                expected_md5: md5.to_string(),
            });
        }
        let report = verify_sophon_files_parallel(&root_p, &items);
        println!("{}", serde_json::to_string(&report)?);
        return Ok(());
    }

    let mut file: Option<PathBuf> = None;
    let mut filter: Option<String> = None;
    let mut limit: usize = 20;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--filter" => {
                filter = Some(require_arg(args, &mut i, "--filter")?.to_ascii_lowercase())
            }
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            "--json" => as_json = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let path =
        file.ok_or_else(|| OzError::InvalidFormat("sophon requires <manifest.pb>".into()))?;
    let raw = fs::read(&path)?;
    let t0 = Instant::now();
    let assets = decode_sophon_manifest(&raw)?;
    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;

    if as_json {
        if let Some(q) = &filter {
            let filtered: Vec<_> = assets
                .into_iter()
                .filter(|a| a.name.to_ascii_lowercase().contains(q))
                .collect();
            println!("{}", serde_json::to_string(&filtered)?);
        } else {
            println!("{}", serde_json::to_string(&assets)?);
        }
        return Ok(());
    }

    let n_chunks: usize = assets.iter().map(|a| a.chunks.len()).sum();
    let total_bytes: u64 = assets.iter().map(|a| a.size).sum();
    println!(
        "Sophon {}: assets={} chunks={} total_bytes={} ({}) decoded in {dt_ms:.2} ms",
        path.display(),
        assets.len(),
        n_chunks,
        total_bytes,
        human_size(total_bytes)
    );

    let mut printed = 0usize;
    for a in &assets {
        if let Some(q) = &filter {
            if !a.name.to_ascii_lowercase().contains(q) {
                continue;
            }
        }
        println!(
            "  {} ({}, {} chunks)",
            a.name,
            human_size(a.size),
            a.chunks.len()
        );
        printed += 1;
        if limit > 0 && printed >= limit {
            break;
        }
    }
    Ok(())
}

fn sanitize_blk_rel(rel: &str) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in Path::new(&rel.replace('\\', "/")).components() {
        if let std::path::Component::Normal(seg) = comp {
            out.push(seg);
        }
    }
    out
}

fn cmd_blk_list(args: &[String], profile: GameProfile) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut show_objects = false;
    let mut limit: usize = 25;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--objects" => show_objects = true,
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let path = file.ok_or_else(|| OzError::InvalidFormat("blk-list requires <file.blk>".into()))?;
    let raw = fs::read(&path)?;
    let t0 = Instant::now();
    let bundles = parse_any_bundle(&raw, profile)?;
    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;
    let total_entries: usize = bundles.iter().map(|b| b.files.len()).sum();
    println!(
        "BLK {}: {} bundle(s), {} CAB/resource file(s) decrypted in {dt_ms:.2} ms",
        path.display(),
        bundles.len(),
        total_entries
    );

    for (bi, b) in bundles.iter().enumerate() {
        println!(
            "  Bundle #{bi} [{} @ 0x{:x}, codec={}]: {} file(s)",
            b.signature,
            b.offset,
            if b.is_oodle { "Oodle" } else { "LZ4" },
            b.files.len()
        );
        for f in &b.files {
            println!("    - {} ({})", f.path, human_size(f.data.len() as u64));
            if show_objects && !f.path.ends_with(".resS") && !f.path.ends_with(".resource") {
                match SerializedFile::parse_with_profile(&f.data, profile) {
                    Ok(sf) => {
                        println!(
                            "      SerializedFile v{} ({}, {} objects, {} externals)",
                            sf.version,
                            sf.unity_version.replace('\n', " "),
                            sf.objects.len(),
                            sf.externals.len()
                        );
                        let n_show = if limit == 0 {
                            sf.objects.len()
                        } else {
                            limit.min(sf.objects.len())
                        };
                        for obj in &sf.objects[..n_show] {
                            let cname = class_id_name(obj.class_id);
                            let oname = sf.read_object_name(&f.data, obj);
                            match oname {
                                Some(nm) => println!(
                                    "        [{cname} #{}] {} ({})",
                                    obj.path_id,
                                    nm,
                                    human_size(u64::from(obj.byte_size))
                                ),
                                None => println!(
                                    "        [{cname} #{}] ({})",
                                    obj.path_id,
                                    human_size(u64::from(obj.byte_size))
                                ),
                            }
                        }
                    }
                    Err(e) => println!("      (SerializedFile skipped: {e})"),
                }
            }
        }
    }
    Ok(())
}

fn cmd_blk_unpack(args: &[String], profile: GameProfile) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut text_only = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--text-assets-only" => text_only = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let path =
        file.ok_or_else(|| OzError::InvalidFormat("blk-unpack requires <file.blk>".into()))?;
    let out =
        out_dir.ok_or_else(|| OzError::InvalidFormat("blk-unpack requires --out <dir>".into()))?;

    let t0 = Instant::now();
    let raw = fs::read(&path)?;
    let bundles = parse_any_bundle(&raw, profile)?;
    fs::create_dir_all(&out)?;

    let mut written = 0usize;
    let mut total_bytes = 0u64;
    for b in &bundles {
        for f in &b.files {
            if text_only {
                if f.path.ends_with(".resS") || f.path.ends_with(".resource") {
                    continue;
                }
                let Ok(sf) = SerializedFile::parse_with_profile(&f.data, profile) else {
                    continue;
                };
                for ta in sf.extract_text_assets(&f.data) {
                    let fname = if ta.name.is_empty() {
                        format!("{}.bytes", ta.path_id)
                    } else {
                        ta.name.clone()
                    };
                    let mut rel = sanitize_blk_rel(&fname);
                    if rel.as_os_str().is_empty() {
                        rel = PathBuf::from(format!("{}.bytes", ta.path_id));
                    }
                    let dest = out.join(rel);
                    if let Some(par) = dest.parent() {
                        fs::create_dir_all(par)?;
                    }
                    fs::write(&dest, &ta.data)?;
                    written += 1;
                    total_bytes += ta.data.len() as u64;
                }
            } else {
                let mut rel = sanitize_blk_rel(&f.path);
                if rel.as_os_str().is_empty() {
                    rel = PathBuf::from(format!("bundle_{}.bin", b.offset));
                }
                let dest = out.join(rel);
                if let Some(par) = dest.parent() {
                    fs::create_dir_all(par)?;
                }
                fs::write(&dest, &f.data)?;
                written += 1;
                total_bytes += f.data.len() as u64;
            }
        }
    }
    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;
    println!(
        "Unpacked {written} file(s) ({}) to {} in {dt_ms:.2} ms",
        human_size(total_bytes),
        out.display()
    );
    Ok(())
}

fn sanitize_asset_filename(name: &str, fallback: &str) -> String {
    let mut cleaned = String::with_capacity(name.len().max(fallback.len()));
    for ch in name.chars() {
        if matches!(ch, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|') || ch.is_control() {
            cleaned.push('_');
        } else {
            cleaned.push(ch);
        }
    }
    let trimmed = cleaned.trim_matches(|c: char| c.is_whitespace() || c == '.');
    if trimmed.is_empty() {
        fallback.to_string()
    } else {
        trimmed.to_string()
    }
}

fn collect_input_blks(inputs: &[PathBuf]) -> Result<Vec<PathBuf>> {
    let mut out = Vec::new();
    for p in inputs {
        if p.is_file() {
            out.push(p.clone());
        } else if p.is_dir() {
            let mut found = Vec::new();
            collect_voicedata_files(p, &mut found);
            for fp in found {
                if fp
                    .extension()
                    .and_then(|e| e.to_str())
                    .is_some_and(|e| e.eq_ignore_ascii_case("blk"))
                {
                    out.push(fp);
                }
            }
        } else {
            return Err(OzError::InvalidFormat(format!(
                "Input path not found: {}",
                p.display()
            )));
        }
    }
    Ok(out)
}

fn parse_class_filter_csv(csv: &str) -> Result<HashSet<i32>> {
    let mut set = HashSet::new();
    for part in csv.split(',') {
        let p = part.trim();
        if p.is_empty() {
            continue;
        }
        if let Some(cid) = class_id_from_name(p) {
            set.insert(cid);
        } else if let Ok(cid) = p.parse::<i32>() {
            set.insert(cid);
        } else {
            return Err(OzError::InvalidFormat(format!("Unknown Unity type: {p}")));
        }
    }
    Ok(set)
}

fn alloc_unique_path(
    dir: &Path,
    base: &str,
    path_id: i64,
    ext: &str,
    used: &mut HashSet<String>,
) -> PathBuf {
    let cand = if ext.is_empty() {
        base.to_string()
    } else {
        format!("{base}.{ext}")
    };
    let key = format!("{}/{cand}", dir.display());
    if used.insert(key) {
        return dir.join(cand);
    }
    let with_id = if ext.is_empty() {
        format!("{base}_{path_id}")
    } else {
        format!("{base}_{path_id}.{ext}")
    };
    used.insert(format!("{}/{with_id}", dir.display()));
    dir.join(with_id)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ExportMode {
    Convert,
    Raw,
    Json,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum GroupAssets {
    ByType,
    BySource,
}

struct ExportJob {
    cab_idx: usize,
    obj_idx: usize,
    dest: PathBuf,
}

fn export_object_json_doc(
    ws: &UnityWorkspace,
    cab_idx: usize,
    obj: &og_core::unity::UnityObjectInfo,
    oname: &str,
    cpath: Option<&str>,
) -> serde_json::Value {
    let cab = &ws.files[cab_idx];
    let cname = class_id_name(obj.class_id);
    if obj.class_id == 21 {
        if let Ok(mat) = UnityMaterial::parse(&cab.sf, &cab.raw, obj) {
            let mut doc = mat.to_unity_json(Some(ws), cab_idx);
            if let Some(m) = doc.as_object_mut() {
                m.insert("class_id".into(), json!(obj.class_id));
                m.insert("type".into(), json!(cname));
                m.insert("path_id".into(), json!(obj.path_id));
                m.insert("blk".into(), json!(cab.blk_name));
                m.insert("cab".into(), json!(cab.name));
                if let Some(cp) = cpath {
                    m.insert("container_path".into(), json!(cp));
                }
            }
            return doc;
        }
    }

    let mut doc = json!({
        "m_Name": oname,
        "type": cname,
        "class_id": obj.class_id,
        "path_id": obj.path_id,
        "blk": cab.blk_name,
        "cab": cab.name,
        "byte_size": obj.byte_size,
        "container_path": cpath,
    });
    if let Some(map) = doc.as_object_mut() {
        match obj.class_id {
            28 => {
                if let Ok(t) = UnityTexture2D::parse(&cab.sf, &cab.raw, obj) {
                    map.insert("width".into(), json!(t.width));
                    map.insert("height".into(), json!(t.height));
                    map.insert(
                        "texture_format".into(),
                        json!(texture_format_name(t.texture_format)),
                    );
                    map.insert("mip_count".into(), json!(t.mip_count));
                }
            }
            213 => {
                if let Ok(sp) = UnitySprite::parse(&cab.sf, &cab.raw, obj) {
                    map.insert("rect".into(), json!(sp.rect));
                }
            }
            43 => {
                if let Ok(m) =
                    UnityMesh::parse_in_cab(&cab.sf, &cab.raw, obj, Some(ws), Some(cab_idx))
                {
                    map.insert("vertex_count".into(), json!(m.vertices.len()));
                    map.insert("triangle_count".into(), json!(m.indices.len() / 3));
                    map.insert("submesh_count".into(), json!(m.sub_meshes.len()));
                }
            }
            1 => {
                if let Ok(go) = UnityGameObject::parse(&cab.sf, &cab.raw, obj) {
                    map.insert("layer".into(), json!(go.layer));
                    map.insert("is_active".into(), json!(go.is_active));
                    map.insert("component_count".into(), json!(go.components.len()));
                }
            }
            4 => {
                if let Ok(tr) = UnityTransform::parse(&cab.sf, &cab.raw, obj) {
                    map.insert("local_position".into(), json!(tr.local_position));
                    map.insert("local_rotation".into(), json!(tr.local_rotation));
                    map.insert("local_scale".into(), json!(tr.local_scale));
                    map.insert("children_count".into(), json!(tr.children.len()));
                }
            }
            49 => {
                for ta in cab.sf.extract_text_assets(&cab.raw) {
                    if ta.path_id == obj.path_id {
                        map.insert("text_bytes".into(), json!(ta.data.len()));
                        if let Ok(s) = std::str::from_utf8(&ta.data) {
                            let preview: String = s.chars().take(4096).collect();
                            map.insert("m_Script_preview".into(), json!(preview));
                        }
                        break;
                    }
                }
            }
            _ => {}
        }
    }
    doc
}

fn cmd_export(args: &[String], profile: GameProfile) -> Result<()> {
    let mut inputs: Vec<PathBuf> = Vec::new();
    let mut out_dir: Option<PathBuf> = None;
    let mut types_csv = "Texture2D,Mesh,Sprite,Material,TextAsset,AnimationClip".to_string();
    let mut types_explicit = false;
    let mut filter = String::new();
    let mut filter_regex_str = String::new();
    let mut container_hash_file: Option<PathBuf> = None;
    let mut anim_hash_file: Option<PathBuf> = None;
    let mut cab_filter = String::new();
    let mut format = "glb".to_string();
    let mut mode = ExportMode::Convert;
    let mut group_assets = GroupAssets::ByType;
    let mut wants_scene = false;
    let mut scene_out: Option<PathBuf> = None;
    let mut skip_proxies = false;
    let mut include_animations = true;
    let mut no_individual = false;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--blk-list" => {
                let list_p = PathBuf::from(require_arg(args, &mut i, "--blk-list")?);
                let txt = fs::read_to_string(&list_p)?;
                for ln in txt.lines() {
                    let tr = ln.trim();
                    if !tr.is_empty() {
                        inputs.push(PathBuf::from(tr));
                    }
                }
            }
            "--types" => {
                types_csv = require_arg(args, &mut i, "--types")?.to_string();
                types_explicit = true;
            }
            "--mode" => {
                let m = require_arg(args, &mut i, "--mode")?.to_ascii_lowercase();
                mode = match m.as_str() {
                    "convert" => ExportMode::Convert,
                    "raw" => ExportMode::Raw,
                    "json" => ExportMode::Json,
                    other => {
                        return Err(OzError::InvalidFormat(format!(
                            "Unsupported --mode '{other}' (expected convert, raw, or json)"
                        )));
                    }
                };
            }
            "--filter" => filter = require_arg(args, &mut i, "--filter")?.to_string(),
            "--filter-regex" => {
                filter_regex_str = require_arg(args, &mut i, "--filter-regex")?.to_string()
            }
            "--container-hash-file" => {
                container_hash_file = Some(PathBuf::from(require_arg(
                    args,
                    &mut i,
                    "--container-hash-file",
                )?))
            }
            "--anim-hash-file" => {
                anim_hash_file = Some(PathBuf::from(require_arg(
                    args,
                    &mut i,
                    "--anim-hash-file",
                )?))
            }
            "--skip-proxies" => skip_proxies = true,
            "--no-animations" => include_animations = false,
            "--no-individual" => no_individual = true,
            "--cab-filter" => cab_filter = require_arg(args, &mut i, "--cab-filter")?.to_string(),
            "--group-assets" => {
                let g = require_arg(args, &mut i, "--group-assets")?.to_ascii_lowercase();
                group_assets = match g.as_str() {
                    "bytype" => GroupAssets::ByType,
                    "bysource" => GroupAssets::BySource,
                    other => {
                        return Err(OzError::InvalidFormat(format!(
                            "Unsupported --group-assets '{other}' (expected bytype or bysource)"
                        )));
                    }
                };
            }
            "--format" => format = require_arg(args, &mut i, "--format")?.to_ascii_lowercase(),
            "--scene" => wants_scene = true,
            "--scene-out" => {
                wants_scene = true;
                scene_out = Some(PathBuf::from(require_arg(args, &mut i, "--scene-out")?));
            }
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => inputs.push(PathBuf::from(pos)),
        }
        i += 1;
    }

    if inputs.is_empty() {
        return Err(OzError::InvalidFormat(
            "export requires at least one <blk_or_dir> or --blk-list <file>".into(),
        ));
    }
    let out =
        out_dir.ok_or_else(|| OzError::InvalidFormat("export requires --out <dir>".into()))?;
    if !matches!(format.as_str(), "glb" | "obj") {
        return Err(OzError::InvalidFormat(format!(
            "Unsupported --format '{format}' (expected glb or obj)"
        )));
    }
    let type_set = parse_class_filter_csv(&types_csv)?;
    let filter_lc = filter.trim().to_ascii_lowercase();
    let cab_tokens: Vec<String> = cab_filter
        .split([',', ';'])
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .collect();
    let regex_filter = if filter_regex_str.trim().is_empty() {
        None
    } else {
        Some(
            RegexBuilder::new(filter_regex_str.trim())
                .case_insensitive(true)
                .build()
                .map_err(|e| OzError::InvalidFormat(format!("Invalid --filter-regex: {e}")))?,
        )
    };
    let hash_filter: Option<HashSet<String>> = match &container_hash_file {
        Some(hp) => {
            let txt = fs::read_to_string(hp)?;
            let mut set = HashSet::new();
            for ln in txt.lines() {
                let s = ln.trim().to_ascii_lowercase();
                if !s.is_empty() {
                    set.insert(s);
                }
            }
            (!set.is_empty()).then_some(set)
        }
        None => None,
    };

    let anim_hash_filter: Option<HashSet<String>> = match &anim_hash_file {
        Some(hp) => {
            let txt = fs::read_to_string(hp)?;
            let mut set = HashSet::new();
            for ln in txt.lines() {
                let s = ln.trim().to_ascii_lowercase();
                if !s.is_empty() {
                    set.insert(s);
                }
            }
            (!set.is_empty()).then_some(set)
        }
        None => None,
    };

    let t0 = Instant::now();
    let blks = collect_input_blks(&inputs)?;
    if blks.is_empty() {
        return Err(OzError::InvalidFormat(
            "No .blk files found in inputs".into(),
        ));
    }
    let ws = UnityWorkspace::load_blk_paths_with_profile(&blks, profile)?;
    fs::create_dir_all(&out)?;
    let run_individual = !no_individual && (!wants_scene || types_explicit);
    let anim_tos = (run_individual && mode == ExportMode::Convert && type_set.contains(&74))
        .then(|| build_workspace_tos(&ws, true));

    let mut used_names: HashSet<String> = HashSet::new();
    let mut created_dirs: HashSet<PathBuf> = HashSet::new();
    let mut jobs: Vec<ExportJob> = Vec::new();
    let mut exported_counts: BTreeMap<&'static str, AtomicUsize> = BTreeMap::new();

    let warnings = AtomicUsize::new(0);
    let allow_anim_override = type_set.contains(&74) && anim_hash_filter.is_some();
    if run_individual {
    for (ci, cab) in ws.files.iter().enumerate() {
        let cab_matched =
            cab_tokens.is_empty() || cab_tokens.iter().any(|tok| cab.name_lower.contains(tok));
        let cab_has_anim =
            allow_anim_override && cab.sf.objects.iter().any(|o| o.class_id == 74);
        if !cab_matched && !cab_has_anim {
            continue;
        }
        let mut ab_bundle_hashes: HashSet<String> = HashSet::new();
        let mut ab_paths: HashMap<i64, Vec<String>> = HashMap::new();
        for obj in &cab.sf.objects {
            if obj.class_id == 142 {
                if let Ok(ab) = UnityAssetBundle::parse(&cab.sf, &cab.raw, obj) {
                    let bhash = ab
                        .name
                        .trim_end_matches(".bundle")
                        .trim()
                        .to_ascii_lowercase();
                    if !bhash.is_empty() {
                        ab_bundle_hashes.insert(bhash);
                    }
                    for (k, pptr) in ab.container {
                        if pptr.file_id == 0 && !pptr.is_null() {
                            ab_paths.entry(pptr.path_id).or_default().push(k);
                        }
                    }
                }
            }
        }
        let cab_bundle_matched = hash_filter
            .as_ref()
            .is_some_and(|hs| ab_bundle_hashes.iter().any(|bh| hs.contains(bh)));
        let cab_anim_matched = anim_hash_filter
            .as_ref()
            .is_some_and(|hs| ab_bundle_hashes.iter().any(|bh| hs.contains(bh)));

        let cab_base_dir = match group_assets {
            GroupAssets::ByType => out.clone(),
            GroupAssets::BySource => {
                let cab_seg = sanitize_asset_filename(&cab_basename_lower(&cab.name), "CAB");
                out.join(cab_seg)
            }
        };

        for (oi, obj) in cab.sf.objects.iter().enumerate() {
            if !type_set.contains(&obj.class_id) {
                continue;
            }
            let ckeys = ab_paths.get(&obj.path_id);
            if obj.class_id == 74 && allow_anim_override {
                if !cab_anim_matched {
                    let hs = anim_hash_filter.as_ref().unwrap();
                    let hit_obj = ckeys
                        .is_some_and(|ks| ks.iter().any(|k| hs.contains(&k.to_ascii_lowercase())));
                    if !hit_obj {
                        continue;
                    }
                }
            } else {
                if !cab_matched {
                    continue;
                }
                if let Some(ref hs) = hash_filter {
                    if !cab_bundle_matched {
                        let hit_obj = ckeys
                            .is_some_and(|ks| ks.iter().any(|k| hs.contains(&k.to_ascii_lowercase())));
                        if !hit_obj {
                            continue;
                        }
                    }
                }
            }
            let oname = cab.sf.read_object_name(&cab.raw, obj).unwrap_or_default();
            if !filter_lc.is_empty() {
                let hit_name = oname.to_ascii_lowercase().contains(&filter_lc);
                let hit_path = ckeys.is_some_and(|ks| {
                    ks.iter()
                        .any(|k| k.to_ascii_lowercase().contains(&filter_lc))
                });
                if !hit_name && !hit_path {
                    continue;
                }
            }
            if let Some(ref rx) = regex_filter {
                let hit_name = !oname.is_empty() && rx.is_match(&oname);
                let hit_path = ckeys.is_some_and(|ks| ks.iter().any(|k| rx.is_match(k)));
                if !hit_name && !hit_path {
                    continue;
                }
            }

            let cname = class_id_name(obj.class_id);
            exported_counts
                .entry(cname)
                .or_insert_with(|| AtomicUsize::new(0));
            let fb = format!("{}_{}", cname, obj.path_id);
            let mut base = sanitize_asset_filename(&oname, &fb);
            let type_dir = cab_base_dir.join(cname);

            let ext: String = match mode {
                ExportMode::Raw => {
                    base = format!(
                        "{} #{}",
                        sanitize_asset_filename(&oname, cname),
                        obj.path_id
                    );
                    "dat".to_string()
                }
                ExportMode::Json => "json".to_string(),
                ExportMode::Convert => match obj.class_id {
                    28 | 213 => "png".to_string(),
                    43 => if format == "obj" { "obj" } else { "glb" }.to_string(),
                    21 => "json".to_string(),
                    48 => "shader".to_string(),
                    49 => String::new(),
                    74 => "anim".to_string(),
                    128 => {
                        let Ok(font) = UnityFont::parse(&cab.sf, &cab.raw, obj) else {
                            continue;
                        };
                        if font.data.is_empty() {
                            continue;
                        }
                        font.extension().to_string()
                    }
                    _ => continue,
                },
            };

            if created_dirs.insert(type_dir.clone()) {
                fs::create_dir_all(&type_dir)?;
            }
            let dest = alloc_unique_path(&type_dir, &base, obj.path_id, &ext, &mut used_names);
            jobs.push(ExportJob {
                cab_idx: ci,
                obj_idx: oi,
                dest,
            });
        }
    }

    let cab_cpaths: Vec<HashMap<i64, String>> = if mode == ExportMode::Json {
        ws.files
            .par_iter()
            .map(|cab| {
                let mut map = HashMap::new();
                for ab_obj in &cab.sf.objects {
                    if ab_obj.class_id == 142 {
                        if let Ok(ab) = UnityAssetBundle::parse(&cab.sf, &cab.raw, ab_obj) {
                            for (k, p) in ab.container {
                                if p.file_id == 0 {
                                    map.entry(p.path_id).or_insert(k);
                                }
                            }
                            break;
                        }
                    }
                }
                map
            })
            .collect()
    } else {
        Vec::new()
    };

    let done_jobs = AtomicUsize::new(0);
    let total_jobs = jobs.len();
    let job_step = (total_jobs / 20).max(25);
    jobs.par_iter().for_each(|job| {
        let cab = &ws.files[job.cab_idx];
        let obj = &cab.sf.objects[job.obj_idx];
        let cname = class_id_name(obj.class_id);

        let ok = match mode {
            ExportMode::Raw => cab
                .sf
                .object_slice(&cab.raw, obj)
                .map(|raw_bytes| fs::write(&job.dest, raw_bytes).is_ok())
                .unwrap_or(false),
            ExportMode::Json => {
                let oname = cab.sf.read_object_name(&cab.raw, obj).unwrap_or_default();
                let cpath = cab_cpaths
                    .get(job.cab_idx)
                    .and_then(|m| m.get(&obj.path_id))
                    .map(String::as_str);
                let doc = export_object_json_doc(&ws, job.cab_idx, obj, &oname, cpath);
                serde_json::to_vec_pretty(&doc)
                    .ok()
                    .and_then(|b| fs::write(&job.dest, b).ok())
                    .is_some()
            }
            ExportMode::Convert => match obj.class_id {
                28 => UnityTexture2D::parse(&cab.sf, &cab.raw, obj)
                    .and_then(|t| decode_texture_rgba_in_cab(&t, Some(&ws), Some(job.cab_idx)))
                    .and_then(|img| write_png_rgba(&img, &job.dest))
                    .is_ok(),
                213 => UnitySprite::parse(&cab.sf, &cab.raw, obj)
                    .and_then(|sp| {
                        let (tci, tobj) =
                            ws.resolve_pptr(job.cab_idx, sp.texture).ok_or_else(|| {
                                OzError::InvalidFormat("Sprite texture PPtr unresolved".into())
                            })?;
                        let tcab = &ws.files[tci];
                        let utex = UnityTexture2D::parse(&tcab.sf, &tcab.raw, tobj)?;
                        let img = decode_texture_rgba_in_cab(&utex, Some(&ws), Some(tci))?;
                        let cropped = crop_sprite_rgba(&img, sp.rect);
                        write_png_rgba(&cropped, &job.dest)
                    })
                    .is_ok(),
                43 => match UnityMesh::parse_in_cab(
                    &cab.sf,
                    &cab.raw,
                    obj,
                    Some(&ws),
                    Some(job.cab_idx),
                ) {
                    Ok(mesh) if !mesh.vertices.is_empty() && !mesh.indices.is_empty() => {
                        if format == "obj" {
                            fs::write(&job.dest, export_mesh_obj(&mesh)).is_ok()
                        } else {
                            export_mesh_glb(&mesh, &[])
                                .ok()
                                .and_then(|b| fs::write(&job.dest, b).ok())
                                .is_some()
                        }
                    }
                    _ => false,
                },
                21 => UnityMaterial::parse(&cab.sf, &cab.raw, obj)
                    .ok()
                    .and_then(|mat| {
                        serde_json::to_vec_pretty(&mat.to_unity_json(Some(&ws), job.cab_idx)).ok()
                    })
                    .and_then(|b| fs::write(&job.dest, b).ok())
                    .is_some(),
                48 => UnityShader::parse(&cab.sf, &cab.raw, obj)
                    .ok()
                    .and_then(|sh| fs::write(&job.dest, sh.to_shaderlab()).ok())
                    .is_some(),
                49 => cab
                    .sf
                    .parse_text_asset(&cab.raw, obj)
                    .and_then(|ta| fs::write(&job.dest, &ta.data).ok())
                    .is_some(),
                74 => {
                    let tos = anim_tos
                        .as_ref()
                        .expect("anim_tos built when class 74 active");
                    match UnityAnimationClip::parse_in_cab(
                        &cab.sf,
                        &cab.raw,
                        obj,
                        Some(&ws),
                        Some(job.cab_idx),
                        tos,
                    ) {
                        Ok(clip) if clip.has_curves() || clip.duration > 0.0 => {
                            fs::write(&job.dest, export_anim_yaml(&clip)).is_ok()
                        }
                        Ok(clip) => {
                            if std::env::var_os("OG_DEBUG_ANIM").is_some() {
                                eprintln!(
                                    "[anim-debug] '{}' empty clip (dur={}, rot={}, pos={}, scl={}, flt={})",
                                    clip.name, clip.duration, clip.rotation_curves.len(),
                                    clip.position_curves.len(), clip.scale_curves.len(), clip.float_curves.len()
                                );
                            }
                            false
                        }
                        Err(e) => {
                            if std::env::var_os("OG_DEBUG_ANIM").is_some() {
                                let oname = cab.sf.read_object_name(&cab.raw, obj).unwrap_or_default();
                                eprintln!("[anim-debug] '{}' parse err: {e}", oname);
                            }
                            false
                        }
                    }
                }
                128 => UnityFont::parse(&cab.sf, &cab.raw, obj)
                    .ok()
                    .filter(|f| !f.data.is_empty())
                    .and_then(|f| fs::write(&job.dest, &f.data).ok())
                    .is_some(),
                _ => false,
            },
        };

        if ok {
            if let Some(cnt) = exported_counts.get(cname) {
                cnt.fetch_add(1, Ordering::Relaxed);
            }
        } else {
            let prev = warnings.fetch_add(1, Ordering::Relaxed);
            if prev < 5 {
                let oname = cab.sf.read_object_name(&cab.raw, obj).unwrap_or_default();
                eprintln!(
                    "warn: {} '{}' (#{}) skipped/failed",
                    cname, oname, obj.path_id
                );
            }
        }
        let d = done_jobs.fetch_add(1, Ordering::Relaxed) + 1;
        if total_jobs >= 25 && (d % job_step == 0 || d == total_jobs) {
            println!("[{d}/{total_jobs}] Exported {d}/{total_jobs} asset(s)...");
        }
    });
    } // end if run_individual

    if wants_scene {
        let scene_opts = SceneExportOptions {
            root_filter: filter.clone(),
            cab_filters: cab_tokens.clone(),
            container_hashes: hash_filter.clone(),
            skip_proxies,
            include_animations,
            anim_hash_filter,
        };
        let scene_res = export_scene_glb_with_options(&ws, &scene_opts)?;
        let scene_p = scene_out.unwrap_or_else(|| out.join("scene.glb"));
        if let Some(par) = scene_p.parent() {
            fs::create_dir_all(par)?;
        }
        fs::write(&scene_p, &scene_res.glb)?;
        println!(
            "Scene GLB -> {} ({}, meshes={}, textures={}, nodes={}, joints={}, animations={})",
            scene_p.display(),
            human_size(scene_res.glb.len() as u64),
            scene_res.mesh_count,
            scene_res.texture_count,
            scene_res.node_count,
            scene_res.joint_count,
            scene_res.animation_count
        );
    }

    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;
    let warn_cnt = warnings.load(Ordering::Relaxed);
    let summary_map: BTreeMap<&'static str, usize> = exported_counts
        .into_iter()
        .map(|(k, v)| (k, v.load(Ordering::Relaxed)))
        .filter(|(_, v)| *v > 0)
        .collect();
    let total_exp: usize = summary_map.values().sum();
    println!(
        "Exported {total_exp} asset(s) from {} .blk ({} CABs, {} .resS) -> {} in {dt_ms:.2} ms (skipped/warnings={warn_cnt})",
        blks.len(),
        ws.files.len(),
        ws.resource_count(),
        out.display()
    );
    for (k, v) in summary_map {
        println!("  {k:12}: {v}");
    }
    Ok(())
}

fn parse_target_spec(spec: &str) -> (PathBuf, String) {
    if let Some((blk_s, cab_s)) = spec.split_once("::") {
        (PathBuf::from(blk_s.trim()), cab_s.trim().to_string())
    } else {
        (PathBuf::from(spec.trim()), String::new())
    }
}

fn cmd_extract_lights(args: &[String], profile: GameProfile) -> Result<()> {
    let mut map_name = String::new();
    let mut out_json: Option<PathBuf> = None;
    let mut max_lights: usize = 512;
    let mut targets: Vec<(PathBuf, String)> = Vec::new();

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--map-name" => map_name = require_arg(args, &mut i, "--map-name")?.to_string(),
            "--out" => out_json = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--max-lights" => {
                max_lights = require_arg(args, &mut i, "--max-lights")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --max-lights: {e}")))?;
            }
            "--target" => {
                targets.push(parse_target_spec(require_arg(args, &mut i, "--target")?));
            }
            "--targets-file" => {
                let tp = PathBuf::from(require_arg(args, &mut i, "--targets-file")?);
                let raw = fs::read_to_string(&tp)?;
                for ln in raw.lines() {
                    let tr = ln.trim();
                    if tr.is_empty() {
                        continue;
                    }
                    let mut sp = tr.splitn(2, '\t');
                    let blk_s = sp.next().unwrap_or("").trim();
                    let cab_s = sp.next().unwrap_or("").trim();
                    if !blk_s.is_empty() {
                        targets.push((PathBuf::from(blk_s), cab_s.to_string()));
                    }
                }
            }
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => targets.push(parse_target_spec(pos)),
        }
        i += 1;
    }

    if map_name.trim().is_empty() {
        return Err(OzError::InvalidFormat(
            "extract-lights requires --map-name <name>".into(),
        ));
    }
    let out_p = out_json
        .ok_or_else(|| OzError::InvalidFormat("extract-lights requires --out <json>".into()))?;
    if targets.is_empty() {
        return Err(OzError::InvalidFormat(
            "extract-lights requires at least one --target <blk[::cab]> or --targets-file".into(),
        ));
    }

    let t0 = Instant::now();
    let blk_paths: Vec<PathBuf> = targets.iter().map(|(p, _)| p.clone()).collect();
    let any_unfiltered = targets.iter().any(|(_, c)| c.trim().is_empty());
    let cab_filters: Vec<String> = if any_unfiltered {
        Vec::new()
    } else {
        targets
            .into_iter()
            .map(|(_, c)| c)
            .filter(|c| !c.is_empty())
            .collect()
    };

    let ws = UnityWorkspace::load_blk_paths_with_profile(&blk_paths, profile)?;
    let doc = extract_scene_lights(&map_name, &ws, &cab_filters, max_lights)?;
    if let Some(par) = out_p.parent() {
        fs::create_dir_all(par)?;
    }
    fs::write(&out_p, serde_json::to_vec_pretty(&doc)?)?;
    let dt_ms = t0.elapsed().as_secs_f64() * 1000.0;
    println!(
        "Extracted scene lights -> {} ({} directional, {} local lights) in {dt_ms:.2} ms",
        out_p.display(),
        doc.directional.len(),
        doc.lights.len()
    );
    Ok(())
}

fn cmd_merge_glb(args: &[String]) -> Result<()> {
    let mut chunks: Vec<PathBuf> = Vec::new();
    let mut list_file: Option<PathBuf> = None;
    let mut out_path: Option<PathBuf> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--list" => list_file = Some(PathBuf::from(require_arg(args, &mut i, "--list")?)),
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--json" => as_json = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => chunks.push(PathBuf::from(pos)),
        }
        i += 1;
    }
    if let Some(lp) = list_file {
        let text = fs::read_to_string(&lp)?;
        for line in text.lines() {
            let trimmed = line.trim();
            if !trimmed.is_empty() {
                chunks.push(PathBuf::from(trimmed));
            }
        }
    }
    let out = out_path.ok_or_else(|| OzError::InvalidFormat("merge-glb requires --out <merged.glb>".into()))?;
    let t0 = Instant::now();
    let stats = merge_glb_files(&chunks, &out)?;
    let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if as_json {
        println!(
            "{}",
            serde_json::to_string(&json!({
                "out": out.display().to_string(),
                "elapsed_ms": elapsed_ms,
                "stats": stats,
            }))?
        );
    } else {
        println!(
            "Merged {} GLB chunk(s) -> {} ({} unique images, {} nodes, {} culled) in {elapsed_ms:.1} ms",
            stats.chunks,
            out.display(),
            stats.images,
            stats.nodes,
            stats.culled_mesh_nodes
        );
    }
    Ok(())
}

fn collect_dat_paths_recursive(target: &Path, out: &mut Vec<PathBuf>) {
    if target.is_file() {
        if target
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("dat"))
        {
            out.push(target.to_path_buf());
        }
        return;
    }
    let Ok(rd) = fs::read_dir(target) else { return };
    let mut entries: Vec<PathBuf> = rd.flatten().map(|e| e.path()).collect();
    entries.sort();
    for p in entries {
        if p.is_dir() {
            collect_dat_paths_recursive(&p, out);
        } else if p
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("dat"))
        {
            out.push(p);
        }
    }
}

fn cmd_parse_vfx(args: &[String]) -> Result<()> {
    let mut evpat_targets: Vec<PathBuf> = Vec::new();
    let mut raw_dir: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--evpat" => evpat_targets.push(PathBuf::from(require_arg(args, &mut i, "--evpat")?)),
            "--raw-dir" => raw_dir = Some(PathBuf::from(require_arg(args, &mut i, "--raw-dir")?)),
            s => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
        }
        i += 1;
    }
    if evpat_targets.is_empty() && raw_dir.is_none() {
        return Err(OzError::InvalidFormat(
            "parse-vfx requires --evpat <file_or_dir> and/or --raw-dir <dir>".into(),
        ));
    }

    let mut evpat_files = Vec::new();
    for t in &evpat_targets {
        collect_dat_paths_recursive(t, &mut evpat_files);
    }
    let mut merged_events: BTreeMap<String, Vec<og_core::games::zzz::vfx::EffectTrigger>> =
        BTreeMap::new();
    if !evpat_files.is_empty() {
        let parsed_all: Vec<_> = evpat_files
            .par_iter()
            .filter_map(|p| fs::read(p).ok().map(|b| parse_animator_event_pattern_raw(&b)))
            .collect();
        for map in parsed_all {
            for (st, trigs) in map {
                merged_events.entry(st).or_default().extend(trigs);
            }
        }
    }

    let raw_parsed = raw_dir.as_deref().map(parse_vfx_raw_dir);
    println!(
        "{}",
        serde_json::to_string(&json!({
            "events": merged_events,
            "raw": raw_parsed,
        }))?
    );
    Ok(())
}

fn cmd_cab_map(args: &[String]) -> Result<()> {
    let sub = args
        .first()
        .map(String::as_str)
        .ok_or_else(|| OzError::InvalidFormat("cab-map requires subcommand: retarget | write".into()))?;
    let rest = &args[1..];
    match sub {
        "retarget" => {
            let mut bin_path: Option<PathBuf> = None;
            let mut base_win: Option<String> = None;
            let mut i = 0;
            while i < rest.len() {
                match rest[i].as_str() {
                    "--base" => base_win = Some(require_arg(rest, &mut i, "--base")?.to_string()),
                    s if s.starts_with('-') => {
                        return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
                    }
                    pos => {
                        if bin_path.is_some() {
                            return Err(OzError::InvalidFormat(format!("Unexpected argument: {pos}")));
                        }
                        bin_path = Some(PathBuf::from(pos));
                    }
                }
                i += 1;
            }
            let bp = bin_path.ok_or_else(|| OzError::InvalidFormat("cab-map retarget requires <ZZZ.bin>".into()))?;
            let base = base_win.ok_or_else(|| OzError::InvalidFormat("cab-map retarget requires --base <new_base_win>".into()))?;
            let t0 = Instant::now();
            let changed = retarget_cab_map_base(&bp, &base)?;
            let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
            println!(
                "{}",
                serde_json::to_string(&json!({
                    "changed": changed,
                    "elapsed_ms": elapsed_ms,
                }))?
            );
            Ok(())
        }
        "write" => {
            let mut tsv_path: Option<PathBuf> = None;
            let mut base_win: Option<String> = None;
            let mut out_bin: Option<PathBuf> = None;
            let mut i = 0;
            while i < rest.len() {
                match rest[i].as_str() {
                    "--entries-tsv" => {
                        tsv_path = Some(PathBuf::from(require_arg(rest, &mut i, "--entries-tsv")?))
                    }
                    "--base" => base_win = Some(require_arg(rest, &mut i, "--base")?.to_string()),
                    "--out" => out_bin = Some(PathBuf::from(require_arg(rest, &mut i, "--out")?)),
                    s => {
                        return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
                    }
                }
                i += 1;
            }
            let tp = tsv_path.ok_or_else(|| OzError::InvalidFormat("cab-map write requires --entries-tsv <tsv>".into()))?;
            let base = base_win.ok_or_else(|| OzError::InvalidFormat("cab-map write requires --base <base_win>".into()))?;
            let ob = out_bin.ok_or_else(|| OzError::InvalidFormat("cab-map write requires --out <ZZZ.bin>".into()))?;
            let t0 = Instant::now();
            let count = write_cab_map_from_tsv(&tp, &base, &ob)?;
            let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
            println!(
                "{}",
                serde_json::to_string(&json!({
                    "count": count,
                    "elapsed_ms": elapsed_ms,
                }))?
            );
            Ok(())
        }
        other => Err(OzError::InvalidFormat(format!(
            "Unknown cab-map subcommand: {other}"
        ))),
    }
}

fn load_prio_json_map(path: Option<&Path>) -> Result<HashMap<String, (i64, f64)>> {
    let Some(p) = path else { return Ok(HashMap::new()) };
    let val: serde_json::Value = serde_json::from_slice(&fs::read(p)?)?;
    let mut out = HashMap::new();
    if let Some(obj) = val.as_object() {
        for (k, v) in obj {
            if let Some(arr) = v.as_array() {
                if arr.len() >= 2 {
                    let a = arr[0].as_i64().unwrap_or(999_999);
                    let b = arr[1].as_f64().unwrap_or(0.0);
                    out.insert(k.clone(), (a, b));
                }
            }
        }
    }
    Ok(out)
}

fn load_order_json_map(path: Option<&Path>) -> Result<HashMap<String, i64>> {
    let Some(p) = path else { return Ok(HashMap::new()) };
    let val: serde_json::Value = serde_json::from_slice(&fs::read(p)?)?;
    let mut out = HashMap::new();
    if let Some(obj) = val.as_object() {
        for (k, v) in obj {
            if let Some(i) = v.as_i64() {
                out.insert(k.clone(), i);
            }
        }
    }
    Ok(out)
}

fn load_oz_meta_json(path: Option<&Path>) -> Result<(Vec<String>, Vec<String>, Option<TextMapMeta>)> {
    let Some(p) = path else { return Ok((Vec::new(), Vec::new(), None)) };
    let val: serde_json::Value = serde_json::from_slice(&fs::read(p)?)?;
    let sub_blocks = val
        .get("sub_sec_blocks")
        .and_then(serde_json::Value::as_array)
        .map(|a| a.iter().filter_map(serde_json::Value::as_str).map(str::to_string).collect())
        .unwrap_or_default();
    let sub_samples = val
        .get("sub_sec_samples")
        .and_then(serde_json::Value::as_array)
        .map(|a| a.iter().filter_map(serde_json::Value::as_str).map(str::to_string).collect())
        .unwrap_or_default();
    let tm_meta = val
        .get("textmap_meta")
        .filter(|v| !v.is_null())
        .and_then(|v| serde_json::from_value::<TextMapMeta>(v.clone()).ok());
    Ok((sub_blocks, sub_samples, tm_meta))
}

fn cmd_merge_oz_jsonl(args: &[String]) -> Result<()> {
    let mut old_p: Option<PathBuf> = None;
    let mut unchanged_p: Option<PathBuf> = None;
    let mut shards: Vec<PathBuf> = Vec::new();
    let mut out_p: Option<PathBuf> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--old" => old_p = Some(PathBuf::from(require_arg(args, &mut i, "--old")?)),
            "--unchanged-file" => unchanged_p = Some(PathBuf::from(require_arg(args, &mut i, "--unchanged-file")?)),
            "--shard" => shards.push(PathBuf::from(require_arg(args, &mut i, "--shard")?)),
            "--out" => out_p = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--json" => as_json = true,
            s => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
        }
        i += 1;
    }
    let out = out_p.ok_or_else(|| OzError::InvalidFormat("merge-oz-jsonl requires --out".into()))?;
    let old = old_p.unwrap_or_default();
    let mut unchanged: HashSet<String> = HashSet::new();
    if let Some(up) = unchanged_p {
        if up.is_file() {
            for ln in fs::read_to_string(&up)?.lines() {
                let t = ln.trim();
                if !t.is_empty() {
                    unchanged.insert(t.to_string());
                }
            }
        }
    }
    let t0 = Instant::now();
    let st = merge_incremental_oz_jsonl(&old, &shards, &unchanged, &out)?;
    let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if as_json {
        println!("{}", serde_json::to_string(&json!({"stats": st, "elapsed_ms": elapsed_ms}))?);
    } else {
        println!("Merged OZ JSONL: kept={} new={} in {elapsed_ms:.1} ms", st.kept_old, st.appended_new);
    }
    Ok(())
}

fn cmd_build_zzz_index(args: &[String]) -> Result<()> {
    let mut jsonls: Vec<PathBuf> = Vec::new();
    let mut out_dir: Option<PathBuf> = None;
    let mut prio_p: Option<PathBuf> = None;
    let mut order_p: Option<PathBuf> = None;
    let mut meta_p: Option<PathBuf> = None;
    let mut game_root: Option<PathBuf> = None;
    let mut cab_out: Option<PathBuf> = None;
    let mut cab_base: Option<String> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out-dir" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out-dir")?)),
            "--prio-json" => prio_p = Some(PathBuf::from(require_arg(args, &mut i, "--prio-json")?)),
            "--order-json" => order_p = Some(PathBuf::from(require_arg(args, &mut i, "--order-json")?)),
            "--meta-json" => meta_p = Some(PathBuf::from(require_arg(args, &mut i, "--meta-json")?)),
            "--game-root" => game_root = Some(PathBuf::from(require_arg(args, &mut i, "--game-root")?)),
            "--cab-out" => cab_out = Some(PathBuf::from(require_arg(args, &mut i, "--cab-out")?)),
            "--cab-base" => cab_base = Some(require_arg(args, &mut i, "--cab-base")?.to_string()),
            "--json" => as_json = true,
            s if s.starts_with('-') => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
            pos => jsonls.push(PathBuf::from(pos)),
        }
        i += 1;
    }
    let od = out_dir.ok_or_else(|| OzError::InvalidFormat("build-zzz-index requires --out-dir".into()))?;
    if jsonls.is_empty() {
        return Err(OzError::InvalidFormat("build-zzz-index requires at least one JSONL path".into()));
    }
    let prio_map = load_prio_json_map(prio_p.as_deref())?;
    let order_map = load_order_json_map(order_p.as_deref())?;
    let (sub_sec_blocks, sub_sec_samples, textmap_meta) = load_oz_meta_json(meta_p.as_deref())?;
    let t0 = Instant::now();
    let sum = build_oz_indexes_from_jsonl(&OzIndexBuildOptions {
        jsonl_paths: jsonls,
        out_dir: od,
        prio_map,
        order_map,
        game_root,
        cab_out,
        cab_base_win: cab_base,
        sub_sec_blocks,
        sub_sec_samples,
        textmap_meta,
    })?;
    let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if as_json {
        println!("{}", serde_json::to_string(&json!({"summary": sum, "elapsed_ms": elapsed_ms}))?);
    } else {
        println!(
            "Built OZ v5 indexes: chars={} maps={} spine={} fonts={} shaders={} cabs={} in {elapsed_ms:.1} ms",
            sum.characters, sum.maps, sum.spine, sum.fonts, sum.shaders, sum.cabs
        );
    }
    Ok(())
}

fn cmd_rebuild_zzz_media(args: &[String]) -> Result<()> {
    let mut am_path: Option<PathBuf> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut prio_p: Option<PathBuf> = None;
    let mut meta_p: Option<PathBuf> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out-dir" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out-dir")?)),
            "--prio-json" => prio_p = Some(PathBuf::from(require_arg(args, &mut i, "--prio-json")?)),
            "--meta-json" => meta_p = Some(PathBuf::from(require_arg(args, &mut i, "--meta-json")?)),
            "--json" => as_json = true,
            s if s.starts_with('-') => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
            pos => {
                if am_path.is_some() {
                    return Err(OzError::InvalidFormat(format!("Unexpected argument: {pos}")));
                }
                am_path = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }
    let am = am_path.ok_or_else(|| OzError::InvalidFormat("rebuild-zzz-media requires <zzz_assets_map.json>".into()))?;
    let od = out_dir.ok_or_else(|| OzError::InvalidFormat("rebuild-zzz-media requires --out-dir".into()))?;
    let prio_map = load_prio_json_map(prio_p.as_deref())?;
    let (sub_blocks, sub_samples, tm_meta) = load_oz_meta_json(meta_p.as_deref())?;
    let t0 = Instant::now();
    let sum = rebuild_media_index_from_asset_map(&am, &od, &prio_map, &sub_blocks, &sub_samples, tm_meta.as_ref())?;
    let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if as_json {
        println!("{}", serde_json::to_string(&json!({"summary": sum, "elapsed_ms": elapsed_ms}))?);
    } else {
        println!("Rebuilt ZZZ media index: spine={} shaders={} in {elapsed_ms:.1} ms", sum.spine, sum.shaders);
    }
    Ok(())
}

fn cmd_bnk_info(args: &[String]) -> Result<()> {
    let mut file: Option<PathBuf> = None;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => as_json = true,
            s if s.starts_with('-') => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!("Unexpected argument: {pos}")));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }
    let bp = file.ok_or_else(|| OzError::InvalidFormat("bnk-info requires <file.bnk>".into()))?;
    let raw = fs::read(&bp)?;
    let parsed = parse_bnk(&raw)?;
    if as_json {
        let entries: Vec<_> = parsed
            .entries
            .iter()
            .map(|e| {
                json!({
                    "type": "Wwise BNK WEM",
                    "name": e.name,
                    "id": e.id.to_string(),
                    "offset": e.offset,
                    "size": e.size,
                    "lang_id": 0,
                })
            })
            .collect();
        println!(
            "{}",
            serde_json::to_string(&json!({
                "version": parsed.version,
                "bank_id": parsed.bank_id,
                "chunks": parsed.chunks,
                "entries": entries,
            }))?
        );
    } else {
        println!(
            "BNK {}: version={} bank_id={} chunks={:?} wems={}",
            bp.display(), parsed.version, parsed.bank_id, parsed.chunks, parsed.entries.len()
        );
    }
    Ok(())
}

fn cmd_audio_index(args: &[String]) -> Result<()> {
    let mut root: Option<PathBuf> = None;
    let mut map_path: Option<PathBuf> = None;
    let mut mode = String::from("tracks");
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--map" => map_path = Some(PathBuf::from(require_arg(args, &mut i, "--map")?)),
            "--mode" => mode = require_arg(args, &mut i, "--mode")?.to_ascii_lowercase(),
            "--json" => {}
            s if s.starts_with('-') => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
            pos => {
                if root.is_some() {
                    return Err(OzError::InvalidFormat(format!("Unexpected argument: {pos}")));
                }
                root = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }
    let r = root.ok_or_else(|| OzError::InvalidFormat("audio-index requires <root>".into()))?;
    let amap = match &map_path {
        Some(mp) => Some(load_ozam(mp)?),
        None => None,
    };
    match mode.as_str() {
        "voices" => {
            let v = index_local_voice_lines(&r, amap.as_ref())?;
            println!("{}", serde_json::to_string(&v)?);
        }
        "tracks" => {
            let t = index_local_audio_tracks(&r, amap.as_ref())?;
            println!("{}", serde_json::to_string(&t)?);
        }
        "groups" => {
            let g = scan_audio_groups(&r, amap.as_ref())?;
            println!("{}", serde_json::to_string(&g)?);
        }
        other => return Err(OzError::InvalidFormat(format!("Unknown --mode: {other}"))),
    }
    Ok(())
}

fn cmd_audio_extract_entries(args: &[String]) -> Result<()> {
    let mut jobs_p: Option<PathBuf> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut map_path: Option<PathBuf> = None;
    let mut extract_bnk = false;
    let mut decode_wav = false;
    let mut as_json = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--jobs" => jobs_p = Some(PathBuf::from(require_arg(args, &mut i, "--jobs")?)),
            "--out" => out_dir = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--map" => map_path = Some(PathBuf::from(require_arg(args, &mut i, "--map")?)),
            "--extract-bnk" => extract_bnk = true,
            "--wav" => decode_wav = true,
            "--json" => as_json = true,
            s => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
        }
        i += 1;
    }
    let jp = jobs_p.ok_or_else(|| OzError::InvalidFormat("audio-extract-entries requires --jobs".into()))?;
    let od = out_dir.ok_or_else(|| OzError::InvalidFormat("audio-extract-entries requires --out".into()))?;
    let jobs: Vec<AudioEntryJob> = serde_json::from_slice(&fs::read(jp)?)?;
    let amap = match &map_path {
        Some(mp) => Some(load_ozam(mp)?),
        None => None,
    };
    let t0 = Instant::now();
    let st = extract_audio_entries_batch(&jobs, &od, amap.as_ref(), extract_bnk, decode_wav)?;
    let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if as_json {
        println!("{}", serde_json::to_string(&json!({"stats": st, "elapsed_ms": elapsed_ms}))?);
    } else {
        println!("Extracted {} audio file(s) in {elapsed_ms:.1} ms", st.entries_extracted);
    }
    Ok(())
}

fn cmd_build_vfx_bundle(args: &[String]) -> Result<()> {
    let mut spec_p: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--spec" => spec_p = Some(PathBuf::from(require_arg(args, &mut i, "--spec")?)),
            s => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
        }
        i += 1;
    }
    let sp = spec_p.ok_or_else(|| OzError::InvalidFormat("build-vfx-bundle requires --spec <spec.json>".into()))?;
    let spec: VfxBatchSpec = serde_json::from_slice(&fs::read(sp)?)?;
    let out = build_vfx_bundles_batch(&spec)?;
    println!("{}", serde_json::to_string(&json!({"bundles": out}))?);
    Ok(())
}

fn cmd_diff_catalog(args: &[String]) -> Result<()> {
    let mut spec_p: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--spec" => spec_p = Some(PathBuf::from(require_arg(args, &mut i, "--spec")?)),
            s => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
        }
        i += 1;
    }
    let sp = spec_p.ok_or_else(|| OzError::InvalidFormat("diff-catalog requires --spec <spec.json>".into()))?;
    let req: CatalogDiffRequest = serde_json::from_slice(&fs::read(sp)?)?;
    let res = map_blocks_to_catalog_assets(&req)?;
    println!("{}", serde_json::to_string(&res)?);
    Ok(())
}

fn cmd_decode_obj(args: &[String]) -> Result<()> {
    use std::io::Write as _;
    let mut file: Option<PathBuf> = None;
    let mut out_p: Option<PathBuf> = None;
    let mut to_stdout = false;
    let mut mode = ObjDecodeMode::Scene;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--stdout" => to_stdout = true,
            "--out" => out_p = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--mode" => {
                mode = match require_arg(args, &mut i, "--mode")?.to_ascii_lowercase().as_str() {
                    "scene" => ObjDecodeMode::Scene,
                    "vfx" => ObjDecodeMode::Vfx,
                    other => return Err(OzError::InvalidFormat(format!("Invalid --mode: {other}"))),
                };
            }
            s if s.starts_with('-') => return Err(OzError::InvalidFormat(format!("Unknown option: {s}"))),
            pos => {
                if file.is_some() {
                    return Err(OzError::InvalidFormat(format!("Unexpected argument: {pos}")));
                }
                file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }
    let fp = file.ok_or_else(|| OzError::InvalidFormat("decode-obj requires <in.obj>".into()))?;
    let bytes = decode_obj_to_bytes(&fp, mode)?;
    if to_stdout {
        let mut stdout = std::io::stdout().lock();
        stdout.write_all(&bytes)?;
        stdout.flush()?;
    } else if let Some(op) = out_p {
        if let Some(par) = op.parent() {
            if !par.as_os_str().is_empty() {
                fs::create_dir_all(par)?;
            }
        }
        let tmp = op.with_extension("ogobj.tmp");
        fs::write(&tmp, &bytes)?;
        og_core::atomic_replace_file(&tmp, &op)?;
    } else {
        return Err(OzError::InvalidFormat("decode-obj requires --stdout or --out <file>".into()));
    }
    Ok(())
}

fn cmd_games(args: &[String]) -> Result<()> {
    let as_json = args.iter().any(|a| a == "--json");
    let caps = vec![
        "UnityFS",
        "mhy0/mhy1",
        "ENCR/mr0k (HSR)",
        "Native OZ Indexer (dump-index)",
        "Native HSR Asset Map (build-asset-map)",
        "hsr_asset_map_v2",
        "anim_parse_oganim",
        "res_dat_diff",
        "sophon_json_verify",
        "md5_parallel",
        "vfx_index_scan",
        "glb_scene_loader",
        "glb_merge",
        "res_dat_batch_resolve",
        "vfx_odin_raw_parse",
        "cab_map_writer_retarget",
        "oz_v5_indexer",
        "oz_jsonl_merge",
        "textmap_subtitles_catalog",
        "wwise_audio_index_export",
        "vfx_bundle_builder",
        "patch_diff_catalog",
        "obj_binary_loader",
        "ACL v2 Animation",
        "WEM->WAV Audio",
        "GLB/OBJ/Scene Export",
        "Lighting JSON",
        "Sophon Protobuf",
        "Native ShaderLab Extractor",
        "Native Rigged Character/Map Scene GLB",
        "Wwise IMA ADPCM + Extensible PCM",
    ];
    let profiles: Vec<_> = GameProfile::all_concrete()
        .iter()
        .map(|g| g.metadata())
        .collect();
    if as_json {
        println!(
            "{}",
            serde_json::to_string_pretty(&json!({
                "engine": "opengacha-rs",
                "version": VERSION,
                "capabilities": caps,
                "games": profiles,
            }))?
        );
        return Ok(());
    }
    println!("opengacha-rs {VERSION}");
    println!("Capabilities: {}", caps.join(", "));
    println!("Supported game profiles:");
    for p in profiles {
        println!(
            "  - {:8}  {:20}  [{}]  branch={}  containers={}",
            p.id,
            p.name,
            p.status,
            p.branch,
            p.containers.join(",")
        );
    }
    Ok(())
}

fn cmd_dump_index(args: &[String], profile: GameProfile) -> Result<()> {
    let mut inputs: Vec<PathBuf> = Vec::new();
    let mut blk_list: Option<PathBuf> = None;
    let mut base_dir: Option<PathBuf> = None;
    let mut out_jsonl: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--blk-list" => blk_list = Some(PathBuf::from(require_arg(args, &mut i, "--blk-list")?)),
            "--base-dir" => base_dir = Some(PathBuf::from(require_arg(args, &mut i, "--base-dir")?)),
            "--out" => out_jsonl = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => inputs.push(PathBuf::from(pos)),
        }
        i += 1;
    }
    if let Some(list_path) = blk_list {
        let content = fs::read_to_string(&list_path)?;
        for line in content.lines() {
            let trimmed = line.trim();
            if !trimmed.is_empty() && !trimmed.starts_with('#') {
                inputs.push(PathBuf::from(trimmed));
            }
        }
    }
    if inputs.is_empty() {
        return Err(OzError::InvalidFormat(
            "dump-index requires <blk_or_dir>... or --blk-list <file>".into(),
        ));
    }
    let out_p = out_jsonl
        .ok_or_else(|| OzError::InvalidFormat("dump-index requires --out <file.jsonl>".into()))?;
    let stats = dump_oz_index_jsonl(&inputs, base_dir.as_deref(), &out_p, profile)?;
    let blks_per_s = if stats.elapsed_ms > 0.0 {
        stats.blk_count as f64 * 1000.0 / stats.elapsed_ms
    } else {
        0.0
    };
    println!(
        "Dumped OZ index: blks={} failed={} cabs={} records={} elapsed_ms={:.2} ({blks_per_s:.1} blks/s) -> {}",
        stats.blk_count,
        stats.failed_count,
        stats.cab_count,
        stats.record_count,
        stats.elapsed_ms,
        out_p.display()
    );
    Ok(())
}

fn cmd_scan_blks(args: &[String], profile: GameProfile) -> Result<()> {
    let mut blocks_dir: Option<PathBuf> = None;
    let mut out_json: Option<PathBuf> = None;
    let mut types_csv = String::new();
    let mut filter = String::new();
    let mut limit: usize = 25;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_json = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--types" => types_csv = require_arg(args, &mut i, "--types")?.to_string(),
            "--filter" => filter = require_arg(args, &mut i, "--filter")?.to_string(),
            "--limit" => {
                limit = require_arg(args, &mut i, "--limit")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --limit: {e}")))?;
            }
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if blocks_dir.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                blocks_dir = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    let dir = blocks_dir
        .ok_or_else(|| OzError::InvalidFormat("scan-blks requires <blocks_dir>".into()))?;
    let class_filter = if types_csv.trim().is_empty() {
        None
    } else {
        Some(parse_class_filter_csv(&types_csv)?)
    };

    let summary = scan_blocks_dir_for(&dir, profile, class_filter.as_ref(), &filter)?;
    let blks_per_s = if summary.elapsed_ms > 0.0 {
        summary.blk_count as f64 * 1000.0 / summary.elapsed_ms
    } else {
        0.0
    };
    println!(
        "Scanned {} .blk ({} CABs, {} objects) in {:.2} ms ({blks_per_s:.1} blks/s) — matched {} asset(s)",
        summary.blk_count,
        summary.cab_count,
        summary.object_count,
        summary.elapsed_ms,
        summary.assets.len()
    );
    let mut counts_sorted: Vec<_> = summary.class_counts.iter().collect();
    counts_sorted.sort_by(|a, b| b.1.cmp(a.1));
    if !counts_sorted.is_empty() {
        let top_str: Vec<String> = counts_sorted
            .iter()
            .take(10)
            .map(|(k, v)| format!("{k}={v}"))
            .collect();
        println!("Top classes: {}", top_str.join(", "));
    }

    if let Some(out_p) = out_json {
        if let Some(par) = out_p.parent() {
            fs::create_dir_all(par)?;
        }
        fs::write(&out_p, serde_json::to_vec_pretty(&summary)?)?;
        println!("Wrote index JSON -> {}", out_p.display());
    }

    let n_show = if limit == 0 {
        summary.assets.len()
    } else {
        limit.min(summary.assets.len())
    };
    for a in &summary.assets[..n_show] {
        match &a.container_path {
            Some(cp) => println!("  [{}] {} ({}) <- {cp}", a.class_name, a.name, a.blk),
            None => println!("  [{}] {} ({} #{})", a.class_name, a.name, a.blk, a.path_id),
        }
    }
    Ok(())
}

fn extract_global_game_flag(args: &[String]) -> Result<(GameProfile, Vec<String>)> {
    let mut profile = GameProfile::Auto;
    let mut filtered = Vec::with_capacity(args.len());
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--game" {
            let val = require_arg(args, &mut i, "--game")?;
            profile = GameProfile::parse_id(val)
                .ok_or_else(|| OzError::InvalidFormat(format!("Unknown --game profile: {val}")))?;
        } else if let Some(val) = args[i].strip_prefix("--game=") {
            profile = GameProfile::parse_id(val)
                .ok_or_else(|| OzError::InvalidFormat(format!("Unknown --game profile: {val}")))?;
        } else {
            filtered.push(args[i].clone());
        }
        i += 1;
    }
    Ok((profile, filtered))
}

fn cmd_parse_anim(args: &[String]) -> Result<()> {
    let mut input_file: Option<PathBuf> = None;
    let mut input_dir: Option<PathBuf> = None;
    let mut out_path: Option<PathBuf> = None;
    let mut to_stdout = false;
    let mut max_keys: usize = 1200;
    let mut i = 0usize;
    while i < args.len() {
        match args[i].as_str() {
            "--dir" => input_dir = Some(PathBuf::from(require_arg(args, &mut i, "--dir")?)),
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--stdout" => to_stdout = true,
            "--max-keys" => {
                max_keys = require_arg(args, &mut i, "--max-keys")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --max-keys: {e}")))?;
            }
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if input_file.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                input_file = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }

    if let Some(dir) = input_dir {
        let out_dir = out_path
            .ok_or_else(|| OzError::InvalidFormat("parse-anim --dir requires --out <dir>".into()))?;
        let (ok, failed) = parse_anim_dir_to_oganim(&dir, &out_dir, max_keys)?;
        println!("Converted {ok} animation(s) ({failed} failed) -> {}", out_dir.display());
        return Ok(());
    }

    let src = input_file
        .ok_or_else(|| OzError::InvalidFormat("parse-anim requires <in.anim> or --dir <dir>".into()))?;
    let parsed = parse_unity_anim_file(&src, max_keys)?;
    if to_stdout {
        use std::io::Write;
        let stdout = std::io::stdout();
        let mut handle = std::io::BufWriter::with_capacity(256 * 1024, stdout.lock());
        parsed.write_oganim(&mut handle)?;
        handle.flush()?;
        return Ok(());
    }
    let out_p = out_path
        .ok_or_else(|| OzError::InvalidFormat("parse-anim requires --stdout or --out <file>".into()))?;
    parsed.save_oganim(&out_p)?;
    println!(
        "Parsed {} (duration={:.3}s, rot={}, pos={}, scale={}, bs={}) -> {}",
        parsed.name,
        parsed.duration,
        parsed.rot.curves.len(),
        parsed.pos.curves.len(),
        parsed.scale.curves.len(),
        parsed.blendshape.curves.len(),
        out_p.display()
    );
    Ok(())
}

fn cmd_decode_glb(args: &[String]) -> Result<()> {
    let mut input: Option<PathBuf> = None;
    let mut out_path: Option<PathBuf> = None;
    let mut to_stdout = false;
    let mut max_tex_dim: u32 = 0;
    let mut i = 0usize;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--stdout" => to_stdout = true,
            "--max-tex-dim" => {
                max_tex_dim = require_arg(args, &mut i, "--max-tex-dim")?
                    .parse::<u32>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --max-tex-dim: {e}")))?;
            }
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if input.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                input = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }
    let src = input.ok_or_else(|| OzError::InvalidFormat("decode-glb requires <in.glb>".into()))?;
    let sc = decode_glb_to_scene(&src, max_tex_dim)?;
    if to_stdout {
        use std::io::Write;
        let stdout = std::io::stdout();
        let mut bw = std::io::BufWriter::with_capacity(512 * 1024, stdout.lock());
        sc.write_ogscene(&mut bw)?;
        bw.flush()?;
        return Ok(());
    }
    let out_p = out_path
        .ok_or_else(|| OzError::InvalidFormat("decode-glb requires --stdout or --out <file>".into()))?;
    sc.save_ogscene(&out_p)?;
    println!(
        "Decoded GLB {} (submeshes={}, verts={}, tris={}, bones={}, images={}) -> {}",
        src.display(),
        sc.submeshes.len(),
        sc.total_verts,
        sc.total_tris,
        sc.bones.len(),
        sc.images.len(),
        out_p.display()
    );
    Ok(())
}

fn cmd_diff_res_dat(args: &[String]) -> Result<()> {
    let mut files: Vec<PathBuf> = Vec::new();
    let mut as_json = false;
    let mut out_path: Option<PathBuf> = None;
    let mut i = 0usize;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => as_json = true,
            "--out" => out_path = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => files.push(PathBuf::from(pos)),
        }
        i += 1;
    }
    if files.len() != 2 {
        return Err(OzError::InvalidFormat(
            "diff-res-dat requires <old.dat> <new.dat>".into(),
        ));
    }
    let old_res = NapResDat::parse(&fs::read(&files[0])?)?;
    let new_res = NapResDat::parse(&fs::read(&files[1])?)?;
    let diff = diff_res_dat(&old_res, &new_res);
    let body = serde_json::to_string_pretty(&diff)?;
    if let Some(op) = out_path {
        if let Some(parent) = op.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)?;
            }
        }
        let tmp = op.with_file_name(format!(
            ".{}.{}.tmp",
            op.file_name().and_then(|s| s.to_str()).unwrap_or("diff.json"),
            std::process::id()
        ));
        fs::write(&tmp, &body)?;
        og_core::atomic_replace_file(&tmp, &op)?;
    }
    if as_json {
        println!("{}", serde_json::to_string(&diff)?);
    } else {
        println!(
            "Res.dat diff: shared_blocks={} +blocks={} -blocks={} +asset_hashes={} -asset_hashes={} +bundle_hashes={} -bundle_hashes={}",
            diff.shared_blocks_count,
            diff.added_blocks.len(),
            diff.removed_blocks.len(),
            diff.added_asset_hashes_count,
            diff.removed_asset_hashes_count,
            diff.added_bundle_hashes_count,
            diff.removed_bundle_hashes_count
        );
    }
    Ok(())
}

fn cmd_scan_vfx(args: &[String]) -> Result<()> {
    let mut jsonl: Option<PathBuf> = None;
    let mut as_json = false;
    let mut i = 0usize;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => as_json = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => {
                if jsonl.is_some() {
                    return Err(OzError::InvalidFormat(format!(
                        "Unexpected argument: {pos}"
                    )));
                }
                jsonl = Some(PathBuf::from(pos));
            }
        }
        i += 1;
    }
    let path = jsonl.ok_or_else(|| {
        OzError::InvalidFormat("scan-vfx requires <oz_index_records.jsonl>".into())
    })?;
    let scan = scan_vfx_index_jsonl(&path)?;
    if as_json {
        println!("{}", serde_json::to_string(&scan)?);
    } else {
        println!(
            "VFX scan {}: eff_prefabs={} evpats={}",
            path.display(),
            scan.eff_prefabs.len(),
            scan.evpats.len()
        );
    }
    Ok(())
}

fn cmd_build_asset_map(args: &[String], _profile: GameProfile) -> Result<()> {
    let mut game_root: Option<PathBuf> = None;
    let mut out_json: Option<PathBuf> = None;
    let mut from_jsonl: Option<PathBuf> = None;
    let mut write_jsonl: Option<PathBuf> = None;
    let mut max_blocks: usize = 0;
    let mut chunk_size: usize = 128;
    let mut blocks_indexed: usize = 0;
    let mut failed_chunks: usize = 0;
    let mut emit_progress = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => out_json = Some(PathBuf::from(require_arg(args, &mut i, "--out")?)),
            "--from-jsonl" => {
                from_jsonl = Some(PathBuf::from(require_arg(args, &mut i, "--from-jsonl")?))
            }
            "--write-jsonl" => {
                write_jsonl = Some(PathBuf::from(require_arg(args, &mut i, "--write-jsonl")?))
            }
            "--max-blocks" => {
                max_blocks = require_arg(args, &mut i, "--max-blocks")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --max-blocks: {e}")))?;
            }
            "--chunk-size" => {
                chunk_size = require_arg(args, &mut i, "--chunk-size")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --chunk-size: {e}")))?;
            }
            "--blocks-indexed" => {
                blocks_indexed = require_arg(args, &mut i, "--blocks-indexed")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --blocks-indexed: {e}")))?;
            }
            "--failed-chunks" => {
                failed_chunks = require_arg(args, &mut i, "--failed-chunks")?
                    .parse::<usize>()
                    .map_err(|e| OzError::InvalidFormat(format!("Invalid --failed-chunks: {e}")))?;
            }
            "--progress" => emit_progress = true,
            s if s.starts_with('-') => {
                return Err(OzError::InvalidFormat(format!("Unknown option: {s}")));
            }
            pos => game_root = Some(PathBuf::from(pos)),
        }
        i += 1;
    }
    let root = game_root
        .ok_or_else(|| OzError::InvalidFormat("build-asset-map requires <game_root>".into()))?;
    let out_p = out_json
        .ok_or_else(|| OzError::InvalidFormat("build-asset-map requires --out <map.json>".into()))?;
    let doc = if let Some(jp) = from_jsonl.as_deref() {
        og_core::games::hsr::map::build_hsr_asset_map_from_jsonl(
            jp,
            &root,
            &out_p,
            blocks_indexed,
            failed_chunks,
        )?
    } else {
        og_core::games::hsr::map::build_hsr_asset_map_with_options(
            &root,
            &out_p,
            max_blocks,
            chunk_size,
            write_jsonl.as_deref(),
            emit_progress,
        )?
    };
    println!(
        "Built HSR asset map (v{}): blocks={} failed={} cabs={} assets={} entries={} elapsed_s={:.2} -> {}",
        doc.schema_version,
        doc.blocks_indexed,
        doc.failed_blocks,
        doc.total_cabs,
        doc.total_assets,
        doc.entries.len(),
        doc.elapsed_s,
        out_p.display()
    );
    Ok(())
}

fn cmd_load_materials(args: &[String]) -> Result<()> {
    let dir = args.first().ok_or_else(|| OzError::InvalidFormat("Usage: load-materials <model_dir>".into()))?;
    let mats = og_core::materials::load_game_materials(Path::new(dir))?;
    println!("{}", serde_json::to_string(&mats)?);
    Ok(())
}

fn cmd_resolve_mat_tex(args: &[String]) -> Result<()> {
    let mut dest_dir: Option<PathBuf> = None;
    let mut tex_pid: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--tex-pathid" => { tex_pid = args.get(i + 1).map(PathBuf::from); i += 2; }
            other => { if dest_dir.is_none() { dest_dir = Some(PathBuf::from(other)); } i += 1; }
        }
    }
    let (Some(dd), Some(tp)) = (dest_dir, tex_pid) else {
        return Err(OzError::InvalidFormat("Usage: resolve-mat-tex <dest_dir> --tex-pathid <json>".into()));
    };
    let res = og_core::materials::resolve_material_textures(&dd, &tp)?;
    println!("{}", serde_json::to_string(&res)?);
    Ok(())
}

fn cmd_scan_blocks(args: &[String]) -> Result<()> {
    let mut game_root: Option<PathBuf> = None;
    let mut files_root: Option<PathBuf> = None;
    let mut blk_dirs: Vec<PathBuf> = Vec::new();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--files-root" => { files_root = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--blk-dir" => { if let Some(d) = args.get(i + 1) { blk_dirs.push(PathBuf::from(d)); } i += 2; }
            other => { if game_root.is_none() { game_root = Some(PathBuf::from(other)); } i += 1; }
        }
    }
    let gr = game_root.ok_or_else(|| OzError::InvalidFormat("Usage: scan-blocks <game_root> --files-root <dir> --blk-dir <dir>".into()))?;
    let fr = files_root.unwrap_or_else(|| gr.clone());
    let res = og_core::fs_scan::collect_ordered_blks_with_prio(&gr, &fr, &blk_dirs)?;
    println!("{}", serde_json::to_string(&res)?);
    Ok(())
}

fn cmd_dir_sizes(args: &[String]) -> Result<()> {
    let paths: Vec<PathBuf> = args.iter().map(PathBuf::from).collect();
    let stats = og_core::fs_scan::dir_stats_parallel(&paths);
    println!("{}", serde_json::to_string(&stats)?);
    Ok(())
}

fn cmd_extract_apk_blks(args: &[String]) -> Result<()> {
    if args.len() < 2 {
        return Err(OzError::InvalidFormat("Usage: extract-apk-blks <apk_path> <extract_root>".into()));
    }
    let st = og_core::zip_io::extract_apk_asset_blocks(Path::new(&args[0]), Path::new(&args[1]))?;
    println!("{}", serde_json::to_string(&st)?);
    Ok(())
}

fn cmd_validate_zzz_index(args: &[String]) -> Result<()> {
    let mut map_dir: Option<PathBuf> = None;
    let mut game_root: Option<PathBuf> = None;
    let mut files_root: Option<PathBuf> = None;
    let mut blk_dirs: Vec<PathBuf> = Vec::new();
    let mut cab_bin: Option<PathBuf> = None;
    let mut target_base: Option<String> = None;
    let mut sections_file: Option<PathBuf> = None;
    let mut fix = true;
    let mut allow_scan = true;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--game-root" => { game_root = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--files-root" => { files_root = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--blk-dir" => { if let Some(d) = args.get(i + 1) { blk_dirs.push(PathBuf::from(d)); } i += 2; }
            "--cab-bin" => { cab_bin = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--target-base" => { target_base = args.get(i + 1).cloned(); i += 2; }
            "--sections-file" => { sections_file = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--no-fix" => { fix = false; i += 1; }
            "--no-scan" => { allow_scan = false; i += 1; }
            other => { if map_dir.is_none() { map_dir = Some(PathBuf::from(other)); } i += 1; }
        }
    }
    let mdir = map_dir.ok_or_else(|| OzError::InvalidFormat("Usage: validate-zzz-index <map_dir> [options]".into()))?;
    let report = og_core::games::zzz::oz_validate::validate_and_repair_indexes(&og_core::games::zzz::oz_validate::ValidateOptions {
        map_dir: mdir,
        game_root,
        files_root,
        blk_dirs,
        cab_bin,
        target_base_win: target_base,
        sections_index_file: sections_file,
        fix,
        allow_scan,
    })?;
    println!("{}", serde_json::to_string(&report)?);
    Ok(())
}

fn cmd_bundle_prebuilt_index(args: &[String]) -> Result<()> {
    let mut map_dir: Option<PathBuf> = None;
    let mut out_zip: Option<PathBuf> = None;
    let mut game_root: Option<PathBuf> = None;
    let mut files_root: Option<PathBuf> = None;
    let mut blk_dirs: Vec<PathBuf> = Vec::new();
    let mut cab_bin: Option<PathBuf> = None;
    let mut target_base: Option<String> = None;
    let mut sections_file: Option<PathBuf> = None;
    let mut res_dat_cache: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--out" => { out_zip = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--game-root" => { game_root = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--files-root" => { files_root = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--blk-dir" => { if let Some(d) = args.get(i + 1) { blk_dirs.push(PathBuf::from(d)); } i += 2; }
            "--cab-bin" => { cab_bin = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--target-base" => { target_base = args.get(i + 1).cloned(); i += 2; }
            "--sections-file" => { sections_file = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--res-dat-cache" => { res_dat_cache = args.get(i + 1).map(PathBuf::from); i += 2; }
            other => { if map_dir.is_none() { map_dir = Some(PathBuf::from(other)); } i += 1; }
        }
    }
    let (Some(mdir), Some(oz)) = (map_dir, out_zip) else {
        return Err(OzError::InvalidFormat("Usage: bundle-prebuilt-index <map_dir> --out <zip> [options]".into()));
    };
    let done = og_core::games::zzz::oz_validate::bundle_prebuilt_index_snapshot(&og_core::games::zzz::oz_validate::BundlePrebuiltOptions {
        map_dir: mdir,
        out_zip: oz,
        game_root,
        files_root,
        blk_dirs,
        cab_bin,
        target_base_win: target_base,
        sections_index_file: sections_file,
        res_dat_cache,
    })?;
    println!("{}", done.display());
    Ok(())
}

fn cmd_build_zzz_supplementary(args: &[String]) -> Result<()> {
    let dir = args.first().ok_or_else(|| OzError::InvalidFormat("Usage: build-zzz-supplementary <map_dir>".into()))?;
    let summary = og_core::games::zzz::oz_index::build_supplementary_indexes_from_asset_map(Path::new(dir))?;
    println!("{}", serde_json::to_string(&summary)?);
    Ok(())
}

fn cmd_catalog(args: &[String]) -> Result<()> {
    let Some(op) = args.first().map(String::as_str) else {
        return Err(OzError::InvalidFormat("Usage: catalog <op> --input <json> [--textmap-names <json>]".into()));
    };
    let mut input: Option<PathBuf> = None;
    let mut tmn: Option<PathBuf> = None;
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--input" => { input = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--textmap-names" => { tmn = args.get(i + 1).map(PathBuf::from); i += 2; }
            _ => { i += 1; }
        }
    }
    let inp = input.ok_or_else(|| OzError::InvalidFormat("Missing --input".into()))?;
    let val: serde_json::Value = serde_json::from_str(&fs::read_to_string(inp)?)?;
    let out = og_core::games::zzz::catalog::dispatch_catalog_op(op, &val, tmn.as_deref())
        .map_err(OzError::InvalidFormat)?;
    println!("{}", serde_json::to_string(&out)?);
    Ok(())
}

fn cmd_textmap_export_subset(args: &[String]) -> Result<()> {
    let mut input: Option<PathBuf> = None;
    let mut out_p: Option<PathBuf> = None;
    let mut fmt = String::new();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--input" => { input = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--out" => { out_p = args.get(i + 1).map(PathBuf::from); i += 2; }
            "--fmt" => { fmt = args.get(i + 1).cloned().unwrap_or_default(); i += 2; }
            _ => { i += 1; }
        }
    }
    let (Some(inp), Some(op)) = (input, out_p) else {
        return Err(OzError::InvalidFormat("Usage: textmap-export-subset --input <rows.json> --out <file> [--fmt json|txt|srt]".into()));
    };
    let rows: Vec<(String, String)> = serde_json::from_str(&fs::read_to_string(inp)?)?;
    let res = og_core::textmap::export_textmap_subset(&rows, &op, &fmt)?;
    println!("{}", res.display());
    Ok(())
}

fn cmd_app_util(args: &[String]) -> Result<()> {
    let Some(sub) = args.first().map(String::as_str) else {
        return Err(OzError::InvalidFormat("Usage: app-util <sha256|parse-version|log-tail> ...".into()));
    };
    match sub {
        "sha256" => {
            let p = args.get(1).ok_or_else(|| OzError::InvalidFormat("Missing file path".into()))?;
            println!("{}", og_core::app_utils::sha256_file(Path::new(p))?);
        }
        "parse-version" => {
            let v = args.get(1).map(String::as_str).unwrap_or("");
            println!("{}", serde_json::to_string(&og_core::app_utils::parse_version(v))?);
        }
        "log-tail" => {
            let p = args.get(1).ok_or_else(|| OzError::InvalidFormat("Missing log path".into()))?;
            let max_lines: usize = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(200);
            let max_bytes: u64 = args.get(3).and_then(|s| s.parse().ok()).unwrap_or(65_536);
            print!("{}", og_core::app_utils::read_log_tail(Path::new(p), max_lines, max_bytes)?);
        }
        other => return Err(OzError::InvalidFormat(format!("Unknown app-util op: {other}"))),
    }
    Ok(())
}

fn cmd_endfield_cdn(args: &[String]) -> Result<()> {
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

fn cmd_endfield_vfs(args: &[String]) -> Result<()> {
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

fn cmd_endfield_probe(args: &[String]) -> Result<()> {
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

fn cmd_endfield_manifest(args: &[String]) -> Result<()> {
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

fn cmd_endfield_table(args: &[String]) -> Result<()> {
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

fn cmd_endfield_audio(args: &[String]) -> Result<()> {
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

fn cmd_endfield_catalog(args: &[String]) -> Result<()> {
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

fn cmd_endfield_export(args: &[String]) -> Result<()> {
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

fn run(args: &[String]) -> Result<()> {
    let (profile, clean_args) = extract_global_game_flag(args)?;
    let Some(cmd) = clean_args.first().map(String::as_str) else {
        print_help();
        return Ok(());
    };
    let rest = &clean_args[1..];
    match cmd {
        "--version" | "-V" => {
            println!("opengacha-rs {VERSION}");
            Ok(())
        }
        "--help" | "-h" | "help" => {
            print_help();
            Ok(())
        }
        "games" => cmd_games(rest),
        "inspect" => cmd_inspect(rest),
        "blk-list" | "bundle-list" => cmd_blk_list(rest, profile),
        "blk-unpack" | "bundle-unpack" => cmd_blk_unpack(rest, profile),
        "dump-index" => cmd_dump_index(rest, profile),
        "build-asset-map" => cmd_build_asset_map(rest, profile),
        "parse-anim" => cmd_parse_anim(rest),
        "decode-glb" => cmd_decode_glb(rest),
        "diff-res-dat" => cmd_diff_res_dat(rest),
        "scan-vfx" => cmd_scan_vfx(rest),
        "merge-glb" => cmd_merge_glb(rest),
        "parse-vfx" => cmd_parse_vfx(rest),
        "cab-map" => cmd_cab_map(rest),
        "merge-oz-jsonl" => cmd_merge_oz_jsonl(rest),
        "build-zzz-index" => cmd_build_zzz_index(rest),
        "rebuild-zzz-media" => cmd_rebuild_zzz_media(rest),
        "audio-index" => cmd_audio_index(rest),
        "audio-extract-entries" => cmd_audio_extract_entries(rest),
        "bnk-info" => cmd_bnk_info(rest),
        "build-vfx-bundle" => cmd_build_vfx_bundle(rest),
        "diff-catalog" => cmd_diff_catalog(rest),
        "decode-obj" => cmd_decode_obj(rest),
        "load-materials" => cmd_load_materials(rest),
        "resolve-mat-tex" => cmd_resolve_mat_tex(rest),
        "scan-blocks" => cmd_scan_blocks(rest),
        "dir-sizes" => cmd_dir_sizes(rest),
        "extract-apk-blks" => cmd_extract_apk_blks(rest),
        "validate-zzz-index" => cmd_validate_zzz_index(rest),
        "bundle-prebuilt-index" => cmd_bundle_prebuilt_index(rest),
        "build-zzz-supplementary" => cmd_build_zzz_supplementary(rest),
        "catalog" => cmd_catalog(rest),
        "textmap-export-subset" => cmd_textmap_export_subset(rest),
        "app-util" => cmd_app_util(rest),
        "export" => cmd_export(rest, profile),
        "extract-lights" => cmd_extract_lights(rest, profile),
        "scan-blks" => cmd_scan_blks(rest, profile),
        "pck-list" => cmd_pck_list(rest),
        "pck-extract" => cmd_pck_extract(rest),
        "wem-decode" => cmd_wem_decode(rest),
        "audio-map" => cmd_audio_map(rest),
        "res-dat" => cmd_res_dat(rest),
        "textmap" => cmd_textmap(rest, profile),
        "sophon" => cmd_sophon(rest),
        "endfield-cdn" => cmd_endfield_cdn(rest),
        "endfield-vfs" => cmd_endfield_vfs(rest),
        "endfield-probe" => cmd_endfield_probe(rest),
        "endfield-manifest" => cmd_endfield_manifest(rest),
        "endfield-table" => cmd_endfield_table(rest),
        "endfield-audio" => cmd_endfield_audio(rest),
        "endfield-catalog" => cmd_endfield_catalog(rest),
        "endfield-export" => cmd_endfield_export(rest),
        other => Err(OzError::InvalidFormat(format!("Unknown command: {other}"))),
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("error: {err}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_decimal_and_hex_u64_ids() {
        assert_eq!(
            parse_u64_id("16785335068205920427").unwrap(),
            16785335068205920427
        );
        assert_eq!(parse_u64_id("0xff").unwrap(), 255);
        assert!(parse_u64_id("not_a_num").is_err());
    }

    #[test]
    fn cli_version_and_help_succeed() {
        run(&["--version".to_string()]).unwrap();
        run(&["--help".to_string()]).unwrap();
    }

    #[test]
    fn phase3_arg_validation_and_sanitization() {
        assert_eq!(sanitize_asset_filename("a/b:c*?", "fb"), "a_b_c__");
        assert_eq!(sanitize_asset_filename("...", "fallback"), "fallback");
        let parsed =
            parse_class_filter_csv("Texture2D,Mesh,Sprite,AnimationClip,Font,Light,RenderSettings")
                .unwrap();
        assert!(parsed.contains(&74));
        assert!(parsed.contains(&128));
        assert!(parsed.contains(&108));
        assert!(parsed.contains(&104));
        assert!(parse_class_filter_csv("NotAClass").is_err());
        assert!(run(&["export".to_string()]).is_err());
        assert!(run(&["scan-blks".to_string()]).is_err());
        assert!(run(&["wem-decode".to_string()]).is_err());
        assert!(run(&["extract-lights".to_string()]).is_err());
    }
}
