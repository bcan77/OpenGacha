//! Zero-dependency hashing helpers (XXH64, Wwise FNV-1 64/32, and fast u64 hash maps).

use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::hash::{BuildHasherDefault, Hasher};
use std::io::Read;
use std::path::Path;

use crate::Result;

const FNV64_OFFSET: u64 = 0xCBF2_9CE4_8422_2325;
const FNV64_PRIME: u64 = 0x0100_0000_01B3;
const FNV32_OFFSET: u32 = 0x811C_9DC5;
const FNV32_PRIME: u32 = 0x0100_0193;

const XXH_P1: u64 = 0x9E37_79B1_85EB_CA87;
const XXH_P2: u64 = 0xC2B2_AE3D_27D4_EB4F;
const XXH_P3: u64 = 0x1656_67B1_9E37_79F9;
const XXH_P4: u64 = 0x85EB_CA77_C2B2_AE63;
const XXH_P5: u64 = 0x27D4_EB2F_1656_67C5;

/// Fast non-cryptographic hasher tuned for pre-hashed `u64` keys (e.g. XXH64 / FNV-1-64).
#[derive(Default)]
pub struct FxU64Hasher(u64);

impl Hasher for FxU64Hasher {
    #[inline]
    fn finish(&self) -> u64 {
        self.0
    }

    #[inline]
    fn write(&mut self, bytes: &[u8]) {
        let mut h = self.0;
        let (chunks, rem) = bytes.as_chunks::<8>();
        for chunk in chunks {
            let word = u64::from_le_bytes(*chunk);
            h = (h.rotate_left(5) ^ word).wrapping_mul(0x517C_C1B7_2722_0A95);
        }
        for &b in rem {
            h = (h.rotate_left(5) ^ u64::from(b)).wrapping_mul(0x517C_C1B7_2722_0A95);
        }
        self.0 = h;
    }

    #[inline]
    fn write_u64(&mut self, i: u64) {
        self.0 = (self.0.rotate_left(5) ^ i).wrapping_mul(0x517C_C1B7_2722_0A95);
    }
}

pub type FastU64Map<V> = HashMap<u64, V, BuildHasherDefault<FxU64Hasher>>;
pub type FastU64Set = HashSet<u64, BuildHasherDefault<FxU64Hasher>>;

/// Compute unsigned 64-bit Wwise FNV-1 hash over lowercased UTF-8 bytes.
#[inline]
pub fn wwise_fnv1_64(text: &str) -> u64 {
    let mut h = FNV64_OFFSET;
    if text.is_ascii() {
        for &b in text.as_bytes() {
            h = h.wrapping_mul(FNV64_PRIME) ^ u64::from(b.to_ascii_lowercase());
        }
    } else {
        for &b in text.to_lowercase().as_bytes() {
            h = h.wrapping_mul(FNV64_PRIME) ^ u64::from(b);
        }
    }
    h
}

/// Compute unsigned 32-bit Wwise FNV-1 hash over lowercased UTF-8 bytes.
#[inline]
pub fn wwise_fnv1_32(text: &str) -> u32 {
    let mut h = FNV32_OFFSET;
    if text.is_ascii() {
        for &b in text.as_bytes() {
            h = h.wrapping_mul(FNV32_PRIME) ^ u32::from(b.to_ascii_lowercase());
        }
    } else {
        for &b in text.to_lowercase().as_bytes() {
            h = h.wrapping_mul(FNV32_PRIME) ^ u32::from(b);
        }
    }
    h
}

/// Return lowercase 16-char hex Wwise External Source ID for `(rel_path, language)`.
pub fn ext_hash_hex(rel_path: &str, language: &str) -> String {
    let replaced = rel_path.replace('\\', "/");
    let mut norm = replaced.trim_matches('/');
    if norm.len() >= 4 && norm[norm.len() - 4..].eq_ignore_ascii_case(".wem") {
        norm = &norm[..norm.len() - 4];
    }
    let full = format!("{language}/{norm}.wem");
    format!("{:016x}", wwise_fnv1_64(&full))
}

#[inline]
fn xxh_round(acc: u64, lane: u64) -> u64 {
    acc.wrapping_add(lane.wrapping_mul(XXH_P2))
        .rotate_left(31)
        .wrapping_mul(XXH_P1)
}

#[inline]
fn xxh_merge(acc: u64, val: u64) -> u64 {
    (acc ^ xxh_round(0, val))
        .wrapping_mul(XXH_P1)
        .wrapping_add(XXH_P4)
}

