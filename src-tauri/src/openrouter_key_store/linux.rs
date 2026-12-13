//! Linux OpenRouter API key storage backed by the Secret Service.
//!
//! `keyring` talks to the freedesktop Secret Service over DBus, which GNOME
//! Keyring, KWallet and KeePassXC provide. Service and account strings match
//! the macOS and Windows implementations so every platform describes the same
//! logical secret, even though the stores are independent.

use keyring::{Entry, Error as KeyringError};

const OPENROUTER_API_KEY_SERVICE: &str = "so.drifty.openrouter-api-key";
const OPENROUTER_API_KEY_ACCOUNT: &str = "desktop";

fn credential_entry(identifier: &str) -> Result<Entry, String> {
    Entry::new(
        &crate::credential_namespace::service_for_app(
            OPENROUTER_API_KEY_SERVICE,
            identifier,
            cfg!(debug_assertions),
        ),
        OPENROUTER_API_KEY_ACCOUNT,
    )
    .map_err(|error| format!("Unable to open OpenRouter API key credential: {error}"))
}

pub fn load_api_key(identifier: &str) -> Result<Option<String>, String> {
    match credential_entry(identifier)?.get_password() {
        Ok(value) => Ok(Some(value)),
        Err(KeyringError::NoEntry) => Ok(None),
        Err(error) => Err(format!(
            "Unable to read OpenRouter API key from the Secret Service: {error}"
        )),
    }
}

pub fn save_api_key(identifier: &str, value: &str) -> Result<(), String> {
    let trimmed_value = value.trim();
    if trimmed_value.is_empty() {
        return clear_api_key(identifier);
    }

    credential_entry(identifier)?
        .set_password(trimmed_value)
        .map_err(|error| {
            format!("Unable to save OpenRouter API key in the Secret Service: {error}")
        })
}

pub fn clear_api_key(identifier: &str) -> Result<(), String> {
    match credential_entry(identifier)?.delete_credential() {
        Ok(()) | Err(KeyringError::NoEntry) => Ok(()),
        Err(error) => Err(format!(
            "Unable to clear OpenRouter API key from the Secret Service: {error}"
        )),
    }
}

/// A desktop unlock prompt is owned by the Secret Service; recovery uses the
/// same serialized native store.
pub fn recover_api_key(identifier: &str, value: Option<&str>) -> Result<Option<String>, String> {
    if let Some(value) = value {
        save_api_key(identifier, value)?;
    }
    load_api_key(identifier)
}
