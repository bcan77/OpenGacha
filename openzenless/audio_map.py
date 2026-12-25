"""Native pure-stdlib Wwise audio mapper & .ozam builder/reader for OpenZenless.

Replaces external `Escartem/AnimeWwise` (`nap.map`) by extracting Zenless Zone Zero's
own `VoiceData` manifest directly from `Blocks/`, hashing canonical & legacy paths with
Wwise's FNV-1 64-bit algorithm, and optionally resolving `.bnk` HIRC 32-bit WEM events.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

from . import config as cfg
from . import rust_bridge
from .containers import parse_akpk


OZAM_MAGIC = b"OZAM\x01\x00"
WWISE_LANGUAGES: tuple[str, ...] = (
    "Chinese(PRC)",
    "English(EN)",
    "Japanese(JP)",
    "Korean(KR)",
)

_FNV64_OFFSET = 0xCBF29CE484222325
_FNV64_PRIME = 0x100000001B3
_FNV64_MASK = 0xFFFFFFFFFFFFFFFF
_FNV32_OFFSET = 0x811C9DC5
_FNV32_PRIME = 0x01000193
_FNV32_MASK = 0xFFFFFFFF

KNOWN_VOICEDATA_BLKS: tuple[str, ...] = (
    "4243375213.blk",
    "3039806348.blk",
)
_LEGACY_FALLBACK_FOLDERS: tuple[str, ...] = (
    "VO_Test",
    "VO_NPC",
    "VO_Unknow1",
    "VO_Player",
    "VO_Belle",
    "VO_Wise",
    "Vo_VoiceOnly",
)
_EVENT_NAME_RE = re.compile(rb"(?:Play|Stop|BGM|VO)_[A-Za-z0-9_]{3,80}")
_VOICEDATA_PAIR_RE = re.compile(r"^(\d+)\s*,?\s*//\s*(.+)$")
_QUOTED_STR_RE = re.compile(r'^"([^"]+)"')


def wwise_fnv1_64(text: str) -> int:
    """Compute unsigned 64-bit Wwise FNV-1 hash over UTF-8 lowercased bytes."""
    h = _FNV64_OFFSET
    for b in text.lower().encode("utf-8"):
        h = ((h * _FNV64_PRIME) & _FNV64_MASK) ^ b
    return h


def wwise_fnv1_32(text: str) -> int:
    """Compute unsigned 32-bit Wwise FNV-1 hash over UTF-8 lowercased bytes."""
    h = _FNV32_OFFSET
    for b in text.lower().encode("utf-8"):
        h = ((h * _FNV32_PRIME) & _FNV32_MASK) ^ b
    return h


def ext_hash_hex(rel_path: str, language: str) -> str:
    """Return lowercase 16-char hex Wwise External Source ID for `(rel_path, language)`."""
    norm = rel_path.replace("\\", "/").strip("/")
    if norm.lower().endswith(".wem"):
        norm = norm[:-4]
    return f"{wwise_fnv1_64(f'{language}/{norm}.wem'):016x}"


def parse_voicedata_text(raw: bytes | str) -> dict:
    """Parse ZZZ's Unity `VoiceData` JSONC TextAsset into structured sections & pairs."""
    if isinstance(raw, (bytes, bytearray)):
        start = raw.find(b"{")
        if start < 0:
            return {"all_external_events": [], "all_prefixes": [], "entries": [], "specific_pcks": []}
        text = bytes(raw[start:]).decode("utf-8", errors="replace")
    else:
        start = raw.find("{")
        if start < 0:
            return {"all_external_events": [], "all_prefixes": [], "entries": [], "specific_pcks": []}
        text = raw[start:]

    all_external_events: list[str] = []
    all_prefixes: list[str] = []
    entries: list[tuple[str, str, int]] = []
    specific_pcks: list[str] = []

    section = ""
    cur_prefix = ""
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith('"allExternalEvents":'):
            section = "events"
            continue
        if s.startswith('"allPrefixes":'):
            section = "prefixes"
            continue
        if s.startswith('"voidBlocks":'):
            section = "voidblocks"
            continue
        if s.startswith('"specificPckList":'):
            section = "pcks"
            continue
        if s.startswith("]"):
            section = ""
            continue

        if section == "events":
            m = _QUOTED_STR_RE.match(s)
            if m:
                all_external_events.append(m.group(1))
        elif section == "prefixes":
            m = _QUOTED_STR_RE.match(s)
            if m:
                all_prefixes.append(m.group(1))
        elif section == "voidblocks":
            if s.startswith("//"):
                cur_prefix = s[2:].strip().strip("/")
            else:
                m = _VOICEDATA_PAIR_RE.match(s)
                if m and cur_prefix:
                    entries.append((cur_prefix, m.group(2).strip(), int(m.group(1))))
        elif section == "pcks":
            m = _QUOTED_STR_RE.match(s)
            if m:
                specific_pcks.append(m.group(1))

    return {
        "all_external_events": all_external_events,
        "all_prefixes": all_prefixes,
        "entries": entries,
        "specific_pcks": specific_pcks,
    }


def _parse_node_base_parent(pl: bytes, start: int) -> int | None:
    """Read `DirectParentID` from Wwise BKHD v135 `NodeBaseParams`."""
    p = start
    if p + 2 > len(pl):
        return None
    p += 1  # isOverrideParentFX
    nfx = pl[p]
    p += 1
    if nfx > 0:
        p += 1 + nfx * 7  # bitsFxBypass + (u8 idx, u32 fxID, u8 bIsShareSet, u8 bIsRendered)
    if p + 9 > len(pl):
        return None
    p += 1  # bOverrideAttachmentParams
    p += 4  # OverrideBusId
    return struct.unpack_from("<I", pl, p)[0]


