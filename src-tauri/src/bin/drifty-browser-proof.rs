//! Prove that a bridge tab URL belongs to the focused Linux window.
//!
//! Native messaging v1 messages carry a browser family and an extension-local
//! window ID. Neither identifies the OS foreground window, so accepting a URL
//! on family alone lets another same-family browser inherit a recent tab. This
//! tool requires three independent facts to agree before it emits a site:
//!
//! 1. the focused Hyprland window's class and its `/proc/<pid>/exe` resolve to
//!    the same browser family as the bridge message;
//! 2. the bridge tab title is the window title with only a browser product
//!    suffix removed (browsers derive their window title from the active tab);
//! 3. the bridge message is fresh and its URL/domain agree with each other.
//!
//! Without all three it prints `"browser": null` and a reason. No raw window
//! title or URL is included in the failure reason.

use serde::{Deserialize, Serialize};
use std::{
    env,
    ffi::OsStr,
    fs,
    io::{Read, Write},
    os::unix::net::UnixStream,
    path::{Path, PathBuf},
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use url::Url;

const PROTOCOL_VERSION: u8 = 1;
const MAX_SNAPSHOT_BYTES: usize = 32 * 1024;
const MAX_IPC_BYTES: usize = 64 * 1024;
const MAX_AGE_MS: u128 = 5_000;
const MAX_FUTURE_MS: u128 = 1_000;
const MAX_TITLE_BYTES: usize = 512;
const IPC_TIMEOUT: Duration = Duration::from_secs(1);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Family {
    Chromium,
    Firefox,
}

#[derive(Clone, Copy, Debug)]
struct Product {
    class_names: &'static [&'static str],
    exe_names: &'static [&'static str],
    display_name: &'static str,
    family: Family,
    /// Exact suffixes a browser appends to the active tab title on Linux.
    title_suffixes: &'static [&'static str],
}

/// Only classes this repository already recognises as browsers. An unknown
/// class is never guessed from a window title.
const PRODUCTS: &[Product] = &[
    Product {
        class_names: &["firefox", "firefox-esr", "firefoxdeveloperedition"],
        exe_names: &["firefox", "firefox-bin"],
        display_name: "Firefox",
        family: Family::Firefox,
        title_suffixes: &["Mozilla Firefox", "Firefox"],
    },
    Product {
        class_names: &["librewolf"],
        exe_names: &["librewolf"],
        display_name: "LibreWolf",
        family: Family::Firefox,
        title_suffixes: &["LibreWolf"],
    },
    Product {
        class_names: &["floorp"],
        exe_names: &["floorp", "floorp-bin"],
        display_name: "Floorp",
        family: Family::Firefox,
        title_suffixes: &["Floorp"],
    },
    Product {
        class_names: &["waterfox"],
        exe_names: &["waterfox"],
        display_name: "Waterfox",
        family: Family::Firefox,
        title_suffixes: &["Waterfox"],
    },
    Product {
        class_names: &["zen", "zen-browser"],
        exe_names: &["zen", "zen-bin"],
        display_name: "Zen",
        family: Family::Firefox,
        title_suffixes: &["Zen Browser", "Zen"],
    },
    Product {
        class_names: &[
            "google-chrome",
            "google-chrome-stable",
            "google-chrome-beta",
            "google-chrome-dev",
        ],
        exe_names: &["chrome", "google-chrome"],
        display_name: "Google Chrome",
        family: Family::Chromium,
        title_suffixes: &["Google Chrome"],
    },
    Product {
        class_names: &["chromium", "chromium-browser"],
        exe_names: &["chromium", "chromium-browser", "chrome"],
        display_name: "Chromium",
        family: Family::Chromium,
        title_suffixes: &["Chromium"],
    },
    Product {
        class_names: &["brave-browser", "brave"],
        exe_names: &["brave-browser", "brave"],
        display_name: "Brave Browser",
        family: Family::Chromium,
        title_suffixes: &["Brave Browser", "Brave"],
    },
    Product {
        class_names: &["microsoft-edge", "microsoft-edge-stable"],
        exe_names: &["msedge", "microsoft-edge"],
        display_name: "Microsoft Edge",
        family: Family::Chromium,
        title_suffixes: &["Microsoft Edge"],
    },
    Product {
        class_names: &["vivaldi", "vivaldi-stable"],
        exe_names: &["vivaldi", "vivaldi-bin"],
        display_name: "Vivaldi",
        family: Family::Chromium,
        title_suffixes: &["Vivaldi"],
    },
    Product {
        class_names: &["opera", "opera-stable"],
        exe_names: &["opera"],
        display_name: "Opera",
        family: Family::Chromium,
        title_suffixes: &["Opera"],
    },
    Product {
        class_names: &["whale"],
        exe_names: &["whale"],
        display_name: "Whale",
        family: Family::Chromium,
        title_suffixes: &["Whale"],
    },
];

