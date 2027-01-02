"""GitHub Releases update checker for OpenZenless (pure Python stdlib)."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import config as cfg
from . import relaunch


_IGNORED_ASSET_SUFFIXES = (".sha256", ".sha512", ".sig", ".asc", ".zsync", ".blockmap")


def _default_version() -> str:
    from . import __version__

    return __version__


def parse_version(version: str) -> tuple[tuple[int, ...], int, str]:
    """Parse version/tag string into `(numeric_tuple, is_stable, prerelease_tag)`."""
    raw = str(version or "").strip()
    main = raw.split("+", 1)[0].strip()
    m = re.match(r"^[vV]?(\d+(?:\.\d+)*)(.*)$", main)
    if not m:
        return ((0, 0, 0), 0, raw.lower())
    nums = tuple(int(p) for p in m.group(1).split("."))
    while len(nums) < 3:
        nums = nums + (0,)
    rest = m.group(2).lstrip("-._ ").strip()
    is_stable = 0 if rest else 1
    return (nums, is_stable, rest.lower())


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` represents a strictly newer release than `current`."""
    parsed_latest = parse_version(latest)
    if parsed_latest[0] == (0, 0, 0) and not any(ch.isdigit() for ch in str(latest or "")):
        return False
    return parsed_latest > parse_version(current)


def select_release_asset(
    assets: list[dict],
    system: str | None = None,
    machine: str | None = None,
) -> dict | None:
    """Choose the best downloadable GitHub Release asset for the host OS/architecture."""
    sys_name = (system if system is not None else platform.system()).lower()
    arch = (machine if machine is not None else platform.machine()).lower()
    is_arm = any(k in arch for k in ("arm64", "aarch64"))
    is_x64 = any(k in arch for k in ("x86_64", "amd64", "x64"))

    best: tuple[int, dict] | None = None
    for item in assets or ():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or item.get("download_url") or "").strip()
        if not name or not url:
            continue
        low = name.lower()
        if low.endswith(_IGNORED_ASSET_SUFFIXES):
            continue

        score = 0
        if "darwin" in sys_name or "mac" in sys_name:
            if low.endswith(".dmg"):
                score = 100
            elif low.endswith((".zip", ".tar.gz")) and ("mac" in low or "darwin" in low or "osx" in low):
                score = 70
        elif sys_name.startswith("win") or "windows" in sys_name:
            if low.endswith(".exe"):
                score = 100
            elif low.endswith(".msi"):
                score = 90
            elif low.endswith(".zip") and ("win" in low or "windows" in low):
                score = 70
        elif "linux" in sys_name:
            if low.endswith(".appimage"):
                score = 100
            elif low.endswith((".tar.gz", ".tar.xz")) and ("linux" in low or not ("win" in low or "mac" in low or "darwin" in low)):
                score = 70
            elif low.endswith(".deb"):
                score = 60

        if score < 50:
            continue

        if is_x64 and any(k in low for k in ("x86_64", "amd64", "win64", "x64")):
            score += 20
        elif is_arm and any(k in low for k in ("arm64", "aarch64")):
            score += 20
        elif is_x64 and any(k in low for k in ("arm64", "aarch64")):
            score -= 30

        cand = {
            "name": name,
            "download_url": url,
            "size": int(item.get("size") or 0),
            "digest": str(item.get("digest") or "").strip(),
        }
        if best is None or score > best[0]:
            best = (score, cand)
    return best[1] if best is not None else None


