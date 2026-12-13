"""GitHub Releases update checker for OpenZenless (pure Python stdlib)."""
from __future__ import annotations

import json
import platform
import re
import threading
import time
import urllib.error
import urllib.request

from . import config as cfg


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
    asset = select_release_asset(data.get("assets") or [])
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
