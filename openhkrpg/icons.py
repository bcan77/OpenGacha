"""Honkai: Star Rail character icon lookup, batch block extractor & PortraitStore adapter.

Supports both numeric `spriteoutput/avatariconteam/<id>.png` portraits and named
`spriteoutput/avatariconteam/avatarpre/<name>.png` portraits (v3.x/4.x characters),
extracting every avatar portrait in a `.block` in one shot via `opengacha-rs`.
"""
from __future__ import annotations

import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openzenless import config as _base_cfg, rust_bridge
from . import indexer as hsr_idx

HSR_ICON_CACHE_DIR = hsr_idx.HSR_CACHE_DIR / "icons"

# Official HSR playable character folder key -> numeric Avatar ID (used by `spriteoutput/avatariconteam/<id>.png`)
HSR_AVATAR_IDS: dict[str, str] = {
    "march7th": "1001", "mar_7th": "1001", "mar7th": "1001",
    "danheng": "1002", "himeko": "1003", "welt": "1004",
    "kafka": "1005", "silverwolf": "1006", "silwolf": "1006",
    "arlan": "1008", "asta": "1009", "herta": "1013",
    "saber": "1014", "archer": "1015",
    "bronya": "1101", "seele": "1102", "serval": "1103", "gepard": "1104",
    "natasha": "1105", "pela": "1106", "clara": "1107", "klara": "1107", "svarog": "1107",
    "sampo": "1108", "hook": "1109", "lynx": "1110", "luka": "1111", "topaz": "1112",
    "qingque": "1201", "tingyun": "1202", "luocha": "1203", "jingyuan": "1204",
    "blade": "1205", "sushang": "1206", "yukong": "1207", "fuxuan": "1208",
    "yanqing": "1209", "guinaifen": "1210", "bailu": "1211", "jingliu": "1212",
    "danhengil": "1213", "xueyi": "1214", "hanya": "1215", "huohuo": "1217",
    "jiaoqiu": "1218", "feixiao": "1220", "yunli": "1221", "lingsha": "1222",
    "moze": "1223", "fugue": "1225",
    "gallagher": "1301", "argenti": "1302", "ruanmei": "1303",
    "aventurine": "1304", "aventurinew": "1304",
    "dr_ratio": "1305", "drratio": "1305", "sparkle": "1306", "blackswan": "1307",
    "acheron": "1308", "robin": "1309", "firefly": "1310", "sam": "1310",
    "misha": "1312", "sunday": "1313", "jade": "1314", "boothill": "1315", "rappa": "1317",
    "constance": "1321",
    "theherta": "1401", "aglaea": "1402", "tribbie": "1403",
    "mydei": "1404", "mydeimos": "1404",
    "anaxa": "1405", "cipher": "1406", "castorice": "1407", "phainon": "1408",
    "hyacine": "1409", "cerydra": "1412", "evernight": "1413", "danhengpt": "1414",
    "cyrene": "1415", "cyrenenpc": "1415",
    "playerboy": "8001", "playergirl": "8002",
}

_ICON_INDEX_CACHE: dict[str, str] | None = None
_BLOCK_LOCK = threading.Lock()
_EXTRACTED_BLOCKS: set[str] = set()
_BLOCK_INFLIGHT: dict[str, list[tuple[str, object]]] = {}


def _get_icon_block_map() -> dict[str, str]:
    """Map numeric Avatar ID or lowercase `avatarpre` stem -> `.block` filename."""
    global _ICON_INDEX_CACHE
    if _ICON_INDEX_CACHE is not None:
        return _ICON_INDEX_CACHE
    idx: dict[str, str] = {}
    doc = hsr_idx.load_hsr_asset_map()
    if doc and isinstance(doc.get("portrait_icon_blocks"), dict) and doc["portrait_icon_blocks"]:
        idx = {str(k).lower(): str(v) for k, v in doc["portrait_icon_blocks"].items() if k and v}
        _ICON_INDEX_CACHE = idx
        return idx
    if doc and isinstance(doc.get("entries"), list):
        for e in doc["entries"]:
            k = str(e.get("key") or "").lower()
            if k.startswith("assets/asbres/spriteoutput/avatariconteam/"):
                stem = k.rsplit("/", 1)[-1]
                blks = e.get("blocks") or []
                if stem and blks:
                    if "/avatarpre/" in k:
                        idx.setdefault(stem, str(blks[0]))
                    else:
                        idx[stem] = str(blks[0])
    _ICON_INDEX_CACHE = idx
    return idx


