// The anonymous "app opened" count, with an off switch.
//
// WHAT IS SENT: one event, `app_opened`, at most once per calendar day (UTC) per install, with
// four properties: app version, operating-system name, its major version, CPU architecture.
// NOTHING ELSE: no user id (none exists), no document, no name, no path, no IP-derived location
// (GeoIP is switched off on every event). The only identity is a random install id made on first
// run and kept in `<app data>/usage/state.json`; it does not derive from the machine, the user
// name or any document.
//
// WHEN NOTHING IS SENT: the build carries no analytics key (the placeholder in usage.config.json),
// or the person switched the count off in Settings, or the person has not yet closed the one-time
// first-launch notice ("Got it") that says what is sent: the first count waits for it, on a new
// install and on one that already ran an earlier build (its state file has no `notice_seen`).
// The send runs on its own thread after the window is up, never blocks start-up, and a failure is silent (the day is then not marked, so a
// later launch the same day may try again).
//
// The closed schema (usage/schema.json) is enforced here: an event or property that is not in it
// cannot be built, let alone sent.

use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::Duration;
use tauri::Manager;

const COMPILED: &str = include_str!("../usage.config.json");
pub const SCHEMA_JSON: &str = include_str!("usage/schema.json");
const PLACEHOLDER_PREFIX: &str = "__";

#[derive(Debug, Clone, Deserialize, PartialEq)]
pub struct UsageConfig {
    pub host: String,
    pub api_key: String,
}

impl UsageConfig {
    pub fn parse(text: &str) -> Result<Self, String> {
        serde_json::from_str(text).map_err(|e| format!("usage.config.json: {e}"))
    }
    /// The config compiled into this build. A file that does not parse (a typo in a staged key
    /// file) is "no key": one line on stderr, never a panic.
    pub fn compiled() -> Option<Self> {
        match Self::parse(COMPILED) {
            Ok(c) => Some(c),
            Err(e) => {
                eprintln!("usage count: {e}; this build sends no count");
                None
            }
        }
    }
    pub fn compiled_configured() -> bool {
        Self::parse(COMPILED).map(|c| c.configured()).unwrap_or(false)
    }
    /// A real key only: empty or a `__PLACEHOLDER__` means this build sends nothing, ever.
    pub fn configured(&self) -> bool {
        let k = self.api_key.trim();
        !k.is_empty() && !k.starts_with(PLACEHOLDER_PREFIX) && !self.host.trim().is_empty()
    }
}

// ---- the closed schema -----------------------------------------------------------------------------

#[derive(Debug, Clone, Deserialize)]
struct PropSpec {
    #[serde(rename = "type")]
    ty: String,
    #[serde(default)]
    values: Vec<String>,
    #[serde(default)]
    min: Option<i64>,
    #[serde(default)]
    max: Option<i64>,
    #[serde(default)]
    pattern: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
struct EventSpec {
    properties: BTreeMap<String, PropSpec>,
}

#[derive(Debug, Clone, Deserialize)]
struct SchemaFile {
    events: BTreeMap<String, EventSpec>,
}

pub struct Schema {
    events: BTreeMap<String, EventSpec>,
    patterns: BTreeMap<String, Regex>,
}

impl Schema {
    pub fn load() -> Schema {
        Self::parse(SCHEMA_JSON).expect("usage/schema.json is valid")
    }

    pub fn parse(text: &str) -> Result<Schema, String> {
        let f: SchemaFile = serde_json::from_str(text).map_err(|e| e.to_string())?;
        let mut patterns = BTreeMap::new();
        for (ev, spec) in &f.events {
            for (name, p) in &spec.properties {
                match p.ty.as_str() {
                    "enum" if !p.values.is_empty() => {}
                    "int" if p.min.is_some() && p.max.is_some() => {}
                    "pattern" => {
                        let pat = p.pattern.as_deref().ok_or(format!("{ev}.{name}: pattern missing"))?;
                        if !pat.starts_with('^') || !pat.ends_with('$') {
                            return Err(format!("{ev}.{name}: patterns must be anchored"));
                        }
                        patterns.insert(pat.to_string(), Regex::new(pat).map_err(|e| e.to_string())?);
                    }
                    other => return Err(format!("{ev}.{name}: type {other:?} is not allowed (no free text)")),
                }
            }
        }
        Ok(Schema { events: f.events, patterns })
    }

