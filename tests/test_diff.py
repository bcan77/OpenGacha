"""Pure-stdlib unit tests for `openzenless.diff`, `cli diff`, and persisted Favorites."""
from __future__ import annotations

import contextlib
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path

from openzenless import cli, config as cfg, diff


def _build_res_dat(
    bundle_stride: int,
    *,
    assets: list[tuple[int, int]],
    bundles: list[tuple[int, int, int, int, int, int]],
    blocks: list[int],
    children: list[int] | None = None,
) -> bytes:
    """Build a minimal synthetic `Res.dat` payload with 36B (3.4+) or 44B (<=3.3) bundle records."""
    buf = bytearray()
    name = b"Res"
    buf.extend(struct.pack("<I", len(name)) + name)
    while len(buf) % 4:
        buf.append(0)

    buf.extend(struct.pack("<i", len(assets)))
    for b_idx, ph in assets:
        buf.extend(struct.pack("<IQ", b_idx, ph))

    buf.extend(struct.pack("<i", len(bundles)))
    for bi, bhname, bhash, off, cs, ce in bundles:
        if bundle_stride == 36:
            buf.extend(struct.pack("<IQQIIII", bi, bhname, bhash, off, cs, ce, 123))
        elif bundle_stride == 44:
            buf.extend(struct.pack("<IQQIIIIII", bi, bhname, bhash, off, cs, ce, 1, 2, 123))
        else:
            raise ValueError(f"Unsupported stride: {bundle_stride}")

    buf.extend(struct.pack("<i", len(blocks)))
    for bh in blocks:
        buf.extend(struct.pack("<QB", bh, 0))
    while len(buf) % 4:
        buf.append(0)

    kids = list(children or ())
    buf.extend(struct.pack("<i", len(kids)))
    for ch in kids:
        buf.extend(struct.pack("<I", ch))
    return bytes(buf)


