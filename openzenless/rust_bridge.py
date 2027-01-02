"""Optional native Rust (`opengacha-rs` / legacy `openzenless-rs`) sidecar engine bridge (pure Python stdlib)."""
from __future__ import annotations

import ctypes
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from . import config as cfg


RUST_NATIVE_CONVERT_TYPES = frozenset({
    "Texture2D",
    "Sprite",
    "TextAsset",
    "Material",
    "AnimationClip",
    "Font",
    "Mesh",
    "Shader",
})


_RUST_INFO_CACHE: dict[tuple[str, int, int], dict | None] = {}
_FFI_CACHE: tuple[tuple[str, int, int] | None, object | None] = (None, None)


def find_rust_ffi_lib() -> Path | None:
    """Locate bundled or locally built `opengacha_ffi` shared library (`.dll` / `.so` / `.dylib`)."""
    if cfg.is_windows():
        lib_name = "opengacha_ffi.dll"
    elif sys.platform == "darwin":
        lib_name = "libopengacha_ffi.dylib"
    else:
        lib_name = "libopengacha_ffi.so"
    env_lib = cfg.env_path_any("OPENGACHA_FFI_LIB", "OPENZENLESS_RUST_FFI")
    if env_lib is not None and env_lib.is_file():
        return env_lib
    primary = _pick_newest_existing([
        cfg.APP_DIR / "bin" / lib_name,
        cfg.APP_DIR / "target" / "x86_64-pc-windows-msvc" / "release" / lib_name,
        cfg.APP_DIR / "target" / "release" / lib_name,
        cfg.TOOLS_DIR / "opengacha-rs" / lib_name,
    ])
    if primary is not None:
        return primary
    dbg = cfg.APP_DIR / "target" / "debug" / lib_name
    return dbg if dbg.is_file() else None


