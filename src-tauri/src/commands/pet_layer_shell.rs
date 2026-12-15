use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::thread::ThreadId;
use std::time::{Duration, Instant};

use gtk::prelude::*;
use gtk_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};
use tauri::{LogicalPosition, WebviewWindow};

static ACTIVE: AtomicBool = AtomicBool::new(false);
static SCENE_POSITION: Mutex<Option<(f64, f64)>> = Mutex::new(None);
static NATIVE_THREAD: OnceLock<ThreadId> = OnceLock::new();
static CURRENT_MONITOR_KEY: Mutex<Option<String>> = Mutex::new(None);
static SURFACE_ON_OVERLAY: AtomicBool = AtomicBool::new(false);
static LAST_FULLSCREEN_CHECK: Mutex<Option<Instant>> = Mutex::new(None);
const FULLSCREEN_CHECK_INTERVAL: Duration = Duration::from_secs(2);

/// Remember the GTK main thread while the pet window is being configured.
pub(super) fn remember_native_thread() {
    let _ = NATIVE_THREAD.set(std::thread::current().id());
}

/// Whether GTK calls are safe on the current thread. Until the pet window is
/// configured there is no recorded thread, so the setup path remains valid.
pub(super) fn is_native_thread() -> bool {
    NATIVE_THREAD
        .get()
        .map_or(true, |thread| *thread == std::thread::current().id())
}

/// Whether the pet window is currently presented as a Wayland layer surface.
pub(super) fn is_active() -> bool {
    ACTIVE.load(Ordering::Relaxed)
}

/// Read the last authored pet position. Wayland does not report layer-shell
/// geometry through `outer_position`, so the authored value is authoritative
/// once the layer surface is live.
pub(super) fn scene_position() -> Option<LogicalPosition<f64>> {
    SCENE_POSITION
        .lock()
        .ok()
        .and_then(|position| position.map(|(x, y)| LogicalPosition::new(x, y)))
}

/// Turn the already-built but still hidden pet WebView into a non-activating
/// Wayland layer surface. This must run before GTK realizes the window.
pub(super) fn configure_pet_window(window: &WebviewWindow) -> tauri::Result<()> {
    remember_native_thread();
    let gtk_window = window.gtk_window()?;
    make_menubar_transparent(gtk_window.upcast_ref());

    if !gtk_layer_shell::is_supported() {
        eprintln!("[pet-layer-shell] unavailable; keeping the ordinary window");
        return Ok(());
    }

    // Read the pre-layer position before publishing the authored one.
    let initial = super::pet_mode::current_pet_logical_position(window).ok();
    gtk_window.init_layer_shell();
    gtk_window.set_namespace("drifty-pet");
    gtk_window.set_layer(Layer::Top);
    gtk_window.set_anchor(Edge::Top, true);
    gtk_window.set_anchor(Edge::Left, true);
    gtk_window.set_exclusive_zone(0);
    gtk_window.set_keyboard_mode(KeyboardMode::None);

    if let Some(position) = initial {
        if let Ok(mut current) = SCENE_POSITION.lock() {
            *current = Some((position.x, position.y));
        }
    }
    ACTIVE.store(true, Ordering::Relaxed);
    Ok(())
}

/// The app-wide menu is attached to this window at creation and must stay
/// attached: removing or hiding it here leaves the layer surface unmapped on
/// Hyprland, and showing the window show_all()s children back to visible.
/// Opacity keeps the widget allocated exactly as created but renders nothing.
pub(super) fn make_menubar_transparent(widget: &gtk::Widget) {
    if let Some(menu_bar) = widget.downcast_ref::<gtk::MenuBar>() {
        menu_bar.set_opacity(0.0);
        return;
    }
    if let Some(container) = widget.downcast_ref::<gtk::Container>() {
        for child in container.children() {
            make_menubar_transparent(&child);
        }
    }
}

