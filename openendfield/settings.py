"""Isolated Arknights: Endfield settings, catalog paths, favorites & install auto-detection."""
from __future__ import annotations

import json
import os
from pathlib import Path

from openzenless import config as cfg

ENDFIELD_CACHE_DIR = cfg.CACHE_DIR / "endfield"
ENDFIELD_SETTINGS_PATH = ENDFIELD_CACHE_DIR / "endfield_settings.json"
ENDFIELD_CATALOG_PATH = ENDFIELD_CACHE_DIR / "endfield_catalog.json"
ENDFIELD_ICON_CACHE_DIR = ENDFIELD_CACHE_DIR / "icons"
ENDFIELD_FAVS_PATH = ENDFIELD_CACHE_DIR / "endfield_favorites.json"


def _atomic_write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _default_settings() -> dict:
    return {
        "source_mode": "local",
        "game_root": "",
        "export_dir": str(Path.home() / "OpenGacha_Output" / "Endfield"),
        "cdn_platform": "android",
        "cdn_region": "os",
        "cdn_profile": "core",
    }


def resolve_endfield_files_root(game_root: Path) -> Path:
    for cand in (
        game_root / "Endfield_Data" / "StreamingAssets",
        game_root / "com.gryphline.endfieldg" / "files",
        game_root / "com.hypergryph.endfield" / "files",
        game_root,
    ):
        if (cand / "VFS").is_dir():
            return cand
    return game_root


def _is_valid_endfield_root(path: Path) -> bool:
    try:
        if not path.is_dir():
            return False
        resolved = resolve_endfield_files_root(path)
        return (resolved / "VFS").is_dir()
    except OSError:
        return False


def scan_existing_endfield_installs() -> list[Path]:
    """Discover local Arknights: Endfield installs across Windows Registry, env, and common paths."""
    found: list[Path] = []
    seen: set[str] = set()

    def _add(cand: Path | None) -> None:
        if cand is None:
            return
        try:
            key = str(cand.resolve()).lower() if cand.exists() else str(cand).lower()
        except OSError:
            key = str(cand).lower()
        if key in seen:
            return
        if _is_valid_endfield_root(cand):
            seen.add(key)
            found.append(cand)

    env_root = cfg.env_path("ENDFIELD_GAME_ROOT")
    if env_root is not None:
        _add(env_root)

    if cfg.is_windows():
        try:
            import winreg

            reg_roots = (
                (winreg.HKEY_CURRENT_USER, r"Software\GRYPHLINE"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"Software\Hypergryph"),
            )
            for hive, subkey in reg_roots:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        idx = 0
                        while True:
                            try:
                                child_name = winreg.EnumKey(key, idx)
                                idx += 1
                            except OSError:
                                break
                            if "endfield" not in child_name.lower() and "gryph" not in subkey.lower() and "hypergryph" not in subkey.lower():
                                continue
                            try:
                                with winreg.OpenKey(key, child_name) as ck:
                                    for val_name in ("InstallLocation", "GameInstallPath", "InstallPath", "Path"):
                                        try:
                                            val, _ = winreg.QueryValueEx(ck, val_name)
                                            if isinstance(val, str) and val.strip():
                                                _add(Path(val.strip().strip('"')))
                                        except OSError:
                                            continue
                            except OSError:
                                continue
                except OSError:
                    continue
        except Exception:
            pass

        for drive in ("C", "D", "E", "F", "G"):
            for rel in (
                r"Program Files\GRYPHLINE\games\EndField Game",
                r"Program Files\GRYPHLINE\Arknights Endfield",
                r"GRYPHLINE\games\EndField Game",
                r"Games\Arknights Endfield",
                r"Games\Endfield",
                r"Endfield",
            ):
                _add(Path(f"{drive}:\\{rel}"))
    else:
        for cand in (
            Path("/mnt/extra/Endfield_Android_1.7.2"),
            Path("/mnt/extra/Endfield"),
            Path.home() / "Games" / "Endfield",
            Path.home() / "Games" / "Arknights Endfield",
            Path.home() / "Endfield",
            Path.home() / "OpenGacha_Endfield_CDN",
        ):
            _add(cand)
        extra = Path("/mnt/extra")
        if extra.is_dir():
            try:
                for child in sorted(extra.iterdir()):
                    if "endfield" in child.name.lower():
                        _add(child)
            except OSError:
                pass

    return found


def auto_detect_endfield_game_root() -> Path | None:
    hits = scan_existing_endfield_installs()
    return hits[0] if hits else None


def load_endfield_settings(settings_path: Path | None = None) -> dict:
    base = _default_settings()
    sp = Path(settings_path) if settings_path is not None else ENDFIELD_SETTINGS_PATH
    try:
        if sp.is_file():
            doc = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                base.update(doc)
    except Exception:
        pass
    if not base.get("game_root"):
        detected = auto_detect_endfield_game_root()
        if detected is not None:
            base["game_root"] = str(detected)
    return base


def save_endfield_settings(settings: dict, settings_path: Path | None = None) -> None:
    sp = Path(settings_path) if settings_path is not None else ENDFIELD_SETTINGS_PATH
    _atomic_write_json(sp, dict(settings))


def load_endfield_favorites(favs_path: Path | None = None) -> set[str]:
    fp = Path(favs_path) if favs_path is not None else ENDFIELD_FAVS_PATH
    try:
        if fp.is_file():
            doc = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(doc, list):
                return {str(x) for x in doc}
    except Exception:
        pass
    return set()


def save_endfield_favorites(favs: set[str], favs_path: Path | None = None) -> None:
    fp = Path(favs_path) if favs_path is not None else ENDFIELD_FAVS_PATH
    _atomic_write_json(fp, sorted(favs))


def load_endfield_catalog(catalog_path: Path | None = None) -> dict | None:
    cp = Path(catalog_path) if catalog_path is not None else ENDFIELD_CATALOG_PATH
    try:
        if cp.is_file():
            doc = json.loads(cp.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict) and isinstance(doc.get("entries"), list):
                return doc
    except Exception:
        pass
    return None
