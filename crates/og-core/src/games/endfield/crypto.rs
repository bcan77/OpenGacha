//! Pure-Rust cryptography and compression primitives for Arknights: Endfield.
//!
//! Includes ChaCha20 (RFC 8439), XXTEA, Base64, Vigenère index decoding, IEEE CRC32,
//! Endfield's modified-S-box AES feedback cipher (`VFSAES`), v1.7.2 `0x80`/`0x85`
//! lane-LUT XOR blocks, `LZ4Inv` (interleaved token + BE16 offset), and AKPK/WEM XOR.

use crate::{OgError, Result};

pub const VFS_PROTO_VERSION: i32 = 3;
pub const VFS_BLOCK_HEAD_LEN: usize = 12;
pub const VFS_0X80_MAX_COMPRESSED_SIZE: usize = 65_536 * 16;

/// Outer VFS ChaCha20 32-byte master key (`E95B...52E1`).
pub const VFS_CHACHA20_KEY: [u8; 32] = [
    0xE9, 0x5B, 0x31, 0x7A, 0xC4, 0xF8, 0x28, 0x56,
    0x9D, 0x23, 0xA8, 0x6B, 0xF2, 0x71, 0xDC, 0xB5,
    0x3E, 0x84, 0x6F, 0xA7, 0x5C, 0x92, 0x4D, 0x67,
    0x1D, 0xBA, 0x8E, 0x38, 0xF4, 0xCA, 0x52, 0xE1,
];

/// XXTEA 16-byte key for Base64-encoded Lua scripts inside `BlockType::Lua`.
pub const XXTEA_KEY: [u8; 16] = *b"d41d8cd98f00b204";

/// Vigenère key for CDN `index_initial.json` / `index_main.json`.
pub const RES_INDEX_VIGENERE_KEY: &[u8] = b"Assets/Beyond/DynamicAssets/Gameplay/UI/Fonts/";

/// Inner VFS scrambled-UnityFS custom AES-128 S-box.
pub const VFS_AES_SBOX: [u8; 256] = [
    0xE4, 0xB9, 0x45, 0x07, 0x92, 0x82, 0x2F, 0x43, 0xF5, 0xC9, 0x22, 0x25, 0xA9, 0x4F, 0x46, 0x6D,
    0x4A, 0x71, 0x8B, 0x6C, 0x8C, 0xEB, 0xB2, 0xAC, 0xCF, 0x0C, 0x9E, 0x01, 0x38, 0x32, 0xD3, 0x93,
    0x98, 0x63, 0xDA, 0x96, 0xE5, 0xC4, 0xC3, 0x6B, 0x7F, 0x26, 0x72, 0xD7, 0x97, 0xD5, 0x80, 0xBC,
    0x5D, 0xBB, 0x55, 0x67, 0x10, 0x73, 0xB3, 0x8D, 0xE2, 0x35, 0x29, 0x47, 0xA8, 0x60, 0x3F, 0xC5,
    0xEF, 0x68, 0xEC, 0xBE, 0xAB, 0xC6, 0xB8, 0x5C, 0xD8, 0x15, 0x09, 0x54, 0xF3, 0x7A, 0x40, 0xA2,
    0x30, 0x0A, 0xDC, 0x53, 0xFA, 0xDB, 0xF1, 0x78, 0xDE, 0xAD, 0xF0, 0xB5, 0xC1, 0x81, 0x9F, 0x3E,
    0x83, 0x90, 0x31, 0xF2, 0xFB, 0x21, 0x28, 0x85, 0x06, 0xCA, 0xCD, 0x1E, 0xD4, 0x3C, 0xA0, 0xC8,
    0x23, 0x16, 0x6E, 0x89, 0x1D, 0xE7, 0xEE, 0x5E, 0x42, 0xBD, 0xCB, 0x13, 0x50, 0xA6, 0x4E, 0x49,
    0x58, 0xDF, 0x2C, 0x84, 0x87, 0xB6, 0x91, 0x52, 0xDD, 0x19, 0xF9, 0x2B, 0x4D, 0x77, 0xBA, 0x04,
    0xA5, 0x41, 0xCE, 0x94, 0x3D, 0x5F, 0xFC, 0x9B, 0x79, 0x9A, 0x7E, 0x65, 0x5A, 0xB1, 0x66, 0x34,
    0x56, 0xA7, 0x1A, 0xBF, 0xEA, 0x7D, 0x27, 0x0B, 0x59, 0x2E, 0xAE, 0x14, 0x33, 0xC0, 0x51, 0x39,
    0xC7, 0x3A, 0x2A, 0x9D, 0xF4, 0x7C, 0xCC, 0xD1, 0xD6, 0x70, 0x37, 0x0E, 0x75, 0x02, 0x1B, 0xE3,
    0xE9, 0x48, 0x0D, 0x24, 0x2D, 0xF7, 0xD2, 0xB7, 0xAF, 0xA3, 0xA1, 0x64, 0x7B, 0xED, 0xF8, 0x05,
    0x95, 0x3B, 0x74, 0xFD, 0x62, 0xD0, 0x0F, 0xFF, 0x4B, 0xAA, 0x88, 0x5B, 0x03, 0xB4, 0xE8, 0x9C,
    0xB0, 0x17, 0x1C, 0x76, 0x57, 0xE0, 0xA4, 0x44, 0x20, 0xD9, 0x8E, 0x11, 0x86, 0x69, 0x36, 0xFE,
    0x4C, 0x6F, 0x61, 0x6A, 0x8F, 0xE1, 0x18, 0x8A, 0x12, 0x99, 0xE6, 0x1F, 0x00, 0x08, 0xF6, 0xC2,
];

