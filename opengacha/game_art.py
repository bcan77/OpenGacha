"""Extensible game icon & wordmark logo resolver with HoYoPlay fallback and Endfield geometric emblem."""
from __future__ import annotations

import io
import json
import threading
import urllib.request
from pathlib import Path
from typing import Callable

from openzenless import config as cfg
from .registry import GameDescriptor, game_install_dir
from .theme import load_cropped_pixmap

_HOYOPLAY_GAMES_URL = (
    "https://sg-hyp-api.hoyoverse.com/hyp/hyp-connect/api/getGames"
    "?launcher_id=VYTpXlbWo8&language=en-us"
)
_FETCH_LOCK = threading.Lock()
_INFLIGHT: set[str] = set()
_FAILED: set[str] = set()


def _game_art_cache_dir() -> Path:
    return cfg.CACHE_DIR / "game_art"


def _resolve_art_path(game: GameDescriptor, explicit: str, suffix: str) -> Path | None:
    """Resolve explicit path, bundled `assets/games/<id>_<suffix>.png`, or cached HoYoPlay PNG."""
    raw = str(explicit or "").strip()
    if raw:
        p = Path(raw)
        if p.is_absolute():
            if p.is_file():
                return p
        else:
            for base in (cfg.APP_DIR, game_install_dir(game.id)):
                cand = base / p
                if cand.is_file():
                    return cand

    gid = str(game.id or "").strip().lower()
    if gid:
        for base in (cfg.GAMES_ASSETS_DIR, _game_art_cache_dir()):
            cand = base / f"{gid}_{suffix}.png"
            if cand.is_file():
                return cand
    return None


def resolve_game_icon_path(game: GameDescriptor) -> Path | None:
    """Return local path to the square game icon PNG if available."""
    return _resolve_art_path(game, game.icon_path, "icon")


def resolve_game_logo_path(game: GameDescriptor) -> Path | None:
    """Return local path to the horizontal game wordmark logo PNG if available."""
    return _resolve_art_path(game, game.logo_path, "logo")


def _download_bytes(url: str, timeout: float = 12.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": cfg.http_user_agent()})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _save_resized_png(raw: bytes, dst: Path, *, max_dim: int = 128, trim_alpha: bool = False) -> None:
    from PIL import Image

    with Image.open(io.BytesIO(raw)) as im:
        rgba = im.convert("RGBA")
        if trim_alpha:
            bbox = rgba.getbbox()
            if bbox:
                rgba = rgba.crop(bbox)
            pad = 4
            canvas = Image.new("RGBA", (rgba.width + pad * 2, rgba.height + pad * 2), (0, 0, 0, 0))
            canvas.paste(rgba, (pad, pad), rgba)
            rgba = canvas
        if rgba.width > max_dim or rgba.height > max_dim:
            rgba.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f".{dst.name}.tmp")
        rgba.save(tmp, format="PNG", optimize=True)
        tmp.replace(dst)


def fetch_hoyoplay_game_art_async(
    game: GameDescriptor,
    on_ready: Callable[[str], None] | None = None,
) -> None:
    """Lazily fetch icon & wordmark logo from HoYoPlay public API when missing locally."""
    biz = str(game.hyp_biz or "").strip()
    gid = str(game.id or "").strip().lower()
    if not biz or not gid:
        return

    need_icon = resolve_game_icon_path(game) is None
    need_logo = resolve_game_logo_path(game) is None
    if not (need_icon or need_logo):
        return

    with _FETCH_LOCK:
        if gid in _INFLIGHT or gid in _FAILED:
            return
        _INFLIGHT.add(gid)

    def _worker() -> None:
        updated = False
        try:
            raw_json = _download_bytes(_HOYOPLAY_GAMES_URL, timeout=10.0)
            doc = json.loads(raw_json.decode("utf-8", errors="replace"))
            games = ((doc.get("data") or {}).get("games")) or []
            entry = next((g for g in games if str(g.get("biz") or "").strip() == biz), None)
            if isinstance(entry, dict):
                disp = entry.get("display") or {}
                cache_dir = _game_art_cache_dir()
                if need_icon:
                    icon_url = str(((disp.get("icon") or {}).get("url")) or "").strip()
                    if icon_url:
                        _save_resized_png(
                            _download_bytes(icon_url),
                            cache_dir / f"{gid}_icon.png",
                            max_dim=128,
                            trim_alpha=False,
                        )
                        updated = True
                if need_logo:
                    logo_url = str(((disp.get("logo") or {}).get("url")) or "").strip()
                    if logo_url:
                        _save_resized_png(
                            _download_bytes(logo_url),
                            cache_dir / f"{gid}_logo.png",
                            max_dim=260,
                            trim_alpha=True,
                        )
                        updated = True
            if not updated:
                with _FETCH_LOCK:
                    _FAILED.add(gid)
        except Exception:
            with _FETCH_LOCK:
                _FAILED.add(gid)
        finally:
            with _FETCH_LOCK:
                _INFLIGHT.discard(gid)
        if updated and callable(on_ready):
            try:
                on_ready(gid)
            except Exception:
                pass

    threading.Thread(target=_worker, name=f"og-game-art-{gid}", daemon=True).start()


