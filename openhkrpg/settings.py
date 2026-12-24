"""Isolated Honkai: Star Rail settings storage (`~/.config/opengacha/games/hsr.json`).

Kept completely separate from Zenless Zone Zero (`openzenless.config`) so each game
module can evolve independently with its own paths, source mode, and CDN options.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from openzenless import config as _base_cfg

HSR_SETTINGS_PATH = _base_cfg.CONFIG_DIR / "games" / "hsr.json"

DEFAULT_HSR_SETTINGS: dict = {
    "game_root": "",
    "export_dir": "",
    "source_mode": "local",  # "local" | "cdn"
    "cdn_region": "global",  # "global" | "cn"
    "cdn_voice_lang": "en-us",  # "en-us" | "ja-jp" | "zh-cn" | "ko-kr"
    "cdn_workspace": "",
    "auto_cdn_pull": False,
}


def default_export_dir() -> Path:
    return Path.home() / "OpenGacha_Output" / "HSR"


def default_cdn_workspace() -> Path:
    return Path.home() / "OpenGacha_HSR_CDN"


def load_hsr_settings() -> dict:
    data = dict(DEFAULT_HSR_SETTINGS)
    try:
        if HSR_SETTINGS_PATH.is_file():
            raw = json.loads(HSR_SETTINGS_PATH.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                data.update(raw)
    except Exception:
        pass
    if not data.get("export_dir"):
        data["export_dir"] = str(default_export_dir())
    if not data.get("cdn_workspace"):
        data["cdn_workspace"] = str(default_cdn_workspace())
    return data


def save_hsr_settings(data: dict) -> Path:
    merged = dict(DEFAULT_HSR_SETTINGS)
    merged.update(data or {})
    HSR_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = HSR_SETTINGS_PATH.with_name(f".{HSR_SETTINGS_PATH.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        os.replace(tmp, HSR_SETTINGS_PATH)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return HSR_SETTINGS_PATH


def get_hsr_export_dir(settings: dict | None = None) -> Path:
    st = settings if settings is not None else load_hsr_settings()
    raw = str(st.get("export_dir") or "").strip()
    return Path(raw) if raw else default_export_dir()


def is_valid_hsr_game_root(path: Path) -> bool:
    """Return True when `path` looks like a Honkai: Star Rail PC/Android/CDN directory."""
    try:
        p = Path(path)
        if not p.is_dir():
            return False
    except OSError:
        return False
    for rel in (
        ("StarRail_Data", "StreamingAssets", "Asb"),
        ("StarRail_Data", "StreamingAssets", "Audio"),
        ("com.HoYoverse.hkrpgoversea", "files", "Asb"),
        ("com.miHoYo.hkrpg", "files", "Asb"),
        ("Asb", "Windows"),
    ):
        if p.joinpath(*rel).is_dir():
            return True
    if (p / "StarRail.exe").is_file():
        return True
    try:
        if any(p.glob("*.block")):
            return True
    except OSError:
        pass
    return False


def _probe_windows_hsr_registry() -> list[Path]:
    """Query Windows registry for HoYoPlay / Cognosphere Honkai: Star Rail install paths."""
    found: list[Path] = []
    if not _base_cfg.is_windows():
        return found
    try:
        import winreg

        for root_hive, subkey in (
            (winreg.HKEY_CURRENT_USER, r"Software\Cognosphere\HYP"),
            (winreg.HKEY_CURRENT_USER, r"Software\Cognosphere\Star Rail"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        ):
            try:
                with winreg.OpenKey(root_hive, subkey) as k:
                    n_sub = winreg.QueryInfoKey(k)[0]
                    for idx in range(min(n_sub, 250)):
                        try:
                            sname = winreg.EnumKey(k, idx)
                            with winreg.OpenKey(k, sname) as sk:
                                for val_name in ("InstallPath", "InstallLocation", "GameInstallPath"):
                                    try:
                                        val, _ = winreg.QueryValueEx(sk, val_name)
                                        if isinstance(val, str) and val.strip():
                                            cand = Path(val.strip().strip('"'))
                                            sig = f"{sname} {cand}".lower()
                                            if any(tok in sig for tok in ("star rail", "starrail", "hkrpg")):
                                                found.append(cand)
                                    except OSError:
                                        continue
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    return found


def scan_existing_hsr_installs() -> list[Path]:
    """Probe common Windows/macOS/Linux locations for existing Honkai: Star Rail installs."""
    home = Path.home()
    cands: list[Path] = [
        default_cdn_workspace(),
        home / "OpenGacha_HSR_PC",
        home / "Star Rail Games",
        home / "Downloads" / "Star Rail Games",
    ]
    if _base_cfg.is_windows():
        cands.extend(_probe_windows_hsr_registry())
        for drv in ("C:", "D:", "E:", "F:", "G:", "H:"):
            base = Path(f"{drv}/")
            if not base.exists():
                continue
            cands.extend([
                base / "HoYoPlay" / "games" / "Star Rail Games",
                base / "Program Files" / "HoYoPlay" / "games" / "Star Rail Games",
                base / "Program Files (x86)" / "HoYoPlay" / "games" / "Star Rail Games",
                base / "Program Files" / "Star Rail" / "Games",
                base / "Program Files" / "Star Rail",
                base / "Program Files" / "Epic Games" / "HonkaiStarRail" / "Games",
                base / "Program Files" / "Epic Games" / "HonkaiStarRail",
                base / "Games" / "Star Rail Games",
                base / "Games" / "Star Rail",
                base / "Star Rail Games",
                base / "Star Rail",
            ])
    elif _base_cfg.is_macos():
        cands.extend([
            home / "Games" / "Star Rail Games",
            home / "Applications" / "Star Rail Games",
        ])
    else:
        cands.extend([
            home / "Games" / "honkai-railway-launcher",
            home / "Games" / "Star Rail Games",
            home / ".local" / "share" / "honkai-railway-launcher" / "game",
            home / ".wine" / "drive_c" / "Program Files" / "HoYoPlay" / "games" / "Star Rail Games",
        ])

    found: list[Path] = []
    seen: set[Path] = set()
    for p in cands:
        try:
            rp = p.resolve()
        except Exception:
            rp = p
        if rp in seen:
            continue
        if is_valid_hsr_game_root(p):
            seen.add(rp)
            found.append(p)
    return found


def auto_detect_hsr_game_root() -> Path | None:
    """Return the first detected local Honkai: Star Rail install directory, if any."""
    hits = scan_existing_hsr_installs()
    return hits[0] if hits else None


def get_hsr_game_root(settings: dict | None = None) -> Path | None:
    st = settings if settings is not None else load_hsr_settings()
    raw = str(st.get("game_root") or "").strip()
    if raw:
        p = Path(raw)
        if p.is_dir():
            return p
    env_root = _base_cfg.env_path("HSR_GAME_ROOT")
    if env_root is not None and env_root.is_dir():
        return env_root
    return None


def get_hsr_active_source_root(settings: dict | None = None) -> Path | None:
    st = settings if settings is not None else load_hsr_settings()
    if st.get("source_mode") == "cdn":
        ws = Path(str(st.get("cdn_workspace") or default_cdn_workspace()))
        return ws if ws.is_dir() else None
    return get_hsr_game_root(st)
