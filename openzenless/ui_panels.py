"""Modular PySide6 dialogs & preview panels for OpenGacha v1.5.0."""
from __future__ import annotations

import threading
from pathlib import Path

from . import config as cfg, error_reporting, storage
from .containers import human_size
from .exporters import extract_preview_textures
from .indexer import export_textmap_subset, load_cached_textmap_entries, search_textmap


def build_ui_panel_classes():
    """Lazily construct and return UI panel classes so headless/CI Python needs no PySide6."""
    from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
    from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPixmap
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QFrame,
        QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
        QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QTableWidget, QTableWidgetItem,
        QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
    )

    class _SignalRelay(QObject):
        done = Signal(int, object, str)

    def _checkerboard_pixmap(w: int, h: int, tile: int = 10) -> QPixmap:
        pix = QPixmap(max(1, w), max(1, h))
        pix.fill(QColor("#1c1c20"))
        p = QPainter(pix)
        c2 = QColor("#26262c")
        for y in range(0, h, tile):
            for x in range(0, w, tile):
                if ((x // tile) + (y // tile)) % 2:
                    p.fillRect(x, y, tile, tile, c2)
        p.end()
        return pix

    def _apply_image_channel(src_img: QImage, mode: str) -> QImage:
        img = src_img.convertToFormat(QImage.Format_RGBA8888)
        w, h = img.width(), img.height()
        if mode == "RGBA" or w <= 0 or h <= 0:
            return img
        buf = bytearray(bytes(img.constBits())[: w * h * 4])
        n_px = w * h
        opaque = b"\xff" * n_px
        if mode == "RGB":
            buf[3::4] = opaque
        elif mode == "Alpha":
            alpha = buf[3::4]
            buf[0::4] = alpha
            buf[1::4] = alpha
            buf[2::4] = alpha
            buf[3::4] = opaque
        return QImage(bytes(buf), w, h, w * 4, QImage.Format_RGBA8888).copy()

    class TelemetryConsentDialog(QDialog):
        """Opt-in / opt-out telemetry prompt with collapsible exact field breakdown."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("Telemetry & Crash Diagnostics — Your Choice")
            self.resize(560, 390)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(18, 16, 18, 16)
            lay.setSpacing(10)

            title = QLabel("Help keep OpenGacha alive after game updates?")
            title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f5d800;")
            title.setWordWrap(True)
            lay.addWidget(title)

            guilt = QLabel(
                "OpenGacha is completely free and maintained in spare time. Every time HoYoverse "
                "updates ZZZ's container formats or shaders, things break silently for thousands of "
                "users — most people just close the app instead of taking time to write a GitHub bug "
                "report.\n\n"
                "If you opt in, OpenGacha quietly reports which exports are slow or failing and sends "
                "sanitized crash tracebacks automatically so broken patches get fixed before your "
                "weekend renders. Or leave it off and make the solo dev guess in the dark — zero "
                "pressure, everything in the app works identically either way."
            )
            guilt.setWordWrap(True)
            guilt.setStyleSheet("color: #c9c9d2; font-size: 12px; line-height: 1.4;")
            lay.addWidget(guilt)

            cur = cfg.get_telemetry_consent()
            cur_txt = "Currently: Opted In" if cur is True else "Currently: Opted Out (default until you choose)"
            status_lbl = QLabel(cur_txt)
            status_lbl.setStyleSheet("color: #d4d4dc; font-size: 11px; font-weight: 600;")
            lay.addWidget(status_lbl)

            self.btn_details = QPushButton("What gets collected? (Inspect exact data) ▾")
            self.btn_details.setCheckable(True)
            self.btn_details.setObjectName("viewerBtn")
            self.btn_details.toggled.connect(self._toggle_details)
            lay.addWidget(self.btn_details)

            self.details_box = QTextBrowser()
            self.details_box.setVisible(False)
            self.details_box.setMaximumHeight(190)
            self.details_box.setHtml(
                "<div style='font-size:12px;color:#c9c9d2;'>"
                "<b>Collected ONLY if you click Opt In:</b>"
                "<ul style='margin:4px 0 8px 18px;'>"
                "<li><b>Anonymous Daily ID:</b> Daily-rotated SHA-256 hash of a random local UUID + UTC date "
                "(rotates every 24h so days cannot be linked together).</li>"
                "<li><b>App &amp; OS:</b> OpenGacha version (e.g. 2.5.0) and OS family (Windows / Linux / macOS).</li>"
                "<li><b>Export Metrics:</b> Game ID, category, sanitized item label, engine/source tag, elapsed milliseconds, done/failed status, and (on failures) the redacted tail of the export log.</li>"
                "<li><b>Auto Crash Reports:</b> Exception type, sanitized stack trace (home folders redacted to <code>~/</code>), "
                "and last 10 app breadcrumbs — no manual GitHub issue needed.</li>"
                "</ul>"
                "<b>NEVER collected:</b> No IP addresses, no usernames, no machine/hardware IDs, no folder paths, "
                "and zero game files. There are no public counters — only the maintainer's private dashboard reads these metrics. "
                "Supports <code>DO_NOT_TRACK=1</code> or <code>--disable</code> anytime."
                "</div>"
            )
            lay.addWidget(self.details_box)

            lay.addStretch()
            foot = QHBoxLayout()
            self.btn_opt_out = QPushButton("No thanks, leave me in the dark")
            self.btn_opt_out.clicked.connect(self._choose_opt_out)
            self.btn_opt_in = QPushButton("Sure, I'll Help (Opt In)")
            self.btn_opt_in.setObjectName("primaryBtn")
            self.btn_opt_in.clicked.connect(self._choose_opt_in)
            foot.addWidget(self.btn_opt_out)
            foot.addStretch()
            foot.addWidget(self.btn_opt_in)
            lay.addLayout(foot)

        def _toggle_details(self, checked: bool):
            self.details_box.setVisible(checked)
            self.btn_details.setText(
                "What gets collected? (Inspect exact data) ▴" if checked
                else "What gets collected? (Inspect exact data) ▾"
            )
            if checked and self.height() < 540:
                self.resize(self.width(), 540)

        def _choose_opt_in(self):
            cfg.set_telemetry_consent(True)
            self.accept()

        def _choose_opt_out(self):
            cfg.set_telemetry_consent(False)
            self.reject()

    class StorageManagerDialog(QDialog):
        """Remove or reinstall portable tools, clear safe caches, and inspect export history."""

        def __init__(self, parent, game_root: Path, install_callbacks: dict | None = None, requeue_callback=None):
            super().__init__(parent)
            self.game_root = Path(game_root)
            self.install_callbacks = dict(install_callbacks or {})
            self.requeue_callback = requeue_callback
            self.setWindowTitle("Storage, Components & Export History")
            self.resize(840, 560)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(10)

            self.summary_lbl = QLabel("Scanning storage...")
            self.summary_lbl.setStyleSheet("color: #f5d800; font-weight: 700; font-size: 13px;")
            lay.addWidget(self.summary_lbl)

            self.tabs = QTabWidget()
            lay.addWidget(self.tabs, 1)

            # Tab 1: Components & Caches
            t1 = QWidget()
            t1_lay = QVBoxLayout(t1)
            self.comp_table = QTableWidget(0, 4)
            self.comp_table.setHorizontalHeaderLabels(["Type", "Component / Cache", "Size", "Location / Notes"])
            self.comp_table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.comp_table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.comp_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            hdr1 = self.comp_table.horizontalHeader()
            hdr1.setSectionResizeMode(0, QHeaderView.ResizeToContents)
            hdr1.setSectionResizeMode(1, QHeaderView.ResizeToContents)
            hdr1.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            hdr1.setSectionResizeMode(3, QHeaderView.Stretch)
            self.comp_table.itemSelectionChanged.connect(self._update_comp_buttons)
            t1_lay.addWidget(self.comp_table, 1)

            row1_btns = QHBoxLayout()
            self.btn_remove = QPushButton("Remove / Clear Selected")
            self.btn_remove.clicked.connect(self._remove_selected)
            self.btn_reinstall = QPushButton("Install / Reinstall Tool")
            self.btn_reinstall.clicked.connect(self._reinstall_selected)
            self.btn_refresh = QPushButton("Refresh")
            self.btn_refresh.clicked.connect(self.refresh)
            row1_btns.addWidget(self.btn_remove)
            row1_btns.addWidget(self.btn_reinstall)
            row1_btns.addStretch()
            row1_btns.addWidget(self.btn_refresh)
            t1_lay.addLayout(row1_btns)
            self.tabs.addTab(t1, "Storage & Components")

            # Tab 2: Export History
            t2 = QWidget()
            t2_lay = QVBoxLayout(t2)
            self.hist_table = QTableWidget(0, 6)
            self.hist_table.setHorizontalHeaderLabels(["Timestamp", "Task", "Category", "Status", "Duration", "Destination"])
            self.hist_table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.hist_table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.hist_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.hist_table.itemSelectionChanged.connect(self._update_hist_buttons)
            hdr2 = self.hist_table.horizontalHeader()
            hdr2.setSectionResizeMode(0, QHeaderView.ResizeToContents)
            hdr2.setSectionResizeMode(1, QHeaderView.Stretch)
            hdr2.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            hdr2.setSectionResizeMode(3, QHeaderView.ResizeToContents)
            hdr2.setSectionResizeMode(4, QHeaderView.ResizeToContents)
            hdr2.setSectionResizeMode(5, QHeaderView.Interactive)
            t2_lay.addWidget(self.hist_table, 1)

            row2_btns = QHBoxLayout()
            self.btn_hist_open = QPushButton("Open Export Folder")
            self.btn_hist_open.clicked.connect(self._open_selected_history_dir)
            self.btn_hist_requeue = QPushButton("Re-Queue Export")
            self.btn_hist_requeue.clicked.connect(self._requeue_selected_history)
            self.btn_hist_requeue.setEnabled(False)
            self.btn_hist_clear = QPushButton("Clear History")
            self.btn_hist_clear.clicked.connect(self._clear_history)
            row2_btns.addWidget(self.btn_hist_open)
            row2_btns.addWidget(self.btn_hist_requeue)
            row2_btns.addWidget(self.btn_hist_clear)
            row2_btns.addStretch()
            t2_lay.addLayout(row2_btns)
            self.tabs.addTab(t2, "Export History")

            btn_close = QPushButton("Close")
            btn_close.clicked.connect(self.accept)
            lay.addWidget(btn_close, alignment=Qt.AlignRight)

            self.refresh()

        def refresh(self):
            snap = storage.scan_storage_components(self.game_root)
            self.summary_lbl.setText(
                f"Managed OpenGacha Footprint: {human_size(snap['total_bytes'])}  "
                f"(Tools: {human_size(snap['tools_bytes'])}  •  Clearable Caches: {human_size(snap['cache_bytes'])})"
            )
            rows: list[tuple[str, dict]] = [("tool", c) for c in snap["components"]] + [
                ("cache", c) for c in snap["caches"]
            ]
            self.comp_table.setRowCount(len(rows))
            for r_idx, (kind, rec) in enumerate(rows):
                t_item = QTableWidgetItem("Tool" if kind == "tool" else "Cache")
                t_item.setData(Qt.UserRole, (kind, rec))
                self.comp_table.setItem(r_idx, 0, t_item)
                self.comp_table.setItem(r_idx, 1, QTableWidgetItem(rec["name"]))
                sz_txt = human_size(rec["size_bytes"]) if rec["size_bytes"] > 0 else ("Missing" if kind == "tool" and not rec.get("installed") else "0 B")
                self.comp_table.setItem(r_idx, 2, QTableWidgetItem(sz_txt))
                note = rec.get("note") or rec.get("path") or ""
                self.comp_table.setItem(r_idx, 3, QTableWidgetItem(note))
            self._update_comp_buttons()

            hist = cfg.get_export_history(200)
            self.hist_table.setRowCount(len(hist))
            for r_idx, h in enumerate(hist):
                dur_ms = int(h.get("duration_ms") or 0)
                dur_s = f"{dur_ms / 1000:.1f}s" if dur_ms >= 1000 else f"{dur_ms}ms"
                it0 = QTableWidgetItem(str(h.get("timestamp") or ""))
                it0.setData(Qt.UserRole, h)
                self.hist_table.setItem(r_idx, 0, it0)
                self.hist_table.setItem(r_idx, 1, QTableWidgetItem(str(h.get("title") or "")))
                self.hist_table.setItem(r_idx, 2, QTableWidgetItem(str(h.get("category") or "")))
                self.hist_table.setItem(r_idx, 3, QTableWidgetItem(str(h.get("status") or "")))
                self.hist_table.setItem(r_idx, 4, QTableWidgetItem(dur_s))
                self.hist_table.setItem(r_idx, 5, QTableWidgetItem(str(h.get("dest_dir") or "")))
            self._update_hist_buttons()

        def _selected_comp(self):
            row = self.comp_table.currentRow()
            if row < 0:
                return None, None
            it = self.comp_table.item(row, 0)
            return it.data(Qt.UserRole) if it is not None else (None, None)

        def _update_comp_buttons(self):
            kind, rec = self._selected_comp()
            if not rec:
                self.btn_remove.setEnabled(False)
                self.btn_reinstall.setEnabled(False)
                return
            can_rem = bool(rec.get("can_remove")) if kind == "tool" else bool(rec.get("safe_to_clear"))
            self.btn_remove.setEnabled(can_rem)
            cid = str(rec.get("id") or "")
            self.btn_reinstall.setEnabled(kind == "tool" and cid in self.install_callbacks)

        def _remove_selected(self):
            kind, rec = self._selected_comp()
            if not rec:
                return
            reply = QMessageBox.question(
                self,
                "Confirm Removal",
                f"Remove {rec['name']} ({human_size(rec.get('size_bytes', 0))}) from disk?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            if kind == "tool":
                ok, msg = storage.remove_component(rec["id"])
            else:
                ok, msg = storage.clear_cache_bucket(rec["id"], game_root=self.game_root)
            if not ok:
                error_reporting.report_handled_error(
                    title="Storage Manager removal failed",
                    message=msg,
                    context="storage",
                )
                QMessageBox.warning(self, "Storage Manager", msg)
            self.refresh()

        def _reinstall_selected(self):
            kind, rec = self._selected_comp()
            if kind != "tool" or not rec:
                return
            cb = self.install_callbacks.get(rec["id"])
            if cb is not None:
                cb()
                self.refresh()

        def _selected_history(self) -> dict | None:
            row = self.hist_table.currentRow()
            if row < 0:
                return None
            it = self.hist_table.item(row, 0)
            h = it.data(Qt.UserRole) if it is not None else None
            return h if isinstance(h, dict) else None

        def _update_hist_buttons(self):
            h = self._selected_history()
            can_req = bool(self.requeue_callback is not None and h and str(h.get("item_id") or "").strip())
            if hasattr(self, "btn_hist_requeue"):
                self.btn_hist_requeue.setEnabled(can_req)

        def _open_selected_history_dir(self):
            h = self._selected_history()
            if not h:
                return
            dest = Path(str(h.get("dest_dir") or ""))
            if dest.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest.resolve())))

        def _requeue_selected_history(self):
            h = self._selected_history()
            if not h or self.requeue_callback is None:
                return
            self.requeue_callback(h)

        def _clear_history(self):
            cfg.clear_export_history()
            self.refresh()

    class QuickJumpDialog(QDialog):
        """Ctrl+K global jump dialog across Characters, Maps, Weapons, Props, 2D & Audio."""

        def __init__(self, entries: list[dict], parent=None):
            super().__init__(parent)
            self.entries = entries
            self.selected_entry: dict | None = None
            self.setWindowTitle("Quick Jump (Ctrl+K)")
            self.resize(620, 440)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(8)
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText("Jump to any Character, Weapon, Map, Spine, or Voice...")
            self.search_edit.textChanged.connect(self._refilter)
            self.search_edit.returnPressed.connect(self._accept_current)
            lay.addWidget(self.search_edit)

            self.results_list = QListWidget()
            self.results_list.itemDoubleClicked.connect(lambda _it: self._accept_current())
            lay.addWidget(self.results_list, 1)

            self._refilter()
            self.search_edit.setFocus()

        def _refilter(self):
            raw_q = self.search_edit.text().strip()
            terms = [t for t in raw_q.lower().split() if t]
            self.results_list.clear()
            count = 0
            for e in self.entries:
                if terms and not all(t in e.get("hay", "") for t in terms):
                    continue
                it = QListWidgetItem(f"[{e['cat_label']}]  {e['name']}   —   {e['id']}")
                it.setData(Qt.UserRole, e)
                self.results_list.addItem(it)
                count += 1
                if count >= 150:
                    break
            if raw_q:
                tm_entry = {
                    "cat": "textmap",
                    "subkind": "textmap_search",
                    "cat_label": "Subtitles",
                    "id": raw_q,
                    "name": f'Search Subtitles & TextMap for "{raw_q}"',
                }
                it_tm = QListWidgetItem(f"[Subtitles]  {tm_entry['name']}")
                it_tm.setData(Qt.UserRole, tm_entry)
                self.results_list.addItem(it_tm)
            if self.results_list.count() > 0:
                self.results_list.setCurrentRow(0)

        def _accept_current(self):
            it = self.results_list.currentItem()
            if it is None:
                return
            self.selected_entry = it.data(Qt.UserRole)
            self.accept()

    class SpriteGalleryWidget(QFrame):
        """In-app 2D Sprite & Texture2D preview strip with RGBA/RGB/Alpha channel switcher."""

        def __init__(self, get_game_root_cb, parent=None):
            super().__init__(parent)
            self.get_game_root_cb = get_game_root_cb
            self.setObjectName("outputStrip")
            self.setVisible(False)
            self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
            self._cur_row: dict | None = None
            self._cur_paths: list[Path] = []
            self._active_img: QImage | None = None
            self._req_id = 0
            self._sigs = _SignalRelay(self)
            self._sigs.done.connect(self._on_loaded, Qt.QueuedConnection)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(8, 6, 8, 6)
            lay.setSpacing(4)

            top = QHBoxLayout()
            top.setSpacing(4)
            lbl = QLabel("2D Preview")
            lbl.setStyleSheet("font-weight: 700; color: #f5d800; font-size: 11px;")
            top.addWidget(lbl)
            self.channel_combo = QComboBox()
            self.channel_combo.addItems(["RGBA", "RGB", "Alpha"])
            self.channel_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.channel_combo.setMaximumWidth(74)
            self.channel_combo.currentTextChanged.connect(self._render_active_image)
            top.addWidget(self.channel_combo)
            self.zoom_combo = QComboBox()
            for lbl_z, pct in (("Fit", 0), ("50%", 50), ("100%", 100), ("150%", 150), ("200%", 200), ("300%", 300), ("400%", 400)):
                self.zoom_combo.addItem(lbl_z, pct)
            self.zoom_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.zoom_combo.setMaximumWidth(74)
            self.zoom_combo.currentIndexChanged.connect(self._render_active_image)
            top.addWidget(self.zoom_combo)
            top.addStretch()
            self.btn_zoom_full = QPushButton("Full")
            self.btn_zoom_full.setObjectName("viewerBtn")
            self.btn_zoom_full.setToolTip("Open full-resolution lightbox")
            self.btn_zoom_full.setEnabled(False)
            self.btn_zoom_full.clicked.connect(self._open_lightbox)
            top.addWidget(self.btn_zoom_full)
            self.btn_load = QPushButton("Load")
            self.btn_load.setObjectName("viewerBtn")
            self.btn_load.setToolTip("Decode and load 2D Texture2D / Sprite PNG previews")
            self.btn_load.clicked.connect(self.load_current)
            top.addWidget(self.btn_load)
            lay.addLayout(top)

            self.thumb_list = QListWidget()
            self.thumb_list.setViewMode(QListWidget.IconMode)
            self.thumb_list.setFlow(QListWidget.LeftToRight)
            self.thumb_list.setWrapping(False)
            self.thumb_list.setResizeMode(QListWidget.Adjust)
            self.thumb_list.setIconSize(QSize(48, 48))
            self.thumb_list.setFixedHeight(64)
            self.thumb_list.currentRowChanged.connect(self._on_thumb_selected)
            lay.addWidget(self.thumb_list)

            self.preview_scroll = QScrollArea()
            self.preview_scroll.setMinimumHeight(92)
            self.preview_scroll.setMaximumHeight(155)
            self.preview_scroll.setAlignment(Qt.AlignCenter)
            self.preview_scroll.setWidgetResizable(True)
            self.preview_scroll.setStyleSheet("QScrollArea { background-color: #09090b; border-radius: 0px; border: 1px solid #292930; }")

            self.preview_lbl = QLabel("Click 'Load' to decode PNG thumbnails.")
            self.preview_lbl.setMinimumSize(1, 1)
            self.preview_lbl.setWordWrap(True)
            self.preview_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            self.preview_lbl.setAlignment(Qt.AlignCenter)
            self.preview_lbl.setStyleSheet("background-color: transparent; color: #8f8f99; font-size: 11px;")
            self.preview_scroll.setWidget(self.preview_lbl)
            lay.addWidget(self.preview_scroll)

        def set_item(self, row_d: dict | None):
            self._cur_row = row_d
            self._cur_paths = []
            self._active_img = None
            self.thumb_list.clear()
            if hasattr(self, "btn_zoom_full"):
                self.btn_zoom_full.setEnabled(False)
            if hasattr(self, "preview_scroll"):
                self.preview_scroll.setWidgetResizable(True)
            if not row_d or not row_d.get("blocks"):
                self.setVisible(False)
                return
            self.setVisible(True)
            safe_key = f"{row_d.get('subkind', 'tex')}_{row_d.get('id', '')}".strip("_")
            cache_dir = cfg.CACHE_DIR / "preview_2d" / safe_key.replace("/", "_")
            if cache_dir.is_dir():
                cached = sorted(p for p in cache_dir.glob("*.png") if p.is_file() and p.stat().st_size > 0)
                if cached:
                    self._populate_paths(cached)
                    return
            self.preview_lbl.setPixmap(QPixmap())
            self.preview_lbl.setText("Click 'Load Previews' to inspect Texture2D / Sprite channels.")

        def load_current(self):
            row_d = self._cur_row
            if not row_d or not row_d.get("blocks"):
                return
            self._req_id += 1
            req_id = self._req_id
            self.btn_load.setEnabled(False)
            if hasattr(self, "btn_zoom_full"):
                self.btn_zoom_full.setEnabled(False)
            if hasattr(self, "preview_scroll"):
                self.preview_scroll.setWidgetResizable(True)
            self.preview_lbl.setPixmap(QPixmap())
            self.preview_lbl.setText("Decoding 2D PNG previews...")
            groot = self.get_game_root_cb()
            blks = list(row_d.get("blocks") or ())
            sk = str(row_d.get("subkind") or "tex")
            cache_key = f"{sk}_{row_d.get('id', 'item')}"
            filt = str(row_d.get("name_pattern") or "")
            if sk == "spine":
                filt = str(row_d.get("name") or "")

            def _worker():
                try:
                    paths = extract_preview_textures(blks, groot, cache_key, max_items=18, asset_filter=filt)
                    try:
                        self._sigs.done.emit(req_id, paths, "")
                    except RuntimeError:
                        pass
                except Exception as exc:
                    try:
                        self._sigs.done.emit(req_id, [], str(exc))
                    except RuntimeError:
                        pass

            threading.Thread(target=_worker, daemon=True).start()

        def _on_loaded(self, req_id: int, paths: list, err: str):
            self.btn_load.setEnabled(True)
            if req_id != self._req_id:
                return
            if err:
                self.preview_lbl.setText(f"Preview unavailable: {err}")
                return
            if not paths:
                self.preview_lbl.setText("No Sprite / Texture2D PNGs matched inside these blocks.")
                return
            self._populate_paths(paths)

        def _populate_paths(self, paths: list[Path]):
            self._cur_paths = [Path(p) for p in paths]
            self.thumb_list.clear()
            for p in self._cur_paths:
                it = QListWidgetItem(QIcon(str(p)), p.stem[:14])
                it.setToolTip(p.name)
                it.setData(Qt.UserRole, p)
                self.thumb_list.addItem(it)
            if self.thumb_list.count() > 0:
                self.thumb_list.setCurrentRow(0)

        def _on_thumb_selected(self, row: int):
            if row < 0 or row >= len(self._cur_paths):
                return
            img = QImage(str(self._cur_paths[row]))
            self._active_img = img if not img.isNull() else None
            self._render_active_image()

        def _render_active_image(self):
            if self._active_img is None or self._active_img.isNull():
                return
            if hasattr(self, "btn_zoom_full"):
                self.btn_zoom_full.setEnabled(True)
            pct = int(self.zoom_combo.currentData() or 0) if hasattr(self, "zoom_combo") else 0
            if pct > 0:
                tw = max(1, int(round(self._active_img.width() * pct / 100.0)))
                th = max(1, int(round(self._active_img.height() * pct / 100.0)))
                fit_img = self._active_img.scaled(
                    tw, th, Qt.KeepAspectRatio,
                    Qt.FastTransformation if pct >= 150 else Qt.SmoothTransformation,
                )
                self.preview_scroll.setWidgetResizable(False)
            else:
                fit_img = self._active_img.scaled(
                    QSize(300, 140), Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                self.preview_scroll.setWidgetResizable(True)
            chan_img = _apply_image_channel(fit_img, self.channel_combo.currentText())
            scaled = QPixmap.fromImage(chan_img)
            bg = _checkerboard_pixmap(scaled.width(), scaled.height())
            p = QPainter(bg)
            p.drawPixmap(0, 0, scaled)
            p.end()
            self.preview_lbl.setPixmap(bg)
            if pct > 0:
                self.preview_lbl.resize(bg.size())

        def _open_lightbox(self):
            if self._active_img is None or self._active_img.isNull():
                return
            row = self.thumb_list.currentRow()
            title_name = self._cur_paths[row].name if 0 <= row < len(self._cur_paths) else "2D Texture Preview"
            dlg = QDialog(self)
            dlg.setWindowTitle(f"2D Full View — {title_name} ({self._active_img.width()}×{self._active_img.height()})")
            dlg.resize(780, 620)
            vlay = QVBoxLayout(dlg)
            bar = QHBoxLayout()
            bar.addWidget(QLabel("Channel:"))
            ch_box = QComboBox()
            ch_box.addItems(["RGBA", "RGB", "Alpha"])
            ch_box.setCurrentText(self.channel_combo.currentText())
            bar.addWidget(ch_box)
            bar.addWidget(QLabel("Zoom:"))
            z_slider = QSlider(Qt.Horizontal)
            z_slider.setRange(25, 400)
            cur_pct = int(self.zoom_combo.currentData() or 100) if hasattr(self, "zoom_combo") else 100
            z_slider.setValue(max(25, min(400, cur_pct)))
            bar.addWidget(z_slider, 1)
            z_lbl = QLabel(f"{z_slider.value()}%")
            bar.addWidget(z_lbl)
            vlay.addLayout(bar)

            scroll = QScrollArea()
            scroll.setAlignment(Qt.AlignCenter)
            scroll.setWidgetResizable(False)
            scroll.setStyleSheet("QScrollArea { background-color: #09090b; border: 1px solid #292930; border-radius: 0px; }")
            img_lbl = QLabel()
            img_lbl.setAlignment(Qt.AlignCenter)
            scroll.setWidget(img_lbl)
            vlay.addWidget(scroll, 1)

            def _redraw():
                z = z_slider.value()
                z_lbl.setText(f"{z}%")
                tw = max(1, int(round(self._active_img.width() * z / 100.0)))
                th = max(1, int(round(self._active_img.height() * z / 100.0)))
                sc_img = self._active_img.scaled(
                    tw, th, Qt.KeepAspectRatio,
                    Qt.FastTransformation if z >= 150 else Qt.SmoothTransformation,
                )
                ch_img = _apply_image_channel(sc_img, ch_box.currentText())
                px = QPixmap.fromImage(ch_img)
                bg = _checkerboard_pixmap(px.width(), px.height())
                pt = QPainter(bg)
                pt.drawPixmap(0, 0, px)
                pt.end()
                img_lbl.setPixmap(bg)
                img_lbl.resize(bg.size())

            ch_box.currentTextChanged.connect(_redraw)
            z_slider.valueChanged.connect(_redraw)
            _redraw()
            btn_close = QPushButton("Close")
            btn_close.clicked.connect(dlg.accept)
            vlay.addWidget(btn_close, alignment=Qt.AlignRight)
            dlg.exec()

    class TextMapBrowserDialog(QDialog):
        """Searchable browser & exporter for ZZZ FlatBuffer TextMap strings & subtitles."""

        def __init__(self, game_root: Path, parent=None, *, initial_mode: str = "all", initial_query: str = ""):
            super().__init__(parent)
            self.game_root = Path(game_root)
            self._kv: dict[str, str] = {}
            self._rows: list[tuple[str, str]] = []
            self._req_id = 0
            self._closed = False
            self._sigs = _SignalRelay(self)
            self._sigs.done.connect(self._on_loaded, Qt.QueuedConnection)

            self.setWindowTitle("Subtitles & TextMap Browser")
            self.resize(860, 580)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(8)

            top = QHBoxLayout()
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText("Search dialogue, subtitles, W-Engines, character bios, or ID...")
            self.search_edit.setClearButtonEnabled(True)
            if initial_query:
                self.search_edit.setText(str(initial_query))
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self._run_search)
            self.search_edit.textChanged.connect(lambda _t: self._timer.start(160))
            top.addWidget(self.search_edit, 1)

            self.mode_combo = QComboBox()
            for lbl, key in (
                ("All Strings", "all"),
                ("Subtitles & Cutscenes", "subtitles"),
                ("Characters & Profiles", "characters"),
                ("W-Engines, Items & Bangboo", "items"),
            ):
                self.mode_combo.addItem(lbl, key)
            idx = self.mode_combo.findData(initial_mode)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
            self.mode_combo.currentIndexChanged.connect(self._run_search)
            top.addWidget(self.mode_combo)

            self.btn_reload = QPushButton("Reload from Blocks")
            self.btn_reload.clicked.connect(lambda: self._load_async(refresh=True))
            top.addWidget(self.btn_reload)
            lay.addLayout(top)

            self.status_lbl = QLabel("Loading TextMap cache...")
            self.status_lbl.setStyleSheet("color: #8f8f99; font-size: 11px;")
            lay.addWidget(self.status_lbl)

            self.table = QTableWidget(0, 2)
            self.table.setHorizontalHeaderLabels(["String ID", "Text"])
            self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.setSelectionMode(QAbstractItemView.SingleSelection)
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            hdr = self.table.horizontalHeader()
            hdr.setSectionResizeMode(0, QHeaderView.Interactive)
            hdr.setSectionResizeMode(1, QHeaderView.Stretch)
            self.table.setColumnWidth(0, 260)
            lay.addWidget(self.table, 1)

            foot = QHBoxLayout()
            btn_copy_txt = QPushButton("Copy Text")
            btn_copy_txt.clicked.connect(self._copy_text)
            btn_copy_id = QPushButton("Copy ID")
            btn_copy_id.clicked.connect(self._copy_id)
            btn_exp_json = QPushButton("Export Filtered (.json)")
            btn_exp_json.clicked.connect(lambda: self._export_filtered("json"))
            btn_exp_txt = QPushButton("Export Filtered (.txt)")
            btn_exp_txt.clicked.connect(lambda: self._export_filtered("txt"))
            btn_exp_srt = QPushButton("Export Subtitles (.srt)")
            btn_exp_srt.clicked.connect(lambda: self._export_filtered("srt"))
            btn_close = QPushButton("Close")
            btn_close.clicked.connect(self.accept)
            foot.addWidget(btn_copy_txt)
            foot.addWidget(btn_copy_id)
            foot.addWidget(btn_exp_json)
            foot.addWidget(btn_exp_txt)
            foot.addWidget(btn_exp_srt)
            foot.addStretch()
            foot.addWidget(btn_close)
            lay.addLayout(foot)

            self._load_async(refresh=False)

        def _load_async(self, *, refresh: bool):
            self._req_id += 1
            req_id = self._req_id
            self.btn_reload.setEnabled(False)
            self.status_lbl.setText("Extracting/decoding TextMap (may take a moment if not cached)...")

            def _worker():
                if self._closed:
                    return
                try:
                    kv = load_cached_textmap_entries(self.game_root, refresh=refresh)
                    if not self._closed:
                        try:
                            self._sigs.done.emit(req_id, kv, "")
                        except RuntimeError:
                            pass
                except Exception as exc:
                    if not self._closed:
                        try:
                            self._sigs.done.emit(req_id, {}, str(exc))
                        except RuntimeError:
                            pass

            threading.Thread(target=_worker, daemon=True).start()

        def done(self, result: int):
            self._closed = True
            super().done(result)

        def closeEvent(self, ev):
            self._closed = True
            super().closeEvent(ev)

        def _on_loaded(self, req_id: int, kv: dict, err: str):
            if self._closed:
                return
            self.btn_reload.setEnabled(True)
            if req_id != self._req_id:
                return
            if err:
                self.status_lbl.setText(f"Failed to load TextMap: {err}")
                return
            self._kv = kv if isinstance(kv, dict) else {}
            if not self._kv:
                self.status_lbl.setText("No TextMap entries available yet (ensure Blocks/ or CDN pull is configured).")
                return
            self._run_search()

        def _run_search(self):
            q = self.search_edit.text()
            mode = str(self.mode_combo.currentData() or "all")
            self._rows = search_textmap(self._kv, q, mode=mode, limit=400)
            self.table.setRowCount(len(self._rows))
            for i, (k, v) in enumerate(self._rows):
                self.table.setItem(i, 0, QTableWidgetItem(k))
                self.table.setItem(i, 1, QTableWidgetItem(v))
            self.status_lbl.setText(f"Showing {len(self._rows):,} match(es) out of {len(self._kv):,} cached strings")

        def _copy_text(self):
            row = self.table.currentRow()
            if 0 <= row < len(self._rows) and QApplication.clipboard():
                QApplication.clipboard().setText(self._rows[row][1])

        def _copy_id(self):
            row = self.table.currentRow()
            if 0 <= row < len(self._rows) and QApplication.clipboard():
                QApplication.clipboard().setText(self._rows[row][0])

        def _export_filtered(self, fmt: str):
            if not self._rows:
                return
            ext = "srt" if fmt == "srt" else ("txt" if fmt == "txt" else "json")
            p, _ = QFileDialog.getSaveFileName(
                self,
                "Save Filtered TextMap",
                str(cfg.get_default_export_dir() / f"textmap_filtered.{ext}"),
                f"*.{ext}",
            )
            if not p:
                return
            out = export_textmap_subset(self._rows, Path(p), fmt=fmt)
            self.status_lbl.setText(f"Exported {len(self._rows):,} row(s) -> {out}")

    return (
        TelemetryConsentDialog,
        StorageManagerDialog,
        QuickJumpDialog,
        SpriteGalleryWidget,
        TextMapBrowserDialog,
    )
