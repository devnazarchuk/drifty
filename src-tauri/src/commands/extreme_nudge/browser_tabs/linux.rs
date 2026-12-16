//! Hyprland browser-tab close and window lookup.
//!
//! Linux browsers expose no scripting dictionary to close a tab by URL, so
//! the close verifies through `hyprctl` that the frontmost window is the
//! target browser showing the target site, then sends Ctrl+W through the
//! virtual keyboard. Anything that cannot be verified fails closed.

use std::{process::Command, time::Duration};

use serde::Deserialize;

use super::super::ExtremeNudgeError;

const HYPRCTL_TIMEOUT: Duration = Duration::from_secs(3);
const WTYPE_TIMEOUT: Duration = Duration::from_secs(3);
const TAB_CLOSE_VERIFY_DELAY: Duration = Duration::from_millis(300);

#[derive(Clone, Debug, Default, Deserialize)]
pub(in crate::commands) struct LinuxWindow {
    #[serde(default)]
    pub address: String,
    #[serde(default)]
    pub class: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub at: [i32; 2],
    #[serde(default)]
    pub size: [i32; 2],
    #[serde(default)]
    pub fullscreen: i64,
}

pub(super) fn is_supported_linux_browser(app_name: &str) -> bool {
    browser_classes(app_name).is_some()
}

/// Hyprland window classes for a tracker browser display name.
fn browser_classes(app_name: &str) -> Option<&'static [&'static str]> {
    match app_name.trim() {
        "Google Chrome" | "Google Chrome Canary" => {
            Some(&["google-chrome", "google-chrome-stable", "chrome"])
        }
        "Chromium" => Some(&["chromium", "chromium-browser"]),
        "Brave Browser" => Some(&["brave-browser", "brave"]),
        "Microsoft Edge" => Some(&["microsoft-edge", "microsoft-edge-stable"]),
        "Vivaldi" => Some(&["vivaldi", "vivaldi-stable"]),
        "Opera" => Some(&["opera"]),
        "Firefox" | "Firefox Developer Edition" => Some(&["firefox", "firefox-esr"]),
        "Floorp" => Some(&["floorp"]),
        "LibreWolf" => Some(&["librewolf"]),
        "Waterfox" => Some(&["waterfox"]),
        "Whale" => Some(&["whale"]),
        "Zen" => Some(&["zen", "zen-browser"]),
        _ => None,
    }
}

fn class_matches(window_class: &str, classes: &[&str]) -> bool {
    classes
        .iter()
        .any(|class| window_class.eq_ignore_ascii_case(class))
}

/// Whether a window title plausibly belongs to a page on `domain`. Window
/// titles carry the site name ("Video - YouTube — Zen Browser"), not the URL.
pub(super) fn title_matches_domain(title: &str, domain: &str) -> bool {
    let title = title.to_ascii_lowercase();
    let domain = domain.trim().trim_start_matches("www.").to_ascii_lowercase();
    if domain.contains("youtube") {
        return title.contains("youtube");
    }
    match domain.split('.').next() {
        Some(label) if !label.is_empty() => title.contains(label),
        _ => false,
    }
}

fn target_domain(site_domain: Option<&str>, site_url: Option<&str>) -> Option<String> {
    super::matching::normalized_site_domain(site_domain)
        .or_else(|| site_url.and_then(super::matching::site_domain_from_url))
}

fn run_hyprctl_json(args: &[&str]) -> Result<serde_json::Value, String> {
    let output = crate::bounded_process::output(
        Command::new("hyprctl").args(args),
        HYPRCTL_TIMEOUT,
    )
    .map_err(|error| format!("hyprctl unavailable: {error}"))?;
    if !output.status.success() {
        return Err("hyprctl command failed".to_string());
    }
    serde_json::from_slice(&output.stdout).map_err(|_| "hyprctl output was not JSON".to_string())
}