fn product_from_class(class: &str) -> Option<&'static Product> {
    let value = class.trim().to_lowercase();
    PRODUCTS
        .iter()
        .find(|product| product.class_names.contains(&value.as_str()))
}

fn product_from_exe_name(exe_name: &str) -> Option<&'static Product> {
    let value = exe_name.trim().to_lowercase();
    PRODUCTS
        .iter()
        .find(|product| product.exe_names.contains(&value.as_str()))
}

fn exe_name(pid: u32) -> Option<String> {
    let target = fs::read_link(format!("/proc/{pid}/exe")).ok()?;
    let name = target.file_name()?.to_string_lossy().into_owned();
    (name.len() <= 128).then_some(name)
}

#[derive(Clone, Debug)]
struct FocusedWindow {
    class: String,
    title: Option<String>,
    pid: Option<u32>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct HyprWindow {
    #[serde(default)]
    class: Option<String>,
    #[serde(default, rename = "initialClass")]
    initial_class: Option<String>,
    #[serde(default)]
    title: Option<String>,
    #[serde(default)]
    pid: Option<u32>,
}

fn clean_text(value: Option<String>, max_bytes: usize) -> Option<String> {
    let text = value?.trim().to_string();
    (!text.is_empty() && text.len() <= max_bytes).then_some(text)
}

fn parse_hypr_window(raw: &str) -> Result<FocusedWindow, &'static str> {
    let value: HyprWindow =
        serde_json::from_str(raw).map_err(|_| "Hyprland returned unreadable JSON.")?;
    let class = clean_text(value.class.or(value.initial_class), 253)
        .ok_or("Hyprland reported no readable active window class.")?;
    let title = clean_text(value.title, MAX_TITLE_BYTES);
    let pid = value.pid.filter(|pid| *pid > 1);
    Ok(FocusedWindow { class, title, pid })
}

fn hyprland_socket() -> Result<PathBuf, &'static str> {
    let signature = env::var_os("HYPRLAND_INSTANCE_SIGNATURE")
        .ok_or("HYPRLAND_INSTANCE_SIGNATURE is not set.")?;
    if signature.is_empty() {
        return Err("HYPRLAND_INSTANCE_SIGNATURE is empty.");
    }
    let runtime = env::var_os("XDG_RUNTIME_DIR").ok_or("XDG_RUNTIME_DIR is not set.")?;
    let path = Path::new(&runtime)
        .join("hypr")
        .join(Path::new(&signature))
        .join(".socket.sock");
    if !path.is_absolute() {
        return Err("The Hyprland runtime directory is not absolute.");
    }
    Ok(path)
}

fn read_hyprland_window() -> Result<FocusedWindow, String> {
    let socket = hyprland_socket().map_err(str::to_string)?;
    let mut stream = UnixStream::connect(&socket)
        .map_err(|_| "The Hyprland IPC socket is unavailable.".to_string())?;
    stream
        .set_read_timeout(Some(IPC_TIMEOUT))
        .map_err(|_| "Could not set the Hyprland IPC timeout.".to_string())?;
    stream
        .set_write_timeout(Some(IPC_TIMEOUT))
        .map_err(|_| "Could not set the Hyprland IPC timeout.".to_string())?;
    stream
        .write_all(b"j/activewindow")
        .map_err(|_| "The Hyprland IPC write failed.".to_string())?;
    stream
        .shutdown(std::net::Shutdown::Write)
        .map_err(|_| "The Hyprland IPC write failed.".to_string())?;
    let mut buffer = Vec::new();
    stream
        .take(MAX_IPC_BYTES as u64)
        .read_to_end(&mut buffer)
        .map_err(|_| "The Hyprland IPC read failed.".to_string())?;
    let raw =
        String::from_utf8(buffer).map_err(|_| "Hyprland returned non-UTF-8 JSON.".to_string())?;
    parse_hypr_window(&raw).map_err(str::to_string)
}

