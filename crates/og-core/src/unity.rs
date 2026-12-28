//! Pure-Rust Unity `SerializedFile` (`CAB-*`) parser, ZZZ class readers, and workspace resolver.

use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;

use rayon::prelude::*;

use crate::bundle::{parse_any_bundle, BundleContainer};
use crate::game::GameProfile;
use crate::{OgError as OzError, Result};

/// Minimal Unity `PPtr<T>` reference across or within `SerializedFile`s.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct PPtr {
    pub file_id: i32,
    pub path_id: i64,
}

impl PPtr {
    #[inline]
    pub fn is_null(self) -> bool {
        self.path_id == 0
    }
}

/// Unity external `.resS` / `.resource` stream slice pointer.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct StreamingInfo {
    pub offset: u64,
    pub size: u32,
    pub path: String,
}

/// Parsed `SerializedType` metadata entry including its 128-bit `m_OldTypeHash`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SerializedType {
    pub class_id: i32,
    pub is_stripped: bool,
    pub script_type_index: i16,
    pub script_id: [u8; 16],
    pub old_type_hash: [u8; 16],
}

impl SerializedType {
    pub fn old_type_hash_hex(&self) -> String {
        let mut out = String::with_capacity(32);
        for b in self.old_type_hash {
            out.push_str(&format!("{b:02X}"));
        }
        out
    }
}

/// External `SerializedFile` dependency descriptor (`m_Externals`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FileIdentifier {
    pub guid: [u8; 16],
    pub kind: i32,
    pub path_name: String,
    pub file_name: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UnityObjectInfo {
    pub path_id: i64,
    pub byte_start: u64,
    pub byte_size: u32,
    pub type_id: i32,
    pub class_id: i32,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UnityTextAsset {
    pub path_id: i64,
    pub name: String,
    pub data: Vec<u8>,
}

/// Unity `Font` (`class_id == 128`) embedded `.ttf`/`.otf`/`.ttc` payload.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UnityFont {
    pub path_id: i64,
    pub name: String,
    pub data: Vec<u8>,
}

impl UnityFont {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("Font offset out of bounds".into()))?;
        let name = read_named_object_header(&mut r, sf)?;
        let _line_spacing = r.read_f32()?;
        let _default_mat = r.read_pptr(sf.version)?;
        let _font_size = r.read_f32()?;
        let _texture = r.read_pptr(sf.version)?;
        let _ascii_offset = r.read_i32()?;
        let _tracking = r.read_f32()?;
        let _char_spacing = r.read_f32()?;
        let _char_padding = r.read_i32()?;
        let _convert_case = r.read_i32()?;
        let rect_cnt = r.read_i32()?;
        if rect_cnt > 0 {
            let stride = if sf.version_tuple[0] > 5
                || (sf.version_tuple[0] == 5 && sf.version_tuple[1] >= 3)
            {
                44usize
            } else {
                40usize
            };
            r.skip((rect_cnt as usize).saturating_mul(stride))?;
        }
        let kern_cnt = r.read_i32()?;
        if kern_cnt > 0 {
            r.skip((kern_cnt as usize).saturating_mul(8))?;
        }
        let _pixel_scale = r.read_f32()?;
        let data = r.read_u8_array()?;
        Ok(Self {
            path_id: obj.path_id,
            name,
            data,
        })
    }

    pub fn extension(&self) -> &'static str {
        if self.data.starts_with(b"OTTO") {
            "otf"
        } else if self.data.starts_with(b"ttcf") {
            "ttc"
        } else {
            "ttf"
        }
    }
}

#[derive(Debug, Clone)]
pub struct SerializedFile {
    pub version: u32,
    pub unity_version: String,
    pub version_tuple: [u32; 4],
    pub game_profile: GameProfile,
    pub target_platform: i32,
    pub little_endian: bool,
    pub data_offset: u64,
    pub types: Vec<SerializedType>,
    pub class_ids: Vec<i32>,
    pub objects: Vec<UnityObjectInfo>,
    pub externals: Vec<FileIdentifier>,
    object_lookup: HashMap<i64, usize>,
}

/// Endian-aware cursor for decoding Unity objects and `SerializedFile` headers.
pub struct BinReader<'a> {
    buf: &'a [u8],
    pub pos: usize,
    pub little_endian: bool,
    align_origin: usize,
}

impl<'a> BinReader<'a> {
    pub fn new(buf: &'a [u8], little_endian: bool) -> Self {
        Self {
            buf,
            pos: 0,
            little_endian,
            align_origin: 0,
        }
    }

    pub fn with_align_origin(buf: &'a [u8], little_endian: bool, align_origin: usize) -> Self {
        Self {
            buf,
            pos: 0,
            little_endian,
            align_origin: align_origin & 3,
        }
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.buf.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.buf.is_empty()
    }

    #[inline]
    pub fn remaining(&self) -> usize {
        self.buf.len().saturating_sub(self.pos)
    }

    pub fn align4(&mut self) {
        let abs = self.pos + self.align_origin;
        let aligned = (abs + 3) & !3;
        let next = aligned.saturating_sub(self.align_origin);
        self.pos = next.min(self.buf.len());
    }

    pub fn skip(&mut self, n: usize) -> Result<()> {
        let end = self
            .pos
            .checked_add(n)
            .ok_or_else(|| OzError::InvalidFormat("Unity stream offset overflow".into()))?;
        if end > self.buf.len() {
            return Err(OzError::InvalidFormat(format!(
                "Unexpected EOF at {} (need {n} bytes, len {})",
                self.pos,
                self.buf.len()
            )));
        }
        self.pos = end;
        Ok(())
    }

    pub fn read_bytes(&mut self, n: usize) -> Result<&'a [u8]> {
        let end = self
            .pos
            .checked_add(n)
            .ok_or_else(|| OzError::InvalidFormat("Unity read_bytes overflow".into()))?;
        if end > self.buf.len() {
            return Err(OzError::InvalidFormat(format!(
                "Unexpected EOF reading {n} bytes at {} (len {})",
                self.pos,
                self.buf.len()
            )));
        }
        let s = &self.buf[self.pos..end];
        self.pos = end;
        Ok(s)
    }

    pub fn read_u8(&mut self) -> Result<u8> {
        if self.pos >= self.buf.len() {
            return Err(OzError::InvalidFormat("EOF reading u8".into()));
        }
        let v = self.buf[self.pos];
        self.pos += 1;
        Ok(v)
    }

    pub fn read_bool(&mut self) -> Result<bool> {
        Ok(self.read_u8()? != 0)
    }

    pub fn read_u16(&mut self) -> Result<u16> {
        let s = self.read_bytes(2)?;
        let b: [u8; 2] = s.try_into().unwrap();
        Ok(if self.little_endian {
            u16::from_le_bytes(b)
        } else {
            u16::from_be_bytes(b)
        })
    }

    pub fn read_i16(&mut self) -> Result<i16> {
        Ok(self.read_u16()? as i16)
    }

    pub fn read_u32(&mut self) -> Result<u32> {
        let s = self.read_bytes(4)?;
        let b: [u8; 4] = s.try_into().unwrap();
        Ok(if self.little_endian {
            u32::from_le_bytes(b)
        } else {
            u32::from_be_bytes(b)
        })
    }

    pub fn read_i32(&mut self) -> Result<i32> {
        Ok(self.read_u32()? as i32)
    }

    pub fn read_u64(&mut self) -> Result<u64> {
        let s = self.read_bytes(8)?;
        let b: [u8; 8] = s.try_into().unwrap();
        Ok(if self.little_endian {
            u64::from_le_bytes(b)
        } else {
            u64::from_be_bytes(b)
        })
    }

    pub fn read_i64(&mut self) -> Result<i64> {
        Ok(self.read_u64()? as i64)
    }

    pub fn read_f32(&mut self) -> Result<f32> {
        Ok(f32::from_bits(self.read_u32()?))
    }

    pub fn read_vec2(&mut self) -> Result<[f32; 2]> {
        Ok([self.read_f32()?, self.read_f32()?])
    }

    pub fn read_vec3(&mut self) -> Result<[f32; 3]> {
        Ok([self.read_f32()?, self.read_f32()?, self.read_f32()?])
    }

    pub fn read_vec4(&mut self) -> Result<[f32; 4]> {
        Ok([
            self.read_f32()?,
            self.read_f32()?,
            self.read_f32()?,
            self.read_f32()?,
        ])
    }

    pub fn read_mat4(&mut self) -> Result<[f32; 16]> {
        let mut m = [0.0f32; 16];
        for slot in &mut m {
            *slot = self.read_f32()?;
        }
        Ok(m)
    }

    pub fn read_cstr(&mut self) -> Result<String> {
        let start = self.pos;
        let Some(rel_end) = self.buf[start..].iter().position(|&b| b == 0) else {
            return Err(OzError::InvalidFormat(
                "Unterminated C string in SerializedFile".into(),
            ));
        };
        let end = start + rel_end;
        self.pos = end + 1;
        Ok(String::from_utf8_lossy(&self.buf[start..end]).into_owned())
    }

    pub fn read_aligned_string(&mut self) -> Result<String> {
        let raw_len = self.read_i32()?;
        let out = if raw_len > 0 && (raw_len as usize) <= self.remaining() {
            let bytes = self.read_bytes(raw_len as usize)?;
            String::from_utf8_lossy(bytes).into_owned()
        } else {
            String::new()
        };
        self.align4();
        Ok(out)
    }

    pub fn read_u8_array(&mut self) -> Result<Vec<u8>> {
        let len = self.read_i32()?;
        if len <= 0 {
            return Ok(Vec::new());
        }
        Ok(self.read_bytes(len as usize)?.to_vec())
    }

    pub fn read_i16_array(&mut self) -> Result<Vec<i16>> {
        let len = self.read_i32()?;
        if len <= 0 {
            return Ok(Vec::new());
        }
        let n = len as usize;
        if n.saturating_mul(2) > self.remaining() {
            return Err(OzError::InvalidFormat("i16 array exceeds slice".into()));
        }
        let mut out = Vec::with_capacity(n);
        for _ in 0..n {
            out.push(self.read_i16()?);
        }
        Ok(out)
    }

    pub fn read_i32_array(&mut self) -> Result<Vec<i32>> {
        let len = self.read_i32()?;
        if len <= 0 {
            return Ok(Vec::new());
        }
        let n = len as usize;
        if n.saturating_mul(4) > self.remaining() {
            return Err(OzError::InvalidFormat("i32 array exceeds slice".into()));
        }
        let mut out = Vec::with_capacity(n);
        for _ in 0..n {
            out.push(self.read_i32()?);
        }
        Ok(out)
    }

    pub fn read_u32_array(&mut self) -> Result<Vec<u32>> {
        let len = self.read_i32()?;
        if len <= 0 {
            return Ok(Vec::new());
        }
        let n = len as usize;
        if n.saturating_mul(4) > self.remaining() {
            return Err(OzError::InvalidFormat("u32 array exceeds slice".into()));
        }
        let mut out = Vec::with_capacity(n);
        for _ in 0..n {
            out.push(self.read_u32()?);
        }
        Ok(out)
    }

    pub fn read_f32_array(&mut self) -> Result<Vec<f32>> {
        let len = self.read_i32()?;
        if len <= 0 {
            return Ok(Vec::new());
        }
        let n = len as usize;
        if n.saturating_mul(4) > self.remaining() {
            return Err(OzError::InvalidFormat("f32 array exceeds slice".into()));
        }
        let mut out = Vec::with_capacity(n);
        for _ in 0..n {
            out.push(self.read_f32()?);
        }
        Ok(out)
    }

    pub fn read_string_array(&mut self) -> Result<Vec<String>> {
        let len = self.read_i32()?;
        if len <= 0 {
            return Ok(Vec::new());
        }
        let n = len as usize;
        if n.saturating_mul(4) > self.remaining() {
            return Err(OzError::InvalidFormat("string array exceeds slice".into()));
        }
        let mut out = Vec::with_capacity(n);
        for _ in 0..n {
            out.push(self.read_aligned_string()?);
        }
        Ok(out)
    }

    pub fn read_pptr(&mut self, sf_version: u32) -> Result<PPtr> {
        let file_id = self.read_i32()?;
        let path_id = if sf_version < 14 {
            i64::from(self.read_i32()?)
        } else {
            self.read_i64()?
        };
        Ok(PPtr { file_id, path_id })
    }

    pub fn read_streaming_info(&mut self, unity_ver: [u32; 4]) -> Result<StreamingInfo> {
        let offset = if unity_ver[0] >= 2020 {
            self.read_u64()?
        } else {
            u64::from(self.read_u32()?)
        };
        let size = self.read_u32()?;
        let path = self.read_aligned_string()?;
        Ok(StreamingInfo { offset, size, path })
    }
}

