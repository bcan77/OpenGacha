//! Pure-Rust app utilities: SHA-256, version parsing, crash-log sanitization, task error & log-tail helpers (Phase 20).

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;
use std::sync::OnceLock;

use regex::Regex;

use crate::Result;

const SHA256_K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

/// Streaming FIPS 180-4 SHA-256 hasher (zero external dependencies).
pub struct Sha256 {
    h: [u32; 8],
    buf: [u8; 64],
    buf_len: usize,
    total_len: u64,
}

impl Default for Sha256 {
    fn default() -> Self {
        Self {
            h: [
                0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
            ],
            buf: [0u8; 64],
            buf_len: 0,
            total_len: 0,
        }
    }
}

impl Sha256 {
    fn compress(h: &mut [u32; 8], block: &[u8; 64]) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes(block[i * 4..i * 4 + 4].try_into().unwrap());
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = *h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = hh.wrapping_add(s1).wrapping_add(ch).wrapping_add(SHA256_K[i]).wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g; g = f; f = e; e = d.wrapping_add(t1);
            d = c; c = b; b = a; a = t1.wrapping_add(t2);
        }
        h[0] = h[0].wrapping_add(a); h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c); h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e); h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g); h[7] = h[7].wrapping_add(hh);
    }

    pub fn update(&mut self, mut data: &[u8]) {
        self.total_len += data.len() as u64;
        if self.buf_len > 0 {
            let take = (64 - self.buf_len).min(data.len());
            self.buf[self.buf_len..self.buf_len + take].copy_from_slice(&data[..take]);
            self.buf_len += take;
            data = &data[take..];
            if self.buf_len == 64 {
                Self::compress(&mut self.h, &self.buf);
                self.buf_len = 0;
            }
        }
        while data.len() >= 64 {
            let blk: &[u8; 64] = data[..64].try_into().unwrap();
            Self::compress(&mut self.h, blk);
            data = &data[64..];
        }
        if !data.is_empty() {
            self.buf[..data.len()].copy_from_slice(data);
            self.buf_len = data.len();
        }
    }

    pub fn finalize_hex(mut self) -> String {
        let bit_len = self.total_len.wrapping_mul(8);
        self.buf[self.buf_len] = 0x80;
        self.buf_len += 1;
        if self.buf_len > 56 {
            self.buf[self.buf_len..64].fill(0);
            Self::compress(&mut self.h, &self.buf);
            self.buf_len = 0;
        }
        self.buf[self.buf_len..56].fill(0);
        self.buf[56..64].copy_from_slice(&bit_len.to_be_bytes());
        Self::compress(&mut self.h, &self.buf);
        let mut out = String::with_capacity(64);
        for word in self.h {
            out.push_str(&format!("{word:08x}"));
        }
        out
    }
}

pub fn sha256_bytes(data: &[u8]) -> String {
    let mut h = Sha256::default();
    h.update(data);
    h.finalize_hex()
}

pub fn sha256_file(path: &Path) -> Result<String> {
    let mut f = File::open(path)?;
    let mut h = Sha256::default();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 { break; }
        h.update(&buf[..n]);
    }
    Ok(h.finalize_hex())
}

pub fn parse_version(ver: &str) -> Vec<u32> {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| Regex::new(r"\d+").unwrap());
    let cleaned = ver.trim().trim_start_matches(['v', 'V']);
    let mut parts: Vec<u32> = re.find_iter(cleaned).filter_map(|m| m.as_str().parse().ok()).take(4).collect();
    if parts.is_empty() { parts.push(0); }
    parts
}

pub fn is_newer_version(latest: &str, current: &str) -> bool {
    let mut a = parse_version(latest);
    let mut b = parse_version(current);
    let n = a.len().max(b.len());
    a.resize(n, 0);
    b.resize(n, 0);
    a > b
}

pub fn parse_sha256_text(text: &str) -> String {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| Regex::new(r"(?i)\b([0-9a-f]{64})\b").unwrap());
    re.find(text).map(|m| m.as_str().to_lowercase()).unwrap_or_default()
}

/// Exact match to `openzenless/error_reporting.py::sanitize_text`.
pub fn sanitize_text(text: &str, home_dir: &str, username: &str) -> String {
    if text.is_empty() { return String::new(); }
    let mut s = text.to_string();
    if !home_dir.is_empty() {
        let hp = home_dir.replace('\\', "/");
        let hw = home_dir.replace('/', "\\");
        let mut seen = Vec::new();
        for v in [home_dir, hp.as_str(), hw.as_str()] {
            if v.len() > 1 && !seen.contains(&v) {
                seen.push(v);
                s = s.replace(v, "<HOME>");
            }
        }
    }
    if !username.is_empty() {
        let esc = regex::escape(username);
        if let Ok(re1) = Regex::new(&format!(r"(/home/|/Users/){esc}(?:[/\\:\s]|$)")) {
            let mut out = String::with_capacity(s.len());
            let mut last = 0usize;
            for m in re1.find_iter(&s) {
                out.push_str(&s[last..m.start()]);
                let full = m.as_str();
                let pref = if full.starts_with("/home/") { "/home/" } else { "/Users/" };
                out.push_str(pref);
                out.push_str("<USER>");
                if let Some(ch) = full.chars().last() {
                    if matches!(ch, '/' | '\\' | ':' | ' ' | '\t' | '\n' | '\r') {
                        out.push(ch);
                    }
                }
                last = m.end();
            }
            out.push_str(&s[last..]);
            s = out;
        }
        if let Ok(re2) = Regex::new(&format!(r"(?i)([A-Za-z]:[\\/]+Users[\\/]+){esc}(?:[/\\:\s]|$)")) {
            let mut out = String::with_capacity(s.len());
            let mut last = 0usize;
            for cap in re2.captures_iter(&s) {
                let m = cap.get(0).unwrap();
                out.push_str(&s[last..m.start()]);
                out.push_str(&cap[1]);
                out.push_str("<USER>");
                if let Some(ch) = m.as_str().chars().last() {
                    if matches!(ch, '/' | '\\' | ':' | ' ' | '\t' | '\n' | '\r') {
                        out.push(ch);
                    }
                }
                last = m.end();
            }
            out.push_str(&s[last..]);
            s = out;
        }
    }
    s
}

