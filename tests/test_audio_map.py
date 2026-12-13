"""Pure-stdlib unit tests for `openzenless.audio_map`."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from openzenless.audio_map import (
    WWISE_LANGUAGES,
    OpenZenlessAudioMap,
    build_audio_map_from_records,
    ext_hash_hex,
    index_local_voice_lines,
    load_ozam,
    parse_bnk_hirc,
    parse_voicedata_text,
    wwise_fnv1_32,
    wwise_fnv1_64,
)


def _pack_bnk_hirc(objects: list[tuple[int, bytes]], didx: list[tuple[int, int, int]] | None = None) -> bytes:
    """Build a synthetic minimal Wwise BKHD + optional DIDX + HIRC SoundBank."""
    chunks: list[bytes] = []
    bkhd = struct.pack("<II", 135, 123456) + b"\x00" * 16
    chunks.append(b"BKHD" + struct.pack("<I", len(bkhd)) + bkhd)
    if didx:
        dbody = b"".join(struct.pack("<III", wid, off, sz) for wid, off, sz in didx)
        chunks.append(b"DIDX" + struct.pack("<I", len(dbody)) + dbody)
    hbody = bytearray(struct.pack("<I", len(objects)))
    for htype, pl in objects:
        hbody.append(htype)
        hbody.extend(struct.pack("<I", len(pl)))
        hbody.extend(pl)
    chunks.append(b"HIRC" + struct.pack("<I", len(hbody)) + bytes(hbody))
    return b"".join(chunks)


class AudioMapTests(unittest.TestCase):
    def test_wwise_fnv1_vectors(self):
        # Exact vector verified against nap.map and AKPK EXT entries
        hx = ext_hash_hex(
            r"Ex\Vo_GalGame\Ver2_2\Vo_Trigger\GalGame_ChapterSeed_Trigger_070_002",
            "Chinese(PRC)",
        )
        self.assertEqual(hx, "2f9f8607c2912d3c")
        self.assertEqual(
            ext_hash_hex("Ex/Vo_GalGame/Ver2_2/Vo_Trigger/GalGame_ChapterSeed_Trigger_070_002.wem", "English(EN)"),
            "fb9d7e7945e22d49",
        )
        # Exact 32-bit FNV-1 vectors verified against VoiceData voidBlocks
        self.assertEqual(wwise_fnv1_32("Accompany_Anbi_DistanceFar_01"), 1789835868)
        self.assertEqual(wwise_fnv1_32("Play_VO_3_2_Activity_3DPinball_BallFire_Belle"), 355999919)
        self.assertEqual(wwise_fnv1_64("english(en)/ex/vo_breath/breath_wise_doubt_1.wem"), 0x7D812DC5EE534B5C)

    def test_parse_voicedata_text_handles_unity_prefix_and_comments(self):
        sample_jsonc = (
            '{\r\n'
            '    "allExternalEvents": [\r\n'
            '        "Play_VO_External_Gal",\r\n'
            '    ],\r\n'
            '    "allPrefixes": [\r\n'
            '        "VO_Breath/Ver2_0/",\r\n'
            '        "VO_Level/Ver1_7/VO_HugoBoss/",\r\n'
            '    ],\r\n'
            '    "voidBlocks": [\r\n'
            '        // VO_Breath/Ver2_0/\r\n'
            '        111111111,\r\n'
            '        406639125, // Breath_Wise_Doubt_1\r\n'
            '        0,\r\n'
            '        // VO_Level/Ver1_7/\r\n'
            '        222222222,\r\n'
            '        3722346259, // Ongoing_Chapter070_HugoBoss_110701022_001\r\n'
            '        0,\r\n'
            '    ],\r\n'
            '    "specificPckList": [\r\n'
            '        "10100",\r\n'
            '    ],\r\n'
            '}\r\n'
        ).encode("utf-8")
        raw = struct.pack("<I", 9) + b"VoiceData\x00\x00\x00" + struct.pack("<I", len(sample_jsonc)) + sample_jsonc
        parsed = parse_voicedata_text(raw)
        self.assertEqual(parsed["all_external_events"], ["Play_VO_External_Gal"])
        self.assertEqual(parsed["specific_pcks"], ["10100"])
        self.assertEqual(len(parsed["entries"]), 2)
        self.assertEqual(parsed["entries"][0], ("VO_Breath/Ver2_0", "Breath_Wise_Doubt_1", 406639125))
        self.assertEqual(
            parsed["entries"][1],
            ("VO_Level/Ver1_7", "Ongoing_Chapter070_HugoBoss_110701022_001", 3722346259),
        )

    def test_pass1_and_pass2_legacy_recovery_with_ozam_roundtrip(self):
        # Direct canonical hash + legacy moved/actor-folder hashes
        canon_hex = ext_hash_hex(r"Ex\VO_GalGame\Ver3_4\VO_Sunbringer\Gal_001", "English(EN)")
        legacy_unver = ext_hash_hex(r"Ex\VO_Breath\Breath_Wise_Doubt_1", "English(EN)")
        legacy_actor = ext_hash_hex(
            r"Ex\VO_Level\Ver1_7\VO_HugoBoss\Ongoing_Chapter070_HugoBoss_110701022_001",
            "English(EN)",
        )
        local_ext = {int(canon_hex, 16), int(legacy_unver, 16), int(legacy_actor, 16)}

        entries = [
            ("VO_GalGame/Ver3_4/VO_Sunbringer", "Gal_001", 1),
            ("VO_Breath/Ver2_0", "Breath_Wise_Doubt_1", 2),
            ("VO_Level/Ver1_7", "Ongoing_Chapter070_HugoBoss_110701022_001", 3),
        ]
        amap = build_audio_map_from_records(
            entries,
            local_ext_hashes=local_ext,
            voicedata_blks=["4243375213.blk"],
        )
        st = amap.stats()
        self.assertEqual(st["meta"]["matched_ext"], 3)
        self.assertEqual(st["meta"]["coverage_pct"], 100.0)
        self.assertEqual(
            amap.get_key(canon_hex, addLang=True),
            [r"Ex\VO_GalGame\Ver3_4\VO_Sunbringer\Gal_001", "English(EN)"],
        )
        self.assertEqual(
            amap.get_key(legacy_unver, addLang=True),
            [r"Ex\VO_Breath\Breath_Wise_Doubt_1", "English(EN)"],
        )
        self.assertEqual(
            amap.get_key(legacy_actor, addLang=True),
            [r"Ex\VO_Level\Ver1_7\VO_HugoBoss\Ongoing_Chapter070_HugoBoss_110701022_001", "English(EN)"],
        )
        self.assertIsNone(amap.get_key("0000000000000000", addLang=True))

        # Verify .ozam binary save/load preserves both 64-bit EXT and 32-bit WEM lookups
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "test.ozam"
            amap2 = OpenZenlessAudioMap(
                paths=amap.paths,
                ext_keys=amap._ext_keys,
                wem_keys={"544912336": r"Events\Play_BGM_MainCity\544912336"},
                languages=WWISE_LANGUAGES,
                meta=amap.meta,
            )
            amap2.save(out)
            loaded = load_ozam(out)
            self.assertEqual(loaded.get_key(f"{legacy_actor}.wem", addLang=False), r"Ex\VO_Level\Ver1_7\VO_HugoBoss\Ongoing_Chapter070_HugoBoss_110701022_001")
            self.assertEqual(loaded.get_key("544912336", addLang=True), [r"Events\Play_BGM_MainCity\544912336", ""])

    def test_parse_bnk_hirc_event_to_wem(self):
        # Construct Sound(2) -> RanSeqCntr(5) <- Action(3) <- Event(4) matching BKHD v135 layout
        ev_id = wwise_fnv1_32("Play_VO_Test_Event")
        act_id = 917208545
        cntr_id = 457250288
        snd_id = 286622238
        wem_id = 544912336

        # Sound: id(4) + plugin(4) + stream_type(1) + source_id(4) + mem_size(4) + bits(1) + NodeBaseParams(overrideFX=0, numFx=0, attach=0, bus=0, parent=cntr_id)
        pl_sound = struct.pack("<IIBI", snd_id, 0x00040001, 0, wem_id) + struct.pack("<IBBBBII", 2610, 0, 0, 0, 0, 0, cntr_id)
        # RanSeq: id(4) + NodeBaseParams(..., parent=0)
        pl_cntr = struct.pack("<IBBBII", cntr_id, 0, 0, 0, 0, 0) + b"\x00" * 16
        # Action: id(4) + action_type(2) + target_id(4)
        pl_act = struct.pack("<IHII", act_id, 0x0403, cntr_id, 0)
        # Event: id(4) + act_cnt(1) + act_id(4)
        pl_ev = struct.pack("<IBI", ev_id, 1, act_id)

        raw_bnk = _pack_bnk_hirc(
            [(2, pl_sound), (5, pl_cntr), (3, pl_act), (4, pl_ev)],
            didx=[(wem_id, 0, 128)],
        )
        parsed = parse_bnk_hirc(raw_bnk)
        self.assertEqual(parsed["events"][ev_id], [act_id])
        self.assertEqual(parsed["actions"][act_id], cntr_id)
        self.assertEqual(parsed["sounds"][snd_id], (wem_id, cntr_id))
        self.assertIn(wem_id, parsed["didx"])

    def test_index_local_voice_lines_multi_lang(self):
        rel = r"Ex\VO_GalGame\Ver3_4\VO_Sunbringer\Gal_001"
        fid_en = int(ext_hash_hex(rel, "English(EN)"), 16)
        fid_jp = int(ext_hash_hex(rel, "Japanese(JP)"), 16)
        amap = OpenZenlessAudioMap(
            paths=[rel],
            ext_keys={
                fid_en: (0, 1),
                fid_jp: (0, 2),
            },
            languages=WWISE_LANGUAGES,
        )

        def _make_ext_pck(fid: int, payload: bytes) -> tuple[bytes, int]:
            lang_map = b"\x00\x00\x00\x00"
            ext_tbl = struct.pack("<I", 1) + struct.pack("<QIIII", fid, 1, len(payload), 128, 0)
            hdr_size = 24 + len(lang_map) + len(ext_tbl)
            buf = bytearray(128 + len(payload))
            buf[:28] = b"AKPK" + struct.pack("<IIIIII", hdr_size, 1, len(lang_map), 0, 0, len(ext_tbl))
            pos = 28
            buf[pos : pos + len(lang_map)] = lang_map
            pos += len(lang_map)
            buf[pos : pos + len(ext_tbl)] = ext_tbl
            buf[128 : 128 + len(payload)] = payload
            return bytes(buf), 128

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pck_en = root / "Audio" / "English(EN)" / "Voice.pck"
            pck_jp = root / "Audio" / "Japanese(JP)" / "Voice.pck"
            pck_en.parent.mkdir(parents=True, exist_ok=True)
            pck_jp.parent.mkdir(parents=True, exist_ok=True)
            raw_en, off_en = _make_ext_pck(fid_en, b"RIFF_EN_DATA")
            raw_jp, off_jp = _make_ext_pck(fid_jp, b"RIFF_JP_DATA_LONGER")
            pck_en.write_bytes(raw_en)
            pck_jp.write_bytes(raw_jp)

            rows = index_local_voice_lines(root, amap)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["rel_path"], rel)
            self.assertEqual(row["stem"], "Gal_001")
            self.assertEqual(row["folder"], "Ex/VO_GalGame/Ver3_4/VO_Sunbringer")
            self.assertEqual(set(row["langs"].keys()), {"EN", "JP"})
            self.assertEqual(row["langs"]["EN"], (str(pck_en), off_en, 12, f"{fid_en:016x}"))
            self.assertEqual(row["langs"]["JP"], (str(pck_jp), off_jp, 19, f"{fid_jp:016x}"))


if __name__ == "__main__":
    unittest.main()