pub const VFS_AES_KEY: [u8; 16] = [
    0x3A, 0xF1, 0x8C, 0x47, 0xB2, 0x09, 0x6D, 0xEE,
    0x51, 0x24, 0x90, 0x7C, 0x18, 0xD3, 0xA4, 0x62,
];

pub const VFS_AES_IV: [u8; 16] = [
    0xC7, 0x12, 0x5E, 0xA9, 0x04, 0xDB, 0x33, 0x88,
    0xF2, 0x0E, 0x77, 0x49, 0x65, 0xBA, 0x1C, 0x93,
];

pub const VFS_AES_XOR_KEY: u64 = 0xF19A_B775_2CDD_0196;

/// Streaming RFC 8439 ChaCha20 cipher with leftover keystream buffering.
pub struct ChaCha20 {
    state: [u32; 16],
    leftover: [u8; 64],
    leftover_off: usize,
    leftover_len: usize,
}

impl ChaCha20 {
    pub fn new(key: &[u8; 32], nonce: &[u8; 12], counter: u32) -> Self {
        let mut state = [0u32; 16];
        state[0] = 0x6170_7865;
        state[1] = 0x3320_646E;
        state[2] = 0x7962_2D32;
        state[3] = 0x6B20_6574;
        for i in 0..8 {
            state[4 + i] = u32::from_le_bytes(key[i * 4..i * 4 + 4].try_into().unwrap());
        }
        state[12] = counter;
        for i in 0..3 {
            state[13 + i] = u32::from_le_bytes(nonce[i * 4..i * 4 + 4].try_into().unwrap());
        }
        Self {
            state,
            leftover: [0u8; 64],
            leftover_off: 0,
            leftover_len: 0,
        }
    }

    #[inline]
    fn quarter_round(w: &mut [u32; 16], a: usize, b: usize, c: usize, d: usize) {
        w[a] = w[a].wrapping_add(w[b]);
        w[d] ^= w[a];
        w[d] = w[d].rotate_left(16);

        w[c] = w[c].wrapping_add(w[d]);
        w[b] ^= w[c];
        w[b] = w[b].rotate_left(12);

        w[a] = w[a].wrapping_add(w[b]);
        w[d] ^= w[a];
        w[d] = w[d].rotate_left(8);

        w[c] = w[c].wrapping_add(w[d]);
        w[b] ^= w[c];
        w[b] = w[b].rotate_left(7);
    }

    fn next_block(&mut self, out: &mut [u8; 64]) {
        let mut w = self.state;
        for _ in 0..10 {
            Self::quarter_round(&mut w, 0, 4, 8, 12);
            Self::quarter_round(&mut w, 1, 5, 9, 13);
            Self::quarter_round(&mut w, 2, 6, 10, 14);
            Self::quarter_round(&mut w, 3, 7, 11, 15);
            Self::quarter_round(&mut w, 0, 5, 10, 15);
            Self::quarter_round(&mut w, 1, 6, 11, 12);
            Self::quarter_round(&mut w, 2, 7, 8, 13);
            Self::quarter_round(&mut w, 3, 4, 9, 14);
        }
        for i in 0..16 {
            let word = w[i].wrapping_add(self.state[i]);
            out[i * 4..i * 4 + 4].copy_from_slice(&word.to_le_bytes());
        }
        self.state[12] = self.state[12].wrapping_add(1);
    }

    pub fn apply_keystream(&mut self, data: &mut [u8]) {
        let mut pos = 0usize;
        if self.leftover_len > 0 {
            let take = (data.len() - pos).min(self.leftover_len);
            for i in 0..take {
                data[pos + i] ^= self.leftover[self.leftover_off + i];
            }
            pos += take;
            self.leftover_off += take;
            self.leftover_len -= take;
        }
        let mut ks = [0u8; 64];
        while data.len() - pos >= 64 {
            self.next_block(&mut ks);
            for i in 0..64 {
                data[pos + i] ^= ks[i];
            }
            pos += 64;
        }
        let tail = data.len() - pos;
        if tail > 0 {
            self.next_block(&mut ks);
            for i in 0..tail {
                data[pos + i] ^= ks[i];
            }
            let rem = 64 - tail;
            self.leftover[..rem].copy_from_slice(&ks[tail..]);
            self.leftover_off = 0;
            self.leftover_len = rem;
        }
    }
}

