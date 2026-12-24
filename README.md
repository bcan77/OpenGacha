<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/OpenGacha_Header.png" />
    <source media="(prefers-color-scheme: light)" srcset="assets/OpenGacha_Header_B.png" />
    <img src="assets/OpenGacha_Header.png" alt="OpenGacha — Multi-Game Asset Explorer &amp; Exporter" width="440" />
  </picture>

  <h3>Multi-game asset explorer, native 3D viewer, and batch exporter for HoYoverse &amp; Unity titles.</h3>

  <p>
    Browse encrypted game containers, inspect rigged models and animations on the GPU, play and decode Wwise audio,
    pull assets directly from official CDNs or Android devices, and export production-ready files powered by a shared,
    zero-.NET <strong>native Rust engine</strong> (<code>opengacha-rs</code>).
  </p>

  <p>
    <a href="https://github.com/bcan77/OpenGacha/releases">
      <img src="https://img.shields.io/badge/Version-v2.4.0-F5D800?style=for-the-badge&labelColor=0B0C0F" alt="Version v2.4.0" />
    </a>
    <img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20Windows-111318?style=for-the-badge" alt="Platforms Linux and Windows" />
    <img src="https://img.shields.io/badge/Rust%20Engine-Phases%201%E2%80%9310-DEA584?style=for-the-badge&logo=rust&logoColor=white" alt="Rust Engine Phases 1 to 10" />
    <img src="https://img.shields.io/badge/Python-3.10%2B%20%7C%20PySide6-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ PySide6" />
    <img src="https://img.shields.io/badge/Blender-.blend%20%2F%20.glb-EA7600?style=for-the-badge&logo=blender&logoColor=white" alt="Blender Export" />
    <a href="LICENSE">
      <img src="https://img.shields.io/badge/License-Apache%202.0-8B5CF6?style=for-the-badge" alt="Apache 2.0 License" />
    </a>
  </p>

  <p>
    <a href="#supported-games">Supported Games</a> •
    <a href="#screenshots">Screenshots</a> •
    <a href="#core-features">Core Features</a> •
    <a href="#native-rust-engine">Rust Engine</a> •
    <a href="#benchmarks">Benchmarks</a> •
    <a href="#cli-usage">CLI</a> •
    <a href="#installation--quick-start">Quick Start</a> •
    <a href="docs/USER_GUIDE.md">User Guide</a>
  </p>
</div>

---

## Supported Games

OpenGacha uses a **single launcher with modular game studios** backed by one shared Rust binary (`opengacha-rs`). Each game keeps isolated settings, asset indexes, caches, and export folders.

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
        <sub><code>zzz</code> · 🟢 <strong>STUDIO AVAILABLE</strong></sub>
      </p>
      <p>Full extraction studio: characters, Bangboo, bosses, NPCs, W-Engines, props, maps with lighting, VFX bundles, UI sprite packs, Spine 2D, Wwise audio, TextMap/Subtitles, shaders, and native 3D preview.</p>
      <p><sub><strong>Containers:</strong> <code>mhy1</code> / <code>mhy0</code> <code>.blk</code> · Wwise <code>.pck</code> / <code>.bnk</code></sub></p>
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
        <sub><code>hsr</code> · 🟢 <strong>STUDIO AVAILABLE</strong></sub>
      </p>
      <p>Schema v3 categorized studio matching ZZZ's browsing workflow: Characters, Monsters, NPCs, Weapons (Light Cones &amp; Relics), Stages grouped by world, UI packs, Props, Effects, Story, and Audio — with portraits, Windows auto-detection, rigged GLB export, and WAV audio extraction.</p>
      <p><sub><strong>Containers:</strong> <code>UnityFS</code> / <code>ENCR</code> <code>.block</code> / <code>.asb</code> · Wwise <code>.pck</code> / <code>.bnk</code></sub></p>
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
      <p>CLI profile and PC/Android directory resolver implemented in <code>og-core</code>; dedicated GUI studio planned.</p>
      <p><sub><strong>Containers:</strong> <code>mhy1</code> <code>.blk</code> · Wwise <code>.pck</code> / <code>.bnk</code></sub></p>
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
      <p>CLI profile and PC/Android directory resolver implemented in <code>og-core</code>; dedicated GUI studio planned.</p>
      <p><sub><strong>Containers:</strong> <code>UnityFS</code> · Wwise <code>.pck</code> / <code>.bnk</code></sub></p>
    </td>
  </tr>