/// Compute standard 64-bit XXH64 (used by Unity/ZZZ for AssetBundle container hashes).
pub fn xxh64(data: &[u8], seed: u64) -> u64 {
    let n = data.len();
    let mut off = 0usize;
    let mut h: u64;

    if n >= 32 {
        let mut v1 = seed.wrapping_add(XXH_P1).wrapping_add(XXH_P2);
        let mut v2 = seed.wrapping_add(XXH_P2);
        let mut v3 = seed;
        let mut v4 = seed.wrapping_sub(XXH_P1);

        let limit = n - 32;
        while off <= limit {
            v1 = xxh_round(
                v1,
                u64::from_le_bytes(data[off..off + 8].try_into().unwrap()),
            );
            v2 = xxh_round(
                v2,
                u64::from_le_bytes(data[off + 8..off + 16].try_into().unwrap()),
            );
            v3 = xxh_round(
                v3,
                u64::from_le_bytes(data[off + 16..off + 24].try_into().unwrap()),
            );
            v4 = xxh_round(
                v4,
                u64::from_le_bytes(data[off + 24..off + 32].try_into().unwrap()),
            );
            off += 32;
        }
        h = v1
            .rotate_left(1)
            .wrapping_add(v2.rotate_left(7))
            .wrapping_add(v3.rotate_left(12))
            .wrapping_add(v4.rotate_left(18));
        h = xxh_merge(h, v1);
        h = xxh_merge(h, v2);
        h = xxh_merge(h, v3);
        h = xxh_merge(h, v4);
    } else {
        h = seed.wrapping_add(XXH_P5);
    }

    h = h.wrapping_add(n as u64);

    while off + 8 <= n {
        let lane = u64::from_le_bytes(data[off..off + 8].try_into().unwrap());
        h ^= xxh_round(0, lane);
        h = h.rotate_left(27).wrapping_mul(XXH_P1).wrapping_add(XXH_P4);
        off += 8;
    }
    while off + 4 <= n {
        let lane = u64::from(u32::from_le_bytes(data[off..off + 4].try_into().unwrap()));
        h ^= lane.wrapping_mul(XXH_P1);
        h = h.rotate_left(23).wrapping_mul(XXH_P2).wrapping_add(XXH_P3);
        off += 4;
    }
    while off < n {
        h ^= u64::from(data[off]).wrapping_mul(XXH_P5);
        h = h.rotate_left(11).wrapping_mul(XXH_P1);
        off += 1;
    }

    h ^= h >> 33;
    h = h.wrapping_mul(XXH_P2);
    h ^= h >> 29;
    h = h.wrapping_mul(XXH_P3);
    h ^= h >> 32;
    h
}

const MD5_S: [u32; 64] = [
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
    5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
    4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
    6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
];

const MD5_K: [u32; 64] = [
    0xD76A_A478, 0xE8C7_B756, 0x2420_70DB, 0xC1BD_CEEE,
    0xF57C_0FAF, 0x4787_C62A, 0xA830_4613, 0xFD46_9501,
    0x6980_98D8, 0x8B44_F7AF, 0xFFFF_5BB1, 0x895C_D7BE,
    0x6B90_1122, 0xFD98_7193, 0xA679_438E, 0x49B4_0821,
    0xF61E_2562, 0xC040_B340, 0x265E_5A51, 0xE9B6_C7AA,
    0xD62F_105D, 0x0244_1453, 0xD8A1_E681, 0xE7D3_FBC8,
    0x21E1_CDE6, 0xC337_07D6, 0xF4D5_0D87, 0x455A_14ED,
    0xA9E3_E905, 0xFCEF_A3F8, 0x676F_02D9, 0x8D2A_4C8A,
    0xFFFA_3942, 0x8771_F681, 0x6D9D_6122, 0xFDE5_380C,
    0xA4BE_EA44, 0x4BDE_CFA9, 0xF6BB_4B60, 0xBEBF_BC70,
    0x289B_7EC6, 0xEAA1_27FA, 0xD4EF_3085, 0x0488_1D05,
    0xD9D4_D039, 0xE6DB_99E5, 0x1FA2_7CF8, 0xC4AC_5665,
    0xF429_2244, 0x432A_FF97, 0xAB94_23A7, 0xFC93_A039,
    0x655B_59C3, 0x8F0C_CC92, 0xFFEF_F47D, 0x8584_5DD1,
    0x6FA8_7E4F, 0xFE2C_E6E0, 0xA301_4314, 0x4E08_11A1,
    0xF753_7E82, 0xBD3A_F235, 0x2AD7_D2BB, 0xEB86_D391,
];

/// Zero-dependency RFC 1321 MD5 streaming hasher for Sophon CDN file verification.
#[derive(Clone)]
pub struct Md5Hasher {
    state: [u32; 4],
    count: u64,
    buf: [u8; 64],
    buf_len: usize,
}

impl Default for Md5Hasher {
    fn default() -> Self {
        Self::new()
    }
}

impl Md5Hasher {
    pub fn new() -> Self {
        Self {
            state: [0x6745_2301, 0xEFCD_AB89, 0x98BA_DCFE, 0x1032_5476],
            count: 0,
            buf: [0u8; 64],
            buf_len: 0,
        }
    }

