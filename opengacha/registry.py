"""Extensible multi-game module registry for OpenGacha MainLauncher."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from openzenless import config as cfg


@dataclass(frozen=True)
class ComponentSpec:
    """Single downloadable/installable component belonging to a game module."""

    id: str
    name: str
    description: str
    required: bool
    category: str  # "module" | "engine" | "tool"
    size_hint: str
    install_kind: str
    game_id: str


@dataclass(frozen=True)
class GameDescriptor:
    """Registered OpenGacha game module metadata."""

    id: str
    name: str
    short_code: str
    subtitle: str
    engine_tag: str
    branch: str
    status: str  # "available" | "coming_soon"
    accent_color: str
    module_package: str
    repo_archive_url: str
    components: tuple[ComponentSpec, ...] = field(default_factory=tuple)
    icon_path: str = ""
    logo_path: str = ""
    hyp_biz: str = ""


def _zzz_default_descriptor() -> GameDescriptor:
    comps = (
        ComponentSpec(
            id="zzz_module",
            name="ZZZ Explorer Module & OZ v5 Index",
            description="Optional curated ZZZ UI explorer, OZ v5 index snapshot & toon shader presets.",
            required=False,
            category="module",
            size_hint="~18 MB",
            install_kind="game_module",
            game_id="zzz",
        ),
        ComponentSpec(
            id="opengacha_rs",
            name="OpenGacha Native Engine (opengacha-rs)",
            description="Shared native multi-game Rust engine (UnityFS, mhy1, Asb, Endfield VFS/ChaCha20, ACL, WEM, GLB) required by game modules.",
            required=True,
            category="engine",
            size_hint="~5 MB",
            install_kind="rust_engine",
            game_id="zzz",
        ),
        ComponentSpec(
            id="extractor_legacy",
            name="Legacy AnimeStudio.CLI + Runtime",
            description="Optional .NET 9 (plus portable Wine on Linux) fallback for FBX rigs & raw shader exports.",
            required=False,
            category="tool",
            size_hint="~180 MB",
            install_kind="tool_extractor",
            game_id="zzz",
        ),
        ComponentSpec(
            id="vgmstream",
            name="vgmstream-cli Audio Fallback",
            description="Optional Wwise .wem decoder fallback for edge-case soundbank codecs.",
            required=False,
            category="tool",
            size_hint="~4 MB",
            install_kind="tool_vgmstream",
            game_id="zzz",
        ),
        ComponentSpec(
            id="blender",
            name="Blender 4.2 LTS Portable",
            description="Optional headless FBX-to-GLB/rigged .blend conversion with ZZZ Toon Shader setup.",
            required=False,
            category="tool",
            size_hint="~310 MB",
            install_kind="tool_blender",
            game_id="zzz",
        ),
        ComponentSpec(
            id="adb",
            name="Android Platform-Tools (ADB)",
            description="Optional USB/Wi-Fi importer for pulling game files directly from Android devices.",
            required=False,
            category="tool",
            size_hint="~12 MB",
            install_kind="tool_adb",
            game_id="zzz",
        ),
    )
    return GameDescriptor(
        id="zzz",
        name="Zenless Zone Zero",
        short_code="ZZZ // NAP",
        subtitle="Agents, Bangboo, Enemies, Maps, Wwise Audio, TextMap & Native 3D Studio",
        engine_tag="UNITY // MHY1 // WWISE",
        branch="ZenlessZoneZero",
        status="available",
        accent_color="#f5d800",
        module_package="openzenless",
        repo_archive_url=f"https://github.com/{cfg.GITHUB_REPO}/archive/refs/heads/ZenlessZoneZero.zip",
        components=comps,
        icon_path="assets/games/zzz_icon.png",
        logo_path="assets/games/zzz_logo.png",
        hyp_biz="nap_global",
    )


def _hsr_default_descriptor() -> GameDescriptor:
    comps = (
        ComponentSpec(
            id="hsr_module",
            name="Honkai: Star Rail Explorer Module",
            description="Optional HSR container browser, asset classifier & native export UI (included locally).",
            required=False,
            category="module",
            size_hint="~1 MB",
            install_kind="game_module",
            game_id="hsr",
        ),
        ComponentSpec(
            id="opengacha_rs",
            name="OpenGacha Native Engine (opengacha-rs)",
            description="Shared native multi-game Rust engine (UnityFS, mhy1, Asb, Endfield VFS/ChaCha20, ACL, WEM, GLB) required by game modules.",
            required=True,
            category="engine",
            size_hint="~5 MB",
            install_kind="rust_engine",
            game_id="hsr",
        ),
    )
    return GameDescriptor(
        id="hsr",
        name="Honkai: Star Rail",
        short_code="HSR // HKRPG",
        subtitle="Characters, Light Cones, Monsters, NPCs, Stages, Wwise Audio & UnityFS Studio",
        engine_tag="UNITY // ASB // WWISE",
        branch="HonkaiStarRail",
        status="available",
        accent_color="#38bdf8",
        module_package="openhkrpg",
        repo_archive_url=f"https://github.com/{cfg.GITHUB_REPO}/archive/refs/heads/HonkaiStarRail.zip",
        components=comps,
        icon_path="assets/games/hsr_icon.png",
        logo_path="assets/games/hsr_logo.png",
        hyp_biz="hkrpg_global",
    )


def _endfield_default_descriptor() -> GameDescriptor:
    comps = (
        ComponentSpec(
            id="endfield_module",
            name="Arknights: Endfield Explorer Module",
            description="Thin Endfield UI adapter delegating all VFS, catalog, audio, table, and GLB work to opengacha-rs.",
            required=False,
            category="module",
            size_hint="<1 MB",
            install_kind="game_module",
            game_id="endfield",
        ),
        ComponentSpec(
            id="opengacha_rs",
            name="OpenGacha Native Engine (opengacha-rs)",
            description="Shared native multi-game Rust engine (UnityFS, mhy1, Asb, Endfield VFS/ChaCha20, ACL, WEM, GLB) required by game modules.",
            required=True,
            category="engine",
            size_hint="~5 MB",
            install_kind="rust_engine",
            game_id="endfield",
        ),
    )
    return GameDescriptor(
        id="endfield",
        name="Arknights: Endfield",
        short_code="AK // ENDFIELD",
        subtitle="Operators, Weapons, Enemies, Factory, Maps, Wwise Audio & Pure-Rust VFS Studio",
        engine_tag="UNITY // VFS // WWISE // RUST",
        branch="ArknightsEndfield",
        status="available",
        accent_color="#f5d800",
        module_package="openendfield",
        repo_archive_url=f"https://github.com/{cfg.GITHUB_REPO}/archive/refs/heads/ArknightsEndfield.zip",
        components=comps,
        icon_path="assets/games/endfield_icon.png",
        logo_path="assets/games/endfield_logo.png",
    )


def game_install_dir(game_id: str) -> Path:
    """Return the per-game module directory under `DATA_DIR/games/<game_id>`."""
    clean = str(game_id or "").strip().lower()
    return cfg.GAMES_DIR / clean


def game_manifest_path(game_id: str) -> Path:
    return game_install_dir(game_id) / "manifest.json"


def load_game_manifest(game_id: str) -> dict:
    """Load persisted installation state manifest for a game module."""
    mp = game_manifest_path(game_id)
    try:
        if mp.is_file():
            doc = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                return doc
    except Exception:
        pass
    return {"game_id": str(game_id).strip().lower(), "components": {}}


def save_game_manifest(game_id: str, data: dict) -> Path:
    """Atomically write installation state manifest for a game module."""
    mp = game_manifest_path(game_id)
    mp.parent.mkdir(parents=True, exist_ok=True)
    tmp = mp.with_name(f".{mp.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, mp)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return mp


class GameRegistry:
    """Registry holding built-in and dynamically discovered OpenGacha game modules."""

    def __init__(self, *, discover_external: bool = True):
        self._games: dict[str, GameDescriptor] = {}
        self.register_game(_zzz_default_descriptor())
        self.register_game(_hsr_default_descriptor())
        self.register_game(_endfield_default_descriptor())
        if discover_external:
            self.discover_installed_modules()

    def register_game(self, desc: GameDescriptor) -> None:
        self._games[desc.id.lower()] = desc

    def get(self, game_id: str) -> GameDescriptor | None:
        return self._games.get(str(game_id or "").strip().lower())

    def list_games(self) -> list[GameDescriptor]:
        return list(self._games.values())

    def list_available_games(self) -> list[GameDescriptor]:
        return [g for g in self._games.values() if g.status == "available"]

    def discover_installed_modules(self) -> int:
        """Scan `cfg.GAMES_DIR/*/game_module.json` for external game branches."""
        if not cfg.GAMES_DIR.is_dir():
            return 0
        loaded = 0
        for child in sorted(cfg.GAMES_DIR.iterdir()):
            if not child.is_dir():
                continue
            mf = child / "game_module.json"
            if not mf.is_file():
                continue
            try:
                doc = json.loads(mf.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            gid = str(doc.get("id") or "").strip().lower()
            if not gid or gid in self._games:
                continue
            comps_raw = doc.get("components") or []
            comps = tuple(
                ComponentSpec(
                    id=str(c.get("id") or ""),
                    name=str(c.get("name") or c.get("id") or "Component"),
                    description=str(c.get("description") or ""),
                    required=bool(c.get("required", False)),
                    category=str(c.get("category") or "module"),
                    size_hint=str(c.get("size_hint") or ""),
                    install_kind=str(c.get("install_kind") or "game_module"),
                    game_id=gid,
                )
                for c in comps_raw
                if isinstance(c, dict) and c.get("id")
            )
            self.register_game(
                GameDescriptor(
                    id=gid,
                    name=str(doc.get("name") or gid),
                    short_code=str(doc.get("short_code") or gid.upper()),
                    subtitle=str(doc.get("subtitle") or ""),
                    engine_tag=str(doc.get("engine_tag") or "UNITY"),
                    branch=str(doc.get("branch") or gid),
                    status=str(doc.get("status") or "available"),
                    accent_color=str(doc.get("accent_color") or "#f5d800"),
                    module_package=str(doc.get("python_package") or gid),
                    repo_archive_url=str(doc.get("repo_archive_url") or ""),
                    components=comps,
                    icon_path=str(doc.get("icon_path") or ""),
                    logo_path=str(doc.get("logo_path") or ""),
                    hyp_biz=str(doc.get("hyp_biz") or ""),
                )
            )
            loaded += 1
        return loaded


_DEFAULT_REGISTRY: GameRegistry | None = None


def get_registry() -> GameRegistry:
    """Return the process-wide default `GameRegistry`."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = GameRegistry()
    return _DEFAULT_REGISTRY
