# Arknights: Endfield Guide (Pure-Rust Engine)

OpenGacha **v2.6+** includes a **100% pure-Rust** extraction engine (`crates/og-core/src/games/endfield/` + `crates/og-acl/`) and a unified 13-category Studio UI (`openendfield/`) for *Arknights: Endfield*.

## Supported Formats
- **VFS Archives:** `blc` v5 block/chunk archives (ChaCha20 / AES / LZ4Inv)
- **BundleManifest:** `1CDDBF1F` with per-thread Brotli `PoolAlloc` decoding (`270,063` bundles / `658,760` forward deps in ~4.4s)
- **Tables:** `SparkBuffer` (`799/799` tables decoded natively)
- **Audio:** Encrypted `AKPK` `.pck` / `.bnk` soundbanks with pure-Rust `.wem → .wav` decode
- **3D & Animations:** Unity `2021.3.34f5` meshes/textures/materials/octahedral normals + **ACL v2** animation decompression (`og-acl`)

## Quick Start (GUI)
1. Launch OpenGacha (`python3 opengacha.py` or the release binary).
2. Select **Arknights: Endfield** in the Launcher Hub.
3. Ensure the shared `opengacha-rs` engine is installed, then click **LAUNCH ARKNIGHTS: ENDFIELD**.
4. Point the Studio at your Endfield install directory (containing `VFS/`) and build the catalog (`endfield_catalog.json`).

## Quick Start (CLI)
```bash
# Build v2 catalog across all 13 categories
./target/release/opengacha-rs endfield-catalog \
  --root /path/to/Endfield \
  --out ~/.local/share/opengacha/cache/endfield/endfield_catalog.json

# Export a specific operator portrait
./target/release/opengacha-rs endfield-export \
  --root /path/to/Endfield \
  --bundles main/1f346699872b45b1c026d214.ab \
  --portrait-name chr_0004_pelica \
  --portrait-out ./perlica.png --json

# Export a SparkBuffer table or AKPK audio
./target/release/opengacha-rs endfield-table --root /path/to/Endfield --table CharTypeTable --out ./out
./target/release/opengacha-rs endfield-audio --root /path/to/Endfield --out ./audio
```

## 13 Studio Categories
`characters`, `monsters`, `npcs`, `weapons`, `factory` (AIC Factory with standalone ECS `Mesh` GLB fallback), `interactives` (OMV Dijiang & world mechanisms), `props`, `maps` (Valley IV / Wuling / Dungeons), `vfx`, `media2d`, `audio`, `story`, and `tables`.
