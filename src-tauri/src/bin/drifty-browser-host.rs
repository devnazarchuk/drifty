use serde::{Deserialize, Serialize};
use std::{
    env,
    ffi::OsStr,
    fs::{self, File},
    io::{self, Read, Write},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};
use url::Url;

const PROTOCOL_VERSION: u8 = 1;
const MAX_MESSAGE_BYTES: usize = 1024 * 1024;

#[derive(Debug, Deserialize)]
#[serde(tag = "type", rename_all = "kebab-case")]
enum IncomingMessage {
    ActiveTab {
        version: u8,
        sequence: u64,
        #[serde(rename = "observedAt")]
        observed_at: String,
        #[serde(rename = "browserFamily")]
        browser_family: BrowserFamily,
        tab: ActiveTab,
    },
    ActiveTabCleared {
        version: u8,
        sequence: u64,
        #[serde(rename = "observedAt")]
        observed_at: String,
        reason: String,
    },
    CommandResult {
        version: u8,
        #[serde(rename = "requestId")]
        request_id: String,
        ok: bool,
        error: Option<String>,
    },
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum BrowserFamily {
    Chromium,
    Firefox,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
struct ActiveTab {
    id: u64,
    window_id: u64,
    url: String,
    domain: String,
    title: String,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct StoredSnapshot<'a> {
    version: u8,
    sequence: u64,
    observed_at: &'a str,
    received_at_epoch_ms: u128,
    browser_family: BrowserFamily,
    tab: &'a ActiveTab,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "kebab-case")]
struct Ack {
    version: u8,
    r#type: &'static str,
    sequence: u64,
    ok: bool,
    error: Option<String>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
struct PendingCommand {
    version: u8,
    r#type: String,
    request_id: String,
    tab_id: u64,
    expected_url: String,
    issued_at_epoch_ms: u128,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct StoredCommandResult<'a> {
    version: u8,
    request_id: &'a str,
    ok: bool,
    error: Option<&'a str>,
    received_at_epoch_ms: u128,
}

struct BridgePaths {
    snapshot: PathBuf,
    pending_command: PathBuf,
    command_result: PathBuf,
}

/// XDG base directory lookup shared by the bridge state dir and the browser
/// manifest dirs: an absolute explicit value wins, otherwise $HOME/fallback.
fn xdg_base_home(
    explicit: Option<&OsStr>,
    home: Option<&OsStr>,
    fallback: &str,
) -> io::Result<PathBuf> {
    if let Some(value) = explicit {
        let path = PathBuf::from(value);
        if path.is_absolute() {
            return Ok(path);
        }
    }
    let home = PathBuf::from(home.ok_or_else(|| {
        io::Error::new(io::ErrorKind::NotFound, "HOME is not available")
    })?);
    if !home.is_absolute() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "HOME is not absolute",
        ));
    }
    Ok(home.join(fallback))
}

fn default_bridge_directory() -> io::Result<PathBuf> {
    #[cfg(target_os = "windows")]
    {
        let root = env::var_os("LOCALAPPDATA").ok_or_else(|| {
            io::Error::new(io::ErrorKind::NotFound, "LOCALAPPDATA is not available")
        })?;
        Ok(PathBuf::from(root)
            .join("so.drifty.windows")
            .join("browser-bridge"))
    }
    #[cfg(target_os = "linux")]
    {
        Ok(xdg_base_home(
            env::var_os("XDG_STATE_HOME").as_deref(),
            env::var_os("HOME").as_deref(),
            ".local/state",
        )?
        .join("drifty")
        .join("browser-bridge"))
    }
    #[cfg(not(any(target_os = "windows", target_os = "linux")))]
    {
        Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "no default browser bridge directory on this platform",
        ))
    }
}

fn bridge_paths() -> io::Result<BridgePaths> {
    let directory = if let Some(value) = env::var_os("DRIFTY_BROWSER_BRIDGE_DIR") {
        PathBuf::from(value)
    } else {
        default_bridge_directory()?
    };
    Ok(BridgePaths {
        snapshot: directory.join("active-tab.json"),
        pending_command: directory.join("pending-command.json"),
        command_result: directory.join("command-result.json"),
    })
}

