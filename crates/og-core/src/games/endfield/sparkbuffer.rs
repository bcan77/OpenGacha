//! Pure-Rust Arknights: Endfield `SparkBuffer` binary table (`.bytes`) to JSON decoder.
//!
//! Layout: 3×i32 LE header (`type_def_offset`, `root_def_offset`, `data_offset`),
//! followed by the type definition registry (Enums & Beans), root descriptor, and data section.

use std::collections::HashMap;

use serde_json::{Map, Number, Value};

use crate::{OgError, Result};

const MAX_TYPE_DEFS: usize = 100_000;
const MAX_ENUM_ITEMS: usize = 1_000_000;
const MAX_BEAN_FIELDS: usize = 10_000;
const MAX_CONTAINER_ITEMS: usize = 10_000_000;
const MAX_CSTR_LEN: usize = 1 << 20;

/// Decoded `SparkBuffer` table containing the root symbol name and JSON payload.
#[derive(Debug, Clone)]
pub struct SparkTable {
    pub name: String,
    pub data: Value,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
enum SparkType {
    Bool = 0,
    Byte = 1,
    Int = 2,
    Long = 3,
    Float = 4,
    Double = 5,
    Enum = 6,
    String = 7,
    Bean = 8,
    Array = 9,
    Map = 10,
}

impl SparkType {
    fn from_byte(b: u8) -> Result<Self> {
        match b {
            0 => Ok(Self::Bool),
            1 => Ok(Self::Byte),
            2 => Ok(Self::Int),
            3 => Ok(Self::Long),
            4 => Ok(Self::Float),
            5 => Ok(Self::Double),
            6 => Ok(Self::Enum),
            7 => Ok(Self::String),
            8 => Ok(Self::Bean),
            9 => Ok(Self::Array),
            10 => Ok(Self::Map),
            other => Err(OgError::InvalidFormat(format!(
                "Invalid SparkBuffer type tag: {other}"
            ))),
        }
    }

    #[inline]
    fn is_enum_or_bean(self) -> bool {
        matches!(self, Self::Enum | Self::Bean)
    }
}

struct EnumType {
    items: Vec<(i32, String)>,
}

impl EnumType {
    fn get_name(&self, value: i32) -> String {
        for (v, name) in &self.items {
            if *v == value {
                return name.clone();
            }
        }
        value.to_string()
    }
}

struct BeanField {
    name: String,
    field_type: SparkType,
    type2: Option<SparkType>,
    type3: Option<SparkType>,
    type_hash: Option<i32>,
    type_hash2: Option<i32>,
}

struct BeanType {
    fields: Vec<BeanField>,
}

struct RootDef {
    field_type: SparkType,
    name: String,
    type_hash: Option<i32>,
    type2: Option<SparkType>,
    type3: Option<SparkType>,
    type_hash2: Option<i32>,
}

struct TypeRegistry {
    beans: HashMap<i32, BeanType>,
    enums: HashMap<i32, EnumType>,
}

impl TypeRegistry {
    fn new() -> Self {
        Self {
            beans: HashMap::new(),
            enums: HashMap::new(),
        }
    }

    fn get_bean(&self, hash: i32) -> Result<&BeanType> {
        self.beans.get(&hash).ok_or_else(|| {
            OgError::InvalidFormat(format!("Unknown SparkBuffer Bean hash: 0x{hash:08X}"))
        })
    }

    fn get_enum(&self, hash: i32) -> Result<&EnumType> {
        self.enums.get(&hash).ok_or_else(|| {
            OgError::InvalidFormat(format!("Unknown SparkBuffer Enum hash: 0x{hash:08X}"))
        })
    }
}

struct SparkReader<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> SparkReader<'a> {
    fn new(data: &'a [u8]) -> Self {
        Self { data, pos: 0 }
    }

    fn seek(&mut self, offset: usize) -> Result<()> {
        if offset > self.data.len() {
            return Err(OgError::InvalidFormat(format!(
                "SparkBuffer seek out of bounds: {offset} > {}",
                self.data.len()
            )));
        }
        self.pos = offset;
        Ok(())
    }

    fn seek_signed(&mut self, offset: i32) -> Result<()> {
        if offset < 0 {
            return Err(OgError::InvalidFormat(format!(
                "SparkBuffer negative offset: {offset}"
            )));
        }
        self.seek(offset as usize)
    }

