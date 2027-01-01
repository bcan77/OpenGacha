"""Tests for Arknights: Endfield module registration, installer gating, and offscreen Qt Studio UI."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opengacha import installer
from opengacha.registry import GameRegistry
from openzenless import config as cfg


class EndfieldModuleTests(unittest.TestCase):
    def test_registry_includes_endfield_with_required_rust_engine(self):
        reg = GameRegistry(discover_external=False)
        ef = reg.get("endfield")
        self.assertIsNotNone(ef)
        self.assertEqual(ef.name, "Arknights: Endfield")
        self.assertEqual(ef.module_package, "openendfield")
        self.assertEqual(ef.status, "available")
        req_ids = {c.id for c in ef.components if c.required}
        self.assertEqual(req_ids, {"opengacha_rs"})
        self.assertTrue((cfg.APP_DIR / "assets" / "games" / "endfield_icon.png").is_file())
        self.assertEqual(ef.logo_path, "assets/games/endfield_logo.png")
        self.assertTrue((cfg.APP_DIR / "assets" / "games" / "endfield_logo.png").is_file())
        self.assertTrue((cfg.APP_DIR / "assets" / "games" / "endfield_logo_B.png").is_file())

    def test_installer_gates_and_unlocks_endfield(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            games_dir = base / "games"
            tools_dir = base / "tools"
            cache_dir = base / "cache"
            fake_rs = base / ("opengacha-rs.exe" if cfg.is_windows() else "opengacha-rs")
            fake_rs.write_bytes(b"#!/bin/sh\necho opengacha-rs 2.6.1\n")
            if not cfg.is_windows():
                fake_rs.chmod(0o755)

            reg = GameRegistry(discover_external=False)
            with (
                mock.patch.object(cfg, "GAMES_DIR", games_dir),
                mock.patch.object(cfg, "TOOLS_DIR", tools_dir),
                mock.patch.object(cfg, "CACHE_DIR", cache_dir),
                mock.patch.object(installer, "_find_bundled_rust_source", return_value=fake_rs),
                mock.patch.object(installer, "_verify_rust_binary", return_value=True),
            ):
                before = installer.inspect_game_install("endfield", registry=reg)
                self.assertFalse(before["ready"])
                self.assertEqual(set(before["missing_required"]), {"opengacha_rs"})

                after = installer.install_required_components("endfield", registry=reg)
                self.assertTrue(after["ready"])
                self.assertEqual(after["missing_required"], [])

    def test_v2_catalog_categories_folders_filters_and_inspector(self):
        import json
        from openendfield import gui as ef_gui

        v2_doc = {
            "schema": "endfield_catalog_v2",
            "game_root": "/fake/endfield",
            "manifest_version": "test",
            "bundle_count": 12,
            "asset_path_count": 12,
            "dep_edges": 0,
            "category_counts": {},
            "entries": [
                {
                    "id": "chr_0004_pelica", "name": "Perlica", "category": "characters",
                    "rarity": 5, "element": "Electric", "element_color": "#FFC000",
                    "profession": "Caster", "weapon_type": "Arts Unit",
                    "sub_category": "wpn_funnel_0002", "department": "ENDFIELD INDUSTRIES",
                    "bundles": ["main/pelica.ab"], "anim_bundles": ["main/pelica_ac.ab"],
                    "icon_bundle": "main/icons.ab", "icon_name": "chr_0004_pelica",
                    "asset_count": 3, "size_bytes": 4096, "has_mesh": True, "present": True,
                    "sample_paths": ["assets/chr_0004_pelica_postmodel.prefab"],
                },
                {
                    "id": "eny_0007_mimicw", "name": "Mimic Boss", "category": "monsters",
                    "sub_category": "boss", "region": "Boss",
                    "bundles": ["main/boss.ab"], "anim_bundles": ["main/boss_ac.ab"],
                    "asset_count": 2, "size_bytes": 2048, "has_mesh": True, "present": True,
                },
                {
                    "id": "npc_0001_guide", "name": "Guide NPC", "category": "npcs",
                    "sub_category": "story", "region": "Story & Named NPCs",
                    "bundles": ["main/npc.ab"], "asset_count": 1, "size_bytes": 1024, "has_mesh": True, "present": True,
                },
                {
                    "id": "wpn_claym_0003", "name": "Industry 0.1", "category": "weapons",
                    "rarity": 4, "weapon_type": "Great Sword", "sub_category": "great_sword",
                    "bundles": ["main/wpn.ab"], "asset_count": 1, "size_bytes": 1024, "has_mesh": True, "present": True,
                },
                {
                    "id": "battle_cannon_1", "name": "Grenade Tower", "category": "factory",
                    "sub_category": "battle_machine", "region": "Combat Towers & Turrets",
                    "bundles": ["main/cannon.ab"], "icon_bundle": "main/fac_icon.ab",
                    "icon_name": "icon_port_battle_cannon_1", "asset_count": 2, "size_bytes": 2048,
                    "has_mesh": True, "present": True,
                },
                {
                    "id": "int_system_spaceship_01", "name": "Spaceship Console", "category": "interactives",
                    "sub_category": "spaceship", "region": "OMV Dijiang & Spaceship",
                    "bundles": ["main/ship.ab"], "asset_count": 1, "size_bytes": 512, "has_mesh": True, "present": True,
                },
                {
                    "id": "deco:cup_01", "name": "Cup 01", "category": "props",
                    "sub_category": "deco", "region": "Operator Deco Items",
                    "bundles": ["main/cup.ab"], "asset_count": 1, "size_bytes": 256, "has_mesh": True, "present": True,
                },
                {
                    "id": "map01/lv006", "name": "Valley IV — Lv006", "category": "maps",
                    "sub_category": "zone", "region": "Valley IV",
                    "bundles": ["main/map01.ab"], "asset_count": 10, "size_bytes": 8192, "has_mesh": True, "present": True,
                },
                {
                    "id": "map02/terrain", "name": "Wuling — Terrain", "category": "maps",
                    "sub_category": "terrain_kit", "region": "Wuling",
                    "bundles": ["main/terrain.ab"], "asset_count": 5, "size_bytes": 4096, "has_mesh": True, "present": True,
                },
                {
                    "id": "prefab:fx_fire", "name": "Fx Fire", "category": "vfx",
                    "sub_category": "prefab", "region": "Effect Prefabs",
                    "bundles": ["main/fx.ab"], "asset_count": 1, "size_bytes": 512, "has_mesh": False, "present": True,
                },
                {
                    "id": "sprites:charicon", "name": "Charicon", "category": "media2d",
                    "sub_category": "portrait", "region": "Portraits & Operator Art",
                    "bundles": ["main/icons.ab"], "asset_count": 4, "size_bytes": 2048, "has_mesh": False, "present": True,
                },
                {
                    "id": "default_english_stream_0.pck", "name": "Default English Stream 0", "category": "audio",
                    "sub_category": "voice", "region": "Voice Packs",
                    "pck_path": "default_english_stream_0.pck", "asset_count": 1, "size_bytes": 4096,
                    "has_mesh": False, "present": True,
                },
                {
                    "id": "levelseq:seq01", "name": "Seq01", "category": "story",
                    "sub_category": "levelseq", "region": "Level Sequences",
                    "bundles": ["main/seq.ab"], "asset_count": 1, "size_bytes": 512, "has_mesh": False, "present": True,
                },
                {
                    "id": "factorybuildingtable", "name": "Factorybuildingtable", "category": "tables",
                    "sub_category": "factory", "region": "AIC Factory & Recipes",
                    "table_name": "FactoryBuildingTable", "asset_count": 1, "size_bytes": 1024,
                    "has_mesh": False, "present": True,
                },
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            cat_path = Path(td) / "endfield_catalog.json"
            cat_path.write_text(json.dumps(v2_doc), encoding="utf-8")
            with mock.patch.object(ef_gui, "ENDFIELD_CATALOG_PATH", cat_path):
                backend = ef_gui.make_endfield_backend(initial_root=Path(td))
                cat_keys = [k for k, _ in backend.get_category_entries() if k is not None]
                self.assertEqual(
                    cat_keys,
                    [
                        "characters", "monsters", "npcs", "weapons",
                        "factory", "interactives", "props",
                        "maps", "vfx", "media2d", "audio", "story", "tables",
                    ],
                )
                chars, c_filters = backend.load_category_items("characters")
                self.assertEqual(len(chars), 1)
                self.assertIn("el:electric", chars[0]["sub_kinds"])
                self.assertIn("prof:caster", chars[0]["sub_kinds"])
                self.assertIn(("Electric", "el:electric"), c_filters)
                vis = backend.resolve_item_visual(chars[0], None)
                self.assertEqual(vis["element"], "Electric")
                self.assertEqual(vis["element_color"], "#FFC000")
                self.assertEqual(vis["specialty"], "Caster")
                self.assertEqual(vis["rank"], "5★")
                leaf_desc = backend.describe_selected_item(chars[0], None)
                self.assertTrue(leaf_desc["can_export"])
                self.assertTrue(leaf_desc["can_3d"])
                self.assertTrue(leaf_desc["can_secondary"])

                for folder_cat in ("factory", "interactives", "props", "maps", "media2d", "story", "tables"):
                    rows, _ = backend.load_category_items(folder_cat)
                    self.assertTrue(rows and rows[0].get("is_folder"), f"{folder_cat} should return folder rows")
                    f_desc = backend.describe_selected_item(rows[0], None)
                    self.assertFalse(f_desc["can_export"])
                    self.assertFalse(f_desc["can_3d"])

                map_folders, map_filters = backend.load_category_items("maps")
                self.assertIn(("Curated Maps (default)", "curated"), map_filters)
                curated_flags = {c["id"]: c["curated"] for f in map_folders for c in f["children"]}
                self.assertTrue(curated_flags["map01/lv006"])
                self.assertFalse(curated_flags["map02/terrain"])

    @unittest.skipUnless(importlib.util.find_spec("PySide6") is not None, "PySide6 not installed")
    def test_offscreen_qt_launcher_and_endfield_studio(self):
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["OPENZENLESS_TELEMETRY_NO_SEND"] = "1"
        script = r"""
