"""Privacy-first anonymous Daily Active Users (DAU) counter client for OpenZenless."""
from __future__ import annotations

import hashlib
import json
import platform
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import config as cfg


def _default_version() -> str:
    from . import __version__

    return __version__


def utc_today_str(now: datetime | None = None) -> str:
    """Return canonical UTC calendar date (`YYYY-MM-DD`)."""
    dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d")


def compute_daily_client_id(salt: str, day_utc: str) -> str:
    """Compute a daily-rotated SHA-256 client digest so days cannot be correlated across dates."""
    msg = f"openzenless-dau:v1:{day_utc}:{salt}".encode("utf-8")
    return hashlib.sha256(msg).hexdigest()[:32]


def normalize_os_name(system: str | None = None) -> str:
    """Map host platform to a coarse bucket (`windows`, `linux`, `macos`, `other`)."""
    low = (system if system is not None else platform.system()).strip().lower()
    if "darwin" in low or "mac" in low:
        return "macos"
    if low.startswith("win") or "windows" in low:
        return "windows"
    if "linux" in low:
        return "linux"
    return "other"


def send_daily_active_ping(
    *,
    app_version: str | None = None,
    endpoint: str | None = None,
    force: bool = False,
    timeout: float = 4.0,
) -> dict:
    """Send at most one anonymous daily active user ping per UTC day to the Cloudflare Worker."""
    if not force and not cfg.is_daily_counter_enabled():
        return {"status": "disabled"}

    base = (endpoint if endpoint is not None else cfg.get_dau_endpoint()).strip().rstrip("/")
    if not base:
        return {"status": "unconfigured"}

    day = utc_today_str()
    if not force and cfg.get_last_dau_ping_day() == day:
        return {"status": "already_pinged", "day": day}

    ver = str(app_version or _default_version()).strip().lstrip("vV")[:24]
    salt = cfg.get_or_create_anonymous_salt()
    client_id = compute_daily_client_id(salt, day)
    payload = {
        "client_id": client_id,
        "day": day,
        "version": ver,
        "os": normalize_os_name(),
    }
    req = urllib.request.Request(
        f"{base}/ping",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"OpenZenless/{ver or '0'}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = int(getattr(resp, "status", 200))
            body = resp.read().decode("utf-8", errors="replace")
        if status_code < 200 or status_code >= 300:
            return {"status": "error", "day": day, "error": f"HTTP {status_code}"}
        parsed = json.loads(body) if body.strip() else {}
        cfg.set_last_dau_ping_day(day)
        return {
            "status": "ok",
            "day": str(parsed.get("day") or day),
            "daily_users": parsed.get("daily_users"),
        }
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
        return {"status": "error", "day": day, "error": str(exc)}


def fetch_daily_stats(*, endpoint: str | None = None, timeout: float = 4.0) -> dict:
    """Fetch public aggregate daily active user statistics (`GET /stats`)."""
    base = (endpoint if endpoint is not None else cfg.get_dau_endpoint()).strip().rstrip("/")
    if not base:
        return {"status": "unconfigured"}
    ver = str(_default_version()).strip().lstrip("vV")[:24]
    req = urllib.request.Request(
        f"{base}/stats",
        headers={"Accept": "application/json", "User-Agent": f"OpenZenless/{ver or '0'}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parsed = json.loads(resp.read().decode("utf-8", errors="replace"))
        if isinstance(parsed, dict):
            return {"status": "ok", **parsed}
        return {"status": "error", "error": "Invalid JSON stats payload"}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
        return {"status": "error", "error": str(exc)}


def send_daily_active_ping_async(
    on_done=None,
    *,
    app_version: str | None = None,
    endpoint: str | None = None,
    force: bool = False,
) -> threading.Thread:
    """Run `send_daily_active_ping` on a background daemon thread."""
    def _worker():
        res = send_daily_active_ping(app_version=app_version, endpoint=endpoint, force=force)
        if callable(on_done):
            on_done(res)

    th = threading.Thread(target=_worker, name="oz-dau-ping", daemon=True)
    th.start()
    return th
