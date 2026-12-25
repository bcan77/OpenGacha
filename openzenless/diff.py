"""Patch diff helper: compare ZZZ `Res.dat` manifests and map changed `.blk`s / hashes to catalog entries."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Iterable

from . import config as cfg
from . import indexer, rust_bridge


def _norm_blk_name(ref: object) -> str:
    s = str(ref or "").replace("\\", "/").strip()
    return Path(s).name if s else ""


def _int_hashes(vals: Iterable[object] | None) -> set[int]:
    out: set[int] = set()
    for v in vals or ():
        if v is None or v == "":
            continue
        try:
            out.add(int(v) & ((1 << 64) - 1))
        except (TypeError, ValueError):
            pass
    return out


def _entry_primary_blocks(entry: dict) -> set[str]:
    blks: set[str] = set()
    if not isinstance(entry, dict):
        return blks
    for field in ("prefab_blk", "blk"):
        bn = _norm_blk_name(entry.get(field))
        if bn:
            blks.add(bn)
    for field in ("mesh_blks", "anim_blks", "blocks", "blks"):
        for item in entry.get(field) or ():
            bn = _norm_blk_name(item)
            if bn:
                blks.add(bn)
    return blks


def _entry_hashes(entry: dict) -> tuple[set[int], set[int]]:
    if not isinstance(entry, dict):
        return set(), set()
    ph = _int_hashes([entry.get("prefab_key"), *((entry.get("streaming") or {}).get("hashes") or () if isinstance(entry.get("streaming"), dict) else ())])
    bh = _int_hashes(entry.get("bundle_hashes"))
    return ph, bh


def _map_primary_blocks(entry: dict) -> set[str]:
    blks: set[str] = set()
    if not isinstance(entry, dict):
        return blks
    st = entry.get("streaming") or {}
    if isinstance(st, dict):
        bn = _norm_blk_name(st.get("manifest_blk"))
        if bn:
            blks.add(bn)
        for item in st.get("blks") or ():
            bn = _norm_blk_name(item)
            if bn:
                blks.add(bn)
    bs = entry.get("base_scene") or {}
    if isinstance(bs, dict):
        bn = _norm_blk_name(bs.get("blk"))
        if bn:
            blks.add(bn)
    for es in entry.get("extra_scenes") or ():
        if isinstance(es, dict):
            bn = _norm_blk_name(es.get("blk"))
            if bn:
                blks.add(bn)
    return blks


def diff_res_dat_bytes(old_raw: bytes, new_raw: bytes) -> dict:
    """Compare two raw `NapAssetBundleIndexAsset` (`Res.dat`) payloads."""
    old_res = indexer.parse_nap_res_dat(old_raw)
    new_res = indexer.parse_nap_res_dat(new_raw)

    old_blocks = set(old_res.get("blocks") or ())
    new_blocks = set(new_res.get("blocks") or ())
    old_ph = set((old_res.get("ph_to_bundle") or {}).keys())
    new_ph = set((new_res.get("ph_to_bundle") or {}).keys())
    old_bh = set((old_res.get("bhname_to_bundle") or {}).keys())
    new_bh = set((new_res.get("bhname_to_bundle") or {}).keys())

    stat_keys = ("bundle_stride", "n_assets", "n_bundles", "n_blocks", "n_children")
    return {
        "old_stats": {k: int(old_res.get(k, 0)) for k in stat_keys},
        "new_stats": {k: int(new_res.get(k, 0)) for k in stat_keys},
        "shared_blocks_count": len(old_blocks & new_blocks),
        "added_blocks": sorted(new_blocks - old_blocks),
        "removed_blocks": sorted(old_blocks - new_blocks),
        "added_asset_hashes": new_ph - old_ph,
        "added_bundle_hashes": new_bh - old_bh,
        "added_asset_hashes_count": len(new_ph - old_ph),
        "removed_asset_hashes_count": len(old_ph - new_ph),
        "added_bundle_hashes_count": len(new_bh - old_bh),
        "removed_bundle_hashes_count": len(old_bh - new_bh),
    }


def diff_res_dat_files(old_path: Path, new_path: Path) -> dict:
    """Load two `.dat` files from disk and return their structural diff."""
    fast = rust_bridge.diff_res_dat_files_fast(Path(old_path), Path(new_path))
    if fast is not None:
        return fast
    return diff_res_dat_bytes(Path(old_path).read_bytes(), Path(new_path).read_bytes())


def map_blocks_to_catalog_assets(
    block_names: Iterable[str],
    *,
    added_asset_hashes: set[int] | None = None,
    added_bundle_hashes: set[int] | None = None,
    shared_blocks_count: int | None = None,
    char_index: dict | None = None,
    entities_index: dict | None = None,
    map_index: dict | None = None,
    media_index: dict | None = None,
) -> dict:
    """Map changed hashes (platform-independent) or `.blk` filenames to catalog entries."""
    if char_index is None and entities_index is None and map_index is None and media_index is None:
        am_dir = cfg.CACHE_DIR / "asset_map"
        c_p = am_dir / "oz_characters_index.json"
        e_p = am_dir / "oz_entities_index.json"
        m_p = am_dir / "oz_maps_index.json"
        md_p = am_dir / "oz_media_index.json"
        if c_p.is_file() and e_p.is_file() and m_p.is_file() and md_p.is_file():
            fast_res = rust_bridge.diff_catalog_fast(
                block_names=block_names,
                added_asset_hashes=added_asset_hashes,
                added_bundle_hashes=added_bundle_hashes,
                shared_blocks_count=shared_blocks_count,
                char_index_path=c_p,
                entities_index_path=e_p,
                map_index_path=m_p,
                media_index_path=md_p,
            )
            if isinstance(fast_res, dict) and "characters" in fast_res:
                return fast_res
    target_blks = {_norm_blk_name(b) for b in block_names if _norm_blk_name(b)}
    # Cross-platform Res.dat pairs share ~0 .blk names; rely on asset/bundle hashes instead when available.
    hashes_mode = added_asset_hashes is not None or added_bundle_hashes is not None
    allow_blk_match = (not hashes_mode) or (shared_blocks_count is None) or (shared_blocks_count > 0)
    ph_set = added_asset_hashes or set()
    bh_set = added_bundle_hashes or set()
    matched_blks: set[str] = set()

    chars_src = indexer.load_oz_character_index() if char_index is None else char_index
    ents_src = indexer.load_oz_entities_index() if entities_index is None else entities_index
    maps_src = indexer.load_oz_map_index() if map_index is None else map_index
    media_src = indexer.load_oz_media_index() if media_index is None else media_index

    def _matches(rec: dict, primary_blks: set[str]) -> list[str] | None:
        if hashes_mode:
            eph, ebh = _entry_hashes(rec)
            if (eph & ph_set) or (ebh & bh_set):
                return sorted(primary_blks & target_blks) or sorted(primary_blks)
            if eph or ebh:
                # Record has hashes, and none are new -> not newly added in this diff.
                return None
        if allow_blk_match:
            hits = sorted(primary_blks & target_blks)
            if hits:
                return hits
        return None

    characters: list[dict] = []
    for cid, rec in sorted((chars_src or {}).items()):
        pblks = _entry_primary_blocks(rec)
        hits = _matches(rec, pblks)
        if hits is not None:
            matched_blks.update(hits)
            characters.append({"id": cid, "matched_blocks": hits})

    ent_buckets: dict[str, list[dict]] = {}
    for bucket_key in ("monsters", "npcs", "weapons", "props"):
        rows: list[dict] = []
        bucket = (ents_src or {}).get(bucket_key) or {}
        if isinstance(bucket, dict):
            for eid, rec in sorted(bucket.items()):
                pblks = _entry_primary_blocks(rec)
                hits = _matches(rec, pblks)
                if hits is not None:
                    matched_blks.update(hits)
                    rows.append({"id": eid, "category_src": bucket_key, "matched_blocks": hits})
        ent_buckets[bucket_key] = rows

    maps: list[dict] = []
    for mid, rec in sorted((maps_src or {}).items()):
        pblks = _map_primary_blocks(rec)
        hits = _matches(rec, pblks)
        if hits is not None:
            matched_blks.update(hits)
            maps.append({"id": mid, "matched_blocks": hits})

    spine: list[dict] = []
    for sid, rec in sorted(((media_src or {}).get("spine") or {}).items()):
        pblks = _entry_primary_blocks(rec)
        hits = sorted(pblks & target_blks) if allow_blk_match else []
        if hits:
            matched_blks.update(hits)
            spine.append({"id": sid, "label": (rec or {}).get("name", sid), "matched_blocks": hits})

    ui_sprites: list[dict] = []
    for skey, rec in sorted(((media_src or {}).get("ui_sprites") or {}).items()):
        pblks = _entry_primary_blocks(rec)
        hits = sorted(pblks & target_blks) if allow_blk_match else []
        if hits:
            matched_blks.update(hits)
            ui_sprites.append({"id": skey, "label": (rec or {}).get("label", skey), "matched_blocks": hits})

    return {
        "characters": characters,
        "monsters": ent_buckets["monsters"],
        "npcs": ent_buckets["npcs"],
        "weapons": ent_buckets["weapons"],
        "props": ent_buckets["props"],
        "maps": maps,
        "spine": spine,
        "ui_sprites": ui_sprites,
        "unmapped_blocks": sorted(target_blks - matched_blks),
    }


def discover_cached_res_dats() -> list[Path]:
    """Return cached `*.dat` `Res.dat` manifests sorted newest-first."""
    man_dir = cfg.CACHE_DIR / "cdn_manifests"
    if not man_dir.is_dir():
        return []
    files = [p for p in man_dir.glob("*.dat") if p.is_file() and p.stat().st_size > 1_000_000]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def patch_diff_dir(state_dir: str | Path | None = None) -> Path:
    return Path(state_dir) if state_dir else (cfg.CACHE_DIR / "patch_diff")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_current_res_dat(
    game_root: Path | None = None,
    *,
    refresh: bool = False,
    log_cb: Callable[[str], None] | None = None,
) -> Path | None:
    """Locate the active build's `Res.dat`, optionally refreshing the local cached copy."""
    root = Path(game_root or cfg.GAME_ROOT)
    man_dir = cfg.CACHE_DIR / "cdn_manifests"
    region = (cfg.get_cdn_region() or "global").strip().lower()
    is_cdn = cfg.is_cdn_workspace_root(root)
    candidates: list[Path] = []
    if is_cdn:
        candidates = sorted(
            man_dir.glob(f"nap_res_{region}_*.dat"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            candidates = discover_cached_res_dats()
    else:
        local = man_dir / "local_res.dat"
        if local.is_file() and local.stat().st_size > 1_000_000:
            candidates = [local]
        else:
            candidates = discover_cached_res_dats()[:1]

    idx_blk = cfg.resolve_blk_path(root, indexer.NAP_INDEX_BLK_NAME)
    need_refresh = False
    if refresh and idx_blk is not None and idx_blk.is_file():
        if not candidates:
            need_refresh = True
        else:
            try:
                need_refresh = candidates[0].stat().st_mtime < idx_blk.stat().st_mtime
            except OSError:
                need_refresh = True
    if need_refresh and cfg.can_run_cli():
        if callable(log_cb):
            log_cb("[What's New] Refreshing local Res.dat from the current game build...")
        cache_file = man_dir / "local_res.dat"
        try:
            raw = indexer.extract_nap_res_dat(idx_blk, cache_file=cache_file)
        except Exception:
            raw = None
        if raw and cache_file.is_file():
            candidates = [cache_file]
    return candidates[0] if candidates else None


def _read_baseline_meta(state_dir: Path) -> dict:
    try:
        data = json.loads((state_dir / "baseline.json").read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_baseline_meta(state_dir: Path, meta: dict) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / "baseline.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, state_dir / "baseline.json")


def _copy_baseline(src: Path, state_dir: Path) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    dest = state_dir / "baseline.dat"
    tmp = state_dir / "baseline.dat.tmp"
    shutil.copy2(src, tmp)
    os.replace(tmp, dest)
    return dest


def _current_meta(game_root: Path, current_path: Path, digest: str, revision: str, platform: str) -> dict:
    return {
        "game_root": str(Path(game_root).expanduser().resolve()),
        "platform": platform,
        "revision": revision,
        "source_file": str(current_path),
        "sha256": digest,
        "size": current_path.stat().st_size,
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def _is_valid_res_dat_file(path: Path) -> bool:
    try:
        parsed = indexer.parse_nap_res_dat(path.read_bytes())
    except Exception:
        return False
    return bool(parsed.get("n_blocks") or parsed.get("n_assets") or parsed.get("n_bundles"))


def reset_patch_diff_baseline(state_dir: str | Path | None = None) -> None:
    base = patch_diff_dir(state_dir)
    for name in ("baseline.dat", "baseline.dat.tmp", "baseline.json", "baseline.json.tmp"):
        try:
            (base / name).unlink(missing_ok=True)
        except OSError:
            pass


def check_for_patch_diff(
    game_root: Path | None = None,
    *,
    state_dir: str | Path | None = None,
    current_path: str | Path | None = None,
    refresh: bool = True,
    include_mapped: bool = True,
    log_cb: Callable[[str], None] | None = None,
) -> dict:
    """Compare the active `Res.dat` against the previous baseline and persist the new baseline."""
    root = Path(game_root or cfg.GAME_ROOT).expanduser()
    try:
        root_key = str(root.resolve())
    except OSError:
        root_key = str(root)
    base = patch_diff_dir(state_dir)
    result = {
        "status": "unavailable",
        "message": "",
        "game_root": root_key,
        "current_path": "",
        "baseline_path": str(base / "baseline.dat"),
        "revision": "",
        "platform": "",
        "report": {},
        "mapped": {},
        "mapped_total": 0,
        "has_new_assets": False,
        "added_count": 0,
    }
    try:
        gv = cfg.collect_game_version(root)
        revision = str(gv.get("res_revision") or "")
        platform = str(gv.get("platform") or "")
    except Exception:
        revision = ""
        platform = ""
    result["revision"] = revision
    result["platform"] = platform

    cur = Path(current_path).expanduser() if current_path else find_current_res_dat(root, refresh=False, log_cb=log_cb)
    meta = _read_baseline_meta(base)
    if meta and meta.get("game_root") and meta.get("game_root") != result["game_root"]:
        reset_patch_diff_baseline(base)
        meta = {}
    if cur is None:
        result["message"] = "No cached Res.dat manifest is available yet. Rebuild the asset index once, then this panel can compare future game updates automatically."
        return result
    try:
        if cur.stat().st_size <= 1_000_000:
            result["message"] = "The active Res.dat manifest is too small to compare."
            return result
    except OSError as exc:
        result["status"] = "error"
        result["message"] = f"Could not read Res.dat: {exc}"
        return result

    if refresh and meta and revision and meta.get("revision") and revision != meta.get("revision"):
        refreshed = find_current_res_dat(root, refresh=True, log_cb=log_cb)
        if refreshed is not None:
            cur = refreshed
    result["current_path"] = str(cur)
    try:
        digest = _sha256_file(cur)
    except OSError as exc:
        result["status"] = "error"
        result["message"] = f"Could not hash Res.dat: {exc}"
        return result

    baseline = base / "baseline.dat"
    if not baseline.is_file() or not meta:
        if not _is_valid_res_dat_file(cur):
            result["status"] = "error"
            result["message"] = "The active Res.dat manifest is corrupt or empty; the baseline was not saved."
            return result
        try:
            _copy_baseline(cur, base)
            _write_baseline_meta(base, _current_meta(root, cur, digest, revision, platform))
        except OSError as exc:
            result["status"] = "error"
            result["message"] = f"Could not save the first patch-diff baseline: {exc}"
            return result
        result["status"] = "first_run"
        result["message"] = "Baseline saved. Future game updates will appear here automatically."
        return result

    if digest == str(meta.get("sha256") or ""):
        try:
            _write_baseline_meta(base, _current_meta(root, cur, digest, revision, platform))
        except OSError:
            pass
        result["status"] = "no_change"
        result["message"] = "No game asset changes detected since the last check."
        return result

    try:
        report = diff_res_dat_files(baseline, cur)
        mapped = (
            map_blocks_to_catalog_assets(
                report.get("added_blocks") or [],
                added_asset_hashes=report.get("added_asset_hashes"),
                added_bundle_hashes=report.get("added_bundle_hashes"),
                shared_blocks_count=report.get("shared_blocks_count"),
            )
            if include_mapped
            else {}
        )
    except Exception as exc:
        result["status"] = "error"
        result["message"] = f"Could not compare game manifests: {exc}"
        return result

    try:
        prev_baseline = base / "previous_baseline.dat"
        if baseline.is_file():
            shutil.copy2(baseline, prev_baseline)
            result["previous_baseline_path"] = str(prev_baseline)
        _copy_baseline(cur, base)
        _write_baseline_meta(base, _current_meta(root, cur, digest, revision, platform))
    except OSError as exc:
        result["status"] = "error"
        result["message"] = f"Patch diff found changes but the new baseline could not be saved: {exc}"
        return result

    mapped_total = sum(
        len(mapped.get(k) or ())
        for k in ("characters", "monsters", "npcs", "weapons", "props", "maps", "spine", "ui_sprites")
    ) if mapped else 0
    added_count = (
        len(report.get("added_blocks") or ())
        + int(report.get("added_asset_hashes_count") or 0)
        + int(report.get("added_bundle_hashes_count") or 0)
    )
    result.update({
        "status": "update",
        "message": (
            f"Game update detected: {mapped_total} new catalog asset(s), "
            f"+{len(report.get('added_blocks') or ()):,} .blk"
        ),
        "report": report,
        "mapped": mapped,
        "mapped_total": mapped_total,
        "added_count": added_count,
        "has_new_assets": bool(added_count or mapped_total),
    })
    return result


def check_for_patch_diff_async(
    on_result: Callable[[dict], None],
    *,
    game_root: Path | None = None,
    state_dir: str | Path | None = None,
    current_path: str | Path | None = None,
    refresh: bool = True,
    include_mapped: bool = True,
) -> threading.Thread:
    def _worker():
        res = check_for_patch_diff(
            game_root,
            state_dir=state_dir,
            current_path=current_path,
            refresh=refresh,
            include_mapped=include_mapped,
        )
        if callable(on_result):
            on_result(res)

    th = threading.Thread(target=_worker, name="oz-patch-diff", daemon=True)
    th.start()
    return th
