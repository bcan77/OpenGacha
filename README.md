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
      <img src="https://img.shields.io/badge/Version-v2.7.0-F5D800?style=for-the-badge&labelColor=0B0C0F" alt="Version v2.7.0" />
    </a>
    <img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20Windows-111318?style=for-the-badge" alt="Platforms Linux and Windows" />
    <img src="https://img.shields.io/badge/Rust%20Engine-Phases%201%E2%80%9320%20%2B%20og--ffi-DEA584?style=for-the-badge&logo=rust&logoColor=white" alt="Rust Engine Phases 1 to 20 plus og-ffi" />
    <img src="https://img.shields.io/badge/Python-3.10%2B%20%7C%20PySide6-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ PySide6" />
    <img src="https://img.shields.io/badge/Blender-.blend%20%2F%20.glb-EA7600?style=for-the-badge&logo=blender&logoColor=white" alt="Blender Export" />
    <a href="LICENSE">
      <img src="https://img.shields.io/badge/License-Apache%202.0-8B5CF6?style=for-the-badge" alt="Apache 2.0 License" />
    </a>
  </p>

  <p>
    <a href="https://bcan77.github.io/OpenGacha/"><strong>Website</strong></a> •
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
    <td width="33%" valign="top">
      <p align="center">
        <img src="assets/games/zzz_icon.png" width="60" alt="Zenless Zone Zero" align="middle" />
        <br/><br/>
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/zzz_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/zzz_logo_B.png" />
          <img src="assets/games/zzz_logo.png" width="160" alt="Zenless Zone Zero logo" />
        </picture>
        <br/>
        <sub><code>zzz</code> · 🟢 <strong>STUDIO AVAILABLE</strong></sub>
      </p>
      <p>Characters, Bangboo, bosses, NPCs, W-Engines, lit maps, VFX bundles, UI sprites, Spine 2D, Wwise audio, TextMap/Subtitles, shaders, and native 3D preview.</p>
      <p><sub><strong>Containers:</strong> <code>mhy1</code> / <code>mhy0</code> <code>.blk</code> · Wwise <code>.pck</code> / <code>.bnk</code></sub></p>
    </td>
    <td width="33%" valign="top">
      <p align="center">
        <img src="assets/games/hsr_icon.png" width="60" alt="Honkai: Star Rail" align="middle" />
        <br/><br/>
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/hsr_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/hsr_logo_B.png" />
          <img src="assets/games/hsr_logo.png" width="150" alt="Honkai: Star Rail logo" />
        </picture>
        <br/>
        <sub><code>hsr</code> · 🟢 <strong>STUDIO AVAILABLE</strong></sub>
      </p>
      <p>Schema v3 studio matching ZZZ's workflow: Characters, Monsters, NPCs, Light Cones &amp; Relics, world-grouped Stages, UI packs, portraits, rigged GLB export, and WAV audio.</p>
      <p><sub><strong>Containers:</strong> <code>UnityFS</code> / <code>ENCR</code> <code>.block</code> / <code>.asb</code> · Wwise <code>.pck</code> / <code>.bnk</code></sub></p>
    </td>
    <td width="33%" valign="top">
      <p align="center">
        <img src="assets/games/endfield_icon.png" width="60" alt="Arknights: Endfield" align="middle" />
        <br/><br/>
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/endfield_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/endfield_logo_B.png" />
          <img src="assets/games/endfield_logo.png" width="150" alt="Arknights: Endfield logo" />
        </picture>
        <br/>
        <sub><code>endfield</code> · 🟢 <strong>STUDIO AVAILABLE · PURE RUST</strong></sub>
      </p>
      <p>100% pure-Rust engine and 13-category Studio UI: Operators, Weapons, Enemies, AIC Factory, Interactives, Maps, SparkBuffer tables, ACL v2 animations, and encrypted AKPK audio.</p>
      <p><sub><strong>Containers:</strong> <code>blc</code> v5 (ChaCha20/AES) · Encrypted <code>AKPK</code></sub></p>
    </td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%" valign="top">
      <p align="center">
        <img src="assets/games/genshin_icon.png" width="52" alt="Genshin Impact" align="middle" />
        &nbsp;&nbsp;
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/genshin_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/genshin_logo_B.png" />
          <img src="assets/games/genshin_logo.png" width="150" alt="Genshin Impact logo" align="middle" />
        </picture>
        <br/>
        <sub><code>genshin</code> · 🔵 <strong>ENGINE-READY</strong></sub>
      </p>
      <p>CLI profile and PC/Android directory resolver implemented in <code>og-core</code>; dedicated GUI studio planned.</p>
      <p><sub><strong>Containers:</strong> <code>mhy1</code> <code>.blk</code> · Wwise <code>.pck</code> / <code>.bnk</code></sub></p>
    </td>
    <td width="50%" valign="top">
      <p align="center">
        <img src="assets/games/hi3_icon.png" width="52" alt="Honkai Impact 3rd" align="middle" />
        &nbsp;&nbsp;
        <picture>
          <source media="(prefers-color-scheme: dark)" srcset="assets/games/hi3_logo.png" />
          <source media="(prefers-color-scheme: light)" srcset="assets/games/hi3_logo_B.png" />
          <img src="assets/games/hi3_logo.png" width="135" alt="Honkai Impact 3rd logo" align="middle" />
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
    <img src="docs/screenshots/launcher.png" alt="OpenGacha v2.7.0 Launcher showing ZZZ, HSR, and Arknights: Endfield with official logos and component installer" width="100%" />
  </a>
  <br/>
  <sub><strong>Launcher Hub (v2.7.0)</strong> — ZZZ, HSR, and Arknights: Endfield registry with official icons/wordmarks, on-demand engine deployment, and one-click launch.</sub>