def _bind_ffi_signatures(lib) -> None:
    c_u8_p = ctypes.c_void_p
    c_u8_pp = ctypes.POINTER(ctypes.c_void_p)
    c_sz = ctypes.c_size_t
    c_sz_p = ctypes.POINTER(ctypes.c_size_t)
    c_i32 = ctypes.c_int32
    c_u32 = ctypes.c_uint32
    c_u64 = ctypes.c_uint64
    c_f32 = ctypes.c_float
    c_u8 = ctypes.c_uint8
    c_vp = ctypes.c_void_p

    lib.og_ffi_version.argtypes = []
    lib.og_ffi_version.restype = c_u32
    lib.og_free_buf.argtypes = [c_vp, c_sz]
    lib.og_free_buf.restype = None

    lib.og_xxh64.argtypes = [c_u8_p, c_sz, c_u64]
    lib.og_xxh64.restype = c_u64
    lib.og_wwise_fnv1_64.argtypes = [c_u8_p, c_sz]
    lib.og_wwise_fnv1_64.restype = c_u64
    lib.og_wwise_fnv1_32.argtypes = [c_u8_p, c_sz]
    lib.og_wwise_fnv1_32.restype = c_u32

    lib.og_eval_skeleton_frame.argtypes = [
        c_sz, c_vp, c_vp, c_vp, c_vp, c_vp,
        c_vp, c_vp, c_vp, c_vp, c_vp, c_vp, c_vp, c_vp, c_vp,
        c_vp, c_vp, c_vp, c_vp, c_vp,
        c_vp, c_sz, c_vp, c_sz, c_vp, c_sz,
        c_f32, c_u8, c_f32, c_vp, c_sz,
        c_vp, c_vp,
    ]
    lib.og_eval_skeleton_frame.restype = c_i32

    lib.og_build_gpu_bone_palette.argtypes = [
        c_vp, c_sz, c_vp, c_sz, c_vp, c_vp, c_vp, c_sz, c_i32, c_vp, c_sz,
    ]
    lib.og_build_gpu_bone_palette.restype = c_i32

    lib.og_skin_mesh_kbone.argtypes = [c_vp, c_vp, c_vp, c_vp, c_sz, c_sz, c_vp, c_sz, c_vp, c_vp]
    lib.og_skin_mesh_kbone.restype = c_i32

    lib.og_skin_mesh_2bone_legacy.argtypes = [c_vp, c_vp, c_vp, c_vp, c_vp, c_vp, c_sz, c_vp, c_sz, c_vp, c_vp]
    lib.og_skin_mesh_2bone_legacy.restype = c_i32

    lib.og_apply_morph_targets.argtypes = [c_vp, c_vp, c_vp, c_sz, c_sz, c_vp]
    lib.og_apply_morph_targets.restype = c_i32

    lib.og_parse_unity_anim_file.argtypes = [c_u8_p, c_sz, c_sz, c_u8_pp, c_sz_p]
    lib.og_parse_unity_anim_file.restype = c_i32
    lib.og_decode_obj_file.argtypes = [c_u8_p, c_sz, c_u8, c_u8_pp, c_sz_p]
    lib.og_decode_obj_file.restype = c_i32
    lib.og_decode_glb_file.argtypes = [c_u8_p, c_sz, c_u32, c_u8_pp, c_sz_p]
    lib.og_decode_glb_file.restype = c_i32
    lib.og_parse_textmap_bytes.argtypes = [c_u8_p, c_sz, c_u32, c_u8_pp, c_sz_p]
    lib.og_parse_textmap_bytes.restype = c_i32
    lib.og_decode_sophon_manifest.argtypes = [c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_decode_sophon_manifest.restype = c_i32

    lib.og_ozam_open.argtypes = [c_u8_p, c_sz]
    lib.og_ozam_open.restype = c_vp
    lib.og_ozam_close.argtypes = [c_vp]
    lib.og_ozam_close.restype = None
    lib.og_ozam_lookup_key.argtypes = [c_vp, c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_ozam_lookup_key.restype = c_i32
    lib.og_ozam_stats_json.argtypes = [c_vp, c_u8_pp, c_sz_p]
    lib.og_ozam_stats_json.restype = c_i32
    lib.og_ozam_dump_binary.argtypes = [c_vp, c_u8_pp, c_sz_p]
    lib.og_ozam_dump_binary.restype = c_i32

    lib.og_load_game_materials.argtypes = [c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_load_game_materials.restype = c_i32
    lib.og_resolve_material_textures.argtypes = [c_u8_p, c_sz, c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_resolve_material_textures.restype = c_i32
    lib.og_scan_blocks_prio.argtypes = [c_u8_p, c_sz, c_u8_p, c_sz, c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_scan_blocks_prio.restype = c_i32
    lib.og_dir_sizes.argtypes = [c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_dir_sizes.restype = c_i32
    lib.og_catalog_dispatch.argtypes = [c_u8_p, c_sz, c_u8_p, c_sz, c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_catalog_dispatch.restype = c_i32
    lib.og_search_textmap_json.argtypes = [c_u8_p, c_sz, c_u8_p, c_sz, c_u8_p, c_sz, c_sz, c_u8_pp, c_sz_p]
    lib.og_search_textmap_json.restype = c_i32
    lib.og_sha256_file.argtypes = [c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_sha256_file.restype = c_i32
    lib.og_sanitize_text.argtypes = [c_u8_p, c_sz, c_u8_p, c_sz, c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_sanitize_text.restype = c_i32
    lib.og_parse_akpk_file.argtypes = [c_u8_p, c_sz, c_u8_pp, c_sz_p]
    lib.og_parse_akpk_file.restype = c_i32

    # Phase 21 optional symbols (backward-compatible with older FFI libraries)
    for _sym, _args, _res in (
        ("og_endfield_open", [c_u8_p, c_sz], c_vp),
        ("og_endfield_close", [c_vp], None),
        ("og_endfield_extract_portrait", [c_vp, c_u8_p, c_sz, c_u8_p, c_sz, c_u8_p, c_sz], c_i32),
        ("og_hsr_classify_path", [c_u8_p, c_sz, c_u8_pp, c_sz_p], c_i32),
        ("og_parse_bnk_file", [c_u8_p, c_sz, c_u8_pp, c_sz_p], c_i32),
        ("og_decode_wem_bytes", [c_u8_p, c_sz, c_u8_pp, c_sz_p], c_i32),
    ):
        fn = getattr(lib, _sym, None)
        if fn is not None:
            fn.argtypes = _args
            fn.restype = _res


def _load_ffi():
    global _FFI_CACHE
    lib_p = find_rust_ffi_lib()
    if lib_p is None:
        return None
    try:
        st = lib_p.stat()
        key = (str(lib_p), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    if _FFI_CACHE[0] == key:
        return _FFI_CACHE[1]
    try:
        lib = ctypes.CDLL(str(lib_p))
        _bind_ffi_signatures(lib)
        if int(lib.og_ffi_version()) != 1:
            _FFI_CACHE = (key, None)
            return None
        _FFI_CACHE = (key, lib)
        return lib
    except Exception:
        _FFI_CACHE = (key, None)
        return None


def is_rust_ffi_available() -> bool:
    """Return True when the in-process `opengacha_ffi` C-ABI library is loaded and ABI-compatible."""
    return _load_ffi() is not None


def _read_and_free_buf(lib, out_ptr: ctypes.c_void_p, out_len: ctypes.c_size_t) -> bytes:
    length = int(out_len.value)
    ptr_val = out_ptr.value
    if not ptr_val or length <= 0:
        if ptr_val:
            lib.og_free_buf(out_ptr, out_len)
        return b""
    try:
        return ctypes.string_at(ptr_val, length)
    finally:
        lib.og_free_buf(out_ptr, out_len)


def _emit_lines(text: str, log_cb, prefix: str = "[rust]") -> None:
    if text and log_cb is not None:
        for line in text.splitlines():
            if line.strip():
                log_cb(f"{prefix} {line.strip()}")


def _run_rust(args: list[str], *, timeout: int = 120) -> subprocess.CompletedProcess[str] | None:
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    try:
        return subprocess.run(
            [str(bin_p), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **cfg.subprocess_no_window_kwargs(),
        )
    except Exception:
        return None


def _pick_newest_existing(candidates: list[Path]) -> Path | None:
    """Return the existing candidate with the newest mtime (tie-breaking by list order)."""
    best: Path | None = None
    best_mtime = -1
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            mt = cand.stat().st_mtime_ns
        except OSError:
            mt = 0
        if best is None or mt > best_mtime:
            best = cand
            best_mtime = mt
    return best


def find_rust_bin() -> Path | None:
    """Locate bundled or locally built `opengacha-rs` (or legacy `openzenless-rs`) executable."""
    og_exe = "opengacha-rs.exe" if cfg.is_windows() else "opengacha-rs"
    oz_exe = "openzenless-rs.exe" if cfg.is_windows() else "openzenless-rs"
    env_bin = cfg.env_path_any("OPENGACHA_RS_BIN", "OPENZENLESS_RS_BIN")
    if env_bin is not None and env_bin.is_file():
        return env_bin

    # Prefer the newest binary across bundled APP_DIR/bin, target/release, and TOOLS_DIR
    # so Windows app upgrades and local release builds are never shadowed by stale copies.
    og_primary = _pick_newest_existing([
        cfg.APP_DIR / "bin" / og_exe,
        cfg.APP_DIR / "target" / "x86_64-pc-windows-msvc" / "release" / og_exe,
        cfg.APP_DIR / "target" / "release" / og_exe,
        cfg.TOOLS_DIR / "opengacha-rs" / og_exe,
    ])
    if og_primary is not None:
        return og_primary

    og_debug = cfg.APP_DIR / "target" / "debug" / og_exe
    if og_debug.is_file():
        return og_debug

    oz_primary = _pick_newest_existing([
        cfg.APP_DIR / "bin" / oz_exe,
        cfg.APP_DIR / "target" / "release" / oz_exe,
        cfg.TOOLS_DIR / "openzenless-rs" / oz_exe,
    ])
    if oz_primary is not None:
        return oz_primary

    oz_debug = cfg.APP_DIR / "target" / "debug" / oz_exe
    if oz_debug.is_file():
        return oz_debug

    for name in (og_exe, "opengacha-rs", oz_exe, "openzenless-rs"):
        which_hit = shutil.which(name)
        if which_hit:
            p = Path(which_hit)
            if p.is_file():
                return p
    return None


def is_rust_accelerator_available() -> bool:
    """Return True when the native `opengacha-rs` / `openzenless-rs` binary is available."""
    return find_rust_bin() is not None


def get_rust_engine_info(*, use_cache: bool = True) -> dict | None:
    """Query `opengacha-rs games --json` (or `--version`) and cache result per binary path."""
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    bin_path_str = str(bin_p)
    try:
        st = bin_p.stat()
        cache_key = (bin_path_str, st.st_mtime_ns, st.st_size)
    except OSError:
        cache_key = (bin_path_str, 0, 0)
    if use_cache and cache_key in _RUST_INFO_CACHE:
        return _RUST_INFO_CACHE[cache_key]
    info: dict | None = None
    try:
        proc = subprocess.run(
            [str(bin_p), "games", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            **cfg.subprocess_no_window_kwargs(),
        )
        if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            parsed = json.loads(proc.stdout)
            if isinstance(parsed, dict):
                parsed["bin_path"] = bin_path_str
                info = parsed
    except Exception:
        info = None
    if info is None:
        try:
            proc2 = subprocess.run(
                [str(bin_p), "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                **cfg.subprocess_no_window_kwargs(),
            )
            if proc2.returncode == 0:
                info = {
                    "engine": bin_p.stem,
                    "version": proc2.stdout.strip(),
                    "capabilities": [],
                    "games": [],
                    "bin_path": bin_path_str,
                }
        except Exception:
            info = None
    if use_cache:
        _RUST_INFO_CACHE[cache_key] = info
    return info


def dump_oz_index_fast(
    blk_paths: list[Path],
    out_jsonl: Path,
    *,
    base_dir: Path | None = None,
    game: str = "zzz",
    log_cb=None,
    timeout: int = 600,
) -> bool:
    """Dump OZ v5 index JSONL natively via `opengacha-rs dump-index` (zero Wine / .NET)."""
    bin_p = find_rust_bin()
    if bin_p is None or not blk_paths:
        return False
    out_p = Path(out_jsonl)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
        for bp in blk_paths:
            bf.write(f"{Path(bp)}\n")
        blk_list_path = Path(bf.name)
    try:
        args = [
            "dump-index",
            "--game",
            str(game or "zzz"),
            "--blk-list",
            str(blk_list_path),
            "--out",
            str(out_p),
        ]
        if base_dir is not None:
            args.extend(["--base-dir", str(Path(base_dir))])
        if log_cb is not None:
            log_cb(f"[rust] Running native OZ indexer: {bin_p.name} dump-index ({len(blk_paths)} bundle(s))")
        proc = subprocess.run(
            [str(bin_p), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **cfg.subprocess_no_window_kwargs(),
        )
        _emit_lines(proc.stdout, log_cb)
        if proc.returncode != 0:
            if proc.stderr:
                _emit_lines(proc.stderr, log_cb, prefix="[rust:err]")
            return False
        return out_p.is_file() and out_p.stat().st_size > 0
    except Exception as exc:
        if log_cb is not None:
            log_cb(f"[rust] dump-index fallback ({exc})")
        return False
    finally:
        blk_list_path.unlink(missing_ok=True)


def build_audio_map_fast(
    game_root: Path,
    out_path: Path,
    *,
    log_cb=None,
) -> bool:
    """Build `.ozam` using `openzenless-rs audio-map build` (~29x faster, zero Wine/.NET)."""
    bin_p = find_rust_bin()
    if bin_p is None:
        return False
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(bin_p),
        "audio-map",
        "build",
        "--root",
        str(Path(game_root)),
        "--out",
        str(out_p),
    ]
    if log_cb is not None:
        log_cb(f"[rust-v2] Running fast native builder: {bin_p.name} audio-map build")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            **cfg.subprocess_no_window_kwargs(),
        )
    except Exception as exc:
        if log_cb is not None:
            log_cb(f"[rust-v2] Fallback to Python builder ({exc})")
        return False

    if proc.stdout and log_cb is not None:
        for line in proc.stdout.splitlines():
            if line.strip():
                log_cb(f"[rust-v2] {line.strip()}")
    if proc.returncode != 0 or not out_p.is_file():
        if log_cb is not None:
            err = (proc.stderr or proc.stdout or "").strip()[-240:]
            log_cb(f"[rust-v2] Fast builder exited {proc.returncode}; falling back ({err})")
        return False
    return True


def parse_res_dat_stats_fast(res_dat_path: Path) -> dict | None:
    """Inspect `Res.dat` header counts via `openzenless-rs res-dat` if available."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(res_dat_path).is_file():
        return None
    try:
        proc = subprocess.run(
            [str(bin_p), "res-dat", str(res_dat_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            **cfg.subprocess_no_window_kwargs(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    out = proc.stdout or ""
    info: dict[str, int] = {}
    for key, rx in (
        ("n_assets", r"assets=(\d+)"),
        ("n_bundles", r"bundles=(\d+)"),
        ("n_blocks", r"blocks=(\d+)"),
        ("bundle_stride", r"stride=(\d+)B"),
    ):
        m = re.search(rx, out)
        if m:
            info[key] = int(m.group(1))
    return info or None


def export_preview_textures_fast(
    blk_paths: list[Path],
    out_dir: Path,
    *,
    asset_filter: str = "",
    log_cb=None,
) -> list[Path] | None:
    """Export Texture2D/Sprite PNGs natively via `openzenless-rs export`, or return `None`."""
    bin_p = find_rust_bin()
    if bin_p is None or not blk_paths:
        return None
    out_p = Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(bin_p),
        "export",
        *(str(Path(p)) for p in blk_paths),
        "--out",
        str(out_p),
        "--types",
        "Texture2D,Sprite",
    ]
    filt = str(asset_filter or "").strip()
    if filt:
        cmd.extend(["--filter", filt])
    if log_cb is not None:
        log_cb(f"[rust-v2] Running native 2D preview export ({len(blk_paths)} .blk)")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            **cfg.subprocess_no_window_kwargs(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    pngs = sorted(
        (p for p in out_p.rglob("*.png") if p.is_file() and p.stat().st_size > 0),
        key=lambda p: p.name.lower(),
    )
    return pngs or None


def unpack_text_assets_fast(
    blk_path: Path,
    out_dir: Path,
    *,
    log_cb=None,
) -> list[Path] | None:
    """Unpack TextAsset payloads natively via `openzenless-rs blk-unpack`, or return `None`."""
    bin_p = find_rust_bin()
    src = Path(blk_path)
    if bin_p is None or not src.is_file():
        return None
    out_p = Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    if log_cb is not None:
        log_cb(f"[rust-v2] Unpacking TextAssets via {bin_p.name}: {src.name}")
    try:
        proc = subprocess.run(
            [str(bin_p), "blk-unpack", str(src), "--out", str(out_p), "--text-assets-only"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            **cfg.subprocess_no_window_kwargs(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    files = sorted(
        (p for p in out_p.rglob("*") if p.is_file() and p.stat().st_size > 0),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    return files or None


def decode_wem_to_wav_fast(
    wem_path: Path,
    wav_path: Path,
    *,
    delete_wem: bool = False,
) -> bool:
    """Decode a single `.wem` file to `.wav` natively (in-process FFI first, CLI fallback)."""
    src = Path(wem_path)
    dst = Path(wav_path)
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    lib = _load_ffi()
    fn = getattr(lib, "og_decode_wem_bytes", None) if lib is not None else None
    if fn is not None:
        try:
            raw = src.read_bytes()
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if fn(raw, len(raw), ctypes.byref(op), ctypes.byref(ol)) == 0:
                wav_bytes = _read_and_free_buf(lib, op, ol)
                if len(wav_bytes) > 44:
                    dst.write_bytes(wav_bytes)
                    if delete_wem:
                        try:
                            src.unlink()
                        except OSError:
                            pass
                    return True
        except Exception:
            pass
    if find_rust_bin() is None:
        return False
    args = ["wem-decode", str(src), "--out", str(dst)]
    if delete_wem:
        args.append("--delete-wem")
    proc = _run_rust(args, timeout=60)
    return bool(proc is not None and proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 44)


def decode_wem_batch_fast(
    wav_jobs: list[tuple[Path, Path]],
    *,
    delete_wem: bool = True,
    log_cb=None,
) -> bool:
    """Decode a batch of `(wem_src, wav_dst)` jobs via `openzenless-rs wem-decode --jobs`."""
    if not wav_jobs or find_rust_bin() is None:
        return False
    with tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, encoding="utf-8") as tf:
        for w_src, w_dst in wav_jobs:
            Path(w_dst).parent.mkdir(parents=True, exist_ok=True)
            tf.write(f"{Path(w_src)}\t{Path(w_dst)}\n")
        tsv_path = Path(tf.name)
    try:
        args = ["wem-decode", "--jobs", str(tsv_path)]
        if delete_wem:
            args.append("--delete-wem")
        proc = _run_rust(args, timeout=600)
        if proc is None:
            return False
        _emit_lines(proc.stdout, log_cb)
        return proc.returncode == 0
    finally:
        tsv_path.unlink(missing_ok=True)


def scan_blk_json_fast(
    blk_path: Path,
    out_dir: Path,
    *,
    types: list[str] | None = None,
    game: str = "zzz",
    log_cb=None,
) -> tuple[bool, str]:
    """Dump Unity JSON summaries from a `.blk`/`.block` natively via `opengacha-rs export --mode json`."""
    src = Path(blk_path)
    if not src.is_file() or find_rust_bin() is None:
        return False, ""
    out_p = Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    use_types = [t.strip() for t in (types or []) if t and t.strip()] or [
        "Texture2D",
        "Material",
        "Shader",
        "Mesh",
        "GameObject",
        "TextAsset",
        "MonoBehaviour",
        "Sprite",
        "AudioClip",
    ]
    args = []
    if game and game.lower() != "zzz":
        args.extend(["--game", game.lower()])
    args.extend([
        "export",
        str(src),
        "--out",
        str(out_p),
        "--mode",
        "json",
        "--types",
        ",".join(use_types),
        "--group-assets",
        "bytype",
    ])
    proc = _run_rust(args, timeout=300)
    if proc is None:
        return False, ""
    log_text = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    _emit_lines(proc.stdout, log_cb)
    return proc.returncode == 0, log_text


def export_blks_fast(
    blk_paths: list[Path],
    out_dir: Path,
    *,
    types: list[str],
    export_mode: str = "Convert",
    name_filter: str = "",
    container_hash_file: Path | None = None,
    cab_filter: str = "",
    group_assets: str = "ByType",
    mesh_format: str = "glb",
    game: str = "zzz",
    log_cb=None,
    timeout: int = 300,
) -> int | None:
    """Export supported Unity asset types natively via `openzenless-rs export`, or return `None` to fall back."""
    bin_p = find_rust_bin()
    if bin_p is None or not blk_paths:
        return None
    mode = (export_mode or "Convert").strip().lower()
    if mode not in ("convert", "raw", "json"):
        return None
    clean_types = [t.strip() for t in (types or ()) if t and t.strip()]
    if not clean_types:
        return None
    if mode == "convert" and not (set(clean_types) <= RUST_NATIVE_CONVERT_TYPES):
        return None

    out_p = Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    gmode = "bysource" if (group_assets or "").strip().lower() == "bysource" else "bytype"
    mfmt = "obj" if (mesh_format or "").strip().lower() == "obj" else "glb"

    blk_list_path: Path | None = None
    try:
        args: list[str] = []
        if game:
            args.extend(["--game", game.lower()])
        args.append("export")
        if len(blk_paths) == 1:
            args.append(str(Path(blk_paths[0])))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{Path(p)}\n")
                blk_list_path = Path(bf.name)
            args.extend(["--blk-list", str(blk_list_path)])

        args.extend([
            "--out",
            str(out_p),
            "--types",
            ",".join(clean_types),
            "--mode",
            mode,
            "--group-assets",
            gmode,
            "--format",
            mfmt,
        ])
        filt = (name_filter or "").strip()
        if filt:
            args.extend(["--filter-regex", filt])
        if container_hash_file is not None:
            args.extend(["--container-hash-file", str(Path(container_hash_file))])
        cf = (cab_filter or "").strip()
        if cf:
            args.extend(["--cab-filter", cf])

        if log_cb is not None:
            log_cb(f"[rust-v2] Running {bin_p.name} export ({mode}: {','.join(clean_types)}, {len(blk_paths)} source(s))")
        proc = _run_rust(args, timeout=timeout)
        if proc is None:
            return None
        _emit_lines(proc.stdout, log_cb)
        if proc.returncode != 0 and proc.stderr:
            _emit_lines(proc.stderr, log_cb, prefix="[rust:err]")
        return proc.returncode
    finally:
        if blk_list_path is not None:
            blk_list_path.unlink(missing_ok=True)


def extract_map_lights_fast(
    map_name: str,
    targets: list[tuple[Path, str]],
    out_path: Path,
    *,
    max_lights: int = 512,
    log_cb=None,
) -> Path | None:
    """Extract `scene_lights.json` natively via `openzenless-rs extract-lights`."""
    if not targets or find_rust_bin() is None:
        return None
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, encoding="utf-8") as tf:
        for bp, cab in targets:
            tf.write(f"{Path(bp)}\t{cab or ''}\n")
        tsv_path = Path(tf.name)
    try:
        proc = _run_rust(
            [
                "--game",
                "zzz",
                "extract-lights",
                "--map-name",
                str(map_name),
                "--out",
                str(out_p),
                "--max-lights",
                str(int(max_lights)),
                "--targets-file",
                str(tsv_path),
            ],
            timeout=180,
        )
        if proc is None:
            return None
        _emit_lines(proc.stdout, log_cb)
        if proc.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 16:
            return out_p
        if proc.returncode != 0 and proc.stderr:
            _emit_lines(proc.stderr, log_cb, prefix="[rust:err]")
        return None
    finally:
        tsv_path.unlink(missing_ok=True)


def export_scene_glb_fast(
    blk_paths: list[Path],
    scene_out: Path,
    *,
    filter_substr: str = "",
    cab_filter: str = "",
    container_hash_file: Path | None = None,
    anim_hash_file: Path | None = None,
    skip_proxies: bool = False,
    include_animations: bool = True,
    sidecar_types: list[str] | None = None,
    game: str = "zzz",
    log_cb=None,
    timeout: int = 360,
) -> Path | None:
    """Export a filtered multi-`.blk` hierarchy into a rigged `.glb` via `opengacha-rs export --scene`."""
    if not blk_paths or find_rust_bin() is None:
        return None
    out_file = Path(scene_out)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    blk_list_path: Path | None = None
    try:
        args: list[str] = []
        if game:
            args.extend(["--game", game.lower()])
        args.append("export")
        if len(blk_paths) == 1:
            args.append(str(Path(blk_paths[0])))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{Path(p)}\n")
                blk_list_path = Path(bf.name)
            args.extend(["--blk-list", str(blk_list_path)])
        args.extend(["--out", str(out_file.parent), "--scene", "--scene-out", str(out_file)])
        if sidecar_types:
            clean_st = [str(t).strip() for t in sidecar_types if str(t).strip() in RUST_NATIVE_CONVERT_TYPES]
            if clean_st:
                args.extend(["--types", ",".join(clean_st), "--group-assets", "bytype"])
        filt = (filter_substr or "").strip()
        if filt:
            args.extend(["--filter", filt])
        cab_f = (cab_filter or "").strip()
        if cab_f:
            args.extend(["--cab-filter", cab_f])
        if container_hash_file is not None and Path(container_hash_file).is_file():
            args.extend(["--container-hash-file", str(Path(container_hash_file))])
        if anim_hash_file is not None and Path(anim_hash_file).is_file():
            args.extend(["--anim-hash-file", str(Path(anim_hash_file))])
        if skip_proxies:
            args.append("--skip-proxies")
        if not include_animations:
            args.append("--no-animations")
        proc = _run_rust(args, timeout=max(60, int(timeout)))
        if proc is None:
            return None
        _emit_lines(proc.stdout, log_cb)
        if proc.returncode == 0 and out_file.is_file() and out_file.stat().st_size > 0:
            return out_file
        if proc.returncode != 0 and proc.stderr:
            _emit_lines(proc.stderr, log_cb, prefix="[rust:err]")
        return None
    finally:
        if blk_list_path is not None:
            blk_list_path.unlink(missing_ok=True)


def extract_nap_res_dat_fast(
    blk_path: Path,
    out_dat: Path | None = None,
    *,
    timeout: int = 90,
) -> bytes | None:
    """Extract raw ZZZ `NapAssetBundleIndexAsset` (`Res.dat`) bytes natively via `opengacha-rs`."""
    bin_p = find_rust_bin()
    src = Path(blk_path)
    if bin_p is None or not src.is_file():
        return None
    tmp_out: Path | None = None
    target = Path(out_dat) if out_dat is not None else None
    try:
        if target is None:
            with tempfile.NamedTemporaryFile(suffix=".dat", delete=False) as tf:
                tmp_out = Path(tf.name)
            target = tmp_out
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
        proc = _run_rust(
            ["--game", "zzz", "res-dat", str(src), "--extract-out", str(target)],
            timeout=max(30, int(timeout)),
        )
        if proc is None or proc.returncode != 0 or not target.is_file():
            return None
        raw = target.read_bytes()
        return raw if len(raw) > 16 else None
    except Exception:
        return None
    finally:
        if tmp_out is not None:
            tmp_out.unlink(missing_ok=True)


_OGANIM_MAGIC = b"OGANIM01"


def decode_oganim_bytes(buf: bytes) -> tuple[str, float, dict, dict, dict, dict] | None:
    """Decode compact little-endian `.oganim` v1 bytes into NumPy curve dictionaries."""
    if not buf or len(buf) < 20 or buf[:8] != _OGANIM_MAGIC:
        return None
    import numpy as np

    mv = memoryview(buf)
    pos = 8
    (ver, duration, name_len) = struct.unpack_from("<IfI", mv, pos)
    pos += 12
    if ver != 1 or pos + name_len > len(mv):
        return None
    name = bytes(mv[pos : pos + name_len]).decode("utf-8", errors="replace")
    pos += name_len

    def _read_section(dim: int) -> dict[str, tuple[np.ndarray, np.ndarray]] | None:
        nonlocal pos
        if pos + 4 > len(mv):
            return None
        (n_curves,) = struct.unpack_from("<I", mv, pos)
        pos += 4
        ordered: list[tuple[np.ndarray, np.ndarray]] = []
        cmap: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for _ in range(n_curves):
            if pos + 4 > len(mv):
                return None
            (klen,) = struct.unpack_from("<I", mv, pos)
            pos += 4
            if pos + klen + 4 > len(mv):
                return None
            key = bytes(mv[pos : pos + klen]).decode("utf-8", errors="replace")
            pos += klen
            (n_keys,) = struct.unpack_from("<I", mv, pos)
            pos += 4
            t_bytes = n_keys * 4
            v_bytes = n_keys * dim * 4
            if pos + t_bytes + v_bytes > len(mv):
                return None
            t_arr = np.frombuffer(mv, dtype="<f4", count=n_keys, offset=pos).copy()
            pos += t_bytes
            v_flat = np.frombuffer(mv, dtype="<f4", count=n_keys * dim, offset=pos).copy()
            pos += v_bytes
            v_arr = v_flat.reshape((n_keys, dim)) if dim > 1 else v_flat
            pair = (t_arr, v_arr)
            ordered.append(pair)
            cmap[key] = pair
        if pos + 4 > len(mv):
            return None
        (n_aliases,) = struct.unpack_from("<I", mv, pos)
        pos += 4
        for _ in range(n_aliases):
            if pos + 4 > len(mv):
                return None
            (alen,) = struct.unpack_from("<I", mv, pos)
            pos += 4
            if pos + alen + 4 > len(mv):
                return None
            alias = bytes(mv[pos : pos + alen]).decode("utf-8", errors="replace")
            pos += alen
            (target_idx,) = struct.unpack_from("<I", mv, pos)
            pos += 4
            if target_idx < len(ordered) and alias not in cmap:
                cmap[alias] = ordered[target_idx]
        return cmap

    rot = _read_section(4)
    pos_c = _read_section(3)
    scale = _read_section(3)
    bs = _read_section(1)
    if rot is None or pos_c is None or scale is None or bs is None:
        return None
    return name, max(float(duration), 0.001), rot, pos_c, scale, bs


def parse_unity_anim_fast(
    path: Path,
    *,
    max_keys: int = 1200,
    min_bytes: int = 200_000,
    timeout: int = 60,
) -> tuple[str, float, dict, dict, dict, dict] | None:
    """Parse large Unity YAML `.anim` files via `opengacha-rs parse-anim --stdout`."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return None
    lib = _load_ffi()
    if lib is not None:
        try:
            pb = str(p).encode("utf-8")
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_parse_unity_anim_file(pb, len(pb), int(max_keys), ctypes.byref(op), ctypes.byref(ol)) == 0:
                raw = _read_and_free_buf(lib, op, ol)
                if raw:
                    decoded = decode_oganim_bytes(raw)
                    if decoded is not None:
                        return decoded
        except Exception:
            pass
    if min_bytes > 0 and st.st_size < min_bytes:
        return None
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    try:
        proc = subprocess.run(
            [str(bin_p), "parse-anim", str(p), "--stdout", "--max-keys", str(int(max_keys))],
            capture_output=True,
            text=False,
            timeout=timeout,
            **cfg.subprocess_no_window_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        return decode_oganim_bytes(proc.stdout)
    except Exception:
        return None


def diff_res_dat_files_fast(old_path: Path, new_path: Path, *, timeout: int = 60) -> dict | None:
    """Compare two ZZZ `Res.dat` files natively via `opengacha-rs diff-res-dat --json`."""
    proc = _run_rust(
        ["diff-res-dat", str(Path(old_path)), str(Path(new_path)), "--json"],
        timeout=timeout,
    )
    if proc is None or proc.returncode != 0 or not proc.stdout.strip().startswith("{"):
        return None
    try:
        data = json.loads(proc.stdout)
        if not isinstance(data, dict):
            return None
        data["added_asset_hashes"] = {int(h) for h in (data.get("added_asset_hashes") or ())}
        data["added_bundle_hashes"] = {int(h) for h in (data.get("added_bundle_hashes") or ())}
        return data
    except Exception:
        return None


def decode_sophon_manifest_fast(pb_path: Path, *, timeout: int = 60) -> list[dict] | None:
    """Decode a decompressed Sophon `.pb` manifest via FFI or `opengacha-rs sophon --json`."""
    p = Path(pb_path)
    lib = _load_ffi()
    if lib is not None and p.is_file():
        try:
            raw = p.read_bytes()
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_decode_sophon_manifest(raw, len(raw), ctypes.byref(op), ctypes.byref(ol)) == 0:
                parsed = json.loads(_read_and_free_buf(lib, op, ol).decode("utf-8"))
                if isinstance(parsed, list):
                    return parsed
        except Exception:
            pass
    proc = _run_rust(["sophon", str(p), "--json"], timeout=timeout)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip().startswith("["):
        return None
    try:
        parsed = json.loads(proc.stdout)
        return parsed if isinstance(parsed, list) else None
    except Exception:
        return None


def verify_files_md5_fast(
    root: Path,
    jobs: list[tuple[str, int, str]],
    *,
    timeout: int = 300,
) -> set[str] | None:
    """Verify local CDN workspace files in parallel via `opengacha-rs sophon verify`."""
    if not jobs or find_rust_bin() is None:
        return None
    with tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, encoding="utf-8") as tf:
        for rel, size, md5 in jobs:
            clean_rel = str(rel).replace("\t", "").replace("\n", "")
            tf.write(f"{clean_rel}\t{int(size)}\t{str(md5 or '').strip()}\n")
        tsv_path = Path(tf.name)
    try:
        proc = _run_rust(
            ["sophon", "verify", "--root", str(Path(root)), "--jobs", str(tsv_path)],
            timeout=timeout,
        )
        if proc is None or proc.returncode != 0 or not proc.stdout.strip().startswith("{"):
            return None
        data = json.loads(proc.stdout)
        verified = data.get("verified") if isinstance(data, dict) else None
        if not isinstance(verified, list):
            return None
        return {str(x) for x in verified}
    except Exception:
        return None
    finally:
        tsv_path.unlink(missing_ok=True)


def scan_vfx_index_fast(
    jsonl_path: Path,
    *,
    min_bytes: int = 8 * 1024 * 1024,
    timeout: int = 60,
) -> tuple[list[dict], list[dict]] | None:
    """Scan ZZZ `oz_index_records.jsonl` for `Eff_*` and `AnimatorEventPattern_*_Effect` in Rust."""
    p = Path(jsonl_path)
    try:
        st = p.stat()
    except OSError:
        return None
    if min_bytes > 0 and st.st_size < min_bytes:
        return None
    proc = _run_rust(["scan-vfx", str(p), "--json"], timeout=timeout)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip().startswith("{"):
        return None
    try:
        data = json.loads(proc.stdout)
        eff = data.get("eff_prefabs")
        ev = data.get("evpats")
        if isinstance(eff, list) and isinstance(ev, list):
            return eff, ev
        return None
    except Exception:
        return None


_OGSCEN_MAGIC = b"OGSCEN01"


def decode_ogscene_bytes(buf: bytes) -> dict | None:
    """Decode compact little-endian `OGSCEN01` bytes into NumPy scene arrays."""
    if not buf or len(buf) < 40 or buf[:8] != _OGSCEN_MAGIC:
        return None
    import numpy as np

    mv = memoryview(buf)
    pos = 8
    ver, cx, cy, cz, radius, bmin_y, total_verts, total_tris = struct.unpack_from("<IfffffII", mv, pos)
    pos += 32
    if ver != 1:
        return None

    def _r_str() -> str | None:
        nonlocal pos
        if pos + 4 > len(mv):
            return None
        (slen,) = struct.unpack_from("<I", mv, pos)
        pos += 4
        if pos + slen > len(mv):
            return None
        s = bytes(mv[pos : pos + slen]).decode("utf-8", errors="replace")
        pos += slen
        return s

    def _r_arr(dtype_str: str, count: int, item_bytes: int):
        nonlocal pos
        nbytes = count * item_bytes
        if pos + nbytes > len(mv):
            return None
        arr = np.frombuffer(mv, dtype=dtype_str, count=count, offset=pos).copy()
        pos += nbytes
        return arr

    if pos + 4 > len(mv):
        return None
    (n_imgs,) = struct.unpack_from("<I", mv, pos)
    pos += 4
    images: dict[int, tuple[bytes, int, int, int, float]] = {}
    for _ in range(n_imgs):
        if pos + 21 > len(mv):
            return None
        img_idx, iw, ih, min_a, mean_a, rlen = struct.unpack_from("<IIIBfI", mv, pos)
        pos += 21
        if pos + rlen > len(mv):
            return None
        rgba = bytes(mv[pos : pos + rlen])
        pos += rlen
        images[int(img_idx)] = (rgba, int(iw), int(ih), int(min_a), float(mean_a))

    if pos + 4 > len(mv):
        return None
    (n_bones,) = struct.unpack_from("<I", mv, pos)
    pos += 4
    bones = []
    for _ in range(n_bones):
        bname = _r_str()
        if bname is None or pos + 4 + 26 * 4 > len(mv):
            return None
        (parent,) = struct.unpack_from("<i", mv, pos)
        pos += 4
        t = _r_arr("<f4", 3, 4)
        q = _r_arr("<f4", 4, 4)
        s = _r_arr("<f4", 3, 4)
        rw = _r_arr("<f4", 16, 4)
        if t is None or q is None or s is None or rw is None:
            return None
        bones.append({
            "name": bname,
            "parent": int(parent),
            "translation": t,
            "rotation": q,
            "scale": s,
            "rest_world": rw.reshape((4, 4)),
        })

    if pos + 4 > len(mv):
        return None
    (n_skins,) = struct.unpack_from("<I", mv, pos)
    pos += 4
    skins = []
    for _ in range(n_skins):
        if pos + 4 > len(mv):
            return None
        (nj,) = struct.unpack_from("<I", mv, pos)
        pos += 4
        jb = _r_arr("<i4", nj, 4)
        rm = _r_arr("<f4", nj * 16, 4)
        if jb is None or rm is None:
            return None
        skins.append((jb.tolist(), rm.reshape((nj, 4, 4))))

    if pos + 4 > len(mv):
        return None
    (n_sms,) = struct.unpack_from("<I", mv, pos)
    pos += 4
    alpha_names = ("OPAQUE", "MASK", "BLEND")
    submeshes = []
    for _ in range(n_sms):
        n_name = _r_str()
        m_name = _r_str()
        mat_name = _r_str()
        if n_name is None or m_name is None or mat_name is None:
            return None
        if pos + 16 + 4 + 24 + 20 + 16 + 24 + 14 > len(mv):
            return None
        c0, c1, c2, c3 = struct.unpack_from("<4f", mv, pos)
        pos += 16
        has_bcf, amode, dside, is180 = struct.unpack_from("<BBBB", mv, pos)
        pos += 4
        acut, metal, rough, ef0, ef1, ef2 = struct.unpack_from("<6f", mv, pos)
        pos += 24
        bct_src, em_src, bct_ti, em_ti, sk_i = struct.unpack_from("<5i", mv, pos)
        pos += 20
        scx, scy, scz, srad = struct.unpack_from("<4f", mv, pos)
        pos += 16
        pmnx, pmny, pmnyz, pmxx, pmxy, pmxz = struct.unpack_from("<6f", mv, pos)
        pos += 24
        n_verts, n_idx, has_uvs, has_skin, n_morphs = struct.unpack_from("<IIBB I", mv, pos)
        pos += 14

        positions = _r_arr("<f4", n_verts * 3, 4)
        normals = _r_arr("<f4", n_verts * 3, 4)
        if positions is None or normals is None:
            return None
        positions = positions.reshape((n_verts, 3))
        normals = normals.reshape((n_verts, 3))
        uvs = None
        if has_uvs:
            uv_flat = _r_arr("<f4", n_verts * 2, 4)
            if uv_flat is None:
                return None
            uvs = uv_flat.reshape((n_verts, 2))
        indices = _r_arr("<u4", n_idx, 4)
        if indices is None:
            return None
        bp = bn = sj = sw = None
        if has_skin:
            bp = _r_arr("<f4", n_verts * 3, 4)
            bn = _r_arr("<f4", n_verts * 3, 4)
            sj = _r_arr("<i4", n_verts * 4, 4)
            sw = _r_arr("<f4", n_verts * 4, 4)
            if bp is None or bn is None or sj is None or sw is None:
                return None
            bp = bp.reshape((n_verts, 3))
            bn = bn.reshape((n_verts, 3))
            sj = sj.reshape((n_verts, 4))
            sw = sw.reshape((n_verts, 4))
        morphs = []
        for _ in range(n_morphs):
            mn = _r_str()
            if mn is None:
                return None
            md = _r_arr("<f4", n_verts * 3, 4)
            if md is None:
                return None
            morphs.append((mn, md.reshape((n_verts, 3))))

        submeshes.append({
            "node_name": n_name,
            "mesh_name": m_name,
            "mat_name": mat_name,
            "color": (c0, c1, c2, c3),
            "has_bcf": bool(has_bcf),
            "alpha_mode": alpha_names[amode] if amode < 3 else "OPAQUE",
            "alpha_cutoff": float(acut),
            "double_sided": bool(dside),
            "is_180y_obj": bool(is180),
            "metallic": float(metal),
            "roughness": float(rough),
            "emissive_factor": (ef0, ef1, ef2),
            "bct_src": int(bct_src),
            "em_src": int(em_src),
            "bct_tex_idx": int(bct_ti),
            "em_tex_idx": int(em_ti),
            "skin_idx": int(sk_i),
            "center": (scx, scy, scz),
            "bound_radius": float(srad),
            "pmin": (pmnx, pmny, pmnyz),
            "pmax": (pmxx, pmxy, pmxz),
            "positions": positions,
            "normals": normals,
            "uvs": uvs,
            "indices": indices,
            "bind_positions": bp,
            "bind_normals": bn,
            "skin_joints": sj,
            "skin_weights": sw,
            "morph_targets": morphs,
        })

    return {
        "center": np.array([cx, cy, cz], dtype=np.float32),
        "radius": float(radius),
        "bmin_y": float(bmin_y),
        "total_verts": int(total_verts),
        "total_tris": int(total_tris),
        "images": images,
        "bones": bones,
        "skins": skins,
        "submeshes": submeshes,
    }


def decode_glb_scene_fast(
    path: Path,
    *,
    max_tex_dim: int = 0,
    min_bytes: int = 256_000,
    timeout: int = 120,
) -> dict | None:
    """Pre-decode a `.glb` scene in parallel via `opengacha-rs decode-glb --stdout`."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return None
    lib = _load_ffi()
    if lib is not None:
        try:
            pb = str(p).encode("utf-8")
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_decode_glb_file(pb, len(pb), int(max_tex_dim), ctypes.byref(op), ctypes.byref(ol)) == 0:
                raw = _read_and_free_buf(lib, op, ol)
                if raw:
                    decoded = decode_ogscene_bytes(raw)
                    if decoded is not None:
                        return decoded
        except Exception:
            pass
    if min_bytes > 0 and st.st_size < min_bytes:
        return None
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    try:
        proc = subprocess.run(
            [str(bin_p), "decode-glb", str(p), "--stdout", "--max-tex-dim", str(int(max_tex_dim))],
            capture_output=True,
            text=False,
            timeout=timeout,
            **cfg.subprocess_no_window_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        return decode_ogscene_bytes(proc.stdout)
    except Exception:
        return None


def merge_glbs_fast(
    chunk_paths: list[Path],
    out_path: Path,
    *,
    log_cb=None,
    timeout: int = 120,
) -> dict | None:
    """Merge multiple binary glTF 2.0 (`.glb`) chunks natively via `opengacha-rs merge-glb`."""
    bin_p = find_rust_bin()
    if bin_p is None or not chunk_paths:
        return None
    list_tmp: Path | None = None
    try:
        args = ["merge-glb"]
        if len(chunk_paths) > 4:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".txt", prefix="og_glb_list_", delete=False, encoding="utf-8"
            ) as tf:
                list_tmp = Path(tf.name)
                tf.write("\n".join(str(p) for p in chunk_paths) + "\n")
            args.extend(["--list", str(list_tmp)])
        else:
            args.extend(str(p) for p in chunk_paths)
        args.extend(["--out", str(out_path), "--json"])
        proc = _run_rust(args, timeout=timeout)
        if proc is None or proc.returncode != 0 or not out_path.is_file():
            return None
        data = json.loads((proc.stdout or "").strip() or "{}")
        if log_cb is not None and isinstance(data.get("stats"), dict):
            st = data["stats"]
            _emit_lines(
                f"Merged {st.get('chunks', len(chunk_paths))} GLB chunk(s) -> {out_path.name} "
                f"({st.get('images', 0)} unique images, {st.get('nodes', 0)} nodes, "
                f"{st.get('culled_mesh_nodes', 0)} culled) in {data.get('elapsed_ms', 0):.1f} ms",
                log_cb,
                prefix="[rust]",
            )
        return data
    except Exception:
        return None
    finally:
        if list_tmp is not None:
            list_tmp.unlink(missing_ok=True)


def resolve_nap_res_dat_fast(
    res_dat_path: Path,
    *,
    path_hashes=(),
    bundle_hashes=(),
    queries: list[dict] | None = None,
    include_deps: bool = True,
    hops: int | None = None,
    map_index_jsonl: Path | None = None,
    timeout: int = 60,
) -> dict | None:
    """Resolve ZZZ `Res.dat` `.blk` & bundle dependencies natively without parsing into Python dicts."""
    bin_p = find_rust_bin()
    p = Path(res_dat_path)
    if bin_p is None or not p.is_file():
        return None
    req_tmp: Path | None = None
    try:
        payload: dict = {"include_deps": bool(include_deps)}
        if hops is not None:
            payload["hops"] = int(hops)
        if map_index_jsonl is not None and Path(map_index_jsonl).is_file():
            payload["map_index_jsonl"] = str(map_index_jsonl)
        if queries is not None:
            norm_q = []
            for q in queries:
                nq: dict = {
                    "id": str(q.get("id") or ""),
                    "path_hashes": [str(x) for x in q.get("path_hashes", ()) if x is not None and x != ""],
                    "bundle_hashes": [str(x) for x in q.get("bundle_hashes", ()) if x is not None and x != ""],
                }
                if "include_deps" in q:
                    nq["include_deps"] = bool(q["include_deps"])
                if "hops" in q:
                    nq["hops"] = None if q["hops"] is None else int(q["hops"])
                norm_q.append(nq)
            payload["queries"] = norm_q
        else:
            payload["path_hashes"] = [str(x) for x in path_hashes if x is not None and x != ""]
            payload["bundle_hashes"] = [str(x) for x in bundle_hashes if x is not None and x != ""]
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", prefix="og_res_req_", delete=False, encoding="utf-8"
        ) as tf:
            req_tmp = Path(tf.name)
            json.dump(payload, tf)
        proc = _run_rust(["res-dat", str(p), "--resolve-file", str(req_tmp)], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout)
    except Exception:
        return None
    finally:
        if req_tmp is not None:
            req_tmp.unlink(missing_ok=True)


def parse_vfx_evpat_fast(
    target: Path,
    *,
    timeout: int = 60,
) -> dict[str, list[dict]] | None:
    """Parse OdinSerializer `AnimatorEventPattern_*_Effect.dat` file or dir natively in Rust."""
    bin_p = find_rust_bin()
    p = Path(target)
    if bin_p is None or not p.exists():
        return None
    try:
        proc = _run_rust(["parse-vfx", "--evpat", str(p)], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        data = json.loads(proc.stdout)
        ev = data.get("events")
        if not isinstance(ev, dict):
            return None
        out: dict[str, list[dict]] = {}
        for st, trigs in ev.items():
            norm_list: list[dict] = []
            for tr in trigs:
                if not isinstance(tr, dict):
                    continue
                item = dict(tr)
                for k in ("pos_offset", "rot_offset", "scale"):
                    if isinstance(item.get(k), list):
                        item[k] = tuple(float(v) for v in item[k])
                norm_list.append(item)
            if norm_list:
                out[st] = norm_list
        return out
    except Exception:
        return None


def parse_vfx_raw_dir_fast(
    raw_dir: Path,
    *,
    timeout: int = 60,
) -> dict | None:
    """Parse `Transform/`, `ParticleSystemRenderer/`, and `ParticleSystem/` `.dat` files in parallel via Rust."""
    bin_p = find_rust_bin()
    p = Path(raw_dir)
    if bin_p is None or not p.is_dir():
        return None
    try:
        proc = _run_rust(["parse-vfx", "--raw-dir", str(p)], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        data = json.loads(proc.stdout)
        raw = data.get("raw")
        if not isinstance(raw, dict):
            return None
        transforms = {int(k): v for k, v in (raw.get("transforms") or {}).items()}
        renderers = {int(k): v for k, v in (raw.get("renderers") or {}).items()}
        ps_list = list(raw.get("particle_systems") or [])
        return {
            "transforms": transforms,
            "renderers": renderers,
            "particle_systems": ps_list,
        }
    except Exception:
        return None


def retarget_cab_map_fast(
    cab_bin: Path,
    target_base_win: str,
    *,
    timeout: int = 60,
) -> bool | None:
    """Stream-retarget `Maps/ZZZ.bin` `BaseFolder` natively via `opengacha-rs cab-map retarget`."""
    bin_p = find_rust_bin()
    p = Path(cab_bin)
    if bin_p is None or not p.is_file():
        return None
    try:
        proc = _run_rust(["cab-map", "retarget", str(p), "--base", target_base_win], timeout=timeout)
        if proc is None or proc.returncode != 0:
            return None
        return True
    except Exception:
        return None


def write_cab_map_fast(
    cab_entries: dict,
    base_folder_win: str,
    out_bin: Path,
    *,
    timeout: int = 120,
) -> bool:
    """Write `Maps/ZZZ.bin` CABMap natively via `opengacha-rs cab-map write`."""
    bin_p = find_rust_bin()
    if bin_p is None or not cab_entries:
        return False
    tsv_tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".tsv", prefix="og_cabmap_", delete=False, encoding="utf-8", newline="\n"
        ) as tf:
            tsv_tmp = Path(tf.name)
            for _k, row in cab_entries.items():
                _, cab_name, blk_rel, offset, deps = row
                dep_list = deps or ()
                if (
                    "\t" in cab_name or "\n" in cab_name or "\r" in cab_name
                    or "\t" in blk_rel or "\n" in blk_rel or "\r" in blk_rel
                    or any(("," in d or "\t" in d or "\n" in d or "\r" in d) for d in dep_list)
                ):
                    return False
                tf.write(f"{cab_name}\t{blk_rel}\t{int(offset)}\t{','.join(dep_list)}\n")
        proc = _run_rust(
            ["cab-map", "write", "--entries-tsv", str(tsv_tmp), "--base", base_folder_win, "--out", str(out_bin)],
            timeout=timeout,
        )
        return proc is not None and proc.returncode == 0 and Path(out_bin).is_file()
    except Exception:
        return False
    finally:
        if tsv_tmp is not None:
            tsv_tmp.unlink(missing_ok=True)


def merge_oz_jsonl_fast(
    old_records: Path,
    shard_jsonls: list[Path],
    unchanged_rels: set[str],
    out_records: Path,
    *,
    timeout: int = 180,
) -> bool:
    """Merge unchanged OZ JSONL rows with newly scanned shards natively via Rust."""
    bin_p = find_rust_bin()
    if bin_p is None:
        return False
    rels_tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", prefix="og_unch_", delete=False, encoding="utf-8", newline="\n"
        ) as tf:
            rels_tmp = Path(tf.name)
            for rel in sorted(unchanged_rels):
                if rel:
                    tf.write(f"{rel}\n")
        args = [
            "merge-oz-jsonl",
            "--old", str(old_records),
            "--unchanged-file", str(rels_tmp),
            "--out", str(out_records),
            "--json",
        ]
        for sj in shard_jsonls:
            args.extend(["--shard", str(sj)])
        proc = _run_rust(args, timeout=timeout)
        return proc is not None and proc.returncode == 0 and Path(out_records).is_file()
    except Exception:
        return False
    finally:
        if rels_tmp is not None:
            rels_tmp.unlink(missing_ok=True)


def build_zzz_index_fast(
    jsonl_paths: list[Path],
    out_dir: Path,
    *,
    prio_map: dict[str, tuple[int, float]] | None = None,
    order_map: dict[str, int] | None = None,
    game_root: Path | None = None,
    cab_out: Path | None = None,
    cab_base_win: str | None = None,
    sub_sec_blocks: list[str] | None = None,
    sub_sec_samples: list[str] | None = None,
    textmap_meta: dict | None = None,
    timeout: int = 300,
) -> dict | None:
    """Build all 8 ZZZ OZ v5 JSON index files and optional `Maps/ZZZ.bin` natively in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not jsonl_paths:
        return None
    tmps: list[Path] = []
    try:
        args = ["build-zzz-index", *(str(p) for p in jsonl_paths), "--out-dir", str(out_dir), "--json"]
        if prio_map:
            with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_prio_", delete=False, encoding="utf-8") as tf:
                p = Path(tf.name)
                tmps.append(p)
                json.dump({k: [int(v[0]), float(v[1])] for k, v in prio_map.items()}, tf)
            args.extend(["--prio-json", str(p)])
        if order_map:
            with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_ord_", delete=False, encoding="utf-8") as tf:
                p = Path(tf.name)
                tmps.append(p)
                json.dump({k: int(v) for k, v in order_map.items()}, tf)
            args.extend(["--order-json", str(p)])
        if sub_sec_blocks or sub_sec_samples or textmap_meta:
            with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_meta_", delete=False, encoding="utf-8") as tf:
                p = Path(tf.name)
                tmps.append(p)
                json.dump(
                    {
                        "sub_sec_blocks": list(sub_sec_blocks or ()),
                        "sub_sec_samples": list(sub_sec_samples or ()),
                        "textmap_meta": textmap_meta,
                    },
                    tf,
                )
            args.extend(["--meta-json", str(p)])
        if game_root is not None:
            args.extend(["--game-root", str(game_root)])
        if cab_out is not None and cab_base_win:
            args.extend(["--cab-out", str(cab_out), "--cab-base", str(cab_base_win)])
        proc = _run_rust(args, timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout)
    except Exception:
        return None
    finally:
        for t in tmps:
            t.unlink(missing_ok=True)


def rebuild_zzz_media_fast(
    asset_map_path: Path,
    out_dir: Path,
    *,
    prio_map: dict[str, tuple[int, float]] | None = None,
    sub_sec_blocks: list[str] | None = None,
    sub_sec_samples: list[str] | None = None,
    textmap_meta: dict | None = None,
    timeout: int = 180,
) -> dict | None:
    """Stream `zzz_assets_map.json` to rebuild `oz_media_index.json` & `shaders_index_auto.json` in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(asset_map_path).is_file():
        return None
    tmps: list[Path] = []
    try:
        args = ["rebuild-zzz-media", str(asset_map_path), "--out-dir", str(out_dir), "--json"]
        if prio_map:
            with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_mprio_", delete=False, encoding="utf-8") as tf:
                p = Path(tf.name)
                tmps.append(p)
                json.dump({k: [int(v[0]), float(v[1])] for k, v in prio_map.items()}, tf)
            args.extend(["--prio-json", str(p)])
        if sub_sec_blocks or sub_sec_samples or textmap_meta:
            with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_mmeta_", delete=False, encoding="utf-8") as tf:
                p = Path(tf.name)
                tmps.append(p)
                json.dump(
                    {
                        "sub_sec_blocks": list(sub_sec_blocks or ()),
                        "sub_sec_samples": list(sub_sec_samples or ()),
                        "textmap_meta": textmap_meta,
                    },
                    tf,
                )
            args.extend(["--meta-json", str(p)])
        proc = _run_rust(args, timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout)
    except Exception:
        return None
    finally:
        for t in tmps:
            t.unlink(missing_ok=True)


def detect_english_textmap_fast(src_path: Path, *, timeout: int = 60) -> bool | None:
    """Check whether a `.blk` or raw TextMap binary holds the English localization TextMap."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(src_path).is_file():
        return None
    try:
        proc = _run_rust(["textmap", str(src_path), "--detect-english"], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return bool(json.loads(proc.stdout).get("is_english"))
    except Exception:
        return None


def build_textmap_catalog_names_fast(
    src_path: Path,
    out_json: Path,
    blk_rel: str,
    *,
    timeout: int = 120,
) -> dict | None:
    """Decode English TextMap directly from `.blk`/raw binary and write `oz_textmap_names.json`."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(src_path).is_file():
        return None
    try:
        proc = _run_rust(
            ["textmap", str(src_path), "--catalog-names", str(out_json), "--blk-rel", blk_rel],
            timeout=timeout,
        )
        if proc is None or proc.returncode != 0 or not Path(out_json).is_file():
            return None
        return json.loads(Path(out_json).read_text(encoding="utf-8"))
    except Exception:
        return None


def export_textmap_subtitles_fast(
    src_path: Path,
    dest_dir: Path,
    *,
    timeout: int = 120,
) -> tuple[int, int] | None:
    """Decode English TextMap and write cutscene/dialogue subtitle files atomically."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(src_path).is_file():
        return None
    try:
        proc = _run_rust(["textmap", str(src_path), "--export-subtitles", str(dest_dir)], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        data = json.loads(proc.stdout)
        return int(data.get("cutscene_lines") or 0), int(data.get("dialogue_lines") or 0)
    except Exception:
        return None


def export_textmap_json_fast(
    src_path: Path,
    out_json: Path,
    *,
    timeout: int = 120,
) -> int | None:
    """Decode English TextMap directly from `.blk`/raw binary and write sorted `textmap_en.json`."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(src_path).is_file():
        return None
    try:
        proc = _run_rust(["textmap", str(src_path), "--json-kv", str(out_json)], timeout=timeout)
        if proc is None or proc.returncode != 0 or not Path(out_json).is_file():
            return None
        return int(json.loads(proc.stdout).get("count") or 0)
    except Exception:
        return None


def parse_akpk_fast(pck_path: Path, *, timeout: int = 60) -> dict | None:
    """Parse Wwise `.pck` AKPK entry tables natively in Rust (in-process FFI first, CLI fallback)."""
    p = Path(pck_path)
    if not p.is_file():
        return None
    lib = _load_ffi()
    if lib is not None:
        try:
            pb = str(p).encode("utf-8")
            out_ptr = ctypes.c_void_p()
            out_len = ctypes.c_size_t()
            rc = lib.og_parse_akpk_file(pb, len(pb), ctypes.byref(out_ptr), ctypes.byref(out_len))
            if rc == 0:
                raw = _read_and_free_buf(lib, out_ptr, out_len)
                if raw:
                    return json.loads(raw.decode("utf-8"))
        except Exception:
            pass
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    try:
        proc = _run_rust(["pck-list", str(p), "--json"], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout)
    except Exception:
        return None


def parse_bnk_fast(bnk_path: Path, *, timeout: int = 60) -> dict | None:
    """Parse Wwise `.bnk` BKHD/DIDX/DATA tables natively in Rust (in-process FFI first, CLI fallback)."""
    p = Path(bnk_path)
    if not p.is_file():
        return None
    lib = _load_ffi()
    fn = getattr(lib, "og_parse_bnk_file", None) if lib is not None else None
    if fn is not None:
        try:
            pb = str(p).encode("utf-8")
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if fn(pb, len(pb), ctypes.byref(op), ctypes.byref(ol)) == 0:
                return json.loads(_read_and_free_buf(lib, op, ol).decode("utf-8", errors="replace"))
        except Exception:
            pass
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    try:
        proc = _run_rust(["bnk-info", str(p), "--json"], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout)
    except Exception:
        return None


def index_local_voice_lines_fast(
    files_root: Path,
    ozam_path: Path,
    *,
    timeout: int = 120,
) -> list[dict] | None:
    """Index local `.pck` voice clips natively in parallel via Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(files_root).is_dir() or not Path(ozam_path).is_file():
        return None
    try:
        proc = _run_rust(
            ["audio-index", str(files_root), "--map", str(ozam_path), "--mode", "voices", "--json"],
            timeout=timeout,
        )
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        rows = json.loads(proc.stdout)
        for row in rows:
            langs = row.get("langs") or {}
            row["langs"] = {k: tuple(v) for k, v in langs.items()}
        return rows
    except Exception:
        return None


def index_local_audio_tracks_fast(
    files_root: Path,
    ozam_path: Path | None = None,
    *,
    timeout: int = 180,
) -> dict | None:
    """Single-pass parallel Wwise `.pck`/`.bnk` audio indexer in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(files_root).is_dir():
        return None
    try:
        args = ["audio-index", str(files_root), "--mode", "tracks", "--json"]
        if ozam_path is not None and Path(ozam_path).is_file():
            args.extend(["--map", str(ozam_path)])
        proc = _run_rust(args, timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        data = json.loads(proc.stdout)
        for row in data.get("voices") or ():
            langs = row.get("langs") or {}
            row["langs"] = {k: tuple(v) for k, v in langs.items()}
        return data
    except Exception:
        return None


def scan_audio_groups_fast(
    audio_root: Path,
    ozam_path: Path | None = None,
    *,
    timeout: int = 120,
) -> list[dict] | None:
    """Parallel AKPK header scanner grouping audio packs natively in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(audio_root).exists():
        return None
    try:
        args = ["audio-index", str(audio_root), "--mode", "groups", "--json"]
        if ozam_path is not None and Path(ozam_path).is_file():
            args.extend(["--map", str(ozam_path)])
        proc = _run_rust(args, timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        rows = json.loads(proc.stdout)
        for grp in rows:
            grp["entries"] = [tuple(e) for e in (grp.get("entries") or ())]
        return rows
    except Exception:
        return None


def extract_pck_openzenless_fast(
    source_path: Path,
    out_dir: Path,
    *,
    ozam_path: Path | None = None,
    limit: int = 0,
    multi_pck: bool = False,
    extract_bnk: bool = True,
    decode_wav: bool = False,
    timeout: int = 600,
) -> dict | None:
    """Extract a `.pck` or `.bnk` matching exact OpenGacha output layout natively in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not Path(source_path).is_file():
        return None
    try:
        args = [
            "pck-extract",
            str(source_path),
            "--out", str(out_dir),
            "--layout", "openzenless",
            "--json",
        ]
        if ozam_path is not None and Path(ozam_path).is_file():
            args.extend(["--map", str(ozam_path)])
        if limit > 0:
            args.extend(["--limit", str(int(limit))])
        if multi_pck:
            args.append("--multi-pck")
        if extract_bnk:
            args.append("--extract-bnk")
        if decode_wav:
            args.append("--wav")
        proc = _run_rust(args, timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout).get("stats")
    except Exception:
        return None


def extract_audio_entries_fast(
    entries: list[tuple],
    out_dir: Path,
    *,
    ozam_path: Path | None = None,
    extract_bnk: bool = True,
    decode_wav: bool = False,
    timeout: int = 600,
) -> dict | None:
    """Extract selected audio entry tuples in parallel natively in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not entries:
        return None
    jobs_tmp: Path | None = None
    try:
        payload = [
            {
                "pck_path": str(pck_s),
                "offset": int(off),
                "size": int(sz),
                "rel_dest": str(rel_d),
                "is_bnk": bool(is_bnk),
            }
            for pck_s, off, sz, rel_d, is_bnk in entries
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_ajobs_", delete=False, encoding="utf-8") as tf:
            jobs_tmp = Path(tf.name)
            json.dump(payload, tf)
        args = ["audio-extract-entries", "--jobs", str(jobs_tmp), "--out", str(out_dir), "--json"]
        if ozam_path is not None and Path(ozam_path).is_file():
            args.extend(["--map", str(ozam_path)])
        if extract_bnk:
            args.append("--extract-bnk")
        if decode_wav:
            args.append("--wav")
        proc = _run_rust(args, timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout).get("stats")
    except Exception:
        return None
    finally:
        if jobs_tmp is not None:
            jobs_tmp.unlink(missing_ok=True)


def build_vfx_bundles_fast(
    shared_dep_dir: Path,
    items: list[dict],
    *,
    timeout: int = 180,
) -> dict[str, str] | None:
    """Build one or more `vfx_bundle.json` packages in parallel natively in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None or not items:
        return None
    spec_tmp: Path | None = None
    try:
        payload = {
            "shared_dep_dir": str(shared_dep_dir),
            "items": [
                {
                    "eff_name": str(it["eff_name"]),
                    "eff_dir": str(it["eff_dir"]),
                    "raw_dir": str(it["raw_dir"]),
                    "dep_dir": str(it["dep_dir"]),
                    "allowed_names": list(it["allowed_names"]) if it.get("allowed_names") else None,
                    "allow_unfiltered_dep_fallback": bool(it.get("allow_unfiltered_dep_fallback", True)),
                }
                for it in items
            ],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_vfx_spec_", delete=False, encoding="utf-8") as tf:
            spec_tmp = Path(tf.name)
            json.dump(payload, tf)
        proc = _run_rust(["build-vfx-bundle", "--spec", str(spec_tmp)], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout).get("bundles")
    except Exception:
        return None
    finally:
        if spec_tmp is not None:
            spec_tmp.unlink(missing_ok=True)


def diff_catalog_fast(
    *,
    block_names=(),
    added_asset_hashes=None,
    added_bundle_hashes=None,
    shared_blocks_count: int | None = None,
    old_res_dat: Path | None = None,
    new_res_dat: Path | None = None,
    char_index_path: Path | None = None,
    entities_index_path: Path | None = None,
    map_index_path: Path | None = None,
    media_index_path: Path | None = None,
    timeout: int = 120,
) -> dict | None:
    """Map changed `.blk`s / hashes onto on-disk OZ catalog JSONs natively in Rust."""
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    spec_tmp: Path | None = None
    try:
        payload: dict = {"block_names": [str(b) for b in (block_names or ())]}
        if added_asset_hashes is not None:
            payload["added_asset_hashes"] = [str(h) for h in added_asset_hashes]
        if added_bundle_hashes is not None:
            payload["added_bundle_hashes"] = [str(h) for h in added_bundle_hashes]
        if shared_blocks_count is not None:
            payload["shared_blocks_count"] = int(shared_blocks_count)
        if old_res_dat is not None:
            payload["old_res_dat"] = str(old_res_dat)
        if new_res_dat is not None:
            payload["new_res_dat"] = str(new_res_dat)
        if char_index_path is not None:
            payload["char_index_path"] = str(char_index_path)
        if entities_index_path is not None:
            payload["entities_index_path"] = str(entities_index_path)
        if map_index_path is not None:
            payload["map_index_path"] = str(map_index_path)
        if media_index_path is not None:
            payload["media_index_path"] = str(media_index_path)
        with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="og_diff_", delete=False, encoding="utf-8") as tf:
            spec_tmp = Path(tf.name)
            json.dump(payload, tf)
        proc = _run_rust(["diff-catalog", "--spec", str(spec_tmp)], timeout=timeout)
        if proc is None or proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        return json.loads(proc.stdout)
    except Exception:
        return None
    finally:
        if spec_tmp is not None:
            spec_tmp.unlink(missing_ok=True)


def decode_ogobj_bytes(buf: bytes) -> dict | None:
    """Decode compact `OGOBJ01` bytes returned by `opengacha-rs decode-obj --stdout`."""
    if not buf or len(buf) < 40 or buf[:8] != b"OGOBJ01\x00":
        return None
    flags, n_verts, n_indices, cx, cy, cz, radius, bmin_y = struct.unpack_from("<III5f", buf, 8)
    has_uvs = bool(flags & 1)
    pos = 40
    pos_bytes = n_verts * 3 * 4
    uv_bytes = (n_verts * 2 * 4) if has_uvs else 0
    idx_bytes = n_indices * 4
    if pos + pos_bytes + uv_bytes + idx_bytes > len(buf):
        return None
    try:
        import numpy as np  # type: ignore

        positions = np.frombuffer(buf, dtype=np.float32, count=n_verts * 3, offset=pos).reshape((n_verts, 3)).copy()
        pos += pos_bytes
        uvs = None
        if has_uvs:
            uvs = np.frombuffer(buf, dtype=np.float32, count=n_verts * 2, offset=pos).reshape((n_verts, 2)).copy()
            pos += uv_bytes
        indices = np.frombuffer(buf, dtype=np.uint32, count=n_indices, offset=pos).copy()
        center = np.array([cx, cy, cz], dtype=np.float32)
    except ImportError:
        positions = list(struct.unpack_from(f"<{n_verts * 3}f", buf, pos))
        pos += pos_bytes
        uvs = None
        if has_uvs:
            uvs = list(struct.unpack_from(f"<{n_verts * 2}f", buf, pos))
            pos += uv_bytes
        indices = list(struct.unpack_from(f"<{n_indices}I", buf, pos))
        center = (cx, cy, cz)
    return {
        "has_uvs": has_uvs,
        "n_verts": int(n_verts),
        "n_indices": int(n_indices),
        "center": center,
        "radius": float(radius),
        "bmin_y": float(bmin_y),
        "positions": positions,
        "uvs": uvs,
        "indices": indices,
    }


def decode_obj_fast(
    path: Path,
    *,
    mode: str = "scene",
    min_bytes: int = 65_536,
    timeout: int = 60,
) -> dict | None:
    """Stream-decode a Wavefront `.obj` file natively via FFI or `opengacha-rs decode-obj --stdout`."""
    p = Path(path)
    try:
        st_size = p.stat().st_size
    except OSError:
        return None
    lib = _load_ffi()
    if lib is not None:
        try:
            pb = str(p).encode("utf-8")
            mv = 1 if mode == "vfx" else 0
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_decode_obj_file(pb, len(pb), mv, ctypes.byref(op), ctypes.byref(ol)) == 0:
                raw = _read_and_free_buf(lib, op, ol)
                if raw:
                    decoded = decode_ogobj_bytes(raw)
                    if decoded is not None:
                        return decoded
        except Exception:
            pass
    if min_bytes > 0 and st_size < min_bytes:
        return None
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    try:
        proc = subprocess.run(
            [str(bin_p), "decode-obj", str(p), "--mode", mode, "--stdout"],
            capture_output=True,
            text=False,
            timeout=timeout,
            **cfg.subprocess_no_window_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        return decode_ogobj_bytes(proc.stdout)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Phase 16-20 In-Process FFI & CLI Wrappers
# ---------------------------------------------------------------------------
def xxh64_ffi(data: bytes, seed: int = 0) -> int | None:
    lib = _load_ffi()
    if lib is None:
        return None
    try:
        return int(lib.og_xxh64(data, len(data), int(seed)))
    except Exception:
        return None


def wwise_fnv1_64_ffi(text: str) -> int | None:
    lib = _load_ffi()
    if lib is None:
        return None
    try:
        b = text.encode("utf-8")
        return int(lib.og_wwise_fnv1_64(b, len(b)))
    except Exception:
        return None


def wwise_fnv1_32_ffi(text: str) -> int | None:
    lib = _load_ffi()
    if lib is None:
        return None
    try:
        b = text.encode("utf-8")
        return int(lib.og_wwise_fnv1_32(b, len(b)))
    except Exception:
        return None


def parse_zzz_flatbuffer_textmap_ffi(buf: bytes, limit: int = 0) -> dict[str, str] | None:
    lib = _load_ffi()
    if lib is None or not buf:
        return None
    try:
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        if lib.og_parse_textmap_bytes(buf, len(buf), int(max(0, limit)), ctypes.byref(op), ctypes.byref(ol)) != 0:
            return None
        data = json.loads(_read_and_free_buf(lib, op, ol).decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def eval_skeleton_frame_ffi(
    n_bones: int,
    parents,
    is_primary_tree,
    u_rest,
    u_rest_local,
    inv_u_rest,
    pos_time_off,
    pos_time_len,
    pos_val_off,
    rot_time_off,
    rot_time_len,
    rot_val_off,
    scl_time_off,
    scl_time_len,
    scl_val_off,
    bone_eval_t,
    bone_rm_mode,
    bone_y_off,
    bone_x_off,
    bone_z_off,
    all_times,
    all_vec3,
    all_quat,
    pos_scale: float,
    rm_on: bool,
    display_scale: float,
    primary_bones,
    out_worlds,
    out_delta_mats,
) -> bool:
    lib = _load_ffi()
    if lib is None or n_bones <= 0:
        return False
    try:
        rc = lib.og_eval_skeleton_frame(
            int(n_bones),
            parents.ctypes.data,
            is_primary_tree.ctypes.data,
            u_rest.ctypes.data,
            u_rest_local.ctypes.data,
            inv_u_rest.ctypes.data,
            pos_time_off.ctypes.data,
            pos_time_len.ctypes.data,
            pos_val_off.ctypes.data,
            rot_time_off.ctypes.data,
            rot_time_len.ctypes.data,
            rot_val_off.ctypes.data,
            scl_time_off.ctypes.data,
            scl_time_len.ctypes.data,
            scl_val_off.ctypes.data,
            bone_eval_t.ctypes.data,
            bone_rm_mode.ctypes.data,
            bone_y_off.ctypes.data,
            bone_x_off.ctypes.data,
            bone_z_off.ctypes.data,
            all_times.ctypes.data if all_times.size else None,
            int(all_times.size),
            all_vec3.ctypes.data if all_vec3.size else None,
            int(all_vec3.size),
            all_quat.ctypes.data if all_quat.size else None,
            int(all_quat.size),
            float(pos_scale),
            1 if rm_on else 0,
            float(display_scale),
            primary_bones.ctypes.data if primary_bones.size else None,
            int(primary_bones.size),
            out_worlds.ctypes.data,
            out_delta_mats.ctypes.data,
        )
        return rc == 0
    except Exception:
        return False


def build_gpu_bone_palette_ffi(
    delta_mats,
    n_bones: int,
    skin_jbones,
    skin_rest_mats,
    skin_offsets,
    skin_counts,
    ident_row: int,
    out_palette,
    palette_rows: int,
) -> bool:
    lib = _load_ffi()
    if lib is None or n_bones <= 0:
        return False
    try:
        rc = lib.og_build_gpu_bone_palette(
            delta_mats.ctypes.data,
            int(n_bones),
            skin_jbones.ctypes.data if skin_jbones.size else None,
            int(skin_jbones.size),
            skin_rest_mats.ctypes.data if skin_rest_mats.size else None,
            skin_offsets.ctypes.data if skin_offsets.size else None,
            skin_counts.ctypes.data if skin_counts.size else None,
            int(skin_counts.size),
            int(ident_row),
            out_palette.ctypes.data,
            int(palette_rows),
        )
        return rc == 0
    except Exception:
        return False


def skin_mesh_kbone_ffi(bind_pos, bind_nrm, joints, weights, skin_mats, out_pos, out_nrm) -> bool:
    lib = _load_ffi()
    if lib is None:
        return False
    try:
        n_verts = int(bind_pos.shape[0])
        k_infl = int(joints.shape[1]) if joints.ndim == 2 else 0
        n_skin = int(skin_mats.shape[0])
        if n_verts == 0:
            return True
        rc = lib.og_skin_mesh_kbone(
            bind_pos.ctypes.data,
            bind_nrm.ctypes.data,
            joints.ctypes.data,
            weights.ctypes.data,
            n_verts,
            k_infl,
            skin_mats.ctypes.data,
            n_skin,
            out_pos.ctypes.data,
            out_nrm.ctypes.data,
        )
        return rc == 0
    except Exception:
        return False


def skin_mesh_2bone_legacy_ffi(rest_pos, rest_nrm, bi0, bi1, w0, w1, delta_mats, out_pos, out_nrm) -> bool:
    lib = _load_ffi()
    if lib is None:
        return False
    try:
        n_verts = int(rest_pos.shape[0])
        n_bones = int(delta_mats.shape[0])
        if n_verts == 0:
            return True
        rc = lib.og_skin_mesh_2bone_legacy(
            rest_pos.ctypes.data,
            rest_nrm.ctypes.data,
            bi0.ctypes.data,
            bi1.ctypes.data,
            w0.ctypes.data,
            w1.ctypes.data,
            n_verts,
            delta_mats.ctypes.data,
            n_bones,
            out_pos.ctypes.data,
            out_nrm.ctypes.data,
        )
        return rc == 0
    except Exception:
        return False


def apply_morph_targets_ffi(bind_pos, target_deltas, target_weights, out_pos) -> bool:
    lib = _load_ffi()
    if lib is None:
        return False
    try:
        n_verts = int(bind_pos.shape[0])
        n_targets = int(target_weights.shape[0])
        rc = lib.og_apply_morph_targets(
            bind_pos.ctypes.data,
            target_deltas.ctypes.data if target_deltas.size else None,
            target_weights.ctypes.data if target_weights.size else None,
            n_targets,
            n_verts,
            out_pos.ctypes.data,
        )
        return rc == 0
    except Exception:
        return False


class OzamFfiHandle:
    """In-process Rust-backed `.ozam` handle with lazy Python materialization."""

    def __init__(self, lib, handle: int):
        self._lib = lib
        self._handle = ctypes.c_void_p(handle)

    @classmethod
    def open(cls, path: Path) -> OzamFfiHandle | None:
        lib = _load_ffi()
        if lib is None:
            return None
        try:
            pb = str(Path(path)).encode("utf-8")
            h = lib.og_ozam_open(pb, len(pb))
            if not h:
                return None
            return cls(lib, h)
        except Exception:
            return None

    def close(self) -> None:
        if self._handle and self._lib is not None:
            try:
                self._lib.og_ozam_close(self._handle)
            except Exception:
                pass
            self._handle = ctypes.c_void_p(0)

    def __del__(self):
        self.close()

    def lookup_key(self, key: str) -> tuple[str, str] | None:
        if not self._handle:
            return None
        kb = key.encode("utf-8")
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        rc = self._lib.og_ozam_lookup_key(self._handle, kb, len(kb), ctypes.byref(op), ctypes.byref(ol))
        if rc != 1:
            return None
        raw = _read_and_free_buf(self._lib, op, ol).decode("utf-8", errors="replace")
        rel, _, lang = raw.partition("\x00")
        return rel, lang

    def stats(self) -> dict | None:
        if not self._handle:
            return None
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        if self._lib.og_ozam_stats_json(self._handle, ctypes.byref(op), ctypes.byref(ol)) != 0:
            return None
        return json.loads(_read_and_free_buf(self._lib, op, ol).decode("utf-8"))

    def dump_all(self) -> tuple[list[str], dict[int, tuple[int, int]], dict[str, str]] | None:
        if not self._handle:
            return None
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        if self._lib.og_ozam_dump_binary(self._handle, ctypes.byref(op), ctypes.byref(ol)) != 0:
            return None
        body = _read_and_free_buf(self._lib, op, ol)
        bpos = 0
        paths_len = struct.unpack_from("<I", body, bpos)[0]
        bpos += 4
        paths_raw = body[bpos : bpos + paths_len].decode("utf-8")
        paths = paths_raw.split("\n") if paths_raw else []
        bpos += paths_len
        ext_cnt = struct.unpack_from("<I", body, bpos)[0]
        bpos += 4
        ext_end = bpos + ext_cnt * 13
        ext_keys = {h: (p_idx, l_idx) for h, p_idx, l_idx in struct.iter_unpack("<QIB", body[bpos:ext_end])}
        bpos = ext_end
        wem_len = struct.unpack_from("<I", body, bpos)[0]
        bpos += 4
        wem_keys = json.loads(body[bpos : bpos + wem_len].decode("utf-8")) if wem_len else {}
        return paths, ext_keys, wem_keys


def load_game_materials_fast(model_dir: Path) -> dict[str, dict] | None:
    lib = _load_ffi()
    pb = str(Path(model_dir)).encode("utf-8")
    raw_json: bytes | None = None
    if lib is not None:
        try:
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_load_game_materials(pb, len(pb), ctypes.byref(op), ctypes.byref(ol)) == 0:
                raw_json = _read_and_free_buf(lib, op, ol)
        except Exception:
            raw_json = None
    if raw_json is None:
        proc = _run_rust(["load-materials", str(Path(model_dir))], timeout=60)
        if proc is not None and proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            raw_json = proc.stdout.encode("utf-8")
    if raw_json is None:
        return None
    try:
        mats = json.loads(raw_json.decode("utf-8"))
        if not isinstance(mats, dict):
            return None
        for info in mats.values():
            if not isinstance(info, dict):
                continue
            for tk in ("color", "rim_color", "shallow_tint", "shadow_tint", "spec_color"):
                if isinstance(info.get(tk), list):
                    info[tk] = tuple(info[tk])
        return mats
    except Exception:
        return None


def resolve_material_textures_fast(dest_dir: Path, tex_pathid_json: Path) -> tuple[dict[str, str], list[str], list[str]] | None:
    lib = _load_ffi()
    raw_json: bytes | None = None
    if lib is not None:
        try:
            db = str(Path(dest_dir)).encode("utf-8")
            tb = str(Path(tex_pathid_json)).encode("utf-8")
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_resolve_material_textures(db, len(db), tb, len(tb), ctypes.byref(op), ctypes.byref(ol)) == 0:
                raw_json = _read_and_free_buf(lib, op, ol)
        except Exception:
            raw_json = None
    if raw_json is None:
        proc = _run_rust(["resolve-mat-tex", str(Path(dest_dir)), "--tex-pathid", str(Path(tex_pathid_json))], timeout=60)
        if proc is not None and proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            raw_json = proc.stdout.encode("utf-8")
    if raw_json is None:
        return None
    try:
        doc = json.loads(raw_json.decode("utf-8"))
        return dict(doc.get("mat_to_tex") or {}), list(doc.get("needed_blks") or []), list(doc.get("needed_tex") or [])
    except Exception:
        return None


def collect_ordered_blks_fast(
    game_root: Path,
    files_root: Path,
    blk_dirs: list[Path],
) -> tuple[Path, list[Path], dict[str, tuple[int, float]]] | None:
    lib = _load_ffi()
    raw_json: bytes | None = None
    if lib is not None:
        try:
            gb = str(Path(game_root)).encode("utf-8")
            fb = str(Path(files_root)).encode("utf-8")
            bb = json.dumps([str(Path(d)) for d in blk_dirs]).encode("utf-8")
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_scan_blocks_prio(gb, len(gb), fb, len(fb), bb, len(bb), ctypes.byref(op), ctypes.byref(ol)) == 0:
                raw_json = _read_and_free_buf(lib, op, ol)
        except Exception:
            raw_json = None
    if raw_json is None:
        args = ["scan-blocks", str(Path(game_root)), "--files-root", str(Path(files_root))]
        for d in blk_dirs:
            args.extend(["--blk-dir", str(Path(d))])
        proc = _run_rust(args, timeout=60)
        if proc is not None and proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            raw_json = proc.stdout.encode("utf-8")
    if raw_json is None:
        return None
    try:
        doc = json.loads(raw_json.decode("utf-8"))
        cbase = Path(doc["common_base"])
        ordered = [Path(p) for p in (doc.get("ordered") or [])]
        prio = {k: (int(v[0]), float(v[1])) for k, v in (doc.get("prio_lookup") or {}).items()}
        return cbase, ordered, prio
    except Exception:
        return None


def dir_stats_fast(paths: list[Path]) -> list[dict] | None:
    if not paths:
        return []
    lib = _load_ffi()
    raw_json: bytes | None = None
    if lib is not None:
        try:
            pb = json.dumps([str(Path(p)) for p in paths]).encode("utf-8")
            op = ctypes.c_void_p()
            ol = ctypes.c_size_t(0)
            if lib.og_dir_sizes(pb, len(pb), ctypes.byref(op), ctypes.byref(ol)) == 0:
                raw_json = _read_and_free_buf(lib, op, ol)
        except Exception:
            raw_json = None
    if raw_json is None:
        proc = _run_rust(["dir-sizes", *[str(Path(p)) for p in paths]], timeout=120)
        if proc is not None and proc.returncode == 0 and proc.stdout.strip().startswith("["):
            raw_json = proc.stdout.encode("utf-8")
    if raw_json is None:
        return None
    try:
        data = json.loads(raw_json.decode("utf-8"))
        return data if isinstance(data, list) else None
    except Exception:
        return None


def extract_apk_blks_fast(apk_path: Path, extract_root: Path, *, timeout: int = 300) -> dict | None:
    proc = _run_rust(["extract-apk-blks", str(Path(apk_path)), str(Path(extract_root))], timeout=timeout)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip().startswith("{"):
        return None
    try:
        doc = json.loads(proc.stdout)
        return doc if isinstance(doc, dict) else None
    except Exception:
        return None


def validate_zzz_index_fast(
    map_dir: Path,
    *,
    game_root: Path | None = None,
    files_root: Path | None = None,
    blk_dirs: list[Path] | None = None,
    cab_bin: Path | None = None,
    target_base_win: str | None = None,
    sections_file: Path | None = None,
    fix: bool = True,
    allow_scan: bool = True,
    timeout: int = 300,
) -> dict | None:
    args = ["validate-zzz-index", str(Path(map_dir))]
    if game_root is not None:
        args.extend(["--game-root", str(Path(game_root))])
    if files_root is not None:
        args.extend(["--files-root", str(Path(files_root))])
    for d in (blk_dirs or ()):
        args.extend(["--blk-dir", str(Path(d))])
    if cab_bin is not None:
        args.extend(["--cab-bin", str(Path(cab_bin))])
    if target_base_win:
        args.extend(["--target-base", target_base_win])
    if sections_file is not None:
        args.extend(["--sections-file", str(Path(sections_file))])
    if not fix:
        args.append("--no-fix")
    if not allow_scan:
        args.append("--no-scan")
    proc = _run_rust(args, timeout=timeout)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip().startswith("{"):
        return None
    try:
        doc = json.loads(proc.stdout)
        return doc if isinstance(doc, dict) else None
    except Exception:
        return None


def bundle_prebuilt_index_fast(
    map_dir: Path,
    out_zip: Path,
    *,
    game_root: Path | None = None,
    files_root: Path | None = None,
    blk_dirs: list[Path] | None = None,
    cab_bin: Path | None = None,
    target_base_win: str | None = None,
    sections_file: Path | None = None,
    res_dat_cache: Path | None = None,
    timeout: int = 300,
) -> Path | None:
    args = ["bundle-prebuilt-index", str(Path(map_dir)), "--out", str(Path(out_zip))]
    if game_root is not None:
        args.extend(["--game-root", str(Path(game_root))])
    if files_root is not None:
        args.extend(["--files-root", str(Path(files_root))])
    for d in (blk_dirs or ()):
        args.extend(["--blk-dir", str(Path(d))])
    if cab_bin is not None:
        args.extend(["--cab-bin", str(Path(cab_bin))])
    if target_base_win:
        args.extend(["--target-base", target_base_win])
    if sections_file is not None:
        args.extend(["--sections-file", str(Path(sections_file))])
    if res_dat_cache is not None:
        args.extend(["--res-dat-cache", str(Path(res_dat_cache))])
    proc = _run_rust(args, timeout=timeout)
    if proc is None or proc.returncode != 0:
        return None
    return Path(out_zip) if Path(out_zip).is_file() else None


def build_zzz_supplementary_fast(map_dir: Path, *, timeout: int = 300) -> dict | None:
    proc = _run_rust(["build-zzz-supplementary", str(Path(map_dir))], timeout=timeout)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip().startswith("{"):
        return None
    try:
        doc = json.loads(proc.stdout)
        return doc if isinstance(doc, dict) else None
    except Exception:
        return None


def catalog_op_fast(op: str, payload: dict | list, textmap_names_path: Path | None = None):
    lib = _load_ffi()
    if lib is None:
        return None
    try:
        ob = op.encode("utf-8")
        pb = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        tb = str(Path(textmap_names_path)).encode("utf-8") if textmap_names_path else b""
        op_ptr = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        rc = lib.og_catalog_dispatch(ob, len(ob), pb, len(pb), tb if tb else None, len(tb), ctypes.byref(op_ptr), ctypes.byref(ol))
        if rc != 0:
            return None
        return json.loads(_read_and_free_buf(lib, op_ptr, ol).decode("utf-8"))
    except Exception:
        return None


def search_textmap_fast(kv: dict[str, str], query: str, mode: str = "all", limit: int = 300) -> list[tuple[str, str]] | None:
    lib = _load_ffi()
    if lib is None:
        return None
    try:
        kb = json.dumps(kv, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        qb = str(query or "").encode("utf-8")
        mb = str(mode or "all").encode("utf-8")
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        if lib.og_search_textmap_json(kb, len(kb), qb, len(qb), mb, len(mb), max(1, int(limit or 300)), ctypes.byref(op), ctypes.byref(ol)) != 0:
            return None
        rows = json.loads(_read_and_free_buf(lib, op, ol).decode("utf-8"))
        return [(str(r[0]), str(r[1])) for r in rows]
    except Exception:
        return None


def export_textmap_subset_fast(rows: list[tuple[str, str]], out_path: Path, fmt: str = "json") -> Path | None:
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="og_tm_sub_") as td:
            inp = Path(td) / "rows.json"
            inp.write_text(json.dumps([[str(k), str(v)] for k, v in rows], ensure_ascii=False), encoding="utf-8")
            proc = _run_rust(["textmap-export-subset", "--input", str(inp), "--out", str(Path(out_path)), "--fmt", str(fmt or "")], timeout=60)
            if proc is not None and proc.returncode == 0 and Path(out_path).is_file():
                return Path(out_path)
    except Exception:
        pass
    return None


def sha256_file_ffi(path: str | Path) -> str | None:
    lib = _load_ffi()
    if lib is None:
        return None
    try:
        pb = str(Path(path)).encode("utf-8")
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        if lib.og_sha256_file(pb, len(pb), ctypes.byref(op), ctypes.byref(ol)) != 0:
            return None
        return _read_and_free_buf(lib, op, ol).decode("ascii")
    except Exception:
        return None


def sanitize_text_ffi(text: str, home_dir: str, username: str) -> str | None:
    lib = _load_ffi()
    if lib is None:
        return None
    try:
        tb = text.encode("utf-8", errors="replace")
        hb = home_dir.encode("utf-8", errors="replace")
        ub = username.encode("utf-8", errors="replace")
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        if lib.og_sanitize_text(tb, len(tb), hb, len(hb), ub, len(ub), ctypes.byref(op), ctypes.byref(ol)) != 0:
            return None
        return _read_and_free_buf(lib, op, ol).decode("utf-8", errors="replace")
    except Exception:
        return None


def hsr_classify_path_fast(path: str) -> tuple[str, str, str, dict | None] | None:
    """Classify an HSR asset path in-process via `og_hsr_classify_path` (Phase 21)."""
    lib = _load_ffi()
    fn = getattr(lib, "og_hsr_classify_path", None) if lib is not None else None
    if fn is None:
        return None
    try:
        pb = str(path or "").encode("utf-8", errors="replace")
        op = ctypes.c_void_p()
        ol = ctypes.c_size_t(0)
        if fn(pb, len(pb), ctypes.byref(op), ctypes.byref(ol)) != 0:
            return None
        doc = json.loads(_read_and_free_buf(lib, op, ol).decode("utf-8", errors="replace"))
        return (
            str(doc["category"]),
            str(doc["group_key"]),
            str(doc["display_name"]),
            doc.get("stage_meta") if isinstance(doc.get("stage_meta"), dict) else None,
        )
    except Exception:
        return None


class EndfieldFfiSession:
    """Persistent, thread-safe in-process Endfield VFS handle backed by `og-ffi` (Phase 21)."""

    def __init__(self, game_root: str | Path):
        self.game_root = Path(game_root)
        self._lock = threading.Lock()
        self._lib = None
        self._handle = None
        lib = _load_ffi()
        open_fn = getattr(lib, "og_endfield_open", None) if lib is not None else None
        close_fn = getattr(lib, "og_endfield_close", None) if lib is not None else None
        ext_fn = getattr(lib, "og_endfield_extract_portrait", None) if lib is not None else None
        if lib is not None and open_fn is not None and close_fn is not None and ext_fn is not None:
            rb = str(self.game_root).encode("utf-8")
            handle = open_fn(rb, len(rb))
            if handle:
                self._lib = lib
                self._handle = handle

    @property
    def is_open(self) -> bool:
        return self._handle is not None and self._lib is not None

    def extract_portrait(self, bundle_name: str, portrait_name: str, out_path: str | Path) -> bool | None:
        """Extract portrait PNG in-process. Returns True (written), False (not found), or None (FFI unavailable/error)."""
        with self._lock:
            if not self.is_open:
                return None
            bb = str(bundle_name or "").encode("utf-8")
            nb = str(portrait_name or "").encode("utf-8")
            ob = str(Path(out_path)).encode("utf-8")
            try:
                rc = int(
                    self._lib.og_endfield_extract_portrait(
                        self._handle,
                        bb,
                        len(bb),
                        nb if nb else None,
                        len(nb),
                        ob,
                        len(ob),
                    )
                )
            except Exception:
                return None
            if rc == 1:
                return True
            if rc == 0:
                return False
            return None

    def close(self) -> None:
        with self._lock:
            if self._handle is not None and self._lib is not None:
                try:
                    self._lib.og_endfield_close(self._handle)
                except Exception:
                    pass
                self._handle = None
                self._lib = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
