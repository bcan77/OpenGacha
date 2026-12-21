<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/OpenGacha_Header.png" />
    <source media="(prefers-color-scheme: light)" srcset="assets/OpenGacha_Header_B.png" />
    <img src="assets/OpenGacha_Header.png" alt="OpenGacha — Multi-Purpose Asset Explorer &amp; Exporter" width="440" />
  </picture>

  <h3>OpenIV-style multi-game asset studio for HoYoverse &amp; Unity titles.</h3>

  <p>
    Browse, preview in native 3D, and export models, textures, audio, animations, maps, and game data.<br/>
    Built on a low-RAM <strong>Arknights: Endfield</strong> industrial-tactical UI and a shared, zero-dependency
    <strong>Rust engine</strong> (<code>opengacha-rs</code>) — no .NET, no Wine, no bloat.
  </p>

  <p>
    <a href="https://github.com/bcan77/OpenGacha/releases">
      <img src="https://img.shields.io/badge/Version-v2.3.1-F5D800?style=for-the-badge&labelColor=0B0C0F" alt="Version v2.3.1" />
    </a>
    <img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20Windows-111318?style=for-the-badge" alt="Platforms Linux and Windows" />
    <img src="https://img.shields.io/badge/Rust%20Engine-Native%20%C2%B7%20Zero--.NET-DEA584?style=for-the-badge&logo=rust&logoColor=white" alt="Native Rust Engine" />
    <img src="https://img.shields.io/badge/Python-3.10%2B%20%7C%20PySide6-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ PySide6" />
    <img src="https://img.shields.io/badge/Blender-.blend%20%2F%20.glb-EA7600?style=for-the-badge&logo=blender&logoColor=white" alt="Blender Export" />
    <a href="LICENSE">
      <img src="https://img.shields.io/badge/License-Apache%202.0-8B5CF6?style=for-the-badge" alt="Apache 2.0 License" />
    </a>
  </p>

  <p>
    <a href="#supported-titles">Supported Titles</a> •
    <a href="#screenshots">Screenshots</a> •
    <a href="#highlights">Highlights</a> •
    <a href="#architecture">Architecture</a> •
    <a href="#opengacha-rs-native-rust-engine">Rust Engine</a> •
    <a href="#zenless-zone-zero-studio">ZZZ Studio</a> •
    <a href="#quick-start--cli">Quick Start</a> •
    <a href="#updates--diagnostics">Updates &amp; Diagnostics</a> •
    <a href="PATCH_NOTES_v2.3.1.md">Patch Notes</a>
  </p>
</div>

---

## Supported Titles

OpenGacha is a **single launcher, many games** studio. Each title plugs in through a game module + shared native Rust engine, so every game gets its own isolated settings, catalog, and output folder.

