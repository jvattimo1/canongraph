// The second supervised child: a bundled `llama-server` (llama.cpp, Metal) serving the local
// conductor model on loopback. Phase 5, part A.
//
// INVARIANTS (HANDOFF.md, "Model in the Box"):
//
//   * THE FAST PATH NEVER WAITS ON THE MODEL. Nothing here runs on the engine's request path.
//     llama-server is started lazily, off the UI thread, and the engine only ever learns an
//     endpoint AFTER `/health` says the model is loaded. A llama-server that never comes up, hangs,
//     or crash-loops costs the user the conductor features and nothing else.
//
//   * A CRASH HERE IS NOT AN ENGINE CRASH. Separate process, separate port, separate credential.
//     When it dies we tell the engine the endpoint is gone (DELETE), back off, and try again a
//     bounded number of times; the engine keeps serving throughout.
//
//   * IT IS OURS TO KILL AND NOTHING ELSE IS. Only the `Child` we spawned is ever signalled, via
//     the same SIGTERM → grace → SIGKILL ladder (`stop_process`) the engine and agent runs use.
//
// THE API KEY travels in the child's ENVIRONMENT (`LLAMA_API_KEY`, which llama-server reads exactly
// as it reads `--api-key`), never on the argv: argv is world-readable through `ps`, for the same
// reason the engine token is passed as `CG_AUTH_TOKEN`. `the_key_never_appears_on_the_argv` pins it.

use super::{generate_token, lock, reserve_port, stop_process, LogBuffer, StopOutcome};
use crate::models::{self, ModelManager};
use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{Emitter, Manager};

pub const LLM_STATUS_EVENT: &str = "llm://status";

/// How long a cold start may take before we call it hung. Loading 2.7 GB from disk and compiling
/// Metal kernels is seconds on an SSD, but a first launch after install also pages the whole file
/// in; two minutes is generous without being "forever".
const LOAD_TIMEOUT: Duration = Duration::from_secs(120);
/// Colibri pages its dense set in and plans its expert cache before `/health` answers; its own
/// docs measure 11–32 s on fast disks and minutes on slow ones.
const COLIBRI_LOAD_TIMEOUT: Duration = Duration::from_secs(600);
/// How often a READY supervisor re-reads power/pressure/thermal (the scheduling policy). Each read
/// is two short `pmset` runs and a sysctl.
const SCHEDULE_EVERY: Duration = Duration::from_secs(10);
const HEALTH_TIMEOUT: Duration = Duration::from_millis(1500);
const POLL_STARTING: Duration = Duration::from_millis(250);
const POLL_READY: Duration = Duration::from_secs(2);
/// A ready server that fails this many health checks in a row is treated as hung and restarted.
const HEALTH_FAILURES_TO_KILL: u32 = 3;
const STOP_GRACE: Duration = Duration::from_secs(3);
const STOP_POLL: Duration = Duration::from_millis(25);
/// A server that stayed healthy this long has "recovered": its next crash starts the backoff over.
const STABLE_AFTER: Duration = Duration::from_secs(60);
/// The context the conductor runs with. Its jobs are prompts over a handful of cited chunks, not
/// whole documents; 8K keeps the KV cache (and so the RAM gate's overhead figure) honest.
const DEFAULT_CTX: u32 = 8192;

/// Delay before restart attempt `n` (1-based) after an unexpected exit, or `None` to give up.
/// 1, 2, 4, 8, 16 s — five tries in ~31 s, then the status says why and stops trying. A model that
/// crashes on load crashes every time; retrying forever would just burn a CPU and the battery.
pub fn backoff(attempt: u32) -> Option<Duration> {
    (1..=5).contains(&attempt).then(|| Duration::from_secs(1 << (attempt - 1)))
}

#[derive(Clone, Debug, PartialEq)]
pub enum LlmStatus {
    Stopped { detail: String },
    /// Refused BEFORE spawning: not enough memory, no model installed, binary missing.
    Refused { detail: String },
    Starting { detail: String },
    Ready,
    /// Gave up after the backoff budget, or could not spawn at all.
    Failed { detail: String },
}

impl LlmStatus {
    pub fn name(&self) -> &'static str {
        match self {
            LlmStatus::Stopped { .. } => "stopped",
            LlmStatus::Refused { .. } => "refused",
            LlmStatus::Starting { .. } => "starting",
            LlmStatus::Ready => "ready",
            LlmStatus::Failed { .. } => "failed",
        }
    }
    pub fn detail(&self) -> String {
        match self {
            LlmStatus::Ready => "The local model is running.".into(),
            LlmStatus::Stopped { detail }
            | LlmStatus::Refused { detail }
            | LlmStatus::Starting { detail }
            | LlmStatus::Failed { detail } => detail.clone(),
        }
    }
}

type ChildSlot = Arc<Mutex<Option<Child>>>;

struct Inner {
    status: LlmStatus,
    /// Does the user WANT it running? A crash only restarts when this is true; a stop clears it
    /// first so the supervisor cannot mistake our own SIGTERM for a crash.
    desired: bool,
    /// Bumped on every spawn AND every stop. A supervisor whose generation is stale exits without
    /// touching anything — the same muting rule `EngineState::generation` uses.
    generation: u64,
    model_id: Option<String>,
    model_sha256: Option<String>,
    port: u16,
    key: String,
    child: Option<ChildSlot>,
    /// Consecutive unexpected exits without a stable run in between.
    crashes: u32,
    /// The engine generation our endpoint was last announced to. When the engine restarts it has
    /// a new generation and an empty endpoint, and the supervisor re-announces.
    announced_to: Option<u64>,
    /// Track C: which runtime is serving ("llama" | "colibri") and the model's tier.
    runtime: String,
    tier: Option<String>,
    /// The scheduling policy's verdict for HEAVY BACKGROUND work (`hardware::background_pause`):
    /// `Some("on battery")` etc. Sent to the engine as `defer` so conductor jobs wait; shown in
    /// `llm://status` as `paused`. Interactive answers are never paused by it.
    paused: Option<String>,
}

pub struct LlmServer {
    inner: Mutex<Inner>,
    log: Mutex<LogBuffer>,
}

impl LlmServer {
    pub fn new() -> Self {
        LlmServer {
            inner: Mutex::new(Inner {
                status: LlmStatus::Stopped { detail: "The local model is off.".into() },
                desired: false,
                generation: 0,
                model_id: None,
                model_sha256: None,
                port: 0,
                key: String::new(),
                child: None,
                crashes: 0,
                announced_to: None,
                runtime: "llama".into(),
                tier: None,
                paused: None,
            }),
            log: Mutex::new(LogBuffer::new()),
        }
    }
}

