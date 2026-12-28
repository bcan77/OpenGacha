"""Honkai: Star Rail (`openhkrpg`) asset exporters powered by `opengacha-rs --game hsr`."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from openzenless import config as _base_cfg, rust_bridge
from . import indexer as hsr_idx


def _emit(log_cb: Callable[[str], None] | None, msg: str) -> None:
    if log_cb is not None:
        log_cb(msg)


def resolve_hsr_asb_dir(game_root: Path) -> Path | None:
    return hsr_idx._discover_asb_dir(Path(game_root))


def safe_stem(entry: dict) -> str:
    raw = str(entry.get("display") or entry.get("key") or "asset").strip()
    out = "".join(ch if (ch.isalnum() or ch in ("_", "-", ".")) else "_" for ch in raw)
    out = out.strip("_.") or "asset"
    while "__" in out:
        out = out.replace("__", "_")
    return out


def entry_export_dir(export_root: Path, entry: dict) -> Path:
    cat = str(entry.get("category") or "Other").strip() or "Other"
    return Path(export_root) / cat / safe_stem(entry)


def entry_expected_glb(export_root: Path, entry: dict) -> Path:
    d = entry_export_dir(export_root, entry)
    return d / f"{safe_stem(entry)}.glb"


def is_entry_exported(export_root: Path, entry: dict) -> bool:
    d = entry_export_dir(export_root, entry)
    if not d.is_dir():
        return False
    glb = entry_expected_glb(export_root, entry)
    if glb.is_file() and glb.stat().st_size > 0:
        return True
    try:
        return any(d.rglob("*.png")) or any(d.rglob("*.glb")) or any(d.rglob("*.wav"))
    except OSError:
        return False


def find_prefab_filter_for_entry(entry: dict, raw_jsonl: Path | None = None) -> str:
    """Locate the best root prefab/zone filter (e.g. `Art_Acheron_00` or `n101`) for an HSR entry."""
    explicit = str(entry.get("filter") or "").strip()
    if explicit:
        return explicit
    key = str(entry.get("key") or "").lower().replace("\\", "/")
    if not key:
        return ""
    # Fast heuristic for standard playable avatars: assets/asbres/characters/avatar/<name>/avatar_00
    parts = key.split("/")
    if len(parts) >= 6 and parts[2] == "characters" and parts[3] == "avatar":
        char_tok = parts[4]
        var_tok = parts[5]
        suffix = var_tok.split("_")[-1] if "_" in var_tok else "00"
        cand = f"Art_{char_tok.title()}_{suffix}"
        # Confirm against raw JSONL if available
        jp = Path(raw_jsonl) if raw_jsonl else hsr_idx.HSR_RAW_INDEX_PATH
        if jp.is_file():
            try:
                needle = f"{key}/"
                best_prefab = ""
                best_model = ""
                with jp.open("r", encoding="utf-8", errors="replace") as fh:
                    for ln in fh:
                        if needle not in ln.lower() or '"type":"GameObject"' not in ln:
                            continue
                        r = json.loads(ln)
                        nm = str(r.get("name") or "")
                        rk = str(r.get("key") or "").lower()
                        if rk.endswith(".prefab") and nm.lower().startswith("art_"):
                            best_prefab = nm
                            break
                        if rk.endswith(".prefab") and not best_prefab:
                            best_prefab = nm
                        if "model_chara" in rk and not best_model:
                            best_model = nm
                if best_prefab:
                    return best_prefab
                if best_model:
                    return best_model
            except Exception:
                pass
        return cand
    return ""


def _resolve_block_paths(game_root: Path, block_names: list[str]) -> list[Path]:
    asb_dir = resolve_hsr_asb_dir(game_root)
    if asb_dir is None:
        return []
    out: list[Path] = []
    seen: set[Path] = set()
    for b in block_names:
        if not b:
            continue
        p = Path(b)
        if not p.is_absolute():
            p = asb_dir / b
        if p.is_file() and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _resolve_emotion_block_paths(game_root: Path, entry: dict) -> list[Path]:
    """Locate HSR facial/emotion clip `.block` files matching a character entry (e.g. `acheron_00`)."""
    key = str(entry.get("key") or "").lower().replace("\\", "/")
    parts = key.split("/")
    if len(parts) < 6 or parts[2] != "characters" or parts[3] != "avatar":
        return []
    char_tok = parts[4]
    var_tok = parts[5]
    suffix = var_tok.split("_")[-1] if "_" in var_tok else "00"
    doc = hsr_idx.load_hsr_asset_map()
    if isinstance(doc, dict) and isinstance(doc.get("emotion_blocks"), dict):
        pre = doc["emotion_blocks"].get(f"{char_tok}_{suffix}")
        if isinstance(pre, list) and pre:
            return _resolve_block_paths(game_root, [str(x) for x in pre if x])
    needles = (
        f"characters/emotionclip/avatar/{char_tok}_{suffix}/",
        f"characters/emotion/avatar/{char_tok}_{suffix}/",
    )
    jp = hsr_idx.HSR_RAW_INDEX_PATH
    blk_names: list[str] = []
    seen_n: set[str] = set()
    if jp.is_file():
        try:
            with jp.open("r", encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    low = ln.lower()
                    if any(nd in low for nd in needles) and '"type":"animationclip"' in low:
                        rec = json.loads(ln)
                        bn = str(rec.get("blk") or rec.get("block") or "")
                        if bn and bn not in seen_n:
                            seen_n.add(bn)
                            blk_names.append(bn)
        except Exception:
            pass
    if not blk_names:
        return []
    return _resolve_block_paths(game_root, blk_names)


_PLAYER_BODY_TYPE_CACHE: dict[tuple[str, int], dict[str, str]] = {}
_PLAYER_PREFAB_RE = re.compile(r"^player_([a-z]+)_([a-z0-9_]+)_([a-z0-9]+)$", re.I)


def _load_player_body_types(raw_jsonl: Path | None = None) -> dict[str, str]:
    """Build a cached map of `char_suffix` -> archetype body type (`lady`, `maid`, ...) from HSR index."""
    if raw_jsonl is None:
        doc = hsr_idx.load_hsr_asset_map()
        if isinstance(doc, dict) and isinstance(doc.get("player_body_types"), dict) and doc["player_body_types"]:
            return {str(k): str(v) for k, v in doc["player_body_types"].items()}
    jp = Path(raw_jsonl) if raw_jsonl else hsr_idx.HSR_RAW_INDEX_PATH
    if not jp.is_file():
        return {}
    try:
        mtime_ns = jp.stat().st_mtime_ns
    except OSError:
        return {}
    cache_key = (str(jp), mtime_ns)
    cached = _PLAYER_BODY_TYPE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    mapping: dict[str, str] = {}
    try:
        with jp.open("r", encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                low = ln.lower()
                if "characterprefabs/player/" not in low or '"type":"gameobject"' not in low:
                    continue
                r = json.loads(ln)
                rk = str(r.get("key") or "").lower()
                if not rk.endswith(".prefab"):
                    continue
                nm = str(r.get("name") or "")
                nml = nm.lower()
                if "_lod" in nml or "phone" in nml:
                    continue
                m = _PLAYER_PREFAB_RE.match(nm)
                if not m:
                    continue
                btype, char_tok, sfx = m.group(1).lower(), m.group(2).lower(), m.group(3).lower()
                mapping[f"{char_tok}_{sfx}"] = btype
                mapping.setdefault(f"{char_tok}_00", btype)
    except Exception:
        return {}
    _PLAYER_BODY_TYPE_CACHE[cache_key] = mapping
    return mapping


def detect_character_body_type(entry: dict, raw_jsonl: Path | None = None) -> str:
    """Return the shared HSR archetype body type (`lady`, `maid`, `lad`, ...) for a playable character."""
    key = str(entry.get("key") or "").lower().replace("\\", "/")
    parts = key.split("/")
    if len(parts) < 6 or parts[2] != "characters" or parts[3] != "avatar":
        return ""
    char_tok = parts[4]
    var_tok = parts[5]
    suffix = var_tok.split("_")[-1] if "_" in var_tok else "00"
    mapping = _load_player_body_types(raw_jsonl)
    return mapping.get(f"{char_tok}_{suffix}") or mapping.get(f"{char_tok}_00", "")


def ensure_hsr_common_anims(
    game_root: Path,
    export_root: Path,
    body_type: str,
    *,
    log_cb: Callable[[str], None] | None = None,
    timeout: int = 360,
    raw_jsonl: Path | None = None,
) -> Path | None:
    """Ensure shared `00_common` archetype core body `.anim` clips are exported and return their dir."""
    bt = str(body_type or "").strip().lower()
    if not bt:
        return None
    common_root = Path(export_root) / "_CommonAnims" / bt
    common_anim_dir = common_root / "AnimationClip"
    if common_anim_dir.is_dir() and any(common_anim_dir.glob("*.anim")):
        return common_anim_dir

    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        return None

    blk_names: list[str] = []
    seen_b: set[str] = set()
    if raw_jsonl is None:
        doc = hsr_idx.load_hsr_asset_map()
        if isinstance(doc, dict) and isinstance(doc.get("common_anim_blocks"), dict):
            pre = doc["common_anim_blocks"].get(bt)
            if isinstance(pre, list) and pre:
                blk_names = [str(x) for x in pre if x]
                seen_b.update(blk_names)
    jp = Path(raw_jsonl) if raw_jsonl else hsr_idx.HSR_RAW_INDEX_PATH
    needle = f"characters/avatar/00_common/animation/{bt}/"
    if not blk_names and jp.is_file():
        try:
            with jp.open("r", encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    low = ln.lower()
                    if needle in low and '"type":"animationclip"' in low:
                        rec = json.loads(ln)
                        bn = str(rec.get("blk") or rec.get("block") or "")
                        if bn and bn not in seen_b:
                            seen_b.add(bn)
                            blk_names.append(bn)
        except Exception:
            pass
    blk_paths = _resolve_block_paths(game_root, blk_names)
    if not blk_paths:
        return None

    common_root.mkdir(parents=True, exist_ok=True)
    bl_file: Path | None = None
    try:
        args = [str(bin_p), "--game", "hsr", "export"]
        if len(blk_paths) == 1:
            args.append(str(blk_paths[0]))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{p}\n")
                bl_file = Path(bf.name)
            args.extend(["--blk-list", str(bl_file)])
        args.extend([
            "--out", str(common_root),
            "--types", "AnimationClip",
            "--group-assets", "bytype",
            "--filter", f"Avatar_{bt.title()}_",
        ])
        _emit(log_cb, f"[HSR] Exporting shared {bt} body animations ({len(blk_paths)} block(s)) -> {common_root}")
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        for ln in (proc.stdout or "").splitlines():
            if ln.strip():
                _emit(log_cb, ln)
        if common_anim_dir.is_dir() and any(common_anim_dir.glob("*.anim")):
            return common_anim_dir
        return None
    finally:
        if bl_file is not None:
            bl_file.unlink(missing_ok=True)


def _write_hsr_meta(dest: Path, entry: dict, body_type: str, common_anim_dir: Path | None) -> None:
    meta = {
        "key": entry.get("key"),
        "display": entry.get("display"),
        "body_type": body_type,
        "common_anims_dir": str(common_anim_dir) if common_anim_dir is not None else "",
    }
    try:
        (dest / "hsr_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except OSError:
        pass


def export_hsr_entry_glb(
    game_root: Path,
    export_root: Path,
    entry: dict,
    *,
    include_animations: bool = True,
    export_textures: bool = True,
    export_materials: bool = True,
    export_shaders: bool = False,
    log_cb: Callable[[str], None] | None = None,
    timeout: int = 360,
) -> tuple[int, Path | None]:
    """Export an indexed HSR entry to a rigged `.glb` (plus optional sidecar assets)."""
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        _emit(log_cb, "[ERROR] OpenGacha Native Engine (opengacha-rs) is not installed.")
        return 1, None

    blk_paths = _resolve_block_paths(game_root, list(entry.get("blocks") or []))
    if not blk_paths:
        _emit(log_cb, f"[ERROR] No .block files found under {game_root} for {entry.get('display')}")
        return 1, None
    is_stage = str(entry.get("category") or "") == "Stages"
    if is_stage:
        include_animations = False
    emo_blks = _resolve_emotion_block_paths(game_root, entry) if include_animations else []
    sc_blk_paths = list(dict.fromkeys([*blk_paths, *emo_blks]))

    dest = entry_export_dir(export_root, entry)
    dest.mkdir(parents=True, exist_ok=True)
    glb_path = entry_expected_glb(export_root, entry)

    prefab_filter = find_prefab_filter_for_entry(entry)
    sidecars: list[str] = []
    if export_textures:
        sidecars.append("Texture2D")
    if export_materials:
        sidecars.append("Material")
    if include_animations:
        sidecars.append("AnimationClip")
    if export_shaders:
        sidecars.append("Shader")

    bl_file: Path | None = None
    try:
        args = [str(bin_p), "--game", "hsr", "export"]
        if len(blk_paths) == 1:
            args.append(str(blk_paths[0]))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{p}\n")
                bl_file = Path(bf.name)
            args.extend(["--blk-list", str(bl_file)])
        # Pass 1: Compact rigged scene GLB (--no-animations; clips export cleanly to AnimationClip/ in Pass 2)
        args.extend(["--out", str(dest), "--scene", "--scene-out", str(glb_path), "--skip-proxies", "--no-animations"])
        if prefab_filter:
            args.extend(["--filter", prefab_filter])

        _emit(
            log_cb,
            f"[HSR] Exporting {entry.get('display')} ({len(blk_paths)} block(s), "
            f"filter={prefab_filter or '<auto>'}) -> {glb_path.name}",
        )
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        for ln in (proc.stdout or "").splitlines():
            if ln.strip():
                _emit(log_cb, ln)

        # Fallback: retry without filter if prefab heuristic didn't match
        if not (proc.returncode == 0 and glb_path.is_file() and glb_path.stat().st_size > 0):
            if prefab_filter and "No exportable meshes" in (proc.stdout or ""):
                _emit(log_cb, f"[HSR] Retrying {entry.get('display')} without --filter...")
                no_filt = []
                skip_next = False
                for a in args:
                    if skip_next:
                        skip_next = False
                        continue
                    if a == "--filter":
                        skip_next = True
                        continue
                    no_filt.append(a)
                proc = subprocess.run(
                    no_filt,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    **_base_cfg.subprocess_no_window_kwargs(),
                )
                for ln in (proc.stdout or "").splitlines():
                    if ln.strip():
                        _emit(log_cb, ln)

        if not (proc.returncode == 0 and glb_path.is_file() and glb_path.stat().st_size > 0):
            return int(proc.returncode or 1), None

        # Pass 2: Export matching sidecars (textures, materials, animations including Emo_* facial clips, shaders)
        if sidecars:
            sc_filter = prefab_filter
            if sc_filter.lower().startswith("art_"):
                sc_filter = sc_filter[4:]
            sc_bl_file: Path | None = None
            try:
                sc_args = [str(bin_p), "--game", "hsr", "export"]
                if len(sc_blk_paths) == 1:
                    sc_args.append(str(sc_blk_paths[0]))
                else:
                    with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                        for p in sc_blk_paths:
                            bf.write(f"{p}\n")
                        sc_bl_file = Path(bf.name)
                    sc_args.extend(["--blk-list", str(sc_bl_file)])
                sc_args.extend(["--out", str(dest), "--types", ",".join(sidecars), "--group-assets", "bytype"])
                if sc_filter:
                    sc_args.extend(["--filter", sc_filter])
                proc_sc = subprocess.run(
                    sc_args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    **_base_cfg.subprocess_no_window_kwargs(),
                )
                for ln in (proc_sc.stdout or "").splitlines():
                    if ln.strip():
                        _emit(log_cb, ln)

                # Fallback: if animations were requested and 0 .anim files matched `sc_filter`,
                # retry using the character base token (e.g. `acheron`) or unfiltered.
                if include_animations:
                    anim_dir = dest / "AnimationClip"
                    has_anims = anim_dir.is_dir() and any(anim_dir.glob("*.anim"))
                    if not has_anims:
                        key_parts = str(entry.get("key") or "").lower().replace("\\", "/").split("/")
                        base_tok = key_parts[4] if len(key_parts) >= 5 and key_parts[2] == "characters" else ""
                        retry_filts = []
                        if base_tok and base_tok.lower() != sc_filter.lower():
                            retry_filts.append(base_tok)
                        retry_filts.append("")
                        for rf in retry_filts:
                            _emit(log_cb, f"[HSR] Retrying AnimationClip export for {entry.get('display')} (filter={rf or '<all>'})...")
                            an_args = [str(bin_p), "--game", "hsr", "export"]
                            if sc_bl_file is not None:
                                an_args.extend(["--blk-list", str(sc_bl_file)])
                            else:
                                an_args.append(str(sc_blk_paths[0]))
                            an_args.extend(["--out", str(dest), "--types", "AnimationClip", "--group-assets", "bytype"])
                            if rf:
                                an_args.extend(["--filter", rf])
                            proc_an = subprocess.run(
                                an_args,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                text=True,
                                encoding="utf-8",
                                errors="replace",
                                timeout=timeout,
                                **_base_cfg.subprocess_no_window_kwargs(),
                            )
                            for ln in (proc_an.stdout or "").splitlines():
                                if ln.strip():
                                    _emit(log_cb, ln)
                            if anim_dir.is_dir() and any(anim_dir.glob("*.anim")):
                                break
            finally:
                if sc_bl_file is not None:
                    sc_bl_file.unlink(missing_ok=True)
        if include_animations:
            body_type = detect_character_body_type(entry)
            if body_type:
                common_dir = ensure_hsr_common_anims(
                    game_root, export_root, body_type, log_cb=log_cb, timeout=timeout,
                )
                _write_hsr_meta(dest, entry, body_type, common_dir)
        return 0, glb_path
    finally:
        if bl_file is not None:
            bl_file.unlink(missing_ok=True)


def export_hsr_entry_animations_only(
    game_root: Path,
    export_root: Path,
    entry: dict,
    *,
    log_cb: Callable[[str], None] | None = None,
    timeout: int = 360,
) -> tuple[int, Path | None]:
    """Export all decompressed Unity `.anim` clips for an indexed HSR entry."""
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        _emit(log_cb, "[ERROR] OpenGacha Native Engine (opengacha-rs) is not installed.")
        return 1, None
    blk_paths = _resolve_block_paths(game_root, list(entry.get("blocks") or []))
    if not blk_paths:
        _emit(log_cb, f"[ERROR] No .block files found under {game_root} for {entry.get('display')}")
        return 1, None
    emo_blks = _resolve_emotion_block_paths(game_root, entry)
    blk_paths = list(dict.fromkeys([*blk_paths, *emo_blks]))

    dest = entry_export_dir(export_root, entry)
    dest.mkdir(parents=True, exist_ok=True)
    prefab_filter = find_prefab_filter_for_entry(entry)
    sc_filter = prefab_filter[4:] if prefab_filter.lower().startswith("art_") else prefab_filter
    key_parts = str(entry.get("key") or "").lower().replace("\\", "/").split("/")
    base_tok = key_parts[4] if len(key_parts) >= 5 and key_parts[2] == "characters" else ""

    bl_file: Path | None = None
    try:
        if len(blk_paths) > 1:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{p}\n")
                bl_file = Path(bf.name)
        for rf in ([sc_filter] if sc_filter else []) + ([base_tok] if base_tok and base_tok.lower() != sc_filter.lower() else []) + [""]:
            args = [str(bin_p), "--game", "hsr", "export"]
            if bl_file is not None:
                args.extend(["--blk-list", str(bl_file)])
            else:
                args.append(str(blk_paths[0]))
            args.extend(["--out", str(dest), "--types", "AnimationClip", "--group-assets", "bytype"])
            if rf:
                args.extend(["--filter", rf])
            _emit(log_cb, f"[HSR] Exporting AnimationClip for {entry.get('display')} (filter={rf or '<all>'}) -> {dest}")
            proc = subprocess.run(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                **_base_cfg.subprocess_no_window_kwargs(),
            )
            for ln in (proc.stdout or "").splitlines():
                if ln.strip():
                    _emit(log_cb, ln)
            anim_dir = dest / "AnimationClip"
            if proc.returncode == 0 and anim_dir.is_dir() and any(anim_dir.glob("*.anim")):
                body_type = detect_character_body_type(entry)
                if body_type:
                    common_dir = ensure_hsr_common_anims(
                        game_root, export_root, body_type, log_cb=log_cb, timeout=timeout,
                    )
                    _write_hsr_meta(dest, entry, body_type, common_dir)
                return 0, anim_dir
        body_type = detect_character_body_type(entry)
        if body_type:
            common_dir = ensure_hsr_common_anims(
                game_root, export_root, body_type, log_cb=log_cb, timeout=timeout,
            )
            _write_hsr_meta(dest, entry, body_type, common_dir)
        return 0, dest
    finally:
        if bl_file is not None:
            bl_file.unlink(missing_ok=True)


def export_hsr_audio_pck(
    pck_path: Path,
    export_root: Path,
    *,
    decode_wav: bool = True,
    extract_bnk: bool = True,
    workers: int = 1,
    log_cb: Callable[[str], None] | None = None,
    game_root: Path | None = None,
) -> int:
    """Unpack an HSR Wwise `.pck` archive using OpenGacha's shared Wwise extractor."""
    from openzenless.exporters import export_audio_pck

    return int(
        export_audio_pck(
            Path(pck_path),
            Path(export_root) / "Audio",
            use_wwise_map=False,
            decode_wav=decode_wav,
            extract_bnk=extract_bnk,
            workers=workers,
            log_cb=log_cb,
            game_root=game_root,
        )
    )


