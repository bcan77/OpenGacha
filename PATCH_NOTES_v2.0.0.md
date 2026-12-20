# OpenGacha v2.0.0 — Patch Notes

Welcome to **OpenGacha v2.0.0** — the evolution of OpenZenless into a multi-game, low-RAM asset launcher and extraction studio with a direct multi-game native Rust engine, an Arknights: Endfield inspired UI, and comprehensive Windows/OpenGL reliability fixes.

---

## Highlights

### 1. Rebrand & Multi-Game Architecture (`OpenZenless` -> `OpenGacha`)
- Full rebrand to **OpenGacha** with monochrome brand assets under `assets/brand/`, tight-cropped `assets/OpenGacha_Header.png`, and Endfield-framed `assets/OpenGacha_AppLogo.png`.
- **Extensible Branch-Split Architecture**:
  - `MainLauncher`: game-agnostic hub, Endfield UI theme, modular installer, packaging, and shared Rust core.
  - `ZenlessZoneZero`: ZZZ module (`game_module.json`, `openzenless/`, `crates/og-core/src/games/zzz/`).
  - External game branches auto-register via `DATA_DIR/games/<id>/game_module.json`.
- **Seamless Legacy Migration**: Existing `openzenless` / `OpenZenless` config/data directories and `OPENZENLESS_*` environment variables continue working automatically.

### 2. OpenIV-Style MainLauncher & Modular Component Installer (`opengacha/`)
- First-launch **OpenIV-style game selector** with official Zenless Zone Zero game icon & wordmark logo (`assets/games/zzz_icon.png`, `assets/games/zzz_logo.png`) and an extensible local/HoYoPlay artwork resolver (`opengacha/game_art.py`) with parallel expansion slots reserved for future games.
- **Installer-first deployment**: Launching a game is gated behind its required components (`zzz_module` + `opengacha-rs` native engine). Install, verify, reinstall, or uninstall required and optional components (`AnimeStudio.CLI`, `vgmstream-cli`, `Blender 4.2 LTS`, `ADB`) directly inside the launcher UI or via `opengacha install-game zzz`.
- Supports both local workspace staging and standalone GitHub branch archive download (`ZenlessZoneZero.zip`).
- Optional *"Skip launcher next time & open ready game"* toggle, plus a **`◀ HUB`** button inside the ZZZ Studio header to switch back to the launcher.

### 3. Arknights: Endfield Industrial-Tactical UI (Low-RAM)
- Redesigned cohesive, zero-radius industrial-tactical QSS theme & pure-`QPainter` widget kit (`opengacha/theme.py`): neutral carbon/graphite surfaces (`#0d0d0f` / `#141417`), `#292930` structural hairlines, stark off-white readouts (`#f2f2ee`), single `#f5d800` acid-yellow signal accent, diagonal caution strips, inverted `01`/`02`/`03` index headers, chamfered card/hero/CTA geometry, and zero leftover legacy blue-slate tokens.
- **Strictly lightweight on RAM**:
  - `QPixmapCache` capped at 24 MiB (`configure_low_ram_qt`).
  - `BoundedPixmapCache` LRU cap (256 items) replacing unbounded `_pix_cache`.
  - `load_cropped_pixmap()` trims and downscales PNGs immediately before discarding full-resolution buffers.
  - **Lazy 3D Viewer**: `NativeViewerWidget` is no longer allocated on startup — OpenGL contexts, shaders, and LUT textures initialize only when switching to the 3D Viewer tab or loading a model/VFX.
  - Live `MEM // XX MB` telemetry chip in the launcher header.

### 4. Multi-Game Native Rust Engine — Phase 4 (`opengacha-rs`)
- Folded the standalone `rust-v2` branch directly into `crates/` (`og-acl`, `og-core`, `og-cli`) — no separate Rust branch required.
- **Multi-Game Core Refactor**:
  - `crates/og-core/src/game.rs`: `GameProfile` (`auto`, `zzz`, `genshin`, `hsr`, `hi3`, `unity`) and multi-game `StreamingAssets` resolution.
  - `crates/og-core/src/bundle.rs`: unified `BundleContainer` supporting both HoYoverse `mhy0`/`mhy1` `.blk` AND standard **`UnityFS`** bundles (head/tail `blocksInfo`, None & LZ4/LZ4HC parallel decompression).
  - `crates/og-core/src/games/zzz/`: ZZZ-specific `res_dat`, `textmap`, and `audio_map` adapters cleanly isolated from the generic Unity core.
- **New Phase 4 Features**:
  - **Pure-Rust Parallel OZ Indexer (`dump-index`)**: mirrors `AS_DUMP_OZ_INDEX` JSONL output (`scene`, `font`, `shader`, `cab`, `ab`, `stream`, `lod`) using Rayon in bounded 64-file chunks — wired directly into `openzenless/indexer.py` ahead of Wine/AnimeStudio.CLI. Benchmarked at **23.5 blks/s** (25 real ZZZ `.blk` / 3,163 CABs / 7,683 records in **1.06s**, 0 failures, zero Wine/.NET).
  - New CLI commands: `opengacha-rs games [--json]`, `bundle-list`/`bundle-unpack`, global `--game <profile>`, and enhanced `textmap` (supports `.blk` input and `--out .json/.srt`).
- **Windows Zero-DLL Static Linking**: `crates/og-acl/build.rs` discovers and links `libstdc++.a` and `libwinpthread.a` statically on `x86_64-pc-windows-gnu` (plus `build_windows_exe.sh` performs per-DLL `objdump -p` verification across `programs:` and `libraries:`).

