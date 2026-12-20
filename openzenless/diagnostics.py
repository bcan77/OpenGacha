"""Environment, OpenGL and repair diagnostics used by the GUI and support flows."""
from __future__ import annotations

import os
import platform
import shutil
import sys
from importlib import metadata
from pathlib import Path

from . import config as cfg
from . import relaunch


_ENV_KEYS = (
    "QT_QPA_PLATFORM",
    "QT_OPENGL",
    "PYOPENGL_PLATFORM",
    "OPENGACHA_SAFE_GL",
    "OPENZENLESS_SAFE_GL",
    "OPENGACHA_GPU",
    "OPENZENLESS_GPU",
    "OPENGACHA_LAUNCHER_EXE",
    "OPENZENLESS_LAUNCHER_EXE",
    "OPENGACHA_LAUNCH_LOG",
    "OPENZENLESS_LAUNCH_LOG",
    "APPIMAGE",
    "WAYLAND_DISPLAY",
    "DISPLAY",
    "SESSIONNAME",
    "LIBGL_ALWAYS_SOFTWARE",
    "DRI_PRIME",
)


def _pkg_version(name: str) -> str:
    try:
        return metadata.version(name)
    except Exception:
        return ""


def log_file_path() -> Path:
    return cfg.env_path_any("OPENGACHA_LAUNCH_LOG", "OPENZENLESS_LAUNCH_LOG") or (Path(cfg.DATA_DIR) / "opengacha.log")


def read_log_tail(path: str | Path, *, max_bytes: int = 48 * 1024) -> str:
    p = Path(path)
    try:
        size = p.stat().st_size
        with p.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read()
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _disk_info(path: Path) -> dict:
    target = path if path.exists() else Path.home()
    try:
        usage = shutil.disk_usage(str(target))
        return {
            "path": str(target),
            "total_gb": round(usage.total / (1024 ** 3), 2),
            "free_gb": round(usage.free / (1024 ** 3), 2),
        }
    except Exception:
        return {"path": str(target), "total_gb": 0.0, "free_gb": 0.0}


