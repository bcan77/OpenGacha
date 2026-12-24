"""Offline unit tests for HSR world-organized Stages & Maps indexing and filtering."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openhkrpg import exporters as hsr_exp, indexer as hsr_idx


class HsrMapOrganizationTests(unittest.TestCase):
    def test_technical_stage_and_level_paths_route_to_other(self):
        cases = [
            "assets/asbres/level/navmesh/pedestrian/navmesh_foo.asset",
            "assets/asbres/level/navmeshsurface/chap04_adv_a01_stagedata.asset",
            "assets/asbres/stages/scenelights/chap04_adv_a06_stagedata_header.asset",
            "assets/asbres/stages/bakedshadowmaps/chap02_maz_x401/key_shadow.bytes",
            "assets/asbres/stages/outputs/chapter04/grass/tile_01.asset",
            "assets/asbres/stages/outputs/chapter05/irradiancecache/probe_01.asset",
            "assets/asbres/stages/outputs/chapter00/enviroprofile/chap00_day.asset",
        ]
        for p in cases:
            with self.subTest(path=p):
                cat, _, _, meta = hsr_idx.classify_hsr_path_detailed(p)
                self.assertEqual(cat, "Other")
                self.assertIsNone(meta)

    def test_stage_props_route_to_props(self):
        cat, gkey, disp, meta = hsr_idx.classify_hsr_path_detailed(
            "assets/asbres/stages/activityprop/activityprop_dicebattle_board_01/board.prefab"
        )
        self.assertEqual(cat, "Props")
        self.assertIn("activityprop_dicebattle_board_01", gkey)
        self.assertTrue(disp.startswith("Activity • "))
        self.assertIsNone(meta)

        cat2, gkey2, disp2, meta2 = hsr_idx.classify_hsr_path_detailed(
            "assets/asbres/stages/originalrespos/interactiveprop/chapter04/chap04_lift_01/lift.prefab"
        )
        self.assertEqual(cat2, "Props")
        self.assertIn("interactiveprop/chapter04/chap04_lift_01", gkey2)
        self.assertIn("•", disp2)
        self.assertIsNone(meta2)

        cat3, _, _, _ = hsr_idx.classify_hsr_path_detailed(
            "assets/asbres/stages/originalrespos/cutsceneprop/chapter02/sword/sword.fbx"
        )
        self.assertEqual(cat3, "Props")

    def test_chapter_zones_and_cross_chapter_isolation(self):
        cases = [
            (
                "assets/asbres/stages/originalrespos/chapter00/_dependencies/model/chap00_closeview_maz_n101_room.fbx",
                "chapter00", "n101", "Base Zone (N101)", "zone", True,
            ),
            (
                "assets/asbres/stages/originalrespos/chapter00/prefab/chap00_prop_barcarriage_table.prefab",
                "chapter00", "barcarriage", "Astral Express — Parlor & Party Car", "hub", True,
            ),
            (
                "assets/asbres/stages/originalrespos/chapter01/_dependencies/model/chap01_grd_m201_01.fbx",
                "chapter01", "m201", "Backwater Pass (M201)", "zone", True,
            ),
            (
                "assets/asbres/stages/originalrespos/chapter02/_dependencies/model/chap02_bds_suigarden_brick.fbx",
                "chapter02", "suigarden", "Fyxestroll Garden", "zone", True,
            ),
            (
                "assets/asbres/stages/originalrespos/chapter03/_dependencies/model/chap03_maz_p302_operahouse.fbx",
                "chapter03", "p302", "Penacony Grand Theater (P302)", "zone", True,
            ),
            (
                "assets/asbres/stages/originalrespos/chapter04/_dependencies/model/chap04_pcg_otd_bd_a01_downtown.fbx",
                "chapter04", "a01", "Okhema — Eternal Holy City (A01)", "hub", True,
            ),
            (
                "assets/asbres/stages/originalrespos/chapter05/_dependencies/model/chap05_maz_b101_floor.fbx",
                "chapter05", "b101", "Planarcadia Zone B101", "zone", True,
            ),
            # Stray cross-chapter prop MUST NOT leak into another chapter's landmark
            (
                "assets/asbres/stages/originalrespos/chapter04/_dependencies/model/chap02_prop_suigarden_cloth_01.fbx",
                "chapter04", "_shared_kit", "Amphoreus — Shared Architecture Kit", "kit", False,
            ),
            # Tech & Test chapter is non-curated
            (
                "assets/asbres/stages/originalrespos/chapterta/_dependencies/model/chapta_test_cube.fbx",
                "chapterta", "_shared_kit", "Tech & Test Stage Assets", "test", False,
            ),
        ]
        for path, wid, zid, disp, kind, curated in cases:
            with self.subTest(path=path):
                cat, gkey, got_disp, meta = hsr_idx.classify_hsr_path_detailed(path)
                self.assertEqual(cat, "Stages")
                self.assertEqual(gkey, f"assets/asbres/stages/{wid}/{zid}")
                self.assertEqual(got_disp, disp)
                self.assertIsInstance(meta, dict)
                self.assertEqual(meta["world_id"], wid)
                self.assertEqual(meta["zone_id"], zid)
                self.assertEqual(meta["map_kind"], kind)
                self.assertEqual(meta["curated"], curated)
                self.assertEqual(meta["filter"], "" if zid == "_shared_kit" else zid)
                # Backward-compatible 3-tuple helper
                self.assertEqual(hsr_idx.classify_and_group_hsr_path(path), (cat, gkey, got_disp))

    def test_aggregate_schema_version_demotion_and_sorting(self):
        rows = [
            # Chapter 01 zone (mesh present)
            {"k": "ab", "blk": "b1.block", "cab": "c1", "type": "Mesh", "key": "assets/asbres/stages/originalrespos/chapter01/_dependencies/model/chap01_grd_m201_01.fbx"},
            # Chapter 00 zone N101 (mesh present)
            {"k": "ab", "blk": "b2.block", "cab": "c2", "type": "Mesh", "key": "assets/asbres/stages/originalrespos/chapter00/_dependencies/model/chap00_maz_n101_01.fbx"},
            # Chapter 00 zone N2 (mesh present — natural sort before N101)
            {"k": "ab", "blk": "b2.block", "cab": "c2b", "type": "Mesh", "key": "assets/asbres/stages/originalrespos/chapter00/_dependencies/model/chap00_maz_n2_01.fbx"},
            # Chapter 00 hub (sorts before zones in chapter 00)
            {"k": "ab", "blk": "b3.block", "cab": "c3", "type": "Mesh", "key": "assets/asbres/stages/originalrespos/chapter00/_dependencies/model/chap00_adv_station_01.fbx"},
            # Chapter 00 zone with NO mesh (must demote to Other)
            {"k": "ab", "blk": "b4.block", "cab": "c4", "type": "GameObject", "key": "assets/asbres/stages/originalrespos/chapter00/prefab/chap00_maz_n999_empty.prefab"},
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jsonl = root / "index.jsonl"
            out_map = root / "map.json"
            jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            doc = hsr_idx._aggregate_jsonl_to_map(jsonl, root, root, out_map, blocks_indexed=4)
            self.assertEqual(doc["schema_version"], hsr_idx.HSR_MAP_SCHEMA_VERSION)
            stages = [e for e in doc["entries"] if e["category"] == "Stages"]
            self.assertEqual(
                [e["zone_id"] for e in stages],
                ["station", "n2", "n101", "m201"],
            )
            others = [e for e in doc["entries"] if e["category"] == "Other"]
            self.assertEqual(len(others), 1)
            self.assertTrue(others[0]["display"].startswith("Stage Data • "))
            self.assertNotIn("world_id", others[0])

    def test_find_prefab_filter_prefers_explicit_stage_filter(self):
        entry = {
            "category": "Stages",
            "key": "assets/asbres/stages/chapter00/n101",
            "display": "Base Zone (N101)",
            "filter": "n101",
        }
        self.assertEqual(hsr_exp.find_prefab_filter_for_entry(entry), "n101")

    def test_schema_v3_weapons_grouped_ui_packs_and_portrait_icon_blocks(self):
        from openhkrpg import icons as hsr_icons

        cat, gkey, disp, _ = hsr_idx.classify_hsr_path_detailed(
            "Assets/AsbRes/SpriteOutput/LightConeMaxFigures/23001.png"
        )
        self.assertEqual((cat, gkey, disp), ("Weapons", "assets/asbres/spriteoutput/lightconemaxfigures", "Light Cone Full Artwork"))
        cat_r, gkey_r, disp_r, _ = hsr_idx.classify_hsr_path_detailed(
            "Assets/AsbRes/SpriteOutput/RelicFigures/101.png"
        )
        self.assertEqual((cat_r, gkey_r, disp_r), ("Weapons", "assets/asbres/spriteoutput/relicfigures", "Relics & Planar Ornaments"))
        cat_u, gkey_u, disp_u, _ = hsr_idx.classify_hsr_path_detailed(
            "Assets/AsbRes/SpriteOutput/AvatarIconTeam/1308.png"
        )
        self.assertEqual((cat_u, gkey_u, disp_u), ("UI", "assets/asbres/spriteoutput/avatariconteam", "Character Team Portraits"))
        cat_p, gkey_p, disp_p, _ = hsr_idx.classify_hsr_path_detailed(
            "Assets/AsbRes/UI/Abyss/AbyssMainPage.prefab"
        )
        self.assertEqual((cat_p, gkey_p, disp_p), ("UI", "assets/asbres/ui/abyss", "UI Prefabs • Abyss"))

        rows = [
            {"k": "ab", "blk": "ic1.block", "cab": "c1", "type": "Sprite", "key": "assets/asbres/spriteoutput/avatariconteam/1308.png"},
            {"k": "ab", "blk": "ic2.block", "cab": "c2", "type": "Sprite", "key": "assets/asbres/spriteoutput/avatariconteam/avatarpre/acheron.png"},
            {"k": "ab", "blk": "lc.block", "cab": "c3", "type": "Sprite", "key": "assets/asbres/spriteoutput/lightconemediumicon/23024.png"},
            {"k": "ab", "blk": "ui.block", "cab": "c4", "type": "Sprite", "key": "assets/asbres/spriteoutput/ui/foo.png"},
            {"k": "ab", "blk": "ui.block", "cab": "c5", "type": "Sprite", "key": "assets/asbres/spriteoutput/ui/bar.png"},
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jl = root / "index.jsonl"
            out_m = root / "map.json"
            jl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            doc = hsr_idx._aggregate_jsonl_to_map(jl, root, root, out_m, blocks_indexed=5)
            self.assertEqual(doc["schema_version"], 3)
            self.assertEqual(doc["portrait_icon_blocks"], {"1308": "ic1.block", "acheron": "ic2.block"})
            self.assertEqual(doc["category_counts"].get("Weapons"), 1)
            # Two raw sprites under spriteoutput/ui MUST collapse into ONE pack
            ui_packs = [e for e in doc["entries"] if e["category"] == "UI" and e["key"] == "assets/asbres/spriteoutput/ui"]
            self.assertEqual(len(ui_packs), 1)
            self.assertEqual(ui_packs[0]["count"], 2)

            hsr_icons.invalidate_icon_index_cache()
            from unittest import mock

            with mock.patch.object(hsr_idx, "load_hsr_asset_map", return_value=doc):
                self.assertEqual(hsr_icons._get_icon_block_map(), {"1308": "ic1.block", "acheron": "ic2.block"})
            hsr_icons.invalidate_icon_index_cache()


if __name__ == "__main__":
    unittest.main()