#[derive(Clone, Serialize)]
pub struct LlmStatusPayload {
    pub status: &'static str,
    pub detail: String,
    pub model_id: Option<String>,
    pub enabled: bool,
    pub restarts: u32,
    pub memory: Option<models::MemInfo>,
    pub log: Vec<String>,
    /// Track C. `paused` = heavy background work is waiting ("on battery", "memory pressure", "the
    /// Mac is running hot"); `role` = "interactive" | "batch" (an overnight model answers nothing
    /// interactively).
    pub paused: Option<String>,
    pub runtime: String,
    pub tier: Option<String>,
    pub role: &'static str,
}

fn payload(app: &tauri::AppHandle) -> LlmStatusPayload {
    let server = app.state::<LlmServer>();
    let (status, model_id, crashes, desired, paused, runtime, tier) = {
        let inner = lock(&server.inner);
        (inner.status.clone(), inner.model_id.clone(), inner.crashes, inner.desired, inner.paused.clone(),
         inner.runtime.clone(), inner.tier.clone())
    };
    let log = lock(&server.log).snapshot();
    LlmStatusPayload {
        status: status.name(),
        detail: status.detail(),
        model_id,
        enabled: desired,
        restarts: crashes,
        memory: models::mem_info(),
        log,
        role: role_for(tier.as_deref()),
        paused,
        runtime,
        tier,
    }
}

fn emit(app: &tauri::AppHandle) {
    if app.try_state::<LlmServer>().is_some() {
        let _ = app.emit(LLM_STATUS_EVENT, payload(app));
    }
}

/// Is `model_id` the one currently loaded (or loading)? Deleting it out from under a running
/// server is refused by `cg_models_delete`.
pub fn model_in_use(app: &tauri::AppHandle, model_id: &str) -> bool {
    let Some(server) = app.try_state::<LlmServer>() else { return false };
    let inner = lock(&server.inner);
    inner.child.is_some() && inner.model_id.as_deref() == Some(model_id)
}

// ── settings: is the model "on", and which one ────────────────────────────────────────────────

#[derive(Serialize, Deserialize, Default, Debug, PartialEq)]
pub struct Settings {
    pub enabled: bool,
    pub model_id: Option<String>,
    /// Track C: the tier the USER chose over the recommendation (`None` = follow it).
    #[serde(default)]
    pub tier: Option<String>,
    /// Track C: experimental runtimes (Colibri) are off until the user turns this on.
    #[serde(default)]
    pub experimental: bool,
}

/// An overnight model is a BATCH endpoint: the engine files its work but never routes an
/// interactive answer to it (1–10 tok/s would make Ask look broken).
pub fn role_for(tier: Option<&str>) -> &'static str {
    if tier == Some("overnight") { "batch" } else { "interactive" }
}

fn settings_path(dir: &Path) -> PathBuf {
    dir.join("llm.json")
}

pub fn read_settings(dir: &Path) -> Settings {
    std::fs::read_to_string(settings_path(dir)).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default()
}

pub fn write_settings(dir: &Path, s: &Settings) {
    let _ = std::fs::create_dir_all(dir);
    if let Ok(body) = serde_json::to_vec_pretty(s) {
        let tmp = settings_path(dir).with_extension("tmp");
        if std::fs::write(&tmp, body).is_ok() {
            let _ = std::fs::rename(tmp, settings_path(dir));
        }
    }
}

// ── pieces that are pure enough to test ───────────────────────────────────────────────────────

/// The argv for llama-server. The API key is deliberately NOT a parameter of this function, so it
/// cannot end up here — see the module comment.
pub fn build_args(model: &Path, port: u16, alias: &str, ctx: u32) -> Vec<String> {
    vec![
        "--model".into(),
        model.display().to_string(),
        "--host".into(),
        "127.0.0.1".into(),
        "--port".into(),
        port.to_string(),
        "--alias".into(),
        alias.into(),
        "--ctx-size".into(),
        ctx.to_string(),
        // Every layer on the GPU (Metal). The RAM gate already checked unified memory has room.
        "--n-gpu-layers".into(),
        "999".into(),
        // One slot: the conductor is a background worker, not a chat server for many users, and
        // each extra slot multiplies the KV cache the RAM gate budgeted for.
        "--parallel".into(),
        "1".into(),
        // No thinking tokens: conductor calls want the constrained JSON answer directly. A
        // reasoning preamble would cost seconds per call and is not recorded anywhere.
        "--reasoning".into(),
        "off".into(),
        // The bundled chat UI is a second, unauthenticated-looking surface on a port that should
        // have exactly one purpose.
        "--no-webui".into(),
    ]
}

/// `GET <path>` on loopback, returning the HTTP status — or `None` if nothing answered in time.
///
/// Hand-rolled over `TcpStream` rather than through reqwest because it runs on the supervisor's
/// plain OS thread, where there is no async runtime to block on, and because a health check that
/// can hang is not a health check: every step here has a deadline.
pub fn http_status(port: u16, path: &str, timeout: Duration) -> Option<u16> {
    let addr: SocketAddr = ([127, 0, 0, 1], port).into();
    let mut s = TcpStream::connect_timeout(&addr, timeout).ok()?;
    s.set_read_timeout(Some(timeout)).ok()?;
    s.set_write_timeout(Some(timeout)).ok()?;
    write!(s, "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n").ok()?;
    // Read what arrives until the status line is complete. NOT `read_line(..).ok()?`: a server
    // that answers and then resets the connection (llama-server under load can) makes read_line
    // return an error AFTER the status line is already in the buffer, and discarding a real 200
    // because of how the socket closed would restart a healthy model.
    let mut buf = Vec::with_capacity(128);
    let mut chunk = [0u8; 128];
    while !buf.windows(2).any(|w| w == b"\r\n") && buf.len() < 1024 {
        match s.read(&mut chunk) {
            Ok(0) | Err(_) => break,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
        }
    }
    let text = String::from_utf8_lossy(&buf);
    let line = text.split("\r\n").next().unwrap_or("");
    if !buf.windows(2).any(|w| w == b"\r\n") {
        return None; // no complete status line: not an answer
    }
    let mut parts = line.split_whitespace();
    parts.next().filter(|v| v.starts_with("HTTP/"))?;
    parts.next()?.parse().ok()
}

/// The program + argv for `runtime`. llama: the bundled llama-server. colibri: python3 running the
/// installed `coli serve` (see colibri.rs for why a python3 is needed and how it is found).
fn runtime_command(
    app: &tauri::AppHandle,
    runtime: &str,
    model: &Path,
    port: u16,
    alias: &str,
) -> Result<(PathBuf, Vec<String>), String> {
    match runtime {
        "colibri" => {
            let dir = app.state::<ModelManager>().dir.clone();
            if !crate::colibri::installed(&dir) {
                return Err("The Colibri runtime is not installed. Install it under Settings → AI → Experimental.".into());
            }
            let py = crate::colibri::find_python3().ok_or_else(|| {
                "Colibri needs Python 3.10 or newer (its launcher and API gateway are Python; the \
                 python3 that ships with macOS is 3.9). Install Python from python.org or \
                 Homebrew, then try again."
                    .to_string()
            })?;
            Ok((py, crate::colibri::serve_args(&crate::colibri::launcher(&dir), model, port, alias)))
        }
        _ => Ok((server_binary(app)?, build_args(model, port, alias, DEFAULT_CTX))),
    }
}

