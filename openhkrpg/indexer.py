"""Honkai: Star Rail (`openhkrpg`) Asset Map builder powered by `opengacha-rs --game hsr dump-index`.

Scans hash-named `.block` containers in `StarRail_Data/StreamingAssets/Asb/Windows`
(and `.pck`/`.bnk` audio under `Audio/AudioPackage`), extracts full `assets/asbres/...`
container paths via native Rust `ENCR` + `mr0k` + Oodle decoding, and emits a compact,
browsable JSON asset map grouped by category.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable

from openzenless import config as _base_cfg, rust_bridge

HSR_CACHE_DIR = _base_cfg.DATA_DIR / "cache" / "hsr"
HSR_ASSET_MAP_PATH = HSR_CACHE_DIR / "hsr_asset_map.json"
HSR_RAW_INDEX_PATH = HSR_CACHE_DIR / "hsr_index.jsonl"

_ASSET_EXTS = {".block", ".asb", ".blk", ".unity3d", ".bundle"}
_AUDIO_EXTS = {".pck", ".bnk"}
_PREFIX_RE = re.compile(r"^(?:art|avatar|char|monster|boss|npc|weapon|lightcone|stage|prop|ui|sprite|eff)[_\-]+", re.I)


def classify_hsr_path(path: str) -> str:
    """Classify an HSR `assets/asbres/...` path (or audio filename) into a Studio category."""
    n = (path or "").strip().lower().replace("\\", "/")
    if not n:
        return "Other"
    base = n.rsplit("/", 1)[-1]
    if base.endswith((".pck", ".bnk")):
        return "Audio"
    # Check top-level directory buckets FIRST so e.g. spriteoutput/monsterfigure -> UI
    # and effects/eff_model/avatar -> Effects.
    if "/spriteoutput/" in n or "/ui/" in n or base.startswith(("ui_", "sprite_")):
        return "UI"
    if "/effects/" in n or base.startswith("eff_"):
        return "Effects"
    if "/story/" in n or base.startswith("story_"):
        return "Story"
    if "/characters/interactiveprop/" in n or "/props/" in n or "/prop/" in n or base.startswith("prop_"):
        return "Props"
    if "/characters/avatar/" in n or "/avatar/" in n or base.startswith(("avatar_", "char_")):
        return "Characters"
    if "/characters/monster/" in n or "/monster/" in n or base.startswith(("monster_", "boss_")):
        return "Monsters"
    if "/characters/npc/" in n or "/npc/" in n or base.startswith("npc_"):
        return "NPCs"
    if "/characters/weapon/" in n or "/weapon/" in n or base.startswith(("weapon_", "lightcone_")):
        return "Weapons"
    if "/stages/" in n or "/scenes/" in n or "/stage/" in n or "/level/" in n or base.startswith(("stage_", "chap")):
        return "Stages"
    return "Other"


def friendly_display_name(key: str, fallback: str = "") -> str:
    """Derive a readable label from an HSR `assets/asbres/...` container path."""
    norm = (key or "").replace("\\", "/").strip()
    if norm.startswith("assets/asbres/characters/avatar/"):
        parts = norm.split("/")
        if len(parts) >= 6:
            char_name = parts[4].replace("_", " ").strip().title()
            variant = parts[5].replace("_", " ").strip()
            return f"{char_name} ({variant})" if variant else char_name
    stem = Path(norm or fallback).stem
    cleaned = _PREFIX_RE.sub("", stem).replace("_", " ").strip()
    return cleaned or stem or fallback


def _discover_asb_dir(game_root: Path) -> Path | None:
    for cand in (
        game_root / "StarRail_Data" / "StreamingAssets" / "Asb" / "Windows",
        game_root / "StarRail_Data" / "StreamingAssets" / "Asb",
        game_root / "com.HoYoverse.hkrpgoversea" / "files" / "Asb",
        game_root / "com.miHoYo.hkrpg" / "files" / "Asb",
        game_root / "Asb" / "Windows",
        game_root / "Asb",
        game_root,
    ):
        if cand.is_dir():
            return cand
    return None


def _discover_audio_dir(game_root: Path) -> Path | None:
    for cand in (
        game_root / "StarRail_Data" / "StreamingAssets" / "Audio" / "AudioPackage",
        game_root / "StarRail_Data" / "StreamingAssets" / "Audio",
        game_root / "Audio" / "AudioPackage",
        game_root / "Audio",
    ):
        if cand.is_dir():
            return cand
    return None


def build_hsr_asset_map(
    game_root: Path,
    *,
    out_path: Path | None = None,
    raw_jsonl_path: Path | None = None,
    chunk_size: int = 128,
    max_blocks: int = 0,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    """Index HSR `.block`/`.asb` containers via `opengacha-rs` and write a structured asset map JSON."""
    t0 = time.monotonic()
    root = Path(game_root)
    asb_dir = _discover_asb_dir(root)
    if asb_dir is None:
        raise FileNotFoundError(f"Could not locate HSR Asb directory under {root}")

    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        raise RuntimeError("opengacha-rs binary not found.")

    blocks = sorted(p for p in asb_dir.rglob("*") if p.is_file() and p.suffix.lower() in _ASSET_EXTS)
    if max_blocks > 0:
        blocks = blocks[:max_blocks]
    if not blocks:
        raise FileNotFoundError(f"No HSR .block/.asb containers found under {asb_dir}")

    dest_map = Path(out_path) if out_path else HSR_ASSET_MAP_PATH
    dest_jsonl = Path(raw_jsonl_path) if raw_jsonl_path else HSR_RAW_INDEX_PATH
    dest_map.parent.mkdir(parents=True, exist_ok=True)
    dest_jsonl.parent.mkdir(parents=True, exist_ok=True)

    # Fast native Rust path: single parallel Rayon pass, zero Python JSONL parsing
    if raw_jsonl_path is None:
        rust_cmd = [
            str(bin_p),
            "--game",
            "hsr",
            "build-asset-map",
            str(root),
            "--out",
            str(dest_map),
            "--chunk-size",
            str(max(1, int(chunk_size))),
        ]
        if max_blocks > 0:
            rust_cmd.extend(["--max-blocks", str(int(max_blocks))])
        if log_cb:
            log_cb(f"[HSR-MAP] Running native Rust indexer: {' '.join(rust_cmd)}")
        if progress_cb:
            progress_cb(-1, "Indexing HSR containers in native Rust...")
        proc = subprocess.run(
            rust_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1800,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        if proc.returncode == 0 and dest_map.is_file():
            for ln in (proc.stdout or "").splitlines():
                if ln.strip() and log_cb:
                    log_cb(f"[rust] {ln.strip()}")
            doc = load_hsr_asset_map(dest_map)
            if doc is not None:
                if progress_cb:
                    progress_cb(100, f"Indexed {doc.get('blocks_indexed', 0)} blocks ({len(doc.get('entries', []))} entries)")
                return doc
        elif log_cb:
            log_cb(f"[HSR-MAP] Native build-asset-map unavailable/failed (rc={proc.returncode}), falling back to chunked dump-index...")

    if log_cb:
        log_cb(f"[HSR-MAP] Indexing {len(blocks)} container(s) from {asb_dir} (chunk_size={chunk_size})...")

    # Aggregate records cleanly while streaming JSONL chunks so RAM stays small.
    cat_counts: Counter[str] = Counter()
    type_counts: Counter[str] = Counter()
    # Group by (category, logical_group_key) for Characters/NPCs/Monsters/Weapons/Props/Stages/UI/Effects/Story
    groups: dict[tuple[str, str], dict] = {}
    total_cabs = 0
    total_ab = 0
    failed_chunks = 0

    with dest_jsonl.open("w", encoding="utf-8") as merged_fh:
        for start in range(0, len(blocks), chunk_size):
            batch = blocks[start : start + chunk_size]
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as lf:
                for p in batch:
                    lf.write(f"{p}\n")
                list_path = Path(lf.name)
            with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as jf:
                chunk_jsonl = Path(jf.name)
            try:
                cmd = [
                    str(bin_p),
                    "--game",
                    "hsr",
                    "dump-index",
                    "--blk-list",
                    str(list_path),
                    "--out",
                    str(chunk_jsonl),
                ]
                proc = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=300,
                    **_base_cfg.subprocess_no_window_kwargs(),
                )
                if proc.returncode != 0:
                    failed_chunks += 1
                    if log_cb:
                        log_cb(f"[HSR-MAP] WARN chunk {start}..{start+len(batch)} exit={proc.returncode}: {proc.stdout.strip()[:200]}")
                    continue
                if chunk_jsonl.is_file():
                    with chunk_jsonl.open("r", encoding="utf-8", errors="replace") as cf:
                        for ln in cf:
                            merged_fh.write(ln)
                            ln = ln.strip()
                            if not ln:
                                continue
                            try:
                                r = json.loads(ln)
                            except json.JSONDecodeError:
                                continue
                            k = r.get("k")
                            if k == "cab":
                                total_cabs += 1
                                continue
                            if k != "ab":
                                continue
                            total_ab += 1
                            key = str(r.get("key") or "")
                            atype = str(r.get("type") or "")
                            blk = str(r.get("blk") or "")
                            cab = str(r.get("cab") or "")
                            cat = classify_hsr_path(key)
                            type_counts[atype] += 1

                            # Derive clean group key per category
                            parts = key.replace("\\", "/").split("/")
                            if cat == "Characters" and len(parts) >= 6 and parts[3] == "avatar":
                                gkey = "/".join(parts[:6])
                            elif len(parts) >= 5:
                                gkey = "/".join(parts[:5])
                            else:
                                gkey = key or blk
                            gk = (cat, gkey)
                            ent = groups.get(gk)
                            if ent is None:
                                ent = {
                                    "category": cat,
                                    "key": gkey,
                                    "display": friendly_display_name(key, fallback=blk),
                                    "sample_path": key,
                                    "blocks": set(),
                                    "cabs": set(),
                                    "types": Counter(),
                                    "count": 0,
                                }
                                groups[gk] = ent
                                cat_counts[cat] += 1
                            ent["count"] += 1
                            if blk:
                                ent["blocks"].add(blk)
                            if cab:
                                ent["cabs"].add(cab)
                            if atype:
                                ent["types"][atype] += 1
            finally:
                list_path.unlink(missing_ok=True)
                chunk_jsonl.unlink(missing_ok=True)

            done = min(start + len(batch), len(blocks))
            pct = int(done * 100 / max(1, len(blocks)))
            if progress_cb:
                progress_cb(pct, f"Indexed {done}/{len(blocks)} blocks ({len(groups)} entries)")
            if log_cb and (done == len(blocks) or done % (chunk_size * 4) == 0):
                log_cb(f"[HSR-MAP] {done}/{len(blocks)} ({pct}%) — cabs={total_cabs} assets={total_ab} groups={len(groups)}")

    # Include Audio `.pck`/`.bnk` entries as well
    audio_dir = _discover_audio_dir(root)
    audio_entries: list[dict] = []
    if audio_dir is not None:
        for p in sorted(audio_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in _AUDIO_EXTS:
                try:
                    sz = p.stat().st_size
                except OSError:
                    sz = 0
                audio_entries.append({
                    "category": "Audio",
                    "key": p.relative_to(audio_dir).as_posix(),
                    "display": p.stem.replace("_", " "),
                    "sample_path": str(p),
                    "blocks": [p.name],
                    "cabs": [],
                    "types": {"AudioPackage": 1},
                    "count": 1,
                    "size": sz,
                })
                cat_counts["Audio"] += 1

    serialized_entries: list[dict] = []
    for ent in groups.values():
        serialized_entries.append({
            "category": ent["category"],
            "key": ent["key"],
            "display": ent["display"],
            "sample_path": ent["sample_path"],
            "blocks": sorted(ent["blocks"]),
            "cabs": sorted(ent["cabs"])[:64],
            "types": dict(ent["types"]),
            "count": ent["count"],
        })
    serialized_entries.extend(audio_entries)
    serialized_entries.sort(key=lambda e: (e["category"], e["display"].lower(), e["key"].lower()))

    elapsed_s = round(time.monotonic() - t0, 2)
    doc = {
        "game": "hsr",
        "game_root": str(root),
        "asb_dir": str(asb_dir),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": elapsed_s,
        "blocks_indexed": len(blocks),
        "failed_chunks": failed_chunks,
        "total_cabs": total_cabs,
        "total_assets": total_ab,
        "category_counts": dict(cat_counts),
        "type_counts": dict(type_counts.most_common()),
        "entries": serialized_entries,
    }
    tmp = dest_map.with_name(f".{dest_map.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.replace(tmp, dest_map)
    if log_cb:
        log_cb(
            f"[HSR-MAP] DONE in {elapsed_s}s — {len(blocks)} blocks, {total_cabs} CABs, "
            f"{total_ab} assets, {len(serialized_entries)} grouped entries -> {dest_map}"
        )
    return doc


def load_hsr_asset_map(path: Path | None = None) -> dict | None:
    p = Path(path) if path else HSR_ASSET_MAP_PATH
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Build Honkai: Star Rail asset map via opengacha-rs.")
    ap.add_argument("game_root", type=Path)
    ap.add_argument("--out", type=Path, default=HSR_ASSET_MAP_PATH)
    ap.add_argument("--raw-jsonl", type=Path, default=HSR_RAW_INDEX_PATH)
    ap.add_argument("--chunk-size", type=int, default=128)
    ap.add_argument("--max-blocks", type=int, default=0)
    args = ap.parse_args()
    build_hsr_asset_map(
        args.game_root,
        out_path=args.out,
        raw_jsonl_path=args.raw_jsonl,
        chunk_size=args.chunk_size,
        max_blocks=args.max_blocks,
        log_cb=print,
    )
