#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-2.0.0}"
OUT_DIR="$ROOT_DIR/dist"
BUILD_DIR="$ROOT_DIR/build/win64"

CXX="${MINGW_CXX:-x86_64-w64-mingw32-g++}"
WINDRES="${MINGW_WINDRES:-x86_64-w64-mingw32-windres}"

for req in "$CXX" "$WINDRES" python3; do
    if ! command -v "$req" >/dev/null 2>&1; then
        echo "Missing required build tool: $req" >&2
        exit 1
    fi
done

echo "[build_windows_exe] Building OpenGacha-${VERSION}-x86_64.exe (Authenticode-safe RCDATA)..."
rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR/payload" "$OUT_DIR"

# 1. Stage clean application payload FIRST so payload.zip can be embedded as RT_RCDATA.
PDIR="$BUILD_DIR/payload"
cp "$ROOT_DIR/opengacha.py" "$PDIR/"
cp "$ROOT_DIR/openzenless.py" "$PDIR/"
cp "$ROOT_DIR/run.bat" "$PDIR/"
python3 - "$PDIR/run.bat" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
txt = p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")
p.write_bytes(txt)
PY
cp "$ROOT_DIR/requirements.txt" "$PDIR/"
cp "$ROOT_DIR/texture_sections_index.json" "$PDIR/"
cp "$ROOT_DIR/README.md" "$PDIR/"
[ -f "$ROOT_DIR/game_module.json" ] && cp "$ROOT_DIR/game_module.json" "$PDIR/"
[ -f "$ROOT_DIR/branch_manifest.json" ] && cp "$ROOT_DIR/branch_manifest.json" "$PDIR/"
[ -f "$ROOT_DIR/LICENSE" ] && cp "$ROOT_DIR/LICENSE" "$PDIR/"
cp -a "$ROOT_DIR/opengacha" "$PDIR/"
cp -a "$ROOT_DIR/openzenless" "$PDIR/"
cp -a "$ROOT_DIR/openhkrpg" "$PDIR/"
cp -a "$ROOT_DIR/openendfield" "$PDIR/"
cp -a "$ROOT_DIR/assets" "$PDIR/"
cp -a "$ROOT_DIR/docs" "$PDIR/"

RS_EXE=""
if [ -f "$ROOT_DIR/target/x86_64-pc-windows-msvc/release/opengacha-rs.exe" ]; then
    RS_EXE="$ROOT_DIR/target/x86_64-pc-windows-msvc/release/opengacha-rs.exe"
elif [ -f "$ROOT_DIR/target/x86_64-pc-windows-gnu/release/opengacha-rs.exe" ]; then
    RS_EXE="$ROOT_DIR/target/x86_64-pc-windows-gnu/release/opengacha-rs.exe"
fi
if [ -n "$RS_EXE" ]; then
    mkdir -p "$PDIR/bin"
    cp "$RS_EXE" "$PDIR/bin/opengacha-rs.exe"
    OBJDUMP="${MINGW_OBJDUMP:-x86_64-w64-mingw32-objdump}"
    IMPORTED_DLLS=""
    if command -v "$OBJDUMP" >/dev/null 2>&1; then
        IMPORTED_DLLS="$("$OBJDUMP" -p "$RS_EXE" 2>/dev/null | sed -n 's/.*DLL Name: //p' | tr -d '\r')"
    fi
    if [ -n "$IMPORTED_DLLS" ]; then
        for _bad in vcruntime140 msvcp140; do
            if printf '%s\n' "$IMPORTED_DLLS" | grep -iq "$_bad"; then
                echo "[build_windows_exe] ERROR: opengacha-rs.exe unexpectedly imports VC++ runtime DLL matching $_bad" >&2
                exit 1
            fi
        done
    fi
    _prog_dirs="$("$CXX" -print-search-dirs 2>/dev/null | sed -n 's/^programs: =//p')"
    _lib_dirs="$("$CXX" -print-search-dirs 2>/dev/null | sed -n 's/^libraries: =//p')"
    IFS=':' read -r -a _search_arr <<< "${MINGW_RUNTIME_DIR:-}:${_prog_dirs}:${_lib_dirs}:/usr/x86_64-w64-mingw32/bin:/usr/local/x86_64-w64-mingw32/bin:/usr/x86_64-w64-mingw32/lib"
    for _dll in libstdc++-6.dll libgcc_s_seh-1.dll libwinpthread-1.dll; do
        if [ -n "$IMPORTED_DLLS" ] && ! printf '%s\n' "$IMPORTED_DLLS" | grep -iqx "$_dll"; then
            continue
        fi
        _found=""
        for _d in "${_search_arr[@]}"; do
            if [ -n "$_d" ] && [ -f "$_d/$_dll" ]; then
                _found="$_d/$_dll"
                break
            fi
        done
        if [ -n "$_found" ]; then
            cp "$_found" "$PDIR/bin/$_dll"
        elif [ -n "$IMPORTED_DLLS" ]; then
            echo "[build_windows_exe] ERROR: Imported MinGW DLL not found: $_dll" >&2
            exit 1
        else
            echo "[build_windows_exe] WARNING: MinGW runtime DLL not found: $_dll" >&2
        fi
    done

    if [ -n "${WINDOWS_SIGN_PFX:-}" ] || [ -n "${WINDOWS_SIGN_CMD:-}" ]; then
        bash "$ROOT_DIR/packaging/sign_windows.sh" "$PDIR/bin/opengacha-rs.exe"
    fi