/// Where the bundled binary is. `CG_LLAMA_SERVER` overrides it for development against a local
/// build; otherwise it is the `llama/` Tauri resource staged by `desktop/build.sh`.
fn server_binary(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("CG_LLAMA_SERVER") {
        if !p.is_empty() {
            return Ok(PathBuf::from(p));
        }
    }
    let path = app
        .path()
        .resolve("llama/llama-server", tauri::path::BaseDirectory::Resource)
        .map_err(|e| format!("Could not locate the bundled llama-server: {e}"))?;
    if !path.is_file() {
        return Err(format!(
            "The local-model runtime is missing from this app (expected {}). \
             The download may be incomplete or damaged.",
            path.display()
        ));
    }
    Ok(path)
}

/// Choose the model to run: the explicit request, else the saved choice, else the default of the
/// tier the user chose, else the recommended one, else any installed conductor — whichever is
/// actually INSTALLED. An overnight (Colibri) model is only ever run when asked for BY NAME.
fn choose_model(dir: &Path, requested: Option<String>) -> Result<models::Manifest, String> {
    let settings = read_settings(dir);
    let cat = models::catalog()?;
    let interactive = |id: &String| models::find_entry(cat, id).map(|e| e.runtime == "llama").unwrap_or(true);
    let saved = settings.model_id.filter(interactive);
    let tier_pick = settings
        .tier
        .as_deref()
        .and_then(|t| cat.iter().find(|e| e.tier == t && e.tier_default && e.runtime == "llama"))
        .map(|e| e.id.clone());
    let recommended = models::recommend(cat, models::mem_info().map(|m| m.total_bytes));
    let mut candidates: Vec<String> = Vec::new();
    if let Some(r) = requested {
        if !models::valid_id(&r) {
            return Err(format!("unknown model {r:?}"));
        }
        // An explicit choice is binding: falling back to a different model the user did not pick
        // would be a surprise, so it is this one or a clear refusal.
        return models::installed(dir, &r).ok_or_else(|| format!("{r} is not installed — download it first"));
    }
    candidates.extend(saved);
    candidates.extend(tier_pick);
    candidates.extend(recommended);
    candidates.extend(cat.iter().filter(|e| e.purpose == "conductor" && e.runtime == "llama").map(|e| e.id.clone()));
    candidates
        .into_iter()
        .find_map(|id| models::installed(dir, &id))
        .ok_or_else(|| "No local model is installed yet. Download one in Settings → AI.".to_string())
}

// ── engine wiring ─────────────────────────────────────────────────────────────────────────────

/// Tell the engine where the model is (`Some`) or that it is gone (`None`). Fire-and-forget from
/// the supervisor's point of view; a failure just leaves `announced_to` stale so the next ready
/// tick tries again.
fn announce(app: &tauri::AppHandle, generation: u64) {
    let (engine_port, engine_token, engine_gen, engine_up) = {
        let engine = app.state::<super::Engine>();
        let st = lock(&engine.state);
        (st.port, st.token.clone(), st.generation, !matches!(st.status, super::EngineStatus::Stopped { .. }))
    };
    if !engine_up || engine_port == 0 {
        return;
    }
    let body = {
        let server = app.state::<LlmServer>();
        let inner = lock(&server.inner);
        if inner.generation != generation || inner.status != LlmStatus::Ready {
            return;
        }
        serde_json::json!({
            "url": format!("http://127.0.0.1:{}", inner.port),
            "key": inner.key,
            "model_id": inner.model_id,
            "model_sha256": inner.model_sha256,
            // Track C: the engine's conductor jobs wait while `defer` is set; a `batch` endpoint
            // is never asked for an interactive answer.
            "role": role_for(inner.tier.as_deref()),
            "defer": inner.paused,
        })
    };
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        if engine_request(engine_port, &engine_token, reqwest::Method::POST, Some(body)).await.is_ok() {
            let server = handle.state::<LlmServer>();
            let mut inner = lock(&server.inner);
            if inner.generation == generation {
                inner.announced_to = Some(engine_gen);
            }
        }
    });
}

fn withdraw(app: &tauri::AppHandle) {
    let (port, token, up) = {
        let engine = app.state::<super::Engine>();
        let st = lock(&engine.state);
        (st.port, st.token.clone(), !matches!(st.status, super::EngineStatus::Stopped { .. }))
    };
    if !up || port == 0 {
        return;
    }
    tauri::async_runtime::spawn(async move {
        let _ = engine_request(port, &token, reqwest::Method::DELETE, None).await;
    });
}

async fn engine_request(
    port: u16,
    token: &str,
    method: reqwest::Method,
    body: Option<serde_json::Value>,
) -> Result<(), String> {
    let url = super::resolve_api_url(port, "/api/v1/llm/endpoint")?;
    let client = super::http_client()?;
    let mut req = client.request(method, url).timeout(Duration::from_secs(10)).header("Authorization", format!("Bearer {token}"));
    if let Some(b) = body {
        req = req.json(&b);
    }
    let res = req.send().await.map_err(|e| e.to_string())?;
    if res.status().is_success() {
        Ok(())
    } else {
        Err(format!("engine answered {}", res.status()))
    }
}

// ── start / supervise / stop ──────────────────────────────────────────────────────────────────

fn set_status(app: &tauri::AppHandle, generation: Option<u64>, status: LlmStatus) -> bool {
    let server = app.state::<LlmServer>();
    let mut inner = lock(&server.inner);
    if generation.is_some_and(|g| g != inner.generation) {
        return false;
    }
    inner.status = status;
    drop(inner);
    emit(app);
    true
}

/// Spawn llama-server for `requested` (or the best installed model). Returns once the child is
/// alive — readiness arrives later as an `llm://status` event. Blocking; call off the UI thread.
pub fn start(app: &tauri::AppHandle, requested: Option<String>) -> Result<(), String> {
    let dir = app.state::<ModelManager>().dir.clone();
    let server = app.state::<LlmServer>();

    let manifest = match choose_model(&dir, requested) {
        Ok(m) => m,
        Err(detail) => {
            set_status(app, None, LlmStatus::Refused { detail: detail.clone() });
            return Err(detail);
        }
    };

    // Already running this model: starting is idempotent. Running another: stop it first.
    {
        let inner = lock(&server.inner);
        let live = matches!(inner.status, LlmStatus::Ready | LlmStatus::Starting { .. }) && inner.child.is_some();
        if live && inner.model_id.as_deref() == Some(manifest.id.as_str()) {
            return Ok(());
        }
    }
    stop(app, None);

    let entry = models::catalog().ok().and_then(|c| models::find_entry(c, &manifest.id).cloned());
    let settings = read_settings(&dir);
    if let Err(detail) = overnight_gate(entry.as_ref(), &settings, &crate::hardware::power_state()) {
        set_status(app, None, LlmStatus::Refused { detail: detail.clone() });
        return Err(detail);
    }

    let need = models::memory_needed(&dir, &manifest.id).unwrap_or(manifest.size_bytes);
    if let Err(detail) = models::ram_gate(models::mem_info(), need, &manifest.display_name) {
        set_status(app, None, LlmStatus::Refused { detail: detail.clone() });
        return Err(detail);
    }

    let runtime = entry.as_ref().map(|e| e.runtime.clone()).unwrap_or_else(|| "llama".into());
    if let Err(detail) = runtime_command(app, &runtime, Path::new("/"), 0, "probe") {
        set_status(app, None, LlmStatus::Failed { detail: detail.clone() });
        return Err(detail);
    }

    {
        let mut inner = lock(&server.inner);
        inner.desired = true;
        inner.crashes = 0;
    }
    // An overnight model is started for a batch window; it does not become the model that comes
    // back at the next launch.
    if runtime == "llama" {
        write_settings(&dir, &Settings { enabled: true, model_id: Some(manifest.id.clone()), ..settings });
    }
    spawn_child(app, &dir, &manifest)
}