</table>

Standard **UnityFS** bundles (`.unity3d`, `.bundle`, `.ab`) are also supported directly via `opengacha-rs --game unity`. New titles plug in through a `game_module.json` descriptor plus an adapter in `crates/og-core/src/games/<id>/`.

---

## Screenshots

<p align="center">
  <a href="docs/screenshots/launcher.png">
    <img src="docs/screenshots/launcher.png" alt="OpenGacha Launcher showing registered games, component installer, and studio launch controls" width="100%" />
  </a>
  <br/>
  <sub><strong>Launcher Hub</strong> — game registry, on-demand module and tool deployment, and one-click studio launch.</sub>
</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/basic_mode.png">
        <img src="docs/screenshots/basic_mode.png" alt="Zenless Zone Zero Basic Mode character catalog with portraits and export inspector" width="100%" />
      </a>
      <br/>
      <sub><strong>ZZZ Basic Mode</strong> — curated catalog with portraits, outfits, category filters, and direct export controls.</sub>
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/advanced_mode.png">
        <img src="docs/screenshots/advanced_mode.png" alt="Zenless Zone Zero Archives Mode showing bundle tree, Wwise audio browser, and inspector" width="100%" />
      </a>
      <br/>
      <sub><strong>ZZZ Archives Mode</strong> — container tree, raw asset inspection, Wwise WEM/PCK browser, and property pane.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/viewer_3d.png">
        <img src="docs/screenshots/viewer_3d.png" alt="Built-in OpenGL 3D Viewer rendering a rigged character with toon shading, skybox, and animation timeline" width="100%" />
      </a>
      <br/>
      <sub><strong>Native GPU 3D Viewer</strong> — bone skinning, facial morphs, toon presets, skybox dome, weapon attachment, and camera tracking.</sub>
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/hsr_studio.png">
        <img src="docs/screenshots/hsr_studio.png" alt="Honkai: Star Rail Studio showing categorized sidebar, asset index, and export panel" width="100%" />
      </a>
      <br/>
      <sub><strong>Honkai: Star Rail Studio</strong> — Schema v3 categories, collapsible stage/UI trees, search, portraits, and isolated HSR config.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/batch_export.png">
        <img src="docs/screenshots/batch_export.png" alt="Batch Export dialog with asset type selection, worker count, and format options" width="100%" />
      </a>
      <br/>
      <sub><strong>Batch Export</strong> — queued multi-asset export across models, textures, audio, animations, and data files.</sub>
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/game_sources.png">
        <img src="docs/screenshots/game_sources.png" alt="Game Sources configuration supporting local PC/Android builds and HoYoverse CDN downloads" width="100%" />
      </a>
      <br/>
      <sub><strong>Game Sources</strong> — local PC/Android folders, Windows auto-detection, ADB pull, and on-demand CDN streaming.</sub>
    </td>
  </tr>
</table>

---

## Core Features

