"""Honkai: Star Rail Explorer Studio GUI — full ZZZ-parity Endfield UX, Asset Map, Queue & 3D Viewer."""
from __future__ import annotations

import re
import subprocess
from collections import deque
from pathlib import Path

from openzenless import config as _base_cfg, rust_bridge
from openzenless.containers import human_size
from opengacha.theme import build_endfield_kit
from . import cdn as hsr_cdn, exporters as hsr_exp, indexer as hsr_idx, settings as hsr_cfg

HSR_EXTS = {".asb", ".block", ".blk", ".unity3d", ".bundle", ".pck", ".bnk"}

CATEGORY_DEFS = (
    (None, "OVERVIEW"),
    ("All", "All Indexed Entries"),
    (None, "3D MODELS"),
    ("Characters", "Characters"),
    ("Monsters", "Enemies & Bosses"),
    ("NPCs", "NPCs"),
    ("Weapons", "Weapons & Light Cones"),
    ("Props", "Props & Objects"),
    (None, "WORLDS & FX"),
    ("Stages", "Stages & Maps"),
    ("Effects", "VFX & Effects"),
    ("Story", "Story & Cutscenes"),
    (None, "2D & AUDIO"),
    ("UI", "UI & Sprites"),
    ("Audio", "Audio (.pck / .bnk)"),
    (None, "MISC"),
    ("Other", "Other Assets"),
)

_PREFIX_RE = re.compile(r"^(?:art|avatar|char|monster|boss|npc|weapon|lightcone|stage|prop|ui|sprite|eff)[_\-]+", re.I)