fn validate_tab(tab: &ActiveTab) -> Result<(), String> {
    if tab.title.len() > 512 || tab.domain.is_empty() || tab.domain.len() > 253 {
        return Err("invalid tab metadata bounds".into());
    }
    let url = Url::parse(&tab.url).map_err(|_| "invalid tab URL")?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err("unsupported tab URL scheme".into());
    }
    let hostname = url.host_str().ok_or("tab URL has no host")?;
    if hostname
        .trim_start_matches("www.")
        .eq_ignore_ascii_case(&tab.domain)
    {
        Ok(())
    } else {
        Err("tab domain does not match URL".into())
    }
}

fn write_json_atomic(path: &Path, value: &impl Serialize) -> io::Result<()> {
    let parent = path.parent().ok_or_else(|| {
        io::Error::new(io::ErrorKind::InvalidInput, "snapshot path has no parent")
    })?;
    fs::create_dir_all(parent)?;
    let temporary = parent.join(format!(".active-tab-{}.tmp", std::process::id()));
    let mut file = File::create(&temporary)?;
    serde_json::to_writer(&mut file, value)?;
    file.write_all(b"\n")?;
    file.sync_all()?;

    #[cfg(target_os = "windows")]
    {
        use std::os::windows::ffi::OsStrExt;
        use windows_sys::Win32::Storage::FileSystem::{
            MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH,
        };
        let source: Vec<u16> = temporary
            .as_os_str()
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();
        let destination: Vec<u16> = path
            .as_os_str()
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();
        if unsafe {
            MoveFileExW(
                source.as_ptr(),
                destination.as_ptr(),
                MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
            )
        } == 0
        {
            let error = io::Error::last_os_error();
            let _ = fs::remove_file(&temporary);
            return Err(error);
        }
    }
    #[cfg(not(target_os = "windows"))]
    fs::rename(&temporary, path)?;
    Ok(())
}

fn clear_snapshot(path: &Path) -> io::Result<()> {
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error),
    }
}

fn current_epoch_ms() -> Result<u128, String> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_millis())
        .map_err(|error| error.to_string())
}

fn read_pending_command(path: &Path) -> io::Result<Option<PendingCommand>> {
    let metadata = match fs::metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(error),
    };
    if metadata.len() == 0 || metadata.len() > 4 * 1024 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "pending command size is outside the allowed range",
        ));
    }
    let command: PendingCommand = serde_json::from_reader(File::open(path)?)?;
    let now = current_epoch_ms().map_err(io::Error::other)?;
    let valid = command.version == PROTOCOL_VERSION
        && matches!(command.r#type.as_str(), "activate-tab" | "close-tab")
        && !command.request_id.is_empty()
        && command.request_id.len() <= 128
        && command.tab_id <= i64::MAX as u64
        && validate_tab(&ActiveTab {
            id: command.tab_id,
            window_id: 0,
            domain: Url::parse(&command.expected_url)
                .ok()
                .and_then(|url| url.host_str().map(str::to_owned))
                .unwrap_or_default()
                .trim_start_matches("www.")
                .to_string(),
            url: command.expected_url.clone(),
            title: String::new(),
        })
        .is_ok()
        && command.issued_at_epoch_ms <= now.saturating_add(2_000)
        && now.saturating_sub(command.issued_at_epoch_ms) <= 10_000;
    if !valid {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "pending command failed validation",
        ));
    }
    Ok(Some(command))
}

