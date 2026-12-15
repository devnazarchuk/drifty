#[path = "watcher/moment_lifecycle.rs"]
mod moment_lifecycle;
use moment_lifecycle::{payload_expired, payload_key, MomentLifecycle};
static MOMENT_LIFECYCLE: std::sync::Mutex<MomentLifecycle> =
    std::sync::Mutex::new(MomentLifecycle::new());

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct CompanionClearPayload {
    moment_key: Option<String>,
}

pub(super) fn current_moment_allows_action(key: Option<&str>) -> bool {
    MOMENT_LIFECYCLE
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .allows_action(key)
}

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{
    sync::atomic::{AtomicU64, AtomicU8, Ordering},
    time::Duration,
};
use tauri::{
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, Monitor, PhysicalPosition as Point,
    PhysicalSize as Size, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
};

#[cfg(not(target_os = "macos"))]
use super::companion_panel::move_companion_panel_by;
#[cfg(target_os = "macos")]
use super::companion_panel::perform_companion_panel_drag;
use super::companion_panel::{
    configure_companion_panel, reset_companion_panel_vertical_center, resize_companion_panel,
    hide_companion_panel, resolve_companion_horizontal_anchor, show_companion_panel, CompanionFrame,
    CompanionHorizontalAnchor, CompanionVerticalAnchor,
};
use super::companion_panel::emit_companion_panel_transition;
use super::watcher_extreme_nudge::{
    calculate_extreme_nudge_toast_window_position, extreme_nudge_toast_window_dimensions,
    is_extreme_nudge_toast_payload,
};
#[cfg(target_os = "windows")]
use super::windows_overlay::{
    configure_windows_overlay, show_windows_overlay, WindowsOverlayInputMode,
};
use super::windows_overlay::{hide_windows_overlay, set_windows_overlay_click_through};

pub const WATCHER_PEEK_WINDOW_LABEL: &str = "watcher-peek";
pub const COMPANION_PILL_WINDOW_LABEL: &str = "companion-pill";

const WATCHER_PEEK_WIDTH: f64 = 560.0;
const WATCHER_PEEK_HEIGHT: f64 = 340.0;
pub(super) const WATCHER_PEEK_WORK_AREA_MARGIN: f64 = 32.0;

pub(super) const COMPANION_PILL_COLLAPSED_WIDTH: f64 = 220.0;
const COMPANION_PILL_COLLAPSED_HEIGHT: f64 = 28.9;
/* Kept for protocol compatibility; the UI no longer enters hover peek. */
const COMPANION_PILL_PEEK_WIDTH: f64 = 220.0;
const COMPANION_PILL_PEEK_HEIGHT: f64 = 28.9;
const COMPANION_PILL_MILESTONE_WIDTH: f64 = 348.0;
const COMPANION_PILL_MILESTONE_HEIGHT: f64 = 54.0;
/// Space for the measured milestone figure printed beside the headline. The
/// figure is part of the product treatment rather than a user preference.
const COMPANION_PILL_MILESTONE_STAT_WIDTH: f64 = 62.0;
/// A weekly first place gets an illustrated trophy card instead of the
/// capsule. Must match the `milestoneCard` size in companionPillLayout.ts.
const COMPANION_PILL_TROPHY_CARD_WIDTH: f64 = 300.0;
const COMPANION_PILL_TROPHY_CARD_HEIGHT: f64 = 143.0;
const COMPANION_PILL_MOMENT_WIDTH: f64 = 352.0;
const COMPANION_PILL_MOMENT_HEIGHT: f64 = 130.0;
/// A pomodoro break card: the drift card's width with only a title, a line
/// and one choice, so it is shorter.
const COMPANION_PILL_BREAK_CARD_HEIGHT: f64 = 100.0;
/// The next pomodoro round: the break card's frame without its choice.
const COMPANION_PILL_NOTE_CARD_HEIGHT: f64 = 68.0;
const COMPANION_PILL_REVIEW_WIDTH: f64 = 331.0;
const COMPANION_PILL_REVIEW_HEIGHT: f64 = 480.0;
const COMPANION_PILL_PENDING_REVIEW_HEIGHT: f64 = 300.0;
const COMPANION_PILL_COMPACT_REVIEW_WIDTH: f64 = 310.0;
const COMPANION_PILL_COMPACT_REVIEW_HEIGHT: f64 = 306.0;
const COMPANION_PILL_MINIMAL_REVIEW_WIDTH: f64 = 310.0;
const COMPANION_PILL_MINIMAL_REVIEW_HEIGHT: f64 = 245.0;
pub(super) const COMPANION_PILL_CANVAS_WIDTH: f64 =
    COMPANION_PILL_MILESTONE_WIDTH + COMPANION_PILL_MILESTONE_STAT_WIDTH;
/// Keep the resident pill below the menu bar while letting its visible right
/// edge sit exactly on the display boundary. Horizontal anchoring and vertical
/// menu-bar clearance are intentionally different product decisions.
const COMPANION_PILL_TOP_MARGIN: f64 = 24.0;
/// Breathing room under the menu bar for a card opened from the status item.
/// Paired with `COMPANION_MENU_BAR_GAP_X` so a card pushed against the screen
/// edge keeps a comparable margin on both axes instead of reading as a panel
/// welded to the corner.
const COMPANION_MENU_BAR_GAP_Y: f64 = 8.0;
/// Minimum gap between a menu-bar card and the right edge of the work area.
/// A status item near the edge — or pushed past it on a crowded menu bar —
/// used to clamp the card flush against the boundary, leaving 0px on the
/// right while the top kept its gap.
const COMPANION_MENU_BAR_GAP_X: f64 = 12.0;
/// How far the card's pointer stays clear of its own rounded corners. The
/// pointer is a 12px diamond (`--menu-anchor-x` in `companion-pill.css`) and
/// the widest corner radius is 17px, so half the pointer plus that radius is
/// the point where the tail stops overlapping the curve.
const COMPANION_MENU_BAR_POINTER_INSET: f64 = 23.0;
const COMPANION_MENU_BAR_HIDE_DELAY: Duration = Duration::from_millis(360);
#[cfg(not(target_os = "macos"))]
const COMPANION_PILL_EDGE_ANCHOR_THRESHOLD: f64 = 24.0;
/// How much of the capsule has to stay on screen after a drag.
///
/// The pill has no title bar, so something has to remain grabbable; beyond that
/// it is the user's to place, including flush against an edge. Sized to leave a
/// comfortable target rather than a sliver.
pub(super) const COMPANION_PILL_MIN_REACHABLE_X: f64 = 72.0;
pub(super) const COMPANION_PILL_MIN_REACHABLE_Y: f64 = 24.0;
/// A native window cannot paint outside its own frame, so every companion panel
/// carries a transparent gutter and the capsule floats inside it. Without it the
/// capsule's drop shadow — which needs ~36px below the pill — was sliced off at
/// the window edge and read as a hard grey rectangle around the rounded pill.
///
/// One value serves every state on purpose. Horizontally, the native window
/// keeps the widest capsule canvas and CSS pins each state to its right inset;
/// vertically, only the window height changes. That separation keeps the
/// screen-right gap exact without clipping the shadow or confetti.
///
/// Sized to hold the widest thing drawn outside the capsule, a tier-3 confetti
/// burst (see COMPANION_PILL_CONFETTI_SPREAD in CompanionPillMoment.tsx).
pub(super) const COMPANION_PILL_GUTTER_X: f64 = 88.0;
pub(super) const COMPANION_PILL_GUTTER_Y: f64 = 64.0;
/// Standalone informational moments keep the exact capsule and confetti canvas.
/// The outer window may extend into the screen edge; only the visible capsule
/// is anchored in the work area, matching the resident panel.
const STANDALONE_MILESTONE_WINDOW_WIDTH: f64 =
    COMPANION_PILL_CANVAS_WIDTH + COMPANION_PILL_GUTTER_X * 2.0;
const STANDALONE_MILESTONE_WINDOW_HEIGHT: f64 =
    COMPANION_PILL_MILESTONE_HEIGHT + COMPANION_PILL_GUTTER_Y * 2.0;
const STANDALONE_TROPHY_CARD_WINDOW_HEIGHT: f64 =
    COMPANION_PILL_TROPHY_CARD_HEIGHT + COMPANION_PILL_GUTTER_Y * 2.0;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[repr(u8)]
