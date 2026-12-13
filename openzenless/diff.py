"""Patch diff helper: compare ZZZ `Res.dat` manifests and map changed `.blk`s / hashes to catalog entries."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from . import config as cfg
from . import indexer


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