fn handle_message(paths: &BridgePaths, raw: &[u8], last_sequence: &mut u64) -> Ack {
    let parsed = serde_json::from_slice::<IncomingMessage>(raw);
    let sequence = match &parsed {
        Ok(IncomingMessage::ActiveTab { sequence, .. })
        | Ok(IncomingMessage::ActiveTabCleared { sequence, .. }) => *sequence,
        Ok(IncomingMessage::CommandResult { .. }) => 0,
        Err(_) => 0,
    };
    let result = match parsed {
        Ok(IncomingMessage::ActiveTab {
            version,
            sequence,
            observed_at,
            browser_family,
            tab,
        }) => {
            if version != PROTOCOL_VERSION {
                Err("unsupported protocol version".into())
            } else if sequence <= *last_sequence {
                Err("stale sequence".into())
            } else if observed_at.len() > 64 {
                Err("invalid observation timestamp".into())
            } else {
                validate_tab(&tab).and_then(|()| {
                    let received_at_epoch_ms = current_epoch_ms()?;
                    write_json_atomic(
                        &paths.snapshot,
                        &StoredSnapshot {
                            version,
                            sequence,
                            observed_at: &observed_at,
                            received_at_epoch_ms,
                            browser_family,
                            tab: &tab,
                        },
                    )
                    .map_err(|error| error.to_string())
                })
            }
        }
        Ok(IncomingMessage::ActiveTabCleared {
            version,
            sequence,
            observed_at,
            reason,
        }) => {
            if version != PROTOCOL_VERSION {
                Err("unsupported protocol version".into())
            } else if sequence <= *last_sequence {
                Err("stale sequence".into())
            } else if observed_at.len() > 64 || reason.len() > 64 {
                Err("invalid clear metadata bounds".into())
            } else {
                clear_snapshot(&paths.snapshot).map_err(|error| error.to_string())
            }
        }
        Ok(IncomingMessage::CommandResult {
            version,
            request_id,
            ok,
            error,
        }) => {
            if version != PROTOCOL_VERSION
                || request_id.is_empty()
                || request_id.len() > 128
                || error.as_ref().is_some_and(|value| value.len() > 128)
            {
                Err("invalid command result".into())
            } else {
                (|| -> Result<(), String> {
                    let pending = read_pending_command(&paths.pending_command)
                        .map_err(|read_error| read_error.to_string())?
                        .ok_or_else(|| "command result has no pending request".to_string())?;
                    if pending.request_id != request_id {
                        return Err("command result request does not match".into());
                    }
                    let received_at_epoch_ms = current_epoch_ms()?;
                    write_json_atomic(
                        &paths.command_result,
                        &StoredCommandResult {
                            version,
                            request_id: &request_id,
                            ok,
                            error: error.as_deref(),
                            received_at_epoch_ms,
                        },
                    )
                    .and_then(|()| {
                        fs::remove_file(&paths.pending_command).or_else(|remove_error| {
                            if remove_error.kind() == io::ErrorKind::NotFound {
                                Ok(())
                            } else {
                                Err(remove_error)
                            }
                        })
                    })
                    .map_err(|write_error| write_error.to_string())
                })()
            }
        }
        Err(error) => Err(format!("invalid message: {error}")),
    };

    if result.is_ok() && sequence > 0 {
        *last_sequence = sequence;
    }
    Ack {
        version: PROTOCOL_VERSION,
        r#type: "ack",
        sequence,
        ok: result.is_ok(),
        error: result.err(),
    }
}

fn read_frame(input: &mut impl Read) -> io::Result<Option<Vec<u8>>> {
    let mut size_bytes = [0_u8; 4];
    match input.read_exact(&mut size_bytes) {
        Ok(()) => {}
        Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => return Ok(None),
        Err(error) => return Err(error),
    }
    let size = u32::from_le_bytes(size_bytes) as usize;
    if size == 0 || size > MAX_MESSAGE_BYTES {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "native message size is outside the allowed range",
        ));
    }
    let mut payload = vec![0_u8; size];
    input.read_exact(&mut payload)?;
    Ok(Some(payload))
}

fn write_frame(output: &mut impl Write, value: &impl Serialize) -> io::Result<()> {
    let payload = serde_json::to_vec(value)?;
    let size = u32::try_from(payload.len())
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "response is too large"))?;
    output.write_all(&size.to_le_bytes())?;
    output.write_all(&payload)?;
    output.flush()
}

