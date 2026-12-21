//! Honkai: Star Rail (`hsr`) adapter for OpenGacha.
//!
//! Uses standard UnityFS / `.asb` / `.block` containers and Wwise `.pck`/`.bnk` audio,
//! reusing `og-core`'s bundle, mesh, texture, animation, and audio decoders directly.

pub mod map;

use std::path::{Path, PathBuf};

use serde::Serialize;

use crate::game::{resolve_files_root_for, GameProfile};

/// High-level asset category classified from an HSR asset/prefab name.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum HsrAssetCategory {
    Character,
    Monster,
    Npc,
    Weapon,
    Stage,
    Ui,
    Prop,
    Effect,
    Story,
    Unknown,
}

/// Discovered container directories inside a Honkai: Star Rail installation.
#[derive(Debug, Clone, Serialize)]
pub struct HsrDataLayout {
    pub files_root: PathBuf,
    pub asb_dir: Option<PathBuf>,
    pub audio_dir: Option<PathBuf>,
    pub video_dir: Option<PathBuf>,
}

/// Return true if `path` has a container extension used by Honkai: Star Rail.
pub fn is_hsr_container(path: &Path) -> bool {
    let Some(ext) = path.extension().and_then(|e| e.to_str()) else {
        return false;
    };
    matches!(
        ext.to_ascii_lowercase().as_str(),
        "asb" | "block" | "blk" | "unity3d" | "bundle" | "pck" | "bnk"
    )
}

/// Locate Honkai: Star Rail's `Asb`, `Audio`, and `Video` directories under `game_root`.
pub fn discover_hsr_layout(game_root: &Path) -> HsrDataLayout {
    let files_root = resolve_files_root_for(GameProfile::HonkaiStarRail, game_root);
    let pick = |names: &[&str]| -> Option<PathBuf> {
        for name in names {
            let p = files_root.join(name);
            if p.is_dir() {
                return Some(p);
            }
        }
        None
    };
    HsrDataLayout {
        asb_dir: pick(&["Asb", "Blocks", "AssetBundles"]),
        audio_dir: pick(&["Audio", "AudioAssets"]),
        video_dir: pick(&["Video", "Videos"]),
        files_root,
    }
}

/// Classify a Honkai: Star Rail prefab or asset path into a UI category.
pub fn classify_hsr_asset_name(name: &str) -> HsrAssetCategory {
    let n = name.trim().to_ascii_lowercase().replace('\\', "/");
    if n.is_empty() {
        return HsrAssetCategory::Unknown;
    }
    if n.contains("/spriteoutput/")
        || n.contains("/ui/")
        || n.starts_with("ui_")
        || n.starts_with("sprite_")
    {
        HsrAssetCategory::Ui
    } else if n.contains("/effects/") || n.starts_with("eff_") {
        HsrAssetCategory::Effect
    } else if n.contains("/story/") || n.starts_with("story_") {
        HsrAssetCategory::Story
    } else if n.contains("/characters/interactiveprop/")
        || n.contains("/props/")
        || n.contains("/prop/")
        || n.starts_with("prop_")
    {
        HsrAssetCategory::Prop
    } else if n.contains("/characters/avatar/")
        || n.contains("/avatar/")
        || n.starts_with("avatar_")
        || n.starts_with("char_")
    {
        HsrAssetCategory::Character
    } else if n.contains("/characters/monster/")
        || n.contains("/monster/")
        || n.starts_with("monster_")
        || n.starts_with("boss_")
    {
        HsrAssetCategory::Monster
    } else if n.contains("/characters/npc/") || n.contains("/npc/") || n.starts_with("npc_") {
        HsrAssetCategory::Npc
    } else if n.contains("/characters/weapon/")
        || n.contains("/weapon/")
        || n.starts_with("weapon_")
        || n.starts_with("lightcone_")
    {
        HsrAssetCategory::Weapon
    } else if n.contains("/stages/")
        || n.contains("/scenes/")
        || n.contains("/stage/")
        || n.contains("/level/")
        || n.starts_with("stage_")
        || n.starts_with("chap")
    {
        HsrAssetCategory::Stage
    } else {
        HsrAssetCategory::Unknown
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn detects_hsr_containers() {
        assert!(is_hsr_container(Path::new("Avatar_Kafka_00.asb")));
        assert!(is_hsr_container(Path::new("123456.block")));
        assert!(is_hsr_container(Path::new("Streamed_En_0.pck")));
        assert!(!is_hsr_container(Path::new("readme.txt")));
    }

    #[test]
    fn classifies_hsr_asset_names() {
        assert_eq!(
            classify_hsr_asset_name("Avatar_Kafka_00"),
            HsrAssetCategory::Character
        );
        assert_eq!(
            classify_hsr_asset_name("Monster_Automaton_Grizzly"),
            HsrAssetCategory::Monster
        );
        assert_eq!(
            classify_hsr_asset_name("NPC_W1_Citizen_01"),
            HsrAssetCategory::Npc
        );
        assert_eq!(
            classify_hsr_asset_name("Weapon_Kafka_01"),
            HsrAssetCategory::Weapon
        );
        assert_eq!(
            classify_hsr_asset_name("Chap01_ADV_Square"),
            HsrAssetCategory::Stage
        );
        assert_eq!(
            classify_hsr_asset_name("UI_AvatarIcon_1005"),
            HsrAssetCategory::Ui
        );
        assert_eq!(
            classify_hsr_asset_name("Prop_Chest_01"),
            HsrAssetCategory::Prop
        );
    }

    #[test]
    fn resolves_hsr_layout() {
        let base = std::env::temp_dir().join(format!("og_hsr_test_{}", std::process::id()));
        let asb = base.join("StarRail_Data/StreamingAssets/Asb");
        let audio = base.join("StarRail_Data/StreamingAssets/Audio");
        std::fs::create_dir_all(&asb).unwrap();
        std::fs::create_dir_all(&audio).unwrap();
        let layout = discover_hsr_layout(&base);
        assert_eq!(layout.asb_dir.as_deref(), Some(asb.as_path()));
        assert_eq!(layout.audio_dir.as_deref(), Some(audio.as_path()));
        assert!(layout.video_dir.is_none());
        let _ = std::fs::remove_dir_all(&base);
    }
}
