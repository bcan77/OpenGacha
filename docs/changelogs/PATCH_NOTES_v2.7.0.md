# OpenGacha v2.7.0 — Rust Phase 21 In-Process FFI, MSVC Static CRT & Endfield QoL

## Rust Phase 21 (Zero-Subprocess In-Process `og-ffi`)
- **Persistent Endfield VFS Portrait Session** (`crates/og-core/src/games/endfield/portrait.rs`, `og-ffi`): Added `EndfieldVfsSession` with an O(1) `HashMap` bundle index exposed via `og_endfield_open`, `og_endfield_close`, and `og_endfield_extract_portrait`. Live benchmark across 10 Endfield portraits: **9.32x faster** extraction (`189.7 ms` vs `1767.9 ms`/portrait, **4.53x** including one-time open) with **10/10 byte-for-byte PNG parity**.
- **In-Process HSR Path Classification** (`og_hsr_classify_path`): Wired directly into `openhkrpg/indexer.py::classify_hsr_path_detailed` with exact 4-tuple parity.
- **In-Process Wwise Audio Parsing & Decoding** (`og_parse_bnk_file`, `og_decode_wem_bytes`): `rust_bridge.parse_bnk_fast` and `decode_wem_to_wav_fast` now execute in-process via `og-ffi` first with CLI fallback.

## Windows Packaging & CI Reliability
- **Native MSVC Launcher + Inno Setup 6 Installer** (`packaging/build_windows_exe.ps1`, `packaging/opengacha.iss`): Replaced the unstripped MinGW self-extracting wrapper (which embedded a 20 MB ZIP inside `.rsrc` and triggered ML false positives) with a natively compiled MSVC `/O2 /MT` `OpenGacha.exe` launcher packaged in a clean user-scope Inno Setup 6 installer (`%LOCALAPPDATA%\Programs\OpenGacha`, Start Menu shortcut, clean uninstaller).
- **MSVC Static CRT Rust Builds** (`.cargo/config.toml`, `crates/og-acl/build.rs`): Windows `x86_64-pc-windows-msvc` builds enable `+crt-static` and `static_crt(true)` so binaries run without installing external VC++ or MinGW runtime DLLs.
- **Embedded PE `VERSIONINFO` Resources** (`crates/og-cli/build.rs`, `crates/og-ffi/build.rs`): Added product metadata to `opengacha-rs.exe` and `opengacha_ffi.dll`.
- **Automated PE/Section/Overlay Gates** (`packaging/build_windows_exe.ps1`): Release builds reject any import matching `vcruntime140`, `msvcp140`, `libstdc++`, `libgcc`, or `libwinpthread`, plus GNU debug sections and trailing overlays on `OpenGacha.exe`, and run a silent install/uninstall smoke test.
- **`run.bat` CRLF & Comment Fix**: Normalized packaged `run.bat` to Windows CRLF line endings and replaced an unescaped `&` in a `rem` comment that caused `cmd.exe` misparsing.
- **VirusTotal v3 Scanning & CI Verification** (`.github/workflows/release.yml`, `.github/workflows/ci.yml`): Automated VirusTotal report links appended to releases and added a `rust-verify` (`cargo test --workspace`) CI job.

## Endfield & Studio QoL
- **Auto-Detect Endfield Installs** (`openendfield/settings.py`, `openendfield/gui.py`): Added Windows Registry + common-path scanning (`scan_existing_endfield_installs` / `auto_detect_endfield_game_root`) and an `Auto-Detect` button in Endfield settings.
- **Non-Blocking Catalog Rebuild & Cancellable Runner** (`openendfield/gui.py`): Upgraded the Endfield catalog dialog to `QThread` + progress bar + live log + Cancel, and hardened `_run_rs` with UTF-8 decoding, no-window creation flags, and `cancel_ev` termination (`rc=130`).
- **Full Animation Export**: Removed the `anims[:1]` cap in Endfield primary tasks so all animation bundles are exported.
- **Launcher & Shortcut Polish** (`opengacha/launcher_gui.py`, `openzenless/gui.py`): Elided long game-card subtitles, displayed auto-detected `DIR //` roots for ZZZ/HSR/Endfield, and added `Ctrl+Shift+O` (open export folder) and `Ctrl+Shift+R` (reload catalog), documented in `F1`.

## Codebase Organization
- Split 1,479 lines of Endfield CLI subcommands from `crates/og-cli/src/main.rs` into `crates/og-cli/src/cmd_endfield.rs`.
- Extracted `openendfield/settings.py` from `openendfield/gui.py` (re-exported for compatibility) and updated `branch_manifest.json`, `AGENT.md`, and `docs/WINDOWS_CODE_SIGNING.md`.

## Downloads
- `OpenGacha-2.7.0-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.7.0-x86_64.exe` (Windows x86_64 user-scope Inno Setup 6 installer, native MSVC `/MT` `OpenGacha.exe` + static-CRT Rust binaries, PE `VERSIONINFO`, 0 external CRT/MinGW runtime DLLs)
- `SHA256SUMS.txt`