/// Standard IEEE 802.3 CRC32 (matches `System.IO.Hashing.Crc32`).
pub fn crc32_ieee(data: &[u8]) -> u32 {
    static TABLE: std::sync::OnceLock<[u32; 256]> = std::sync::OnceLock::new();
    let table = TABLE.get_or_init(|| {
        let mut t = [0u32; 256];
        for i in 0..256u32 {
            let mut c = i;
            for _ in 0..8 {
                c = if c & 1 != 0 {
                    0xEDB8_8320 ^ (c >> 1)
                } else {
                    c >> 1
                };
            }
            t[i as usize] = c;
        }
        t
    });
    let mut crc = !0u32;
    for &b in data {
        crc = table[((crc ^ u32::from(b)) & 0xFF) as usize] ^ (crc >> 8);
    }
    !crc
}

/// XXTEA decryptor matching Endfield / `fluffy-dumper`.
pub fn xxtea_decrypt(data: &[u8], key: &[u8; 16]) -> Vec<u8> {
    const DELTA: u32 = 0x9E37_79B9;
    if data.is_empty() {
        return Vec::new();
    }
    let padded_len = (data.len() + 3) & !3;
    let mut v = Vec::with_capacity(padded_len / 4);
    for chunk in data.chunks(4) {
        let mut buf = [0u8; 4];
        buf[..chunk.len()].copy_from_slice(chunk);
        v.push(u32::from_le_bytes(buf));
    }
    let n = v.len();
    if n < 2 {
        return data.to_vec();
    }
    let k = [
        u32::from_le_bytes(key[0..4].try_into().unwrap()),
        u32::from_le_bytes(key[4..8].try_into().unwrap()),
        u32::from_le_bytes(key[8..12].try_into().unwrap()),
        u32::from_le_bytes(key[12..16].try_into().unwrap()),
    ];
    let rounds = 6 + 52 / n;
    let mut sum = (rounds as u32).wrapping_mul(DELTA);
    let mut y = v[0];
    #[inline]
    fn mx(sum: u32, y: u32, z: u32, p: usize, e: u32, k: &[u32; 4]) -> u32 {
        let left = ((z >> 5) ^ (y << 2)).wrapping_add((y >> 3) ^ (z << 4));
        let right = (sum ^ y).wrapping_add(k[(p & 3) ^ (e as usize)] ^ z);
        left ^ right
    }
    while sum != 0 {
        let e = (sum >> 2) & 3;
        for p in (1..n).rev() {
            let z = v[p - 1];
            v[p] = v[p].wrapping_sub(mx(sum, y, z, p, e, &k));
            y = v[p];
        }
        let z = v[n - 1];
        v[0] = v[0].wrapping_sub(mx(sum, y, z, 0, e, &k));
        y = v[0];
        sum = sum.wrapping_sub(DELTA);
    }
    let original = v[n - 1] as usize;
    let mut out = Vec::with_capacity(n * 4);
    for word in v {
        out.extend_from_slice(&word.to_le_bytes());
    }
    let max_len = n * 4;
    let min_len = max_len.saturating_sub(7);
    if original >= min_len && original <= max_len && out.len() > original {
        out.truncate(original);
    }
    out
}

/// Pure-Rust standard Base64 decoder (skips ASCII whitespace).
pub fn base64_decode(input: &str) -> Result<Vec<u8>> {
    #[inline]
    fn val(b: u8) -> Option<u8> {
        match b {
            b'A'..=b'Z' => Some(b - b'A'),
            b'a'..=b'z' => Some(b - b'a' + 26),
            b'0'..=b'9' => Some(b - b'0' + 52),
            b'+' => Some(62),
            b'/' => Some(63),
            _ => None,
        }
    }
    let mut out = Vec::with_capacity(input.len() * 3 / 4);
    let mut quad = [0u8; 4];
    let mut qlen = 0usize;
    let mut pad = 0usize;
    for &b in input.as_bytes() {
        if b.is_ascii_whitespace() {
            continue;
        }
        if b == b'=' {
            quad[qlen] = 0;
            qlen += 1;
            pad += 1;
        } else if let Some(v) = val(b) {
            if pad > 0 {
                return Err(OgError::InvalidFormat("Invalid Base64 data after padding".into()));
            }
            quad[qlen] = v;
            qlen += 1;
        } else {
            return Err(OgError::InvalidFormat(format!("Invalid Base64 byte: 0x{b:02X}")));
        }
        if qlen == 4 {
            out.push((quad[0] << 2) | (quad[1] >> 4));
            if pad < 2 {
                out.push((quad[1] << 4) | (quad[2] >> 2));
            }
            if pad < 1 {
                out.push((quad[2] << 6) | quad[3]);
            }
            qlen = 0;
            pad = 0;
        }
    }
    if qlen != 0 {
        return Err(OgError::InvalidFormat("Truncated Base64 input".into()));
    }
    Ok(out)
}