</p>

<p align="center">
  <a href="docs/screenshots/viewer_3d.png">
    <img src="docs/screenshots/viewer_3d.png" alt="Built-in OpenGL 3D Viewer rendering a rigged character with toon shading, skybox, and animation timeline" width="100%" />
  </a>
  <br/>
  <sub><strong>Native GPU 3D Viewer</strong> — bone skinning, facial morphs, toon presets, skybox dome, weapon attachment, and camera tracking.</sub>
</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/endfield_studio.png">
        <img src="docs/screenshots/endfield_studio.png" alt="Arknights: Endfield Studio showing 13 categories, operator portraits, and pure-Rust VFS inspector" width="100%" />
      </a>
      <br/>
      <sub><strong>Arknights: Endfield Studio</strong> — 100% pure-Rust <code>blc v5</code> VFS engine, 13 unified categories, SparkBuffer tables, ACL v2 animations, and operator portraits.</sub>
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/basic_mode.png">
        <img src="docs/screenshots/basic_mode.png" alt="Zenless Zone Zero Basic Mode character catalog with portraits and export inspector" width="100%" />
      </a>
      <br/>
      <sub><strong>ZZZ Basic Mode</strong> — curated catalog with portraits, outfits, category filters, and direct export controls.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/hsr_studio.png">
        <img src="docs/screenshots/hsr_studio.png" alt="Honkai: Star Rail Studio showing categorized sidebar, asset index, and export panel" width="100%" />
      </a>
      <br/>
      <sub><strong>Honkai: Star Rail Studio</strong> — Schema v3 categories, collapsible stage/UI trees, search, portraits, and isolated HSR config.</sub>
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
      <a href="docs/screenshots/batch_export.png">
        <img src="docs/screenshots/batch_export.png" alt="Batch Export dialog with unlocked Workers control and live X/Y progress bar" width="100%" />
      </a>
      <br/>
      <sub><strong>Batch Export (v2.7.0)</strong> — unlocked <code>Workers:</code> concurrency (1–16) across all scopes with live <code>X/Y</code> progress bar and audio map ratio.</sub>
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
    L["MainLauncher<br/>opengacha/ · Registry · Installer · Packaging"] --> R["opengacha-rs<br/>og-acl · og-core · og-cli · og-ffi"]
    L --> Z["Zenless Zone Zero<br/>openzenless/ · og-core::games::zzz"]
    L --> H["Honkai: Star Rail<br/>openhkrpg/ · og-core::games::hsr"]
    L --> E["Arknights: Endfield<br/>openendfield/ · og-core::games::endfield"]
    L -.-> F["Future Modules<br/>Genshin Impact · Honkai Impact 3rd"]
    R --> Z
    R --> H
    R --> E
    R -.-> F
