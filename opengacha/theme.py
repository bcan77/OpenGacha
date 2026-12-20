"""Arknights: Endfield industrial-tactical Qt theme, pure-QPainter vector kit & low-RAM helpers."""
from __future__ import annotations

import ctypes
import os
from collections import OrderedDict
from pathlib import Path

ENDFIELD_COLORS: dict[str, str] = {
    "bg_void": "#09090b",
    "bg_canvas": "#0d0d0f",
    "bg_surface": "#141417",
    "bg_elevated": "#1c1c20",
    "bg_hover": "#25252b",
    "border": "#292930",
    "border_strong": "#3f3f48",
    "accent": "#f5d800",
    "accent_hover": "#ffea3b",
    "accent_dim": "#292508",
    "accent_ink": "#0d0d0f",
    "paper": "#f2f2ee",
    "text": "#ecece8",
    "text_muted": "#8f8f99",
    "text_dim": "#5e5e68",
    "ok": "#22c55e",
    "info": "#38bdf8",
    "warn": "#f59e0b",
    "err": "#ef4444",
}

# Authentic Arknights: Endfield inspired industrial-tactical QSS:
# neutral carbon/graphite chassis, stark off-white readouts, razor-sharp 0px geometry,
# single acid-yellow signal accent, and zero blur/shadow overhead.
ENDFIELD_QSS = """
QMainWindow, QWidget, QDialog {
    background-color: #0d0d0f;
    color: #ecece8;
    font-family: "Inter", "Segoe UI", "Noto Sans", sans-serif;
    font-size: 12px;
}
QLabel {
    background: transparent;
    color: #ecece8;
}
#headerBanner, #launcherTopBar {
    background-color: #141417;
    border-bottom: 1px solid #292930;
}
QFrame#modeTabs {
    background-color: #09090b;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 0px;
}
QPushButton#modeBtn {
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 6px 14px;
    color: #a8a8b2;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-weight: 700;
    font-size: 10px;
    letter-spacing: 0.6px;
}
QPushButton#modeBtn:hover {
    color: #f2f2ee;
    background-color: #1c1c20;
}
QPushButton#modeBtn:checked {
    background-color: #1c1c20;
    color: #f5d800;
    border-bottom: 2px solid #f5d800;
}
QPushButton#gamesBackBtn {
    background-color: #1c1c20;
    border: 1px solid #3f3f48;
    border-radius: 0px;
    padding: 5px 10px;
    color: #f2f2ee;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.5px;
}
QPushButton#gamesBackBtn:hover {
    border-color: #f5d800;
    color: #f5d800;
    background-color: #25252b;
}
QToolButton#menuBtn {
    background-color: #1c1c20;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 4px 10px;
    color: #ecece8;
    font-weight: 700;
    font-size: 13px;
}
QToolButton#menuBtn:hover {
    background-color: #25252b;
    border-color: #f5d800;
    color: #f5d800;
}
QToolButton#menuBtn::menu-indicator { image: none; width: 0px; }
QMenu {
    background-color: #141417;
    border: 1px solid #3f3f48;
    border-radius: 0px;
    padding: 3px;
    color: #ecece8;
}
QMenu::item {
    padding: 6px 20px 6px 12px;
    border-radius: 0px;
    border-left: 2px solid transparent;
}
QMenu::item:selected {
    background-color: #292508;
    color: #f5d800;
    border-left: 2px solid #f5d800;
}
QMenu::separator { height: 1px; background: #292930; margin: 4px 6px; }
QMenu::indicator {
    width: 12px; height: 12px; border-radius: 0px;
    border: 1px solid #3f3f48; background-color: #09090b;
    margin-left: 6px;
}
QMenu::indicator:checked {
    background-color: #f5d800; border-color: #f5d800;
}
QPushButton#statusPill {
    background-color: #1c1c20;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 2px 9px;
    color: #8f8f99;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
}
QPushButton#statusPill:hover {
    border-color: #f5d800;
    color: #f5d800;
    background-color: #25252b;
}
QLabel#statusVerLbl {
    color: #5e5e68;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    padding: 0 4px;
}
QLabel#telemetryChip {
    background-color: #09090b;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 3px 8px;
    color: #8f8f99;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
}
QLabel#sectionIndex {
    color: #f5d800;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #09090b;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 5px 10px;
    color: #ecece8;
    min-height: 20px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #f5d800;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    border: none;
    border-left: 1px solid #292930;
    width: 24px;
    background-color: #141417;
}
QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #c9c9d2;
}
QComboBox::down-arrow:hover {
    border-top-color: #f5d800;
}
QComboBox QAbstractItemView {
    background-color: #141417;
    border: 1px solid #3f3f48;
    border-radius: 0px;
    color: #ecece8;
    selection-background-color: #292508;
    selection-color: #f5d800;
}
QSpinBox::up-button, QSpinBox::down-button {
    background-color: #1c1c20;
    border-left: 1px solid #292930;
    border-radius: 0px;
    width: 18px;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background-color: #25252b; }
QCheckBox { spacing: 8px; color: #ecece8; }
QCheckBox:disabled { color: #5e5e68; }
QCheckBox::indicator {
    width: 13px; height: 13px; border-radius: 0px;
    border: 1px solid #3f3f48; background-color: #09090b;
}
QCheckBox::indicator:hover { border-color: #f5d800; }
QCheckBox::indicator:checked {
    background-color: #f5d800; border-color: #f5d800;
}
QCheckBox::indicator:disabled {
    border-color: #292930; background-color: #141417;
}
QPushButton {
    background-color: #1c1c20;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 5px 12px;
    color: #ecece8;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #25252b;
    border-color: #f5d800;
    color: #f2f2ee;
}
QPushButton:pressed { background-color: #141417; }
QPushButton#viewerBtn {
    padding: 4px 8px;
    font-size: 11px;
    border-radius: 0px;
}
QToolButton#sceneMenuBtn {
    background-color: #1c1c20;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 4px 9px;
    color: #ecece8;
    font-size: 11px;
    font-weight: 600;
}
QToolButton#sceneMenuBtn:hover {
    background-color: #25252b;
    border-color: #f5d800;
    color: #f5d800;
}
QToolButton#sceneMenuBtn::menu-indicator { image: none; width: 0px; }
QPushButton:checked {
    background-color: #292508;
    border: 1px solid #f5d800;
    color: #f5d800;
    font-weight: 700;
}
QPushButton:checked:hover {
    background-color: #36310b;
    border-color: #ffea3b;
    color: #ffea3b;
}
QPushButton:disabled {
    color: #5e5e68;
    background-color: #141417;
    border-color: #222228;
}
QPushButton#primaryBtn {
    background-color: #f5d800;
    border: 1px solid #f5d800;
    border-radius: 0px;
    color: #0d0d0f;
    font-weight: 800;
    padding: 6px 14px;
}
QPushButton#primaryBtn:hover {
    background-color: #ffea3b;
    border-color: #ffea3b;
    color: #0d0d0f;
}
QPushButton#primaryBtn:disabled {
    background-color: #1c1c20;
    border-color: #292930;
    color: #5e5e68;
}
QGroupBox {
    border: 1px solid #292930;
    border-radius: 0px;
    margin-top: 8px;
    padding-top: 10px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
    color: #8f8f99;
}
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 5px; }
QFrame#sourceCard {
    background-color: #141417;
    border: 1px solid #292930;
    border-left: 3px solid #3f3f48;
    border-radius: 0px;
}
QFrame#sourceCard:hover {
    border-color: #f5d800;
    border-left: 3px solid #f5d800;
}
QFrame#gameCard, QFrame#gameCardSelected, QFrame#launcherHero, QFrame#detailHero {
    background: transparent;
    border: none;
    border-radius: 0px;
}
QFrame#statCard {
    background-color: #141417;
    border: 1px solid #292930;
    border-top: 2px solid #3f3f48;
    border-radius: 0px;
}
QFrame#installerPanel {
    background-color: #141417;
    border: 1px solid #292930;
    border-radius: 0px;
}
QFrame#expansionSlot {
    background-color: #101013;
    border: 1px dashed #2e2e36;
    border-radius: 0px;
}
QFrame#componentRow {
    background-color: #111114;
    border: 1px solid #222228;
    border-radius: 0px;
}
QLabel#badgePill {
    border-radius: 0px;
    padding: 2px 6px;
    font-size: 9px;
    font-weight: 800;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    letter-spacing: 0.4px;
}
QLabel#countPill {
    color: #f2f2ee;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
    background-color: #1c1c20;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 2px 7px;
}
QPushButton#queueBtn {
    background-color: #1c1c20;
    border: 1px solid #292930;
    border-radius: 0px;
    padding: 5px 10px;
    color: #ecece8;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
}
QPushButton#queueBtn:hover { border-color: #f5d800; color: #f5d800; }
QPushButton#queueBtnActive {
    background-color: #292508;
    border: 1px solid #f5d800;
    border-radius: 0px;
    padding: 5px 10px;
    color: #f5d800;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 800;
}
QFrame#queueDrawer {
    background-color: #0d0d0f;
    border-top: 1px solid #292930;
    border-radius: 0px;
}
QFrame#outputStrip {
    background-color: #141417;
    border: 1px solid #292930;
    border-radius: 0px;
}
QFrame#toastBanner {
    background-color: #141417;
    border: 1px solid #292930;
    border-left: 3px solid #f5d800;
    border-radius: 0px;
}
QProgressBar {
    background-color: #09090b;
    border: 1px solid #292930;
    border-radius: 0px;
    text-align: center;
    color: #f2f2ee;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    min-height: 14px;
}
QProgressBar::chunk {
    background-color: #f5d800;
}
QListWidget#categoryNav {
    background-color: #141417;
    border: 1px solid #292930;
    border-radius: 0px;
    outline: 0;
}
QListWidget#categoryNav::item {
    padding: 7px 10px;
    border-left: 3px solid transparent;
    border-bottom: 1px solid #1d1d22;
    color: #b4b4be;
    font-weight: 600;
}
QListWidget#categoryNav::item:hover {
    background-color: #1c1c20;
    color: #f2f2ee;
}
QListWidget#categoryNav::item:selected {
    background-color: #211f0e;
    color: #f5d800;
    border-left: 3px solid #f5d800;
    font-weight: 700;
}
QTreeWidget, QListWidget, QTableWidget, QPlainTextEdit, QTextBrowser {
    background-color: #09090b;
    border: 1px solid #292930;
    border-radius: 0px;
    alternate-background-color: #101013;
    gridline-color: #1e1e24;
    selection-background-color: #292508;
    selection-color: #f5d800;
    outline: 0;
}
QListWidget::item, QTreeWidget::item { padding: 3px 4px; }
QTreeWidget::item:selected, QTableWidget::item:selected {
    background-color: #292508;
    color: #f5d800;
}
QHeaderView::section {
    background-color: #141417;
    color: #8f8f99;
    border: none;
    border-right: 1px solid #292930;
    border-bottom: 1px solid #292930;
    padding: 6px 10px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.4px;
}
QTabWidget::pane {
    border: 1px solid #292930;
    border-radius: 0px;
    background-color: #09090b;
}
QTabBar::tab {
    background-color: #141417;
    color: #8f8f99;
    padding: 6px 14px;
    border: 1px solid #292930;
    border-bottom: none;
    border-radius: 0px;
    margin-right: 2px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-weight: 700;
    font-size: 10px;
}
QTabBar::tab:selected {
    background-color: #09090b;
    color: #f5d800;
    border-top: 2px solid #f5d800;
}
QSplitter::handle {
    background-color: #222228;
    width: 2px;
    height: 2px;
}
QSplitter::handle:hover {
    background-color: #f5d800;
}
QSlider::groove:horizontal {
    background: #09090b;
    border: 1px solid #292930;
    height: 6px;
    border-radius: 0px;
}
QSlider::sub-page:horizontal {
    background: #f5d800;
    height: 6px;
    border-radius: 0px;
}
QSlider::handle:horizontal {
    background: #f2f2ee;
    border: 1px solid #0d0d0f;
    width: 10px;
    margin: -4px 0;
    border-radius: 0px;
}
QSlider::handle:horizontal:hover {
    background: #f5d800;
}
QStatusBar {
    background-color: #141417;
    border-top: 1px solid #292930;
    color: #8f8f99;
    padding: 2px 6px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    font-size: 10px;
}
QStatusBar::item { border: none; }
QScrollBar:vertical { background: #09090b; width: 7px; border-radius: 0px; }
QScrollBar::handle:vertical { background: #33333c; min-height: 24px; border-radius: 0px; }
QScrollBar::handle:vertical:hover { background: #f5d800; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar:horizontal { background: #09090b; height: 7px; border-radius: 0px; }
QScrollBar::handle:horizontal { background: #33333c; min-width: 24px; border-radius: 0px; }
QScrollBar::handle:horizontal:hover { background: #f5d800; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
"""