/// Decode Endfield CDN `index_initial.json` / `index_main.json` (Base64 + Vigenère).
pub fn decrypt_res_index(b64_text: &str) -> Result<Vec<u8>> {
    let mut data = base64_decode(b64_text)?;
    let key = RES_INDEX_VIGENERE_KEY;
    for (i, b) in data.iter_mut().enumerate() {
        *b = b.wrapping_sub(key[i % key.len()]);
    }
    Ok(data)
}

/// Decrypt an Endfield `.lua` file extracted from `BlockType::Lua` (Base64 + XXTEA + newline norm).
pub fn process_lua_bytes(raw: &[u8]) -> Result<Vec<u8>> {
    let txt = String::from_utf8_lossy(raw);
    let enc = base64_decode(txt.trim())?;
    let dec = xxtea_decrypt(&enc, &XXTEA_KEY);
    Ok(normalize_newlines(&dec))
}

/// Match `LuaProcessor.NormalizeNewlines` (strip `\r`, collapse consecutive empty lines).
pub fn normalize_newlines(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(data.len());
    let mut seen_non_ws = false;
    let mut last_was_empty = false;
    for &b in data {
        if b == 0x0D {
            continue;
        }
        if b == 0x0A {
            if seen_non_ws {
                out.push(0x0A);
                last_was_empty = false;
            } else if !last_was_empty {
                out.push(0x0A);
                last_was_empty = true;
            }
            seen_non_ws = false;
            continue;
        }
        if b != 0x20 && b != 0x09 {
            seen_non_ws = true;
        }
        out.push(b);
        last_was_empty = false;
    }
    out
}

#[inline]
fn xtime(a: u8) -> u8 {
    if a & 0x80 != 0 {
        (a << 1) ^ 0x1B
    } else {
        a << 1
    }
}

fn vfs_aes_expand_key() -> [[[u8; 4]; 4]; 11] {
    const RCON: [u8; 11] = [0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36];
    let mut cols = [[0u8; 4]; 44];
    for c in 0..4 {
        cols[c].copy_from_slice(&VFS_AES_KEY[c * 4..c * 4 + 4]);
    }
    let mut rcon_idx = 1usize;
    for idx in 4..44 {
        let mut word = cols[idx - 1];
        if idx % 4 == 0 {
            word.rotate_left(1);
            for b in &mut word {
                *b = VFS_AES_SBOX[*b as usize];
            }
            word[0] ^= RCON[rcon_idx];
            rcon_idx += 1;
        }
        for k in 0..4 {
            word[k] ^= cols[idx - 4][k];
        }
        cols[idx] = word;
    }
    let mut round_keys = [[[0u8; 4]; 4]; 11];
    for r in 0..11 {
        for c in 0..4 {
            round_keys[r][c] = cols[r * 4 + c];
        }
    }
    round_keys
}

fn vfs_aes_encrypt_block(plain: &[u8; 16], round_keys: &[[[u8; 4]; 4]; 11]) -> [u8; 16] {
    let mut s = [[0u8; 4]; 4];
    for c in 0..4 {
        for r in 0..4 {
            s[c][r] = plain[c * 4 + r] ^ round_keys[0][c][r];
        }
    }
    for round in 1..10 {
        for col in &mut s {
            for b in col {
                *b = VFS_AES_SBOX[*b as usize];
            }
        }
        // ShiftRows
        let t1 = s[0][1];
        s[0][1] = s[1][1];
        s[1][1] = s[2][1];
        s[2][1] = s[3][1];
        s[3][1] = t1;
        let (t2a, t2b) = (s[0][2], s[1][2]);
        s[0][2] = s[2][2];
        s[1][2] = s[3][2];
        s[2][2] = t2a;
        s[3][2] = t2b;
        let t3 = s[3][3];
        s[3][3] = s[2][3];
        s[2][3] = s[1][3];
        s[1][3] = s[0][3];
        s[0][3] = t3;
        // MixColumns
        for col in &mut s {
            let t = col[0] ^ col[1] ^ col[2] ^ col[3];
            let u = col[0];
            col[0] ^= t ^ xtime(col[0] ^ col[1]);
            col[1] ^= t ^ xtime(col[1] ^ col[2]);
            col[2] ^= t ^ xtime(col[2] ^ col[3]);
            col[3] ^= t ^ xtime(col[3] ^ u);
        }
        // AddRoundKey
        for c in 0..4 {
            for r in 0..4 {
                s[c][r] ^= round_keys[round][c][r];
            }
        }
    }
    // Final round (no MixColumns)
    for col in &mut s {
        for b in col {
            *b = VFS_AES_SBOX[*b as usize];
        }
    }
    let t1 = s[0][1];
    s[0][1] = s[1][1];
    s[1][1] = s[2][1];
    s[2][1] = s[3][1];
    s[3][1] = t1;
    let (t2a, t2b) = (s[0][2], s[1][2]);
    s[0][2] = s[2][2];
    s[1][2] = s[3][2];
    s[2][2] = t2a;
    s[3][2] = t2b;
    let t3 = s[3][3];
    s[3][3] = s[2][3];
    s[2][3] = s[1][3];
    s[1][3] = s[0][3];
    s[0][3] = t3;

    let mut out = [0u8; 16];
    for c in 0..4 {
        for r in 0..4 {
            out[c * 4 + r] = s[c][r] ^ round_keys[10][c][r];
        }
    }
    out
}