/// XDG base directory lookup: an absolute explicit value wins, otherwise
/// $HOME/fallback. Mirrors the browser host and the Python reader.
fn xdg_base_home(
    explicit: Option<&OsStr>,
    home: Option<&OsStr>,
    fallback: &str,
) -> Option<PathBuf> {
    if let Some(path) = explicit
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
    {
        return Some(path);
    }
    let home = PathBuf::from(home?);
    home.is_absolute().then(|| home.join(fallback))
}

fn snapshot_path() -> Option<PathBuf> {
    if let Some(value) = env::var_os("DRIFTY_BROWSER_BRIDGE_DIR") {
        return Some(PathBuf::from(value).join("active-tab.json"));
    }
    xdg_base_home(
        env::var_os("XDG_STATE_HOME").as_deref(),
        env::var_os("HOME").as_deref(),
        ".local/state",
    )
    .map(|root| {
        root.join("drifty")
            .join("browser-bridge")
            .join("active-tab.json")
    })
}

#[derive(Debug, Deserialize)]
struct BridgeSnapshot {
    version: u8,
    #[serde(rename = "receivedAtEpochMs")]
    received_at_epoch_ms: u128,
    #[serde(rename = "browserFamily")]
    browser_family: String,
    tab: BridgeTab,
}

#[derive(Debug, Deserialize)]
struct BridgeTab {
    url: String,
    domain: String,
    title: String,
}

fn read_snapshot(path: &Path) -> Result<BridgeSnapshot, &'static str> {
    let metadata = fs::metadata(path).map_err(|_| "No fresh bridge tab is available.")?;
    if !metadata.is_file() || metadata.len() as usize > MAX_SNAPSHOT_BYTES {
        return Err("No fresh bridge tab is available.");
    }
    let raw = fs::read_to_string(path).map_err(|_| "No fresh bridge tab is available.")?;
    serde_json::from_str(&raw).map_err(|_| "No fresh bridge tab is available.")
}

fn now_epoch_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_millis())
        .unwrap_or(0)
}