class DiffAndFavoritesTests(unittest.TestCase):
    def test_diff_res_dat_cross_platform_and_same_platform(self):
        old_raw = _build_res_dat(
            44,
            assets=[(0, 1111), (1, 2222)],
            bundles=[(0, 1001, 0xAA, 0, 0, 0), (1, 1002, 0xBB, 4096, 0, 0)],
            blocks=[9001, 9002],
        )
        new_cross = _build_res_dat(
            36,
            assets=[(0, 1111), (1, 3333)],
            bundles=[(0, 1001, 0xAA, 0, 0, 0), (1, 5005, 0xCC, 4096, 0, 0)],
            blocks=[8001, 8003],
        )
        rep = diff.diff_res_dat_bytes(old_raw, new_cross)
        self.assertEqual(rep["old_stats"]["bundle_stride"], 44)
        self.assertEqual(rep["new_stats"]["bundle_stride"], 36)
        self.assertEqual(rep["shared_blocks_count"], 0)
        self.assertEqual(rep["added_blocks"], ["8001.blk", "8003.blk"])
        self.assertEqual(rep["removed_blocks"], ["9001.blk", "9002.blk"])
        self.assertEqual(rep["added_asset_hashes"], {3333})
        self.assertEqual(rep["removed_asset_hashes_count"], 1)
        self.assertEqual(rep["added_bundle_hashes"], {5005})
        self.assertEqual(rep["removed_bundle_hashes_count"], 1)

        with tempfile.TemporaryDirectory() as td:
            old_p = Path(td) / "old.dat"
            new_p = Path(td) / "new.dat"
            new_same = _build_res_dat(
                44,
                assets=[(0, 1111), (1, 3333)],
                bundles=[(0, 1001, 0xAA, 0, 0, 0), (1, 5005, 0xCC, 4096, 0, 0)],
                blocks=[9001, 9009],
            )
            old_p.write_bytes(old_raw)
            new_p.write_bytes(new_same)
            frep = diff.diff_res_dat_files(old_p, new_p)
            self.assertEqual(frep["shared_blocks_count"], 1)
            self.assertEqual(frep["added_blocks"], ["9009.blk"])

    def test_map_blocks_to_catalog_assets_hash_and_blk_modes(self):
        char_index = {
            "Avatar_Existing": {"prefab_blk": "100.blk", "prefab_key": 1111, "bundle_hashes": [1001]},
            "Avatar_New": {"prefab_blk": "8001.blk", "prefab_key": 3333, "bundle_hashes": [1001]},
        }
        entities_index = {
            "monsters": {"Monster_New": {"prefab_blk": "8001.blk", "bundle_hashes": [5005]}},
            "npcs": {},
            "weapons": {"Weapon_Old": {"prefab_blk": "8001.blk", "prefab_key": 1111}},
            "props": {"Prop_New": {"prefab_blk": "8003.blk", "bundle_hashes": [5005]}},
        }
        map_index = {
            "MainCity": {"streaming": {"manifest_blk": "100.blk", "hashes": [1111]}},
            "NewArena": {"streaming": {"manifest_blk": "8003.blk", "hashes": [3333]}},
        }
        media_index = {
            "spine": {"HeroSpine": {"name": "Hero Spine", "blocks": ["9009.blk"]}},
            "ui_sprites": {"NewIcons": {"label": "New Icons", "blocks": ["9009.blk"]}},
        }

        # Cross-platform hash mode (`shared_blocks_count == 0`): stale hashes are ignored cleanly.
        mapped_cross = diff.map_blocks_to_catalog_assets(
            ["8001.blk", "8003.blk"],
            added_asset_hashes={3333},
            added_bundle_hashes={5005},
            shared_blocks_count=0,
            char_index=char_index,
            entities_index=entities_index,
            map_index=map_index,
            media_index=media_index,
        )
        self.assertEqual([r["id"] for r in mapped_cross["characters"]], ["Avatar_New"])
        self.assertEqual([r["id"] for r in mapped_cross["monsters"]], ["Monster_New"])
        self.assertEqual([r["id"] for r in mapped_cross["props"]], ["Prop_New"])
        self.assertEqual(mapped_cross["weapons"], [])
        self.assertEqual([r["id"] for r in mapped_cross["maps"]], ["NewArena"])
        self.assertEqual(mapped_cross["spine"], [])

        # Same-platform blk mode (`shared_blocks_count > 0`): matches spine/ui_sprites and reports unmapped .blk
        mapped_blk = diff.map_blocks_to_catalog_assets(
            ["9009.blk", "9999.blk"],
            char_index={},
            entities_index={},
            map_index={},
            media_index=media_index,
        )
        self.assertEqual([r["id"] for r in mapped_blk["spine"]], ["HeroSpine"])
        self.assertEqual([r["id"] for r in mapped_blk["ui_sprites"]], ["NewIcons"])
        self.assertEqual(mapped_blk["unmapped_blocks"], ["9999.blk"])

    def test_discover_cached_res_dats_and_cli_diff_command(self):
        old_raw = _build_res_dat(44, assets=[(0, 1111)], bundles=[(0, 1001, 0xAA, 0, 0, 0)], blocks=[9001])
        new_raw = _build_res_dat(36, assets=[(0, 2222)], bundles=[(0, 1002, 0xBB, 0, 0, 0)], blocks=[8002])

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            man_dir = td_path / "cache" / "cdn_manifests"
            man_dir.mkdir(parents=True)
            big_old = man_dir / "old_33.dat"
            big_new = man_dir / "new_34.dat"
            big_old.write_bytes(b"\x00" * 1_050_000)
            big_new.write_bytes(b"\x00" * 1_050_000)
            os.utime(big_old, (1000, 1000))
            os.utime(big_new, (2000, 2000))
            (man_dir / "too_small.dat").write_bytes(b"\x00" * 100)

            old_cache = cfg.CACHE_DIR
            try:
                cfg.CACHE_DIR = td_path / "cache"
                found = diff.discover_cached_res_dats()
                self.assertEqual([p.name for p in found], ["new_34.dat", "old_33.dat"])
            finally:
                cfg.CACHE_DIR = old_cache

            p_old = td_path / "old.dat"
            p_new = td_path / "new.dat"
            p_old.write_bytes(old_raw)
            p_new.write_bytes(new_raw)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["diff", "--old", str(p_old), "--new", str(p_new), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["diff"]["added_blocks"], ["8002.blk"])
            self.assertEqual(payload["diff"]["added_asset_hashes_count"], 1)

            txt_buf = io.StringIO()
            with contextlib.redirect_stdout(txt_buf):
                rc2 = cli.main(["diff", "--old", str(p_old), "--new", str(p_new), "--limit", "5"])
            self.assertEqual(rc2, 0)
            self.assertIn("Delta", txt_buf.getvalue())

    def test_favorites_persistence_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            old_cfg_file = cfg.CONFIG_FILE
            try:
                cfg.CONFIG_FILE = Path(td) / "user_config.json"
                self.assertEqual(cfg.favorite_key("characters", "Avatar_Ellen"), "characters:Avatar_Ellen")
                self.assertEqual(cfg.get_favorites(), set())
                self.assertFalse(cfg.is_favorite("characters", "Avatar_Ellen"))

                self.assertTrue(cfg.toggle_favorite("characters", "Avatar_Ellen"))
                self.assertTrue(cfg.is_favorite("characters", "Avatar_Ellen"))
                self.assertEqual(cfg.get_favorites(), {"characters:Avatar_Ellen"})

                self.assertTrue(cfg.toggle_favorite("maps", "MainCity"))
                saved = json.loads(cfg.CONFIG_FILE.read_text(encoding="utf-8"))
                self.assertEqual(saved["favorites"], ["characters:Avatar_Ellen", "maps:MainCity"])

                self.assertFalse(cfg.toggle_favorite("characters", "Avatar_Ellen"))
                self.assertFalse(cfg.is_favorite("characters", "Avatar_Ellen"))
                self.assertEqual(cfg.get_favorites(), {"maps:MainCity"})
            finally:
                cfg.CONFIG_FILE = old_cfg_file


if __name__ == "__main__":
    unittest.main()