    pub fn event_names(&self) -> Vec<String> {
        self.events.keys().cloned().collect()
    }

    /// Exactly the listed properties, each well-typed. Unknown events or properties are refused.
    pub fn validate(&self, event: &str, props: &Map<String, Value>) -> Result<(), String> {
        let spec = self.events.get(event).ok_or_else(|| format!("unknown analytics event {event:?}"))?;
        for k in props.keys() {
            if !spec.properties.contains_key(k) {
                return Err(format!("{event}: property {k:?} is not in the schema"));
            }
        }
        for (name, p) in &spec.properties {
            let v = props.get(name).ok_or_else(|| format!("{event}: missing property {name:?}"))?;
            let ok = match p.ty.as_str() {
                "enum" => v.as_str().map(|s| p.values.iter().any(|x| x == s)).unwrap_or(false),
                "int" => v.as_i64().map(|n| n >= p.min.unwrap() && n <= p.max.unwrap()).unwrap_or(false),
                "pattern" => v.as_str().map(|s| self.patterns[p.pattern.as_deref().unwrap()].is_match(s)).unwrap_or(false),
                _ => false,
            };
            if !ok {
                return Err(format!("{event}: property {name:?} has a value the schema does not allow"));
            }
        }
        Ok(())
    }
}

// ---- what is stored locally ------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct State {
    /// Random, made on first run. Not derived from anything on the machine.
    pub install_id: String,
    /// The Settings switch. On unless the person turned it off.
    #[serde(default = "yes")]
    pub enabled: bool,
    /// The UTC day (`YYYY-MM-DD`) the last count was sent.
    #[serde(default)]
    pub last_sent_day: Option<String>,
    /// The person closed the first-launch notice. Absent in a state file written by an earlier
    /// build, which is exactly "not seen yet": those installs get the notice once too. Never reset.
    #[serde(default)]
    pub notice_seen: bool,
}

fn yes() -> bool {
    true
}

fn new_install_id() -> String {
    use rand::RngCore;
    let mut b = [0u8; 16];
    rand::rngs::OsRng.fill_bytes(&mut b);
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn state_path(dir: &Path) -> PathBuf {
    dir.join("usage").join("state.json")
}

/// One lock around every read-modify-write of the state file, so the Settings switch and the send
/// thread never overwrite each other.
static LOCK: Mutex<()> = Mutex::new(());

fn locked() -> std::sync::MutexGuard<'static, ()> {
    LOCK.lock().unwrap_or_else(|p| p.into_inner())
}

/// Read the state, making the install id on first run (switch ON, the default). A file that
/// exists but cannot be read (damaged mid-write) is NOT a first run: the person's choice is
/// unknown, so the switch comes back OFF with a new id. Call with the lock held.
fn load_state_locked(dir: &Path) -> State {
    match std::fs::read(state_path(dir)) {
        Ok(b) => match serde_json::from_slice::<State>(&b) {
            Ok(s) if s.install_id.len() >= 16 => return s,
            _ => {
                let s = State { install_id: new_install_id(), enabled: false, last_sent_day: None, notice_seen: false };
                save_state_locked(dir, &s);
                return s;
            }
        },
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(_) => return State { install_id: new_install_id(), enabled: false, last_sent_day: None, notice_seen: false },
    }
    let s = State { install_id: new_install_id(), enabled: true, last_sent_day: None, notice_seen: false };
    save_state_locked(dir, &s);
    s
}

pub fn load_state(dir: &Path) -> State {
    let _g = locked();
    load_state_locked(dir)
}