fn hyprland_windows() -> Result<Vec<LinuxWindow>, String> {
    let value = run_hyprctl_json(&["-j", "clients"])?;
    serde_json::from_value(value).map_err(|_| "hyprctl clients had an unexpected shape".to_string())
}

/// Whether the frontmost Hyprland window is fullscreen, when it can be read.
pub(in crate::commands) fn active_window_is_fullscreen() -> Option<bool> {
    hyprland_active_window().ok().flatten().map(|window| window.fullscreen != 0)
}

fn hyprland_active_window() -> Result<Option<LinuxWindow>, String> {
    let value = run_hyprctl_json(&["-j", "activewindow"])?;
    let window: LinuxWindow =
        serde_json::from_value(value).map_err(|_| "hyprctl activewindow had an unexpected shape".to_string())?;
    if window.class.is_empty() && window.title.is_empty() {
        return Ok(None);
    }
    Ok(Some(window))
}

fn focus_window(window: &LinuxWindow) -> Result<(), ExtremeNudgeError> {
    let selector = if !window.address.trim().is_empty() {
        format!("address:{}", window.address)
    } else if !window.class.trim().is_empty() {
        format!("class:{}", window.class)
    } else {
        return Err(tab_not_found("linux_window_focus_unavailable"));
    };
    let output = crate::bounded_process::output(
        Command::new("hyprctl").args(["dispatch", "focuswindow", &selector]),
        HYPRCTL_TIMEOUT,
    )
    .map_err(|_| tab_not_found("linux_window_focus_unavailable"))?;
    if !output.status.success() {
        return Err(tab_not_found("linux_window_focus_unavailable"));
    }
    std::thread::sleep(Duration::from_millis(120));
    Ok(())
}

/// The window a close or pet approach may act on: the target browser's window
/// whose title matches the target site when a domain is known.
pub(in crate::commands) fn find_target_window(
    browser_name: Option<&str>,
    app_name: &str,
    site_domain: Option<&str>,
    site_url: Option<&str>,
) -> Option<LinuxWindow> {
    let windows = hyprland_windows().ok()?;
    let domain = target_domain(site_domain, site_url);
    let candidates: Vec<&LinuxWindow> = windows
        .iter()
        .filter(|window| {
            match browser_name.and_then(browser_classes) {
                Some(classes) => class_matches(&window.class, classes),
                None => window.class.eq_ignore_ascii_case(app_name.trim()),
            }
        })
        .collect();
    if let Some(domain) = &domain {
        return candidates
            .into_iter()
            .find(|window| title_matches_domain(&window.title, domain))
            .cloned();
    }
    candidates.into_iter().next().cloned()
}

fn tab_not_found(diagnostic: &str) -> ExtremeNudgeError {
    ExtremeNudgeError::BrowserTabNotFound {
        diagnostic: diagnostic.to_string(),
    }
}

