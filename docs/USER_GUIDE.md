# OpenGacha User Guide

Unified guide for **OpenGacha** (Zenless Zone Zero & Honkai: Star Rail) covering installation, game sources, the Studio GUI, and mobile extraction.

---

## 1. Quick Start

### Windows
1. Download `OpenGacha-<version>-x86_64.exe` from GitHub Releases and run it.
2. The launcher installs dependencies and launches **OpenGacha** with zero terminal windows.
3. Choose **Zenless Zone Zero** or **Honkai: Star Rail**, point it at your game install (or click **Auto-Detect**), or select **HoYoverse CDN** mode.

### Linux
1. Run `OpenGacha-<version>-x86_64.AppImage` (or `bash run.sh` from source).
2. Python 3.12+, PySide6, and the native `opengacha-rs` engine are bundled or bootstrapped automatically.

### First-Time Indexing
- **ZZZ**: Use the prebuilt index or rebuild directly via `opengacha-rs` (zero Wine/.NET needed).
- **HSR**: Click **Build Asset Map** inside HSR Studio; Schema v3 builds a compact, ZZZ-style catalog (`Characters`, `Enemies & Bosses`, `NPCs`, `Light Cones & Weapons`, `Props & World Objects`, `Maps & Stages`, `VFX & Particles`, `UI & Sprites`, `Audio & Voices`, `Story & Cutscenes`, `Fonts, Shaders & Data`) in a single parallel Rust pass.

---

## 2. Game Sources (PC Local & On-Demand CDN)

### Local PC Install
- **Windows Registry / HoYoPlay Auto-Detect**: Both ZZZ and HSR automatically scan HoYoPlay/Cognosphere registry entries and common drive paths (`C:`–`H:`).
- **Isolated Settings**: ZZZ and HSR store settings independently (`~/.config/opengacha/games/hsr.json` for HSR) so switching games never overwrites paths.

### On-Demand HoYoverse CDN
- Choose **Download from HoYoverse CDN** in Game Sources for either ZZZ or HSR.
- Select region (**Global / CN**) and voice pack language.
- Parallel Rust MD5 verification (`sophon verify`) checks already-downloaded files at disk speed.

---

## 3. Studio GUI Overview

Both ZZZ and HSR share the exact same Endfield-styled `BlkExplorerWindow` layout:
- **01 BASIC**: Categorized asset browser with circular portraits, green exported checkmarks, collapsible families (character skins, world-organized maps, props, UI sprite packs), sub-category filters, and `Ctrl+F` / `Ctrl+K` Quick Jump.
- **02 ARCHIVES**: Raw `.blk`/`.block`/`.asb`/`.pck`/`.bnk` tree browser and Wwise audio inspector.
- **03 3D STUDIO**: Real-time OpenGL viewer with toon presets, camera lock/follow, skybox, bone skinning, animation timeline (`.anim` decoded via Rust `.oganim` v1), and fast `.glb` loading (Rust `.ogscene` v1). Safe GL 1.1 fallback activates automatically on VMs without hardware GPU drivers.
- **Export Queue**: Click the queue indicator to inspect active/queued background jobs.
- **Tools / Storage / Diagnostics**: Manage optional components (Blender, vgmstream, ADB, legacy AnimeStudio), clear caches, inspect logs, and control telemetry opt-in/out.

---

## 4. Mobile Extraction (Android / ADB)

1. Enable **USB Debugging** on your Android device and connect via USB.
2. Open **Game Sources → Android (ADB)** in OpenGacha (installs `platform-tools` automatically if missing).
3. Pull game bundles directly from `com.HoYoverse.Nap` (ZZZ) or `com.HoYoverse.hkrpgoversea` (HSR) into your local workspace.
4. Use **Build Asset Map** after pulling to index the imported containers.

For CLI flags and automation, see [CLI.md](CLI.md). For branch layout, see [BRANCHES.md](BRANCHES.md). For Windows signing, see [WINDOWS_CODE_SIGNING.md](WINDOWS_CODE_SIGNING.md).
