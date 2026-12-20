"""OpenGacha (Zenless Zone Zero module) — multi-game proprietary asset viewer & batch exporter."""
from __future__ import annotations

__version__ = "2.1.0"

from . import config
config.configure_gpu_env()
from . import rust_bridge, storage
from .audio_map import build_audio_map, index_local_audio_tracks, load_audio_map
from .cli import build_parser, main
from .containers import detect_magic, format_hex_dump, human_size, parse_akpk, scan_blk_json
from .diff import diff_res_dat_bytes, diff_res_dat_files, map_blocks_to_catalog_assets
from .telemetry import compute_daily_client_id, send_crash_telemetry, send_daily_active_ping, send_export_telemetry
from .updater import check_for_updates, is_newer_version, parse_version
from .exporters import (
    export_audio_pck,
    export_blk_asset_types,
    export_character_animations_only,
    export_character_full,
    export_full_game,
    export_scene_map,
    run_streaming_cmd,
)
from .indexer import (
    build_asset_map,
    has_asset_map,
    load_cached_textmap_entries,
    load_character_index,
    load_character_names,
    load_curated_map_index,
    load_stage_index,
    load_texture_sections,
    load_wwise_mapper,
    search_textmap,
    export_textmap_subset,
)

__all__ = [
    "__version__",
    "config",
    "build_parser",
    "main",
    "human_size",
    "detect_magic",
    "format_hex_dump",
    "parse_akpk",
    "scan_blk_json",
    "diff_res_dat_bytes",
    "diff_res_dat_files",
    "map_blocks_to_catalog_assets",
    "rust_bridge",
    "storage",
    "parse_version",
    "is_newer_version",
    "check_for_updates",
    "compute_daily_client_id",
    "send_daily_active_ping",
    "send_export_telemetry",
    "send_crash_telemetry",
    "load_character_index",
    "load_stage_index",
    "load_curated_map_index",
    "load_wwise_mapper",
    "build_audio_map",
    "index_local_audio_tracks",
    "load_audio_map",
    "load_character_names",
    "load_texture_sections",
    "load_cached_textmap_entries",
    "search_textmap",
    "export_textmap_subset",
    "has_asset_map",
    "build_asset_map",
    "run_streaming_cmd",
    "export_blk_asset_types",
    "export_character_full",
    "export_character_animations_only",
    "export_scene_map",
    "export_audio_pck",
    "export_full_game",
]
