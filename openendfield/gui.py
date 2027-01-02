"""Thin Arknights: Endfield Studio adapter backed 100% by `opengacha-rs`."""
from __future__ import annotations

import html
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from opengacha.studio_template import StudioGameBackend, build_studio_window, open_studio_window
from openzenless import config as cfg, rust_bridge
from . import settings as _ef_settings

ENDFIELD_CACHE_DIR = _ef_settings.ENDFIELD_CACHE_DIR
ENDFIELD_SETTINGS_PATH = _ef_settings.ENDFIELD_SETTINGS_PATH
ENDFIELD_CATALOG_PATH = _ef_settings.ENDFIELD_CATALOG_PATH
ENDFIELD_ICON_CACHE_DIR = _ef_settings.ENDFIELD_ICON_CACHE_DIR
ENDFIELD_FAVS_PATH = _ef_settings.ENDFIELD_FAVS_PATH
auto_detect_endfield_game_root = _ef_settings.auto_detect_endfield_game_root
scan_existing_endfield_installs = _ef_settings.scan_existing_endfield_installs
resolve_endfield_files_root = _ef_settings.resolve_endfield_files_root
_default_settings = _ef_settings._default_settings

_3D_CATS = {"characters", "monsters", "npcs", "weapons", "factory", "interactives", "props", "maps"}

_LEGACY_CAT_MAP = {
    "enemies": "monsters",
    "scenes": "maps",
    "ui": "media2d",
}

_CAT_ACCENTS = {
    "characters": "#f59e0b",
    "monsters": "#ef4444",
    "npcs": "#22c55e",
    "weapons": "#a855f7",
    "factory": "#fb923c",
    "interactives": "#06b6d4",
    "props": "#fbbf24",
    "maps": "#38bdf8",
    "vfx": "#c084fc",
    "media2d": "#e879f9",
    "audio": "#2dd4bf",
    "story": "#f5d800",
    "tables": "#a1a1aa",
}

_CAT_ICON_KINDS = {
    "characters": "characters",
    "monsters": "monsters",
    "npcs": "npcs",
    "weapons": "weapons",
    "factory": "factory",
    "interactives": "interactives",
    "props": "props",
    "maps": "maps",
    "vfx": "vfx",
    "media2d": "media2d",
    "audio": "audio",
    "story": "textmap",
    "tables": "fonts",
}

_RARITY_COLORS = {
    6: "#f5d800",
    5: "#f59e0b",
    4: "#a855f7",
    3: "#38bdf8",
}

_ENEMY_TIER_ORDER = {
    "boss": 0,
    "alpha": 1,
    "elite": 2,
    "advanced": 3,
    "common": 4,
}

_ENEMY_TIER_COLORS = {
    "boss": "#ef4444",
    "alpha": "#f97316",
    "elite": "#f59e0b",
    "advanced": "#38bdf8",
    "common": "#a1a1aa",
}

_FACTORY_ROLE_ORDER = [
    ("core_hub", "Core Hubs & PAC"),
    ("electric_machine", "Power & Grid"),
    ("source_machine", "Extraction & Mining"),
    ("basic_machine", "Processing Units"),
    ("assemble_machine", "Synthesis & Reactors"),
    ("storage", "Logistics & Depots"),
    ("battle_machine", "Combat Towers & Turrets"),
    ("extra_machine", "Field Mobility & Support"),
    ("soil", "Agriculture & Hydroponics"),
    ("decor_special", "Decor & Special Facilities"),
]
_FACTORY_ROLE_LABELS = dict(_FACTORY_ROLE_ORDER)

_INTERACTIVE_ORDER = [
    ("spaceship", "OMV Dijiang & Spaceship"),
    ("platform", "Platforms, Bridges & Doors"),
    ("puzzle", "Puzzles & Mechanisms"),
    ("doodad", "World Doodads & Cores"),
    ("collectible", "Collectibles, Crates & Flora"),
    ("portal", "Portals, Triggers & Landmarks"),
    ("mechanism", "Other World Mechanisms"),
]
_INTERACTIVE_LABELS = dict(_INTERACTIVE_ORDER)

_PROP_ORDER = [
    ("deco", "Operator Deco Items"),
    ("handheld", "NPC Handhelds"),
    ("item", "3D Items"),
    ("world_prop", "World Props"),
]
_PROP_LABELS = dict(_PROP_ORDER)

_MAP_KIND_LABELS = {
    "zone": "Exploration Zone",
    "hub": "Hub & Base",
    "dungeon": "Dungeon / Protocol Space",
    "activity": "Special Stage",
    "terrain_kit": "Terrain / NavMesh Kit",
}

_MAP_WORLD_ORDER = {
    "map01": 0,
    "map02": 1,
    "base01": 2,
    "spaceship": 2,
    "dung01": 3,
    "dung02": 4,
    "indie": 5,
}

_MEDIA2D_ORDER = [
    ("portrait", "Portraits & Operator Art"),
    ("sprite_pack", "UI Sprite Packs"),
    ("ui_prefab", "UI Screen Prefabs"),
    ("factory_ui", "Factory & Blueprint UI"),
    ("map_ui", "World Map UI"),
    ("texture_pack", "UI Textures"),
]
_MEDIA2D_LABELS = dict(_MEDIA2D_ORDER)

_STORY_ORDER = [
    ("levelseq", "Level Sequences"),
    ("cutscene", "Cutscene Transitions"),
    ("dialog", "Dialog Timelines"),
]
_STORY_LABELS = dict(_STORY_ORDER)

_TABLE_ORDER = [
    ("characters", "Characters & Combat"),
    ("factory", "AIC Factory & Recipes"),
    ("weapons", "Weapons & Equipment"),
    ("monsters", "Enemies & Drops"),
    ("maps", "Worlds, Maps & Dungeons"),
    ("spaceship", "OMV Dijiang & Spaceship"),
    ("audio", "Audio & Localization"),
    ("config", "Core & System Config"),
]
_TABLE_LABELS = dict(_TABLE_ORDER)


def _safe_stem(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "asset")).strip("._-")
    return s or "asset"


def _fmt_bytes(n: int) -> str:
    val = float(max(0, int(n)))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} GB"


def load_endfield_settings() -> dict:
    return _ef_settings.load_endfield_settings(ENDFIELD_SETTINGS_PATH)


def save_endfield_settings(settings: dict) -> None:
    _ef_settings.save_endfield_settings(settings, ENDFIELD_SETTINGS_PATH)


def _load_favorites() -> set[str]:
    return _ef_settings.load_endfield_favorites(ENDFIELD_FAVS_PATH)


def _save_favorites(favs: set[str]) -> None:
    _ef_settings.save_endfield_favorites(favs, ENDFIELD_FAVS_PATH)


def load_endfield_catalog() -> dict | None:
    return _ef_settings.load_endfield_catalog(ENDFIELD_CATALOG_PATH)