/// The rules for the EXPERIMENTAL overnight tier, before anything is spawned: the user turned
/// experimental runtimes on, and the Mac is on AC power and not under pressure (the scheduling
/// policy — a 1 tok/s batch model is exactly the heavy background work it exists to hold back).
pub fn overnight_gate(
    entry: Option<&models::CatalogEntry>,
    settings: &Settings,
    power: &crate::hardware::PowerState,
) -> Result<(), String> {
    let Some(e) = entry else { return Ok(()) };
    if e.runtime != "colibri" && e.tier != "overnight" {
        return Ok(());
    }
    if !settings.experimental {
        return Err("Overnight models are experimental. Turn on experimental runtimes in Settings → AI first.".into());
    }
    if !e.json_schema {
        return Err(format!(
            "{} cannot constrain its answers to a JSON schema yet (Colibri's engine for it refuses \
             `response_format`), and every CanonGraph batch job needs that. It stays off until the \
             runtime supports it.",
            e.display_name
        ));
    }
    if let Some(why) = crate::hardware::background_pause(power) {
        return Err(format!("Overnight models run only when the Mac is plugged in and idle — paused: {why}."));
    }
    Ok(())
}

/// The exact process `spawn_child` starts — factored out so the end-to-end check
/// (`tests::real_llama_server_end_to_end`) runs THIS, not a hand-copied imitation of it.
///
/// The key goes in BOTH runtimes' variables (`LLAMA_API_KEY` for llama-server, `COLI_API_KEY` for
/// Colibri's gateway) — environment only, never argv.
pub fn command_for(binary: &Path, args: &[String], key: &str) -> Command {
    let mut cmd = Command::new(binary);
    cmd.args(args)
        .env("LLAMA_API_KEY", key)
        .env("COLI_API_KEY", key)
        // Our dylibs sit next to the binary and are found through its @loader_path rpath; nothing
        // from the user's environment should be able to redirect that.
        .env_remove("DYLD_LIBRARY_PATH")
        .env_remove("DYLD_INSERT_LIBRARIES")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Some(parent) = binary.parent() {
        cmd.current_dir(parent);
    }
    cmd
}

fn spawn_child(app: &tauri::AppHandle, dir: &Path, manifest: &models::Manifest) -> Result<(), String> {
    let server = app.state::<LlmServer>();
    let entry = models::catalog().ok().and_then(|c| models::find_entry(c, &manifest.id).cloned());
    let runtime = entry.as_ref().map(|e| e.runtime.clone()).unwrap_or_else(|| "llama".into());
    let tier = entry.as_ref().map(|e| e.tier.clone());
    // A model server left by an app that died: stop it first (only if provably ours), never run two.
    let own = lock(&server.inner).child.as_ref().and_then(|s| lock(s).as_ref().map(|c| c.id()));
    crate::llm_orphan::reap_real(dir, own);
    let reservation = reserve_port()?;
    let port = reservation.port;
    let key = generate_token();
    let model = models::runtime_model_path(dir, entry.as_ref(), &manifest.id);
    let (binary, args) = runtime_command(app, &runtime, &model, port, &manifest.id)?;

    let mut cmd = command_for(&binary, &args, &key);
    if runtime == "colibri" {
        cmd.envs(crate::colibri::serve_env(dir));
    }

    // Same narrowed-not-closed port race as `start_sidecar`: released at the last instant.
    drop(reservation);
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            let detail = format!("Could not start the local model: {e}");
            set_status(app, None, LlmStatus::Failed { detail: detail.clone() });
            return Err(detail);
        }
    };
    crate::llm_orphan::record_child(dir, child.id());
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let slot: ChildSlot = Arc::new(Mutex::new(Some(child)));

    let generation = {
        let mut inner = lock(&server.inner);
        inner.generation += 1;
        inner.status = LlmStatus::Starting { detail: format!("Loading {}…", manifest.display_name) };
        inner.model_id = Some(manifest.id.clone());
        inner.model_sha256 = Some(manifest.sha256.clone());
        inner.port = port;
        inner.key = key;
        inner.child = Some(slot.clone());
        inner.announced_to = None;
        inner.runtime = runtime.clone();
        inner.tier = tier;
        inner.paused = crate::hardware::background_pause(&crate::hardware::power_state());
        inner.generation
    };
    {
        let mut log = lock(&server.log);
        log.clear();
        let what = if runtime == "colibri" { "Colibri (experimental)" } else { "llama-server" };
        log.push_line(format!("— starting {what} for {} on 127.0.0.1:{port} —", manifest.id));
    }
    for pipe in [stdout.map(|p| Box::new(p) as Box<dyn Read + Send>), stderr.map(|p| Box::new(p) as Box<dyn Read + Send>)]
        .into_iter()
        .flatten()
    {
        let handle = app.clone();
        std::thread::spawn(move || {
            let reader = BufReader::new(pipe);
            for line in reader.split(b'\n').map_while(Result::ok) {
                if let Some(server) = handle.try_state::<LlmServer>() {
                    lock(&server.log).push_chunk(&line);
                }
            }
        });
    }
    emit(app);

    let handle = app.clone();
    let load_timeout = if runtime == "colibri" { COLIBRI_LOAD_TIMEOUT } else { LOAD_TIMEOUT };
    std::thread::spawn(move || supervise(handle, generation, slot, port, load_timeout));
    Ok(())
}

/// Re-read the scheduling policy; when its verdict changed, record it, tell the engine (the
/// endpoint is re-announced with the new `defer`) and the page (`llm://status`). Returns whether
/// anything changed.
fn refresh_schedule(app: &tauri::AppHandle, generation: Option<u64>) -> bool {
    let now = crate::hardware::background_pause(&crate::hardware::power_state());
    let server = app.state::<LlmServer>();
    let changed = {
        let mut inner = lock(&server.inner);
        if generation.is_some_and(|g| g != inner.generation) || inner.paused == now {
            false
        } else {
            inner.paused = now;
            inner.announced_to = None; // forces a re-announce carrying the new `defer`
            true
        }
    };
    if changed {
        emit(app);
    }
    changed
}

