use std::sync::Mutex;

use tauri::menu::{CheckMenuItem, Menu, MenuItem, MenuItemKind, PredefinedMenuItem, Submenu};
use tauri::{AppHandle, Manager, Runtime};

use crate::shell_action::{self, app_menu_id, ShellAction};
use crate::tray::{latest_tray_language, TrayLanguage};

/// The product manual, in English for every language until it is translated.
pub(crate) const DRIFTY_GUIDE_URL: &str = "https://docs.drifty.so/";
/// The same Discord invite as Settings › Community.
pub(crate) const DRIFTY_COMMUNITY_URL: &str = "https://discord.gg/NxcubTe2KD";

struct LocalizedItem {
    item: MenuItemKind<tauri::Wry>,
    english: &'static str,
    korean: &'static str,
    spanish: &'static str,
}

/// The menu bar is installed once. Keeping its tree and changing labels in
/// place preserves both muda's click targets and the Dev Mode check state.
struct AppMenu {
    _menu: Menu<tauri::Wry>,
    localized: Vec<LocalizedItem>,
    language: Option<TrayLanguage>,
}

struct AppMenuState(Mutex<AppMenu>);

impl AppMenu {
    fn set_language(&mut self, language: TrayLanguage) -> tauri::Result<()> {
        if self.language == Some(language) {
            return Ok(());
        }
        self.language = None;
        for item in &self.localized {
            let text = language.pick(item.english, item.korean, item.spanish);
            match &item.item {
                MenuItemKind::MenuItem(item) => item.set_text(text)?,
                MenuItemKind::Predefined(item) => item.set_text(text)?,
                _ => unreachable!("only text and predefined items are localized"),
            }
        }
        self.language = Some(language);
        Ok(())
    }
}

/// Startup and language refresh both run on the main thread. No worker may
/// hold AppMenuState while a native setter waits for that thread.
pub(crate) fn setup_app_menu(app: &AppHandle) -> tauri::Result<()> {
    // Windows WebView2 surfaces Menu::default() as a native menubar.
    // The product chrome already lives in the renderer.
    if cfg!(windows) {
        return Ok(());
    }

    let language = latest_tray_language(app);
    if let Some(state) = app.try_state::<AppMenuState>() {
        return state
            .0
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .set_language(language);
    }

    let menu = Menu::default(app)?;
    if !menu.items()?.is_empty() {
        let _ = menu.remove_at(0)?;
    }
    let (app_submenu, mut localized) = build_app_submenu(app, language)?;
    menu.insert(&app_submenu, 0)?;
    let (view_submenu, view_localized) = build_view_submenu(app, language)?;
    replace_default_submenu(&menu, "View", &view_submenu)?;
    localized.extend(view_localized);
    let (help_submenu, help_localized) = build_help_submenu(app, language)?;
    replace_default_submenu(&menu, "Help", &help_submenu)?;
    localized.extend(help_localized);
    menu.set_as_app_menu()?;
    // AppKit adds its search field to the submenu registered as the Help menu.
    #[cfg(target_os = "macos")]
    help_submenu.set_as_help_menu_for_nsapp()?;
    app.manage(AppMenuState(Mutex::new(AppMenu {
        _menu: menu,
        localized,
        language: Some(language),
    })));
    Ok(())
}

/// Remove the app-wide menu on Linux once startup windows exist. GTK shows
/// it as an in-window menubar while the product chrome lives in the renderer.
/// Creation stays in `setup_app_menu` so the pet window is built with the
/// menu attached (removing or hiding it there leaves its Hyprland layer
/// surface unmapped); the pet window makes it transparent instead.
#[cfg(target_os = "linux")]
pub(crate) fn remove_app_menu_after_setup(app: &AppHandle) {
    use crate::commands::PET_MODE_WINDOW_LABEL;

    for (label, window) in app.webview_windows() {
        if label == PET_MODE_WINDOW_LABEL {
            continue;
        }
        if let Err(error) = window.remove_menu() {
            eprintln!("could not remove the Linux app menu from {label}: {error}");
        }
    }
}

pub(crate) fn handle_app_menu_event(app: &AppHandle, id: &str) {
    if let Some(url) = help_link_url(id) {
        use tauri_plugin_opener::OpenerExt;
        if let Err(error) = app.opener().open_url(url, None::<&str>) {
            eprintln!("could not open {url} from the Help menu: {error}");
        }
        return;
    }
    let Some(action) = ShellAction::from_app_menu_id(id) else {
        return;
    };

    shell_action::dispatch(app, action);
}

