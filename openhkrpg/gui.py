"""Honkai: Star Rail Studio adapter wired into the shared `opengacha.studio_template` UI framework."""
from __future__ import annotations

from pathlib import Path

from opengacha.studio_template import GameStudioAdapter, build_template_studio_class
from openzenless import config as _base_cfg
from . import cdn as hsr_cdn, exporters as hsr_exp, icons as hsr_icons, indexer as hsr_idx, settings as hsr_cfg

HSR_EXTS = {".asb", ".block", ".blk", ".unity3d", ".bundle", ".pck", ".bnk"}
_FAVS_PATH = hsr_idx.HSR_CACHE_DIR / "hsr_favorites.json"

CATEGORY_DEFS = (
    (None, "OVERVIEW"),
    ("Favorites", "★ Favorites"),
    ("All", "All Catalog"),
    (None, "3D MODELS"),
    ("Characters", "Characters"),
    ("Monsters", "Enemies & Bosses"),
    ("NPCs", "NPCs"),
    ("Props", "Props & Objects"),
    (None, "WORLDS & FX"),
    ("Stages", "Stages & Maps"),
    ("Effects", "VFX & Effects"),
    ("Story", "Story & Cutscenes"),
    (None, "2D & AUDIO"),
    ("UI", "UI & Sprites"),
    ("Audio", "Audio (.pck / .bnk)"),
    (None, "SYSTEM"),
    ("Other", "Other Assets"),
)


def classify_hsr_name(name: str) -> str:
    return hsr_idx.classify_hsr_path(name)


def friendly_hsr_label(filename: str) -> str:
    return hsr_idx.friendly_display_name(filename, fallback=filename)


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


