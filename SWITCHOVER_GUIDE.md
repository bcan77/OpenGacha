# OpenGacha v2.0.0 — Branch Split & Repository Switchover Guide

No commits, branch renames, or pushes have been performed yet. Everything is staged cleanly as uncommitted workspace edits so you can review and trigger the switchover on your own schedule.

---

## 1. Branch Topology

| Branch | Purpose |
| :--- | :--- |
| **`MainLauncher`** | Game-agnostic OpenIV-style hub, Arknights: Endfield UI theme, modular component installer, packaging (`run.bat`, AppImage, Windows launcher), `Cargo.toml`, and shared multi-game Rust engine (`og-acl`, `og-core`, `og-cli` -> `opengacha-rs`). |
| **`ZenlessZoneZero`** | Zenless Zone Zero module branch (`game_module.json`, `openzenless/`, `crates/og-core/src/games/zzz/`, `assets/prebuilt_index.zip`, `assets/toon_presets/`, `texture_sections_index.json`). Downloaded & deployed on demand by `MainLauncher`. |
| **Future branches** | e.g. `GenshinImpact`, `HonkaiStarRail`, `HonkaiImpact3` — drop in a `game_module.json` + Python package + `crates/og-core/src/games/<id>/` adapter. |

See [branch_manifest.json](branch_manifest.json) for exact path-level ownership.

---

## 2. Pre-Commit Review & Cleanup Checklist

Before committing, review/remove these untracked scratch files (left untouched intentionally):
- `AGENT.md` — personal agent file (**do NOT commit**).
- `ISSUES_TO_FIX_FOR_AGENT.txt` — both issues fixed in code (safe to delete before committing).
- `OpenZenless-Windows-Patcher.bat` — its `tools.py` `.NET` fix (`obj`/`bin` cleanup + `-p:SelfContained=true -nodeReuse:false`) is now built directly into `openzenless/tools.py` (safe to archive or delete).

### Branding Asset QA Notes (`OpenZenless-Dev/`)
Originals in `/home/bcan77/Documents/GitHub/OpenZenless-Dev/` were copied into `assets/brand/`:
1. **Wide wordmarks fixed**: `assets/brand/OpenGacha_B.png`, `assets/brand/OpenGacha_W.png` (from `OpenGacha_B (1).png` / `OpenGacha_W (1).png`), and the regenerated `assets/OpenGacha_Header.png` now have the corrected **`"Explorer"`** spelling.
2. **`OpenGacha_RevisedBanner.png` reserved for GitHub social preview banner**: The banner PNG in `OpenZenless-Dev/` is unchanged (`"Exporer"` + faint slanted **`"PREV"`** watermark behind `"OpenGacha"`), and is reserved for the GitHub repository social preview banner. `README.md` uses the fixed extended wide wordmarks (`OpenGacha_W.png` / `OpenGacha_B.png` via dark/light `<picture>`), and the in-app launcher uses `OpenGacha_Header.png` + `assets/games/`. Overwrite `assets/brand/OpenGacha_RevisedBanner.png` whenever you re-export it.

---

## 3. Recommended Git Switchover Commands

Run these only after reviewing `git status` and renaming your GitHub repo from `bcan77/OpenZenless` to `bcan77/OpenGacha`:

```bash
# 1. Point origin to the renamed repository (after renaming on GitHub)
git remote set-url origin https://github.com/bcan77/OpenGacha.git

# 2. Commit the unified OpenGacha v2.0.0 baseline on MainLauncher
git checkout -b MainLauncher
git add Cargo.toml Cargo.lock crates opengacha opengacha.py openzenless \
        assets/brand assets/games assets/OpenGacha_Header.png assets/OpenGacha_AppLogo.png \
        packaging run.bat pyproject.toml game_module.json branch_manifest.json \
        .github/workflows docs/WINDOWS_CODE_SIGNING.md \
        README.md PATCH_NOTES_v2.0.0.md SWITCHOVER_GUIDE.md tests workers
# Verify AGENT.md, ISSUES_TO_FIX_FOR_AGENT.txt, and OpenZenless-Windows-Patcher.bat are NOT staged
git status --short
git commit -m "feat: OpenGacha v2.0.0 rebrand, Endfield MainLauncher, multi-game Rust Phase 4, and Windows/GL fixes"

# 3. Create the ZenlessZoneZero module branch from the same baseline
git branch ZenlessZoneZero MainLauncher

# 4. Optionally retire the old rust-v2 branch (all crates are now folded into MainLauncher)
# git branch -d rust-v2   # after verifying you no longer need its standalone history

# 5. Push both branches & tag v2.0.0 when ready
git push -u origin MainLauncher
git push -u origin ZenlessZoneZero
git tag v2.0.0
git push origin v2.0.0
```

> **Note:** On `MainLauncher`, `opengacha/installer.py` detects `openzenless/` locally if present in a unified build, OR downloads `https://github.com/bcan77/OpenGacha/archive/refs/heads/ZenlessZoneZero.zip` when running as a standalone launcher shell.

---

## 4. Compatibility & Migration Guarantees

- **Legacy config/data folders preserved**: Existing `~/.config/openzenless`, `~/.local/share/openzenless`, and `%LOCALAPPDATA%\OpenZenless` folders continue to be used automatically when no `OpenGacha` directory exists yet.
- **Environment variables**: All core startup/GL/launcher env vars accept `OPENGACHA_*` first, falling back to `OPENZENLESS_*`.
- **Legacy Rust binary**: `openzenless/rust_bridge.py` prefers `opengacha-rs(.exe)` and falls back cleanly to `openzenless-rs(.exe)`.
- **Legacy CLI entrypoint**: `openzenless.py` remains intact alongside the new `opengacha.py` launcher entrypoint.