    fn skip(&mut self, n: usize) -> Result<()> {
        let next = self.pos.checked_add(n).ok_or_else(|| {
            OgError::InvalidFormat("SparkBuffer skip overflow".into())
        })?;
        self.seek(next)
    }

    fn align4(&mut self) -> Result<()> {
        let aligned = (self.pos + 3) & !3;
        self.pos = aligned.min(self.data.len());
        Ok(())
    }

    fn align8(&mut self) -> Result<()> {
        let aligned = (self.pos + 7) & !7;
        self.pos = aligned.min(self.data.len());
        Ok(())
    }

    fn read_u8(&mut self) -> Result<u8> {
        if self.pos >= self.data.len() {
            return Err(OgError::InvalidFormat("Unexpected EOF in SparkBuffer (u8)".into()));
        }
        let b = self.data[self.pos];
        self.pos += 1;
        Ok(b)
    }

    fn read_bool(&mut self) -> Result<bool> {
        Ok(self.read_u8()? != 0)
    }

    fn read_i32(&mut self) -> Result<i32> {
        if self.pos + 4 > self.data.len() {
            return Err(OgError::InvalidFormat("Unexpected EOF in SparkBuffer (i32)".into()));
        }
        let v = i32::from_le_bytes(self.data[self.pos..self.pos + 4].try_into().unwrap());
        self.pos += 4;
        Ok(v)
    }

    fn read_aligned_i64(&mut self) -> Result<i64> {
        self.align8()?;
        if self.pos + 8 > self.data.len() {
            return Err(OgError::InvalidFormat("Unexpected EOF in SparkBuffer (i64)".into()));
        }
        let v = i64::from_le_bytes(self.data[self.pos..self.pos + 8].try_into().unwrap());
        self.pos += 8;
        Ok(v)
    }

    fn read_f32(&mut self) -> Result<f32> {
        if self.pos + 4 > self.data.len() {
            return Err(OgError::InvalidFormat("Unexpected EOF in SparkBuffer (f32)".into()));
        }
        let v = f32::from_le_bytes(self.data[self.pos..self.pos + 4].try_into().unwrap());
        self.pos += 4;
        Ok(v)
    }

    fn read_aligned_f64(&mut self) -> Result<f64> {
        self.align8()?;
        if self.pos + 8 > self.data.len() {
            return Err(OgError::InvalidFormat("Unexpected EOF in SparkBuffer (f64)".into()));
        }
        let v = f64::from_le_bytes(self.data[self.pos..self.pos + 8].try_into().unwrap());
        self.pos += 8;
        Ok(v)
    }

    fn read_spark_type(&mut self) -> Result<SparkType> {
        SparkType::from_byte(self.read_u8()?)
    }

    fn read_cstr(&mut self) -> Result<String> {
        let start = self.pos;
        let max_end = self.data.len().min(start.saturating_add(MAX_CSTR_LEN));
        let mut end = start;
        while end < max_end && self.data[end] != 0 {
            end += 1;
        }
        let s = std::str::from_utf8(&self.data[start..end])
            .map(|s| s.to_owned())
            .unwrap_or_else(|_| String::from_utf8_lossy(&self.data[start..end]).into_owned());
        self.pos = if end < self.data.len() && self.data[end] == 0 {
            end + 1
        } else {
            end
        };
        Ok(s)
    }

    fn read_string_at_offset(&mut self) -> Result<String> {
        let offset = self.read_i32()?;
        if offset == -1 {
            return Ok(String::new());
        }
        let old = self.pos;
        self.seek_signed(offset)?;
        let s = self.read_cstr()?;
        self.pos = old;
        Ok(s)
    }
}

#[inline]
fn f64_to_json(v: f64) -> Value {
    Number::from_f64(v).map(Value::Number).unwrap_or(Value::Null)
}

