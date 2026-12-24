//! Streaming Unity YAML `.anim` parser and compact binary `.oganim` v1 serializer.
//!
//! Matches `openzenless/viewer3d.py:_parse_unity_anim_stream_full` + `_unity_euler_deg_to_quat`
//! + `_decimate_curve_lists` + blendshape normalization + unique leaf-name aliasing.

use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, BufWriter, Write};
use std::path::{Path, PathBuf};

use rayon::prelude::*;

use crate::{atomic_replace_file, OgError, Result};

pub const OGANIM_MAGIC: &[u8; 8] = b"OGANIM01";
pub const OGANIM_VERSION: u32 = 1;

#[derive(Debug, Clone)]
pub struct AnimCurve {
    pub key: String,
    pub times: Vec<f32>,
    /// Flat row-major float32 values: length == `times.len() * dim`.
    pub values: Vec<f32>,
}

#[derive(Debug, Clone)]
pub struct AnimSection {
    pub dim: usize,
    pub curves: Vec<AnimCurve>,
    /// Unique leaf bone name -> index into `curves`.
    pub aliases: Vec<(String, u32)>,
}

impl AnimSection {
    fn new(dim: usize) -> Self {
        Self {
            dim,
            curves: Vec::new(),
            aliases: Vec::new(),
        }
    }
}

#[derive(Debug, Clone)]
pub struct ParsedUnityAnim {
    pub name: String,
    pub duration: f32,
    pub rot: AnimSection,
    pub pos: AnimSection,
    pub scale: AnimSection,
    pub blendshape: AnimSection,
}

fn trim_ascii_ws(mut b: &[u8]) -> &[u8] {
    while let Some(&f) = b.first() {
        if matches!(f, b' ' | b'\t' | b'\r' | b'\n') {
            b = &b[1..];
        } else {
            break;
        }
    }
    while let Some(&l) = b.last() {
        if matches!(l, b' ' | b'\t' | b'\r' | b'\n') {
            b = &b[..b.len() - 1];
        } else {
            break;
        }
    }
    b
}

fn strip_quotes(mut b: &[u8]) -> &[u8] {
    b = trim_ascii_ws(b);
    while let Some(&f) = b.first() {
        if f == b'\'' || f == b'"' {
            b = &b[1..];
        } else {
            break;
        }
    }
    while let Some(&l) = b.last() {
        if l == b'\'' || l == b'"' {
            b = &b[..b.len() - 1];
        } else {
            break;
        }
    }
    b
}

fn parse_f64_bytes(b: &[u8]) -> Option<f64> {
    let s = std::str::from_utf8(trim_ascii_ws(b)).ok()?;
    s.parse::<f64>().ok()
}

fn unity_euler_deg_to_quat(vals: &[f32]) -> Vec<f32> {
    let n = vals.len() / 3;
    let mut out = vec![0f32; n * 4];
    for i in 0..n {
        let rx = (f64::from(vals[i * 3])).to_radians() * 0.5;
        let ry = (f64::from(vals[i * 3 + 1])).to_radians() * 0.5;
        let rz = (f64::from(vals[i * 3 + 2])).to_radians() * 0.5;
        let (sx, cx) = rx.sin_cos();
        let (sy, cy) = ry.sin_cos();
        let (sz, cz) = rz.sin_cos();
        out[i * 4] = (cy * sx * cz + sy * cx * sz) as f32;
        out[i * 4 + 1] = (sy * cx * cz - cy * sx * sz) as f32;
        out[i * 4 + 2] = (cy * cx * sz - sy * sx * cz) as f32;
        out[i * 4 + 3] = (cy * cx * cz + sy * sx * sz) as f32;
    }
    out
}

fn decimate_vec_curve(times: &[f64], vals: &[f64], dim: usize, max_keys: usize) -> (Vec<f32>, Vec<f32>) {
    let n = times.len();
    if max_keys > 0 && n > max_keys {
        let step = (n / max_keys).max(1);
        let cap = (n / step) + 2;
        let mut out_t = Vec::with_capacity(cap);
        let mut out_v = Vec::with_capacity(cap * dim);
        let mut i = 0usize;
        while i < n - 1 {
            out_t.push(times[i] as f32);
            for d in 0..dim {
                out_v.push(vals[i * dim + d] as f32);
            }
            i += step;
        }
        out_t.push(times[n - 1] as f32);
        for d in 0..dim {
            out_v.push(vals[(n - 1) * dim + d] as f32);
        }
        (out_t, out_v)
    } else {
        let out_t = times.iter().map(|&t| t as f32).collect();
        let out_v = vals.iter().map(|&v| v as f32).collect();
        (out_t, out_v)
    }
}

