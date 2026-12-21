# OpenGacha v2.3.0 — Native HSR `ENCR`/`mr0k` Engine, Asset Map & ZZZ-Parity HSR Studio

Major Honkai: Star Rail upgrade bringing native Rust `ENCR` + `mr0k` + Oodle container decoding, a full Rust-powered HSR Asset Map indexer, fixed HSR `Texture2D` / `SkinnedMeshRenderer` / `AnimationClip` parsing, and a ZZZ-parity 3-tab HSR Studio UI.

---

## Highlights

### 1. Native Rust `ENCR` + `mr0k` + Oodle Decoder (`crates/og-core/src/encr.rs`)
- Added pure-Rust `ENCR` + `mr0k` block decryption and Oodle/LZ4 decompression hooked directly into `bundle::parse_any_bundle()`.
- Verified against **9,893 / 9,893** Honkai: Star Rail PC `v4.7.0` `.block` containers (**0** failures, **733,520** CABs, **957,386** assets).

### 2. Fixed HSR Unity `2019.4` Asset Parsing
- **`Texture2D` (`crates/og-core/src/texture.rs`)**: Guarded ZZZ's `m_IsCompressed` bool to `ver[0] >= 2020` and auto-detected direct `StreamingInfo` vs ZZZ's `m_ExternalMipRelativeIndex`. Verified **57/57** `Acheron` textures and **29/29** `BC7` UI textures export cleanly with **0 warnings**.
- **`SkinnedMeshRenderer` (`crates/og-core/src/unity.rs`)**: Guarded `m_RayTraceProcedural` and `m_SortingFudge` to `ver[0] >= 2020` and matched HSR's 8-byte trailer after `m_SortingOrder`. Verified `Art_Acheron_00` exports **7/7 meshes** (`Face`, `Body`, `Hair_Ultra`, `Face_Mask`, `Hair_01`, `Hair_00`, `Weapon`) and **7/7 skins** in **`203 ms`**.
- **`AnimationClip` (`crates/og-core/src/anim.rs`)**: Added HSR `SRACLClip` binary layout and 16-byte trailer handling (parses to exact EOF); note that ACL v1.x (`0xac10ac10`) curve decompression is still pending (vendored `og-acl` currently includes ACL v2.x `0xac11ac11`).

### 3. Native Rust HSR Asset Map (`build-asset-map`)
- Added **`crates/og-core/src/games/hsr/map.rs`** and `opengacha-rs --game hsr build-asset-map` to scan `.block`/`.asb`/`.blk` containers + `.pck`/`.bnk` audio in a single bounded parallel Rayon pass with zero Python JSONL overhead.
- Added `.block` to `BUNDLE_EXTENSIONS` in `crates/og-core/src/indexer.rs` and updated `openhkrpg/indexer.py` to call native Rust first.
- Updated `opengacha-rs games --json` capabilities to advertise `"ENCR/mr0k (HSR)"` and `"Native HSR Asset Map (build-asset-map)"`.

### 4. ZZZ-Parity Honkai: Star Rail Studio (`openhkrpg`)
- New **`openhkrpg/exporters.py`**: 2-pass export (Pass 1: rigged `.glb` with auto-resolved `Art_<Name>_<Var>` filter, Pass 2: sidecar `Texture2D`, `Material`, `AnimationClip`, optional `Shader`).
- Rebuilt **`openhkrpg/gui.py`** with full ZZZ-parity Endfield UX:
  - **`01 // BASIC`**: Full HSR Asset Map (`16,840` entries), `REBUILD MAP` button + progress bar, live category counts, instant search (`Ctrl+F`) & sort, `✓` exported checkmarks, and uncluttered **2-button + `More ▾`** Inspector.
  - **`02 // ADVANCED`**: Raw `.block` / `.asb` / `.pck` / `.bnk` container browser.
  - **`03 // 3D VIEWER`**: Lazy-loaded embedded OpenGL 3D Viewer (`openzenless.viewer3d.GL3DViewerWidget`).
  - Collapsible **Export Queue** (`Queue (N)`).

### 5. Bug Fixes
- Fixed missing `allow_fuzzy_fallback=False` argument in `openzenless/exporters.py` (`_export_oz_entry_rust` optional Blender `.blend` pass).

---

## Known HSR Gaps (Planned Next)
- HSR `AnimationClip` curve decompression requires vendoring ACL v1.3 (`0xac10ac10`) alongside ACL v2.x in `crates/og-acl`.
- HSR character portrait preview icons in the Basic list/Inspector are not wired yet.
- HSR CDN download flow inside the Settings dialog is stored in isolated `hsr.json`, while `cdn_downloader.py` is currently ZZZ-scoped.

---

## Artifacts
- `OpenGacha-2.3.0-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.3.0-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
- `SHA256SUMS.txt`
