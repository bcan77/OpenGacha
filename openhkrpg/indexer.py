"""Honkai: Star Rail (`openhkrpg`) Asset Map builder powered by `opengacha-rs --game hsr`.

Groups `assets/asbres/...` records into clean, human-readable categories where:
- `Characters` contains ONLY real playable avatar models (`Mesh > 0`, no `00_common` / `.controller` junk)
- `Monsters` contains ONLY real enemy/boss models (`Mesh > 0`, folder-derived names)
- `NPCs` contains real NPC models grouped cleanly by `<world> • <name>`
- `Props`, `Stages`, `Effects`, `Story`, `UI`, `Audio`, and `Other` use readable folder labels.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Callable

from openzenless import config as _base_cfg, rust_bridge

HSR_CACHE_DIR = _base_cfg.DATA_DIR / "cache" / "hsr"
HSR_ASSET_MAP_PATH = HSR_CACHE_DIR / "hsr_asset_map.json"
HSR_RAW_INDEX_PATH = HSR_CACHE_DIR / "hsr_index.jsonl"

_ASSET_EXTS = {".block", ".asb", ".blk", ".unity3d", ".bundle"}
_AUDIO_EXTS = {".pck", ".bnk"}

KNOWN_CHAR_NAMES: dict[str, str] = {
    "blackswan": "Black Swan",
    "danheng": "Dan Heng",
    "danhengil": "Dan Heng • Imbibitor Lunae",
    "danhengpt": "Dan Heng • Permansor Terrae",
    "fuxuan": "Fu Xuan",
    "jingliu": "Jingliu",
    "jingyuan": "Jing Yuan",
    "silverwolf": "Silver Wolf",
    "march7th": "March 7th",
    "drratio": "Dr. Ratio",
    "dr_ratio": "Dr. Ratio",
    "qingque": "Qingque",
    "tingyun": "Tingyun",
    "yukong": "Yukong",
    "ruanmei": "Ruan Mei",
    "playerboy": "Trailblazer (Caelus)",
    "playergirl": "Trailblazer (Stelle)",
    "topaz": "Topaz & Numby",
    "theherta": "The Herta",
    "aventurinew": "Aventurine (Alt)",
    "cyrenenpc": "Cyrene (NPC)",
}


def _clean_token(tok: str) -> str:
    low = (tok or "").lower().replace("-", "_").strip()
    if not low:
        return ""
    if low in KNOWN_CHAR_NAMES:
        return KNOWN_CHAR_NAMES[low]
    words = [w for w in low.replace("_", " ").split() if w]
    return " ".join(w.upper() if re.match(r"^w\d+$", w) else w.title() for w in words) or tok


def classify_hsr_path(path: str) -> str:
    """Classify an HSR `assets/asbres/...` path (or audio filename) into a Studio category."""
    cat, _, _ = classify_and_group_hsr_path(path)
    return cat


def classify_and_group_hsr_path(path: str) -> tuple[str, str, str]:
    """Return `(category, group_key, display_name)` for an HSR asset path."""
    n = (path or "").strip().lower().replace("\\", "/")
    if not n:
        return "Other", "misc", "Misc"
    base = n.rsplit("/", 1)[-1]
    if base.endswith((".pck", ".bnk")):
        return "Audio", n, Path(base).stem.replace("_", " ")
    parts = n.split("/")

    # Characters: strictly assets/asbres/characters/avatar/<name>/<variant>/...
    if n.startswith("assets/asbres/characters/avatar/") and len(parts) >= 6:
        char_id, var_id = parts[4], parts[5]
        if char_id.startswith("00_"):
            return "Other", f"avatar_common/{char_id}", f"Common • {_clean_token(char_id)}"
        name = KNOWN_CHAR_NAMES.get(char_id) or KNOWN_CHAR_NAMES.get(char_id.replace("_", "")) or _clean_token(char_id)
        m = re.match(r"avatar_(\d+)", var_id)
        disp = f"{name} (Skin {m.group(1)})" if (m and m.group(1) != "00") else name
        return "Characters", f"assets/asbres/characters/avatar/{char_id}/{var_id}", disp

    # Monsters: strictly assets/asbres/characters/monster/<monster_id>/...
    if n.startswith("assets/asbres/characters/monster/") and len(parts) >= 5:
        mid = parts[4]
        return "Monsters", f"assets/asbres/characters/monster/{mid}", _clean_token(mid)

    # NPCs: assets/asbres/characters/npc/<kind>/<world>/<name>
    if n.startswith("assets/asbres/characters/npc/") and len(parts) >= 6:
        if parts[4] == "common":
            return "NPCs", "assets/asbres/characters/npc/common", "NPC Common Parts"
        if len(parts) >= 7:
            return "NPCs", "/".join(parts[:7]), f"{_clean_token(parts[5])} • {_clean_token(parts[6])}"
        return "NPCs", "/".join(parts[:6]), _clean_token(parts[5])

    # Props
    if n.startswith("assets/asbres/characters/interactiveprop/") and len(parts) >= 6:
        return "Props", f"assets/asbres/characters/interactiveprop/{parts[4]}/{parts[5]}", f"{_clean_token(parts[4])} • {_clean_token(parts[5])}"
    if n.startswith("assets/asbres/props/") and len(parts) >= 6:
        return "Props", f"assets/asbres/props/{parts[3]}/{parts[4]}/{parts[5]}", f"{_clean_token(parts[4])} • {_clean_token(parts[5])}"

    # Stages
    if n.startswith("assets/asbres/stages/") and len(parts) >= 5:
        return "Stages", "/".join(parts[:5]), f"{_clean_token(parts[3])} • {_clean_token(parts[4])}"
    if n.startswith("assets/asbres/level/") and len(parts) >= 5:
        return "Stages", "/".join(parts[:5]), f"Level • {_clean_token(parts[4])}"

    # Effects
    if n.startswith("assets/asbres/effects/") and len(parts) >= 5:
        return "Effects", "/".join(parts[:5]), f"{_clean_token(parts[3])} • {_clean_token(parts[4])}"

    # Story
    if n.startswith("assets/asbres/story/") and len(parts) >= 5:
        return "Story", "/".join(parts[:5]), f"{_clean_token(parts[3])} • {_clean_token(parts[4])}"

    # UI / Sprites
    if n.startswith("assets/asbres/spriteoutput/") and len(parts) >= 5:
        folder = parts[3]
        stem = Path(parts[-1]).stem
        return "UI", f"assets/asbres/spriteoutput/{folder}/{stem}", f"{_clean_token(folder)} • {stem}"
    if n.startswith("assets/asbres/ui/") and len(parts) >= 5:
        return "UI", "/".join(parts[:5]), f"{_clean_token(parts[3])} • {_clean_token(parts[4])}"

    # Everything else goes cleanly to Other
    top = parts[2] if len(parts) >= 3 else parts[0]
    sub = parts[3] if len(parts) >= 4 else ""
    disp = f"{_clean_token(top)} • {_clean_token(sub)}" if sub else _clean_token(top)
    return "Other", f"{top}/{sub}".strip("/"), disp


def friendly_display_name(key: str, fallback: str = "") -> str:
    _, _, disp = classify_and_group_hsr_path(key or fallback)
    return disp or fallback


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


def _aggregate_jsonl_to_map(
    raw_jsonl: Path,
    game_root: Path,
    asb_dir: Path,
    out_path: Path,
    blocks_indexed: int = 0,
    failed_chunks: int = 0,
    elapsed_s: float = 0.0,
) -> dict:
    groups: dict[tuple[str, str], dict] = {}
    type_counts: Counter[str] = Counter()
    total_cabs = 0
    total_ab = 0

    with raw_jsonl.open("r", encoding="utf-8", errors="replace") as fh:
        for ln in fh:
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
            if atype:
                type_counts[atype] += 1
            cat, gkey, disp = classify_and_group_hsr_path(key)
            gk = (cat, gkey)
            ent = groups.get(gk)
            if ent is None:
                ent = {
                    "category": cat,
                    "key": gkey,
                    "display": disp,
                    "sample_path": key,
                    "blocks": set(),
                    "cabs": set(),
                    "types": Counter(),
                    "count": 0,
                }
                groups[gk] = ent
            ent["count"] += 1
            if blk:
                ent["blocks"].add(blk)
            if cab and len(ent["cabs"]) < 64:
                ent["cabs"].add(cab)
            if atype:
                ent["types"][atype] += 1

    entries: list[dict] = []
    cat_counts: Counter[str] = Counter()
    for ent in groups.values():
        cat = ent["category"]
        has_mesh = ent["types"].get("Mesh", 0) > 0
        if cat == "Characters" and not has_mesh:
            cat = "Other"
            ent["display"] = f"Anim/Mat • {ent['display']}"
        elif cat == "Monsters" and not has_mesh:
            cat = "Other"
            ent["display"] = f"Monster Data • {ent['display']}"
        elif cat == "NPCs" and not has_mesh:
            cat = "Other"
            ent["display"] = f"NPC Data • {ent['display']}"
        cat_counts[cat] += 1
        entries.append({
            "category": cat,
            "key": ent["key"],
            "display": ent["display"],
            "sample_path": ent["sample_path"],
            "blocks": sorted(ent["blocks"]),
            "cabs": sorted(ent["cabs"]),
            "types": dict(ent["types"]),
            "count": ent["count"],
        })

    audio_dir = _discover_audio_dir(game_root)
    if audio_dir is not None:
        for p in sorted(audio_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in _AUDIO_EXTS:
                try:
                    sz = p.stat().st_size
                except OSError:
                    sz = 0
                cat_counts["Audio"] += 1
                entries.append({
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

    entries.sort(key=lambda e: (e["category"], e["display"].lower(), e["key"].lower()))
    doc = {
        "game": "hsr",
        "game_root": str(game_root),
        "asb_dir": str(asb_dir),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": round(elapsed_s, 2),
        "blocks_indexed": blocks_indexed,
        "failed_chunks": failed_chunks,
        "total_cabs": total_cabs,
        "total_assets": total_ab,
        "category_counts": dict(cat_counts),
        "type_counts": dict(type_counts.most_common()),
        "entries": entries,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(f".{out_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.replace(tmp, out_path)
    return doc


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
    """Index HSR `.block`/`.asb` containers via `opengacha-rs` and write a clean asset map JSON."""
    t0 = time.monotonic()
    root = Path(game_root)
    asb_dir = _discover_asb_dir(root)
    if asb_dir is None:
        raise FileNotFoundError(f"Could not locate HSR Asb directory under {root}")

    dest_map = Path(out_path) if out_path else HSR_ASSET_MAP_PATH
    dest_jsonl = Path(raw_jsonl_path) if raw_jsonl_path else HSR_RAW_INDEX_PATH
    dest_map.parent.mkdir(parents=True, exist_ok=True)
    dest_jsonl.parent.mkdir(parents=True, exist_ok=True)

    # Fast re-aggregate from existing raw JSONL when requested
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        raise RuntimeError("opengacha-rs binary not found.")

    blocks = sorted(p for p in asb_dir.rglob("*") if p.is_file() and p.suffix.lower() in _ASSET_EXTS)
    if max_blocks > 0:
        blocks = blocks[:max_blocks]
    if not blocks:
        raise FileNotFoundError(f"No HSR .block/.asb containers found under {asb_dir}")

    if log_cb:
        log_cb(f"[HSR-MAP] Indexing {len(blocks)} container(s) from {asb_dir}...")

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
                proc = subprocess.run(
                    [str(bin_p), "--game", "hsr", "dump-index", "--blk-list", str(list_path), "--out", str(chunk_jsonl)],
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
                    continue
                if chunk_jsonl.is_file():
                    with chunk_jsonl.open("r", encoding="utf-8", errors="replace") as cf:
                        for ln in cf:
                            merged_fh.write(ln)
            finally:
                list_path.unlink(missing_ok=True)
                chunk_jsonl.unlink(missing_ok=True)
            done = min(start + len(batch), len(blocks))
            if progress_cb:
                progress_cb(int(done * 100 / max(1, len(blocks))), f"Indexed {done}/{len(blocks)} blocks...")

    doc = _aggregate_jsonl_to_map(
        dest_jsonl, root, asb_dir, dest_map,
        blocks_indexed=len(blocks),
        failed_chunks=failed_chunks,
        elapsed_s=time.monotonic() - t0,
    )
    if log_cb:
        log_cb(f"[HSR-MAP] DONE in {doc['elapsed_s']}s — {len(doc['entries'])} clean entries -> {dest_map}")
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

    ap = argparse.ArgumentParser(description="Build clean Honkai: Star Rail asset map.")
    ap.add_argument("game_root", type=Path)
    ap.add_argument("--out", type=Path, default=HSR_ASSET_MAP_PATH)
    ap.add_argument("--raw-jsonl", type=Path, default=HSR_RAW_INDEX_PATH)
    ap.add_argument("--from-jsonl", action="store_true", help="Re-aggregate quickly from existing raw JSONL")
    ap.add_argument("--chunk-size", type=int, default=128)
    ap.add_argument("--max-blocks", type=int, default=0)
    args = ap.parse_args()
    if args.from_jsonl and args.raw_jsonl.is_file():
        asb = _discover_asb_dir(args.game_root) or args.game_root
        doc = _aggregate_jsonl_to_map(args.raw_jsonl, args.game_root, asb, args.out, blocks_indexed=9893)
        print(f"[HSR-MAP] Rebuilt from JSONL -> {len(doc['entries'])} clean entries: {doc['category_counts']}")
    else:
        build_hsr_asset_map(
            args.game_root,
            out_path=args.out,
            raw_jsonl_path=args.raw_jsonl,
            chunk_size=args.chunk_size,
            max_blocks=args.max_blocks,
            log_cb=print,
        )
