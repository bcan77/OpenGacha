# OpenGacha v2.6.1 — Endfield Studio Launch Hotfix, Official Logos & Website

## Fixes
- **Fixed Arknights: Endfield Studio Launch Gate** (`opengacha/launcher_gui.py`): Removed the outdated `if gid not in ("zzz", "hsr"):` guard that displayed *"Module UI Not Yet Available"* when launching Arknights: Endfield from the Hub, even though the full 13-category `openendfield` Studio UI was already bundled.

## Brand & Documentation
- **Official Arknights: Endfield Artwork**: Replaced the placeholder icon with the official app icon (`assets/games/endfield_icon.png`) and added dark/light stacked wordmark logos (`endfield_logo.png`, `endfield_logo_B.png`) in both the Launcher Hub and `README.md`.
- **GitHub Pages Website (`site/`)**: Added a minimalist Apple-style × Endfield cybercore landing page with a tilted 3D UI showcase, 6-tab screenshot switcher, mouse-reactive node constellation background, and live release links.
- **Refreshed v2.6.x Screenshots**: Updated `launcher.png`, `basic_mode.png`, `advanced_mode.png`, `hsr_studio.png`, `batch_export.png`, `game_sources.png`, and added `endfield_studio.png` with real operator portraits (`37/37`).
- **Docs Hub**: Added `docs/INDEX.md` and `docs/ENDFIELD.md`.

## Downloads
- `OpenGacha-2.6.1-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.6.1-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`, 0 MinGW runtime DLLs)
- `SHA256SUMS.txt`