fn current(app: &tauri::AppHandle, generation: u64) -> bool {
    lock(&app.state::<LlmServer>().inner).generation == generation
}

fn supervise(app: tauri::AppHandle, generation: u64, slot: ChildSlot, port: u16, load_timeout: Duration) {
    let started = Instant::now();
    let mut scheduled = Instant::now();
    let mut ready_at: Option<Instant> = None;
    let mut failures = 0u32;
    let exit_detail = loop {
        if !current(&app, generation) {
            return; // stopped or superseded; whoever did that owns the status now
        }
        let reaped = {
            let mut s = lock(&slot);
            match s.as_mut().map(|c| c.try_wait()) {
                None => Some("The local model process is gone.".to_string()),
                Some(Ok(Some(status))) => {
                    s.take();
                    Some(format!("llama-server exited ({status})."))
                }
                Some(Ok(None)) => None,
                Some(Err(e)) => {
                    s.take();
                    Some(format!("Lost track of llama-server: {e}"))
                }
            }
        };
        if let Some(d) = reaped {
            break d;
        }

        let healthy = http_status(port, "/health", HEALTH_TIMEOUT) == Some(200);
        match ready_at {
            None if healthy => {
                ready_at = Some(Instant::now());
                if set_status(&app, Some(generation), LlmStatus::Ready) {
                    let secs = started.elapsed().as_secs_f32();
                    lock(&app.state::<LlmServer>().log).push_line(format!("— ready after {secs:.1}s —"));
                    announce(&app, generation);
                }
            }
            None if started.elapsed() > load_timeout => {
                kill_slot(&slot);
                break format!("The model did not finish loading within {}s.", load_timeout.as_secs());
            }
            None => {}
            Some(since) => {
                if healthy {
                    failures = 0;
                    if since.elapsed() > STABLE_AFTER {
                        lock(&app.state::<LlmServer>().inner).crashes = 0;
                    }
                    if scheduled.elapsed() >= SCHEDULE_EVERY {
                        scheduled = Instant::now();
                        refresh_schedule(&app, Some(generation));
                    }
                    // Re-announce after an engine restart (new generation, empty endpoint).
                    let engine_gen = lock(&app.state::<super::Engine>().state).generation;
                    let announced = lock(&app.state::<LlmServer>().inner).announced_to;
                    if announced != Some(engine_gen) {
                        announce(&app, generation);
                    }
                } else {
                    failures += 1;
                    if failures >= HEALTH_FAILURES_TO_KILL {
                        kill_slot(&slot);
                        break "llama-server stopped answering its health check.".to_string();
                    }
                }
            }
        }
        std::thread::sleep(if ready_at.is_some() { POLL_READY } else { POLL_STARTING });
    };
    on_exit(&app, generation, exit_detail);
}

fn kill_slot(slot: &ChildSlot) {
    if let Some(c) = lock(slot).as_mut() {
        let _ = c.kill();
        let _ = c.wait();
    }
    lock(slot).take();
}

/// The child died without being asked to. Withdraw the endpoint, then restart with backoff.
fn on_exit(app: &tauri::AppHandle, generation: u64, detail: String) {
    let server = app.state::<LlmServer>();
    lock(&server.log).push_line(format!("— {detail} —"));
    let attempt = {
        let mut inner = lock(&server.inner);
        if inner.generation != generation {
            return;
        }
        inner.child = None;
        inner.announced_to = None;
        if !inner.desired {
            inner.status = LlmStatus::Stopped { detail: "The local model is off.".into() };
            drop(inner);
            emit(app);
            return;
        }
        inner.crashes += 1;
        inner.crashes
    };
    withdraw(app);

    let Some(delay) = backoff(attempt) else {
        set_status(
            app,
            Some(generation),
            LlmStatus::Failed {
                detail: format!("{detail} It failed {} times in a row, so it was left off.", attempt - 1),
            },
        );
        return;
    };
    set_status(
        app,
        Some(generation),
        LlmStatus::Starting { detail: format!("{detail} Restarting in {}s (attempt {attempt}).", delay.as_secs()) },
    );
    std::thread::sleep(delay);
    // Still wanted, and nobody started or stopped anything meanwhile?
    let (still, model_id) = {
        let inner = lock(&server.inner);
        (inner.desired && inner.generation == generation, inner.model_id.clone())
    };
    if !still {
        return;
    }
    let dir = app.state::<ModelManager>().dir.clone();
    let restarted = model_id
        .and_then(|id| models::installed(&dir, &id))
        .ok_or_else(|| "the model file is gone".to_string())
        .and_then(|m| {
            let need = models::memory_needed(&dir, &m.id).unwrap_or(m.size_bytes);
            models::ram_gate(models::mem_info(), need, &m.display_name)?;
            spawn_child(app, &dir, &m)
        });
    if let Err(e) = restarted {
        set_status(app, Some(generation), LlmStatus::Failed { detail: format!("Could not restart the local model: {e}") });
    }
}

/// Stop the child we own (if any). `reason` = `Some` records a user-visible stop and turns the
/// setting off; `None` is an internal stop (switching models, quitting) that leaves it alone.
pub fn stop(app: &tauri::AppHandle, reason: Option<&str>) -> Option<StopOutcome> {
    let server = app.state::<LlmServer>();
    let slot = {
        let mut inner = lock(&server.inner);
        inner.desired = false;
        inner.generation += 1; // mutes the supervisor BEFORE the signal it would call a crash
        inner.announced_to = None;
        inner.child.take()
    };
    let outcome = slot.map(|slot| {
        let pid = lock(&slot).as_ref().map(|c| c.id()).unwrap_or(0);
        let watched = slot.clone();
        let killed = slot.clone();
        let outcome = stop_process(
            pid,
            STOP_GRACE,
            STOP_POLL,
            move || match lock(&watched).as_mut() {
                None => true,
                Some(c) => !matches!(c.try_wait(), Ok(None)),
            },
            move || {
                if let Some(c) = lock(&killed).as_mut() {
                    let _ = c.kill();
                    let _ = c.wait();
                }
            },
        );
        lock(&server.log).push_line(format!("— stopping llama-server (pid {pid}): {} —", outcome.describe()));
        // a clean stop: nothing is left to find at the next start
        crate::llm_orphan::remove_record(&app.state::<ModelManager>().dir);
        outcome
    });
    if let Some(reason) = reason {
        let dir = app.state::<ModelManager>().dir.clone();
        let mut s = read_settings(&dir);
        s.enabled = false;
        write_settings(&dir, &s);
        let mut inner = lock(&server.inner);
        inner.status = LlmStatus::Stopped { detail: reason.to_string() };
    }
    withdraw(app);
    emit(app);
    outcome
}