pub(super) fn close_frontmost_tab(
    browser_name: &str,
    site_url: Option<&str>,
    site_domain: Option<&str>,
) -> Result<String, ExtremeNudgeError> {
    let classes = browser_classes(browser_name)
        .ok_or_else(|| tab_not_found("unsupported_browser"))?;
    let domain = target_domain(site_domain, site_url);

    let mut active = hyprland_active_window()
        .map_err(|_| tab_not_found("linux_active_window_unavailable"))?
        .ok_or_else(|| tab_not_found("linux_no_active_window"))?;
    let active_matches = class_matches(&active.class, classes)
        && domain
            .as_ref()
            .map_or(true, |domain| title_matches_domain(&active.title, domain));

    if !active_matches {
        // The distracting browser window may exist but not be focused (common
        // during an intervention when the pet just arrived). Focus the verified
        // target window first; only then send the close key.
        let target = find_target_window(Some(browser_name), browser_name, site_domain, site_url)
            .ok_or_else(|| tab_not_found("linux_browser_tab_not_frontmost"))?;
        focus_window(&target)?;
        active = hyprland_active_window()
            .map_err(|_| tab_not_found("linux_active_window_unavailable"))?
            .ok_or_else(|| tab_not_found("linux_no_active_window"))?;
        if !class_matches(&active.class, classes) {
            return Err(tab_not_found("linux_browser_tab_not_frontmost"));
        }
        if let Some(domain) = &domain {
            if !title_matches_domain(&active.title, domain) {
                return Err(tab_not_found("linux_window_title_mismatch"));
            }
        }
    }

    let output = crate::bounded_process::output(
        Command::new("wtype").args(["-M", "ctrl", "-k", "w", "-m", "ctrl"]),
        WTYPE_TIMEOUT,
    )
    .map_err(|_| tab_not_found("linux_synthetic_keyboard_unavailable"))?;
    if !output.status.success() {
        return Err(tab_not_found("linux_synthetic_keyboard_unavailable"));
    }

    std::thread::sleep(TAB_CLOSE_VERIFY_DELAY);
    let after = hyprland_active_window().ok().flatten();
    let title_changed = after
        .as_ref()
        .map_or(true, |window| window.title != active.title);
    if !title_changed {
        return Err(tab_not_found("linux_tab_close_unverified"));
    }
    Ok("linux_hyprland_ctrl_w_front_tab".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn window(class: &str, title: &str) -> LinuxWindow {
        LinuxWindow {
            address: "0xabc".to_string(),
            class: class.to_string(),
            title: title.to_string(),
            at: [0, 0],
            size: [800, 600],
            fullscreen: 0,
        }
    }

    #[test]
    fn linux_browser_classes_cover_tracked_display_names() {
        assert!(is_supported_linux_browser("Zen"));
        assert!(is_supported_linux_browser("Brave Browser"));
        assert!(is_supported_linux_browser("Google Chrome"));
        assert!(is_supported_linux_browser("Firefox"));
        assert!(!is_supported_linux_browser("Safari"));
        assert!(!is_supported_linux_browser("Unknown Browser"));
    }

    #[test]
    fn linux_title_matching_uses_the_site_name_in_window_titles() {
        assert!(title_matches_domain("Some video - YouTube — Zen Browser", "youtube.com"));
        assert!(title_matches_domain("A song - YouTube Music - Brave", "music.youtube.com"));
        assert!(title_matches_domain("Watch - Chess.com", "www.chess.com"));
        assert!(!title_matches_domain("Docs - Zen Browser", "youtube.com"));
        assert!(!title_matches_domain("Watch - Chess.com", "youtube.com"));
    }

    #[test]
    fn linux_focus_target_requires_a_selector() {
        let mut target = window("", "YouTube");
        target.address.clear();
        assert!(focus_window(&target).is_err());
    }

    #[test]
    fn linux_clients_parse_hyprctl_geometry() {
        let windows: Vec<LinuxWindow> = serde_json::from_value(serde_json::json!([
            {
                "address": "0xabc",
                "class": "zen",
                "title": "Some video - YouTube — Zen Browser",
                "at": [11, 40],
                "size": [1200, 900],
                "pid": 4242
            }
        ]))
        .unwrap();

        assert_eq!(windows.len(), 1);
        assert_eq!(windows[0].class, "zen");
        assert_eq!(windows[0].address, "0xabc");
        assert_eq!(windows[0].at, [11, 40]);
        assert_eq!(windows[0].size, [1200, 900]);
    }

    #[test]
    fn linux_target_domain_prefers_the_captured_domain() {
        assert_eq!(
            target_domain(Some("WWW.YouTube.com"), Some("https://example.com/watch")),
            Some("youtube.com".to_string())
        );
        assert_eq!(
            target_domain(None, Some("https://www.youtube.com/watch?v=abc")),
            Some("youtube.com".to_string())
        );
        assert_eq!(target_domain(None, None), None);
    }
}
