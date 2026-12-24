# AGENT.md — OpenGacha Engineering Guide

Authoritative guide for coding agents working in **OpenGacha** (`bcan77/OpenGacha`, v2.4.0).

## 1. Architecture Overview

OpenGacha is a multi-game HoYoverse asset explorer, audio organizer, and native 3D studio built on:
- **OpenIV-style Launcher (`opengacha/`)**: Endfield-inspired hub selecting game modules, managing components, and launching the shared Studio UI.
- **Cloned Studio Framework (`opengacha/studio_template.py` + `openzenless/gui.py`)**: Every game module plugs a `StudioGameBackend` into the real `BlkExplorerWindow` so ZZZ and HSR share 100% identical UX, circular portraits, green exported checkmarks, overwrite-or-open dialogs, `TaskQueueEngine`, `02 ARCHIVES`, `03 3D STUDIO`, and Quick Jump (`Ctrl+K`).
- **Native Rust Engine (`crates/og-acl`, `crates/og-core`, `crates/og-cli` → `opengacha-rs`)**: Zero-runtime-dependency binary accelerating bundle decryption, asset export, indexing, `.anim` parsing, `.glb` scene pre-decoding, MD5 verification, Sophon manifests, `Res.dat` diffing, and VFX scanning on Linux and Windows.

## 2. Directory Map

| Path | Responsibility |
| :--- | :--- |
| `opengacha.py`, `openzenless.py` | Root CLI/GUI entrypoints (`opengacha.py` is primary; `openzenless.py` kept for compatibility). |
| `opengacha/` | `launcher_gui.py`, `theme.py`, `registry.py`, `installer.py`, `studio_template.py`, `game_art.py`, `cli.py`. |
| `openzenless/` | ZZZ module + shared runtime helpers (`config.py`, `rust_bridge.py`, `viewer3d.py`, `gui.py`, `catalog.py`, `indexer.py`, `exporters.py`, `vfx.py`, `cdn_downloader.py`, `diff.py`, `relaunch.py`, `storage.py`, `telemetry.py`, `error_reporting.py`, `updater.py`, `diagnostics.py`, `adb_import.py`). |
| `openhkrpg/` | Honkai: Star Rail module (`settings.py`, `indexer.py`, `exporters.py`, `icons.py`, `cdn.py`, `gui.py`). Isolated config at `~/.config/opengacha/games/hsr.json`. |
| `crates/og-acl/` | C++ FFI wrapper around vendor ACL v2 (ZZZ) and ACL v1.x (HSR `vendor_sr`). Static MinGW-safe linking. |
| `crates/og-core/` | Multi-game Rust core: `mhy`, `encr`, `bundle`, `unity`, `mesh`, `texture`, `anim`, `anim_parse`, `glb_loader`, `lighting`, `containers`, `audio_decode`, `sophon`, `hash` (XXH64/FNV/MD5), `indexer`, `games/zzz/*`, `games/hsr/*`. |
| `crates/og-cli/` | `opengacha-rs` CLI binary wrapping `og-core`. |
| `packaging/` | `win_launcher.cpp`, `win_launcher.manifest`, `build_windows_exe.sh`, `build_appimage.sh`, `sign_windows.sh`, `bootstrap_env.sh`. |
| `docs/` | `USER_GUIDE.md`, `CLI.md`, `BRANCHES.md`, `WINDOWS_CODE_SIGNING.md`, `changelogs/PATCH_NOTES_v2.*.md`, `screenshots/`. |
| `tests/` | Offline Python unit & parity tests (`unittest`). |
| `workers/` | Cloudflare Worker backend (`dau-counter` / telemetry worker). |

## 3. Branch Topology

See [docs/BRANCHES.md](docs/BRANCHES.md) and [branch_manifest.json](branch_manifest.json).
- **`MainLauncher`**: Active primary development branch (launcher, shared UI, packaging, CI, Rust engine Phases 1–10).
- **`ZenlessZoneZero`**: ZZZ module snapshot branch.
- **`HonkaiStarRail`**: HSR module branch (for future split-branch delivery).
- **Retired**: `rust-v2` (folded into `MainLauncher` at v2.0.0; deleted locally), `main` (legacy v1.x archive).

## 4. Rust Port Status (Phases 1–10 Complete)