def _open_hsr_settings_dialog(cur: dict, parent=None) -> dict | None:
    from PySide6.QtCore import Qt, QThread, Signal
    from PySide6.QtWidgets import (
        QCheckBox,
        QComboBox,
        QDialog,
        QFileDialog,
        QFormLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QProgressBar,
        QPushButton,
        QRadioButton,
        QVBoxLayout,
    )
    from opengacha.theme import build_endfield_kit

    EndfieldActionButton = build_endfield_kit()["EndfieldActionButton"]

    class _HsrCdnThread(QThread):
        prog = Signal(int, str)
        done = Signal(bool, str)

        def __init__(self, ws: Path, reg: str, lang: str):
            super().__init__(None)
            self._ws = ws
            self._reg = reg
            self._lang = lang

        def run(self):
            try:
                hsr_cdn.download_hsr_pc_build(
                    self._ws,
                    region=self._reg,
                    profile="assets",
                    voice_langs=(self._lang,) if self._lang else (),
                    progress_cb=lambda p, m: self.prog.emit(int(p), str(m)),
                )
                self.done.emit(True, f"HSR CDN ready at {self._ws}")
            except Exception as exc:
                self.done.emit(False, str(exc))

    dlg = QDialog(parent)
    dlg.setWindowTitle("Honkai: Star Rail — Sources & Settings")
    dlg.resize(580, 420)
    threads: list[QThread] = []

    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)

    hdr = QLabel("HONKAI: STAR RAIL SOURCES (ISOLATED FROM ZZZ)")
    hdr.setStyleSheet(
        "color:#f5d800; font-family:'JetBrains Mono','Consolas',monospace;"
        "font-size:10px; font-weight:800; letter-spacing:0.8px;"
    )
    lay.addWidget(hdr)

    src_row = QHBoxLayout()
    rb_local = QRadioButton("Local Game Files")
    rb_cdn = QRadioButton("Download from HoYoverse CDN")
    (rb_cdn if cur.get("source_mode") == "cdn" else rb_local).setChecked(True)
    src_row.addWidget(rb_local)
    src_row.addWidget(rb_cdn)
    src_row.addStretch()
    lay.addLayout(src_row)

    form = QFormLayout()
    form.setSpacing(8)

    def _browse(edit: QLineEdit, title: str):
        d = QFileDialog.getExistingDirectory(dlg, title, edit.text() or str(Path.home()))
        if d:
            edit.setText(d)

    local_edit = QLineEdit(str(cur.get("game_root") or ""))
    btn_local = QPushButton("Browse...")
    btn_local.clicked.connect(lambda: _browse(local_edit, "Select Honkai: Star Rail Folder"))
    lr = QHBoxLayout()
    lr.addWidget(local_edit, 1)
    lr.addWidget(btn_local)
    form.addRow("Local HSR Folder:", lr)

    cdn_region = QComboBox()
    cdn_region.addItem("Global (OS)", "global")
    cdn_region.addItem("China (CN)", "cn")
    ri = cdn_region.findData(cur.get("cdn_region") or "global")
    if ri >= 0:
        cdn_region.setCurrentIndex(ri)
    form.addRow("CDN Region:", cdn_region)

    cdn_lang = QComboBox()
    for lbl, code in (("English", "en-us"), ("Japanese", "ja-jp"), ("Chinese", "zh-cn"), ("Korean", "ko-kr")):
        cdn_lang.addItem(lbl, code)
    li = cdn_lang.findData(cur.get("cdn_voice_lang") or "en-us")
    if li >= 0:
        cdn_lang.setCurrentIndex(li)
    form.addRow("CDN Voice Language:", cdn_lang)

    cdn_ws_edit = QLineEdit(str(cur.get("cdn_workspace") or hsr_cfg.default_cdn_workspace()))
    btn_ws = QPushButton("Browse...")
    btn_ws.clicked.connect(lambda: _browse(cdn_ws_edit, "Select HSR CDN Workspace Folder"))
    wr = QHBoxLayout()
    wr.addWidget(cdn_ws_edit, 1)
    wr.addWidget(btn_ws)
    form.addRow("CDN Workspace:", wr)

    chk_auto = QCheckBox("Enable On-Demand HSR CDN pull when available")
    chk_auto.setChecked(bool(cur.get("auto_cdn_pull", False)))
    form.addRow("", chk_auto)

    btn_dl = QPushButton("Download HSR PC Build from CDN")
    cdn_prog = QProgressBar()
    cdn_prog.setVisible(False)
    cdn_status = QLabel("")
    cdn_status.setWordWrap(True)
    cdn_status.setStyleSheet("color:#8f8f99; font-size:10px;")

    def _start_dl():
        if any(t.isRunning() for t in threads):
            return
        ws = Path(cdn_ws_edit.text().strip() or str(hsr_cfg.default_cdn_workspace()))
        reg = str(cdn_region.currentData() or "global")
        lang = str(cdn_lang.currentData() or "en-us")
        btn_dl.setEnabled(False)
        cdn_prog.setVisible(True)
        cdn_prog.setRange(0, 100)
        cdn_prog.setValue(0)
        cdn_status.setText("Connecting to HoYoverse CDN...")
        t = _HsrCdnThread(ws, reg, lang)
        threads.append(t)
        t.prog.connect(lambda p, m: (cdn_prog.setValue(p), cdn_status.setText(m)), Qt.QueuedConnection)
        t.done.connect(lambda ok, msg: (
            btn_dl.setEnabled(True),
            cdn_status.setText(msg),
            rb_cdn.setChecked(True) if ok else None,
        ), Qt.QueuedConnection)
        t.finished.connect(lambda th=t: (threads.remove(th) if th in threads else None, th.deleteLater()), Qt.QueuedConnection)
        t.start()

    btn_dl.clicked.connect(_start_dl)
    form.addRow("", btn_dl)
    form.addRow("", cdn_prog)
    form.addRow("", cdn_status)

    out_edit = QLineEdit(str(cur.get("export_dir") or hsr_cfg.default_export_dir()))
    btn_out = QPushButton("Browse...")
    btn_out.clicked.connect(lambda: _browse(out_edit, "Select HSR Export Folder"))
    orow = QHBoxLayout()
    orow.addWidget(out_edit, 1)
    orow.addWidget(btn_out)
    form.addRow("Export Folder:", orow)
    lay.addLayout(form)

    note = QLabel(f"Settings file: {hsr_cfg.HSR_SETTINGS_PATH}\nFully isolated from Zenless Zone Zero.")
    note.setStyleSheet("color:#5e5e68; font-size:10px;")
    lay.addWidget(note)
    lay.addStretch()

    btns = QHBoxLayout()
    btns.addStretch()
    btn_cancel = QPushButton("Cancel")
    btn_cancel.clicked.connect(dlg.reject)
    btn_save = EndfieldActionButton("SAVE SETTINGS", variant="primary", chamfer=8)
    btn_save.clicked.connect(dlg.accept)
    btns.addWidget(btn_cancel)
    btns.addWidget(btn_save)
    lay.addLayout(btns)

    accepted = dlg.exec() == QDialog.Accepted
    for t in list(threads):
        if t.isRunning():
            t.wait(2000)
    if not accepted:
        return None
    return {
        "source_mode": "cdn" if rb_cdn.isChecked() else "local",
        "game_root": local_edit.text().strip(),
        "cdn_region": str(cdn_region.currentData() or "global"),
        "cdn_voice_lang": str(cdn_lang.currentData() or "en-us"),
        "cdn_workspace": cdn_ws_edit.text().strip() or str(hsr_cfg.default_cdn_workspace()),
        "auto_cdn_pull": chk_auto.isChecked(),
        "export_dir": out_edit.text().strip() or str(hsr_cfg.default_export_dir()),
    }