/// Symmetric `VFSAES` stream decrypt (also used for encryption in unit tests).
pub fn vfs_aes_decrypt(ciphertext: &[u8]) -> Vec<u8> {
    static RK: std::sync::OnceLock<[[[u8; 4]; 4]; 11]> = std::sync::OnceLock::new();
    let rk = RK.get_or_init(vfs_aes_expand_key);
    let mut prev = VFS_AES_IV;
    let mut out = Vec::with_capacity(ciphertext.len());
    for ct in ciphertext.chunks(16) {
        let block = vfs_aes_encrypt_block(&prev, rk);
        for (i, &c) in ct.iter().enumerate() {
            out.push(c ^ block[i]);
        }
        let mut next_iv = [0u8; 16];
        for i in 0..16 {
            let shift = (i * 8) & 0x38;
            let shift_src = (VFS_AES_XOR_KEY >> shift) as u8;
            let t = block[i] ^ (31u8.wrapping_mul(i as u8)) ^ shift_src;
            next_iv[i] = VFS_AES_SBOX[t.rotate_left(3) as usize];
        }
        prev = next_iv;
    }
    out
}

/// In-place Endfield `VFSUtils.DecryptBlock` (full decrypt <= 256 B; strided 256 B > 256 B).
pub fn decrypt_vfs_block(buf: &mut [u8]) {
    if buf.len() <= 256 {
        let dec = vfs_aes_decrypt(buf);
        buf.copy_from_slice(&dec);
    } else {
        let num_blocks_floor = buf.len() / 16;
        let step = if num_blocks_floor > 256 {
            1
        } else {
            256 / num_blocks_floor
        };
        let n = num_blocks_floor.min(256);
        let mut gathered = [0u8; 256];
        for i in 0..n {
            let src = i * 16;
            let dst = i * step;
            gathered[dst..dst + step].copy_from_slice(&buf[src..src + step]);
        }
        let dec = vfs_aes_decrypt(&gathered);
        for i in 0..n {
            let dst = i * 16;
            let src = i * step;
            buf[dst..dst + step].copy_from_slice(&dec[src..src + step]);
        }
    }
}

struct Vfs0x80Schedule {
    fixed: [u8; 16],
    lanes: [(usize, bool, [u8; 256]); 8],
}

#[inline]
fn gf_mul(a: u8, m: u8) -> u8 {
    let x2 = xtime(a);
    match m {
        1 => a,
        2 => x2,
        3 => x2 ^ a,
        _ => unreachable!(),
    }
}

fn build_0x80_schedule(fixed: [u8; 16], rules: [(usize, u8, u8, u8, u8); 8]) -> Vfs0x80Schedule {
    let lanes = rules.map(|(lane, m, ik, ix, ox)| {
        let mut lut = [0u8; 256];
        for b in 0..=255u8 {
            lut[b as usize] = VFS_AES_SBOX[(gf_mul(VFS_AES_SBOX[(b ^ ik) as usize], m) ^ ix) as usize] ^ ox;
        }
        let high = matches!(lane, 2 | 5 | 8 | 15);
        (lane, high, lut)
    });
    Vfs0x80Schedule { fixed, lanes }
}

