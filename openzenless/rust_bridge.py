"""Optional native Rust (`openzenless-rs`) sidecar accelerator bridge (pure Python stdlib)."""
from __future__ import annotations

import os
import re
import shutil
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
})


def _emit_lines(text: str, log_cb) -> None:
    if text and log_cb is not None:
        for line in text.splitlines():
            if line.strip():
                log_cb(f"[rust-v2] {line.strip()}")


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


def find_rust_bin() -> Path | None:
    """Locate bundled or locally built `openzenless-rs` executable, or `None` if absent."""
    exe = "openzenless-rs.exe" if cfg.is_windows() else "openzenless-rs"
    env_bin = os.environ.get("OPENZENLESS_RS_BIN", "").strip()
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return p

    candidates = [
        cfg.TOOLS_DIR / "openzenless-rs" / exe,
        cfg.APP_DIR / "bin" / exe,
        cfg.APP_DIR / "target" / "release" / exe,
        cfg.APP_DIR / "target" / "debug" / exe,
    ]
    for cand in candidates:
        if cand.is_file():
            return cand

    which_hit = shutil.which(exe) or shutil.which("openzenless-rs")
    if which_hit:
        p = Path(which_hit)
        if p.is_file():
            return p
    return None


def is_rust_accelerator_available() -> bool:
    """Return True when the native `openzenless-rs` accelerator binary is available."""
    return find_rust_bin() is not None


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
    log_cb=None,
) -> tuple[bool, str]:
    """Dump Unity JSON summaries from a `.blk` natively via `openzenless-rs export --mode json`."""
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
    proc = _run_rust(
        [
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
        ],
        timeout=300,
    )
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
        args: list[str] = ["export"]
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
            _emit_lines(proc.stderr, log_cb)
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
        return None
    finally:
        tsv_path.unlink(missing_ok=True)


def export_scene_glb_fast(
    blk_paths: list[Path],
    scene_out: Path,
    *,
    filter_substr: str = "",
    log_cb=None,
) -> Path | None:
    """Export a full multi-`.blk` hierarchy into a single `.glb` via `openzenless-rs export --scene`."""
    if not blk_paths or find_rust_bin() is None:
        return None
    out_file = Path(scene_out)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    blk_list_path: Path | None = None
    try:
        args: list[str] = ["export"]
        if len(blk_paths) == 1:
            args.append(str(Path(blk_paths[0])))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{Path(p)}\n")
                blk_list_path = Path(bf.name)
            args.extend(["--blk-list", str(blk_list_path)])
        args.extend(["--out", str(out_file.parent), "--scene", "--scene-out", str(out_file)])
        filt = (filter_substr or "").strip()
        if filt:
            args.extend(["--filter", filt])
        proc = _run_rust(args, timeout=300)
        if proc is None:
            return None
        _emit_lines(proc.stdout, log_cb)
        if proc.returncode == 0 and out_file.is_file() and out_file.stat().st_size > 0:
            return out_file
        return None
    finally:
        if blk_list_path is not None:
            blk_list_path.unlink(missing_ok=True)
