// Watched folders and the CanonGraph Inbox (2.1 Track B) — the CORE, independent of Tauri.
//
// "Wherever your work already lives": point CanonGraph at a folder once (or drop files into
// `~/CanonGraph Inbox/<memory>/`) and every document that lands there is ingested into that
// memory, kept up to date when it changes, followed when it moves, and ARCHIVED — never
// forgotten — when it is deleted.
//
// The pipeline, per file:
//
//   FSEvents (notify) ─► filter (hidden, partials, lock/swap files, node_modules/.git/build,
//   .canongraphignore) ─► debounce + STABLE-FILE CHECK (size and mtime unchanged across a window)
//   ─► iCloud/Drive placeholder? wait, never force a download ─► size cap ─► sha256 ─►
//   engine: GET /sources/resolve (which document is this?) ─► POST /ingest_file (the SAME route a
//   drag-and-drop uses; the engine dedupes unchanged content) ─► POST /sources/record (path +
//   present/missing, for the "watched from …" badge)
//
// Everything here talks to the engine through `EngineLink` and reports through an activity sink,
// so the whole pipeline — real files, real FSEvents, real timing — runs in `cargo test` against an
// in-memory fake engine. `watch_cmds.rs` is the thin Tauri side (commands, events, the inbox).

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet, VecDeque};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::lock;

// ── limits ──────────────────────────────────────────────────────────────────────────────────

/// Files one scan may ingest before the user is asked. A project folder of a few hundred
/// documents is the ordinary case; a folder with thousands is usually a mis-pick (a whole
/// Downloads, a checkout) and deserves a question, not an hour of silent engine work.
pub const DEFAULT_MAX_FILES: usize = 1000;
/// The ceiling even after the user says "yes, all of them".
pub const HARD_MAX_FILES: usize = 20_000;
/// Per-file cap. Bigger files are skipped with a visible reason (and can be raised per watch).
pub const DEFAULT_MAX_FILE_MB: u64 = 200;
/// How deep a scan descends, and how many directory entries it may look at in total.
pub const SCAN_MAX_DEPTH: usize = 16;
pub const SCAN_MAX_ENTRIES: usize = 200_000;
/// How many activity rows are kept for the UI to load on mount.
pub const ACTIVITY_CAPACITY: usize = 300;
/// cg33: how many times one unchanged file is retried after the engine FAILED on it (a 5xx).
/// Before this bound, a file whose parse raised was retried every few seconds forever — 32,282
/// failed imports of one deck in five days. After the last attempt the file is left alone until it
/// changes (or the folder is re-added). Busy/starting answers (409, 423, no engine) back off too,
/// but never give up: those are conditions of the engine, not of the file.
pub const MAX_ENGINE_FAILURES: u32 = 5;
/// The longest wait between two retries of one file.
pub const RETRY_BACKOFF_MAX: Duration = Duration::from_secs(600);
/// cg33f: the wall clock ran this much further than the monotonic clock between two ticks — the
/// Mac slept (`Instant` is CLOCK_UPTIME_RAW on macOS: it stops during sleep). FSEvents streams
/// may have dropped events or died meanwhile, so every stream is re-armed and every folder rescanned.
pub const WAKE_GAP: Duration = Duration::from_secs(30);
/// cg33f: how many failed files the status carries for the UI (the count is always exact).
pub const STATUS_FAILURES_MAX: usize = 50;
/// cg33f: how long a deletion waits, at most, for a file being proven stable in the same folder
/// (a folder renamed inside the watch: its files' new paths must be recognised as MOVES first).
pub const GONE_MAX_DEFER: u8 = 8;

/// Directory names that are never documents, anywhere in a watched tree.
pub const IGNORED_DIRS: &[&str] = &[
    "node_modules", "__pycache__", "build", "dist", "target", "out", "DerivedData", "Pods",
    "venv", "env", "bower_components", "vendor", "coverage", "$RECYCLE.BIN",
];

/// macOS `SF_DATALESS` (sys/stat.h): the file's data is not on this disk — an iCloud Drive /
/// File Provider placeholder. Reading it would make the provider DOWNLOAD it, which is exactly
/// what we must not do behind the user's back ("optimized storage" exists to save that disk).
pub const SF_DATALESS: u32 = 0x4000_0000;

#[derive(Clone, Debug)]
pub struct Tuning {
    /// Quiet time after the last event before a path is looked at.
    pub debounce: Duration,
    /// Two stats this far apart must agree (size + mtime) before a file is read.
    pub stable_window: Duration,
    pub tick: Duration,
    /// How often placeholders are re-checked, and roots re-checked for lost access.
    pub recheck: Duration,
    /// Back-off before retrying a file the engine could not take (engine starting / restarting).
    pub retry: Duration,
    /// The per-scan file cap a NEW watch starts with (`DEFAULT_MAX_FILES`).
    pub max_files: usize,
    /// cg33f: the safety net. Every folder is rescanned this often (stat against the index; an
    /// unchanged file is never re-read), so a change FSEvents dropped — a stream that died across
    /// sleep, a kernel-dropped burst, a network volume — is still picked up.
    pub rescan_every: Duration,
}

impl Default for Tuning {
    fn default() -> Self {
        Tuning {
            debounce: Duration::from_millis(1500),
            stable_window: Duration::from_millis(1000),
            tick: Duration::from_millis(250),
            recheck: Duration::from_secs(10),
            retry: Duration::from_secs(3),
            max_files: DEFAULT_MAX_FILES,
            rescan_every: Duration::from_secs(300),
        }
    }
}

