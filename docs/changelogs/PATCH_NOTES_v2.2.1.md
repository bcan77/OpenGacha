# OpenGacha v2.2.1 — Character Skinning & Animation Sidecar Hotfix

Hotfix release fixing two character export bugs in the native Rust exporter (`opengacha-rs`).

---

## Fixes

### 1. Fixed Transposed `inverseBindMatrices` (`crates/og-core/src/mesh.rs`)
- **Root cause**: `unity_mat4_to_gltf()` assumed Unity's serialized `m_BindPose` was column-major, producing transposed inverse bind matrices and distorted rest poses on rigged characters.
- **Fix**: Read Unity's row-major `Matrix4x4` layout, apply `S * M * S` (`S = diag(-1, 1, 1, 1)`), and emit glTF column-major matrices.
- **Verified**: `Avatar_Female_Size02_Anbi` exports upright with clean skinned rest-pose bounds (`Anbi_Body` `Y: 0.00..1.56`, `Anbi_Face` `Y: 1.32..1.52`, `Anbi_Hair` `Y: 1.28..1.56`).

### 2. Fixed Missing Character `.anim` Sidecar Files (`crates/og-cli/src/main.rs`)
- **Root cause**: While `opengacha-rs` embedded animations inside the `.glb`, `run_individual` skipped all `AnimationClip` CABs that didn't match `--cab-filter` (which only lists prefab/mesh CABs). Because the 3D viewer loads sidecar `.anim` files from `AnimationClip/`, exported characters showed no attachable animations.
- **Fix**: When `AnimationClip` (`class_id == 74`) is requested alongside `--anim-hash-file`, `run_individual` scans loaded CABs containing `class_id == 74` objects and filters them by `anim_hash_filter` (matching the existing GLB animation filter). Other sidecar types continue to respect `--cab-filter` and `--container-hash-file`.
- **Verified**: `Avatar_Female_Size02_Anbi` exports **159 `.anim` files** (`136` body, `23` facial) into `AnimationClip/` in `~6.5s` total alongside the rigged GLB, with **100% bone match** in `viewer3d.load_unity_anim()`.

---

## Artifacts
- `OpenGacha-2.2.1-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.2.1-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`)
- `SHA256SUMS.txt`