enum CompanionSurfacePolicy {
    Off = 0,
    Floating = 1,
    MenuBar = 2,
    MomentsOnly = 3,
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CompanionSetStateResult {
    presentation_id: Option<u64>,
    prepared: bool,
    menu_anchor_x: Option<f64>,
    menu_opens_upward: Option<bool>,
}

/// What became of a `watcher_peek_show` payload. The scheduler that produced
/// a Day Review needs to know whether the card reached a surface at all; a
/// bare `Ok(())` for a dropped payload used to read as a successful show.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum WatcherPeekDelivery {
    Delivered,
    DroppedExpired,
    DroppedSurfaceDisabled,
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WatcherPeekShowResult {
    delivery: WatcherPeekDelivery,
}

impl WatcherPeekShowResult {
    fn delivered() -> Self {
        Self {
            delivery: WatcherPeekDelivery::Delivered,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct MenuBarCompanionPlacement {
    window_position: LogicalPosition<f64>,
    /// Horizontal coordinate inside the visible capsule that points back to
    /// the native status item. The webview uses the same value for the speech
    /// tail and transform origin, so placement and motion cannot drift apart.
    anchor_x: f64,
    /// The card opens upward from a status item that sits low on its display,
    /// which is where Windows keeps the notification area on a bottom
    /// taskbar. The speech tail and entry motion then use the bottom edge.
    opens_upward: bool,
}

impl CompanionSurfacePolicy {
    fn from_u8(value: u8) -> Self {
        match value {
            1 => Self::Floating,
            2 => Self::MenuBar,
            3 => Self::MomentsOnly,
            _ => Self::Off,
        }
    }

    fn parse(value: &str) -> Result<Self, String> {
        match value {
            /* Compatibility with older renderers: "off" now means that only
            the resident surface is off. Alert moments must not fall back to
            the watcher window after the full-screen alarm was retired. */
            "off" => Ok(Self::MomentsOnly),
            "floating" => Ok(Self::Floating),
            "menuBar" => Ok(Self::MenuBar),
            "momentsOnly" => Ok(Self::MomentsOnly),
            _ => Err(format!("unknown companion surface policy: {value}")),
        }
    }
}

/* The renderer replaces this during startup. Until then, keep the resident UI
hidden but route any early alert/celebration through the compact Companion
window instead of the legacy watcher fallback. */
static COMPANION_SURFACE_POLICY: AtomicU8 =
    AtomicU8::new(CompanionSurfacePolicy::MomentsOnly as u8);
/// Invalidates a delayed menu-bar hide whenever a newer moment arrives. A
/// dismissal and the next preview can otherwise cross on the main thread: the
/// stale timer sees the old resting state and hides the newly prepared card.
static COMPANION_MENU_BAR_VISIBILITY_GENERATION: AtomicU64 = AtomicU64::new(0);
/// Center is the normal relationship. An edge is pinned only when centering the
/// target card would clip it against that display edge. The chosen relationship
/// is retained for the matching close transition.
static COMPANION_PILL_HORIZONTAL_ANCHOR: AtomicU8 =
    AtomicU8::new(CompanionHorizontalAnchor::Right as u8);
/// Vertical center is preserved unless centering the expanded card would cross
/// the menu bar or display bottom. Retain the choice for the close transition
/// so opening and closing follow the exact same path in reverse.
static COMPANION_PILL_VERTICAL_ANCHOR: AtomicU8 =
    AtomicU8::new(CompanionVerticalAnchor::Center as u8);
/// The pill state the webview last moved into. The native side needs it to know
/// the visible capsule width and its left inset inside the fixed canvas for hit
/// testing, anchoring, and drag bounds.
static COMPANION_PILL_STATE: std::sync::Mutex<String> = std::sync::Mutex::new(String::new());

pub(super) fn companion_pill_state() -> String {
    COMPANION_PILL_STATE
        .lock()
        .map(|state| state.clone())
        .unwrap_or_default()
}

fn set_companion_pill_state(state: &str) {
    if let Ok(mut current) = COMPANION_PILL_STATE.lock() {
        current.clear();
        current.push_str(state);
    }
}

fn companion_pill_horizontal_anchor() -> CompanionHorizontalAnchor {
    CompanionHorizontalAnchor::from_u8(COMPANION_PILL_HORIZONTAL_ANCHOR.load(Ordering::SeqCst))
}

fn set_companion_pill_horizontal_anchor(anchor: CompanionHorizontalAnchor) {
    COMPANION_PILL_HORIZONTAL_ANCHOR.store(anchor as u8, Ordering::SeqCst);
}

fn companion_pill_vertical_anchor() -> CompanionVerticalAnchor {
    CompanionVerticalAnchor::from_u8(COMPANION_PILL_VERTICAL_ANCHOR.load(Ordering::SeqCst))
}

fn set_companion_pill_vertical_anchor(anchor: CompanionVerticalAnchor) {
    COMPANION_PILL_VERTICAL_ANCHOR.store(anchor as u8, Ordering::SeqCst);
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WatcherPeekResponsePayload {
    pub response: String,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EndOfDayReviewActionPayload {
    pub action: String,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CompanionVisibilityActionPayload {
    pub action: String,
}

/// Current window position in physical coordinates, authored on Linux
/// layer surfaces.
fn window_outer_position_physical(
    window: &tauri::WebviewWindow,
) -> Result<tauri::PhysicalPosition<i32>, String> {
    #[cfg(target_os = "linux")]
    if super::aux_layer_shell::is_configured(window.label()) {
        if let Some(position) = super::aux_layer_shell::authored_position(window) {
            let scale = window.scale_factor().unwrap_or(1.0);
            return Ok(position.to_physical::<i32>(scale));
        }
    }
    window.outer_position().map_err(|error| error.to_string())
}

/// Current window position in logical coordinates. Layer surfaces do not
/// report xdg geometry, so Linux reads the authored position instead.
fn window_outer_position_logical(
    window: &tauri::WebviewWindow,
    scale: f64,
) -> Result<tauri::LogicalPosition<f64>, String> {
    #[cfg(target_os = "linux")]
    if super::aux_layer_shell::is_configured(window.label()) {
        if let Some(position) = super::aux_layer_shell::authored_position(window) {
            return Ok(position);
        }
    }
    window
        .outer_position()
        .map(|position| position.to_logical::<f64>(scale))
        .map_err(|error| error.to_string())
}

/// Move a watcher/companion window, through layer margins when the surface
/// is layer-managed on Linux.
fn set_window_position(
    window: &tauri::WebviewWindow,
    position: tauri::LogicalPosition<f64>,
) -> Result<(), String> {
    #[cfg(target_os = "linux")]
    if super::aux_layer_shell::is_configured(window.label()) {
        return super::aux_layer_shell::set_position(window, position);
    }
    window.set_position(position).map_err(|error| error.to_string())
}

pub fn setup_watcher_window(app: &tauri::App) -> tauri::Result<()> {
    let window = WebviewWindowBuilder::new(
        app,
        WATCHER_PEEK_WINDOW_LABEL,
        WebviewUrl::App("auxiliary.html?driftySurface=watcher".into()),
    )
    .title("")
    .inner_size(WATCHER_PEEK_WIDTH, WATCHER_PEEK_HEIGHT)
    .min_inner_size(WATCHER_PEEK_WIDTH, WATCHER_PEEK_HEIGHT)
    .max_inner_size(WATCHER_PEEK_WIDTH, WATCHER_PEEK_HEIGHT)
    .decorations(false)
    .shadow(false)
    .resizable(false)
    .maximizable(false)
    .minimizable(false)
    .focused(false)
    .focusable(false)
    .skip_taskbar(true)
    .always_on_top(true)
    .visible_on_all_workspaces(true)
    .transparent(true)
    .visible(false)
    .build()?;

    #[cfg(target_os = "windows")]
    configure_windows_overlay(&window, WindowsOverlayInputMode::Passive)?;
    #[cfg(target_os = "linux")]
    super::aux_layer_shell::configure(&window, "drifty-watcher")?;
    #[cfg(not(target_os = "windows"))]
    window.set_ignore_cursor_events(true)?;
    Ok(())
}

pub fn setup_companion_pill_window(app: &tauri::App) -> tauri::Result<()> {
    let window = WebviewWindowBuilder::new(
        app,
        COMPANION_PILL_WINDOW_LABEL,
        WebviewUrl::App("auxiliary.html?driftySurface=companion".into()),
    )
    .title("")
    .inner_size(COMPANION_PILL_CANVAS_WIDTH, COMPANION_PILL_COLLAPSED_HEIGHT)
    .decorations(false)
    .shadow(false)
    .resizable(false)
    .maximizable(false)
    .minimizable(false)
    .focused(false)
    .focusable(false)
    .skip_taskbar(true)
    .always_on_top(true)
    .visible_on_all_workspaces(true)
    .transparent(true)
    // The pill is a resident, non-activating panel that is never the active
    // window. Without this, macOS spends the first press of an inactive window
    // on activation alone and never forwards it to the webview, so grabbing the
    // pill from another app did nothing until a second click.
    .accept_first_mouse(true)
    .visible(false)
    .build()?;

    configure_companion_panel(app.handle(), &window)?;
    let _ = set_windows_overlay_click_through(&window, false);
    Ok(())
}

#[tauri::command]
pub fn watcher_peek_show(app: AppHandle, mut payload: Value) -> Result<WatcherPeekShowResult, String> {
    if payload_expired(&payload, chrono::Utc::now().timestamp_millis()) {
        return Ok(WatcherPeekShowResult {
            delivery: WatcherPeekDelivery::DroppedExpired,
        });
    }
    let companion_enabled = companion_pill_enabled();
    /* Day Review has one product renderer. The public UI's "off" preference
    maps to moments-only, so it still reaches Companion; a truly disabled
    native surface drops the review instead of reviving Summary - Today. */
    if is_end_of_day_review_payload(&payload)
        && !should_route_day_review_to_companion(&payload, companion_enabled)
    {
        return Ok(WatcherPeekShowResult {
            delivery: WatcherPeekDelivery::DroppedSurfaceDisabled,
        });
    }
    if companion_enabled {
        if is_companion_moment_payload(&payload) {
            if let Some(key) = payload_key(&payload) {
                MOMENT_LIFECYCLE
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .receive(&key);
            }
        }
        annotate_companion_presentation(&mut payload, companion_menu_bar_mode());
        let window = app
            .get_webview_window(COMPANION_PILL_WINDOW_LABEL)
            .ok_or_else(|| "companion pill window is not available".to_string())?;
        // The renderer owns admission and queue priority. Deliver content without
        // touching a visible panel; only its accepted set_state may change geometry.
        window
            .emit("watcher-peek-show", payload)
            .map_err(|error| error.to_string())?;
        return Ok(WatcherPeekShowResult::delivered());
    }
    MOMENT_LIFECYCLE
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .receive_legacy(payload_key(&payload));

    let window = app
        .get_webview_window(WATCHER_PEEK_WINDOW_LABEL)
        .ok_or_else(|| "watcher peek window is not available".to_string())?;
    resize_watcher_window(&app, &payload)?;
    position_watcher_window(&app, &payload)?;
    set_windows_overlay_click_through(&window, should_ignore_cursor_events_for_payload(&payload))?;
    window
        .set_always_on_top(true)
        .map_err(|error| error.to_string())?;
    window
        .set_visible_on_all_workspaces(true)
        .map_err(|error| error.to_string())?;
    window
        .emit("watcher-peek-show", payload)
        .map_err(|error| error.to_string())?;
    #[cfg(target_os = "windows")]
    {
        show_windows_overlay(&window)?;
        return Ok(WatcherPeekShowResult::delivered());
    }

    #[cfg(not(target_os = "windows"))]
    {
        window.show().map_err(|error| error.to_string())?;
        Ok(WatcherPeekShowResult::delivered())
    }
}

#[tauri::command]
pub fn watcher_peek_hide(app: AppHandle, moment_key: Option<String>) -> Result<(), String> {
    let matches = MOMENT_LIFECYCLE
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .cancel(moment_key.as_deref());
    // Send targeted cancellation even for queued moments; the renderer filters
    // by identity. Only the owning moment can change native visibility.
    if let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) {
        window
            .emit(
                "watcher-companion-clear",
                CompanionClearPayload {
                    moment_key: moment_key.clone(),
                },
            )
            .map_err(|error| error.to_string())?;
    }
    if !matches {
        return Ok(());
    }
    if companion_pill_enabled() {
        let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
            return Ok(());
        };
        if companion_menu_bar_mode() {
            schedule_menu_bar_companion_hide(app.clone());
            return Ok(());
        }
        refresh_companion_pointer_policy(&app, &window)?;
        return show_companion_panel(&app, &window);
    }

    let Some(window) = app.get_webview_window(WATCHER_PEEK_WINDOW_LABEL) else {
        return Ok(());
    };
    set_windows_overlay_click_through(&window, true)?;
    hide_windows_overlay(&window)
}

#[tauri::command]
pub fn watcher_companion_set_enabled(app: AppHandle, enabled: bool) -> Result<(), String> {
    set_companion_surface_policy(&app, companion_surface_policy_for_enabled(enabled))
}

fn companion_surface_policy_for_enabled(enabled: bool) -> CompanionSurfacePolicy {
    if enabled {
        CompanionSurfacePolicy::Floating
    } else {
        CompanionSurfacePolicy::MomentsOnly
    }
}

#[tauri::command]
pub fn watcher_companion_set_surface_policy(app: AppHandle, policy: String) -> Result<(), String> {
    set_companion_surface_policy(&app, CompanionSurfacePolicy::parse(&policy)?)
}

fn set_companion_surface_policy(
    app: &AppHandle,
    policy: CompanionSurfacePolicy,
) -> Result<(), String> {
    let previous = CompanionSurfacePolicy::from_u8(
        COMPANION_SURFACE_POLICY.swap(policy as u8, Ordering::SeqCst),
    );
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return Ok(());
    };

    if policy != CompanionSurfacePolicy::Off {
        if let Some(watcher_window) = app.get_webview_window(WATCHER_PEEK_WINDOW_LABEL) {
            let _ = hide_windows_overlay(&watcher_window);
        }
    }

    if previous != policy {
        MOMENT_LIFECYCLE
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .cancel(None);
        window
            .emit(
                "watcher-companion-clear",
                CompanionClearPayload { moment_key: None },
            )
            .map_err(|error| error.to_string())?;
    }

    match policy {
        CompanionSurfacePolicy::Floating => {
            if previous != CompanionSurfacePolicy::Floating {
                set_companion_pill_state("collapsed");
                resize_companion_pill_window(&window, "collapsed")?;
                // Place the hidden panel before its first visible frame. Showing it
                // first lets macOS briefly present the Tauri default (screen center),
                // which looks like the resident pill jumps across the desktop.
                position_companion_pill_default(app)?;
            }
            refresh_companion_pointer_policy(app, &window)?;
            // On macOS the companion NSPanel already carries a status-window level
            // and its final collection behavior. Reapplying Tauri's generic window
            // flags here would downgrade the level to a regular floating window and
            // make third-party window managers see it as a Fill/tile candidate.
            #[cfg(not(target_os = "macos"))]
            {
                window
                    .set_always_on_top(true)
                    .map_err(|error| error.to_string())?;
                window
                    .set_visible_on_all_workspaces(true)
                    .map_err(|error| error.to_string())?;
            }
            show_companion_panel(app, &window)?;
            if previous != CompanionSurfacePolicy::Floating {
                // AppKit can still adjust a panel while it is being attached and
                // shown, so keep the delayed correction as a stabilization pass.
                schedule_companion_pill_default_position(app.clone());
            }
            Ok(())
        }
        CompanionSurfacePolicy::MenuBar | CompanionSurfacePolicy::MomentsOnly => {
            if previous != policy {
                set_companion_pill_state("collapsed");
                resize_companion_pill_window(&window, "collapsed")?;
                position_companion_pill_under_menu_bar(app, &window, "collapsed")?;
            }
            set_windows_overlay_click_through(&window, true)?;
            hide_companion_panel(&window)
        }
        CompanionSurfacePolicy::Off => {
            set_windows_overlay_click_through(&window, true)?;
            hide_companion_panel(&window)
        }
    }
}

fn validate_companion_visibility_action(action: &str) -> Result<(), String> {
    match action {
        "hideOneHour" | "turnOff" => Ok(()),
        _ => Err(format!("unknown companion visibility action: {action}")),
    }
}

/// Hide the resident panel immediately, then let the main window persist the
/// user's choice and own the one-hour restore timer. This path deliberately
/// does not reveal the main window: choosing quiet from a context menu should
/// not replace one interruption with a full dashboard.
#[tauri::command]
pub fn watcher_companion_visibility_action(app: AppHandle, action: String) -> Result<(), String> {
    validate_companion_visibility_action(&action)?;
    watcher_peek_hide(app.clone(), None)?;
    watcher_companion_set_enabled(app.clone(), false)?;

    if let Some(main) = app.get_webview_window("main") {
        main.emit(
            "companion-visibility-action",
            CompanionVisibilityActionPayload { action },
        )
        .map_err(|error| error.to_string())?;
    }

    Ok(())
}

#[tauri::command]
pub fn watcher_companion_set_state(
    app: AppHandle,
    state: String,
    animated: Option<bool>,
    moment_key: Option<String>,
    expires_at_ms: Option<i64>,
) -> Result<CompanionSetStateResult, String> {
    if !companion_pill_enabled() {
        return Ok(CompanionSetStateResult {
            presentation_id: None,
            prepared: false,
            menu_anchor_x: None,
            menu_opens_upward: None,
        });
    }
    validate_companion_pill_state(&state)?;
    let Some(presentation_id) = MOMENT_LIFECYCLE
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .set_state(
            is_resting_companion_state(&state),
            moment_key.as_deref(),
            expires_at_ms,
            chrono::Utc::now().timestamp_millis(),
        )
    else {
        return Ok(CompanionSetStateResult {
            prepared: false,
            menu_anchor_x: None,
            menu_opens_upward: None,
            presentation_id: None,
        });
    };
    COMPANION_MENU_BAR_VISIBILITY_GENERATION.fetch_add(1, Ordering::SeqCst);

    /* Capture the layout the panel is leaving before recording the new state,
    so the resize can hold the capsule's chosen anchor across the change. */
    let previous_state = companion_pill_state();
    let previous_layout_state = if previous_state.is_empty() {
        "collapsed"
    } else {
        &previous_state
    };
    if is_resting_companion_state(previous_layout_state) && !is_resting_companion_state(&state) {
        if companion_menu_bar_mode() {
            set_companion_pill_horizontal_anchor(CompanionHorizontalAnchor::Right);
            set_companion_pill_vertical_anchor(CompanionVerticalAnchor::Top);
        } else if let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) {
            if let Ok(horizontal) = resolve_companion_pill_horizontal_anchor(
                &app,
                &window,
                previous_layout_state,
                &state,
            ) {
                set_companion_pill_horizontal_anchor(horizontal);
            }
            if let Ok(vertical) =
                resolve_companion_pill_vertical_anchor(&app, &window, previous_layout_state, &state)
            {
                set_companion_pill_vertical_anchor(vertical);
            }
        }
    }
    set_companion_pill_state(&state);
    if let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) {
        if companion_menu_bar_mode() && is_resting_companion_state(&state) {
            /* The menu-bar indicator is the resident surface. Once the card's
            React exit fade has completed, remove the panel instead of visibly
            shrinking it into a floating resident pill that does not exist in
            this policy. Reset its resting geometry only while hidden. */
            hide_companion_panel(&window)?;
            resize_companion_pill_window(&window, &state)?;
            position_companion_pill_under_menu_bar(&app, &window, &state)?;
            set_windows_overlay_click_through(&window, true)?;
            // No resize animation runs while hidden. Still finish the renderer's
            // closing phase so a later floating pill has its controls restored.
            emit_companion_panel_transition(
                &window,
                &state,
                "completed",
                companion_pill_horizontal_anchor(),
            );
            return Ok(CompanionSetStateResult {
                presentation_id: None,
                prepared: false,
                menu_anchor_x: None,
                menu_opens_upward: None,
            });
        }
        refresh_companion_pointer_policy(&app, &window)?;
        /* A menu-bar card always enters from the status item, including when it
        preempts or follows a differently sized card. Letting AppKit resize the
        visible milestone frame directly into EOD/drift/nudge pins the previous
        card's right edge and produces a short sideways slide. Hide that old
        frame, prepare the new geometry at the shared tray center, then let the
        React/native handshake reveal it from the origin. */
        let prepare_hidden_menu_bar_card =
            should_prepare_direct_menu_bar_card(companion_menu_bar_mode(), &state);
        if prepare_hidden_menu_bar_card {
            if matches!(window.is_visible(), Ok(true)) {
                hide_companion_panel(&window)?;
            }
            /* This path intentionally has no native resize animation. The panel
            is still hidden, so resize and anchor it at the destination before
            React exposes the completed card. */
            resize_companion_pill_window(&window, &state)?;
            let placement = position_companion_pill_under_menu_bar(&app, &window, &state)?;
            return Ok(CompanionSetStateResult {
                presentation_id: Some(presentation_id),
                prepared: true,
                menu_anchor_x: Some(placement.anchor_x),
                menu_opens_upward: Some(placement.opens_upward),
            });
        }
    }
    resize_companion_pill_window_anchored(
        &app,
        &state,
        animated.unwrap_or(true),
        if previous_state.is_empty() {
            "collapsed"
        } else {
            &previous_state
        },
    )?;
    if let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) {
        show_companion_panel(&app, &window)?;
        refresh_companion_pointer_policy(&app, &window)?;
    }
    Ok(CompanionSetStateResult {
        presentation_id: None,
        prepared: false,
        menu_anchor_x: None,
        menu_opens_upward: None,
    })
}

/// Reveal a menu-bar moment that the hidden companion webview has fully
/// prepared. Keeping this separate from `watcher_peek_show` is the presentation
/// handshake: native geometry first, committed React card second, visibility
/// last.
#[tauri::command]
pub fn watcher_companion_present_prepared(
    app: AppHandle,
    presentation_id: Option<u64>,
) -> Result<bool, String> {
    if !MOMENT_LIFECYCLE
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .present(presentation_id, chrono::Utc::now().timestamp_millis())
    {
        return Ok(false);
    }
    if !companion_menu_bar_mode() {
        return Ok(false);
    }
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return Ok(false);
    };
    let state = companion_pill_state();
    if is_resting_companion_state(if state.is_empty() {
        "collapsed"
    } else {
        &state
    }) {
        return Ok(false);
    }
    position_companion_pill_under_menu_bar(&app, &window, &state)?;
    refresh_companion_pointer_policy(&app, &window)?;
    show_companion_panel(&app, &window)?;
    Ok(true)
}

