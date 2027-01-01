# OpenGacha Documentation

Welcome to the OpenGacha documentation hub (**v2.6.1**). OpenGacha is a multi-game asset explorer, native OpenGL 3D viewer, and batch exporter powered by the shared pure-Rust engine `opengacha-rs`.

## Guides
- [User Guide](USER_GUIDE.md) — installation, first-run setup, local/CDN/ADB sources, 3D viewer controls, troubleshooting
- [Arknights: Endfield Guide](ENDFIELD.md) — pure-Rust VFS engine, `endfield-catalog` v2, 13-category Studio UI, portrait & GLB export
- [CLI Reference](CLI.md) — Python launcher and `opengacha-rs` command-line flags
- [Branch Topology](BRANCHES.md) — `MainLauncher`, `ZenlessZoneZero`, `HonkaiStarRail`, and `ArknightsEndfield` ownership
- [Windows Code Signing](WINDOWS_CODE_SIGNING.md) — Authenticode packaging notes

## Releases
- Latest: [PATCH_NOTES_v2.6.1.md](changelogs/PATCH_NOTES_v2.6.1.md)
- Previous: [PATCH_NOTES_v2.6.0.md](changelogs/PATCH_NOTES_v2.6.0.md)
- All changelogs: [`docs/changelogs/`](changelogs/)

## Website
- Live site: [bcan77.github.io/OpenGacha](https://bcan77.github.io/OpenGacha/)
- Source: `site/` (built with `python3 site/build.py --out _site` and deployed via `.github/workflows/pages.yml`)
