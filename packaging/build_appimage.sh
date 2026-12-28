#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-2.0.0}"
ARCH="${ARCH:-$(uname -m)}"
APPDIR="$ROOT/dist/OpenGacha.AppDir"
OUT_APPIMAGE="$ROOT/dist/OpenGacha-${VERSION}-${ARCH}.AppImage"
APPIMAGETOOL="${APPIMAGETOOL:-/tmp/appimagetool-${ARCH}}"

if [ ! -x "$APPIMAGETOOL" ]; then
  echo "Downloading appimagetool ($ARCH)..."
  curl -fsSL -L "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage" -o "$APPIMAGETOOL"
  chmod +x "$APPIMAGETOOL"
fi

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/share/opengacha" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"

cp "$ROOT/opengacha.py" "$ROOT/openzenless.py" "$ROOT/README.md" "$ROOT/requirements.txt" "$ROOT/texture_sections_index.json" "$APPDIR/usr/share/opengacha/"
[ -f "$ROOT/game_module.json" ] && cp "$ROOT/game_module.json" "$APPDIR/usr/share/opengacha/"
[ -f "$ROOT/branch_manifest.json" ] && cp "$ROOT/branch_manifest.json" "$APPDIR/usr/share/opengacha/"
cp "$ROOT/packaging/bootstrap_env.sh" "$APPDIR/usr/share/opengacha/bootstrap_env.sh"
chmod +x "$APPDIR/usr/share/opengacha/bootstrap_env.sh"
cp -r "$ROOT/opengacha" "$ROOT/openzenless" "$ROOT/openhkrpg" "$ROOT/openendfield" "$ROOT/assets" "$ROOT/docs" "$APPDIR/usr/share/opengacha/"
if [ -x "$ROOT/target/release/opengacha-rs" ]; then
  mkdir -p "$APPDIR/usr/share/opengacha/bin"
  cp "$ROOT/target/release/opengacha-rs" "$APPDIR/usr/share/opengacha/bin/opengacha-rs"
  chmod +x "$APPDIR/usr/share/opengacha/bin/opengacha-rs"
fi
if [ -f "$ROOT/target/release/libopengacha_ffi.so" ]; then
  mkdir -p "$APPDIR/usr/share/opengacha/bin"
  cp "$ROOT/target/release/libopengacha_ffi.so" "$APPDIR/usr/share/opengacha/bin/libopengacha_ffi.so"
fi
find "$APPDIR/usr/share/opengacha" -name "__pycache__" -type d -exec rm -rf {} +
find "$APPDIR/usr/share/opengacha" -name "*.py[cod]" -delete

# Generate a square 256x256 PNG icon from OpenGacha_AppLogo.png
python3 - "$ROOT/assets/OpenGacha_AppLogo.png" "$APPDIR/opengacha.png" <<'PY'
import sys
from PIL import Image
src = Image.open(sys.argv[1]).convert("RGBA")
canvas = Image.new("RGBA", (256, 256), (11, 12, 15, 255))
src.thumbnail((256, 256), Image.Resampling.LANCZOS)
x = (256 - src.width) // 2
y = (256 - src.height) // 2
canvas.paste(src, (x, y), src)
canvas.save(sys.argv[2])
PY

cp "$APPDIR/opengacha.png" "$APPDIR/.DirIcon"
cp "$APPDIR/opengacha.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/opengacha.png"

cat > "$APPDIR/OpenGacha.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=OpenGacha
Comment=OpenIV-style multi-game asset launcher, viewer, audio organizer & 3D studio
Exec=opengacha
Icon=opengacha
Categories=Utility;Development;
Terminal=false
DESK
cp "$APPDIR/OpenGacha.desktop" "$APPDIR/usr/share/applications/OpenGacha.desktop"
if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$APPDIR/OpenGacha.desktop"
fi

cat > "$APPDIR/AppRun" <<'RUN'
#!/usr/bin/env bash
set -euo pipefail
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_MAIN="$APPDIR/usr/share/opengacha/opengacha.py"
REQ_FILE="$APPDIR/usr/share/opengacha/requirements.txt"
BOOT="$APPDIR/usr/share/opengacha/bootstrap_env.sh"
if [ "$#" -eq 0 ]; then
  exec bash "$BOOT" "$APP_MAIN" "$REQ_FILE" gui
else
  exec bash "$BOOT" "$APP_MAIN" "$REQ_FILE" "$@"
fi
RUN
chmod +x "$APPDIR/AppRun"

ARCH="$ARCH" "$APPIMAGETOOL" --appimage-extract-and-run "$APPDIR" "$OUT_APPIMAGE"
chmod +x "$OUT_APPIMAGE"
echo "Built AppImage: $OUT_APPIMAGE"
