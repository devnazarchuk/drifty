//! Wayland layer-shell presentation for the watcher and companion surfaces.
//!
//! Like the pet, these are built hidden and shown later at computed
//! positions. On Hyprland an ordinary window would tile into the workspace;
//! as a layer surface it floats at its authored margins instead. Positions
//! are tracked here because layer surfaces do not report xdg geometry
//! through `outer_position`. When layer-shell is unavailable the windows
//! stay ordinary and every helper falls back to the platform calls.

use std::collections::HashSet;
use std::sync::Mutex;
use std::time::Duration;

use gtk::prelude::*;
use gtk_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};
use tauri::{LogicalPosition, WebviewWindow};

static CONFIGURED: std::sync::LazyLock<Mutex<HashSet<String>>> =
    std::sync::LazyLock::new(|| Mutex::new(HashSet::new()));
static AUTHORED_POSITIONS: std::sync::LazyLock<
    Mutex<std::collections::HashMap<String, (f64, f64)>>,
> = std::sync::LazyLock::new(|| Mutex::new(std::collections::HashMap::new()));
const MAIN_THREAD_TIMEOUT: Duration = Duration::from_secs(2);

/// Turn a built-but-hidden auxiliary window into a top layer surface.
/// Must run before the window is shown.
pub(super) fn configure(window: &WebviewWindow, namespace: &str) -> tauri::Result<()> {
    if !gtk_layer_shell::is_supported() {
        eprintln!("[aux-layer-shell] unavailable; keeping the ordinary window");
        return Ok(());
    }
    let gtk_window = window.gtk_window()?;
    gtk_window.init_layer_shell();
    gtk_window.set_namespace(namespace);
    gtk_window.set_layer(Layer::Top);
    gtk_window.set_anchor(Edge::Top, true);
    gtk_window.set_anchor(Edge::Left, true);
    gtk_window.set_exclusive_zone(0);
    gtk_window.set_keyboard_mode(KeyboardMode::None);
    // The app menubar attaches at creation; keep it attached but invisible,
    // exactly like the pet window (see pet_layer_shell).
    super::pet_layer_shell::make_menubar_transparent(gtk_window.upcast_ref::<gtk::Widget>());
    if let Ok(mut configured) = CONFIGURED.lock() {
        configured.insert(window.label().to_string());
    }
    Ok(())
}

pub(super) fn is_configured(label: &str) -> bool {
    CONFIGURED
        .lock()
        .map(|configured| configured.contains(label))
        .unwrap_or(false)
}

pub(super) fn authored_position(window: &WebviewWindow) -> Option<LogicalPosition<f64>> {
    let positions = AUTHORED_POSITIONS.lock().ok()?;
    positions
        .get(window.label())
        .map(|(x, y)| LogicalPosition::new(*x, *y))
}

/// Move the layer surface to a logical global position (margins are surface
/// pixels). Applies on the GTK main thread.
pub(super) fn set_position(
    window: &WebviewWindow,
    position: LogicalPosition<f64>,
) -> Result<(), String> {
    let scale = window.scale_factor().map_err(|error| error.to_string())?;
    let apply = move |window: &WebviewWindow| -> Result<(), String> {
        let gtk_window = window.gtk_window().map_err(|error| error.to_string())?;
        gtk_window.set_layer_shell_margin(Edge::Left, (position.x * scale).round() as i32);
        gtk_window.set_layer_shell_margin(Edge::Top, (position.y * scale).round() as i32);
        if let Ok(mut positions) = AUTHORED_POSITIONS.lock() {
            positions.insert(
                window.label().to_string(),
                (position.x, position.y),
            );
        }
        Ok(())
    };
    if super::pet_layer_shell::is_native_thread() {
        return apply(window);
    }
    let window_for_main = window.clone();
    let (sender, receiver) = std::sync::mpsc::sync_channel(1);
    window
        .run_on_main_thread(crate::panic_guard::contained("aux_layer_shell::set_position", move || {
            let _ = sender.send(apply(&window_for_main));
        }))
        .map_err(|error| error.to_string())?;
    receiver
        .recv_timeout(MAIN_THREAD_TIMEOUT)
        .map_err(|_| "auxiliary layer position update timed out".to_string())?
}

#[cfg(test)]
mod tests {
    use super::is_configured;

    #[test]
    fn unconfigured_windows_are_not_layer_managed() {
        assert!(!is_configured("watcher-peek"));
        assert!(!is_configured("companion-pill"));
    }
}
