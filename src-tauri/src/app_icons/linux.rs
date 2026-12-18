//! Linux application icons from desktop entries and the icon theme.
//!
//! A Linux app identity is a desktop file ID (or a Flatpak/Snap ID), not an
//! executable. The desktop entry names its icon; the icon theme maps that name
//! to a file. Only PNG is returned: the existing cache stores PNG, and this
//! module must not add an SVG renderer just for an icon. A missing icon stays
//! None, exactly like an unknown app on the other platforms.

use std::fs;
use std::path::{Path, PathBuf};

const MAX_DESKTOP_BYTES: u64 = 64 * 1024;
const MIN_ICON_PX: u32 = 128;

fn data_roots(environment: &[(String, String)]) -> Vec<PathBuf> {
    let value = |key: &str| {
        environment
            .iter()
            .find(|(name, _)| name == key)
            .map(|(_, value)| value.clone())
    };
    let home = value("HOME").map(PathBuf::from).unwrap_or_default();
    let data_home = value("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .unwrap_or_else(|| home.join(".local/share"));
    let raw = value("XDG_DATA_DIRS").unwrap_or_else(|| "/usr/local/share:/usr/share".into());
    let mut roots = vec![data_home];
    roots.extend(
        raw.split(':')
            .filter(|part| !part.is_empty())
            .map(PathBuf::from)
            .filter(|path| path.is_absolute()),
    );
    roots.push(home.join(".icons"));
    roots
}

fn environment() -> Vec<(String, String)> {
    std::env::vars().collect()
}

/// Read `Icon=` (and `Name=`) from `[Desktop Entry]` without a full INI crate.
pub(super) fn desktop_icon_name(text: &str) -> Option<String> {
    let mut in_entry = false;
    for line in text.lines() {
        let line = line.trim();
        if line.starts_with('[') {
            in_entry = line == "[Desktop Entry]";
            continue;
        }
        if !in_entry {
            continue;
        }
        if let Some(value) = line.strip_prefix("Icon=") {
            let value = value.trim();
            if !value.is_empty() {
                return Some(value.to_string());
            }
        }
    }
    None
}

fn desktop_file_for(app_id: &str, roots: &[PathBuf]) -> Option<PathBuf> {
    let file_name = if app_id.ends_with(".desktop") {
        app_id.to_string()
    } else {
        format!("{app_id}.desktop")
    };
    for root in roots {
        let candidate = root.join("applications").join(&file_name);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

fn icon_name(app_id: Option<&str>, app_name: &str, roots: &[PathBuf]) -> String {
    if let Some(app_id) = app_id.map(str::trim).filter(|value| !value.is_empty()) {
        if let Some(desktop) = desktop_file_for(app_id, roots) {
            if let Ok(metadata) = fs::metadata(&desktop) {
                if metadata.len() <= MAX_DESKTOP_BYTES {
                    if let Ok(text) = fs::read_to_string(&desktop) {
                        if let Some(name) = desktop_icon_name(&text) {
                            return name;
                        }
                    }
                }
            }
        }
        // Flatpak requires Icon= to equal the application ID; for many other
        // apps it is also the desktop ID. Trying it is harmless.
        if !app_id.contains('/') {
            return app_id.to_string();
        }
        if Path::new(app_id).is_absolute() {
            // Some desktop entries point Icon= at an absolute file.
            return app_id.to_string();
        }
        return Path::new(app_id)
            .file_stem()
            .map(|stem| stem.to_string_lossy().into_owned())
            .unwrap_or_else(|| app_name.to_lowercase());
    }
    app_name.trim().to_lowercase().replace(' ', "-")
}

fn icon_size(directory: &str) -> Option<u32> {
    let (width, _height) = directory.split_once('x')?;
    width.parse().ok()
}

/// First PNG for `name`, preferring hicolor and then large sizes.
fn find_icon(name: &str, roots: &[PathBuf]) -> Option<PathBuf> {
    let direct = Path::new(name);
    if direct.is_absolute() && direct.extension().is_some_and(|ext| ext == "png") {
        return direct.is_file().then(|| direct.to_path_buf());
    }
    let file_name = format!("{name}.png");
    for root in roots {
        let pixmap = root.join("pixmaps").join(&file_name);
        if pixmap.is_file() {
            return Some(pixmap);
        }
        let icons = root.join("icons");
        let Ok(themes) = fs::read_dir(&icons) else {
            continue;
        };
        let mut theme_dirs: Vec<PathBuf> = themes.flatten().map(|entry| entry.path()).collect();
        theme_dirs.sort_by_key(|path| (path.file_name() != Some("hicolor".as_ref()), path.clone()));
        for theme in theme_dirs {
            let Ok(sizes) = fs::read_dir(&theme) else {
                continue;
            };
            let mut candidates: Vec<(u32, PathBuf)> = Vec::new();
            for size in sizes.flatten() {
                let Some(px) = icon_size(&size.file_name().to_string_lossy()) else {
                    continue;
                };
                let candidate = size.path().join("apps").join(&file_name);
                if candidate.is_file() {
                    candidates.push((px, candidate));
                }
            }
            candidates.sort_by_key(|(px, _)| std::cmp::Reverse(*px));
            if let Some((px, path)) = candidates.into_iter().next() {
                if px >= MIN_ICON_PX {
                    return Some(path);
                }
            }
        }
    }
    None
}

pub(super) fn resolve_icon_path_with(
    app_id: Option<&str>,
    app_name: &str,
    roots: &[PathBuf],
) -> Option<PathBuf> {
    let name = icon_name(app_id, app_name, roots);
    find_icon(&name, roots)
}

pub(super) fn resolve_icon_path(app_id: Option<&str>, app_name: &str) -> Option<PathBuf> {
    resolve_icon_path_with(app_id, app_name, &data_roots(&environment()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write(path: &Path, text: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }

    #[test]
    fn reads_only_the_desktop_entry_group() {
        let text = "[Desktop Action x]\nIcon=wrong\n[Desktop Entry]\nName=A\nIcon=right\n";
        assert_eq!(desktop_icon_name(text).as_deref(), Some("right"));
        assert_eq!(desktop_icon_name("[Desktop Entry]\nName=NoIcon\n"), None);
    }

    #[test]
    fn resolves_through_the_desktop_entry_and_hicolor() {
        let root = tempfile::tempdir().unwrap();
        let root_path = root.path();
        write(
            &root_path.join("applications/org.example.Editor.desktop"),
            "[Desktop Entry]\nName=Editor\nIcon=org.example.Editor\n",
        );
        let icon = root_path.join("icons/hicolor/128x128/apps/org.example.Editor.png");
        write(&icon, "png");
        assert_eq!(
            resolve_icon_path_with(Some("org.example.Editor"), "Editor", &[root_path.to_path_buf()]),
            Some(icon)
        );
    }

    #[test]
    fn prefers_the_largest_size() {
        let root = tempfile::tempdir().unwrap();
        let root_path = root.path();
        for size in ["48x48", "256x256", "128x128"] {
            write(&root_path.join(format!("icons/hicolor/{size}/apps/tool.png")), "png");
        }
        assert_eq!(
            resolve_icon_path_with(None, "tool", &[root_path.to_path_buf()]),
            Some(root_path.join("icons/hicolor/256x256/apps/tool.png"))
        );
    }

    #[test]
    fn a_small_icon_is_not_used() {
        let root = tempfile::tempdir().unwrap();
        let root_path = root.path();
        write(&root_path.join("icons/hicolor/32x32/apps/tool.png"), "png");
        assert_eq!(
            resolve_icon_path_with(None, "tool", &[root_path.to_path_buf()]),
            None
        );
    }

    #[test]
    fn an_absolute_png_icon_name_is_used_directly() {
        let root = tempfile::tempdir().unwrap();
        let icon = root.path().join("custom.png");
        write(&icon, "png");
        assert_eq!(
            resolve_icon_path_with(Some(icon.to_str().unwrap()), "x", &[root.path().to_path_buf()]),
            Some(icon)
        );
    }
}