fn normalize_title(value: &str) -> String {
    value
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

/// Browsers set their OS window title to the active tab title plus a known
/// product suffix. Accept only that exact relationship; a substring match
/// would let a similarly titled tab prove another window's URL.
fn title_proves_tab(window_title: &str, tab_title: &str, product: &Product) -> bool {
    if tab_title.trim().is_empty() || tab_title.len() > MAX_TITLE_BYTES {
        return false;
    }
    let window = normalize_title(window_title);
    let tab = normalize_title(tab_title);
    if window == tab {
        return true;
    }
    for separator in [" - ", " — ", " – "] {
        for suffix in product.title_suffixes {
            if window == format!("{tab}{separator}{}", normalize_title(suffix)) {
                return true;
            }
        }
    }
    false
}

fn normalize_domain(url: &str) -> Result<String, ()> {
    let parsed = Url::parse(url).map_err(|_| ())?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return Err(());
    }
    let host = parsed.host_str().ok_or(())?;
    Ok(host
        .to_lowercase()
        .strip_prefix("www.")
        .unwrap_or(&host.to_lowercase())
        .to_string())
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct BrowserProof {
    browser_name: &'static str,
    site_domain: String,
    site_title: String,
    site_url: String,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct WindowOutput<'a> {
    class: &'a str,
    title: Option<&'a str>,
    pid: Option<u32>,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct Output<'a> {
    window: WindowOutput<'a>,
    browser: Option<BrowserProof>,
    error: Option<String>,
}

fn prove<F>(
    window: &FocusedWindow,
    snapshot: &BridgeSnapshot,
    now_ms: u128,
    resolve_exe: F,
) -> Result<BrowserProof, &'static str>
where
    F: Fn(u32) -> Option<String>,
{
    if snapshot.version != PROTOCOL_VERSION {
        return Err("The bridge message version is unsupported.");
    }
    let age = now_ms.saturating_sub(snapshot.received_at_epoch_ms);
    let future = snapshot.received_at_epoch_ms.saturating_sub(now_ms);
    if age > MAX_AGE_MS || future > MAX_FUTURE_MS {
        return Err("No fresh bridge tab is available.");
    }
    if snapshot.tab.url.len() > 8192
        || snapshot.tab.domain.is_empty()
        || snapshot.tab.domain.len() > 253
        || snapshot.tab.title.is_empty()
        || snapshot.tab.title.len() > MAX_TITLE_BYTES
    {
        return Err("The bridge tab metadata is invalid.");
    }
    let family = match snapshot.browser_family.as_str() {
        "chromium" => Family::Chromium,
        "firefox" => Family::Firefox,
        _ => return Err("The bridge browser family is unknown."),
    };
    let product =
        product_from_class(&window.class).ok_or("The focused window is not a known browser.")?;
    let pid = window
        .pid
        .ok_or("The focused window has no process identity.")?;
    let exe = resolve_exe(pid).ok_or("The focused browser process cannot be identified.")?;
    let exe_product =
        product_from_exe_name(&exe).ok_or("The focused process is not a known browser.")?;
    if product.family != family || exe_product.family != family {
        return Err("The focused browser family does not match the bridge message.");
    }
    let title = window
        .title
        .as_deref()
        .ok_or("The focused window has no readable title.")?;
    if !title_proves_tab(title, &snapshot.tab.title, product) {
        return Err("The focused window title does not prove the bridge tab.");
    }
    let domain =
        normalize_domain(&snapshot.tab.url).map_err(|_| "The bridge tab URL is invalid.")?;
    if domain != snapshot.tab.domain.to_lowercase() {
        return Err("The bridge tab domain does not match its URL.");
    }
    Ok(BrowserProof {
        browser_name: product.display_name,
        site_domain: domain,
        site_title: snapshot.tab.title.clone(),
        site_url: snapshot.tab.url.clone(),
    })
}

struct Arguments {
    window: Option<FocusedWindow>,
    bridge_dir: Option<PathBuf>,
}

fn parse_arguments() -> Result<Arguments, String> {
    let mut args = env::args_os().skip(1);
    let mut window_class = None;
    let mut window_title = None;
    let mut window_pid = None;
    let mut bridge_dir = None;
    while let Some(flag) = args.next() {
        match flag.to_str() {
            Some("--class") => window_class = args.next().map(|v| v.to_string_lossy().into_owned()),
            Some("--title") => window_title = args.next().map(|v| v.to_string_lossy().into_owned()),
            Some("--pid") => {
                let value = args.next().ok_or("--pid needs a value.")?;
                window_pid = value
                    .to_str()
                    .and_then(|value| value.parse::<u32>().ok())
                    .filter(|pid| *pid > 1);
            }
            Some("--bridge-dir") => bridge_dir = args.next().map(PathBuf::from),
            _ => {
                return Err(
                    "usage: drifty-browser-proof [--bridge-dir DIR] [--class C --title T --pid N]"
                        .into(),
                )
            }
        }
    }
    let window = match (window_class, window_title, window_pid) {
        (None, None, None) => None,
        (Some(class), Some(title), Some(pid)) => Some(FocusedWindow {
            class,
            title: clean_text(Some(title), MAX_TITLE_BYTES),
            pid: Some(pid),
        }),
        _ => return Err("--class, --title and --pid must be supplied together.".into()),
    };
    Ok(Arguments { window, bridge_dir })
}

fn run() -> Result<(), String> {
    let args = parse_arguments()?;
    let window = match args.window {
        Some(window) => window,
        None => read_hyprland_window()?,
    };
    let path = args
        .bridge_dir
        .map(|dir| dir.join("active-tab.json"))
        .or_else(snapshot_path);
    let proof = match path {
        Some(path) => match read_snapshot(&path) {
            Ok(snapshot) => {
                prove(&window, &snapshot, now_epoch_ms(), exe_name).map_err(str::to_string)
            }
            Err(reason) => Err(reason.to_string()),
        },
        None => Err("No bridge directory is configured.".to_string()),
    };
    let error = proof.as_ref().err().cloned();
    let output = Output {
        window: WindowOutput {
            class: &window.class,
            title: window.title.as_deref(),
            pid: window.pid,
        },
        browser: proof.ok(),
        error,
    };
    println!(
        "{}",
        serde_json::to_string(&output).map_err(|_| "Could not encode the result.".to_string())?
    );
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("Drifty browser proof failed: {error}");
        std::process::exit(2);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn window(class: &str, title: &str, pid: u32) -> FocusedWindow {
        FocusedWindow {
            class: class.to_string(),
            title: Some(title.to_string()),
            pid: Some(pid),
        }
    }

    fn snapshot(
        family: &str,
        title: &str,
        url: &str,
        domain: &str,
        age_ms: u128,
    ) -> BridgeSnapshot {
        BridgeSnapshot {
            version: 1,
            received_at_epoch_ms: 10_000_000u128 - age_ms.min(10_000),
            browser_family: family.to_string(),
            tab: BridgeTab {
                url: url.to_string(),
                domain: domain.to_string(),
                title: title.to_string(),
            },
        }
    }

    // Tests use synthetic PIDs, so the /proc lookup is replaced with the exe
    // the fake window would have. The production call passes the real reader.
    fn prove(
        window: &FocusedWindow,
        snapshot: &BridgeSnapshot,
        now_ms: u128,
    ) -> Result<BrowserProof, &'static str> {
        let exe = if product_from_class(&window.class).map(|product| product.family)
            == Some(Family::Chromium)
        {
            "chrome"
        } else {
            "firefox"
        };
        super::prove(window, snapshot, now_ms, |_| Some(exe.to_string()))
    }

    #[test]
    fn proves_a_chrome_window_title_from_the_active_tab() {
        let proof = prove(
            &window(
                "google-chrome-stable",
                "Example Docs - Google Chrome",
                1_234,
            ),
            &snapshot(
                "chromium",
                "Example Docs",
                "https://www.example.com/docs?q=1",
                "example.com",
                1_000,
            ),
            10_000_000,
        )
        .expect("proof");
        assert_eq!(proof.browser_name, "Google Chrome");
        assert_eq!(proof.site_domain, "example.com");
        assert_eq!(proof.site_url, "https://www.example.com/docs?q=1");
        assert_eq!(proof.site_title, "Example Docs");
    }

    #[test]
    fn proves_a_firefox_window_title_with_an_em_dash_suffix() {
        let proof = prove(
            &window("firefox", "Example Docs — Mozilla Firefox", 1_235),
            &snapshot(
                "firefox",
                "Example Docs",
                "https://example.org/a",
                "example.org",
                0,
            ),
            10_000_000,
        )
        .expect("proof");
        assert_eq!(proof.browser_name, "Firefox");
    }

    #[test]
    fn rejects_a_family_mismatch_even_with_a_matching_title() {
        let result = prove(
            &window("google-chrome", "Example Docs - Google Chrome", 1_234),
            &snapshot(
                "firefox",
                "Example Docs",
                "https://example.com",
                "example.com",
                0,
            ),
            10_000_000,
        );
        assert!(result.is_err());
    }

    #[test]
    fn rejects_a_title_that_is_only_a_prefix() {
        let result = prove(
            &window("firefox", "Example Docs - Extra — Mozilla Firefox", 1_235),
            &snapshot(
                "firefox",
                "Example Docs",
                "https://example.com",
                "example.com",
                0,
            ),
            10_000_000,
        );
        assert!(result.is_err());
    }

    #[test]
    fn rejects_a_stale_or_future_snapshot() {
        let stale = snapshot(
            "firefox",
            "Docs — Mozilla Firefox",
            "https://example.com",
            "example.com",
            6_000,
        );
        assert!(prove(
            &window("firefox", "Docs — Mozilla Firefox", 1_235),
            &stale,
            10_000_000
        )
        .is_err());
        let future = BridgeSnapshot {
            received_at_epoch_ms: 10_000_000 + 2_000,
            ..snapshot(
                "firefox",
                "Docs — Mozilla Firefox",
                "https://example.com",
                "example.com",
                0,
            )
        };
        assert!(prove(
            &window("firefox", "Docs — Mozilla Firefox", 1_235),
            &future,
            10_000_000
        )
        .is_err());
    }

    #[test]
    fn rejects_a_domain_that_disagrees_with_the_url() {
        let result = prove(
            &window("firefox", "Docs — Mozilla Firefox", 1_235),
            &snapshot(
                "firefox",
                "Docs",
                "https://example.com/a",
                "other.example",
                0,
            ),
            10_000_000,
        );
        assert!(result.is_err());
    }

    #[test]
    fn rejects_non_http_urls() {
        let result = prove(
            &window("firefox", "Docs — Mozilla Firefox", 1_235),
            &snapshot("firefox", "Docs", "file:///etc/passwd", "etc", 0),
            10_000_000,
        );
        assert!(result.is_err());
    }

    #[test]
    fn rejects_unknown_browser_classes() {
        let result = prove(
            &window("some-app", "Docs — Mozilla Firefox", 1_235),
            &snapshot("firefox", "Docs", "https://example.com", "example.com", 0),
            10_000_000,
        );
        assert!(result.is_err());
    }

    #[test]
    fn parses_a_hyprland_activewindow_object() {
        let parsed = parse_hypr_window(
            r#"{"class":"firefox","initialClass":"firefox","title":"Docs — Mozilla Firefox","pid":1235}"#,
        )
        .expect("parse");
        assert_eq!(parsed.class, "firefox");
        assert_eq!(parsed.title.as_deref(), Some("Docs — Mozilla Firefox"));
        assert_eq!(parsed.pid, Some(1235));
    }

    #[test]
    fn parses_hyprland_null_pid_as_unknown() {
        let parsed =
            parse_hypr_window(r#"{"class":"firefox","title":"Docs","pid":null}"#).expect("parse");
        assert_eq!(parsed.pid, None);
    }

    #[test]
    fn rejects_an_unreadable_hyprland_object() {
        assert!(parse_hypr_window("{}").is_err());
        assert!(parse_hypr_window("not json").is_err());
    }

    #[test]
    fn resolves_xdg_base_directories_with_the_absolute_rule() {
        assert_eq!(
            xdg_base_home(
                Some(OsStr::new("/tmp/state")),
                Some(OsStr::new("/home/qa")),
                ".local/state"
            ),
            Some(PathBuf::from("/tmp/state"))
        );
        assert_eq!(
            xdg_base_home(
                Some(OsStr::new("relative")),
                Some(OsStr::new("/home/qa")),
                ".local/state"
            ),
            Some(PathBuf::from("/home/qa/.local/state"))
        );
        assert_eq!(
            xdg_base_home(None, Some(OsStr::new("relative")), ".local/state"),
            None
        );
    }

    #[test]
    fn normalizes_domains_without_the_www_prefix() {
        assert_eq!(
            normalize_domain("https://www.Example.com/a"),
            Ok("example.com".to_string())
        );
        assert_eq!(
            normalize_domain("http://example.org"),
            Ok("example.org".to_string())
        );
        assert!(normalize_domain("file:///tmp/a").is_err());
    }

    #[test]
    fn title_acceptance_requires_a_complete_product_suffix() {
        let firefox = product_from_class("firefox").expect("product");
        assert!(title_proves_tab("Docs — Mozilla Firefox", "Docs", firefox));
        assert!(title_proves_tab(
            "  docs   —   Mozilla Firefox  ",
            "Docs",
            firefox
        ));
        assert!(!title_proves_tab(
            "Docs and more — Mozilla Firefox",
            "Docs",
            firefox
        ));
        assert!(!title_proves_tab(
            "Something Docs — Mozilla Firefox",
            "Docs",
            firefox
        ));
        assert!(!title_proves_tab(
            "Docs — Something Firefox",
            "Docs",
            firefox
        ));
    }
}