def invalidate_icon_index_cache() -> None:
    global _ICON_INDEX_CACHE
    _ICON_INDEX_CACHE = None


def _char_folder_id(entry_or_key: dict | str) -> str:
    raw = entry_or_key.get("key", "") if isinstance(entry_or_key, dict) else str(entry_or_key)
    key = str(raw or "").lower().replace("\\", "/")
    if not key.startswith("assets/asbres/characters/avatar/"):
        return ""
    parts = key.split("/")
    return parts[4].replace("-", "_") if len(parts) >= 5 else ""


def icon_stem_for_key(entry_or_key: dict | str) -> str | None:
    """Resolve an HSR character key/entry to its `avatariconteam` stem (numeric ID or `avatarpre` name)."""
    cid = _char_folder_id(entry_or_key)
    if not cid:
        return None
    bmap = _get_icon_block_map()
    # Prefer numeric official Avatar ID if available in map
    aid = HSR_AVATAR_IDS.get(cid) or HSR_AVATAR_IDS.get(cid.replace("_", ""))
    if aid and aid in bmap:
        return aid
    # Fall back to named `avatarpre/<name>` portrait (e.g. `ashveil`, `evanescia`, `sparxie`)
    for cand in (cid, cid.replace("_", "")):
        if cand in bmap:
            return cand
    return aid


def avatar_id_for_entry(entry: dict) -> str | None:
    """Return numeric Avatar ID (if known) or matched `avatarpre` stem for an HSR character entry."""
    return icon_stem_for_key(entry)


def get_cached_icon_path(entry: dict, exp_dir: Path | None = None) -> Path | None:
    stem = icon_stem_for_key(entry)
    if stem:
        p = HSR_ICON_CACHE_DIR / f"{stem}.png"
        if p.is_file() and p.stat().st_size > 0:
            return p
    if exp_dir is not None and exp_dir.is_dir():
        for pat in ("*Color*.png", "*Icon*.png", "*.png"):
            hits = sorted(exp_dir.rglob(pat))
            if hits:
                return hits[0]
    return None