def check_for_updates(
    current_version: str | None = None,
    *,
    force: bool = False,
    min_interval_sec: int = 6 * 3600,
    timeout: float = 6.0,
    include_prereleases: bool = False,
    api_url: str | None = None,
) -> dict:
    """Query GitHub Releases for a newer OpenZenless version without raising on network errors."""
    cur = str(current_version or _default_version()).strip().lstrip("vV")
    base_res = {
        "status": "up_to_date",
        "current_version": cur,
        "latest_version": cur,
        "tag_name": f"v{cur}",
        "release_name": "",
        "release_notes": "",
        "release_url": cfg.GITHUB_RELEASES_URL,
        "published_at": "",
        "asset": None,
        "update_available": False,
        "skipped": False,
        "error": "",
    }

    if not force:
        if not cfg.is_auto_update_check_enabled():
            base_res["status"] = "disabled"
            return base_res
        last_ts = cfg.get_last_update_check_ts()
        if last_ts > 0 and (time.time() - last_ts) < max(0, int(min_interval_sec)):
            base_res["status"] = "throttled"
            return base_res

    target_url = api_url or (
        f"https://api.github.com/repos/{cfg.GITHUB_REPO}/releases?per_page=1"
        if include_prereleases
        else cfg.GITHUB_LATEST_RELEASE_API
    )
    req = urllib.request.Request(
        target_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"OpenZenless/{cur}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if isinstance(data, list):
            data = data[0] if data else {}
        if not isinstance(data, dict) or not data.get("tag_name"):
            raise ValueError("Empty release payload from GitHub Releases API")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
        base_res["status"] = "error"
        base_res["error"] = str(exc)
        return base_res

    cfg.set_last_update_check_ts(time.time())
    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("vV") or cur
    assets = [a for a in (data.get("assets") or []) if isinstance(a, dict)]
    asset = select_release_asset(assets)
    if isinstance(asset, dict):
        asset_name = str(asset.get("name") or "")
        for item in assets:
            iname = str(item.get("name") or "")
            if iname and iname in (f"{asset_name}.sha256", f"{asset_name}.sha256sum"):
                asset["checksum_url"] = str(
                    item.get("browser_download_url") or item.get("download_url") or ""
                ).strip()
                break
    base_res.update({
        "latest_version": latest,
        "tag_name": tag or f"v{latest}",
        "release_name": str(data.get("name") or tag or f"OpenZenless v{latest}"),
        "release_notes": str(data.get("body") or "").strip(),
        "release_url": str(data.get("html_url") or cfg.GITHUB_RELEASES_URL),
        "published_at": str(data.get("published_at") or ""),
        "asset": asset,
    })

    if not is_newer_version(latest, cur):
        base_res["status"] = "up_to_date"
        return base_res

    skipped_ver = cfg.get_skipped_update_version()
    if not force and skipped_ver and parse_version(skipped_ver) == parse_version(latest):
        base_res["status"] = "skipped"
        base_res["skipped"] = True
        return base_res

    base_res["status"] = "update_available"
    base_res["update_available"] = True
    return base_res


class UpdateCancelled(Exception):
    """Raised when a user cancels an in-app update download."""


def update_cache_dir() -> Path:
    return Path(cfg.DATA_DIR) / "updates"


def current_update_target() -> Path | None:
    """Return the packaged launcher/AppImage that can be replaced in place, if any."""
    launcher = cfg.env_path_any("OPENGACHA_LAUNCHER_EXE", "OPENZENLESS_LAUNCHER_EXE")
    if cfg.is_windows() and launcher is not None and launcher.is_file():
        return launcher
    appimage = cfg.env_path("APPIMAGE")
    if cfg.is_linux() and appimage is not None and appimage.is_file():
        return appimage
    return None


def _directory_writable(path: Path) -> bool:
    """Verify a directory is actually writable (os.access is unreliable for Windows ACLs)."""
    if not path.is_dir():
        return False
    tmp_name = ""
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".oz_write_", dir=str(path))
        os.close(fd)
        os.unlink(tmp_name)
        return True
    except OSError:
        try:
            if tmp_name:
                os.unlink(tmp_name)
        except OSError:
            pass
        return False


def is_self_update_supported() -> bool:
    return current_update_target() is not None


def sha256_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    try:
        from . import rust_bridge

        fast = rust_bridge.sha256_file_ffi(path)
        if fast:
            return fast
    except Exception:
        pass
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _asset_expected_sha256(asset: dict) -> str:
    digest = str((asset or {}).get("digest") or "").strip().lower()
    if digest.startswith("sha256:"):
        digest = digest.split(":", 1)[1].strip()
    if re.fullmatch(r"[0-9a-f]{64}", digest):
        return digest
    return ""


def _parse_sha256_text(text: str) -> str:
    m = re.search(r"(?i)\b([0-9a-f]{64})\b", str(text or ""))
    return m.group(1).lower() if m else ""


def fetch_expected_sha256(info: dict, *, timeout: float = 10.0) -> str:
    """Return the release's expected SHA-256 digest when GitHub/checksum assets provide one."""
    asset = info.get("asset") if isinstance(info.get("asset"), dict) else {}
    digest = _asset_expected_sha256(asset)
    if digest:
        return digest
    url = str(asset.get("checksum_url") or "").strip()
    if not url:
        return ""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"OpenZenless/{_default_version()}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _parse_sha256_text(resp.read(8192).decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return ""


def _download_url(
    url: str,
    dest: Path,
    *,
    total_hint: int = 0,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 30.0,
) -> int:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"OpenZenless/{_default_version()}"},
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = 0
    total = max(0, int(total_hint or 0))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        try:
            total = max(total, int(resp.headers.get("Content-Length") or 0))
        except (TypeError, ValueError, AttributeError):
            pass
        with dest.open("wb") as fh:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise UpdateCancelled("Update download cancelled")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if callable(progress_cb):
                    try:
                        progress_cb(done, total, "Downloading update...")
                    except TypeError:
                        progress_cb(done, total)
    return done


