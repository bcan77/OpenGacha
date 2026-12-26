# OpenGacha v2.5.1 — Hotfix: Export Telemetry, Instant 3D Studio Tab & GL Init Race

## Highlights

### Export Telemetry, Crash Reporting & Auto-Open 3D Viewer Fix (`openzenless/config.py`, `openzenless/gui.py`)
- **Added `cfg.detect_source_kind(game_root)`**: Fixes the `v2.4.1`–`v2.5.0` `AttributeError` in `BatchExportDialog._telemetry_ctx` and `BlkExplorerWindow._on_queue_event` across both ZZZ and HSR layouts (`pc_cdn`, `android`, `pc_local`, `unknown`).
- **Isolated telemetry failures**: Wrapped export telemetry dispatch in `try/except Exception` so missing or failing telemetry can never abort `_on_queue_event("finished")`, restoring export telemetry metrics, automatic failure crash reports, export badges/toasts, and post-export 3D Viewer auto-open callbacks (`_on_3d_done`, `_on_b3d_done`, `_on_vfx_done`).

### Instant 3D Studio Tab Switch & Pruned Background Catalog Scan (`openzenless/gui.py`, `openzenless/viewer3d.py`)
- **Immediate tab switch**: `_switch_mode(2)` now switches `mode_stack` and mode button checked states **before** starting `vw.refresh_catalog()`, preventing the UI from appearing stuck on the previous tab.
- **Pruned async catalog scanner**: Replaced dual unbounded `r.rglob("vfx_bundle.json")` / `r.rglob("*.glb")` walks with a single pruned `os.scandir` helper (`scan_viewer_exports`, skipping heavy non-model directories such as `AnimationClip`, `Audio`, `Cutscenes`, `Texture2D`, `UI_Sprites`, and VFX bundle subdirs, deduplicating overlapping roots, capped at `max_depth=4`) running on a dedicated `_CatalogScanWorker` thread with stale-scan generation guarding and clean shutdown.
- **Measured improvement** on a 36,690-entry btrfs export directory: `03 3D STUDIO` switch time dropped from a ~49 s cold-cache freeze to **`~188 ms`** (catalog populates asynchronously in **`~173 ms`**).

### 3D Viewer OpenGL Context Init Race Fix (`openzenless/viewer3d.py`)
- Removed the premature `_set_gl_unsupported(...)` branch in `GLBViewport.set_scene()` when `self._gl_supported is None` and `not self.isValid()` prior to `initializeGL()`, letting `initializeGL()` upload pending scenes once ready while `_check_gl_context_ready` (1500 ms timer) continues to report genuinely unavailable OpenGL drivers.

## Downloads
- `OpenGacha-2.5.1-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.5.1-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
- `SHA256SUMS.txt`