/// Skip Unity `Object` + `EditorExtension` base fields when `target_platform == -2` (`NoTarget`).
pub fn read_object_header(r: &mut BinReader<'_>, sf: &SerializedFile) -> Result<()> {
    if sf.target_platform == -2 {
        let _hide_flags = r.read_u32()?;
        let _prefab_parent = r.read_pptr(sf.version)?;
        let _prefab_internal = r.read_pptr(sf.version)?;
    }
    Ok(())
}

/// Skip `Object` + `EditorExtension` base fields and read `NamedObject.m_Name`.
pub fn read_named_object_header(r: &mut BinReader<'_>, sf: &SerializedFile) -> Result<String> {
    read_object_header(r, sf)?;
    r.read_aligned_string()
}

pub fn cab_basename_lower(path: &str) -> String {
    path.rsplit(['/', '\\'])
        .find(|s| !s.is_empty())
        .unwrap_or(path)
        .to_ascii_lowercase()
}

pub fn parse_unity_version_tuple(version_str: &str) -> [u32; 4] {
    let mut parts = [0u32; 4];
    let mut idx = 0usize;
    let mut cur = String::new();
    for ch in version_str.chars() {
        if ch.is_ascii_digit() {
            cur.push(ch);
        } else if !cur.is_empty() {
            if idx < 4 {
                parts[idx] = cur.parse::<u32>().unwrap_or(0);
                idx += 1;
            }
            cur.clear();
        }
    }
    if !cur.is_empty() && idx < 4 {
        parts[idx] = cur.parse::<u32>().unwrap_or(0);
    }
    if parts[0] == 0 {
        [2019, 4, 40, 1]
    } else {
        parts
    }
}

fn skip_type_tree_nodes(cur: &mut BinReader<'_>, version: u32) -> Result<()> {
    let _type_name = cur.read_cstr()?;
    let _field_name = cur.read_cstr()?;
    let _byte_size = cur.read_i32()?;
    if version == 2 {
        let _var_count = cur.read_i32()?;
    }
    if version != 3 {
        let _index = cur.read_i32()?;
    }
    let _type_flags = cur.read_i32()?;
    let _tree_ver = cur.read_i32()?;
    if version != 3 {
        let _meta_flag = cur.read_i32()?;
    }
    let children_count = cur.read_i32()?;
    if children_count < 0 {
        return Err(OzError::InvalidFormat(
            "Negative TypeTree child count".into(),
        ));
    }
    for _ in 0..children_count {
        skip_type_tree_nodes(cur, version)?;
    }
    Ok(())
}

fn read_serialized_type(
    cur: &mut BinReader<'_>,
    version: u32,
    enable_type_tree: bool,
    is_ref_type: bool,
) -> Result<SerializedType> {
    let class_id = cur.read_i32()?;
    let is_stripped = if version >= 16 {
        cur.read_bool()?
    } else {
        false
    };
    let script_type_index = if version >= 17 { cur.read_i16()? } else { -1 };
    let mut script_id = [0u8; 16];
    let mut old_type_hash = [0u8; 16];
    if version >= 13 {
        let has_script_id = if is_ref_type {
            script_type_index >= 0
        } else {
            (version < 16 && class_id < 0) || (version >= 16 && class_id == 114)
        };
        if has_script_id {
            script_id.copy_from_slice(cur.read_bytes(16)?);
        }
        old_type_hash.copy_from_slice(cur.read_bytes(16)?);
    }
    if enable_type_tree {
        if version >= 12 || version == 10 {
            let num_nodes = cur.read_i32()?;
            let str_buf_size = cur.read_i32()?;
            if num_nodes < 0 || str_buf_size < 0 {
                return Err(OzError::InvalidFormat("Negative TypeTreeBlob sizes".into()));
            }
            let node_stride = if version >= 19 { 32usize } else { 24usize };
            cur.skip((num_nodes as usize).saturating_mul(node_stride))?;
            cur.skip(str_buf_size as usize)?;
        } else {
            skip_type_tree_nodes(cur, version)?;
        }
        if version >= 21 {
            if is_ref_type {
                let _ = cur.read_cstr()?;
                let _ = cur.read_cstr()?;
                let _ = cur.read_cstr()?;
            } else {
                let dep_cnt = cur.read_i32()?;
                if dep_cnt < 0 {
                    return Err(OzError::InvalidFormat(
                        "Negative type dependency count".into(),
                    ));
                }
                cur.skip((dep_cnt as usize).saturating_mul(4))?;
            }
        }
    }
    Ok(SerializedType {
        class_id,
        is_stripped,
        script_type_index,
        script_id,
        old_type_hash,
    })
}

/// Map Unity ClassID integers to human-readable class names.
pub fn class_id_name(class_id: i32) -> &'static str {
    match class_id {
        1 => "GameObject",
        4 => "Transform",
        21 => "Material",
        23 => "MeshRenderer",
        28 => "Texture2D",
        33 => "MeshFilter",
        43 => "Mesh",
        48 => "Shader",
        49 => "TextAsset",
        74 => "AnimationClip",
        83 => "AudioClip",
        90 => "Avatar",
        91 => "AnimatorController",
        95 => "Animator",
        104 => "RenderSettings",
        108 => "Light",
        114 => "MonoBehaviour",
        115 => "MonoScript",
        128 => "Font",
        137 => "SkinnedMeshRenderer",
        142 => "AssetBundle",
        198 => "ParticleSystem",
        199 => "ParticleSystemRenderer",
        213 => "Sprite",
        _ => "Object",
    }
}

/// Reverse map from ClassID string name (case-insensitive) to integer ClassID.
pub fn class_id_from_name(name: &str) -> Option<i32> {
    match name.trim().to_ascii_lowercase().as_str() {
        "gameobject" => Some(1),
        "transform" => Some(4),
        "material" => Some(21),
        "meshrenderer" => Some(23),
        "texture2d" => Some(28),
        "meshfilter" => Some(33),
        "mesh" => Some(43),
        "shader" => Some(48),
        "textasset" => Some(49),
        "animationclip" => Some(74),
        "audioclip" => Some(83),
        "avatar" => Some(90),
        "animatorcontroller" => Some(91),
        "animator" => Some(95),
        "rendersettings" => Some(104),
        "light" => Some(108),
        "monobehaviour" => Some(114),
        "monoscript" => Some(115),
        "font" => Some(128),
        "skinnedmeshrenderer" => Some(137),
        "assetbundle" => Some(142),
        "particlesystem" => Some(198),
        "particlesystemrenderer" => Some(199),
        "sprite" => Some(213),
        _ => None,
    }
}

impl SerializedFile {
    /// Parse a decompressed Unity `SerializedFile` (`CAB-*`) table of contents.
    pub fn parse(raw: &[u8]) -> Result<Self> {
        Self::parse_with_profile(raw, GameProfile::Auto)
    }

    /// Parse a decompressed Unity `SerializedFile` (`CAB-*`) tagged with its `GameProfile`.
    pub fn parse_with_profile(raw: &[u8], game_profile: GameProfile) -> Result<Self> {
        let mut cur = BinReader::new(raw, false); // Header is big-endian
        let mut metadata_size = cur.read_u32()?;
        let mut file_size = u64::from(cur.read_u32()?);
        let version = cur.read_u32()?;
        let mut data_offset = u64::from(cur.read_u32()?);

        let file_endianess = if version >= 9 {
            let e = cur.read_u8()?;
            cur.skip(3)?;
            e
        } else {
            if (metadata_size as u64) > file_size || file_size > raw.len() as u64 {
                return Err(OzError::InvalidFormat(
                    "Invalid legacy SerializedFile header".into(),
                ));
            }
            cur.pos = (file_size - u64::from(metadata_size)) as usize;
            cur.read_u8()?
        };

        if version >= 22 {
            metadata_size = cur.read_u32()?;
            let fs_i = cur.read_i64()?;
            let do_i = cur.read_i64()?;
            let _unknown = cur.read_i64()?;
            if fs_i < 0 || do_i < 0 {
                return Err(OzError::InvalidFormat("Negative v22 header offsets".into()));
            }
            file_size = fs_i as u64;
            data_offset = do_i as u64;
        }
        let _ = (metadata_size, file_size);

        let little_endian = file_endianess == 0;
        cur.little_endian = little_endian;

        let unity_version = if version >= 7 {
            cur.read_cstr()?
        } else {
            "2.5.0f5".to_string()
        };
        let version_tuple = parse_unity_version_tuple(&unity_version);
        let target_platform = if version >= 8 { cur.read_i32()? } else { -1 };
        let enable_type_tree = if version >= 13 {
            cur.read_bool()?
        } else {
            true
        };

        let type_count = cur.read_i32()?;
        if type_count < 0 {
            return Err(OzError::InvalidFormat(
                "Negative SerializedFile type count".into(),
            ));
        }
        let mut types = Vec::with_capacity(type_count as usize);
        let mut class_ids = Vec::with_capacity(type_count as usize);
        for _ in 0..type_count {
            let st = read_serialized_type(&mut cur, version, enable_type_tree, false)?;
            class_ids.push(st.class_id);
            types.push(st);
        }

        let big_id_enabled = if (7..14).contains(&version) {
            cur.read_i32()?
        } else {
            0
        };

        let object_count = cur.read_i32()?;
        if object_count < 0 {
            return Err(OzError::InvalidFormat(
                "Negative SerializedFile object count".into(),
            ));
        }
        let mut objects = Vec::with_capacity(object_count as usize);
        let mut object_lookup = HashMap::with_capacity(object_count as usize);
        for i in 0..object_count as usize {
            let path_id = if big_id_enabled != 0 {
                cur.read_i64()?
            } else if version < 14 {
                i64::from(cur.read_i32()?)
            } else {
                cur.align4();
                cur.read_i64()?
            };

            let rel_start = if version >= 22 {
                let bs = cur.read_i64()?;
                if bs < 0 {
                    return Err(OzError::InvalidFormat("Negative object byteStart".into()));
                }
                bs as u64
            } else {
                u64::from(cur.read_u32()?)
            };
            let byte_start = data_offset.saturating_add(rel_start);
            let byte_size = cur.read_u32()?;
            let type_id = cur.read_i32()?;

            let class_id = if version < 16 {
                let _legacy_cls = cur.read_u16()?;
                type_id
            } else {
                class_ids.get(type_id as usize).copied().unwrap_or(type_id)
            };

            if version < 11 {
                let _is_destroyed = cur.read_u16()?;
            }
            if (11..17).contains(&version) {
                let _script_type_idx = cur.read_i16()?;
            }
            if version == 15 || version == 16 {
                let _stripped = cur.read_u8()?;
            }

            object_lookup.insert(path_id, i);
            objects.push(UnityObjectInfo {
                path_id,
                byte_start,
                byte_size,
                type_id,
                class_id,
            });
        }

        // Script types + externals (optional if truncated test fixtures omit trailer)
        let mut externals = Vec::new();
        if version >= 11 && cur.remaining() >= 4 {
            if let Ok(script_cnt) = cur.read_i32() {
                if script_cnt >= 0 {
                    for _ in 0..script_cnt {
                        let Ok(_) = cur.read_i32() else { break };
                        if version < 14 {
                            if cur.skip(4).is_err() {
                                break;
                            }
                        } else {
                            cur.align4();
                            if cur.skip(8).is_err() {
                                break;
                            }
                        }
                    }
                }
            }
        }
        if cur.remaining() >= 4 {
            if let Ok(ext_cnt) = cur.read_i32() {
                if (0..100_000).contains(&ext_cnt) {
                    externals.reserve(ext_cnt as usize);
                    for _ in 0..ext_cnt {
                        if version >= 6 && cur.read_cstr().is_err() {
                            break;
                        }
                        let mut guid = [0u8; 16];
                        let mut kind = 0;
                        if version >= 5 {
                            let Ok(g) = cur.read_bytes(16) else { break };
                            guid.copy_from_slice(g);
                            let Ok(k) = cur.read_i32() else { break };
                            kind = k;
                        }
                        let Ok(path_name) = cur.read_cstr() else {
                            break;
                        };
                        let file_name = cab_basename_lower(&path_name);
                        externals.push(FileIdentifier {
                            guid,
                            kind,
                            path_name,
                            file_name,
                        });
                    }
                }
            }
        }

        Ok(Self {
            version,
            unity_version,
            version_tuple,
            game_profile,
            target_platform,
            little_endian,
            data_offset,
            types,
            class_ids,
            objects,
            externals,
            object_lookup,
        })
    }

