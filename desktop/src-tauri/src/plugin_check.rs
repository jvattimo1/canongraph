// What Claude Code's CanonGraph PLUGIN will actually run — told truthfully (Settings → AI).
//
// THE BUG THIS FIXES. The card said "Connected through the plugin" whenever the plugin was
// installed. But the plugin's `.mcp.json` says `canongraph serve --profile default`: a BARE command
// name, resolved on the user's login PATH when Claude Code starts it, and a hard-coded memory. On
// the owner's Mac that name resolved to an old `uv tool install` in ~/.local/bin — an engine three
// days behind the app, without its graph work, conflicts or accounts — writing into the same memory
// files as the app, whose engine is newer. And it served `default`, not the memory open in the app.
// "Connected" was true and useless.
//
// WHAT THIS MODULE ANSWERS, without running anything the plugin would run:
//   1. the plugin's MCP entry: installed_plugins.json → installPath (else the newest cache dir),
//      `.mcp.json` first, else `plugin.json`'s inline `mcpServers`;
//   2. where its command resolves on the user's LOGIN PATH. A GUI app inherits launchd's PATH
//      (/usr/bin:/bin:/usr/sbin:/sbin), not the shell's, so the PATH is asked of the user's own
//      login shell (`$SHELL -l -i -c`, bounded by a timeout, once per app session and on "Check
//      again"); if that fails, the same user/Homebrew prefixes canongraph/desktop_clients.py
//      searches are used, user dirs first;
//   3. whether that file IS the app's engine: the app's `canongraph` / `canongraph-mcp` launcher,
//      a symlink to one, or a byte-identical copy;
//   4. if not, WHICH engine: its Python venv from the script's shebang, then — reading files only,
//      never importing or executing — its dist-info version and install date, its log-schema
//      version (`_MIGRATIONS` in backends/log_base.py) and its compatibility level
//      (`COMPAT_LEVEL` in engine_compat.py; absent = 0 = older than the marker). These are
//      compared with the values build.rs baked in from THIS tree. Executing `canongraph --version`
//      was rejected: it tells nothing here (the old and new engines both said 2.1.0), and running
//      an unknown engine to identify it would start the very program we are warning about;
//   5. which memory it serves: `--profile X` / `-p X` / `--profile=X` in its args, else
//      CANONGRAPH_PROFILE in its env, else the active pointer (~/.canongraph/config.json) — the
//      same precedence as canongraph/profile.py::resolve_profile. The app's open memory IS that
//      pointer (switching memories in the app calls `use_profile`), so an unpinned plugin follows
//      the app.
//
// THE TWO REPAIRS, both previewed in the UI and confirmed, both reversible, neither ever deleting:
//   * FIX (engine): the file PATH resolves `canongraph` to is RENAMED to
//     `canongraph.backup-<UTC stamp>` beside it (a symlink stays a symlink), and a symlink to the
//     app's `canongraph` launcher takes its place. Undo removes our link (only if it still points
//     at the launcher) and renames the newest backup back.
//   * SWITCH (memory): when the plugin PINS a memory with `--profile X`, the pin is removed from
//     its MCP entry, so the plugin follows the memory open in the app from then on — rather than
//     re-pinning it to today's memory, which would drift again at the next switch. The original is
//     copied to `<file>.canongraph-bak` first (once — a second Switch never overwrites the
//     original); the edit is TEXTUAL, only the two args tokens are removed, and it is accepted
//     only if the re-parsed JSON equals the original minus exactly that flag (other keys, other
//     servers, formatting and key order are untouched). Undo restores the backup. Why not a
//     `~/.claude.json` entry instead: a plugin server and a user server with the same command are
//     TWO servers (clients_rest.py documents this); and why not "make `default` follow the app":
//     `default` is a real memory with its own data on existing installs. A plugin UPDATE replaces
//     the cache directory and with it this edit; the next check then says so again. The plugin in
//     this repo no longer pins `default` (.mcp.json), so new plugin versions follow the app.
//
// Nothing here takes a path from the webview: every command re-runs detection and acts on what IT
// found, so the page can ask for "fix" or "switch", never for "rename this file".

use crate::engine_facts::{parse_compat_level, parse_schema_version};
use crate::launcher;
use serde::Serialize;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub(crate) const BACKUP_PREFIX: &str = "canongraph.backup-";
pub(crate) const SWITCH_BACKUP_SUFFIX: &str = ".canongraph-bak";

pub(crate) fn app_compat_level() -> u32 {
    env!("CG_ENGINE_COMPAT_LEVEL").parse().unwrap_or(0)
}
pub(crate) fn app_schema_version() -> u32 {
    env!("CG_ENGINE_SCHEMA_VERSION").parse().unwrap_or(0)
}