// ── the persisted configuration ─────────────────────────────────────────────────────────────

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum WatchKind {
    Folder,
    Inbox,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct WatchSpec {
    pub id: String,
    pub path: String,
    pub memory: String,
    pub kind: WatchKind,
    #[serde(default)]
    pub paused: bool,
    #[serde(default)]
    pub added_at_ms: u64,
    #[serde(default = "default_max_files")]
    pub max_files: usize,
    #[serde(default = "default_max_file_mb")]
    pub max_file_mb: u64,
    /// The user answered the over-cap prompt with "watch it anyway".
    #[serde(default)]
    pub over_cap_ok: bool,
    /// Where this folder used to be, oldest first, last `PREVIOUS_PATHS_KEPT` (set when it is
    /// reconnected after moving). All are sent to the engine (newest first) as `was_root` so a file
    /// edited in the meantime still comes back as a new version of its own document.
    #[serde(default)]
    pub previous_paths: Vec<String>,
}

fn default_max_files() -> usize {
    DEFAULT_MAX_FILES
}
fn default_max_file_mb() -> u64 {
    DEFAULT_MAX_FILE_MB
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct InboxPref {
    /// "unasked" | "accepted" | "declined" — the first-run card asks once.
    #[serde(default = "unasked")]
    pub state: String,
    #[serde(default)]
    pub root: Option<String>,
}

fn unasked() -> String {
    "unasked".into()
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct WatchConfig {
    #[serde(default)]
    pub version: u32,
    #[serde(default)]
    pub inbox: InboxPref,
    #[serde(default)]
    pub watches: Vec<WatchSpec>,
}

/// What we last knew about one file, so a restart does not re-read an unchanged folder and a
/// file deleted while the app was closed is still noticed.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct IndexEntry {
    pub size: u64,
    pub mtime_ns: u64,
    pub sha256: String,
    /// None when the engine declined the file (unsupported, no text): remembered so it is not
    /// retried on every launch, and retried as soon as its bytes change.
    pub doc_id: Option<String>,
    #[serde(default)]
    pub missing: bool,
    /// cg33f: why the engine did not add it (`doc_id` None) — the status shows failures with
    /// their reasons. Absent in indexes written before cg33f.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

// ── what the UI sees ─────────────────────────────────────────────────────────────────────────

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Activity {
    pub at_ms: u64,
    pub watch_id: String,
    pub memory: String,
    /// queued | ingested | unchanged | moved | skipped | missing | waiting_download |
    /// cap_exceeded | no_access | scanned | reconnected | error
    pub kind: &'static str,
    pub path: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub doc_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

/// One file the engine did not add, with the engine's reason.
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct FailedFile {
    pub path: String,
    pub reason: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize)]
pub struct WatchStatus {
    /// watching | paused | over_cap | no_access | missing_root | error | scanning
    pub state: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
    pub tracked: usize,
    pub missing: usize,
    pub waiting_download: usize,
    pub pending: usize,
    /// The number of eligible files the last scan found (the over-cap prompt shows it).
    pub found: usize,
    /// Files skipped for size — the prompt offers to raise the limit.
    pub too_large: Vec<String>,
    pub last_activity_ms: Option<u64>,
    /// cg33f: when the folder was last walked (initial, periodic, after wake, after a rescan
    /// notice) — wall-clock ms.
    pub last_scan_ms: Option<u64>,
    /// cg33f: files the engine declined or kept failing on (never retried until they change).
    pub failed: usize,
    /// The first `STATUS_FAILURES_MAX` of them, with reasons.
    pub failures: Vec<FailedFile>,
    /// cg33f: an FSEvents stream is armed for this folder. False = changes are only seen by the
    /// periodic rescan (the stream could not be started; it is retried).
    pub live: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct WatchView {
    #[serde(flatten)]
    pub spec: WatchSpec,
    pub status: WatchStatus,
}

// ── the engine, as the watcher needs it ─────────────────────────────────────────────────────

#[derive(Debug)]
pub enum EngineErr {
    /// Not up (yet): the file is retried after `Tuning::retry`. (The text reaches activity
    /// details through `Debug`.)
    #[allow(dead_code)]
    Unavailable(String),
    /// It answered with an error status. `body` is the engine's JSON (`reason` is structural).
    Http { status: u16, body: Value },
}

pub trait EngineLink: Send + Sync {
    fn get(&self, path_and_query: &str) -> Result<Value, EngineErr>;
    fn post(&self, path: &str, body: Value) -> Result<Value, EngineErr>;
}

pub type Sink = Arc<dyn Fn(&Activity) + Send + Sync>;

// ── filtering ───────────────────────────────────────────────────────────────────────────────

/// Is this NAME a partial download, an editor's swap/lock file, or OS litter? Pure.
pub fn transient_name(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    const SUFFIXES: &[&str] = &[
        ".crdownload", ".part", ".partial", ".download", ".tmp", ".temp", ".swp", ".swo", ".swx",
        ".lock", ".lck", ".icloud", ".opdownload", ".dwl", ".dwl2",
    ];
    if SUFFIXES.iter().any(|s| lower.ends_with(s)) {
        return true;
    }
    name.starts_with("~$")                          // Office owner/lock file
        || name.starts_with(".~lock.")              // LibreOffice lock
        || (name.starts_with('#') && name.ends_with('#')) // Emacs autosave
        || name.ends_with('~')                      // editor backup
        || matches!(name, "Thumbs.db" | "desktop.ini" | "Icon\r" | ".DS_Store")
}

pub struct Filter {
    root: PathBuf,
    ignore: Option<ignore::gitignore::Gitignore>,
}

impl Filter {
    pub fn new(root: &Path) -> Filter {
        let mut f = Filter { root: root.to_path_buf(), ignore: None };
        f.reload();
        f
    }

    /// (Re)read `<root>/.canongraphignore` — gitignore syntax, via ripgrep's own matcher.
    pub fn reload(&mut self) {
        let file = self.root.join(".canongraphignore");
        self.ignore = if file.is_file() {
            let mut b = ignore::gitignore::GitignoreBuilder::new(&self.root);
            let _ = b.add(&file);
            b.build().ok()
        } else {
            None
        };
    }

    /// Why this path is not a document to ingest, or None if it is one. `is_dir` refers to the
    /// path itself (a directory can be ignored wholesale — its contents are never walked).
    pub fn reason(&self, path: &Path, is_dir: bool) -> Option<&'static str> {
        let rel = path.strip_prefix(&self.root).ok()?;
        let comps: Vec<&std::ffi::OsStr> = rel
            .components()
            .filter_map(|c| match c {
                Component::Normal(n) => Some(n),
                _ => None,
            })
            .collect();
        for (i, c) in comps.iter().enumerate() {
            let s = c.to_string_lossy();
            if s.starts_with('.') {
                return Some("hidden");
            }
            let is_last = i + 1 == comps.len();
            if (!is_last || is_dir) && IGNORED_DIRS.iter().any(|d| s.as_ref() == *d) {
                return Some("ignored_folder");
            }
        }
        if !is_dir {
            if let Some(name) = comps.last() {
                if transient_name(&name.to_string_lossy()) {
                    return Some("partial_or_temporary");
                }
            }
        }
        if let Some(gi) = &self.ignore {
            if gi.matched_path_or_any_parents(path, is_dir).is_ignore() {
                return Some("canongraphignore");
            }
        }
        None
    }
}

/// True for a File Provider / iCloud placeholder whose bytes are not on this disk. Pure.
pub fn is_dataless_flags(flags: u32) -> bool {
    flags & SF_DATALESS != 0
}

#[cfg(target_os = "macos")]
pub fn is_dataless(meta: &std::fs::Metadata) -> bool {
    use std::os::macos::fs::MetadataExt;
    is_dataless_flags(meta.st_flags())
}

#[cfg(not(target_os = "macos"))]
pub fn is_dataless(_meta: &std::fs::Metadata) -> bool {
    false
}

pub fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

fn mtime_ns(meta: &std::fs::Metadata) -> u64 {
    meta.modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0)
}

/// The file at `path` still has the size and mtime the index recorded (a stat; nothing is read).
fn stat_matches(path: &Path, e: &IndexEntry) -> bool {
    match std::fs::symlink_metadata(path) {
        Ok(m) => m.len() == e.size && mtime_ns(&m) == e.mtime_ns,
        Err(_) => false,
    }
}

pub fn sha256_file(path: &Path) -> std::io::Result<String> {
    use std::io::Read;
    let mut f = std::fs::File::open(path)?;
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(h.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

/// The formats the engine can read when it has not told us yet (mirrors
/// canongraph/extract/registry.py; replaced by `/api/v1/sources/formats` once the engine answers).
const FALLBACK_EXTENSIONS: &[&str] = &[
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml",
    ".html", ".htm", ".docx", ".xlsx", ".xlsm", ".pptx", ".pdf", ".png", ".jpg", ".jpeg", ".heic",
    ".heif", ".tif", ".tiff", ".vtt", ".srt", ".doc", ".dot", ".xls", ".xlt", ".xlsb", ".ppt", ".pps", ".pot",
    ".rtf", ".xml", ".eml", ".msg", ".zip", ".pages", ".numbers", ".key",
];

/// How many unreadable files a scan names in its activity line (the count is always complete).
const UNSUPPORTED_NAMES_SHOWN: usize = 10;

fn ext_of(path: &Path) -> String {
    path.extension()
        .map(|e| format!(".{}", e.to_string_lossy().to_ascii_lowercase()))
        .unwrap_or_default()
}

// ── the scan ────────────────────────────────────────────────────────────────────────────────

#[derive(Debug, Default)]
pub struct ScanResult {
    pub files: Vec<PathBuf>,
    pub eligible: usize,
    pub ignored: usize,
    pub unsupported: usize,
    /// cg33: what the unreadable files ARE — count per extension, and the first few names
    /// (relative to the root) — so "N not a readable format" is a list a person can act on,
    /// not a silent number. Reported only: the watcher never sends them to the engine.
    pub unsupported_exts: std::collections::BTreeMap<String, usize>,
    pub unsupported_names: Vec<String>,
    pub hit_entry_cap: bool,
    pub denied: bool,
}

/// Walk `root` (bounded, symlinks never followed, ignored folders never entered), collecting
/// files whose extension the engine reads. Sorted, so a cap cuts at a reproducible place.
pub fn scan(root: &Path, filter: &Filter, exts: &HashSet<String>) -> ScanResult {
    let mut out = ScanResult::default();
    let mut queue: VecDeque<(PathBuf, usize)> = VecDeque::from([(root.to_path_buf(), 0)]);
    let mut seen = 0usize;
    'walk: while let Some((dir, depth)) = queue.pop_front() {
        let read = match std::fs::read_dir(&dir) {
            Ok(r) => r,
            Err(e) => {
                if dir == root && e.kind() == std::io::ErrorKind::PermissionDenied {
                    out.denied = true;
                }
                continue;
            }
        };
        let mut children: Vec<PathBuf> = Vec::new();
        for entry in read.flatten() {
            seen += 1;
            if seen > SCAN_MAX_ENTRIES {
                out.hit_entry_cap = true;
                break 'walk;
            }
            children.push(entry.path());
        }
        children.sort();
        for child in children {
            let Ok(meta) = std::fs::symlink_metadata(&child) else { continue };
            if meta.file_type().is_symlink() {
                continue;
            }
            if meta.is_dir() {
                if filter.reason(&child, true).is_some() {
                    out.ignored += 1;
                } else if depth + 1 <= SCAN_MAX_DEPTH {
                    queue.push_back((child, depth + 1));
                }
            } else if meta.is_file() {
                if filter.reason(&child, false).is_some() {
                    out.ignored += 1;
                } else if !exts.contains(&ext_of(&child)) {
                    out.unsupported += 1;
                    let ext = ext_of(&child);
                    let key = if ext.is_empty() { "(no extension)".to_string() } else { ext };
                    *out.unsupported_exts.entry(key).or_insert(0) += 1;
                    if out.unsupported_names.len() < UNSUPPORTED_NAMES_SHOWN {
                        let rel = child.strip_prefix(root).unwrap_or(&child);
                        out.unsupported_names.push(rel.to_string_lossy().into_owned());
                    }
                } else {
                    out.eligible += 1;
                    out.files.push(child);
                }
            }
        }
    }
    out
}

/// cg33: the unreadable files of a scan, as text for its activity line — "" when there are none,
/// else ` — not read: .loop ×1, .xyz ×2 (Notes/page.loop, …)`.
pub fn unsupported_summary(r: &ScanResult) -> String {
    if r.unsupported == 0 {
        return String::new();
    }
    let kinds: Vec<String> = r.unsupported_exts.iter().map(|(e, n)| format!("{e} ×{n}")).collect();
    let more = r.unsupported.saturating_sub(r.unsupported_names.len());
    let names = r.unsupported_names.join(", ") + &if more > 0 { format!(", and {more} more") } else { String::new() };
    format!(" — not read: {} ({names})", kinds.join(", "))
}

// ── the runtime ─────────────────────────────────────────────────────────────────────────────
//
// LOCKING. `Core` is behind one mutex that the UI's commands also take (list, add, pause…).
// Everything done UNDER it is cheap and local — stats, the filter, bookkeeping. The two slow
// things, hashing a file and talking to the engine (an ingest of a 300-page PDF is minutes), run
// as `Job`s with the lock RELEASED: `run_job` copies what it needs out, works, then re-locks to
// record the outcome. Otherwise one big ingest would freeze Settings for its whole duration.

#[derive(Debug)]
struct Pending {
    watch_id: String,
    due: Instant,
    last: Option<(u64, u64)>,
    /// cg33f: how many times a deletion was held back for files still being proven (see
    /// `check_due`, `GONE_MAX_DEFER`).
    defer: u8,
}

/// `Pending::last` for a path already seen missing once.
const GONE: (u64, u64) = (u64::MAX, u64::MAX);

/// Slow work, done outside the lock.
#[derive(Debug, Clone, PartialEq)]
pub enum Job {
    /// A file proven stable (size, mtime unchanged across the window): hash it and ingest it.
    File { watch_id: String, path: PathBuf, size: u64, mtime_ns: u64 },
    /// A path that is gone: archive every document fed from it (or from under it).
    Gone { watch_id: String, path: PathBuf },
}

struct WatchRt {
    spec: WatchSpec,
    filter: Filter,
    index: HashMap<String, IndexEntry>,
    status: WatchStatus,
    dirty: bool,
}

pub struct Core {
    dir: PathBuf,
    tuning: Tuning,
    link: Arc<dyn EngineLink>,
    sink: Sink,
    config: WatchConfig,
    watches: HashMap<String, WatchRt>,
    pending: HashMap<PathBuf, Pending>,
    waiting: HashMap<PathBuf, String>,
    retry: Vec<(Job, Instant)>,
    /// cg33: per file, how many times in a row the engine could not take it.
    attempts: HashMap<PathBuf, u32>,
    /// cg33: per file, how many of those were the engine FAILING (5xx), not just busy.
    failures: HashMap<PathBuf, u32>,
    jobs: VecDeque<Job>,
    activity: VecDeque<Activity>,
    exts: Option<HashSet<String>>,
    last_recheck: Instant,
    /// cg33f: the last periodic rescan of every folder (the safety net, `Tuning::rescan_every`).
    last_full_rescan: Instant,
    /// cg33f: (wall ms, monotonic) at the last tick — a wall clock that ran ahead is a wake.
    last_clock: Option<(u64, Instant)>,
    /// cg33f: rescans asked for (an FSEvents "must rescan" notice, a stream error), coalesced.
    rescan_due: HashMap<String, Instant>,
    /// cg33f: watches whose FSEvents stream must be (re)started by the watcher thread.
    rearm: HashSet<String>,
    /// cg33f: files that could not be opened (permission), by watch — reported once, shown as
    /// failures, retried by every rescan.
    denied: HashMap<PathBuf, String>,
    /// Test hook: treat these paths as iCloud placeholders (a real one cannot be made in a test).
    pub dataless_override: Option<Arc<dyn Fn(&Path) -> bool + Send + Sync>>,
    /// Test hook: the wall clock (ms since the epoch). A test makes it jump to simulate sleep.
    pub wall_ms: Arc<dyn Fn() -> u64 + Send + Sync>,
    /// The worker thread died: nothing runs jobs, so no watch may say "watching".
    dead: bool,
}

fn io_err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

fn job_path(j: &Job) -> &Path {
    match j {
        Job::File { path, .. } | Job::Gone { path, .. } => path,
    }
}

fn job_watch(j: &Job) -> &str {
    match j {
        Job::File { watch_id, .. } | Job::Gone { watch_id, .. } => watch_id,
    }
}

impl Core {
    pub fn new(dir: PathBuf, tuning: Tuning, link: Arc<dyn EngineLink>, sink: Sink) -> Core {
        let (config, config_problem) = load_config(&dir);
        let mut core = Core {
            dir,
            tuning,
            link,
            sink,
            config: WatchConfig { version: 1, inbox: config.inbox.clone(), watches: Vec::new() },
            watches: HashMap::new(),
            pending: HashMap::new(),
            waiting: HashMap::new(),
            retry: Vec::new(),
            attempts: HashMap::new(),
            failures: HashMap::new(),
            jobs: VecDeque::new(),
            activity: VecDeque::new(),
            exts: None,
            last_recheck: Instant::now(),
            last_full_rescan: Instant::now(),
            last_clock: None,
            rescan_due: HashMap::new(),
            rearm: HashSet::new(),
            denied: HashMap::new(),
            dataless_override: None,
            wall_ms: Arc::new(now_ms),
            dead: false,
        };
        for spec in config.watches {
            core.install(spec);
        }
        if config_problem {
            core.emit("", "error", Path::new(""), None, Some("watch_list_unreadable".into()), Some(CONFIG_BAD_NOTE.into()));
        }
        core
    }

    fn index_path(&self, id: &str) -> PathBuf {
        self.dir.join("index").join(format!("{id}.json"))
    }

    fn install(&mut self, spec: WatchSpec) {
        let index: HashMap<String, IndexEntry> = std::fs::read(self.index_path(&spec.id))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        let filter = Filter::new(Path::new(&spec.path));
        let state = if spec.paused { "paused" } else { "scanning" };
        self.config.watches.push(spec.clone());
        self.watches.insert(
            spec.id.clone(),
            WatchRt { spec, filter, index, status: WatchStatus { state: state.into(), ..Default::default() }, dirty: false },
        );
    }

    pub fn save_config(&self) -> Result<(), String> {
        std::fs::create_dir_all(&self.dir).map_err(io_err)?;
        let mut cfg = self.config.clone();
        cfg.watches = self.specs();
        atomic_write_synced(&self.dir.join("watches.json"), &serde_json::to_vec_pretty(&cfg).map_err(io_err)?)
    }

    pub fn flush_indexes(&mut self) {
        let dir = self.dir.join("index");
        for rt in self.watches.values_mut().filter(|rt| rt.dirty) {
            let _ = std::fs::create_dir_all(&dir);
            if let Ok(bytes) = serde_json::to_vec(&rt.index) {
                if atomic_write(&dir.join(format!("{}.json", rt.spec.id)), &bytes).is_ok() {
                    rt.dirty = false;
                }
            }
        }
    }

    pub fn inbox(&self) -> InboxPref {
        self.config.inbox.clone()
    }

    pub fn set_inbox(&mut self, pref: InboxPref) -> Result<(), String> {
        self.config.inbox = pref;
        self.save_config()
    }

    pub fn specs(&self) -> Vec<WatchSpec> {
        self.config.watches.iter().filter_map(|w| self.watches.get(&w.id).map(|rt| rt.spec.clone())).collect()
    }

    pub fn views(&self) -> Vec<WatchView> {
        self.specs()
            .into_iter()
            .filter_map(|spec| {
                let rt = self.watches.get(&spec.id)?;
                let mut status = rt.status.clone();
                status.tracked = rt.index.values().filter(|e| !e.missing && e.doc_id.is_some()).count();
                status.missing = rt.index.values().filter(|e| e.missing).count();
                status.waiting_download = self.waiting.values().filter(|w| **w == spec.id).count();
                status.pending = self.pending.values().filter(|p| p.watch_id == spec.id && p.last != Some(GONE)).count()
                    + self.jobs.iter().filter(|j| job_watch(j) == spec.id).count()
                    + self.retry.iter().filter(|r| job_watch(&r.0) == spec.id).count();
                let mut failed: Vec<(&String, &IndexEntry)> =
                    rt.index.iter().filter(|(_, e)| !e.missing && e.doc_id.is_none()).collect();
                failed.sort_by(|a, b| a.0.cmp(b.0));
                let mut denied: Vec<String> = self.denied.iter().filter(|(_, w)| **w == spec.id)
                    .map(|(p, _)| p.to_string_lossy().into_owned()).collect();
                denied.sort();
                status.failed = failed.len() + denied.len();
                if self.dead {
                    status.state = "error".into();
                    status.detail = Some(WATCHER_STOPPED_NOTE.into());
                    status.live = false;
                }
                status.failures = denied
                    .into_iter()
                    .map(|p| FailedFile { path: p, reason: "permission_denied".into(), detail: None })
                    .chain(failed.into_iter().map(|(p, e)| FailedFile {
                        path: p.clone(),
                        reason: e.reason.clone().unwrap_or_else(|| "not_readable".into()),
                        detail: e.detail.clone(),
                    }))
                    .take(STATUS_FAILURES_MAX)
                    .collect();
                Some(WatchView { spec, status })
            })
            .collect()
    }

    pub fn view(&self, id: &str) -> Option<WatchView> {
        self.views().into_iter().find(|v| v.spec.id == id)
    }

    pub fn activity(&self, limit: usize) -> Vec<Activity> {
        self.activity.iter().rev().take(limit).cloned().collect()
    }

    /// Is there nothing left to do? (Tests wait on this; the UI shows `pending`.)
    #[cfg_attr(not(test), allow(dead_code))]
    pub fn idle(&self) -> bool {
        self.pending.is_empty() && self.jobs.is_empty() && self.retry.is_empty()
    }

    fn emit(&mut self, watch_id: &str, kind: &'static str, path: &Path, doc_id: Option<String>,
            reason: Option<String>, detail: Option<String>) {
        let memory = self.watches.get(watch_id).map(|w| w.spec.memory.clone()).unwrap_or_default();
        let a = Activity {
            at_ms: now_ms(),
            watch_id: watch_id.to_string(),
            memory,
            kind,
            path: path.to_string_lossy().into_owned(),
            doc_id,
            reason,
            detail,
        };
        if let Some(rt) = self.watches.get_mut(watch_id) {
            rt.status.last_activity_ms = Some(a.at_ms);
        }
        (self.sink)(&a);
        self.activity.push_back(a);
        while self.activity.len() > ACTIVITY_CAPACITY {
            self.activity.pop_front();
        }
    }

    /// Add a watch. Validation of the PATH (not the home dir, not hidden, …) is the caller's —
    /// `validate_watch_root` — so the core stays testable with temp dirs.
    pub fn add(&mut self, path: &Path, memory: &str, kind: WatchKind) -> Result<WatchView, String> {
        if self.dead {
            return Err(WATCHER_STOPPED_NOTE.into());
        }
        let canon = std::fs::canonicalize(path).map_err(|e| format!("cannot open that folder: {e}"))?;
        if !canon.is_dir() {
            return Err("that is not a folder".into());
        }
        if memory.trim().is_empty() {
            return Err("choose which project this folder feeds".into());
        }
        let canon_s = canon.to_string_lossy().into_owned();
        for rt in self.watches.values() {
            if rt.spec.memory != memory {
                continue;
            }
            let other = Path::new(&rt.spec.path);
            if canon == other {
                return Ok(self.view(&rt.spec.id).expect("installed watch has a view"));
            }
            if canon.starts_with(other) || other.starts_with(&canon) {
                return Err(format!(
                    "{canon_s} overlaps a folder this project already watches ({}) — watch one or the other",
                    rt.spec.path
                ));
            }
        }
        let id = format!("w{:x}{:04x}", now_ms(), rand::random::<u16>());
        self.install(WatchSpec {
            id: id.clone(),
            path: canon_s,
            memory: memory.to_string(),
            kind,
            paused: false,
            added_at_ms: now_ms(),
            max_files: self.tuning.max_files,
            max_file_mb: DEFAULT_MAX_FILE_MB,
            over_cap_ok: false,
            previous_paths: Vec::new(),
        });
        self.save_config()?;
        self.rescan(&id);
        Ok(self.view(&id).expect("installed watch has a view"))
    }

    pub fn remove(&mut self, id: &str) -> Result<(), String> {
        if self.watches.remove(id).is_none() {
            return Err("no such watch".into());
        }
        self.config.watches.retain(|w| w.id != id);
        self.forget_work(id);
        let _ = std::fs::remove_file(self.index_path(id));
        self.save_config()
    }

    fn forget_work(&mut self, id: &str) {
        self.pending.retain(|_, p| p.watch_id != id);
        self.waiting.retain(|_, w| w != id);
        self.denied.retain(|_, w| w != id);
        self.retry.retain(|r| job_watch(&r.0) != id);
        let ids: HashSet<PathBuf> = self.retry.iter().map(|r| job_path(&r.0).to_path_buf()).collect();
        self.attempts.retain(|p, _| ids.contains(p));
        self.failures.retain(|p, _| ids.contains(p));
        self.jobs.retain(|j| job_watch(j) != id);
    }

    pub fn set_paused(&mut self, id: &str, paused: bool) -> Result<(), String> {
        let rt = self.watches.get_mut(id).ok_or("no such watch")?;
        rt.spec.paused = paused;
        rt.status.state = if paused { "paused".into() } else { "scanning".into() };
        rt.status.detail = None;
        if paused {
            self.forget_work(id);
        }
        self.save_config()?;
        if !paused {
            self.rearm.insert(id.to_string());
            self.rescan(id);
        }
        Ok(())
    }

    /// The over-cap prompt's "watch it anyway", and the too-large prompt's "include bigger files".
    pub fn set_limits(&mut self, id: &str, over_cap_ok: Option<bool>, max_file_mb: Option<u64>) -> Result<(), String> {
        let rt = self.watches.get_mut(id).ok_or("no such watch")?;
        if let Some(ok) = over_cap_ok {
            rt.spec.over_cap_ok = ok;
        }
        if let Some(mb) = max_file_mb {
            rt.spec.max_file_mb = mb.clamp(1, 4096);
            rt.status.too_large.clear();
        }
        self.save_config()?;
        self.rescan(id);
        Ok(())
    }


    /// What the search for a moved folder needs, collected under the lock: the folder's old path
    /// and up to `FIND_SAMPLE` of the files it had indexed (relative path and the size the index
    /// holds), spread across the index in a fixed order. The probing itself runs outside the lock.
    pub fn candidates(&self, id: &str) -> (PathBuf, Vec<SampleFile>) {
        let Some(rt) = self.watches.get(id) else { return (PathBuf::new(), Vec::new()) };
        let root = PathBuf::from(&rt.spec.path);
        let mut files: Vec<SampleFile> = rt
            .index
            .iter()
            .filter(|(_, e)| e.doc_id.is_some())
            .filter_map(|(k, e)| {
                Path::new(k)
                    .strip_prefix(&root)
                    .ok()
                    .map(|r| SampleFile { rel: r.to_string_lossy().into_owned(), size: e.size })
            })
            .filter(|f| !f.rel.is_empty())
            .collect();
        files.sort_by(|a, b| a.rel.cmp(&b.rel));
        if files.len() > FIND_SAMPLE {
            let n = files.len();
            files = (0..FIND_SAMPLE).map(|i| files[i * n / FIND_SAMPLE].clone()).collect();
        }
        (root, files)
    }

    /// Would pointing watch `id` at `canon` collide with another watch of the same project? The
    /// answer is the sentence for the person; None when it is fine. Same rule and words as `add`.
    pub fn overlap_with_other(&self, id: &str, canon: &Path) -> Option<String> {
        let memory = &self.watches.get(id)?.spec.memory;
        let canon_s = canon.to_string_lossy();
        for other in self.watches.values() {
            if other.spec.id == id || &other.spec.memory != memory {
                continue;
            }
            let o = Path::new(&other.spec.path);
            if canon == o || canon.starts_with(o) || o.starts_with(canon) {
                return Some(format!(
                    "{canon_s} overlaps a folder this project already watches ({}) — watch one or the other",
                    other.spec.path
                ));
            }
        }
        None
    }

    /// Keep only the places a reconnect would accept: a legal watch folder (`validate_watch_root`)
    /// that no other watch of the project already covers. The rest is dropped silently.
    pub fn offerable(&self, id: &str, found: Vec<Candidate>, home: &Path) -> Vec<Candidate> {
        found
            .into_iter()
            .filter(|c| match validate_watch_root(Path::new(&c.path), home) {
                Ok(canon) => self.overlap_with_other(id, &canon).is_none(),
                Err(_) => false,
            })
            .collect()
    }

    /// The folder was moved: keep this watch (id, project, limits, paused or not), its index and
    /// its documents, and point it at `new_path`. Every indexed file is re-keyed under the new
    /// folder. A file that is there is marked missing, so the next scan asks the engine about it
    /// (the engine then records the new path; a file edited meanwhile comes back as a new version
    /// of its own document, via `was_root`; a file that did not change is re-linked without being
    /// read). A file that is not there keeps its state, so the ordinary "gone" flow archives it.
    /// Only for a watch whose folder is gone. A folder in which too few of the watch's files are
    /// found is not taken without `force`: the answer is `Reconnect::Confirm` and nothing changes.
    /// Validating the PATH (`validate_watch_root`) is the caller's.
    pub fn reconnect(&mut self, id: &str, new_path: &Path, force: bool) -> Result<Reconnect, String> {
        if self.dead {
            return Err(WATCHER_STOPPED_NOTE.into());
        }
        let rt = self.watches.get(id).ok_or("no such watch")?;
        if rt.spec.kind == WatchKind::Inbox {
            return Err("the Inbox folder is looked after by CanonGraph, so it cannot be pointed somewhere else".into());
        }
        let old = PathBuf::from(&rt.spec.path);
        let gone = matches!(std::fs::read_dir(&old), Err(e) if e.kind() == std::io::ErrorKind::NotFound);
        if !gone {
            return Err("this folder is still where it was, so there is nothing to reconnect".into());
        }
        let canon = std::fs::canonicalize(new_path).map_err(|e| format!("cannot open that folder: {e}"))?;
        if !canon.is_dir() {
            return Err("that is not a folder".into());
        }
        if let Some(msg) = self.overlap_with_other(id, &canon) {
            return Err(msg);
        }
        if !force {
            let (_, sample) = self.candidates(id);
            let matched = count_matches(&canon, &sample);
            if !sample.is_empty() && !meets_bar(matched, sample.len()) {
                return Ok(Reconnect::Confirm(NeedsConfirm {
                    needs_confirm: true,
                    path: canon.to_string_lossy().into_owned(),
                    matched,
                    sampled: sample.len(),
                }));
            }
        }
        let canon_s = canon.to_string_lossy().into_owned();
        let old_s = old.to_string_lossy().into_owned();
        // Build the new spec and index first; nothing is swapped in until the config is saved.
        let rt = self.watches.get_mut(id).expect("checked above");
        // Entries outside the old folder are kept as they are; the re-keyed ones go in AFTER them,
        // so a stale entry already sitting at a re-keyed key (the folder came back to an earlier
        // place) is replaced, never the other way round.
        let mut new_index: HashMap<String, IndexEntry> = HashMap::new();
        for (k, e) in &rt.index {
            if Path::new(k).strip_prefix(&old).is_err() {
                new_index.insert(k.clone(), e.clone());
            }
        }
        for (k, e) in &rt.index {
            if let Ok(rel) = Path::new(k).strip_prefix(&old) {
                let np = canon.join(rel);
                let mut e = e.clone();
                if std::fs::symlink_metadata(&np).is_ok() {
                    e.missing = true;
                }
                new_index.insert(np.to_string_lossy().into_owned(), e);
            }
        }
        let mut new_spec = rt.spec.clone();
        new_spec.previous_paths.push(old_s.clone());
        // Back to an earlier place: the current folder is never also a previous one.
        new_spec.previous_paths.retain(|p| *p != canon_s);
        let extra = new_spec.previous_paths.len().saturating_sub(PREVIOUS_PATHS_KEPT);
        new_spec.previous_paths.drain(..extra);
        new_spec.path = canon_s;
        let paused = new_spec.paused;
        let saved_spec = std::mem::replace(&mut rt.spec, new_spec);
        let saved_index = std::mem::replace(&mut rt.index, new_index);
        let saved_filter = std::mem::replace(&mut rt.filter, Filter::new(&canon));
        let saved_status = rt.status.clone();
        let saved_dirty = rt.dirty;
        rt.dirty = true;
        rt.status.too_large.clear();
        rt.status.detail = None;
        rt.status.state = if paused { "paused".into() } else { "scanning".into() };
        if let Err(e) = self.save_config() {
            let rt = self.watches.get_mut(id).expect("checked above");
            rt.spec = saved_spec;
            rt.index = saved_index;
            rt.filter = saved_filter;
            rt.status = saved_status;
            rt.dirty = saved_dirty;
            return Err(e);
        }
        self.forget_work(id);
        self.flush_indexes();
        self.emit(id, "reconnected", &canon, None, None, Some(format!("from {old_s}")));
        if !paused {
            self.rearm.insert(id.to_string());
            self.rescan(id);
        }
        Ok(Reconnect::Done(self.view(id).expect("installed watch has a view")))
    }

    /// The extensions the engine reads (its answer once known, the compiled-in list until then).
    fn exts(&self) -> HashSet<String> {
        self.exts.clone().unwrap_or_else(|| FALLBACK_EXTENSIONS.iter().map(|s| s.to_string()).collect())
    }

    /// Initial scan (on add, on resume, at startup, when access comes back): enqueue eligible
    /// files, archive files that vanished while we were not looking, and ASK before a huge
    /// folder is ingested.
    pub fn rescan(&mut self, id: &str) {
        self.rescan_with(id, false)
    }

    /// `quiet`: a safety-net rescan (periodic, after wake, after an FSEvents rescan notice) says
    /// nothing unless it found something. Either way an unchanged file — same size and mtime as
    /// the index — is not even queued: it is never re-read.
    pub fn rescan_with(&mut self, id: &str, quiet: bool) {
        let exts = self.exts();
        let wall = (self.wall_ms)();
        // Files already waiting (a cloud placeholder, a retry backing off) keep their own clock:
        // a rescan must not bypass the back-off.
        // (And a file already pending or queued is already on its way.)
        let busy: HashSet<PathBuf> = self.retry.iter().map(|r| job_path(&r.0).to_path_buf())
            .chain(self.waiting.keys().cloned())
            .chain(self.pending.keys().cloned())
            .chain(self.jobs.iter().map(|j| job_path(j).to_path_buf()))
            .collect();
        let Some(rt) = self.watches.get_mut(id) else { return };
        if rt.spec.paused {
            return;
        }
        let root = PathBuf::from(&rt.spec.path);
        rt.filter.reload();
        match std::fs::read_dir(&root) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return self.root_missing(id, &root),
            Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => return self.no_access(id, &root),
            _ => {}
        }
        let result = scan(&root, &rt.filter, &exts);
        if result.denied {
            return self.no_access(id, &root);
        }
        rt.status.last_scan_ms = Some(wall);
        rt.status.found = result.eligible;
        let limit = if rt.spec.over_cap_ok { HARD_MAX_FILES } else { rt.spec.max_files };
        if result.eligible > limit {
            let already = rt.status.state == "over_cap";
            rt.status.state = "over_cap".into();
            let detail = format!(
                "{} documents found — more than the {} this folder may add without asking",
                result.eligible, limit
            );
            rt.status.detail = Some(detail.clone());
            if !(quiet && already) {
                self.emit(id, "cap_exceeded", &root, None, Some("too_many_files".into()), Some(detail));
            }
            return;
        }
        rt.status.state = "watching".into();
        rt.status.detail = None;
        let vanished: Vec<PathBuf> = rt
            .index
            .iter()
            .filter(|(p, e)| !e.missing && e.doc_id.is_some() && !Path::new(p).exists())
            .map(|(p, _)| PathBuf::from(p))
            .collect();
        let now = Instant::now();
        let mut fresh = 0usize;
        let mut queue = Vec::new();
        for f in &result.files {
            if busy.contains(f) {
                continue;
            }
            let key = f.to_string_lossy();
            match rt.index.get(key.as_ref()) {
                Some(e) if !e.missing && stat_matches(f, e) => continue, // unchanged: never re-read
                Some(e) if !e.missing => {}
                _ => fresh += 1,
            }
            queue.push(f.clone());
        }
        let changed = queue.len();
        for f in queue {
            self.pending.entry(f).or_insert(Pending { watch_id: id.to_string(), due: now, last: None, defer: 0 });
        }
        if !quiet || changed > 0 || !vanished.is_empty() {
            self.emit(id, "scanned", &root, None, None, Some(format!(
                "{} documents ({fresh} new, {} changed since last time; {} ignored, {} not a readable format){}",
                result.eligible, changed - fresh, result.ignored, result.unsupported,
                unsupported_summary(&result))));
        }
        // cg33f: a vanished file goes through the same two-look, deferred deletion as an FSEvents
        // one — NOT straight to a Gone job. A rescan that lands just after a folder was renamed
        // inside the watch (the periodic one, or after a wake) finds the old paths gone and the new
        // ones "new" at once; archiving first would report every moved file missing on the way.
        let due = now + self.tuning.stable_window;
        for p in vanished {
            self.pending.entry(p).or_insert(Pending { watch_id: id.to_string(), due, last: Some(GONE), defer: 0 });
        }
    }

    fn root_missing(&mut self, id: &str, root: &Path) {
        if let Some(rt) = self.watches.get_mut(id) {
            if rt.status.state == "missing_root" {
                return;
            }
            rt.status.state = "missing_root".into();
            rt.status.detail = Some("the folder no longer exists (moved, renamed or deleted)".into());
        }
        self.emit(id, "error", root, None, Some("missing_root".into()), None);
    }

    fn no_access(&mut self, id: &str, root: &Path) {
        if let Some(rt) = self.watches.get_mut(id) {
            if rt.status.state == "no_access" {
                return;
            }
            rt.status.state = "no_access".into();
            rt.status.detail = Some(
                "CanonGraph can no longer read this folder. Allow it in System Settings → Privacy & \
                 Security → Files and Folders, or remove the folder and add it again."
                    .into(),
            );
        }
        self.emit(id, "no_access", root, None, Some("permission_denied".into()), None);
    }

    /// Every watch whose root contains `path` (watches of different memories may overlap; each
    /// gets the file).
    fn owners(&self, path: &Path) -> Vec<String> {
        self.watches
            .values()
            .filter(|rt| !rt.spec.paused && rt.status.state != "over_cap" && path.starts_with(&rt.spec.path))
            .map(|rt| rt.spec.id.clone())
            .collect()
    }

    /// A filesystem event touched `path`. Cheap: it only (re)arms the debounce timer.
    pub fn on_event(&mut self, path: &Path) {
        let exts = self.exts();
        for id in self.owners(path) {
            let Some(rt) = self.watches.get_mut(&id) else { continue };
            if path.parent() == Some(Path::new(&rt.spec.path))
                && path.file_name().map(|n| n == ".canongraphignore").unwrap_or(false)
            {
                rt.filter.reload();
                continue;
            }
            if path == Path::new(&rt.spec.path) || rt.filter.reason(path, path.is_dir()).is_some() {
                continue;
            }
            let key = path.to_string_lossy().into_owned();
            let is_new = !self.pending.contains_key(path)
                && !rt.index.contains_key(&key)
                && path.is_file()
                && exts.contains(&ext_of(path));
            let due = Instant::now() + self.tuning.debounce;
            self.pending.insert(path.to_path_buf(), Pending { watch_id: id.clone(), due, last: None, defer: 0 });
            if is_new {
                self.emit(&id, "queued", path, None, None, None);
            }
        }
    }

    /// The watcher thread died: no folder is being watched any more, and each one says so.
    pub fn mark_all_error(&mut self, note: &str) {
        self.dead = true;
        let ids: Vec<String> = self.watches.keys().cloned().collect();
        for id in ids {
            let path = self.watches.get_mut(&id).map(|rt| {
                rt.status.state = "error".into();
                rt.status.detail = Some(note.into());
                rt.status.live = false;
                PathBuf::from(&rt.spec.path)
            });
            if let Some(p) = path {
                self.emit(&id, "error", &p, None, Some("watcher_stopped".into()), Some(note.into()));
            }
        }
    }

    /// One cheap pass (under the lock): stability checks, retries, placeholder/access rechecks.
    /// Anything slow it finds is pushed onto `jobs`.
    pub fn tick(&mut self) {
        let now = Instant::now();
        let due: Vec<PathBuf> = self.pending.iter().filter(|(_, p)| p.due <= now).map(|(k, _)| k.clone()).collect();
        for path in due {
            self.check_due(&path);
        }
        let (ready, later): (Vec<_>, Vec<_>) = std::mem::take(&mut self.retry).into_iter().partition(|r| r.1 <= now);
        self.retry = later;
        for (job, _) in ready {
            match job {
                // A file is re-proven stable before it is retried: it may have changed meanwhile.
                Job::File { watch_id, path, .. } => {
                    self.pending.insert(path, Pending { watch_id, due: now, last: None, defer: 0 });
                }
                gone @ Job::Gone { .. } => self.jobs.push_back(gone),
            }
        }
        // cg33f: a wake from sleep — the wall clock ran ahead of the monotonic one.
        let wall = (self.wall_ms)();
        if let Some((w0, m0)) = self.last_clock {
            let mono = now.duration_since(m0).as_millis() as u64;
            if wall.saturating_sub(w0) > mono + WAKE_GAP.as_millis() as u64 {
                self.on_wake();
            }
        }
        self.last_clock = Some((wall, now));
        // cg33f: rescans asked for by FSEvents (dropped events) or a stream error, coalesced.
        let asked: Vec<String> = self.rescan_due.iter().filter(|(_, t)| **t <= now).map(|(k, _)| k.clone()).collect();
        for id in asked {
            self.rescan_due.remove(&id);
            self.rescan_with(&id, true);
        }
        // cg33f: the periodic safety net.
        if now.duration_since(self.last_full_rescan) >= self.tuning.rescan_every {
            self.last_full_rescan = now;
            for id in self.active_ids() {
                self.rescan_with(&id, true);
            }
        }
        if now.duration_since(self.last_recheck) >= self.tuning.recheck {
            self.last_recheck = now;
            let waiting: Vec<(PathBuf, String)> = self.waiting.iter().map(|(p, w)| (p.clone(), w.clone())).collect();
            for (p, id) in waiting {
                match std::fs::symlink_metadata(&p) {
                    Ok(m) if !self.dataless(&p, &m) => {
                        self.waiting.remove(&p);
                        self.pending.insert(p, Pending { watch_id: id, due: now, last: None, defer: 0 });
                    }
                    Err(_) => {
                        self.waiting.remove(&p);
                    }
                    _ => {}
                }
            }
            self.check_access();
        }
    }

    fn active_ids(&self) -> Vec<String> {
        let mut ids: Vec<String> = self.watches.values().filter(|rt| !rt.spec.paused).map(|rt| rt.spec.id.clone()).collect();
        ids.sort();
        ids
    }

    /// cg33f: the Mac woke up. Streams may have died or dropped events while it slept: re-arm
    /// every one and rescan every folder (stat only — unchanged files are not re-read).
    pub fn on_wake(&mut self) {
        self.last_full_rescan = Instant::now();
        for id in self.active_ids() {
            self.rearm.insert(id.clone());
            self.rescan_with(&id, true);
        }
    }

    /// cg33f: FSEvents said "events were dropped, rescan" (or the stream reported an error).
    /// Coalesced: a burst of notices is one rescan, a debounce later.
    pub fn request_rescan(&mut self, id: &str) {
        if self.watches.contains_key(id) {
            let due = Instant::now() + self.tuning.debounce;
            self.rescan_due.entry(id.to_string()).or_insert(due);
        }
    }

    /// The watches whose FSEvents stream the watcher thread must (re)start.
    pub fn take_rearm(&mut self) -> Vec<String> {
        let mut v: Vec<String> = self.rearm.drain().filter(|id| self.watches.contains_key(id)).collect();
        v.sort();
        v
    }

    pub fn set_live(&mut self, id: &str, live: bool) {
        if let Some(rt) = self.watches.get_mut(id) {
            rt.status.live = live;
        }
    }

    fn check_access(&mut self) {
        let roots: Vec<(String, PathBuf, String)> = self
            .watches
            .values()
            .filter(|rt| !rt.spec.paused)
            .map(|rt| (rt.spec.id.clone(), PathBuf::from(&rt.spec.path), rt.status.state.clone()))
            .collect();
        for (id, root, state) in roots {
            match std::fs::read_dir(&root) {
                Ok(_) if state == "no_access" || state == "missing_root" => {
                    // Back: the stream that watched it may be gone with it — start a new one.
                    self.rearm.insert(id.clone());
                    self.rescan(&id)
                }
                Ok(_) if !self.watches.get(&id).map(|rt| rt.status.live).unwrap_or(true) => {
                    self.rearm.insert(id.clone()); // a stream that could not be started: retry
                }
                Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => self.no_access(&id, &root),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => self.root_missing(&id, &root),
                _ => {}
            }
        }
    }

    fn dataless(&self, path: &Path, meta: &std::fs::Metadata) -> bool {
        if let Some(f) = &self.dataless_override {
            if f(path) {
                return true;
            }
        }
        is_dataless(meta)
    }

    fn check_due(&mut self, path: &Path) {
        let Some(p) = self.pending.remove(path) else { return };
        let id = p.watch_id.clone();
        if !self.watches.contains_key(&id) {
            return;
        }
        let meta = match std::fs::symlink_metadata(path) {
            Ok(m) => m,
            Err(_) => {
                // Gone — but a RENAME is two events (old path gone, new path present) with no
                // ordering guarantee. Looking twice, a window apart, lets the new half be proven
                // stable in the same pass; `next_job` then runs it first, it resolves as a MOVE,
                // and the old path is no longer in the index by the time its Gone job runs.
                //
                // cg33f: a FOLDER renamed inside the watch is worse — its files' new paths are found
                // by walking the new folder and still need two looks, so the old folder's deletion
                // would run first and archive every file before the moves are recognised. A
                // deletion therefore waits (bounded, `GONE_MAX_DEFER` windows) while files of the
                // same watch are still being proven stable.
                if p.last == Some(GONE) {
                    let proving = self.pending.values().any(|q| q.watch_id == id && q.last != Some(GONE));
                    if proving && p.defer < GONE_MAX_DEFER {
                        let due = Instant::now() + self.tuning.stable_window;
                        self.pending.insert(path.to_path_buf(), Pending { watch_id: id, due, last: Some(GONE), defer: p.defer + 1 });
                    } else {
                        self.jobs.push_back(Job::Gone { watch_id: id, path: path.to_path_buf() });
                    }
                } else {
                    let due = Instant::now() + self.tuning.stable_window;
                    self.pending.insert(path.to_path_buf(), Pending { watch_id: id, due, last: Some(GONE), defer: 0 });
                }
                return;
            }
        };
        if meta.file_type().is_symlink() {
            return;
        }
        if meta.is_dir() {
            // A folder moved or copied in: its files may never produce events of their own.
            let exts = self.exts();
            let rt = &self.watches[&id];
            if rt.filter.reason(path, true).is_some() {
                return;
            }
            let found: Vec<PathBuf> = scan_subtree(path, &rt.filter, &exts)
                .into_iter()
                .filter(|f| match rt.index.get(f.to_string_lossy().as_ref()) {
                    Some(e) => e.missing || !stat_matches(f, e),
                    None => true,
                })
                .collect();
            let now = Instant::now();
            for f in found {
                self.pending.entry(f).or_insert(Pending { watch_id: id.clone(), due: now, last: None, defer: 0 });
            }
            return;
        }
        if !meta.is_file() || self.watches[&id].filter.reason(path, false).is_some() {
            return;
        }
        if self.dataless(path, &meta) {
            // Evicted by "Optimize Mac Storage" AFTER we read it: a placeholder keeps its logical
            // size and mtime, so an index match means nothing changed — leave it alone, silently.
            let key = path.to_string_lossy();
            let mut relink = false;
            if let Some(e) = self.watches[&id].index.get(key.as_ref()) {
                if !e.missing && e.size == meta.len() && e.mtime_ns == mtime_ns(&meta) {
                    return;
                }
                // A re-keyed entry (its folder was reconnected) that did not change: record its new
                // place without waiting for the download and without reading it.
                relink = e.missing && e.doc_id.is_some() && !e.sha256.is_empty() && e.size == meta.len() && e.mtime_ns == mtime_ns(&meta);
            }
            if relink {
                let job = Job::File { watch_id: id, path: path.to_path_buf(), size: meta.len(), mtime_ns: mtime_ns(&meta) };
                if !self.jobs.contains(&job) {
                    self.jobs.push_back(job);
                }
                return;
            }
            // NEVER read it: that is what makes the provider download it. Wait until it is local.
            if self.waiting.insert(path.to_path_buf(), id.clone()).is_none() {
                self.emit(&id, "waiting_download", path, None, Some("not_downloaded".into()), Some(
                    "stored in the cloud only — it will be added once it is downloaded to this Mac".into()));
            }
            return;
        }
        let stat = (meta.len(), mtime_ns(&meta));
        if p.last != Some(stat) {
            // Not yet proven stable: look again after the window. A file still being written (a
            // download, a copy, an export) changes size or mtime between the two looks.
            let due = Instant::now() + self.tuning.stable_window;
            self.pending.insert(path.to_path_buf(), Pending { watch_id: id, due, last: Some(stat), defer: 0 });
            return;
        }
        let job = Job::File { watch_id: id, path: path.to_path_buf(), size: stat.0, mtime_ns: stat.1 };
        if !self.jobs.contains(&job) {
            self.jobs.push_back(job);
        }
    }

    /// Files before deletions (see `check_due`): a move must be recognised as a move.
    pub fn next_job(&mut self) -> Option<Job> {
        match self.jobs.iter().position(|j| matches!(j, Job::File { .. })) {
            Some(i) => self.jobs.remove(i),
            None => self.jobs.pop_front(),
        }
    }

    fn remember(&mut self, id: &str, key: &str, size: u64, mtime: u64, sha: &str, doc_id: Option<String>) {
        self.remember_why(id, key, size, mtime, sha, doc_id, None, None)
    }

    /// `reason`/`detail`: why the engine did not add it (only with `doc_id` None).
    #[allow(clippy::too_many_arguments)]
    fn remember_why(&mut self, id: &str, key: &str, size: u64, mtime: u64, sha: &str, doc_id: Option<String>,
                    reason: Option<String>, detail: Option<String>) {
        if let Some(rt) = self.watches.get_mut(id) {
            let (reason, detail) = if doc_id.is_some() { (None, None) } else { (reason, detail) };
            rt.index.insert(key.to_string(), IndexEntry {
                size, mtime_ns: mtime, sha256: sha.to_string(), doc_id, missing: false, reason, detail,
            });
            rt.dirty = true;
        }
    }

    /// Try `job` again later, backing off exponentially per file (cg33). `counts`: the engine
    /// FAILED on this file (a 5xx) — bounded by `MAX_ENGINE_FAILURES`, after which the file is
    /// remembered as declined and left alone until its size or mtime changes. A busy or absent
    /// engine backs off the same way but is never given up on.
    fn retry_later(&mut self, job: Job, counts: bool) {
        self.retry_later_at(job, counts, Duration::ZERO, None)
    }

    /// `retry_later`, waiting at least `at_least` (the engine's own `retry_after_s`), and giving
    /// up — after `MAX_ENGINE_FAILURES` — with `why` (reason, detail) instead of `engine_failed`.
    fn retry_later_at(&mut self, job: Job, counts: bool, at_least: Duration, why: Option<(String, Option<String>)>) {
        let path = job_path(&job).to_path_buf();
        let n = {
            let e = self.attempts.entry(path.clone()).or_insert(0);
            *e += 1;
            *e
        };
        if counts {
            let failures = self.failures.entry(path.clone()).or_insert(0);
            *failures += 1;
            if *failures >= MAX_ENGINE_FAILURES {
                self.failures.remove(&path);
                self.attempts.remove(&path);
                let id = job_watch(&job).to_string();
                let (reason, detail) = why.unwrap_or_else(|| {
                    ("engine_failed".into(), Some(format!("the engine failed on it {MAX_ENGINE_FAILURES} times")))
                });
                if let Job::File { size, mtime_ns, .. } = &job {
                    let key = path.to_string_lossy().into_owned();
                    self.remember_why(&id, &key, *size, *mtime_ns, "", None, Some(reason.clone()), detail);
                }
                self.emit(&id, "skipped", &path, None, Some(reason), Some(format!(
                    "the engine could not read this file {MAX_ENGINE_FAILURES} times — it will be \
                     tried again when the file changes")));
                return;
            }
        }
        let factor = 1u32 << (n.saturating_sub(1)).min(16);
        let delay = self.tuning.retry.saturating_mul(factor).min(RETRY_BACKOFF_MAX.max(self.tuning.retry))
            .max(at_least.min(RETRY_BACKOFF_MAX));
        let when = Instant::now() + delay;
        if !self.retry.iter().any(|r| job_path(&r.0) == job_path(&job)) {
            self.retry.push((job, when));
        }
    }

    /// The engine took (or answered about) this file: its retry count starts over.
    fn settled(&mut self, path: &Path) {
        self.attempts.remove(path);
        self.failures.remove(path);
    }

    fn engine_failed(&mut self, job: Job, e: EngineErr) {
        let id = job_watch(&job).to_string();
        let path = job_path(&job).to_path_buf();
        match e {
            EngineErr::Http { status: 404, body } if body.get("reason").and_then(|v| v.as_str()) == Some("unknown_memory") => {
                // The memory this folder feeds is gone: stop, say so, keep the watch for the user.
                if let Some(rt) = self.watches.get_mut(&id) {
                    rt.spec.paused = true;
                    rt.status.state = "error".into();
                    rt.status.detail = Some(format!("the project “{}” no longer exists", rt.spec.memory));
                }
                self.forget_work(&id);
                let _ = self.save_config();
                self.emit(&id, "error", &path, None, Some("unknown_memory".into()), None);
            }
            // Starting, restarting, busy, or a transient failure: try again shortly.
            EngineErr::Unavailable(_) | EngineErr::Http { status: 409 | 423 | 503, .. } => self.retry_later(job, false),
            EngineErr::Http { status: 500..=599, .. } => self.retry_later(job, true),
            EngineErr::Http { status, body } => {
                let reason = body.get("reason").and_then(|v| v.as_str()).unwrap_or("engine_error").to_string();
                let detail = body.get("error").and_then(|v| v.as_str()).map(|s| format!("{status}: {s}"));
                self.emit(&id, "error", &path, None, Some(reason), detail);
            }
        }
    }
}

/// cg360: the engine refused a record because the document's source row sits at another path.
/// A 409 with any other reason (the project in use, the store busy) is transient: retry it.
fn source_elsewhere(body: &Value) -> bool {
    body.get("reason").and_then(|v| v.as_str()) == Some("source_elsewhere")
}

/// Run one job with the lock RELEASED for the slow parts (hashing, HTTP).
pub fn run_job(core: &Mutex<Core>, job: Job) {
    match job.clone() {
        Job::File { watch_id, path, size, mtime_ns } => ingest_one(core, job, &watch_id, &path, size, mtime_ns),
        Job::Gone { watch_id, path } => archive_gone(core, job, &watch_id, &path),
    }
}

fn ingest_one(core: &Mutex<Core>, job: Job, id: &str, path: &Path, size: u64, mtime: u64) {
    let key = path.to_string_lossy().into_owned();
    let (memory, root, max_bytes, mut prior, exts, link, was_roots) = {
        let c = lock(core);
        let Some(rt) = c.watches.get(id) else { return };
        if rt.spec.paused {
            return;
        }
        (rt.spec.memory.clone(), rt.spec.path.clone(), rt.spec.max_file_mb.saturating_mul(1024 * 1024),
         rt.index.get(&key).cloned(), c.exts(), c.link.clone(), rt.spec.previous_paths.iter().rev().cloned().collect::<Vec<String>>())
    };
    if !exts.contains(&ext_of(path)) {
        return;
    }
    if let Some(e) = &prior {
        if !e.missing && e.size == size && e.mtime_ns == mtime {
            return; // known and untouched
        }
    }
    // A re-keyed file (its folder was reconnected) that did not change: the engine already holds its
    // document, so only its place is recorded. Nothing is read - a cloud-only placeholder stays
    // where it is.
    if let Some(e) = prior.clone() {
        if e.missing && e.doc_id.is_some() && e.size == size && e.mtime_ns == mtime && !e.sha256.is_empty() {
            let doc_id = e.doc_id.clone().unwrap_or_default();
            // The engine moves the document's row only when it is still at this file's place
            // before the move (under any previous folder of the watch, newest first). A byte-copy
            // carries the ORIGINAL's document id; its answer is 409 and it is read like any file.
            let expect: Vec<String> = match path.strip_prefix(&root) {
                Ok(rel) if !rel.as_os_str().is_empty() => was_roots.iter()
                    .map(|w| Path::new(w).join(rel).to_string_lossy().into_owned()).collect(),
                _ => Vec::new(),
            };
            let body = json!({"doc_id": doc_id, "path": key, "state": "present", "root": root,
                              "sha256": e.sha256, "watch_id": id, "profile": memory,
                              "expect_paths": expect});
            match link.post("/api/v1/sources/record", body) {
                Ok(_) => {
                    let mut c = lock(core);
                    c.settled(path);
                    c.remember(id, &key, size, mtime, &e.sha256, e.doc_id.clone());
                    return;
                }
                // 404 "unknown_document": the document was forgotten meanwhile - this file is new
                // again. Any other 404 (the memory is gone or not up) is an ordinary engine failure.
                Err(EngineErr::Http { status: 404, body }) if body.get("reason").and_then(|v| v.as_str()) == Some("unknown_document") => {
                    let mut c = lock(core);
                    if let Some(rt) = c.watches.get_mut(id) {
                        rt.index.remove(&key);
                        rt.dirty = true;
                    }
                    prior = None;
                }
                // 409: the row is somewhere else (a byte-copy, or nothing to re-link). Keep the
                // entry but blank its sha so it is never re-linked again; read it the ordinary way.
                Err(EngineErr::Http { status: 409, ref body }) if source_elsewhere(body) => {
                    let mut c = lock(core);
                    if let Some(rt) = c.watches.get_mut(id) {
                        if let Some(ent) = rt.index.get_mut(&key) {
                            ent.sha256.clear();
                            rt.dirty = true;
                        }
                    }
                    if let Some(p) = prior.as_mut() {
                        p.sha256.clear();
                    }
                }
                Err(e) => return lock(core).engine_failed(job, e),
            }
        }
    }
    if size > max_bytes {
        let mut c = lock(core);
        let Some(rt) = c.watches.get_mut(id) else { return };
        if !rt.status.too_large.contains(&key) {
            rt.status.too_large.push(key.clone());
        }
        let detail = format!("{} MB is over this folder's {} MB limit", size / (1024 * 1024), max_bytes / (1024 * 1024));
        c.emit(id, "skipped", path, None, Some("too_large".into()), Some(detail));
        return;
    }
    // cg33f: evicted to the cloud between the stability check and now? Reading it would download
    // it. Back to waiting (checked again at the next recheck), never read.
    if let Ok(meta) = std::fs::symlink_metadata(path) {
        let mut c = lock(core);
        if c.dataless(path, &meta) {
            if c.waiting.insert(path.to_path_buf(), id.to_string()).is_none() {
                c.emit(id, "waiting_download", path, None, Some("not_downloaded".into()), Some(
                    "stored in the cloud only — it will be added once it is downloaded to this Mac".into()));
            }
            return;
        }
    }
    let sha = match sha256_file(path) {
        Ok(s) => s,
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => {
            // cg33f: said ONCE (not at every rescan), and NOT remembered as declined: fixing a
            // file's permissions changes no size or mtime, so a remembered refusal would never be
            // lifted. The next rescan simply tries the open again (cheap; nothing is read).
            let mut c = lock(core);
            if c.denied.insert(path.to_path_buf(), id.to_string()).is_none() {
                c.emit(id, "skipped", path, None, Some("permission_denied".into()), Some(
                    "CanonGraph is not allowed to read this file — it will be added once it is readable".into()));
            }
            return;
        }
        Err(_) => {
            lock(core).jobs.push_back(Job::Gone { watch_id: id.to_string(), path: path.to_path_buf() });
            return;
        }
    };
    if let Some(e) = &prior {
        if !e.missing && e.sha256 == sha {
            // Touched (mtime), not changed: remember the new stat, say nothing.
            let doc = e.doc_id.clone();
            lock(core).remember(id, &key, size, mtime, &sha, doc);
            return;
        }
    }

    let rel = path.strip_prefix(&root).map(|r| r.to_string_lossy().into_owned()).unwrap_or_default();
    // A reconnected folder: where this file was before the move, so the engine can tell "the same
    // file, edited meanwhile" from a stranger with the same name.
    let was: String = if was_roots.is_empty() || rel.is_empty() {
        String::new()
    } else {
        let mut s = String::new();
        for w in &was_roots {
            s.push_str(&format!("&was_root={}", enc(w)));
        }
        s.push_str(&format!("&root={}&watch_id={}", enc(&root), enc(id)));
        s
    };
    let q = format!("/api/v1/sources/resolve?sha256={sha}&path={}&rel={}&profile={}{was}", enc(&key), enc(&rel), enc(&memory));
    let resolved = match link.get(&q) {
        Ok(v) => v,
        Err(e) => return lock(core).engine_failed(job, e),
    };
    let doc_id = resolved.get("doc_id").and_then(|v| v.as_str()).unwrap_or_default().to_string();
    let why = resolved.get("why").and_then(|v| v.as_str()).unwrap_or("new").to_string();
    let out = match link.post("/api/v1/ingest_file", json!({"path": key, "doc_id": doc_id, "profile": memory})) {
        Ok(v) => v,
        Err(EngineErr::Http { status: 400, body }) => {
            // A refusal about THIS file (outside the ingest roots, hidden, unreadable).
            let reason = body.get("reason").and_then(|v| v.as_str()).unwrap_or("refused").to_string();
            let detail = body.get("error").and_then(|v| v.as_str()).map(String::from);
            let mut c = lock(core);
            c.settled(path);
            if reason == "unreadable" {
                // The ENGINE could not open it (a permission): like our own open failing above —
                // said once, retried by rescans, never remembered as a verdict on the bytes.
                if c.denied.insert(path.to_path_buf(), id.to_string()).is_none() {
                    c.emit(id, "skipped", path, None, Some("permission_denied".into()), detail);
                }
                return;
            }
            c.remember_why(id, &key, size, mtime, &sha, None, Some(reason.clone()), detail.clone());
            c.emit(id, "skipped", path, None, Some(reason), detail);
            return;
        }
        Err(e) => return lock(core).engine_failed(job, e),
    };
    if out.get("extracted").and_then(|v| v.as_bool()) != Some(true) && out.get("retry_after_s").is_some() {
        // cg33f: a TRANSIENT failure (the file locked, the memory busy, the disk full): the engine
        // says when it will try again itself. Remembering it as declined would leave the file
        // unadded — and its "watched from" badge unrecorded — until it next changed. Ask again
        // then, a bounded number of times (`MAX_ENGINE_FAILURES`), never sooner than the engine.
        let reason = out.get("reason_code").and_then(|v| v.as_str()).unwrap_or("engine_busy").to_string();
        let detail = out.get("reason").and_then(|v| v.as_str()).map(String::from);
        let after = Duration::from_secs(out.get("retry_after_s").and_then(|v| v.as_u64()).unwrap_or(0));
        return lock(core).retry_later_at(job, true, after, Some((reason, detail)));
    }
    if out.get("extracted").and_then(|v| v.as_bool()) != Some(true) {
        let reason = out.get("reason_code").and_then(|v| v.as_str()).map(String::from).unwrap_or_else(|| {
            if out.get("install").is_some() { "extractor_missing".into() } else { "not_readable".into() }
        });
        let detail = out.get("reason").and_then(|v| v.as_str()).map(String::from);
        let mut c = lock(core);
        c.settled(path);
        c.remember_why(id, &key, size, mtime, &sha, None, Some(reason.clone()), detail.clone());
        c.emit(id, "skipped", path, None, Some(reason), detail);
        return;
    }
    let mut record_error = None;
    if why != "duplicate" {
        let body = json!({"doc_id": doc_id, "path": key, "state": "present", "root": root,
                          "sha256": sha, "watch_id": id, "profile": memory});
        if let Err(e) = link.post("/api/v1/sources/record", body) {
            // The document IS in; only the "watched from" badge is behind. Say so; no re-ingest.
            record_error = Some(format!("{e:?}"));
        }
    }

    let mut c = lock(core);
    c.settled(path);
    c.denied.remove(path);
    if let Some(err) = record_error {
        c.emit(id, "error", path, Some(doc_id.clone()), Some("record_failed".into()), Some(err));
    }
    if why == "moved" {
        if let Some(prev) = resolved.get("previous_path").and_then(|v| v.as_str()) {
            for rt in c.watches.values_mut() {
                if prev != key && rt.index.remove(prev).is_some() {
                    rt.dirty = true;
                }
            }
            // A reconnected watch holds the same file under its NEW folder too (re-keyed): drop that
            // entry as well when nothing is there any more (the file was renamed meanwhile).
            if let Some(rt) = c.watches.get_mut(id) {
                let rels: Vec<PathBuf> = rt.spec.previous_paths.iter()
                    .filter_map(|p| Path::new(prev).strip_prefix(p).ok().map(|r| r.to_path_buf())).collect();
                for rel in rels {
                    let k2 = Path::new(&rt.spec.path).join(rel).to_string_lossy().into_owned();
                    if k2 != key && !Path::new(&k2).exists() && rt.index.remove(&k2).is_some() {
                        rt.dirty = true;
                    }
                }
            }
            c.remember(id, &key, size, mtime, &sha, Some(doc_id.clone()));
            c.emit(id, "moved", path, Some(doc_id), None, Some(format!("from {prev}")));
            return;
        }
    }
    c.remember(id, &key, size, mtime, &sha, Some(doc_id.clone()));
    let kind = if out.get("unchanged").and_then(|v| v.as_bool()) == Some(true) { "unchanged" } else { "ingested" };
    let detail = match why.as_str() {
        "duplicate" => resolved.get("source_path").and_then(|v| v.as_str()).map(|s| format!("same content as {s}")),
        "same_content" => Some("already in this project — now linked to this file".into()),
        "name_taken" => Some(format!("another file already uses that name; added as {doc_id}")),
        _ => None,
    };
    c.emit(id, kind, path, Some(doc_id), None, detail);
}

/// `path` is gone. Every document fed from it (or from under it, for a folder) is marked
/// `missing` in the engine — ARCHIVED, facts kept. Forgetting stays an explicit act.
fn archive_gone(core: &Mutex<Core>, job: Job, id: &str, path: &Path) {
    let prefix = format!("{}/", path.to_string_lossy());
    let key = path.to_string_lossy().into_owned();
    let (memory, hits, link, root, prevs) = {
        let mut c = lock(core);
        c.waiting.remove(path);
        c.denied.remove(path);
        let Some(rt) = c.watches.get(id) else { return };
        let hits: Vec<(String, Option<String>)> = rt
            .index
            .iter()
            .filter(|(k, e)| !e.missing && (**k == key || k.starts_with(&prefix)))
            .map(|(k, e)| (k.clone(), e.doc_id.clone()))
            .collect();
        (rt.spec.memory.clone(), hits, c.link.clone(), rt.spec.path.clone(), rt.spec.previous_paths.clone())
    };
    for (k, doc) in hits {
        if Path::new(&k).exists() {
            continue; // an event about the folder; this file is still here
        }
        let mut elsewhere = false;
        if let Some(doc_id) = &doc {
            let mut expect = vec![k.clone()];
            if let Ok(rel) = Path::new(&k).strip_prefix(&root) {
                expect.extend(prevs.iter().rev().map(|p| Path::new(p).join(rel).to_string_lossy().into_owned()));
            }
            // Only when the document's source row is still at THIS path (or where this file was before a
            // reconnect): a byte-copy's entry
            // carries the original's id, and the copy going away must not archive the original.
            let r = link.post("/api/v1/sources/record", json!({"doc_id": doc_id, "path": k, "state": "missing", "profile": memory, "expect_paths": expect}));
            match r {
                // 404: the document was forgotten meanwhile — nothing left to archive.
                // 409 source_elsewhere: its source is elsewhere (or none) — this file was never its
                // source (a byte-copy). Any OTHER 409 (the project busy) is retried, as before.
                Ok(_) | Err(EngineErr::Http { status: 404, .. }) => {}
                Err(EngineErr::Http { status: 409, ref body }) if source_elsewhere(body) => elsewhere = true,
                Err(e) => return lock(core).engine_failed(job, e),
            }
        }
        let mut c = lock(core);
        if elsewhere {
            // The copy is gone and says nothing about the original's document: forget the copy's entry.
            if let Some(rt) = c.watches.get_mut(id) {
                rt.index.remove(&k);
                rt.dirty = true;
            }
            continue;
        }
        if let Some(rt) = c.watches.get_mut(id) {
            match (&doc, rt.index.get_mut(&k)) {
                (Some(_), Some(e)) => e.missing = true,
                (None, _) => {
                    rt.index.remove(&k);
                }
                _ => {}
            }
            rt.dirty = true;
        }
        if doc.is_some() {
            c.emit(id, "missing", Path::new(&k), doc, None, Some(
                "the file was deleted or moved out of the folder — its document and facts are kept".into()));
        }
    }
}

/// Ask the engine which formats it reads, once it answers (outside the lock).
pub fn refresh_formats(core: &Mutex<Core>) {
    let link = {
        let c = lock(core);
        if c.exts.is_some() {
            return;
        }
        c.link.clone()
    };
    if let Ok(v) = link.get("/api/v1/sources/formats") {
        if let Some(list) = v.get("extensions").and_then(|x| x.as_array()) {
            lock(core).exts = Some(list.iter().filter_map(|x| x.as_str().map(String::from)).collect());
        }
    }
}

/// Drive the core until nothing is left (or `limit` passes) — the worker's loop body, without
/// FSEvents. Used by the worker and by tests that want determinism.
#[cfg_attr(not(test), allow(dead_code))]
pub fn pump(core: &Mutex<Core>) {
    lock(core).tick();
    loop {
        let job = lock(core).next_job();
        match job {
            Some(j) => run_job(core, j),
            None => break,
        }
    }
    lock(core).flush_indexes();
}

fn scan_subtree(dir: &Path, filter: &Filter, exts: &HashSet<String>) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut queue = VecDeque::from([(dir.to_path_buf(), 0usize)]);
    let mut seen = 0usize;
    while let Some((d, depth)) = queue.pop_front() {
        let Ok(read) = std::fs::read_dir(&d) else { continue };
        for entry in read.flatten() {
            seen += 1;
            if seen > SCAN_MAX_ENTRIES {
                return out;
            }
            let p = entry.path();
            let Ok(m) = std::fs::symlink_metadata(&p) else { continue };
            if m.file_type().is_symlink() {
                continue;
            }
            if m.is_dir() {
                if filter.reason(&p, true).is_none() && depth < SCAN_MAX_DEPTH {
                    queue.push_back((p, depth + 1));
                }
            } else if m.is_file() && filter.reason(&p, false).is_none() && exts.contains(&ext_of(&p)) {
                out.push(p);
            }
        }
    }
    out
}

/// Shown on every folder when the watcher thread stopped unexpectedly.
const WATCHER_STOPPED_NOTE: &str = "Watching stopped unexpectedly. Restart CanonGraph to watch this folder again.";

/// The one plain line shown when the list of watched folders could not be read.
const CONFIG_BAD_NOTE: &str = "The list of watched folders could not be read, so no folders are watched. The old list was kept aside; add your folders again.";

/// Read `watches.json`. A missing file is a first run (empty list, no problem). A file that is there but
/// cannot be read or parsed (zero-length after a power loss, a newer format) is NOT an empty list:
/// it is moved aside to `watches.json.bad` (one kept) so the next save does not overwrite it, and the
/// second value says so. Pure over a folder: tested.
pub fn load_config(dir: &Path) -> (WatchConfig, bool) {
    let path = dir.join("watches.json");
    let bytes = match std::fs::read(&path) {
        Ok(b) => b,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return (WatchConfig::default(), false),
        Err(_) => return (set_aside(&path), true),
    };
    match serde_json::from_slice::<WatchConfig>(&bytes) {
        Ok(c) => (c, false),
        Err(_) => (set_aside(&path), true),
    }
}

fn set_aside(path: &Path) -> WatchConfig {
    let _ = crate::private_fs::set_aside_bad(path); // both names taken: the file stays where it is
    WatchConfig::default()
}

fn enc(s: &str) -> String {
    url::form_urlencoded::byte_serialize(s.as_bytes()).collect()
}

/// Write-temp-then-rename, no fsync: for the per-folder index files, a cache a rescan rebuilds, flushed
/// every second during an import under the core lock.
pub fn atomic_write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, bytes).map_err(io_err)?;
    std::fs::rename(&tmp, path).map_err(io_err)
}