fn refresh_companion_pointer_policy(app: &AppHandle, window: &WebviewWindow) -> Result<(), String> {
    #[cfg(target_os = "windows")]
    {
        // Showing another moment need not change the capsule state or cursor.
        // The renderer's edge-triggered poll therefore may not send another
        // input-policy update. Reconcile with native geometry at this boundary
        // instead of unconditionally making the whole canvas interactive.
        set_windows_overlay_click_through(
            window,
            !companion_cursor_over_capsule(app.clone()),
        )
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = app;
        set_windows_overlay_click_through(window, false)
    }
}

/// Keep the fixed transparent canvas around the capsule from stealing clicks.
///
/// A native window is rectangular, so the padding added around the capsule would
/// otherwise swallow presses aimed at whatever sits behind it.
///
/// This is driven natively rather than from the webview: turning the mouse off
/// also silences the panel's tracking area, so the page would never hear that
/// the cursor came back. The cursor position is checked against the capsule's
/// own rect instead, which stays correct either way.
#[tauri::command]
pub fn watcher_companion_set_click_through(app: AppHandle, ignore: bool) -> Result<(), String> {
    if !companion_pill_enabled() {
        return Ok(());
    }
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return Ok(());
    };
    set_windows_overlay_click_through(&window, ignore)
}