---

## Incorporated Stability, Updater, Diagnostics & Windows Fixes

All uncommitted v1.5.x improvements plus audit bug fixes are included and preserved:

### In-App Self-Updater & Detached Relaunch
- Added `openzenless/relaunch.py` and upgraded `openzenless/updater.py` with atomic `.part` downloads, cache reuse, SHA-256 verification (GitHub digest & `.sha256` sidecars), cancel support, cross-device `EXDEV`/WinError-17 swap fallback, `<target>.previous` backup, and one-click rollback.
- Added `UpdateInstallDialog` with milestone-throttled progress logging (audit fix).

### Diagnostics & Repair Center
- Added `openzenless/diagnostics.py` and `DiagnosticsDialog` with environment snapshot, live offscreen OpenGL 2.1 shader/extension probe, copy-to-clipboard report, logs/crash-report shortcuts, Safe Mode restart, Normal restart, Repair Installation, and Rollback.
- **Audit fix**: Pre-populates the Logs tab with `opengacha.log`/`openzenless.log` and `setup.log` tails on open/refresh.
- **Audit fix**: *"Restart Normally"* now genuinely exits Safe Mode (`OPENGACHA_SAFE_GL=0`, `OPENZENLESS_SAFE_GL=0`, `QT_OPENGL=None`, `--no-safe-gl`, and `relaunch.py` pops `None` env vars).

### Automatic Patch Diff ("What's New")
- Automatic startup `Res.dat` change detection per `game_root` with baseline tracking, toast notification, menu badge, and auto-opening `PatchDiffDialog`.
- **Audit fix**: `check_for_patch_diff()` saves `previous_baseline.dat` before overwriting `baseline.dat`, so clicking *Compare Manifests* inside an auto-opened dialog compares old vs. new instead of new vs. itself.

### 3D Viewer OpenGL Driver Hardening
- Hardened `openzenless/viewer3d.py` with GL version/extension parsing, core `glGetStringi` fallback, guarded `glGenerateMipmap`/anisotropy, isolated shader program compilation, SwiftShader/Lavapipe 2048px texture cap, zero-dimension projection clamping, and a 1.5s missing-context fallback probe.
- **Audit fix**: `paintGL()` drains stale GL errors before `glClearColor` (prevents spurious `GLError 1282`); `resizeGL()` and `add_overlay_actor()` properly probe/guard GL capability.
- **Audit fix**: `should_use_safe_opengl()` and `win_launcher.cpp` now honor `OPENGACHA_SAFE_GL=0` / `OPENZENLESS_SAFE_GL=0` / `--no-safe-gl`, and give hardware GPUs (NVIDIA/AMD/Intel) precedence over Parsec/TeamViewer/virtual-display tokens so gaming PCs aren't forced into broken GDI Generic GL 1.1.

### Handled-Error Telemetry Parity
- Added `error_reporting.report_handled_error()` and synchronous `wait_for_telemetry=True` for fatal startup and CLI errors.
- Expanded client & Cloudflare Worker limits consistently: `error_code` (`120 -> 500`), `crash.message` (`500 -> 2000`), `crash.traceback` (`6000 -> 12000`).

### Windows Compatibility, Packaging & `.NET` Build Fix
- Added `packaging/win_launcher.manifest` (`asInvoker`, Windows 7–11 `supportedOS`, `PerMonitorV2`, `longPathAware`).
- Hardened `packaging/win_launcher.cpp` with CRT-compliant `QuoteArgW()`, explicit `System32` paths, launcher crash reports, `--repair` forwarding, and `--no-safe-gl`.
- Hardened `run.bat` with `chcp 65001`, deferred delayed expansion, WOW64 `Sysnative`, `requirements.txt` SHA-256 tracking, x64 + ARM64 VC++ redistributable setup, and safe `pythonw.exe` launching.
- Added `env_text()` / `env_path()` / `env_text_any()` / `env_path_any()`, atomic `save_user_config()`, and UTF-8 `pythonw.exe` stdio redirection.
- **Audit fix**: Integrated the `OpenZenless-Windows-Patcher.bat` `.NET` fix directly into `openzenless/tools.py` (`obj`/`bin` stale cleanup + `-p:SelfContained=true -nodeReuse:false`).

### Zero-Terminal Bootstrap & Authenticode-Safe Packaging
- **Zero-terminal first-run setup**: Replaced the visible `cmd.exe` / `run.bat` console on Windows with a native Win32 Endfield-styled `SetupWindow` (`packaging/win_launcher.cpp`) running hidden piped setup (`CREATE_NO_WINDOW`) with live percentage progress, dark title bar, and expandable log panel. On Linux, `packaging/bootstrap_env.sh` drives real step-percentage progress into `zenity --progress` / `kdialog --progressbar`.
- **Authenticode-safe Windows executable & signing pipeline**: Embedded `payload.zip` and `payload.ver` as PE `RT_RCDATA` resources (no trailing EOF overlay) with `IMAGE_DIRECTORY_ENTRY_SECURITY` fallback parsing, removed `-ExecutionPolicy Bypass`, and added turnkey signing support (`packaging/sign_windows.sh`, `.github/workflows/release.yml`, and `docs/WINDOWS_CODE_SIGNING.md` supporting `.pfx` certificates, Azure Trusted Signing, and SignPath Foundation).