class BoundedPixmapCache(OrderedDict):
    """Drop-in dict-like LRU cache keeping UI pixmap memory strictly bounded."""

    def __init__(self, max_items: int = 256):
        super().__init__()
        self.max_items = max(16, int(max_items))

    def __getitem__(self, key):
        val = super().__getitem__(key)
        self.move_to_end(key)
        return val

    def get(self, key, default=None):
        if key in self:
            self.move_to_end(key)
            return super().__getitem__(key)
        return default

    def __setitem__(self, key, value):
        if key in self:
            self.move_to_end(key)
        super().__setitem__(key, value)
        while len(self) > self.max_items:
            self.popitem(last=False)

    def put(self, key, value):
        self[key] = value


def configure_low_ram_qt(_app=None, *, pixmap_cache_kb: int = 24 * 1024) -> None:
    """Cap Qt's internal global QPixmapCache to keep the launcher & studio lean."""
    try:
        from PySide6.QtGui import QPixmapCache

        QPixmapCache.setCacheLimit(max(1024, int(pixmap_cache_kb)))
    except Exception:
        pass


def load_cropped_pixmap(
    path: Path | str,
    *,
    max_height: int = 0,
    max_width: int = 0,
    trim_transparent: bool = False,
):
    """Load an image, optionally trim transparent borders, downscale immediately, and drop full-res copy."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPixmap

    p = Path(path)
    if not p.is_file():
        return QPixmap()

    if trim_transparent:
        try:
            from PIL import Image

            with Image.open(p) as pil_im:
                rgba = pil_im.convert("RGBA")
                bbox = rgba.getbbox()
                if bbox:
                    rgba = rgba.crop(bbox)
                raw = rgba.tobytes("raw", "RGBA")
                qimg = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format_RGBA8888).copy()
        except Exception:
            qimg = QImage(str(p))
    else:
        qimg = QImage(str(p))

    if qimg.isNull():
        return QPixmap()

    if max_height > 0 and qimg.height() > max_height:
        qimg = qimg.scaledToHeight(max_height, Qt.SmoothTransformation)
    if max_width > 0 and qimg.width() > max_width:
        qimg = qimg.scaledToWidth(max_width, Qt.SmoothTransformation)
    return QPixmap.fromImage(qimg)


def get_process_rss_mb() -> float:
    """Return current process resident memory (RSS) in MiB using pure stdlib."""
    if os.name == "nt":
        try:
            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_uint32),
                    ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            proc = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(proc, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize / (1024.0 * 1024.0)
        except Exception:
            return 0.0
        return 0.0
    try:
        status_p = Path("/proc/self/status")
        if status_p.is_file():
            for line in status_p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return kb / 1024.0
    except Exception:
        pass
    try:
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss / 1024.0
    except Exception:
        return 0.0


def _make_chamfer_polygon(w: float, h: float, cut: float, inset: float = 0.5):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPolygonF

    c = max(0.0, min(float(cut), min(w, h) * 0.45))
    return QPolygonF([
        QPointF(inset, inset),
        QPointF(w - inset, inset),
        QPointF(w - inset, h - inset - c),
        QPointF(w - inset - c, h - inset),
        QPointF(inset, h - inset),
    ])


def build_endfield_kit() -> dict[str, type]:
    """Lazily construct the pure-QPainter Endfield widget kit (zero bitmap allocations)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
    from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

    class EndfieldHazardBar(QWidget):
        """Thin diagonal acid-yellow / carbon industrial caution strip."""

        def __init__(self, height: int = 4, parent=None):
            super().__init__(parent)
            self.setFixedHeight(max(2, int(height)))

        def paintEvent(self, _event):
            p = QPainter(self)
            w, h = self.width(), self.height()
            p.fillRect(0, 0, w, h, QColor(ENDFIELD_COLORS["bg_canvas"]))
            stripe = QColor(ENDFIELD_COLORS["accent"])
            step = 18
            bar_w = 8
            p.setPen(Qt.NoPen)
            p.setBrush(stripe)
            x = -h
            while x < w + h:
                p.drawPolygon(QPolygonF([
                    QPointF(x, h),
                    QPointF(x + bar_w, h),
                    QPointF(x + bar_w + h, 0),
                    QPointF(x + h, 0),
                ]))
                x += step
            p.end()

    class EndfieldCornerBadge(QLabel):
        """Razor-sharp 0px uppercase monospace tactical tag."""

        def __init__(self, text: str, *, tone: str = "neutral", parent=None):
            super().__init__(text, parent)
            self.setObjectName("badgePill")
            self.set_tone(tone)

        def set_tone(self, tone: str) -> None:
            styles = {
                "paper": "background-color:#f2f2ee; color:#0d0d0f; border:1px solid #f2f2ee;",
                "accent": "background-color:#f5d800; color:#0d0d0f; border:1px solid #f5d800;",
                "accent_outline": "background-color:#292508; color:#f5d800; border:1px solid #f5d800;",
                "ok": "background-color:#0c1f14; color:#4ade80; border:1px solid #1f5c39;",
                "info": "background-color:#0c1d28; color:#38bdf8; border:1px solid #1e4b6e;",
                "warn": "background-color:#231b0b; color:#fbbf24; border:1px solid #784f12;",
                "err": "background-color:#261012; color:#f87171; border:1px solid #7f292e;",
            }
            css = styles.get(tone, "background-color:#1c1c20; color:#8f8f99; border:1px solid #292930;")
            self.setStyleSheet(css)

    class EndfieldCanvasWidget(QWidget):
        """Carbon-black chassis with subtle 28px engineering micro-crosshair grid."""

        def __init__(self, parent=None, *, step: int = 28):
            super().__init__(parent)
            self._step = max(16, int(step))

        def paintEvent(self, _event):
            p = QPainter(self)
            w, h = self.width(), self.height()
            p.fillRect(0, 0, w, h, QColor(ENDFIELD_COLORS["bg_canvas"]))
            tick_pen = QPen(QColor("#1e1e25"), 1.0)
            p.setPen(tick_pen)
            step = self._step
            for y in range(step // 2, h, step):
                for x in range(step // 2, w, step):
                    p.drawLine(x - 1, y, x + 1, y)
                    p.drawLine(x, y - 1, x, y + 1)
            # Subtle perimeter registration marks
            reg_pen = QPen(QColor("#2b2b33"), 1.0)
            p.setPen(reg_pen)
            p.drawLine(10, 10, 22, 10)
            p.drawLine(10, 10, 10, 22)
            p.drawLine(w - 22, h - 10, w - 10, h - 10)
            p.drawLine(w - 10, h - 22, w - 10, h - 10)
            p.end()

    class EndfieldSectionHeader(QWidget):
        """Inverted index block + uppercase monospace label + 1px hairline rule + right slot."""

        def __init__(self, index_text: str, title: str, *, inverted_paper: bool = False, parent=None):
            super().__init__(parent)
            lay = QHBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(8)

            self.idx_lbl = QLabel(str(index_text).upper())
            bg = "#f2f2ee" if inverted_paper else "#f5d800"
            self.idx_lbl.setStyleSheet(
                f"background-color:{bg}; color:#0d0d0f; padding:2px 6px;"
                "font-family:'JetBrains Mono','Cascadia Mono','Consolas',monospace;"
                "font-size:10px; font-weight:800; border-radius:0px;"
            )
            lay.addWidget(self.idx_lbl)

            self.title_lbl = QLabel(str(title).upper())
            self.title_lbl.setStyleSheet(
                "color:#ecece8; font-family:'JetBrains Mono','Cascadia Mono','Consolas',monospace;"
                "font-size:10px; font-weight:700; letter-spacing:1.1px;"
            )
            lay.addWidget(self.title_lbl)

            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet("background-color:#292930; border:none;")
            lay.addWidget(line, 1)

            self.right_layout = QHBoxLayout()
            self.right_layout.setContentsMargins(0, 0, 0, 0)
            self.right_layout.setSpacing(6)
            lay.addLayout(self.right_layout)

        def add_right_widget(self, widget: QWidget) -> None:
            self.right_layout.addWidget(widget)

    class EndfieldChamferFrame(QFrame):
        """Industrial frame with 45° chamfered bottom-right corner, left rail, ticks & optional hatch."""

        def __init__(
            self,
            parent=None,
            *,
            chamfer: int = 12,
            corner_ticks: bool = True,
            hatched_corner: bool = False,
            fill_color: str = "#141417",
            border_color: str = "#292930",
            accent_color: str = "",
            left_rail_width: int = 3,
        ):
            super().__init__(parent)
            self.setFrameShape(QFrame.NoFrame)
            self._chamfer = max(0, int(chamfer))
            self._corner_ticks = bool(corner_ticks)
            self._hatched_corner = bool(hatched_corner)
            self._fill_color = fill_color
            self._border_color = border_color
            self._accent_color = accent_color
            self._left_rail_width = max(0, int(left_rail_width))
            self._selected = False
            self._hovered = False

        def set_accent_color(self, color_hex: str) -> None:
            self._accent_color = str(color_hex or "")
            self.update()

        def set_border_color(self, color_hex: str) -> None:
            self._border_color = str(color_hex or "#292930")
            self.update()

        def set_selected(self, selected: bool) -> None:
            self._selected = bool(selected)
            self.update()

        def enterEvent(self, event):
            self._hovered = True
            self.update()
            super().enterEvent(event)

        def leaveEvent(self, event):
            self._hovered = False
            self.update()
            super().leaveEvent(event)

        def paintEvent(self, _event):
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            w, h = float(self.width()), float(self.height())
            if w <= 2 or h <= 2:
                p.end()
                return

            poly = _make_chamfer_polygon(w, h, self._chamfer, inset=0.5)
            fill_hex = "#1a1a1f" if (self._selected or self._hovered) else self._fill_color
            border_hex = (
                (self._accent_color or ENDFIELD_COLORS["accent"])
                if self._selected
                else ("#3f3f48" if self._hovered else self._border_color)
            )
            p.setBrush(QColor(fill_hex))
            p.setPen(QPen(QColor(border_hex), 1.0))
            p.drawPolygon(poly)

            # Diagonal technical hatch accent in top-right area (Endfield hero detail)
            if self._hatched_corner:
                p.save()
                p.setClipPolygon(poly) if hasattr(p, "setClipPolygon") else None
                hatch_pen = QPen(QColor("#232329"), 1.0)
                p.setPen(hatch_pen)
                span = min(140.0, w * 0.32)
                for offset in range(-int(h), int(span), 9):
                    x0 = w - span + offset
                    p.drawLine(QPointF(x0, 0), QPointF(x0 + h * 0.45, h * 0.45))
                p.restore()

            # Optional left accent rail
            rail_color = self._accent_color or (ENDFIELD_COLORS["accent"] if self._selected else "")
            if rail_color and self._left_rail_width > 0:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(rail_color))
                p.drawRect(1, 1, self._left_rail_width, max(1, int(h) - 2))

            # Crisp L-bracket corner reticles
            if self._corner_ticks:
                tick_col = QColor(rail_color if (self._selected and rail_color) else "#4b4b56")
                p.setPen(QPen(tick_col, 1.2))
                t = 7.0
                # top-left
                p.drawLine(QPointF(1.0, 1.0), QPointF(1.0 + t, 1.0))
                p.drawLine(QPointF(1.0, 1.0), QPointF(1.0, 1.0 + t))
                # top-right
                p.drawLine(QPointF(w - 1.0 - t, 1.0), QPointF(w - 1.0, 1.0))
                p.drawLine(QPointF(w - 1.0, 1.0), QPointF(w - 1.0, 1.0 + t))
                # bottom-left
                p.drawLine(QPointF(1.0, h - 1.0), QPointF(1.0 + t, h - 1.0))
                p.drawLine(QPointF(1.0, h - 1.0 - t), QPointF(1.0, h - 1.0))
            p.end()

    class EndfieldActionButton(QPushButton):
        """Signature Endfield chamfered CTA button (45° clipped bottom-right corner)."""

        def __init__(self, text: str = "", *, variant: str = "primary", chamfer: int = 9, parent=None):
            super().__init__(text, parent)
            self._variant = str(variant or "primary")
            self._chamfer = max(4, int(chamfer))
            self._hovered = False
            self._pressed = False
            self.setAttribute(Qt.WA_Hover, True)
            self.setCursor(Qt.PointingHandCursor)
            f = QFont("Inter", 10)
            f.setBold(True)
            self.setFont(f)
            self.setMinimumHeight(30)

        def set_variant(self, variant: str) -> None:
            self._variant = str(variant or "primary")
            self.update()

        def sizeHint(self):
            sh = super().sizeHint()
            sh.setWidth(max(sh.width() + 26, 92))
            sh.setHeight(max(sh.height(), self.minimumHeight(), 30))
            return sh

        def enterEvent(self, event):
            self._hovered = True
            self.update()
            super().enterEvent(event)

        def leaveEvent(self, event):
            self._hovered = False
            self.update()
            super().leaveEvent(event)

        def mousePressEvent(self, event):
            self._pressed = True
            self.update()
            super().mousePressEvent(event)

        def mouseReleaseEvent(self, event):
            self._pressed = False
            self.update()
            super().mouseReleaseEvent(event)

        def paintEvent(self, _event):
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            w, h = float(self.width()), float(self.height())
            if w <= 2 or h <= 2:
                p.end()
                return

            enabled = self.isEnabled()
            if not enabled:
                bg, border, fg = "#1c1c20", "#292930", "#5e5e68"
            elif self._variant == "primary":
                if self._pressed:
                    bg, border, fg = "#d9bf00", "#d9bf00", "#0d0d0f"
                elif self._hovered:
                    bg, border, fg = "#ffea3b", "#ffea3b", "#0d0d0f"
                else:
                    bg, border, fg = "#f5d800", "#f5d800", "#0d0d0f"
            elif self._variant == "paper":
                if self._pressed:
                    bg, border, fg = "#d6d6d0", "#d6d6d0", "#0d0d0f"
                elif self._hovered:
                    bg, border, fg = "#ffffff", "#f5d800", "#0d0d0f"
                else:
                    bg, border, fg = "#f2f2ee", "#f2f2ee", "#0d0d0f"
            else:
                if self._pressed:
                    bg, border, fg = "#141417", "#f5d800", "#f5d800"
                elif self._hovered:
                    bg, border, fg = "#25252b", "#f5d800", "#f5d800"
                else:
                    bg, border, fg = "#1c1c20", "#3f3f48", "#ecece8"

            poly = _make_chamfer_polygon(w, h, self._chamfer, inset=0.5)
            p.setBrush(QColor(bg))
            p.setPen(QPen(QColor(border), 1.0))
            p.drawPolygon(poly)

            # Tiny industrial notch accent on top-left for primary buttons
            if enabled and self._variant == "primary":
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#0d0d0f"))
                p.drawRect(3, 3, 4, 4)

            p.setPen(QColor(fg))
            f = QFont(self.font())
            f.setBold(True)
            p.setFont(f)
            txt = self.text()
            rect = self.rect().adjusted(8, 0, -10, 0)
            p.drawText(rect, Qt.AlignCenter, txt)
            p.end()

    return {
        "EndfieldHazardBar": EndfieldHazardBar,
        "EndfieldCornerBadge": EndfieldCornerBadge,
        "EndfieldCanvasWidget": EndfieldCanvasWidget,
        "EndfieldSectionHeader": EndfieldSectionHeader,
        "EndfieldChamferFrame": EndfieldChamferFrame,
        "EndfieldActionButton": EndfieldActionButton,
    }


def build_endfield_widgets():
    """Backward-compatible helper returning `(EndfieldHazardBar, EndfieldCornerBadge)`."""
    kit = build_endfield_kit()
    return kit["EndfieldHazardBar"], kit["EndfieldCornerBadge"]