pub fn compute_fingerprint(context: &str, title: &str, tb_text: &str) -> String {
    let lines: Vec<&str> = tb_text.lines().map(str::trim).filter(|s| !s.is_empty()).collect();
    let tail_start = lines.len().saturating_sub(4);
    let tb_tail = lines[tail_start..].join("\n");
    let seed = format!("{context}|{title}|{tb_tail}");
    sha256_bytes(seed.as_bytes())[..10].to_string()
}

pub fn parse_progress_hint(msg: &str) -> Option<i32> {
    static RATIO: OnceLock<Regex> = OnceLock::new();
    static PCT: OnceLock<Regex> = OnceLock::new();
    let r_re = RATIO.get_or_init(|| Regex::new(r"\b(\d+)\s*/\s*(\d+)\b").unwrap());
    if let Some(cap) = r_re.captures(msg) {
        let cur: i64 = cap[1].parse().ok()?;
        let tot: i64 = cap[2].parse().ok()?;
        if tot > 0 {
            return Some(((cur * 100) / tot).clamp(0, 100) as i32);
        }
    }
    let p_re = PCT.get_or_init(|| Regex::new(r"\b(\d{1,3})\s*%").unwrap());
    if let Some(cap) = p_re.captures(msg) {
        let val: i32 = cap[1].parse().ok()?;
        if (0..=100).contains(&val) {
            return Some(val);
        }
    }
    None
}

pub fn extract_meaningful_error(logs: &[String], rc: i32, err_msg: &str) -> String {
    static EXIT_ONLY: OnceLock<Regex> = OnceLock::new();
    let ex_re = EXIT_ONLY.get_or_init(|| Regex::new(r"(?i)^(?:exited with code|return code|exit)\s*-?\d+$").unwrap());
    let clean = err_msg.trim();
    if !clean.is_empty() && !ex_re.is_match(clean) {
        return clean.to_string();
    }
    const MARKERS: &[&str] = &[
        "error:", "[error]", "[rust:err]", "no .blk files resolved",
        "no exportable meshes", "no animatoreventpattern", "is unavailable",
        "traceback", "exception:", "failed",
    ];
    let mut fallback = String::new();
    for raw in logs.iter().rev() {
        let line = raw.trim();
        if line.is_empty() { continue; }
        let low = line.to_lowercase();
        for &m in MARKERS {
            if low.contains(m) {
                if matches!(m, "error:" | "[error]" | "[rust:err]" | "no .blk files resolved" | "no exportable meshes" | "no animatoreventpattern" | "is unavailable") {
                    let prefix: String = line.chars().take(360).collect();
                    return format!("{prefix} (exit {rc})");
                }
                if fallback.is_empty() {
                    fallback = line.to_string();
                }
                break;
            }
        }
    }
    if !fallback.is_empty() {
        let prefix: String = fallback.chars().take(360).collect();
        return format!("{prefix} (exit {rc})");
    }
    format!("Exited with code {rc}")
}

pub fn read_log_tail(path: &Path, max_lines: usize, max_bytes: u64) -> Result<String> {
    if !path.is_file() {
        return Ok(String::new());
    }
    let mut f = File::open(path)?;
    let len = f.metadata()?.len();
    let start = len.saturating_sub(max_bytes);
    f.seek(SeekFrom::Start(start))?;
    let mut buf = Vec::new();
    f.read_to_end(&mut buf)?;
    let s = String::from_utf8_lossy(&buf);
    let lines: Vec<&str> = s.lines().collect();
    let from = lines.len().saturating_sub(max_lines);
    Ok(lines[from..].join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_sanitize_and_versions_match() {
        assert_eq!(
            sha256_bytes(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert!(is_newer_version("v2.5.0", "2.4.1"));
        assert!(!is_newer_version("2.4.1", "v2.4.1"));
        assert_eq!(
            sanitize_text("err in /home/alice/foo and C:\\Users\\alice\\bar", "/home/alice", "alice"),
            "err in <HOME>/foo and C:\\Users\\<USER>\\bar"
        );
        assert_eq!(parse_progress_hint("Progress 3/4 files"), Some(75));
        assert_eq!(extract_meaningful_error(&["info ok".into(), "ERROR: bad blk".into()], 1, "Exited with code 1"), "ERROR: bad blk (exit 1)");
    }
}