    /// Returns true when this `SerializedFile` uses Zenless Zone Zero's Unity 2019.4.40f1+ layout.
    #[inline]
    pub fn is_zzz(&self) -> bool {
        match self.game_profile {
            GameProfile::ZenlessZoneZero => true,
            GameProfile::HonkaiStarRail
            | GameProfile::GenshinImpact
            | GameProfile::HonkaiImpact3
            | GameProfile::ArknightsEndfield
            | GameProfile::UnityGeneric => false,
            GameProfile::Auto => {
                self.version_tuple[0] >= 2020
                    || (self.version_tuple[0] == 2019
                        && self.version_tuple[1] == 4
                        && self.version_tuple[2] >= 40)
            }
        }
    }

    /// Returns true when this `SerializedFile` uses Honkai: Star Rail's Unity 2019.4.34f1 layout.
    #[inline]
    pub fn is_hsr(&self) -> bool {
        match self.game_profile {
            GameProfile::HonkaiStarRail => true,
            GameProfile::ZenlessZoneZero
            | GameProfile::GenshinImpact
            | GameProfile::HonkaiImpact3
            | GameProfile::ArknightsEndfield
            | GameProfile::UnityGeneric => false,
            GameProfile::Auto => {
                self.version_tuple[0] == 2019
                    && self.version_tuple[1] == 4
                    && self.version_tuple[2] < 40
            }
        }
    }

    /// Returns true when this `SerializedFile` uses Arknights: Endfield's Unity 2021.3.x layout.
    #[inline]
    pub fn is_endfield(&self) -> bool {
        matches!(self.game_profile, GameProfile::ArknightsEndfield)
    }

    #[cfg(test)]
    pub(crate) fn for_unit_test(
        version: u32,
        version_tuple: [u32; 4],
        game_profile: GameProfile,
        class_id: i32,
        byte_size: usize,
    ) -> Self {
        Self {
            version,
            unity_version: format!(
                "{}.{}.{}f1",
                version_tuple[0], version_tuple[1], version_tuple[2]
            ),
            version_tuple,
            game_profile,
            target_platform: 19,
            little_endian: true,
            data_offset: 0,
            types: Vec::new(),
            class_ids: vec![class_id],
            objects: vec![UnityObjectInfo {
                path_id: 1,
                byte_start: 0,
                byte_size: byte_size as u32,
                type_id: 0,
                class_id,
            }],
            externals: Vec::new(),
            object_lookup: HashMap::from([(1, 0)]),
        }
    }

    #[inline]
    pub fn object_by_path_id(&self, path_id: i64) -> Option<&UnityObjectInfo> {
        self.object_lookup
            .get(&path_id)
            .and_then(|&idx| self.objects.get(idx))
    }

    #[inline]
    pub fn object_slice<'a>(&self, raw: &'a [u8], obj: &UnityObjectInfo) -> Option<&'a [u8]> {
        let start = usize::try_from(obj.byte_start).ok()?;
        let end = start.checked_add(obj.byte_size as usize)?;
        raw.get(start..end)
    }

    pub fn object_reader<'a>(&self, raw: &'a [u8], obj: &UnityObjectInfo) -> Option<BinReader<'a>> {
        let slice = self.object_slice(raw, obj)?;
        Some(BinReader::new(slice, self.little_endian))
    }

    pub fn type_hash_matches(&self, obj: &UnityObjectInfo, hex_hashes: &[&str]) -> bool {
        let st = if self.version >= 16 {
            self.types.get(obj.type_id as usize)
        } else {
            self.types.iter().find(|t| t.class_id == obj.type_id)
        };
        let Some(t) = st else {
            return false;
        };
        let hx = t.old_type_hash_hex();
        hex_hashes
            .iter()
            .any(|&cand| cand.eq_ignore_ascii_case(&hx))
    }

    /// Best-effort read of a Unity object's `m_Name` field (`NamedObject`, `GameObject`, or `MonoBehaviour`).
    pub fn read_object_name(&self, raw: &[u8], obj: &UnityObjectInfo) -> Option<String> {
        let mut r = self.object_reader(raw, obj)?;
        read_object_header(&mut r, self).ok()?;
        match obj.class_id {
            21 | 28 | 43 | 48 | 49 | 74 | 83 | 90 | 91 | 115 | 128 | 142 | 213 => {
                let name = r.read_aligned_string().ok()?;
                (!name.is_empty()).then_some(name)
            }
            1 => {
                let comp_cnt = r.read_i32().ok()?;
                if !(0..65_536).contains(&comp_cnt) {
                    return None;
                }
                for _ in 0..comp_cnt {
                    if self.version < 14 && (self.version == 5 && self.target_platform == -2) {
                        let _ = r.read_i32().ok()?;
                    }
                    let _ = r.read_pptr(self.version).ok()?;
                }
                let _layer = r.read_i32().ok()?;
                let name = r.read_aligned_string().ok()?;
                (!name.is_empty()).then_some(name)
            }
            114 => {
                let _go = r.read_pptr(self.version).ok()?;
                let _enabled = r.read_bool().ok()?;
                r.align4();
                let _script = r.read_pptr(self.version).ok()?;
                let name = r.read_aligned_string().ok()?;
                (!name.is_empty()).then_some(name)
            }
            _ => None,
        }
    }

    /// Parse a single `TextAsset` (`class_id == 49`) object without scanning the whole CAB.
    pub fn parse_text_asset(&self, raw: &[u8], obj: &UnityObjectInfo) -> Option<UnityTextAsset> {
        if obj.class_id != 49 {
            return None;
        }
        let mut r = self.object_reader(raw, obj)?;
        let name = read_named_object_header(&mut r, self).ok()?;
        let data = r.read_u8_array().ok()?;
        Some(UnityTextAsset {
            path_id: obj.path_id,
            name,
            data,
        })
    }

    /// Extract all `TextAsset` (`class_id == 49`) payloads from the backing `SerializedFile` bytes.
    pub fn extract_text_assets(&self, raw: &[u8]) -> Vec<UnityTextAsset> {
        let mut out = Vec::new();
        for obj in &self.objects {
            if let Some(ta) = self.parse_text_asset(raw, obj) {
                out.push(ta);
            }
        }
        out
    }
}

/// Unity `AssetBundle` (`class_id == 142`) asset-path mapping table.
#[derive(Debug, Clone)]
pub struct UnityAssetBundle {
    pub name: String,
    pub preload_table: Vec<PPtr>,
    pub container: Vec<(String, PPtr)>,
    pub container_entries: Vec<(String, i32, i32, PPtr)>,
}

impl UnityAssetBundle {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("AssetBundle offset out of bounds".into()))?;
        let name = read_named_object_header(&mut r, sf)?;
        if sf.is_endfield() {
            let _path_flags = r.read_i32()?;
        }
        let preload_cnt = r.read_i32()?;
        let safe_preload = preload_cnt.max(0) as usize;
        let mut preload_table = Vec::with_capacity(safe_preload.min(65_536));
        for _ in 0..safe_preload {
            preload_table.push(r.read_pptr(sf.version)?);
        }
        let cnt = r.read_i32()?;
        let safe_cnt = cnt.max(0) as usize;
        let mut container = Vec::with_capacity(safe_cnt.min(65_536));
        let mut container_entries = Vec::with_capacity(safe_cnt.min(65_536));
        for _ in 0..safe_cnt {
            let key = r.read_aligned_string()?;
            let preload_index = r.read_i32()?;
            let preload_size = r.read_i32()?;
            let asset = r.read_pptr(sf.version)?;
            container.push((key.clone(), asset));
            container_entries.push((key, preload_index, preload_size, asset));
        }
        Ok(Self {
            name,
            preload_table,
            container,
            container_entries,
        })
    }
}

/// Unity `Animator` (`class_id == 95`) minimal header exposing its owning `GameObject`.
#[derive(Debug, Clone, Copy)]
pub struct UnityAnimator {
    pub game_object: PPtr,
}

impl UnityAnimator {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("Animator offset out of bounds".into()))?;
        read_object_header(&mut r, sf)?;
        let game_object = r.read_pptr(sf.version)?;
        Ok(Self { game_object })
    }
}

/// Unity `MonoScript` (`class_id == 115`) minimal metadata for script resolution.
#[derive(Debug, Clone)]
pub struct UnityMonoScript {
    pub name: String,
    pub class_name: String,
}

impl UnityMonoScript {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("MonoScript offset out of bounds".into()))?;
        let name = read_named_object_header(&mut r, sf)?;
        if sf.version_tuple[0] > 3 || (sf.version_tuple[0] == 3 && sf.version_tuple[1] >= 4) {
            let _exec_order = r.read_i32()?;
        }
        if sf.version_tuple[0] >= 5 {
            // PropertiesHash (16 bytes)
            r.skip(16)?;
        } else {
            let _prop_hash = r.read_u32()?;
        }
        let class_name = r.read_aligned_string().unwrap_or_default();
        Ok(Self { name, class_name })
    }
}

