//! Persistent storage for CF Software user state.
//!
//!   - **Secrets** (API keys) live in the OS-native keystore via the
//!     `keyring` crate — Windows Credential Manager, macOS Keychain,
//!     Linux Secret Service. Never written to disk by us.
//!
//! Five Tauri commands wrap this module. JS side calls them via
//! `invoke("save_config", ...)` etc.

use std::fs;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};
use thiserror::Error;

const KEYRING_SERVICE: &str = "com.buteforce.cf-software";
const CONFIG_FILENAME: &str = "config.json";
const SECRET_DEEPGRAM: &str = "deepgram_api_key";
const LLM_PROVIDERS: [&str; 11] = [
    "openai",
    "anthropic",
    "gemini",
    "groq",
    "openrouter",
    "mistral",
    "deepseek",
    "xai",
    "ollama",
    "lmstudio",
    "custom",
];

#[derive(Debug, Error)]
pub enum ConfigError {
    #[error("io: {0}")]
    Io(#[from] std::io::Error),
    #[error("json: {0}")]
    Json(#[from] serde_json::Error),
    #[error("keyring: {0}")]
    Keyring(String),
    #[error("tauri path: {0}")]
    Path(String),
    #[error("invalid secret name")]
    InvalidSecretName,
}

// keyring::Error is not Send + Sync on all platforms, so we map it to
// a string here. Loses some type detail but keeps the error type clean.
impl From<keyring::Error> for ConfigError {
    fn from(e: keyring::Error) -> Self {
        ConfigError::Keyring(e.to_string())
    }
}

// Tauri commands need the error to be serialisable for the JS side.
impl serde::Serialize for ConfigError {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_str(&self.to_string())
    }
}

#[derive(Debug, Default, Clone, Serialize, Deserialize)]
pub struct AppConfig {
    #[serde(default)]
    pub vault_path: String,
    #[serde(default)]
    pub audio_device: String,
    /// STT language ("multi", "ta", "en-US", …). Empty in older config files
    /// (serde default); the JS side maps empty → the default ("multi").
    #[serde(default)]
    pub language: String,
    #[serde(default)]
    pub llm_provider: String,
    #[serde(default)]
    pub llm_base_url: String,
    #[serde(default)]
    pub llm_live_model: String,
    #[serde(default)]
    pub llm_summary_model: String,
    #[serde(default)]
    pub onboarded: bool,
}

fn config_path(app: &AppHandle) -> Result<PathBuf, ConfigError> {
    let dir = app
        .path()
        .app_config_dir()
        .map_err(|e| ConfigError::Path(format!("app_config_dir: {e}")))?;
    fs::create_dir_all(&dir)?;
    Ok(dir.join(CONFIG_FILENAME))
}

pub fn load(app: &AppHandle) -> Result<AppConfig, ConfigError> {
    let p = config_path(app)?;
    if !p.exists() {
        return Ok(AppConfig::default());
    }
    let raw = fs::read_to_string(&p)?;
    let cfg: AppConfig = serde_json::from_str(&raw)?;
    Ok(cfg)
}

pub fn save(app: &AppHandle, cfg: &AppConfig) -> Result<(), ConfigError> {
    let p = config_path(app)?;
    let json = serde_json::to_string_pretty(cfg)?;
    fs::write(&p, json)?;
    Ok(())
}

pub fn set_secret(name: &str, value: &str) -> Result<(), ConfigError> {
    validate_secret_name(name)?;
    let entry = keyring::Entry::new(KEYRING_SERVICE, name)?;
    entry.set_password(value)?;
    Ok(())
}

pub fn get_secret(name: &str) -> Result<Option<String>, ConfigError> {
    validate_secret_name(name)?;
    let entry = keyring::Entry::new(KEYRING_SERVICE, name)?;
    match entry.get_password() {
        Ok(v) => Ok(Some(v)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(e.into()),
    }
}

pub fn delete_secret(name: &str) -> Result<(), ConfigError> {
    validate_secret_name(name)?;
    let entry = keyring::Entry::new(KEYRING_SERVICE, name)?;
    match entry.delete_credential() {
        Ok(()) => Ok(()),
        Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(e.into()),
    }
}

fn validate_secret_name(name: &str) -> Result<(), ConfigError> {
    let is_provider_key = name
        .strip_suffix("_api_key")
        .is_some_and(|id| LLM_PROVIDERS.contains(&id));
    if name == SECRET_DEEPGRAM || is_provider_key {
        Ok(())
    } else {
        Err(ConfigError::InvalidSecretName)
    }
}

/// Resolve and create the directory the sidecar uses for its vector index
/// and model cache. Passed to the spawned sidecar as `CF_DATA_DIR`.
pub fn data_dir(app: &AppHandle) -> Result<PathBuf, ConfigError> {
    let dir = app
        .path()
        .app_data_dir()
        .map_err(|e| ConfigError::Path(format!("app_data_dir: {e}")))?
        .join("data");
    fs::create_dir_all(&dir)?;
    Ok(dir)
}

#[cfg(test)]
mod tests {
    use super::*;

    const UI_PROVIDERS: &str = include_str!("../../src/lib/providers.ts");

    fn ui_provider_ids() -> Vec<&'static str> {
        UI_PROVIDERS
            .lines()
            .filter_map(|line| line.trim().strip_prefix("id: \""))
            .filter_map(|rest| rest.split('"').next())
            .collect()
    }

    #[test]
    fn accepts_a_key_slot_for_every_provider_the_ui_offers() {
        let ids = ui_provider_ids();
        assert_eq!(ids.len(), LLM_PROVIDERS.len(), "providers.ts lists {ids:?}");
        for id in ids {
            let name = format!("{id}_api_key");
            assert!(validate_secret_name(&name).is_ok(), "{name} was rejected");
        }
        assert!(validate_secret_name("deepgram_api_key").is_ok());
    }

    #[test]
    fn rejects_unknown_secret_names() {
        for name in ["some_other_secret", "skynet_api_key", "_api_key", "openai"] {
            assert!(
                matches!(
                    validate_secret_name(name),
                    Err(ConfigError::InvalidSecretName)
                ),
                "{name} was accepted"
            );
        }
    }

    #[test]
    fn configs_written_before_the_model_picker_still_load() {
        let old = r#"{"vault_path":"C:/v","audio_device":"","language":"multi","onboarded":true}"#;
        let cfg: AppConfig = serde_json::from_str(old).unwrap();
        assert!(cfg.onboarded);
        assert!(cfg.llm_provider.is_empty() && cfg.llm_live_model.is_empty());
    }
}