/// On quit: stop without touching settings (the user's "on" survives a relaunch).
pub fn shutdown(app: &tauri::AppHandle) {
    if app.try_state::<LlmServer>().is_some() {
        stop(app, None);
    }
}

/// Lazy start at launch, only if the user left the model on. Runs on its own thread and waits for
/// the engine to answer first: the model is never allowed to compete with the engine's own boot.
pub fn autostart_if_enabled(app: &tauri::AppHandle) {
    let dir = app.state::<ModelManager>().dir.clone();
    if !read_settings(&dir).enabled {
        return;
    }
    let handle = app.clone();
    std::thread::spawn(move || {
        let deadline = Instant::now() + Duration::from_secs(60);
        while Instant::now() < deadline {
            let running = matches!(lock(&handle.state::<super::Engine>().state).status, super::EngineStatus::Running);
            if running {
                break;
            }
            std::thread::sleep(Duration::from_millis(500));
        }
        let _ = start(&handle, None);
    });
}

// ── commands ──────────────────────────────────────────────────────────────────────────────────

#[tauri::command]
pub fn cg_llm_status(app: tauri::AppHandle) -> LlmStatusPayload {
    // An explicit ask re-reads the policy, so "paused: on battery" is current even with no model
    // running (the supervisor only polls while one is).
    refresh_schedule(&app, None);
    payload(&app)
}

/// Track C: choose a tier over the recommendation and turn experimental runtimes on/off.
/// Persisted in `llm.json` next to the models. `tier`: omitted = unchanged, `"auto"` = follow the
/// recommendation again (a JSON `null` cannot be told apart from "omitted" once it is an Option).
#[tauri::command]
pub fn cg_llm_preferences(app: tauri::AppHandle, tier: Option<String>, experimental: Option<bool>) -> Result<Settings, String> {
    let dir = app.state::<ModelManager>().dir.clone();
    let s = apply_preferences(read_settings(&dir), tier.as_deref(), experimental)?;
    write_settings(&dir, &s);
    Ok(s)
}

pub fn apply_preferences(mut s: Settings, tier: Option<&str>, experimental: Option<bool>) -> Result<Settings, String> {
    match tier {
        None => {}
        Some("auto") => s.tier = None,
        Some(t) if models::TIERS.contains(&t) => s.tier = Some(t.to_string()),
        Some(t) => return Err(format!("unknown tier {t:?}")),
    }
    if let Some(x) = experimental {
        s.experimental = x;
    }
    Ok(s)
}

#[tauri::command]
pub async fn cg_llm_start(app: tauri::AppHandle, model_id: Option<String>) -> Result<LlmStatusPayload, String> {
    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || start(&handle, model_id)).await.map_err(|e| e.to_string())??;
    Ok(payload(&app))
}