def _run_rs(
    args: list[str],
    log_cb: Callable[[str], None] | None = None,
    cancel_ev: threading.Event | None = None,
) -> tuple[int, str]:
    rs_bin = rust_bridge.find_rust_bin()
    if rs_bin is None:
        msg = "opengacha-rs binary not found. Install the OpenGacha Native Engine in the launcher."
        if log_cb:
            log_cb(f"[ERROR] {msg}")
        return 1, msg
    cmd = [str(rs_bin), *args]
    if log_cb:
        log_cb(f"[Rust] {' '.join(str(a) for a in args[:6])}...")
    out_lines: list[str] = []
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **cfg.subprocess_no_window_kwargs(),
    )
    assert proc.stdout is not None
    cancelled = False

    def _reader() -> None:
        for line in proc.stdout:
            ln = line.rstrip()
            if ln:
                out_lines.append(ln)
                if log_cb:
                    log_cb(ln)

    rt = threading.Thread(target=_reader, daemon=True)
    rt.start()
    while proc.poll() is None:
        if cancel_ev is not None and cancel_ev.is_set():
            cancelled = True
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            break
        time.sleep(0.05)
    rt.join(timeout=2.0)
    rc = proc.wait()
    if cancelled:
        if log_cb:
            log_cb("[CANCELLED] opengacha-rs terminated by user.")
        return 130, "\n".join(out_lines)
    return rc, "\n".join(out_lines)


def _entry_out_dir(export_dir: Path, entry: dict) -> Path:
    cat = _LEGACY_CAT_MAP.get(str(entry.get("category") or "other"), str(entry.get("category") or "other")).title()
    eid = _safe_stem(str(entry.get("id") or entry.get("name") or "asset"))
    return export_dir / cat / eid


def _entry_expected_glb(export_dir: Path, entry: dict) -> Path:
    return _entry_out_dir(export_dir, entry) / f"{_safe_stem(entry.get('id') or entry.get('name'))}.glb"


def _build_folder_rows(
    cat_key: str,
    buckets: dict[str, list[dict]],
    order_pairs: list[tuple[str, str]],
    *,
    unit_label: str = "item(s)",
    extra_desc: str = "",
) -> list[dict]:
    order_map = {k: i for i, (k, _) in enumerate(order_pairs)}
    label_map = dict(order_pairs)
    folder_rows: list[dict] = []
    for sub_key, ch_rows in sorted(
        buckets.items(),
        key=lambda kv: (order_map.get(kv[0], 99), label_map.get(kv[0], kv[0]).lower()),
    ):
        if not ch_rows:
            continue
        label = label_map.get(sub_key, sub_key.replace("_", " ").title())
        sub_kinds: set[str] = {sub_key}
        for c in ch_rows:
            sk = c.get("sub_kinds")
            if sk:
                sub_kinds.update(sk)
            elif c.get("kind_key"):
                sub_kinds.add(str(c["kind_key"]))
        folder_rows.append({
            "cat": cat_key,
            "is_folder": True,
            "id": f"{cat_key}:{sub_key}",
            "name": label,
            "status": f"{len(ch_rows)} {unit_label}",
            "blocks": [],
            "children": ch_rows,
            "kind_key": sub_key,
            "sub_kinds": sub_kinds,
            "curated": any(c.get("curated", True) for c in ch_rows),
            "exported": any(c.get("exported") for c in ch_rows),
            "folder_desc": extra_desc,
            "search_extra": f"{label} {sub_key}".lower(),
        })
    return folder_rows


class EndfieldPortraitCatalog:
    """Lookup map pairing Endfield catalog IDs with their icon bundles and sprite names."""

    def __init__(self, entries: list[dict] | None = None):
        self._by_id: dict[str, dict] = {}
        for e in entries or ():
            eid = str(e.get("id") or "").lower()
            ic = str(e.get("icon_bundle") or "")
            if eid and ic:
                self._by_id[eid] = {
                    "icon_bundle": ic,
                    "icon_name": str(e.get("icon_name") or ""),
                    "name": e.get("name", eid),
                }

    def lookup(self, item_id: str) -> dict | None:
        return self._by_id.get(str(item_id or "").lower())


class EndfieldPortraitStore:
    """Lazy icon extractor backed by in-process `EndfieldFfiSession` (CLI fallback)."""

    def __init__(self, catalog_provider: Callable[[], dict | None]):
        self._catalog_provider = catalog_provider
        self._game_root: Path | None = None
        self._ffi_session: rust_bridge.EndfieldFfiSession | None = None
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ef-icon")
        self._lock = threading.Lock()
        self._inflight: set[str] = set()
        self._failed: set[str] = set()
        self.cache_dir = ENDFIELD_ICON_CACHE_DIR

    def set_game_root(self, game_root: Path | None) -> None:
        new_root = Path(game_root) if game_root else None
        with self._lock:
            if new_root == self._game_root:
                return
            old = self._ffi_session
            self._ffi_session = None
            self._game_root = new_root
            self._failed.clear()
        if old is not None:
            old.close()

    def _get_ffi_session(self, groot: Path) -> rust_bridge.EndfieldFfiSession | None:
        with self._lock:
            if self._game_root != groot:
                return None
            if self._ffi_session is None:
                sess = rust_bridge.EndfieldFfiSession(groot)
                if sess.is_open:
                    self._ffi_session = sess
                else:
                    return None
            return self._ffi_session

    def _build_cat(self) -> EndfieldPortraitCatalog:
        doc = self._catalog_provider()
        return EndfieldPortraitCatalog(doc.get("entries") if doc else None)

    def load_cached_catalog(self) -> EndfieldPortraitCatalog:
        return self._build_cat()

    def refresh_catalog_async(self, on_ready=None, force: bool = False) -> None:
        _ = force
        if on_ready is not None:
            on_ready(self._build_cat())

    def _parse_url(self, url: str) -> tuple[str, str, str] | None:
        if not url or not url.startswith("ef_icon://"):
            return None
        raw = url[len("ef_icon://"):]
        if "|" not in raw:
            return None
        parts = raw.split("|", 2)
        eid = _safe_stem(parts[0])
        bname = parts[1].strip()
        icon_name = parts[2].strip() if len(parts) >= 3 else ""
        return (eid, bname, icon_name) if eid and bname else None

    def get_cached_image_path(self, url: str) -> Path | None:
        parsed = self._parse_url(url)
        if parsed is None:
            return None
        p = self.cache_dir / f"{parsed[0]}.png"
        return p if p.is_file() and p.stat().st_size > 0 else None

    def fetch_image_async(self, url: str, on_ready=None) -> None:
        cached = self.get_cached_image_path(url)
        if cached is not None:
            if on_ready is not None:
                on_ready(url, str(cached))
            return
        parsed = self._parse_url(url)
        groot = self._game_root
        if parsed is None or groot is None:
            return
        eid, bname, icon_name = parsed
        with self._lock:
            if eid in self._inflight or eid in self._failed:
                return
            self._inflight.add(eid)

        def _worker() -> None:
            dst = self.cache_dir / f"{eid}.png"
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                ffi_sess = self._get_ffi_session(groot)
                if ffi_sess is not None:
                    res = ffi_sess.extract_portrait(bname, icon_name, dst)
                    if res is True and dst.is_file() and dst.stat().st_size > 0:
                        if on_ready is not None:
                            on_ready(url, str(dst))
                        return
                    if res is False:
                        with self._lock:
                            self._failed.add(eid)
                        return
                cmd = [
                    "endfield-export",
                    "--root", str(groot),
                    "--bundles", bname,
                    "--portrait-out", str(dst),
                    "--json",
                ]
                if icon_name:
                    cmd.extend(["--portrait-name", icon_name])
                rc, _ = _run_rs(cmd)
                if rc != 0 or not dst.is_file() or dst.stat().st_size == 0:
                    with self._lock:
                        self._failed.add(eid)
                    return
                if on_ready is not None:
                    on_ready(url, str(dst))
            finally:
                with self._lock:
                    self._inflight.discard(eid)

        self._pool.submit(_worker)


