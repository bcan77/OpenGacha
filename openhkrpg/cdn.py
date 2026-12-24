"""Honkai: Star Rail official HoYoverse PC CDN (HoYoPlay + Sophon) downloader.

Reuses `openzenless.cdn_downloader`'s verified chunk decompressor & MD5 verifier while
targeting HSR (`hkrpg_global` / `hkrpg_cn`) and writing exclusively to HSR's isolated
`cdn_workspace` (`~/OpenGacha_HSR_CDN`).
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import shutil
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable, Sequence

from openzenless import cdn_downloader, rust_bridge

HSR_REGIONS: dict[str, dict[str, str]] = {
    "global": {
        "label": "Global (HoYoverse)",
        "biz": "hkrpg_global",
        "game_id": "4ziysqXOQ8",
        "launcher_id": "VYTpXlbWo8",
        "hyp_api": "https://sg-hyp-api.hoyoverse.com/hyp/hyp-connect/api",
        "sophon_api": "https://sg-downloader-api.hoyoverse.com/downloader/sophon_chunk/api",
    },
    "cn": {
        "label": "China Mainland (miHoYo)",
        "biz": "hkrpg_cn",
        "game_id": "64kMb5iAWu",
        "launcher_id": "jGHBHlcOq1",
        "hyp_api": "https://hyp-api.mihoyo.com/hyp/hyp-connect/api",
        "sophon_api": "https://api-takumi.mihoyo.com/downloader/sophon_chunk/api",
    },
}

HSR_PROFILES: dict[str, str] = {
    "assets": "Assets + Audio + Metadata (Asb, AudioPackage, RawRes, Lua — Recommended)",
    "asb": "Asb Blocks Only (Smallest — Models, Textures, UI, Stages)",
    "full": "Full PC Build (Includes 30+ GB Videos & Binaries)",
}

_STATE_NAME = ".hsr_cdn_state.json"

_ASSETS_PREFIXES = (
    "StarRail_Data/StreamingAssets/Asb/Windows/",
    "StarRail_Data/StreamingAssets/Audio/AudioPackage/",
    "StarRail_Data/StreamingAssets/RawRes/Windows/",
    "StarRail_Data/StreamingAssets/Lua/Windows/",
    "StarRail_Data/il2cpp_data/Metadata/",
)
_ASSETS_EXACT = {"StarRail_Data/data.unity3d"}


def _matches_hsr_profile(name: str, profile: str) -> bool:
    rel = name.replace("\\", "/").lstrip("/")
    if profile == "full":
        return True
    if profile == "asb":
        return rel.startswith("StarRail_Data/StreamingAssets/Asb/Windows/")
    if rel in _ASSETS_EXACT:
        return True
    return any(rel.startswith(p) for p in _ASSETS_PREFIXES)


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def fetch_hsr_cdn_info(region: str = "global") -> dict:
    """Query live HoYoPlay `getGameBranches` + Sophon `getBuild` for Honkai: Star Rail PC."""
    reg = HSR_REGIONS.get(region)
    if not reg:
        raise ValueError(f"Unknown HSR region {region!r}; expected {tuple(HSR_REGIONS)}")
    br_url = f"{reg['hyp_api']}/getGameBranches?launcher_id={reg['launcher_id']}&game_ids[]={reg['game_id']}"
    br_res = _get_json(br_url)
    if br_res.get("retcode") != 0:
        raise RuntimeError(f"HoYoPlay getGameBranches failed: {br_res.get('message', br_res)}")
    branches = (br_res.get("data") or {}).get("game_branches") or []
    if not branches or not branches[0].get("main"):
        raise RuntimeError(f"No main HSR branch found for region {region!r}.")
    main_br = branches[0]["main"]

    gb_url = (
        f"{reg['sophon_api']}/getBuild"
        f"?branch={main_br['branch']}&package_id={main_br['package_id']}&password={main_br['password']}"
    )
    gb_res = _get_json(gb_url)
    if gb_res.get("retcode") != 0:
        raise RuntimeError(f"Sophon getBuild failed: {gb_res.get('message', gb_res)}")
    d = gb_res.get("data") or {}
    by_field = {str(m.get("matching_field") or ""): m for m in (d.get("manifests") or [])}
    if "game" not in by_field:
        raise RuntimeError("Sophon getBuild did not include the base `game` manifest.")
    return {
        "region": region,
        "region_label": reg["label"],
        "version": str(d.get("tag") or main_br.get("tag") or ""),
        "build_id": str(d.get("build_id") or ""),
        "manifests_by_field": by_field,
    }


def download_hsr_pc_build(
    dest_root: Path,
    region: str = "global",
    profile: str = "assets",
    voice_langs: Sequence[str] = (),
    workers: int = 6,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download official Honkai: Star Rail PC files via HoYoverse Sophon CDN into `dest_root`."""
    if profile not in HSR_PROFILES:
        raise ValueError(f"Unknown profile {profile!r}; expected {tuple(HSR_PROFILES)}")

    dest_root = Path(dest_root).expanduser()
    if log_cb:
        log_cb(f"[HSR-CDN] Querying HoYoverse CDN ({region}) for HSR PC build metadata...")
    info = fetch_hsr_cdn_info(region=region)
    version = info["version"]
    by_field = info["manifests_by_field"]
    if log_cb:
        log_cb(f"[HSR-CDN] Official HSR PC build: v{version} (build_id={info['build_id']}, profile={profile})")

    selected: list[tuple[dict, cdn_downloader.SophonAsset]] = []
    game_man = by_field["game"]
    for asset in cdn_downloader._load_manifest_assets(game_man):
        if _matches_hsr_profile(asset.name, profile):
            selected.append((game_man, asset))
    for lang in voice_langs:
        v_man = by_field.get(lang)
        if v_man:
            for asset in cdn_downloader._load_manifest_assets(v_man):
                selected.append((v_man, asset))
    if not selected:
        raise RuntimeError("No HSR CDN assets matched the selected profile.")

    dest_root.mkdir(parents=True, exist_ok=True)
    state_path = dest_root / _STATE_NAME
    state_files: dict[str, dict] = {}
    if state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("files"), dict):
                state_files = loaded["files"]
        except Exception:
            state_files = {}

    pending = []
    need_md5 = []
    total_files = len(selected)
    total_bytes = sum(a.size for _, a in selected)
    done_files = 0
    done_bytes = 0
    for man_meta, asset in selected:
        dst = cdn_downloader._sanitize_rel_path(dest_root, asset.name)
        if dst is None:
            continue
        rel = asset.name.replace("\\", "/").lstrip("/")
        rec = state_files.get(rel)
        if dst.is_file() and dst.stat().st_size == asset.size:
            if rec and rec.get("size") == asset.size and (not asset.md5 or rec.get("md5", "").lower() == asset.md5.lower()):
                done_files += 1
                done_bytes += asset.size
                continue
            if not asset.md5:
                state_files[rel] = {"size": asset.size, "md5": asset.md5}
                done_files += 1
                done_bytes += asset.size
                continue
            need_md5.append((man_meta, asset, dst, rel))
            continue
        pending.append((man_meta, asset, dst, rel))

    if need_md5:
        verified_rels = None
        if len(need_md5) >= 8:
            verified_rels = rust_bridge.verify_files_md5_fast(
                dest_root,
                [(rel, asset.size, asset.md5) for _, asset, _, rel in need_md5],
            )
        for man_meta, asset, dst, rel in need_md5:
            ok = (rel in verified_rels) if verified_rels is not None else (cdn_downloader._file_md5(dst).lower() == asset.md5.lower())
            if ok:
                state_files[rel] = {"size": asset.size, "md5": asset.md5}
                done_files += 1
                done_bytes += asset.size
            else:
                pending.append((man_meta, asset, dst, rel))

    rem_bytes = max(0, total_bytes - done_bytes)
    free_bytes = shutil.disk_usage(dest_root).free
    if free_bytes < int(rem_bytes * 1.03):
        raise OSError(
            f"Insufficient disk space at {dest_root}: need {cdn_downloader._fmt_bytes(int(rem_bytes * 1.03))}, "
            f"free {cdn_downloader._fmt_bytes(free_bytes)}"
        )
    if log_cb:
        log_cb(
            f"[HSR-CDN] Plan: {total_files} files ({cdn_downloader._fmt_bytes(total_bytes)}) — "
            f"{done_files} verified, {len(pending)} remaining ({cdn_downloader._fmt_bytes(rem_bytes)})."
        )
    if not pending:
        if progress_cb:
            progress_cb(100, f"v{version} • All {total_files} files verified")
        return dest_root

    lock = threading.Lock()
    start_t = time.monotonic()
    last_emit = 0.0
    last_save = 0
    session_bytes = 0

    def _save():
        tmp = state_path.with_name(state_path.name + ".tmp")
        tmp.write_text(json.dumps({"version": version, "build_id": info["build_id"], "files": state_files}), encoding="utf-8")
        tmp.replace(state_path)

    def _dl(item):
        nonlocal done_bytes, done_files, session_bytes, last_emit, last_save
        man_meta, asset, dst, rel = item
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("HSR CDN download cancelled.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        cd = man_meta.get("chunk_download") or {}
        url_prefix = str(cd.get("url_prefix") or "").rstrip("/")
        url_suffix = str(cd.get("url_suffix") or "")
        compressed = int(cd.get("compression", 1)) == 1
        part = dst.with_name(dst.name + ".part")
        if asset.size == 0 and not asset.chunks:
            dst.write_bytes(b"")
        else:
            mode = "r+b" if part.is_file() else "w+b"
            with part.open(mode) as fh:
                fh.seek(0, os.SEEK_END)
                existing_sz = fh.tell()
                for chunk in asset.chunks:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("HSR CDN download cancelled.")
                    c_end = chunk.offset + chunk.decompressed_size
                    reused = False
                    if chunk.decompressed_size > 0 and existing_sz >= c_end and chunk.decompressed_md5:
                        fh.seek(chunk.offset)
                        prev = fh.read(chunk.decompressed_size)
                        if len(prev) == chunk.decompressed_size and hashlib.md5(prev).hexdigest().lower() == chunk.decompressed_md5.lower():
                            reused = True
                    if not reused:
                        curl = f"{url_prefix}/{chunk.name}{url_suffix}"
                        c_data = cdn_downloader._download_chunk_verified(curl, chunk, compressed=compressed, cancel_event=cancel_event)
                        fh.seek(chunk.offset)
                        fh.write(c_data)
                        inc = len(c_data)
                    else:
                        inc = chunk.decompressed_size
                    with lock:
                        done_bytes += inc
                        if not reused:
                            session_bytes += inc
                fh.flush()
                if os.fstat(fh.fileno()).st_size != asset.size:
                    fh.truncate(asset.size)
            if asset.md5 and cdn_downloader._file_md5(part).lower() != asset.md5.lower():
                part.unlink(missing_ok=True)
                raise ValueError(f"MD5 mismatch for {rel}")
            part.replace(dst)
        with lock:
            state_files[rel] = {"size": asset.size, "md5": asset.md5}
            done_files += 1
            now = time.monotonic()
            if done_files - last_save >= 50 or done_files == total_files:
                last_save = done_files
                _save()
            if progress_cb and (now - last_emit >= 0.4 or done_files == total_files):
                last_emit = now
                elapsed = max(0.2, now - start_t)
                rate = session_bytes / elapsed
                pct = int(done_bytes * 100 / max(1, total_bytes))
                progress_cb(
                    max(0, min(100, pct)),
                    f"v{version} • {pct}% • {cdn_downloader._fmt_bytes(done_bytes)}/{cdn_downloader._fmt_bytes(total_bytes)} "
                    f"({cdn_downloader._fmt_bytes(int(rate))}/s) • {done_files}/{total_files} files",
                )

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
        futs = [ex.submit(_dl, it) for it in pending]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()
    _save()
    if log_cb:
        log_cb(f"[HSR-CDN] Complete: {total_files} files ready at {dest_root}")
    return dest_root
