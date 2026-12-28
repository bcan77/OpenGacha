//! Multi-game profile definitions and directory resolution for OpenGacha.

use std::path::{Path, PathBuf};

use serde::Serialize;

/// Supported HoYoverse / Unity game profiles handled by `og-core`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum GameProfile {
    #[default]
    Auto,
    ZenlessZoneZero,
    GenshinImpact,
    HonkaiStarRail,
    HonkaiImpact3,
    ArknightsEndfield,
    UnityGeneric,
}

/// JSON-serializable metadata describing a game profile's engine capabilities.
#[derive(Debug, Clone, Serialize)]
pub struct GameProfileMeta {
    pub id: &'static str,
    pub name: &'static str,
    pub branch: &'static str,
    pub containers: &'static [&'static str],
    pub status: &'static str,
}

impl GameProfile {
    /// Parse a CLI `--game` token into a `GameProfile`.
    pub fn parse_id(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "" | "auto" => Some(Self::Auto),
            "zzz" | "zenless" | "zenlesszonezero" | "nap" => Some(Self::ZenlessZoneZero),
            "genshin" | "genshinimpact" | "gi" | "hk4e" => Some(Self::GenshinImpact),
            "hsr" | "starrail" | "honkaistarrail" | "hkrpg" => Some(Self::HonkaiStarRail),
            "hi3" | "honkai3" | "honkaiimpact3" | "bh3" => Some(Self::HonkaiImpact3),
            "endfield" | "arknights_endfield" | "arknights-endfield" | "ak_endfield" | "ef" => {
                Some(Self::ArknightsEndfield)
            }
            "unity" | "generic" | "unityfs" => Some(Self::UnityGeneric),
            _ => None,
        }
    }

    /// Return the canonical short identifier.
    pub fn id(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::ZenlessZoneZero => "zzz",
            Self::GenshinImpact => "genshin",
            Self::HonkaiStarRail => "hsr",
            Self::HonkaiImpact3 => "hi3",
            Self::ArknightsEndfield => "endfield",
            Self::UnityGeneric => "unity",
        }
    }

    /// Return human-facing profile metadata.
    pub fn metadata(self) -> GameProfileMeta {
        match self {
            Self::Auto => GameProfileMeta {
                id: "auto",
                name: "Auto-Detect",
                branch: "MainLauncher",
                containers: &["blk", "unity3d", "bundle", "asb", "pck", "bnk"],
                status: "active",
            },
            Self::ZenlessZoneZero => GameProfileMeta {
                id: "zzz",
                name: "Zenless Zone Zero",
                branch: "ZenlessZoneZero",
                containers: &["blk", "pck", "bnk"],
                status: "active",
            },
            Self::GenshinImpact => GameProfileMeta {
                id: "genshin",
                name: "Genshin Impact",
                branch: "GenshinImpact",
                containers: &["blk", "pck", "bnk"],
                status: "planned_engine_ready",
            },
            Self::HonkaiStarRail => GameProfileMeta {
                id: "hsr",
                name: "Honkai: Star Rail",
                branch: "HonkaiStarRail",
                containers: &["asb", "block", "unity3d", "blk", "pck", "bnk"],
                status: "active",
            },
            Self::HonkaiImpact3 => GameProfileMeta {
                id: "hi3",
                name: "Honkai Impact 3rd",
                branch: "HonkaiImpact3",
                containers: &["wmv", "unity3d", "asb", "pck", "bnk"],
                status: "planned_engine_ready",
            },
            Self::ArknightsEndfield => GameProfileMeta {
                id: "endfield",
                name: "Arknights: Endfield",
                branch: "ArknightsEndfield",
                containers: &["blc", "chk", "ab", "pck", "usm"],
                status: "active",
            },
            Self::UnityGeneric => GameProfileMeta {
                id: "unity",
                name: "Generic UnityFS",
                branch: "MainLauncher",
                containers: &["unity3d", "bundle", "ab", "assets"],
                status: "active",
            },
        }
    }

    /// Return all concrete profiles exposed by `opengacha-rs games`.
    pub fn all_concrete() -> &'static [Self] {
        &[
            Self::ZenlessZoneZero,
            Self::GenshinImpact,
            Self::HonkaiStarRail,
            Self::HonkaiImpact3,
            Self::ArknightsEndfield,
            Self::UnityGeneric,
        ]
    }
}

