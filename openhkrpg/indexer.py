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
HSR_MAP_SCHEMA_VERSION = 3

_ASSET_EXTS = {".block", ".asb", ".blk", ".unity3d", ".bundle"}
_AUDIO_EXTS = {".pck", ".bnk"}

SPRITE_PACK_LABELS: dict[str, str] = {
    "ui": "UI Elements & Icons",
    "quest": "Quest & Mission Art",
    "mappics": "Map & Minimap Pics",
    "itemicon": "Item Icons",
    "itemfigures": "Item Figures",
    "skillicons": "Character Skill Icons",
    "rogue": "Simulated Universe UI",
    "tutorialpic": "Tutorial Illustrations",
    "bufficon": "Buff & Status Icons",
    "drawcardpic": "Warp / Splash Art",
    "pictalkcg": "Story CG & Cutscene Art",
    "avatarroundicon": "Character Round Portraits",
    "avatariconteam": "Character Team Portraits",
    "avataricon": "Character Portraits",
    "avatarshopicon": "Character Shop Portraits",
    "monsterfigure": "Enemy & Boss Figures",
    "mostericon": "Enemy Icons",
    "monsterroundicon": "Enemy Round Icons",
    "monstermiddleicon": "Enemy Medium Icons",
    "emoji": "Chat Stickers & Emojis",
    "battle": "Combat HUD & Icons",
    "chronicle": "Travel Log & Events",
    "gridfight": "Event Minigame Art",
    "trialrole": "Trial Character Art",
    "tarotbook": "Tarot & Lore Cards",
    "travelbrochure": "Travel Brochure Art",
    "tabicon": "Menu Tab Icons",
    "mission": "Mission Icons",
    "collaboration": "Collaboration Art",
}

_WEAPON_SPRITE_FOLDERS: dict[str, str] = {
    "lightconemaxfigures": "Light Cone Full Artwork",
    "lightconemediumicon": "Light Cone Icons",
    "lightconefigures": "Light Cone Figures",
    "relicfigures": "Relics & Planar Ornaments",
}


def _friendly_sprite_pack_label(folder: str) -> str:
    return SPRITE_PACK_LABELS.get(folder) or _clean_token(folder)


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


HSR_WORLD_INFO: dict[str, tuple[str, str, int]] = {
    "chapter00": ("Herta Space Station & Astral Express", "n", 0),
    "chapter01": ("Jarilo-VI (Belobog)", "m", 1),
    "chapter02": ("The Xianzhou Luofu", "x", 2),
    "chapter03": ("Penacony", "p", 3),
    "chapter04": ("Amphoreus", "a", 4),
    "chapter05": ("Planarcadia", "b", 5),
    "chapterta": ("Tech & Test Stages", "", 90),
    "common": ("Shared & Boss Arenas", "", 91),
}

HSR_STAGE_KIND_ORDER: dict[str, int] = {
    "hub": 0,
    "zone": 1,
    "landmark": 2,
    "combat": 3,
    "kit": 4,
    "test": 5,
}

HSR_STAGE_KIND_LABELS: dict[str, str] = {
    "hub": "Hub / City",
    "zone": "Exploration Zone",
    "landmark": "Landmark / Interior",
    "combat": "Boss / Combat Arena",
    "kit": "Shared Architecture Kit",
    "test": "Tech / Test Stage",
}

CHAPTER_LANDMARKS: dict[str, tuple[str, ...]] = {
    "chapter00": ("barcarriage", "traincarriage", "parlorcarriage", "station", "roguelobby"),
    "chapter01": ("square", "undercity", "hotel", "museum", "boxingring", "machinehouse", "cinema", "snowfield", "station"),
    "chapter02": ("suigarden", "wharf", "jianmu", "sichen", "alabastrum", "sanctum", "backalley"),
    "chapter03": ("operahouse", "shoppingstreet", "hotel", "cinema", "dreamedge", "exilecolony", "clock", "downtown"),
    "chapter04": (),
    "chapter05": ("school", "lilong", "hotel"),
}