/// True when the cursor is over the visible capsule rather than the fixed
/// transparent canvas around it. The webview polls this in every state so
/// interaction can be handed back the moment the pointer reaches the capsule.
#[tauri::command]
pub fn watcher_companion_cursor_over_capsule(app: AppHandle) -> Option<bool> {
    let window = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL)?;
    if !super::windows_overlay::is_windows_overlay_visible(&window) {
        return None;
    }
    Some(companion_cursor_over_capsule(app))
}

fn companion_cursor_over_capsule(app: AppHandle) -> bool {
    if !companion_pill_enabled() {
        return false;
    }
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return false;
    };
    let (Ok(cursor), Ok(position), Ok(size), Ok(scale)) = (
        app.cursor_position(),
        window_outer_position_physical(&window),
        window.outer_size(),
        window.scale_factor(),
    ) else {
        return false;
    };

    let state = companion_pill_state();
    let state = if state.is_empty() {
        "collapsed"
    } else {
        &state
    };
    let (gutter_x, gutter_y) = companion_pill_gutter(state);
    let Ok((capsule_width, _)) = companion_pill_capsule_size(state) else {
        return false;
    };
    let Ok(left_inset) = companion_pill_left_inset(state, gutter_x) else {
        return false;
    };
    let left_inset = left_inset * scale;
    let gutter_y = gutter_y * scale;
    let left = position.x as f64 + left_inset;
    let top = position.y as f64 + gutter_y;
    let right = left + capsule_width * scale;
    let bottom = position.y as f64 + size.height as f64 - gutter_y;

    cursor.x >= left && cursor.x <= right && cursor.y >= top && cursor.y <= bottom
}

#[tauri::command]
pub fn watcher_companion_update(app: AppHandle, payload: Value) -> Result<(), String> {
    if !companion_pill_enabled() {
        return Ok(());
    }
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return Ok(());
    };

    window
        .emit("watcher-companion-snapshot", payload)
        .map_err(|error| error.to_string())?;
    if companion_menu_bar_mode() {
        return Ok(());
    }
    show_companion_panel(&app, &window)
}

#[tauri::command]
pub fn watcher_companion_dismiss_moment(
    app: AppHandle,
    kind: String,
    moment_key: Option<String>,
) -> Result<(), String> {
    if !current_moment_allows_action(moment_key.as_deref()) {
        return Ok(());
    }
    watcher_peek_hide(app.clone(), moment_key.clone())?;

    if kind == "driftAlarm" {
        if let Some(main) = app.get_webview_window("main") {
            main.emit(
                "drift-alarm-dismissed",
                CompanionClearPayload { moment_key },
            )
            .map_err(|error| error.to_string())?;
        }
    }

    Ok(())
}

#[tauri::command]
pub fn watcher_peek_dismiss(app: AppHandle, moment_key: Option<String>) -> Result<(), String> {
    if !current_moment_allows_action(moment_key.as_deref()) {
        return Ok(());
    }
    watcher_peek_hide(app.clone(), moment_key.clone())?;

    if let Some(main) = app.get_webview_window("main") {
        main.emit(
            "watcher-peek-dismissed",
            CompanionClearPayload { moment_key },
        )
        .map_err(|error| error.to_string())?;
    }

    Ok(())
}

fn reveal_main_window_for_review_action(app: &AppHandle) {
    crate::reveal_main_window(app);
}