/// Unity `MonoBehaviour` (`class_id == 114`) header plus raw custom payload slice offset.
#[derive(Debug, Clone)]
pub struct UnityMonoBehaviourHeader {
    pub game_object: PPtr,
    pub enabled: bool,
    pub script: PPtr,
    pub name: String,
    pub raw_offset: usize,
}

impl UnityMonoBehaviourHeader {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("MonoBehaviour offset out of bounds".into()))?;
        read_object_header(&mut r, sf)?;
        let game_object = r.read_pptr(sf.version)?;
        let enabled = r.read_bool()?;
        r.align4();
        let script = r.read_pptr(sf.version)?;
        let name = r.read_aligned_string()?;
        let raw_offset = r.pos;
        Ok(Self {
            game_object,
            enabled,
            script,
            name,
            raw_offset,
        })
    }

    pub fn raw_payload<'a>(&self, sf: &SerializedFile, raw: &'a [u8], obj: &UnityObjectInfo) -> &'a [u8] {
        let Some(r) = sf.object_reader(raw, obj) else {
            return &[];
        };
        if self.raw_offset >= r.buf.len() {
            return &[];
        }
        &r.buf[self.raw_offset..]
    }
}

/// Unity `GameObject` (`class_id == 1`).
#[derive(Debug, Clone)]
pub struct UnityGameObject {
    pub name: String,
    pub layer: i32,
    pub is_active: bool,
    pub components: Vec<PPtr>,
}

impl UnityGameObject {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("GameObject offset out of bounds".into()))?;
        read_object_header(&mut r, sf)?;
        let comp_cnt = r.read_i32()?;
        if comp_cnt < 0 {
            return Err(OzError::InvalidFormat("Negative component count".into()));
        }
        let mut components = Vec::with_capacity(comp_cnt as usize);
        for _ in 0..comp_cnt {
            if sf.version_tuple[0] < 5 || (sf.version_tuple[0] == 5 && sf.version_tuple[1] < 5) {
                let _ = r.read_i32()?;
            }
            components.push(r.read_pptr(sf.version)?);
        }
        let layer = r.read_i32()?;
        let name = r.read_aligned_string()?;
        let is_active = if r.remaining() >= 3 {
            let _tag = r.read_u16()?;
            r.read_bool()?
        } else {
            true
        };
        Ok(Self {
            name,
            layer,
            is_active,
            components,
        })
    }
}

/// Unity `Transform` (`class_id == 4`).
#[derive(Debug, Clone)]
pub struct UnityTransform {
    pub game_object: PPtr,
    pub local_rotation: [f32; 4],
    pub local_position: [f32; 3],
    pub local_scale: [f32; 3],
    pub children: Vec<PPtr>,
    pub father: PPtr,
}

impl UnityTransform {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("Transform offset out of bounds".into()))?;
        read_object_header(&mut r, sf)?;
        let game_object = r.read_pptr(sf.version)?;
        let local_rotation = r.read_vec4()?;
        let local_position = r.read_vec3()?;
        let local_scale = r.read_vec3()?;
        let child_cnt = r.read_i32()?;
        if child_cnt < 0 {
            return Err(OzError::InvalidFormat(
                "Negative Transform child count".into(),
            ));
        }
        let mut children = Vec::with_capacity(child_cnt as usize);
        for _ in 0..child_cnt {
            children.push(r.read_pptr(sf.version)?);
        }
        let father = r.read_pptr(sf.version)?;
        Ok(Self {
            game_object,
            local_rotation,
            local_position,
            local_scale,
            children,
            father,
        })
    }
}

/// Unity `MeshFilter` (`class_id == 33`).
#[derive(Debug, Clone)]
pub struct UnityMeshFilter {
    pub game_object: PPtr,
    pub mesh: PPtr,
}

impl UnityMeshFilter {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("MeshFilter offset out of bounds".into()))?;
        read_object_header(&mut r, sf)?;
        let game_object = r.read_pptr(sf.version)?;
        let mesh = r.read_pptr(sf.version)?;
        Ok(Self { game_object, mesh })
    }
}

/// ZZZ custom `NapLODMeshFilter` (unknown class id): MeshFilter layout + LOD mesh list.
/// Layout: `m_GameObject`, `m_Mesh`, `m_LocalReferencePoint(vec3)`, `lodCount(i32)`, `[distance(f32), mesh PPtr]*`.
#[derive(Debug, Clone)]
pub struct UnityNapLodMeshFilter {
    pub game_object: PPtr,
    pub mesh: PPtr,
}

impl UnityNapLodMeshFilter {
    /// Strictly validated probe: returns `None` unless the payload exactly fits the layout.
    pub fn probe(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Option<Self> {
        if matches!(obj.class_id, 1 | 4 | 21 | 23 | 28 | 33 | 43 | 74 | 83 | 114 | 137 | 142) {
            return None;
        }
        let mut r = sf.object_reader(raw, obj)?;
        read_object_header(&mut r, sf).ok()?;
        let game_object = r.read_pptr(sf.version).ok()?;
        if game_object.file_id != 0 || game_object.path_id == 0 {
            return None;
        }
        let go_ok = sf
            .objects
            .iter()
            .any(|o| o.path_id == game_object.path_id && o.class_id == 1);
        if !go_ok {
            return None;
        }
        let mesh = r.read_pptr(sf.version).ok()?;
        let _ref_pt = r.read_vec3().ok()?;
        let lod_count = r.read_i32().ok()?;
        if !(1..=16).contains(&lod_count) {
            return None;
        }
        let mut chosen = None;
        for _ in 0..lod_count {
            let dist = r.read_f32().ok()?;
            if !dist.is_finite() {
                return None;
            }
            let m = r.read_pptr(sf.version).ok()?;
            if chosen.is_none() && !m.is_null() {
                chosen = Some(m);
            }
        }
        let mesh = if mesh.is_null() { chosen? } else { mesh };
        Some(Self { game_object, mesh })
    }
}

/// Common fields decoded from `Renderer` (`MeshRenderer` / `SkinnedMeshRenderer`).
#[derive(Debug, Clone)]
pub struct RendererBase {
    pub game_object: PPtr,
    pub enabled: bool,
    pub materials: Vec<PPtr>,
}

fn read_renderer_base(
    r: &mut BinReader<'_>,
    sf: &SerializedFile,
    obj: &UnityObjectInfo,
) -> Result<RendererBase> {
    read_object_header(r, sf)?;
    let ver = sf.version_tuple;
    let game_object = r.read_pptr(sf.version)?;

    let enabled: bool;
    if ver[0] < 5 {
        enabled = r.read_bool()?;
        let _cast_shadows = r.read_bool()?;
        let _receive_shadows = r.read_bool()?;
        let _lightmap_index = r.read_u8()?;
    } else if ver[0] > 5 || (ver[0] == 5 && ver[1] >= 4) {
        enabled = r.read_bool()?;
        let _cast_shadows = r.read_u8()?;
        let _receive_shadows = r.read_u8()?;
        if ver[0] > 2017 || (ver[0] == 2017 && ver[1] >= 2) {
            let _dynamic_occludee = r.read_u8()?;
        }
        if ver[0] >= 2021 {
            let _static_shadow_caster = r.read_u8()?;
            if sf.is_endfield() {
                let _realtime_shadow_caster = r.read_u8()?;
                let _submesh_render_mode = r.read_u8()?;
                let _character_index = r.read_u8()?;
            }
        }
        let _motion_vectors = r.read_u8()?;
        let _light_probe_usage = r.read_u8()?;
        let _reflection_probe_usage = r.read_u8()?;
        if ver[0] > 2019 || (ver[0] == 2019 && ver[1] >= 3) {
            let _ray_tracing_mode = r.read_u8()?;
        }
        // ZZZ (2019.4.40f1 custom fork) and Unity 2020+ always serialize m_RayTraceProcedural
        if sf.is_zzz() || ver[0] >= 2020 {
            let _ray_trace_procedural = r.read_u8()?;
        }
        if ver[0] > 2023 || (ver[0] == 2023 && ver[1] >= 2) {
            let _ = r.read_u8()?;
            let _ = r.read_u8()?;
        }
        if ver[0] > 2023 || (ver[0] == 2023 && ver[1] >= 3) {
            let _ = r.read_u8()?;
        }
        if sf.is_endfield() {
            let _render_foliage_occluder = r.read_u8()?;
        }
        r.align4();
        if sf.is_endfield() {
            let _platform_specific_cast_shadows = r.read_u32()?;
        }
        if ver[0] >= 2018 {
            let _rendering_layer_mask = r.read_u32()?;
        }
        if ver[0] > 2018 || (ver[0] == 2018 && ver[1] >= 3) {
            let _renderer_priority = r.read_i32()?;
        }
        let _lightmap_index = r.read_u16()?;
        let _lightmap_index_dyn = r.read_u16()?;
    } else {
        enabled = r.read_bool()?;
        r.align4();
        let _cast_shadows = r.read_u8()?;
        let _receive_shadows = r.read_bool()?;
        r.align4();
        let _lightmap_index = r.read_u16()?;
        let _lightmap_index_dyn = r.read_u16()?;
    }

    if ver[0] >= 3 {
        let _tiling = r.read_vec4()?;
    }
    if ver[0] >= 5 {
        let _tiling_dyn = r.read_vec4()?;
    }

    let mat_cnt = r.read_i32()?;
    if mat_cnt < 0 || mat_cnt > 1_000_000 {
        return Err(OzError::InvalidFormat(format!("Invalid material count: {mat_cnt}")));
    }
    let mut materials = Vec::with_capacity((mat_cnt as usize).min(65_536));
    for _ in 0..mat_cnt {
        materials.push(r.read_pptr(sf.version)?);
    }

    if ver[0] < 3 {
        let _tiling = r.read_vec4()?;
    } else {
        if ver[0] > 5 || (ver[0] == 5 && ver[1] >= 5) {
            let _first_submesh = r.read_u16()?;
            let _submesh_cnt = r.read_u16()?;
        } else {
            let _subset_indices = r.read_u32_array()?;
        }
        let _static_batch_root = r.read_pptr(sf.version)?;
    }

    if ver[0] > 5 || (ver[0] == 5 && ver[1] >= 4) {
        let _probe_anchor = r.read_pptr(sf.version)?;
        let _light_probe_vol_override = r.read_pptr(sf.version)?;
    } else if ver[0] > 3 || (ver[0] == 3 && ver[1] >= 5) {
        let _use_light_probes = r.read_bool()?;
        r.align4();
        if ver[0] >= 5 {
            let _refl_usage = r.read_i32()?;
        }
        let _anchor = r.read_pptr(sf.version)?;
    }

    if sf.is_endfield() {
        let _shadow_proxy_mesh = r.read_pptr(sf.version)?;
    }

    if ver[0] > 4 || (ver[0] == 4 && ver[1] >= 3) {
        if ver[0] == 4 && ver[1] == 3 {
            let _sorting_layer = r.read_i16()?;
        } else {
            let _sorting_layer_id = r.read_u32()?;
        }
        let _sorting_layer2 = r.read_i16()?;
        let _sorting_order = r.read_i16()?;
        r.align4();
        if sf.is_zzz() {
            let _need_hiz_culling = r.read_bool()?;
            let _high_shading_rate = r.read_bool()?;
            let _ray_tracing_layer_mask = r.read_bool()?;
            r.align4();
            if sf.type_hash_matches(obj, &["BFA28DBFE9993C2ABE21B3408666CFD3"]) {
                let _culling_distance = r.read_f32()?;
            }
        } else if sf.is_hsr() {
            // HSR 2019.4.34f1 8-byte extra renderer trailer
            let _hsr_extra_0 = r.read_u32()?;
            let _hsr_extra_1 = r.read_u32()?;
        } else if sf.is_endfield() {
            let _enable_character_outline = r.read_bool()?;
            let _enable_per_renderer_lighting = r.read_bool()?;
            r.align4();
            let _per_renderer_lighting_offset = r.read_vec3()?;
            let _per_renderer_lighting_anchor = r.read_pptr(sf.version)?;
            let _light_mode_mask = r.read_u32()?;
            let _renderer_sorting_fudge = r.read_f32()?;
            r.align4();
        }
    }

    Ok(RendererBase {
        game_object,
        enabled,
        materials,
    })
}

/// Unity `MeshRenderer` (`class_id == 23`).
#[derive(Debug, Clone)]
pub struct UnityMeshRenderer {
    pub base: RendererBase,
    pub additional_vertex_streams: PPtr,
}

impl UnityMeshRenderer {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("MeshRenderer offset out of bounds".into()))?;
        let base = read_renderer_base(&mut r, sf, obj)?;
        let additional_vertex_streams = if r.remaining() >= 8 {
            r.read_pptr(sf.version)?
        } else {
            PPtr {
                file_id: 0,
                path_id: 0,
            }
        };
        Ok(Self {
            base,
            additional_vertex_streams,
        })
    }
}