/// Move the layer surface. Margins are surface-local pixels, so the logical
/// window position is scaled before it is applied. The scene position is kept
/// separately because it is what the pet's animation code reasons about.
fn margin_for_position(position: LogicalPosition<f64>, scale: f64) -> (i32, i32) {
    (
        (position.x * scale).round() as i32,
        (position.y * scale).round() as i32,
    )
}

/// Keep the surface on the output that owns the authored scene point.
/// No-op off the GTK thread or when the output has not changed.
fn sync_surface_monitor(
    window: &WebviewWindow,
    window_position: LogicalPosition<f64>,
    scale: f64,
) {
    if !is_native_thread() {
        return;
    }
    let Ok(gtk_window) = window.gtk_window() else {
        return;
    };
    let Some(display) = gtk::gdk::Display::default() else {
        return;
    };
    let point_x = (window_position.x * scale).round() as i32;
    let point_y = (window_position.y * scale).round() as i32;
    let Some(monitor) = display.monitor_at_point(point_x, point_y) else {
        return;
    };
    let geometry = monitor.geometry();
    let key = format!(
        "{}:{}:{}x{}",
        geometry.x(),
        geometry.y(),
        geometry.width(),
        geometry.height()
    );
    {
        let Ok(mut current) = CURRENT_MONITOR_KEY.lock() else {
            return;
        };
        if current.as_deref() == Some(key.as_str()) {
            return;
        }
        *current = Some(key);
    }
    gtk_window.set_monitor(&monitor);
}

/// Raise the surface to the overlay layer while a fullscreen window is
/// frontmost, and drop back to top otherwise. Hyprland draws fullscreen
/// xdg surfaces above the top layer, so a resident pet must switch layers
/// to stay visible over video and games. Checked at most every
/// `FULLSCREEN_CHECK_INTERVAL` from the hit-region refresh path.
pub(super) fn sync_surface_layer(window: &WebviewWindow) {
    {
        let Ok(mut last) = LAST_FULLSCREEN_CHECK.lock() else {
            return;
        };
        if last.is_some_and(|at| at.elapsed() < FULLSCREEN_CHECK_INTERVAL) {
            return;
        }
        *last = Some(Instant::now());
    }
    let Some(fullscreen) = crate::commands::extreme_nudge::linux_active_window_is_fullscreen()
    else {
        return;
    };
    if SURFACE_ON_OVERLAY.load(Ordering::Relaxed) == fullscreen {
        return;
    }
    let window_for_main = window.clone();
    let _ = window.run_on_main_thread(crate::panic_guard::contained(
        "pet_layer_shell::sync_surface_layer",
        move || {
            if let Ok(gtk_window) = window_for_main.gtk_window() {
                gtk_window.set_layer(if fullscreen { Layer::Overlay } else { Layer::Top });
                SURFACE_ON_OVERLAY.store(fullscreen, Ordering::Relaxed);
            }
        },
    ));
}

pub(super) fn set_scene_position(
    window: &WebviewWindow,
    scene: LogicalPosition<f64>,
    window_position: LogicalPosition<f64>,
) -> Result<(), String> {
    let scale = window.scale_factor().map_err(|error| error.to_string())?;
    sync_surface_monitor(window, window_position, scale);
    let (x, y) = margin_for_position(window_position, scale);
    let gtk_window = window.gtk_window().map_err(|error| error.to_string())?;
    gtk_window.set_layer_shell_margin(Edge::Left, x);
    gtk_window.set_layer_shell_margin(Edge::Top, y);
    if let Ok(mut current) = SCENE_POSITION.lock() {
        *current = Some((scene.x, scene.y));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::margin_for_position;
    use tauri::LogicalPosition;

    #[test]
    fn layer_shell_margins_are_surface_pixels() {
        assert_eq!(
            margin_for_position(LogicalPosition::new(10.4, 22.6), 2.0),
            (21, 45)
        );
        assert_eq!(
            margin_for_position(LogicalPosition::new(-3.0, 7.0), 1.0),
            (-3, 7)
        );
    }
}