fn lookup_0x80_schedule(seed: u32) -> Option<&'static Vfs0x80Schedule> {
    static S1: std::sync::OnceLock<Vfs0x80Schedule> = std::sync::OnceLock::new();
    static S2: std::sync::OnceLock<Vfs0x80Schedule> = std::sync::OnceLock::new();
    match seed {
        0x0BDD_C1B0 => Some(S1.get_or_init(|| {
            build_0x80_schedule(
                [0xD1, 0x9A, 0x7B, 0x0B, 0x83, 0xA0, 0x24, 0x94, 0xBF, 0xC8, 0x6B, 0x7C, 0x36, 0x49, 0xEE, 0xA6],
                [
                    (3, 3, 246, 249, 130), (6, 1, 246, 91, 70), (9, 1, 246, 46, 111), (12, 2, 246, 94, 131),
                    (2, 1, 247, 205, 39), (5, 2, 247, 75, 11), (8, 3, 247, 219, 32), (15, 1, 247, 248, 200),
                ],
            )
        })),
        0x0BDD_C9B0 => Some(S2.get_or_init(|| {
            build_0x80_schedule(
                [0xE8, 0x4F, 0xC8, 0x00, 0x04, 0xFB, 0x00, 0xDE, 0x53, 0x00, 0x03, 0xAF, 0x00, 0x40, 0xE5, 0x86],
                [
                    (3, 3, 3, 4, 113), (6, 1, 3, 83, 116), (9, 1, 3, 239, 160), (12, 2, 3, 90, 2),
                    (2, 1, 57, 162, 83), (5, 2, 57, 49, 78), (8, 3, 57, 133, 219), (15, 1, 57, 108, 43),
                ],
            )
        })),
        _ => None,
    }
}

pub fn is_known_0x80_seed(seed: u32) -> bool {
    matches!(seed, 0x0BDD_C1B0 | 0x0BDD_C9B0)
}

/// In-place symmetric XOR layer for Endfield v1.7.2 `0x85` VFS blocks.
pub fn decrypt_0x80_block(buf: &mut [u8], seed: u32) -> bool {
    if buf.len() > VFS_0X80_MAX_COMPRESSED_SIZE {
        return false;
    }
    let Some(schedule) = lookup_0x80_schedule(seed) else {
        return false;
    };
    let mut n = 0usize;
    let mut off = 0usize;
    while off < buf.len() {
        let mut row = schedule.fixed;
        for &(lane, high, ref lut) in &schedule.lanes {
            let idx = if high { (n >> 8) & 0xFF } else { n & 0xFF };
            row[lane] = lut[idx];
        }
        let take = (buf.len() - off).min(16);
        for j in 0..take {
            buf[off + j] ^= row[j];
        }
        n += 1;
        off += 16;
    }
    true
}

/// Endfield `LZ4Inv` decompressor (interleaved token nibbles + big-endian u16 match offset).
pub fn lz4inv_decompress(src: &[u8], expected_len: usize) -> Result<Vec<u8>> {
    let mut dst = Vec::with_capacity(expected_len);
    let mut pos = 0usize;
    while pos < src.len() {
        let token = src[pos];
        pos += 1;
        let lit_raw = token & 0b0011_0011;
        let enc_raw = (token & 0b1100_1100) >> 2;
        let mut lit_len = ((lit_raw & 0b11) | (lit_raw >> 2)) as usize;
        let mut match_len = ((enc_raw & 0b11) | (enc_raw >> 2)) as usize;

        if lit_len == 15 {
            loop {
                if pos >= src.len() {
                    return Err(OgError::InvalidFormat("Truncated LZ4Inv literal length".into()));
                }
                let b = src[pos];
                pos += 1;
                lit_len += b as usize;
                if b != 255 {
                    break;
                }
            }
        }
        if pos + lit_len > src.len() {
            return Err(OgError::InvalidFormat("Truncated LZ4Inv literal bytes".into()));
        }
        if dst.len() + lit_len > expected_len {
            return Err(OgError::InvalidFormat("LZ4Inv literal overflow".into()));
        }
        dst.extend_from_slice(&src[pos..pos + lit_len]);
        pos += lit_len;

        if pos >= src.len() {
            break;
        }
        if pos + 2 > src.len() {
            return Err(OgError::InvalidFormat("Truncated LZ4Inv match offset".into()));
        }
        let offset = ((src[pos] as usize) << 8) | (src[pos + 1] as usize);
        pos += 2;
        if offset == 0 || offset > dst.len() {
            return Err(OgError::InvalidFormat(format!(
                "Invalid LZ4Inv match offset {offset} at output {}",
                dst.len()
            )));
        }
        if match_len == 15 {
            loop {
                if pos >= src.len() {
                    return Err(OgError::InvalidFormat("Truncated LZ4Inv match length".into()));
                }
                let b = src[pos];
                pos += 1;
                match_len += b as usize;
                if b != 255 {
                    break;
                }
            }
        }
        let total_match = match_len + 4;
        if dst.len() + total_match > expected_len {
            return Err(OgError::InvalidFormat("LZ4Inv match overflow".into()));
        }
        let start = dst.len() - offset;
        for i in 0..total_match {
            let b = dst[start + i];
            dst.push(b);
        }
    }
    if dst.len() != expected_len {
        return Err(OgError::InvalidFormat(format!(
            "LZ4Inv decoded {} bytes, expected {expected_len}",
            dst.len()
        )));
    }
    Ok(dst)
}

