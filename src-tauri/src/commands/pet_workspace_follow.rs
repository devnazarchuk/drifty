//! Workspace-switch follow for the Linux pet.
//!
//! Hyprland layer surfaces render on every workspace, so the cat would
//! otherwise sit frozen on screen while the user flips between workspaces.
//! This mirrors what the product does on other platforms: when the active
//! workspace changes, the pet hides and re-enters from the same side of the
//! screen the switch came from, about a second later — as if it walked
//! along and caught up.

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Duration;

use tauri::{AppHandle, Manager};

use super::pet_mode::{
    PET_MODE_WINDOW_LABEL, animate_pet_window_toward, calculate_pet_home_position_with_nudge,
    pet_size, resolve_pet_home_monitor, set_pet_scene_position, PET_MODE_WALK_MAX_SECONDS,
    PET_MODE_WALK_SPEED,
};
use super::pet_panel::show_pet_panel_at_position;

/// Re-enter this long after the switch: enough time to read as the cat
/// walking in behind the user, short enough to feel attached to the switch.
const REENTER_DELAY: Duration = Duration::from_millis(1000);
const POLL_INTERVAL: Duration = Duration::from_millis(400);

static LAST_WORKSPACE: AtomicU64 = AtomicU64::new(u64::MAX);
static MONITOR_INSTALLED: AtomicBool = AtomicBool::new(false);

#[derive(serde::Deserialize)]
struct ActiveWorkspace {
    #[serde(default)]
    id: u64,
}

fn hyprctl_json(args: &[&str]) -> Option<serde_json::Value> {
    let output = crate::bounded_process::output(
        std::process::Command::new("hyprctl").args(args),
        Duration::from_secs(2),
    )
    .ok()?;
    if !output.status.success() {
        return None;
    }
    serde_json::from_slice(&output.stdout).ok()
}

fn focused_workspace_id() -> Option<u64> {
    if let Some(value) = hyprctl_json(&["-j", "activeworkspace"]) {
        if let Ok(workspace) = serde_json::from_value::<ActiveWorkspace>(value) {
            if workspace.id > 0 {
                return Some(workspace.id);
            }
        }
    }
    let value = hyprctl_json(&["-j", "monitors"])?;
    let monitors = value.as_array()?;
    for monitor in monitors {
        if monitor.get("focused").and_then(|v| v.as_bool()).unwrap_or(false) {
            if let Some(id) = monitor
                .get("activeWorkspace")
                .and_then(|ws| ws.get("id"))
                .and_then(|id| id.as_u64())
            {
                return Some(id);
            }
        }
    }
    None
}

/// Which screen edge a workspace switch came from, from the workspace ids.
/// A higher id means the user moved right/down in the default layout, so the
/// pet enters from the right edge; lower ids enter from the left.
fn switch_side(previous: u64, current: u64) -> &'static str {
    if current >= previous { "right" } else { "left" }
}

/// Position the pet just off the chosen edge, ready to walk in.
fn offscreen_entry_position(
    side: &str,
    work_position: (f64, f64),
    work_width: f64,
    pet_width: f64,
    home_y: f64,
) -> (f64, f64) {
    match side {
        "right" => (work_position.0 + work_width + pet_width, home_y),
        _ => (work_position.0 - pet_width, home_y),
    }
}

pub(super) fn install(app: &AppHandle) {
    if MONITOR_INSTALLED
        .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
        .is_err()
    {
        return;
    }
    // Only Hyprland reports workspace ids this way.
    if std::env::var("HYPRLAND_INSTANCE_SIGNATURE").is_err() {
        return;
    }
    let app = app.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(POLL_INTERVAL);
        let Some(window) = app.get_webview_window(PET_MODE_WINDOW_LABEL) else {
            continue;
        };
        let Some(current) = focused_workspace_id() else {
            continue;
        };
        let previous = LAST_WORKSPACE.swap(current, Ordering::AcqRel);
        if previous == u64::MAX || previous == current {
            continue;
        }
        if !window.is_visible().unwrap_or(false) {
            continue;
        }
        // Never yank the pet away mid-drag; the next poll will handle a real
        // workspace change after the gesture ends.
        if crate::commands::pet_mode::pet_drag_is_active() {
            continue;
        }
        // Hide immediately: the user has left the old view, so the cat
        // should not sit mid-screen on the new one.
        let _ = window.hide();
        let side = switch_side(previous, current);
        let app_for_reentry = app.clone();
        let window_for_reentry = window.clone();
        let switch_generation = LAST_WORKSPACE.load(Ordering::Acquire);
        std::thread::spawn(move || {
            std::thread::sleep(REENTER_DELAY);
            if LAST_WORKSPACE.load(Ordering::Acquire) != switch_generation {
                return;
            }
            if window_for_reentry.is_visible().unwrap_or(false) {
                return;
            }
            let Some(monitor) = resolve_pet_home_monitor(&app_for_reentry) else {
                return;
            };
            let scale = monitor.scale_factor();
            let work = monitor.work_area();
            let work_position = work.position.to_logical::<f64>(scale);
            let work_size = work.size.to_logical::<f64>(scale);
            let (pet_width, pet_height) = pet_size();
            let home_y = work_position.y + work_size.height - pet_height - 40.0;
            let (x, y) = offscreen_entry_position(
                side,
                (work_position.x, work_position.y),
                work_size.width,
                pet_width,
                home_y,
            );
            let entry = tauri::LogicalPosition::new(x, y);
            if set_pet_scene_position(&window_for_reentry, entry).is_ok()
                && show_pet_panel_at_position(&app_for_reentry, &window_for_reentry, entry).is_ok()
            {
                // Walk in from the edge to the home seat, like an outing
                // return, instead of teleporting to rest.
                let home = calculate_pet_home_position_with_nudge(Some(&app_for_reentry), &monitor);
                let _ = animate_pet_window_toward(
                    &window_for_reentry,
                    home,
                    PET_MODE_WALK_SPEED,
                    PET_MODE_WALK_MAX_SECONDS,
                    "walk",
                );
            }
        });
    });
}

#[cfg(test)]
mod tests {
    use super::{offscreen_entry_position, switch_side};

    #[test]
    fn higher_workspaces_enter_from_the_right() {
        assert_eq!(switch_side(1, 2), "right");
        assert_eq!(switch_side(3, 2), "left");
    }

    #[test]
    fn entry_positions_start_off_the_chosen_edge() {
        let right = offscreen_entry_position("right", (0.0, 40.0), 1920.0, 227.0, 900.0);
        assert!(right.0 >= 1920.0);
        let left = offscreen_entry_position("left", (0.0, 40.0), 1920.0, 227.0, 900.0);
        assert!(left.0 <= -227.0);
        assert_eq!(left.1, 900.0);
    }
}
