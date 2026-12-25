"""Modular component installer engine for OpenGacha MainLauncher (pure Python stdlib)."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from openzenless import config as cfg
from openzenless import rust_bridge, storage
from .registry import (
    ComponentSpec,
    GameDescriptor,
    GameRegistry,
    game_install_dir,
    get_registry,
    load_game_manifest,
    save_game_manifest,
)

LogCb = Callable[[str], None]
ProgCb = Callable[[int, str], None]


def _emit(log_cb: LogCb | None, msg: str) -> None:
    if log_cb is not None:
        log_cb(msg)


def _prog(prog_cb: ProgCb | None, log_cb: LogCb | None, pct: int, msg: str) -> None:
    if prog_cb is not None:
        prog_cb(pct, msg)
    _emit(log_cb, msg)


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Component installation cancelled by user.")


def _rust_exe_name() -> str:
    return "opengacha-rs.exe" if cfg.is_windows() else "opengacha-rs"


def _installed_rust_target() -> Path:
    return cfg.TOOLS_DIR / "opengacha-rs" / _rust_exe_name()


def _find_bundled_rust_source() -> Path | None:
    exe = _rust_exe_name()
    env_override = cfg.env_path_any("OPENGACHA_RS_BIN", "OPENZENLESS_RS_BIN")
    if env_override is not None and env_override.is_file():
        return env_override
    cands = [
        cfg.APP_DIR / "bin" / exe,
        cfg.APP_DIR / "target" / "release" / exe,
        cfg.APP_DIR / "target" / "debug" / exe,
    ]
    if cfg.is_windows():
        cands.insert(1, cfg.APP_DIR / "target" / "x86_64-pc-windows-gnu" / "release" / exe)
    for cand in cands:
        if cand.is_file():
            return cand
    return None


def _module_files_present(game: GameDescriptor) -> tuple[bool, Path, str]:
    gdir = game_install_dir(game.id)
    if (gdir / game.module_package / "__init__.py").is_file() or (gdir / "game_module.json").is_file():
        return True, gdir, "installed_dir"
    if (cfg.APP_DIR / game.module_package / "__init__.py").is_file():
        return True, cfg.APP_DIR, "bundled_workspace"
    return False, gdir, ""


def ensure_game_module_on_syspath(game_id: str) -> bool:
    """Prepend `DATA_DIR/games/<game_id>` to `sys.path` if running standalone MainLauncher."""
    gdir = game_install_dir(game_id)
    if gdir.is_dir():
        s = str(gdir)
        if s not in sys.path:
            sys.path.insert(0, s)
        return True
    return False


def inspect_component(game: GameDescriptor, comp: ComponentSpec) -> dict:
    """Inspect real on-disk + manifest installation state of a single component."""
    manifest = load_game_manifest(game.id)
    comps_meta = manifest.get("components") or {}
    rec = comps_meta.get(comp.id) if isinstance(comps_meta.get(comp.id), dict) else {}

    installed = False
    provisioned = False
    verified = False
    size_bytes = 0
    path_str = ""
    source = str(rec.get("source") or "")

    if comp.install_kind == "game_module":
        present, mod_root, origin = _module_files_present(game)
        provisioned = present
        gdir = game_install_dir(game.id)
        # Strict gating: user must explicitly install/activate the module in the launcher UI.
        installed = bool(rec.get("installed")) and present
        verified = bool(rec.get("verified", installed)) and installed
        if gdir.is_dir():
            size_bytes = storage.dir_size_bytes(gdir)
            path_str = str(gdir)
        else:
            path_str = str(mod_root)
        if not source:
            source = origin
    elif comp.install_kind == "rust_engine":
        target = _installed_rust_target()
        bundled = _find_bundled_rust_source()
        if target.is_file():
            provisioned = True
            installed = bool(rec.get("installed"))
            verified = bool(rec.get("verified", installed)) and installed
            size_bytes = storage.dir_size_bytes(target.parent)
            path_str = str(target)
        elif bundled is not None:
            provisioned = True
            # Still requires explicit launcher install so MainLauncher behaves as an installer.
            installed = bool(rec.get("installed")) and rust_bridge.find_rust_bin() is not None
            verified = bool(rec.get("verified", installed)) and installed
            size_bytes = storage.dir_size_bytes(bundled)
            path_str = str(bundled)
        else:
            hit = rust_bridge.find_rust_bin()
            if hit is not None:
                provisioned = True
                installed = bool(rec.get("installed"))
                verified = bool(rec.get("verified", installed)) and installed
                size_bytes = storage.dir_size_bytes(hit)
                path_str = str(hit)
    elif comp.install_kind == "tool_extractor":
        installed = cfg.CLI_EXE.is_file()
        provisioned = installed
        verified = installed
        path_str = str(cfg.CLI_EXE) if installed else str(cfg.TOOLS_DIR / "AnimeStudio")
        size_bytes = storage.dir_size_bytes(cfg.TOOLS_DIR / "AnimeStudio") if installed else 0
    elif comp.install_kind == "tool_vgmstream":
        vp = cfg.find_vgmstream()
        installed = bool(vp and vp.is_file())
        provisioned = installed
        verified = installed
        path_str = str(vp) if vp else str(cfg.TOOLS_DIR / "vgmstream")
        size_bytes = storage.dir_size_bytes(cfg.TOOLS_DIR / "vgmstream") if installed else 0
    elif comp.install_kind == "tool_blender":
        bp = cfg.find_blender()
        installed = bool(bp)
        provisioned = installed
        verified = installed
        path_str = str(bp) if bp else str(cfg.TOOLS_DIR / "blender")
        size_bytes = storage.dir_size_bytes(cfg.TOOLS_DIR / "blender") if installed else 0
    elif comp.install_kind == "tool_adb":
        ap = cfg.find_adb()
        installed = bool(ap)
        provisioned = installed
        verified = installed
        path_str = str(ap) if ap else str(cfg.TOOLS_DIR / "platform-tools")
        size_bytes = storage.dir_size_bytes(cfg.TOOLS_DIR / "platform-tools") if installed else 0

    if installed:
        status_text = "INSTALLED"
    elif comp.required:
        status_text = "REQUIRED"
    else:
        status_text = "OPTIONAL"

    return {
        "id": comp.id,
        "name": comp.name,
        "description": comp.description,
        "required": comp.required,
        "category": comp.category,
        "installed": installed,
        "provisioned": provisioned,
        "verified": verified,
        "size_bytes": size_bytes,
        "size_hint": comp.size_hint,
        "path": path_str,
        "source": source,
        "status_text": status_text,
    }


def inspect_game_install(game_id: str, registry: GameRegistry | None = None) -> dict:
    """Summarize component installation readiness for a registered game."""
    reg = registry or get_registry()
    game = reg.get(game_id)
    if game is None:
        return {
            "game_id": game_id,
            "found": False,
            "ready": False,
            "required_total": 0,
            "required_installed": 0,
            "missing_required": [],
            "components": [],
            "total_bytes": 0,
        }
    rows = [inspect_component(game, c) for c in game.components]
    req_rows = [r for r in rows if r["required"]]
    req_ok = [r for r in req_rows if r["installed"]]
    missing = [r["id"] for r in req_rows if not r["installed"]]
    return {
        "game_id": game.id,
        "name": game.name,
        "branch": game.branch,
        "found": True,
        "ready": game.status == "available" and len(missing) == 0,
        "required_total": len(req_rows),
        "required_installed": len(req_ok),
        "missing_required": missing,
        "components": rows,
        "total_bytes": sum(r["size_bytes"] for r in rows),
    }


def _record_component_state(
    game_id: str,
    comp_id: str,
    *,
    installed: bool,
    verified: bool,
    source: str,
    path: str = "",
) -> None:
    manifest = load_game_manifest(game_id)
    comps = manifest.setdefault("components", {})
    comps[comp_id] = {
        "installed": bool(installed),
        "verified": bool(verified),
        "source": source,
        "path": path,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    manifest["game_id"] = str(game_id).strip().lower()
    save_game_manifest(game_id, manifest)


def _download_file(
    url: str,
    dest: Path,
    *,
    log_cb: LogCb | None = None,
    prog_cb: ProgCb | None = None,
    cancel_event: threading.Event | None = None,
    label: str = "component",
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": cfg.http_user_agent()})
    try:
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            last_pct = -1
            with part.open("wb") as fh:
                while True:
                    _check_cancel(cancel_event)
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        pct = min(90, int(done * 90 / total))
                        if pct >= last_pct + 10 or done == total:
                            last_pct = pct
                            _prog(prog_cb, log_cb, pct, f"Downloading {label}... {pct}%")
            os.replace(part, dest)
            return dest
    except Exception:
        part.unlink(missing_ok=True)
        raise


def _extract_module_archive(zip_path: Path, dest_dir: Path, game: GameDescriptor) -> None:
    """Safely extract game module files from a GitHub branch zip into `dest_dir`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    keep_prefixes = (
        f"{game.module_package}/",
        "assets/prebuilt_index.zip",
        "assets/toon_presets/",
        "texture_sections_index.json",
        "game_module.json",
    )
    resolved_dest = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = Path(info.filename).parts
            if not parts:
                continue
            # Strip GitHub archive top-level folder (`OpenGacha-ZenlessZoneZero/...`) if present.
            rel = "/".join(parts[1:]) if len(parts) > 1 and not info.filename.startswith(keep_prefixes) else info.filename
            if not any(rel == kp or rel.startswith(kp) for kp in keep_prefixes):
                continue
            target = (dest_dir / rel).resolve()
            if resolved_dest not in target.parents:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def _install_game_module(
    game: GameDescriptor,
    comp: ComponentSpec,
    *,
    log_cb: LogCb | None = None,
    prog_cb: ProgCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    gdir = game_install_dir(game.id)
    gdir.mkdir(parents=True, exist_ok=True)

    override_url = cfg.env_text_any(
        f"OPENGACHA_MODULE_{game.id.upper()}_URL",
        "OPENGACHA_MODULE_ARCHIVE_URL",
    )
    local_pkg = cfg.APP_DIR / game.module_package / "__init__.py"
    source = "local_workspace"

    if override_url or not local_pkg.is_file():
        url = override_url or game.repo_archive_url
        if not url:
            raise RuntimeError(
                f"The '{game.name}' explorer module (branch '{game.branch}') is not published yet. "
                f"Use opengacha-rs --game {game.id} from the CLI in the meantime."
            )
        _prog(prog_cb, log_cb, 10, f"Fetching {game.name} module from {url}...")
        with tempfile.TemporaryDirectory(prefix="og_mod_") as td:
            zpath = Path(td) / f"{game.id}.zip"
            try:
                _download_file(url, zpath, log_cb=log_cb, prog_cb=prog_cb, cancel_event=cancel_event, label=game.name)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    raise RuntimeError(
                        f"The '{game.name}' module branch ('{game.branch}') is not published on GitHub yet (HTTP 404). "
                        f"The native Rust engine (opengacha-rs --game {game.id}) is ready for CLI use."
                    ) from exc
                raise
            _check_cancel(cancel_event)
            _prog(prog_cb, log_cb, 92, f"Extracting {game.name} module into {gdir}...")
            _extract_module_archive(zpath, gdir, game)
        source = "remote_archive"
    else:
        _prog(prog_cb, log_cb, 25, f"Verifying local {game.name} module assets...")
        mod_meta_src = cfg.APP_DIR / "game_module.json"
        if mod_meta_src.is_file():
            shutil.copy2(mod_meta_src, gdir / "game_module.json")
        else:
            (gdir / "game_module.json").write_text(
                json.dumps(
                    {
                        "id": game.id,
                        "name": game.name,
                        "branch": game.branch,
                        "python_package": game.module_package,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        # Extract bundled prebuilt_index.zip into CACHE_DIR/asset_map if present.
        prebuilt = cfg.ASSETS_DIR / "prebuilt_index.zip"
        if prebuilt.is_file():
            _prog(prog_cb, log_cb, 65, "Unpacking OZ v5 prebuilt index snapshot...")
            idx_dir = cfg.CACHE_DIR / "asset_map"
            idx_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(prebuilt, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    name = Path(info.filename).name
                    if not name:
                        continue
                    out_p = idx_dir / name
                    if not out_p.is_file():
                        with zf.open(info, "r") as src, out_p.open("wb") as dst:
                            shutil.copyfileobj(src, dst)
        source = "bundled_workspace"

    # Also unpack prebuilt index from downloaded archive if present.
    remote_prebuilt = gdir / "assets" / "prebuilt_index.zip"
    if source == "remote_archive" and remote_prebuilt.is_file():
        idx_dir = cfg.CACHE_DIR / "asset_map"
        idx_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(remote_prebuilt, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = Path(info.filename).name
                if name:
                    out_p = idx_dir / name
                    if not out_p.is_file():
                        with zf.open(info, "r") as src, out_p.open("wb") as dst:
                            shutil.copyfileobj(src, dst)

    ensure_game_module_on_syspath(game.id)
    _record_component_state(game.id, comp.id, installed=True, verified=True, source=source, path=str(gdir))
    _prog(prog_cb, log_cb, 100, f"{game.name} module installed & verified.")
    return inspect_component(game, comp)


def _download_rust_from_releases(
    dest_dir: Path,
    *,
    log_cb: LogCb | None = None,
    prog_cb: ProgCb | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    api_url = f"https://api.github.com/repos/{cfg.GITHUB_REPO}/releases/latest"
    _prog(prog_cb, log_cb, 10, f"Querying latest OpenGacha release for {_rust_exe_name()}...")
    req = urllib.request.Request(api_url, headers={"User-Agent": cfg.http_user_agent(), "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15.0) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    assets = data.get("assets") or []
    want_os = "windows" if cfg.is_windows() else "linux"
    match_url = ""
    match_name = ""
    for a in assets:
        name = str(a.get("name") or "")
        low = name.lower()
        if "opengacha-rs" in low and (want_os in low or (cfg.is_windows() and low.endswith(".exe")) or (not cfg.is_windows() and not low.endswith(".exe"))):
            match_url = str(a.get("browser_download_url") or "")
            match_name = name
            break
    if not match_url:
        raise RuntimeError(
            f"No prebuilt {_rust_exe_name()} binary found locally or in GitHub Releases. "
            "Build with `cargo build --release` or place opengacha-rs in bin/."
        )
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / _rust_exe_name()
    _download_file(match_url, target, log_cb=log_cb, prog_cb=prog_cb, cancel_event=cancel_event, label=match_name)
    if not cfg.is_windows():
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return target


def _verify_rust_binary(bin_path: Path) -> bool:
    try:
        proc = subprocess.run(
            [str(bin_path), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            **cfg.subprocess_no_window_kwargs(),
        )
        return proc.returncode == 0
    except Exception:
        return False


def _atomic_copy(src: Path, dst: Path) -> None:
    if dst.exists() and src.resolve() == dst.resolve():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _install_rust_engine(
    game: GameDescriptor,
    comp: ComponentSpec,
    *,
    log_cb: LogCb | None = None,
    prog_cb: ProgCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    dest_dir = cfg.TOOLS_DIR / "opengacha-rs"
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / _rust_exe_name()
    bundled = _find_bundled_rust_source()

    source = "bundled_local"
    if bundled is not None:
        _prog(prog_cb, log_cb, 35, f"Installing {bundled.name} into {dest_dir}...")
        if bundled.resolve() != target.resolve():
            _atomic_copy(bundled, target)
            # Copy adjacent shared libraries / MinGW runtime DLLs if any exist next to the bundled binary.
            for ext in ("*.dll", "*.so", "*.dylib"):
                for libf in bundled.parent.glob(ext):
                    _atomic_copy(libf, dest_dir / libf.name)
        if not cfg.is_windows():
            target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    else:
        target = _download_rust_from_releases(dest_dir, log_cb=log_cb, prog_cb=prog_cb, cancel_event=cancel_event)
        source = "github_release"

    _check_cancel(cancel_event)
    _prog(prog_cb, log_cb, 85, f"Verifying {target.name}...")
    verified = _verify_rust_binary(target)
    if not verified:
        raise RuntimeError(f"Installed Rust engine failed verification: {target}")
    _record_component_state(game.id, comp.id, installed=True, verified=True, source=source, path=str(target))
    _prog(prog_cb, log_cb, 100, "opengacha-rs native engine ready.")
    return inspect_component(game, comp)


def install_component(
    game_id: str,
    comp_id: str,
    *,
    registry: GameRegistry | None = None,
    log_cb: LogCb | None = None,
    prog_cb: ProgCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Install a single component belonging to `game_id`."""
    reg = registry or get_registry()
    game = reg.get(game_id)
    if game is None:
        raise ValueError(f"Unknown game ID: {game_id}")
    comp = next((c for c in game.components if c.id == comp_id), None)
    if comp is None:
        raise ValueError(f"Unknown component '{comp_id}' for game '{game_id}'")

    if comp.install_kind == "game_module":
        return _install_game_module(game, comp, log_cb=log_cb, prog_cb=prog_cb, cancel_event=cancel_event)
    if comp.install_kind == "rust_engine":
        return _install_rust_engine(game, comp, log_cb=log_cb, prog_cb=prog_cb, cancel_event=cancel_event)

    from openzenless import tools

    if comp.install_kind == "tool_extractor":
        tools.ensure_extractor_tools(log_cb=log_cb, progress_cb=prog_cb, install_wine=True, install_vgmstream=True, cancel_event=cancel_event)
    elif comp.install_kind == "tool_vgmstream":
        tools.ensure_vgmstream(log_cb=log_cb, progress_cb=prog_cb, cancel_event=cancel_event)
    elif comp.install_kind == "tool_blender":
        tools.ensure_blender(log_cb=log_cb, progress_cb=prog_cb, cancel_event=cancel_event)
    elif comp.install_kind == "tool_adb":
        tools.ensure_adb(log_cb=log_cb, progress_cb=prog_cb, cancel_event=cancel_event)
    else:
        raise ValueError(f"Unsupported install kind: {comp.install_kind}")

    status = inspect_component(game, comp)
    _record_component_state(game.id, comp.id, installed=status["installed"], verified=status["installed"], source="tools_installer", path=status["path"])
    return inspect_component(game, comp)


def install_required_components(
    game_id: str,
    *,
    registry: GameRegistry | None = None,
    log_cb: LogCb | None = None,
    prog_cb: ProgCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Install all missing required components for `game_id` with aggregate progress."""
    reg = registry or get_registry()
    game = reg.get(game_id)
    if game is None:
        raise ValueError(f"Unknown game ID: {game_id}")

    status = inspect_game_install(game_id, registry=reg)
    missing = [c for c in game.components if c.required and c.id in status["missing_required"]]
    if not missing:
        _prog(prog_cb, log_cb, 100, f"All required components for {game.name} are already installed.")
        return status

    n = len(missing)
    for idx, comp in enumerate(missing):
        _check_cancel(cancel_event)
        base = int(idx * 100 / n)
        span = max(1, int(100 / n))

        def _scaled(pct: int, msg: str, _b: int = base, _s: int = span) -> None:
            if prog_cb is not None:
                mapped = _b + int(max(0, min(100, pct)) * _s / 100) if pct >= 0 else -1
                prog_cb(mapped, msg)

        _emit(log_cb, f"==> [{idx + 1}/{n}] Installing {comp.name}...")
        install_component(
            game_id,
            comp.id,
            registry=reg,
            log_cb=log_cb,
            prog_cb=_scaled,
            cancel_event=cancel_event,
        )

    final_status = inspect_game_install(game_id, registry=reg)
    _prog(prog_cb, log_cb, 100, f"{game.name} deployment complete — ready to launch.")
    return final_status


def uninstall_component(
    game_id: str,
    comp_id: str,
    *,
    registry: GameRegistry | None = None,
) -> tuple[bool, str]:
    """Remove an installed component cleanly and update the game's manifest."""
    reg = registry or get_registry()
    game = reg.get(game_id)
    if game is None:
        return False, f"Unknown game ID: {game_id}"
    comp = next((c for c in game.components if c.id == comp_id), None)
    if comp is None:
        return False, f"Unknown component '{comp_id}' for game '{game_id}'"

    if comp.install_kind == "game_module":
        gdir = game_install_dir(game.id)
        if gdir.is_dir():
            for child in list(gdir.iterdir()):
                if child.name == "manifest.json":
                    continue
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=False)
                else:
                    child.unlink(missing_ok=True)
        _record_component_state(game.id, comp.id, installed=False, verified=False, source="", path="")
        return True, f"Removed {comp.name}"

    if comp.install_kind == "rust_engine":
        tdir = cfg.TOOLS_DIR / "opengacha-rs"
        if tdir.is_dir():
            shutil.rmtree(tdir, ignore_errors=False)
        _record_component_state(game.id, comp.id, installed=False, verified=False, source="", path="")
        return True, f"Removed {comp.name}"

    storage_map = {
        "tool_extractor": "animestudio",
        "tool_vgmstream": "vgmstream",
        "tool_blender": "blender",
        "tool_adb": "adb",
    }
    sid = storage_map.get(comp.install_kind)
    if sid:
        ok, msg = storage.remove_component(sid)
        if ok:
            _record_component_state(game.id, comp.id, installed=False, verified=False, source="", path="")
        return ok, msg
    return False, f"Cannot uninstall component kind: {comp.install_kind}"
