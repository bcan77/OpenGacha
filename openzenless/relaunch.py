"""Detached self-restart helpers used by the updater and diagnostics center."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import config as cfg


_HELPER_SOURCE = r'''import json
import os
import shutil
import subprocess
import sys
import time


def _alive(pid):
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _detached_popen(cmd, *, cwd=None, env=None):
    kwargs = {
        "cwd": cwd or None,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _remove(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def _retry_replace_op(fn, attempts=16, delay=0.5):
    """Retry transient Windows Defender / handle-teardown sharing violations."""
    import errno
    last_exc = None
    for idx in range(max(1, attempts)):
        try:
            return fn()
        except OSError as exc:
            last_exc = exc
            retryable = (
                isinstance(exc, PermissionError)
                or getattr(exc, "winerror", None) in (5, 32, 33)
                or getattr(exc, "errno", None) in (errno.EACCES, errno.EBUSY)
            )
            if not retryable or idx + 1 >= attempts:
                raise
            time.sleep(delay)
    if last_exc is not None:
        raise last_exc


def _replace_file(src, dst):
    """Replace dst with src, staging a same-volume copy when crossing drives/filesystems."""
    try:
        os.replace(src, dst)
        return
    except OSError as exc:
        import errno
        cross_device = (getattr(exc, "errno", None) == getattr(errno, "EXDEV", 18)
                        or getattr(exc, "winerror", None) == 17)
        if not cross_device:
            raise
    dst_dir = os.path.dirname(os.path.abspath(dst))
    staged = os.path.join(dst_dir, "." + os.path.basename(dst) + f".oznew-{os.getpid()}")
    try:
        shutil.copy2(src, staged)
        os.replace(staged, dst)
    except Exception:
        _remove(staged)
        raise


def _log_error(message):
    try:
        with open(sys.argv[1] + ".log", "a", encoding="utf-8") as fh:
            fh.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + str(message) + "\n")
    except Exception:
        pass


def main():
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    deadline = time.time() + float(payload.get("wait_timeout") or 120.0)
    while _alive(payload.get("wait_pid")) and time.time() < deadline:
        time.sleep(0.4)
    time.sleep(float(payload.get("settle") or 1.0))

    action = str(payload.get("action") or "run")
    target = str(payload.get("target") or "")
    new_file = str(payload.get("new_file") or "")
    backup = str(payload.get("backup") or "")
    if action == "replace":
        try:
            if backup:
                if os.path.exists(backup):
                    _retry_replace_op(lambda: os.remove(backup))
                if target and os.path.exists(target):
                    _retry_replace_op(lambda: os.replace(target, backup))
            if target and os.path.exists(target):
                _retry_replace_op(lambda: os.remove(target))
            _retry_replace_op(lambda: _replace_file(new_file, target))
            if target and os.name != "nt":
                os.chmod(target, 0o755)
        except Exception as exc:
            _log_error(f"replace failed: {exc}")
            try:
                if target and not os.path.exists(target) and backup and os.path.exists(backup):
                    shutil.copy2(backup, target)
            except Exception as restore_exc:
                _log_error(f"restoring backup failed: {restore_exc}")

    if action in ("run", "replace") and payload.get("restart"):
        command = payload.get("command") or ([target] if target else [])
        if command:
            env = os.environ.copy()
            for k, v in (payload.get("env") or {}).items():
                if v is None:
                    env.pop(str(k), None)
                else:
                    env[str(k)] = str(v)
            try:
                _detached_popen([str(x) for x in command], cwd=payload.get("cwd") or None, env=env)
            except Exception:
                pass

    for path in payload.get("cleanup") or ():
        _remove(path)
    _remove(sys.argv[1])
    _remove(__file__)


if __name__ == "__main__":
    main()
'''


def relaunch_dir() -> Path:
    return Path(cfg.DATA_DIR) / "relaunch"


def _new_id() -> str:
    return f"{int(time.time())}_{os.getpid()}_{uuid.uuid4().hex[:8]}"


def prepare_relaunch(
    command: list[str] | tuple[str, ...],
    *,
    env: dict[str, str | None] | None = None,
    cwd: str | Path | None = None,
    wait_pid: int | None = None,
    cleanup: list[str] | tuple[str, ...] = (),
    settle: float = 1.0,
) -> tuple[Path, Path]:
    """Write a detached helper that waits for this process to exit, then runs `command`."""
    base = relaunch_dir()
    base.mkdir(parents=True, exist_ok=True)
    rid = _new_id()
    script = base / f"{rid}_helper.py"
    config = base / f"{rid}.json"
    payload = {
        "action": "run",
        "command": [str(x) for x in command],
        "env": {str(k): (None if v is None else str(v)) for k, v in (env or {}).items()},
        "cwd": str(cwd) if cwd else "",
        "wait_pid": int(wait_pid if wait_pid is not None else os.getpid()),
        "cleanup": [str(x) for x in cleanup],
        "restart": True,
        "settle": float(settle),
    }
    script.write_text(_HELPER_SOURCE, encoding="utf-8")
    config.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return script, config


def prepare_replace(
    target: str | Path,
    new_file: str | Path,
    *,
    backup: str | Path | None = None,
    command: list[str] | tuple[str, ...] | None = None,
    env: dict[str, str | None] | None = None,
    cwd: str | Path | None = None,
    wait_pid: int | None = None,
    restart: bool = True,
    cleanup: list[str] | tuple[str, ...] = (),
    settle: float = 1.2,
) -> tuple[Path, Path]:
    """Write a detached helper that swaps `target` with `new_file` and restarts it."""
    base = relaunch_dir()
    base.mkdir(parents=True, exist_ok=True)
    rid = _new_id()
    script = base / f"{rid}_helper.py"
    config = base / f"{rid}.json"
    target_s = str(target)
    payload = {
        "action": "replace",
        "target": target_s,
        "new_file": str(new_file),
        "backup": str(backup or ""),
        "command": [str(x) for x in (command or [target_s])],
        "env": {str(k): (None if v is None else str(v)) for k, v in (env or {}).items()},
        "cwd": str(cwd) if cwd else "",
        "wait_pid": int(wait_pid if wait_pid is not None else os.getpid()),
        "cleanup": [str(x) for x in cleanup],
        "restart": bool(restart),
        "settle": float(settle),
    }
    script.write_text(_HELPER_SOURCE, encoding="utf-8")
    config.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return script, config


def spawn_helper(script: str | Path, config: str | Path) -> subprocess.Popen:
    """Launch a prepared helper fully detached from the current GUI process."""
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen([sys.executable, str(script), str(config)], **kwargs)


def restart_after_exit(
    command: list[str] | tuple[str, ...],
    *,
    env: dict[str, str | None] | None = None,
    cwd: str | Path | None = None,
    wait_pid: int | None = None,
) -> dict:
    script, config = prepare_relaunch(command, env=env, cwd=cwd, wait_pid=wait_pid)
    proc = spawn_helper(script, config)
    return {"helper": str(script), "config": str(config), "pid": int(proc.pid)}


def replace_after_exit(
    target: str | Path,
    new_file: str | Path,
    *,
    backup: str | Path | None = None,
    command: list[str] | tuple[str, ...] | None = None,
    env: dict[str, str | None] | None = None,
    restart: bool = True,
    wait_pid: int | None = None,
) -> dict:
    script, config = prepare_replace(
        target,
        new_file,
        backup=backup,
        command=command,
        env=env,
        restart=restart,
        wait_pid=wait_pid,
    )
    proc = spawn_helper(script, config)
    return {"helper": str(script), "config": str(config), "pid": int(proc.pid)}