/// As `atomic_write`, with the bytes on disk before they replace the good file: for `watches.json`,
/// the list a person made, written rarely.
pub fn atomic_write_synced(path: &Path, bytes: &[u8]) -> Result<(), String> {
    use std::io::Write;
    let tmp = path.with_extension("tmp");
    {
        let mut f = std::fs::File::create(&tmp).map_err(io_err)?;
        f.write_all(bytes).map_err(io_err)?;
        f.sync_all().map_err(io_err)?;
    }
    std::fs::rename(&tmp, path).map_err(io_err)
}

// ── the running watcher: FSEvents + a worker thread around `Core` ───────────────────────────

/// What the FSEvents callbacks send the worker thread.
enum Msg {
    Path(PathBuf),
    /// cg33f: FSEvents dropped events for this watch ("must scan subdirs"), or its stream reported
    /// an error: rescan it (coalesced).
    Rescan(String),
}

/// The FSEvents streams, one per watch, shared by the commands and the worker thread (which
/// re-arms them after a wake, when a folder comes back, or when a stream could not be started).
struct Streams {
    fs: Mutex<HashMap<String, notify::RecommendedWatcher>>,
    events: Sender<Msg>,
}

impl Streams {
    /// Start (or restart) the FSEvents stream for one watch. Records whether it is live.
    fn arm(&self, core: &Mutex<Core>, id: &str) {
        use notify::{RecursiveMode, Watcher as _};
        let Some(spec) = lock(core).specs().into_iter().find(|s| s.id == id) else { return };
        lock(&self.fs).remove(id);
        if spec.paused {
            lock(core).set_live(id, false);
            return;
        }
        let tx = self.events.clone();
        let wid = id.to_string();
        let handler = move |res: notify::Result<notify::Event>| match res {
            Ok(ev) => {
                if matches!(ev.kind, notify::EventKind::Access(_)) {
                    return;
                }
                if ev.need_rescan() {
                    let _ = tx.send(Msg::Rescan(wid.clone()));
                }
                for p in ev.paths {
                    let _ = tx.send(Msg::Path(p));
                }
            }
            Err(_) => {
                let _ = tx.send(Msg::Rescan(wid.clone()));
            }
        };
        let live = match notify::recommended_watcher(handler) {
            Ok(mut w) => {
                if w.watch(Path::new(&spec.path), RecursiveMode::Recursive).is_ok() {
                    lock(&self.fs).insert(id.to_string(), w);
                    true
                } else {
                    false
                }
            }
            Err(_) => false,
        };
        lock(core).set_live(id, live);
    }

