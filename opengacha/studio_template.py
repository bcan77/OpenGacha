"""Reusable game-agnostic Studio Browser UI template (`TemplateStudioWindow`).

Every game module (Honkai: Star Rail today, future HoYo/gacha games next) provides a
`GameStudioAdapter` with its data, icon lookup, exporter, settings dialog, and map builder.
The template supplies the identical ZZZ Endfield UX:
- `01 BASIC` (Categories, searchable Catalog tree with icons & exported checkmarks, Hero Inspector, 2x2 stats, clean actions)
- `02 ARCHIVES` (Raw container browser with Rust inspect/export)
- `03 3D STUDIO` (Real lazy-loaded `openzenless.viewer3d.NativeViewerWidget`)
- Crash-proof `QThread` worker lifecycle, collapsible Queue drawer, Favorites, Context Menu, and Toast banner.
"""
from __future__ import annotations

import json
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from openzenless import config as _base_cfg, rust_bridge
from openzenless.containers import human_size
from opengacha.theme import ENDFIELD_QSS, build_endfield_kit


@dataclass
class GameStudioAdapter:
    """Data + behavior contract plugged into `TemplateStudioWindow` for any game."""

    game_id: str
    display_name: str
    rust_game_id: str
    categories: tuple[tuple[str | None, str], ...]
    default_category: str
    favorites_path: Path

    get_active_root: Callable[[], Path | None]
    get_export_dir: Callable[[], Path]
    load_entries: Callable[[], tuple[list[dict], str]]
    is_exported: Callable[[dict], bool]
    entry_export_dir: Callable[[dict], Path]
    entry_expected_glb: Callable[[dict], Path]
    get_icon_path: Callable[[dict], Path | None]
    fetch_icon_async: Callable[[dict], Path | None] | None
    export_entry: Callable[..., tuple[int, Path | None]]
    scan_archives: Callable[[Path | None], list[dict]]
    open_settings: Callable[[object], bool]
    rebuild_map: Callable[[Callable[[str], None], Callable[[int, str], None]], tuple[dict | None, str]]


def _load_favs(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return set(str(x) for x in raw) if isinstance(raw, list) else set()
    except Exception:
        return set()


def _save_favs(path: Path, favs: set[str]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(favs), indent=2), encoding="utf-8")
    except Exception:
        pass