fn parse_type_definitions(r: &mut SparkReader<'_>, registry: &mut TypeRegistry) -> Result<()> {
    let count = r.read_i32()?;
    if count < 0 || (count as usize) > MAX_TYPE_DEFS {
        return Err(OgError::InvalidFormat(format!(
            "Invalid SparkBuffer type definition count: {count}"
        )));
    }
    for _ in 0..count {
        let st = r.read_spark_type()?;
        r.align4()?;
        match st {
            SparkType::Enum => {
                let type_hash = r.read_i32()?;
                let _name = r.read_cstr()?;
                r.align4()?;
                let item_count = r.read_i32()?;
                if item_count < 0 || (item_count as usize) > MAX_ENUM_ITEMS {
                    return Err(OgError::InvalidFormat(format!(
                        "Invalid SparkBuffer enum item count: {item_count}"
                    )));
                }
                let mut items = Vec::with_capacity(item_count as usize);
                for _ in 0..item_count {
                    let item_name = r.read_cstr()?;
                    r.align4()?;
                    let item_value = r.read_i32()?;
                    items.push((item_value, item_name));
                }
                registry.enums.insert(type_hash, EnumType { items });
            }
            SparkType::Bean => {
                let type_hash = r.read_i32()?;
                let _name = r.read_cstr()?;
                r.align4()?;
                let field_count = r.read_i32()?;
                if field_count < 0 || (field_count as usize) > MAX_BEAN_FIELDS {
                    return Err(OgError::InvalidFormat(format!(
                        "Invalid SparkBuffer bean field count: {field_count}"
                    )));
                }
                let mut fields = Vec::with_capacity(field_count as usize);
                for _ in 0..field_count {
                    let name = r.read_cstr()?;
                    let field_type = r.read_spark_type()?;
                    let mut type2 = None;
                    let mut type3 = None;
                    let mut f_hash = None;
                    let mut f_hash2 = None;
                    match field_type {
                        SparkType::Bool
                        | SparkType::Byte
                        | SparkType::Int
                        | SparkType::Long
                        | SparkType::Float
                        | SparkType::Double
                        | SparkType::String => {}
                        SparkType::Enum | SparkType::Bean => {
                            r.align4()?;
                            f_hash = Some(r.read_i32()?);
                        }
                        SparkType::Array => {
                            let t2 = r.read_spark_type()?;
                            type2 = Some(t2);
                            if t2.is_enum_or_bean() {
                                r.align4()?;
                                f_hash = Some(r.read_i32()?);
                            }
                        }
                        SparkType::Map => {
                            let t2 = r.read_spark_type()?;
                            let t3 = r.read_spark_type()?;
                            type2 = Some(t2);
                            type3 = Some(t3);
                            if t2.is_enum_or_bean() {
                                r.align4()?;
                                f_hash = Some(r.read_i32()?);
                            }
                            if t3.is_enum_or_bean() {
                                r.align4()?;
                                f_hash2 = Some(r.read_i32()?);
                            }
                        }
                    }
                    fields.push(BeanField {
                        name,
                        field_type,
                        type2,
                        type3,
                        type_hash: f_hash,
                        type_hash2: f_hash2,
                    });
                }
                registry.beans.insert(type_hash, BeanType { fields });
            }
            other => {
                return Err(OgError::InvalidFormat(format!(
                    "Unexpected type in SparkBuffer type definition section: {other:?}"
                )));
            }
        }
    }
    Ok(())
}

fn parse_root_def(r: &mut SparkReader<'_>) -> Result<RootDef> {
    let field_type = r.read_spark_type()?;
    let name = r.read_cstr()?;
    let mut type_hash = None;
    let mut type2 = None;
    let mut type3 = None;
    let mut type_hash2 = None;

    if field_type.is_enum_or_bean() {
        r.align4()?;
        type_hash = Some(r.read_i32()?);
    }
    if field_type == SparkType::Map {
        let t2 = r.read_spark_type()?;
        let t3 = r.read_spark_type()?;
        type2 = Some(t2);
        type3 = Some(t3);
        if t2.is_enum_or_bean() {
            r.align4()?;
            type_hash = Some(r.read_i32()?);
        }
        if t3.is_enum_or_bean() {
            r.align4()?;
            type_hash2 = Some(r.read_i32()?);
        }
    }

    Ok(RootDef {
        field_type,
        name,
        type_hash,
        type2,
        type3,
        type_hash2,
    })
}

