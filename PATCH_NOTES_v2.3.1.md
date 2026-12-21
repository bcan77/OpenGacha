# OpenGacha v2.3.1 — HSR Studio Parity, ACL v1.x & Emo Clips, Composite Animations & Organized Maps

## Highlights

### World-Organized & Sorted Honkai: Star Rail Maps
- Replaced the flat `Stages & Maps (2537)` dump with **117 curated maps** (`125` total including shared architecture kits and tech/test assets) grouped cleanly into collapsible world folders ordered by chapter:
  - **Herta Space Station & Astral Express** (`10` maps)
  - **Jarilo-VI (Belobog)** (`23` maps)
  - **The Xianzhou Luofu** (`18` maps)
  - **Penacony** (`23` maps)
  - **Amphoreus** (`21` maps)
  - **Planarcadia** (`22` maps)
- Re-routed zero-mesh technical files (`navmesh`, `navmeshsurface`, `scenelights`, `bakedshadowmaps`, `outputs/{grass,irradiancecache,enviroprofile}`) to **Other** and moved misplaced props (`activityprop`, `interactiveprop`, `cutsceneprop`) to **Props**.
- Added friendly display names, zone-code natural sorting, per-world & map-kind filters (`Curated Maps`, `Hubs & Cities`, `Exploration Zones`, `Landmarks & Interiors`, `Boss & Combat Arenas`, individual worlds, `Shared Architecture Kits`, `✓ Exported Only`, `All Stages & Maps`), and world overview cards in the inspector.
- Added explicit per-zone `--filter` handling for stage GLB exports and disabled character animation/emotion passes on stage exports.
- Existing `hsr_asset_map.json` files (schema v1) auto-upgrade to schema v2 on load when `hsr_index.jsonl` is present—no full re-scan required.

### Cloned ZZZ Studio UI & Native HSR Animation Support
- Cloned the real `BlkExplorerWindow` studio UI for Honkai: Star Rail via the shared `StudioGameBackend` adapter with isolated HSR settings, portrait icons, archive inspection, and embedded 3D Studio.
- Added native **HSR ACL v1.x (`0xAC10AC10`)** and empty-clip **`Emo_*` facial animation** decompression in `opengacha-rs` (`og_acl_sr`), plus lossless constant-keyframe deduplication to shrink animation exports dramatically.
- Exported character GLBs with `--no-animations` on Pass 1 so models stay compact while full body + facial `.anim` clips export cleanly into `AnimationClip/`.
- Fixed split HSR overworld **`Adv_Ani_*` animations** (where physics moved while the core body stayed frozen): exports shared `00_common` archetype body clips once to `_CommonAnims/<body_type>/AnimationClip/` with `hsr_meta.json`, and `NativeViewerWidget` auto-merges core body curves underneath character physics overlays while filtering out `*_Camera` and `Recorded*` entries.
- Transferred ZZZ 3D viewer quirks to HSR: `Root_M` XZ locking, root motion toggle, camera auto-follow, facial vs. body clip separation, and single-part material/texture binding fallback.

### Reliability & CI Fixes
- Preserved `rust_bridge.scan_blk_json_fast()` mock compatibility for ZZZ calls in `openzenless/containers.py`.
- Added offline unit tests in `tests/test_hsr_maps.py` covering HSR map categorization, cross-chapter isolation, schema v2 demotion/sorting, and stage filters.

## Downloads
- `OpenGacha-2.3.1-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.3.1-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