/// Unity `SkinnedMeshRenderer` (`class_id == 137`) with ZZZ sorting fudge + root bone trailer.
#[derive(Debug, Clone)]
pub struct UnitySkinnedMeshRenderer {
    pub base: RendererBase,
    pub mesh: PPtr,
    pub bones: Vec<PPtr>,
    pub blend_shape_weights: Vec<f32>,
    pub root_bone: PPtr,
}

impl UnitySkinnedMeshRenderer {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf.object_reader(raw, obj).ok_or_else(|| {
            OzError::InvalidFormat("SkinnedMeshRenderer offset out of bounds".into())
        })?;
        let base = read_renderer_base(&mut r, sf, obj)?;
        let _quality = r.read_i32()?;
        let _update_when_offscreen = r.read_bool()?;
        let _skin_normals = r.read_bool()?;
        r.align4();

        if sf.version_tuple[0] == 2 && sf.version_tuple[1] < 6 {
            let _disable_anim = r.read_pptr(sf.version)?;
        }

        let mesh = r.read_pptr(sf.version)?;
        let num_bones = r.read_i32()?;
        if num_bones < 0 || num_bones > 1_000_000 {
            return Err(OzError::InvalidFormat(format!("Invalid bone count: {num_bones}")));
        }
        let mut bones = Vec::with_capacity((num_bones as usize).min(65_536));
        for _ in 0..num_bones {
            bones.push(r.read_pptr(sf.version)?);
        }

        // ZZZ (2019.4.40f1 custom fork) field before blend shape weights
        if sf.is_zzz() {
            let _sorting_fudge = r.read_f32()?;
        }
        let blend_shape_weights =
            if sf.version_tuple[0] > 4 || (sf.version_tuple[0] == 4 && sf.version_tuple[1] >= 3) {
                r.read_f32_array()?
            } else {
                Vec::new()
            };

        let root_bone = if r.remaining() >= 12 {
            r.read_pptr(sf.version)?
        } else {
            PPtr {
                file_id: 0,
                path_id: 0,
            }
        };
        if sf.is_endfield() && r.remaining() >= 28 {
            r.skip(24)?; // m_AABB
            let _dirty_aabb = r.read_bool()?;
            r.align4();
            if r.remaining() >= 12 {
                let _skinning_root = r.read_pptr(sf.version)?;
            }
        }

        Ok(Self {
            base,
            mesh,
            bones,
            blend_shape_weights,
            root_bone,
        })
    }
}

/// Texture property entry inside a Unity `Material`.
#[derive(Debug, Clone)]
pub struct UnityTexEnv {
    pub name: String,
    pub texture: PPtr,
    pub scale: [f32; 2],
    pub offset: [f32; 2],
}

/// Unity `Material` (`class_id == 21`) with ZZZ pass-mask & tex-env extensions.
#[derive(Debug, Clone)]
pub struct UnityMaterial {
    pub name: String,
    pub shader: PPtr,
    pub tex_envs: Vec<UnityTexEnv>,
    pub floats: Vec<(String, f32)>,
    pub colors: Vec<(String, [f32; 4])>,
}

impl UnityMaterial {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("Material offset out of bounds".into()))?;
        let name = read_named_object_header(&mut r, sf)?;
        let shader = r.read_pptr(sf.version)?;
        let ver = sf.version_tuple;
        if ver[0] == 4 && ver[1] >= 1 {
            let _ = r.read_string_array()?;
        }
        if ver[0] > 2021 || (ver[0] == 2021 && ver[1] >= 3) {
            let _ = r.read_string_array()?;
            let _ = r.read_string_array()?;
        } else if ver[0] >= 5 {
            let _ = r.read_aligned_string()?;
        }
        if ver[0] >= 5 {
            let _lightmap_flags = r.read_u32()?;
        }
        if ver[0] > 5 || (ver[0] == 5 && ver[1] >= 6) {
            let _enable_instancing = r.read_bool()?;
            r.align4();
        }
        if ver[0] > 4 || (ver[0] == 4 && ver[1] >= 3) {
            let _render_queue = r.read_i32()?;
        }
        if ver[0] > 5 || (ver[0] == 5 && ver[1] >= 1) {
            let tag_cnt = r.read_i32()?;
            for _ in 0..tag_cnt.max(0) {
                let _ = r.read_aligned_string()?;
                let _ = r.read_aligned_string()?;
            }
        }
        if ver[0] > 5 || (ver[0] == 5 && ver[1] >= 6) {
            let _disabled_passes = r.read_string_array()?;
        }
        if sf.type_hash_matches(obj, &["6BDB1CD05E80C82ABB24930CD37AEE88"]) {
            let _enabled_pass_mask = r.read_u32()?;
        }

        let has_max_mip = sf.type_hash_matches(obj, &["E1EE5B1091AC21B95BAED1351F8FB1C2"]);
        let tex_cnt = r.read_i32()?;
        if tex_cnt < 0 || tex_cnt > 1_000_000 {
            return Err(OzError::InvalidFormat(format!("Invalid Material tex_cnt: {tex_cnt}")));
        }
        let mut tex_envs = Vec::with_capacity((tex_cnt as usize).min(65_536));
        for _ in 0..tex_cnt {
            let prop_name = r.read_aligned_string()?;
            let texture = r.read_pptr(sf.version)?;
            let scale = r.read_vec2()?;
            let offset = r.read_vec2()?;
            if has_max_mip {
                r.skip(4)?;
            }
            if sf.is_endfield() {
                let _uv_set_index = r.read_i32()?;
            }
            tex_envs.push(UnityTexEnv {
                name: prop_name,
                texture,
                scale,
                offset,
            });
        }
        if ver[0] >= 2021 {
            let int_cnt = r.read_i32()?;
            if int_cnt < 0 || int_cnt > 1_000_000 {
                return Err(OzError::InvalidFormat(format!("Invalid Material int_cnt: {int_cnt}")));
            }
            for _ in 0..int_cnt {
                let _ = r.read_aligned_string()?;
                let _ = r.read_i32()?;
            }
        }
        let flt_cnt = r.read_i32()?;
        if flt_cnt < 0 || flt_cnt > 1_000_000 {
            return Err(OzError::InvalidFormat(format!("Invalid Material flt_cnt: {flt_cnt}")));
        }
        let mut floats = Vec::with_capacity((flt_cnt as usize).min(65_536));
        for _ in 0..flt_cnt {
            let k = r.read_aligned_string()?;
            let v = r.read_f32()?;
            floats.push((k, v));
        }
        let col_cnt = r.read_i32()?;
        if col_cnt < 0 || col_cnt > 1_000_000 {
            return Err(OzError::InvalidFormat(format!("Invalid Material col_cnt: {col_cnt}")));
        }
        let mut colors = Vec::with_capacity((col_cnt as usize).min(65_536));
        for _ in 0..col_cnt {
            let k = r.read_aligned_string()?;
            let c = r.read_vec4()?;
            colors.push((k, c));
        }

        if sf.is_endfield() && r.remaining() >= 12 {
            let _subsurface_profile = r.read_pptr(sf.version)?;
        }

        Ok(Self {
            name,
            shader,
            tex_envs,
            floats,
            colors,
        })
    }

    /// Pick the most likely base-color / diffuse `Texture2D` PPtr on this material.
    pub fn primary_diffuse_texture(&self) -> Option<PPtr> {
        for slot in [
            "_MainTex",
            "_BaseMap",
            "_BaseColorMap",
            "_AlbedoTex",
            "_AlbedoMap",
            "_DiffuseTex",
            "_DiffuseMap",
            "_ColorTex",
            "_Diffuse",
            "_Albedo",
            "_FaceMap",
            "_MainTexture",
        ] {
            if let Some(te) = self
                .tex_envs
                .iter()
                .find(|t| t.name.eq_ignore_ascii_case(slot) && !t.texture.is_null())
            {
                return Some(te.texture);
            }
        }
        const SKIP_TOKENS: &[&str] = &[
            "lightmap", "shadow", "ramp", "mask", "normal", "bump", "emission", "matcap", "ilm",
            "metal", "rough", "ao", "dissolve", "noise", "lut", "specular", "sdf", "outline",
            "flow",
        ];
        if let Some(te) = self.tex_envs.iter().find(|t| {
            if t.texture.is_null() {
                return false;
            }
            let nl = t.name.to_ascii_lowercase();
            !SKIP_TOKENS.iter().any(|tok| nl.contains(tok))
        }) {
            return Some(te.texture);
        }
        self.tex_envs
            .iter()
            .find(|t| !t.texture.is_null())
            .map(|t| t.texture)
    }

    /// Infer glTF 2.0 `alphaMode` and `alphaCutoff` from saved Unity material float properties.
    pub fn alpha_mode(&self) -> (&'static str, f32) {
        let get_f = |names: &[&str]| -> Option<f32> {
            names.iter().find_map(|nm| {
                self.floats
                    .iter()
                    .find(|(k, _)| k.eq_ignore_ascii_case(nm))
                    .map(|(_, v)| *v)
            })
        };
        let clip_flag = get_f(&["_AlphaClip", "_AlphaTest", "_AlphaTestOn", "_UseAlphaClip"]);
        let cutoff = get_f(&["_Cutoff", "_AlphaCutoff", "_AlphaClipThreshold"])
            .unwrap_or(0.5)
            .clamp(0.0, 1.0);
        if clip_flag.is_some_and(|v| v >= 0.5) {
            return ("MASK", cutoff);
        }
        let surface = get_f(&["_Surface", "_SurfaceType", "_RenderMode"]);
        let blend = get_f(&["_Blend", "_TransparentOn", "_UseTransparent"]);
        if surface.is_some_and(|v| v >= 0.5) || blend.is_some_and(|v| v >= 0.5) {
            return ("BLEND", 0.5);
        }
        ("OPAQUE", 0.5)
    }

    /// Serialize to a Unity/AnimeStudio-compatible `Material` JSON object.
    pub fn to_unity_json(
        &self,
        ws: Option<&UnityWorkspace>,
        src_cab_idx: usize,
    ) -> serde_json::Value {
        let mut sh_name = String::new();
        if !self.shader.is_null() {
            if let Some(ws_ref) = ws {
                if let Some((sci, sobj)) = ws_ref.resolve_pptr(src_cab_idx, self.shader) {
                    let scab = &ws_ref.files[sci];
                    if let Some(nm) = scab.sf.read_object_name(&scab.raw, sobj) {
                        sh_name = nm;
                    }
                }
            }
        }

        let mut tex_map = serde_json::Map::new();
        for te in &self.tex_envs {
            let mut t_name = String::new();
            if !te.texture.is_null() {
                if let Some(ws_ref) = ws {
                    if let Some((tci, tobj)) = ws_ref.resolve_pptr(src_cab_idx, te.texture) {
                        let tcab = &ws_ref.files[tci];
                        if let Some(nm) = tcab.sf.read_object_name(&tcab.raw, tobj) {
                            t_name = nm;
                        }
                    }
                }
            }
            tex_map.insert(
                te.name.clone(),
                serde_json::json!({
                    "m_Texture": {
                        "m_FileID": te.texture.file_id,
                        "m_PathID": te.texture.path_id,
                        "Name": t_name,
                        "m_Name": t_name,
                        "IsNull": te.texture.is_null(),
                    },
                    "m_Scale": { "x": te.scale[0], "y": te.scale[1] },
                    "m_Offset": { "x": te.offset[0], "y": te.offset[1] },
                }),
            );
        }

        let mut flt_map = serde_json::Map::new();
        for (k, v) in &self.floats {
            if let Some(num) = serde_json::Number::from_f64(f64::from(*v)) {
                flt_map.insert(k.clone(), serde_json::Value::Number(num));
            }
        }

        let mut col_map = serde_json::Map::new();
        for (k, c) in &self.colors {
            col_map.insert(
                k.clone(),
                serde_json::json!({ "r": c[0], "g": c[1], "b": c[2], "a": c[3] }),
            );
        }

        serde_json::json!({
            "m_Name": self.name,
            "m_Shader": {
                "m_FileID": self.shader.file_id,
                "m_PathID": self.shader.path_id,
                "Name": sh_name,
                "m_Name": sh_name,
                "IsNull": self.shader.is_null(),
            },
            "m_SavedProperties": {
                "m_TexEnvs": serde_json::Value::Object(tex_map),
                "m_Floats": serde_json::Value::Object(flt_map),
                "m_Colors": serde_json::Value::Object(col_map),
            }
        })
    }
}