    fn disarm(&self, core: &Mutex<Core>, id: &str) {
        lock(&self.fs).remove(id);
        lock(core).set_live(id, false);
    }
}

pub struct Watcher {
    pub core: Arc<Mutex<Core>>,
    streams: Arc<Streams>,
    stop: Arc<AtomicBool>,
}

impl Watcher {
    pub fn start(core: Core) -> Arc<Watcher> {
        let tick = core.tuning.tick;
        let core = Arc::new(Mutex::new(core));
        let (tx, rx): (Sender<Msg>, Receiver<Msg>) = channel();
        let stop = Arc::new(AtomicBool::new(false));
        let streams = Arc::new(Streams { fs: Mutex::new(HashMap::new()), events: tx });
        let w = Arc::new(Watcher { core: core.clone(), streams: streams.clone(), stop: stop.clone() });
        let ids: Vec<String> = lock(&core).specs().into_iter().map(|s| s.id).collect();
        for id in &ids {
            streams.arm(&core, id);
        }
        let worker_core = core.clone();
        std::thread::Builder::new()
            .name("cg-watch".into())
            .spawn(move || {
                let crash_core = worker_core.clone();
                let run = std::panic::AssertUnwindSafe(|| {
                let deliver = |c: &mut Core, m: Msg| match m {
                    Msg::Path(p) => c.on_event(&p),
                    Msg::Rescan(id) => c.request_rescan(&id),
                };
                refresh_formats(&worker_core);
                {
                    let mut c = lock(&worker_core);
                    for id in ids {
                        c.rescan(&id);
                    }
                }
                let mut last_formats = Instant::now();
                let mut last_tick: Instant;
                while !stop.load(Ordering::SeqCst) {
                    let mut batch = Vec::new();
                    match rx.recv_timeout(tick) {
                        Ok(m) => batch.push(m),
                        Err(RecvTimeoutError::Timeout) => {}
                        Err(RecvTimeoutError::Disconnected) => break,
                    }
                    while let Ok(m) = rx.try_recv() {
                        batch.push(m);
                    }
                    let rearm = {
                        let mut c = lock(&worker_core);
                        for m in batch {
                            deliver(&mut c, m);
                        }
                        c.tick();
                        c.take_rearm()
                    };
                    last_tick = Instant::now();
                    // cg33f: streams to (re)start — after a wake, a folder that came back, or a
                    // stream that could not be started. Outside the core lock.
                    for id in rearm {
                        streams.arm(&worker_core, &id);
                    }
                    // The slow part, one job at a time, lock released inside `run_job`. Events
                    // keep arriving on the channel meanwhile and are debounced on the next pass.
                    // cg33f: the index is flushed every second meanwhile, not only when the queue
                    // drains — an app killed an hour into a big import resumes where it stopped
                    // instead of re-reading every file it had already added.
                    let mut flushed = Instant::now();
                    while !stop.load(Ordering::SeqCst) {
                        let job = lock(&worker_core).next_job();
                        let Some(job) = job else { break };
                        run_job(&worker_core, job);
                        while let Ok(m) = rx.try_recv() {
                            deliver(&mut lock(&worker_core), m);
                        }
                        // the cheap pass after a job too: wake detection, stability and access checks
                        // must not wait for a whole queue (a first scan can be thousands of files)
                        if last_tick.elapsed() >= tick {
                            last_tick = Instant::now();
                            let rearm = {
                                let mut c = lock(&worker_core);
                                c.tick();
                                c.take_rearm()
                            };
                            for id in rearm {
                                streams.arm(&worker_core, &id);
                            }
                        }
                        if flushed.elapsed() >= Duration::from_secs(1) {
                            flushed = Instant::now();
                            lock(&worker_core).flush_indexes();
                        }
                    }
                    if last_formats.elapsed() > Duration::from_secs(5) {
                        last_formats = Instant::now();
                        refresh_formats(&worker_core);
                    }
                    lock(&worker_core).flush_indexes();
                }
                lock(&worker_core).flush_indexes();
                });
                // a panic here would end the watcher while every folder still said "watching"
                if std::panic::catch_unwind(run).is_err() {
                    lock(&crash_core).mark_all_error(WATCHER_STOPPED_NOTE);
                }
            })
            .expect("could not start the folder watcher thread");
        w
    }

