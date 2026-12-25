//! Multi-game pure-Rust zero-runtime-dependency core for OpenGacha Phase 4.

pub mod anim;
pub mod anim_parse;
pub mod app_utils;
pub mod audio_decode;
pub mod bundle;
pub mod containers;
pub mod encr;
pub mod fs_scan;
pub mod game;
pub mod games;
pub mod glb_loader;
pub mod glb_merge;
pub mod hash;
pub mod indexer;
pub mod lighting;
pub mod materials;
pub mod mesh;
pub mod mhy;
pub mod obj_loader;
pub mod sophon;
pub mod texture;
pub mod unity;
pub mod viewer_skin;
pub mod zip_io;

// Re-export ZZZ adapters at crate root for ergonomic compatibility with existing callers.
pub use games::zzz::{audio_map, res_dat, textmap};
pub use unity::UnityShader;

use std::fmt;
use std::io;
use std::path::{Path, PathBuf};

/// Unified error type returned by `og-core` parsers and builders.
#[derive(Debug)]
pub enum OgError {
    Io(io::Error),
    InvalidFormat(String),
    Json(serde_json::Error),
}

/// Backward-compatible alias for earlier `oz-core` callers.
pub type OzError = OgError;

impl fmt::Display for OgError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            OgError::Io(e) => write!(f, "I/O error: {e}"),
            OgError::InvalidFormat(msg) => write!(f, "Invalid format: {msg}"),
            OgError::Json(e) => write!(f, "JSON error: {e}"),
        }
    }
}

impl std::error::Error for OgError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            OgError::Io(e) => Some(e),
            OgError::Json(e) => Some(e),
            OgError::InvalidFormat(_) => None,
        }
    }
}

impl From<io::Error> for OgError {
    fn from(value: io::Error) -> Self {
        OgError::Io(value)
    }
}

impl From<serde_json::Error> for OgError {
    fn from(value: serde_json::Error) -> Self {
        OgError::Json(value)
    }
}

pub type Result<T> = std::result::Result<T, OgError>;

/// Resolve the active `files` / `StreamingAssets` root using automatic multi-game detection.
pub fn resolve_files_root(game_root: &Path) -> PathBuf {
    game::resolve_files_root_for(game::GameProfile::Auto, game_root)
}

/// Atomically move `src` onto `dst`, handling Windows `ERROR_ALREADY_EXISTS` / transient locks.
pub fn atomic_replace_file(src: &Path, dst: &Path) -> Result<()> {
    #[cfg(not(windows))]
    {
        std::fs::rename(src, dst)?;
        Ok(())
    }
    #[cfg(windows)]
    {
        let mut last_err: Option<io::Error> = None;
        for attempt in 0..8u64 {
            match std::fs::rename(src, dst) {
                Ok(()) => return Ok(()),
                Err(err) => {
                    let retryable = matches!(
                        err.kind(),
                        io::ErrorKind::AlreadyExists | io::ErrorKind::PermissionDenied
                    ) || matches!(err.raw_os_error(), Some(5 | 32 | 33 | 183));
                    if !retryable || attempt == 7 {
                        last_err = Some(err);
                        break;
                    }
                    if dst.exists() {
                        let _ = std::fs::remove_file(dst);
                    }
                    std::thread::sleep(std::time::Duration::from_millis(25 * (attempt + 1)));
                    last_err = Some(err);
                }
            }
        }
        Err(last_err
            .unwrap_or_else(|| io::Error::other("atomic_replace_file failed"))
            .into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn resolve_files_root_handles_android_and_direct_layouts() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_root_test_{nanos}"));
        let audio = tmp.join("com.HoYoverse.Nap").join("files").join("Audio");
        fs::create_dir_all(&audio).unwrap();

        assert_eq!(
            resolve_files_root(&tmp),
            tmp.join("com.HoYoverse.Nap").join("files")
        );
        assert_eq!(
            resolve_files_root(&audio),
            tmp.join("com.HoYoverse.Nap").join("files")
        );

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn atomic_replace_file_overwrites_existing_destination() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_atomic_replace_test_{nanos}"));
        fs::create_dir_all(&tmp).unwrap();
        let src = tmp.join("new.tmp");
        let dst = tmp.join("target.json");
        fs::write(&dst, b"old-data").unwrap();
        fs::write(&src, b"new-data").unwrap();

        atomic_replace_file(&src, &dst).unwrap();
        assert!(!src.exists());
        assert_eq!(fs::read(&dst).unwrap(), b"new-data");

        let _ = fs::remove_dir_all(&tmp);
    }
}