#[tauri::command]
pub fn watcher_peek_set_interactive(app: AppHandle, interactive: bool) -> Result<(), String> {
    let window_label = watcher_surface_window_label(companion_pill_enabled());
    let Some(window) = app.get_webview_window(window_label) else {
        return Ok(());
    };

    set_windows_overlay_click_through(&window, !interactive)
}

#[tauri::command]
pub fn watcher_peek_cursor_inside(app: AppHandle) -> bool {
    let window_label = watcher_surface_window_label(companion_pill_enabled());
    let Some(window) = app.get_webview_window(window_label) else {
        return false;
    };

    matches!(window.is_visible(), Ok(true))
        && matches!(
            (
                app.cursor_position(),
                window_outer_position_physical(&window),
                window.outer_size(),
            ),
            (Ok(cursor), Ok(position), Ok(size)) if is_cursor_inside_watcher_rect(cursor, (position, size))
        )
}

#[tauri::command]
pub fn watcher_peek_respond(
    app: AppHandle,
    response: String,
    moment_key: Option<String>,
) -> Result<(), String> {
    if !current_moment_allows_action(moment_key.as_deref()) {
        return Ok(());
    }
    watcher_peek_hide(app.clone(), moment_key.clone())?;

    if let Some(main) = app.get_webview_window("main") {
        main.emit(
            "watcher-peek-response",
            WatcherPeekResponsePayload { response },
        )
        .map_err(|error| error.to_string())?;
    }

    Ok(())
}

#[tauri::command]
pub fn watcher_peek_end_of_day_review_action(
    app: AppHandle,
    action: String,
    moment_key: Option<String>,
) -> Result<(), String> {
    if moment_key.is_some() && !current_moment_allows_action(moment_key.as_deref()) {
        return Ok(());
    }
    reveal_main_window_for_review_action(&app);
    let _ = watcher_peek_hide(app.clone(), moment_key.clone());

    if let Some(main) = app.get_webview_window("main") {
        main.emit(
            "end-of-day-review-action",
            EndOfDayReviewActionPayload { action },
        )
        .map_err(|error| error.to_string())?;
    }

    Ok(())
}

/// The pill/watcher surface confirmed the review actually rendered while
/// visible; the main window marks the day as shown from this signal rather
/// than from the fire-and-forget show invoke, so an unseen presentation
/// (lid closed, machine asleep) never burns the once-a-day slot.
#[tauri::command]
pub fn watcher_peek_end_of_day_review_displayed(
    app: AppHandle,
    day: String,
    presentation_day: String,
) -> Result<(), String> {
    if !is_iso_day(&day) {
        return Err(format!("invalid day format: {day}"));
    }
    if !is_iso_day(&presentation_day) {
        return Err(format!(
            "invalid presentation day format: {presentation_day}"
        ));
    }
    if let Some(main) = app.get_webview_window("main") {
        main.emit(
            "end-of-day-review-displayed",
            serde_json::json!({ "day": day, "presentationDay": presentation_day }),
        )
        .map_err(|error| error.to_string())?;
    }
    Ok(())
}

/// The Companion consumed a Day Review without showing it (it expired in a
/// queue, behind a fullscreen app, or across a sleep). The scheduler in the
/// main window rebuilds that day's card once; without this report the day
/// would wait for a display acknowledgement that can never arrive.
#[tauri::command]
pub fn watcher_peek_end_of_day_review_dropped(
    app: AppHandle,
    day: String,
    reason: String,
) -> Result<(), String> {
    if !is_iso_day(&day) {
        return Err(format!("invalid day format: {day}"));
    }
    if reason != "expired_unseen" {
        return Err(format!("unsupported drop reason: {reason}"));
    }
    if let Some(main) = app.get_webview_window("main") {
        main.emit(
            "end-of-day-review-dropped",
            serde_json::json!({ "day": day, "reason": reason }),
        )
        .map_err(|error| error.to_string())?;
    }
    Ok(())
}

fn is_iso_day(value: &str) -> bool {
    value.len() == 10
        && value.chars().enumerate().all(|(index, ch)| {
            if index == 4 || index == 7 {
                ch == '-'
            } else {
                ch.is_ascii_digit()
            }
        })
}

fn position_watcher_window(app: &AppHandle, payload: &Value) -> Result<(), String> {
    let Some(window) = app.get_webview_window(WATCHER_PEEK_WINDOW_LABEL) else {
        return Ok(());
    };
    let Some(monitor) = resolve_watcher_monitor(app) else {
        return Ok(());
    };

    let scale_factor = monitor.scale_factor();
    let work_area = monitor.work_area();
    let position = work_area.position.to_logical::<f64>(scale_factor);
    let size = work_area.size.to_logical::<f64>(scale_factor);
    let watcher_position = if is_milestone_payload(payload) {
        calculate_standalone_milestone_window_position(position.x, position.y, size.width)
    } else if is_extreme_nudge_toast_payload(payload) {
        calculate_extreme_nudge_toast_window_position(position.x, position.y, size.width)
    } else {
        calculate_watcher_window_position(position.x, position.y, size.width, size.height)
    };

    set_window_position(&window, watcher_position)
}

fn resize_watcher_window(app: &AppHandle, payload: &Value) -> Result<(), String> {
    let Some(window) = app.get_webview_window(WATCHER_PEEK_WINDOW_LABEL) else {
        return Ok(());
    };
    let (width, height) = watcher_window_dimensions_for_payload(payload);
    let target_size = LogicalSize::new(width, height);

    window
        .set_min_size(None::<LogicalSize<f64>>)
        .map_err(|error| error.to_string())?;
    window
        .set_max_size(None::<LogicalSize<f64>>)
        .map_err(|error| error.to_string())?;
    window
        .set_size(target_size)
        .map_err(|error| error.to_string())?;
    window
        .set_min_size(Some(target_size))
        .map_err(|error| error.to_string())?;
    window
        .set_max_size(Some(target_size))
        .map_err(|error| error.to_string())
}

fn companion_pill_enabled() -> bool {
    companion_surface_policy() != CompanionSurfacePolicy::Off
}

fn companion_menu_bar_mode() -> bool {
    matches!(
        companion_surface_policy(),
        CompanionSurfacePolicy::MenuBar | CompanionSurfacePolicy::MomentsOnly
    )
}

fn companion_surface_policy() -> CompanionSurfacePolicy {
    CompanionSurfacePolicy::from_u8(COMPANION_SURFACE_POLICY.load(Ordering::SeqCst))
}

fn watcher_surface_window_label(use_companion: bool) -> &'static str {
    if use_companion {
        COMPANION_PILL_WINDOW_LABEL
    } else {
        WATCHER_PEEK_WINDOW_LABEL
    }
}

fn validate_companion_pill_state(state: &str) -> Result<(), String> {
    match state {
        "collapsed" | "peek" | "milestone" | "milestoneCard" | "breakCard" | "noteCard" | "drift" | "nudge"
        | "eod" | "eodPending" | "eodCompact" | "eodMinimal" => Ok(()),
        _ => Err(format!("unknown companion pill state: {state}")),
    }
}

fn is_resting_companion_state(state: &str) -> bool {
    state == "collapsed" || state == "peek"
}

fn should_prepare_direct_menu_bar_card(menu_bar_mode: bool, state: &str) -> bool {
    menu_bar_mode && !is_resting_companion_state(state)
}

fn annotate_companion_presentation(payload: &mut Value, menu_bar_mode: bool) {
    let Some(object) = payload.as_object_mut() else {
        return;
    };
    object.insert(
        "__companionPresentation".to_string(),
        Value::String(if menu_bar_mode { "menuBar" } else { "floating" }.to_string()),
    );
}

fn resolve_companion_pill_horizontal_anchor(
    app: &AppHandle,
    window: &tauri::WebviewWindow,
    current_state: &str,
    target_state: &str,
) -> Result<CompanionHorizontalAnchor, String> {
    let monitor = window
        .current_monitor()
        .map_err(|error| error.to_string())?
        .or_else(|| resolve_watcher_monitor(app))
        .ok_or_else(|| "companion pill monitor is unavailable".to_string())?;
    let scale = monitor.scale_factor();
    let screen_position = monitor.position().to_logical::<f64>(scale);
    let screen_size = monitor.size().to_logical::<f64>(scale);
    let outer = window_outer_position_logical(&window, scale)?;
    let (gutter_x, _) = companion_pill_gutter(current_state);
    let (capsule_width, _) = companion_pill_capsule_size(current_state)?;
    let (target_capsule_width, _) = companion_pill_capsule_size(target_state)?;
    Ok(resolve_companion_horizontal_anchor(
        outer.x + companion_pill_left_inset(current_state, gutter_x)?,
        capsule_width,
        target_capsule_width,
        CompanionFrame {
            x: screen_position.x,
            y: screen_position.y,
            width: screen_size.width,
            height: screen_size.height,
        },
    ))
}

