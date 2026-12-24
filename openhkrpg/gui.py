"""Honkai: Star Rail Studio adapter wired into the shared `opengacha.studio_template` UI framework."""
from __future__ import annotations

from pathlib import Path

from opengacha.studio_template import StudioGameBackend, build_studio_window, open_studio_window
from . import cdn as hsr_cdn, exporters as hsr_exp, icons as hsr_icons, indexer as hsr_idx, settings as hsr_cfg

HSR_EXTS = {".asb", ".block", ".blk", ".unity3d", ".bundle", ".pck", ".bnk"}
_FAVS_PATH = hsr_idx.HSR_CACHE_DIR / "hsr_favorites.json"

_CAT_ACCENTS = {
    "characters": "#f5d800",
    "monsters": "#ef4444",
    "npcs": "#38bdf8",
    "weapons": "#f59e0b",
    "props": "#a78bfa",
    "stages": "#22c55e",
    "effects": "#f97316",
    "story": "#ec4899",
    "ui": "#14b8a6",
    "audio": "#eab308",
    "other": "#8f8f99",
}

_CAT_ICON_KINDS = {
    "characters": "characters",
    "monsters": "monsters",
    "npcs": "npcs",
    "weapons": "weapons",
    "props": "props",
    "stages": "maps",
    "effects": "vfx",
    "story": "textmap",
    "ui": "media2d",
    "audio": "audio",
    "other": "default",
}

_MAP_CAT_TO_KEY = {
    "Characters": "characters",
    "Monsters": "monsters",
    "NPCs": "npcs",
    "Weapons": "weapons",
    "Props": "props",
    "Stages": "stages",
    "Effects": "effects",
    "Story": "story",
    "UI": "ui",
    "Audio": "audio",
    "Other": "other",
}

_3D_CATS = {"characters", "monsters", "npcs", "weapons", "props", "stages"}

_PORTRAIT_UI_FOLDERS = {
    "avatarroundicon", "avatariconteam", "avataricon", "avatarshopicon",
    "monsterfigure", "mostericon", "monsterroundicon", "monstermiddleicon",
    "itemicon", "skillicons", "bufficon", "tabicon", "mission", "emoji",
}
_ART_UI_FOLDERS = {
    "drawcardpic", "pictalkcg", "quest", "tutorialpic", "mappics",
    "itemfigures", "chronicle", "trialrole", "tarotbook", "travelbrochure",
    "collaboration",
}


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
    btn_detect = QPushButton("Auto-Detect")

    def _auto_detect_local():
        hits = hsr_cfg.scan_existing_hsr_installs()
        if hits:
            local_edit.setText(str(hits[0]))
            cdn_status.setText(f"Detected HSR install: {hits[0]}")
        else:
            cdn_status.setText("No local Honkai: Star Rail install detected.")

    btn_detect.clicked.connect(_auto_detect_local)
    lr = QHBoxLayout()
    lr.addWidget(local_edit, 1)
    lr.addWidget(btn_detect)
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


def _open_hsr_asset_map_dialog(game_root: Path | None, parent=None) -> bool:
    """Modal progress dialog rebuilding the clean Honkai: Star Rail asset map via `opengacha-rs`."""
    from PySide6.QtCore import Qt, QThread, Signal
    from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout
    from opengacha.theme import build_endfield_kit

    if game_root is None or not Path(game_root).is_dir():
        return False
    EndfieldActionButton = build_endfield_kit()["EndfieldActionButton"]

    class _HsrMapThread(QThread):
        prog = Signal(int, str)
        log_ln = Signal(str)
        done = Signal(bool, str)

        def __init__(self, root: Path):
            super().__init__(None)
            self._root = root

        def run(self):
            try:
                doc = hsr_idx.build_hsr_asset_map(
                    self._root,
                    log_cb=lambda m: self.log_ln.emit(str(m)),
                    progress_cb=lambda p, m: self.prog.emit(int(p), str(m)),
                )
                hsr_icons.invalidate_icon_index_cache()
                self.done.emit(True, f"Indexed {len(doc.get('entries') or ()):,} entries.")
            except Exception as exc:
                self.done.emit(False, str(exc))

    dlg = QDialog(parent)
    dlg.setWindowTitle("Rebuild Honkai: Star Rail Asset Map")
    dlg.resize(620, 380)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)
    lbl = QLabel(f"Source: {game_root}")
    lbl.setStyleSheet("color:#c9c9d2; font-size:11px;")
    lay.addWidget(lbl)
    pbar = QProgressBar()
    pbar.setRange(0, 100)
    lay.addWidget(pbar)
    log_box = QPlainTextEdit()
    log_box.setReadOnly(True)
    lay.addWidget(log_box, 1)
    btns = QHBoxLayout()
    btns.addStretch()
    btn_close = QPushButton("Close")
    btn_close.clicked.connect(dlg.reject)
    btn_start = EndfieldActionButton("START INDEX", variant="primary", chamfer=8)
    btns.addWidget(btn_close)
    btns.addWidget(btn_start)
    lay.addLayout(btns)

    result = {"ok": False}
    threads: list[QThread] = []

    def _start():
        if any(t.isRunning() for t in threads):
            return
        btn_start.setEnabled(False)
        btn_close.setEnabled(False)
        log_box.clear()
        t = _HsrMapThread(Path(game_root))
        threads.append(t)
        t.prog.connect(lambda p, m: (pbar.setValue(p), lbl.setText(m)), Qt.QueuedConnection)
        t.log_ln.connect(log_box.appendPlainText, Qt.QueuedConnection)

        def _on_done(ok: bool, msg: str):
            result["ok"] = ok
            lbl.setText(msg)
            log_box.appendPlainText(msg)
            btn_start.setEnabled(True)
            btn_close.setEnabled(True)
            if ok:
                dlg.accept()

        t.done.connect(_on_done, Qt.QueuedConnection)
        t.finished.connect(lambda th=t: (threads.remove(th) if th in threads else None, th.deleteLater()), Qt.QueuedConnection)
        t.start()

    btn_start.clicked.connect(_start)
    dlg.exec()
    for t in list(threads):
        if t.isRunning():
            t.wait(3000)
    return bool(result["ok"])