/// Parsed Unity `Shader` property entry (`m_PropInfo.m_Props`).
#[derive(Debug, Clone, PartialEq)]
pub struct UnityShaderProperty {
    pub name: String,
    pub description: String,
    pub prop_type: i32,
    pub def_value: [f32; 4],
    pub def_tex_name: String,
}

/// Minimal Unity `Shader` (class_id 48) extractor emitting ShaderLab `.shader` text.
#[derive(Debug, Clone, PartialEq)]
pub struct UnityShader {
    pub name: String,
    pub parsed_name: String,
    pub properties: Vec<UnityShaderProperty>,
    pub pass_names: Vec<String>,
    pub fallback_name: String,
}

impl UnityShader {
    pub fn parse(sf: &SerializedFile, raw: &[u8], obj: &UnityObjectInfo) -> Result<Self> {
        let mut r = sf
            .object_reader(raw, obj)
            .ok_or_else(|| OzError::InvalidFormat("Shader object slice out of bounds".into()))?;
        let name = read_named_object_header(&mut r, sf)?;

        let mut parsed_name = String::new();
        let mut properties = Vec::new();
        let mut fallback_name = String::new();

        // Parse SerializedShader header: m_PropInfo.m_Props[]
        if let Ok(prop_count) = r.read_i32() {
            if (0..=512).contains(&prop_count) {
                for _ in 0..prop_count {
                    let Ok(pname) = r.read_aligned_string() else {
                        break;
                    };
                    let Ok(pdesc) = r.read_aligned_string() else {
                        break;
                    };
                    let Ok(attrs) = r.read_string_array() else {
                        break;
                    };
                    let _ = attrs;
                    let Ok(prop_type) = r.read_i32() else {
                        break;
                    };
                    let Ok(_flags) = r.read_u32() else {
                        break;
                    };
                    let Ok(def_value) = r.read_vec4() else {
                        break;
                    };
                    let def_tex_name = r.read_aligned_string().unwrap_or_default();
                    let _tex_dim = r.read_i32().unwrap_or(0);
                    if !pname.is_empty() {
                        properties.push(UnityShaderProperty {
                            name: pname,
                            description: pdesc,
                            prop_type,
                            def_value,
                            def_tex_name,
                        });
                    }
                }
            }
        }

        // Safely harvest readable ShaderLab identifiers (parsed shader name, pass names, fallback)
        // from the serialized slice without failing on game-specific SerializedSubShader extensions.
        // Cap the scan to 256 KiB so massive compiled GPU shader blobs (100+ MB) parse in <1 ms.
        let raw_slice = sf.object_slice(raw, obj).unwrap_or(&[]);
        let slice = if raw_slice.len() > 262_144 {
            &raw_slice[..262_144]
        } else {
            raw_slice
        };
        let mut ascii_tokens: Vec<String> = Vec::new();
        let mut cur = Vec::new();
        for &b in slice {
            if (0x20..=0x7E).contains(&b) {
                cur.push(b);
            } else {
                if cur.len() >= 4 && cur.len() <= 96 {
                    if let Ok(s) = std::str::from_utf8(&cur) {
                        ascii_tokens.push(s.to_string());
                    }
                }
                cur.clear();
            }
        }
        if cur.len() >= 4 && cur.len() <= 96 {
            if let Ok(s) = std::str::from_utf8(&cur) {
                ascii_tokens.push(s.to_string());
            }
        }

        let mut pass_names: Vec<String> = Vec::new();
        const KNOWN_PASSES: &[&str] = &[
            "ForwardBase",
            "ForwardAdd",
            "ForwardLit",
            "UniversalForward",
            "ShadowCaster",
            "DepthOnly",
            "DepthNormals",
            "Outline",
            "GBuffer",
            "Meta",
            "MotionVectors",
            "Prepass",
            "Uber",
        ];
        const PREFERRED_PREFIXES: &[&str] = &[
            "miHoYo/",
            "HoYoverse/",
            "ZZZ/",
            "Nap/",
            "Universal Render Pipeline/",
            "URP/",
            "HDRP/",
            "Particles/",
            "UI/",
            "Unlit/",
            "Standard",
            "Legacy Shaders/",
            "Hidden/",
        ];
        for tok in &ascii_tokens {
            if parsed_name.is_empty()
                && PREFERRED_PREFIXES.iter().any(|pref| tok.starts_with(pref))
                && tok.bytes().all(|b| b.is_ascii_alphanumeric() || b"/_- .".contains(&b))
                && !tok.contains("//")
            {
                parsed_name = tok.trim().to_string();
            }
        }
        for tok in &ascii_tokens {
            if parsed_name.is_empty()
                && tok.contains('/')
                && tok.bytes().all(|b| b.is_ascii_alphanumeric() || b"/_- .".contains(&b))
                && !tok.starts_with('/')
                && !tok.contains("//")
            {
                parsed_name = tok.trim().to_string();
            }
            if KNOWN_PASSES.iter().any(|p| tok.eq_ignore_ascii_case(p))
                && !pass_names.iter().any(|p| p.eq_ignore_ascii_case(tok))
            {
                pass_names.push(tok.clone());
            }
            if fallback_name.is_empty()
                && (tok.starts_with("Hidden/") || tok == "Diffuse" || tok == "Standard")
                && tok != &parsed_name
            {
                fallback_name = tok.clone();
            }
        }
        if pass_names.is_empty() {
            pass_names.push("ForwardBase".to_string());
        }

        Ok(Self {
            name,
            parsed_name,
            properties,
            pass_names,
            fallback_name,
        })
    }

    /// Emit clean Unity ShaderLab `.shader` source compatible with `shaders_index.json` regexes.
    pub fn to_shaderlab(&self) -> String {
        let title = if !self.parsed_name.is_empty() {
            &self.parsed_name
        } else if !self.name.is_empty() {
            &self.name
        } else {
            "OpenGacha/Unnamed"
        };
        let mut out = String::new();
        out.push_str("// Exported natively by OpenGacha (opengacha-rs)\n");
        out.push_str(&format!("Shader \"{}\" {{\n", title.replace('"', "\\\"")));
        out.push_str("    Properties {\n");
        for prop in &self.properties {
            let desc = if prop.description.is_empty() {
                &prop.name
            } else {
                &prop.description
            }
            .replace('"', "\\\"");
            match prop.prop_type {
                0 => out.push_str(&format!(
                    "        {} (\"{}\", Color) = ({}, {}, {}, {})\n",
                    prop.name,
                    desc,
                    prop.def_value[0],
                    prop.def_value[1],
                    prop.def_value[2],
                    prop.def_value[3]
                )),
                1 => out.push_str(&format!(
                    "        {} (\"{}\", Vector) = ({}, {}, {}, {})\n",
                    prop.name,
                    desc,
                    prop.def_value[0],
                    prop.def_value[1],
                    prop.def_value[2],
                    prop.def_value[3]
                )),
                2 | 3 => out.push_str(&format!(
                    "        {} (\"{}\", Float) = {}\n",
                    prop.name, desc, prop.def_value[0]
                )),
                4 => {
                    let tdef = if prop.def_tex_name.is_empty() {
                        "white"
                    } else {
                        &prop.def_tex_name
                    };
                    out.push_str(&format!(
                        "        {} (\"{}\", 2D) = \"{}\" {{}}\n",
                        prop.name, desc, tdef
                    ));
                }
                _ => out.push_str(&format!(
                    "        {} (\"{}\", Float) = {}\n",
                    prop.name, desc, prop.def_value[0]
                )),
            }
        }
        out.push_str("    }\n");
        out.push_str("    SubShader {\n");
        for pn in &self.pass_names {
            out.push_str(&format!(
                "        Pass {{ Name \"{}\" }}\n",
                pn.replace('"', "\\\"")
            ));
        }
        out.push_str("    }\n");
        if !self.fallback_name.is_empty() {
            out.push_str(&format!(
                "    Fallback \"{}\"\n",
                self.fallback_name.replace('"', "\\\"")
            ));
        }
        out.push_str("}\n");
        out
    }
}

/// Decoded CAB file owned by a `UnityWorkspace`.
#[derive(Debug, Clone)]
pub struct LoadedCab {
    pub name: String,
    pub name_lower: String,
    pub blk_name: String,
    pub bundle_idx: usize,
    pub sf: SerializedFile,
    pub raw: Vec<u8>,
}

