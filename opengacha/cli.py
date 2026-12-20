"""Command-line entry point for OpenGacha MainLauncher with transparent ZZZ passthrough."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from openzenless import config as cfg
from . import __version__, installer
from .registry import get_registry


def _cmd_games(as_json: bool) -> int:
    reg = get_registry()
    rows = []
    for g in reg.list_games():
        st = installer.inspect_game_install(g.id, registry=reg)
        rows.append({
            "id": g.id,
            "name": g.name,
            "branch": g.branch,
            "status": g.status,
            "engine": g.engine_tag,
            "ready": st["ready"],
            "required_installed": st["required_installed"],
            "required_total": st["required_total"],
            "missing_required": st["missing_required"],
        })
    if as_json:
        print(json.dumps({"app": "OpenGacha", "version": __version__, "games": rows}, indent=2))
        return 0
    print(f"OpenGacha v{__version__} — Registered Game Modules")
    for r in rows:
        flag = "READY" if r["ready"] else f"SETUP {r['required_installed']}/{r['required_total']}"
        print(f"  - {r['id']:8s}  {r['name']:22s}  [{flag}]  branch={r['branch']}  {r['engine']}")
    return 0


def _cmd_install_game(args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="opengacha install-game")
    p.add_argument("game_id", help="Game module ID (e.g. zzz)")
    p.add_argument("--component", default="", help="Install a single named component ID")
    p.add_argument("--all", action="store_true", help="Install required plus all optional components")
    p.add_argument("--uninstall", default="", help="Uninstall a single named component ID")
    ns = p.parse_args(args)

    if ns.uninstall:
        ok, msg = installer.uninstall_component(ns.game_id, ns.uninstall)
        print(msg, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1

    try:
        if ns.component:
            res = installer.install_component(
                ns.game_id,
                ns.component,
                log_cb=print,
            )
            print(f"Component {res['id']}: {res['status_text']}")
            return 0
        res = installer.install_required_components(ns.game_id, log_cb=print)
        if ns.all:
            reg = get_registry()
            game = reg.get(ns.game_id)
            if game is not None:
                for comp in game.components:
                    if not comp.required:
                        installer.install_component(ns.game_id, comp.id, registry=reg, log_cb=print)
            res = installer.inspect_game_install(ns.game_id, registry=reg)
        return 0 if res.get("ready") else 1
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-V", "--version"):
        print(f"OpenGacha {__version__}")
        return 0

    if not args or args[0] in ("gui", "launcher"):
        p = argparse.ArgumentParser(prog="opengacha gui")
        p.add_argument("--root", type=Path, default=cfg.GAME_ROOT, help="Game build root")
        p.add_argument("--game", default=None, help="Pre-selected game ID (e.g. zzz)")
        p.add_argument("--skip-launcher", action="store_true", help="Open game directly if required components are installed")
        ns = p.parse_args(args[1:] if args else [])
        from .launcher_gui import launch_opengacha_gui

        return launch_opengacha_gui(ns.root, game_id=ns.game, skip_launcher=ns.skip_launcher)

    if args[0] == "games":
        return _cmd_games("--json" in args[1:])

    if args[0] == "install-game":
        return _cmd_install_game(args[1:])

    # Transparent passthrough to Zenless Zone Zero CLI subcommands
    from openzenless import cli as zzz_cli

    return zzz_cli.main(args)


if __name__ == "__main__":
    raise SystemExit(main())