    /// Start (or restart) the FSEvents stream for one watch.
    pub fn arm(&self, id: &str) {
        self.streams.arm(&self.core, id);
    }

    pub fn disarm(&self, id: &str) {
        self.streams.disarm(&self.core, id);
    }

    /// Test hook: drop a watch's FSEvents stream WITHOUT telling the core — what a stream that
    /// silently died across sleep looks like from the inside.
    #[cfg(test)]
    pub(crate) fn kill_stream_silently(&self, id: &str) {
        lock(&self.streams.fs).remove(id);
    }

    #[cfg(test)]
    pub(crate) fn stream_count(&self) -> usize {
        lock(&self.streams.fs).len()
    }

    pub fn add(&self, path: &Path, memory: &str, kind: WatchKind) -> Result<WatchView, String> {
        let view = lock(&self.core).add(path, memory, kind)?;
        if !lock(&self.streams.fs).contains_key(&view.spec.id) {
            self.arm(&view.spec.id);
        }
        Ok(lock(&self.core).view(&view.spec.id).unwrap_or(view))
    }

    /// Point a watch whose folder moved at its new place (see `Core::reconnect`); the new stream is
    /// started by the watcher thread (the core asks for a re-arm).
    pub fn reconnect(&self, id: &str, new_path: &Path, force: bool) -> Result<Reconnect, String> {
        self.disarm(id);
        let r = lock(&self.core).reconnect(id, new_path, force);
        if !matches!(r, Ok(Reconnect::Done(_))) {
            self.arm(id);
        }
        r
    }