fn upsert_curve(
    curves: &mut Vec<AnimCurve>,
    index_by_key: &mut HashMap<String, usize>,
    leaf_counts: &mut HashMap<String, usize>,
    leaf_order: &mut Vec<(String, String)>,
    key: String,
    times: Vec<f32>,
    values: Vec<f32>,
) {
    let leaf = key.rsplit('/').next().unwrap_or("");
    if !leaf.is_empty() {
        *leaf_counts.entry(leaf.to_string()).or_insert(0) += 1;
        leaf_order.push((leaf.to_string(), key.clone()));
    }
    if let Some(&idx) = index_by_key.get(&key) {
        curves[idx].times = times;
        curves[idx].values = values;
    } else {
        let idx = curves.len();
        index_by_key.insert(key.clone(), idx);
        curves.push(AnimCurve { key, times, values });
    }
}

fn build_unique_aliases(
    index_by_key: &HashMap<String, usize>,
    leaf_counts: &HashMap<String, usize>,
    leaf_order: &[(String, String)],
) -> Vec<(String, u32)> {
    let mut aliases = Vec::new();
    let mut seen_alias = HashMap::<String, ()>::new();
    for (leaf, full_key) in leaf_order {
        if leaf_counts.get(leaf).copied().unwrap_or(0) == 1
            && !index_by_key.contains_key(leaf)
            && seen_alias.insert(leaf.clone(), ()).is_none()
        {
            if let Some(&idx) = index_by_key.get(full_key) {
                aliases.push((leaf.clone(), idx as u32));
            }
        }
    }
    aliases
}