KNOWN_HSR_ZONES: dict[tuple[str, str], tuple[str, str]] = {
    # Chapter 00 — Herta Space Station & Astral Express
    ("chapter00", "barcarriage"): ("Astral Express — Parlor & Party Car", "hub"),
    ("chapter00", "traincarriage"): ("Astral Express — Passenger Car", "hub"),
    ("chapter00", "parlorcarriage"): ("Astral Express — Parlor Car", "hub"),
    ("chapter00", "station"): ("Master Control Zone", "hub"),
    ("chapter00", "roguelobby"): ("Simulated Universe Lobby", "hub"),
    ("chapter00", "n1"): ("Base Zone Corridor (N1)", "zone"),
    ("chapter00", "n101"): ("Base Zone (N101)", "zone"),
    ("chapter00", "n201"): ("Storage Zone (N201)", "zone"),
    ("chapter00", "n301"): ("Supply Zone (N301)", "zone"),
    ("chapter00", "n4"): ("Seclusion Zone — Control Room (N4)", "zone"),
    ("chapter00", "n401"): ("Seclusion Zone (N401)", "zone"),
    # Chapter 01 — Jarilo-VI (Belobog)
    ("chapter01", "square"): ("Administrative District", "hub"),
    ("chapter01", "undercity"): ("Boulder Town", "hub"),
    ("chapter01", "hotel"): ("Goethe Hotel", "landmark"),
    ("chapter01", "museum"): ("Belobog History & Culture Museum", "landmark"),
    ("chapter01", "boxingring"): ("Fight Club", "landmark"),
    ("chapter01", "machinehouse"): ("Svarog's Base (Machine House)", "landmark"),
    ("chapter01", "cinema"): ("Belobog Theater", "landmark"),
    ("chapter01", "station"): ("Belobog Tram Station", "landmark"),
    ("chapter01", "snowfield"): ("Outlying Snow Plains", "zone"),
    ("chapter01", "m01"): ("Jarilo-VI Zone M01", "zone"),
    ("chapter01", "m02"): ("Jarilo-VI Battle Area (M02)", "combat"),
    ("chapter01", "m1"): ("Outlying Snow Plains (M1)", "zone"),
    ("chapter01", "m101"): ("Outlying Snow Plains (M101)", "zone"),
    ("chapter01", "m2"): ("Backwater Bridge (M2)", "zone"),
    ("chapter01", "m201"): ("Backwater Pass (M201)", "zone"),
    ("chapter01", "m202"): ("Corridor of Fading Echoes (M202)", "zone"),
    ("chapter01", "m203"): ("Everwinter Hill (M203)", "zone"),
    ("chapter01", "m3"): ("Great Mine Tunnel (M3)", "zone"),
    ("chapter01", "m301"): ("Great Mine (M301)", "zone"),
    ("chapter01", "m302"): ("Rivet Town (M302)", "zone"),
    ("chapter01", "m303"): ("Robot Settlement (M303)", "zone"),
    ("chapter01", "m304"): ("Pillars of Creation (M304)", "zone"),
    ("chapter01", "m305"): ("Old Weapon Testing Ground (M305)", "zone"),
    # Chapter 02 — The Xianzhou Luofu
    ("chapter02", "x01"): ("Central Starskiff Haven (X01)", "hub"),
    ("chapter02", "x02"): ("Exalting Sanctum & Aurum Alley (X02)", "hub"),
    ("chapter02", "x03"): ("Scalegorge Boss Arena (X03)", "combat"),
    ("chapter02", "suigarden"): ("Fyxestroll Garden", "zone"),
    ("chapter02", "wharf"): ("Cloudford Wharf", "landmark"),
    ("chapter02", "jianmu"): ("Ambrosial Arbor (JianMu)", "landmark"),
    ("chapter02", "sichen"): ("Alchemy Commission — Sichen", "landmark"),
    ("chapter02", "alabastrum"): ("Alabastrum Hall", "landmark"),
    ("chapter02", "x101"): ("Cloudford (X101)", "zone"),
    ("chapter02", "x102"): ("Stargazer Navalia (X102)", "zone"),
    ("chapter02", "x201"): ("Divination Commission (X201)", "zone"),
    ("chapter02", "x202"): ("Artisanship Commission (X202)", "zone"),
    ("chapter02", "x301"): ("Alchemy Commission (X301)", "zone"),
    ("chapter02", "x302"): ("Scalegorge Waterscape (X302)", "zone"),
    ("chapter02", "x303"): ("Fyxestroll Garden — Maze (X303)", "zone"),
    ("chapter02", "x401"): ("The Shackling Prison (X401)", "zone"),
    ("chapter02", "x402"): ("The Skysplitter (X402)", "zone"),
    ("chapter02", "x403"): ("Luminary Wardance Arena (X403)", "combat"),
    # Chapter 03 — Penacony
    ("chapter03", "p00a"): ("The Reverie — Reality Lobby (P00A)", "hub"),
    ("chapter03", "p00b"): ("The Reverie — Reality (P00B)", "hub"),
    ("chapter03", "p01"): ("Golden Hour (P01)", "hub"),
    ("chapter03", "p03"): ("Dreamflux Reef (P03)", "hub"),
    ("chapter03", "p06"): ("Paperfold University College (P06)", "hub"),
    ("chapter03", "p07"): ("Penacony Zone P07", "zone"),
    ("chapter03", "p08"): ("Penacony Zone P08", "zone"),
    ("chapter03", "p101"): ("The Reverie — Dreamscape (P101)", "zone"),
    ("chapter03", "p102"): ("Clock Studios Theme Park (P102)", "zone"),
    ("chapter03", "p103"): ("Dream's Edge (P103)", "zone"),
    ("chapter03", "p201"): ("A Child's Dream (P201)", "zone"),
    ("chapter03", "p202"): ("Dewlight Pavilion (P202)", "zone"),
    ("chapter03", "p301"): ("SoulGlad Scorchsand Audition Venue (P301)", "zone"),
    ("chapter03", "p302"): ("Penacony Grand Theater (P302)", "zone"),
    ("chapter03", "p401"): ("The Radiant Feldspar (P401)", "hub"),
    ("chapter03", "operahouse"): ("Penacony Grand Theater — Stage", "landmark"),
    ("chapter03", "shoppingstreet"): ("Golden Hour — Shopping Street", "landmark"),
    ("chapter03", "hotel"): ("The Reverie Hotel (Shared)", "landmark"),
    ("chapter03", "cinema"): ("Clock Studios Cinema", "landmark"),
    ("chapter03", "dreamedge"): ("Dream's Edge — Skyline", "landmark"),
    ("chapter03", "exilecolony"): ("Dreamflux Reef — Colony Track", "landmark"),
    ("chapter03", "clock"): ("Clockie Plaza Landmarks", "landmark"),
    ("chapter03", "downtown"): ("Penacony Downtown", "landmark"),
    # Chapter 04 — Amphoreus
    ("chapter04", "a00"): ("Vortex of Genesis (A00)", "hub"),
    ("chapter04", "a01"): ("Okhema — Eternal Holy City (A01)", "hub"),
    ("chapter04", "a02"): ("Okhema — Marmoreal Palace (A02)", "hub"),
    ("chapter04", "a04"): ("Amphoreus Sanctuary (A04)", "hub"),
    ("chapter04", "a05"): ("Aedes Elysiae / Grove Hub (A05)", "hub"),
    ("chapter04", "a06"): ("Amphoreus Outpost (A06)", "hub"),
    ("chapter04", "a204"): ("Amphoreus Boss Arena (A204)", "combat"),
    # Chapter 05 — Planarcadia
    ("chapter05", "b01"): ("Planarcadia Hub (B01)", "hub"),
    ("chapter05", "b02"): ("Planarcadia District (B02)", "hub"),
    ("chapter05", "b21"): ("Planarcadia Plaza (B21)", "hub"),
    ("chapter05", "b51"): ("Planarcadia Racing Circuit (B51)", "hub"),
    ("chapter05", "b52"): ("Planarcadia District (B52)", "hub"),
    ("chapter05", "school"): ("Planarcadia Academy", "landmark"),
    ("chapter05", "lilong"): ("Planarcadia Lilong Alley", "landmark"),
    ("chapter05", "hotel"): ("Planarcadia Hotel", "landmark"),
}