```

See [branch_manifest.json](branch_manifest.json) for file ownership and [docs/BRANCHES.md](docs/BRANCHES.md) for the multi-branch workflow.

---

## Native Rust Engine

`opengacha-rs` is a 4-crate Cargo workspace (`og-acl`, `og-core`, `og-cli`, `og-ffi`) implementing Phases 1–20 + in-process C-ABI FFI (`39,543` Rust LOC, 44 `.rs` files) with zero runtime dependency on .NET, Wine, or Blender:

| Phase / Subsystem | Module | What It Replaces / Provides |
| :--- | :--- | :--- |
| **Containers &amp; Crypto** | `bundle.rs`, `mhy.rs`, `games/hsr/` | `UnityFS` (head/tail `blocksInfo`, parallel LZ4/LZ4HC), `mhy0`/`mhy1`, and HSR `ENCR` containers |
| **Unity Asset Export** | `unity.rs`, `texture.rs`, `mesh.rs` | `Texture2D` (in-place row flip), `Sprite`, `Material`, `Shader` (ShaderLab), `TextAsset`, `Font`, deterministic rigged `.glb`/`.obj` export with parallel texture/mesh/anim decode |
| **Animation (ACL v1/v2)** | `og-acl`, `anim.rs` | Statically linked C++ HoYo ACL v1/v2 decompression (zero MinGW DLLs), `Streamed`/`Dense`/`Constant` curves, YAML `.anim` export, parallel `BlendShape` name collection |
| **Wwise Audio** | `containers.rs`, `audio_decode.rs`, `games/zzz/audio_map.rs` | AKPK `.pck` / `.bnk` parsing, `.ozam` hash mapping, parallel `.wem → .wav` PCM16 decoding |
| **Lighting &amp; Indexers** | `indexer.rs`, `lighting.rs` | Parallel Rayon `dump-index` JSONL scanner and `Light` / `RenderSettings` extraction |
| **Phase 6 — HSR Schema v3 Map** | `games/hsr/map.rs` | Parallel chunked JSONL → `hsr_asset_map.json` builder (`33.0 MB → 6.7 MB` map output) |
| **Phase 7 — `.anim` Binary Parser** | `anim_parse.rs` | Streaming Unity YAML `.anim` → compact binary `OGANIM01` for fast 3D viewer loading |
| **Phase 8 — Hash, `Res.dat` &amp; Sophon** | `hash.rs`, `games/zzz/res_dat.rs`, `sophon.rs` | Zero-dep RFC 1321 MD5, XXH64, Wwise FNV-1, `diff-res-dat`, Sophon protobuf JSON, parallel `sophon verify` |
| **Phase 9 — Parallel VFX Scanner** | `games/zzz/vfx.rs` | Parallel Rayon newline-chunked `Eff_*` / `AnimatorEventPattern_*_Effect` scanner + raw Transform/ParticleSystem parsers |
| **Phase 10 — GLB Pre-Decoder** | `glb_loader.rs` | Parallel glTF 2.0 / GLB scene + PNG pre-decoder (`OGSCEN01`) feeding the 3D viewer |
| **Phase 11 — GLB Merge, `Res.dat`, VFX &amp; CABMap** | `glb_merge.rs`, `games/zzz/res_dat.rs`, `vfx.rs`, `cab_map.rs` | Image/sampler dedup + co-planar culling, v3.3/v3.4+ dependency closure solver, OdinSerializer VFX parser, streaming constant-RAM CABMap retarget/writer |
| **Phase 12 — OZ v5 Indexer &amp; TextMap** | `games/zzz/oz_index.rs`, `games/zzz/textmap.rs` | `merge-oz-jsonl`, `build-zzz-index`, `rebuild-zzz-media`, FlatBuffer TextMap decode, search &amp; subset export |
| **Phase 13 — Parallel Wwise Indexer** | `games/zzz/audio_index.rs`, `containers.rs` | Parallel `audio-index` (voices/tracks/groups), `audio-extract-entries`, `bnk-info` |
| **Phase 14 — VFX Bundles &amp; Patch Diff** | `games/zzz/vfx.rs`, `games/zzz/diff.rs` | Parallel `build-vfx-bundle` and `diff-catalog` manifest/catalog diffing |
| **Phase 15 — Streaming OBJ Decoder** | `obj_loader.rs` | `decode-obj` emitting compact binary `OGOBJ01` |
| **Phase 16 — `og-ffi` &amp; 60 FPS Skinning** | `crates/og-ffi/`, `viewer_skin.rs` | In-process `cdylib` (`libopengacha_ffi.so` / `opengacha_ffi.dll`, 0 MinGW DLLs): curve eval, GPU bone palette, Rayon k-bone skinning, morph blending, lazy `.ozam` handle, `og_parse_akpk_file` |
| **Phase 17 — Materials, FS &amp; ZIP/ZIP64** | `materials.rs`, `fs_scan.rs`, `zip_io.rs` | Zero-DOM streaming `tex_pathid_auto.json` lookup, parallel dir/block scanner, pure-Rust ZIP/ZIP64 using existing `flate2` |
| **Phase 18 — Index Validator &amp; Bundler** | `games/zzz/oz_validate.rs`, `cab_map.rs` | Passes 1–5 index validation/repair, in-process JSONL dump, prebuilt index snapshot bundler, transitive CAB dep BFS |
| **Phase 19 — Catalog &amp; Portraits** | `games/zzz/catalog.rs`, `games/zzz/portraits.rs` | Pure-Rust classifiers, character family tree, portrait catalog matcher (`catalog`, `og_catalog_dispatch`) |
| **Phase 20 — App Utilities** | `app_utils.rs` | FIPS 180-4 SHA-256, semver compare, log redaction/sanitization, fingerprint, progress hint, error extraction |

---

## Benchmarks

Measured locally on real ZZZ 3.4 (`6,164` `.blk` / `30 GB`), HSR 4.7.0 (`Banks0.pck`, `72.6 MB`), and exported assets (`release` builds, multi-core Linux host) against the **oldest git tag producing the same output**:

| Workload | Baseline (Oldest Same-Output) | `v2.5.0` | Speedup | Parity |
| :--- | ---: | ---: | ---: | :--- |
| **3D Viewer: 60 FPS bone eval** (150 bones × 60 frames) | `667.19 ms` (`v1.1.5`) | **`12.80 ms`** | **52.14×** | Exact (`sum_diff=1.53e-05`) |
| **HSR Audio: `Banks0.pck` BNK/WEM scan** (72.6 MB, 1,069 BNKs) | `1,589.43 ms` (`v2.3.0`) | **`64.53 ms`** | **24.63×** | Exact (`1,069` BNKs / WEMs) |
| **`Res.dat` full parse** (ZZZ 3.4, 44 MB, 606k assets / 831k bundles) | `1,707.27 ms` (`v1.0.0`) | **`111.79 ms`** | **15.27×** | Exact (`6,427` blocks) |
| **Storage scanner** (full 30 GB ZZZ 3.4 install) | `115.12 ms` (`v1.4.0`) | **`7.76 ms`** | **14.83×** | Exact (`==`) |
| **Character Export: Anbi** (28,873 tris, 7 sm, 144 anims) | `87,445.4 ms` (`v1.4.1`\*) | **`5,907.4 ms`** | **14.80×+**\* | Same tris/sm + 159 `.anim`s, 0 Blender |
| **3D Viewer: 60 FPS CPU skinning** (25k verts × 60 frames, k=4) | `779.84 ms` (`v1.1.5`) | **`68.48 ms`** | **11.39×** | Exact (`dp=0.00e+00`) |
| **3D Viewer: `.anim` YAML load ×10** (Anbi, 153.6 MB) | `4,608.21 ms` (`v1.1.5`) | **`433.90 ms`** | **10.62×** | Exact curves + blendshapes |
| **Ordered `.blk` discovery** (6,164 `.blk`s, uncached) | `662.66 ms` (`v0.4.0`) | **`81.77 ms`** | **8.10×** | Exact SHA-256 order |
| **3D Viewer: `.obj` load** (50k verts / 99,102 tris, 6.14 MB) | `295.92 ms` (`v0.3.0`) | **`46.81 ms`** | **6.32×** | Exact (`50k` v, `99,102` tri) |
| **Material texture resolution** (Anbi, 5.8 MB `tex_pathid_auto.json`) | `126.58 ms` (`v0.4.0`) | **`22.52 ms`** | **5.62×** | Exact (`7.26×` vs Py `163.56 ms`) |
| **Audio Map `.ozam` lazy load** (4.79 MB, 383,664 EXT keys) | `301.06 ms` (`v1.2.0`) | **`66.73 ms`** | **4.51×** | Exact (`383,664` EXT, `95,916` paths) |
| **Character Export: Butler** (9,173 tris, 8 sm, 69 bones) | `13,009.6 ms` (`v1.4.1`\*) | **`3,033.8 ms`** | **4.29×+**\* | Same tris/sm/bones + 64 `.anim`s, 0 Blender |
| **OZ v5 index build** (150 `.blk`s / 12 MB → 8 JSONs + `ZZZ.bin`) | `1,780.03 ms` (`v1.3.0`) | **`497.42 ms`** | **3.58×**† | Exact (`[32, 28, 0]`) |
| **Wwise `.wem → .wav` ×50** (real ZZZ voice clips) | `848.22 ms` (`v0.3.0`) | **`238.32 ms`** | **3.56×** | `50/50` decoded (no `vgmstream-cli`) |
| **Index validation + 144 MB `ZZZ.bin`** (200 chars, 330 maps) | `13,546.99 ms` (`v1.3.0`) | **`4,412.34 ms`** | **3.07×** | Exact report (`==`) |
| **3D Viewer: GLB load (`Anbi`, 20 MB)** | `247.42 ms` (`v0.3.0`) | **`96.18 ms`** | **2.57×** | Exact (`24,366` v, `28,873` tri, `144` b) |
| **Material JSON loading** (`MainCityStreet`, 330 JSONs) | `212.06 ms` (`v1.2.0`) | **`84.25 ms`** | **2.52×** | `330/330` mats (`3.47×` vs current Py) |
| **3D Viewer: GLB load (`Butler`, 1.4 MB)** | `157.49 ms` (`v0.3.0`) | **`70.96 ms`** | **2.22×** | Exact (`9,428` v, `9,173` tri, `69` b) |
| **CABMap retarget** (`7e77108618c1.bin`, 143.9 MB, 639k entries) | `165.39 ms` (`v0.4.0`) | **`94.77 ms`** | **1.75×** | Bit-exact SHA-256 |
| **Wwise `.pck` extract** (ZZZ `10208.pck`, 16.6 MB, 244 files) | `30.70 ms` (`v0.3.0`) | **`17.99 ms`** | **1.71×** | Exact (`244/244` files) |

<sub>\* `v1.4.1` character export times measure only the Blender FBX → GLB assembly stage on already-extracted directories (excluding the Wine + `.NET` `AnimeStudio.CLI` step). `v2.5.0` covers the full end-to-end export from raw encrypted `.blk` files with zero Wine, `.NET`, or Blender (optional `.blend` toon shader remains opt-in).  
† On the full 464.3 MB ZZZ JSONL measured in Phase 12, `build-zzz-index` reaches **10.84×**.</sub>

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

- **Windows** — download `OpenGacha-2.7.0-x86_64.exe` from [Releases](https://github.com/bcan77/OpenGacha/releases), or run `run.bat` from source. Both MSVC-built `opengacha-rs.exe` and `opengacha_ffi.dll` use static CRT (`+crt-static`) with embedded PE `VERSIONINFO` and **0 external CRT/MinGW runtime DLL dependencies**.
- **Linux** — run the AppImage from Releases, or launch directly from source:

```bash
python3 opengacha.py
```

### Build from Source

```bash
# Run Rust & Python test suites
cargo test --workspace
python3 -m unittest discover -s tests

