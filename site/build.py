#!/usr/bin/env python3
"""Build (and optionally serve) the OpenGacha GitHub Pages site from repo assets."""
from __future__ import annotations

import argparse
import functools
import http.server
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE_SRC = ROOT / "site"

STATIC_FILES = ("index.html", "styles.css", "app.js", "robots.txt", "sitemap.xml", "google874b4b2768c10f8c.html")

MEDIA_MAP: dict[str, Path] = {
    # Brand assets
    "media/brand/OpenGacha_Header.png": ROOT / "assets" / "OpenGacha_Header.png",
    "media/brand/OpenGacha_AppLogo.png": ROOT / "assets" / "OpenGacha_AppLogo.png",
    # Real app screenshots
    "media/screenshots/viewer_3d.png": ROOT / "docs" / "screenshots" / "viewer_3d.png",
    "media/screenshots/endfield_studio.png": ROOT / "docs" / "screenshots" / "endfield_studio.png",
    "media/screenshots/basic_mode.png": ROOT / "docs" / "screenshots" / "basic_mode.png",
    "media/screenshots/launcher.png": ROOT / "docs" / "screenshots" / "launcher.png",
    "media/screenshots/hsr_studio.png": ROOT / "docs" / "screenshots" / "hsr_studio.png",
    "media/screenshots/advanced_mode.png": ROOT / "docs" / "screenshots" / "advanced_mode.png",
    "media/screenshots/batch_export.png": ROOT / "docs" / "screenshots" / "batch_export.png",
    "media/screenshots/game_sources.png": ROOT / "docs" / "screenshots" / "game_sources.png",
    # Game icons & wordmark logos
    "media/games/zzz_icon.png": ROOT / "assets" / "games" / "zzz_icon.png",
    "media/games/zzz_logo.png": ROOT / "assets" / "games" / "zzz_logo.png",
    "media/games/hsr_icon.png": ROOT / "assets" / "games" / "hsr_icon.png",
    "media/games/hsr_logo.png": ROOT / "assets" / "games" / "hsr_logo.png",
    "media/games/endfield_icon.png": ROOT / "assets" / "games" / "endfield_icon.png",
    "media/games/endfield_logo.png": ROOT / "assets" / "games" / "endfield_logo.png",
    "media/games/genshin_icon.png": ROOT / "assets" / "games" / "genshin_icon.png",
    "media/games/hi3_icon.png": ROOT / "assets" / "games" / "hi3_icon.png",
}

_MEDIA_REF_RE = re.compile(r"""media/[A-Za-z0-9_./-]+\.(?:png|jpg|jpeg|webp|svg|ico)""")


def build_site(out_dir: Path) -> None:
    if not SITE_SRC.is_dir():
        raise FileNotFoundError(f"Missing site source directory: {SITE_SRC}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Copy core static files
    for name in STATIC_FILES:
        src = SITE_SRC / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing required site file: {src}")
        shutil.copy2(src, out_dir / name)

    # Prevent Jekyll processing on GitHub Pages
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    # Copy curated media assets
    for rel_dst, src_path in MEDIA_MAP.items():
        if not src_path.is_file():
            raise FileNotFoundError(f"Missing media asset: {src_path} (for {rel_dst})")
        dst = out_dir / rel_dst
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dst)

    # Validate every media/... reference in index.html and app.js exists in output
    referenced: set[str] = set()
    for scan_name in ("index.html", "app.js"):
        text = (out_dir / scan_name).read_text(encoding="utf-8")
        referenced.update(_MEDIA_REF_RE.findall(text))

    missing = sorted(ref for ref in referenced if not (out_dir / ref).is_file())
    if missing:
        raise FileNotFoundError(f"Missing referenced media files in {out_dir}: {missing}")

    print(
        f"Built site at {out_dir} "
        f"({len(STATIC_FILES)} static files, {len(MEDIA_MAP)} media assets, {len(referenced)} verified references)."
    )


def serve_site(out_dir: Path, port: int) -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"Serving {out_dir} at http://127.0.0.1:{port}/ (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped server.")
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build OpenGacha GitHub Pages site.")
    parser.add_argument("--out", default="_site", help="Output directory (default: _site)")
    parser.add_argument("--serve", action="store_true", help="Serve the built site locally on 127.0.0.1")
    parser.add_argument("--port", type=int, default=8080, help="Port for --serve (default: 8080)")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir

    build_site(out_dir)
    if args.serve:
        serve_site(out_dir, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