fn run() -> io::Result<()> {
    let paths = bridge_paths()?;
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    let mut last_sequence = 0;
    let mut last_dispatched_request_id: Option<String> = None;
    while let Some(payload) = read_frame(&mut input)? {
        let ack = handle_message(&paths, &payload, &mut last_sequence);
        write_frame(&mut output, &ack)?;
        match read_pending_command(&paths.pending_command) {
            Ok(Some(command))
                if last_dispatched_request_id.as_deref() != Some(&command.request_id) =>
            {
                write_frame(&mut output, &command)?;
                last_dispatched_request_id = Some(command.request_id);
            }
            Ok(_) => {}
            Err(error) => eprintln!("Ignoring invalid pending browser command: {error}"),
        }
    }
    clear_snapshot(&paths.snapshot)
}

/// Linux native messaging registration. The host knows its own absolute path,
/// which a static manifest cannot: browsers require it and there is no Linux
/// installer yet. Registration is explicit rather than done at every launch so
/// writing into browser config directories stays a user-initiated action.
#[cfg(target_os = "linux")]
mod linux_manifests {
    use super::{write_json_atomic, xdg_base_home};
    use serde::Serialize;
    use std::{env, ffi::OsStr, fs, io, path::PathBuf};

    const HOST_NAME: &str = "so.drifty.browser_bridge";
    const DESCRIPTION: &str = "Drifty local browser activity bridge";
    const FIREFOX_EXTENSION_ID: &str = "browser-bridge@drifty.so";
    /// Derived from the public `key` in extensions/browser-bridge/manifest.json.
    /// Keep both in sync: the ID is fixed so an unpacked build has a stable
    /// origin in the native messaging manifests.
    const CHROME_EXTENSION_ORIGIN: &str = "chrome-extension://ckicgbfoifnogcffhhokpfkbmfkadaah/";

    #[derive(Clone, Copy)]
    enum Browser {
        Firefox,
        Chrome,
        Chromium,
        Brave,
    }

    impl Browser {
        const ALL: [Self; 4] = [Self::Firefox, Self::Chrome, Self::Chromium, Self::Brave];

