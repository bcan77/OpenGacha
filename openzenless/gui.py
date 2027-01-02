"""PySide6 OpenIV-style Zenless Zone Zero studio GUI for OpenGacha."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from opengacha import game_art
from opengacha.registry import get_registry
from opengacha.theme import (
    BoundedPixmapCache,
    ENDFIELD_QSS,
    build_endfield_kit,
    configure_low_ram_qt,
    load_cropped_pixmap,
)
from . import __version__, audio_map, catalog, cdn_downloader, config as cfg, diagnostics, diff, error_reporting, portraits, rust_bridge, telemetry, updater, vfx
from .task_queue import TaskQueueEngine, _parse_progress_hint
from .adb_import import (
    adb_connect_wireless,
    detect_remote_files_dir,
    detect_zzz_package,
    find_adb,
    list_adb_devices,
    pull_from_phone,
)
from .cdn_downloader import (
    DOWNLOAD_PROFILES,
    REGIONS,
    VOICE_LANGS,
)
from .containers import detect_magic, format_hex_dump, human_size, parse_akpk, parse_bnk, scan_blk_json
from .exporters import (
    cancel_active_exports,
    collect_entry_required_blks,
    collect_map_required_blks,
    decode_single_bnk_wem_to_wav,
    decode_single_pck_wem_to_wav,
    export_audio_entries,
    export_audio_pck,
    export_blk_asset_types,
    export_character_animations_only,
    export_character_effects,
    export_character_family,
    export_character_full,
    export_data_pack,
    export_entity_animations_only,
    export_entity_full,
    export_fonts,
    export_full_game,
    export_game_shaders,
    export_map_lights,
    export_scene_effects,
    export_scene_map,
    export_spine_rig,
    export_texture_section,
    export_ui_sprite_group,
    export_vfx_prefab,
    reset_export_cancel,
    scan_audio_groups,
)
from .indexer import (
    build_asset_map,
    ensure_prebuilt_index_loaded,
    has_asset_map,
    invalidate_index_cache,
    load_character_index,
    load_character_names,
    load_curated_map_index,
    load_oz_character_index,
    load_oz_entities_index,
    load_oz_map_index,
    load_oz_media_index,
    load_stage_index,
    load_texture_sections,
    load_wwise_mapper,
    validate_and_repair_indexes,
)
from .tools import (
    ensure_adb,
    ensure_blender,
    ensure_dotnet,
    ensure_extractor_tools,
    ensure_vgmstream,
    ensure_wine,
    get_environment_status,
)
try:
    from .viewer3d import NativeViewerWidget
    _VIEWER_IMPORT_ERR = ""
except Exception as _viewer_exc:
    NativeViewerWidget = None  # type: ignore
    _VIEWER_IMPORT_ERR = str(_viewer_exc)


def inspect_blk_sources(game_root: Path | None, blocks: list[str]) -> tuple[int, int, int]:
    """Count how many unique `.blk` references exist under `game_root` and sum their bytes."""
    uniq: list[str] = []
    seen: set[str] = set()
    for b in blocks:
        bn = Path(str(b).replace("\\", "/")).name
        if bn and bn.lower() not in seen:
            seen.add(bn.lower())
            uniq.append(b)
    if not uniq:
        return 0, 0, 0
    blk_map: dict[str, Path] = {}
    try:
        _, ordered, _ = cfg.collect_ordered_blks_with_prio(game_root, use_cache=True)
        for p in ordered:
            kl = p.name.lower()
            if kl not in blk_map:
                blk_map[kl] = p
    except Exception:
        blk_map = {}
    found = 0
    total_bytes = 0
    for b in uniq:
        bn = Path(str(b).replace("\\", "/")).name.lower()
        rp = blk_map.get(bn)
        if rp is None or not rp.is_file():
            rp = cfg.resolve_blk_path(game_root, b)
        if rp is not None and rp.is_file():
            found += 1
            try:
                total_bytes += rp.stat().st_size
            except OSError:
                pass
    return found, len(uniq), total_bytes


CATEGORY_ACCENTS: dict[str, str] = {
    "characters": "#f59e0b",
    "bangboo": "#fb923c",
    "monsters": "#ef4444",
    "npcs": "#22c55e",
    "weapons": "#a855f7",
    "factory": "#fb923c",
    "interactives": "#06b6d4",
    "props": "#fbbf24",
    "maps": "#38bdf8",
    "stages": "#38bdf8",
    "vfx": "#c084fc",
    "effects": "#c084fc",
    "media2d": "#e879f9",
    "ui": "#e879f9",
    "spine": "#f472b6",
    "audio": "#2dd4bf",
    "textmap": "#f5d800",
    "story": "#f5d800",
    "tables": "#a1a1aa",
    "fonts": "#8f8f99",
    "other": "#8f8f99",
}


def resolve_vector_icon_kind(cat: str, subkind: str = "", kind_key: str = "") -> str:
    """Return the normalized vector glyph identifier for a catalog item or category."""
    c = str(cat or "").strip().lower()
    sk = str(subkind or "").strip().lower()
    kk = str(kind_key or "").strip().lower()
    if c in ("maps", "stages"):
        return "maps"
    if c == "characters":
        return "characters"
    if c == "bangboo":
        return "bangboo"
    if c == "monsters":
        return "monsters"
    if c == "npcs":
        return "npcs"
    if c == "weapons":
        return "wengine" if kk == "wengine" else "weapons"
    if c == "factory":
        return "factory"
    if c == "interactives":
        return "interactives"
    if c == "props":
        return "props"
    if c in ("vfx", "effects"):
        return "vfx"
    if c in ("media2d", "ui"):
        return "spine" if sk == "spine" else "media2d"
    if c == "spine":
        return "spine"
    if c == "audio":
        return "voice" if sk == "voice_line" else "audio"
    if c in ("textmap", "story"):
        return "textmap"
    if c in ("fonts", "tables", "other"):
        return "fonts"
    if c == "multi":
        return "multi"
    return "default"


def render_vector_icon_pixmap(kind: str, size: int, accent: str = "#38bdf8", *, badge: bool = True):
    """Render a crisp vector category/item icon onto a transparent QPixmap."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

    sz = max(12, int(size))
    out = QPixmap(sz, sz)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)

    bg_c = QColor(accent)
    if not bg_c.isValid():
        bg_c = QColor("#38bdf8")

    if badge:
        backing = QColor("#141417")
        p.setPen(Qt.NoPen)
        p.setBrush(backing)
        p.drawEllipse(QRectF(1.5, 1.5, sz - 3.0, sz - 3.0))

        tint = QColor(bg_c)
        tint.setAlpha(34)
        ring_pen = QPen(bg_c, 1.75)
        p.setPen(ring_pen)
        p.setBrush(tint)
        p.drawEllipse(QRectF(1.5, 1.5, sz - 3.0, sz - 3.0))

        pad = sz * 0.22
        inner = sz * 0.56
        stroke_col = bg_c.lighter(135)
    else:
        pad = sz * 0.10
        inner = sz * 0.80
        stroke_col = bg_c.lighter(120)

    p.save()
    p.translate(pad, pad)
    p.scale(inner / 24.0, inner / 24.0)
    pen = QPen(stroke_col, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    if kind == "maps":
        poly = QPolygonF([
            QPointF(2.5, 6.2), QPointF(8.8, 3.2), QPointF(15.2, 6.2), QPointF(21.5, 3.2),
            QPointF(21.5, 17.8), QPointF(15.2, 20.8), QPointF(8.8, 17.8), QPointF(2.5, 20.8),
        ])
        fill_c = QColor(stroke_col)
        fill_c.setAlpha(28)
        p.setBrush(fill_c)
        p.drawPolygon(poly)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(8.8, 3.2), QPointF(8.8, 17.8))
        p.drawLine(QPointF(15.2, 6.2), QPointF(15.2, 20.8))
    elif kind == "characters":
        p.drawEllipse(QPointF(12.0, 8.0), 3.8, 3.8)
        sh = QPainterPath()
        sh.moveTo(4.5, 20.5)
        sh.quadTo(12.0, 13.0, 19.5, 20.5)
        p.drawPath(sh)
    elif kind == "bangboo":
        p.drawRoundedRect(QRectF(7.0, 2.5, 3.2, 6.6), 1.6, 1.6)
        p.drawRoundedRect(QRectF(13.8, 2.5, 3.2, 6.6), 1.6, 1.6)
        p.drawRoundedRect(QRectF(4.8, 8.8, 14.4, 12.2), 5.4, 5.4)
        p.setBrush(stroke_col)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(9.5, 14.6), 1.25, 1.25)
        p.drawEllipse(QPointF(14.5, 14.6), 1.25, 1.25)
    elif kind == "monsters":
        crest = QPolygonF([
            QPointF(12.0, 2.5), QPointF(20.0, 6.4), QPointF(18.2, 15.6),
            QPointF(12.0, 21.4), QPointF(5.8, 15.6), QPointF(4.0, 6.4),
        ])
        p.drawPolygon(crest)
        p.drawLine(QPointF(7.6, 10.2), QPointF(10.6, 12.0))
        p.drawLine(QPointF(16.4, 10.2), QPointF(13.4, 12.0))
        p.drawLine(QPointF(9.2, 16.4), QPointF(14.8, 16.4))
    elif kind == "npcs":
        p.drawEllipse(QPointF(9.2, 8.2), 3.3, 3.3)
        main_sh = QPainterPath()
        main_sh.moveTo(3.0, 20.2)
        main_sh.quadTo(9.2, 13.4, 15.4, 20.2)
        p.drawPath(main_sh)
        arc_head = QPainterPath()
        arc_head.moveTo(15.6, 5.4)
        arc_head.quadTo(18.6, 7.6, 15.6, 10.2)
        p.drawPath(arc_head)
        sub_sh = QPainterPath()
        sub_sh.moveTo(17.2, 14.8)
        sub_sh.quadTo(20.6, 16.6, 21.0, 20.0)
        p.drawPath(sub_sh)
    elif kind == "wengine":
        p.drawEllipse(QPointF(12.0, 12.0), 8.2, 8.2)
        p.drawEllipse(QPointF(12.0, 12.0), 3.0, 3.0)
        p.drawLine(QPointF(4.0, 12.0), QPointF(8.8, 12.0))
        p.drawLine(QPointF(15.2, 12.0), QPointF(20.0, 12.0))
        p.drawLine(QPointF(12.0, 3.8), QPointF(12.0, 6.6))
        p.drawLine(QPointF(12.0, 17.4), QPointF(12.0, 20.2))
    elif kind == "weapons":
        blade = QPolygonF([
            QPointF(14.6, 17.2), QPointF(3.6, 6.2), QPointF(3.6, 3.6),
            QPointF(6.2, 3.6), QPointF(17.2, 14.6),
        ])
        p.drawPolygon(blade)
        p.drawLine(QPointF(12.4, 19.0), QPointF(19.0, 12.4))
        p.drawLine(QPointF(16.0, 16.0), QPointF(20.4, 20.4))
    elif kind == "props":
        cube = QPolygonF([
            QPointF(12.0, 2.5), QPointF(20.2, 7.2), QPointF(20.2, 16.8),
            QPointF(12.0, 21.5), QPointF(3.8, 16.8), QPointF(3.8, 7.2),
        ])
        p.drawPolygon(cube)
        p.drawLine(QPointF(12.0, 12.0), QPointF(3.8, 7.2))
        p.drawLine(QPointF(12.0, 12.0), QPointF(20.2, 7.2))
        p.drawLine(QPointF(12.0, 12.0), QPointF(12.0, 21.5))
    elif kind == "vfx":
        star = QPainterPath()
        star.moveTo(10.8, 3.0)
        star.quadTo(11.6, 10.8, 19.2, 11.8)
        star.quadTo(11.6, 12.8, 10.8, 20.8)
        star.quadTo(10.0, 12.8, 2.5, 11.8)
        star.quadTo(10.0, 10.8, 10.8, 3.0)
        p.drawPath(star)
        p.drawLine(QPointF(18.6, 3.0), QPointF(18.6, 7.4))
        p.drawLine(QPointF(16.4, 5.2), QPointF(20.8, 5.2))
    elif kind == "media2d":
        p.drawRoundedRect(QRectF(3.0, 4.0, 18.0, 16.0), 2.5, 2.5)
        p.drawEllipse(QPointF(8.6, 9.2), 1.6, 1.6)
        mtn = QPainterPath()
        mtn.moveTo(4.2, 17.8)
        mtn.lineTo(9.8, 12.2)
        mtn.lineTo(13.6, 15.8)
        mtn.lineTo(16.8, 13.0)
        mtn.lineTo(20.2, 17.4)
        p.drawPath(mtn)
    elif kind == "spine":
        p.drawLine(QPointF(7.2, 16.6), QPointF(10.6, 12.8))
        p.drawLine(QPointF(13.4, 10.2), QPointF(16.8, 7.0))
        p.drawLine(QPointF(13.4, 12.8), QPointF(16.8, 16.0))
        p.drawEllipse(QPointF(5.8, 18.0), 2.1, 2.1)
        p.drawEllipse(QPointF(12.0, 11.5), 2.1, 2.1)
        p.drawEllipse(QPointF(18.2, 5.6), 2.0, 2.0)
        p.drawEllipse(QPointF(18.2, 17.4), 1.9, 1.9)
    elif kind == "voice":
        p.drawRoundedRect(QRectF(9.0, 3.0, 6.0, 9.6), 3.0, 3.0)
        cradle = QPainterPath()
        cradle.moveTo(6.0, 10.6)
        cradle.arcTo(QRectF(6.0, 6.0, 12.0, 10.0), 180.0, 180.0)
        p.drawPath(cradle)
        p.drawLine(QPointF(12.0, 16.0), QPointF(12.0, 20.4))
        p.drawLine(QPointF(8.4, 20.4), QPointF(15.6, 20.4))
    elif kind == "audio":
        for bx, top_y, bot_y in (
            (4.0, 10.0, 14.0),
            (8.0, 6.2, 17.8),
            (12.0, 3.4, 20.6),
            (16.0, 7.0, 17.0),
            (20.0, 10.0, 14.0),
        ):
            p.drawLine(QPointF(bx, top_y), QPointF(bx, bot_y))
    elif kind == "textmap":
        bub = QPainterPath()
        bub.moveTo(5.5, 4.0)
        bub.lineTo(18.5, 4.0)
        bub.quadTo(21.0, 4.0, 21.0, 6.5)
        bub.lineTo(21.0, 14.5)
        bub.quadTo(21.0, 17.0, 18.5, 17.0)
        bub.lineTo(9.5, 17.0)
        bub.lineTo(5.2, 20.6)
        bub.lineTo(6.2, 17.0)
        bub.lineTo(5.5, 17.0)
        bub.quadTo(3.0, 17.0, 3.0, 14.5)
        bub.lineTo(3.0, 6.5)
        bub.quadTo(3.0, 4.0, 5.5, 4.0)
        p.drawPath(bub)
        p.drawLine(QPointF(7.0, 9.2), QPointF(17.0, 9.2))
        p.drawLine(QPointF(7.0, 12.8), QPointF(14.0, 12.8))
    elif kind == "fonts":
        doc = QPolygonF([
            QPointF(5.5, 2.5), QPointF(14.5, 2.5), QPointF(18.8, 6.8),
            QPointF(18.8, 21.5), QPointF(5.5, 21.5),
        ])
        p.drawPolygon(doc)
        p.drawLine(QPointF(14.2, 2.5), QPointF(14.2, 7.0))
        p.drawLine(QPointF(14.2, 7.0), QPointF(18.8, 7.0))
        p.drawLine(QPointF(8.6, 11.4), QPointF(15.6, 11.4))
        p.drawLine(QPointF(8.6, 14.8), QPointF(15.6, 14.8))
        p.drawLine(QPointF(8.6, 18.2), QPointF(13.2, 18.2))
    elif kind == "factory":
        # Industrial sawtooth-roof facility with smokestack.
        fac = QPolygonF([
            QPointF(3.0, 20.5), QPointF(3.0, 10.5), QPointF(8.5, 13.8),
            QPointF(8.5, 10.5), QPointF(14.0, 13.8), QPointF(14.0, 10.5),
            QPointF(17.2, 12.2), QPointF(17.2, 4.0), QPointF(21.0, 4.0),
            QPointF(21.0, 20.5),
        ])
        fill_c = QColor(stroke_col)
        fill_c.setAlpha(28)
        p.setBrush(fill_c)
        p.drawPolygon(fac)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(6.5, 17.0), QPointF(8.5, 17.0))
        p.drawLine(QPointF(12.0, 17.0), QPointF(14.0, 17.0))
    elif kind == "interactives":
        # Hexagonal mechanism housing with central node/bolt.
        hx = QPolygonF([
            QPointF(12.0, 2.8), QPointF(20.0, 7.4), QPointF(20.0, 16.6),
            QPointF(12.0, 21.2), QPointF(4.0, 16.6), QPointF(4.0, 7.4),
        ])
        fill_c = QColor(stroke_col)
        fill_c.setAlpha(24)
        p.setBrush(fill_c)
        p.drawPolygon(hx)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(12.0, 12.0), 3.6, 3.6)
        p.drawLine(QPointF(12.0, 6.0), QPointF(12.0, 8.4))
        p.drawLine(QPointF(12.0, 15.6), QPointF(12.0, 18.0))
    elif kind == "multi":
        top = QPolygonF([
            QPointF(12.0, 3.0), QPointF(20.5, 7.6), QPointF(12.0, 12.2), QPointF(3.5, 7.6),
        ])
        p.drawPolygon(top)
        p.drawLine(QPointF(3.5, 12.2), QPointF(12.0, 16.8))
        p.drawLine(QPointF(12.0, 16.8), QPointF(20.5, 12.2))
        p.drawLine(QPointF(3.5, 16.6), QPointF(12.0, 21.2))
        p.drawLine(QPointF(12.0, 21.2), QPointF(20.5, 16.6))
    else:
        outer = QPolygonF([
            QPointF(12.0, 2.8), QPointF(21.2, 12.0), QPointF(12.0, 21.2), QPointF(2.8, 12.0),
        ])
        inner_d = QPolygonF([
            QPointF(12.0, 7.6), QPointF(16.4, 12.0), QPointF(12.0, 16.4), QPointF(7.6, 12.0),
        ])
        p.drawPolygon(outer)
        p.drawPolygon(inner_d)

    p.restore()
    p.end()
    return out


def launch_gui(root_path: Path, *, skip_launcher: bool = False):
    if not skip_launcher and os.environ.get("_OG_BUILD_ONLY") != "1":
        from opengacha.launcher_gui import launch_opengacha_gui

        return launch_opengacha_gui(root_path)
    from PySide6.QtCore import QObject, QSize, Qt, QThread, QTimer, QUrl, Signal
    from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
        QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
        QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
        QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget,
        QStatusBar, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser,
        QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
    )
    from .ui_panels import build_ui_panel_classes
    (
        TelemetryConsentDialog,
        StorageManagerDialog,
        QuickJumpDialog,
        SpriteGalleryWidget,
        TextMapBrowserDialog,
    ) = build_ui_panel_classes()

    def _fit_to_screen(widget, pref_w: int, pref_h: int):
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            avail = scr.availableGeometry()
            w = min(pref_w, max(480, int(avail.width() * 0.94)), avail.width())
            h = min(pref_h, max(400, int(avail.height() * 0.92)), avail.height())
            widget.resize(w, h)
            widget.move(
                max(avail.left(), avail.left() + (avail.width() - w) // 2),
                max(avail.top(), avail.top() + (avail.height() - h) // 2),
            )
        else:
            widget.resize(pref_w, pref_h)

    _detached_threads: list[QThread] = []

    def _retire_thread(th: QThread | None, wait_ms: int = 5000):
        if th is None or not th.isRunning():
            return
        th.wait(wait_ms)
        if th.isRunning():
            try:
                th.setParent(None)
            except Exception:
                pass
            _detached_threads.append(th)
            th.finished.connect(lambda t=th: _detached_threads.remove(t) if t in _detached_threads else None)

    def _capture_handled_error(
        title: str,
        message: str,
        *,
        context: str = "runtime",
        details: str = "",
        wait_for_telemetry: bool = False,
    ) -> dict:
        return error_reporting.report_handled_error(
            title=title,
            message=message,
            context=context,
            details=details,
            wait_for_telemetry=wait_for_telemetry,
        )

    class _PortraitSignals(QObject):
        catalog_ready = Signal(object)
        image_ready = Signal(str, str)

    class _ErrorReportSignals(QObject):
        report_ready = Signal(dict)

    _ef_kit = build_endfield_kit()
    EndfieldHazardBar = _ef_kit["EndfieldHazardBar"]
    EndfieldSectionHeader = _ef_kit["EndfieldSectionHeader"]
    EndfieldChamferFrame = _ef_kit["EndfieldChamferFrame"]
    EndfieldActionButton = _ef_kit["EndfieldActionButton"]

    def _esc(val: object) -> str:
        return str(val or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def _make_circle_pixmap(pix: QPixmap, size: int, ring_color: str = "#f59e0b", fill_bg: str = "#141417") -> QPixmap:
        out = QPixmap(size, size)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        margin = 1.5
        rect_f = float(size) - 2.0 * margin
        clip_path = QPainterPath()
        clip_path.addEllipse(margin, margin, rect_f, rect_f)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(fill_bg))
        p.drawPath(clip_path)
        if not pix.isNull():
            scaled = pix.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            sx = max(0, (scaled.width() - size) // 2)
            sy = max(0, (scaled.height() - size) // 2)
            p.save()
            p.setClipPath(clip_path)
            p.drawPixmap(0, 0, scaled, sx, sy, size, size)
            p.restore()
        pen = p.pen()
        c = QColor(ring_color)
        pen.setColor(c if c.isValid() else QColor("#f59e0b"))
        pen.setWidthF(1.75)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(2, 2, size - 4, size - 4)
        p.end()
        return out

    def _badge_exported_pixmap(base: QPixmap) -> QPixmap:
        """Overlay a compact green checkmark circle onto an exported tree item's icon."""
        if base.isNull():
            return base
        out = QPixmap(base)
        sz = min(out.width(), out.height())
        badge_d = max(10, min(14, int(sz * 0.46)))
        bx = out.width() - badge_d - 1
        by = out.height() - badge_d - 1
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QColor("#09090b"))
        p.setBrush(QColor("#22c55e"))
        p.drawEllipse(bx, by, badge_d, badge_d)
        pen = p.pen()
        pen.setColor(QColor("#ffffff"))
        pen.setWidthF(max(1.4, badge_d * 0.16))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawLine(
            int(round(bx + badge_d * 0.26)), int(round(by + badge_d * 0.54)),
            int(round(bx + badge_d * 0.44)), int(round(by + badge_d * 0.72)),
        )
        p.drawLine(
            int(round(bx + badge_d * 0.44)), int(round(by + badge_d * 0.72)),
            int(round(bx + badge_d * 0.76)), int(round(by + badge_d * 0.30)),
        )
        p.end()
        return out

    DARK_QSS = ENDFIELD_QSS

    class BlkInspectWorker(QThread):
        finished_ok = Signal(str, list, str)
        failed = Signal(str)

        def __init__(self, blk_path: Path, game_id: str = "zzz"):
            super().__init__()
            self.blk_path = blk_path
            self.game_id = (game_id or "zzz").strip().lower() or "zzz"

        def run(self):
            try:
                _dir, rows, log_text = scan_blk_json(self.blk_path, game=self.game_id)
                self.finished_ok.emit(str(self.blk_path), rows, log_text)
            except Exception as exc:
                self.failed.emit(str(exc))

    class AssetConvertWorker(QThread):
        finished_ok = Signal(str, str)
        failed = Signal(str)

        def __init__(self, blk_path: Path, asset_type: str, asset_name: str, game_id: str = "zzz"):
            super().__init__()
            self.blk_path = blk_path
            self.asset_type = asset_type
            self.asset_name = asset_name
            self.game_id = (game_id or "zzz").strip().lower() or "zzz"

        def run(self):
            try:
                has_rust = (
                    self.asset_type in rust_bridge.RUST_NATIVE_CONVERT_TYPES
                    and rust_bridge.is_rust_accelerator_available()
                )
                if not (has_rust or (self.game_id == "zzz" and cfg.can_run_cli())):
                    self.failed.emit("opengacha-rs / AnimeStudio.CLI runtime is not available.")
                    return
                out_dir = cfg.CACHE_DIR / "blk_convert" / self.blk_path.stem / self.asset_type
                out_dir.mkdir(parents=True, exist_ok=True)
                for ext in (".png", ".tga", ".fbx", ".glb", ".obj", ".anim", ".ttf", ".otf", ".json", ".wav", ".ogg", ".txt", ".bytes"):
                    cand = list(out_dir.rglob(f"{self.asset_name}{ext}"))
                    if cand:
                        self.finished_ok.emit(str(cand[0]), "cached")
                        return

                proc_out = ""
                rc_val = -1
                if has_rust:
                    rust_logs: list[str] = []
                    rust_rc = rust_bridge.export_blks_fast(
                        [self.blk_path],
                        out_dir,
                        types=[self.asset_type],
                        export_mode="Convert",
                        name_filter=re.escape(self.asset_name),
                        group_assets="ByType",
                        game=self.game_id,
                        log_cb=rust_logs.append,
                    )
                    if rust_rc is not None:
                        rc_val = rust_rc
                        proc_out = "\n".join(rust_logs)

                files = [p for p in out_dir.rglob("*") if p.is_file() and self.asset_name.lower() in p.stem.lower()]
                if not files:
                    files = [p for p in out_dir.rglob("*") if p.is_file()]
                if not files and self.game_id == "zzz" and cfg.can_run_cli():
                    env = cfg.build_cli_env()
                    cmd = cfg.build_cli_cmd([
                        cfg.to_cli_path(self.blk_path),
                        cfg.to_cli_path(out_dir),
                        "--game", "ZZZ",
                        "--types", self.asset_type,
                        "--names", self.asset_name,
                        "--group_assets", "ByType",
                        "--export_type", "Convert",
                    ])
                    proc = subprocess.run(
                        cmd, cwd=cfg.CLI_DIR, env=env, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=180,
                        **cfg.subprocess_no_window_kwargs(),
                    )
                    rc_val = proc.returncode
                    proc_out = proc.stdout
                    files = [p for p in out_dir.rglob("*") if p.is_file() and self.asset_name.lower() in p.stem.lower()]
                    if not files:
                        files = [p for p in out_dir.rglob("*") if p.is_file()]
                if not files:
                    self.failed.emit(f"No converted output (rc={rc_val}):\n{proc_out[-800:]}")
                    return
                self.finished_ok.emit(str(files[0]), proc_out[-800:])
            except Exception as exc:
                self.failed.emit(str(exc))

    class BatchExportWorker(QThread):
        log_line = Signal(str)
        finished_rc = Signal(int)
        failed = Signal(str)

        def __init__(self, fn):
            super().__init__()
            self.fn = fn

        def run(self):
            try:
                rc = self.fn(lambda line: self.log_line.emit(line))
                self.finished_rc.emit(int(rc or 0))
            except Exception as exc:
                self.failed.emit(str(exc))

    class AssetMapWorker(QThread):
        progress = Signal(int, str)
        log_line = Signal(str)
        finished_ok = Signal(dict)
        failed = Signal(str)

        def __init__(self, game_root: Path):
            super().__init__()
            self.game_root = game_root
            self.cancel_event = threading.Event()

        def run(self):
            try:
                if not cfg.CLI_EXE.is_file():
                    ensure_extractor_tools(
                        log_cb=lambda line: self.log_line.emit(line),
                        progress_cb=lambda pct, msg: self.progress.emit(min(pct, 25), msg),
                    )
                manifest = build_asset_map(
                    self.game_root,
                    log_cb=lambda line: self.log_line.emit(line),
                    progress_cb=lambda pct, msg: self.progress.emit(pct, msg),
                    cancel_event=self.cancel_event,
                )
                self.finished_ok.emit(manifest)
            except Exception as exc:
                self.failed.emit(str(exc))

    class AssetMapDialog(QDialog):
        def __init__(self, game_root: Path, parent=None):
            super().__init__(parent)
            self.game_root = game_root
            self.setWindowTitle("OpenGacha — Building Asset Map")
            _fit_to_screen(self, 680, 420)
            lay = QVBoxLayout(self)
            lay.setSpacing(10)

            title = QLabel("Indexing Game Assets Before Opening Viewer")
            title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f5d800;")
            lay.addWidget(title)

            self.status_lbl = QLabel(f"Scanning {cfg.resolve_files_root(game_root)}...")
            self.status_lbl.setStyleSheet("color: #8f8f99;")
            self.status_lbl.setWordWrap(True)
            lay.addWidget(self.status_lbl)

            self.pbar = QProgressBar()
            self.pbar.setRange(0, 100)
            self.pbar.setValue(0)
            lay.addWidget(self.pbar)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 10))
            lay.addWidget(self.log_box, 1)

            btns = QHBoxLayout()
            self.btn_skip = QPushButton("Use Quick Index")
            self.btn_skip.setToolTip("Cancel full AnimeStudio scan and open immediately with quick section index")
            self.btn_skip.clicked.connect(self._use_quick_index)
            btns.addStretch()
            btns.addWidget(self.btn_skip)
            lay.addLayout(btns)

            self.worker = AssetMapWorker(game_root)
            self.worker.progress.connect(self._on_progress)
            self.worker.log_line.connect(self.log_box.appendPlainText)
            self.worker.finished_ok.connect(self._on_done)
            self.worker.failed.connect(self._on_failed)
            self.worker.start()

        def _use_quick_index(self):
            self.btn_skip.setEnabled(False)
            self.btn_skip.setText("Finishing Quick Index...")
            self.worker.cancel_event.set()

        def _on_progress(self, pct: int, msg: str):
            self.pbar.setValue(pct)
            self.status_lbl.setText(msg)

        def _on_done(self, _manifest: dict):
            self.pbar.setValue(100)
            self.status_lbl.setText("Asset Map complete! Opening OpenGacha...")
            QApplication.processEvents()
            self.accept()

        def _on_failed(self, msg: str):
            self.status_lbl.setText(f"Mapping warning: {msg}")
            self.log_box.appendPlainText(f"[ERROR] {msg}")
            self.btn_skip.setEnabled(True)
            self.btn_skip.setText("Continue Anyway")
            _capture_handled_error("Asset map failed", msg, context="asset_map")

        def reject(self):
            if self.worker.isRunning():
                self.worker.cancel_event.set()
                _retire_thread(self.worker, 5000)
            super().reject()

        def closeEvent(self, event):
            if self.worker.isRunning():
                self.worker.cancel_event.set()
                _retire_thread(self.worker, 5000)
            super().closeEvent(event)

    class ExportDialog(QDialog):
        SCOPES = [
            ("character", "Whole Character / Bangboo (FBX + Textures + Optional GLB)"),
            ("animations", "Character Animations Only (AnimationClip / Animator)"),
            ("monster", "Monster / Boss (FBX + Textures + Optional GLB)"),
            ("npc", "NPC (FBX + Textures + Optional GLB)"),
            ("weapon", "W-Engine / Proxy Accessory / Prop (FBX + Optional GLB)"),
            ("map", "Curated Map (GLB Pipeline)"),
            ("stage", "Raw Stage (.blk Export / GLB)"),
            ("sprites", "UI Sprite Pack (Portraits, Mindscapes, Icons)"),
            ("spine", "Spine 2D Rig (.skel + .atlas + Texture2D)"),
            ("data", "Game Data Pack (Subtitles, .cloth, .human, Shaders)"),
            ("fonts", "Fonts (TTF / OTF from .blk)"),
            ("assets", "Custom Asset Types (Textures, Shaders, TextAsset, Mesh, ...)"),
            ("audio", "Wwise Audio (.pck / .bnk -> Auto-Named Voices / WAV)"),
            ("full", "Full Export (Characters + Maps + Fonts + Voices)"),
        ]

        def __init__(self, parent: "BlkExplorerWindow"):
            super().__init__(parent)
            self.parent_win = parent
            self.worker: BatchExportWorker | None = None
            self._exp_start_t = 0.0
            self._exp_scope = "general"
            self.setWindowTitle("OpenGacha — Batch & Pipeline Export")
            _fit_to_screen(self, 900, 680)
            lay = QVBoxLayout(self)

            tool_bar = QHBoxLayout()
            self.tool_status_lbl = QLabel()
            self.tool_status_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            self.btn_setup_tools = QPushButton("Tools & Auto-Install...")
            self.btn_setup_tools.setToolTip("Inspect and auto-install AnimeStudio.CLI, Wine, .NET 9, ADB, vgmstream & Blender")
            self.btn_setup_tools.clicked.connect(self._setup_tools)
            self.btn_locate_ext = QPushButton("Output Folder...")
            self.btn_locate_ext.setToolTip("Choose default export output folder scanned by 3D Viewer & catalog")
            self.btn_locate_ext.clicked.connect(self._locate_extractor)
            tool_bar.addWidget(self.tool_status_lbl, 1)
            tool_bar.addWidget(self.btn_setup_tools)
            tool_bar.addWidget(self.btn_locate_ext)
            lay.addLayout(tool_bar)

            form = QFormLayout()
            self.scope_combo = QComboBox()
            for key, label in self.SCOPES:
                self.scope_combo.addItem(label, key)
            self.scope_combo.currentIndexChanged.connect(self._on_scope_changed)
            form.addRow("Export Scope:", self.scope_combo)

            self.target_combo = QComboBox()
            self.target_combo.setEditable(True)
            form.addRow("Target (Char / Stage):", self.target_combo)

            src_row = QHBoxLayout()
            self.source_edit = QLineEdit()
            self.btn_browse_file = QPushButton("File...")
            self.btn_browse_file.setToolTip("Select a single .blk or .pck file")
            self.btn_browse_file.clicked.connect(self._browse_source_file)
            self.btn_browse_src = QPushButton("Dir...")
            self.btn_browse_src.setToolTip("Select a source folder")
            self.btn_browse_src.clicked.connect(self._browse_source)
            src_row.addWidget(self.source_edit, 1)
            src_row.addWidget(self.btn_browse_file)
            src_row.addWidget(self.btn_browse_src)
            form.addRow("Source (.blk/.pck/Dir):", src_row)

            out_row = QHBoxLayout()
            self.out_edit = QLineEdit(str(cfg.get_default_export_dir()))
            self.btn_browse_out = QPushButton("Browse...")
            self.btn_browse_out.clicked.connect(self._browse_out)
            out_row.addWidget(self.out_edit, 1)
            out_row.addWidget(self.btn_browse_out)
            form.addRow("Destination Folder:", out_row)

            self.types_edit = QLineEdit("Texture2D Sprite Shader TextAsset Font")
            form.addRow("Asset Types (space-sep):", self.types_edit)

            self.mode_combo = QComboBox()
            self.mode_combo.addItems(["Convert", "JSON", "Raw"])
            form.addRow("CLI Export Mode:", self.mode_combo)

            self.filter_edit = QLineEdit()
            self.filter_edit.setPlaceholderText("Optional asset name substring filter...")
            form.addRow("Name Filter:", self.filter_edit)
            lay.addLayout(form)

            opts = QGroupBox("Options")
            opts_lay = QGridLayout(opts)
            opts_lay.setHorizontalSpacing(14)
            opts_lay.setVerticalSpacing(8)
            self.chk_glb = QCheckBox("Convert Character to GLB + Facial Morphs (Blender)")
            self.chk_shaders = QCheckBox("Export Shaders && Materials")
            self.chk_extract_bnk = QCheckBox("Extract embedded .bnk SoundBanks")
            self.chk_extract_bnk.setChecked(True)
            self.chk_resume = QCheckBox("Resume Map Checkpoints")
            self.chk_resume.setChecked(True)
            self.chk_dry = QCheckBox("Dry Run (Preview Full Plan)")
            self.spin_workers = QSpinBox()
            self.spin_workers.setRange(1, 16)
            self.spin_workers.setValue(cfg.default_worker_count(4))
            self.spin_workers.setToolTip("Parallel worker threads for audio unpacking, maps, shaders, and mass exports")
            workers_row = QHBoxLayout()
            workers_row.setContentsMargins(0, 0, 0, 0)
            workers_row.addWidget(QLabel("Workers:"))
            workers_row.addWidget(self.spin_workers)
            workers_row.addStretch()

            self.chk_wwise_map = QCheckBox("Auto-name && Organize Voices (OpenZenless Audio Map)")
            self.chk_wwise_map.setChecked(True)
            self.chk_wav = QCheckBox("Decode .wem -> .wav (Rust native / vgmstream)")
            self.chk_wav.setChecked(rust_bridge.is_rust_accelerator_available() or cfg.VGMSTREAM_CLI.is_file())

            self.chk_inc_chars = QCheckBox("Include Characters")
            self.chk_inc_chars.setChecked(True)
            self.chk_inc_scenes = QCheckBox("Include Curated Maps")
            self.chk_inc_scenes.setChecked(True)
            self.chk_inc_fonts = QCheckBox("Include Fonts")
            self.chk_inc_fonts.setChecked(True)
            self.chk_inc_audio = QCheckBox("Include Audio (.pck)")
            self.chk_inc_audio.setChecked(True)

            opts_lay.addWidget(self.chk_glb, 0, 0)
            opts_lay.addWidget(self.chk_resume, 0, 1)
            opts_lay.addLayout(workers_row, 0, 2)
            opts_lay.addWidget(self.chk_wwise_map, 1, 0)
            opts_lay.addWidget(self.chk_wav, 1, 1)
            opts_lay.addWidget(self.chk_dry, 1, 2)
            opts_lay.addWidget(self.chk_shaders, 2, 0)
            opts_lay.addWidget(self.chk_extract_bnk, 2, 1)

            full_row = QHBoxLayout()
            full_row.setContentsMargins(0, 4, 0, 0)
            full_row.setSpacing(14)
            full_row.addWidget(QLabel("Full Export:"))
            full_row.addWidget(self.chk_inc_chars)
            full_row.addWidget(self.chk_inc_scenes)
            full_row.addWidget(self.chk_inc_fonts)
            full_row.addWidget(self.chk_inc_audio)
            full_row.addStretch()
            opts_lay.addLayout(full_row, 3, 0, 1, 3)
            lay.addWidget(opts)

            self.progress_lbl = QLabel("")
            self.progress_lbl.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.progress_lbl.setMinimumWidth(0)
            self.progress_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.progress_lbl.setVisible(False)
            lay.addWidget(self.progress_lbl)

            self.progress_bar = QProgressBar()
            self.progress_bar.setVisible(False)
            lay.addWidget(self.progress_bar)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 10))
            lay.addWidget(self.log_box, 1)

            btns = QHBoxLayout()
            self.btn_add_queue = QPushButton("Add to Queue")
            self.btn_add_queue.setToolTip("Append this export job to the background queue without blocking the UI")
            self.btn_add_queue.clicked.connect(lambda: self._add_to_queue(close_after=False))
            self.btn_run = QPushButton("Run Export")
            self.btn_run.setObjectName("primaryBtn")
            self.btn_run.clicked.connect(self._start_export)
            self.btn_cancel = QPushButton("Cancel")
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.clicked.connect(self._cancel_export)
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self._safe_close)
            btns.addStretch()
            btns.addWidget(self.btn_cancel)
            btns.addWidget(self.btn_add_queue)
            btns.addWidget(self.btn_run)
            btns.addWidget(self.btn_close)
            lay.addLayout(btns)

            self._refresh_tool_status()
            self._on_scope_changed()

        def _refresh_tool_status(self):
            cli_ok = cfg.CLI_EXE.is_file()
            rt_lbl = "Native" if cfg.is_windows() else ("OK" if cfg.find_wine() else "MISSING")
            rs_ok = rust_bridge.is_rust_accelerator_available()
            vgm_ok = rs_ok or cfg.VGMSTREAM_CLI.is_file()
            adb_ok = find_adb() is not None
            bl_ok = cfg.find_blender() is not None
            self.tool_status_lbl.setText(
                f"Tools — CLI: {'OK' if cli_ok else 'MISSING'} | "
                f"Runtime: {rt_lbl} | "
                f"Rust: {'OK' if rs_ok else 'No'} | "
                f"Audio: {'Rust' if rs_ok else ('vgmstream OK' if vgm_ok else 'MISSING')} | "
                f"ADB: {'OK' if adb_ok else 'Missing'} | "
                f"Blender: {'OK' if bl_ok else 'No'}"
            )

        def _setup_tools(self):
            if self.worker is not None and self.worker.isRunning():
                return
            dlg = ToolsManagerDialog(self.parent_win.game_root, self)
            dlg.exec()
            self._refresh_tool_status()
            self.parent_win._refresh_version_badge()

        def _locate_extractor(self):
            d = QFileDialog.getExistingDirectory(
                self, "Select Export Output Folder", str(cfg.FINAL_ROOT)
            )
            if d:
                self.parent_win.apply_output_root(Path(d))
                self.out_edit.setText(str(cfg.FINAL_ROOT / "Exports"))
                self._refresh_tool_status()
                self._on_scope_changed()

        def _browse_source_file(self):
            f, _ = QFileDialog.getOpenFileName(
                self, "Select Source Container (.blk / .pck)",
                str(self.parent_win.files_root),
                "ZZZ Containers (*.blk *.pck);;All Files (*)",
            )
            if f:
                self.source_edit.setText(f)

        def _browse_source(self):
            d = QFileDialog.getExistingDirectory(self, "Select Source Directory", str(self.parent_win.files_root))
            if d:
                self.source_edit.setText(d)

        def _browse_out(self):
            d = QFileDialog.getExistingDirectory(self, "Select Output Directory", self.out_edit.text() or str(cfg.FINAL_ROOT))
            if d:
                self.out_edit.setText(d)

        def _on_scope_changed(self):
            scope = self.scope_combo.currentData()
            self.target_combo.clear()
            chars = sorted(self.parent_win.char_blocks.keys())
            curated_maps = sorted(self.parent_win.curated_maps.keys())
            stages = sorted(self.parent_win.stage_blocks.keys())
            ents = self.parent_win.entities_index
            media = self.parent_win.media_index
            cur = self.parent_win.current_container
            if scope == "full":
                default_src = str(self.parent_win.game_root)
            elif scope == "audio":
                default_src = (
                    str(cur)
                    if (cur and cur.is_file() and cur.suffix.lower() in (".pck", ".bnk"))
                    else str(self.parent_win.files_root / "Audio")
                )
            else:
                default_src = (
                    str(cur)
                    if (cur and cur.is_file() and cur.suffix.lower() == ".blk")
                    else str(self.parent_win.files_root / "Blocks")
                )
            self.source_edit.setText(default_src)
            if self.target_combo.lineEdit():
                self.target_combo.lineEdit().setPlaceholderText("")
            uses_target = scope in (
                "character", "animations", "monster", "npc", "weapon",
                "map", "stage", "sprites", "spine", "data",
            )
            if scope in ("character", "animations"):
                self.target_combo.addItems(chars)
                if not chars and self.target_combo.lineEdit():
                    self.target_combo.lineEdit().setPlaceholderText("No characters mapped yet — configure Game Source or Rebuild Asset Map")
            elif scope == "monster":
                self.target_combo.addItems(sorted((ents.get("monsters") or {}).keys()))
            elif scope == "npc":
                self.target_combo.addItems(sorted((ents.get("npcs") or {}).keys()))
            elif scope == "weapon":
                w_classified = catalog.classify_weapons_props(ents.get("weapons") or {}, ents.get("props") or {})
                for eid, info in w_classified.items():
                    lbl = f"{info['display']} ({eid})" if eid.startswith("Weapon_") else eid
                    self.target_combo.addItem(lbl, eid)
            elif scope == "map":
                self.target_combo.addItem("all")
                self.target_combo.addItems(curated_maps)
            elif scope == "stage":
                self.target_combo.addItems(stages)
                if not stages and self.target_combo.lineEdit():
                    self.target_combo.lineEdit().setPlaceholderText("No stages mapped yet — configure Game Source or Rebuild Asset Map")
            elif scope == "sprites":
                self.target_combo.addItems(list((media.get("ui_sprites") or {}).keys()))
            elif scope == "spine":
                self.target_combo.addItems(sorted((media.get("spine") or {}).keys()))
            elif scope == "data":
                self.target_combo.addItems(list((media.get("data_packs") or {}).keys()))
            else:
                self.target_combo.addItem("(Uses Source Path)")

            self.target_combo.setEnabled(uses_target)
            allow_src = scope in ("fonts", "assets", "audio")
            self.source_edit.setEnabled(allow_src)
            self.btn_browse_file.setEnabled(allow_src)
            self.btn_browse_src.setEnabled(allow_src)

            self.types_edit.setEnabled(scope == "assets")
            self.mode_combo.setEnabled(scope == "assets")
            self.filter_edit.setEnabled(scope == "assets")
            self.chk_glb.setEnabled(scope in ("character", "monster", "npc", "weapon", "full"))
            self.chk_shaders.setEnabled(scope in ("character", "monster", "npc", "weapon", "map", "stage", "full"))
            self.chk_extract_bnk.setEnabled(scope in ("audio", "full"))
            self.chk_resume.setEnabled(scope in ("map", "stage", "full"))
            self.spin_workers.setEnabled(True)
            self.chk_dry.setEnabled(scope == "full")
            self.chk_wwise_map.setEnabled(scope in ("audio", "full"))
            self.chk_wav.setEnabled(scope in ("audio", "full"))
            for chk in (self.chk_inc_chars, self.chk_inc_scenes, self.chk_inc_fonts, self.chk_inc_audio):
                chk.setEnabled(scope == "full")

        def _cancel_export(self):
            if self.worker is not None and self.worker.isRunning():
                self.btn_cancel.setEnabled(False)
                self.log_box.appendPlainText("\n[Cancelling export...]")
                cancel_active_exports()

        def _prepare_export_spec(self):
            scope = self.scope_combo.currentData()
            raw_txt = self.target_combo.currentText().strip()
            cur_idx = self.target_combo.currentIndex()
            if cur_idx >= 0 and raw_txt == self.target_combo.itemText(cur_idx) and self.target_combo.itemData(cur_idx):
                target = str(self.target_combo.itemData(cur_idx))
            elif raw_txt.endswith(")") and "(" in raw_txt:
                cand_id = raw_txt.rsplit("(", 1)[-1][:-1].strip()
                target = cand_id if cand_id.startswith("Weapon_") else raw_txt
            else:
                target = raw_txt
            src_text = self.source_edit.text().strip()
            src = Path(src_text) if src_text else Path(".")
            out_text = self.out_edit.text().strip()
            if not out_text:
                QMessageBox.warning(self, "Export Error", "Please specify a Destination Folder.")
                return None
            if scope in ("character", "animations", "monster", "npc", "weapon", "map", "stage", "sprites", "spine", "data") and not target:
                QMessageBox.warning(self, "Export Error", f"Please select or enter a Target for '{scope}' export.")
                return None
            if scope in ("assets", "audio") and (not src_text or not src.exists()):
                QMessageBox.warning(self, "Export Error", f"Source path does not exist:\n{src_text}")
                return None
            inc_chars = self.chk_inc_chars.isChecked()
            inc_scenes = self.chk_inc_scenes.isChecked()
            inc_fonts = self.chk_inc_fonts.isChecked()
            inc_audio = self.chk_inc_audio.isChecked()
            if scope == "full" and not any((inc_chars, inc_scenes, inc_fonts, inc_audio)):
                QMessageBox.warning(self, "Export Error", "Select at least one Full Export scope.")
                return None

            out = Path(out_text)
            cfg.record_export_dir(out)
            game_root = self.parent_win.game_root
            convert_glb = self.chk_glb.isChecked()
            export_shaders = self.chk_shaders.isChecked()
            extract_bnk = self.chk_extract_bnk.isChecked()
            resume = self.chk_resume.isChecked()
            dry_run = self.chk_dry.isChecked()
            workers = self.spin_workers.value()
            use_wwise = self.chk_wwise_map.isChecked()
            decode_wav = self.chk_wav.isChecked()
            types = [t for t in self.types_edit.text().split() if t]
            mode = self.mode_combo.currentText()
            flt = self.filter_edit.text().strip()
            title = f"Batch {scope}: {target or src.name}"

            def task(cb):
                if scope == "character":
                    return export_character_full(target, out_dir=out, convert_glb=convert_glb, log_cb=cb, game_root=game_root, export_shaders=export_shaders)
                if scope == "animations":
                    return export_character_animations_only(target, game_root, out, log_cb=cb)
                if scope in ("monster", "npc", "weapon"):
                    cat_map = {"monster": "monsters", "npc": "npcs", "weapon": "weapons" if target.startswith(("Weapon_", "Belle_", "Wise_")) else "props"}
                    return export_entity_full(target, category=cat_map[scope], out_dir=out, convert_glb=convert_glb, log_cb=cb, game_root=game_root, export_shaders=export_shaders)
                if scope in ("map", "stage"):
                    return export_scene_map(target, resume=resume, workers=workers, out_dir=out, log_cb=cb, game_root=game_root, export_shaders=export_shaders)
                if scope == "sprites":
                    return export_ui_sprite_group(target, game_root, out, log_cb=cb)
                if scope == "spine":
                    return export_spine_rig(target, game_root, out, log_cb=cb)
                if scope == "data":
                    return export_data_pack(target, game_root, out, log_cb=cb)
                if scope == "fonts":
                    return export_fonts(game_root, out / "Fonts", source_path=src if src.is_file() else None, log_cb=cb)
                if scope == "assets":
                    return export_blk_asset_types(src, out / "Assets", types or ["Texture2D"], mode, flt, log_cb=cb)
                if scope == "audio":
                    return export_audio_pck(
                        src, out / "Audio",
                        use_wwise_map=use_wwise, decode_wav=decode_wav, extract_bnk=extract_bnk,
                        workers=workers, log_cb=cb, game_root=game_root,
                    )
                return export_full_game(
                    game_root, out,
                    include_chars=inc_chars, include_scenes=inc_scenes,
                    include_fonts=inc_fonts, include_audio=inc_audio,
                    convert_glb=convert_glb, use_wwise_map=use_wwise, decode_wav=decode_wav,
                    dry_run=dry_run, workers=workers, log_cb=cb, export_shaders=export_shaders,
                )

            return title, scope, out, task

        def _add_to_queue(self, close_after: bool = False):
            spec = self._prepare_export_spec()
            if spec is None:
                return
            title, scope, out, task = spec
            self.parent_win._enqueue_export(title, task, category=scope, dest_dir=out, open_drawer=True)
            self.log_box.appendPlainText(f"[Queued: {title} -> {out}]")
            if close_after:
                self.accept()

        def _start_export(self):
            if self.worker is not None and self.worker.isRunning():
                return
            if self.parent_win.task_queue.counts()["active"] > 0:
                self._add_to_queue(close_after=True)
                return
            spec = self._prepare_export_spec()
            if spec is None:
                return
            _, scope, _, task = spec

            reset_export_cancel()
            self._exp_start_t = time.monotonic()
            self._exp_scope = str(scope or "general")
            self.log_box.clear()
            self.progress_lbl.setText("Starting export...")
            self.progress_lbl.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.progress_lbl.setVisible(True)
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setVisible(True)
            self.btn_run.setEnabled(False)
            self.btn_add_queue.setEnabled(False)
            self.btn_cancel.setEnabled(True)

            self.worker = BatchExportWorker(task)
            self.worker.log_line.connect(self._on_log_line)
            self.worker.finished_rc.connect(self._on_done)
            self.worker.failed.connect(self._on_err)
            self.worker.start()

        def _on_log_line(self, line: str):
            self.log_box.appendPlainText(line)
            pct = _parse_progress_hint(line)
            if pct is not None:
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(pct)
                self.progress_lbl.setText(f"{pct}% — {line.strip()[:120]}")

        def _telemetry_ctx(self, log_lines: list[str]) -> tuple[str, str, str]:
            game_id = str(getattr(self.parent_win, "_game_id", "zzz") or "zzz")
            groot = getattr(self.parent_win, "game_root", None)
            try:
                src_kind = cfg.detect_source_kind(groot)
            except Exception:
                src_kind = "unknown"
            joined = "\n".join(log_lines)
            if "falling back to legacy AnimeStudio.CLI" in joined:
                eng = "rust->cli"
            elif "[Rust]" in joined or "opengacha-rs" in joined or "[rust]" in joined:
                eng = "rust"
            elif "AnimeStudio.CLI" in joined:
                eng = "cli"
            else:
                eng = ""
            return game_id, src_kind, eng

        def _on_done(self, rc: int):
            self.btn_run.setEnabled(True)
            self.btn_add_queue.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.progress_bar.setRange(0, 100)
            if rc == 0:
                self.progress_bar.setValue(100)
                self.progress_lbl.setStyleSheet("color: #4ade80; font-weight: 600;")
                self.progress_lbl.setText("Export complete (100%)")
            else:
                self.progress_lbl.setStyleSheet("color: #f87171; font-weight: 600;")
                self.progress_lbl.setText(f"Export finished (exit {rc})")
            self.log_box.appendPlainText(f"\n[Finished with exit code {rc}]")
            dur_ms = int(max(0.0, time.monotonic() - self._exp_start_t) * 1000)
            log_lines = self.log_box.toPlainText().splitlines()
            game_id, src_kind, eng = self._telemetry_ctx(log_lines)
            err_code = ""
            log_tail = ""
            if rc != 0:
                from .task_queue import extract_meaningful_error

                err_code = extract_meaningful_error(log_lines, rc)
                log_tail = "\n".join(log_lines)[-2500:]
            try:
                telemetry.send_export_telemetry_async(
                    category=self._exp_scope,
                    status="done" if rc == 0 else "failed",
                    duration_ms=dur_ms,
                    error_code=err_code,
                    game=game_id,
                    item_name=f"Batch: {self._exp_scope}",
                    engine=eng,
                    source_kind=src_kind,
                    log_tail=log_tail,
                    app_version=__version__,
                )
            except Exception:
                pass
            if rc == 0:
                self.parent_win.curated_maps = load_curated_map_index()
                self.parent_win._populate_basic_categories()
                if self.parent_win.viewer_widget is not None:
                    self.parent_win.viewer_widget.refresh_catalog()

        def _on_err(self, msg: str):
            self.btn_run.setEnabled(True)
            self.btn_add_queue.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.progress_bar.setRange(0, 100)
            self.progress_lbl.setStyleSheet("color: #f87171; font-weight: 600;")
            self.progress_lbl.setText(f"Export failed: {str(msg or 'error')[:100]}")
            self.log_box.appendPlainText(f"\n[ERROR] {msg}")
            dur_ms = int(max(0.0, time.monotonic() - self._exp_start_t) * 1000)
            log_lines = self.log_box.toPlainText().splitlines()
            game_id, src_kind, eng = self._telemetry_ctx(log_lines)
            try:
                telemetry.send_export_telemetry_async(
                    category=self._exp_scope,
                    status="failed",
                    duration_ms=dur_ms,
                    error_code=str(msg or "error")[:500],
                    game=game_id,
                    item_name=f"Batch: {self._exp_scope}",
                    engine=eng,
                    source_kind=src_kind,
                    log_tail="\n".join(log_lines)[-2500:],
                    app_version=__version__,
                )
            except Exception:
                pass
            _capture_handled_error(
                f"Export failed ({self._exp_scope})",
                msg,
                context="export",
                details=f"Scope: {self._exp_scope}\n{msg}",
            )
            QMessageBox.warning(self, "Export Error", msg)

        def _safe_close(self):
            if self.worker is not None and self.worker.isRunning():
                QMessageBox.information(self, "Export Running", "Please wait for the current export to finish.")
                return
            self.accept()

        def closeEvent(self, event):
            if self.worker is not None and self.worker.isRunning():
                QMessageBox.information(self, "Export Running", "Please wait for the current export to finish.")
                event.ignore()
                return
            super().closeEvent(event)

    class PhoneImportWorker(QThread):
        log_line = Signal(str)
        progress_changed = Signal(int, str)
        finished_ok = Signal(str)
        failed = Signal(str)

        def __init__(
            self,
            dest_root: Path,
            serial: str,
            pkg: str,
            remote_files_dir: str,
            pull_files: bool,
            pull_apks: bool,
        ):
            super().__init__()
            self.dest_root = dest_root
            self.serial = serial
            self.pkg = pkg
            self.remote_files_dir = remote_files_dir
            self.pull_files = pull_files
            self.pull_apks = pull_apks
            self._cancel_event = threading.Event()

        def cancel(self):
            self._cancel_event.set()

        def run(self):
            try:
                out = pull_from_phone(
                    dest_root=self.dest_root,
                    serial=self.serial,
                    pkg=self.pkg,
                    remote_files_dir=self.remote_files_dir,
                    pull_files=self.pull_files,
                    pull_apks=self.pull_apks,
                    extract_apk_blocks=self.pull_apks,
                    log_cb=self.log_line.emit,
                    cancel_event=self._cancel_event,
                    progress_cb=self.progress_changed.emit,
                )
                self.finished_ok.emit(str(out))
            except Exception as ex:
                self.failed.emit(str(ex))

    class ToolsInstallWorker(QThread):
        log_line = Signal(str)
        progress_changed = Signal(int, str)
        finished_ok = Signal()
        failed = Signal(str)

        def __init__(self, fn):
            super().__init__()
            self.fn = fn
            self.cancel_event = threading.Event()

        def cancel(self):
            self.cancel_event.set()

        def run(self):
            try:
                self.fn(self.log_line.emit, self.progress_changed.emit, self.cancel_event)
                self.finished_ok.emit()
            except Exception as ex:
                self.failed.emit(str(ex))

    class ToolsManagerDialog(QDialog):
        def __init__(self, game_root: Path, parent=None):
            super().__init__(parent)
            self.game_root = game_root
            self._worker: ToolsInstallWorker | None = None
            self.setWindowTitle("OpenGacha — Environment & Tool Dependencies")
            _fit_to_screen(self, 860, 620)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            title = QLabel("Cross-Device Compatibility, Build Info & Auto-Installers")
            title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f5d800;")
            lay.addWidget(title)

            self.env_summary = QLabel("")
            self.env_summary.setWordWrap(True)
            self.env_summary.setStyleSheet("color: #c9c9d2;")
            lay.addWidget(self.env_summary)

            self.build_summary = QLabel("")
            self.build_summary.setWordWrap(True)
            self.build_summary.setStyleSheet("color: #8f8f99; font-size: 11px;")
            lay.addWidget(self.build_summary)

            self.tools_table = QTableWidget(0, 3)
            self.tools_table.setHorizontalHeaderLabels(["Component", "Status", "Location / Notes"])
            self.tools_table.setAlternatingRowColors(True)
            self.tools_table.setSelectionMode(QAbstractItemView.NoSelection)
            self.tools_table.setEditTriggers(QTableWidget.NoEditTriggers)
            self.tools_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
            self.tools_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            self.tools_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
            self.tools_table.verticalHeader().setVisible(False)
            self.tools_table.setMinimumHeight(210)
            lay.addWidget(self.tools_table)

            act_row = QHBoxLayout()
            self.btn_install_core = QPushButton("Auto-Install Core Tools")
            self.btn_install_core.setObjectName("primaryBtn")
            self.btn_install_core.setToolTip("Install AnimeStudio.CLI, Wine (Linux x64), .NET 9, vgmstream & ADB into user tools folder")
            self.btn_install_core.clicked.connect(lambda: self._run_task(
                "Installing Core Tools...",
                lambda lcb, pcb, ce: ensure_extractor_tools(
                    log_cb=lcb, progress_cb=pcb, install_adb=True,
                    install_wine=True, install_vgmstream=True, cancel_event=ce,
                ),
            ))
            self.btn_install_adb = QPushButton("Install ADB")
            self.btn_install_adb.clicked.connect(lambda: self._run_task(
                "Installing Google Android Platform-Tools (ADB)...",
                lambda lcb, pcb, ce: ensure_adb(log_cb=lcb, progress_cb=pcb, cancel_event=ce),
            ))
            self.btn_install_vgm = QPushButton("Install vgmstream")
            self.btn_install_vgm.clicked.connect(lambda: self._run_task(
                "Installing vgmstream-cli...",
                lambda lcb, pcb, ce: ensure_vgmstream(log_cb=lcb, progress_cb=pcb, cancel_event=ce),
            ))
            self.btn_install_blender = QPushButton("Install Blender 4.2")
            self.btn_install_blender.clicked.connect(lambda: self._run_task(
                "Installing portable Blender 4.2 LTS...",
                lambda lcb, pcb, ce: ensure_blender(log_cb=lcb, progress_cb=pcb, cancel_event=ce),
            ))
            self.btn_refresh = QPushButton("Refresh")
            self.btn_refresh.clicked.connect(self._refresh)
            for b in (
                self.btn_install_core, self.btn_install_adb,
                self.btn_install_vgm, self.btn_install_blender, self.btn_refresh,
            ):
                act_row.addWidget(b)
            act_row.addStretch()
            lay.addLayout(act_row)

            self.prog_lbl = QLabel("")
            self.prog_lbl.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.prog_lbl.setMinimumWidth(0)
            self.prog_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.prog_lbl.setVisible(False)
            lay.addWidget(self.prog_lbl)

            self.pbar = QProgressBar()
            self.pbar.setVisible(False)
            lay.addWidget(self.pbar)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.log_box.setPlaceholderText("Installer logs appear here...")
            lay.addWidget(self.log_box, 1)

            foot = QHBoxLayout()
            foot.addStretch()
            self.btn_cancel = QPushButton("Cancel")
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.clicked.connect(self._cancel)
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self._safe_close)
            foot.addWidget(self.btn_cancel)
            foot.addWidget(self.btn_close)
            lay.addLayout(foot)

            self._refresh()

        def _refresh(self):
            st = get_environment_status()
            py_mods = ", ".join(f"{k}:{'OK' if ok else 'NO'}" for k, ok in st["python_modules"].items())
            hw = st.get("hardware") or {}
            hw_line = (
                f"<br><b>Hardware:</b> {hw.get('cpu_threads', '?')} threads &nbsp;|&nbsp; "
                f"{hw.get('ram_avail_gb', '?')}/{hw.get('ram_total_gb', '?')} GiB RAM free &nbsp;|&nbsp; "
                f"GPU: {hw.get('gpu_vendor', 'Unknown')} &nbsp;|&nbsp; "
                f"Adaptive Workers: index={hw.get('index_workers', '?')}, blender={hw.get('blender_workers', '?')} (chunk={hw.get('blender_chunk_size', '?')})"
                if hw else ""
            )
            self.env_summary.setText(
                f"<b>Host:</b> {st['os_detail']} ({st['arch']}, {st['display']}) &nbsp;|&nbsp; "
                f"<b>Python {st['python']}:</b> {py_mods}{hw_line}<br>"
                f"<b>Portable Tools Dir:</b> {st['tools_dir']}"
            )
            gv = cfg.collect_game_version(self.game_root)
            if gv["exists"]:
                self.build_summary.setText(
                    f"ZZZ Build: {gv['platform']} | Unity {gv['unity_version']} | res {gv['res_revision']} | "
                    f"{gv['blk_count']:,} .blk | {gv['pck_count']:,} .pck | Audio: {gv['audio_lang']}"
                )
            else:
                self.build_summary.setText(f"ZZZ Build: No build loaded ({gv['game_root']})")

            rows = st["tools"]
            self.tools_table.setRowCount(len(rows))
            for i, r in enumerate(rows):
                it0 = QTableWidgetItem(r["name"])
                it0.setToolTip(r["required_for"])
                it1 = QTableWidgetItem(r["status"])
                it1.setForeground(QColor("#4ade80" if r["ok"] else "#fbbf24"))
                it2 = QTableWidgetItem(r["path"] or r["hint"])
                self.tools_table.setItem(i, 0, it0)
                self.tools_table.setItem(i, 1, it1)
                self.tools_table.setItem(i, 2, it2)

        def _set_busy(self, busy: bool):
            for b in (
                self.btn_install_core, self.btn_install_adb,
                self.btn_install_vgm, self.btn_install_blender, self.btn_refresh, self.btn_close,
            ):
                b.setEnabled(not busy)
            self.btn_cancel.setEnabled(busy)
            self.pbar.setVisible(busy)
            self.prog_lbl.setVisible(busy)

        def _run_task(self, title: str, fn):
            if self._worker is not None and self._worker.isRunning():
                return
            self.log_box.clear()
            self.log_box.appendPlainText(title)
            self.prog_lbl.setText(title)
            self.pbar.setRange(0, 0)
            self._set_busy(True)
            self._worker = ToolsInstallWorker(fn)
            self._worker.log_line.connect(self.log_box.appendPlainText)
            self._worker.progress_changed.connect(self._on_prog)
            self._worker.finished_ok.connect(self._on_done)
            self._worker.failed.connect(self._on_fail)
            self._worker.start()

        def _on_prog(self, pct: int, msg: str):
            self.prog_lbl.setText(msg)
            if pct < 0:
                self.pbar.setRange(0, 0)
            else:
                self.pbar.setRange(0, 100)
                self.pbar.setValue(max(0, min(100, pct)))

        def _on_done(self):
            self._set_busy(False)
            self.log_box.appendPlainText("Done!")
            self._refresh()

        def _on_fail(self, msg: str):
            self._set_busy(False)
            self.log_box.appendPlainText(f"[ERROR] {msg}")
            self._refresh()
            _capture_handled_error("Tool installation failed", msg, context="tools")
            QMessageBox.warning(self, "Tool Installation Warning", msg)

        def _cancel(self):
            if self._worker and self._worker.isRunning():
                self._worker.cancel()
                self.btn_cancel.setEnabled(False)
                self.prog_lbl.setText("Cancelling...")

        def _safe_close(self):
            if self._worker and self._worker.isRunning():
                return
            self.accept()

        def reject(self):
            if self._worker and self._worker.isRunning():
                self._worker.cancel()
                self._worker.wait(3000)
            super().reject()

        def closeEvent(self, event):
            if self._worker and self._worker.isRunning():
                self._worker.cancel()
                self._worker.wait(3000)
            super().closeEvent(event)

    class CdnInfoWorker(QThread):
        ready = Signal(dict)
        failed = Signal(str)

        def __init__(self, region: str):
            super().__init__()
            self.region = region

        def run(self):
            try:
                self.ready.emit(cdn_downloader.fetch_zzz_cdn_info(region=self.region, parse_game_manifest=True))
            except Exception as ex:
                self.failed.emit(str(ex))

    class CdnDownloadWorker(QThread):
        log_line = Signal(str)
        progress_changed = Signal(int, str)
        finished_ok = Signal(str)
        failed = Signal(str)

        def __init__(self, dest_root: Path, region: str, profile: str, voice_langs: list[str], workers: int, ignore_space: bool):
            super().__init__()
            self.dest_root = dest_root
            self.region = region
            self.profile = profile
            self.voice_langs = voice_langs
            self.workers = workers
            self.ignore_space = ignore_space
            self._cancel_event = threading.Event()

        def cancel(self):
            self._cancel_event.set()

        def run(self):
            try:
                out = cdn_downloader.download_pc_build(
                    dest_root=self.dest_root,
                    region=self.region,
                    profile=self.profile,
                    voice_langs=self.voice_langs,
                    workers=self.workers,
                    log_cb=self.log_line.emit,
                    progress_cb=self.progress_changed.emit,
                    cancel_event=self._cancel_event,
                    ignore_space_check=self.ignore_space,
                )
                self.finished_ok.emit(str(out))
            except Exception as ex:
                self.failed.emit(str(ex))

    class CdnDownloadDialog(QDialog):
        def __init__(self, parent=None, default_dest: Path | None = None):
            super().__init__(parent)
            self.setWindowTitle("Download ZZZ PC Build from Official HoYoverse CDN")
            _fit_to_screen(self, 740, 560)
            self.dest_root: Path = default_dest or (Path.home() / "OpenZenless_ZZZ_PC")
            self._info: dict | None = None
            self._info_worker: CdnInfoWorker | None = None
            self._dl_worker: CdnDownloadWorker | None = None

            lay = QVBoxLayout(self)
            lay.setContentsMargins(18, 16, 18, 16)
            lay.setSpacing(10)

            title = QLabel("Download Official Zenless Zone Zero PC Files (HoYoverse CDN)")
            title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f5d800;")
            lay.addWidget(title)

            desc = QLabel(
                "Downloads verified PC game assets directly from HoYoverse's official Sophon CDN. "
                "Supports resume across restarts and verifies MD5 checksums on every chunk."
            )
            desc.setWordWrap(True)
            desc.setStyleSheet("color: #8f8f99;")
            lay.addWidget(desc)

            form = QFormLayout()
            form.setSpacing(8)

            reg_row = QHBoxLayout()
            self.region_combo = QComboBox()
            for rkey, rmeta in REGIONS.items():
                self.region_combo.addItem(rmeta["label"], rkey)
            self.region_combo.currentIndexChanged.connect(self._probe_cdn)
            self.btn_refresh_info = QPushButton("Check Latest Build")
            self.btn_refresh_info.clicked.connect(self._probe_cdn)
            reg_row.addWidget(self.region_combo, 1)
            reg_row.addWidget(self.btn_refresh_info)
            form.addRow("Server Region:", reg_row)

            self.build_lbl = QLabel("Querying HoYoverse CDN...")
            self.build_lbl.setWordWrap(True)
            form.addRow("Live Build:", self.build_lbl)

            self.profile_combo = QComboBox()
            for pkey, plabel in DOWNLOAD_PROFILES.items():
                self.profile_combo.addItem(plabel, pkey)
            self.profile_combo.currentIndexChanged.connect(self._update_size_estimate)
            form.addRow("Download Scope:", self.profile_combo)

            voice_row = QHBoxLayout()
            self.voice_checks: dict[str, QCheckBox] = {}
            saved_vlangs = set(cfg.get_cdn_voice_langs())
            for code, label in VOICE_LANGS:
                chk = QCheckBox(label)
                chk.setChecked(code in saved_vlangs)
                chk.stateChanged.connect(self._update_size_estimate)
                self.voice_checks[code] = chk
                voice_row.addWidget(chk)
            voice_row.addStretch()
            form.addRow("Extra Voice Packs:", voice_row)

            w_row = QHBoxLayout()
            self.workers_spin = QSpinBox()
            self.workers_spin.setRange(1, 8)
            self.workers_spin.setValue(4)
            self.chk_skip_space = QCheckBox("Skip free disk space check")
            w_row.addWidget(self.workers_spin)
            w_row.addSpacing(12)
            w_row.addWidget(self.chk_skip_space)
            w_row.addStretch()
            form.addRow("Parallel Workers:", w_row)

            dest_row = QHBoxLayout()
            self.dest_edit = QLineEdit(str(self.dest_root))
            self.dest_edit.textChanged.connect(self._update_size_estimate)
            btn_dest = QPushButton("Browse...")
            btn_dest.clicked.connect(self._browse_dest)
            dest_row.addWidget(self.dest_edit, 1)
            dest_row.addWidget(btn_dest)
            form.addRow("Save To Folder:", dest_row)

            lay.addLayout(form)

            self.space_lbl = QLabel("")
            self.space_lbl.setWordWrap(True)
            lay.addWidget(self.space_lbl)

            self.status_lbl = QLabel("")
            self.status_lbl.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.status_lbl.setMinimumWidth(0)
            self.status_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.status_lbl.setVisible(False)
            lay.addWidget(self.status_lbl)

            self.pbar = QProgressBar()
            self.pbar.setVisible(False)
            lay.addWidget(self.pbar)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setMaximumBlockCount(3000)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.log_box.setPlaceholderText("CDN manifest and download logs appear here...")
            lay.addWidget(self.log_box, 1)

            btn_row = QHBoxLayout()
            btn_row.addStretch()
            self.btn_cancel = QPushButton("Pause / Cancel")
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.clicked.connect(self._cancel_dl)
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self.reject)
            self.btn_start = QPushButton("Start Download")
            self.btn_start.setObjectName("primaryBtn")
            self.btn_start.clicked.connect(self._start_dl)
            btn_row.addWidget(self.btn_cancel)
            btn_row.addWidget(self.btn_close)
            btn_row.addWidget(self.btn_start)
            lay.addLayout(btn_row)

            self._probe_cdn()

        def _browse_dest(self):
            start = self.dest_edit.text().strip() or str(Path.home())
            d = QFileDialog.getExistingDirectory(self, "Select Destination Folder", start)
            if d:
                self.dest_edit.setText(d)

        def _probe_cdn(self):
            if self._dl_worker and self._dl_worker.isRunning():
                return
            if self._info_worker and self._info_worker.isRunning():
                self._info_worker.wait(1500)
            reg = self.region_combo.currentData() or "global"
            self.build_lbl.setText(f"Querying HoYoverse CDN ({reg})...")
            self.build_lbl.setStyleSheet("color: #f5d800;")
            self._info_worker = CdnInfoWorker(reg)
            self._info_worker.ready.connect(self._on_info_ready)
            self._info_worker.failed.connect(self._on_info_failed)
            self._info_worker.start()

        def _on_info_ready(self, info: dict):
            self._info = info
            self.build_lbl.setText(f"ZZZ PC v{info['version']} (build {info['build_id']})")
            self.build_lbl.setStyleSheet("color: #4ade80; font-weight: 600;")
            for idx in range(self.profile_combo.count()):
                pk = self.profile_combo.itemData(idx)
                st = info["profiles"].get(pk)
                if st:
                    gb = st["size"] / (1024 ** 3)
                    self.profile_combo.setItemText(idx, f"{DOWNLOAD_PROFILES[pk]} — {st['file_count']:,} files ({gb:.2f} GB)")
            for code, label in VOICE_LANGS:
                v = info["voices"].get(code)
                if v:
                    self.voice_checks[code].setText(f"{label} ({v['size'] / (1024 ** 3):.2f} GB)")
            self._update_size_estimate()

        def _on_info_failed(self, msg: str):
            self.build_lbl.setText(f"Could not query CDN: {msg}")
            self.build_lbl.setStyleSheet("color: #f87171;")
            _capture_handled_error("CDN info query failed", msg, context="cdn")

        def _update_size_estimate(self):
            dest = Path(self.dest_edit.text().strip() or str(Path.home() / "OpenZenless_ZZZ_PC")).expanduser()
            probe = dest
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            try:
                free_gb = shutil.disk_usage(probe).free / (1024 ** 3)
            except OSError:
                free_gb = 0.0
            if not self._info:
                self.space_lbl.setText(f"Free disk space at destination: {free_gb:.1f} GB")
                self.space_lbl.setStyleSheet("color: #8f8f99;")
                return
            pk = self.profile_combo.currentData() or "assets"
            st = self._info["profiles"].get(pk) or {}
            need_bytes = int(st.get("size") or 0)
            n_files = int(st.get("file_count") or 0)
            for code, chk in self.voice_checks.items():
                if chk.isChecked() and code in self._info["voices"]:
                    need_bytes += int(self._info["voices"][code]["size"])
                    n_files += int(self._info["voices"][code]["file_count"])
            need_gb = need_bytes / (1024 ** 3)
            self.space_lbl.setText(
                f"Estimated download: {need_gb:.2f} GB ({n_files:,} files)  •  Free disk space: {free_gb:.1f} GB"
            )
            if free_gb > 0 and free_gb < need_gb * 1.03:
                self.space_lbl.setStyleSheet("color: #f87171;")
            else:
                self.space_lbl.setStyleSheet("color: #4ade80;")

        def _start_dl(self):
            if self._dl_worker and self._dl_worker.isRunning():
                return
            dest = Path(self.dest_edit.text().strip() or str(Path.home() / "OpenZenless_ZZZ_PC")).expanduser()
            reg = self.region_combo.currentData() or "global"
            prof = self.profile_combo.currentData() or "assets"
            langs = [c for c, chk in self.voice_checks.items() if chk.isChecked()]
            cfg.set_cdn_voice_langs(langs)
            workers = self.workers_spin.value()

            self.log_box.clear()
            self.status_lbl.setText("Starting HoYoverse CDN download...")
            self.status_lbl.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.status_lbl.setVisible(True)
            self.pbar.setRange(0, 0)
            self.pbar.setVisible(True)
            self.btn_start.setEnabled(False)
            self.btn_refresh_info.setEnabled(False)
            self.btn_close.setEnabled(False)
            self.btn_cancel.setEnabled(True)

            self._dl_worker = CdnDownloadWorker(
                dest_root=dest,
                region=reg,
                profile=prof,
                voice_langs=langs,
                workers=workers,
                ignore_space=self.chk_skip_space.isChecked(),
            )
            self._dl_worker.log_line.connect(self.log_box.appendPlainText)
            self._dl_worker.progress_changed.connect(self._on_prog)
            self._dl_worker.finished_ok.connect(self._on_dl_ok)
            self._dl_worker.failed.connect(self._on_dl_fail)
            self._dl_worker.start()

        def _on_prog(self, pct: int, msg: str):
            self.status_lbl.setText(msg)
            self.status_lbl.setVisible(bool(msg))
            if pct < 0:
                self.pbar.setRange(0, 0)
            else:
                self.pbar.setRange(0, 100)
                self.pbar.setValue(max(0, min(100, pct)))

        def _cancel_dl(self):
            if self._dl_worker:
                self.status_lbl.setText("Pausing / cancelling download (progress saved)...")
                self.status_lbl.setStyleSheet("color: #fbbf24; font-weight: 600;")
                self._dl_worker.cancel()
                self.btn_cancel.setEnabled(False)

        def _reset_btns(self):
            self.pbar.setVisible(False)
            self.btn_start.setEnabled(True)
            self.btn_refresh_info.setEnabled(True)
            self.btn_close.setEnabled(True)
            self.btn_cancel.setEnabled(False)

        def _on_dl_ok(self, out_path: str):
            self._reset_btns()
            self.status_lbl.setStyleSheet("color: #4ade80; font-weight: 600;")
            self.dest_root = Path(out_path)
            self.accept()

        def _on_dl_fail(self, msg: str):
            self._reset_btns()
            self.status_lbl.setText(f"Stopped: {msg}")
            self.status_lbl.setStyleSheet("color: #f87171; font-weight: 600;")
            self.log_box.appendPlainText(f"ERROR: {msg}")
            _capture_handled_error(
                "CDN download failed",
                msg,
                context="cdn",
                details=self.log_box.toPlainText(),
            )
            QMessageBox.warning(self, "HoYoverse CDN Download", msg)

        def reject(self):
            if self._dl_worker and self._dl_worker.isRunning():
                self._dl_worker.cancel()
                _retire_thread(self._dl_worker, 5000)
            if self._info_worker and self._info_worker.isRunning():
                _retire_thread(self._info_worker, 2000)
            super().reject()

    class PhoneImportDialog(QDialog):
        def __init__(self, parent=None, default_dest: Path | None = None):
            super().__init__(parent)
            self.setWindowTitle("Load Zenless Zone Zero from Phone (ADB)")
            _fit_to_screen(self, 700, 520)
            self.dest_root: Path = default_dest or (Path.home() / "OpenZenless_ZZZ_Android")
            self._worker: PhoneImportWorker | None = None
            self._adb_worker: ToolsInstallWorker | None = None
            self._detected_pkg: str = "com.HoYoverse.Nap"
            self._devices: list[dict] = []

            lay = QVBoxLayout(self)
            lay.setContentsMargins(18, 16, 18, 16)
            lay.setSpacing(10)

            title = QLabel("Import ZZZ From Connected Android Phone (ADB)")
            title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f5d800;")
            lay.addWidget(title)

            dev_row = QHBoxLayout()
            dev_row.addWidget(QLabel("ADB Device:"))
            self.dev_combo = QComboBox()
            self.dev_combo.currentIndexChanged.connect(self._on_device_changed)
            dev_row.addWidget(self.dev_combo, 1)
            self.btn_install_adb = QPushButton("Auto-Install ADB")
            self.btn_install_adb.setObjectName("primaryBtn")
            self.btn_install_adb.setToolTip("Download & install portable Google Android Platform-Tools (`adb`) automatically")
            self.btn_install_adb.clicked.connect(self._auto_install_adb)
            dev_row.addWidget(self.btn_install_adb)
            self.btn_refresh = QPushButton("Refresh Devices")
            self.btn_refresh.clicked.connect(self._refresh_devices)
            dev_row.addWidget(self.btn_refresh)
            lay.addLayout(dev_row)

            wifi_row = QHBoxLayout()
            wifi_row.addWidget(QLabel("Wireless ADB:"))
            self.wifi_edit = QLineEdit()
            self.wifi_edit.setPlaceholderText("Optional phone IP:Port (e.g. 192.168.1.50:5555)")
            self.btn_wifi_connect = QPushButton("Connect")
            self.btn_wifi_connect.clicked.connect(self._connect_wireless)
            wifi_row.addWidget(self.wifi_edit, 1)
            wifi_row.addWidget(self.btn_wifi_connect)
            lay.addLayout(wifi_row)

            self.dev_status = QLabel("")
            self.dev_status.setWordWrap(True)
            lay.addWidget(self.dev_status)

            form = QFormLayout()
            form.setSpacing(8)
            self.remote_edit = QLineEdit()
            self.remote_edit.setPlaceholderText("/sdcard/Android/data/com.HoYoverse.Nap/files")
            form.addRow("Phone files/ Path:", self.remote_edit)

            dest_row = QHBoxLayout()
            self.dest_edit = QLineEdit(str(self.dest_root))
            btn_dest_browse = QPushButton("Browse...")
            btn_dest_browse.clicked.connect(self._browse_dest)
            dest_row.addWidget(self.dest_edit, 1)
            dest_row.addWidget(btn_dest_browse)
            form.addRow("Save To Folder:", dest_row)
            lay.addLayout(form)

            self.chk_files = QCheckBox("Pull game assets (Blocks/, Audio/, il2cpp/, revisions)")
            self.chk_files.setChecked(True)
            self.chk_apks = QCheckBox("Pull split APKs & extract base .blk packs (split_UnityDataAssetPack.apk)")
            self.chk_apks.setChecked(True)
            lay.addWidget(self.chk_files)
            lay.addWidget(self.chk_apks)

            self.transfer_status = QLabel("")
            self.transfer_status.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.transfer_status.setMinimumWidth(0)
            self.transfer_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.transfer_status.setVisible(False)
            lay.addWidget(self.transfer_status)

            self.progress = QProgressBar()
            self.progress.setVisible(False)
            lay.addWidget(self.progress)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setMaximumBlockCount(2000)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.log_box.setPlaceholderText("ADB transfer progress will appear here...")
            lay.addWidget(self.log_box, 1)

            btn_row = QHBoxLayout()
            self.btn_fallback_cdn = QPushButton("No Phone? Download PC Build (CDN)...")
            self.btn_fallback_cdn.setToolTip("Download official ZZZ PC build directly from HoYoverse CDN instead")
            self.btn_fallback_cdn.clicked.connect(self._fallback_to_cdn)
            btn_row.addWidget(self.btn_fallback_cdn)
            btn_row.addStretch()
            self.btn_cancel = QPushButton("Cancel")
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.clicked.connect(self._cancel_pull)
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self.reject)
            self.btn_start = QPushButton("Start Pull")
            self.btn_start.setObjectName("primaryBtn")
            self.btn_start.clicked.connect(self._start_pull)
            btn_row.addWidget(self.btn_cancel)
            btn_row.addWidget(self.btn_close)
            btn_row.addWidget(self.btn_start)
            lay.addLayout(btn_row)

            self._refresh_devices()

        def _auto_install_adb(self):
            if self._adb_worker and self._adb_worker.isRunning():
                return
            self.log_box.clear()
            self.transfer_status.setText("Installing Google Android Platform-Tools (ADB)...")
            self.transfer_status.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.transfer_status.setVisible(True)
            self.progress.setRange(0, 0)
            self.progress.setVisible(True)
            self.btn_install_adb.setEnabled(False)
            self.btn_refresh.setEnabled(False)

            self._adb_worker = ToolsInstallWorker(
                lambda lcb, pcb, ce: ensure_adb(log_cb=lcb, progress_cb=pcb, cancel_event=ce)
            )
            self._adb_worker.log_line.connect(self.log_box.appendPlainText)
            self._adb_worker.progress_changed.connect(self._on_progress)
            self._adb_worker.finished_ok.connect(self._on_adb_installed)
            self._adb_worker.failed.connect(self._on_adb_failed)
            self._adb_worker.start()

        def _on_adb_installed(self):
            self.progress.setVisible(False)
            self.btn_install_adb.setEnabled(True)
            self.btn_refresh.setEnabled(True)
            self.transfer_status.setStyleSheet("color: #4ade80; font-weight: 600;")
            self._refresh_devices()

        def _on_adb_failed(self, msg: str):
            self.progress.setVisible(False)
            self.btn_install_adb.setEnabled(True)
            self.btn_refresh.setEnabled(True)
            self.transfer_status.setText(f"ADB install failed: {msg}")
            self.transfer_status.setStyleSheet("color: #f87171; font-weight: 600;")
            _capture_handled_error("ADB install failed", msg, context="phone_import")
            QMessageBox.warning(self, "ADB Install Failed", msg)

        def _connect_wireless(self):
            if not find_adb():
                QMessageBox.information(self, "ADB Required", "Click 'Auto-Install ADB' first before connecting wirelessly.")
                return
            target = self.wifi_edit.text().strip()
            ok, msg = adb_connect_wireless(target)
            self.log_box.appendPlainText(msg)
            if not ok:
                _capture_handled_error("Wireless ADB failed", msg, context="phone_import")
                QMessageBox.warning(self, "Wireless ADB", msg)
            self._refresh_devices()

        def _fallback_to_cdn(self):
            dlg = CdnDownloadDialog(self)
            if dlg.exec() == QDialog.Accepted:
                self.dest_root = dlg.dest_root
                self.accept()

        def _browse_dest(self):
            start = self.dest_edit.text().strip() or str(Path.home())
            d = QFileDialog.getExistingDirectory(self, "Select Destination Folder", start)
            if d:
                self.dest_edit.setText(d)

        def _refresh_devices(self):
            self.dev_combo.blockSignals(True)
            self.dev_combo.clear()
            self._devices = []
            adb_exe = find_adb()
            self.btn_install_adb.setVisible(not bool(adb_exe))
            self.btn_wifi_connect.setEnabled(bool(adb_exe))
            if not adb_exe:
                self.dev_status.setText(
                    "ADB (`adb`) was not found. Click 'Auto-Install ADB' above to download portable Google Platform-Tools, "
                    "or use 'No Phone? Download PC Build (CDN)...' below."
                )
                self.dev_status.setStyleSheet("color: #f87171;")
                self.btn_start.setEnabled(False)
                self.dev_combo.blockSignals(False)
                return
            try:
                self._devices = list_adb_devices(adb=adb_exe)
            except Exception as ex:
                self.dev_status.setText(f"Failed to query ADB: {ex}")
                self.dev_status.setStyleSheet("color: #f87171;")
                self.btn_start.setEnabled(False)
                self.dev_combo.blockSignals(False)
                return

            for dev in self._devices:
                self.dev_combo.addItem(dev["label"], dev)
            self.dev_combo.blockSignals(False)

            if not self._devices:
                self.dev_status.setText(
                    "No ADB devices detected. Enable USB Debugging on your phone (or connect Wireless ADB), "
                    "or download the PC build directly via HoYoverse CDN below."
                )
                self.dev_status.setStyleSheet("color: #fbbf24;")
                self.btn_start.setEnabled(False)
                return
            self._on_device_changed(0)

        def _on_device_changed(self, idx: int):
            if idx < 0 or idx >= len(self._devices):
                self.btn_start.setEnabled(False)
                return
            dev = self._devices[idx]
            serial = dev["serial"]
            state = dev["state"]
            if state == "no_permissions":
                self.dev_status.setText(
                    f"Device {serial} has insufficient USB permissions (`no permissions`). "
                    "Add udev rules (e.g. install `android-udev`) or add your user to `plugdev`, replug USB, or connect via Wireless ADB."
                )
                self.dev_status.setStyleSheet("color: #f87171;")
                self.btn_start.setEnabled(False)
                return
            if state == "unauthorized":
                self.dev_status.setText(
                    f"Device {serial} is unauthorized. Unlock your phone and accept the 'Allow USB debugging?' prompt, then click Refresh Devices."
                )
                self.dev_status.setStyleSheet("color: #fbbf24;")
                self.btn_start.setEnabled(False)
                return
            if state != "device":
                self.dev_status.setText(f"Device {serial} is `{state}` and not ready for ADB transfer.")
                self.dev_status.setStyleSheet("color: #fbbf24;")
                self.btn_start.setEnabled(False)
                return

            pkg, apk_paths = detect_zzz_package(serial)
            if not pkg:
                self.dev_status.setText(
                    f"Connected to {serial}, but Zenless Zone Zero (`com.HoYoverse.Nap` / `com.miHoYo.Nap`) was not found on this device."
                )
                self.dev_status.setStyleSheet("color: #fbbf24;")
                self.btn_start.setEnabled(False)
                return

            self._detected_pkg = pkg
            remote_dir, msg = detect_remote_files_dir(serial, pkg)
            if remote_dir:
                self.remote_edit.setText(remote_dir)
                self.dev_status.setText(f"{pkg} ({len(apk_paths)} APKs). {msg}")
                self.dev_status.setStyleSheet("color: #4ade80;")
            else:
                if not self.remote_edit.text().strip():
                    self.remote_edit.setText(f"/sdcard/Download/{pkg}/files")
                self.dev_status.setText(f"Detected {pkg} ({len(apk_paths)} APKs). {msg}")
                self.dev_status.setStyleSheet("color: #fbbf24;")
            self.btn_start.setEnabled(True)

        def _start_pull(self):
            idx = self.dev_combo.currentIndex()
            if idx < 0 or idx >= len(self._devices):
                return
            if not self.chk_files.isChecked() and not self.chk_apks.isChecked():
                QMessageBox.information(self, "Nothing Selected", "Select at least one option to pull.")
                return
            dest = Path(self.dest_edit.text().strip() or str(Path.home() / "OpenZenless_ZZZ_Android")).expanduser()
            serial = self._devices[idx]["serial"]
            remote_dir = self.remote_edit.text().strip()

            self.log_box.clear()
            self.transfer_status.setText("Starting ADB import...")
            self.transfer_status.setStyleSheet("color: #f5d800; font-weight: 600;")
            self.transfer_status.setVisible(True)
            self.progress.setRange(0, 0)
            self.progress.setVisible(True)
            self.btn_start.setEnabled(False)
            self.btn_refresh.setEnabled(False)
            self.btn_close.setEnabled(False)
            self.btn_fallback_cdn.setEnabled(False)
            self.btn_cancel.setEnabled(True)
            self.log_box.appendPlainText(
                f"Device: {serial} | Package: {self._detected_pkg} | Destination: {dest}"
            )

            self._worker = PhoneImportWorker(
                dest_root=dest,
                serial=serial,
                pkg=self._detected_pkg,
                remote_files_dir=remote_dir,
                pull_files=self.chk_files.isChecked(),
                pull_apks=self.chk_apks.isChecked(),
            )
            self._worker.log_line.connect(self.log_box.appendPlainText)
            self._worker.progress_changed.connect(self._on_progress)
            self._worker.finished_ok.connect(self._on_pull_ok)
            self._worker.failed.connect(self._on_pull_fail)
            self._worker.start()

        def _on_progress(self, pct: int, status_text: str):
            self.transfer_status.setText(status_text)
            self.transfer_status.setVisible(bool(status_text))
            if pct < 0:
                self.progress.setRange(0, 0)
            else:
                self.progress.setRange(0, 100)
                self.progress.setValue(max(0, min(100, pct)))

        def _cancel_pull(self):
            if self._worker:
                self.transfer_status.setText("Cancelling ADB transfer...")
                self.transfer_status.setStyleSheet("color: #fbbf24; font-weight: 600;")
                self.log_box.appendPlainText("Cancellation requested; stopping active ADB process...")
                self._worker.cancel()
                self.btn_cancel.setEnabled(False)

        def _reset_controls(self):
            self.progress.setVisible(False)
            self.btn_start.setEnabled(True)
            self.btn_refresh.setEnabled(True)
            self.btn_close.setEnabled(True)
            self.btn_fallback_cdn.setEnabled(True)
            self.btn_cancel.setEnabled(False)

        def _on_pull_ok(self, out_path: str):
            self._reset_controls()
            self.transfer_status.setStyleSheet("color: #4ade80; font-weight: 600;")
            self.dest_root = Path(out_path)
            self.accept()

        def _on_pull_fail(self, msg: str):
            self._reset_controls()
            self.transfer_status.setText(f"Failed: {msg}")
            self.transfer_status.setStyleSheet("color: #f87171; font-weight: 600;")
            self.log_box.appendPlainText(f"ERROR: {msg}")
            _capture_handled_error(
                "ADB import failed",
                msg,
                context="phone_import",
                details=self.log_box.toPlainText(),
            )
            QMessageBox.warning(self, "ADB Import Failed", msg)

        def reject(self):
            for th in (self._worker, self._adb_worker):
                if th is not None and th.isRunning():
                    th.cancel()
                    th.wait(3000)
            super().reject()

    class GameRootDialog(QDialog):
        """Unified Game Data Source Manager for On-Demand CDN, Local Install, Bulk CDN, and Phone ADB."""

        def __init__(self, initial_root: Path, parent=None):
            super().__init__(parent)
            self.setWindowTitle("OpenGacha — Game Data Source Manager")
            _fit_to_screen(self, 680, 500)
            self.selected_root = initial_root

            lay = QVBoxLayout(self)
            lay.setContentsMargins(18, 16, 18, 16)
            lay.setSpacing(12)

            hdr_row = QHBoxLayout()
            hdr_row.setSpacing(8)
            title = QLabel("Game Sources")
            title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f5d800;")
            hdr_row.addWidget(title)
            hdr_row.addStretch()

            detected = cfg.scan_existing_game_installs()
            self.detected_combo = None
            self.btn_source_menu = QToolButton()
            self.btn_source_menu.setObjectName("menuBtn")
            self.btn_source_menu.setText("☰")
            self.btn_source_menu.setPopupMode(QToolButton.InstantPopup)
            self.btn_source_menu.setToolTip("Bulk CDN Download, Phone ADB, Detected Builds & Tools")
            src_menu = QMenu(self.btn_source_menu)
            act_bulk = QAction("Bulk HoYoverse CDN Download...", self)
            act_bulk.triggered.connect(self._download_from_cdn)
            src_menu.addAction(act_bulk)
            act_adb = QAction("Android Phone (USB / Wi-Fi ADB)...", self)
            act_adb.triggered.connect(self._load_from_phone)
            src_menu.addAction(act_adb)
            src_menu.addSeparator()
            if detected:
                det_menu = src_menu.addMenu(f"Detected Builds ({len(detected)})")
                for dp in detected:
                    fr = cfg.resolve_files_root(dp)
                    plat = "On-Demand CDN" if cfg.is_cdn_workspace_root(dp) else cfg.detect_build_platform(dp, fr)
                    act_det = QAction(f"[{plat}] {dp}", self)
                    act_det.triggered.connect(lambda _chk=False, p=str(dp): self.path_edit.setText(p))
                    det_menu.addAction(act_det)
            act_tools = QAction("Tools && Dependencies...", self)
            act_tools.triggered.connect(self._open_tools)
            src_menu.addAction(act_tools)
            self.btn_source_menu.setMenu(src_menu)
            hdr_row.addWidget(self.btn_source_menu)
            lay.addLayout(hdr_row)

            desc = QLabel(
                "Use zero-install On-Demand CDN streaming or point to a local ZZZ folder."
            )
            desc.setWordWrap(True)
            desc.setStyleSheet("color: #8f8f99; font-size: 11px;")
            lay.addWidget(desc)

            ws_box = QGroupBox("Active Workspace && On-Demand CDN")
            ws_lay = QVBoxLayout(ws_box)
            ws_lay.setSpacing(8)

            if cfg.has_saved_game_root() and cfg.is_valid_game_root(initial_root):
                start_val = str(initial_root)
            elif detected:
                start_val = str(detected[0])
            else:
                start_val = str(Path.home() / "OpenZenless_ZZZ_CDN")

            path_row = QHBoxLayout()
            path_row.addWidget(QLabel("Workspace:"))
            self.path_edit = QLineEdit(start_val)
            self.path_edit.setPlaceholderText("Select ZZZ folder or On-Demand CDN workspace...")
            self.path_edit.textChanged.connect(lambda _t: self._validate_path())
            btn_browse = QPushButton("Browse...")
            btn_browse.clicked.connect(self._browse)
            path_row.addWidget(self.path_edit, 1)
            path_row.addWidget(btn_browse)
            ws_lay.addLayout(path_row)

            cdn_opts = QHBoxLayout()
            self.chk_auto_cdn = QCheckBox("Auto-pull missing .blk from HoYoverse CDN (On-Demand)")
            self.chk_auto_cdn.setChecked(cfg.is_auto_cdn_pull_enabled())
            self.chk_auto_cdn.stateChanged.connect(lambda _s: self._validate_path())
            cdn_opts.addWidget(self.chk_auto_cdn, 1)
            cdn_opts.addWidget(QLabel("Server:"))
            self.cdn_region_combo = QComboBox()
            for rkey, rmeta in REGIONS.items():
                self.cdn_region_combo.addItem(rmeta["label"], rkey)
            cur_reg_idx = self.cdn_region_combo.findData(cfg.get_cdn_region())
            if cur_reg_idx >= 0:
                self.cdn_region_combo.setCurrentIndex(cur_reg_idx)
            cdn_opts.addWidget(self.cdn_region_combo)
            ws_lay.addLayout(cdn_opts)

            voice_pref_row = QHBoxLayout()
            voice_pref_row.addWidget(QLabel("CDN Voice Packs:"))
            self.cdn_voice_checks: dict[str, QCheckBox] = {}
            saved_vlangs = set(cfg.get_cdn_voice_langs())
            for code, label in VOICE_LANGS:
                vchk = QCheckBox(label)
                vchk.setChecked(code in saved_vlangs)
                self.cdn_voice_checks[code] = vchk
                voice_pref_row.addWidget(vchk)
            voice_pref_row.addStretch()
            ws_lay.addLayout(voice_pref_row)

            self.status_lbl = QLabel("")
            self.status_lbl.setWordWrap(True)
            self.status_lbl.setStyleSheet("font-size: 11px;")
            ws_lay.addWidget(self.status_lbl)
            lay.addWidget(ws_box)

            def _make_card(card_title: str, body: str, btn_label: str, slot, primary: bool = False) -> QFrame:
                card = QFrame()
                card.setObjectName("sourceCard")
                card.setMinimumHeight(124)
                c_lay = QVBoxLayout(card)
                c_lay.setContentsMargins(14, 12, 14, 12)
                c_lay.setSpacing(8)
                t_lbl = QLabel(card_title)
                t_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #f5d800;" if primary else "font-size: 13px; font-weight: 700; color: #ecece8;")
                b_lbl = QLabel(body)
                b_lbl.setWordWrap(True)
                b_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
                c_lay.addWidget(t_lbl)
                c_lay.addWidget(b_lbl, 1)
                btn = QPushButton(btn_label)
                btn.setMinimumHeight(28)
                if primary:
                    btn.setObjectName("primaryBtn")
                btn.clicked.connect(slot)
                c_lay.addWidget(btn)
                return card

            cards_row = QHBoxLayout()
            cards_row.setSpacing(12)
            self.card_ondemand = _make_card(
                "On-Demand CDN (Zero-Install)",
                "Browse 196 characters & 320 maps immediately (0 GB upfront) and pull only required .blk files on export.",
                "Start On-Demand Mode",
                self._start_ondemand_mode,
                primary=True,
            )
            local_body = (
                f"Detected install: {detected[0]}"
                if detected
                else "Select an existing ZenlessZoneZero Game folder or pulled Android files/ directory on disk."
            )
            self.card_local = _make_card(
                "Local Installation (PC / Android)",
                local_body,
                "Browse Local Folder...",
                self._browse,
            )
            cards_row.addWidget(self.card_ondemand, 1)
            cards_row.addWidget(self.card_local, 1)
            lay.addLayout(cards_row, 1)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(8)
            hint_lbl = QLabel("Bulk CDN, Phone ADB & Tools in ☰")
            hint_lbl.setStyleSheet("color: #7e7e8a; font-size: 11px;")
            btn_row.addWidget(hint_lbl)
            btn_row.addStretch()
            self.btn_skip = QPushButton("Cancel")
            self.btn_skip.clicked.connect(self.reject)
            self.btn_continue = QPushButton("Use Selected Workspace")
            self.btn_continue.setObjectName("primaryBtn")
            self.btn_continue.clicked.connect(self._accept_root)
            btn_row.addWidget(self.btn_skip)
            btn_row.addWidget(self.btn_continue)
            lay.addLayout(btn_row)

            self._validate_path()

        def _browse(self):
            start = self.path_edit.text().strip() or str(Path.home())
            d = QFileDialog.getExistingDirectory(self, "Select ZZZ Game Installation", start)
            if d:
                self.path_edit.setText(d)

        def _start_ondemand_mode(self):
            cur = self.path_edit.text().strip()
            cur_p = Path(cur).expanduser() if cur else (Path.home() / "OpenZenless_ZZZ_CDN")
            if cur_p.exists() and cfg.is_valid_game_root(cur_p) and not cfg.is_cdn_workspace_root(cur_p):
                dest = Path.home() / "OpenZenless_ZZZ_CDN"
            else:
                dest = cur_p
            reg = str(self.cdn_region_combo.currentData() or "global")
            cdn_downloader.init_cdn_workspace(dest, region=reg)
            ensure_prebuilt_index_loaded()
            self.chk_auto_cdn.setChecked(True)
            self.path_edit.setText(str(dest))
            self._accept_root()

        def _load_from_phone(self):
            cur = self.path_edit.text().strip()
            default_dest = Path(cur) if (cur and not cur.endswith("_CDN")) else (Path.home() / "OpenZenless_ZZZ_Android")
            dlg = PhoneImportDialog(self, default_dest=default_dest)
            if dlg.exec() == QDialog.Accepted:
                self.path_edit.setText(str(dlg.dest_root))
                self._validate_path()

        def _download_from_cdn(self):
            cur = self.path_edit.text().strip()
            default_dest = Path(cur) if (cur and not cur.endswith("_CDN")) else (Path.home() / "OpenZenless_ZZZ_PC")
            dlg = CdnDownloadDialog(self, default_dest=default_dest)
            if dlg.exec() == QDialog.Accepted:
                self.path_edit.setText(str(dlg.dest_root))
                self._validate_path()

        def _open_tools(self):
            cur = Path(self.path_edit.text().strip() or str(self.selected_root))
            ToolsManagerDialog(cur, self).exec()

        def _validate_path(self):
            text = self.path_edit.text().strip()
            p = Path(text).expanduser() if text else None
            auto_cdn = self.chk_auto_cdn.isChecked()
            if p and cfg.is_cdn_workspace_root(p):
                fr = cfg.resolve_files_root(p)
                n_blk = len(list((fr / "Blocks").glob("*.blk"))) if (fr / "Blocks").is_dir() else 0
                self.status_lbl.setText(
                    f"Ready: On-Demand CDN Workspace ({n_blk:,} cached .blk) at {p}"
                )
                self.status_lbl.setStyleSheet("color: #4ade80;")
                self.btn_continue.setEnabled(True)
            elif p and cfg.is_valid_game_root(p):
                fr = cfg.resolve_files_root(p)
                plat = cfg.detect_build_platform(p, fr)
                extra = " (missing .blks will auto-pull via CDN)" if auto_cdn else ""
                self.status_lbl.setText(f"Detected valid ZZZ files ({plat}) at: {fr}{extra}")
                self.status_lbl.setStyleSheet("color: #4ade80;")
                self.btn_continue.setEnabled(True)
            elif p and auto_cdn:
                self.status_lbl.setText(
                    f"Ready for On-Demand CDN Mode — will initialize workspace at {p} with the bundled catalog."
                )
                self.status_lbl.setStyleSheet("color: #f5d800;")
                self.btn_continue.setEnabled(True)
            else:
                self.status_lbl.setText(
                    "No ZZZ Blocks/ or .blk/.pck files detected yet. Choose one of the 4 sources below or enable On-Demand Mode."
                )
                self.status_lbl.setStyleSheet("color: #fbbf24;")
                self.btn_continue.setEnabled(False)

        def _accept_root(self):
            raw = self.path_edit.text().strip() or str(Path.home() / "OpenZenless_ZZZ_CDN")
            p = Path(raw).expanduser()
            auto_cdn = self.chk_auto_cdn.isChecked()
            reg = str(self.cdn_region_combo.currentData() or "global")
            cfg.set_cdn_preferences(auto_pull=auto_cdn, region=reg)
            if hasattr(self, "cdn_voice_checks"):
                cfg.set_cdn_voice_langs([c for c, ch in self.cdn_voice_checks.items() if ch.isChecked()])
            if auto_cdn and not cfg.is_valid_game_root(p):
                cdn_downloader.init_cdn_workspace(p, region=reg)
            self.selected_root = p
            cfg.GAME_ROOT = p
            cfg.save_user_config({"game_root": str(p)})
            self.accept()

    def _open_crash_folder():
        cfg.CRASH_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(cfg.CRASH_REPORTS_DIR)))

    def _copy_and_open_github(markdown_text: str, gh_url: str, btn: QPushButton | None = None):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(markdown_text)
        QDesktopServices.openUrl(QUrl(gh_url))
        if btn is not None:
            btn.setText("Opened GitHub (Copied!)")

    class ErrorReportDialog(QDialog):
        def __init__(self, report: dict, parent=None):
            super().__init__(parent)
            self.report = report
            self.setWindowTitle("OpenGacha — Unexpected Error Report")
            _fit_to_screen(self, 740, 560)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(10)

            banner = QFrame()
            banner.setStyleSheet(
                "QFrame { background-color: #1c1012; border: 1px solid #3f2024; border-left: 3px solid #ef4444; border-radius: 0px; }"
            )
            b_lay = QVBoxLayout(banner)
            b_lay.setContentsMargins(12, 10, 12, 10)
            b_lay.setSpacing(4)
            ttl = QLabel(str(report.get("title") or "Unexpected Error"))
            ttl.setWordWrap(True)
            ttl.setStyleSheet("color: #fca5a5; font-size: 14px; font-weight: 700; border: none; background: transparent;")
            b_lay.addWidget(ttl)
            md_path = str(report.get("md_path") or "")
            note_txt = (
                "An automatic redacted crash report was saved locally (home directory & username scrubbed)."
                + (f"\nSaved to: {md_path}" if md_path else "")
            )
            sub = QLabel(note_txt)
            sub.setWordWrap(True)
            sub.setStyleSheet("color: #c9c9d2; font-size: 11px; border: none; background: transparent;")
            b_lay.addWidget(sub)
            lay.addWidget(banner)

            self.preview = QPlainTextEdit()
            self.preview.setReadOnly(True)
            self.preview.setFont(QFont("Monospace", 9))
            self.preview.setPlainText(str(report.get("markdown") or error_reporting.format_report_markdown(report)))
            lay.addWidget(self.preview, 1)

            self.chk_auto = QCheckBox("Auto-open this dialog on unexpected errors")
            self.chk_auto.setChecked(cfg.is_auto_error_reporting_enabled())
            self.chk_auto.toggled.connect(cfg.set_auto_error_reporting)
            lay.addWidget(self.chk_auto)

            btn_row = QHBoxLayout()
            self.btn_github = QPushButton("Report on GitHub")
            self.btn_github.setObjectName("primaryBtn")
            self.btn_github.setToolTip("Copies full report to clipboard and opens a pre-filled GitHub Issue")
            self.btn_github.clicked.connect(
                lambda: _copy_and_open_github(
                    self.preview.toPlainText(),
                    str(self.report.get("github_url") or cfg.GITHUB_ISSUES_URL),
                    self.btn_github,
                )
            )
            self.btn_copy = QPushButton("Copy Report")
            self.btn_copy.clicked.connect(self._copy_report)
            self.btn_folder = QPushButton("Open Crash Folder")
            self.btn_folder.clicked.connect(_open_crash_folder)
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self.accept)
            btn_row.addWidget(self.btn_github)
            btn_row.addWidget(self.btn_copy)
            btn_row.addWidget(self.btn_folder)
            btn_row.addStretch()
            btn_row.addWidget(self.btn_close)
            lay.addLayout(btn_row)

        def _copy_report(self):
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(self.preview.toPlainText())
            self.btn_copy.setText("Copied!")

    class CrashReportsDialog(QDialog):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("OpenGacha — Report Bug & Crash Logs")
            _fit_to_screen(self, 860, 600)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(10)

            top_row = QHBoxLayout()
            hdr = QLabel("Captured Crash & Error Logs (home directories and usernames automatically scrubbed)")
            hdr.setStyleSheet("color: #c9c9d2; font-size: 12px; font-weight: 600;")
            self.chk_auto = QCheckBox("Enable Auto Error Reporting")
            self.chk_auto.setChecked(cfg.is_auto_error_reporting_enabled())
            self.chk_auto.toggled.connect(cfg.set_auto_error_reporting)
            top_row.addWidget(hdr, 1)
            top_row.addWidget(self.chk_auto)
            lay.addLayout(top_row)

            split = QSplitter(Qt.Horizontal)
            self.report_list = QListWidget()
            self.report_list.currentRowChanged.connect(self._on_select)
            self.preview = QPlainTextEdit()
            self.preview.setReadOnly(True)
            self.preview.setFont(QFont("Monospace", 9))
            split.addWidget(self.report_list)
            split.addWidget(self.preview)
            split.setStretchFactor(0, 1)
            split.setStretchFactor(1, 2)
            lay.addWidget(split, 1)

            btn_row = QHBoxLayout()
            self.btn_report_sel = QPushButton("Report Selected on GitHub")
            self.btn_report_sel.setObjectName("primaryBtn")
            self.btn_report_sel.clicked.connect(self._report_selected)
            self.btn_new_bug = QPushButton("New Bug Report (GitHub)")
            self.btn_new_bug.clicked.connect(self._new_bug_report)
            self.btn_copy = QPushButton("Copy")
            self.btn_copy.clicked.connect(self._copy_preview)
            self.btn_folder = QPushButton("Open Folder")
            self.btn_folder.clicked.connect(_open_crash_folder)
            self.btn_clear = QPushButton("Clear Logs")
            self.btn_clear.clicked.connect(self._clear_logs)
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self.accept)
            btn_row.addWidget(self.btn_report_sel)
            btn_row.addWidget(self.btn_new_bug)
            btn_row.addWidget(self.btn_copy)
            btn_row.addWidget(self.btn_folder)
            btn_row.addWidget(self.btn_clear)
            btn_row.addStretch()
            btn_row.addWidget(self.btn_close)
            lay.addLayout(btn_row)

            self._reports: list[dict] = []
            self._reload_list()

        def _reload_list(self):
            self._reports = error_reporting.list_crash_reports(limit=30)
            self.report_list.clear()
            for rep in self._reports:
                ts = str(rep.get("timestamp") or "").replace(" UTC", "")
                ctx = str(rep.get("context") or "runtime")
                ttl = str(rep.get("title") or "Unexpected Error")
                self.report_list.addItem(QListWidgetItem(f"[{ts}] ({ctx}) {ttl[:60]}"))
            if self._reports:
                self.report_list.setCurrentRow(0)
                self.btn_report_sel.setEnabled(True)
                self.btn_copy.setEnabled(True)
            else:
                self.preview.setPlainText(
                    "No crash reports recorded yet.\n\n"
                    "Click 'New Bug Report (GitHub)' to submit diagnostics or feature feedback directly."
                )
                self.btn_report_sel.setEnabled(False)
                self.btn_copy.setEnabled(False)

        def _on_select(self, row: int):
            if 0 <= row < len(self._reports):
                rep = self._reports[row]
                self.preview.setPlainText(str(rep.get("markdown") or error_reporting.format_report_markdown(rep)))

        def _report_selected(self):
            row = self.report_list.currentRow()
            if 0 <= row < len(self._reports):
                rep = self._reports[row]
                _copy_and_open_github(
                    self.preview.toPlainText(),
                    str(rep.get("github_url") or error_reporting.build_github_issue_url(rep)),
                    self.btn_report_sel,
                )

        def _new_bug_report(self):
            rep = error_reporting.capture_error_report(
                title="Bug Report",
                message="Describe what happened and steps to reproduce:",
                context="manual",
                save=False,
            )
            _copy_and_open_github(rep["markdown"], rep["github_url"], self.btn_new_bug)

        def _copy_preview(self):
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(self.preview.toPlainText())
            self.btn_copy.setText("Copied!")

        def _clear_logs(self):
            error_reporting.clear_crash_reports()
            self._reload_list()

    class _QueueSignals(QObject):
        event_received = Signal(str, object)

    class _AudioPreviewSignals(QObject):
        decoded = Signal(int, str, str)

    class _UpdateCheckSignals(QObject):
        result_ready = Signal(dict, bool)

    class _PatchDiffSignals(QObject):
        result_ready = Signal(dict)

    class UpdateAvailableDialog(QDialog):
        def __init__(self, info: dict, parent=None):
            super().__init__(parent)
            self.info = dict(info or {})
            self.setWindowTitle("OpenGacha Update Available")
            self.resize(580, 440)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            latest = str(self.info.get("latest_version") or "?")
            cur = str(self.info.get("current_version") or __version__)
            pub = str(self.info.get("published_at") or "")[:10]
            hdr = QLabel(f"OpenGacha v{latest} is available!")
            hdr.setStyleSheet("font-size: 16px; font-weight: 700; color: #f5d800;")
            lay.addWidget(hdr)

            sub_txt = f"Installed: v{cur}  •  Latest: v{latest}"
            if pub:
                sub_txt += f"  •  Released: {pub}"
            sub = QLabel(sub_txt)
            sub.setStyleSheet("color: #8f8f99; font-size: 12px;")
            lay.addWidget(sub)

            asset = self.info.get("asset")
            if isinstance(asset, dict) and asset.get("name"):
                sz_s = f" ({human_size(asset['size'])})" if asset.get("size") else ""
                albl = QLabel(f"Recommended download for this OS: {asset['name']}{sz_s}")
                albl.setStyleSheet("color: #d4d4dc; font-size: 12px; font-weight: 600;")
                lay.addWidget(albl)

            notes_view = QTextBrowser()
            notes_view.setOpenExternalLinks(True)
            notes = str(self.info.get("release_notes") or "").strip()
            if notes:
                notes_view.setMarkdown(notes)
            else:
                notes_view.setPlainText("No release notes provided.")
            lay.addWidget(notes_view, 1)

            foot = QHBoxLayout()
            dl_url = asset.get("download_url") if isinstance(asset, dict) else ""
            self._install_dialog = None
            if dl_url:
                if updater.is_self_update_supported():
                    btn_dl = QPushButton("Download && Install")
                    btn_dl.setObjectName("primaryBtn")
                    btn_dl.clicked.connect(self._open_installer)
                else:
                    btn_dl = QPushButton(f"Download {asset.get('name', 'Release')}")
                    btn_dl.setObjectName("primaryBtn")
                    btn_dl.clicked.connect(lambda _=False, u=dl_url: QDesktopServices.openUrl(QUrl(u)))
                foot.addWidget(btn_dl)
            rel_url = str(self.info.get("release_url") or cfg.GITHUB_RELEASES_URL)
            btn_rel = QPushButton("View on GitHub")
            btn_rel.clicked.connect(lambda _=False, u=rel_url: QDesktopServices.openUrl(QUrl(u)))
            foot.addWidget(btn_rel)
            foot.addStretch()
            btn_skip = QPushButton("Skip This Version")
            btn_skip.clicked.connect(self._skip_version)
            foot.addWidget(btn_skip)
            btn_later = QPushButton("Later")
            btn_later.clicked.connect(self.accept)
            foot.addWidget(btn_later)
            lay.addLayout(foot)

        def _open_installer(self):
            self._install_dialog = UpdateInstallDialog(self.info, self)
            self._install_dialog.exec()

        def _skip_version(self):
            ver = str(self.info.get("latest_version") or "").strip()
            if ver:
                cfg.set_skipped_update_version(ver)
            self.reject()

    class _UpdateDownloadWorker(QThread):
        progress = Signal(int, str)
        ready = Signal(dict)
        failed = Signal(str)

        def __init__(self, info: dict):
            super().__init__()
            self.info = dict(info or {})
            self._cancel_event = threading.Event()

        def cancel(self):
            self._cancel_event.set()

        def run(self):
            try:
                res = updater.download_update(
                    self.info,
                    progress_cb=self._progress,
                    cancel_event=self._cancel_event,
                )
                if self._cancel_event.is_set():
                    self.failed.emit("Update download cancelled.")
                    return
                self.ready.emit(res)
            except updater.UpdateCancelled:
                self.failed.emit("Update download cancelled.")
            except Exception as exc:
                self.failed.emit(str(exc))

        def _progress(self, done: int, total: int, msg: str):
            pct = int((done * 100) / total) if total > 0 else -1
            suffix = human_size(done) + (f" / {human_size(total)}" if total > 0 else "")
            self.progress.emit(pct, f"{msg} {suffix}")

    class UpdateInstallDialog(QDialog):
        def __init__(self, info: dict, parent=None):
            super().__init__(parent)
            self.info = dict(info or {})
            self.download: dict | None = None
            self.worker = None
            self._last_prog_milestone = -1
            self.setWindowTitle("Download & Install OpenGacha Update")
            _fit_to_screen(self, 620, 430)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            latest = str(self.info.get("latest_version") or "?")
            title = QLabel(f"Installing OpenGacha v{latest}")
            title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f5d800;")
            lay.addWidget(title)

            self.status_lbl = QLabel("Preparing download...")
            self.status_lbl.setWordWrap(True)
            self.status_lbl.setStyleSheet("color: #c9c9d2; font-size: 12px;")
            lay.addWidget(self.status_lbl)

            self.pbar = QProgressBar()
            self.pbar.setRange(0, 0)
            lay.addWidget(self.pbar)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.log_box.setPlaceholderText("Download and verification log...")
            lay.addWidget(self.log_box, 1)

            foot = QHBoxLayout()
            self.btn_install = QPushButton("Install && Restart")
            self.btn_install.setObjectName("primaryBtn")
            self.btn_install.setEnabled(False)
            self.btn_install.clicked.connect(self._install)
            self.btn_cancel = QPushButton("Cancel")
            self.btn_cancel.clicked.connect(self._cancel)
            self.btn_manual = QPushButton("Open Release Page")
            rel_url = str(self.info.get("release_url") or cfg.GITHUB_RELEASES_URL)
            self.btn_manual.clicked.connect(lambda _=False, u=rel_url: QDesktopServices.openUrl(QUrl(u)))
            foot.addWidget(self.btn_install)
            foot.addWidget(self.btn_cancel)
            foot.addWidget(self.btn_manual)
            foot.addStretch()
            lay.addLayout(foot)

            QTimer.singleShot(0, self._start)

        def _start(self):
            if self.worker is not None and self.worker.isRunning():
                return
            self.btn_install.setEnabled(False)
            self.btn_cancel.setEnabled(True)
            self.pbar.setRange(0, 0)
            self.log_box.appendPlainText("Downloading update from GitHub Releases...")
            self.worker = _UpdateDownloadWorker(self.info)
            self.worker.progress.connect(self._on_progress)
            self.worker.ready.connect(self._on_ready)
            self.worker.failed.connect(self._on_failed)
            self.worker.start()

        def _on_progress(self, pct: int, msg: str):
            if pct < 0:
                self.pbar.setRange(0, 0)
                self.status_lbl.setText(msg)
                return
            pct_i = max(0, min(100, int(pct)))
            self.pbar.setRange(0, 100)
            self.pbar.setValue(pct_i)
            self.status_lbl.setText(msg)
            milestone = (pct_i // 10) * 10
            if milestone > self._last_prog_milestone or pct_i == 100:
                self._last_prog_milestone = milestone
                self.log_box.appendPlainText(msg)

        def _on_ready(self, res: dict):
            self.download = res
            self.pbar.setRange(0, 100)
            self.pbar.setValue(100)
            self.btn_cancel.setEnabled(False)
            self.btn_install.setEnabled(True)
            verified = bool(res.get("verified"))
            note = "SHA-256 verified" if verified else "checksum not published; size downloaded"
            self.status_lbl.setText(
                f"Downloaded {res.get('name', 'update')} ({human_size(int(res.get('size') or 0))}) • {note}. "
                "Restart OpenGacha to finish installing."
            )
            self.log_box.appendPlainText(self.status_lbl.text())

        def _on_failed(self, msg: str):
            self.pbar.setRange(0, 100)
            self.pbar.setValue(0)
            self.btn_cancel.setEnabled(False)
            self.btn_install.setEnabled(False)
            self.status_lbl.setText(f"Update download failed: {msg}")
            self.log_box.appendPlainText(f"[ERROR] {msg}")

        def _install(self):
            if not self.download:
                return
            ans = QMessageBox.question(
                self,
                "Restart & Install",
                "OpenGacha will close, install the downloaded update, and restart automatically.\n\n"
                "Your exports, settings, caches, and game sources will be kept.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if ans != QMessageBox.Yes:
                return
            try:
                updater.install_downloaded_update(self.download, self.info)
            except Exception as exc:
                QMessageBox.critical(self, "Update Install Failed", f"Could not stage the update:\n{exc}")
                self.log_box.appendPlainText(f"[ERROR] {exc}")
                return
            self.btn_install.setEnabled(False)
            self.btn_cancel.setEnabled(False)
            self.status_lbl.setText("Update staged. OpenGacha will restart in a moment...")
            self.log_box.appendPlainText("Update staged. Restarting...")
            app = QApplication.instance()
            if app is not None:
                QTimer.singleShot(250, app.quit)

        def _cancel(self):
            if self.worker is not None and self.worker.isRunning():
                self.worker.cancel()
                self.btn_cancel.setEnabled(False)
                self.status_lbl.setText("Cancelling update download...")
                return
            self.reject()

        def reject(self):
            if self.worker is not None and self.worker.isRunning():
                self.worker.cancel()
                self.worker.wait(2500)
            super().reject()

    class _PipRepairWorker(QThread):
        log_line = Signal(str)
        done = Signal(bool, str)

        def __init__(self, requirements: Path):
            super().__init__()
            self.requirements = requirements
            self._cancel_event = threading.Event()
            self._proc: subprocess.Popen | None = None

        def cancel(self):
            self._cancel_event.set()
            proc = self._proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass

        def run(self):
            try:
                self._proc = subprocess.Popen(
                    [sys.executable, "-m", "pip", "install", "--upgrade", "-r", str(self.requirements)],
                    cwd=str(cfg.APP_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **cfg.subprocess_no_window_kwargs(),
                )
                assert self._proc.stdout is not None
                for line in self._proc.stdout:
                    if self._cancel_event.is_set():
                        try:
                            self._proc.terminate()
                        except Exception:
                            pass
                        break
                    line = line.rstrip()
                    if line:
                        self.log_line.emit(line)
                rc = self._proc.wait()
                if self._cancel_event.is_set():
                    self.done.emit(False, "Python dependency repair cancelled.")
                else:
                    self.done.emit(rc == 0, f"pip install exited with code {rc}.")
            except Exception as exc:
                self.done.emit(False, str(exc))

    class DiagnosticsDialog(QDialog):
        def __init__(self, game_root: Path, parent=None, *, open_tools_cb=None):
            super().__init__(parent)
            self.game_root = game_root
            self._open_tools_cb = open_tools_cb
            self.snapshot = diagnostics.collect_snapshot(game_root)
            self.gl_info: dict | None = None
            self._pip_worker: _PipRepairWorker | None = None
            self.setWindowTitle("OpenGacha — Diagnostics & Repair Center")
            _fit_to_screen(self, 980, 720)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            hdr = QHBoxLayout()
            title = QLabel("Diagnostics & Repair Center")
            title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f5d800;")
            self.status_lbl = QLabel("")
            self.status_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            hdr.addWidget(title)
            hdr.addStretch()
            hdr.addWidget(self.status_lbl)
            lay.addLayout(hdr)

            self.tabs = QTabWidget()
            self.report_view = QPlainTextEdit()
            self.report_view.setReadOnly(True)
            self.report_view.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.tabs.addTab(self.report_view, "Environment & OpenGL")
            self.log_view = QPlainTextEdit()
            self.log_view.setReadOnly(True)
            self.log_view.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.log_view.setPlaceholderText("Repair and diagnostic logs appear here...")
            self.tabs.addTab(self.log_view, "Logs")
            lay.addWidget(self.tabs, 1)

            row1 = QHBoxLayout()
            self.btn_gl = QPushButton("Test OpenGL")
            self.btn_gl.setObjectName("primaryBtn")
            self.btn_gl.clicked.connect(self._run_gl_test)
            self.btn_copy = QPushButton("Copy Diagnostics")
            self.btn_copy.clicked.connect(self._copy_report)
            self.btn_refresh = QPushButton("Refresh")
            self.btn_refresh.clicked.connect(self._refresh)
            self.btn_logs = QPushButton("Open Logs Folder")
            self.btn_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(cfg.DATA_DIR))))
            self.btn_crashes = QPushButton("Open Crash Reports")
            self.btn_crashes.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(cfg.CRASH_REPORTS_DIR))))
            for b in (self.btn_gl, self.btn_copy, self.btn_refresh, self.btn_logs, self.btn_crashes):
                row1.addWidget(b)
            row1.addStretch()
            lay.addLayout(row1)

            row2 = QHBoxLayout()
            self.btn_safe = QPushButton("Restart in Safe Mode")
            self.btn_safe.setToolTip("Restart with software OpenGL for VMs, RDP, and broken GPU drivers")
            self.btn_safe.clicked.connect(lambda: self._restart(safe=True))
            self.btn_normal = QPushButton("Restart Normally")
            self.btn_normal.clicked.connect(lambda: self._restart(safe=False))
            self.btn_repair = QPushButton("Repair Installation")
            self.btn_repair.clicked.connect(self._repair)
            self.btn_rollback = QPushButton("Rollback Last Update")
            self.btn_rollback.setEnabled(updater.rollback_available())
            self.btn_rollback.clicked.connect(self._rollback)
            self.btn_tools = QPushButton("Tools && Dependencies...")
            self.btn_tools.clicked.connect(self._open_tools)
            for b in (self.btn_safe, self.btn_normal, self.btn_repair, self.btn_rollback, self.btn_tools):
                row2.addWidget(b)
            row2.addStretch()
            self.btn_close = QPushButton("Close")
            self.btn_close.clicked.connect(self.accept)
            row2.addWidget(self.btn_close)
            lay.addLayout(row2)

            self._refresh()

        def _report_text(self) -> str:
            return diagnostics.format_snapshot(self.snapshot, self.gl_info)

        def _refresh(self):
            self.snapshot = diagnostics.collect_snapshot(self.game_root)
            self.report_view.setPlainText(self._report_text())
            if self.log_view.toPlainText().strip() == "":
                parts: list[str] = []
                app_log = diagnostics.log_file_path()
                app_tail = diagnostics.read_log_tail(app_log)
                if app_tail.strip():
                    parts.append(f"=== {app_log.name} ===\n{app_tail.strip()}")
                setup_log = Path(cfg.DATA_DIR) / "setup.log"
                setup_tail = diagnostics.read_log_tail(setup_log)
                if setup_tail.strip():
                    parts.append(f"=== setup.log ===\n{setup_tail.strip()}")
                if parts:
                    self.log_view.setPlainText("\n\n".join(parts))
            self.status_lbl.setText("Environment refreshed")

        def _run_gl_test(self):
            self.status_lbl.setText("Probing OpenGL...")
            QApplication.processEvents()
            self.gl_info = diagnostics.probe_opengl()
            self.report_view.setPlainText(self._report_text())
            if self.gl_info.get("ok"):
                mode = "software" if self.gl_info.get("software") else "hardware"
                self.status_lbl.setText(f"OpenGL OK ({mode})")
            else:
                self.status_lbl.setText("OpenGL FAILED — try Restart in Safe Mode")
                self.log_view.appendPlainText(f"[OpenGL] {self.gl_info.get('error')}")

        def _copy_report(self):
            cb = QApplication.clipboard()
            cb.setText(self._report_text())
            self.status_lbl.setText("Diagnostics copied to clipboard")

        def _restart(self, *, safe: bool):
            label = "Safe Mode (software OpenGL)" if safe else "normal mode"
            if QMessageBox.question(
                self,
                "Restart OpenGacha",
                f"Restart OpenGacha in {label}?\n\nYour current window will close and reopen automatically.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            ) != QMessageBox.Yes:
                return
            try:
                diagnostics.restart_app(safe_gl=safe)
            except Exception as exc:
                QMessageBox.critical(self, "Restart Failed", f"Could not restart OpenGacha:\n{exc}")
                return
            self.status_lbl.setText("Restarting...")
            app = QApplication.instance()
            if app is not None:
                QTimer.singleShot(200, app.quit)

        def _repair(self):
            plan = diagnostics.restart_plan(repair=True)
            if plan.get("kind") == "launcher":
                if QMessageBox.question(
                    self,
                    "Repair Installation",
                    "Re-extract the application payload, rebuild the Python environment, and restart OpenGacha?\n\n"
                    "Your settings, exports, caches, and game sources will be kept.",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                ) != QMessageBox.Yes:
                    return
                try:
                    diagnostics.repair_installation()
                except Exception as exc:
                    QMessageBox.critical(self, "Repair Failed", f"Could not start the launcher repair:\n{exc}")
                    return
                self.status_lbl.setText("Repairing and restarting...")
                app = QApplication.instance()
                if app is not None:
                    QTimer.singleShot(200, app.quit)
                return
            req = Path(cfg.APP_DIR) / "requirements.txt"
            if not req.is_file():
                QMessageBox.warning(self, "Repair Unavailable", f"requirements.txt was not found at:\n{req}")
                return
            if self._pip_worker is not None and self._pip_worker.isRunning():
                return
            self.tabs.setCurrentWidget(self.log_view)
            self.log_view.appendPlainText("[Repair] Upgrading Python dependencies...")
            self.btn_repair.setEnabled(False)
            self._pip_worker = _PipRepairWorker(req)
            self._pip_worker.log_line.connect(self.log_view.appendPlainText)
            self._pip_worker.done.connect(self._on_pip_done)
            self._pip_worker.start()

        def _on_pip_done(self, ok: bool, msg: str):
            self.btn_repair.setEnabled(True)
            self.log_view.appendPlainText(f"[Repair] {msg}")
            self.status_lbl.setText("Dependency repair complete" if ok else "Dependency repair failed")
            if ok:
                self._refresh()

        def _rollback(self):
            if not updater.rollback_available():
                QMessageBox.information(self, "Rollback Unavailable", "No previous update backup is available.")
                return
            if QMessageBox.question(
                self,
                "Rollback Update",
                "Restore the previous OpenGacha version and restart now?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            ) != QMessageBox.Yes:
                return
            try:
                updater.rollback_update()
            except Exception as exc:
                QMessageBox.critical(self, "Rollback Failed", f"Could not roll back the update:\n{exc}")
                return
            self.status_lbl.setText("Rolling back and restarting...")
            app = QApplication.instance()
            if app is not None:
                QTimer.singleShot(200, app.quit)

        def _open_tools(self):
            if callable(self._open_tools_cb):
                self._open_tools_cb()

        def reject(self):
            if self._pip_worker is not None and self._pip_worker.isRunning():
                self._pip_worker.cancel()
                self._pip_worker.wait(2500)
            super().reject()

        def closeEvent(self, event):
            if self._pip_worker is not None and self._pip_worker.isRunning():
                self._pip_worker.cancel()
                self._pip_worker.wait(2500)
            super().closeEvent(event)

    class PatchDiffDialog(QDialog):
        def __init__(self, parent_win, initial_result: dict | None = None):
            super().__init__(parent_win)
            self.parent_win = parent_win
            self.setWindowTitle("Patch Diff / What's New")
            self.resize(840, 620)
            self._last_report: dict | None = None
            self._last_mapped: dict | None = None
            self._initial_result = initial_result if isinstance(initial_result, dict) else None

            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(10)

            form = QFormLayout()
            form.setSpacing(6)
            cached = diff.discover_cached_res_dats()
            old_row = QHBoxLayout()
            self.old_edit = QLineEdit(str(cached[1]) if len(cached) >= 2 else "")
            self.old_edit.setPlaceholderText("Path to older Res.dat (e.g. nap_res_global_3.3.0.dat)")
            btn_old = QPushButton("Browse...")
            btn_old.clicked.connect(lambda: self._browse_dat(self.old_edit, "Select Older Baseline Res.dat"))
            old_row.addWidget(self.old_edit, 1)
            old_row.addWidget(btn_old)
            form.addRow("Old Res.dat:", old_row)

            new_row = QHBoxLayout()
            self.new_edit = QLineEdit(str(cached[0]) if cached else "")
            self.new_edit.setPlaceholderText("Path to newer Res.dat (e.g. local_res.dat)")
            btn_new = QPushButton("Browse...")
            btn_new.clicked.connect(lambda: self._browse_dat(self.new_edit, "Select Newer Target Res.dat"))
            new_row.addWidget(self.new_edit, 1)
            new_row.addWidget(btn_new)
            form.addRow("New Res.dat:", new_row)
            lay.addLayout(form)

            act_row = QHBoxLayout()
            self.btn_compare = QPushButton("Compare Manifests")
            self.btn_compare.setObjectName("primaryBtn")
            self.btn_compare.clicked.connect(self._run_compare)
            self.summary_lbl = QLabel("Choose two Res.dat files (3.3 / 3.4+) and click Compare.")
            self.summary_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            self.summary_lbl.setWordWrap(True)
            act_row.addWidget(self.btn_compare)
            act_row.addWidget(self.summary_lbl, 1)
            lay.addLayout(act_row)

            self.diff_tree = QTreeWidget()
            self.diff_tree.setHeaderLabels(["Asset / Group", "Category", "Matched .blk"])
            self.diff_tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
            self.diff_tree.setAlternatingRowColors(True)
            hdr = self.diff_tree.header()
            hdr.setSectionResizeMode(0, QHeaderView.Stretch)
            hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
            hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            lay.addWidget(self.diff_tree, 1)

            foot = QHBoxLayout()
            self.btn_queue_sel = QPushButton("Queue Selected Assets")
            self.btn_queue_sel.setObjectName("primaryBtn")
            self.btn_queue_sel.setEnabled(False)
            self.btn_queue_sel.clicked.connect(self._queue_selected)
            btn_close = QPushButton("Close")
            btn_close.clicked.connect(self.accept)
            foot.addWidget(self.btn_queue_sel)
            foot.addStretch()
            foot.addWidget(btn_close)
            lay.addLayout(foot)

            if self._initial_result is not None:
                self.old_edit.setText(str(
                    self._initial_result.get("previous_baseline_path")
                    or self._initial_result.get("baseline_path")
                    or ""
                ))
                self.new_edit.setText(str(self._initial_result.get("current_path") or ""))
                self._apply_result(self._initial_result)
            elif self.old_edit.text().strip() and self.new_edit.text().strip():
                self._run_compare()

        def _browse_dat(self, edit: QLineEdit, title: str):
            start = edit.text().strip() or str(cfg.CACHE_DIR / "cdn_manifests")
            p, _ = QFileDialog.getOpenFileName(self, title, start, "Res.dat (*.dat);;All Files (*)")
            if p:
                edit.setText(p)

        def _run_compare(self):
            old_p = Path(self.old_edit.text().strip())
            new_p = Path(self.new_edit.text().strip())
            if not old_p.is_file() or not new_p.is_file():
                self.summary_lbl.setText("Both Old and New Res.dat paths must exist on disk.")
                return
            try:
                report = diff.diff_res_dat_files(old_p, new_p)
                mapped = diff.map_blocks_to_catalog_assets(
                    report["added_blocks"],
                    added_asset_hashes=report.get("added_asset_hashes"),
                    added_bundle_hashes=report.get("added_bundle_hashes"),
                    shared_blocks_count=report.get("shared_blocks_count"),
                )
            except Exception as exc:
                self.summary_lbl.setText(f"Diff failed: {exc}")
                return
            self._populate_diff(report, mapped)

        def _apply_result(self, result: dict):
            report = result.get("report") if isinstance(result.get("report"), dict) else {}
            mapped = result.get("mapped") if isinstance(result.get("mapped"), dict) else {}
            if not report:
                self.summary_lbl.setText(str(result.get("message") or "No patch diff data is available."))
                return
            self._populate_diff(report, mapped, prefix="Auto-detected game update • ")

        def _populate_diff(self, report: dict, mapped: dict, *, prefix: str = ""):
            self._last_report = report
            self._last_mapped = mapped
            self.diff_tree.clear()
            buckets = [
                ("Characters & Bangboo", "characters"),
                ("Maps / Scenes", "maps"),
                ("Monsters & Bosses", "monsters"),
                ("NPCs", "npcs"),
                ("Weapons", "weapons"),
                ("Props", "props"),
                ("Spine 2D Rigs", "spine"),
                ("UI Sprite Packs", "ui_sprites"),
            ]
            total_mapped = 0
            for grp_label, key in buckets:
                rows = mapped.get(key) or []
                if not rows:
                    continue
                total_mapped += len(rows)
                grp_node = QTreeWidgetItem([f"{grp_label} ({len(rows)})", key, ""])
                for row in rows:
                    rid = str(row.get("id") or "")
                    rlbl = str(row.get("label") or rid)
                    blks = ", ".join((row.get("matched_blocks") or ())[:3])
                    child = QTreeWidgetItem([rlbl, key, blks])
                    child.setData(0, Qt.UserRole, {"cat": key, "id": rid, "name": rlbl, "src": row})
                    grp_node.addChild(child)
                self.diff_tree.addTopLevelItem(grp_node)
                grp_node.setExpanded(True)

            unmapped = mapped.get("unmapped_blocks") or []
            if unmapped:
                unm_node = QTreeWidgetItem([f"Unmapped .blk ({len(unmapped)})", "blk", ""])
                for bn in unmapped[:300]:
                    unm_node.addChild(QTreeWidgetItem([bn, "blk", bn]))
                self.diff_tree.addTopLevelItem(unm_node)

            self.summary_lbl.setText(
                prefix
                + f"Matched {total_mapped} new catalog asset(s) • "
                f"+{int(report.get('added_asset_hashes_count') or 0):,} / -{int(report.get('removed_asset_hashes_count') or 0):,} asset hashes • "
                f"+{len(report.get('added_blocks') or ()):,} / -{len(report.get('removed_blocks') or ()):,} .blk"
            )
            self.btn_queue_sel.setEnabled(total_mapped > 0)

        def _queue_selected(self):
            items: list[dict] = []
            seen: set[tuple[str, str]] = set()
            for it in self.diff_tree.selectedItems():
                data = it.data(0, Qt.UserRole)
                if not isinstance(data, dict):
                    for ci in range(it.childCount()):
                        cdata = it.child(ci).data(0, Qt.UserRole)
                        if isinstance(cdata, dict):
                            k = (cdata["cat"], cdata["id"])
                            if k not in seen:
                                seen.add(k)
                                items.append(cdata)
                    continue
                k = (data["cat"], data["id"])
                if k not in seen:
                    seen.add(k)
                    items.append(data)
            if not items:
                self.parent_win.toast_banner.show_toast("Select one or more mapped items to queue.", kind="warn")
                return
            queued = self.parent_win._enqueue_diff_assets(items)
            if queued:
                self.parent_win.toast_banner.show_toast(f"Queued {queued} new patch asset(s).", kind="success")

    class _ToastBanner(QFrame):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.setObjectName("toastBanner")
            self.setVisible(False)
            lay = QHBoxLayout(self)
            lay.setContentsMargins(12, 6, 10, 6)
            lay.setSpacing(10)
            self.msg_lbl = QLabel("")
            self.msg_lbl.setWordWrap(False)
            self.msg_lbl.setMinimumWidth(0)
            self.msg_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.action_btn = QPushButton("")
            self.action_btn.setVisible(False)
            self.dismiss_btn = QPushButton("✕")
            self.dismiss_btn.setMaximumWidth(28)
            self.dismiss_btn.clicked.connect(self.hide)
            lay.addWidget(self.msg_lbl, 1)
            lay.addWidget(self.action_btn)
            lay.addWidget(self.dismiss_btn)
            self._action_cb = None
            self.action_btn.clicked.connect(self._on_action)
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self.hide)

        def _on_action(self):
            cb = self._action_cb
            self.hide()
            if cb is not None:
                cb()

        def show_toast(self, text: str, *, kind: str = "info", action_text: str = "", action_cb=None, timeout_ms: int = 4500):
            palette = {
                "info": ("#141417", "#f5d800", "#f2f2ee"),
                "success": ("#0c1f14", "#22c55e", "#86efac"),
                "warn": ("#231b0b", "#f59e0b", "#fde68a"),
                "error": ("#261012", "#ef4444", "#fca5a5"),
            }.get(kind, ("#141417", "#f5d800", "#f2f2ee"))
            self.setStyleSheet(
                f"QFrame#toastBanner {{ background-color: {palette[0]}; border: 1px solid #292930; "
                f"border-left: 3px solid {palette[1]}; border-radius: 0px; }}"
            )
            self.msg_lbl.setStyleSheet(f"color: {palette[2]}; font-weight: 600; font-size: 12px;")
            self.msg_lbl.setText(text)
            self.msg_lbl.setToolTip(text)
            self._action_cb = action_cb
            if action_text and action_cb is not None:
                self.action_btn.setText(action_text)
                self.action_btn.setVisible(True)
            else:
                self.action_btn.setVisible(False)
            self.setVisible(True)
            self._timer.stop()
            if timeout_ms > 0:
                self._timer.start(timeout_ms)

    class BlkExplorerWindow(QMainWindow):
        _ErrorReportDialog = ErrorReportDialog
        _CrashReportsDialog = CrashReportsDialog
        _PatchDiffDialog = PatchDiffDialog
        _UpdateAvailableDialog = UpdateAvailableDialog
        _TelemetryConsentDialog = TelemetryConsentDialog
        _StorageManagerDialog = StorageManagerDialog
        _QuickJumpDialog = QuickJumpDialog
        _TextMapBrowserDialog = TextMapBrowserDialog
        def __init__(self, initial_root: Path, *, return_to_launcher_cb=None, backend=None):
            super().__init__()
            self._backend = backend
            self._game_id: str = backend.game_id if backend is not None else "zzz"
            self._rust_game_id: str = backend.rust_game_id if backend is not None else "zzz"
            self._container_exts: tuple[str, ...] = tuple(e.lower() for e in backend.container_exts) if backend is not None else (".blk",)
            self._return_to_launcher_cb = return_to_launcher_cb
            self.setWindowTitle(backend.window_title if backend is not None else "OpenGacha — Zenless Zone Zero Studio")
            if cfg.LOGO_ICON.is_file():
                self.setWindowIcon(QIcon(str(cfg.LOGO_ICON)))
            _fit_to_screen(self, 1500, 920)
            self.game_root = Path(initial_root) if initial_root is not None else Path.home()
            self.files_root = (
                backend.resolve_files_root(self.game_root)
                if backend is not None
                else cfg.resolve_files_root(self.game_root)
            )
            self.current_dir: Path | None = None
            self.current_container: Path | None = None
            self.current_bnk_bytes: bytes | None = None
            self.current_bnk_parent: Path | None = None
            self.current_bnk_parent_offset: int = 0
            self.current_mode = "dir"
            self.all_rows: list[dict] = []
            self.hex_file: Path | None = None
            self.hex_offset = 0
            self.workers: list[QThread] = []

            if backend is not None:
                self.stage_blocks = {}
                self.curated_maps = {}
                self.char_blocks = {}
                self.char_names = {}
                self.entities_index = {}
                self.media_index = {}
                self.texture_sections = {}
                self._favorites = set(backend.get_favorites())
            else:
                self.stage_blocks = self._load_stage_blocks()
                self.curated_maps = load_curated_map_index()
                self.char_blocks = self._load_char_blocks()
                self.char_names = load_character_names()
                self.entities_index = load_oz_entities_index()
                self.media_index = load_oz_media_index()
                self.texture_sections = load_texture_sections()
                self._favorites = cfg.get_favorites()
            self.audio_groups_cache: list[dict] | None = None
            self.audio_voices_cache: list[dict] | None = None
            self.audio_tracks_cache: dict | None = None
            self._audio_bnk_wem_id: int | None = None
            self._active_voice_lang: str = ""
            self._active_voice_id: str = ""
            self._active_voice_wav: str = ""
            self._active_voice_wav_key: tuple[str, str] | None = None
            self._media_player = None
            self._audio_output = None
            self._audio_decode_id: int = 0
            self._audio_sigs = _AudioPreviewSignals(self)
            self._audio_sigs.decoded.connect(self._on_voice_decoded, Qt.QueuedConnection)
            self._latest_update_info: dict | None = None
            self._update_sigs = _UpdateCheckSignals(self)
            self._update_sigs.result_ready.connect(self._on_update_check_result, Qt.QueuedConnection)
            self._pending_patch_diff: dict | None = None
            self._patch_diff_sigs = _PatchDiffSignals(self)
            self._patch_diff_sigs.result_ready.connect(self._on_patch_diff_ready, Qt.QueuedConnection)
            self.basic_all_items: list[dict] = []

            if backend is not None:
                self.portrait_store = backend.create_portrait_store(self.game_root)
            else:
                self.portrait_store = portraits.get_portrait_store()
            if self.portrait_store is not None:
                self.portrait_store.set_game_root(self.game_root)
                self.portrait_catalog = self.portrait_store.load_cached_catalog()
            else:
                self.portrait_catalog = portraits.PortraitCatalog()
            self._pix_cache = BoundedPixmapCache(max_items=256)
            self.viewer_widget = None
            self._url_tree_items: dict[str, list[QTreeWidgetItem]] = {}
            self._selected_portrait_url: str = ""
            self._closing_app = False
            self._err_dialog_open = False
            self._export_prompt_open = False
            self._last_prompt_ts = 0.0
            self.portrait_sigs = _PortraitSignals(self)
            self.portrait_sigs.catalog_ready.connect(self._on_portrait_catalog_ready)
            self.portrait_sigs.image_ready.connect(self._on_portrait_image_ready)

            self._queue_sigs = _QueueSignals(self)
            self._queue_sigs.event_received.connect(self._on_queue_event, Qt.QueuedConnection)
            self.task_queue = TaskQueueEngine(
                on_event=self._queue_sigs.event_received.emit,
                cancel_active_cb=cancel_active_exports,
                reset_cancel_cb=reset_export_cancel,
            )
            self._queue_done_callbacks: dict[str, object] = {}
            self._queue_task_meta: dict[str, dict] = {}
            self._queue_selected_id: str | None = None

            self._build_ui()
            self._populate_tree()
            self._populate_basic_categories()
            self._refresh_version_badge()
            self._refresh_export_dir_ui()
            self.portrait_store.refresh_catalog_async(on_ready=self.portrait_sigs.catalog_ready.emit)
            if self.files_root.exists():
                self.open_directory(self.files_root)
            if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                QTimer.singleShot(1500, self._run_startup_background_checks)
                if cfg.needs_telemetry_prompt():
                    QTimer.singleShot(1200, self._maybe_prompt_telemetry_consent)

        def _load_stage_blocks(self) -> dict[str, list[str]]:
            return load_stage_index()

        def _load_char_blocks(self) -> dict[str, list[str]]:
            return load_character_index()

        def _prune_workers(self):
            self.workers = [th for th in self.workers if th.isRunning()]

        def _track_worker(self, w: QThread):
            self._prune_workers()
            self.workers.append(w)
            w.finished.connect(self._prune_workers)

        def _build_ui(self):
            root_widget = QWidget()
            root_layout = QVBoxLayout(root_widget)
            root_layout.setContentsMargins(0, 0, 0, 0)
            root_layout.setSpacing(0)
            self.setCentralWidget(root_widget)

            root_layout.addWidget(EndfieldHazardBar(3))

            header = QWidget()
            header.setObjectName("headerBanner")
            header.setFixedHeight(50)
            h_lay = QHBoxLayout(header)
            h_lay.setContentsMargins(10, 6, 10, 6)
            h_lay.setSpacing(7)

            if callable(self._return_to_launcher_cb):
                self.btn_games_back = QPushButton("◀ HUB")
                self.btn_games_back.setObjectName("gamesBackBtn")
                self.btn_games_back.setToolTip("Return to OpenGacha Main Launcher / Game Selector")
                self.btn_games_back.clicked.connect(self._return_to_launcher_cb)
                h_lay.addWidget(self.btn_games_back)

            logo_lbl = QLabel()
            if cfg.LOGO_HEADER.is_file():
                pix = load_cropped_pixmap(cfg.LOGO_HEADER, max_height=22, trim_transparent=False)
                if not pix.isNull():
                    logo_lbl.setPixmap(pix)
            else:
                logo_lbl.setText("OPENGACHA")
                logo_lbl.setStyleSheet("font-size: 15px; font-weight: 800; color: #f5d800; letter-spacing: 1px;")
            h_lay.addWidget(logo_lbl)

            hdr_sep = QFrame()
            hdr_sep.setFixedSize(1, 22)
            hdr_sep.setStyleSheet("background-color:#292930; border:none;")
            h_lay.addWidget(hdr_sep)

            zzz_chip = QFrame()
            zzz_chip.setStyleSheet(
                "QFrame { background-color:#1c1c20; border:1px solid #3f3f48; border-left:2px solid #f5d800; border-radius:0px; }"
            )
            zc_lay = QHBoxLayout(zzz_chip)
            zc_lay.setContentsMargins(5, 3, 8, 3)
            zc_lay.setSpacing(6)
            zzz_icon_lbl = QLabel()
            hdr_game_desc = get_registry().get(self._game_id) or get_registry().get("zzz")
            zzz_icon_pix = game_art.load_game_icon_pixmap(hdr_game_desc, size=20)
            if not zzz_icon_pix.isNull():
                zzz_icon_lbl.setPixmap(zzz_icon_pix)
            zzz_icon_lbl.setStyleSheet("border:none; background:transparent;")
            zc_lay.addWidget(zzz_icon_lbl)
            hdr_game_name = self._backend.display_name.upper() if self._backend is not None else "ZENLESS ZONE ZERO"
            zzz_pill = QLabel(hdr_game_name)
            zzz_pill.setStyleSheet(
                "border:none; background:transparent; color:#f2f2ee; "
                "font-family:'JetBrains Mono','Consolas',monospace; font-size:9px; font-weight:800; letter-spacing:0.6px;"
            )
            zc_lay.addWidget(zzz_pill)
            h_lay.addWidget(zzz_chip)

            mode_tabs = QFrame()
            mode_tabs.setObjectName("modeTabs")
            tab_lay = QHBoxLayout(mode_tabs)
            tab_lay.setContentsMargins(0, 0, 0, 0)
            tab_lay.setSpacing(0)

            self.btn_mode_basic = QPushButton("01 BASIC")
            self.btn_mode_basic.setObjectName("modeBtn")
            self.btn_mode_basic.setCheckable(True)
            self.btn_mode_basic.setChecked(True)
            self.btn_mode_basic.clicked.connect(lambda: self._switch_mode(0))
            tab_lay.addWidget(self.btn_mode_basic)

            self.btn_mode_adv = QPushButton("02 ARCHIVES")
            self.btn_mode_adv.setObjectName("modeBtn")
            self.btn_mode_adv.setCheckable(True)
            self.btn_mode_adv.clicked.connect(lambda: self._switch_mode(1))
            tab_lay.addWidget(self.btn_mode_adv)

            self.btn_mode_viewer = QPushButton("03 3D STUDIO")
            self.btn_mode_viewer.setObjectName("modeBtn")
            self.btn_mode_viewer.setCheckable(True)
            self.btn_mode_viewer.setToolTip("Interactive 3D GLB + Catalog Viewer for exported Characters & Maps")
            self.btn_mode_viewer.clicked.connect(lambda: self._switch_mode(2))
            tab_lay.addWidget(self.btn_mode_viewer)

            h_lay.addWidget(mode_tabs)
            h_lay.addStretch()

            self.btn_batch_export = EndfieldActionButton("EXPORT...", variant="primary", chamfer=8)
            self.btn_batch_export.setMinimumHeight(30)
            self.btn_batch_export.setToolTip("Batch export characters, animations, scenes, fonts, audio, or full game (Ctrl+E)")
            self.btn_batch_export.clicked.connect(self.open_batch_export_dialog)
            h_lay.addWidget(self.btn_batch_export)

            self.btn_queue_toggle = QPushButton("Queue (0)")
            self.btn_queue_toggle.setObjectName("queueBtn")
            self.btn_queue_toggle.setToolTip("Toggle background export queue drawer (Ctrl+Shift+Q)")
            self.btn_queue_toggle.clicked.connect(lambda _checked=False: self._toggle_queue_drawer())
            h_lay.addWidget(self.btn_queue_toggle)

            self.btn_more = QToolButton()
            self.btn_more.setObjectName("menuBtn")
            self.btn_more.setText("☰")
            self.btn_more.setPopupMode(QToolButton.InstantPopup)
            self.btn_more.setToolTip("Menu: Game Sources, Asset Map, Tools, Settings & Docs")
            more_menu = QMenu(self.btn_more)
            self.act_sources = QAction("Game Sources...", self)
            self.act_sources.triggered.connect(self.choose_root_folder)
            more_menu.addAction(self.act_sources)
            more_menu.addSeparator()
            self.act_rebuild_map = QAction("Rebuild / Validate Asset Map...", self)
            self.act_rebuild_map.triggered.connect(self.rebuild_asset_map)
            more_menu.addAction(self.act_rebuild_map)
            self.act_build_audio_map = QAction("Build / Refresh Audio Map (.ozam)...", self)
            self.act_build_audio_map.triggered.connect(self.rebuild_audio_map)
            self.act_build_audio_map.setVisible(self._backend is None or bool(self._backend.supports_audio_map))
            more_menu.addAction(self.act_build_audio_map)
            self.act_patch_diff = QAction("Patch Diff / What's New...", self)
            self.act_patch_diff.triggered.connect(self.show_patch_diff_dialog)
            self.act_patch_diff.setVisible(self._backend is None or bool(self._backend.supports_patch_diff))
            more_menu.addAction(self.act_patch_diff)
            self.act_auto_patch_diff = QAction("Auto What's New on Game Updates", self)
            self.act_auto_patch_diff.setCheckable(True)
            self.act_auto_patch_diff.setChecked(cfg.is_auto_patch_diff_enabled())
            self.act_auto_patch_diff.toggled.connect(self._toggle_auto_patch_diff)
            self.act_auto_patch_diff.setVisible(self._backend is None or bool(self._backend.supports_patch_diff))
            more_menu.addAction(self.act_auto_patch_diff)
            self.act_textmap = QAction("Subtitles && TextMap Browser...", self)
            self.act_textmap.triggered.connect(self.show_textmap_browser)
            self.act_textmap.setVisible(self._backend is None or bool(self._backend.supports_textmap))
            more_menu.addAction(self.act_textmap)
            self.act_quick_jump = QAction("Quick Jump... (Ctrl+K)", self)
            self.act_quick_jump.triggered.connect(self.show_quick_jump)
            more_menu.addAction(self.act_quick_jump)
            self.act_storage = QAction("Storage, Components && History...", self)
            self.act_storage.triggered.connect(self.show_storage_manager)
            more_menu.addAction(self.act_storage)
            self.act_tools = QAction("Tools && Dependencies...", self)
            self.act_tools.triggered.connect(self.show_version_dialog)
            more_menu.addAction(self.act_tools)
            self.act_diagnostics = QAction("Diagnostics && Repair...", self)
            self.act_diagnostics.triggered.connect(self.show_diagnostics_dialog)
            more_menu.addAction(self.act_diagnostics)
            self.act_output = QAction("Output Folder...", self)
            self.act_output.triggered.connect(self._choose_output_root)
            more_menu.addAction(self.act_output)
            more_menu.addSeparator()
            self.act_quick_guide = QAction("Quick Guide (F1)", self)
            self.act_quick_guide.triggered.connect(self.show_quick_guide_dialog)
            more_menu.addAction(self.act_quick_guide)
            self.act_docs = QAction("Documentation && Guides...", self)
            self.act_docs.triggered.connect(self.show_docs_dialog)
            more_menu.addAction(self.act_docs)
            more_menu.addSeparator()
            self.act_auto_update = QAction("Auto Check for Updates", self)
            self.act_auto_update.setCheckable(True)
            self.act_auto_update.setChecked(cfg.is_auto_update_check_enabled())
            self.act_auto_update.toggled.connect(self._toggle_auto_update_check)
            more_menu.addAction(self.act_auto_update)
            self.act_telemetry = QAction("Telemetry && Privacy...", self)
            self.act_telemetry.triggered.connect(self.show_telemetry_dialog)
            more_menu.addAction(self.act_telemetry)
            self.act_auto_error_report = QAction("Auto Error Reporting", self)
            self.act_auto_error_report.setCheckable(True)
            self.act_auto_error_report.setChecked(cfg.is_auto_error_reporting_enabled())
            self.act_auto_error_report.toggled.connect(self._toggle_auto_error_reporting)
            more_menu.addAction(self.act_auto_error_report)
            self.act_crash_reports = QAction("Report Bug && Crash Logs...", self)
            self.act_crash_reports.triggered.connect(self.show_crash_reports_dialog)
            more_menu.addAction(self.act_crash_reports)
            more_menu.addSeparator()
            self.act_check_updates = QAction("Check for Updates...", self)
            self.act_check_updates.triggered.connect(self.check_for_updates_manual)
            more_menu.addAction(self.act_check_updates)
            self.act_about = QAction("About OpenGacha", self)
            self.act_about.triggered.connect(self.show_about_dialog)
            more_menu.addAction(self.act_about)
            self.btn_more.setMenu(more_menu)
            h_lay.addWidget(self.btn_more)

            root_layout.addWidget(header)

            self.main_vsplitter = QSplitter(Qt.Vertical)
            self.mode_stack = QStackedWidget()
            self.main_vsplitter.addWidget(self.mode_stack)
            self.queue_drawer = self._build_queue_drawer()
            self.queue_drawer.setVisible(False)
            self.main_vsplitter.addWidget(self.queue_drawer)
            self.main_vsplitter.setStretchFactor(0, 4)
            self.main_vsplitter.setStretchFactor(1, 1)
            root_layout.addWidget(self.main_vsplitter, 1)

            self.toast_banner = _ToastBanner(self)
            root_layout.addWidget(self.toast_banner)

            self.basic_page = self._build_basic_page()
            self.mode_stack.addWidget(self.basic_page)

            splitter = QSplitter(Qt.Horizontal)
            splitter.setContentsMargins(8, 8, 8, 8)
            self.mode_stack.addWidget(splitter)

            self.tree = QTreeWidget()
            self.tree.setHeaderLabels(["Game Archive / Virtual Bookmarks"])
            self.tree.itemExpanded.connect(self._on_tree_expanded)
            self.tree.itemClicked.connect(self._on_tree_clicked)
            splitter.addWidget(self.tree)

            center_box = QWidget()
            center_lay = QVBoxLayout(center_box)
            center_lay.setContentsMargins(0, 0, 0, 0)
            center_lay.setSpacing(6)

            nav_row = QHBoxLayout()
            nav_row.setSpacing(6)
            self.btn_up = QPushButton("Up")
            self.btn_up.setToolTip("Go to parent folder (Backspace)")
            self.btn_up.clicked.connect(self.go_up)
            nav_row.addWidget(self.btn_up)

            self.path_bar = QLineEdit()
            self.path_bar.setPlaceholderText("Path or container...")
            self.path_bar.returnPressed.connect(self._on_path_entered)
            nav_row.addWidget(self.path_bar, 1)

            self.btn_open_view = QPushButton("Open / View")
            self.btn_open_view.setToolTip("Open folder/container or view selected file (Enter)")
            self.btn_open_view.clicked.connect(self.open_selected_item)
            self.btn_open_view.setEnabled(False)
            nav_row.addWidget(self.btn_open_view)

            self.btn_export = QPushButton("Export Selected")
            self.btn_export.clicked.connect(self.export_selected_item)
            self.btn_export.setEnabled(False)
            nav_row.addWidget(self.btn_export)
            center_lay.addLayout(nav_row)

            filter_row = QHBoxLayout()
            filter_row.setSpacing(6)
            self.search_box = QLineEdit()
            self.search_box.setPlaceholderText("Filter... (Ctrl+F)")
            self.search_box.setClearButtonEnabled(True)
            self.search_box.textChanged.connect(self._apply_filter)
            filter_row.addWidget(self.search_box, 1)

            self.type_filter = QComboBox()
            self.type_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.type_filter.setMinimumContentsLength(10)
            self.type_filter.setMinimumWidth(140)
            self.type_filter.addItem("All Types")
            self.type_filter.currentTextChanged.connect(self._apply_filter)
            filter_row.addWidget(self.type_filter)
            center_lay.addLayout(filter_row)

            QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
            QShortcut(QKeySequence("Ctrl+K"), self, activated=self.show_quick_jump)
            QShortcut(QKeySequence("Ctrl+E"), self, activated=self.open_batch_export_dialog)
            QShortcut(QKeySequence("Ctrl+Shift+Q"), self, activated=self._toggle_queue_drawer)
            QShortcut(QKeySequence("Ctrl+Shift+O"), self, activated=self._shortcut_open_export_folder)
            QShortcut(QKeySequence("Ctrl+Shift+R"), self, activated=self._shortcut_reload_catalog)
            QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._shortcut_queue_selected)
            QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._shortcut_queue_selected)
            QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._handle_escape_shortcut)
            QShortcut(QKeySequence("F5"), self, activated=self._refresh_current_view)
            QShortcut(QKeySequence(Qt.Key_F1), self, activated=self.show_quick_guide_dialog)

            self.table = QTableWidget(0, 4)
            self.table.setHorizontalHeaderLabels(["Name", "Type / Format", "Size", "Details / Path"])
            self.table.setAlternatingRowColors(True)
            self.table.setSelectionBehavior(QTableWidget.SelectRows)
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
            self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
            self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
            self.table.setColumnWidth(0, 260)
            self.table.itemSelectionChanged.connect(self._on_table_selection)
            self.table.itemDoubleClicked.connect(self._on_table_double_click)
            QShortcut(QKeySequence(Qt.Key_Backspace), self.table, activated=self.go_up, context=Qt.WidgetWithChildrenShortcut)
            QShortcut(QKeySequence(Qt.Key_Return), self.table, activated=self.open_selected_item, context=Qt.WidgetWithChildrenShortcut)
            QShortcut(QKeySequence(Qt.Key_Enter), self.table, activated=self.open_selected_item, context=Qt.WidgetWithChildrenShortcut)
            center_lay.addWidget(self.table)
            splitter.addWidget(center_box)

            self.tabs = QTabWidget()
            self.props_view = QPlainTextEdit()
            self.props_view.setReadOnly(True)
            self.props_view.setFont(QFont("JetBrains Mono, Consolas, monospace", 10))
            self.tabs.addTab(self.props_view, "Properties / Dump")

            prev_w = QWidget()
            prev_lay = QVBoxLayout(prev_w)
            self.preview_info = QLabel("Select a Texture2D/Sprite inside a .blk to decode & preview.")
            self.preview_info.setWordWrap(True)
            self.preview_info.setMinimumWidth(0)
            self.preview_info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.btn_preview_tex = QPushButton("Decode & Preview Texture (CLI)")
            self.btn_preview_tex.clicked.connect(self.preview_selected_texture)
            self.btn_preview_tex.setVisible(False)
            self.btn_preview_tex.setEnabled(False)
            self.preview_img = QLabel()
            self.preview_img.setMinimumSize(1, 1)
            self.preview_img.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            self.preview_img.setAlignment(Qt.AlignCenter)
            self.preview_img.setFrameShape(QFrame.StyledPanel)
            prev_lay.addWidget(self.preview_info)
            prev_lay.addWidget(self.btn_preview_tex)
            prev_lay.addWidget(self.preview_img, 1)
            self.tabs.addTab(prev_w, "Visual Preview")

            hex_w = QWidget()
            hex_lay = QVBoxLayout(hex_w)
            hex_bar = QHBoxLayout()
            self.hex_offset_edit = QLineEdit("0x0")
            self.hex_offset_edit.setMaximumWidth(140)
            self.hex_offset_edit.returnPressed.connect(self._jump_hex_offset)
            btn_go_hex = QPushButton("Jump Offset")
            btn_go_hex.clicked.connect(self._jump_hex_offset)
            btn_next_hex = QPushButton("Next 4 KB")
            btn_next_hex.clicked.connect(lambda: self._load_hex_chunk(self.hex_offset + 4096))
            btn_prev_hex = QPushButton("Prev 4 KB")
            btn_prev_hex.clicked.connect(lambda: self._load_hex_chunk(max(0, self.hex_offset - 4096)))
            hex_bar.addWidget(QLabel("Offset:"))
            hex_bar.addWidget(self.hex_offset_edit)
            hex_bar.addWidget(btn_go_hex)
            hex_bar.addWidget(btn_prev_hex)
            hex_bar.addWidget(btn_next_hex)
            hex_bar.addStretch()
            self.hex_view = QPlainTextEdit()
            self.hex_view.setReadOnly(True)
            self.hex_view.setFont(QFont("JetBrains Mono, Consolas, monospace", 10))
            hex_lay.addLayout(hex_bar)
            hex_lay.addWidget(self.hex_view, 1)
            self.tabs.addTab(hex_w, "Hex Viewer")

            splitter.addWidget(self.tabs)
            splitter.setSizes([250, 760, 490])

            # Lazy 3D Viewer placeholder: avoids allocating OpenGL context/shaders/LUT RAM until opened.
            self.viewer_page = QWidget()
            self._viewer_placeholder = self.viewer_page
            self.mode_stack.addWidget(self.viewer_page)

            self.status = QStatusBar()
            self.status.setSizeGripEnabled(False)
            self.progress = QProgressBar()
            self.progress.setMaximumWidth(160)
            self.progress.setMaximumHeight(14)
            self.progress.setVisible(False)
            self.status.addPermanentWidget(self.progress)
            self.status_out_pill = QPushButton("")
            self.status_out_pill.setObjectName("statusPill")
            self.status_out_pill.setMaximumWidth(200)
            self.status_out_pill.setCursor(Qt.PointingHandCursor)
            self.status_out_pill.clicked.connect(self._choose_default_export_dir)
            self.status.addPermanentWidget(self.status_out_pill)
            self.status_source_pill = QPushButton("Loading source...")
            self.status_source_pill.setObjectName("statusPill")
            self.status_source_pill.setMaximumWidth(230)
            self.status_source_pill.setCursor(Qt.PointingHandCursor)
            self.status_source_pill.clicked.connect(self.choose_root_folder)
            self.status.addPermanentWidget(self.status_source_pill)
            self.status_tools_pill = QPushButton("● Checking tools")
            self.status_tools_pill.setObjectName("statusPill")
            self.status_tools_pill.setMaximumWidth(160)
            self.status_tools_pill.setCursor(Qt.PointingHandCursor)
            self.status_tools_pill.clicked.connect(self.show_version_dialog)
            self.status.addPermanentWidget(self.status_tools_pill)
            self.status_ver_lbl = QLabel(f"v{__version__}")
            self.status_ver_lbl.setObjectName("statusVerLbl")
            self.status.addPermanentWidget(self.status_ver_lbl)
            self.header_version_pill = self.status_source_pill
            self.setStatusBar(self.status)

        def _ensure_viewer_widget(self):
            if self.viewer_widget is not None:
                return self.viewer_widget
            vw = self._build_viewer_page()
            old_ph = getattr(self, "_viewer_placeholder", None)
            if old_ph is not None and old_ph is not vw:
                idx_ph = self.mode_stack.indexOf(old_ph)
                if idx_ph >= 0:
                    cur = self.mode_stack.currentIndex()
                    self.mode_stack.removeWidget(old_ph)
                    self.mode_stack.insertWidget(idx_ph, vw)
                    if cur == idx_ph:
                        self.mode_stack.setCurrentIndex(idx_ph)
                old_ph.deleteLater()
                self._viewer_placeholder = None
            self.viewer_page = vw
            return vw

        def _switch_mode(self, idx: int):
            prev_idx = self.mode_stack.currentIndex()
            error_reporting.record_breadcrumb(f"Switch tab -> {('Basic', 'Advanced', '3D Viewer')[idx]}")
            if prev_idx == 2 and idx != 2 and self.viewer_widget is not None:
                self.viewer_widget.unload_scene("left 3D Viewer")
            vw = self._ensure_viewer_widget() if idx == 2 else None
            self.mode_stack.setCurrentIndex(idx)
            self.btn_mode_basic.setChecked(idx == 0)
            self.btn_mode_adv.setChecked(idx == 1)
            self.btn_mode_viewer.setChecked(idx == 2)
            if vw is not None:
                vw.refresh_catalog()

        def _focus_search(self):
            idx = self.mode_stack.currentIndex()
            if idx == 0:
                self.basic_search.setFocus()
                self.basic_search.selectAll()
            elif idx == 1:
                self.search_box.setFocus()
                self.search_box.selectAll()
            elif idx == 2 and self.viewer_widget is not None and hasattr(self.viewer_widget, "search_edit"):
                self.viewer_widget.search_edit.setFocus()
                self.viewer_widget.search_edit.selectAll()

        def _release_viewer_before_heavy_task(self, reason: str = "starting task"):
            if self.viewer_widget is not None and self.viewer_widget.has_loaded_scene():
                self.viewer_widget.unload_scene(reason)

        def _get_export_search_roots(self) -> list[Path]:
            if self._backend is not None:
                return list(self._backend.get_export_search_roots())
            return cfg.get_export_search_roots()

        def _get_default_export_dir(self) -> Path:
            if self._backend is not None:
                return Path(self._backend.get_default_export_dir())
            return cfg.get_default_export_dir()

        def _build_viewer_page(self) -> QWidget:
            if NativeViewerWidget is not None:
                self.viewer_widget = NativeViewerWidget(
                    choose_output_cb=self._choose_output_root,
                    game_root_cb=lambda: self.game_root,
                    export_roots_cb=self._get_export_search_roots,
                    game_id=self._game_id,
                )
                return self.viewer_widget

            class _FallbackViewerWidget(QWidget):
                def __init__(self, parent=None):
                    super().__init__(parent)
                    self._worker: BatchExportWorker | None = None
                    lay = QVBoxLayout(self)
                    lay.setContentsMargins(28, 28, 28, 28)
                    lay.setSpacing(12)
                    title = QLabel("3D Viewer Dependencies Required")
                    title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f5d800;")
                    lay.addWidget(title)
                    msg = QLabel(
                        "The native OpenGL 3D Viewer requires `numpy`, `PyOpenGL`, and `pygltflib` "
                        "(plus system OpenGL drivers).\n\n"
                        f"Import error: {_VIEWER_IMPORT_ERR}"
                    )
                    msg.setWordWrap(True)
                    msg.setStyleSheet("color: #c9c9d2;")
                    lay.addWidget(msg)
                    self.btn_install = QPushButton("Install 3D Viewer Dependencies (numpy, PyOpenGL, pygltflib)")
                    self.btn_install.setObjectName("primaryBtn")
                    self.btn_install.clicked.connect(self._install_deps)
                    lay.addWidget(self.btn_install, alignment=Qt.AlignLeft)
                    self.log_box = QPlainTextEdit()
                    self.log_box.setReadOnly(True)
                    self.log_box.setVisible(False)
                    lay.addWidget(self.log_box, 1)
                    lay.addStretch()

                def _install_deps(self):
                    if self._worker and self._worker.isRunning():
                        return
                    self.btn_install.setEnabled(False)
                    self.log_box.setVisible(True)
                    self.log_box.clear()

                    def _task(cb):
                        cmd = [sys.executable, "-m", "pip", "install", "numpy", "PyOpenGL", "pygltflib"]
                        cb("$ " + " ".join(cmd))
                        proc = subprocess.Popen(
                            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", bufsize=1,
                            **cfg.subprocess_no_window_kwargs(),
                        )
                        assert proc.stdout is not None
                        for ln in proc.stdout:
                            cb(ln.rstrip("\n"))
                        return proc.wait()

                    def _on_deps_done(rc: int):
                        self.btn_install.setEnabled(True)
                        if rc != 0:
                            _capture_handled_error(
                                "3D viewer dependency install failed",
                                f"pip exited with code {rc}",
                                context="viewer",
                                details=self.log_box.toPlainText(),
                            )
                        QMessageBox.information(
                            self, "3D Viewer Dependencies",
                            "Installed! Restart OpenGacha to enable the Native 3D Viewer."
                            if rc == 0 else f"pip exited with code {rc}; see log.",
                        )

                    def _on_deps_failed(err: str):
                        self.btn_install.setEnabled(True)
                        self.log_box.appendPlainText(f"[ERROR] {err}")
                        _capture_handled_error(
                            "3D viewer dependency install failed",
                            err,
                            context="viewer",
                            details=self.log_box.toPlainText(),
                        )

                    self._worker = BatchExportWorker(_task)
                    self._worker.log_line.connect(self.log_box.appendPlainText)
                    self._worker.finished_rc.connect(_on_deps_done)
                    self._worker.failed.connect(_on_deps_failed)
                    self._worker.start()

                def unload_scene(self, _reason: str = ""):
                    pass

                def has_loaded_scene(self) -> bool:
                    return False

                def refresh_catalog(self, *_args, **_kwargs):
                    pass

                def shutdown(self):
                    if self._worker and self._worker.isRunning():
                        self._worker.wait(2000)

            self.viewer_widget = _FallbackViewerWidget(self)
            return self.viewer_widget

        def _choose_output_root(self):
            cur = self._get_default_export_dir()
            d = QFileDialog.getExistingDirectory(self, "Select Export Output Root", str(cur))
            if d:
                self.apply_output_root(Path(d))

        def apply_output_root(self, new_root: Path):
            if self._backend is not None:
                self._backend.set_default_export_dir(new_root)
            else:
                cfg.set_final_root(new_root)
            self._refresh_export_dir_ui()
            self._reload_indexes()
            if self.viewer_widget is not None:
                self.viewer_widget.refresh_catalog()
            self.status.showMessage(f"Output Root set to {self._get_default_export_dir()}")

        def _refresh_export_dir_ui(self):
            exp_dir = self._get_default_export_dir()
            short = exp_dir.name or str(exp_dir)
            if hasattr(self, "status_out_pill"):
                short_disp = short if len(short) <= 22 else (short[:21] + "…")
                self.status_out_pill.setText(f"Out: {short_disp}")
                self.status_out_pill.setToolTip(f"Default Export Folder:\n{exp_dir}\n\nClick to change default export folder")
            if hasattr(self, "basic_out_lbl"):
                self.basic_out_lbl.setText(f"Export To: {exp_dir}")
                self.basic_out_lbl.setToolTip(str(exp_dir))

        def _choose_default_export_dir(self):
            cur = self._get_default_export_dir()
            d = QFileDialog.getExistingDirectory(self, "Select Default Export Folder", str(cur))
            if not d:
                return
            if self._backend is not None:
                saved = self._backend.set_default_export_dir(Path(d))
            else:
                saved = cfg.set_default_export_dir(Path(d))
            self._refresh_export_dir_ui()
            self.toast_banner.show_toast(
                f"Default export folder set: {saved}",
                kind="info",
                action_text="Open Folder",
                action_cb=lambda p=saved: self._open_path_in_os(p),
            )

        def _open_default_export_dir(self):
            d = self._get_default_export_dir()
            d.mkdir(parents=True, exist_ok=True)
            self._open_path_in_os(d)

        def _shortcut_open_export_folder(self):
            target = None
            row = getattr(self, "_selected_basic_item", None)
            if isinstance(row, dict) and self._backend is not None:
                try:
                    glb_p, dir_p = self._backend.find_exported_target(row, [self._get_default_export_dir()])
                    target = dir_p or (glb_p.parent if glb_p is not None else None)
                except Exception:
                    target = None
            if target is None:
                target = self._get_default_export_dir()
            target.mkdir(parents=True, exist_ok=True)
            self._open_path_in_os(target)
            self.show_toast(f"Opened {target}", kind="info", timeout_ms=2500)

        def _shortcut_reload_catalog(self):
            if self._backend is not None:
                try:
                    self._backend.reload_catalog()
                except Exception:
                    pass
            self._refresh_current_view()
            if hasattr(self, "_populate_basic_sidebar"):
                try:
                    self._populate_basic_sidebar()
                except Exception:
                    pass
            self.show_toast("Catalog & view reloaded", kind="success", timeout_ms=2500)

        @staticmethod
        def _open_path_in_os(path: Path):
            target = Path(path)
            if not target.exists() and target.parent.exists():
                target = target.parent
            if target.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))

        def _build_queue_drawer(self) -> QFrame:
            drawer = QFrame()
            drawer.setObjectName("queueDrawer")
            drawer.setMinimumHeight(140)
            lay = QVBoxLayout(drawer)
            lay.setContentsMargins(10, 0, 10, 8)
            lay.setSpacing(6)
            lay.addWidget(EndfieldHazardBar(2))

            top_bar = QHBoxLayout()
            top_bar.setSpacing(6)
            q_hdr = EndfieldSectionHeader("Q", "TASK QUEUE")
            self.queue_summary_lbl = QLabel("Idle")
            self.queue_summary_lbl.setMinimumWidth(0)
            self.queue_summary_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.queue_summary_lbl.setStyleSheet("color: #8f8f99; font-size: 10px; font-family: 'JetBrains Mono', Consolas, monospace;")
            q_hdr.add_right_widget(self.queue_summary_lbl)
            top_bar.addWidget(q_hdr, 1)

            self.btn_q_pause = QPushButton("Pause")
            self.btn_q_pause.clicked.connect(self._queue_pause_clicked)
            self.btn_q_cancel = QPushButton("Cancel Task")
            self.btn_q_cancel.clicked.connect(self._queue_cancel_clicked)
            self.btn_q_up = QPushButton("Up")
            self.btn_q_up.clicked.connect(lambda: self._queue_move_clicked(-1))
            self.btn_q_down = QPushButton("Down")
            self.btn_q_down.clicked.connect(lambda: self._queue_move_clicked(1))
            self.btn_q_retry = QPushButton("Retry")
            self.btn_q_retry.clicked.connect(self._queue_retry_clicked)
            self.btn_q_remove = QPushButton("Remove")
            self.btn_q_remove.clicked.connect(self._queue_remove_clicked)
            self.btn_q_open = QPushButton("Open Output")
            self.btn_q_open.clicked.connect(self._queue_open_clicked)
            self.btn_q_clear = QPushButton("Clear Done")
            self.btn_q_clear.clicked.connect(self._queue_clear_clicked)
            self.btn_q_close = QPushButton("Hide")
            self.btn_q_close.clicked.connect(lambda _checked=False: self._toggle_queue_drawer(False))

            self.btn_q_close.setObjectName("viewerBtn")
            top_bar.addWidget(self.btn_q_close)
            lay.addLayout(top_bar)

            act_bar = QHBoxLayout()
            act_bar.setSpacing(5)
            for b in (
                self.btn_q_pause, self.btn_q_cancel, self.btn_q_up, self.btn_q_down,
                self.btn_q_retry, self.btn_q_remove, self.btn_q_open, self.btn_q_clear,
            ):
                b.setObjectName("viewerBtn")
                act_bar.addWidget(b)
            act_bar.addStretch()
            lay.addLayout(act_bar)

            qsplit = QSplitter(Qt.Horizontal)
            self.queue_table = QTableWidget(0, 4)
            self.queue_table.setHorizontalHeaderLabels(["Status", "Task", "Progress", "Destination"])
            self.queue_table.setAlternatingRowColors(True)
            self.queue_table.setSelectionBehavior(QTableWidget.SelectRows)
            self.queue_table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.queue_table.setEditTriggers(QTableWidget.NoEditTriggers)
            self.queue_table.verticalHeader().setVisible(False)
            qhdr = self.queue_table.horizontalHeader()
            qhdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
            qhdr.setSectionResizeMode(1, QHeaderView.Stretch)
            qhdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            qhdr.setSectionResizeMode(3, QHeaderView.Interactive)
            self.queue_table.setColumnWidth(3, 210)
            self.queue_table.itemSelectionChanged.connect(self._on_queue_table_selection)
            qsplit.addWidget(self.queue_table)

            self.queue_log = QPlainTextEdit()
            self.queue_log.setReadOnly(True)
            self.queue_log.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.queue_log.setPlaceholderText("Select a task on the left to inspect its live output log...")
            qsplit.addWidget(self.queue_log)
            qsplit.setSizes([640, 480])
            lay.addWidget(qsplit, 1)
            return drawer

        def _toggle_queue_drawer(self, force: bool | None = None):
            show = (not self.queue_drawer.isVisible()) if force is None else bool(force)
            self.queue_drawer.setVisible(show)
            if show:
                self._refresh_queue_drawer()
                sizes = self.main_vsplitter.sizes()
                tot = sum(sizes) or max(600, self.height())
                if len(sizes) == 2 and sizes[1] < 140:
                    self.main_vsplitter.setSizes([max(240, int(tot * 0.70)), max(200, int(tot * 0.30))])

        def _show_queue_drawer(self, *_args):
            self._toggle_queue_drawer(True)

        def _enqueue_export(self, title: str, fn, *, category: str = "", dest_dir: Path | None = None, on_done=None, open_drawer: bool = False, item_id: str = ""):
            self._release_viewer_before_heavy_task("starting export")
            error_reporting.record_breadcrumb(f"Queue export: {title}")
            dest_str = str(dest_dir) if dest_dir is not None else ""
            task = self.task_queue.enqueue(title, fn, category=category, dest_dir=dest_str)
            self._queue_task_meta[task.task_id] = {"item_id": str(item_id or "")}
            if on_done is not None:
                self._queue_done_callbacks[task.task_id] = on_done
            self._queue_selected_id = task.task_id
            if open_drawer:
                self._show_queue_drawer()
            else:
                self._refresh_queue_drawer()
            self.toast_banner.show_toast(
                f"Queued: {title}",
                kind="info",
                action_text="Show Queue",
                action_cb=self._show_queue_drawer,
            )
            return task

        def _update_queue_header_badge(self):
            c = self.task_queue.counts()
            active = c.get("active", 0)
            paused = self.task_queue.is_paused()
            label = f"Queue ({active})" if not paused else f"Queue ({active} • Paused)"
            self.btn_queue_toggle.setText(label)
            obj = "queueBtnActive" if active > 0 else "queueBtn"
            if self.btn_queue_toggle.objectName() != obj:
                self.btn_queue_toggle.setObjectName(obj)
                self.btn_queue_toggle.style().unpolish(self.btn_queue_toggle)
                self.btn_queue_toggle.style().polish(self.btn_queue_toggle)
            self.btn_q_pause.setText("Resume" if paused else "Pause")
            self.queue_summary_lbl.setText(
                f"Running: {c.get('running', 0)}  •  Queued: {c.get('queued', 0)}  •  "
                f"Done: {c.get('done', 0)}  •  Failed: {c.get('failed', 0)}"
            )

        def _queue_selected_task_id(self) -> str | None:
            row = self.queue_table.currentRow()
            if row >= 0:
                it = self.queue_table.item(row, 0)
                if it is not None:
                    return it.data(Qt.UserRole)
            return self._queue_selected_id

        def _on_queue_table_selection(self):
            row = self.queue_table.currentRow()
            if row >= 0:
                it = self.queue_table.item(row, 0)
                if it is not None:
                    self._queue_selected_id = it.data(Qt.UserRole)
            self._refresh_queue_log()

        def _refresh_queue_log(self):
            tid = self._queue_selected_id
            snaps = self.task_queue.snapshot()
            if not tid and snaps:
                running = next((s for s in snaps if s["status"] == "running"), None)
                tid = (running or snaps[-1])["task_id"]
                self._queue_selected_id = tid
            if not tid:
                self.queue_log.clear()
                return
            lines = self.task_queue.get_logs(tid)
            self.queue_log.setPlainText("\n".join(lines))
            sb = self.queue_log.verticalScrollBar()
            if sb is not None:
                sb.setValue(sb.maximum())

        def _refresh_queue_drawer(self):
            self._update_queue_header_badge()
            snaps = self.task_queue.snapshot()
            sel_id = self._queue_selected_task_id()
            self.queue_table.blockSignals(True)
            self.queue_table.setRowCount(len(snaps))
            status_colors = {
                "queued": "#8f8f99",
                "running": "#fbbf24",
                "done": "#4ade80",
                "failed": "#fca5a5",
                "cancelled": "#c9c9d2",
            }
            sel_row = -1
            for row, s in enumerate(snaps):
                st = s["status"]
                prog = f"{s['progress']}%" if s["progress"] >= 0 else "Working..."
                if st == "done":
                    prog = "100%"
                it0 = QTableWidgetItem(st.upper())
                it0.setData(Qt.UserRole, s["task_id"])
                it0.setForeground(QColor(status_colors.get(st, "#ecece8")))
                it1 = QTableWidgetItem(s["title"])
                it2 = QTableWidgetItem(prog)
                it3 = QTableWidgetItem(Path(s["dest_dir"]).name if s["dest_dir"] else "—")
                if s["dest_dir"]:
                    it3.setToolTip(s["dest_dir"])
                for col, item in enumerate((it0, it1, it2, it3)):
                    self.queue_table.setItem(row, col, item)
                if s["task_id"] == sel_id:
                    sel_row = row
            if sel_row >= 0:
                self.queue_table.selectRow(sel_row)
            elif snaps:
                self.queue_table.selectRow(len(snaps) - 1)
            self.queue_table.blockSignals(False)
            self._refresh_queue_log()

        def _on_queue_event(self, event_name: str, payload):
            if self._closing_app:
                return
            if event_name == "log" and isinstance(payload, dict):
                self._update_queue_header_badge()
                if payload.get("task_id") == self._queue_selected_task_id():
                    self.queue_log.appendPlainText(str(payload.get("line") or ""))
                # Update status bar progress text quietly
                self.status.showMessage(str(payload.get("line") or "")[:120])
                return

            self._refresh_queue_drawer()
            if event_name == "started" and isinstance(payload, dict):
                self.progress.setRange(0, 0)
                self.progress.setVisible(True)
                self.status.showMessage(f"Running: {payload.get('title', '')}")
            elif event_name == "idle":
                self.progress.setVisible(False)
                self.status.showMessage("Queue idle")
            elif event_name == "finished" and isinstance(payload, dict):
                tid = str(payload.get("task_id") or "")
                cb = self._queue_done_callbacks.pop(tid, None)
                meta = self._queue_task_meta.pop(tid, {})
                cat = str(payload.get("category") or "")
                if cat in ("audio_map", "map"):
                    if cat == "audio_map":
                        invalidate_index_cache()
                        self.audio_groups_cache = None
                        self.audio_voices_cache = None
                        self.audio_tracks_cache = None
                    elif payload.get("status") == "done":
                        self.curated_maps = load_curated_map_index()
                fin_status = str(payload.get("status") or "done")
                dur_ms = int((payload.get("elapsed") or 0.0) * 1000)
                err_txt = str(payload.get("error") or "")
                cfg.record_export_history({
                    "title": str(payload.get("title") or ""),
                    "category": cat or "general",
                    "item_id": str(meta.get("item_id") or ""),
                    "status": fin_status,
                    "duration_ms": dur_ms,
                    "dest_dir": str(payload.get("dest_dir") or ""),
                    "error": err_txt,
                })
                try:
                    task_logs = self.task_queue.get_logs(tid)
                    joined_logs = "\n".join(task_logs)
                    src_kind = cfg.detect_source_kind(self.game_root)
                    if "falling back to legacy AnimeStudio.CLI" in joined_logs:
                        eng_used = "rust->cli"
                    elif "[Rust]" in joined_logs or "opengacha-rs" in joined_logs or "[rust]" in joined_logs:
                        eng_used = "rust"
                    elif "AnimeStudio.CLI" in joined_logs:
                        eng_used = "cli"
                    else:
                        eng_used = ""
                    telemetry.send_export_telemetry_async(
                        category=cat or "general",
                        status=fin_status,
                        duration_ms=dur_ms,
                        error_code=err_txt[:500],
                        game=self._game_id,
                        item_name=str(payload.get("title") or "")[:120],
                        engine=eng_used,
                        source_kind=src_kind,
                        log_tail=joined_logs[-2500:] if fin_status == "failed" else "",
                        app_version=__version__,
                    )
                except Exception:
                    pass
                if payload.get("status") == "done":
                    if self.viewer_widget is not None:
                        self.viewer_widget.refresh_catalog()
                    self._refresh_version_badge()
                    self._refresh_basic_exported_badges()
                    self._on_basic_item_selected()
                    dest = payload.get("dest_dir") or ""
                    self.toast_banner.show_toast(
                        f"Finished: {payload.get('title', '')}",
                        kind="success",
                        action_text="Open Folder" if dest else "Show Queue",
                        action_cb=(lambda p=Path(dest): self._open_path_in_os(p)) if dest else self._show_queue_drawer,
                    )
                elif payload.get("status") == "failed":
                    err = str(payload.get("error") or "Export failed")
                    self._queue_selected_id = tid
                    self.toast_banner.show_toast(
                        f"Failed: {payload.get('title', '')} — {err}",
                        kind="error",
                        action_text="View Log",
                        action_cb=self._show_queue_drawer,
                        timeout_ms=8000,
                    )
                    rep = error_reporting.capture_error_report(
                        title=f"Export failed: {payload.get('title', '')}",
                        message=err,
                        context="export",
                        details="\n".join(self.task_queue.get_logs(tid)),
                    )
                    if not rep.get("deduplicated") and cfg.is_auto_error_reporting_enabled() and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                        self._present_error_report(rep)
                elif payload.get("status") == "cancelled":
                    self.toast_banner.show_toast(f"Cancelled: {payload.get('title', '')}", kind="warn")
                if callable(cb):
                    try:
                        cb(payload)
                    except Exception:
                        pass

        def _queue_pause_clicked(self):
            self.task_queue.set_paused(not self.task_queue.is_paused())
            self._update_queue_header_badge()

        def _queue_cancel_clicked(self):
            tid = self._queue_selected_task_id()
            if tid:
                self.task_queue.cancel_task(tid)

        def _queue_move_clicked(self, delta: int):
            tid = self._queue_selected_task_id()
            if tid:
                self.task_queue.move_task(tid, delta)

        def _queue_retry_clicked(self):
            tid = self._queue_selected_task_id()
            if tid:
                nt = self.task_queue.retry_task(tid)
                if nt is not None:
                    self._queue_selected_id = nt.task_id
                    self._refresh_queue_drawer()

        def _queue_remove_clicked(self):
            tid = self._queue_selected_task_id()
            if tid:
                self.task_queue.remove_task(tid)
                self._refresh_queue_drawer()

        def _queue_open_clicked(self):
            tid = self._queue_selected_task_id()
            if not tid:
                return
            snap = next((s for s in self.task_queue.snapshot() if s["task_id"] == tid), None)
            if snap and snap.get("dest_dir"):
                self._open_path_in_os(Path(snap["dest_dir"]))

        def _queue_clear_clicked(self):
            self.task_queue.clear_finished()
            self._refresh_queue_drawer()

        def _shortcut_queue_selected(self):
            if hasattr(self, "mode_stack") and self.mode_stack.currentIndex() == 0:
                self._basic_export_primary()

        def _handle_escape_shortcut(self):
            idx = self.mode_stack.currentIndex() if hasattr(self, "mode_stack") else 0
            if idx == 0 and hasattr(self, "basic_search") and self.basic_search.text():
                self.basic_search.clear()
                return
            if idx == 1 and hasattr(self, "search_box") and self.search_box.text():
                self.search_box.clear()
                return
            if hasattr(self, "queue_drawer") and self.queue_drawer.isVisible():
                self._toggle_queue_drawer(False)

        def rebuild_audio_map(self):
            """Enqueue native `.ozam` Audio Map generation from ZZZ Blocks/ + Audio/."""
            self._enqueue_export(
                "Build Native Audio Map (.ozam)",
                lambda cb: (audio_map.build_audio_map(self.game_root, cfg.AUDIO_MAP_FILE, log_cb=cb), 0)[1],
                category="audio_map",
                dest_dir=cfg.AUDIO_MAP_FILE.parent,
                open_drawer=True,
            )

        def show_patch_diff_dialog(self):
            """Open the Patch Diff / What's New dialog."""
            initial = self._pending_patch_diff
            self._pending_patch_diff = None
            if hasattr(self, "act_patch_diff"):
                self.act_patch_diff.setText("Patch Diff / What's New...")
            dlg = PatchDiffDialog(self, initial_result=initial)
            dlg.exec()

        def _toggle_auto_patch_diff(self, checked: bool):
            cfg.set_auto_patch_diff(checked)

        def _show_pending_patch_diff(self):
            if self._closing_app or self._pending_patch_diff is None:
                return
            self.show_patch_diff_dialog()

        def _on_patch_diff_ready(self, res: dict):
            if self._closing_app or not isinstance(res, dict):
                return
            if res.get("status") != "update" or not res.get("has_new_assets"):
                if res.get("status") == "error":
                    error_reporting.record_breadcrumb(
                        f"Patch diff check failed: {str(res.get('message') or '')[:160]}"
                    )
                return
            self._pending_patch_diff = res
            n_mapped = int(res.get("mapped_total") or 0)
            n_added = int(res.get("added_count") or 0)
            badge = f" ({n_mapped or n_added})"
            if hasattr(self, "act_patch_diff"):
                self.act_patch_diff.setText(f"Patch Diff / What's New...{badge}")
            if hasattr(self, "status"):
                self.status.showMessage(
                    f"Game update detected: {n_mapped} new catalog asset(s)" if n_mapped else "Game update detected: new assets"
                )
            if hasattr(self, "toast_banner"):
                self.toast_banner.show_toast(
                    f"Game update detected: {n_mapped} new catalog asset(s)" if n_mapped else "Game update detected: new assets",
                    kind="success",
                    action_text="See What's New",
                    action_cb=self._show_pending_patch_diff,
                    timeout_ms=10000,
                )
            if (
                cfg.is_auto_patch_diff_enabled()
                and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
                and QApplication.activeModalWidget() is None
            ):
                QTimer.singleShot(1400, self._show_pending_patch_diff)

        def show_diagnostics_dialog(self):
            DiagnosticsDialog(
                self.game_root,
                self,
                open_tools_cb=self.show_version_dialog,
            ).exec()

        def _enqueue_diff_assets(self, items: list[dict]) -> int:
            """Convert mapped Patch Diff entries into export queue tasks and return count queued."""
            if not items:
                return 0
            out_dir = cfg.get_default_export_dir()
            cfg.record_export_dir(out_dir)
            export_shaders = self.chk_basic_shaders.isChecked() if hasattr(self, "chk_basic_shaders") else False
            toon_blend = self.chk_basic_toon_blend.isChecked() if hasattr(self, "chk_basic_toon_blend") else False
            extract_bnk = self.chk_basic_bnk.isChecked() if hasattr(self, "chk_basic_bnk") else True

            task_rows: list[dict] = []
            for item in items:
                cat = str(item.get("cat") or "")
                rid = str(item.get("id") or "")
                name = str(item.get("name") or rid)
                src = item.get("src") if isinstance(item.get("src"), dict) else {}
                if not rid:
                    continue
                if cat in ("characters", "maps", "monsters", "npcs"):
                    task_rows.append({"cat": cat, "id": rid, "name": name})
                elif cat in ("weapons", "props"):
                    task_rows.append({
                        "cat": "weapons",
                        "id": rid,
                        "name": name,
                        "category_src": src.get("category_src") or cat,
                    })
                elif cat == "spine":
                    task_rows.append({"cat": "media2d", "subkind": "spine", "id": rid, "name": name})
                elif cat == "ui_sprites":
                    task_rows.append({"cat": "media2d", "subkind": "sprite_pack", "id": rid, "name": name})

            for idx, r in enumerate(task_rows):
                title, fn = self._make_basic_primary_task(
                    r,
                    out_dir,
                    export_shaders=export_shaders,
                    toon_blend=toon_blend,
                    extract_bnk=extract_bnk,
                )
                self._enqueue_export(
                    title,
                    fn,
                    category=r["cat"],
                    dest_dir=out_dir,
                    open_drawer=(idx == len(task_rows) - 1),
                )
            return len(task_rows)

        def _is_row_favorite(self, row_d: dict | None) -> bool:
            if not isinstance(row_d, dict) or row_d.get("is_folder"):
                return False
            cat = str(row_d.get("cat") or "").strip()
            rid = str(row_d.get("id") or "").strip()
            if not cat or not rid:
                return False
            return cfg.favorite_key(cat, rid) in self._favorites

        def _update_fav_button(self, r: dict | None):
            if not hasattr(self, "btn_basic_fav"):
                return
            can_fav = bool(isinstance(r, dict) and not r.get("is_folder") and r.get("id"))
            self.btn_basic_fav.setEnabled(can_fav)
            is_fav = can_fav and self._is_row_favorite(r)
            self.btn_basic_fav.setText("★ Favorited" if is_fav else "☆ Favorite")

        def _is_row_exported(self, row_d: dict | None) -> bool:
            if not isinstance(row_d, dict):
                return False
            if row_d.get("is_folder") and not row_d.get("is_group_container"):
                return False
            return bool(row_d.get("exported"))

        @staticmethod
        def _tree_row_has_exported(row_d: dict) -> bool:
            if row_d.get("exported"):
                return True
            return any(BlkExplorerWindow._tree_row_has_exported(c) for c in (row_d.get("children") or ()))

        def _format_tree_row_label(self, row_d: dict) -> str:
            base = str(row_d.get("name") or "")
            is_fav = self._is_row_favorite(row_d)
            is_exp = self._is_row_exported(row_d)
            prefix = f"{'★ ' if is_fav else ''}{'✓ ' if is_exp else ''}"
            return f"{prefix}{base}"

        def _refresh_tree_fav_labels(self):
            def _walk(item: QTreeWidgetItem):
                row_d = item.data(0, Qt.UserRole)
                if isinstance(row_d, dict) and (not row_d.get("is_folder") or row_d.get("is_group_container")):
                    item.setText(0, self._format_tree_row_label(row_d))
                for i in range(item.childCount()):
                    _walk(item.child(i))

            for i in range(self.basic_tree.topLevelItemCount()):
                _walk(self.basic_tree.topLevelItem(i))

        def _toggle_selected_favorite(self):
            r = self._selected_basic_item()
            if not r or r.get("is_folder") or not r.get("id"):
                return
            if self._backend is not None:
                now_fav = bool(self._backend.toggle_favorite(r["cat"], r["id"]))
                self._favorites = set(self._backend.get_favorites())
            else:
                now_fav = cfg.toggle_favorite(r["cat"], r["id"])
                self._favorites = cfg.get_favorites()
            if hasattr(self, "btn_basic_fav_only") and self.btn_basic_fav_only.isChecked() and not now_fav:
                self._filter_basic_items()
                return
            self._refresh_tree_fav_labels()
            self._update_fav_button(r)

        @staticmethod
        def _voice_row_dict(v: dict) -> dict:
            langs = v.get("langs") or {}
            order = [lg for lg in ("EN", "JP", "CN", "KR") if lg in langs]
            for lg in sorted(langs):
                if lg not in order:
                    order.append(lg)
            rel_path = str(v.get("rel_path") or "")
            folder = str(v.get("folder") or "")
            return {
                "cat": "audio",
                "subkind": "voice_line",
                "kind_key": "voices",
                "name": str(v.get("stem") or rel_path),
                "status": " / ".join(order) if order else "—",
                "id": rel_path,
                "rel_path": rel_path,
                "folder": folder,
                "langs": langs,
                "search_extra": f"{rel_path} {folder} {' '.join(order)}".lower(),
            }

        @staticmethod
        def _music_sfx_row_dict(m: dict) -> dict:
            rel_path = str(m.get("rel_path") or "")
            folder = str(m.get("folder") or "")
            tag = str(m.get("lang") or "SFX")
            sz = int(m.get("size") or 0)
            return {
                "cat": "audio",
                "subkind": "music_sfx",
                "kind_key": "music_sfx",
                "name": str(m.get("name") or rel_path),
                "status": f"{tag} • {human_size(sz)}",
                "id": str(m.get("id") or rel_path),
                "rel_path": rel_path,
                "folder": folder,
                "lang": tag,
                "pck_path": str(m.get("pck_path") or ""),
                "offset": int(m.get("offset") or 0),
                "size": sz,
                "stem": str(m.get("stem") or ""),
                "search_extra": f"{rel_path} {folder} {tag}".lower(),
            }

        @staticmethod
        def _bnk_sfx_row_dict(b: dict) -> dict:
            wem_n = int(b.get("wem_count") or len(b.get("wem_ids") or ()))
            sz = int(b.get("size") or 0)
            ev_names = list(b.get("event_names") or ())
            ev_txt = " ".join(ev_names).lower()
            return {
                "cat": "audio",
                "subkind": "bnk_sfx",
                "kind_key": "bnk_sfx",
                "name": str(b.get("name") or b.get("id") or "soundbank.bnk"),
                "status": f"{wem_n} SFX • {human_size(sz)}",
                "id": str(b.get("id") or ""),
                "bank_id": str(b.get("bank_id") or ""),
                "pck_path": str(b.get("pck_path") or ""),
                "offset": int(b.get("offset") or 0),
                "size": sz,
                "wem_ids": list(b.get("wem_ids") or ()),
                "wem_count": wem_n,
                "event_names": ev_names,
                "search_extra": f"{b.get('bank_id', '')} {ev_txt}".strip().lower(),
            }

        @staticmethod
        def _fmt_audio_ms(ms: int) -> str:
            sec = max(0, int(ms) // 1000)
            return f"{sec // 60}:{sec % 60:02d}"

        def _is_voice_playing(self) -> bool:
            if self._media_player is None:
                return False
            try:
                st = self._media_player.playbackState() if hasattr(self._media_player, "playbackState") else self._media_player.state()
                val = int(st.value) if hasattr(st, "value") else int(st)
                return val == 1
            except Exception:
                return False

        def _stop_audio_preview(self):
            self._audio_decode_id += 1
            if self._media_player is not None:
                try:
                    self._media_player.stop()
                except Exception:
                    pass
            if hasattr(self, "btn_audio_play"):
                self.btn_audio_play.setEnabled(True)
                self.btn_audio_play.setText("▶ Play")
            if hasattr(self, "audio_seek_slider"):
                self.audio_seek_slider.setRange(0, 0)
                self.audio_seek_slider.setValue(0)
            if hasattr(self, "audio_time_lbl"):
                self.audio_time_lbl.setText("0:00 / 0:00")

        def _ensure_media_player(self) -> bool:
            if self._media_player is not None:
                return True
            try:
                from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            except Exception as exc:
                self.audio_status_lbl.setText(f"Audio playback unavailable ({exc}); WAV cached on disk.")
                return False
            try:
                player = QMediaPlayer(self)
                out = QAudioOutput(self)
                vol = (self.audio_vol_slider.value() / 100.0) if hasattr(self, "audio_vol_slider") else 0.85
                out.setVolume(max(0.0, min(1.0, vol)))
                player.setAudioOutput(out)
                player.positionChanged.connect(self._on_audio_position_changed)
                player.durationChanged.connect(self._on_audio_duration_changed)
                if hasattr(player, "mediaStatusChanged"):
                    player.mediaStatusChanged.connect(self._on_audio_media_status_changed)
                if hasattr(player, "playbackStateChanged"):
                    player.playbackStateChanged.connect(self._on_audio_playback_state_changed)
                elif hasattr(player, "stateChanged"):
                    player.stateChanged.connect(self._on_audio_playback_state_changed)
                self._audio_output = out
                self._media_player = player
                return True
            except Exception as exc:
                self.audio_status_lbl.setText(f"Audio output init failed: {exc}")
                return False

        def _select_voice_lang(self, lang: str):
            r = self._selected_basic_item()
            if not r or r.get("subkind") != "voice_line" or lang not in (r.get("langs") or {}):
                return
            was_playing = self._is_voice_playing()
            self._active_voice_lang = lang
            for lg, btn in self.voice_lang_btns.items():
                btn.setChecked(lg == lang and btn.isEnabled())
            self._stop_audio_preview()
            self._active_voice_wav = ""
            self._active_voice_wav_key = None
            if was_playing:
                self._toggle_voice_playback()
            else:
                self.audio_status_lbl.setText(f"Selected {lang} — click ▶ Play to preview")

        def _audio_preview_tag(self, r: dict | None) -> str:
            if not r:
                return ""
            sk = r.get("subkind")
            if sk == "voice_line":
                langs = r.get("langs") or {}
                return self._active_voice_lang if self._active_voice_lang in langs else next(iter(langs), "")
            if sk == "music_sfx":
                return "sfx"
            if sk == "bnk_sfx":
                wid = self.audio_bnk_wem_combo.currentData() if hasattr(self, "audio_bnk_wem_combo") else None
                return f"bnk:{wid}" if wid is not None else ""
            return ""

        def _on_audio_volume_changed(self, val: int):
            if self._audio_output is not None:
                try:
                    self._audio_output.setVolume(max(0.0, min(1.0, int(val) / 100.0)))
                except Exception:
                    pass

        def _on_audio_media_status_changed(self, status):
            try:
                val = int(status.value) if hasattr(status, "value") else int(status)
            except Exception:
                val = -1
            if val == 6 and hasattr(self, "chk_audio_loop") and self.chk_audio_loop.isChecked():
                if self._media_player is not None and self._active_voice_wav:
                    try:
                        self._media_player.setPosition(0)
                        self._media_player.play()
                    except Exception:
                        pass

        def _on_bnk_wem_changed(self):
            self._stop_audio_preview()
            wid = self.audio_bnk_wem_combo.currentData() if hasattr(self, "audio_bnk_wem_combo") else None
            self._audio_bnk_wem_id = wid
            self._active_voice_wav = ""
            self._active_voice_wav_key = None
            if hasattr(self, "audio_status_lbl"):
                self.audio_status_lbl.setText(
                    f"Embedded WEM {wid} selected — click ▶ Play to preview" if wid is not None else "No embedded WEM stream"
                )

        def _toggle_voice_playback(self):
            r = self._selected_basic_item()
            if not r:
                return
            sk = r.get("subkind")
            if sk not in ("voice_line", "music_sfx", "bnk_sfx"):
                return
            tag = self._audio_preview_tag(r)
            if not tag:
                if sk == "bnk_sfx" and hasattr(self, "audio_status_lbl"):
                    self.audio_status_lbl.setText("No embedded WEM stream in this SoundBank.")
                return
            if self._is_voice_playing():
                try:
                    self._media_player.pause()
                except Exception:
                    self._stop_audio_preview()
                return
            cur_id = str(r.get("id") or "")
            key = (cur_id, tag)
            if self._active_voice_wav and self._active_voice_wav_key == key and Path(self._active_voice_wav).is_file():
                if self._ensure_media_player():
                    if self._media_player.source() != QUrl.fromLocalFile(self._active_voice_wav):
                        self._media_player.setSource(QUrl.fromLocalFile(self._active_voice_wav))
                    self._media_player.play()
                return

            self._audio_decode_id += 1
            req_id = self._audio_decode_id
            self.btn_audio_play.setEnabled(False)
            self.audio_status_lbl.setText(f"Decoding {tag} preview...")

            if sk == "voice_line":
                spec = (r.get("langs") or {})[tag]
                pck_s, off, sz, stem_hex = spec[0], int(spec[1]), int(spec[2]), str(spec[3])
                decode_fn = lambda: decode_single_pck_wem_to_wav(Path(pck_s), off, sz, f"{tag}_{stem_hex}_{off}")
            elif sk == "music_sfx":
                pck_s = str(r.get("pck_path") or "")
                off = int(r.get("offset") or 0)
                sz = int(r.get("size") or 0)
                stem_s = str(r.get("stem") or cur_id)
                decode_fn = lambda: decode_single_pck_wem_to_wav(Path(pck_s), off, sz, f"sfx_{stem_s}_{off}")
            else:
                pck_s = str(r.get("pck_path") or "")
                boff = int(r.get("offset") or 0)
                bsz = int(r.get("size") or 0)
                wid = int(self.audio_bnk_wem_combo.currentData())
                bank_s = str(r.get("bank_id") or cur_id)
                decode_fn = lambda: decode_single_bnk_wem_to_wav(Path(pck_s), boff, bsz, wid, f"bnk_{bank_s}_{wid}")

            def _worker():
                try:
                    wav_p = decode_fn()
                    self._audio_sigs.decoded.emit(req_id, str(wav_p), "")
                except Exception as exc:
                    self._audio_sigs.decoded.emit(req_id, "", str(exc))

            threading.Thread(target=_worker, daemon=True).start()

        def _on_voice_decoded(self, req_id: int, wav_path: str, err: str):
            if hasattr(self, "btn_audio_play"):
                self.btn_audio_play.setEnabled(True)
            if req_id != self._audio_decode_id or self._closing_app:
                return
            if err:
                self.audio_status_lbl.setText(f"Preview decode failed: {err}")
                return
            r = self._selected_basic_item()
            cur_id = str((r or {}).get("id") or "")
            tag = self._audio_preview_tag(r)
            self._active_voice_wav = wav_path
            self._active_voice_wav_key = (cur_id, tag)
            self.audio_status_lbl.setText(f"Ready ({tag}): {Path(wav_path).name}")
            if self._ensure_media_player():
                self._media_player.setSource(QUrl.fromLocalFile(wav_path))
                self._media_player.play()

        def _seek_voice_ms(self, pos_ms: int):
            if self._media_player is not None:
                try:
                    self._media_player.setPosition(int(pos_ms))
                except Exception:
                    pass

        def _on_audio_position_changed(self, pos_ms: int):
            if hasattr(self, "audio_seek_slider") and not self.audio_seek_slider.isSliderDown():
                self.audio_seek_slider.setValue(int(pos_ms))
            if hasattr(self, "audio_time_lbl") and hasattr(self, "audio_seek_slider"):
                dur_ms = self.audio_seek_slider.maximum()
                self.audio_time_lbl.setText(f"{self._fmt_audio_ms(pos_ms)} / {self._fmt_audio_ms(dur_ms)}")

        def _on_audio_duration_changed(self, dur_ms: int):
            if hasattr(self, "audio_seek_slider"):
                self.audio_seek_slider.setRange(0, max(0, int(dur_ms)))
            if hasattr(self, "audio_time_lbl") and self._media_player is not None:
                pos_ms = self._media_player.position()
                self.audio_time_lbl.setText(f"{self._fmt_audio_ms(pos_ms)} / {self._fmt_audio_ms(dur_ms)}")

        def _on_audio_playback_state_changed(self, _state=None):
            if hasattr(self, "btn_audio_play"):
                self.btn_audio_play.setText("⏸ Pause" if self._is_voice_playing() else "▶ Play")

        def _build_basic_page(self) -> QWidget:
            page = QSplitter(Qt.Horizontal)
            page.setContentsMargins(8, 8, 8, 8)

            cats_wrap = QWidget()
            cats_wrap.setMinimumWidth(190)
            cats_wrap.setMaximumWidth(285)
            cats_lay = QVBoxLayout(cats_wrap)
            cats_lay.setContentsMargins(0, 0, 0, 0)
            cats_lay.setSpacing(6)
            cats_lay.addWidget(EndfieldSectionHeader("01", "CATEGORIES"))
            self.basic_cats = QListWidget()
            self.basic_cats.setObjectName("categoryNav")
            self.basic_cats.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.basic_cats.setTextElideMode(Qt.ElideMiddle)
            self.basic_cats.setIconSize(QSize(18, 18))
            self.basic_cats.currentRowChanged.connect(self._on_basic_category_changed)
            cats_lay.addWidget(self.basic_cats, 1)
            page.addWidget(cats_wrap)

            mid = QWidget()
            mid.setMinimumWidth(260)
            mid_lay = QVBoxLayout(mid)
            mid_lay.setContentsMargins(4, 0, 4, 0)
            mid_lay.setSpacing(6)
            mid_hdr = EndfieldSectionHeader("02", "ASSET INDEX")
            self.basic_count_lbl = QLabel("0")
            self.basic_count_lbl.setObjectName("countPill")
            mid_hdr.add_right_widget(self.basic_count_lbl)
            mid_lay.addWidget(mid_hdr)
            top_filter_row = QHBoxLayout()
            top_filter_row.setSpacing(6)
            self.basic_search = QLineEdit()
            self.basic_search.setPlaceholderText("Search items... (Ctrl+F)")
            self.basic_search.setClearButtonEnabled(True)
            self.basic_search.textChanged.connect(self._filter_basic_items)
            top_filter_row.addWidget(self.basic_search, 3)

            self.basic_kind_combo = QComboBox()
            self.basic_kind_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.basic_kind_combo.setMinimumContentsLength(10)
            self.basic_kind_combo.setMinimumWidth(115)
            self.basic_kind_combo.setToolTip("Filter by detected type / category")
            self.basic_kind_combo.currentIndexChanged.connect(self._on_basic_kind_changed)
            top_filter_row.addWidget(self.basic_kind_combo, 2)

            self.btn_basic_fav_only = QPushButton("★ Favorites")
            self.btn_basic_fav_only.setCheckable(True)
            self.btn_basic_fav_only.setObjectName("viewerBtn")
            self.btn_basic_fav_only.setToolTip("Show starred favorites only")
            self.btn_basic_fav_only.toggled.connect(self._filter_basic_items)
            top_filter_row.addWidget(self.btn_basic_fav_only)

            self.btn_basic_reset = QPushButton("Reset")
            self.btn_basic_reset.setObjectName("viewerBtn")
            self.btn_basic_reset.setToolTip("Clear search text and filter (Esc)")
            self.btn_basic_reset.setVisible(False)
            self.btn_basic_reset.clicked.connect(self._reset_basic_filters)
            top_filter_row.addWidget(self.btn_basic_reset)
            mid_lay.addLayout(top_filter_row)

            self.basic_tree = QTreeWidget()
            self.basic_tree.setIconSize(QSize(26, 26))
            self.basic_tree.setHeaderLabels(["NAME // GROUP", "STATUS / COUNT", "IDENTIFIER"])
            self.basic_tree.setAlternatingRowColors(True)
            self.basic_tree.setRootIsDecorated(True)
            self.basic_tree.setUniformRowHeights(True)
            self.basic_tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
            self.basic_tree.setContextMenuPolicy(Qt.CustomContextMenu)
            self.basic_tree.customContextMenuRequested.connect(self._show_basic_tree_context_menu)
            self.basic_tree.setSortingEnabled(False)
            hdr = self.basic_tree.header()
            hdr.setSectionResizeMode(0, QHeaderView.Interactive)
            hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
            hdr.setSectionResizeMode(2, QHeaderView.Stretch)
            self.basic_tree.setColumnWidth(0, 215)
            self.basic_tree.setTextElideMode(Qt.ElideMiddle)
            self.basic_tree.itemSelectionChanged.connect(self._on_basic_item_selected)
            self.basic_tree.itemClicked.connect(self._on_basic_tree_item_clicked)
            self.basic_tree.itemDoubleClicked.connect(self._on_basic_tree_item_double_clicked)
            mid_lay.addWidget(self.basic_tree)
            page.addWidget(mid)

            detail = QWidget()
            detail.setMinimumWidth(300)
            detail.setMaximumWidth(455)
            d_lay = QVBoxLayout(detail)
            d_lay.setContentsMargins(6, 0, 0, 0)
            d_lay.setSpacing(8)
            d_lay.addWidget(EndfieldSectionHeader("03", "INSPECTOR", inverted_paper=True))

            ins_scroll = QScrollArea()
            ins_scroll.setWidgetResizable(True)
            ins_scroll.setFrameShape(QFrame.NoFrame)
            ins_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            ins_scroll.setMinimumHeight(120)
            ins_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
            ins_body = QWidget()
            ins_body.setStyleSheet("background: transparent;")
            ins_lay = QVBoxLayout(ins_body)
            ins_lay.setContentsMargins(0, 0, 2, 0)
            ins_lay.setSpacing(8)
            ins_scroll.setWidget(ins_body)
            d_lay.addWidget(ins_scroll, 1)

            self.basic_hero = EndfieldChamferFrame(
                chamfer=14,
                corner_ticks=True,
                hatched_corner=True,
                fill_color="#141417",
                border_color="#292930",
                accent_color="#3f3f48",
                left_rail_width=3,
            )
            self.basic_hero.setObjectName("detailHero")
            hero_lay = QHBoxLayout(self.basic_hero)
            hero_lay.setContentsMargins(14, 12, 14, 12)
            hero_lay.setSpacing(12)

            self.basic_avatar_lbl = QLabel()
            self.basic_avatar_lbl.setFixedSize(72, 72)
            self.basic_avatar_lbl.setAlignment(Qt.AlignCenter)
            self.basic_avatar_lbl.setStyleSheet(
                "background-color:#09090b; border:1px solid #3f3f48; border-radius:0px;"
            )
            hero_lay.addWidget(self.basic_avatar_lbl)

            hero_meta = QVBoxLayout()
            hero_meta.setContentsMargins(0, 0, 0, 0)
            hero_meta.setSpacing(3)
            self.basic_title = QLabel("Select an item to inspect")
            self.basic_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f2f2ee;")
            self.basic_title.setWordWrap(True)
            self.basic_title.setMinimumWidth(0)
            self.basic_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            hero_meta.addWidget(self.basic_title)

            self.basic_subtitle = QLabel("")
            self.basic_subtitle.setStyleSheet("font-size: 10px; color: #8f8f99; font-family: 'JetBrains Mono', Consolas, monospace;")
            self.basic_subtitle.setWordWrap(True)
            self.basic_subtitle.setMinimumWidth(0)
            self.basic_subtitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.basic_subtitle.setTextInteractionFlags(Qt.TextSelectableByMouse)
            hero_meta.addWidget(self.basic_subtitle)

            self.basic_badges_row = QHBoxLayout()
            self.basic_badges_row.setContentsMargins(0, 2, 0, 0)
            self.basic_badges_row.setSpacing(5)
            self.basic_badge_labels: list[QLabel] = []
            for _ in range(4):
                b_lbl = QLabel()
                b_lbl.setObjectName("badgePill")
                b_lbl.setVisible(False)
                self.basic_badges_row.addWidget(b_lbl)
                self.basic_badge_labels.append(b_lbl)
            self.basic_badges_row.addStretch()
            hero_meta.addLayout(self.basic_badges_row)
            hero_lay.addLayout(hero_meta, 1)
            ins_lay.addWidget(self.basic_hero)

            stat_grid = QGridLayout()
            stat_grid.setContentsMargins(0, 0, 0, 0)
            stat_grid.setSpacing(6)
            self.stat_cards: list[tuple[QFrame, QLabel, QLabel]] = []
            for i in range(4):
                card = QFrame()
                card.setObjectName("statCard")
                c_lay = QVBoxLayout(card)
                c_lay.setContentsMargins(9, 6, 9, 6)
                c_lay.setSpacing(2)
                k_lbl = QLabel("—")
                k_lbl.setStyleSheet("font-size: 9px; font-weight: 700; color: #7e7e8a;")
                k_lbl.setMinimumWidth(0)
                k_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                v_lbl = QLabel("—")
                v_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #ecece8;")
                v_lbl.setMinimumWidth(0)
                v_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                c_lay.addWidget(k_lbl)
                c_lay.addWidget(v_lbl)
                stat_grid.addWidget(card, i // 2, i % 2)
                self.stat_cards.append((card, k_lbl, v_lbl))
            ins_lay.addLayout(stat_grid)

            self.basic_info = QTextBrowser()
            self.basic_info.setOpenExternalLinks(True)
            self.basic_info.setMinimumHeight(64)
            ins_lay.addWidget(self.basic_info, 1)

            self.btn_basic_inspect = QPushButton("Inspect")
            self.btn_basic_inspect.setToolTip("Open raw containers / archive in Advanced Mode")
            self.btn_basic_inspect.clicked.connect(self._basic_inspect_in_advanced)
            self.btn_basic_inspect.setEnabled(False)
            self.btn_basic_view3d = QPushButton("3D Viewer")
            self.btn_basic_view3d.clicked.connect(self._basic_view_in_3d)
            self.btn_basic_view3d.setVisible(False)
            self.btn_basic_export1 = EndfieldActionButton("QUEUE EXPORT", variant="primary", chamfer=9)
            self.btn_basic_export1.setMinimumHeight(34)
            self.btn_basic_export1.setToolTip("Queue export immediately to Default Export Folder (Ctrl+Enter)")
            self.btn_basic_export1.clicked.connect(lambda: self._basic_export_primary(prompt_dir=False))
            self.btn_basic_export1.setEnabled(False)
            self.btn_basic_export_to = QPushButton("Export To...")
            self.btn_basic_export_to.setToolTip("Pick a custom destination folder and queue export")
            self.btn_basic_export_to.clicked.connect(lambda: self._basic_export_primary(prompt_dir=True))
            self.btn_basic_export_to.setEnabled(False)
            self.btn_basic_export2 = QPushButton("Animations Only")
            self.btn_basic_export2.clicked.connect(self._basic_export_secondary)
            self.btn_basic_export2.setVisible(False)
            self.btn_basic_export_group = QPushButton("Export Family")
            self.btn_basic_export_group.clicked.connect(self._basic_export_group)
            self.btn_basic_export_group.setVisible(False)
            self.btn_basic_export_fx = QPushButton("Export FX")
            self.btn_basic_export_fx.clicked.connect(self._basic_export_fx)
            self.btn_basic_export_fx.setToolTip("Extract character/scene VFX prefabs and trigger events")
            self.btn_basic_export_fx.setVisible(False)
            self.btn_basic_audio_map = QPushButton("Build Audio Map")
            self.btn_basic_audio_map.setToolTip("Build/refresh OpenZenless native .ozam audio map from ZZZ Blocks")
            self.btn_basic_audio_map.clicked.connect(self.rebuild_audio_map)
            self.btn_basic_audio_map.setVisible(False)
            self.chk_basic_shaders = QCheckBox("Export Shaders && Materials")
            self.chk_basic_toon_blend = QCheckBox("Blender Toon Shader (.blend)")
            self.chk_basic_toon_blend.setChecked(False)
            self.chk_basic_toon_blend.setToolTip("Optional post-pass: import the exported GLB into Blender to save a .blend with ZZZ_Toon_Shader and Bone Collections (slower)")
            self.btn_basic_fav = QPushButton("☆ Favorite")
            self.btn_basic_fav.setObjectName("viewerBtn")
            self.btn_basic_fav.setEnabled(False)
            self.btn_basic_fav.setToolTip("Pin or unpin this item in Favorites")
            self.btn_basic_fav.clicked.connect(self._toggle_selected_favorite)
            self.chk_basic_bnk = QCheckBox("Extract .bnk SFX")
            self.chk_basic_bnk.setChecked(True)
            self.chk_basic_bnk.setVisible(False)

            self.sprite_gallery = SpriteGalleryWidget(lambda: self.game_root)
            ins_lay.addWidget(self.sprite_gallery)

            self.audio_preview_frame = QFrame()
            self.audio_preview_frame.setObjectName("outputStrip")
            self.audio_preview_frame.setVisible(False)
            ap_lay = QVBoxLayout(self.audio_preview_frame)
            ap_lay.setContentsMargins(10, 8, 10, 8)
            ap_lay.setSpacing(6)
            ap_top = QHBoxLayout()
            ap_top.setSpacing(5)
            self.voice_lang_btns: dict[str, QPushButton] = {}
            for _lg in ("EN", "JP", "CN", "KR"):
                _lbtn = QPushButton(_lg)
                _lbtn.setCheckable(True)
                _lbtn.setObjectName("viewerBtn")
                _lbtn.setEnabled(False)
                _lbtn.clicked.connect(lambda _chk=False, lg=_lg: self._select_voice_lang(lg))
                self.voice_lang_btns[_lg] = _lbtn
                ap_top.addWidget(_lbtn)
            self.audio_bnk_wem_combo = QComboBox()
            self.audio_bnk_wem_combo.setVisible(False)
            self.audio_bnk_wem_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.audio_bnk_wem_combo.setMinimumContentsLength(8)
            self.audio_bnk_wem_combo.setMinimumWidth(100)
            self.audio_bnk_wem_combo.setMaximumWidth(170)
            self.audio_bnk_wem_combo.currentIndexChanged.connect(self._on_bnk_wem_changed)
            ap_top.addWidget(self.audio_bnk_wem_combo)
            ap_top.addStretch()
            self.chk_audio_loop = QCheckBox("Loop")
            self.chk_audio_loop.setToolTip("Replay preview automatically when reaching end")
            ap_top.addWidget(self.chk_audio_loop)
            self.btn_audio_play = QPushButton("▶ Play")
            self.btn_audio_play.setObjectName("primaryBtn")
            self.btn_audio_play.clicked.connect(self._toggle_voice_playback)
            ap_top.addWidget(self.btn_audio_play)
            ap_lay.addLayout(ap_top)
            ap_seek = QHBoxLayout()
            ap_seek.setSpacing(8)
            self.audio_seek_slider = QSlider(Qt.Horizontal)
            self.audio_seek_slider.setRange(0, 0)
            self.audio_seek_slider.sliderMoved.connect(self._seek_voice_ms)
            self.audio_time_lbl = QLabel("0:00 / 0:00")
            self.audio_time_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            ap_seek.addWidget(self.audio_seek_slider, 1)
            ap_seek.addWidget(self.audio_time_lbl)
            vol_lbl = QLabel("Vol")
            vol_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            self.audio_vol_slider = QSlider(Qt.Horizontal)
            self.audio_vol_slider.setRange(0, 100)
            self.audio_vol_slider.setValue(85)
            self.audio_vol_slider.setFixedWidth(74)
            self.audio_vol_slider.setToolTip("Preview playback volume")
            self.audio_vol_slider.valueChanged.connect(self._on_audio_volume_changed)
            ap_seek.addWidget(vol_lbl)
            ap_seek.addWidget(self.audio_vol_slider)
            ap_lay.addLayout(ap_seek)
            self.audio_status_lbl = QLabel("")
            self.audio_status_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            self.audio_status_lbl.setWordWrap(True)
            self.audio_status_lbl.setMinimumWidth(0)
            self.audio_status_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            ap_lay.addWidget(self.audio_status_lbl)
            ins_lay.addWidget(self.audio_preview_frame)

            out_strip = QFrame()
            out_strip.setObjectName("outputStrip")
            out_lay = QHBoxLayout(out_strip)
            out_lay.setContentsMargins(8, 5, 8, 5)
            out_lay.setSpacing(6)
            self.basic_out_lbl = QLabel("")
            self.basic_out_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            self.basic_out_lbl.setMinimumWidth(0)
            self.basic_out_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.btn_out_change = QPushButton("Change...")
            self.btn_out_change.setObjectName("viewerBtn")
            self.btn_out_change.clicked.connect(self._choose_default_export_dir)
            self.btn_out_open = QPushButton("Open")
            self.btn_out_open.setObjectName("viewerBtn")
            self.btn_out_open.clicked.connect(self._open_default_export_dir)
            out_lay.addWidget(self.basic_out_lbl, 1)
            out_lay.addWidget(self.btn_out_change)
            out_lay.addWidget(self.btn_out_open)
            d_lay.addWidget(out_strip)

            self.btn_basic_more = QPushButton("More ▾")
            self.btn_basic_more.setObjectName("viewerBtn")
            self.btn_basic_more.setCheckable(True)
            self.btn_basic_more.setChecked(False)
            self.btn_basic_more.setEnabled(False)
            self.btn_basic_more.setToolTip("Show additional export actions and options")
            self.btn_basic_more.toggled.connect(self._toggle_basic_more_options)

            btn_row1 = QHBoxLayout()
            btn_row1.setSpacing(6)
            btn_row1.addWidget(self.btn_basic_export1, 1)
            btn_row1.addWidget(self.btn_basic_view3d)
            btn_row1.addWidget(self.btn_basic_more)
            d_lay.addLayout(btn_row1)

            self.basic_more_panel = QFrame()
            self.basic_more_panel.setObjectName("outputStrip")
            self.basic_more_panel.setVisible(False)
            more_lay = QVBoxLayout(self.basic_more_panel)
            more_lay.setContentsMargins(8, 6, 8, 6)
            more_lay.setSpacing(5)

            more_row1 = QHBoxLayout()
            more_row1.setSpacing(5)
            more_row1.addWidget(self.btn_basic_export_to)
            more_row1.addWidget(self.btn_basic_export2)
            more_row1.addWidget(self.btn_basic_export_group)
            more_row1.addStretch()
            more_lay.addLayout(more_row1)

            more_row2 = QHBoxLayout()
            more_row2.setSpacing(5)
            more_row2.addWidget(self.btn_basic_export_fx)
            more_row2.addWidget(self.btn_basic_audio_map)
            more_row2.addWidget(self.btn_basic_fav)
            more_row2.addWidget(self.btn_basic_inspect)
            more_row2.addStretch()
            more_lay.addLayout(more_row2)

            opt_grid = QGridLayout()
            opt_grid.setContentsMargins(0, 0, 0, 0)
            opt_grid.setHorizontalSpacing(10)
            opt_grid.setVerticalSpacing(3)
            opt_grid.addWidget(self.chk_basic_shaders, 0, 0)
            opt_grid.addWidget(self.chk_basic_toon_blend, 0, 1)
            opt_grid.addWidget(self.chk_basic_bnk, 1, 0)
            opt_grid.setColumnStretch(2, 1)
            more_lay.addLayout(opt_grid)
            d_lay.addWidget(self.basic_more_panel)

            page.addWidget(detail)
            page.setSizes([255, 745, 405])
            page.setStretchFactor(0, 0)
            page.setStretchFactor(1, 3)
            page.setStretchFactor(2, 1)
            return page

        def _resolve_item_visual(self, r: dict) -> dict:
            if self._backend is not None and self._backend.resolve_item_visual is not None:
                return self._backend.resolve_item_visual(r, self.portrait_catalog)
            cat = r.get("cat", "")
            subkind = str(r.get("subkind") or "")
            kind_key = str(r.get("kind_key") or "")
            out = {
                "url": "",
                "accent": CATEGORY_ACCENTS.get(cat, "#8f8f99"),
                "icon_kind": resolve_vector_icon_kind(cat, subkind, kind_key),
                "rank": "",
                "rank_color": "#8f8f99",
                "element": "",
                "element_color": "#8f8f99",
                "specialty": "",
                "base_stats": {},
            }
            if cat == "characters":
                mids = tuple(r.get("family_member_ids") or ())
                meta = self.portrait_catalog.lookup_character(r.get("id", ""), mids)
                if meta:
                    out.update(meta)
                    out["url"] = meta.get("circle_url") or meta.get("portrait_url") or ""
                elif r.get("role") == "proxy":
                    out["accent"] = "#38bdf8"
            elif cat == "weapons" and not r.get("is_folder"):
                wmeta = self.portrait_catalog.lookup_weapon(r.get("id", ""))
                if wmeta:
                    out.update(wmeta)
                    out["url"] = wmeta.get("icon_url") or ""
                elif r.get("category_src") == "characters":
                    base_cid = (r.get("info") or {}).get("base") or r.get("id", "")
                    cmeta = self.portrait_catalog.lookup_character(base_cid)
                    if cmeta:
                        out.update(cmeta)
                        out["url"] = cmeta.get("circle_url") or cmeta.get("portrait_url") or ""
                elif r.get("kind_key") == "accessory":
                    out["accent"] = "#ec4899"
            return out

        def _pixmap_for_visual(self, vis: dict, label: str, size: int) -> tuple[QPixmap, str]:
            _ = label
            url = vis.get("url", "")
            accent = vis.get("accent") or "#f59e0b"
            if url:
                ck = (url, size, accent)
                if ck in self._pix_cache:
                    return self._pix_cache[ck], url
                local_p = self.portrait_store.get_cached_image_path(url)
                if local_p is not None:
                    raw = QPixmap(str(local_p))
                    if not raw.isNull():
                        circ = _make_circle_pixmap(raw, size, ring_color=accent)
                        self._pix_cache[ck] = circ
                        return circ, url
            icon_kind = str(vis.get("icon_kind") or "default")
            fb_k = ("vec", icon_kind, size, accent)
            if fb_k not in self._pix_cache:
                self._pix_cache[fb_k] = render_vector_icon_pixmap(icon_kind, size, accent=accent, badge=True)
            return self._pix_cache[fb_k], url

        def _toggle_basic_more_options(self, expanded: bool):
            if hasattr(self, "basic_more_panel"):
                self.basic_more_panel.setVisible(bool(expanded))
            if hasattr(self, "btn_basic_more"):
                self.btn_basic_more.setText("Less ▴" if expanded else "More ▾")

        def _inspect_blk_sources(self, blocks: list[str]) -> tuple[int, int, int]:
            return inspect_blk_sources(self.game_root, blocks)

        def _icon_for_tree_row(self, vis: dict, row_d: dict, size: int = 26) -> tuple[QIcon, str]:
            if row_d.get("is_folder") and not row_d.get("is_group_container"):
                return QIcon(), ""
            is_exp = self._is_row_exported(row_d)
            pix, url = self._pixmap_for_visual(vis, row_d.get("name", ""), size)
            if is_exp:
                if url:
                    pix = _badge_exported_pixmap(pix)
                else:
                    icon_kind = str(vis.get("icon_kind") or "default")
                    accent = vis.get("accent") or "#f59e0b"
                    bk = ("vec_exp", icon_kind, size, accent)
                    if bk not in self._pix_cache:
                        self._pix_cache[bk] = _badge_exported_pixmap(pix)
                    pix = self._pix_cache[bk]
            return QIcon(pix), url

        def _on_portrait_catalog_ready(self, new_cat):
            self.portrait_catalog = new_cat
            self._pix_cache.clear()

            def _iter_nodes(item: QTreeWidgetItem):
                yield item
                for j in range(item.childCount()):
                    yield from _iter_nodes(item.child(j))

            for i in range(self.basic_tree.topLevelItemCount()):
                top = self.basic_tree.topLevelItem(i)
                for node in _iter_nodes(top):
                    r = node.data(0, Qt.UserRole)
                    if not isinstance(r, dict):
                        continue
                    vis = self._resolve_item_visual(r)
                    icon, url = self._icon_for_tree_row(vis, r, 26)
                    if not icon.isNull():
                        node.setIcon(0, icon)
                    if url:
                        self._url_tree_items.setdefault(url, []).append(node)
                        if self.portrait_store.get_cached_image_path(url) is None:
                            self.portrait_store.fetch_image_async(url, on_ready=self.portrait_sigs.image_ready.emit)
            self._on_basic_item_selected()

        def _on_portrait_image_ready(self, url: str, _path: str):
            for node in self._url_tree_items.get(url, ()):
                try:
                    r = node.data(0, Qt.UserRole)
                    if isinstance(r, dict):
                        vis = self._resolve_item_visual(r)
                        icon, _ = self._icon_for_tree_row(vis, r, 26)
                        if not icon.isNull():
                            node.setIcon(0, icon)
                except RuntimeError:
                    pass
            if self._selected_portrait_url == url:
                self._on_basic_item_selected()

        def _populate_basic_categories(self):
            self.basic_cats.clear()
            if self._backend is not None:
                entries = list(self._backend.get_category_entries())
            else:
                oz_chars = load_oz_character_index()
                char_fams = catalog.build_character_tree(oz_chars, include_bangboo=False) if oz_chars else []
                char_cls = catalog.classify_characters(oz_chars) if oz_chars else {}
                n_char_weapons = sum(
                    1 for info in char_cls.values()
                    if info.get("kind") == "attachment" and "weapon" in info["id"].lower()
                )
                n_chars = len(char_fams) if char_fams else len(self.char_blocks)
                n_bangboo = len(catalog.classify_bangboo(oz_chars)) if oz_chars else 0
                n_monsters = len((self.entities_index.get("monsters") or {}))
                n_npcs = len((self.entities_index.get("npcs") or {}))
                raw_w = self.entities_index.get("weapons") or {}
                raw_p = self.entities_index.get("props") or {}
                wmap = catalog.classify_weapons_props(raw_w, raw_p)
                n_gear = sum(1 for info in wmap.values() if info["kind"] in ("wengine", "char_weapon", "accessory")) + n_char_weapons
                n_props = sum(1 for info in wmap.values() if info["kind"] not in ("wengine", "char_weapon", "accessory"))
                n_spine = len((self.media_index.get("spine") or {}))
                n_sprites = len((self.media_index.get("ui_sprites") or {}))
                n_clean_tex = sum(1 for k in self.texture_sections if catalog.is_texture_section(k))
                n_vfx = len(vfx.find_vfx_prefabs("", limit=200_000))
                pcks = list((self.files_root / "Audio").rglob("*.pck")) if (self.files_root / "Audio").exists() else []
                has_amap = load_wwise_mapper(game_root=self.game_root, auto_build=False) is not None
                audio_lbl = f"Audio & Voices ({len(pcks)} .pck • Mapped)" if has_amap else f"Audio & Voices ({len(pcks)} .pck)"
                n_data = 2 + len((self.media_index.get("data_packs") or {}))
                entries = [
                    (None, "3D MODELS"),
                    ("characters", f"Characters ({n_chars})"),
                    ("bangboo", f"Bangboo ({n_bangboo})"),
                    ("monsters", f"Enemies & Bosses ({n_monsters})"),
                    ("npcs", f"NPCs ({n_npcs})"),
                    ("weapons", f"Weapons & W-Engines ({n_gear})"),
                    ("props", f"Props & World Objects ({n_props})"),
                    (None, "WORLDS & EFFECTS"),
                    ("maps", f"Maps & Stages ({len(self.curated_maps)})"),
                    ("vfx", f"VFX & Particles ({n_vfx})"),
                    (None, "2D & AUDIO"),
                    ("media2d", f"UI & Sprites ({n_sprites + n_clean_tex})"),
                    ("spine", f"Spine 2D Rigs ({n_spine})"),
                    ("audio", audio_lbl),
                    (None, "TEXT & DATA"),
                    ("textmap", "Subtitles & TextMap"),
                    ("fonts", f"Fonts, Shaders & Configs ({n_data})"),
                ]
            hdr_font = QFont(self.basic_cats.font())
            hdr_font.setBold(True)
            hdr_font.setPointSize(9)
            first_real_row = -1
            for key, label in entries:
                it = QListWidgetItem(label)
                it.setData(Qt.UserRole, key)
                if key is None:
                    it.setFlags(Qt.NoItemFlags)
                    it.setFont(hdr_font)
                    it.setForeground(QColor("#7e7e8a"))
                else:
                    ic_kind = resolve_vector_icon_kind(key)
                    ic_acc = CATEGORY_ACCENTS.get(key, "#8f8f99")
                    ck = ("cat_side", ic_kind, 18, ic_acc)
                    if ck not in self._pix_cache:
                        self._pix_cache[ck] = render_vector_icon_pixmap(ic_kind, 18, accent=ic_acc, badge=False)
                    it.setIcon(QIcon(self._pix_cache[ck]))
                    if first_real_row < 0:
                        first_real_row = self.basic_cats.count()
                self.basic_cats.addItem(it)
            if first_real_row >= 0:
                self.basic_cats.setCurrentRow(first_real_row)

        def _ensure_audio_kind_loaded(self, kf: str):
            existing = {(r.get("subkind"), r["id"]) for r in self.basic_all_items}
            if kf == "mapped":
                if self.audio_groups_cache is None:
                    self.audio_groups_cache = scan_audio_groups(self.files_root / "Audio", use_wwise_map=True)
                for grp in self.audio_groups_cache:
                    gid = grp["group_key"]
                    if ("mapped_group", gid) in existing:
                        continue
                    existing.add(("mapped_group", gid))
                    self.basic_all_items.append({
                        "cat": "audio",
                        "subkind": "mapped_group",
                        "kind_key": "mapped",
                        "name": grp["label"],
                        "status": f"{grp['count']} entries • {human_size(grp['total_size'])}",
                        "id": gid,
                        "entries": grp["entries"],
                        "pck_paths": grp["pck_paths"],
                        "count": grp["count"],
                        "bnk_count": grp["bnk_count"],
                    })
            elif kf in ("voices", "music_sfx", "bnk_sfx"):
                amap = load_wwise_mapper(game_root=self.game_root, auto_build=False)
                if kf == "voices" and amap is None:
                    if hasattr(self, "toast_banner"):
                        self.toast_banner.show_toast(
                            "Audio Map (.ozam) not built yet — click 'Build Audio Map' first.",
                            kind="warn",
                        )
                    return
                if self.audio_tracks_cache is None:
                    self.audio_tracks_cache = audio_map.index_local_audio_tracks(self.files_root, amap)
                    self.audio_voices_cache = list(self.audio_tracks_cache.get("voices") or ())
                for v in (self.audio_tracks_cache.get("voices") or ()):
                    row = self._voice_row_dict(v)
                    if ("voice_line", row["id"]) not in existing:
                        existing.add(("voice_line", row["id"]))
                        self.basic_all_items.append(row)
                for m in (self.audio_tracks_cache.get("music_sfx") or ()):
                    row = self._music_sfx_row_dict(m)
                    if ("music_sfx", row["id"]) not in existing:
                        existing.add(("music_sfx", row["id"]))
                        self.basic_all_items.append(row)
                for b in (self.audio_tracks_cache.get("soundbanks") or ()):
                    row = self._bnk_sfx_row_dict(b)
                    if ("bnk_sfx", row["id"]) not in existing:
                        existing.add(("bnk_sfx", row["id"]))
                        self.basic_all_items.append(row)

        def _on_basic_kind_changed(self):
            it = self.basic_cats.currentItem()
            if it and it.data(Qt.UserRole) == "audio":
                kf = str(self.basic_kind_combo.currentData() or "")
                self._ensure_audio_kind_loaded(kf)
            self._filter_basic_items()

        def _on_basic_category_changed(self, row: int):
            it = self.basic_cats.item(row)
            if not it:
                return
            cat = it.data(Qt.UserRole)
            if not cat:
                return
            items: list[dict] = []
            glb_roots = cfg.get_export_search_roots()
            self.basic_kind_combo.blockSignals(True)
            self.basic_kind_combo.clear()

            if self._backend is not None:
                b_items, b_filters = self._backend.load_category_items(str(cat))
                for label, key in b_filters:
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(len(b_filters) > 1)
                self.basic_kind_combo.blockSignals(False)
                self.basic_all_items = b_items
                self._filter_basic_items()
                return

            if cat == "characters":
                for label, key in (
                    ("Playable Agents & Proxies (default)", "playable"),
                    ("Playable Agents", "agent"),
                    ("Proxies (Belle & Wise)", "proxy"),
                    ("Has Skins / Alt Forms", "multi"),
                    ("Companions & Weapons", "companions"),
                    ("Limited / Model only", "limited_model"),
                    ("Needs attention / Empty stubs", "issues"),
                    ("✓ Exported Only", "exported"),
                    ("All Characters", "all"),
                ):
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                oz_chars = load_oz_character_index()
                if oz_chars:
                    families = catalog.build_character_tree(oz_chars, include_bangboo=False)

                    def _build_char_tree_rows(
                        nodes: list[dict],
                        family_display: str,
                        prefer_tree_label: bool = False,
                    ) -> tuple[list[dict], list[str], list[str]]:
                        rows_out: list[dict] = []
                        tokens_out: list[str] = []
                        ids_out: list[str] = []
                        for node in nodes:
                            cid = node["id"]
                            sub_rows, sub_toks, sub_ids = _build_char_tree_rows(
                                node.get("tree_children") or [],
                                family_display,
                                prefer_tree_label=prefer_tree_label,
                            )
                            fallback_lbl = node.get("tree_label") or node["short_label"]
                            cname = fallback_lbl if prefer_tree_label else (self.char_names.get(cid) or fallback_lbl)
                            c_glb = catalog.find_exported_glb(cid, glb_roots) is not None
                            c_st = catalog.char_status_text(node)
                            if sub_rows:
                                c_st = f"{c_st} • {len(sub_rows)} sub"
                            if c_glb:
                                c_st = f"{c_st} • GLB Ready"
                            rec = oz_chars.get(cid) or {}
                            c_blks = [b for b in [rec.get("prefab_blk", ""), *(rec.get("mesh_blks") or [])] if b]
                            node_toks = [cname.lower(), node["display"].lower(), cid.lower(), family_display.lower()]
                            full_nm = catalog.char_full_name(cid)
                            if full_nm:
                                node_toks.append(full_nm.lower())
                            sig_sub = catalog.get_agent_signature_wengine(cid)
                            if sig_sub:
                                node_toks.extend([sig_sub[0].lower(), sig_sub[1].lower()])
                            all_node_toks = node_toks + sub_toks
                            desc_ids = [cid, *sub_ids]
                            rows_out.append({
                                "cat": "characters",
                                "name": cname,
                                "status": c_st,
                                "id": cid,
                                "exported": bool(c_glb),
                                "blocks": c_blks,
                                "kind_key": node["kind"],
                                "role": "agent",
                                "issues": node["issues"],
                                "info": node,
                                "children": sub_rows,
                                "family_member_ids": desc_ids if len(desc_ids) > 1 else [],
                                "search_extra": " ".join(all_node_toks),
                            })
                            tokens_out.extend(all_node_toks)
                            ids_out.extend(desc_ids)
                        return rows_out, tokens_out, ids_out

                    for grp in families:
                        pinfo = grp["primary_info"]
                        pid = grp["primary_id"]
                        is_multi_persona = bool(grp.get("is_multi_persona"))
                        child_rows, child_search_tokens, _ = _build_char_tree_rows(
                            grp.get("tree_children") or [],
                            grp["family_display"],
                            prefer_tree_label=is_multi_persona,
                        )
                        p_blks = [b for b in [oz_chars[pid].get("prefab_blk", ""), *(oz_chars[pid].get("mesh_blks") or [])] if b]
                        child_search_tokens.append(grp["family_display"].lower())
                        for mid in grp["member_ids"]:
                            full_nm = catalog.char_full_name(mid)
                            if full_nm:
                                child_search_tokens.append(full_nm.lower())
                        sig_w = catalog.get_agent_signature_wengine(pid)
                        if sig_w:
                            child_search_tokens.extend([sig_w[0].lower(), sig_w[1].lower()])

                        if is_multi_persona:
                            fam_exp = any(self._tree_row_has_exported(c) for c in child_rows)
                            stat_parts = [f"{len(child_rows)} personas"]
                            if grp["skin_count"]:
                                stat_parts.append(f"{grp['skin_count']} skin{'s' if grp['skin_count'] > 1 else ''}")
                            if grp["attachment_count"]:
                                stat_parts.append(f"{grp['attachment_count']} wpn/part")
                            if fam_exp:
                                stat_parts.append("GLB Ready")
                            items.append({
                                "cat": "characters",
                                "name": grp.get("group_label") or grp["family_display"],
                                "status": " • ".join(stat_parts),
                                "id": pid,
                                "exported": fam_exp,
                                "blocks": p_blks,
                                "is_folder": True,
                                "is_group_container": True,
                                "kind_key": pinfo["kind"],
                                "role": grp["role"],
                                "primary_info": pinfo,
                                "info": pinfo,
                                "group_meta": grp,
                                "issues": grp["issues"],
                                "children": child_rows,
                                "family_member_ids": grp["member_ids"],
                                "search_extra": " ".join(child_search_tokens),
                            })
                        else:
                            p_name = self.char_names.get(pid) or grp["display"]
                            has_glb = catalog.find_exported_glb(pid, glb_roots) is not None
                            stat_parts = [catalog.CHAR_KIND_LABELS.get(pinfo["kind"], pinfo["kind"])]
                            if grp["skin_count"]:
                                stat_parts.append(f"{grp['skin_count']} skin{'s' if grp['skin_count'] > 1 else ''}")
                            if grp["alt_count"]:
                                stat_parts.append(f"{grp['alt_count']} alt")
                            if grp["companion_count"]:
                                stat_parts.append(f"{grp['companion_count']} comp")
                            if grp["attachment_count"]:
                                stat_parts.append(f"{grp['attachment_count']} wpn/part")
                            if pinfo["anim_count"]:
                                stat_parts.append(f"{pinfo['anim_count']} anims")
                            if has_glb:
                                stat_parts.append("GLB Ready")
                            items.append({
                                "cat": "characters",
                                "name": p_name,
                                "status": " • ".join(stat_parts),
                                "id": pid,
                                "exported": bool(has_glb),
                                "blocks": p_blks,
                                "kind_key": pinfo["kind"],
                                "role": grp["role"],
                                "primary_info": pinfo,
                                "info": pinfo,
                                "issues": grp["issues"],
                                "children": child_rows,
                                "family_member_ids": grp["member_ids"],
                                "search_extra": " ".join(child_search_tokens),
                            })
                else:
                    for cid in sorted(self.char_blocks):
                        has_glb = catalog.find_exported_glb(cid, glb_roots) is not None
                        items.append({
                            "cat": "characters",
                            "name": self.char_names.get(cid) or catalog.display_name(cid),
                            "status": f"{len(self.char_blocks[cid])} .blk" + (" • GLB Ready" if has_glb else ""),
                            "id": cid,
                            "exported": bool(has_glb),
                            "blocks": self.char_blocks[cid],
                            "kind_key": "character",
                            "role": "agent",
                            "primary_info": {"kind": "character"},
                            "issues": [],
                            "children": [],
                            "family_member_ids": [cid],
                        })

            elif cat == "bangboo":
                for label, key in (
                    ("Playable / Full Bangboo (default)", "valid"),
                    ("All Bangboo", "all"),
                    ("Needs attention", "issues"),
                    ("✓ Exported Only", "exported"),
                ):
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                oz_chars = load_oz_character_index()
                bmap = catalog.classify_bangboo(oz_chars)
                for bid, info in bmap.items():
                    e = oz_chars.get(bid) or {}
                    blks = [b for b in [e.get("prefab_blk", ""), *(e.get("mesh_blks") or [])] if b]
                    has_glb = catalog.find_exported_glb(bid, glb_roots) is not None
                    st_parts = ["Bangboo", f"{len(blks)} .blk"]
                    if info["anim_count"]:
                        st_parts.append(f"{info['anim_count']} anims")
                    if has_glb:
                        st_parts.append("GLB Ready")
                    items.append({
                        "cat": "bangboo",
                        "name": info["display"],
                        "status": " • ".join(st_parts),
                        "id": bid,
                        "exported": bool(has_glb),
                        "blocks": blks,
                        "kind_key": info["kind"],
                        "issues": info["issues"],
                        "info": info,
                    })

            elif cat == "monsters":
                for label, key in (
                    ("All Monsters & Bosses", "all"),
                    ("Bosses", "boss"),
                    ("Elites", "elite"),
                    ("Regular Enemies", "enemy"),
                    ("Has Animations", "animated"),
                    ("✓ Exported Only", "exported"),
                ):
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                raw_m = self.entities_index.get("monsters") or {}
                cmap = catalog.classify_monsters(raw_m)
                _m_lbl = {"boss": "Boss", "elite": "Elite", "enemy": "Monster"}
                for mid, info in cmap.items():
                    e = raw_m.get(mid) or {}
                    blks = e.get("blocks") or e.get("mesh_blks") or []
                    has_glb = catalog.find_exported_glb(mid, glb_roots) is not None
                    st_parts = [_m_lbl.get(info["kind"], "Monster"), f"{len(blks)} .blk"]
                    if info["anim_count"]:
                        st_parts.append(f"{info['anim_count']} anims")
                    if has_glb:
                        st_parts.append("GLB Ready")
                    items.append({
                        "cat": "monsters",
                        "name": info["display"],
                        "status": " • ".join(st_parts),
                        "id": mid,
                        "exported": bool(has_glb),
                        "blocks": blks,
                        "kind_key": info["kind"],
                        "anim_count": info["anim_count"],
                        "info": info,
                    })

            elif cat == "npcs":
                for label, key in (
                    ("Named NPCs (default)", "named"),
                    ("All NPCs", "all"),
                    ("Bangboo NPCs", "bangboo_npc"),
                    ("Combat / Soldier NPCs", "combat_npc"),
                    ("Interactables & Markers", "object_npc"),
                    ("Numeric / Crowd NPCs", "numeric"),
                    ("Has Animations", "animated"),
                    ("✓ Exported Only", "exported"),
                ):
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                raw_n = self.entities_index.get("npcs") or {}
                cmap = catalog.classify_npcs(raw_n)
                _n_lbl = {
                    "named": "Named NPC",
                    "bangboo_npc": "Bangboo NPC",
                    "combat_npc": "Combat NPC",
                    "object_npc": "Interactable / Marker",
                    "numeric": "Numeric NPC",
                }
                for nid, info in cmap.items():
                    e = raw_n.get(nid) or {}
                    blks = e.get("blocks") or e.get("mesh_blks") or []
                    has_glb = catalog.find_exported_glb(nid, glb_roots) is not None
                    st_parts = [_n_lbl.get(info["kind"], "NPC"), f"{len(blks)} .blk"]
                    if info["anim_count"]:
                        st_parts.append(f"{info['anim_count']} anims")
                    if has_glb:
                        st_parts.append("GLB Ready")
                    items.append({
                        "cat": "npcs",
                        "name": info["display"],
                        "status": " • ".join(st_parts),
                        "id": nid,
                        "exported": bool(has_glb),
                        "blocks": blks,
                        "kind_key": info["kind"],
                        "anim_count": info["anim_count"],
                        "info": info,
                    })

            elif cat in ("weapons", "props"):
                is_weapons = cat == "weapons"
                opts = (
                    (
                        ("All Weapons & W-Engines", "all"),
                        ("W-Engines", "wengine"),
                        ("Character Weapons", "char_weapon"),
                        ("Proxy Accessories (Belle / Wise)", "accessory"),
                        ("✓ Exported Only", "exported"),
                    )
                    if is_weapons
                    else (
                        ("All Props & Objects", "all"),
                        ("Items", "item"),
                        ("Devices & Interactables", "device"),
                        ("Destructibles", "destruction"),
                        ("Game Props", "prop"),
                        ("✓ Exported Only", "exported"),
                    )
                )
                for label, key in opts:
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                raw_w = self.entities_index.get("weapons") or {}
                raw_p = self.entities_index.get("props") or {}
                wmap = catalog.classify_weapons_props(raw_w, raw_p)
                grouped: dict[str, list[dict]] = {}
                for eid, info in wmap.items():
                    is_gear = info["kind"] in ("wengine", "char_weapon", "accessory")
                    if is_weapons != is_gear:
                        continue
                    src_d = raw_w if info["category_src"] == "weapons" else raw_p
                    e = src_d.get(eid) or {}
                    blks = e.get("blocks") or e.get("mesh_blks") or []
                    has_glb = catalog.find_exported_glb(eid, glb_roots) is not None
                    st_parts = [info["group_label"]]
                    if info.get("wengine_owner"):
                        st_parts.append(info["wengine_owner"])
                    st_parts.append(f"{len(blks)} .blk")
                    if has_glb:
                        st_parts.append("GLB Ready")
                    st = " • ".join(st_parts)
                    s_extra = f"{info['group_label'].lower()} {info.get('wengine_name', '').lower()} {info.get('wengine_owner', '').lower()}".strip()
                    grouped.setdefault(info["group_label"], []).append({
                        "cat": cat,
                        "name": info["display"],
                        "status": st,
                        "id": eid,
                        "exported": bool(has_glb),
                        "blocks": blks,
                        "kind_key": info["kind"],
                        "category_src": info["category_src"],
                        "info": info,
                        "search_extra": s_extra,
                    })
                oz_chars = load_oz_character_index() if is_weapons else {}
                if oz_chars:
                    char_cls = catalog.classify_characters(oz_chars)
                    for cid, cinfo in sorted(char_cls.items(), key=lambda kv: kv[1]["display"].lower()):
                        if cinfo.get("kind") != "attachment" or "weapon" not in cid.lower():
                            continue
                        ce = oz_chars.get(cid) or {}
                        cblks = [b for b in [ce.get("prefab_blk", ""), *(ce.get("mesh_blks") or [])] if b]
                        has_glb = catalog.find_exported_glb(cid, glb_roots) is not None
                        owner_lbl = cinfo.get("family_display") or ""
                        st_parts = ["Character Weapon"]
                        if owner_lbl:
                            st_parts.append(owner_lbl)
                        st_parts.append(f"{len(cblks)} .blk")
                        if has_glb:
                            st_parts.append("GLB Ready")
                        base_id = cinfo.get("base") or cid
                        s_extra = f"character weapon {owner_lbl.lower()} {catalog.char_full_name(base_id).lower()} {cid.lower()}".strip()
                        grouped.setdefault("Character Weapons", []).append({
                            "cat": "weapons",
                            "name": cinfo["display"],
                            "status": " • ".join(st_parts),
                            "id": cid,
                            "exported": bool(has_glb),
                            "blocks": cblks,
                            "kind_key": "char_weapon",
                            "category_src": "characters",
                            "info": {
                                **cinfo,
                                "kind": "char_weapon",
                                "group_label": "Character Weapons",
                                "wengine_owner": owner_lbl,
                                "category_src": "characters",
                            },
                            "search_extra": s_extra,
                        })
                for glabel, children in grouped.items():
                    kinds = sorted({c["kind_key"] for c in children})
                    items.append({
                        "cat": cat,
                        "is_folder": True,
                        "name": glabel,
                        "status": f"{len(children)} item(s)",
                        "id": f"group:{glabel}",
                        "blocks": [],
                        "kind_key": kinds[0] if len(kinds) == 1 else "all",
                        "sub_kinds": set(kinds),
                        "children": children,
                        "search_extra": " ".join(f"{c['name'].lower()} {c['id'].lower()} {c.get('search_extra', '')}" for c in children),
                    })

            elif cat == "maps":
                for label, key in (
                    ("Curated maps (default)", "curated"),
                    ("Open areas, hubs & bosses", "top"),
                    ("All stages & maps", "all"),
                    ("Open areas (streaming)", "open"),
                    ("Hubs / city", "hub"),
                    ("Combat stages", "combat"),
                    ("Boss arenas", "boss"),
                    ("Zero Abyss / Complex rooms", "zero"),
                    ("NPC worksites", "npc"),
                    ("VR / training", "vr"),
                    ("Minigames", "minigame"),
                    ("Internal / test", "internal"),
                    ("✓ Exported Only", "exported"),
                ):
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                all_stages = self.stage_blocks or {}
                oz_maps = load_oz_map_index()
                minfo = catalog.classify_maps(oz_maps) if oz_maps else {}
                names = sorted(set(all_stages) | set(self.curated_maps), key=lambda n: (n.lower().replace("_streaming", ""), "_streaming" in n.lower()))
                for st in names:
                    info = minfo.get(st)
                    blks = self.curated_maps.get(st) or all_stages.get(st, [])
                    has_glb = catalog.find_exported_glb(st, glb_roots) is not None
                    if info:
                        status = catalog.map_status_text(info) + f" • {len(blks)} .blk"
                        disp = catalog.map_display_name(st, info)
                        cat_key = info["category"]
                    else:
                        status = f"{len(blks)} .blk"
                        disp, cat_key = st, "hub"
                    if has_glb:
                        status += " • GLB Ready"
                    items.append({
                        "cat": cat, "name": st if disp == st else f"{disp}", "status": status, "id": st,
                        "exported": bool(has_glb), "blocks": blks, "kind_key": cat_key,
                        "issues": (info or {}).get("issues", []),
                        "curated": st in self.curated_maps, "info": info,
                    })

            elif cat == "vfx":
                for label, key in (
                    ("All Effects", "all"),
                    ("Character Combat", "combat"),
                    ("Trails & Slashes", "trail"),
                    ("Scene & Ambient (Loop)", "loop"),
                    ("Story & Event", "story"),
                    ("✓ Exported Only", "exported"),
                ):
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                ready_vfx: set[str] = set()
                for gr in glb_roots:
                    er = vfx.effects_root(gr)
                    if er.is_dir():
                        for m in er.glob("*/vfx_bundle.json"):
                            ready_vfx.add(m.parent.name.lower())
                for rec in vfx.find_vfx_prefabs("", limit=200_000):
                    enm = rec["name"]
                    el = enm.lower()
                    if any(t in el for t in ("_trail", "_slash", "_hit", "_weapon")):
                        kk = "trail"
                    elif "loop" in el or "stage_" in el or "scene_" in el:
                        kk = "loop"
                    elif any(t in el for t in ("_cs_", "mainplot", "quest", "story", "cutscene")):
                        kk = "story"
                    else:
                        kk = "combat"
                    st = Path(rec.get("blk") or "").name or "indexed"
                    vfx_ready = vfx.sanitize_name(enm).lower() in ready_vfx
                    if vfx_ready:
                        st += " • Ready"
                    items.append({
                        "cat": "vfx",
                        "name": enm,
                        "status": st,
                        "id": enm,
                        "exported": vfx_ready,
                        "blocks": [rec["blk"]] if rec.get("blk") else [],
                        "kind_key": kk,
                        "vfx_rec": rec,
                    })

            elif cat == "media2d":
                for label, key in (
                    ("UI Sprites & Clean Textures (default)", "curated2d"),
                    ("UI Sprite Packs", "sprite_pack"),
                    ("Texture2D Sections (clean)", "tex_clean"),
                    ("All Raw Sections (incl. VoiceBlocks / Data)", "tex_all"),
                ):
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                sprite_children: list[dict] = []
                for skey, sinfo in (self.media_index.get("ui_sprites") or {}).items():
                    blks = sinfo.get("blks") or []
                    sprite_children.append({
                        "cat": "media2d",
                        "subkind": "sprite_pack",
                        "kind_key": "sprite_pack",
                        "name": sinfo.get("label", skey),
                        "status": f"{sinfo.get('count', 0):,} sprites • {len(blks)} .blk",
                        "id": skey,
                        "blocks": blks,
                        "samples": sinfo.get("samples") or [],
                        "search_extra": f"ui sprite pack {skey.lower()}",
                    })
                if sprite_children:
                    items.append({
                        "cat": "media2d",
                        "is_folder": True,
                        "subkind": "sprite_pack",
                        "name": "UI Sprite Packs",
                        "status": f"{len(sprite_children)} item(s)",
                        "id": "group:ui_sprites",
                        "blocks": [],
                        "kind_key": "sprite_pack",
                        "sub_kinds": {"sprite_pack"},
                        "children": sprite_children,
                        "search_extra": " ".join(f"{c['name'].lower()} {c['id'].lower()}" for c in sprite_children),
                    })

                tex_children: list[dict] = []
                for sec, info in sorted(self.texture_sections.items()):
                    blks = info.get("blocks", [])
                    is_clean = catalog.is_texture_section(sec)
                    tex_children.append({
                        "cat": "media2d",
                        "subkind": "texture_section",
                        "kind_key": "tex_clean" if is_clean else "tex_noise",
                        "name": sec,
                        "status": f"{len(blks)} .blk",
                        "id": sec,
                        "blocks": blks,
                        "samples": info.get("samples", []),
                        "search_extra": f"texture section {sec.lower()}",
                    })
                if tex_children:
                    tex_sub_kinds = {c["kind_key"] for c in tex_children}
                    items.append({
                        "cat": "media2d",
                        "is_folder": True,
                        "subkind": "texture_section",
                        "name": "Texture2D Sections",
                        "status": f"{len(tex_children)} item(s)",
                        "id": "group:texture_sections",
                        "blocks": [],
                        "kind_key": "tex_clean" if "tex_clean" in tex_sub_kinds else "tex_noise",
                        "sub_kinds": tex_sub_kinds,
                        "children": tex_children,
                        "search_extra": " ".join(f"{c['name'].lower()} {c['id'].lower()}" for c in tex_children),
                    })

            elif cat == "spine":
                for rkey, rinfo in sorted((self.media_index.get("spine") or {}).items(), key=lambda kv: kv[0].lower()):
                    blks = rinfo.get("blks") or []
                    n_sk = len(rinfo.get("skel_names") or [])
                    n_at = len(rinfo.get("atlas_names") or [])
                    items.append({
                        "cat": "spine",
                        "subkind": "spine",
                        "kind_key": "spine",
                        "name": rinfo.get("name", rkey),
                        "status": f"{n_sk} skel / {n_at} atlas • {len(blks)} .blk",
                        "id": rkey,
                        "blocks": blks,
                        "samples": [*(rinfo.get("skel_names") or []), *(rinfo.get("atlas_names") or [])],
                        "search_extra": f"spine 2d {rkey.lower()}",
                    })

            elif cat == "textmap":
                items.append({
                    "cat": "textmap",
                    "subkind": "textmap_browser",
                    "mode": "all",
                    "name": "Interactive Subtitles & TextMap Browser",
                    "status": "Search, filter & export .srt / .json",
                    "id": "textmap_browser",
                    "blocks": [],
                    "search_extra": "subtitles dialogue textmap srt json search",
                })
                items.append({
                    "cat": "textmap",
                    "subkind": "textmap_browser",
                    "mode": "subtitles",
                    "name": "Cutscene & Dialogue Subtitles",
                    "status": "Opens Subtitle Filter (export .srt)",
                    "id": "textmap_subtitles",
                    "blocks": [],
                    "search_extra": "cutscene story avg subtitles dialogue srt",
                })
                for dk, dp in (self.media_index.get("data_packs") or {}).items():
                    lbl = str(dp.get("label", dk))
                    if "textmap" not in dk.lower() and "subtitle" not in lbl.lower() and "textmap" not in lbl.lower():
                        continue
                    blks = dp.get("blks") or []
                    items.append({
                        "cat": "textmap",
                        "subkind": "data_pack",
                        "pack_key": dk,
                        "name": lbl,
                        "status": f"{dp.get('count', 0):,} assets • {len(blks)} .blk",
                        "id": dk,
                        "blocks": blks,
                        "samples": dp.get("samples") or [],
                        "search_extra": f"textmap subtitle {dk.lower()} {lbl.lower()}",
                    })

            elif cat == "audio":
                has_amap = load_wwise_mapper(game_root=self.game_root, auto_build=False) is not None
                combo_opts = (
                    (
                        ("Mapped Audio Groups (default)", "mapped"),
                        ("Voice Lines (Multi-Language)", "voices"),
                        ("Music & Direct SFX (.wem)", "music_sfx"),
                        ("SoundBank SFX (.bnk)", "bnk_sfx"),
                        ("Raw Archives (.pck)", "pck"),
                    )
                    if has_amap
                    else (
                        ("Raw Archives (.pck)", "pck"),
                        ("Music & Direct SFX (.wem)", "music_sfx"),
                        ("SoundBank SFX (.bnk)", "bnk_sfx"),
                        ("Mapped Audio Groups (Audio Map)", "mapped"),
                        ("Voice Lines (Audio Map)", "voices"),
                    )
                )
                for label, key in combo_opts:
                    self.basic_kind_combo.addItem(label, key)
                self.basic_kind_combo.setVisible(True)
                audio_root = self.files_root / "Audio"
                if audio_root.exists():
                    for pck in sorted(audio_root.rglob("*.pck")):
                        rel = str(pck.relative_to(audio_root))
                        items.append({
                            "cat": cat,
                            "subkind": "pck",
                            "kind_key": "pck",
                            "name": pck.name,
                            "status": human_size(pck.stat().st_size),
                            "id": rel,
                            "path": str(pck),
                        })
                if has_amap and self.audio_groups_cache is None:
                    self.audio_groups_cache = scan_audio_groups(audio_root, use_wwise_map=True)
                if self.audio_groups_cache:
                    for grp in self.audio_groups_cache:
                        items.append({
                            "cat": "audio",
                            "subkind": "mapped_group",
                            "kind_key": "mapped",
                            "name": grp["label"],
                            "status": f"{grp['count']} entries • {human_size(grp['total_size'])}",
                            "id": grp["group_key"],
                            "entries": grp["entries"],
                            "pck_paths": grp["pck_paths"],
                            "count": grp["count"],
                            "bnk_count": grp["bnk_count"],
                        })
                if self.audio_tracks_cache:
                    for v in (self.audio_tracks_cache.get("voices") or ()):
                        items.append(self._voice_row_dict(v))
                    for m in (self.audio_tracks_cache.get("music_sfx") or ()):
                        items.append(self._music_sfx_row_dict(m))
                    for b in (self.audio_tracks_cache.get("soundbanks") or ()):
                        items.append(self._bnk_sfx_row_dict(b))
                elif self.audio_voices_cache:
                    for v in self.audio_voices_cache:
                        items.append(self._voice_row_dict(v))

            elif cat == "fonts":
                font_blks = []
                f_idx = cfg.CACHE_DIR / "asset_map" / "fonts_index_auto.json"
                if f_idx.is_file():
                    try:
                        font_blks = json.loads(f_idx.read_text(encoding="utf-8", errors="ignore")).get("blocks") or []
                    except Exception:
                        font_blks = []
                items.append({
                    "cat": "fonts",
                    "subkind": "fonts_all",
                    "name": "All Game Fonts (TTF / OTF)",
                    "status": f"{len(font_blks)} indexed .blk" if font_blks else "AnimeStudio CLI",
                    "id": "fonts_all",
                    "blocks": font_blks,
                })
                shader_blks = []
                s_idx = cfg.CACHE_DIR / "asset_map" / "shaders_index_auto.json"
                if s_idx.is_file():
                    try:
                        shader_blks = json.loads(s_idx.read_text(encoding="utf-8", errors="ignore")).get("blocks") or []
                    except Exception:
                        shader_blks = []
                items.append({
                    "cat": "fonts",
                    "subkind": "shaders_all",
                    "name": "In-Game Shaders (.shader)",
                    "status": f"{len(shader_blks)} indexed .blk" if shader_blks else "AnimeStudio CLI",
                    "id": "shaders_all",
                    "blocks": shader_blks,
                })
                for dk, dp in (self.media_index.get("data_packs") or {}).items():
                    blks = dp.get("blks") or []
                    items.append({
                        "cat": "fonts",
                        "subkind": "data_pack",
                        "pack_key": dk,
                        "name": dp.get("label", dk),
                        "status": f"{dp.get('count', 0):,} assets • {len(blks)} .blk",
                        "id": dk,
                        "blocks": blks,
                        "samples": dp.get("samples") or [],
                    })

            if cat in ("fonts", "spine", "textmap"):
                self.basic_kind_combo.setVisible(False)
            self.basic_kind_combo.setCurrentIndex(0)
            self.basic_kind_combo.blockSignals(False)
            self.basic_all_items = items
            self._filter_basic_items()

        def _filter_basic_items(self):
            q = self.basic_search.text().strip().lower()
            kf = self.basic_kind_combo.currentData() if self.basic_kind_combo.isVisible() else "all"
            fav_only = hasattr(self, "btn_basic_fav_only") and self.btn_basic_fav_only.isChecked()

            def _row_matches_q(row_d: dict, include_extra: bool = True) -> bool:
                if not q:
                    return True
                if (
                    q in row_d["name"].lower()
                    or q in row_d["id"].lower()
                    or q in row_d["status"].lower()
                ):
                    return True
                return include_extra and (q in row_d.get("search_extra", ""))

            def _row_tree_matches_q(row_d: dict) -> bool:
                if _row_matches_q(row_d, include_extra=True):
                    return True
                return any(_row_tree_matches_q(c) for c in row_d.get("children", ()))

            def _has_kind_recursive(row_d: dict, match_fn) -> bool:
                if match_fn(row_d):
                    return True
                return any(_has_kind_recursive(c, match_fn) for c in row_d.get("children", ()))

            def _row_tree_has_fav(row_d: dict) -> bool:
                if self._is_row_favorite(row_d):
                    return True
                return any(_row_tree_has_fav(c) for c in row_d.get("children", ()))

            def _kind_ok(r: dict) -> bool:
                if kf in (None, "all"):
                    return True
                if kf == "curated":
                    return bool(r.get("curated", True))
                if kf == "top":
                    return bool(r.get("curated", True)) and r.get("kind_key") in catalog.MAP_TOP_CATEGORIES
                if kf == "playable":
                    return (r.get("primary_info") or {}).get("kind", r.get("kind_key")) != "stub"
                if kf == "agent":
                    return r.get("role") == "agent" and r.get("kind_key") in ("character", "limited", "model")
                if kf == "proxy":
                    return r.get("role") == "proxy"
                if kf == "multi":
                    return bool(r.get("children"))
                if kf == "companions":
                    return _has_kind_recursive(r, lambda n: (n.get("info") or {}).get("kind") in ("companion", "attachment"))
                if kf == "limited_model":
                    return _has_kind_recursive(r, lambda n: (n.get("info") or n).get("kind_key", (n.get("info") or {}).get("kind")) in ("limited", "model"))
                if kf == "issues":
                    return bool(r.get("issues"))
                if kf == "exported":
                    return self._tree_row_has_exported(r)
                if kf == "valid":
                    return r.get("kind_key") == "bangboo"
                if kf == "animated":
                    return int(r.get("anim_count") or 0) > 0
                if kf == "gear":
                    return bool(r.get("sub_kinds", {r.get("kind_key")}) & {"wengine", "char_weapon", "accessory"})
                if kf == "curated2d":
                    return bool(r.get("sub_kinds", {r.get("kind_key")}) & {"sprite_pack", "spine", "tex_clean"})
                if kf == "tex_all":
                    return bool(r.get("sub_kinds", {r.get("kind_key")}) & {"tex_clean", "tex_noise"})
                if "sub_kinds" in r:
                    return kf in r["sub_kinds"]
                return r.get("kind_key") == kf

            def _visible_children(parent_r: dict) -> tuple[list[dict], bool]:
                ch_list = parent_r.get("children") or []
                if not ch_list:
                    return [], False
                if kf == "companions":
                    ch_list = [
                        c for c in ch_list
                        if _has_kind_recursive(c, lambda n: (n.get("info") or {}).get("kind") in ("companion", "attachment"))
                    ]
                elif kf == "issues":
                    ch_list = [c for c in ch_list if c.get("issues") or any(sc.get("issues") for sc in c.get("children", ()))]
                elif kf == "curated":
                    ch_list = [c for c in ch_list if bool(c.get("curated", True))]
                elif kf == "exported":
                    ch_list = [c for c in ch_list if self._tree_row_has_exported(c)]
                elif kf == "limited_model":
                    ch_list = [
                        c for c in ch_list
                        if _has_kind_recursive(c, lambda n: (n.get("info") or {}).get("kind") in ("limited", "model"))
                    ]
                elif kf == "curated2d":
                    ch_list = [c for c in ch_list if c.get("kind_key") in ("sprite_pack", "spine", "tex_clean")]
                elif kf == "tex_all":
                    ch_list = [c for c in ch_list if c.get("kind_key") in ("tex_clean", "tex_noise")]
                elif parent_r.get("is_folder") and not parent_r.get("is_group_container") and kf not in (None, "all", "gear", "curated2d", "tex_all"):
                    if parent_r.get("kind_key") != kf:
                        ch_list = [c for c in ch_list if c.get("kind_key") == kf or kf in (c.get("sub_kinds") or ())]
                if fav_only:
                    ch_list = [c for c in ch_list if _row_tree_has_fav(c)]
                auto_expand = (
                    (bool(parent_r.get("is_folder")) and not parent_r.get("is_group_container"))
                    and (
                        fav_only
                        or len(ch_list) <= 45
                        or kf in ("sprite_pack", "wengine", "char_weapon", "accessory", "item", "device", "destruction", "prop")
                    )
                )
                if not q:
                    return ch_list, auto_expand
                matched = [c for c in ch_list if _row_tree_matches_q(c)]
                if matched:
                    return matched, True
                if _row_matches_q(parent_r, include_extra=False):
                    return ch_list, bool(parent_r.get("is_folder"))
                return ch_list, bool(parent_r.get("is_folder"))

            self._url_tree_items = {}
            self.basic_tree.clear()
            fetch_budget = 110
            first_item: QTreeWidgetItem | None = None
            to_expand: list[QTreeWidgetItem] = []

            def _apply_node_icon(node: QTreeWidgetItem, row_d: dict):
                nonlocal fetch_budget
                vis = self._resolve_item_visual(row_d)
                icon, url = self._icon_for_tree_row(vis, row_d, 26)
                if not icon.isNull():
                    node.setIcon(0, icon)
                if url:
                    self._url_tree_items.setdefault(url, []).append(node)
                    if fetch_budget > 0 and self.portrait_store.get_cached_image_path(url) is None:
                        fetch_budget -= 1
                        self.portrait_store.fetch_image_async(url, on_ready=self.portrait_sigs.image_ready.emit)

            def _build_tree_node(row_d: dict) -> QTreeWidgetItem:
                title0 = self._format_tree_row_label(row_d)
                node = QTreeWidgetItem([title0, row_d["status"], row_d["id"]])
                node.setData(0, Qt.UserRole, row_d)
                if self._is_row_exported(row_d):
                    node.setForeground(1, QColor("#86efac"))
                    node.setToolTip(0, "Already exported — click or double-click to open or overwrite")
                _apply_node_icon(node, row_d)
                vis_children, expand_node = _visible_children(row_d)
                for c in vis_children:
                    node.addChild(_build_tree_node(c))
                if expand_node and vis_children:
                    to_expand.append(node)
                return node

            shown_count = 0
            truncated_kind = ""
            for r in self.basic_all_items:
                if not _kind_ok(r):
                    continue
                if fav_only and not _row_tree_has_fav(r):
                    continue
                if q and not _row_tree_matches_q(r):
                    continue
                if r.get("cat") == "vfx" and shown_count >= 500:
                    truncated_kind = "vfx"
                    continue
                if r.get("subkind") in ("voice_line", "music_sfx", "bnk_sfx") and shown_count >= 500:
                    truncated_kind = str(r.get("subkind"))
                    continue
                top = _build_tree_node(r)
                self.basic_tree.addTopLevelItem(top)
                shown_count += 1
                if first_item is None:
                    first_item = top
            if truncated_kind:
                _trunc_msgs = {
                    "voice_line": "Showing first 500 voice lines — type in Search to filter all voice clips",
                    "music_sfx": "Showing first 500 music/SFX clips — type in Search to filter all .wem tracks",
                    "bnk_sfx": "Showing first 500 SoundBanks — type in Search to filter all .bnk banks",
                }
                hint_row = {
                    "cat": "audio" if truncated_kind in _trunc_msgs else "vfx",
                    "is_folder": True,
                    "name": _trunc_msgs.get(
                        truncated_kind,
                        "Showing first 500 matches — type in Search to filter all 70k+ VFX",
                    ),
                    "status": f"500 / {len(self.basic_all_items):,}",
                    "id": "",
                    "blocks": [],
                }
                hint_node = QTreeWidgetItem([hint_row["name"], hint_row["status"], ""])
                hint_node.setData(0, Qt.UserRole, hint_row)
                self.basic_tree.addTopLevelItem(hint_node)
            for exp_node in to_expand:
                exp_node.setExpanded(True)
            if first_item is not None:
                self.basic_tree.setCurrentItem(first_item)
            if hasattr(self, "basic_count_lbl"):
                self.basic_count_lbl.setText(f"{shown_count:,} / {len(self.basic_all_items):,}")
            if hasattr(self, "btn_basic_reset"):
                has_flt = bool(q) or fav_only or (self.basic_kind_combo.isVisible() and self.basic_kind_combo.currentIndex() > 0)
                self.btn_basic_reset.setVisible(has_flt)
            self._on_basic_item_selected()

        def _reset_basic_filters(self):
            changed_fav = False
            if hasattr(self, "btn_basic_fav_only") and self.btn_basic_fav_only.isChecked():
                self.btn_basic_fav_only.blockSignals(True)
                self.btn_basic_fav_only.setChecked(False)
                self.btn_basic_fav_only.blockSignals(False)
                changed_fav = True
            had_q = bool(self.basic_search.text())
            had_idx = self.basic_kind_combo.isVisible() and self.basic_kind_combo.currentIndex() > 0
            self.basic_search.clear()
            if had_idx and self.basic_kind_combo.count() > 0:
                self.basic_kind_combo.setCurrentIndex(0)
            if changed_fav and not had_q and not had_idx:
                self._filter_basic_items()

        def _selected_basic_item(self) -> dict | None:
            it = self.basic_tree.currentItem()
            return it.data(0, Qt.UserRole) if it else None

        def _selected_basic_items(self) -> list[dict]:
            out: list[dict] = []
            seen_ids: set[tuple[str, str]] = set()
            for it in self.basic_tree.selectedItems():
                r = it.data(0, Qt.UserRole)
                if not isinstance(r, dict) or r.get("is_folder"):
                    continue
                k = (str(r.get("cat") or ""), str(r.get("id") or ""))
                if k not in seen_ids:
                    seen_ids.add(k)
                    out.append(r)
            return out

        def _set_hero_badges(self, badges: list[tuple[str, str, str]]):
            shown = list(badges[:len(self.basic_badge_labels)])
            for idx, lbl in enumerate(self.basic_badge_labels):
                if idx < len(shown):
                    text, bg, fg = shown[idx]
                    lbl.setText(str(text))
                    lbl.setStyleSheet(
                        f"background-color: {bg}; color: {fg}; border: 1px solid {fg}; "
                        "border-radius: 0px; padding: 2px 6px; font-size: 9px; font-weight: 800; "
                        "font-family: 'JetBrains Mono', Consolas, monospace; letter-spacing: 0.4px;"
                    )
                    lbl.setVisible(True)
                else:
                    lbl.setVisible(False)

        def _set_stat_cards(self, cards_data: list[tuple[str, str]]):
            padded = list(cards_data[:4])
            while len(padded) < 4:
                padded.append(("—", "—"))
            for (frame, k_lbl, v_lbl), (title, val) in zip(self.stat_cards, padded):
                k_lbl.setText(str(title).upper())
                v_lbl.setText(str(val))
                frame.setToolTip(f"{title}: {val}")

        def _on_basic_item_selected(self):
            sel_items = self._selected_basic_items()
            if len(sel_items) > 1:
                self._selected_portrait_url = ""
                mk = ("vec", "multi", 70, "#f59e0b")
                if mk not in self._pix_cache:
                    self._pix_cache[mk] = render_vector_icon_pixmap("multi", 70, "#f59e0b", badge=True)
                self.basic_avatar_lbl.setPixmap(self._pix_cache[mk])
                self.basic_hero.set_accent_color("#f5d800")
                self.basic_hero.set_border_color("#f5d800")
                self.basic_hero.set_selected(True)
                self.basic_title.setText(f"{len(sel_items)} items selected")
                cats = sorted({str(x.get("cat") or "").upper() for x in sel_items})
                self.basic_subtitle.setText("  •  ".join(cats))
                self._set_hero_badges([(f"{len(sel_items)} Selected", "#231b0b", "#f59e0b")])
                self._set_stat_cards([
                    ("Queued Batch", f"{len(sel_items)} items"),
                    ("Categories", ", ".join(cats)),
                    ("Destination", cfg.get_default_export_dir().name or str(cfg.get_default_export_dir())),
                    ("Order", "Sequential FIFO"),
                ])
                li = "".join(f"<li><b>{_esc(x.get('name'))}</b> <span style='color:#7e7e8a;'>({_esc(x.get('id'))})</span></li>" for x in sel_items[:25])
                more = f"<div style='color:#7e7e8a;margin-top:4px;'>... and {len(sel_items) - 25} more</div>" if len(sel_items) > 25 else ""
                self.basic_info.setHtml(
                    "<div style='color:#c9c9d2;font-size:12px;'>"
                    "<p>Click <b>Queue Selected</b> to append all selected items sequentially to the background export queue.</p>"
                    f"<ul style='margin:4px 0 0 16px;padding:0;'>{li}</ul>{more}</div>"
                )
                has_3d = any(x.get("cat") in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps") for x in sel_items)
                has_char_ent = any(x.get("cat") in ("characters", "bangboo", "monsters", "npcs", "weapons", "props") for x in sel_items)
                has_audio = any(x.get("cat") == "audio" for x in sel_items)
                has_audio_bnk = any(x.get("cat") == "audio" and x.get("subkind") not in ("voice_line", "music_sfx") for x in sel_items)
                self.btn_basic_inspect.setEnabled(False)
                self.btn_basic_view3d.setVisible(False)
                self.btn_basic_export1.setEnabled(True)
                self.btn_basic_export1.setText(f"Queue Selected ({len(sel_items)})")
                self.btn_basic_export_to.setEnabled(True)
                self.btn_basic_export2.setVisible(False)
                self.btn_basic_export_group.setVisible(False)
                self.btn_basic_export_fx.setVisible(False)
                self.btn_basic_audio_map.setVisible(has_audio)
                self.chk_basic_shaders.setVisible(has_3d)
                self.chk_basic_toon_blend.setVisible(has_char_ent)
                self.chk_basic_bnk.setVisible(has_audio_bnk)
                self.btn_basic_more.setEnabled(True)
                self.basic_more_panel.setVisible(self.btn_basic_more.isChecked())
                self._update_fav_button(None)
                if hasattr(self, "sprite_gallery"):
                    self.sprite_gallery.set_item(None)
                if hasattr(self, "audio_preview_frame"):
                    self.audio_preview_frame.setVisible(False)
                self._active_voice_id = ""
                self._stop_audio_preview()
                return

            r = self._selected_basic_item()
            if not r:
                self._selected_portrait_url = ""
                dk = ("vec", "default", 70, "#5e5e68")
                if dk not in self._pix_cache:
                    self._pix_cache[dk] = render_vector_icon_pixmap("default", 70, "#5e5e68", badge=True)
                self.basic_avatar_lbl.setPixmap(self._pix_cache[dk])
                self.basic_hero.set_accent_color("#3f3f48")
                self.basic_hero.set_border_color("#292930")
                self.basic_hero.set_selected(False)
                self.basic_title.setText("Select an item to inspect")
                self.basic_subtitle.setText("")
                self._set_hero_badges([])
                self._set_stat_cards([])
                self.basic_info.setHtml("<p style='color:#7e7e8a;'>Choose an entry on the left to inspect metadata, export status, and files.</p>")
                self.btn_basic_inspect.setEnabled(False)
                self.btn_basic_view3d.setVisible(False)
                self.btn_basic_export1.setEnabled(False)
                self.btn_basic_export_to.setEnabled(False)
                self.btn_basic_export2.setVisible(False)
                self.btn_basic_export_group.setVisible(False)
                self.btn_basic_export_fx.setVisible(False)
                self.btn_basic_audio_map.setVisible(False)
                self.chk_basic_shaders.setVisible(False)
                self.chk_basic_toon_blend.setVisible(False)
                self.chk_basic_bnk.setVisible(False)
                self.btn_basic_more.setEnabled(False)
                self.btn_basic_more.blockSignals(True)
                self.btn_basic_more.setChecked(False)
                self.btn_basic_more.setText("More ▾")
                self.btn_basic_more.blockSignals(False)
                self.basic_more_panel.setVisible(False)
                self._update_fav_button(None)
                if hasattr(self, "sprite_gallery"):
                    self.sprite_gallery.set_item(None)
                if hasattr(self, "audio_preview_frame"):
                    self.audio_preview_frame.setVisible(False)
                self._active_voice_id = ""
                self._stop_audio_preview()
                return

            if self._backend is not None and self._backend.describe_selected_item is not None:
                vis = self._resolve_item_visual(r)
                hero_pix, hero_url = self._pixmap_for_visual(vis, r.get("name", ""), 70)
                if self._is_row_exported(r):
                    hero_pix = _badge_exported_pixmap(hero_pix)
                self.basic_avatar_lbl.setPixmap(hero_pix)
                self._selected_portrait_url = hero_url
                if hero_url and self.portrait_store is not None and self.portrait_store.get_cached_image_path(hero_url) is None:
                    self.portrait_store.fetch_image_async(hero_url, on_ready=self.portrait_sigs.image_ready.emit)
                accent = vis.get("accent") or "#f5d800"
                self.basic_hero.set_accent_color(accent)
                self.basic_hero.set_border_color("#292930")
                self.basic_hero.set_selected(True)
                desc = self._backend.describe_selected_item(r, self)
                self.basic_title.setText(str(desc.get("title") or r.get("name") or ""))
                self.basic_subtitle.setText(str(desc.get("subtitle") or r.get("id") or ""))
                self._set_hero_badges(list(desc.get("badges") or ()))
                self._set_stat_cards(list(desc.get("stats") or ()))
                self.basic_info.setHtml(str(desc.get("html") or ""))
                is_folder = bool(r.get("is_folder") and not r.get("is_group_container"))
                can_exp = bool(desc.get("can_export", not is_folder))
                can_3d = bool(desc.get("can_3d", self._backend.can_view_in_3d(r)))
                can_sec = bool(desc.get("can_secondary", False))
                can_insp = bool(desc.get("can_inspect", bool(r.get("blocks") or r.get("path"))))
                self.btn_basic_export1.setText(str(desc.get("primary_label") or "QUEUE EXPORT"))
                self.btn_basic_export1.setEnabled(can_exp)
                self.btn_basic_export_to.setEnabled(can_exp)
                self.btn_basic_view3d.setVisible(can_3d)
                self.btn_basic_view3d.setEnabled(can_3d)
                self.btn_basic_export2.setText(str(desc.get("secondary_label") or self._backend.secondary_button_label))
                self.btn_basic_export2.setVisible(can_sec)
                self.btn_basic_export2.setEnabled(can_sec)
                self.btn_basic_export_group.setVisible(False)
                self.btn_basic_export_fx.setVisible(False)
                self.btn_basic_audio_map.setVisible(False)
                self.chk_basic_shaders.setVisible(bool(desc.get("show_shaders", can_3d)))
                self.chk_basic_toon_blend.setVisible(bool(self._backend.supports_blender_toon and can_3d))
                self.chk_basic_bnk.setVisible(bool(desc.get("show_bnk", r.get("cat") == "audio")))
                self.btn_basic_inspect.setEnabled(can_insp)
                self.btn_basic_more.setEnabled(can_exp or can_insp or can_sec)
                self.basic_more_panel.setVisible(self.btn_basic_more.isEnabled() and self.btn_basic_more.isChecked())
                self._update_fav_button(r)
                if hasattr(self, "sprite_gallery"):
                    self.sprite_gallery.set_item(None)
                if hasattr(self, "audio_preview_frame"):
                    self.audio_preview_frame.setVisible(False)
                self._active_voice_id = ""
                self._stop_audio_preview()
                return

            cat = r["cat"]
            is_folder = bool(r.get("is_folder"))
            is_group_ctr = bool(r.get("is_group_container"))
            can_inspect = (not is_folder) and (
                bool(r.get("blocks")) or bool(r.get("path")) or bool(r.get("pck_paths")) or cat in ("fonts", "spine", "textmap")
            )
            self.btn_basic_inspect.setEnabled(can_inspect)
            self.btn_basic_view3d.setVisible((not is_folder) and cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps", "vfx"))
            self.btn_basic_view3d.setText("Preview in 3D Viewer" if cat == "vfx" else "3D Viewer")
            self.btn_basic_export1.setEnabled(not is_folder)
            self.btn_basic_export_to.setEnabled((not is_folder) and r.get("subkind") != "textmap_browser")
            self.btn_basic_export2.setVisible((not is_folder) and cat in ("characters", "bangboo", "monsters", "npcs", "maps"))
            mem_ids = r.get("family_member_ids") or []
            self.btn_basic_export_group.setVisible(cat == "characters" and len(mem_ids) > 1)
            self.btn_basic_export_fx.setVisible((not is_folder) and cat in ("characters", "maps"))
            self.btn_basic_audio_map.setVisible(cat == "audio")
            self.chk_basic_shaders.setVisible(cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps") and (not is_folder or is_group_ctr))
            self.chk_basic_toon_blend.setVisible(cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props") and (not is_folder or is_group_ctr))
            self.chk_basic_bnk.setVisible(cat == "audio" and r.get("subkind") not in ("voice_line", "music_sfx"))
            self._update_fav_button(r)
            has_more = (not is_folder) or is_group_ctr or can_inspect or self.btn_basic_fav.isEnabled()
            self.btn_basic_more.setEnabled(has_more)
            self.basic_more_panel.setVisible(has_more and self.btn_basic_more.isChecked())
            if hasattr(self, "sprite_gallery"):
                self.sprite_gallery.set_item(r if (not is_folder and cat in ("media2d", "spine") and r.get("blocks")) else None)
            if not (cat == "audio" and r.get("subkind") in ("voice_line", "music_sfx", "bnk_sfx")):
                if hasattr(self, "audio_preview_frame"):
                    self.audio_preview_frame.setVisible(False)
                self._active_voice_id = ""
                self._stop_audio_preview()

            vis = self._resolve_item_visual(r)
            accent = vis.get("accent") or "#f59e0b"
            c_acc = QColor(accent)
            border_hex = c_acc.name() if c_acc.isValid() else "#3f3f48"
            self.basic_hero.set_accent_color(border_hex)
            self.basic_hero.set_border_color("#292930")
            self.basic_hero.set_selected(False)
            av_pix, p_url = self._pixmap_for_visual(vis, r["name"], 70)
            self._selected_portrait_url = p_url
            if p_url and self.portrait_store.get_cached_image_path(p_url) is None:
                self.portrait_store.fetch_image_async(p_url, on_ready=self.portrait_sigs.image_ready.emit)
            self.basic_avatar_lbl.setPixmap(av_pix)

            self.basic_title.setText(r["name"])
            self.basic_subtitle.setText(
                f"CHARACTER FAMILY  •  {len(mem_ids)} models" if is_group_ctr else f"{cat.upper()}  •  {r['id']}"
            )

            info = r.get("info")
            badges: list[tuple[str, str, str]] = []
            if vis.get("rank"):
                r_col = vis.get("rank_color") or "#f59e0b"
                badges.append((f"{vis['rank']}-Rank", "#231b0b" if vis["rank"] == "S" else "#1e1a28", r_col))
            if vis.get("element"):
                e_col = vis.get("element_color") or "#38bdf8"
                badges.append((vis["element"], "#1c1c20", e_col))
            if vis.get("specialty"):
                badges.append((vis["specialty"], "#1c1c20", "#c9c9d2"))
            if cat == "characters" and info and len(badges) < 3:
                k_lbl = catalog.CHAR_KIND_LABELS.get(info["kind"], info["kind"])
                if k_lbl.lower() not in {b[0].lower() for b in badges}:
                    badges.append((k_lbl, "#1c1c20", "#ecece8"))
            elif cat == "maps" and info:
                badges.append((catalog.MAP_CATEGORY_LABELS.get(info["category"], info["category"]), "#1a1a1f", "#d4d4dc"))
            elif cat in ("bangboo", "monsters", "npcs", "weapons", "props") and info and not vis.get("specialty"):
                kind_lbl = {
                    "wengine": "W-Engine",
                    "accessory": "Accessory",
                    "destruction": "Destructible",
                }.get(str(info.get("kind") or cat).lower(), str(info.get("kind") or cat).title())
                badges.append((kind_lbl, "#1c1c20", "#c9c9d2"))
            elif cat == "vfx":
                badges.append((str(r.get("kind_key") or "VFX").title(), "#1e1a28", "#c084fc"))
            elif cat in ("media2d", "spine", "audio", "textmap", "fonts"):
                badges.append((str(r.get("subkind") or cat).replace("_", " ").title(), "#1c1c20", "#c9c9d2"))
            self._set_hero_badges(badges)

            blocks = r.get("blocks") or []
            req_chk_blks: list[str] = []
            if cat in ("characters", "bangboo") and not is_folder:
                oz_rec = load_oz_character_index().get(r["id"])
                if isinstance(oz_rec, dict):
                    req_chk_blks = collect_entry_required_blks(oz_rec, include_anims=True, include_deps=True)
            elif cat in ("monsters", "npcs", "weapons", "props") and not is_folder:
                src_k = r.get("category_src") if cat in ("weapons", "props") else cat
                if src_k == "characters":
                    oz_rec = load_oz_character_index().get(r["id"])
                else:
                    oz_rec = (self.entities_index.get(src_k or cat) or {}).get(r["id"])
                if isinstance(oz_rec, dict):
                    req_chk_blks = collect_entry_required_blks(oz_rec, include_anims=True, include_deps=True)
            elif cat == "maps" and not is_folder:
                oz_rec = load_oz_map_index().get(r["id"])
                if isinstance(oz_rec, dict):
                    req_chk_blks = collect_map_required_blks(r["id"], oz_rec)
            blocks = req_chk_blks or list(blocks)
            found_blk, total_blk, blk_bytes = self._inspect_blk_sources(blocks)
            src_stat = f"{found_blk}/{total_blk} .blk ({human_size(blk_bytes)})" if total_blk else "Catalog entry"

            stats: list[tuple[str, str]] = []
            extra_rows: list[tuple[str, str]] = []
            sig_w = None

            if info and cat == "characters" and is_group_ctr:
                gmeta = r.get("group_meta") or {}
                sig_w = catalog.get_agent_signature_wengine(r["id"])
                personas_n = len(r.get("children") or [])
                stats = [
                    ("Personas", f"{personas_n} selectable"),
                    ("Skins / Outfits", f"{int(gmeta.get('skin_count', 0))} casual skins"),
                    ("Weapons / Parts", f"{int(gmeta.get('attachment_count', 0))} parts"),
                    ("Signature W-Engine", sig_w[1] if sig_w else f"{len(mem_ids)} total models"),
                ]
                extra_rows.append(("Family Group", f"{info.get('family_display', r['name'])} ({len(mem_ids)} member(s))"))
                extra_rows.append(("Note", "Expand this group to export a persona or casual skin individually, or use Export Entire Family."))
                if sig_w:
                    extra_rows.append(("Signature W-Engine", f"{sig_w[1]} ({sig_w[0]})"))
            elif info and cat == "characters":
                sig_w = catalog.get_agent_signature_wengine(r["id"]) if not is_folder else None
                anim_src = f" (from {info['anim_inherited_from']})" if info.get("anim_inherited_from") else ""
                stats = [
                    ("Meshes / Blocks", f"{info['mesh_count']} mesh • {len(blocks)} .blk"),
                    ("Animations", f"{info['anim_count']} clips"),
                    ("Local Sources", src_stat),
                    ("Signature W-Engine" if sig_w else "Variant Group", sig_w[1] if sig_w else (f"Family ({len(mem_ids)})" if len(mem_ids) > 1 else (info.get("base") or "Standalone"))),
                ]
                if info.get("base"):
                    extra_rows.append(("Base Variant", info["base"]))
                if info.get("family_display") and len(mem_ids) > 1:
                    extra_rows.append(("Family Group", f"{info['family_display']} ({len(mem_ids)} member(s))"))
                if sig_w:
                    extra_rows.append(("Signature W-Engine", f"{sig_w[1]} ({sig_w[0]})"))
                if anim_src:
                    extra_rows.append(("Animation Rig", info["anim_inherited_from"]))
            elif info and cat in ("bangboo", "monsters", "npcs", "weapons", "props"):
                w_owner = info.get("wengine_owner") or ""
                raw_kind = str(info.get("kind") or cat)
                kind_lbl = {
                    "wengine": "W-Engine",
                    "char_weapon": "Character Weapon",
                    "accessory": "Proxy Accessory",
                    "item": "Item",
                    "device": "Device",
                    "destruction": "Destructible",
                    "prop": "Prop",
                    "bangboo": "Bangboo",
                }.get(raw_kind.lower(), raw_kind.title())
                if cat == "weapons" and vis.get("rank"):
                    kind_lbl = f"{vis['rank']}-Rank W-Engine"
                mesh_n = int(info.get("mesh_count") or 0)
                slot3 = (
                    ("Specialty", vis["specialty"])
                    if (cat == "weapons" and vis.get("specialty") and mesh_n == 0)
                    else ("Meshes", f"{mesh_n} mesh .blk")
                )
                stats = [
                    ("Type", kind_lbl),
                    ("Signature Agent" if w_owner else "Animations", w_owner or f"{info.get('anim_count', 0)} clips"),
                    slot3,
                    ("Local Sources", src_stat),
                ]
                if cat == "weapons" and w_owner:
                    extra_rows.append(("Signature Agent", w_owner))
                    extra_rows.append(("Animations", f"{info.get('anim_count', 0)} clips"))
            elif info and cat == "maps":
                ex_list: list[str] = []
                if info.get("extra_scenes"):
                    oz_m = load_oz_map_index().get(r["id"]) or {}
                    ex_list = [
                        str(e.get("cab") or e.get("blk") or "")
                        for e in (oz_m.get("extra_scenes") or ())
                        if isinstance(e, dict)
                    ]
                sec_str = f"{info['sectors']} ({(info['coverage'] or 0) * 100:.0f}%)" if info.get("sectors") else "Single Scene"
                stats = [
                    ("Category", catalog.MAP_CATEGORY_LABELS.get(info["category"], info["category"])),
                    ("Sectors", sec_str),
                    ("Layers", f"{len(ex_list)} extra" if ex_list else (f"Layer of {info['layer_of']}" if info.get("layer_of") else "Base Scene")),
                    ("Local Sources", src_stat),
                ]
                if info.get("layer_of"):
                    extra_rows.append(("Layer Of", info["layer_of"]))
                if info.get("variant_of"):
                    extra_rows.append(("Duplicate Of", info["variant_of"]))
                if ex_list:
                    extra_rows.append(("Extra Layers", ", ".join(ex_list[:8])))
            elif cat == "vfx":
                vrec = r.get("vfx_rec") or {}
                stats = [
                    ("Type", str(r.get("kind_key") or "VFX").title()),
                    ("Prefab Name", r["id"]),
                    ("Container .blk", Path(str(vrec.get("blk") or "")).name or "—"),
                    ("Local Sources", src_stat),
                ]
                if vrec.get("cab"):
                    extra_rows.append(("Root CAB", str(vrec["cab"])))
            elif cat == "audio":
                if r.get("subkind") == "voice_line":
                    langs = r.get("langs") or {}
                    cur_vid = str(r.get("id") or "")
                    if self._active_voice_id != cur_vid:
                        self._stop_audio_preview()
                        self._active_voice_id = cur_vid
                        self._active_voice_wav = ""
                        self._active_voice_wav_key = None
                        for _cand in ("EN", "JP", "CN", "KR", *sorted(langs)):
                            if _cand in langs:
                                self._active_voice_lang = _cand
                                break
                    elif self._active_voice_lang not in langs:
                        self._active_voice_lang = next(iter(langs), "")
                    for _lg, _lbtn in self.voice_lang_btns.items():
                        _avail = _lg in langs
                        _lbtn.setVisible(True)
                        _lbtn.setEnabled(_avail)
                        _lbtn.setChecked(_avail and _lg == self._active_voice_lang)
                    self.audio_bnk_wem_combo.setVisible(False)
                    self.btn_audio_play.setEnabled(bool(langs))
                    self.audio_preview_frame.setVisible(True)
                    if not self._is_voice_playing() and not self._active_voice_wav:
                        self.audio_status_lbl.setText(
                            f"Language: {self._active_voice_lang} — click ▶ Play to preview"
                            if self._active_voice_lang else "No playable audio stream found"
                        )
                    lang_list = ", ".join(lg for lg in ("EN", "JP", "CN", "KR") if lg in langs) or "—"
                    stats = [
                        ("Container", "Wwise EXT Voice"),
                        ("Languages", f"{len(langs)} ({lang_list})"),
                        ("Folder", r.get("folder") or "Root"),
                        ("Clip ID", r["name"]),
                    ]
                    extra_rows.append(("Canonical Path", r.get("rel_path") or r["id"]))
                    for _lg, (_ps, _off, _sz, _st) in sorted(langs.items()):
                        extra_rows.append((f"{_lg} Source", f"{Path(_ps).name} @ {human_size(_sz)} ({_st}.wem)"))
                elif r.get("subkind") == "music_sfx":
                    cur_vid = str(r.get("id") or "")
                    if self._active_voice_id != cur_vid:
                        self._stop_audio_preview()
                        self._active_voice_id = cur_vid
                        self._active_voice_wav = ""
                        self._active_voice_wav_key = None
                    for _lbtn in self.voice_lang_btns.values():
                        _lbtn.setVisible(False)
                    self.audio_bnk_wem_combo.setVisible(False)
                    self.btn_audio_play.setEnabled(True)
                    self.audio_preview_frame.setVisible(True)
                    if not self._is_voice_playing() and not self._active_voice_wav:
                        self.audio_status_lbl.setText(f"Music / SFX ({r.get('lang', 'SFX')}) — click ▶ Play to preview")
                    stats = [
                        ("Container", "Wwise WEM"),
                        ("Tag", str(r.get("lang") or "SFX")),
                        ("Size", human_size(int(r.get("size") or 0))),
                        ("Folder", r.get("folder") or Path(str(r.get("pck_path") or "")).stem or "Audio"),
                    ]
                    extra_rows.append(("Mapped Path", r.get("rel_path") or r["id"]))
                    extra_rows.append(("Archive", f"{Path(str(r.get('pck_path') or '')).name} @ offset {r.get('offset', 0)}"))
                elif r.get("subkind") == "bnk_sfx":
                    cur_vid = str(r.get("id") or "")
                    wids = list(r.get("wem_ids") or ())
                    if self._active_voice_id != cur_vid:
                        self._stop_audio_preview()
                        self._active_voice_id = cur_vid
                        self._active_voice_wav = ""
                        self._active_voice_wav_key = None
                    for _lbtn in self.voice_lang_btns.values():
                        _lbtn.setVisible(False)
                    self.audio_bnk_wem_combo.blockSignals(True)
                    self.audio_bnk_wem_combo.clear()
                    for wid in wids:
                        self.audio_bnk_wem_combo.addItem(f"SFX WEM #{wid}", int(wid))
                    self.audio_bnk_wem_combo.setVisible(bool(wids))
                    self.audio_bnk_wem_combo.blockSignals(False)
                    self._audio_bnk_wem_id = self.audio_bnk_wem_combo.currentData() if wids else None
                    self.btn_audio_play.setEnabled(bool(wids))
                    self.audio_preview_frame.setVisible(True)
                    if not self._is_voice_playing() and not self._active_voice_wav:
                        self.audio_status_lbl.setText(
                            f"SoundBank ({len(wids)} embedded SFX) — pick WEM and click ▶ Play"
                            if wids else "SoundBank contains event metadata only (0 embedded WEMs)."
                        )
                    stats = [
                        ("Container", "Wwise BNK"),
                        ("Embedded SFX", f"{int(r.get('wem_count') or len(wids)):,} streams"),
                        ("Bank ID", str(r.get("bank_id") or r["id"])),
                        ("Size", human_size(int(r.get("size") or 0))),
                    ]
                    extra_rows.append(("Archive", Path(str(r.get('pck_path') or '')).name))
                    evs = list(r.get("event_names") or ())
                    if evs:
                        extra_rows.append(("Matched Events", ", ".join(evs[:8])))
                elif r.get("subkind") == "mapped_group":
                    pcks = r.get("pck_paths") or []
                    stats = [
                        ("Audio Entries", f"{r.get('count', 0):,}"),
                        ("SoundBanks", f"{r.get('bnk_count', 0):,} .bnk"),
                        ("Archives", f"{len(pcks)} .pck"),
                        ("Status", r["status"]),
                    ]
                    extra_rows.append(("Archives", ", ".join(Path(p).name for p in pcks[:10])))
                else:
                    pck_p = Path(r.get("path") or "")
                    pck_sz = human_size(pck_p.stat().st_size) if pck_p.is_file() else r["status"]
                    stats = [
                        ("Container", "AKPK (.pck)"),
                        ("Size", pck_sz),
                        ("Location", pck_p.parent.name if pck_p else "—"),
                        ("Extract SFX", ".bnk WEM enabled" if self.chk_basic_bnk.isChecked() else "Direct"),
                    ]
                    extra_rows.append(("File Path", str(pck_p)))
                am = load_wwise_mapper(game_root=self.game_root, auto_build=False)
                if am is not None and hasattr(am, "stats"):
                    ams = am.stats()
                    meta = ams.get("meta") or {}
                    cov = f" ({meta['coverage_pct']:.1f}% local match)" if meta.get("total_local_ext") else ""
                    extra_rows.append((
                        "Audio Map",
                        f"{ams.get('source_format', 'native')}: {ams.get('path_count', 0):,} paths{cov}",
                    ))
                else:
                    extra_rows.append(("Audio Map", "Not built — click 'Build Audio Map' below"))
            else:
                stats = [
                    ("Subcategory", str(r.get("subkind") or cat).replace("_", " ").title()),
                    ("Items / Entries", str(len(r.get("children") or [])) if is_folder else r["status"]),
                    ("Blocks", f"{len(blocks)} indexed"),
                    ("Local Sources", src_stat),
                ]
            self._set_stat_cards(stats)

            if cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props"):
                btn_lbls = {
                    "characters": "Queue Character",
                    "bangboo": "Queue Bangboo",
                    "monsters": "Queue Monster",
                    "npcs": "Queue NPC",
                    "weapons": "Queue 3D Model",
                    "props": "Queue Prop / Object",
                }
                self.btn_basic_export1.setText(btn_lbls[cat])
                self.btn_basic_export2.setText("Animations Only")
                if len(mem_ids) > 1:
                    self.btn_basic_export_group.setText(f"Family ({len(mem_ids)})")
            elif cat == "maps":
                self.btn_basic_export1.setText("Queue Map (GLB)")
                self.btn_basic_export2.setText("Export Lights")
            elif cat == "vfx":
                self.btn_basic_export1.setText("Queue Effect")
            elif cat == "spine":
                self.btn_basic_export1.setText("Queue Spine 2D Rig")
            elif cat == "textmap":
                self.btn_basic_export1.setText(
                    "Open TextMap Browser" if r.get("subkind") == "textmap_browser" else "Queue TextMap Pack"
                )
            elif cat == "media2d":
                sk = r.get("subkind")
                self.btn_basic_export1.setText(
                    "Queue Sprite Pack" if sk == "sprite_pack"
                    else "Queue Spine 2D Rig" if sk == "spine"
                    else "Queue Texture2Ds"
                )
            elif cat == "audio":
                sk = r.get("subkind")
                self.btn_basic_export1.setText(
                    "Queue Voice Line" if sk == "voice_line"
                    else "Queue Music / SFX" if sk == "music_sfx"
                    else "Queue SoundBank (.bnk)" if sk == "bnk_sfx"
                    else "Queue Mapped Group" if sk == "mapped_group"
                    else "Queue .pck Audio"
                )
            elif cat == "fonts":
                sk = r.get("subkind")
                self.btn_basic_export1.setText(
                    "Queue All Shaders" if sk == "shaders_all"
                    else "Queue Data Pack" if sk == "data_pack"
                    else "Queue All Fonts"
                )

            exp_dir = {
                "characters": cfg.FINAL_ROOT / "Characters" / r["id"],
                "bangboo": cfg.FINAL_ROOT / "Exports" / r["id"],
                "monsters": cfg.FINAL_ROOT / "Exports" / "Monsters" / r["id"],
                "npcs": cfg.FINAL_ROOT / "Exports" / "NPCs" / r["id"],
                "weapons": (
                    cfg.FINAL_ROOT / "Characters" / r["id"]
                    if r.get("category_src") == "characters"
                    else cfg.FINAL_ROOT / "Exports" / ("Weapons" if r.get("category_src") == "weapons" else "Props") / r["id"]
                ),
                "props": cfg.FINAL_ROOT / "Exports" / "Props" / r["id"],
                "maps": cfg.FINAL_ROOT / "Exports" / r["id"],
            }.get(cat)
            glb_ready = None
            sidecar_ready = None
            if (not is_folder) and cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps"):
                glb_ready = catalog.find_exported_glb(r["id"], cfg.get_export_search_roots())
            elif (not is_folder) and cat == "vfx":
                sidecar_ready = self._find_exported_sidecar("vfx", r["id"])
            if glb_ready is not None and (exp_dir is None or not exp_dir.exists()):
                exp_dir = glb_ready.parent
            if glb_ready is not None or sidecar_ready is not None:
                self.basic_avatar_lbl.setPixmap(_badge_exported_pixmap(av_pix))
                if self.btn_basic_export1.isEnabled():
                    self.btn_basic_export1.setText("✓ Open / Re-export")

            html_parts = [
                "<style>"
                "body{color:#c9c9d2;font-size:12px;margin:0;}"
                ".box{background:#121215;border:1px solid #28282f;border-left:2px solid #3f3f48;border-radius:0px;padding:8px 10px;margin-bottom:8px;}"
                ".ok{background:#0c1f14;border:1px solid #1f5c39;border-left:2px solid #22c55e;color:#86efac;}"
                ".warn{background:#231b0b;border:1px solid #6b4e16;border-left:2px solid #f5d800;color:#fde68a;}"
                ".hdr{color:#8f8f99;font-family:'JetBrains Mono',Consolas,monospace;font-size:10px;font-weight:700;letter-spacing:0.8px;text-transform:uppercase;margin-bottom:5px;}"
                "table{width:100%;border-collapse:collapse;}"
                "td{padding:2px 4px;vertical-align:top;}"
                ".k{color:#7e7e8a;width:115px;font-weight:600;}"
                ".v{color:#ecece8;}"
                ".mono{font-family:'JetBrains Mono',Consolas,monospace;font-size:11px;color:#d4d4dc;}"
                "</style>"
            ]

            if glb_ready is not None:
                html_parts.append(
                    f"<div class='box ok'><b>&#10003; Ready in 3D Viewer</b> &mdash; <span class='mono'>{_esc(glb_ready.name)}</span></div>"
                )
            elif sidecar_ready is not None:
                html_parts.append(
                    f"<div class='box ok'><b>&#10003; Ready in 3D Viewer</b> &mdash; <span class='mono'>{_esc(sidecar_ready.parent.name)}/{_esc(sidecar_ready.name)}</span></div>"
                )
            elif total_blk > 0 and found_blk == total_blk:
                html_parts.append(
                    f"<div class='box'><b>Ready offline</b> &mdash; all {total_blk} container(s) ({_esc(human_size(blk_bytes))}) present locally.</div>"
                )
            elif total_blk > 0:
                html_parts.append(
                    f"<div class='box warn'><b>{found_blk}/{total_blk} .blk on disk</b> &mdash; missing containers auto-pull via On-Demand CDN if enabled.</div>"
                )

            bstats = vis.get("base_stats") or {}
            if any(bstats.get(k, 0) > 0 for k in ("hp", "atk", "def", "impact")):
                html_parts.append(
                    "<div class='box'><div class='hdr'>Agent Base Stats (Lv.1)</div>"
                    "<table><tr>"
                    f"<td><span class='k'>HP</span><br><b>{bstats.get('hp', 0):,}</b></td>"
                    f"<td><span class='k'>ATK</span><br><b>{bstats.get('atk', 0):,}</b></td>"
                    f"<td><span class='k'>DEF</span><br><b>{bstats.get('def', 0):,}</b></td>"
                    f"<td><span class='k'>Impact</span><br><b>{bstats.get('impact', 0):,}</b></td>"
                    "</tr></table></div>"
                )

            if extra_rows:
                rows_html = "".join(f"<tr><td class='k'>{_esc(k)}</td><td class='v'>{_esc(v)}</td></tr>" for k, v in extra_rows)
                html_parts.append(f"<div class='box'><div class='hdr'>Details</div><table>{rows_html}</table></div>")

            children = r.get("children") or []
            if children:
                ch_items = "".join(
                    f"<li><b>{_esc(c.get('name'))}</b> <span style='color:#7e7e8a;'>({_esc(c.get('status'))})</span></li>"
                    for c in children[:18]
                )
                more = f"<div style='color:#7e7e8a;margin-top:3px;'>... and {len(children) - 18} more</div>" if len(children) > 18 else ""
                lbl = "Subgroup Items" if is_folder else "Skins / Variants / Companions"
                html_parts.append(
                    f"<div class='box'><div class='hdr'>{lbl} ({len(children)})</div>"
                    f"<ul style='margin:2px 0 0 16px;padding:0;'>{ch_items}</ul>{more}</div>"
                )

            if r.get("samples"):
                s_items = "".join(f"<li class='mono'>{_esc(s)}</li>" for s in r["samples"][:14])
                html_parts.append(f"<div class='box'><div class='hdr'>Sample Assets</div><ul style='margin:2px 0 0 16px;padding:0;'>{s_items}</ul></div>")

            if exp_dir and exp_dir.exists():
                files = sorted(str(p.relative_to(exp_dir)) for p in exp_dir.rglob("*") if p.is_file())
                if files:
                    n_glb = sum(1 for f in files if f.lower().endswith(".glb"))
                    n_anim = sum(1 for f in files if f.lower().endswith(".anim"))
                    n_blend = sum(1 for f in files if f.lower().endswith(".blend"))
                    summary = f"{len(files)} file(s): {n_glb} .glb, {n_blend} .blend, {n_anim} .anim"
                    f_items = "".join(f"<li class='mono'>{_esc(f)}</li>" for f in files[:20])
                    html_parts.append(
                        f"<div class='box'><div class='hdr'>Exported Output &mdash; {_esc(summary)}</div>"
                        f"<ul style='margin:2px 0 0 16px;padding:0;'>{f_items}</ul></div>"
                    )

            issues = r.get("issues") or []
            if issues:
                iss_items = "".join(f"<li>{_esc(iss)}</li>" for iss in issues)
                html_parts.append(f"<div class='box warn'><div class='hdr'>Detected Notes</div><ul style='margin:2px 0 0 16px;padding:0;'>{iss_items}</ul></div>")

            if blocks:
                blk_preview = ", ".join(_esc(b) for b in blocks[:24])
                tail = f" <span style='color:#7e7e8a;'>(+{len(blocks) - 24} more)</span>" if len(blocks) > 24 else ""
                html_parts.append(
                    f"<div class='box'><div class='hdr'>Container Blocks ({len(blocks)})</div>"
                    f"<div class='mono'>{blk_preview}{tail}</div></div>"
                )

            self.basic_info.setHtml("".join(html_parts))

        def _basic_inspect_in_advanced(self):
            r = self._selected_basic_item()
            if not r or r.get("is_folder"):
                return
            cat = r["cat"]
            if cat == "textmap" and not r.get("blocks"):
                self.show_textmap_browser(initial_mode=str(r.get("mode") or "all"))
                return
            self._switch_mode(1)
            if cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps", "vfx", "media2d", "spine", "textmap", "stages", "effects", "story", "ui", "other"):
                self._open_block_group(f"{cat.title()}: {r['name']}", r.get("blocks", []))
            elif cat == "audio":
                if r.get("path"):
                    self.open_akpk(Path(r["path"]))
                elif r.get("pck_paths"):
                    self.open_akpk(Path(r["pck_paths"][0]))
            elif cat == "fonts":
                if r.get("blocks"):
                    self._open_block_group(f"Fonts / Data: {r['name']}", r.get("blocks", []))
                else:
                    self.open_directory(self.files_root / "Blocks")

        def _run_basic_export(self, title: str, fn) -> int:
            self._release_viewer_before_heavy_task("starting export")
            reset_export_cancel()
            error_reporting.record_breadcrumb(f"Start export: {title}")
            running = [True]
            done_rc = [1]

            class _ExportProgressDialog(QDialog):
                def reject(self_dlg):
                    if running[0]:
                        _req_cancel()
                        return
                    super().reject()

                def closeEvent(self_dlg, ev):
                    if running[0]:
                        _req_cancel()
                        ev.ignore()
                        return
                    super().closeEvent(ev)

            dlg = _ExportProgressDialog(self)
            dlg.setWindowTitle(title)
            dlg.resize(760, 440)
            lay = QVBoxLayout(dlg)
            log = QPlainTextEdit()
            log.setReadOnly(True)
            log.setFont(QFont("JetBrains Mono, Consolas, monospace", 10))
            lay.addWidget(log, 1)

            btn_row = QHBoxLayout()
            btn_row.addStretch()
            btn_cancel = QPushButton("Cancel")
            btn_close = QPushButton("Close")
            btn_close.setEnabled(False)
            btn_row.addWidget(btn_cancel)
            btn_row.addWidget(btn_close)
            lay.addLayout(btn_row)

            def _req_cancel():
                if not running[0] or not btn_cancel.isEnabled():
                    return
                cancel_active_exports()
                btn_cancel.setEnabled(False)
                btn_cancel.setText("Cancelling...")
                log.appendPlainText("\n[Cancelling active export — waiting for active step to finish...]")

            def _on_fin(rc: int):
                running[0] = False
                done_rc[0] = int(rc)
                btn_cancel.setEnabled(False)
                btn_close.setEnabled(True)
                log.appendPlainText(f"\n[Done rc={rc}]")

            def _on_fail(err: str):
                running[0] = False
                btn_cancel.setEnabled(False)
                btn_close.setEnabled(True)
                log.appendPlainText(f"\n[ERROR] {err}")
                if "cancelled" not in str(err).lower():
                    rep = error_reporting.capture_error_report(
                        title=f"Export failed: {title}",
                        message=err,
                        context="export",
                        details=err,
                    )
                    if not rep.get("deduplicated") and cfg.is_auto_error_reporting_enabled():
                        self._present_error_report(rep, parent=dlg)

            btn_cancel.clicked.connect(_req_cancel)
            btn_close.clicked.connect(dlg.accept)

            w = BatchExportWorker(fn)
            w.log_line.connect(log.appendPlainText)
            w.finished_rc.connect(_on_fin)
            w.failed.connect(_on_fail)
            self._track_worker(w)
            w.start()
            dlg.exec()
            try:
                w.log_line.disconnect(log.appendPlainText)
                w.finished_rc.disconnect(_on_fin)
                w.failed.disconnect(_on_fail)
            except Exception:
                pass
            if w.isRunning():
                cancel_active_exports()
                _retire_thread(w, wait_ms=3000)
            if self.viewer_widget is not None:
                self.viewer_widget.refresh_catalog()
            self._refresh_version_badge()
            self._on_basic_item_selected()
            return int(done_rc[0])

        @staticmethod
        def _find_exported_sidecar(kind: str, item_id: str) -> Path | None:
            sname = vfx.sanitize_name(item_id)
            if kind == "vfx":
                for gr in cfg.get_export_search_roots():
                    cand = vfx.effects_root(gr) / sname / "vfx_bundle.json"
                    if cand.is_file():
                        return cand
            return None

        def _basic_view_in_3d(self):
            r = self._selected_basic_item()
            if not r or r.get("is_folder"):
                return
            cat = r["cat"]
            if cat == "vfx":
                bundle_p = self._find_exported_sidecar("vfx", r["id"])
                if bundle_p is not None and bundle_p.is_file():
                    self._switch_mode(2)
                    self._ensure_viewer_widget().load_vfx_preview(bundle_p)
                    return
                out_dir = cfg.FINAL_ROOT

                def _on_vfx_done(snap, item_id=r["id"]):
                    if snap.get("status") != "done":
                        return
                    bp = self._find_exported_sidecar("vfx", item_id)
                    if bp is not None and bp.is_file():
                        self._switch_mode(2)
                        self._ensure_viewer_widget().load_vfx_preview(bp)
                    else:
                        QMessageBox.information(self, "3D Viewer", f"Could not export VFX {item_id}.")

                self._enqueue_export(
                    f"Exporting VFX {r['id']}",
                    lambda cb, item_id=r["id"], odir=out_dir: export_vfx_prefab(
                        item_id, game_root=self.game_root, out_root=odir, log_cb=cb,
                    ),
                    category="vfx",
                    dest_dir=out_dir,
                    on_done=_on_vfx_done,
                    open_drawer=True,
                    item_id=r["id"],
                )
                return

            if self._backend is not None:
                vf, _ed = self._find_exported_target(r)
                if vf is not None and vf.is_file():
                    self._switch_mode(2)
                    self._ensure_viewer_widget().load_model(vf)
                    return
                if not self._backend.can_view_in_3d(r):
                    return
                out_dir = self._get_default_export_dir()
                export_shaders = self.chk_basic_shaders.isChecked()
                toon_blend = self.chk_basic_toon_blend.isChecked()
                title, fn = self._make_basic_primary_task(
                    r, out_dir, export_shaders=export_shaders, toon_blend=toon_blend, extract_bnk=True,
                    title_prefix="Viewer Export",
                )

                def _on_b3d_done(snap, row_ref=r):
                    if snap.get("status") != "done":
                        return
                    gp, _ed2 = self._find_exported_target(row_ref)
                    if gp is not None and gp.is_file():
                        self._switch_mode(2)
                        self._ensure_viewer_widget().load_model(gp)
                    else:
                        QMessageBox.information(self, "3D Viewer", f"Could not find an exported .glb for {row_ref.get('name')}.")

                self._enqueue_export(
                    title, fn, category=cat, dest_dir=out_dir, on_done=_on_b3d_done,
                    open_drawer=True, item_id=str(r.get("id") or ""),
                )
                return

            if cat not in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps"):
                return
            glb_p = catalog.find_exported_glb(r["id"], cfg.get_export_search_roots())
            if glb_p is not None and glb_p.is_file():
                self._switch_mode(2)
                self._ensure_viewer_widget().load_model(glb_p)
                return

            out_dir = cfg.get_default_export_dir()
            cfg.record_export_dir(out_dir)
            export_shaders = self.chk_basic_shaders.isChecked()
            toon_blend = self.chk_basic_toon_blend.isChecked()
            title, fn = self._make_basic_primary_task(
                r, out_dir, export_shaders=export_shaders, toon_blend=toon_blend, extract_bnk=True,
                title_prefix="Viewer Export",
            )

            def _on_3d_done(snap, item_id=r["id"], item_name=r["name"]):
                if snap.get("status") != "done":
                    return
                gp = catalog.find_exported_glb(item_id, cfg.get_export_search_roots())
                if gp is not None and gp.is_file():
                    self._switch_mode(2)
                    self._ensure_viewer_widget().load_model(gp)
                else:
                    QMessageBox.information(
                        self, "3D Viewer",
                        f"Could not find an exported .glb for {item_name}. Ensure Blender is installed so FBX/OBJ converts to GLB.",
                    )

            self._enqueue_export(
                title, fn, category=cat, dest_dir=out_dir, on_done=_on_3d_done,
                open_drawer=True, item_id=r["id"],
            )

        def _resolve_basic_export_dir(self, prompt: str, prompt_dir: bool = False, default_dir: Path | None = None) -> Path | None:
            base = default_dir or self._get_default_export_dir()
            if not prompt_dir:
                if self._backend is None:
                    cfg.record_export_dir(base)
                return base
            out = QFileDialog.getExistingDirectory(self, prompt, str(base))
            if not out:
                return None
            out_dir = Path(out)
            if self._backend is not None:
                self._backend.set_default_export_dir(out_dir)
                self._refresh_export_dir_ui()
            else:
                cfg.record_export_dir(out_dir)
            return out_dir

        def _make_basic_primary_task(
            self,
            r: dict,
            out_dir: Path,
            *,
            export_shaders: bool,
            toon_blend: bool,
            extract_bnk: bool,
            title_prefix: str = "Export",
        ):
            if self._backend is not None and self._backend.make_primary_task is not None:
                return self._backend.make_primary_task(
                    r, out_dir,
                    export_shaders=export_shaders,
                    toon_blend=toon_blend,
                    extract_bnk=extract_bnk,
                    title_prefix=title_prefix,
                )
            cat = r["cat"]
            item_id = r["id"]
            item_name = r["name"]
            if cat in ("characters", "bangboo"):
                return (
                    f"{title_prefix}: {item_name}",
                    lambda cb: export_character_full(
                        item_id, out_dir=out_dir, convert_glb=True, log_cb=cb,
                        game_root=self.game_root, export_shaders=export_shaders,
                        blender_toon_shader=toon_blend,
                    ),
                )
            if cat in ("monsters", "npcs", "weapons", "props"):
                ent_cat = r.get("category_src") if cat in ("weapons", "props") else cat
                return (
                    f"{title_prefix}: {item_name}",
                    lambda cb: export_entity_full(
                        item_id, category=ent_cat, out_dir=out_dir, convert_glb=True,
                        log_cb=cb, game_root=self.game_root, export_shaders=export_shaders,
                        blender_toon_shader=toon_blend,
                    ),
                )
            if cat == "maps":
                return (
                    f"{title_prefix} Map: {item_id}",
                    lambda cb: export_scene_map(
                        item_id, resume=True, workers=cfg.default_worker_count(4),
                        out_dir=out_dir, log_cb=cb, game_root=self.game_root, export_shaders=export_shaders,
                    ),
                )
            if cat == "vfx":
                return (
                    f"{title_prefix} Effect: {item_id}",
                    lambda cb: export_vfx_prefab(
                        item_id, game_root=self.game_root, out_root=out_dir, log_cb=cb,
                    ),
                )
            if cat == "spine":
                return (
                    f"{title_prefix} Spine 2D: {item_name}",
                    lambda cb: export_spine_rig(item_id, self.game_root, out_dir, log_cb=cb),
                )
            if cat == "media2d":
                sk = r.get("subkind")
                if sk == "sprite_pack":
                    return (
                        f"{title_prefix} UI Pack: {item_name}",
                        lambda cb: export_ui_sprite_group(item_id, self.game_root, out_dir, log_cb=cb),
                    )
                if sk == "spine":
                    return (
                        f"{title_prefix} Spine 2D: {item_name}",
                        lambda cb: export_spine_rig(item_id, self.game_root, out_dir, log_cb=cb),
                    )
                blocks = list(r.get("blocks", ()))
                return (
                    f"{title_prefix} Texture2D: {item_name}",
                    lambda cb: export_texture_section(item_id, blocks, self.game_root, out_dir, log_cb=cb),
                )
            if cat == "audio":
                can_wav = rust_bridge.is_rust_accelerator_available() or cfg.VGMSTREAM_CLI.is_file()
                if r.get("subkind") == "voice_line":
                    rel_unix = str(r.get("rel_path") or item_id).replace("\\", "/").lstrip("/")
                    entries = [
                        (pck_s, int(off), int(sz), f"{lg}/{rel_unix}.wem", False)
                        for lg, (pck_s, off, sz, _stem) in sorted((r.get("langs") or {}).items())
                    ]
                    return (
                        f"Extract Voice: {item_name}",
                        lambda cb: export_audio_entries(
                            entries, out_dir / "Audio",
                            decode_wav=can_wav, extract_bnk=False, log_cb=cb,
                        ),
                    )
                if r.get("subkind") == "music_sfx":
                    rel_unix = str(r.get("rel_path") or item_id).replace("\\", "/").lstrip("/")
                    entries = [(str(r["pck_path"]), int(r["offset"]), int(r["size"]), f"{rel_unix}.wem", False)]
                    return (
                        f"Extract Audio: {item_name}",
                        lambda cb: export_audio_entries(
                            entries, out_dir / "Audio",
                            decode_wav=can_wav, extract_bnk=False, log_cb=cb,
                        ),
                    )
                if r.get("subkind") == "bnk_sfx":
                    rel_unix = str(r.get("name") or item_id).replace("\\", "/").lstrip("/")
                    entries = [(str(r["pck_path"]), int(r["offset"]), int(r["size"]), f"SoundBanks/{rel_unix}", True)]
                    return (
                        f"Extract SoundBank: {item_name}",
                        lambda cb: export_audio_entries(
                            entries, out_dir / "Audio",
                            decode_wav=can_wav, extract_bnk=extract_bnk, log_cb=cb,
                        ),
                    )
                if r.get("subkind") == "mapped_group":
                    entries = list(r.get("entries", ()))
                    return (
                        f"Extract Audio: {item_name}",
                        lambda cb: export_audio_entries(
                            entries, out_dir / "Audio",
                            decode_wav=can_wav, extract_bnk=extract_bnk, log_cb=cb,
                        ),
                    )
                pck_path = Path(r["path"])
                return (
                    f"Unpack {item_name} (Audio Map)",
                    lambda cb: export_audio_pck(
                        pck_path, out_dir / "Audio",
                        use_wwise_map=True, decode_wav=can_wav,
                        extract_bnk=extract_bnk, log_cb=cb, game_root=self.game_root,
                    ),
                )
            sk = r.get("subkind")
            if sk == "shaders_all":
                return (
                    "Export Shaders (.shader)",
                    lambda cb: export_game_shaders(out_dir / "Shaders", game_root=self.game_root, log_cb=cb),
                )
            if sk == "data_pack":
                pkey = r["pack_key"]
                return (
                    f"{title_prefix}: {item_name}",
                    lambda cb: export_data_pack(pkey, self.game_root, out_dir, log_cb=cb),
                )
            return (
                "Export Fonts",
                lambda cb: export_fonts(self.game_root, out_dir / "Fonts", log_cb=cb),
            )

        def _find_exported_target(self, r: dict, *, search_roots: list[Path] | None = None) -> tuple[Path | None, Path | None]:
            """Return `(viewer_file, export_dir)` when an entry is already exported on disk."""
            if self._backend is not None:
                roots_b = list(search_roots) if search_roots is not None else self._get_export_search_roots()
                return self._backend.find_exported_target(r, roots_b)
            cat = str(r.get("cat") or "")
            item_id = str(r.get("id") or "")
            if not item_id or (r.get("is_folder") and not r.get("is_group_container")):
                return None, None
            roots = list(search_roots) if search_roots is not None else cfg.get_export_search_roots()
            if cat == "vfx":
                for gr in roots:
                    cand = vfx.effects_root(gr) / vfx.sanitize_name(item_id) / "vfx_bundle.json"
                    if cand.is_file():
                        return cand, cand.parent
                return None, None
            if cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps"):
                glb_p = catalog.find_exported_glb(item_id, roots)
                if glb_p is not None and glb_p.is_file():
                    return glb_p, glb_p.parent
                src_cat = r.get("category_src") if cat in ("weapons", "props") else cat
                rel_cands = {
                    "characters": [Path("Characters") / item_id, Path(item_id)],
                    "bangboo": [Path("Exports") / item_id, Path("Characters") / item_id],
                    "monsters": [Path("Exports") / "Monsters" / item_id],
                    "npcs": [Path("Exports") / "NPCs" / item_id],
                    "weapons": [Path("Exports") / "Weapons" / item_id, Path("Characters") / item_id],
                    "props": [Path("Exports") / "Props" / item_id],
                    "maps": [Path("Exports") / item_id, Path("Exports") / "Maps" / item_id, Path(item_id)],
                }.get(src_cat or cat, [])
                for gr in roots:
                    for rel in rel_cands:
                        cand_dir = gr / rel
                        if cand_dir.is_dir() and any(cand_dir.iterdir()):
                            return None, cand_dir
            return None, None

        def _refresh_basic_exported_badges(self):
            """Recompute exported status across Basic Mode items and refresh tree checkmarks."""
            if not self.basic_all_items:
                return
            roots = self._get_export_search_roots()
            ready_vfx: set[str] = set()
            if self._backend is None:
                for gr in roots:
                    er = vfx.effects_root(gr)
                    if er.is_dir():
                        for m in er.glob("*/vfx_bundle.json"):
                            ready_vfx.add(m.parent.name.lower())

            def _update_row(row_d: dict) -> bool:
                any_child_exp = False
                for ch in (row_d.get("children") or ()):
                    if _update_row(ch):
                        any_child_exp = True
                cat = row_d.get("cat")
                if row_d.get("is_group_container"):
                    is_exp = any_child_exp
                elif row_d.get("is_folder"):
                    is_exp = False
                elif self._backend is not None:
                    vf_b, ed_b = self._backend.find_exported_target(row_d, roots)
                    is_exp = vf_b is not None or ed_b is not None
                elif cat == "vfx":
                    is_exp = vfx.sanitize_name(str(row_d.get("id") or "")).lower() in ready_vfx
                elif cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps"):
                    is_exp = catalog.find_exported_glb(str(row_d.get("id") or ""), roots) is not None
                else:
                    is_exp = bool(row_d.get("exported"))
                row_d["exported"] = is_exp
                if is_exp and not (row_d.get("is_folder") and not row_d.get("is_group_container")):
                    tag = "Ready" if cat == "vfx" else ("Exported" if self._backend is not None else "GLB Ready")
                    st = str(row_d.get("status") or "")
                    if tag not in st:
                        row_d["status"] = f"{st} • {tag}" if st else tag
                return is_exp

            for r in self.basic_all_items:
                _update_row(r)

            cur = self._selected_basic_item()
            cur_id = str(cur.get("id") or "") if isinstance(cur, dict) else ""
            expanded_ids: set[str] = set()

            def _collect_exp(node: QTreeWidgetItem):
                d = node.data(0, Qt.UserRole)
                if node.isExpanded() and isinstance(d, dict) and d.get("id"):
                    expanded_ids.add(str(d["id"]))
                for j in range(node.childCount()):
                    _collect_exp(node.child(j))

            for i in range(self.basic_tree.topLevelItemCount()):
                _collect_exp(self.basic_tree.topLevelItem(i))

            self._filter_basic_items()

            def _restore(node: QTreeWidgetItem) -> QTreeWidgetItem | None:
                d = node.data(0, Qt.UserRole)
                did = str(d.get("id") or "") if isinstance(d, dict) else ""
                if did and did in expanded_ids:
                    node.setExpanded(True)
                found = node if (cur_id and did == cur_id) else None
                for j in range(node.childCount()):
                    sub = _restore(node.child(j))
                    if found is None and sub is not None:
                        found = sub
                return found

            target_node = None
            for i in range(self.basic_tree.topLevelItemCount()):
                hit = _restore(self.basic_tree.topLevelItem(i))
                if target_node is None and hit is not None:
                    target_node = hit
            if target_node is not None:
                self.basic_tree.setCurrentItem(target_node)

        def _prompt_already_exported(self, r: dict, *, allow_inspect_label: bool = False) -> str:
            """Ask user whether to open an already-exported asset or overwrite it."""
            viewer_file, export_dir = self._find_exported_target(r)
            if viewer_file is None and export_dir is None:
                return "overwrite"
            if self._export_prompt_open or self._closing_app:
                return "cancel"
            if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen" and not getattr(self, "_allow_offscreen_export_prompt", False):
                return "cancel" if allow_inspect_label else "overwrite"
            self._export_prompt_open = True
            self._last_prompt_ts = time.monotonic()
            try:
                loc_txt = str(viewer_file or export_dir)
                box = QMessageBox(self)
                box.setWindowTitle(f"Already Exported — {r['name']}")
                box.setIcon(QMessageBox.Question)
                box.setText(f"<b>{r['name']}</b> is already exported on disk.")
                box.setInformativeText(
                    f"Found: {loc_txt}\n\n"
                    "Would you like to open your exported copy right now, or overwrite (re-export) it?"
                )
                btn_viewer = None
                if viewer_file is not None:
                    btn_viewer = box.addButton("Open in 3D Viewer", QMessageBox.AcceptRole)
                btn_folder = None
                if export_dir is not None:
                    btn_folder = box.addButton("Open Folder", QMessageBox.ActionRole)
                btn_overwrite = box.addButton("Overwrite (Re-export)", QMessageBox.DestructiveRole)
                btn_cancel = box.addButton("Just Inspect" if allow_inspect_label else "Cancel", QMessageBox.RejectRole)
                if btn_viewer is not None:
                    box.setDefaultButton(btn_viewer)
                elif btn_folder is not None:
                    box.setDefaultButton(btn_folder)
                box.setEscapeButton(btn_cancel)
                box.exec()
                clicked = box.clickedButton()
                if clicked is not None and clicked == btn_viewer:
                    return "open_viewer"
                if clicked is not None and clicked == btn_folder:
                    return "open_folder"
                if clicked == btn_overwrite:
                    return "overwrite"
                return "cancel"
            finally:
                self._export_prompt_open = False
                self._last_prompt_ts = time.monotonic()

        def _open_exported_target(self, r: dict, action: str) -> bool:
            """Execute 'open_viewer', 'open_folder', or 'cancel'; return False for 'overwrite'."""
            if action == "overwrite":
                return False
            viewer_file, export_dir = self._find_exported_target(r)
            if action == "open_viewer":
                if viewer_file is not None and viewer_file.is_file():
                    self._switch_mode(2)
                    if r.get("cat") == "vfx":
                        self._ensure_viewer_widget().load_vfx_preview(viewer_file)
                    else:
                        self._ensure_viewer_widget().load_model(viewer_file)
                    return True
                if export_dir is not None and export_dir.exists():
                    self._open_path_in_os(export_dir)
                    return True
            elif action == "open_folder":
                target_dir = export_dir or (viewer_file.parent if viewer_file is not None else None)
                if target_dir is not None and target_dir.exists():
                    self._open_path_in_os(target_dir)
                    return True
            return True

        def _enqueue_row_export(self, r: dict, *, out_dir: Path | None = None, prompt_dir: bool = False):
            dest = out_dir or self._resolve_basic_export_dir("Select Export Destination", prompt_dir=prompt_dir)
            if dest is None:
                return
            export_shaders = self.chk_basic_shaders.isChecked()
            toon_blend = self.chk_basic_toon_blend.isChecked()
            extract_bnk = self.chk_basic_bnk.isChecked()
            title, fn = self._make_basic_primary_task(
                r, dest, export_shaders=export_shaders, toon_blend=toon_blend, extract_bnk=extract_bnk,
            )
            self._enqueue_export(title, fn, category=r["cat"], dest_dir=dest, item_id=str(r.get("id") or ""))

        def _handle_exported_item_activation(self, r: dict, *, allow_inspect_label: bool = False):
            if self._export_prompt_open or self._closing_app:
                return
            act = self._prompt_already_exported(r, allow_inspect_label=allow_inspect_label)
            if not self._open_exported_target(r, act):
                self._enqueue_row_export(r, prompt_dir=False)

        def _on_basic_tree_item_clicked(self, item: QTreeWidgetItem, _col: int):
            if QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
                return
            r = item.data(0, Qt.UserRole)
            if not isinstance(r, dict) or r.get("is_folder") or not self._is_row_exported(r):
                return
            if self._export_prompt_open or (time.monotonic() - self._last_prompt_ts) < 0.35:
                return
            QTimer.singleShot(0, lambda d=r: self._handle_exported_item_activation(d, allow_inspect_label=True))

        def _on_basic_tree_item_double_clicked(self, item: QTreeWidgetItem, _col: int):
            r = item.data(0, Qt.UserRole)
            if isinstance(r, dict):
                if r.get("is_folder"):
                    return
                if r.get("subkind") == "textmap_browser":
                    self.show_textmap_browser(initial_mode=str(r.get("mode") or "all"))
                    return
                if self._is_row_exported(r):
                    if (time.monotonic() - self._last_prompt_ts) >= 0.35:
                        self._handle_exported_item_activation(r, allow_inspect_label=True)
                    return
            self._basic_inspect_in_advanced()

        def _requeue_history_entry(self, h: dict):
            cat = str(h.get("category") or "")
            item_id = str(h.get("item_id") or "").strip()
            dest_s = str(h.get("dest_dir") or "").strip()
            dest = Path(dest_s) if dest_s else cfg.get_default_export_dir()
            if not item_id:
                return
            export_shaders = self.chk_basic_shaders.isChecked() if hasattr(self, "chk_basic_shaders") else False
            toon_blend = self.chk_basic_toon_blend.isChecked() if hasattr(self, "chk_basic_toon_blend") else False
            if cat in ("characters", "bangboo"):
                disp = self.char_names.get(item_id) or catalog.display_name(item_id)
                self._enqueue_export(
                    f"Re-Queue: {disp}",
                    lambda cb, iid=item_id, od=dest: export_character_full(
                        iid, out_dir=od, convert_glb=True, log_cb=cb,
                        game_root=self.game_root, export_shaders=export_shaders,
                        blender_toon_shader=toon_blend,
                    ),
                    category=cat, dest_dir=dest, open_drawer=True, item_id=item_id,
                )
            elif cat in ("monsters", "npcs", "weapons", "props"):
                self._enqueue_export(
                    f"Re-Queue: {item_id}",
                    lambda cb, iid=item_id, c=cat, od=dest: export_entity_full(
                        iid, category=c, out_dir=od, convert_glb=True,
                        log_cb=cb, game_root=self.game_root, export_shaders=export_shaders,
                        blender_toon_shader=toon_blend,
                    ),
                    category=cat, dest_dir=dest, open_drawer=True, item_id=item_id,
                )
            elif cat == "maps":
                self._enqueue_export(
                    f"Re-Queue Map: {item_id}",
                    lambda cb, iid=item_id, od=dest: export_scene_map(
                        iid, resume=True, workers=cfg.default_worker_count(4),
                        out_dir=od, log_cb=cb, game_root=self.game_root, export_shaders=export_shaders,
                    ),
                    category="maps", dest_dir=dest, open_drawer=True, item_id=item_id,
                )
            elif cat == "vfx":
                self._enqueue_export(
                    f"Re-Queue VFX: {item_id}",
                    lambda cb, iid=item_id, od=dest: export_vfx_prefab(
                        iid, game_root=self.game_root, out_root=od, log_cb=cb,
                    ),
                    category="vfx", dest_dir=dest, open_drawer=True, item_id=item_id,
                )

        def _basic_export_primary(self, prompt_dir: bool = False, *, skip_overwrite_prompt: bool = False):
            items = self._selected_basic_items()
            if not items:
                r = self._selected_basic_item()
                if r and not r.get("is_folder"):
                    items = [r]
            if not items:
                return
            if len(items) == 1 and items[0].get("cat") == "textmap" and items[0].get("subkind") == "textmap_browser":
                self.show_textmap_browser(initial_mode=str(items[0].get("mode") or "all"))
                return
            out_dir = self._resolve_basic_export_dir("Select Export Destination", prompt_dir=prompt_dir)
            if out_dir is None:
                return
            search_scope = [out_dir] if prompt_dir else None
            if not skip_overwrite_prompt and len(items) == 1:
                vf, ed = self._find_exported_target(items[0], search_roots=search_scope)
                if vf is not None or ed is not None:
                    act = self._prompt_already_exported(items[0], allow_inspect_label=False)
                    if self._open_exported_target(items[0], act):
                        return
            elif not skip_overwrite_prompt and len(items) > 1:
                already = [it for it in items if any(x is not None for x in self._find_exported_target(it, search_roots=search_scope))]
                if already and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                    box = QMessageBox(self)
                    box.setWindowTitle("Some Items Already Exported")
                    box.setIcon(QMessageBox.Question)
                    box.setText(f"{len(already)} of {len(items)} selected item(s) are already exported.")
                    box.setInformativeText("Overwrite all selected items, skip already-exported ones, or cancel?")
                    btn_all = box.addButton("Overwrite All", QMessageBox.DestructiveRole)
                    btn_skip = box.addButton("Skip Exported", QMessageBox.AcceptRole)
                    btn_cancel = box.addButton("Cancel", QMessageBox.RejectRole)
                    box.setDefaultButton(btn_skip)
                    box.exec()
                    cbtn = box.clickedButton()
                    if cbtn == btn_cancel:
                        return
                    if cbtn == btn_skip:
                        skip_ids = {id(it) for it in already}
                        items = [it for it in items if id(it) not in skip_ids]
                        if not items:
                            return
                    elif cbtn != btn_all:
                        return
            export_shaders = self.chk_basic_shaders.isChecked()
            toon_blend = self.chk_basic_toon_blend.isChecked()
            extract_bnk = self.chk_basic_bnk.isChecked()
            for r in items:
                title, fn = self._make_basic_primary_task(
                    r, out_dir, export_shaders=export_shaders, toon_blend=toon_blend, extract_bnk=extract_bnk,
                )
                self._enqueue_export(title, fn, category=r["cat"], dest_dir=out_dir, item_id=str(r.get("id") or ""))

        def _basic_export_secondary(self, prompt_dir: bool = False):
            r = self._selected_basic_item()
            if self._backend is not None and self._backend.make_secondary_task is not None:
                if not r or r.get("is_folder"):
                    return
                out_dir = self._resolve_basic_export_dir("Select Animations Destination", prompt_dir=prompt_dir)
                if out_dir is None:
                    return
                task = self._backend.make_secondary_task(r, out_dir)
                if task is not None:
                    title, fn = task
                    self._enqueue_export(title, fn, category=str(r.get("cat") or ""), dest_dir=out_dir, item_id=str(r.get("id") or ""))
                return
            if not r or r.get("is_folder") or r["cat"] not in ("characters", "bangboo", "monsters", "npcs", "maps"):
                return
            cat = r["cat"]
            prompt = "Select Map Lights Destination" if cat == "maps" else "Select Animations Destination"
            out_dir = self._resolve_basic_export_dir(prompt, prompt_dir=prompt_dir)
            if out_dir is None:
                return
            item_id = r["id"]
            item_name = r["name"]
            if cat == "maps":
                glb_p = catalog.find_exported_glb(item_id, [out_dir, *cfg.get_export_search_roots()])
                map_dir = glb_p.parent if glb_p is not None else (out_dir / item_id)
                self._enqueue_export(
                    f"Export Map Lights: {item_name}",
                    lambda cb: export_map_lights(item_id, map_dir, game_root=self.game_root, log_cb=cb),
                    category=cat, dest_dir=out_dir, item_id=item_id,
                )
            elif cat in ("characters", "bangboo"):
                self._enqueue_export(
                    f"Export Animations: {item_name}",
                    lambda cb: export_character_animations_only(item_id, self.game_root, out_dir, log_cb=cb),
                    category=cat, dest_dir=out_dir, item_id=item_id,
                )
            else:
                self._enqueue_export(
                    f"Export Animations: {item_name}",
                    lambda cb: export_entity_animations_only(item_id, self.game_root, out_dir, category=cat, log_cb=cb),
                    category=cat, dest_dir=out_dir, item_id=item_id,
                )

        def _basic_export_group(self, prompt_dir: bool = False):
            r = self._selected_basic_item()
            if not r or r["cat"] != "characters":
                return
            mem_ids = list(r.get("family_member_ids") or ())
            if len(mem_ids) <= 1:
                return
            out_dir = self._resolve_basic_export_dir("Select Family Export Destination", prompt_dir=prompt_dir)
            if out_dir is None:
                return
            export_shaders = self.chk_basic_shaders.isChecked()
            toon_blend = self.chk_basic_toon_blend.isChecked()
            item_name = r["name"]
            self._enqueue_export(
                f"Export Family: {item_name} ({len(mem_ids)} members)",
                lambda cb: export_character_family(
                    mem_ids, out_dir, convert_glb=True, log_cb=cb,
                    game_root=self.game_root, export_shaders=export_shaders,
                    blender_toon_shader=toon_blend,
                ),
                category="characters", dest_dir=out_dir, item_id=str(r.get("id") or ""),
            )

        def _basic_export_fx(self, prompt_dir: bool = False):
            r = self._selected_basic_item()
            if not r or r.get("is_folder") or r["cat"] not in ("characters", "maps"):
                return
            out_dir = self._resolve_basic_export_dir("Select FX Destination", prompt_dir=prompt_dir)
            if out_dir is None:
                return
            cat = r["cat"]
            item_id = r["id"]
            item_name = r["name"]
            glb_p = catalog.find_exported_glb(item_id, [out_dir, *cfg.get_export_search_roots()])
            target_dir = glb_p.parent if glb_p is not None else (out_dir / item_id)
            if cat == "characters":
                self._enqueue_export(
                    f"Export Character FX: {item_name}",
                    lambda cb: export_character_effects(
                        item_id, target_dir, game_root=self.game_root, out_root=out_dir, log_cb=cb,
                    ),
                    category=cat, dest_dir=out_dir, item_id=item_id,
                )
            else:
                self._enqueue_export(
                    f"Export Scene FX: {item_name}",
                    lambda cb: export_scene_effects(
                        item_id, target_dir, game_root=self.game_root, out_root=out_dir, log_cb=cb,
                    ),
                    category=cat, dest_dir=out_dir, item_id=item_id,
                )

        def _show_basic_tree_context_menu(self, pos):
            sel_items = self._selected_basic_items()
            cur = self._selected_basic_item()
            menu = QMenu(self)
            if len(sel_items) > 1:
                menu.addAction(f"Queue Selected ({len(sel_items)})", lambda: self._basic_export_primary(prompt_dir=False))
                menu.addAction(f"Export Selected ({len(sel_items)}) To...", lambda: self._basic_export_primary(prompt_dir=True))
            elif cur and cur.get("is_group_container") and len(cur.get("family_member_ids") or ()) > 1:
                menu.addAction(
                    f"Queue Entire Family ({len(cur['family_member_ids'])} models)",
                    lambda: self._basic_export_group(prompt_dir=False),
                )
            elif cur and not cur.get("is_folder"):
                cat = cur["cat"]
                menu.addAction("Queue Export", lambda: self._basic_export_primary(prompt_dir=False))
                menu.addAction("Export To Folder...", lambda: self._basic_export_primary(prompt_dir=True))
                if cat in ("characters", "bangboo", "monsters", "npcs", "maps"):
                    lbl2 = "Queue Map Lights" if cat == "maps" else "Queue Animations Only"
                    menu.addAction(lbl2, lambda: self._basic_export_secondary(prompt_dir=False))
                if cat == "characters" and len(cur.get("family_member_ids") or ()) > 1:
                    menu.addAction("Queue Entire Family", lambda: self._basic_export_group(prompt_dir=False))
                if cat in ("characters", "maps"):
                    menu.addAction("Queue FX", lambda: self._basic_export_fx(prompt_dir=False))
                if cat in ("characters", "bangboo", "monsters", "npcs", "weapons", "props", "maps", "vfx"):
                    menu.addSeparator()
                    menu.addAction("Preview in 3D Viewer", self._basic_view_in_3d)
                glb_p = catalog.find_exported_glb(cur["id"], cfg.get_export_search_roots())
                if glb_p is not None and glb_p.parent.exists():
                    menu.addAction("Open Exported Folder", lambda p=glb_p.parent: self._open_path_in_os(p))
                if cat == "audio":
                    menu.addSeparator()
                    menu.addAction("Build / Refresh Audio Map (.ozam)", self.rebuild_audio_map)
                menu.addSeparator()
                menu.addAction(
                    "Remove from Favorites" if self._is_row_favorite(cur) else "Add to Favorites",
                    self._toggle_selected_favorite,
                )
                menu.addAction("Inspect in Advanced Mode", self._basic_inspect_in_advanced)
                menu.addAction("Copy Identifier", lambda txt=cur["id"]: QApplication.clipboard().setText(str(txt)))
            if not menu.isEmpty():
                menu.exec(self.basic_tree.viewport().mapToGlobal(pos))

        def _refresh_current_view(self):
            self._refresh_version_badge()
            if self.current_mode == "dir" and self.current_dir and self.current_dir.exists():
                self.open_directory(self.current_dir)

        def _refresh_version_badge(self):
            if self._backend is not None:
                bv = self._backend.collect_version_info(self.game_root) or {}
                src_txt = str(bv.get("pill") or f"{self._backend.display_name}")
                self.status_source_pill.setText(src_txt)
                self.status_source_pill.setToolTip(str(bv.get("tooltip") or f"Game Root: {self.game_root}"))
                has_rust = rust_bridge.is_rust_accelerator_available()
                self.status_tools_pill.setText("● Rust Native" if has_rust else "● Engine Missing")
                self.status_tools_pill.setStyleSheet(f"color: {'#86efac' if has_rust else '#fca5a5'};")
                if hasattr(self, "status_ver_lbl"):
                    self.status_ver_lbl.setText(f"v{__version__}")
                return
            v = cfg.collect_game_version(self.game_root)
            reg = str(v.get("cdn_region") or "global").upper()
            if v["blk_count"] == 0 and (v.get("cdn_workspace") or v.get("auto_cdn_pull")):
                src_txt = f"CDN ({reg}) • On-Demand"
            else:
                cdn_tag = " +CDN" if v.get("auto_cdn_pull") else ""
                src_txt = f"{v['platform']} • {v['blk_count']:,} .blk{cdn_tag}"
            self.status_source_pill.setText(src_txt)
            pull_str = f"Enabled ({reg})" if v.get("auto_cdn_pull") else "Disabled"
            self.status_source_pill.setToolTip(
                f"Platform: {v['platform']}\n"
                f"Unity: {v['unity_version']}  |  res_revision: {v['res_revision']}\n"
                f"Local .blk containers: {v['blk_count']:,}\n"
                f"On-Demand CDN Pull: {pull_str}\n"
                f"Game Root: {v['game_root']}\n\n"
                "Click to configure or switch Game Source"
            )
            has_rust = rust_bridge.is_rust_accelerator_available()
            if has_rust:
                tools_txt = "● Rust + Legacy" if v["cli_ready"] else "● Rust Native"
                tools_color = "#86efac"
                tools_note = (
                    "OpenGacha native Rust engine (opengacha-rs) is active — zero .NET/Wine required."
                )
            elif v["cli_ready"]:
                tools_txt = "● CLI Ready" if cfg.is_windows() else "● CLI+Wine"
                tools_color = "#86efac"
                tools_note = "Legacy AnimeStudio.CLI is ready for extraction & asset indexing."
            elif not v["cli_exists"]:
                tools_txt = "● Engine Missing"
                tools_color = "#fca5a5"
                tools_note = "Install opengacha-rs (recommended) from MainLauncher or Tools & Dependencies."
            else:
                tools_txt = "● Wine Missing"
                tools_color = "#fcd34d"
                tools_note = "Install opengacha-rs (zero Wine) or Wine for legacy AnimeStudio.CLI."
            self.status_tools_pill.setText(tools_txt)
            self.status_tools_pill.setStyleSheet(f"color: {tools_color};")
            self.status_tools_pill.setToolTip(f"{tools_note}\n\nClick to manage Tools & Dependencies")
            if hasattr(self, "status_ver_lbl"):
                self.status_ver_lbl.setText(f"v{__version__}")

        def show_version_dialog(self):
            ToolsManagerDialog(self.game_root, self).exec()
            self._refresh_version_badge()

        def show_quick_guide_dialog(self):
            dlg = QDialog(self)
            dlg.setWindowTitle("OpenGacha — Quick Guide")
            _fit_to_screen(dlg, 720, 600)
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            hdr = QHBoxLayout()
            hdr.setSpacing(8)
            title = QLabel("OpenGacha Quick Guide")
            title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f5d800;")
            ver_lbl = QLabel(f"v{__version__}")
            ver_lbl.setStyleSheet("color: #7e7e8a; font-size: 11px; font-weight: 600;")
            hdr.addWidget(title)
            hdr.addStretch()
            hdr.addWidget(ver_lbl)
            lay.addLayout(hdr)

            view = QTextBrowser()
            view.setOpenExternalLinks(True)
            view.setHtml(
                "<style>"
                "body{color:#c9c9d2;font-size:12px;margin:0;}"
                ".card{background-color:#141417;margin-bottom:8px;}"
                ".st{color:#f2f2ee;font-size:13px;font-weight:700;margin-bottom:4px;}"
                ".n{color:#f59e0b;font-weight:800;}"
                "code{background-color:#1c1c20;color:#fde68a;font-family:'JetBrains Mono',Consolas,monospace;font-size:11px;padding:1px 4px;}"
                "ul{margin:4px 0 0 18px;padding:0;}"
                "li{margin-bottom:3px;}"
                "table.keys{width:100%;border-collapse:collapse;margin-top:4px;}"
                "table.keys td{padding:3px 6px;border-bottom:1px solid #292930;}"
                "</style>"
                "<table width='100%' cellspacing='0' cellpadding='10' class='card'><tr><td>"
                "<div class='st'><span class='n'>1. </span>Pick a Game Source</div>"
                "Open <code>&#9776; &rarr; Game Sources...</code> or click the bottom-right <b>Source Pill</b>:<ul>"
                "<li><b>On-Demand CDN:</b> Browse immediately (0 GB upfront) and pull required <code>.blk</code> files automatically on export.</li>"
                "<li><b>Local PC / Android:</b> Point to <code>ZenlessZoneZero Game/</code> or extracted mobile <code>files/</code>.</li>"
                "<li><b>Bulk CDN &amp; Phone ADB:</b> Inside Game Sources, open its <code>&#9776;</code> menu to download full builds, pull via ADB, or setup tools.</li>"
                "</ul></td></tr></table>"
                "<table width='100%' cellspacing='0' cellpadding='10' class='card'><tr><td>"
                "<div class='st'><span class='n'>2. </span>Browse &amp; Inspect (Basic Mode)</div><ul>"
                "<li>Explore <b>9 categories</b> (Characters, Bangboo, Monsters, NPCs, W-Engines &amp; Props, Curated Maps, 2D Media, Audio, Fonts &amp; Data).</li>"
                "<li>Filter with <code>Ctrl+F</code> and the type dropdown; view Enka portraits, Rank/Element/Specialty badges, Lv.1 stats, and local <code>.blk</code> sizes.</li>"
                "<li>Click the bottom-right <b>Tools Pill</b> anytime to check or install <code>AnimeStudio.CLI</code>, <code>Wine</code>, <code>vgmstream</code>, <code>ADB</code>, or <code>Blender</code>.</li>"
                "</ul></td></tr></table>"
                "<table width='100%' cellspacing='0' cellpadding='10' class='card'><tr><td>"
                "<div class='st'><span class='n'>3. </span>Export Assets</div><ul>"
                "<li>Click the primary amber button on any item for one-click export, or <code>Export...</code> (<code>Ctrl+E</code>) for batch jobs.</li>"
                "<li>Active exports stream live logs and can be stopped safely via <b>Cancel</b>.</li>"
                "</ul></td></tr></table>"
                "<table width='100%' cellspacing='0' cellpadding='10' class='card'><tr><td>"
                "<div class='st'><span class='n'>4. </span>Native 3D Viewer</div><ul>"
                "<li>Switch to <b>3D Viewer</b> (or click <b>3D Viewer</b> on any Basic Mode model).</li>"
                "<li>Toolbar: <b>Toon</b> + Lighting Preset, <b>Skybox</b>, <b>Textures</b>, <b>Wire</b>, <b>Fly</b> (<code>F</code>), <b>Skeleton</b>, <b>Weapons</b>, <b>Reset</b>, <b>Screenshot</b>, and <code>Scene &#9662;</code>. Active toggles glow <b>amber</b>.</li>"
                "<li>Camera: Drag to orbit &bull; Scroll to zoom &bull; <code>F</code> toggles Fly Cam (<code>WASD</code> / <code>Q</code> / <code>E</code> / <code>Shift</code>).</li>"
                "</ul></td></tr></table>"
                "<table width='100%' cellspacing='0' cellpadding='10' class='card'><tr><td>"
                "<div class='st'><span class='n'>5. </span>Shortcuts &amp; Advanced Mode</div>"
                "<table class='keys'>"
                "<tr><td><code>F1</code></td><td>Open Quick Guide</td>"
                "<td><code>Ctrl+F</code></td><td>Focus search in active tab</td></tr>"
                "<tr><td><code>Ctrl+E</code></td><td>Open Batch Export wizard</td>"
                "<td><code>F5</code></td><td>Refresh current view &amp; status bar</td></tr>"
                "<tr><td><code>Ctrl+Shift+O</code></td><td>Open active/selected export folder</td>"
                "<td><code>Ctrl+Shift+R</code></td><td>Reload studio catalog &amp; view</td></tr>"
                "<tr><td><code>Backspace</code> / <code>Enter</code></td><td>Up / Open in Advanced Mode</td>"
                "<td><code>F</code> / <code>R</code></td><td>Fly Cam / Reset Camera in 3D Viewer</td></tr>"
                "</table></td></tr></table>"
            )
            lay.addWidget(view, 1)

            open_docs = [False]
            btn_row = QHBoxLayout()
            btn_full_docs = QPushButton("Full Documentation...")
            btn_full_docs.clicked.connect(lambda: (open_docs.__setitem__(0, True), dlg.accept()))
            btn_ok = QPushButton("Got it")
            btn_ok.setObjectName("primaryBtn")
            btn_ok.clicked.connect(dlg.accept)
            btn_row.addWidget(btn_full_docs)
            btn_row.addStretch()
            btn_row.addWidget(btn_ok)
            lay.addLayout(btn_row)
            dlg.exec()
            if open_docs[0]:
                self.show_docs_dialog()

        def show_docs_dialog(self):
            dlg = QDialog(self)
            dlg.setWindowTitle("OpenZenless — Documentation & Guides")
            _fit_to_screen(dlg, 920, 680)
            lay = QVBoxLayout(dlg)
            tabs = QTabWidget()
            doc_pages = [
                ("User Guide", cfg.APP_DIR / "docs" / "USER_GUIDE.md"),
                ("Overview", cfg.DOC_FILE),
                ("CLI Reference", cfg.APP_DIR / "docs" / "CLI.md"),
                ("Branches", cfg.APP_DIR / "docs" / "BRANCHES.md"),
                ("Code Signing", cfg.APP_DIR / "docs" / "WINDOWS_CODE_SIGNING.md"),
            ]
            for label, doc_path in doc_pages:
                view = QTextBrowser()
                view.setOpenExternalLinks(True)
                if doc_path.is_file():
                    view.setMarkdown(doc_path.read_text(encoding="utf-8", errors="replace"))
                else:
                    view.setPlainText(f"Documentation file not found:\n{doc_path}")
                tabs.addTab(view, label)
            lay.addWidget(tabs, 1)
            btn_close = QPushButton("Close")
            btn_close.clicked.connect(dlg.accept)
            lay.addWidget(btn_close, alignment=Qt.AlignRight)
            dlg.exec()

        def _toggle_auto_error_reporting(self, checked: bool):
            cfg.set_auto_error_reporting(checked)
            error_reporting.record_breadcrumb(f"Auto error reporting -> {'on' if checked else 'off'}")

        def _present_error_report(self, report: dict, parent=None):
            if self._closing_app or self._err_dialog_open:
                return
            if report.get("auto_submitted") and hasattr(self, "toast_banner"):
                summary = str(report.get("message") or report.get("title") or "Unexpected error").strip()
                summary = summary.splitlines()[0] if summary else "Unexpected error"
                if len(summary) > 140:
                    summary = summary[:137] + "..."
                self.toast_banner.show_toast(
                    f"Error captured & sent automatically: {summary}",
                    kind="warn",
                    action_text="View Crash Logs",
                    action_cb=self.show_crash_reports_dialog,
                    timeout_ms=8000,
                )
                return
            if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen" and not getattr(self, "_allow_offscreen_err_dlg", False):
                return
            self._err_dialog_open = True
            try:
                ErrorReportDialog(report, parent or self).exec()
            finally:
                self._err_dialog_open = False
                if hasattr(self, "act_auto_error_report"):
                    self.act_auto_error_report.blockSignals(True)
                    self.act_auto_error_report.setChecked(cfg.is_auto_error_reporting_enabled())
                    self.act_auto_error_report.blockSignals(False)

        def show_crash_reports_dialog(self):
            CrashReportsDialog(self).exec()
            if hasattr(self, "act_auto_error_report"):
                self.act_auto_error_report.blockSignals(True)
                self.act_auto_error_report.setChecked(cfg.is_auto_error_reporting_enabled())
                self.act_auto_error_report.blockSignals(False)

        def _run_startup_background_checks(self):
            if self._closing_app:
                return
            telemetry.send_daily_active_ping_async(app_version=__version__)
            updater.check_for_updates_async(
                lambda res: self._update_sigs.result_ready.emit(res, False),
                current_version=__version__,
                force=False,
            )
            if cfg.is_auto_patch_diff_enabled() and cfg.is_valid_game_root(self.game_root):
                diff.check_for_patch_diff_async(
                    lambda res: self._patch_diff_sigs.result_ready.emit(res),
                    game_root=self.game_root,
                )

        def check_for_updates_manual(self):
            if hasattr(self, "status"):
                self.status.showMessage("Checking GitHub Releases for updates...")
            updater.check_for_updates_async(
                lambda res: self._update_sigs.result_ready.emit(res, True),
                current_version=__version__,
                force=True,
            )

        def _on_update_check_result(self, res: dict, manual: bool):
            if self._closing_app or not isinstance(res, dict):
                return
            status = res.get("status")
            if status == "update_available":
                self._latest_update_info = res
                latest = str(res.get("latest_version") or "")
                if hasattr(self, "status_ver_lbl") and latest:
                    self.status_ver_lbl.setText(f"v{__version__} → v{latest}")
                    self.status_ver_lbl.setToolTip(f"OpenZenless v{latest} is available on GitHub Releases")
                if hasattr(self, "status"):
                    self.status.showMessage(f"Update available: OpenZenless v{latest}")
                if manual:
                    if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                        UpdateAvailableDialog(res, self).exec()
                elif hasattr(self, "toast_banner"):
                    self.toast_banner.show_toast(
                        f"Update available: OpenZenless v{latest}",
                        kind="success",
                        action_text="View Update",
                        action_cb=lambda r=res: UpdateAvailableDialog(r, self).exec(),
                        timeout_ms=9000,
                    )
            elif manual:
                if status == "error":
                    if hasattr(self, "status"):
                        self.status.showMessage("Update check failed")
                    if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                        QMessageBox.warning(
                            self,
                            "Update Check Failed",
                            f"Could not reach GitHub Releases:\n{res.get('error') or 'Unknown error'}\n\n"
                            f"You can check manually at:\n{cfg.GITHUB_RELEASES_URL}",
                        )
                else:
                    latest = str(res.get("latest_version") or __version__)
                    if hasattr(self, "status"):
                        self.status.showMessage(f"OpenZenless v{__version__} is up to date")
                    if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                        QMessageBox.information(
                            self,
                            "No Updates Available",
                            f"You're running the latest release of OpenZenless (v{__version__}).\n"
                            f"Latest GitHub Release: v{latest}",
                        )

        def _maybe_prompt_telemetry_consent(self):
            if self._closing_app or not cfg.needs_telemetry_prompt():
                return
            self.show_telemetry_dialog()
            self._maybe_prompt_missing_tools()

        def _maybe_prompt_missing_tools(self):
            if self._closing_app or os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
                return
            # Native Rust engine covers extraction, audio, shaders, and GLB without legacy CLI/Wine.
            if rust_bridge.is_rust_accelerator_available():
                return
            missing = []
            if not cfg.CLI_EXE.is_file():
                missing.append("AnimeStudio.CLI (required for 3D character/map exports)")
            if not cfg.is_windows() and not cfg.find_wine():
                missing.append("Wine (required on Linux to run AnimeStudio.CLI)")
            if not cfg.find_blender():
                missing.append("Blender (optional, for .glb + toon shader conversion)")
            if not missing:
                return
            ans = QMessageBox.question(
                self,
                "Install Required Tools?",
                "Some export tools are not installed yet:\n\n• "
                + "\n• ".join(missing)
                + "\n\nOpen Tools & Dependencies now to install them?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if ans == QMessageBox.Yes:
                ToolsManagerDialog(self.game_root, self).exec()
                self._refresh_version_badge()

        def show_telemetry_dialog(self):
            dlg = self._TelemetryConsentDialog(self)
            dlg.exec()
            if cfg.is_telemetry_enabled():
                telemetry.send_daily_active_ping_async(app_version=__version__)

        def show_storage_manager(self):
            cbs = {
                "blender": lambda: self._enqueue_export("Install Blender Portable", lambda cb: (ensure_blender(log_cb=cb), 0)[1], category="tools", open_drawer=True),
                "wine": lambda: self._enqueue_export("Install Wine Runtime", lambda cb: (ensure_wine(log_cb=cb), 0)[1], category="tools", open_drawer=True),
                "dotnet": lambda: self._enqueue_export("Install .NET 9 SDK", lambda cb: (ensure_dotnet(log_cb=cb), 0)[1], category="tools", open_drawer=True),
                "vgmstream": lambda: self._enqueue_export("Install vgmstream-cli", lambda cb: (ensure_vgmstream(log_cb=cb), 0)[1], category="tools", open_drawer=True),
                "adb": lambda: self._enqueue_export("Install Android ADB", lambda cb: (ensure_adb(log_cb=cb), 0)[1], category="tools", open_drawer=True),
                "animestudio": lambda: self._enqueue_export("Install AnimeStudio.CLI Tools", lambda cb: (ensure_extractor_tools(log_cb=cb), 0)[1], category="tools", open_drawer=True),
            }
            self._StorageManagerDialog(
                self,
                self.game_root,
                install_callbacks=cbs,
                requeue_callback=self._requeue_history_entry,
            ).exec()

        def show_textmap_browser(self, initial_mode: str = "all", initial_query: str = ""):
            self._TextMapBrowserDialog(
                self.game_root,
                self,
                initial_mode=str(initial_mode or "all"),
                initial_query=str(initial_query or ""),
            ).exec()

        def show_quick_jump(self):
            if self._backend is not None:
                entries = list(self._backend.get_quick_jump_entries())
                dlg = self._QuickJumpDialog(entries, self)
                if dlg.exec() == QDialog.Accepted and dlg.selected_entry:
                    target = dlg.selected_entry
                    self._switch_mode(0)
                    for i in range(self.basic_cats.count()):
                        if self.basic_cats.item(i).data(Qt.UserRole) == target.get("cat"):
                            self.basic_cats.setCurrentRow(i)
                            break
                    self.basic_search.setText(str(target.get("name") or target.get("id") or ""))
                return
            entries: list[dict] = []
            for cid in sorted(self.char_blocks):
                disp = catalog.char_full_name(cid) or cid
                entries.append({"cat": "characters", "cat_label": "Character", "id": cid, "name": disp, "hay": f"{disp} {cid}".lower()})
            oz_chars = load_oz_character_index()
            if oz_chars:
                for bid, binfo in sorted(catalog.classify_bangboo(oz_chars).items()):
                    bdisp = str(binfo.get("display") or bid)
                    entries.append({"cat": "bangboo", "cat_label": "Bangboo", "id": bid, "name": bdisp, "hay": f"{bdisp} {bid}".lower()})
            for eid in sorted(self.entities_index.get("monsters") or {}):
                entries.append({"cat": "monsters", "cat_label": "Enemy", "id": eid, "name": eid, "hay": eid.lower()})
            for eid in sorted(self.entities_index.get("npcs") or {}):
                entries.append({"cat": "npcs", "cat_label": "NPC", "id": eid, "name": eid, "hay": eid.lower()})
            for eid in sorted(self.entities_index.get("weapons") or {}):
                entries.append({"cat": "weapons", "cat_label": "W-Engine/Weapon", "id": eid, "name": eid, "hay": eid.lower()})
            for eid in sorted(self.entities_index.get("props") or {}):
                entries.append({"cat": "props", "cat_label": "Prop", "id": eid, "name": eid, "hay": eid.lower()})
            for mid in sorted(self.curated_maps):
                entries.append({"cat": "maps", "cat_label": "Map", "id": mid, "name": mid, "hay": mid.lower()})
            for sid, srec in sorted((self.media_index.get("spine") or {}).items()):
                nm = str((srec or {}).get("name") or sid)
                entries.append({"cat": "spine", "cat_label": "Spine 2D", "id": sid, "name": nm, "hay": f"{nm} {sid}".lower()})
            for uk, urec in sorted((self.media_index.get("ui_sprites") or {}).items()):
                lbl = str((urec or {}).get("label") or uk)
                entries.append({"cat": "media2d", "cat_label": "UI Sprite", "id": uk, "name": lbl, "hay": f"{lbl} {uk}".lower()})
            for v in (self.audio_voices_cache or ()):
                entries.append({"cat": "audio", "kind_key": "voices", "cat_label": "Voice", "id": v["rel_path"], "name": v["stem"], "hay": f"{v['stem']} {v['rel_path']}".lower()})
            for m in ((self.audio_tracks_cache or {}).get("music_sfx") or ()):
                entries.append({"cat": "audio", "kind_key": "music_sfx", "cat_label": "Music/SFX", "id": m["id"], "name": m["name"], "hay": f"{m['name']} {m['rel_path']} {m['id']}".lower()})
            for b in ((self.audio_tracks_cache or {}).get("soundbanks") or ()):
                entries.append({"cat": "audio", "kind_key": "bnk_sfx", "cat_label": "SoundBank", "id": b["id"], "name": b["name"], "hay": f"{b['name']} {b['id']}".lower()})
            dlg = self._QuickJumpDialog(entries, self)
            if dlg.exec() == QDialog.Accepted and dlg.selected_entry:
                target = dlg.selected_entry
                if target.get("subkind") == "textmap_search":
                    self.show_textmap_browser(initial_mode="all", initial_query=str(target.get("id") or ""))
                    return
                self._switch_mode(0)
                for i in range(self.basic_cats.count()):
                    if self.basic_cats.item(i).data(Qt.UserRole) == target["cat"]:
                        self.basic_cats.setCurrentRow(i)
                        break
                kk = target.get("kind_key")
                if kk and self.basic_kind_combo.isVisible():
                    kidx = self.basic_kind_combo.findData(kk)
                    if kidx >= 0:
                        self.basic_kind_combo.setCurrentIndex(kidx)
                self.basic_search.setText(target["id"])

        def _toggle_auto_update_check(self, checked: bool):
            cfg.set_auto_update_check(checked)

        def show_about_dialog(self):
            v = cfg.collect_game_version(self.game_root)
            QMessageBox.about(
                self,
                "About OpenGacha",
                (
                    f"<h3>OpenZenless v{__version__}</h3>"
                    "<p>Native cross-platform Zenless Zone Zero asset explorer, extractor, and 3D viewer.</p>"
                    f"<p><b>Source:</b> {v['platform']} ({v['blk_count']:,} .blk) • Unity {v['unity_version']}<br>"
                    f"<b>Game Root:</b> {v['game_root']}<br>"
                    f"<b>Output Root:</b> {cfg.FINAL_ROOT}</p>"
                    "<p><a href='https://github.com/bcan77/OpenZenless'>github.com/bcan77/OpenZenless</a></p>"
                ),
            )

        def _populate_tree(self):
            self.tree.clear()
            if self.files_root.exists():
                plat = cfg.detect_build_platform(self.game_root, self.files_root)
                lbl = f"Game Files ({plat})" if plat != "Unknown" else "Game Files (Root)"
                root_item = QTreeWidgetItem(self.tree, [lbl])
                root_item.setData(0, Qt.UserRole, ("dir", str(self.files_root)))
                root_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                root_item.setExpanded(True)
                self._populate_dir_node(root_item, self.files_root)

            for pc_data in (
                self.game_root / "ZenlessZoneZero_Data",
                self.game_root / "ZenlessZoneZero Game" / "ZenlessZoneZero_Data",
                self.files_root.parent if self.files_root.name == "StreamingAssets" else Path("/nonexistent"),
            ):
                if pc_data.exists() and pc_data.name == "ZenlessZoneZero_Data":
                    pc_item = QTreeWidgetItem(self.tree, ["ZenlessZoneZero_Data (PC)"])
                    pc_item.setData(0, Qt.UserRole, ("dir", str(pc_data)))
                    pc_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                    break

            apk_dir = self.game_root / "APKs" / "extracted"
            if apk_dir.exists():
                apk_item = QTreeWidgetItem(self.tree, ["APKs (extracted)"])
                apk_item.setData(0, Qt.UserRole, ("dir", str(apk_dir)))
                apk_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)

            if self.stage_blocks:
                st_root = QTreeWidgetItem(self.tree, [f"Stages ({len(self.stage_blocks)})"])
                for st in sorted(self.stage_blocks.keys()):
                    ch = QTreeWidgetItem(st_root, [f"{st} ({len(self.stage_blocks[st])} blks)"])
                    ch.setData(0, Qt.UserRole, ("stage", st))

            if self.char_blocks:
                ch_root = QTreeWidgetItem(self.tree, [f"Characters ({len(self.char_blocks)})"])
                for cname in sorted(self.char_blocks.keys()):
                    ch = QTreeWidgetItem(ch_root, [f"{cname} ({len(self.char_blocks[cname])} blks)"])
                    ch.setData(0, Qt.UserRole, ("char", cname))

        def _populate_dir_node(self, item: QTreeWidgetItem, path: Path):
            if item.childCount() > 0:
                return
            try:
                dirs = sorted([p for p in path.iterdir() if p.is_dir()], key=lambda p: p.name.lower())
            except OSError:
                return
            for d in dirs[:400]:
                child = QTreeWidgetItem(item, [d.name])
                child.setData(0, Qt.UserRole, ("dir", str(d)))
                child.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)

        def _on_tree_expanded(self, item: QTreeWidgetItem):
            meta = item.data(0, Qt.UserRole)
            if meta and meta[0] == "dir":
                self._populate_dir_node(item, Path(meta[1]))

        def _on_tree_clicked(self, item: QTreeWidgetItem, _col: int):
            meta = item.data(0, Qt.UserRole)
            if not meta:
                return
            kind, val = meta
            if kind == "dir":
                self.open_directory(Path(val))
            elif kind == "stage":
                self._open_block_group(f"Stage: {val}", self.stage_blocks.get(val, []))
            elif kind == "char":
                self._open_block_group(f"Character: {val}", self.char_blocks.get(val, []))

        def _reload_indexes(self):
            if self._backend is not None:
                self._backend.reload_indexes()
                if self.portrait_store is not None:
                    self.portrait_store.set_game_root(self.game_root)
                self._populate_tree()
                self._populate_basic_categories()
                self._refresh_version_badge()
                return
            invalidate_index_cache()
            if hasattr(self, "portrait_store"):
                self.portrait_store.set_game_root(self.game_root)
            self.stage_blocks = self._load_stage_blocks()
            self.curated_maps = load_curated_map_index()
            self.char_blocks = self._load_char_blocks()
            self.char_names = load_character_names()
            self.entities_index = load_oz_entities_index()
            self.media_index = load_oz_media_index()
            self.audio_groups_cache = None
            self.audio_voices_cache = None
            self.audio_tracks_cache = None
            self._populate_tree()
            self._populate_basic_categories()
            self._refresh_version_badge()

        def rebuild_asset_map(self):
            if self._backend is not None:
                self._release_viewer_before_heavy_task("rebuilding asset map")
                if self._backend.rebuild_asset_map_dialog(self):
                    self._reload_indexes()
                return
            error_reporting.record_breadcrumb("Open Asset Map maintenance")
            self._release_viewer_before_heavy_task("rebuilding asset map")
            box = QMessageBox(self)
            box.setWindowTitle("Asset Map & Index Maintenance")
            box.setText("Choose how to update or verify the asset catalog indexes:")
            box.setInformativeText(
                "• Incremental Refresh: scans only changed/new .blk containers.\n"
                "• Full Rescan: clears cached scan records and rebuilds from scratch.\n"
                "• Validate & Repair: audits existing indexes and repairs leaks/deps without rescanning."
            )
            btn_inc = box.addButton("Incremental Refresh", QMessageBox.AcceptRole)
            btn_full = box.addButton("Full Rescan", QMessageBox.DestructiveRole)
            btn_val = box.addButton("Validate & Repair Indexes", QMessageBox.ActionRole)
            btn_cancel = box.addButton("Cancel", QMessageBox.RejectRole)
            box.setDefaultButton(btn_inc)
            box.exec()
            clicked = box.clickedButton()
            if clicked is None or clicked == btn_cancel:
                return
            if clicked == btn_val:
                self._run_basic_export(
                    "Validate & Repair Asset Indexes",
                    lambda cb: (validate_and_repair_indexes(game_root=self.game_root, fix=True, log_cb=cb), 0)[1],
                )
                self._reload_indexes()
                return

            has_local_blks = self.files_root.exists() and any(self.files_root.rglob("*.blk"))
            if not has_local_blks:
                QMessageBox.information(
                    self,
                    "No Local .blk Containers",
                    "No local .blk containers were found in the active Game Source.\n\n"
                    "Keeping the existing prebuilt/cached asset index intact.",
                )
                return

            force_full = clicked == btn_full
            map_dir = cfg.CACHE_DIR / "asset_map"
            to_unlink = [
                "manifest.json",
                "zzz_assets_map.json",
                "oz_maps_index.json",
                "oz_characters_index.json",
                "oz_entities_index.json",
                "oz_media_index.json",
                "character_index_auto.json",
                "stage_index_auto.json",
                "fonts_index_auto.json",
                "shaders_index_auto.json",
            ]
            if force_full:
                to_unlink.extend(["oz_index_records.jsonl", "oz_index_blk_state.json"])

            backup_dir = map_dir / "_backup_prev"
            if backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
            backed_up = False
            for fname in to_unlink:
                p = map_dir / fname
                if p.exists():
                    try:
                        backup_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(p, backup_dir / fname)
                        backed_up = True
                        p.unlink()
                    except OSError:
                        pass

            invalidate_index_cache()
            dlg_rc = AssetMapDialog(self.game_root, self).exec()
            if (dlg_rc != QDialog.Accepted or not has_asset_map(self.game_root)) and backed_up and backup_dir.exists():
                for bp in backup_dir.iterdir():
                    if bp.is_file():
                        try:
                            shutil.copy2(bp, map_dir / bp.name)
                        except OSError:
                            pass
                invalidate_index_cache()
                self.status.showMessage("Asset Map rebuild cancelled — restored previous index")
            shutil.rmtree(backup_dir, ignore_errors=True)
            self._reload_indexes()

        def choose_root_folder(self):
            if self._backend is not None:
                new_root = self._backend.open_sources_dialog(self)
                if new_root is not None:
                    self.game_root = Path(new_root)
                    self.files_root = self._backend.resolve_files_root(self.game_root)
                    self._reload_indexes()
                    if self.files_root.exists():
                        self.open_directory(self.files_root)
                return
            dlg = GameRootDialog(self.game_root, self)
            if dlg.exec() == QDialog.Accepted:
                self.game_root = dlg.selected_root
                self.files_root = cfg.resolve_files_root(self.game_root)
                error_reporting.record_breadcrumb(f"Selected workspace root ({cfg.detect_build_platform(self.game_root, self.files_root)})")
                has_blks = any(self.files_root.rglob("*.blk")) if self.files_root.exists() else False
                if not has_asset_map(self.game_root) and has_blks:
                    AssetMapDialog(self.game_root, self).exec()
                self._reload_indexes()
                if self.files_root.exists():
                    self.open_directory(self.files_root)

        def go_up(self):
            if self.current_mode == "bnk" and self.current_bnk_parent and self.current_bnk_parent.is_file():
                self.open_akpk(self.current_bnk_parent)
            elif self.current_mode in ("blk", "akpk", "bnk") and self.current_container:
                self.open_directory(self.current_container.parent)
            elif self.current_dir and self.current_dir.parent != self.current_dir:
                self.open_directory(self.current_dir.parent)

        def _on_path_entered(self):
            p = Path(self.path_bar.text().strip())
            if p.is_dir():
                self.open_directory(p)
            elif p.is_file():
                if p.suffix.lower() == ".blk":
                    self.open_blk(p)
                elif p.suffix.lower() == ".pck":
                    self.open_akpk(p)
                elif p.suffix.lower() == ".bnk":
                    self.open_bnk(p, str(p))

        def open_directory(self, path: Path):
            self.current_mode = "dir"
            self.current_dir = path
            self.current_container = None
            self.path_bar.setText(str(path))
            rows = []
            try:
                entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            except OSError as exc:
                QMessageBox.warning(self, "Read Error", str(exc))
                return
            for p in entries[:5000]:
                if p.is_dir():
                    rows.append({"name": p.name, "type": "Folder", "size": -1, "details": str(p), "path": str(p), "is_dir": True})
                else:
                    magic, _ = detect_magic(p)
                    st = p.stat()
                    rows.append({"name": p.name, "type": magic, "size": st.st_size, "details": str(p), "path": str(p), "is_dir": False})
            self._set_rows(rows)
            self.status.showMessage(f"Folder: {path} ({len(rows)} items)")

        def _open_block_group(self, label: str, blk_names: list[str]):
            self.current_mode = "group"
            self.current_container = None
            self.path_bar.setText(label)
            blocks_dir = self.files_root / ("Asb/Windows" if self._backend is not None and (self.files_root / "Asb/Windows").is_dir() else "Blocks")
            rows = []
            seen: set[str] = set()
            for bn in blk_names:
                if self._backend is not None:
                    cand_p = Path(str(bn))
                    p = cand_p if cand_p.is_file() else (blocks_dir / os.path.basename(str(bn)))
                    if not p.is_file() and self.files_root.is_dir():
                        hits = list(self.files_root.rglob(os.path.basename(str(bn))))
                        p = hits[0] if hits else p
                else:
                    p = cfg.resolve_blk_path(self.game_root, str(bn))
                disp_name = p.name if p is not None else os.path.basename(str(bn))
                key_n = str(p) if p is not None else disp_name
                if key_n in seen:
                    continue
                seen.add(key_n)
                if p is not None and p.exists():
                    magic, _ = detect_magic(p)
                    rows.append({"name": p.name, "type": magic, "size": p.stat().st_size, "details": str(p), "path": str(p), "is_dir": False})
                else:
                    cand = blocks_dir / os.path.basename(str(bn))
                    rows.append({"name": os.path.basename(str(bn)), "type": "Missing container", "size": -1, "details": str(cand), "path": str(cand), "is_dir": False})
            self._set_rows(rows)
            self.status.showMessage(f"{label} — {len(rows)} container file(s)")

        def _set_rows(self, rows: list[dict]):
            self.all_rows = rows
            types = sorted({r["type"] for r in rows})
            self.type_filter.blockSignals(True)
            self.type_filter.clear()
            self.type_filter.addItem("All Types")
            self.type_filter.addItems(types)
            self.type_filter.blockSignals(False)
            self._apply_filter()

        def _apply_filter(self):
            q = self.search_box.text().strip().lower()
            tf = self.type_filter.currentText()
            filtered = [
                r for r in self.all_rows
                if (tf == "All Types" or r["type"] == tf)
                and (not q or q in r["name"].lower() or q in r["type"].lower() or q in r.get("details", "").lower())
            ]
            self.table.setSortingEnabled(False)
            self.table.setRowCount(len(filtered))
            for i, r in enumerate(filtered):
                it_name = QTableWidgetItem(r["name"])
                it_name.setData(Qt.UserRole, r)
                if r.get("is_dir"):
                    it_name.setForeground(QColor("#fbbf24"))
                elif r["type"].startswith("ZZZ BLK"):
                    it_name.setForeground(QColor("#f5d800"))
                elif r["type"].startswith("Wwise"):
                    it_name.setForeground(QColor("#34d399"))
                it_type = QTableWidgetItem(r["type"])
                it_size = QTableWidgetItem(human_size(r["size"]))
                it_size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                it_det = QTableWidgetItem(r.get("details", ""))
                self.table.setItem(i, 0, it_name)
                self.table.setItem(i, 1, it_type)
                self.table.setItem(i, 2, it_size)
                self.table.setItem(i, 3, it_det)
            self.table.setSortingEnabled(True)

        def _selected_row(self) -> dict | None:
            sel = self.table.selectedItems()
            if not sel:
                return None
            it = self.table.item(sel[0].row(), 0)
            return it.data(Qt.UserRole) if it else None

        def _on_table_selection(self):
            r = self._selected_row()
            if not r:
                self.btn_open_view.setEnabled(False)
                self.btn_export.setEnabled(False)
                self.btn_preview_tex.setVisible(False)
                self.btn_preview_tex.setEnabled(False)
                return
            p = Path(r["path"])
            self.btn_open_view.setEnabled(True)
            self.btn_export.setEnabled(self.current_mode in ("blk", "akpk", "bnk") or p.is_file())
            is_blk_tex = (
                self.current_mode == "blk"
                and r["type"] in ("Texture2D", "Sprite")
                and (rust_bridge.is_rust_accelerator_available() or (self._game_id == "zzz" and cfg.can_run_cli()))
            )
            self.btn_preview_tex.setVisible(is_blk_tex)
            self.btn_preview_tex.setEnabled(is_blk_tex)

            if self.current_mode in ("dir", "group") and p.is_file():
                ext = p.suffix.lower()
                if ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
                    pix = QPixmap(str(p))
                    if not pix.isNull():
                        self.preview_info.setText(f"{p.name} — {pix.width()} x {pix.height()} px")
                        self.preview_img.setPixmap(pix.scaled(480, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                        self.tabs.setCurrentIndex(1)
                if ext in (".txt", ".json", ".md", ".xml", ".ini", ".cfg", ".log", ".py", ".sh", ".csv", ".yaml", ".yml"):
                    try:
                        self.props_view.setPlainText(p.read_text(encoding="utf-8", errors="replace")[:200_000])
                    except Exception as exc:
                        self.props_view.setPlainText(f"Failed to read file: {exc}")
                else:
                    magic, head = detect_magic(p)
                    info = [
                        f"File: {p.name}",
                        f"Path: {p}",
                        f"Size: {p.stat().st_size:,} bytes ({human_size(p.stat().st_size)})",
                        f"Detected Format: {magic}",
                        f"Magic Hex (16B): {' '.join(f'{b:02X}' for b in head[:16])}",
                    ]
                    if ext == ".pck" and head[:4] == b"AKPK":
                        ak = parse_akpk(p)
                        info.append(f"AKPK Version: {ak.get('version')}, Header Size: {ak.get('header_size')}")
                        info.append(f"Embedded Audio Entries: {len(ak.get('entries', []))}")
                    self.props_view.setPlainText("\n".join(info))
                self.hex_file = p
                self._load_hex_chunk(0)
            elif self.current_mode == "blk" and p.is_file():
                try:
                    self.props_view.setPlainText(p.read_text(encoding="utf-8", errors="replace")[:200_000])
                except Exception as exc:
                    self.props_view.setPlainText(f"Failed to read JSON: {exc}")
                self.hex_file = p
                self._load_hex_chunk(0)
            elif self.current_mode == "akpk":
                info = [
                    f"Entry: {r['name']}",
                    f"Type: {r['type']}",
                    f"ID: {r.get('id')}",
                    f"Offset in .pck: 0x{r['offset']:X} ({r['offset']:,})",
                    f"Size: {r['size']:,} bytes ({human_size(r['size'])})",
                    f"Language ID: {r.get('lang_id')}",
                ]
                if r["type"] == "Wwise BNK":
                    info.append("Hint: Double-click or click Open/View to inspect embedded DIDX/DATA WEM streams.")
                self.props_view.setPlainText("\n".join(info))
                if self.current_container and self.current_container.exists():
                    self.hex_file = self.current_container
                    self._load_hex_chunk(r["offset"])
            elif self.current_mode == "bnk":
                info = [
                    f"Embedded WEM: {r['name']}",
                    f"WEM ID: {r.get('id')}",
                    f"Offset in .bnk: 0x{r['offset']:X} ({r['offset']:,})",
                    f"Size: {r['size']:,} bytes ({human_size(r['size'])})",
                ]
                self.props_view.setPlainText("\n".join(info))
                if self.current_container and self.current_container.exists():
                    self.hex_file = self.current_container
                    self._load_hex_chunk(self.current_bnk_parent_offset + r["offset"])

        def open_selected_item(self):
            r = self._selected_row()
            if not r:
                return
            p = Path(r["path"])
            if r.get("is_dir"):
                self.open_directory(p)
            elif self.current_mode == "akpk" and r["type"] == "Wwise BNK" and self.current_container and self.current_container.is_file():
                with self.current_container.open("rb") as fh:
                    fh.seek(r["offset"])
                    raw_bnk = fh.read(r["size"])
                self.open_bnk(
                    raw_bnk,
                    f"{self.current_container} :: {r['name']}",
                    parent_pck=self.current_container,
                    parent_offset=r["offset"],
                )
            elif p.is_file() and p.suffix.lower() in self._container_exts and self.current_mode in ("dir", "group"):
                self.open_blk(p)
            elif p.is_file() and p.suffix.lower() == ".pck" and self.current_mode == "dir":
                self.open_akpk(p)
            elif p.is_file() and p.suffix.lower() == ".bnk" and self.current_mode == "dir":
                self.open_bnk(p, str(p))
            elif self.current_mode == "blk" and r["type"] in ("Texture2D", "Sprite"):
                self.preview_selected_texture()
            elif p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
                self.tabs.setCurrentIndex(1)
            elif p.is_file() and p.suffix.lower() in (".txt", ".json", ".md", ".xml", ".ini", ".cfg", ".log", ".py", ".sh", ".csv", ".yaml", ".yml"):
                self.tabs.setCurrentIndex(0)
            else:
                self.tabs.setCurrentIndex(2)

        def _on_table_double_click(self, _item: QTableWidgetItem):
            self.open_selected_item()

        def _load_hex_chunk(self, offset: int):
            if not self.hex_file or not self.hex_file.is_file():
                return
            self.hex_offset = max(0, offset)
            self.hex_offset_edit.setText(f"0x{self.hex_offset:X}")
            try:
                with self.hex_file.open("rb") as fh:
                    fh.seek(self.hex_offset)
                    chunk = fh.read(4096)
                self.hex_view.setPlainText(format_hex_dump(chunk, self.hex_offset))
            except OSError as exc:
                self.hex_view.setPlainText(f"Hex read error: {exc}")

        def _jump_hex_offset(self):
            s = self.hex_offset_edit.text().strip()
            try:
                off = int(s, 16) if s.lower().startswith("0x") else int(s)
                self._load_hex_chunk(off)
            except ValueError:
                QMessageBox.warning(self, "Invalid Offset", f"Could not parse offset: {s}")

        def open_akpk(self, pck_path: Path):
            parsed = parse_akpk(pck_path)
            if parsed.get("error"):
                QMessageBox.warning(self, "AKPK Parse Error", parsed["error"])
                return
            self.current_mode = "akpk"
            self.current_container = pck_path
            self.current_bnk_bytes = None
            self.current_bnk_parent = None
            self.current_bnk_parent_offset = 0
            self.path_bar.setText(str(pck_path))
            rows = [{
                "name": e["name"],
                "type": e["type"],
                "size": e["size"],
                "details": f"offset=0x{e['offset']:X} lang={e['lang_id']}",
                "path": str(pck_path),
                "offset": e["offset"],
                "id": e["id"],
                "lang_id": e["lang_id"],
            } for e in parsed["entries"]]
            self._set_rows(rows)
            self.status.showMessage(f"AKPK: {pck_path.name} — {len(rows)} embedded audio entries")

        def open_bnk(self, bnk_source: Path | bytes, label: str, parent_pck: Path | None = None, parent_offset: int = 0):
            raw = bnk_source.read_bytes() if isinstance(bnk_source, Path) else bnk_source
            parsed = parse_bnk(raw)
            if parsed.get("error"):
                QMessageBox.warning(self, "BNK Parse Error", parsed["error"])
                return
            self.current_mode = "bnk"
            self.current_bnk_bytes = raw
            self.current_bnk_parent = parent_pck
            self.current_bnk_parent_offset = parent_offset
            self.current_container = parent_pck or (bnk_source if isinstance(bnk_source, Path) else None)
            self.path_bar.setText(label)
            rows = [{
                "name": e["name"],
                "type": e["type"],
                "size": e["size"],
                "details": f"bnk_id={parsed.get('bank_id')} chunks={','.join(parsed.get('chunks', []))} offset=0x{e['offset']:X}",
                "path": str(self.current_container or label),
                "offset": e["offset"],
                "id": e["id"],
            } for e in parsed["entries"]]
            self._set_rows(rows)
            self.status.showMessage(f"BNK SoundBank ({len(rows)} embedded WEM streams)")

        def load_selected_blk(self):
            r = self._selected_row()
            if r and Path(r["path"]).suffix.lower() in self._container_exts:
                self.open_blk(Path(r["path"]))

        def open_blk(self, blk_path: Path):
            self.progress.setRange(0, 0)
            self.progress.setVisible(True)
            self.status.showMessage(f"Loading {blk_path.name} via opengacha-rs ({self._rust_game_id})...")
            w = BlkInspectWorker(blk_path, game_id=self._rust_game_id)
            w.finished_ok.connect(self._on_blk_loaded)
            w.failed.connect(self._on_worker_error)
            self._track_worker(w)
            w.start()

        def _on_blk_loaded(self, blk_str: str, rows: list, _log: str):
            self.progress.setVisible(False)
            blk_path = Path(blk_str)
            self.current_mode = "blk"
            self.current_container = blk_path
            self.path_bar.setText(blk_str)
            for r in rows:
                r["details"] = f"{blk_path.name} :: {r['type']}"
            self._set_rows(rows)
            self.status.showMessage(f"Loaded {blk_path.name}: {len(rows)} assets")

        def preview_selected_texture(self):
            r = self._selected_row()
            if not r or not self.current_container:
                return
            self.progress.setRange(0, 0)
            self.progress.setVisible(True)
            self.status.showMessage(f"Decoding {r['name']}...")
            w = AssetConvertWorker(self.current_container, r["type"], r["name"], game_id=self._rust_game_id)
            w.finished_ok.connect(self._on_tex_ready)
            w.failed.connect(self._on_worker_error)
            self._track_worker(w)
            w.start()

        def _on_tex_ready(self, img_path: str, _log: str):
            self.progress.setVisible(False)
            pix = QPixmap(img_path)
            if pix.isNull():
                self.preview_info.setText(f"Extracted {img_path}, but QPixmap could not decode it.")
                return
            self.preview_info.setText(f"{Path(img_path).name} — {pix.width()} x {pix.height()} px")
            self.preview_img.setPixmap(pix.scaled(460, 460, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.tabs.setCurrentIndex(1)
            self.status.showMessage(f"Previewed {Path(img_path).name}")

        def export_selected_item(self):
            r = self._selected_row()
            if not r:
                return
            out_dir = QFileDialog.getExistingDirectory(self, "Select Export Destination", str(cfg.FINAL_ROOT))
            if not out_dir:
                return
            dest_root = Path(out_dir)
            if self.current_mode == "akpk" and self.current_container:
                dest = dest_root / r["name"]
                with self.current_container.open("rb") as src:
                    src.seek(r["offset"])
                    dest.write_bytes(src.read(r["size"]))
                self.status.showMessage(f"Exported {dest}")
            elif self.current_mode == "bnk" and self.current_bnk_bytes is not None:
                dest = dest_root / r["name"]
                dest.write_bytes(self.current_bnk_bytes[r["offset"] : r["offset"] + r["size"]])
                self.status.showMessage(f"Extracted BNK WEM -> {dest}")
            elif self.current_mode == "blk" and self.current_container:
                shutil.copy2(r["path"], dest_root / Path(r["path"]).name)
                self.status.showMessage(f"Copied JSON to {dest_root}")
            else:
                p = Path(r["path"])
                if p.is_file():
                    shutil.copy2(p, dest_root / p.name)
                    self.status.showMessage(f"Copied {p.name} to {dest_root}")

        def open_batch_export_dialog(self):
            self._release_viewer_before_heavy_task("starting export")
            if self._backend is not None:
                cats = list(self._backend.get_batch_categories())
                dlg = QDialog(self)
                dlg.setWindowTitle(f"Batch Export — {self._backend.display_name}")
                dlg.resize(480, 340)
                blay = QVBoxLayout(dlg)
                blay.setContentsMargins(16, 14, 16, 14)
                blay.setSpacing(10)
                blay.addWidget(QLabel(f"Queue batch exports for <b>{self._backend.display_name}</b>:"))
                cat_combo = QComboBox()
                for c_key, c_lbl, c_items in cats:
                    cat_combo.addItem(f"{c_lbl} ({len(c_items)})", (c_key, c_items))
                blay.addWidget(cat_combo)
                chk_sh = QCheckBox("Export Shaders && Materials")
                blay.addWidget(chk_sh)
                out_lbl = QLabel(f"Destination: {self._get_default_export_dir()}")
                out_lbl.setWordWrap(True)
                out_lbl.setStyleSheet("color:#8f8f99; font-size:11px;")
                blay.addWidget(out_lbl)
                blay.addStretch()
                brow = QHBoxLayout()
                brow.addStretch()
                b_cancel = QPushButton("Cancel")
                b_cancel.clicked.connect(dlg.reject)
                b_go = EndfieldActionButton("QUEUE BATCH", variant="primary", chamfer=8)
                b_go.clicked.connect(dlg.accept)
                brow.addWidget(b_cancel)
                brow.addWidget(b_go)
                blay.addLayout(brow)
                if dlg.exec() == QDialog.Accepted and cat_combo.currentData():
                    _ck, c_items = cat_combo.currentData()
                    out_dir = self._get_default_export_dir()
                    for idx, row_d in enumerate(c_items, 1):
                        title, fn = self._make_basic_primary_task(
                            row_d, out_dir,
                            export_shaders=chk_sh.isChecked(),
                            toon_blend=False,
                            extract_bnk=True,
                        )
                        self._enqueue_export(f"[{idx}/{len(c_items)}] {title}", fn, category=str(row_d.get("cat") or ""), dest_dir=out_dir, item_id=str(row_d.get("id") or ""))
                return
            dlg = ExportDialog(self)
            dlg.exec()

        def closeEvent(self, event):
            counts = self.task_queue.counts() if hasattr(self, "task_queue") else {"active": 0}
            if counts.get("active", 0) > 0 and not self._closing_app:
                reply = QMessageBox.question(
                    self,
                    "Exports in Progress",
                    f"{counts['active']} queued/running export task(s) are still active.\n\nCancel active tasks and exit OpenGacha?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    event.ignore()
                    return
            self._closing_app = True
            self._stop_audio_preview()
            cancel_active_exports()
            if hasattr(self, "task_queue"):
                self.task_queue.shutdown(wait_timeout=3.0)
            for w in list(self.workers):
                _retire_thread(w, wait_ms=2500)
            if self.viewer_widget is not None:
                self.viewer_widget.shutdown()
            super().closeEvent(event)

        def _on_worker_error(self, msg: str):
            self.progress.setVisible(False)
            self.status.showMessage("Error")
            rep = error_reporting.capture_error_report(
                title="Background worker failed",
                message=msg,
                context="worker",
                details=msg,
            )
            if cfg.is_auto_error_reporting_enabled() and not rep.get("deduplicated") and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                self._present_error_report(rep)
            else:
                QMessageBox.warning(self, "BlkExplorer Error", msg)

    cfg.ensure_stdio_handles()
    cfg.configure_gpu_env()
    safe_gl = cfg.should_use_safe_opengl()
    from PySide6.QtGui import QSurfaceFormat
    if safe_gl:
        QApplication.setAttribute(Qt.AA_UseSoftwareOpenGL, True)
    fmt = QSurfaceFormat()
    fmt.setRenderableType(QSurfaceFormat.OpenGL)
    fmt.setProfile(QSurfaceFormat.CompatibilityProfile)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(0 if safe_gl else 4)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)
    def _build_explorer_window(root_path: Path, *, return_to_launcher_cb=None) -> BlkExplorerWindow:
        should_index = True
        if not cfg.has_saved_game_root() or not cfg.is_valid_game_root(root_path):
            dlg = GameRootDialog(root_path)
            if dlg.exec() == QDialog.Accepted:
                root_path = dlg.selected_root
            else:
                should_index = False
        if should_index and not has_asset_map(root_path) and cfg.is_valid_game_root(root_path):
            AssetMapDialog(root_path).exec()
        return BlkExplorerWindow(root_path, return_to_launcher_cb=return_to_launcher_cb)

    def _run_standalone(app, root_path: Path):
        active_win: list[BlkExplorerWindow | None] = [None]
        app_closing = [False]
        err_sigs = _ErrorReportSignals(app)

        def _dispatch_error_report(rep: dict):
            if app_closing[0]:
                return
            w_ref = active_win[0]
            if w_ref is not None:
                w_ref._present_error_report(rep)
            elif os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                ErrorReportDialog(rep).exec()

        err_sigs.report_ready.connect(_dispatch_error_report, Qt.QueuedConnection)
        error_reporting.install_global_error_hooks(on_report=err_sigs.report_ready.emit, include_qt=True)

        try:
            win = _build_explorer_window(root_path)
            active_win[0] = win
            win.show()
            win.raise_()
            win.activateWindow()
            rc = app.exec()
        except Exception as exc:
            import traceback

            tb = traceback.format_exc()
            log_p = cfg.env_path_any("OPENGACHA_LAUNCH_LOG", "OPENZENLESS_LAUNCH_LOG") or (cfg.DATA_DIR / "launch.log")
            try:
                log_p.parent.mkdir(parents=True, exist_ok=True)
                with log_p.open("a", encoding="utf-8", errors="replace") as fh:
                    fh.write(f"\n[run_gui fatal] {exc}\n{tb}\n")
            except Exception:
                pass
            rep = error_reporting.report_handled_error(
                exc_info=exc,
                title="OpenGacha startup failed",
                message=str(exc),
                context="startup",
                details=tb,
                wait_for_telemetry=True,
            )
            rep_note = f"\nCrash report: {rep.get('md_path')}" if rep.get("md_path") else ""
            if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                QMessageBox.critical(None, "OpenGacha Startup Error", f"Failed to start OpenGacha:\n{exc}\n\nLog: {log_p}{rep_note}")
            sys.exit(1)
        app_closing[0] = True
        win._closing_app = True
        for th in list(_detached_threads):
            if th.isRunning():
                th.wait(5000)
        sys.exit(rc)

    if os.environ.get("_OG_BUILD_ONLY") == "1":
        if os.environ.get("_OG_BACKEND_MODE") == "1":
            return BlkExplorerWindow
        return _build_explorer_window, BlkExplorerWindow

    if cfg.is_windows():
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OpenGacha.App")
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("OpenGacha")
    app.setDesktopFileName("OpenGacha")
    if cfg.LOGO_ICON.is_file():
        app.setWindowIcon(QIcon(str(cfg.LOGO_ICON)))
    configure_low_ram_qt(app)
    app.setStyleSheet(DARK_QSS)
    _run_standalone(app, root_path)


def open_zzz_explorer(app, root_path: Path, *, return_to_launcher_cb=None):
    """Build, show, and return the ZZZ `BlkExplorerWindow` inside an existing `QApplication`."""
    os.environ["_OG_BUILD_ONLY"] = "1"
    try:
        build_fn, _cls = launch_gui(root_path)
    finally:
        os.environ.pop("_OG_BUILD_ONLY", None)
    configure_low_ram_qt(app)
    app.setStyleSheet(ENDFIELD_QSS)
    win = build_fn(root_path, return_to_launcher_cb=return_to_launcher_cb)
    win.show()
    win.raise_()
    win.activateWindow()
    return win


def build_game_explorer_window(backend, *, return_to_launcher_cb=None):
    """Construct (without showing) the real cloned `BlkExplorerWindow` configured for `backend`."""
    os.environ["_OG_BUILD_ONLY"] = "1"
    os.environ["_OG_BACKEND_MODE"] = "1"
    try:
        cls = launch_gui(backend.get_game_root() or Path.home())
    finally:
        os.environ.pop("_OG_BUILD_ONLY", None)
        os.environ.pop("_OG_BACKEND_MODE", None)
    init_root = backend.get_game_root() or Path.home()
    return cls(init_root, return_to_launcher_cb=return_to_launcher_cb, backend=backend)


def open_game_explorer(app, backend, *, return_to_launcher_cb=None):
    """Build, show, and return the real cloned `BlkExplorerWindow` bound to `backend`."""
    configure_low_ram_qt(app)
    app.setStyleSheet(ENDFIELD_QSS)
    win = build_game_explorer_window(backend, return_to_launcher_cb=return_to_launcher_cb)
    win.show()
    win.raise_()
    win.activateWindow()
    return win