/// Everything detection depends on, so tests can build a whole fake machine in a temp dir.
#[derive(Clone, Debug)]
pub(crate) struct Ctx {
    pub home: PathBuf,
    /// `CANONGRAPH_HOME` or ~/.canongraph — where the active pointer lives.
    pub cg_home: PathBuf,
    /// The login PATH, in order.
    pub path_dirs: Vec<PathBuf>,
    /// "login_shell" or "fallback".
    pub path_source: &'static str,
    pub app_compat: u32,
    pub app_schema: u32,
}

#[derive(Serialize, Clone, Debug, PartialEq)]
pub(crate) struct Engine {
    /// The file behind every symlink.
    pub real_path: String,
    pub version: Option<String>,
    /// None: not recognisably a CanonGraph package. 0: a CanonGraph package that predates the marker.
    pub compat_level: Option<u32>,
    pub schema_version: Option<u32>,
    /// Seconds since the epoch — the dist-info's mtime (when it was installed).
    pub installed_at: Option<u64>,
    pub package_dir: Option<String>,
}

#[derive(Serialize, Clone, Debug, PartialEq)]
pub(crate) struct FixPlan {
    /// The file the plugin's PATH lookup finds — replaced by a symlink to `target`.
    pub link: String,
    /// Where the current one is moved (None: nothing there yet — `canongraph` was not found).
    pub backup: Option<String>,
    /// The app's `canongraph` launcher.
    pub target: String,
}

#[derive(Serialize, Clone, Debug, PartialEq)]
pub(crate) struct SwitchPlan {
    /// The plugin files whose `canongraph` entry pins a memory.
    pub files: Vec<String>,
    pub from: String,
    pub to: String,
}

#[derive(Serialize, Clone, Debug)]
pub(crate) struct PluginCheck {
    pub plugin: bool,
    pub plugin_dir: Option<String>,
    pub plugin_version: Option<String>,
    pub config_file: Option<String>,
    pub command: Option<String>,
    pub args: Vec<String>,
    pub path_source: String,
    /// Where the command resolved on the login PATH (the PATH entry, not its symlink target).
    pub resolved: Option<String>,
    /// app | compatible | older | newer | unknown | missing | none (no plugin / no entry)
    pub engine_state: String,
    pub engine: Option<Engine>,
    pub app_compat_level: u32,
    pub app_schema_version: u32,
    pub profile: Option<String>,
    /// arg | env | active | default
    pub profile_source: Option<String>,
    pub active: String,
    pub same_memory: bool,
    pub fix: Option<FixPlan>,
    pub fix_blocked: Option<String>,
    pub switch: Option<SwitchPlan>,
    pub switch_blocked: Option<String>,
    /// The backup Undo (engine) would restore — present only when the command is OUR link.
    pub undo_fix: Option<String>,
    /// Plugin files a Switch backed up (Undo (memory) restores them).
    pub undo_switch: Vec<String>,
    pub checked_at: u64,
}

// ── small helpers ──────────────────────────────────────────────────────────────────────────────

fn now_secs() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

/// `YYYYMMDD-HHMMSS` (UTC) — Howard Hinnant's days→civil, so no date crate is needed.
pub(crate) fn stamp(secs: u64) -> String {
    let days = (secs / 86_400) as i64;
    let rem = secs % 86_400;
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + if m <= 2 { 1 } else { 0 };
    format!("{y:04}{m:02}{d:02}-{:02}{:02}{:02}", rem / 3600, (rem % 3600) / 60, rem % 60)
}

#[cfg(unix)]
fn is_exec_file(p: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(p).map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0).unwrap_or(false)
}

#[cfg(not(unix))]
fn is_exec_file(p: &Path) -> bool {
    p.is_file()
}

#[cfg(unix)]
fn link_file(target: &Path, link: &Path) -> std::io::Result<()> {
    std::os::unix::fs::symlink(target, link)
}

/// Windows needs special rights to make a link, so the repair is refused there, never half done.
#[cfg(not(unix))]
fn link_file(_target: &Path, _link: &Path) -> std::io::Result<()> {
    Err(std::io::Error::new(std::io::ErrorKind::Unsupported, "links are not used on this system"))
}

fn same_file(a: &Path, b: &Path) -> bool {
    match (std::fs::canonicalize(a), std::fs::canonicalize(b)) {
        (Ok(x), Ok(y)) => x == y,
        _ => false,
    }
}

fn valid_memory_name(s: &str) -> bool {
    !s.is_empty()
        && s != "."
        && s != ".."
        && s.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
}

fn read_json(p: &Path) -> Option<Value> {
    serde_json::from_str(&std::fs::read_to_string(p).ok()?).ok()
}

/// Write `text` over `path` atomically (tmp + rename in the same directory).
fn atomic_write(path: &Path, text: &str) -> Result<(), String> {
    let tmp = path.with_file_name(format!(
        ".{}.tmp-{}",
        path.file_name().and_then(|n| n.to_str()).unwrap_or("file"),
        std::process::id()
    ));
    std::fs::write(&tmp, text).map_err(|e| format!("could not write {}: {e}", tmp.display()))?;
    std::fs::rename(&tmp, path).map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        format!("could not replace {}: {e}", path.display())
    })
}

