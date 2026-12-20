<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/OpenGacha_W.png" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/OpenGacha_B.png" />
    <img src="assets/brand/OpenGacha_W.png" alt="OpenGacha — Multi-Purpose Asset Explorer &amp; Exporter" width="640" />
  </picture>

  <h3>OpenIV-style multi-game asset launcher, explorer, audio organizer &amp; native 3D studio.</h3>

  <p>
    Built on a lightweight <strong>Arknights: Endfield</strong> industrial-tactical UI, modular per-game component deployment, and a shared multi-game zero-dependency Rust engine (<code>opengacha-rs</code>). <strong>Zenless Zone Zero</strong> ships active today with parallel branches ready for additional HoYoverse &amp; gacha titles.
  </p>

  <p>
    <a href="https://github.com/bcan77/OpenGacha/releases">
      <img src="https://img.shields.io/badge/Version-v2.0.0-F5D800?style=for-the-badge&labelColor=0B0C0F" alt="Version v2.0.0" />
    </a>
    <img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20Windows-111318?style=for-the-badge" alt="Platforms Linux and Windows" />
    <img src="https://img.shields.io/badge/Rust%20Engine-Phase%204%20(UnityFS%20%2B%20mhy1)-DEA584?style=for-the-badge&logo=rust&logoColor=white" alt="Rust Phase 4" />
    <img src="https://img.shields.io/badge/Python-3.10%2B%20%7C%20PySide6-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ PySide6" />
    <img src="https://img.shields.io/badge/Blender-.blend%20%2F%20.glb-EA7600?style=for-the-badge&logo=blender&logoColor=white" alt="Blender Export" />
    <a href="LICENSE">
      <img src="https://img.shields.io/badge/License-Apache%202.0-8B5CF6?style=for-the-badge" alt="Apache 2.0 License" />
    </a>
  </p>

  <p>
    <a href="#-highlights">Highlights</a> •
    <a href="#-branch-split-architecture">Architecture</a> •
    <a href="#-opengacha-rs-phase-4">Rust Engine</a> •
    <a href="#-zenless-zone-zero-module">ZZZ Module</a> •
    <a href="#-quick-start--cli">Quick Start</a> •
    <a href="#-updates--diagnostics">Updates &amp; Diagnostics</a> •
    <a href="PATCH_NOTES_v2.0.0.md">Patch Notes</a> •
    <a href="SWITCHOVER_GUIDE.md">Switchover Guide</a>
  </p>
</div>

---

## Highlights

- **OpenIV-Style Multi-Game MainLauncher**: Opens directly into a crisp game selector (`01 // TARGET GAME REGISTRY`). Select **Zenless Zone Zero** today; future HoYoverse & gacha game branches auto-register via `game_module.json`.
- **Modular Installer-First Deployment**: Game studios stay locked until their required components (game module + `opengacha-rs` native engine) are deployed through the launcher UI (`02 // COMPONENT DEPLOYMENT`). Optional tools (`AnimeStudio.CLI`, `vgmstream-cli`, `Blender 4.2 LTS`, `ADB`) install on demand.
- **Arknights: Endfield Aesthetic (Low-RAM)**: High-contrast obsidian/graphite surfaces (`#0b0c0f` / `#111318`), crisp 1px structural borders, electric yellow (`#f5d800`) tactical accents, zero WebEngine bloat, 24 MiB `QPixmapCache` cap, 256-item LRU `BoundedPixmapCache`, trimmed/downscaled UI bitmaps, and **lazy 3D Viewer initialization**.
- **Direct Multi-Game Rust Phase 4 (`opengacha-rs`)**: Folded directly into `crates/` (`og-acl`, `og-core`, `og-cli`) — supports `UnityFS`, `mhy0`/`mhy1`, ACL v2 animation, WEM->WAV audio, GLB/OBJ/Scene export, lighting extraction, Sophon protobuf, and a **pure-Rust parallel OZ JSONL indexer** (`dump-index`).
- **In-App Self-Updater & Diagnostics Center**: SHA-256 verified update downloads with rollback, live offscreen OpenGL 2.1 shader probing, Safe Mode / Normal restart controls, automatic What's New `Res.dat` patch diffing, and opt-in telemetry.

---

## Branch-Split Architecture

```mermaid
flowchart TB
    L["MainLauncher Branch<br/>(opengacha/ + Endfield UI + Installer + Packaging)"] --> R["Shared Multi-Game Rust Engine<br/>(crates/og-acl, og-core, og-cli -> opengacha-rs)"]
    L --> Z["ZenlessZoneZero Branch<br/>(game_module.json + openzenless/ + games/zzz)"]
    L -.-> G["Future Branches<br/>(GenshinImpact / HonkaiStarRail / HonkaiImpact3)"]
    R --> Z
    R -.-> G
```