fn resolve_companion_pill_vertical_anchor(
    app: &AppHandle,
    window: &tauri::WebviewWindow,
    current_state: &str,
    target_state: &str,
) -> Result<CompanionVerticalAnchor, String> {
    let monitor = window
        .current_monitor()
        .map_err(|error| error.to_string())?
        .or_else(|| resolve_watcher_monitor(app))
        .ok_or_else(|| "companion pill monitor is unavailable".to_string())?;
    let scale = monitor.scale_factor();
    let screen_position = monitor.position().to_logical::<f64>(scale);
    let screen_size = monitor.size().to_logical::<f64>(scale);
    let work_position = monitor.work_area().position.to_logical::<f64>(scale);
    let outer = window_outer_position_logical(&window, scale)?;
    let (_, gutter_y) = companion_pill_gutter(current_state);
    let (_, capsule_height) = companion_pill_capsule_size(current_state)?;
    let (_, target_capsule_height) = companion_pill_capsule_size(target_state)?;
    let capsule_top = outer.y + gutter_y;
    let center_y = capsule_top + capsule_height / 2.0;
    let centered_top = center_y - target_capsule_height / 2.0;
    let centered_bottom = center_y + target_capsule_height / 2.0;
    if centered_top < work_position.y {
        Ok(CompanionVerticalAnchor::Top)
    } else if centered_bottom > screen_position.y + screen_size.height {
        Ok(CompanionVerticalAnchor::Bottom)
    } else {
        Ok(CompanionVerticalAnchor::Center)
    }
}

/// The capsule's own drawn size, before any transparent gutter.
pub(super) fn companion_pill_capsule_size(state: &str) -> Result<(f64, f64), String> {
    validate_companion_pill_state(state)?;
    Ok(match state {
        "collapsed" => (
            COMPANION_PILL_COLLAPSED_WIDTH,
            COMPANION_PILL_COLLAPSED_HEIGHT,
        ),
        "peek" => (COMPANION_PILL_PEEK_WIDTH, COMPANION_PILL_PEEK_HEIGHT),
        "milestone" => (
            COMPANION_PILL_MILESTONE_WIDTH + COMPANION_PILL_MILESTONE_STAT_WIDTH,
            COMPANION_PILL_MILESTONE_HEIGHT,
        ),
        "milestoneCard" => (
            COMPANION_PILL_TROPHY_CARD_WIDTH,
            COMPANION_PILL_TROPHY_CARD_HEIGHT,
        ),
        "breakCard" => (COMPANION_PILL_MOMENT_WIDTH, COMPANION_PILL_BREAK_CARD_HEIGHT),
        "noteCard" => (COMPANION_PILL_MOMENT_WIDTH, COMPANION_PILL_NOTE_CARD_HEIGHT),
        "drift" | "nudge" => (COMPANION_PILL_MOMENT_WIDTH, COMPANION_PILL_MOMENT_HEIGHT),
        "eod" => (COMPANION_PILL_REVIEW_WIDTH, COMPANION_PILL_REVIEW_HEIGHT),
        "eodPending" => (
            COMPANION_PILL_REVIEW_WIDTH,
            COMPANION_PILL_PENDING_REVIEW_HEIGHT,
        ),
        "eodCompact" => (
            COMPANION_PILL_COMPACT_REVIEW_WIDTH,
            COMPANION_PILL_COMPACT_REVIEW_HEIGHT,
        ),
        "eodMinimal" => (
            COMPANION_PILL_MINIMAL_REVIEW_WIDTH,
            COMPANION_PILL_MINIMAL_REVIEW_HEIGHT,
        ),
        _ => unreachable!("state was validated above"),
    })
}

/// How much transparent room the window keeps around the capsule. Constant
/// across states so the CSS inset never disagrees with the animating frame.
pub(super) fn companion_pill_gutter(_state: &str) -> (f64, f64) {
    (COMPANION_PILL_GUTTER_X, COMPANION_PILL_GUTTER_Y)
}

pub(super) fn companion_pill_left_inset(state: &str, right_gutter: f64) -> Result<f64, String> {
    let (capsule_width, _) = companion_pill_capsule_size(state)?;
    Ok(COMPANION_PILL_CANVAS_WIDTH + right_gutter - capsule_width)
}

/// The native window size: a fixed widest horizontal canvas plus state-specific
/// height. CSS changes only the right-pinned capsule width.
fn companion_pill_dimensions(state: &str) -> Result<(f64, f64), String> {
    let (_, height) = companion_pill_capsule_size(state)?;
    let (gutter_x, gutter_y) = companion_pill_gutter(state);
    Ok((
        COMPANION_PILL_CANVAS_WIDTH + gutter_x * 2.0,
        height + gutter_y * 2.0,
    ))
}

fn resize_companion_pill_window(window: &tauri::WebviewWindow, state: &str) -> Result<(), String> {
    let (width, height) = companion_pill_dimensions(state)?;
    let target_size = LogicalSize::new(width, height);
    window
        .set_min_size(None::<LogicalSize<f64>>)
        .map_err(|error| error.to_string())?;
    window
        .set_max_size(None::<LogicalSize<f64>>)
        .map_err(|error| error.to_string())?;
    window
        .set_size(target_size)
        .map_err(|error| error.to_string())
}

fn resize_companion_pill_window_anchored(
    app: &AppHandle,
    state: &str,
    animated: bool,
    previous_state: &str,
) -> Result<(), String> {
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return Ok(());
    };
    let (target_width, target_height) = companion_pill_dimensions(state)?;

    #[cfg(target_os = "macos")]
    {
        let (old_gutter_x, old_gutter_y) = companion_pill_gutter(previous_state);
        let (new_gutter_x, new_gutter_y) = companion_pill_gutter(state);
        return resize_companion_panel(
            app,
            &window,
            target_width,
            target_height,
            state.to_string(),
            animated,
            super::companion_panel::CompanionPanelAnchor {
                old_gutter_x: companion_pill_left_inset(previous_state, old_gutter_x)?,
                old_gutter_y,
                new_gutter_x: companion_pill_left_inset(state, new_gutter_x)?,
                new_gutter_y,
                horizontal: Some(companion_pill_horizontal_anchor()),
                vertical: Some(companion_pill_vertical_anchor()),
            },
        );
    }

    #[cfg(not(target_os = "macos"))]
    {
        // The renderer animates the capsule between sizes, so the native resize
        // has to be bracketed by its own transition events. Without them the
        // window jumps to the new frame while the webview is still painting the
        // old one.
        let horizontal = companion_pill_horizontal_anchor();
        let Some(monitor) = window
            .current_monitor()
            .map_err(|error| error.to_string())?
            .or_else(|| resolve_watcher_monitor(app))
        else {
            emit_companion_panel_transition(&window, state, "started", horizontal);
            resize_companion_pill_window(&window, state)?;
            emit_companion_panel_transition(&window, state, "completed", horizontal);
            return Ok(());
        };

        let scale_factor = monitor.scale_factor();
        let work_area = monitor.work_area();
        let work_position = work_area.position.to_logical::<f64>(scale_factor);
        let work_size = work_area.size.to_logical::<f64>(scale_factor);
        let old_position = window_outer_position_logical(&window, scale_factor)?;
        let work_right = work_position.x + work_size.width;
        let work_bottom = work_position.y + work_size.height;
        let (old_gutter_x, _) = companion_pill_gutter(previous_state);
        let (new_gutter_x, _) = companion_pill_gutter(state);
        let old_left_inset = companion_pill_left_inset(previous_state, old_gutter_x)?;
        let new_left_inset = companion_pill_left_inset(state, new_gutter_x)?;
        let old_capsule_x = old_position.x + old_left_inset;
        let (old_capsule_width, _) = companion_pill_capsule_size(previous_state)?;
        let (new_capsule_width, _) = companion_pill_capsule_size(state)?;
        let target_capsule_x = match horizontal {
            CompanionHorizontalAnchor::Left => old_capsule_x,
            CompanionHorizontalAnchor::Center => {
                old_capsule_x + (old_capsule_width - new_capsule_width) / 2.0
            }
            CompanionHorizontalAnchor::Right => {
                old_capsule_x + old_capsule_width - new_capsule_width
            }
        };
        let target_x = target_capsule_x - new_left_inset;
        let (_, old_gutter_y) = companion_pill_gutter(previous_state);
        let (_, new_gutter_y) = companion_pill_gutter(state);
        let (_, old_capsule_height) = companion_pill_capsule_size(previous_state)?;
        let (_, new_capsule_height) = companion_pill_capsule_size(state)?;
        let old_capsule_y = old_position.y + old_gutter_y;
        let target_capsule_y = match companion_pill_vertical_anchor() {
            CompanionVerticalAnchor::Top => old_capsule_y,
            CompanionVerticalAnchor::Center => {
                old_capsule_y + (old_capsule_height - new_capsule_height) / 2.0
            }
            CompanionVerticalAnchor::Bottom => {
                old_capsule_y + old_capsule_height - new_capsule_height
            }
        };
        let target_y = target_capsule_y - new_gutter_y;
        let clamped_x = target_x.clamp(
            work_position.x,
            (work_right - target_width).max(work_position.x),
        );
        let clamped_y = target_y.clamp(
            work_position.y,
            (work_bottom - target_height).max(work_position.y),
        );
        emit_companion_panel_transition(&window, state, "started", horizontal);
        resize_companion_pill_window(&window, state)?;
        set_window_position(&window, LogicalPosition::new(clamped_x.round(), clamped_y.round()))?;
        emit_companion_panel_transition(&window, state, "completed", horizontal);
        Ok(())
    }
}

