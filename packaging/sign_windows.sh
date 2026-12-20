#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 1 ]; then
    echo "Usage: sign_windows.sh <file1.exe> [file2.exe ...]" >&2
    exit 2
fi

SIGN_NAME="${WINDOWS_SIGN_NAME:-OpenGacha}"
SIGN_URL="${WINDOWS_SIGN_URL:-https://github.com/bcan77/OpenGacha}"
TS_PRIMARY="${WINDOWS_SIGN_TIMESTAMP:-http://timestamp.digicert.com}"
TS_FALLBACK="${WINDOWS_SIGN_TIMESTAMP_FALLBACK:-http://timestamp.sectigo.com}"

_pass_arg=()
_cleanup_files=()
cleanup() {
    for f in "${_cleanup_files[@]:-}"; do
        [ -n "$f" ] && rm -f "$f"
    done
}
trap cleanup EXIT

_sign_with_custom() {
    local target="$1"
    local cmd="$WINDOWS_SIGN_CMD"
    if [[ "$cmd" == *"{file}"* ]]; then
        cmd="${cmd//\{file\}/$target}"
        eval "$cmd"
    else
        eval "$cmd \"$target\""
    fi
}

_sign_with_osslsigncode() {
    local target="$1"
    if [ -z "${WINDOWS_SIGN_PFX:-}" ] || [ ! -f "$WINDOWS_SIGN_PFX" ]; then
        echo "[sign_windows] ERROR: WINDOWS_SIGN_PFX is not set or file not found." >&2
        exit 1
    fi
    local tmp_out="${target}.signed.$$"
    _cleanup_files+=("$tmp_out")
    local extra=()
    if [ -n "${WINDOWS_SIGN_PASS_FILE:-}" ] && [ -f "$WINDOWS_SIGN_PASS_FILE" ]; then
        extra+=(-readpass "$WINDOWS_SIGN_PASS_FILE")
    elif [ -n "${WINDOWS_SIGN_PASS:-}" ]; then
        extra+=(-pass "$WINDOWS_SIGN_PASS")
    fi

    if ! osslsigncode sign \
        -pkcs12 "$WINDOWS_SIGN_PFX" \
        "${extra[@]}" \
        -n "$SIGN_NAME" \
        -i "$SIGN_URL" \
        -h sha256 \
        -ts "$TS_PRIMARY" \
        -in "$target" \
        -out "$tmp_out"; then
        echo "[sign_windows] Primary timestamp server failed; retrying fallback..." >&2
        rm -f "$tmp_out"
        osslsigncode sign \
            -pkcs12 "$WINDOWS_SIGN_PFX" \
            "${extra[@]}" \
            -n "$SIGN_NAME" \
            -i "$SIGN_URL" \
            -h sha256 \
            -ts "$TS_FALLBACK" \
            -in "$target" \
            -out "$tmp_out"
    fi
    mv -f "$tmp_out" "$target"
    osslsigncode verify -in "$target"
}

_sign_with_signtool() {
    local target="$1"
    if [ -z "${WINDOWS_SIGN_PFX:-}" ] || [ ! -f "$WINDOWS_SIGN_PFX" ]; then
        echo "[sign_windows] ERROR: WINDOWS_SIGN_PFX is not set or file not found." >&2
        exit 1
    fi
    local extra=(/f "$WINDOWS_SIGN_PFX")
    if [ -n "${WINDOWS_SIGN_PASS:-}" ]; then
        extra+=(/p "$WINDOWS_SIGN_PASS")
    fi
    if ! signtool.exe sign "${extra[@]}" /fd SHA256 /d "$SIGN_NAME" /du "$SIGN_URL" /tr "$TS_PRIMARY" /td SHA256 "$target"; then
        signtool.exe sign "${extra[@]}" /fd SHA256 /d "$SIGN_NAME" /du "$SIGN_URL" /tr "$TS_FALLBACK" /td SHA256 "$target"
    fi
    signtool.exe verify /pa /v "$target"
}

for target in "$@"; do
    if [ ! -f "$target" ]; then
        echo "[sign_windows] ERROR: Target file not found: $target" >&2
        exit 1
    fi
    echo "[sign_windows] Signing $target..."
    if [ -n "${WINDOWS_SIGN_CMD:-}" ]; then
        _sign_with_custom "$target"
    elif command -v osslsigncode >/dev/null 2>&1; then
        _sign_with_osslsigncode "$target"
    elif command -v signtool.exe >/dev/null 2>&1; then
        _sign_with_signtool "$target"
    elif command -v signtool >/dev/null 2>&1; then
        signtool sign /f "${WINDOWS_SIGN_PFX:?WINDOWS_SIGN_PFX required}" ${WINDOWS_SIGN_PASS:+/p "$WINDOWS_SIGN_PASS"} /fd SHA256 /d "$SIGN_NAME" /du "$SIGN_URL" /tr "$TS_PRIMARY" /td SHA256 "$target"
    else
        echo "[sign_windows] ERROR: No signing backend available. Install osslsigncode (Linux/macOS), Windows SDK signtool.exe, or set WINDOWS_SIGN_CMD." >&2
        exit 1
    fi
    echo "[sign_windows] OK: $target"
done