- **Unified Launcher &amp; Modular Installer** — install only the game modules and shared `opengacha-rs` engine you need. Optional external tools (`AnimeStudio.CLI`, `vgmstream-cli`, `Blender 4.2 LTS`, `ADB`) can be installed or removed from the Storage Manager.
- **Native Rigged 3D Export** — parallel mesh, texture, material, and animation extraction to deterministic `.glb` (glTF 2.0), `.obj`, `.anim`, `.png`, `.json`, `.shader`, and rigged `.blend` (via optional Blender conversion). Cross-CAB `SeparateMesh` skeleton healing keeps detached outfits, hair, and weapons bound cleanly.
- **Built-In OpenGL 3D Viewer** — lazy-loaded `QOpenGLWidget` with zero WebEngine overhead. Supports GPU skeletal skinning, blend-shape morph targets, toon shading presets, camera auto-tracking, skybox domes, weapon toggles, and Safe Mode (`--safe-gl`) fallback for VM/legacy drivers.
- **Honkai: Star Rail Studio (Schema v3)** — parallel Rust asset indexer collapsing 54K+ UI sprite paths into grouped packs, separating mesh-bearing 3D assets from animation/data folders, organizing Stages by chapter/world, and precomputing `player_body_types`, `emotion_blocks`, `common_anim_blocks`, and `portrait_icon_blocks` so Python never re-scans raw JSONL files.
- **Wwise Audio Pipeline** — native `.pck` / `.bnk` unpacking, `.ozam` path mapping, and pure-Rust `.wem → .wav` decoding (Vorbis `0xFFFF`, PCM, IMA/Extensible ADPCM) with parallel batch extraction and built-in playback preview.
- **HoYoverse CDN, Sophon &amp; Patch Diffing** — on-demand streaming from official CDN endpoints with voice/language selection, parallel RFC 1321 MD5 chunk verification, raw Sophon protobuf decoding, and native `Res.dat` diffing between game updates.
- **Android ADB &amp; Localization** — pull asset bundles directly from connected Android devices, browse 439K+ FlatBuffer `TextMap` / subtitle entries, and export `.json`, `.txt`, or `.srt`.
- **Per-Game Isolation &amp; Hardened Packaging** — separate config/cache/output paths (`~/.config/opengacha/games/<id>.json` or `%APPDATA%\opengacha\games\<id>.json`), Windows Registry install detection, atomic file replacement with sharing-violation retries, SHA-256 verified self-updates with rollback, opt-in telemetry (`DO_NOT_TRACK=1` disables all events), and zero-DLL static Windows cross-builds.

---

## Architecture

```mermaid
flowchart TB
    L["MainLauncher<br/>opengacha/ · Registry · Installer · Packaging"] --> R["opengacha-rs<br/>og-acl · og-core · og-cli"]
    L --> Z["Zenless Zone Zero<br/>openzenless/ · og-core::games::zzz"]
    L --> H["Honkai: Star Rail<br/>openhkrpg/ · og-core::games::hsr"]
    L -.-> F["Future Modules<br/>Genshin Impact · Honkai Impact 3rd"]
    R --> Z
    R --> H
    R -.-> F
```

See [branch_manifest.json](branch_manifest.json) for file ownership and [docs/BRANCHES.md](docs/BRANCHES.md) for the multi-branch workflow.

---

## Native Rust Engine

`opengacha-rs` is a 3-crate Cargo workspace (`og-acl`, `og-core`, `og-cli`) implementing Phases 1–10 with zero runtime dependency on .NET or Wine:

| Phase / Subsystem | Module | What It Replaces / Provides |
| :--- | :--- | :--- |
| **Containers &amp; Crypto** | `bundle.rs`, `mhy.rs`, `games/hsr/` | `UnityFS` (head/tail `blocksInfo`, parallel LZ4/LZ4HC), `mhy0`/`mhy1`, and HSR `ENCR` containers |
| **Unity Asset Export** | `unity.rs`, `texture.rs`, `mesh.rs` | `Texture2D` (in-place row flip), `Sprite`, `Material`, `Shader` (ShaderLab), `TextAsset` (O(1) single-object parse), `Font`, deterministic rigged `.glb`/`.obj` export with parallel texture/mesh/anim decode |
| **Animation (ACL v1/v2)** | `og-acl`, `anim.rs` | Statically linked C++ HoYo ACL v1/v2 decompression (zero MinGW DLLs), `Streamed`/`Dense`/`Constant` curves, YAML `.anim` export, parallel `BlendShape` name collection |
| **Wwise Audio** | `containers.rs`, `audio_decode.rs`, `games/zzz/audio_map.rs` | AKPK `.pck` / `.bnk` parsing, `.ozam` hash mapping, parallel `.wem → .wav` PCM16 decoding |
| **Lighting &amp; Indexers** | `indexer.rs`, `lighting.rs` | Parallel Rayon `dump-index` JSONL scanner and `Light` / `RenderSettings` extraction |
| **Phase 6 — HSR Schema v3 Map** | `games/hsr/map.rs` | Parallel chunked JSONL → `hsr_asset_map.json` builder (`33.0 MB → 6.7 MB` map output) |
| **Phase 7 — `.anim` Binary Parser** | `anim_parse.rs` | Streaming Unity YAML `.anim` → compact binary `OGANIM01` for fast 3D viewer loading |
| **Phase 8 — Hash, `Res.dat` &amp; Sophon** | `hash.rs`, `games/zzz/res_dat.rs`, `sophon.rs` | Zero-dep RFC 1321 MD5, XXH64, Wwise FNV-1, `diff-res-dat`, Sophon protobuf JSON, parallel `sophon verify` |
| **Phase 9 — Parallel VFX Scanner** | `games/zzz/vfx.rs` | Parallel Rayon newline-chunked `Eff_*` / `AnimatorEventPattern_*_Effect` scanner + raw Transform/ParticleSystem parsers |
| **Phase 10 — GLB Pre-Decoder** | `glb_loader.rs` | Parallel glTF 2.0 / GLB scene + PNG pre-decoder (`OGSCEN01`) feeding the 3D viewer |