fn position_companion_pill_default(app: &AppHandle) -> Result<(), String> {
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return Ok(());
    };
    let Some(monitor) = resolve_watcher_monitor(app) else {
        return Ok(());
    };
    let scale_factor = monitor.scale_factor();
    let work_area = monitor.work_area();
    let position = work_area.position.to_logical::<f64>(scale_factor);
    let size = work_area.size.to_logical::<f64>(scale_factor);
    let target = calculate_companion_pill_default_position(position.x, position.y, size.width);
    reset_companion_panel_vertical_center();
    set_window_position(&window, target)
}

fn position_companion_pill_under_menu_bar(
    app: &AppHandle,
    window: &tauri::WebviewWindow,
    state: &str,
) -> Result<MenuBarCardAnchor, String> {
    let Some(rect) = crate::tray::tray_icon_rect(app) else {
        position_companion_pill_default(app)?;
        return Ok(MenuBarCardAnchor::centered(state)?);
    };
    let primary_scale = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|monitor| monitor.scale_factor())
        .unwrap_or(1.0);
    let rough_position = match rect.position {
        tauri::Position::Logical(position) => position,
        tauri::Position::Physical(position) => position.to_logical::<f64>(primary_scale),
    };
    let rough_size = match rect.size {
        tauri::Size::Logical(size) => size,
        tauri::Size::Physical(size) => size.to_logical::<f64>(primary_scale),
    };
    let monitor = app
        .monitor_from_point(
            rough_position.x + rough_size.width / 2.0,
            rough_position.y + rough_size.height / 2.0,
        )
        .ok()
        .flatten()
        .or_else(|| resolve_watcher_monitor(app));
    let Some(monitor) = monitor else {
        position_companion_pill_default(app)?;
        return Ok(MenuBarCardAnchor::centered(state)?);
    };
    let scale = monitor.scale_factor();
    let tray_position = match rect.position {
        tauri::Position::Logical(position) => position,
        tauri::Position::Physical(position) => position.to_logical::<f64>(scale),
    };
    let tray_size = match rect.size {
        tauri::Size::Logical(size) => size,
        tauri::Size::Physical(size) => size.to_logical::<f64>(scale),
    };
    let work_area = monitor.work_area();
    let work_position = work_area.position.to_logical::<f64>(scale);
    let work_size = work_area.size.to_logical::<f64>(scale);
    let (capsule_width, capsule_height) = companion_pill_capsule_size(state)?;
    let (gutter_x, gutter_y) = companion_pill_gutter(state);
    let left_inset = companion_pill_left_inset(state, gutter_x)?;
    /* Windows keeps the notification area in the taskbar, and Windows 11 keeps
    the taskbar along the bottom. An icon in the hidden-icons flyout can report
    a rect above the display while the flyout is closed, so a work area that
    stops short of the display's bottom edge decides on its own. macOS is
    excluded because a bottom Dock shortens its work area the same way. */
    let screen_position = monitor.position().to_logical::<f64>(scale);
    let screen_size = monitor.size().to_logical::<f64>(scale);
    let bottom_taskbar = cfg!(target_os = "windows")
        && work_position.y + work_size.height < screen_position.y + screen_size.height - 1.0;
    let target = calculate_menu_bar_companion_position(
        tray_position.x,
        tray_position.y,
        tray_size.width,
        tray_size.height,
        work_position.x,
        work_position.y,
        work_size.width,
        work_size.height,
        bottom_taskbar,
        capsule_width,
        capsule_height,
        left_inset,
        gutter_y,
    );
    set_companion_pill_horizontal_anchor(CompanionHorizontalAnchor::Right);
    set_companion_pill_vertical_anchor(if target.opens_upward {
        CompanionVerticalAnchor::Bottom
    } else {
        CompanionVerticalAnchor::Top
    });
    reset_companion_panel_vertical_center();
    set_window_position(&window, target.window_position)?;
    Ok(MenuBarCardAnchor {
        anchor_x: target.anchor_x,
        opens_upward: target.opens_upward,
    })
}

/// Where the renderer points a menu-bar card's speech tail.
#[derive(Clone, Copy, Debug, PartialEq)]
struct MenuBarCardAnchor {
    anchor_x: f64,
    opens_upward: bool,
}

impl MenuBarCardAnchor {
    /// Without a status item rect the card uses the floating default corner,
    /// so the tail points down the middle of its top edge.
    fn centered(state: &str) -> Result<Self, String> {
        Ok(Self {
            anchor_x: companion_pill_capsule_size(state)?.0 / 2.0,
            opens_upward: false,
        })
    }
}

#[allow(clippy::too_many_arguments)]
fn calculate_menu_bar_companion_position(
    tray_x: f64,
    tray_y: f64,
    tray_width: f64,
    tray_height: f64,
    work_area_x: f64,
    work_area_y: f64,
    work_area_width: f64,
    work_area_height: f64,
    bottom_taskbar: bool,
    capsule_width: f64,
    capsule_height: f64,
    left_inset: f64,
    gutter_y: f64,
) -> MenuBarCompanionPlacement {
    let work_right = work_area_x + work_area_width;
    let tray_center = tray_x + tray_width / 2.0;
    /* Reserve the side margin before clamping. A card that cannot be centered
    under its status item should stop short of the edge rather than sit on it,
    but a display too narrow to hold the card plus both margins must still
    place the card, so the bounds collapse toward the work area instead of
    inverting. */
    let min_capsule_left = work_area_x + COMPANION_MENU_BAR_GAP_X;
    let max_capsule_left = (work_right - capsule_width - COMPANION_MENU_BAR_GAP_X).max(work_area_x);
    let capsule_left = (tray_center - capsule_width / 2.0)
        .clamp(min_capsule_left.min(max_capsule_left), max_capsule_left);
    /* Keep the pointer inside the capsule's rounded corners. Once a card is
    clamped, the status item can sit beyond the card — even off-screen on a
    crowded menu bar — so the anchor has to stay a painterly inset rather than
    tracking the raw tray center. */
    let anchor_inset = COMPANION_MENU_BAR_POINTER_INSET.min(capsule_width / 2.0);
    let anchor_x = (tray_center - capsule_left).clamp(
        anchor_inset,
        (capsule_width - anchor_inset).max(anchor_inset),
    );
    let work_bottom = work_area_y + work_area_height;
    let min_capsule_top = work_area_y + COMPANION_MENU_BAR_GAP_Y;
    /* The macOS menu bar is always at the top, so its card hangs below the
    status item. Windows keeps the notification area in the taskbar, normally
    along the bottom edge; hanging the card below that icon put it behind the
    taskbar and past the screen edge, where its buttons could not be seen or
    clicked. A status item in the lower half of its display therefore opens the
    card upward onto the work area's bottom edge. That also covers an icon kept
    in the hidden-icons flyout, whose rect sits just above the taskbar. */
    let opens_upward =
        bottom_taskbar || tray_y + tray_height / 2.0 > work_area_y + work_area_height / 2.0;
    let capsule_top = if opens_upward {
        (work_bottom - COMPANION_MENU_BAR_GAP_Y - capsule_height).max(min_capsule_top)
    } else {
        (tray_y + tray_height + COMPANION_MENU_BAR_GAP_Y).max(min_capsule_top)
    };
    MenuBarCompanionPlacement {
        window_position: LogicalPosition::new(
            (capsule_left - left_inset).round(),
            (capsule_top - gutter_y).round(),
        ),
        anchor_x,
        opens_upward,
    }
}

fn schedule_menu_bar_companion_hide(app: AppHandle) {
    let generation = COMPANION_MENU_BAR_VISIBILITY_GENERATION.load(Ordering::SeqCst);
    std::thread::spawn(move || {
        std::thread::sleep(COMPANION_MENU_BAR_HIDE_DELAY);
        let dispatcher = app.clone();
        let _ = dispatcher.run_on_main_thread(move || {
            if COMPANION_MENU_BAR_VISIBILITY_GENERATION.load(Ordering::SeqCst) != generation {
                return;
            }
            if !companion_menu_bar_mode() || !is_resting_companion_state(&companion_pill_state()) {
                return;
            }
            if let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) {
                let _ = set_windows_overlay_click_through(&window, true);
                let _ = hide_companion_panel(&window);
            }
        });
    });
}

fn calculate_companion_pill_default_position(
    work_area_x: f64,
    work_area_y: f64,
    work_area_width: f64,
) -> LogicalPosition<f64> {
    /* The fixed canvas is wider than the collapsed capsule. Pull the frame left
    so the canvas' right inset, and therefore the visible capsule edge, lands
    exactly on the display boundary. */
    LogicalPosition::new(
        (work_area_x + work_area_width - COMPANION_PILL_CANVAS_WIDTH - COMPANION_PILL_GUTTER_X)
            .round(),
        (work_area_y + COMPANION_PILL_TOP_MARGIN - COMPANION_PILL_GUTTER_Y).round(),
    )
}