_STAGE_ZONE_CODE_RE = re.compile(
    r"(?:^|_)(n\d{1,3}|m\d{1,3}|x\d{2,3}|p\d{2,3}[a-z]?|a\d{2,3}|b\d{2,3})(?:_|$)",
    re.I,
)


def _natural_sort_key(text: str) -> tuple[tuple[int, int | str], ...]:
    return tuple(
        (0, int(tok)) if tok.isdigit() else (1, tok)
        for tok in re.split(r"(\d+)", (text or "").lower())
        if tok
    )


def _classify_stage_path(n: str, parts: list[str]) -> tuple[str, str, str, dict | None]:
    """Organize HSR stage/level paths into curated world zones, Props, or Other technical data."""
    if n.startswith("assets/asbres/level/"):
        sub = parts[3] if len(parts) >= 4 else ""
        label = f"Level Data • {_clean_token(sub)}" if sub else "Level Data"
        return "Other", f"level/{sub}".strip("/"), label, None

    sub = parts[3] if len(parts) >= 4 else ""
    if sub == "activityprop" and len(parts) >= 5:
        prop_tok = parts[4]
        clean_prop = re.sub(r"^activityprop_", "", prop_tok)
        return "Props", f"assets/asbres/stages/activityprop/{prop_tok}", f"Activity • {_clean_token(clean_prop)}", None

    if sub == "scenelights":
        return "Other", "stage_data/scenelights", "Stage Data • Scene Lights", None
    if sub == "bakedshadowmaps":
        return "Other", "stage_data/bakedshadowmaps", "Stage Data • Baked Shadow Maps", None

    if sub == "originalrespos" and len(parts) >= 5:
        ch = parts[4]
        if ch == "interactiveprop":
            if len(parts) >= 7:
                return "Props", "/".join(parts[:7]), f"{_clean_token(parts[5])} • {_clean_token(parts[6])}", None
            if len(parts) >= 6:
                return "Props", "/".join(parts[:6]), _clean_token(Path(parts[5]).stem), None
            return "Props", "assets/asbres/stages/originalrespos/interactiveprop", "Interactive Props", None
        if ch == "cutsceneprop":
            if len(parts) >= 7:
                return "Props", "/".join(parts[:7]), f"Cutscene • {_clean_token(parts[6])}", None
            if len(parts) >= 6:
                return "Props", "/".join(parts[:6]), f"Cutscene • {_clean_token(Path(parts[5]).stem)}", None
            return "Props", "assets/asbres/stages/originalrespos/cutsceneprop", "Cutscene Props", None
        if ch not in HSR_WORLD_INFO:
            return "Other", f"stage_data/{ch}", f"Stage Data • {_clean_token(ch)}", None
    elif sub == "outputs" and len(parts) >= 5:
        ch = parts[4]
        out_sub = parts[5] if len(parts) >= 6 else ""
        if out_sub != "polymers" or ch not in HSR_WORLD_INFO:
            return "Other", f"stage_data/{out_sub or ch}", f"Stage Data • {_clean_token(out_sub or ch)}", None
    else:
        return "Other", f"stage_data/{sub}".strip("/"), f"Stage Data • {_clean_token(sub)}" if sub else "Stage Data", None

    world_label, ch_letter, world_order = HSR_WORLD_INFO[ch]
    stem = Path(parts[-1]).stem.lower()
    zone_id = ""
    if ch_letter:
        for m in _STAGE_ZONE_CODE_RE.finditer(stem):
            cand = m.group(1).lower()
            if cand.startswith(ch_letter):
                zone_id = cand
                break
    if not zone_id:
        for lm in CHAPTER_LANDMARKS.get(ch, ()):
            if lm in stem:
                zone_id = lm
                break

    if zone_id:
        known = KNOWN_HSR_ZONES.get((ch, zone_id))
        if known is not None:
            disp, map_kind = known
        else:
            world_short = world_label.split(" — ")[0].split(" (")[0]
            disp = f"{world_short} Zone {zone_id.upper()}"
            map_kind = "zone"
        meta = {
            "world_id": ch,
            "world_label": world_label,
            "world_order": world_order,
            "zone_id": zone_id,
            "map_kind": map_kind,
            "curated": ch not in ("chapterta", "common"),
            "filter": zone_id,
        }
        return "Stages", f"assets/asbres/stages/{ch}/{zone_id}", disp, meta

    if ch == "chapterta":
        disp = "Tech & Test Stage Assets"
        map_kind = "test"
    elif ch == "common":
        disp = "Shared Stage Assets"
        map_kind = "kit"
    else:
        disp = f"{world_label} — Shared Architecture Kit"
        map_kind = "kit"
    meta = {
        "world_id": ch,
        "world_label": world_label,
        "world_order": world_order,
        "zone_id": "_shared_kit",
        "map_kind": map_kind,
        "curated": False,
        "filter": "",
    }
    return "Stages", f"assets/asbres/stages/{ch}/_shared_kit", disp, meta


