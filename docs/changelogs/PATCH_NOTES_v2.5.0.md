# OpenGacha v2.5.0 — Rust Phases 11–20, `og-ffi` In-Process C-ABI & Bottleneck Fixes

## Highlights

### Native Rust Engine Phases 11–20 (`39,543` Rust LOC, 44 `.rs` files)
- **New `crates/og-ffi` `cdylib` (`libopengacha_ffi.so` / `opengacha_ffi.dll`)**: In-process zero-spawn C-ABI library loaded via Python `ctypes` with **0 new external Cargo crates** and **0 MinGW runtime DLL dependencies** (system/UCRT DLLs only, enforced by `objdump -p` in `packaging/build_windows_exe.sh`).
- **Phase 11 — GLB Merge, `Res.dat`, VFX & CABMap**: `glb_merge.rs` (dedup + co-planar culling), `games/zzz/res_dat.rs` (v3.3 44B / v3.4+ 36B closure resolver), `games/zzz/vfx.rs` (`AnimatorEventPattern` / raw VFX dir parser), and streaming constant-RAM `games/zzz/cab_map.rs`.
- **Phase 12 — OZ v5 Indexer & TextMap**: `games/zzz/oz_index.rs` + `games/zzz/textmap.rs` (`merge-oz-jsonl`, `build-zzz-index`, `rebuild-zzz-media`, FlatBuffer TextMap decode, search & subset export).
- **Phase 13 — Parallel Wwise Audio Indexing**: `games/zzz/audio_index.rs` + `containers.rs` (`audio-index`, `audio-extract-entries`, `bnk-info`).
- **Phase 14 — VFX Bundles & Patch Diffing**: `build-vfx-bundle` and `games/zzz/diff.rs` (`diff-catalog`).
- **Phase 15 — Streaming OBJ Decoder**: `obj_loader.rs` (`decode-obj` emitting `OGOBJ01`).
- **Phase 16 — 60 FPS Viewer Skinning & Lazy `.ozam`**: `viewer_skin.rs` (curve eval, GPU bone palette packing, Rayon k-bone skinning, morph target blending) + lazy `OgOzam` FFI handle (`og_ozam_*`).
- **Phase 17 — Materials, FS Scanner & Pure-Rust ZIP/ZIP64**: `materials.rs`, `fs_scan.rs`, `zip_io.rs` (uses existing `flate2`, zero new crates).
- **Phase 18 — Index Validation, Repair & Bundler**: `games/zzz/oz_validate.rs` (Passes 1–5 + in-process JSONL dump + prebuilt index snapshot bundler) and `read_cab_map_entries` / transitive dep BFS.
- **Phase 19 — Catalog Engine & Portrait Matcher**: `games/zzz/catalog.rs` and `games/zzz/portraits.rs` exposed over CLI/FFI (`catalog`, `og_catalog_dispatch`).
- **Phase 20 — Pure-Rust App Utilities**: `app_utils.rs` (FIPS 180-4 SHA-256, version compare, log sanitization, fingerprint, progress hint, error extraction).

### Verified Bottleneck Fixes
1. **Eliminated accidental post-export Blender stall (+14.6–64.5 s per character)**: Default `blender_toon_shader` is now `False` in `exporters.py` (`_export_oz_entry_rust`, `_export_oz_entry`, `export_character_full`, `export_entity_full`, `export_character_family`) and unchecked by default in the UI (`Blender Toon Shader (.blend)`). Character exports now finish directly from raw encrypted `.blk` files in **3–6 seconds** with zero Blender spawn (opt-in `.blend` pass remains available).
2. **Zero-DOM streaming `tex_pathid_auto.json` lookup (`177.7 ms → 22.5 ms`)**: Replaced full-file `serde_json::Value` DOM parsing in `crates/og-core/src/materials.rs::lookup_tex_pathids` with a streaming `serde::de::Visitor` (`Cow<'de, str>` + `IgnoredAny`) with early exit once requested `m_PathID`s are resolved (**7.26×** faster than Python, **5.62×** faster than `v0.4.0`).
3. **Header-only `parse_akpk` fast path + `og_parse_akpk_file` FFI**: Added in-process `og_parse_akpk_file` (`rust_bridge.parse_akpk_fast` tries FFI before CLI) and routed `openzenless/containers.py::parse_akpk` directly through pure-Python `struct.unpack_from` (`~2.18 ms` warm on 72.6 MB `Banks0.pck`, avoiding both the `10.67 ms` CLI spawn and JSON round-trip overhead).
4. **Removed `catalog.py` JSON FFI round-trip regression (`250.4 ms → 170.2 ms`)**: Dict-in-memory classifiers now run directly in Python without serializing large dicts across FFI on every UI load; `crates/og-core/src/games/zzz/catalog.rs` and `rust_bridge.catalog_op_fast` stay intact and parity-tested.

---

## Historical Speed Comparison (Oldest Same-Output Tag → `v2.5.0`)

Measured on real ZZZ 3.4 (`6,164` `.blk` / `30 GB`), HSR 4.7.0 (`Banks0.pck`, `72.6 MB`), and exported assets on multi-core Linux:

| Workload | Oldest Same-Output Tag | Legacy Time | `v2.5.0` | Speedup | Parity |
| :--- | :---: | ---: | ---: | ---: | :--- |
| **3D Viewer: 60 FPS bone eval** (150 bones × 60 frames) | `v1.1.5` | `667.19 ms` | **`12.80 ms`** | **52.14×** | Exact (`sum_diff=1.53e-05`) |
| **HSR Audio: `Banks0.pck` BNK/WEM scan** (72.6 MB, 1,069 BNKs) | `v2.3.0` | `1,589.43 ms` | **`64.53 ms`** | **24.63×** | Exact (`1,069` BNKs / WEMs) |
| **`Res.dat` full parse** (ZZZ 3.4, 44 MB, 606k assets / 831k bundles) | `v1.0.0` | `1,707.27 ms` | **`111.79 ms`** | **15.27×** | Exact (`6,427` blocks) |
| **Storage scanner** (full 30 GB ZZZ 3.4 install) | `v1.4.0` | `115.12 ms` | **`7.76 ms`** | **14.83×** | Exact (`==`) |
| **Character Export: Anbi** (28,873 tris, 7 sm, 144 anims) | `v1.4.1`\* | `87,445.4 ms`\* | **`5,907.4 ms`** | **14.80×+**\* | Same tris/sm + 159 `.anim`s, 0 Blender |
| **3D Viewer: 60 FPS CPU skinning** (25k verts × 60 frames, k=4) | `v1.1.5` | `779.84 ms` | **`68.48 ms`** | **11.39×** | Exact (`dp=0.00e+00`) |
| **3D Viewer: `.anim` YAML load ×10** (Anbi, 153.6 MB) | `v1.1.5` | `4,608.21 ms` | **`433.90 ms`** | **10.62×** | Exact curves + blendshapes |
| **Ordered `.blk` discovery** (6,164 `.blk`s, uncached) | `v0.4.0` | `662.66 ms` | **`81.77 ms`** | **8.10×** | Exact SHA-256 order |
| **3D Viewer: `.obj` load** (50k verts / 99,102 tris, 6.14 MB) | `v0.3.0` | `295.92 ms` | **`46.81 ms`** | **6.32×** | Exact (`50k` v, `99,102` tri) |
| **Material texture resolution** (Anbi, 5.8 MB `tex_pathid_auto.json`) | `v0.4.0` | `126.58 ms` | **`22.52 ms`** | **5.62×** | Exact (`7.26×` vs Py `163.56 ms`) |
| **Audio Map `.ozam` lazy load** (4.79 MB, 383,664 EXT keys) | `v1.2.0` | `301.06 ms` | **`66.73 ms`** | **4.51×** | Exact (`383,664` EXT, `95,916` paths) |
| **Character Export: Butler** (9,173 tris, 8 sm, 69 bones) | `v1.4.1`\* | `13,009.6 ms`\* | **`3,033.8 ms`** | **4.29×+**\* | Same tris/sm/bones + 64 `.anim`s, 0 Blender |
| **OZ v5 index build** (150 `.blk`s / 12 MB → 8 JSONs + `ZZZ.bin`) | `v1.3.0` | `1,780.03 ms` | **`497.42 ms`** | **3.58×**† | Exact (`[32, 28, 0]`) |
| **Wwise `.wem → .wav` ×50** (real ZZZ voice clips) | `v0.3.0` | `848.22 ms` | **`238.32 ms`** | **3.56×** | `50/50` decoded (no `vgmstream-cli`) |
| **Index validation + 144 MB `ZZZ.bin`** (200 chars, 330 maps) | `v1.3.0` | `13,546.99 ms` | **`4,412.34 ms`** | **3.07×** | Exact report (`==`) |
| **3D Viewer: GLB load (`Anbi`, 20 MB)** | `v0.3.0` | `247.42 ms` | **`96.18 ms`** | **2.57×** | Exact (`24,366` v, `28,873` tri, `144` b) |
| **Material JSON loading** (`MainCityStreet`, 330 JSONs) | `v1.2.0` | `212.06 ms` | **`84.25 ms`** | **2.52×** | `330/330` mats (`3.47×` vs current Py) |
| **3D Viewer: GLB load (`Butler`, 1.4 MB)** | `v0.3.0` | `157.49 ms` | **`70.96 ms`** | **2.22×** | Exact (`9,428` v, `9,173` tri, `69` b) |
| **CABMap retarget** (`7e77108618c1.bin`, 143.9 MB, 639k entries) | `v0.4.0` | `165.39 ms` | **`94.77 ms`** | **1.75×** | Bit-exact SHA-256 |
| **Wwise `.pck` extract** (ZZZ `10208.pck`, 16.6 MB, 244 files) | `v0.3.0` | `30.70 ms` | **`17.99 ms`** | **1.71×** | Exact (`244/244` files) |

<sub>\* `v1.4.1` character export times measure only the Blender FBX → GLB assembly stage on already-extracted directories (excluding the Wine + `.NET` `AnimeStudio.CLI` step). `v2.5.0` covers the full end-to-end export from raw encrypted `.blk` files with zero Wine, `.NET`, or Blender.  
† On the full 464.3 MB ZZZ JSONL measured in Phase 12, `build-zzz-index` reaches **10.84×**.</sub>

---

## Codebase Growth
- **Rust (`crates/`)**: `0` (`v0.3.0`–`v1.5.0`) → `16,540` (`v2.1.0`) → `23,920` (`v2.4.1`) → **`39,543`** LOC (`v2.5.0`, 44 `.rs` files across `og-acl`, `og-core`, `og-cli`, `og-ffi`).
- **Python app**: `57,884` LOC (`openzenless`: `50,854`, `opengacha`: `3,408`, `openhkrpg`: `3,622`).
- **Tests**: `8,347` LOC.

## Downloads
- `OpenGacha-2.5.0-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.5.0-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`, **0 MinGW DLLs** in both `opengacha-rs.exe` and `opengacha_ffi.dll`)
- `SHA256SUMS.txt`