#[inline]
pub fn derive_akpk_key(seed: u32) -> u32 {
    const MUL: u32 = 81_861_667;
    const XOR: u32 = 0x9C5A_0B29;
    let mut k = ((seed & 0xFF) ^ XOR).wrapping_mul(MUL);
    k = (k ^ ((seed >> 8) & 0xFF)).wrapping_mul(MUL);
    k = (k ^ ((seed >> 16) & 0xFF)).wrapping_mul(MUL);
    (k ^ ((seed >> 24) & 0xFF)).wrapping_mul(MUL)
}

/// Symmetric in-place AKPK/WEM XOR stream cipher.
pub fn decrypt_akpk_vfs(data: &mut [u8], seed: u32, data_offset: u32) {
    let mut key_idx = seed.wrapping_add(data_offset >> 2);
    let mut pos = 0usize;
    let align = (data_offset & 3) as usize;
    if align != 0 && !data.is_empty() {
        let key = derive_akpk_key(key_idx);
        let take = (4 - align).min(data.len());
        for i in 0..take {
            data[pos] ^= ((key >> ((align + i) * 8)) & 0xFF) as u8;
            pos += 1;
        }
        key_idx = key_idx.wrapping_add(1);
    }
    while data.len() - pos >= 4 {
        let key = derive_akpk_key(key_idx);
        let word = u32::from_le_bytes(data[pos..pos + 4].try_into().unwrap()) ^ key;
        data[pos..pos + 4].copy_from_slice(&word.to_le_bytes());
        pos += 4;
        key_idx = key_idx.wrapping_add(1);
    }
    if pos < data.len() {
        let key = derive_akpk_key(key_idx);
        for i in 0..(data.len() - pos) {
            data[pos + i] ^= ((key >> (i * 8)) & 0xFF) as u8;
        }
    }
}