def make_hsr_adapter(initial_root: Path | None = None) -> GameStudioAdapter:
    """Create the `GameStudioAdapter` plugging Honkai: Star Rail into `TemplateStudioWindow`."""
    state: dict = {"settings": hsr_cfg.load_hsr_settings()}
    if initial_root is not None:
        cand = Path(initial_root)
        if cand.is_dir() and not state["settings"].get("game_root"):
            state["settings"]["game_root"] = str(cand)

    def _active_root() -> Path | None:
        return hsr_cfg.get_hsr_active_source_root(state["settings"])

    def _export_dir() -> Path:
        return hsr_cfg.get_hsr_export_dir(state["settings"])

    def _load_entries() -> tuple[list[dict], str]:
        doc = hsr_idx.load_hsr_asset_map()
        if doc and isinstance(doc.get("entries"), list):
            ents = doc["entries"]
            return ents, f"HSR Catalog ready — {len(ents):,} entries ({doc.get('blocks_indexed', 0):,} blocks)"
        return [], "No HSR asset map cached — open ☰ → Rebuild Honkai: Star Rail Asset Map..."

    def _export_entry(entry: dict, *, mode: str = "glb", asset_types: str = "Texture2D,Material,Sprite", log_cb=None) -> tuple[int, Path | None]:
        root = _active_root()
        if root is None:
            return 1, None
        exp_root = _export_dir()
        if mode == "glb":
            return hsr_exp.export_hsr_entry_glb(root, exp_root, entry, log_cb=log_cb)
        return hsr_exp.export_hsr_entry_assets(root, exp_root, entry, asset_types=asset_types, log_cb=log_cb)

    def _open_settings(parent) -> bool:
        updated = _open_hsr_settings_dialog(state["settings"], parent=parent)
        if updated is None:
            return False
        state["settings"] = updated
        hsr_cfg.save_hsr_settings(updated)
        return True

    def _rebuild_map(log_cb, progress_cb) -> tuple[dict | None, str]:
        root = _active_root()
        if root is None:
            return None, "HSR game folder is not set."
        try:
            doc = hsr_idx.build_hsr_asset_map(root, log_cb=log_cb, progress_cb=progress_cb)
            return doc, ""
        except Exception as exc:
            return None, str(exc)

    return GameStudioAdapter(
        game_id="hsr",
        display_name="Honkai: Star Rail",
        rust_game_id="hsr",
        categories=CATEGORY_DEFS,
        default_category="Characters",
        favorites_path=_FAVS_PATH,
        get_active_root=_active_root,
        get_export_dir=_export_dir,
        load_entries=_load_entries,
        is_exported=lambda e: hsr_exp.is_entry_exported(_export_dir(), e),
        entry_export_dir=lambda e: hsr_exp.entry_export_dir(_export_dir(), e),
        entry_expected_glb=lambda e: hsr_exp.entry_expected_glb(_export_dir(), e),
        get_icon_path=lambda e: hsr_icons.get_cached_icon_path(e, hsr_exp.entry_export_dir(_export_dir(), e)),
        fetch_icon_async=lambda e: hsr_icons.extract_icon_to_cache(e, _active_root()),
        export_entry=_export_entry,
        scan_archives=scan_hsr_containers,
        open_settings=_open_settings,
        rebuild_map=_rebuild_map,
    )


def build_hsr_window_class():
    """Return a `TemplateStudioWindow` subclass bound to Honkai: Star Rail's adapter."""
    TemplateStudioWindow = build_template_studio_class()

    class HsrExplorerWindow(TemplateStudioWindow):
        def __init__(self, initial_root: Path | None = None, *, return_to_launcher_cb=None, parent=None):
            self._settings_ref = _base_cfg
            super().__init__(
                make_hsr_adapter(initial_root=initial_root),
                return_to_launcher_cb=return_to_launcher_cb,
                parent=parent,
            )

    return HsrExplorerWindow
