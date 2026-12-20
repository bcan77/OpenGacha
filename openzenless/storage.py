"""Storage footprint scanner and component/cache manager (pure Python stdlib)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import config as cfg


_COMPONENT_SPECS: tuple[tuple[str, str, str, bool], ...] = (
    ("opengacha_rs", "OpenGacha Native Rust Engine (opengacha-rs)", "opengacha-rs", True),
    ("blender", "Blender Portable (4.2 LTS)", "blender", True),
    ("wine", "Wine WoW64 Runtime", "wine", True),
    ("dotnet", ".NET 9 SDK Runtime", "dotnet", True),
    ("animestudio", "AnimeStudio.CLI Extractor", "AnimeStudio", True),
    ("vgmstream", "vgmstream-cli Audio Decoder", "vgmstream", True),
    ("adb", "Android Platform-Tools (adb)", "platform-tools", True),
    ("animewwise", "Legacy AnimeWwise Data", "AnimeWwise", False),
    ("openzenless_rs", "Legacy openzenless-rs Binary", "openzenless-rs", False),
)


def dir_size_bytes(path: Path) -> int:
    """Safely sum file sizes under `path` without following symlinks."""
    p = Path(path)
    if p.is_file():
        try:
            return p.stat().st_size
        except OSError:
            return 0
    if not p.is_dir():
        return 0
    total = 0
    for root, _dirs, files in os.walk(p, followlinks=False):
        for fn in files:
            fp = Path(root) / fn
            try:
                if not fp.is_symlink():
                    total += fp.stat().st_size
            except OSError:
                pass
    return total


def scan_storage_components(game_root: Path | None = None) -> dict:
    """Measure disk usage of installed tools in `TOOLS_DIR` and removable OpenZenless caches."""
    groot = Path(game_root) if game_root else cfg.GAME_ROOT
    components: list[dict] = []
    tools_total = 0
    for cid, label, subdir, reinstallable in _COMPONENT_SPECS:
        tpath = cfg.TOOLS_DIR / subdir
        exists = tpath.exists()
        sz = dir_size_bytes(tpath) if exists else 0
        tools_total += sz
        components.append({
            "id": cid,
            "name": label,
            "path": str(tpath),
            "installed": exists,
            "size_bytes": sz,
            "can_remove": exists,
            "can_reinstall": reinstallable,
        })

    if cfg.GAMES_DIR.is_dir():
        for gdir in sorted(cfg.GAMES_DIR.iterdir()):
            if not gdir.is_dir():
                continue
            sz = dir_size_bytes(gdir)
            tools_total += sz
            components.append({
                "id": f"game:{gdir.name}",
                "name": f"Game Module: {gdir.name}",
                "path": str(gdir),
                "installed": True,
                "size_bytes": sz,
                "can_remove": True,
                "can_reinstall": False,
            })

    cache_specs: list[tuple[str, str, Path, bool, str]] = [
        ("audio_preview", "Audio Preview WAV Cache", cfg.CACHE_DIR / "audio_preview", True, "Temporary decoded .wav audio previews"),
        ("preview_2d", "2D Sprite & Texture Previews", cfg.CACHE_DIR / "preview_2d", True, "Cached thumbnail PNG previews"),
        ("portraits", "Character & W-Engine Portraits", cfg.CACHE_DIR / "portraits", True, "Downloaded avatar and icon thumbnails"),
        ("cdn_manifests", "HoYoverse CDN Manifests (Res.dat)", cfg.CACHE_DIR / "cdn_manifests", True, "Cached Sophon & Res.dat patch manifests"),
        ("crash_reports", "Local Crash & Error Logs", cfg.CRASH_REPORTS_DIR, True, "Saved local crash report markdown/json files"),
        ("oz_indexes", "Generated OZ Indexes & Audio Map", cfg.CACHE_DIR / "asset_map", True, "Rebuilt from prebuilt_index.zip or game files"),
    ]
    if cfg.is_cdn_workspace_root(groot):
        blks_dir = cfg.resolve_files_root(groot) / "Blocks"
        cache_specs.insert(
            0,
            ("cdn_blks", "On-Demand CDN Downloaded .blk Blocks", blks_dir, True, "Downloaded ZZZ containers (safe to re-pull on demand)"),
        )
    else:
        cache_specs.insert(
            0,
            ("cdn_blks", "Game Install Blocks (Protected)", cfg.resolve_files_root(groot) / "Blocks", False, "Local game install — never deleted by OpenZenless"),
        )

    caches: list[dict] = []
    cache_total = 0
    for bid, label, bpath, safe_clear, note in cache_specs:
        sz = dir_size_bytes(bpath) if bpath.exists() else 0
        if safe_clear:
            cache_total += sz
        caches.append({
            "id": bid,
            "name": label,
            "path": str(bpath),
            "size_bytes": sz,
            "safe_to_clear": safe_clear and sz > 0,
            "protected": not safe_clear,
            "note": note,
        })

    return {
        "components": components,
        "caches": caches,
        "tools_bytes": tools_total,
        "cache_bytes": cache_total,
        "total_bytes": tools_total + cache_total,
    }


def remove_component(comp_id: str) -> tuple[bool, str]:
    """Delete an installed portable tool folder or game module strictly inside `cfg.TOOLS_DIR` / `cfg.GAMES_DIR`."""
    if comp_id.startswith("game:"):
        gid = comp_id.split(":", 1)[1].strip()
        if not gid or "/" in gid or "\\" in gid or gid in (".", ".."):
            return False, f"Invalid game module ID: {comp_id}"
        target = (cfg.GAMES_DIR / gid).resolve()
        games_root = cfg.GAMES_DIR.resolve()
        if games_root not in target.parents:
            return False, "Refused: game module path resolves outside games directory"
        if not target.exists():
            return True, f"Game module {gid} is not installed."
        shutil.rmtree(target, ignore_errors=False)
        return True, f"Removed game module {gid}"
    match = next((s for s in _COMPONENT_SPECS if s[0] == comp_id), None)
    if match is None:
        return False, f"Unknown component: {comp_id}"
    target = (cfg.TOOLS_DIR / match[2]).resolve()
    tools_root = cfg.TOOLS_DIR.resolve()
    if tools_root not in target.parents:
        return False, "Refused: component path resolves outside tools directory"
    if not target.exists():
        return True, f"{match[1]} is not installed."
    shutil.rmtree(target, ignore_errors=False)
    return True, f"Removed {match[1]} ({target.name})"


def clear_cache_bucket(bucket_id: str, game_root: Path | None = None) -> tuple[bool, str]:
    """Clear a safe OpenZenless cache folder without touching user game installs."""
    groot = Path(game_root) if game_root else cfg.GAME_ROOT
    if bucket_id == "cdn_blks":
        if not cfg.is_cdn_workspace_root(groot):
            return False, "Refused: only On-Demand CDN workspaces can clear cached .blk blocks."
        blks_dir = (cfg.resolve_files_root(groot) / "Blocks").resolve()
        if blks_dir.is_dir():
            removed = 0
            for blk in blks_dir.rglob("*.blk"):
                try:
                    blk.unlink()
                    removed += 1
                except OSError:
                    pass
            return True, f"Removed {removed} cached On-Demand .blk file(s)"
        return True, "No cached CDN .blk blocks found."

    if bucket_id == "crash_reports":
        target = cfg.CRASH_REPORTS_DIR.resolve()
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=False)
        return True, "Cleared local crash & error logs."

    cache_subdirs = {
        "audio_preview": ("Audio Preview WAV Cache", "audio_preview"),
        "preview_2d": ("2D Sprite & Texture Previews", "preview_2d"),
        "portraits": ("Character & W-Engine Portraits", "portraits"),
        "cdn_manifests": ("HoYoverse CDN Manifests", "cdn_manifests"),
        "oz_indexes": ("Generated OZ Indexes & Audio Map", "asset_map"),
    }
    spec = cache_subdirs.get(bucket_id)
    if spec is None:
        return False, f"Unknown cache bucket: {bucket_id}"
    label, sub = spec
    target = (cfg.CACHE_DIR / sub).resolve()
    cache_root = cfg.CACHE_DIR.resolve()
    if cache_root not in target.parents:
        return False, "Refused: cache path resolves outside CACHE_DIR"
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=False)
    return True, f"Cleared {label}"