def _open_endfield_settings_dialog(cur: dict, parent=None) -> dict | None:
    from PySide6.QtCore import QThread, Signal
    from PySide6.QtWidgets import (
        QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
        QLineEdit, QPushButton, QTextEdit, QVBoxLayout,
    )

    dlg = QDialog(parent)
    dlg.setWindowTitle("Arknights: Endfield Sources & CDN")
    dlg.resize(560, 340)
    lay = QVBoxLayout(dlg)
    form = QFormLayout()

    root_edit = QLineEdit(str(cur.get("game_root") or ""))
    btn_browse = QPushButton("Browse...")

    def _pick_root() -> None:
        d = QFileDialog.getExistingDirectory(dlg, "Select Endfield Game / VFS Directory", root_edit.text() or str(Path.home()))
        if d:
            root_edit.setText(d)

    btn_browse.clicked.connect(_pick_root)
    btn_detect = QPushButton("Auto-Detect")

    def _auto_detect() -> None:
        hit = auto_detect_endfield_game_root()
        if hit is not None:
            root_edit.setText(str(hit))
            log_view.append(f"Detected Endfield install: {hit}")
        else:
            log_view.append("No local Endfield install found automatically.")

    btn_detect.clicked.connect(_auto_detect)
    row_root = QHBoxLayout()
    row_root.addWidget(root_edit, 1)
    row_root.addWidget(btn_detect)
    row_root.addWidget(btn_browse)
    form.addRow("Game Root:", row_root)

    plat_box = QComboBox()
    plat_box.addItems(["android", "windows", "ios"])
    plat_box.setCurrentText(str(cur.get("cdn_platform") or "android"))
    form.addRow("CDN Platform:", plat_box)

    prof_box = QComboBox()
    prof_box.addItems(["manifests", "core", "full"])
    prof_box.setCurrentText(str(cur.get("cdn_profile") or "core"))
    form.addRow("CDN Profile:", prof_box)
    lay.addLayout(form)

    log_view = QTextEdit()
    log_view.setReadOnly(True)
    log_view.setMaximumHeight(110)
    log_view.setPlaceholderText("Optional: download Endfield files directly from Gryphline CDN via opengacha-rs.")
    lay.addWidget(log_view)

    btn_cdn = QPushButton("Download from CDN")
    btn_ok = QPushButton("Save")
    btn_cancel = QPushButton("Cancel")
    btn_row = QHBoxLayout()
    btn_row.addWidget(btn_cdn)
    btn_row.addStretch(1)
    btn_row.addWidget(btn_cancel)
    btn_row.addWidget(btn_ok)
    lay.addLayout(btn_row)

    holder: dict = {"thr": None}

    class _CdnWorker(QThread):
        line = Signal(str)
        done = Signal(int)

        def run(self) -> None:
            rc, _ = _run_rs([
                "endfield-cdn",
                "--platform", plat_box.currentText(),
                "--profile", prof_box.currentText(),
                "--jobs", "8",
                "--out", root_edit.text().strip(),
            ], log_cb=self.line.emit)
            self.done.emit(rc)

    def _start_cdn() -> None:
        if not root_edit.text().strip():
            log_view.append("Select an output Game Root directory first.")
            return
        btn_cdn.setEnabled(False)
        w = _CdnWorker()
        w.line.connect(log_view.append)
        w.done.connect(lambda rc: (btn_cdn.setEnabled(True), log_view.append(f"CDN finished (exit={rc}).")))
        holder["thr"] = w
        w.start()

    btn_cdn.clicked.connect(_start_cdn)
    btn_ok.clicked.connect(dlg.accept)
    btn_cancel.clicked.connect(dlg.reject)
    if dlg.exec() != QDialog.Accepted:
        return None
    updated = dict(cur)
    updated["game_root"] = root_edit.text().strip()
    updated["cdn_platform"] = plat_box.currentText()
    updated["cdn_profile"] = prof_box.currentText()
    return updated


def _open_endfield_catalog_dialog(game_root: Path | None, parent=None) -> bool:
    from PySide6.QtCore import QThread, Signal
    from PySide6.QtWidgets import (
        QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QTextEdit, QVBoxLayout,
    )

    if game_root is None or not game_root.is_dir():
        QMessageBox.warning(parent, "Endfield Catalog", "Select a valid Endfield directory first.")
        return False

    dlg = QDialog(parent)
    dlg.setWindowTitle("Building Arknights: Endfield Catalog")
    dlg.resize(580, 320)
    lay = QVBoxLayout(dlg)
    status_lbl = QLabel(f"Scanning {game_root} with opengacha-rs...")
    lay.addWidget(status_lbl)

    pbar = QProgressBar()
    pbar.setRange(0, 0)
    lay.addWidget(pbar)

    log_view = QTextEdit()
    log_view.setReadOnly(True)
    lay.addWidget(log_view, 1)

    btn_cancel = QPushButton("Cancel")
    btn_row = QHBoxLayout()
    btn_row.addStretch(1)
    btn_row.addWidget(btn_cancel)
    lay.addLayout(btn_row)

    cancel_ev = threading.Event()
    result: dict = {"rc": 1, "out": ""}

    class _CatalogWorker(QThread):
        line = Signal(str)
        done = Signal(int, str)

        def run(self) -> None:
            rc, out = _run_rs(
                [
                    "endfield-catalog",
                    "--root", str(game_root),
                    "--out", str(ENDFIELD_CATALOG_PATH),
                ],
                log_cb=self.line.emit,
                cancel_ev=cancel_ev,
            )
            self.done.emit(rc, out)

    worker = _CatalogWorker()

    def _on_cancel() -> None:
        cancel_ev.set()
        btn_cancel.setEnabled(False)
        status_lbl.setText("Cancelling catalog build...")

    def _on_done(rc: int, out: str) -> None:
        result["rc"] = rc
        result["out"] = out
        if rc == 0:
            dlg.accept()
        elif rc == 130:
            dlg.reject()
        else:
            pbar.setRange(0, 100)
            pbar.setValue(0)
            status_lbl.setText(f"Catalog build failed (exit {rc}).")
            btn_cancel.setText("Close")
            btn_cancel.setEnabled(True)
            btn_cancel.clicked.disconnect()
            btn_cancel.clicked.connect(dlg.reject)

    btn_cancel.clicked.connect(_on_cancel)
    worker.line.connect(log_view.append)
    worker.done.connect(_on_done)
    worker.start()
    dlg.exec()
    if worker.isRunning():
        cancel_ev.set()
        worker.wait(3000)
    return result["rc"] == 0


