//! Pure-Rust Unity `Light`, `Transform` hierarchy, and `RenderSettings` extractor for ZZZ maps.

use std::collections::{HashMap, HashSet};

use serde::Serialize;

use crate::unity::{UnityTransform, UnityWorkspace};
use crate::{OzError, Result};

/// Parsed Unity `Light` component parameters in normalized scene-ready units.
#[derive(Debug, Clone, PartialEq)]
pub struct ParsedLightRaw {
    pub go_path_id: i64,
    pub light_type: &'static str,
    pub color: [f64; 3],
    pub intensity: f64,
    pub range: f64,
    pub spot_angle: f64,
}

/// Serializable `scene_lights.json` light entry in glTF coordinate space.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct SceneLightEntry {
    #[serde(rename = "type")]
    pub light_type: String,
    pub pos: [f64; 3],
    pub dir: [f64; 3],
    pub color: [f64; 3],
    pub intensity: f64,
    pub range: f64,
    pub spot_angle: f64,
}

/// Serializable Unity `RenderSettings` ambient + fog snapshot.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct SceneRenderSettings {
    pub ambient_sky: [f64; 3],
    pub ambient_ground: [f64; 3],
    pub fog_enabled: bool,
    pub fog_color: [f64; 3],
}

impl Default for SceneRenderSettings {
    fn default() -> Self {
        Self {
            ambient_sky: [0.55, 0.62, 0.75],
            ambient_ground: [0.22, 0.24, 0.28],
            fog_enabled: false,
            fog_color: [0.5, 0.5, 0.5],
        }
    }
}

/// Percentile spatial bounding box around active map lights.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct SceneLightBounds {
    pub min: [f64; 3],
    pub max: [f64; 3],
    pub center: [f64; 3],
    pub radius: f64,
}

/// Full `scene_lights.json` payload matching OpenZenless Blender & 3D Viewer schema.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct SceneLightsDoc {
    pub map: String,
    pub render_settings: SceneRenderSettings,
    pub directional: Vec<SceneLightEntry>,
    pub lights: Vec<SceneLightEntry>,
    pub bounds: SceneLightBounds,
}

#[inline]
fn round_decimals(v: f64, decimals: u32) -> f64 {
    let scale = 10f64.powi(decimals as i32);
    (v * scale).round() / scale
}

#[inline]
fn read_i32_le(data: &[u8], off: usize) -> i32 {
    i32::from_le_bytes(data[off..off + 4].try_into().unwrap())
}

#[inline]
fn read_i64_le(data: &[u8], off: usize) -> i64 {
    i64::from_le_bytes(data[off..off + 8].try_into().unwrap())
}

#[inline]
fn read_f32_le(data: &[u8], off: usize) -> f32 {
    f32::from_le_bytes(data[off..off + 4].try_into().unwrap())
}

/// Parse raw Unity `Light` (`class_id == 108`) component bytes.
pub fn parse_unity_light_raw(data: &[u8]) -> Option<ParsedLightRaw> {
    if data.len() < 56 {
        return None;
    }
    let _go_fid = read_i32_le(data, 0);
    let go_pid = read_i64_le(data, 4);
    let enabled = data[12] != 0;
    if !enabled {
        return None;
    }
    let ltype_i = read_i32_le(data, 16);
    let r = read_f32_le(data, 24);
    let g = read_f32_le(data, 28);
    let b = read_f32_le(data, 32);
    let intensity = read_f32_le(data, 40);
    let rng = read_f32_le(data, 44);
    let spot_angle = read_f32_le(data, 48);

    if ![r, g, b, intensity, rng, spot_angle]
        .iter()
        .all(|v| v.is_finite())
    {
        return None;
    }
    if intensity <= 0.01 || (r + g + b) < 0.01 {
        return None;
    }
    let light_type = match ltype_i {
        0 => "spot",
        1 => "directional",
        2 => "point",
        3 => "area",
        _ => "point",
    };

    Some(ParsedLightRaw {
        go_path_id: go_pid,
        light_type,
        color: [
            round_decimals(f64::from(r).clamp(0.0, 2.0), 3),
            round_decimals(f64::from(g).clamp(0.0, 2.0), 3),
            round_decimals(f64::from(b).clamp(0.0, 2.0), 3),
        ],
        intensity: round_decimals(f64::from(intensity).clamp(0.05, 50.0), 3),
        range: round_decimals(f64::from(rng).clamp(0.25, 250.0), 3),
        spot_angle: round_decimals(f64::from(spot_angle).clamp(5.0, 175.0), 2),
    })
}