#[tauri::command]
pub async fn cg_llm_stop(app: tauri::AppHandle) -> Result<LlmStatusPayload, String> {
    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        stop(&handle, Some("You turned the local model off."));
    })
    .await
    .map_err(|e| e.to_string())?;
    Ok(payload(&app))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    /// DELIBERATE-BREAK (applied, failed, restored): widening the range to `1..=u32::MAX` (retry
    /// forever) failed the `backoff(6)` assertion — a model that crashes on load would have been
    /// restarted every 16 s for the life of the app.
    #[test]
    fn restarts_back_off_and_then_give_up() {
        let secs: Vec<u64> = (1..=5).map(|n| backoff(n).unwrap().as_secs()).collect();
        assert_eq!(secs, [1, 2, 4, 8, 16]);
        assert_eq!(backoff(0), None);
        assert_eq!(backoff(6), None);
    }

    /// The key is passed as `LLAMA_API_KEY` in the environment. If someone "simplifies" it onto the
    /// argv it becomes readable by every local user through `ps`.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): adding `"--api-key".into(), "k".into()` to
    /// `build_args` failed this test.
    #[test]
    fn the_key_never_appears_on_the_argv_and_the_bind_is_loopback() {
        let args = build_args(Path::new("/m/x.gguf"), 4242, "qwen", 8192);
        assert!(!args.iter().any(|a| a.contains("api-key") || a.contains("api_key")), "{args:?}");
        let host = args.iter().position(|a| a == "--host").unwrap();
        assert_eq!(args[host + 1], "127.0.0.1");
        let port = args.iter().position(|a| a == "--port").unwrap();
        assert_eq!(args[port + 1], "4242");
        assert!(args.contains(&"--no-webui".to_string()));
    }

    #[test]
    fn the_health_probe_reads_a_status_and_gives_up_on_silence() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for (i, s) in listener.incoming().take(2).enumerate() {
                let mut s = s.unwrap();
                let mut req = Vec::new();
                let mut buf = [0u8; 512];
                while !req.windows(4).any(|w| w == b"\r\n\r\n") {
                    match s.read(&mut buf) {
                        Ok(0) | Err(_) => break,
                        Ok(n) => req.extend_from_slice(&buf[..n]),
                    }
                }
                let line = if i == 0 { "HTTP/1.1 503 Service Unavailable" } else { "HTTP/1.1 200 OK" };
                let _ = write!(s, "{line}\r\nContent-Length: 2\r\n\r\n{{}}");
            }
        });
        assert_eq!(http_status(port, "/health", Duration::from_secs(2)), Some(503), "loading");
        assert_eq!(http_status(port, "/health", Duration::from_secs(2)), Some(200), "ready");

        // A listener that accepts and never answers: the probe must come back, not hang.
        let mute = TcpListener::bind("127.0.0.1:0").unwrap();
        let mport = mute.local_addr().unwrap().port();
        let t0 = Instant::now();
        assert_eq!(http_status(mport, "/health", Duration::from_millis(300)), None);
        assert!(t0.elapsed() < Duration::from_secs(3));
        drop(mute);
        assert_eq!(http_status(mport, "/health", Duration::from_millis(300)), None, "nothing listening");
    }

    #[test]
    fn settings_round_trip_and_default_to_off() {
        let dir = std::env::temp_dir().join(format!("cg-llm-settings-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        assert_eq!(read_settings(&dir), Settings::default());
        assert!(!read_settings(&dir).enabled, "the model is OFF until the user turns it on");
        let s = Settings { enabled: true, model_id: Some("qwen3.5-4b-q4km".into()), ..Default::default() };
        write_settings(&dir, &s);
        assert_eq!(read_settings(&dir), s);
        std::fs::write(settings_path(&dir), b"{not json").unwrap();
        assert_eq!(read_settings(&dir), Settings::default(), "a corrupt file reads as off, not as a crash");
    }

    fn power(ac: Option<bool>) -> crate::hardware::PowerState {
        crate::hardware::PowerState { on_ac: ac, memory_pressure: Some("normal".into()), ..Default::default() }
    }

    /// The overnight tier is opt-in AND AC-only; every interactive model is untouched by both.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): removing the `background_pause` check from
    /// `overnight_gate` let the on-battery start through and failed the on-battery assertion;
    /// removing the `json_schema` check let the measured-incapable model start.
    #[test]
    fn overnight_models_need_the_experimental_flag_and_ac_power() {
        let cat = models::catalog().unwrap();
        let night = models::find_entry(cat, "qwen3.6-35b-a3b-colibri").unwrap();
        let moe = models::find_entry(cat, "qwen3.6-35b-a3b-q4km").unwrap();
        let off = Settings::default();
        let on = Settings { experimental: true, ..Default::default() };
        assert!(overnight_gate(Some(night), &off, &power(Some(true))).unwrap_err().contains("experimental"));
        assert!(overnight_gate(Some(night), &on, &power(Some(true))).unwrap_err().contains("JSON schema"),
            "measured: Colibri's qwen36 engine refuses response_format");
        let mut capable = night.clone();
        capable.json_schema = true;
        assert!(overnight_gate(Some(&capable), &on, &power(Some(true))).is_ok());
        assert!(overnight_gate(Some(&capable), &on, &power(Some(false))).unwrap_err().contains("on battery"));
        assert!(overnight_gate(Some(moe), &off, &power(Some(false))).is_ok(), "interactive models are never gated by power");
        assert!(overnight_gate(None, &off, &power(Some(false))).is_ok());
        assert_eq!(role_for(Some("overnight")), "batch");
        assert_eq!(role_for(Some("standard")), "interactive");
        assert_eq!(role_for(None), "interactive");
    }

    /// An installed overnight model is never picked implicitly — only by name.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): dropping `&& e.runtime == "llama"` from the
    /// any-installed fallback made `choose_model(dir, None)` return the Colibri model.
    #[test]
    fn an_overnight_model_is_only_started_when_asked_for_by_name() {
        let dir = std::env::temp_dir().join(format!("cg-llm-choose-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("qwen3.6-35b-a3b-colibri")).unwrap();
        let m = models::Manifest { id: "qwen3.6-35b-a3b-colibri".into(), display_name: "n".into(), sha256: "a".repeat(64), size_bytes: 1, verified: true, source: "download".into(), installed_at: 0 };
        std::fs::write(models::manifest_path(&dir, &m.id), serde_json::to_vec(&m).unwrap()).unwrap();
        assert!(choose_model(&dir, None).unwrap_err().contains("No local model"));
        write_settings(&dir, &Settings { enabled: true, model_id: Some(m.id.clone()), ..Default::default() });
        assert!(choose_model(&dir, None).is_err(), "not even as the saved choice");
        assert_eq!(choose_model(&dir, Some(m.id.clone())).unwrap().id, m.id);
    }

    #[test]
    fn preferences_set_clear_and_refuse_unknown_tiers() {
        let s = apply_preferences(Settings::default(), Some("standard"), Some(true)).unwrap();
        assert_eq!((s.tier.as_deref(), s.experimental), (Some("standard"), true));
        let s = apply_preferences(s, None, None).unwrap();
        assert_eq!(s.tier.as_deref(), Some("standard"), "omitted = unchanged");
        let s = apply_preferences(s, Some("auto"), None).unwrap();
        assert_eq!(s.tier, None, "auto = follow the recommendation");
        assert!(apply_preferences(Settings::default(), Some("turbo"), None).is_err());
    }

    #[test]
    fn settings_from_before_track_c_still_read() {
        let dir = std::env::temp_dir().join(format!("cg-llm-old-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(settings_path(&dir), br#"{"enabled": true, "model_id": "qwen3.5-4b-q4km"}"#).unwrap();
        let s = read_settings(&dir);
        assert!(s.enabled && s.tier.is_none() && !s.experimental);
    }

    #[test]
    fn every_status_has_a_name_and_a_sentence() {
        for s in [
            LlmStatus::Stopped { detail: "a".into() },
            LlmStatus::Refused { detail: "b".into() },
            LlmStatus::Starting { detail: "c".into() },
            LlmStatus::Ready,
            LlmStatus::Failed { detail: "d".into() },
        ] {
            assert!(!s.name().is_empty() && !s.detail().is_empty());
        }
    }
}

/// NOT a unit test: the real llama-server from the staged `llama/` resource, the real installed
/// default model, spawned through `command_for` + `build_args` exactly as `spawn_child` does,
/// health-polled with `http_status`, then one grammar-constrained request through
/// `canongraph/llm.py`, then stopped through the `stop_process` ladder. Run on purpose:
/// `cargo test real_llama_server -- --ignored --nocapture`.
#[cfg(test)]
mod e2e {
    use super::*;

    #[test]
    #[ignore]
    fn real_llama_server_end_to_end() {
        let home = PathBuf::from(std::env::var("HOME").unwrap());
        let dir = std::env::var("CG_MODELS_DIR").map(PathBuf::from)
            .unwrap_or_else(|_| home.join("Library/Application Support/com.canongraph.desktop/models"));
        let cat = models::catalog().unwrap();
        // CG_MODEL_ID runs any installed catalog model (the tier measurements); default otherwise.
        let entry = match std::env::var("CG_MODEL_ID") {
            Ok(id) => models::find_entry(cat, &id).expect("CG_MODEL_ID is not in the catalog"),
            Err(_) => cat.iter().find(|e| e.default).unwrap(),
        };
        let manifest = models::installed(&dir, &entry.id).expect("run real_download_of_the_default_model first");
        assert!(manifest.verified);
        // The gate's verdict is always printed; CG_E2E_SKIP_RAM_GATE=1 measures anyway (a busy dev
        // machine can have too little "available" for the app to start the model — itself a finding).
        let gate = models::ram_gate(models::mem_info(), entry.memory_needed(), &entry.display_name);
        println!("RAM_GATE {:?} (available {:?})", gate, models::mem_info().map(|m| models::gib(m.available_bytes)));
        if std::env::var("CG_E2E_SKIP_RAM_GATE").is_err() {
            gate.unwrap();
        }

        let binary = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("llama/llama-server");
        let port = reserve_port().unwrap();
        let p = port.port;
        let key = generate_token();
        let args = build_args(&models::model_path(&dir, &entry.id), p, &entry.id, DEFAULT_CTX);
        drop(port);
        let t0 = Instant::now();
        let mut child = command_for(&binary, &args, &key).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
        let pid = child.id();

        // Peak RSS sampler.
        let peak = Arc::new(Mutex::new(0u64));
        let stop_flag = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let (pk, sf) = (peak.clone(), stop_flag.clone());
        let sampler = std::thread::spawn(move || {
            while !sf.load(std::sync::atomic::Ordering::SeqCst) {
                if let Ok(o) = Command::new("/bin/ps").args(["-o", "rss=", "-p", &pid.to_string()]).output() {
                    if let Ok(kb) = String::from_utf8_lossy(&o.stdout).trim().parse::<u64>() {
                        let mut g = lock(&pk);
                        *g = (*g).max(kb * 1024);
                    }
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        });

        while http_status(p, "/health", HEALTH_TIMEOUT) != Some(200) {
            assert!(t0.elapsed() < LOAD_TIMEOUT, "did not load");
            assert!(child.try_wait().unwrap().is_none(), "llama-server exited during load");
            std::thread::sleep(POLL_STARTING);
        }
        let load = t0.elapsed();
        println!("LOAD_S {:.2}", load.as_secs_f64());

        let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap();
        let script = std::env::var("CG_E2E_SCRIPT").expect("CG_E2E_SCRIPT");
        let python = home.join("context-graph-poc/.venv/bin/python");
        let out = Command::new(python)
            .arg(script)
            .env("CG_REPO", &repo)
            .env("CG_LLM_URL", format!("http://127.0.0.1:{p}"))
            .env("CG_LLM_KEY", &key)
            .env("CG_LLM_MODEL", &entry.id)
            .env("CG_LLM_SHA", &manifest.sha256)
            .output()
            .unwrap();
        println!("{}", String::from_utf8_lossy(&out.stdout));
        eprintln!("{}", String::from_utf8_lossy(&out.stderr));

        let outcome = stop_process(
            pid,
            STOP_GRACE,
            STOP_POLL,
            || !matches!(child.try_wait(), Ok(None)),
            || {},
        );
        stop_flag.store(true, std::sync::atomic::Ordering::SeqCst);
        sampler.join().unwrap();
        println!("STOP {}", outcome.describe());
        println!("PEAK_RSS_GB {:.2}", *lock(&peak) as f64 / (1u64 << 30) as f64);
        assert!(out.status.success(), "python side failed");
        assert_eq!(outcome, StopOutcome::Graceful);
    }

    /// NOT a unit test: the EXPERIMENTAL Colibri runtime, for real — the pinned release installed
    /// by `colibri::tests::real_colibri_install`, an installed Colibri catalog model
    /// (`CG_MODEL_ID`, default `qwen3.6-35b-a3b-colibri`), started through `colibri::serve_args` +
    /// `command_for` exactly as `spawn_child` does for the colibri runtime, health-polled, then
    /// `CG_E2E_SCRIPT` against it, then stopped through the `stop_process` ladder.
    /// Needs a Python >= 3.10 (`CG_COLIBRI_PYTHON`). Run on purpose:
    /// `cargo test real_colibri_end_to_end -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn real_colibri_end_to_end() {
        let home = PathBuf::from(std::env::var("HOME").unwrap());
        let dir = std::env::var("CG_MODELS_DIR").map(PathBuf::from)
            .unwrap_or_else(|_| home.join("Library/Application Support/com.canongraph.desktop/models"));
        let id = std::env::var("CG_MODEL_ID").unwrap_or_else(|_| "qwen3.6-35b-a3b-colibri".into());
        let cat = models::catalog().unwrap();
        let entry = models::find_entry(cat, &id).unwrap();
        assert_eq!(entry.runtime, "colibri");
        let manifest = models::installed(&dir, &id).expect("download the Colibri model first");
        assert!(manifest.verified && crate::colibri::installed(&dir));
        let gate = models::ram_gate(models::mem_info(), entry.memory_needed(), &entry.display_name);
        println!("RAM_GATE {:?}", gate);
        let python = crate::colibri::find_python3().expect("a Python >= 3.10 (CG_COLIBRI_PYTHON)");
        let port = reserve_port().unwrap();
        let p = port.port;
        let key = generate_token();
        let model = models::runtime_model_path(&dir, Some(entry), &id);
        let args = crate::colibri::serve_args(&crate::colibri::launcher(&dir), &model, p, &id);
        drop(port);
        let t0 = Instant::now();
        let log = std::fs::File::create(std::env::temp_dir().join("cg-colibri-e2e.log")).unwrap();
        let mut child = command_for(&python, &args, &key)
            .envs(crate::colibri::serve_env(&dir))
            .stdout(Stdio::from(log.try_clone().unwrap()))
            .stderr(Stdio::from(log))
            .spawn()
            .unwrap();
        let pid = child.id();
        let peak = Arc::new(Mutex::new(0u64));
        let stop_flag = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let (pk, sf) = (peak.clone(), stop_flag.clone());
        let sampler = std::thread::spawn(move || {
            while !sf.load(std::sync::atomic::Ordering::SeqCst) {
                // The gateway is python; the engine is its child. Sum RSS over pid + descendants.
                if let Ok(o) = Command::new("/bin/ps").args(["-A", "-o", "pid=,ppid=,rss="]).output() {
                    let rows: Vec<(u32, u32, u64)> = String::from_utf8_lossy(&o.stdout)
                        .lines()
                        .filter_map(|l| {
                            let mut it = l.split_whitespace().map(|x| x.parse::<u64>().ok());
                            Some((it.next()?? as u32, it.next()?? as u32, it.next()??))
                        })
                        .collect();
                    let mut family = vec![pid];
                    let mut i = 0;
                    while i < family.len() {
                        let parent = family[i];
                        family.extend(rows.iter().filter(|r| r.1 == parent).map(|r| r.0));
                        i += 1;
                    }
                    let kb: u64 = rows.iter().filter(|r| family.contains(&r.0)).map(|r| r.2).sum();
                    let mut g = lock(&pk);
                    *g = (*g).max(kb * 1024);
                }
                std::thread::sleep(Duration::from_millis(250));
            }
        });
        while http_status(p, "/health", HEALTH_TIMEOUT) != Some(200) {
            assert!(t0.elapsed() < COLIBRI_LOAD_TIMEOUT, "did not come up");
            assert!(child.try_wait().unwrap().is_none(), "coli serve exited during load — see $TMPDIR/cg-colibri-e2e.log");
            std::thread::sleep(POLL_STARTING);
        }
        println!("HEALTH_S {:.2}", t0.elapsed().as_secs_f64());
        let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap();
        let script = std::env::var("CG_E2E_SCRIPT").expect("CG_E2E_SCRIPT");
        let out = Command::new(home.join("context-graph-poc/.venv/bin/python"))
            .arg(script)
            .env("CG_REPO", &repo)
            .env("CG_LLM_URL", format!("http://127.0.0.1:{p}"))
            .env("CG_LLM_KEY", &key)
            .env("CG_LLM_MODEL", &id)
            .env("CG_LLM_SHA", &manifest.sha256)
            .output()
            .unwrap();
        println!("{}", String::from_utf8_lossy(&out.stdout));
        eprintln!("{}", String::from_utf8_lossy(&out.stderr));
        println!("TOTAL_WALL_S {:.1}", t0.elapsed().as_secs_f64());
        let outcome = stop_process(pid, STOP_GRACE, STOP_POLL, || !matches!(child.try_wait(), Ok(None)), || {});
        stop_flag.store(true, std::sync::atomic::Ordering::SeqCst);
        sampler.join().unwrap();
        println!("STOP {}", outcome.describe());
        println!("PEAK_RSS_GB {:.2}", *lock(&peak) as f64 / (1u64 << 30) as f64);
        assert!(out.status.success(), "python side failed");
    }
}