#[tauri::command]
pub(crate) fn app_menu_set_dev_mode_checked(app: AppHandle, checked: bool) -> Result<(), String> {
    let Some(menu) = app.menu() else {
        return Ok(());
    };
    let Some(dev_mode) = find_check_menu_item(
        menu.items().map_err(|error| error.to_string())?,
        app_menu_id::DEV_MODE,
    )
    .map_err(|error| error.to_string())?
    else {
        return Err("Dev Mode menu item is not checkable".to_string());
    };

    dev_mode
        .set_checked(checked)
        .map_err(|error| error.to_string())
}

/// View › Back and Forward follow the window's own back and forward buttons.
/// The renderer reports when either has nowhere to go so the items dim.
#[tauri::command]
pub(crate) fn app_menu_set_navigation_state(
    app: AppHandle,
    can_go_back: bool,
    can_go_forward: bool,
) -> Result<(), String> {
    let Some(menu) = app.menu() else {
        return Ok(());
    };
    let items = menu.items().map_err(|error| error.to_string())?;
    for (id, enabled) in [
        (app_menu_id::NAVIGATE_BACK, can_go_back),
        (app_menu_id::NAVIGATE_FORWARD, can_go_forward),
    ] {
        let found = find_menu_item(items.clone(), id).map_err(|error| error.to_string())?;
        if let Some(item) = found {
            item.set_enabled(enabled)
                .map_err(|error| error.to_string())?;
        }
    }
    Ok(())
}

fn find_menu_item<R: Runtime>(
    items: Vec<MenuItemKind<R>>,
    id: &str,
) -> tauri::Result<Option<MenuItem<R>>> {
    for item in items {
        if item.id() == id {
            return Ok(item.as_menuitem().cloned());
        }
        if let Some(submenu) = item.as_submenu() {
            if let Some(found) = find_menu_item(submenu.items()?, id)? {
                return Ok(Some(found));
            }
        }
    }
    Ok(None)
}

/// Swap one of the default menu's submenus (matched by its English title) for
/// Drifty's own, in the same place; append it when the default has none.
fn replace_default_submenu(
    menu: &Menu<tauri::Wry>,
    title: &str,
    replacement: &Submenu<tauri::Wry>,
) -> tauri::Result<()> {
    let items = menu.items()?;
    let position = items.iter().position(|item| {
        item.as_submenu()
            .and_then(|submenu| submenu.text().ok())
            .is_some_and(|text| text == title)
    });
    match position {
        Some(index) => {
            menu.remove_at(index)?;
            menu.insert(replacement, index)?;
        }
        None => menu.append(replacement)?,
    }
    Ok(())
}

/// Help › Drifty Guide and Community open in the browser.
fn help_link_url(id: &str) -> Option<&'static str> {
    match id {
        app_menu_id::HELP_GUIDE => Some(DRIFTY_GUIDE_URL),
        app_menu_id::HELP_COMMUNITY => Some(DRIFTY_COMMUNITY_URL),
        _ => None,
    }
}

/// Help keeps macOS's search field (it comes with any submenu titled Help)
/// and adds the manual, feedback and the community.
fn build_help_submenu(
    app: &AppHandle,
    language: TrayLanguage,
) -> tauri::Result<(Submenu<tauri::Wry>, Vec<LocalizedItem>)> {
    let guide = MenuItem::with_id(
        app,
        app_menu_id::HELP_GUIDE,
        language.pick("Drifty Guide", "Drifty 사용 설명서", "Guía de Drifty"),
        true,
        None::<&str>,
    )?;
    let feedback = MenuItem::with_id(
        app,
        app_menu_id::HELP_SEND_FEEDBACK,
        language.pick("Send Feedback…", "피드백 보내기…", "Enviar comentarios…"),
        true,
        None::<&str>,
    )?;
    let community = MenuItem::with_id(
        app,
        app_menu_id::HELP_COMMUNITY,
        language.pick("Community", "커뮤니티", "Comunidad"),
        true,
        None::<&str>,
    )?;
    let separator = PredefinedMenuItem::separator(app)?;
    let submenu = Submenu::with_id_and_items(
        app,
        app_menu_id::HELP_SUBMENU,
        "Help",
        true,
        &[&guide, &separator, &feedback, &community],
    )?;
    let localized = vec![
        LocalizedItem {
            item: MenuItemKind::MenuItem(guide),
            english: "Drifty Guide",
            korean: "Drifty 사용 설명서",
            spanish: "Guía de Drifty",
        },
        LocalizedItem {
            item: MenuItemKind::MenuItem(feedback),
            english: "Send Feedback…",
            korean: "피드백 보내기…",
            spanish: "Enviar comentarios…",
        },
        LocalizedItem {
            item: MenuItemKind::MenuItem(community),
            english: "Community",
            korean: "커뮤니티",
            spanish: "Comunidad",
        },
    ];
    Ok((submenu, localized))
}