/// Parse raw Unity `RenderSettings` (`class_id == 104`) bytes into ambient + fog colors.
pub fn parse_unity_render_settings_raw(data: &[u8]) -> SceneRenderSettings {
    let mut res = SceneRenderSettings::default();
    if data.len() < 0x54 {
        return res;
    }
    let valid_rgb = |vals: [f32; 3]| -> bool {
        vals.iter()
            .all(|x| x.is_finite() && (0.0..=2.0).contains(x))
            && (vals[0] + vals[1] + vals[2]) > 0.02
    };

    res.fog_enabled = (data[0] & 1) != 0;
    let fog_rgb = [
        read_f32_le(data, 0x04),
        read_f32_le(data, 0x08),
        read_f32_le(data, 0x0C),
    ];
    if valid_rgb(fog_rgb) {
        res.fog_color = fog_rgb.map(|v| round_decimals(f64::from(v).clamp(0.0, 1.0), 3));
    }
    let sky_rgb = [
        read_f32_le(data, 0x24),
        read_f32_le(data, 0x28),
        read_f32_le(data, 0x2C),
    ];
    if valid_rgb(sky_rgb) {
        res.ambient_sky = sky_rgb.map(|v| round_decimals(f64::from(v).clamp(0.0, 1.5), 3));
    }
    let grd_rgb = [
        read_f32_le(data, 0x44),
        read_f32_le(data, 0x48),
        read_f32_le(data, 0x4C),
    ];
    if valid_rgb(grd_rgb) {
        res.ambient_ground = grd_rgb.map(|v| round_decimals(f64::from(v).clamp(0.0, 1.5), 3));
    }
    res
}

fn quat_to_mat3(q: [f32; 4]) -> [[f64; 3]; 3] {
    let (mut x, mut y, mut z, mut w) = (
        f64::from(q[0]),
        f64::from(q[1]),
        f64::from(q[2]),
        f64::from(q[3]),
    );
    let n = (x * x + y * y + z * z + w * w).sqrt();
    if n > 1e-8 {
        x /= n;
        y /= n;
        z /= n;
        w /= n;
    } else {
        x = 0.0;
        y = 0.0;
        z = 0.0;
        w = 1.0;
    }
    let (xx, yy, zz) = (x * x, y * y, z * z);
    let (xy, xz, yz) = (x * y, x * z, y * z);
    let (wx, wy, wz) = (w * x, w * y, w * z);
    [
        [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)],
        [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)],
        [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)],
    ]
}

fn trs_unity_mat4(pos: [f32; 3], rot: [f32; 4], scale: [f32; 3]) -> [[f64; 4]; 4] {
    let r3 = quat_to_mat3(rot);
    let (sx, sy, sz) = (
        f64::from(scale[0]),
        f64::from(scale[1]),
        f64::from(scale[2]),
    );
    [
        [
            r3[0][0] * sx,
            r3[0][1] * sy,
            r3[0][2] * sz,
            f64::from(pos[0]),
        ],
        [
            r3[1][0] * sx,
            r3[1][1] * sy,
            r3[1][2] * sz,
            f64::from(pos[1]),
        ],
        [
            r3[2][0] * sx,
            r3[2][1] * sy,
            r3[2][2] * sz,
            f64::from(pos[2]),
        ],
        [0.0, 0.0, 0.0, 1.0],
    ]
}

fn mat4_mul(a: &[[f64; 4]; 4], b: &[[f64; 4]; 4]) -> [[f64; 4]; 4] {
    let mut out = [[0.0f64; 4]; 4];
    for i in 0..4 {
        for j in 0..4 {
            out[i][j] =
                a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j] + a[i][3] * b[3][j];
        }
    }
    out
}