| Phase | Capability | Rust Module | CLI Command | Python Bridge |
| :--- | :--- | :--- | :--- | :--- |
| 1–3 | `mhy0`/`mhy1`, `ENCR`/`mr0k`, UnityFS, TextMap, WEM→WAV, ACL v2, Lighting, OZ Indexer, `.ozam` | `mhy.rs`, `encr.rs`, `bundle.rs`, `audio_decode.rs`, `anim.rs`, `lighting.rs`, `indexer.rs`, `audio_map.rs` | `inspect`, `blk-list`, `blk-unpack`, `dump-index`, `export`, `extract-lights`, `scan-blks`, `pck-*`, `wem-decode`, `audio-map`, `res-dat`, `textmap` | `rust_bridge.py` |
| 4–5.5 | Multi-game `og-core`, ShaderLab, rigged scene GLB, ACL v1.x (HSR), IMA ADPCM | `game.rs`, `games/hsr/`, `mesh.rs`, `unity.rs`, `og-acl` | `--game <auto\|zzz\|hsr\|...>`, `games --json` | `rust_bridge.py` |
| 6 | HSR Schema v3 Asset Map (`Weapons`, grouped `UI` packs, precomputed `player_body_types` / `emotion_blocks` / `common_anim_blocks` / `portrait_icon_blocks`) | `games/hsr/map.rs` | `build-asset-map [--write-jsonl\|--from-jsonl] [--progress]` | `openhkrpg/indexer.py`, `exporters.py`, `icons.py` |
| 7 | Streaming Unity YAML `.anim` → binary `.oganim` v1 (`OGANIM01`) | `anim_parse.rs` | `parse-anim (<in> (--stdout\|--out) \| --dir <d> --out <d>)` | `viewer3d.load_unity_anim` |
| 8 | RFC 1321 MD5, `Res.dat` diff, Sophon JSON & parallel MD5 verify | `hash.rs`, `res_dat.rs`, `sophon.rs` | `diff-res-dat`, `sophon --json`, `sophon verify` | `diff.py`, `cdn_downloader.py`, `openhkrpg/cdn.py` |
| 9 | Parallel Rayon VFX JSONL scan (`memchr`) & raw Unity binary parsers | `games/zzz/vfx.rs` | `scan-vfx <jsonl> --json` | `vfx.py` |
| 10 | Parallel glTF 2.0 / GLB scene pre-decoder & PNG decode (`OGSCEN01`) | `glb_loader.rs` | `decode-glb <in.glb> (--stdout\|--out)` | `viewer3d.load_glb_scene` |

## 5. Compatibility Rules (Linux & Windows)

1. **Atomic File Writes**: Use `og_core::atomic_replace_file(src, dst)` in Rust (handles Windows `ERROR_ALREADY_EXISTS` / sharing locks) and temp-file + `os.replace` in Python.
2. **No Console Popups on Windows**: Pass `**cfg.subprocess_no_window_kwargs()` on every Windows-reachable `subprocess.run` / `Popen`.
3. **Explicit UTF-8**: Always pass `encoding="utf-8"` for text file I/O and `subprocess` text mode.
4. **Rust Binary Priority**: `find_rust_bin()` prefers env override (`OPENGACHA_RS_BIN`/`OPENZENLESS_RS_BIN`), then the **newest `st_mtime_ns`** across `APP_DIR/bin`, `APP_DIR/target/release`, and `TOOLS_DIR/opengacha-rs`.
5. **Static MinGW Linking**: Keep zero non-system DLL dependencies in `opengacha-rs.exe` (`objdump -p` must list only Windows system/UCRT DLLs). Never add external Cargo crates unnecessarily.
6. **Zero Unused Imports**: CI enforces an AST check across `opengacha/`, `openzenless/`, and `openhkrpg/` (excluding `blender_convert.py`).
7. **GL 1.1 Safe Fallback**: Never invoke GL 2.0+ APIs in `viewer3d.py` before checking `self._gl_supported`.

## 6. Build, Audit & Test Commands

```bash
# Rust tests + release builds (Linux & Windows cross-compile)
cargo test --workspace
cargo build --release -p og-cli
cargo build --release --target x86_64-pc-windows-gnu -p og-cli

# Windows PE DLL audit (must show only Windows system / UCRT DLLs)
x86_64-w64-mingw32-objdump -p target/x86_64-pc-windows-gnu/release/opengacha-rs.exe | grep -i "DLL Name"

# Package Windows portable launcher (.exe)
bash packaging/build_windows_exe.sh 2.4.0

# Python offline unit & parity tests
python3 -m unittest discover -s tests -p "test_*.py"
```
