# OpenGacha v2.2.0 — ZZZ SeparateMesh Fix, Honkai: Star Rail Explorer UI & Isolated Settings

This release fixes broken Zenless Zone Zero character exports in the native Rust engine, hardens material/proxy handling across the GLB exporter, introduces the **Honkai: Star Rail (`openhkrpg`)** 3-pane Explorer UI, and switches shared required dependencies to **HoYoverse Common Assets**.

---

## Highlights

### 1. Fixed ZZZ Character Exports (`NapLodController` + `SeparateMesh_`)
- **Root cause**: ZZZ character prefabs leave `SkinnedMeshRenderer.m_Mesh` null and point to external `Assets/.../<MeshName>.mesh` assets via `NapLodController` `MonoBehaviour`s.
- **Fix (`crates/og-core/src/mesh.rs`)**: Added `NapLodController` payload extraction, `SeparateMesh_{root}_{child}` / `SeparateMesh_{root}_Model_{child}` / `{child}` fallbacks, and detached cross-CAB `SkinnedMeshRenderer` attachment.
- **Verified**: `Avatar_Female_Size02_Anbi` exports all **6/6** real meshes (`Blade_Fire01/02`, `Hair`, `Face`, `Body`, `HairShadow`), **6/6** diffuse textures, **113** joints, and **144** animations cleanly.

### 2. Deep Rust Exporter Audit Fixes
- **Material slot alignment**: Changed `append_mesh` / `mesh_cache` to `Vec<Option<usize>>` so an unresolved material `PPtr` never shifts later submesh materials onto the wrong mesh.
- **Shadow proxy filtering**: Added `"proxyshadow"` and `"_lod3"` to `PROXY_TOKENS` and flipped `_export_oz_entry_rust` to `skip_proxies=True`, removing the untextured grey `MAT_CharacterProxyShadow` blob over characters.
- **GLB generator tag**: Updated to `OpenGacha opengacha-rs v2.2.0`.

### 3. Honkai: Star Rail (`hsr`) Module & 3-Pane UI
- **Rust adapter (`crates/og-core/src/games/hsr/mod.rs`)**: Active `hsr` profile with `.asb`/`.block`/`.unity3d`/`.bundle`/`.pck`/`.bnk` detection, PC/Android layout resolver, and asset name classifier.
- **New `openhkrpg` Explorer UI (`openhkrpg/gui.py`)**: 3-pane Endfield layout (`01 CATEGORIES`, `02 ASSET INDEX`, `03 INSPECTOR`) with auto-sorted categories, friendly display names, search/sort, and background `opengacha-rs --game hsr` inspection & export (`EXPORT GLB` / `EXTRACT WAV` / `Textures / Mats`).
- **Isolated per-game settings (`openhkrpg/settings.py`)**: Stored independently at `~/.config/opengacha/games/hsr.json` (Windows: `%APPDATA%\opengacha\games\hsr.json`) with **Local Game Files** and **HoYoverse CDN** source options — HSR never reads or writes ZZZ's files.
- **Shared dependency model (`opengacha/registry.py`)**: Renamed `opengacha_rs` to **HoYoverse Common Assets (`opengacha-rs`)** and made game UI modules (`zzz_module`, `hsr_module`) optional so no game requires downloading another game's package.

### 4. Launcher & Cross-Platform Packaging Fixes
- Launcher stays visible with a loading indicator while initializing a module instead of hiding immediately.
- Fixed HTTP 404 crash when a module branch isn't published yet.
- Bundled `openhkrpg` in **Linux AppImage** (`packaging/build_appimage.sh`), **Windows `.exe`** (`packaging/build_windows_exe.sh`), and **CI** (`.github/workflows/ci.yml`).
- Verified zero MinGW DLL imports on `opengacha-rs.exe` and `subprocess_no_window_kwargs()` in `openhkrpg/gui.py`.

---

## Artifacts
- `OpenGacha-2.2.0-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.2.0-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
- `SHA256SUMS.txt`
