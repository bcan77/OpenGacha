"""OpenIV-style OpenGacha MainLauncher GUI (Arknights: Endfield industrial-tactical aesthetic)."""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from openzenless import config as cfg, error_reporting, rust_bridge
from openzenless.containers import human_size
from . import __version__, game_art, installer
from .registry import GameDescriptor, GameRegistry, game_install_dir, get_registry
from .theme import (
    ENDFIELD_QSS,
    build_endfield_kit,
    configure_low_ram_qt,
    get_process_rss_mb,
    load_cropped_pixmap,
)


def _fit_to_screen(widget, pref_w: int, pref_h: int) -> None:
    from PySide6.QtGui import QGuiApplication

    scr = QGuiApplication.primaryScreen()
    if scr is None:
        widget.resize(pref_w, pref_h)
        return
    avail = scr.availableGeometry()
    w = min(pref_w, max(640, int(avail.width() * 0.92)), avail.width())
    h = min(pref_h, max(520, int(avail.height() * 0.90)), avail.height())
    widget.resize(w, h)
    widget.move(
        max(avail.left(), avail.left() + (avail.width() - w) // 2),
        max(avail.top(), avail.top() + (avail.height() - h) // 2),
    )


def build_launcher_window_class():
    """Lazily build and return `OpenGachaLauncherWindow` so headless imports need no Qt."""
    from PySide6.QtCore import Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QIcon
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QFrame,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QMainWindow,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QSizePolicy,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )

    kit = build_endfield_kit()
    EndfieldHazardBar = kit["EndfieldHazardBar"]
    EndfieldCornerBadge = kit["EndfieldCornerBadge"]
    EndfieldCanvasWidget = kit["EndfieldCanvasWidget"]
    EndfieldSectionHeader = kit["EndfieldSectionHeader"]
    EndfieldChamferFrame = kit["EndfieldChamferFrame"]
    EndfieldActionButton = kit["EndfieldActionButton"]

    class _InstallWorker(QThread):
        log_line = Signal(str)
        progress_changed = Signal(int, str)
        finished_ok = Signal(object)
        failed = Signal(str)

        def __init__(self, fn):
            super().__init__()
            self._fn = fn
            self._cancel = threading.Event()

        def cancel(self):
            self._cancel.set()

        def run(self):
            try:
                res = self._fn(
                    self.log_line.emit,
                    lambda p, m: self.progress_changed.emit(int(p), str(m)),
                    self._cancel,
                )
                self.finished_ok.emit(res)
            except Exception as exc:
                self.failed.emit(str(exc))

    class _GameCard(EndfieldChamferFrame):
        clicked = Signal(str)

        def __init__(self, game: GameDescriptor, parent=None):
            super().__init__(
                parent,
                chamfer=12,
                corner_ticks=True,
                hatched_corner=False,
                fill_color="#141417",
                border_color="#292930",
                accent_color="",
                left_rail_width=3,
            )
            self.game = game
            self.setCursor(Qt.PointingHandCursor)
            self.setObjectName("gameCard")
            lay = QHBoxLayout(self)
            lay.setContentsMargins(14, 12, 14, 12)
            lay.setSpacing(12)

            # Real game icon inside sharp carbon bezel (pure-QPainter geometric crest fallback).
            self.icon_bezel = QFrame()
            self.icon_bezel.setFixedSize(56, 56)
            self.icon_bezel.setStyleSheet(
                "background-color:#09090b; border:1px solid #3f3f48; border-radius:0px;"
            )
            ib_lay = QVBoxLayout(self.icon_bezel)
            ib_lay.setContentsMargins(2, 2, 2, 2)
            self.icon_lbl = QLabel()
            self.icon_lbl.setFixedSize(50, 50)
            self.icon_lbl.setAlignment(Qt.AlignCenter)
            self.icon_lbl.setStyleSheet("border:none; background:transparent;")
            ib_lay.addWidget(self.icon_lbl)
            lay.addWidget(self.icon_bezel)

            text_col = QVBoxLayout()
            text_col.setSpacing(4)
            title = QLabel(game.name.upper())
            title.setMinimumWidth(0)
            title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            title.setToolTip(game.name)
            title.setStyleSheet(
                "font-size:13px; font-weight:800; color:#f2f2ee; letter-spacing:0.6px;"
            )
            sub_raw = f"{game.short_code}  //  {game.engine_tag}"
            sub = QLabel(sub_raw)
            sub.setMinimumWidth(0)
            sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            sub.setToolTip(f"{game.short_code} // {game.engine_tag}")
            sub.setStyleSheet(
                "font-size:9px; color:#8f8f99; font-family:'JetBrains Mono','Consolas',monospace;"
            )
            sub.setText(sub.fontMetrics().elidedText(sub_raw, Qt.ElideRight, 210))
            text_col.addWidget(title)
            text_col.addWidget(sub)

            badge_row = QHBoxLayout()
            badge_row.setSpacing(6)
            self.branch_badge = EndfieldCornerBadge(game.branch, tone="neutral")
            self.branch_badge.setToolTip(f"Branch: {game.branch}")
            self.status_badge = EndfieldCornerBadge("CHECKING", tone="warn")
            badge_row.addWidget(self.branch_badge)
            badge_row.addWidget(self.status_badge)
            badge_row.addStretch()
            text_col.addLayout(badge_row)
            lay.addLayout(text_col, 1)

            self.refresh_artwork()

        def refresh_artwork(self) -> None:
            pix = game_art.load_game_icon_pixmap(self.game, size=50)
            if not pix.isNull():
                self.icon_lbl.setPixmap(pix)

        def mousePressEvent(self, event):
            if event.button() == Qt.LeftButton:
                self.clicked.emit(self.game.id)
            super().mousePressEvent(event)

        def set_selected(self, selected: bool) -> None:
            self.setObjectName("gameCardSelected" if selected else "gameCard")
            self.set_accent_color(self.game.accent_color if selected else "")
            super().set_selected(selected)
            bezel_border = "#f5d800" if selected else "#3f3f48"
            self.icon_bezel.setStyleSheet(
                f"background-color:#09090b; border:1px solid {bezel_border}; border-radius:0px;"
            )
            self.style().unpolish(self)
            self.style().polish(self)

        def update_status(self, state: dict) -> None:
            if state.get("ready"):
                self.status_badge.setText("READY")
                self.status_badge.set_tone("ok")
            else:
                ok_n = int(state.get("required_installed") or 0)
                tot_n = int(state.get("required_total") or 0)
                self.status_badge.setText(f"SETUP [{ok_n}/{tot_n}]")
                self.status_badge.set_tone("accent_outline")

    class OpenGachaLauncherWindow(QMainWindow):
        """OpenIV-style multi-game selector & modular component installer."""

        launch_requested = Signal(str)
        _game_art_ready = Signal(str)

        def __init__(
            self,
            *,
            registry: GameRegistry | None = None,
            initial_game_id: str | None = None,
            on_launch=None,
            utility_callbacks: dict | None = None,
            parent=None,
        ):
            super().__init__(parent)
            self.registry = registry or get_registry()
            self._on_launch = on_launch
            self._utility_callbacks = dict(utility_callbacks or {})
            self._worker: _InstallWorker | None = None
            self._game_cards: dict[str, _GameCard] = {}
            self._last_progress_milestone = -1
            self._active_status: dict = {}

            games = self.registry.list_available_games()
            wanted = str(initial_game_id or cfg.get_last_selected_game() or "zzz").lower()
            self.selected_game_id = wanted if any(g.id == wanted for g in games) else (games[0].id if games else "zzz")

            self.setWindowTitle(f"OpenGacha v{__version__} — Main Launcher")
            if cfg.LOGO_ICON.is_file():
                self.setWindowIcon(QIcon(str(cfg.LOGO_ICON)))
            _fit_to_screen(self, 1180, 740)

            self._game_art_ready.connect(self._on_game_art_ready)
            self._build_ui()
            self.refresh_all()

            for g in games:
                if game_art.resolve_game_icon_path(g) is None or game_art.resolve_game_logo_path(g) is None:
                    game_art.fetch_hoyoplay_game_art_async(g, on_ready=self._game_art_ready.emit)

            self._rss_timer = QTimer(self)
            self._rss_timer.setInterval(4000)
            self._rss_timer.timeout.connect(self._update_rss_chip)
            self._rss_timer.start()

        def _build_ui(self):
            central = QWidget()
            root_lay = QVBoxLayout(central)
            root_lay.setContentsMargins(0, 0, 0, 0)
            root_lay.setSpacing(0)
            self.setCentralWidget(central)

            root_lay.addWidget(EndfieldHazardBar(4))

            # Industrial command top bar
            topbar = QWidget()
            topbar.setObjectName("launcherTopBar")
            topbar.setFixedHeight(52)
            tb_lay = QHBoxLayout(topbar)
            tb_lay.setContentsMargins(16, 8, 16, 8)
            tb_lay.setSpacing(10)

            logo_lbl = QLabel()
            pix = load_cropped_pixmap(cfg.LOGO_HEADER, max_height=24, trim_transparent=False)
            if not pix.isNull():
                logo_lbl.setPixmap(pix)
            else:
                logo_lbl.setText("OPENGACHA")
                logo_lbl.setStyleSheet(
                    "font-size:15px; font-weight:800; color:#f5d800; letter-spacing:1.2px;"
                )
            tb_lay.addWidget(logo_lbl)

            sep = QFrame()
            sep.setFixedSize(1, 22)
            sep.setStyleSheet("background-color:#292930; border:none;")
            tb_lay.addWidget(sep)

            self.sys_chip = QLabel(f"SYS // HUB v{__version__}")
            self.sys_chip.setObjectName("telemetryChip")
            tb_lay.addWidget(self.sys_chip)

            self.rust_badge = EndfieldCornerBadge("RUST // CHECKING", tone="neutral")
            tb_lay.addWidget(self.rust_badge)

            self.rss_chip = QLabel(f"MEM // {get_process_rss_mb():.0f} MB")
            self.rss_chip.setObjectName("telemetryChip")
            tb_lay.addWidget(self.rss_chip)

            tb_lay.addStretch()

            for key, label in (
                ("diagnostics", "DIAGNOSTICS"),
                ("updates", "UPDATES"),
                ("storage", "STORAGE"),
                ("telemetry", "TELEMETRY"),
            ):
                btn = QPushButton(label)
                btn.setObjectName("modeBtn")
                btn.clicked.connect(lambda _chk=False, k=key: self._invoke_utility(k))
                tb_lay.addWidget(btn)

            root_lay.addWidget(topbar)

            # Main split workspace over faint Endfield micro-crosshair canvas
            body = EndfieldCanvasWidget(step=28)
            body_lay = QHBoxLayout(body)
            body_lay.setContentsMargins(18, 16, 18, 14)
            body_lay.setSpacing(18)

            # Left column: OpenIV-style game selector
            left_col = QVBoxLayout()
            left_col.setSpacing(10)
            left_col.addWidget(EndfieldSectionHeader("01", "TARGET GAME REGISTRY"))

            left_wrap = QWidget()
            left_wrap.setAttribute(Qt.WA_TranslucentBackground, True)
            left_wrap.setMinimumWidth(280)
            left_wrap.setMaximumWidth(340)
            lw_lay = QVBoxLayout(left_wrap)
            lw_lay.setContentsMargins(0, 0, 0, 0)
            lw_lay.setSpacing(10)

            for game in self.registry.list_available_games():
                card = _GameCard(game)
                card.clicked.connect(self.select_game)
                self._game_cards[game.id] = card
                lw_lay.addWidget(card)

            # Wireframe parallel expansion slot
            roadmap = QFrame()
            roadmap.setObjectName("expansionSlot")
            rm_lay = QVBoxLayout(roadmap)
            rm_lay.setContentsMargins(14, 12, 14, 12)
            rm_lay.setSpacing(6)
            rm_top = QHBoxLayout()
            rm_title = QLabel("MODULE EXPANSION SLOTS")
            rm_title.setStyleSheet(
                "font-size:10px; font-weight:800; color:#8f8f99;"
                "font-family:'JetBrains Mono','Consolas',monospace; letter-spacing:0.9px;"
            )
            rm_tag = EndfieldCornerBadge("STANDBY", tone="neutral")
            rm_top.addWidget(rm_title)
            rm_top.addStretch()
            rm_top.addWidget(rm_tag)
            rm_lay.addLayout(rm_top)

            rm_body = QLabel(
                "Parallel branches (GenshinImpact, HonkaiStarRail, HonkaiImpact3) "
                "register here automatically via game_module.json manifests under "
                "your OpenGacha games directory."
            )
            rm_body.setWordWrap(True)
            rm_body.setStyleSheet("color:#8f8f99; font-size:11px; line-height:1.35;")
            rm_lay.addWidget(rm_body)
            lw_lay.addWidget(roadmap)
            lw_lay.addStretch()

            left_col.addWidget(left_wrap, 1)
            body_lay.addLayout(left_col)

            # Right column: Module showcase & component deployment installer
            right_col = QVBoxLayout()
            right_col.setSpacing(10)
            right_col.addWidget(EndfieldSectionHeader("02", "MODULE DEPLOYMENT"))

            # Chamfered Endfield hero showcase featuring the real game wordmark logo
            hero = EndfieldChamferFrame(
                chamfer=16,
                corner_ticks=True,
                hatched_corner=True,
                fill_color="#141417",
                border_color="#292930",
                accent_color="#f5d800",
                left_rail_width=4,
            )
            hero.setObjectName("launcherHero")
            hero_lay = QHBoxLayout(hero)
            hero_lay.setContentsMargins(20, 14, 18, 14)
            hero_lay.setSpacing(18)

            self.hero_logo_frame = QFrame()
            self.hero_logo_frame.setStyleSheet(
                "background-color:#000000; border:1px solid #3f3f48; border-radius:0px;"
            )
            self.hero_logo_frame.setFixedSize(236, 76)
            hl_lay = QVBoxLayout(self.hero_logo_frame)
            hl_lay.setContentsMargins(6, 4, 6, 4)
            self.hero_logo_lbl = QLabel()
            self.hero_logo_lbl.setAlignment(Qt.AlignCenter)
            self.hero_logo_lbl.setStyleSheet("background:transparent; border:none;")
            hl_lay.addWidget(self.hero_logo_lbl)
            hero_lay.addWidget(self.hero_logo_frame)

            hero_txt = QVBoxLayout()
            hero_txt.setSpacing(4)
            self.hero_title = QLabel("")
            self.hero_title.setStyleSheet(
                "font-size:19px; font-weight:800; color:#f2f2ee; letter-spacing:0.8px;"
            )
            self.hero_title.setMinimumWidth(0)
            self.hero_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.hero_sub = QLabel("")
            self.hero_sub.setWordWrap(True)
            self.hero_sub.setMinimumWidth(0)
            self.hero_sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.hero_sub.setStyleSheet("font-size:11px; color:#8f8f99;")
            self.hero_meta = QLabel("")
            self.hero_meta.setMinimumWidth(0)
            self.hero_meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.hero_meta.setStyleSheet(
                "font-size:9px; color:#f5d800; font-family:'JetBrains Mono','Consolas',monospace;"
            )
            hero_txt.addWidget(self.hero_title)
            hero_txt.addWidget(self.hero_sub)
            hero_txt.addWidget(self.hero_meta)
            hero_lay.addLayout(hero_txt, 1)

            self.hero_state_badge = EndfieldCornerBadge("REQUIRED", tone="accent_outline")
            hero_lay.addWidget(self.hero_state_badge, alignment=Qt.AlignTop)
            right_col.addWidget(hero)

            # Component table
            self.comp_table = QTableWidget(0, 5)
            self.comp_table.setHorizontalHeaderLabels(["COMPONENT", "TIER", "STATUS", "SIZE", "ACTION"])
            self.comp_table.setSelectionMode(QAbstractItemView.NoSelection)
            self.comp_table.setEditTriggers(QTableWidget.NoEditTriggers)
            self.comp_table.setAlternatingRowColors(True)
            self.comp_table.verticalHeader().setVisible(False)
            self.comp_table.verticalHeader().setDefaultSectionSize(56)
            hh = self.comp_table.horizontalHeader()
            hh.setSectionResizeMode(0, QHeaderView.Stretch)
            hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
            hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
            hh.setSectionResizeMode(4, QHeaderView.Fixed)
            self.comp_table.setColumnWidth(4, 156)
            right_col.addWidget(self.comp_table, 1)

            # Live installer progress & collapsible console
            prog_frame = QFrame()
            prog_frame.setObjectName("installerPanel")
            pf_lay = QVBoxLayout(prog_frame)
            pf_lay.setContentsMargins(10, 8, 10, 8)
            pf_lay.setSpacing(6)

            p_top = QHBoxLayout()
            self.prog_lbl = QLabel("IDLE // SELECT A COMPONENT OR DEPLOY REQUIRED PACKAGES")
            self.prog_lbl.setMinimumWidth(0)
            self.prog_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.prog_lbl.setStyleSheet(
                "color:#8f8f99; font-size:10px; font-family:'JetBrains Mono','Consolas',monospace;"
            )
            self.btn_console = QPushButton("CONSOLE ▾")
            self.btn_console.setCheckable(True)
            self.btn_console.setObjectName("viewerBtn")
            self.btn_console.toggled.connect(self._toggle_console)
            self.btn_cancel = QPushButton("CANCEL")
            self.btn_cancel.setObjectName("viewerBtn")
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.clicked.connect(self._cancel_install)
            p_top.addWidget(self.prog_lbl, 1)
            p_top.addWidget(self.btn_console)
            p_top.addWidget(self.btn_cancel)
            pf_lay.addLayout(p_top)

            self.pbar = QProgressBar()
            self.pbar.setRange(0, 100)
            self.pbar.setValue(0)
            self.pbar.setVisible(False)
            pf_lay.addWidget(self.pbar)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setVisible(False)
            self.log_box.setMaximumHeight(130)
            self.log_box.setFont(QFont("JetBrains Mono, Consolas, monospace", 9))
            self.log_box.setPlaceholderText("Installer output appears here...")
            pf_lay.addWidget(self.log_box)
            right_col.addWidget(prog_frame)

            # Bottom action bar with signature chamfered CTAs
            foot = QHBoxLayout()
            foot.setSpacing(7)
            self.chk_skip_launcher = QCheckBox("Skip launcher when ready")
            self.chk_skip_launcher.setToolTip(
                "Automatically open the selected game studio next time if all required components are installed"
            )
            self.chk_skip_launcher.setChecked(cfg.is_auto_launch_game_enabled())
            self.chk_skip_launcher.toggled.connect(cfg.set_auto_launch_game_enabled)
            foot.addWidget(self.chk_skip_launcher)
            foot.addStretch()

            self.btn_refresh = QPushButton("REFRESH")
            self.btn_refresh.setToolTip("Verify and refresh installed game components")
            self.btn_refresh.clicked.connect(self.refresh_all)
            foot.addWidget(self.btn_refresh)

            self.btn_install_req = EndfieldActionButton(
                "INSTALL REQUIRED", variant="primary", chamfer=10
            )
            self.btn_install_req.setToolTip("Download and install all required components for this game")
            self.btn_install_req.setMinimumHeight(36)
            self.btn_install_req.clicked.connect(self._install_required)
            foot.addWidget(self.btn_install_req)

            self.btn_launch = EndfieldActionButton(
                "LAUNCH [LOCKED]", variant="secondary", chamfer=10
            )
            self.btn_launch.setMinimumHeight(36)
            self.btn_launch.setEnabled(False)
            self.btn_launch.clicked.connect(self._emit_launch)
            foot.addWidget(self.btn_launch)

            right_col.addLayout(foot)
            body_lay.addLayout(right_col, 1)
            root_lay.addWidget(body, 1)

            # Minimal Endfield footer strip
            footer = QFrame()
            footer.setStyleSheet(
                "background-color:#141417; border-top:1px solid #292930;"
            )
            footer.setFixedHeight(24)
            ft_lay = QHBoxLayout(footer)
            ft_lay.setContentsMargins(16, 0, 16, 0)
            ft_left = QLabel(f"OPENGACHA PROTOCOL TERMINAL  //  LOW-RAM ARCHITECTURE  //  v{__version__}")
            ft_left.setMinimumWidth(0)
            ft_left.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            ft_left.setStyleSheet(
                "color:#5e5e68; font-size:9px; font-family:'JetBrains Mono','Consolas',monospace; border:none;"
            )
            ft_right = QLabel("BRANCH SPLIT // MAINLAUNCHER + MODULES")
            ft_right.setMinimumWidth(0)
            ft_right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            ft_right.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            ft_right.setStyleSheet(
                "color:#5e5e68; font-size:9px; font-family:'JetBrains Mono','Consolas',monospace; border:none;"
            )
            ft_lay.addWidget(ft_left, 1)
            ft_lay.addWidget(ft_right, 1)
            root_lay.addWidget(footer)

        def _on_game_art_ready(self, game_id: str) -> None:
            card = self._game_cards.get(game_id)
            if card is not None:
                card.refresh_artwork()
            if game_id == self.selected_game_id:
                self._refresh_hero_artwork(self.registry.get(game_id))

        def _refresh_hero_artwork(self, game: GameDescriptor | None) -> None:
            if game is None:
                self.hero_logo_lbl.clear()
                return
            logo_pix = game_art.load_game_logo_pixmap(game, max_height=58, max_width=214)
            if not logo_pix.isNull():
                self.hero_logo_lbl.setPixmap(logo_pix)
            else:
                icon_pix = game_art.load_game_icon_pixmap(game, size=56)
                self.hero_logo_lbl.setPixmap(icon_pix)

        def _toggle_console(self, checked: bool) -> None:
            self.log_box.setVisible(checked)
            self.btn_console.setText("CONSOLE ▴" if checked else "CONSOLE ▾")

        def _update_rss_chip(self) -> None:
            self.rss_chip.setText(f"MEM // {get_process_rss_mb():.0f} MB")

        def _invoke_utility(self, key: str) -> None:
            cb = self._utility_callbacks.get(key)
            if callable(cb):
                cb(self)
                return
            if key == "diagnostics":
                from openzenless import diagnostics

                snap = diagnostics.collect_snapshot(None)
                QMessageBox.information(
                    self,
                    "OpenGacha Diagnostics",
                    diagnostics.format_snapshot(snap)[:2500],
                )
            elif key == "telemetry":
                from openzenless.ui_panels import build_ui_panel_classes

                TelemetryConsentDialog = build_ui_panel_classes()[0]
                TelemetryConsentDialog(self).exec()
            elif key == "storage":
                from openzenless.ui_panels import build_ui_panel_classes

                StorageManagerDialog = build_ui_panel_classes()[1]
                StorageManagerDialog(self, cfg.GAME_ROOT).exec()
                self.refresh_all()
            elif key == "updates":
                from openzenless import updater

                info = updater.check_for_updates(force=True)
                if info.get("update_available"):
                    QMessageBox.information(
                        self,
                        "OpenGacha Update Available",
                        f"New release available: v{info.get('latest_version')}\n{info.get('release_url')}",
                    )
                else:
                    QMessageBox.information(
                        self,
                        "OpenGacha Updates",
                        f"Running OpenGacha v{__version__} ({info.get('status')}).",
                    )

        def select_game(self, game_id: str) -> None:
            if self.registry.get(game_id) is None:
                return
            self.selected_game_id = game_id.lower()
            cfg.set_last_selected_game(self.selected_game_id)
            self.refresh_all()

        def refresh_all(self) -> None:
            rust_info = rust_bridge.get_rust_engine_info()
            if rust_info is not None:
                self.rust_badge.setText(f"RUST // {rust_info.get('version', 'OK')}")
                self.rust_badge.set_tone("ok")
            else:
                self.rust_badge.setText("RUST // NOT INSTALLED")
                self.rust_badge.set_tone("warn")

            for gid, card in self._game_cards.items():
                st = installer.inspect_game_install(gid, registry=self.registry)
                card.update_status(st)
                card.set_selected(gid == self.selected_game_id)

            game = self.registry.get(self.selected_game_id)
            if game is None:
                return
            state = installer.inspect_game_install(game.id, registry=self.registry)
            self._active_status = state

            self._refresh_hero_artwork(game)
            self.hero_title.setText(game.name.upper())
            self.hero_title.setToolTip(game.name)
            self.hero_sub.setText(game.subtitle)
            self.hero_sub.setToolTip(game.subtitle)
            display_dir = game_install_dir(game.id)
            if game.id == "endfield":
                try:
                    from openendfield.settings import load_endfield_settings
                    ef_root = str(load_endfield_settings().get("game_root") or "").strip()
                    if ef_root:
                        display_dir = Path(ef_root)
                except Exception:
                    pass
            elif game.id == "hsr":
                try:
                    from openhkrpg.settings import load_hsr_settings
                    hsr_root = str(load_hsr_settings().get("game_root") or "").strip()
                    if hsr_root:
                        display_dir = Path(hsr_root)
                except Exception:
                    pass
            elif game.id == "zzz" and cfg.GAME_ROOT and Path(cfg.GAME_ROOT).is_dir():
                display_dir = Path(cfg.GAME_ROOT)
            meta_txt = (
                f"BRANCH // {game.branch}   |   ENGINE // {game.engine_tag}   |   DIR // {display_dir}"
            )
            self.hero_meta.setText(meta_txt)
            self.hero_meta.setToolTip(meta_txt)
            if state["ready"]:
                self.hero_state_badge.setText("DEPLOYED // READY")
                self.hero_state_badge.set_tone("ok")
            else:
                self.hero_state_badge.setText(
                    f"SETUP REQUIRED [{state['required_installed']}/{state['required_total']}]"
                )
                self.hero_state_badge.set_tone("accent_outline")

            rows = state["components"]
            self.comp_table.setRowCount(len(rows))
            busy = self._worker is not None and self._worker.isRunning()
            for idx, r in enumerate(rows):
                name_item = QTableWidgetItem(f"{r['name']}\n{r['description']}")
                name_item.setToolTip(r["path"] or r["description"])
                tier_item = QTableWidgetItem("REQUIRED" if r["required"] else "OPTIONAL")
                tier_item.setForeground(QColor("#f5d800" if r["required"] else "#8f8f99"))
                tier_item.setTextAlignment(Qt.AlignCenter)

                st_item = QTableWidgetItem(r["status_text"])
                st_color = "#4ade80" if r["installed"] else ("#f5d800" if r["required"] else "#8f8f99")
                st_item.setForeground(QColor(st_color))
                st_item.setTextAlignment(Qt.AlignCenter)

                sz_txt = human_size(r["size_bytes"]) if (r["installed"] and r["size_bytes"] > 0) else (r["size_hint"] or "—")
                sz_item = QTableWidgetItem(sz_txt)
                sz_item.setForeground(QColor("#8f8f99"))
                sz_item.setTextAlignment(Qt.AlignCenter)

                self.comp_table.setItem(idx, 0, name_item)
                self.comp_table.setItem(idx, 1, tier_item)
                self.comp_table.setItem(idx, 2, st_item)
                self.comp_table.setItem(idx, 3, sz_item)

                act_w = QWidget()
                act_l = QHBoxLayout(act_w)
                act_l.setContentsMargins(6, 4, 6, 4)
                act_l.setSpacing(6)
                btn_inst = QPushButton("Reinstall" if r["installed"] else "Install")
                btn_inst.setObjectName("viewerBtn")
                btn_inst.setEnabled(not busy)
                btn_inst.clicked.connect(lambda _chk=False, cid=r["id"]: self._install_one(cid))
                act_l.addWidget(btn_inst)
                if r["installed"]:
                    btn_rm = QPushButton("Remove")
                    btn_rm.setObjectName("viewerBtn")
                    btn_rm.setEnabled(not busy)
                    btn_rm.clicked.connect(lambda _chk=False, cid=r["id"]: self._remove_one(cid))
                    act_l.addWidget(btn_rm)
                self.comp_table.setCellWidget(idx, 4, act_w)

            self.btn_refresh.setEnabled(not busy)
            if state["ready"]:
                self.btn_install_req.setVisible(False)
                self.btn_launch.set_variant("primary")
                self.btn_launch.setText(f"LAUNCH {game.name.upper()}  ▶")
                self.btn_launch.setToolTip(f"Open the {game.name} explorer & studio")
                self.btn_launch.setEnabled(not busy)
            else:
                self.btn_install_req.setVisible(True)
                self.btn_install_req.setEnabled(not busy)
                self.btn_launch.set_variant("secondary")
                self.btn_launch.setText("LAUNCH [LOCKED]")
                self.btn_launch.setToolTip(
                    f"Install required component(s) first: {', '.join(state['missing_required'])}"
                )
                self.btn_launch.setEnabled(False)
            self._update_rss_chip()

        def _set_busy(self, busy: bool) -> None:
            self.btn_cancel.setEnabled(busy)
            self.pbar.setVisible(busy)
            self.btn_refresh.setEnabled(not busy)
            self.btn_install_req.setEnabled(not busy)
            self.btn_launch.setEnabled((not busy) and bool(self._active_status.get("ready")))

        def _start_worker(self, title: str, fn) -> None:
            if self._worker is not None and self._worker.isRunning():
                return
            self._last_progress_milestone = -1
            self.prog_lbl.setText(title.upper())
            self.prog_lbl.setToolTip(title)
            self.pbar.setRange(0, 100)
            self.pbar.setValue(0)
            self.log_box.appendPlainText(f"> {title}")
            self._set_busy(True)
            self._worker = _InstallWorker(fn)
            self._worker.log_line.connect(self.log_box.appendPlainText)
            self._worker.progress_changed.connect(self._on_progress)
            self._worker.finished_ok.connect(self._on_done)
            self._worker.failed.connect(self._on_fail)
            self._worker.start()

        def _on_progress(self, pct: int, msg: str) -> None:
            self.prog_lbl.setText(msg.upper())
            self.prog_lbl.setToolTip(msg)
            if pct < 0:
                self.pbar.setRange(0, 0)
            else:
                self.pbar.setRange(0, 100)
                self.pbar.setValue(max(0, min(100, pct)))
                milestone = (pct // 10) * 10
                if milestone > self._last_progress_milestone:
                    self._last_progress_milestone = milestone
                    self.log_box.appendPlainText(f"[{pct:>3}%] {msg}")

        def _on_done(self, _res) -> None:
            self._worker = None
            self._set_busy(False)
            self.prog_lbl.setText("DEPLOYMENT COMPLETE")
            self.refresh_all()

        def _on_fail(self, err: str) -> None:
            self._worker = None
            self._set_busy(False)
            self.prog_lbl.setText(f"INSTALL FAILED // {err}")
            self.prog_lbl.setToolTip(err)
            self.log_box.appendPlainText(f"[ERROR] {err}")
            self.btn_console.setChecked(True)
            error_reporting.report_handled_error(
                title="OpenGacha component install failed",
                message=err,
                context="launcher",
            )
            QMessageBox.warning(self, "Component Installation Error", err)
            self.refresh_all()

        def _cancel_install(self) -> None:
            if self._worker is not None and self._worker.isRunning():
                self._worker.cancel()
                self.btn_cancel.setEnabled(False)
                self.prog_lbl.setText("CANCELLING...")

        def _install_required(self) -> None:
            gid = self.selected_game_id
            self._start_worker(
                f"Installing required components for {gid.upper()}...",
                lambda lcb, pcb, ce: installer.install_required_components(
                    gid, registry=self.registry, log_cb=lcb, prog_cb=pcb, cancel_event=ce
                ),
            )

        def _install_one(self, comp_id: str) -> None:
            gid = self.selected_game_id
            self._start_worker(
                f"Installing {comp_id}...",
                lambda lcb, pcb, ce: installer.install_component(
                    gid, comp_id, registry=self.registry, log_cb=lcb, prog_cb=pcb, cancel_event=ce
                ),
            )

        def _remove_one(self, comp_id: str) -> None:
            gid = self.selected_game_id
            reply = QMessageBox.question(
                self,
                "Remove Component",
                f"Remove '{comp_id}' from {gid.upper()}?\n\nYou can reinstall it from the launcher anytime.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            ok, msg = installer.uninstall_component(gid, comp_id, registry=self.registry)
            if not ok:
                QMessageBox.warning(self, "Remove Component", msg)
            else:
                self.prog_lbl.setText(msg.upper())
            self.refresh_all()

        def _emit_launch(self) -> None:
            st = installer.inspect_game_install(self.selected_game_id, registry=self.registry)
            if not st.get("ready"):
                self.refresh_all()
                return
            cfg.set_last_selected_game(self.selected_game_id)
            installer.ensure_game_module_on_syspath(self.selected_game_id)
            self.launch_requested.emit(self.selected_game_id)
            if callable(self._on_launch):
                self._on_launch(self.selected_game_id)

        def closeEvent(self, event):
            self._rss_timer.stop()
            if self._worker is not None and self._worker.isRunning():
                self._worker.cancel()
                self._worker.wait(2500)
            super().closeEvent(event)

    return OpenGachaLauncherWindow


def launch_opengacha_gui(
    root_path: Path | None = None,
    *,
    game_id: str | None = None,
    skip_launcher: bool = False,
) -> int:
    """Launch OpenGacha MainLauncher (OpenIV game selector) and hand off cleanly to ZZZ Studio."""
    cfg.ensure_stdio_handles()
    cfg.configure_gpu_env()
    safe_gl = cfg.should_use_safe_opengl()

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    if safe_gl:
        QApplication.setAttribute(Qt.AA_UseSoftwareOpenGL, True)
    fmt = QSurfaceFormat()
    fmt.setRenderableType(QSurfaceFormat.OpenGL)
    fmt.setProfile(QSurfaceFormat.CompatibilityProfile)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(0 if safe_gl else 4)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)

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
    app.setStyleSheet(ENDFIELD_QSS)

    OpenGachaLauncherWindow = build_launcher_window_class()
    state: dict = {"launcher": None, "studio": None}
    target_root = Path(root_path) if root_path is not None else cfg.GAME_ROOT
    target_game = str(game_id or cfg.get_last_selected_game() or "zzz").lower()

    def _show_launcher() -> None:
        studio = state.get("studio")
        if studio is not None:
            state["studio"] = None
            studio.close()
            studio.deleteLater()
            cfg.release_os_memory()
        if state["launcher"] is None:
            win = OpenGachaLauncherWindow(initial_game_id=target_game, on_launch=_open_game)
            state["launcher"] = win
        else:
            state["launcher"].refresh_all()
        state["launcher"].show()
        state["launcher"].raise_()
        state["launcher"].activateWindow()

    def _open_game(gid: str) -> None:
        from PySide6.QtWidgets import QMessageBox

        launcher = state.get("launcher")
        game_desc = launcher.registry.get(gid) if launcher is not None else None
        g_name = game_desc.name if game_desc is not None else gid.upper()

        if gid not in ("zzz", "hsr", "endfield"):
            branch = game_desc.branch if game_desc is not None else gid
            QMessageBox.information(
                launcher,
                f"{g_name} — Module UI Not Yet Available",
                f"The native Rust engine adapter for {g_name} (opengacha-rs --game {gid}) is active,\n"
                f"but the dedicated desktop Explorer UI module (branch: {branch}) is still in development.\n\n"
                f"You can use opengacha-rs --game {gid} from the CLI in the meantime.",
            )
            if launcher is not None:
                launcher.prog_lbl.setText(f"{g_name.upper()} // ENGINE READY, UI MODULE IN DEVELOPMENT")
                launcher.show()
                launcher.raise_()
                launcher.activateWindow()
            else:
                _show_launcher()
            return

        # Keep the launcher visible with an active loading indicator until Studio is shown,
        # so the app never appears to crash or vanish during module initialization.
        if launcher is not None:
            launcher.prog_lbl.setText(f"INITIALIZING {g_name.upper()} STUDIO...")
            launcher.pbar.setRange(0, 0)
            launcher.pbar.setVisible(True)
            launcher.btn_launch.setEnabled(False)
            launcher.btn_refresh.setEnabled(False)
            app.setOverrideCursor(Qt.WaitCursor)
            app.processEvents()

        try:
            installer.ensure_game_module_on_syspath(gid)
            if gid == "zzz":
                from openzenless import gui as zzz_gui

                studio = zzz_gui.open_zzz_explorer(
                    app,
                    target_root,
                    return_to_launcher_cb=_show_launcher,
                )
            elif gid == "endfield":
                from openendfield.gui import open_endfield_explorer

                studio = open_endfield_explorer(
                    app,
                    None,
                    return_to_launcher_cb=_show_launcher,
                )
            else:
                from openhkrpg.gui import open_hsr_explorer

                studio = open_hsr_explorer(
                    app,
                    None,
                    return_to_launcher_cb=_show_launcher,
                )
        finally:
            if launcher is not None:
                app.restoreOverrideCursor()
                launcher.pbar.setVisible(False)
                launcher.pbar.setRange(0, 100)
                launcher.btn_refresh.setEnabled(True)
                launcher.btn_launch.setEnabled(bool(launcher._active_status.get("ready")))

        if studio is None:
            _show_launcher()
            return
        state["studio"] = studio
        studio.show()
        studio.raise_()
        studio.activateWindow()
        if launcher is not None:
            launcher.hide()

    auto_open = bool(skip_launcher) or (
        cfg.is_auto_launch_game_enabled()
        and bool(installer.inspect_game_install(target_game).get("ready"))
        and os.environ.get("OPENGACHA_FORCE_LAUNCHER", "").strip() != "1"
    )
    if auto_open and bool(installer.inspect_game_install(target_game).get("ready")):
        _open_game(target_game)
    else:
        _show_launcher()

    return int(app.exec())