pub fn decrypt_akpk_wem(data: &mut [u8], wem_id: u32) {
    decrypt_akpk_vfs(data, wem_id, 0);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vfs_chacha20_key_matches_base64() {
        let dec = base64_decode("6VsxesT4KFadI6hr8nHctT6Eb6dckk1nHbqOOPTKUuE=").unwrap();
        assert_eq!(dec.as_slice(), &VFS_CHACHA20_KEY);
    }

    #[test]
    fn chacha20_matches_rfc8439_vector() {
        let key: [u8; 32] = core::array::from_fn(|i| i as u8);
        let nonce: [u8; 12] = [0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x4A, 0x00, 0x00, 0x00, 0x00];
        let pt = b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the future, sunscreen would be it.";
        let mut buf = pt.to_vec();
        let mut enc = ChaCha20::new(&key, &nonce, 1);
        // Split across calls to verify leftover buffering.
        enc.apply_keystream(&mut buf[..17]);
        enc.apply_keystream(&mut buf[17..73]);
        enc.apply_keystream(&mut buf[73..]);
        assert_eq!(
            &buf[..16],
            &[0x6E, 0x2E, 0x35, 0x9A, 0x25, 0x68, 0xF9, 0x80, 0x41, 0xBA, 0x07, 0x28, 0xDD, 0x0D, 0x69, 0x81]
        );
        let mut dec = ChaCha20::new(&key, &nonce, 1);
        dec.apply_keystream(&mut buf);
        assert_eq!(buf, pt);
    }

    #[test]
    fn crc32_ieee_matches_standard_vector() {
        assert_eq!(crc32_ieee(b""), 0);
        assert_eq!(crc32_ieee(b"123456789"), 0xCBF4_3926);
    }

    #[test]
    fn base64_vigenere_and_lua_helpers_work() {
        let plain = br#"{"isInitial":true,"files":[]}"#;
        let enc: Vec<u8> = plain
            .iter()
            .enumerate()
            .map(|(i, &b)| b.wrapping_add(RES_INDEX_VIGENERE_KEY[i % RES_INDEX_VIGENERE_KEY.len()]))
            .collect();
        const B64: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        let mut b64 = String::new();
        for ch in enc.chunks(3) {
            let b0 = ch[0] as u32;
            let b1 = if ch.len() > 1 { ch[1] as u32 } else { 0 };
            let b2 = if ch.len() > 2 { ch[2] as u32 } else { 0 };
            let n = (b0 << 16) | (b1 << 8) | b2;
            b64.push(B64[((n >> 18) & 63) as usize] as char);
            b64.push(B64[((n >> 12) & 63) as usize] as char);
            b64.push(if ch.len() > 1 { B64[((n >> 6) & 63) as usize] as char } else { '=' });
            b64.push(if ch.len() > 2 { B64[(n & 63) as usize] as char } else { '=' });
        }
        assert_eq!(decrypt_res_index(&b64).unwrap(), plain);
        assert_eq!(normalize_newlines(b"a\r\n   \r\n\r\nb\r\n"), b"a\n   \nb\n");
    }

    #[test]
    fn xxtea_decrypts_known_roundtrip() {
        // Encrypt with standard XXTEA matching our decryptor (including length suffix).
        let msg = b"return { ok = true }\n";
        let mut v: Vec<u32> = msg
            .chunks(4)
            .map(|c| {
                let mut b = [0u8; 4];
                b[..c.len()].copy_from_slice(c);
                u32::from_le_bytes(b)
            })
            .collect();
        v.push(msg.len() as u32);
        let n = v.len();
        let k = [
            u32::from_le_bytes(XXTEA_KEY[0..4].try_into().unwrap()),
            u32::from_le_bytes(XXTEA_KEY[4..8].try_into().unwrap()),
            u32::from_le_bytes(XXTEA_KEY[8..12].try_into().unwrap()),
            u32::from_le_bytes(XXTEA_KEY[12..16].try_into().unwrap()),
        ];
        const DELTA: u32 = 0x9E37_79B9;
        let rounds = 6 + 52 / n;
        let mut sum = 0u32;
        let mut z = v[n - 1];
        for _ in 0..rounds {
            sum = sum.wrapping_add(DELTA);
            let e = (sum >> 2) & 3;
            for p in 0..(n - 1) {
                let y = v[p + 1];
                let mx = (((z >> 5) ^ (y << 2)).wrapping_add((y >> 3) ^ (z << 4)))
                    ^ ((sum ^ y).wrapping_add(k[(p & 3) ^ (e as usize)] ^ z));
                v[p] = v[p].wrapping_add(mx);
                z = v[p];
            }
            let y = v[0];
            let p = n - 1;
            let mx = (((z >> 5) ^ (y << 2)).wrapping_add((y >> 3) ^ (z << 4)))
                ^ ((sum ^ y).wrapping_add(k[(p & 3) ^ (e as usize)] ^ z));
            v[p] = v[p].wrapping_add(mx);
            z = v[p];
        }
        let ct: Vec<u8> = v.into_iter().flat_map(|w| w.to_le_bytes()).collect();
        assert_eq!(xxtea_decrypt(&ct, &XXTEA_KEY), msg);
    }

    #[test]
    fn vfs_aes_and_0x80_and_lz4inv_roundtrip() {
        // <= 256 B
        let orig_small: Vec<u8> = (0..100u8).collect();
        let mut small = orig_small.clone();
        decrypt_vfs_block(&mut small);
        assert_ne!(small, orig_small);
        decrypt_vfs_block(&mut small);
        assert_eq!(small, orig_small);

        // > 256 B strided
        let orig_large: Vec<u8> = (0..1024usize).map(|i| (i * 7 + 3) as u8).collect();
        let mut large = orig_large.clone();
        decrypt_vfs_block(&mut large);
        assert_ne!(large, orig_large);
        decrypt_vfs_block(&mut large);
        assert_eq!(large, orig_large);

        // 0x80 lane schedules
        for seed in [0x0BDD_C1B0u32, 0x0BDD_C9B0u32] {
            let mut b = vec![0x5Au8; 512];
            assert!(decrypt_0x80_block(&mut b, seed));
            assert_ne!(b, vec![0x5Au8; 512]);
            assert!(decrypt_0x80_block(&mut b, seed));
            assert_eq!(b, vec![0x5Au8; 512]);
        }
        assert!(!decrypt_0x80_block(&mut [0u8; 16], 0xDEAD_BEEF));

        // LZ4Inv 200x overlapping match vector from EndfieldStudio
        let mut encoded = vec![0xCD, b'A', 0x00, 0x01];
        let mut ext = 4095 - 19;
        while ext >= 255 {
            encoded.push(255);
            ext -= 255;
        }
        encoded.push(ext as u8);
        let decoded = lz4inv_decompress(&encoded, 4096).unwrap();
        assert_eq!(decoded, vec![b'A'; 4096]);
    }

    #[test]
    fn akpk_wem_xor_is_symmetric() {
        let orig = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01".to_vec();
        let mut buf = orig.clone();
        decrypt_akpk_wem(&mut buf, 1234567);
        assert_ne!(buf, orig);
        decrypt_akpk_wem(&mut buf, 1234567);
        assert_eq!(buf, orig);

        let mut unaligned = orig.clone();
        decrypt_akpk_vfs(&mut unaligned[3..], 999, 3);
        decrypt_akpk_vfs(&mut unaligned[3..], 999, 3);
        assert_eq!(unaligned, orig);
    }
}
