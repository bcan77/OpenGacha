"""Honkai: Star Rail (`openhkrpg`) asset exporters powered by `opengacha-rs --game hsr`."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from openzenless import config as _base_cfg, rust_bridge
from . import indexer as hsr_idx


def _emit(log_cb: Callable[[str], None] | None, msg: str) -> None:
    if log_cb is not None:
        log_cb(msg)


def resolve_hsr_asb_dir(game_root: Path) -> Path | None:
    return hsr_idx._discover_asb_dir(Path(game_root))


def safe_stem(entry: dict) -> str:
    raw = str(entry.get("display") or entry.get("key") or "asset").strip()
    out = "".join(ch if (ch.isalnum() or ch in ("_", "-", ".")) else "_" for ch in raw)
    out = out.strip("_.") or "asset"
    while "__" in out:
        out = out.replace("__", "_")
    return out


def entry_export_dir(export_root: Path, entry: dict) -> Path:
    cat = str(entry.get("category") or "Other").strip() or "Other"
    return Path(export_root) / cat / safe_stem(entry)


def entry_expected_glb(export_root: Path, entry: dict) -> Path:
    d = entry_export_dir(export_root, entry)
    return d / f"{safe_stem(entry)}.glb"


def is_entry_exported(export_root: Path, entry: dict) -> bool:
    d = entry_export_dir(export_root, entry)
    if not d.is_dir():
        return False
    glb = entry_expected_glb(export_root, entry)
    if glb.is_file() and glb.stat().st_size > 0:
        return True
    try:
        return any(d.rglob("*.png")) or any(d.rglob("*.glb")) or any(d.rglob("*.wav"))
    except OSError:
        return False


def find_prefab_filter_for_entry(entry: dict, raw_jsonl: Path | None = None) -> str:
    """Locate the best root prefab GameObject name (e.g. `Art_Acheron_00`) for an HSR entry."""
    key = str(entry.get("key") or "").lower().replace("\\", "/")
    if not key:
        return ""
    # Fast heuristic for standard playable avatars: assets/asbres/characters/avatar/<name>/avatar_00
    parts = key.split("/")
    if len(parts) >= 6 and parts[2] == "characters" and parts[3] == "avatar":
        char_tok = parts[4]
        var_tok = parts[5]
        suffix = var_tok.split("_")[-1] if "_" in var_tok else "00"
        cand = f"Art_{char_tok.title()}_{suffix}"
        # Confirm against raw JSONL if available
        jp = Path(raw_jsonl) if raw_jsonl else hsr_idx.HSR_RAW_INDEX_PATH
        if jp.is_file():
            try:
                needle = f"{key}/"
                best_prefab = ""
                best_model = ""
                with jp.open("r", encoding="utf-8", errors="replace") as fh:
                    for ln in fh:
                        if needle not in ln.lower() or '"type":"GameObject"' not in ln:
                            continue
                        r = json.loads(ln)
                        nm = str(r.get("name") or "")
                        rk = str(r.get("key") or "").lower()
                        if rk.endswith(".prefab") and nm.lower().startswith("art_"):
                            best_prefab = nm
                            break
                        if rk.endswith(".prefab") and not best_prefab:
                            best_prefab = nm
                        if "model_chara" in rk and not best_model:
                            best_model = nm
                if best_prefab:
                    return best_prefab
                if best_model:
                    return best_model
            except Exception:
                pass
        return cand
    return ""


def _resolve_block_paths(game_root: Path, block_names: list[str]) -> list[Path]:
    asb_dir = resolve_hsr_asb_dir(game_root)
    if asb_dir is None:
        return []
    out: list[Path] = []
    seen: set[Path] = set()
    for b in block_names:
        if not b:
            continue
        p = Path(b)
        if not p.is_absolute():
            p = asb_dir / b
        if p.is_file() and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def export_hsr_entry_glb(
    game_root: Path,
    export_root: Path,
    entry: dict,
    *,
    include_animations: bool = True,
    export_textures: bool = True,
    export_materials: bool = True,
    export_shaders: bool = False,
    log_cb: Callable[[str], None] | None = None,
    timeout: int = 360,
) -> tuple[int, Path | None]:
    """Export an indexed HSR entry to a rigged `.glb` (plus optional sidecar assets)."""
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        _emit(log_cb, "[ERROR] HoYoverse Common Assets (opengacha-rs) is not installed.")
        return 1, None

    blk_paths = _resolve_block_paths(game_root, list(entry.get("blocks") or []))
    if not blk_paths:
        _emit(log_cb, f"[ERROR] No .block files found under {game_root} for {entry.get('display')}")
        return 1, None

    dest = entry_export_dir(export_root, entry)
    dest.mkdir(parents=True, exist_ok=True)
    glb_path = entry_expected_glb(export_root, entry)

    prefab_filter = find_prefab_filter_for_entry(entry)
    sidecars: list[str] = []
    if export_textures:
        sidecars.append("Texture2D")
    if export_materials:
        sidecars.append("Material")
    if include_animations:
        sidecars.append("AnimationClip")
    if export_shaders:
        sidecars.append("Shader")

    bl_file: Path | None = None
    try:
        args = [str(bin_p), "--game", "hsr", "export"]
        if len(blk_paths) == 1:
            args.append(str(blk_paths[0]))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{p}\n")
                bl_file = Path(bf.name)
            args.extend(["--blk-list", str(bl_file)])
        # Pass 1: Rigged scene GLB
        args.extend(["--out", str(dest), "--scene", "--scene-out", str(glb_path), "--skip-proxies"])
        if prefab_filter:
            args.extend(["--filter", prefab_filter])
        if not include_animations:
            args.append("--no-animations")

        _emit(
            log_cb,
            f"[HSR] Exporting {entry.get('display')} ({len(blk_paths)} block(s), "
            f"filter={prefab_filter or '<auto>'}) -> {glb_path.name}",
        )
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        for ln in (proc.stdout or "").splitlines():
            if ln.strip():
                _emit(log_cb, ln)

        # Fallback: retry without filter if prefab heuristic didn't match
        if not (proc.returncode == 0 and glb_path.is_file() and glb_path.stat().st_size > 0):
            if prefab_filter and "No exportable meshes" in (proc.stdout or ""):
                _emit(log_cb, f"[HSR] Retrying {entry.get('display')} without --filter...")
                no_filt = []
                skip_next = False
                for a in args:
                    if skip_next:
                        skip_next = False
                        continue
                    if a == "--filter":
                        skip_next = True
                        continue
                    no_filt.append(a)
                proc = subprocess.run(
                    no_filt,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    **_base_cfg.subprocess_no_window_kwargs(),
                )
                for ln in (proc.stdout or "").splitlines():
                    if ln.strip():
                        _emit(log_cb, ln)

        if not (proc.returncode == 0 and glb_path.is_file() and glb_path.stat().st_size > 0):
            return int(proc.returncode or 1), None

        # Pass 2: Export matching sidecars (textures, materials, animations, shaders)
        if sidecars:
            sc_filter = prefab_filter
            if sc_filter.lower().startswith("art_"):
                sc_filter = sc_filter[4:]
            sc_args = [str(bin_p), "--game", "hsr", "export"]
            if bl_file is not None:
                sc_args.extend(["--blk-list", str(bl_file)])
            else:
                sc_args.append(str(blk_paths[0]))
            sc_args.extend(["--out", str(dest), "--types", ",".join(sidecars), "--group-assets", "bytype"])
            if sc_filter:
                sc_args.extend(["--filter", sc_filter])
            proc_sc = subprocess.run(
                sc_args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                **_base_cfg.subprocess_no_window_kwargs(),
            )
            for ln in (proc_sc.stdout or "").splitlines():
                if ln.strip():
                    _emit(log_cb, ln)
        return 0, glb_path
    finally:
        if bl_file is not None:
            bl_file.unlink(missing_ok=True)


def export_hsr_entry_assets(
    game_root: Path,
    export_root: Path,
    entry: dict,
    *,
    asset_types: str = "Texture2D,Material,Sprite",
    log_cb: Callable[[str], None] | None = None,
    timeout: int = 360,
) -> tuple[int, Path | None]:
    """Export sidecar textures/sprites/materials/shaders/animations for an HSR entry."""
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        _emit(log_cb, "[ERROR] HoYoverse Common Assets (opengacha-rs) is not installed.")
        return 1, None

    blk_paths = _resolve_block_paths(game_root, list(entry.get("blocks") or []))
    if not blk_paths:
        _emit(log_cb, f"[ERROR] No .block files found under {game_root} for {entry.get('display')}")
        return 1, None

    dest = entry_export_dir(export_root, entry)
    dest.mkdir(parents=True, exist_ok=True)
    bl_file: Path | None = None
    try:
        args = [str(bin_p), "--game", "hsr", "export"]
        if len(blk_paths) == 1:
            args.append(str(blk_paths[0]))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{p}\n")
                bl_file = Path(bf.name)
            args.extend(["--blk-list", str(bl_file)])
        args.extend(["--out", str(dest), "--types", asset_types, "--group-assets", "bytype"])
        _emit(log_cb, f"[HSR] Exporting [{asset_types}] for {entry.get('display')} -> {dest}")
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        for ln in (proc.stdout or "").splitlines():
            if ln.strip():
                _emit(log_cb, ln)
        return int(proc.returncode), dest if proc.returncode == 0 else None
    finally:
        if bl_file is not None:
            bl_file.unlink(missing_ok=True)