<table>
  <tr>
    <td width="50%" valign="top">
      <p align="center">
        <img src="assets/games/zzz_icon.png" width="64" alt="Zenless Zone Zero" align="middle" />
        &nbsp;&nbsp;
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/zzz_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/zzz_logo_B.png" />
          <img src="assets/games/zzz_logo.png" width="180" alt="Zenless Zone Zero logo" align="middle" />
        </picture>
        <br/>
        <sub><code>zzz</code> · 🟢 <strong>AVAILABLE</strong></sub>
      </p>
      <p><strong>Full Studio</strong> — 3D models, maps, VFX, UI sprites, Spine 2D, audio, TextMap &amp; native 3D Viewer.</p>
      <p><sub><strong>Containers:</strong> <code>mhy1</code> <code>.blk</code> · Wwise <code>.pck</code>/<code>.bnk</code></sub></p>
    </td>
    <td width="50%" valign="top">
      <p align="center">
        <img src="assets/games/hsr_icon.png" width="64" alt="Honkai: Star Rail" align="middle" />
        &nbsp;&nbsp;
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/hsr_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/hsr_logo_B.png" />
          <img src="assets/games/hsr_logo.png" width="180" alt="Honkai: Star Rail logo" align="middle" />
        </picture>
        <br/>
        <sub><code>hsr</code> · 🟢 <strong>AVAILABLE</strong> · v2.2.0</sub>
      </p>
      <p><strong>3-Pane Explorer Studio</strong> — auto-sorted categories, isolated settings, local/CDN sources, GLB &amp; WAV export.</p>
      <p><sub><strong>Containers:</strong> <code>UnityFS</code> <code>.asb</code>/<code>.block</code> · Wwise <code>.pck</code>/<code>.bnk</code></sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <p align="center">
        <img src="assets/games/genshin_icon.png" width="64" alt="Genshin Impact" align="middle" />
        &nbsp;&nbsp;
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/genshin_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/genshin_logo_B.png" />
          <img src="assets/games/genshin_logo.png" width="180" alt="Genshin Impact logo" align="middle" />
        </picture>
        <br/>
        <sub><code>genshin</code> · 🔵 <strong>ENGINE-READY</strong></sub>
      </p>
      <p><strong>Rust profile + PC/Android layout resolver live</strong> — dedicated Studio module on the roadmap.</p>
      <p><sub><strong>Containers:</strong> <code>mhy1</code> <code>.blk</code> · Wwise <code>.pck</code>/<code>.bnk</code></sub></p>
    </td>
    <td width="50%" valign="top">
      <p align="center">
        <img src="assets/games/hi3_icon.png" width="64" alt="Honkai Impact 3rd" align="middle" />
        &nbsp;&nbsp;
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/hi3_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/hi3_logo_B.png" />
          <img src="assets/games/hi3_logo.png" width="180" alt="Honkai Impact 3rd logo" align="middle" />
        </picture>
        <br/>
        <sub><code>hi3</code> · 🔵 <strong>ENGINE-READY</strong></sub>
      </p>
      <p><strong>Rust profile + PC/Android layout resolver live</strong> — dedicated Studio module on the roadmap.</p>
      <p><sub><strong>Containers:</strong> <code>.wmv</code>/<code>UnityFS</code> · Wwise <code>.pck</code>/<code>.bnk</code></sub></p>
    </td>
  </tr>
</table>

**Generic UnityFS** (`unity`) is also 🟢 **available** today — inspect &amp; unpack standard `.unity3d` / `.bundle` / `.ab` bundles directly with `opengacha-rs --game unity`.

> **Engine vs. Studio:** "Engine-ready" profiles can be used today through the native CLI (`opengacha-rs --game <id> ...`) for containers the engine supports. Dedicated UI modules ship when a title graduates to **Available**.

Future game branches auto-register via `game_module.json` — drop in a module package and a `crates/og-core/src/games/<id>/` adapter and it appears in the launcher.

---

## Screenshots

<p align="center">
  <a href="docs/screenshots/launcher.png">
    <img src="docs/screenshots/launcher.png" alt="OpenGacha Main Launcher — Endfield industrial-tactical hub with target game registry and component deployment" width="100%" />
  </a>
  <br/>
  <sub><strong>OpenGacha Launcher</strong> — Endfield industrial-tactical hub with target game registry, component deployment &amp; one-click studio launch.</sub>
