# OpenGacha v2.4.1 — Critical ZZZ 2019.4.40f1 Rust Fix, On-Demand CDN Pipeline & Telemetry Console

## Highlights

### Critical Native Rust Parser Fix (ZZZ `2019.4.40f1` vs HSR `2019.4.34f1`)
- **Fixed `v2.3.0`–`v2.4.0` regression affecting ZZZ exports**: Both Zenless Zone Zero (`2019.4.40f1`) and Honkai: Star Rail (`2019.4.34f1`) use customized Unity 2019.4 forks. Previously, ZZZ-specific fields were gated behind `ver[0] >= 2020`, which misaligned ZZZ `SkinnedMeshRenderer`, `MeshRenderer`, `Texture2D`, and `AnimationClip` binary readers and caused native exports to fall back or fail.
- **`crates/og-core/src/unity.rs`, `texture.rs`, `anim.rs`**: Added explicit `GameProfile` propagation into `SerializedFile::parse_with_profile` and `UnityWorkspace::load_blk_paths_with_profile`, with `is_zzz()` / `is_hsr()` dispatch so ZZZ `2019.4.40f1` and HSR `2019.4.34f1` both parse cleanly under explicit `--game` flags and `--game auto`.
- **`crates/og-core/src/mesh.rs`**:
  - Deduplicated identical `CAB-*` roots and `AnimationClip` entries when the same CAB is packed into multiple `.blk` containers (fixing duplicate stacked skeletons, e.g. `roots=3 -> roots=1` on `Monster_DeathXIIIBoss`).
  - Upgraded `NapLodController` mesh-name extraction to collect all `.mesh` paths prioritized by LOD0 (skipping `hairshadow`), and added LOD mesh-name fallback for `MeshFilter` objects with null `m_Mesh`.
- **Native `Res.dat` Extraction (`crates/og-cli/src/main.rs` + `openzenless/indexer.py` + `openzenless/rust_bridge.py`)**: Extended `opengacha-rs res-dat` with `--extract-out <path>` and wired `extract_nap_res_dat_fast()` ahead of the legacy CLI so On-Demand CDN workspaces resolve PC `.blk` hashes natively with zero .NET dependency.

### On-Demand CDN Pipeline & Workspace Indexing
- **`openzenless/indexer.py`**: Refined prebuilt-to-local merging during partial CDN scans so complete PC entries are no longer polluted with stale Android `.blk` names while incomplete entries still retain required hashes/CAB references; added dedicated map merging (`base_scene`, `extra_scenes`, `streaming`) and `active_index_records_path()` for CDN workspace JSONL discovery.
- **`openzenless/exporters.py`**: Forwarded `ensure_required_blks()` resolved `.blk` paths into `_export_oz_entry_rust` / `_export_oz_map_rust` and pre-fetched sibling weapon `.blk`s before character export.
- **`openzenless/vfx.py`, `openzenless/portraits.py`, `openzenless/audio_map.py`**: Switched index lookups to `active_index_records_path()` and added a clear CDN-mode diagnostic message when `AnimatorEventPattern_*_Effect` records are not yet indexed locally.
- **`openzenless/rust_bridge.py` & `openzenless/cdn_downloader.py`**: Always pass explicit `--game zzz` to `opengacha-rs`, emit `[rust:err]` stderr lines on non-zero return codes, and surface clear `[CDN] WARNING:` diagnostics when `Res.dat` resolves zero containers.

### Rebranded Telemetry Console & Diagnostic Quality
- **`workers/dau-counter/src/index.js` & `schema.sql`**: Rebranded the private admin dashboard to **OpenGacha Telemetry Console** with D1-backed persistent trusted-machine sessions (`og_admin`, 400-day sliding refresh + revoke UI), failure clustering, expandable redacted `log_tail`, and game/OS/window filters.
- **`openzenless/task_queue.py`, `openzenless/error_reporting.py`, `openzenless/telemetry.py`**: Extracted real `ERROR:` / `[rust:err]` lines into task errors, switched to head+tail 12 KB traceback truncation, updated `User-Agent` to `OpenGacha/<version>`, and attached `game`, `item_name`, `engine`, `source_kind`, and redacted `log_tail` to export telemetry.

### Live Verification (ZZZ PC v3.4.0 CDN, Local ZZZ & HSR)
- **ZZZ PC v3.4.0 CDN end-to-end native Rust exports (`rc=0`, no fallback)**:
  - `Monster_DeathXIIIBoss`: `roots=1`, `nodes=82`, `meshes=4`, `materials=3`, `images=3`, `skins=4`, `joints=53`, `animations=318` (repeat export downloads 0 bytes).
  - `Avatar_Female_Size02_Anbi`: `roots=1`, `nodes=156`, `meshes=6`, `materials=7`, `images=6`, `skins=6`, `joints=107`, `animations=144`.
  - `Avatar_Female_Size03_YiXuan`: `roots=1`, `nodes=385`, `meshes=12`, `materials=14`, `images=13`, `skins=10`, `joints=106`, `animations=311`.
- **ZZZ unit/container checks**: `Texture2D` PC v3.4.0 (`13/13`, `skipped/warnings=0`), `AnimationClip` `623450756.blk` (`33/33`, `0 warnings`, up from `0/33`) and `2547500901.blk` (`14/14`, `0 warnings`, up from `6/14`).
- **HSR non-regression**: `Texture2D` (`29/29`, `0 warnings` under both `--game hsr` and `--game auto`), `AnimationClip`/`Mesh` probe (`8/8`, `0 warnings`).

## Downloads
- `OpenGacha-2.4.1-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.4.1-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
- `SHA256SUMS.txt`