/// The resident pill can use the display's side and bottom bands, while its top
/// edge remains below the macOS menu bar. Side and bottom edges only keep a
/// recoverable grab target visible.
#[cfg(any(not(target_os = "macos"), test))]
fn calculate_companion_capsule_drag_bounds(
    screen_x: f64,
    screen_y: f64,
    screen_width: f64,
    screen_height: f64,
    work_area_y: f64,
    capsule_width: f64,
    capsule_height: f64,
) -> (f64, f64, f64, f64) {
    let reachable_x = COMPANION_PILL_MIN_REACHABLE_X.min(capsule_width);
    let reachable_y = COMPANION_PILL_MIN_REACHABLE_Y.min(capsule_height);
    let max_y = screen_y + screen_height - reachable_y;
    (
        screen_x - (capsule_width - reachable_x),
        work_area_y.max(screen_y).min(max_y),
        screen_x + screen_width - reachable_x,
        max_y,
    )
}

/// Compatibility endpoint for older companion webviews. Current macOS builds
/// track AppKit drag events natively and constrain the visible capsule on every
/// pointer sample.
#[tauri::command]
pub async fn watcher_companion_clamp_to_screen(
    app: AppHandle,
    start_client_x: Option<f64>,
    start_client_y: Option<f64>,
) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
            return Ok(());
        };
        if let (Some(start_x), Some(start_y)) = (start_client_x, start_client_y) {
            perform_companion_panel_drag(&app, &window, start_x, start_y)?;
        }
        return Ok(());
    }

    #[cfg(not(target_os = "macos"))]
    {
        let _ = (start_client_x, start_client_y);
        return clamp_companion_to_screen_now(&app);
    }
}

#[cfg(not(target_os = "macos"))]
fn clamp_companion_to_screen_now(app: &AppHandle) -> Result<(), String> {
    if !companion_pill_enabled() {
        return Ok(());
    }
    let Some(window) = app.get_webview_window(COMPANION_PILL_WINDOW_LABEL) else {
        return Ok(());
    };
    let Some(monitor) = window
        .current_monitor()
        .map_err(|error| error.to_string())?
        .or_else(|| resolve_watcher_monitor(app))
    else {
        return Ok(());
    };

    let scale = monitor.scale_factor();
    let screen_position = monitor.position().to_logical::<f64>(scale);
    let screen_size = monitor.size().to_logical::<f64>(scale);
    let work_area_position = monitor.work_area().position.to_logical::<f64>(scale);
    let outer = window_outer_position_logical(&window, scale)?;

    let state = companion_pill_state();
    let (gutter_x, gutter_y) = companion_pill_gutter(&state);
    let (capsule_width, capsule_height) = companion_pill_capsule_size(if state.is_empty() {
        "collapsed"
    } else {
        &state
    })?;

    // Where the capsule currently sits, in screen coordinates.
    let capsule_x = outer.x
        + companion_pill_left_inset(
            if state.is_empty() {
                "collapsed"
            } else {
                &state
            },
            gutter_x,
        )?;
    let capsule_y = outer.y + gutter_y;

    /* Keep the pill reachable without dictating where it may live.

    Requiring the whole capsule to stay inside the work area with a margin
    meant it could never be parked in the menu-bar or Dock bands or tucked
    against an edge. A floating panel only has to stay grabbable, so enough
    of it to grab is what is enforced, and it may otherwise use the entire
    display or hang off its side and bottom edges. */
    let (min_x, min_y, max_x, max_y) = calculate_companion_capsule_drag_bounds(
        screen_position.x,
        screen_position.y,
        screen_size.width,
        screen_size.height,
        work_area_position.y,
        capsule_width,
        capsule_height,
    );
    let clamped_x = capsule_x.clamp(min_x.min(max_x), max_x.max(min_x));
    let clamped_y = capsule_y.clamp(min_y.min(max_y), max_y.max(min_y));
    let screen_right = screen_position.x + screen_size.width;
    let horizontal = if clamped_x <= screen_position.x + COMPANION_PILL_EDGE_ANCHOR_THRESHOLD {
        CompanionHorizontalAnchor::Left
    } else if clamped_x + capsule_width >= screen_right - COMPANION_PILL_EDGE_ANCHOR_THRESHOLD {
        CompanionHorizontalAnchor::Right
    } else {
        CompanionHorizontalAnchor::Center
    };
    set_companion_pill_horizontal_anchor(horizontal);

    if (clamped_x - capsule_x).abs() < 0.5 && (clamped_y - capsule_y).abs() < 0.5 {
        return Ok(());
    }

    move_companion_panel_by(app, &window, clamped_x - capsule_x, clamped_y - capsule_y)
}

fn schedule_companion_pill_default_position(app: AppHandle) {
    std::thread::spawn(move || {
        std::thread::sleep(std::time::Duration::from_millis(80));
        let dispatcher = app.clone();
        let target = app;
        let _ = dispatcher.run_on_main_thread(move || {
            let _ = position_companion_pill_default(&target);
        });
    });
}

fn watcher_window_dimensions_for_payload(payload: &Value) -> (f64, f64) {
    if is_trophy_card_payload(payload) {
        (
            STANDALONE_MILESTONE_WINDOW_WIDTH,
            STANDALONE_TROPHY_CARD_WINDOW_HEIGHT,
        )
    } else if is_milestone_payload(payload) {
        (
            STANDALONE_MILESTONE_WINDOW_WIDTH,
            STANDALONE_MILESTONE_WINDOW_HEIGHT,
        )
    } else if is_extreme_nudge_toast_payload(payload) {
        extreme_nudge_toast_window_dimensions()
    } else {
        (WATCHER_PEEK_WIDTH, WATCHER_PEEK_HEIGHT)
    }
}

fn should_ignore_cursor_events_for_payload(payload: &Value) -> bool {
    !(is_milestone_payload(payload) || is_extreme_nudge_toast_payload(payload))
}

fn is_cursor_inside_watcher_rect(cursor: Point<f64>, rect: (Point<i32>, Size<u32>)) -> bool {
    let (rect_position, rect_size) = rect;
    let (left, top) = (f64::from(rect_position.x), f64::from(rect_position.y));
    (left..=left + f64::from(rect_size.width)).contains(&cursor.x)
        && (top..=top + f64::from(rect_size.height)).contains(&cursor.y)
}

fn calculate_watcher_window_position(
    work_area_x: f64,
    work_area_y: f64,
    work_area_width: f64,
    work_area_height: f64,
) -> LogicalPosition<f64> {
    LogicalPosition::new(
        work_area_x + ((work_area_width - WATCHER_PEEK_WIDTH) / 2.0).round(),
        work_area_y + work_area_height - WATCHER_PEEK_HEIGHT - WATCHER_PEEK_WORK_AREA_MARGIN,
    )
}

fn calculate_standalone_milestone_window_position(
    work_area_x: f64,
    work_area_y: f64,
    work_area_width: f64,
) -> LogicalPosition<f64> {
    LogicalPosition::new(
        work_area_x + work_area_width - STANDALONE_MILESTONE_WINDOW_WIDTH + COMPANION_PILL_GUTTER_X,
        work_area_y + COMPANION_PILL_TOP_MARGIN - COMPANION_PILL_GUTTER_Y,
    )
}

fn is_end_of_day_review_payload(payload: &Value) -> bool {
    matches!(
        payload.get("kind").and_then(Value::as_str),
        Some("endOfDayReview")
    )
}

fn should_route_day_review_to_companion(payload: &Value, companion_enabled: bool) -> bool {
    companion_enabled && is_end_of_day_review_payload(payload)
}

fn is_milestone_payload(payload: &Value) -> bool {
    matches!(
        payload.get("kind").and_then(Value::as_str),
        Some("milestone")
    )
}

/// The weekly first-place celebration, drawn as the taller trophy card.
fn is_trophy_card_payload(payload: &Value) -> bool {
    is_milestone_payload(payload)
        && payload.get("presentation").and_then(Value::as_str) == Some("trophyCard")
}

fn is_companion_moment_payload(payload: &Value) -> bool {
    payload.get("kind").and_then(Value::as_str).is_some()
}

fn resolve_watcher_monitor(app: &AppHandle) -> Option<Monitor> {
    if let Ok(cursor) = app.cursor_position() {
        let primary_scale_factor = app
            .primary_monitor()
            .ok()
            .flatten()
            .map(|monitor| monitor.scale_factor())
            .unwrap_or(1.0);
        let cursor = cursor.to_logical::<f64>(primary_scale_factor);

        if let Ok(Some(monitor)) = app.monitor_from_point(cursor.x, cursor.y) {
            return Some(monitor);
        }
    }

    if let Some(main) = app.get_webview_window("main") {
        if let Ok(Some(monitor)) = main.current_monitor() {
            return Some(monitor);
        }
    }

    app.primary_monitor().ok().flatten()
}

#[cfg(test)]
mod watcher_tests;