def classify_hsr_path_detailed(path: str) -> tuple[str, str, str, dict | None]:
    """Return `(category, group_key, display_name, stage_meta)` for an HSR asset path."""
    fast = rust_bridge.hsr_classify_path_fast(path)
    if fast is not None:
        return fast
    n = (path or "").strip().lower().replace("\\", "/")
    if not n:
        return "Other", "misc", "Misc", None
    base = n.rsplit("/", 1)[-1]
    if base.endswith((".pck", ".bnk")):
        return "Audio", n, Path(base).stem.replace("_", " "), None
    parts = n.split("/")

    # Characters: strictly assets/asbres/characters/avatar/<name>/<variant>/...
    if n.startswith("assets/asbres/characters/avatar/") and len(parts) >= 6:
        char_id, var_id = parts[4], parts[5]
        if char_id.startswith("00_"):
            return "Other", f"avatar_common/{char_id}", f"Common • {_clean_token(char_id)}", None
        name = KNOWN_CHAR_NAMES.get(char_id) or KNOWN_CHAR_NAMES.get(char_id.replace("_", "")) or _clean_token(char_id)
        m = re.match(r"avatar_(\d+)", var_id)
        disp = f"{name} (Skin {m.group(1)})" if (m and m.group(1) != "00") else name
        return "Characters", f"assets/asbres/characters/avatar/{char_id}/{var_id}", disp, None

    # Monsters: strictly assets/asbres/characters/monster/<monster_id>/...
    if n.startswith("assets/asbres/characters/monster/") and len(parts) >= 5:
        mid = parts[4]
        return "Monsters", f"assets/asbres/characters/monster/{mid}", _clean_token(mid), None

    # NPCs: assets/asbres/characters/npc/<kind>/<world>/<name>
    if n.startswith("assets/asbres/characters/npc/") and len(parts) >= 6:
        if parts[4] == "common":
            return "NPCs", "assets/asbres/characters/npc/common", "NPC Common Parts", None
        if len(parts) >= 7:
            return "NPCs", "/".join(parts[:7]), f"{_clean_token(parts[5])} • {_clean_token(parts[6])}", None
        return "NPCs", "/".join(parts[:6]), _clean_token(parts[5]), None

    # Props
    if n.startswith("assets/asbres/characters/interactiveprop/") and len(parts) >= 6:
        return "Props", f"assets/asbres/characters/interactiveprop/{parts[4]}/{parts[5]}", f"{_clean_token(parts[4])} • {_clean_token(parts[5])}", None
    if n.startswith("assets/asbres/props/") and len(parts) >= 6:
        return "Props", f"assets/asbres/props/{parts[3]}/{parts[4]}/{parts[5]}", f"{_clean_token(parts[4])} • {_clean_token(parts[5])}", None

    # Stages / Levels (world-organized & curated; non-3D data routed to Other; props routed to Props)
    if n.startswith("assets/asbres/stages/") or n.startswith("assets/asbres/level/"):
        return _classify_stage_path(n, parts)

    # Effects
    if n.startswith("assets/asbres/effects/") and len(parts) >= 5:
        return "Effects", "/".join(parts[:5]), f"{_clean_token(parts[3])} • {_clean_token(parts[4])}", None

    # Story
    if n.startswith("assets/asbres/story/") and len(parts) >= 5:
        return "Story", "/".join(parts[:5]), f"{_clean_token(parts[3])} • {_clean_token(parts[4])}", None

    # Weapons / Light Cones & Relics
    if n.startswith("assets/asbres/characters/weapon/") and len(parts) >= 5:
        wid = parts[4]
        return "Weapons", f"assets/asbres/characters/weapon/{wid}", _clean_token(wid), None

    # UI / Sprites (grouped into ZZZ-style packs; Light Cones & Relics routed to Weapons)
    if n.startswith("assets/asbres/spriteoutput/") and len(parts) >= 4:
        folder = parts[3]
        if folder in _WEAPON_SPRITE_FOLDERS:
            return "Weapons", f"assets/asbres/spriteoutput/{folder}", _WEAPON_SPRITE_FOLDERS[folder], None
        return "UI", f"assets/asbres/spriteoutput/{folder}", _friendly_sprite_pack_label(folder), None
    if n.startswith("assets/asbres/ui/") and len(parts) >= 4:
        folder = parts[3]
        return "UI", f"assets/asbres/ui/{folder}", f"UI Prefabs • {_clean_token(folder)}", None

    # Everything else goes cleanly to Other
    top = parts[2] if len(parts) >= 3 else parts[0]
    sub = parts[3] if len(parts) >= 4 else ""
    disp = f"{_clean_token(top)} • {_clean_token(sub)}" if sub else _clean_token(top)
    return "Other", f"{top}/{sub}".strip("/"), disp, None


