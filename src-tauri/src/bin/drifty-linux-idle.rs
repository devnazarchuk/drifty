//! Minimal ext-idle-notify-v1 client for the Drifty tracker.
//!
//! The protocol reports idle/resumed events for a requested timeout, not a
//! duration. This helper keeps one short notification and publishes a base
//! idle value plus the timestamp of the last event to a private JSON state
//! file. The tracker extrapolates from that timestamp, so the reported idle
//! grows monotonically while the seat is idle and drops to zero on input.
//!
//! Only Linux has Wayland; other targets compile an empty main so the shared
//! Cargo package still builds.

#[cfg(target_os = "linux")]
mod linux {
    use std::env;
    use std::error::Error;
    use std::fs;
    use std::io::Write;
    use std::os::unix::fs::PermissionsExt;
    use std::path::PathBuf;
    use std::time::{SystemTime, UNIX_EPOCH};

    use wayland_client::globals::{registry_queue_init, GlobalListContents};
    use wayland_client::protocol::{wl_registry, wl_seat};
    use wayland_client::{Connection, Dispatch, Proxy, QueueHandle};
    use wayland_protocols::ext::idle_notify::v1::client::{
        ext_idle_notification_v1::{self, ExtIdleNotificationV1},
        ext_idle_notifier_v1::{self, ExtIdleNotifierV1},
    };

    /// One second is the finest granularity the protocol offers without
    /// flooding events, and the tracker only needs minutes-scale decisions.
    const IDLE_TIMEOUT_SECONDS: u32 = 1;

    fn now_ms() -> u128 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_millis())
            .unwrap_or(0)
    }

    struct IdleState {
        _notification: Option<ExtIdleNotificationV1>,
        idled_at_ms: Option<u128>,
        state_path: PathBuf,
    }

    impl IdleState {
        /// Atomic, private state update. A failure here must not kill the
        /// listener: the tracker then reads the last good value or none.
        fn write_state(&self) {
            let Some(directory) = self.state_path.parent() else {
                return;
            };
            if fs::create_dir_all(directory).is_err() {
                return;
            }
            let _ = fs::set_permissions(directory, fs::Permissions::from_mode(0o700));
            let updated_at_ms = self.idled_at_ms.unwrap_or_else(now_ms);
            let text = format!(
                "{{\"available\":true,\"idle\":{},\"idleSeconds\":{},\"updatedAtMs\":{updated_at_ms}}}\n",
                self.idled_at_ms.is_some(),
                if self.idled_at_ms.is_some() { 1 } else { 0 },
            );
            let temporary = self.state_path.with_extension("tmp");
            let write = || -> std::io::Result<()> {
                let mut file = fs::File::create(&temporary)?;
                file.set_permissions(fs::Permissions::from_mode(0o600))?;
                file.write_all(text.as_bytes())?;
                file.sync_all()?;
                fs::rename(&temporary, &self.state_path)
            };
            let _ = write();
        }
    }

    impl Dispatch<wl_registry::WlRegistry, GlobalListContents> for IdleState {
        fn event(
            _state: &mut Self,
            _proxy: &wl_registry::WlRegistry,
            _event: wl_registry::Event,
            _data: &GlobalListContents,
            _connection: &Connection,
            _queue: &QueueHandle<Self>,
        ) {
        }
    }

    impl Dispatch<wl_seat::WlSeat, ()> for IdleState {
        fn event(
            _state: &mut Self,
            _proxy: &wl_seat::WlSeat,
            _event: wl_seat::Event,
            _data: &(),
            _connection: &Connection,
            _queue: &QueueHandle<Self>,
        ) {
        }
    }

    impl Dispatch<ExtIdleNotifierV1, ()> for IdleState {
        fn event(
            _state: &mut Self,
            _proxy: &ExtIdleNotifierV1,
            _event: ext_idle_notifier_v1::Event,
            _data: &(),
            _connection: &Connection,
            _queue: &QueueHandle<Self>,
        ) {
        }
    }

    impl Dispatch<ExtIdleNotificationV1, ()> for IdleState {
        fn event(
            state: &mut Self,
            _proxy: &ExtIdleNotificationV1,
            event: ext_idle_notification_v1::Event,
            _data: &(),
            _connection: &Connection,
            _queue: &QueueHandle<Self>,
        ) {
            match event {
                ext_idle_notification_v1::Event::Idled => {
                    state.idled_at_ms = Some(now_ms());
                }
                ext_idle_notification_v1::Event::Resumed => {
                    state.idled_at_ms = None;
                }
                _ => return,
            }
            state.write_state();
        }
    }

    fn timeout_seconds() -> u32 {
        let mut args = env::args_os().skip(1);
        while let Some(argument) = args.next() {
            if argument == "--timeout" {
                if let Some(value) = args
                    .next()
                    .and_then(|value| value.to_str().and_then(|v| v.parse::<u32>().ok()))
                {
                    return value.clamp(1, 300);
                }
            }
        }
        IDLE_TIMEOUT_SECONDS
    }

    fn state_path() -> PathBuf {
        let mut args = env::args_os().skip(1);
        while let Some(argument) = args.next() {
            if argument == "--state" {
                if let Some(value) = args.next() {
                    return PathBuf::from(value);
                }
            }
        }
        if let Some(runtime) = env::var_os("XDG_RUNTIME_DIR") {
            return PathBuf::from(runtime).join("drifty").join("idle.json");
        }
        PathBuf::from("/tmp").join(format!("drifty-idle-{}.json", std::process::id()))
    }

    pub fn run() -> Result<(), Box<dyn Error>> {
        let connection = Connection::connect_to_env()?;
        let (globals, mut queue) = registry_queue_init(&connection)?;
        let handle = queue.handle();
        let mut state = IdleState {
            _notification: None,
            idled_at_ms: None,
            state_path: state_path(),
        };

        let seat: wl_seat::WlSeat = globals.bind(&handle, 1..=7, ())?;
        let notifier: ExtIdleNotifierV1 = globals.bind(&handle, 1..=2, ())?;
        let timeout = timeout_seconds();
        let legacy = env::args_os().any(|argument| argument == "--legacy");
        let notification = if !legacy && notifier.version() >= 2 {
            // Version 2 ignores idle inhibitors, matching "seconds since last
            // input" rather than "seconds since the screen may dim".
            notifier.get_input_idle_notification(timeout, &seat, &handle, ())
        } else {
            notifier.get_idle_notification(timeout, &seat, &handle, ())
        };
        state._notification = Some(notification);
        state.write_state();
        loop {
            queue.blocking_dispatch(&mut state)?;
        }
    }
}

#[cfg(target_os = "linux")]
fn main() {
    if let Err(error) = linux::run() {
        eprintln!("drifty-linux-idle: {error}");
        std::process::exit(1);
    }
}

#[cfg(not(target_os = "linux"))]
fn main() {}
