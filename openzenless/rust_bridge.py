"""Optional native Rust (`opengacha-rs` / legacy `openzenless-rs`) sidecar engine bridge (pure Python stdlib)."""
from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import tempfile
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
    """Decode a single `.wem` file to `.wav` natively via `openzenless-rs wem-decode`."""
    src = Path(wem_path)
    dst = Path(wav_path)
    if not src.is_file() or find_rust_bin() is None:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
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
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return None
    if min_bytes > 0 and st.st_size < min_bytes:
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
    """Decode a decompressed Sophon `.pb` manifest via `opengacha-rs sophon --json`."""
    proc = _run_rust(["sophon", str(Path(pb_path)), "--json"], timeout=timeout)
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
    bin_p = find_rust_bin()
    if bin_p is None:
        return None
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return None
    if min_bytes > 0 and st.st_size < min_bytes:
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