/// Multi-`.blk` in-memory Unity asset workspace resolving `PPtr`s and `.resS` streams.
#[derive(Debug, Default)]
pub struct UnityWorkspace {
    pub files: Vec<LoadedCab>,
    pub cab_index: HashMap<String, usize>,
    pub cab_candidates: HashMap<String, Vec<usize>>,
    pub bundle_resources: Vec<HashMap<String, Vec<u8>>>,
    pub resource_fallback: HashMap<String, usize>,
}

impl UnityWorkspace {
    /// Decrypt `.blk` files in parallel via Rayon and build an interconnected workspace.
    pub fn load_blk_paths(blk_paths: &[PathBuf]) -> Result<Self> {
        Self::load_blk_paths_with_profile(blk_paths, GameProfile::Auto)
    }

    /// Decrypt `.blk` files in parallel with an explicit `GameProfile` for parser dispatch.
    pub fn load_blk_paths_with_profile(
        blk_paths: &[PathBuf],
        profile: GameProfile,
    ) -> Result<Self> {
        let mut unique_paths: Vec<PathBuf> = Vec::with_capacity(blk_paths.len());
        let mut seen = HashMap::new();
        for p in blk_paths {
            let key = p
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or_default()
                .to_ascii_lowercase();
            if seen.insert(key, ()).is_none() {
                unique_paths.push(p.clone());
            }
        }

        let per_blk: Vec<Result<(String, Vec<BundleContainer>)>> = unique_paths
            .par_iter()
            .map(|p| {
                let raw = fs::read(p)?;
                let bundles = parse_any_bundle(&raw, profile)?;
                let bname = p
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or("unknown.blk")
                    .to_string();
                Ok((bname, bundles))
            })
            .collect();

        let mut ws = Self::default();
        for item in per_blk {
            let (blk_name, bundles) = item?;
            for bundle in bundles {
                ws.add_bundle_container(blk_name.clone(), bundle, profile);
            }
        }
        Ok(ws)
    }

    /// Parse and insert a single decrypted `BundleContainer` into this workspace.
    pub fn add_bundle_container(
        &mut self,
        blk_name: String,
        bundle: BundleContainer,
        profile: GameProfile,
    ) {
        let bundle_idx = self.bundle_resources.len();
        let mut res_map: HashMap<String, Vec<u8>> = HashMap::new();
        let mut cab_entries: Vec<(String, String, Vec<u8>, SerializedFile)> = Vec::new();
        for entry in bundle.files {
            let base = cab_basename_lower(&entry.path);
            if base.ends_with(".ress") || base.ends_with(".resource") {
                self.resource_fallback
                    .entry(base.clone())
                    .or_insert(bundle_idx);
                res_map.entry(base).or_insert(entry.data);
                continue;
            }
            let Ok(sf) = SerializedFile::parse_with_profile(&entry.data, profile) else {
                continue;
            };
            cab_entries.push((entry.path, base, entry.data, sf));
        }
        self.bundle_resources.push(res_map);
        for (name, base, raw, sf) in cab_entries {
            let idx = self.files.len();
            self.cab_index.entry(base.clone()).or_insert(idx);
            self.cab_candidates.entry(base.clone()).or_default().push(idx);
            self.files.push(LoadedCab {
                name,
                name_lower: base,
                blk_name: blk_name.clone(),
                bundle_idx,
                sf,
                raw,
            });
        }
    }

    pub fn resource_count(&self) -> usize {
        self.bundle_resources.iter().map(HashMap::len).sum()
    }

    pub fn resolve_pptr(
        &self,
        src_cab_idx: usize,
        pptr: PPtr,
    ) -> Option<(usize, &UnityObjectInfo)> {
        if pptr.is_null() {
            return None;
        }
        if pptr.file_id == 0 {
            let cab = self.files.get(src_cab_idx)?;
            let obj = cab.sf.object_by_path_id(pptr.path_id)?;
            return Some((src_cab_idx, obj));
        }
        if pptr.file_id < 0 {
            return None;
        }
        let src_cab = self.files.get(src_cab_idx)?;
        let ext = src_cab.sf.externals.get((pptr.file_id - 1) as usize)?;
        if let Some(cands) = self.cab_candidates.get(&ext.file_name) {
            for &idx in cands {
                let cab = &self.files[idx];
                if cab.bundle_idx == src_cab.bundle_idx {
                    if let Some(obj) = cab.sf.object_by_path_id(pptr.path_id) {
                        return Some((idx, obj));
                    }
                }
            }
            for &idx in cands {
                let cab = &self.files[idx];
                if cab.blk_name == src_cab.blk_name {
                    if let Some(obj) = cab.sf.object_by_path_id(pptr.path_id) {
                        return Some((idx, obj));
                    }
                }
            }
            for &idx in cands {
                let cab = &self.files[idx];
                if let Some(obj) = cab.sf.object_by_path_id(pptr.path_id) {
                    return Some((idx, obj));
                }
            }
        }
        let target_idx = *self.cab_index.get(&ext.file_name)?;
        let cab = self.files.get(target_idx)?;
        let obj = cab.sf.object_by_path_id(pptr.path_id)?;
        Some((target_idx, obj))
    }

    pub fn resolve_stream_in_cab(
        &self,
        cab_idx: Option<usize>,
        info: &StreamingInfo,
    ) -> Option<&[u8]> {
        if info.path.is_empty() || info.size == 0 {
            return None;
        }
        let base = cab_basename_lower(&info.path);
        let start = usize::try_from(info.offset).ok()?;
        let end = start.checked_add(info.size as usize)?;

        if let Some(ci) = cab_idx {
            if let Some(cab) = self.files.get(ci) {
                if let Some(slice) = self
                    .bundle_resources
                    .get(cab.bundle_idx)
                    .and_then(|m| m.get(&base))
                    .and_then(|buf| buf.get(start..end))
                {
                    return Some(slice);
                }
                for other in self.files.iter().filter(|f| f.blk_name == cab.blk_name) {
                    if let Some(slice) = self
                        .bundle_resources
                        .get(other.bundle_idx)
                        .and_then(|m| m.get(&base))
                        .and_then(|buf| buf.get(start..end))
                    {
                        return Some(slice);
                    }
                }
            }
        }
        if let Some(&fb_bundle) = self.resource_fallback.get(&base) {
            if let Some(slice) = self
                .bundle_resources
                .get(fb_bundle)
                .and_then(|m| m.get(&base))
                .and_then(|buf| buf.get(start..end))
            {
                return Some(slice);
            }
        }
        for res_map in &self.bundle_resources {
            if let Some(slice) = res_map.get(&base).and_then(|buf| buf.get(start..end)) {
                return Some(slice);
            }
        }
        None
    }