    pub fn remove(&self, id: &str) -> Result<(), String> {
        self.disarm(id);
        lock(&self.core).remove(id)
    }

    pub fn shutdown(&self) {
        self.stop.store(true, Ordering::SeqCst);
        lock(&self.streams.fs).clear();
        lock(&self.core).flush_indexes();
    }
}

impl Drop for Watcher {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
    }
}


// ── a folder that moved ─────────────────────────────────────────────────────────────────────

/// How many filesystem probes (a stat or a directory listing) one search for a moved folder may use.
pub const FIND_BUDGET: usize = 4_000;
/// How many of a watch's indexed files are checked against a candidate, and how many candidates
/// are offered.
pub const FIND_SAMPLE: usize = 50;
pub const FIND_MAX_CANDIDATES: usize = 5;
/// How many earlier locations a watch remembers.
pub const PREVIOUS_PATHS_KEPT: usize = 3;

/// One file the watch had indexed: its path relative to the watch folder, and the size the index holds.
#[derive(Clone, Debug, PartialEq)]
pub struct SampleFile {
    pub rel: String,
    pub size: u64,
}

fn clean_sample(s: &[SampleFile]) -> Vec<SampleFile> {
    s.iter()
        .take(FIND_SAMPLE)
        .filter(|f| {
            let p = Path::new(&f.rel);
            !p.as_os_str().is_empty() && p.components().all(|c| matches!(c, Component::Normal(_)))
        })
        .cloned()
        .collect()
}