</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/basic_mode.png">
        <img src="docs/screenshots/basic_mode.png" alt="OpenGacha ZZZ Basic Mode — character catalog with portraits, stats and export inspector" width="100%" />
      </a>
      <br/>
      <sub><strong>ZZZ Basic Mode</strong> — curated catalog, portraits, stats, skin variants &amp; one-click export.</sub>
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/advanced_mode.png">
        <img src="docs/screenshots/advanced_mode.png" alt="OpenGacha ZZZ Archives — raw archive tree, Wwise WEM browser and properties panel" width="100%" />
      </a>
      <br/>
      <sub><strong>ZZZ Archives Mode</strong> — raw directories, archive inspector, Wwise WEM browser &amp; properties.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/viewer_3d.png">
        <img src="docs/screenshots/viewer_3d.png" alt="OpenGacha Native 3D Viewer — Zenless Zone Zero character in toon shader with attached weapons, skybox and animation timeline" width="100%" />
      </a>
      <br/>
      <sub><strong>Native GPU 3D Viewer</strong> — toon presets, skybox dome, attached weapons, skeleton overlay &amp; animation timeline.</sub>
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/hsr_studio.png">
        <img src="docs/screenshots/hsr_studio.png" alt="OpenGacha Honkai: Star Rail Studio — 3-pane Endfield layout with categories, asset index and inspector" width="100%" />
      </a>
      <br/>
      <sub><strong>Honkai: Star Rail Studio</strong> — 3-pane Endfield layout, auto-sorted categories &amp; isolated HSR settings.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/batch_export.png">
        <img src="docs/screenshots/batch_export.png" alt="OpenGacha Batch Export — export scope, asset types, worker and conversion options" width="100%" />
      </a>
      <br/>
      <sub><strong>Batch &amp; Pipeline Export</strong> — export whole characters, maps, data packs or full games.</sub>
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/game_sources.png">
        <img src="docs/screenshots/game_sources.png" alt="OpenGacha Game Sources — local PC/Android folder or zero-install on-demand CDN streaming" width="100%" />
      </a>
      <br/>
      <sub><strong>Game Sources</strong> — local PC/Android builds or zero-install on-demand CDN streaming.</sub>
    </td>
  </tr>
</table>

---

## Highlights