fn resolve_transform_world(
    ws: &UnityWorkspace,
    cab_idx: usize,
    go_pid: i64,
    tr_by_go: &HashMap<(usize, i64), (usize, i64, UnityTransform)>,
    tr_by_pid: &HashMap<(usize, i64), UnityTransform>,
) -> Option<([f64; 3], [f64; 3])> {
    let (mut cur_cab, mut cur_pid, cur_tr) = tr_by_go.get(&(cab_idx, go_pid))?.clone();
    let mut chain: Vec<UnityTransform> = Vec::with_capacity(16);
    let mut seen: HashSet<(usize, i64)> = HashSet::new();
    chain.push(cur_tr.clone());
    seen.insert((cur_cab, cur_pid));

    let mut cur_father = cur_tr.father;
    for _ in 0..64 {
        if cur_father.is_null() {
            break;
        }
        let next_key = if cur_father.file_id == 0 {
            (cur_cab, cur_father.path_id)
        } else if let Some((nci, _)) = ws.resolve_pptr(cur_cab, cur_father) {
            (nci, cur_father.path_id)
        } else {
            break;
        };
        if !seen.insert(next_key) {
            break;
        }
        let Some(parent_tr) = tr_by_pid.get(&next_key) else {
            break;
        };
        cur_cab = next_key.0;
        cur_pid = next_key.1;
        let _ = cur_pid;
        chain.push(parent_tr.clone());
        cur_father = parent_tr.father;
    }

    let mut world = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ];
    for tnode in chain.iter().rev() {
        let local = trs_unity_mat4(
            tnode.local_position,
            tnode.local_rotation,
            tnode.local_scale,
        );
        world = mat4_mul(&world, &local);
    }

    let (ux, uy, uz) = (world[0][3], world[1][3], world[2][3]);
    if !(ux.is_finite() && uy.is_finite() && uz.is_finite()) {
        return None;
    }
    let (mut fx, mut fy, mut fz) = (world[0][2], world[1][2], world[2][2]);
    let fn_len = (fx * fx + fy * fy + fz * fz).sqrt();
    if fn_len > 1e-6 {
        fx /= fn_len;
        fy /= fn_len;
        fz /= fn_len;
    } else {
        fx = 0.0;
        fy = -1.0;
        fz = 0.0;
    }

    Some((
        [
            round_decimals(-ux, 4),
            round_decimals(uy, 4),
            round_decimals(uz, 4),
        ],
        [
            round_decimals(-fx, 4),
            round_decimals(fy, 4),
            round_decimals(fz, 4),
        ],
    ))
}

