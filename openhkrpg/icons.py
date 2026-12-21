"""Honkai: Star Rail character icon lookup & lazy background extractor.

Maps playable character IDs (from `assets/asbres/characters/avatar/<name>/<var>`) to their
numeric HSR `spriteoutput/avatariconteam/<id>.png` container, extracts the tiny icon PNG on
demand via `opengacha-rs`, and caches it under `~/.local/share/opengacha/cache/hsr/icons/`.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from openzenless import config as _base_cfg, rust_bridge
from . import indexer as hsr_idx

HSR_ICON_CACHE_DIR = hsr_idx.HSR_CACHE_DIR / "icons"

# Official HSR playable character folder key -> numeric Avatar ID (used by `spriteoutput/avatariconteam/<id>.png`)
HSR_AVATAR_IDS: dict[str, str] = {
    "march7th": "1001", "danheng": "1002", "himeko": "1003", "welt": "1004",
    "kafka": "1005", "silverwolf": "1006", "arlan": "1008", "asta": "1009",
    "herta": "1013", "saber": "1014", "archer": "1015",
    "bronya": "1101", "seele": "1102", "serval": "1103", "gepard": "1104",
    "natasha": "1105", "pela": "1106", "clara": "1107", "sampo": "1108",
    "hook": "1109", "lynx": "1110", "luka": "1111", "topaz": "1112",
    "qingque": "1201", "tingyun": "1202", "luocha": "1203", "jingyuan": "1204",
    "blade": "1205", "sushang": "1206", "yukong": "1207", "fuxuan": "1208",
    "yanqing": "1209", "guinaifen": "1210", "bailu": "1211", "jingliu": "1212",
    "danhengil": "1213", "xueyi": "1214", "hanya": "1215", "huohuo": "1217",
    "jiaoqiu": "1218", "feixiao": "1220", "yunli": "1221", "lingsha": "1222",
    "moze": "1223", "fugue": "1225",
    "gallagher": "1301", "argenti": "1302", "ruanmei": "1303", "aventurine": "1304",
    "dr_ratio": "1305", "drratio": "1305", "sparkle": "1306", "blackswan": "1307",
    "acheron": "1308", "robin": "1309", "firefly": "1310", "misha": "1312",
    "sunday": "1313", "jade": "1314", "boothill": "1315", "rappa": "1317",
    "theherta": "1401", "aglaea": "1402", "tribbie": "1403", "mydei": "1404",
    "anaxa": "1405", "cipher": "1406", "castorice": "1407", "phainon": "1408",
    "hyacine": "1409", "cerydra": "1412", "evernight": "1413", "danhengpt": "1414",
    "cyrene": "1415", "constance": "1321",
    "playerboy": "8001", "playergirl": "8002",
}

_ICON_INDEX_CACHE: dict[str, str] | None = None


def _get_icon_block_map() -> dict[str, str]:
    """Map numeric Avatar ID -> `.block` filename for `spriteoutput/avatariconteam/<id>.png`."""
    global _ICON_INDEX_CACHE
    if _ICON_INDEX_CACHE is not None:
        return _ICON_INDEX_CACHE
    idx: dict[str, str] = {}
    doc = hsr_idx.load_hsr_asset_map()
    if doc and isinstance(doc.get("entries"), list):
        for e in doc["entries"]:
            k = str(e.get("key") or "").lower()
            if k.startswith("assets/asbres/spriteoutput/avatariconteam/"):
                stem = k.rsplit("/", 1)[-1]
                blks = e.get("blocks") or []
                if stem and blks and stem not in idx:
                    idx[stem] = str(blks[0])
    _ICON_INDEX_CACHE = idx
    return idx


def avatar_id_for_entry(entry: dict) -> str | None:
    key = str(entry.get("key") or "").lower().replace("\\", "/")
    if not key.startswith("assets/asbres/characters/avatar/"):
        return None
    parts = key.split("/")
    if len(parts) < 6:
        return None
    cid = parts[4].replace("-", "_")
    return HSR_AVATAR_IDS.get(cid) or HSR_AVATAR_IDS.get(cid.replace("_", ""))


def get_cached_icon_path(entry: dict, exp_dir: Path | None = None) -> Path | None:
    """Instant non-blocking lookup for a cached portrait icon or exported texture PNG."""
    aid = avatar_id_for_entry(entry)
    if aid:
        p = HSR_ICON_CACHE_DIR / f"{aid}.png"
        if p.is_file() and p.stat().st_size > 0:
            return p
    if exp_dir is not None and exp_dir.is_dir():
        for pat in ("*Color*.png", "*Icon*.png", "*.png"):
            hits = sorted(exp_dir.rglob(pat))
            if hits:
                return hits[0]
    return None


def extract_icon_to_cache(entry: dict, game_root: Path | None) -> Path | None:
    """Extract the character's numeric `avatariconteam/<id>.png` icon into cache via `opengacha-rs`."""
    if game_root is None:
        return None
    aid = avatar_id_for_entry(entry)
    if not aid:
        return None
    out_png = HSR_ICON_CACHE_DIR / f"{aid}.png"
    if out_png.is_file() and out_png.stat().st_size > 0:
        return out_png
    blk_name = _get_icon_block_map().get(aid)
    if not blk_name:
        return None
    asb_dir = hsr_idx._discover_asb_dir(Path(game_root))
    if asb_dir is None:
        return None
    blk_path = asb_dir / blk_name
    if not blk_path.is_file():
        return None
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        return None

    HSR_ICON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hsr_icon_") as td:
        proc = subprocess.run(
            [
                str(bin_p),
                "--game", "hsr", "export",
                str(blk_path),
                "--out", td,
                "--types", "Sprite",
                "--filter", aid,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        if proc.returncode != 0:
            return None
        cand_dir = Path(td) / "Sprite"
        if cand_dir.is_dir():
            # Prefer exact `<id>.png`
            exact = cand_dir / f"{aid}.png"
            pick = exact if exact.is_file() else next(iter(sorted(cand_dir.glob("*.png"))), None)
            if pick is not None and pick.is_file():
                out_png.write_bytes(pick.read_bytes())
                return out_png
    return None