/// Atomic: write `state.json.tmp`, then rename it over `state.json`. True only when the rename
/// succeeded; callers that must tell the person (the notice flag) check it, the rest may ignore it.
fn save_state_locked(dir: &Path, s: &State) -> bool {
    let p = state_path(dir);
    if let Some(parent) = p.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let tmp = p.with_extension("json.tmp");
    std::fs::write(&tmp, serde_json::to_vec(s).unwrap_or_default()).is_ok() && std::fs::rename(&tmp, &p).is_ok()
}

pub fn save_state(dir: &Path, s: &State) {
    let _g = locked();
    save_state_locked(dir, s);
}

// ---- the day ---------------------------------------------------------------------------------------

/// `YYYY-MM-DD` (UTC) for a Unix time in seconds.
pub fn utc_day(secs: i64) -> String {
    let z = secs.div_euclid(86_400) + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!("{y:04}-{m:02}-{d:02}")
}

// ---- the one event ---------------------------------------------------------------------------------

/// What this Mac is, coarsely. Injected so tests do not depend on the machine.
#[derive(Debug, Clone, PartialEq)]
pub struct Device {
    pub app_version: String,
    pub os_name: String,
    pub os_major: i64,
    pub arch: String,
}

pub fn arch_name(rust_arch: &str) -> &'static str {
    match rust_arch {
        "aarch64" => "arm64",
        "x86_64" => "x86_64",
        _ => "other",
    }
}

pub fn os_major_of(version: &str) -> i64 {
    version.split('.').next().and_then(|s| s.trim().parse().ok()).unwrap_or(0)
}

fn sysctl(name: &str) -> Option<String> {
    let out = std::process::Command::new("/usr/sbin/sysctl").args(["-n", name]).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).trim().to_string())
}

pub fn this_device(app_version: &str) -> Device {
    Device {
        app_version: app_version.to_string(),
        os_name: "macos".into(),
        os_major: os_major_of(&sysctl("kern.osproductversion").unwrap_or_default()),
        arch: arch_name(std::env::consts::ARCH).into(),
    }
}

pub fn app_opened_properties(d: &Device) -> Map<String, Value> {
    let mut p = Map::new();
    p.insert("version".into(), d.app_version.clone().into());
    p.insert("os_name".into(), d.os_name.clone().into());
    p.insert("os_major".into(), d.os_major.into());
    p.insert("arch".into(), d.arch.clone().into());
    p
}

/// What goes on the wire for one event (also what the test inspects).
pub fn payload(cfg: &UsageConfig, install_id: &str, props: &Map<String, Value>, timestamp: &str) -> Value {
    let mut props = props.clone();
    props.insert("$geoip_disable".into(), json!(true));
    props.insert("$process_person_profile".into(), json!(false));
    json!({
        "api_key": cfg.api_key,
        "event": "app_opened",
        "distinct_id": install_id,
        "properties": props,
        "timestamp": timestamp,
    })
}

/// Where the event goes. PostHog today; tests use a fake.
pub trait Sink {
    fn send(&self, body: &Value) -> Result<(), String>;
}

pub struct PostHog {
    pub host: String,
}

impl Sink for PostHog {
    /// `POST {host}/capture/` — PostHog's documented single-event endpoint.
    fn send(&self, body: &Value) -> Result<(), String> {
        let url = format!("{}/capture/", self.host.trim_end_matches('/'));
        let body = body.clone();
        let run = async move {
            let http = reqwest::Client::builder()
                .timeout(Duration::from_secs(10))
                .build()
                .map_err(|e| e.without_url().to_string())?;
            let res = http.post(url).json(&body).send().await.map_err(|e| e.without_url().to_string())?;
            if res.status().is_success() {
                Ok(())
            } else {
                Err(format!("HTTP {}", res.status().as_u16()))
            }
        };
        tauri::async_runtime::block_on(run)
    }
}

