# OpenGacha Branch Topology & Ownership

OpenGacha keeps its core launcher, shared Rust engine, and game modules cleanly organized across branches. Exact path ownership lives in [../branch_manifest.json](../branch_manifest.json).

## Active Branches

| Branch | Role | Primary Paths |
| :--- | :--- | :--- |
| **`MainLauncher`** | Active unified development branch: OpenIV-style hub, Endfield theme, shared `StudioGameBackend` UI, packaging, CI, and multi-game Rust engine (`opengacha-rs` Phases 1–10). | `opengacha/`, `crates/og-acl/`, `crates/og-core/`, `crates/og-cli/`, `packaging/`, `.github/`, `docs/` |
| **`ZenlessZoneZero`** | Zenless Zone Zero module branch & OZ v5 assets (downloaded on demand by standalone launchers). | `game_module.json`, `openzenless/`, `crates/og-core/src/games/zzz/`, `assets/toon_presets/`, `texture_sections_index.json` |
| **`HonkaiStarRail`** | Honkai: Star Rail module branch (isolated settings, Schema v3 asset map, portrait store & exporter adapter). | `openhkrpg/`, `crates/og-core/src/games/hsr/` |

## Retired / Legacy Branches

| Branch | Status |
| :--- | :--- |
| **`rust-v2`** | Retired — all Rust crates were folded into `MainLauncher` starting in `v2.0.0`. Deleted locally; safe to prune on remote once confirmed. |
| **`main`** | Legacy OpenZenless v1.x archive branch. |

## Future Game Branches

New games (`GenshinImpact`, `HonkaiImpact3`, etc.) plug into `MainLauncher` automatically via:
1. `game_module.json` describing components and entrypoint.
2. `<game_package>/__init__.py` returning a `StudioGameBackend` bound to `opengacha.studio_template.open_studio_window`.
3. `crates/og-core/src/games/<game_id>/` Rust adapter registered in `crates/og-core/src/game.rs`.
