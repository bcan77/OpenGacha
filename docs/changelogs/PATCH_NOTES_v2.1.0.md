# OpenGacha v2.1.0 — Rust Phase 5/5.5 Native Engine & Window-Scaling Fixes

This release brings **OpenGacha** through **Rust Phase 5 / 5.5**, making core Zenless Zone Zero extraction (`.blk`, rigged `.glb` scenes, textures, materials, ShaderLab `.shader`, lighting, Wwise `.pck`/`.bnk`/`.wem → .wav`, `.ozam` audio map, `Res.dat`, TextMap, Sophon manifests, and parallel indexing) run natively via **`opengacha-rs`** with zero `.NET` / `Wine` / `vgmstream-cli` required. It also fixes the window-scaling-out-of-screen regression across both the Main Launcher and ZZZ Studio.

---

## Live Performance Benchmarks (`opengacha-rs` v2.1.0, 8 threads)

Measured on real `/home/bcan77/ZZZ_Android_3.4` assets (`6,164` `.blk` / `29.92 GB`, `113` `.pck` / `7.35 GB`):

### Throughput & Speedup vs Python

```mermaid
xychart-beta
    title "Rust Speedup vs Python (higher is faster)"
    x-axis ["Res.dat Parse (3.62 MB)", "AKPK .pck Extract (19.6 MB)"]
    y-axis "Speedup (x)" 0 --> 9
    bar [4.9, 7.4]
```

```mermaid
xychart-beta
    title "Latency Comparison: Python vs Rust (ms, lower is faster)"
    x-axis ["Res.dat Parse", "AKPK .pck Extract"]
    y-axis "Milliseconds (ms)" 0 --> 90
    bar [36.5, 78.1]
    line [7.5, 10.6]
```

```text
Operation                                  Python / Legacy     Rust Native       Gain
------------------------------------------------------------------------------------------
Res.dat Parse (3.62 MiB, 120k assets)      36.5 ms             7.5 ms*           4.9x  ████████████████████
AKPK .pck Extract (10201.pck, 547 files)   78.1 ms             10.6 ms           7.4x  ██████████████████████████████
WEM -> WAV Decode (100 real clips)         serial vgmstream    132.7 ms          753.7 clips/s (239.6 MiB/s PCM)
OZ dump-index (100 .blk, 413.4 MiB)        Wine + .NET CLI     1.89 s            52.8 blks/s (216 MiB/s)
Texture2D + Mat + Shader (15 .blk)         Wine + .NET CLI     2.71 s            162 PNG / 101 Mat / 2 Shader
Map extract-lights (364 Unity Lights)      Wine + .NET CLI     54.7 ms           native JSON
Map Scene GLB (95 .blk, 509.9 MiB)         Wine + Blender      5.15 s            21.86 MiB GLB, 0 warnings
Rigged Character GLB (Anbi, 17 .blk)       Wine + Blender      2.18 s            139.18 MiB GLB, 144 anims
```
*\*Includes full OS process spawn overhead.*

---

## Window-Scaling Fix Impact (Before vs After)

```mermaid
xychart-beta
    title "Minimum Window Width Before vs After (px, lower is better)"
    x-axis ["Launcher", "Toast Banner", "3D Studio", "Archives 2048px"]
    y-axis "Width (px)" 0 --> 2600
    bar [1572, 1226, 1079, 2455]
    line [922, 892, 892, 892]
```

- **Main Launcher (`OpenGachaLauncherWindow`)**: `1572×720` → **`922×720`** (`minHint=922×398..451`). Fixed unwrapped `hero_meta`/`prog_lbl`/card/footer labels, widened `left_wrap`, and compacted the bottom CTA bar.
- **ZZZ Studio (`BlkExplorerWindow`)**: Wrapped the upper inspector in a frameless `QScrollArea`, restored the compact 2-row `3D Studio` toolbar, split the Queue drawer bar into 2 rows, bounded `SpriteGalleryWidget`, `QComboBox`es, status pills, `_ToastBanner`, and set `QSizePolicy.Ignored` on `Archives` `preview_img`. Passed **39/39** real ZZZ states at strictly `1200×700` with **`0` violations** (`max_minHint=(892, 490)`).
- **Startup Memory (offscreen Qt)**: Launcher **`136.2 MB`** RSS · ZZZ Studio **`191.7 MB`** RSS (lazy 3D Viewer).

---

## Rust Port Progress (Phase 5.5)

```mermaid
xychart-beta
    title "Codebase Breakdown (Lines of Code)"
    x-axis ["Rust Crates (Phases 1-5.5)", "Python Remaining"]
    y-axis "LOC" 0 --> 55000
    bar [16995, 49585]
```

### What's New in Phase 5 / 5.5
- **Pure-Rust Wwise Audio**: `audio_decode.rs` adds RIFF chunk parsing, Wwise IMA ADPCM (`0x0002` / `0x8311`), `WAVE_FORMAT_EXTENSIBLE` (`0xFFFE`), and PCM/Float fallbacks alongside Vorbis `0xFFFF`.
- **Native ShaderLab `.shader` Extraction**: `UnityShader` (`class_id == 48`) caps blob scanning to `256 KiB` (so 100+ MB GPU shader blobs parse in `<1 ms`) and prefers real shader prefixes (`miHoYo/`, `ZZZ/`, `Nap/`, `URP/`, `Hidden/`, `Standard`).
- **Native Rigged Scene GLB Export**: `export_scene_glb_with_options` handles CAB & container-hash root selection, cross-CAB `SeparateMesh` skeleton healing, bone-name fallback, `skip_proxies`, `alphaMode`/`alphaCutoff`, animation hash filtering, and clip deduplication.
- **Zero-CLI Python Wiring**: `openzenless/exporters.py` routes character, entity, map, shader, and full-game exports through `opengacha-rs` first (with `dep_blks` + `bundle_hashes` included), falling back to legacy `AnimeStudio.CLI` only if installed and needed.
- **Regression Guard**: Added `test_windows_never_grow_on_click_or_long_text` and updated `test_rust_phase3.py` / `test_opengacha_v2.py` (`155/155` tests passing).

---

## Checksums & Artifacts
- `OpenGacha-2.1.0-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.1.0-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
- `SHA256SUMS.txt`