def collect_environment(game_root: Path | None = None) -> dict:
    from . import __version__

    try:
        gpu = cfg.detect_gpu_info()
    except Exception:
        gpu = {}
    try:
        mem_total, mem_avail = cfg.detect_memory_gb()
    except Exception:
        mem_total, mem_avail = 0.0, 0.0
    try:
        hardware = cfg.get_hardware_profile()
    except Exception:
        hardware = {}
    env = {k: os.environ.get(k, "") for k in _ENV_KEYS}
    update_target = ""
    launcher = env.get("OPENGACHA_LAUNCHER_EXE", "").strip() or env.get("OPENZENLESS_LAUNCHER_EXE", "").strip()
    appimage = env.get("APPIMAGE", "").strip()
    if cfg.is_windows() and launcher:
        update_target = launcher
    elif cfg.is_linux() and appimage:
        update_target = appimage
    snapshot = {
        "app_version": __version__,
        "system": platform.system(),
        "platform": platform.platform(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "frozen": bool(getattr(sys, "frozen", False)),
        "qt": _pkg_version("PySide6"),
        "pyopengl": _pkg_version("PyOpenGL"),
        "numpy": _pkg_version("numpy"),
        "pillow": _pkg_version("Pillow"),
        "pygltflib": _pkg_version("pygltflib"),
        "safe_gl": bool(cfg.should_use_safe_opengl()),
        "gpu": gpu,
        "memory_total_gb": mem_total,
        "memory_available_gb": mem_avail,
        "hardware": hardware,
        "env": env,
        "app_dir": str(cfg.APP_DIR),
        "data_dir": str(cfg.DATA_DIR),
        "config_file": str(cfg.CONFIG_FILE),
        "tools_dir": str(cfg.TOOLS_DIR),
        "crash_reports_dir": str(cfg.CRASH_REPORTS_DIR),
        "log_file": str(log_file_path()),
        "launch_log": str(Path(cfg.DATA_DIR) / "launch.log"),
        "setup_log": str(Path(cfg.DATA_DIR) / "setup.log"),
        "update_target": update_target,
        "self_update_supported": bool(update_target),
        "disk": _disk_info(Path(cfg.DATA_DIR)),
    }
    if game_root is not None:
        try:
            snapshot["game"] = cfg.collect_game_version(Path(game_root))
        except Exception as exc:
            snapshot["game"] = {"exists": False, "error": str(exc)}
    return snapshot


def collect_tool_health() -> dict:
    try:
        from . import tools

        return tools.get_environment_status()
    except Exception as exc:
        return {"error": str(exc), "tools": [], "python_modules": {}}


def collect_snapshot(game_root: Path | None = None, *, include_tools: bool = True) -> dict:
    return {
        "environment": collect_environment(game_root),
        "health": collect_tool_health() if include_tools else {},
    }


def _fmt_env(env: dict) -> str:
    gpu = env.get("gpu") or {}
    hw = env.get("hardware") or {}
    disk = env.get("disk") or {}
    lines = [
        "OpenGacha Diagnostics",
        "=====================",
        f"Version:          {env.get('app_version', '')}",
        f"System:           {env.get('platform', '')} ({env.get('arch', '')})",
        f"Python:           {env.get('python', '')}  {env.get('python_executable', '')}",
        f"Qt / PyOpenGL:    {env.get('qt') or '?'} / {env.get('pyopengl') or '?'}",
        f"Safe OpenGL:      {'yes' if env.get('safe_gl') else 'no'}",
        f"GPU:              {gpu.get('vendor', 'Unknown')} ({gpu.get('driver') or 'driver unknown'}, discrete={gpu.get('has_discrete', '0')})",
        f"RAM:              {env.get('memory_available_gb', '?')}/{env.get('memory_total_gb', '?')} GiB available",
    ]
    if hw:
        lines.append(
            f"CPU/Workers:      {hw.get('cpu_threads', '?')} threads, index={hw.get('index_workers', '?')}, blender={hw.get('blender_workers', '?')}"
        )
    lines.extend([
        f"App Dir:          {env.get('app_dir', '')}",
        f"Data Dir:         {env.get('data_dir', '')}",
        f"Config:           {env.get('config_file', '')}",
        f"Log:              {env.get('log_file', '')}",
        f"Free Disk:        {disk.get('free_gb', '?')}/{disk.get('total_gb', '?')} GiB",
        f"Update Target:    {env.get('update_target') or 'not packaged (source run)'}",
        "",
        "Relevant Environment",
        "--------------------",
    ])
    for key, val in (env.get("env") or {}).items():
        if str(val or "").strip():
            lines.append(f"{key}={val}")
    game = env.get("game") or {}
    if game:
        lines.extend([
            "",
            "Game Source",
            "-----------",
            f"Root:             {game.get('game_root', '')}",
            f"Platform:         {game.get('platform', '')}",
            f"Revisions:        base={game.get('base_revision', '?')} res={game.get('res_revision', '?')} data={game.get('data_revision', '?')}",
            f"Containers:       {game.get('blk_count', 0):,} .blk / {game.get('pck_count', 0):,} .pck",
        ])
    return "\n".join(lines)


def _fmt_health(health: dict) -> str:
    if not health or health.get("error"):
        return f"Tool health unavailable: {(health or {}).get('error', '')}".strip()
    lines = [
        "Tool & Dependency Health",
        "========================",
        f"Host:             {health.get('os_detail', '')} ({health.get('arch', '')})",
        f"Display:          {health.get('display', '')}",
        f"Python Modules:   " + ", ".join(
            f"{k}={'OK' if v else 'NO'}" for k, v in (health.get("python_modules") or {}).items()
        ),
        "",
    ]
    for row in health.get("tools") or []:
        lines.append(
            f"[{row.get('status', '?')}] {row.get('name', '')}"
            + (f"  ->  {row.get('path')}" if row.get("path") else "")
        )
    return "\n".join(lines)


def format_snapshot(snapshot: dict, gl_info: dict | None = None) -> str:
    env = snapshot.get("environment") or {}
    parts = [_fmt_env(env)]
    health = snapshot.get("health") or {}
    if health:
        parts.append(_fmt_health(health))
    if gl_info:
        parts.append(format_gl_info(gl_info))
    return "\n\n".join(parts)


def format_gl_info(gl_info: dict) -> str:
    lines = ["OpenGL Probe", "============"]
    if not gl_info.get("ok"):
        lines.append(f"FAILED: {gl_info.get('error') or 'OpenGL context could not be created'}")
        lines.append("Suggested fix: run the Diagnostics Center action 'Restart in Safe Mode'.")
        return "\n".join(lines)
    lines.extend([
        f"Version:          {gl_info.get('version', '')}",
        f"Renderer:         {gl_info.get('renderer', '')}",
        f"Vendor:           {gl_info.get('vendor', '')}",
        f"GLSL:             {gl_info.get('glsl', '')}",
        f"Max Texture:      {gl_info.get('max_texture', '?')}",
        f"Extensions:       {gl_info.get('extension_count', '?')}",
        f"Shader compile:   {'OK' if gl_info.get('shader_ok') else 'FAILED'}",
    ])
    if gl_info.get("shader_error"):
        lines.append(f"Shader error:     {gl_info['shader_error']}")
    if gl_info.get("software"):
        lines.append("Note:             software renderer detected")
    return "\n".join(lines)


def probe_opengl() -> dict:
    """Create an offscreen compatibility-profile context and report real driver capabilities."""
    try:
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat
    except Exception as exc:
        return {"ok": False, "error": f"Qt OpenGL bindings unavailable: {exc}"}

    surface = None
    context = None
    try:
        fmt = QSurfaceFormat()
        fmt.setRenderableType(QSurfaceFormat.OpenGL)
        fmt.setProfile(QSurfaceFormat.CompatibilityProfile)
        fmt.setVersion(2, 1)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(0)
        surface = QOffscreenSurface()
        surface.setFormat(fmt)
        surface.create()
        if not surface.isValid():
            return {"ok": False, "error": "Offscreen OpenGL surface could not be created."}
        context = QOpenGLContext()
        context.setFormat(fmt)
        if not context.create():
            return {"ok": False, "error": "OpenGL context creation failed."}
        if not context.makeCurrent(surface):
            return {"ok": False, "error": "OpenGL context could not be made current."}
        from OpenGL import GL as gl

        def _str(enum):
            try:
                val = gl.glGetString(enum)
                return val.decode("utf-8", errors="replace") if isinstance(val, (bytes, bytearray)) else str(val or "")
            except Exception:
                return ""

        version = _str(gl.GL_VERSION)
        renderer = _str(gl.GL_RENDERER)
        vendor = _str(gl.GL_VENDOR)
        glsl = _str(gl.GL_SHADING_LANGUAGE_VERSION)
        try:
            max_tex = int(gl.glGetIntegerv(gl.GL_MAX_TEXTURE_SIZE))
        except Exception:
            max_tex = 0
        extensions = ""
        try:
            raw_ext = gl.glGetString(gl.GL_EXTENSIONS)
            if raw_ext:
                extensions = raw_ext.decode("utf-8", errors="replace") if isinstance(raw_ext, (bytes, bytearray)) else str(raw_ext)
        except Exception:
            pass
        shader_ok = False
        shader_error = ""
        try:
            from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram

            prog = QOpenGLShaderProgram()
            ok_v = prog.addShaderFromSourceCode(
                QOpenGLShader.Vertex,
                "#version 120\nvoid main(){ gl_Position = ftransform(); }",
            )
            ok_f = prog.addShaderFromSourceCode(
                QOpenGLShader.Fragment,
                "#version 120\nvoid main(){ gl_FragColor = vec4(1.0); }",
            )
            shader_ok = bool(ok_v and ok_f and prog.link())
            if not shader_ok:
                shader_error = prog.log().strip()[:600]
        except Exception as exc:
            shader_error = str(exc)
        software_tokens = ("llvmpipe", "softpipe", "swiftshader", "gdi generic", "microsoft basic", "lavapipe")
        low_renderer = renderer.lower()
        return {
            "ok": True,
            "version": version,
            "renderer": renderer,
            "vendor": vendor,
            "glsl": glsl,
            "max_texture": max_tex,
            "extension_count": len(extensions.split()) if extensions else 0,
            "shader_ok": shader_ok,
            "shader_error": shader_error,
            "software": any(tok in low_renderer for tok in software_tokens),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        try:
            if context is not None:
                context.doneCurrent()
        except Exception:
            pass
        try:
            if surface is not None:
                surface.destroy()
        except Exception:
            pass


def restart_plan(*, safe_gl: bool = False, repair: bool = False) -> dict:
    launcher = cfg.env_path_any("OPENGACHA_LAUNCHER_EXE", "OPENZENLESS_LAUNCHER_EXE")
    appimage = cfg.env_path("APPIMAGE")
    env: dict[str, str | None] = {}
    if safe_gl:
        env["OPENGACHA_SAFE_GL"] = "1"
        env["OPENZENLESS_SAFE_GL"] = "1"
        env["QT_OPENGL"] = "software"
    else:
        env["OPENGACHA_SAFE_GL"] = "0"
        env["OPENZENLESS_SAFE_GL"] = "0"
        env["QT_OPENGL"] = None
    if cfg.is_windows() and launcher is not None and launcher.is_file():
        command = [str(launcher)]
        if safe_gl:
            command.append("--safe-gl")
        else:
            command.append("--no-safe-gl")
        if repair:
            command.append("--repair")
        return {"kind": "launcher", "command": command, "env": env}
    if cfg.is_linux() and appimage is not None and appimage.is_file():
        return {"kind": "appimage", "command": [str(appimage)], "env": env}
    main_py = Path(cfg.APP_DIR) / "opengacha.py"
    if not main_py.is_file():
        main_py = Path(cfg.APP_DIR) / "openzenless.py"
    command = [sys.executable, str(main_py)]
    return {"kind": "source", "command": command, "env": env}


def restart_app(*, safe_gl: bool = False) -> dict:
    plan = restart_plan(safe_gl=safe_gl)
    result = relaunch.restart_after_exit(plan["command"], env=plan["env"], cwd=cfg.APP_DIR)
    result.update({"kind": plan["kind"], "command": plan["command"], "env": plan["env"]})
    return result


def repair_installation() -> dict:
    plan = restart_plan(repair=True)
    if plan["kind"] != "launcher":
        raise RuntimeError(
            "Automatic installation repair is available in the packaged Windows launcher. "
            "For source runs, repair the Python environment instead."
        )
    result = relaunch.restart_after_exit(plan["command"], env=plan["env"], cwd=cfg.APP_DIR)
    result.update({"kind": plan["kind"], "command": plan["command"]})
    return result


def open_paths() -> dict:
    return {
        "data_dir": str(cfg.DATA_DIR),
        "crash_reports": str(cfg.CRASH_REPORTS_DIR),
        "log": str(log_file_path()),
        "launch_log": str(Path(cfg.DATA_DIR) / "launch.log"),
        "setup_log": str(Path(cfg.DATA_DIR) / "setup.log"),
    }