// ── the login PATH ─────────────────────────────────────────────────────────────────────────────

const PATH_BEGIN: &str = "__CG_PATH_BEGIN__";
const PATH_END: &str = "__CG_PATH_END__";

/// The PATH between the markers (a login shell may print anything around it).
pub(crate) fn parse_marked_path(out: &str) -> Option<String> {
    let s = out.rfind(PATH_BEGIN)? + PATH_BEGIN.len();
    let e = out[s..].find(PATH_END)? + s;
    let p = out[s..e].trim();
    (!p.is_empty()).then(|| p.to_string())
}

pub(crate) fn split_path(p: &str) -> Vec<PathBuf> {
    p.split(':').filter(|s| !s.is_empty()).map(PathBuf::from).collect()
}

/// Ask `shell` for its login+interactive PATH (what a Terminal — and so Claude Code — sees).
/// None on any failure or after `timeout` (the shell is killed): a hanging rc file must never
/// hang the Connections card.
pub(crate) fn login_shell_path(shell: &Path, home: &Path, timeout: Duration) -> Option<Vec<PathBuf>> {
    use std::process::{Command, Stdio};
    let fish = shell.file_name().map(|n| n == "fish").unwrap_or(false);
    let script = if fish {
        format!("printf '%s%s%s\\n' {PATH_BEGIN} (string join : $PATH) {PATH_END}")
    } else {
        format!("printf '%s%s%s\\n' {PATH_BEGIN} \"$PATH\" {PATH_END}")
    };
    let child = Command::new(shell)
        .args(["-l", "-i", "-c", &script])
        .current_dir(home)
        .env("HOME", home)
        // keep oh-my-zsh & co. from stopping to ask about updates
        .env("DISABLE_AUTO_UPDATE", "true")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let pid = child.id();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let _ = tx.send(child.wait_with_output());
    });
    match rx.recv_timeout(timeout) {
        Ok(Ok(out)) => parse_marked_path(&String::from_utf8_lossy(&out.stdout)).map(|p| split_path(&p)),
        _ => {
            let _ = std::process::Command::new("/bin/kill").args(["-9", &pid.to_string()]).status();
            None
        }
    }
}

/// When the shell cannot be asked: the prefixes desktop_clients.py `_EXTRA_BIN_DIRS` searches —
/// the user's own dirs first, as a typical shell profile orders them — then this process's PATH.
pub(crate) fn fallback_path(home: &Path, process_path: &str) -> Vec<PathBuf> {
    let mut v: Vec<PathBuf> = [".local/bin", "bin", ".bun/bin", ".cargo/bin", ".npm-global/bin"]
        .iter()
        .map(|r| home.join(r))
        .collect();
    for d in ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"] {
        v.push(PathBuf::from(d));
    }
    for d in split_path(process_path) {
        if !v.contains(&d) {
            v.push(d);
        }
    }
    v
}

/// `which` against an explicit PATH: the first executable file. A name with a `/` is taken as is.
pub(crate) fn which_in(cmd: &str, dirs: &[PathBuf]) -> Option<PathBuf> {
    if cmd.is_empty() {
        return None;
    }
    if cmd.contains('/') {
        let p = PathBuf::from(cmd);
        return is_exec_file(&p).then_some(p);
    }
    dirs.iter().map(|d| d.join(cmd)).find(|p| is_exec_file(p))
}

// ── the plugin ─────────────────────────────────────────────────────────────────────────────────

/// The installed plugin's directory and version: `installed_plugins.json` (what Claude Code
/// loads), else the newest `cache/<marketplace>/canongraph/<version>/`.
pub(crate) fn find_plugin(home: &Path) -> Option<(PathBuf, Option<String>)> {
    let plugins = home.join(".claude").join("plugins");
    if let Some(v) = read_json(&plugins.join("installed_plugins.json")) {
        let map = v.get("plugins").unwrap_or(&v);
        if let Some(obj) = map.as_object() {
            for (k, entries) in obj {
                if k != "canongraph" && !k.starts_with("canongraph@") {
                    continue;
                }
                for e in entries.as_array().into_iter().flatten() {
                    if let Some(p) = e.get("installPath").and_then(Value::as_str) {
                        let p = PathBuf::from(p);
                        if p.is_dir() {
                            let ver = e.get("version").and_then(Value::as_str).map(str::to_string);
                            return Some((p, ver));
                        }
                    }
                }
            }
        }
    }
    let mut hits: Vec<(Vec<u64>, PathBuf, String)> = Vec::new();
    for mk in std::fs::read_dir(plugins.join("cache")).ok()?.flatten() {
        let Ok(vers) = std::fs::read_dir(mk.path().join("canongraph")) else { continue };
        for v in vers.flatten() {
            if !v.path().join(".claude-plugin").join("plugin.json").is_file() {
                continue;
            }
            let name = v.file_name().to_string_lossy().into_owned();
            let key = name.split(|c: char| !c.is_ascii_digit()).filter_map(|s| s.parse().ok()).collect();
            hits.push((key, v.path(), name));
        }
    }
    hits.sort();
    hits.pop().map(|(_, p, n)| (p, Some(n)))
}