    pub fn resolve_stream(&self, info: &StreamingInfo) -> Option<&[u8]> {
        self.resolve_stream_in_cab(None, info)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn push_cstr(buf: &mut Vec<u8>, s: &str) {
        buf.extend_from_slice(s.as_bytes());
        buf.push(0);
    }

    #[test]
    fn parses_synthetic_v22_serialized_file_with_externals_and_text_asset() {
        let mut obj_data = Vec::new();
        obj_data.extend_from_slice(&9u32.to_le_bytes());
        obj_data.extend_from_slice(b"VoiceData");
        while obj_data.len() % 4 != 0 {
            obj_data.push(0);
        }
        let txt = br#"{"voidBlocks":[]}"#;
        obj_data.extend_from_slice(&(txt.len() as u32).to_le_bytes());
        obj_data.extend_from_slice(txt);
        while obj_data.len() % 4 != 0 {
            obj_data.push(0);
        }

        let mut meta = Vec::new();
        push_cstr(&mut meta, "2022.3.20f1");
        meta.extend_from_slice(&13i32.to_le_bytes()); // Android
        meta.push(0); // enable_type_tree = false
        meta.extend_from_slice(&1i32.to_le_bytes()); // type_count = 1
        meta.extend_from_slice(&49i32.to_le_bytes()); // class_id = 49 (TextAsset)
        meta.push(0); // is_stripped = false
        meta.extend_from_slice(&(-1i16).to_le_bytes()); // script_type_index
        meta.extend_from_slice(&[0xABu8; 16]); // m_OldTypeHash

        meta.extend_from_slice(&1i32.to_le_bytes()); // object_count = 1

        let mut header = Vec::new();
        header.extend_from_slice(&0u32.to_be_bytes());
        header.extend_from_slice(&0u32.to_be_bytes());
        header.extend_from_slice(&22u32.to_be_bytes()); // version 22
        header.extend_from_slice(&0u32.to_be_bytes());
        header.push(0); // little-endian
        header.extend_from_slice(&[0u8; 3]);
        let hdr_v22_offset = header.len();
        header.extend_from_slice(&[0u8; 28]);

        let mut buf = header;
        buf.extend_from_slice(&meta);
        while buf.len() % 4 != 0 {
            buf.push(0);
        }
        buf.extend_from_slice(&777i64.to_le_bytes()); // path_id
        buf.extend_from_slice(&0i64.to_le_bytes()); // byteStart rel to data_offset
        buf.extend_from_slice(&(obj_data.len() as u32).to_le_bytes()); // byteSize
        buf.extend_from_slice(&0i32.to_le_bytes()); // typeID = 0

        // Script types (0) + 1 external reference
        buf.extend_from_slice(&0i32.to_le_bytes());
        buf.extend_from_slice(&1i32.to_le_bytes());
        push_cstr(&mut buf, "");
        buf.extend_from_slice(&[0u8; 16]); // guid
        buf.extend_from_slice(&0i32.to_le_bytes()); // type
        push_cstr(&mut buf, "archive:/CAB-shared123/CAB-shared123");
        while buf.len() % 8 != 0 {
            buf.push(0);
        }

        let data_offset = buf.len();
        buf.extend_from_slice(&obj_data);

        let total_size = buf.len() as i64;
        buf[hdr_v22_offset..hdr_v22_offset + 4].copy_from_slice(&(meta.len() as u32).to_be_bytes());
        buf[hdr_v22_offset + 4..hdr_v22_offset + 12].copy_from_slice(&total_size.to_be_bytes());
        buf[hdr_v22_offset + 12..hdr_v22_offset + 20]
            .copy_from_slice(&(data_offset as i64).to_be_bytes());

        let sf = SerializedFile::parse(&buf).unwrap();
        assert_eq!(sf.version, 22);
        assert_eq!(sf.version_tuple, [2022, 3, 20, 1]);
        assert_eq!(sf.externals.len(), 1);
        assert_eq!(sf.externals[0].file_name, "cab-shared123");
        assert!(sf.type_hash_matches(&sf.objects[0], &["ABABABABABABABABABABABABABABABAB"]));

        let texts = sf.extract_text_assets(&buf);
        assert_eq!(texts.len(), 1);
        assert_eq!(texts[0].name, "VoiceData");
        assert_eq!(texts[0].data, txt);
        assert_eq!(
            sf.read_object_name(&buf, sf.object_by_path_id(777).unwrap())
                .as_deref(),
            Some("VoiceData")
        );
    }

    #[test]
    fn material_primary_diffuse_skips_utility_slots_and_infers_alpha_mode() {
        let mat = UnityMaterial {
            name: "Body".into(),
            shader: PPtr { file_id: 0, path_id: 0 },
            tex_envs: vec![
                UnityTexEnv {
                    name: "_LightMap".into(),
                    texture: PPtr { file_id: 0, path_id: 10 },
                    scale: [1.0, 1.0],
                    offset: [0.0, 0.0],
                },
                UnityTexEnv {
                    name: "_NormalMap".into(),
                    texture: PPtr { file_id: 0, path_id: 11 },
                    scale: [1.0, 1.0],
                    offset: [0.0, 0.0],
                },
                UnityTexEnv {
                    name: "_CharacterAlbedo".into(),
                    texture: PPtr { file_id: 0, path_id: 12 },
                    scale: [1.0, 1.0],
                    offset: [0.0, 0.0],
                },
            ],
            floats: vec![("_AlphaClip".into(), 1.0), ("_Cutoff".into(), 0.35)],
            colors: Vec::new(),
        };
        assert_eq!(mat.primary_diffuse_texture().unwrap().path_id, 12);
        assert_eq!(mat.alpha_mode(), ("MASK", 0.35));
    }

    #[test]
    fn parses_unity_shader_and_emits_shaderlab() {
        let mut obj_data = Vec::new();
        let push_str = |b: &mut Vec<u8>, s: &str| {
            b.extend_from_slice(&(s.len() as u32).to_le_bytes());
            b.extend_from_slice(s.as_bytes());
            while b.len() % 4 != 0 {
                b.push(0);
            }
        };
        push_str(&mut obj_data, "ZZZ/ToonCharacter");
        obj_data.extend_from_slice(&1i32.to_le_bytes()); // prop_count = 1
        push_str(&mut obj_data, "_MainTex");
        push_str(&mut obj_data, "Base Map");
        obj_data.extend_from_slice(&0i32.to_le_bytes()); // attrs count = 0
        obj_data.extend_from_slice(&4i32.to_le_bytes()); // type = 2D
        obj_data.extend_from_slice(&0u32.to_le_bytes()); // flags
        for _ in 0..4 {
            obj_data.extend_from_slice(&0.0f32.to_le_bytes());
        }
        push_str(&mut obj_data, "white");
        obj_data.extend_from_slice(&2i32.to_le_bytes()); // tex dim
        push_str(&mut obj_data, "ShadowCaster");

        let sf = SerializedFile {
            version: 22,
            unity_version: "2022.3.20f1".into(),
            version_tuple: [2022, 3, 20, 1],
            game_profile: GameProfile::Auto,
            target_platform: 13,
            little_endian: true,
            data_offset: 0,
            types: Vec::new(),
            class_ids: vec![48],
            objects: vec![UnityObjectInfo {
                path_id: 42,
                byte_start: 0,
                byte_size: obj_data.len() as u32,
                type_id: 0,
                class_id: 48,
            }],
            externals: Vec::new(),
            object_lookup: HashMap::from([(42, 0)]),
        };
        let sh = UnityShader::parse(&sf, &obj_data, &sf.objects[0]).unwrap();
        assert_eq!(sh.parsed_name, "ZZZ/ToonCharacter");
        assert_eq!(sh.properties.len(), 1);
        assert!(sh.pass_names.iter().any(|p| p == "ShadowCaster"));
        let text = sh.to_shaderlab();
        assert!(text.contains("Shader \"ZZZ/ToonCharacter\""));
        assert!(text.contains("_MainTex (\"Base Map\", 2D) = \"white\" {}"));
        assert!(text.contains("Pass { Name \"ShadowCaster\" }"));
    }

    fn make_test_sf(version_tuple: [u32; 4], profile: GameProfile, class_id: i32, old_hash: [u8; 16], len: usize) -> SerializedFile {
        SerializedFile {
            version: 21,
            unity_version: format!("{}.{}.{}f1", version_tuple[0], version_tuple[1], version_tuple[2]),
            version_tuple,
            game_profile: profile,
            target_platform: 19,
            little_endian: true,
            data_offset: 0,
            types: vec![SerializedType {
                class_id,
                is_stripped: false,
                script_type_index: -1,
                script_id: [0; 16],
                old_type_hash: old_hash,
            }],
            class_ids: vec![class_id],
            objects: vec![UnityObjectInfo {
                path_id: 1,
                byte_start: 0,
                byte_size: len as u32,
                type_id: 0,
                class_id,
            }],
            externals: Vec::new(),
            object_lookup: HashMap::from([(1, 0)]),
        }
    }

    #[test]
    fn game_profile_dispatch_distinguishes_zzz_and_hsr_2019_4() {
        let zzz_auto = make_test_sf([2019, 4, 40, 1], GameProfile::Auto, 137, [0; 16], 0);
        assert!(zzz_auto.is_zzz());
        assert!(!zzz_auto.is_hsr());
        let hsr_auto = make_test_sf([2019, 4, 34, 1], GameProfile::Auto, 137, [0; 16], 0);
        assert!(!hsr_auto.is_zzz());
        assert!(hsr_auto.is_hsr());
        let zzz_explicit = make_test_sf([2019, 4, 34, 1], GameProfile::ZenlessZoneZero, 137, [0; 16], 0);
        assert!(zzz_explicit.is_zzz());
        assert!(!zzz_explicit.is_hsr());
        let hsr_explicit = make_test_sf([2019, 4, 40, 1], GameProfile::HonkaiStarRail, 137, [0; 16], 0);
        assert!(!hsr_explicit.is_zzz());
        assert!(hsr_explicit.is_hsr());
        let u2022_auto = make_test_sf([2022, 3, 20, 1], GameProfile::Auto, 137, [0; 16], 0);
        assert!(u2022_auto.is_zzz());
        assert!(!u2022_auto.is_hsr());
    }

    #[test]
    fn parses_zzz_2019_4_40_and_hsr_2019_4_34_smr_layouts() {
        let push_pptr = |b: &mut Vec<u8>, fid: i32, pid: i64| {
            b.extend_from_slice(&fid.to_le_bytes());
            b.extend_from_slice(&pid.to_le_bytes());
        };
        let bfa2_hash: [u8; 16] = [
            0xBF, 0xA2, 0x8D, 0xBF, 0xE9, 0x99, 0x3C, 0x2A,
            0xBE, 0x21, 0xB3, 0x40, 0x86, 0x66, 0xCF, 0xD3,
        ];

        // Build ZZZ 2019.4.40f1 SMR payload
        let mut z = Vec::new();
        push_pptr(&mut z, 0, 100); // game_object
        z.extend_from_slice(&[1, 1, 1, 1, 1, 1, 1, 3, 0, 0, 0, 0]); // flags + ray_trace_procedural + align4
        z.extend_from_slice(&1u32.to_le_bytes()); // rendering_layer_mask
        z.extend_from_slice(&0i32.to_le_bytes()); // renderer_priority
        z.extend_from_slice(&0xFFFFu16.to_le_bytes()); // lightmap_index
        z.extend_from_slice(&0xFFFFu16.to_le_bytes()); // lightmap_index_dyn
        z.extend_from_slice(&[0u8; 32]); // tiling + tiling_dyn
        z.extend_from_slice(&1i32.to_le_bytes()); // mat_cnt
        push_pptr(&mut z, 0, 200); // mat[0]
        z.extend_from_slice(&0u32.to_le_bytes()); // first_submesh + submesh_cnt
        push_pptr(&mut z, 0, 0); // static_batch_root
        push_pptr(&mut z, 0, 0); // probe_anchor
        push_pptr(&mut z, 0, 0); // light_probe_vol_override
        z.extend_from_slice(&0u32.to_le_bytes()); // sorting_layer_id
        z.extend_from_slice(&0u32.to_le_bytes()); // sorting_layer2 + sorting_order
        z.extend_from_slice(&[1, 0, 0xFF, 0]); // ZZZ flags
        z.extend_from_slice(&0.0f32.to_le_bytes()); // culling_distance (BFA2...)
        z.extend_from_slice(&0i32.to_le_bytes()); // quality
        z.extend_from_slice(&[0, 1, 0, 0]); // update_when_offscreen, skin_normals, align4
        push_pptr(&mut z, 0, 300); // mesh
        z.extend_from_slice(&1i32.to_le_bytes()); // num_bones
        push_pptr(&mut z, 0, 400); // bone[0]
        z.extend_from_slice(&0.0f32.to_le_bytes()); // ZZZ sorting_fudge
        z.extend_from_slice(&0i32.to_le_bytes()); // blend_shape_weights len
        push_pptr(&mut z, 0, 500); // root_bone

        let sf_z = make_test_sf([2019, 4, 40, 1], GameProfile::Auto, 137, bfa2_hash, z.len());
        let smr_z = UnitySkinnedMeshRenderer::parse(&sf_z, &z, &sf_z.objects[0]).unwrap();
        assert_eq!(smr_z.base.game_object.path_id, 100);
        assert_eq!(smr_z.base.materials.len(), 1);
        assert_eq!(smr_z.base.materials[0].path_id, 200);
        assert_eq!(smr_z.mesh.path_id, 300);
        assert_eq!(smr_z.bones.len(), 1);
        assert_eq!(smr_z.bones[0].path_id, 400);
        assert_eq!(smr_z.root_bone.path_id, 500);

        // Build HSR 2019.4.34f1 SMR payload (no ray_trace_procedural, 8B trailer, no sorting_fudge)
        let mut h = Vec::new();
        push_pptr(&mut h, 0, 101);
        h.extend_from_slice(&[1, 1, 1, 1, 1, 1, 1, 3]); // 8 bytes, no ray_trace_procedural
        h.extend_from_slice(&1u32.to_le_bytes());
        h.extend_from_slice(&0i32.to_le_bytes());
        h.extend_from_slice(&0xFFFFu16.to_le_bytes());
        h.extend_from_slice(&0xFFFFu16.to_le_bytes());
        h.extend_from_slice(&[0u8; 32]);
        h.extend_from_slice(&1i32.to_le_bytes());
        push_pptr(&mut h, 0, 201);
        h.extend_from_slice(&0u32.to_le_bytes());
        push_pptr(&mut h, 0, 0);
        push_pptr(&mut h, 0, 0);
        push_pptr(&mut h, 0, 0);
        h.extend_from_slice(&0u32.to_le_bytes());
        h.extend_from_slice(&0u32.to_le_bytes());
        h.extend_from_slice(&0u32.to_le_bytes()); // hsr_extra_0
        h.extend_from_slice(&0u32.to_le_bytes()); // hsr_extra_1
        h.extend_from_slice(&0i32.to_le_bytes()); // quality
        h.extend_from_slice(&[0, 1, 0, 0]);
        push_pptr(&mut h, 0, 301);
        h.extend_from_slice(&1i32.to_le_bytes());
        push_pptr(&mut h, 0, 401);
        h.extend_from_slice(&0i32.to_le_bytes()); // blend_shape_weights len (no sorting_fudge)
        push_pptr(&mut h, 0, 501);

        let sf_h = make_test_sf([2019, 4, 34, 1], GameProfile::HonkaiStarRail, 137, [0; 16], h.len());
        let smr_h = UnitySkinnedMeshRenderer::parse(&sf_h, &h, &sf_h.objects[0]).unwrap();
        assert_eq!(smr_h.base.game_object.path_id, 101);
        assert_eq!(smr_h.base.materials[0].path_id, 201);
        assert_eq!(smr_h.mesh.path_id, 301);
        assert_eq!(smr_h.bones[0].path_id, 401);
        assert_eq!(smr_h.root_bone.path_id, 501);
    }
}
