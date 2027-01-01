# OpenGacha v2.6.2 — Endfield Export Hotfix

## Fixes
- **Fixed `openzenless.config.hidden_subprocess_kwargs` AttributeError** (`openendfield/gui.py`): Replaced nonexistent helper call with cross-platform `creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if cfg.is_windows() else 0`.
- **Isolated Arknights: Endfield Game Root** (`opengacha/launcher_gui.py`): Passed `None` instead of ZZZ's `target_root` when launching Endfield from the Hub so it uses its own `endfield_settings.json` directory.

## Downloads
- `OpenGacha-2.6.2-x86_64.AppImage` (Linux x86_64)
- `OpenGacha-2.6.2-x86_64.exe` (Windows x86_64, Authenticode-safe `RT_RCDATA`, 0 MinGW runtime DLLs)
- `SHA256SUMS.txt`