def _extract_block_sprites_to_cache(blk_name: str, game_root: Path) -> set[str]:
    """Batch-extract every `avatariconteam` sprite from `blk_name` into `HSR_ICON_CACHE_DIR`."""
    asb_dir = hsr_idx._discover_asb_dir(Path(game_root))
    if asb_dir is None:
        return set()
    blk_path = asb_dir / blk_name
    if not blk_path.is_file():
        return set()
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        return set()

    HSR_ICON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    bmap = _get_icon_block_map()
    wanted = {stem.lower(): stem for stem, bn in bmap.items() if bn == blk_name}
    saved: set[str] = set()
    with tempfile.TemporaryDirectory(prefix="hsr_icon_blk_") as td:
        proc = subprocess.run(
            [str(bin_p), "--game", "hsr", "export", str(blk_path), "--out", td, "--types", "Sprite"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        if proc.returncode != 0:
            return set()
        cand_dir = Path(td) / "Sprite"
        if cand_dir.is_dir():
            for png in cand_dir.glob("*.png"):
                sl = png.stem.lower()
                if sl in wanted:
                    out_p = HSR_ICON_CACHE_DIR / f"{wanted[sl]}.png"
                    if not (out_p.is_file() and out_p.stat().st_size > 0):
                        out_p.write_bytes(png.read_bytes())
                    saved.add(wanted[sl])
    return saved


def extract_icon_to_cache(entry: dict, game_root: Path | None) -> Path | None:
    if game_root is None:
        return None
    stem = icon_stem_for_key(entry)
    if not stem:
        return None
    out_png = HSR_ICON_CACHE_DIR / f"{stem}.png"
    if out_png.is_file() and out_png.stat().st_size > 0:
        return out_png
    blk_name = _get_icon_block_map().get(stem)
    if not blk_name:
        return None
    _extract_block_sprites_to_cache(blk_name, Path(game_root))
    return out_png if (out_png.is_file() and out_png.stat().st_size > 0) else None


class HsrPortraitCatalog:
    """Duck-typed equivalent of `openzenless.portraits.PortraitCatalog` for HSR."""

    def is_empty(self) -> bool:
        return False

    def lookup_character(self, char_key: str, member_ids: tuple[str, ...] = ()) -> dict | None:
        stem = icon_stem_for_key(char_key)
        if not stem:
            for mid in member_ids:
                stem = icon_stem_for_key(mid)
                if stem:
                    break
        if not stem:
            return None
        url = f"hsr_icon://{stem}"
        return {
            "circle_url": url,
            "portrait_url": url,
            "accent": "#f5d800",
            "rank": "",
            "rank_color": "#f59e0b",
            "element": "",
            "element_color": "#8f8f99",
            "specialty": "",
            "base_stats": {},
        }

    def lookup_weapon(self, _weapon_key: str) -> dict | None:
        return None


class HsrPortraitStore:
    """Duck-typed equivalent of `openzenless.portraits.PortraitStore` using local HSR blocks."""

    def __init__(self, cache_dir: Path | None = None):
        self.cache_dir = Path(cache_dir) if cache_dir else HSR_ICON_CACHE_DIR
        self._game_root: Path | None = None
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hsr_icon")

    def set_game_root(self, game_root: Path | None):
        self._game_root = Path(game_root) if game_root else None

    def load_cached_catalog(self) -> HsrPortraitCatalog:
        return HsrPortraitCatalog()

    def refresh_catalog_async(self, on_ready=None, force: bool = False):
        _ = force
        if on_ready is not None:
            on_ready(HsrPortraitCatalog())

    def get_cached_image_path(self, url: str) -> Path | None:
        if not url or not url.startswith("hsr_icon://"):
            return None
        stem = url[len("hsr_icon://"):].strip()
        if not stem:
            return None
        p = self.cache_dir / f"{stem}.png"
        if p.is_file() and p.stat().st_size > 0:
            return p
        return None

    def fetch_image_async(self, url: str, on_ready=None):
        if not url or not url.startswith("hsr_icon://"):
            return
        cached = self.get_cached_image_path(url)
        if cached is not None:
            if on_ready is not None:
                on_ready(url, str(cached))
            return
        groot = self._game_root
        if groot is None:
            return
        stem = url[len("hsr_icon://"):].strip()
        blk_name = _get_icon_block_map().get(stem)
        if not blk_name:
            return

        with _BLOCK_LOCK:
            if blk_name in _EXTRACTED_BLOCKS:
                return
            waiters = _BLOCK_INFLIGHT.get(blk_name)
            if waiters is not None:
                if on_ready is not None:
                    waiters.append((url, on_ready))
                return
            _BLOCK_INFLIGHT[blk_name] = [(url, on_ready)] if on_ready is not None else []

        def _worker():
            try:
                _extract_block_sprites_to_cache(blk_name, groot)
            finally:
                with _BLOCK_LOCK:
                    _EXTRACTED_BLOCKS.add(blk_name)
                    pending = _BLOCK_INFLIGHT.pop(blk_name, [])
                for w_url, cb in pending:
                    p = self.get_cached_image_path(w_url)
                    if p is not None and cb is not None:
                        try:
                            cb(w_url, str(p))
                        except Exception:
                            pass

        self._pool.submit(_worker)