def render_fallback_game_emblem(
    game_id: str,
    accent_hex: str = "#f5d800",
    size: int = 56,
):
    """Render an angular Endfield geometric crest via pure QPainter (no raw text box)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF

    sz = max(16, int(size))
    pix = QPixmap(sz, sz)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)

    accent = QColor(accent_hex)
    if not accent.isValid():
        accent = QColor("#f5d800")

    cut = max(4.0, sz * 0.18)
    outer = QPolygonF([
        QPointF(1.0, 1.0),
        QPointF(sz - 1.0, 1.0),
        QPointF(sz - 1.0, sz - 1.0 - cut),
        QPointF(sz - 1.0 - cut, sz - 1.0),
        QPointF(1.0, sz - 1.0),
    ])
    p.setBrush(QColor("#141417"))
    p.setPen(QPen(QColor("#3f3f48"), 1.0))
    p.drawPolygon(outer)

    # Diagonal industrial stripe accent in top-left corner
    p.setPen(Qt.NoPen)
    p.setBrush(accent)
    p.drawPolygon(QPolygonF([
        QPointF(1.0, 1.0),
        QPointF(sz * 0.34, 1.0),
        QPointF(1.0, sz * 0.34),
    ]))

    # Inner diamond reticle + subtle axis ticks
    cx, cy = sz * 0.5, sz * 0.52
    r = sz * 0.24
    diamond = QPolygonF([
        QPointF(cx, cy - r),
        QPointF(cx + r, cy),
        QPointF(cx, cy + r),
        QPointF(cx - r, cy),
    ])
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(accent, max(1.4, sz * 0.04)))
    p.drawPolygon(diamond)

    # Core glyph mark derived cleanly from game_id hash parity
    inner_r = r * 0.38
    p.setBrush(QColor("#f2f2ee"))
    p.setPen(Qt.NoPen)
    if (sum(ord(ch) for ch in str(game_id)) % 2) == 0:
        p.drawPolygon(QPolygonF([
            QPointF(cx - inner_r, cy - inner_r),
            QPointF(cx + inner_r, cy - inner_r),
            QPointF(cx - inner_r, cy + inner_r),
            QPointF(cx + inner_r, cy + inner_r),
        ]))
    else:
        p.drawPolygon(QPolygonF([
            QPointF(cx, cy - inner_r),
            QPointF(cx + inner_r, cy),
            QPointF(cx, cy + inner_r),
            QPointF(cx - inner_r, cy),
        ]))

    # Horizontal crosshair ticks
    p.setPen(QPen(QColor("#5e5e68"), 1.0))
    tick = max(2.5, sz * 0.08)
    p.drawLine(QPointF(cx - r - tick - 1, cy), QPointF(cx - r - 1, cy))
    p.drawLine(QPointF(cx + r + 1, cy), QPointF(cx + r + tick + 1, cy))
    p.end()
    return pix


def load_game_icon_pixmap(game: GameDescriptor | None, size: int = 52):
    """Load the game's square icon PNG scaled crisply, or fall back to a geometric emblem."""
    if game is None:
        return render_fallback_game_emblem("og", size=size)
    path = resolve_game_icon_path(game)
    if path is not None:
        pix = load_cropped_pixmap(path, max_height=size, max_width=size, trim_transparent=False)
        if not pix.isNull():
            from PySide6.QtCore import Qt

            if pix.width() != size or pix.height() != size:
                pix = pix.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                if pix.width() > size or pix.height() > size:
                    x = max(0, (pix.width() - size) // 2)
                    y = max(0, (pix.height() - size) // 2)
                    pix = pix.copy(x, y, size, size)
            return pix
    return render_fallback_game_emblem(game.id, game.accent_color, size=size)


def load_game_logo_pixmap(
    game: GameDescriptor | None,
    *,
    max_height: int = 56,
    max_width: int = 240,
):
    """Load the game's horizontal wordmark logo PNG scaled cleanly (empty QPixmap if absent)."""
    from PySide6.QtGui import QPixmap

    if game is None:
        return QPixmap()
    path = resolve_game_logo_path(game)
    if path is None:
        return QPixmap()
    return load_cropped_pixmap(
        path,
        max_height=max_height,
        max_width=max_width,
        trim_transparent=True,
    )