#[derive(Clone, Debug, PartialEq)]
pub(crate) struct Entry {
    pub file: PathBuf,
    pub command: String,
    pub args: Vec<String>,
    pub env: serde_json::Map<String, Value>,
}

fn entry_in(v: &Value) -> Option<&Value> {
    let servers = v.get("mcpServers").unwrap_or(v);
    servers.get("canongraph").filter(|e| e.is_object())
}

/// The plugin's `canongraph` MCP entry: `.mcp.json`, else `plugin.json`'s inline `mcpServers`.
pub(crate) fn plugin_entry(dir: &Path) -> Option<Entry> {
    let root = dir.to_string_lossy().into_owned();
    for file in [dir.join(".mcp.json"), dir.join(".claude-plugin").join("plugin.json")] {
        let Some(v) = read_json(&file) else { continue };
        let Some(e) = entry_in(&v) else { continue };
        let Some(cmd) = e.get("command").and_then(Value::as_str) else { continue };
        let sub = |s: &str| s.replace("${CLAUDE_PLUGIN_ROOT}", &root);
        let args = e
            .get("args")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(Value::as_str).map(sub).collect())
            .unwrap_or_default();
        let env = e.get("env").and_then(Value::as_object).cloned().unwrap_or_default();
        return Some(Entry { file, command: sub(cmd), args, env });
    }
    None
}

/// `--profile X`, `-p X` or `--profile=X`.
pub(crate) fn profile_arg(args: &[String]) -> Option<String> {
    let mut it = args.iter();
    while let Some(a) = it.next() {
        if a == "--profile" || a == "-p" {
            return it.next().cloned();
        }
        if let Some(v) = a.strip_prefix("--profile=") {
            return Some(v.to_string());
        }
    }
    None
}

/// Which memory the entry serves, and why (profile.py::resolve_profile's precedence).
pub(crate) fn served_profile(e: &Entry, cg_home: &Path) -> (String, &'static str) {
    if let Some(p) = profile_arg(&e.args) {
        return (p, "arg");
    }
    if let Some(p) = e.env.get("CANONGRAPH_PROFILE").and_then(Value::as_str).filter(|s| !s.is_empty()) {
        return (p.to_string(), "env");
    }
    let home = e
        .env
        .get("CANONGRAPH_HOME")
        .and_then(Value::as_str)
        .map(PathBuf::from)
        .unwrap_or_else(|| cg_home.to_path_buf());
    match read_json(&home.join("config.json")).and_then(|v| v.get("active")?.as_str().map(str::to_string)) {
        Some(a) if !a.is_empty() => (a, "active"),
        _ => ("default".to_string(), "default"),
    }
}

// ── the engine ─────────────────────────────────────────────────────────────────────────────────

/// Is `p` the app's own engine: one of its launchers, a symlink to one, or a byte-identical copy?
pub(crate) fn is_app_engine(p: &Path, home: &Path) -> bool {
    let ours = [launcher::cli_path(home), launcher::launcher_path(home)];
    if ours.iter().any(|o| same_file(p, o)) {
        return true;
    }
    let Ok(text) = std::fs::read_to_string(p) else { return false };
    text == launcher::launcher_script(launcher::Mode::Cli) || text == launcher::launcher_script(launcher::Mode::Mcp)
}

/// The interpreter a Python console script runs: its `#!` line, or pip's long-path
/// `#!/bin/sh` + `'''exec' "<python>" "$0" "$@"` trampoline.
pub(crate) fn script_python(p: &Path) -> Option<PathBuf> {
    use std::io::Read;
    let mut buf = vec![0u8; 4096];
    let n = std::fs::File::open(p).ok()?.read(&mut buf).ok()?;
    let head = String::from_utf8_lossy(&buf[..n]);
    let mut lines = head.lines();
    let first = lines.next()?.strip_prefix("#!")?.trim();
    let interp = first.split_whitespace().next()?;
    if interp.contains("python") {
        return Some(PathBuf::from(interp));
    }
    for l in lines.take(3) {
        if let Some(rest) = l.strip_prefix("'''exec' \"") {
            return rest.split('"').next().map(PathBuf::from);
        }
    }
    None
}

fn file_mtime(p: &Path) -> Option<u64> {
    std::fs::metadata(p).ok()?.modified().ok()?.duration_since(UNIX_EPOCH).ok().map(|d| d.as_secs())
}