def export_hsr_entry_assets(
    game_root: Path,
    export_root: Path,
    entry: dict,
    *,
    asset_types: str = "Texture2D,Material,Sprite",
    log_cb: Callable[[str], None] | None = None,
    timeout: int = 360,
) -> tuple[int, Path | None]:
    """Export sidecar textures/sprites/materials/shaders/animations for an HSR entry."""
    bin_p = rust_bridge.find_rust_bin()
    if bin_p is None:
        _emit(log_cb, "[ERROR] OpenGacha Native Engine (opengacha-rs) is not installed.")
        return 1, None

    blk_paths = _resolve_block_paths(game_root, list(entry.get("blocks") or []))
    if not blk_paths:
        _emit(log_cb, f"[ERROR] No .block files found under {game_root} for {entry.get('display')}")
        return 1, None

    dest = entry_export_dir(export_root, entry)
    dest.mkdir(parents=True, exist_ok=True)
    bl_file: Path | None = None
    try:
        args = [str(bin_p), "--game", "hsr", "export"]
        if len(blk_paths) == 1:
            args.append(str(blk_paths[0]))
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".blklist", delete=False, encoding="utf-8") as bf:
                for p in blk_paths:
                    bf.write(f"{p}\n")
                bl_file = Path(bf.name)
            args.extend(["--blk-list", str(bl_file)])
        args.extend(["--out", str(dest), "--types", asset_types, "--group-assets", "bytype"])
        _emit(log_cb, f"[HSR] Exporting [{asset_types}] for {entry.get('display')} -> {dest}")
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_base_cfg.subprocess_no_window_kwargs(),
        )
        for ln in (proc.stdout or "").splitlines():
            if ln.strip():
                _emit(log_cb, ln)
        return int(proc.returncode), dest if proc.returncode == 0 else None
    finally:
        if bl_file is not None:
            bl_file.unlink(missing_ok=True)