/// Decide and (maybe) send. Returns true only when an event was sent and the day was recorded.
/// Silent on every failure. The state is read under the lock, the send runs WITHOUT it, and the
/// state is read again afterwards so that only `last_sent_day` changes: a switch flipped during
/// the send is never undone.
pub fn count_open(dir: &Path, cfg: &UsageConfig, device: &Device, now_secs: i64, sink: &dyn Sink) -> bool {
    if !cfg.configured() {
        return false;
    }
    let Some(_flight) = Flight::claim(dir) else { return false };
    let today = utc_day(now_secs);
    let install_id = {
        let _g = locked();
        let state = load_state_locked(dir);
        if !state.notice_seen || !state.enabled || state.last_sent_day.as_deref() == Some(today.as_str()) {
            return false;
        }
        state.install_id
    };
    let props = app_opened_properties(device);
    if Schema::load().validate("app_opened", &props).is_err() {
        return false;
    }
    let stamp = format!("{today}T{:02}:{:02}:{:02}Z", (now_secs.rem_euclid(86_400)) / 3600, (now_secs.rem_euclid(3600)) / 60, now_secs.rem_euclid(60));
    if sink.send(&payload(cfg, &install_id, &props, &stamp)).is_err() {
        return false;
    }
    let _g = locked();
    let mut state = load_state_locked(dir);
    state.last_sent_day = Some(today);
    save_state_locked(dir, &state);
    true
}

/// Remember that the person closed the first-launch notice: one read-modify-write under the lock,
/// in the same file as the rest of the usage state. A damaged file stays switched off.
/// Err (a plain sentence) when the file could not be written: the flag is then NOT set, so the
/// caller must say so and send nothing.
pub fn mark_notice_seen(dir: &Path) -> Result<(), String> {
    let _g = locked();
    let mut s = load_state_locked(dir);
    s.notice_seen = true;
    if save_state_locked(dir, &s) {
        Ok(())
    } else {
        Err("CanonGraph could not save this choice on your Mac. Nothing was sent. Please try again.".into())
    }
}

/// The switch, saved. "Off" that was not written would count again at the next launch, so it is
/// never reported as done.
pub fn set_enabled(dir: &Path, enabled: bool) -> Result<(), String> {
    let _g = locked();
    let mut s = load_state_locked(dir);
    s.enabled = enabled;
    if save_state_locked(dir, &s) {
        Ok(())
    } else {
        Err("CanonGraph could not save this choice on your Mac, so it has not changed. Please try again.".into())
    }
}

/// Folders with a count in flight: the start-up thread and "Got it" can both reach `count_open`
/// within one launch; the second to arrive finds the first and does nothing.
static IN_FLIGHT: Mutex<Vec<PathBuf>> = Mutex::new(Vec::new());

struct Flight(PathBuf);
impl Flight {
    fn claim(dir: &Path) -> Option<Flight> {
        let mut v = IN_FLIGHT.lock().unwrap_or_else(|p| p.into_inner());
        if v.iter().any(|d| d == dir) {
            return None;
        }
        v.push(dir.to_path_buf());
        Some(Flight(dir.to_path_buf()))
    }
}
impl Drop for Flight {
    fn drop(&mut self) {
        let mut v = IN_FLIGHT.lock().unwrap_or_else(|p| p.into_inner());
        v.retain(|d| d != &self.0);
    }
}

pub fn now() -> i64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0)
}

/// HOOK (main.rs `setup`): `usage::setup(&handle);` — never fatal, never waits.
pub fn setup(app: &tauri::AppHandle) {
    let Ok(dir) = app.path().app_data_dir() else { return };
    let version = app.package_info().version.to_string();
    let Some(cfg) = UsageConfig::compiled() else { return };
    if !cfg.configured() {
        return; // no key in this build: not even a thread
    }
    let _ = std::thread::Builder::new().name("cg-usage".into()).spawn(move || {
        let device = this_device(&version);
        let sink = PostHog { host: cfg.host.clone() };
        let _ = count_open(&dir, &cfg, &device, now(), &sink);
    });
}

// ---- commands (Settings) ---------------------------------------------------------------------------

