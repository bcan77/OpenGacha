"""Honkai: Star Rail Explorer Studio GUI (3-pane Endfield layout, isolated HSR settings & CDN options)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from openzenless import config as _base_cfg, rust_bridge
from openzenless.containers import human_size
from opengacha.theme import build_endfield_kit
from . import settings as hsr_cfg

HSR_EXTS = {".asb", ".block", ".blk", ".unity3d", ".bundle", ".pck", ".bnk"}

CATEGORY_DEFS = (
    (None, "OVERVIEW"),
    ("All", "All Indexed Files"),
    (None, "3D MODELS"),
    ("Characters", "Characters"),
    ("Monsters", "Enemies & Bosses"),
    ("NPCs", "NPCs"),
    ("Weapons", "Weapons & Light Cones"),
    ("Props", "Props & Objects"),
    (None, "WORLDS"),
    ("Stages", "Stages & Maps"),
    (None, "2D & AUDIO"),
    ("UI", "UI & Sprites"),
    ("Audio", "Audio (.pck / .bnk)"),
    (None, "MISC"),
    ("Other", "Other Containers"),
)

_PREFIX_RE = re.compile(r"^(?:avatar|char|monster|boss|npc|weapon|lightcone|stage|prop|ui|sprite)[_\-]*", re.I)


def classify_hsr_name(name: str) -> str:
    n = name.strip().lower().replace("\\", "/")
    base = n.rsplit("/", 1)[-1]
    if base.endswith((".pck", ".bnk")):
        return "Audio"
    if base.startswith(("avatar_", "char_")) or "/avatar/" in n:
        return "Characters"
    if base.startswith(("monster_", "boss_")) or "/monster/" in n:
        return "Monsters"
    if base.startswith("npc_") or "/npc/" in n:
        return "NPCs"
    if base.startswith(("weapon_", "lightcone_")) or "/weapon/" in n:
        return "Weapons"
    if base.startswith(("stage_", "chap")) or "/scenes/" in n or "/stage/" in n:
        return "Stages"
    if base.startswith(("ui_", "sprite_")) or "/ui/" in n:
        return "UI"
    if base.startswith("prop_") or "/prop/" in n:
        return "Props"
    return "Other"


def friendly_hsr_label(filename: str) -> str:
    stem = Path(filename).stem
    cleaned = _PREFIX_RE.sub("", stem)
    cleaned = cleaned.replace("_", " ").strip()
    return cleaned or stem


def resolve_hsr_files_root(game_root: Path) -> Path:
    candidates = [
        game_root / "com.HoYoverse.hkrpgoversea" / "files",
        game_root / "com.miHoYo.hkrpg" / "files",
        game_root / "StarRail_Data" / "StreamingAssets",
        game_root / "Star Rail Games" / "StarRail_Data" / "StreamingAssets",
        game_root / "files",
        game_root / "StreamingAssets",
        game_root,
    ]
    for c in candidates:
        if c.is_dir():
            for sub in ("Asb", "Blocks", "Audio", "AssetBundles"):
                if (c / sub).is_dir():
                    return c
    return game_root


def scan_hsr_containers(game_root: Path | None, limit: int = 12000) -> list[dict]:
    if game_root is None or not Path(game_root).is_dir():
        return []
    files_root = resolve_hsr_files_root(Path(game_root))
    roots = [
        files_root / s
        for s in ("Asb", "Blocks", "AssetBundles", "Audio", "AudioAssets")
        if (files_root / s).is_dir()
    ]
    if not roots and files_root.is_dir():
        roots = [files_root]
    rows: list[dict] = []
    seen: set[Path] = set()
    for r in roots:
        for p in sorted(r.rglob("*")):
            if len(rows) >= limit:
                break
            if not p.is_file() or p.suffix.lower() not in HSR_EXTS or p in seen:
                continue
            seen.add(p)
            try:
                rel = p.relative_to(files_root).as_posix()
            except ValueError:
                rel = p.name
            try:
                sz = p.stat().st_size
            except OSError:
                sz = 0
            cat = classify_hsr_name(rel)
            rows.append({
                "path": p,
                "name": p.name,
                "display": friendly_hsr_label(p.name),
                "rel": rel,
                "ext": p.suffix.lower(),
                "size": sz,
                "category": cat,
            })
    rows.sort(key=lambda r: (r["category"], r["display"].lower(), r["name"].lower()))
    return rows


def build_hsr_window_class():
    """Lazily construct `HsrExplorerWindow` so headless imports need no PySide6."""
    from PySide6.QtCore import Qt, QThread, QUrl, Signal
    from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QKeySequence, QShortcut
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QComboBox,
        QDialog,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QRadioButton,
        QScrollArea,
        QSizePolicy,
        QSplitter,
        QTableWidget,
        QTableWidgetItem,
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

        def __init__(self, args: list[str], label: str, parent=None):
            super().__init__(parent)
            self._args = args
            self._label = label

        def run(self):
            bin_p = rust_bridge.find_rust_bin()
            if bin_p is None:
                self.log_line.emit("[ERROR] HoYoverse Common Assets (opengacha-rs) is not installed.")
                self.done.emit(1, self._label)
                return
            cmd = [str(bin_p), "--game", "hsr", *self._args]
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

    class _ScanWorker(QThread):
        finished_rows = Signal(list)

        def __init__(self, root: Path | None, parent=None):
            super().__init__(parent)
            self._root = root

        def run(self):
            self.finished_rows.emit(scan_hsr_containers(self._root))

    class _HsrSettingsDialog(QDialog):
        """Dedicated HSR source & CDN settings (stored in `~/.config/opengacha/games/hsr.json`)."""

        def __init__(self, cur: dict, parent=None):
            super().__init__(parent)
            self.setWindowTitle("Honkai: Star Rail — Sources & Settings")
            self.resize(580, 390)
            self.result_settings: dict | None = None

            lay = QVBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            hdr = QLabel("HSR SETTINGS (ISOLATED FROM ZENLESS ZONE ZERO)")
            hdr.setStyleSheet(
                "color:#38bdf8; font-family:'JetBrains Mono','Consolas',monospace;"
                "font-size:10px; font-weight:800; letter-spacing:0.8px;"
            )
            lay.addWidget(hdr)

            src_row = QHBoxLayout()
            self.rb_local = QRadioButton("Local Game Files")
            self.rb_cdn = QRadioButton("Download from HoYoverse CDN")
            if cur.get("source_mode") == "cdn":
                self.rb_cdn.setChecked(True)
            else:
                self.rb_local.setChecked(True)
            src_row.addWidget(self.rb_local)
            src_row.addWidget(self.rb_cdn)
            src_row.addStretch()
            lay.addLayout(src_row)

            form = QFormLayout()
            form.setSpacing(8)

            self.local_edit = QLineEdit(str(cur.get("game_root") or ""))
            self.local_edit.setPlaceholderText("Select Star Rail game folder (containing StarRail_Data or Asb)...")
            btn_local = QPushButton("Browse...")
            btn_local.clicked.connect(lambda: self._browse(self.local_edit, "Select Honkai: Star Rail Folder"))
            lr = QHBoxLayout()
            lr.addWidget(self.local_edit, 1)
            lr.addWidget(btn_local)
            form.addRow("Local HSR Folder:", lr)

            self.cdn_region = QComboBox()
            self.cdn_region.addItem("Global (OS)", "global")
            self.cdn_region.addItem("China (CN)", "cn")
            ri = self.cdn_region.findData(cur.get("cdn_region") or "global")
            if ri >= 0:
                self.cdn_region.setCurrentIndex(ri)
            form.addRow("CDN Region:", self.cdn_region)

            self.cdn_lang = QComboBox()
            for lbl, code in (("English", "en-us"), ("Japanese", "ja-jp"), ("Chinese", "zh-cn"), ("Korean", "ko-kr")):
                self.cdn_lang.addItem(lbl, code)
            li = self.cdn_lang.findData(cur.get("cdn_voice_lang") or "en-us")
            if li >= 0:
                self.cdn_lang.setCurrentIndex(li)
            form.addRow("CDN Voice Language:", self.cdn_lang)

            self.cdn_ws_edit = QLineEdit(str(cur.get("cdn_workspace") or hsr_cfg.default_cdn_workspace()))
            btn_ws = QPushButton("Browse...")
            btn_ws.clicked.connect(lambda: self._browse(self.cdn_ws_edit, "Select HSR CDN Workspace Folder"))
            wr = QHBoxLayout()
            wr.addWidget(self.cdn_ws_edit, 1)
            wr.addWidget(btn_ws)
            form.addRow("CDN Workspace:", wr)

            self.chk_auto_pull = QCheckBox("Enable On-Demand HSR CDN pull when available")
            self.chk_auto_pull.setChecked(bool(cur.get("auto_cdn_pull", False)))
            form.addRow("", self.chk_auto_pull)

            self.out_edit = QLineEdit(str(cur.get("export_dir") or hsr_cfg.default_export_dir()))
            btn_out = QPushButton("Browse...")
            btn_out.clicked.connect(lambda: self._browse(self.out_edit, "Select HSR Export Folder"))
            orow = QHBoxLayout()
            orow.addWidget(self.out_edit, 1)
            orow.addWidget(btn_out)
            form.addRow("Export Folder:", orow)
            lay.addLayout(form)

            note = QLabel(
                f"Settings file: {hsr_cfg.HSR_SETTINGS_PATH}\n"
                "Note: HSR CDN downloading uses its own workspace and never touches ZZZ files."
            )
            note.setWordWrap(True)
            note.setStyleSheet("color:#7e7e8a; font-size:10px;")
            lay.addWidget(note)
            lay.addStretch()

            btns = QHBoxLayout()
            btns.addStretch()
            btn_cancel = QPushButton("Cancel")
            btn_cancel.clicked.connect(self.reject)
            btn_save = EndfieldActionButton("SAVE SETTINGS", variant="primary", chamfer=8)
            btn_save.clicked.connect(self._save)
            btns.addWidget(btn_cancel)
            btns.addWidget(btn_save)
            lay.addLayout(btns)

        def _browse(self, edit: QLineEdit, title: str):
            d = QFileDialog.getExistingDirectory(self, title, edit.text() or str(Path.home()))
            if d:
                edit.setText(d)

        def _save(self):
            self.result_settings = {
                "source_mode": "cdn" if self.rb_cdn.isChecked() else "local",
                "game_root": self.local_edit.text().strip(),
                "cdn_region": str(self.cdn_region.currentData() or "global"),
                "cdn_voice_lang": str(self.cdn_lang.currentData() or "en-us"),
                "cdn_workspace": self.cdn_ws_edit.text().strip() or str(hsr_cfg.default_cdn_workspace()),
                "auto_cdn_pull": self.chk_auto_pull.isChecked(),
                "export_dir": self.out_edit.text().strip() or str(hsr_cfg.default_export_dir()),
            }
            self.accept()

    class HsrExplorerWindow(QMainWindow):
        """3-pane Honkai: Star Rail Explorer Studio (isolated from ZZZ config & files)."""

        def __init__(self, initial_root: Path | None = None, *, return_to_launcher_cb=None, parent=None):
            super().__init__(parent)
            self._return_to_launcher_cb = return_to_launcher_cb
            self._settings: dict = hsr_cfg.load_hsr_settings()
            if initial_root is not None and not self._settings.get("game_root"):
                cand = Path(initial_root)
                if cand.is_dir():
                    self._settings["game_root"] = str(cand)
            self._all_rows: list[dict] = []
            self._filtered_rows: list[dict] = []
            self._active_cat: str = "All"
            self._worker: QThread | None = None
            self._scan_worker: _ScanWorker | None = None

            self.setWindowTitle("OpenGacha — Honkai: Star Rail Studio")
            if _base_cfg.LOGO_ICON.is_file():
                self.setWindowIcon(QIcon(str(_base_cfg.LOGO_ICON)))

            scr = QGuiApplication.primaryScreen()
            if scr is not None:
                avail = scr.availableGeometry()
                w = min(1320, max(900, int(avail.width() * 0.92)), avail.width())
                h = min(780, max(580, int(avail.height() * 0.90)), avail.height())
                self.resize(w, h)
                self.move(
                    max(avail.left(), avail.left() + (avail.width() - w) // 2),
                    max(avail.top(), avail.top() + (avail.height() - h) // 2),
                )
            else:
                self.resize(1320, 780)

            self._build_ui()
            QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: (self.search_edit.setFocus(), self.search_edit.selectAll()))
            self._refresh_source_ui()
            self._start_scan()

        def _build_ui(self):
            central = QWidget()
            root_lay = QVBoxLayout(central)
            root_lay.setContentsMargins(0, 0, 0, 0)
            root_lay.setSpacing(0)
            self.setCentralWidget(central)

            root_lay.addWidget(EndfieldHazardBar(3))

            # Top header
            header = QWidget()
            header.setObjectName("headerBanner")
            header.setFixedHeight(50)
            h_lay = QHBoxLayout(header)
            h_lay.setContentsMargins(10, 6, 10, 6)
            h_lay.setSpacing(8)

            if callable(self._return_to_launcher_cb):
                btn_back = QPushButton("◀ HUB")
                btn_back.setObjectName("gamesBackBtn")
                btn_back.setToolTip("Return to OpenGacha Main Launcher")
                btn_back.clicked.connect(self._return_to_launcher_cb)
                h_lay.addWidget(btn_back)

            badge = QLabel("HONKAI: STAR RAIL")
            badge.setStyleSheet(
                "background-color:#0c1d28; color:#38bdf8; border:1px solid #1e4b6e;"
                "padding:4px 8px; font-family:'JetBrains Mono','Consolas',monospace;"
                "font-size:10px; font-weight:800; letter-spacing:0.8px;"
            )
            h_lay.addWidget(badge)

            self.source_lbl = QLabel("No HSR source selected")
            self.source_lbl.setMinimumWidth(0)
            self.source_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.source_lbl.setStyleSheet("color:#8f8f99; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;")
            h_lay.addWidget(self.source_lbl, 1)

            btn_settings = QPushButton("Sources & Settings...")
            btn_settings.setObjectName("viewerBtn")
            btn_settings.clicked.connect(self._open_settings)
            h_lay.addWidget(btn_settings)

            btn_rescan = QPushButton("Rescan")
            btn_rescan.setObjectName("viewerBtn")
            btn_rescan.clicked.connect(self._start_scan)
            h_lay.addWidget(btn_rescan)

            btn_out = QPushButton("Open Exports")
            btn_out.setObjectName("viewerBtn")
            btn_out.clicked.connect(self._open_export_dir)
            h_lay.addWidget(btn_out)

            root_lay.addWidget(header)

            # 3-pane explorer splitter (mirrors ZZZ Basic Mode)
            splitter = QSplitter(Qt.Horizontal)
            splitter.setContentsMargins(8, 8, 8, 8)

            # Pane 1: Auto-sorted category nav
            cats_wrap = QWidget()
            cats_wrap.setMinimumWidth(190)
            cats_wrap.setMaximumWidth(260)
            c_lay = QVBoxLayout(cats_wrap)
            c_lay.setContentsMargins(0, 0, 0, 0)
            c_lay.setSpacing(6)
            c_lay.addWidget(EndfieldSectionHeader("01", "CATEGORIES"))
            self.cat_list = QListWidget()
            self.cat_list.setObjectName("categoryNav")
            self.cat_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.cat_list.setTextElideMode(Qt.ElideMiddle)
            self.cat_list.currentRowChanged.connect(self._on_category_row_changed)
            c_lay.addWidget(self.cat_list, 1)
            splitter.addWidget(cats_wrap)

            # Pane 2: Asset index table
            mid = QWidget()
            mid.setMinimumWidth(280)
            m_lay = QVBoxLayout(mid)
            m_lay.setContentsMargins(4, 0, 4, 0)
            m_lay.setSpacing(6)
            mid_hdr = EndfieldSectionHeader("02", "ASSET INDEX")
            self.count_lbl = QLabel("0")
            self.count_lbl.setObjectName("countPill")
            mid_hdr.add_right_widget(self.count_lbl)
            m_lay.addWidget(mid_hdr)

            frow = QHBoxLayout()
            frow.setSpacing(6)
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText("Search assets... (Ctrl+F)")
            self.search_edit.setClearButtonEnabled(True)
            self.search_edit.textChanged.connect(self._apply_filter)
            frow.addWidget(self.search_edit, 3)

            self.sort_combo = QComboBox()
            self.sort_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.sort_combo.setMinimumContentsLength(8)
            self.sort_combo.addItems(["Sort: Name", "Sort: Size (Largest)", "Sort: Type"])
            self.sort_combo.currentIndexChanged.connect(self._apply_filter)
            frow.addWidget(self.sort_combo, 1)
            m_lay.addLayout(frow)

            self.table = QTableWidget(0, 3)
            self.table.setHorizontalHeaderLabels(["NAME", "TYPE", "SIZE"])
            self.table.setAlternatingRowColors(True)
            self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.table.setEditTriggers(QTableWidget.NoEditTriggers)
            self.table.verticalHeader().setVisible(False)
            hh = self.table.horizontalHeader()
            hh.setSectionResizeMode(0, QHeaderView.Stretch)
            hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
            hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            self.table.itemSelectionChanged.connect(self._on_selection_changed)
            m_lay.addWidget(self.table, 1)
            splitter.addWidget(mid)

            # Pane 3: Inspector + export controls
            detail = QWidget()
            detail.setMinimumWidth(300)
            detail.setMaximumWidth(460)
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

            hero = EndfieldChamferFrame(
                chamfer=14,
                corner_ticks=True,
                hatched_corner=True,
                fill_color="#141417",
                border_color="#292930",
                accent_color="#38bdf8",
                left_rail_width=3,
            )
            h_in = QVBoxLayout(hero)
            h_in.setContentsMargins(14, 12, 14, 12)
            h_in.setSpacing(4)
            self.sel_title = QLabel("Select an HSR asset")
            self.sel_title.setWordWrap(True)
            self.sel_title.setMinimumWidth(0)
            self.sel_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.sel_title.setStyleSheet("font-size:15px; font-weight:800; color:#f2f2ee;")
            self.sel_meta = QLabel("Use 'Sources & Settings...' to pick your HSR folder or CDN.")
            self.sel_meta.setWordWrap(True)
            self.sel_meta.setMinimumWidth(0)
            self.sel_meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.sel_meta.setStyleSheet("color:#8f8f99; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;")
            h_in.addWidget(self.sel_title)
            h_in.addWidget(self.sel_meta)
            ins_lay.addWidget(hero)

            stat_grid = QGridLayout()
            stat_grid.setSpacing(6)
            self.stat_vals: list[QLabel] = []
            for i, key in enumerate(("CATEGORY", "FORMAT", "SIZE", "SOURCE")):
                card = QFrame()
                card.setObjectName("statCard")
                cl = QVBoxLayout(card)
                cl.setContentsMargins(9, 6, 9, 6)
                cl.setSpacing(2)
                kl = QLabel(key)
                kl.setStyleSheet("font-size:9px; font-weight:700; color:#7e7e8a;")
                vl = QLabel("—")
                vl.setMinimumWidth(0)
                vl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                vl.setStyleSheet("font-size:12px; font-weight:600; color:#ecece8;")
                cl.addWidget(kl)
                cl.addWidget(vl)
                stat_grid.addWidget(card, i // 2, i % 2)
                self.stat_vals.append(vl)
            ins_lay.addLayout(stat_grid)

            self.status_lbl = QLabel("IDLE")
            self.status_lbl.setMinimumWidth(0)
            self.status_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.status_lbl.setStyleSheet("color:#38bdf8; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;")
            ins_lay.addWidget(self.status_lbl)

            self.pbar = QProgressBar()
            self.pbar.setRange(0, 0)
            self.pbar.setVisible(False)
            ins_lay.addWidget(self.pbar)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setMinimumHeight(140)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.log_box.setPlaceholderText("opengacha-rs --game hsr output appears here...")
            ins_lay.addWidget(self.log_box, 1)

            # Pinned export destination & action buttons
            out_strip = QFrame()
            out_strip.setObjectName("outputStrip")
            ol = QHBoxLayout(out_strip)
            ol.setContentsMargins(8, 5, 8, 5)
            self.out_lbl = QLabel("")
            self.out_lbl.setMinimumWidth(0)
            self.out_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.out_lbl.setStyleSheet("color:#8f8f99; font-size:11px;")
            btn_chg = QPushButton("Change...")
            btn_chg.setObjectName("viewerBtn")
            btn_chg.clicked.connect(self._open_settings)
            ol.addWidget(self.out_lbl, 1)
            ol.addWidget(btn_chg)
            d_lay.addWidget(out_strip)

            brow = QHBoxLayout()
            brow.setSpacing(6)
            self.btn_export_glb = EndfieldActionButton("EXPORT GLB", variant="primary", chamfer=8)
            self.btn_export_glb.setEnabled(False)
            self.btn_export_glb.clicked.connect(self._export_selected_glb)
            self.btn_export_assets = QPushButton("Textures / Mats")
            self.btn_export_assets.setEnabled(False)
            self.btn_export_assets.clicked.connect(self._export_selected_assets)
            self.btn_inspect = QPushButton("Inspect")
            self.btn_inspect.setEnabled(False)
            self.btn_inspect.clicked.connect(self._inspect_selected)
            brow.addWidget(self.btn_export_glb, 1)
            brow.addWidget(self.btn_export_assets)
            brow.addWidget(self.btn_inspect)
            d_lay.addLayout(brow)

            splitter.addWidget(detail)
            splitter.setSizes([225, 650, 415])
            splitter.setStretchFactor(1, 2)
            splitter.setStretchFactor(2, 1)
            root_lay.addWidget(splitter, 1)

        def _refresh_source_ui(self):
            mode = self._settings.get("source_mode", "local")
            exp_dir = hsr_cfg.get_hsr_export_dir(self._settings)
            self.out_lbl.setText(f"Export To: {exp_dir}")
            self.out_lbl.setToolTip(str(exp_dir))
            if mode == "cdn":
                reg = str(self._settings.get("cdn_region") or "global").upper()
                lang = str(self._settings.get("cdn_voice_lang") or "en-us").upper()
                ws = self._settings.get("cdn_workspace") or str(hsr_cfg.default_cdn_workspace())
                self.source_lbl.setText(f"CDN // {reg} // {lang}  |  {ws}")
                self.source_lbl.setToolTip(ws)
            else:
                gr = str(self._settings.get("game_root") or "")
                self.source_lbl.setText(f"LOCAL // {gr}" if gr else "NO HSR FOLDER SET — CLICK 'Sources & Settings...'")
                self.source_lbl.setToolTip(gr or "Click Sources & Settings... to select your HSR install or CDN")

        def _populate_categories(self):
            counts: dict[str, int] = {"All": len(self._all_rows)}
            for r in self._all_rows:
                counts[r["category"]] = counts.get(r["category"], 0) + 1
            prev_cat = self._active_cat
            self.cat_list.blockSignals(True)
            self.cat_list.clear()
            hdr_font = QFont(self.cat_list.font())
            hdr_font.setBold(True)
            hdr_font.setPointSize(9)
            sel_row = -1
            for key, label in CATEGORY_DEFS:
                if key is None:
                    it = QListWidgetItem(label)
                    it.setFlags(Qt.NoItemFlags)
                    it.setFont(hdr_font)
                    it.setForeground(QColor("#7e7e8a"))
                else:
                    n = counts.get(key, 0)
                    it = QListWidgetItem(f"{label} ({n:,})")
                    it.setData(Qt.UserRole, key)
                    if key == prev_cat:
                        sel_row = self.cat_list.count()
                self.cat_list.addItem(it)
            if sel_row < 0:
                sel_row = 1  # "All"
            self.cat_list.setCurrentRow(sel_row)
            self.cat_list.blockSignals(False)

        def _on_category_row_changed(self, row: int):
            it = self.cat_list.item(row)
            if it is None:
                return
            key = it.data(Qt.UserRole)
            if key:
                self._active_cat = str(key)
                self._apply_filter()

        def _selected_row(self) -> dict | None:
            r = self.table.currentRow()
            if 0 <= r < len(self._filtered_rows):
                return self._filtered_rows[r]
            return None

        def _on_selection_changed(self):
            row = self._selected_row()
            has = row is not None
            busy = self._worker is not None and self._worker.isRunning()
            self.btn_inspect.setEnabled(has and not busy)
            self.btn_export_glb.setEnabled(has and not busy)
            self.btn_export_assets.setEnabled(has and not busy)
            if row is not None:
                is_audio = row["ext"] in (".pck", ".bnk")
                self.sel_title.setText(row["display"])
                self.sel_title.setToolTip(str(row["path"]))
                self.sel_meta.setText(row["rel"])
                self.sel_meta.setToolTip(str(row["path"]))
                self.stat_vals[0].setText(row["category"])
                self.stat_vals[1].setText(row["ext"].lstrip(".").upper())
                self.stat_vals[2].setText(human_size(row["size"]))
                self.stat_vals[3].setText("CDN" if self._settings.get("source_mode") == "cdn" else "Local")
                self.btn_export_glb.setText("EXTRACT WAV" if is_audio else "EXPORT GLB")
                self.btn_export_assets.setVisible(not is_audio)
            else:
                self.sel_title.setText("Select an HSR asset")
                self.sel_meta.setText(
                    "No HSR files loaded yet — click 'Sources & Settings...' to choose your Star Rail folder or CDN."
                    if not self._all_rows else "Choose an item from the Asset Index."
                )
                for vl in self.stat_vals:
                    vl.setText("—")

        def _open_settings(self):
            dlg = _HsrSettingsDialog(self._settings, self)
            if dlg.exec() == QDialog.Accepted and dlg.result_settings is not None:
                self._settings = dlg.result_settings
                hsr_cfg.save_hsr_settings(self._settings)
                self._refresh_source_ui()
                self._start_scan()

        def _open_export_dir(self):
            out = hsr_cfg.get_hsr_export_dir(self._settings)
            out.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(out.resolve())))

        def _start_scan(self):
            if self._scan_worker is not None and self._scan_worker.isRunning():
                return
            src = hsr_cfg.get_hsr_active_source_root(self._settings)
            if src is None:
                self._on_scan_done([])
                self.status_lbl.setText("NO HSR SOURCE CONFIGURED")
                return
            self.status_lbl.setText("SCANNING HSR CONTAINERS...")
            self.pbar.setVisible(True)
            self._scan_worker = _ScanWorker(src, self)
            self._scan_worker.finished_rows.connect(self._on_scan_done)
            self._scan_worker.start()

        def _on_scan_done(self, rows: list):
            self._all_rows = rows
            self.pbar.setVisible(False)
            self.status_lbl.setText(
                f"INDEXED {len(rows):,} HSR CONTAINER(S)" if rows else "0 HSR CONTAINERS FOUND"
            )
            self._populate_categories()
            self._apply_filter()

        def _apply_filter(self):
            q = self.search_edit.text().strip().lower()
            cat = self._active_cat
            rows = [
                r for r in self._all_rows
                if (cat == "All" or r["category"] == cat)
                and (not q or q in r["rel"].lower() or q in r["display"].lower())
            ]
            s_idx = self.sort_combo.currentIndex()
            if s_idx == 1:
                rows.sort(key=lambda r: -r["size"])
            elif s_idx == 2:
                rows.sort(key=lambda r: (r["category"], r["display"].lower()))
            else:
                rows.sort(key=lambda r: r["display"].lower())
            self._filtered_rows = rows
            self.count_lbl.setText(f"{len(rows):,}")
            self.table.setRowCount(len(rows))
            for i, r in enumerate(rows):
                nm = QTableWidgetItem(r["display"])
                nm.setToolTip(r["rel"])
                self.table.setItem(i, 0, nm)
                self.table.setItem(i, 1, QTableWidgetItem(r["category"]))
                self.table.setItem(i, 2, QTableWidgetItem(human_size(r["size"])))
            self._on_selection_changed()

        def _run_rust(self, args: list[str], label: str):
            if self._worker is not None and self._worker.isRunning():
                return
            self.log_box.clear()
            self.status_lbl.setText(label.upper())
            self.pbar.setVisible(True)
            self.btn_inspect.setEnabled(False)
            self.btn_export_glb.setEnabled(False)
            self.btn_export_assets.setEnabled(False)
            self._worker = _CmdWorker(args, label, self)
            self._worker.log_line.connect(self.log_box.appendPlainText)
            self._worker.done.connect(self._on_cmd_done)
            self._worker.start()

        def _on_cmd_done(self, rc: int, label: str):
            self.pbar.setVisible(False)
            self.status_lbl.setText(f"DONE // {label}" if rc == 0 else f"FAILED (rc={rc}) // {label}")
            self._on_selection_changed()

        def _inspect_selected(self):
            row = self._selected_row()
            if not row:
                return
            if row["ext"] == ".pck":
                self._run_rust(["pck-list", str(row["path"]), "--limit", "100"], f"Inspect {row['name']}")
            else:
                self._run_rust(["bundle-list", str(row["path"]), "--objects", "--limit", "80"], f"Inspect {row['name']}")

        def _export_selected_glb(self):
            row = self._selected_row()
            if not row:
                return
            out_dir = hsr_cfg.get_hsr_export_dir(self._settings) / row["category"] / row["path"].stem
            out_dir.mkdir(parents=True, exist_ok=True)
            if row["ext"] == ".pck":
                self._run_rust(["pck-extract", str(row["path"]), "--out", str(out_dir), "--wav"], f"Extract {row['name']}")
            elif row["ext"] == ".bnk":
                self._run_rust(["inspect", str(row["path"])], f"Inspect {row['name']}")
            else:
                glb_p = out_dir / f"{row['path'].stem}.glb"
                self._run_rust(
                    ["export", str(row["path"]), "--out", str(out_dir), "--scene", "--scene-out", str(glb_p), "--skip-proxies"],
                    f"Export {row['name']}",
                )

        def _export_selected_assets(self):
            row = self._selected_row()
            if not row:
                return
            out_dir = hsr_cfg.get_hsr_export_dir(self._settings) / row["category"] / row["path"].stem
            out_dir.mkdir(parents=True, exist_ok=True)
            self._run_rust(
                ["export", str(row["path"]), "--out", str(out_dir), "--types", "Texture2D,Material,Shader"],
                f"Export Assets {row['name']}",
            )

        def closeEvent(self, event):
            for th in (self._worker, self._scan_worker):
                if th is not None and th.isRunning():
                    th.wait(1500)
            super().closeEvent(event)

    return HsrExplorerWindow