fn read_bean_value(
    r: &mut SparkReader<'_>,
    bean: &BeanType,
    registry: &TypeRegistry,
    is_pointer: bool,
    depth: usize,
) -> Result<Value> {
    if depth > 64 {
        return Err(OgError::InvalidFormat("SparkBuffer recursion depth exceeded".into()));
    }
    let pointer_origin = if is_pointer {
        let offset = r.read_i32()?;
        if offset == -1 {
            return Ok(Value::Null);
        }
        let origin = r.pos;
        r.seek_signed(offset)?;
        Some(origin)
    } else {
        None
    };

    let mut obj = Map::with_capacity(bean.fields.len());
    for (i, field) in bean.fields.iter().enumerate() {
        let origin = if field.field_type == SparkType::Array {
            let offset = r.read_i32()?;
            if offset == -1 {
                obj.insert(field.name.clone(), Value::Null);
                continue;
            }
            let o = r.pos;
            r.seek_signed(offset)?;
            Some(o)
        } else {
            None
        };

        let val = match field.field_type {
            SparkType::Array => read_array_value(r, field, registry, depth + 1)?,
            SparkType::Int | SparkType::Enum => Value::Number(r.read_i32()?.into()),
            SparkType::Long => Value::Number(r.read_aligned_i64()?.into()),
            SparkType::Float => f64_to_json(f64::from(r.read_f32()?)),
            SparkType::Double => f64_to_json(r.read_aligned_f64()?),
            SparkType::String => Value::String(r.read_string_at_offset()?),
            SparkType::Bean => {
                let child = registry.get_bean(field.type_hash.unwrap_or(0))?;
                read_bean_value(r, child, registry, true, depth + 1)?
            }
            SparkType::Bool => {
                let b = r.read_bool()?;
                if i + 1 < bean.fields.len() && bean.fields[i + 1].field_type != SparkType::Bool {
                    r.align4()?;
                }
                Value::Bool(b)
            }
            SparkType::Map => read_map_value(r, field, registry, depth + 1)?,
            SparkType::Byte => {
                return Err(OgError::InvalidFormat(
                    "Unsupported Byte field inside SparkBuffer Bean".into(),
                ));
            }
        };

        obj.insert(field.name.clone(), val);
        if let Some(o) = origin {
            r.pos = o;
        }
    }

    if let Some(o) = pointer_origin {
        r.pos = o;
    }
    Ok(Value::Object(obj))
}

fn read_array_value(
    r: &mut SparkReader<'_>,
    field: &BeanField,
    registry: &TypeRegistry,
    depth: usize,
) -> Result<Value> {
    let count = r.read_i32()?;
    if count < 0 || (count as usize) > MAX_CONTAINER_ITEMS {
        return Err(OgError::InvalidFormat(format!(
            "Invalid SparkBuffer array item count: {count}"
        )));
    }
    let item_type = field.type2.ok_or_else(|| {
        OgError::InvalidFormat("SparkBuffer array field missing element type".into())
    })?;
    let mut arr = Vec::with_capacity((count as usize).min(65_536));
    for _ in 0..count {
        let item = match item_type {
            SparkType::String => Value::String(r.read_string_at_offset()?),
            SparkType::Bean => {
                let child = registry.get_bean(field.type_hash.unwrap_or(0))?;
                read_bean_value(r, child, registry, true, depth + 1)?
            }
            SparkType::Float => f64_to_json(f64::from(r.read_f32()?)),
            SparkType::Long => Value::Number(r.read_aligned_i64()?.into()),
            SparkType::Int | SparkType::Enum => Value::Number(r.read_i32()?.into()),
            SparkType::Bool => Value::Bool(r.read_bool()?),
            SparkType::Double => f64_to_json(r.read_aligned_f64()?),
            other => {
                return Err(OgError::InvalidFormat(format!(
                    "Unsupported SparkBuffer array element type: {other:?}"
                )));
            }
        };
        arr.push(item);
    }
    Ok(Value::Array(arr))
}

fn read_map_value(
    r: &mut SparkReader<'_>,
    field: &BeanField,
    registry: &TypeRegistry,
    depth: usize,
) -> Result<Value> {
    let map_offset = r.read_i32()?;
    if map_offset == -1 {
        return Ok(Value::Null);
    }
    let origin = r.pos;
    r.seek_signed(map_offset)?;
    let key_type = field
        .type2
        .ok_or_else(|| OgError::InvalidFormat("SparkBuffer map missing key type".into()))?;
    let val_type = field
        .type3
        .ok_or_else(|| OgError::InvalidFormat("SparkBuffer map missing value type".into()))?;
    let val = read_map_entries(r, key_type, val_type, field.type_hash2, registry, depth + 1)?;
    r.pos = origin;
    Ok(val)
}