#[derive(Serialize)]
pub struct UsageStatus {
    pub enabled: bool,
    /// False in a build with no analytics key: it sends nothing whatever the switch says.
    pub configured: bool,
    /// The person has closed the first-launch notice. The page shows it only while this is false
    /// and `configured` is true.
    pub notice_seen: bool,
}

#[tauri::command]
pub fn cg_usage_status(app: tauri::AppHandle) -> UsageStatus {
    let (enabled, notice_seen) = app.path().app_data_dir().map(|d| {
        let s = load_state(&d);
        (s.enabled, s.notice_seen)
    }).unwrap_or((true, false));
    UsageStatus { enabled, configured: UsageConfig::compiled_configured(), notice_seen }
}

/// "Got it": remember the notice was closed (before anything else), then, off the UI thread and
/// silent on failure, make the count that was waiting for it. The page never sends anything itself.
#[tauri::command]
pub fn cg_usage_notice_done(app: tauri::AppHandle) -> Result<UsageStatus, String> {
    let dir = app.path().app_data_dir().map_err(|e| e.to_string())?;
    mark_notice_seen(&dir)?; // a failed write is an error for the page: the card stays, nothing is sent
    let configured = UsageConfig::compiled_configured();
    if let Some(cfg) = UsageConfig::compiled().filter(|c| c.configured()) {
        let version = app.package_info().version.to_string();
        let d2 = dir.clone();
        let _ = std::thread::Builder::new().name("cg-usage-notice".into()).spawn(move || {
            let device = this_device(&version);
            let sink = PostHog { host: cfg.host.clone() };
            let _ = count_open(&d2, &cfg, &device, now(), &sink);
        });
    }
    Ok(UsageStatus { enabled: load_state(&dir).enabled, configured, notice_seen: true })
}