---

## Benchmarks

Measured locally on real game files (`release` builds, multi-core Linux host). All individual file exports verified **byte-for-byte identical (SHA-256)** against `v2.3.1` (`dea354d`).

| Workload | Baseline | Optimized (`v2.4.0`) | Speedup | Parity |
| :--- | ---: | ---: | ---: | :--- |
| **Phase 7** — `parse-anim` (91.96 MB YAML `.anim` → `OGANIM01`) | `2.115 s` | `0.235 s` | **9.01×** | `max_delta = 0.00e+00` |
| **Phase 8** — Parallel MD5 (`120` `.block` files, 801 MB) | `15.431 s` | `0.842 s` | **18.33×** | Exact RFC 1321 digest |
| **Phase 8** — `sophon --json` manifest decode | `2.42×` slower | — | **2.42×** | Exact JSON parity |
| **Phase 9** — `scan-vfx` (144.2 MB OZ JSONL) | Python scan | Parallel Rayon | **2.22×** | Exact set parity |
| **Phase 10 + Viewer** — `Base_Zone_N101.glb` (1,023 submeshes, 48 tex) | `4.80 s` (Py) / `3.82 s` (v1) | `0.85–0.98 s` | **4.9–5.6×** | `py_post`: `3.18 s → 0.32 s` |
| **Phase 6** — `build-asset-map --from-jsonl` (388.7 MB JSONL) | `3.498 s` (seq) | `1.061 s` (par) | **3.30×** | 5,969/5,969 entries match* |
| **GLB Export** — HSR `Firefly` (individual + 281 MB scene) | `12.714 s` (`v2.3.1`) | `8.629 s` | **1.47×** | 268/268 files SHA-256 + GLB `diffs=[]` |
| **GLB Export** — HSR `Firefly.glb` scene-only | `7.674 s` (`v2.3.1`) | `4.483 s` | **1.71×** | Deterministic SHA-256 across runs |
| **GLB Export** — HSR `Base_Zone N101` (32 `.block`s + 63 MB scene) | `43.038 s` (`v2.3.1`) | `24.619 s` | **1.75×** | 3,384/3,384 files SHA-256 + GLB `diffs=[]` |
| **Wwise Audio** — `Music21.pck` (43.6 MB, `.wem → .wav`) | `3.176 s` (`v2.3.1`) | `1.947 s` | **1.63×** | 34/34 `.wav` SHA-256 |
| **TextAsset / Material** — `convert` mode (149 objects) | `2.844 s` (`v2.3.1`) | `1.808 s` | **1.57×** | 149/149 SHA-256 (`convert`/`raw`/`json`) |

<sub>\*All 5,969 entries and metadata maps match identically; 361 entries capped at 64 preview CAB strings differ only in which 64 CAB names were kept by the cap. Scene `.glb` files in `v2.3.1` had non-deterministic `HashMap` node traversal order; `v2.4.0` outputs identical SHA-256 hashes on repeated runs while matching all nodes, meshes, materials, embedded PNG bytes, skins, and animation tracks (`diffs=[]`).</sub>

