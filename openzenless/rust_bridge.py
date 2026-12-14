"""Optional native Rust (`openzenless-rs`) sidecar accelerator bridge (pure Python stdlib)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from . import config as cfg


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