See [branch_manifest.json](branch_manifest.json) for full file ownership and [SWITCHOVER_GUIDE.md](SWITCHOVER_GUIDE.md) for the switchover commands.

---

## `opengacha-rs` Phase 4 (Multi-Game Rust Engine)

| Capability | Status | Details |
| :--- | :--- | :--- |
| **`UnityFS` + `mhy0`/`mhy1`** | Active | Unified `BundleContainer` in `crates/og-core/src/bundle.rs` (head/tail `blocksInfo`, None & LZ4/LZ4HC parallel decompression) |
| **Native OZ Indexer (`dump-index`)** | Active | Drop-in parallel Rayon replacement for `AS_DUMP_OZ_INDEX` (`23.5 blks/s` on 25 real ZZZ `.blk` / 3,163 CABs / 7,683 records in `1.06s`, 0 failures, zero Wine/.NET) |
| **Game Profiles (`--game`)** | Active | `zzz` (active), `unity` (active), plus engine-ready layouts for `genshin`, `hsr`, and `hi3` |
| **ACL v2 Animation & GLB/OBJ** | Active | Statically linked HoYo ACL v2 decompression (`og-acl`) + glTF 2.0 animations, morph targets & lighting JSON |
| **WEM->WAV Audio** | Active | Parallel pure-Rust Wwise Vorbis/PCM/ADPCM decoder |
| **Windows Zero-DLL Build** | Active | `crates/og-acl/build.rs` statically links `libstdc++.a` & `libwinpthread.a` on `x86_64-pc-windows-gnu` |

---

## Zenless Zone Zero Module

Powered by the **OZ v5 Index Snapshot** (`assets/prebuilt_index.zip`) and `opengacha-rs`, the ZZZ Studio covers:
- **3D Models**: 65+ playable Character families, Bangboo, Bosses/Elites/Enemies, NPCs, 108+ named W-Engines, and Props -> `.fbx`, rigged `.blend` (with ZZZ Toon Shader), `.glb`, and Animations Only.
- **Worlds & Effects**: Playable/overworld Maps with streaming layers & `Export Map Lights`, plus combat/loop VFX (`vfx_bundle.json`).
- **2D & Audio**: 15 curated UI Sprite Packs (in-app RGBA/RGB/Alpha gallery & lightbox), Spine 2D rigs, and Wwise `.pck`/`.bnk`/`.wem` audio with native `.ozam` mapping & built-in preview player.
- **Text & Data**: 439K+ FlatBuffer TextMap & Subtitles browser (`.json`/`.txt`/`.srt`), Fonts, Shaders, and configs.
- **Data Sources**: Local PC/Android folders, On-Demand HoYoverse CDN streaming (with voice pack selector), Bulk CDN, and Android ADB.
- **Native GPU 3D Viewer**: Lazy-loaded `QOpenGLWidget` with GPU bone skinning, 7 ZZZ toon presets, skybox dome, attached weapons toggle, and hardened driver/VM compatibility.

---

## Quick Start & CLI

```bash
# Launch the OpenIV-style OpenGacha MainLauncher
python3 opengacha.py

# List registered games & component readiness
python3 opengacha.py games --json

# Install ZZZ required components headlessly (module + opengacha-rs)
python3 opengacha.py install-game zzz

# Open ZZZ CLI commands transparently through opengacha.py
python3 opengacha.py version --root /path/to/ZZZ
python3 opengacha.py textmap-search "Hollow" --mode subtitles

# Run native Rust Phase 4 CLI directly
./target/release/opengacha-rs games --json
./target/release/opengacha-rs dump-index --game zzz /path/to/Blocks --out index.jsonl
```

### Build from Source
```bash
# Rust engine (Linux + Windows GNU cross-compile)
cargo test --workspace
cargo build --release
cargo build --release --target x86_64-pc-windows-gnu

# Packaging
./packaging/build_appimage.sh 2.0.0
./packaging/build_windows_exe.sh 2.0.0
```

---

## Updates & Diagnostics

- **In-App Updater**: Checks GitHub Releases (`bcan77/OpenGacha`), verifies SHA-256 checksums, stages atomic swaps via `relaunch.py`, and retains `<target>.previous` for one-click rollback.
- **Diagnostics & Repair Center**: Live OpenGL 2.1 probe, pre-populated app/setup log tails, Safe Mode / Normal restart (`--safe-gl` / `--no-safe-gl`), and automatic Windows launcher crash reports.
- **Opt-In Telemetry**: Disabled until explicitly chosen; `DO_NOT_TRACK=1` disables everything unconditionally.

Legacy `openzenless.py` and `~/.config/openzenless` / `%LOCALAPPDATA%\OpenZenless` directories remain supported automatically. See [PATCH_NOTES_v2.0.0.md](PATCH_NOTES_v2.0.0.md) for the complete v2.0.0 changelog.