def build_template_studio_class():
    """Lazily construct `TemplateStudioWindow` so headless imports need no PySide6."""
    from PySide6.QtCore import QSize, Qt, QThread, QTimer, QUrl, Signal
    from PySide6.QtGui import (
        QAction,
        QColor,
        QDesktopServices,
        QFont,
        QGuiApplication,
        QIcon,
        QKeySequence,
        QPixmap,
        QShortcut,
    )
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QComboBox,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMenu,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSplitter,
        QStackedWidget,
        QTableWidget,
        QTableWidgetItem,
        QTextBrowser,
        QToolButton,
        QTreeWidget,
        QTreeWidgetItem,
        QVBoxLayout,
        QWidget,
    )

    kit = build_endfield_kit()
    EndfieldHazardBar = kit["EndfieldHazardBar"]
    EndfieldSectionHeader = kit["EndfieldSectionHeader"]
    EndfieldChamferFrame = kit["EndfieldChamferFrame"]
    EndfieldActionButton = kit["EndfieldActionButton"]

    class _CmdWorker(QThread):
        log_line = Signal(str)
        done = Signal(int, str)

        def __init__(self, rust_game_id: str, args: list[str], label: str):
            super().__init__(None)
            self._game_id = rust_game_id
            self._args = args
            self._label = label

        def run(self):
            bin_p = rust_bridge.find_rust_bin()
            if bin_p is None:
                self.log_line.emit("[ERROR] HoYoverse Common Assets (opengacha-rs) is not installed.")
                self.done.emit(1, self._label)
                return
            cmd = [str(bin_p), "--game", self._game_id, *self._args]
            self.log_line.emit("$ " + " ".join(cmd))
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    **_base_cfg.subprocess_no_window_kwargs(),
                )
                assert proc.stdout is not None
                for ln in proc.stdout:
                    self.log_line.emit(ln.rstrip("\n"))
                self.done.emit(int(proc.wait()), self._label)
            except Exception as exc:
                self.log_line.emit(f"[ERROR] {exc}")
                self.done.emit(1, self._label)

    class _ExportWorker(QThread):
        log_line = Signal(str)
        done = Signal(int, str, str, bool)

        def __init__(self, adapter: GameStudioAdapter, entry: dict, *, mode: str, asset_types: str, open_viewer: bool):
            super().__init__(None)
            self._adapter = adapter
            self._entry = entry
            self._mode = mode
            self._asset_types = asset_types
            self._open_viewer = open_viewer

        def run(self):
            label = str(self._entry.get("display") or self._entry.get("key") or "Asset")
            try:
                rc, out_p = self._adapter.export_entry(
                    self._entry,
                    mode=self._mode,
                    asset_types=self._asset_types,
                    log_cb=self.log_line.emit,
                )
                self.done.emit(int(rc), label, str(out_p) if out_p else "", bool(self._open_viewer))
            except Exception as exc:
                self.log_line.emit(f"[ERROR] {exc}")
                self.done.emit(1, label, "", False)

    class _IconWorker(QThread):
        ready = Signal(str, str)  # entry_key, icon_path

        def __init__(self, adapter: GameStudioAdapter, entry: dict):
            super().__init__(None)
            self._adapter = adapter
            self._entry = entry

        def run(self):
            fn = self._adapter.fetch_icon_async
            if fn is None:
                return
            try:
                p = fn(self._entry)
                if p is not None and Path(p).is_file():
                    self.ready.emit(str(self._entry.get("key") or ""), str(p))
            except Exception:
                pass

    class _MapWorker(QThread):
        log_line = Signal(str)
        progress = Signal(int, str)
        finished_map = Signal(object, str)

        def __init__(self, adapter: GameStudioAdapter):
            super().__init__(None)
            self._adapter = adapter

        def run(self):
            try:
                doc, err = self._adapter.rebuild_map(
                    self.log_line.emit,
                    lambda pct, msg: self.progress.emit(int(pct), str(msg)),
                )
                self.finished_map.emit(doc, str(err or ""))
            except Exception as exc:
                self.finished_map.emit(None, str(exc))

    class _ScanWorker(QThread):
        finished_rows = Signal(list)

        def __init__(self, adapter: GameStudioAdapter, root: Path | None):
            super().__init__(None)
            self._adapter = adapter
            self._root = root

        def run(self):
            try:
                self.finished_rows.emit(self._adapter.scan_archives(self._root))
            except Exception:
                self.finished_rows.emit([])

    class TemplateStudioWindow(QMainWindow):
        """Game-agnostic Endfield Studio window driven entirely by a `GameStudioAdapter`."""

        def __init__(self, adapter: GameStudioAdapter, *, return_to_launcher_cb=None, parent=None):
            super().__init__(parent)
            self._adapter = adapter
            self._return_to_launcher_cb = return_to_launcher_cb
            self._favorites: set[str] = _load_favs(adapter.favorites_path)
            self._entries: list[dict] = []
            self._filtered_entries: list[dict] = []
            self._active_cat: str = adapter.default_category
            self._all_rows: list[dict] = []
            self._filtered_rows: list[dict] = []

            self._active_workers: list[QThread] = []
            self._icon_inflight: set[str] = set()
            self._queue: deque[dict] = deque()
            self._queue_history: list[str] = []
            self._queue_running: bool = False
            self._map_running: bool = False
            self._scan_running: bool = False
            self.viewer_widget = None

            self.setWindowTitle(f"OpenGacha — {adapter.display_name} Studio")
            if _base_cfg.LOGO_ICON.is_file():
                self.setWindowIcon(QIcon(str(_base_cfg.LOGO_ICON)))

            scr = QGuiApplication.primaryScreen()
            if scr is not None:
                avail = scr.availableGeometry()
                w = min(1360, max(920, int(avail.width() * 0.92)), avail.width())
                h = min(800, max(580, int(avail.height() * 0.90)), avail.height())
                self.resize(w, h)
                self.move(
                    max(avail.left(), avail.left() + (avail.width() - w) // 2),
                    max(avail.top(), avail.top() + (avail.height() - h) // 2),
                )
            else:
                self.resize(1360, 800)

            self.setStyleSheet(ENDFIELD_QSS)
            self._build_ui()
            QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
            QShortcut(QKeySequence("Ctrl+Return"), self, activated=lambda: self._queue_selected_entry(mode="glb"))
            QShortcut(QKeySequence("Ctrl+Shift+Q"), self, activated=self._toggle_queue_drawer)

            self._refresh_source_ui()
            self._reload_catalog()
            self._start_scan()

        # --- Crash-proof QThread retention ---
        def _spawn_worker(self, worker: QThread) -> None:
            self._active_workers.append(worker)
            worker.finished.connect(lambda w=worker: self._retire_worker(w), Qt.QueuedConnection)
            worker.start()

        def _retire_worker(self, worker: QThread) -> None:
            if worker in self._active_workers:
                self._active_workers.remove(worker)
            worker.deleteLater()

        def _show_toast(self, msg: str, *, tone: str = "info"):
            colors = {"info": "#38bdf8", "success": "#22c55e", "warn": "#f59e0b", "error": "#ef4444"}
            c = colors.get(tone, "#f5d800")
            self.toast_lbl.setText(msg)
            self.toast_bar.setStyleSheet(
                f"background:#141417; border-top:2px solid {c}; border-bottom:1px solid #292930;"
            )
            self.toast_bar.setVisible(True)
            QTimer.singleShot(5000, lambda: self.toast_bar.setVisible(False))

        def _focus_search(self):
            idx = self.mode_stack.currentIndex()
            if idx == 0:
                self.search_edit.setFocus()
                self.search_edit.selectAll()
            elif idx == 1:
                self.adv_search_edit.setFocus()
                self.adv_search_edit.selectAll()

        def _build_ui(self):
            root = QWidget()
            self.setCentralWidget(root)
            outer = QVBoxLayout(root)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(0)
            outer.addWidget(EndfieldHazardBar(height=4))

            header = QFrame()
            header.setObjectName("headerBanner")
            h_lay = QHBoxLayout(header)
            h_lay.setContentsMargins(14, 7, 14, 7)
            h_lay.setSpacing(10)

            if self._return_to_launcher_cb is not None:
                btn_games = QPushButton("← Games")
                btn_games.setObjectName("gamesBackBtn")
                btn_games.clicked.connect(self._return_to_launcher_cb)
                h_lay.addWidget(btn_games)

            title_box = QVBoxLayout()
            title_box.setContentsMargins(0, 0, 0, 0)
            title_box.setSpacing(0)
            brand = QLabel(self._adapter.display_name.upper())
            brand.setStyleSheet(
                "color:#f2f2ee; font-family:'JetBrains Mono','Consolas',monospace;"
                "font-size:12px; font-weight:900; letter-spacing:1.1px;"
            )
            title_box.addWidget(brand)
            self.source_lbl = QLabel("Source: Not set")
            self.source_lbl.setStyleSheet("color:#8f8f99; font-size:10px;")
            title_box.addWidget(self.source_lbl)
            h_lay.addLayout(title_box)
            h_lay.addSpacing(8)

            mode_tabs = QFrame()
            mode_tabs.setObjectName("modeTabs")
            tab_lay = QHBoxLayout(mode_tabs)
            tab_lay.setContentsMargins(0, 0, 0, 0)
            tab_lay.setSpacing(0)
            self.btn_mode_basic = QPushButton("01 BASIC")
            self.btn_mode_adv = QPushButton("02 ARCHIVES")
            self.btn_mode_viewer = QPushButton("03 3D STUDIO")
            for idx, b in enumerate((self.btn_mode_basic, self.btn_mode_adv, self.btn_mode_viewer)):
                b.setObjectName("modeBtn")
                b.setCheckable(True)
                b.clicked.connect(lambda _=False, i=idx: self._switch_mode(i))
                tab_lay.addWidget(b)
            self.btn_mode_basic.setChecked(True)
            h_lay.addWidget(mode_tabs)
            h_lay.addStretch()

            self.btn_batch_export = EndfieldActionButton("EXPORT...", variant="primary", chamfer=8)
            self.btn_batch_export.setMinimumHeight(30)
            self.btn_batch_export.clicked.connect(lambda: self._queue_selected_entry(mode="glb"))
            h_lay.addWidget(self.btn_batch_export)

            self.btn_queue_toggle = QPushButton("Queue (0)")
            self.btn_queue_toggle.setObjectName("queueBtn")
            self.btn_queue_toggle.clicked.connect(self._toggle_queue_drawer)
            h_lay.addWidget(self.btn_queue_toggle)

            self.btn_more_menu = QToolButton()
            self.btn_more_menu.setObjectName("menuBtn")
            self.btn_more_menu.setText("☰")
            self.btn_more_menu.setPopupMode(QToolButton.InstantPopup)
            m = QMenu(self.btn_more_menu)
            act_src = QAction("Game Sources && CDN...", self)
            act_src.triggered.connect(self._open_settings)
            m.addAction(act_src)
            m.addSeparator()
            self.act_rebuild_map = QAction(f"Rebuild {self._adapter.display_name} Asset Map...", self)
            self.act_rebuild_map.triggered.connect(self._start_build_map)
            m.addAction(self.act_rebuild_map)
            act_out = QAction("Open Output Folder...", self)
            act_out.triggered.connect(self._open_export_dir)
            m.addAction(act_out)
            if self._return_to_launcher_cb is not None:
                m.addSeparator()
                act_sw = QAction("Switch Game...", self)
                act_sw.triggered.connect(self._return_to_launcher_cb)
                m.addAction(act_sw)
            self.btn_more_menu.setMenu(m)
            h_lay.addWidget(self.btn_more_menu)
            outer.addWidget(header)

            self.main_vsplitter = QSplitter(Qt.Vertical)
            self.mode_stack = QStackedWidget()
            self.main_vsplitter.addWidget(self.mode_stack)
            self.queue_drawer = self._build_queue_drawer()
            self.queue_drawer.setVisible(False)
            self.main_vsplitter.addWidget(self.queue_drawer)
            self.main_vsplitter.setStretchFactor(0, 4)
            self.main_vsplitter.setStretchFactor(1, 1)
            outer.addWidget(self.main_vsplitter, 1)

            self.toast_bar = QFrame()
            self.toast_bar.setVisible(False)
            tl = QHBoxLayout(self.toast_bar)
            tl.setContentsMargins(14, 6, 14, 6)
            self.toast_lbl = QLabel("")
            self.toast_lbl.setStyleSheet("color:#f2f2ee; font-size:11px; font-weight:600;")
            tl.addWidget(self.toast_lbl, 1)
            outer.addWidget(self.toast_bar)

            self.mode_stack.addWidget(self._build_basic_page())
            self.mode_stack.addWidget(self._build_archives_page())
            self.mode_stack.addWidget(self._build_viewer_placeholder())

            bot = QFrame()
            bot.setStyleSheet("background:#141417; border-top:1px solid #292930;")
            bl = QHBoxLayout(bot)
            bl.setContentsMargins(12, 4, 12, 4)
            self.status_lbl = QLabel("Ready.")
            self.status_lbl.setStyleSheet("color:#8f8f99; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;")
            bl.addWidget(self.status_lbl, 1)
            self.prog_bar = QProgressBar()
            self.prog_bar.setFixedWidth(220)
            self.prog_bar.setVisible(False)
            bl.addWidget(self.prog_bar)
            outer.addWidget(bot)

        def _build_queue_drawer(self) -> QFrame:
            fr = QFrame()
            fr.setStyleSheet("background:#141417; border-top:1px solid #292930;")
            lay = QVBoxLayout(fr)
            lay.setContentsMargins(12, 6, 12, 8)
            lay.setSpacing(6)
            top = QHBoxLayout()
            self.queue_status_lbl = QLabel("Queue idle")
            self.queue_status_lbl.setStyleSheet("color:#8f8f99; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;")
            top.addWidget(self.queue_status_lbl, 1)
            btn_clear = QPushButton("Clear Done")
            btn_clear.clicked.connect(self._clear_queue_history)
            top.addWidget(btn_clear)
            lay.addLayout(top)
            self.queue_list = QListWidget()
            self.queue_list.setMaximumHeight(110)
            lay.addWidget(self.queue_list)
            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setMaximumHeight(120)
            self.log_box.setPlaceholderText("Export & indexing log output...")
            lay.addWidget(self.log_box)
            return fr

        def _build_basic_page(self) -> QWidget:
            page = QSplitter(Qt.Horizontal)
            page.setContentsMargins(8, 8, 8, 8)
            page.setChildrenCollapsible(False)

            # 01 CATEGORIES
            left = QWidget()
            left.setMinimumWidth(190)
            left.setMaximumWidth(250)
            l_lay = QVBoxLayout(left)
            l_lay.setContentsMargins(0, 0, 6, 0)
            l_lay.setSpacing(6)
            l_lay.addWidget(EndfieldSectionHeader("01", "CATEGORIES"))
            self.cat_list = QListWidget()
            self.cat_list.currentRowChanged.connect(self._on_category_row_changed)
            l_lay.addWidget(self.cat_list, 1)
            page.addWidget(left)

            # 02 CATALOG
            mid = QWidget()
            m_lay = QVBoxLayout(mid)
            m_lay.setContentsMargins(4, 0, 4, 0)
            m_lay.setSpacing(6)
            m_lay.addWidget(EndfieldSectionHeader("02", "CATALOG"))

            frow = QHBoxLayout()
            frow.setSpacing(6)
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText("Search... (Ctrl+F)")
            self.search_edit.setClearButtonEnabled(True)
            self.search_edit.textChanged.connect(self._apply_filter)
            frow.addWidget(self.search_edit, 1)

            self.status_filter = QComboBox()
            self.status_filter.addItem("All", "all")
            self.status_filter.addItem("Exported ✓", "exported")
            self.status_filter.addItem("Not Exported", "missing")
            self.status_filter.currentIndexChanged.connect(self._apply_filter)
            frow.addWidget(self.status_filter)

            self.sort_combo = QComboBox()
            self.sort_combo.addItem("Name A→Z", "name")
            self.sort_combo.addItem("Assets ↓", "count")
            self.sort_combo.addItem("Blocks ↓", "blocks")
            self.sort_combo.currentIndexChanged.connect(self._apply_filter)
            frow.addWidget(self.sort_combo)
            m_lay.addLayout(frow)

            self.basic_tree = QTreeWidget()
            self.basic_tree.setHeaderLabels(["Name", "Status", "Details"])
            self.basic_tree.setRootIsDecorated(False)
            self.basic_tree.setAlternatingRowColors(True)
            self.basic_tree.setIconSize(QSize(28, 28))
            self.basic_tree.setSelectionMode(QAbstractItemView.SingleSelection)
            self.basic_tree.setContextMenuPolicy(Qt.CustomContextMenu)
            self.basic_tree.customContextMenuRequested.connect(self._show_context_menu)
            hdr = self.basic_tree.header()
            hdr.setSectionResizeMode(0, QHeaderView.Interactive)
            hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
            hdr.setSectionResizeMode(2, QHeaderView.Stretch)
            self.basic_tree.setColumnWidth(0, 240)
            self.basic_tree.setTextElideMode(Qt.ElideMiddle)
            self.basic_tree.itemSelectionChanged.connect(self._on_basic_item_selected)
            self.basic_tree.itemDoubleClicked.connect(lambda _it, _col: self._open_selected_in_3d())
            m_lay.addWidget(self.basic_tree, 1)
            page.addWidget(mid)

            # 03 INSPECTOR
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

            self.basic_avatar_lbl = QLabel(self._adapter.game_id.upper())
            self.basic_avatar_lbl.setFixedSize(72, 72)
            self.basic_avatar_lbl.setAlignment(Qt.AlignCenter)
            self.basic_avatar_lbl.setStyleSheet(
                "background-color:#09090b; border:1px solid #3f3f48; color:#5e5e68;"
                "font-family:'JetBrains Mono','Consolas',monospace; font-size:11px; font-weight:700;"
            )
            hero_lay.addWidget(self.basic_avatar_lbl)

            hero_meta = QVBoxLayout()
            hero_meta.setContentsMargins(0, 0, 0, 0)
            hero_meta.setSpacing(3)
            self.basic_title = QLabel("Select an item to inspect")
            self.basic_title.setStyleSheet("font-size:15px; font-weight:700; color:#f2f2ee;")
            self.basic_title.setWordWrap(True)
            self.basic_title.setMinimumWidth(0)
            self.basic_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            hero_meta.addWidget(self.basic_title)

            self.basic_subtitle = QLabel("")
            self.basic_subtitle.setStyleSheet("font-size:10px; color:#8f8f99; font-family:'JetBrains Mono','Consolas',monospace;")
            self.basic_subtitle.setWordWrap(True)
            self.basic_subtitle.setMinimumWidth(0)
            self.basic_subtitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.basic_subtitle.setTextInteractionFlags(Qt.TextSelectableByMouse)
            hero_meta.addWidget(self.basic_subtitle)

            b_row = QHBoxLayout()
            b_row.setContentsMargins(0, 2, 0, 0)
            b_row.setSpacing(5)
            self.basic_badge_labels: list[QLabel] = []
            for _ in range(4):
                b_lbl = QLabel()
                b_lbl.setObjectName("badgePill")
                b_lbl.setVisible(False)
                b_row.addWidget(b_lbl)
                self.basic_badge_labels.append(b_lbl)
            b_row.addStretch()
            hero_meta.addLayout(b_row)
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
                k_lbl.setStyleSheet("font-size:9px; font-weight:700; color:#7e7e8a;")
                v_lbl = QLabel("—")
                v_lbl.setStyleSheet("font-size:12px; font-weight:600; color:#ecece8;")
                c_lay.addWidget(k_lbl)
                c_lay.addWidget(v_lbl)
                stat_grid.addWidget(card, i // 2, i % 2)
                self.stat_cards.append((card, k_lbl, v_lbl))
            ins_lay.addLayout(stat_grid)

            self.basic_info = QTextBrowser()
            self.basic_info.setOpenExternalLinks(True)
            self.basic_info.setMinimumHeight(80)
            ins_lay.addWidget(self.basic_info, 1)

            act_row = QHBoxLayout()
            act_row.setSpacing(6)
            self.btn_basic_export1 = EndfieldActionButton("QUEUE EXPORT", variant="primary", chamfer=9)
            self.btn_basic_export1.setMinimumHeight(34)
            self.btn_basic_export1.clicked.connect(lambda: self._queue_selected_entry(mode="glb"))
            self.btn_basic_export1.setEnabled(False)
            act_row.addWidget(self.btn_basic_export1, 1)

            self.btn_basic_view3d = QPushButton("3D Viewer")
            self.btn_basic_view3d.setMinimumHeight(34)
            self.btn_basic_view3d.clicked.connect(self._open_selected_in_3d)
            self.btn_basic_view3d.setEnabled(False)
            act_row.addWidget(self.btn_basic_view3d)

            self.btn_basic_more = QPushButton("More ▾")
            self.btn_basic_more.setMinimumHeight(34)
            mm = QMenu(self.btn_basic_more)
            mm.addAction("Export Textures && Materials", lambda: self._queue_selected_entry(mode="assets", asset_types="Texture2D,Material,Sprite"))
            mm.addAction("Export Shaders", lambda: self._queue_selected_entry(mode="assets", asset_types="Shader"))
            mm.addAction("Export Animations", lambda: self._queue_selected_entry(mode="assets", asset_types="AnimationClip"))
            mm.addSeparator()
            self.act_fav_toggle = mm.addAction("☆ Toggle Favorite", self._toggle_selected_favorite)
            mm.addAction("Open Export Folder", self._open_selected_export_folder)
            mm.addAction("Copy Container Key", self._copy_selected_key)
            self.btn_basic_more.setMenu(mm)
            self.btn_basic_more.setEnabled(False)
            act_row.addWidget(self.btn_basic_more)
            d_lay.addLayout(act_row)

            page.addWidget(detail)
            page.setStretchFactor(0, 0)
            page.setStretchFactor(1, 3)
            page.setStretchFactor(2, 2)
            return page

        def _build_archives_page(self) -> QWidget:
            page = QWidget()
            lay = QVBoxLayout(page)
            lay.setContentsMargins(8, 8, 8, 8)
            lay.setSpacing(6)
            top = QHBoxLayout()
            top.setSpacing(6)
            self.adv_search_edit = QLineEdit()
            self.adv_search_edit.setPlaceholderText("Filter raw container files...")
            self.adv_search_edit.setClearButtonEnabled(True)
            self.adv_search_edit.textChanged.connect(self._apply_adv_filter)
            top.addWidget(self.adv_search_edit, 1)
            btn_rescan = QPushButton("Rescan")
            btn_rescan.clicked.connect(self._start_scan)
            top.addWidget(btn_rescan)
            self.btn_adv_inspect = QPushButton("Inspect")
            self.btn_adv_inspect.clicked.connect(self._inspect_selected)
            self.btn_adv_inspect.setEnabled(False)
            top.addWidget(self.btn_adv_inspect)
            self.btn_adv_glb = QPushButton("Export GLB")
            self.btn_adv_glb.clicked.connect(self._export_selected_glb)
            self.btn_adv_glb.setEnabled(False)
            top.addWidget(self.btn_adv_glb)
            self.btn_adv_assets = QPushButton("Export Textures/Mats")
            self.btn_adv_assets.clicked.connect(self._export_selected_assets)
            self.btn_adv_assets.setEnabled(False)
            top.addWidget(self.btn_adv_assets)
            lay.addLayout(top)

            self.table = QTableWidget(0, 4)
            self.table.setHorizontalHeaderLabels(["FILE", "CATEGORY", "TYPE", "SIZE"])
            self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.table.verticalHeader().setVisible(False)
            self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
            self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
            self.table.itemSelectionChanged.connect(self._on_adv_selection_changed)
            lay.addWidget(self.table, 1)
            return page

        def _build_viewer_placeholder(self) -> QWidget:
            self._viewer_host = QWidget()
            vl = QVBoxLayout(self._viewer_host)
            vl.setContentsMargins(0, 0, 0, 0)
            lbl = QLabel("Open any exported .glb from 01 BASIC (or switch to 03 3D STUDIO) to launch the interactive 3D Viewer.")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("color:#8f8f99; font-family:'JetBrains Mono','Consolas',monospace; font-size:11px;")
            vl.addWidget(lbl)
            return self._viewer_host

        def _ensure_viewer_widget(self):
            if self.viewer_widget is not None:
                return self.viewer_widget
            try:
                from openzenless.viewer3d import NativeViewerWidget
            except Exception as exc:
                self._log(f"[ERROR] 3D Studio unavailable: {exc}")
                self._show_toast(f"3D Viewer unavailable: {exc}", tone="error")
                return None
            lay = self._viewer_host.layout()
            while lay.count():
                item = lay.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            self.viewer_widget = NativeViewerWidget(
                choose_output_cb=self._adapter.get_export_dir,
                game_root_cb=self._adapter.get_active_root,
            )
            lay.addWidget(self.viewer_widget, 1)
            return self.viewer_widget

        def _switch_mode(self, idx: int):
            self.mode_stack.setCurrentIndex(idx)
            for i, b in enumerate((self.btn_mode_basic, self.btn_mode_adv, self.btn_mode_viewer)):
                b.setChecked(i == idx)
            if idx == 2:
                self._ensure_viewer_widget()

        def _toggle_queue_drawer(self):
            self.queue_drawer.setVisible(not self.queue_drawer.isVisible())

        def _clear_queue_history(self):
            self._queue_history.clear()
            self._refresh_queue_ui()

        def _refresh_queue_ui(self):
            active = len(self._queue) + (1 if self._queue_running else 0)
            self.btn_queue_toggle.setText(f"Queue ({active})")
            self.queue_status_lbl.setText(
                f"Running: {1 if self._queue_running else 0}  •  Queued: {len(self._queue)}  •  Done: {len(self._queue_history)}"
            )
            self.queue_list.clear()
            for q in self._queue:
                self.queue_list.addItem(f"[QUEUED] {q['label']}")
            for msg in self._queue_history[-25:]:
                self.queue_list.addItem(msg)

        def _log(self, text: str):
            self.log_box.appendPlainText(text)
            sb = self.log_box.verticalScrollBar()
            sb.setValue(sb.maximum())

        def _refresh_source_ui(self):
            root = self._adapter.get_active_root()
            self.source_lbl.setText(f"Source: {root}" if root else "Source: Not set — open ☰ → Game Sources...")

        def _reload_catalog(self):
            self._entries, summary = self._adapter.load_entries()
            self.status_lbl.setText(summary)
            self._populate_categories()
            self._apply_filter()

        def _populate_categories(self):
            counts: dict[str, int] = {"All": len(self._entries), "Favorites": 0}
            for e in self._entries:
                c = str(e.get("category") or "Other")
                counts[c] = counts.get(c, 0) + 1
                if str(e.get("key") or "") in self._favorites:
                    counts["Favorites"] += 1
            self.cat_list.blockSignals(True)
            self.cat_list.clear()
            sel_row = 0
            for cat_key, label in self._adapter.categories:
                if cat_key is None:
                    hdr = QListWidgetItem(label)
                    hdr.setFlags(Qt.NoItemFlags)
                    hdr.setForeground(QColor("#5e5e68"))
                    f = QFont()
                    f.setBold(True)
                    f.setPointSize(8)
                    hdr.setFont(f)
                    self.cat_list.addItem(hdr)
                else:
                    cnt = counts.get(cat_key, 0)
                    it = QListWidgetItem(f"{label}  ({cnt:,})")
                    it.setData(Qt.UserRole, cat_key)
                    self.cat_list.addItem(it)
                    if cat_key == self._active_cat:
                        sel_row = self.cat_list.count() - 1
            self.cat_list.setCurrentRow(sel_row)
            self.cat_list.blockSignals(False)

        def _on_category_row_changed(self, row: int):
            it = self.cat_list.item(row)
            if it is None:
                return
            ck = it.data(Qt.UserRole)
            if ck:
                self._active_cat = str(ck)
                self._apply_filter()

        def _apply_filter(self):
            q = (self.search_edit.text() or "").strip().lower()
            st_f = str(self.status_filter.currentData() or "all")
            sort_mode = str(self.sort_combo.currentData() or "name")
            rows = []
            for e in self._entries:
                key = str(e.get("key") or "")
                cat = str(e.get("category") or "Other")
                if self._active_cat == "Favorites":
                    if key not in self._favorites:
                        continue
                elif self._active_cat != "All" and cat != self._active_cat:
                    continue
                if q:
                    hay = f"{e.get('display', '')} {key} {cat}".lower()
                    if q not in hay:
                        continue
                if st_f != "all":
                    is_exp = self._adapter.is_exported(e)
                    if st_f == "exported" and not is_exp:
                        continue
                    if st_f == "missing" and is_exp:
                        continue
                rows.append(e)
            if sort_mode == "count":
                rows.sort(key=lambda e: (-int(e.get("count") or 0), str(e.get("display") or "").lower()))
            elif sort_mode == "blocks":
                rows.sort(key=lambda e: (-len(e.get("blocks") or []), str(e.get("display") or "").lower()))
            else:
                rows.sort(key=lambda e: (str(e.get("display") or "").lower(), str(e.get("key") or "").lower()))
            self._filtered_entries = rows
            self.basic_tree.blockSignals(True)
            self.basic_tree.clear()
            for e in rows[:1500]:
                done = self._adapter.is_exported(e)
                fav = str(e.get("key") or "") in self._favorites
                name_txt = ("★ " if fav else "") + str(e.get("display") or e.get("key") or "")
                status_txt = "✓ Exported" if done else "—"
                types = e.get("types") or {}
                detail_txt = (
                    human_size(int(e.get("size") or 0))
                    if e.get("category") == "Audio"
                    else f"{len(e.get('blocks') or [])} blk • {types.get('Mesh', 0)} mesh • {types.get('Texture2D', 0)} tex"
                )
                item = QTreeWidgetItem([name_txt, status_txt, detail_txt])
                item.setData(0, Qt.UserRole, e)
                icon_p = self._adapter.get_icon_path(e)
                if icon_p is not None and icon_p.is_file():
                    item.setIcon(0, QIcon(str(icon_p)))
                item.setForeground(1, QColor("#22c55e" if done else "#5e5e68"))
                item.setForeground(2, QColor("#8f8f99"))
                self.basic_tree.addTopLevelItem(item)
            self.basic_tree.blockSignals(False)

        def _selected_entry(self) -> dict | None:
            it = self.basic_tree.currentItem()
            if it is None:
                return None
            ent = it.data(0, Qt.UserRole)
            return ent if isinstance(ent, dict) else None

        def _set_hero_icon(self, path: Path | None, fallback: str):
            if path is not None and path.is_file():
                pm = QPixmap(str(path))
                if not pm.isNull():
                    self.basic_avatar_lbl.setPixmap(pm.scaled(70, 70, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    self.basic_avatar_lbl.setText("")
                    return
            self.basic_avatar_lbl.clear()
            self.basic_avatar_lbl.setText(fallback)

        def _on_icon_ready(self, key: str, icon_path: str):
            self._icon_inflight.discard(key)
            p = Path(icon_path)
            if not p.is_file():
                return
            ent = self._selected_entry()
            if ent is not None and str(ent.get("key") or "") == key:
                self._set_hero_icon(p, str(ent.get("category") or "?")[:3].upper())
            # Update matching tree row icon too
            for i in range(self.basic_tree.topLevelItemCount()):
                it = self.basic_tree.topLevelItem(i)
                row_e = it.data(0, Qt.UserRole)
                if isinstance(row_e, dict) and str(row_e.get("key") or "") == key:
                    it.setIcon(0, QIcon(str(p)))
                    break

        def _on_basic_item_selected(self):
            ent = self._selected_entry()
            has = ent is not None
            self.btn_basic_export1.setEnabled(has)
            self.btn_basic_view3d.setEnabled(has)
            self.btn_basic_more.setEnabled(has)
            if ent is None:
                self._set_hero_icon(None, self._adapter.game_id.upper())
                self.basic_title.setText("Select an item to inspect")
                self.basic_subtitle.setText("")
                for b in self.basic_badge_labels:
                    b.setVisible(False)
                for _c, k, v in self.stat_cards:
                    k.setText("—")
                    v.setText("—")
                self.basic_info.clear()
                return

            cat = str(ent.get("category") or "Other")
            key = str(ent.get("key") or "")
            types = ent.get("types") or {}
            exp_dir = self._adapter.entry_export_dir(ent)
            exported = self._adapter.is_exported(ent)
            fav = key in self._favorites
            self.act_fav_toggle.setText("★ Remove Favorite" if fav else "☆ Add to Favorites")

            icon_p = self._adapter.get_icon_path(ent)
            self._set_hero_icon(icon_p, cat[:3].upper())
            if icon_p is None and self._adapter.fetch_icon_async is not None and key not in self._icon_inflight:
                self._icon_inflight.add(key)
                iw = _IconWorker(self._adapter, ent)
                iw.ready.connect(self._on_icon_ready, Qt.QueuedConnection)
                self._spawn_worker(iw)

            self.basic_title.setText(str(ent.get("display") or key))
            self.basic_subtitle.setText(key)
            badges = [
                cat.upper(),
                "EXPORTED" if exported else "NOT EXPORTED",
                f"{len(ent.get('blocks') or [])} BLK",
                f"{types.get('Mesh', 0)} MESH" if cat != "Audio" else "AUDIO",
            ]
            for i, lbl in enumerate(self.basic_badge_labels):
                lbl.setText(badges[i])
                lbl.setVisible(True)

            stats = [
                ("BLOCKS", str(len(ent.get("blocks") or []))),
                ("MESHES", str(types.get("Mesh", 0))),
                ("TEXTURES", str(types.get("Texture2D", 0))),
                ("ANIMATIONS", str(types.get("AnimationClip", 0))),
            ]
            for i, (_c, k, v) in enumerate(self.stat_cards):
                k.setText(stats[i][0])
                v.setText(stats[i][1])

            type_rows = "".join(
                f"<tr><td style='color:#8f8f99;padding-right:12px;'>{tk}</td><td style='color:#ecece8;'><b>{tv}</b></td></tr>"
                for tk, tv in sorted(types.items(), key=lambda kv: -kv[1])
            )
            self.basic_info.setHtml(
                f"<div style='font-size:11px;color:#cfcfd8;'>"
                f"<p><b>Category:</b> {cat} &nbsp;|&nbsp; <b>Total Objects:</b> {ent.get('count', 0)}</p>"
                f"<p><b>Export Path:</b><br/><span style='color:#8f8f99;font-family:monospace;'>{exp_dir}</span></p>"
                f"<table>{type_rows}</table></div>"
            )
            self.btn_basic_export1.setText("EXPORT PNGS" if cat == "UI" else "QUEUE EXPORT")

        def _toggle_selected_favorite(self):
            ent = self._selected_entry()
            if ent is None:
                return
            key = str(ent.get("key") or "")
            if key in self._favorites:
                self._favorites.remove(key)
            else:
                self._favorites.add(key)
            _save_favs(self._adapter.favorites_path, self._favorites)
            self._populate_categories()
            self._apply_filter()
            self._on_basic_item_selected()

        def _show_context_menu(self, pos):
            ent = self._selected_entry()
            if ent is None:
                return
            menu = QMenu(self)
            menu.addAction("Queue Export", lambda: self._queue_selected_entry(mode="glb"))
            menu.addAction("Open in 3D Studio", self._open_selected_in_3d)
            menu.addAction("Export Textures & Materials", lambda: self._queue_selected_entry(mode="assets", asset_types="Texture2D,Material,Sprite"))
            menu.addSeparator()
            menu.addAction("Toggle Favorite", self._toggle_selected_favorite)
            menu.addAction("Open Export Folder", self._open_selected_export_folder)
            menu.addAction("Copy Container Key", self._copy_selected_key)
            menu.exec(self.basic_tree.viewport().mapToGlobal(pos))

        def _queue_selected_entry(self, *, mode: str = "glb", asset_types: str = "Texture2D,Material,Sprite", open_viewer: bool = False):
            ent = self._selected_entry()
            if ent is None:
                return
            if self._adapter.get_active_root() is None:
                self._show_toast(f"Set your {self._adapter.display_name} folder first (☰ → Game Sources...)", tone="warn")
                self._open_settings()
                return
            if ent.get("category") == "UI" and mode == "glb":
                mode = "assets"
                asset_types = "Texture2D,Sprite"
            self._queue.append({
                "entry": ent,
                "label": str(ent.get("display") or ent.get("key") or "Asset"),
                "mode": mode,
                "asset_types": asset_types,
                "open_viewer": open_viewer,
            })
            self._show_toast(f"Queued: {ent.get('display')}", tone="info")
            self._refresh_queue_ui()
            self._pump_queue()

        def _pump_queue(self):
            if self._queue_running or not self._queue:
                return
            task = self._queue.popleft()
            self._queue_running = True
            self.prog_bar.setVisible(True)
            self.prog_bar.setRange(0, 0)
            self.status_lbl.setText(f"Exporting {task['label']}...")
            w = _ExportWorker(
                self._adapter,
                task["entry"],
                mode=task["mode"],
                asset_types=task["asset_types"],
                open_viewer=task["open_viewer"],
            )
            w.log_line.connect(self._log, Qt.QueuedConnection)
            w.done.connect(self._on_export_done, Qt.QueuedConnection)
            self._refresh_queue_ui()
            self._spawn_worker(w)

        def _on_export_done(self, rc: int, label: str, out_path: str, open_viewer: bool):
            self._queue_running = False
            self.prog_bar.setRange(0, 100)
            self.prog_bar.setValue(100 if rc == 0 else 0)
            self.prog_bar.setVisible(False)
            tag = "[DONE]" if rc == 0 else f"[FAIL rc={rc}]"
            self._queue_history.append(f"{tag} {label}")
            self.status_lbl.setText(f"{tag} {label}")
            self._show_toast(f"{'Exported' if rc == 0 else 'Failed'}: {label}", tone="success" if rc == 0 else "error")
            self._refresh_queue_ui()
            self._apply_filter()
            self._on_basic_item_selected()
            if rc == 0 and open_viewer and out_path and Path(out_path).is_file():
                self._load_glb_in_viewer(Path(out_path))
            QTimer.singleShot(0, self._pump_queue)

        def _open_selected_in_3d(self):
            ent = self._selected_entry()
            if ent is None:
                return
            glb = self._adapter.entry_expected_glb(ent)
            if glb.is_file():
                self._load_glb_in_viewer(glb)
            else:
                self._queue_selected_entry(mode="glb", open_viewer=True)

        def _load_glb_in_viewer(self, glb_path: Path):
            self._switch_mode(2)
            vw = self._ensure_viewer_widget()
            if vw is None:
                return
            try:
                vw.load_model(glb_path)
                self.status_lbl.setText(f"Loaded in 3D Studio: {glb_path.name}")
            except Exception as exc:
                self._log(f"[ERROR] Failed loading GLB in 3D Studio: {exc}")
                self._show_toast(f"3D Viewer error: {exc}", tone="error")

        def _open_selected_export_folder(self):
            ent = self._selected_entry()
            if ent is None:
                return
            d = self._adapter.entry_export_dir(ent)
            d.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

        def _copy_selected_key(self):
            ent = self._selected_entry()
            if ent is None:
                return
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setText(str(ent.get("key") or ""))
                self._show_toast("Copied container key to clipboard.", tone="info")

        def _start_build_map(self):
            if self._adapter.get_active_root() is None:
                self._open_settings()
                return
            if self._map_running:
                return
            self._map_running = True
            self.act_rebuild_map.setEnabled(False)
            self.prog_bar.setVisible(True)
            self.prog_bar.setRange(0, 100)
            self.prog_bar.setValue(0)
            w = _MapWorker(self._adapter)
            w.log_line.connect(self._log, Qt.QueuedConnection)
            w.progress.connect(lambda pct, msg: (self.prog_bar.setValue(pct), self.status_lbl.setText(msg)), Qt.QueuedConnection)
            w.finished_map.connect(self._on_map_built, Qt.QueuedConnection)
            self._spawn_worker(w)

        def _on_map_built(self, doc, err: str):
            self._map_running = False
            self.act_rebuild_map.setEnabled(True)
            self.prog_bar.setVisible(False)
            if err or doc is None:
                self._log(f"[ERROR] Asset map build failed: {err}")
                self._show_toast("Asset map build failed.", tone="error")
                return
            self._show_toast(f"Indexed {len(doc.get('entries', [])):,} entries!", tone="success")
            self._reload_catalog()

        def _open_settings(self):
            if self._adapter.open_settings(self):
                self._refresh_source_ui()
                self._start_scan()
                self._show_toast("Settings saved.", tone="success")

        def _open_export_dir(self):
            d = self._adapter.get_export_dir()
            d.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

        # --- 02 ARCHIVES tab ---
        def _start_scan(self):
            if self._scan_running:
                return
            self._scan_running = True
            sw = _ScanWorker(self._adapter, self._adapter.get_active_root())
            sw.finished_rows.connect(self._on_scan_done, Qt.QueuedConnection)
            self._spawn_worker(sw)

        def _on_scan_done(self, rows: list):
            self._scan_running = False
            self._all_rows = rows or []
            self._apply_adv_filter()

        def _apply_adv_filter(self):
            q = (self.adv_search_edit.text() or "").strip().lower()
            rows = [r for r in self._all_rows if not q or q in r["rel"].lower() or q in r["name"].lower()]
            self._filtered_rows = rows
            display_rows = rows[:2000]
            self.table.setRowCount(len(display_rows))
            for i, r in enumerate(display_rows):
                self.table.setItem(i, 0, QTableWidgetItem(r["rel"]))
                self.table.setItem(i, 1, QTableWidgetItem(r["category"]))
                self.table.setItem(i, 2, QTableWidgetItem(r["ext"]))
                self.table.setItem(i, 3, QTableWidgetItem(human_size(r["size"])))

        def _selected_row(self) -> dict | None:
            row = self.table.currentRow()
            if 0 <= row < len(self._filtered_rows):
                return self._filtered_rows[row]
            return None

        def _on_adv_selection_changed(self):
            has = self._selected_row() is not None
            self.btn_adv_inspect.setEnabled(has)
            self.btn_adv_glb.setEnabled(has)
            self.btn_adv_assets.setEnabled(has)

        def _run_rust(self, args: list[str], label: str):
            self.prog_bar.setVisible(True)
            self.prog_bar.setRange(0, 0)
            self.status_lbl.setText(f"Running {label}...")
            w = _CmdWorker(self._adapter.rust_game_id, args, label)
            w.log_line.connect(self._log, Qt.QueuedConnection)
            w.done.connect(self._on_cmd_done, Qt.QueuedConnection)
            self._spawn_worker(w)

        def _on_cmd_done(self, rc: int, label: str):
            self.prog_bar.setRange(0, 100)
            self.prog_bar.setVisible(False)
            self.status_lbl.setText(f"{label}: {'OK' if rc == 0 else f'exit {rc}'}")

        def _inspect_selected(self):
            r = self._selected_row()
            if r is not None:
                self._run_rust(["inspect", str(r["path"])], f"Inspect {r['name']}")

        def _export_selected_glb(self):
            r = self._selected_row()
            if r is None:
                return
            out_dir = self._adapter.get_export_dir() / r["category"] / Path(r["name"]).stem
            out_dir.mkdir(parents=True, exist_ok=True)
            glb = out_dir / f"{Path(r['name']).stem}.glb"
            self._run_rust(["export", str(r["path"]), "--out", str(out_dir), "--scene", "--scene-out", str(glb)], f"Export GLB {r['name']}")

        def _export_selected_assets(self):
            r = self._selected_row()
            if r is None:
                return
            out_dir = self._adapter.get_export_dir() / r["category"] / Path(r["name"]).stem
            out_dir.mkdir(parents=True, exist_ok=True)
            self._run_rust(["export", str(r["path"]), "--out", str(out_dir), "--types", "Texture2D,Material,Sprite"], f"Export Assets {r['name']}")

        def closeEvent(self, event):
            for w in list(self._active_workers):
                if w.isRunning():
                    w.wait(4000)
            super().closeEvent(event)

    return TemplateStudioWindow
