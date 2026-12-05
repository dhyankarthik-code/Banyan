//! Persistent storage for CF Software user state.
//!
//! Two surfaces:
//!
//!   - **Non-secret config** (vault path, audio device, onboarded flag)
//!     lives as plain JSON at `app_config_dir/config.json`. Debuggable,
//!     deletable, easy to back up.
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
const SECRET_OPENAI: &str = "openai_api_key";
// Legacy Groq-era entry. Still accepted so `clearConfig` can delete it.
const SECRET_GROQ: &str = "groq_api_key";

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
    match name {
        SECRET_DEEPGRAM | SECRET_OPENAI | SECRET_GROQ => Ok(()),
        _ => Err(ConfigError::InvalidSecretName),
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

    // These names are the contract with `src/lib/config.ts`. If the frontend
    // asks for a name this list rejects, saving onboarding fails.
    #[test]
    fn accepts_every_secret_name_the_frontend_uses() {
        for name in ["deepgram_api_key", "openai_api_key", "groq_api_key"] {
            assert!(validate_secret_name(name).is_ok(), "{name} was rejected");
        }
    }

    #[test]
    fn rejects_unknown_secret_names() {
        assert!(matches!(
            validate_secret_name("some_other_secret"),
            Err(ConfigError::InvalidSecretName)
        ));
    }
}