/// Identify the engine behind `p` by READING its install (see the module header).
pub(crate) fn identify(p: &Path) -> Engine {
    let real = std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
    let mut eng = Engine {
        real_path: real.to_string_lossy().into_owned(),
        version: None,
        compat_level: None,
        schema_version: None,
        installed_at: file_mtime(&real),
        package_dir: None,
    };
    // <venv>/bin/python → <venv>. The interpreter itself is often a symlink out of the venv, so
    // the path is used as written, never canonicalized.
    let Some(venv) = script_python(&real).and_then(|py| py.parent()?.parent().map(Path::to_path_buf)) else {
        return eng;
    };
    let Ok(libs) = std::fs::read_dir(venv.join("lib")) else { return eng };
    for lib in libs.flatten() {
        let sp = lib.path().join("site-packages");
        let Ok(entries) = std::fs::read_dir(&sp) else { continue };
        let dist = entries.flatten().map(|e| e.path()).find(|e| {
            let n = e.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
            n.starts_with("canongraph-") && n.ends_with(".dist-info")
        });
        let Some(dist) = dist else { continue };
        let name = dist.file_name().unwrap().to_string_lossy().into_owned();
        eng.version = name
            .strip_prefix("canongraph-")
            .and_then(|s| s.strip_suffix(".dist-info"))
            .map(str::to_string);
        eng.installed_at = file_mtime(&dist.join("METADATA")).or_else(|| file_mtime(&dist));
        let mut pkg = sp.join("canongraph");
        if !pkg.join("backends").join("log_base.py").is_file() {
            // an editable install: the source tree named in direct_url.json
            if let Some(dir) = read_json(&dist.join("direct_url.json"))
                .and_then(|v| v.get("url")?.as_str().map(str::to_string))
                .and_then(|u| url::Url::parse(&u).ok()?.to_file_path().ok())
            {
                pkg = dir.join("canongraph");
            }
        }
        let log_base = pkg.join("backends").join("log_base.py");
        if let Ok(t) = std::fs::read_to_string(&log_base) {
            eng.schema_version = parse_schema_version(&t);
            eng.compat_level = Some(
                std::fs::read_to_string(pkg.join("engine_compat.py"))
                    .ok()
                    .and_then(|t| parse_compat_level(&t))
                    .unwrap_or(0),
            );
            eng.package_dir = Some(pkg.to_string_lossy().into_owned());
        }
        break;
    }
    eng
}

/// compatible | older | newer | unknown, against the app's own values.
pub(crate) fn classify(e: &Engine, app_compat: u32, app_schema: u32) -> &'static str {
    let (Some(c), Some(s)) = (e.compat_level, e.schema_version) else { return "unknown" };
    if c < app_compat || s < app_schema {
        "older"
    } else if c > app_compat || s > app_schema {
        "newer"
    } else {
        "compatible"
    }
}

// ── the check ──────────────────────────────────────────────────────────────────────────────────

fn backup_path(link: &Path, now: u64) -> PathBuf {
    let dir = link.parent().unwrap_or(Path::new("/"));
    let base = format!("{BACKUP_PREFIX}{}", stamp(now));
    let mut p = dir.join(&base);
    let mut n = 1;
    while p.symlink_metadata().is_ok() {
        n += 1;
        p = dir.join(format!("{base}-{n}"));
    }
    p
}

/// The newest of OUR backups beside `link`.
fn newest_backup(link: &Path) -> Option<PathBuf> {
    let dir = link.parent()?;
    let mut v: Vec<PathBuf> = std::fs::read_dir(dir)
        .ok()?
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with(BACKUP_PREFIX))
        .map(|e| e.path())
        .collect();
    v.sort();
    v.pop()
}

fn is_our_link(link: &Path, home: &Path) -> bool {
    link.symlink_metadata().map(|m| m.file_type().is_symlink()).unwrap_or(false)
        && (same_file(link, &launcher::cli_path(home)) || same_file(link, &launcher::launcher_path(home)))
}

fn plugin_files(dir: &Path) -> [PathBuf; 2] {
    [dir.join(".mcp.json"), dir.join(".claude-plugin").join("plugin.json")]
}

fn switch_backup(f: &Path) -> PathBuf {
    let mut s = f.as_os_str().to_owned();
    s.push(SWITCH_BACKUP_SUFFIX);
    PathBuf::from(s)
}

/// Plugin files whose `canongraph` entry pins a memory.
fn pinned_files(dir: &Path) -> Vec<PathBuf> {
    plugin_files(dir)
        .into_iter()
        .filter(|f| {
            read_json(f)
                .and_then(|v| {
                    let args: Vec<String> = entry_in(&v)?
                        .get("args")?
                        .as_array()?
                        .iter()
                        .filter_map(|a| a.as_str().map(str::to_string))
                        .collect();
                    profile_arg(&args)
                })
                .is_some()
        })
        .collect()
}