def download_update(
    info: dict,
    *,
    dest_dir: str | Path | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 30.0,
) -> dict:
    """Download the selected release asset into the update cache and verify it when possible."""
    asset = info.get("asset") if isinstance(info.get("asset"), dict) else {}
    url = str(asset.get("download_url") or "").strip()
    name = Path(str(asset.get("name") or "").strip()).name
    if not url or not name:
        raise ValueError("This release does not expose a downloadable asset for your platform.")

    version = str(info.get("latest_version") or info.get("tag_name") or "latest").strip().lstrip("vV")
    base = Path(dest_dir).expanduser() if dest_dir else (update_cache_dir() / version)
    dest = base / name
    expected = fetch_expected_sha256(info, timeout=min(timeout, 15.0))
    if dest.is_file() and dest.stat().st_size > 0:
        existing_hash = sha256_file(dest)
        if (expected and existing_hash == expected) or (
            not expected and int(asset.get("size") or 0) == dest.stat().st_size
        ):
            if callable(progress_cb):
                size = dest.stat().st_size
                progress_cb(size, size, "Using previously downloaded update...")
            return {
                "path": str(dest),
                "name": name,
                "size": dest.stat().st_size,
                "sha256": existing_hash,
                "expected_sha256": expected,
                "verified": bool(expected and existing_hash == expected),
                "version": version,
                "download_url": url,
                "reused": True,
            }

    part = dest.with_name(dest.name + ".part")
    if callable(progress_cb):
        progress_cb(0, int(asset.get("size") or 0), "Starting update download...")
    try:
        _download_url(
            url,
            part,
            total_hint=int(asset.get("size") or 0),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            timeout=timeout,
        )
        digest = sha256_file(part)
        if expected and digest != expected:
            raise ValueError(
                "Downloaded update failed SHA-256 verification. Please retry or download manually from GitHub Releases."
            )
        os.replace(part, dest)
    except Exception:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "path": str(dest),
        "name": name,
        "size": dest.stat().st_size,
        "sha256": digest,
        "expected_sha256": expected,
        "verified": bool(expected and digest == expected),
        "version": version,
        "download_url": url,
        "reused": False,
    }


def _is_inno_setup_installer(path: Path) -> bool:
    if path.suffix.lower() != ".exe":
        return False
    try:
        with path.open("rb") as fh:
            head = fh.read(512 * 1024)
        return b"Inno Setup" in head
    except OSError:
        return False


def install_downloaded_update(download: dict | str | Path, info: dict | None = None) -> dict:
    """Stage a downloaded update so the detached helper can replace the launcher/AppImage or run Inno Setup after exit."""
    path = Path(download.get("path") if isinstance(download, dict) else download).expanduser()
    target = current_update_target()
    if target is None:
        raise RuntimeError(
            "In-app install is only available for the packaged Windows launcher or Linux AppImage. "
            "Download the latest release from GitHub instead."
        )
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError(f"Downloaded update file is missing or empty: {path}")
    expected = ""
    if isinstance(info, dict):
        expected = fetch_expected_sha256(info, timeout=10.0)
    if expected and sha256_file(path) != expected:
        raise ValueError("Downloaded update failed SHA-256 verification before install.")
    if cfg.is_windows() and _is_inno_setup_installer(path):
        result = relaunch.restart_after_exit(
            [str(path), "/SILENT", "/CLOSEAPPLICATIONS", "/NORESTART"]
        )
        result.update({"target": str(target), "new_file": str(path), "backup": "", "installer_mode": "inno"})
        return result
    if not _directory_writable(target.parent):
        raise RuntimeError(f"The update cannot be installed because this folder is not writable:\n{target.parent}")
    backup = target.with_name(target.name + ".previous")
    result = relaunch.replace_after_exit(target, path, backup=backup, command=[str(target)])
    result.update({"target": str(target), "new_file": str(path), "backup": str(backup)})
    return result


def rollback_available() -> bool:
    target = current_update_target()
    return bool(target and target.with_name(target.name + ".previous").is_file())


def rollback_update() -> dict:
    """Restore the previous launcher/AppImage kept by the last in-app update."""
    target = current_update_target()
    if target is None:
        raise RuntimeError("No packaged install is available to roll back.")
    backup = target.with_name(target.name + ".previous")
    if not backup.is_file():
        raise RuntimeError("No previous update backup was found.")
    if not _directory_writable(target.parent):
        raise RuntimeError(f"The update cannot be rolled back because this folder is not writable:\n{target.parent}")
    failed = target.with_name(f"{target.name}.failed-{int(time.time())}")
    result = relaunch.replace_after_exit(target, backup, backup=failed, command=[str(target)])
    result.update({"target": str(target), "restored_from": str(backup), "failed_copy": str(failed)})
    return result


def check_for_updates_async(
    on_result,
    *,
    current_version: str | None = None,
    force: bool = False,
    include_prereleases: bool = False,
) -> threading.Thread:
    """Run `check_for_updates` on a background daemon thread and invoke `on_result(dict)`."""
    def _worker():
        res = check_for_updates(
            current_version=current_version,
            force=force,
            include_prereleases=include_prereleases,
        )
        if callable(on_result):
            on_result(res)

    th = threading.Thread(target=_worker, name="oz-update-check", daemon=True)
    th.start()
    return th