# Compile native Rust engine & in-process FFI library (Linux + Windows GNU cross-compile)
cargo build --release -p og-cli -p og-ffi
cargo build --release --target x86_64-pc-windows-gnu -p og-cli -p og-ffi

# Build release packages
./packaging/build_appimage.sh 2.7.0
./packaging/build_windows_exe.sh 2.7.0
```

---

## Documentation

- [User Guide](docs/USER_GUIDE.md) — first-run setup, local/CDN/ADB sources, 3D viewer controls, troubleshooting
- [CLI Reference](docs/CLI.md) — Python & Rust command options
- [Branch Topology](docs/BRANCHES.md) — `MainLauncher`, `ZenlessZoneZero`, `HonkaiStarRail`, `ArknightsEndfield` ownership
- [Windows Code Signing](docs/WINDOWS_CODE_SIGNING.md) — Authenticode & packaging notes
- [Changelogs](docs/changelogs/) — release notes (`v2.0.0`–`v2.7.0`, latest: [v2.7.0](docs/changelogs/PATCH_NOTES_v2.7.0.md))

---

<div align="center">
  <img src="assets/OpenGacha_AppLogo.png" width="64" alt="OpenGacha app icon" />
  <br/>
  <sub>Built for asset research, modding, and preservation. OpenGacha is not affiliated with HoYoverse, miHoYo, Hypergryph, or Gryphline.<br/>
  Licensed under <a href="LICENSE">Apache 2.0</a>.</sub>
</div>