pub(crate) fn check(ctx: &Ctx, active: &str, now: u64) -> PluginCheck {
    let mut out = PluginCheck {
        plugin: false,
        plugin_dir: None,
        plugin_version: None,
        config_file: None,
        command: None,
        args: vec![],
        path_source: ctx.path_source.to_string(),
        resolved: None,
        engine_state: "none".into(),
        engine: None,
        app_compat_level: ctx.app_compat,
        app_schema_version: ctx.app_schema,
        profile: None,
        profile_source: None,
        active: active.to_string(),
        same_memory: false,
        fix: None,
        fix_blocked: None,
        switch: None,
        switch_blocked: None,
        undo_fix: None,
        undo_switch: vec![],
        checked_at: now,
    };
    let Some((dir, version)) = find_plugin(&ctx.home) else { return out };
    out.plugin = true;
    out.plugin_dir = Some(dir.to_string_lossy().into_owned());
    out.plugin_version = version;
    out.undo_switch = plugin_files(&dir)
        .iter()
        .filter(|f| switch_backup(f).is_file())
        .map(|f| f.to_string_lossy().into_owned())
        .collect();
    let Some(entry) = plugin_entry(&dir) else { return out };
    out.config_file = Some(entry.file.to_string_lossy().into_owned());
    out.command = Some(entry.command.clone());
    out.args = entry.args.clone();

    // ── the engine
    let resolved = which_in(&entry.command, &ctx.path_dirs);
    out.resolved = resolved.as_ref().map(|p| p.to_string_lossy().into_owned());
    out.engine_state = match &resolved {
        None => "missing".into(),
        Some(p) if is_app_engine(p, &ctx.home) => "app".into(),
        Some(p) => {
            let e = identify(p);
            let s = classify(&e, ctx.app_compat, ctx.app_schema);
            out.engine = Some(e);
            s.into()
        }
    };
    if let Some(p) = &resolved {
        if out.engine_state == "app" && is_our_link(p, &ctx.home) {
            out.undo_fix = newest_backup(p).map(|b| b.to_string_lossy().into_owned());
        }
    }
    if !matches!(out.engine_state.as_str(), "app" | "compatible") {
        let target = launcher::cli_path(&ctx.home);
        let user_bin = [ctx.home.join(".local/bin"), ctx.home.join("bin")]
            .into_iter()
            .find(|d| ctx.path_dirs.contains(d));
        out.fix_blocked = if entry.command.contains('/') || entry.command != "canongraph" {
            Some(format!(
                "the plugin starts `{}`, not `canongraph` from your PATH — reinstall the plugin",
                entry.command
            ))
        } else if !is_exec_file(&target) {
            Some("the app's launcher is not installed yet — quit and reopen CanonGraph, then Check again".into())
        } else if resolved.is_none() && user_bin.is_none() {
            Some("neither ~/.local/bin nor ~/bin is on your login PATH, so there is nowhere to put `canongraph`".into())
        } else {
            None
        };
        if out.fix_blocked.is_none() {
            let link = resolved.clone().unwrap_or_else(|| user_bin.unwrap().join("canongraph"));
            out.fix = Some(FixPlan {
                backup: resolved.as_ref().map(|_| backup_path(&link, now).to_string_lossy().into_owned()),
                link: link.to_string_lossy().into_owned(),
                target: target.to_string_lossy().into_owned(),
            });
        }
    }

    // ── the memory
    let (profile, source) = served_profile(&entry, &ctx.cg_home);
    out.same_memory = profile == active;
    if !out.same_memory {
        match source {
            "arg" => {
                if !valid_memory_name(active) || !ctx.cg_home.join(active).is_dir() {
                    out.switch_blocked = Some(format!("there is no project named “{active}”"));
                } else {
                    out.switch = Some(SwitchPlan {
                        files: pinned_files(&dir).iter().map(|f| f.to_string_lossy().into_owned()).collect(),
                        from: profile.clone(),
                        to: active.to_string(),
                    });
                }
            }
            "env" => {
                out.switch_blocked =
                    Some("the plugin sets CANONGRAPH_PROFILE in its own settings — change it there".into())
            }
            // following the active pointer: the app's open memory IS that pointer, so a mismatch
            // is a moment's race (a switch in flight) — Check again settles it.
            _ => {}
        }
    }
    out.profile = Some(profile);
    out.profile_source = Some(source.into());
    out
}

// ── the repairs ────────────────────────────────────────────────────────────────────────────────

#[derive(Serialize, Clone, Debug, PartialEq)]
pub(crate) struct Done {
    pub changed: Vec<String>,
    pub backups: Vec<String>,
    pub note: String,
}

