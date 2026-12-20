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


def get_hsr_game_root(settings: dict | None = None) -> Path | None:
    st = settings if settings is not None else load_hsr_settings()
    raw = str(st.get("game_root") or "").strip()
    if raw:
        p = Path(raw)
        if p.is_dir():
            return p
    return None


def get_hsr_active_source_root(settings: dict | None = None) -> Path | None:
    st = settings if settings is not None else load_hsr_settings()
    if st.get("source_mode") == "cdn":
        ws = Path(str(st.get("cdn_workspace") or default_cdn_workspace()))
        return ws if ws.is_dir() else None
    return get_hsr_game_root(st)