#[tauri::command]
pub fn cg_usage_set(app: tauri::AppHandle, enabled: bool) -> Result<UsageStatus, String> {
    let dir = app.path().app_data_dir().map_err(|e| e.to_string())?;
    set_enabled(&dir, enabled)?; // a failed write is an error for the page: the switch goes back
    let notice_seen = load_state(&dir).notice_seen;
    Ok(UsageStatus { enabled, configured: UsageConfig::compiled_configured(), notice_seen })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    struct Fake(RefCell<Vec<Value>>, bool);
    impl Sink for Fake {
        fn send(&self, body: &Value) -> Result<(), String> {
            if self.1 {
                return Err("offline".into());
            }
            self.0.borrow_mut().push(body.clone());
            Ok(())
        }
    }

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("cg-usage-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }
    fn real() -> UsageConfig {
        UsageConfig { host: "https://example.invalid".into(), api_key: "phc_testkey".into() }
    }
    fn dev() -> Device {
        Device { app_version: "2.1.0".into(), os_name: "macos".into(), os_major: 15, arch: "arm64".into() }
    }
    const T0: i64 = 1_798_000_000; // a day in Dec 2026

    #[test]
    fn the_shipped_config_is_the_placeholder_and_sends_nothing() {
        assert!(!UsageConfig::compiled().unwrap().configured());
        let d = tmp("placeholder");
        let f = Fake(RefCell::new(vec![]), false);
        assert!(!count_open(&d, &UsageConfig::compiled().unwrap(), &dev(), T0, &f));
        assert!(f.0.borrow().is_empty());
    }

    #[test]
    fn a_blank_key_sends_nothing() {
        let d = tmp("blank");
        let f = Fake(RefCell::new(vec![]), false);
        let cfg = UsageConfig { host: "https://example.invalid".into(), api_key: " ".into() };
        assert!(!count_open(&d, &cfg, &dev(), T0, &f));
        assert!(f.0.borrow().is_empty());
    }

    #[test]
    fn nothing_is_sent_before_the_notice_is_closed_and_the_count_follows_it() {
        let d = tmp("notice-order");
        let f = Fake(RefCell::new(vec![]), false);
        // a first launch, a second launch and a day later: still nothing while the notice is open
        assert!(!count_open(&d, &real(), &dev(), T0, &f));
        assert!(!count_open(&d, &real(), &dev(), T0 + 86_400, &f));
        assert!(f.0.borrow().is_empty());
        assert!(!load_state(&d).notice_seen);
        // "Got it": the flag is stored first, then the waiting count goes out, once
        mark_notice_seen(&d).unwrap();
        assert!(count_open(&d, &real(), &dev(), T0 + 86_400, &f));
        assert_eq!(f.0.borrow().len(), 1);
    }

    #[test]
    fn closing_the_notice_with_the_switch_off_still_sends_nothing() {
        let d = tmp("notice-off");
        let mut s = load_state(&d);
        s.enabled = false;
        save_state(&d, &s);
        mark_notice_seen(&d).unwrap();
        let f = Fake(RefCell::new(vec![]), false);
        assert!(!count_open(&d, &real(), &dev(), T0, &f));
        assert!(f.0.borrow().is_empty());
    }

    #[test]
    fn the_closed_notice_is_remembered_across_launches_sends_and_the_switch() {
        let d = tmp("notice-kept");
        mark_notice_seen(&d).unwrap();
        let f = Fake(RefCell::new(vec![]), false);
        assert!(count_open(&d, &real(), &dev(), T0, &f)); // a send rewrites the state file
        let mut s = load_state(&d);
        s.enabled = false; // so does the switch
        save_state(&d, &s);
        assert!(load_state(&d).notice_seen);
        mark_notice_seen(&d).unwrap(); // closing it again changes nothing
        assert!(load_state(&d).notice_seen);
        assert!(state_path(&d).starts_with(&d), "kept in the app's own support folder");
    }

    #[test]
    fn an_install_from_a_build_without_the_flag_sees_the_notice_once_and_waits() {
        let d = tmp("notice-old");
        std::fs::create_dir_all(state_path(&d).parent().unwrap()).unwrap();
        // the state file an earlier no-account build wrote: a switch, a day, no `notice_seen`
        std::fs::write(
            state_path(&d),
            br#"{"install_id":"0123456789abcdef0123456789abcdef","enabled":true,"last_sent_day":"2026-12-01"}"#,
        )
        .unwrap();
        let s = load_state(&d);
        assert!(!s.notice_seen && s.enabled, "old state keeps its choice and has not seen the notice");
        assert_eq!(s.install_id, "0123456789abcdef0123456789abcdef");
        let f = Fake(RefCell::new(vec![]), false);
        assert!(!count_open(&d, &real(), &dev(), T0, &f));
        mark_notice_seen(&d).unwrap();
        assert!(count_open(&d, &real(), &dev(), T0, &f));
        assert_eq!(load_state(&d).install_id, "0123456789abcdef0123456789abcdef");
    }

    #[test]
    fn the_placeholder_build_has_nothing_to_notice_and_marking_it_sends_nothing() {
        let d = tmp("notice-placeholder");
        let cfg = UsageConfig::compiled().unwrap();
        assert!(!cfg.configured()); // the page shows the notice only when configured
        mark_notice_seen(&d).unwrap();
        let f = Fake(RefCell::new(vec![]), false);
        assert!(!count_open(&d, &cfg, &dev(), T0, &f));
        assert!(f.0.borrow().is_empty());
    }

    #[test]
    fn a_failed_write_of_the_flag_is_an_error_and_nothing_is_sent() {
        let d = tmp("notice-unwritable");
        let _ = load_state(&d);
        // make the write impossible: the temp file's path is a directory
        let tmp_file = state_path(&d).with_extension("json.tmp");
        std::fs::create_dir_all(&tmp_file).unwrap();
        let e = mark_notice_seen(&d).unwrap_err();
        assert!(e.contains("could not save") && e.contains("Nothing was sent"));
        assert!(!load_state(&d).notice_seen);
        let f = Fake(RefCell::new(vec![]), false);
        assert!(!count_open(&d, &real(), &dev(), T0, &f));
        assert!(f.0.borrow().is_empty());
        std::fs::remove_dir_all(&tmp_file).unwrap();
        mark_notice_seen(&d).unwrap(); // and it works again once the folder can be written
        assert!(load_state(&d).notice_seen);
    }

    #[test]
    fn a_switch_that_could_not_be_saved_is_an_error_not_an_off() {
        let d = tmp("switch-unwritable");
        let _ = load_state(&d);
        let tmp_file = state_path(&d).with_extension("json.tmp");
        std::fs::create_dir_all(&tmp_file).unwrap();
        assert!(set_enabled(&d, false).unwrap_err().contains("has not changed"));
        assert!(load_state(&d).enabled);
        std::fs::remove_dir_all(&tmp_file).unwrap();
        set_enabled(&d, false).unwrap();
        assert!(!load_state(&d).enabled);
    }

    struct Reenter(PathBuf, RefCell<Vec<bool>>);
    impl Sink for Reenter {
        fn send(&self, _b: &Value) -> Result<(), String> {
            // a second count arrives while this one is on the wire (the other thread)
            let f = Fake(RefCell::new(vec![]), false);
            self.1.borrow_mut().push(count_open(&self.0, &real(), &dev(), T0, &f));
            Ok(())
        }
    }

    #[test]
    fn a_second_count_arriving_during_a_send_does_nothing() {
        let d = tmp("in-flight");
        mark_notice_seen(&d).unwrap();
        let r = Reenter(d.clone(), RefCell::new(vec![]));
        assert!(count_open(&d, &real(), &dev(), T0, &r));
        assert_eq!(*r.1.borrow(), [false]);
        // and once it is done the folder is free again for the next day
        let f = Fake(RefCell::new(vec![]), false);
        assert!(count_open(&d, &real(), &dev(), T0 + 86_400, &f));
    }

    #[test]
    fn the_switch_off_sends_nothing() {
        let d = tmp("off");
        let mut s = load_state(&d);
        s.enabled = false;
        save_state(&d, &s);
        let f = Fake(RefCell::new(vec![]), false);
        assert!(!count_open(&d, &real(), &dev(), T0, &f));
        assert!(f.0.borrow().is_empty());
    }

    #[test]
    fn the_payload_has_exactly_the_allowed_fields() {
        let d = tmp("payload");
        mark_notice_seen(&d).unwrap();
        let f = Fake(RefCell::new(vec![]), false);
        assert!(count_open(&d, &real(), &dev(), T0, &f));
        let sent = f.0.borrow();
        assert_eq!(sent.len(), 1);
        let b = sent[0].as_object().unwrap();
        let mut top: Vec<&str> = b.keys().map(|s| s.as_str()).collect();
        top.sort();
        assert_eq!(top, ["api_key", "distinct_id", "event", "properties", "timestamp"]);
        assert_eq!(b["event"], "app_opened");
        assert_eq!(b["distinct_id"].as_str().unwrap(), load_state(&d).install_id);
        let mut props: Vec<&str> = b["properties"].as_object().unwrap().keys().map(|s| s.as_str()).collect();
        props.sort();
        assert_eq!(props, ["$geoip_disable", "$process_person_profile", "arch", "os_major", "os_name", "version"]);
        assert_eq!(b["properties"]["$process_person_profile"], false);
        assert_eq!(b["properties"]["$geoip_disable"], true);
        assert_eq!(b["properties"]["version"], "2.1.0");
        assert_eq!(b["properties"]["os_name"], "macos");
        assert_eq!(b["properties"]["os_major"], 15);
        assert_eq!(b["properties"]["arch"], "arm64");
    }

    #[test]
    fn a_second_open_the_same_day_sends_nothing_and_the_next_day_sends() {
        let d = tmp("daily");
        mark_notice_seen(&d).unwrap();
        let f = Fake(RefCell::new(vec![]), false);
        assert!(count_open(&d, &real(), &dev(), T0, &f));
        assert!(!count_open(&d, &real(), &dev(), T0 + 3600, &f));
        assert_eq!(f.0.borrow().len(), 1);
        assert!(count_open(&d, &real(), &dev(), T0 + 86_400, &f));
        assert_eq!(f.0.borrow().len(), 2);
    }

    #[test]
    fn a_failed_send_is_silent_and_does_not_use_up_the_day() {
        let d = tmp("fail");
        mark_notice_seen(&d).unwrap();
        let bad = Fake(RefCell::new(vec![]), true);
        assert!(!count_open(&d, &real(), &dev(), T0, &bad));
        let good = Fake(RefCell::new(vec![]), false);
        assert!(count_open(&d, &real(), &dev(), T0, &good));
    }

    struct Flip(PathBuf);
    impl Sink for Flip {
        fn send(&self, _b: &Value) -> Result<(), String> {
            // the person turns the switch off while the send is in flight
            let mut s = load_state(&self.0);
            s.enabled = false;
            save_state(&self.0, &s);
            Ok(())
        }
    }

    #[test]
    fn a_switch_flipped_during_the_send_is_not_undone() {
        let d = tmp("flip");
        mark_notice_seen(&d).unwrap();
        assert!(count_open(&d, &real(), &dev(), T0, &Flip(d.clone())));
        let s = load_state(&d);
        assert!(!s.enabled, "the send wrote back an old, switched-on state");
        assert_eq!(s.last_sent_day.as_deref(), Some("2026-12-23"));
    }

    #[test]
    fn a_damaged_state_file_comes_back_off_and_sends_nothing() {
        let d = tmp("damaged");
        let _ = load_state(&d);
        std::fs::write(state_path(&d), b"").unwrap();
        let f = Fake(RefCell::new(vec![]), false);
        assert!(!count_open(&d, &real(), &dev(), T0, &f));
        assert!(f.0.borrow().is_empty());
        assert!(!load_state(&d).enabled);
        std::fs::write(state_path(&d), b"{\"install_id\": 5").unwrap();
        assert!(!load_state(&d).enabled);
    }

    #[test]
    fn the_state_is_written_through_a_temp_file_and_renamed() {
        let d = tmp("atomic");
        let s = load_state(&d);
        save_state(&d, &s);
        assert!(state_path(&d).exists());
        assert!(!state_path(&d).with_extension("json.tmp").exists());
    }

    #[test]
    fn a_malformed_staged_key_file_is_no_key_not_a_crash() {
        assert!(UsageConfig::parse("{ not json").is_err());
        assert!(UsageConfig::parse(r#"{"host":"https://x.invalid"}"#).is_err());
    }

    #[test]
    fn the_schema_is_closed_to_other_events_and_properties() {
        let s = Schema::load();
        assert_eq!(s.event_names(), ["app_opened"]);
        assert!(s.validate("session_heartbeat", &Map::new()).is_err());
        let mut p = app_opened_properties(&dev());
        assert!(s.validate("app_opened", &p).is_ok());
        p.insert("user_id".into(), "x".into());
        assert!(s.validate("app_opened", &p).is_err());
        let mut p = app_opened_properties(&dev());
        p.insert("version".into(), "my secret.pdf".into());
        assert!(s.validate("app_opened", &p).is_err());
        let mut p = app_opened_properties(&dev());
        p.remove("arch");
        assert!(s.validate("app_opened", &p).is_err());
    }

    #[test]
    fn the_install_id_is_random_kept_and_not_derived_from_the_machine() {
        let a = tmp("id-a");
        let b = tmp("id-b");
        let (x, y) = (load_state(&a), load_state(&b));
        assert_eq!(x.install_id.len(), 32);
        assert_ne!(x.install_id, y.install_id);
        assert_eq!(load_state(&a).install_id, x.install_id);
        assert!(x.enabled);
    }

    #[test]
    fn the_day_and_the_device_are_coarse() {
        assert_eq!(utc_day(0), "1970-01-01");
        assert_eq!(utc_day(1_798_000_000), "2026-12-23");
        assert_eq!(arch_name("aarch64"), "arm64");
        assert_eq!(arch_name("riscv64"), "other");
        assert_eq!(os_major_of("15.2.1"), 15);
        assert_eq!(os_major_of(""), 0);
    }
}