        /// Per-user manifest location below the browser's config root. Firefox
        /// and its forks (including Zen) share one root at `~/.mozilla`.
        fn browser_directory(self) -> &'static str {
            match self {
                Self::Firefox => "native-messaging-hosts",
                Self::Chrome => "google-chrome/NativeMessagingHosts",
                Self::Chromium => "chromium/NativeMessagingHosts",
                Self::Brave => "BraveSoftware/Brave-Browser/NativeMessagingHosts",
            }
        }
    }

    #[derive(Serialize)]
    #[serde(rename_all = "camelCase")]
    struct Manifest<'a> {
        name: &'static str,
        description: &'static str,
        path: &'a std::path::Path,
        #[serde(rename = "type")]
        transport: &'static str,
        #[serde(skip_serializing_if = "Option::is_none")]
        allowed_extensions: Option<[&'static str; 1]>,
        #[serde(skip_serializing_if = "Option::is_none")]
        allowed_origins: Option<[&'static str; 1]>,
    }

    fn manifest(host: &std::path::Path, browser: Browser) -> Manifest<'_> {
        let (allowed_extensions, allowed_origins) = match browser {
            Browser::Firefox => (Some([FIREFOX_EXTENSION_ID]), None),
            Browser::Chrome | Browser::Chromium | Browser::Brave => {
                (None, Some([CHROME_EXTENSION_ORIGIN]))
            }
        };
        Manifest {
            name: HOST_NAME,
            description: DESCRIPTION,
            path: host,
            transport: "stdio",
            allowed_extensions,
            allowed_origins,
        }
    }

    fn manifest_path_in(root: &std::path::Path, browser: Browser) -> PathBuf {
        root.join(browser.browser_directory())
            .join(format!("{HOST_NAME}.json"))
    }

    fn manifest_path_with_roots(
        browser: Browser,
        xdg_config_home: Option<&OsStr>,
        home: Option<&OsStr>,
    ) -> io::Result<PathBuf> {
        // Firefox still reads `~/.mozilla/native-messaging-hosts` on Linux,
        // including Firefox forks such as Zen that keep a separate profile
        // directory. Chromium products follow XDG instead.
        let root = match browser {
            Browser::Firefox => xdg_base_home(None, home, ".mozilla")?,
            Browser::Chrome | Browser::Chromium | Browser::Brave => {
                xdg_base_home(xdg_config_home, home, ".config")?
            }
        };
        Ok(manifest_path_in(&root, browser))
    }

    fn manifest_path(browser: Browser) -> io::Result<PathBuf> {
        manifest_path_with_roots(
            browser,
            env::var_os("XDG_CONFIG_HOME").as_deref(),
            env::var_os("HOME").as_deref(),
        )
    }

    /// Only a manifest with our name and our absolute executable path counts as
    /// ours. A stale manifest pointing at another build is never overwritten
    /// or deleted: the user can remove it explicitly after reviewing it.
    fn manifest_is_ours(contents: &str, host: &std::path::Path) -> bool {
        let Ok(value) = serde_json::from_str::<serde_json::Value>(contents) else {
            return false;
        };
        let expected_path = host.to_string_lossy();
        value.get("name").and_then(|value| value.as_str()) == Some(HOST_NAME)
            && value.get("path").and_then(|value| value.as_str()) == Some(expected_path.as_ref())
    }

    fn install() -> io::Result<()> {
        let host = env::current_exe()?;
        for browser in Browser::ALL {
            let path = manifest_path(browser)?;
            if let Ok(contents) = fs::read_to_string(&path) {
                if !manifest_is_ours(&contents, &host) {
                    return Err(io::Error::new(
                        io::ErrorKind::AlreadyExists,
                        format!(
                            "a foreign native messaging manifest already exists at {}",
                            path.display()
                        ),
                    ));
                }
            }
            write_json_atomic(&path, &manifest(&host, browser))?;
        }
        Ok(())
    }

    fn uninstall() -> io::Result<()> {
        let host = env::current_exe()?;
        for browser in Browser::ALL {
            let path = manifest_path(browser)?;
            let contents = match fs::read_to_string(&path) {
                Ok(contents) => contents,
                Err(error) if error.kind() == io::ErrorKind::NotFound => continue,
                Err(error) => return Err(error),
            };
            if manifest_is_ours(&contents, &host) {
                fs::remove_file(&path)?;
            }
        }
        Ok(())
    }

    /// `None` means ordinary stdio host invocation: browsers start us without
    /// arguments, so the manifest flags can never collide with browser traffic.
    pub(super) fn maybe_handle(args: impl Iterator<Item = String>) -> Option<Result<(), String>> {
        let args: Vec<String> = args.collect();
        let action = match args.as_slice() {
            [] => return None,
            [flag] if flag == "--install-manifests" => install,
            [flag] if flag == "--uninstall-manifests" => uninstall,
            _ => {
                return Some(Err(
                    "usage: drifty-browser-host [--install-manifests|--uninstall-manifests]"
                        .to_string(),
                ))
            }
        };
        Some(action().map_err(|error| error.to_string()))
    }

    #[cfg(test)]
    mod tests {
        use super::*;
        use std::path::Path;

        #[test]
        fn firefox_manifest_uses_the_firefox_extension_id() {
            let value = serde_json::to_value(manifest(
                Path::new("/opt/drifty-browser-host"),
                Browser::Firefox,
            ))
            .expect("serialize");
            assert_eq!(value["name"], HOST_NAME);
            assert_eq!(value["path"], "/opt/drifty-browser-host");
            assert_eq!(value["type"], "stdio");
            assert_eq!(value["allowedExtensions"][0], FIREFOX_EXTENSION_ID);
            assert!(value.get("allowedOrigins").is_none());
        }

        #[test]
        fn chrome_manifests_use_the_chrome_origin() {
            for browser in [Browser::Chrome, Browser::Chromium, Browser::Brave] {
                let value =
                    serde_json::to_value(manifest(Path::new("/opt/drifty-browser-host"), browser))
                        .expect("serialize");
                assert_eq!(value["allowedOrigins"][0], CHROME_EXTENSION_ORIGIN);
                assert!(value.get("allowedExtensions").is_none());
            }
        }

        #[test]
        fn manifest_dirs_use_the_browser_specific_layout() {
            let home = OsStr::new("/home/qa");
            let xdg = OsStr::new("/home/qa/custom-config");
            let file = "so.drifty.browser_bridge.json";
            // Firefox and Zen ignore XDG_CONFIG_HOME for native messaging.
            assert_eq!(
                manifest_path_with_roots(Browser::Firefox, Some(xdg), Some(home)).expect("path"),
                Path::new("/home/qa/.mozilla/native-messaging-hosts").join(file)
            );
            assert_eq!(
                manifest_path_with_roots(Browser::Chrome, Some(xdg), Some(home)).expect("path"),
                Path::new("/home/qa/custom-config/google-chrome/NativeMessagingHosts").join(file)
            );
            assert_eq!(
                manifest_path_with_roots(Browser::Chromium, Some(xdg), Some(home)).expect("path"),
                Path::new("/home/qa/custom-config/chromium/NativeMessagingHosts").join(file)
            );
            assert_eq!(
                manifest_path_with_roots(Browser::Brave, Some(xdg), Some(home)).expect("path"),
                Path::new(
                    "/home/qa/custom-config/BraveSoftware/Brave-Browser/NativeMessagingHosts"
                )
                .join(file)
            );
        }

        #[test]
        fn ownership_check_rejects_foreign_and_unreadable_manifests() {
            let host = Path::new("/opt/drifty-browser-host");
            let ours =
                serde_json::to_string(&manifest(host, Browser::Firefox)).expect("serialize");
            assert!(manifest_is_ours(&ours, host));
            let foreign = ours.replace("/opt/drifty-browser-host", "/opt/other/host");
            assert!(!manifest_is_ours(&foreign, host));
            assert!(!manifest_is_ours("not json", host));
            assert!(!manifest_is_ours("{\"name\":\"so.drifty.browser_bridge\"}", host));
        }

        #[test]
        fn only_manifest_flags_are_treated_as_commands() {
            assert!(maybe_handle(std::iter::empty()).is_none());
            assert!(maybe_handle(["active-tab".to_string()].into_iter()).is_some());
        }
    }
}