/// Stream-parse a Unity YAML `.anim` file with zero per-line `String` allocations.
pub fn parse_unity_anim_file(path: &Path, max_keys_per_curve: usize) -> Result<ParsedUnityAnim> {
    let fh = File::open(path)?;
    let mut reader = BufReader::with_capacity(256 * 1024, fh);
    let mut raw = Vec::with_capacity(512);

    let stem = path
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("clip")
        .to_string();
    let mut name = stem.clone();
    let mut stop_time = 0.0f64;

    let mut rot_curves = Vec::<AnimCurve>::new();
    let mut rot_idx = HashMap::<String, usize>::new();
    let mut rot_lc = HashMap::<String, usize>::new();
    let mut rot_le = Vec::<(String, String)>::new();

    let mut euler_curves = Vec::<AnimCurve>::new();
    let mut euler_idx = HashMap::<String, usize>::new();
    let mut euler_lc = HashMap::<String, usize>::new();
    let mut euler_le = Vec::<(String, String)>::new();

    let mut pos_curves = Vec::<AnimCurve>::new();
    let mut pos_idx = HashMap::<String, usize>::new();
    let mut pos_lc = HashMap::<String, usize>::new();
    let mut pos_le = Vec::<(String, String)>::new();

    let mut scale_curves = Vec::<AnimCurve>::new();
    let mut scale_idx = HashMap::<String, usize>::new();
    let mut scale_lc = HashMap::<String, usize>::new();
    let mut scale_le = Vec::<(String, String)>::new();

    let mut bs_curves = Vec::<AnimCurve>::new();
    let mut bs_idx = HashMap::<String, usize>::new();

    let mut section = 0u8; // 0=none, 1=rot, 2=euler, 3=pos, 4=scale, 5=float
    let mut sec_indent = 0usize;
    let mut cur_times = Vec::<f64>::new();
    let mut cur_vals = Vec::<f64>::new();
    let mut cur_float_vals = Vec::<f64>::new();
    let mut cur_time: Option<f64> = None;
    let mut cur_attr = String::new();

    let flush_float = |section: u8,
                       cur_times: &mut Vec<f64>,
                       cur_float_vals: &mut Vec<f64>,
                       cur_time: &mut Option<f64>,
                       cur_attr: &mut String,
                       bs_curves: &mut Vec<AnimCurve>,
                       bs_idx: &mut HashMap<String, usize>| {
        if section == 5 && !cur_times.is_empty() {
            if let Some(rest) = cur_attr.strip_prefix("blendShape.") {
                let bs_key = rest.trim();
                if !bs_key.is_empty() {
                    let (t_arr, mut v_arr) =
                        decimate_vec_curve(cur_times, cur_float_vals, 1, max_keys_per_curve);
                    let max_abs = v_arr
                        .iter()
                        .fold(0.0f32, |acc, &v| acc.max(v.abs()));
                    if max_abs > 1.5 {
                        for v in &mut v_arr {
                            *v = (*v / 100.0).clamp(0.0, 1.0);
                        }
                    }
                    let k = bs_key.to_string();
                    if let Some(&idx) = bs_idx.get(&k) {
                        bs_curves[idx].times = t_arr;
                        bs_curves[idx].values = v_arr;
                    } else {
                        bs_idx.insert(k.clone(), bs_curves.len());
                        bs_curves.push(AnimCurve {
                            key: k,
                            times: t_arr,
                            values: v_arr,
                        });
                    }
                }
            }
        }
        cur_times.clear();
        cur_float_vals.clear();
        *cur_time = None;
        cur_attr.clear();
    };

    loop {
        raw.clear();
        let n = reader.read_until(b'\n', &mut raw)?;
        if n == 0 {
            break;
        }
        let mut indent = 0usize;
        while indent < raw.len() && (raw[indent] == b' ' || raw[indent] == b'\t') {
            indent += 1;
        }
        let mut s = &raw[indent..];
        if s.is_empty() || s[0] == b'\r' || s[0] == b'\n' {
            continue;
        }
        let mut b0 = s[0];

        if section != 0 && indent <= sec_indent && b0 != b'-' {
            flush_float(
                section,
                &mut cur_times,
                &mut cur_float_vals,
                &mut cur_time,
                &mut cur_attr,
                &mut bs_curves,
                &mut bs_idx,
            );
            section = 0;
            cur_vals.clear();
        }

        if section == 0 {
            if b0 == b'm' {
                if let Some(rest) = s.strip_prefix(b"m_Name:") {
                    if name == stem {
                        let val = String::from_utf8_lossy(strip_quotes(rest)).into_owned();
                        if !val.is_empty() {
                            name = val;
                        }
                    }
                } else if let Some(rest) = s.strip_prefix(b"m_StopTime:") {
                    if let Some(v) = parse_f64_bytes(rest) {
                        if v > stop_time {
                            stop_time = v;
                        }
                    }
                } else if s.starts_with(b"m_RotationCurves:") {
                    section = if s.windows(2).any(|w| w == b"[]") { 0 } else { 1 };
                    sec_indent = indent;
                    cur_times.clear();
                    cur_vals.clear();
                    cur_float_vals.clear();
                    cur_time = None;
                    cur_attr.clear();
                } else if s.starts_with(b"m_EulerCurves:") {
                    section = if s.windows(2).any(|w| w == b"[]") { 0 } else { 2 };
                    sec_indent = indent;
                    cur_times.clear();
                    cur_vals.clear();
                    cur_float_vals.clear();
                    cur_time = None;
                    cur_attr.clear();
                } else if s.starts_with(b"m_PositionCurves:") {
                    section = if s.windows(2).any(|w| w == b"[]") { 0 } else { 3 };
                    sec_indent = indent;
                    cur_times.clear();
                    cur_vals.clear();
                    cur_float_vals.clear();
                    cur_time = None;
                    cur_attr.clear();
                } else if s.starts_with(b"m_ScaleCurves:") {
                    section = if s.windows(2).any(|w| w == b"[]") { 0 } else { 4 };
                    sec_indent = indent;
                    cur_times.clear();
                    cur_vals.clear();
                    cur_float_vals.clear();
                    cur_time = None;
                    cur_attr.clear();
                } else if s.starts_with(b"m_FloatCurves:") {
                    section = if s.windows(2).any(|w| w == b"[]") { 0 } else { 5 };
                    sec_indent = indent;
                    cur_times.clear();
                    cur_vals.clear();
                    cur_float_vals.clear();
                    cur_time = None;
                    cur_attr.clear();
                }
            }
            continue;
        }

        if b0 == b'-' {
            if s.starts_with(b"- curve:") {
                flush_float(
                    section,
                    &mut cur_times,
                    &mut cur_float_vals,
                    &mut cur_time,
                    &mut cur_attr,
                    &mut bs_curves,
                    &mut bs_idx,
                );
                cur_vals.clear();
                continue;
            }
            s = &s[1..];
            while let Some(&f) = s.first() {
                if f == b' ' || f == b'\t' {
                    s = &s[1..];
                } else {
                    break;
                }
            }
            if s.is_empty() {
                continue;
            }
            b0 = s[0];
        }

        if b0 == b't' {
            if let Some(rest) = s.strip_prefix(b"time:") {
                cur_time = parse_f64_bytes(rest);
            }
        } else if b0 == b'v' && cur_time.is_some() {
            if let Some(rest) = s.strip_prefix(b"value:") {
                let t = cur_time.unwrap();
                cur_time = None;
                if section == 5 {
                    if let Some(fv) = parse_f64_bytes(rest) {
                        cur_times.push(t);
                        cur_float_vals.push(fv);
                    }
                    continue;
                }
                if let (Some(lb), Some(rb)) = (
                    rest.iter().position(|&c| c == b'{'),
                    rest.iter().rposition(|&c| c == b'}'),
                ) {
                    if rb > lb {
                        let mut x = 0.0f64;
                        let mut y = 0.0f64;
                        let mut z = 0.0f64;
                        let mut w = 1.0f64;
                        let mut parsed_any = false;
                        for kv in rest[lb + 1..rb].split(|&c| c == b',') {
                            let Some(colon) = kv.iter().position(|&c| c == b':') else {
                                continue;
                            };
                            let ks = trim_ascii_ws(&kv[..colon]);
                            let Some(fv) = parse_f64_bytes(&kv[colon + 1..]) else {
                                continue;
                            };
                            parsed_any = true;
                            match ks {
                                b"x" => x = fv,
                                b"y" => y = fv,
                                b"z" => z = fv,
                                b"w" => w = fv,
                                _ => {}
                            }
                        }
                        if parsed_any {
                            cur_times.push(t);
                            cur_vals.push(x);
                            cur_vals.push(y);
                            cur_vals.push(z);
                            if section == 1 {
                                cur_vals.push(w);
                            }
                        }
                    }
                }
            }
        } else if section == 5 && b0 == b'a' {
            if let Some(rest) = s.strip_prefix(b"attribute:") {
                cur_attr = String::from_utf8_lossy(strip_quotes(rest)).into_owned();
            }
        } else if b0 == b'p' {
            if let Some(rest) = s.strip_prefix(b"path:") {
                if section == 5 {
                    continue;
                }
                let raw_path = String::from_utf8_lossy(strip_quotes(rest)).into_owned();
                if !cur_times.is_empty() {
                    let dim = if section == 1 { 4 } else { 3 };
                    let (t_arr, v_arr) =
                        decimate_vec_curve(&cur_times, &cur_vals, dim, max_keys_per_curve);
                    match section {
                        1 => upsert_curve(
                            &mut rot_curves,
                            &mut rot_idx,
                            &mut rot_lc,
                            &mut rot_le,
                            raw_path,
                            t_arr,
                            v_arr,
                        ),
                        2 => upsert_curve(
                            &mut euler_curves,
                            &mut euler_idx,
                            &mut euler_lc,
                            &mut euler_le,
                            raw_path,
                            t_arr,
                            v_arr,
                        ),
                        3 => upsert_curve(
                            &mut pos_curves,
                            &mut pos_idx,
                            &mut pos_lc,
                            &mut pos_le,
                            raw_path,
                            t_arr,
                            v_arr,
                        ),
                        4 => upsert_curve(
                            &mut scale_curves,
                            &mut scale_idx,
                            &mut scale_lc,
                            &mut scale_le,
                            raw_path,
                            t_arr,
                            v_arr,
                        ),
                        _ => {}
                    }
                }
                cur_times.clear();
                cur_vals.clear();
                cur_time = None;
            }
        }
    }

    flush_float(
        section,
        &mut cur_times,
        &mut cur_float_vals,
        &mut cur_time,
        &mut cur_attr,
        &mut bs_curves,
        &mut bs_idx,
    );

    // Match Python `load_unity_anim`: merge euler curves not already in `rot_curves`.
    let euler_aliases = build_unique_aliases(&euler_idx, &euler_lc, &euler_le);
    let rot_initial_aliases = build_unique_aliases(&rot_idx, &rot_lc, &rot_le);
    let mut rot_alias_set = HashMap::<String, ()>::new();
    for (al, _) in &rot_initial_aliases {
        rot_alias_set.insert(al.clone(), ());
    }

    let mut rot_aliases = rot_initial_aliases;
    for ec in euler_curves {
        if ec.values.is_empty() {
            continue;
        }
        if !rot_idx.contains_key(&ec.key) && !rot_alias_set.contains_key(&ec.key) {
            let qvals = unity_euler_deg_to_quat(&ec.values);
            let idx = rot_curves.len();
            rot_idx.insert(ec.key.clone(), idx);
            rot_curves.push(AnimCurve {
                key: ec.key,
                times: ec.times,
                values: qvals,
            });
        }
    }
    for (al, _e_idx) in euler_aliases {
        if !rot_idx.contains_key(&al) && !rot_alias_set.contains_key(&al) {
            if let Some((_, full_k)) = euler_le.iter().find(|(leaf, _)| leaf == &al) {
                if let Some(&r_idx) = rot_idx.get(full_k) {
                    rot_alias_set.insert(al.clone(), ());
                    rot_aliases.push((al, r_idx as u32));
                }
            }
        }
    }

    let mut max_t = stop_time;
    for curves in [&rot_curves, &pos_curves, &scale_curves, &bs_curves] {
        for c in curves {
            if let Some(&last) = c.times.last() {
                if f64::from(last) > max_t {
                    max_t = f64::from(last);
                }
            }
        }
    }

    let mut rot = AnimSection::new(4);
    rot.curves = rot_curves;
    rot.aliases = rot_aliases;
    let mut pos = AnimSection::new(3);
    pos.curves = pos_curves;
    pos.aliases = build_unique_aliases(&pos_idx, &pos_lc, &pos_le);
    let mut scale = AnimSection::new(3);
    scale.curves = scale_curves;
    scale.aliases = build_unique_aliases(&scale_idx, &scale_lc, &scale_le);
    let mut blendshape = AnimSection::new(1);
    blendshape.curves = bs_curves;

    Ok(ParsedUnityAnim {
        name,
        duration: max_t.max(0.001) as f32,
        rot,
        pos,
        scale,
        blendshape,
    })
}