fi
FFI_DLL=""
if [ -f "$ROOT_DIR/target/x86_64-pc-windows-msvc/release/opengacha_ffi.dll" ]; then
    FFI_DLL="$ROOT_DIR/target/x86_64-pc-windows-msvc/release/opengacha_ffi.dll"
elif [ -f "$ROOT_DIR/target/x86_64-pc-windows-gnu/release/opengacha_ffi.dll" ]; then
    FFI_DLL="$ROOT_DIR/target/x86_64-pc-windows-gnu/release/opengacha_ffi.dll"
fi
if [ -n "$FFI_DLL" ]; then
    mkdir -p "$PDIR/bin"
    cp "$FFI_DLL" "$PDIR/bin/opengacha_ffi.dll"
    if command -v "${MINGW_OBJDUMP:-x86_64-w64-mingw32-objdump}" >/dev/null 2>&1; then
        _ffi_dlls="$("${MINGW_OBJDUMP:-x86_64-w64-mingw32-objdump}" -p "$PDIR/bin/opengacha_ffi.dll" 2>/dev/null | sed -n 's/.*DLL Name: //p' | tr -d '\r')"
        for _dll in libstdc++-6.dll libgcc_s_seh-1.dll libwinpthread-1.dll; do
            if printf '%s\n' "$_ffi_dlls" | grep -iqx "$_dll"; then
                echo "[build_windows_exe] ERROR: opengacha_ffi.dll unexpectedly imports MinGW DLL: $_dll" >&2
                exit 1
            fi
        done
        for _bad in vcruntime140 msvcp140; do
            if printf '%s\n' "$_ffi_dlls" | grep -iq "$_bad"; then
                echo "[build_windows_exe] ERROR: opengacha_ffi.dll unexpectedly imports VC++ runtime DLL matching $_bad" >&2
                exit 1
            fi
        done
    fi
fi

mkdir -p "$PDIR/packaging"
cp "$ROOT_DIR/packaging/bootstrap_env.sh" "$PDIR/packaging/"
find "$PDIR" -name "__pycache__" -prune -exec rm -rf {} +
find "$PDIR" -name "*.pyc" -delete

python3 - "$PDIR" "$BUILD_DIR/payload.zip" <<'PY'
import sys, zipfile
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2])
with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for p in sorted(src.rglob("*")):
        if p.is_file():
            zf.write(p, p.relative_to(src).as_posix())
PY
printf '%s' "$VERSION" > "$BUILD_DIR/payload.ver"

# 2. Generate Windows .ico + VERSIONINFO + manifest + RT_RCDATA resource script
python3 - "$ROOT_DIR/assets/OpenGacha_AppLogo.png" "$BUILD_DIR/opengacha.ico" "$BUILD_DIR/opengacha.rc" "$VERSION" <<'PY'
import re, struct, sys
from pathlib import Path

