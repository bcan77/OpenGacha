"""Shared multi-game Studio backend contract for cloning `openzenless.gui.BlkExplorerWindow`.

Instead of rebuilding a separate UI per game, every game module plugs a `StudioGameBackend`
instance into the real Zenless Zone Zero `BlkExplorerWindow` frontend (`open_studio_window`),
so every game inherits 100% identical Endfield UI/UX, circular portraits, green exported
checkmarks, overwrite-or-open prompts, TaskQueueEngine drawer, `02 ARCHIVES`, `03 3D STUDIO`,
Quick Jump (`Ctrl+K`), Batch Export, and Tools/Storage/Diagnostics dialogs.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass
class StudioGameBackend:
    """Adapter plugging any HoYoverse game module into `BlkExplorerWindow`."""

    game_id: str
    display_name: str
    window_title: str
    rust_game_id: str = "zzz"
    container_exts: tuple[str, ...] = (".blk",)

    # Paths & settings (kept isolated per game)
    get_game_root: Callable[[], Path | None] = lambda: None
    resolve_files_root: Callable[[Path], Path] = lambda p: p
    get_default_export_dir: Callable[[], Path] = lambda: Path.home() / "OpenGacha_Output"
    set_default_export_dir: Callable[[Path], Path] = lambda p: p
    get_export_search_roots: Callable[[], list[Path]] = lambda: []
    get_favorites: Callable[[], set[str]] = set
    toggle_favorite: Callable[[str, str], bool] = lambda _cat, _rid: False
    open_sources_dialog: Callable[[Any], Path | None] = lambda _parent: None
    rebuild_asset_map_dialog: Callable[[Any], bool] = lambda _parent: False
    collect_version_info: Callable[[Path | None], dict] = lambda _root: {}
    reload_indexes: Callable[[], None] = lambda: None

    # Portrait store factory (duck-typed `PortraitStore` interface)
    create_portrait_store: Callable[[Path | None], Any] = lambda _root: None

    # Basic mode catalog & inspector
    get_category_entries: Callable[[], list[tuple[str | None, str]]] = list
    load_category_items: Callable[[str], tuple[list[dict], list[tuple[str, str]]]] = lambda _cat: ([], [("All", "all")])
    resolve_item_visual: Callable[[dict, Any], dict] | None = None
    describe_selected_item: Callable[[dict, Any], dict] | None = None

    # Export actions & status
    find_exported_target: Callable[[dict, list[Path] | None], tuple[Path | None, Path | None]] = lambda _r, _roots=None: (None, None)
    make_primary_task: Callable[..., tuple[str, Callable[[Callable[[str], None]], int]]] | None = None
    make_secondary_task: Callable[[dict, Path], tuple[str, Callable[[Callable[[str], None]], int]] | None] | None = None
    secondary_button_label: str = "Animations Only"
    can_view_in_3d: Callable[[dict], bool] = lambda _r: False
    get_batch_categories: Callable[[], list[tuple[str, str, list[dict]]]] = list
    get_quick_jump_entries: Callable[[], list[dict]] = list

    # Feature flags
    supports_audio_map: bool = False
    supports_patch_diff: bool = False
    supports_textmap: bool = False
    supports_vfx_extract: bool = False
    supports_blender_toon: bool = False


def open_studio_window(app, backend: StudioGameBackend, *, return_to_launcher_cb=None):
    """Build, show, and return the real cloned `BlkExplorerWindow` bound to `backend`."""
    from openzenless import gui as zzz_gui

    return zzz_gui.open_game_explorer(app, backend, return_to_launcher_cb=return_to_launcher_cb)


def build_studio_window(backend: StudioGameBackend, *, return_to_launcher_cb=None):
    """Construct (without showing) the real cloned `BlkExplorerWindow` bound to `backend`."""
    from openzenless import gui as zzz_gui

    return zzz_gui.build_game_explorer_window(backend, return_to_launcher_cb=return_to_launcher_cb)