/// FIX: back up whatever `canongraph` the plugin finds and link the app's launcher in its place.
pub(crate) fn fix_engine(ctx: &Ctx, active: &str, now: u64) -> Result<Done, String> {
    let c = check(ctx, active, now);
    let plan = c.fix.ok_or_else(|| {
        c.fix_blocked.unwrap_or_else(|| "nothing to fix: Claude Code already runs this app's engine".into())
    })?;
    let link = PathBuf::from(&plan.link);
    let target = PathBuf::from(&plan.target);
    if let Some(dir) = link.parent() {
        std::fs::create_dir_all(dir).map_err(|e| format!("could not create {}: {e}", dir.display()))?;
    }
    let mut backups = vec![];
    if let Some(b) = &plan.backup {
        std::fs::rename(&link, b).map_err(|e| format!("could not move {} aside: {e}", link.display()))?;
        backups.push(b.clone());
    }
    if let Err(e) = link_file(&target, &link) {
        if let Some(b) = &plan.backup {
            let _ = std::fs::rename(b, &link); // put it back exactly as it was
        }
        return Err(format!("could not link {} to the app's engine: {e}", link.display()));
    }
    Ok(Done {
        changed: vec![plan.link.clone()],
        backups,
        note: "start a new Claude Code session to use it".into(),
    })
}

/// Undo FIX: remove our link, rename the newest backup back.
pub(crate) fn undo_engine(ctx: &Ctx, active: &str, now: u64) -> Result<Done, String> {
    let c = check(ctx, active, now);
    let (Some(link), Some(backup)) = (c.resolved, c.undo_fix) else {
        return Err("there is no CanonGraph backup of `canongraph` to restore".into());
    };
    let link = PathBuf::from(link);
    if !is_our_link(&link, &ctx.home) {
        return Err(format!("{} is not the app's link — leaving it alone", link.display()));
    }
    std::fs::remove_file(&link).map_err(|e| format!("could not remove {}: {e}", link.display()))?;
    if let Err(e) = std::fs::rename(&backup, &link) {
        let _ = link_file(&launcher::cli_path(&ctx.home), &link);
        return Err(format!("could not restore {backup}: {e}"));
    }
    Ok(Done {
        changed: vec![link.to_string_lossy().into_owned()],
        backups: vec![],
        note: format!("restored the previous `canongraph` from {backup}"),
    })
}

/// `args` minus its profile flag (and value).
fn without_profile(args: &[Value]) -> Vec<Value> {
    let mut out = vec![];
    let mut skip = false;
    for a in args {
        if skip {
            skip = false;
            continue;
        }
        match a.as_str() {
            Some("--profile") | Some("-p") => skip = true,
            Some(s) if s.starts_with("--profile=") => {}
            _ => out.push(a.clone()),
        }
    }
    out
}