    #[inline]
    fn compress(&mut self, block: &[u8; 64]) {
        let mut m = [0u32; 16];
        for i in 0..16 {
            m[i] = u32::from_le_bytes(block[i * 4..i * 4 + 4].try_into().unwrap());
        }
        let mut a = self.state[0];
        let mut b = self.state[1];
        let mut c = self.state[2];
        let mut d = self.state[3];
        for i in 0..64 {
            let (f, g) = match i {
                0..=15 => ((b & c) | ((!b) & d), i),
                16..=31 => ((d & b) | ((!d) & c), (5 * i + 1) % 16),
                32..=47 => (b ^ c ^ d, (3 * i + 5) % 16),
                _ => (c ^ (b | (!d)), (7 * i) % 16),
            };
            let temp = d;
            d = c;
            c = b;
            let sum = a.wrapping_add(f).wrapping_add(MD5_K[i]).wrapping_add(m[g]);
            b = b.wrapping_add(sum.rotate_left(MD5_S[i]));
            a = temp;
        }
        self.state[0] = self.state[0].wrapping_add(a);
        self.state[1] = self.state[1].wrapping_add(b);
        self.state[2] = self.state[2].wrapping_add(c);
        self.state[3] = self.state[3].wrapping_add(d);
    }

    pub fn update(&mut self, mut data: &[u8]) {
        self.count = self.count.wrapping_add(data.len() as u64);
        if self.buf_len > 0 {
            let need = 64 - self.buf_len;
            if data.len() < need {
                self.buf[self.buf_len..self.buf_len + data.len()].copy_from_slice(data);
                self.buf_len += data.len();
                return;
            }
            self.buf[self.buf_len..64].copy_from_slice(&data[..need]);
            let blk = self.buf;
            self.compress(&blk);
            self.buf_len = 0;
            data = &data[need..];
        }
        let (chunks, rem) = data.as_chunks::<64>();
        for chunk in chunks {
            self.compress(chunk);
        }
        if !rem.is_empty() {
            self.buf[..rem.len()].copy_from_slice(rem);
            self.buf_len = rem.len();
        }
    }

    pub fn finalize(mut self) -> [u8; 16] {
        let bit_len = self.count.wrapping_mul(8);
        let pad_len = if self.buf_len < 56 {
            56 - self.buf_len
        } else {
            120 - self.buf_len
        };
        let mut pad = [0u8; 72];
        pad[0] = 0x80;
        pad[pad_len..pad_len + 8].copy_from_slice(&bit_len.to_le_bytes());
        self.update(&pad[..pad_len + 8]);
        let mut out = [0u8; 16];
        for (i, word) in self.state.iter().enumerate() {
            out[i * 4..i * 4 + 4].copy_from_slice(&word.to_le_bytes());
        }
        out
    }

    pub fn finalize_hex(self) -> String {
        let digest = self.finalize();
        let mut hex = String::with_capacity(32);
        for b in digest {
            hex.push_str(&format!("{b:02x}"));
        }
        hex
    }
}

pub fn md5_bytes(data: &[u8]) -> String {
    let mut h = Md5Hasher::new();
    h.update(data);
    h.finalize_hex()
}

pub fn md5_file(path: &Path) -> Result<String> {
    let mut fh = File::open(path)?;
    let mut hasher = Md5Hasher::new();
    let mut buf = vec![0u8; 128 * 1024];
    loop {
        let n = fh.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hasher.finalize_hex())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn xxh64_matches_python_oracle() {
        assert_eq!(xxh64(b"", 0), 0xef46_db37_51d8_e999);
        assert_eq!(xxh64(b"abc", 0), 0x44bc_2cf5_ad77_0999);
        assert_eq!(
            xxh64(
                b"Assets/Share/Characters/Avatar_Female_Size02_Anby.prefab",
                0
            ),
            0xd6c9_30cb_4168_161c
        );
    }

    #[test]
    fn wwise_fnv1_matches_python_oracle() {
        assert_eq!(
            wwise_fnv1_64("English(EN)/Ex/VO_Test/Line_01.wem"),
            0xb99f_c6b4_331a_6f94
        );
        assert_eq!(wwise_fnv1_32("Play_VO_Test"), 0x4a09_f25a);
        assert_eq!(
            ext_hash_hex("\\Ex\\VO_Test\\Line_01.wem", "English(EN)"),
            "b99fc6b4331a6f94"
        );
    }

    #[test]
    fn md5_matches_rfc1321_vectors() {
        assert_eq!(md5_bytes(b""), "d41d8cd98f00b204e9800998ecf8427e");
        assert_eq!(md5_bytes(b"a"), "0cc175b9c0f1b6a831c399e269772661");
        assert_eq!(md5_bytes(b"abc"), "900150983cd24fb0d6963f7d28e17f72");
        assert_eq!(
            md5_bytes(b"message digest"),
            "f96b697d7cb7938d525a2f31aaf161d0"
        );
        assert_eq!(
            md5_bytes(b"abcdefghijklmnopqrstuvwxyz"),
            "c3fcd3d76192e4007dfb496cca67e13b"
        );
        assert_eq!(
            md5_bytes(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"),
            "d174ab98d277d9f5a5611c2c9f419d9f"
        );
        assert_eq!(
            md5_bytes(b"12345678901234567890123456789012345678901234567890123456789012345678901234567890"),
            "57edf4a22be3c955ac49da2e2107b67a"
        );
    }
}
