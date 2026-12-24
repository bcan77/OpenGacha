# OpenGacha v2.4.0 — Native Rust Phases 6–10, Hot-Path Optimizations, HSR Schema v3 & Windows Hardening

## Highlights

### Native Rust Engine — Phases 6–10
- **Phase 6 (`games/hsr/map.rs`)** — Parallel Rayon newline-chunked HSR Schema v3 Asset Map builder (`build-asset-map --from-jsonl`), single-pass path normalization, deterministic `MapAccumulator::merge()`, and precomputed `player_body_types`, `emotion_blocks`, `common_anim_blocks`, and `portrait_icon_blocks` (`33.0 MB → 6.7 MB` map output, `3.498 s → 1.061 s` on 388.7 MB JSONL — **3.30× faster**).
- **Phase 7 (`anim_parse.rs`)** — Streaming Unity YAML `.anim` parser emitting compact binary `OGANIM01` (**9.01× faster** on 91.96 MB `Avatar_Firefly_00_Adv_Ani_Idle_Show_02.anim`, `2.115 s → 0.235 s`, `max_delta = 0.00e+00`).
- **Phase 8 (`hash.rs`, `games/zzz/res_dat.rs`, `sophon.rs`)** — Zero-dependency RFC 1321 MD5 (**18.33× faster** parallel digest across 120 `.block` files / 801 MB: `15.431 s → 0.842 s`), `diff-res-dat`, `sophon --json` (**2.42× faster**), and parallel `sophon verify`.
- **Phase 9 (`games/zzz/vfx.rs`)** — Parallel Rayon newline-chunked scanner for ZZZ `Eff_*` prefabs and `AnimatorEventPattern_*_Effect` (**2.02–2.22× faster** vs Python with exact parity), plus raw Unity Transform/ParticleSystem parsers.
- **Phase 10 (`glb_loader.rs` + `openzenless/viewer3d.py`)** — Parallel glTF 2.0 / GLB scene & PNG pre-decoder (`OGSCEN01`) paired with an indexed/memoized Python material matcher (`Base_Zone_N101.glb` `py_post`: `3.177 s → 0.326 s`, **9.75× faster**; `0.85–0.98 s` total load).

### Export Hot-Path Optimizations & Deterministic Scene GLBs
- **`crates/og-core/src/mesh.rs`** — Enforced deterministic `node_idx` ordering on `tr_to_node` traversal (fixing `v2.3.1`'s non-deterministic `HashMap` node ordering in scene `.glb` files), and parallelized material parsing, texture decode + PNG encoding, mesh parsing (eliminating duplicate re-parse on cache hits), and `AnimationClip` parsing.
- **`crates/og-core/src/unity.rs` & `crates/og-cli/src/main.rs`** — Added O(1) `parse_text_asset()` and pre-built `cab_cpaths` once per CAB only when `--mode json`.
- **`crates/og-core/src/texture.rs`** — Added zero-copy `flip_rows_rgba_in_place()` across all owned decode paths and pre-sized PNG output buffers (default zlib compression unchanged to preserve byte-for-byte parity).
- **`crates/og-core/src/anim.rs`** — Parallelized `BlendShape` name collection in `build_workspace_tos()` with deterministic first-seen priority.

### Honkai: Star Rail Studio — Schema v3 Parity
- Reorganized HSR categories to match ZZZ Studio's browsing workflow: `Weapons` (Light Cones & Relics), collapsed `UI` packs (`54,542 → 212`), collapsible world/stage trees, sub-filters, portraits, and zero-scan metadata lookups.
- Added Windows Registry and drive auto-detection (`scan_existing_hsr_installs`, Auto-Detect button) for HSR installs.

### Windows Hardening & Static Packaging
- Added `atomic_replace_file()` in `crates/og-core/src/lib.rs` handling Windows overwrite/sharing locks, atomic binary copies in `opengacha/installer.py`, sharing-violation retry backoff in `openzenless/relaunch.py`, and hardened `CoreFilesPresentW` checks in `packaging/win_launcher.cpp`.
- Cross-compiled `opengacha-rs.exe` verified with **0 MinGW DLL dependencies** (Windows system/UCRT DLLs only).

### Byte-for-Byte Verification vs `v2.3.1` (`dea354d`)
- **HSR `Firefly` export** (`12.714 s → 8.629 s`, **1.47×**; scene-only `7.674 s → 4.483 s`, **1.71×**): **268/268** individual files SHA-256 identical (`.anim` 175, `.png` 47, `.json` 27, `.glb` 19); `Firefly.glb` deterministic across runs with `diffs=[]` semantic/binary parity (`nodes=7411`, `meshes=36`, `mats=17`, `imgs=7`, `skins=41`, `anims=175`).
- **HSR `Base_Zone N101` export** (32 `.block`s, `43.038 s → 24.619 s`, **1.75×**): **3,384/3,384** individual files SHA-256 identical (`.glb` 1,452, `.json` 1,353, `.png` 579); `Base_Zone_N101.glb` deterministic with `diffs=[]` semantic/binary parity (`nodes=49135`, `meshes=1877`, `mats=465`, `imgs=144`).
- **Wwise Audio**: `Banks0.pck` **1,069/1,069** `.bnk` exact (`1.625 s → 0.134 s`); `Music21.pck` **34/34** `.wav` exact (`3.176 s → 1.947 s`, **1.63×**).
- **`TextAsset` + `Material`**: **149/149** exact across `convert` (`2.844 s → 1.808 s`, **1.57×**), `raw`, and `json` modes.

### Docs, Cleanup & Release Automation
- Rewrote `README.md` with accurate feature coverage, Rust Phases 1–10 architecture, measured benchmarks, and verified CLI usage.
- Consolidated fragmented guides into `docs/USER_GUIDE.md` and `docs/BRANCHES.md`, moved `PATCH_NOTES_v2.*.md` into `docs/changelogs/`, removed obsolete scripts/guides, added `AGENT.md`, updated `branch_manifest.json` (schema v2 / `2.4.0`), and deleted retired local branch `rust-v2`.
- Updated `.github/workflows/release.yml` so GitHub Releases automatically use `docs/changelogs/PATCH_NOTES_v<ver>.md` as the release description.

## Downloads
- `OpenGacha-2.4.0-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.4.0-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
- `SHA256SUMS.txt`