#[cfg(test)]
mod help_menu_tests {
    use super::*;

    #[test]
    fn help_links_open_the_guide_and_the_community_only() {
        assert_eq!(
            help_link_url(app_menu_id::HELP_GUIDE),
            Some(DRIFTY_GUIDE_URL)
        );
        assert_eq!(
            help_link_url(app_menu_id::HELP_COMMUNITY),
            Some(DRIFTY_COMMUNITY_URL)
        );
        assert_eq!(help_link_url(app_menu_id::HELP_SEND_FEEDBACK), None);
        assert_eq!(help_link_url(app_menu_id::SETTINGS), None);
    }
}

fn build_view_submenu(
    app: &AppHandle,
    language: TrayLanguage,
) -> tauri::Result<(Submenu<tauri::Wry>, Vec<LocalizedItem>)> {
    let back = MenuItem::with_id(
        app,
        app_menu_id::NAVIGATE_BACK,
        language.pick("Back", "뒤로", "Atrás"),
        false,
        Some("CmdOrCtrl+["),
    )?;
    let forward = MenuItem::with_id(
        app,
        app_menu_id::NAVIGATE_FORWARD,
        language.pick("Forward", "앞으로", "Adelante"),
        false,
        Some("CmdOrCtrl+]"),
    )?;
    let separator = PredefinedMenuItem::separator(app)?;
    let fullscreen = PredefinedMenuItem::fullscreen(
        app,
        Some(language.pick(
            "Toggle Full Screen",
            "전체 화면 전환",
            "Alternar pantalla completa",
        )),
    )?;
    // The title stays "View" like the File, Edit and Window titles beside it;
    // every item inside follows the app language so one menu never mixes two.
    let submenu = Submenu::with_id_and_items(
        app,
        app_menu_id::VIEW_SUBMENU,
        "View",
        true,
        &[&back, &forward, &separator, &fullscreen],
    )?;
    let localized = vec![
        LocalizedItem {
            item: MenuItemKind::MenuItem(back),
            english: "Back",
            korean: "뒤로",
            spanish: "Atrás",
        },
        LocalizedItem {
            item: MenuItemKind::MenuItem(forward),
            english: "Forward",
            korean: "앞으로",
            spanish: "Adelante",
        },
        LocalizedItem {
            item: MenuItemKind::Predefined(fullscreen),
            english: "Toggle Full Screen",
            korean: "전체 화면 전환",
            spanish: "Alternar pantalla completa",
        },
    ];
    Ok((submenu, localized))
}

fn find_check_menu_item<R: Runtime>(
    items: Vec<MenuItemKind<R>>,
    id: &str,
) -> tauri::Result<Option<CheckMenuItem<R>>> {
    for item in items {
        if item.id() == id {
            return Ok(item.as_check_menuitem().cloned());
        }

        if let Some(submenu) = item.as_submenu() {
            if let Some(found) = find_check_menu_item(submenu.items()?, id)? {
                return Ok(Some(found));
            }
        }
    }

    Ok(None)
}