/// Extract Unity `Light`s and `RenderSettings` from selected `(cab_filter)` scenes inside `ws`.
pub fn extract_scene_lights(
    map_name: &str,
    ws: &UnityWorkspace,
    cab_filters: &[String],
    max_lights: usize,
) -> Result<SceneLightsDoc> {
    let active_cabs: Vec<usize> = ws
        .files
        .iter()
        .enumerate()
        .filter(|(_, cab)| {
            if cab_filters.is_empty() {
                return true;
            }
            cab_filters.iter().any(|flt| {
                let fl = flt.trim().to_ascii_lowercase();
                fl.is_empty() || cab.name_lower.contains(&fl)
            })
        })
        .map(|(idx, _)| idx)
        .collect();

    let mut tr_by_go: HashMap<(usize, i64), (usize, i64, UnityTransform)> = HashMap::new();
    let mut tr_by_pid: HashMap<(usize, i64), UnityTransform> = HashMap::new();
    let mut render_settings: Option<SceneRenderSettings> = None;

    for &ci in &active_cabs {
        let cab = &ws.files[ci];
        for obj in &cab.sf.objects {
            match obj.class_id {
                104 if render_settings.is_none() => {
                    if let Some(slice) = cab.sf.object_slice(&cab.raw, obj) {
                        render_settings = Some(parse_unity_render_settings_raw(slice));
                    }
                }
                4 => {
                    if let Ok(tr) = UnityTransform::parse(&cab.sf, &cab.raw, obj) {
                        let go_key = (ci, tr.game_object.path_id);
                        tr_by_go.insert(go_key, (ci, obj.path_id, tr.clone()));
                        tr_by_pid.insert((ci, obj.path_id), tr);
                    }
                }
                _ => {}
            }
        }
    }

    let mut dir_lights: Vec<SceneLightEntry> = Vec::new();
    let mut local_lights: Vec<SceneLightEntry> = Vec::new();

    for &ci in &active_cabs {
        let cab = &ws.files[ci];
        for obj in &cab.sf.objects {
            if obj.class_id != 108 {
                continue;
            }
            let Some(slice) = cab.sf.object_slice(&cab.raw, obj) else {
                continue;
            };
            let Some(parsed) = parse_unity_light_raw(slice) else {
                continue;
            };
            let Some((pos_gltf, dir_gltf)) =
                resolve_transform_world(ws, ci, parsed.go_path_id, &tr_by_go, &tr_by_pid)
            else {
                continue;
            };
            if parsed.light_type != "directional" && pos_gltf.iter().any(|v| v.abs() > 10_000.0) {
                continue;
            }
            let entry = SceneLightEntry {
                light_type: parsed.light_type.to_string(),
                pos: pos_gltf,
                dir: dir_gltf,
                color: parsed.color,
                intensity: parsed.intensity,
                range: parsed.range,
                spot_angle: parsed.spot_angle,
            };
            if parsed.light_type == "directional" {
                dir_lights.push(entry);
            } else {
                local_lights.push(entry);
            }
        }
    }

    if dir_lights.is_empty() && local_lights.is_empty() && render_settings.is_none() {
        return Err(OzError::InvalidFormat(format!(
            "No Unity lights or RenderSettings found for map '{map_name}'"
        )));
    }

    local_lights.sort_by(|a, b| {
        let wa = a.intensity * a.range.min(30.0);
        let wb = b.intensity * b.range.min(30.0);
        wb.total_cmp(&wa)
    });

    let mut dedup_local: Vec<SceneLightEntry> = Vec::with_capacity(max_lights);
    let mut seen_pos: HashSet<(i64, i64, i64, String)> = HashSet::new();
    for lt in local_lights {
        let pkey = (
            (lt.pos[0] * 4.0).round() as i64,
            (lt.pos[1] * 4.0).round() as i64,
            (lt.pos[2] * 4.0).round() as i64,
            lt.light_type.clone(),
        );
        if !seen_pos.insert(pkey) {
            continue;
        }
        dedup_local.push(lt);
        if dedup_local.len() >= max_lights {
            break;
        }
    }

    dir_lights.sort_by(|a, b| b.intensity.total_cmp(&a.intensity));
    dir_lights.truncate(4);

    let bounds = if !dedup_local.is_empty() {
        let pct = |vals: &[f64], q: f64| -> f64 {
            let k = (vals.len() - 1) as f64 * (q / 100.0);
            let f = k.floor() as usize;
            let c = (vals.len() - 1).min(f + 1);
            vals[f] + (vals[c] - vals[f]) * (k - f as f64)
        };
        let mut bmin = [0.0f64; 3];
        let mut bmax = [0.0f64; 3];
        for axis in 0..3 {
            let mut col: Vec<f64> = dedup_local.iter().map(|lt| lt.pos[axis]).collect();
            col.sort_by(f64::total_cmp);
            if col.len() >= 10 {
                bmin[axis] = pct(&col, 5.0);
                bmax[axis] = pct(&col, 95.0);
            } else {
                bmin[axis] = col[0];
                bmax[axis] = *col.last().unwrap();
            }
        }
        let ctr = [
            (bmin[0] + bmax[0]) * 0.5,
            (bmin[1] + bmax[1]) * 0.5,
            (bmin[2] + bmax[2]) * 0.5,
        ];
        let span2 =
            (bmax[0] - bmin[0]).powi(2) + (bmax[1] - bmin[1]).powi(2) + (bmax[2] - bmin[2]).powi(2);
        let rad = (span2.sqrt() * 0.5).max(1.0);
        SceneLightBounds {
            min: bmin.map(|v| round_decimals(v, 3)),
            max: bmax.map(|v| round_decimals(v, 3)),
            center: ctr.map(|v| round_decimals(v, 3)),
            radius: round_decimals(rad, 3),
        }
    } else {
        SceneLightBounds {
            min: [0.0, 0.0, 0.0],
            max: [0.0, 0.0, 0.0],
            center: [0.0, 0.0, 0.0],
            radius: 1.0,
        }
    };

    Ok(SceneLightsDoc {
        map: map_name.to_string(),
        render_settings: render_settings.unwrap_or_default(),
        directional: dir_lights,
        lights: dedup_local,
        bounds,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_unity_light_and_render_settings_raw() {
        let mut raw_lt = Vec::new();
        raw_lt.extend_from_slice(&0i32.to_le_bytes()); // m_FileID
        raw_lt.extend_from_slice(&42i64.to_le_bytes()); // m_PathID
        raw_lt.extend_from_slice(&[1, 0, 0, 0]); // enabled = 1 + align
        raw_lt.extend_from_slice(&2i32.to_le_bytes()); // point light
        raw_lt.extend_from_slice(&0i32.to_le_bytes()); // shape
        for f in [0.8f32, 0.6, 0.4, 1.0, 3.5, 14.0, 45.0, 0.0] {
            raw_lt.extend_from_slice(&f.to_le_bytes());
        }
        let parsed = parse_unity_light_raw(&raw_lt).unwrap();
        assert_eq!(parsed.go_path_id, 42);
        assert_eq!(parsed.light_type, "point");
        assert_eq!(parsed.intensity, 3.5);
        assert_eq!(parsed.range, 14.0);

        let mut raw_rs = vec![0u8; 0x58];
        raw_rs[0] = 1; // fog_enabled = true
        raw_rs[0x24..0x28].copy_from_slice(&0.5f32.to_le_bytes());
        raw_rs[0x28..0x2C].copy_from_slice(&0.6f32.to_le_bytes());
        raw_rs[0x2C..0x30].copy_from_slice(&0.7f32.to_le_bytes());
        let rs = parse_unity_render_settings_raw(&raw_rs);
        assert!(rs.fog_enabled);
        assert_eq!(rs.ambient_sky, [0.5, 0.6, 0.7]);
    }
}