fn read_map_entries(
    r: &mut SparkReader<'_>,
    key_type: SparkType,
    val_type: SparkType,
    val_type_hash: Option<i32>,
    registry: &TypeRegistry,
    depth: usize,
) -> Result<Value> {
    let kv_count = r.read_i32()?;
    if kv_count < 0 || (kv_count as usize) > MAX_CONTAINER_ITEMS {
        return Err(OgError::InvalidFormat(format!(
            "Invalid SparkBuffer map entry count: {kv_count}"
        )));
    }
    r.skip((kv_count as usize).checked_mul(8).ok_or_else(|| {
        OgError::InvalidFormat("SparkBuffer map bucket table overflow".into())
    })?)?;

    let mut map = Map::with_capacity((kv_count as usize).min(65_536));
    for _ in 0..kv_count {
        let key = match key_type {
            SparkType::String => r.read_string_at_offset()?,
            SparkType::Int => r.read_i32()?.to_string(),
            SparkType::Long => r.read_aligned_i64()?.to_string(),
            other => {
                return Err(OgError::InvalidFormat(format!(
                    "Unsupported SparkBuffer map key type: {other:?}"
                )));
            }
        };
        let mut is_bool = false;
        let val = match val_type {
            SparkType::Bean => {
                let child = registry.get_bean(val_type_hash.unwrap_or(0))?;
                read_bean_value(r, child, registry, true, depth + 1)?
            }
            SparkType::String => Value::String(r.read_string_at_offset()?),
            SparkType::Int => Value::Number(r.read_i32()?.into()),
            SparkType::Long => Value::Number(r.read_aligned_i64()?.into()),
            SparkType::Double => f64_to_json(r.read_aligned_f64()?),
            SparkType::Float => f64_to_json(f64::from(r.read_f32()?)),
            SparkType::Enum => {
                let v = r.read_i32()?;
                let et = registry.get_enum(val_type_hash.unwrap_or(0))?;
                Value::String(et.get_name(v))
            }
            SparkType::Bool => {
                is_bool = true;
                Value::Bool(r.read_bool()?)
            }
            other => {
                return Err(OgError::InvalidFormat(format!(
                    "Unsupported SparkBuffer map value type: {other:?}"
                )));
            }
        };
        map.insert(key, val);
        if is_bool {
            r.align4()?;
        }
    }
    Ok(Value::Object(map))
}