fn write_f32_slice_le<W: Write>(w: &mut W, vals: &[f32]) -> Result<()> {
    let mut buf = Vec::with_capacity(vals.len() * 4);
    for &v in vals {
        buf.extend_from_slice(&v.to_le_bytes());
    }
    w.write_all(&buf)?;
    Ok(())
}

fn write_section<W: Write>(w: &mut W, sec: &AnimSection) -> Result<()> {
    w.write_all(&(sec.curves.len() as u32).to_le_bytes())?;
    for c in &sec.curves {
        let kb = c.key.as_bytes();
        w.write_all(&(kb.len() as u32).to_le_bytes())?;
        w.write_all(kb)?;
        w.write_all(&(c.times.len() as u32).to_le_bytes())?;
        write_f32_slice_le(w, &c.times)?;
        write_f32_slice_le(w, &c.values)?;
    }
    w.write_all(&(sec.aliases.len() as u32).to_le_bytes())?;
    for (alias, idx) in &sec.aliases {
        let ab = alias.as_bytes();
        w.write_all(&(ab.len() as u32).to_le_bytes())?;
        w.write_all(ab)?;
        w.write_all(&idx.to_le_bytes())?;
    }
    Ok(())
}

impl ParsedUnityAnim {
    /// Serialize parsed animation curves into compact little-endian `.oganim` v1 format.
    pub fn write_oganim<W: Write>(&self, w: &mut W) -> Result<()> {
        w.write_all(OGANIM_MAGIC)?;
        w.write_all(&OGANIM_VERSION.to_le_bytes())?;
        w.write_all(&self.duration.to_le_bytes())?;
        let nb = self.name.as_bytes();
        w.write_all(&(nb.len() as u32).to_le_bytes())?;
        w.write_all(nb)?;
        write_section(w, &self.rot)?;
        write_section(w, &self.pos)?;
        write_section(w, &self.scale)?;
        write_section(w, &self.blendshape)?;
        Ok(())
    }