def classify_and_group_hsr_path(path: str) -> tuple[str, str, str]:
    """Return `(category, group_key, display_name)` for an HSR asset path."""
    cat, gkey, disp, _ = classify_hsr_path_detailed(path)
    return cat, gkey, disp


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
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is not None and raw_jsonl.is_file():
        try:
            proc = subprocess.run(
                [
                    str(bin_p), "--game", "hsr", "build-asset-map", str(game_root),
                    "--from-jsonl", str(raw_jsonl),
                    "--out", str(out_path),
                    "--blocks-indexed", str(int(blocks_indexed)),
                    "--failed-chunks", str(int(failed_chunks)),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                **_base_cfg.subprocess_no_window_kwargs(),
            )
            if proc.returncode == 0 and out_path.is_file():
                data = json.loads(out_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict) and int(data.get("schema_version") or 0) >= HSR_MAP_SCHEMA_VERSION:
                    return data
        except Exception:
            pass

    groups: dict[tuple[str, str], dict] = {}
    type_counts: Counter[str] = Counter()
    portrait_icon_blocks: dict[str, str] = {}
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
            key_low = key.lower().replace("\\", "/")
            if blk and key_low.startswith("assets/asbres/spriteoutput/avatariconteam/"):
                stem = Path(key_low).stem
                if stem:
                    if "/avatarpre/" in key_low:
                        portrait_icon_blocks.setdefault(stem, blk)
                    else:
                        portrait_icon_blocks[stem] = blk
            cat, gkey, disp, stage_meta = classify_hsr_path_detailed(key)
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
                    "stage_meta": stage_meta,
                }
                groups[gk] = ent
            elif ent.get("stage_meta") is None and stage_meta is not None:
                ent["stage_meta"] = stage_meta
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
        stage_meta = ent.get("stage_meta")
        if cat == "Characters" and not has_mesh:
            cat = "Other"
            ent["display"] = f"Anim/Mat • {ent['display']}"
        elif cat == "Monsters" and not has_mesh:
            cat = "Other"
            ent["display"] = f"Monster Data • {ent['display']}"
        elif cat == "NPCs" and not has_mesh:
            cat = "Other"
            ent["display"] = f"NPC Data • {ent['display']}"
        elif cat == "Stages" and not has_mesh:
            cat = "Other"
            ent["display"] = f"Stage Data • {ent['display']}"
            stage_meta = None
        cat_counts[cat] += 1
        rec = {
            "category": cat,
            "key": ent["key"],
            "display": ent["display"],
            "sample_path": ent["sample_path"],
            "blocks": sorted(ent["blocks"]),
            "cabs": sorted(ent["cabs"]),
            "types": dict(ent["types"]),
            "count": ent["count"],
        }
        if cat == "Stages" and isinstance(stage_meta, dict):
            rec.update(stage_meta)
        entries.append(rec)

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

    def _entry_sort_key(e: dict) -> tuple:
        if e["category"] == "Stages":
            return (
                "Stages",
                0,
                int(e.get("world_order", 99)),
                HSR_STAGE_KIND_ORDER.get(str(e.get("map_kind") or ""), 9),
                _natural_sort_key(str(e.get("zone_id") or "")),
                e["display"].lower(),
            )
        return (e["category"], 1, e["display"].lower(), e["key"].lower())

    entries.sort(key=_entry_sort_key)
    doc = {
        "game": "hsr",
        "schema_version": HSR_MAP_SCHEMA_VERSION,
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
        "portrait_icon_blocks": portrait_icon_blocks,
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

    # Fast single-process native Rust Phase 6 pass (no per-chunk subprocess spawns on Windows).
    fast_args = [
        str(bin_p), "--game", "hsr", "build-asset-map", str(root),
        "--out", str(dest_map),
        "--write-jsonl", str(dest_jsonl),
        "--chunk-size", str(max(1, int(chunk_size))),
        "--progress",
    ]
    if max_blocks > 0:
        fast_args.extend(["--max-blocks", str(int(max_blocks))])
    try:
        proc = subprocess.Popen(
            fast_args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        if proc.stdout is not None:
            for raw_ln in proc.stdout:
                ln = raw_ln.strip()
                if not ln:
                    continue
                if ln.startswith("PROGRESS "):
                    frac = ln[9:].split("/", 1)
                    if len(frac) == 2 and frac[0].isdigit() and frac[1].isdigit():
                        done_n, tot_n = int(frac[0]), max(1, int(frac[1]))
                        if progress_cb:
                            progress_cb(int(done_n * 100 / tot_n), f"Indexed {done_n}/{tot_n} blocks...")
                elif log_cb:
                    log_cb(ln)
        rc = proc.wait(timeout=1800)
        if rc == 0 and dest_map.is_file():
            doc = json.loads(dest_map.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict) and int(doc.get("schema_version") or 0) >= HSR_MAP_SCHEMA_VERSION:
                if log_cb:
                    log_cb(f"[HSR-MAP] DONE in {doc.get('elapsed_s', round(time.monotonic() - t0, 2))}s — {len(doc.get('entries') or [])} clean entries -> {dest_map}")
                return doc
    except Exception:
        pass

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
        if not isinstance(data, dict):
            return None
        if (
            path is None
            and int(data.get("schema_version") or 1) < HSR_MAP_SCHEMA_VERSION
            and HSR_RAW_INDEX_PATH.is_file()
            and data.get("game_root")
        ):
            try:
                gr = Path(str(data["game_root"]))
                asb = Path(str(data.get("asb_dir") or "")) if data.get("asb_dir") else (_discover_asb_dir(gr) or gr)
                data = _aggregate_jsonl_to_map(
                    HSR_RAW_INDEX_PATH,
                    gr,
                    asb,
                    p,
                    blocks_indexed=int(data.get("blocks_indexed") or 0),
                    failed_chunks=int(data.get("failed_chunks") or 0),
                )
            except Exception:
                pass
        return data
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