- 🎮 **OpenIV-Style Game Hub** — launch into a crisp game selector (`01 // TARGET GAME REGISTRY`), pick a title, install its required components, and jump straight into that game's studio.
- 🧩 **Modular, Installer-First Deployment** — game studios unlock once their module and the shared `opengacha-rs` engine are installed via the launcher UI (`02 // COMPONENT DEPLOYMENT`). Optional tools (`AnimeStudio.CLI`, `vgmstream-cli`, `Blender 4.2 LTS`, `ADB`) install on demand.
- ⚡ **Native Rust Engine** — pure-Rust UnityFS, mhy0/mhy1, ACL v2 animation, Wwise audio decoding, ShaderLab extraction, GLB/OBJ/scene export and a parallel OZ JSONL indexer. No .NET, no Wine.
- 🗂️ **Per-Game Isolation** — every title keeps its own settings, caches, and output folders (e.g. `~/.config/opengacha/games/hsr.json` vs. ZZZ's config). Nothing leaks between games.
- 🎨 **Endfield Industrial-Tactical UI (Low-RAM)** — high-contrast obsidian/graphite surfaces, crisp hairline borders, electric-yellow accents, zero WebEngine bloat, bounded pixmap caches, trimmed UI bitmaps and **lazy 3D Viewer initialization**.
- 🛠️ **Self-Updater &amp; Diagnostics Center** — SHA-256 verified updates with rollback, live offscreen OpenGL 2.1 probing, Safe Mode / Normal restart, automatic `Res.dat` patch diffing, and opt-in telemetry.

---

## Architecture

```mermaid
flowchart TB
    L["MainLauncher<br/>opengacha/ · Endfield UI · Installer · Packaging"] --> R["Shared Native Rust Engine<br/>opengacha-rs (og-acl · og-core · og-cli)"]
    L --> Z["Zenless Zone Zero Module<br/>openzenless/ · crates/og-core/src/games/zzz/"]
    L --> H["Honkai: Star Rail Module<br/>openhkrpg/ · crates/og-core/src/games/hsr/"]
    L -.-> G["Future Modules<br/>Genshin Impact · Honkai Impact 3rd"]
    R --> Z
    R --> H
    R -.-> G
```

- **MainLauncher** — game-agnostic hub, theme, registry, installer, packaging and shared runtime helpers.
- **Game modules** — self-contained packages (`game_module.json` + Python UI + Rust adapter) deployed on demand.
- **Shared engine** — one `opengacha-rs` binary powers every title through `--game <profile>`.

See [branch_manifest.json](branch_manifest.json) for file ownership and [SWITCHOVER_GUIDE.md](SWITCHOVER_GUIDE.md) for branch setup.

---

## `opengacha-rs` Native Rust Engine

| Capability | Status | Details |
| :--- | :--- | :--- |
| **UnityFS + mhy0/mhy1** | ✅ Active | Unified `BundleContainer` (head/tail `blocksInfo`, None &amp; LZ4/LZ4HC parallel decompression) |
| **Multi-Game Profiles** | ✅ Active | `zzz`, `hsr`, `unity` active; `genshin` and `hi3` layouts engine-ready |
| **Parallel OZ Indexer** | ✅ Active | Native `dump-index` replacement for `AS_DUMP_OZ_INDEX` — ~53 blks/s on real ZZZ `.blk` sets, zero Wine/.NET |
| **ACL v2 Animation &amp; GLB/OBJ** | ✅ Active | Statically linked HoYo ACL v2 decompression + glTF 2.0 animations, morph targets &amp; lighting JSON |
| **Native Rigged GLB Export** | ✅ Active | Cross-CAB `SeparateMesh` skeleton healing, material slot alignment, proxy filtering, clip deduplication |
| **Wwise Audio** | ✅ Active | Pure-Rust Vorbis/PCM/ADPCM (`IMA` &amp; `Extensible`) `.wem → .wav`, `.pck` extraction, `.ozam` mapping |
| **ShaderLab &amp; TextMap** | ✅ Active | Native `.shader` extraction, TextMap/Subtitles (`.json`/`.txt`/`.srt`), Fonts, Sprites |
| **Windows Zero-DLL Build** | ✅ Active | `og-acl` statically links `libstdc++.a` &amp; `libwinpthread.a` on `x86_64-pc-windows-gnu` |

---

## Zenless Zone Zero Studio

<p align="center">
  <img src="assets/games/zzz_icon.png" width="56" alt="Zenless Zone Zero" />
  <img src="assets/games/zzz_logo.png" width="180" alt="Zenless Zone Zero logo" />
</p>

Powered by the **OZ v5 Index Snapshot** (`assets/prebuilt_index.zip`) and `opengacha-rs`:

- **3D Models** — 65+ playable Character families, Bangboo, Bosses/Elites/Enemies, NPCs, 108+ named W-Engines, and Props → `.fbx`, rigged `.blend` (with ZZZ Toon Shader), `.glb`, and Animations Only.
- **Worlds &amp; Effects** — playable/overworld maps with streaming layers &amp; `Export Map Lights`, plus combat/loop VFX (`vfx_bundle.json`).
- **2D &amp; Audio** — 15 curated UI Sprite Packs (in-app RGBA/RGB/Alpha gallery &amp; lightbox), Spine 2D rigs, and Wwise `.pck`/`.bnk`/`.wem` audio with built-in preview player.
- **Text &amp; Data** — 439K+ FlatBuffer TextMap &amp; Subtitles browser, Fonts, Shaders, and configs.
- **Data Sources** — local PC/Android folders, on-demand HoYoverse CDN streaming (with voice pack selector), Bulk CDN, and Android ADB.
- **Native GPU 3D Viewer** — lazy-loaded `QOpenGLWidget` with GPU bone skinning, 7 ZZZ toon presets, skybox dome, attached-weapons toggle, and hardened driver/VM compatibility.

### Honkai: Star Rail Studio (v2.2.0)

<p align="center">
  <img src="assets/games/hsr_icon.png" width="56" alt="Honkai: Star Rail" />
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/games/hsr_logo.png" />
    <source media="(prefers-color-scheme: light)" srcset="assets/games/hsr_logo_B.png" />
    <img src="assets/games/hsr_logo.png" width="180" alt="Honkai: Star Rail logo" />
  </picture>
</p>

- **3-Pane Endfield Layout** — `01 CATEGORIES` (Characters, Monsters, NPCs, Weapons &amp; Light Cones, Stages, UI, Audio, Props), `02 ASSET INDEX` with friendly names and search, `03 INSPECTOR` with export actions.
- **Isolated Per-Game Settings** — `~/.config/opengacha/games/hsr.json` (Windows: `%APPDATA%\opengacha\games\hsr.json`), separate CDN region/voice settings and export folder. HSR never reads or writes ZZZ files.
- **Sources** — local Star Rail / Android folders or HoYoverse CDN workspace, with `.asb`/`.block`/`.unity3d`/`.bundle`/`.pck`/`.bnk` detection.
- **Native Exports** — `EXPORT GLB`, `Textures / Mats`, and `EXTRACT WAV` through `opengacha-rs --game hsr`.

---

## Quick Start & CLI

### Run the Launcher

**Linux**

```bash
# From source
python3 opengacha.py

# Or grab a release AppImage
chmod +x OpenGacha-2.3.1-x86_64.AppImage
./OpenGacha-2.3.1-x86_64.AppImage
```

**Windows**

```bat
run.bat
```

Or download `OpenGacha-2.3.1-x86_64.exe` from [Releases](https://github.com/bcan77/OpenGacha/releases).

### CLI

```bash
# List registered games & component readiness
python3 opengacha.py games --json

# Install a game's required components headlessly (module + opengacha-rs)
python3 opengacha.py install-game zzz
python3 opengacha.py install-game hsr

# ZZZ CLI commands transparently through opengacha.py
python3 opengacha.py version --root /path/to/ZZZ
python3 opengacha.py textmap-search "Hollow" --mode subtitles

# Native Rust engine directly
./target/release/opengacha-rs games --json
./target/release/opengacha-rs dump-index --game zzz /path/to/Blocks --out index.jsonl
./target/release/opengacha-rs --game hsr bundle-list /path/to/StarRail/Asb
```

### Build from Source

```bash
# Rust engine (Linux + Windows GNU cross-compile)
cargo test --workspace
cargo build --release
cargo build --release --target x86_64-pc-windows-gnu

# Packaging
./packaging/build_appimage.sh 2.3.1
./packaging/build_windows_exe.sh 2.3.1
```

---

## Updates & Diagnostics

- **In-App Updater** — checks GitHub Releases (`bcan77/OpenGacha`), verifies SHA-256 checksums, stages atomic swaps via `relaunch.py`, and retains `<target>.previous` for one-click rollback.
- **Diagnostics &amp; Repair Center** — live OpenGL 2.1 probe, pre-populated app/setup log tails, Safe Mode / Normal restart (`--safe-gl` / `--no-safe-gl`), and automatic Windows launcher crash reports.
- **Opt-In Telemetry** — disabled until explicitly chosen; `DO_NOT_TRACK=1` disables everything unconditionally.
- **Legacy Compatibility** — `openzenless.py` and `~/.config/openzenless` / `%LOCALAPPDATA%\OpenZenless` directories remain supported automatically.

See [PATCH_NOTES_v2.3.1.md](PATCH_NOTES_v2.3.1.md), [PATCH_NOTES_v2.3.0.md](PATCH_NOTES_v2.3.0.md), [PATCH_NOTES_v2.2.1.md](PATCH_NOTES_v2.2.1.md), [PATCH_NOTES_v2.2.0.md](PATCH_NOTES_v2.2.0.md), and [PATCH_NOTES_v2.1.0.md](PATCH_NOTES_v2.1.0.md) for the full changelogs.

---

<div align="center">
  <img src="assets/OpenGacha_AppLogo.png" width="64" alt="OpenGacha app icon" />
  <br/>
  <sub>Built for the modding &amp; preservation community. OpenGacha is not affiliated with HoYoverse or miHoYo.<br/>
  Licensed under <a href="LICENSE">Apache 2.0</a>.</sub>
</div>