def make_endfield_backend(initial_root: Path | None = None) -> StudioGameBackend:
    """Create a thin `StudioGameBackend` wired 100% to `opengacha-rs`."""
    state: dict = {
        "settings": load_endfield_settings(),
        "doc": None,
        "by_cat": {},
    }
    if initial_root is not None:
        state["settings"]["game_root"] = str(initial_root)

    def _active_root() -> Path | None:
        raw = str(state["settings"].get("game_root") or "").strip()
        return Path(raw) if raw and Path(raw).is_dir() else None

    def _export_dir() -> Path:
        p = Path(str(state["settings"].get("export_dir") or _default_settings()["export_dir"]))
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _set_export_dir(p: Path) -> Path:
        state["settings"]["export_dir"] = str(p)
        save_endfield_settings(state["settings"])
        return Path(p)

    def _reload_doc() -> None:
        doc = load_endfield_catalog()
        by_cat: dict[str, list[dict]] = {}
        if doc:
            for raw_e in doc.get("entries") or ():
                if not isinstance(raw_e, dict):
                    continue
                raw_cat = str(raw_e.get("category") or "tables")
                ck = _LEGACY_CAT_MAP.get(raw_cat, raw_cat)
                e = raw_e if ck == raw_cat else {**raw_e, "category": ck}
                by_cat.setdefault(ck, []).append(e)
            for ck, lst in by_cat.items():
                if ck in ("characters", "weapons"):
                    lst.sort(key=lambda x: (-int(x.get("rarity") or 0), str(x.get("name") or "").lower()))
                elif ck == "monsters":
                    lst.sort(key=lambda x: (
                        _ENEMY_TIER_ORDER.get(str(x.get("sub_category") or "common").lower(), 9),
                        str(x.get("name") or "").lower(),
                    ))
                else:
                    lst.sort(key=lambda x: str(x.get("name") or "").lower())
        state["doc"] = doc
        state["by_cat"] = by_cat

    _reload_doc()

    def _entry_to_row(e: dict, ck: str, roots: list[Path]) -> dict:
        exp_root = roots[0] if roots else _export_dir()
        glb_p = _entry_expected_glb(exp_root, e) if ck in _3D_CATS else None
        out_d = _entry_out_dir(exp_root, e)
        is_exp = (
            bool(glb_p and glb_p.is_file() and glb_p.stat().st_size > 0)
            if ck in _3D_CATS
            else (out_d.is_dir() and any(out_d.iterdir()))
        )
        present = bool(e.get("present"))
        n_bnd = len(e.get("bundles") or ()) + len(e.get("anim_bundles") or ())
        if ck == "audio":
            status = _fmt_bytes(int(e.get("size_bytes") or 0))
        elif ck == "tables":
            status = _fmt_bytes(int(e.get("size_bytes") or 0))
        elif is_exp:
            status = "Exported"
        elif n_bnd:
            status = f"{n_bnd} ab"
        else:
            status = "Icon Only" if e.get("icon_bundle") else "Missing"
        return {
            "cat": ck,
            "id": str(e.get("id") or ""),
            "key": str(e.get("id") or ""),
            "name": str(e.get("name") or e.get("id") or ""),
            "status": status,
            "blocks": list(e.get("bundles") or ()),
            "entry": e,
            "exported": is_exp,
            "anim_count": len(e.get("anim_bundles") or ()),
            "kind_key": str(e.get("sub_category") or ("audio_pck" if ck == "audio" else ck)),
            "search_extra": (
                f"{e.get('name', '')} {e.get('id', '')} {e.get('subtitle', '')} "
                f"{e.get('element', '')} {e.get('profession', '')} {e.get('weapon_type', '')} "
                f"{e.get('region', '')} {present}"
            ).lower(),
        }

    def _get_category_entries() -> list[tuple[str | None, str]]:
        bc = state["by_cat"]
        map_ents = bc.get("maps", ())
        curated_maps = sum(1 for e in map_ents if str(e.get("sub_category") or "") != "terrain_kit")
        n_maps = curated_maps if curated_maps > 0 else len(map_ents)
        return [
            (None, "3D MODELS"),
            ("characters", f"Characters ({len(bc.get('characters', ()))})"),
            ("monsters", f"Enemies & Bosses ({len(bc.get('monsters', ()))})"),
            ("npcs", f"NPCs ({len(bc.get('npcs', ()))})"),
            ("weapons", f"Weapons & Gear ({len(bc.get('weapons', ()))})"),
            ("factory", f"AIC Factory & Grid ({len(bc.get('factory', ()))})"),
            ("interactives", f"World Mechanisms ({len(bc.get('interactives', ()))})"),
            ("props", f"Props & World Objects ({len(bc.get('props', ()))})"),
            (None, "WORLDS & EFFECTS"),
            ("maps", f"Maps & Stages ({n_maps})"),
            ("vfx", f"VFX & Particles ({len(bc.get('vfx', ()))})"),
            (None, "2D & AUDIO"),
            ("media2d", f"UI & Sprites ({len(bc.get('media2d', ()))})"),
            ("audio", f"Audio & Voices ({len(bc.get('audio', ()))})"),
            (None, "TEXT & DATA"),
            ("story", f"Story & Cutscenes ({len(bc.get('story', ()))})"),
            ("tables", f"Game Data & Tables ({len(bc.get('tables', ()))})"),
        ]

    def _load_category_items(cat_key: str) -> tuple[list[dict], list[tuple[str, str]]]:
        ents = state["by_cat"].get(cat_key, ())
        roots = [_export_dir()]

        if cat_key == "characters":
            rows_out: list[dict] = []
            for e in ents:
                row = _entry_to_row(e, "characters", roots)
                sk: set[str] = set()
                r_num = e.get("rarity")
                el = str(e.get("element") or "").strip()
                prof = str(e.get("profession") or "").strip()
                wt = str(e.get("weapon_type") or "").strip()
                if r_num:
                    sk.add(f"rarity:{r_num}")
                if el:
                    sk.add(f"el:{el.lower()}")
                if prof:
                    sk.add(f"prof:{prof.lower()}")
                if wt:
                    sk.add(f"wpn:{wt.lower().replace(' ', '_')}")
                if int(row.get("anim_count") or 0) > 0:
                    sk.add("animated")
                row["sub_kinds"] = sk
                parts = [p for p in (f"{r_num}★" if r_num else "", el, prof) if p]
                if row["exported"]:
                    parts.append("Exported")
                if parts:
                    row["status"] = " • ".join(parts)
                rows_out.append(row)
            return rows_out, [
                ("Playable Characters (default)", "all"),
                ("6★ Operators", "rarity:6"),
                ("5★ Operators", "rarity:5"),
                ("4★ Operators", "rarity:4"),
                ("Cryo", "el:cryo"),
                ("Heat", "el:heat"),
                ("Electric", "el:electric"),
                ("Nature", "el:nature"),
                ("Physical", "el:physical"),
                ("Guard", "prof:guard"),
                ("Striker", "prof:striker"),
                ("Caster", "prof:caster"),
                ("Vanguard", "prof:vanguard"),
                ("Defender", "prof:defender"),
                ("Supporter", "prof:supporter"),
                ("Has Animations", "animated"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "monsters":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "monsters", roots)
                tier = str(e.get("sub_category") or "common").lower()
                tier_lbl = str(e.get("region") or tier.title())
                sk = {tier}
                if int(row.get("anim_count") or 0) > 0:
                    sk.add("animated")
                row["kind_key"] = tier
                row["sub_kinds"] = sk
                row["status"] = f"{tier_lbl} • {row['status']}"
                rows_out.append(row)
            return rows_out, [
                ("All Enemies & Bosses", "all"),
                ("Bosses", "boss"),
                ("Alpha", "alpha"),
                ("Elites", "elite"),
                ("Advanced", "advanced"),
                ("Common Enemies", "common"),
                ("Has Animations", "animated"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "npcs":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "npcs", roots)
                sub = str(e.get("sub_category") or "world").lower()
                reg = str(e.get("region") or sub.title())
                sk = {sub}
                if int(row.get("anim_count") or 0) > 0:
                    sk.add("animated")
                row["kind_key"] = sub
                row["sub_kinds"] = sk
                row["status"] = f"{reg} • {row['status']}"
                rows_out.append(row)
            return rows_out, [
                ("All NPCs", "all"),
                ("Story & Named NPCs", "story"),
                ("World NPCs", "world"),
                ("Special / Creatures", "special"),
                ("Has Animations", "animated"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "weapons":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "weapons", roots)
                wt_key = str(e.get("sub_category") or "misc").lower()
                wt_lbl = str(e.get("weapon_type") or wt_key.replace("_", " ").title())
                r_num = e.get("rarity")
                row["kind_key"] = wt_key
                row["sub_kinds"] = {wt_key}
                parts = [p for p in (f"{r_num}★" if r_num else "", wt_lbl) if p]
                if row["exported"]:
                    parts.append("Exported")
                row["status"] = " • ".join(parts)
                rows_out.append(row)
            return rows_out, [
                ("All Weapons & Gear", "all"),
                ("Swords", "sword"),
                ("Great Swords", "great_sword"),
                ("Arts Units", "arts_unit"),
                ("Polearms", "polearm"),
                ("Handcannons", "handcannon"),
                ("Misc & Prop Weapons", "misc"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "factory":
            buckets: dict[str, list[dict]] = {}
            for e in ents:
                row = _entry_to_row(e, "factory", roots)
                sub = str(e.get("sub_category") or "decor_special").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                buckets.setdefault(sub, []).append(row)
            folders = _build_folder_rows(
                "factory",
                buckets,
                _FACTORY_ROLE_ORDER,
                unit_label="facility(s)",
                extra_desc="Endfield AIC Factory buildings grouped by <code>quickBarType</code>. ECS-instanced <code>.asset</code> models export standalone meshes automatically to GLB.",
            )
            return folders, [
                ("All AIC Facilities", "all"),
                *[(lbl, k) for k, lbl in _FACTORY_ROLE_ORDER],
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "interactives":
            buckets = {}
            for e in ents:
                row = _entry_to_row(e, "interactives", roots)
                sub = str(e.get("sub_category") or "mechanism").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                buckets.setdefault(sub, []).append(row)
            folders = _build_folder_rows(
                "interactives",
                buckets,
                _INTERACTIVE_ORDER,
                unit_label="object(s)",
                extra_desc="Endfield world mechanisms, puzzles, bridges, and OMV Dijiang spaceship modules.",
            )
            return folders, [
                ("All World Mechanisms", "all"),
                *[(lbl, k) for k, lbl in _INTERACTIVE_ORDER],
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "props":
            buckets = {}
            for e in ents:
                row = _entry_to_row(e, "props", roots)
                sub = str(e.get("sub_category") or "world_prop").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                buckets.setdefault(sub, []).append(row)
            folders = _build_folder_rows(
                "props",
                buckets,
                _PROP_ORDER,
                unit_label="item(s)",
                extra_desc="Operator deco items, NPC handhelds, 3D items, and world props.",
            )
            return folders, [
                ("All Props & Objects", "all"),
                *[(lbl, k) for k, lbl in _PROP_ORDER],
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "maps":
            worlds: dict[str, dict] = {}
            for e in ents:
                eid = str(e.get("id") or "")
                wid = eid.split("/", 1)[0] if "/" in eid else "other"
                reg_lbl = str(e.get("region") or wid.upper())
                sub = str(e.get("sub_category") or "zone").lower()
                bkt = worlds.get(wid)
                if bkt is None:
                    bkt = {
                        "label": reg_lbl,
                        "order": _MAP_WORLD_ORDER.get(wid, 99),
                        "children": [],
                    }
                    worlds[wid] = bkt
                row = _entry_to_row(e, "maps", roots)
                row["is_folder"] = False
                row["kind_key"] = sub
                row["curated"] = sub != "terrain_kit"
                row["sub_kinds"] = {sub, f"world:{wid}"}
                mk_lbl = _MAP_KIND_LABELS.get(sub, sub.title())
                row["status"] = f"{mk_lbl} • {len(e.get('bundles') or ())} ab" + (" • Exported" if row["exported"] else "")
                bkt["children"].append(row)

            folder_rows: list[dict] = []
            world_filters: list[tuple[str, str]] = []
            for wid, bkt in sorted(worlds.items(), key=lambda kv: (kv[1]["order"], kv[1]["label"].lower())):
                ch_rows = bkt["children"]
                cur_n = sum(1 for c in ch_rows if c.get("curated", True))
                shown_n = cur_n if cur_n > 0 else len(ch_rows)
                sub_kinds = {f"world:{wid}"} | {str(c.get("kind_key") or "zone") for c in ch_rows}
                folder_rows.append({
                    "cat": "maps",
                    "is_folder": True,
                    "id": f"world:{wid}",
                    "name": bkt["label"],
                    "status": f"{shown_n} zone(s)",
                    "blocks": [],
                    "children": ch_rows,
                    "kind_key": f"world:{wid}",
                    "curated": any(c.get("curated", True) for c in ch_rows),
                    "sub_kinds": sub_kinds,
                    "exported": any(c.get("exported") for c in ch_rows),
                    "folder_desc": "Expand to browse exploration zones, dungeons, and hubs. Terrain & NavMesh utility kits are hidden under <i>Curated Maps (default)</i>.",
                    "search_extra": f"{bkt['label']} {wid}".lower(),
                })
                if bkt["order"] < 90:
                    world_filters.append((bkt["label"], f"world:{wid}"))

            return folder_rows, [
                ("Curated Maps (default)", "curated"),
                ("Exploration Zones", "zone"),
                ("Hubs & Base", "hub"),
                ("Dungeons & Protocol Spaces", "dungeon"),
                ("Special & Activity Stages", "activity"),
                *world_filters,
                ("Terrain & NavMesh Kits", "terrain_kit"),
                ("✓ Exported Only", "exported"),
                ("All Maps & Stages", "all"),
            ]

        if cat_key == "vfx":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "vfx", roots)
                sub = str(e.get("sub_category") or "misc_fx").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                rows_out.append(row)
            return rows_out, [
                ("All VFX & Particles", "all"),
                ("Effect Prefabs", "prefab"),
                ("VFX Graphs", "vfx_graph"),
                ("Map Effects", "map_fx"),
                ("Dialog Effects", "dialog_fx"),
                ("Common Assets", "common_fx"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "media2d":
            buckets = {}
            for e in ents:
                row = _entry_to_row(e, "media2d", roots)
                sub = str(e.get("sub_category") or "sprite_pack").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                buckets.setdefault(sub, []).append(row)
            folders = _build_folder_rows(
                "media2d",
                buckets,
                _MEDIA2D_ORDER,
                unit_label="pack(s)",
                extra_desc="Grouped UI sprite packs, operator portraits, factory blueprint icons, world maps, and screen prefabs.",
            )
            return folders, [
                ("All UI & Sprites", "all"),
                *[(lbl, k) for k, lbl in _MEDIA2D_ORDER],
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "audio":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "audio", roots)
                sub = str(e.get("sub_category") or "core").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                rows_out.append(row)
            return rows_out, [
                ("All Audio Packages", "all"),
                ("Voice Packs (EN/CN/JP/KR)", "voice"),
                ("Core SoundBanks & Streams", "core"),
                ("Init Audio", "init"),
                ("Hotfix Audio", "hotfix"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "story":
            buckets = {}
            for e in ents:
                row = _entry_to_row(e, "story", roots)
                sub = str(e.get("sub_category") or "dialog").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                buckets.setdefault(sub, []).append(row)
            folders = _build_folder_rows(
                "story",
                buckets,
                _STORY_ORDER,
                unit_label="entry(s)",
                extra_desc="Level sequences, cutscene transitions, and dialog timeline chapters.",
            )
            return folders, [
                ("All Story & Cutscenes", "all"),
                *[(lbl, k) for k, lbl in _STORY_ORDER],
            ]

        if cat_key == "tables":
            buckets = {}
            for e in ents:
                row = _entry_to_row(e, "tables", roots)
                sub = str(e.get("sub_category") or "config").lower()
                row["kind_key"] = sub
                row["sub_kinds"] = {sub}
                buckets.setdefault(sub, []).append(row)
            folders = _build_folder_rows(
                "tables",
                buckets,
                _TABLE_ORDER,
                unit_label="table(s)",
                extra_desc="SparkBuffer (<code>42A8FCA6</code>) tables grouped by Endfield game domain. Decoded directly to JSON by <code>opengacha-rs</code>.",
            )
            return folders, [
                ("All Game Data Tables", "all"),
                *[(lbl, k) for k, lbl in _TABLE_ORDER],
            ]

        rows = [_entry_to_row(e, cat_key, roots) for e in ents]
        return rows, [("All Items", "all"), ("✓ Exported Only", "exported")]

    def _resolve_item_visual(row: dict, portrait_catalog) -> dict:
        _ = portrait_catalog
        ck = str(row.get("cat") or "tables")
        if row.get("is_folder"):
            return {
                "url": "",
                "accent": _CAT_ACCENTS.get(ck, "#8f8f99"),
                "icon_kind": _CAT_ICON_KINDS.get(ck, "default"),
                "rank": "",
                "rank_color": "#8f8f99",
                "element": "",
                "element_color": "#8f8f99",
                "specialty": "",
                "base_stats": {},
            }
        e = row.get("entry") or {}
        ic = str(e.get("icon_bundle") or "")
        ic_name = str(e.get("icon_name") or "")
        url = f"ef_icon://{row.get('id')}|{ic}|{ic_name}" if ic else ""
        rarity = e.get("rarity")
        r_int = int(rarity) if isinstance(rarity, (int, float)) else 0
        el = str(e.get("element") or "")
        el_col = str(e.get("element_color") or "#8f8f99")
        accent = el_col if (ck == "characters" and el_col.startswith("#")) else _CAT_ACCENTS.get(ck, "#8f8f99")
        if ck == "monsters":
            accent = _ENEMY_TIER_COLORS.get(str(e.get("sub_category") or "common").lower(), accent)
        specialty = (
            str(e.get("profession") or "")
            if ck == "characters"
            else str(e.get("weapon_type") or "")
            if ck == "weapons"
            else str(e.get("region") or "")
        )
        return {
            "url": url,
            "accent": accent,
            "icon_kind": _CAT_ICON_KINDS.get(ck, "default"),
            "rank": f"{r_int}★" if r_int else "",
            "rank_color": _RARITY_COLORS.get(r_int, "#8f8f99"),
            "element": el,
            "element_color": el_col,
            "specialty": specialty,
            "base_stats": {},
        }

    def _find_exported_target(row: dict, search_roots: list[Path] | None = None) -> tuple[Path | None, Path | None]:
        e = row.get("entry")
        if not isinstance(e, dict):
            return None, None
        for gr in (search_roots or [_export_dir()]):
            glb = _entry_expected_glb(gr, e)
            if glb.is_file() and glb.stat().st_size > 0:
                return glb, glb.parent
            od = _entry_out_dir(gr, e)
            if od.is_dir() and any(od.iterdir()):
                return None, od
        return None, None

    def _describe_selected_item(row: dict, _win) -> dict:
        ck = str(row.get("cat") or "tables")
        if row.get("is_folder"):
            ch_rows = list(row.get("children") or ())
            exp_n = sum(1 for c in ch_rows if c.get("exported"))
            ready_n = sum(1 for c in ch_rows if (c.get("entry") or {}).get("has_mesh"))
            cur_n = sum(1 for c in ch_rows if c.get("curated", True))
            fname = str(row.get("name") or "Group")
            desc_note = str(row.get("folder_desc") or f"Expand <b>{html.escape(fname)}</b> on the left to inspect and queue assets.")
            return {
                "title": fname,
                "subtitle": f"{ck.upper()} FOLDER  •  {len(ch_rows)} items",
                "badges": [
                    (ck.upper(), "#1c1c20", _CAT_ACCENTS.get(ck, "#8f8f99")),
                    (f"{len(ch_rows)} ITEMS", "#141c2b", "#38bdf8"),
                ],
                "stats": [
                    ("Items", f"{len(ch_rows)}"),
                    ("Curated" if ck == "maps" else "3D Ready", f"{cur_n if ck == 'maps' else ready_n}"),
                    ("Exported", f"{exp_n}"),
                    ("Group", str(row.get("kind_key") or ck).replace("_", " ").title()),
                ],
                "html": f"<div style='color:#c9c9d2;font-size:12px;'><p style='margin:0;'>{desc_note}</p></div>",
                "can_export": False,
                "can_3d": False,
                "can_secondary": False,
                "can_inspect": False,
                "show_shaders": False,
                "show_bnk": False,
            }

        e = row.get("entry") or {}
        bundles = list(e.get("bundles") or ())
        anims = list(e.get("anim_bundles") or ())
        has_mesh = bool(e.get("has_mesh")) and ck in _3D_CATS
        present = bool(e.get("present"))
        badges: list[tuple[str, str, str]] = []
        r_num = e.get("rarity")
        if r_num:
            badges.append((f"{r_num}★", "#231b0b", _RARITY_COLORS.get(int(r_num), "#f59e0b")))
        if e.get("element"):
            badges.append((str(e["element"]), "#1c1c20", str(e.get("element_color") or "#38bdf8")))
        if e.get("profession"):
            badges.append((str(e["profession"]), "#1c1c20", "#c9c9d2"))
        if e.get("weapon_type"):
            badges.append((str(e["weapon_type"]), "#1e1a28", "#a855f7"))
        if ck == "monsters":
            tk = str(e.get("sub_category") or "common").lower()
            badges.append((str(e.get("region") or tk.title()).upper(), "#1c1c20", _ENEMY_TIER_COLORS.get(tk, "#ef4444")))
        elif ck in ("factory", "interactives", "props", "maps", "media2d", "story", "tables") and e.get("region"):
            badges.append((str(e["region"]).upper(), "#1c1c20", _CAT_ACCENTS.get(ck, "#8f8f99")))
        elif not badges:
            badges.append((ck.upper(), "#1c1c20", _CAT_ACCENTS.get(ck, "#8f8f99")))
        if row.get("exported"):
            badges.append(("EXPORTED", "#0f2419", "#86efac"))
        elif not present:
            badges.append(("NOT PULLED", "#2b1414", "#f87171"))

        if ck == "characters":
            stats = [
                ("Element", str(e.get("element") or "—")),
                ("Class", str(e.get("profession") or "—")),
                ("Weapon", str(e.get("weapon_type") or "—")),
                ("Bundles", f"{len(bundles)} / {len(anims)} anim"),
            ]
        elif ck == "weapons":
            stats = [
                ("Type", str(e.get("weapon_type") or "—")),
                ("Rarity", f"{r_num}★" if r_num else "Prop"),
                ("Bundles", f"{len(bundles)}"),
                ("Size", _fmt_bytes(int(e.get("size_bytes") or 0))),
            ]
        elif ck == "monsters":
            stats = [
                ("Tier", str(e.get("region") or "Common")),
                ("Bundles", f"{len(bundles)}"),
                ("Anim Bundles", f"{len(anims)}"),
                ("Size", _fmt_bytes(int(e.get("size_bytes") or 0))),
            ]
        elif ck in ("factory", "interactives", "maps"):
            stats = [
                ("Group", str(e.get("region") or ck.title())),
                ("Bundles", f"{len(bundles)}"),
                ("Assets", f"{int(e.get('asset_count') or 0):,}"),
                ("Size", _fmt_bytes(int(e.get("size_bytes") or 0))),
            ]
        else:
            stats = [
                ("Category", ck.title()),
                ("Group", str(e.get("region") or "—")),
                ("Assets", f"{int(e.get('asset_count') or 0):,}"),
                ("Size", _fmt_bytes(int(e.get("size_bytes") or 0))),
            ]

        meta_lines: list[str] = [
            f"<p style='margin:0 0 4px 0;'><b>ID:</b> <span style='font-family:monospace;'>{html.escape(str(e.get('id') or ''))}</span></p>",
        ]
        if e.get("department"):
            meta_lines.append(f"<p style='margin:0 0 4px 0;'><b>Faction:</b> {html.escape(str(e['department']))}</p>")
        if ck == "characters" and e.get("sub_category"):
            meta_lines.append(f"<p style='margin:0 0 4px 0;'><b>Default Weapon:</b> <code>{html.escape(str(e['sub_category']))}</code></p>")
        if e.get("region"):
            meta_lines.append(f"<p style='margin:0 0 4px 0;'><b>Region / Group:</b> {html.escape(str(e['region']))}</p>")
        if bundles:
            b_prev = ", ".join(html.escape(b) for b in bundles[:3])
            if len(bundles) > 3:
                b_prev += f" (+{len(bundles) - 3} more)"
            meta_lines.append(f"<p style='margin:0 0 4px 0;'><b>Containers:</b> <span style='color:#a1a1aa;'>{b_prev}</span></p>")
        meta_lines.append("<p style='margin:0 0 6px 0;'><b>Engine:</b> 100% Native Rust (<code>opengacha-rs</code>)</p>")
        sample_html = "<br>".join(html.escape(str(p)) for p in (e.get("sample_paths") or ())[:4])
        if sample_html:
            meta_lines.append(f"<p style='margin:0;color:#8f8f99;'>{sample_html}</p>")

        return {
            "title": str(row.get("name") or ""),
            "subtitle": str(e.get("subtitle") or e.get("id") or ""),
            "badges": badges[:4],
            "stats": stats,
            "html": f"<div style='color:#c9c9d2;font-size:12px;'>{''.join(meta_lines)}</div>",
            "can_export": present and (bool(bundles) or bool(e.get("pck_path")) or bool(e.get("table_name"))),
            "can_3d": has_mesh and present,
            "can_secondary": bool(anims) and present,
            "can_inspect": present,
            "primary_label": "QUEUE EXPORT",
            "secondary_label": "Animations Only",
            "show_shaders": False,
            "show_bnk": ck == "audio",
        }

    def _make_primary_task(row: dict, out_dir: Path, *, export_shaders: bool, toon_blend: bool, extract_bnk: bool, title_prefix: str = "Export"):
        _ = (export_shaders, toon_blend, extract_bnk)
        e = row.get("entry") or {}
        ck = str(row.get("cat") or "tables")
        name = str(row.get("name") or "asset")
        groot = _active_root() or Path(".")
        dest = _entry_out_dir(out_dir, e)
        if ck == "audio":
            pck_p = str(e.get("pck_path") or "")
            return (
                f"Unpack Audio: {name}",
                lambda cb: _run_rs(["endfield-audio", "--root", str(groot), "--filter", Path(pck_p).stem, "--out", str(dest), "--wav"], log_cb=cb)[0],
            )
        if ck == "tables":
            tbl = str(e.get("table_name") or e.get("id") or "")
            return (
                f"Decode Table: {name}",
                lambda cb: _run_rs(["endfield-table", "--root", str(groot), "--filter", tbl, "--out", str(dest)], log_cb=cb)[0],
            )
        bundles = list(e.get("bundles") or ())
        anims = list(e.get("anim_bundles") or ())
        if ck in _3D_CATS and e.get("has_mesh") and bundles:
            glb_out = _entry_expected_glb(out_dir, e)
            args = [
                "endfield-export", "--root", str(groot),
                "--bundles", ",".join(bundles),
                "--deps", "--textures", "--glb",
                "--out", str(dest), "--scene-out", str(glb_out),
            ]
            if anims:
                args.extend(["--anim-bundles", ",".join(anims)])
            return (f"{title_prefix}: {name}", lambda cb, a=args: _run_rs(a, log_cb=cb)[0])
        args = ["endfield-export", "--root", str(groot), "--bundles", ",".join(bundles), "--textures", "--out", str(dest)]
        return (f"{title_prefix}: {name}", lambda cb, a=args: _run_rs(a, log_cb=cb)[0])

    def _make_secondary_task(row: dict, out_dir: Path):
        e = row.get("entry") or {}
        anims = list(e.get("anim_bundles") or ())
        if not anims:
            return None
        groot = _active_root() or Path(".")
        dest = _entry_out_dir(out_dir, e)
        args = ["endfield-export", "--root", str(groot), "--anim-bundles", ",".join(anims), "--deps", "--animations-only", "--out", str(dest)]
        return (f"Export Animations: {row.get('name', 'asset')}", lambda cb, a=args: _run_rs(a, log_cb=cb)[0])

    def _open_sources(parent) -> Path | None:
        updated = _open_endfield_settings_dialog(state["settings"], parent=parent)
        if updated is None:
            return None
        state["settings"] = updated
        save_endfield_settings(updated)
        return _active_root()

    def _collect_version(root: Path | None) -> dict:
        doc = state.get("doc") or {}
        n_ent = len(doc.get("entries") or ())
        schema = str(doc.get("schema") or "v1")
        return {
            "pill": f"ENDFIELD (RUST) • {n_ent:,} indexed",
            "tooltip": (
                f"Arknights: Endfield (100% Pure Rust • {schema})\n"
                f"Root: {root}\n"
                f"Bundles: {doc.get('bundle_count', 0):,}\n"
                f"Settings: {ENDFIELD_SETTINGS_PATH}"
            ),
        }

    def _toggle_fav(cat: str, rid: str) -> bool:
        fk = f"{cat}:{rid}"
        favs = _load_favorites()
        if fk in favs:
            favs.remove(fk)
            _save_favorites(favs)
            return False
        favs.add(fk)
        _save_favorites(favs)
        return True

    def _batch_categories() -> list[tuple[str, str, list[dict]]]:
        roots = [_export_dir()]
        out = []
        for ck, lbl in (
            ("characters", "Characters"),
            ("monsters", "Enemies & Bosses"),
            ("weapons", "Weapons & Gear"),
            ("factory", "AIC Factory & Grid"),
            ("interactives", "World Mechanisms"),
            ("maps", "Maps & Stages"),
            ("audio", "Audio & Voices"),
        ):
            ents = state["by_cat"].get(ck, ())
            if ents:
                out.append((ck, lbl, [_entry_to_row(e, ck, roots) for e in ents]))
        return out

    def _quick_jump_entries() -> list[dict]:
        out = []
        for ck, ents in state["by_cat"].items():
            for e in ents[:400]:
                disp = str(e.get("name") or e.get("id") or "")
                eid = str(e.get("id") or "")
                extra = f"{e.get('element', '')} {e.get('profession', '')} {e.get('region', '')}"
                out.append({
                    "cat": ck,
                    "cat_label": ck.title(),
                    "id": eid,
                    "name": disp,
                    "hay": f"{disp} {eid} {extra}".lower(),
                })
        return out

    return StudioGameBackend(
        game_id="endfield",
        display_name="Arknights: Endfield",
        window_title="OpenGacha — Arknights: Endfield Studio (Pure Rust)",
        rust_game_id="endfield",
        container_exts=(".blc", ".chk", ".ab", ".pck"),
        get_game_root=_active_root,
        resolve_files_root=resolve_endfield_files_root,
        get_default_export_dir=_export_dir,
        set_default_export_dir=_set_export_dir,
        get_export_search_roots=lambda: [_export_dir()],
        get_favorites=_load_favorites,
        toggle_favorite=_toggle_fav,
        open_sources_dialog=_open_sources,
        rebuild_asset_map_dialog=lambda parent: _open_endfield_catalog_dialog(_active_root(), parent=parent),
        collect_version_info=_collect_version,
        reload_indexes=_reload_doc,
        create_portrait_store=lambda root: _make_portrait_store(root, lambda: state.get("doc")),
        get_category_entries=_get_category_entries,
        load_category_items=_load_category_items,
        resolve_item_visual=_resolve_item_visual,
        describe_selected_item=_describe_selected_item,
        find_exported_target=_find_exported_target,
        make_primary_task=_make_primary_task,
        make_secondary_task=_make_secondary_task,
        secondary_button_label="Animations Only",
        can_view_in_3d=lambda r: str(r.get("cat") or "") in _3D_CATS and bool((r.get("entry") or {}).get("has_mesh")),
        get_batch_categories=_batch_categories,
        get_quick_jump_entries=_quick_jump_entries,
        supports_audio_map=False,
        supports_patch_diff=False,
        supports_textmap=False,
        supports_vfx_extract=False,
        supports_blender_toon=False,
    )


def _make_portrait_store(root: Path | None, catalog_provider: Callable[[], dict | None]) -> EndfieldPortraitStore:
    store = EndfieldPortraitStore(catalog_provider)
    store.set_game_root(root)
    return store


def build_endfield_window(initial_root: Path | None = None, *, return_to_launcher_cb=None):
    """Build (without showing) the cloned `BlkExplorerWindow` configured for Arknights: Endfield."""
    return build_studio_window(
        make_endfield_backend(initial_root=initial_root),
        return_to_launcher_cb=return_to_launcher_cb,
    )


def open_endfield_explorer(app, initial_root: Path | None = None, *, return_to_launcher_cb=None):
    """Build, show, and return the cloned `BlkExplorerWindow` configured for Arknights: Endfield."""
    return open_studio_window(
        app,
        make_endfield_backend(initial_root=initial_root),
        return_to_launcher_cb=return_to_launcher_cb,
    )
