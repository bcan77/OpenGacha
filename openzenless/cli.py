"""Command-line interface for OpenZenless."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__, audio_map, config as cfg, diff, error_reporting, storage, telemetry, updater
cfg.configure_gpu_env()
from .adb_import import (
    detect_remote_files_dir,
    detect_zzz_package,
    ensure_adb_available,
    find_adb,
    list_adb_devices,
    pull_from_phone,
)
from .cdn_downloader import (
    DOWNLOAD_PROFILES,
    VOICE_LANGS,
    download_pc_build,
    fetch_zzz_cdn_info,
    init_cdn_workspace,
    resolve_and_download_targeted_blks,
)
from .containers import detect_magic, format_hex_dump, human_size, parse_akpk, scan_blk_json
from .tools import (
    ensure_adb,
    ensure_blender,
    ensure_dotnet,
    ensure_extractor_tools,
    ensure_vgmstream,
    ensure_wine,
    get_environment_status,
)
from .indexer import (
    build_asset_map,
    build_supplementary_indexes_from_asset_map,
    ensure_prebuilt_index_loaded,
    invalidate_index_cache,
    load_cached_textmap_entries,
    load_oz_character_index,
    load_oz_entities_index,
    load_oz_map_index,
    search_textmap,
    export_textmap_subset,
    sync_ondemand_blks_index,
    validate_and_repair_indexes,
)
from .exporters import (
    collect_entry_required_blks,
    collect_map_required_blks,
    export_audio_pck,
    export_blk_asset_types,
    export_character_animations_only,
    export_character_full,
    export_data_pack,
    export_entity_full,
    export_fonts,
    export_full_game,
    export_scene_map,
    export_spine_rig,
    export_ui_sprite_group,
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="openzenless",
        description="OpenZenless — OpenIV-style ZZZ proprietary file viewer & batch exporter.",
    )
    p.add_argument("-V", "--version", action="version", version=f"OpenZenless {__version__}")
    sub = p.add_subparsers(dest="cmd")

    p_gui = sub.add_parser("gui", help="Launch the PySide6 desktop GUI (default)")
    p_gui.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="Path to ZZZ Android/PC build root")

    p_ver = sub.add_parser("version", help="Check ZZZ build revisions, container counts, and CLI/Wine health")
    p_ver.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="Path to ZZZ Android/PC build root")
    p_ver.add_argument("--json", action="store_true", help="Output JSON")

    p_ins = sub.add_parser("inspect", help="Inspect binary magic, AKPK tables, and hex dump of a file")
    p_ins.add_argument("file", type=Path, help="Path to .blk, .pck, .dat, .so, etc.")
    p_ins.add_argument("--offset", default="0x0", help="Hex or decimal byte offset (default: 0x0)")
    p_ins.add_argument("--length", type=int, default=256, help="Number of bytes to hex-dump (default: 256)")

    p_pck = sub.add_parser("unpack-pck", help="Extract .bnk/.wem entries from a Wwise AKPK .pck file")
    p_pck.add_argument("pck", type=Path, help="Path to .pck file")
    p_pck.add_argument("out_dir", type=Path, help="Destination directory")
    p_pck.add_argument("--limit", type=int, default=0, help="Max entries to extract (0 = all)")

    p_blk = sub.add_parser("scan-blk", help="Dump Unity asset JSONs from a .blk file via AnimeStudio.CLI")
    p_blk.add_argument("blk", type=Path, help="Path to .blk file")
    p_blk.add_argument("--out-dir", type=Path, default=None, help="Output directory (defaults to cache)")
    p_blk.add_argument("--types", nargs="+", default=None, help="Unity asset types to dump")

    p_phone = sub.add_parser("pull-phone", help="Pull ZZZ game files & split APKs from an ADB-connected Android phone")
    p_phone.add_argument("--dest", type=Path, default=Path.home() / "OpenZenless_ZZZ_Android", help="Destination folder")
    p_phone.add_argument("--serial", default="", help="ADB device serial (optional if one device connected)")
    p_phone.add_argument("--pkg", default="", help="Android package name (default: auto-detect com.HoYoverse.Nap / com.miHoYo.Nap)")
    p_phone.add_argument("--remote-dir", default="", help="On-device files/ directory (e.g. /sdcard/Download/com.HoYoverse.Nap/files)")
    p_phone.add_argument("--no-files", action="store_true", help="Skip pulling files/ game assets")
    p_phone.add_argument("--no-apks", action="store_true", help="Skip pulling split APKs")
    p_phone.add_argument("--no-extract-apk-blocks", action="store_true", help="Skip extracting base .blk files from split_UnityDataAssetPack.apk")
    p_phone.add_argument("--no-auto-install-adb", action="store_true", help="Do not auto-install Google Platform-Tools (adb) if missing")

    p_cdn = sub.add_parser(
        "download-pc",
        aliases=["download-cdn"],
        help="Download full, partial, or targeted `.blk` files from HoYoverse CDN",
    )
    p_cdn.add_argument("--dest", type=Path, default=Path.home() / "OpenZenless_ZZZ_PC", help="Destination root folder")
    p_cdn.add_argument("--region", choices=["global", "cn"], default="global", help="HoYoverse server region (default: global)")
    p_cdn.add_argument("--profile", choices=list(DOWNLOAD_PROFILES.keys()), default="assets", help="Download scope (default: assets)")
    p_cdn.add_argument(
        "--langs", nargs="*", default=[], choices=[c for c, _ in VOICE_LANGS],
        help="Optional voice language packs (en-us, ja-jp, zh-cn, ko-kr)",
    )
    p_cdn.add_argument("--blks", nargs="+", default=None, help="Pull only specific `.blk` filename(s) from HoYoverse CDN")
    p_cdn.add_argument("--target", default="", help="Pull only the `.blk` files needed for a named character, entity, or map")
    p_cdn.add_argument("--workers", type=int, default=4, help="Concurrent download workers (1-8, default: 4)")
    p_cdn.add_argument("--info", action="store_true", help="Query live version & profile sizes without downloading")
    p_cdn.add_argument("--ignore-space-check", action="store_true", help="Skip free disk space verification")

    p_tools = sub.add_parser("setup-tools", help="Check or auto-install portable tools (AnimeStudio.CLI, Wine, .NET 9, ADB, vgmstream, Blender)")
    p_tools.add_argument("--check", action="store_true", help="Print detected OS, Python deps & tool health without installing")
    p_tools.add_argument("--json", action="store_true", help="Output environment status JSON (with --check)")
    p_tools.add_argument("--all", action="store_true", help="Auto-install core tools plus ADB and Blender")
    p_tools.add_argument("--adb", action="store_true", help="Auto-install Google Android Platform-Tools (adb)")
    p_tools.add_argument("--vgmstream", action="store_true", help="Auto-install portable vgmstream-cli")
    p_tools.add_argument("--wine", action="store_true", help="Auto-install portable WoW64 Wine (Linux x86_64)")
    p_tools.add_argument("--dotnet", action="store_true", help="Auto-install portable .NET 9 SDK")
    p_tools.add_argument("--blender", action="store_true", help="Auto-install portable Blender 4.2 LTS")

    p_idx = sub.add_parser("index", help="Build or incrementally update OZ asset indexes and CABMap")
    p_idx.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="Path to ZZZ Android/PC build root")
    p_idx.add_argument("--force", action="store_true", help="Ignore incremental .blk state cache and rescan all .blk files")
    p_idx.add_argument("--workers", type=int, default=None, help="Override AnimeStudio indexing worker count")
    p_idx.add_argument("--supplementary", action="store_true", help="Also upgrade supplementary entity/media indexes from zzz_assets_map.json")
    p_idx.add_argument("--validate", action="store_true", help="Validate and repair existing OZ indexes without full rescan")

    p_amap = sub.add_parser("build-audio-map", help="Build or inspect OpenZenless native Wwise Audio Map (.ozam)")
    p_amap.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="Path to ZZZ Android/PC build root")
    p_amap.add_argument("--out", type=Path, default=None, help="Output .ozam path (defaults to cache/asset_map/oz_audio_map.ozam)")
    p_amap.add_argument("--no-hirc", action="store_true", help="Skip SoundBank HIRC 32-bit WEM event scan")
    p_amap.add_argument("--stats", action="store_true", help="Print existing Audio Map statistics without rebuilding")

    p_diff = sub.add_parser("diff", help="Compare two Res.dat manifests and map newly added assets")
    p_diff.add_argument("--old", type=Path, required=True, help="Baseline older Res.dat file")
    p_diff.add_argument("--new", type=Path, required=True, help="Newer Res.dat file")
    p_diff.add_argument("--limit", type=int, default=20, help="Max items shown per category (0 = all)")
    p_diff.add_argument("--json", action="store_true", help="Print structured JSON output")

    p_upd = sub.add_parser("check-update", help="Check GitHub Releases for a newer version of OpenZenless")
    p_upd.add_argument("--prerelease", action="store_true", help="Include pre-release tags when checking GitHub Releases")
    p_upd.add_argument("--json", action="store_true", help="Print structured JSON output")

    p_tel = sub.add_parser("telemetry", help="Inspect or configure opt-in OpenZenless telemetry")
    p_tel.add_argument("--status", action="store_true", help="Print current telemetry consent state and endpoint")
    p_tel.add_argument("--enable", action="store_true", help="Opt in to anonymous export metrics & crash reporting")
    p_tel.add_argument("--disable", action="store_true", help="Opt out of all telemetry")
    p_tel.add_argument("--ping", action="store_true", help="Send a test daily telemetry ping immediately")
    p_tel.add_argument("--json", action="store_true", help="Print structured JSON output")

    p_store = sub.add_parser("storage", help="Scan or clear OpenZenless components & cache storage")
    p_store.add_argument("--scan", action="store_true", help="Print disk usage of portable tools & caches")
    p_store.add_argument("--clear-cache", default="", help="Clear a named cache bucket (e.g. audio_preview, preview_2d, portraits, cdn_blks)")
    p_store.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="Active ZZZ build/workspace root")
    p_store.add_argument("--json", action="store_true", help="Print structured JSON output")

    p_tm = sub.add_parser("textmap-search", help="Search decoded ZZZ TextMap strings & subtitles")
    p_tm.add_argument("query", nargs="?", default="", help="Space-separated search terms")
    p_tm.add_argument("--mode", choices=["all", "subtitles", "characters", "items"], default="all")
    p_tm.add_argument("--limit", type=int, default=50, help="Max results to return")
    p_tm.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="ZZZ build root for TextMap extraction")
    p_tm.add_argument("--export", type=Path, default=None, help="Export filtered rows to .json, .txt, or .srt")
    p_tm.add_argument("--json", action="store_true", help="Print JSON output")

    p_exp = sub.add_parser(
        "export",
        help="Batch/pipeline export: character, animations, monster, npc, weapon, prop, map, stage, spine, sprites, data, fonts, assets, audio, or full",
    )
    p_exp.add_argument(
        "scope",
        choices=[
            "character", "animations", "monster", "npc", "weapon", "prop",
            "map", "stage", "scene", "spine", "sprites", "data",
            "fonts", "assets", "audio", "full",
        ],
        help="What to export",
    )
    p_exp.add_argument("--name", default="", help="Character, entity, map, stage, spine rig, sprite pack, or data pack name")
    p_exp.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="Path to ZZZ build root")
    p_exp.add_argument("--source", type=Path, default=None, help="Source .blk, .pck, or folder (for fonts/assets/audio)")
    p_exp.add_argument("--out-dir", type=Path, default=cfg.FINAL_ROOT / "Exports", help="Destination directory")
    p_exp.add_argument("--types", nargs="+", default=["Texture2D", "Sprite"], help="Unity asset types (for 'assets' scope)")
    p_exp.add_argument("--mode", choices=["Convert", "JSON", "Raw"], default="Convert", help="AnimeStudio CLI export mode")
    p_exp.add_argument("--filter", default="", help="Asset name substring filter (for 'assets' scope)")
    p_exp.add_argument("--glb", action="store_true", help="Convert character/entity FBX to GLB + facial morphs via Blender")
    p_exp.add_argument("--no-resume", action="store_true", help="Disable resume for map/stage pipeline")
    p_exp.add_argument("--workers", type=int, default=1, help="Concurrent map workers")
    p_exp.add_argument("--limit", type=int, default=0, help="Max audio entries per .pck (0 = all)")
    p_exp.add_argument("--no-wwise-map", action="store_true", help="Disable OpenZenless native Audio Map auto-naming/sorting")
    p_exp.add_argument("--wav", action="store_true", help="Decode extracted .wem audio to .wav via vgmstream-cli")
    p_exp.add_argument("--no-bnk", action="store_true", help="Do not extract embedded .wem entries from Wwise .bnk SoundBanks")
    p_exp.add_argument("--skip-chars", action="store_true", help="Skip characters in 'full' export")
    p_exp.add_argument("--skip-scenes", action="store_true", help="Skip scenes in 'full' export")
    p_exp.add_argument("--skip-fonts", action="store_true", help="Skip fonts in 'full' export")
    p_exp.add_argument("--skip-audio", action="store_true", help="Skip audio in 'full' export")
    p_exp.add_argument("--dry-run", action="store_true", help="Preview 'full' export plan without running")
    p_exp.add_argument("--no-cdn-pull", action="store_true", help="Disable automatic pulling of missing .blk files from HoYoverse CDN")
    p_exp.add_argument("--cdn-region", choices=["global", "cn"], default=None, help="HoYoverse CDN server region for on-demand .blk pulls")
    return p


def _cli_print_report(report: dict) -> None:
    md_path = report.get("md_path") or ""
    gh_url = report.get("github_url") or ""
    if md_path:
        print(f"\n[OpenZenless] Crash report saved to: {md_path}", file=sys.stderr)
    if gh_url:
        print(f"[OpenZenless] Report this issue on GitHub:\n{gh_url}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.cmd or "gui"

    if cmd == "gui":
        from .gui import launch_gui
        launch_gui(getattr(args, "root", cfg.GAME_ROOT))
        return 0

    error_reporting.install_global_error_hooks(on_report=_cli_print_report)

    if cmd == "version":
        v = cfg.collect_game_version(args.root)
        if args.json:
            print(json.dumps(v, indent=2))
        else:
            for k, val in v.items():
                print(f"{k:18s}: {val}")
        return 0

    if cmd == "inspect":
        if not args.file.is_file():
            print(f"File not found: {args.file}", file=sys.stderr)
            return 1
        magic, _ = detect_magic(args.file)
        print(f"File   : {args.file}")
        print(f"Size   : {args.file.stat().st_size:,} bytes ({human_size(args.file.stat().st_size)})")
        print(f"Format : {magic}")
        if args.file.suffix.lower() == ".pck":
            ak = parse_akpk(args.file)
            print(f"AKPK   : version={ak.get('version')} entries={len(ak.get('entries', []))}")
        off = int(args.offset, 16) if str(args.offset).lower().startswith("0x") else int(args.offset)
        with args.file.open("rb") as fh:
            fh.seek(max(0, off))
            print(format_hex_dump(fh.read(args.length), max(0, off)))
        return 0

    if cmd == "unpack-pck":
        ak = parse_akpk(args.pck)
        if ak.get("error"):
            print(ak["error"], file=sys.stderr)
            return 1
        args.out_dir.mkdir(parents=True, exist_ok=True)
        entries = ak["entries"][: args.limit] if args.limit > 0 else ak["entries"]
        with args.pck.open("rb") as src:
            for e in entries:
                src.seek(e["offset"])
                (args.out_dir / e["name"]).write_bytes(src.read(e["size"]))
        print(f"Extracted {len(entries)} entries to {args.out_dir}")
        return 0

    if cmd == "scan-blk":
        out_dir, rows, _log = scan_blk_json(args.blk, out_dir=args.out_dir, types=args.types)
        print(f"Scanned {args.blk.name}: {len(rows)} JSON assets in {out_dir}")
        for r in rows[:25]:
            print(f"  {r['type']:16s} {r['name']}")
        return 0

    if cmd == "pull-phone":
        adb_exe = find_adb()
        if not adb_exe:
            if args.no_auto_install_adb:
                print("Error: `adb` executable not found in PATH. Install Android Platform Tools or drop --no-auto-install-adb.", file=sys.stderr)
                return 1
            print("`adb` not found — auto-installing portable Google Platform-Tools...", flush=True)
            adb_exe = ensure_adb_available(log_cb=print)
        if not adb_exe:
            print("Error: Could not install `adb`. Tip: Download the official PC build directly with: openzenless download-pc", file=sys.stderr)
            return 1
        devices = [d for d in list_adb_devices(adb=adb_exe) if d["state"] == "device"]
        serial = args.serial.strip()
        if not serial:
            if not devices:
                print("Error: No authorized ADB device found. Check USB Debugging and `adb devices`.", file=sys.stderr)
                print("Tip: No Android device? Download the official PC build directly with: openzenless download-pc", file=sys.stderr)
                return 1
            if len(devices) > 1:
                print("Multiple ADB devices connected; pass --serial:", file=sys.stderr)
                for d in devices:
                    print(f"  {d['serial']} ({d['model']})", file=sys.stderr)
                return 2
            serial = devices[0]["serial"]
        pkg = args.pkg.strip()
        if not pkg:
            pkg, _apks = detect_zzz_package(serial, adb=adb_exe)
        if not pkg:
            print(f"Error: ZZZ package (com.HoYoverse.Nap / com.miHoYo.Nap) not found on {serial}.", file=sys.stderr)
            return 1
        remote_dir = args.remote_dir.strip()
        if not args.no_files and not remote_dir:
            remote_dir, msg = detect_remote_files_dir(serial, pkg, adb=adb_exe)
            if not remote_dir:
                print(f"Error: {msg}", file=sys.stderr)
                return 1
        try:
            out = pull_from_phone(
                dest_root=args.dest,
                serial=serial,
                pkg=pkg,
                remote_files_dir=remote_dir or None,
                pull_files=not args.no_files,
                pull_apks=not args.no_apks,
                extract_apk_blocks=not args.no_extract_apk_blocks,
                adb=adb_exe,
                log_cb=print,
            )
            print(f"Saved ZZZ files to: {out}")
            return 0
        except Exception as ex:
            rep = error_reporting.report_handled_error(
                exc_info=ex,
                title="Phone import failed",
                message=str(ex),
                context="cli:phone",
                wait_for_telemetry=True,
            )
            _cli_print_report(rep)
            print(f"Error: {ex}", file=sys.stderr)
            return 1

    if cmd in ("download-pc", "download-cdn"):
        try:
            if args.info:
                info = fetch_zzz_cdn_info(region=args.region, parse_game_manifest=True)
                print(f"Region  : {info['region_label']} ({info['region']})")
                print(f"Version : {info['version']} (build_id={info['build_id']})")
                print("Profiles:")
                for pk, st in info["profiles"].items():
                    gb = st["size"] / (1024 ** 3)
                    print(f"  {pk:8s}: {st['file_count']:6d} files, {gb:6.2f} GB — {DOWNLOAD_PROFILES[pk]}")
                print("Voice Packs:")
                for code, label in VOICE_LANGS:
                    v = info["voices"].get(code)
                    if v:
                        gb = v["size"] / (1024 ** 3)
                        print(f"  {code:8s}: {v['file_count']:5d} files, {gb:5.2f} GB ({label})")
                return 0
            if args.blks or args.target:
                init_cdn_workspace(args.dest, region=args.region)
                req_blks: list[str] = list(args.blks or ())
                p_hashes: list[str] = []
                b_hashes: list[str] = []
                if args.target:
                    ensure_prebuilt_index_loaded()
                    t_low = args.target.strip().lower()
                    matched = False
                    oz_chars = load_oz_character_index()
                    ck = next((k for k in oz_chars if k.lower() == t_low), None)
                    if ck is not None:
                        rec = oz_chars[ck]
                        req_blks.extend(collect_entry_required_blks(rec, include_anims=True, include_deps=True))
                        if rec.get("prefab_key"):
                            p_hashes.append(rec["prefab_key"])
                        p_hashes.extend(rec.get("anim_keys") or ())
                        b_hashes.extend(rec.get("bundle_hashes") or ())
                        matched = True
                    if not matched:
                        oz_ents = load_oz_entities_index()
                        for cat_k in ("monsters", "npcs", "weapons", "props"):
                            bucket = oz_ents.get(cat_k) or {}
                            ek = next((k for k in bucket if k.lower() == t_low), None)
                            if ek is not None:
                                rec = bucket[ek]
                                req_blks.extend(collect_entry_required_blks(rec, include_anims=True, include_deps=True))
                                if rec.get("prefab_key"):
                                    p_hashes.append(rec["prefab_key"])
                                p_hashes.extend(rec.get("anim_keys") or ())
                                b_hashes.extend(rec.get("bundle_hashes") or ())
                                matched = True
                                break
                    if not matched:
                        oz_maps = load_oz_map_index()
                        mk = next((k for k in oz_maps if k.lower() == t_low), None)
                        if mk is not None:
                            rec = oz_maps[mk]
                            req_blks.extend(collect_map_required_blks(mk, rec))
                            p_hashes.extend((rec.get("streaming") or {}).get("hashes") or ())
                            b_hashes.extend(rec.get("bundle_hashes") or ())
                            matched = True
                    if not matched:
                        print(f"Error: Target '{args.target}' not found in OZ character/entity/map index.", file=sys.stderr)
                        return 2
                pulled = resolve_and_download_targeted_blks(
                    args.dest,
                    blk_names=req_blks,
                    path_hashes=p_hashes,
                    bundle_hashes=b_hashes,
                    include_deps=True,
                    region=args.region,
                    workers=args.workers,
                    log_cb=print,
                    ignore_space_check=args.ignore_space_check,
                )
                if pulled:
                    sync_ondemand_blks_index(args.dest, pulled, log_cb=print)
                print(f"Pulled {len(pulled)} targeted .blk container(s) into {args.dest}")
                return 0
            out = download_pc_build(
                dest_root=args.dest,
                region=args.region,
                profile=args.profile,
                voice_langs=args.langs,
                workers=args.workers,
                log_cb=print,
                ignore_space_check=args.ignore_space_check,
            )
            print(f"Saved official ZZZ PC build to: {out}")
            return 0
        except Exception as ex:
            rep = error_reporting.report_handled_error(
                exc_info=ex,
                title=f"CLI {cmd} failed",
                message=str(ex),
                context=f"cli:{cmd}",
                wait_for_telemetry=True,
            )
            _cli_print_report(rep)
            print(f"Error: {ex}", file=sys.stderr)
            return 1

    if cmd == "setup-tools":
        if args.check:
            st = get_environment_status()
            if args.json:
                print(json.dumps(st, indent=2))
                return 0
            print(f"OS        : {st['os_detail']} ({st['arch']}, {st['display']}, pkg={st['pkg_manager']})")
            hw = st.get("hardware") or {}
            if hw:
                print(
                    f"Hardware  : {hw.get('cpu_threads')} CPU threads, "
                    f"{hw.get('ram_avail_gb')}/{hw.get('ram_total_gb')} GiB RAM free, "
                    f"GPU={hw.get('gpu_vendor')} "
                    f"(workers: index={hw.get('index_workers')}, blender={hw.get('blender_workers')}, chunk={hw.get('blender_chunk_size')})"
                )
            print(f"Python    : {st['python']} ({', '.join(k for k, ok in st['python_modules'].items() if ok)})")
            print(f"Tools Dir : {st['tools_dir']}")
            missing_py = [k for k, ok in st["python_modules"].items() if not ok]
            if missing_py:
                print(f"Missing Py: {', '.join(missing_py)}")
            print("External Tools:")
            for row in st["tools"]:
                loc = row["path"] or row["hint"]
                print(f"  {row['name']:26s}: {row['status']:14s} | {loc}")
            return 0
        specific = any((args.adb, args.vgmstream, args.wine, args.dotnet, args.blender))
        if specific and not args.all:
            if args.adb:
                ensure_adb(log_cb=print)
            if args.vgmstream:
                ensure_vgmstream(log_cb=print)
            if args.wine:
                ensure_wine(log_cb=print)
            if args.dotnet:
                ensure_dotnet(log_cb=print)
            if args.blender:
                ensure_blender(log_cb=print)
            return 0
        res = ensure_extractor_tools(
            log_cb=print,
            install_adb=args.all,
            install_blender=args.all,
            install_wine=True,
            install_vgmstream=True,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("cli_exists") else 1

    if cmd == "index":
        if getattr(args, "validate", False):
            report = validate_and_repair_indexes(game_root=args.root, fix=True, log_cb=print)
            print(json.dumps(report, indent=2))
            return 0
        manifest = build_asset_map(
            args.root,
            log_cb=print,
            force_full=args.force,
            max_workers=args.workers,
        )
        if args.supplementary and (cfg.CACHE_DIR / "asset_map" / "zzz_assets_map.json").is_file():
            build_supplementary_indexes_from_asset_map(log_cb=print)
        print(json.dumps(manifest, indent=2))
        return 0

    if cmd == "build-audio-map":
        if args.stats:
            target_p = args.out or cfg.AUDIO_MAP_FILE
            m = audio_map.load_audio_map(args.out) if args.out else audio_map.load_audio_map()
            if m is None:
                print(f"No Audio Map found at {target_p}", file=sys.stderr)
                return 1
            print(json.dumps(m.stats(), indent=2))
            return 0
        out_p = args.out or cfg.AUDIO_MAP_FILE
        m = audio_map.build_audio_map(
            game_root=args.root,
            out_path=out_p,
            include_hirc=not args.no_hirc,
            log_cb=print,
        )
        invalidate_index_cache()
        print(json.dumps(m.stats(), indent=2))
        return 0

    if cmd == "diff":
        if not args.old.is_file():
            print(f"Old Res.dat not found: {args.old}", file=sys.stderr)
            return 1
        if not args.new.is_file():
            print(f"New Res.dat not found: {args.new}", file=sys.stderr)
            return 1
        report = diff.diff_res_dat_files(args.old, args.new)
        mapped = diff.map_blocks_to_catalog_assets(
            report["added_blocks"],
            added_asset_hashes=report.get("added_asset_hashes"),
            added_bundle_hashes=report.get("added_bundle_hashes"),
            shared_blocks_count=report.get("shared_blocks_count"),
        )
        if args.json:
            json_diff = {k: v for k, v in report.items() if k not in ("added_asset_hashes", "added_bundle_hashes")}
            print(json.dumps({"diff": json_diff, "added_assets": mapped}, indent=2))
            return 0
        os_st, ns_st = report["old_stats"], report["new_stats"]
        print(f"Old Res.dat : {args.old} (stride={os_st['bundle_stride']}, assets={os_st['n_assets']:,}, blocks={os_st['n_blocks']:,})")
        print(f"New Res.dat : {args.new} (stride={ns_st['bundle_stride']}, assets={ns_st['n_assets']:,}, blocks={ns_st['n_blocks']:,})")
        print(
            f"Delta       : +{len(report['added_blocks']):,} / -{len(report['removed_blocks']):,} .blk | "
            f"+{report['added_asset_hashes_count']:,} / -{report['removed_asset_hashes_count']:,} asset hashes | "
            f"+{report['added_bundle_hashes_count']:,} / -{report['removed_bundle_hashes_count']:,} bundles"
        )
        lim = int(args.limit or 0)
        for label, key in (
            ("Characters", "characters"),
            ("Maps", "maps"),
            ("Monsters", "monsters"),
            ("NPCs", "npcs"),
            ("Weapons", "weapons"),
            ("Props", "props"),
            ("Spine Rigs", "spine"),
            ("UI Sprites", "ui_sprites"),
        ):
            rows = mapped.get(key) or []
            if rows:
                shown = rows if lim <= 0 else rows[:lim]
                names = ", ".join(r.get("label") or r["id"] for r in shown)
                extra = f" ... (+{len(rows) - len(shown)} more)" if len(rows) > len(shown) else ""
                print(f"  {label:14s} ({len(rows):3d}): {names}{extra}")
        unm = mapped.get("unmapped_blocks") or []
        print(f"  Unmapped .blk ({len(unm):4d})")
        return 0

    if cmd == "check-update":
        res = updater.check_for_updates(
            current_version=__version__,
            force=True,
            include_prereleases=bool(args.prerelease),
        )
        if args.json:
            print(json.dumps(res, indent=2))
            return 0 if res.get("status") != "error" else 1
        st = res.get("status")
        if st == "update_available":
            print(f"Update available: OpenZenless v{res['latest_version']} (installed: v{res['current_version']})")
            print(f"Release : {res.get('release_url')}")
            asset = res.get("asset")
            if isinstance(asset, dict):
                print(f"Download: {asset.get('name')} -> {asset.get('download_url')}")
            return 0
        if st == "error":
            print(f"Update check failed: {res.get('error')}", file=sys.stderr)
            return 1
        print(f"OpenZenless v{res['current_version']} is up to date (latest: v{res['latest_version']}).")
        return 0

    if cmd == "telemetry":
        if args.enable and args.disable:
            print("Specify only one of --enable or --disable", file=sys.stderr)
            return 2
        if args.enable:
            cfg.set_telemetry_consent(True)
        elif args.disable:
            cfg.set_telemetry_consent(False)
        ping_res = None
        if args.ping:
            ping_res = telemetry.send_daily_active_ping(app_version=__version__, force=True)
        info = {
            "enabled": cfg.is_telemetry_enabled(),
            "consent": cfg.get_telemetry_consent(),
            "endpoint": cfg.get_dau_endpoint(),
            "last_ping_day": cfg.get_last_dau_ping_day(),
            "ping_result": ping_res,
        }
        if args.json:
            print(json.dumps(info, indent=2))
        else:
            state_txt = "enabled (opted in)" if info["enabled"] else "disabled (opted out)"
            print(f"Opt-in Telemetry          : {state_txt}")
            print(f"Endpoint                  : {info['endpoint'] or '(unconfigured)'}")
            print(f"Last UTC ping day         : {info['last_ping_day'] or 'never'}")
            if ping_res is not None:
                print(f"Ping result               : {ping_res}")
        if ping_res is not None and ping_res.get("status") == "error":
            return 1
        return 0

    if cmd == "storage":
        if args.clear_cache:
            ok, msg = storage.clear_cache_bucket(args.clear_cache, game_root=args.root)
            print(msg)
            return 0 if ok else 1
        snap = storage.scan_storage_components(game_root=args.root)
        if args.json:
            print(json.dumps(snap, indent=2))
            return 0
        print(f"Total tracked OpenZenless storage: {human_size(snap['total_bytes'])}")
        for row in snap["components"]:
            st_lbl = human_size(row["size_bytes"]) if row["installed"] else "not installed"
            print(f"  [Tool]  {row['name']:36s} {st_lbl}")
        for row in snap["caches"]:
            prot = " (protected)" if row.get("protected") else ""
            print(f"  [Cache] {row['name']:36s} {human_size(row['size_bytes'])}{prot}")
        return 0

    if cmd == "textmap-search":
        kv = load_cached_textmap_entries(game_root=args.root)
        rows = search_textmap(kv, args.query, mode=args.mode, limit=args.limit)
        if args.export is not None:
            fmt = args.export.suffix.lstrip(".") or "json"
            out_p = export_textmap_subset(rows, args.export, fmt=fmt)
            print(f"Exported {len(rows)} entries -> {out_p}")
            return 0
        if args.json:
            print(json.dumps([{"id": k, "text": v} for k, v in rows], indent=2, ensure_ascii=False))
            return 0
        print(f"Matches: {len(rows)} (cached strings: {len(kv):,})")
        for k, v in rows:
            print(f"  {k}: {v}")
        return 0

    if cmd == "export":
        if getattr(args, "no_cdn_pull", False):
            os.environ["OPENZENLESS_AUTO_CDN_PULL"] = "0"
        if getattr(args, "cdn_region", None):
            os.environ["OPENZENLESS_CDN_REGION"] = args.cdn_region
        files_root = cfg.resolve_files_root(args.root)
        scope = args.scope
        if scope == "character":
            if not args.name:
                print("--name is required for 'character' export", file=sys.stderr)
                return 2
            return export_character_full(args.name, out_dir=args.out_dir, convert_glb=args.glb, game_root=args.root)
        if scope == "animations":
            if not args.name:
                print("--name is required for 'animations' export", file=sys.stderr)
                return 2
            return export_character_animations_only(args.name, args.root, args.out_dir)
        if scope in ("monster", "npc", "weapon", "prop"):
            if not args.name:
                print(f"--name is required for '{scope}' export", file=sys.stderr)
                return 2
            cat_map = {"monster": "monsters", "npc": "npcs", "weapon": "weapons", "prop": "props"}
            return export_entity_full(args.name, category=cat_map[scope], out_dir=args.out_dir, convert_glb=args.glb, game_root=args.root)
        if scope in ("spine", "sprites", "data"):
            if not args.name:
                print(f"--name is required for '{scope}' export", file=sys.stderr)
                return 2
            if scope == "spine":
                return export_spine_rig(args.name, args.root, args.out_dir)
            if scope == "sprites":
                return export_ui_sprite_group(args.name, args.root, args.out_dir)
            return export_data_pack(args.name, args.root, args.out_dir)
        if scope in ("map", "stage", "scene"):
            return export_scene_map(
                args.name or "all",
                resume=not args.no_resume,
                workers=args.workers,
                out_dir=args.out_dir,
                game_root=args.root,
            )
        if scope == "fonts":
            return export_fonts(args.root, args.out_dir / "Fonts", source_path=args.source)
        if scope == "assets":
            src = args.source or (files_root / "Blocks")
            return export_blk_asset_types(src, args.out_dir / "Assets", args.types, args.mode, args.filter)
        if scope == "audio":
            src = args.source or (files_root / "Audio")
            return export_audio_pck(
                src, args.out_dir / "Audio",
                limit=args.limit,
                use_wwise_map=not args.no_wwise_map,
                decode_wav=args.wav,
                extract_bnk=not args.no_bnk,
                game_root=args.root,
            )
        if scope == "full":
            return export_full_game(
                args.root,
                args.out_dir,
                include_chars=not args.skip_chars,
                include_scenes=not args.skip_scenes,
                include_fonts=not args.skip_fonts,
                include_audio=not args.skip_audio,
                convert_glb=args.glb,
                use_wwise_map=not args.no_wwise_map,
                decode_wav=args.wav,
                dry_run=args.dry_run,
            )

    return 0
