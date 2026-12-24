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


def _urlopen_with_retry(req: urllib.request.Request, *, timeout: float) -> tuple[int, str]:
    last_exc: Exception | None = None
    for _ in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status_code = int(getattr(resp, "status", 200))
                body = resp.read().decode("utf-8", errors="replace")
            return status_code, body
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc


def send_daily_active_ping(
    *,
    app_version: str | None = None,
    endpoint: str | None = None,
    force: bool = False,
    timeout: float = 10.0,
) -> dict:
    """Send at most one anonymous daily active user ping per UTC day when telemetry is enabled."""
    if not force and not cfg.is_telemetry_enabled():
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
            "User-Agent": f"OpenGacha/{ver or '0'}",
        },
    )
    try:
        status_code, body = _urlopen_with_retry(req, timeout=timeout)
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


def fetch_daily_stats(*, endpoint: str | None = None, timeout: float = 10.0) -> dict:
    """Fetch public aggregate daily active user statistics (`GET /stats`)."""
    base = (endpoint if endpoint is not None else cfg.get_dau_endpoint()).strip().rstrip("/")
    if not base:
        return {"status": "unconfigured"}
    ver = str(_default_version()).strip().lstrip("vV")[:24]
    req = urllib.request.Request(
        f"{base}/stats",
        headers={"Accept": "application/json", "User-Agent": f"OpenGacha/{ver or '0'}"},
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


def _post_telemetry_json(
    path_suffix: str,
    payload: dict,
    *,
    ver: str,
    endpoint: str | None = None,
    timeout: float = 10.0,
) -> dict:
    base = (endpoint if endpoint is not None else cfg.get_dau_endpoint()).strip().rstrip("/")
    if not base:
        return {"status": "unconfigured"}
    req = urllib.request.Request(
        f"{base}{path_suffix}",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"OpenGacha/{ver or '0'}",
        },
    )
    try:
        status_code, body = _urlopen_with_retry(req, timeout=timeout)
        if status_code < 200 or status_code >= 300:
            return {"status": "error", "error": f"HTTP {status_code}"}
        parsed = json.loads(body) if body.strip() else {}
        return {"status": "ok", **(parsed if isinstance(parsed, dict) else {})}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
        return {"status": "error", "error": str(exc)}


def send_export_telemetry(
    *,
    category: str,
    status: str,
    duration_ms: int,
    item_count: int = 1,
    error_code: str = "",
    game: str = "zzz",
    item_name: str = "",
    engine: str = "",
    source_kind: str = "",
    log_tail: str = "",
    app_version: str | None = None,
    endpoint: str | None = None,
    force: bool = False,
    timeout: float = 10.0,
) -> dict:
    """Submit anonymized export duration/status metrics (`POST /telemetry/export`)."""
    if not force and not cfg.is_telemetry_enabled():
        return {"status": "disabled"}
    day = utc_today_str()
    ver = str(app_version or _default_version()).strip().lstrip("vV")[:24]
    salt = cfg.get_or_create_anonymous_salt()
    safe_log_tail = ""
    if log_tail:
        from . import error_reporting

        safe_log_tail = error_reporting.sanitize_text(str(log_tail))[-2500:]
    payload = {
        "client_id": compute_daily_client_id(salt, day),
        "day": day,
        "version": ver,
        "os": normalize_os_name(),
        "game": str(game or "zzz").strip().lower()[:16],
        "item_name": str(item_name or "").strip()[:120],
        "engine": str(engine or "").strip().lower()[:24],
        "source_kind": str(source_kind or "").strip().lower()[:24],
        "category": str(category or "general")[:48],
        "status": str(status or "done")[:24],
        "duration_ms": max(0, int(duration_ms or 0)),
        "item_count": max(1, int(item_count or 1)),
        "error_code": str(error_code or "")[:500],
        "log_tail": safe_log_tail,
    }
    return _post_telemetry_json("/telemetry/export", payload, ver=ver, endpoint=endpoint, timeout=timeout)


def send_crash_telemetry(
    report: dict,
    *,
    app_version: str | None = None,
    endpoint: str | None = None,
    force: bool = False,
    timeout: float = 10.0,
) -> dict:
    """Submit a sanitized crash/error report automatically (`POST /telemetry/crash`)."""
    if not isinstance(report, dict):
        return {"status": "error", "error": "Invalid report"}
    if not force and not cfg.is_telemetry_enabled():
        return {"status": "disabled"}
    day = utc_today_str()
    ver = str(app_version or _default_version()).strip().lstrip("vV")[:24]
    salt = cfg.get_or_create_anonymous_salt()
    bcs = [str(b)[:160] for b in (report.get("breadcrumbs") or ())[-10:]]
    payload = {
        "client_id": compute_daily_client_id(salt, day),
        "day": day,
        "version": ver,
        "os": normalize_os_name(),
        "fingerprint": str(report.get("fingerprint") or "")[:32],
        "context": str(report.get("context") or "runtime")[:48],
        "title": str(report.get("title") or "Unexpected Error")[:180],
        "message": str(report.get("message") or "")[:2000],
        "traceback": str(report.get("traceback") or "")[:12000],
        "breadcrumbs": bcs,
    }
    return _post_telemetry_json("/telemetry/crash", payload, ver=ver, endpoint=endpoint, timeout=timeout)


def send_export_telemetry_async(**kwargs) -> threading.Thread:
    """Run `send_export_telemetry` on a background daemon thread."""
    th = threading.Thread(
        target=send_export_telemetry,
        kwargs=kwargs,
        name="oz-export-telemetry",
        daemon=True,
    )
    th.start()
    return th


def send_crash_telemetry_async(report: dict, **kwargs) -> threading.Thread:
    """Run `send_crash_telemetry` on a background daemon thread."""
    th = threading.Thread(
        target=send_crash_telemetry,
        args=(report,),
        kwargs=kwargs,
        name="oz-crash-telemetry",
        daemon=True,
    )
    th.start()
    return th