fn main() {
    #[cfg(target_os = "linux")]
    if let Some(result) = linux_manifests::maybe_handle(env::args().skip(1)) {
        if let Err(error) = result {
            eprintln!("Drifty Browser Bridge manifest command failed: {error}");
            std::process::exit(1);
        }
        return;
    }
    if let Err(error) = run() {
        eprintln!("Drifty Browser Bridge host failed: {error}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_paths(directory: &Path) -> BridgePaths {
        BridgePaths {
            snapshot: directory.join("active-tab.json"),
            pending_command: directory.join("pending-command.json"),
            command_result: directory.join("command-result.json"),
        }
    }

    #[cfg(unix)]
    #[test]
    fn xdg_base_home_prefers_an_absolute_explicit_value() {
        assert_eq!(
            xdg_base_home(
                Some(OsStr::new("/tmp/drifty-state")),
                Some(OsStr::new("/home/qa")),
                ".local/state"
            )
            .expect("absolute XDG value"),
            Path::new("/tmp/drifty-state")
        );
    }

    #[cfg(unix)]
    #[test]
    fn xdg_base_home_falls_back_for_a_relative_explicit_value() {
        assert_eq!(
            xdg_base_home(
                Some(OsStr::new("relative-state")),
                Some(OsStr::new("/home/qa")),
                ".local/state"
            )
            .expect("HOME fallback"),
            Path::new("/home/qa/.local/state")
        );
    }

    #[cfg(unix)]
    #[test]
    fn xdg_base_home_requires_an_absolute_home() {
        assert!(xdg_base_home(None, None, ".local/state").is_err());
        assert!(xdg_base_home(None, Some(OsStr::new("relative-home")), ".local/state").is_err());
    }

    fn active_message(sequence: u64, url: &str, domain: &str) -> Vec<u8> {
        serde_json::to_vec(&serde_json::json!({
            "version": 1,
            "type": "active-tab",
            "sequence": sequence,
            "observedAt": "2026-09-04T10:00:00.000Z",
            "browserFamily": "firefox",
            "tab": {
                "id": 17,
                "windowId": 3,
                "url": url,
                "domain": domain,
                "title": "Example"
            }
        }))
        .expect("serialize")
    }

    #[test]
    fn stores_a_valid_tab_and_rejects_replay() {
        let directory = tempfile::tempdir().expect("temp dir");
        let paths = test_paths(directory.path());
        let mut sequence = 0;
        let accepted = handle_message(
            &paths,
            &active_message(2, "https://www.example.com/docs", "example.com"),
            &mut sequence,
        );
        assert!(accepted.ok);
        assert_eq!(sequence, 2);
        assert!(paths.snapshot.exists());

        let replay = handle_message(
            &paths,
            &active_message(2, "https://example.com/changed", "example.com"),
            &mut sequence,
        );
        assert!(!replay.ok);
        assert_eq!(sequence, 2);
    }

    #[test]
    fn rejects_a_domain_that_does_not_match_the_url() {
        let directory = tempfile::tempdir().expect("temp dir");
        let paths = test_paths(directory.path());
        let mut sequence = 0;
        let ack = handle_message(
            &paths,
            &active_message(1, "https://example.com/", "attacker.test"),
            &mut sequence,
        );
        assert!(!ack.ok);
        assert!(!paths.snapshot.exists());
    }

    #[test]
    fn stores_a_command_result_and_removes_the_matching_pending_command() {
        let directory = tempfile::tempdir().expect("temp dir");
        let paths = test_paths(directory.path());
        fs::write(
            &paths.pending_command,
            serde_json::to_vec(&serde_json::json!({
                "version": 1,
                "type": "close-tab",
                "requestId": "request-1",
                "tabId": 17,
                "expectedUrl": "https://example.com/",
                "issuedAtEpochMs": current_epoch_ms().expect("clock")
            }))
            .expect("serialize pending command"),
        )
        .expect("pending command");
        let mut sequence = 9;
        let ack = handle_message(
            &paths,
            &serde_json::to_vec(&serde_json::json!({
                "version": 1,
                "type": "command-result",
                "requestId": "request-1",
                "ok": true
            }))
            .expect("serialize"),
            &mut sequence,
        );
        assert!(ack.ok);
        assert_eq!(sequence, 9);
        assert!(!paths.pending_command.exists());
        let result: serde_json::Value = serde_json::from_slice(
            &fs::read(&paths.command_result).expect("stored command result"),
        )
        .expect("parse stored command result");
        assert_eq!(result["requestId"], "request-1");
        assert_eq!(result["ok"], true);
    }

    #[test]
    fn native_frames_are_little_endian_length_prefixed_json() {
        let ack = Ack {
            version: 1,
            r#type: "ack",
            sequence: 8,
            ok: true,
            error: None,
        };
        let mut encoded = Vec::new();
        write_frame(&mut encoded, &ack).expect("encode");
        let expected_size = u32::from_le_bytes(encoded[..4].try_into().expect("prefix"));
        assert_eq!(expected_size as usize, encoded.len() - 4);
        let mut cursor = io::Cursor::new(encoded);
        assert!(read_frame(&mut cursor).expect("read").is_some());
    }
}
