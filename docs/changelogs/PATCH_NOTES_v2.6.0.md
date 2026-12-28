# OpenGacha v2.6.0 — Arknights: Endfield (Pure Rust), Unlocked Workers & Universal Mass Export Progress

## Highlights

### Arknights: Endfield — 100% Pure-Rust Engine & Unified Studio UI (`crates/og-core/src/games/endfield/`, `crates/og-acl/`, `openendfield/`)
- **100% Native Pure-Rust Backend** (`opengacha-rs`): Full support for Endfield VFS block/chunk archives (`blc` v5 / ChaCha20 / AES / LZ4Inv), `BundleManifest` (`1CDDBF1F`, 25× faster per-thread Brotli `PoolAlloc` decoding `270,063` bundles & `658,760` forward dependency edges in ~4.4s), `SparkBuffer` tables (`799/799`), encrypted `AKPK` audio (`:)xD`), Endfield Unity `2021.3.34f5` meshes/textures/materials/octahedral normals, and **ACL v2** character animation decompression (`og-acl`).
- **Unified 13-Category Studio UI (`endfield_catalog_v2`)**: Matches ZZZ and HSR 1:1 with collapsible mechanic & region folders, element/class/weapon/tier filters, exact shared-atlas Sprite/Texture2D portrait extraction (`--portrait-name`), and custom sorting for **AIC Factory & Grid** (with standalone ECS `Mesh` GLB fallback), **World Mechanisms & OMV Dijiang**, **Valley IV / Wuling / Dungeons**, **Story Sequences**, and categorized **SparkBuffer Tables**.
- **Packaging & CI**: Added `openendfield/` to Linux AppImage, Windows `.exe`, and GitHub Actions CI (`py_compile` + AST unused-import checks), plus registered the `ArknightsEndfield` module branch in `branch_manifest.json`.

### Batch Export Workers & Universal Mass Export Progress (`X/Y`)
- **Unlocked `Workers:` Control in Batch Export Dialog** (`openzenless/gui.py`): Renamed `Map Workers:` → `Workers:` (range `1–16`) and enabled it across **all** export scopes (Audio, Full Game, Maps, Stages, Fonts, Assets, Sprites, Spine, Data).
- **Parallel `.pck` Audio Unpacking & Exact `mapped so far: X/Y` Counter** (`openzenless/exporters.py`, `openhkrpg/exporters.py`):
  - Audio unpack logs now report exact progress against total Audio Map keys:
    `[done/total] Unpacked N entries (+M .bnk WEMs) from External_En_4.pck (mapped so far: 74696/383664)`.
  - Forwards `workers` to parallel `.pck` unpacking, WEM→WAV decoding, `export_full_game` (characters, maps, audio), and `export_game_shaders`.
- **Live Progress Bar & Universal `[cur/total]` Indicators** (`openzenless/task_queue.py`, `openzenless/gui.py`, `openzenless/exporters.py`, `openzenless/vfx.py`, `crates/og-cli/src/main.rs`):
  - Added a live `QProgressBar` and status line to `ExportDialog` driven by enhanced `_parse_progress_hint()` (`[cur/tot]`, `mapped so far: cur/tot`, `batch cur/tot`, `%`).
  - Added consistent `[cur/total]` progress indicators across `export_audio_pck`, `export_audio_entries`, `export_scene_map`, `export_full_game`, `export_game_shaders`, `export_blk_asset_types` (raw copy), `export_character_family`, `export_vfx_batch`, `open_batch_export_dialog`, and Rust CLI commands (`export`, `endfield-table`, `endfield-audio`, `endfield-export`).

## Downloads
- `OpenGacha-2.6.0-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.6.0-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`, 0 MinGW runtime DLLs)
- `SHA256SUMS.txt`