import sys, tempfile
from pathlib import Path
from PySide6.QtWidgets import QApplication
from openzenless import config as cfg
from opengacha import theme
from opengacha.launcher_gui import build_launcher_window_class
from opengacha.registry import GameRegistry
from openendfield.gui import build_endfield_window

with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    cfg.GAMES_DIR = base / "games"
    cfg.TOOLS_DIR = base / "tools"
    cfg.CACHE_DIR = base / "cache"
    cfg.CONFIG_DIR = base / "config"
    cfg.CONFIG_FILE = cfg.CONFIG_DIR / "config.json"

    app = QApplication(sys.argv)
    theme.configure_low_ram_qt(app)
    app.setStyleSheet(theme.ENDFIELD_QSS)

    reg = GameRegistry(discover_external=False)
    lwin = build_launcher_window_class()(registry=reg)
    lwin.show()
    app.processEvents()
    assert "endfield" in lwin._game_cards, "Launcher must include Endfield card"
    assert not lwin._game_cards["endfield"].icon_lbl.pixmap().isNull()
    lwin.close()

    ef_win = build_endfield_window()
    ef_win.show()
    app.processEvents()
    assert "Endfield" in ef_win.windowTitle()
    ef_win.close()
print("ENDFIELD_OFFSCREEN_OK")
"""
        proc = subprocess.run([sys.executable, "-c", script], env=env, text=True, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("ENDFIELD_OFFSCREEN_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