---

## CLI Usage

```bash
# Launcher & headless module installation
python3 opengacha.py games --json
python3 opengacha.py install-game zzz
python3 opengacha.py install-game hsr

# Inspect containers across supported profiles
./target/release/opengacha-rs games --json
./target/release/opengacha-rs --game hsr bundle-list /path/to/StarRail/Asb/Windows/file.block --objects
./target/release/opengacha-rs --game unity bundle-unpack /path/to/bundle.unity3d --out ./unpacked

# Export individual assets + deterministic rigged scene GLB
./target/release/opengacha-rs --game hsr export --blk-list blocks.txt \
  --out ./out --types Texture2D,Material,AnimationClip,Mesh \
  --scene --scene-out ./out/Character.glb --skip-proxies

# Build Schema v3 HSR Asset Map from raw JSONL or directly from .block files
./target/release/opengacha-rs --game hsr build-asset-map /path/to/StarRail \
  --from-jsonl hsr_index.jsonl --out hsr_asset_map.json

# Wwise audio extraction + parallel PCM16 WAV decode
./target/release/opengacha-rs --game hsr pck-extract /path/to/Music21.pck --out ./audio --wav
./target/release/opengacha-rs wem-decode ./raw_wems --out ./wavs

# Pre-decode GLB / YAML .anim for fast inspection, scan VFX, diff Res.dat, verify Sophon chunks
./target/release/opengacha-rs decode-glb model.glb --out model.ogscene --max-tex-dim 0
./target/release/opengacha-rs parse-anim idle.anim --out idle.oganim
./target/release/opengacha-rs scan-vfx oz_index_records.jsonl --json
./target/release/opengacha-rs diff-res-dat old_Res.dat new_Res.dat --json
./target/release/opengacha-rs sophon manifest.pb --json
./target/release/opengacha-rs sophon verify --root ./cdn_dir --jobs files.tsv
```

Full CLI reference: [docs/CLI.md](docs/CLI.md).

---

## Installation & Quick Start

### Prebuilt Releases

- **Windows** — download `OpenGacha-2.4.0-x86_64.exe` from [Releases](https://github.com/bcan77/OpenGacha/releases), or run `run.bat` from source. The cross-compiled `opengacha-rs.exe` statically links C++/pthread runtimes with **0 MinGW DLL dependencies** (system/UCRT DLLs only).
- **Linux** — run the AppImage from Releases, or launch directly from source:

```bash
python3 opengacha.py
```

### Build from Source

```bash
# Run Rust & Python test suites
cargo test --workspace
python3 -m unittest discover -s tests

# Compile native Rust engine (Linux + Windows GNU cross-compile)
cargo build --release -p og-cli
cargo build --release --target x86_64-pc-windows-gnu -p og-cli

# Build release packages
./packaging/build_appimage.sh 2.4.0
./packaging/build_windows_exe.sh 2.4.0
```

---

## Documentation

- [User Guide](docs/USER_GUIDE.md) — first-run setup, local/CDN/ADB sources, 3D viewer controls, troubleshooting
- [CLI Reference](docs/CLI.md) — Python & Rust command options
- [Branch Topology](docs/BRANCHES.md) — `MainLauncher`, `ZenlessZoneZero`, `HonkaiStarRail` ownership
- [Windows Code Signing](docs/WINDOWS_CODE_SIGNING.md) — Authenticode & packaging notes
- [Changelogs](docs/changelogs/) — release notes (`v2.0.0`–`v2.4.0`, latest: [v2.4.0](docs/changelogs/PATCH_NOTES_v2.4.0.md))

---

<div align="center">
  <img src="assets/OpenGacha_AppLogo.png" width="64" alt="OpenGacha app icon" />
  <br/>
  <sub>Built for asset research, modding, and preservation. OpenGacha is not affiliated with HoYoverse or miHoYo.<br/>
  Licensed under <a href="LICENSE">Apache 2.0</a>.</sub>
</div>