/// Parse a raw Endfield `SparkBuffer` `.bytes` payload into `(root_name, JSON)`.
pub fn parse_spark_buffer(bytes: &[u8]) -> Result<SparkTable> {
    if bytes.len() < 12 {
        return Err(OgError::InvalidFormat(
            "SparkBuffer payload shorter than 12-byte header".into(),
        ));
    }
    let mut r = SparkReader::new(bytes);
    let type_def_offset = r.read_i32()?;
    let root_def_offset = r.read_i32()?;
    let data_offset = r.read_i32()?;

    r.seek_signed(type_def_offset)?;
    let mut registry = TypeRegistry::new();
    parse_type_definitions(&mut r, &mut registry)?;

    r.seek_signed(root_def_offset)?;
    let root = parse_root_def(&mut r)?;

    r.seek_signed(data_offset)?;
    let data = match root.field_type {
        SparkType::Bean => {
            let bean = registry.get_bean(root.type_hash.unwrap_or(0))?;
            read_bean_value(&mut r, bean, &registry, false, 0)?
        }
        SparkType::Map => {
            let kt = root.type2.ok_or_else(|| {
                OgError::InvalidFormat("SparkBuffer root map missing key type".into())
            })?;
            let vt = root.type3.ok_or_else(|| {
                OgError::InvalidFormat("SparkBuffer root map missing value type".into())
            })?;
            read_map_entries(&mut r, kt, vt, root.type_hash2, &registry, 0)?
        }
        other => {
            return Err(OgError::InvalidFormat(format!(
                "Unsupported SparkBuffer root type: {other:?}"
            )));
        }
    };

    Ok(SparkTable {
        name: root.name,
        data,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pad4(v: &mut Vec<u8>) {
        while v.len() % 4 != 0 {
            v.push(0);
        }
    }

    #[test]
    fn parses_root_map_with_bean_and_enum() {
        let mut type_defs = Vec::new();
        type_defs.extend_from_slice(&2i32.to_le_bytes()); // 2 type defs

        // Enum hash 0x10: Element { FIRE=1, ICE=2 }
        type_defs.push(SparkType::Enum as u8);
        pad4(&mut type_defs);
        type_defs.extend_from_slice(&0x10i32.to_le_bytes());
        type_defs.extend_from_slice(b"Element\0");
        pad4(&mut type_defs);
        type_defs.extend_from_slice(&2i32.to_le_bytes());
        type_defs.extend_from_slice(b"FIRE\0");
        pad4(&mut type_defs);
        type_defs.extend_from_slice(&1i32.to_le_bytes());
        type_defs.extend_from_slice(b"ICE\0");
        pad4(&mut type_defs);
        type_defs.extend_from_slice(&2i32.to_le_bytes());

        // Bean hash 0x20: Operator { name: String, elem: Enum(0x10), flag: Bool, hp: Int }
        type_defs.push(SparkType::Bean as u8);
        pad4(&mut type_defs);
        type_defs.extend_from_slice(&0x20i32.to_le_bytes());
        type_defs.extend_from_slice(b"Operator\0");
        pad4(&mut type_defs);
        type_defs.extend_from_slice(&4i32.to_le_bytes());

        type_defs.extend_from_slice(b"name\0");
        type_defs.push(SparkType::String as u8);

        type_defs.extend_from_slice(b"elem\0");
        type_defs.push(SparkType::Enum as u8);
        pad4(&mut type_defs);
        type_defs.extend_from_slice(&0x10i32.to_le_bytes());

        type_defs.extend_from_slice(b"flag\0");
        type_defs.push(SparkType::Bool as u8);

        type_defs.extend_from_slice(b"hp\0");
        type_defs.push(SparkType::Int as u8);

        // Root def: Map<String, Bean(0x20)>
        let mut root_def = Vec::new();
        root_def.push(SparkType::Map as u8);
        root_def.extend_from_slice(b"Operators\0");
        root_def.push(SparkType::String as u8);
        root_def.push(SparkType::Bean as u8);
        pad4(&mut root_def);
        root_def.extend_from_slice(&0x20i32.to_le_bytes());

        let type_def_off = 12usize;
        pad4(&mut type_defs);
        let root_def_off = type_def_off + type_defs.len();
        let mut data_off = root_def_off + root_def.len();
        while data_off % 8 != 0 {
            data_off += 1;
        }

        let mut buf = vec![0u8; data_off];
        buf[0..4].copy_from_slice(&(type_def_off as i32).to_le_bytes());
        buf[4..8].copy_from_slice(&(root_def_off as i32).to_le_bytes());
        buf[8..12].copy_from_slice(&(data_off as i32).to_le_bytes());
        buf[type_def_off..type_def_off + type_defs.len()].copy_from_slice(&type_defs);
        buf[root_def_off..root_def_off + root_def.len()].copy_from_slice(&root_def);

        // Data: root map (1 entry)
        let str_key_off = data_off + 4 + 8 + 8;
        let bean_off = str_key_off + 12;
        let str_val_off = bean_off + 16;

        buf.extend_from_slice(&1i32.to_le_bytes()); // kv_count
        buf.extend_from_slice(&[0u8; 8]); // bucket skip
        buf.extend_from_slice(&(str_key_off as i32).to_le_bytes());
        buf.extend_from_slice(&(bean_off as i32).to_le_bytes());

        assert_eq!(buf.len(), str_key_off);
        buf.extend_from_slice(b"chr_0001\0\0\0\0");
        assert_eq!(buf.len(), bean_off);
        buf.extend_from_slice(&(str_val_off as i32).to_le_bytes()); // name ptr
        buf.extend_from_slice(&2i32.to_le_bytes()); // elem = ICE (2)
        buf.push(1); // flag = true
        pad4(&mut buf);
        buf.extend_from_slice(&950i32.to_le_bytes()); // hp = 950
        assert_eq!(buf.len(), str_val_off);
        buf.extend_from_slice(b"Endministrator\0");

        let tbl = parse_spark_buffer(&buf).unwrap();
        assert_eq!(tbl.name, "Operators");
        let op = &tbl.data["chr_0001"];
        assert_eq!(op["name"], "Endministrator");
        assert_eq!(op["elem"], 2);
        assert_eq!(op["flag"], true);
        assert_eq!(op["hp"], 950);
    }
}