/// Remove the profile pin from `text`'s `canongraph` entry — as a TEXT edit, accepted only when
/// the result parses to exactly the original with that entry's args minus the flag.
pub(crate) fn unpin_text(text: &str) -> Result<String, String> {
    let orig: Value = serde_json::from_str(text).map_err(|e| format!("not valid JSON ({e})"))?;
    let mut want = orig.clone();
    {
        let servers = if want.get("mcpServers").is_some() { &mut want["mcpServers"] } else { &mut want };
        let args = servers
            .get_mut("canongraph")
            .and_then(|e| e.get_mut("args"))
            .and_then(Value::as_array_mut)
            .ok_or("no canongraph entry with args")?;
        let stripped = without_profile(args);
        if stripped.len() == args.len() {
            return Err("its canongraph entry does not pin a project".into());
        }
        *args = stripped;
    }
    let args: Vec<String> = entry_in(&orig)
        .and_then(|e| e.get("args")?.as_array().cloned())
        .unwrap_or_default()
        .iter()
        .filter_map(|a| a.as_str().map(str::to_string))
        .collect();
    let value = profile_arg(&args).unwrap_or_default();
    let v = regex::escape(&serde_json::to_string(&value).unwrap_or_default());
    let flag = r#""(?:--profile|-p)"\s*,\s*"#;
    let eq = regex::escape(&serde_json::to_string(&format!("--profile={value}")).unwrap_or_default());
    let patterns = [
        format!(r#",\s*{flag}{v}"#),
        format!(r#"{flag}{v}\s*,\s*"#),
        format!(r#",\s*{eq}"#),
        format!(r#"{eq}\s*,\s*"#),
    ];
    for pat in patterns {
        let re = regex::Regex::new(&pat).map_err(|e| e.to_string())?;
        for m in re.find_iter(text) {
            let cand = format!("{}{}", &text[..m.start()], &text[m.end()..]);
            if serde_json::from_str::<Value>(&cand).ok().as_ref() == Some(&want) {
                return Ok(cand);
            }
        }
    }
    Err("its layout is not one this app can edit safely".into())
}

/// SWITCH: unpin the plugin so it follows the memory open in the app (see the module header).
pub(crate) fn switch_memory(ctx: &Ctx, active: &str, now: u64) -> Result<Done, String> {
    let c = check(ctx, active, now);
    let plan = c.switch.ok_or_else(|| {
        c.switch_blocked.unwrap_or_else(|| format!("Claude Code already uses “{active}”"))
    })?;
    // Edit every file first in memory: all or nothing.
    let mut edits = vec![];
    for f in &plan.files {
        let p = PathBuf::from(f);
        let text = std::fs::read_to_string(&p).map_err(|e| format!("could not read {f}: {e}"))?;
        let new = unpin_text(&text).map_err(|e| format!("refusing to edit {f}: {e}"))?;
        edits.push((p, text, new));
    }
    let mut backups = vec![];
    for (p, text, _) in &edits {
        let b = switch_backup(p);
        if !b.exists() {
            std::fs::write(&b, text).map_err(|e| format!("could not back up {}: {e}", p.display()))?;
        }
        backups.push(b.to_string_lossy().into_owned());
    }
    for (p, _, new) in &edits {
        atomic_write(p, new)?;
    }
    Ok(Done {
        changed: plan.files.clone(),
        backups,
        note: format!(
            "Claude Code now follows the project open in CanonGraph (“{}”) — start a new Claude Code session to use it",
            plan.to
        ),
    })
}

/// Undo SWITCH: put the plugin's original files back.
pub(crate) fn undo_memory(ctx: &Ctx) -> Result<Done, String> {
    let (dir, _) = find_plugin(&ctx.home).ok_or("the CanonGraph plugin is not installed")?;
    let mut changed = vec![];
    for f in plugin_files(&dir) {
        let b = switch_backup(&f);
        if b.is_file() {
            std::fs::rename(&b, &f).map_err(|e| format!("could not restore {}: {e}", f.display()))?;
            changed.push(f.to_string_lossy().into_owned());
        }
    }
    if changed.is_empty() {
        return Err("there is no CanonGraph backup of the plugin's settings to restore".into());
    }
    Ok(Done { changed, backups: vec![], note: "the plugin's own settings are back".into() })
}

// ── the commands ───────────────────────────────────────────────────────────────────────────────

static LOGIN_PATH: Mutex<Option<(Vec<PathBuf>, &'static str)>> = Mutex::new(None);
static LAST: Mutex<Option<PluginCheck>> = Mutex::new(None);

fn live_ctx(refresh_path: bool) -> Result<Ctx, String> {
    let home = std::env::var_os("HOME").map(PathBuf::from).ok_or("HOME is not set")?;
    let cg_home = std::env::var_os("CANONGRAPH_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home.join(".canongraph"));
    let mut cached = crate::lock(&LOGIN_PATH);
    if refresh_path || cached.is_none() {
        let shell = std::env::var_os("SHELL").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/bin/zsh"));
        *cached = Some(match login_shell_path(&shell, &home, Duration::from_secs(5)) {
            Some(dirs) => (dirs, "login_shell"),
            None => (fallback_path(&home, &std::env::var("PATH").unwrap_or_default()), "fallback"),
        });
    }
    let (path_dirs, path_source) = cached.clone().unwrap();
    Ok(Ctx { home, cg_home, path_dirs, path_source, app_compat: app_compat_level(), app_schema: app_schema_version() })
}

fn checked_active(active: &str) -> Result<String, String> {
    valid_memory_name(active).then(|| active.to_string()).ok_or_else(|| "not a project name".to_string())
}

async fn blocking<T: Send + 'static>(f: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|e| e.to_string())?
}

/// The Connections card's Claude Code check. Cached per memory; `force` ("Check again") re-asks the
/// login shell too. Runs off the UI thread.
#[tauri::command]
pub(crate) async fn cg_plugin_check(active: String, force: Option<bool>) -> Result<PluginCheck, String> {
    let active = checked_active(&active)?;
    let force = force.unwrap_or(false);
    blocking(move || {
        if !force {
            if let Some(c) = crate::lock(&LAST).clone().filter(|c| c.active == active) {
                return Ok(c);
            }
        }
        let c = check(&live_ctx(force)?, &active, now_secs());
        *crate::lock(&LAST) = Some(c.clone());
        Ok(c)
    })
    .await
}

fn after<T>(r: Result<T, String>) -> Result<T, String> {
    *crate::lock(&LAST) = None;
    r
}

#[tauri::command]
pub(crate) async fn cg_plugin_fix_engine(active: String) -> Result<Done, String> {
    let active = checked_active(&active)?;
    blocking(move || after(fix_engine(&live_ctx(false)?, &active, now_secs()))).await
}

#[tauri::command]
pub(crate) async fn cg_plugin_undo_engine(active: String) -> Result<Done, String> {
    let active = checked_active(&active)?;
    blocking(move || after(undo_engine(&live_ctx(false)?, &active, now_secs()))).await
}

#[tauri::command]
pub(crate) async fn cg_plugin_switch_memory(active: String) -> Result<Done, String> {
    let active = checked_active(&active)?;
    blocking(move || after(switch_memory(&live_ctx(false)?, &active, now_secs()))).await
}

#[tauri::command]
pub(crate) async fn cg_plugin_undo_memory() -> Result<Done, String> {
    blocking(move || after(undo_memory(&live_ctx(false)?))).await
}

#[cfg(test)]
#[path = "plugin_check_tests.rs"]
mod tests;