png_path = Path(sys.argv[1])
ico_path = Path(sys.argv[2])
rc_path = Path(sys.argv[3])
version = sys.argv[4]

try:
    from PIL import Image
    import io
    im = Image.open(png_path).convert("RGBA")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    side = max(im.size)
    pad = max(1, int(round(side * 0.06)))
    canvas_side = side + 2 * pad
    sq = Image.new("RGBA", (canvas_side, canvas_side), (0, 0, 0, 0))
    sq.paste(im, ((canvas_side - im.width) // 2, (canvas_side - im.height) // 2), im)
    im = sq
    sizes = [256, 128, 64, 48, 32, 16]
    frames = []
    for sz in sizes:
        buf = io.BytesIO()
        im.resize((sz, sz), Image.Resampling.LANCZOS).save(buf, format="PNG")
        frames.append((sz, buf.getvalue()))
    hdr = struct.pack("<HHH", 0, 1, len(frames))
    entries = []
    offset = 6 + 16 * len(frames)
    for sz, data in frames:
        w = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    ico_path.write_bytes(hdr + b"".join(entries) + b"".join(d for _, d in frames))
except Exception:
    data = png_path.read_bytes()
    hdr = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(data), 22)
    ico_path.write_bytes(hdr + entry + data)

nums = [int(x) for x in re.findall(r"\d+", version)[:3]]
while len(nums) < 3:
    nums.append(0)
ver_csv = f"{nums[0]},{nums[1]},{nums[2]},0"

rc_path.write_text(
    f'1 ICON "opengacha.ico"\n'
    f'101 RCDATA "payload.zip"\n'
    f'102 RCDATA "payload.ver"\n'
    f'1 VERSIONINFO\n'
    f'FILEVERSION {ver_csv}\n'
    f'PRODUCTVERSION {ver_csv}\n'
    f'BEGIN\n'
    f'  BLOCK "StringFileInfo"\n'
    f'  BEGIN\n'
    f'    BLOCK "040904B0"\n'
    f'    BEGIN\n'
    f'      VALUE "CompanyName", "OpenGacha"\n'
    f'      VALUE "FileDescription", "OpenGacha - Multi-Game Asset Launcher & Studio"\n'
    f'      VALUE "FileVersion", "{version}"\n'
    f'      VALUE "InternalName", "OpenGacha"\n'
    f'      VALUE "LegalCopyright", "Copyright (c) OpenGacha Contributors (Apache-2.0)"\n'
    f'      VALUE "OriginalFilename", "OpenGacha.exe"\n'
    f'      VALUE "ProductName", "OpenGacha"\n'
    f'      VALUE "ProductVersion", "{version}"\n'
    f'    END\n'
    f'  END\n'
    f'  BLOCK "VarFileInfo"\n'
    f'  BEGIN\n'
    f'    VALUE "Translation", 0x0409, 1200\n'
    f'  END\n'
    f'END\n'
    f'1 24 "win_launcher.manifest"\n',
    encoding="utf-8",
)
PY

cp "$ROOT_DIR/packaging/win_launcher.manifest" "$BUILD_DIR/win_launcher.manifest"
(
    cd "$BUILD_DIR"
    "$WINDRES" -c65001 opengacha.rc -O coff -o opengacha.res
)

# 3. Compile & link directly into final PE (zero trailing EOF overlay -> clean Authenticode signing)
OUT_EXE="$OUT_DIR/OpenGacha-${VERSION}-x86_64.exe"
"$CXX" -std=c++17 -O2 -s -municode -mwindows \
    "$ROOT_DIR/packaging/win_launcher.cpp" \
    "$BUILD_DIR/opengacha.res" \
    -o "$OUT_EXE" \
    -static -static-libgcc -static-libstdc++ -lgdi32 -luser32 -lshell32

if [ -n "${WINDOWS_SIGN_PFX:-}" ] || [ -n "${WINDOWS_SIGN_CMD:-}" ]; then
    bash "$ROOT_DIR/packaging/sign_windows.sh" "$OUT_EXE"
fi

python3 - "$OUT_EXE" <<'PY'
import sys
from pathlib import Path
out = Path(sys.argv[1])
print(f"Built {out} ({out.stat().st_size / (1024 * 1024):.2f} MiB)")
PY