/// How many of `sample` are under `dir` with the SAME size (stat only; nothing is opened).
pub fn count_matches(dir: &Path, sample: &[SampleFile]) -> usize {
    clean_sample(sample)
        .iter()
        .filter(|f| std::fs::symlink_metadata(dir.join(&f.rel)).map(|m| m.is_file() && m.len() == f.size).unwrap_or(false))
        .count()
}

/// Enough of the sample is there to trust a folder: at least 60% of it, and at least 3 (or all of a
/// smaller sample). An empty sample proves nothing.
pub fn meets_bar(matched: usize, sampled: usize) -> bool {
    sampled > 0 && matched >= (sampled * 3 + 4) / 5 && matched >= sampled.min(3)
}

/// What `reconnect` answers: done, or "this folder holds too few of the watch's files - sure?".
#[derive(Clone, Debug, Serialize)]
#[serde(untagged)]
pub enum Reconnect {
    Done(WatchView),
    Confirm(NeedsConfirm),
}

#[derive(Clone, Debug, Serialize)]
pub struct NeedsConfirm {
    pub needs_confirm: bool,
    pub path: String,
    pub matched: usize,
    pub sampled: usize,
}

/// Where a vanished watched folder may have gone, with the evidence for it.
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Candidate {
    pub path: String,
    /// How many of the sampled files exist under `path`.
    pub matched: usize,
    pub sampled: usize,
}