    /// Atomically write `.oganim` v1 bytes to disk.
    pub fn save_oganim(&self, out_path: &Path) -> Result<()> {
        if let Some(parent) = out_path.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)?;
            }
        }
        let tmp_name = format!(
            ".{}.{}.tmp",
            out_path
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("clip.oganim"),
            std::process::id()
        );
        let tmp = out_path.with_file_name(tmp_name);
        let res = (|| -> Result<()> {
            let fh = File::create(&tmp)?;
            let mut bw = BufWriter::with_capacity(256 * 1024, fh);
            self.write_oganim(&mut bw)?;
            bw.flush()?;
            Ok(())
        })();
        if let Err(err) = res {
            let _ = fs::remove_file(&tmp);
            return Err(err);
        }
        atomic_replace_file(&tmp, out_path)
    }
}

/// Convert all `.anim` files in `in_dir` into `.oganim` files under `out_dir` using Rayon.
pub fn parse_anim_dir_to_oganim(
    in_dir: &Path,
    out_dir: &Path,
    max_keys_per_curve: usize,
) -> Result<(usize, usize)> {
    if !in_dir.is_dir() {
        return Err(OgError::InvalidFormat(format!(
            "Animation directory does not exist: {}",
            in_dir.display()
        )));
    }
    let mut anim_files: Vec<PathBuf> = fs::read_dir(in_dir)?
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_file()
                && p.extension()
                    .and_then(|e| e.to_str())
                    .is_some_and(|e| e.eq_ignore_ascii_case("anim"))
        })
        .collect();
    anim_files.sort();
    fs::create_dir_all(out_dir)?;

    let results: Vec<bool> = anim_files
        .par_iter()
        .map(|src| {
            let stem = src.file_stem().and_then(|s| s.to_str()).unwrap_or("clip");
            let dst = out_dir.join(format!("{stem}.oganim"));
            match parse_unity_anim_file(src, max_keys_per_curve) {
                Ok(parsed) => parsed.save_oganim(&dst).is_ok(),
                Err(_) => false,
            }
        })
        .collect();
    let ok = results.iter().filter(|&&b| b).count();
    let failed = results.len() - ok;
    Ok((ok, failed))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn parses_unity_anim_all_sections_euler_blendshape_alias_and_writes_oganim() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_anim_parse_{nanos}"));
        fs::create_dir_all(&tmp).unwrap();
        let anim_p = tmp.join("test_clip.anim");
        let yaml = concat!(
            "%YAML 1.1\n",
            "AnimationClip:\n",
            "  m_Name: Hero_Idle\n",
            "  m_RotationCurves:\n",
            "  - curve:\n",
            "      m_Curve:\n",
            "      - time: 0\n",
            "        value: {x: 0, y: 0, z: 0, w: 1}\n",
            "      - time: 1.5\n",
            "        value: {x: 0, y: 0.7071068, z: 0, w: 0.7071068}\n",
            "    path: Root/Pelvis\n",
            "  m_EulerCurves:\n",
            "  - curve:\n",
            "      m_Curve:\n",
            "      - time: 0\n",
            "        value: {x: 0, y: 90, z: 0}\n",
            "    path: Root/Head\n",
            "  m_PositionCurves:\n",
            "  - curve:\n",
            "      m_Curve:\n",
            "      - time: 0\n",
            "        value: {x: 1, y: 2, z: 3}\n",
            "    path: Root/Pelvis\n",
            "  m_ScaleCurves:\n",
            "  - curve:\n",
            "      m_Curve:\n",
            "      - time: 0\n",
            "        value: {x: 1, y: 1, z: 1}\n",
            "    path: Root/Pelvis\n",
            "  m_FloatCurves:\n",
            "  - curve:\n",
            "      m_Curve:\n",
            "      - time: 0\n",
            "        value: 0\n",
            "      - time: 0.5\n",
            "        value: 50\n",
            "    attribute: blendShape.Blink\n",
            "    path: Face\n",
            "  m_StopTime: 2.0\n",
        );
        fs::write(&anim_p, yaml).unwrap();

        let parsed = parse_unity_anim_file(&anim_p, 1200).unwrap();
        assert_eq!(parsed.name, "Hero_Idle");
        assert!((parsed.duration - 2.0).abs() < 1e-6);
        assert_eq!(parsed.rot.curves.len(), 2);
        assert!(parsed.rot.aliases.iter().any(|(a, _)| a == "Pelvis"));
        assert!(parsed.rot.aliases.iter().any(|(a, _)| a == "Head"));
        let head = parsed.rot.curves.iter().find(|c| c.key == "Root/Head").unwrap();
        assert!((head.values[1] - std::f32::consts::FRAC_1_SQRT_2).abs() < 1e-5);
        assert!((head.values[3] - std::f32::consts::FRAC_1_SQRT_2).abs() < 1e-5);
        assert_eq!(parsed.blendshape.curves.len(), 1);
        assert!((parsed.blendshape.curves[0].values[1] - 0.5).abs() < 1e-6);

        let mut bin = Vec::new();
        parsed.write_oganim(&mut bin).unwrap();
        assert_eq!(&bin[..8], OGANIM_MAGIC);
        assert_eq!(u32::from_le_bytes(bin[8..12].try_into().unwrap()), 1);

        let _ = fs::remove_dir_all(&tmp);
    }
}