fn build_app_submenu(
    app: &AppHandle,
    language: TrayLanguage,
) -> tauri::Result<(Submenu<tauri::Wry>, Vec<LocalizedItem>)> {
    // Use AppKit's bundle-backed About panel.
    let about = PredefinedMenuItem::about(app, Some(language.pick("About Drifty", "Drifty에 관하여", "Acerca de Drifty")), None)?;
    let whats_new = MenuItem::with_id(
        app,
        app_menu_id::WHATS_NEW,
        language.pick("What’s New…", "새로운 기능…", "Novedades…"),
        true,
        None::<&str>,
    )?;
    let check_updates = MenuItem::with_id(
        app,
        app_menu_id::CHECK_FOR_UPDATES,
        language.pick("Check for Updates...", "업데이트 확인…", "Buscar actualizaciones…"),
        true,
        None::<&str>,
    )?;
    let settings = MenuItem::with_id(
        app,
        app_menu_id::SETTINGS,
        language.pick("Settings...", "설정…", "Configuración…"),
        true,
        Some("CmdOrCtrl+,"),
    )?;
    let dev_mode = CheckMenuItem::with_id(
        app,
        app_menu_id::DEV_MODE,
        "Dev Mode",
        true,
        false,
        None::<&str>,
    )?;
    let latest_build = MenuItem::with_id(
        app,
        app_menu_id::CHECK_LATEST_BUILD,
        "Check Latest Build...",
        true,
        None::<&str>,
    )?;
    let build_info = MenuItem::with_id(
        app,
        app_menu_id::BUILD_INFO,
        format!("Build: {}", build_short_commit()),
        false,
        None::<&str>,
    )?;
    let developer_separator = PredefinedMenuItem::separator(app)?;
    let developer = Submenu::with_id_and_items(
        app,
        app_menu_id::DEVELOPER_SUBMENU,
        "Developer",
        true,
        &[&dev_mode, &latest_build, &developer_separator, &build_info],
    )?;
    let app_primary_separator = PredefinedMenuItem::separator(app)?;
    let app_services_separator = PredefinedMenuItem::separator(app)?;
    let app_hide_separator = PredefinedMenuItem::separator(app)?;
    let app_quit_separator = PredefinedMenuItem::separator(app)?;
    let services = PredefinedMenuItem::services(app, Some(language.pick("Services", "서비스", "Servicios")))?;
    let hide = PredefinedMenuItem::hide(app, Some(language.pick("Hide Drifty", "Drifty 가리기", "Ocultar Drifty")))?;
    let hide_others = PredefinedMenuItem::hide_others(app, Some(language.pick("Hide Others", "기타 가리기", "Ocultar las demás")))?;
    let show_all = PredefinedMenuItem::show_all(app, Some(language.pick("Show All", "모두 보기", "Mostrar todo")))?;
    let quit = MenuItem::with_id(
        app,
        app_menu_id::QUIT,
        language.pick("Quit Drifty", "Drifty 종료", "Salir de Drifty"),
        true,
        Some("CmdOrCtrl+Q"),
    )?;

    let submenu = Submenu::with_id_and_items(
        app,
        app_menu_id::ROOT,
        "Drifty",
        true,
        &[
            &about,
            &whats_new,
            &app_primary_separator,
            &check_updates,
            &settings,
            &developer,
            &app_services_separator,
            &services,
            &app_hide_separator,
            &hide,
            &hide_others,
            &show_all,
            &app_quit_separator,
            &quit,
        ],
    )?;
    let localized = vec![
        LocalizedItem {
            item: MenuItemKind::Predefined(about),
            english: "About Drifty",
            korean: "Drifty에 관하여",
            spanish: "Acerca de Drifty",
        },
        LocalizedItem {
            item: MenuItemKind::MenuItem(whats_new),
            english: "What’s New…",
            korean: "새로운 기능…",
            spanish: "Novedades…",
        },
        LocalizedItem {
            item: MenuItemKind::MenuItem(check_updates),
            english: "Check for Updates...",
            korean: "업데이트 확인…",
            spanish: "Buscar actualizaciones…",
        },
        LocalizedItem {
            item: MenuItemKind::MenuItem(settings),
            english: "Settings...",
            korean: "설정…",
            spanish: "Configuración…",
        },
        LocalizedItem {
            item: MenuItemKind::Predefined(services),
            english: "Services",
            korean: "서비스",
            spanish: "Servicios",
        },
        LocalizedItem {
            item: MenuItemKind::Predefined(hide),
            english: "Hide Drifty",
            korean: "Drifty 가리기",
            spanish: "Ocultar Drifty",
        },
        LocalizedItem {
            item: MenuItemKind::Predefined(hide_others),
            english: "Hide Others",
            korean: "기타 가리기",
            spanish: "Ocultar las demás",
        },
        LocalizedItem {
            item: MenuItemKind::Predefined(show_all),
            english: "Show All",
            korean: "모두 보기",
            spanish: "Mostrar todo",
        },
        LocalizedItem {
            item: MenuItemKind::MenuItem(quit),
            english: "Quit Drifty",
            korean: "Drifty 종료",
            spanish: "Salir de Drifty",
        },
    ];
    Ok((submenu, localized))
}

fn build_short_commit() -> String {
    let commit = match option_env!("DRIFTY_BUILD_COMMIT") {
        Some(value) => value.trim(),
        None => "unknown",
    };
    if commit.is_empty() || commit == "unknown" {
        return "unknown".to_string();
    }
    commit.chars().take(12).collect()
}