def _load_hsr_favorites() -> set[str]:
    import json

    try:
        if _FAVS_PATH.is_file():
            raw = json.loads(_FAVS_PATH.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, list):
                return {str(x) for x in raw}
    except Exception:
        pass
    return set()


def _save_hsr_favorites(favs: set[str]) -> None:
    import json

    _FAVS_PATH.parent.mkdir(parents=True, exist_ok=True)
    _FAVS_PATH.write_text(json.dumps(sorted(favs), indent=2), encoding="utf-8")


def _fmt_bytes(n: int) -> str:
    if n <= 0:
        return "—"
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024.0 or unit == "GB":
            return f"{v:.1f} {unit}" if unit != "B" else f"{int(v)} B"
        v /= 1024.0
    return f"{v:.1f} GB"


def make_hsr_backend(initial_root: Path | None = None) -> StudioGameBackend:
    """Create the `StudioGameBackend` cloning ZZZ's real `BlkExplorerWindow` for Honkai: Star Rail."""
    state: dict = {
        "settings": hsr_cfg.load_hsr_settings(),
        "doc": None,
        "by_cat": {},
    }
    if initial_root is not None:
        cand = Path(initial_root)
        if cand.is_dir() and not state["settings"].get("game_root"):
            state["settings"]["game_root"] = str(cand)
    elif not state["settings"].get("game_root"):
        detected = hsr_cfg.auto_detect_hsr_game_root()
        if detected is not None:
            state["settings"]["game_root"] = str(detected)

    def _active_root() -> Path | None:
        return hsr_cfg.get_hsr_active_source_root(state["settings"])

    def _export_dir() -> Path:
        return hsr_cfg.get_hsr_export_dir(state["settings"])

    def _set_export_dir(p: Path) -> Path:
        state["settings"]["export_dir"] = str(p)
        hsr_cfg.save_hsr_settings(state["settings"])
        return Path(p)

    def _reload_doc():
        doc = hsr_idx.load_hsr_asset_map()
        state["doc"] = doc
        by_cat: dict[str, list[dict]] = {}
        if doc and isinstance(doc.get("entries"), list):
            for e in doc["entries"]:
                ck = _MAP_CAT_TO_KEY.get(str(e.get("category") or "Other"), "other")
                by_cat.setdefault(ck, []).append(e)
        state["by_cat"] = by_cat
        hsr_icons.invalidate_icon_index_cache()

    _reload_doc()

    def _entry_to_row(e: dict, ck: str, roots: list[Path]) -> dict:
        disp = str(e.get("display") or e.get("key") or "asset")
        key = str(e.get("key") or disp)
        blocks = list(e.get("blocks") or [])
        types = dict(e.get("types") or {})
        cnt = int(e.get("count") or 0)
        is_audio = ck == "audio"
        sample_p = str(e.get("sample_path") or "")
        exp_root = roots[0] if roots else _export_dir()
        glb_p = hsr_exp.entry_expected_glb(exp_root, e) if ck in _3D_CATS else None
        is_exp = bool(glb_p and glb_p.is_file() and glb_p.stat().st_size > 0) if ck in _3D_CATS else hsr_exp.is_entry_exported(exp_root, e)
        n_anim = int(types.get("AnimationClip") or 0)
        if is_audio:
            status = f"{_fmt_bytes(int(e.get('size') or 0))}"
        elif is_exp:
            status = f"{len(blocks)} blk • Exported"
        else:
            status = f"{len(blocks)} blk • {cnt} assets"
        row = {
            "cat": ck,
            "id": key,
            "name": disp,
            "status": status,
            "blocks": blocks,
            "entry": e,
            "key": key,
            "exported": is_exp,
            "anim_count": n_anim,
            "kind_key": "audio_pck" if is_audio else ck,
            "search_extra": f"{disp} {key} {sample_p}".lower(),
        }
        if is_audio and sample_p:
            row["path"] = sample_p
            row["subkind"] = "pck"
        return row

    def _get_category_entries() -> list[tuple[str | None, str]]:
        bc = state["by_cat"]
        char_fams = {
            e.get("key", "").split("/")[4]
            for e in bc.get("characters", ())
            if len(str(e.get("key") or "").split("/")) >= 5
        }
        n_chars = len(char_fams) or len(bc.get("characters", ()))
        stage_ents = bc.get("stages", ())
        stage_curated = sum(1 for e in stage_ents if e.get("curated", True))
        stage_count = stage_curated if stage_curated > 0 else len(stage_ents)
        return [
            (None, "3D MODELS"),
            ("characters", f"Characters ({n_chars})"),
            ("monsters", f"Enemies & Bosses ({len(bc.get('monsters', ()))})"),
            ("npcs", f"NPCs ({len(bc.get('npcs', ()))})"),
            ("weapons", f"Light Cones & Weapons ({len(bc.get('weapons', ()))})"),
            ("props", f"Props & World Objects ({len(bc.get('props', ()))})"),
            (None, "WORLDS & EFFECTS"),
            ("stages", f"Maps & Stages ({stage_count})"),
            ("effects", f"VFX & Particles ({len(bc.get('effects', ()))})"),
            (None, "2D & AUDIO"),
            ("ui", f"UI & Sprites ({len(bc.get('ui', ()))})"),
            ("audio", f"Audio & Voices ({len(bc.get('audio', ()))})"),
            (None, "TEXT & DATA"),
            ("story", f"Story & Cutscenes ({len(bc.get('story', ()))})"),
            ("other", f"Fonts, Shaders & Data ({len(bc.get('other', ()))})"),
        ]

    def _load_category_items(cat_key: str) -> tuple[list[dict], list[tuple[str, str]]]:
        ents = state["by_cat"].get(cat_key, ())
        roots = [_export_dir()]

        if cat_key == "characters":
            families: dict[str, list[dict]] = {}
            for e in ents:
                pts = str(e.get("key") or "").lower().split("/")
                cid = pts[4] if len(pts) >= 5 else str(e.get("key") or "")
                families.setdefault(cid, []).append(_entry_to_row(e, "characters", roots))
            rows_out: list[dict] = []
            for cid, members in sorted(families.items(), key=lambda kv: kv[1][0]["name"].lower()):
                members.sort(key=lambda r: r["key"])
                primary = dict(members[0])
                if len(members) > 1:
                    primary["children"] = members[1:]
                    primary["status"] = f"{primary['status']} • +{len(members) - 1} skin(s)"
                    primary["sub_kinds"] = {"multi"} | ({"animated"} if any(int(m.get("anim_count") or 0) > 0 for m in members) else set())
                rows_out.append(primary)
            filters = [
                ("Playable Characters (default)", "all"),
                ("Has Skins / Alt Forms", "multi"),
                ("Has Animations", "animated"),
                ("✓ Exported Only", "exported"),
            ]
            return rows_out, filters

        if cat_key == "monsters":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "monsters", roots)
                tok = row["key"].lower().rsplit("/", 1)[-1]
                if any(t in tok for t in ("boss", "cocolia", "phantylia", "sunday", "feixiao", "svarog", "doomsday", "weekly")):
                    kk, lbl = "boss", "Boss"
                elif any(t in tok for t in ("elite", "automaton", "guardian", "shadow", "sanctus", "aurumaton")):
                    kk, lbl = "elite", "Elite"
                else:
                    kk, lbl = "enemy", "Enemy"
                row["kind_key"] = kk
                row["status"] = f"{lbl} • {row['status']}"
                rows_out.append(row)
            return rows_out, [
                ("All Enemies & Bosses", "all"),
                ("Bosses", "boss"),
                ("Elites", "elite"),
                ("Regular Enemies", "enemy"),
                ("Has Animations", "animated"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "npcs":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "npcs", roots)
                pts = row["key"].lower().split("/")
                sub = pts[4] if len(pts) >= 5 else ""
                if sub == "full":
                    kk, lbl, sk = "named", "Story NPC", {"named", "named_world"}
                elif sub == "normal":
                    kk, lbl, sk = "crowd", "World NPC", {"crowd", "named_world"}
                elif sub == "special":
                    kk, lbl, sk = "special", "Special NPC", {"special"}
                elif sub == "possession":
                    kk, lbl, sk = "possession", "Possession", {"possession"}
                else:
                    kk, lbl, sk = "common", "Common", {"common"}
                if int(row.get("anim_count") or 0) > 0:
                    sk.add("animated")
                row["kind_key"] = kk
                row["sub_kinds"] = sk
                row["status"] = f"{lbl} • {row['status']}"
                rows_out.append(row)
            return rows_out, [
                ("Named & World NPCs (default)", "named_world"),
                ("All NPCs", "all"),
                ("Story & Named NPCs", "named"),
                ("World / Crowd NPCs", "crowd"),
                ("Special / Creature NPCs", "special"),
                ("Handheld & Possessions", "possession"),
                ("Has Animations", "animated"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "weapons":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "weapons", roots)
                kl = row["key"].lower()
                if "relic" in kl:
                    kk = "relic"
                elif "/characters/weapon/" in kl:
                    kk = "weapon3d"
                else:
                    kk = "lightcone"
                row["kind_key"] = kk
                rows_out.append(row)
            return rows_out, [
                ("All Light Cones & Weapons", "all"),
                ("Light Cone Art & Icons", "lightcone"),
                ("Relics & Ornaments", "relic"),
                ("3D Weapons", "weapon3d"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "props":
            _prop_labels = {
                "interactive": "Interactive Props",
                "activity": "Activity Props",
                "story_prop": "Cutscene & Story Props",
                "chap00": "Herta Space Station Props",
                "chap01": "Jarilo-VI Props",
                "chap02": "The Xianzhou Luofu Props",
                "chap03": "Penacony Props",
                "chap04": "Amphoreus Props",
                "chap05": "Planarcadia Props",
                "shared": "Shared & Rogue Props",
            }
            buckets: dict[str, dict] = {}
            for e in ents:
                row = _entry_to_row(e, "props", roots)
                kl = row["key"].lower()
                if "/activityprop/" in kl:
                    gid, kk = "activity", "activity"
                elif "/cutsceneprop/" in kl or "/storyprop/" in kl:
                    gid, kk = "story_prop", "story_prop"
                elif "/interactiveprop/" in kl:
                    gid, kk = "interactive", "interactive"
                else:
                    kk = "world_prop"
                    gid = next((c for c in ("chap00", "chap01", "chap02", "chap03", "chap04", "chap05") if f"/{c}/" in kl), "shared")
                row["kind_key"] = kk
                bkt = buckets.setdefault(gid, {"label": _prop_labels.get(gid, gid), "children": [], "sub_kinds": set()})
                bkt["children"].append(row)
                bkt["sub_kinds"].add(kk)
            folder_rows = [
                {
                    "cat": "props",
                    "is_folder": True,
                    "id": f"props:{gid}",
                    "name": bkt["label"],
                    "status": f"{len(bkt['children'])} item(s)",
                    "blocks": [],
                    "children": bkt["children"],
                    "kind_key": next(iter(bkt["sub_kinds"])),
                    "sub_kinds": bkt["sub_kinds"],
                    "exported": any(c.get("exported") for c in bkt["children"]),
                    "search_extra": bkt["label"].lower(),
                }
                for gid, bkt in sorted(buckets.items(), key=lambda kv: kv[1]["label"].lower())
            ]
            return folder_rows, [
                ("All Props & Objects", "all"),
                ("Interactive Props", "interactive"),
                ("World Props", "world_prop"),
                ("Activity Props", "activity"),
                ("Cutscene & Story Props", "story_prop"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "effects":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "effects", roots)
                kl = row["key"].lower()
                if "eff_animation" in kl or "/animation" in kl:
                    kk = "anim"
                elif "eff_material" in kl or "eff_texture" in kl:
                    kk = "mat_tex"
                elif "enviroprofile" in kl:
                    kk = "env"
                else:
                    kk = "prefab"
                row["kind_key"] = kk
                rows_out.append(row)
            return rows_out, [
                ("All Effects", "all"),
                ("Prefabs & Models", "prefab"),
                ("Animations", "anim"),
                ("Materials & Textures", "mat_tex"),
                ("Environment Profiles", "env"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "ui":
            sprite_children: list[dict] = []
            prefab_children: list[dict] = []
            for e in ents:
                row = _entry_to_row(e, "ui", roots)
                kl = row["key"].lower()
                folder = kl.rsplit("/", 1)[-1]
                if kl.startswith("assets/asbres/spriteoutput/"):
                    sk = {"sprite_pack"}
                    if folder in _PORTRAIT_UI_FOLDERS:
                        sk.add("portrait")
                    if folder in _ART_UI_FOLDERS:
                        sk.add("art")
                    row["kind_key"] = "sprite_pack"
                    row["sub_kinds"] = sk
                    sprite_children.append(row)
                else:
                    row["kind_key"] = "ui_prefab"
                    row["sub_kinds"] = {"ui_prefab"}
                    prefab_children.append(row)
            folder_rows = []
            if sprite_children:
                sk_all = set().union(*(c["sub_kinds"] for c in sprite_children))
                folder_rows.append({
                    "cat": "ui",
                    "is_folder": True,
                    "id": "group:ui_sprites",
                    "name": "UI Sprite Packs",
                    "status": f"{len(sprite_children)} pack(s)",
                    "blocks": [],
                    "children": sprite_children,
                    "kind_key": "sprite_pack",
                    "sub_kinds": sk_all,
                    "exported": any(c.get("exported") for c in sprite_children),
                    "search_extra": " ".join(c["name"].lower() for c in sprite_children),
                })
            if prefab_children:
                folder_rows.append({
                    "cat": "ui",
                    "is_folder": True,
                    "id": "group:ui_prefabs",
                    "name": "UI Screen Prefabs",
                    "status": f"{len(prefab_children)} pack(s)",
                    "blocks": [],
                    "children": prefab_children,
                    "kind_key": "ui_prefab",
                    "sub_kinds": {"ui_prefab"},
                    "exported": any(c.get("exported") for c in prefab_children),
                    "search_extra": " ".join(c["name"].lower() for c in prefab_children),
                })
            return folder_rows, [
                ("UI Sprites & Prefabs (default)", "all"),
                ("UI Sprite Packs", "sprite_pack"),
                ("UI Screen Prefabs", "ui_prefab"),
                ("Portraits & Icons", "portrait"),
                ("CG, Splash & Story Art", "art"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "audio":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "audio", roots)
                kl = row["key"].lower()
                if "banks" in kl:
                    kk = "banks"
                elif "sfx" in kl or "minimum" in kl:
                    kk = "sfx"
                else:
                    kk = "voice_music"
                row["kind_key"] = kk
                rows_out.append(row)
            return rows_out, [
                ("All Audio Packages", "all"),
                ("SoundBanks (Banks*.pck)", "banks"),
                ("SFX & Streamed Audio", "sfx"),
                ("Voice & Music Packs", "voice_music"),
                ("✓ Exported Only", "exported"),
            ]

        if cat_key == "story":
            buckets: dict[str, list[dict]] = {}
            _story_labels = {
                "mission": "Story Missions",
                "battle": "Battle Performances",
                "cutscene": "Cutscenes & Emotions",
                "other": "Other Story Data",
            }
            for e in ents:
                row = _entry_to_row(e, "story", roots)
                kl = row["key"].lower()
                if "/mission/" in kl:
                    kk = "mission"
                elif "/battleperformance/" in kl:
                    kk = "battle"
                elif any(t in kl for t in ("emotion", "crpcamera", "talk", "pose", "blendshape")):
                    kk = "cutscene"
                else:
                    kk = "other"
                row["kind_key"] = kk
                buckets.setdefault(kk, []).append(row)
            folder_rows = [
                {
                    "cat": "story",
                    "is_folder": True,
                    "id": f"story:{kk}",
                    "name": _story_labels.get(kk, kk.title()),
                    "status": f"{len(ch)} item(s)",
                    "blocks": [],
                    "children": ch,
                    "kind_key": kk,
                    "sub_kinds": {kk},
                    "exported": False,
                    "search_extra": _story_labels.get(kk, kk).lower(),
                }
                for kk, ch in buckets.items()
            ]
            return folder_rows, [
                ("All Story & Cutscenes", "all"),
                ("Story Missions", "mission"),
                ("Battle Performances", "battle"),
                ("Cutscenes & Emotions", "cutscene"),
            ]

        if cat_key == "other":
            rows_out = []
            for e in ents:
                row = _entry_to_row(e, "other", roots)
                types = e.get("types") or {}
                disp = row["name"]
                kl = row["key"].lower()
                if types.get("Shader", 0) > 0 or "shader" in kl:
                    kk, sk = "shader", {"shader", "shader_font"}
                elif types.get("Font", 0) > 0 or "font" in kl:
                    kk, sk = "font", {"font", "shader_font"}
                elif disp.startswith("Anim/Mat •"):
                    kk, sk = "char_data", {"char_data"}
                elif disp.startswith(("Stage Data •", "Level Data")):
                    kk, sk = "stage_data", {"stage_data"}
                elif disp.startswith(("Monster Data •", "NPC Data •")):
                    kk, sk = "npc_monster_data", {"npc_monster_data"}
                else:
                    kk, sk = "misc", {"misc"}
                row["kind_key"] = kk
                row["sub_kinds"] = sk
                rows_out.append(row)
            return rows_out, [
                ("All Technical Data", "all"),
                ("Shaders & Fonts", "shader_font"),
                ("Character Anim/Mat Data", "char_data"),
                ("Stage & Level Data", "stage_data"),
                ("Monster & NPC Data", "npc_monster_data"),
                ("Misc Assets", "misc"),
            ]

        if cat_key == "stages":
            worlds: dict[str, dict] = {}
            for e in ents:
                wid = str(e.get("world_id") or "other")
                wlabel = str(e.get("world_label") or hsr_idx.HSR_WORLD_INFO.get(wid, ("Other Stages", "", 99))[0])
                worder = int(e.get("world_order", hsr_idx.HSR_WORLD_INFO.get(wid, ("", "", 99))[2]))
                bucket = worlds.get(wid)
                if bucket is None:
                    bucket = {"id": wid, "label": wlabel, "order": worder, "children": []}
                    worlds[wid] = bucket
                row = _entry_to_row(e, "stages", roots)
                kind_key = str(e.get("map_kind") or "zone")
                zone_id = str(e.get("zone_id") or "")
                n_meshes = int((e.get("types") or {}).get("Mesh") or 0)
                blocks = list(e.get("blocks") or ())
                row["is_folder"] = False
                row["kind_key"] = kind_key
                row["curated"] = bool(e.get("curated", True))
                row["sub_kinds"] = {kind_key, f"world:{wid}"}
                row["status"] = (
                    f"{hsr_idx.HSR_STAGE_KIND_LABELS.get(kind_key, 'Zone')} • {len(blocks)} blk • {n_meshes:,} mesh"
                    + (" • Exported" if row["exported"] else "")
                )
                row["search_extra"] = f"{row['name']} {wlabel} {zone_id} {kind_key} {row['key']}".lower()
                bucket["children"].append(row)

            folder_rows: list[dict] = []
            world_filters: list[tuple[str, str]] = []
            for wid, bkt in sorted(worlds.items(), key=lambda kv: (kv[1]["order"], kv[1]["label"].lower())):
                ch_rows = bkt["children"]
                cur_n = sum(1 for c in ch_rows if c.get("curated", True))
                tot_mesh = sum(int(((c.get("entry") or {}).get("types") or {}).get("Mesh") or 0) for c in ch_rows)
                shown_n = cur_n if cur_n > 0 else len(ch_rows)
                sub_kinds = {f"world:{wid}"} | {str(c.get("kind_key") or "zone") for c in ch_rows}
                folder_rows.append({
                    "cat": "stages",
                    "is_folder": True,
                    "id": f"world:{wid}",
                    "name": bkt["label"],
                    "status": f"{shown_n} maps • {tot_mesh:,} meshes",
                    "blocks": [],
                    "children": ch_rows,
                    "kind_key": f"world:{wid}",
                    "curated": any(c.get("curated", True) for c in ch_rows),
                    "sub_kinds": sub_kinds,
                    "exported": any(c.get("exported") for c in ch_rows),
                    "search_extra": f"{bkt['label']} {wid}".lower(),
                })
                if bkt["order"] < 90:
                    world_filters.append((bkt["label"], f"world:{wid}"))

            filters: list[tuple[str, str]] = [
                ("Curated Maps (default)", "curated"),
                ("Hubs & Cities", "hub"),
                ("Exploration Zones", "zone"),
                ("Landmarks & Interiors", "landmark"),
                ("Boss & Combat Arenas", "combat"),
                *world_filters,
                ("Shared Architecture Kits", "kit"),
                ("✓ Exported Only", "exported"),
                ("All Stages & Maps", "all"),
            ]
            return folder_rows, filters

        rows = [_entry_to_row(e, cat_key, roots) for e in ents]
        filters = [("All Items", "all"), ("✓ Exported Only", "exported")]
        if cat_key in ("characters", "monsters", "npcs"):
            filters.append(("Has Animations", "animated"))
        return rows, filters

    def _resolve_item_visual(row: dict, portrait_catalog) -> dict:
        ck = str(row.get("cat") or "other")
        out = {
            "url": "",
            "accent": _CAT_ACCENTS.get(ck, "#8f8f99"),
            "icon_kind": _CAT_ICON_KINDS.get(ck, "default"),
            "rank": "",
            "rank_color": "#f59e0b",
            "element": "",
            "element_color": "#8f8f99",
            "specialty": "",
            "base_stats": {},
        }
        if ck == "characters" and portrait_catalog is not None:
            meta = portrait_catalog.lookup_character(str(row.get("key") or row.get("id") or ""))
            if meta:
                out.update(meta)
                out["url"] = meta.get("circle_url") or meta.get("portrait_url") or ""
        return out

    def _find_exported_target(row: dict, search_roots: list[Path] | None = None) -> tuple[Path | None, Path | None]:
        e = row.get("entry")
        if not isinstance(e, dict):
            return None, None
        roots = list(search_roots) if search_roots else [_export_dir()]
        for gr in roots:
            glb = hsr_exp.entry_expected_glb(gr, e)
            if glb.is_file() and glb.stat().st_size > 0:
                return glb, glb.parent
            ed = hsr_exp.entry_export_dir(gr, e)
            if ed.is_dir() and any(ed.iterdir()):
                return None, ed
        return None, None

    def _describe_selected_item(row: dict, _win) -> dict:
        import html as _html

        if row.get("is_folder"):
            ch_rows = list(row.get("children") or ())
            cur_n = sum(1 for c in ch_rows if c.get("curated", True))
            exp_n = sum(1 for c in ch_rows if c.get("exported"))
            tot_mesh = sum(int(((c.get("entry") or {}).get("types") or {}).get("Mesh") or 0) for c in ch_rows)
            wname = str(row.get("name") or "World")
            body_html = (
                "<div style='color:#c9c9d2;font-size:12px;'>"
                f"<p style='margin:0 0 6px 0;'>Expand <b>{_html.escape(wname)}</b> on the left to browse hubs, exploration zones, landmarks, and boss arenas.</p>"
                "<p style='margin:0;color:#8f8f99;'>Shared architecture kits are hidden under <i>Curated Maps (default)</i> and can be toggled in the filter dropdown.</p>"
                "</div>"
            )
            return {
                "title": wname,
                "subtitle": f"WORLD FOLDER  •  {len(ch_rows)} maps",
                "badges": [
                    ("STAGES", "#1c1c20", _CAT_ACCENTS.get("stages", "#22c55e")),
                    (f"{len(ch_rows)} MAPS", "#141c2b", "#38bdf8"),
                ],
                "stats": [
                    ("Maps", f"{len(ch_rows)}"),
                    ("Curated", f"{cur_n}"),
                    ("Total Meshes", f"{tot_mesh:,}"),
                    ("Exported", f"{exp_n}"),
                ],
                "html": body_html,
                "can_export": False,
                "can_3d": False,
                "can_secondary": False,
                "can_inspect": False,
                "show_shaders": False,
                "show_bnk": False,
            }

        e = row.get("entry") or {}
        ck = str(row.get("cat") or "other")
        blocks = list(e.get("blocks") or [])
        types = dict(e.get("types") or {})
        cnt = int(e.get("count") or 0)
        is_exp = bool(row.get("exported"))
        can_3d = ck in _3D_CATS and int(types.get("Mesh") or 0) > 0
        can_anim = ck in ("characters", "monsters", "npcs") and len(blocks) > 0
        if ck == "stages":
            wlabel = str(e.get("world_label") or "World")
            mk = str(e.get("map_kind") or "zone")
            mk_lbl = hsr_idx.HSR_STAGE_KIND_LABELS.get(mk, mk.title())
            badges = [
                (wlabel.split(" — ")[0].split(" (")[0].upper(), "#1c1c20", _CAT_ACCENTS.get("stages", "#22c55e")),
                (mk_lbl.upper(), "#1c1c20", "#c9c9d2"),
            ]
            if is_exp:
                badges.append(("EXPORTED", "#0f2419", "#86efac"))
            if int(types.get("Mesh") or 0) > 0:
                badges.append((f"{types['Mesh']} MESH", "#141c2b", "#38bdf8"))
            stats = [
                ("World", wlabel.split(" — ")[0].split(" (")[0]),
                ("Type", mk_lbl),
                ("Blocks", f"{len(blocks)}"),
                ("Meshes", f"{int(types.get('Mesh') or 0):,}"),
            ]
        else:
            badges = [(ck.upper(), "#1c1c20", _CAT_ACCENTS.get(ck, "#8f8f99"))]
            if is_exp:
                badges.append(("EXPORTED", "#0f2419", "#86efac"))
            if int(types.get("Mesh") or 0) > 0:
                badges.append((f"{types['Mesh']} MESH", "#141c2b", "#38bdf8"))
            if int(types.get("AnimationClip") or 0) > 0:
                badges.append((f"{types['AnimationClip']} ANIM", "#231b0b", "#f5d800"))
            stats = [
                ("Category", ck.title()),
                ("Blocks", f"{len(blocks)}"),
                ("Assets", f"{cnt:,}"),
                ("Status", "Exported" if is_exp else "Ready"),
            ]
        type_rows = "".join(
            f"<tr><td style='color:#8f8f99;padding:2px 8px 2px 0;'>{_html.escape(str(tk))}</td>"
            f"<td style='color:#f2f2ee;font-weight:600;'>{int(tv):,}</td></tr>"
            for tk, tv in sorted(types.items(), key=lambda x: -x[1])[:12]
        )
        blk_preview = ", ".join(_html.escape(str(b)) for b in blocks[:4])
        if len(blocks) > 4:
            blk_preview += f" (+{len(blocks) - 4} more)"
        body_html = (
            f"<div style='color:#c9c9d2;font-size:12px;'>"
            f"<p style='margin:0 0 6px 0;'><b>Key:</b> <span style='font-family:monospace;color:#a1a1aa;'>{_html.escape(str(e.get('key') or ''))}</span></p>"
            f"<p style='margin:0 0 6px 0;'><b>Containers:</b> <span style='color:#8f8f99;'>{blk_preview or 'None'}</span></p>"
            f"{'<table style=\"margin-top:6px;\">' + type_rows + '</table>' if type_rows else ''}"
            f"</div>"
        )
        return {
            "title": str(row.get("name") or ""),
            "subtitle": str(e.get("key") or row.get("id") or ""),
            "badges": badges[:4],
            "stats": stats,
            "html": body_html,
            "can_export": len(blocks) > 0 or bool(row.get("path")),
            "can_3d": can_3d,
            "can_secondary": can_anim,
            "can_inspect": len(blocks) > 0 or bool(row.get("path")),
            "primary_label": "QUEUE EXPORT",
            "secondary_label": "Animations Only",
            "show_shaders": can_3d,
            "show_bnk": ck == "audio",
        }

    def _make_primary_task(row: dict, out_dir: Path, *, export_shaders: bool, toon_blend: bool, extract_bnk: bool, title_prefix: str = "Export"):
        _ = toon_blend
        e = row.get("entry") or {}
        ck = str(row.get("cat") or "other")
        name = str(row.get("name") or "asset")
        if ck == "audio" and row.get("path"):
            pck_p = Path(row["path"])
            return (
                f"Unpack Audio: {name}",
                lambda cb, pp=pck_p, od=out_dir, eb=extract_bnk: hsr_exp.export_hsr_audio_pck(
                    pp, od, decode_wav=True, extract_bnk=eb, log_cb=cb, game_root=_active_root(),
                ),
            )
        if ck in _3D_CATS and int((e.get("types") or {}).get("Mesh") or 0) > 0:
            inc_anim = ck in ("characters", "monsters", "npcs")
            return (
                f"{title_prefix}: {name}",
                lambda cb, ent=e, od=out_dir, sh=export_shaders, ia=inc_anim: hsr_exp.export_hsr_entry_glb(
                    _active_root() or Path("."), od, ent, include_animations=ia, export_shaders=sh, log_cb=cb,
                )[0],
            )
        atype_map = {
            "ui": "Sprite,Texture2D",
            "effects": "Texture2D,Material,Mesh,Shader",
            "story": "TextAsset,Texture2D,AnimationClip",
        }
        atypes = atype_map.get(ck, "Texture2D,Material,Sprite,Mesh,TextAsset")
        return (
            f"{title_prefix}: {name}",
            lambda cb, ent=e, od=out_dir, at=atypes: hsr_exp.export_hsr_entry_assets(
                _active_root() or Path("."), od, ent, asset_types=at, log_cb=cb,
            )[0],
        )

    def _make_secondary_task(row: dict, out_dir: Path):
        e = row.get("entry")
        if not isinstance(e, dict) or str(row.get("cat") or "") not in ("characters", "monsters", "npcs"):
            return None
        name = str(row.get("name") or "asset")
        return (
            f"Export Animations: {name}",
            lambda cb, ent=e, od=out_dir: hsr_exp.export_hsr_entry_animations_only(
                _active_root() or Path("."), od, ent, log_cb=cb,
            )[0],
        )

    def _open_sources(parent) -> Path | None:
        updated = _open_hsr_settings_dialog(state["settings"], parent=parent)
        if updated is None:
            return None
        state["settings"] = updated
        hsr_cfg.save_hsr_settings(updated)
        return _active_root()

    def _collect_version(root: Path | None) -> dict:
        doc = state.get("doc") or {}
        mode = str(state["settings"].get("source_mode") or "local").upper()
        n_ent = len(doc.get("entries") or ())
        return {
            "pill": f"HSR ({mode}) • {n_ent:,} indexed",
            "tooltip": (
                f"Honkai: Star Rail Source: {mode}\n"
                f"Root: {root}\n"
                f"Blocks Indexed: {doc.get('blocks_indexed', 0):,}\n"
                f"Settings: {hsr_cfg.HSR_SETTINGS_PATH}"
            ),
        }

    def _toggle_fav(cat: str, rid: str) -> bool:
        fk = f"{cat}:{rid}"
        favs = _load_hsr_favorites()
        if fk in favs:
            favs.remove(fk)
            _save_hsr_favorites(favs)
            return False
        favs.add(fk)
        _save_hsr_favorites(favs)
        return True

    def _batch_categories() -> list[tuple[str, str, list[dict]]]:
        roots = [_export_dir()]
        out = []
        for ck, lbl in (
            ("characters", "Characters"),
            ("monsters", "Enemies & Bosses"),
            ("npcs", "NPCs"),
            ("weapons", "Light Cones & Weapons"),
            ("props", "Props & Objects"),
            ("stages", "Maps & Stages"),
            ("audio", "Audio (.pck / .bnk)"),
        ):
            ents = state["by_cat"].get(ck, ())
            if ents:
                out.append((ck, lbl, [_entry_to_row(e, ck, roots) for e in ents]))
        return out

    def _quick_jump_entries() -> list[dict]:
        out = []
        for ck, ents in state["by_cat"].items():
            for e in ents[:500]:
                disp = str(e.get("display") or e.get("key") or "")
                key = str(e.get("key") or "")
                out.append({
                    "cat": ck,
                    "cat_label": ck.title(),
                    "id": key,
                    "name": disp,
                    "hay": f"{disp} {key}".lower(),
                })
        return out

    return StudioGameBackend(
        game_id="hsr",
        display_name="Honkai: Star Rail",
        window_title="OpenGacha — Honkai: Star Rail Studio",
        rust_game_id="hsr",
        container_exts=(".block", ".asb", ".blk"),
        get_game_root=_active_root,
        resolve_files_root=resolve_hsr_files_root,
        get_default_export_dir=_export_dir,
        set_default_export_dir=_set_export_dir,
        get_export_search_roots=lambda: [_export_dir()],
        get_favorites=_load_hsr_favorites,
        toggle_favorite=_toggle_fav,
        open_sources_dialog=_open_sources,
        rebuild_asset_map_dialog=lambda parent: _open_hsr_asset_map_dialog(_active_root(), parent=parent),
        collect_version_info=_collect_version,
        reload_indexes=_reload_doc,
        create_portrait_store=lambda root: _make_portrait_store(root),
        get_category_entries=_get_category_entries,
        load_category_items=_load_category_items,
        resolve_item_visual=_resolve_item_visual,
        describe_selected_item=_describe_selected_item,
        find_exported_target=_find_exported_target,
        make_primary_task=_make_primary_task,
        make_secondary_task=_make_secondary_task,
        secondary_button_label="Animations Only",
        can_view_in_3d=lambda r: str(r.get("cat") or "") in _3D_CATS and int(((r.get("entry") or {}).get("types") or {}).get("Mesh") or 0) > 0,
        get_batch_categories=_batch_categories,
        get_quick_jump_entries=_quick_jump_entries,
        supports_audio_map=False,
        supports_patch_diff=False,
        supports_textmap=False,
        supports_vfx_extract=False,
        supports_blender_toon=False,
    )


def _make_portrait_store(root: Path | None) -> hsr_icons.HsrPortraitStore:
    store = hsr_icons.HsrPortraitStore()
    store.set_game_root(root)
    return store


def build_hsr_window(initial_root: Path | None = None, *, return_to_launcher_cb=None):
    """Build (without showing) the real cloned `BlkExplorerWindow` configured for Honkai: Star Rail."""
    return build_studio_window(
        make_hsr_backend(initial_root=initial_root),
        return_to_launcher_cb=return_to_launcher_cb,
    )


def open_hsr_explorer(app, initial_root: Path | None = None, *, return_to_launcher_cb=None):
    """Build, show, and return the real cloned `BlkExplorerWindow` configured for Honkai: Star Rail."""
    return open_studio_window(
        app,
        make_hsr_backend(initial_root=initial_root),
        return_to_launcher_cb=return_to_launcher_cb,
    )


def build_hsr_window_class():
    """Backwards-compatible factory returning a constructor bound to the cloned `BlkExplorerWindow`."""
    def _factory(initial_root: Path | None = None, *, return_to_launcher_cb=None, parent=None):
        _ = parent
        return build_hsr_window(initial_root=initial_root, return_to_launcher_cb=return_to_launcher_cb)

    return _factory