struct Probes {
    left: usize,
    used: usize,
}

impl Probes {
    fn take(&mut self) -> bool {
        if self.left == 0 {
            return false;
        }
        self.left -= 1;
        self.used += 1;
        true
    }
    fn is_dir(&mut self, p: &Path) -> Option<bool> {
        if !self.take() {
            return None;
        }
        Some(std::fs::symlink_metadata(p).map(|m| m.is_dir()).unwrap_or(false))
    }
    fn same_size(&mut self, p: &Path, size: u64) -> Option<bool> {
        if !self.take() {
            return None;
        }
        Some(std::fs::symlink_metadata(p).map(|m| m.is_file() && m.len() == size).unwrap_or(false))
    }
    /// Visible child directories, by name. One probe for the listing and one per entry.
    fn child_dirs(&mut self, dir: &Path) -> Vec<PathBuf> {
        if !self.take() {
            return Vec::new();
        }
        let Ok(rd) = std::fs::read_dir(dir) else { return Vec::new() };
        let mut out = Vec::new();
        for e in rd.flatten() {
            if !self.take() {
                break;
            }
            let name = e.file_name();
            if name.to_string_lossy().starts_with('.') {
                continue;
            }
            if e.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                out.push(e.path());
            }
        }
        out.sort();
        out
    }
}

/// Where did the folder `missing` go? Cloud-drive clients sometimes rebuild their folders: the top
/// folder under the surviving ancestor gets a new name (or a leading part is dropped) and the
/// shape below it is kept. Looks beside it for the same tail, and keeps a place only if enough of
/// `sample_rel` (relative paths of files this watch had indexed) exist under it. Platform-neutral;
/// only stats and directory listings, never a file's contents (a cloud-only placeholder must not
/// be downloaded). `budget` caps the number of probes.
pub fn find_moved_root(missing: &Path, sample_rel: &[SampleFile], budget: usize) -> Vec<Candidate> {
    find_moved_root_counted(missing, sample_rel, budget).0
}

/// `find_moved_root`, and how many probes it used (the tests check the budget).
pub fn find_moved_root_counted(missing: &Path, sample_rel: &[SampleFile], budget: usize) -> (Vec<Candidate>, usize) {
    let sample: Vec<SampleFile> = clean_sample(sample_rel);
    if sample.is_empty() {
        return (Vec::new(), 0);
    }
    let mut pr = Probes { left: budget, used: 0 };
    let mut found: Vec<(PathBuf, usize)> = Vec::new();
    'search: {
        // the deepest ancestor that still exists
        let mut anc = missing;
        let a = loop {
            match pr.is_dir(anc) {
                Some(true) => break anc,
                Some(false) => match anc.parent() {
                    Some(p) => anc = p,
                    None => break 'search,
                },
                None => break 'search,
            }
        };
        let Ok(rest) = missing.strip_prefix(a) else { break 'search };
        let rest: Vec<&std::ffi::OsStr> = rest
            .components()
            .filter_map(|c| match c {
                Component::Normal(n) => Some(n),
                _ => None,
            })
            .collect();
        if rest.len() < 2 {
            break 'search; // the watched folder sat directly under the survivor: too little to go on
        }
        let tail = &rest[1..];
        // the tail, then the tail with leading parts dropped (never fewer than its last part)
        let suffixes: Vec<PathBuf> = (0..tail.len()).map(|k| tail[k..].iter().collect()).collect();
        for s in pr.child_dirs(a) {
            if s == missing {
                continue;
            }
            let mut hit: Option<PathBuf> = None;
            for suf in &suffixes {
                let p = s.join(suf);
                match pr.is_dir(&p) {
                    Some(true) => {
                        hit = Some(p);
                        break;
                    }
                    Some(false) => {}
                    None => break 'search,
                }
            }
            if hit.is_none() {
                'kids: for c in pr.child_dirs(&s) {
                    for suf in &suffixes {
                        let p = c.join(suf);
                        match pr.is_dir(&p) {
                            Some(true) => {
                                hit = Some(p);
                                break 'kids;
                            }
                            Some(false) => {}
                            None => break 'search,
                        }
                    }
                }
            }
            if let Some(p) = hit {
                let mut score = 0usize;
                for f in &sample {
                    match pr.same_size(&p.join(&f.rel), f.size) {
                        Some(true) => score += 1,
                        Some(false) => {}
                        None => break 'search, // out of probes mid-count: do not offer a half-counted place
                    }
                }
                found.push((p, score));
            }
        }
    }
    let mut out: Vec<Candidate> = found
        .into_iter()
        .filter(|(_, score)| meets_bar(*score, sample.len()))
        .map(|(p, score)| Candidate { path: p.to_string_lossy().into_owned(), matched: score, sampled: sample.len() })
        .collect();
    out.sort_by(|a, b| b.matched.cmp(&a.matched).then_with(|| a.path.cmp(&b.path)));
    out.truncate(FIND_MAX_CANDIDATES);
    (out, pr.used)
}

// ── where a watch may point ─────────────────────────────────────────────────────────────────

/// Refuse roots that are not a project folder: the whole disk, the home folder or an ancestor of
/// it ("never scan the home dir"), anything hidden, and ~/Library — EXCEPT the two places cloud
/// drives actually live (~/Library/CloudStorage/* for Drive/Dropbox/OneDrive/Box, and
/// ~/Library/Mobile Documents/* for iCloud Drive), which are exactly what watching should cover.
pub fn validate_watch_root(path: &Path, home: &Path) -> Result<PathBuf, String> {
    if !path.is_absolute() {
        return Err("choose a folder (an absolute path)".into());
    }
    let canon = std::fs::canonicalize(path).map_err(|e| format!("cannot open that folder: {e}"))?;
    if !canon.is_dir() {
        return Err("that is a file, not a folder — drop it on the window to add it once".into());
    }
    let home = std::fs::canonicalize(home).unwrap_or_else(|_| home.to_path_buf());
    if home.starts_with(&canon) {
        return Err("that folder contains your whole home folder — choose a project folder inside it".into());
    }
    if !canon.starts_with(&home) {
        return Err("CanonGraph can only read folders inside your home folder".into());
    }
    let rel = canon.strip_prefix(&home).unwrap();
    let parts: Vec<String> = rel.components().map(|c| c.as_os_str().to_string_lossy().into_owned()).collect();
    if parts.iter().any(|p| p.starts_with('.')) {
        return Err("hidden folders are where credentials and tool settings live — they are never watched".into());
    }
    if parts.first().map(|p| p == "Library").unwrap_or(false) {
        let cloud = parts.len() >= 3 && (parts[1] == "CloudStorage" || parts[1] == "Mobile Documents");
        if !cloud {
            return Err("~/Library holds app data, not documents — choose a project folder (cloud drives \
                        under ~/Library/CloudStorage are fine)".into());
        }
    }
    Ok(canon)
}

/// A memory name as a folder name: no path separators, no leading dot, never empty.
pub fn inbox_folder_name(memory: &str) -> String {
    let s: String = memory
        .chars()
        .map(|c| if matches!(c, '/' | ':' | '\\' | '\0') || c.is_control() { '-' } else { c })
        .collect();
    let s = s.trim().trim_start_matches('.').trim().to_string();
    if s.is_empty() { "memory".into() } else { s }
}

#[cfg(test)]
#[path = "watch_tests.rs"]
mod tests;

#[cfg(test)]
#[path = "watch_e2e.rs"]
mod e2e;