def classify_hsr_name(name: str) -> str:
    return hsr_idx.classify_hsr_path(name)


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
    from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QKeySequence, QPixmap, QShortcut
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QComboBox,
        QDialog,
        QFileDialog,
        QFormLayout,
        QFrame,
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
        QRadioButton,
        QScrollArea,
        QSplitter,
        QStackedWidget,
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
        done = Signal(int, str, str)  # rc, label, extra_path

        def __init__(self, args: list[str], label: str, extra_path: str = "", parent=None):
            super().__init__(parent)
            self._args = args
            self._label = label
            self._extra_path = extra_path

        def run(self):
            bin_p = rust_bridge.find_rust_bin()
            if bin_p is None:
                self.log_line.emit("[ERROR] HoYoverse Common Assets (opengacha-rs) is not installed.")
                self.done.emit(1, self._label, "")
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
                self.done.emit(int(proc.wait()), self._label, self._extra_path)
            except Exception as exc:
                self.log_line.emit(f"[ERROR] {exc}")
                self.done.emit(1, self._label, "")

    class _ExportEntryWorker(QThread):
        log_line = Signal(str)
        done = Signal(int, str, str, bool)  # rc, label, out_path, open_viewer

        def __init__(
            self,
            game_root: Path,
            export_root: Path,
            entry: dict,
            *,
            mode: str = "glb",
            asset_types: str = "Texture2D,Material,Sprite",
            open_viewer: bool = False,
            parent=None,
        ):
            super().__init__(parent)
            self._game_root = game_root
            self._export_root = export_root
            self._entry = entry
            self._mode = mode
            self._asset_types = asset_types
            self._open_viewer = open_viewer

        def run(self):
            label = str(self._entry.get("display") or self._entry.get("key") or "HSR Asset")
            try:
                if self._mode == "glb":
                    rc, glb_p = hsr_exp.export_hsr_entry_glb(
                        self._game_root,
                        self._export_root,
                        self._entry,
                        include_animations=True,
                        export_textures=True,
                        export_materials=True,
                        export_shaders=False,
                        log_cb=self.log_line.emit,
                    )
                    self.done.emit(rc, label, str(glb_p) if glb_p else "", self._open_viewer)
                else:
                    rc, dest_p = hsr_exp.export_hsr_entry_assets(
                        self._game_root,
                        self._export_root,
                        self._entry,
                        asset_types=self._asset_types,
                        log_cb=self.log_line.emit,
                    )
                    self.done.emit(rc, label, str(dest_p) if dest_p else "", False)
            except Exception as exc:
                self.log_line.emit(f"[ERROR] {exc}")
                self.done.emit(1, label, "", False)

    class _MapBuildWorker(QThread):
        log_line = Signal(str)
        progress = Signal(int, str)
        finished_map = Signal(object, str)  # dict | None, err

        def __init__(self, game_root: Path, parent=None):
            super().__init__(parent)
            self._game_root = game_root

        def run(self):
            try:
                doc = hsr_idx.build_hsr_asset_map(
                    self._game_root,
                    log_cb=self.log_line.emit,
                    progress_cb=lambda pct, msg: self.progress.emit(int(pct), str(msg)),
                )
                self.finished_map.emit(doc, "")
            except Exception as exc:
                self.finished_map.emit(None, str(exc))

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

            self.btn_cdn_dl = QPushButton("Download HSR PC Build from CDN")
            self.btn_cdn_dl.clicked.connect(self._start_cdn_download)
            form.addRow("", self.btn_cdn_dl)

            self.cdn_prog = QProgressBar()
            self.cdn_prog.setVisible(False)
            form.addRow("", self.cdn_prog)

            self.cdn_status = QLabel("")
            self.cdn_status.setWordWrap(True)
            self.cdn_status.setStyleSheet("color:#9aa2b3; font-size:10px;")
            form.addRow("", self.cdn_status)
            self._cdn_thread = None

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

        def _start_cdn_download(self):
            if self._cdn_thread is not None and self._cdn_thread.isRunning():
                return
            ws = Path(self.cdn_ws_edit.text().strip() or str(hsr_cfg.default_cdn_workspace()))
            reg = str(self.cdn_region.currentData() or "global")
            lang = str(self.cdn_lang.currentData() or "en-us")
            self.btn_cdn_dl.setEnabled(False)
            self.cdn_prog.setVisible(True)
            self.cdn_prog.setRange(0, 100)
            self.cdn_prog.setValue(0)
            self.cdn_status.setText("Connecting to HoYoverse CDN...")

            class _HsrCdnThread(QThread):
                prog = Signal(int, str)
                done = Signal(bool, str)

                def run(inner_self):
                    try:
                        hsr_cdn.download_hsr_pc_build(
                            ws,
                            region=reg,
                            profile="assets",
                            voice_langs=(lang,) if lang else (),
                            progress_cb=lambda p, m: inner_self.prog.emit(int(p), str(m)),
                        )
                        inner_self.done.emit(True, f"HSR CDN ready at {ws}")
                    except Exception as exc:
                        inner_self.done.emit(False, str(exc))

            t = _HsrCdnThread(self)
            t.prog.connect(lambda p, m: (self.cdn_prog.setValue(p), self.cdn_status.setText(m)))
            t.done.connect(lambda ok, msg: (
                self.btn_cdn_dl.setEnabled(True),
                self.cdn_status.setText(msg),
                self.rb_cdn.setChecked(True) if ok else None,
            ))
            self._cdn_thread = t
            t.start()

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
        """ZZZ-parity Honkai: Star Rail Studio (Basic Asset Map, Advanced Containers, 3D Viewer, Queue)."""

        def __init__(self, initial_root: Path | None = None, *, return_to_launcher_cb=None, parent=None):
            super().__init__(parent)
            self._return_to_launcher_cb = return_to_launcher_cb
            self._settings: dict = hsr_cfg.load_hsr_settings()
            if initial_root is not None and not self._settings.get("game_root"):
                cand = Path(initial_root)
                if cand.is_dir():
                    self._settings["game_root"] = str(cand)

            # Basic (asset map) state
            self._map_doc: dict | None = None
            self._map_entries: list[dict] = []
            self._filtered_entries: list[dict] = []
            self._active_cat: str = "All"

            # Advanced (raw container) state
            self._all_rows: list[dict] = []
            self._filtered_rows: list[dict] = []

            # Workers & Queue state
            self._worker: QThread | None = None
            self._scan_worker: _ScanWorker | None = None
            self._map_worker: _MapBuildWorker | None = None
            self._queue: deque[dict] = deque()
            self._queue_history: list[str] = []
            self._queue_running: bool = False
            self._viewer_widget = None

            self.setWindowTitle("OpenGacha — Honkai: Star Rail Studio")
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

            self._build_ui()
            QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
            self._refresh_source_ui()
            self._load_cached_map()
            self._start_scan()

        def _focus_search(self):
            idx = self.stack.currentIndex()
            if idx == 0:
                self.search_edit.setFocus()
                self.search_edit.selectAll()
            elif idx == 1:
                self.adv_search_edit.setFocus()
                self.adv_search_edit.selectAll()

        def _build_ui(self):
            self.setStyleSheet(
                "QMainWindow, QWidget#hsrRoot { background:#0b0c0f; color:#eceef2; }"
                "QLabel { color:#eceef2; }"
                "QLineEdit, QComboBox { background:#111319; color:#eceef2; border:1px solid #262b38;"
                "  padding:5px 8px; font-family:'JetBrains Mono','Consolas',monospace; font-size:11px; }"
                "QLineEdit:focus, QComboBox:focus { border-color:#38bdf8; }"
                "QListWidget { background:#0e1015; border:1px solid #1e232e; color:#cfd3dc;"
                "  font-family:'JetBrains Mono','Consolas',monospace; font-size:11px; outline:0; }"
                "QListWidget::item { padding:6px 10px; border-left:2px solid transparent; }"
                "QListWidget::item:selected { background:#161b26; color:#38bdf8; border-left:2px solid #38bdf8; }"
                "QTableWidget { background:#0e1015; border:1px solid #1e232e; color:#eceef2;"
                "  gridline-color:#191d27; font-size:11px; selection-background-color:#1a2232; }"
                "QHeaderView::section { background:#13161e; color:#8b92a2; border:0; border-bottom:1px solid #262b38;"
                "  padding:5px 8px; font-family:'JetBrains Mono','Consolas',monospace; font-size:10px; font-weight:700; }"
                "QPushButton { background:#171a22; color:#eceef2; border:1px solid #2a303f;"
                "  padding:6px 11px; font-family:'JetBrains Mono','Consolas',monospace; font-size:10px; font-weight:700; }"
                "QPushButton:hover { border-color:#38bdf8; color:#38bdf8; }"
                "QPushButton:checked { background:#182436; border-color:#38bdf8; color:#38bdf8; }"
                "QPushButton:disabled { color:#4f5666; border-color:#1c202a; }"
                "QPlainTextEdit { background:#08090c; color:#b9c0cf; border:1px solid #1e232e;"
                "  font-family:'JetBrains Mono','Consolas',monospace; font-size:10px; }"
                "QProgressBar { background:#13161e; border:1px solid #262b38; height:10px; text-align:center; font-size:9px; color:#cfd3dc; }"
                "QProgressBar::chunk { background:#38bdf8; }"
                "QMenu { background:#12151d; color:#eceef2; border:1px solid #2a303f; }"
                "QMenu::item:selected { background:#1a2232; color:#38bdf8; }"
            )

            root = QWidget(objectName="hsrRoot")
            self.setCentralWidget(root)
            outer = QVBoxLayout(root)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(0)
            outer.addWidget(EndfieldHazardBar(height=4))

            # Top Header Bar
            hdr = QFrame()
            hdr.setStyleSheet("background:#0f1117; border-bottom:1px solid #202530;")
            hl = QHBoxLayout(hdr)
            hl.setContentsMargins(14, 8, 14, 8)
            hl.setSpacing(8)

            brand = QLabel("OPENGACHA  //  HSR STUDIO")
            brand.setStyleSheet(
                "color:#38bdf8; font-family:'JetBrains Mono','Consolas',monospace;"
                "font-size:12px; font-weight:900; letter-spacing:1.2px;"
            )
            hl.addWidget(brand)

            self.source_pill = QLabel("SOURCE: NOT SET")
            self.source_pill.setStyleSheet(
                "color:#9aa2b3; background:#151821; border:1px solid #262b38; padding:3px 7px;"
                "font-family:'JetBrains Mono','Consolas',monospace; font-size:9px; font-weight:700;"
            )
            hl.addWidget(self.source_pill)
            hl.addSpacing(8)

            # 3-Mode Tab Bar matching ZZZ
            self.btn_tab_basic = QPushButton("01 // BASIC")
            self.btn_tab_adv = QPushButton("02 // ADVANCED")
            self.btn_tab_3d = QPushButton("03 // 3D VIEWER")
            for idx, btn in enumerate((self.btn_tab_basic, self.btn_tab_adv, self.btn_tab_3d)):
                btn.setCheckable(True)
                btn.clicked.connect(lambda _=False, i=idx: self._switch_tab(i))
                hl.addWidget(btn)
            self.btn_tab_basic.setChecked(True)

            hl.addStretch()

            self.btn_queue_toggle = QPushButton("Queue (0)")
            self.btn_queue_toggle.setCheckable(True)
            self.btn_queue_toggle.clicked.connect(self._toggle_queue_drawer)
            hl.addWidget(self.btn_queue_toggle)

            btn_rebuild = QPushButton("REBUILD MAP")
            btn_rebuild.setToolTip("Index all HSR .block/.asb containers via opengacha-rs into hsr_asset_map.json")
            btn_rebuild.clicked.connect(self._start_build_map)
            hl.addWidget(btn_rebuild)
            self.btn_rebuild_map = btn_rebuild

            btn_settings = QPushButton("SETTINGS")
            btn_settings.clicked.connect(self._open_settings)
            hl.addWidget(btn_settings)

            btn_out = QPushButton("OUTPUT")
            btn_out.clicked.connect(self._open_export_dir)
            hl.addWidget(btn_out)

            if self._return_to_launcher_cb is not None:
                btn_back = QPushButton("SWITCH GAME")
                btn_back.clicked.connect(self._return_to_launcher_cb)
                hl.addWidget(btn_back)

            outer.addWidget(hdr)

            # Collapsible Queue Drawer
            self.queue_drawer = QFrame()
            self.queue_drawer.setStyleSheet("background:#0c0e13; border-bottom:1px solid #202530;")
            self.queue_drawer.setVisible(False)
            ql = QVBoxLayout(self.queue_drawer)
            ql.setContentsMargins(14, 6, 14, 6)
            ql.setSpacing(4)
            qtop = QHBoxLayout()
            self.queue_status_lbl = QLabel("Queue idle")
            self.queue_status_lbl.setStyleSheet("color:#9aa2b3; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;")
            qtop.addWidget(self.queue_status_lbl, 1)
            btn_qclear = QPushButton("Clear Done")
            btn_qclear.clicked.connect(self._clear_queue_history)
            qtop.addWidget(btn_qclear)
            ql.addLayout(qtop)
            self.queue_list = QListWidget()
            self.queue_list.setMaximumHeight(110)
            ql.addWidget(self.queue_list)
            outer.addWidget(self.queue_drawer)

            # Main Stacked Pages
            self.stack = QStackedWidget()
            outer.addWidget(self.stack, 1)

            self.stack.addWidget(self._build_basic_page())
            self.stack.addWidget(self._build_advanced_page())
            self.stack.addWidget(self._build_viewer_placeholder())

            # Bottom Status + Progress Strip
            bot = QFrame()
            bot.setStyleSheet("background:#0f1117; border-top:1px solid #202530;")
            bl = QHBoxLayout(bot)
            bl.setContentsMargins(14, 5, 14, 5)
            bl.setSpacing(10)
            self.status_lbl = QLabel("Ready.")
            self.status_lbl.setStyleSheet("color:#9aa2b3; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;")
            bl.addWidget(self.status_lbl, 1)
            self.prog_bar = QProgressBar()
            self.prog_bar.setFixedWidth(220)
            self.prog_bar.setValue(0)
            self.prog_bar.setVisible(False)
            bl.addWidget(self.prog_bar)
            outer.addWidget(bot)

        def _build_basic_page(self) -> QWidget:
            page = QWidget()
            lay = QVBoxLayout(page)
            lay.setContentsMargins(10, 8, 10, 8)
            lay.setSpacing(6)

            split = QSplitter(Qt.Horizontal)
            split.setChildrenCollapsible(False)

            # Pane 1: Categories
            p1 = QWidget()
            l1 = QVBoxLayout(p1)
            l1.setContentsMargins(0, 0, 0, 0)
            l1.setSpacing(4)
            l1.addWidget(EndfieldSectionHeader("01", "CATEGORIES"))
            self.cat_list = QListWidget()
            self.cat_list.currentRowChanged.connect(self._on_category_row_changed)
            l1.addWidget(self.cat_list, 1)
            p1.setMinimumWidth(190)
            p1.setMaximumWidth(260)
            split.addWidget(p1)

            # Pane 2: Asset Index
            p2 = QWidget()
            l2 = QVBoxLayout(p2)
            l2.setContentsMargins(0, 0, 0, 0)
            l2.setSpacing(4)
            l2.addWidget(EndfieldSectionHeader("02", "ASSET INDEX"))

            bar = QHBoxLayout()
            bar.setSpacing(6)
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText("Search characters, monsters, stages, UI... (Ctrl+F)")
            self.search_edit.textChanged.connect(self._apply_filter)
            bar.addWidget(self.search_edit, 1)
            self.sort_combo = QComboBox()
            self.sort_combo.addItem("Name A→Z", "name")
            self.sort_combo.addItem("Asset Count ↓", "count")
            self.sort_combo.addItem("Block Count ↓", "blocks")
            self.sort_combo.currentIndexChanged.connect(self._apply_filter)
            bar.addWidget(self.sort_combo)
            l2.addLayout(bar)

            self.entry_table = QTableWidget(0, 4)
            self.entry_table.setHorizontalHeaderLabels(["✓", "NAME", "CATEGORY", "ASSETS"])
            self.entry_table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.entry_table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.entry_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.entry_table.verticalHeader().setVisible(False)
            self.entry_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
            self.entry_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
            self.entry_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
            self.entry_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
            self.entry_table.itemSelectionChanged.connect(self._on_entry_selection_changed)
            l2.addWidget(self.entry_table, 1)
            split.addWidget(p2)

            # Pane 3: Inspector (uncluttered 2 primary buttons + More ▾)
            p3 = QWidget()
            l3 = QVBoxLayout(p3)
            l3.setContentsMargins(0, 0, 0, 0)
            l3.setSpacing(6)
            l3.addWidget(EndfieldSectionHeader("03", "INSPECTOR"))

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            ins_body = QWidget()
            il = QVBoxLayout(ins_body)
            il.setContentsMargins(6, 6, 6, 6)
            il.setSpacing(8)

            card = EndfieldChamferFrame(border_color="#262b38", fill_color="#111319", chamfer=8)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(6)
            self.ins_preview = QLabel()
            self.ins_preview.setAlignment(Qt.AlignCenter)
            self.ins_preview.setMaximumHeight(180)
            self.ins_preview.setVisible(False)
            self.ins_preview.setStyleSheet("background:#0b0c0f; border:1px solid #1e232e; padding:4px;")
            cl.addWidget(self.ins_preview)
            self.ins_title = QLabel("Select an entry")
            self.ins_title.setWordWrap(True)
            self.ins_title.setStyleSheet("font-size:14px; font-weight:800; color:#eceef2;")
            cl.addWidget(self.ins_title)
            self.ins_sub = QLabel("—")
            self.ins_sub.setWordWrap(True)
            self.ins_sub.setStyleSheet("color:#8b92a2; font-family:'JetBrains Mono','Consolas',monospace; font-size:10px;")
            cl.addWidget(self.ins_sub)
            self.ins_meta = QLabel("")
            self.ins_meta.setWordWrap(True)
            self.ins_meta.setStyleSheet("color:#cfd3dc; font-family:'JetBrains Mono','Consolas',monospace; font-size:10px;")
            cl.addWidget(self.ins_meta)
            il.addWidget(card)

            # Clean 2-button + More ▾ row matching ZZZ
            act_row = QHBoxLayout()
            act_row.setSpacing(6)
            self.btn_primary_export = EndfieldActionButton("EXPORT GLB", variant="primary", chamfer=6)
            self.btn_primary_export.clicked.connect(lambda: self._queue_selected_entry(mode="glb", open_viewer=False))
            self.btn_primary_export.setEnabled(False)
            act_row.addWidget(self.btn_primary_export, 1)

            self.btn_view3d = QPushButton("3D VIEWER")
            self.btn_view3d.clicked.connect(self._open_selected_in_3d)
            self.btn_view3d.setEnabled(False)
            act_row.addWidget(self.btn_view3d)

            self.btn_more = QPushButton("More ▾")
            self.more_menu = QMenu(self)
            self.act_exp_tex = self.more_menu.addAction("Export Textures & Materials")
            self.act_exp_tex.triggered.connect(lambda: self._queue_selected_entry(mode="assets", asset_types="Texture2D,Material,Sprite"))
            self.act_exp_shaders = self.more_menu.addAction("Export Shaders")
            self.act_exp_shaders.triggered.connect(lambda: self._queue_selected_entry(mode="assets", asset_types="Shader"))
            self.act_exp_anims = self.more_menu.addAction("Export Animations (.anim)")
            self.act_exp_anims.triggered.connect(lambda: self._queue_selected_entry(mode="assets", asset_types="AnimationClip"))
            self.more_menu.addSeparator()
            self.act_open_entry_dir = self.more_menu.addAction("Open Export Folder")
            self.act_open_entry_dir.triggered.connect(self._open_selected_export_folder)
            self.act_copy_key = self.more_menu.addAction("Copy Container Key")
            self.act_copy_key.triggered.connect(self._copy_selected_key)
            self.btn_more.setMenu(self.more_menu)
            self.btn_more.setEnabled(False)
            act_row.addWidget(self.btn_more)
            il.addLayout(act_row)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setPlaceholderText("Export & indexing log output appears here...")
            il.addWidget(self.log_box, 1)

            scroll.setWidget(ins_body)
            l3.addWidget(scroll, 1)
            p3.setMinimumWidth(300)
            split.addWidget(p3)

            split.setStretchFactor(0, 0)
            split.setStretchFactor(1, 3)
            split.setStretchFactor(2, 2)
            lay.addWidget(split, 1)
            return page

        def _build_advanced_page(self) -> QWidget:
            page = QWidget()
            lay = QVBoxLayout(page)
            lay.setContentsMargins(10, 8, 10, 8)
            lay.setSpacing(6)

            top = QHBoxLayout()
            top.setSpacing(6)
            self.adv_search_edit = QLineEdit()
            self.adv_search_edit.setPlaceholderText("Filter raw .block / .asb / .pck / .bnk files...")
            self.adv_search_edit.textChanged.connect(self._apply_adv_filter)
            top.addWidget(self.adv_search_edit, 1)
            btn_rescan = QPushButton("RESCAN CONTAINERS")
            btn_rescan.clicked.connect(self._start_scan)
            top.addWidget(btn_rescan)
            self.btn_adv_inspect = QPushButton("INSPECT")
            self.btn_adv_inspect.clicked.connect(self._inspect_selected)
            self.btn_adv_inspect.setEnabled(False)
            top.addWidget(self.btn_adv_inspect)
            self.btn_adv_glb = QPushButton("EXPORT GLB")
            self.btn_adv_glb.clicked.connect(self._export_selected_glb)
            self.btn_adv_glb.setEnabled(False)
            top.addWidget(self.btn_adv_glb)
            self.btn_adv_assets = QPushButton("EXPORT TEXTURES/MATS")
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
            lbl = QLabel("Open an exported HSR .glb from 01 // BASIC to launch the 3D Viewer.")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("color:#7e8699; font-family:'JetBrains Mono','Consolas',monospace; font-size:11px;")
            vl.addWidget(lbl)
            return self._viewer_host

        def _ensure_viewer_widget(self):
            if self._viewer_widget is not None:
                return self._viewer_widget
            try:
                from openzenless.viewer3d import GL3DViewerWidget
            except Exception as exc:
                self._log(f"[ERROR] 3D Viewer unavailable: {exc}")
                return None
            lay = self._viewer_host.layout()
            while lay.count():
                item = lay.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            self._viewer_widget = GL3DViewerWidget(parent=self._viewer_host)
            lay.addWidget(self._viewer_widget, 1)
            return self._viewer_widget

        def _switch_tab(self, idx: int):
            self.stack.setCurrentIndex(idx)
            for i, b in enumerate((self.btn_tab_basic, self.btn_tab_adv, self.btn_tab_3d)):
                b.setChecked(i == idx)
            if idx == 2:
                self._ensure_viewer_widget()

        def _toggle_queue_drawer(self):
            self.queue_drawer.setVisible(self.btn_queue_toggle.isChecked())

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

        def _active_root(self) -> Path | None:
            return hsr_cfg.get_hsr_active_source_root(self._settings)

        def _refresh_source_ui(self):
            mode = str(self._settings.get("source_mode") or "local").upper()
            root = self._active_root()
            if root is not None:
                self.source_pill.setText(f"{mode}: {root.name}")
                self.source_pill.setStyleSheet(
                    "color:#38bdf8; background:#121c2a; border:1px solid #26415e; padding:3px 7px;"
                    "font-family:'JetBrains Mono','Consolas',monospace; font-size:9px; font-weight:700;"
                )
            else:
                self.source_pill.setText(f"{mode}: NOT SET")
                self.source_pill.setStyleSheet(
                    "color:#f59e0b; background:#231b10; border:1px solid #523b1a; padding:3px 7px;"
                    "font-family:'JetBrains Mono','Consolas',monospace; font-size:9px; font-weight:700;"
                )

        def _load_cached_map(self):
            doc = hsr_idx.load_hsr_asset_map()
            if doc and isinstance(doc.get("entries"), list):
                self._map_doc = doc
                self._map_entries = doc["entries"]
                self.status_lbl.setText(
                    f"Loaded HSR Asset Map: {len(self._map_entries):,} entries "
                    f"({doc.get('blocks_indexed', 0):,} blocks, {doc.get('total_assets', 0):,} assets)"
                )
            else:
                self._map_doc = None
                self._map_entries = []
                self.status_lbl.setText("No HSR asset map cached yet — click REBUILD MAP to index your HSR folder.")
            self._populate_categories()
            self._apply_filter()

        def _populate_categories(self):
            counts: dict[str, int] = {"All": len(self._map_entries)}
            for e in self._map_entries:
                c = str(e.get("category") or "Other")
                counts[c] = counts.get(c, 0) + 1
            self.cat_list.blockSignals(True)
            self.cat_list.clear()
            sel_row = 1
            for cat_key, label in CATEGORY_DEFS:
                if cat_key is None:
                    hdr = QListWidgetItem(label)
                    hdr.setFlags(Qt.NoItemFlags)
                    hdr.setForeground(QColor("#5b6478"))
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
            sort_mode = str(self.sort_combo.currentData() or "name")
            rows = []
            for e in self._map_entries:
                if self._active_cat != "All" and e.get("category") != self._active_cat:
                    continue
                if q:
                    hay = f"{e.get('display', '')} {e.get('key', '')} {e.get('category', '')}".lower()
                    if q not in hay:
                        continue
                rows.append(e)
            if sort_mode == "count":
                rows.sort(key=lambda e: (-int(e.get("count") or 0), str(e.get("display") or "").lower()))
            elif sort_mode == "blocks":
                rows.sort(key=lambda e: (-len(e.get("blocks") or []), str(e.get("display") or "").lower()))
            else:
                rows.sort(key=lambda e: (str(e.get("display") or "").lower(), str(e.get("key") or "").lower()))
            self._filtered_entries = rows
            exp_root = hsr_cfg.get_hsr_export_dir(self._settings)
            display_rows = rows[:2000]
            self.entry_table.setRowCount(len(display_rows))
            for i, e in enumerate(display_rows):
                done = hsr_exp.is_entry_exported(exp_root, e)
                c0 = QTableWidgetItem("✓" if done else "")
                if done:
                    c0.setForeground(QColor("#22c55e"))
                c1 = QTableWidgetItem(str(e.get("display") or e.get("key") or ""))
                c2 = QTableWidgetItem(str(e.get("category") or "Other"))
                c3 = QTableWidgetItem(str(int(e.get("count") or 0)))
                self.entry_table.setItem(i, 0, c0)
                self.entry_table.setItem(i, 1, c1)
                self.entry_table.setItem(i, 2, c2)
                self.entry_table.setItem(i, 3, c3)

        def _selected_entry(self) -> dict | None:
            row = self.entry_table.currentRow()
            if 0 <= row < len(self._filtered_entries):
                return self._filtered_entries[row]
            return None

        def _on_entry_selection_changed(self):
            ent = self._selected_entry()
            has = ent is not None
            self.btn_primary_export.setEnabled(has)
            self.btn_view3d.setEnabled(has)
            self.btn_more.setEnabled(has)
            if ent is None:
                self.ins_preview.setVisible(False)
                self.ins_title.setText("Select an entry")
                self.ins_sub.setText("—")
                self.ins_meta.setText("")
                return
            # Show cached/exported PNG preview thumbnail if available
            exp_dir = hsr_exp.entry_export_dir(hsr_cfg.get_hsr_export_dir(self._settings), ent)
            preview_png = None
            if exp_dir.is_dir():
                for pat in ("*Color*.png", "*Icon*.png", "*.png"):
                    hits = sorted(exp_dir.rglob(pat))
                    if hits:
                        preview_png = hits[0]
                        break
            if preview_png is not None and preview_png.is_file():
                pm = QPixmap(str(preview_png))
                if not pm.isNull():
                    self.ins_preview.setPixmap(pm.scaled(260, 170, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    self.ins_preview.setVisible(True)
                else:
                    self.ins_preview.setVisible(False)
            else:
                self.ins_preview.setVisible(False)
            cat = str(ent.get("category") or "Other")
            exp_root = hsr_cfg.get_hsr_export_dir(self._settings)
            exported = hsr_exp.is_entry_exported(exp_root, ent)
            self.ins_title.setText(str(ent.get("display") or ent.get("key") or ""))
            self.ins_sub.setText(f"{cat}  •  {'EXPORTED ✓' if exported else 'Not exported'}\n{ent.get('key', '')}")
            types_str = ", ".join(f"{k}: {v}" for k, v in sorted((ent.get("types") or {}).items()))
            self.ins_meta.setText(
                f"Blocks: {len(ent.get('blocks') or [])}   |   Assets: {ent.get('count', 0)}\n"
                f"Types: {types_str or '—'}"
            )
            if cat == "UI":
                self.btn_primary_export.setText("EXPORT PNGS")
            else:
                self.btn_primary_export.setText("EXPORT GLB")

        def _queue_selected_entry(self, *, mode: str = "glb", asset_types: str = "Texture2D,Material,Sprite", open_viewer: bool = False):
            ent = self._selected_entry()
            root = self._active_root()
            if ent is None:
                return
            if root is None:
                self._log("[WARN] Set your HSR game folder in SETTINGS first.")
                return
            if ent.get("category") == "UI" and mode == "glb":
                mode = "assets"
                asset_types = "Texture2D,Sprite"
            self._queue.append({
                "entry": ent,
                "label": str(ent.get("display") or ent.get("key") or "HSR Asset"),
                "mode": mode,
                "asset_types": asset_types,
                "open_viewer": open_viewer,
            })
            self._refresh_queue_ui()
            self._pump_queue()

        def _pump_queue(self):
            if self._queue_running or not self._queue:
                return
            root = self._active_root()
            if root is None:
                return
            task = self._queue.popleft()
            self._queue_running = True
            self.prog_bar.setVisible(True)
            self.prog_bar.setRange(0, 0)
            self.status_lbl.setText(f"Exporting {task['label']}...")
            exp_root = hsr_cfg.get_hsr_export_dir(self._settings)
            w = _ExportEntryWorker(
                root,
                exp_root,
                task["entry"],
                mode=task["mode"],
                asset_types=task["asset_types"],
                open_viewer=task["open_viewer"],
                parent=self,
            )
            w.log_line.connect(self._log)
            w.done.connect(self._on_export_entry_done)
            self._worker = w
            self._refresh_queue_ui()
            w.start()

        def _on_export_entry_done(self, rc: int, label: str, out_path: str, open_viewer: bool):
            self._queue_running = False
            self.prog_bar.setRange(0, 100)
            self.prog_bar.setValue(100 if rc == 0 else 0)
            self.prog_bar.setVisible(False)
            tag = "[DONE]" if rc == 0 else f"[FAIL rc={rc}]"
            self._queue_history.append(f"{tag} {label}")
            self.status_lbl.setText(f"{tag} {label}")
            self._refresh_queue_ui()
            self._apply_filter()
            self._on_entry_selection_changed()
            if rc == 0 and open_viewer and out_path and Path(out_path).is_file():
                self._load_glb_in_viewer(Path(out_path))
            self._pump_queue()

        def _open_selected_in_3d(self):
            ent = self._selected_entry()
            if ent is None:
                return
            exp_root = hsr_cfg.get_hsr_export_dir(self._settings)
            glb = hsr_exp.entry_expected_glb(exp_root, ent)
            if glb.is_file():
                self._load_glb_in_viewer(glb)
            else:
                self._queue_selected_entry(mode="glb", open_viewer=True)

        def _load_glb_in_viewer(self, glb_path: Path):
            self._switch_tab(2)
            vw = self._ensure_viewer_widget()
            if vw is None:
                return
            try:
                if hasattr(vw, "load_model"):
                    vw.load_model(glb_path)
                elif hasattr(vw, "load_scene"):
                    vw.load_scene(glb_path)
                self.status_lbl.setText(f"Loaded in 3D Viewer: {glb_path.name}")
            except Exception as exc:
                self._log(f"[ERROR] Failed loading GLB in 3D Viewer: {exc}")

        def _open_selected_export_folder(self):
            ent = self._selected_entry()
            if ent is None:
                return
            d = hsr_exp.entry_export_dir(hsr_cfg.get_hsr_export_dir(self._settings), ent)
            d.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

        def _copy_selected_key(self):
            ent = self._selected_entry()
            if ent is None:
                return
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setText(str(ent.get("key") or ""))
                self.status_lbl.setText("Copied container key to clipboard.")

        def _start_build_map(self):
            root = self._active_root()
            if root is None:
                self._log("[WARN] Set your HSR game folder in SETTINGS first.")
                return
            if self._map_worker is not None and self._map_worker.isRunning():
                return
            self.btn_rebuild_map.setEnabled(False)
            self.prog_bar.setVisible(True)
            self.prog_bar.setRange(0, 100)
            self.prog_bar.setValue(0)
            self._log(f"[HSR-MAP] Starting full asset map build for {root}...")
            w = _MapBuildWorker(root, parent=self)
            w.log_line.connect(self._log)
            w.progress.connect(lambda pct, msg: (self.prog_bar.setValue(pct), self.status_lbl.setText(msg)))
            w.finished_map.connect(self._on_map_built)
            self._map_worker = w
            w.start()

        def _on_map_built(self, doc, err: str):
            self.btn_rebuild_map.setEnabled(True)
            self.prog_bar.setVisible(False)
            if err or doc is None:
                self._log(f"[ERROR] Asset map build failed: {err}")
                self.status_lbl.setText("Asset map build failed.")
                return
            self._load_cached_map()

        def _open_settings(self):
            dlg = _HsrSettingsDialog(self._settings, self)
            if dlg.exec() == QDialog.Accepted and dlg.result_settings is not None:
                self._settings = dlg.result_settings
                hsr_cfg.save_hsr_settings(self._settings)
                self._refresh_source_ui()
                self._start_scan()
                self._log(f"[HSR] Settings saved -> {hsr_cfg.HSR_SETTINGS_PATH}")

        def _open_export_dir(self):
            d = hsr_cfg.get_hsr_export_dir(self._settings)
            d.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

        # --- Advanced raw container tab ---
        def _start_scan(self):
            if self._scan_worker is not None and self._scan_worker.isRunning():
                return
            self._scan_worker = _ScanWorker(self._active_root(), parent=self)
            self._scan_worker.finished_rows.connect(self._on_scan_done)
            self._scan_worker.start()

        def _on_scan_done(self, rows: list):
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
            if self._worker is not None and self._worker.isRunning():
                self._log("[WARN] Another task is already running.")
                return
            self.prog_bar.setVisible(True)
            self.prog_bar.setRange(0, 0)
            self.status_lbl.setText(f"Running {label}...")
            w = _CmdWorker(args, label, parent=self)
            w.log_line.connect(self._log)
            w.done.connect(lambda rc, lbl, _p: self._on_cmd_done(rc, lbl))
            self._worker = w
            w.start()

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
            out_dir = hsr_cfg.get_hsr_export_dir(self._settings) / r["category"] / Path(r["name"]).stem
            out_dir.mkdir(parents=True, exist_ok=True)
            glb = out_dir / f"{Path(r['name']).stem}.glb"
            self._run_rust(["export", str(r["path"]), "--out", str(out_dir), "--scene", "--scene-out", str(glb)], f"Export GLB {r['name']}")

        def _export_selected_assets(self):
            r = self._selected_row()
            if r is None:
                return
            out_dir = hsr_cfg.get_hsr_export_dir(self._settings) / r["category"] / Path(r["name"]).stem
            out_dir.mkdir(parents=True, exist_ok=True)
            self._run_rust(["export", str(r["path"]), "--out", str(out_dir), "--types", "Texture2D,Material,Sprite"], f"Export Assets {r['name']}")

        def closeEvent(self, event):
            for w in (self._worker, self._scan_worker, self._map_worker):
                if w is not None and w.isRunning():
                    w.wait(1500)
            super().closeEvent(event)

    return HsrExplorerWindow