/// Resolve the active `files` / `StreamingAssets` root for a specific game profile.
pub fn resolve_files_root_for(profile: GameProfile, game_root: &Path) -> PathBuf {
    let candidates: Vec<PathBuf> = match profile {
        GameProfile::ZenlessZoneZero => vec![
            game_root.join("com.HoYoverse.Nap").join("files"),
            game_root.join("com.miHoYo.Nap").join("files"),
            game_root.join("ZenlessZoneZero_Data").join("StreamingAssets"),
            game_root
                .join("ZenlessZoneZero Game")
                .join("ZenlessZoneZero_Data")
                .join("StreamingAssets"),
            game_root
                .join("ZenlessZoneZero")
                .join("ZenlessZoneZero_Data")
                .join("StreamingAssets"),
            game_root.join("files"),
            game_root.join("StreamingAssets"),
        ],
        GameProfile::GenshinImpact => vec![
            game_root.join("com.miHoYo.GenshinImpact").join("files"),
            game_root.join("GenshinImpact_Data").join("StreamingAssets"),
            game_root.join("YuanShen_Data").join("StreamingAssets"),
            game_root
                .join("Genshin Impact Game")
                .join("GenshinImpact_Data")
                .join("StreamingAssets"),
            game_root.join("files"),
            game_root.join("StreamingAssets"),
        ],
        GameProfile::HonkaiStarRail => vec![
            game_root.join("com.HoYoverse.hkrpgoversea").join("files"),
            game_root.join("com.miHoYo.hkrpg").join("files"),
            game_root.join("StarRail_Data").join("StreamingAssets"),
            game_root
                .join("Star Rail Games")
                .join("StarRail_Data")
                .join("StreamingAssets"),
            game_root.join("files"),
            game_root.join("StreamingAssets"),
        ],
        GameProfile::HonkaiImpact3 => vec![
            game_root.join("com.miHoYo.bh3global").join("files"),
            game_root.join("BH3_Data").join("StreamingAssets"),
            game_root.join("files"),
            game_root.join("StreamingAssets"),
        ],
        GameProfile::ArknightsEndfield => vec![
            game_root.join("Endfield_Data").join("StreamingAssets"),
            game_root.join("com.gryphline.endfieldg").join("files"),
            game_root.join("com.hypergryph.endfield").join("files"),
            game_root.join("StreamingAssets"),
            game_root.join("files"),
        ],
        GameProfile::UnityGeneric => vec![
            game_root.join("StreamingAssets"),
            game_root.join("files"),
        ],
        GameProfile::Auto => vec![
            game_root.join("com.HoYoverse.Nap").join("files"),
            game_root.join("com.miHoYo.Nap").join("files"),
            game_root.join("com.miHoYo.GenshinImpact").join("files"),
            game_root.join("com.HoYoverse.hkrpgoversea").join("files"),
            game_root.join("com.miHoYo.bh3global").join("files"),
            game_root.join("files"),
            game_root.join("ZenlessZoneZero_Data").join("StreamingAssets"),
            game_root
                .join("ZenlessZoneZero Game")
                .join("ZenlessZoneZero_Data")
                .join("StreamingAssets"),
            game_root
                .join("ZenlessZoneZero")
                .join("ZenlessZoneZero_Data")
                .join("StreamingAssets"),
            game_root.join("GenshinImpact_Data").join("StreamingAssets"),
            game_root.join("YuanShen_Data").join("StreamingAssets"),
            game_root.join("StarRail_Data").join("StreamingAssets"),
            game_root.join("BH3_Data").join("StreamingAssets"),
            game_root.join("Endfield_Data").join("StreamingAssets"),
            game_root.join("StreamingAssets"),
        ],
    };

    for cand in &candidates {
        if cand.exists() {
            return cand.clone();
        }
    }

    // Generic fallback: any `*_Data/StreamingAssets` directory one level deep.
    if let Ok(entries) = std::fs::read_dir(game_root) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() {
                if let Some(name) = p.file_name().and_then(|s| s.to_str()) {
                    if name.ends_with("_Data") {
                        let sa = p.join("StreamingAssets");
                        if sa.is_dir() {
                            return sa;
                        }
                    }
                }
            }
        }
    }

    if game_root.join("Blocks").exists()
        || game_root.join("Audio").exists()
        || game_root.join("Asb").exists()
        || game_root.join("VFS").exists()
    {
        return game_root.to_path_buf();
    }
    if let Some(name) = game_root.file_name().and_then(|s| s.to_str()) {
        if matches!(name, "Blocks" | "Audio" | "Asb" | "VFS") {
            if let Some(parent) = game_root.parent() {
                if parent.join("Blocks").exists()
                    || parent.join("Audio").exists()
                    || parent.join("Asb").exists()
                    || parent.join("VFS").exists()
                {
                    return parent.to_path_buf();
                }
            }
        }
    }
    game_root.to_path_buf()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn parses_game_profile_aliases() {
        assert_eq!(GameProfile::parse_id("zzz"), Some(GameProfile::ZenlessZoneZero));
        assert_eq!(GameProfile::parse_id("gi"), Some(GameProfile::GenshinImpact));
        assert_eq!(GameProfile::parse_id("hsr"), Some(GameProfile::HonkaiStarRail));
        assert_eq!(GameProfile::parse_id("hi3"), Some(GameProfile::HonkaiImpact3));
        assert_eq!(GameProfile::parse_id("endfield"), Some(GameProfile::ArknightsEndfield));
        assert_eq!(GameProfile::parse_id("arknights-endfield"), Some(GameProfile::ArknightsEndfield));
        assert_eq!(GameProfile::parse_id("unityfs"), Some(GameProfile::UnityGeneric));
        assert_eq!(GameProfile::parse_id("unknown"), None);
    }

    #[test]
    fn resolves_multi_game_streaming_assets_layouts() {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp = std::env::temp_dir().join(format!("og_game_root_{nanos}"));
        let hsr = tmp.join("StarRail_Data").join("StreamingAssets");
        let gi = tmp.join("gi").join("GenshinImpact_Data").join("StreamingAssets");
        let custom = tmp.join("custom").join("MyUnityGame_Data").join("StreamingAssets");
        fs::create_dir_all(&hsr).unwrap();
        fs::create_dir_all(&gi).unwrap();
        fs::create_dir_all(&custom).unwrap();

        assert_eq!(resolve_files_root_for(GameProfile::HonkaiStarRail, &tmp), hsr);
        assert_eq!(resolve_files_root_for(GameProfile::Auto, &tmp.join("gi")), gi);
        assert_eq!(resolve_files_root_for(GameProfile::UnityGeneric, &tmp.join("custom")), custom);

        let _ = fs::remove_dir_all(&tmp);
    }
}