def parse_bnk_hirc(bnk_bytes: bytes) -> dict:
    """Parse Wwise `HIRC` chunk (`Event -> Action -> Container Hierarchy -> Sound -> source_id`).

    Returns `{"events": {ev_id: [action_ids]}, "actions": {act_id: target_id},
    "sounds": {sound_id: (wem_id, parent_id)}, "parents": {node_id: parent_id},
    "didx": set[int]}` for deterministic Event -> WEM resolution.
    """
    pos = 0
    total = len(bnk_bytes)
    didx: set[int] = set()
    events: dict[int, list[int]] = {}
    actions: dict[int, int] = {}
    sounds: dict[int, tuple[int, int]] = {}
    parents: dict[int, int] = {}

    while pos + 8 <= total:
        tag = bnk_bytes[pos : pos + 4]
        sz = struct.unpack_from("<I", bnk_bytes, pos + 4)[0]
        body_start = pos + 8
        body_end = body_start + sz
        if body_end > total:
            break
        body = bnk_bytes[body_start:body_end]
        if tag == b"DIDX":
            for i in range(sz // 12):
                wid = struct.unpack_from("<I", body, i * 12)[0]
                didx.add(wid)
        elif tag == b"HIRC" and sz >= 4:
            cnt = struct.unpack_from("<I", body, 0)[0]
            p = 4
            for _ in range(cnt):
                if p + 5 > sz:
                    break
                ht = body[p]
                hsz = struct.unpack_from("<I", body, p + 1)[0]
                pl_start = p + 5
                pl_end = pl_start + hsz
                if pl_end > sz:
                    break
                pl = body[pl_start:pl_end]
                p = pl_end
                if hsz < 4:
                    continue
                oid = struct.unpack_from("<I", pl, 0)[0]
                if ht == 4 and hsz >= 5:
                    act_cnt = pl[4]
                    if 5 + act_cnt * 4 <= hsz:
                        acts = list(struct.unpack_from(f"<{act_cnt}I", pl, 5))
                        events[oid] = acts
                elif ht == 3 and hsz >= 10:
                    target_id = struct.unpack_from("<I", pl, 6)[0]
                    if target_id:
                        actions[oid] = target_id
                elif ht == 2 and hsz >= 18:
                    wem_id = struct.unpack_from("<I", pl, 9)[0]
                    par = _parse_node_base_parent(pl, 18) or 0
                    if wem_id:
                        sounds[oid] = (wem_id, par)
                    if par:
                        parents[oid] = par
                elif ht in (5, 6, 7, 9):
                    par = _parse_node_base_parent(pl, 4)
                    if par:
                        parents[oid] = par
        pos = body_end

    return {
        "events": events,
        "actions": actions,
        "sounds": sounds,
        "parents": parents,
        "didx": didx,
    }


def _resolve_hirc_event_wems(parsed_hirc: dict, valid_wems: set[int] | None = None) -> dict[int, set[int]]:
    """Return `{event_id: {wem_id, ...}}` for one BNK's parsed HIRC graph."""
    events = parsed_hirc["events"]
    if not events:
        return {}
    actions = parsed_hirc["actions"]
    sounds = parsed_hirc["sounds"]
    parents = parsed_hirc["parents"]
    bank_didx = parsed_hirc["didx"]

    children: dict[int, list[int]] = {}
    for nid, par in parents.items():
        if par:
            children.setdefault(par, []).append(nid)

    out: dict[int, set[int]] = {}
    for ev_id, act_ids in events.items():
        roots = [actions[aid] for aid in act_ids if aid in actions]
        if not roots:
            continue
        seen_nodes: set[int] = set()
        stack = list(roots)
        wems: set[int] = set()
        while stack:
            cur = stack.pop()
            if cur in seen_nodes:
                continue
            seen_nodes.add(cur)
            if cur in sounds:
                wid = sounds[cur][0]
                if valid_wems is None or wid in valid_wems or wid in bank_didx:
                    wems.add(wid)
            for ch in children.get(cur, ()):
                if ch not in seen_nodes:
                    stack.append(ch)
        if wems:
            out[ev_id] = wems
    return out


class OpenZenlessAudioMap:
    """In-memory audio hash -> path lookup compatible with legacy `AnimeWwise.Mapper`."""

    def __init__(
        self,
        paths: list[str] | None = None,
        ext_keys: dict[int, tuple[int, int]] | None = None,
        wem_keys: dict[str, str] | None = None,
        languages: tuple[str, ...] | list[str] = WWISE_LANGUAGES,
        meta: dict | None = None,
        source_format: str = "native_ozam",
        _rust_handle=None,
    ):
        self._rust_handle = _rust_handle
        self._materialized = _rust_handle is None
        self._paths_data: list[str] = list(paths or ())
        self._ext_keys_data: dict[int, tuple[int, int]] = dict(ext_keys or {})
        self._wem_keys_data: dict[str, str] = dict(wem_keys or {})
        self.languages: tuple[str, ...] = tuple(languages or WWISE_LANGUAGES)
        self.meta: dict = dict(meta or {})
        self.source_format: str = source_format

    def _ensure_materialized(self) -> None:
        if self._materialized:
            return
        self._materialized = True
        if self._rust_handle is not None:
            dumped = self._rust_handle.dump_all()
            if dumped is not None:
                self._paths_data, self._ext_keys_data, self._wem_keys_data = dumped

    @property
    def paths(self) -> list[str]:
        self._ensure_materialized()
        return self._paths_data

    @paths.setter
    def paths(self, value: list[str]) -> None:
        self._materialized = True
        self._paths_data = list(value)

    @property
    def _ext_keys(self) -> dict[int, tuple[int, int]]:
        self._ensure_materialized()
        return self._ext_keys_data

    @_ext_keys.setter
    def _ext_keys(self, value: dict[int, tuple[int, int]]) -> None:
        self._materialized = True
        self._ext_keys_data = dict(value)

    @property
    def _wem_keys(self) -> dict[str, str]:
        self._ensure_materialized()
        return self._wem_keys_data

    @_wem_keys.setter
    def _wem_keys(self, value: dict[str, str]) -> None:
        self._materialized = True
        self._wem_keys_data = dict(value)

    def get_key(self, key: str, addLang: bool = False) -> list[str] | str | None:
        """Resolve a WEM stem (`0005b294fefee533` or `3385`) to `[rel_path, lang]` or `rel_path`."""
        k = str(key or "").strip().lower()
        if k.endswith(".wem"):
            k = k[:-4]
        if not k:
            return None

        if self._rust_handle is not None and not self._materialized:
            hit_rs = self._rust_handle.lookup_key(k)
            if hit_rs is None:
                return None
            rel, lang = hit_rs
            return [rel, lang] if addLang else rel

        if len(k) == 16:
            try:
                h = int(k, 16)
            except ValueError:
                h = None
            if h is not None:
                hit = self._ext_keys.get(h)
                if hit is not None:
                    p_idx, l_idx = hit
                    if 0 <= p_idx < len(self.paths):
                        rel = self.paths[p_idx]
                        if not addLang:
                            return rel
                        lang = self.languages[l_idx] if 0 <= l_idx < len(self.languages) else ""
                        return [rel, lang]

        wrel = self._wem_keys.get(k)
        if wrel is not None:
            return [wrel, ""] if addLang else wrel
        return None

    def stats(self) -> dict:
        """Return summary statistics and build metadata."""
        if self._rust_handle is not None and not self._materialized:
            st_rs = self._rust_handle.stats()
            if isinstance(st_rs, dict):
                return st_rs
        return {
            "source_format": self.source_format,
            "path_count": len(self.paths),
            "ext_key_count": len(self._ext_keys),
            "wem_key_count": len(self._wem_keys),
            "languages": list(self.languages),
            "meta": dict(self.meta),
        }

    def save(self, out_path: Path) -> Path:
        """Atomically serialize map in compact `.ozam` binary format."""
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        paths_blob = "\n".join(self.paths).encode("utf-8")
        ext_buf = bytearray(len(self._ext_keys) * 13)
        pack_into = struct.pack_into
        off = 0
        for h, (p_idx, l_idx) in self._ext_keys.items():
            pack_into("<QIB", ext_buf, off, h, p_idx, l_idx)
            off += 13
        wem_blob = json.dumps(self._wem_keys, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        raw_body = (
            struct.pack("<I", len(paths_blob))
            + paths_blob
            + struct.pack("<I", len(self._ext_keys))
            + bytes(ext_buf)
            + struct.pack("<I", len(wem_blob))
            + wem_blob
        )
        comp_body = zlib.compress(raw_body, level=6)

        header = {
            "version": 1,
            "languages": list(self.languages),
            "path_count": len(self.paths),
            "ext_key_count": len(self._ext_keys),
            "wem_key_count": len(self._wem_keys),
            "meta": self.meta,
        }
        header_bytes = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        tmp = out_path.with_name(f"{out_path.name}.tmp")
        with tmp.open("wb") as fh:
            fh.write(OZAM_MAGIC)
            fh.write(struct.pack("<I", len(header_bytes)))
            fh.write(header_bytes)
            fh.write(comp_body)
        os.replace(tmp, out_path)
        return out_path


def load_ozam(path: Path) -> OpenZenlessAudioMap:
    """Load an `.ozam` file created by `OpenZenlessAudioMap.save`."""
    p = Path(path)
    try:
        handle = rust_bridge.OzamFfiHandle.open(p)
        if handle is not None:
            st = handle.stats()
            if isinstance(st, dict):
                amap_rs = OpenZenlessAudioMap(
                    languages=st.get("languages") or WWISE_LANGUAGES,
                    meta=st.get("meta") or {},
                    source_format=str(st.get("source_format") or "native_ozam"),
                    _rust_handle=handle,
                )
                amap_rs.source_path = p  # type: ignore[attr-defined]
                return amap_rs
            handle.close()
    except Exception:
        pass
    data = p.read_bytes()
    if len(data) < len(OZAM_MAGIC) + 4 or data[: len(OZAM_MAGIC)] != OZAM_MAGIC:
        raise ValueError(f"Invalid .ozam header in {path}")
    pos = len(OZAM_MAGIC)
    hdr_len = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    header = json.loads(data[pos : pos + hdr_len].decode("utf-8"))
    pos += hdr_len
    body = zlib.decompress(data[pos:])

    bpos = 0
    paths_len = struct.unpack_from("<I", body, bpos)[0]
    bpos += 4
    paths_raw = body[bpos : bpos + paths_len].decode("utf-8")
    paths = paths_raw.split("\n") if paths_raw else []
    bpos += paths_len

    ext_cnt = struct.unpack_from("<I", body, bpos)[0]
    bpos += 4
    ext_end = bpos + ext_cnt * 13
    ext_keys = {h: (p_idx, l_idx) for h, p_idx, l_idx in struct.iter_unpack("<QIB", body[bpos:ext_end])}
    bpos = ext_end

    wem_len = struct.unpack_from("<I", body, bpos)[0]
    bpos += 4
    wem_keys = json.loads(body[bpos : bpos + wem_len].decode("utf-8")) if wem_len else {}

    amap = OpenZenlessAudioMap(
        paths=paths,
        ext_keys=ext_keys,
        wem_keys=wem_keys,
        languages=header.get("languages") or WWISE_LANGUAGES,
        meta=header.get("meta") or {},
        source_format="native_ozam",
    )
    amap.source_path = Path(path)  # type: ignore[attr-defined]
    return amap


def load_legacy_esfm_map(path: Path) -> OpenZenlessAudioMap:
    """Pure-stdlib passive reader for legacy `ESFM` v31/v32 `.map` files."""
    data = Path(path).read_bytes()
    if data[:4] != b"ESFM":
        raise ValueError(f"Not an ESFM mapping file: {path}")
    ver = data[6:8]
    if ver not in (b"\x33\x31", b"\x33\x32"):
        raise ValueError(f"Unsupported ESFM mapping version: {ver!r}")

    pos = 10
    game_sz = data[pos]
    pos += 1 + game_sz + 1  # game string + version u8

    def _int24() -> int:
        nonlocal pos
        b3 = data[pos : pos + 3]
        pos += 3
        if b3 == b"\xFF\xFF\xFF":
            val = int.from_bytes(data[pos : pos + 4], "big")
            pos += 4
            return val
        return int.from_bytes(b3, "big")

    sec_names = ("languages", "strings", "words", "files", "keys", "music")
    sectors = {n: [_int24(), _int24()] for n in sec_names}
    if sectors["languages"][0] == 0:
        for v in sectors.values():
            v[0] += pos

    lpos = sectors["languages"][0]
    n_langs = data[lpos]
    lpos += 1
    languages: list[str] = []
    for _ in range(n_langs):
        sz = data[lpos]
        lpos += 1
        xor_k = (0x97 + sz) & 0xFF
        languages.append(bytes(b ^ xor_k for b in data[lpos : lpos + sz]).decode("utf-8", errors="replace"))
        lpos += sz

    strings_buf = data[sectors["strings"][0] : sectors["strings"][0] + sectors["strings"][1]]
    words_buf = data[sectors["words"][0] : sectors["words"][0] + sectors["words"][1]]
    files_buf = data[sectors["files"][0] : sectors["files"][0] + sectors["files"][1]]

    koff, ksz = sectors["keys"]
    key_rec_sz = data[koff]
    if ver == b"\x33\x31" and key_rec_sz == 12:
        ver = b"\x33\x32"
    kbytes = memoryview(data)[koff + 1 : koff + ksz]

    path_by_off: dict[int, int] = {}
    paths: list[str] = []
    ext_keys: dict[int, tuple[int, int]] = {}

    def _decode_file_path(foff: int) -> int:
        cached = path_by_off.get(foff)
        if cached is not None:
            return cached
        parts_n = files_buf[foff]
        segs: list[str] = []
        for i in range(parts_n):
            wo = int.from_bytes(files_buf[foff + 1 + 3 * i : foff + 4 + 3 * i], "big")
            w_cnt = words_buf[wo]
            w_parts: list[str] = []
            for j in range(w_cnt):
                so = int.from_bytes(words_buf[wo + 1 + 2 * j : wo + 3 + 2 * j], "big")
                ssz = strings_buf[so]
                if ssz > 128:
                    w_parts.append(str(int.from_bytes(strings_buf[so + 1 : so + 1 + (ssz - 128)], "big")))
                else:
                    xk = (0x97 + ssz) & 0xFF
                    w_parts.append(
                        bytes(b ^ xk for b in strings_buf[so + 1 : so + 1 + ssz]).decode("utf-8", errors="replace")
                    )
            segs.append("_".join(w_parts))
        p_idx = len(paths)
        paths.append("\\".join(segs))
        path_by_off[foff] = p_idx
        return p_idx

    for i in range(0, len(kbytes) - (len(kbytes) % key_rec_sz), key_rec_sz):
        if ver == b"\x33\x31":
            h = int.from_bytes(kbytes[i + 3 : i + key_rec_sz], "big")
            raw_v = int.from_bytes(kbytes[i : i + 3], "big")
            l_idx, foff = (raw_v >> 22) & 0x03, raw_v & 0x3FFFFF
        else:
            foff = int.from_bytes(kbytes[i : i + 3], "big")
            l_idx = kbytes[i + 3]
            h = int.from_bytes(kbytes[i + 4 : i + key_rec_sz], "big")
        ext_keys[h] = (_decode_file_path(foff), l_idx)

    wem_keys: dict[str, str] = {}
    moff, msz = sectors["music"]
    if msz > 0:
        rsz = data[moff]
        mp = moff + 1
        root_dir = data[mp : mp + rsz].decode("utf-8", errors="replace")
        mp += rsz
        n_music = int.from_bytes(data[mp : mp + 2], "big")
        mp += 2
        for _ in range(n_music):
            wk = int.from_bytes(data[mp : mp + 4], "big")
            mp += 4
            nsz = data[mp]
            mp += 1
            xk = (0x97 + nsz) & 0xFF
            wname = bytes(b ^ xk for b in data[mp : mp + nsz]).decode("utf-8", errors="replace")
            mp += nsz
            wem_keys[str(wk)] = f"{root_dir}\\{wname}"

    return OpenZenlessAudioMap(
        paths=paths,
        ext_keys=ext_keys,
        wem_keys=wem_keys,
        languages=languages or WWISE_LANGUAGES,
        meta={"legacy_file": str(path)},
        source_format="legacy_esfm",
    )


def find_voicedata_blks(game_root: Path | None = None) -> list[Path]:
    """Locate `.blk` files containing ZZZ's `VoiceData` manifest on disk."""
    groot = Path(game_root) if game_root else cfg.GAME_ROOT
    refs: list[str] = []

    media_p = cfg.CACHE_DIR / "asset_map" / "oz_media_index.json"
    if media_p.is_file():
        try:
            doc = json.loads(media_p.read_text(encoding="utf-8", errors="ignore"))
            for r in doc.get("voice_data_blocks") or ():
                if r and r not in refs:
                    refs.append(str(r))
        except Exception:
            pass

    from . import indexer

    rec_p = indexer.active_index_records_path(groot)
    if not refs and rec_p is not None and rec_p.is_file():
        try:
            with rec_p.open("r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if '"VoiceData"' in line and '"TextAsset"' in line:
                        try:
                            row = json.loads(line)
                        except Exception:
                            continue
                        b = str(row.get("blk") or "").strip()
                        if b and b not in refs:
                            refs.append(b)
        except Exception:
            pass

    for known in KNOWN_VOICEDATA_BLKS:
        if known not in refs and f"Blocks/{known}" not in refs:
            refs.append(known)

    resolved: list[Path] = []
    seen: set[Path] = set()
    for ref in refs:
        p = cfg.resolve_blk_path(groot, ref)
        if p is not None and p.is_file():
            try:
                rp = p.resolve()
            except Exception:
                rp = p
            if rp not in seen:
                seen.add(rp)
                resolved.append(p)
    return resolved


def _extract_voicedata_blobs(blk_paths: list[Path], log_cb=None) -> list[tuple[Path, bytes]]:
    if not blk_paths or not cfg.can_run_cli():
        return []
    out_blobs: list[tuple[Path, bytes]] = []
    tmp = Path(tempfile.mkdtemp(prefix="oz_audiomap_vd_"))
    try:
        for idx, blk in enumerate(blk_paths):
            sub_dir = tmp / f"{idx}_{blk.stem}"
            cmd = cfg.build_cli_cmd([
                cfg.to_cli_path(blk),
                cfg.to_cli_path(sub_dir),
                "--game", "ZZZ",
                "--types", "TextAsset",
                "--export_type", "Raw",
            ])
            res = subprocess.run(
                cmd,
                cwd=str(cfg.CLI_DIR),
                env=cfg.build_cli_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                **cfg.subprocess_no_window_kwargs(),
            )
            if res.returncode != 0:
                if log_cb:
                    log_cb(f"[WARN] TextAsset dump returned {res.returncode} for {blk.name}")
                continue
            for cand in sub_dir.rglob("VoiceData*"):
                if cand.is_file():
                    try:
                        out_blobs.append((blk, cand.read_bytes()))
                    except OSError:
                        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # Newest/largest VoiceData first
    out_blobs.sort(key=lambda item: len(item[1]), reverse=True)
    return out_blobs


def _scan_audio_pcks(files_root: Path) -> tuple[set[int], set[int], list[Path]]:
    """Collect 64-bit `Wwise EXT` hashes, 32-bit `Wwise WEM` IDs, and SoundBank `.pck` paths."""
    ext_hashes: set[int] = set()
    wem_ids: set[int] = set()
    soundbank_pcks: list[Path] = []

    audio_dir = files_root / "Audio"
    if not audio_dir.is_dir():
        return ext_hashes, wem_ids, soundbank_pcks

    for pck in sorted(audio_dir.rglob("*.pck")):
        if "soundbank_" in pck.name.lower():
            soundbank_pcks.append(pck)
        ak = parse_akpk(pck)
        if ak.get("error"):
            continue
        for e in ak.get("entries") or ():
            etype = e.get("type", "")
            stem = Path(e.get("name", "")).stem.lower()
            if etype == "Wwise EXT" and len(stem) == 16:
                try:
                    ext_hashes.add(int(stem, 16))
                except ValueError:
                    pass
            elif etype == "Wwise WEM" and stem.isdigit():
                wem_ids.add(int(stem))
    return ext_hashes, wem_ids, soundbank_pcks


def _legacy_path_candidates(pref: str, name: str) -> list[str]:
    pclean = pref.strip("/")
    parts = [x for x in pclean.split("/") if x]
    top = parts[0] if parts else ""
    cands: list[str] = [f"{pclean}/{name}"]
    if top:
        cands.append(f"Ex/{top}/{name}")
    if len(parts) >= 2:
        cands.append(f"Ex/{parts[0]}/{parts[-1]}/{name}")

    seen_toks: set[str] = set()
    for tok in name.split("_"):
        if len(tok) < 2 or tok.isdigit():
            continue
        tl = tok.lower()
        if tl in seen_toks:
            continue
        seen_toks.add(tl)
        cands.append(f"Ex/{pclean}/VO_{tok}/{name}")
        if top:
            cands.append(f"Ex/{top}/VO_{tok}/{name}")

    for sub in _LEGACY_FALLBACK_FOLDERS:
        cands.append(f"Ex/{pclean}/{sub}/{name}")
        if top:
            cands.append(f"Ex/{top}/{sub}/{name}")
    return cands


def _harvest_event_names(files_root: Path, external_events: list[str]) -> dict[int, str]:
    ev_map: dict[int, str] = {}
    for ev in external_events:
        if ev:
            ev_map.setdefault(wwise_fnv1_32(ev), ev)
    gm = files_root / "il2cpp" / "Metadata" / "global-metadata.dat"
    if gm.is_file():
        try:
            raw = gm.read_bytes()
            for m in _EVENT_NAME_RE.finditer(raw):
                name = m.group(0).decode("ascii", errors="ignore")
                if name:
                    ev_map.setdefault(wwise_fnv1_32(name), name)
        except OSError:
            pass
    return ev_map


def _map_soundbank_hirc_wems(
    soundbank_pcks: list[Path],
    event_id_to_name: dict[int, str],
    valid_stream_wems: set[int],
    log_cb=None,
) -> dict[str, str]:
    wem_keys: dict[str, str] = {}
    if not soundbank_pcks or not event_id_to_name:
        return wem_keys
    valid_wems = valid_stream_wems or None
    for pck in soundbank_pcks:
        ak = parse_akpk(pck)
        if ak.get("error"):
            continue
        with pck.open("rb") as fh:
            for e in ak.get("entries") or ():
                if e.get("type") != "Wwise BNK":
                    continue
                fh.seek(e["offset"])
                raw = fh.read(e["size"])
                if b"HIRC" not in raw:
                    continue
                parsed = parse_bnk_hirc(raw)
                if not parsed["events"]:
                    continue
                matched_evs = {ev_id: acts for ev_id, acts in parsed["events"].items() if ev_id in event_id_to_name}
                if not matched_evs:
                    continue
                parsed["events"] = matched_evs
                ev_wems = _resolve_hirc_event_wems(parsed, valid_wems=valid_wems)
                for ev_id, wset in ev_wems.items():
                    ev_name = event_id_to_name[ev_id]
                    for wid in wset:
                        wem_keys.setdefault(str(wid), f"Events\\{ev_name}\\{wid}")
    if log_cb:
        log_cb(f"HIRC Event->WEM mapper resolved {len(wem_keys):,} 32-bit WEM IDs across {len(soundbank_pcks)} SoundBank PCKs")
    return wem_keys


def build_audio_map_from_records(
    entries: list[tuple[str, str, int]],
    *,
    external_events: list[str] | None = None,
    local_ext_hashes: set[int] | None = None,
    local_wem_ids: set[int] | None = None,
    soundbank_pcks: list[Path] | None = None,
    event_id_to_name: dict[int, str] | None = None,
    voicedata_blks: list[str] | None = None,
    log_cb=None,
    progress_cb=None,
) -> OpenZenlessAudioMap:
    """Build an `OpenZenlessAudioMap` purely from parsed `(prefix, line_name, fnv32_id)` entries."""
    def _prog(pct: int, msg: str):
        if progress_cb is not None:
            progress_cb(pct, msg)
        if log_cb is not None:
            log_cb(msg)

    local_ext = set(local_ext_hashes or ())
    matched_local: set[int] = set()
    canonical_paths: list[str] = []
    ext_keys: dict[int, tuple[int, int]] = {}

    path_idx_by_low: dict[str, int] = {}
    pair_list: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for pref, name, _ in entries:
        pclean = pref.strip("/\\")
        n = name.strip()
        if not pclean or not n:
            continue
        key = (pclean.lower(), n.lower())
        if key not in seen_pairs:
            seen_pairs.add(key)
            pair_list.append((pclean, n))

    _prog(35, f"Pass 1: Hashing {len(pair_list):,} canonical VoiceData entries...")
    unmatched_pairs: list[tuple[str, str]] = []
    lang_lows = [f"{lng.lower()}/" for lng in WWISE_LANGUAGES]

    for pclean, name in pair_list:
        rel_bs = f"Ex\\{pclean.replace('/', '\\')}\\{name}"
        rel_sl = rel_bs.replace("\\", "/")
        p_idx = len(canonical_paths)
        canonical_paths.append(rel_bs)
        path_idx_by_low[rel_bs.lower()] = p_idx
        hit_any = False
        for l_idx, lp in enumerate(lang_lows):
            h = wwise_fnv1_64(f"{lp}{rel_sl}.wem")
            ext_keys[h] = (p_idx, l_idx)
            if h in local_ext:
                matched_local.add(h)
                hit_any = True
        if local_ext and not hit_any:
            unmatched_pairs.append((pclean, name))

    if local_ext and unmatched_pairs:
        remaining = local_ext - matched_local
        if remaining:
            _prog(58, f"Pass 2: Resolving {len(remaining):,} unmatched EXT hashes from legacy paths...")
            extra_hits = 0
            for pclean, name in unmatched_pairs:
                if not remaining:
                    break
                matched_cand: str | None = None
                for cand in _legacy_path_candidates(pclean, name):
                    c_sl = cand.replace("\\", "/").strip("/")
                    for lp in lang_lows:
                        h = wwise_fnv1_64(f"{lp}{c_sl}.wem")
                        if h in remaining:
                            matched_cand = c_sl
                            break
                    if matched_cand is not None:
                        break
                if matched_cand is not None:
                    cand_bs = matched_cand.replace("/", "\\")
                    low = cand_bs.lower()
                    p_idx = path_idx_by_low.get(low)
                    if p_idx is None:
                        p_idx = len(canonical_paths)
                        canonical_paths.append(cand_bs)
                        path_idx_by_low[low] = p_idx
                    for l_idx, lp in enumerate(lang_lows):
                        h = wwise_fnv1_64(f"{lp}{matched_cand}.wem")
                        ext_keys.setdefault(h, (p_idx, l_idx))
                        if h in remaining:
                            matched_local.add(h)
                            remaining.discard(h)
                            extra_hits += 1
            if log_cb:
                log_cb(f"Pass 2 recovered +{extra_hits:,} legacy EXT hashes")

    wem_keys: dict[str, str] = {}
    if soundbank_pcks and event_id_to_name:
        _prog(78, "Pass 3: Scanning SoundBank HIRC chunks for 32-bit WEM events...")
        wem_keys = _map_soundbank_hirc_wems(
            soundbank_pcks,
            event_id_to_name,
            set(local_wem_ids or ()),
            log_cb=log_cb,
        )

    tot_local = len(local_ext)
    cov_pct = round(len(matched_local) * 100.0 / tot_local, 2) if tot_local else 0.0
    meta = {
        "built_at": int(time.time()),
        "voicedata_blks": list(voicedata_blks or ()),
        "external_event_count": len(external_events or ()),
        "matched_ext": len(matched_local),
        "total_local_ext": tot_local,
        "coverage_pct": cov_pct,
        "total_local_wem": len(local_wem_ids or ()),
    }
    return OpenZenlessAudioMap(
        paths=canonical_paths,
        ext_keys=ext_keys,
        wem_keys=wem_keys,
        languages=WWISE_LANGUAGES,
        meta=meta,
        source_format="native_ozam",
    )


def build_audio_map(
    game_root: Path | None = None,
    out_path: Path | None = None,
    include_hirc: bool = True,
    log_cb=None,
    progress_cb=None,
    use_rust: bool = True,
) -> OpenZenlessAudioMap:
    """Build and save OpenZenless's native `.ozam` audio map directly from ZZZ game files."""
    groot = Path(game_root) if game_root else cfg.GAME_ROOT
    files_root = cfg.resolve_files_root(groot)
    dest = Path(out_path) if out_path else cfg.AUDIO_MAP_FILE

    def _prog(pct: int, msg: str):
        if progress_cb is not None:
            progress_cb(pct, msg)
        if log_cb is not None:
            log_cb(msg)

    if use_rust and include_hirc:
        try:
            from . import rust_bridge

            if rust_bridge.build_audio_map_fast(groot, dest, log_cb=log_cb):
                amap_rs = load_ozam(dest)
                if amap_rs is not None:
                    _prog(100, f"Native Audio Map ready via openzenless-rs ({amap_rs.stats()['path_count']:,} paths)")
                    return amap_rs
        except Exception as exc:
            if log_cb is not None:
                log_cb(f"[rust-v2] Falling back to Python audio-map builder ({exc})")

    _prog(5, f"Locating VoiceData blocks in {files_root}...")
    vd_blks = find_voicedata_blks(groot)
    if not vd_blks:
        raise FileNotFoundError(
            f"Could not locate any VoiceData .blk files under {files_root}. "
            "Ensure game Blocks/ exist or rebuild the Asset Map first."
        )
    if not cfg.can_run_cli():
        raise FileNotFoundError("AnimeStudio.CLI runtime is required to extract VoiceData from .blk containers.")

    _prog(15, f"Extracting VoiceData from {len(vd_blks)} .blk container(s): {[b.name for b in vd_blks]}")
    blobs = _extract_voicedata_blobs(vd_blks, log_cb=log_cb)
    if not blobs:
        raise RuntimeError(f"No VoiceData TextAsset could be extracted from {[b.name for b in vd_blks]}")

    merged_entries: list[tuple[str, str, int]] = []
    merged_events: list[str] = []
    used_blks: list[str] = []
    seen_ev: set[str] = set()
    for blk, raw in blobs:
        parsed = parse_voicedata_text(raw)
        if parsed["entries"]:
            used_blks.append(blk.name)
            merged_entries.extend(parsed["entries"])
        for ev in parsed["all_external_events"]:
            if ev not in seen_ev:
                seen_ev.add(ev)
                merged_events.append(ev)

    _prog(25, f"Scanning local Audio .pck archives ({files_root / 'Audio'})...")
    local_ext, local_wems, sb_pcks = _scan_audio_pcks(files_root)

    ev_lookup = _harvest_event_names(files_root, merged_events) if include_hirc else {}
    amap = build_audio_map_from_records(
        merged_entries,
        external_events=merged_events,
        local_ext_hashes=local_ext,
        local_wem_ids=local_wems,
        soundbank_pcks=sb_pcks if include_hirc else [],
        event_id_to_name=ev_lookup,
        voicedata_blks=used_blks,
        log_cb=log_cb,
        progress_cb=progress_cb,
    )

    _prog(92, f"Writing compact audio map -> {dest}...")
    amap.save(dest)
    st = amap.stats()
    meta = st["meta"]
    cov_str = (
        f", local ZZZ coverage={meta['matched_ext']:,}/{meta['total_local_ext']:,} ({meta['coverage_pct']:.2f}%)"
        if meta.get("total_local_ext")
        else ""
    )
    _prog(
        100,
        f"Native Audio Map ready: {st['path_count']:,} paths, {st['ext_key_count']:,} EXT keys, "
        f"{st['wem_key_count']:,} WEM keys{cov_str}",
    )
    return amap


def load_audio_map(path: Path | None = None) -> OpenZenlessAudioMap | None:
    """Load native `.ozam` audio map, or passive legacy `.map` fallback if explicitly passed/present."""
    target = Path(path) if path else cfg.AUDIO_MAP_FILE
    if target.is_file():
        return load_ozam(target)
    if path is None and cfg.NAP_MAP_FILE.is_file():
        return load_legacy_esfm_map(cfg.NAP_MAP_FILE)
    return None


def normalize_voice_lang(lang: str) -> str:
    """Normalize Wwise language labels (e.g. `English(EN)`) to short codes (`EN`/`JP`/`CN`/`KR`)."""
    low = str(lang or "").strip().lower()
    if "english" in low or "(en)" in low or low == "en":
        return "EN"
    if "japanese" in low or "(jp)" in low or low in ("jp", "ja"):
        return "JP"
    if "chinese" in low or "(prc)" in low or "(cn)" in low or low in ("cn", "zh"):
        return "CN"
    if "korean" in low or "(kr)" in low or low in ("kr", "ko"):
        return "KR"
    return str(lang or "").strip() or "Other"


def index_local_voice_lines(files_root: Path, amap: OpenZenlessAudioMap | None) -> list[dict]:
    """Index all local `.pck` `Wwise EXT` voice clips grouped by canonical path across EN/JP/CN/KR."""
    if amap is None:
        return []
    ozam_path = getattr(amap, "source_path", None)
    if ozam_path is not None:
        fast_v = rust_bridge.index_local_voice_lines_fast(Path(files_root), Path(ozam_path))
        if fast_v is not None:
            return fast_v
    audio_dir = Path(files_root) / "Audio"
    if not audio_dir.is_dir():
        return []

    grouped: dict[str, dict] = {}
    for pck in sorted(audio_dir.rglob("*.pck")):
        ak = parse_akpk(pck)
        if ak.get("error"):
            continue
        pck_str = str(pck)
        for e in ak.get("entries") or ():
            if e.get("type") != "Wwise EXT":
                continue
            stem = Path(str(e.get("name") or "")).stem.lower()
            res = amap.get_key(stem, addLang=True)
            if not isinstance(res, list) or len(res) < 2:
                continue
            rel_path, lang = str(res[0] or ""), str(res[1] or "")
            if not rel_path:
                continue
            rel_unix = rel_path.replace("\\", "/").lstrip("/")
            rel_p = Path(rel_unix)
            grp = grouped.get(rel_path.lower())
            if grp is None:
                folder = str(rel_p.parent).replace("\\", "/")
                grp = {
                    "rel_path": rel_path,
                    "stem": rel_p.name or stem,
                    "folder": "" if folder == "." else folder,
                    "langs": {},
                }
                grouped[rel_path.lower()] = grp
            grp["langs"][normalize_voice_lang(lang)] = (
                pck_str,
                int(e.get("offset") or 0),
                int(e.get("size") or 0),
                stem,
            )

    return sorted(grouped.values(), key=lambda d: d["rel_path"].lower())


def _scan_bnk_didx_stream(fh, bnk_off: int, bnk_size: int) -> tuple[int, list[int]]:
    """Seek-read BKHD + DIDX chunks from a `.bnk` inside an open `.pck` stream without reading DATA."""
    if bnk_size < 16:
        return 0, []
    end = bnk_off + bnk_size
    pos = bnk_off
    bank_id = 0
    wem_ids: list[int] = []
    while pos + 8 <= end:
        fh.seek(pos)
        hdr = fh.read(8)
        if len(hdr) < 8:
            break
        tag = hdr[:4]
        chunk_sz = struct.unpack_from("<I", hdr, 4)[0]
        pl_start = pos + 8
        pl_end = min(end, pl_start + chunk_sz)
        if tag == b"BKHD" and pl_end - pl_start >= 8:
            bank_id = struct.unpack_from("<I", fh.read(8), 4)[0]
        elif tag == b"DIDX":
            didx_bytes = fh.read(max(0, min(pl_end - pl_start, 2 * 1024 * 1024)))
            for i in range(len(didx_bytes) // 12):
                wid = struct.unpack_from("<I", didx_bytes, i * 12)[0]
                wem_ids.append(wid)
        elif tag == b"DATA":
            break
        pos = pl_start + chunk_sz
    return bank_id, wem_ids


def index_local_audio_tracks(files_root: Path, amap: OpenZenlessAudioMap | None) -> dict:
    """Single-pass index of Voices (`Wwise EXT`), Music/SFX (`Wwise WEM`), and SoundBanks (`Wwise BNK`)."""
    out: dict[str, list[dict]] = {"voices": [], "music_sfx": [], "soundbanks": []}
    ozam_path = getattr(amap, "source_path", None) if amap is not None else None
    if amap is None or ozam_path is not None:
        fast_t = rust_bridge.index_local_audio_tracks_fast(Path(files_root), Path(ozam_path) if ozam_path else None)
        if fast_t is not None:
            return fast_t
    audio_dir = Path(files_root) / "Audio"
    if not audio_dir.is_dir():
        return out

    voices_grouped: dict[str, dict] = {}
    music_sfx: list[dict] = []
    soundbanks: list[dict] = []

    for pck in sorted(audio_dir.rglob("*.pck")):
        ak = parse_akpk(pck)
        if ak.get("error"):
            continue
        pck_str = str(pck)
        bnk_entries: list[dict] = []
        for e in ak.get("entries") or ():
            etype = e.get("type")
            stem = Path(str(e.get("name") or "")).stem.lower()
            off = int(e.get("offset") or 0)
            sz = int(e.get("size") or 0)
            if etype == "Wwise EXT":
                if amap is None:
                    continue
                res = amap.get_key(stem, addLang=True)
                if not isinstance(res, list) or len(res) < 2:
                    continue
                rel_path, lang = str(res[0] or ""), str(res[1] or "")
                if not rel_path:
                    continue
                rel_unix = rel_path.replace("\\", "/").lstrip("/")
                rel_p = Path(rel_unix)
                grp = voices_grouped.get(rel_path.lower())
                if grp is None:
                    folder = str(rel_p.parent).replace("\\", "/")
                    grp = {
                        "rel_path": rel_path,
                        "stem": rel_p.name or stem,
                        "folder": "" if folder == "." else folder,
                        "langs": {},
                    }
                    voices_grouped[rel_path.lower()] = grp
                grp["langs"][normalize_voice_lang(lang)] = (pck_str, off, sz, stem)
            elif etype == "Wwise WEM":
                res = amap.get_key(stem, addLang=True) if amap is not None else None
                rel_path = str(res[0]) if (isinstance(res, list) and res and res[0]) else f"{pck.stem}/{stem}"
                lang = str(res[1]) if (isinstance(res, list) and len(res) > 1 and res[1]) else "SFX"
                rel_unix = rel_path.replace("\\", "/").lstrip("/")
                rel_p = Path(rel_unix)
                folder = str(rel_p.parent).replace("\\", "/")
                music_sfx.append({
                    "id": f"{pck.stem}:{stem}",
                    "name": rel_p.name or stem,
                    "rel_path": rel_path,
                    "folder": "" if folder == "." else folder,
                    "lang": lang,
                    "pck_path": pck_str,
                    "offset": off,
                    "size": sz,
                    "stem": stem,
                })
            elif etype == "Wwise BNK":
                bnk_entries.append(e)

        if bnk_entries:
            try:
                with pck.open("rb") as fh:
                    for be in bnk_entries:
                        boff = int(be.get("offset") or 0)
                        bsz = int(be.get("size") or 0)
                        bank_id, wem_ids = _scan_bnk_didx_stream(fh, boff, bsz)
                        ev_names: list[str] = []
                        if amap is not None:
                            for wid in wem_ids[:40]:
                                hit = amap.get_key(str(wid), addLang=False)
                                if hit:
                                    ev_names.append(str(hit).replace("\\", "/"))
                        soundbanks.append({
                            "id": f"{pck.stem}:{be['id']}.bnk",
                            "name": str(be.get("name") or f"{be['id']}.bnk"),
                            "bank_id": str(bank_id or be.get("id") or ""),
                            "pck_path": pck_str,
                            "offset": boff,
                            "size": bsz,
                            "wem_ids": wem_ids[:200],
                            "wem_count": len(wem_ids),
                            "event_names": ev_names[:12],
                        })
            except OSError:
                pass

    out["voices"] = sorted(voices_grouped.values(), key=lambda d: d["rel_path"].lower())
    out["music_sfx"] = sorted(music_sfx, key=lambda d: (d["rel_path"].lower(), d["id"]))
    out["soundbanks"] = sorted(soundbanks, key=lambda d: d["id"].lower())
    return out
